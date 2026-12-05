import ctypes
from ctypes import wintypes
import json
import os
import re
import subprocess
import time

from .windows_input import press_escape, press_win_a


try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)


# =========================================================
# WINDOWS QUICK SETTINGS CONTROL ENGINE
#
# Design:
#   1. Open Win+A only when the panel is not already open.
#   2. Discover the live ControlCenterWindow with native Win32
#      enumeration first. This avoids relying on winapp
#      list-windows while the flyout is still animating.
#   3. Use WinApp CLI only for UI Automation inspect/invoke.
#   4. Read state before changing it and verify state after.
#   5. Never report success unless the requested state is read
#      back successfully.
#
# Tested selector family: Microsoft WinApp CLI 0.6.1.
# =========================================================

ENGINE_VERSION = "2.4"

TOGGLES = {
    "wifi": {
        "selector": "Microsoft.QuickAction.WiFi",
        "label": "Wi-Fi",
    },
    "bluetooth": {
        "selector": "Microsoft.QuickAction.Bluetooth",
        "label": "Bluetooth",
    },
    "airplane_mode": {
        "selector": "Microsoft.QuickAction.AirplaneMode",
        "label": "Airplane mode",
    },
    "energy_saver": {
        "selector": "Microsoft.QuickAction.BatterySaver",
        "label": "Energy saver",
    },
    "live_captions": {
        "selector": "Microsoft.QuickAction.LiveCaptions",
        "label": "Live captions",
    },
    "mobile_hotspot": {
        "selector": "Microsoft.QuickAction.MobileHotspot",
        "label": "Mobile hotspot",
    },
    "night_light": {
        "selector": "Microsoft.QuickAction.BlueLightReduction",
        "label": "Night light",
    },
    "nearby_sharing": {
        "selector": "Microsoft.QuickAction.NearShare",
        "label": "Nearby sharing",
    },
    "mute": {
        "selector": "Microsoft.QuickAction.VolumeNoTimer",
        "label": "Mute",
    },
}


ACTIONS = {
    "accessibility": {
        "selector": "Microsoft.QuickAction.Accessibility",
        "label": "Accessibility",
    },
    "cast": {
        "selector": "Microsoft.QuickAction.Cast",
        "label": "Cast",
    },
    "project": {
        "selector": "Microsoft.QuickAction.ProjectL2",
        "label": "Project",
    },
}


# =========================================================
# PROCESS HELPERS
# =========================================================


def _run_process(command, timeout=10):
    try:
        # Do not use CREATE_NO_WINDOW here. Jarvis already owns a
        # console and WinApp behaves most reliably when it simply
        # inherits the current interactive session.
        return subprocess.run(
            command,
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
        )
    except FileNotFoundError:
        logger.error("Command not found: %s", command[0])
        return None
    except subprocess.TimeoutExpired:
        logger.warning("Command timed out: %s", command)
        return None
    except Exception:
        logger.exception("Command failed to start: %s", command)
        return None


def _run_winapp(*args, timeout=10):
    result = _run_process(
        ["winapp", *args],
        timeout=timeout,
    )

    if result is None:
        return None

    if result.returncode != 0:
        logger.warning(
            "winapp failed | args=%s | stderr=%s | stdout=%s",
            args,
            (result.stderr or "").strip(),
            (result.stdout or "").strip(),
        )

    return result


# =========================================================
# NATIVE QUICK SETTINGS WINDOW DISCOVERY
# =========================================================


def _safe_hwnd_value(hwnd):
    """Return a normal Python int for a Win32 HWND."""
    try:
        if isinstance(hwnd, int):
            return hwnd
        value = ctypes.cast(hwnd, ctypes.c_void_p).value
        return int(value or 0)
    except Exception:
        try:
            return int(hwnd)
        except Exception:
            return 0


