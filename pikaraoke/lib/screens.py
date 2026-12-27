"""Shows the performer screen on a second display, beside the host's own window.

Works on Hyprland and on Windows.
"""

import json
import logging
import os
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass

from pikaraoke.lib import windows
from pikaraoke.lib.get_platform import get_data_directory, is_windows
from pikaraoke.lib.preference_manager import PreferenceManager

_SECTION = "SCREENS"
_BROWSERS = ("chromium", "google-chrome-stable", "google-chrome", "chromium-browser")
_WATCH_SECONDS = 3
_WINDOW_TIMEOUT_SECONDS = 20

# The host has not been asked yet, so nothing opens.
UNSET = ""
OFF = "off"


@dataclass(frozen=True)
class Screen:
    path: str
    fullscreen: bool
    default: str


SCREENS = {"second": Screen("/splash?window=second", True, UNSET)}


def is_supported() -> bool:
    """True on Windows and inside Hyprland, with a usable browser."""
    if is_windows():
        return bool(_browser())
    return bool(
        os.environ.get("HYPRLAND_INSTANCE_SIGNATURE") and shutil.which("hyprctl") and _browser()
    )


def _browser() -> str | None:
    if is_windows():
        return windows.find_browser()
    return next((path for name in _BROWSERS if (path := shutil.which(name))), None)


def _hyprctl_json(command: str) -> list[dict] | dict:
    try:
        result = subprocess.run(
            ["hyprctl", command, "-j"], capture_output=True, text=True, timeout=5, check=True
        )
        return json.loads(result.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError) as e:
        logging.error(f"hyprctl {command} failed: {e}")
        return []


def _dispatch(expression: str) -> None:
    try:
        result = subprocess.run(
            ["hyprctl", "dispatch", expression], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError) as e:
        logging.error(f"hyprctl dispatch failed: {e}")
        return
    if result.stdout.strip() != "ok":
        logging.error(f"hyprctl dispatch {expression}: {result.stdout.strip()}")


def _label(monitor: dict) -> str:
    make, model = monitor.get("make", ""), monitor.get("model", "")
    # Some models repeat the maker, as in "Sony SONY PJ".
    if model.lower().startswith(make.lower()):
        make = ""
    return f"{make} {model}".strip() or monitor["name"]


def list_displays() -> list[dict[str, str | bool]]:
    """Connected displays. `id` is the make/model/serial, so it survives a port change."""
    if is_windows():
        return [
            {
                "id": d.id,
                "name": d.id,
                "label": d.name,
                "size": f"{d.width}x{d.height}",
                "builtin": d.builtin,
            }
            for d in windows.displays()
        ]
    return [
        {
            "id": m.get("description") or m["name"],
            "name": m["name"],
            "label": _label(m),
            "size": f"{m['width']}x{m['height']}",
            "builtin": m["name"].startswith(("eDP", "LVDS", "DSI")),
        }
        for m in _hyprctl_json("monitors")
    ]


def second_displays() -> list[dict[str, str | bool]]:
    """Connected displays the host's window is not expected to be on."""
    displays = list_displays()
    external = [d for d in displays if not d["builtin"]]
    # Without a built-in display, one of these holds the host's window.
    return external if len(displays) > 1 else []


def resolve_display(target: str, displays: list[dict]) -> str | None:
    """Connector name for a saved choice, or None when it is off or unplugged."""
    return next((d["name"] for d in displays if d["id"] == target), None)


