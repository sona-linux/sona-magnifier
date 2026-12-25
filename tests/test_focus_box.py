import cairo

from sona_magnifier.focusbox import draw_focus_box, focus_box_rect
from sona_magnifier.settings import DEFAULTS


def test_off_unless_chosen():
    assert DEFAULTS["focus_box"] is False


def test_at_zoom_one_the_box_goes_around_the_thing():
    x, y, w, h = focus_box_rect((100, 50, 80, 20), 0, 0, 1)
    assert x < 100 and y < 50 and x + w > 180 and y + h > 70


def test_magnified_the_box_is_where_the_thing_is_drawn():
    # The view shows the screen from (90, 40) at three times: a button at
    # (100, 50), 80 by 20, is drawn at (30, 30), 240 by 60.
    x, y, w, h = focus_box_rect((100, 50, 80, 20), 90, 40, 3)
    assert abs(x - 27) <= 1 and abs(y - 27) <= 1
    assert abs(w - 246) <= 1 and abs(h - 66) <= 1


def test_drawn_yellow_around_and_black_inside():
    surf = cairo.ImageSurface(cairo.FORMAT_RGB24, 100, 60)
    cr = cairo.Context(surf)
    cr.set_source_rgb(1, 1, 1)
    cr.paint()
    draw_focus_box(cr, (10, 10, 80, 40))
    surf.flush()
    data = surf.get_data()
    stride = surf.get_stride()

    def at(px, py):
        i = py * stride + px * 4
        return data[i + 2], data[i + 1], data[i]    # red, green, blue

    r, g, b = at(10, 30)            # on the yellow line
    assert r > 200 and g > 180 and b < 60
    r, g, b = at(13, 30)            # the black line inside it
    assert r < 60 and g < 60 and b < 60
    assert at(50, 30) == (255, 255, 255)    # the thing itself is not covered
