"""Tests for what moves behind the lyrics of homemade songs."""

import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

import pikaraoke
from pikaraoke.karaoke import Karaoke
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.visuals import OFF, RANDOM, STYLES, Visuals
from pikaraoke.routes.controller import controller_bp
from tests.conftest import make_route_app

OWN = "/songs/Weezer - Hash pipe (BehmKaraoke Version).mp4"
OTHER = "/songs/Abba - SOS---abcdefghijk.mp4"


@pytest.fixture
def default():
    return {"default_visual": OFF}


@pytest.fixture
def visuals(tmp_path, default):
    db = KaraokeDatabase(str(tmp_path / "test.db"))
    for path in (OWN, OTHER):
        db.execute("INSERT INTO songs (file_path, format) VALUES (?, 'mp4')", (path,))
    yield Visuals(db, MagicMock(get_or_default=default.get))
    db.close()


def test_a_song_keeps_its_choice_whatever_the_default_is(visuals, default):
    assert visuals.of(OWN) == {"choice": "", "style": OFF}
    default["default_visual"] = "clouds"
    assert visuals.of(OWN) == {"choice": "", "style": "clouds"}
    visuals.choose(OWN, "storm")
    assert visuals.of(OWN) == {"choice": "storm", "style": "storm"}
    visuals.choose(OWN, OFF)
    assert visuals.of(OWN) == {"choice": OFF, "style": OFF}
    visuals.choose(OWN, "")
    assert visuals.of(OWN) == {"choice": "", "style": "clouds"}


def test_random_stays_the_same_during_a_song(visuals, default):
    default["default_visual"] = RANDOM
    first = visuals.of(OWN)["style"]
    assert first in STYLES and visuals.of(OWN)["style"] == first
    visuals.draw_lots()
    assert visuals.of(OWN)["style"] != first


def test_songs_with_their_own_picture_have_none(visuals, default):
    default["default_visual"] = "clouds"
    assert visuals.of(OTHER) is None and visuals.of(None) is None


def test_a_style_that_no_longer_exists_is_off(visuals):
    visuals.choose(OWN, "gone")
    assert visuals.of(OWN)["style"] == OFF


def test_choosing_reaches_the_screens(visuals):
    k = MagicMock(visuals=visuals)
    k.playback_controller.now_playing_filename = OWN
    Karaoke.choose_visual(k, "gold")
    assert visuals.choice(OWN) == "gold"
    k.update_now_playing_socket.assert_called_once_with()
    k.playback_controller.now_playing_filename = OTHER
    Karaoke.choose_visual(k, "gold")
    assert visuals.choice(OTHER) == ""


def test_every_style_can_be_drawn():
    path = Path(pikaraoke.__file__).parent / "static/js/visual-styles.json"
    assert set(json.loads(path.read_text(encoding="utf-8"))) == set(STYLES)


def test_only_the_host_chooses_and_only_from_the_list():
    client = make_route_app(controller_bp, []).test_client()
    k = MagicMock()
    pick = lambda choice: client.post("/visual", data={"choice": choice}).status_code
    with (
        patch("pikaraoke.routes.controller.get_karaoke_instance", return_value=k),
        patch("pikaraoke.routes.controller.is_admin", return_value=False) as host,
    ):
        assert pick("storm") == 403
        host.return_value = True
        assert (pick("nonsense"), pick("storm")) == (400, 200)
    k.choose_visual.assert_called_once_with("storm")
