"""Tests for showing a file name as a title and an artist."""

import pytest

from pikaraoke.lib.song_display import SongNames


@pytest.mark.parametrize(
    "name, parts",
    [
        ("Adele - Someone Like You (Karaoke Version)", ("Someone Like You", "Adele")),
        ("It's Tricky - Run-DMC _ Karaoke Version _ KaraFun", ("It's Tricky", "Run-DMC")),
        (
            "Jim Croce - Rapid Roy - Karaoke Version from Zoom Karaoke",
            ("Rapid Roy", "Jim Croce"),
        ),
        ("Get Rhythm karaoke in the style of Johnny Cash", ("Get Rhythm", "")),
        (
            "Hands To Yourself (Made Popular By The Georgia Satellites) [Karaoke Version]",
            ("Hands To Yourself", "The Georgia Satellites"),
        ),
        ("Karaoke", ("Karaoke", "")),
        ("Happy Birthday", ("Happy Birthday", "")),
        ("", ("", "")),
    ],
)
def test_names_are_split(name, parts):
    assert SongNames(lambda: [], lambda: 1).parts(name) == parts


def test_the_library_shows_which_half_is_the_artist():
    names = [
        "Johnny Cash - Hurt",
        "Johnny Cash - Jackson",
        "Ring of Fire - Johnny Cash (Karaoke Version)",
    ]
    assert SongNames(lambda: names, lambda: 1).parts(names[2]) == ("Ring of Fire", "Johnny Cash")


def test_the_whole_library_is_only_read_again_when_it_changed():
    names, version, reads = ["Johnny Cash - Hurt", "Ring of Fire - Johnny Cash"], [1], []
    song_names = SongNames(lambda: reads.append(1) or names, lambda: version[0])
    for _ in range(100):
        song_names.parts("Abba - Waterloo")
    assert len(reads) == 1
    names[1:] = ["Johnny Cash - Ring of Fire"]
    version[0] = 2
    assert song_names.parts("Ring of Fire - Johnny Cash") == ("Ring of Fire", "Johnny Cash")
    assert len(reads) == 2
