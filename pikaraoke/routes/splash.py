"""Splash screen / player display route."""

from flask import render_template, request
from flask_smorest import Blueprint

from pikaraoke.lib.current_app import get_karaoke_instance, get_site_name
from pikaraoke.lib.visuals import GROUPS

splash_bp = Blueprint("splash", __name__)


@splash_bp.route("/splash")
def splash():
    """Splash screen / player display for TV output."""
    k = get_karaoke_instance()
    site_name = get_site_name()
    return render_template(
        "splash.html",
        site_title=site_name,
        blank_page=True,
        url=k.url,
        wifi=k.guest_wifi,
        visuals=GROUPS,
        # "main" is the host's own window, with the controls. Anything else only shows.
        window="main" if request.args.get("window") == "main" else "",
        hide_url=k.hide_url,
        hide_session_name=k.hide_session_name,
        hide_logo=k.hide_logo,
        show_splash_clock=k.show_splash_clock,
        quick_controls=k.quick_controls,
        quick_controls_clear=k.quick_controls_clear,
        drawer_clear=k.drawer_clear,
        hide_overlay=k.hide_overlay,
        disable_bg_music=k.disable_bg_music or k.hold_music.enabled,
        disable_bg_video=k.disable_bg_video,
        logo_visuals=k.logo_visuals,
        bg_music_volume=k.bg_music_volume,
        has_bg_video=k.idle_screen.background_path() is not None,
    )
