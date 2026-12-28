"""Finds the beats of a song, for what moves behind its lyrics.

Runs with the maker's own Python, which has torch; the app does not.
"""

import json
import sys

import torch
import torchaudio

RATE = 22050
_HOP = 441  # 50 measurements a second
_STEPS = RATE // _HOP
_FASTEST, _SLOWEST = 0.3, 1.0  # seconds between two beats
_USUAL = 0.5


def attacks(audio: torch.Tensor) -> torch.Tensor:
    """How much new sound starts at each step, which is where the drums and chords are."""
    spectrum = torch.stft(audio, 1024, _HOP, window=torch.hann_window(1024), return_complex=True)
    loud = torch.log1p(10 * spectrum.abs())
    rise = torch.nn.functional.pad((loud[:, 1:] - loud[:, :-1]).clamp(min=0).mean(0), (1, 0))
    around = 2 * _STEPS + 1
    usual = torch.nn.functional.avg_pool1d(
        rise[None, None], around, 1, _STEPS, count_include_pad=False
    )[0, 0]
    rise = (rise - usual).clamp(min=0)
    return rise / (rise.std() + 1e-6)


def _repeats(rise: torch.Tensor, center: float, width: float) -> torch.Tensor:
    """How well the song repeats itself after each possible beat, favoring `center` seconds."""
    lags = torch.arange(int(_FASTEST * _STEPS), int(_SLOWEST * _STEPS) + 1)
    size = 2 * rise.shape[-1]
    power = torch.fft.rfft(rise, size).abs() ** 2
    match = torch.fft.irfft(power, size)[..., lags]
    return match * torch.exp(-0.5 * (torch.log2(lags / _STEPS / center) / width) ** 2)


def beat_lengths(rise: torch.Tensor) -> torch.Tensor:
    """Steps between beats, at every step, since not every song keeps one tempo."""
    first = int(_FASTEST * _STEPS)
    overall = (int(_repeats(rise, _USUAL, 0.6).argmax()) + first) / _STEPS
    window, every = 10 * _STEPS, _STEPS
    padded = torch.nn.functional.pad(rise, (window // 2, window // 2 + every))
    pieces = padded.unfold(0, window, every)
    # Close to the song's own tempo, so that it does not flip between half and double.
    local = _repeats(pieces, overall, 0.25).argmax(-1) + first
    around = torch.nn.functional.pad(local[None, None].float(), (3, 3), mode="replicate")[0, 0]
    steady = around.unfold(0, 7, 1).median(-1).values
    return steady.repeat_interleave(every)[: len(rise)]


def find_beats(audio: torch.Tensor) -> list[float]:
    """The beats of a song in seconds: a steady pulse that falls on as many attacks as it can."""
    rise = attacks(audio)
    if len(rise) < 4 * _STEPS or not rise.any():
        return []
    lengths = beat_lengths(rise).tolist()
    score, before = rise.clone(), [-1] * len(rise)
    for t in range(len(rise)):
        length = lengths[t]
        first, last = t - int(2 * length), t - int(length / 2)
        if last <= 0:
            continue
        first = max(first, 0)
        gaps = (t - torch.arange(first, last)) / length
        reached = score[first:last] - 60 * torch.log(gaps) ** 2
        best = int(reached.argmax())
        if reached[best] > 0:
            score[t] += reached[best]
            before[t] = first + best
    t = len(rise) - _STEPS + int(score[-_STEPS:].argmax())
    beats = []
    while t >= 0:
        beats.append(t / _STEPS)
        t = before[t]
    return beats[::-1]


def main(music: str, output_path: str) -> None:
    audio, rate = torchaudio.load(music)
    beats = find_beats(torchaudio.functional.resample(audio.mean(0), rate, RATE))
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(beats, f)


if __name__ == "__main__":
    main(*sys.argv[1:])
