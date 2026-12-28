"""The parts of the drawing that need no X server."""

from types import SimpleNamespace
from unittest.mock import MagicMock

import gi
import numpy as np
import pytest
from Xlib import X, error

gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")

from sona_magnifier import capture, view
from sona_magnifier.capture import (Changes, Cursor, ScreenCapture, SharedScreen, WinInfo, _shown,
                                    cover, interval)
from sona_magnifier.colored import TILE, ColoredScreen
from sona_magnifier.filters import ColorFilter
from sona_magnifier.pointer import (SHOWN_MAX, STYLE_IDS, WORKED_OUT_MAX, Parts, PointerOverlay,
                                    ReadyPointer, _dilate)
from sona_magnifier.render import cut, meet
from sona_magnifier.settings import DEFAULTS


@pytest.fixture(autouse=True)
def one_monitor(monkeypatch):
    """Never ask the real screen, if there is one."""
    monkeypatch.setattr(capture, "monitor_at", lambda x, y: None)


def window(number, hollow=False, frame=False):
    """Stands in for a window on the X server; as a frame, it is around the
    window of a program."""
    inside = SimpleNamespace(get_property=lambda atom, *more: atom == "WM_STATE" and frame or None)
    return SimpleNamespace(id=number,
                           shape_query_extents=lambda: SimpleNamespace(bounding_shaped=hollow),
                           query_tree=lambda: SimpleNamespace(children=[inside]))


def screen(w, h, *windows):
    """A ScreenCapture without an X server. Each window, from the bottom up, is
    (its box, more about it); window 1 is the first."""
    cap = ScreenCapture.__new__(ScreenCapture)
    cap.width, cap.height = w, h
    cap.forget_monitor()
    cap.windows, cap.ours, cap.exclude = {}, {}, frozenset()
    cap.see_through, cap.wm_state_atom = True, "WM_STATE"
    for number, (box, more) in enumerate(windows, 1):
        more = {name.lstrip("-"): not name.startswith("-") for name in more.split()}
        info = cap.windows[number] = WinInfo(
            window(number, more.pop("hollow", False), more.pop("frame", False)))
        info.x, info.y, info.w, info.h = box
        info.mapped = info.known = True
        for name, value in more.items():
            setattr(info, name, value)
    cap.stack = list(cap.windows)
    return cap


def area(boxes):
    """How often each pixel of a 40 by 40 field is in these boxes."""
    field = np.zeros((40, 40), int)
    for x, y, w, h in boxes:
        field[y:y + h, x:x + w] += 1
    return field


def test_meet():
    assert meet((0, 0, 10, 10), (5, 6, 10, 10)) == (5, 6, 5, 4)
    assert meet((0, 0, 10, 10), (10, 0, 5, 5)) is None


def test_cut_leaves_all_but_the_hole_and_no_pixel_twice():
    rng = np.random.default_rng(3)
    for _ in range(300):
        boxes = [(2, 2, 36, 36)]
        want = area(boxes)
        for _ in range(4):
            x, y = rng.integers(0, 36, 2)
            hole = (int(x), int(y), int(rng.integers(1, 20)), int(rng.integers(1, 20)))
            boxes = cut(boxes, hole)
            want[hole[1]:hole[1] + hole[3], hole[0]:hole[0] + hole[2]] = 0
        assert (area(boxes) == want).all()


def test_changes_since():
    c = Changes()
    part = (100, 100, 50, 50)
    assert c.since(0, part) is None             # never drawn: draw all of it
    seen = c.serial
    assert c.since(seen, part) == []
    c.add((0, 0, 10, 10))
    assert c.since(seen, part) == []            # somewhere else
    c.add((90, 90, 20, 20))
    c.add((90, 90, 20, 20))
    assert c.since(seen, part) == [(100, 100, 10, 10)]
    assert c.since(c.serial, part) == []
    c.add()
    assert c.since(seen, part) is None          # anywhere


def test_changes_that_were_forgotten_mean_all_of_it():
    c = Changes()
    seen = c.serial
    for _ in range(200):
        c.add((0, 0, 1, 1))
    assert c.since(seen, (500, 500, 5, 5)) is None
    assert c.since(c.serial - 3, (500, 500, 5, 5)) == []


