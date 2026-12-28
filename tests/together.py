"""Checks the magnifier together with what else can be going on: a key
pressed while it is busy, a program that hangs, the box around the focus, a
pointer over the view, a screen reader, a screen lock, two monitors, and
GTK at twice its size. With 1 or 2 it does only that half of them.
"""

import os
import signal
import subprocess
import sys
import time

import gi
gi.require_version("Atspi", "2.0")
from gi.repository import Atspi  # noqa: E402
from Xlib import X
from session import (HERE, T, check, d, finish, move, picture, pictures, pixel, root, save,
                     start_magnifier, stop_magnifier, wait_for)

VIEW = "Sona Magnifier view"
PAGE = int(os.environ["FIXTURE_PID"])
RED, WHITE, BLUE, GREEN = (255, 0, 0), (255, 255, 255), (0, 0, 255), (0, 255, 0)
BLACK, CYAN, YELLOW, LOCK = (0, 0, 0), (0, 255, 255), (255, 217, 0), (20, 90, 130)


def near(a, b, tol=40):
    return all(abs(i - j) <= tol for i, j in zip(a, b))


def shows(name, *places):
    """At each place (x, y, color), that color can soon be seen."""
    ok = wait_for(lambda: all(near(pixel(x, y), color) for x, y, color in places))
    check(name, ok, ", ".join("%d,%d is %s" % (x, y, pixel(x, y)) for x, y, _ in places))


def count(x, y, w, h, color, tol=40):
    """How many pixels of this box have this color."""
    part = picture()[y:y + h, x:x + w, ::-1].astype(int)
    return int((abs(part - color) <= tol).all(axis=2).sum())


def jump_to_and_fro(seconds):
    """The mouse jumps between the blue square and the white page. The
    longest time until the view shows the new place."""
    longest, end = 0.0, time.monotonic() + seconds
    while time.monotonic() < end:
        for place, color in (((650, 450), BLUE), ((400, 300), WHITE)):
            start = time.monotonic()
            move(*place)
            while not near(pixel(600, 380), color) and time.monotonic() - start < 3:
                time.sleep(0.003)
            longest = max(longest, time.monotonic() - start)
    return longest


def on_the_accessibility_bus():
    """The names of all windows that a screen reader can find there."""
    desktop = Atspi.get_desktop(0)
    programs = [desktop.get_child_at_index(i) for i in range(desktop.get_child_count())]
    return [p.get_child_at_index(i).get_name() or "?" for p in filter(None, programs)
            for i in range(p.get_child_count())]


def lock_window(x, y, w, h):
    win = root.create_window(x, y, w, h, 0, X.CopyFromParent, override_redirect=True,
                             background_pixel=LOCK[0] << 16 | LOCK[1] << 8 | LOCK[2])
    win.map()
    d.sync()
    return win


def stays_locked(name, *boxes):
    """All of these boxes show the screen lock, and it stays so."""
    def other():
        return sum(w * h - count(x, y, w, h, LOCK, 2) for x, y, w, h in boxes)
    covered = wait_for(lambda: not other(), 3)
    move(600, 500)
    time.sleep(1)
    check(name, covered and not other(), "%d pixels show" % other())


def hangs():
    with open(os.path.join(T, "fixture.log")) as f:
        return "hangs" in f.read()


def a_key():
    """A key, while the magnifier is busy."""
    move(400, 300)
    program = start_magnifier(VIEW, zoom=2.0)
    shows("zoom 2: the page's 110,130 (red) is at 60,60", (60, 60, RED))
    os.kill(program.pid, signal.SIGSTOP)
    # (The first key in this session. With it the X server says that the keyboard
    # is another one, as it does when a person has two.)
    subprocess.run(["xdotool", "key", "--clearmodifiers", "super+alt+i"], check=True)
    os.kill(program.pid, signal.SIGCONT)
    shows("a key counts, also the first one on another keyboard", (60, 60, CYAN))
    stop_magnifier(program)


def a_program_that_hangs():
    """A program that does not answer: one that is starting, or very busy."""
    move(400, 300)
    program = start_magnifier(VIEW, zoom=2.0)
    shows("the same, in normal colors", (60, 60, RED))
    time.sleep(2)                           # until it listens for the focus
    usual = jump_to_and_fro(1)
    os.kill(PAGE, signal.SIGHUP)
    began = wait_for(hangs, 3)
    longest = jump_to_and_fro(1.1)
    check("a program that does not answer does not hold up the view",
          began and longest < usual + 0.2, "%.2f seconds, usually %.2f" % (longest, usual))
    time.sleep(0.8)
    os.kill(PAGE, signal.SIGUSR1)
    shows("when it answers again, its focus is followed", (900, 660, GREEN))
    stop_magnifier(program)


def the_focus_box():
    """The box around the keyboard focus."""
    move(400, 300)
    program = start_magnifier(VIEW, zoom=3.0, focus_box=True)
    time.sleep(2)
    os.kill(PAGE, signal.SIGUSR1)
    shows("zoom 3: the view follows the focus to the green button", (740, 590, GREEN))
    wait_for(lambda: count(430, 520, 12, 100, YELLOW) >= 380)
    for side, box in (("left", (430, 520, 12, 100)), ("right", (1038, 520, 12, 100)),
                      ("top", (600, 490, 100, 12)), ("bottom", (600, 678, 100, 12))):
        check("focus box: yellow and black lines on the %s of it" % side,
              count(*box, YELLOW) >= 380 and count(*box, BLACK) >= 90,
              (count(*box, YELLOW), count(*box, BLACK)))
    save(picture(), "focus-box")
    stop_magnifier(program)


