"""Makes a karaoke video from a studio recording: removes the voice, times the lyrics.

The heavy tools live in their own Python environment (scripts/install-karaoke-maker.sh)
so the app itself does not have to carry torch.
"""

import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
from collections.abc import Callable

from gevent import spawn

from pikaraoke.lib.duplicates import core_words
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.get_platform import get_data_directory, is_windows
from pikaraoke.lib.guide_vocal import TRACK_NAME
from pikaraoke.lib.lyric_video import build_subtitles, parse_lrc, silence_needed
from pikaraoke.lib.metadata_parser import sanitize_filename
from pikaraoke.lib.search_ranking import rank
from pikaraoke.lib.spare_time import (
    spare_time_options,
    spare_time_prefix,
    stop_with_children,
)
from pikaraoke.lib.youtube_dl import SearchResult, get_search_results, yt_dlp_cmd

_LYRICS_API = "https://lrclib.net/api"
_LYRICS_TIMEOUT = 20
# Lyrics timed to a different edit would drift, so lengths have to agree this closely.
_MAX_LENGTH_DIFFERENCE = 2.0
_NOT_THE_RECORD = re.compile(r"karaoke|instrumental|\blive\b|cover|reaction|lesson", re.IGNORECASE)
_PERCENT = re.compile(r"(\d+)%\|")
_TOOLS = os.path.join(os.path.dirname(__file__), "..", "maker")
# The font the lyrics are measured for. Only Linux with GNOME brings it along.
_FONT = os.path.join(_TOOLS, "fonts", "AdwaitaSans-Regular.ttf")
_INSTALLER = "scripts/install-karaoke-maker.sh"
_INSTALLER_WINDOWS = r"scripts\windows\install-karaoke-maker.ps1"
_ALIGN_SCRIPT = os.path.join(_TOOLS, "align.py")
_BACKING_SCRIPT = os.path.join(_TOOLS, "backing.py")
_VOICE_SCRIPT = os.path.join(_TOOLS, "voice.py")


class MakerError(Exception):
    """A failure whose message is meant for the host."""


def _lyrics_get(path: str, **params: str) -> dict | list:
    # Imported late: loading it before gevent patches ssl breaks every HTTPS call.
    import requests

    try:
        response = requests.get(f"{_LYRICS_API}/{path}", params=params, timeout=_LYRICS_TIMEOUT)
        response.raise_for_status()
        return response.json()
    except requests.RequestException as e:
        logging.error(f"Lyrics lookup failed: {e}")
        raise MakerError("The lyrics service is not responding. Try again in a minute.") from e


def match_recordings(
    videos: list[SearchResult], lyrics: list[dict], artist: str, title: str, limit: int = 4
) -> list[dict]:
    """Recordings of the song that some set of timed lyrics fits, best first."""
    wanted = core_words(title)
    timed = [entry for entry in lyrics if entry.get("syncedLyrics") and entry.get("duration")]
    choices = []
    for video in rank(videos, f"{artist} {title}", want_karaoke=False, limit=len(videos)):
        if _NOT_THE_RECORD.search(video.title) or not wanted <= core_words(video.title):
            continue
        fit = min(timed, key=lambda e: abs(e["duration"] - video.seconds), default=None)
        if fit is None or abs(fit["duration"] - video.seconds) > _MAX_LENGTH_DIFFERENCE:
            continue
        choices.append(
            {
                "video_id": video.video_id,
                "lyrics_id": fit["id"],
                "title": video.title,
                "channel": video.channel,
                "duration": video.duration,
            }
        )
    return choices[:limit]


