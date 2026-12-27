"""Image serving routes for QR code and logo."""

import os

import flask_babel
from flask import Response, send_file
from flask_smorest import Blueprint

from pikaraoke.lib.current_app import get_karaoke_instance

_ = flask_babel.gettext

images_bp = Blueprint("images", __name__)


@images_bp.route("/qrcode")
def qrcode():
    """Get QR code image for the web interface URL."""
    k = get_karaoke_instance()
    return send_file(k.qr_code_path, mimetype="image/png")


@images_bp.route("/wifi_qrcode")
def wifi_qrcode():
    """QR code that joins a phone to the guest Wi-Fi, as shown on the performer screen."""
    png = get_karaoke_instance().guest_wifi.qr_png()
    return Response(png, mimetype="image/png") if png else Response(status=404)


@images_bp.route("/logo")
def logo():
    """Get the BehmKaraoke logo image."""
    k = get_karaoke_instance()
    return send_file(os.path.abspath(k.logo_path), mimetype="image/png")
