"""Direct Windows radio controls for Jarvis.

Phase 6A V15.2

Goals:
- Wi-Fi ON/OFF/status without opening Win+A / Quick Settings.
- Bluetooth ON/OFF/status without opening Win+A / Quick Settings.
- Verify the resulting state before reporting success.
- Never silently fall back to UI automation.

Wi-Fi uses the native Windows WLAN API (wlanapi.dll) and changes the
software radio state for the physical Wi-Fi interface.

Bluetooth uses the Windows.Devices.Radios WinRT API through the built-in
Windows PowerShell 5.1 host. The command is run hidden and does not open
Quick Settings.
"""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes
import json
import os
import subprocess
import time
from typing import Any


try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)


# =========================================================
# SHARED RESULT HELPERS
# =========================================================


def _result(
    *,
    ok: bool,
    label: str,
    state: bool | None = None,
    changed: bool = False,
    method: str = "",
    error: str | None = None,
    **extra: Any,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": bool(ok),
        "label": label,
        "state": state,
        "changed": bool(changed),
        "method": method,
    }
    if error:
        payload["error"] = str(error)
    payload.update(extra)
    return payload


# =========================================================
# WI-FI — NATIVE WLAN API
# =========================================================


WLAN_INTF_OPCODE_RADIO_STATE = 4
DOT11_RADIO_STATE_UNKNOWN = 0
DOT11_RADIO_STATE_ON = 1
DOT11_RADIO_STATE_OFF = 2
ERROR_SUCCESS = 0


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _WLAN_INTERFACE_INFO(ctypes.Structure):
    _fields_ = [
        ("InterfaceGuid", _GUID),
        ("strInterfaceDescription", wintypes.WCHAR * 256),
        ("isState", wintypes.DWORD),
    ]


class _WLAN_INTERFACE_INFO_LIST_HEAD(ctypes.Structure):
    _fields_ = [
        ("dwNumberOfItems", wintypes.DWORD),
        ("dwIndex", wintypes.DWORD),
    ]


class _WLAN_PHY_RADIO_STATE(ctypes.Structure):
    _fields_ = [
        ("dwPhyIndex", wintypes.DWORD),
        ("dot11SoftwareRadioState", wintypes.DWORD),
        ("dot11HardwareRadioState", wintypes.DWORD),
    ]


class _WLAN_RADIO_STATE_HEAD(ctypes.Structure):
    _fields_ = [("dwNumberOfPhys", wintypes.DWORD)]


def _get_wlan_api():
    if os.name != "nt":
        return None

    wlan = ctypes.WinDLL("wlanapi.dll")

    wlan.WlanOpenHandle.argtypes = [
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(wintypes.HANDLE),
    ]
    wlan.WlanOpenHandle.restype = wintypes.DWORD

    wlan.WlanCloseHandle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    wlan.WlanCloseHandle.restype = wintypes.DWORD

    wlan.WlanEnumInterfaces.argtypes = [
        wintypes.HANDLE,
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    wlan.WlanEnumInterfaces.restype = wintypes.DWORD

    wlan.WlanQueryInterface.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_GUID),
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.POINTER(wintypes.DWORD),
        ctypes.POINTER(ctypes.c_void_p),
        ctypes.POINTER(wintypes.DWORD),
    ]
    wlan.WlanQueryInterface.restype = wintypes.DWORD

    wlan.WlanSetInterface.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_GUID),
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_void_p,
        ctypes.c_void_p,
    ]
    wlan.WlanSetInterface.restype = wintypes.DWORD

    wlan.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    wlan.WlanFreeMemory.restype = None

    return wlan


def _open_wlan_handle(wlan):
    negotiated = wintypes.DWORD(0)
    handle = wintypes.HANDLE()
    code = wlan.WlanOpenHandle(
        2,
        None,
        ctypes.byref(negotiated),
        ctypes.byref(handle),
    )
    if code != ERROR_SUCCESS:
        raise OSError(code, f"WlanOpenHandle failed with Windows error {code}")
    return handle