def test_neighbours_stay_neighbours_when_magnified():
    for z in (1.0, 1.25, 2.5, 6.0, 7.3):
        left, right = (10, 5, 33, 20), (43, 5, 17, 20)
        a, b = _shown(left, 3.4, 1.7, z), _shown(right, 3.4, 1.7, z)
        assert a[0] + a[2] == b[0]


def test_cover_has_a_pixel_to_spare_on_every_side():
    x, y, w, h = cover(10.5, 20.0, 30.25, 5.0)
    assert x <= 9.5 and y <= 19 and x + w >= 41.75 and y + h >= 26


def test_an_even_number_of_refreshes_for_each_picture():
    def rate(refresh, most):
        return 1 / interval(refresh, most)
    assert round(rate(144.003, 90)) == 72
    assert round(rate(60, 90)) == 60
    assert round(rate(59.94, 60), 2) == 59.94
    assert round(rate(144.003, 240)) == 144
    assert round(rate(144.003, 30)) == 29       # every fifth
    assert round(rate(60, 1)) == 5              # a silly setting


@pytest.mark.parametrize("mode", ["fullscreen", "lens"])
@pytest.mark.parametrize("tracking", ["center", "edge", "proportional"])
def test_the_view_shows_the_screen_wherever_the_focus_is(mode, tracking):
    s = dict(DEFAULTS, mode=mode, tracking=tracking)
    for zoom in (1.0, 1.5, 6.0, 32.0):
        for poi in ((-2147483648, -2147483648), (-40, 700), (5000, -1), (0, 0), (1919, 1079)):
            me = SimpleNamespace(cap=screen(1920, 1080), s=s, poi=poi, edge_origin=None)
            _, _, w, h, x, y, z = view.Magnifier._geometry(me, zoom, mode == "fullscreen")
            seen = meet(cover(x, y, w / z, h / z), (0, 0, 1920, 1080))
            assert seen is not None and seen[2] * z >= w - z and seen[3] * z >= h - z


def test_with_two_monitors_the_view_fills_the_one_with_the_point(monkeypatch):
    left, right = (0, 0, 1280, 1024), (1280, 0, 1920, 1080)
    monkeypatch.setattr(capture, "monitor_at", lambda x, y: left if x < 1280 else right)
    for mode in ("center", "edge", "proportional"):
        s = dict(DEFAULTS, tracking=mode)
        for poi, monitor in (((5, 5), left), ((1279, 900), left),
                             ((1280, 3), right), ((3199, 1079), right)):
            me = SimpleNamespace(cap=screen(3200, 1080), s=s, poi=poi, edge_origin=None)
            x, y, w, h, sx, sy, z = view.Magnifier._geometry(me, 3.0, True)
            assert (x, y, w, h) == monitor
            # It shows a part of that monitor only, with the point in it.
            assert x - 0.01 <= sx <= poi[0] <= sx + w / z <= x + w + 0.01
            assert y - 0.01 <= sy <= poi[1] <= sy + h / z <= y + h + 0.01


def test_gtk_is_asked_for_the_monitor_only_when_it_can_be_another(monkeypatch):
    asked = []
    left, right = (0, 0, 1280, 800), (1280, 0, 1920, 1080)
    monkeypatch.setattr(capture, "monitor_at",
                        lambda x, y: asked.append(x) or (left if x < 1280 else right))
    cap = screen(3200, 1080)
    assert [cap.monitor(x, 5) for x in (3, 700, 1279, 1280, 3000, 8)] == [
        left, left, left, right, right, left]
    assert asked == [3, 1280, 8]
    # The left monitor shows more now, and then the right one is unplugged.
    left = (0, 0, 1920, 1080)
    cap.forget_monitor()
    assert cap.monitor(8, 5) == left
    left = (0, 0, 1600, 900)
    cap.root, cap.background_pic = SimpleNamespace(id=99), None
    cap._windows_changed(SimpleNamespace(window=cap.root, width=1600, height=900),
                         X.ConfigureNotify)
    assert cap.monitor(8, 5) == left


