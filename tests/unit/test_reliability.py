"""Faults that would otherwise interrupt a party: late events, bad songs, big files."""

import subprocess
import sys
from unittest.mock import MagicMock, patch

import pytest
from flask import Flask
from flask_socketio import SocketIO

from pikaraoke.karaoke import Karaoke
from pikaraoke.routes import socket_events
from pikaraoke.routes.stream import stream_file_path_full


@pytest.fixture
def sockets():
    """A TV client, a phone client and the controller they talk to."""
    app = Flask(__name__)
    socketio = SocketIO(app)
    k = MagicMock()
    k.playback_controller.now_playing_url = "/stream/2.m3u8"
    with (
        patch.object(socket_events, "get_karaoke_instance", return_value=k),
        patch.object(socket_events, "splash_connections", set()),
        patch.object(socket_events, "master_splash_id", None),
    ):
        socket_events.setup_socket_events(socketio)
        tv, phone = socketio.test_client(app), socketio.test_client(app)
        tv.emit("register_splash")
        yield tv, phone, k


def test_a_late_ending_does_not_cut_off_the_next_song(sockets):
    tv, _, k = sockets
    tv.emit("end_song", "complete", "/stream/1.m3u8")
    k.playback_controller.end_song.assert_not_called()
    tv.emit("end_song", "complete", "/stream/2.m3u8")
    k.playback_controller.end_song.assert_called_once_with("complete")


def test_a_phone_cannot_end_a_song(sockets):
    _, phone, k = sockets
    phone.emit("end_song", "complete", "/stream/2.m3u8")
    k.playback_controller.end_song.assert_not_called()


def test_the_hosts_window_makes_the_sound_whatever_opened_first(sockets):
    tv, main, k = sockets
    k.playback_controller.can_shift_key = False
    roles = lambda client: [
        m["args"][0] for m in client.get_received() if m["name"] == "splash_role"
    ]
    assert roles(tv) == ["master"]
    main.emit("register_splash", "main")
    assert (roles(tv), roles(main)) == (["slave"], ["master"])
    # A reconnecting screen registers again, and must not silence itself.
    main.emit("register_splash", "main")
    assert roles(main) == ["master"]
    tv.emit("can_shift_key", True)
    assert k.playback_controller.can_shift_key is False
    main.emit("can_shift_key", True)
    assert k.playback_controller.can_shift_key is True


def test_an_error_in_one_song_leaves_the_loop_running():
    k = MagicMock(spec=Karaoke)
    k.url = ""
    k._replace_songs = MagicMock(is_set=lambda: False)
    k.queue_manager = MagicMock(queue=[])
    k.playback_controller = MagicMock(is_playing=False, now_playing=None)
    k.playback_controller.log_output.side_effect = [RuntimeError("bad song"), None]
    passes = []

    def tick():
        passes.append(1)
        k.running = len(passes) < 2

    k.handle_run_loop.side_effect = tick
    Karaoke.run(k)
    assert k.playback_controller.log_output.call_count == 2
    k.playback_controller.reset_now_playing.assert_called_once()


@pytest.mark.parametrize(
    "header, status, body",
    [(None, 200, b"0123456789"), ("bytes=2-4", 206, b"234")],
)
def test_full_file_honours_ranges(tmp_path, header, status, body):
    path = tmp_path / "song.mp4"
    path.write_bytes(b"0123456789")
    headers = {"Range": header} if header else {}
    with Flask(__name__).test_request_context(headers=headers):
        response = stream_file_path_full(str(path))
        response.direct_passthrough = False
        assert (response.status_code, response.get_data()) == (status, body)


@pytest.mark.parametrize(
    "create",
    ["screens.ScreenManager(p, 1)", "hold_music.HoldMusic(p, lambda: False)"],
)
def test_locks_yield_to_other_requests(create):
    """A native lock freezes the whole server the first time two requests want it.

    The package imports its modules before gevent patches threading, so a lock
    bound by name at import is the native one.
    """
    code = (
        "import pikaraoke.app\n"
        "from unittest.mock import MagicMock\n"
        "from pikaraoke.lib import hold_music, screens\n"
        "p = MagicMock()\n"
        f"print(type({create}._lock).__module__)"
    )
    result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert result.stdout.strip().startswith("gevent"), result.stderr


@pytest.mark.parametrize("ip, announced", [("192.168.2.6", True), ("127.0.0.1", False)])
def test_moving_to_another_network_updates_the_tv(ip, announced):
    k = MagicMock(spec=Karaoke)
    k.url, k.ip, k.socketio = "http://10.0.0.5:5555", ip, MagicMock()
    k.get_url.return_value = f"http://{ip}:5555"
    Karaoke.refresh_url(k)
    assert k.generate_qr_code.called is announced
    assert k.socketio.emit.called is announced
    assert k.url == (f"http://{ip}:5555" if announced else "http://10.0.0.5:5555")


def test_a_skipped_song_does_not_report_its_position(sockets):
    tv, _, k = sockets
    k.playback_controller.now_playing_position = None
    k.playback_controller.is_playing = False
    tv.emit("playback_position", 20.1)
    assert k.playback_controller.now_playing_position is None
    k.playback_controller.is_playing = True
    tv.emit("playback_position", 1.0)
    assert k.playback_controller.now_playing_position == 1.0
