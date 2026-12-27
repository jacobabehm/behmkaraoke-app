# Installs BehmKaraoke for this Windows account, or updates it. Songs and settings stay.
#   -Maker     also installs the karaoke maker (about 1.5 GB)
#   -NoReader  leaves out the tool that hides YouTube videos without lyrics
param([switch]$Maker, [switch]$NoReader)
$ErrorActionPreference = 'Stop'
$source = (Resolve-Path "$PSScriptRoot\..\..").Path
$target = "$env:LOCALAPPDATA\BehmKaraoke"

function Step($text) { Write-Host "`n$text" -ForegroundColor Cyan }
function Update-Path {
  $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' +
    [Environment]::GetEnvironmentVariable('Path', 'User')
}
function Install-Tool($command, $id) {
  if (Get-Command $command -ErrorAction SilentlyContinue) { return }
  Step "Installing $id"
  winget install --id $id --exact --source winget --silent --accept-source-agreements --accept-package-agreements
  Update-Path
}

if (-not (Get-Command winget -ErrorAction SilentlyContinue)) {
  throw 'Windows is missing "App Installer". Get it from the Microsoft Store, then try again.'
}
Install-Tool uv astral-sh.uv
Install-Tool ffmpeg Gyan.FFmpeg
Install-Tool deno DenoLand.Deno
if (-not $NoReader -and -not (Test-Path "$env:ProgramFiles\Tesseract-OCR\tesseract.exe")) {
  Install-Tool tesseract UB-Mannheim.TesseractOCR
}
foreach ($tool in 'uv', 'ffmpeg', 'deno') {
  if (-not (Get-Command $tool -ErrorAction SilentlyContinue)) { throw "$tool could not be installed." }
}

if ($source -ne $target) {
  Step "Copying BehmKaraoke to $target"
  robocopy $source $target /MIR /XD .venv .git __pycache__ /NFL /NDL /NJH /NJS | Out-Null
  if ($LASTEXITCODE -ge 8) { throw 'Copying failed. Close BehmKaraoke first, then try again.' }
}
Step 'Installing what it needs'
Push-Location $target
try {
  # Not simply the newest Python: the packages in uv.lock are ready-made up to this one.
  uv sync --locked --no-dev --python 3.14
  if ($LASTEXITCODE) { throw 'That failed. The lines above say why.' }
} finally { Pop-Location }
New-Item -ItemType Directory -Force "$HOME\pikaraoke-songs" | Out-Null

Step 'Adding it to the Start menu and the desktop'
$shell = New-Object -ComObject WScript.Shell
foreach ($folder in [Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('Desktop')) {
  $link = $shell.CreateShortcut("$folder\BehmKaraoke.lnk")
  $link.TargetPath = "$target\.venv\Scripts\pythonw.exe"
  $link.Arguments = "`"$target\scripts\windows\BehmKaraoke.pyw`""
  $link.WorkingDirectory = $target
  $link.IconLocation = "$target\scripts\windows\BehmKaraoke.ico"
  $link.Save()
}

# Phones reach the app through this. Home and guest networks both, so any profile.
if (-not (Get-NetFirewallRule -DisplayName BehmKaraoke -ErrorAction SilentlyContinue)) {
  Step 'Letting phones in. Windows asks for permission.'
  $rule = "New-NetFirewallRule -DisplayName BehmKaraoke -Direction Inbound -Action Allow -Protocol TCP -LocalPort 5555 -RemoteAddress LocalSubnet"
  try { Start-Process powershell -Verb RunAs -Wait -WindowStyle Hidden -ArgumentList '-NoProfile', '-Command', $rule }
  catch { Write-Warning 'Phones cannot connect until port 5555 is allowed in Windows Firewall.' }
}
if ($Maker) { & "$target\scripts\windows\install-karaoke-maker.ps1" }
Step 'Done. Open BehmKaraoke from the Start menu.'
