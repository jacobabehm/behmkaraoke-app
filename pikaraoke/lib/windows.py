"""What Windows has to be asked for directly: its displays, its windows and its Wi-Fi.

Everything here goes through ctypes, so it needs no extra package. On other systems the
module can be imported, but its functions cannot be called.
"""

import ctypes
import logging
import os
import xml.etree.ElementTree as ElementTree
from ctypes import Structure, Union, byref, c_uint16, c_uint32, c_uint64, c_void_p
from ctypes import c_wchar, c_wchar_p, sizeof
from dataclasses import dataclass

_BROWSERS = (
    r"Google\Chrome\Application\chrome.exe",
    r"Chromium\Application\chrome.exe",
    r"Microsoft\Edge\Application\msedge.exe",
)


def program_folders() -> list[str]:
    names = ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA")
    return [folder for name in names if (folder := os.environ.get(name))]


def find_browser() -> str | None:
    """Chrome where there is one, and otherwise Edge, which every Windows has."""
    paths = (os.path.join(folder, name) for name in _BROWSERS for folder in program_folders())
    return next((path for path in paths if os.path.isfile(path)), None)


# --- Displays -------------------------------------------------------------------------


class _Luid(Structure):
    _fields_ = [("low", c_uint32), ("high", c_uint32)]


class _PathSource(Structure):
    _fields_ = [("adapter", _Luid), ("id", c_uint32), ("mode", c_uint32), ("status", c_uint32)]


class _PathTarget(Structure):
    _fields_ = [
        ("adapter", _Luid),
        ("id", c_uint32),
        ("mode", c_uint32),
        ("technology", c_uint32),
        ("rotation", c_uint32),
        ("scaling", c_uint32),
        ("refresh", c_uint32 * 2),
        ("scan_order", c_uint32),
        ("available", c_uint32),
        ("status", c_uint32),
    ]


class _Path(Structure):
    _fields_ = [("source", _PathSource), ("target", _PathTarget), ("flags", c_uint32)]


class _SourceMode(Structure):
    _fields_ = [
        ("width", c_uint32),
        ("height", c_uint32),
        ("format", c_uint32),
        ("x", ctypes.c_int32),
        ("y", ctypes.c_int32),
    ]


class _ModeData(Union):
    # The target's half of the union is the longest: 48 bytes, starting with a 64-bit number.
    _fields_ = [("source", _SourceMode), ("other", c_uint64 * 6)]


class _Mode(Structure):
    _fields_ = [("type", c_uint32), ("id", c_uint32), ("adapter", _Luid), ("data", _ModeData)]


class _TargetName(Structure):
    _fields_ = [
        ("type", c_uint32),
        ("size", c_uint32),
        ("adapter", _Luid),
        ("id", c_uint32),
        ("flags", c_uint32),
        ("technology", c_uint32),
        ("maker", c_uint16),
        ("product", c_uint16),
        ("connector", c_uint32),
        ("name", c_wchar * 64),
        ("path", c_wchar * 128),
    ]


_ACTIVE_PATHS = 2
_SOURCE_MODE = 1
_GET_TARGET_NAME = 2
_TOO_SMALL = 122
# DisplayPort inside a laptop, LVDS, and "internal".
_BUILT_IN = (6, 11, 13, 0x80000000)


@dataclass(frozen=True)
class Display:
    id: str
    name: str
    x: int
    y: int
    width: int
    height: int
    builtin: bool


def _query_displays() -> tuple[list[_Path], list[_Mode]]:
    user32 = ctypes.windll.user32
    for _ in range(3):  # a display can be plugged in between the two questions
        path_count, mode_count = c_uint32(), c_uint32()
        if user32.GetDisplayConfigBufferSizes(_ACTIVE_PATHS, byref(path_count), byref(mode_count)):
            break
        paths, modes = (_Path * path_count.value)(), (_Mode * mode_count.value)()
        failure = user32.QueryDisplayConfig(
            _ACTIVE_PATHS, byref(path_count), paths, byref(mode_count), modes, None
        )
        if not failure:
            return paths[: path_count.value], modes[: mode_count.value]
        if failure != _TOO_SMALL:
            break
    return [], []


def displays() -> list[Display]:
    """Every display that shows a picture. Mirrored ones count once, as they share it."""
    found: dict[tuple[int, int], Display] = {}
    paths, modes = _query_displays()
    for path in paths:
        if path.source.mode >= len(modes) or modes[path.source.mode].type != _SOURCE_MODE:
            continue
        mode = modes[path.source.mode].data.source
        name = _TargetName(type=_GET_TARGET_NAME, size=sizeof(_TargetName))
        name.adapter, name.id = path.target.adapter, path.target.id
        ctypes.windll.user32.DisplayConfigGetDeviceInfo(byref(name))
        found.setdefault(
            (mode.x, mode.y),
            Display(
                id=name.path or f"display {path.target.id}",
                name=name.name or f"Display {len(found) + 1}",
                x=mode.x,
                y=mode.y,
                width=mode.width,
                height=mode.height,
                builtin=path.target.technology in _BUILT_IN,
            ),
        )
    return list(found.values())


