"""System information and settings page route."""

import flask_babel
import psutil
from flask import jsonify, render_template, request
from flask_smorest import Blueprint

from pikaraoke import VERSION
from pikaraoke.constants import ITUNES_COUNTRIES, per_page_options
from pikaraoke.lib import keep_awake
from pikaraoke.lib.current_app import (
    get_admin_auth,
    get_karaoke_instance,
    get_site_name,
    is_admin,
)
from pikaraoke.lib.idle_screen import SHUFFLE
from pikaraoke.lib.lyric_video import FONTS
from pikaraoke.lib.restart import can_restart
from pikaraoke.lib.visuals import GROUPS

_ = flask_babel.gettext


info_bp = Blueprint("info", __name__)

TABS = {
    "screens": "Performer screen",
    "controls": "Host controls",
    "sound": "Sound",
    "music": "Between songs",
    "guests": "Guests",
    "songs": "Songs",
    "system": "System",
}
# Bookmarks and open phones may still ask for these.
OLD_TABS = {"playback": "system", "general": "system"}


@info_bp.route("/info")
def info():
    """System information and settings page."""
    k = get_karaoke_instance()
    site_name = get_site_name()
    url = k.url

    tab = OLD_TABS.get(request.args.get("tab"), request.args.get("tab"))

    itunes_search_country = k.preferences.get_or_default("itunes_search_country")
    # yt-dlp
    youtubedl_version = k.youtubedl_version

    return render_template(
        "info.html",
        site_title=site_name,
        # MSG: Title of the settings and system information page.
        title=_("Settings"),
        url=url,
        tabs=TABS,
        tab=tab if tab in TABS else "screens",
        wifi=k.guest_wifi,
        shuffle=SHUFFLE,
        admin=is_admin(),
        admin_password_set=get_admin_auth().is_password_set(),
        platform=k.platform,
        os_version=k.os_version,
        ffmpeg_version=k.ffmpeg_version,
        is_transpose_enabled=k.is_transpose_enabled,
        youtubedl_version=youtubedl_version,
        pikaraoke_version=VERSION,
        cpu=None,
        memory=None,
        disk=None,
        can_restart=can_restart(),
        volume=int(k.volume * 100),
        bg_music_volume=k.bg_music_volume,
        disable_bg_music=k.disable_bg_music,
        disable_bg_video=k.disable_bg_video,
        hide_notifications=k.hide_notifications,
        show_splash_clock=k.show_splash_clock,
        quick_controls=k.quick_controls,
        logo_visuals=k.logo_visuals,
        quick_controls_clear=k.quick_controls_clear,
        drawer_clear=k.drawer_clear,
        slim_player=k.slim_player,
        hide_url=k.hide_url,
        hide_session_name=k.hide_session_name,
        hide_logo=k.hide_logo,
        hide_overlay=k.hide_overlay,
        visuals=GROUPS,
        default_visual=k.default_visual,
        lyrics=k.lyric_style(),
        fonts=FONTS,
        splash_delay=k.splash_delay,
        normalize_audio=k.normalize_audio,
        cdg_pixel_scaling=k.cdg_pixel_scaling,
        high_quality=k.high_quality,
        complete_transcode_before_play=k.complete_transcode_before_play,
        avsync=k.avsync,
        limit_user_songs_by=k.limit_user_songs_by,
        enable_fair_queue=k.enable_fair_queue,
        buffer_size=k.buffer_size,
        itunes_countries=ITUNES_COUNTRIES,
        itunes_search_country=itunes_search_country,
        browse_results_per_page=k.browse_results_per_page,
        per_page_options=per_page_options(k.browse_results_per_page),
        enable_folder_browsing=k.enable_folder_browsing,
        keep_awake=k.keep_awake,
        keep_awake_unsupported=keep_awake.unsupported_reason(),
    )


@info_bp.route("/info/stats")
def get_system_stats():
    """Get system statistics (CPU, Memory, Disk).

    Returns:
        JSON response with system stats.
    """
    if not is_admin():
        return jsonify({"error": "Unauthorized"}), 403

    # cpu
    try:
        # We can afford to block a bit here since it is async
        cpu = str(psutil.cpu_percent(interval=1)) + "%"
    except:
        cpu = _("CPU usage query unsupported")

    # mem
    memory = psutil.virtual_memory()
    available = round(memory.available / 1024.0 / 1024.0, 1)
    total = round(memory.total / 1024.0 / 1024.0, 1)
    memory_str = (
        str(available) + "MB free / " + str(total) + "MB total ( " + str(memory.percent) + "% )"
    )

    # disk
    disk = psutil.disk_usage("/")
    free = round(disk.free / 1024.0 / 1024.0 / 1024.0, 1)
    total = round(disk.total / 1024.0 / 1024.0 / 1024.0, 1)
    disk_str = str(free) + "GB free / " + str(total) + "GB total ( " + str(disk.percent) + "% )"

    return jsonify({"cpu": cpu, "memory": memory_str, "disk": disk_str})