class Paper:
    """Stands in for the X server: counts how often each pixel is drawn."""

    def __init__(self, w, h):
        self.render = self
        self.times = np.zeros((h, w), int)

    def paint(self, dst, boxes, sx, sy, z, smooth, left, top):
        self.fill(dst, None, [(x - left, y - top, w, h) for x, y, w, h in boxes])

    def fill(self, dst, color, boxes):
        for x, y, w, h in boxes:
            assert meet((x, y, w, h), (0, 0) + self.times.shape[::-1]) == (x, y, w, h)
            self.times[y:y + h, x:x + w] += 1


@pytest.mark.parametrize("mode", ["fullscreen", "lens"])
@pytest.mark.parametrize("focus", [(50, 40, 30, 12), (-20, 45, 60, 500), (300, 300, 9, 9)])
def test_every_pixel_is_drawn_once(mode, focus):
    # Else the lines would flicker each time the view is drawn.
    me = SimpleNamespace(s=dict(DEFAULTS, mode=mode, focus_box=True), colored=None,
                         focus_rect=focus, geom=(100, 90, 300, 200, 20.5, 10.25, 2.5))
    me.lines = view.Magnifier._lines(me)
    me.cap = Paper(300, 200)
    view.Magnifier._draw(me, None, [(0, 0, 300, 200)])
    assert (me.cap.times == 1).all()
    # A part of it, on a picture for that part alone.
    me.cap = Paper(120, 70)
    view.Magnifier._draw(me, None, [(60, 50, 100, 60), (160, 50, 20, 70)], 60, 50)
    want = np.zeros((70, 120), int)
    want[:60, :100] = want[:, 100:] = 1
    assert (me.cap.times == want).all()


# ----- the chosen colors -----

class Colors:
    """Stands in for the X server and for the view's window: a screen with
    random colors, and the picture of it in other colors."""

    def __init__(self, w=300, h=200):
        self.rng = np.random.default_rng(8)
        self.width, self.height = w, h
        self.screen = self.rng.integers(0, 256, (h, w, 4), np.uint8)
        self.changes, self.render, self.gc = Changes(), self, None
        self.read = 0               # how many pixels were read from the screen

    def make_canvas(self, w, h, repeat):
        self.picture = np.zeros((h, w, 4), np.uint8)
        return SimpleNamespace(pixmap=self.picture, depth=24)

    def grab(self, x, y, w, h):
        assert meet((x, y, w, h), (0, 0, self.width, self.height)) == (x, y, w, h)
        self.read += w * h
        return self.screen[y:y + h, x:x + w].copy()

    def upload(self, picture, gc, depth, pixels, x, y):
        h, w = pixels.shape[:2]
        picture[y:y + h, x:x + w] = pixels

    def box(self, most):
        w, h = (int(self.rng.integers(1, n)) for n in most)
        return (int(self.rng.integers(self.width - w + 1)),
                int(self.rng.integers(self.height - h + 1)), w, h)

    def change(self, box, tell):
        x, y, w, h = box
        self.screen[y:y + h, x:x + w] = self.rng.integers(0, 256, (h, w, 4))
        self.changes.add(box if tell else None)

    def right(self, part, color_filter):
        x, y, w, h = part
        want = color_filter.apply(self.screen[y:y + h, x:x + w].copy())
        return (self.picture[y:y + h, x:x + w] == want).all()


def test_the_colors_are_always_those_of_the_screen_now():
    me = Colors()
    colored = ColoredScreen(me, me)
    filters = [ColorFilter(invert=True), ColorFilter("yellow_on_blue"), ColorFilter("protanopia")]
    chosen = filters[0]
    for _ in range(600):
        for _ in range(me.rng.integers(4)):
            me.change(me.box((60, 40)), me.rng.random() < 0.95)
        if me.rng.random() < 0.05:
            chosen = filters[me.rng.integers(3)]
        if me.rng.random() < 0.3:
            colored.look()              # it changed, but nothing is drawn
        else:
            part = me.box((me.width, me.height))
            colored.show(part, chosen)
            assert me.right(part, chosen)


