"""Following the focus, with a stand-in for the accessibility bus."""

import os
import time
from types import SimpleNamespace

from sona_magnifier import tracking


class Tracker(tracking.FocusTracker):
    """Hears what we write, instead of what a helper program says."""

    def __init__(self, **more):
        self.points = []
        super().__init__(lambda *point: self.points.append(point), **more)
        read, self.write = os.pipe()
        self.proc = SimpleNamespace(stdout=os.fdopen(read, "rb"))
        os.set_blocking(read, False)

    def says(self, text):
        os.write(self.write, text.encode())
        assert self._heard()


def test_of_several_at_once_only_the_newest_counts():
    t = Tracker()
    t.says("focus 1 2 1.1 0 1 2 2\nfocus 10 20 1.5 5 15 10 11\ncaret 3 4 1.6\ncaret 30 40 1.75\n")
    # The newest comes last. The focus box must know where the focus is,
    # also when the text cursor has moved since.
    assert t.points == [(10, 20, "focus", 1.5, (5, 15, 10, 11)), (30, 40, "caret", 1.75, None)]
    t.says("caret 1 1 2.0\nfocus 2 2 2.1 1 1 2 2\n")
    assert [p[2] for p in t.points[2:]] == ["caret", "focus"]


def test_half_a_line_waits_for_the_rest():
    t = Tracker()
    t.says("focus 10 2")
    assert t.points == []
    t.says("0 1.5 5 15 10 11\nnonsense\nfocus 1 2 x\n")
    assert t.points == [(10, 20, "focus", 1.5, (5, 15, 10, 11))]


def test_a_magnifier_key_is_not_a_move_of_the_focus():
    t = Tracker(quiet=lambda when: when < 5)
    t.says("focus 10 20 4.9 5 15 10 11\n")
    assert t.points == []
    t.says("caret 1 2 4.9\nfocus 10 20 4.9 5 15 10 11\n")
    assert t.points == [(1, 2, "caret", 4.9, None)]


class Focus:
    """Something that gets the keyboard focus, in a program that needs some
    time to say where that is."""

    type = "object:state-changed:focused"
    detail1 = 1

    def __init__(self, x, seconds=0.0):
        self.source = self
        self.x, self.seconds = x, seconds

    def get_process_id(self):
        return 1

    def get_component_iface(self):
        return self

    def get_extents(self, kind):
        time.sleep(self.seconds)
        return SimpleNamespace(x=self.x, y=0, width=20, height=20)


def listener():
    told = []
    atspi = SimpleNamespace(CoordType=SimpleNamespace(SCREEN=0))
    li = tracking._Listener(atspi, 99999, lambda wait, *what: li.waiting.append(what))
    li.tell = lambda kind, x, y, when, rect=(): told.append((kind, x, when, rect))
    li.waiting = []
    return li, told


def test_the_same_focus_is_told_once():
    li, told = listener()
    button = Focus(100)
    li.event(button)
    li.event(button)
    assert [(t[0], t[1], t[3]) for t in told] == [(b"focus", 110, (100, 0, 20, 20))]


def test_something_so_new_that_it_has_no_place_is_asked_again():
    li, told = listener()
    start = time.monotonic()
    new = Focus(-2 ** 31)
    li.event(new)
    assert not told
    time.sleep(0.06)
    new.x = 300
    (look, *args), = li.waiting
    look(*args)
    # It got the focus then, and not now: the mouse may have moved since.
    assert [(t[0], t[1], round(t[2] - start, 1)) for t in told] == [(b"focus", 310, 0.0)]


def test_nobody_asks_again_when_the_focus_is_somewhere_else():
    li, told = listener()
    li.event(Focus(-2 ** 31))
    li.event(Focus(500))
    (look, *args), = li.waiting
    look(*args)
    assert len(li.waiting) == 1 and [t[1] for t in told] == [510]


def test_what_never_gets_a_place_is_given_up():
    li, told = listener()
    li.event(Focus(-2 ** 31))
    for look, *args in li.waiting:      # it grows meanwhile
        look(*args)
    assert len(li.waiting) < 6 and not told


def test_a_line_is_written_as_it_is_read(monkeypatch):
    t = Tracker()
    li = tracking._Listener(None, 1, None)
    monkeypatch.setattr(tracking.os, "write", lambda fd, line, write=os.write: write(t.write, line))
    li.tell(b"focus", -7, 20, 12.34567, (-17, 10, 20, 20))
    li.tell(b"caret", 3, 4, 13.0)
    monkeypatch.undo()
    assert t._heard()
    assert t.points == [(-7, 20, "focus", 12.3457, (-17, 10, 20, 20)), (3, 4, "caret", 13.0, None)]


def test_what_waited_for_a_slow_program_is_not_dated_too_late():
    li, told = listener()
    start = time.monotonic()
    li.event(Focus(100, 0.2))           # a program that does not answer at once
    li.event(Focus(200))                # these two were waiting meanwhile
    li.event(Focus(300))
    assert [round(t[2] - start, 1) for t in told] == [0.0, 0.0, 0.0]
    time.sleep(0.05)
    li.event(Focus(400))
    assert told[-1][2] - start > 0.2
