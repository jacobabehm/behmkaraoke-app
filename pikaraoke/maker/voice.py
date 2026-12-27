"""Pick the voice out of a recording with a model tuned for voices only.

Run by lib/karaoke_maker.py with the maker's own Python, which has demucs; the app does not.
Usage: voice.py model.safetensors recording.wav vocals.wav

The demucs command can only load this model together with three others for drums, bass and
the rest, at four times the work. Alone it takes as long as the standard model and leaves
about half a dB more of the band in place.
"""

import sys

import torch
import torchaudio
from demucs.apply import BagOfModels, apply_model
from demucs.hf import load_safetensors_model


def main(model_path: str, recording_path: str, vocals_path: str) -> None:
    model = BagOfModels([load_safetensors_model(model_path)]).eval()
    recording, rate = torchaudio.load(recording_path)
    mono = recording.mean(0)
    level, spread = mono.mean(), mono.std() + 1e-8
    with torch.no_grad():
        parts = apply_model(
            model, ((recording - level) / spread)[None], device="cpu", overlap=0.25, progress=True
        )[0]
    vocals = parts[model.sources.index("vocals")] * spread + level
    torchaudio.save(vocals_path, vocals, rate)


if __name__ == "__main__":
    main(*sys.argv[1:])
