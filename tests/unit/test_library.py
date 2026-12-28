"""Tests for the host's Library page: copies, replacing and deleting."""

import os
import threading
from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.favorites import Favorites
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.library import Library
from pikaraoke.lib.play_history_manager import PlayHistoryManager
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.lib.song_names import SongNames
from pikaraoke.routes.library import library_bp

from ..conftest import make_route_app


class Home:
    """A real library on disk, without the rest of the app."""

    def __init__(self, folder):
        self.folder, self.in_use = folder, set()
        self.db, events = KaraokeDatabase(":memory:"), EventSystem()
        self.songs = SongManager(str(folder), self.db, events)
        self.names = SongNames(self.db, self.songs, lambda q: [], str, lambda path: None)
        self.favorites = Favorites(self.db)
        self.history = PlayHistoryManager(self.db, events)
        self.library = Library(
            self.db, self.songs, self.names, self.in_use.__contains__, threading.Lock()
        )

    def add(self, name, video=None, title=None, artist="", size=1):
        path = str(self.folder / f"{name}{f'---{video}' if video else ''}.mp4")
        with open(path, "wb") as f:
            f.write(b"x" * size)
        self.songs.register_download(path)
        if title:
            self.names.edit(path, title, artist)
        return path

    def sing(self, path):
        song_id, video = self.db.get_song_identity(path)
        self.db.execute(
            "INSERT INTO sessions (uuid) SELECT 'u' WHERE NOT EXISTS (SELECT 1 FROM sessions)"
        )
        self.db.execute(
            "INSERT INTO plays (session_id, song_id, youtube_id, song_title, performer, completed)"
            " VALUES ((SELECT MIN(id) FROM sessions), ?, ?, 't', 'Sam', 1)",
            (song_id, video),
        )

    def facts(self, path):
        return next(song for song in self.library.songs() if song["path"] == path)


@pytest.fixture
def home(tmp_path):
    return Home(tmp_path)


def test_the_list_knows_what_the_host_sorts_and_filters_by(home):
    path = home.add("Adele - Hello (BehmKaraoke Version)", size=5)
    home.sing(path)
    home.sing(path)
    home.favorites.set("Sam", path, True)
    facts = home.facts(path)
    assert (facts["title"], facts["artist"], facts["size"]) == ("Hello", "Adele", 5)
    assert (facts["sung"], facts["favorites"], facts["homemade"]) == (2, 1, True)
    assert facts["favorite_of"] == ["Sam"]
    assert facts["last_sung"] and facts["recognized"] and not facts["being_replaced"]


def test_a_song_downloaded_again_was_still_sung(home):
    path = home.add("Adele - Hello", "a" * 11)
    home.sing(path)
    home.library.delete([path])
    assert home.facts(home.add("Adele - Hello", "a" * 11))["sung"] == 1


def test_copies_share_a_title_and_an_artist(home):
    one = home.add("1", title="Hurt", artist="Johnny Cash")
    two = home.add("2", title="Hurt (Live)", artist="johnny cash")
    unsure = home.add("3", title="Landslide")
    known = home.add("4", title="Landslide", artist="Fleetwood Mac")
    home.add("5", title="Hurt", artist="Christina Aguilera")
    assert [set(group) for group in home.library.copies()] == [{one, two}, {unsure, known}]


def test_copies_that_are_both_wanted_are_not_shown_again(home):
    paths = [home.add(str(n), title="Hurt", artist="Johnny Cash") for n in range(3)]
    home.library.keep_all(paths[:2])
    # The third is still like either of them.
    assert [len(group) for group in home.library.copies()] == [3]
    home.library.keep_all(paths)
    assert home.library.copies() == []


