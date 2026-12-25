"""Sona Magnifier: the program, its settings window and its keys."""

import os
import sys
import time

import gi
gi.require_version("Gtk", "3.0")
gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gio, GLib, Gtk  # noqa: E402

from . import filters, hotkeys, pointer  # noqa: E402
from .capture import SharedScreen  # noqa: E402
from .settings import Settings, clamp_zoom, zoom_words  # noqa: E402
from .speech import Speaker  # noqa: E402
from .tracking import FocusTracker  # noqa: E402
from .view import Magnifier  # noqa: E402

APP_ID = "org.sonalinux.Magnifier"
NAME = "Sona Magnifier"

ACTIONS = {
    "toggle": "Turn the magnifier on or off",
    "on": "Turn the magnifier on",
    "off": "Turn the magnifier off",
    "zoom-in": "Zoom in",
    "zoom-out": "Zoom out",
    "view": "Switch between full screen and lens",
    "invert": "Invert colors on or off",
    "next-colors": "Next color scheme",
    "speak": "Read the highlighted text aloud (again: stop)",
    "stop-speaking": "Stop reading",
    "lens-bigger": "Make the lens bigger",
    "lens-smaller": "Make the lens smaller",
    "next-pointer": "Next pointer style",
    "pointer-bigger": "Make the pointer bigger",
    "pointer-smaller": "Make the pointer smaller",
    "settings": "Open the settings window",
    "quit": "Quit Sona Magnifier",
}

AUTOSTART = """[Desktop Entry]
Type=Application
Name=Sona Magnifier
Comment=Start the screen magnifier, or the chosen mouse pointer, at log in
Exec=sona-magnifier --login
TryExec=sona-magnifier
X-GNOME-Autostart-enabled=true
NoDisplay=true
"""


def desktop_owns_keys():
    """Sona's desktop has the Super+Alt keys itself (they run
    sona-magnifier --toggle and so on), so the magnifier leaves them alone
    there: two programs cannot both grab one key. SONA_MAGNIFIER_KEYS=own
    makes it grab them anyway; =desktop leaves them on any desktop."""
    forced = os.environ.get("SONA_MAGNIFIER_KEYS")
    if forced in ("own", "desktop"):
        return forced == "desktop"
    return "Sona" in os.environ.get("XDG_CURRENT_DESKTOP", "").split(":")


def autostart_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config")
    return os.path.join(base, "autostart", "sona-magnifier.desktop")


