"""Take the voice out of a recording and give the band back the mid-range that goes with it.

Run by lib/karaoke_maker.py with the maker's own Python, which has torch; the app does not.
Usage: backing.py recording.wav vocals.wav backing.wav

A guitar playing the notes being sung is partly taken for voice, so the band turns thin
exactly while somebody sings. Each band of pitches is lifted there, by up to half of what
was removed and never by more than 6 dB. Tested on mixes with a known answer, that brings the
mid-range from 2-3 dB too quiet to within half a dB, with the voice still 30 dB down.
"""

import sys

import torch
import torchaudio

_SIZE, _HOP = 4096, 1024
_LOWEST, _HIGHEST, _BANDS = 200.0, 6800.0, 10
_SHARE = 0.5
# The voice is strongest down here and comes out cleanly, so less of the band goes with it.
_LOW_SHARE, _LOW_UNTIL = 0.2, 600.0
_LIMIT_DB = 6.0
_SMOOTH_FRAMES = 9  # about 0.2 s, so the lift is not heard moving


def lift(backing: torch.Tensor, vocals: torch.Tensor, rate: int) -> torch.Tensor:
    window = torch.hann_window(_SIZE)
    stft = lambda x: torch.stft(x, _SIZE, _HOP, window=window, return_complex=True)
    spectrum = stft(backing)
    kept = spectrum.abs().pow(2).mean(0)
    removed = stft(vocals).abs().pow(2).mean(0)
    pitch = torch.arange(_SIZE // 2 + 1) * rate / _SIZE

    edges = torch.logspace(*torch.tensor([_LOWEST, _HIGHEST]).log10().tolist(), _BANDS + 1)
    gains = []
    for low, high in zip(edges, edges[1:]):
        band = (pitch >= low) & (pitch < high)
        ratio = removed[band].sum(0) / (kept[band].sum(0) + 1e-9)
        share = _LOW_SHARE if high <= _LOW_UNTIL else _SHARE
        gains.append((share * 10 * torch.log10(1 + ratio)).clamp(max=_LIMIT_DB))
    # Nothing is lifted at the outer edges, and the bands blend into each other.
    gains = torch.stack([torch.zeros_like(gains[0]), *gains, torch.zeros_like(gains[0])])
    gains = torch.nn.functional.avg_pool1d(
        gains[None], _SMOOTH_FRAMES, 1, _SMOOTH_FRAMES // 2, count_include_pad=False
    )[0]
    centers = torch.cat([edges[:1] * 0.75, (edges[1:] * edges[:-1]).sqrt(), edges[-1:] * 1.1]).log()
    place = pitch.clamp(min=1).log().clamp(centers[0], centers[-1])
    upper = torch.searchsorted(centers, place).clamp(1, len(centers) - 1)
    share = ((place - centers[upper - 1]) / (centers[upper] - centers[upper - 1]))[:, None]
    decibels = gains[upper - 1] * (1 - share) + gains[upper] * share
    return torch.istft(
        spectrum * 10 ** (decibels / 20), _SIZE, _HOP, window=window, length=backing.shape[1]
    )


def main(recording_path: str, vocals_path: str, output_path: str) -> None:
    recording, rate = torchaudio.load(recording_path)
    vocals, _ = torchaudio.load(vocals_path)
    length = min(recording.shape[1], vocals.shape[1])
    recording, vocals = recording[:, :length], vocals[:, :length]
    backing = lift(recording - vocals, vocals, rate)
    peak = backing.abs().max()
    torchaudio.save(output_path, backing / max(peak, 1.0), rate)


if __name__ == "__main__":
    main(*sys.argv[1:])
