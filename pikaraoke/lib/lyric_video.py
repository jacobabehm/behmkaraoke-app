"""Lays out timed lyrics as karaoke subtitles: words that fill with color as they are sung.

Two blocks of two lines share the screen. While one is sung, the other already shows
what comes next, so nobody has to read a line and sing it at the same time.
"""

import json
import re
from difflib import SequenceMatcher
from typing import NamedTuple

_LINES_PER_BLOCK = 2
_FONT_SIZE = 92
_MAX_CHARACTERS = 34  # what fits across the screen at that size
SIZES = {"small": 78, "normal": _FONT_SIZE, "large": 108}
FONTS = {"Adwaita Sans": "Clean", "Saira": "Sporty", "Liberation Sans": "Classic"}
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
_BREAK_SECONDS = 5.0  # after a longer gap the singer gets a fresh screen and a countdown
_LEAD_SECONDS = 4.0
_COUNT = 3
_TITLE_SECONDS = 2.0
_LINGER_SECONDS = 0.3
# Where the lines of the upper and the lower block sit.
_BLOCK_ROWS = ((300, 440), (660, 800))
_COUNT_ROW = 140
_SECONDS_PER_WORD = 0.45

# Inside longer words too (bullshit), but not in shiitake, hello or a man called Dick.
_SWEARING = re.compile(
    r"fuck|(?<!\w)shit(?!ake)|(?<=bull)shit|(?<=horse)shit|(?<=dip)shit|bitch|\bcunt|asshole"
    r"|\bnigg(?:a|er)|\bfag(?:got)?(?=s?\b)|\bpussy(?!cat|foot)|cocksuck|\bwhore|\bslut"
    r"|\b(?-i:dick)(?=(?:head)?s?\b)"
    r"|(?:\b|(?<=god))dam(?:n|mit\b)|\bhell(?=s?\b)"
    r"|(?:\b|(?<=dumb)|(?<=jack)|(?<=bad)|(?<=smart)|(?<=fat))ass(?=(?:es|(?:wipe|hat|clown|face)s?)?\b)",
    re.IGNORECASE,
)

_LRC_LINE = re.compile(r"\[(\d+):(\d+(?:\.\d+)?)\]\s*(.*)")

_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lyric,{font},{size},{sung},{waiting},&H00100C0D,&H90000000,-1,0,0,0,100,100,0,0,1,5,2,5,80,80,0,1
Style: Title,{font},130,{sung},{sung},&H00100C0D,&H90000000,-1,0,0,0,100,100,0,0,1,5,2,5,80,80,0,1
Style: Count,{font},150,{sung},{sung},&H00100C0D,&H90000000,-1,0,0,0,100,100,0,0,1,5,2,5,80,80,0,1
Style: Small,{font},64,{waiting},{waiting},&H00100C0D,&H90000000,0,0,0,0,100,100,0,0,1,4,1,5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


class LyricStyle(NamedTuple):
    """How the host wants the words to look."""

    sung: str = "#ffb73d"
    waiting: str = "#ffffff"
    font: str = "Adwaita Sans"
    size: str = "normal"


def _color(web: str, otherwise: str) -> str:
    """A color as subtitles write it, which is back to front."""
    web = web if COLOR.fullmatch(web) else otherwise
    return f"&H00{web[5:7]}{web[3:5]}{web[1:3]}".upper()


def _header(style: LyricStyle) -> str:
    usual = LyricStyle()
    return _HEADER.format(
        font=style.font if style.font in FONTS else usual.font,
        size=SIZES.get(style.size, _FONT_SIZE),
        sung=_color(style.sung, usual.sung),
        waiting=_color(style.waiting, usual.waiting),
    )


Word = tuple[str, float, float]


def parse_lrc(text: str, duration: float) -> list[dict]:
    """Line-timed lyrics as {start, until, text}, where until is when the next line begins."""
    timed = [
        (int(m[1]) * 60 + float(m[2]), m[3].strip())
        for row in text.splitlines()
        if (m := _LRC_LINE.match(row))
    ]
    timed.sort(key=lambda line: line[0])
    ends = [start for start, _ in timed[1:]] + [duration]
    return [
        {"start": start, "until": end, "text": words}
        for (start, words), end in zip(timed, ends)
        if words
    ]


def to_lrc(lines: list[dict], later: float = 0) -> str:
    """Lyrics as parse_lrc reads them, `later` seconds on from when they were sung."""
    rows = []
    for line in lines:
        start = max((line["words"][0][1] if line["words"] else line["start"]) + later, 0)
        rows.append(f"[{int(start // 60):02d}:{start % 60:05.2f}]{line['text']}")
    return "\n".join(rows)


