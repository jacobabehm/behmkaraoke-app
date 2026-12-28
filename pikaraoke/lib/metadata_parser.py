"""Song metadata parsing: Last.fm lookup, regex tidying, and search scoring.

Pure library module — no Flask imports. Extracted from batch_song_renamer.py
to enable reuse in the SQLite enrichment pipeline.
"""

import os
import re
import unicodedata

from pikaraoke.lib.get_platform import is_windows

# Characters illegal in Windows filenames, and what to write in their place.
# A quote reads as an apostrophe, and a question mark reads as nothing -- a
# title survives losing its punctuation. The rest stand in for structure a
# dash keeps: AC/DC is AC-DC, and a censored word is F--k rather than Fk.
_WINDOWS_ILLEGAL_CHARS = re.compile(r'[<>:"/\\|?*]')
_ILLEGAL_CHAR_SUBSTITUTES = {'"': "'", "?": "", "<": "", ">": ""}
_WHITESPACE_RUN_RE = re.compile(r"\s{2,}")
_DANGLING_SEPARATOR_RE = re.compile(r"[\s-]+$")
_PATH_SEPARATORS = re.compile(r"[/\\]")

EMOJI_PATTERN = re.compile(
    "["
    "\U0001f1e0-\U0001f1ff"
    "\U0001f300-\U0001f5ff"
    "\U0001f600-\U0001f64f"
    "\U0001f680-\U0001f6ff"
    "\U0001f700-\U0001f77f"
    "\U0001f780-\U0001f7ff"
    "\U0001f800-\U0001f8ff"
    "\U0001f900-\U0001f9ff"
    "\U0001fa00-\U0001fa6f"
    "\U0001fa70-\U0001faff"
    "\U00002702-\U000027b0"
    "\U000024c2-\U000024ff"  # enclosed alphanumerics
    "\U00002600-\U000026ff"  # miscellaneous symbols
    "\U0001f200-\U0001f251"  # enclosed ideographic supplement
    "]+"
)


# A featuring credit is part of the track's name, not a qualifier over it. Only
# the unambiguous words: "with" opens credits ("with Kiki Dee") and qualifiers
# ("with Live Band") alike, and a qualifier admitted here is one renamed away.
_FEAT_CREDIT_ALT = r"feat(?:uring)?|ft"
_FEAT_CREDIT_RE = re.compile(rf"^\s*(?:{_FEAT_CREDIT_ALT})\.?\s", re.IGNORECASE)

# Matches parenthesised content EXCEPT featuring credits like "(feat. X)" / "(ft. X)"
_FEAT_LOOKAHEAD = rf"(?!\s*(?:{_FEAT_CREDIT_ALT})\.?\s)"
_PAREN_NOT_FEAT_TRAILING = re.compile(rf"\s*\({_FEAT_LOOKAHEAD}[^)]*\)\s*$", flags=re.IGNORECASE)

SPECIAL_VERSION_KEYWORDS = [
    " - ",
    "ao vivo",
    "live",
    "remix",
    "version",
    "karaoke",
    "acoustic",
    "instrumental",
    "cover",
    "radio edit",
    "extended",
    "re-recorded",
    "rerecorded",
    "remastered",
    "encore",
    "deluxe",
    "bonus track",
    "demo",
]
_SPECIAL_VERSION_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(kw) for kw in SPECIAL_VERSION_KEYWORDS if kw != " - ") + r")\b",
    re.IGNORECASE,
)


# All words/phrases meaning "this is a karaoke/instrumental track."
# Adding a new language = adding strings to this list. Nothing else changes.
_KARAOKE_KEYWORDS = [
    # Global
    "karaoke",
    "karaokê",
    "instrumental",
    # Chinese (Traditional + Simplified)
    "卡拉OK",  # karaoke
    "KTV",
    "伴奏",  # accompaniment
    "純音樂",  # pure music / instrumental (trad)
    "纯音乐",  # pure music / instrumental (simp)
    "無人聲",  # no vocals (trad)
    "无人声",  # no vocals (simp)
    "導唱",  # guide vocal (trad)
    "导唱",  # guide vocal (simp)
    "消音",  # vocal removed
    # Japanese
    "カラオケ",
    "オフボーカル",  # off vocal
    "ボカロ",  # vocaloid
    # Korean
    "노래방",  # noraebang
    "금영",  # Keumyoung karaoke brand
    "태진",  # Taejin karaoke brand
]
_KARAOKE_KEYWORDS_ALT = "|".join(re.escape(kw) for kw in _KARAOKE_KEYWORDS)

