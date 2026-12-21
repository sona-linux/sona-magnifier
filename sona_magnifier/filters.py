"""Color filters: invert, grayscale, high contrast color schemes.

Pictures are numpy arrays of shape (height, width, 4) in the X server's
byte order: blue, green, red, unused. Every filter is made of lookup
tables, so it is fast even on a whole screen.
"""

import numpy as np

# (id, name said and shown, text color, background color)
# A scheme with colors maps dark parts of the screen (usually text) to the
# text color and light parts (usually the page) to the background color.
SCHEMES = [
    ("normal", "Normal colors", None, None),
    ("grayscale", "Grayscale", (0, 0, 0), (255, 255, 255)),
    ("black_on_white", "Black on white, high contrast", (0, 0, 0), (255, 255, 255)),
    ("white_on_black", "White on black, high contrast", (255, 255, 255), (0, 0, 0)),
    ("yellow_on_black", "Yellow on black", (255, 255, 0), (0, 0, 0)),
    ("black_on_yellow", "Black on yellow", (0, 0, 0), (255, 255, 0)),
    ("yellow_on_blue", "Yellow on blue", (255, 255, 0), (0, 0, 140)),
    ("white_on_blue", "White on blue", (255, 255, 255), (0, 0, 140)),
    ("green_on_black", "Green on black", (0, 255, 0), (0, 0, 0)),
]

SCHEME_IDS = [s[0] for s in SCHEMES]
SCHEME_NAMES = {s[0]: s[1] for s in SCHEMES}
# The "high contrast" schemes get extra contrast of their own.
HIGH_CONTRAST_BOOST = {"black_on_white": 60, "white_on_black": 60,
                       "yellow_on_black": 50, "black_on_yellow": 50,
                       "yellow_on_blue": 50, "white_on_blue": 50,
                       "green_on_black": 50}


def _curve(contrast, brightness):
    """A 256-entry table: contrast (0 to 100+) around the middle, then
    brightness (-50 to 50)."""
    v = np.arange(256, dtype=np.float32)
    factor = 1.0 + 3.0 * max(0, contrast) / 100.0
    v = (v - 127.5) * factor + 127.5 + brightness * 2.55
    return np.clip(v, 0, 255)


class ColorFilter:
    def __init__(self, scheme="normal", invert=False, contrast=0, brightness=0):
        self.scheme = scheme if scheme in SCHEME_NAMES else "normal"
        self.invert = bool(invert)
        self.contrast = contrast
        self.brightness = brightness
        self._build()

    @property
    def is_identity(self):
        return (self.scheme == "normal" and not self.invert
                and self.contrast == 0 and self.brightness == 0)

    def _build(self):
        self.plain_invert = (self.scheme == "normal" and self.invert
                             and self.contrast == 0 and self.brightness == 0)
        if self.scheme == "normal":
            curve = _curve(self.contrast, self.brightness)
            if self.invert:
                curve = curve[::-1]
            lut = np.round(curve).astype(np.uint16)
            self.channel_lut = lut.astype(np.uint8)
            # Two bytes at a time: a table for every 16-bit pair.
            v = np.arange(65536, dtype=np.uint32)
            self.pair_lut = (lut[v & 255] | (lut[v >> 8] << 8)).astype(np.uint16)
            self.color_luts = None
            return
        fg, bg = next((s[2], s[3]) for s in SCHEMES if s[0] == self.scheme)
        contrast = self.contrast + HIGH_CONTRAST_BOOST.get(self.scheme, 0)
        light = _curve(contrast, self.brightness) / 255.0   # 0 dark, 1 light
        if self.invert:
            light = light[::-1]
        # Tables for blue, green, red, in that order.
        self.color_luts = [
            np.clip(np.round(fg[c] + (bg[c] - fg[c]) * light), 0, 255).astype(np.uint32)
            for c in (2, 1, 0)]
        # One table from brightness to the whole 32-bit pixel.
        self.pixel_lut = (self.color_luts[0] | (self.color_luts[1] << 8)
                          | (self.color_luts[2] << 16) | np.uint32(0xFF000000))
        self.channel_lut = None

    def apply(self, img):
        """Filter a (h, w, 4) uint8 picture in place and return it."""
        if self.is_identity:
            return img
        if not img.flags.c_contiguous:
            img[...] = np.ascontiguousarray(img)
        if self.plain_invert:
            words = img.view(np.uint32)
            np.bitwise_xor(words, np.uint32(0x00FFFFFF), out=words)
            return img
        if self.color_luts is None:
            pairs = img.view(np.uint16)
            np.take(self.pair_lut, pairs, out=pairs)
            return img
        b = img[..., 0].astype(np.uint16)
        g = img[..., 1].astype(np.uint16)
        r = img[..., 2].astype(np.uint16)
        lum = (r * 54 + g * 183 + b * 19) >> 8
        np.take(self.pixel_lut, lum, out=img.view(np.uint32).reshape(lum.shape))
        return img


def from_settings(s):
    return ColorFilter(s["color_scheme"], s["invert"], s["contrast"], s["brightness"])