def _enumerate_top_windows_native():
    """Return visible, normal-size top-level windows without expensive UIA."""
    if os.name != "nt":
        return []

    try:
        user32 = ctypes.windll.user32
        WNDENUMPROC = ctypes.WINFUNCTYPE(
            wintypes.BOOL,
            wintypes.HWND,
            wintypes.LPARAM,
        )

        enum_windows = user32.EnumWindows
        enum_windows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
        enum_windows.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetClassNameW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.GetClassNameW.restype = ctypes.c_int
        user32.GetWindowRect.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.RECT),
        ]
        user32.GetWindowRect.restype = wintypes.BOOL

        items = []

        @WNDENUMPROC
        def callback(hwnd, _lparam):
            try:
                if not user32.IsWindowVisible(hwnd):
                    return True

                rect = wintypes.RECT()
                if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
                    return True
                width = max(0, rect.right - rect.left)
                height = max(0, rect.bottom - rect.top)
                if width < 100 or height < 100:
                    return True

                class_buffer = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, class_buffer, len(class_buffer))
                class_name = class_buffer.value.strip()

                length = max(0, int(user32.GetWindowTextLengthW(hwnd)))
                title_buffer = ctypes.create_unicode_buffer(max(2, length + 2))
                user32.GetWindowTextW(hwnd, title_buffer, len(title_buffer))
                title = title_buffer.value.strip()

                value = _safe_hwnd_value(hwnd)
                if value:
                    items.append(
                        {
                            "hwnd": value,
                            "class": class_name,
                            "title": title,
                            "area": width * height,
                        }
                    )
            except Exception:
                pass
            return True

        enum_windows(callback, 0)
        return items
    except Exception:
        logger.exception("Native top-level window enumeration failed")
        return []


