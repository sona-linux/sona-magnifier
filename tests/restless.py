"""A test page that does what it is told, for changes.py and bench.py.

Each line on its standard input is one thing to do. It answers "ok" when
the X server has done it.

  blocks               the whole page in blocks of 8 by 8 pixels, whose
                       colors say where they are
  box X Y W H R G B    a rectangle on the page
  cursor NAME          the pointer over the page
  busy N               the pointer turns, 60 new pictures a second, as it does
                       while a program starts (1), or no longer (0)
  focus X Y W H        something there gets the keyboard focus
  popup N X Y W H R G B    show or move a menu (N is its number)
  glass N X Y W H R G B    the same, but half see-through
  window N X Y W H         the same, but a normal window with a title
  close N
"""

import itertools
import math
import sys

import cairo
import gi
import numpy as np
gi.require_version("Gtk", "3.0")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, GLib, Gtk  # noqa: E402

screen = Gdk.Screen.get_default()
W, H = screen.get_width(), screen.get_height()
pixels = np.full((H, W, 4), 255, np.uint8)
surface = cairo.ImageSurface.create_for_data(memoryview(pixels), cairo.FORMAT_RGB24, W, H, W * 4)
others = {}
focused = []
turning = []                    # the timer for the busy pointer


def draw(widget, cr):
    cr.set_source_surface(surface, 0, 0)
    cr.paint()
    return False


win = Gtk.Window(title="Restless page")
win.set_decorated(False)
win.set_default_size(W, H)
win.move(0, 0)
area = Gtk.DrawingArea()
area.connect("draw", draw)
layers = Gtk.Overlay()
layers.add(area)
places = Gtk.Fixed()
layers.add_overlay(places)
layers.set_overlay_pass_through(places, True)
win.add(layers)
win.show_all()


def focus(x, y, w, h):
    new = Gtk.Button()
    new.set_size_request(w, h)
    places.put(new, x, y)
    new.show()
    # When many windows close at once, it can be that none has the keyboard.
    win.present_with_time(GdkX11.x11_get_server_time(win.get_window()))
    new.grab_focus()
    focused.append(new)
    if len(focused) > 1:
        focused.pop(0).destroy()


def busy(on):
    while turning:
        GLib.source_remove(turning.pop())
    win.get_window().set_cursor(None)
    if on:
        pictures = []
        for n in range(60):
            s = cairo.ImageSurface(cairo.FORMAT_ARGB32, 24, 24)
            cr = cairo.Context(s)
            cr.set_line_width(5)
            cr.arc(12, 12, 8, n * math.pi / 30, (n + 40) * math.pi / 30)
            cr.stroke()
            pictures.append(Gdk.Cursor.new_from_surface(win.get_display(), s, 12, 12))
        turning.append(GLib.timeout_add(16, turn, itertools.cycle(pictures)))


def turn(pictures):
    win.get_window().set_cursor(next(pictures))
    return True


def other(kind, number, x, y, w, h, *color):
    old = others.get(number)
    if old is not None and old.kind != kind:
        others.pop(number).destroy()
        old = None
    if old is None:
        o = Gtk.Window(type=Gtk.WindowType.TOPLEVEL if kind == "window" else Gtk.WindowType.POPUP,
                       title="Window %d" % number)
        o.kind = kind
        o.set_app_paintable(True)
        if kind == "glass":
            o.set_visual(screen.get_rgba_visual())
        o.connect("draw", paint_other)
        others[number] = o
    o = others[number]
    o.color = [c / 255 for c in color] or [0.8, 0.8, 0.9]
    o.set_default_size(w, h)
    o.resize(w, h)
    o.move(x, y)
    o.show_all()
    o.queue_draw()


def paint_other(o, cr):
    cr.set_operator(cairo.OPERATOR_SOURCE)
    cr.set_source_rgba(*o.color, 0.5 if o.kind == "glass" else 1.0)
    cr.paint()
    return False


def do(line):
    what, *args = line.split()
    if what == "cursor":
        win.get_window().set_cursor(Gdk.Cursor.new_from_name(win.get_display(), args[0]))
        return
    n = [int(a) for a in args]
    if what == "focus":
        GLib.idle_add(focus, *n)
    elif what == "busy":
        busy(n[0])
    elif what == "blocks":
        xs, ys = np.meshgrid(np.arange(W) // 8, np.arange(H) // 8)
        pixels[..., 2], pixels[..., 1], pixels[..., 0] = xs, ys, (xs ^ ys) & 255
        area.queue_draw()
    elif what == "box":
        x, y, w, h = n[:4]
        pixels[y:y + h, x:x + w, :3] = n[6], n[5], n[4]
        area.queue_draw_area(x, y, w, h)
    elif what == "close":
        if n[0] in others:
            others.pop(n[0]).destroy()
    else:
        other(what, *n)


def heard(channel, condition):
    line = sys.stdin.readline()
    if not line:
        Gtk.main_quit()
        return False
    do(line)
    # Let GTK draw it, then wait for the X server.
    while Gtk.events_pending():
        Gtk.main_iteration()
    Gdk.Display.get_default().sync()
    print("ok", flush=True)
    return True


GLib.io_add_watch(0, GLib.PRIORITY_DEFAULT_IDLE, GLib.IO_IN | GLib.IO_HUP, heard)
Gtk.main()
