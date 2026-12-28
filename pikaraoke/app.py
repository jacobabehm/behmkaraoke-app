"""Flask application entry point and server initialization."""

import subprocess as _stdlib_subprocess  # Before monkey patching

_stdlib_subprocess_run = _stdlib_subprocess.run

from gevent import get_hub, monkey, signal_handler, spawn

monkey.patch_all()

import datetime
import logging
import os
import signal
import sys
import time
from urllib.parse import quote

import flask_babel
from flask import Flask
from flask_babel import Babel
from flask_socketio import SocketIO

from pikaraoke import VERSION, karaoke
from pikaraoke.lib.admin_auth import AdminAuth
from pikaraoke.lib.args import parse_pikaraoke_args
from pikaraoke.lib.browser import Browser
from pikaraoke.lib.current_app import (
    get_admin_auth,
    get_karaoke_instance,
    is_admin,
    is_this_computer,
)
from pikaraoke.lib.ffmpeg import is_ffmpeg_installed
from pikaraoke.lib.file_resolver import delete_tmp_dir
from pikaraoke.lib.get_platform import get_platform, has_js_runtime, is_windows
from pikaraoke.lib import restart, screens
from pikaraoke.lib.compression import compress
from pikaraoke.lib.url_prefix import BasePathMiddleware
from pikaraoke.lib.visuals import GROUPS
from pikaraoke.lib.youtube_dl import upgrade_youtubedl
from pikaraoke.routes.admin import admin_bp
from pikaraoke.routes.background_music import background_music_bp
from pikaraoke.routes.console import console_bp
from pikaraoke.routes.controller import controller_bp
from pikaraoke.routes.files import files_bp
from pikaraoke.routes.home import home_bp
from pikaraoke.routes.images import images_bp
from pikaraoke.routes.info import info_bp
from pikaraoke.routes.library import library_bp
from pikaraoke.routes.metadata_api import metadata_bp
from pikaraoke.routes.now_playing import nowplaying_bp
from pikaraoke.routes.preferences import preferences_bp
from pikaraoke.routes.queue import queue_bp
from pikaraoke.routes.search import search_bp
from pikaraoke.routes.sessions import sessions_bp
from pikaraoke.routes.sessions_api import sessions_api_bp
from pikaraoke.routes.socket_events import setup_socket_events
from pikaraoke.routes.splash import splash_bp
from pikaraoke.routes.stream import stream_bp

_ = flask_babel.gettext

from gevent.pywsgi import WSGIServer

args = parse_pikaraoke_args()
socketio_path = f"{args.base_path}/socket.io" if args.base_path else "/socket.io"
socketio = SocketIO(async_mode="gevent", cors_allowed_origins=args.url, path=socketio_path)
babel = Babel()


app = Flask(__name__)
app.after_request(compress)

app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
# Not SESSION_COOKIE_SECURE: on plain HTTP the browser would never send it back.
app.permanent_session_lifetime = datetime.timedelta(days=90)
app.jinja_env.add_extension("jinja2.ext.i18n")
app.config["JSON_SORT_KEYS"] = False
app.config["APPLICATION_ROOT"] = args.base_path or "/"
app.config["SESSION_COOKIE_PATH"] = args.base_path or "/"
app.config["PIKARAOKE_BASE_PATH"] = args.base_path
app.config["PIKARAOKE_SOCKETIO_PATH"] = socketio_path
app.wsgi_app = BasePathMiddleware(app.wsgi_app, args.base_path)


def _is_over_limit() -> bool:
    """Whether the songs take more space than the host wants them to."""
    k = get_karaoke_instance()
    return k.library.is_over(k.preferences.get_or_default("library_limit_gb"))


# Globals rather than per-route template args, so every page that extends
# base.html agrees: it gates the admin-only nav links on is_admin and renders a
# session ribbon from active_session_name, and singer_field gates KJ mode on
# has_active_session. Registered at import rather than in main() -- base.html
# calls them on every render, so binding them any later leaves a render path
# that fails on an undefined name. The Karaoke instance is resolved per call
# because it does not exist yet at import time.
app.jinja_env.globals.update(
    is_admin=is_admin,
    player_is_slim=lambda: get_karaoke_instance().slim_player,
    player_transposes=lambda: get_karaoke_instance().is_transpose_enabled,
    visual_groups=GROUPS,
    over_limit=_is_over_limit,
    maker_job=lambda: get_karaoke_instance().maker.status()["job"],
    # A page from before a restart runs old code against new buttons, so it reloads.
    app_version=str(int(time.time())),
    is_this_computer=is_this_computer,
    is_pin_set=lambda: get_admin_auth().is_password_set(),
    on_windows=is_windows(),
    active_session_name=lambda: get_karaoke_instance().play_history.get_current_session_name(),
    has_active_session=lambda: get_karaoke_instance().play_history.has_active_session(),
)