class App(Gtk.Application):
    def __init__(self):
        super().__init__(application_id=APP_ID,
                         flags=Gio.ApplicationFlags.HANDLES_COMMAND_LINE)
        self.settings = None
        self.window = None
        self.started = False
        self.speech_wait = None
        self.last_auto_text = None
        add = self.add_main_option
        for action, text in ACTIONS.items():
            add(action, 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE, text, None)
        add("background", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
            "Start without opening the settings window", None)
        add("login", 0, GLib.OptionFlags.NONE, GLib.OptionArg.NONE,
            "Start at log in: the chosen pointer, and the magnifier if it "
            "is set to start at log in", None)

    # ----- start -----

    def do_startup(self):
        Gtk.Application.do_startup(self)
        self.settings = Settings()
        self.speaker = Speaker(self.settings)
        self.screen = SharedScreen()
        self.magnifier = Magnifier(self.settings, self.screen)
        self.pointer = pointer.PointerOverlay(self.settings, self.screen, self.magnifier)
        self.keys = hotkeys.Hotkeys(lambda action: self.run_action(action, from_key=True))
        self.tracker = FocusTracker(
            self.magnifier.focus_moved,
            quiet=lambda: time.monotonic() - self.keys.last_activity < 0.6)
        self.settings.listeners.append(self._setting_changed)
        primary = Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY)
        primary.connect("owner-change", self._selection_changed)
        self.hold()          # keep running with no window open, for the keys

    def do_command_line(self, command_line):
        opts = command_line.get_options_dict().end().unpack()
        first = not self.started
        if first:
            self.started = True
            if self.settings["hotkeys"] and not desktop_owns_keys():
                self.keys.start()
            # The chosen pointer works whether the magnifier is on or off.
            self.pointer.update()
            self._update_tracking()
            # The log in file is written only when a setting changes, never
            # here: switched off in Startup programs, it must stay off.
            if opts.get("login"):
                # Started at log in: maybe only to draw the chosen pointer.
                if self.settings["start_at_login"]:
                    self.turn_on(say=False, at_start=True)
            elif opts.get("background"):
                if self.settings["on_at_start"]:
                    self.turn_on(say=False, at_start=True)
            elif not any(a in opts for a in ACTIONS):
                self.turn_on(say=False, at_start=True)
        quiet = opts.get("background") or opts.get("login")
        acted = False
        for action in ACTIONS:
            if opts.get(action):
                self.run_action(action)
                acted = True
        if not acted and not quiet:
            self.show_settings()
        return 0

    # ----- actions (keys, the command line and the window all use these) -----

    def run_action(self, action, from_key=False):
        s = self.settings
        m = self.magnifier
        if action == "toggle":
            self.turn_off() if m.active else self.turn_on()
        elif action == "on":
            self.turn_on()
        elif action == "off":
            self.turn_off()
        elif action in ("zoom-in", "zoom-out"):
            step = float(s["zoom_step"])
            z = s["zoom"] + (step if action == "zoom-in" else -step)
            self.set_zoom(z)
        elif action == "view":
            mode = "lens" if s["mode"] == "fullscreen" else "fullscreen"
            s.set("mode", mode)
            if not m.active and not self.turn_on(say=False):
                return
            self.tell("Lens" if mode == "lens" else "Full screen")
        elif action == "invert":
            s.set("invert", not s["invert"])
            if not self._colors_need_view():
                return
            self.tell("Inverted colors on" if s["invert"] else "Inverted colors off")
        elif action == "next-colors":
            ids = filters.SCHEME_IDS
            i = ids.index(s["color_scheme"]) if s["color_scheme"] in ids else 0
            s.set("color_scheme", ids[(i + 1) % len(ids)])
            if not self._colors_need_view():
                return
            self.tell(filters.SCHEME_NAMES[s["color_scheme"]])
        elif action == "speak":
            if self.speaker.speaking:
                self.speaker.stop()
            else:
                self.speak_selection(say_if_empty=True)
        elif action == "stop-speaking":
            self.speaker.stop()
        elif action in ("lens-bigger", "lens-smaller"):
            k = 1.2 if action == "lens-bigger" else 1 / 1.2
            screen = Gdk.Screen.get_default()
            w = int(min(screen.get_width(), max(120, s["lens_width"] * k)))
            h = int(min(screen.get_height(), max(80, s["lens_height"] * k)))
            s.set("lens_width", w)
            s.set("lens_height", h)
            if s["mode"] != "lens":
                s.set("mode", "lens")
            if not m.active and not self.turn_on(say=False):
                return
            self.tell("Lens %d by %d" % (w, h))
        elif action == "next-pointer":
            ids = pointer.STYLE_IDS
            i = ids.index(s["pointer_style"]) if s["pointer_style"] in ids else 0
            s.set("pointer_style", ids[(i + 1) % len(ids)])
            self.tell("Pointer: " + pointer.STYLE_NAMES[s["pointer_style"]])
        elif action in ("pointer-bigger", "pointer-smaller"):
            step = 0.5 if action == "pointer-bigger" else -0.5
            size = min(pointer.SIZE_MAX, max(pointer.SIZE_MIN, float(s["pointer_size"]) + step))
            s.set("pointer_size", size)
            self.tell("Pointer size " + zoom_words(size))
        elif action == "settings":
            self.show_settings()
        elif action == "quit":
            self.quit_all()

    def _colors_need_view(self):
        # At zoom 1 the full-screen view recolors the whole screen. Colors
        # only show while the magnifier is on.
        # False if it could not start (that was said).
        if not self.magnifier.active:
            return self.turn_on(say=False)
        return True

    def set_zoom(self, z):
        z = clamp_zoom(z)
        self.settings.set("zoom", z)
        if not self.magnifier.active and not self.turn_on(say=False):
            return
        self.tell("Zoom " + zoom_words(z))

    def turn_on(self, say=True, at_start=False):
        """say: also say "Magnifier on". A failure is always said, except
        at_start (started at log in): never speak over the login."""
        ok = self.magnifier.start()
        if not ok:
            text = "The magnifier could not start: %s" % self.magnifier.error
            if at_start:
                print(text, file=sys.stderr)
            else:
                self.tell(text)
            self._update_tracking()
            self._sync_window()
            return False
        elif say:
            self.tell("Magnifier on, zoom " + zoom_words(self.settings["zoom"]))
        self._update_tracking()
        self._sync_window()
        return True

    def turn_off(self, say=True):
        self.magnifier.stop()
        if say:
            self.tell("Magnifier off")
        self._update_tracking()
        self._sync_window()

    def tell(self, text):
        """Show a message in big letters, and say it if the person wants."""
        self.magnifier.toast.show(text)
        self.speaker.announce(text)

    def quit_all(self):
        self.magnifier.stop()
        self.pointer.stop()
        self.keys.stop()
        self.tracker.stop()
        self.speaker.close()
        if self.window is not None:
            self.window.destroy()
        self.release()
        self.quit()

    # ----- reading highlighted text -----

    def speak_selection(self, say_if_empty=False):
        def got_primary(clipboard, text):
            if text and text.strip():
                self.speaker.say(text)
            elif self.settings["speak_clipboard_fallback"]:
                Gtk.Clipboard.get(Gdk.SELECTION_CLIPBOARD).request_text(got_clipboard)
            elif say_if_empty:
                self.tell("Nothing is highlighted")

        def got_clipboard(clipboard, text):
            if text and text.strip():
                self.speaker.say(text)
            elif say_if_empty:
                self.tell("Nothing is highlighted")

        Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).request_text(got_primary)

    def _selection_changed(self, clipboard, event):
        if not self.settings["auto_speak_selection"]:
            return
        # Wait until the person has finished highlighting.
        if self.speech_wait:
            GLib.source_remove(self.speech_wait)
        self.speech_wait = GLib.timeout_add(700, self._auto_speak)

    def _auto_speak(self):
        self.speech_wait = None

        def got(clipboard, text):
            text = (text or "").strip()
            if text and text != self.last_auto_text:
                self.last_auto_text = text
                self.speaker.say(text)
        Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).request_text(got)
        return False

    # ----- settings that do more than change a value -----

    def _setting_changed(self, key, value):
        if key == "hotkeys":
            if value and not desktop_owns_keys():
                self.keys.start()
            else:
                self.keys.stop()
        elif key in ("follow_focus", "follow_caret", "focus_box"):
            self._update_tracking()
        elif key.startswith("speech_"):
            self.speaker.apply_voice()
        elif key == "start_at_login":
            self._update_autostart(asked=True)
        elif key in pointer.SETTINGS_KEYS:
            self._update_autostart(asked=False)

    def _update_autostart(self, asked):
        """Start at log in when the person asked for it, or when they chose
        a pointer other than the normal one (so it is there after log in,
        even with the magnifier off). Only called when one of those
        settings changes. asked: the log in setting itself was changed, so
        the file is written anew (turned on again if it was switched off in
        Startup programs). A pointer change only adds a missing file and
        never undoes a Startup programs switch."""
        path = autostart_path()
        wanted = self.settings["start_at_login"] or pointer.custom_active(self.settings)
        try:
            if wanted:
                if asked or not os.path.exists(path):
                    os.makedirs(os.path.dirname(path), exist_ok=True)
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(AUTOSTART)
            elif os.path.exists(path):
                os.remove(path)
        except OSError:
            pass

    def _update_tracking(self):
        on = self.magnifier.active
        self.tracker.set_events(on and (self.settings["follow_focus"]
                                        or self.settings["focus_box"]),
                                on and self.settings["follow_caret"])

    def _sync_window(self):
        if self.window is not None:
            self.window.refresh()

    # ----- the settings window -----

    def show_settings(self):
        if self.window is None:
            from .window import SettingsWindow
            self.window = SettingsWindow(self)
            self.window.connect("destroy", self._window_closed)
        self.window.present_now()

    def _window_closed(self, *args):
        self.window = None


def main():
    app = App()
    return app.run(sys.argv)