# Leading noise: "KARAOKE - Title" or "Official Video | Title" etc.
_LEADING_NOISE = re.compile(
    rf"^(?:{_KARAOKE_KEYWORDS_ALT}|official\s+(?:music\s+)?video)\s*[-|:】》」』]\s*",
    re.IGNORECASE,
)
# Leading [square brackets] containing a karaoke keyword — strip entirely.
_LEADING_BRACKET_NOISE_RE = re.compile(
    rf"^\s*\[[^\]]*?(?:{_KARAOKE_KEYWORDS_ALT})[^\]]*?\]\s*",
    re.IGNORECASE,
)

# Phrases naming the original artist of a karaoke track: "Title (Made Famous by
# Artist)". Longest first -- the alternation is first-match-wins, so a bare "by"
# listed ahead of "made famous by" would capture "famous by Artist".
ATTRIBUTION_CONNECTORS = [
    "originally performed by",
    "as popularized by",
    "popularized by",
    "made famous by",
    "in the style of",
    "by",
]


def _connector_alternation(connectors: list[str]) -> str:
    return "|".join(c.replace(" ", r"\s+") for c in connectors)


_ATTRIBUTION_ALT = _connector_alternation(ATTRIBUTION_CONNECTORS)
# Bare "by" only where brackets mark it as attribution. Inline it is unreadable:
# "Stand by Me" and "Blinded by the Light" are titles, not attributions.
_ATTRIBUTION_ALT_INLINE = _connector_alternation([c for c in ATTRIBUTION_CONNECTORS if c != "by"])

ATTRIBUTION_PATTERNS = [
    # Parenthetical: "(Made Famous by Artist)", "(In the Style of Artist)", "(by Artist)"
    re.compile(rf"\((?:as\s+)?(?:{_ATTRIBUTION_ALT})[:\s]+([^)]+)\)", re.IGNORECASE),
    # The same in square brackets, the form most karaoke vendors ship
    re.compile(rf"\[(?:as\s+)?(?:{_ATTRIBUTION_ALT})[:\s]+([^\]]+)\]", re.IGNORECASE),
    # Trailing inline: "Title made famous by Artist [noise]"
    re.compile(
        rf"\b(?:{_ATTRIBUTION_ALT_INLINE})[:\s]+(.+?)(?:\s*[\(\[]|$)",
        re.IGNORECASE,
    ),
    # Bare "by" after a *closed* karaoke bracket: "Song [Karaoke Version] by
    # Artist". The bracket is what distinguishes it from "Karaoke by Stingray",
    # where the same word names the vendor who cut the track, not the artist.
    # Unbracketed and unmarked, a bare "by" is unreadable -- hence neither the
    # pattern above nor this one will touch "Stand by Me".
    re.compile(
        rf"[\(\[][^)\]]*?(?:{_KARAOKE_KEYWORDS_ALT})[^)\]]*[\)\]]\s*by[:\s]+(.+?)(?:\s*[\(\[]|$)",
        re.IGNORECASE,
    ),
]
# An attribution phrase and everything after it, for reading bracketed text that
# has already been separated from its title.
_QUALIFIER_ATTRIBUTION_RE = re.compile(rf"\b(?:{_ATTRIBUTION_ALT})\b.*$", re.IGNORECASE)

TRAILING_NOISE_PATTERNS = [
    # Any karaoke keyword = nuke everything from that word to end of string.
    # Covers all languages via _KARAOKE_KEYWORDS — no per-language patterns needed.
    re.compile(rf"\s*(?:{_KARAOKE_KEYWORDS_ALT}).*$", re.IGNORECASE),
    # Production/metadata labels (any language) — strip at end of string only.
    # These are NOT karaoke synonyms, just generic video/audio labels.
    re.compile(
        r"\s*(?:"
        r"official\s+(?:music\s+)?video|lyrics?|hd|hq"
        r"|with\s+lyrics|no\s+lead\s+vocal|cc"  # English
        r"|翻唱|現場|现场|高清|歌詞|歌词|MV|原版"  # Chinese
        r"|歌ってみた|カバー"  # Japanese
        r"|TJ|MR"  # Korean
        r")[\s.!]*$",
        re.IGNORECASE,
    ),
]

