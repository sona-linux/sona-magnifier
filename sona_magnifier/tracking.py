"""Following the keyboard focus and the text cursor (caret), through the
accessibility bus (AT-SPI). This only listens; it changes nothing, and it
works whether or not a screen reader is running.

The listening is done by a small helper program of its own (this file, run
with "python -m sona_magnifier.tracking"). To learn where the focus is on
the screen it must ask the program that has it, and a program that is
starting or busy can take seconds to answer. The helper waits; the
magnifier never does, and keeps following the mouse meanwhile.
"""

import ctypes
import os
import signal
import subprocess
import sys
import time


def _atspi():
    try:
        import gi
        gi.require_version("Atspi", "2.0")
        from gi.repository import Atspi
        return Atspi
    except (ImportError, ValueError):
        return None


class FocusTracker:
    """The magnifier's side: starts the helper, and hears from it."""

    def __init__(self, on_point, quiet=lambda when: False):
        """on_point(x, y, kind, when, rect) is called with a point on the
        screen to show; kind is "focus" or "caret", when is time.monotonic()
        at the moment it happened, and rect is all of what has the focus: x,
        y, width, height (None for a caret). quiet(when): focus changes were
        not real moves at that time."""
        self.on_point = on_point
        self.quiet = quiet
        self.events = ()
        self.proc = None
        self.watch = None
        self.rest = b""
        self.again = None           # the timer that starts the helper again
        self.failures = 0
        self.started = 0.0

    def set_events(self, focus, caret):
        wanted = tuple(name for name, on in (("focus", focus), ("caret", caret)) if on)
        if wanted == self.events:
            return
        self.events = wanted
        self.failures = 0
        self._end_helper()
        if wanted:
            self._start_helper()

    def stop(self):
        self.set_events(False, False)

    def _start_helper(self):
        from gi.repository import GLib
        self.again = None
        self.started = time.monotonic()
        # The helper must find the same Python modules as this program.
        env = dict(os.environ, PYTHONPATH=os.pathsep.join(
            os.path.abspath(p) for p in sys.path if p))
        try:
            self.proc = subprocess.Popen(
                [sys.executable, "-m", "sona_magnifier.tracking", str(os.getpid()), *self.events],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, env=env, cwd="/")
        except OSError as exc:
            print("sona-magnifier: cannot follow the focus: %s" % exc, file=sys.stderr)
            return False
        fd = self.proc.stdout.fileno()
        os.set_blocking(fd, False)
        self.rest = b""
        self.watch = GLib.io_add_watch(fd, GLib.PRIORITY_DEFAULT,
                                       GLib.IO_IN | GLib.IO_HUP, self._heard)
        return False

    def _end_helper(self):
        from gi.repository import GLib
        if self.again:
            GLib.source_remove(self.again)
            self.again = None
        if self.watch:
            GLib.source_remove(self.watch)
            self.watch = None
        proc, self.proc = self.proc, None
        if proc is not None:
            proc.stdin.close()
            proc.stdout.close()
            proc.terminate()
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()

    def _heard(self, *args):
        from gi.repository import GLib
        try:
            data = os.read(self.proc.stdout.fileno(), 65536)
        except BlockingIOError:
            return True
        if not data:                # it ended by itself
            self.watch = None
            self._end_helper()
            if time.monotonic() - self.started > 60:
                self.failures = 0       # it had worked, so try again as new
            self.failures += 1
            if self.events and self.failures <= 5:
                self.again = GLib.timeout_add_seconds(2 * self.failures, self._start_helper)
            return False
        lines = (self.rest + data).split(b"\n")
        self.rest = lines.pop()
        # Of several at once, only the last one of each kind matters.
        newest = {}
        for line in lines:
            try:
                kind, x, y, when, *rect = line.split()
                point = int(x), int(y), kind.decode(), float(when), tuple(map(int, rect)) or None
            except ValueError:
                continue
            if not (kind == b"focus" and self.quiet(point[3])):
                newest.pop(kind, None)
                newest[kind] = point
        for point in newest.values():
            self.on_point(*point)
        return True


# While GTK has not given a thing its place yet, it says that it is some two
# billion pixels off the screen.
NOWHERE = -10 ** 6


