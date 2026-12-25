"""The box around the keyboard focus, drawn in the magnified view
(the "Draw a box around the keyboard focus" setting). Only the arithmetic
and cairo here, so it is checked when the package builds."""


def focus_box_rect(rect, sx, sy, z):
    """Where a thing at rect (x, y, width, height on the screen) is in the
    magnified view whose top left shows the screen's point (sx, sy) at
    zoom z: (x, y, width, height) in the view, a little bigger, so the box
    goes around it and not over it."""
    x, y, w, h = rect
    pad = 3
    return ((x - sx) * z - pad, (y - sy) * z - pad, w * z + 2 * pad, h * z + 2 * pad)


def draw_focus_box(cr, box):
    """A thick yellow box with a black line inside it, seen on light and on
    dark alike, like the lens's own border."""
    x, y, w, h = box
    cr.save()
    cr.set_line_width(5)
    cr.set_source_rgb(1.0, 0.85, 0.0)
    cr.rectangle(x, y, w, h)
    cr.stroke()
    cr.set_line_width(2)
    cr.set_source_rgb(0, 0, 0)
    cr.rectangle(x + 3.5, y + 3.5, max(0, w - 7), max(0, h - 7))
    cr.stroke()
    cr.restore()
