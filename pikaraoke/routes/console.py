"""The host's management console: playback, queue, screens, hold music and Wi-Fi."""

import os
import tempfile
from datetime import date

from flask import jsonify, render_template, request, send_file
from flask_smorest import Blueprint
from gevent import get_hub
from marshmallow import Schema, fields, validate

from pikaraoke.karaoke import Karaoke
from pikaraoke.lib.backup import BackupError
from pikaraoke.lib.current_app import (
    broadcast_event,
    get_admin_auth,
    get_karaoke_instance,
    get_site_name,
    is_admin,
)
from pikaraoke.lib.guest_wifi import CHOICES
from pikaraoke.lib.hold_music import parse_link
from pikaraoke.lib.karaoke_maker import MakerError
from pikaraoke.lib.visuals import GROUPS
from pikaraoke.lib.screens import OFF, UNSET, second_displays
from pikaraoke.lib.sound_output import list_outputs
from pikaraoke.lib.youtube_playlist import parse_playlist_link

console_bp = Blueprint("console", __name__)

_LARGEST_UPLOAD = 300 * 1024 * 1024


class ScreenForm(Schema):
    display = fields.String(required=True)


class SoundForm(Schema):
    output = fields.String(required=True)


class HoldMusicForm(Schema):
    link = fields.String(load_default="")
    enabled = fields.Boolean(required=True)


class PlaylistForm(Schema):
    link = fields.String(load_default="")


class IdleScreenForm(Schema):
    kind = fields.String(required=True, validate=validate.OneOf(["music", "background"]))
    name = fields.String(required=True)


class SongForm(Schema):
    artist = fields.String(required=True, validate=validate.Length(min=1, max=100))
    title = fields.String(required=True, validate=validate.Length(min=1, max=100))


class MakeForm(SongForm):
    video_id = fields.String(required=True, validate=validate.Regexp(r"^[\w-]{11}$"))
    lyrics_id = fields.Integer(required=True)
    # A song that the homemade one takes the place of.
    replaces = fields.String(load_default="")


class GuestWifiForm(Schema):
    # The network the host was looking at, in case the computer has moved since.
    network = fields.String(required=True)
    show = fields.String(required=True, validate=validate.OneOf(CHOICES))


@console_bp.before_request
def require_admin():
    """Guests get a login page in place of the console, and nothing else here."""
    if is_admin():
        return None
    if request.endpoint in ("console.console", "console.make_page"):
        return render_template(
            "console_login.html",
            site_title=get_site_name(),
            title="Host login",
        )
    return jsonify(error="Unauthorized"), 403


@console_bp.route("/console")
def console():
    """The live page: the current song's controls and the queue."""
    k = get_karaoke_instance()
    return render_template(
        "console.html",
        site_title=get_site_name(),
        title="Live",
        is_transpose_enabled=k.is_transpose_enabled,
        volume=k.volume,
        visuals=GROUPS,
        **_questions(k),
    )


def _questions(k: Karaoke) -> dict:
    """What Live asks or warns about, at the moment it applies."""
    ask_display = k.screens is not None and k.screens.assignment("second") == UNSET
    return {
        "wifi": k.guest_wifi if k.guest_wifi.must_ask else None,
        "displays": second_displays() if ask_display else [],
        "missing_sound": k.sound_output.missing(),
        "admin_password_set": get_admin_auth().is_password_set(),
    }


@console_bp.route("/console/notices")
def notices():
    """The questions and warnings on Live, which a plug or a network can change mid-party."""
    return render_template("partials/notices.html", **_questions(get_karaoke_instance()))


@console_bp.route("/make")
def make_page():
    """The page that makes a karaoke version from a studio recording."""
    k = get_karaoke_instance()
    old = request.args.get("replaces")
    return render_template(
        "make.html",
        site_title=get_site_name(),
        title="Songs",
        replaces=str(k.song_names.of(old)) if old in k.song_manager.songs else "",
    )


@console_bp.route("/console/state")
def state():
    """What the console polls: displays, screens and hold music."""
    k = get_karaoke_instance()
    return jsonify(
        displays=second_displays() if k.screens else [],
        screens=k.screens.status() if k.screens else [],
        sound=k.sound_output.status(),
        hold_music=k.hold_music.status(),
        maker=k.maker.status(),
        youtube=k.youtube_playlist.status(),
        idle_screen=_idle_screen_state(k),
    )