# Everything a bracketed qualifier may be made of and still be safe to drop.
# A whitelist, not a blacklist: the qualifiers that must survive a rename --
# "(2011 Remaster)", "(Unplugged)", "(Single Edit)", "(BBC Session)" -- are an
# open set, so listing them would always be one release form behind. "karaoke"
# and "version" belong here despite naming a variant elsewhere: in this library
# they are the two commonest noise tokens there are.
DISCARDABLE_QUALIFIER_WORDS = [
    r"official\s+(?:music\s+)?video",
    r"no\s+lead\s+vocals?",
    r"original\s+key",
    r"with\s+lyrics?",
    r"sing[\s-]*along",
    r"backing\s+track",
    r"minus\s+one",
    rf"(?:{_KARAOKE_KEYWORDS_ALT})",
    r"version",
    r"official",
    r"music",
    r"songs?",
    r"video",
    r"audio",
    r"lyrics?",
    r"karafun",
    r"coversph",
    r"singkaraoke",
    r"complete|completo",
    r"full",
    r"hd|hq|4k|mv|cc",
]
_DISCARDABLE_QUALIFIER_RE = re.compile(
    r"\b(?:" + "|".join(DISCARDABLE_QUALIFIER_WORDS) + r")\b", re.IGNORECASE
)
# Digits, punctuation and separators carry no version meaning on their own, so a
# qualifier of "(2011)" or "(HD)" is spent once its words are accounted for.
_QUALIFIER_FILLER_RE = re.compile(r"[\W\d_]+")


def is_discardable_qualifier(text: str) -> bool:
    """Whether bracketed text is noise a rename may drop rather than a recording variant.

    Dropping "(Karaoke Version)" tidies a filename; dropping "(Live)" renames one
    recording into another, which can collide with the studio cut already filed
    beside it. Anything this cannot account for is treated as the latter.
    """
    remainder = _QUALIFIER_ATTRIBUTION_RE.sub("", text)
    remainder = _DISCARDABLE_QUALIFIER_RE.sub(" ", remainder)
    return not _QUALIFIER_FILLER_RE.sub("", remainder)


# A dash adjacent to a CJK/Kana/Hangul character is always a separator (never a hyphen
# within a word). Uses lookaround so the replacement is just the dash, not surrounding chars.
_CJK = (
    r"\u4e00-\u9fff"  # CJK Unified Ideographs
    r"\u3400-\u4dbf"  # CJK Unified Ideographs Extension A
    r"\uf900-\ufaff"  # CJK Compatibility Ideographs
    r"\u3040-\u309f"  # Hiragana
    r"\u30a0-\u30ff"  # Katakana
    r"\uac00-\ud7af"  # Hangul Syllables
    r"\u1100-\u11ff"  # Hangul Jamo
    r"\u31f0-\u31ff"  # Katakana Phonetic Extensions
    r"\uff65-\uff9f"  # Halfwidth Katakana
)
_CJK_DASH_RE = re.compile(rf"(?<=[{_CJK}])\s*-\s*|\s*-\s*(?=[{_CJK}])")

# 【lenticular】and「corner」brackets contain metadata labels — strip entirely
_CJK_STRIP_LABEL_RE = re.compile(r"\s*(?:【[^】]*】|「[^」]*」)")
# 《double angle》and『white corner』brackets wrap titles — unwrap (keep content)
# unless the content is noise (KTV, karaoke labels), in which case strip entirely.
_CJK_UNWRAP_TITLE_RE = re.compile(r"[《『]([^》』]*)[》』]")
_CJK_TITLE_NOISE_RE = re.compile(_KARAOKE_KEYWORDS_ALT, re.IGNORECASE)


def _replace_cjk_title_bracket(match: re.Match) -> str:
    content = match.group(1)
    if _CJK_TITLE_NOISE_RE.search(content):
        return " "
    return f" {content} "


