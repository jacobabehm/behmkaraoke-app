"""The original singer, kept quietly under a song that the karaoke maker made.

The voice is a second sound track in the song's own file, so it moves and disappears
with the song, and players that only know one track play the backing alone.
"""

import logging

import ffmpeg

from pikaraoke.lib.karaoke_database import KaraokeDatabase

TRACK_NAME = "Guide vocal"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS guide_vocals (
    song_id INTEGER PRIMARY KEY REFERENCES songs(id) ON DELETE CASCADE,
    level INTEGER NOT NULL
)
"""


def has_guide_vocal(path: str) -> bool:
    """Whether a file's second sound track is a guide vocal."""
    if not path.endswith(".mp4"):
        return False
    try:
        tracks = ffmpeg.probe(path, select_streams="a")["streams"]
    except ffmpeg.Error:
        logging.warning(f"Could not read the sound tracks of {path}")
        return False
    return len(tracks) == 2 and tracks[1].get("tags", {}).get("handler_name") == TRACK_NAME


class GuideVocals:
    """How loud each song's guide vocal starts, from 0 (off) to 100 (as recorded)."""

    def __init__(self, db: KaraokeDatabase) -> None:
        self._db = db
        self._db.execute(_SCHEMA)

    def level(self, song_path: str) -> int:
        """The level the host last left this song at, or 0."""
        song_id, _ = self._db.get_song_identity(song_path)
        rows = self._db.query("SELECT level FROM guide_vocals WHERE song_id = ?", (song_id,))
        return rows[0]["level"] if rows else 0

    def save(self, song_path: str, level: int) -> None:
        """Start this song at a level from now on."""
        song_id, _ = self._db.get_song_identity(song_path)
        if song_id is not None:
            self._db.execute(
                "INSERT OR REPLACE INTO guide_vocals (song_id, level) VALUES (?, ?)",
                (song_id, level),
            )
