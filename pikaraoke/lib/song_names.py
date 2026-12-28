"""The title and artist of every song in the library, kept apart from its file name.

A new song shows what its file name says until iTunes and MusicBrainz have been asked,
once, in the background. What the host types always stays.
"""

import logging
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from typing import NamedTuple

from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.metadata_parser import remove_accents
from pikaraoke.lib.song_display import (
    Found,
    Guess,
    check,
    read_name,
    same_key,
    sort_key,
    turn_round,
)
from pikaraoke.lib.song_manager import SongManager

# What `metadata_status` says about a song's stored name.
_PENDING = "pending"  # nobody has been asked yet
_CHECKED = "checked"  # iTunes knows it
_GUESSED = "guessed"  # iTunes does not, so this is what the file name says
_EDITED = "edited"  # the host typed it

_PAUSE = 3.0  # iTunes allows about 20 questions a minute
_BUSY_PAUSE = 60.0

# (title, artist) pairs for a search, or None when there was no answer.
Lookup = Callable[[str], list[tuple[str, str]] | None]
# An artist spelled right, or None when there was no answer.
Spell = Callable[[str], str | None]


class SongName(NamedTuple):
    title: str
    artist: str

    def __str__(self) -> str:
        return f"{self.artist} - {self.title}" if self.artist else self.title


