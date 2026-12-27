"""Tests for the features this fork adds: favorites, hold music, screens, Wi-Fi, key changes."""

from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib.events import EventSystem
from pikaraoke.karaoke import Karaoke
from pikaraoke.lib.favorites import Favorites
from pikaraoke.lib.guest_wifi import GuestWifi, Network, current_network
from pikaraoke.lib.hold_music import HoldMusic, parse_link
from pikaraoke.lib.karaoke_database import KaraokeDatabase
from pikaraoke.lib.playback_controller import PlaybackController
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.queue_manager import QueueManager
from pikaraoke.lib.screens import OFF, UNSET, ScreenManager, resolve_display, second_displays
from pikaraoke.lib.sound_output import SoundOutput, list_outputs
from pikaraoke.routes.console import console_bp
from pikaraoke.routes.controller import controller_bp
from pikaraoke.routes.files import files_bp
from pikaraoke.routes.queue import queue_bp
from tests.conftest import make_route_app

URI = "spotify:playlist:37i9dQZF1DXcBWIGoYBM5M"


@pytest.fixture
def preferences(tmp_path):
    return PreferenceManager(str(tmp_path / "config.ini"))


class TestFavorites:
    @pytest.fixture
    def db(self, tmp_path):
        db = KaraokeDatabase(str(tmp_path / "songs.db"))
        db.insert_songs(
            [{"file_path": p, "youtube_id": None, "format": "mp4"} for p in ("/a.mp4", "/b.mp4")]
        )
        return db

    def test_lists_are_per_singer_and_ignore_case(self, db):
        favorites = Favorites(db)
        assert favorites.set("Sam", "/a.mp4", True)
        assert favorites.set("sam", "/a.mp4", True)
        favorites.set("Lee", "/b.mp4", True)
        assert set(favorites.keys_for("SAM")) == {"/a.mp4"}
        favorites.set("SAM", "/a.mp4", False)
        assert favorites.keys_for("Sam") == {}

    def test_unknown_song_is_refused(self, db):
        assert Favorites(db).set("Sam", "/gone.mp4", True) is False

    def test_survive_a_rename_and_go_with_a_deleted_song(self, db):
        favorites = Favorites(db)
        favorites.set("Sam", "/a.mp4", True)
        db.update_path("/a.mp4", "/c.mp4")
        assert set(favorites.keys_for("Sam")) == {"/c.mp4"}
        db.delete_by_path("/c.mp4")
        assert favorites.keys_for("Sam") == {}

    def test_follow_a_device_to_its_real_name(self, db):
        favorites = Favorites(db)
        favorites.set("Anon-x1Y2", "/a.mp4", True)
        favorites.set("Sam", "/a.mp4", True)
        favorites.set("Anon-x1Y2", "/b.mp4", True)
        favorites.rename_singer("Anon-x1Y2", "Sam")
        assert set(favorites.keys_for("Sam")) == {"/a.mp4", "/b.mp4"}

    def test_a_key_is_kept_only_with_a_favorite(self, db):
        favorites = Favorites(db)
        assert favorites.save_key("Sam", "/a.mp4", -2) is False
        favorites.set("Sam", "/a.mp4", True)
        assert favorites.save_key("sam", "/a.mp4", -2)
        assert favorites.key_for("Sam", "/a.mp4") == -2
        assert favorites.key_for("Lee", "/a.mp4") == 0
        favorites.set("Sam", "/a.mp4", True)
        assert favorites.key_for("Sam", "/a.mp4") == -2
        favorites.set("Sam", "/a.mp4", False)
        favorites.set("Sam", "/a.mp4", True)
        assert favorites.key_for("Sam", "/a.mp4") == 0

    def test_lists_saved_before_keys_existed_still_open(self, db):
        db.execute(
            "CREATE TABLE favorites (singer TEXT NOT NULL COLLATE NOCASE, song_id INTEGER NOT NULL,"
            " PRIMARY KEY (singer, song_id)) WITHOUT ROWID"
        )
        song_id, _ = db.get_song_identity("/a.mp4")
        db.execute("INSERT INTO favorites VALUES ('Sam', ?)", (song_id,))
        assert Favorites(db).keys_for("Sam") == {"/a.mp4": 0}
        assert Favorites(db).save_key("Sam", "/a.mp4", 3)


