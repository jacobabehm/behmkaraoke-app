"""How a song's file name is shown: its title and artist, without the karaoke label."""

import re
from collections import Counter
from collections.abc import Callable, Collection

# "(Karaoke Version)", "_ Karaoke Version _ KaraFun", "- Karaoke Version from Zoom Karaoke"
_LABEL = re.compile(r"[\s_|(\[-]*\b(?:cc\s+|duo\s+|official\s+)?karaoke\b.*$", re.IGNORECASE)
_SEPARATOR = re.compile(r"\s*[-\u2013]\s+|\s+\u2022\s+")
_IN_STYLE_OF = re.compile(
    r"[\s(]*\b(?:in the style of|made popular by|as performed by)\s+['\"]?(.+?)['\")\]]*$",
    re.IGNORECASE,
)
_LEADING_LABEL = re.compile(r"^karaoke(?:\s+instrumental)?[\s-]+", re.IGNORECASE)
_DECORATION = re.compile(r"^[^\w'\"(]+")


def _clean(name: str) -> str:
    name = _LEADING_LABEL.sub("", name) or name
    return _LABEL.sub("", name).strip() or name


def _split(name: str) -> tuple[str, str] | None:
    """The two halves of a name as (title, artist), going by where it came from."""
    cleaned = _clean(name)
    if match := _IN_STYLE_OF.search(cleaned):
        title = cleaned[: match.start()].strip()
        return (title, match[1].strip()) if title else None
    halves = _SEPARATOR.split(cleaned, maxsplit=1)
    if len(halves) < 2:
        return None
    first, second = (_DECORATION.sub("", half).strip() for half in halves)
    if not first or not second:
        return None
    # KaraFun puts the title first. Most others put the artist first.
    return (first, second) if "karafun" in name.lower() else (second, first)


class SongNames:
    """Splits library names into title and artist.

    Some names have the two the other way round. The half that is an artist
    elsewhere in the library gives those away.
    """

    def __init__(
        self, get_names: Callable[[], Collection[str]], get_version: Callable[[], object]
    ) -> None:
        """`get_version` changes with the names. Listing them all takes long, so ask it first."""
        self._get_names = get_names
        self._get_version = get_version
        self._artists: Counter[str] = Counter()
        self._version: object = None

    def parts(self, name: str) -> tuple[str, str]:
        """(title, artist), the artist empty when the name does not give one."""
        halves = _split(name)
        if halves is None:
            return _clean(name), ""
        version = self._get_version()
        if version != self._version:
            self._artists = Counter(h[1].lower() for h in map(_split, self._get_names()) if h)
            self._version = version
        title, artist = halves
        if self._artists[title.lower()] > self._artists[artist.lower()]:
            return artist, title
        return title, artist
