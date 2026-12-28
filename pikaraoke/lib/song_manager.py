"""Song library management: scan, delete and display name operations."""

import contextlib
import logging
import os
from collections.abc import Callable

from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.library_scanner import build_song_record
from pikaraoke.lib.metadata_parser import (
    regex_tidy,
    youtube_id_suffix,
)
from pikaraoke.lib.song_list import SongList


class SongManager:
    """Manages the song library and file operations.

    Owns the SongList instance and provides all song discovery,
    delete and display name operations.
    """

    def __init__(
        self,
        download_path: str,
        db: KaraokeDatabase,
        events: EventSystem,
    ) -> None:
        self.download_path = download_path
        self.songs = SongList()
        self._db = db
        self._events = events
        # Set once the names exist, since they are made from this library.
        self.get_name: Callable[[str], str] | None = None
        self._folders: dict[str, list[str]] = {}  # folder key -> immediate subfolder names
        self._folders_version: int | None = None

    @staticmethod
    def filename_from_path(
        file_path: str, remove_youtube_id: bool = True, tidy: bool = True
    ) -> str:
        """Extract a display name from a file path.

        Args:
            file_path: Full path to the file.
            remove_youtube_id: Strip YouTube ID suffix if present.
            tidy: Apply regex_tidy() to strip noise words and normalize.

        Returns:
            Filename without extension, optionally cleaned.
        """
        name = os.path.splitext(os.path.basename(file_path))[0]
        suffix = youtube_id_suffix(file_path)
        if remove_youtube_id and suffix:
            name = name[: -len(suffix)]
        if tidy and suffix and remove_youtube_id:
            tidied = regex_tidy(name)
            if tidied:
                name = tidied
        return name

    def display_name_from_path(self, file_path: str) -> str:
        """The name to show for a song: its stored one once the library has names."""
        return self.get_name(file_path) if self.get_name else self.filename_from_path(file_path)

    # ------------------------------------------------------------------
    # Folders
    #
    # Folder keys are relative to download_path and always "/"-separated, because
    # they travel as a URL parameter and must not change shape between platforms.
    # The empty string is the root.
    # ------------------------------------------------------------------

    def folder_path(self, folder: str) -> str:
        """Absolute directory for a folder key."""
        base = os.path.normpath(self.download_path)
        return os.path.join(base, *folder.split("/")) if folder else base

    def folder_tree(self) -> dict[str, list[str]]:
        """Every folder holding songs, mapped to its immediate subfolder names.

        Memoized against the song list: the browse page needs
        the root entry on every request to decide whether to offer the folder view
        at all, and rebuilding that per request is an O(songs) pass on a Pi.

        Because keys are derived from real song paths, membership doubles as the
        path-traversal guard -- "../../etc" is simply not a key.
        """
        version = self.songs.version
        if self._folders_version != version:
            children: dict[str, set[str]] = {"": set()}
            prefix = os.path.normpath(self.download_path) + os.sep
            for path in self.songs:
                directory = os.path.dirname(os.path.normpath(path))
                if not directory.startswith(prefix):
                    continue  # sits directly in the download path
                parent = ""
                for name in directory[len(prefix) :].split(os.sep):
                    children.setdefault(parent, set()).add(name)
                    parent = f"{parent}/{name}" if parent else name
                children.setdefault(parent, set())
            self._folders = {
                folder: sorted(names, key=str.lower) for folder, names in children.items()
            }
            self._folders_version = version
        return self._folders

    def songs_in_folder(self, folder: str) -> list[str]:
        """Songs sitting directly in `folder`, excluding its subfolders, in list order."""
        target = self.folder_path(folder)
        return [p for p in self.songs if os.path.dirname(os.path.normpath(p)) == target]

    def companion_files(self, song_path: str) -> list[str]:
        """Return paths to companion files (.cdg, .ass) that exist alongside a song."""
        dirpath = os.path.dirname(song_path)
        base = os.path.splitext(os.path.basename(song_path))[0]
        try:
            files = os.listdir(dirpath)
        except OSError:
            return []
        base_lower = base.lower()
        companions = []
        for f in files:
            f_base, f_ext = os.path.splitext(f)
            if f_base.lower() == base_lower and f_ext.lower() in (".cdg", ".ass"):
                companions.append(os.path.join(dirpath, f))
        return companions

    def delete(self, song_path: str) -> None:
        """Delete a song from disk, SongList, and DB."""
        logging.info(f"Deleting song: {song_path}")
        companions = self.companion_files(song_path)
        with contextlib.suppress(FileNotFoundError):
            os.remove(song_path)
        for companion in companions:
            with contextlib.suppress(FileNotFoundError):
                os.remove(companion)
        self.songs.remove(song_path)
        self._db.delete_by_path(song_path)

    def register_download(self, song_path: str) -> None:
        """Register a newly downloaded song in SongList and DB."""
        self.songs.add_if_valid(song_path)
        self._db.insert_songs([build_song_record(song_path)])