# --- Windows on the screen --------------------------------------------------------------

_NO_ACTIVATE = 0x0010
_ABOVE_ALL = -1


def window_of(pid: int) -> int | None:
    """The visible main window of a program."""
    user32, windows = ctypes.windll.user32, []

    @ctypes.WINFUNCTYPE(ctypes.c_int, c_void_p, c_void_p)
    def look(handle, _):
        owner = c_uint32()
        user32.GetWindowThreadProcessId(c_void_p(handle), byref(owner))
        if owner.value == pid and user32.IsWindowVisible(c_void_p(handle)):
            if user32.GetWindowTextLengthW(c_void_p(handle)):
                windows.append(handle)
        return 1

    user32.EnumWindows(look, None)
    return windows[0] if windows else None


def cover(window: int, display: Display) -> None:
    """Put a full-screen window exactly over a display, without taking the keyboard."""
    # Real pixels, also when Windows enlarges things on one of the displays.
    ctypes.windll.user32.SetThreadDpiAwarenessContext.argtypes = [c_void_p]
    ctypes.windll.user32.SetThreadDpiAwarenessContext(c_void_p(-4))
    place = (display.x, display.y, display.width, display.height)
    ctypes.windll.user32.SetWindowPos(c_void_p(window), c_void_p(_ABOVE_ALL), *place, _NO_ACTIVATE)


# --- Wi-Fi ------------------------------------------------------------------------------


class _Interface(Structure):
    _fields_ = [("guid", ctypes.c_ubyte * 16), ("name", c_wchar * 256), ("state", c_uint32)]


class _Ssid(Structure):
    _fields_ = [("length", c_uint32), ("text", ctypes.c_ubyte * 32)]


class _Connection(Structure):
    """The beginning of WLAN_CONNECTION_ATTRIBUTES, which is all that is needed."""

    _fields_ = [
        ("state", c_uint32),
        ("mode", c_uint32),
        ("profile", c_wchar * 256),
        ("ssid", _Ssid),
    ]


_CONNECTED = 1
_CURRENT_CONNECTION = 7
_WITH_PASSWORD = 4


def wifi_profile() -> tuple[str, str] | None:
    """The interface's id and the settings (XML) of the Wi-Fi network in use, if any."""
    try:
        wlan = ctypes.windll.wlanapi
    except OSError:
        return None  # a Windows without Wi-Fi support
    handle, version = c_void_p(), c_uint32()
    if wlan.WlanOpenHandle(2, None, byref(version), byref(handle)):
        return None
    try:
        return _connected_profile(wlan, handle)
    finally:
        wlan.WlanCloseHandle(handle, None)


def _connected_profile(wlan, handle: c_void_p) -> tuple[str, str] | None:
    listing = c_void_p()
    if wlan.WlanEnumInterfaces(handle, None, byref(listing)):
        return None
    try:
        count = c_uint32.from_address(listing.value).value
        # A copy: the list is given back to Windows below.
        found = (_Interface * count).from_address(listing.value + 8)
        interfaces = [_Interface.from_buffer_copy(one) for one in found]
    finally:
        wlan.WlanFreeMemory(listing)
    for interface in interfaces:
        if interface.state != _CONNECTED:
            continue
        size, data = c_uint32(), c_void_p()
        failure = wlan.WlanQueryInterface(
            handle, interface.guid, _CURRENT_CONNECTION, None, byref(size), byref(data), None
        )
        if failure:
            # Newer versions of Windows ask for the "location" permission here.
            logging.info(f"Windows does not tell which Wi-Fi this is (error {failure})")
            continue
        profile = _Connection.from_address(data.value).profile
        wlan.WlanFreeMemory(data)
        xml, flags = c_wchar_p(), c_uint32(_WITH_PASSWORD)
        failure = wlan.WlanGetProfile(
            handle, interface.guid, c_wchar_p(profile), None, byref(xml), byref(flags), None
        )
        if failure:
            logging.info(f"Windows does not give the Wi-Fi's settings (error {failure})")
            continue
        text = xml.value
        wlan.WlanFreeMemory(xml)
        return profile, text
    return None


def read_wifi_profile(xml: str) -> tuple[str, str, str]:
    """Name, security and password out of a network's settings. The password can be empty."""
    root = ElementTree.fromstring(xml)

    def value(tag: str) -> str:
        found = root.find(f".//{{*}}{tag}")
        return (found.text or "") if found is not None else ""

    ssid = root.find(".//{*}SSID/{*}name")
    # Without the permission Windows still gives the password, but scrambled.
    password = "" if value("protected") == "true" else value("keyMaterial")
    return (ssid.text or "") if ssid is not None else "", value("authentication"), password