@pytest.mark.parametrize(
    "link, uri",
    [
        ("https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M?si=abc", URI),
        ("https://open.spotify.com/intl-de/playlist/37i9dQZF1DXcBWIGoYBM5M", URI),
        (f" {URI} ", URI),
        ("https://example.com/playlist/37i9dQZF1DXcBWIGoYBM5M", None),
        ("https://open.spotify.com/track/37i9dQZF1DXcBWIGoYBM5M", None),
        ("nonsense", None),
    ],
)
def test_parse_link(link, uri):
    assert parse_link(link) == uri


class TestHoldMusic:
    def _make(self, preferences):
        stage = {"empty": True}
        app = MagicMock()
        music = HoldMusic(preferences, lambda: stage["empty"], app)
        return music, app, stage

    def _calls(self, app):
        return [c.args for c in app.call.call_args_list]

    def test_opens_pauses_and_resumes(self, preferences):
        music, app, stage = self._make(preferences)
        music.configure(URI, True)
        music.update()
        music.update()
        stage["empty"] = False
        music.update()
        stage["empty"] = True
        music.update()
        assert self._calls(app) == [("OpenUri", URI), ("Pause",), ("Play",)]

    def test_leaves_spotify_alone_when_off(self, preferences):
        music, app, _ = self._make(preferences)
        music.configure(URI, False)
        music.update()
        assert self._calls(app) == []

    def test_does_not_play_over_a_song_queued_while_spotify_opened(self, preferences):
        music, app, stage = self._make(preferences)
        music.configure(URI, True)
        app.launch.side_effect = lambda: stage.update(empty=False) or True
        music.update()
        assert self._calls(app) == []


class TestGuestWifi:
    HOME = Network("u-home", "50% Off; Cafe", 'p%a"ss')
    PARTY = Network("u-party", "Party", "secret12")

    @staticmethod
    def _on(network):
        return patch("pikaraoke.lib.guest_wifi.current_network", return_value=network)

    def test_nothing_is_shown_until_the_host_answers(self, preferences):
        with self._on(self.HOME):
            wifi = GuestWifi(preferences)
            assert wifi.must_ask and not wifi.visible
            assert (wifi.qr_png(), wifi.shown_password) == (None, "")

    @pytest.mark.parametrize(
        "choice, visible, password",
        [("password", True, 'p%a"ss'), ("code", True, ""), ("off", False, "")],
    )
    def test_each_choice(self, preferences, choice, visible, password):
        with self._on(self.HOME):
            wifi = GuestWifi(preferences)
            wifi.choose("u-home", choice)
            assert not wifi.must_ask
            assert (wifi.visible, wifi.shown_password) == (visible, password)
            assert bool(wifi.qr_png()) == visible

    def test_an_answer_covers_one_network_only(self, preferences):
        """Agreeing to share the party's network must not put the home one on screen."""
        with self._on(self.PARTY):
            wifi = GuestWifi(preferences)
            wifi.choose("u-party", "password")
            assert wifi.visible
        with self._on(self.HOME):
            assert wifi.refresh()
            assert wifi.must_ask and not wifi.visible

    def test_the_password_is_never_saved(self, preferences):
        with self._on(self.PARTY):
            GuestWifi(preferences).choose("u-party", "password")
        with open(preferences.config_file_path) as f:
            assert "secret12" not in f.read()

    @pytest.mark.parametrize(
        "security, psk, shareable",
        [("wpa-psk", "a:b", True), ("", "", True), ("wpa-eap", "", False), ("wpa-psk", "", False)],
    )
    def test_reads_the_network(self, security, psk, shareable):
        details = ["802-11-wireless.ssid:My: Net"]
        if security:
            details += [
                f"802-11-wireless-security.key-mgmt:{security}",
                f"802-11-wireless-security.psk:{psk}",
            ]
        rows = [["u1:loopback", "u2:802-11-wireless"], details]
        with patch("pikaraoke.lib.guest_wifi._nmcli", side_effect=rows):
            assert current_network() == Network("u2", "My: Net", psk, shareable)

    def test_a_cable_has_nothing_to_show(self):
        with patch("pikaraoke.lib.guest_wifi._nmcli", return_value=["u1:802-3-ethernet"]):
            assert current_network() is None


