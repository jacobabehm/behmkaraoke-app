"""Everything that makes this BehmKaraoke yours, in one file for another computer.

Songs from YouTube are only listed, since they can be downloaded again. Songs that
exist nowhere else, such as homemade ones, go in whole. Passwords, the host PIN and
what belongs to this one computer (displays, sound, Wi-Fi) stay out.
"""

import json
import os
import shutil
import zipfile
from datetime import datetime, timezone
from typing import Any, BinaryIO

from pikaraoke.lib.download_manager import DownloadManager
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.metadata_parser import sanitize_filename
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.lib.youtube_dl import YOUTUBE_ID_PATTERN

FORMAT = "behmkaraoke-backup"
VERSION = 1
_LIST = "backup.json"
_SONGS = "songs/"
_WAITING = "restore_waiting"
_SONG_FILES = (".mp4", ".mp3", ".zip", ".mkv", ".avi", ".webm", ".mov", ".cdg", ".ass")
_SETTINGS = {
    "USERPREFERENCES": tuple(PreferenceManager.DEFAULTS),
    "IDLE_SCREEN": ("background", "music"),
    "YOUTUBE": ("playlist",),
}


class BackupError(Exception):
    """A file that cannot be restored, in words for the host."""


def _name(path: str) -> str:
    return path.replace("\\", "/").rsplit("/", 1)[-1]