def _foreground_hwnd_native():
    if os.name != "nt":
        return 0
    try:
        return _safe_hwnd_value(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        return 0


def _find_control_center_hwnd_native():
    """Fast path for Windows builds that expose ControlCenterWindow."""
    candidates = []
    for item in _enumerate_top_windows_native():
        class_name = str(item.get("class", "")).lower()
        title = str(item.get("title", "")).lower()
        if class_name != "controlcenterwindow":
            continue

        score = 1000
        if title == "quick settings":
            score += 300
        elif "quick" in title:
            score += 100
        candidates.append((score, int(item.get("area", 0)), item["hwnd"]))

    if not candidates:
        return None

    candidates.sort(reverse=True)
    return candidates[0][2]


def _target_args_from_hwnd(hwnd):
    if not hwnd:
        return None
    return ["-w", str(int(hwnd))]


def _quick_settings_content_score(output):
    """Score semantic Quick Settings content, independent of window title."""
    text = str(output or "")
    if not text:
        return 0

    signatures = (
        "Microsoft.QuickAction.WiFi",
        "Microsoft.QuickAction.Bluetooth",
        "Microsoft.QuickAction.AirplaneMode",
        "Microsoft.QuickAction.BatterySaver",
        "Microsoft.QuickAction.BlueLightReduction",
        "Microsoft.QuickAction.MobileHotspot",
        "Microsoft.QuickAction.VolumeNoTimer",
        "Microsoft.QuickAction.NearShare",
    )
    found = sum(1 for signature in signatures if signature.lower() in text.lower())

    slider_bonus = 0
    if re.search(r'\bSlider\s+"(?:Sound output|Volume)"', text, re.IGNORECASE):
        slider_bonus += 1
    if re.search(r'\bSlider\s+"Brightness"', text, re.IGNORECASE):
        slider_bonus += 1

    return found * 2 + slider_bonus


def _inspect_candidate_hwnd(hwnd, timeout=4.0):
    target = _target_args_from_hwnd(hwnd)
    if not target:
        return None

    result = _run_winapp(
        "ui",
        "inspect",
        *target,
        "--interactive",
        "--depth",
        "12",
        timeout=timeout,
    )
    if result is None or result.returncode != 0:
        return None

    output = result.stdout or ""
    score = _quick_settings_content_score(output)
    if score >= 2:
        logger.debug(
            "Quick Settings candidate verified | hwnd=%s semantic_score=%s",
            hwnd,
            score,
        )
        return target
    return None


def _rank_native_candidates(before_hwnds=None):
    before_hwnds = set(before_hwnds or ())
    foreground = _foreground_hwnd_native()
    ranked = []

    for item in _enumerate_top_windows_native():
        hwnd = int(item.get("hwnd", 0) or 0)
        if not hwnd:
            continue

        class_name = str(item.get("class", "")).lower()
        title = str(item.get("title", "")).lower()
        score = 0

        if class_name == "controlcenterwindow":
            score += 1200
        if title == "quick settings":
            score += 1200
        elif "quick settings" in title:
            score += 900
        if hwnd not in before_hwnds:
            score += 850
        if hwnd == foreground:
            score += 800
        if "shellhost" in class_name or "controlcenter" in class_name:
            score += 350

        # Only inspect strongly plausible candidates. This prevents an
        # expensive foreground scan across arbitrary applications.
        if score >= 700:
            ranked.append((score, int(item.get("area", 0)), hwnd))

    ranked.sort(reverse=True)
    seen = set()
    ordered = []
    for _score, _area, hwnd in ranked:
        if hwnd not in seen:
            seen.add(hwnd)
            ordered.append(hwnd)
        if len(ordered) >= 3:
            break
    return ordered


def _parse_winapp_candidate_hwnds(output):
    """Handle both old and newer WinApp list-windows text formats."""
    candidates = []
    for line in str(output or "").splitlines():
        lower = line.lower()
        if not any(
            marker in lower
            for marker in ("quick settings", "controlcenterwindow", "shellhost")
        ):
            continue

        hwnd = None
        for pattern in (
            r"\bHWND\s*[:=]?\s*(\d+)",
            r"\bwindow\s+(\d+)\b",
            r"^\s*(\d+)\s*[:|-]",
        ):
            match = re.search(pattern, line, flags=re.IGNORECASE)
            if match:
                try:
                    hwnd = int(match.group(1))
                except Exception:
                    hwnd = None
                break

        if hwnd:
            score = 0
            if "quick settings" in lower:
                score += 1000
            if "controlcenterwindow" in lower:
                score += 800
            if "shellhost" in lower:
                score += 300
            candidates.append((score, hwnd))

    candidates.sort(reverse=True)
    result = []
    for _score, hwnd in candidates:
        if hwnd not in result:
            result.append(hwnd)
    return result[:3]


def _find_control_center_hwnd_winapp():
    result = _run_winapp(
        "ui",
        "list-windows",
        "--show-hidden",
        timeout=6,
    )
    if result is None or result.returncode != 0:
        return None

    for hwnd in _parse_winapp_candidate_hwnds(result.stdout or ""):
        target = _inspect_candidate_hwnd(hwnd, timeout=4.0)
        if target:
            return hwnd
    return None


def _probe_title_target():
    """Last fallback: title targeting, accepted only after semantic verification."""
    result = _run_winapp(
        "ui",
        "inspect",
        "-a",
        "Quick settings",
        "--interactive",
        "--depth",
        "12",
        timeout=5,
    )
    if result is None or result.returncode != 0:
        return None
    if _quick_settings_content_score(result.stdout or "") < 2:
        return None
    return ["-a", "Quick settings"]


def _discover_target_after_panel_is_open(before_hwnds=None):
    # Fast, stable class path first.
    hwnd = _find_control_center_hwnd_native()
    if hwnd:
        return _target_args_from_hwnd(hwnd)

    # If the class name changed on a newer Windows build, use bounded
    # top-level candidate ranking and verify the actual UIA content.
    for hwnd in _rank_native_candidates(before_hwnds=before_hwnds):
        target = _inspect_candidate_hwnd(hwnd, timeout=4.0)
        if target:
            return target

    hwnd = _find_control_center_hwnd_winapp()
    if hwnd:
        return _target_args_from_hwnd(hwnd)

    return None


# =========================================================
# OPEN / CLOSE QUICK SETTINGS
# =========================================================


def _ensure_quick_settings_open():
    # If Control Center is already visible, do not send Win+A again.
    existing = _find_control_center_hwnd_native()
    if existing:
        return _target_args_from_hwnd(existing), False

    before_hwnds = {
        int(item.get("hwnd", 0) or 0)
        for item in _enumerate_top_windows_native()
        if item.get("hwnd")
    }

    for attempt in range(2):
        try:
            # Crucial V11 behavior: do NOT press Escape before the first
            # Win+A. On some Windows builds that caused the very panel we
            # wanted to target to disappear or changed the shell state.
            if attempt > 0:
                press_escape()
                time.sleep(0.12)

            press_win_a()
        except Exception:
            logger.exception("Could not open Quick Settings with Win+A")
            return None, False

        deadline = time.monotonic() + 3.0
        inspected = set()

        while time.monotonic() < deadline:
            time.sleep(0.12)

            # Known class is cheap and trustworthy enough to use immediately.
            hwnd = _find_control_center_hwnd_native()
            if hwnd:
                time.sleep(0.16)
                return _target_args_from_hwnd(hwnd), True

            candidates = _rank_native_candidates(before_hwnds=before_hwnds)
            for hwnd in candidates:
                if hwnd in inspected:
                    continue
                inspected.add(hwnd)
                target = _inspect_candidate_hwnd(hwnd, timeout=4.0)
                if target:
                    return target, True

        # One bounded WinApp enumeration may find a shell frame that native
        # class/title discovery did not expose clearly.
        hwnd = _find_control_center_hwnd_winapp()
        if hwnd:
            return _target_args_from_hwnd(hwnd), True

    title_target = _probe_title_target()
    if title_target:
        return title_target, True

    logger.warning("Quick Settings could not be targeted after two Win+A attempts")
    return None, True


def _close_quick_settings_if_needed(opened_here):
    if not opened_here:
        return

    try:
        press_escape()
        time.sleep(0.15)
    except Exception:
        logger.exception("Could not close Quick Settings")


# =========================================================
# UIA INSPECTION / STATE READING
# =========================================================


def _inspect(target_args):
    if not target_args:
        return None

    result = _run_winapp(
        "ui",
        "inspect",
        *target_args,
        "--interactive",
        "--depth",
        "12",
        timeout=7,
    )

    if result is None or result.returncode != 0:
        return None

    return result.stdout or ""


def _read_state_from_output(output, selector):
    if not output:
        return None

    pattern = (
        r"^\s*"
        + re.escape(selector)
        + r'\s+Button\s+"[^"]*"\s+\[(on|off)\]'
    )

    match = re.search(
        pattern,
        output,
        flags=(re.IGNORECASE | re.MULTILINE),
    )

    if not match:
        return None

    return match.group(1).lower() == "on"


def _read_toggle_state(target_args, selector):
    output = _inspect(target_args)
    return _read_state_from_output(
        output,
        selector,
    )


def _read_toggle_state_retry(target_args, selector, timeout=3.0):
    """Wait until the XAML/UIA control exposes an on/off state."""
    deadline = time.monotonic() + float(timeout)
    current_target = target_args

    while time.monotonic() < deadline:
        current_hwnd = _find_control_center_hwnd_native()
        if current_hwnd:
            current_target = _target_args_from_hwnd(
                current_hwnd
            )

        state = _read_toggle_state(
            current_target,
            selector,
        )
        if state is not None:
            return current_target, state

        time.sleep(0.25)

    return current_target, None


def _refresh_target_if_needed(target_args):
    """
    Shell flyouts can occasionally recreate their HWND. If the original
    target stopped responding, resolve the currently visible panel again.
    """
    output = _inspect(target_args)
    if output is not None:
        return target_args, output

    fresh = _discover_target_after_panel_is_open()
    if not fresh:
        return target_args, None

    return fresh, _inspect(fresh)


# =========================================================
# PUBLIC TOGGLE API
# =========================================================


def get_toggle_state(control):
    info = TOGGLES.get(control)
    if not info:
        return {
            "ok": False,
            "label": control,
            "state": None,
            "changed": False,
            "error": "unknown_control",
        }

    target_args, opened_here = _ensure_quick_settings_open()
    if not target_args:
        _close_quick_settings_if_needed(opened_here)
        return {
            "ok": False,
            "label": info["label"],
            "state": None,
            "changed": False,
            "error": "quick_settings_not_found",
        }

    try:
        target_args, state = _read_toggle_state_retry(
            target_args,
            info["selector"],
            timeout=3.0,
        )

        if state is None:
            return {
                "ok": False,
                "label": info["label"],
                "state": None,
                "changed": False,
                "error": "state_not_readable",
            }

        return {
            "ok": True,
            "label": info["label"],
            "state": state,
            "changed": False,
            "error": None,
        }

    finally:
        _close_quick_settings_if_needed(opened_here)


def set_toggle(control, desired_state):
    info = TOGGLES.get(control)
    desired_state = bool(desired_state)

    if not info:
        return {
            "ok": False,
            "label": control,
            "state": None,
            "changed": False,
            "error": "unknown_control",
        }

    target_args, opened_here = _ensure_quick_settings_open()
    if not target_args:
        _close_quick_settings_if_needed(opened_here)
        return {
            "ok": False,
            "label": info["label"],
            "state": None,
            "changed": False,
            "error": "quick_settings_not_found",
        }

    selector = info["selector"]

    try:
        # ---------- read BEFORE ----------
        target_args, before = _read_toggle_state_retry(
            target_args,
            selector,
            timeout=3.0,
        )

        if before is None:
            logger.warning(
                "Could not read initial toggle state | control=%s selector=%s",
                control,
                selector,
            )
            return {
                "ok": False,
                "label": info["label"],
                "state": None,
                "changed": False,
                "error": "state_not_readable",
            }

        # Idempotent: do not invert a control that is already correct.
        if before == desired_state:
            return {
                "ok": True,
                "label": info["label"],
                "state": before,
                "changed": False,
                "error": None,
            }

        # ---------- actual UIA toggle ----------
        invoke = _run_winapp(
            "ui",
            "invoke",
            selector,
            *target_args,
            timeout=7,
        )

        if invoke is None or invoke.returncode != 0:
            return {
                "ok": False,
                "label": info["label"],
                "state": before,
                "changed": False,
                "error": "invoke_failed",
            }

        # ---------- verify AFTER ----------
        after = None
        verify_deadline = time.monotonic() + 4.0

        while time.monotonic() < verify_deadline:
            time.sleep(0.35)

            # Re-resolve the HWND if ShellHost recreated the flyout.
            current_hwnd = _find_control_center_hwnd_native()
            if current_hwnd:
                target_args = _target_args_from_hwnd(
                    current_hwnd
                )

            after = _read_toggle_state(
                target_args,
                selector,
            )

            if after == desired_state:
                break

        verified = after == desired_state

        if not verified:
            logger.warning(
                "Quick toggle verification failed | control=%s wanted=%s actual=%s",
                control,
                desired_state,
                after,
            )

        return {
            "ok": verified,
            "label": info["label"],
            "state": after,
            "changed": verified,
            "error": None if verified else "verification_failed",
        }

    finally:
        _close_quick_settings_if_needed(opened_here)


# =========================================================
# QUICK SETTINGS SUB-PANEL ACTIONS
# =========================================================


def invoke_action(control):
    info = ACTIONS.get(control)
    if not info:
        return {
            "ok": False,
            "label": control,
            "error": "unknown_action",
        }

    target_args, _opened_here = _ensure_quick_settings_open()
    if not target_args:
        return {
            "ok": False,
            "label": info["label"],
            "error": "quick_settings_not_found",
        }

    result = _run_winapp(
        "ui",
        "invoke",
        info["selector"],
        *target_args,
        timeout=7,
    )

    if result is None or result.returncode != 0:
        return {
            "ok": False,
            "label": info["label"],
            "error": "invoke_failed",
        }

    # Leave the requested sub-panel visible for the user.
    return {
        "ok": True,
        "label": info["label"],
        "error": None,
    }


# =========================================================
# QUICK SETTINGS SLIDERS
# =========================================================

SLIDERS = {
    "volume": {
        "names": ("Sound output", "Volume"),
        "label": "Volume",
    },
    "brightness": {
        "names": ("Brightness",),
        "label": "Brightness",
    },
}


def _coerce_number(value):
    try:
        number = float(str(value).strip().rstrip("%"))
    except Exception:
        return None

    if number < 0 or number > 100:
        return None

    return int(round(number))


def _find_slider_selector(output, accessible_names):
    if not output:
        return None

    if isinstance(accessible_names, str):
        accessible_names = (accessible_names,)

    for name in accessible_names:
        match = re.search(
            r'^\s*(\S+)\s+Slider\s+"'
            + re.escape(name)
            + r'"(?:\s|$)',
            output,
            flags=(re.IGNORECASE | re.MULTILINE),
        )
        if match:
            return match.group(1)

    return None


def _extract_slider_value(output):
    if output is None:
        return None

    text = str(output).strip()
    if not text:
        return None

    try:
        data = json.loads(text)
    except Exception:
        data = None

    preferred_keys = {
        "text",
        "value",
        "currentvalue",
        "rangevalue",
        "current_value",
    }

    def walk(obj):
        if isinstance(obj, dict):
            for key, value in obj.items():
                if str(key).lower() in preferred_keys:
                    parsed = _coerce_number(value)
                    if parsed is not None:
                        return parsed
            for value in obj.values():
                parsed = walk(value)
                if parsed is not None:
                    return parsed
        elif isinstance(obj, list):
            for value in obj:
                parsed = walk(value)
                if parsed is not None:
                    return parsed
        return None

    if data is not None:
        parsed = walk(data)
        if parsed is not None:
            return parsed

    labeled = re.search(
        r'(?im)^\s*(?:value|text)\s*[:=]\s*"?(-?\d+(?:\.\d+)?)',
        text,
    )
    if labeled:
        return _coerce_number(labeled.group(1))

    if re.fullmatch(r'-?\d+(?:\.\d+)?', text):
        return _coerce_number(text)

    return None


def _discover_slider(target_args, slider):
    info = SLIDERS.get(slider)
    if not info:
        return None

    target_args, output = _refresh_target_if_needed(target_args)
    if output is None:
        return None

    selector = _find_slider_selector(
        output,
        info["names"],
    )

    if selector:
        logger.debug(
            "Quick Settings slider discovered | slider=%s selector=%s",
            slider,
            selector,
        )

    return target_args, selector


def _read_slider_value(target_args, selector):
    if not target_args or not selector:
        return None

    result = _run_winapp(
        "ui",
        "get-value",
        selector,
        *target_args,
        "--json",
        timeout=6,
    )

    if result is None or result.returncode != 0:
        return None

    return _extract_slider_value(result.stdout or "")


def _get_quick_slider(slider):
    info = SLIDERS.get(slider)
    if not info:
        return {
            "ok": False,
            "label": slider,
            "value": None,
            "error": "unknown_slider",
        }

    target_args, opened_here = _ensure_quick_settings_open()
    if not target_args:
        _close_quick_settings_if_needed(opened_here)
        return {
            "ok": False,
            "label": info["label"],
            "value": None,
            "error": "quick_settings_not_found",
        }

    try:
        discovered = _discover_slider(target_args, slider)
        if not discovered:
            return {
                "ok": False,
                "label": info["label"],
                "value": None,
                "error": "slider_not_found",
            }

        target_args, selector = discovered
        if not selector:
            return {
                "ok": False,
                "label": info["label"],
                "value": None,
                "error": "slider_not_found",
            }

        value = _read_slider_value(target_args, selector)
        return {
            "ok": value is not None,
            "label": info["label"],
            "value": value,
            "error": None if value is not None else "value_not_readable",
        }

    finally:
        _close_quick_settings_if_needed(opened_here)


def _set_quick_slider(slider, value, tolerance=1):
    info = SLIDERS.get(slider)
    if not info:
        return {
            "ok": False,
            "label": slider,
            "value": None,
            "changed": False,
            "error": "unknown_slider",
        }

    requested = _coerce_number(value)
    if requested is None:
        return {
            "ok": False,
            "label": info["label"],
            "value": None,
            "changed": False,
            "error": "invalid_value",
        }

    target_args, opened_here = _ensure_quick_settings_open()
    if not target_args:
        _close_quick_settings_if_needed(opened_here)
        return {
            "ok": False,
            "label": info["label"],
            "value": None,
            "changed": False,
            "error": "quick_settings_not_found",
        }

    try:
        discovered = _discover_slider(target_args, slider)
        if not discovered:
            return {
                "ok": False,
                "label": info["label"],
                "value": None,
                "changed": False,
                "error": "slider_not_found",
            }

        target_args, selector = discovered
        if not selector:
            return {
                "ok": False,
                "label": info["label"],
                "value": None,
                "changed": False,
                "error": "slider_not_found",
            }

        before = _read_slider_value(target_args, selector)
        if before is not None and abs(before - requested) <= tolerance:
            return {
                "ok": True,
                "label": info["label"],
                "value": before,
                "changed": False,
                "error": None,
            }

        set_result = _run_winapp(
            "ui",
            "set-value",
            selector,
            str(requested),
            *target_args,
            timeout=7,
        )

        if set_result is None or set_result.returncode != 0:
            return {
                "ok": False,
                "label": info["label"],
                "value": before,
                "changed": False,
                "error": "set_value_failed",
            }

        actual = None
        deadline = time.monotonic() + 3.5

        while time.monotonic() < deadline:
            time.sleep(0.25)

            current_hwnd = _find_control_center_hwnd_native()
            if current_hwnd:
                target_args = _target_args_from_hwnd(current_hwnd)

            actual = _read_slider_value(target_args, selector)

            if actual is None:
                refreshed = _discover_slider(target_args, slider)
                if refreshed:
                    target_args, fresh_selector = refreshed
                    if fresh_selector:
                        selector = fresh_selector
                        actual = _read_slider_value(
                            target_args,
                            selector,
                        )

            if actual is not None and abs(actual - requested) <= tolerance:
                break

        verified = (
            actual is not None
            and abs(actual - requested) <= tolerance
        )

        if not verified:
            logger.warning(
                "Quick slider verification failed | slider=%s wanted=%s actual=%s",
                slider,
                requested,
                actual,
            )

        return {
            "ok": verified,
            "label": info["label"],
            "value": actual,
            "changed": verified,
            "error": None if verified else "verification_failed",
        }

    finally:
        _close_quick_settings_if_needed(opened_here)


def get_volume():
    return _get_quick_slider("volume")


def set_volume(value):
    return _set_quick_slider(
        "volume",
        value,
        tolerance=1,
    )


def change_volume(delta):
    current = get_volume()
    if not current.get("ok"):
        return current

    target = max(
        0,
        min(100, current.get("value", 0) + int(delta))
    )

    return set_volume(target)


# =========================================================
# BRIGHTNESS (INTERNAL DISPLAY)
# =========================================================


def _get_brightness_wmi():
    script = (
        "Get-CimInstance -Namespace root/WMI "
        "-ClassName WmiMonitorBrightness | "
        "Select-Object -First 1 -ExpandProperty CurrentBrightness"
    )

    result = _run_process(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script,
        ],
        timeout=8,
    )

    if result is None or result.returncode != 0:
        return None

    match = re.search(
        r"\b(\d{1,3})\b",
        result.stdout or "",
    )

    if not match:
        return None

    value = int(match.group(1))
    return max(0, min(100, value))


