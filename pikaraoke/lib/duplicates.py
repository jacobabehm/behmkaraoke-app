"""Spots a YouTube result that is probably a song the library already has."""

import re
from collections.abc import Callable, Iterable

from pikaraoke.lib.metadata_parser import remove_accents

# Words karaoke uploaders add around the artist and title. Words that mark a
# different recording (live, acoustic, duet) stay out, though a match on the
# remaining words still counts: the warning is a question, never a block.
_NOISE = frozenset(
    "a an and as at audio backing behmkaraoke by cc cover demo famous for from ft feat featuring full hd hq in"
    " instrumental karafun karaoke king lyric lyrics made minus music of official on original party"
    " sing singalong song songs style track the to tyme version video vocal vocals voice with"
    " without zoom 4k 1080p 720p".split()
)
# One shared word ("Hello") says too little to call two titles the same song.
_MIN_WORDS = 2


def core_words(title: str) -> frozenset[str]:
    """The words of a title that identify the song, without karaoke boilerplate."""
    text = remove_accents(title).lower().replace("'", "").replace("\u2019", "")
    return frozenset(re.findall(r"[^\W_]+", text)) - _NOISE


class DuplicateFinder:
    """Compares titles against the library by the words that identify a song."""

    def __init__(self, songs: Iterable[str], display_name: Callable[[str], str]) -> None:
        self._library = [
            (words, path)
            for path in songs
            if len(words := core_words(display_name(path))) >= _MIN_WORDS
        ]

    def find(self, title: str) -> str | None:
        """Path of the library song this title most resembles, or None.

        One title's words must all appear in the other's, which tolerates a
        missing artist or an extra tag without matching two songs by one band.
        """
        words = core_words(title)
        if len(words) < _MIN_WORDS:
            return None
        matches = [
            (len(words ^ held), path)
            for held, path in self._library
            if held <= words or words <= held
        ]
        return min(matches)[1] if matches else None