def pack(lines: list[dict], silence: float, beats: list[float] = ()) -> str:
    """Lines with the time of every word, and the beats, to keep in the song's file.

    The times are those of the finished song, which starts with `silence`.
    """
    packed = []
    for line in lines:
        words = [[w, round(a + silence, 2), round(b + silence, 2)] for w, a, b in _spoken(line)]
        packed.append({"text": line["text"], "words": words})
    kept = {"lines": packed, "beats": [round(beat + silence, 2) for beat in beats]}
    return json.dumps(kept, ensure_ascii=False, separators=(",", ":"))


def unpack(text: str, duration: float) -> list[dict]:
    """The lines that pack() wrote, or none if it did not write this."""
    try:
        packed = [(line["text"], line["words"]) for line in json.loads(text)["lines"]]
    except (ValueError, KeyError, TypeError):
        return []
    starts = [words[0][1] for _, words in packed]
    return [
        {"start": start, "until": until, "text": text, "words": [(*word, 1.0) for word in words]}
        for (text, words), start, until in zip(packed, starts, [*starts[1:], duration])
    ]


def unpack_beats(text: str) -> list[float]:
    """The beats that pack() wrote, or none if it did not write this."""
    try:
        return [float(beat) for beat in json.loads(text)["beats"]]
    except (ValueError, KeyError, TypeError):
        return []


def edited_lines(before: list[dict], text: str) -> list[dict]:
    """The lines of an edited text, each with the times between which to listen for it.

    Lines that are still the same keep their times. A changed or added line gets the
    stretch around it. Where the old lines had no times, neither do the new ones.
    """
    rows = [" ".join(row.split()) for row in text.splitlines() if row.strip()]
    if not before:
        return [{"start": None, "until": None, "text": row} for row in rows]
    lines: list[dict] = []
    same = SequenceMatcher(None, [line["text"] for line in before], rows, autojunk=False)
    for kind, a, b, c, d in same.get_opcodes():
        if kind == "equal" or (kind == "replace" and b - a == d - c):
            lines += [{**old, "text": row} for old, row in zip(before[a:b], rows[c:d])]
        else:
            # A line put in between is sung in what used to be the end of the one before.
            first = before[a] if b > a else before[max(a - 1, 0)]
            last = before[b - 1] if b > a else before[min(a, len(before) - 1)]
            until = last["until"] if b > a or a == len(before) else last["start"]
            start = 0.0 if a == 0 and b == a and first["start"] is not None else first["start"]
            lines += [{"start": start, "until": until, "text": row} for row in rows[c:d]]
    return lines


def place_unmatched(lines: list[dict], length: float) -> None:
    """Give lines that could not be heard their old time, or else share out what is free."""
    n = 0
    while n < len(lines):
        if lines[n]["words"]:
            n += 1
            continue
        end = next((i for i in range(n, len(lines)) if lines[i]["words"]), len(lines))
        run = lines[n:end]
        until = lines[end]["words"][0][1] if end < len(lines) else length
        # At the start there may be a long intro, which is no time to sing in.
        begin = lines[n - 1]["words"][-1][2] if n else max(until - _LEAD_SECONDS * len(run), 0.0)
        old = [begin, *(line["start"] for line in run), until]
        if None not in old and all(a < b for a, b in zip(old, old[1:])):
            n = end
            continue
        step = max(until - begin, 0) / len(run)
        for i, line in enumerate(run):
            line["start"], line["until"] = begin + i * step, begin + (i + 1) * step
        n = end


def censored(text: str) -> str:
    """Swearing with stars after its first letter, which is enough for the singer to know."""
    return _SWEARING.sub(lambda found: found[0][0] + "*" * (len(found[0]) - 1), text)


def _spoken(line: dict) -> list[Word]:
    """The matched words, or evenly spread ones where there was no match to trust."""
    if line["words"]:
        return [(w, start, end) for w, start, end, _ in line["words"]]
    names, start = line["text"].split(), line["start"]
    step = max(min(line["until"] - start, _SECONDS_PER_WORD * len(names)), 0.1) / len(names)
    return [(w, start + n * step, start + (n + 1) * step) for n, w in enumerate(names)]


def _word_times(line: dict) -> list[Word]:
    return [(censored(w), start, end) for w, start, end in _spoken(line)]


def _width(words: list[Word]) -> int:
    return len(" ".join(w for w, _, _ in words))


