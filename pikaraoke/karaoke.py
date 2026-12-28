"""Core karaoke engine for managing songs, queue, and playback."""

import logging
import os
import socket
import threading
import time
from typing import Any
from urllib.parse import urlencode, urlsplit

import qrcode
from flask_babel import _
from qrcode.image.pure import PyPNGImage

from pikaraoke.lib import restart
from pikaraoke.lib.backup import Backup
from pikaraoke.lib.download_manager import DownloadManager
from pikaraoke.lib.events import EventSystem
from pikaraoke.lib.favorites import Favorites
from pikaraoke.lib.ffmpeg import (
    get_ffmpeg_version,
    is_transpose_enabled,
)
from pikaraoke.lib.get_platform import (
    get_data_directory,
    get_os_version,
    get_platform,
)
from pikaraoke.lib.guest_wifi import GuestWifi
from pikaraoke.lib.guide_vocal import GuideVocals
from pikaraoke.lib.hold_music import HoldMusic
from pikaraoke.lib.idle_screen import IdleScreen
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.karaoke_maker import KaraokeMaker, is_homemade
from pikaraoke.lib.keep_awake import KeepAwake
from pikaraoke.lib.library import Library
from pikaraoke.lib.library_scanner import LibraryScanner, ScanResult
from pikaraoke.lib.lyric_video import LyricStyle, build_subtitles
from pikaraoke.lib.musicbrainz import spell_artist
from pikaraoke.lib.network import get_ip
from pikaraoke.lib.play_history_manager import PlayHistoryManager
from pikaraoke.lib.playback_controller import PlaybackController
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.queue_manager import QueueManager
from pikaraoke.lib.screens import ScreenManager
from pikaraoke.lib.song_manager import SongManager
from pikaraoke.lib.song_names import SongNames
from pikaraoke.lib.sound_output import SoundOutput
from pikaraoke.lib.updates import Updates
from pikaraoke.lib.url_prefix import append_base_path_to_url
from pikaraoke.lib.visuals import Visuals
from pikaraoke.lib.youtube_dl import get_youtubedl_version
from pikaraoke.lib.youtube_playlist import YouTubePlaylist
from pikaraoke.version import __version__ as VERSION

_URL_CHECK_SECONDS = 10


