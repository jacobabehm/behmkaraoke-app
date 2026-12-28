"""File management routes for browsing, editing, and deleting songs."""

from __future__ import annotations

import math
import os

import flask_babel
from flask import flash, jsonify, redirect, render_template, request, url_for
from flask_smorest import Blueprint
from marshmallow import Schema, fields, validate

from pikaraoke.constants import MAX_SEMITONES, per_page_options
from pikaraoke.lib.current_app import device_singer, get_karaoke_instance, get_site_name, is_admin
from pikaraoke.lib.karaoke_maker import is_homemade

_ = flask_babel.gettext

# On the device, not in config.ini: one server serves every phone in the room,
# so a browsing choice written server-side moves everyone's default.
_PER_PAGE_COOKIE = "browse_per_page"


def _results_per_page(server_default: int, options: list[int]) -> int:
    """This device's page size, falling back to the server-wide default.

    Sizes off the menu are ignored: the cookie is user-editable, and a hand-set
    50000 would render every row on a Pi that is also decoding video.
    """
    try:
        chosen = int(request.cookies.get(_PER_PAGE_COOKIE, ""))
    except ValueError:
        return server_default
    return chosen if chosen in options else server_default


files_bp = Blueprint("files", __name__)


def _build_breadcrumbs(folder: str) -> list[dict[str, str]]:
    """Trail of {name, folder} entries for each segment of a folder key."""
    if not folder:
        return []
    parts = folder.split("/")
    return [{"name": part, "folder": "/".join(parts[: i + 1])} for i, part in enumerate(parts)]


class SongReferrerQuery(Schema):
    song = fields.String(required=True, metadata={"description": "Path to the song file"})
    referrer = fields.String(metadata={"description": "URL to redirect back to"})


class EditSongForm(Schema):
    song = fields.String(required=True, metadata={"description": "Path to the song file"})
    title = fields.String(required=True, validate=validate.Regexp(r".*\S"))
    artist = fields.String(load_default="")
    referrer = fields.String(metadata={"description": "URL to redirect back to after editing"})


class FavoriteForm(Schema):
    song = fields.String(required=True, metadata={"description": "Path to the song file"})
    saved = fields.Boolean(required=True, metadata={"description": "Save or remove the song"})


class FavoriteKeyForm(Schema):
    song = fields.String(required=True, metadata={"description": "Path to the song file"})
    semitones = fields.Integer(
        required=True,
        validate=validate.Range(-MAX_SEMITONES, MAX_SEMITONES),
        metadata={"description": "Key to sing it in, as semitones from the original"},
    )


class RenameSingerForm(Schema):
    # Only a generated name: moving off a real one may be handing the phone over.
    old_name = fields.String(required=True, validate=validate.Regexp(r"^Anon-\w{4}$"))


class NameForm(Schema):
    name = fields.String(required=True)


@files_bp.route("/favorites", methods=["POST"])
@files_bp.arguments(FavoriteForm, location="form")
def set_favorite(form):
    """Save a song to this singer's favorites, or remove it."""
    singer = device_singer()
    if not singer:
        return jsonify(error="Enter your name first"), 400
    k = get_karaoke_instance()
    if not k.favorites.set(singer, form["song"], form["saved"]):
        return jsonify(error="That song is no longer in the library"), 404
    # A key picked before the heart was tapped is worth keeping too.
    if form["saved"] and (key := k.current_key(singer, form["song"])):
        k.favorites.save_key(singer, form["song"], key)
    return jsonify(success=True)


@files_bp.route("/favorites/saved")
def saved_favorites():
    """The files this singer has saved, for the hearts on the lineup."""
    return jsonify(list(get_karaoke_instance().favorites.keys_for(device_singer())))


@files_bp.route("/favorites/key", methods=["POST"])
@files_bp.arguments(FavoriteKeyForm, location="form")
def set_favorite_key(form):
    """Change the key saved with one of this singer's favorites."""
    k = get_karaoke_instance()
    singer, song, semitones = device_singer(), form["song"], form["semitones"]
    if not k.favorites.save_key(singer, song, semitones):
        return jsonify(error="That song is no longer one of your favorites"), 404
    # If they are already waiting to sing it, they mean this time too.
    if (k.queue_manager.owner_of(song) or "").lower() == singer.lower():
        k.queue_manager.set_semitones(song, semitones)
    return jsonify(success=True)


