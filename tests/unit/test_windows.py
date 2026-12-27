"""Tests for running on Windows, as far as another system can tell."""

import subprocess
import sys
from ctypes import sizeof
from unittest.mock import MagicMock, patch

import pytest

from pikaraoke.lib import windows
from pikaraoke.lib.guest_wifi import current_network
from pikaraoke.lib.preference_manager import PreferenceManager
from pikaraoke.lib.screens import OFF, WindowsScreenManager, second_displays
from pikaraoke.lib.spare_time import stop_with_children

LAPTOP = windows.Display("laptop", "Display 1", 0, 0, 1920, 1080, True)
PROJECTOR = windows.Display("sony", "SONY PJ", 1920, 0, 1280, 800, False)
PROFILE = """<?xml version="1.0"?>
<WLANProfile xmlns="http://www.microsoft.com/networking/WLAN/profile/v1">
  <name>Party 2</name>
  <SSIDConfig><SSID><hex>5061727479</hex><name>Party</name></SSID></SSIDConfig>
  <MSM><security>
    <authEncryption><authentication>{security}</authentication></authEncryption>
    <sharedKey><protected>{scrambled}</protected><keyMaterial>dance</keyMaterial></sharedKey>
  </security></MSM>
</WLANProfile>"""


def test_the_layouts_are_the_ones_windows_uses():
    assert (sizeof(windows._Path), sizeof(windows._Mode)) == (72, 64)


@pytest.mark.parametrize(
    "security, scrambled, password, shareable",
    [
        ("WPA2PSK", "false", "dance", True),
        ("WPA3SAE", "false", "dance", True),
        ("WPA2PSK", "true", "", False),
        ("WPA2", "false", "dance", False),
        ("open", "true", "", True),
    ],
)
def test_the_wifi_in_use(security, scrambled, password, shareable):
    settings = PROFILE.format(security=security, scrambled=scrambled)
    with (
        patch("pikaraoke.lib.guest_wifi.is_windows", return_value=True),
        patch("pikaraoke.lib.windows.wifi_profile", return_value=("Party 2", settings)),
    ):
        network = current_network()
    assert (network.uuid, network.ssid) == ("Party 2", "Party")
    assert (network.password, network.shareable) == (password, shareable)


def test_no_wifi():
    with (
        patch("pikaraoke.lib.guest_wifi.is_windows", return_value=True),
        patch("pikaraoke.lib.windows.wifi_profile", return_value=None),
    ):
        assert current_network() is None


def test_the_second_display_follows_the_plug(tmp_path):
    manager = WindowsScreenManager(PreferenceManager(str(tmp_path / "config.ini")), 5555)
    connected, window = [LAPTOP, PROJECTOR], MagicMock(pid=7)
    window.poll.return_value = None
    with (
        patch("pikaraoke.lib.screens.is_windows", return_value=True),
        patch("pikaraoke.lib.windows.displays", side_effect=lambda: list(connected)),
        patch("pikaraoke.lib.windows.find_browser", return_value="chrome.exe"),
        patch("pikaraoke.lib.windows.window_of", return_value=99),
        patch("pikaraoke.lib.windows.cover") as cover,
        patch("pikaraoke.lib.screens.subprocess.Popen", return_value=window) as start,
    ):
        assert [d["label"] for d in second_displays()] == ["SONY PJ"]
        manager.assign("second", "sony")
        cover.assert_called_once_with(99, PROJECTOR)
        assert "--window-position=1920,0" in start.call_args[0][0]
        manager._sync(open_missing=False)
        assert start.call_count == 1

        connected.remove(PROJECTOR)
        manager._sync(open_missing=False)
        assert window.terminate.call_count == 1
        connected.append(PROJECTOR)
        manager._sync(open_missing=False)
        assert start.call_count == 2

        manager.assign("second", OFF)
        assert window.terminate.call_count == 2 and not manager._is_open("second")


def test_stopping_a_tool_stops_what_it_started():
    code = "import subprocess, sys; p = subprocess.Popen(['sleep', '60']); print(p.pid, flush=True); p.wait()"
    tool = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
    helper = int(tool.stdout.readline())
    with (patch("pikaraoke.lib.spare_time.is_windows", return_value=True),):
        stop_with_children(tool)
        assert tool.wait(5) != 0
        stop_with_children(tool)  # already gone
    import psutil

    assert not psutil.pid_exists(helper) or psutil.Process(helper).status() == "zombie"
