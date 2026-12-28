"""Tests for the stored names of the library's songs."""

from unittest.mock import MagicMock

import pytest

from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.playback_controller import PlaybackController
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.queue_manager import QueueManager
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.lib.song_names import SongNames


class Library:
    def __init__(self, *names):
        self.db = KaraokeDatabase(":memory:")
        self.songs = SongManager("/songs", self.db, EventSystem())
        self.asked, self.changed = [], []
        self.answers, self.spellings = {}, {}
        self.names = SongNames(self.db, self.songs, self._look_up, self._spell, self.changed.append)
        self.paths = [self.add(name) for name in names]

    def _look_up(self, query):
        self.asked.append(query)
        return self.answers.get(query, [])

    def _spell(self, artist):
        return self.spellings.get(artist, artist)

    def add(self, name):
        path = f"/songs/{name}.mp4"
        self.db.insert_songs([{"file_path": path, "youtube_id": None, "format": "mp4"}])
        self.songs.songs.add(path)
        return path


def test_the_library_shows_which_half_is_the_artist_before_anyone_is_asked():
    library = Library("Johnny Cash - Hurt", "Ring of Fire - Johnny Cash (Karaoke Version)")
    assert library.names.of(library.paths[1]) == ("Ring of Fire", "Johnny Cash")
    assert library.names.of(library.paths[0]) == ("Hurt", "Johnny Cash")
    assert library.names.parts("Jackson - Johnny Cash") == ("Jackson", "Johnny Cash")


def test_a_checked_name_is_stored_and_announced_once():
    library = Library("Adele - Rolling In The Deep")
    (path,) = library.paths
    library.answers["Rolling In The Deep Adele"] = [("Rolling in the Deep", "Adele")]
    assert library.names.check_one(path)
    assert library.names.of(path) == ("Rolling in the Deep", "Adele")
    assert library.changed == [path]
    assert library.names._pending == []


def test_no_answer_leaves_the_song_for_later():
    library = Library("Adele - Hello")
    library.names._lookup = lambda query: None
    assert not library.names.check_one(library.paths[0])
    library.names._read()
    assert library.names._pending == library.paths


def test_what_the_host_typed_stays():
    library = Library("Adele - Hello")
    (path,) = library.paths

    def typed_meanwhile(query):
        library.names.edit(path, " Hi ", "Me")
        return [("Hello", "Adele")]

    library.names._lookup = typed_meanwhile
    library.names.check_one(path)
    assert library.names.of(path) == ("Hi", "Me")


def test_an_artist_is_spelled_as_the_library_spells_them():
    library = Library("The Jackson 5 - ABC", "Jackson 5 - Ben")
    library.names.edit(library.paths[0], "ABC", "The Jackson 5")
    library.answers["Ben Jackson 5"] = [("Ben", "Jackson 5")]
    library.names.check_one(library.paths[1])
    assert library.names.of(library.paths[1]).artist == "The Jackson 5"


def test_separate_acts_are_not_merged():
    library = Library("Jimi Hendrix - Fire", "The Jimi Hendrix Experience - Hey Joe")
    library.names.edit(library.paths[0], "Fire", "Jimi Hendrix")
    library.answers["Hey Joe The Jimi Hendrix Experience"] = [
        ("Hey Joe", "The Jimi Hendrix Experience")
    ]
    library.names.check_one(library.paths[1])
    assert library.names.of(library.paths[1]).artist == "The Jimi Hendrix Experience"


@pytest.mark.parametrize(
    "by, order",
    [("title", ["Africa", "Help!", "The Zoo"]), ("artist", ["Help!", "Africa", "The Zoo"])],
)
def test_the_list_is_in_order(by, order):
    library = Library("The Beatles - Help!", "Toto - Africa", "The Zoo")
    songs = library.names.ordered(library.paths, by)
    assert [library.names.of(path).title for path in songs] == order


def test_letters_and_search_go_by_the_shown_name():
    library = Library("Adele - Hello (Karaoke Version)", "99 Luftballons - Nena")
    hello, balloons = library.paths
    library.names.edit(balloons, "99 Luftballons", "Nena")
    assert library.names.initial(hello, "title") == "h"
    assert library.names.initial(hello, "artist") == "a"
    assert library.names.initial(balloons, "title") == "numeric"
    assert library.names.matching(library.paths, "adele HELLO") == [hello]
    assert library.names.matching(library.paths, "karaoke") == [hello]
    library.names.edit(hello, "Goodbye", "")
    assert library.names.matching(library.paths, "goodbye") == [hello]
    assert library.names.initial(hello, "artist") == ""


def test_a_misspelled_artist_is_asked_about_again():
    library = Library("Jimmie Henderix - Purple Haze")
    (path,) = library.paths
    library.spellings["Jimmie Henderix"] = "Jimi Hendrix"
    library.answers["Purple Haze Jimi Hendrix"] = [("Purple Haze", "Jimi Hendrix")]
    assert library.names.check_one(path)
    assert library.names.of(path) == ("Purple Haze", "Jimi Hendrix")
    assert len(library.asked) == 2


def test_a_busy_artist_lookup_keeps_what_itunes_said_and_is_tried_again():
    library = Library("Ring of Fire - Johny Cash")
    (path,) = library.paths
    library.answers["Johny Cash Ring of Fire"] = [("Ring of Fire", "Johnny Cash")]
    library.names._spell = lambda artist: None
    assert not library.names.check_one(path)
    assert library.names.of(path) == ("Ring of Fire", "Johnny Cash")
    library.names._read()
    assert library.names._pending == [path]
    library.names._spell = str
    assert library.names.check_one(path)
    library.names._read()
    assert library.names._pending == []
    assert len(library.asked) == 1


def test_an_edit_wins_over_a_half_done_check():
    library = Library("Adele - Hello")
    (path,) = library.paths
    library.names._spell = lambda artist: None
    library.names.check_one(path)
    library.names.edit(path, "Hi", "Me")
    assert library.names.of(path) == ("Hi", "Me")


def test_the_lineup_and_the_stage_show_the_stored_name(tmp_path):
    library = Library("Adele - Hello (Karaoke Version)")
    (path,) = library.paths
    library.songs.get_name = lambda song: str(library.names.of(song))
    preferences = PreferenceManager(str(tmp_path / "config.ini"))
    show = library.songs.display_name_from_path
    line = QueueManager(preferences, EventSystem(), filename_from_path=show)
    line.enqueue(path, "Sam")
    assert line.queue[0]["title"] == "Adele - Hello"

    video = tmp_path / "Adele - Hello (Karaoke Version).mp4"
    video.write_bytes(b"x")
    events = EventSystem()
    stage = PlaybackController(preferences, events, show)
    events.on("playback_started", stage.start_song)
    stage.stream_manager = MagicMock()
    assert stage.play_file(str(video), "Sam").success
    assert stage.now_playing == "Adele - Hello"
