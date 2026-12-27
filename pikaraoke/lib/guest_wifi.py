"""Shows guests how to join the Wi-Fi this computer is on.

Guests have to reach this computer, so its own network is the only useful one to
show. The password is read from NetworkManager or Windows when needed and never stored here.
"""

import io
import json
import logging
import subprocess
from dataclasses import dataclass, field

import qrcode
from qrcode.image.pure import PyPNGImage

from pikaraoke.lib import windows
from pikaraoke.lib.get_platform import is_windows
from pikaraoke.lib.preference_manager import PreferenceManager

# Not a user preference: changes to those are broadcast to every connected phone.
_SECTION = "GUEST_WIFI"

# What the host chose to show for a network. Unset until they have been asked.
UNSET = ""
CODE_AND_PASSWORD = "password"
CODE_ONLY = "code"
HIDDEN = "off"
CHOICES = (CODE_AND_PASSWORD, CODE_ONLY, HIDDEN)

_SECURITY = "802-11-wireless-security"


@dataclass(frozen=True)
class Network:
    uuid: str
    ssid: str
    password: str = field(default="", repr=False)
    # False when a phone could not join from a code, such as a company login.
    shareable: bool = True


def _escape(value: str) -> str:
    """Backslash-escape the characters the WIFI: QR format reserves."""
    return "".join(f"\\{c}" if c in '\\;,:"' else c for c in value)


def _nmcli(*args: str) -> list[str]:
    try:
        result = subprocess.run(
            ["nmcli", "--escape", "no", *args],
            capture_output=True,
            text=True,
            timeout=5,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as e:
        # Not the exception itself: its text would hold the command's output.
        logging.debug(f"Could not read this computer's Wi-Fi: {type(e).__name__}")
        return []
    return result.stdout.splitlines()


def _windows_network() -> Network | None:
    profile = windows.wifi_profile()
    if profile is None:
        return None
    name, settings = profile
    ssid, security, password = windows.read_wifi_profile(settings)
    shareable = security == "open" or (security in ("WPAPSK", "WPA2PSK", "WPA3SAE") and password)
    return Network(name, ssid, password, bool(shareable)) if ssid else None


def current_network() -> Network | None:
    """The Wi-Fi network this computer is on, or None on a cable or where it cannot be read."""
    if is_windows():
        return _windows_network()
    active = _nmcli("-t", "-f", "UUID,TYPE", "connection", "show", "--active")
    uuid = next((r.split(":")[0] for r in active if r.endswith(":802-11-wireless")), None)
    if uuid is None:
        return None
    fields = f"802-11-wireless.ssid,{_SECURITY}.key-mgmt,{_SECURITY}.psk"
    rows = _nmcli("-s", "-t", "-f", fields, "connection", "show", uuid)
    values = dict(row.split(":", 1) for row in rows if ":" in row)
    ssid = values.get("802-11-wireless.ssid")
    if not ssid:
        return None
    security = values.get(f"{_SECURITY}.key-mgmt", "")
    password = values.get(f"{_SECURITY}.psk", "")
    shareable = not security or (security in ("wpa-psk", "sae") and bool(password))
    return Network(uuid, ssid, password, shareable)


class GuestWifi:
    """The current network, and what the host chose to show guests about it."""

    def __init__(self, preferences: PreferenceManager) -> None:
        self._preferences = preferences
        self._network: Network | None = None
        self._read = False

    @property
    def network(self) -> Network | None:
        if not self._read:
            self.refresh()
        return self._network

    def refresh(self) -> bool:
        """Read the network again. True when it is not the one seen before."""
        previous, self._network = self._network, current_network()
        self._read = True
        return self._network != previous

    @property
    def choice(self) -> str:
        """Remembered per network, so a private one is never shown because a guest one was."""
        return self._choices().get(self.network.uuid, UNSET) if self.network else UNSET

    @property
    def must_ask(self) -> bool:
        return bool(self.network and self.network.shareable and self.choice == UNSET)

    @property
    def visible(self) -> bool:
        shown = self.choice in (CODE_AND_PASSWORD, CODE_ONLY)
        return bool(self.network and self.network.shareable and shown)

    @property
    def shown_password(self) -> str:
        return self.network.password if self.visible and self.choice == CODE_AND_PASSWORD else ""

    def choose(self, uuid: str, choice: str) -> None:
        self._preferences.set(
            "networks", json.dumps({**self._choices(), uuid: choice}), section=_SECTION
        )

    def qr_png(self) -> bytes | None:
        """PNG of the code a phone camera reads to join, or None when it is not shown."""
        if not self.visible:
            return None
        network = self.network
        security = "WPA" if network.password else "nopass"
        qr = qrcode.QRCode(box_size=8, border=3)
        qr.add_data(f"WIFI:T:{security};S:{_escape(network.ssid)};P:{_escape(network.password)};;")
        buffer = io.BytesIO()
        qr.make_image(image_factory=PyPNGImage).save(buffer)
        return buffer.getvalue()

    def _choices(self) -> dict[str, str]:
        try:
            return json.loads(self._preferences.get("networks", "{}", section=_SECTION))
        except json.JSONDecodeError:
            return {}
