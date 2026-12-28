"""Tests for reading a title and an artist out of file names and iTunes answers."""

import pytest

from pikaraoke.lib.song_display import Guess, check, read_name, sort_key


@pytest.mark.parametrize(
    "name, parts",
    [
        ("Adele - Someone Like You (Karaoke Version)", ("Someone Like You", "Adele")),
        ("It's Tricky - Run-DMC _ Karaoke Version _ KaraFun", ("It's Tricky", "Run-DMC")),
        ("Jim Croce - Rapid Roy - Karaoke Version from Zoom Karaoke", ("Rapid Roy", "Jim Croce")),
        ("Get Rhythm karaoke in the style of Johnny Cash", ("Get Rhythm", "Johnny Cash")),
        (
            "Hands To Yourself (Made Popular By The Georgia Satellites) [Karaoke Version]",
            ("Hands To Yourself", "The Georgia Satellites"),
        ),
        ("Queen - Bohemian Rhapsody (BehmKaraoke Version)", ("Bohemian Rhapsody", "Queen")),
        ("Karaoke - Hypnotize - System Of a Down  \U0001f3a4", ("System Of a Down", "Hypnotize")),
        (
            "The Cars \u2022 Just What I Needed (CC Karaoke _ Instrumental)",
            ("Just What I Needed", "The Cars"),
        ),
        ("I Can Show You The World duet - KARAOKE", ("I Can Show You The World", "")),
        ("Karaoke", ("Karaoke", "")),
        ("Happy Birthday", ("Happy Birthday", "")),
        ("", ("", "")),
    ],
)
def test_file_names_are_read(name, parts):
    assert read_name(name)[:2] == parts


@pytest.mark.parametrize(
    "guess, results, found",
    [
        # The two halves were the wrong way round.
        (
            ("Johnny Cash", "Ring of Fire"),
            [("Ring of Fire", "Johnny Cash")],
            ("Ring of Fire", "Johnny Cash", True),
        ),
        # A misspelled artist, found by the title.
        (
            ("Purple Haze", "Jimi Hendricks"),
            [("Purple Haze", "The Jimi Hendrix Experience")],
            ("Purple Haze", "The Jimi Hendrix Experience", True),
        ),
        # What names a release is not part of the title, and what belongs to it is.
        (
            ("Let It Be", "Beatles"),
            [("Let It Be (Remastered 2009)", "The Beatles")],
            ("Let It Be", "The Beatles", True),
        ),
        (
            ("(I've Had) The Time of My Life", "Bill Medley"),
            [("(I've Had) The Time of My Life", "Bill Medley & Jennifer Warnes")],
            ("(I've Had) The Time of My Life", "Bill Medley", True),
        ),
        (
            ("A Thousand Years", "Christina Perri"),
            [("a thousand years", "Christina Perri")],
            ("A Thousand Years", "Christina Perri", True),
        ),
        # A cover is not the song by this artist.
        (
            ("Jump", "Kris Kross"),
            [("Jump", "Karaoke Hits"), ("Jump", "Van Halen")],
            ("Jump", "Kris Kross", False),
        ),
        (("Jump", "Kris Kross"), [], ("Jump", "Kris Kross", False)),
        # Without an artist, only one that stands out is taken.
        (("Hallelujah", ""), [("Hallelujah", "A"), ("Hallelujah", "B")], ("Hallelujah", "", False)),
        (("Wonderwall", ""), [("Wonderwall", "Oasis")] * 3, ("Wonderwall", "Oasis", False)),
    ],
)
def test_itunes_settles_a_guess(guess, results, found):
    assert check(Guess(*guess, False), results) == found


def test_the_is_ignored_in_the_alphabet():
    assert sort_key("The Beatles") == "beatles"
    assert sort_key("(I've Had) The Time") == "i've had) the time"
    assert sort_key("\u00c9lan") == "elan"
    assert sort_key("The The") == "the"
