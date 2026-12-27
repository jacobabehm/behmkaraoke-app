# Installs the tools behind "Make a karaoke version" (about 1.5 GB), apart from the app.
# The Linux counterpart, with the reasons for these versions, is scripts/install-karaoke-maker.sh.
$ErrorActionPreference = 'Stop'
# A window opened before BehmKaraoke was installed does not know where uv is yet.
$env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
  [Environment]::GetEnvironmentVariable('Path', 'User')
$data = "$env:APPDATA\behmkaraoke"
$python = "$data\maker-venv\Scripts\python.exe"
New-Item -ItemType Directory -Force $data | Out-Null
if (-not (Test-Path $python)) { uv venv --python 3.12 "$data\maker-venv" }
$env:UV_TORCH_BACKEND = 'cpu'
uv pip install --python $python 'torch==2.5.1' 'torchaudio==2.5.1' 'numpy<2.3' demucs soundfile
if ($LASTEXITCODE) { throw 'That failed. The lines above say why.' }
$model = "$data\maker-voice.safetensors"
$sum = '68854b0d7c2b3274723b5761f6fd9f5aec5f1bcd3f0de7c1669546fdb7871b7c'
if (-not (Test-Path $model) -or (Get-FileHash $model).Hash -ne $sum) {
  curl.exe -fL -o "$model.part" https://huggingface.co/adefossez/HTDemucs-ft/resolve/main/04573f0d.safetensors
  if ((Get-FileHash "$model.part").Hash -ne $sum) { throw 'The voice model did not arrive in one piece. Try again.' }
  Move-Item -Force "$model.part" $model
}