def _idle_screen_state(k: Karaoke) -> dict:
    off = {"music": k.disable_bg_music, "background": k.disable_bg_video}
    return {
        kind: {
            "choice": OFF if off[kind] else k.idle_screen.choice(kind),
            "options": k.idle_screen.options(kind),
        }
        for kind in off
    }


def _show_idle_screen(k: Karaoke) -> None:
    broadcast_event(
        "idle_screen_update",
        {
            "music": not (k.disable_bg_music or k.hold_music.enabled),
            "background": not k.disable_bg_video,
        },
    )


def _use(kind: str, name: str) -> bool:
    k = get_karaoke_instance()
    if name != OFF and not k.idle_screen.choose(kind, name):
        return False
    pref = "disable_bg_music" if kind == "music" else "disable_bg_video"
    k.preferences.set(pref, name == OFF)
    _show_idle_screen(k)
    return True


@console_bp.route("/console/idle_screen", methods=["POST"])
@console_bp.arguments(IdleScreenForm, location="form")
def choose_idle_screen(form):
    """Pick the music or background for when nobody is singing, or turn it off."""
    if not _use(form["kind"], form["name"]):
        return jsonify(error="That file is no longer there"), 404
    return jsonify(success=True)


@console_bp.route("/console/idle_screen/files", methods=["POST"])
def add_idle_screen_file():
    """Add the host's own track or video, and use it."""
    if (request.content_length or 0) > _LARGEST_UPLOAD:
        return jsonify(error="That file is over 300 MB"), 413
    upload = request.files.get("file")
    k = get_karaoke_instance()
    added = k.idle_screen.add(upload.filename, upload.stream) if upload else None
    if added is None:
        return jsonify(error="Choose an MP3, M4A or OGG song, or an MP4 video"), 400
    _use(*added)
    return jsonify(success=True)


@console_bp.route("/console/idle_screen/files/delete", methods=["POST"])
@console_bp.arguments(IdleScreenForm, location="form")
def remove_idle_screen_file(form):
    """Delete one of the host's own files."""
    k = get_karaoke_instance()
    if not k.idle_screen.remove(form["kind"], form["name"]):
        return jsonify(error="Only files you added can be removed"), 404
    _show_idle_screen(k)
    return jsonify(success=True)


@console_bp.route("/console/screens", methods=["POST"])
@console_bp.arguments(ScreenForm, location="form")
def assign_screen(form):
    """Show the performer screen on a second display, or turn that off."""
    k = get_karaoke_instance()
    if not k.screens:
        return jsonify(error="Screens can only be placed when running in Hyprland"), 409
    if form["display"] not in {OFF, *(d["id"] for d in second_displays())}:
        return jsonify(error="That display is not connected"), 400
    k.screens.assign("second", form["display"])
    return jsonify(success=True)


@console_bp.route("/console/sound", methods=["POST"])
@console_bp.arguments(SoundForm, location="form")
def choose_sound(form):
    """Choose which of this computer's outputs the sound plays through."""
    output = next((o for o in list_outputs() if o["id"] == form["output"]), None)
    if output is None:
        return jsonify(error="That output is not connected"), 400
    get_karaoke_instance().sound_output.choose(output)
    return jsonify(success=True)


@console_bp.route("/console/sound/test", methods=["POST"])
def test_sound():
    """Play a few seconds of applause through the current output."""
    get_karaoke_instance().sound_output.test()
    return jsonify(success=True)


@console_bp.route("/console/hold_music", methods=["POST"])
@console_bp.arguments(HoldMusicForm, location="form")
def configure_hold_music(form):
    """Save the Spotify playlist and switch hold music on or off."""
    uri = parse_link(form["link"]) if form["link"] else ""
    if uri is None or (form["enabled"] and not uri):
        return jsonify(error="Paste a Spotify playlist, album or artist link"), 400
    k = get_karaoke_instance()
    k.hold_music.configure(uri, form["enabled"])
    # The built-in background music would otherwise play over it.
    broadcast_event(
        "preferences_update",
        {"key": "disable_bg_music", "value": form["enabled"] or k.disable_bg_music},
    )
    return jsonify(success=True)


@console_bp.route("/console/hold_music/<any(play, pause, next):action>", methods=["POST"])
def control_hold_music(action):
    """Manual play, pause and next."""
    if not get_karaoke_instance().hold_music.control(action):
        return jsonify(error="Spotify is not running"), 409
    return jsonify(success=True)


