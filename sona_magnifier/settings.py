"""Sona Magnifier's settings: one JSON file in the person's config folder."""

import json
import os

DEFAULTS = {
    # The view
    "mode": "fullscreen",          # "fullscreen" or "lens"
    "zoom": 2.0,
    "zoom_step": 0.5,
    "lens_width": 600,
    "lens_height": 340,
    "tracking": "center",          # "center", "edge" or "proportional"
    "smooth": True,
    "show_pointer": True,
    "pointer_size": 1.0,           # 1 is the normal size; also on top of the zoom
    "pointer_style": "system",     # see pointer.STYLES
    "pointer_color": "yellow",     # for the "one color" style
    "pointer_outline_color": "black",
    "pointer_outline_width": 3,    # pixels at size 1
    "frame_rate": 90,              # at most this many updates per second. On
                                   # a 144 Hz monitor that makes 72: smooth,
                                   # and a hot laptop is not slowed by it.
    # Colors
    "invert": False,
    "color_scheme": "normal",
    "contrast": 0,                 # 0 to 100
    "brightness": 0,               # -50 to 50
    # Following
    "follow_mouse": True,
    "follow_focus": True,
    "follow_caret": True,
    # A yellow and black box around the keyboard focus, in the magnified view.
    "focus_box": False,
    # Speech
    "speak_changes": True,
    "auto_speak_selection": False,
    "speak_clipboard_fallback": True,
    "speech_module": "",
    "speech_voice": "",
    "speech_rate": 0,
    "speech_pitch": 0,
    "speech_volume": 100,
    # Start and keys
    "hotkeys": True,
    # Off: started with the desktop (Sona's desktop does), the magnifier
    # waits with magnification off until Super+Alt+M.
    "on_at_start": False,
    "start_at_login": False,
}

ZOOM_MIN = 1.0
ZOOM_MAX = 32.0


def config_dir():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(
        os.path.expanduser("~"), ".config")
    return os.path.join(base, "sona-magnifier")


def settings_path():
    return os.path.join(config_dir(), "settings.json")


class Settings(dict):
    """A dict of settings that knows how to load and save itself."""

    def __init__(self):
        super().__init__(DEFAULTS)
        self.listeners = []
        self.load()

    def load(self):
        try:
            with open(settings_path(), encoding="utf-8") as f:
                saved = json.load(f)
        except (OSError, ValueError):
            return
        if not isinstance(saved, dict):
            return          # a damaged file must not stop the magnifier
        for key, value in saved.items():
            if key in DEFAULTS and isinstance(value, type(DEFAULTS[key])) \
                    or (key in DEFAULTS and isinstance(DEFAULTS[key], float)
                        and isinstance(value, int)):
                self[key] = value
        self["zoom"] = clamp_zoom(float(self["zoom"]))

    def save(self):
        """Only what differs from the defaults is kept, so a better default
        in a later version still reaches everyone who never changed it.
        False if it could not be written (a full or read-only home)."""
        changed = {k: v for k, v in self.items() if DEFAULTS.get(k) != v}
        try:
            os.makedirs(config_dir(), exist_ok=True)
            path = settings_path()
            tmp = path + ".new"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(changed, f, indent=2, sort_keys=True)
                f.write("\n")
            os.replace(tmp, path)
            return True
        except OSError:
            return False

    def set(self, key, value):
        """Change a setting, save it, and tell everyone who listens."""
        if self.get(key) == value:
            return
        self[key] = value
        self.save()
        for listener in list(self.listeners):
            listener(key, value)


def clamp_zoom(z):
    return max(ZOOM_MIN, min(ZOOM_MAX, round(z, 2)))


def zoom_words(z):
    """How a zoom level is said: "2 times", "2.5 times"."""
    text = ("%.2f" % z).rstrip("0").rstrip(".")
    return "%s times" % text