class SongNames:
    """Names songs, and sorts and searches the library by those names."""

    def __init__(
        self,
        db: KaraokeDatabase,
        song_manager: SongManager,
        lookup: Lookup,
        spell: Spell,
        on_change: Callable[[str], None],
    ) -> None:
        """`on_change` gets the path of a song whose name is no longer what it was."""
        self._db = db
        self._songs = song_manager
        self._lookup = lookup
        self._spell = spell
        self._spelled: dict[str, str] = {}
        # What iTunes said about songs whose artist is still to be looked up.
        self._half_done: dict[str, Found] = {}
        self._on_change = on_change
        self._names: dict[str, SongName] = {}
        self._pending: list[str] = []
        self._artists: Counter[str] = Counter()
        self._read_at: tuple[int, int] | None = None
        self._saves = 0
        self._wake = threading.Event()

    # -- Reading --

    def of(self, path: str) -> SongName:
        """The name of a song in the library."""
        self._read()
        if name := self._names.get(path):
            return name
        return self.parts(self._file_name(path))

    def parts(self, name: str) -> SongName:
        """The title and artist in a name that belongs to no song in the library."""
        self._read()
        guess = read_name(name)
        # Not counted among the library's own, which is what turn_round expects.
        counts = self._artists + Counter([same_key(guess.artist)])
        return SongName(*turn_round(guess, counts)[:2])

    def _file_name(self, path: str) -> str:
        return self._songs.filename_from_path(path, tidy=False)

    def _read(self) -> None:
        """Bring the names up to date when a song or a name has changed."""
        now = (self._songs.songs.version, self._saves)
        if now == self._read_at:
            return
        guesses: dict[str, Guess] = {}
        names: dict[str, SongName] = {}
        rows = self._db.query("SELECT file_path, title, artist, metadata_status FROM songs")
        for row in rows:
            path = row["file_path"]
            if row["metadata_status"] == _PENDING or not row["title"]:
                guesses[path] = read_name(self._file_name(path))
            else:
                names[path] = SongName(row["title"], row["artist"] or "")
        artists = Counter(same_key(name.artist) for name in names.values() if name.artist)
        artists.update(same_key(guess.artist) for guess in guesses.values() if guess.artist)
        for path, guess in guesses.items():
            half_done = self._half_done.get(path)
            names[path] = SongName(*(half_done or turn_round(guess, artists))[:2])
        self._names, self._artists, self._pending = names, artists, list(guesses)
        self._read_at = now

    # -- The song list --

    def ordered(self, paths: Iterable[str], by: str) -> list[str]:
        """Songs by "title" or by "artist". Songs without an artist come last."""

        def key(path: str) -> tuple:
            name = self.of(path)
            title, artist = sort_key(name.title), sort_key(name.artist)
            return (not artist, artist, title, path) if by == "artist" else (title, artist, path)

        return sorted(paths, key=key)

    def initial(self, path: str, by: str) -> str:
        """The letter a song is under, "numeric" for a digit, or "" for neither."""
        first = sort_key(getattr(self.of(path), by))[:1]
        return "numeric" if first.isnumeric() else first

    def matching(self, paths: Iterable[str], query: str) -> list[str]:
        """Songs with every word of a search in their name or their file name."""
        terms = remove_accents(query).lower().split()

        def text(path: str) -> str:
            name = self.of(path)
            return remove_accents(f"{name.artist} {name.title} {self._file_name(path)}").lower()

        return [path for path in paths if all(term in text(path) for term in terms)]

    def artists(self) -> list[str]:
        """Every artist in the library, for the host to pick from."""
        self._read()
        return sorted({name.artist for name in self._names.values() if name.artist}, key=sort_key)

    # -- Changing --

    def edit(self, path: str, title: str, artist: str) -> None:
        """Keep what the host typed."""
        self._save(path, SongName(title.strip(), artist.strip()), _EDITED)

    def carry_over(self, old: str, new: str) -> None:
        """Give a song the name of the one it replaces, unless its own is as good."""
        rows = self._db.query(
            "SELECT file_path, metadata_status FROM songs WHERE file_path IN (?, ?)", (old, new)
        )
        status = {row["file_path"]: row["metadata_status"] for row in rows}
        better = (_PENDING, _GUESSED, _CHECKED, _EDITED).index
        if better(status[old]) > better(status[new]):
            name = self.of(old)
            before = self.of(new)
            self._db.execute(
                "UPDATE songs SET title = ?, artist = ?, metadata_status = ? WHERE file_path = ?",
                (name.title, name.artist, status[old], new),
            )
            self._saves += 1
            if name != before:
                self._on_change(new)

    def _save(self, path: str, name: SongName, status: str) -> None:
        before = self.of(path)
        # The host may have typed a name while iTunes was being asked.
        only = "" if status == _EDITED else f" AND metadata_status = '{_PENDING}'"
        saved = self._db.execute(
            "UPDATE songs SET title = ?, artist = ?, metadata_status = ?,"
            f" updated_at = CURRENT_TIMESTAMP WHERE file_path = ?{only}",
            (name.title, name.artist, status, path),
        )
        self._saves += 1
        if saved.rowcount and name != before:
            self._on_change(path)

    def _library_spelling(self, artist: str) -> str:
        """An artist the way the library already spells them, the host's own spelling first."""
        rows = self._db.query(
            "SELECT artist, COUNT(*) AS songs, MAX(metadata_status = ?) AS typed FROM songs"
            " WHERE metadata_status IN (?, ?) AND artist != ''"
            " GROUP BY artist ORDER BY typed DESC, songs DESC",
            (_EDITED, _EDITED, _CHECKED),
        )
        key = same_key(artist)
        return next((row["artist"] for row in rows if same_key(row["artist"]) == key), artist)

    # -- Checking --

    def start(self) -> None:
        """Check new songs in the background, one at a time."""
        threading.Thread(target=self._check_all, daemon=True).start()

    def wake(self) -> None:
        """Say that there may be a new song to check."""
        self._wake.set()

    def _check_all(self) -> None:
        while True:
            self._wake.clear()
            self._read()
            pause = _PAUSE
            for path in list(self._pending):
                try:
                    if not self.check_one(path):
                        pause = _BUSY_PAUSE
                        if path not in self._half_done:
                            break  # iTunes cannot be reached, so it is no use going on
                except Exception:  # one odd name must not end the checking for good
                    logging.exception(f"Could not check the name of {path}")
                    self._save(path, self.of(path), _GUESSED)
                time.sleep(_PAUSE)
            self._read()
            # With nothing left, a new song ends the wait.
            self._wake.wait(pause if self._pending else None)

    def check_one(self, path: str) -> bool:
        """Look a song up and store the answer. False when it has to be tried again."""
        guess = read_name(self._file_name(path))
        guess = Guess(*self.of(path), guess.certain)
        found = self._half_done.get(path) or self._settle(guess)
        if found is None:
            return False
        artist = self._spelling(found.artist)
        if artist is None:
            self._show_half_done(path, found)
            return False
        if artist != found.artist and not found.sure:
            # Spelled right, iTunes may know it after all.
            found = self._settle(Guess(found.title, artist, guess.certain))
            if found is None:
                return False
            artist = found.artist if found.artist != artist and found.sure else artist
        name = SongName(found.title, self._library_spelling(artist))
        self._save(path, name, _CHECKED if found.sure else _GUESSED)
        self._half_done.pop(path, None)
        return True

    def _show_half_done(self, path: str, found: Found) -> None:
        """Use what iTunes said until the artist's spelling is known too."""
        before = self.of(path)
        self._half_done[path] = found
        self._saves += 1
        if self.of(path) != before:
            self._on_change(path)

    def _settle(self, guess: Guess) -> Found | None:
        results = self._lookup(f"{guess.title} {guess.artist}".strip())
        return None if results is None else check(guess, results)

    def _spelling(self, artist: str) -> str | None:
        if artist and artist not in self._spelled:
            spelled = self._spell(artist)
            if spelled is None:
                return None
            self._spelled[artist] = spelled
        return self._spelled.get(artist, artist)
