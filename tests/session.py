"""What together.py, changes.py and bench.py share: the screen, the page,
the program."""

import json
import os
import subprocess
import sys
import time

import cairo
import numpy as np
from Xlib import X, display
from Xlib.ext import damage, xtest

T = os.environ["SMT"]
HERE = os.path.dirname(os.path.abspath(__file__))
SETTINGS = os.path.join(os.environ["XDG_CONFIG_HOME"], "sona-magnifier", "settings.json")

d = display.Display()
root = d.screen().root
W, H = d.screen().width_in_pixels, d.screen().height_in_pixels
d.damage_query_version()
page = None
checks = failed = 0


def check(name, ok, detail=""):
    global checks, failed
    checks += 1
    failed += not ok
    print(("PASS " if ok else "FAIL ") + name + (" (%s)" % (detail,) if detail and not ok else ""),
          flush=True)


def finish():
    print("\n%d checks, %d failed" % (checks, failed))
    sys.exit(1 if failed else 0)


def start_page():
    global page
    page = subprocess.Popen(["test-python", os.path.join(HERE, "restless.py")],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
                            stderr=subprocess.DEVNULL)


def tell(*words):
    page.stdin.write(" ".join(str(w) for w in words) + "\n")
    page.stdin.flush()
    if page.stdout.readline().strip() != "ok":
        raise SystemExit("STOP: the test page has ended")


def pixel(x, y):
    b = root.get_image(x, y, 1, 1, X.ZPixmap, 0xffffffff).data
    return b[2], b[1], b[0]


def picture():
    data = root.get_image(0, 0, W, H, X.ZPixmap, 0xffffffff).data
    return np.frombuffer(data, np.uint8).reshape(H, W, 4)[..., :3].copy()


def save(img, name):
    buf = np.full((H, W, 4), 255, np.uint8)
    buf[..., :3] = img
    s = cairo.ImageSurface.create_for_data(memoryview(buf), cairo.FORMAT_RGB24, W, H, W * 4)
    s.write_to_png(os.path.join(T, "shots", name + ".png"))


def move(x, y):
    xtest.fake_input(d, X.MotionNotify, x=x, y=y)
    d.flush()


def wait_for(cond, seconds=8.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if cond():
            return True
        time.sleep(0.02)
    return False


def shown(name):
    for w in root.query_tree().children:
        try:
            if name in str(w.get_wm_name() or "") and w.get_attributes().map_state == X.IsViewable:
                return w
        except Exception:
            pass                # it has just gone
    return None


def pictures(name, seconds, do=lambda n: None):
    """How often this window is drawn while do is done 60 times a second."""
    watch = shown(name).damage_create(damage.DamageReportNonEmpty)
    drawn = 0
    for n in range(int(60 * seconds)):
        do(n)
        time.sleep(1 / 60)
        if d.pending_events():
            while d.pending_events():
                d.next_event()
            d.damage_subtract(watch)
            d.flush()
            drawn += 1
    d.damage_destroy(watch)
    d.sync()
    return drawn


def start_magnifier(window, command=("sona-magnifier", "--background"), env=None, **settings):
    """Start it with these settings, and wait until it shows a window."""
    os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
    with open(SETTINGS, "w", encoding="utf-8") as f:
        json.dump({"on_at_start": True, "speak_changes": False, **settings}, f)
    log = open(os.path.join(T, "mag.err"), "a")
    program = subprocess.Popen(command, env=env, stderr=log)
    if not wait_for(lambda: shown(window), 15):
        program.kill()
        raise SystemExit("STOP: no window %r" % window)
    return program


def stop_magnifier(program):
    subprocess.run(["sona-magnifier", "--quit"], timeout=10, stderr=subprocess.DEVNULL)
    program.wait(timeout=10)
