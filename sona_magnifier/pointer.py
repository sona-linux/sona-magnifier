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

import collections
import math
import time

import cairo
import numpy as np
from Xlib import X
from Xlib.ext import shape

from .render import OVER, DirectWindow, cut, meet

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

# A pointer is worked out at most so many times its own size, and at most so
# big (pixels): more would show nothing new, and a new shape must be ready
# within a few milliseconds. The X server makes it bigger when needed, but not
# bigger than SHOWN_MAX.
WORKED_OUT_TIMES, WORKED_OUT_MAX = 8.0, 320
SHOWN_MAX = 2048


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


def _spread(m, steps, axes):
    """The brightest of each pixel and the ones step to each side of it, for
    each step in turn. axes: along rows and columns at once (0, 1), or one."""
    for k in steps:
        out = m.copy()
        if 0 in axes:
            np.maximum(out[k:], m[:-k], out=out[k:])
            np.maximum(out[:-k], m[k:], out=out[:-k])
        if 1 in axes:
            np.maximum(out[:, k:], m[:, :-k], out=out[:, k:])
            np.maximum(out[:, :-k], m[:, k:], out=out[:, :-k])
        m = out
    return m


def _dilate(m, r):
    """Grow a mask by r pixels, into a rounded shape: a cross and a square
    step in turn, r steps in all. The same shape comes from all the crosses
    together (a diamond) and all the squares together (a square), and those
    can be done in a few big steps instead of many small ones."""
    r = int(r)
    squares, crosses = r // 2, r - r // 2
    steps, done = [], 0
    while done < crosses:               # a diamond can double each time
        k = min(max(1, done), crosses - done)
        steps.append(k)
        done += k
    m = _spread(m, steps, (0, 1))
    steps, done = [], 0
    while done < squares:               # a line can grow to three times
        k = min(2 * done + 1, squares - done)
        steps.append(k)
        done += k
    m = _spread(m, steps, (0,))
    return _spread(m, steps, (1,))


