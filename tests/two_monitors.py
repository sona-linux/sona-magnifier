"""Starts the magnifier as if the screen were two monitors, side by side.

The hidden display can only be one, so the place where the magnifier asks
for the monitors is changed; all else is as it is. Run by together.py.
"""

import os
import sys

sys.path[0] = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from sona_magnifier import app, capture, view  # noqa: E402

capture.monitor_at = view.monitor_at = lambda x, y: (640 if x >= 640 else 0, 0, 640, 800)
sys.argv[0] = "sona-magnifier"
sys.exit(app.main())
