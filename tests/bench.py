"""Measures how long a whole-screen picture takes (run by inner.sh with
SMT_DRIVER=bench.py SMT_SCREEN=1920x1080x24)."""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.environ["SMT"], "src"))
from sona_magnifier.capture import ScreenCapture  # noqa: E402
from sona_magnifier.filters import ColorFilter  # noqa: E402

cap = ScreenCapture()
cap.pump()
for name, f in [("no filter", ColorFilter()), ("invert", ColorFilter(invert=True)),
                ("yellow on blue", ColorFilter("yellow_on_blue"))]:
    for w, h, label in [(cap.width, cap.height, "zoom 1, whole screen"),
                        (cap.width // 2, cap.height // 2, "zoom 2"),
                        (cap.width // 4, cap.height // 4, "zoom 4")]:
        t0 = time.monotonic()
        n = 20
        for _ in range(n):
            img = cap.grab(0, 0, w, h)
            f.apply(img)
        ms = 1000 * (time.monotonic() - t0) / n
        print("%-15s %-22s %4dx%-4d %6.1f ms" % (name, label, w, h, ms))
cap.close()
