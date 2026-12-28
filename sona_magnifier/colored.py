"""The screen in the chosen colors, as a picture on the X server.

The colors are worked out in Python, which is far more work than all else
that the magnifier does. So they are kept until something changes there:
while the view follows the mouse, only what comes into it is worked out.
"""

import numpy as np

from .render import PAD, meet

TILE = 32           # pixels: what is ready is known for squares of this size


def _tiles(box):
    """The rows and the columns of the squares that a box touches."""
    x, y, w, h = box
    return slice(y // TILE, (y + h - 1) // TILE + 1), slice(x // TILE, (x + w - 1) // TILE + 1)


class ColoredScreen:
    def __init__(self, cap, win):
        """win is the window that will show it."""
        self.cap = cap
        self.gc = win.gc
        self.screen = (0, 0, cap.width, cap.height)
        self.canvas = win.make_canvas(cap.width, cap.height, PAD)
        self.ready = np.zeros([(n - 1) // TILE + 1 for n in (cap.height, cap.width)], bool)
        self.filter = None
        self.seen = 0               # the last change of the screen that we know of

    def look(self):
        """Where the screen has changed, nothing is ready any more."""
        changed = self.cap.changes.since(self.seen, self.screen)
        self.seen = self.cap.changes.serial
        if changed is None:
            self.ready[:] = False
        else:
            for box in changed:
                self.ready[_tiles(box)] = False

    def show(self, part, color_filter):
        """Make this part of the screen ready, in the colors of this filter."""
        self.look()
        if color_filter is not self.filter:
            self.filter = color_filter
            self.ready[:] = False
        for x, y, w, h in self._missing(part):
            pixels = color_filter.apply(self.cap.grab(x, y, w, h))
            self.cap.render.upload(self.canvas.pixmap, self.gc, self.canvas.depth, pixels, x, y)
        self.ready[_tiles(part)] = True

    def _missing(self, part):
        """The boxes, of whole squares, that this part still needs."""
        rows, columns = _tiles(part)
        missing = ~self.ready[rows, columns]
        if not missing.any():
            return []
        boxes, growing = [], {}         # growing: (left, right) -> top
        for row, line in enumerate(np.vstack([missing, np.zeros_like(missing[:1])]), rows.start):
            ends = np.flatnonzero(np.diff(line, prepend=False, append=False)) + columns.start
            runs = list(zip(ends[::2].tolist(), ends[1::2].tolist()))
            for run in [r for r in growing if r not in runs]:
                left, right, top = *run, growing.pop(run)
                boxes.append(meet((left * TILE, top * TILE, (right - left) * TILE,
                                   (row - top) * TILE), self.screen))
            for run in runs:
                growing.setdefault(run, row)
        return boxes

    def free(self):
        self.canvas.free()
