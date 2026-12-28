"""The box around the keyboard focus, drawn in the magnified view
(the "Draw a box around the keyboard focus" setting). Only the arithmetic
here, so it is checked when the package builds."""

YELLOW, BLACK = (255, 217, 0), (0, 0, 0)


def focus_box_rect(rect, sx, sy, z):
    """Where a thing at rect (x, y, width, height on the screen) is in the
    magnified view whose top left shows the screen's point (sx, sy) at
    zoom z: (x, y, width, height) in the view, a little bigger, so the box
    goes around it and not over it."""
    x, y, w, h = rect
    pad = 3
    return ((x - sx) * z - pad, (y - sy) * z - pad, w * z + 2 * pad, h * z + 2 * pad)


def frame(x, y, w, h, yellow, black):
    """The lines of a yellow frame, so many pixels thick, with a black one
    inside it: seen on light and on dark alike. [(color, the four sides as
    boxes), ...]"""
    lines = []
    for color, thick in ((YELLOW, yellow), (BLACK, black)):
        lines.append((color, [(x, y, w, thick), (x, y + h - thick, w, thick),
                              (x, y + thick, thick, h - 2 * thick),
                              (x + w - thick, y + thick, thick, h - 2 * thick)]))
        x, y, w, h = x + thick, y + thick, w - 2 * thick, h - 2 * thick
    return lines


def focus_box_lines(box):
    """A thick yellow box with a black line inside it, like the lens's own
    border. The middle of the yellow line is at box."""
    x, y, w, h = box
    left, top = round(x - 2.5), round(y - 2.5)
    return frame(left, top, round(x + w + 2.5) - left, round(y + h + 2.5) - top, 5, 2)
