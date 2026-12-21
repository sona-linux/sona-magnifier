"""The sona-magnifier command. Checks the desktop before GTK is loaded."""

import os
import sys


def main():
    # It reads the screen through X11 (Composite). On Wayland, even with
    # XWayland, it would only see X programs: say so instead of half working.
    if os.environ.get("XDG_SESSION_TYPE") == "wayland" or (
            os.environ.get("WAYLAND_DISPLAY") and not os.environ.get("DISPLAY")):
        print("Sona Magnifier needs an X11 desktop, such as Sona's own or MATE.",
              file=sys.stderr)
        return 1
    os.environ.setdefault("GDK_BACKEND", "x11")
    from .app import main as run
    return run()
