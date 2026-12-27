"""Site root: the queue page is the home page."""

from flask import redirect, url_for
from flask_smorest import Blueprint

home_bp = Blueprint("home", __name__)


@home_bp.route("/")
def home():
    """Send visitors to the queue."""
    return redirect(url_for("queue.queue"))