def test_a_new_version_inherits_everything(home):
    old = home.add("old", "a" * 11, "Hurt", "Johnny Cash")
    new = home.add("some upload", "b" * 11)
    home.favorites.set("Sam", old, True)
    home.favorites.save_key("Sam", old, -2)
    home.favorites.set("Lee", old, True)
    home.favorites.set("Lee", new, True)
    home.favorites.save_key("Lee", new, 3)
    home.sing(old)
    assert home.library.replace(old, new)
    assert not os.path.exists(old) and old not in home.songs.songs
    assert home.favorites.keys_for("Sam") == {new: -2}
    assert home.favorites.keys_for("Lee") == {new: 3}
    assert home.names.of(new) == ("Hurt", "Johnny Cash")
    assert home.facts(new)["sung"] == 1


def test_a_song_in_use_is_neither_replaced_nor_deleted(home):
    old, new = home.add("old", title="Hurt"), home.add("new", title="Hurt")
    home.in_use.add(old)
    assert not home.library.replace(old, new)
    assert home.library.delete([old, new, "/elsewhere.mp4"]) == ([new], [old])
    assert os.path.exists(old)


def test_a_song_waits_for_its_new_video_and_for_the_singer(home):
    old = home.add("old", "a" * 11, "Hurt")
    assert not home.library.replace_with(old, "b" * 11)
    assert home.facts(old)["being_replaced"]
    assert not home.library.finish_replacing()
    home.in_use.add(old)
    new = home.add("new", "b" * 11)
    assert not home.library.finish_replacing()
    home.in_use.clear()
    assert home.library.finish_replacing()
    assert [song["path"] for song in home.library.songs()] == [new]


def test_a_homemade_version_takes_over_when_it_is_done(home):
    old = home.add("old", "a" * 11, "Hurt", "Johnny Cash")
    home.favorites.set("Sam", old, True)
    new = home.add("Johnny Cash - Hurt (BehmKaraoke Version)")
    assert home.library.replace_with(old, new)
    assert list(home.favorites.keys_for("Sam")) == [new]
    assert not home.library.replace_with(old, new)  # gone already


def test_a_replacement_can_be_called_off(home):
    old = home.add("old", "a" * 11, "Hurt")
    home.library.replace_with(old, "b" * 11)
    home.library.keep_after_all(old)
    home.add("new", "b" * 11)
    assert not home.library.finish_replacing() and os.path.exists(old)


