"""Tests for making karaoke versions: picking a recording, laying out lyrics, running the job."""

import json
import os
import re
import subprocess
import sys
import time
from unittest.mock import patch

import pytest

from pikaraoke.lib import karaoke_maker
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.karaoke_maker import WORDS_TAG, KaraokeMaker, MakerError, match_recordings
from pikaraoke.lib.lyric_video import (
    LyricStyle,
    build_subtitles,
    censored,
    edited_lines,
    pack,
    parse_lrc,
    place_unmatched,
    silence_needed,
    to_lrc,
    unpack,
    unpack_beats,
)
from pikaraoke.lib.youtube_dl import SearchResult

LRC = "[00:10.00] Hello there\n[00:14.50]\n[01:02.25] Second line"


def _video(video_id, title, seconds, views=1000):
    return SearchResult(title, "u", video_id, "Chan", "4:14", seconds, views)


def test_parse_lrc_ends_each_line_where_the_next_begins():
    assert parse_lrc("[ar: Someone]\n" + LRC, 70) == [
        {"start": 10.0, "until": 14.5, "text": "Hello there"},
        {"start": 62.25, "until": 70, "text": "Second line"},
    ]


def test_only_studio_recordings_the_lyrics_fit_are_offered():
    videos = [
        _video("a", "Pop Star (Remastered 2020)", 254),
        _video("b", "Pop Star (Live)", 254),
        _video("c", "Pop Star karaoke", 254),
        _video("d", "Pop Star (2020 Mix)", 262),
        _video("e", "Father and Son", 254),
    ]
    lyrics = [
        {"id": 1, "syncedLyrics": LRC, "duration": 253.0},
        {"id": 2, "syncedLyrics": None, "duration": 254.0},
    ]
    found = match_recordings(videos, lyrics, "Cat Stevens", "Pop Star")
    assert [(c["video_id"], c["lyrics_id"]) for c in found] == [("a", 1)]


# Its own process, because only the import order and patching of the real app deadlock.
_FIND_IN_THE_APP = """
import json, sys
import pikaraoke
from gevent import monkey, sleep
monkey.patch_all()
from pikaraoke.lib import karaoke_maker, youtube_dl
from pikaraoke.lib.events import EventSystem

hit = {"title": "Pop Star", "url": "u", "id": "a", "duration": 254}
youtube_dl.yt_dlp_cmd = [sys.executable, "-c", f"print({json.dumps(hit)!r})"]

def lyrics(*args, **params):
    sleep(0.1)
    return [{"id": 1, "syncedLyrics": "[00:01.00] Hi", "duration": 254.0}]

karaoke_maker._lyrics_get = lyrics
maker = karaoke_maker.KaraokeMaker(lambda: "", EventSystem())
print([choice["video_id"] for choice in maker.find("Cat Stevens", "Pop Star")])
"""


def test_finding_a_recording_does_not_freeze_the_app():
    result = subprocess.run(
        [sys.executable, "-c", _FIND_IN_THE_APP], capture_output=True, text=True, timeout=20
    )
    assert result.stdout.strip() == "['a']", result.stderr


def _shown_text(ass):
    rows = [row for row in ass.splitlines() if row.startswith("Dialogue") and ",Lyric," in row]
    return [re.sub(r"\{[^}]*\}", "", row.split(",,0,0,0,,")[1]) for row in rows]


def _seconds(stamp):
    hours, minutes, seconds = stamp.split(":")
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def _events(ass, style):
    """(shown, gone, height on screen, text) of every event in that style."""
    found = []
    for row in ass.splitlines():
        if row.startswith("Dialogue") and f",{style}," in row:
            head, text = row.split(",,0,0,0,,")
            y = int(re.search(r"pos\(960,(\d+)\)", text)[1])
            shown, gone = (_seconds(t) for t in head.split(",")[1:3])
            found.append((shown, gone, y, re.sub(r"\{[^}]*\}", "", text)))
    return found


def _sung(starts, length=1.9):
    return [
        {
            "start": t,
            "until": t + length,
            "text": f"line{n}",
            "words": [(f"line{n}", t, t + length, 1)],
        }
        for n, t in enumerate(starts)
    ]


