"""Reading what is on the screen, without the magnifier's own windows.

Every top-level window is redirected (X Composite extension, automatic
mode: the X server still shows it as usual). That gives each window a
picture of its own, which we read and stack ourselves. The magnifier's
own windows are simply left out, so a lens over the pointer never
magnifies itself.

We follow the windows the way a compositing window manager does: from
the X server's create, map, move and destroy events, and from Damage
events that say a window drew something new.
"""

import numpy as np
from Xlib import X, display, error
from Xlib.ext import composite, damage, xfixes  # noqa: F401  (loads them)

BACKGROUND = (24, 24, 24)


class WinInfo:
    __slots__ = ("win", "x", "y", "w", "h", "bw", "depth", "mapped",
                 "input_output", "override", "damage")

    def __init__(self, win):
        self.win = win
        self.x = self.y = 0
        self.w = self.h = 1
        self.bw = 0
        self.depth = 24
        self.mapped = False
        self.input_output = True
        self.override = False
        self.damage = None

    @property
    def rect(self):
        return (self.x, self.y, self.w + 2 * self.bw, self.h + 2 * self.bw)


class ScreenCapture:
    def __init__(self, display_name=None):
        self.d = display.Display(display_name)
        self.d.set_error_handler(self._x_error)
        for ext in ("Composite", "DAMAGE", "XFIXES"):
            if not self.d.has_extension(ext):
                self.d.close()
                raise RuntimeError(
                    "The X server has no %s extension; the magnifier needs it." % ext)
        self.d.composite_query_version()
        self.d.damage_query_version()
        self.d.xfixes_query_version()
        self.screen = self.d.screen()
        self.root = self.screen.root
        geo = self.root.get_geometry()
        self.width, self.height = geo.width, geo.height
        self.windows = {}        # id -> WinInfo
        self.stack = []          # ids, bottom to top
        # Counts up whenever something on the screen changed. Each user (the
        # view, the pointer) remembers the last number it saw.
        self.serial = 1
        self.cursor_serial = 1   # the same, for the pointer's picture
        self.exclude_sets = {}   # our own windows, by who owns them
        self.hide_owners = set() # who wants the real pointer hidden
        self.pointer_hidden = False
        self.background = None
        self.root_pixmap_atom = self.d.intern_atom("_XROOTPMAP_ID")

        self.root.change_attributes(event_mask=X.SubstructureNotifyMask
                                    | X.StructureNotifyMask
                                    | X.PropertyChangeMask)
        self.root.composite_redirect_subwindows(composite.RedirectAutomatic)
        self.d.xfixes_select_cursor_input(self.root,
                                          xfixes.XFixesDisplayCursorNotifyMask)
        for child in self.root.query_tree().children:
            self._add(child)
        self.d.sync()

    # ----- errors -----

    def _x_error(self, err, request):
        # Windows come and go all the time; a window that vanished between
        # two requests is normal, not a problem.
        self.serial += 1

    @property
    def exclude(self):
        ids = set()
        for group in self.exclude_sets.values():
            ids |= group
        return ids

    # ----- the list of windows -----

    def _add(self, win, on_top=True):
        if win.id in self.windows:
            return
        info = WinInfo(win)
        try:
            attrs = win.get_attributes()
            geo = win.get_geometry()
        except error.XError:
            return
        info.x, info.y, info.w, info.h = geo.x, geo.y, geo.width, geo.height
        info.bw = geo.border_width
        info.depth = geo.depth
        info.input_output = attrs.win_class == X.InputOutput
        info.override = bool(attrs.override_redirect)
        info.mapped = attrs.map_state == X.IsViewable
        self.windows[win.id] = info
        if on_top:
            self.stack.append(win.id)
        else:
            self.stack.insert(0, win.id)
        if info.mapped:
            self._watch_damage(info)

    def _remove(self, wid):
        info = self.windows.pop(wid, None)
        if info is None:
            return
        if wid in self.stack:
            self.stack.remove(wid)
        if info.damage is not None:
            self.d.damage_destroy(info.damage)
        self.serial += 1

    def _watch_damage(self, info):
        if info.damage is None and info.input_output:
            info.damage = info.win.damage_create(damage.DamageReportNonEmpty)

    def _restack(self, wid, above):
        if wid not in self.stack:
            return
        self.stack.remove(wid)
        if above and above in self.stack:
            self.stack.insert(self.stack.index(above) + 1, wid)
        else:
            self.stack.insert(0, wid)

    # ----- events -----

    def fileno(self):
        return self.d.fileno()

    def pump(self):
        """Handle every event that has arrived. Cheap when there are none."""
        while self.d.pending_events():
            self._event(self.d.next_event())

    def _event(self, e):
        t = e.type
        name = e.__class__.__name__
        ours = getattr(getattr(e, "window", None), "id", None) in self.exclude
        was = self.serial
        self._handle(e, t, name)
        if ours:
            # Our own windows moving or showing change nothing in the picture.
            self.serial = was

    def _handle(self, e, t, name):
        if name == "DamageNotify":
            self.d.damage_subtract(e.damage)
            if e.drawable.id not in self.exclude:
                self.serial += 1
            return
        if name == "DisplayCursorNotify":
            self.cursor_serial += 1
            return
        if t == X.CreateNotify:
            if e.parent.id == self.root.id:
                self._add(e.window)
        elif t == X.DestroyNotify:
            self._remove(e.window.id)
        elif t == X.MapNotify:
            info = self.windows.get(e.window.id)
            if info:
                info.mapped = True
                self._watch_damage(info)
                self.serial += 1
        elif t == X.UnmapNotify:
            info = self.windows.get(e.window.id)
            if info:
                info.mapped = False
                if info.damage is not None:
                    self.d.damage_destroy(info.damage)
                    info.damage = None
                self.serial += 1
        elif t == X.ConfigureNotify:
            if e.window.id == self.root.id:
                self.width, self.height = e.width, e.height
                self.background = None
                self.serial += 1
                return
            info = self.windows.get(e.window.id)
            if info:
                info.x, info.y, info.w, info.h = e.x, e.y, e.width, e.height
                info.bw = e.border_width
                above = e.above_sibling.id if e.above_sibling else 0
                self._restack(e.window.id, above)
                self.serial += 1
        elif t == X.ReparentNotify:
            if e.parent.id == self.root.id:
                self._add(e.window)
            else:
                self._remove(e.window.id)
        elif t == X.CirculateNotify:
            wid = e.window.id
            if wid in self.stack:
                self.stack.remove(wid)
                if e.place == X.PlaceOnTop:
                    self.stack.append(wid)
                else:
                    self.stack.insert(0, wid)
                self.serial += 1
        elif t == X.PropertyNotify:
            if e.atom == self.root_pixmap_atom:
                self.background = None
                self.serial += 1

    # ----- reading the screen -----

    def top_window(self, exclude=()):
        """The id of the top-most shown window that is not ours."""
        for wid in reversed(self.stack):
            info = self.windows[wid]
            if info.mapped and wid not in exclude:
                return wid
        return None

    def is_on_top(self, ids, ignore=()):
        """Are these windows (ids) above every other shown window? Windows
        in ignore (our other windows) do not count."""
        ours = [self.stack.index(i) for i in ids if i in self.stack]
        if len(ours) != len(ids):
            return False
        for idx in range(len(self.stack) - 1, min(ours), -1):
            wid = self.stack[idx]
            if wid not in ids and wid not in ignore and self.windows[wid].mapped:
                return False
        return True

    def covers_screen(self, wid):
        info = self.windows.get(wid)
        if not info:
            return False
        x, y, w, h = info.rect
        return x <= 0 and y <= 0 and x + w >= self.width and y + h >= self.height

    def _background(self):
        if self.background is not None:
            return self.background
        bg = np.empty((self.height, self.width, 4), np.uint8)
        bg[...] = (BACKGROUND[2], BACKGROUND[1], BACKGROUND[0], 255)
        try:
            prop = self.root.get_full_property(self.root_pixmap_atom, X.AnyPropertyType)
            if prop and prop.value:
                pix = self.d.create_resource_object("pixmap", int(prop.value[0]))
                g = pix.get_geometry()
                w, h = min(g.width, self.width), min(g.height, self.height)
                img = pix.get_image(0, 0, w, h, X.ZPixmap, 0xffffffff)
                if len(img.data) == w * h * 4:
                    bg[:h, :w] = np.frombuffer(img.data, np.uint8).reshape(h, w, 4)
        except (error.XError, ValueError, TypeError):
            pass
        bg[..., 3] = 255
        self.background = bg
        return bg

    def grab(self, x, y, w, h, exclude=None):
        """A picture of the screen rectangle, as (h, w, 4) uint8 (B, G, R, x).

        Parts outside the screen are black."""
        if exclude is None:
            exclude = self.exclude
        out = np.zeros((h, w, 4), np.uint8)
        out[..., 3] = 255
        # The part of the rectangle that is on the screen.
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + w), min(self.height, y + h)
        if x1 <= x0 or y1 <= y0:
            return out
        view = out[y0 - y:y1 - y, x0 - x:x1 - x]
        visible = [self.windows[wid] for wid in self.stack
                   if wid not in exclude and self.windows[wid].mapped
                   and self.windows[wid].input_output]
        # Start from the top-most solid window that covers it all.
        start = 0
        for i in range(len(visible) - 1, -1, -1):
            info = visible[i]
            wx, wy, ww, wh = info.rect
            if info.depth != 32 and wx <= x0 and wy <= y0 \
                    and wx + ww >= x1 and wy + wh >= y1:
                start = i
                break
        else:
            view[...] = self._background()[y0:y1, x0:x1]
        for info in visible[start:]:
            wx, wy, ww, wh = info.rect
            ix0, iy0 = max(x0, wx), max(y0, wy)
            ix1, iy1 = min(x1, wx + ww), min(y1, wy + wh)
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            iw, ih = ix1 - ix0, iy1 - iy0
            pix = None
            try:
                pix = info.win.composite_name_window_pixmap()
                img = pix.get_image(ix0 - wx, iy0 - wy, iw, ih, X.ZPixmap, 0xffffffff)
            except error.XError:
                continue
            finally:
                if pix is not None:
                    pix.free()
            if len(img.data) != iw * ih * 4:
                continue        # an unusual pixel format; leave it out
            src = np.frombuffer(img.data, np.uint8).reshape(ih, iw, 4)
            dst = out[iy0 - y:iy1 - y, ix0 - x:ix1 - x]
            if info.depth == 32:
                # Premultiplied alpha: result = source + backdrop * (1 - alpha)
                a = src[..., 3:4].astype(np.uint16)
                blended = src[..., :3].astype(np.uint16) + \
                    (dst[..., :3].astype(np.uint16) * (255 - a) + 127) // 255
                dst[..., :3] = np.minimum(blended, 255).astype(np.uint8)
            else:
                dst[..., :3] = src[..., :3]
        return out

    def pointer(self):
        p = self.root.query_pointer()
        return p.root_x, p.root_y

    def cursor(self):
        """The pointer's picture: (width, height, xhot, yhot, ARGB uint32 array)."""
        try:
            c = self.d.xfixes_get_cursor_image(self.root)
        except error.XError:
            return None
        if not c.width or not c.height:
            return None
        pixels = np.array(c.cursor_image, dtype=np.uint32).reshape(c.height, c.width)
        return c.width, c.height, c.xhot, c.yhot, pixels

    def set_pointer_hidden(self, owner, hidden):
        """Hide the real pointer while anyone (the view, the pointer styles)
        draws its own. The X server shows it again by itself if we end."""
        if hidden:
            self.hide_owners.add(owner)
        else:
            self.hide_owners.discard(owner)
        want = bool(self.hide_owners)
        if want == self.pointer_hidden:
            return
        try:
            if want:
                self.root.xfixes_hide_cursor()
            else:
                self.root.xfixes_show_cursor()
            self.d.flush()
            self.pointer_hidden = want
        except error.XError:
            pass

    def close(self):
        try:
            self.root.composite_unredirect_subwindows(composite.RedirectAutomatic)
            self.d.close()
        except Exception:
            pass


class SharedScreen:
    """One ScreenCapture for everyone who needs it (the magnified view and
    the pointer styles), kept while anyone uses it."""

    def __init__(self):
        self.cap = None
        self.users = set()
        self.watch = None
        self.error = None

    def acquire(self, user):
        if self.cap is None:
            from gi.repository import GLib
            try:
                self.cap = ScreenCapture()
            except Exception as exc:
                self.error = str(exc)
                return None
            self.error = None
            self.watch = GLib.io_add_watch(self.cap.fileno(), GLib.IO_IN, self._ready)
        self.users.add(user)
        return self.cap

    def release(self, user):
        self.users.discard(user)
        if self.cap is None:
            return
        self.cap.exclude_sets.pop(user, None)
        self.cap.set_pointer_hidden(user, False)
        if not self.users:
            from gi.repository import GLib
            if self.watch:
                GLib.source_remove(self.watch)
                self.watch = None
            self.cap.close()
            self.cap = None

    def _ready(self, *args):
        if self.cap is not None:
            try:
                self.cap.pump()
            except Exception:
                pass
        return True