LAPTOP = {"name": "eDP-1", "id": 0, "width": 1, "height": 1, "description": "LG"}
PROJECTOR = {"name": "HDMI-A-1", "id": 1, "width": 1, "height": 1, "description": "Epson"}
DESK = {**PROJECTOR, "name": "DP-1", "id": 2, "description": "Dell"}


@pytest.mark.parametrize(
    "monitors, offered",
    [
        ([LAPTOP], []),
        ([DESK], []),
        ([LAPTOP, PROJECTOR], ["Epson"]),
        ([DESK, PROJECTOR], ["Dell", "Epson"]),
    ],
)
def test_the_hosts_own_display_is_not_offered_as_a_second_one(monitors, offered):
    with patch("pikaraoke.lib.screens._hyprctl_json", return_value=monitors):
        displays = second_displays()
    assert [d["id"] for d in displays] == offered
    assert resolve_display(OFF, displays) is None
    assert resolve_display(UNSET, displays) is None


def test_second_display_follows_the_plug(preferences):
    """Open when plugged in, closed when unplugged so it cannot cover the host's window."""
    manager = ScreenManager(preferences, 5555)
    monitors = [LAPTOP, PROJECTOR]
    with (
        patch("pikaraoke.lib.screens._hyprctl_json", side_effect=lambda _: monitors),
        patch("pikaraoke.lib.screens.threading.Thread"),
        patch.object(manager, "_open") as open_window,
        patch.object(manager, "_close") as close,
        patch.object(manager, "_restore_focus"),
        patch.object(manager, "_place", return_value=True) as place,
    ):
        manager.start()
        assert not open_window.called
        manager.assign("second", "Epson")
        place.assert_called_once_with("second", "HDMI-A-1")
        close.reset_mock()
        monitors.remove(PROJECTOR)
        manager._sync(open_missing=False)
        close.assert_called_once_with("second")


class TestSoundOutput:
    SINKS = (
        '[{"name": "hdmi", "description": "Chip Audio Controller HDMI", "ports": [{"availability": "not available"}]},'
        '{"name": "spk", "description": "Chip Audio Controller Speaker", "ports": [{"availability": "unknown"}]},'
        '{"name": "mix", "description": "Mixer", "ports": []}]'
    )

    @pytest.fixture
    def pactl(self):
        """Stand in for pactl. `sinks` can change, as when a cable is pulled."""
        fake = MagicMock(sinks=self.SINKS)
        fake.side_effect = lambda *args: fake.sinks if "sinks" in args else ""
        with patch("pikaraoke.lib.sound_output._run", fake):
            yield fake

    @staticmethod
    def _switches(pactl):
        return [c.args[2] for c in pactl.call_args_list if c.args[1] == "set-default-sink"]

    def test_lists_only_what_can_be_heard(self, pactl):
        assert list_outputs() == [
            {"id": "spk", "label": "Built-in speakers"},
            {"id": "mix", "label": "Mixer"},
        ]

    def test_leaves_the_sound_alone_until_chosen(self, preferences, pactl):
        SoundOutput(preferences).update()
        assert self._switches(pactl) == []

    def test_an_unplugged_output_is_named_and_taken_back(self, preferences, pactl):
        sound = SoundOutput(preferences)
        sound.choose({"id": "mix", "label": "Mixer"})
        sound.update()
        assert (self._switches(pactl), sound.missing()) == (["mix"], "")
        pactl.sinks = "[]"
        sound.update()
        assert sound.missing() == "Mixer"
        pactl.sinks = self.SINKS
        sound.update()
        assert self._switches(pactl) == ["mix", "mix"]