class _Listener:
    """The helper's side: hears the events, and writes a line for each new
    place: focus or caret, x, y, and when it happened. For the focus also
    all of the thing that has it: x, y, width, height."""

    def __init__(self, atspi, magnifier_pid, later):
        """later(milliseconds, what, ...) does what, after that time."""
        self.Atspi = atspi
        self.magnifier_pid = magnifier_pid
        self.later = later
        self.focused = None         # what said last that it has the focus
        # The last place reported, so the same focus is not followed twice.
        # (Pressing a magnifier key takes the keyboard for a moment; when it
        # comes back, the program says "focused" again for the same thing.)
        self.last_focus = None
        self.last_caret = None
        self.done = 0.0             # when the last event was dealt with
        self.held_up = None         # since when a program kept us waiting

    def tell(self, kind, x, y, when, rect=()):
        try:
            os.write(1, b"%s %d %d %.4f%s\n" % (
                kind, x, y, when, b"".join(b" %d" % v for v in rect)))
        except OSError:
            os._exit(0)             # the magnifier has ended

    def event(self, event):
        now = time.monotonic()
        if now - self.done > 0.02:
            self.held_up = None     # nothing was waiting any more
        # What comes right after a long wait for a program happened during
        # that wait: count it from the start of it, not from now.
        self._look(event, now if self.held_up is None else self.held_up)
        self.done = time.monotonic()
        if self.held_up is None and self.done - now > 0.05:
            self.held_up = now

    def _look_at_focus(self, src, when, wait=40):
        """Where is the thing that has the focus? (Unless that is something
        else by now.)"""
        try:
            comp = src.get_component_iface() if src is self.focused else None
            if comp is None:
                return
            r = comp.get_extents(self.Atspi.CoordType.SCREEN)
            if r.width <= 0 or r.height <= 0 or r.x < NOWHERE:
                # It is so new that it has no place yet. Ask again soon.
                if wait < 500:
                    self.later(wait, self._look_at_focus, src, when, 2 * wait)
                return
            here = (src, r.x, r.y, r.width, r.height)
            if here == self.last_focus or r.width > 4000:
                return
            self.last_focus = here
            # Show the start of large things (a whole document), the
            # middle of small ones (a button).
            self.tell(b"focus", r.x + min(r.width, 300) // 2,
                      r.y + min(r.height, 200) // 2, when,
                      (r.x, r.y, r.width, r.height))
        except Exception:
            pass                    # it is gone, or its program is

    def _look(self, event, when):
        screen = self.Atspi.CoordType.SCREEN
        try:
            src = event.source
            if src is None or src.get_process_id() == self.magnifier_pid:
                return
            if event.type.startswith("object:state-changed:focused"):
                if event.detail1:
                    self.focused = src
                    self._look_at_focus(src, when)
            elif event.type.startswith("object:text-caret-moved"):
                text = src.get_text_iface()
                if text is None:
                    return
                offset = max(0, event.detail1)
                r = text.get_character_extents(offset, screen)
                if (r.width <= 0 and r.height <= 0) and offset > 0:
                    # At the end of the text there is no character; use the last.
                    r = text.get_character_extents(offset - 1, screen)
                    r.x += r.width
                if r.height <= 0 or r.x < NOWHERE or (r.x == 0 and r.y == 0):
                    return
                here = (src, offset, r.x, r.y)
                if here == self.last_caret:
                    return
                self.last_caret = here
                self.tell(b"caret", r.x, r.y + r.height // 2, when)
        except Exception:
            pass


def helper(magnifier_pid, events):
    # End with the magnifier, however it ends.
    try:
        ctypes.CDLL(None).prctl(1, signal.SIGTERM)      # PR_SET_PDEATHSIG
    except (OSError, AttributeError):
        pass
    if os.getppid() != magnifier_pid:
        return 0
    Atspi = _atspi()
    if Atspi is None:
        print("sona-magnifier: no AT-SPI, so the focus is not followed", file=sys.stderr)
        signal.pause()
    from gi.repository import GLib
    loop = GLib.MainLoop()
    # The magnifier never writes here; this says that it closed its side.
    GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP,
                      lambda *a: loop.quit())
    Atspi.init()
    # Do not wait long for a program that does not answer.
    Atspi.set_timeout(400, 4000)
    listener = Atspi.EventListener.new(
        _Listener(Atspi, magnifier_pid, GLib.timeout_add).event)
    if "focus" in events:
        listener.register("object:state-changed:focused")
    if "caret" in events:
        listener.register("object:text-caret-moved")
    loop.run()
    return 0


if __name__ == "__main__":
    sys.exit(helper(int(sys.argv[1]), sys.argv[2:]))
