"""Play history pages: session management and the play log."""

import flask_babel
from flask import flash, redirect, render_template, request, url_for
from flask_smorest import Blueprint
from marshmallow import Schema, fields

from pikaraoke.lib.current_app import get_karaoke_instance, get_site_name, is_admin
from pikaraoke.lib.play_history_manager import SESSION_NAME_MAX_LENGTH

_ = flask_babel.gettext

sessions_bp = Blueprint("sessions", __name__)

# The log is for the room: a guest looks up something they sang last time to
# queue it again. Managing sessions stays with the host. Deny by default, with an allowlist, so a page added here is
# host-only until someone decides otherwise.
_PUBLIC_ENDPOINTS = {"sessions.history"}

# Sized to the table rather than shared, because the two differ by roughly the
# number of songs in a night: sessions gain a row per night and total in the
# tens, plays gain one per song and total in the thousands. One number cannot
# serve both -- large enough for plays leaves the sessions pager permanently
# inert, small enough for sessions turns a year of plays into hundreds of pages.
# Neither page offers a control, so these are the only sizes there are.
SESSIONS_PAGE_SIZE = 20
PLAYS_PAGE_SIZE = 50

# How many sessions the filter dropdowns offer. They are dropdowns, and nobody
# scrolls one back past a few months of nights.
_FILTER_SESSIONS = 200


class HistoryQuery(Schema):
    session = fields.String(load_default="", metadata={"description": "Session UUID filter"})
    performer = fields.String(load_default="", metadata={"description": "Performer name filter"})
    # Reached from a song title in the log. youtube_id rides along so a retitled
    # song is still matched; the title is what the chip shows.
    song = fields.String(load_default="", metadata={"description": "Song title filter"})
    youtube_id = fields.String(load_default="", metadata={"description": "Song's YouTube id"})


@sessions_bp.before_request
def require_admin():
    """Gate every page in this blueprint that is not named in _PUBLIC_ENDPOINTS."""
    if request.endpoint in _PUBLIC_ENDPOINTS or is_admin():
        return None
    # MSG: Message shown when a non-admin tries to open a host-only history page
    flash(_("You don't have permission to view this page"), "is-danger")
    return redirect(url_for("home.home"))


def _filter_sessions() -> list[dict]:
    """The sessions the filter dropdowns offer, newest first."""
    return get_karaoke_instance().play_history.get_sessions(limit=_FILTER_SESSIONS)


@sessions_bp.route("/sessions")
def sessions():
    """Session management: the night in progress, and every night on record."""
    return render_template(
        "sessions.html",
        site_title=get_site_name(),
        # MSG: Title of the session management page.
        title=_("Sessions"),
        page_size=SESSIONS_PAGE_SIZE,
        # The API rejects anything longer, so the page enforces the same cap
        # rather than letting the host type a name that is refused on submit.
        session_name_max_length=SESSION_NAME_MAX_LENGTH,
    )


@sessions_bp.route("/history")
@sessions_bp.arguments(HistoryQuery, location="query")
def history(query):
    """The play log, showing every session or one, for anyone in the room."""
    return render_template(
        "history.html",
        site_title=get_site_name(),
        # MSG: Title of the page logging everything that has been sung.
        title=_("Play History"),
        page_size=PLAYS_PAGE_SIZE,
        # Deleting an entry is a host action; queuing a song back up is not.
        admin=is_admin(),
        sessions=_filter_sessions(),
        selected_session=query["session"],
        selected_performer=query["performer"],
        selected_song=query["song"],
        selected_youtube_id=query["youtube_id"],
    )
