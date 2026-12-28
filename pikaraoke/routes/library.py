"""The host's Library page: fixing names, sorting out copies, replacing and deleting."""

from __future__ import annotations

from flask import Response, jsonify, redirect, render_template, request, send_file, url_for
from flask_smorest import Blueprint
from marshmallow import Schema, fields, validate

from pikaraoke.lib.current_app import get_karaoke_instance, get_site_name, is_admin
from pikaraoke.lib.karaoke_maker import MakerError, is_homemade, timed_words
from pikaraoke.lib.search_ranking import rank
from pikaraoke.routes.search import doubts, youtube_search

library_bp = Blueprint("library", __name__)

_GONE = "That song is no longer in the library."


class SongQuery(Schema):
    song = fields.String(required=True)


class NameBody(SongQuery):
    title = fields.String(required=True, validate=validate.Regexp(r".*\S"))
    artist = fields.String(load_default="")


class SongsBody(Schema):
    songs = fields.List(fields.String(), required=True, validate=validate.Length(min=1))


class DeleteBody(SongsBody):
    to_save_space = fields.Boolean(load_default=False)


class LimitBody(Schema):
    gb = fields.Float(required=True, validate=validate.Range(min=0, max=1_000_000))


class KeepOneBody(SongsBody):
    keep = fields.String(required=True)


class VersionsQuery(Schema):
    q = fields.String(required=True)


class ReplaceBody(SongQuery):
    video_id = fields.String(required=True, validate=validate.Regexp(r"^[\w-]{11}$"))
    title = fields.String(required=True)


class LyricsBody(SongQuery):
    lyrics = fields.String(required=True, validate=validate.Length(max=20000))


@library_bp.before_request
def require_host():
    """Everything here changes what everybody sees, so none of it is for guests."""
    if is_admin():
        return None
    if request.method == "GET" and request.endpoint == "library.library":
        return redirect(url_for("files.browse"))
    return jsonify(error="Only the host can do that."), 403


def _changed(**answer):
    """Answer, and have the page show the library as it is now."""
    get_karaoke_instance().events.emit("library_changed")
    return jsonify(success=True, **answer)


@library_bp.route("/library")
def library():
    """The page itself. Its script asks for the songs."""
    return render_template("library.html", site_title=get_site_name(), title="Songs")


@library_bp.route("/library/songs")
def songs():
    """Every song, and the groups that look like copies of one song."""
    k = get_karaoke_instance()
    found = k.library.songs()
    return jsonify(
        songs=found,
        copies=k.library.copies(),
        artists=k.song_names.artists(),
        limit_gb=k.preferences.get_or_default("library_limit_gb"),
        expendable=k.library.expendable(found),
    )


@library_bp.route("/library/limit", methods=["POST"])
@library_bp.arguments(LimitBody)
def limit(body):
    """Set how much space the songs may take. Nothing is deleted until the host agrees."""
    success, message = get_karaoke_instance().preferences.set(
        "library_limit_gb", f"{body['gb']:.10g}"
    )
    return _changed() if success else (jsonify(error=message), 500)


@library_bp.route("/library/play")
@library_bp.arguments(SongQuery, location="query")
def play(query):
    """A song's own file, to look at on this device."""
    if query["song"] not in get_karaoke_instance().song_manager.songs:
        return jsonify(error=_GONE), 404
    return send_file(query["song"], conditional=True)


@library_bp.route("/library/subtitles")
@library_bp.arguments(SongQuery, location="query")
def subtitles(query):
    """The words of a homemade song, to preview it with."""
    k = get_karaoke_instance()
    if query["song"] not in k.song_manager.songs:
        return jsonify(error=_GONE), 404
    words = timed_words(query["song"])
    if not words:
        return jsonify(error="The video shows its own words"), 404
    return Response(k.subtitles(query["song"], words), mimetype="text/plain")


@library_bp.route("/library/name", methods=["POST"])
@library_bp.arguments(NameBody)
def rename(body):
    """Store the title and artist the host typed into the list."""
    k = get_karaoke_instance()
    if body["song"] not in k.song_manager.songs:
        return jsonify(error=_GONE), 404
    k.song_names.edit(body["song"], body["title"], body["artist"])
    return jsonify(success=True)


