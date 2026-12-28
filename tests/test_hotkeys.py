"""The magnifier's keys, with a stand-in for the X server."""

from types import SimpleNamespace

from Xlib import X, XK

from sona_magnifier.hotkeys import KEYS, SUPER_ALT, Hotkeys


class Keyboard:
    """Its keys have the keycodes 8, 9, 10... in the order of KEYS."""

    def __init__(self, *events):
        self.events, self.shift, self.said = list(events), 0, []
        self.codes = {XK.string_to_keysym(name): 8 + n for n, name in enumerate(
            name for names, _, _ in KEYS for name in names)}

    def keysym_to_keycode(self, keysym):
        return self.codes[keysym] + self.shift

    def refresh_keyboard_mapping(self, event):
        self.shift = event.shift

    def pending_events(self):
        return len(self.events)

    def next_event(self):
        return self.events.pop(0)


def mapping(shift):
    return SimpleNamespace(type=X.MappingNotify, request=X.MappingKeyboard, shift=shift)


def press(name):
    code = Keyboard().codes[XK.string_to_keysym(name)]
    return SimpleNamespace(type=X.KeyPress, detail=code, state=SUPER_ALT)


def hears(*events):
    """What is done for these events, that all wait already."""
    done = []
    keys = Hotkeys(done.append)
    keys.d = Keyboard(*events)
    keys.layout = keys._layout()
    keys.bindings = {keys.d.codes[XK.string_to_keysym(name)]: action
                     for names, action, _ in KEYS for name in names}
    keys.stop, keys.start = lambda: done.append("let go"), lambda: done.append("grab")
    return keys._events(), done


def test_a_key_that_comes_with_another_keyboard_counts():
    assert hears(mapping(0), press("i"), mapping(0), press("c")) == (
        True, ["invert", "next-colors"])


def test_another_layout_moves_the_keys():
    assert hears(mapping(3), press("i")) == (False, ["invert", "let go", "grab"])