class Backup:
    """Writes the library's lists and settings to a file, and adds them back from one."""

    def __init__(
        self,
        db: KaraokeDatabase,
        preferences: PreferenceManager,
        song_manager: SongManager,
        download_manager: DownloadManager,
        songs_dir: str,
    ) -> None:
        self._db = db
        self._preferences = preferences
        self._songs = song_manager
        self._downloads = download_manager
        self._songs_dir = songs_dir

    # -- Making one --

    def contents(self) -> dict[str, Any]:
        """The lists and settings, without any song files."""

        def rows(sql: str) -> list[dict]:
            return [dict(row) for row in self._db.query(sql)]

        songs = [
            {**row, "file": _name(row["file"])}
            for row in rows(
                "SELECT file_path AS file, youtube_id, title, artist, metadata_status AS named"
                " FROM songs ORDER BY id"
            )
        ]
        favorites = rows(
            "SELECT f.singer, s.file_path AS file, s.youtube_id, f.semitones"
            " FROM favorites f JOIN songs s ON s.id = f.song_id"
        )
        guides = rows(
            "SELECT s.file_path AS file, s.youtube_id, g.level"
            " FROM guide_vocals g JOIN songs s ON s.id = g.song_id"
        )
        visuals = rows(
            "SELECT s.file_path AS file, s.youtube_id, v.choice"
            " FROM visuals v JOIN songs s ON s.id = v.song_id"
        )
        for entry in favorites + guides + visuals:
            entry["file"] = _name(entry["file"])
        settings = {
            section: {
                key: value
                for key in keys
                if (value := self._preferences.get(key, "", section=section)) != ""
            }
            for section, keys in _SETTINGS.items()
        }
        return {
            "format": FORMAT,
            "version": VERSION,
            "made_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "settings": settings,
            "songs": songs,
            "favorites": favorites,
            "guide_vocals": guides,
            "visuals": visuals,
            "sessions": rows("SELECT uuid, name, started_at, ended_at FROM sessions ORDER BY id"),
            "plays": rows(
                "SELECT s.uuid AS session, p.youtube_id, p.song_title, p.performer, p.played_at,"
                " p.ended_at, p.completed FROM plays p JOIN sessions s ON s.id = p.session_id"
                " ORDER BY p.id"
            ),
        }

    def own_files(self) -> list[str]:
        """The files of songs that cannot be downloaded again."""
        paths = [
            row["file_path"]
            for row in self._db.query("SELECT file_path FROM songs WHERE youtube_id IS NULL")
        ]
        paths += [extra for path in paths for extra in self._songs.companion_files(path)]
        return [path for path in dict.fromkeys(paths) if os.path.isfile(path)]

    @staticmethod
    def write(target: str | BinaryIO, contents: dict[str, Any], files: list[str]) -> None:
        """Pack a backup. Touches nothing but its arguments, so any thread can run it."""
        with zipfile.ZipFile(target, "w") as archive:  # videos do not get smaller
            text = json.dumps(contents, ensure_ascii=False, indent=1)
            archive.writestr(_LIST, text, zipfile.ZIP_DEFLATED)
            for path in files:
                archive.write(path, _SONGS + _name(path))

    # -- Bringing one back --

    @staticmethod
    def read(source: str | BinaryIO) -> dict[str, Any]:
        """The lists in a backup file."""
        try:
            with zipfile.ZipFile(source) as archive:
                contents = json.loads(archive.read(_LIST))
        except (zipfile.BadZipFile, KeyError, ValueError, OSError) as e:
            raise BackupError("That isn't a BehmKaraoke backup.") from e
        if not isinstance(contents, dict) or contents.get("format") != FORMAT:
            raise BackupError("That isn't a BehmKaraoke backup.")
        if contents.get("version") != VERSION:
            raise BackupError("That backup is from a newer BehmKaraoke. Update this one first.")
        return contents

    def unpack_songs(self, source: str | BinaryIO) -> list[str]:
        """Put a backup's own songs in the library folder. What is there already stays."""
        added = []
        with zipfile.ZipFile(source) as archive:
            for entry in archive.infolist():
                if entry.is_dir() or not entry.filename.startswith(_SONGS):
                    continue
                stem, extension = os.path.splitext(_name(entry.filename))
                stem = sanitize_filename(stem)
                if not stem or extension.lower() not in _SONG_FILES:
                    continue
                target = os.path.join(self._songs_dir, stem + extension)
                if os.path.exists(target):
                    continue
                with archive.open(entry) as packed, open(target + ".part", "wb") as file:
                    shutil.copyfileobj(packed, file, 1024 * 1024)
                os.replace(target + ".part", target)
                added.append(target)
        return added

    def restore(self, contents: dict[str, Any]) -> dict[str, int]:
        """Add a backup's lists to what is here. Nothing here is replaced or removed."""
        try:
            self._restore_settings(contents["settings"])
            self._restore_history(contents["sessions"], contents["plays"])
            waiting = self._waiting()
            waiting["favorites"] += [
                {
                    "singer": str(entry["singer"]),
                    "file": str(entry["file"]),
                    "youtube_id": entry["youtube_id"],
                    "semitones": int(entry["semitones"]),
                }
                for entry in contents["favorites"]
            ]
            waiting["guide_vocals"] += [
                {
                    "file": str(entry["file"]),
                    "youtube_id": entry["youtube_id"],
                    "level": int(entry["level"]),
                }
                for entry in contents["guide_vocals"]
            ]
            # Backups from before there were any lack these.
            waiting["visuals"] = waiting.get("visuals", []) + [
                {
                    "file": str(entry["file"]),
                    "youtube_id": entry["youtube_id"],
                    "choice": str(entry["choice"]),
                }
                for entry in contents.get("visuals", [])
            ]
            waiting["names"] = waiting.get("names", []) + [
                {key: str(entry[key] or "") for key in ("file", "youtube_id", "title", "artist")}
                | {"named": entry["named"]}
                for entry in contents["songs"]
                if entry.get("title") and entry.get("named") in ("checked", "guessed", "edited")
            ]
            missing = self._missing(contents["songs"])
        except (KeyError, TypeError, ValueError, AttributeError) as e:
            raise BackupError("That backup is damaged, so not all of it could be read.") from e
        self._db.set_metadata(_WAITING, json.dumps(waiting))
        self.attach_waiting()
        for video_id, title in missing.items():
            self._downloads.queue_download(
                f"https://www.youtube.com/watch?v={video_id}", title=title, quiet=True
            )
        return {
            "singers": len({entry["singer"].lower() for entry in contents["favorites"]}),
            "favorites": len(contents["favorites"]),
            "downloads": len(missing),
        }

    def attach_waiting(self) -> None:
        """Give restored favorites to the songs that have arrived since."""
        waiting = self._waiting()
        if not any(waiting.values()):
            return
        by_video, by_name = {}, {}
        for row in self._db.query("SELECT id, file_path, youtube_id FROM songs"):
            by_video[row["youtube_id"]] = by_name[_name(row["file_path"]).lower()] = row["id"]

        def song_id(entry: dict) -> int | None:
            if entry["youtube_id"]:
                return by_video.get(entry["youtube_id"])
            return by_name.get(entry["file"].lower())

        left: dict[str, list] = {
            "favorites": [],
            "guide_vocals": [],
            "visuals": [],
            "names": [],
        }
        for entry in waiting["favorites"]:
            if (song := song_id(entry)) is None:
                left["favorites"].append(entry)
                continue
            self._db.execute(
                "INSERT OR IGNORE INTO favorites (singer, song_id, semitones) VALUES (?, ?, ?)",
                (entry["singer"], song, entry["semitones"]),
            )
        for entry in waiting["guide_vocals"]:
            if (song := song_id(entry)) is None:
                left["guide_vocals"].append(entry)
                continue
            self._db.execute(
                "INSERT OR IGNORE INTO guide_vocals (song_id, level) VALUES (?, ?)",
                (song, entry["level"]),
            )
        for entry in waiting.get("visuals", []):
            if (song := song_id(entry)) is None:
                left["visuals"].append(entry)
                continue
            self._db.execute(
                "INSERT OR IGNORE INTO visuals (song_id, choice) VALUES (?, ?)",
                (song, entry["choice"]),
            )
        for entry in waiting.get("names", []):
            if (song := song_id(entry)) is None:
                left["names"].append(entry)
                continue
            # The host's own names on either computer win over what iTunes said.
            self._db.execute(
                "UPDATE songs SET title = ?, artist = ?, metadata_status = ? WHERE id = ?"
                " AND (metadata_status = 'pending'"
                " OR (? = 'edited' AND metadata_status != 'edited'))",
                (entry["title"], entry["artist"], entry["named"], song, entry["named"]),
            )
        if left != waiting:
            self._db.set_metadata(_WAITING, json.dumps(left))

    def _waiting(self) -> dict[str, list]:
        return json.loads(
            self._db.get_metadata(_WAITING) or '{"favorites": [], "guide_vocals": []}'
        )

    def _missing(self, songs: list[dict]) -> dict[str, str]:
        """Video ID and title of each listed song that is neither here nor on its way."""
        wanted = {
            song["youtube_id"]: os.path.splitext(song["file"])[0].removesuffix(
                f"---{song['youtube_id']}"
            )
            for song in songs
            if song["youtube_id"] and YOUTUBE_ID_PATTERN.fullmatch(song["youtube_id"])
        }
        held = {row["youtube_id"] for row in self._db.query("SELECT youtube_id FROM songs")}
        held |= self._downloads.waiting_ids()
        return {video_id: title for video_id, title in wanted.items() if video_id not in held}

    def _restore_settings(self, settings: dict[str, dict]) -> None:
        for section, keys in _SETTINGS.items():
            for key, value in settings.get(section, {}).items():
                here = self._preferences.get(key, "", section=section)
                if key in keys and here == "" and isinstance(value, (str, int, float)):
                    self._preferences.set(key, value, section=section)

    def _restore_history(self, sessions: list[dict], plays: list[dict]) -> None:
        for session in sessions:
            self._db.execute(
                "INSERT OR IGNORE INTO sessions (uuid, name, started_at, ended_at)"
                " VALUES (:uuid, :name, :started_at, COALESCE(:ended_at, :started_at))",
                {key: session[key] for key in ("uuid", "name", "started_at", "ended_at")},
            )
        for play in plays:
            self._db.execute(
                "INSERT INTO plays (session_id, song_id, youtube_id, song_title, performer,"
                " played_at, ended_at, completed)"
                " SELECT s.id, (SELECT id FROM songs WHERE youtube_id = :youtube_id), :youtube_id,"
                " :song_title, :performer, :played_at, COALESCE(:ended_at, :played_at), :completed"
                " FROM sessions s WHERE s.uuid = :session AND NOT EXISTS (SELECT 1 FROM plays p"
                " WHERE p.session_id = s.id AND p.played_at = :played_at"
                " AND p.performer = :performer AND p.song_title = :song_title)",
                {
                    key: play[key]
                    for key in (
                        "session",
                        "youtube_id",
                        "song_title",
                        "performer",
                        "played_at",
                        "ended_at",
                        "completed",
                    )
                },
            )
