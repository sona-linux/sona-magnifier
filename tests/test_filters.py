import numpy as np

from sona_magnifier.filters import SCHEME_IDS, ColorFilter


def pixel(b, g, r):
    img = np.zeros((1, 1, 4), np.uint8)
    img[0, 0] = (b, g, r, 255)
    return img


def test_normal_changes_nothing():
    f = ColorFilter()
    assert f.is_identity
    img = pixel(10, 20, 30)
    assert tuple(f.apply(img)[0, 0, :3]) == (10, 20, 30)


def test_invert():
    f = ColorFilter(invert=True)
    assert tuple(f.apply(pixel(0, 100, 255))[0, 0, :3]) == (255, 155, 0)


def test_black_on_white_makes_text_black_and_page_white():
    f = ColorFilter("black_on_white")
    assert tuple(f.apply(pixel(40, 40, 40))[0, 0, :3]) == (0, 0, 0)
    assert tuple(f.apply(pixel(230, 230, 230))[0, 0, :3]) == (255, 255, 255)


def test_white_on_black_is_the_other_way():
    f = ColorFilter("white_on_black")
    assert tuple(f.apply(pixel(40, 40, 40))[0, 0, :3]) == (255, 255, 255)
    assert tuple(f.apply(pixel(230, 230, 230))[0, 0, :3]) == (0, 0, 0)


def test_yellow_on_blue_in_blue_green_red_order():
    f = ColorFilter("yellow_on_blue")
    # Dark text -> yellow (red 255, green 255, blue 0)
    assert tuple(f.apply(pixel(0, 0, 0))[0, 0, :3]) == (0, 255, 255)
    # Light page -> dark blue (blue 140)
    assert tuple(f.apply(pixel(255, 255, 255))[0, 0, :3]) == (140, 0, 0)


def test_invert_swaps_a_scheme():
    f = ColorFilter("yellow_on_black", invert=True)
    assert tuple(f.apply(pixel(255, 255, 255))[0, 0, :3]) == (0, 255, 255)


def test_contrast_pushes_away_from_the_middle():
    f = ColorFilter(contrast=50)
    out = f.apply(pixel(100, 128, 160))[0, 0, :3]
    assert out[0] < 100 and out[2] > 160


def test_every_scheme_runs_on_a_big_picture():
    img = np.random.default_rng(1).integers(0, 255, (300, 400, 4), dtype=np.uint8)
    for sid in SCHEME_IDS:
        for inv in (False, True):
            out = ColorFilter(sid, inv, 30, -10).apply(img.copy())
            assert out.shape == img.shape and out.dtype == np.uint8
