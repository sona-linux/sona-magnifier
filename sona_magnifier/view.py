"""The magnified view: a full-screen window or a lens that follows the
pointer. Both let every click and key go straight through to the windows
below, so the person works with their programs as usual.
"""

import math
import os
import sys
import time

import cairo

from .focusbox import draw_focus_box, focus_box_rect
from gi.repository import Gdk, GLib, Gtk

from . import filters
from .pointer import PartsCache, is_light, screen_locked

# SONA_MAGNIFIER_DEBUG=1 prints how long reading the screen takes.
DEBUG = bool(os.environ.get("SONA_MAGNIFIER_DEBUG"))

# The magnified pointer is made at most this many times its size; above
# that it is scaled up when drawn.
POINTER_BUILD_MAX = 6.0


def monitor_at(x, y):
    """(x, y, width, height) of the monitor that holds a point, or None."""
    display = Gdk.Display.get_default()
    if display is None:
        return None
    mon = display.get_monitor_at_point(int(x), int(y))
    if mon is None:
        return None
    g = mon.get_geometry()
    return g.x, g.y, g.width, g.height


def pointer_position():
    display = Gdk.Display.get_default()
    seat = display.get_default_seat() if display is not None else None
    if seat is None:
        return None
    _, x, y = seat.get_pointer().get_position()
    return x, y


def _click_through(widget):
    """Clicks and the pointer pass through this window."""
    gdk_win = widget.get_window()
    if gdk_win is not None:
        gdk_win.input_shape_combine_region(cairo.Region(), 0, 0)


def _popup(name):
    win = Gtk.Window(type=Gtk.WindowType.POPUP)
    win.set_title(name)
    win.set_accept_focus(False)
    win.set_focus_on_map(False)
    win.set_app_paintable(True)
    win.set_decorated(False)
    win.get_accessible().set_name(name)
    win.connect("realize", _click_through)
    win.connect("size-allocate", lambda w, a: _click_through(w))
    return win


