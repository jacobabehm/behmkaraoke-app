"""Tests for choosing the idle screen's music and background."""

import io

import pytest

from pikaraoke.lib.idle_screen import SHUFFLE, IdleScreen
from pikaraoke.lib.preference_manager import PreferenceManager


@pytest.fixture
def idle(tmp_path):
    for name in ("music/a.mp3", "music/b.mp3", "video/waves.mp4", "video/bars.mp4"):
        path = tmp_path / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(name)
    return IdleScreen(
        PreferenceManager(str(tmp_path / "config.ini")),
        str(tmp_path / "music"),
        str(tmp_path / "video" / "waves.mp4"),
        str(tmp_path / "own"),
    )


def test_a_choice_is_kept_and_unknown_files_are_refused(idle):
    assert idle.playlist() == ["a.mp3", "b.mp3"]
    assert idle.choose("music", "b.mp3")
    assert idle.playlist() == ["b.mp3"]
    assert not idle.choose("music", "../config.ini")
    assert not idle.choose("background", SHUFFLE)
    assert idle.choice("background") == "waves.mp4"


def test_own_files_can_be_added_used_and_removed(idle):
    assert idle.add("../../My 100% Song.mp3", io.BytesIO(b"x")) == ("music", "My 100% Song.mp3")
    assert idle.choose("music", "My 100% Song.mp3")
    assert idle.playlist() == ["My 100% Song.mp3"]
    assert idle.remove("music", "My 100% Song.mp3")
    assert idle.choice("music") == SHUFFLE


def test_bundled_files_cannot_be_removed_and_other_types_cannot_be_added(idle):
    assert not idle.remove("music", "a.mp3")
    assert idle.add("virus.exe", io.BytesIO(b"x")) is None
    assert idle.add(".mp3", io.BytesIO(b"x")) is None
