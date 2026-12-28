"""Measures how quickly the magnifier follows, and how much work it is.

  SMT_SCREEN=1920x1080x24 tests/run-private-display-test.sh bench

The hidden display has no graphics chip, so a real one is faster. The work
of the magnifier itself is counted in instructions, as far as Linux allows
it: a hot computer slows down, but has just as many to carry out.
"""

import ctypes
import os
import random
import struct
import time

from session import H, W, d, move, pixel, shown, start_magnifier, start_page, stop_magnifier, tell, wait_for
from Xlib.ext import damage

ZOOM = 6.0
TICK = os.sysconf("SC_CLK_TCK")
random.seed(4)


class Work:
    """What some programs do: instructions, and seconds of processor time."""

    def __init__(self, *pids):
        self.pids = pids
        self.counters = [c for p in pids for t in os.listdir("/proc/%d/task" % p)
                         if (c := self._open(int(t))) >= 0]

    def _open(self, tid):
        # perf_event_open: count this thread's own instructions.
        attr = struct.pack("=IIQQQQQ", 0, 112, 1, 0, 0, 0, 1 << 1 | 1 << 5 | 1 << 6)
        return ctypes.CDLL(None).syscall(298, attr.ljust(112, b"\0"), tid, -1, -1, 0)

    def read(self):
        n = sum(struct.unpack("=Q", os.read(c, 8))[0] for c in self.counters)
        s = 0
        for p in self.pids:
            with open("/proc/%d/stat" % p) as f:
                a = f.read().rsplit(")", 1)[1].split()
            s += int(a[11]) + int(a[12])
        return n, s / TICK


def family(pid):
    """A program and those it started."""
    pids = [pid]
    for p in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open("/proc/%s/stat" % p) as f:
                if int(f.read().rsplit(")", 1)[1].split()[1]) in pids:
                    pids.append(int(p))
        except OSError:
            pass
    return pids


def color(x, y):
    """The color of the page's block of 8 by 8 pixels at x, y."""
    return x // 8, y // 8, (x // 8) ^ (y // 8)


def place():
    """Somewhere for the mouse, so that the probe is in the middle of a block."""
    return (8 * random.randrange(int(W / 16 / ZOOM) + 12, int(W / 8 - W / 16 / ZOOM) - 12) + 4 + SHIFT[0],
            8 * random.randrange(int(H / 16 / ZOOM) + 12, int(H / 8 - H / 16 / ZOOM) - 12) + 4 + SHIFT[1])


PROBE = 240                     # this pixel of the screen, right and down
SHIFT = [int(round(size / (2 * ZOOM) - PROBE / ZOOM)) % 8 for size in (W, H)]


def wanted(x, y):
    return color(int(x - W / (2 * ZOOM) + PROBE / ZOOM), int(y - H / (2 * ZOOM) + PROBE / ZOOM))


def follow(name, times):
    """Milliseconds from a jump of the mouse until the picture shows it."""
    took = []
    for _ in range(times):
        x, y = place()
        time.sleep(random.uniform(0.01, 0.04))
        start = time.monotonic()
        move(x, y)
        while pixel(PROBE, PROBE) != wanted(x, y):
            if time.monotonic() - start > 5:
                raise SystemExit("STOP: the picture never followed")
        took.append(1000 * (time.monotonic() - start))
    took.sort()
    print("%-34s middle %5.1f ms, slowest tenth %5.1f ms, worst %5.1f ms" % (
        name, took[times // 2], took[times * 9 // 10], took[-1]), flush=True)


def steady(name, seconds, rate):
    """The mouse moving all the time (or not at all): pictures and work."""
    before = [w.read() for w in works]
    start = last = time.monotonic()
    pictures = k = 0
    longest = 0.0
    while (now := time.monotonic()) - start < seconds:
        k += 1
        if rate:
            move(400 + k % (W - 800), 300 + k // 5 % (H - 600))
        if d.pending_events():
            while d.pending_events():
                d.next_event()
            d.damage_subtract(watch)
            d.flush()
            pictures += 1
            longest, last = max(longest, now - last), now
        time.sleep(max(0, start + k / (rate or 20) - time.monotonic()))
    took = time.monotonic() - start
    line = "%-34s %4.0f pictures a second" % (name, pictures / took)
    if pictures > 1:
        line += ", longest wait %3.0f ms" % (1000 * longest)
    for w, b, who in zip(works, before, ("magnifier", "X server")):
        n, s = w.read()
        line += "; %s %.1f%% of a core" % (who, 100 * (s - b[1]) / took)
        if w.counters:
            line += ", %.1f million steps" % ((n - b[0]) / took / 1e6)
    print(line, flush=True)


start_page()
tell("blocks")
program = start_magnifier("Sona Magnifier view", mode="fullscreen", zoom=ZOOM,
                          pointer_style="color", pointer_size=3.0, pointer_outline_width=2)
first = place()
move(*first)
if not wait_for(lambda: pixel(PROBE, PROBE) == wanted(*first)):
    raise SystemExit("STOP: the page is not magnified: %s, wanted %s" % (pixel(PROBE, PROBE), wanted(*first)))
time.sleep(2)                   # until it has started completely
follow("the picture shows (warming up) in", 20)
follow("the picture follows the mouse in", 120)
tell("busy", 1)
follow("...while the busy pointer turns, in", 60)
tell("busy", 0)
view = shown("Sona Magnifier view")
watch = view.damage_create(damage.DamageReportNonEmpty)
works = [Work(*family(program.pid)), Work(int(os.environ["XVFB_PID"]))]
steady("nothing happening", 5, 0)
steady("a mouse, 125 reports a second", 5, 125)
steady("a mouse, 1000 reports a second", 5, 1000)
stop_magnifier(program)
