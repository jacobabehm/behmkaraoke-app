"""Tests for ordering YouTube results, using figures from real searches."""

from pikaraoke.lib.search_ranking import rank
from pikaraoke.lib.youtube_dl import SearchResult


def _r(title, channel, views, verified=False, seconds=240):
    return SearchResult(title, "u", title, channel, "4:00", seconds, views, verified)


SING_KING = _r("System Of A Down - Aerials (Karaoke Version)", "Sing King", 851439, True)
ACOUSTIC = _r("Aerials - System Of A Down (Acoustic Karaoke)", "ComboJam", 142985)
OFFICIAL = _r("System Of A Down - Aerials (Official HD Video)", "System Of A Down", 606079453, True)
OTHER_SONG = _r("System Of A Down - Toxicity (Karaoke Version)", "Sing King", 999553, True)
OBSCURE = _r("Aerials - System Of A Down Karaoke", "ORIKARAOX", 79)
SHORT = _r("System Of A Down - Aerials karaoke", "Clips", 900000, seconds=30)
ALL = [OBSCURE, OTHER_SONG, OFFICIAL, ACOUSTIC, SHORT, SING_KING]


def test_popular_verified_karaoke_comes_first():
    assert rank(ALL, "aerials system of a down", True)[0] is SING_KING


def test_other_songs_and_originals_fall_below_real_matches():
    order = rank(ALL, "aerials system of a down", True)
    assert order.index(OBSCURE) < order.index(OTHER_SONG)
    assert order.index(ACOUSTIC) < order.index(OFFICIAL)


def test_the_original_wins_when_karaoke_was_not_asked_for():
    assert rank(ALL, "aerials system of a down", False)[0] is OFFICIAL


def test_a_requested_variant_is_not_marked_down():
    assert rank([ACOUSTIC, OBSCURE], "aerials acoustic", True)[0] is ACOUSTIC
    assert rank([SING_KING, ACOUSTIC], "aerials", True)[0] is SING_KING


def test_limit():
    assert len(rank(ALL, "aerials", True, limit=2)) == 2