def test_the_next_block_is_up_while_the_other_one_is_sung():
    # Back to back lines, where a page that waited for its turn would come too late.
    lines = _sung(range(10, 26, 2))
    rows = _events(build_subtitles(lines, "T", "A"), "Lyric")
    assert [y for _, _, y, _ in rows] == [300, 440, 660, 800] * 2
    for (shown, _, _, _), line in zip(rows, lines):
        assert line["start"] - shown >= 1.5
    # upper block replaced as the lower one starts, and never drawn over itself
    assert rows[4][0] == pytest.approx(14.2)
    assert rows[0][1] <= rows[4][0]


def test_a_countdown_before_the_first_line_and_after_a_long_gap():
    ass = build_subtitles(_sung([10, 12, 30, 32]), "T", "A")
    assert [(t, text) for t, _, _, text in _events(ass, "Count")] == [
        (7, "3"),
        (8, "2"),
        (9, "1"),
        (27, "3"),
        (28, "2"),
        (29, "1"),
    ]


def test_a_song_that_starts_at_once_gets_time_to_get_ready():
    lines = _sung([0.5, 2.5])
    silence = silence_needed(lines)
    assert silence == 5.5
    ass = build_subtitles(unpack(pack(lines, silence), 20), "T", "A")
    assert [t for t, *_ in _events(ass, "Count")] == [3, 4, 5]
    assert _events(ass, "Title")[0][1] == _events(ass, "Lyric")[0][0] == 2
    assert silence_needed(_sung([20])) == 0


def test_long_lines_are_split_and_unsure_words_are_spread_evenly():
    text = "one two three four five six seven eight nine ten"
    line = {"start": 10, "until": 15, "text": text, "words": None}
    shown = _shown_text(build_subtitles([line], "T", "A"))
    assert " ".join(shown) == text
    assert all(len(row) <= 34 for row in shown)


def test_lyrics_cannot_inject_subtitle_commands():
    line = {"start": 10, "until": 12, "text": "{\\b1}hi", "words": None}
    assert "{\\b1}" not in build_subtitles([line], "T", "A")


def test_swearing_gets_stars_on_screen():
    line = {
        "start": 10,
        "until": 14,
        "text": "Holy shit, motherfuckin' FUCK",
        "words": [["Holy", 10, 11, 0.9], ["shit,", 11, 12, 0.9], ["motherfuckin'", 12, 13, 0.9]],
    }
    ass = build_subtitles([line], "Bullshit", "A") + build_subtitles(
        [{**line, "words": None}], "T", "A"
    )
    for shown in ("Holy", "s***,", "motherf***in'", "F***", "Bulls***"):
        assert shown in ass
    assert "shit" not in ass and "uck" not in ass.lower()
    mild = censored("Hell, goddamn it, damned jackass! Hell's asses, dammit")
    assert mild == "H***, godd*** it, d***ed jacka**! H***'s a**es, d*****"
    assert censored("asswipe, two asshats") == "a**wipe, two a**hats"
    assert censored("hello he'll shell bass class assume passes") == (
        "hello he'll shell bass class assume passes"
    )
    innocent = (
        "shiitake shitake pussycat Scunthorpe Dick Dickens cocktail snigger class fagged mishit"
    )
    assert censored(innocent) == innocent


def test_added_silence_moves_the_music_along_with_the_words(tmp_path):
    maker = KaraokeMaker(lambda: str(tmp_path), EventSystem())
    maker._job = {"name": "S", "step": "", "progress": 0}
    commands = []

    def run(command, cwd=None):
        commands.append(command)
        if command[-1].endswith("words.json"):
            with open(command[-1], "w") as f:
                json.dump(_sung([0.5, 2.5]), f)
        if command[-1].endswith("beats.json"):
            with open(command[-1], "w") as f:
                json.dump([0.5, 1.0], f)

    entry = {"syncedLyrics": "[00:00.50] line0\n[00:02.50] line1", "duration": 5}
    with (
        patch.object(karaoke_maker, "_lyrics_get", return_value=entry),
        patch.object(maker, "_execute", side_effect=run),
    ):
        maker._build(str(tmp_path), "A", "S", "x" * 11, 1)
    assert "adelay=5500:all=1" in commands[-1]
    stored = next(arg for arg in commands[-1] if arg.startswith(f"{WORDS_TAG}="))
    lines = unpack(stored.split("=", 1)[1], 20)
    assert unpack_beats(stored.split("=", 1)[1]) == [6, 6.5]
    assert _events(build_subtitles(lines, "T", "A"), "Lyric")[0][0] == 2


