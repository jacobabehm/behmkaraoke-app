#!/bin/bash
# Packs what is committed into BehmKaraoke-Windows.zip. Unpack it on Windows and
# double-click scripts\windows\Install.cmd.
set -euo pipefail
cd "$(dirname "$(readlink -f "$0")")/../.."
out="${1:-$PWD/BehmKaraoke-Windows.zip}"
git archive --format=zip --prefix=BehmKaraoke/ -o "$out" HEAD
echo "$out"