# ---------------------------------------------------------------------------
# Text normalization helpers
# ---------------------------------------------------------------------------


def remove_accents(text: str) -> str:
    """Strip diacritical marks for accent-insensitive comparison."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


# ---------------------------------------------------------------------------
# Search query cleaning
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Format detection
# ---------------------------------------------------------------------------


def normalize_for_comparison(text: str) -> str:
    """Normalize text for artist/track comparison by removing punctuation."""
    normalized = text.lower().replace("&", " and ")
    # Strip apostrophes entirely (possessives/contractions aren't word boundaries)
    normalized = normalized.replace("'", "").replace("\u2019", "")
    normalized = re.sub(r"[^\w\s]", " ", normalized)
    normalized = re.sub(r"\s+", " ", normalized)
    return normalized.strip()


# ---------------------------------------------------------------------------
# Last.fm API
# ---------------------------------------------------------------------------


# Cache for lookup_lastfm: maps song filename -> corrected name.
# Uses a plain dict instead of lru_cache so that rate-limited None results
# are not cached (they should be retried on next request).
_song_name_cache: dict[str, str | None] = {}


# ---------------------------------------------------------------------------
# regex_tidy and provenance helpers
# ---------------------------------------------------------------------------


def _extract_attribution_artist(name: str) -> str | None:
    """Try to extract an artist from karaoke attribution phrases."""
    for pattern in ATTRIBUTION_PATTERNS:
        match = pattern.search(name)
        if match:
            return match.group(1).strip()
    return None


def _strip_attribution_and_noise(name: str) -> str:
    """Remove the matched attribution phrase and trailing noise from the title."""
    for pattern in ATTRIBUTION_PATTERNS:
        name = pattern.sub("", name)
    # Strip remaining trailing bracketed/parenthesised content, preserving featuring credits
    name = re.sub(r"\s*\[[^\]]*\]\s*$", "", name)
    name = _PAREN_NOT_FEAT_TRAILING.sub("", name)
    for noise_pat in TRAILING_NOISE_PATTERNS:
        prev = None
        while prev != name:
            prev = name
            name = noise_pat.sub("", name)
    # Strip dangling separator or open paren/bracket left by noise removal
    # (e.g. "Title -" or "Title (") before the caller composes "Title - Artist"
    name = re.sub(r"\s*[-(\[]\s*$", "", name)
    return name.strip()


def _step_strip_emoji_and_underscores(name: str) -> str:
    name = EMOJI_PATTERN.sub(" ", name)
    return name.replace("_", " ")


def _step_strip_leading_noise(name: str) -> str:
    name = _LEADING_NOISE.sub("", name)
    return _LEADING_BRACKET_NOISE_RE.sub("", name)


def _step_normalize_cjk_brackets(name: str) -> str:
    name = _CJK_STRIP_LABEL_RE.sub(" ", name)
    return _CJK_UNWRAP_TITLE_RE.sub(_replace_cjk_title_bracket, name)


def _step_normalize_cjk_dashes(name: str) -> str:
    return _CJK_DASH_RE.sub(" - ", name)


def _step_extract_attribution_or_strip_noise(name: str) -> str:
    artist = _extract_attribution_artist(name)
    if artist:
        title = _strip_attribution_and_noise(name)
        # An empty title means the phrase matched across the whole name and what
        # it called the artist was really the title ("Karaoke - Stand by Me").
        if title:
            return f"{title} - {artist}"
    # No attribution — strip trailing parenthesised/bracketed content + noise
    name = _PAREN_NOT_FEAT_TRAILING.sub("", name)
    name = re.sub(r"\s*\[[^\]]*\]\s*$", "", name, flags=re.IGNORECASE)
    for noise_pat in TRAILING_NOISE_PATTERNS:
        prev = None
        while prev != name:
            prev = name
            name = noise_pat.sub("", name)
    return name


def _step_normalize_separators_and_whitespace(name: str) -> str:
    # Strip dangling open paren/bracket left by noise removal (e.g. "Title (")
    name = re.sub(r"\s*[\(\[]\s*$", "", name)
    # Normalize separators: en-dash, em-dash, big solidus, fullwidth solidus -> " - "
    name = re.sub(r"\s*[\u2013\u2014\u29f8\uff0f]\s*", " - ", name)
    # Collapse whitespace
    name = re.sub(r"\s+", " ", name).strip()
    # Strip trailing dash left over from noise removal
    return re.sub(r"\s*-\s*$", "", name)


def regex_tidy(filename: str) -> str:
    """Clean a song filename using regex-only heuristics (no API calls)."""
    name = _step_strip_emoji_and_underscores(filename)
    name = _step_strip_leading_noise(name)
    name = _step_normalize_cjk_brackets(name)
    name = _step_normalize_cjk_dashes(name)
    name = _step_extract_attribution_or_strip_noise(name)
    return _step_normalize_separators_and_whitespace(name)


def sanitize_filename(name: str) -> str:
    """Remove characters that are illegal in a filename on the current platform.

    Path separators go on every platform: the result is a bare filename, so a
    separator in it is either punctuation the filesystem cannot keep or an
    attempt to leave the song directory. Both want the same substitution.
    """
    original = name.strip()
    if is_windows():
        name = _WINDOWS_ILLEGAL_CHARS.sub(
            lambda m: _ILLEGAL_CHAR_SUBSTITUTES.get(m.group(), "-"), name
        )
    else:
        name = _PATH_SEPARATORS.sub("-", name)
    # Dropping a character at the end leaves a dangling separator, which reads
    # as a truncated name rather than as punctuation the filesystem refused.
    collapsed = _WHITESPACE_RUN_RE.sub(" ", name).strip()
    sanitized = _DANGLING_SEPARATOR_RE.sub("", collapsed)
    # A name of nothing but refused characters would sanitize away to nothing,
    # and the caller builds a path from this: bare extension is a hidden file,
    # not a song. Keep whatever survived, or a dash, so the rename stays visible.
    return sanitized or collapsed or ("-" if original else "")


def youtube_id_suffix(file_path: str) -> str:
    """Extract the YouTube ID suffix from a filename.

    Returns the suffix string (e.g. '---dQw4w9WgXcQ' or ' [dQw4w9WgXcQ]')
    or empty string if no YouTube ID is present. Operates on the stem
    (without extension) of the basename.
    """
    stem = os.path.splitext(os.path.basename(file_path))[0]
    match = re.search(r"(---[A-Za-z0-9_-]{11})$", stem)
    if match:
        return match.group(1)
    match = re.search(r"(\s*\[[A-Za-z0-9_-]{11}\])$", stem)
    if match:
        return match.group(1)
    return ""


# Matches 3+ single letters separated by spaces (e.g. "d i v o r c e" from "D.I.V.O.R.C.E.")
_SINGLE_LETTER_SEQ_RE = re.compile(r"\b([a-z](?:\s[a-z]){2,})\b")

_WHITESPACE_RE = re.compile(r"\s+")

# Stylized character substitutions used by artists (P!nk -> Pink, Ke$ha -> Kesha)
_STYLIZED_CHARS = str.maketrans({"!": "i", "$": "s"})


def _collapse_single_letters(match: re.Match) -> str:
    """Collapse 'd i v o r c e' into 'divorce'."""
    return match.group(1).replace(" ", "")


def normalize_for_matching(text: str) -> str:
    """Normalize text for fuzzy matching: punctuation, case, and conjunctions.

    Extends normalize_for_comparison (which handles punctuation and case) with:
    - Comma stripping: 'Commodores, The' matches 'The Commodores'
    - Dotted-letter collapse: 'D.I.V.O.R.C.E.' -> 'divorce', 'S.O.S.' -> 'sos'
    - Conjunction normalization: 'Simon And Garfunkel' matches 'Simon & Garfunkel'
    """
    text = text.translate(_STYLIZED_CHARS)
    normalized = remove_accents(normalize_for_comparison(text))
    normalized = normalized.replace(",", "")
    # Collapse single-letter sequences separated by spaces (from dotted acronyms
    # like "D.I.V.O.R.C.E." which normalize_for_comparison turns into "d i v o r c e")
    normalized = _SINGLE_LETTER_SEQ_RE.sub(_collapse_single_letters, normalized)
    normalized = _WHITESPACE_RE.sub(" ", normalized).strip()
    return normalized