def test_the_tuned_voice_model_is_used_only_where_it_is_installed(tmp_path):
    maker = KaraokeMaker(lambda: "", EventSystem())
    with patch.object(karaoke_maker, "get_data_directory", return_value=str(tmp_path)):
        assert "demucs" in maker._voice_command("w", "in.wav", "out.wav")
        (tmp_path / "maker-voice.safetensors").touch()
        assert maker._voice_command("w", "in.wav", "out.wav")[1].endswith("voice.py")


class TestJob:
    @pytest.fixture
    def maker(self, tmp_path):
        events = EventSystem()
        self.added = []
        events.on("song_downloaded", lambda path, _: self.added.append(path))
        maker = KaraokeMaker(lambda: str(tmp_path), events)
        with (
            patch.object(karaoke_maker, "get_data_directory", return_value=str(tmp_path)),
            patch.object(KaraokeMaker, "_python", return_value=sys.executable),
        ):
            yield maker
            maker.cancel()

    def _wait(self, maker, state):
        deadline = time.monotonic() + 8
        while maker.status()["job"]["state"] != state and time.monotonic() < deadline:
            time.sleep(0.05)
        assert maker.status()["job"]["state"] == state, maker.status()

    def test_a_finished_song_joins_the_library(self, maker, tmp_path):
        def build(work, *_):
            open(f"{work}/song.mp4", "w").close()

        with patch.object(maker, "_build", side_effect=build):
            maker.make("Cat Stevens", "Pop/Star", "x" * 11, 1)
            self._wait(maker, "done")
        assert self.added == [str(tmp_path / "Cat Stevens - Pop-Star (BehmKaraoke Version).mp4")]
        with pytest.raises(MakerError, match="already made"):
            maker.make("Cat Stevens", "Pop/Star", "x" * 11, 1)

    def test_progress_and_cancelling(self, maker):
        code = (
            "import sys,time\n"
            "for i in range(100):\n"
            " print(f'{i}%|', file=sys.stderr, flush=True); time.sleep(.05)"
        )

        def build(*_):
            maker._step("Working", 0, 100)
            maker._execute([sys.executable, "-c", code])

        told = []
        maker._events.on("maker_update", told.append)
        with patch.object(maker, "_build", side_effect=build):
            maker.make("A", "B", "x" * 11, 1)
            with pytest.raises(MakerError, match="Another song"):
                maker.make("C", "D", "x" * 11, 1)
            time.sleep(1)
            assert maker.status()["job"]["progress"] > 0
            maker.cancel()
            self._wait(maker, "cancelled")
        assert self.added == []
        # The bar on the other pages lives off these.
        assert told[0]["step"] == "Working" and told[-1]["state"] == "cancelled"
        assert len({job["progress"] for job in told}) > 2

    def test_a_failing_tool_is_reported(self, maker):
        def build(*_):
            maker._step("Removing the voice", 0, 100)
            maker._execute([sys.executable, "-c", "raise SystemExit(3)"])

        with patch.object(maker, "_build", side_effect=build):
            maker.make("A", "B", "x" * 11, 1)
            self._wait(maker, "failed")
        assert "Removing the voice failed" in maker.status()["job"]["error"]


def test_the_host_chooses_how_the_words_look():
    lines = _sung([10])
    style = LyricStyle("#112233", "#abcdef", "Saira", "large")
    row = next(r for r in build_subtitles(lines, "T", "A", style).splitlines() if "Lyric," in r)
    assert row.startswith("Style: Lyric,Saira,108,&H00332211,&H00EFCDAB,")
    # Settings can be edited by hand, and a subtitle file is easy to break.
    broken = LyricStyle("red,1,1", "", "Comic\nSans", "huge")
    assert build_subtitles(lines, "T", "A", broken) == build_subtitles(lines, "T", "A")


def test_words_that_were_not_stored_by_us_are_left_alone():
    assert unpack_beats("") == unpack_beats('{"beats": 3}') == unpack_beats("[1]") == []
    assert unpack("", 10) == unpack("A nice song", 10) == unpack('{"lines": 3}', 10) == []


