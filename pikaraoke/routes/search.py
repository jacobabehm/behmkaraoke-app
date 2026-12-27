"""YouTube search and download routes."""

from __future__ import annotations

import functools
import time

from flask import jsonify, redirect, render_template, request, url_for
from flask_smorest import Blueprint
from marshmallow import Schema, fields

from pikaraoke.karaoke import Karaoke
from pikaraoke.lib.current_app import get_karaoke_instance
from pikaraoke.lib.duplicates import DuplicateFinder
from pikaraoke.lib.lyric_check import without_lyrics
from pikaraoke.lib.search_ranking import is_audio_only, is_midi, promises_lyrics, rank
from pikaraoke.lib.youtube_dl import (
    SearchResult,
    get_search_results,
    get_stream_url,
    get_youtube_id_from_url,
    is_embeddable,
)

search_bp = Blueprint("search", __name__)


_CACHE_SECONDS = 600


class ResultsQuery(Schema):
    q = fields.String(required=True, metadata={"description": "Song to look for, or a YouTube URL"})
    non_karaoke = fields.Boolean(load_default=False)


class PreviewQuery(Schema):
    url = fields.String(required=True, metadata={"description": "YouTube video URL to preview"})


class DownloadBody(Schema):
    song_url = fields.String(required=True, metadata={"description": "YouTube URL to download"})
    song_added_by = fields.String(
        required=True, metadata={"description": "Name of the user requesting the download"}
    )
    song_title = fields.String(
        required=True, metadata={"description": "Display title for the song"}
    )
    queue = fields.Boolean(
        load_default=False, metadata={"description": "Whether to queue the song after download"}
    )


@search_bp.app_template_filter("compact_number")
def compact_number(value: int) -> str:
    """A view count as YouTube writes it: 851439 becomes 851K."""
    for size, suffix in ((1_000_000_000, "B"), (1_000_000, "M"), (1_000, "K")):
        if value >= size:
            scaled = value / size
            return f"{scaled:.1f}{suffix}" if scaled < 10 else f"{int(scaled)}{suffix}"
    return str(value)


@functools.lru_cache(maxsize=200)
def _cached_search(query: str, _period: int) -> tuple[SearchResult, ...]:
    return tuple(get_search_results(query))


def _youtube_search(query: str) -> tuple[SearchResult, ...]:
    """Search YouTube, reusing an answer from the last few minutes.

    A room full of phones asks for the same songs, and each miss runs yt-dlp.
    """
    return _cached_search(query, int(time.time() // _CACHE_SECONDS))


@search_bp.route("/search", methods=["GET"])
def search():
    """The old Add New page. Searching now happens on the Songs page."""
    return redirect(url_for("files.browse", q=request.args.get("search_string") or None))


def _doubts(found: list[SearchResult], query: str) -> tuple[dict[str, str], set[str]]:
    """Results that are no good for singing, with the reason, and those to preview first.

    The stills miss the words of about one karaoke video in thirty, so a video that
    promises lyrics only gets a warning.
    """
    hidden = {r.video_id: "Sound only, no lyrics" for r in found if is_audio_only(r)}
    if "midi" not in query.lower():
        hidden.update({r.video_id: "MIDI version" for r in found if is_midi(r)})
    wordless = without_lyrics({r.video_id: r.title for r in found if r.video_id not in hidden})
    promised = {r.video_id for r in found if promises_lyrics(r)}
    hidden.update(dict.fromkeys(wordless - promised, "No lyrics on screen"))
    # Something doubtful to pick from beats an empty page.
    return (hidden if len(hidden) < len(found) else {}), wordless & promised


@search_bp.route("/search/results", methods=["GET"])
@search_bp.arguments(ResultsQuery, location="query")
def results(query):
    """YouTube results as an HTML fragment, marking songs the library already has."""
    k = get_karaoke_instance()
    text = query["q"].strip()
    # A pasted link is an exact request, so it is looked up as it stands.
    is_link = "youtu" in text and get_youtube_id_from_url(text) is not None
    want_karaoke = not query["non_karaoke"]
    if is_link:
        found = list(_youtube_search(text))
    else:
        found = rank(
            list(_youtube_search(f"{text} karaoke" if want_karaoke else text)), text, want_karaoke
        )
    library_matches = k.db.get_paths_by_youtube_ids([r.video_id for r in found])
    # The originals were asked for, or this very video was: nothing to protect them from.
    set_aside, unsure = {}, set()
    if not is_link and want_karaoke:
        set_aside, unsure = _doubts([r for r in found if r.video_id not in library_matches], text)
    finder = DuplicateFinder(k.song_manager.songs, k.song_manager.display_name_from_path)
    return render_template(
        "partials/youtube_results.html",
        results=found,
        query=text,
        library_matches=library_matches,
        set_aside=set_aside,
        unsure=unsure,
        similar={r.video_id: path for r in found if (path := finder.find(r.title))},
    )


@search_bp.route("/preview")
@search_bp.arguments(PreviewQuery, location="query")
def preview(query):
    """Where a phone can watch a video before adding it.

    YouTube's own player starts at once and needs no yt-dlp, so it comes first.
    Uploaders can forbid it, and those videos fall back to a direct stream.
    """
    video_id = get_youtube_id_from_url(query["url"])
    if video_id is None:
        return jsonify(error="Not a YouTube link"), 400
    if is_embeddable(video_id):
        return jsonify(
            embed_url=f"https://www.youtube-nocookie.com/embed/{video_id}?autoplay=1&playsinline=1"
        )
    stream_url = get_stream_url(query["url"])
    if stream_url is None:
        return jsonify(error="Could not fetch stream URL"), 500
    return jsonify(stream_url=stream_url)


def _downloading_ids(k: Karaoke) -> set[str | None]:
    """Video ids being downloaded now or waiting their turn."""
    status = k.download_manager.get_downloads_status()
    urls = [d["video_url"] for d in status["pending"]]
    if status["active"]:
        urls.append(status["active"]["url"])
    return {get_youtube_id_from_url(url) for url in urls}


@search_bp.route("/download", methods=["POST"])
@search_bp.arguments(DownloadBody, location="json")
def download(form):
    """Download a video from YouTube."""
    k = get_karaoke_instance()
    song = form["song_url"]
    user = form["song_added_by"]
    title = form["song_title"]
    queue = form.get("queue", False)

    video_id = get_youtube_id_from_url(song)
    if video_id:
        held = k.db.get_paths_by_youtube_ids([video_id]).get(video_id)
        if held:
            if not queue:
                return jsonify(error="That song is already in the library"), 409
            success, message = k.queue_manager.enqueue(held, user)
            return (jsonify(status="ok"), 200) if success else (jsonify(error=str(message)), 409)
        if video_id in _downloading_ids(k):
            return jsonify(error="Someone is already adding that song"), 409

    # Queue the download (processed serially by the download worker)
    k.download_manager.queue_download(song, queue, user, title)

    return jsonify({"status": "ok"})
