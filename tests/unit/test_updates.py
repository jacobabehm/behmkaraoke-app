"""Tests for finding, downloading and installing a new version."""

import importlib.util
import io
import subprocess
import zipfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib import updates
from pikaraoke.lib.updates import Updates

_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "update.py"
_spec = importlib.util.spec_from_file_location("update", _SCRIPT)
update = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(update)


@pytest.fixture
def host(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "get_data_directory", lambda: str(tmp_path / "data"))
    monkeypatch.setattr(updates, "VERSION", "1.0.0")
    monkeypatch.setattr(updates, "can_restart", lambda: True)
    monkeypatch.setattr(updates.shutil, "which", lambda _: "/usr/bin/uv")
    (tmp_path / "app").mkdir()
    return Updates(MagicMock(), tmp_path / "app")


def _release(version):
    answer = {"tag_name": f"v{version}", "body": "News", "zipball_url": "https://x/z"}
    return MagicMock(status_code=200, json=lambda: answer)


@pytest.mark.parametrize(
    "version, newest",
    [("1.0.0", ""), ("0.9.9", ""), ("1.0.1", "1.0.1"), ("1.10.0", "1.10.0"), ("junk", "")],
)
def test_only_a_higher_version_counts(host, version, newest):
    with patch("requests.get", return_value=_release(version)):
        host.check()
    assert host.status()["newest"] == newest


def test_no_release_yet_is_not_an_error(host):
    with patch("requests.get", return_value=MagicMock(status_code=404)):
        host.check()
    assert (host.status()["newest"], host.status()["error"]) == ("", "")


def test_a_copy_from_git_is_left_alone(host, tmp_path):
    (tmp_path / "app" / ".git").mkdir()
    with patch("requests.get", return_value=_release("2.0.0")):
        host.check()
    assert "git" in host.status()["blocked"]
    assert not host.install()


def _download(host, version):
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr("app-abc/pikaraoke/version.py", f'__version__ = "{version}"\n')
        script = zipfile.ZipInfo("app-abc/scripts/run.sh")
        script.external_attr = 0o100755 << 16
        archive.writestr(script, "#!/bin/bash\n")
    page = MagicMock(iter_content=lambda _: [file.getvalue()])
    page.__enter__.return_value = page
    with patch("requests.get", side_effect=[_release("1.1.0"), page]):
        host.check()
        host._install()


def test_a_download_waits_for_the_launcher(host, tmp_path):
    host._busy.acquire()
    _download(host, "1.1.0")
    host._restart.assert_called_once_with()
    folder = tmp_path / "data" / "update"
    assert (folder / "ready").exists()
    assert (folder / "new" / "scripts" / "run.sh").stat().st_mode & 0o100


def test_a_wrong_download_changes_nothing(host, tmp_path):
    host._busy.acquire()
    _download(host, "1.0.5")
    host._restart.assert_not_called()
    assert not (tmp_path / "data" / "update" / "ready").exists()
    assert "Nothing has changed" in host.status()["error"]


@pytest.fixture
def waiting(tmp_path):
    project, data = tmp_path / "project", tmp_path / "data"
    for root, text in ((project, "old"), (data / "update" / "new", "new")):
        (root / "pikaraoke").mkdir(parents=True)
        (root / "pikaraoke" / "app.py").write_text(text)
        (root / "uv.lock").write_text(text)
    (project / "pikaraoke" / "gone.py").write_text("old")
    (project / "my-song.mp4").write_text("mine")
    (data / "update" / "ready").touch()
    return project, data


def test_a_version_is_put_in_place_once(waiting):
    project, data = waiting
    with patch.object(update, "sync"):
        assert update.install(data, project)
        assert not update.install(data, project)
    assert (project / "pikaraoke" / "app.py").read_text() == "new"
    assert (project / "uv.lock").read_text() == "new"
    assert not (project / "pikaraoke" / "gone.py").exists()
    assert (project / "my-song.mp4").read_text() == "mine"


def test_the_old_version_comes_back_if_its_packages_fail(waiting):
    project, data = waiting
    failed = subprocess.CalledProcessError(1, "uv")
    with patch.object(update, "sync", side_effect=[failed, None]):
        assert not update.install(data, project)
    assert (project / "pikaraoke" / "app.py").read_text() == "old"
    assert (project / "pikaraoke" / "gone.py").read_text() == "old"
    assert (project / "uv.lock").read_text() == "old"
    assert "is back" in (data / "update" / "result.json").read_text()
