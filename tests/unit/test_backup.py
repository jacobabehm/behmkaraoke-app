"""Tests for moving a library's lists, settings and own songs to another computer."""

import io
import json
import zipfile
from types import SimpleNamespace

from unittest.mock import MagicMock

import pytest

from pikaraoke.lib.backup import Backup, BackupError
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.favorites import Favorites
from pikaraoke.lib.guide_vocal import GuideVocals
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.play_history_manager import PlayHistoryManager
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.lib.visuals import Visuals

TUBE = "Adele - Hello---abcdefghijk.mp4"
OWN = "Queen - Mine (BehmKaraoke Version).mp4"


class Computer:
    def __init__(self, folder):
        self.songs_dir = folder / "songs"
        self.songs_dir.mkdir(parents=True)
        self.db = KaraokeDatabase(str(folder / "k.db"))
        self.preferences = PreferenceManager(str(folder / "config.ini"))
        self.songs = SongManager(str(self.songs_dir), self.db, EventSystem())
        self.favorites = Favorites(self.db)
        self.guides = GuideVocals(self.db)
        self.visuals = Visuals(self.db, MagicMock())
        self.history = PlayHistoryManager(db=self.db, events=EventSystem())
        self.queued = []
        downloads = SimpleNamespace(
            waiting_ids=set, queue_download=lambda url, title, quiet: self.queued.append(url[-11:])
        )
        self.backup = Backup(self.db, self.preferences, self.songs, downloads, str(self.songs_dir))

    def add(self, name):
        path = self.songs_dir / name
        path.write_bytes(name.encode())
        self.songs.register_download(str(path))
        return str(path)

    def count(self, table):
        return self.db.query(f"SELECT COUNT(*) AS n FROM {table}")[0]["n"]


@pytest.fixture
def old(tmp_path):
    computer = Computer(tmp_path / "old")
    tube, own = computer.add(TUBE), computer.add(OWN)
    for singer, song, key in (("Sam", tube, -2), ("Lee", own, 0)):
        computer.favorites.set(singer, song, True)
        computer.favorites.save_key(singer, song, key)
    computer.guides.save(own, 40)
    computer.visuals.choose(own, "storm")
    computer.preferences.set("splash_delay", 5)
    computer.preferences.set("password_hash", "hush", section="SECRETS")
    song_id, video = computer.db.get_song_identity(tube)
    computer.history.record_play(song_id, video, "Sam", "Adele - Hello")
    return computer


def _packed(computer):
    file = io.BytesIO()
    computer.backup.write(file, computer.backup.contents(), computer.backup.own_files())
    return file


def _restore(computer, file):
    contents = computer.backup.read(file)
    for path in computer.backup.unpack_songs(file):
        computer.songs.register_download(path)
    return computer.backup.restore(contents)


def test_a_new_computer_gets_everything_back(old, tmp_path):
    new = Computer(tmp_path / "new")
    assert _restore(new, _packed(old)) == {"singers": 2, "favorites": 2, "downloads": 1}
    own = str(new.songs_dir / OWN)
    assert (new.songs_dir / OWN).read_bytes() == OWN.encode()
    assert new.favorites.keys_for("lee") == {own: 0}
    assert new.guides.level(own) == 40
    assert new.visuals.choice(own) == "storm"
    assert new.preferences.get_or_default("splash_delay") == 5
    assert new.count("plays") == 1
    # The other favorite waits for its song, which may get another name this time.
    assert new.queued == ["abcdefghijk"]
    assert new.favorites.keys_for("Sam") == {}
    tube = new.add("Hello (Karaoke)---abcdefghijk.mp4")
    new.backup.attach_waiting()
    assert new.favorites.keys_for("Sam") == {tube: -2}


def test_restoring_twice_or_over_an_existing_library_changes_nothing(old):
    tube = str(old.songs_dir / TUBE)
    file = _packed(old)
    old.favorites.save_key("Sam", tube, 3)
    old.preferences.set("splash_delay", 1)
    for _ in range(2):
        assert _restore(old, file)["downloads"] == 0
    assert old.favorites.keys_for("Sam") == {tube: 3}
    assert old.preferences.get_or_default("splash_delay") == 1
    assert (old.count("plays"), old.count("sessions"), old.count("favorites")) == (1, 1, 2)


def test_secrets_and_downloadable_songs_stay_out(old):
    file = _packed(old)
    assert b"hush" not in file.getvalue()
    with zipfile.ZipFile(file) as archive:
        assert archive.namelist() == ["backup.json", f"songs/{OWN}"]


def test_a_backup_cannot_write_outside_the_song_folder(old, tmp_path):
    file = io.BytesIO()
    with zipfile.ZipFile(file, "w") as archive:
        archive.writestr("songs/../../evil.mp4", b"x")
        archive.writestr("songs/evil.exe", b"x")
    old.backup.unpack_songs(file)
    assert not (tmp_path / "evil.mp4").exists() and not (tmp_path / "old/evil.mp4").exists()
    assert not list(tmp_path.rglob("*.exe"))


@pytest.mark.parametrize(
    "contents, reason",
    [
        (None, "isn't"),
        ({"format": "other"}, "isn't"),
        ({"format": "behmkaraoke-backup", "version": 9}, "newer"),
    ],
)
def test_other_files_are_refused(old, contents, reason):
    file = io.BytesIO(b"no zip")
    if contents:
        file = io.BytesIO()
        with zipfile.ZipFile(file, "w") as archive:
            archive.writestr("backup.json", json.dumps(contents))
    with pytest.raises(BackupError, match=reason):
        old.backup.read(file)


def test_a_damaged_list_says_so(old):
    with pytest.raises(BackupError, match="damaged"):
        old.backup.restore({"settings": {}, "sessions": [{}], "plays": []})


def test_song_names_come_along_and_typed_ones_win(old, tmp_path):
    def named(computer, title, status):
        computer.db.execute(
            "UPDATE songs SET title = ?, artist = 'A', metadata_status = ?", (title, status)
        )

    def titles(computer):
        return {row["title"] for row in computer.db.query("SELECT title FROM songs")}

    named(old, "Typed", "edited")
    file = _packed(old)
    new = Computer(tmp_path / "new")
    _restore(new, file)
    new.add("Hello (Karaoke)---abcdefghijk.mp4")
    new.backup.attach_waiting()
    assert titles(new) == {"Typed"}
    named(new, "Typed here", "edited")
    _restore(new, file)
    assert titles(new) == {"Typed here"}
    named(new, "From iTunes", "checked")
    _restore(new, file)
    assert titles(new) == {"Typed"}