# Always initialize flask-smorest Api for error handling (@bp.arguments validation).
# Only expose the Swagger UI when --enable-swagger is passed.
from flask_smorest import Api

app.config["API_TITLE"] = "BehmKaraoke API"
app.config["API_VERSION"] = VERSION
app.config["OPENAPI_VERSION"] = "3.0.2"
app.config["OPENAPI_URL_PREFIX"] = "/"

if args.enable_swagger:
    app.config["OPENAPI_SWAGGER_UI_PATH"] = "/apidocs"
    app.config["OPENAPI_SWAGGER_UI_URL"] = "https://cdn.jsdelivr.net/npm/swagger-ui-dist/"

api = Api(app)

# Blueprints shown in /apidocs when swagger is enabled
_api_blueprints = [
    queue_bp,
    search_bp,
    files_bp,
    preferences_bp,
    admin_bp,
    controller_bp,
    background_music_bp,
    images_bp,
    nowplaying_bp,
    stream_bp,
    metadata_bp,
    sessions_api_bp,
]

# Blueprints hidden from /apidocs (internal UI routes)
_internal_blueprints = [
    console_bp,
    library_bp,
    home_bp,
    info_bp,
    splash_bp,
    sessions_bp,
]

for bp in _api_blueprints:
    api.register_blueprint(bp)

for bp in _internal_blueprints:
    app.register_blueprint(bp)


@app.context_processor
def inject_path_config() -> dict[str, str]:
    """Expose path-prefix settings to templates."""
    return {
        "base_path": app.config["PIKARAOKE_BASE_PATH"],
        "socketio_path": app.config["PIKARAOKE_SOCKETIO_PATH"],
        "cookie_path": app.config["SESSION_COOKIE_PATH"],
    }


babel.init_app(app)
socketio.init_app(app)
setup_socket_events(socketio)


def _stop_with_launcher(k: karaoke.Karaoke) -> None:
    """Close when the launcher closes this program's input. Windows has no SIGTERM to send."""
    # In a real thread: reading it here would hold up everything else. Not through
    # sys.stdin, whose lock that thread would still hold when Python wants to end.
    get_hub().threadpool.apply(os.read, (_take_input(), 1))
    k.running = False


def _take_input() -> int:
    """This program's input, moved to where the programs it starts do not get it.

    On Windows a program hangs while starting if its input is one that is being read.
    """
    own = os.dup(0)
    nothing = os.open(os.devnull, os.O_RDONLY)
    os.dup2(nothing, 0)
    os.close(nothing)
    if is_windows():
        import ctypes
        import msvcrt

        kernel32 = ctypes.WinDLL("kernel32")
        kernel32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
        kernel32.SetStdHandle(0xFFFFFFF6, msvcrt.get_osfhandle(0))  # STD_INPUT_HANDLE
    return own