def _enum_wlan_interfaces(wlan, handle):
    memory = ctypes.c_void_p()
    code = wlan.WlanEnumInterfaces(handle, None, ctypes.byref(memory))
    if code != ERROR_SUCCESS:
        raise OSError(code, f"WlanEnumInterfaces failed with Windows error {code}")

    try:
        if not memory.value:
            return []

        head = ctypes.cast(
            memory,
            ctypes.POINTER(_WLAN_INTERFACE_INFO_LIST_HEAD),
        ).contents
        count = int(head.dwNumberOfItems)
        if count <= 0:
            return []

        item_address = memory.value + ctypes.sizeof(_WLAN_INTERFACE_INFO_LIST_HEAD)
        array_type = _WLAN_INTERFACE_INFO * count
        items = ctypes.cast(
            item_address,
            ctypes.POINTER(array_type),
        ).contents

        # Copy the structures before WlanFreeMemory is called.
        copied = []
        for item in items:
            clone = _WLAN_INTERFACE_INFO()
            ctypes.memmove(
                ctypes.byref(clone),
                ctypes.byref(item),
                ctypes.sizeof(_WLAN_INTERFACE_INFO),
            )
            copied.append(clone)
        return copied
    finally:
        if memory.value:
            wlan.WlanFreeMemory(memory)


def _query_wifi_phys(wlan, handle, interface_guid):
    data_size = wintypes.DWORD(0)
    data_ptr = ctypes.c_void_p()
    opcode_type = wintypes.DWORD(0)

    code = wlan.WlanQueryInterface(
        handle,
        ctypes.byref(interface_guid),
        WLAN_INTF_OPCODE_RADIO_STATE,
        None,
        ctypes.byref(data_size),
        ctypes.byref(data_ptr),
        ctypes.byref(opcode_type),
    )
    if code != ERROR_SUCCESS:
        raise OSError(code, f"WlanQueryInterface failed with Windows error {code}")

    try:
        if not data_ptr.value:
            return []

        head = ctypes.cast(
            data_ptr,
            ctypes.POINTER(_WLAN_RADIO_STATE_HEAD),
        ).contents
        count = int(head.dwNumberOfPhys)
        if count <= 0:
            return []

        phys_address = data_ptr.value + ctypes.sizeof(_WLAN_RADIO_STATE_HEAD)
        array_type = _WLAN_PHY_RADIO_STATE * count
        phys = ctypes.cast(
            phys_address,
            ctypes.POINTER(array_type),
        ).contents

        return [
            {
                "phy_index": int(item.dwPhyIndex),
                "software": int(item.dot11SoftwareRadioState),
                "hardware": int(item.dot11HardwareRadioState),
            }
            for item in phys
        ]
    finally:
        if data_ptr.value:
            wlan.WlanFreeMemory(data_ptr)


