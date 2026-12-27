"""Plays a Spotify playlist between singers by remote-controlling the desktop app.

The app is driven over MPRIS, the D-Bus interface behind the media keys, so
BehmKaraoke never handles Spotify credentials: whoever is signed in is the account.
"""

import json
import logging
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable

from pikaraoke.lib.preference_manager import PreferenceManager

_SECTION = "HOLD_MUSIC"
_SERVICE = "org.mpris.MediaPlayer2.spotify"
_OBJECT = "/org/mpris/MediaPlayer2"
_PLAYER = "org.mpris.MediaPlayer2.Player"
_LAUNCHERS = ("spotify", "spotify-launcher")
_POLL_SECONDS = 1
_LAUNCH_TIMEOUT_SECONDS = 45

_LINK = re.compile(
    r"(?:https?://open\.spotify\.com/(?:intl-[\w-]+/)?|spotify:)"
    r"(playlist|album|artist)[/:]([A-Za-z0-9]{22})(?:[?#].*)?"
)


def parse_link(link: str) -> str | None:
    """Turn a Spotify share link or URI into a URI, or None if it is neither."""
    match = _LINK.fullmatch(link.strip())
    return f"spotify:{match[1]}:{match[2]}" if match else None


class SpotifyApp:
    """The few MPRIS calls hold music needs."""

    def is_running(self) -> bool:
        return self._busctl("status", _SERVICE) is not None

    def launch(self) -> bool:
        """Start the app if needed. Returns False if it never became controllable."""
        if self.is_running():
            return True
        launcher = next((path for name in _LAUNCHERS if (path := shutil.which(name))), None)
        if launcher is None:
            return False
        subprocess.Popen(
            [launcher],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = time.monotonic() + _LAUNCH_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            time.sleep(1)
            if self.is_running():
                # The name appears before the player accepts commands.
                time.sleep(3)
                return True
        return False

    def call(self, method: str, *args: str) -> bool:
        """Invoke a Player method such as Play, Pause, Next or OpenUri."""
        signature = ["s" * len(args), *args] if args else []
        return self._busctl("call", _SERVICE, _OBJECT, _PLAYER, method, *signature) is not None

    def is_playing(self) -> bool:
        return self._property("PlaybackStatus") == "Playing"

    def track(self) -> str:
        """ "Artist - Title" of the current track, or an empty string."""
        metadata = self._property("Metadata")
        if not isinstance(metadata, dict):
            return ""
        title = metadata.get("xesam:title", {}).get("data", "")
        artists = metadata.get("xesam:artist", {}).get("data", [])
        return " - ".join(part for part in (", ".join(artists), title) if part)

    def _property(self, name: str) -> object:
        output = self._busctl("--json=short", "get-property", _SERVICE, _OBJECT, _PLAYER, name)
        try:
            return json.loads(output)["data"] if output else None
        except (json.JSONDecodeError, KeyError):
            return None

    def _busctl(self, *args: str) -> str | None:
        if shutil.which("busctl") is None:  # Windows
            return None
        # --auto-start=no: asking about a closed app must not open it.
        command = ["busctl", "--user", "--auto-start=no", *args]
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=5)
        except (OSError, subprocess.SubprocessError) as e:
            logging.error(f"busctl failed: {e}")
            return None
        return result.stdout if result.returncode == 0 else None


class HoldMusic:
    """Plays while nobody is singing and nobody is up next, and pauses otherwise.

    It acts only when that changes, so pausing Spotify by hand between singers
    sticks until the next song has been and gone.
    """

    def __init__(
        self,
        preferences: PreferenceManager,
        is_stage_empty: Callable[[], bool],
        app: SpotifyApp | None = None,
    ) -> None:
        self._preferences = preferences
        self._is_stage_empty = is_stage_empty
        self._app = app or SpotifyApp()
        self._lock = threading.Lock()
        self._running = False
        # None until the first check, so startup counts as a change.
        self._was_empty: bool | None = None
        self._opened_uri: str | None = None
        self.error = ""

    @property
    def enabled(self) -> bool:
        return self._preferences.get("enabled", "False", section=_SECTION) == "True"

    @property
    def uri(self) -> str:
        return self._preferences.get("uri", "", section=_SECTION)

    def start(self) -> None:
        self._running = True
        threading.Thread(target=self._watch, daemon=True).start()

    def stop(self) -> None:
        """Stop watching, and silence music this class started."""
        self._running = False
        with self._lock:
            if self._opened_uri is not None:
                self._app.call("Pause")

    def configure(self, uri: str, enabled: bool) -> None:
        """Save the playlist and switch hold music on or off."""
        self._preferences.set("uri", uri, section=_SECTION)
        self._preferences.set("enabled", str(enabled), section=_SECTION)
        with self._lock:
            self.error = ""
            self._was_empty = None
            if not enabled and self._opened_uri is not None:
                self._app.call("Pause")
                self._opened_uri = None

    def control(self, action: str) -> bool:
        """Manual console buttons: play, pause or next."""
        return self._app.call({"play": "Play", "pause": "Pause", "next": "Next"}[action])

    def status(self) -> dict[str, str | bool]:
        running = self._app.is_running()
        return {
            "enabled": self.enabled,
            "uri": self.uri,
            "running": running,
            "playing": running and self._app.is_playing(),
            "track": self._app.track() if running else "",
            "error": self.error,
        }

    def _watch(self) -> None:
        while self._running:
            self.update()
            time.sleep(_POLL_SECONDS)

    def update(self) -> None:
        """Start or pause the music if the stage emptied or filled since last time."""
        if not self.enabled or not self.uri:
            return
        with self._lock:
            empty = self._is_stage_empty()
            if empty == self._was_empty:
                return
            self._was_empty = empty
            if empty:
                self._play()
            elif self._opened_uri is not None:
                self._app.call("Pause")

    def _play(self) -> None:
        if not self._app.launch():
            self.error = "Spotify did not open. Open it on this computer and sign in."
            logging.error(self.error)
            return
        # A singer may have queued while Spotify was opening.
        if not self._is_stage_empty():
            self._was_empty = False
            return
        if self._opened_uri == self.uri:
            started = self._app.call("Play")
        else:
            started = self._app.call("OpenUri", self.uri)
            self._opened_uri = self.uri
        self.error = "" if started else "Spotify did not accept the playlist."
