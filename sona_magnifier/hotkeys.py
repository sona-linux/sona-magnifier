"""The magnifier's own keys, grabbed from the X server, so they work in
every program. All are Super (Windows key) + Alt + a key: Sona's desktop,
Linda and Orca do not use those.
"""

import time

from gi.repository import GLib
from Xlib import X, XK, display, error

SUPER_ALT = X.Mod4Mask | X.Mod1Mask

# (key names, action, what it does, as shown in the Keys list)
KEYS = [
    (["m"], "toggle", "Super+Alt+M: turn the magnifier on or off"),
    (["equal", "plus", "KP_Add"], "zoom-in", "Super+Alt+Plus (or Equals): zoom in"),
    (["minus", "KP_Subtract"], "zoom-out", "Super+Alt+Minus: zoom out"),
    (["v"], "view", "Super+Alt+V: switch between full screen and lens"),
    (["i"], "invert", "Super+Alt+I: invert colors on or off"),
    (["c"], "next-colors", "Super+Alt+C: next color scheme"),
    (["s"], "speak", "Super+Alt+S: read the highlighted text aloud; "
                     "press again to stop"),
    (["bracketright"], "lens-bigger", "Super+Alt+Right Bracket: make the lens bigger"),
    (["bracketleft"], "lens-smaller", "Super+Alt+Left Bracket: make the lens smaller"),
    (["p"], "next-pointer", "Super+Alt+P: next pointer style"),
    (["period"], "pointer-bigger", "Super+Alt+Period: make the pointer bigger"),
    (["comma"], "pointer-smaller", "Super+Alt+Comma: make the pointer smaller"),
    (["o"], "settings", "Super+Alt+O: open Sona Magnifier's settings"),
]

# Num Lock (Mod2) and Caps Lock must not stop a key from working.
_LOCKS = [0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask]


class Hotkeys:
    def __init__(self, on_action):
        self.on_action = on_action
        # When one of our keys was last pressed or let go. While a key is
        # held, the X server gives us the keyboard, and the program that had
        # it says "focused" again when it gets it back; that is not a move.
        self.last_activity = 0.0
        self.d = None
        self.watch = None
        self.bindings = {}        # keycode -> action
        self.layout = []
        self.failed = []

    def _layout(self):
        """The keycode of each of our keys, on the keyboard of now."""
        return [self.d.keysym_to_keycode(XK.string_to_keysym(name))
                for names, _, _ in KEYS for name in names]

    def start(self):
        if self.d is not None:
            return
        self.d = display.Display()
        self.layout = self._layout()
        self.failed = []
        errors = []
        self.d.set_error_handler(lambda err, req: errors.append(err))
        root = self.d.screen().root
        for names, action, _ in KEYS:
            for name in names:
                code = self.d.keysym_to_keycode(XK.string_to_keysym(name))
                if not code or code in self.bindings:
                    continue
                before = len(errors)
                for lock in _LOCKS:
                    root.grab_key(code, SUPER_ALT | lock, True,
                                  X.GrabModeAsync, X.GrabModeAsync)
                self.d.sync()
                if len(errors) > before:
                    # Another program has this key already. Give back the
                    # variants that were granted (Caps Lock, Num Lock),
                    # or the key would be swallowed while one is on.
                    for lock in _LOCKS:
                        root.ungrab_key(code, SUPER_ALT | lock)
                    self.d.sync()
                    self.failed.append(name)
                    continue
                self.bindings[code] = action
        self.d.set_error_handler(lambda err, req: None)
        self.watch = GLib.io_add_watch(self.d.fileno(), GLib.IO_IN, self._ready)

    def stop(self):
        if self.d is None:
            return
        if self.watch:
            GLib.source_remove(self.watch)
            self.watch = None
        try:
            root = self.d.screen().root
            for code in self.bindings:
                for lock in _LOCKS:
                    root.ungrab_key(code, SUPER_ALT | lock)
            self.d.close()
        except error.XError:
            pass
        self.d = None
        self.bindings = {}

    def _ready(self, *args):
        try:
            return self._events()
        except Exception:       # the X connection went away
            self.watch = None
            d, self.d, self.bindings = self.d, None, {}
            try:
                d.close()
            except Exception:
                pass
            return False

    def _events(self):
        changed = False
        while self.d is not None and self.d.pending_events():
            e = self.d.next_event()
            if e.type == X.MappingNotify and e.request == X.MappingKeyboard:
                # The first key pressed on another keyboard brings this too,
                # and right behind it that key press, which must not be lost.
                self.d.refresh_keyboard_mapping(e)
                changed = True
                continue
            if e.type not in (X.KeyPress, X.KeyRelease):
                continue
            action = self.bindings.get(e.detail)
            if not action:
                continue
            self.last_activity = time.monotonic()
            if e.type == X.KeyPress and (e.state & SUPER_ALT) == SUPER_ALT:
                self.on_action(action)
        if changed and self.d is not None and self._layout() != self.layout:
            # The keys sit on other keycodes now. Grab them again.
            self.stop()
            self.start()
            return False            # start() made a new watch
        return True
