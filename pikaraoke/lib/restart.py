"""Closing BehmKaraoke so that its launcher starts it again, without losing the queue."""

import json
import logging
import os

from pikaraoke.lib.get_platform import get_data_directory

# scripts/behmkaraoke-launch.sh starts the app again when it ends with this.
EXIT_CODE = 75
_LAUNCHER = "BEHMKARAOKE_LAUNCHER"


def can_restart() -> bool:
    """Whether something is there to start the app again after it closes."""
    return _LAUNCHER in os.environ


def _path() -> str:
    return os.path.join(get_data_directory(), "queue-at-restart.json")


def save_queue(songs: list[dict]) -> None:
    with open(_path(), "w", encoding="utf-8") as f:
        json.dump(songs, f)


def take_queue() -> list[dict]:
    """The songs from before the restart, once: a later start begins with an empty queue."""
    try:
        with open(_path(), encoding="utf-8") as f:
            songs = json.load(f)
    except FileNotFoundError:
        return []
    except ValueError:
        logging.warning("The queue from before the restart cannot be read")
        songs = []
    os.remove(_path())
    return [song for song in songs if os.path.isfile(song["file"])]