class Toast:
    """A big message at the top of the screen for a moment ("Zoom 3 times")."""

    def __init__(self):
        self.win = _popup("Sona Magnifier message")
        self.label = Gtk.Label()
        self.label.set_margin_start(28)
        self.label.set_margin_end(28)
        self.label.set_margin_top(14)
        self.label.set_margin_bottom(14)
        self.win.add(self.label)
        css = Gtk.CssProvider()
        css.load_from_data(b"window { background: #000; border: 4px solid #ffd800; }"
                           b" label { color: #ffd800; font-size: 30pt; font-weight: bold; }")
        for w in (self.win, self.label):
            w.get_style_context().add_provider(css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        self.timer = None

    def xid(self):
        gw = self.win.get_window()
        return gw.get_xid() if gw is not None and self.win.get_visible() else None

    def show(self, text):
        self.label.set_text(text)
        self.win.resize(1, 1)
        self.win.show_all()
        # Centred on the monitor the person works on, not across two.
        screen = Gdk.Screen.get_default()
        mx, my, mw = 0, 0, screen.get_width()
        p = pointer_position()
        mon = monitor_at(*p) if p else None
        if mon is not None:
            mx, my, mw = mon[0], mon[1], mon[2]
        w, _ = self.win.get_size()
        self.win.move(mx + max(0, (mw - w) // 2), my + 40)
        gw = self.win.get_window()
        if gw is not None:
            gw.raise_()
        if self.timer:
            GLib.source_remove(self.timer)
        self.timer = GLib.timeout_add(1800, self._hide)

    def _hide(self):
        self.timer = None
        self.win.hide()
        return False


class Magnifier:
    def __init__(self, settings, screen):
        self.s = settings
        self.screen = screen        # the shared screen reader
        self.cap = None
        self.win = None
        self.area = None
        self.toast = Toast()
        self.active = False
        self.timer = None
        self.filter = filters.from_settings(settings)
        self.last_pointer = None
        self.focus_point = None
        self.focus_pending = False
        self.focus_rect = None          # (x, y, width, height) on the screen
        self.poi = None                 # the point the view shows
        self.edge_origin = None         # for "move at the edge" tracking
        self.frame = None               # (surface, array, gx, gy, gw, gh)
        self.geom = None                # (win_x, win_y, win_w, win_h, sx, sy, z)
        self.cursor = None              # the program's pointer picture
        self.cursor_seen = 0
        self.seen_serial = 0
        self.pointer_parts = PartsCache(settings)
        self.last_raise = 0.0
        self.force = True
        self.error = None
        settings.listeners.append(self._setting_changed)

    # ----- turning on and off -----

    def start(self):
        if self.active:
            return True
        self.cap = self.screen.acquire("view")
        if self.cap is None:
            self.error = self.screen.error
            return False
        self.error = None
        self.win = _popup("Sona Magnifier view")
        self.area = Gtk.DrawingArea()
        self.area.connect("draw", self._draw)
        self.win.add(self.area)
        self.active = True
        self.force = True
        self.frame = None
        self.cursor = None
        self.cursor_seen = 0
        self.edge_origin = None
        self.last_pointer = None
        self.focus_pending = False
        self._restart_timer()
        self._tick()
        return True

    def stop(self):
        if not self.active:
            return
        self.active = False
        if self.timer:
            GLib.source_remove(self.timer)
            self.timer = None
        if self.win is not None:
            self.win.destroy()
            self.win = None
            self.area = None
        if self.cap is not None:
            self.screen.release("view")    # also shows the real pointer
            self.cap = None
        self.frame = None
        self.geom = None

    def _restart_timer(self):
        if self.timer:
            GLib.source_remove(self.timer)
        fps = max(5, min(60, int(self.s["frame_rate"])))
        self.timer = GLib.timeout_add(int(1000 / fps), self._tick)

    def _setting_changed(self, key, value):
        if key in ("invert", "color_scheme", "contrast", "brightness"):
            self.filter = filters.from_settings(self.s)
            self.force = True
        elif key == "frame_rate" and self.active:
            self._restart_timer()
        elif key in ("mode", "zoom", "lens_width", "lens_height", "tracking",
                     "smooth", "show_pointer", "pointer_size", "pointer_style",
                     "pointer_color", "pointer_outline_color", "pointer_outline_width"):
            self.edge_origin = None
            self.force = True

    # ----- following focus -----

    def focus_moved(self, x, y, kind, rect=None):
        """The keyboard focus (or the text cursor) moved. The view follows
        it when that is chosen; the focus box, when chosen, goes to the
        focused thing either way."""
        if kind == "focus" and rect is not None:
            self.focus_rect = rect
            if self.s["focus_box"]:
                self.force = True
        if kind == "focus" and not self.s["follow_focus"]:
            return
        if kind == "caret" and not self.s["follow_caret"]:
            return
        self.focus_point = (x, y)
        self.focus_pending = True

    # ----- the work done many times a second -----

    def view_rect(self):
        """Where the magnified view is on the screen, or None."""
        if not self.active or self.win is None or not self.win.get_visible() \
                or self.geom is None:
            return None
        return self.geom[:4]

    def _our_ids(self):
        ids = set()
        for w in (self.win, self.toast.win):
            gw = w.get_window() if w is not None else None
            if gw is not None:
                ids.add(gw.get_xid())
        return ids

    def _shown_ids(self):
        ids = set()
        if self.win is not None and self.win.get_visible():
            ids.add(self.win.get_window().get_xid())
        t = self.toast.xid()
        if t:
            ids.add(t)
        return ids

    def _tick(self):
        if not self.active or self.cap is None:
            return False
        cap = self.cap
        cap.exclude_sets["view"] = self._our_ids()
        try:
            cap.pump()
            p = cap.pointer()
        except Exception as exc:          # the X connection broke
            self.error = str(exc)
            GLib.idle_add(self.stop)
            return False
        s = self.s
        moved = p != self.last_pointer
        if moved:
            self.last_pointer = p
            if s["follow_mouse"] or self.poi is None:
                self.poi = p
                self.focus_pending = False
        if self.focus_pending and self.focus_point is not None:
            self.poi = self.focus_point
            self.focus_pending = False
            moved = True
        if self.poi is None:
            self.poi = p

        z = float(s["zoom"])
        full = s["mode"] != "lens"
        if full and z <= 1.0 and self.filter.is_identity:
            # Nothing to magnify or recolor: stay out of the way.
            if self.win.get_visible():
                self.win.hide()
            self._set_pointer_hidden(False)
            self.force = True
            return True

        geom = self._geometry(z, full)
        wx, wy, ww, wh, sx, sy, _ = geom
        gx, gy = int(math.floor(sx)), int(math.floor(sy))
        gw = int(math.ceil(sx + ww / z)) - gx + 1
        gh = int(math.ceil(sy + wh / z)) - gy + 1

        if not self.win.get_visible():
            self.win.move(wx, wy)
            self.win.resize(ww, wh)
            self.win.show_all()
            self.force = True
        elif self.geom is None or self.geom[:4] != geom[:4]:
            self.win.move(wx, wy)
            self.win.resize(ww, wh)

        regrab = (self.force or cap.serial != self.seen_serial or self.frame is None
                  or self.frame[2:] != (gx, gy, gw, gh))
        if regrab:
            t0 = time.monotonic()
            self.seen_serial = cap.serial
            img = cap.grab(gx, gy, gw, gh)
            self.filter.apply(img)
            surf = cairo.ImageSurface.create_for_data(
                memoryview(img), cairo.FORMAT_RGB24, gw, gh, gw * 4)
            self.frame = (surf, img, gx, gy, gw, gh)
            if DEBUG:
                self._debug_time(time.monotonic() - t0, gw, gh)
        if s["show_pointer"] and (cap.cursor_serial != self.cursor_seen or self.cursor is None):
            self.cursor_seen = cap.cursor_serial
            self.cursor = cap.cursor()
            moved = True

        inside = wx <= p[0] < wx + ww and wy <= p[1] < wy + wh
        # Under a screen lock the view stays below it: the real pointer
        # must show there.
        self._set_pointer_hidden(inside and not screen_locked(cap))
        self._keep_on_top()

        if regrab or moved or self.force or self.geom != geom:
            self.geom = geom
            self.area.queue_draw()
        self.force = False
        return True

    def _debug_time(self, seconds, w, h):
        stats = getattr(self, "_stats", None) or [0, 0.0, time.monotonic()]
        stats[0] += 1
        stats[1] += seconds
        if time.monotonic() - stats[2] >= 5:
            print("sona-magnifier: %d pictures of %dx%d, %.1f ms each" % (
                stats[0], w, h, 1000 * stats[1] / stats[0]), file=sys.stderr, flush=True)
            stats = [0, 0.0, time.monotonic()]
        self._stats = stats

    def _geometry(self, z, full):
        cap = self.cap
        W, H = cap.width, cap.height
        px, py = self.poi
        if full:
            # The monitor that holds the point of interest: with two, the
            # view fills that one, not both with the seam in the middle.
            mon = monitor_at(px, py) or (0, 0, W, H)
            wx, wy, ww, wh = mon
            vw, vh = ww / z, wh / z
            mode = self.s["tracking"]
            if mode == "proportional":
                sx = px - (px - wx) / z
                sy = py - (py - wy) / z
            elif mode == "edge":
                if self.edge_origin is None:
                    self.edge_origin = (px - vw / 2, py - vh / 2)
                ox, oy = self.edge_origin
                mx, my = vw * 0.12, vh * 0.12
                if px < ox + mx:
                    ox = px - mx
                elif px > ox + vw - mx:
                    ox = px - vw + mx
                if py < oy + my:
                    oy = py - my
                elif py > oy + vh - my:
                    oy = py - vh + my
                sx, sy = ox, oy
            else:
                sx, sy = px - vw / 2, py - vh / 2
            sx = min(max(float(wx), sx), wx + ww - vw)
            sy = min(max(float(wy), sy), wy + wh - vh)
            if mode == "edge":
                self.edge_origin = (sx, sy)
        else:
            ww = int(min(max(80, self.s["lens_width"]), W))
            wh = int(min(max(60, self.s["lens_height"]), H))
            wx = int(min(max(0, px - ww // 2), W - ww))
            wy = int(min(max(0, py - wh // 2), H - wh))
            # The point under the pointer stays exactly where it is.
            sx = px - (px - wx) / z
            sy = py - (py - wy) / z
        return (wx, wy, ww, wh, sx, sy, z)

    def _set_pointer_hidden(self, hidden):
        if self.cap is None:
            return
        hidden = bool(hidden and self.s["show_pointer"] and self.active
                      and self.win is not None and self.win.get_visible())
        self.cap.set_pointer_hidden("view", hidden)

    def _keep_on_top(self):
        """Stay above other windows (a menu that opens must be magnified, not
        cover the view), but never fight a screen lock for the top."""
        now = time.monotonic()
        if now - self.last_raise < 0.25:
            return
        ids = self._shown_ids()
        # Our other windows (the pointer) may be above the view.
        if not ids or self.cap.is_on_top(ids, ignore=self.cap.exclude):
            return
        if screen_locked(self.cap):
            return
        self.last_raise = now
        self.win.get_window().raise_()
        t = self.toast.win.get_window()
        if t is not None and self.toast.win.get_visible():
            t.raise_()

    # ----- drawing -----

    def _draw(self, widget, cr):
        cr.set_source_rgb(0, 0, 0)
        cr.paint()
        if self.frame is None or self.geom is None:
            return False
        wx, wy, ww, wh, sx, sy, z = self.geom
        surf, _, gx, gy, _, _ = self.frame
        cr.save()
        cr.scale(z, z)
        cr.translate(-sx, -sy)
        cr.set_source_surface(surf, gx, gy)
        pattern = cr.get_source()
        pattern.set_filter(cairo.FILTER_GOOD if self.s["smooth"] else cairo.FILTER_NEAREST)
        cr.paint()
        cr.restore()
        if self.s["show_pointer"] and self.cursor is not None and self.last_pointer:
            # The pointer in the chosen style, magnified with the screen.
            k = max(1.0, float(self.s["pointer_size"]))
            # Built at most POINTER_BUILD_MAX times, then scaled when drawn:
            # built at zoom 32 times size 8 it would take seconds and
            # gigabytes, each time the pointer's shape changes.
            built = min(k * z, POINTER_BUILD_MAX)
            parts = self.pointer_parts.get(self.cursor, self.cursor_seen, built)
            px, py = self.last_pointer
            light = True
            if parts is not None and parts.style == "contrast":
                img = self.frame[1]
                w0, h0, xhot, yhot, _ = self.cursor
                x0 = int(px - xhot * k) - gx
                y0 = int(py - yhot * k) - gy
                patch = img[max(0, y0):max(0, y0 + int(h0 * k)),
                            max(0, x0):max(0, x0 + int(w0 * k))]
                light = is_light(patch)
            if parts is not None:
                cr.save()
                cr.translate((px - sx) * z, (py - sy) * z)
                f = k * z / built
                cr.scale(f, f)
                parts.draw(cr, 0, 0, light_background=light)
                cr.restore()
        if self.s["focus_box"] and self.focus_rect is not None:
            draw_focus_box(cr, focus_box_rect(self.focus_rect, sx, sy, z))
        if self.s["mode"] == "lens":
            cr.set_line_width(6)
            cr.set_source_rgb(1.0, 0.85, 0.0)
            cr.rectangle(3, 3, ww - 6, wh - 6)
            cr.stroke()
            cr.set_line_width(2)
            cr.set_source_rgb(0, 0, 0)
            cr.rectangle(7, 7, ww - 14, wh - 14)
            cr.stroke()
        return False
