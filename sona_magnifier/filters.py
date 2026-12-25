"""Color filters: invert, grayscale, high contrast color schemes, and
corrections for color blindness.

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
    # For color blindness: the colors moved so that the ones a person
    # can't tell apart look different (see MATRICES below).
    ("deuteranopia", "Color blindness, red and green, green weak", None, None),
    ("protanopia", "Color blindness, red and green, red weak", None, None),
    ("tritanopia", "Color blindness, blue and yellow", None, None),
]

SCHEME_IDS = [s[0] for s in SCHEMES]
SCHEME_NAMES = {s[0]: s[1] for s in SCHEMES}
# The "high contrast" schemes get extra contrast of their own.
HIGH_CONTRAST_BOOST = {"black_on_white": 60, "white_on_black": 60,
                       "yellow_on_black": 50, "black_on_yellow": 50,
                       "yellow_on_blue": 50, "white_on_blue": 50,
                       "green_on_black": 50}


def _correction(simulation, shift):
    """The color-blindness correction (Fidaner, Lin and Ozguven's
    daltonization): what the person can't see (the picture minus how it
    looks to them, Machado, Oliveira and Fernandes, 2009, full strength) is
    moved into colors they can see. In red, green, blue order."""
    s = np.array(simulation, dtype=np.float64)
    e = np.array(shift, dtype=np.float64)
    return np.eye(3) + e @ (np.eye(3) - s)


# Red, green and blue (rows) from red, green and blue (columns).
_RED_GREEN_SHIFT = [[0, 0, 0], [0.7, 1, 0], [0.7, 0, 1]]
_BLUE_YELLOW_SHIFT = [[1, 0, 0.7], [0, 1, 0.7], [0, 0, 0]]
MATRICES = {
    "deuteranopia": _correction([[0.367322, 0.860646, -0.227968],
                                 [0.280085, 0.672501, 0.047413],
                                 [-0.011820, 0.042940, 0.968881]], _RED_GREEN_SHIFT),
    "protanopia": _correction([[0.152286, 1.052583, -0.204868],
                               [0.114503, 0.786281, 0.099216],
                               [-0.003882, -0.048116, 1.051998]], _RED_GREEN_SHIFT),
    "tritanopia": _correction([[1.255528, -0.076749, -0.178779],
                               [-0.078411, 0.930809, 0.147602],
                               [0.004733, 0.691367, 0.303900]], _BLUE_YELLOW_SHIFT),
}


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
        if self.scheme in MATRICES:
            # Each color out is a sum of the three in, each through its own
            # table (contrast, brightness and invert first).
            curve = _curve(self.contrast, self.brightness)
            if self.invert:
                curve = curve[::-1]
            m = MATRICES[self.scheme]
            self.matrix_luts = [[np.round(m[c][k] * curve).astype(np.int32) for k in range(3)]
                                for c in range(3)]
            self.channel_lut = self.color_luts = None
            return
        self.matrix_luts = None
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
        if getattr(self, "matrix_luts", None) is not None:
            b, g, r = img[..., 0], img[..., 1], img[..., 2]
            t = self.matrix_luts
            out = [np.clip(t[c][0][r] + t[c][1][g] + t[c][2][b], 0, 255).astype(np.uint8)
                   for c in range(3)]
            img[..., 2], img[..., 1], img[..., 0] = out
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
