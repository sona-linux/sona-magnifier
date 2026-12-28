"""Drawing on the X server itself, with its RENDER extension.

The magnified picture is made where the pictures of the windows already
are: in the X server, by the graphics chip. We only say which window goes
where, and how much bigger. No picture has to travel to this program and
back, so a new view takes the same short time at every zoom.

python-xlib does not have the RENDER extension, so the few requests we
need are written out here.
"""

import collections
import struct
import time

import numpy as np
from Xlib import X
from Xlib.ext import composite, shape
from Xlib.protocol import rq

SRC, OVER = 1, 3        # put a picture down as it is; or over what is there
PAD = 2                 # past its edge, a picture goes on in the edge's color


# A box is (x, y, w, h).

def meet(a, b):
    """The box where two boxes overlap, or None."""
    x, y = max(a[0], b[0]), max(a[1], b[1])
    w, h = min(a[0] + a[2], b[0] + b[2]) - x, min(a[1] + a[3], b[1] + b[3]) - y
    return (x, y, w, h) if w > 0 and h > 0 else None


def cut(boxes, hole):
    """What is left of some boxes when a hole is cut out, as boxes."""
    left = []
    for box in boxes:
        gone = meet(box, hole)
        if gone is None:
            left.append(box)
            continue
        x, y, w, h = box
        gx, gy, gw, gh = gone
        for part in ((x, y, w, gy - y), (x, gy + gh, w, y + h - gy - gh),
                     (x, gy, gx - x, gh), (gx + gw, gy, x + w - gx - gw, gh)):
            if part[2] > 0 and part[3] > 0:
                left.append(part)
    return left


class _Send(rq.Request):
    """One request, made ready with struct (much faster than rq.Struct)."""

    def __init__(self, display, data):
        self._errorhandler = None
        self._binary = data
        self._serial = None
        display.send_request(self, False)


class _QueryVersion(rq.ReplyRequest):
    _request = rq.Struct(rq.Card8('opcode'), rq.Opcode(0), rq.RequestLength(),
                         rq.Card32('major_version'), rq.Card32('minor_version'))
    _reply = rq.Struct(rq.ReplyCode(), rq.Pad(1), rq.Card16('sequence_number'),
                       rq.ReplyLength(), rq.Card32('major_version'),
                       rq.Card32('minor_version'), rq.Pad(16))


class _QueryPictFormats(rq.ReplyRequest):
    _request = rq.Struct(rq.Card8('opcode'), rq.Opcode(1), rq.RequestLength())
    _reply = rq.Struct(rq.ReplyCode(), rq.Pad(1), rq.Card16('sequence_number'),
                       rq.ReplyLength(), rq.Card32('formats'), rq.Card32('screens'),
                       rq.Card32('depths'), rq.Card32('visuals'),
                       rq.Card32('subpixels'), rq.Pad(4), rq.Binary('data'))


def _fixed(v):
    return int(round(v * 65536))


