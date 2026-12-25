"""Following the keyboard focus and the text cursor (caret), through the
accessibility bus (AT-SPI). This only listens; it changes nothing, and it
works whether or not a screen reader is running.
"""

import os

try:
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
except (ImportError, ValueError):
    Atspi = None


class FocusTracker:
    def __init__(self, on_point, quiet=lambda: False):
        """on_point(x, y, kind) is called with a point on the screen to show;
        kind is "focus" or "caret"."""
        self.on_point = on_point
        self.quiet = quiet          # True while focus changes are not real moves
        self.listener = None
        self.events = set()
        self.pid = os.getpid()
        # The last place reported, so the same focus is not followed twice.
        # (Pressing a magnifier key takes the keyboard for a moment; when it
        # comes back, the program says "focused" again for the same thing.)
        self.last_focus = None
        self.last_caret = None

    @property
    def available(self):
        return Atspi is not None

    def set_events(self, focus, caret):
        if Atspi is None:
            return
        wanted = set()
        if focus:
            wanted.add("object:state-changed:focused")
        if caret:
            wanted.add("object:text-caret-moved")
        if wanted == self.events:
            return
        try:
            if self.listener is None:
                Atspi.init()
                # Never wait long for a program that does not answer.
                Atspi.set_timeout(400, 4000)
                self.listener = Atspi.EventListener.new(self._event)
            for ev in self.events - wanted:
                self.listener.deregister(ev)
            for ev in wanted - self.events:
                self.listener.register(ev)
            self.events = wanted
        except Exception:
            self.events = set()

    def stop(self):
        self.set_events(False, False)

    def _event(self, event):
        try:
            src = event.source
            if src is None or src.get_process_id() == self.pid:
                return
            if event.type.startswith("object:state-changed:focused"):
                if not event.detail1:
                    return
                comp = src.get_component_iface()
                if comp is None:
                    return
                r = comp.get_extents(Atspi.CoordType.SCREEN)
                if r.width <= 0 or r.height <= 0 or r.width > 4000:
                    return
                here = (src, r.x, r.y, r.width, r.height)
                if here == self.last_focus:
                    return
                self.last_focus = here
                if self.quiet():
                    return
                # Show the start of large things (a whole document), the
                # middle of small ones (a button).
                x = r.x + min(r.width, 300) // 2
                y = r.y + min(r.height, 200) // 2
                self.on_point(x, y, "focus", (r.x, r.y, r.width, r.height))
            elif event.type.startswith("object:text-caret-moved"):
                text = src.get_text_iface()
                if text is None:
                    return
                offset = max(0, event.detail1)
                r = text.get_character_extents(offset, Atspi.CoordType.SCREEN)
                if (r.width <= 0 and r.height <= 0) and offset > 0:
                    # At the end of the text there is no character; use the last.
                    r = text.get_character_extents(offset - 1, Atspi.CoordType.SCREEN)
                    r.x += r.width
                if r.height <= 0 or (r.x == 0 and r.y == 0):
                    return
                here = (src, offset, r.x, r.y)
                if here == self.last_caret:
                    return
                self.last_caret = here
                self.on_point(r.x, r.y + r.height // 2, "caret")
        except Exception:
            pass
