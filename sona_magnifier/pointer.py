"""Pointer styles: a bigger pointer, an outline, one color, the opposite
of the background, or an inverting pointer that shows the opposite colors
of whatever is under it (text, pictures, anything).

The pointer keeps its shape from the program under it (the arrow, the
text cursor, the hand on a link), and only changes how it looks.

It works on its own, with the magnifier on or off: the real pointer is
hidden and this one is drawn in a small window that follows the mouse and
lets every click through. Inside the magnified view, the view draws the
same pointer, magnified.
"""

import math
import time

import cairo
import numpy as np
from gi.repository import Gdk, GLib, Gtk

STYLES = [
    ("system", "Normal pointer"),
    ("outline", "Normal pointer with an outline"),
    ("color", "One color, with an outline"),
    ("contrast", "Opposite of the background: black on light, white on dark"),
    ("invert", "Inverting: the opposite colors of what is under it"),
]
STYLE_IDS = [s[0] for s in STYLES]
STYLE_NAMES = dict(STYLES)

COLORS = [
    ("black", "Black", (0.0, 0.0, 0.0)),
    ("white", "White", (1.0, 1.0, 1.0)),
    ("yellow", "Yellow", (1.0, 1.0, 0.0)),
    ("orange", "Orange", (1.0, 0.55, 0.0)),
    ("red", "Red", (1.0, 0.0, 0.0)),
    ("magenta", "Pink", (1.0, 0.0, 1.0)),
    ("green", "Green", (0.0, 0.85, 0.0)),
    ("cyan", "Light blue", (0.0, 1.0, 1.0)),
    ("blue", "Blue", (0.0, 0.25, 1.0)),
]
COLOR_IDS = [c[0] for c in COLORS]
COLOR_NAMES = {c[0]: c[1] for c in COLORS}
COLOR_RGB = {c[0]: c[2] for c in COLORS}

SIZE_MIN, SIZE_MAX = 1.0, 8.0


def custom_active(s):
    """Is the pointer anything other than the normal one?"""
    return s["pointer_style"] != "system" or float(s["pointer_size"]) != 1.0


def is_light(img):
    """Is this (h, w, 4) B, G, R picture light on the whole?"""
    if img is None or img.size == 0:
        return True
    lum = (img[..., 2].astype(np.uint32) * 54 + img[..., 1].astype(np.uint32) * 183
           + img[..., 0].astype(np.uint32) * 19) >> 8
    return float(lum.mean()) >= 128


def _dilate(m, r):
    """Grow a 0..1 mask by r pixels (a rounded shape: cross and square
    steps in turn)."""
    for i in range(int(r)):
        out = m.copy()
        np.maximum(out[1:], m[:-1], out=out[1:])
        np.maximum(out[:-1], m[1:], out=out[:-1])
        if i % 2:
            m2 = out.copy()
            np.maximum(out[:, 1:], m2[:, :-1], out=out[:, 1:])
            np.maximum(out[:, :-1], m2[:, 1:], out=out[:, :-1])
        else:
            np.maximum(out[:, 1:], m[:, :-1], out=out[:, 1:])
            np.maximum(out[:, :-1], m[:, 1:], out=out[:, :-1])
        m = out
    return m


def _surface(rgba):
    """A float (h, w, 4) premultiplied red, green, blue, alpha array as a
    cairo ARGB32 surface (and the array that holds its pixels)."""
    h, w = rgba.shape[:2]
    buf = np.empty((h, w, 4), np.uint8)
    buf[..., 0] = np.clip(rgba[..., 2] * 255 + 0.5, 0, 255)
    buf[..., 1] = np.clip(rgba[..., 1] * 255 + 0.5, 0, 255)
    buf[..., 2] = np.clip(rgba[..., 0] * 255 + 0.5, 0, 255)
    buf[..., 3] = np.clip(rgba[..., 3] * 255 + 0.5, 0, 255)
    surf = cairo.ImageSurface.create_for_data(memoryview(buf), cairo.FORMAT_ARGB32, w, h, w * 4)
    return surf, buf


