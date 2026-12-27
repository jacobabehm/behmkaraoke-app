"""Tests for the quiet original singer under songs the karaoke maker made."""

import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import ffmpeg
import pytest

from pikaraoke.karaoke import Karaoke
from pikaraoke.lib.ffmpeg import build_ffmpeg_cmd
from pikaraoke.lib.guide_vocal import TRACK_NAME, GuideVocals, has_guide_vocal
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.routes.controller import controller_bp
from tests.conftest import make_route_app


def _command(guide_vocal):
    fr = SimpleNamespace(
        file_path="/a.mp4",
        cdg_file_path=None,
        file_extension=".mp4",
        output_file="/o.m3u8",
        init_filename="i.mp4",
        segment_pattern="s_%d.m4s",
    )
    return build_ffmpeg_cmd(fr, normalize_audio=False, guide_vocal=guide_vocal).get_args()


def test_the_voice_travels_as_two_more_channels():
    command = _command(True)
    assert command[command.index("-ac") + 1] == "4"
    assert "[0:a:1]" in " ".join(command)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_the_real_stream_has_four_channels(tmp_path):
    source, playlist = str(tmp_path / "a.mp4"), str(tmp_path / "o.m3u8")
    tone = ["-f", "lavfi", "-i", "sine=d=1"]
    video = ["-f", "lavfi", "-i", "color=s=64x64:d=1"]
    tracks = ["-map", "0", "-map", "1", "-map", "0", "-ac", "2"]
    subprocess.run(["ffmpeg", "-v", "error", *tone, *video, *tracks, source], check=True)
    fr = SimpleNamespace(
        file_path=source,
        cdg_file_path=None,
        file_extension=".mp4",
        output_file=playlist,
        init_filename="i.mp4",
        segment_pattern=str(tmp_path / "s_%d.m4s"),
    )
    for changes in ({}, {"semitones": 2, "avsync": 0.5, "normalize_audio": True}):
        options = {"normalize_audio": False, "guide_vocal": True, **changes}
        build_ffmpeg_cmd(fr, **options).overwrite_output().run(quiet=True)
        streams = ffmpeg.probe(playlist, select_streams="a")["streams"]
        assert [stream["channels"] for stream in streams] == [4]


def test_a_screen_that_cannot_mix_gets_the_backing_only():
    command = _command(False)
    assert command[command.index("-ac") + 1] == "2"
    assert "0:a:0" in command and "a:1" not in " ".join(command)
    assert "0:a" in _command(None)  # any other song, as before


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_the_second_track_is_recognized_by_its_name(tmp_path):
    def make(name, *options):
        path = str(tmp_path / name)
        tone = ["-f", "lavfi", "-i", "sine=d=0.1"]
        tracks = ["-map", "0", "-map", "1", *options]
        subprocess.run(["ffmpeg", "-v", "error", *tone, *tone, *tracks, path], check=True)
        return path

    assert has_guide_vocal(make("a.mp4", "-metadata:s:a:1", f"handler_name={TRACK_NAME}"))
    assert not has_guide_vocal(make("two-languages.mp4"))
    assert not has_guide_vocal(str(tmp_path / "missing.mp4"))


@pytest.fixture
def guides(tmp_path):
    db = KaraokeDatabase(str(tmp_path / "songs.db"))
    db.insert_songs([{"file_path": "/a.mp4", "youtube_id": None, "format": "mp4"}])
    return GuideVocals(db)


def test_a_song_starts_where_the_host_left_it(guides):
    assert guides.level("/a.mp4") == 0
    guides.save("/a.mp4", 30)
    guides.save("/a.mp4", 45)
    guides.save("/gone.mp4", 80)
    assert (guides.level("/a.mp4"), guides.level("/gone.mp4")) == (45, 0)


def test_a_singer_changes_it_only_for_this_time(guides):
    k = MagicMock(guide_vocals=guides)
    k.playback_controller.guide_level = 0
    k.playback_controller.now_playing_filename = "/a.mp4"
    Karaoke.set_guide_level(k, 60, remember=False)
    assert (k.playback_controller.guide_level, guides.level("/a.mp4")) == (60, 0)
    k.socketio.emit.assert_called_once_with("guide_level", 60, namespace="/")
    Karaoke.set_guide_level(k, 20, remember=True)
    assert guides.level("/a.mp4") == 20


def test_songs_without_a_guide_vocal_ignore_the_slider(guides):
    k = MagicMock(guide_vocals=guides)
    k.playback_controller.guide_level = None
    Karaoke.set_guide_level(k, 60, remember=True)
    assert k.playback_controller.guide_level is None and guides.level("/a.mp4") == 0


def test_only_the_singer_and_the_host_move_it():
    client = make_route_app(controller_bp, []).test_client()
    k = MagicMock()
    k.playback_controller.now_playing_user = "Sam"
    with (
        patch("pikaraoke.routes.controller.get_karaoke_instance", return_value=k),
        patch("pikaraoke.routes.controller.is_admin", return_value=False),
    ):
        client.set_cookie("user", "Lee")
        assert client.post("/guide_vocal/30").status_code == 403
        client.set_cookie("user", "sam")
        assert client.post("/guide_vocal/300").status_code == 200
    k.set_guide_level.assert_called_once_with(100, remember=False)