def test_only_what_comes_into_the_view_is_worked_out():
    me, invert = Colors(1920, 1080), ColorFilter(invert=True)
    colored = ColoredScreen(me, me)
    colored.show((100, 100, 960, 540), invert)
    assert me.read <= (960 + 2 * TILE) * (540 + 2 * TILE)
    me.read = 0
    for n in range(300):
        colored.show((100 + 2 * n, 100, 960, 540), invert)
    assert me.right((698, 100, 960, 540), invert)
    assert me.read <= (600 + TILE) * (540 + 2 * TILE)
    me.read = 0
    colored.show((100, 100, 960, 540), invert)          # it was here before
    assert me.read == 0
    me.change((500, 300, 2, 20), True)                  # the text cursor blinks
    colored.show((100, 100, 960, 540), invert)
    assert me.right((100, 100, 960, 540), invert) and me.read <= 4 * TILE ** 2


# ----- a screen lock, and a compositor -----

def test_a_screen_lock_is_noticed():
    page, menu = ((0, 0, 1280, 800), ""), ((30, 40, 200, 300), "override")
    # xsecurelock's window leaves one pixel free on every side.
    for lock in (((0, 0, 1280, 800), "override"), ((1, 1, 1278, 798), "override")):
        assert screen(1280, 800, page, lock).locked(5, 5)
        assert screen(1280, 800, page, lock, menu).locked(5, 5)     # where a password goes
        assert not screen(1280, 800, lock, page).locked(5, 5)
        assert not screen(1280, 800, page, (lock[0], "override -mapped")).locked(5, 5)
        assert not screen(1280, 800, page, (lock[0], "override -input_output")).locked(5, 5)
        cap = screen(1280, 800, page, lock)
        cap.exclude = frozenset([2])                                # it is our own view
        assert not cap.locked(5, 5)
    assert not screen(1280, 800, page, page).locked(5, 5)
    assert not screen(1280, 800, page, menu).locked(5, 5)
    assert not screen(1280, 800).locked(5, 5)


def test_a_screen_lock_can_have_a_window_for_each_monitor(monkeypatch):
    left, right = (0, 0, 1280, 800), (1280, 0, 1920, 1080)
    monkeypatch.setattr(capture, "monitor_at", lambda x, y: left if x < 1280 else right)
    page = ((0, 0, 3200, 1080), "")
    cap = screen(3200, 1080, page, (left, "override"), (right, "override"))
    assert cap.locked(5, 5) and cap.locked(2000, 5)
    # A film on one of them is not a lock on the other.
    cap = screen(3200, 1080, page, (right, "override"))
    assert not cap.locked(5, 5)


def test_some_windows_only_look_like_a_screen_lock():
    """A frame that i3 puts around a program that fills the screen, and the line
    that Linda draws around what has the focus: that window has a hole."""
    everything = (0, 0, 1280, 800)
    page, lock, menu = (everything, ""), (everything, "override"), ((30, 40, 200, 300), "override")
    for kind in ("frame", "hollow"):
        other = (everything, "override " + kind)
        assert not screen(1280, 800, page, other).locked(5, 5)
        assert not screen(1280, 800, page, other, menu).locked(5, 5)
        assert screen(1280, 800, page, other, lock).locked(5, 5)
        assert screen(1280, 800, page, lock, other).locked(5, 5)
        cap = screen(1280, 800, page, other)
        assert not cap.locked(5, 5)
        cap.windows[2].win = None               # it is asked only once
        assert not cap.locked(5, 5)
    cap = screen(1280, 800, page, lock)         # just when it is asked, it ends
    cap.windows[2].win.query_tree = MagicMock(side_effect=error.BadWindow.__new__(error.BadWindow))
    assert not cap.locked(5, 5)


