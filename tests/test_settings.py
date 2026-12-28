import json

import pytest

from sona_magnifier import settings


@pytest.fixture
def path(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "sona-magnifier").mkdir()
    return tmp_path / "sona-magnifier" / "settings.json"


def test_the_new_standard_speed_reaches_everyone_who_never_changed_it(path):
    s = settings.Settings()
    s.set("zoom", 6.0)
    assert json.loads(path.read_text()) == {"zoom": 6.0}
    assert settings.Settings()["frame_rate"] == settings.DEFAULTS["frame_rate"] > 30


def test_a_speed_the_person_chose_stays(path):
    for rate in (30, 45, 60, 144):
        settings.Settings().set("frame_rate", rate)
        assert settings.Settings()["frame_rate"] == rate


@pytest.mark.parametrize("text", ["", "[]", "3", "{\"zoom\": \"big\"}", "{\"zoom\": 9999}"])
def test_a_damaged_file_does_no_harm(path, text):
    path.write_text(text)
    assert 1.0 <= settings.Settings()["zoom"] <= settings.ZOOM_MAX
