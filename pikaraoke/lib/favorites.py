"""Songs each singer has saved from the library, and the key they sing each in."""

from pikaraoke.lib.karaoke_database import KaraokeDatabase

_SCHEMA = """
CREATE TABLE IF NOT EXISTS favorites (
    singer TEXT NOT NULL COLLATE NOCASE,
    song_id INTEGER NOT NULL REFERENCES songs(id) ON DELETE CASCADE,
    semitones INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (singer, song_id)
) WITHOUT ROWID
"""


class Favorites:
    """Keyed on the singer's name, the only identity a guest has.

    Entering the same name on another phone therefore brings the list along.
    The table is additive, so stock PiKaraoke can still open the same database.
    """

    def __init__(self, db: KaraokeDatabase) -> None:
        self._db = db
        self._db.execute(_SCHEMA)
        columns = {row["name"] for row in self._db.query("PRAGMA table_info(favorites)")}
        if "semitones" not in columns:  # saved by a version without keys
            self._db.execute(
                "ALTER TABLE favorites ADD COLUMN semitones INTEGER NOT NULL DEFAULT 0"
            )
        # Without this, deleting a song scans every singer's list.
        self._db.execute("CREATE INDEX IF NOT EXISTS idx_favorites_song ON favorites(song_id)")

    def keys_for(self, singer: str) -> dict[str, int]:
        """Every song this singer has saved, by file path, with its key in semitones."""
        rows = self._db.query(
            "SELECT s.file_path, f.semitones FROM favorites f JOIN songs s ON s.id = f.song_id"
            " WHERE f.singer = ?",
            (singer,),
        )
        return {row["file_path"]: row["semitones"] for row in rows}

    def key_for(self, singer: str, song_path: str) -> int:
        """The key this singer saved for a song, or 0 when it is not a favorite of theirs."""
        return self.keys_for(singer).get(song_path, 0)

    def save_key(self, singer: str, song_path: str, semitones: int) -> bool:
        """Remember a key with a favorite. Returns False if it is not one."""
        song_id, _ = self._db.get_song_identity(song_path)
        cursor = self._db.execute(
            "UPDATE favorites SET semitones = ? WHERE singer = ? AND song_id = ?",
            (semitones, singer, song_id),
        )
        return cursor.rowcount > 0

    def set(self, singer: str, song_path: str, saved: bool) -> bool:
        """Save or remove a song. Returns False if the library has no such song."""
        song_id, _ = self._db.get_song_identity(song_path)
        if song_id is None:
            return False
        if saved:
            sql = "INSERT OR IGNORE INTO favorites (singer, song_id) VALUES (?, ?)"
        else:
            sql = "DELETE FROM favorites WHERE singer = ? AND song_id = ?"
        self._db.execute(sql, (singer, song_id))
        return True

    def rename_singer(self, old: str, new: str) -> None:
        """Carry a list over when a device changes its name, merging duplicates."""
        self._db.execute(
            "INSERT OR IGNORE INTO favorites (singer, song_id, semitones)"
            " SELECT ?, song_id, semitones FROM favorites WHERE singer = ?",
            (new, old),
        )
