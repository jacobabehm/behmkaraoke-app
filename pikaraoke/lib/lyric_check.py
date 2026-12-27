"""Finds YouTube videos that show no lyrics, by reading the stills YouTube makes of them.

YouTube keeps three small stills from different points of every video. A karaoke video
nearly always has words in one of them; a backing track or a music video has none.
"""

import logging
import os
import re
import subprocess

import gevent
from gevent.lock import BoundedSemaphore

from pikaraoke.lib.spare_time import find_tool, spare_time_options, spare_time_prefix

# Titles and logos cluster at the ends, so the middle one settles most videos alone.
_STILLS = (2, 3, 1)
# One stray "word" is usually the reader seeing letters in a picture.
_WORDS_NEEDED = 2
_WORD = re.compile(r"\b[A-Za-z']{3,}\b")
_LAST_LATIN_LETTER = 0x24F
_WAIT_SECONDS = 4.0
_NETWORK_TIMEOUT = 5
_READ_TIMEOUT = 10

# Several phones may be searching while somebody sings.
_readers = BoundedSemaphore(6)
_answers: dict[str, bool] = {}


def _reader() -> str | None:
    return find_tool("tesseract", "Tesseract-OCR")


def _words_in_still(video_id: str, number: int) -> int:
    # Imported late: loading it before gevent patches ssl breaks every HTTPS call.
    import requests

    response = requests.get(
        f"https://i.ytimg.com/vi/{video_id}/hq{number}.jpg", timeout=_NETWORK_TIMEOUT
    )
    response.raise_for_status()
    read = subprocess.run(
        [*spare_time_prefix(), _reader(), "stdin", "stdout", "--psm", "11", "--dpi", "150"],
        input=response.content,
        capture_output=True,
        check=True,
        timeout=_READ_TIMEOUT,
        env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        **spare_time_options(),
    )
    return len(_WORD.findall(read.stdout.decode("utf-8", "ignore")))


def _check(video_id: str) -> None:
    import requests

    with _readers:
        if video_id in _answers:
            return
        try:
            _answers[video_id] = any(
                _words_in_still(video_id, number) >= _WORDS_NEEDED for number in _STILLS
            )
        except (requests.RequestException, OSError, subprocess.SubprocessError) as e:
            # Not an answer: the video stays in the list and is tried again next time.
            logging.warning(f"Could not check {video_id} for lyrics: {e}")


def without_lyrics(titles: dict[str, str]) -> set[str]:
    """The video ids, out of `titles` by id, that show no words.

    A video that cannot be judged in time counts as having them. So does one with a
    title in another alphabet, since the reader only knows ours.
    """
    if not _reader():
        return set()
    judged = [
        video_id
        for video_id, title in titles.items()
        if not any(c.isalpha() and ord(c) > _LAST_LATIN_LETTER for c in title)
    ]
    checks = [gevent.spawn(_check, video_id) for video_id in judged if video_id not in _answers]
    # Late ones carry on, so the same search is complete the next time.
    gevent.joinall(checks, timeout=_WAIT_SECONDS)
    return {video_id for video_id in judged if _answers.get(video_id) is False}
