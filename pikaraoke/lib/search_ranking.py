"""Orders YouTube results so the version people want to sing comes first."""

import math
import re

from pikaraoke.lib.duplicates import core_words
from pikaraoke.lib.metadata_parser import remove_accents
from pikaraoke.lib.youtube_dl import SearchResult

_KARAOKE = re.compile(r"karaoke|instrumental|sing.?along|backing track|minus one", re.IGNORECASE)
# Recordings that surprise a singer who did not ask for them.
_VARIANTS = frozenset(
    "acoustic cover duet edit fast female higher key live lower male medley orchestra part piano"
    " remix short slow slowed sped unplugged".split()
)
_SONG_SECONDS = range(75, 721)
_LYRICS = re.compile(r"karaoke|lyric|sing.?along|letra|paroles", re.IGNORECASE)
_MIDI = re.compile(r"\bmidi\b|midifiles?\b", re.IGNORECASE)


def _words(text: str) -> set[str]:
    return set(re.findall(r"[^\W_]+", remove_accents(text).lower()))


def promises_lyrics(result: SearchResult) -> bool:
    """Whether the uploader says there are words to sing along to."""
    return bool(_LYRICS.search(f"{result.title} {result.channel}"))


def is_audio_only(result: SearchResult) -> bool:
    """Whether YouTube made the video itself, from an album cover and a sound file.

    The words on the cover pass for lyrics, and "karaoke" in the title means the sound.
    """
    return result.channel.endswith(" - Topic")


def is_midi(result: SearchResult) -> bool:
    """Whether the uploader calls it a MIDI version. Most who make them do not say so."""
    return bool(_MIDI.search(f"{result.title} {result.channel}"))


def _score(result: SearchResult, position: int, query: str, want_karaoke: bool) -> float:
    title = _words(result.title)
    wanted = core_words(query)
    # YouTube's own order is the best single judge of relevance, so it sets the base
    # and the rest adjusts it. Views are logarithmic: 10x the views is worth 3 places.
    score = -0.2 * position + 0.6 * math.log10(result.views + 1)
    if result.verified:
        score += 0.8
    if wanted:
        found = core_words(f"{result.title} {result.channel}")
        # A missing word usually means a different song, which no view count makes up for.
        score += 10 * len(wanted & found) / len(wanted)
    if want_karaoke and _KARAOKE.search(f"{result.title} {result.channel}"):
        score += 8
    if (title & _VARIANTS) - _words(query):
        score -= 2
    if result.seconds and result.seconds not in _SONG_SECONDS:
        score -= 3
    return score


def rank(
    results: list[SearchResult], query: str, want_karaoke: bool, limit: int = 12
) -> list[SearchResult]:
    """The best `limit` results, best first."""
    scored = [
        (_score(result, position, query, want_karaoke), -position, result)
        for position, result in enumerate(results)
    ]
    scored.sort(key=lambda entry: entry[:2], reverse=True)
    return [result for _, _, result in scored[:limit]]
