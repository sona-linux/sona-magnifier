"""The magnified view: a full-screen window or a lens that follows the
pointer. Both let every click and key go straight through to the windows
below, so the person works with their programs as usual.
"""

import math
import os
import sys
import time

import cairo
from gi.repository import Gdk, GLib, Gtk
from Xlib import X

from . import filters
from .capture import cover, monitor_at
from .colored import ColoredScreen
from .focusbox import focus_box_lines, focus_box_rect, frame
from .pointer import PointerPictures, is_light
from .render import SRC, DirectWindow, cut, meet

BORDER = 8          # pixels around the lens: 6 yellow, 2 black

# SONA_MAGNIFIER_DEBUG=1 prints how many pictures are drawn, and how long
# this program works on each.
DEBUG = bool(os.environ.get("SONA_MAGNIFIER_DEBUG"))


def pointer_position():
    display = Gdk.Display.get_default()
    seat = display.get_default_seat() if display is not None else None
    if seat is None:
        return None
    _, x, y = seat.get_pointer().get_position()
    return x, y


def _click_through(widget):
    """Clicks and the pointer pass through this window."""
    gdk_win = widget.get_window()
    if gdk_win is not None:
        gdk_win.input_shape_combine_region(cairo.Region(), 0, 0)


def _popup(name):
    win = Gtk.Window(type=Gtk.WindowType.POPUP)
    win.set_title(name)
    win.set_accept_focus(False)
    win.set_focus_on_map(False)
    win.set_app_paintable(True)
    win.set_decorated(False)
    win.get_accessible().set_name(name)
    win.connect("realize", _click_through)
    win.connect("size-allocate", lambda w, a: _click_through(w))
    return win


