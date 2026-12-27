"""Tests for stocking the library from the host's YouTube playlist."""

import json
import subprocess
from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib.download_manager import DownloadManager
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.youtube_playlist import (
    PlaylistError,
    YouTubePlaylist,
    parse_playlist_link,
    read_playlist,
)


@pytest.mark.parametrize(
    "link, playlist",
    [
        ("https://www.youtube.com/playlist?list=PLabc-123_x&si=q", "PLabc-123_x"),
        (" https://youtube.com/watch?v=dQw4w9WgXcQ&list=PLabc ", "PLabc"),
        ("https://music.youtube.com/playlist?list=PLabc", "PLabc"),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", None),
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ&list=RDdQw4w9WgXcQ", None),
        ("https://www.youtube.com/playlist?list=WL", None),
        ("https://notyoutube.com/playlist?list=PLabc", None),
        ("https://www.youtube.com/playlist?list=--exec x", None),
        ("PLabc", None),
    ],
)
def test_links(link, playlist):
    assert parse_playlist_link(link) == playlist


def _answer(entries=None, stderr=b""):
    body = json.dumps({"entries": entries} if entries is not None else None).encode()
    return patch(
        "pikaraoke.lib.youtube_playlist.subprocess.run",
        return_value=subprocess.CompletedProcess([], 0, body, stderr),
    )


def test_videos_that_cannot_be_downloaded_are_left_out():
    entries = [
        {"id": "aaaaaaaaaaa", "title": "Behm - Pop Star"},
        {"id": "bbbbbbbbbbb", "title": "[Private video]"},
        {"id": "ccccccccccc", "title": None},
        None,
    ]
    with _answer(entries):
        assert read_playlist("PLabc") == [("aaaaaaaaaaa", "Behm - Pop Star")]


def test_a_hidden_playlist_is_explained():
    with _answer(stderr=b"ERROR: YouTube said: The playlist does not exist."):
        with pytest.raises(PlaylistError, match="Unlisted"):
            read_playlist("PLabc")


class TestDownloading:
    @pytest.fixture
    def setup(self, tmp_path):
        songs = MagicMock()
        songs.songs = [
            "/s/Queen - One---aaaaaaaaaaa.mp4",
            "/s/Queen - Two [-bbbbbbbbb-].mp4",
            "/s/Behm - Pop Star.mp4",
        ]
        songs.display_name_from_path = lambda path: "Behm - Pop Star"
        messages = []
        events = EventSystem()
        events.on("notification", lambda *args: messages.append(args))
        preferences = PreferenceManager(str(tmp_path / "config.ini"))
        downloads = DownloadManager(events, preferences, songs, MagicMock(), "/s")
        return YouTubePlaylist(preferences, songs, downloads), downloads, messages

    def _check(self, playlist, videos):
        with (
            patch("pikaraoke.lib.youtube_playlist.read_playlist", side_effect=videos),
            patch("pikaraoke.lib.youtube_playlist.threading.Thread") as thread,
        ):
            thread.side_effect = lambda target, daemon: MagicMock(start=target)
            playlist.configure("PLabc")

    def test_only_missing_songs_are_downloaded_and_nobody_is_told(self, setup):
        playlist, downloads, messages = setup
        videos = [
            ("aaaaaaaaaaa", "Queen - One"),
            ("-bbbbbbbbb-", "Queen - Two"),
            ("ccccccccccc", "Behm - Pop Star (Karaoke)"),
            ("ddddddddddd", "Behm - New One"),
        ]
        self._check(playlist, [videos])
        assert [d["title"] for d in downloads.pending_downloads] == ["Behm - New One"]
        assert playlist.status()["note"] == "4 songs in the playlist, 1 new to download."
        assert messages == []
        self._check(playlist, [videos])
        assert len(downloads.pending_downloads) == 1

    def test_a_failure_is_shown_and_the_next_check_still_runs(self, setup):
        playlist, _, _ = setup
        self._check(playlist, [PlaylistError("No answer")])
        assert playlist.status()["failed"] and playlist.status()["note"] == "No answer"
        self._check(playlist, [[]])
        assert not playlist.status()["failed"]
        assert "No songs" in playlist.status()["note"]

    def test_no_playlist_means_no_check(self, setup):
        assert setup[0].check() is False
