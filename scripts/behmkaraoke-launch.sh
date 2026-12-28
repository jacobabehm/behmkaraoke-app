#!/bin/bash
# Starts BehmKaraoke without a terminal and opens its window: the performer screen,
# with the controls sliding in from the side. Closing that window stops BehmKaraoke,
# and quitting BehmKaraoke closes the window. When it is already open, goes to it.
set -u
project="$(cd "$(dirname "$(readlink -f "$0")")/.." && pwd)"
config="$HOME/.config/behmkaraoke/config.ini"
data="$HOME/.behmkaraoke"
log="$data/behmkaraoke.log"
port="${BEHMKARAOKE_PORT:-5555}"
url="http://localhost:$port"
app=""
window=""

running() { curl -s -m 2 "$url/console" | grep -q BehmKaraoke; }

complain() {
  notify-send -u critical "BehmKaraoke did not start" "$1"
  exit 1
}

# Its own browser profile, so the window is its own process and can be waited for.
# No extensions: one that opens a welcome tab would keep the browser alive after the
# window closes, and BehmKaraoke would never stop.
open_window() {
  exec "$browser" --user-data-dir="$data/controls" --app="$url/splash?window=main" \
    --ozone-platform-hint=auto --autoplay-policy=no-user-gesture-required \
    --disable-extensions \
    --no-first-run --no-default-browser-check --disable-session-crashed-bubble \
    --disable-features=Translate --password-store=basic >/dev/null 2>&1
}

stop_everything() {
  [ -n "$window" ] && kill "$window" 2>/dev/null
  if [ -n "$app" ] && kill "$app" 2>/dev/null; then
    for _ in $(seq 20); do kill -0 "$app" 2>/dev/null || return; sleep 0.5; done
    kill -KILL "$app"
  fi
}

browser="$(command -v chromium || command -v google-chrome-stable || command -v google-chrome)" ||
  complain "It needs Chromium or Google Chrome."
mkdir -p "$data"
if running; then
  # The oldest match is the browser itself; the rest are its helpers.
  if open="$(pgrep -of -- "--user-data-dir=$data/controls")"; then
    hyprctl dispatch "hl.dsp.focus({ window = \"pid:$open\" })" >/dev/null 2>&1
    exit 0
  fi
  open_window
fi
curl -s -m 2 -o /dev/null "$url" &&
  complain "Another program is using its port. Close that one first."

trap stop_everything EXIT
trap 'exit 0' TERM INT HUP
[ -f "$log" ] && mv "$log" "$log.old"
(umask 077; : > "$log")
# Without Hyprland the app would open a performer screen of its own as well.
headless=()
[ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] || headless=(--headless)
BEHMKARAOKE_LAUNCHER=1 "$project/.venv/bin/behmkaraoke" "${headless[@]}" --config-file-path "$config" --port "$port" >> "$log" 2>&1 < /dev/null &
app=$!
# Checking for a yt-dlp update can take a while on a slow connection.
for _ in $(seq 180); do
  running && break
  kill -0 "$app" 2>/dev/null || complain "The reason is in $log"
  sleep 0.5
done
running || complain "It is taking too long. The log is $log"

open_window &
window=$!
wait -n "$app" "$window"
# "Restart BehmKaraoke" in Settings ends the app with this code. Begin again from the top.
if [ $? = 75 ]; then
  trap - EXIT
  kill "$window" 2>/dev/null
  for _ in $(seq 20); do kill -0 "$window" 2>/dev/null || break; sleep 0.25; done
  kill -KILL "$window" 2>/dev/null
  "$project/.venv/bin/python" "$project/scripts/update.py" "$data" >> "$log" 2>&1
  exec "$0"
fi
