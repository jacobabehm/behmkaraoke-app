"""Puts a downloaded version in place while BehmKaraoke is closed.

Both launchers run this between closing and opening again. The app has unpacked the
version to <data>/update/new by then. If the new one cannot be installed, the old one
comes back. Only uses what Python brings along, since the packages are being replaced.
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
# Files that a new version no longer has are removed, but only in the folders that are ours.
OURS = ("pikaraoke", "scripts", "tests", "docs")
SKIP = shutil.ignore_patterns("__pycache__")
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if sys.platform == "win32" else {}


def files(folder: Path) -> set[Path]:
    return {
        path.relative_to(folder)
        for path in folder.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    }


def put(source: Path, project: Path) -> None:
    """Make the project's code the same as source."""
    for name in OURS:
        if (project / name).is_dir():
            for gone in files(project / name) - files(source / name):
                (project / name / gone).unlink()
    for path in files(source):
        target = project / path
        target.parent.mkdir(parents=True, exist_ok=True)
        # Replaced, not written over: the launcher may be reading its own old file.
        copy = target.with_name(target.name + ".new")
        shutil.copy2(source / path, copy)
        os.replace(copy, target)


def sync(project: Path) -> None:
    """Install the packages that this version needs."""
    command = ["uv", "sync", "--locked", "--no-dev"]
    if sys.platform == "win32":
        command += ["--python", "3.14"]  # as in install.ps1
    subprocess.run(command, cwd=project, check=True, timeout=900, **HIDDEN)


def install(data: Path, project: Path = PROJECT) -> bool:
    """Whether a version was waiting and is in place now."""
    folder = data / "update"
    ready, new, old = folder / "ready", folder / "new", folder / "old"
    if not ready.exists():
        return False
    ready.unlink()  # first, so that a broken one is not tried at every start
    shutil.rmtree(old, ignore_errors=True)
    old.mkdir()
    for name in files(new):
        if len(name.parts) == 1 and (project / name).exists():
            shutil.copy2(project / name, old / name)
    for name in OURS:
        if (project / name).is_dir():
            shutil.copytree(project / name, old / name, ignore=SKIP)
    try:
        put(new, project)
        sync(project)
        error = ""
    except (OSError, subprocess.SubprocessError) as e:
        print(f"The update failed: {e}", file=sys.stderr)
        error = "The update could not be installed, so the version you had is back."
        put(old, project)
        try:
            sync(project)
        except (OSError, subprocess.SubprocessError) as e:
            print(f"Its packages could not be put back: {e}", file=sys.stderr)
    (folder / "result.json").write_text(json.dumps({"error": error}))
    shutil.rmtree(new, ignore_errors=True)
    return not error


if __name__ == "__main__":
    install(Path(sys.argv[1]))