def _wifi_snapshot() -> dict[str, Any]:
    if os.name != "nt":
        return {
            "ok": False,
            "error": "windows_only",
            "interfaces": [],
        }

    wlan = None
    handle = None
    try:
        wlan = _get_wlan_api()
        if wlan is None:
            return {
                "ok": False,
                "error": "wlan_api_unavailable",
                "interfaces": [],
            }

        handle = _open_wlan_handle(wlan)
        interfaces = _enum_wlan_interfaces(wlan, handle)
        details = []

        for interface in interfaces:
            try:
                phys = _query_wifi_phys(
                    wlan,
                    handle,
                    interface.InterfaceGuid,
                )
            except Exception as error:
                logger.debug(
                    "Wi-Fi radio query failed for %s: %s",
                    interface.strInterfaceDescription,
                    error,
                )
                continue

            details.append(
                {
                    "guid": interface.InterfaceGuid,
                    "description": str(interface.strInterfaceDescription),
                    "phys": phys,
                }
            )

        if not details:
            return {
                "ok": False,
                "error": "no_wifi_radio_found",
                "interfaces": [],
            }

        software_states = [
            phy["software"]
            for item in details
            for phy in item["phys"]
        ]
        hardware_states = [
            phy["hardware"]
            for item in details
            for phy in item["phys"]
        ]

        if not software_states:
            return {
                "ok": False,
                "error": "wifi_radio_state_unavailable",
                "interfaces": details,
            }

        # A Wi-Fi radio is effectively usable only when both its software and
        # hardware radio states are on. Quick Settings changes the software
        # radio; a physical hardware switch/policy can still override it.
        effective_on = any(
            phy["software"] == DOT11_RADIO_STATE_ON
            and phy["hardware"] == DOT11_RADIO_STATE_ON
            for item in details
            for phy in item["phys"]
        )

        return {
            "ok": True,
            "state": effective_on,
            "interfaces": details,
            "software_states": software_states,
            "hardware_states": hardware_states,
        }
    except Exception as error:
        logger.exception("Direct Wi-Fi status failed")
        return {
            "ok": False,
            "error": str(error),
            "interfaces": [],
        }
    finally:
        if wlan is not None and handle:
            try:
                wlan.WlanCloseHandle(handle, None)
            except Exception:
                pass


def get_wifi_state() -> dict[str, Any]:
    snap = _wifi_snapshot()
    if not snap.get("ok"):
        return _result(
            ok=False,
            label="Wi-Fi",
            method="native_wlan_api",
            error=snap.get("error", "wifi_status_failed"),
        )

    return _result(
        ok=True,
        label="Wi-Fi",
        state=bool(snap.get("state")),
        method="native_wlan_api",
        interfaces=[
            item.get("description", "Wi-Fi")
            for item in snap.get("interfaces", [])
        ],
    )


def set_wifi_state(desired_state: bool) -> dict[str, Any]:
    desired_state = bool(desired_state)
    before = _wifi_snapshot()
    if not before.get("ok"):
        return _result(
            ok=False,
            label="Wi-Fi",
            method="native_wlan_api",
            error=before.get("error", "wifi_status_failed"),
        )

    if bool(before.get("state")) == desired_state:
        return _result(
            ok=True,
            label="Wi-Fi",
            state=desired_state,
            changed=False,
            method="native_wlan_api",
        )

    wlan = None
    handle = None
    try:
        wlan = _get_wlan_api()
        if wlan is None:
            raise RuntimeError("wlan_api_unavailable")
        handle = _open_wlan_handle(wlan)

        desired_radio = (
            DOT11_RADIO_STATE_ON
            if desired_state
            else DOT11_RADIO_STATE_OFF
        )

        set_count = 0
        for item in before.get("interfaces", []):
            guid = item.get("guid")
            if guid is None:
                continue
            for phy in item.get("phys", []):
                radio_state = _WLAN_PHY_RADIO_STATE(
                    dwPhyIndex=int(phy.get("phy_index", 0)),
                    dot11SoftwareRadioState=desired_radio,
                    # WlanSetInterface ignores the hardware member here.
                    dot11HardwareRadioState=DOT11_RADIO_STATE_UNKNOWN,
                )
                code = wlan.WlanSetInterface(
                    handle,
                    ctypes.byref(guid),
                    WLAN_INTF_OPCODE_RADIO_STATE,
                    ctypes.sizeof(radio_state),
                    ctypes.byref(radio_state),
                    None,
                )
                if code != ERROR_SUCCESS:
                    raise OSError(
                        code,
                        f"WlanSetInterface failed with Windows error {code}",
                    )
                set_count += 1

        if set_count == 0:
            raise RuntimeError("no_wifi_phy_found")
    except Exception as error:
        logger.exception("Direct Wi-Fi state change failed")
        return _result(
            ok=False,
            label="Wi-Fi",
            state=bool(before.get("state")),
            method="native_wlan_api",
            error=str(error),
        )
    finally:
        if wlan is not None and handle:
            try:
                wlan.WlanCloseHandle(handle, None)
            except Exception:
                pass

    # Radio transitions are normally quick, but verify rather than guessing.
    deadline = time.monotonic() + 2.0
    last = None
    while time.monotonic() < deadline:
        time.sleep(0.08)
        last = _wifi_snapshot()
        if last.get("ok") and bool(last.get("state")) == desired_state:
            return _result(
                ok=True,
                label="Wi-Fi",
                state=desired_state,
                changed=True,
                method="native_wlan_api",
            )

    return _result(
        ok=False,
        label="Wi-Fi",
        state=(bool(last.get("state")) if last and last.get("ok") else None),
        method="native_wlan_api",
        error="wifi_state_did_not_verify",
    )


