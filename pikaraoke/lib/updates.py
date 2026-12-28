"""Finds a newer BehmKaraoke and gets it ready for the launcher to install."""

import json
import logging
import os
import re
import shutil
import threading
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

from pikaraoke.lib.get_platform import get_data_directory
from pikaraoke.lib.restart import can_restart
from pikaraoke.version import __version__ as VERSION

_LATEST = os.environ.get(
    "BEHMKARAOKE_UPDATES",
    "https://api.github.com/repos/jacobabehm/behmkaraoke-app/releases/latest",
)
_PROJECT = Path(__file__).resolve().parents[2]
_KEEP_ANSWER_SECONDS = 60 * 60
_VERSION = re.compile(r"v?(\d+)\.(\d+)\.(\d+)")
_UNREACHABLE = "Could not reach the update page. Check the internet connection."


def _number(version: str) -> tuple[int, ...]:
    match = _VERSION.fullmatch(version)
    return tuple(int(part) for part in match.groups()) if match else ()


class Updates:
    """What the host sees and starts in Settings."""

    def __init__(self, restart: Callable[[], None], project: Path = _PROJECT) -> None:
        self._restart = restart
        self._project = project
        self._folder = Path(get_data_directory()) / "update"
        self._busy = threading.Lock()
        self._asked_at = 0.0
        self._newest: dict = {}
        self._error = self._last_result()

    def blocked(self) -> str:
        """Why this copy cannot update itself, or an empty string."""
        if (self._project / ".git").exists():
            return "It came through git, so update it with git pull."
        if not can_restart() or shutil.which("uv") is None:
            return "This copy can't update itself. Install the new version over it."
        return ""

    def status(self) -> dict:
        newest = self._newest.get("version", "")
        return {
            "version": VERSION,
            "newest": newest if _number(newest) > _number(VERSION) else "",
            "notes": self._newest.get("notes", ""),
            "blocked": self.blocked(),
            "installing": self._busy.locked(),
            "error": self._error,
        }

    def check(self) -> None:
        """Ask for the newest version, unless that was done recently."""
        import requests  # late: before gevent patches ssl it breaks HTTPS

        if self._newest and time.monotonic() - self._asked_at < _KEEP_ANSWER_SECONDS:
            return
        try:
            response = requests.get(_LATEST, timeout=10)
            if response.status_code == 404:  # nothing released yet
                self._newest = {"version": VERSION}
            else:
                response.raise_for_status()
                release = response.json()
                self._newest = {
                    "version": str(release["tag_name"]).removeprefix("v"),
                    "notes": str(release.get("body") or ""),
                    "url": release["zipball_url"],
                }
            self._asked_at = time.monotonic()
        except (requests.RequestException, ValueError, KeyError) as e:
            logging.warning(f"Could not look for a new version: {e}")
            self._error = _UNREACHABLE
            return
        if self._error == _UNREACHABLE:
            self._error = ""

    def install(self) -> bool:
        """Download the newest version, then restart into it. False if there is none to install."""
        status = self.status()
        if not status["newest"] or status["blocked"] or not self._busy.acquire(blocking=False):
            return False
        self._error = ""
        threading.Thread(target=self._install, daemon=True).start()
        return True

    def _install(self) -> None:
        import requests

        try:
            self._download()
        except (requests.RequestException, OSError, ValueError, zipfile.BadZipFile) as e:
            logging.error(f"Could not download the update: {e}")
            self._error = "The new version could not be downloaded. Nothing has changed."
            self._busy.release()
            return
        self._restart()

    def _download(self) -> None:
        import requests

        shutil.rmtree(self._folder, ignore_errors=True)
        self._folder.mkdir(parents=True)
        packed = self._folder / "new.zip"
        with requests.get(self._newest["url"], timeout=30, stream=True) as response:
            response.raise_for_status()
            with packed.open("wb") as file:
                for chunk in response.iter_content(256 * 1024):
                    file.write(chunk)
        with zipfile.ZipFile(packed) as archive:  # which keeps every file inside this folder
            for entry in archive.infolist():
                path = archive.extract(entry, self._folder / "unpacked")
                if mode := entry.external_attr >> 16 & 0o777:  # keeps scripts runnable
                    os.chmod(path, mode | 0o600)
        packed.unlink()
        (inside,) = (self._folder / "unpacked").iterdir()
        new = self._folder / "new"
        inside.rename(new)
        (self._folder / "unpacked").rmdir()
        found = re.search(r'"(.+?)"', (new / "pikaraoke" / "version.py").read_text())
        if not found or found[1] != self._newest["version"]:
            raise ValueError("the download is not the version that was announced")
        (self._folder / "ready").touch()

    def _last_result(self) -> str:
        path = self._folder / "result.json"
        try:
            error = json.loads(path.read_text())["error"]
            path.unlink()
        except (OSError, ValueError, KeyError):
            return ""
        return str(error)
