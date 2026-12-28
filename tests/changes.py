"""Checks that nothing old is ever left in the view.

The magnifier draws only what changed. So after many random changes, the
screen must look just as it does when all of it is drawn again.
"""

import random
import subprocess
import sys
import time

from Xlib import X, error
from session import (H, W, check, d, finish, move, pictures, pixel, picture, root, save,
                     start_magnifier, start_page, stop_magnifier, tell, wait_for)

random.seed(int(sys.argv[1]) if len(sys.argv) > 1 else 7)
d.set_error_handler(lambda err, request: None)      # windows come and go
CURSORS = ["default", "text", "pointer", "move", "crosshair", "not-allowed"]
VIEW, POINTER = "Sona Magnifier view", "Sona Magnifier pointer"


def settled(program=None):
    """The screen, once it has stopped changing and the magnifier (which can
    need a while on a slow computer) has nothing left to do."""
    last, busy, calm = picture(), 0, 0
    for _ in range(200):
        time.sleep(0.12)
        now = picture()
        before, busy = busy, work_done(program)
        calm = calm + 1 if (now == last).all() and busy - before <= 1 else 0
        if calm == 3:
            return now
        last = now
    raise SystemExit("STOP: the screen never came to rest")


def work_done(program):
    """How much processor time it has used, in hundredths of a second."""
    if program is None:
        return 0
    with open("/proc/%d/stat" % program.pid) as f:
        a = f.read().rsplit(")", 1)[1].split()
    return int(a[11]) + int(a[12])


def draw_all_again():
    """Any window that comes or goes makes the magnifier draw everything."""
    w = root.create_window(-20, -20, 1, 1, 0, X.CopyFromParent, override_redirect=True)
    w.map()
    d.sync()
    time.sleep(0.1)
    w.destroy()
    d.sync()
    time.sleep(0.25)


def something():
    """One random thing."""
    what = random.choice(["box"] * 6 + ["mouse"] * 6 + ["cursor", "popup", "glass", "window", "close",
                                                       "flash"])
    x, y = random.randrange(W - 60), random.randrange(H - 60)
    if what == "mouse":
        # Also into the corners, where the full screen view stands still
        # and only the pointer moves.
        if random.random() < 0.4:
            x, y = random.choice([random.randrange(80), W - 1 - random.randrange(80)]), \
                random.choice([random.randrange(60), H - 1 - random.randrange(60)])
        move(x, y)
    elif what == "box":
        tell("box", x, y, random.randrange(1, min(200, W - x)), random.randrange(1, min(120, H - y)),
             *(random.randrange(256) for _ in range(3)))
    elif what == "cursor":
        tell("cursor", random.choice(CURSORS))
    elif what == "close":
        tell("close", random.randrange(4))
    elif what == "flash":
        flash(x, y)
    else:
        tell(what, random.randrange(4), x, y, random.randrange(40, 400), random.randrange(40, 300),
             *(random.randrange(256) for _ in range(3)))
    time.sleep(random.choice([0, 0, 0.004, 0.02]))


def flash(x, y):
    """A window that is gone at once, and menus that went above it."""
    w = root.create_window(x, y, 50, 50, 0, X.CopyFromParent, override_redirect=True)
    if random.random() < 0.5:
        w.map()
    for other in root.query_tree().children:
        try:
            name = str(other.get_wm_name() or "")
            if name.startswith("Window ") and other.get_attributes().override_redirect:
                other.configure(sibling=w, stack_mode=random.choice([X.Above, X.Below]))
        except error.XError:
            pass                # it has just gone
    w.destroy()
    d.sync()


def box_shows(place):
    """Something new gets the focus in a window that did not have the keyboard.
    Its program says so before the new thing has a place on the screen."""
    d.set_input_focus(X.NONE, X.RevertToNone, X.CurrentTime)
    d.sync()
    tell("focus", *place)
    return wait_for(lambda: (picture() == (0, 217, 255)).all(axis=2).sum() > 1000, 1.5)


def scenario(name, rounds, window, focus=None, **settings):
    program = start_magnifier(window, **settings)
    old = []
    if focus:
        for n in range(4):
            tell("close", n)
        # It can take a while until the magnifier listens for the focus.
        check("a yellow box goes around the focus", any(box_shows(focus) for _ in range(8)))
    for n in range(rounds):
        for _ in range(random.randrange(4, 40)):
            something()
        seen = settled(program)
        draw_all_again()
        fresh = settled(program)
        # Rounding may differ a little where two boxes meet.
        off = abs(seen.astype(int) - fresh).max(axis=2) > 8
        if off.any():
            ys, xs = off.nonzero()
            old.append("round %d: %d pixels in x %d..%d, y %d..%d" % (
                n, len(ys), xs.min(), xs.max(), ys.min(), ys.max()))
            save(seen, "%s-%d-seen" % (name.replace(" ", "-"), n))
            save(fresh, "%s-%d-fresh" % (name.replace(" ", "-"), n))
    stop_magnifier(program)
    check("nothing old is left: " + name, not old, "; ".join(old[:4]))
    if program.returncode:
        check("it ended well: " + name, False, "status %s" % program.returncode)