class KaraokeMaker:
    """Makes one video at a time, on whatever processor time the show leaves over."""

    def __init__(
        self,
        songs_dir: Callable[[], str],
        events: EventSystem,
    ) -> None:
        self._songs_dir = songs_dir
        self._events = events
        self._lock = threading.Lock()
        self._process: subprocess.Popen | None = None
        self._cancelled = False
        self._job: dict | None = None

    @staticmethod
    def _python() -> str:
        where = ("Scripts", "python.exe") if is_windows() else ("bin", "python")
        return os.path.join(get_data_directory(), "maker-venv", *where)

    @property
    def busy(self) -> bool:
        return self._job is not None and self._job["state"] == "working"

    def status(self) -> dict:
        return {
            "installed": os.path.exists(self._python()),
            "installer": _INSTALLER_WINDOWS if is_windows() else _INSTALLER,
            "job": self._job,
        }

    def find(self, artist: str, title: str) -> list[dict]:
        """Recordings the host can choose from. Raises MakerError when there are none."""
        queries = (f"{artist} {title}", f"{artist} {title} remastered audio")
        # Not ThreadPoolExecutor: it holds a lock while starting a worker, and launching yt-dlp
        # needs that same lock, so under gevent the whole app deadlocks.
        lyrics = spawn(_lyrics_get, "search", track_name=title, artist_name=artist)
        searches = [spawn(get_search_results, query) for query in queries]
        try:
            videos = {v.video_id: v for search in searches for v in search.get()}
        except subprocess.SubprocessError as e:
            raise MakerError("YouTube is not responding. Try again in a minute.") from e
        entries = lyrics.get()
        if not any(entry.get("syncedLyrics") for entry in entries):
            raise MakerError("No timed lyrics exist for that song. Check the spelling.")
        choices = match_recordings(list(videos.values()), entries, artist, title)
        if not choices:
            raise MakerError("Found lyrics, but no studio recording of the same length.")
        return choices

    def _output_path(self, artist: str, title: str) -> str:
        name = sanitize_filename(f"{artist} - {title} (BehmKaraoke Version)")
        return os.path.join(self._songs_dir(), f"{name}.mp4")

    def make(self, artist: str, title: str, video_id: str, lyrics_id: int) -> None:
        """Start making a song. Raises MakerError if it cannot start."""
        output = self._output_path(artist, title)
        with self._lock:
            if self.busy:
                raise MakerError("Another song is being made. Wait for it to finish.")
            if not os.path.exists(self._python()):
                raise MakerError("The karaoke maker is not installed on this computer.")
            if os.path.exists(output):
                raise MakerError("We already made that song. Delete it first to make it again.")
            self._cancelled = False
            self._job = {
                "name": f"{artist} - {title}",
                "state": "working",
                "step": "Starting",
                "progress": 0,
                "error": "",
            }
        threading.Thread(
            target=self._run, args=(artist, title, video_id, lyrics_id, output), daemon=True
        ).start()

    def cancel(self) -> None:
        """Stop the current job and everything it started."""
        self._cancelled = True
        process = self._process
        if process and process.poll() is None:
            stop_with_children(process)

    def _run(self, artist: str, title: str, video_id: str, lyrics_id: int, output: str) -> None:
        job = self._job
        try:
            # On disk rather than in /tmp, which is memory here: the audio is large.
            with tempfile.TemporaryDirectory(dir=get_data_directory(), prefix="making-") as work:
                self._build(work, artist, title, video_id, lyrics_id)
                shutil.move(os.path.join(work, "video.mp4"), output)
            self._update(state="done", step="Added to the library", progress=100)
            self._events.emit("song_downloaded", output, "")
            self._events.emit("notification", f"New karaoke version: {job['name']}", "success")
        except MakerError as e:
            self._update(state="cancelled" if self._cancelled else "failed", error=str(e))
        except Exception:
            logging.exception(f"Making {job['name']} failed")
            self._update(state="failed", error="Something went wrong. The log has the details.")
        finally:
            self._process = None

    def _build(self, work: str, artist: str, title: str, video_id: str, lyrics_id: int) -> None:
        path = lambda name: os.path.join(work, name)
        entry = _lyrics_get(f"get/{lyrics_id}")
        lines = parse_lrc(entry["syncedLyrics"] or "", entry["duration"])
        if not lines:
            raise MakerError("Those lyrics turned out to be empty. Pick another recording.")
        with open(path("lines.json"), "w", encoding="utf-8") as f:
            json.dump(lines, f)

        url = f"https://www.youtube.com/watch?v={video_id}"
        self._step("Downloading the recording", 0, 3)
        self._execute([*yt_dlp_cmd, "-q", "-f", "ba", "-o", path("source.audio"), url])
        convert = ["-i", path("source.audio"), "-ar", "44100", "-ac", "2", path("source.wav")]
        self._execute(["ffmpeg", "-v", "error", *convert])

        self._step("Removing the voice", 3, 80)
        vocals = path("vocals.wav")
        self._execute(self._voice_command(work, path("source.wav"), vocals))
        if not os.path.exists(vocals):
            vocals = path("stems/htdemucs/source/vocals.wav")
        parts = [path("source.wav"), vocals, path("backing.wav")]
        self._execute([self._python(), _BACKING_SCRIPT, *parts])

        self._step("Timing the words", 80, 88)
        self._execute(
            [self._python(), _ALIGN_SCRIPT, vocals, path("lines.json"), path("words.json")]
        )
        with open(path("words.json"), encoding="utf-8") as f:
            lines = json.load(f)
        silence = silence_needed(lines)
        subtitles = build_subtitles(lines, title, artist, silence)
        with open(path("lyrics.ass"), "w", encoding="utf-8") as f:
            f.write(subtitles)
        shutil.copy(_FONT, work)

        self._step("Drawing the video", 88, 99)
        background = ["-f", "lavfi", "-i", "color=0x14131a:s=1920x1080:r=25"]
        video = ["-c:v", "libx264", "-preset", "ultrafast", "-crf", "20", "-pix_fmt", "yuv420p"]
        audio = ["-c:a", "aac", "-b:a", "256k", "-movflags", "+faststart"]
        # The voice goes along as a second track, for the "Guide vocal" slider.
        music = [
            "-i",
            path("backing.wav"),
            "-i",
            vocals,
            "-vf",
            "ass=lyrics.ass:fontsdir=.",
            "-shortest",
        ]
        music += ["-map", "0:v", "-map", "1:a", "-map", "2:a"]
        music += ["-af", f"adelay={round(silence * 1000)}:all=1"]
        music += ["-metadata:s:a:1", f"handler_name={TRACK_NAME}", "-disposition:a:1", "0"]
        self._execute(
            ["ffmpeg", "-v", "error", *background, *music, *video, *audio, "video.mp4"], cwd=work
        )

    def _voice_command(self, work: str, recording: str, vocals: str) -> list[str]:
        """The tuned model where it is installed, or else the one demucs brings itself."""
        model = os.path.join(get_data_directory(), "maker-voice.safetensors")
        if os.path.exists(model):
            return [self._python(), _VOICE_SCRIPT, model, recording, vocals]
        options = ["-m", "demucs", "--two-stems", "vocals", "-n", "htdemucs", "-d", "cpu"]
        # Louder or quieter by any amount, the voice would no longer cancel out.
        options += ["--float32", "--clip-mode", "none", "-o", os.path.join(work, "stems")]
        return [self._python(), *options, recording]

    def _update(self, **changes) -> None:
        """Change the job and tell the open pages, but only when there is news."""
        if changes.items() <= self._job.items():
            return
        self._job.update(changes)
        self._events.emit("maker_update", dict(self._job))

    def _step(self, name: str, start: int, end: int) -> None:
        self._span = (start, end)
        self._update(step=name, progress=start)

    def _execute(self, command: list[str], cwd: str | None = None) -> None:
        """Run one tool in spare processor time, following any progress bar it prints."""
        if self._cancelled:
            raise MakerError("Cancelled")
        process = subprocess.Popen(
            [*spare_time_prefix(), *command],
            cwd=cwd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
            **spare_time_options(),
        )
        self._process = process
        start, end = self._span
        recent: list[str] = []
        for line in process.stderr:
            if match := _PERCENT.search(line):
                self._update(progress=round(start + (end - start) * int(match[1]) / 100))
            elif line.strip():
                recent = [*recent[-19:], line.strip()]
        if process.wait() == 0:
            return
        if self._cancelled:
            raise MakerError("Cancelled")
        logging.error(f"{command[0]} failed while making a song:\n" + "\n".join(recent))
        raise MakerError(f"{self._job['step']} failed. The log has the details.")