def a_pointer_over_the_view():
    """A pointer over the view, when the view does not draw one."""
    move(250, 250)
    program = start_magnifier(VIEW, zoom=2.0, show_pointer=False, pointer_style="invert",
                              pointer_size=3.0)
    check("over the view, an inverting pointer inverts what the view shows",
          wait_for(lambda: count(245, 245, 60, 55, CYAN) >= 300), count(245, 245, 60, 55, CYAN))
    save(picture(), "inverting-pointer")
    stop_magnifier(program)
    move(400, 500)
    program = start_magnifier(VIEW, zoom=2.0, show_pointer=False, invert=True,
                              pointer_style="contrast", pointer_size=3.0)
    check("over the dark view, a pointer of the opposite color is light",
          wait_for(lambda: count(395, 495, 90, 120, WHITE) >= 150), count(395, 495, 90, 120, WHITE))
    save(picture(), "contrast-pointer")
    stop_magnifier(program)


def a_very_big_pointer():
    """A very big pointer, with the magnifier off."""
    square = root.create_pixmap(64, 64, 1)
    square.fill_rectangle(square.create_gc(foreground=1), 0, 0, 64, 64)
    patch = root.create_window(300, 100, 20, 20, 0, 0, X.InputOnly, X.CopyFromParent,
                               override_redirect=True,
                               cursor=square.create_cursor(square, (0, 0, 0), (0, 0, 0), 0, 0))
    patch.map()
    move(310, 110)
    program = start_magnifier("Sona Magnifier pointer", on_at_start=False, pointer_style="color",
                              pointer_size=8.0, pointer_outline_width=1)
    shows("a pointer of 64 pixels, 8 times as big, shows whole", (315, 115, (255, 255, 0)),
          (815, 615, (255, 255, 0)), (826, 400, BLACK), (600, 626, BLACK), (840, 400, WHITE),
          (600, 640, WHITE))
    save(picture(), "very-big-pointer")
    stop_magnifier(program)
    patch.destroy()


def a_pointer_that_a_program_moves():
    """A pointer that a program moves, as a head tracker does."""
    program = start_magnifier(VIEW, zoom=2.0)
    time.sleep(1)
    drawn = pictures(VIEW, 1.5, lambda n: root.warp_pointer(400 + 4 * n, 300))
    check("the view follows it smoothly", drawn >= 20, "%d pictures in 1.5 seconds" % drawn)
    stop_magnifier(program)


def a_screen_reader_and_a_screen_lock():
    """A screen reader, that looks for what is under the mouse."""
    move(400, 300)
    program = start_magnifier(VIEW, zoom=2.0, pointer_style="color", pointer_size=3.0)
    shows("the view shows, with a big pointer in it", (60, 60, RED), (650, 420, (255, 255, 0)))
    # The X server says whose window is there: not one that lets clicks through.
    under = root.translate_coords(root, 400, 300).child
    found = on_the_accessibility_bus()
    check("a screen reader finds the page under the mouse, and not the magnifier's windows",
          "Magnifier test page" in found and "Sona Magnifier view" not in found
          and "Sona Magnifier pointer" not in found
          and "sona-magnifier" not in str(under.get_wm_class()).lower(),
          (found, under.get_wm_class()))

    # A screen lock: a window that covers everything, and stays on top.
    lock = lock_window(1, 1, 1278, 798)     # as big as xsecurelock's
    stays_locked("the screen lock covers the view and the drawn pointer, and stays on top",
                 (1, 1, 1278, 798))
    lock.destroy()
    d.sync()
    shows("after it, the view shows where the mouse is now", (740, 300, BLUE))
    stop_magnifier(program)


def two_monitors():
    """Two monitors: the view fills the one with the mouse."""
    move(150, 150)
    program = start_magnifier(VIEW, zoom=2.0, command=(
        "test-python", os.path.join(HERE, "two_monitors.py"), "--background"))
    shows("two monitors: the left one is magnified, the right one is not",
          (250, 250, RED), (150, 150, WHITE), (650, 450, BLUE), (1100, 730, GREEN))
    save(picture(), "two-monitors")
    move(1100, 730)
    shows("the mouse on the right one: now that is magnified, and the left one is not",
          (800, 650, GREEN), (650, 450, WHITE), (150, 150, RED), (250, 250, WHITE))
    locks = [lock_window(640, 0, 640, 800), lock_window(0, 0, 640, 800)]
    move(900, 300)
    # (Between them is a shadow, that the window manager's compositor draws.)
    stays_locked("a screen lock with a window for each monitor stays on top",
                 (0, 0, 620, 800), (660, 0, 620, 800))
    for lock in locks:
        lock.destroy()
    stop_magnifier(program)


def twice_its_size():
    """Everything drawn at twice its size: the view still fills the screen."""
    move(150, 150)
    program = start_magnifier(VIEW, zoom=2.0, env=dict(os.environ, GDK_SCALE="2"))
    shows("GTK at twice its size: the page's 125,125 is at 250,250, and 75,75 at 150,150",
          (250, 250, RED), (150, 150, WHITE))
    move(1100, 730)
    shows("...and in the far corner, its 1195,705 (green) is at 1110,610", (1110, 610, GREEN))
    stop_magnifier(program)


FIRST = [a_key, a_program_that_hangs, the_focus_box, a_pointer_over_the_view]
SECOND = [a_very_big_pointer, a_pointer_that_a_program_moves, a_screen_reader_and_a_screen_lock,
          two_monitors, twice_its_size]
for part in {"1": FIRST, "2": SECOND}.get("".join(sys.argv[1:]), FIRST + SECOND):
    part()
finish()
