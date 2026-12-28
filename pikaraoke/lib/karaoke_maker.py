"""Makes a karaoke video from a studio recording: removes the voice, times the lyrics.

The heavy tools live in their own Python environment (scripts/install-karaoke-maker.sh)
so the app itself does not have to carry torch.
"""

import contextlib
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable

import ffmpeg
from gevent import spawn

from pikaraoke.lib.duplicates import core_words
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.get_platform import get_data_directory, is_windows
from pikaraoke.lib.guide_vocal import TRACK_NAME, has_guide_vocal
from pikaraoke.lib.lyric_video import (
    edited_lines,
    pack,
    parse_lrc,
    place_unmatched,
    silence_needed,
    to_lrc,
    unpack,
    unpack_beats,
)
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
_HOMEMADE = "(BehmKaraoke Version)"
# Added silence and a slightly different edit make a video this much longer than its lyrics.
_SAME_RECORDING = (-_MAX_LENGTH_DIFFERENCE - 0.5, 8.5)
_PERCENT = re.compile(r"(\d+)%\|")
_TOOLS = os.path.join(os.path.dirname(__file__), "..", "maker")
_INSTALLER = "scripts/install-karaoke-maker.sh"
_INSTALLER_WINDOWS = r"scripts\windows\install-karaoke-maker.ps1"
_ALIGN_SCRIPT = os.path.join(_TOOLS, "align.py")
_BEATS_SCRIPT = os.path.join(_TOOLS, "beats.py")
_BACKING_SCRIPT = os.path.join(_TOOLS, "backing.py")
_VOICE_SCRIPT = os.path.join(_TOOLS, "voice.py")
# Where the time of every word is kept in a song.
WORDS_TAG = "description"


def is_homemade(path: str) -> bool:
    """Whether the karaoke maker made this song, going by its name."""
    return _HOMEMADE in os.path.basename(path)


def _kept_words(path: str) -> tuple[str, float]:
    """What pack() stored in a homemade song, and the length of the song."""
    if not is_homemade(path):
        return "", 0.0
    try:
        about = ffmpeg.probe(path)["format"]
    except ffmpeg.Error:
        return "", 0.0
    return about.get("tags", {}).get(WORDS_TAG, ""), float(about["duration"])


def timed_words(path: str) -> list[dict]:
    """The lines of a homemade song with the time of every word. None are kept in those
    from before the performer screen drew the words: their picture shows them.
    """
    return unpack(*_kept_words(path))


def song_beats(path: str) -> list[float]:
    """When the beats of a homemade song fall, in seconds."""
    return unpack_beats(_kept_words(path)[0])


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


def _encoded(silence: float) -> list[str]:
    """How to write the sound, moved along with the words."""
    return ["-af", f"adelay={round(silence * 1000)}:all=1", "-c:a", "aac", "-b:a", "256k"]


