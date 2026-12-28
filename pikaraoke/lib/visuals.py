"""What moves to the music behind the lyrics of a homemade song.

The performer screen draws it under the video, whose own background is nearly black, so
no video has to be made again. static/js/visual-styles.json holds the styles themselves.
"""

import random

from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.karaoke_maker import is_homemade
from pikaraoke.lib.preference_manager import PreferenceManager

OFF = "off"
RANDOM = "random"
GROUPS = {
    "Space": {
        "space": "Outer space",
        "stardust": "Stardust",
        "tunnel": "Tunnel",
        "warp": "Warp speed",
    },
    "Nature": {
        "clouds": "Clouds",
        "deepsea": "Deep sea",
        "cave": "Ice cave",
        "moonlight": "Moonlight",
        "nightsea": "Night sea",
        "storm": "Storm at sea",
    },
    "Abstract": {
        "petals": "Blue petals",
        "bubbles": "Bubbles",
        "crystals": "Crystals",
        "trails": "Light trails",
        "gold": "Liquid gold",
        "silk": "Silk",
        "light": "Soft light",
    },
}
STYLES = {style: name for group in GROUPS.values() for style, name in group.items()}
CHOICES = (OFF, RANDOM, *STYLES)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS visuals (
    song_id INTEGER PRIMARY KEY REFERENCES songs(id) ON DELETE CASCADE,
    choice TEXT NOT NULL
)
"""


class Visuals:
    """The host's choice for each song, and for the songs without one."""

    def __init__(self, db: KaraokeDatabase, preferences: PreferenceManager) -> None:
        self._db = db
        self._preferences = preferences
        self._db.execute(_SCHEMA)
        self._drawn = random.choice(list(STYLES))

    def draw_lots(self) -> None:
        """Pick the style that "Random" stands for until the next song."""
        self._drawn = random.choice([style for style in STYLES if style != self._drawn])

    def choice(self, song_path: str) -> str:
        """What the host picked for this song, or empty."""
        song_id, _ = self._db.get_song_identity(song_path)
        rows = self._db.query("SELECT choice FROM visuals WHERE song_id = ?", (song_id,))
        return rows[0]["choice"] if rows else ""

    def choose(self, song_path: str, choice: str) -> None:
        """Remember a choice for this song. An empty one follows the default again."""
        song_id, _ = self._db.get_song_identity(song_path)
        if song_id is None:
            return
        self._db.execute("DELETE FROM visuals WHERE song_id = ?", (song_id,))
        if choice:
            self._db.execute(
                "INSERT INTO visuals (song_id, choice) VALUES (?, ?)", (song_id, choice)
            )

    def of(self, song_path: str | None) -> dict[str, str] | None:
        """The choice for a song and the style to draw, or None for a song with its own picture."""
        if not song_path or not is_homemade(song_path):
            return None
        choice = self.choice(song_path)
        style = choice or self._preferences.get_or_default("default_visual")
        if style == RANDOM:
            style = self._drawn
        return {"choice": choice, "style": style if style in STYLES else OFF}
