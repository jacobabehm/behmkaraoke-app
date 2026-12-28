"""Tests for choosing an artist among MusicBrainz's answers."""

import pytest

from pikaraoke.lib.musicbrainz import pick_artist


def _artist(name, score=100, *aliases):
    return {"name": name, "score": score, "aliases": [{"name": alias} for alias in aliases]}


@pytest.mark.parametrize(
    "name, artists, spelled",
    [
        (
            "Jimi Hendricks",
            [_artist("Jimi Hendrix", 100, "Jimi Hendricks"), _artist("Jimi Hendricks", 85)],
            "Jimi Hendrix",
        ),
        ("Jackson 5", [_artist("The Jackson 5")], "The Jackson 5"),
        ("Salt 'n' Pepa", [_artist("Salt\u2010N\u2010Pepa")], "Salt-N-Pepa"),
        (
            "Jackson 5",
            [
                {
                    "name": "The Jacksons",
                    "score": 100,
                    "aliases": [{"name": "Jackson 5", "type": "Artist name"}],
                }
            ],
            "Jackson 5",
        ),
        ("HARDY", [_artist("Hardy"), _artist("HARDY", 98)], "HARDY"),
        (
            "Paul McCartney & Wings",
            [_artist("Wings", 100, "Paul McCartney & Wings")],
            "Paul McCartney & Wings",
        ),
        ("Nobody", [_artist("Somebody Else")], "Nobody"),
        ("Nobody", [], "Nobody"),
    ],
)
def test_an_artist_is_spelled_right(name, artists, spelled):
    assert pick_artist(name, artists) == spelled