def get_brightness():
    value = _get_brightness_wmi()
    if value is not None:
        return value

    fallback = _get_quick_slider("brightness")
    if fallback.get("ok"):
        return fallback.get("value")

    return None


def set_brightness(value):
    requested = _coerce_number(value)
    if requested is None:
        return {
            "ok": False,
            "value": None,
            "error": "invalid_value",
        }

    script = (
        "$m = Get-CimInstance -Namespace root/WMI "
        "-ClassName WmiMonitorBrightnessMethods | Select-Object -First 1; "
        "if ($null -eq $m) { exit 2 }; "
        f"Invoke-CimMethod -InputObject $m -MethodName WmiSetBrightness "
        f"-Arguments @{{Timeout=1; Brightness=[byte]{requested}}} | Out-Null"
    )

    result = _run_process(
        [
            "powershell",
            "-NoProfile",
            "-NonInteractive",
            "-Command",
            script,
        ],
        timeout=10,
    )

    if result is not None and result.returncode == 0:
        time.sleep(0.30)
        actual = _get_brightness_wmi()

        if actual is not None and abs(actual - requested) <= 5:
            return {
                "ok": True,
                "value": actual,
                "error": None,
            }

    fallback = _set_quick_slider(
        "brightness",
        requested,
        tolerance=5,
    )

    return {
        "ok": bool(fallback.get("ok")),
        "value": fallback.get("value"),
        "error": fallback.get("error"),
    }


def change_brightness(delta):
    current = get_brightness()
    if current is None:
        return {
            "ok": False,
            "value": None,
            "error": "current_brightness_unavailable",
        }

    target = max(
        0,
        min(100, current + int(delta))
    )

    return set_brightness(target)
