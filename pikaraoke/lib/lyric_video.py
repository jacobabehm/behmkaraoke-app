"""Lays out timed lyrics as karaoke subtitles: white words that fill with gold.

Two blocks of two lines share the screen. While one is sung, the other already shows
what comes next, so nobody has to read a line and sing it at the same time.
"""

import re

_LINES_PER_BLOCK = 2
_FONT_SIZE = 92
_MAX_CHARACTERS = 34  # what fits across the screen at that size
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

_HEADER = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Lyric,Adwaita Sans,{_FONT_SIZE},&H003DB7FF,&H00FFFFFF,&H001A1314,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,5,80,80,0,1
Style: Title,Adwaita Sans,130,&H003DB7FF,&H003DB7FF,&H001A1314,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,5,80,80,0,1
Style: Count,Adwaita Sans,150,&H003DB7FF,&H003DB7FF,&H001A1314,&H00000000,-1,0,0,0,100,100,0,0,1,4,0,5,80,80,0,1
Style: Small,Adwaita Sans,64,&H00FFFFFF,&H00FFFFFF,&H001A1314,&H00000000,0,0,0,0,100,100,0,0,1,3,0,5,80,80,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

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


def censored(text: str) -> str:
    """Swearing with stars after its first letter, which is enough for the singer to know."""
    return _SWEARING.sub(lambda found: found[0][0] + "*" * (len(found[0]) - 1), text)


def _word_times(line: dict) -> list[Word]:
    """The matched words, or evenly spread ones where there was no match to trust."""
    if line["words"]:
        return [(censored(w), start, end) for w, start, end, _ in line["words"]]
    names, start = line["text"].split(), line["start"]
    step = max(min(line["until"] - start, _SECONDS_PER_WORD * len(names)), 0.1) / len(names)
    return [(censored(w), start + n * step, start + (n + 1) * step) for n, w in enumerate(names)]


def _width(words: list[Word]) -> int:
    return len(" ".join(w for w, _, _ in words))


def _split_long(words: list[Word]) -> list[list[Word]]:
    """Break a line too wide for the screen where its two halves are most even."""
    if _width(words) <= _MAX_CHARACTERS or len(words) < 2:
        return [words]
    cut = min(range(1, len(words)), key=lambda i: abs(_width(words[:i]) - _width(words[i:])))
    return _split_long(words[:cut]) + _split_long(words[cut:])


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


def _rows(lines: list[dict]) -> list[list[Word]]:
    return [row for line in lines for row in _split_long(_word_times(line))]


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


def build_subtitles(lines: list[dict], title: str, artist: str, silence: float = 0) -> str:
    """The whole song as an ASS subtitle file, `silence` seconds later than its lines say."""
    rows = [[(w, a + silence, b + silence) for w, a, b in row] for row in _rows(lines)]
    # Without added silence a song that starts straight away gets its title just briefly.
    intro = max(rows[0][0][1] - _LEAD_SECONDS, min(rows[0][0][1], 1.0))
    ass = _HEADER
    ass += _event(0, intro, "Title", f"{{\\pos(960,470)\\fad(300,300)}}{_plain(censored(title))}")
    ass += _event(0, intro, "Small", f"{{\\pos(960,620)\\fad(300,300)}}{_plain(artist)}")
    free = intro
    for blocks in _sections(rows):
        ass += _section_events(blocks, free)
        free = max(row[-1][2] for block in blocks for row in block) + _LINGER_SECONDS
    return ass