@files_bp.route("/name/known", methods=["POST"])
@files_bp.arguments(NameForm, location="form")
def known_name(form):
    """Whether somebody here already goes by a name, so a newcomer can be asked."""
    return jsonify(known=get_karaoke_instance().knows_singer(form["name"]))


@files_bp.route("/favorites/rename", methods=["POST"])
@files_bp.arguments(RenameSingerForm, location="form")
def rename_singer(form):
    """Carry favorites over when a device swaps its generated name for a real one."""
    singer = device_singer()
    if singer:
        get_karaoke_instance().favorites.rename_singer(form["old_name"], singer)
    return jsonify(success=True)


@files_bp.route("/favorites", methods=["GET"], endpoint="favorites")
@files_bp.route("/browse", methods=["GET"])
def browse():
    """The song library, or this singer's favorites from it."""
    favorites_only = request.endpoint == "files.favorites"
    k = get_karaoke_instance()
    site_name = get_site_name()
    q = (request.args.get("q") or "").strip()
    letter = request.args.get("letter")

    # `view=folders` scopes the listing to one directory, so the folder is a scope
    # and q/letter are filters within it. An unknown folder -- including a "../"
    # traversal attempt -- is not a key in the tree, so it clamps to the root
    # rather than being validated against the filesystem.
    #
    # Folder browsing is opt-in. The empty tree stands in when it is off, which
    # drops the toggle and makes a bookmarked ?view=folders fall back to the flat
    # list rather than 404 -- the preference can be turned off while a phone is
    # sitting on a folder page.
    folder_browsing = k.enable_folder_browsing and not favorites_only
    folder_tree = k.song_manager.folder_tree() if folder_browsing else {"": []}
    has_subfolders = bool(folder_tree[""])
    in_folders = has_subfolders and request.args.get("view") == "folders"
    folder = request.args.get("folder", "") if in_folders else ""
    if folder not in folder_tree:
        folder = ""

    if in_folders:
        in_scope = k.song_manager.songs_in_folder(folder)
    else:
        in_scope = list(k.song_manager.songs)
    sort = request.args.get("sort")
    sort = sort if sort in ("artist", "date") else "title"
    # The A-Z bar follows the names the list is in order of.
    letters_by = "artist" if sort == "artist" else "title"
    initials = {song: k.song_names.initial(song, letters_by) for song in in_scope}

    # A text query and a letter jump are two different intents, so q wins.
    if q:
        available_songs = k.song_names.matching(in_scope, q)
    elif letter:
        available_songs = [song for song in in_scope if initials[song] == letter.lower()]
    else:
        available_songs = in_scope

    saved = k.favorites.keys_for(device_singer())
    if favorites_only:
        available_songs = [song for song in available_songs if song in saved]

    # Filtering stays above the date sort so getmtime() only stats the filtered
    # songs -- on a USB or SMB mounted library that is the difference between
    # ~50 stats and ~2000, and gevent does not yield during filesystem I/O.
    if sort == "date":
        songs = sorted(available_songs, key=os.path.getmtime, reverse=True)
    else:
        songs = k.song_names.ordered(available_songs, sort)

    size_options = per_page_options(k.browse_results_per_page)
    results_per_page = _results_per_page(k.browse_results_per_page, size_options)
    # `songs` is already filtered, so the filtered count is the only count there is.
    total = len(songs)
    # Resolved before the URLs below are built, so the pager links and the edit
    # referrer describe the page that was rendered rather than the one asked for.
    # Junk, a zero and a page past the end all land somewhere real: the pager links
    # to the page either side of this one, and a bookmark is not worth a 500.
    try:
        page = int(request.args.get("page", 1))
    except ValueError:
        page = 1
    page = min(max(page, 1), max(1, math.ceil(total / results_per_page)))
    start_index = (page - 1) * results_per_page

    args = request.args.copy()
    args.pop("_", None)
    # Without this the fragment renders pagination links carrying partial=1, so
    # clicking page 2 inside a swapped result table lands on a bare <table> with
    # no nav or stylesheet. The same leak poisons current_url, which becomes the
    # edit button's referrer.
    args.pop("partial", None)
    # Rewritten rather than passed through, because the clamps above may have
    # dropped a folder or a page the request asked for. These args build the
    # pagination links and the edit referrer, so they have to describe what was
    # rendered -- an edit started from a clamped page comes back to a real one.
    args.pop("view", None)
    args.pop("folder", None)
    if in_folders:
        args["view"] = "folders"
        if folder:
            args["folder"] = folder
    args["page"] = page

    current_url = url_for(request.endpoint, **args.to_dict())

    # Substituted into the rendered URL rather than appended, which would have to
    # guess whether the separator is "?" or "&". Unreserved characters, so url_for's
    # percent-encoding hands it back untouched; partials/pager.html replaces it.
    args["page"] = "PAGENUMBER"
    page_href = url_for(request.endpoint, **args.to_dict())

    admin = is_admin()
    context = {
        "page": page,
        "per_page": results_per_page,
        # Everyone, not just the host: the size is per-device now.
        "per_page_options": size_options,
        "total": total,
        "skip": start_index,
        "page_href": page_href,
        "sort": sort,
        "site_title": site_name,
        "letter": letter,
        # Scoped, not filtered: the alpha bar sits outside the swapped fragment, so
        # which letters it offers must not move as the user types.
        "letters": set(initials.values()),
        "q": q,
        # MSG: Title of the page listing the songs already on this machine.
        "title": "Favorites" if favorites_only else _("Songs"),
        "listing": request.endpoint,
        "favorites_only": favorites_only,
        "can_transpose": k.is_transpose_enabled,
        "song_name": k.song_names.of,
        "is_homemade": is_homemade,
        "saved": saved,
        "songs": songs[start_index : start_index + results_per_page],
        "admin": admin,
        "current_url": current_url,
        "view": "folders" if in_folders else "",
        "folder": folder,
        "subfolders": folder_tree[folder] if in_folders else [],
        "breadcrumbs": _build_breadcrumbs(folder),
        # Drives whether the folder toggle is offered at all: a flat library never
        # sees it, so nothing about the page changes for those users.
        "has_subfolders": has_subfolders,
    }
    # Filter keystrokes ask for the result table alone. Rendering base.html per
    # keystroke is pure Python, so on a Pi it blocks the event loop as surely as
    # it wastes bytes over the hotspot. Built from one context dict so the two
    # paths cannot drift.
    if request.args.get("partial"):
        return render_template("partials/browse_results.html", **context)
    return render_template("files.html", **context)


