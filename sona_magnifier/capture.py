"""Reading what is on the screen, without the magnifier's own windows.

Every top-level window is redirected (X Composite extension, automatic
mode: the X server still shows it as usual). That gives each window a
picture of its own, which we stack ourselves. The magnifier's own windows
are simply left out, so a lens over the pointer never magnifies itself.

We follow the windows the way a compositing window manager does: from
the X server's create, map, move and destroy events, and from Damage
events that say where a window drew something new.

Nothing here looks at the screen again and again. The X server says when
the mouse moves or something changes, and only then is anything drawn.
"""

import collections
import math
import struct
import sys
import time
import traceback

import numpy as np
from Xlib import X, display, error
from Xlib.ext import composite, damage, ge, xfixes, xinput
from Xlib.protocol import rq
from Xlib.support import lock

from .render import OVER, PAD, SRC, Render, cut, meet

BACKGROUND = (24, 24, 24)


def monitor_at(x, y):
    """(x, y, width, height) of the monitor that holds a point of the
    screen, or None."""
    from gi.repository import Gdk
    display = Gdk.Display.get_default()
    first = display.get_monitor(0) if display is not None else None
    if first is None:
        return None
    # When everything is drawn at twice its size, GTK's pixels are bigger
    # than the screen's.
    k = first.get_scale_factor()
    g = display.get_monitor_at_point(int(x) // k, int(y) // k).get_geometry()
    return g.x * k, g.y * k, g.width * k, g.height * k


Cursor = collections.namedtuple("Cursor", "w h xhot yhot pixels serial")


# The two things that happen for every picture while the mouse moves, read
# without python-xlib's own, much slower way.

class _MouseMoved:
    """The X server says that the mouse moved. A mouse can do that 1000
    times a second, and all we need to know is that it did."""

    __slots__ = ("sequence_number",)
    type = ge.GenericEventCode

    def __init__(self, display, binarydata):
        self.sequence_number, = struct.unpack_from("=H", binarydata, 2)


class _WhereIsPointer(rq.ReplyRequest):
    """Asks where the pointer is: at .place, as (x, y)."""

    _reply = True               # tells python-xlib to expect an answer

    def __init__(self, display, root_id):
        self._display = display
        self._binary = struct.pack("=BxHI", 38, 2, root_id)
        self._serial = self._data = self._error = None
        self._response_lock = lock.allocate_lock()
        display.send_request(self, True)
        self.reply()

    def _parse_response(self, data):
        self._response_lock.acquire()
        self.place = struct.unpack_from("=hh", data, 16)
        self._data = {"sequence_number": self._serial}
        self._response_lock.release()


class WinInfo:
    __slots__ = ("win", "x", "y", "w", "h", "bw", "depth", "visual", "mapped", "input_output",
                 "override", "known", "no_lock", "damage", "pix", "pic", "aim")

    def __init__(self, win):
        self.win = win
        self.x = self.y = 0
        self.w = self.h = 1
        self.bw = 0
        self.depth = 24
        self.visual = 0
        self.mapped = False
        self.input_output = True
        self.override = False
        self.known = False      # have we asked for all of the above?
        self.no_lock = False    # is it surely not a screen lock?
        self.damage = None
        self.pix = None         # the window's own pixmap, by name
        self.pic = None         # the same, ready to draw from
        self.aim = None         # which part of it, how big, and how smooth

    @property
    def rect(self):
        return (self.x, self.y, self.w + 2 * self.bw, self.h + 2 * self.bw)


class Changes:
    """Counts what changes on the screen, and remembers where, so everyone
    who draws can ask: did anything change in my part since I last looked?"""

    def __init__(self):
        self.serial = 1
        self.recent = collections.deque(maxlen=64)      # (serial, box or None)

    def add(self, box=None):
        """Something changed in this box (x, y, w, h), or anywhere (None)."""
        self.serial += 1
        self.recent.append((self.serial, box))

    def since(self, seen, part):
        """The boxes in this part (a box) that changed after serial number
        seen, or None if all of it may have changed."""
        if seen == self.serial:
            return []
        if not self.recent or self.recent[0][0] > seen + 1:
            return None                 # too long ago to know
        boxes = []
        for serial, box in reversed(self.recent):
            if serial <= seen:
                break
            if box is None:
                return None
            box = meet(box, part)
            if box is not None and box not in boxes:
                boxes.append(box)
        return boxes


class ScreenCapture:
    def __init__(self, display_name=None):
        self.d = display.Display(display_name)
        self.d.set_error_handler(self._x_error)
        for ext in ("Composite", "DAMAGE", "XFIXES", "SHAPE"):
            if not self.d.has_extension(ext):
                self.d.close()
                raise RuntimeError(
                    "The X server has no %s extension; the magnifier needs it." % ext)
        self.d.composite_query_version()
        self.d.damage_query_version()
        self.d.xfixes_query_version()
        try:
            self.render = Render(self.d)
        except RuntimeError:
            self.d.close()
            raise
        self.screen = self.d.screen()
        self.root = self.screen.root
        geo = self.root.get_geometry()
        self.width, self.height = geo.width, geo.height
        self.forget_monitor()
        self.windows = {}        # id -> WinInfo
        self.stack = []          # ids, bottom to top
        self.unsure = False      # may that order be wrong?
        self.changes = Changes()
        self.dirty = set()       # windows whose last change we have seen
        self.ours = {}           # our own windows, by who owns them
        self.exclude = frozenset()      # and all of them together
        self.hide_owners = set() # who wants the real pointer hidden
        self.pointer_hidden = False
        self.background = None
        self.background_pic = None
        self.root_pixmap_atom = self.d.intern_atom("_XROOTPMAP_ID")
        self.wm_state_atom = self.d.intern_atom("WM_STATE")
        self.compositor_atom = self.d.intern_atom(
            "_NET_WM_CM_S%d" % self.d.get_default_screen())
        self.cursors = collections.OrderedDict()        # the pointer's pictures
        self.cursor_now = None                          # which one it has now

        self.root.change_attributes(event_mask=X.SubstructureNotifyMask
                                    | X.StructureNotifyMask
                                    | X.PropertyChangeMask)
        self.root.composite_redirect_subwindows(composite.RedirectAutomatic)
        self.d.xfixes_select_cursor_input(self.root,
                                          xfixes.XFixesDisplayCursorNotifyMask)
        self.d.xfixes_select_selection_input(
            self.root, self.compositor_atom,
            xfixes.XFixesSetSelectionOwnerNotifyMask
            | xfixes.XFixesSelectionWindowDestroyNotifyMask
            | xfixes.XFixesSelectionClientCloseNotifyMask)
        self._find_compositor()
        self._watch_mouse()
        children = self.root.query_tree().children
        # What we heard until now happened before that answer.
        self.d.display.event_queue.clear()
        for child in children:
            self._learn(self._add(child))
        self.d.sync()

    def _watch_mouse(self):
        """Have the X server say when the mouse moves (XInput 2.2: also while
        a menu is open). Without it we still look a few times a second."""
        self.mouse_events = False       # can the X server tell us?
        self.mouse_heard = False        # does it, now?
        self.moves = 0                  # how often it did since the last turn
        if not self.d.has_extension("XInputExtension"):
            return
        try:
            xinput.XIQueryVersion(
                display=self.d.display,
                opcode=self.d.display.get_extension_major(xinput.extname),
                major_version=2, minor_version=2).major_version
        except error.XError:
            return
        events = self.d.display.event_classes.copy()
        events[ge.GenericEventCode] = _MouseMoved
        self.d.display.event_classes = events
        self.mouse_events = True
        self.hear_mouse(True)

    def hear_mouse(self, on):
        if self.mouse_events and on != self.mouse_heard:
            self.mouse_heard = on
            self.root.xinput_select_events(
                [(xinput.AllMasterDevices, xinput.RawMotionMask if on else 0)])

    def _find_compositor(self):
        """With a compositor (Marco has one), windows can be see-through.
        Without one, the X server shows them all solid."""
        self.see_through = bool(self.d.get_selection_owner(self.compositor_atom))

    # ----- errors -----

    def _x_error(self, err, request):
        # Windows come and go all the time; a window that vanished between
        # two requests is normal, not a problem.
        self.changes.add()

    # ----- our own windows -----

    def set_ours(self, owner, ids):
        """These windows are ours: leave them out of the picture."""
        self.ours[owner] = frozenset(ids)
        self.exclude = frozenset().union(*self.ours.values())
        for wid in ids:
            info = self.windows.get(wid)
            if info is not None and info.damage is not None:
                self.d.damage_destroy(info.damage)
                info.damage = None

    # ----- the list of windows -----

    def _add(self, win):
        """A new window, above the others. It goes on the list even if it is
        gone again already: what we hear next can say "above that one"."""
        info = self.windows.get(win.id)
        if info is None:
            info = self.windows[win.id] = WinInfo(win)
            self.stack.append(win.id)
        return info

    def _learn(self, info):
        """Ask what a window is like. That is only needed when it shows."""
        try:
            attrs = info.win.get_attributes()
            geo = info.win.get_geometry()
        except error.XError:
            info.input_output = False       # gone; we will hear of it
            return
        info.x, info.y, info.w, info.h = geo.x, geo.y, geo.width, geo.height
        info.bw = geo.border_width
        info.depth = geo.depth
        info.visual = attrs.visual
        info.input_output = attrs.win_class == X.InputOutput
        info.override = bool(attrs.override_redirect)
        info.mapped = attrs.map_state == X.IsViewable
        info.known = True
        if info.mapped:
            self._watch_damage(info)

    def _shows_the_others(self, info):
        """A compositor that starts has the X server make a window over the
        whole screen, on which it draws all the others. We hear of that like
        of any window, but it is not on the X server's list of them."""
        return info.override and info.w >= self.width and info.h >= self.height \
            and info.win.id not in [c.id for c in self.root.query_tree().children]

    def _remove(self, wid, destroyed):
        info = self.windows.pop(wid, None)
        if info is None:
            return
        if wid in self.stack:
            self.stack.remove(wid)
        self._forget_picture(info)
        if info.damage is not None:
            if destroyed:       # the X server has ended it with the window
                self.d.display.free_resource_id(info.damage)
            else:
                self.d.damage_destroy(info.damage)
            info.damage = None

    def _watch_damage(self, info):
        if info.damage is None and info.input_output and info.win.id not in self.exclude:
            info.damage = info.win.damage_create(damage.DamageReportBoundingBox)

    def _restack(self, wid, above):
        """A window went just above another one (0: below all others)."""
        self.stack.remove(wid)
        if above in self.stack:
            self.stack.insert(self.stack.index(above) + 1, wid)
        else:
            self.stack.insert(0, wid)
            self.unsure = self.unsure or bool(above)

    def _read_order(self):
        """Ask the X server which window is above which."""
        self.unsure = False
        children = self.root.query_tree().children
        self._handle_events()               # these all happened before that
        self.unsure = False
        right = [c.id for c in children if c.id in self.windows]
        self.stack = [i for i in self.stack if i not in right] + right

    # ----- events -----

    def fileno(self):
        return self.d.fileno()

    def begin(self):
        """Handle every event that has arrived, and ask for the next ones.
        Returns where the pointer is."""
        # The answer comes after everything the X server had to say before.
        place = _WhereIsPointer(self.d.display, self.root.id).place
        self.moves = 0
        self._handle_events()
        if self.unsure:
            self._read_order()
        for wid in self.dirty:
            info = self.windows.get(wid)
            if info is not None and info.damage is not None:
                self.d.damage_subtract(info.damage)
        self.dirty.clear()
        return place

    def _handle_events(self):
        for _ in range(len(self.d.display.event_queue)):
            self._event(self.d.next_event())

    def finish(self):
        """Send what was drawn. True if more has happened meanwhile."""
        self.d.flush()
        return bool(self.d.display.event_queue)

    def _event(self, e):
        t = e.type
        if t == ge.GenericEventCode:
            self.moves += 1             # the mouse moved
            return
        name = e.__class__.__name__
        if name == "DamageNotify":
            info = self.windows.get(e.drawable.id)
            if info is not None:
                self.dirty.add(e.drawable.id)
                a = e.area
                self.changes.add((info.x + info.bw + a.x, info.y + info.bw + a.y,
                                  a.width, a.height))
        elif name == "DisplayCursorNotify":
            self.cursor_now = e.cursor_serial
        elif name == "Expose":
            self.changes.add()          # a part of our own window must be drawn
        elif isinstance(e, xfixes.SelectionNotify):
            self._find_compositor()
            self.changes.add()
        elif self._windows_changed(e, t):
            # Our own windows moving or showing change nothing in the picture.
            if getattr(getattr(e, "window", None), "id", None) not in self.exclude:
                self.changes.add()

    def _windows_changed(self, e, t):
        """Keep the list of windows right. True if the picture changed."""
        if t == X.CreateNotify:
            if e.parent.id == self.root.id:
                info = self._add(e.window)
                info.x, info.y, info.w, info.h = e.x, e.y, e.width, e.height
            return False                # it is not shown yet
        if t == X.DestroyNotify:
            info = self.windows.get(e.window.id)
            self._remove(e.window.id, True)
            return info is not None and info.mapped
        if t == X.MapNotify:
            info = self.windows.get(e.window.id)
            if info:
                self._forget_picture(info)
                if not info.known:
                    self._learn(info)
                    if self._shows_the_others(info):
                        self._remove(e.window.id, False)
                        return False
                info.mapped = True
                info.override = bool(e.override)
                self._watch_damage(info)
            return bool(info)
        if t == X.UnmapNotify:
            info = self.windows.get(e.window.id)
            if info:
                info.mapped = False
                self._forget_picture(info)
                if info.damage is not None:
                    self.d.damage_destroy(info.damage)
                    info.damage = None
            return bool(info)
        if t == X.ConfigureNotify:
            if e.window.id == self.root.id:
                self.width, self.height = e.width, e.height
                self.forget_monitor()
                self._forget_background()
                return True
            info = self.windows.get(e.window.id)
            if info:
                if (info.w, info.h, info.bw) != (e.width, e.height, e.border_width):
                    # The X server gives it a new pixmap for the new size.
                    self._forget_picture(info)
                info.x, info.y, info.w, info.h = e.x, e.y, e.width, e.height
                info.bw = e.border_width
                self._restack(e.window.id, e.above_sibling.id if e.above_sibling else 0)
            return bool(info and info.mapped)
        if t == X.ReparentNotify:
            if e.parent.id == self.root.id:
                self._learn(self._add(e.window))
            else:
                self._remove(e.window.id, False)
            return True
        if t == X.CirculateNotify:
            wid = e.window.id
            if wid in self.stack:
                self.stack.remove(wid)
                if e.place == X.PlaceOnTop:
                    self.stack.append(wid)
                else:
                    self.stack.insert(0, wid)
            return True
        if t == X.PropertyNotify and e.atom == self.root_pixmap_atom:
            self._forget_background()
            return True
        return False

    # ----- which windows are where -----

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

    def monitor(self, px, py):
        """The box of the monitor that holds this point. Asking GTK is a lot of
        work, so the answer is kept while the point stays on that monitor."""
        if not meet(self.last_monitor, (px, py, 1, 1)):
            everything = (0, 0, self.width, self.height)
            self.last_monitor = meet(monitor_at(px, py) or everything, everything) or everything
        return self.last_monitor

    def forget_monitor(self):
        """The monitors are others now, or in other places."""
        self.last_monitor = (0, 0, 0, 0)

    def locked(self, px, py):
        """Is there a screen lock on the monitor that holds this point? A lock
        is a window that covers it, with no window manager, above all windows
        that have one. (xsecurelock's is one pixel smaller on each side.)"""
        for wid in reversed(self.stack):
            info = self.windows[wid]
            if not info.mapped or not info.input_output or wid in self.exclude:
                continue
            if not info.override:
                return False
            mx, my, mw, mh = self.monitor(px, py)
            x, y, w, h = info.rect
            if x <= mx + 2 and y <= my + 2 and x + w >= mx + mw - 2 and y + h >= my + mh - 2 \
                    and not self._is_no_lock(info):
                return True
        return False

    def _is_no_lock(self, info):
        """Some windows only look like a screen lock: the frames that i3 puts
        around programs, and Linda's line around what has the focus, which is a
        window with a hole. They never become one, so that is remembered."""
        if not info.no_lock:
            try:
                info.no_lock = bool(info.win.shape_query_extents().bounding_shaped) or any(
                    child.get_property(self.wm_state_atom, X.AnyPropertyType, 0, 1)
                    for child in info.win.query_tree().children)
            except error.XError:
                return True             # it has just gone
        return info.no_lock

    def _glassy(self, info):
        return info.depth == 32 and self.see_through

    def layers(self, x0, y0, x1, y1):
        """The windows that show in this part of the screen, bottom to top,
        from the top-most solid one that covers it all. And whether the
        desktop's own background shows too (no window covers it all)."""
        exclude = self.exclude
        found = []
        for wid in reversed(self.stack):
            info = self.windows[wid]
            if not info.mapped or not info.input_output or wid in exclude:
                continue
            x, y, w, h = info.rect
            if x >= x1 or y >= y1 or x + w <= x0 or y + h <= y0:
                continue
            found.append(info)
            if not self._glassy(info) and x <= x0 and y <= y0 and x + w >= x1 and y + h >= y1:
                return False, found[::-1]
        return True, found[::-1]

    # ----- the pictures of the windows -----

    def _pixmap(self, info):
        """The window's own pixmap. Kept until the window gets another size
        or is hidden: then the X server gives it a new one."""
        if info.pix is None:
            failed = error.CatchError()
            pix = info.win.composite_name_window_pixmap(onerror=failed)
            self.d.sync()
            if failed.get_error():
                self.d.display.free_resource_id(pix.id)
                return None             # it was hidden a moment ago
            info.pix = pix
        return info.pix

    def _picture(self, info):
        if info.pic is None:
            fmt = self.render.visual_formats.get(info.visual)
            if fmt is None or self._pixmap(info) is None:
                return None
            info.pic = self.render.picture(info.pix.id, fmt, PAD)
            info.aim = None
        return info.pic

    def _forget_picture(self, info):
        if info.pic is not None:
            self.render.free(info.pic)
            info.pic = None
        if info.pix is not None:
            info.pix.free()
            info.pix = None

    # ----- the desktop's background -----

    def _background_pixmap(self):
        prop = self.root.get_full_property(self.root_pixmap_atom, X.AnyPropertyType)
        if prop and prop.value and prop.value[0]:
            return self.d.create_resource_object("pixmap", int(prop.value[0]))
        return None

    def _forget_background(self):
        self.background = None
        if self.background_pic:
            self.render.free(self.background_pic)
        self.background_pic = None

    def _background(self):
        if self.background is not None:
            return self.background
        bg = np.empty((self.height, self.width, 4), np.uint8)
        bg[...] = (BACKGROUND[2], BACKGROUND[1], BACKGROUND[0], 255)
        try:
            pix = self._background_pixmap()
            if pix is not None:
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

    def _background_picture(self):
        """The background, ready to draw from; 0 if it is only a color."""
        if self.background_pic is None:
            self.background_pic = 0
            try:
                pix = self._background_pixmap()
                if pix is not None and pix.get_geometry().depth == self.screen.root_depth:
                    self.background_pic = self.render.picture(
                        pix.id, self.render.visual_formats[self.screen.root_visual], PAD)
            except error.XError:
                pass
        return self.background_pic

    # ----- drawing the screen, magnified -----

    def paint(self, dst, boxes, sx, sy, z, smooth=True, left=0, top=0):
        """Draw these boxes of a magnified picture of the screen: z times as
        big, with its corner at sx, sy on the screen. dst is a picture on
        the X server to draw on, with its corner at left, top of ours.

        The X server does the work, with the graphics chip. Every pixel is
        drawn only once (but for see-through windows), so this needs little
        of the chip, and can go straight on a window without flickering."""
        if not boxes:
            return
        r = self.render
        under, infos = self.layers(
            max(0, sx + min(b[0] for b in boxes) / z),
            max(0, sy + min(b[1] for b in boxes) / z),
            min(self.width, sx + max(b[0] + b[2] for b in boxes) / z),
            min(self.height, sy + max(b[1] + b[3] for b in boxes) / z))
        glassy = []
        for info in reversed(infos):            # from the top-most one down
            place = _shown(info.rect, sx, sy, z)
            parts = [p for p in (meet(b, place) for b in boxes) if p]
            if not parts or self._picture(info) is None:
                continue                        # an unusual window; leave it out
            aim = (z, sx - info.x, sy - info.y, smooth)
            if self._glassy(info):
                glassy.append((info, aim, parts))
                continue
            self._draw_parts(info, aim, parts, SRC, dst, left, top)
            boxes = cut(boxes, place)
        if under and boxes:
            pic = self._background_picture()
            if pic:
                r.transform(pic, 1 / z, sx, sy)
                r.smooth(pic, smooth)
                for x, y, w, h in boxes:
                    r.composite(SRC, pic, dst, x, y, x - left, y - top, w, h)
            else:
                r.fill(dst, BACKGROUND, [(x - left, y - top, w, h) for x, y, w, h in boxes])
        for info, aim, parts in reversed(glassy):
            self._draw_parts(info, aim, parts, OVER, dst, left, top)

    def _draw_parts(self, info, aim, parts, op, dst, left, top):
        r = self.render
        if info.aim != aim:
            z, dx, dy, smooth = info.aim = aim
            r.transform(info.pic, 1 / z, dx, dy)
            r.smooth(info.pic, smooth)
        for x, y, w, h in parts:
            r.composite(op, info.pic, dst, x, y, x - left, y - top, w, h)

    # ----- reading the screen into this program (for the color filters) -----

    def grab(self, x, y, w, h):
        """A picture of the screen rectangle, as (h, w, 4) uint8 (B, G, R, x).

        Parts outside the screen are black."""
        out = np.zeros((h, w, 4), np.uint8)
        out[..., 3] = 255
        # The part of the rectangle that is on the screen.
        x0, y0 = max(0, x), max(0, y)
        x1, y1 = min(self.width, x + w), min(self.height, y + h)
        if x1 <= x0 or y1 <= y0:
            return out
        under, infos = self.layers(x0, y0, x1, y1)
        if under:
            out[y0 - y:y1 - y, x0 - x:x1 - x] = self._background()[y0:y1, x0:x1]
        for info in infos:
            wx, wy, ww, wh = info.rect
            ix0, iy0 = max(x0, wx), max(y0, wy)
            ix1, iy1 = min(x1, wx + ww), min(y1, wy + wh)
            iw, ih = ix1 - ix0, iy1 - iy0
            pix = self._pixmap(info)
            if pix is None:
                continue
            try:
                img = pix.get_image(ix0 - wx, iy0 - wy, iw, ih, X.ZPixmap, 0xffffffff)
            except error.XError:
                continue
            if len(img.data) != iw * ih * 4:
                continue        # an unusual pixel format; leave it out
            src = np.frombuffer(img.data, np.uint8).reshape(ih, iw, 4)
            dst = out[iy0 - y:iy1 - y, ix0 - x:ix1 - x]
            if self._glassy(info):
                # Premultiplied alpha: result = source + backdrop * (1 - alpha)
                a = src[..., 3:4].astype(np.uint16)
                blended = src[..., :3].astype(np.uint16) + \
                    (dst[..., :3].astype(np.uint16) * (255 - a) + 127) // 255
                dst[..., :3] = np.minimum(blended, 255).astype(np.uint8)
            else:
                dst[..., :3] = src[..., :3]
        return out

    # ----- the pointer -----

    def cursor(self):
        """The pointer's picture now, as a Cursor, or None.

        Every pointer picture has a number of its own on the X server, so
        each is read only once, however often a program changes it."""
        known = self.cursors.get(self.cursor_now)
        if known is not None:
            self.cursors.move_to_end(self.cursor_now)
            return known
        try:
            c = self.d.xfixes_get_cursor_image(self.root)
        except error.XError:
            return None
        if not c.width or not c.height:
            return None
        pixels = np.array(c.cursor_image, dtype=np.uint32).reshape(c.height, c.width)
        cursor = Cursor(c.width, c.height, c.xhot, c.yhot, pixels, c.cursor_serial)
        self.cursor_now = c.cursor_serial
        self.cursors[c.cursor_serial] = cursor
        while len(self.cursors) > 200:
            self.cursors.popitem(last=False)
        return cursor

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
        except (error.XError, error.ConnectionClosedError):
            pass

    def close(self):
        try:
            self.root.composite_unredirect_subwindows(composite.RedirectAutomatic)
            self.d.close()
        except Exception:
            pass


def _shown(rect, sx, sy, z):
    """Where a box of the screen is in a magnified picture (see paint)."""
    x, y, w, h = rect
    left, top = int(round((x - sx) * z)), int(round((y - sy) * z))
    return (left, top, int(round((x + w - sx) * z)) - left,
            int(round((y + h - sy) * z)) - top)


def interval(refresh, most):
    """Seconds from one picture to the next: a whole number of the monitor's
    refreshes (per second), with at most so many pictures per second."""
    return max(1, math.ceil(refresh / max(5, most) - 0.01)) / refresh


class SharedScreen:
    """One ScreenCapture for everyone who draws (the magnified view and the
    pointer styles), kept while anyone uses it, and the clock for them all.

    It sleeps until the X server says that the mouse moved or something
    changed. Then everyone gets a turn to draw, at most as often as the
    screen itself shows a new picture. A few times a second it looks anyway,
    for a pointer that a program moved without the mouse."""

    LOOK_ANYWAY = 200           # milliseconds
    ORDER = ("view", "pointer") # the pointer asks the view where it is now
    # After GTK's own drawing (120), so the settings window keeps working
    # while the mouse moves all the time.
    PRIORITY = 150

    def __init__(self, settings):
        self.s = settings
        self.cap = None
        self.users = {}         # name -> what to call for a turn: call(x, y)
        self.error = None
        self.watch = None
        self.due = None
        self.beat = None
        self.monitors = None
        self.last = 0.0
        self.interval = 1 / 60
        self.place = None       # where the pointer was in the last turn
        self.moved = 0.0        # and when it last was somewhere else
        self.failed = False
        self.complained = -10.0
        settings.listeners.append(self._setting_changed)

    def _setting_changed(self, key, value):
        if key == "frame_rate":
            self._find_speed()
        self.wake()

    def _find_speed(self, *args):
        """For every new picture the fastest monitor shows, or for every
        second, third... one if the setting allows no more. So each picture
        stays for the same time, and movement looks even."""
        from gi.repository import Gdk
        gdk = Gdk.Display.get_default()
        rates = [gdk.get_monitor(i).get_refresh_rate() / 1000
                 for i in range(gdk.get_n_monitors())] if gdk is not None else []
        fastest = max(rates, default=0) or 60
        self.interval = interval(fastest, self.s["frame_rate"])
        if self.cap is not None:
            self.cap.forget_monitor()

    def acquire(self, user, turn):
        from gi.repository import Gdk, GLib
        if self.cap is None:
            try:
                self.cap = ScreenCapture()
            except Exception as exc:
                self.error = str(exc)
                return None
            self.error = None
            self._find_speed()
            screen = Gdk.Screen.get_default()
            if screen is not None and self.monitors is None:
                self.monitors = screen.connect("monitors-changed", self._find_speed)
            self.watch = GLib.io_add_watch(self.cap.fileno(), self.PRIORITY,
                                           GLib.IO_IN | GLib.IO_HUP, self._arrived)
            self.beat = GLib.timeout_add(self.LOOK_ANYWAY, self._look_anyway)
        self.users[user] = turn
        self.wake()
        return self.cap

    def release(self, user):
        self.users.pop(user, None)
        if self.cap is None:
            return
        self.cap.set_ours(user, ())
        self.cap.set_pointer_hidden(user, False)
        if not self.users:
            from gi.repository import GLib
            for source in (self.watch, self.due, self.beat):
                if source:
                    GLib.source_remove(source)
            self.watch = self.due = self.beat = None
            self.cap.close()
            self.cap = None

    # ----- when to draw -----

    def _wait(self):
        """Sleep until the screen can show the next picture."""
        wait = self.last + self.interval - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    def _arrived(self, *args):
        """The X server had something to say. More may come until the next
        picture; that turn handles it all at once."""
        self._wait()
        return self._draw()

    def _look_anyway(self):
        if time.monotonic() - self.last > self.LOOK_ANYWAY / 2000:
            self._draw()
        return self.cap is not None

    def wake(self):
        """Let everyone draw soon, though the X server said nothing."""
        if self.due is None and self.cap is not None:
            from gi.repository import GLib
            wait = self.last + self.interval - time.monotonic()
            self.due = GLib.timeout_add(max(0, int(wait * 1000)), self._woken,
                                        priority=self.PRIORITY)

    def _woken(self):
        self.due = None
        self._wait()
        self._draw()
        return False

    def _draw(self):
        """Everyone's turn. False if nobody uses the screen any more."""
        cap = self.cap
        if cap is None:
            return False
        start = time.monotonic()
        more = True
        self.failed = False
        try:
            place = self._try(cap.begin)
            if place is None:           # who knows what we have missed?
                cap.unsure = True
                cap.changes.add()
            else:
                more = self._follow(place, start)
                for user in self.ORDER:
                    if user in self.users:
                        self._try(self.users[user], *place)
            if self.failed:             # better two pointers than none
                for user in self.users:
                    cap.set_pointer_hidden(user, False)
            more = cap.finish() or more
        except error.ConnectionClosedError as exc:
            self._broken(exc)
            return False
        # When drawing takes long, leave time for the rest of the computer (but
        # do not wait long because the X server did not answer for a while).
        took = time.monotonic() - start
        self.last = start + max(0.0, took + min(took * 0.3, 0.1) + 0.001 - self.interval)
        if more:
            self.wake()
        return True

    def _follow(self, place, now):
        """A mouse can say 1000 times a second that it moved, and hearing it
        each time is a lot of work. When it says so more often than the
        screen can show it, do not listen, but look at every picture where
        it is, until it rests. True if there must be a next turn for that."""
        if place != self.place:
            self.place = place
            self.moved = now
        if self.cap.mouse_heard:
            if self.cap.moves < 3:
                # Nobody says that it moved when a finger on the screen or a
                # program (a head tracker) moves it. Then look, too.
                return self.cap.moves == 0 and now - self.moved < 0.1
            self.cap.hear_mouse(False)
        elif now - self.moved > 0.1:
            self.cap.hear_mouse(True)       # and one more look, after that
        return self.cap.mouse_events

    def _try(self, what, *args):
        """Something wrong with one picture must not end the magnifier, which
        the person needs to see. Say so in the log, and go on; the real pointer
        shows until all is drawn again."""
        try:
            return what(*args)
        except error.ConnectionClosedError:
            raise
        except Exception:
            self.failed = True
            now = time.monotonic()
            if now - self.complained > 10:
                self.complained = now
                traceback.print_exc(file=sys.stderr)
            return None

    def _broken(self, exc):
        self.error = str(exc) or exc.__class__.__name__
        print("sona-magnifier: lost the X server: %s" % self.error, file=sys.stderr)
        for user in list(self.users):
            owner = getattr(self.users[user], "__self__", None)
            if owner is not None:
                owner.error = self.error
                owner.stop()


def cover(x, y, w, h):
    """The whole pixels that show in a part of the screen, with one more
    around them, which smooth edges need."""
    left, top = int(math.floor(x)) - 1, int(math.floor(y)) - 1
    return left, top, int(math.ceil(x + w)) + 1 - left, int(math.ceil(y + h)) + 1 - top