class KaraokeMaker:
    """Makes one video at a time, on whatever processor time the show leaves over."""

    def __init__(
        self,
        songs_dir: Callable[[], str],
        events: EventSystem,
        is_playing: Callable[[str], bool] = lambda path: False,
    ) -> None:
        self._songs_dir = songs_dir
        self._is_playing = is_playing
        # The lyrics somebody is editing, by song, with the times the page does not show.
        self._lyrics: dict[str, list[dict]] = {}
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
        name = sanitize_filename(f"{artist} - {title} {_HOMEMADE}")
        return os.path.join(self._songs_dir(), f"{name}.mp4")

    def make(
        self,
        artist: str,
        title: str,
        video_id: str,
        lyrics_id: int,
        on_done: Callable[[str], object] = lambda path: None,
    ) -> None:
        """Start making a song. Raises MakerError if it cannot start.

        `on_done` gets the path of the song once it is in the library.
        """
        output = self._output_path(artist, title)
        if os.path.exists(output):
            raise MakerError("We already made that song. Delete it first to make it again.")

        def job(work: str) -> None:
            self._build(work, artist, title, video_id, lyrics_id)
            shutil.move(os.path.join(work, "song.mp4"), output)
            self._update(state="done", step="Added to the library", progress=100)
            self._events.emit("song_downloaded", output, "")
            on_done(output)
            self._events.emit(
                "notification", f"New BehmKaraoke version: {self._job['name']}", "success"
            )

        self._start(f"{artist} - {title}", job)

    def lyrics_of(self, path: str, artist: str, title: str) -> tuple[str, bool]:
        """The lyrics of a homemade song, one line of singing per row, and whether they are its own.

        Otherwise they are published ones, or empty when nobody has them, so that the host can type them. Raises MakerError when
        the song cannot be changed.
        """
        if not has_guide_vocal(path):
            raise MakerError("This song has no guide vocal, so its lyrics can't be timed again.")
        about = ffmpeg.probe(path)["format"]
        length = float(about["duration"])
        tags = about.get("tags", {})
        lines = unpack(tags.get(WORDS_TAG, ""), length) or parse_lrc(tags.get("lyrics", ""), length)
        own = bool(lines)
        self._lyrics[path] = lines or self._published_lyrics(artist, title, length)
        return "\n".join(line["text"] for line in self._lyrics[path]), own

    def _published_lyrics(self, artist: str, title: str, length: float) -> list[dict]:
        """For songs made before the lyrics were kept in the video."""
        found = _lyrics_get("search", track_name=title, artist_name=artist)
        timed = [e for e in found if e.get("syncedLyrics") and e.get("duration")]
        if not timed:
            return []
        best = min(timed, key=lambda e: abs(length - e["duration"] - _SAME_RECORDING[1] / 4))
        lines = parse_lrc(best["syncedLyrics"], best["duration"])
        later = length - best["duration"]
        fits = _SAME_RECORDING[0] <= later <= _SAME_RECORDING[1]
        for line in lines:
            # A song that was cut has the same words, but at times nobody published.
            line["start"] = line["start"] + later if fits else None
            line["until"] = line["until"] + later if fits else None
        return lines

    def change_lyrics(self, path: str, artist: str, title: str, text: str) -> None:
        """Start giving a homemade song other words. Raises MakerError."""
        if path not in self._lyrics:  # restarted since the page was opened
            self.lyrics_of(path, artist, title)
        lines = edited_lines(self._lyrics[path], text)
        if not lines:
            raise MakerError("There are no lyrics to show.")

        def job(work: str) -> None:
            self._retime(work, path, lines)
            while self._is_playing(path):
                self._step("Waiting for the song to finish", 99, 99)
                if self._cancelled:
                    raise MakerError("Cancelled")
                time.sleep(1)
            self._put_in_place(os.path.join(work, "song.mp4"), path)
            self._lyrics.pop(path, None)
            self._update(state="done", step="The new lyrics are in", progress=100)
            self._events.emit("notification", f"New lyrics: {title}", "success")

        self._start(f"{artist} - {title}" if artist else title, job)

    @staticmethod
    def _put_in_place(video: str, path: str) -> None:
        """Swap the file in one go, keeping its age, so "newest" does not list it as new."""
        before = os.stat(path)
        arriving = f"{path}.part"
        try:
            shutil.move(video, arriving)
            os.utime(arriving, ns=(before.st_atime_ns, before.st_mtime_ns))
            os.replace(arriving, path)
        except OSError as e:
            with contextlib.suppress(OSError):
                os.remove(arriving)
            raise MakerError("Could not save the new video. The old one is still there.") from e

    def _start(self, name: str, job: Callable[[str], None]) -> None:
        with self._lock:
            if self.busy:
                raise MakerError("Another song is being made. Wait for it to finish.")
            if not os.path.exists(self._python()):
                raise MakerError("The karaoke maker is not installed on this computer.")
            self._cancelled = False
            self._job = {
                "name": name,
                "state": "working",
                "step": "Starting",
                "progress": 0,
                "error": "",
            }
        threading.Thread(target=self._run, args=(job,), daemon=True).start()

    def cancel(self) -> None:
        """Stop the current job and everything it started."""
        self._cancelled = True
        process = self._process
        if process and process.poll() is None:
            stop_with_children(process)

    def _run(self, job: Callable[[str], None]) -> None:
        try:
            # On disk rather than in /tmp, which is memory here: the audio is large.
            with tempfile.TemporaryDirectory(dir=get_data_directory(), prefix="making-") as work:
                job(work)
        except MakerError as e:
            self._update(state="cancelled" if self._cancelled else "failed", error=str(e))
        except Exception:
            logging.exception(f"Making {self._job['name']} failed")
            self._update(state="failed", error="Something went wrong. The log has the details.")
        finally:
            self._process = None

    def _build(
        self,
        work: str,
        artist: str,
        title: str,
        video_id: str,
        lyrics_id: int,
    ) -> None:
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
        # The voice goes along as a second track, for the "Guide vocal" slider.
        sound = ["-i", path("backing.wav"), "-i", vocals]
        sound += ["-map", "0:a", "-map", "1:a"]
        self._finish(work, lines, silence, sound, _encoded(silence))

    def _retime(self, work: str, song: str, lines: list[dict]) -> None:
        """Time other words to the voice in a homemade song, and store them with it."""
        path = lambda name: os.path.join(work, name)
        with open(path("lines.json"), "w", encoding="utf-8") as f:
            json.dump(lines, f)
        self._step("Reading the song", 0, 5)
        tracks = ["-map", "0:a:0", path("backing.wav"), "-map", "0:a:1", path("vocals.wav")]
        self._execute(["ffmpeg", "-v", "error", "-i", song, *tracks])
        self._step("Timing the words", 5, 60)
        files = [path("vocals.wav"), path("lines.json"), path("words.json")]
        self._execute([self._python(), _ALIGN_SCRIPT, *files])
        with open(path("words.json"), encoding="utf-8") as f:
            lines = json.load(f)
        length = float(ffmpeg.probe(song, select_streams="a")["streams"][0]["duration"])
        place_unmatched(lines, length)
        silence = silence_needed(lines)
        sound = ["-i", song, "-map", "0:a:0", "-map", "0:a:1"]
        # Untouched, the sound is as good as it was.
        encoding = _encoded(silence) if silence else ["-c:a", "copy"]
        self._finish(work, lines, silence, sound, encoding)

    def _finish(
        self,
        work: str,
        lines: list[dict],
        silence: float,
        sound: list[str],
        encoding: list[str],
    ) -> None:
        """Store the sound with its words as song.mp4. The performer screen draws the picture."""
        music, found = os.path.join(work, "backing.wav"), os.path.join(work, "beats.json")
        self._execute([self._python(), _BEATS_SCRIPT, music, found])
        with open(found, encoding="utf-8") as f:
            beats = json.load(f)
        self._step("Saving the song", self._span[1], 99)
        tracks = ["-metadata:s:a:1", f"handler_name={TRACK_NAME}", "-disposition:a:1", "0"]
        words = ["-map_metadata", "-1", "-metadata", f"lyrics={to_lrc(lines, silence)}"]
        words += [
            "-metadata",
            f"{WORDS_TAG}={pack(lines, silence, beats)}",
            "-movflags",
            "+faststart",
        ]
        command = ["ffmpeg", "-v", "error", *sound, *encoding, *tracks, *words, "song.mp4"]
        self._execute(command, cwd=work)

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