def test_a_view_that_is_made_anew_does_not_see_the_old_one(monkeypatch):
    """Else that would cover the screen for one picture, all in one color: with
    a color scheme that can be a bright one, which hurts some people."""
    everything = (0, 0, 1280, 800)
    cap = screen(1280, 800, (everything, ""), (everything, "override"))
    cap.set_ours("view", {2})
    closed = []
    monkeypatch.setattr(view, "DirectWindow", lambda *a, **k: SimpleNamespace(id=3))
    me = SimpleNamespace(cap=cap, s=dict(DEFAULTS, mode="lens"), toast=SimpleNamespace(id=9),
                         win=SimpleNamespace(id=2, close=lambda: closed.append(2)),
                         _forget_colored=lambda: None)
    view.Magnifier._new_window(me)
    assert me.win.id == 3 and me.force and closed == [2]
    # The X server has not told yet that the old one is gone.
    under, seen = cap.layers(0, 0, 1280, 800)
    assert not under and [info.win.id for info in seen] == [1]
    assert not cap.locked(5, 5)


def test_a_compositors_own_window_is_not_one_of_the_windows():
    """It covers everything. The X server tells when it is made and shown, but
    does not have it on its list of windows."""
    for listed in (False, True):
        cap = screen(1280, 800, ((0, 0, 1280, 800), ""))
        cap.root = SimpleNamespace(id=99, query_tree=lambda: SimpleNamespace(
            children=[SimpleNamespace(id=n) for n in ([1, 2] if listed else [1])]))
        cap._learn = lambda info: setattr(info, "override", True)
        cap._watch_damage = lambda info: None
        new = window(2)
        cap._windows_changed(SimpleNamespace(parent=cap.root, window=new, x=0, y=0,
                                             width=1280, height=800), X.CreateNotify)
        changed = cap._windows_changed(SimpleNamespace(window=new, override=True), X.MapNotify)
        assert changed == listed and cap.stack == ([1, 2] if listed else [1])
        assert cap.locked(5, 5) == listed


def test_under_a_screen_lock_the_real_pointer_shows():
    said = []
    cap = SimpleNamespace(locked=lambda x, y: True,
                          set_pointer_hidden=lambda who, hidden: said.append((who, hidden)))
    win = SimpleNamespace(hide=lambda: said.append("gone"))
    me = SimpleNamespace(cap=cap, win=win, magnifier=None, last=1)
    PointerOverlay._turn(me, 5, 5)
    assert said == [("pointer", False), "gone"] and me.last is None


# ----- when something goes wrong -----

class FakeScreen:
    """A screen on which some things cannot be understood."""

    def __init__(self, *troubles):
        self.troubles = list(troubles)
        self.changes, self.unsure, self.moves = Changes(), False, 0
        self.mouse_heard = self.mouse_events = True
        self.hidden = {"view"}

    def set_pointer_hidden(self, who, hidden):
        (self.hidden.add if hidden else self.hidden.discard)(who)

    def begin(self):
        trouble = self.troubles.pop(0) if self.troubles else None
        if trouble:
            raise trouble
        self.unsure = False
        return 3, 4

    def finish(self):
        return False


def shared(cap):
    screen = SharedScreen(SimpleNamespace(listeners=[]))
    screen.cap, screen.drawn, screen.woken = cap, [], []
    screen.users = {"view": lambda x, y: screen.drawn.append((x, y))}
    screen.wake = lambda: screen.woken.append(1)
    return screen


def test_one_event_that_fails_does_not_end_the_magnifier(capsys):
    screen = shared(FakeScreen(ValueError("an odd event"), KeyError(7)))
    seen = screen.cap.changes.serial
    assert screen._draw() is True                   # True: GLib calls it again
    assert screen._draw() is True
    assert not screen.drawn and len(screen.woken) == 2 and screen.cap.unsure
    assert screen._draw() is True
    assert screen.drawn == [(3, 4)] and not screen.cap.unsure
    assert screen.cap.changes.since(seen, (0, 0, 9, 9)) is None     # draw all of it
    assert capsys.readouterr().err.count("Traceback") == 1          # said once


