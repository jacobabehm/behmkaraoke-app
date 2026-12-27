"""Background music streaming routes."""

import os
import random

from flask import abort, jsonify, send_file, url_for
from flask_smorest import Blueprint

from pikaraoke.lib.current_app import get_karaoke_instance

background_music_bp = Blueprint("bg_music", __name__)


@background_music_bp.route("/bg_music/<file>", methods=["GET"])
def bg_music(file):
    """Stream a background music file.

    `file` comes from the URL, so it is only ever looked up among the known
    tracks and never joined to a path.
    """
    path = get_karaoke_instance().idle_screen.files("music").get(file)
    if path is None:
        abort(404)
    return send_file(os.path.abspath(path), conditional=True)


@background_music_bp.route("/bg_playlist", methods=["GET"])
def bg_playlist():
    """Get a randomized background music playlist."""
    tracks = get_karaoke_instance().idle_screen.playlist()
    random.shuffle(tracks)
    return jsonify([url_for("bg_music.bg_music", file=name) for name in tracks])
