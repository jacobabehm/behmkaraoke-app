"""What the performer screen shows and plays while nobody is singing."""

import os
from typing import BinaryIO

from pikaraoke.lib.metadata_parser import sanitize_filename
from pikaraoke.lib.preference_manager import PreferenceManager

_SECTION = "IDLE_SCREEN"
_EXTENSIONS = {"music": (".mp3", ".m4a", ".ogg"), "background": (".mp4",)}

# The choice that plays every track in turn.
SHUFFLE = "shuffle"


class IdleScreen:
    """The host's choice of music and background, from bundled files and their own."""

    def __init__(
        self, preferences: PreferenceManager, music_dir: str, video_path: str, uploads_dir: str
    ) -> None:
        self._preferences = preferences
        self._default_background = os.path.basename(video_path)
        self._bundled = {"music": music_dir, "background": os.path.dirname(video_path)}
        self._uploads = {kind: os.path.join(uploads_dir, kind) for kind in _EXTENSIONS}

    @staticmethod
    def _scan(directory: str, kind: str) -> dict[str, str]:
        if not os.path.isdir(directory):
            return {}
        return {
            name: os.path.join(directory, name)
            for name in sorted(os.listdir(directory))
            if name.lower().endswith(_EXTENSIONS[kind])
        }

    def files(self, kind: str) -> dict[str, str]:
        """File name to path for every "music" or "background" choice."""
        return self._scan(self._bundled[kind], kind) | self._scan(self._uploads[kind], kind)

    def choice(self, kind: str) -> str:
        """The chosen file, falling back when it has since been removed."""
        default = SHUFFLE if kind == "music" else self._default_background
        chosen = self._preferences.get(kind, default, section=_SECTION)
        return chosen if chosen in self.files(kind) else default

    def choose(self, kind: str, name: str) -> bool:
        """Save a choice. False when there is no such file."""
        if name not in self.files(kind) and not (kind == "music" and name == SHUFFLE):
            return False
        # configparser treats "%" as interpolation.
        self._preferences.set(kind, name.replace("%", "%%"), section=_SECTION)
        return True

    def playlist(self) -> list[str]:
        """Names of the tracks to play."""
        chosen = self.choice("music")
        return list(self.files("music")) if chosen == SHUFFLE else [chosen]

    def background_path(self) -> str | None:
        return self.files("background").get(self.choice("background"))

    def options(self, kind: str) -> list[dict[str, str | bool]]:
        """What the console lists."""
        own = self._scan(self._uploads[kind], kind)
        return [
            {
                "name": name,
                "label": os.path.splitext(name)[0].replace("_", " ").replace("-", " ").title(),
                "own": name in own,
            }
            for name in self.files(kind)
        ]

    def add(self, filename: str, stream: BinaryIO) -> tuple[str, str] | None:
        """Store the host's own file. Returns its kind and name, or None if unsupported."""
        name = sanitize_filename(os.path.basename(filename))
        kind = next((k for k, ends in _EXTENSIONS.items() if name.lower().endswith(ends)), None)
        if kind is None or name.startswith("."):
            return None
        os.makedirs(self._uploads[kind], exist_ok=True)
        target = os.path.join(self._uploads[kind], name)
        with open(target + ".part", "wb") as f:
            while chunk := stream.read(1 << 20):
                f.write(chunk)
        os.replace(target + ".part", target)
        return kind, name

    def remove(self, kind: str, name: str) -> bool:
        """Delete one of the host's own files; bundled ones stay."""
        path = self._scan(self._uploads[kind], kind).get(name)
        if path is None:
            return False
        os.remove(path)
        return True