@files_bp.route("/files/delete", methods=["POST"])
@files_bp.arguments(SongReferrerQuery, location="query")
def delete_file(query):
    """Delete a song file."""
    k = get_karaoke_instance()
    song_path = query["song"]
    referrer = query.get("referrer") or url_for("files.browse")
    if not is_admin():
        flash(_("You don't have permission to delete songs"), "is-danger")
        return redirect(referrer)
    if k.is_song_in_use(song_path):
        flash(
            # MSG: Message shown after trying to delete a song that is queued or playing.
            _("Error: Can't delete this song because it is queued or playing") + ": " + song_path,
            "is-danger",
        )
    else:
        k.song_manager.delete(song_path)
        # MSG: Message shown after deleting a song. Followed by the song path
        flash(
            _("Song deleted: %s") % k.song_manager.display_name_from_path(song_path),
            "is-warning",
        )
    return redirect(referrer)


@files_bp.route("/files/edit", methods=["GET"])
@files_bp.arguments(SongReferrerQuery, location="query")
def edit_file(query):
    """Show the page where the host corrects a song's title and artist."""
    k = get_karaoke_instance()
    song_path = query["song"]
    referrer = query.get("referrer") or url_for("files.browse")
    if not is_admin():
        flash(_("You don't have permission to rename songs"), "is-danger")
        return redirect(referrer)
    name = k.song_names.of(song_path)
    return render_template(
        "edit.html",
        site_title=get_site_name(),
        title="Edit song",
        song=song_path,
        file_name=os.path.basename(song_path),
        song_title=name.title,
        song_artist=name.artist,
        artists=k.song_names.artists(),
        referrer=referrer,
    )


@files_bp.route("/files/edit", methods=["POST"])
@files_bp.arguments(EditSongForm, location="form")
def save_song_name(form):
    """Store the title and artist the host typed."""
    k = get_karaoke_instance()
    referrer = form.get("referrer") or url_for("files.browse")
    if not is_admin():
        flash(_("You don't have permission to rename songs"), "is-danger")
    elif form["song"] not in k.song_manager.songs:
        flash("That song is no longer in the library", "is-danger")
    else:
        k.song_names.edit(form["song"], form["title"], form["artist"])
        flash("Saved", "is-success")
    return redirect(referrer)
