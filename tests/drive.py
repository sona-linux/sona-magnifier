"""Drives Sona Magnifier on a private Xvfb display and checks the screen.

Run only by tests/inner.sh, inside the private session it sets up.
"""

import json
import os
import signal
import subprocess
import sys
import time

import cairo
import numpy as np
from Xlib import X, display

T = os.environ["SMT"]
SPEECH_LOG = os.environ["SONA_MAGNIFIER_SPEECH_LOG"]
SETTINGS = os.path.join(os.environ["XDG_CONFIG_HOME"], "sona-magnifier", "settings.json")
FIXTURE_PID = int(os.environ["FIXTURE_PID"])

d = display.Display()
root = d.screen().root
results = []

RED, WHITE, BLUE, GREEN = (255, 0, 0), (255, 255, 255), (0, 0, 255), (0, 255, 0)
CYAN, YELLOW_BORDER = (0, 255, 255), (255, 217, 0)


def px(x, y):
    data = root.get_image(x, y, 1, 1, X.ZPixmap, 0xffffffff).data
    return (data[2], data[1], data[0])


def near(a, b, tol=40):
    return all(abs(int(i) - int(j)) <= tol for i, j in zip(a, b))


def shot(name):
    geo = root.get_geometry()
    w, h = geo.width, geo.height
    data = root.get_image(0, 0, w, h, X.ZPixmap, 0xffffffff).data
    arr = np.frombuffer(data, np.uint8).reshape(h, w, 4).copy()
    arr[..., 3] = 255
    surf = cairo.ImageSurface.create_for_data(memoryview(arr), cairo.FORMAT_RGB24, w, h, w * 4)
    surf.write_to_png(os.path.join(T, "shots", name + ".png"))