def test_a_picture_that_fails_does_not_stop_the_others(capsys):
    screen, hopeless = shared(FakeScreen()), [True, False]

    def pointer(x, y):
        screen.drawn.append((x, y))
        screen.cap.set_pointer_hidden("pointer", True)

    screen.users = {"view": lambda x, y: 1 // 0 if hopeless.pop(0) else None, "pointer": pointer}
    assert screen._draw() is True and screen.drawn == [(3, 4)]
    assert "ZeroDivisionError" in capsys.readouterr().err
    assert not screen.cap.hidden            # the real pointer shows
    assert screen._draw() is True and screen.cap.hidden == {"pointer"}


def test_a_long_wait_for_the_x_server_does_not_make_it_wait_longer(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr(capture.time, "monotonic", lambda: clock[0])
    screen = shared(FakeScreen())

    def turn(seconds):
        """How long until the next one, after a turn that took so long?"""
        def slow(x, y):
            clock[0] += seconds
        screen.users = {"view": slow}
        screen._draw()
        return screen.last + screen.interval - clock[0]

    assert abs(turn(0.001) - (1 / 60 - 0.001)) < 1e-6       # as fast as the screen
    assert 0.01 < turn(0.05) < 0.02                         # a rest after hard work
    assert turn(10) < 0.11


def test_a_pointer_that_moves_without_the_mouse_is_followed_too():
    """A finger or a head tracker moves it, and no event says so."""
    screen = shared(FakeScreen())
    screen.cap.hear_mouse = lambda on: setattr(screen.cap, "mouse_heard", on)
    assert screen._follow((1, 1), 50.0) and screen._follow((2, 1), 50.02)
    assert screen._follow((2, 1), 50.1)
    assert not screen._follow((2, 1), 50.2)                 # it rests
    screen.cap.moves = 1                                    # the mouse, and it says so
    assert not screen._follow((3, 1), 50.3)
    screen.cap.moves = 9                                    # too often: look instead
    assert screen._follow((4, 1), 50.4) and not screen.cap.mouse_heard


def test_without_the_x_server_it_stops(capsys):
    screen = shared(FakeScreen(error.ConnectionClosedError("server")))
    assert screen._draw() is False and screen.error


# ----- the pointer -----

def one_by_one(m, r):
    """How a mask was grown in version 2026.12.21: one pixel at a time, a
    cross and a square in turn. Slow, but surely the right shape."""
    for i in range(int(r)):
        out = m.copy()
        np.maximum(out[1:], m[:-1], out=out[1:])
        np.maximum(out[:-1], m[1:], out=out[:-1])
        if i % 2:
            m2 = out.copy()
            np.maximum(out[:, 1:], m2[:, :-1], out=out[:, 1:])
            np.maximum(out[:, :-1], m2[:, 1:], out=out[:, :-1])
        else:
            np.maximum(out[:, 1:], m[:, :-1], out=out[:, 1:])
            np.maximum(out[:, :-1], m[:, 1:], out=out[:, :-1])
        m = out
    return m


def test_the_outline_has_the_same_shape_as_before():
    rng = np.random.default_rng(5)
    for r in list(range(0, 14)) + [23, 36]:
        m = np.zeros((90, 100), np.uint8)
        m[40:50, 45:52] = rng.integers(0, 256, (10, 7), dtype=np.uint8)
        assert (_dilate(m, r) == one_by_one(m, r)).all(), r


def arrow(size=24):
    pixels = np.zeros((size, size), np.uint32)
    for y in range(size):
        pixels[y, :y // 2 + 1] = 0xFF000000
    return Cursor(size, size, 1, 2, pixels, 7)


def test_every_pointer_style_at_every_size():
    for style in STYLE_IDS:
        s = dict(DEFAULTS, pointer_style=style)
        for scale in (1.0, 3.0, 18.0, 256.0):
            p = Parts(arrow(), scale, s)
            assert max(p.w, p.h) <= 2 * WORKED_OUT_MAX
            assert p.h * p.stretch <= 2 * SHOWN_MAX
            assert all(pic.shape == (p.h, p.w, 4) for pic in p.pictures)
            assert len(p.pictures) == (2 if style == "contrast" else 1)
            assert (p.inside is not None) == (style == "invert")
            assert p.solid.any()


def test_every_pointer_style_has_its_colors():
    """Blue, green, red and alpha of three places: inside the arrow, where the
    program's own pointer has a soft shadow, and just left of the arrow."""
    pixels = arrow().pixels.copy()
    pixels[pixels > 0] = 0xFF2040C0
    pixels[pixels == 0] = 0x40000000
    cursor = arrow()._replace(pixels=pixels)
    own, shadow, nothing = (192, 64, 32, 255), (0, 0, 0, 64), (0, 0, 0, 0)
    yellow, green = (0, 255, 255, 255), (0, 217, 0, 255)
    black, white = (0, 0, 0, 255), (255, 255, 255, 255)
    want = {"system": [(own, shadow)],
            "outline": [(own, nothing, green)],
            "color": [(yellow, nothing, green)],
            "contrast": [(black, nothing, white), (white, nothing, black)],
            "invert": [(nothing, nothing, green)]}
    for style in STYLE_IDS:
        s = dict(DEFAULTS, pointer_style=style, pointer_color="yellow",
                 pointer_outline_color="green", pointer_outline_width=2)
        p = Parts(cursor, 4.0, s)
        places = [(int(p.hy + 4 * (row + 0.5 - cursor.yhot)), int(p.hx + 4 * (col + 0.5 - cursor.xhot)))
                  for col, row in ((3, 12), (20, 3), (-1, 12))]
        for picture, colors in zip(p.pictures, want[style], strict=True):
            for place, color in zip(places, colors):
                assert abs(picture[place].astype(int) - color).max() <= 1, (style, place)
        if style == "invert":
            assert [p.inside[place] for place in places] == [True, False, False]
        if style != "system":
            assert [p.solid[place] for place in places] == [True, False, True]


def test_an_inverting_pointer_inverts_just_as_big_as_it_is_shown():
    s = dict(DEFAULTS, pointer_style="invert", pointer_outline_width=1)
    for scale in (1.0, 3.0, 18.0, 60.0):
        p = Parts(arrow(), scale, s)
        assert abs(np.array(p.inside.shape) - (p.h * p.stretch, p.w * p.stretch)).max() < 1
        # The arrow is 24 pixels high, and its left edge is straight.
        ys, xs = np.nonzero(p.inside)
        assert abs(ys.max() - ys.min() - 24 * scale) <= 1 + scale / 2
        assert abs(xs.min() - (p.hx * p.stretch - scale)) <= 1 + scale / 2
        # Even a very big one is worked out in small steps.
        steps = np.unique(np.nonzero(np.diff(p.inside[len(p.inside) // 3].astype(int)))[0] + 1)
        assert len(steps) and all(s % (max(p.inside.shape) // 640 + 1) == 0 for s in steps)


def test_a_very_big_pointer_is_shown_whole():
    s = dict(DEFAULTS, pointer_style="color", pointer_outline_width=2)
    for size, scale in ((24, 3.0), (48, 7.5), (64, 5.5), (64, 8.0)):
        ready = ReadyPointer(MagicMock(), Parts(arrow(size), scale, s))
        x, y, w, h = ready.box(700, 500)
        shape = ready.shape()
        assert shape.shape == (h, w)
        # The outline goes around it on all sides, 2 of its own pixels wide.
        ys, xs = np.nonzero(shape)
        near = scale + 2 * ready.stretch
        assert abs(xs.min() + x - (700 - scale * 3)) <= near
        assert abs(ys.min() + y - (500 - scale * 4)) <= near
        assert abs(ys.max() + y - (500 + scale * size)) <= near


def test_the_hot_spot_stays_the_hot_spot():
    s = dict(DEFAULTS, pointer_style="color", pointer_outline_width=2)
    for scale in (1.0, 2.0, 5.0, 18.0):
        p = Parts(arrow(), scale, s)
        # The arrow's own top left corner is 1, 2 before its hot spot.
        inner = p.pictures[0][..., 2] > 128                 # its color, yellow
        ys, xs = np.nonzero(inner)
        assert abs(xs.min() * p.stretch - (p.hx * p.stretch - scale)) <= 2 * p.stretch
        assert abs(ys.min() * p.stretch - (p.hy * p.stretch - 2 * scale)) <= 3 * scale
