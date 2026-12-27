"""Admin routes for system control and authentication."""

import threading
import time

import flask_babel
from flask import flash, jsonify, redirect, session, url_for
from flask_smorest import Blueprint
from marshmallow import Schema, fields, validate

from pikaraoke.lib.admin_auth import PIN_PATTERN
from pikaraoke.lib.current_app import get_admin_auth, get_karaoke_instance, is_admin
from pikaraoke.lib.restart import can_restart
from pikaraoke.lib.youtube_dl import upgrade_youtubedl

_ = flask_babel.gettext

admin_bp = Blueprint("admin", __name__)


class AdminPasswordForm(Schema):
    admin_password = fields.String(
        load_default="",
        validate=validate.Regexp(rf"^({PIN_PATTERN})?\Z"),
        metadata={"description": "New 4-digit host PIN; empty clears it"},
    )


class AuthForm(Schema):
    admin_password = fields.String(load_default="", metadata={"description": "Host PIN"})
    next = fields.String(
        load_default="/", metadata={"description": "URL to redirect to after login"}
    )


@admin_bp.route("/update_ytdl", methods=["POST"])
def update_ytdl():
    """Update yt-dlp to the latest version."""
    k = get_karaoke_instance()

    def update_youtube_dl():
        time.sleep(3)
        k.youtubedl_version = upgrade_youtubedl()

    if is_admin():
        flash(
            # MSG: Message shown after starting the yt-dlp update.
            _("Updating yt-dlp! Should take a minute or two... "),
            "is-warning",
        )
        th = threading.Thread(target=update_youtube_dl)
        th.start()
    else:
        # MSG: Message shown after trying to update yt-dlp without admin permissions.
        flash(_("You don't have permission to update yt-dlp"), "is-danger")
    return redirect(url_for("info.info", tab="general"))


@admin_bp.route("/library_stats")
def library_stats():
    """Return song count for the admin dashboard."""
    if not is_admin():
        return jsonify({"error": "Unauthorized"}), 403
    k = get_karaoke_instance()
    return jsonify({"song_count": len(k.song_manager.songs)})


@admin_bp.route("/sync_library", methods=["POST"])
def sync_library():
    """Trigger a background library scan."""
    if not is_admin():
        return jsonify({"error": "Unauthorized"}), 403
    k = get_karaoke_instance()
    started = k.sync_library()
    if started:
        return jsonify({"status": "started"})
    return jsonify({"status": "already_syncing"})


@admin_bp.route("/restart_app", methods=["POST"])
def restart_app():
    """Close BehmKaraoke and have its launcher start it again, with the same queue."""
    if not is_admin():
        return jsonify({"error": "Unauthorized"}), 403
    if not can_restart():
        return jsonify({"error": "Restart it on the computer it runs on."}), 409
    get_karaoke_instance().request_restart()
    return jsonify({"success": True})


@admin_bp.route("/auth", methods=["POST"])
@admin_bp.arguments(AuthForm, location="form")
def auth(form):
    """Authenticate as admin."""
    next_url = form["next"]

    # Validate next_url to prevent open redirect vulnerabilities
    if not next_url.startswith("/"):
        next_url = "/"

    admin_auth = get_admin_auth()
    if admin_auth.verify(form["admin_password"]):
        session["admin"] = admin_auth.session_token
        session.permanent = True
        # MSG: Message shown after logging in as admin successfully
        flash(_("You're logged in as host."), "is-success")
    else:
        # MSG: Message shown after failing to login as admin
        flash(_("That's not the right PIN."), "is-danger")
    return redirect(next_url)


@admin_bp.route("/logout", methods=["POST"])
def logout():
    """Give up the host controls on this device."""
    session.pop("admin", None)
    flash(_("You're logged out as host."), "is-success")
    return redirect(url_for("queue.queue"))


@admin_bp.route("/admin_password", methods=["POST"])
@admin_bp.arguments(AdminPasswordForm, location="form")
def set_admin_password(form):
    """Set, change or clear the admin password without restarting."""
    if not is_admin():
        # MSG: Message shown after trying to change the admin password without permission.
        flash(_("Only the host can change the PIN"), "is-danger")
        return redirect(url_for("info.info", tab="general"))

    # No current-password field: an admin session can already do everything else.
    password = form["admin_password"]
    admin_auth = get_admin_auth()
    admin_auth.set_password(password)
    if password:
        # set_password logged every device out; keep the one that just set it.
        session["admin"] = admin_auth.session_token
        session.permanent = True
        # MSG: Message shown after setting a new admin password.
        flash(_("PIN saved. Other devices need to log in again."), "is-success")
    else:
        # MSG: Message shown after clearing the admin password, making everyone an admin.
        flash(_("PIN removed. Guests can use the controls now."), "is-warning")
    return redirect(url_for("info.info", tab="general"))
