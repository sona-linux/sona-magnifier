import numpy as np

from sona_magnifier.focusbox import focus_box_lines, focus_box_rect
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
    picture = np.full((60, 100, 3), 255, np.uint8)
    for color, sides in focus_box_lines((10, 10, 80, 40)):
        for x, y, w, h in sides:
            picture[y:y + h, x:x + w] = color

    def at(px, py):
        return tuple(int(v) for v in picture[py, px])   # red, green, blue

    r, g, b = at(10, 30)            # on the yellow line
    assert r > 200 and g > 180 and b < 60
    r, g, b = at(13, 30)            # the black line inside it
    assert r < 60 and g < 60 and b < 60
    assert at(50, 30) == (255, 255, 255)    # the thing itself is not covered


def test_the_lines_go_all_the_way_around():
    # Also around something tiny, and between two pixels.
    for box in ((10, 10, 80, 40), (20.3, 9.6, 7.4, 7.0), (30, 20, 6, 6)):
        field = np.zeros((60, 100), int)
        for _, sides in focus_box_lines(box):
            for x, y, w, h in sides:
                if w > 0 and h > 0:
                    field[y:y + h, x:x + w] += 1
        ys, xs = field.nonzero()
        outer = field[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
        assert (outer[:5] > 0).all() and (outer[-5:] > 0).all()
        assert (outer[:, :5] > 0).all() and (outer[:, -5:] > 0).all()
        # 2.5 pixels outside the box, on every side.
        assert abs(xs.min() - (box[0] - 2.5)) <= 0.5
        assert abs(ys.max() + 1 - (box[1] + box[3] + 2.5)) <= 0.5