@library_bp.route("/library/delete", methods=["POST"])
@library_bp.arguments(DeleteBody)
def delete(body):
    """Delete the chosen songs, except those that are playing or queued.

    To save space, a song that became a favorite while the host was looking stays as well.
    """
    library, chosen = get_karaoke_instance().library, body["songs"]
    if body["to_save_space"]:
        allowed = set(library.expendable(library.songs()))
        chosen = [song for song in chosen if song in allowed]
    gone, in_use = library.delete(chosen)
    return _changed(deleted=len(gone), in_use=len(in_use), spared=len(body["songs"]) - len(chosen))


@library_bp.route("/library/copies/keep-one", methods=["POST"])
@library_bp.arguments(KeepOneBody)
def keep_one(body):
    """Keep one copy, which takes over the favorites, keys and history of the others."""
    k = get_karaoke_instance()
    in_use = 0
    for song in body["songs"]:
        if song == body["keep"]:
            continue
        try:
            in_use += not k.library.replace(song, body["keep"])
        except ValueError:
            return jsonify(error=_GONE), 404
    return _changed(in_use=in_use)


@library_bp.route("/library/copies/keep-all", methods=["POST"])
@library_bp.arguments(SongsBody)
def keep_all(body):
    """Stop showing these songs as copies of each other."""
    get_karaoke_instance().library.keep_all(body["songs"])
    return _changed()


@library_bp.route("/library/versions")
@library_bp.arguments(VersionsQuery, location="query")
def versions(query):
    """Karaoke videos that could take a song's place, the doubtful ones marked."""
    text = query["q"].strip()
    found = rank(list(youtube_search(f"{text} karaoke")), text, True)
    held = get_karaoke_instance().db.get_paths_by_youtube_ids([r.video_id for r in found])
    set_aside, unsure = doubts([r for r in found if r.video_id not in held], text)
    doubt = {**dict.fromkeys(unsure, "Could not spot any lyrics. Preview it first."), **set_aside}
    return jsonify(
        versions=[
            {
                "video_id": r.video_id,
                "title": r.title,
                "channel": r.channel,
                "duration": r.duration,
                "doubt": doubt.get(r.video_id, ""),
                "ours": held.get(r.video_id, ""),
            }
            for r in found
        ]
    )


@library_bp.route("/library/replace", methods=["POST"])
@library_bp.arguments(ReplaceBody)
def replace(body):
    """Have a YouTube video take a song's place, downloading it first if need be."""
    k = get_karaoke_instance()
    old, video_id = body["song"], body["video_id"]
    if old not in k.song_manager.songs:
        return jsonify(error=_GONE), 404
    held = k.db.get_paths_by_youtube_ids([video_id]).get(video_id)
    if held == old:
        return jsonify(error="That is the version we have."), 409
    done = k.library.replace_with(old, video_id)
    if not held and video_id not in k.download_manager.waiting_ids():
        k.download_manager.queue_download(
            f"https://www.youtube.com/watch?v={video_id}", title=body["title"]
        )
    return _changed(done=done)


@library_bp.route("/library/replace/cancel", methods=["POST"])
@library_bp.arguments(SongQuery)
def cancel_replace(body):
    """Keep the old song after all. A video that is on its way joins the library too."""
    get_karaoke_instance().library.keep_after_all(body["song"])
    return _changed()


@library_bp.route("/library/lyrics")
@library_bp.arguments(SongQuery, location="query")
def lyrics_page(query):
    """The page where the host corrects the words of a homemade song."""
    k = get_karaoke_instance()
    song = query["song"]
    if song not in k.song_manager.songs or not is_homemade(song):
        return redirect(url_for("library.library"))
    name = k.song_names.of(song)
    lyrics, own, problem = "", False, ""
    try:
        lyrics, own = k.maker.lyrics_of(song, name.artist, name.title)
    except MakerError as e:
        problem = str(e)
    return render_template(
        "lyrics.html",
        site_title=get_site_name(),
        title="Edit lyrics",
        song=song,
        name=name,
        lyrics=lyrics,
        own=own,
        problem=problem,
    )


@library_bp.route("/library/lyrics", methods=["POST"])
@library_bp.arguments(LyricsBody)
def change_lyrics(body):
    """Start drawing a homemade song again with the edited words."""
    k = get_karaoke_instance()
    if body["song"] not in k.song_manager.songs or not is_homemade(body["song"]):
        return jsonify(error=_GONE), 404
    name = k.song_names.of(body["song"])
    try:
        k.maker.change_lyrics(body["song"], name.artist, name.title, body["lyrics"])
    except MakerError as e:
        return jsonify(error=str(e)), 409
    return jsonify(success=True)
