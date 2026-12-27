"""Flask application context utilities for BehmKaraoke."""

import logging
from typing import Any

from urllib.parse import unquote

from flask import current_app, request, session
from flask_socketio import emit

from pikaraoke.karaoke import Karaoke
from pikaraoke.lib.admin_auth import AdminAuth


def is_this_computer() -> bool:
    """Whether the request comes from the karaoke computer itself."""
    return request.remote_addr in ("127.0.0.1", "::1")


def is_admin() -> bool:
    """Whether this request may do what the host can.

    Everyone may until a PIN is set, and the karaoke computer always may, which is
    also how a forgotten PIN is replaced. Otherwise it takes a login through /auth.
    """
    auth = get_admin_auth()
    return (
        not auth.is_password_set()
        or is_this_computer()
        or session.get("admin") == auth.session_token
    )


def device_singer() -> str:
    """The singer's name this device stored. js-cookie percent-encodes it."""
    return unquote(request.cookies.get("user", "")).strip()


def get_karaoke_instance() -> Karaoke:
    """Get the current app's Karaoke instance
    This function returns the Karaoke instance stored in the current app's configuration.
    Returns:
        Karaoke: The Karaoke instance stored in the current app's configuration.
    """
    return current_app.config["KARAOKE_INSTANCE"]


def get_admin_auth() -> AdminAuth:
    """Get the current app's admin authentication store."""
    return current_app.config["ADMIN_AUTH"]


def get_site_name() -> str:
    """Get the site name from the current app's configuration
    This function returns the site name stored in the current app's configuration.
    Returns:
        str: The site name stored in the current app's configuration.
    """
    return current_app.config["SITE_NAME"]


def broadcast_event(event: str, data: Any = None) -> None:
    """Broadcast a SocketIO event to all connected clients.

    Args:
        event: Name of the event to broadcast.
        data: Optional data payload to send with the event.
    """
    logging.debug("Broadcasting event: " + event)
    emit(event, data, namespace="/", broadcast=True)
