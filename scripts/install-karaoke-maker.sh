#!/bin/bash
# Installs the tools behind "Make a karaoke version" (about 1.5 GB), apart from the app.
set -euo pipefail
venv="$HOME/.behmkaraoke/maker-venv"
mkdir -p "$(dirname "$venv")"
[ -x "$venv/bin/python" ] || uv venv --python 3.12 "$venv"
# torch 2.5 is the last line that torchaudio can load and save WAV files with by itself.
UV_TORCH_BACKEND=cpu uv pip install --python "$venv/bin/python" \
  "torch==2.5.1" "torchaudio==2.5.1" "numpy<2.3" demucs soundfile
# The part of demucs' fine-tuned model that finds voices, without its three other parts.
model="$HOME/.behmkaraoke/maker-voice.safetensors"
sum=68854b0d7c2b3274723b5761f6fd9f5aec5f1bcd3f0de7c1669546fdb7871b7c
if ! echo "$sum  $model" | sha256sum --check --status 2>/dev/null; then
  curl -fL -o "$model.part" \
    https://huggingface.co/adefossez/HTDemucs-ft/resolve/main/04573f0d.safetensors
  echo "$sum  $model.part" | sha256sum --check --quiet
  mv "$model.part" "$model"
fi
