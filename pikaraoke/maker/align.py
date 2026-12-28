"""Time every lyric word against an isolated voice, the whole song in one go.

Run by lib/karaoke_maker.py with the maker's own Python, which has torch; the app does not.
Usage: align.py vocals.wav lines.json words.json

Published line times can be seconds off, so they only serve to throw out a bad match.
Fitting all lines at once also keeps the last word of a line from drifting into the next.
"""

import json
import sys

import torch
import torchaudio

_RATE = 16000
_FRAME = 320  # samples per step of the model
# The model compares every moment with every other, so a long song is heard in pieces,
# each with some of its surroundings.
_PIECE, _AROUND = 20 * _RATE, 2 * _RATE
_MIN_CONFIDENCE = 0.3
# How far outside its published time a line may be sung before the match is not believed.
_EARLY, _LATE = 3.0, 0.5


def listen(model, audio: torch.Tensor) -> torch.Tensor:
    """How likely each letter is at each step of the song."""
    heard = []
    for begin in range(0, audio.shape[1], _PIECE):
        before = min(begin, _AROUND)
        piece = audio[:, begin - before : begin + _PIECE + _AROUND]
        # A scrap at the very end is too little for the model to work with.
        piece = torch.nn.functional.pad(piece, (0, max(_RATE - piece.shape[1], 0)))
        with torch.inference_mode():
            letters = torch.log_softmax(model(piece)[0], -1)
        heard.append(letters[:, before // _FRAME :][:, : _PIECE // _FRAME])
        done = min(begin + _PIECE, audio.shape[1]) * 100 // audio.shape[1]
        print(f"{done}%|", file=sys.stderr, flush=True)
    return torch.cat(heard, 1)


def align(heard: torch.Tensor, labels: dict, words: list[str]) -> list[tuple | None]:
    """(start, end, confidence) in seconds per word, None for one without letters, like 99."""
    targets: list[int] = []
    owner: list[int | None] = []
    for i, word in enumerate(words):
        tokens = [labels[c] for c in word.upper() if c in labels and c not in "-|"]
        if targets and tokens:
            targets.append(labels["|"])
            owner.append(None)
        targets += tokens
        owner += [i] * len(tokens)
    # Repeated letters need a blank between them, hence the margin.
    if not targets or heard.shape[1] <= len(targets) * 1.5:
        return [None] * len(words)
    path, scores = torchaudio.functional.forced_align(heard, torch.tensor([targets]), blank=0)
    spans = torchaudio.functional.merge_tokens(path[0], scores[0].exp())
    step = _FRAME / _RATE
    letters: dict[int, list] = {}
    for span, i in zip(spans, owner):
        if i is not None:
            letters.setdefault(i, []).append(span)
    return [
        (
            (
                letters[i][0].start * step,
                letters[i][-1].end * step,
                round(sum(span.score for span in letters[i]) / len(letters[i]), 2),
            )
            if i in letters
            else None
        )
        for i in range(len(words))
    ]


def confidence(times: list[tuple | None]) -> float:
    return 0 if None in times else sum(score for _, _, score in times) / len(times)


def line_times(heard: torch.Tensor, labels: dict, line: dict, times: list) -> list | None:
    """The line's times out of the whole song's, or the best to be had without them."""
    if line["start"] is None:  # nobody knows when it is sung, so there is nothing to check
        return None if None in times else times
    earliest, latest = line["start"] - _EARLY, line["until"] + _LATE
    if None not in times and earliest <= times[0][0] <= latest:
        return times
    # Something else in the song sounded more like it. Look only where it should be.
    first = max(int(earliest * _RATE / _FRAME), 0)
    window = heard[:, first : int(latest * _RATE / _FRAME)].contiguous()
    alone = align(window, labels, line["text"].split())
    if confidence(alone) < _MIN_CONFIDENCE:
        return None
    return [(a + first * _FRAME / _RATE, b + first * _FRAME / _RATE, c) for a, b, c in alone]


def main(vocals: str, lines_path: str, output_path: str) -> None:
    bundle = torchaudio.pipelines.WAV2VEC2_ASR_BASE_960H
    model = bundle.get_model().eval()
    labels = {c: i for i, c in enumerate(bundle.get_labels())}
    audio, rate = torchaudio.load(vocals)
    audio = torchaudio.functional.resample(audio.mean(0, keepdim=True), rate, _RATE)
    with open(lines_path, encoding="utf-8") as f:
        lines = json.load(f)
    words = [word for line in lines for word in line["text"].split()]
    heard = listen(model, audio)
    whole = iter(align(heard, labels, words))
    for line in lines:
        words = line["text"].split()
        times = line_times(heard, labels, line, [next(whole) for _ in words])
        line["words"] = times and [(word, *time) for word, time in zip(words, times)]
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(lines, f)


if __name__ == "__main__":
    main(*sys.argv[1:])
