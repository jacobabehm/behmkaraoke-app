"""Starts BehmKaraoke on Windows without a console and opens its window: the performer
screen, with the controls sliding in from the side. Closing that window stops BehmKaraoke,
and quitting BehmKaraoke closes the window. When it is already open, goes to it.

The Linux counterpart is scripts/behmkaraoke-launch.sh.
"""

import ctypes
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[2]
ON_WINDOWS = sys.platform == "win32"
DATA = Path(os.environ["APPDATA"], "behmkaraoke") if ON_WINDOWS else Path.home() / ".behmkaraoke"
LOG = DATA / "behmkaraoke.log"
PORT = os.environ.get("BEHMKARAOKE_PORT", "5555")
URL = f"http://localhost:{PORT}"
RESTART = 75
START_SECONDS = 90
# A hidden console, which every tool the app runs then shares instead of showing its own.
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if ON_WINDOWS else {}


def complain(text: str) -> None:
    if ON_WINDOWS:
        ctypes.windll.user32.MessageBoxW(None, text, "BehmKaraoke did not start", 0x10)
    else:
        print(text, file=sys.stderr)
    sys.exit(1)


def answers() -> bool:
    """Whether BehmKaraoke is running."""
    try:
        with urllib.request.urlopen(f"{URL}/console", timeout=2) as page:
            return b"BehmKaraoke" in page.read()
    except OSError:
        return False


def port_taken() -> bool:
    try:
        urllib.request.urlopen(URL, timeout=2).close()
    except urllib.error.HTTPError:
        return True
    except OSError:
        return False
    return True


def fresh_path() -> str:
    """The search path as Windows has it now, also right after a tool was installed."""
    if not ON_WINDOWS:
        return os.environ["PATH"]
    import winreg

    places = [
        (
            winreg.HKEY_LOCAL_MACHINE,
            r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment",
        ),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    ]
    parts = [os.environ.get("PATH", "")]
    for root, key in places:
        try:
            with winreg.OpenKey(root, key) as opened:
                parts.append(os.path.expandvars(winreg.QueryValueEx(opened, "Path")[0]))
        except OSError:
            pass
    return os.pathsep.join(parts)


def find_browser() -> str:
    if ON_WINDOWS:
        sys.path.insert(0, str(PROJECT / "pikaraoke" / "lib"))
        import windows

        browser = windows.find_browser()
    else:
        import shutil

        browser = os.environ.get("BROWSER") or shutil.which("chromium")
    if browser is None:
        complain("It needs Google Chrome or Microsoft Edge.")
    return browser


def show_open_window() -> bool:
    """Bring the window that is already open to the front."""
    try:
        pid = json.loads((DATA / "window.json").read_text())["pid"]
    except (OSError, ValueError, KeyError):
        return False
    if not ON_WINDOWS:
        return False
    import windows

    window = windows.window_of(pid)
    if window is None:
        return False
    ctypes.windll.user32.ShowWindow(ctypes.c_void_p(window), 9)
    ctypes.windll.user32.SetForegroundWindow(ctypes.c_void_p(window))
    return True


def open_window(browser: str) -> subprocess.Popen:
    # Its own browser profile, so the window is its own process and can be waited for.
    # No extensions and nothing in the background: either would keep the browser alive
    # after the window closes, and BehmKaraoke would never stop.
    window = subprocess.Popen(
        [
            browser,
            f"--user-data-dir={DATA / 'controls'}",
            f"--app={URL}/splash?window=main",
            "--autoplay-policy=no-user-gesture-required",
            "--disable-extensions",
            "--disable-background-mode",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-session-crashed-bubble",
            "--disable-features=Translate,msEdgeStartupBoost",
            *os.environ.get("BEHMKARAOKE_BROWSER_OPTIONS", "").split(),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    (DATA / "window.json").write_text(json.dumps({"pid": window.pid}))
    return window


def start_app() -> subprocess.Popen:
    if LOG.exists():
        LOG.replace(LOG.with_suffix(".log.old"))
    python = PROJECT / ".venv" / ("Scripts/python.exe" if ON_WINDOWS else "bin/python")
    config = [] if ON_WINDOWS else ["--config-file-path", str(DATA / "config.ini")]
    extra = os.environ.get("BEHMKARAOKE_OPTIONS", "").split()
    with LOG.open("wb") as log:
        # The app stops when its input closes, which also happens when this program dies.
        return subprocess.Popen(
            [str(python), "-m", "pikaraoke.app", "--port", PORT, *config, *extra],
            cwd=PROJECT,
            env={
                **os.environ,
                "PATH": fresh_path(),
                "PYTHONUTF8": "1",
                "BEHMKARAOKE_LAUNCHER": "pipe",
            },
            stdin=subprocess.PIPE,
            stdout=log,
            stderr=subprocess.STDOUT,
            **HIDDEN,
        )


def stop(process: subprocess.Popen, seconds: float) -> None:
    try:
        process.wait(seconds)
        return
    except subprocess.TimeoutExpired:
        pass
    if ON_WINDOWS:
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(process.pid)], **HIDDEN)
    else:
        process.kill()
    process.wait()


def run_once(browser: str) -> bool:
    """One run, from start to the window closing. True when it should start again."""
    app = start_app()
    window = None
    try:
        deadline = time.monotonic() + START_SECONDS
        while not answers():
            if app.poll() is not None:
                complain(f"The reason is in {LOG}")
            if time.monotonic() > deadline:
                complain(f"It is taking too long. The log is {LOG}")
            time.sleep(0.5)
        window = open_window(browser)
        while app.poll() is None and window.poll() is None:
            time.sleep(0.3)
        return app.poll() == RESTART
    finally:
        if window is not None and window.poll() is None:
            window.terminate()
            stop(window, 5)
        app.stdin.close()
        stop(app, 10)


def update_waits() -> bool:
    """Install the version that the app has downloaded, if there is one."""
    sys.path.insert(0, str(PROJECT / "scripts"))
    os.environ["PATH"] = fresh_path()
    import update

    return update.install(DATA)


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    browser = find_browser()
    if answers():
        if not show_open_window():
            open_window(browser)
        return
    if port_taken():
        complain("Another program is using its port. Close that one first.")
    while run_once(browser):
        if update_waits():
            # The new version may bring a new launcher.
            subprocess.Popen([sys.executable, __file__])
            return


if __name__ == "__main__":
    main()
