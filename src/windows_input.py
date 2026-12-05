"""Native Windows keyboard/media-key injection for Jarvis.

Why this exists:
PyAutoGUI's Windows keyboard backend can fail on Python 3.13 because its
legacy keybd_event call passes an integer where ctypes now expects a pointer-
sized value.  This module uses the modern SendInput API directly instead.

The public helpers raise RuntimeError/OSError on failure so callers never
report a successful Windows action unless input injection actually succeeded.
"""

from __future__ import annotations

import ctypes
import os
import time
from ctypes import wintypes


# Virtual-key codes used by Jarvis.
VK_ESCAPE = 0x1B
VK_A = 0x41
VK_LWIN = 0x5B
VK_VOLUME_MUTE = 0xAD
VK_VOLUME_DOWN = 0xAE
VK_VOLUME_UP = 0xAF

INPUT_KEYBOARD = 1
KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002

# Keys that Windows documents/handles as extended keys for keyboard injection.
_EXTENDED_KEYS = {
    VK_LWIN,
    VK_VOLUME_MUTE,
    VK_VOLUME_DOWN,
    VK_VOLUME_UP,
}


if os.name == "nt":
    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [
            ("uMsg", wintypes.DWORD),
            ("wParamL", wintypes.WORD),
            ("wParamH", wintypes.WORD),
        ]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [
            ("mi", MOUSEINPUT),
            ("ki", KEYBDINPUT),
            ("hi", HARDWAREINPUT),
        ]

    class INPUT(ctypes.Structure):
        _anonymous_ = ("u",)
        _fields_ = [
            ("type", wintypes.DWORD),
            ("u", _INPUTUNION),
        ]

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = (
        wintypes.UINT,
        ctypes.POINTER(INPUT),
        ctypes.c_int,
    )
    _user32.SendInput.restype = wintypes.UINT
else:
    INPUT = None
    _user32 = None


def _require_windows() -> None:
    if _user32 is None or INPUT is None:
        raise RuntimeError("Native keyboard input is available only on Windows.")


def _event(vk: int, *, key_up: bool = False):
    _require_windows()

    flags = 0
    if int(vk) in _EXTENDED_KEYS:
        flags |= KEYEVENTF_EXTENDEDKEY
    if key_up:
        flags |= KEYEVENTF_KEYUP

    return INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(
            wVk=int(vk),
            wScan=0,
            dwFlags=flags,
            time=0,
            dwExtraInfo=0,
        ),
    )


def _send(events) -> None:
    _require_windows()

    events = list(events)
    if not events:
        return

    array_type = INPUT * len(events)
    packet = array_type(*events)

    ctypes.set_last_error(0)
    sent = int(
        _user32.SendInput(
            len(events),
            packet,
            ctypes.sizeof(INPUT),
        )
    )

    if sent != len(events):
        error = ctypes.get_last_error()
        if error:
            raise ctypes.WinError(error)
        raise OSError(
            f"SendInput inserted {sent} of {len(events)} keyboard events."
        )


def press_key(vk: int, presses: int = 1, interval: float = 0.0) -> None:
    presses = max(1, int(presses))
    interval = max(0.0, float(interval))

    # Small batches keep volume commands responsive without flooding input.
    for index in range(presses):
        _send((_event(vk), _event(vk, key_up=True)))
        if interval and index + 1 < presses:
            time.sleep(interval)


def press_hotkey(*vks: int) -> None:
    if not vks:
        return

    events = []
    for vk in vks:
        events.append(_event(vk))
    for vk in reversed(vks):
        events.append(_event(vk, key_up=True))

    _send(events)


def press_win_a() -> None:
    press_hotkey(VK_LWIN, VK_A)


def press_escape() -> None:
    press_key(VK_ESCAPE)


def press_volume_up(presses: int = 1, interval: float = 0.0) -> None:
    press_key(VK_VOLUME_UP, presses=presses, interval=interval)


def press_volume_down(presses: int = 1, interval: float = 0.0) -> None:
    press_key(VK_VOLUME_DOWN, presses=presses, interval=interval)


def press_volume_mute() -> None:
    press_key(VK_VOLUME_MUTE)