def _layer(color, alpha):
    out = np.empty(alpha.shape + (4,), np.float32)
    for c in range(3):
        out[..., c] = color[c] * alpha
    out[..., 3] = alpha
    return out


def _over(top, bottom):
    return top + bottom * (1.0 - top[..., 3:4])


class Parts:
    """A pointer made ready for drawing at one size."""

    def __init__(self, cursor, scale, s):
        w0, h0, xhot, yhot, pixels = cursor
        style = s["pointer_style"] if s["pointer_style"] in STYLE_NAMES else "system"
        self.style = style
        outline = 0.0
        if style in ("outline", "color", "invert"):
            outline = max(0.0, float(s["pointer_outline_width"])) * scale
        elif style == "contrast":
            outline = max(1.5, float(s["pointer_outline_width"])) * scale
        r = int(math.ceil(outline))
        pad = r + 2
        sw, sh = int(math.ceil(w0 * scale)), int(math.ceil(h0 * scale))
        W, H = sw + 2 * pad, sh + 2 * pad
        self.w, self.h = W, H
        self.hx, self.hy = pad + xhot * scale, pad + yhot * scale

        # The program's pointer, made bigger.
        src_buf = np.ascontiguousarray(pixels.astype(np.uint32))
        src = cairo.ImageSurface.create_for_data(
            memoryview(src_buf.view(np.uint8)), cairo.FORMAT_ARGB32, w0, h0, w0 * 4)
        big = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
        cr = cairo.Context(big)
        cr.translate(pad, pad)
        cr.scale(scale, scale)
        cr.set_source_surface(src, 0, 0)
        cr.get_source().set_filter(cairo.FILTER_GOOD if scale < 3 else cairo.FILTER_BILINEAR)
        cr.paint()
        big.flush()
        stride = big.get_stride()
        raw = np.ndarray((H, stride // 4, 4), np.uint8, big.get_data())[:, :W].astype(np.float32) / 255
        # raw is B, G, R, A (premultiplied); make it R, G, B, A.
        own = raw[..., [2, 1, 0, 3]]
        if style == "system":
            a = own[..., 3]
        else:
            # Leave out the cursor theme's soft shadow: grown into an
            # outline or filled with a color it would be a gray haze.
            a = np.clip((own[..., 3] - 0.35) / 0.3, 0.0, 1.0)
            own = own * a[..., None]
        ring = _dilate(a, r) if r else np.zeros_like(a)
        ring_rgb = COLOR_RGB.get(s["pointer_outline_color"], (0, 0, 0))
        fill_rgb = COLOR_RGB.get(s["pointer_color"], (1, 1, 0))

        self.union = np.maximum(a, ring)
        self.keep = []           # arrays that hold surface pixels
        if style == "contrast":
            dark = _over(_layer((0, 0, 0), a), _layer((1, 1, 1), ring))
            light = _over(_layer((1, 1, 1), a), _layer((0, 0, 0), ring))
            self.dark, b1 = _surface(dark)        # for light backgrounds
            self.light, b2 = _surface(light)      # for dark backgrounds
            self.keep += [b1, b2]
        elif style == "invert":
            ring_only = _layer(ring_rgb, ring * (1.0 - a))
            self.ring, b1 = _surface(ring_only)
            stride8 = cairo.ImageSurface.format_stride_for_width(cairo.FORMAT_A8, W)
            mbuf = np.zeros((H, stride8), np.uint8)
            mbuf[:, :W] = np.clip(a * 255 + 0.5, 0, 255)
            self.mask = cairo.ImageSurface.create_for_data(
                memoryview(mbuf), cairo.FORMAT_A8, W, H, stride8)
            self.keep += [b1, mbuf]
        else:
            inner = _layer(fill_rgb, a) if style == "color" else own
            img = _over(inner, _layer(ring_rgb, ring)) if r else inner
            self.static, b1 = _surface(img)
            self.keep.append(b1)
        self.keep.append(big)

    def draw(self, cr, x, y, light_background=True):
        """Draw with the hot spot at x, y (device pixels)."""
        ox, oy = x - self.hx, y - self.hy
        if self.style == "invert":
            cr.set_source_surface(self.ring, ox, oy)
            cr.paint()
            cr.save()
            cr.set_operator(cairo.OPERATOR_DIFFERENCE)
            cr.set_source_rgb(1, 1, 1)
            cr.mask_surface(self.mask, ox, oy)
            cr.restore()
        elif self.style == "contrast":
            cr.set_source_surface(self.dark if light_background else self.light, ox, oy)
            cr.paint()
        else:
            cr.set_source_surface(self.static, ox, oy)
            cr.paint()

    def shape_region(self):
        """Where this pointer has any color, as a cairo region."""
        mask = (self.union > 0.01).astype(np.uint8) * 255
        W, H = self.w, self.h
        buf = np.zeros((H, W, 4), np.uint8)
        buf[..., 3] = mask
        surf = cairo.ImageSurface.create_for_data(memoryview(buf), cairo.FORMAT_ARGB32, W, H, W * 4)
        return Gdk.cairo_region_create_from_surface(surf)


SETTINGS_KEYS = ("pointer_style", "pointer_size", "pointer_color",
                 "pointer_outline_color", "pointer_outline_width")


_lock_seen = {}


def screen_locked(cap):
    """Is a window that is not ours, with no window manager (a screen
    lock), on top and covering the screen? Looked at four times a second."""
    now = time.monotonic()
    seen = _lock_seen.get(id(cap))
    if seen is not None and now - seen[0] < 0.25:
        return seen[1]
    top = cap.top_window(exclude=cap.exclude)
    info = cap.windows.get(top)
    locked = bool(info is not None and info.override and cap.covers_screen(top))
    _lock_seen[id(cap)] = (now, locked)
    return locked


class PartsCache:
    """Builds a pointer again only when its picture, size or style changed."""

    def __init__(self, settings):
        self.s = settings
        self.key = None
        self.parts = None

    def get(self, cursor, cursor_serial, scale):
        if cursor is None:
            return None
        key = (cursor_serial, round(scale, 3)) + tuple(self.s[k] for k in SETTINGS_KEYS)
        if key != self.key:
            self.parts = Parts(cursor, scale, self.s)
            self.key = key
        return self.parts


class PointerOverlay:
    """Draws the chosen pointer everywhere outside the magnified view."""

    def __init__(self, settings, screen, magnifier):
        self.s = settings
        self.screen = screen
        self.magnifier = magnifier
        self.cap = None
        self.win = None
        self.area = None
        self.timer = None
        self.cache = PartsCache(settings)
        self.cursor = None
        self.cursor_seen = 0
        self.last = None            # (x, y, serial, parts) last drawn
        self.image = None           # what the window shows: (surface, array)
        self.shaped_for = None
        self.last_raise = 0.0
        settings.listeners.append(self._setting_changed)

    @property
    def active(self):
        return self.cap is not None

    def update(self):
        """Start or stop, as the settings say."""
        if custom_active(self.s):
            self.start()
        else:
            self.stop()

    def start(self):
        if self.cap is not None:
            return
        self.cap = self.screen.acquire("pointer")
        if self.cap is None:
            return
        self.win = _make_window()
        self.area = Gtk.DrawingArea()
        self.area.connect("draw", self._draw)
        self.win.add(self.area)
        self.win.realize()
        self.last = None
        self.cursor_seen = 0
        self.shaped_for = None
        self.timer = GLib.timeout_add(16, self._tick)

    def stop(self):
        if self.cap is None:
            return
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.win is not None:
            self.win.destroy()
            self.win = self.area = None
        self.screen.release("pointer")
        self.cap = None
        self.image = None

    def _setting_changed(self, key, value):
        if key in SETTINGS_KEYS:
            self.update()
            self.last = None

    def _tick(self):
        cap = self.cap
        if cap is None:
            return False
        try:
            gw = self.win.get_window()
            if gw is not None:
                cap.exclude_sets["pointer"] = {gw.get_xid()}
            cap.pump()
            p = cap.pointer()
            if cap.cursor_serial != self.cursor_seen or self.cursor is None:
                self.cursor_seen = cap.cursor_serial
                self.cursor = cap.cursor()
        except Exception:
            GLib.idle_add(self.stop)
            return False
        if screen_locked(cap):
            # A screen lock is on top, and this pointer must not be: give
            # back the real pointer, or there would be none on the lock.
            cap.set_pointer_hidden("pointer", False)
            if self.win.get_visible():
                self.win.hide()
            self.last = None
            return True
        cap.set_pointer_hidden("pointer", True)
        rect = self.magnifier.view_rect()
        over_view = False
        if rect is not None:
            x, y, w, h = rect
            over_view = x <= p[0] < x + w and y <= p[1] < y + h
        if over_view and self.s["show_pointer"]:
            # The magnified view draws the pointer here.
            if self.win.get_visible():
                self.win.hide()
            self.last = None
            return True
        parts = self.cache.get(self.cursor, self.cursor_seen, float(self.s["pointer_size"]))
        if parts is None:
            return True
        state = (p, cap.serial, parts)
        if state == self.last and self.win.get_visible():
            self._keep_on_top()
            return True
        self.last = state
        x0 = int(round(p[0] - parts.hx))
        y0 = int(round(p[1] - parts.hy))
        # Over the magnified view, what is under the pointer is the view:
        # read it with the view, not the desktop below it.
        exclude = None
        if over_view:
            exclude = cap.exclude - cap.exclude_sets.get("view", set())
        bg = cap.grab(x0, y0, parts.w, parts.h, exclude=exclude)
        surf = cairo.ImageSurface.create_for_data(
            memoryview(bg), cairo.FORMAT_RGB24, parts.w, parts.h, parts.w * 4)
        cr = cairo.Context(surf)
        parts.draw(cr, parts.hx, parts.hy, light_background=is_light(bg))
        surf.flush()
        self.image = (surf, bg)
        if self.shaped_for is not parts:
            self.win.resize(parts.w, parts.h)
            self.area.set_size_request(parts.w, parts.h)
            gdk_win = self.win.get_window()
            gdk_win.shape_combine_region(parts.shape_region(), 0, 0)
            self.shaped_for = parts
        self.win.move(x0, y0)
        if not self.win.get_visible():
            self.win.show_all()
            self.win.get_window().shape_combine_region(parts.shape_region(), 0, 0)
        self.area.queue_draw()
        self._keep_on_top(force=True)
        return True

    def _keep_on_top(self, force=False):
        now = time.monotonic()
        if not force and now - self.last_raise < 0.1:
            return
        gw = self.win.get_window() if self.win is not None else None
        if gw is None or not self.win.get_visible():
            return
        mine = {gw.get_xid()}
        if self.cap.is_on_top(mine):
            return
        if screen_locked(self.cap):
            return       # a screen lock: do not fight it
        self.last_raise = now
        gw.raise_()

    def _draw(self, widget, cr):
        if self.image is not None:
            cr.set_source_surface(self.image[0], 0, 0)
            cr.paint()
        return False


def _make_window():
    from .view import _popup
    win = _popup("Sona Magnifier pointer")
    # A window with an alpha channel gets no drop shadow from the window
    # manager's compositor (Marco), which would show as a gray haze. The
    # window is shaped and painted fully opaque, so it looks the same with
    # or without a compositor.
    visual = win.get_screen().get_rgba_visual()
    if visual is not None:
        win.set_visual(visual)
    return win
