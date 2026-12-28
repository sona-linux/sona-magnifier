"""A test window with known colors, for the private-display test.

White, with a red square at 100..200, a blue square at 600..700 x
400..500, and a green button at 1000..1200 x 700..760. SIGUSR1 moves the
keyboard focus to the green button; SIGUSR2 highlights some text (sets
the PRIMARY selection). SIGHUP moves the focus to the start button, and
then the program does not answer for 1.5 seconds.
"""

import signal
import time

import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402


def draw(widget, cr):
    cr.set_source_rgb(1, 1, 1)
    cr.paint()
    cr.set_source_rgb(1, 0, 0)
    cr.rectangle(100, 100, 100, 100)
    cr.fill()
    cr.set_source_rgb(0, 0, 1)
    cr.rectangle(600, 400, 100, 100)
    cr.fill()
    return False


win = Gtk.Window(title="Magnifier test page")
win.set_decorated(False)
win.move(0, 0)
win.set_default_size(1280, 800)
fixed = Gtk.Fixed()
area = Gtk.DrawingArea()
area.set_size_request(1280, 800)
area.connect("draw", draw)
fixed.put(area, 0, 0)
start = Gtk.Button(label="start")
fixed.put(start, 10, 740)
green = Gtk.Button(label="")
green.set_name("green")
green.connect("clicked", lambda b: print("clicked", flush=True))
green.set_size_request(200, 60)
fixed.put(green, 1000, 700)
css = Gtk.CssProvider()
css.load_from_data(b"#green { background: #00ff00; background-image: none;"
                   b" border: none; box-shadow: none; }")
Gtk.StyleContext.add_provider_for_screen(Gdk.Screen.get_default(), css, 800)
win.add(fixed)
win.connect("destroy", Gtk.main_quit)
win.show_all()
start.grab_focus()


def focus_green():
    start.grab_focus()          # so that it is a change, always
    green.grab_focus()
    return True


def select_text():
    Gtk.Clipboard.get(Gdk.SELECTION_PRIMARY).set_text("Hello from the test", -1)
    return True


def focus_start_and_hang():
    green.grab_focus()
    start.grab_focus()
    GLib.timeout_add(1, hang)
    return True


def hang():
    print("hangs", flush=True)
    time.sleep(1.5)
    print("answers again", flush=True)
    return False


GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGHUP, focus_start_and_hang)
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR1, focus_green)
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGUSR2, select_text)
GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, Gtk.main_quit)
Gtk.main()