def main() -> None:
    """Main entry point for the BehmKaraoke application.

    Initializes the Flask server, Karaoke engine, and splash screen.
    Blocks until the application is terminated.
    """
    platform = get_platform()

    args = parse_pikaraoke_args()

    # --- LOGGING SETUP ---
    # Optional: Force the log file to go to AppData too, so you can debug installation issues
    # log_path = os.path.join(get_data_directory(), 'pikaraoke.log')
    # logging.basicConfig(filename=log_path, level=logging.INFO)

    if not is_ffmpeg_installed():
        logging.error(
            "ffmpeg is not installed, which is required to run BehmKaraoke. See: https://www.ffmpeg.org/"
        )
        sys.exit(1)

    if not has_js_runtime():
        logging.warning(
            "No js runtime is installed (such as Deno, Bun, Node.js, or QuickJS). This is required to run yt-dlp. Some downloads may not work. See: https://github.com/yt-dlp/yt-dlp/wiki/EJS"
        )

    # setup/create download directory if necessary
    if not os.path.exists(args.download_path):
        print("Creating download path: " + args.download_path)
        os.makedirs(args.download_path)

    # Configure karaoke process
    k = karaoke.Karaoke(
        port=args.port,
        download_path=args.download_path,
        youtubedl_proxy=args.youtubedl_proxy,
        splash_delay=args.splash_delay,
        log_level=args.log_level,
        volume=args.volume,
        normalize_audio=args.normalize_audio,
        complete_transcode_before_play=args.complete_transcode_before_play,
        buffer_size=args.buffer_size,
        hide_url=args.hide_url,
        hide_session_name=args.hide_session_name,
        hide_logo=args.hide_logo,
        hide_notifications=args.hide_notifications,
        hide_splash_screen=args.hide_splash_screen,
        high_quality=args.high_quality,
        logo_path=args.logo_path,
        hide_overlay=args.hide_overlay,
        keep_awake=args.keep_awake,
        show_splash_clock=args.show_splash_clock,
        url=args.url,
        prefer_hostname=args.prefer_hostname,
        disable_bg_music=args.disable_bg_music,
        bg_music_volume=args.bg_music_volume,
        bg_music_path=args.bg_music_path,
        disable_bg_video=args.disable_bg_video,
        bg_video_path=args.bg_video_path,
        limit_user_songs_by=args.limit_user_songs_by,
        avsync=float(args.avsync) if args.avsync is not None else None,
        config_file_path=args.config_file_path,
        cdg_pixel_scaling=args.cdg_pixel_scaling,
        enable_folder_browsing=args.enable_folder_browsing,
        streaming_format=args.streaming_format,
        additional_ytdl_args=getattr(args, "ytdl_args", None),
        socketio=socketio,
        url_base_path=args.base_path,
    )

    # expose karaoke object to the flask app
    with app.app_context():
        app.config["KARAOKE_INSTANCE"] = k

    # Wire download events to SocketIO broadcasts with app context
    from pikaraoke.lib.current_app import broadcast_event

    def _broadcast_in_context(event_name):
        def handler():
            with app.app_context():
                broadcast_event(event_name)

        return handler

    k.events.on("download_started", _broadcast_in_context("download_started"))
    k.events.on("download_stopped", _broadcast_in_context("download_stopped"))

    admin_auth = AdminAuth(k.preferences)
    app.secret_key = admin_auth.secret_key
    app.config["ADMIN_AUTH"] = admin_auth

    # Passing the flag persists it; omitting it keeps the stored one, empty clears it.
    if args.admin_password is not None:
        admin_auth.set_password(args.admin_password)

    if not admin_auth.is_password_set():
        logging.info(
            "No host PIN set, so only this computer has the host controls. "
            "Set one in Settings > General to host from a phone."
        )

    # expose shared configuration variables to the flask app
    app.config["SITE_NAME"] = "BehmKaraoke"

    # Expose some functions to jinja templates. The session globals are bound at
    # import instead; these two need the Karaoke instance, which only exists here.
    app.jinja_env.globals.update(
        filename_from_path=k.song_manager.display_name_from_path,
        url_escape=quote,
    )

    if not args.skip_youtubedl_upgrade:
        spawn(upgrade_youtubedl)
    else:
        logging.info("Skipping yt-dlp upgrade on startup")

    # Pre-populate SERVER_NAME so gevent's pywsgi skips the reverse-DNS (getfqdn)
    # lookup it otherwise runs at startup, which can hang for a long time on hosts
    # without working reverse DNS (observed hanging PiKaraoke launch on macOS).
    server = WSGIServer(
        ("0.0.0.0", int(args.port)),
        app,
        log=None,
        error_log=logging.getLogger(),
        environ={"SERVER_NAME": k.ip},
    )
    server.start()

    # Logging out or `kill` sends SIGTERM. Leaving the run loop lets the cleanup below run.
    signal_handler(signal.SIGTERM, lambda: setattr(k, "running", False))
    if os.environ.get("BEHMKARAOKE_LAUNCHER") == "pipe":
        spawn(_stop_with_launcher, k)

    # force headless mode when on Android
    if (platform == "android") and not args.hide_splash_screen:
        args.hide_splash_screen = True
        logging.info("Forced to run headless mode in Android")

    # Start the screens. A window size or --external-monitor asks for the plain
    # single-window launcher, which is also the fallback off Hyprland.
    browser = None
    if not args.window_size and not args.external_monitor and screens.is_supported():
        k.screens = screens.create_manager(k.preferences, args.port, args.base_path)
        if not args.hide_splash_screen:
            k.screens.start()
    elif not args.hide_splash_screen:
        browser = Browser(k, args.window_size, args.external_monitor)
        browser.launch_splash_screen()
        if not browser:
            logging.error("Failed to launch splash screen browser")
            sys.exit()

    k.hold_music.start()
    k.youtube_playlist.check()
    print(f"Host console: http://localhost:{args.port}{args.base_path}/console")

    if args.enable_swagger:
        logging.info(f"Swagger API docs enabled at {k.url}/apidocs")

    # Start the karaoke process
    k.run()

    # Close running browser when done
    if browser is not None:
        browser.close()

    # Ctrl-C leaves the run loop without going through stop().
    k.stop()
    k.playback_controller.stream_manager.kill_ffmpeg()

    delete_tmp_dir()
    sys.exit(restart.EXIT_CODE if k.restarting else 0)


if __name__ == "__main__":
    main()