class TestEditingLyrics:
    BEFORE = [
        {"start": 10.0, "until": 14.0, "text": "one"},
        {"start": 14.0, "until": 18.0, "text": "two"},
        {"start": 18.0, "until": 30.0, "text": "three"},
    ]

    def _edit(self, text, before=None):
        lines = edited_lines(self.BEFORE if before is None else before, text)
        return [(line["text"], line["start"], line["until"]) for line in lines]

    def test_the_same_words_keep_their_times(self):
        assert self._edit("one\n\n two \nthree") == [
            ("one", 10, 14),
            ("two", 14, 18),
            ("three", 18, 30),
        ]

    def test_a_corrected_line_keeps_its_time(self):
        assert self._edit("one\ntoo\nthree")[1] == ("too", 14, 18)

    def test_an_added_line_is_looked_for_around_its_neighbors(self):
        assert self._edit("one\nwhoa\ntwo\nthree")[1] == ("whoa", 10, 14)
        assert self._edit("whoa\none\ntwo\nthree")[0] == ("whoa", 0, 10)
        assert self._edit("one\ntwo\nthree\nwhoa")[3] == ("whoa", 18, 30)

    def test_a_removed_line_leaves_the_others_alone(self):
        assert self._edit("one\nthree") == [("one", 10, 14), ("three", 18, 30)]

    def test_words_without_known_times_have_none(self):
        assert self._edit("la\nla", []) == [("la", None, None)] * 2
        unknown = [{"start": None, "until": None, "text": "one"}]
        assert self._edit("whoa\none", unknown) == [("whoa", None, None), ("one", None, None)]

    def test_unheard_lines_share_the_time_between_their_neighbors(self):
        heard = lambda start: [("x", start, start + 1, 0.9)]
        lines = [
            {"start": 1.0, "until": 5.0, "text": "x", "words": heard(1.0)},
            {"start": 1.0, "until": 9.0, "text": "a", "words": None},
            {"start": 1.0, "until": 9.0, "text": "b", "words": None},
            {"start": 6.0, "until": 9.0, "text": "x", "words": heard(6.0)},
            {"start": 8.0, "until": 9.0, "text": "known", "words": None},
        ]
        place_unmatched(lines, 12.0)
        assert [line["start"] for line in lines] == [1, 2, 4, 6, 8]

    def test_lyrics_survive_being_stored(self):
        lines = _sung([61.5, 70])
        stored = parse_lrc(to_lrc(lines, 2), 100)
        assert [(line["start"], line["until"]) for line in stored] == [(63.5, 72), (72, 100)]
        assert [line["text"] for line in stored] == [line["text"] for line in lines]

    @pytest.mark.parametrize("length, first", [(102.0, 12.0), (80.0, None)])
    def test_published_times_only_count_for_the_same_recording(self, length, first):
        maker = KaraokeMaker(lambda: "", EventSystem())
        found = [{"id": 1, "syncedLyrics": "[00:10.00]one", "duration": 100}]
        with patch.object(karaoke_maker, "_lyrics_get", return_value=found):
            assert maker._published_lyrics("A", "T", length)[0]["start"] == first

    def test_the_new_words_wait_for_the_singer_and_keeps_its_age(self, tmp_path):
        playing = [True]
        maker = KaraokeMaker(lambda: "", EventSystem(), lambda path: playing[0])
        song = tmp_path / "Song (BehmKaraoke Version).mp4"
        song.write_bytes(b"old")
        os.utime(song, (1000, 1000))
        maker._lyrics[str(song)] = self.BEFORE

        def retime(work, *_):
            maker._span = (0, 99)
            with open(f"{work}/song.mp4", "wb") as f:
                f.write(b"new")

        with (
            patch.object(karaoke_maker, "get_data_directory", return_value=str(tmp_path)),
            patch.object(KaraokeMaker, "_python", return_value=sys.executable),
            patch.object(maker, "_retime", side_effect=retime),
        ):
            maker.change_lyrics(str(song), "A", "T", "uno")
            time.sleep(0.5)
            assert song.read_bytes() == b"old"
            playing[0] = False
            deadline = time.monotonic() + 5
            while maker.busy and time.monotonic() < deadline:
                time.sleep(0.05)
        assert maker.status()["job"]["state"] == "done"
        assert song.read_bytes() == b"new" and song.stat().st_mtime == 1000