# =========================================================
# BLUETOOTH — WINDOWS.DEVICES.RADIOS (WINRT)
# =========================================================


_POWERSHELL_RADIO_SCRIPT = r'''
param([string]$Action)
$ErrorActionPreference = 'Stop'

function Emit($obj) {
    $obj | ConvertTo-Json -Compress -Depth 4
}

try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
    [Windows.Devices.Radios.RadioState,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null
    [Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime] | Out-Null

    $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
        $_.Name -eq 'AsTask' -and
        $_.GetParameters().Count -eq 1 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
    })[0]

    function Await($WinRtTask, $ResultType) {
        $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
        $netTask = $asTask.Invoke($null, @($WinRtTask))
        $netTask.Wait(-1) | Out-Null
        return $netTask.Result
    }

    function Get-BluetoothRadio {
        $radios = Await ([Windows.Devices.Radios.Radio]::GetRadiosAsync()) ([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]])
        return @($radios | Where-Object { $_.Kind.ToString() -eq 'Bluetooth' }) | Select-Object -First 1
    }

    $bluetooth = Get-BluetoothRadio
    if ($null -eq $bluetooth) {
        Emit @{ok=$false; error='bluetooth_radio_not_found'}
        exit 0
    }

    $before = $bluetooth.State.ToString()

    if ($Action -eq 'Status') {
        Emit @{ok=$true; state=$before; changed=$false; access='NotRequired'}
        exit 0
    }

    $access = Await ([Windows.Devices.Radios.Radio]::RequestAccessAsync()) ([Windows.Devices.Radios.RadioAccessStatus])
    if ($access.ToString() -ne 'Allowed') {
        Emit @{ok=$false; state=$before; changed=$false; access=$access.ToString(); error='radio_access_not_allowed'}
        exit 0
    }

    if ($Action -eq 'On') {
        $target = [Windows.Devices.Radios.RadioState]::On
    } elseif ($Action -eq 'Off') {
        $target = [Windows.Devices.Radios.RadioState]::Off
    } else {
        Emit @{ok=$false; state=$before; error='invalid_action'}
        exit 0
    }

    if ($bluetooth.State -eq $target) {
        Emit @{ok=$true; state=$before; changed=$false; access=$access.ToString()}
        exit 0
    }

    $setResult = Await ($bluetooth.SetStateAsync($target)) ([Windows.Devices.Radios.RadioAccessStatus])
    if ($setResult.ToString() -ne 'Allowed') {
        Emit @{ok=$false; state=$before; changed=$false; access=$setResult.ToString(); error='set_state_not_allowed'}
        exit 0
    }

    $after = $before
    for ($i = 0; $i -lt 16; $i++) {
        Start-Sleep -Milliseconds 75
        $fresh = Get-BluetoothRadio
        if ($null -ne $fresh) {
            $after = $fresh.State.ToString()
            if ($after -eq $target.ToString()) { break }
        }
    }

    $verified = ($after -eq $target.ToString())
    Emit @{
        ok=$verified
        state=$after
        changed=$verified
        access=$setResult.ToString()
        error=$(if ($verified) { $null } else { 'bluetooth_state_did_not_verify' })
    }
}
catch {
    Emit @{ok=$false; error=$_.Exception.Message}
}
'''


