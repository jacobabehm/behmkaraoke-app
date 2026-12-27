"""Tests for restarting the app without losing the queue."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from pikaraoke.karaoke import Karaoke
from pikaraoke.lib import restart


@pytest.fixture(autouse=True)
def data(tmp_path):
    with patch.object(restart, "get_data_directory", return_value=str(tmp_path)):
        yield tmp_path


def _song(path, user="Sam", semitones=0):
    path.touch()
    return {"user": user, "file": str(path), "title": path.stem, "semitones": semitones}


def test_the_queue_comes_back_once_without_songs_that_are_gone(data):
    here, gone = _song(data / "a.mp4", semitones=-2), _song(data / "b.mp4")
    restart.save_queue([here, gone])
    (data / "b.mp4").unlink()
    assert restart.take_queue() == [here]
    assert restart.take_queue() == []


def test_a_broken_file_does_not_stop_the_app_from_starting(data):
    (data / "queue-at-restart.json").write_text("[{")
    assert restart.take_queue() == []
    assert restart.take_queue() == []


def test_the_song_on_stage_goes_first_in_its_key(data):
    now, waiting = _song(data / "now.mp4", "Lee", 3), _song(data / "next.mp4")
    k = SimpleNamespace(
        queue_manager=SimpleNamespace(queue=[waiting]),
        playback_controller=SimpleNamespace(
            now_playing="now",
            now_playing_filename=now["file"],
            now_playing_user="Lee",
            now_playing_transpose=3,
        ),
        song_manager=SimpleNamespace(display_name_from_path=lambda _: "now"),
        _leave=lambda: None,
    )
    Karaoke.request_restart(k)
    assert k.restarting
    assert restart.take_queue() == [now, waiting]


def test_a_song_still_loading_keeps_its_singer_and_key(data):
    song = _song(data / "now.mp4", "Lee", -2)
    k = SimpleNamespace(
        queue_manager=SimpleNamespace(queue=[]),
        playback_controller=SimpleNamespace(
            now_playing=None,
            now_playing_filename=song["file"],
            now_playing_user=None,
            now_playing_transpose=0,
        ),
        loading_song=song,
        song_manager=SimpleNamespace(display_name_from_path=lambda _: "now"),
        _leave=lambda: None,
    )
    Karaoke.request_restart(k)
    assert restart.take_queue() == [song]