def test_the_lineup_can_ask_which_songs_are_saved():
    client = make_route_app(files_bp, []).test_client()
    client.set_cookie("user", "Sam")
    k = MagicMock()
    k.favorites.keys_for.side_effect = lambda singer: {"/a.mp4": 2} if singer == "Sam" else {}
    with patch("pikaraoke.routes.files.get_karaoke_instance", return_value=k):
        assert client.get("/favorites/saved").json == ["/a.mp4"]


def test_changing_a_favorites_key_also_changes_the_waiting_song():
    client = make_route_app(files_bp, []).test_client()
    client.set_cookie("user", "Sam")
    k = MagicMock()
    k.queue_manager.owner_of.return_value = "sam"
    with patch("pikaraoke.routes.files.get_karaoke_instance", return_value=k):
        k.favorites.save_key.return_value = True
        assert (
            client.post("/favorites/key", data={"song": "/a.mp4", "semitones": -2}).status_code
            == 200
        )
        k.queue_manager.set_semitones.assert_called_once_with("/a.mp4", -2)
        k.favorites.save_key.return_value = False
        assert (
            client.post("/favorites/key", data={"song": "/b.mp4", "semitones": 1}).status_code
            == 404
        )
        assert (
            client.post("/favorites/key", data={"song": "/a.mp4", "semitones": 13}).status_code
            == 422
        )


@pytest.mark.parametrize(
    "path, cookie, status",
    [
        ("/transpose/2", "sam%20b", 302),
        ("/transpose/2", "Lee", 403),
        ("/transpose/2", "", 403),
        ("/skip", "sam%20b", 403),
    ],
)
def test_the_singer_on_stage_may_change_the_key_and_nothing_else(path, cookie, status):
    client = make_route_app(controller_bp, [("/", "home.home")]).test_client()
    client.set_cookie("user", cookie)
    k = MagicMock()
    k.playback_controller.now_playing_user = "Sam B"
    with (
        patch("pikaraoke.routes.controller.get_karaoke_instance", return_value=k),
        patch("pikaraoke.routes.controller.is_admin", return_value=False),
    ):
        assert client.post(path).status_code == status
    assert k.transpose_current.called == (status == 302)


class TestPermissions:
    @pytest.fixture
    def app(self):
        return make_route_app(queue_bp, [])

    @pytest.mark.parametrize(
        "cookie, admin, status",
        [("sam%20b", False, 200), ("Lee", False, 403), ("Lee", True, 200), ("", False, 403)],
    )
    def test_key_change_is_for_the_singer_or_host(self, client, cookie, admin, status):
        k = MagicMock()
        k.queue_manager.owner_of.return_value = "Sam B"
        k.queue_manager.set_semitones.return_value = True
        k.favorites.save_key.return_value = True
        client.set_cookie("user", cookie)
        with (
            patch("pikaraoke.routes.queue.get_karaoke_instance", return_value=k),
            patch("pikaraoke.routes.queue.is_admin", return_value=admin),
        ):
            response = client.post("/queue/transpose", data={"song": "/a.mp4", "semitones": -3})
        assert response.status_code == status
        assert k.queue_manager.set_semitones.called == (status == 200)
        if status == 200:  # the singer's favorite, even when the host changed it
            k.favorites.save_key.assert_called_once_with("Sam B", "/a.mp4", -3)

    @pytest.mark.parametrize(
        "address, password_set, status",
        [("127.0.0.1", False, 200), ("192.168.2.9", False, 403), ("192.168.2.9", True, 200)],
    )
    def test_guests_cannot_put_the_home_wifi_on_screen(self, address, password_set, status):
        client = make_route_app(console_bp, []).test_client()
        k = MagicMock()
        module = "pikaraoke.routes.console."
        with (
            patch(module + "is_admin", return_value=True),
            patch(module + "get_admin_auth") as auth,
            patch(module + "get_karaoke_instance", return_value=k),
            patch(module + "broadcast_event"),
            patch(module + "jsonify", return_value="{}"),
        ):
            auth.return_value.is_password_set.return_value = password_set
            k.guest_wifi.network.uuid = "u-home"
            response = client.post(
                "/console/guest_wifi",
                data={"network": "u-home", "show": "password"},
                environ_base={"REMOTE_ADDR": address},
            )
        assert response.status_code == status
        assert k.guest_wifi.choose.called == (status == 200)

    @pytest.mark.parametrize("path", ["/console", "/make"])
    def test_guests_get_a_login_that_returns_to_the_page_they_wanted(self, path):
        client = make_route_app(console_bp, []).test_client()
        with (
            patch("pikaraoke.routes.console.is_admin", return_value=False),
            patch("pikaraoke.routes.console.get_site_name", return_value="x"),
            patch("pikaraoke.routes.console.get_admin_auth"),
            patch("pikaraoke.routes.console.render_template") as render,
        ):
            render.return_value = "login"
            assert client.get(path).data == b"login"
        assert render.call_args.args == ("console_login.html",)

    def test_guests_cannot_control_playback(self):
        client = make_route_app(controller_bp, []).test_client()
        with (
            patch("pikaraoke.routes.controller.is_admin", return_value=False),
            patch("pikaraoke.routes.controller.get_karaoke_instance") as k,
        ):
            assert client.post("/skip").status_code == 403
        k.assert_not_called()