class TestRoutes:
    @pytest.fixture
    def k(self, home):
        k = MagicMock(song_manager=home.songs, song_names=home.names, library=home.library)
        k.db = home.db
        k.preferences.get_or_default.return_value = 0
        k.download_manager.waiting_ids.return_value = set()
        with patch("pikaraoke.routes.library.get_karaoke_instance", return_value=k):
            yield k

    @pytest.fixture
    def client(self, k):
        with patch("pikaraoke.routes.library.is_admin", return_value=True):
            yield make_route_app(library_bp, []).test_client()

    def test_guests_get_nothing(self, home, k):
        path = home.add("Hurt")
        client = make_route_app(library_bp, []).test_client()
        with patch("pikaraoke.routes.library.is_admin", return_value=False):
            assert client.get("/library").status_code == 302
            assert client.get("/library/songs").status_code == 403
            assert client.get("/library/play", query_string={"song": path}).status_code == 403
            assert client.post("/library/delete", json={"songs": [path]}).status_code == 403
            assert client.post("/library/limit", json={"gb": 1}).status_code == 403
        assert os.path.exists(path)

    def test_only_songs_can_be_played(self, home, client, tmp_path):
        path = home.add("Hurt", size=10)
        part = client.get(
            "/library/play", query_string={"song": path}, headers={"Range": "bytes=2-4"}
        )
        assert (part.status_code, part.data) == (206, b"xxx")
        secret = tmp_path / "config.ini"
        secret.write_text("x")
        assert client.get("/library/play", query_string={"song": str(secret)}).status_code == 404

    def test_a_new_favorite_survives_an_approved_cleanup(self, home, client):
        loved, plain = home.add("loved"), home.add("plain")
        home.favorites.set("Sam", loved, True)
        form = {"songs": [loved, plain], "to_save_space": True}
        answer = client.post("/library/delete", json=form).json
        assert (answer["deleted"], answer["spared"]) == (1, 1)
        assert os.path.exists(loved) and not os.path.exists(plain)

    def test_a_limit_deletes_nothing_by_itself(self, home, client, k):
        path = home.add("Hurt", size=10)
        k.preferences.set.return_value = (True, "")
        assert client.post("/library/limit", json={"gb": 0.5}).status_code == 200
        k.preferences.set.assert_called_once_with("library_limit_gb", "0.5")
        assert client.post("/library/limit", json={"gb": -1}).status_code == 422
        assert os.path.exists(path)

    def test_keeping_one_copy_reports_what_stayed(self, home, client):
        paths = [home.add(str(n), title="Hurt") for n in range(3)]
        home.in_use.add(paths[1])
        answer = client.post("/library/copies/keep-one", json={"songs": paths, "keep": paths[0]})
        assert answer.json["in_use"] == 1
        assert [os.path.exists(path) for path in paths] == [True, True, False]

    def test_a_version_we_do_not_have_is_downloaded_once(self, home, client, k):
        path = home.add("old", "a" * 11, "Hurt")
        form = {"song": path, "video_id": "b" * 11, "title": "Hurt"}
        assert client.post("/library/replace", json=form).json["done"] is False
        k.download_manager.waiting_ids.return_value = {"b" * 11}
        client.post("/library/replace", json=form)
        assert k.download_manager.queue_download.call_count == 1
        same = client.post("/library/replace", json={**form, "video_id": "a" * 11})
        assert same.status_code == 409

    def test_a_version_we_have_takes_over_at_once(self, home, client, k):
        old, new = home.add("old", "a" * 11, "Hurt"), home.add("new", "b" * 11)
        form = {"song": old, "video_id": "b" * 11, "title": "Hurt"}
        assert client.post("/library/replace", json=form).json["done"] is True
        assert os.path.exists(new) and not os.path.exists(old)
        k.download_manager.queue_download.assert_not_called()

    def test_only_homemade_songs_have_lyrics_to_edit(self, home, client, k):
        path = home.add("Hurt")
        assert client.get("/library/lyrics", query_string={"song": path}).status_code == 302
        form = {"song": path, "lyrics": "la la"}
        assert client.post("/library/lyrics", json=form).status_code == 404
        k.maker.change_lyrics.assert_not_called()


class TestSpaceLimit:
    def used(self, home, name, day, **kwargs):
        path = home.add(name, **kwargs)
        os.utime(path, (day * 86400, day * 86400))
        return path

    def test_the_longest_unused_goes_first(self, home):
        sung = self.used(home, "sung", 1)
        new = self.used(home, "new", 20)
        old = self.used(home, "old", 10)
        home.sing(sung)  # today, so its age no longer counts
        assert home.library.expendable(home.library.songs()) == [old, new, sung]

    def test_favorites_homemade_and_songs_in_use_stay(self, home):
        loved, queued, coming = (home.add(name) for name in ("loved", "queued", "coming"))
        home.add("Adele - Hello (BehmKaraoke Version)")
        plain = home.add("plain")
        home.favorites.set("Sam", loved, True)
        home.in_use.add(queued)
        home.library.replace_with(coming, "b" * 11)
        assert home.library.expendable(home.library.songs()) == [plain]

    def test_the_size_skips_files_that_are_gone(self, home):
        home.add("one", size=5)
        os.remove(home.add("two", size=7))
        assert home.library.size() == 5

    def test_over_the_limit_and_no_limit(self, home):
        home.add("A - B", size=2000)
        assert home.library.is_over(0.000001)
        assert not home.library.is_over(0.00001)
        assert not home.library.is_over(0)
