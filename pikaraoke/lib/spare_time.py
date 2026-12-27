"""Runs heavy tools on whatever processor time the show leaves over."""

import os
import shutil
import signal
import subprocess
from functools import cache

import psutil

from pikaraoke.lib import windows
from pikaraoke.lib.get_platform import is_windows


@cache
def spare_time_prefix() -> list[str]:
    """What to put before a command so that a playing song always comes first.

    `nice` only ranks programs within one group, and Linux gives the browser playing
    the video and the tool a group each. systemd can mark the tool's whole group idle.
    Windows has no such commands and takes `spare_time_options` instead.
    """
    if is_windows():
        return []
    idle = ["systemd-run", "--user", "--scope", "--quiet", "--property=CPUWeight=idle"]
    try:
        subprocess.run([*idle, "true"], check=True, capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return ["nice", "-n", "19"]
    return [*idle, "nice", "-n", "19"]


def spare_time_options() -> dict:
    """What to pass to subprocess along with the prefix."""
    return {"creationflags": subprocess.IDLE_PRIORITY_CLASS} if is_windows() else {}


def stop_with_children(process: subprocess.Popen) -> None:
    """End a tool started in a session of its own, and everything it started."""
    try:
        if not is_windows():
            os.killpg(process.pid, signal.SIGTERM)
            return
        parent = psutil.Process(process.pid)
        for one in [*parent.children(recursive=True), parent]:
            one.kill()
    except (ProcessLookupError, psutil.NoSuchProcess):
        pass  # it finished in the meantime


def find_tool(name: str, folder: str) -> str | None:
    """A tool on the search path, or in `folder` where its Windows installer puts it."""
    if found := shutil.which(name):
        return found
    if is_windows():
        for base in windows.program_folders():
            path = os.path.join(base, folder, f"{name}.exe")
            if os.path.isfile(path):
                return path
    return None
