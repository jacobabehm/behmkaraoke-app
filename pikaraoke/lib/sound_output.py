"""Chooses which of this computer's sound outputs the party plays through (PipeWire/PulseAudio)."""

import json
import logging
import os
import re
import shutil
import subprocess

from pikaraoke.lib.preference_manager import PreferenceManager

_SECTION = "SOUND"
_TEST_SOUND = os.path.join(os.path.dirname(__file__), "../static/sounds/applause-m.mp3")


def _run(*args: str) -> str:
    if shutil.which(args[0]) is None:  # Windows chooses the sound itself
        return ""
    try:
        return subprocess.run(
            args, capture_output=True, text=True, timeout=5, check=True
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as e:
        logging.warning(f"{args[0]} {args[1]} failed: {e}")
        return ""


def _label(description: str) -> str:
    # Built-in sound chips lead with a long chipset name.
    short = re.sub(r"^.*Audio Controller ", "", description)
    return "Built-in speakers" if short == "Speaker" else short


def list_outputs() -> list[dict[str, str]]:
    """Outputs that can be heard: a jack or HDMI port with nothing plugged in is left out."""
    try:
        sinks = json.loads(_run("pactl", "-f", "json", "list", "sinks") or "[]")
    except json.JSONDecodeError:
        return []
    return [
        {"id": sink["name"], "label": _label(sink["description"])}
        for sink in sinks
        if not sink.get("ports")
        or any(port.get("availability") != "not available" for port in sink["ports"])
    ]


class SoundOutput:
    """The host's choice of output, applied to the whole computer so hold music follows it."""

    def __init__(self, preferences: PreferenceManager) -> None:
        self._preferences = preferences
        self._connected = False

    @staticmethod
    def is_supported() -> bool:
        return shutil.which("pactl") is not None

    @property
    def choice(self) -> str:
        return self._preferences.get("output", "", section=_SECTION)

    def update(self) -> None:
        """Switch to the chosen output when it appears, and otherwise leave the sound alone."""
        if not self.choice:
            return
        connected = self.choice in {output["id"] for output in list_outputs()}
        if connected and not self._connected:
            _run("pactl", "set-default-sink", self.choice)
        self._connected = connected

    def choose(self, output: dict[str, str]) -> None:
        for key, value in (("output", output["id"]), ("label", output["label"])):
            self._preferences.set(key, value.replace("%", "%%"), section=_SECTION)
        self._connected = False
        self.update()

    def missing(self) -> str:
        """Name of the chosen output while it is unplugged, otherwise empty."""
        if not self.choice or self.choice in {output["id"] for output in list_outputs()}:
            return ""
        return self._preferences.get("label", self.choice, section=_SECTION)

    def status(self) -> dict:
        return {
            "outputs": list_outputs(),
            "current": _run("pactl", "get-default-sink"),
            "missing": self.missing(),
        }

    def test(self) -> None:
        subprocess.Popen(
            ["paplay", _TEST_SOUND], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