class ScreenManager:
    """Keeps each screen's window on its assigned display.

    A window is placed when it opens, when its assignment changes and when its
    display is plugged in, and is otherwise left where the host dragged it.
    """

    def __init__(self, preferences: PreferenceManager, port: int, base_path: str = "") -> None:
        self._preferences = preferences
        # localhost, so the screens survive the laptop changing networks.
        self._base_url = f"http://localhost:{port}{base_path}"
        self._processes: dict[str, subprocess.Popen] = {}
        self._placed: dict[str, str] = {}
        self._lock = threading.Lock()
        self._running = False

    def start(self) -> None:
        """Open the assigned screens and watch for displays coming and going."""
        self._running = True
        self._sync(open_missing=True)
        threading.Thread(target=self._watch, daemon=True).start()

    def stop(self) -> None:
        """Close every window this manager opened."""
        self._running = False
        with self._lock:
            for name in list(self._processes):
                self._close(name)

    def assignment(self, name: str) -> str:
        return self._preferences.get(name, SCREENS[name].default, section=_SECTION)

    def assign(self, name: str, target: str) -> None:
        """Send a screen to a display id, or OFF, and remember the choice."""
        self._preferences.set(name, target.replace("%", "%%"), section=_SECTION)
        with self._lock:
            vacated = self._placed.pop(name, None)
            if target == OFF:
                self._close(name)
            # Two windows cannot both be fullscreen on one display, so whichever this
            # screen displaced is placed again on the watcher's next pass.
            for other, display in list(self._placed.items()):
                if display == vacated:
                    del self._placed[other]
        if target != OFF:
            self._sync(open_missing=True, only=name)

    def status(self) -> list[dict[str, str | bool]]:
        """Each screen's assignment and whether its window is open."""
        return [
            {
                "name": name,
                "assignment": self.assignment(name),
                "open": self._is_open(name),
                "placed": self._placed.get(name, ""),
            }
            for name in SCREENS
        ]

    def _watch(self) -> None:
        while self._running:
            time.sleep(_WATCH_SECONDS)
            if self._running:
                self._sync(open_missing=False)

    def _sync(self, open_missing: bool, only: str | None = None) -> None:
        """Place windows whose target display changed.

        The watcher never reopens a window the host closed by hand; it only
        opens one that was waiting for its display to appear.
        """
        displays = second_displays()
        with self._lock:
            for name in [only] if only else SCREENS:
                target = resolve_display(self.assignment(name), displays)
                if target is None:
                    # Unplugged. Hyprland would move the window over the host's own.
                    self._close(name)
                    continue
                if self._placed.get(name) == target and not open_missing:
                    continue
                self._show(name, target)

    def _show(self, name: str, target: str) -> None:
        focused = _hyprctl_json("activewindow") or {}
        if not self._is_open(name):
            self._open(name)
        if self._place(name, target):
            self._placed[name] = target
            self._restore_focus(name, target, focused)

    def _is_open(self, name: str) -> bool:
        process = self._processes.get(name)
        return process is not None and process.poll() is None

    def _open(self, name: str, *options: str) -> None:
        # One profile per screen: Chromium hands a second launch on the same
        # profile to the first process, which would leave no pid to find it by.
        profile = os.path.join(get_data_directory(), f"screen_{name}")
        self._processes[name] = subprocess.Popen(
            [
                _browser(),
                f"--user-data-dir={profile}",
                f"--app={self._base_url}{SCREENS[name].path}",
                *(options or ["--ozone-platform=wayland"]),
                "--autoplay-policy=no-user-gesture-required",
                # An extension can open its own welcome window over the party.
                "--disable-extensions",
                "--no-first-run",
                "--no-default-browser-check",
                "--disable-session-crashed-bubble",
                "--disable-features=Translate",
                "--password-store=basic",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

    def _close(self, name: str) -> None:
        process = self._processes.pop(name, None)
        self._placed.pop(name, None)
        if process is None or process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()

    def _place(self, name: str, display: str) -> bool:
        window = self._find_window(self._processes[name])
        if window is None:
            logging.error(f"The {name} screen opened no window")
            return False
        selector = f'window = "address:{window}"'
        # A fullscreen window has to leave fullscreen before it changes display.
        _dispatch(
            f'hl.dsp.window.fullscreen({{ {selector}, mode = "fullscreen", action = "unset" }})'
        )
        _dispatch(f'hl.dsp.window.move({{ {selector}, monitor = "{display}", follow = false }})')
        if SCREENS[name].fullscreen:
            _dispatch(
                f'hl.dsp.window.fullscreen({{ {selector}, mode = "fullscreen", action = "set" }})'
            )
        logging.info(f"Showing the {name} screen on {display}")
        return True

    def _restore_focus(self, name: str, display: str, previous: dict) -> None:
        """Give the keyboard back to the window the host was using.

        Screens for the audience take no typing; the console is meant to be used.
        On a shared display the screen keeps the focus: Hyprland passes fullscreen
        on with it, so the host's window would cover the screen just opened.
        """
        if not SCREENS[name].fullscreen or not previous.get("address"):
            return
        ids = {m["name"]: m["id"] for m in _hyprctl_json("monitors")}
        if previous["monitor"] != ids.get(display):
            _dispatch(f'hl.dsp.focus({{ window = "address:{previous["address"]}" }})')

    def _find_window(self, process: subprocess.Popen) -> str | None:
        deadline = time.monotonic() + _WINDOW_TIMEOUT_SECONDS
        while time.monotonic() < deadline and process.poll() is None:
            for client in _hyprctl_json("clients"):
                if client["pid"] == process.pid and client.get("mapped", True):
                    return client["address"]
            time.sleep(0.25)
        return None


class WindowsScreenManager(ScreenManager):
    """The same on Windows, where a browser window can be opened full screen in its place."""

    def _show(self, name: str, target: str) -> None:
        display = next((d for d in windows.displays() if d.id == target), None)
        if display is None:
            return
        self._close(name)
        # Opening it there already keeps it from flashing up over the host's window.
        self._open(name, "--start-fullscreen", f"--window-position={display.x},{display.y}")
        window = self._find_window(self._processes[name])
        if window is None:
            logging.error(f"The {name} screen opened no window")
            return
        windows.cover(window, display)
        self._placed[name] = target
        logging.info(f"Showing the {name} screen on {display.name}")

    def _find_window(self, process: subprocess.Popen) -> int | None:
        deadline = time.monotonic() + _WINDOW_TIMEOUT_SECONDS
        while time.monotonic() < deadline and process.poll() is None:
            if window := windows.window_of(process.pid):
                return window
            time.sleep(0.25)
        return None


def create_manager(preferences: PreferenceManager, port: int, base_path: str) -> ScreenManager:
    kind = WindowsScreenManager if is_windows() else ScreenManager
    return kind(preferences, port, base_path)