def wait_for(cond, timeout=6.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            if cond():
                return True
        except Exception:
            pass
        time.sleep(0.1)
    return False


def check(name, ok, detail=""):
    results.append((name, ok))
    print(("PASS " if ok else "FAIL ") + name + (" (%s)" % detail if detail and not ok else ""),
          flush=True)


def expect_px(name, x, y, color, timeout=6.0, tol=40):
    ok = wait_for(lambda: near(px(x, y), color, tol), timeout)
    check(name, ok, "pixel %d,%d is %s, wanted %s" % (x, y, px(x, y), color))
    return ok


def key(combo):
    subprocess.run(["xdotool", "key", "--clearmodifiers", combo], check=True)
    time.sleep(0.15)


def mouse(x, y):
    subprocess.run(["xdotool", "mousemove", str(x), str(y)], check=True)
    time.sleep(0.15)


def mag(*args):
    return subprocess.Popen(["sona-magnifier", *args], stderr=open(os.path.join(T, "mag.err"), "a"))


def spoken():
    try:
        with open(SPEECH_LOG, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def expect_spoken(name, text, timeout=4.0):
    ok = wait_for(lambda: text in spoken(), timeout)
    check(name, ok, "speech log: %r" % spoken()[-300:])


def setting(key_):
    # The file keeps only what differs from the defaults.
    sys.path.insert(0, os.path.join(T, "src"))
    from sona_magnifier.settings import DEFAULTS
    with open(SETTINGS, encoding="utf-8") as f:
        return json.load(f).get(key_, DEFAULTS.get(key_))


def region(x, y, w, h):
    data = root.get_image(x, y, w, h, X.ZPixmap, 0xffffffff).data
    a = np.frombuffer(data, np.uint8).reshape(h, w, 4)
    return a[..., 2].astype(int), a[..., 1].astype(int), a[..., 0].astype(int)


def count(x, y, w, h, color, tol=60):
    r, g, b = region(x, y, w, h)
    return int(((abs(r - color[0]) <= tol) & (abs(g - color[1]) <= tol)
                & (abs(b - color[2]) <= tol)).sum())


def expect_count(name, x, y, w, h, color, at_least, timeout=6.0):
    ok = wait_for(lambda: count(x, y, w, h, color) >= at_least, timeout)
    check(name, ok, "%d pixels of %s, wanted %d" % (count(x, y, w, h, color), color, at_least))


def expect_message(name):
    """The big message shows: yellow letters at the top, in the middle."""
    expect_count(name, 340, 45, 600, 70, (255, 216, 0), 200, 1.5)


# ----- before the magnifier -----
mouse(150, 150)
expect_px("test page shows red at 150,150", 150, 150, RED, timeout=10)
check("test page is white at 300,300", near(px(250, 250), WHITE))
shot("0-plain")

# ----- full screen, zoom 2, pointer kept in the middle -----
main = mag("--background")
expect_px("full screen zoom 2: page's 125,125 (red) shows at 250,250", 250, 250, RED, timeout=10)
check("full screen zoom 2: 150,150 now shows the page's 75,75 (white)",
      near(px(150, 150), WHITE))
shot("1-fullscreen-zoom2")

key("super+alt+i")
expect_px("Super+Alt+I inverts: red shows as cyan", 250, 250, CYAN)
expect_spoken("inverting is said aloud", "message: Inverted colors on")
shot("2-inverted")
key("super+alt+i")
expect_px("Super+Alt+I again: back to red", 250, 250, RED)

key("super+alt+c")
ok = wait_for(lambda: (lambda c: c[0] == c[1] == c[2] and c[0] < 120)(px(250, 250)))
check("Super+Alt+C: grayscale turns red into dark gray", ok, str(px(250, 250)))
expect_spoken("the color scheme is said aloud", "message: Grayscale")
key("super+alt+c")   # black on white, high contrast
key("super+alt+c")   # white on black
expect_spoken("white on black is said", "White on black")
ok = wait_for(lambda: near(px(250, 250), WHITE) and near(px(150, 150), (0, 0, 0)))
check("white on black: red square (dark) is white, page is black", ok,
      "%s %s" % (px(250, 250), px(150, 150)))
shot("3-white-on-black")
key("super+alt+c")   # yellow on black
key("super+alt+c")   # black on yellow
key("super+alt+c")   # yellow on blue
expect_spoken("yellow on blue is said", "Yellow on blue")
ok = wait_for(lambda: near(px(250, 250), (255, 255, 0)) and near(px(150, 150), (0, 0, 140)))
check("yellow on blue: red square yellow, page dark blue", ok,
      "%s %s" % (px(250, 250), px(150, 150)))
shot("4-yellow-on-blue")
# All the others, however many there are, until it is normal again.
sys.path.insert(0, os.path.join(T, "src"))
from sona_magnifier.filters import SCHEME_IDS  # noqa: E402
for _ in SCHEME_IDS[SCHEME_IDS.index("yellow_on_blue"):]:
    key("super+alt+c")
expect_px("after every scheme: back to normal colors", 250, 250, RED)
check("color scheme saved as normal", setting("color_scheme") == "normal")

key("super+alt+equal")
expect_spoken("zoom in is said", "message: Zoom 2.5 times")
check("zoom 2.5 saved", wait_for(lambda: setting("zoom") == 2.5))
shot("4b-zoom-2.5")
expect_px("zoom 2.5: page's 120,180 (red) shows at 300,450", 300, 450, RED)
key("super+alt+minus")
expect_spoken("zoom out is said", "message: Zoom 2 times")
expect_px("zoom 2 again: 450,450 shows the page's 225,225 (white)", 450, 450, WHITE)

# ----- the lens -----
mouse(640, 90)
key("super+alt+v")
expect_message("the lens does not cover the big message")
expect_spoken("switching to the lens is said", "message: Lens")
mouse(650, 450)
expect_px("lens: page's 690,450 (blue) shows at 730,450", 730, 450, BLUE)
expect_px("lens: page's 650,480 (blue) shows at 650,510", 650, 510, BLUE)
expect_px("lens: outside the lens the screen is unchanged (red at 150,150)", 150, 150, RED)
expect_px("lens: yellow border on its left edge", 353, 450, YELLOW_BORDER)
shot("5-lens")
mouse(150, 150)
expect_px("lens at the corner: page's 190,190 (red) shows at 230,230", 230, 230, RED)
shot("6-lens-corner")
key("super+alt+bracketright")
check("Super+Alt+] makes the lens bigger", wait_for(lambda: setting("lens_width") == 720),
      str(setting("lens_width")))
key("super+alt+bracketleft")
check("Super+Alt+[ makes it smaller again", wait_for(lambda: setting("lens_width") == 600),
      str(setting("lens_width")))
key("super+alt+v")
expect_spoken("back to full screen is said", "message: Full screen")
expect_px("full screen again", 250, 250, RED)

# ----- reading highlighted text -----
os.kill(FIXTURE_PID, signal.SIGUSR2)
time.sleep(0.5)
key("super+alt+s")
expect_spoken("Super+Alt+S reads the highlighted text", "text: Hello from the test")
key("super+alt+s")
expect_spoken("Super+Alt+S again stops reading", "stop")

# ----- following the keyboard focus -----
for _ in range(4):
    mag("--zoom-in").wait(timeout=10)
check("zoom 4 from the command line", wait_for(lambda: setting("zoom") == 4.0),
      str(setting("zoom")))
mouse(5, 5)
expect_px("zoom 4, pointer at the top left: the page's 175,120 (red) is at 700,480",
          700, 480, RED)
expect_px("zoom 4, pointer at the top left: the page's 300,175 (white) is at 1200,700",
          1200, 700, WHITE)
os.kill(FIXTURE_PID, signal.SIGUSR1)
expect_px("the view follows the keyboard focus to the green button", 640, 480, GREEN,
          timeout=8)
shot("7-focus-followed")

# ----- the settings window -----
mag("--off").wait(timeout=10)
expect_px("--off: the screen is plain again", 150, 150, RED)
# ----- pointer styles, with the magnifier off -----
BLACK = (0, 0, 0)
mouse(400, 300)
check("no drawn pointer before the pointer settings", count(395, 295, 90, 120, BLACK) < 20,
      str(count(395, 295, 90, 120, BLACK)))
for _ in range(4):
    key("super+alt+period")
expect_spoken("a bigger pointer is said", "message: Pointer size 3 times")
check("pointer size 3 saved", wait_for(lambda: setting("pointer_size") == 3.0))
expect_count("the normal pointer, 3 times bigger, is drawn", 395, 295, 90, 120, BLACK, 150)
AUTOSTART = os.path.join(os.environ["XDG_CONFIG_HOME"], "autostart", "sona-magnifier.desktop")
check("a chosen pointer starts at log in", wait_for(lambda: os.path.exists(AUTOSTART)))
check("...with --login, which leaves the magnifier off",
      "Exec=sona-magnifier --login" in open(AUTOSTART).read())
plain_dark = count(395, 295, 90, 120, BLACK)
shot("10-pointer-big")
key("super+alt+p")
expect_spoken("the outline style is said", "Pointer: Normal pointer with an outline")
expect_count("the outline makes the pointer darker around its edge", 385, 285, 110, 140,
             BLACK, plain_dark + 300)
shot("11-pointer-outline")
key("super+alt+p")
expect_spoken("the one color style is said", "Pointer: One color, with an outline")
expect_count("the one color pointer is yellow", 395, 295, 90, 120, (255, 255, 0), 150)
shot("12-pointer-yellow")
key("super+alt+p")
expect_spoken("the opposite of the background style is said", "Opposite of the background")
expect_count("on the white page the pointer is black", 395, 295, 90, 120, BLACK, 150)
mouse(605, 405)
expect_count("on the dark blue square the pointer turns white", 600, 400, 95, 95,
             WHITE, 150)
shot("13-pointer-contrast-on-blue")
key("super+alt+p")
expect_spoken("the inverting style is said", "Pointer: Inverting")
mouse(105, 105)
expect_count("inverting pointer: over red it shows cyan", 100, 100, 100, 100, CYAN, 150)
shot("14-pointer-invert-on-red")
mouse(400, 300)
expect_count("inverting pointer: over white it shows black", 395, 295, 90, 120, BLACK, 150)

# Clicks still reach the program under the pointer.
mouse(1100, 730)
time.sleep(0.3)
subprocess.run(["xdotool", "click", "1"], check=True)
ok = wait_for(lambda: "clicked" in open(os.path.join(T, "fixture.log")).read(), 4)
check("a click goes through the pointer to the button under it", ok)

# Inside the magnified view, the view draws the same inverting pointer.
mouse(110, 110)
mag("--on").wait(timeout=10)
expect_message("turning on: the view does not cover the big message")
expect_count("magnified inverting pointer shows cyan over the magnified red square",
             440, 400, 150, 200, CYAN, 500)
shot("15-pointer-invert-magnified")
mag("--off").wait(timeout=10)

key("super+alt+p")
expect_spoken("back to the normal pointer is said", "Pointer: Normal pointer")
for _ in range(4):
    key("super+alt+comma")
check("pointer back to size 1", wait_for(lambda: setting("pointer_size") == 1.0))
check("the normal pointer no longer starts at log in",
      wait_for(lambda: not os.path.exists(AUTOSTART)))
mouse(400, 300)
ok = wait_for(lambda: count(395, 295, 90, 120, BLACK) < 20)
check("with the normal pointer at size 1, nothing is drawn any more", ok,
      str(count(395, 295, 90, 120, BLACK)))

mag("--settings").wait(timeout=10)
found = wait_for(lambda: subprocess.run(
    ["xdotool", "search", "--name", "^Sona Magnifier$"],
    capture_output=True).returncode == 0, 8)
check("the settings window opens", found)
time.sleep(1.0)
shot("8-settings")


def settings_controls():
    """Every control in the settings window, as a screen reader sees it."""
    import gi
    gi.require_version("Atspi", "2.0")
    from gi.repository import Atspi
    Atspi.init()
    wanted = {"check box", "combo box", "spin button", "slider", "push button",
              "page tab", "text", "toggle button"}
    found = []

    def walk(acc, depth=0):
        if depth > 30:
            return
        role = acc.get_role_name()
        if role in wanted and acc.get_state_set().contains(Atspi.StateType.SHOWING) \
                or role == "page tab":
            found.append((role, acc.get_name()))
        for i in range(acc.get_child_count()):
            child = acc.get_child_at_index(i)
            if child is not None:
                walk(child, depth + 1)

    desktop = Atspi.get_desktop(0)
    for i in range(desktop.get_child_count()):
        app = desktop.get_child_at_index(i)
        for j in range(app.get_child_count()):
            frame = app.get_child_at_index(j)
            if frame is not None and frame.get_name() == "Sona Magnifier":
                walk(frame)
    return found


controls = settings_controls()
for role, name in controls:
    print("   %s: %r" % (role, name))
unnamed = [c for c in controls if not c[1] and c[0] != "text"]
check("the settings window has controls a screen reader can find", len(controls) > 15,
      str(len(controls)))
check("every control in the settings window has a name", not unnamed, str(unnamed))
mag("--on").wait(timeout=10)
time.sleep(1.0)
shot("9-settings-magnified")

# ----- quitting -----
mag("--quit").wait(timeout=10)
try:
    main.wait(timeout=8)
    check("--quit ends the program", True)
except subprocess.TimeoutExpired:
    main.kill()
    check("--quit ends the program", False)
expect_px("after quitting, the screen is plain", 150, 150, RED)

# ----- log in with a chosen pointer and the magnifier not set to start -----
with open(SETTINGS, encoding="utf-8") as f:
    saved = json.load(f)
saved.update(pointer_style="invert", pointer_size=3.0, start_at_login=False, on_at_start=True)
with open(SETTINGS, "w", encoding="utf-8") as f:
    json.dump(saved, f)
login = mag("--login")
mouse(105, 105)
expect_count("at log in, the inverting pointer is drawn", 100, 100, 100, 100, CYAN, 150)
check("at log in, the magnifier stays off (the page is not magnified)",
      near(px(150, 150), RED) and near(px(250, 250), WHITE))
shot("16-login-pointer-only")
mag("--quit").wait(timeout=10)
try:
    login.wait(timeout=8)
    check("--quit ends it", True)
except subprocess.TimeoutExpired:
    login.kill()
    check("--quit ends it", False)
ok = wait_for(lambda: count(100, 100, 100, 100, CYAN) < 20)
check("after quitting, the drawn pointer is gone", ok)

# ----- on Sona's desktop: started with the session, the desktop owns the keys -----
with open(SETTINGS, encoding="utf-8") as f:
    saved = json.load(f)
for k in ("on_at_start", "start_at_login", "pointer_style", "pointer_size"):
    saved.pop(k, None)                  # the defaults: off, and the normal pointer
with open(SETTINGS, "w", encoding="utf-8") as f:
    json.dump(saved, f)
sona_env = dict(os.environ, XDG_CURRENT_DESKTOP="Sona")


def sona_mag(*args):
    return subprocess.Popen(["sona-magnifier", *args], env=sona_env,
                            stderr=open(os.path.join(T, "mag.err"), "a"))


mouse(150, 150)
before = len(spoken())
service = sona_mag("--background")
time.sleep(3)
check("Sona desktop: started in the background, magnification stays off",
      near(px(150, 150), RED) and "Magnifier on" not in spoken()[before:])
key("super+alt+m")
time.sleep(1.5)
check("Sona desktop: the magnifier does not grab Super+Alt+M itself",
      near(px(150, 150), RED) and "Magnifier on" not in spoken()[before:])
sona_mag("--toggle").wait(timeout=10)
expect_spoken("Sona desktop: sona-magnifier --toggle (what the desktop's key runs) turns it on",
              "message: Magnifier on")
sona_mag("--quit").wait(timeout=10)
try:
    service.wait(timeout=8)
    check("Sona desktop: --quit ends it", True)
except subprocess.TimeoutExpired:
    service.kill()
    check("Sona desktop: --quit ends it", False)

# ----- log in: one tick turns it on; a Startup programs switch stays off -----
switched_off = (
    "[Desktop Entry]\nType=Application\nName=Sona Magnifier\n"
    "Exec=sona-magnifier --login\nHidden=true\nX-Sona-Autostart-enabled=false\n")
os.makedirs(os.path.dirname(AUTOSTART), exist_ok=True)
with open(AUTOSTART, "w", encoding="utf-8") as f:
    f.write(switched_off)
with open(SETTINGS, encoding="utf-8") as f:
    saved = json.load(f)
saved.update(start_at_login=True, pointer_style="outline")
saved.pop("on_at_start", None)
with open(SETTINGS, "w", encoding="utf-8") as f:
    json.dump(saved, f)
mouse(150, 150)
login = mag("--login")
check("log in, with only 'Turn the magnifier on when I log in': it magnifies",
      wait_for(lambda: not (near(px(150, 150), RED) and near(px(250, 250), WHITE)),
               timeout=10))
with open(AUTOSTART, encoding="utf-8") as f:
    check("starting does not undo the switch in Startup programs", f.read() == switched_off)
mag("--quit").wait(timeout=10)
try:
    login.wait(timeout=8)
except subprocess.TimeoutExpired:
    login.kill()

# ----- zoom 32 with the biggest outlined pointer: still quick -----
with open(SETTINGS, encoding="utf-8") as f:
    saved = json.load(f)
saved.update(zoom=32.0, pointer_size=8.0, pointer_style="outline", on_at_start=True,
             start_at_login=False)
with open(SETTINGS, "w", encoding="utf-8") as f:
    json.dump(saved, f)
mouse(300, 300)
big = mag("--background")
time.sleep(3)
before = len(spoken())
t0 = time.monotonic()
mag("--zoom-out").wait(timeout=20)
ok = wait_for(lambda: "message: Zoom 31.5 times" in spoken()[before:], timeout=8)
check("zoom 32, pointer size 8: a key is answered quickly",
      ok, "%.1f s" % (time.monotonic() - t0))
check("zoom 32, pointer size 8: the magnifier is still running", big.poll() is None)
shot("17-zoom32-pointer8")
mag("--quit").wait(timeout=10)
try:
    big.wait(timeout=8)
except subprocess.TimeoutExpired:
    big.kill()

failed = [n for n, ok in results if not ok]
print("\n%d checks, %d failed" % (len(results), len(failed)))
sys.exit(1 if failed else 0)
