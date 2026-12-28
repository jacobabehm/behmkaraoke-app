"""Playback control routes for skip, pause, volume, and transpose."""

import flask_babel
from flask import jsonify, redirect, request, url_for
from flask_smorest import Blueprint

from pikaraoke.constants import MAX_SEMITONES
from pikaraoke.lib.current_app import (
    broadcast_event,
    device_singer,
    get_karaoke_instance,
    is_admin,
)
from pikaraoke.lib.visuals import CHOICES

_ = flask_babel.gettext


controller_bp = Blueprint("controller", __name__)


@controller_bp.before_request
def require_admin():
    """Playback belongs to the host. Hiding the buttons alone would not enforce it.

    The key and the guide vocal are the exceptions: they are for whoever is on stage.
    """
    if is_admin():
        return None
    if request.endpoint in ("controller.transpose", "controller.guide_vocal"):
        on_stage = get_karaoke_instance().playback_controller.now_playing_user
        if on_stage and on_stage.lower() == device_singer().lower():
            return None
        return jsonify(error="Only the singer and the host can change that"), 403
    return jsonify(error="Unauthorized"), 403


@controller_bp.route("/skip", methods=["POST"])
def skip():
    """Skip the currently playing song."""
    k = get_karaoke_instance()
    broadcast_event("skip", "user command")
    k.playback_controller.skip()
    return redirect(url_for("home.home"))


@controller_bp.route("/pause", methods=["POST"])
def pause():
    """Toggle pause/resume playback."""
    k = get_karaoke_instance()
    if k.playback_controller.is_paused:
        broadcast_event("play")
    else:
        broadcast_event("pause")
    k.playback_controller.pause()
    return redirect(url_for("home.home"))


@controller_bp.route("/transpose/<semitones>", methods=["POST"])
def transpose(semitones):
    """Transpose (pitch shift) the current song."""
    k = get_karaoke_instance()
    if not k.playback_controller.can_shift_key:
        broadcast_event("skip", "transpose current")
    k.transpose_current(max(-MAX_SEMITONES, min(MAX_SEMITONES, int(semitones))))
    return redirect(url_for("home.home"))


@controller_bp.route("/guide_vocal/<int:level>", methods=["POST"])
def guide_vocal(level):
    """Set how loud the original singer is. A host's choice also counts for next time."""
    get_karaoke_instance().set_guide_level(min(100, level), remember=is_admin())
    return jsonify(success=True)


@controller_bp.route("/visual", methods=["POST"])
def visual():
    """Set what moves behind the current song's lyrics. Only the host may."""
    choice = request.form.get("choice", "")
    if not is_admin():
        return jsonify(error="Unauthorized"), 403
    if choice and choice not in CHOICES:
        return jsonify(error="There is no such style"), 400
    get_karaoke_instance().choose_visual(choice)
    return jsonify(success=True)


@controller_bp.route("/restart", methods=["POST"])
def restart():
    """Restart the current song from the beginning."""
    k = get_karaoke_instance()
    broadcast_event("restart")
    k.restart()
    return redirect(url_for("home.home"))


@controller_bp.route("/volume/<volume>", methods=["POST"])
def volume(volume):
    """Set the playback volume."""
    k = get_karaoke_instance()
    broadcast_event("volume", volume)
    k.volume_change(float(volume))
    return redirect(url_for("home.home"))


@controller_bp.route("/vol_up", methods=["POST"])
def vol_up():
    """Increase volume by 10%."""
    k = get_karaoke_instance()
    broadcast_event("volume", "up")
    k.vol_up()
    return redirect(url_for("home.home"))


@controller_bp.route("/vol_down", methods=["POST"])
def vol_down():
    """Decrease volume by 10%."""
    k = get_karaoke_instance()
    broadcast_event("volume", "down")
    k.vol_down()
    return redirect(url_for("home.home"))
