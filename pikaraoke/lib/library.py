"""What the host's Library page needs: facts about every song, copies, and replacing."""

import contextlib
import logging
import os
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from datetime import datetime, timezone
from itertools import combinations

from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.karaoke_maker import is_homemade
from pikaraoke.lib.song_display import title_key, same_act
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.lib.song_names import SongNames

_SCHEMA = (
    # Songs that look alike but that the host wants both of, the lower id first.
    """
    CREATE TABLE IF NOT EXISTS kept_both (
        song_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
        other_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
        PRIMARY KEY (song_id, other_id)
    ) WITHOUT ROWID
    """,
    # Songs that make way for another as soon as it is here and nobody is using them.
    # The other one is a YouTube id, or the path of a homemade song.
    """
    CREATE TABLE IF NOT EXISTS replacements (
        song_id INTEGER PRIMARY KEY REFERENCES songs(id) ON DELETE CASCADE,
        replacement TEXT NOT NULL
    )
    """,
)


class Library:
    """Looks after the library as a whole, where the song list looks after one song."""

    def __init__(
        self,
        db: KaraokeDatabase,
        song_manager: SongManager,
        song_names: SongNames,
        is_in_use: Callable[[str], bool],
        playback_lock: contextlib.AbstractContextManager,
    ) -> None:
        """`playback_lock` is held while a song goes from the queue to the stage."""
        self._db = db
        self._songs = song_manager
        self._names = song_names
        self._is_in_use = is_in_use
        self._playback_lock = playback_lock
        for table in _SCHEMA:
            db.execute(table)

    # -- Looking --

    def songs(self) -> list[dict]:
        """Every song with what the host may want to sort or filter by."""
        times_sung, last_sung = self._sung()
        favorites = defaultdict(list)
        for row in self._db.query("SELECT singer, song_id FROM favorites ORDER BY singer"):
            favorites[row["song_id"]].append(row["singer"])
        coming = {row["song_id"] for row in self._db.query("SELECT song_id FROM replacements")}
        songs = []
        for row in self._db.query("SELECT id, file_path, youtube_id, metadata_status FROM songs"):
            path = row["file_path"]
            try:
                file = os.stat(path)
            except OSError:
                continue  # deleted behind our back, which the next scan will notice
            name = self._names.of(path)
            identities = {("id", row["id"]), ("video", row["youtube_id"])}
            songs.append(
                {
                    "path": path,
                    "title": name.title,
                    "artist": name.artist,
                    "recognized": row["metadata_status"] != "guessed",
                    "size": file.st_size,
                    "added": int(file.st_mtime),
                    "sung": sum(times_sung[identity] for identity in identities),
                    "last_sung": max((last_sung.get(i, "") for i in identities), default=""),
                    "favorites": len(favorites[row["id"]]),
                    "favorite_of": favorites[row["id"]],
                    "homemade": is_homemade(path),
                    "being_replaced": row["id"] in coming,
                }
            )
        order = {
            p: n for n, p in enumerate(self._names.ordered([s["path"] for s in songs], "title"))
        }
        return sorted(songs, key=lambda song: order[song["path"]])

    def size(self) -> int:
        """The bytes all songs take up."""
        total = 0
        for path in self._songs.songs:
            with contextlib.suppress(OSError):
                total += os.path.getsize(path)
        return total

    def is_over(self, limit_gb: float) -> bool:
        """Whether the songs take more space than this. 0 is no limit."""
        return bool(limit_gb) and self.size() > limit_gb * 1e9

    def expendable(self, songs: Iterable[dict]) -> list[str]:
        """Which of songs() may go to save space, the one nobody touched for longest first.

        Favorites and homemade songs never do. A song nobody sang yet counts from the day it
        was added, or the newest downloads would be the first to go.
        """

        def last_used(song: dict) -> str:
            added = datetime.fromtimestamp(song["added"], timezone.utc)
            return max(song["last_sung"], added.strftime("%Y-%m-%d %H:%M:%S"))

        return [
            song["path"]
            for song in sorted(songs, key=last_used)
            if not (song["favorites"] or song["homemade"] or song["being_replaced"])
            and not self._is_in_use(song["path"])
        ]

    def _sung(self) -> tuple[Counter, dict]:
        """How often and when last, under a song's id or, once that is gone, its video's."""
        times: Counter = Counter()
        last: dict = {}
        for row in self._db.query(
            "SELECT song_id, youtube_id, COUNT(*) AS times, MAX(played_at) AS last FROM plays"
            " WHERE completed = 1 GROUP BY song_id, youtube_id"
        ):
            # A deleted song's plays have only the video left to tell what was sung.
            who = ("id", row["song_id"]) if row["song_id"] else ("video", row["youtube_id"])
            if who[1] is not None:
                times[who] += row["times"]
                last[who] = max(last.get(who, ""), row["last"])
        return times, last

    def copies(self) -> list[list[str]]:
        """Groups of songs that look like one song, without those the host keeps both of."""
        ids = self._ids()
        kept = {
            (row["song_id"], row["other_id"])
            for row in self._db.query("SELECT song_id, other_id FROM kept_both")
        }
        by_title = defaultdict(list)
        for path in self._names.ordered(ids, "title"):
            if key := title_key(self._names.of(path).title):
                by_title[key].append(path)
        groups = []
        for paths in by_title.values():
            group_of = {path: [path] for path in paths}
            for one, other in combinations(paths, 2):
                if tuple(sorted((ids[one], ids[other]))) in kept or not self._alike(one, other):
                    continue
                if group_of[one] is not group_of[other]:
                    group_of[one] += group_of[other]
                    for path in group_of[other]:
                        group_of[path] = group_of[one]
            groups += [g for path, g in group_of.items() if g[0] == path and len(g) > 1]
        return groups

    def _alike(self, one: str, other: str) -> bool:
        a, b = self._names.of(one).artist, self._names.of(other).artist
        # Without an artist, the same title is all there is to go by.
        return not a or not b or same_act(a, b)

    def _ids(self) -> dict[str, int]:
        return {
            row["file_path"]: row["id"] for row in self._db.query("SELECT id, file_path FROM songs")
        }

    # -- Changing --

    def keep_all(self, paths: Iterable[str]) -> None:
        """Stop calling these songs copies of each other."""
        ids = self._ids()
        for pair in combinations(sorted(ids[path] for path in paths if path in ids), 2):
            self._db.execute("INSERT OR IGNORE INTO kept_both VALUES (?, ?)", pair)

    def delete(self, paths: Iterable[str]) -> tuple[list[str], list[str]]:
        """Delete songs. Returns those that went and those that are playing or queued."""
        gone, in_use = [], []
        for path in paths:
            if path not in self._songs.songs:
                continue
            with self._playback_lock:
                if self._is_in_use(path):
                    in_use.append(path)
                    continue
                self._songs.delete(path)
            gone.append(path)
        return gone, in_use

    def replace(self, old: str, new: str) -> bool:
        """Put one song of the library in the place of another, which is deleted.

        Favorites, saved keys and the history move over, and so does a better name.
        False when the old one is playing or queued.
        """
        ids = self._ids()
        if old == new or old not in ids or new not in ids:
            raise ValueError("Both songs have to be in the library")
        with self._playback_lock:
            if self._is_in_use(old):
                return False
            self._hand_over(old, new, ids)
            logging.info(f"Replacing {old} with {new}")
            self._songs.delete(old)
        return True

    def _hand_over(self, old: str, new: str, ids: dict[str, int]) -> None:
        _, video = self._db.get_song_identity(new)
        # Somebody who saved both keeps the key of the one that stays.
        self._db.execute(
            "INSERT OR IGNORE INTO favorites (singer, song_id, semitones)"
            " SELECT singer, ?, semitones FROM favorites WHERE song_id = ?",
            (ids[new], ids[old]),
        )
        self._db.execute(
            "UPDATE plays SET song_id = ?, youtube_id = ? WHERE song_id = ?",
            (ids[new], video, ids[old]),
        )
        self._names.carry_over(old, new)

    def replace_with(self, old: str, replacement: str) -> bool:
        """Replace a song once a video, by its YouTube id, or a homemade song, by its path, is in
        the library. True when that is already done.
        """
        song_id = self._ids().get(old)
        if song_id is None:
            return False  # deleted while its replacement was being made
        self._db.execute(
            "INSERT OR REPLACE INTO replacements (song_id, replacement) VALUES (?, ?)",
            (song_id, replacement),
        )
        self.finish_replacing()
        return old not in self._songs.songs

    def keep_after_all(self, old: str) -> None:
        """Call off a replacement that is still waiting for its video."""
        song_id, _ = self._db.get_song_identity(old)
        self._db.execute("DELETE FROM replacements WHERE song_id = ?", (song_id,))

    def finish_replacing(self) -> bool:
        """Replace the songs whose replacement is here and that nobody uses. True if any were."""
        waiting = self._db.query(
            "SELECT old.file_path AS old, new.file_path AS new FROM replacements r"
            " JOIN songs old ON old.id = r.song_id"
            " JOIN songs new ON r.replacement IN (new.youtube_id, new.file_path)"
            " WHERE new.id != old.id"
        )
        done = False
        for row in waiting:
            # Two threads can get here at once, and then the first one has done it.
            with contextlib.suppress(ValueError):
                done = self.replace(row["old"], row["new"]) or done
        return done