def _split_long(words: list[Word], widest: int = _MAX_CHARACTERS) -> list[list[Word]]:
    """Break a line too wide for the screen where its two halves are most even."""
    if _width(words) <= widest or len(words) < 2:
        return [words]
    cut = min(range(1, len(words)), key=lambda i: abs(_width(words[:i]) - _width(words[i:])))
    return _split_long(words[:cut], widest) + _split_long(words[cut:], widest)


def _sections(rows: list[list[Word]]) -> list[list[list[list[Word]]]]:
    """The song cut at its long gaps, and each part cut into blocks."""
    parts = [[rows[0]]]
    for previous, row in zip(rows, rows[1:]):
        if row[0][1] - previous[-1][2] > _BREAK_SECONDS:
            parts.append([])
        parts[-1].append(row)
    size = _LINES_PER_BLOCK
    return [[part[i : i + size] for i in range(0, len(part), size)] for part in parts]


def _plain(text: str) -> str:
    """Text the subtitle renderer cannot mistake for its own commands."""
    return text.replace("\\", "/").replace("{", "(").replace("}", ")")


def _stamp(t: float) -> str:
    t = max(t, 0)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def _event(start: float, end: float, style: str, text: str) -> str:
    return f"Dialogue: 0,{_stamp(start)},{_stamp(end)},{style},,0,0,0,,{text}\n"


def _filling(words: list[Word], shown: float) -> str:
    text, clock = "", shown
    for word, start, end in words:
        start = max(start, clock)
        end = max(end, start + 0.05)
        wait, sweep = round((start - clock) * 100), round((end - start) * 100)
        text += f"{{\\k{wait}}}{{\\kf{sweep}}}{_plain(word)} "
        clock = end
    return text.rstrip()


def _rows(lines: list[dict], widest: int = _MAX_CHARACTERS) -> list[list[Word]]:
    return [row for line in lines for row in _split_long(_word_times(line), widest)]


def silence_needed(lines: list[dict]) -> float:
    """Seconds to add before a song whose singing starts too soon to get ready for."""
    first = _rows(lines)[0][0][1]
    return round(max(_TITLE_SECONDS + _LEAD_SECONDS - first, 0), 2)


def _section_events(blocks: list[list[list[Word]]], free: float) -> str:
    """One stretch of singing, on a screen that is empty from `free` on."""
    first = blocks[0][0][0][1]
    opening = max(free, first - _LEAD_SECONDS)
    starts = [block[0][0][1] for block in blocks]
    ends = [max(row[-1][2] for row in block) + _LINGER_SECONDS for block in blocks]
    # A block takes over its place once the other one is being sung, but never after its
    # own first word: a line that shows up late is a line nobody can sing.
    shown = [opening, opening]
    for n in range(2, len(blocks)):
        shown.append(min(max(ends[n - 2], starts[n - 1]), starts[n]))
    ass = ""
    for left in range(_COUNT, 0, -1):
        if first - left >= opening:
            place = f"{{\\pos(960,{_COUNT_ROW})\\fad(0,250)}}"
            ass += _event(first - left, first - left + 1, "Count", f"{place}{left}")
    for n, block in enumerate(blocks):
        gone = min(ends[n], shown[n + 2]) if n + 2 < len(blocks) else ends[n]
        for row, y in zip(block, _BLOCK_ROWS[n % 2]):
            place = f"{{\\pos(960,{y})\\fad(150,0)}}"
            ass += _event(shown[n], gone, "Lyric", place + _filling(row, shown[n]))
    return ass


def build_subtitles(
    lines: list[dict], title: str, artist: str, style: LyricStyle = LyricStyle()
) -> str:
    """The whole song as an ASS subtitle file."""
    widest = _MAX_CHARACTERS * _FONT_SIZE // SIZES.get(style.size, _FONT_SIZE)
    rows = _rows(lines, widest)
    # Without added silence a song that starts straight away gets its title just briefly.
    intro = max(rows[0][0][1] - _LEAD_SECONDS, min(rows[0][0][1], 1.0))
    ass = _header(style)
    ass += _event(0, intro, "Title", f"{{\\pos(960,470)\\fad(300,300)}}{_plain(censored(title))}")
    ass += _event(0, intro, "Small", f"{{\\pos(960,620)\\fad(300,300)}}{_plain(artist)}")
    free = intro
    for blocks in _sections(rows):
        ass += _section_events(blocks, free)
        free = max(row[-1][2] for block in blocks for row in block) + _LINGER_SECONDS
    return ass
