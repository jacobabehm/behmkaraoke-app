"""Tests for spotting YouTube videos that show no lyrics."""

from unittest.mock import patch

import pytest

from pikaraoke.lib import lyric_check


@pytest.fixture
def words():
    """Words per still, by video. A missing video cannot be fetched."""
    found = {}

    def read(video_id, number):
        if video_id not in found:
            raise OSError("offline")
        return found[video_id][number - 1]

    lyric_check._answers.clear()
    with (
        patch.object(lyric_check, "_words_in_still", side_effect=read) as reader,
        patch.object(lyric_check, "find_tool", return_value="/usr/bin/tesseract"),
    ):
        found["reader"] = reader
        yield found


def test_only_videos_without_words_in_any_still_are_named(words):
    words.update(sung=[0, 9, 4], late=[0, 0, 6], video=[0, 1, 1])
    titles = dict.fromkeys(["sung", "late", "video", "unreachable"], "Song")
    assert lyric_check.without_lyrics(titles) == {"video"}


def test_an_answer_is_remembered_but_a_failure_is_not(words):
    words["video"] = [0, 0, 0]
    titles = {"video": "Song", "flaky": "Song"}
    assert lyric_check.without_lyrics(titles) == {"video"}
    words["reader"].reset_mock()
    words["flaky"] = [0, 0, 0]
    assert lyric_check.without_lyrics(titles) == {"video", "flaky"}
    assert {call.args[0] for call in words["reader"].call_args_list} == {"flaky"}


def test_titles_in_another_alphabet_are_not_judged(words):
    words.update(ru=[0, 0, 0], fr=[0, 0, 0])
    assert lyric_check.without_lyrics({"ru": "Кино - Группа крови", "fr": "Édith Piaf"}) == {"fr"}


def test_nothing_is_named_without_the_reader(words):
    words["video"] = [0, 0, 0]
    with patch.object(lyric_check, "find_tool", return_value=None):
        assert lyric_check.without_lyrics({"video": "Song"}) == set()