def _sheet(w, h, kind=cairo.FORMAT_ARGB32):
    """An empty cairo picture, and its pixels as an array: blue, green, red
    and alpha, as the X server wants them. With FORMAT_A8 it has only alpha."""
    s = cairo.ImageSurface(kind, w, h)
    line = s.get_stride()
    if kind == cairo.FORMAT_A8:
        return s, np.ndarray((h, line), np.uint8, s.get_data())[:, :w]
    return s, np.ndarray((h, line // 4, 4), np.uint8, s.get_data())[:, :w]


def _bigger(pointer, scale, pad, w, h):
    """The program's own pointer, made bigger, with room around it. As _sheet."""
    s, pixels = _sheet(w, h)
    cr = cairo.Context(s)
    cr.translate(pad, pad)
    cr.scale(scale, scale)
    cr.set_source_surface(pointer, 0, 0)
    cr.get_source().set_filter(cairo.FILTER_GOOD if scale < 3 else cairo.FILTER_BILINEAR)
    cr.paint()
    s.flush()
    return s, pixels


# How solid each pixel of a pointer is, without the cursor theme's soft
# shadow: grown into an outline or filled with a color it would be a gray haze.
NO_SHADOW = np.clip((np.arange(256) / 255 - 0.35) / 0.3 * 255 + 0.5, 0, 255).astype(np.uint8)


class Parts:
    """A pointer worked out at one size: its pictures, as arrays."""

    def __init__(self, cursor, scale, s):
        w0, h0, xhot, yhot, pixels = cursor[:5]
        longest = max(w0, h0)
        shown = min(scale, max(1.0, SHOWN_MAX / longest))
        scale = min(shown, WORKED_OUT_TIMES, max(1.0, WORKED_OUT_MAX / longest))
        self.stretch = shown / scale    # how much bigger the X server makes it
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

        src_buf = np.ascontiguousarray(pixels.astype(np.uint32))
        src = cairo.ImageSurface.create_for_data(
            memoryview(src_buf.view(np.uint8)), cairo.FORMAT_ARGB32, w0, h0, w0 * 4)
        own, own_pixels = _bigger(src, scale, pad, W, H)
        self.inside = None                          # where it inverts, as big as shown
        if style == "system":
            self.pictures = [own_pixels]
            self.solid = own_pixels[..., 3] > 2     # where it has any color
            return

        # Its shape, and that shape grown into an outline.
        shape_, a = _sheet(W, H, cairo.FORMAT_A8)
        a[:] = NO_SHADOW[own_pixels[..., 3]]
        shape_.mark_dirty()
        grown, ring = _sheet(W, H, cairo.FORMAT_A8)
        if r:
            ring[:] = _dilate(a, r)
        grown.mark_dirty()
        self.solid = np.maximum(a, ring) > 2
        if style == "invert":
            # A very big one in blocks of up to 4 pixels: nobody sees that, and
            # it is ready much sooner.
            k = self.stretch
            w, h = int(W * k), int(H * k)
            n = max(w, h) // 640 + 1
            block = _bigger(src, shown / n, pad * k / n, w // n + 1, h // n + 1)[1][..., 3] > 127
            self.inside = block.repeat(n, 0).repeat(n, 1)[:h, :w]

        def drawn(outer, inner):
            """The outline in one color, and over it the pointer in another
            one, or (None) in its own. An inverting pointer is a hole there."""
            picture, its_pixels = _sheet(W, H)
            cr = cairo.Context(picture)
            cr.set_source_rgb(*outer)
            cr.mask_surface(grown, 0, 0)
            if inner is None:
                cr.set_source_surface(own, 0, 0)
            else:
                cr.set_source_rgb(*inner)
            if style == "invert":
                cr.set_operator(cairo.OPERATOR_DEST_OUT)
            cr.mask_surface(shape_, 0, 0)
            picture.flush()
            return its_pixels

        black, white = (0, 0, 0), (1, 1, 1)
        outer = COLOR_RGB.get(s["pointer_outline_color"], black)
        if style == "contrast":
            # For light backgrounds, and for dark ones.
            self.pictures = [drawn(white, black), drawn(black, white)]
        elif style == "outline":
            self.pictures = [drawn(outer, None)]
        else:
            self.pictures = [drawn(outer, COLOR_RGB.get(s["pointer_color"], (1, 1, 0)))]


class ReadyPointer:
    """A pointer on the X server, ready to be drawn again and again."""

    def __init__(self, render, parts):
        self.render = render
        self.style, self.w, self.h = parts.style, parts.w, parts.h
        self.hx, self.hy, self.stretch = parts.hx, parts.hy, parts.stretch
        self.solid = parts.solid
        self.used = 0.0
        self.pictures = []
        root = render.x.screen().root
        for pixels in parts.pictures:
            pixmap = root.create_pixmap(self.w, self.h, 32)
            gc = pixmap.create_gc()
            render.upload(pixmap, gc, 32, pixels)
            gc.free()
            self.pictures.append((pixmap, render.picture(pixmap.id, render.argb)))
        if self.stretch != 1.0:
            for _, pic in self.pictures:
                render.smooth(pic, True)
        self.inside = self.inside_gc = self.canvas_depth = None
        if parts.inside is not None:
            self.inside = render.bitmap(parts.inside)

    def _corner(self, x, y):
        left, top = x - self.hx * self.stretch, y - self.hy * self.stretch
        if self.stretch == 1.0:
            left, top = int(round(left)), int(round(top))
        return left, top

    def box(self, x, y):
        """The box it is drawn in, with the hot spot at x, y."""
        left, top = self._corner(x, y)
        x0, y0 = int(math.floor(left)), int(math.floor(top))
        return (x0, y0, int(math.ceil(left + self.w * self.stretch)) - x0,
                int(math.ceil(top + self.h * self.stretch)) - y0)

    def shape(self):
        """Where it has any color, as an array just as big as box says."""
        f = self.stretch
        if f == 1.0:
            return self.solid
        left, top = self._corner(0, 0)
        x0, y0, w, h = self.box(0, 0)
        xs = ((np.arange(w) + 0.5 + x0 - left) / f).astype(int).clip(0, self.w - 1)
        ys = ((np.arange(h) + 0.5 + y0 - top) / f).astype(int).clip(0, self.h - 1)
        # (Made bigger, its edge is soft, and goes a little further.)
        return _spread(self.solid, [1], (0, 1))[ys][:, xs]

    def draw(self, canvas, x, y, light_background=True):
        """Draw with the hot spot at x, y."""
        f = self.stretch
        left, top = self._corner(x, y)
        box = meet(self.box(x, y), (0, 0, canvas.w, canvas.h))
        if box is None:
            return
        x0, y0, w, h = box
        which = 1 if self.style == "contrast" and not light_background else 0
        pic = self.pictures[which][1]
        if f == 1.0:
            sx, sy = x0 - left, y0 - top
        else:
            self.render.transform(pic, 1 / f, -left / f, -top / f)
            sx, sy = x0, y0
        self.render.composite(OVER, pic, canvas.pic, sx, sy, x0, y0, w, h)
        if self.inside is not None:
            if self.canvas_depth != canvas.depth:
                self._free_gc()
                self.inside_gc = canvas.pixmap.create_gc(
                    function=X.GXinvert, plane_mask=0xFFFFFF, clip_mask=self.inside)
                self.canvas_depth = canvas.depth
            left, top = int(round(left)), int(round(top))
            self.inside_gc.change(clip_x_origin=left, clip_y_origin=top)
            canvas.pixmap.fill_rectangle(self.inside_gc, x0, y0, w, h)

    def _free_gc(self):
        if self.inside_gc is not None:
            self.inside_gc.free()
            self.inside_gc = None

    def free(self):
        for pixmap, pic in self.pictures:
            self.render.free(pic)
            pixmap.free()
        self.pictures = []
        self._free_gc()
        if self.inside is not None:
            self.inside.free()
            self.inside = None


SETTINGS_KEYS = ("pointer_style", "pointer_size", "pointer_color",
                 "pointer_outline_color", "pointer_outline_width")


class PointerPictures:
    """Works out each pointer shape once, and keeps it. Programs change the
    pointer all the time, and the busy pointer that turns while a program
    starts changes up to 60 times a second."""

    KEEP = 80                   # shapes
    UNUSED = 60.0               # seconds until one is let go

    def __init__(self, settings, render):
        self.s = settings
        self.render = render
        self.ready = collections.OrderedDict()

    def get(self, cursor, scale):
        if cursor is None:
            return None
        key = (cursor.serial, round(scale, 3)) + tuple(self.s[k] for k in SETTINGS_KEYS)
        found = self.ready.get(key)
        now = time.monotonic()
        if found is None:
            found = self.ready[key] = ReadyPointer(self.render, Parts(cursor, scale, self.s))
            while len(self.ready) > self.KEEP:
                self.ready.popitem(last=False)[1].free()
        self.ready.move_to_end(key)
        found.used = now
        oldest = next(iter(self.ready.values()))
        if now - oldest.used > self.UNUSED:
            self.ready.popitem(last=False)[1].free()
        return found

    def free(self):
        for found in self.ready.values():
            found.free()
        self.ready.clear()


class PointerOverlay:
    """Draws the chosen pointer everywhere outside the magnified view."""

    def __init__(self, settings, screen, magnifier):
        self.s = settings
        self.screen = screen
        self.magnifier = magnifier
        self.cap = None
        self.win = None
        self.pictures = None
        self.error = None
        self.last = None            # what was drawn: (x, y, pointer, on which view)
        self.seen = 0
        self.shaped_for = None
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
        self.cap = self.screen.acquire("pointer", self._turn)
        if self.cap is None:
            return
        self.win = DirectWindow(self.cap, "Sona Magnifier pointer", alpha=True)
        self.cap.set_ours("pointer", {self.win.id})
        self.pictures = PointerPictures(self.s, self.cap.render)
        self.last = None
        self.shaped_for = None

    def stop(self):
        cap, self.cap = self.cap, None
        if cap is None:
            return
        try:
            self.pictures.free()
            self.win.close()
        except Exception:
            pass                    # the X server is gone already
        self.win = self.pictures = None
        self.screen.release("pointer")

    def _setting_changed(self, key, value):
        if key in SETTINGS_KEYS:
            self.update()
            self.last = None

    def _turn(self, px, py):
        cap, win, view = self.cap, self.win, self.magnifier
        if cap.locked(px, py):
            # A screen lock is on top, and this pointer must not be: give
            # back the real pointer, or there would be none on the lock.
            cap.set_pointer_hidden("pointer", False)
            win.hide()
            self.last = None
            return
        cap.set_pointer_hidden("pointer", True)
        rect = view.view_rect()
        if rect is not None and self.s["show_pointer"] and meet(rect, (px, py, 1, 1)):
            win.hide()              # the magnified view draws the pointer here
            self.last = None
            return
        ready = self.pictures.get(cap.cursor(), float(self.s["pointer_size"]))
        if ready is None:
            return
        x0, y0, w, h = box = ready.box(px, py)
        # Over the magnified view, what is under the pointer is the view,
        # not the desktop below it.
        over = meet(rect, box) if rect is not None else None
        now = (px, py, ready, view.drawn if over else None)
        changed = cap.changes.since(self.seen, box)
        self.seen = cap.changes.serial
        if now == self.last and changed == []:
            self._keep_on_top()
            return
        self.last = None                # draw again if this one fails
        # The screen under it is drawn too, so its edges are smooth.
        canvas = win.draw_on(w, h)
        plain = cut([box], over) if over else [box]
        cap.paint(canvas.pic, [(b[0] - x0, b[1] - y0, b[2], b[3]) for b in plain],
                  x0, y0, 1.0, smooth=False)
        if over:
            view.draw_part(canvas.pic, over, x0, y0)
        light = True
        if ready.style == "contrast":
            light = view.shows_light(over) if over else is_light(cap.grab(*box))
        ready.draw(canvas, px - x0, py - y0, light)
        if self.shaped_for is not ready:
            bitmap = cap.render.bitmap(ready.shape())
            win.win.shape_mask(shape.SO.Set, shape.SK.Bounding, 0, 0, bitmap)
            bitmap.free()
            self.shaped_for = ready
        win.show(x0, y0, w, h)
        win.copy(canvas, 0, 0, w, h)
        self.last = now
        self._keep_on_top()

    def _keep_on_top(self):
        # (Never above a screen lock: under one, _turn has hidden it.)
        if self.win.visible and not self.cap.is_on_top({self.win.id}):
            self.win.raise_(self.cap.top_window(exclude=self.cap.exclude))