class Toast:
    """A big message at the top of the screen for a moment ("Zoom 3 times")."""

    def __init__(self):
        self.win = _popup("Sona Magnifier message")
        self.label = Gtk.Label()
        self.label.set_margin_start(28)
        self.label.set_margin_end(28)
        self.label.set_margin_top(14)
        self.label.set_margin_bottom(14)
        self.win.add(self.label)
        css = Gtk.CssProvider()
        css.load_from_data(b"window { background: #000; border: 4px solid #ffd800; }"
                           b" label { color: #ffd800; font-size: 30pt; font-weight: bold; }")
        for w in (self.win, self.label):
            w.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.timer = None
        self.win.realize()
        self.id = self.win.get_window().get_xid()

    def show(self, text):
        self.label.set_text(text)
        self.win.resize(1, 1)
        self.win.show_all()
        # Centred on the monitor the person works on, not across two.
        screen = Gdk.Screen.get_default()
        mx, my, mw = 0, 0, screen.get_width()
        k = self.win.get_scale_factor()
        p = pointer_position()
        mon = monitor_at(p[0] * k, p[1] * k) if p else None
        if mon is not None:
            mx, my, mw = mon[0] // k, mon[1] // k, mon[2] // k
        w, _ = self.win.get_size()
        self.win.move(mx + max(0, (mw - w) // 2), my + 40)
        gw = self.win.get_window()
        if gw is not None:
            gw.raise_()
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(1800, self._hide)

    def _hide(self):
        self.timer = None
        self.win.hide()
        return False


class Magnifier:
    def __init__(self, settings, screen):
        self.s = settings
        self.screen = screen        # the shared screen reader
        self.cap = None
        self.win = None
        self.pictures = None        # the pointer's, made ready
        self.toast = Toast()
        self.active = False
        self.filter = filters.from_settings(settings)
        self.last_pointer = None
        self.moved_at = 0.0             # when the mouse last moved
        self.focus_point = None         # a place to show next, or None
        self.focus_rect = None          # (x, y, width, height) on the screen
        self.poi = None                 # the point the view shows
        self.edge_origin = None         # for "move at the edge" tracking
        self.geom = None                # (win_x, win_y, win_w, win_h, sx, sy, z)
        self.lines = []                 # drawn over the screen: [(color, boxes), ...]
        self.colored = None             # the screen in other colors, if chosen
        self.drawn = 0                  # how many pictures were drawn
        self.cursor = None              # the program's pointer picture, as drawn
        self.spot = None                # the box in the view it was drawn in
        self.seen = 0                   # the last change that was drawn
        self.force = True               # draw all of it
        self.error = None
        settings.listeners.append(self._setting_changed)

    # ----- turning on and off -----

    def start(self):
        if self.active:
            return True
        self.cap = self.screen.acquire("view", self._turn)
        if self.cap is None:
            self.error = self.screen.error
            return False
        self.error = None
        self.pictures = PointerPictures(self.s, self.cap.render)
        self._new_window()
        self.active = True
        self.cursor = None
        self.edge_origin = None
        self.last_pointer = None
        self.focus_point = None
        self.geom = None
        return True

    def _new_window(self):
        """A lens moves all the time, and the X server must keep a copy of it
        for that to look smooth. The full screen does not need the copy."""
        old = self.win
        self._forget_colored()
        self.win = DirectWindow(self.cap, "Sona Magnifier view",
                                straight=self.s["mode"] != "lens")
        # The old one is on the list of windows until the X server has told that
        # it is gone. Not ours any more, it would cover the whole screen, empty.
        self.cap.set_ours("view", {self.win.id, self.toast.id} | ({old.id} if old else set()))
        self.force = True
        if old is not None:
            old.close()

    def stop(self):
        if not self.active:
            return
        self.active = False
        try:
            self._forget_colored()
            self.pictures.free()
            self.win.close()
        except Exception:
            pass                        # the X server is gone already
        self.win = self.pictures = self.cap = self.geom = None
        self.colored = None
        self.screen.release("view")     # also shows the real pointer
        self.screen.wake()

    def _setting_changed(self, key, value):
        if key in ("invert", "color_scheme", "contrast", "brightness"):
            self.filter = filters.from_settings(self.s)
            self.force = True
        elif key in ("mode", "zoom", "lens_width", "lens_height", "tracking",
                     "smooth", "focus_box", "show_pointer", "pointer_size", "pointer_style",
                     "pointer_color", "pointer_outline_color", "pointer_outline_width"):
            self.edge_origin = None
            self.force = True

    # ----- following focus -----

    def focus_moved(self, x, y, kind, when, rect=None):
        """The keyboard focus (or the text cursor) went to x, y. The view
        follows it when that is chosen, unless the mouse has moved since:
        then the person is looking there now. The focus box, when chosen,
        goes to the focused thing (rect) either way."""
        if kind == "focus" and rect is not None:
            self.focus_rect = rect
            if self.s["focus_box"]:
                self.force = True
                self.screen.wake()
        if kind == "focus" and not self.s["follow_focus"]:
            return
        if kind == "caret" and not self.s["follow_caret"]:
            return
        if self.active and when >= self.moved_at:
            self.focus_point = (x, y)
            self.screen.wake()

    # ----- drawing, each time something moved or changed -----

    def view_rect(self):
        """Where the magnified view is on the screen, or None."""
        if not self.active or not self.win.visible or self.geom is None:
            return None
        return self.geom[:4]

    def _turn(self, px, py):
        cap, s = self.cap, self.s
        p = (px, py)
        moved = p != self.last_pointer
        if moved:
            if self.last_pointer is not None:
                self.moved_at = time.monotonic()
            self.last_pointer = p
            if s["follow_mouse"] or self.poi is None:
                self.poi = p
                self.focus_point = None     # that was before
        if self.focus_point is not None:
            self.poi = self.focus_point
            self.focus_point = None
        if self.poi is None:
            self.poi = p

        z = float(s["zoom"])
        full = s["mode"] != "lens"
        if full and z <= 1.0 and self.filter.is_identity:
            # Nothing to magnify or recolor: stay out of the way.
            self.win.hide()
            self._set_pointer_hidden(False)
            self.force = True
            return
        if full != self.win.straight:
            self._new_window()

        geom = self._geometry(z, full)
        wx, wy, ww, wh, sx, sy, _ = geom
        part = meet(cover(sx, sy, ww / z, wh / z), (0, 0, cap.width, cap.height))
        changed = cap.changes.since(self.seen, part)
        self.seen = cap.changes.serial
        if self.colored is not None:
            self.colored.look()
        cursor = cap.cursor() if s["show_pointer"] else None
        if self._keep_on_top() or self.force:
            changed = None
        if changed is None or changed or moved or geom != self.geom \
                or cursor is not self.cursor:
            start = time.monotonic()
            repoint = moved or cursor is not self.cursor
            whole = changed is None or geom != self.geom
            self.geom = geom
            self.cursor = cursor
            self.force = True           # draw it all again if this one fails
            self._paint(part, changed, whole, repoint)
            self.force = False
            self.drawn += 1
            if DEBUG:
                self._debug_time(time.monotonic() - start)
        inside = wx <= px < wx + ww and wy <= py < wy + wh
        # Under a screen lock the view stays below it: the real pointer
        # must show there.
        self._set_pointer_hidden(inside and not cap.locked(px, py))

    def _debug_time(self, seconds):
        stats = getattr(self, "_stats", None) or [0, 0.0, time.monotonic()]
        stats[0] += 1
        stats[1] += seconds
        if time.monotonic() - stats[2] >= 5:
            print("sona-magnifier: %d pictures, %.1f ms of work each" % (
                stats[0], 1000 * stats[1] / stats[0]), file=sys.stderr, flush=True)
            stats = [0, 0.0, time.monotonic()]
        self._stats = stats

    def _geometry(self, z, full):
        cap = self.cap
        W, H = cap.width, cap.height
        # A program can say that its focus is somewhere outside the screen.
        px, py = min(max(0, self.poi[0]), W - 1), min(max(0, self.poi[1]), H - 1)
        if full:
            # The monitor that holds the point of interest: with two, the
            # view fills that one, not both with the seam in the middle.
            wx, wy, ww, wh = cap.monitor(px, py)
            vw, vh = ww / z, wh / z
            mode = self.s["tracking"]
            if mode == "proportional":
                sx = px - (px - wx) / z
                sy = py - (py - wy) / z
            elif mode == "edge":
                if self.edge_origin is None:
                    self.edge_origin = (px - vw / 2, py - vh / 2)
                ox, oy = self.edge_origin
                mx, my = vw * 0.12, vh * 0.12
                if px < ox + mx:
                    ox = px - mx
                elif px > ox + vw - mx:
                    ox = px - vw + mx
                if py < oy + my:
                    oy = py - my
                elif py > oy + vh - my:
                    oy = py - vh + my
                sx, sy = ox, oy
            else:
                sx, sy = px - vw / 2, py - vh / 2
            sx = min(max(float(wx), sx), wx + ww - vw)
            sy = min(max(float(wy), sy), wy + wh - vh)
            if mode == "edge":
                self.edge_origin = (sx, sy)
        else:
            ww = int(min(max(80, self.s["lens_width"]), W))
            wh = int(min(max(60, self.s["lens_height"]), H))
            wx = int(min(max(0, px - ww // 2), W - ww))
            wy = int(min(max(0, py - wh // 2), H - wh))
            # The point under the pointer stays exactly where it is.
            sx = px - (px - wx) / z
            sy = py - (py - wy) / z
        return (wx, wy, ww, wh, sx, sy, z)

    def _set_pointer_hidden(self, hidden):
        self.cap.set_pointer_hidden(
            "view", bool(hidden and self.s["show_pointer"] and self.win.visible))

    def _keep_on_top(self):
        """Stay above other windows (a menu that opens must be magnified, not
        cover the view), but never fight a screen lock for the top. True if
        something was in front of the view."""
        if not self.win.visible:
            return False
        toast = self.toast.win.get_visible()
        ids = {self.win.id, self.toast.id} if toast else {self.win.id}
        # Our other windows (the pointer) may be above the view.
        if self.cap.is_on_top(ids, ignore=self.cap.exclude) \
                or self.cap.locked(*self.last_pointer):
            return False
        if not self.win.raise_(self.cap.top_window(exclude=self.cap.exclude)):
            return False
        self._toast_up()
        return True

    def _toast_up(self):
        """The message belongs above the view."""
        if self.toast.win.get_visible():
            toast = self.cap.d.create_resource_object("window", self.toast.id)
            toast.configure(stack_mode=X.Above)

    # ----- the picture -----

    def _paint(self, part, changed, whole, repoint):
        """Draw what is new. part is the part of the screen that shows, and
        changed the boxes in it that changed (None: all of it). whole: draw
        the whole view. repoint: the pointer moved or looks different."""
        wx, wy, ww, wh, sx, sy, z = self.geom
        s, cap, win = self.s, self.cap, self.win
        edge = BORDER if s["mode"] == "lens" else 0
        inside = (edge, edge, ww - 2 * edge, wh - 2 * edge)
        px, py = self.last_pointer

        # Everything that needs an answer from the X server comes first, so
        # the drawing itself is one short message.
        if self.filter.is_identity:
            self._forget_colored()
        else:
            if self.colored is None or self.colored.screen[2:] != (cap.width, cap.height):
                self._forget_colored()
                self.colored = ColoredScreen(cap, win)
            self.colored.show(part, self.filter)
            cap.render.transform(self.colored.canvas.pic, 1 / z, sx, sy)
            cap.render.smooth(self.colored.canvas.pic, bool(s["smooth"]))
        self.lines = self._lines()
        ready = spot = None
        light = True
        if self.cursor is not None:
            # The pointer in the chosen style, magnified with the screen.
            k = max(1.0, float(s["pointer_size"]))
            ready = self.pictures.get(self.cursor, k * z)
            at = (px - sx) * z, (py - sy) * z
            spot = meet(ready.box(*at), inside)
            if spot is not None and ready.style == "contrast":
                c = self.cursor
                light = self._light(px - c.xhot * k, py - c.yhot * k, c.w * k, c.h * k)

        if whole:
            boxes = [(0, 0, ww, wh)]
        else:
            boxes = []
            new = [self.spot] if repoint and self.spot else []
            for x, y, w, h in changed:
                # One pixel more on each side: smooth edges reach that far.
                x0, y0 = math.floor((x - 1 - sx) * z), math.floor((y - 1 - sy) * z)
                new.append(meet(inside, (x0, y0, math.ceil((x + w + 1 - sx) * z) - x0,
                                         math.ceil((y + h + 1 - sy) * z) - y0)))
            for box in filter(None, new):
                boxes = cut(boxes, box) + [box]
            if len(boxes) > 20:
                boxes = [inside]

        if win.show(wx, wy, ww, wh):
            self._toast_up()
        if spot is not None and (repoint or any(meet(b, spot) for b in boxes)):
            # The screen under the pointer, then the pointer, then show both.
            x, y, w, h = spot
            canvas = win.draw_on(w, h)
            self._draw(canvas.pic, [spot], x, y)
            ready.draw(canvas, at[0] - x, at[1] - y, light)
            win.copy(canvas, x, y, w, h)
            boxes = cut(boxes, spot)
        self._draw(win.pic, boxes)
        self.spot = spot

    def _lines(self):
        """The lines over the screen, the top-most first: the lens's border,
        and the box around the keyboard focus."""
        _, _, ww, wh, sx, sy, z = self.geom
        lines = frame(0, 0, ww, wh, BORDER - 2, 2) if self.s["mode"] == "lens" else []
        if self.s["focus_box"] and self.focus_rect is not None:
            lines += focus_box_lines(focus_box_rect(self.focus_rect, sx, sy, z))
        return lines

    def _draw(self, dst, boxes, left=0, top=0):
        """Draw these boxes of the view, all but the pointer, every pixel
        once. dst is a picture on the X server to draw on, with its corner
        at left, top of the view."""
        render = self.cap.render
        for color, sides in self.lines:
            parts = [p for p in (meet(b, side) for b in boxes for side in sides) if p]
            if parts:
                render.fill(dst, color, [(x - left, y - top, w, h) for x, y, w, h in parts])
                for side in sides:
                    boxes = cut(boxes, side)
        if self.colored is None:
            sx, sy, z = self.geom[4:]
            self.cap.paint(dst, boxes, sx, sy, z, bool(self.s["smooth"]), left, top)
        else:
            for x, y, w, h in boxes:
                render.composite(SRC, self.colored.canvas.pic, dst,
                                 x, y, x - left, y - top, w, h)

    def _forget_colored(self):
        if self.colored is not None:
            self.colored.free()
            self.colored = None

    def _light(self, x, y, w, h):
        """Is this box of the screen light, in the colors of the view?"""
        box = meet((int(x), int(y), max(1, int(w)), max(1, int(h))),
                   (0, 0, self.cap.width, self.cap.height))
        return box is None or is_light(self.filter.apply(self.cap.grab(*box)))

    # ----- for a pointer that is drawn over the view, and not in it -----

    def draw_part(self, dst, box, left, top):
        """Draw what the view shows in this box of the real screen. dst is a
        picture on the X server, with its corner at left, top there."""
        wx, wy = self.geom[:2]
        x, y, w, h = box
        self._draw(dst, [(x - wx, y - wy, w, h)], left - wx, top - wy)

    def shows_light(self, box):
        """Is it light, what the view shows in this box of the real screen?"""
        wx, wy, _, _, sx, sy, z = self.geom
        x, y, w, h = box
        return self._light(sx + (x - wx) / z, sy + (y - wy) / z, w / z, h / z)