class Karaoke:
    """Main karaoke engine managing songs, queue, and playback.

    This class handles all core karaoke functionality including:
    - Song queue management
    - YouTube video downloading
    - Playback coordination via PlaybackController
    - User preferences
    - QR code generation

    Attributes:
        available_songs: List of available song file paths.
        queue_manager: Queue management for songs.
        playback_controller: Playback state and stream coordination.
        volume: Current volume level (0.0 to 1.0).
    """

    song_manager: SongManager
    queue_manager: QueueManager
    playback_controller: PlaybackController
    play_history: PlayHistoryManager

    now_playing_notification: str | None = None
    volume: float

    qr_code_path: str | None = None
    base_path: str = os.path.dirname(__file__)
    loop_interval: int = 500  # in milliseconds
    default_logo_path: str = os.path.join(base_path, "static", "images", "logo.png")
    default_bg_music_path: str = os.path.join(base_path, "static", "music")
    default_bg_video_path: str = os.path.join(base_path, "static", "video", "neon_waves.mp4")

    normalize_audio: bool
    show_splash_clock: bool

    # Download manager for serialized downloads
    download_manager: DownloadManager

    # Microphone manager for server-side mic passthrough

    # Event system and preferences
    events: EventSystem
    preferences: PreferenceManager

    def __init__(
        self,
        # Non-preference parameters (keep their own defaults)
        additional_ytdl_args: str | None = None,
        bg_music_path: str | None = None,
        bg_video_path: str | None = None,
        config_file_path: str = "config.ini",
        download_path: str = "/usr/lib/pikaraoke/songs",
        hide_splash_screen: bool | None = None,
        log_level: int = logging.DEBUG,
        logo_path: str | None = None,
        port: int = 5555,
        prefer_hostname: bool | None = None,
        socketio=None,
        streaming_format: str = "hls",
        url: str | None = None,
        url_base_path: str = "",
        youtubedl_proxy: str | None = None,
        # Preference parameters (defaults from PreferenceManager.DEFAULTS)
        avsync: float | None = None,
        bg_music_volume: float | None = None,
        browse_results_per_page: int | None = None,
        buffer_size: int | None = None,
        cdg_pixel_scaling: bool | None = None,
        complete_transcode_before_play: bool | None = None,
        disable_bg_music: bool | None = None,
        disable_bg_video: bool | None = None,
        hide_notifications: bool | None = None,
        hide_overlay: bool | None = None,
        hide_logo: bool | None = None,
        hide_session_name: bool | None = None,
        hide_url: bool | None = None,
        high_quality: bool | None = None,
        keep_awake: bool | None = None,
        limit_user_songs_by: int | None = None,
        normalize_audio: bool | None = None,
        show_splash_clock: bool | None = None,
        splash_delay: int | None = None,
        volume: float | None = None,
        enable_folder_browsing: bool | None = None,
    ) -> None:
        """Initialize the Karaoke instance.

        Args:
            port: HTTP server port number.
            download_path: Directory path for downloaded songs.
            hide_url: Hide URL and QR code on splash screen.
            hide_session_name: Hide the session name under the splash screen logo.
            hide_logo: Hide the logo in the centre of the splash screen.
            hide_notifications: Disable notification popups.
            hide_splash_screen: Run in headless mode.
            high_quality: Download higher quality videos (up to 1080p).
            volume: Default volume level (0.0 to 1.0).
            normalize_audio: Apply loudness normalization.
            complete_transcode_before_play: Buffer entire file before playback.
            buffer_size: Transcode buffer size in KB.
            log_level: Logging level (e.g., logging.DEBUG).
            splash_delay: Seconds to wait between songs.
            youtubedl_proxy: Proxy URL for yt-dlp.
            logo_path: Custom logo image path.
            hide_overlay: Hide video overlay.
            keep_awake: Prevent the host machine from sleeping.
            url: Override auto-detected URL.
            prefer_hostname: Use hostname instead of IP in URL.
            disable_bg_music: Disable background music.
            bg_music_volume: Background music volume (0.0 to 1.0).
            bg_music_path: Directory for background music files.
            bg_video_path: Path to background video file.
            disable_bg_video: Disable background video.
            limit_user_songs_by: Max songs per user in queue (0 = unlimited).
            avsync: Audio/video sync adjustment in seconds.
            config_file_path: Path to config.ini file.
            cdg_pixel_scaling: Enable CDG pixel scaling.
            streaming_format: Video streaming format ('hls' or 'mp4').
            browse_results_per_page: Number of search results per page.
            additional_ytdl_args: Additional yt-dlp command arguments.
            socketio: SocketIO instance for real-time event emission.
            enable_folder_browsing: Offer a Folders view on the Songs page.
        """
        logging.basicConfig(
            format="[%(asctime)s] %(levelname)s: %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
            level=int(log_level),
        )

        # Initialize event system and preferences (foundation for all components)
        self.events = EventSystem()
        self.preferences = PreferenceManager(config_file_path, target=self)

        # Platform-specific initializations
        self.platform = get_platform()
        self.os_version = get_os_version()
        self.ffmpeg_version = get_ffmpeg_version()
        self.is_transpose_enabled = is_transpose_enabled()
        self.youtubedl_version = get_youtubedl_version()

        logging.info("BehmKaraoke version: " + VERSION)

        # Set non-preference attributes (not stored in config)
        self.port = port
        self.hide_splash_screen = hide_splash_screen
        # Experimental launch-only gate: must be re-passed each run, never persisted to config.
        self.download_path = download_path
        self.log_level = log_level
        self.youtubedl_proxy = youtubedl_proxy
        self.additional_ytdl_args = additional_ytdl_args
        self.logo_path = self.default_logo_path if logo_path is None else logo_path
        self.prefer_hostname = prefer_hostname
        self.bg_music_path = self.default_bg_music_path if bg_music_path is None else bg_music_path
        self.bg_video_path = self.default_bg_video_path if bg_video_path is None else bg_video_path
        self.streaming_format = streaming_format
        self.socketio = socketio
        self.url_override = url
        self.url_base_path = url_base_path
        self.url = self.get_url()

        # Must exist before preferences are applied: the keep_awake setter uses it.
        self._keep_awake = KeepAwake()

        # Load all preference-driven attributes from config (with CLI overrides as fallback)
        cli_args = {k: v for k, v in locals().items() if k != "self"}
        self._load_preferences(**cli_args)

        # Log the settings to debug level
        self.log_settings_to_debug()

        # Initialize database, scanner, and song manager (startup runs at end of __init__)
        self.db = KaraokeDatabase()
        self.song_manager = SongManager(
            self.download_path,
            db=self.db,
            events=self.events,
        )
        self._scanner = LibraryScanner(self.db)
        self._sync_lock = threading.Lock()
        # Held across "pop the next song and claim it".
        self._playback_lock = threading.Lock()

        self.generate_qr_code()

        # Initialize playback controller for video playback and FFmpeg coordination
        self.playback_controller = PlaybackController(
            preferences=self.preferences,
            events=self.events,
            filename_from_path=self.song_manager.display_name_from_path,
            streaming_format=self.streaming_format,
            base_path=self.url_base_path,
        )

        # Event bridging: the coordinator wires manager events to the UI (SocketIO/notifications).
        self.events.on("notification", self.log_and_send)
        self._relay_to_browser("queue_update")
        self.events.on("now_playing_update", self.update_now_playing_socket)
        self.events.on("playback_started", self.update_now_playing_socket)
        # song_ended carries a reason this listener has no use for.
        self.events.on("song_ended", lambda *_: self.update_now_playing_socket())
        # The splash screen carries the session name and is a display that never
        # reloads, so starting or ending a session has to reach it. Sessions
        # change between songs, when no playback event is coming.
        self.events.on("session_changed", self.update_now_playing_socket)
        # The play log and the session list re-read themselves on this. Separate
        # from now_playing, which also fires on pauses and queue edits that leave
        # the log untouched, and which is emitted before the row is written.
        self._relay_to_browser("play_logged")
        self.events.on("skip_requested", lambda: self.playback_controller.skip(False))
        self.events.on("song_downloaded", self.register_downloaded_song)
        self.events.on(
            "maker_update",
            lambda job: (
                self.socketio.emit("maker_update", job, namespace="/") if self.socketio else None
            ),
        )
        self._relay_to_browser("library_changed")
        self._relay_to_browser("sync_started")
        self._relay_to_browser("sync_finished")

        # Initialize queue manager
        self.queue_manager = QueueManager(
            preferences=self.preferences,
            events=self.events,
            get_now_playing_user=lambda: self.playback_controller.now_playing_user,
            filename_from_path=self.song_manager.display_name_from_path,
            get_available_songs=lambda: self.song_manager.songs,
            # Bound late: play history is built below.
            get_turns_taken=lambda: self.play_history.get_turns_taken(),
            get_saved_key=self._saved_key,
        )
        self.restarting = False
        self.updates = Updates(self.request_restart)
        self.loading_song: dict | None = None  # the entry playback took last, ready or not
        self.queue_manager.queue = restart.take_queue()

        # Play history recording and reporting (subscribes to song_ended itself)
        self.play_history = PlayHistoryManager(db=self.db, events=self.events)

        self.song_names = SongNames(
            self.db, self.song_manager, self._look_up_song, spell_artist, self._song_renamed
        )
        self.song_manager.get_name = lambda path: str(self.song_names.of(path))
        self.favorites = Favorites(self.db)
        self.guide_vocals = GuideVocals(self.db)
        self.visuals = Visuals(self.db, self.preferences)
        self.guest_wifi = GuestWifi(self.preferences)
        self.sound_output = SoundOutput(self.preferences)
        self.hold_music = HoldMusic(
            self.preferences,
            is_stage_empty=lambda: self.playback_controller.now_playing_filename is None
            and not self.queue_manager.queue,
        )
        self.idle_screen = IdleScreen(
            self.preferences,
            music_dir=self.bg_music_path,
            video_path=self.bg_video_path,
            uploads_dir=os.path.join(get_data_directory(), "idle_screen"),
        )
        self.maker = KaraokeMaker(
            songs_dir=lambda: self.download_path,
            events=self.events,
            is_playing=lambda path: self.playback_controller.now_playing_filename == path,
        )
        self.library = Library(
            self.db, self.song_manager, self.song_names, self.is_song_in_use, self._playback_lock
        )
        # When a song may have come free, or its new video may be here. The run loop does
        # the replacing, since it is what takes songs off the queue.
        self._replace_songs = threading.Event()
        self._replace_songs.set()
        for event in ("song_ended", "queue_update"):
            self.events.on(event, lambda *_: self._replace_songs.set())
        # Set by app.py when the display server lets windows be placed.
        self.screens: ScreenManager | None = None

        # Initialize and start download manager
        self.download_manager = DownloadManager(
            events=self.events,
            preferences=self.preferences,
            song_manager=self.song_manager,
            queue_manager=self.queue_manager,
            download_path=self.download_path,
            youtubedl_proxy=self.youtubedl_proxy,
            additional_ytdl_args=self.additional_ytdl_args,
        )
        self.download_manager.start()
        self.backup = Backup(
            self.db, self.preferences, self.song_manager, self.download_manager, self.download_path
        )
        self.youtube_playlist = YouTubePlaylist(
            self.preferences, self.song_manager, self.download_manager
        )

        # Song library startup: warm cache from DB or blocking cold scan
        paths = self.db.get_all_song_paths()
        if paths:
            self.song_manager.songs.update(paths)
            logging.info("Loaded songs from database, syncing in the background")
            self.sync_library()
        else:
            logging.info("No existing database found, scanning song directory")
            result = self._scanner.scan(self.download_path)
            self._apply_scan_result(result)
        self.song_names.start()

    def _apply_scan_result(self, result: ScanResult) -> None:
        """Update SongList and emit notifications after a scan."""
        if result.added or result.moved or result.deleted:
            self.song_manager.songs.update(self.db.get_all_song_paths())
            self.song_names.wake()
            parts = [
                label
                for count, label in [
                    (result.added, f"{result.added} added"),
                    (result.moved, f"{result.moved} moved"),
                    (result.deleted, f"{result.deleted} removed"),
                ]
                if count
            ]
            self.events.emit("notification", f"Library updated: {', '.join(parts)}", "success")

        if result.circuit_tripped:
            logging.error(
                f"Circuit breaker tripped: >50% of songs missing. "
                f"Drive may be unmounted: {self.download_path}"
            )
            self.events.emit(
                "notification",
                f"Song scan halted: too many songs missing. "
                f"Check your song directory: {self.download_path}. "
                "Click 'Sync Now' to retry after fixing.",
                "danger",
            )
            return

        logging.info(f"Scan complete: {result}")

    def sync_library(self) -> bool:
        """Trigger a background library scan.

        Used for both warm startup reconciliation and admin 'Sync Now'.
        Returns False if a sync is already in progress.
        """
        if not self._sync_lock.acquire(blocking=False):
            return False
        self.events.emit("sync_started")
        thread = threading.Thread(target=self._background_sync, daemon=True)
        thread.start()
        return True

    def _background_sync(self) -> None:
        try:
            logging.info(f"Background library scan starting: {self.download_path}")
            result = self._scanner.scan(self.download_path)
            self._apply_scan_result(result)
        finally:
            self._sync_lock.release()
            self.events.emit("sync_finished")

    def _load_preferences(self, **cli_overrides: Any) -> None:
        """Load preference-driven attributes from config file.

        Priority: CLI argument (if provided) > config file > PreferenceManager.DEFAULTS
        """
        self.preferences.apply_all(**cli_overrides)

    @property
    def keep_awake(self) -> bool:
        """Whether the host is being held awake.

        A property so that preference writes acquire or release the wake lock
        immediately, rather than at the next restart.
        """
        return self._keep_awake.active

    @keep_awake.setter
    def keep_awake(self, enabled: bool) -> None:
        if enabled:
            self._keep_awake.start()
        else:
            self._keep_awake.stop()

    def get_url(self):
        """Get the URL for accessing the BehmKaraoke web interface.

        Returns:
            URL string in format http://ip:port
        """
        self.ip = get_ip(self.platform)

        logging.debug("IP address (for QR code and splash screen): " + self.ip)

        if self.url_override != None:
            logging.debug("Overriding URL with " + self.url_override)
            url = self.url_override
        else:
            if self.prefer_hostname:
                url = f"http://{socket.getfqdn().lower()}:{self.port}"
            else:
                url = f"http://{self.ip}:{self.port}"

        if self.url_override is None:
            return append_base_path_to_url(url, self.url_base_path)

        split_url = urlsplit(url)
        if split_url.path not in ("", "/"):
            return url
        return append_base_path_to_url(url, self.url_base_path)

    def refresh_url(self) -> None:
        """Show the new address if the computer has moved to another network."""
        previous = self.url
        url = self.get_url()
        # Between networks there is only loopback, which no phone could use.
        if url == previous or self.ip.startswith("127."):
            return
        self.url = url
        self.generate_qr_code()
        logging.info(f"Address changed from {previous} to {url}")
        if self.socketio:
            self.socketio.emit("url_update", url, namespace="/")

    def _watch_url(self) -> None:
        while self.running:
            self.sound_output.update()
            time.sleep(_URL_CHECK_SECONDS)
            self.refresh_url()
            if self.guest_wifi.refresh() and self.socketio:
                visible = {"visible": self.guest_wifi.visible}
                self.socketio.emit("guest_wifi_update", visible, namespace="/")

    def log_settings_to_debug(self) -> None:
        """Log all current settings at debug level."""
        output = ""
        for key, value in sorted(vars(self).items()):
            output += f"  {key}: {value}\n"
        logging.debug("\n\n" + output)

    def generate_qr_code(self) -> None:
        """Generate a QR code image for the web interface URL."""
        logging.debug("Generating URL QR code")
        qr = qrcode.QRCode(
            version=1,
            box_size=1,
            border=4,
        )
        qr.add_data(self.url)
        qr.make()
        img = qr.make_image(image_factory=PyPNGImage)
        # Use writable data directory instead of program directory.
        # Include the port so multiple instances on the same host don't
        # overwrite each other's QR code (see issue #836).
        data_dir = get_data_directory()
        self.qr_code_path = os.path.join(data_dir, f"qrcode-{self.port}.png")
        img.save(self.qr_code_path)  # type: ignore[arg-type]

    def send_notification(self, message: str, color: str = "primary") -> None:
        """Send a notification to the web interface.

        Args:
            message: Notification message text.
            color: Bulma color class (primary, warning, success, danger).
        """
        # Color should be bulma compatible: primary, warning, success, danger
        hide_notifications = self.preferences.get_or_default("hide_notifications")
        if not hide_notifications:
            self.now_playing_notification = message + "::is-" + color
            # Emit notification via SocketIO for event-driven architecture
            if self.socketio:
                self.socketio.emit("notification", self.now_playing_notification, namespace="/")

    def log_and_send(self, message: str, category: str = "info") -> None:
        """Log a message and send it as a notification.

        Args:
            message: Message to log and display.
            category: Message category (info, success, warning, danger).
        """
        # Category should be one of: info, success, warning, danger
        if category == "success":
            logging.info(message)
            self.send_notification(message, "success")
        elif category == "warning":
            logging.warning(message)
            self.send_notification(message, "warning")
        elif category == "danger":
            logging.error(message)
            self.send_notification(message, "danger")
        else:
            logging.info(message)
            self.send_notification(message, "primary")

    def is_song_in_use(self, song_path: str) -> bool:
        """True if playback has claimed the file, or it is waiting in the queue."""
        return (
            self.playback_controller.now_playing_filename == song_path
            or self.queue_manager.is_song_in_queue(song_path)
        )

    def _look_up_song(self, query: str) -> list[tuple[str, str]] | None:
        """The (title, artist) pairs iTunes has for a search, or None without an answer."""
        # Imported late: loading it before gevent patches ssl can break HTTPS calls.
        from pikaraoke.lib.metadata_providers import get_provider

        results = get_provider(self.preferences).find(query, limit=15)
        if results is None:
            return None
        return [(r["title"], r["artist"]) for r in results if r["title"] and r["artist"]]

    def _song_renamed(self, song_path: str) -> None:
        """Carry a song's new name to the lineup, the history and every screen."""
        name = str(self.song_names.of(song_path))
        song_id, _ = self.db.get_song_identity(song_path)
        if song_id is not None:
            self.events.emit("song_renamed", song_id, name)
        if self.queue_manager.retitle(song_path, name):
            self.events.emit("queue_update")
        self.events.emit("now_playing_update")

    def knows_singer(self, name: str) -> bool:
        """Whether someone has queued, sung or saved a song under this name."""
        names = [item["user"] for item in self.queue_manager.queue]
        names.append(self.playback_controller.now_playing_user or "")
        names += [singer["performer"] for singer in self.play_history.get_singers()]
        known = {known.strip().casefold() for known in names}
        return name.strip().casefold() in known or bool(self.favorites.keys_for(name.strip()))

    def _saved_key(self, singer: str, song_path: str) -> int:
        # A song starts in its key through FFmpeg, which has to be able to shift it.
        return self.favorites.key_for(singer, song_path) if self.is_transpose_enabled else 0

    def current_key(self, singer: str, song_path: str) -> int:
        """The key this singer has a song in right now, on stage or waiting."""
        pc = self.playback_controller
        if pc.now_playing_filename == song_path and pc.now_playing_user:
            user, key = pc.now_playing_user, pc.now_playing_transpose
        else:
            user, key = self.queue_manager.owner_and_key(song_path)
        return key if user.lower() == singer.lower() else 0

    def set_guide_level(self, level: int, remember: bool) -> None:
        """Change how loud the current song's guide vocal is, for good or just this time."""
        pc = self.playback_controller
        if pc.guide_level is None or pc.now_playing_filename is None:
            return
        pc.guide_level = level
        if remember:
            self.guide_vocals.save(pc.now_playing_filename, level)
        # Only the level: this is sent many times while somebody drags the slider.
        if self.socketio:
            self.socketio.emit("guide_level", level, namespace="/")

    def lyric_style(self) -> LyricStyle:
        """How the host wants the words of homemade songs to look."""
        find = self.preferences.get_or_default
        return LyricStyle(
            str(find("lyrics_sung_color")),
            str(find("lyrics_color")),
            str(find("lyrics_font")),
            str(find("lyrics_size")),
        )

    def subtitles(self, song_path: str, words: list[dict]) -> str:
        """The words of a homemade song for the subtitle renderer in the browser."""
        name = self.song_names.of(song_path)
        return build_subtitles(words, name.title, name.artist, self.lyric_style())

    def choose_visual(self, choice: str) -> None:
        """Change what moves behind the current song's lyrics, from now on."""
        playing = self.playback_controller.now_playing_filename
        if playing and self.visuals.of(playing):
            self.visuals.choose(playing, choice)
            self.update_now_playing_socket()

    def transpose_current(self, semitones: int) -> None:
        """Change the key of the current song.

        The performer screen shifts it as it plays when it can. Otherwise the song
        restarts, because the key is part of the video being streamed.

        Args:
            semitones: Number of semitones to transpose.
        """
        filename = self.playback_controller.now_playing_filename
        user = self.playback_controller.now_playing_user
        now_playing = self.playback_controller.now_playing

        if filename is None or user is None:
            logging.warning("Cannot transpose: no song currently playing")
            return
        self.favorites.save_key(user, filename, semitones)
        if self.playback_controller.can_shift_key:
            self.playback_controller.now_playing_transpose = semitones
            self.events.emit("now_playing_update")
            return
        # Insert the same song at the top of the queue with transposition.
        # The stream ends but the performance does not, so play history keeps
        # the existing play open rather than logging a second one.
        queued, message = self.queue_manager.enqueue(filename, user, semitones, True)
        if not queued:
            # Skipping now would end the song with nothing to restart it: the
            # singer loses their turn, and play history holds the play open
            # waiting for a restart that is never coming.
            self.log_and_send(str(message), "danger")
            return
        # MSG: Message shown after the song is transposed, first is the semitones and then the song name
        self.log_and_send(_("Transposing by %s semitones: %s") % (semitones, now_playing))
        self.playback_controller.skip(log_action=False, reason="transpose")

    def volume_change(self, vol_level: float) -> bool:
        """Set the volume level.

        Args:
            vol_level: Volume level (0.0 to 1.0).

        Returns:
            True after setting volume.
        """
        self.volume = vol_level
        # MSG: Message shown after the volume is changed, will be followed by the volume level
        self.log_and_send(_("Volume: %s") % (int(self.volume * 100)))
        self.update_now_playing_socket()
        return True

    def vol_up(self) -> None:
        """Increase volume by 10%."""
        new_vol = min(self.volume + 0.1, 1.0)
        self.volume_change(new_vol)
        logging.debug(f"Increasing volume by 10%: {self.volume}")

    def vol_down(self) -> None:
        """Decrease volume by 10%."""
        new_vol = max(self.volume - 0.1, 0.0)
        self.volume_change(new_vol)
        logging.debug(f"Decreasing volume by 10%: {self.volume}")

    def restart(self) -> bool:
        """Restart the current song from the beginning.

        Returns:
            True if successful, False if nothing playing.
        """
        if self.playback_controller.is_playing:
            now_playing = self.playback_controller.now_playing
            logging.info("Restarting: " + (now_playing or "unknown song"))
            self.playback_controller.is_paused = False
            self.update_now_playing_socket()
            return True
        else:
            logging.warning("Tried to restart, but no file is playing!")
            return False

    def request_restart(self) -> None:
        """Close the app so that its launcher starts it again, keeping everyone in line."""
        songs = list(self.queue_manager.queue)
        pc = self.playback_controller
        if pc.now_playing_filename:
            # Until its stream is ready, only the entry it had in line knows who sings it.
            loading = self.loading_song if pc.now_playing is None else None
            songs.insert(
                0,
                {
                    "user": loading["user"] if loading else pc.now_playing_user,
                    "file": pc.now_playing_filename,
                    "title": self.song_manager.display_name_from_path(pc.now_playing_filename),
                    "semitones": loading["semitones"] if loading else pc.now_playing_transpose,
                },
            )
        restart.save_queue(songs)
        self.restarting = True
        threading.Thread(target=self._leave, daemon=True).start()

    def _leave(self) -> None:
        time.sleep(0.5)  # the page that asked gets its answer first
        self.running = False
        # Something that hangs is a good reason to restart, so do not wait for it for long.
        time.sleep(8)
        self.stop()
        self.playback_controller.stream_manager.kill_ffmpeg()
        os._exit(restart.EXIT_CODE)

    def stop(self) -> None:
        """Stop the karaoke run loop."""
        self.hold_music.stop()
        self.maker.cancel()
        if self.screens:
            self.screens.stop()
        self._keep_awake.stop()
        self.running = False

    def handle_run_loop(self) -> None:
        """Handle one iteration of the main run loop with a sleep interval."""
        time.sleep(self.loop_interval / 1000)

    def reset_now_playing_notification(self) -> None:
        """Clear the current notification."""
        self.now_playing_notification = None

    def reset_now_playing(self) -> None:
        """Reset all now playing state to defaults."""
        self.playback_controller.reset_now_playing()
        self.volume = self.preferences.get_or_default("volume")
        self.update_now_playing_socket()

    def get_now_playing(self) -> dict[str, Any]:
        """Get the current playback state.

        Returns:
            Dictionary with now playing info, queue preview, and volume.
        """
        queue = self.queue_manager.queue
        next_song = queue[0] if queue else None

        # Get playback state from PlaybackController
        playback_state = self.playback_controller.get_now_playing()

        playing = self.playback_controller.now_playing_filename
        song, artist = self.song_names.of(playing) if playing else ("", "")
        next_title, next_artist = self.song_names.of(next_song["file"]) if next_song else ("", "")
        if self.playback_controller.timed_words:
            # Another look is another address, so that the screens load it.
            look = urlencode(self.lyric_style()._asdict() | {"title": song, "artist": artist})
            playback_state["now_playing_subtitle_url"] += f"?{look}"
        return {
            **playback_state,
            "now_playing_file": self.playback_controller.now_playing_filename,
            "song": song,
            "artist": artist,
            "homemade": bool(playing) and is_homemade(playing),
            "visual": self.visuals.of(playing),
            "next_song": next_title,
            "next_artist": next_artist,
            "up_next": next_song["title"] if next_song else None,
            "next_user": next_song["user"] if next_song else None,
            "waiting": len(queue),
            "volume": self.volume,
            # The splash screen never reloads, so the session name rides this
            # payload rather than being rendered once at page load.
            "session_name": self.play_history.get_current_session_name(),
            # Separate from session_name, which is None for an unnamed session
            # too. The KJ singer field gates on this, and session_changed emits
            # this payload, so starting a session elsewhere updates it live.
            "has_session": self.play_history.has_active_session(),
        }

    def _relay_to_browser(self, event: str) -> None:
        """Forward a payload-free manager event to the browser under the same name.

        The browser is told only that something moved and refetches; socketio is
        optional, so a Karaoke built without one drops the event.
        """
        self.events.on(
            event, lambda: self.socketio.emit(event, namespace="/") if self.socketio else None
        )

    def update_now_playing_socket(self) -> None:
        """Emit now_playing state change via SocketIO."""
        if self.socketio:
            self.socketio.emit("now_playing", self.get_now_playing(), namespace="/")

    def register_downloaded_song(self, song_path: str, youtube_id: str | None) -> None:
        """Add a finished download to the library, then announce it to browsers.

        Registration happens first so the queue link the search page swaps in on
        this event resolves against a song the library already knows about.
        """
        self.song_manager.register_download(song_path)
        self.backup.attach_waiting()
        self._replace_songs.set()
        self.song_names.wake()
        if self.socketio:
            self.socketio.emit(
                "song_downloaded",
                {"youtube_id": youtube_id, "path": song_path},
                namespace="/",
            )

    def run(self) -> None:
        """Main run loop - processes queue and plays songs.

        This method blocks until stop() is called or KeyboardInterrupt.
        """
        logging.debug("Starting BehmKaraoke run loop")
        logging.info(f"Connect the player host to: {self.url}/splash")
        self.running = True
        threading.Thread(target=self._watch_url, daemon=True).start()
        while self.running:
            try:
                # Clean up if playback ended but state wasn't reset
                if (
                    not self.playback_controller.is_playing
                    and self.playback_controller.now_playing is not None
                ):
                    self.reset_now_playing()

                # Start next song from queue if not currently playing
                if len(self.queue_manager.queue) > 0 and not self.playback_controller.is_playing:
                    self.reset_now_playing()
                    # Splash delay between songs
                    splash_delay = self.preferences.get_or_default("splash_delay")
                    i = 0
                    while i < (splash_delay * 1000):
                        self.handle_run_loop()
                        i += self.loop_interval

                    # Pop song before playback to avoid UI flicker. Released
                    # before play_file, which sleeps for seconds while transcoding.
                    with self._playback_lock:
                        song = self.queue_manager.pop_next()
                        if song:
                            self.loading_song = song
                            self.playback_controller.claim(song["file"])
                    if not song:
                        continue
                    self.visuals.draw_lots()
                    result = self.playback_controller.play_file(
                        song["file"],
                        song["user"],
                        song["semitones"],
                        self.guide_vocals.level(song["file"]),
                    )

                    # play_file() blocks only until the client connects, so this
                    # always lands before the song_ended that completes it.
                    if result.success:
                        song_id, youtube_id = self.db.get_song_identity(song["file"])
                        self.play_history.record_play(
                            song_id,
                            youtube_id,
                            song["user"],
                            self.song_manager.display_name_from_path(song["file"]),
                        )
                    elif result.error:
                        self.log_and_send(result.error, "danger")

                if self._replace_songs.is_set():
                    self._replace_songs.clear()
                    if self.library.finish_replacing():
                        self.events.emit("library_changed")

                self.playback_controller.log_output()
                self.handle_run_loop()
            except KeyboardInterrupt:
                logging.warning("Keyboard interrupt: Exiting BehmKaraoke...")
                self.running = False
            except Exception:
                # One bad song must not end the party. The popped song is already off
                # the queue, so the next pass moves on instead of failing again.
                logging.exception("Unexpected error in the playback loop")
                if not self.playback_controller.is_playing:
                    self.playback_controller.reset_now_playing()
                self.handle_run_loop()
