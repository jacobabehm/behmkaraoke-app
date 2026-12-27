"""Keeps the library stocked from the host's own YouTube playlist.

The playlist is read by its link, so no Google sign-in is needed: anything set to
Unlisted or Public works, on every computer that has the link.
"""

import json
import logging
import subprocess
import threading
from urllib.parse import parse_qs, urlparse

from pikaraoke.lib.download_manager import DownloadManager
from pikaraoke.lib.duplicates import core_words
from pikaraoke.lib.metadata_parser import youtube_id_suffix
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.lib.youtube_dl import YOUTUBE_ID_PATTERN, yt_dlp_cmd

_SECTION = "YOUTUBE"
_TIMEOUT_SECONDS = 90
# Lists that belong to one signed-in person, or that YouTube makes up on the spot.
_NOT_SHAREABLE = ("RD", "LL", "WL")
_GONE = ("[Private video]", "[Deleted video]")


class PlaylistError(Exception):
    """A playlist that could not be read, in words for the host."""


def parse_playlist_link(link: str) -> str | None:
    """The playlist's ID, or None if this is not a link to one that can be shared."""
    parsed = urlparse(link.strip())
    host = parsed.hostname or ""
    if host != "youtu.be" and host != "youtube.com" and not host.endswith(".youtube.com"):
        return None
    playlist = parse_qs(parsed.query).get("list", [""])[0]
    if not playlist.replace("-", "").replace("_", "").isalnum() or not playlist.isascii():
        return None
    return None if playlist.startswith(_NOT_SHAREABLE) else playlist


def read_playlist(playlist: str) -> list[tuple[str, str]]:
    """The (video ID, title) of every video that can be downloaded."""
    url = f"https://www.youtube.com/playlist?list={playlist}"
    try:
        result = subprocess.run(
            [*yt_dlp_cmd, "-J", "--flat-playlist", url],
            capture_output=True,
            timeout=_TIMEOUT_SECONDS,
        )
        entries = (json.loads(result.stdout or b"null") or {}).get("entries")
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as e:
        logging.error(f"Could not read the YouTube playlist: {e}")
        raise PlaylistError("YouTube did not answer. Check the internet connection.") from e
    if entries is None:
        reason = result.stderr.decode("utf-8", "ignore").strip()
        logging.error(f"Could not read the YouTube playlist: {reason}")
        if "does not exist" in reason or "private" in reason.lower():
            raise PlaylistError(
                "YouTube can't show that playlist. Set it to Unlisted, not Private."
            )
        raise PlaylistError("YouTube did not answer. Check the internet connection.")
    return [
        (entry["id"], entry["title"])
        for entry in entries
        if entry
        and YOUTUBE_ID_PATTERN.fullmatch(entry.get("id") or "")
        and entry.get("title")
        and entry["title"] not in _GONE
    ]


class YouTubePlaylist:
    """Remembers the playlist and downloads the songs that this computer lacks."""

    def __init__(
        self,
        preferences: PreferenceManager,
        song_manager: SongManager,
        download_manager: DownloadManager,
    ) -> None:
        self._preferences = preferences
        self._song_manager = song_manager
        self._downloads = download_manager
        self._checking = threading.Lock()
        self._note = ""
        self._failed = False

    @property
    def playlist(self) -> str:
        return self._preferences.get("playlist", "", section=_SECTION)

    def status(self) -> dict:
        playlist = self.playlist
        return {
            "link": f"https://www.youtube.com/playlist?list={playlist}" if playlist else "",
            "checking": self._checking.locked(),
            "note": self._note,
            "failed": self._failed,
        }

    def configure(self, playlist: str) -> None:
        """Use this playlist from now on; an empty string stops using one."""
        self._preferences.set("playlist", playlist, section=_SECTION)
        self._note, self._failed = "", False
        self.check()

    def check(self) -> bool:
        """Look for new songs in the background. False if there is nothing to start."""
        if not self.playlist or not self._checking.acquire(blocking=False):
            return False
        threading.Thread(target=self._check, daemon=True).start()
        return True

    def _check(self) -> None:
        playlist = self.playlist
        try:
            videos = read_playlist(playlist)
            # The host may have changed it while YouTube was answering.
            if playlist == self.playlist:
                self._note = self._summary(len(videos), self._download_missing(videos))
                self._failed = False
        except PlaylistError as e:
            self._note, self._failed = str(e), True
        finally:
            self._checking.release()

    @staticmethod
    def _summary(total: int, new: int) -> str:
        if not total:
            return "No songs in it yet. Videos set to Private don't count."
        count = "1 song" if total == 1 else f"{total} songs"
        return f"{count} in the playlist, " + (f"{new} new to download." if new else "all here.")

    def _download_missing(self, videos: list[tuple[str, str]]) -> int:
        held_ids, own_songs = set(), set()
        for path in list(self._song_manager.songs):
            if suffix := youtube_id_suffix(path):
                held_ids.add(suffix.strip().removeprefix("---").strip("[]"))
            else:
                # Made on this computer and uploaded from it: the same song, minus the ID.
                own_songs.add(core_words(self._song_manager.display_name_from_path(path)))
        held_ids |= self._downloads.waiting_ids()
        new = 0
        for video_id, title in dict(videos).items():
            words = core_words(title)
            if video_id in held_ids or (words and words in own_songs):
                continue
            self._downloads.queue_download(
                f"https://www.youtube.com/watch?v={video_id}", title=title, quiet=True
            )
            new += 1
        return new
