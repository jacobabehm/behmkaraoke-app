"""Tests for admin authentication routes."""

import datetime
from unittest.mock import MagicMock

import pytest
import werkzeug
from flask import Flask
from flask_babel import Babel

if not hasattr(werkzeug, "__version__"):
    werkzeug.__version__ = "3.0.0"

from pikaraoke.lib.admin_auth import AdminAuth
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.routes.admin import admin_bp

PASSWORD = "hunter2"


@pytest.fixture
def auth(tmp_path):
    store = AdminAuth(PreferenceManager(str(tmp_path / "config.ini")))
    store.set_password(PASSWORD)
    return store


@pytest.fixture
def app(auth):
    test_app = Flask(__name__)
    test_app.secret_key = auth.secret_key
    test_app.config["ADMIN_AUTH"] = auth
    test_app.config["SESSION_COOKIE_HTTPONLY"] = True
    test_app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    test_app.permanent_session_lifetime = datetime.timedelta(days=90)
    Babel(test_app)
    test_app.register_blueprint(admin_bp)
    test_app.add_url_rule("/info", "info.info", lambda: "")
    return test_app


@pytest.fixture
def client(app):
    phone = app.test_client()
    phone.environ_base["REMOTE_ADDR"] = "192.168.2.50"
    return phone


def test_logging_out_gives_up_the_host_controls(client, app):
    app.add_url_rule("/queue", "queue.queue", lambda: "")
    _login(client)
    assert client.post("/logout").location == "/queue"
    with client.session_transaction() as session:
        assert "admin" not in session


def test_only_the_host_restarts_the_app_and_only_where_it_comes_back(client, app, monkeypatch):
    k = app.config["KARAOKE_INSTANCE"] = MagicMock()
    monkeypatch.setenv("BEHMKARAOKE_LAUNCHER", "1")
    assert client.post("/restart_app").status_code == 403
    _login(client)
    monkeypatch.delenv("BEHMKARAOKE_LAUNCHER")
    assert client.post("/restart_app").status_code == 409
    k.request_restart.assert_not_called()
    monkeypatch.setenv("BEHMKARAOKE_LAUNCHER", "1")
    assert client.post("/restart_app").get_json() == {"success": True}
    k.request_restart.assert_called_once_with()


@pytest.mark.parametrize("path", ["/quit", "/shutdown", "/reboot"])
def test_nobody_turns_the_computer_off_from_a_phone(client, path):
    _login(client)
    assert client.post(path).status_code == 404


def _login(client, password=PASSWORD):
    return client.post("/auth", data={"admin_password": password, "next": "/info"})


class TestAdminCookieAttributes:
    """The session cookie carries the attributes that blunt cross-site requests."""

    def test_login_cookie_is_httponly_and_samesite_lax(self, client):
        header = _login(client).headers["Set-Cookie"]

        assert "HttpOnly" in header
        assert "SameSite=Lax" in header

    def test_login_cookie_is_not_secure(self, client):
        """BehmKaraoke serves plain HTTP on a LAN; a Secure cookie would never come back."""
        assert "Secure" not in _login(client).headers["Set-Cookie"]

    def test_login_cookie_does_not_contain_the_password(self, client):
        assert PASSWORD not in _login(client).headers["Set-Cookie"]


class TestLogin:
    def test_correct_password_establishes_the_session(self, client, auth):
        _login(client)

        with client.session_transaction() as session:
            assert session["admin"] == auth.session_token

    def test_incorrect_password_does_not(self, client):
        _login(client, "wrong")

        with client.session_transaction() as session:
            assert "admin" not in session


class TestSetAdminPassword:
    def test_admin_can_change_it_and_stays_logged_in(self, client, auth):
        _login(client)

        client.post("/admin_password", data={"admin_password": "2580"})

        assert auth.verify("2580")
        with client.session_transaction() as session:
            assert session["admin"] == auth.session_token

    def test_changing_it_logs_other_devices_out(self, client, app):
        other = app.test_client()
        other.environ_base["REMOTE_ADDR"] = "192.168.2.51"
        _login(other)

        _login(client)
        client.post("/admin_password", data={"admin_password": "2580"})

        assert other.get("/library_stats").status_code == 403

    def test_an_empty_password_clears_it(self, client, auth):
        _login(client)

        client.post("/admin_password", data={"admin_password": ""})

        assert not auth.is_password_set()

    def test_a_non_admin_cannot_change_it(self, client, auth):
        client.post("/admin_password", data={"admin_password": "2580"})

        assert auth.verify(PASSWORD)


class TestPin:
    @pytest.mark.parametrize("pin", ["123", "12345", "abcd", "12 4", "1234\n", "١٢٣٤"])
    def test_a_new_one_has_to_be_four_digits(self, client, auth, pin):
        _login(client)
        assert client.post("/admin_password", data={"admin_password": pin}).status_code == 422
        assert auth.verify(PASSWORD)

    def test_the_karaoke_computer_can_replace_a_forgotten_one(self, app, auth):
        app.test_client().post("/admin_password", data={"admin_password": "2580"})
        assert auth.verify("2580")


def test_without_a_pin_only_the_karaoke_computer_is_the_host(client, app, auth):
    _login(client)
    auth.set_password(None)
    assert client.get("/library_stats").status_code == 403
    client.post("/admin_password", data={"admin_password": "1111"})
    assert not auth.is_password_set()

    app.test_client().post("/admin_password", data={"admin_password": "2580"})
    assert auth.verify("2580")