def test_queued_song_keeps_its_new_key(mock_karaoke):
    qm = mock_karaoke.queue_manager
    qm.enqueue("/songs/a.mp4", "Sam")
    assert qm.set_semitones("/songs/a.mp4", -2)
    assert qm.pop_next()["semitones"] == -2
    assert qm.set_semitones("/songs/a.mp4", 1) is False


def test_a_favorite_queues_in_its_saved_key(preferences):
    qm = QueueManager(
        preferences, EventSystem(), get_saved_key=lambda user, _: -2 * (user == "Sam")
    )
    qm.enqueue("/a.mp4", "Sam")
    qm.enqueue("/b.mp4", "Lee")
    qm.enqueue("/c.mp4", "Sam", 0)
    assert [item["semitones"] for item in qm.queue] == [-2, 0, 0]


def test_a_late_start_after_a_skip_does_not_stall_the_queue(preferences):
    controller = PlaybackController(preferences, EventSystem(), lambda path, *_: path)
    controller.start_song()
    assert controller.is_playing is False


@pytest.mark.parametrize("display, given_back", [("HDMI-A-1", True), ("eDP-1", False)])
def test_focus_returns_to_the_host_only_from_another_display(preferences, display, given_back):
    monitors = [{"name": "eDP-1", "id": 0}, {"name": "HDMI-A-1", "id": 1}]
    with (
        patch("pikaraoke.lib.screens._hyprctl_json", return_value=monitors),
        patch("pikaraoke.lib.screens._dispatch") as dispatch,
    ):
        manager = ScreenManager(preferences, 5555)
        manager._restore_focus("second", display, {"address": "0x1", "monitor": 0})
    assert dispatch.called is given_back


@pytest.mark.parametrize("host, goes_to_live", [(True, True), (False, False)])
def test_the_host_gets_the_queue_with_controls(host, goes_to_live):
    client = make_route_app(queue_bp, [("/console", "console.console")]).test_client()
    with (
        patch("pikaraoke.routes.queue.is_admin", return_value=host),
        patch("pikaraoke.routes.queue.get_karaoke_instance"),
        patch("pikaraoke.routes.queue.get_site_name", return_value="x"),
        patch("pikaraoke.routes.queue.render_template", return_value="queue"),
    ):
        response = client.get("/queue")
    assert (response.headers.get("Location") == "/console") == goes_to_live


def test_a_name_is_known_once_someone_queued_sang_or_saved_with_it():
    k = MagicMock()
    k.queue_manager.queue = [{"user": "Zoë"}]
    k.playback_controller.now_playing_user = None
    k.play_history.get_singers.return_value = [{"performer": "Lee"}]
    k.favorites.keys_for.side_effect = lambda name: {"/a.mp4": 0} if name == "Sam" else {}
    known = [name for name in ("ZOË", "lee ", "Sam", "Kim") if Karaoke.knows_singer(k, name)]
    assert known == ["ZOË", "lee ", "Sam"]