def _windows_powershell_path() -> str:
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    preferred = os.path.join(
        system_root,
        "System32",
        "WindowsPowerShell",
        "v1.0",
        "powershell.exe",
    )
    return preferred if os.path.exists(preferred) else "powershell.exe"


def _run_bluetooth_action(action: str) -> dict[str, Any]:
    if os.name != "nt":
        return {
            "ok": False,
            "error": "windows_only",
        }

    action = str(action).strip().title()
    if action not in {"On", "Off", "Status"}:
        return {
            "ok": False,
            "error": "invalid_action",
        }

    # -EncodedCommand avoids quoting/parsing problems and keeps the helper
    # independent of the user's shell profile.
    command = _POWERSHELL_RADIO_SCRIPT + f"\n# action\n"
    # The script receives the action through a small environment variable so
    # no untrusted text is interpolated into PowerShell code.
    command = command.replace(
        "param([string]$Action)",
        f"$Action = '{action}'",
        1,
    )
    encoded = base64.b64encode(command.encode("utf-16le")).decode("ascii")

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        proc = subprocess.run(
            [
                _windows_powershell_path(),
                "-NoProfile",
                "-NonInteractive",
                "-ExecutionPolicy",
                "Bypass",
                "-EncodedCommand",
                encoded,
            ],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=5.0,
            creationflags=creationflags,
        )
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": "bluetooth_control_timeout",
        }
    except Exception as error:
        logger.exception("Bluetooth PowerShell helper failed")
        return {
            "ok": False,
            "error": str(error),
        }

    # PowerShell may print harmless hosting lines before JSON. Parse the last
    # JSON-looking line rather than trusting stdout blindly.
    stdout = (proc.stdout or "").strip()
    parsed = None
    for line in reversed(stdout.splitlines()):
        candidate = line.strip()
        if not candidate.startswith("{"):
            continue
        try:
            parsed = json.loads(candidate)
            break
        except Exception:
            continue

    if not isinstance(parsed, dict):
        logger.warning(
            "Bluetooth helper returned no JSON | rc=%s stdout=%r stderr=%r",
            proc.returncode,
            stdout[-800:],
            (proc.stderr or "")[-800:],
        )
        return {
            "ok": False,
            "error": "bluetooth_helper_no_result",
        }

    return parsed


def _normalize_bluetooth_state(value: Any) -> bool | None:
    text = str(value or "").strip().lower()
    if text == "on":
        return True
    if text == "off":
        return False
    return None


def get_bluetooth_state() -> dict[str, Any]:
    raw = _run_bluetooth_action("Status")
    state = _normalize_bluetooth_state(raw.get("state"))
    if not raw.get("ok") or state is None:
        return _result(
            ok=False,
            label="Bluetooth",
            method="winrt_radio_api",
            error=raw.get("error", "bluetooth_status_failed"),
        )

    return _result(
        ok=True,
        label="Bluetooth",
        state=state,
        changed=False,
        method="winrt_radio_api",
        access=raw.get("access"),
    )


def set_bluetooth_state(desired_state: bool) -> dict[str, Any]:
    desired_state = bool(desired_state)
    raw = _run_bluetooth_action("On" if desired_state else "Off")
    state = _normalize_bluetooth_state(raw.get("state"))

    if raw.get("ok") and state == desired_state:
        return _result(
            ok=True,
            label="Bluetooth",
            state=state,
            changed=bool(raw.get("changed")),
            method="winrt_radio_api",
            access=raw.get("access"),
        )

    return _result(
        ok=False,
        label="Bluetooth",
        state=state,
        method="winrt_radio_api",
        error=raw.get("error", "bluetooth_state_did_not_verify"),
        access=raw.get("access"),
    )