class Render:
    """The requests, for one connection (an Xlib.display.Display)."""

    def __init__(self, d):
        info = d.query_extension("RENDER")
        if not info.present:
            raise RuntimeError("The X server has no RENDER extension; the magnifier needs it.")
        self.x = d
        self.d = d.display
        self.major = info.major_opcode
        _QueryVersion(display=self.d, opcode=self.major,
                      major_version=0, minor_version=11).major_version
        self.max_bytes = self.d.info.max_request_length * 4
        self.visual_formats = {}     # visual id -> the format of its pixels
        self.argb = None             # 32 bits, with transparency
        self._read_formats()
        self.argb_visual = self._find_argb_visual()

    def _read_formats(self):
        r = _QueryPictFormats(display=self.d, opcode=self.major)
        data, at = bytes(r.data), 0
        for _ in range(r.formats):
            fid, kind, depth, _, rs, rm, gs, gm, bs, bm, as_, am, _ = \
                struct.unpack_from("=IBBHHHHHHHHHI", data, at)
            at += 28
            if kind == 1 and depth == 32 and (rs, gs, bs, as_) == (16, 8, 0, 24) \
                    and rm == gm == bm == am == 255:
                self.argb = fid
        for _ in range(r.screens):
            depths, _ = struct.unpack_from("=II", data, at)
            at += 8
            for _ in range(depths):
                _, visuals = struct.unpack_from("=BxH", data, at)
                at += 8
                for _ in range(visuals):
                    visual, fid = struct.unpack_from("=II", data, at)
                    at += 8
                    if fid:
                        self.visual_formats[visual] = fid
        if self.argb is None:
            raise RuntimeError("The X server has no 32-bit pictures; the magnifier needs them.")

    def _find_argb_visual(self):
        for depth in self.x.screen().allowed_depths:
            if depth.depth == 32:
                for v in depth.visuals:
                    if self.visual_formats.get(v.visual_id) == self.argb:
                        return v.visual_id
        return None

    # ----- the requests -----

    def _send(self, minor, body):
        _Send(self.d, struct.pack("=BBH", self.major, minor, 1 + len(body) // 4) + body)

    def picture(self, drawable, fmt, repeat=0):
        """Get ready to draw from or on a drawable (its id)."""
        pid = self.d.allocate_resource_id()
        body = struct.pack("=IIII", pid, drawable, fmt, 1 if repeat else 0)
        if repeat:
            body += struct.pack("=I", repeat)
        self._send(4, body)
        return pid

    def free(self, picture):
        self._send(7, struct.pack("=I", picture))
        self.d.free_resource_id(picture)

    def transform(self, picture, scale, dx, dy):
        """Point x, y of what is drawn shows the picture's scale * x + dx,
        scale * y + dy."""
        self._send(28, struct.pack("=I9i", picture, _fixed(scale), 0, _fixed(dx),
                                   0, _fixed(scale), _fixed(dy), 0, 0, 65536))

    def smooth(self, picture, smooth):
        name = b"bilinear" if smooth else b"nearest\0"
        self._send(30, struct.pack("=IHH", picture, len(name.rstrip(b"\0")), 0) + name)

    def composite(self, op, src, dst, sx, sy, dx, dy, w, h):
        self._send(8, struct.pack("=B3xIIIhhhhhhHH", op, src, 0, dst,
                                  sx, sy, 0, 0, dx, dy, w, h))

    def fill(self, dst, rgb, rects):
        """Paint rectangles (x, y, w, h) in one color (0 to 255 each)."""
        body = struct.pack("=B3xIHHHH", SRC, dst, *(c * 257 for c in rgb), 0xFFFF)
        for r in rects:
            body += struct.pack("=hhHH", *r)
        self._send(26, body)

    # ----- pictures of our own -----

    def upload(self, pixmap, gc, depth, pixels, left=0, top=0):
        """Send a (h, w, 4) uint8 picture (B, G, R, A) to a pixmap."""
        h, w = pixels.shape[:2]
        rows = max(1, (self.max_bytes - 64) // (w * 4))
        for y in range(0, h, rows):
            part = pixels[y:y + rows]
            pixmap.put_image(gc, left, top + y, w, part.shape[0], X.ZPixmap, depth, 0,
                             part.tobytes())

    def bitmap(self, mask):
        """A one-bit pixmap from a (h, w) picture of True and False."""
        h, w = mask.shape
        info = self.d.info
        order = "little" if info.bitmap_format_bit_order == 0 else "big"
        bits = np.packbits(mask, axis=1, bitorder=order)
        line = (bits.shape[1] + 3) // 4 * 4
        rows = np.zeros((h, line), np.uint8)
        rows[:, :bits.shape[1]] = bits
        if order == "little" and info.image_byte_order != 0 \
                or order == "big" and info.image_byte_order == 0:
            rows = rows.reshape(h, -1, 4)[:, :, ::-1].reshape(h, line)
        pixmap = self.x.screen().root.create_pixmap(w, h, 1)
        gc = pixmap.create_gc(foreground=1, background=0)
        step = max(1, (self.max_bytes - 64) // line)
        for y in range(0, h, step):
            part = rows[y:y + step]
            pixmap.put_image(gc, 0, y, w, part.shape[0], X.XYPixmap, 1, 0, part.tobytes())
        gc.free()
        return pixmap


class Canvas:
    """A picture on the X server that is not shown itself."""

    def __init__(self, render, w, h, depth, fmt, repeat=0):
        self.render = render
        self.w, self.h, self.depth = w, h, depth
        self.pixmap = render.x.screen().root.create_pixmap(w, h, depth)
        self.pic = render.picture(self.pixmap.id, fmt, repeat)

    def free(self):
        self.render.free(self.pic)
        self.pixmap.free()


class DirectWindow:
    """A window we draw ourselves, with no toolkit in between. It is above
    the other windows, and every click and key goes through it to them.

    Draw on .pic, once on every pixel, and nothing half finished is seen.
    Where things must be drawn over each other (the pointer over the
    screen), draw them on a canvas first, and copy that."""

    def __init__(self, cap, name, alpha=False, straight=False):
        """alpha: with transparency. straight: what is drawn goes straight on
        the screen (if there is no compositor), and not through a copy that
        the X server keeps; then an Expose event says when to draw again."""
        self.cap = cap
        self.render = cap.render
        self.straight = straight
        screen, root = cap.screen, cap.root
        keys = {"override_redirect": True, "background_pixmap": X.NONE,
                "border_pixel": 0, "event_mask": X.ExposureMask}
        self.colormap = None
        if alpha and self.render.argb_visual:
            # A window with transparency gets no drop shadow from the window
            # manager's compositor (Marco), which would show as a gray haze.
            self.depth, self.fmt = 32, self.render.argb
            visual = self.render.argb_visual
            self.colormap = root.create_colormap(visual, X.AllocNone)
            keys["colormap"] = self.colormap
        else:
            self.depth, visual = screen.root_depth, screen.root_visual
            self.fmt = self.render.visual_formats[visual]
        self.win = root.create_window(0, 0, 1, 1, 0, self.depth, X.InputOutput, visual, **keys)
        self.id = self.win.id
        if straight:
            self.win.composite_unredirect_window(composite.RedirectAutomatic)
        self.win.set_wm_name(name)
        self.win.set_wm_class("sona-magnifier", "Sona-magnifier")
        self.win.change_text_property(cap.d.intern_atom("_NET_WM_NAME"),
                                      cap.d.intern_atom("UTF8_STRING"), name)
        # Clicks and the pointer pass through this window.
        self.win.shape_rectangles(shape.SO.Set, shape.SK.Input, X.Unsorted, 0, 0, [])
        self.gc = self.win.create_gc(graphics_exposures=False)
        self.pic = self.render.picture(self.id, self.fmt)
        self.rect = (0, 0, 1, 1)
        self.visible = False
        self.canvas = None
        self.raised = collections.deque(maxlen=20)      # when, and over what

    def make_canvas(self, w, h, repeat=0):
        """A canvas with this window's kind of pixels."""
        return Canvas(self.render, w, h, self.depth, self.fmt, repeat)

    def draw_on(self, w, h):
        """A canvas of at least w by h, for something to copy."""
        c = self.canvas
        if c is None or c.w < w or c.h < h:
            if c is not None:
                w, h = max(w, c.w), max(h, c.h)
                c.free()
            self.canvas = c = self.make_canvas(w, h)
        return c

    def show(self, x, y, w, h):
        """Show the window here, this big. True if it was not shown before;
        then it is above all other windows."""
        old, self.rect = self.rect, (x, y, w, h)
        if old[2:] != self.rect[2:]:
            self.win.configure(x=x, y=y, width=w, height=h)
        elif old != self.rect:
            self.win.configure(x=x, y=y)
        if self.visible:
            return False
        self.win.configure(stack_mode=X.Above)
        self.win.map()
        self.visible = True
        return True

    def copy(self, canvas, x, y, w, h):
        """Copy the canvas (its top left part) to x, y."""
        # CopyArea, as python-xlib's copy_area does it.
        _Send(self.render.d, struct.pack("=BxHIIIhhhhHH", 62, 7, canvas.pixmap.id, self.id,
                                         self.gc.id, 0, 0, x, y, w, h))

    def hide(self):
        if self.visible:
            self.win.unmap()
            self.visible = False

    def raise_(self, over):
        """Go above all other windows; over is the id of the one in front.
        True if it was done: at most four times a second over the same
        window, so that two that both want to be on top do not fight
        without end. New windows, such as menus, are covered at once."""
        now = time.monotonic()
        if sum(1 for when, what in self.raised if what == over and now - when < 1.0) >= 4:
            self.cap.unsure = True      # or is it not in front at all?
            return False
        self.raised.append((now, over))
        self.win.configure(stack_mode=X.Above)
        return True

    def close(self):
        if self.canvas is not None:
            self.canvas.free()
            self.canvas = None
        self.render.free(self.pic)
        self.gc.free()
        self.win.destroy()
        if self.colormap is not None:
            self.colormap.free()