@console_bp.route("/console/youtube", methods=["POST"])
@console_bp.arguments(PlaylistForm, location="form")
def set_youtube_playlist(form):
    """Use a playlist, or stop using one when the link is empty."""
    playlist = parse_playlist_link(form["link"]) if form["link"].strip() else ""
    if playlist is None:
        return jsonify(error="Paste the link to a YouTube playlist, from its Share button"), 400
    get_karaoke_instance().youtube_playlist.configure(playlist)
    return jsonify(success=True)


@console_bp.route("/console/youtube/check", methods=["POST"])
def check_youtube_playlist():
    """Look for new songs in the playlist now."""
    get_karaoke_instance().youtube_playlist.check()
    return jsonify(success=True)


@console_bp.route("/console/update")
def update_status():
    """Which version this is, and whether there is a newer one."""
    updates = get_karaoke_instance().updates
    if not updates.blocked():
        updates.check()
    return jsonify(updates.status())


@console_bp.route("/console/update", methods=["POST"])
def install_update():
    """Download the newest version and restart into it."""
    if not get_karaoke_instance().updates.install():
        return jsonify(error="There is nothing to install right now."), 409
    return jsonify(success=True)


@console_bp.route("/console/backup")
def download_backup():
    """Everything another computer needs to carry on from here, as one file."""
    backup = get_karaoke_instance().backup
    contents, files = backup.contents(), backup.own_files()
    packed = tempfile.TemporaryFile()
    # Packing videos takes seconds, and must not hold up the song that is playing.
    get_hub().threadpool.apply(backup.write, (packed, contents, files))
    packed.seek(0)
    name = f"BehmKaraoke backup {date.today().isoformat()}.zip"
    return send_file(packed, "application/zip", as_attachment=True, download_name=name)


@console_bp.route("/console/backup", methods=["POST"])
def restore_backup():
    """Add what a backup file holds to this computer."""
    k = get_karaoke_instance()
    upload = request.files.get("file")
    if not upload:
        return jsonify(error="Choose a backup file first."), 400
    try:
        contents = k.backup.read(upload.stream)
        for path in get_hub().threadpool.apply(k.backup.unpack_songs, (upload.stream,)):
            if os.path.splitext(path)[1].lower() not in (".cdg", ".ass"):
                k.song_manager.register_download(path)
        restored = k.backup.restore(contents)
    except BackupError as e:
        return jsonify(error=str(e)), 400
    except OSError:
        return jsonify(error="There isn't enough room on this computer."), 507
    k.preferences.apply_all()
    return jsonify(restored)


@console_bp.route("/console/maker/find")
@console_bp.arguments(SongForm, location="query")
def find_recordings(form):
    """Studio recordings that a karaoke version could be made from."""
    try:
        choices = get_karaoke_instance().maker.find(form["artist"].strip(), form["title"].strip())
    except MakerError as e:
        return jsonify(error=str(e)), 404
    return jsonify(choices=choices)


@console_bp.route("/console/maker", methods=["POST"])
@console_bp.arguments(MakeForm, location="form")
def make_song(form):
    """Start making a karaoke version of the chosen recording."""
    k = get_karaoke_instance()

    def replace(new: str) -> None:
        if form["replaces"] and k.library.replace_with(form["replaces"], new):
            k.events.emit("library_changed")

    try:
        k.maker.make(
            form["artist"].strip(),
            form["title"].strip(),
            form["video_id"],
            form["lyrics_id"],
            replace,
        )
    except MakerError as e:
        return jsonify(error=str(e)), 409
    return jsonify(success=True)


@console_bp.route("/console/maker/cancel", methods=["POST"])
def cancel_song():
    """Stop making the current song."""
    get_karaoke_instance().maker.cancel()
    return jsonify(success=True)


@console_bp.route("/console/guest_wifi", methods=["POST"])
@console_bp.arguments(GuestWifiForm, location="form")
def choose_guest_wifi(form):
    """Choose what guests are shown about the network this computer is on."""
    wifi = get_karaoke_instance().guest_wifi
    wifi.refresh()
    if wifi.network is None or wifi.network.uuid != form["network"]:
        return jsonify(error="This computer changed networks. Reload the page."), 409
    wifi.choose(form["network"], form["show"])
    broadcast_event("guest_wifi_update", {"visible": wifi.visible})
    return jsonify(success=True)