def new_window_manager(*options):
    """Marco starts again, with a compositor or without."""
    marco = subprocess.Popen(["marco", "--replace", *options], stderr=subprocess.DEVNULL)
    compositor = d.intern_atom("_NET_WM_CM_S0")
    check("Marco " + " ".join(options), wait_for(
        lambda: bool(d.get_selection_owner(compositor)) == ("--composite" in options)))
    time.sleep(1)
    return marco


def view_works(when):
    """A menu is magnified, and not in front of the view. Then all is at rest."""
    page, menu = (20, 200, 90), (200, 0, 0)
    tell("box", 0, 0, W, H, *page)
    move(400, 400)
    tell("popup", 0, 390, 390, 60, 60, *menu)
    ok = wait_for(lambda: pixel(395, 395) == page and pixel(W // 2 + 120, H // 2 + 120) == menu)
    check("a menu is magnified " + when, ok, (pixel(395, 395), pixel(W // 2 + 120, H // 2 + 120)))
    time.sleep(0.5)
    drawn = pictures(VIEW, 1)
    check("nothing is drawn while nothing happens " + when, drawn <= 2, "%d pictures" % drawn)
    tell("close", 0)


def glass_looks_right(name, want):
    """A see-through window looks the same magnified as it does plain."""
    for n in range(4):
        tell("close", n)
    tell("box", 300, 300, 200, 200, 20, 200, 90)
    tell("glass", 0, 300, 300, 200, 200, 200, 0, 0)
    move(400, 400)
    settled()
    plain = pixel(430, 430)
    program = start_magnifier(VIEW, mode="fullscreen", zoom=4.0)
    settled(program)
    big = pixel(W // 2 + 4 * 30, H // 2 + 4 * 30)       # the same place
    stop_magnifier(program)
    check(name, all(abs(a - b) <= 3 for seen in (plain, big) for a, b in zip(seen, want)),
          "%s, magnified %s, but it should be %s" % (plain, big, want))
    tell("close", 0)


start_page()
tell("box", 0, 0, W, H, 255, 255, 255)
for _ in range(60):
    x, y = random.randrange(W - 200), random.randrange(H - 100)
    tell("box", x, y, random.randrange(4, 200), random.randrange(4, 100),
         *(random.randrange(256) for _ in range(3)))
check("Marco's compositor runs", wait_for(
    lambda: d.get_selection_owner(d.intern_atom("_NET_WM_CM_S0"))))
glass_looks_right("a see-through window, with a compositor", (110, 100, 45))
scenario("full screen, zoom 2, pointer in the middle", 5, VIEW, mode="fullscreen", zoom=2.0)
scenario("full screen, zoom 6, a big white pointer", 5, VIEW, mode="fullscreen", zoom=6.0,
         pointer_style="color", pointer_color="white", pointer_size=3.0, pointer_outline_width=2)
scenario("full screen, zoom 3, moving at the edge", 5, VIEW, mode="fullscreen", zoom=3.0,
         tracking="edge", pointer_style="invert", pointer_size=2.0)
scenario("lens", 5, VIEW, mode="lens", zoom=2.5, pointer_style="contrast", pointer_size=2.0)
scenario("a box around the focus", 5, VIEW, focus=(W // 3, H // 3, 240, 90), mode="fullscreen",
         zoom=2.0, focus_box=True, follow_mouse=False, pointer_style="color", pointer_size=2.0)
scenario("inverted colors, zoom 1.5", 5, VIEW, mode="fullscreen", zoom=1.5, invert=True)
scenario("yellow on blue at zoom 1", 4, VIEW, mode="fullscreen", zoom=1.0,
         color_scheme="yellow_on_blue", pointer_style="outline")
scenario("only a big pointer", 5, POINTER, on_at_start=False, pointer_style="outline",
         pointer_size=3.0)

program = start_magnifier(VIEW, mode="fullscreen", zoom=4.0)
view_works("at first")
new_window_manager("--no-composite")
view_works("after the compositor ended")
new_window_manager("--composite")
view_works("after a compositor started")
stop_magnifier(program)

marco = new_window_manager("--no-composite")
glass_looks_right("without a compositor it is solid", (100, 0, 0))
scenario("no compositor, zoom 6", 5, VIEW, mode="fullscreen", zoom=6.0,
         pointer_style="color", pointer_size=3.0)
scenario("no compositor, zoom 3, moving at the edge", 5, VIEW, mode="fullscreen", zoom=3.0,
         tracking="edge")
scenario("no compositor, lens", 4, VIEW, mode="lens", zoom=2.0)

marco.terminate()
finish()
