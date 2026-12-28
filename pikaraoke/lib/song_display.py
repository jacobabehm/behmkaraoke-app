"""Reads a song's title and artist out of a file name, and out of what iTunes says about it."""

import re
from collections import Counter
from collections.abc import Iterable
from difflib import SequenceMatcher
from typing import NamedTuple

from pikaraoke.lib.metadata_parser import normalize_for_matching, remove_accents

# "(Karaoke Version)", "_ Karaoke Version _ KaraFun", "- Karaoke Version from Zoom Karaoke"
_LABEL = re.compile(
    r"[\s_|(\[-]*\b(?:cc\s+|duo\s+|duet\s+|official\s+|behm)?karaoke\b.*$", re.IGNORECASE
)
_OTHER_LABEL = re.compile(
    r"\s*[(\[](?:official|lyrics?|instrumental|minus|with lyrics)\b[^)\]]*[)\]]?\s*$",
    re.IGNORECASE,
)
_DUET = re.compile(r"\s+duet$", re.IGNORECASE)
_SEPARATOR = re.compile(r"\s*[-\u2013\u2014]\s+|\s+[\u2022|]\s+|\s{3,}")
_IN_STYLE_OF = re.compile(
    r"[\s(\[]*\b(?:karaoke\s+)?(?:in the style of|made popular by|as performed by)"
    r"\s+['\"]?(.+?)['\")\]]*$",
    re.IGNORECASE,
)
_LEADING_LABEL = re.compile(r"^karaoke(?:\s+instrumental)?[\s-]+", re.IGNORECASE)
_DECORATION = re.compile(r"^[^\w'\"(]+")
# Emoji and other pictures, which a file name can carry and a title never needs.
_PICTURES = re.compile("[\u2600-\u27bf\ufe0f\U0001f000-\U0001faff]+")
_BRACKETS = re.compile(r"\s*(?:\([^)]*\)|\[[^\]]*\])")
_LAST_BRACKETS = re.compile(r"\s*(?:\([^)]*\)|\[[^\]]*\])$")
# "- 2009 Remaster", "- Single Version", "- Live at Wembley"
_RELEASE = re.compile(
    r"\s+-\s+[^-]*\b(?:remaster(?:ed)?|version|edit|mix|live|mono|stereo)\b.*$", re.IGNORECASE
)
_NOT_THE_ARTIST = re.compile(r"karaoke|tribute|made famous|cover", re.IGNORECASE)
_JOINED = re.compile(r"\s*(?:,|&|\band\b|\bfeat\.?|\bft\.?|\bwith\b|\bx\b)\s*", re.IGNORECASE)
_JOINERS = {"and", "feat", "ft", "featuring", "with", "x", "vs"}
_THE = re.compile(r"^the\s+", re.IGNORECASE)


class Guess(NamedTuple):
    """What a file name says. `certain` when its source always uses the same order."""

    title: str
    artist: str
    certain: bool


class Found(NamedTuple):
    """What iTunes made of a guess. `sure` when it knows the song."""

    title: str
    artist: str
    sure: bool


def _clean(name: str) -> str:
    name = _PICTURES.sub(" ", name).strip()
    name = _LEADING_LABEL.sub("", name) or name
    name = _LABEL.sub("", name).strip() or name
    name = _OTHER_LABEL.sub("", name) or name
    name = _DUET.sub("", name) or name
    return name.strip()


def read_name(name: str) -> Guess:
    """The title and artist in a file name, the artist empty when it does not give one."""
    pictureless = _PICTURES.sub(" ", name).strip()
    if match := _IN_STYLE_OF.search(pictureless):
        title = _clean(pictureless[: match.start()])
        if title:
            return Guess(title, _clean(match[1]).rstrip(" '\")]"), True)
    cleaned = _clean(name)
    halves = [_DECORATION.sub("", half).strip() for half in _SEPARATOR.split(cleaned, maxsplit=1)]
    if len(halves) < 2 or not all(halves):
        return Guess(cleaned, "", False)
    # KaraFun puts the title first. Most others put the artist first.
    if "karafun" in name.lower():
        return Guess(halves[0], halves[1], True)
    return Guess(halves[1], halves[0], "behmkaraoke version" in name.lower())


def same_key(text: str) -> str:
    """What two spellings of one artist or title have in common."""
    return _THE.sub("", normalize_for_matching(text)).replace(" ", "")


def sort_key(text: str) -> str:
    """Where a title or an artist belongs in the alphabet: "The Beatles" goes under B."""
    plain = re.sub(r"^\W+", "", remove_accents(text).lower())
    return _THE.sub("", plain) or plain


def turn_round(guess: Guess, artists: Counter[str]) -> Guess:
    """Swap the halves when the library knows the "title" as an artist, and not the "artist".

    `artists` counts what the library's names say, this one's own guess included.
    """
    if guess.certain or not guess.artist:
        return guess
    if artists[same_key(guess.title)] > artists[same_key(guess.artist)] - 1:
        return Guess(guess.artist, guess.title, False)
    return guess


def title_key(title: str) -> str:
    """What two copies of one song have in common, whatever their brackets say."""
    return same_key(_BRACKETS.sub("", title)) or same_key(title)


def _alike(ours: str, theirs: str) -> bool:
    a, b = same_key(ours), same_key(theirs)
    if not a or not b:
        return False
    # A typo or a dropped letter. Short names differ too easily for that.
    return a == b or (min(len(a), len(b)) > 5 and SequenceMatcher(None, a, b).ratio() > 0.88)


def same_act(ours: str, theirs: str) -> bool:
    """Whether iTunes may credit a song of `ours` to `theirs`.

    "Jimi Hendricks" passes for "The Jimi Hendrix Experience". That is only safe between
    recordings of one title: the two are separate acts, so the library never merges them.
    """
    if _alike(ours, theirs):
        return True
    a, b = (_THE.sub("", normalize_for_matching(name)).split() for name in (ours, theirs))
    a, b = sorted((a, b), key=len)
    if len(a) < 2 or (b[len(a) :] and b[len(a)] in _JOINERS):
        return False
    return all(
        x == y or (min(len(x), len(y)) > 3 and SequenceMatcher(None, x, y).ratio() > 0.74)
        for x, y in zip(a, b)
    )


def _same_artist(ours: str, theirs: str) -> bool:
    if same_act(ours, theirs):
        return True
    # "Kid Rock" for "Kid Rock & Sheryl Crow", either way round
    a, b = (same_key(_JOINED.split(name)[0]) for name in (ours, theirs))
    return bool(a) and a == b


def _plain_title(ours: str, theirs: str) -> str:
    """Their title without what names a release of the song rather than the song."""
    theirs = _RELEASE.sub("", theirs)
    if same_key(theirs) != same_key(ours):
        while (shorter := _LAST_BRACKETS.sub("", theirs)) and shorter != theirs:
            theirs = shorter
    return theirs


def _titles_match(ours: str, theirs: str) -> bool:
    plain = _plain_title(ours, theirs)
    return any(
        _alike(a, b)
        for a in {ours, _BRACKETS.sub("", ours).strip()}
        for b in {plain, _BRACKETS.sub("", plain).strip()}
    )


def _matches(title: str, artist: str, results: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    return [
        (_plain_title(title, found_title), found_artist)
        for found_title, found_artist in results
        if _same_artist(artist, found_artist) and _titles_match(title, found_title)
    ]


def _commonest(values: list[str]) -> str:
    return Counter(values).most_common(1)[0][0]


def check(guess: Guess, results: list[tuple[str, str]]) -> Found:
    """Settle a guess with the (title, artist) pairs a search for it found."""
    results = [pair for pair in results if not _NOT_THE_ARTIST.search(" ".join(pair))]
    title, artist, _ = guess
    if not artist:
        # Many songs share a title, so an artist has to stand out to be believed.
        same = [a for t, a in results if _titles_match(title, t)]
        if same and same.count(top := _commonest(same)) >= 3 and same.count(top) * 2 > len(same):
            artist = top
        return Found(title, artist, False)

    matches = _matches(title, artist, results)
    turned = _matches(artist, title, results)
    if len(turned) > len(matches) and not (guess.certain and matches):
        title, artist, matches = artist, title, turned
    if not matches:
        return Found(title, artist, False)

    titles = [t for t, _ in matches if same_key(t) == same_key(title)] or [t for t, _ in matches]
    # A guest on one recording does not change who the song is by.
    artists = [a for _, a in matches if same_act(artist, a)]
    named = _commonest(titles)
    if named.islower() and same_key(named) == same_key(title):
        named = title
    # "(I've Had) The Time of My Life" keeps its bracket.
    if len(same_key(named)) < len(same_key(title)) and title.startswith("("):
        named = title
    return Found(named, _commonest(artists) if artists else artist, True)
