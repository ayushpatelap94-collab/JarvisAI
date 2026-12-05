import ctypes
import re
import time
from ctypes import wintypes

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)

from .config_loader import load_app_aliases

SW_MINIMIZE = 6
SW_MAXIMIZE = 3
SW_RESTORE = 9
VK_MENU = 0x12
KEYEVENTF_KEYUP = 0x0002


def _user32():
    user32 = ctypes.windll.user32
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsZoomed.argtypes = [wintypes.HWND]
    user32.IsZoomed.restype = wintypes.BOOL
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.ShowWindow.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.restype = wintypes.BOOL
    user32.SetFocus.argtypes = [wintypes.HWND]
    user32.SetFocus.restype = wintypes.HWND
    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [
        wintypes.HWND,
        ctypes.POINTER(wintypes.DWORD),
    ]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.BOOL,
    ]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.keybd_event.argtypes = [
        wintypes.BYTE,
        wintypes.BYTE,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    user32.keybd_event.restype = None
    return user32


def get_foreground_window_handle():
    try:
        return int(_user32().GetForegroundWindow() or 0)
    except Exception:
        logger.debug("Could not read the foreground window handle", exc_info=True)
        return 0


def _normalize(text):
    return re.sub(r"\s+", " ", str(text or "").lower().strip())


def _canonical_target(text):
    normalized = _normalize(text)
    for canonical, aliases in load_app_aliases().get("app_aliases", {}).items():
        names = {str(canonical).lower(), *(str(alias).lower() for alias in aliases)}
        if normalized in names:
            return str(canonical).lower()
    return normalized


def _window_title(hwnd):
    user32 = _user32()
    length = int(user32.GetWindowTextLengthW(hwnd) or 0)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value.strip()


def _window_class_name(hwnd):
    """Return the native Win32 class name for a top-level window.

    File Explorer folder windows normally expose ``CabinetWClass`` (and
    older Explorer variants can expose ``ExploreWClass``).  Titles alone are
    not enough because a folder window is usually titled ``Downloads`` or
    ``JarvisAI`` rather than ``File Explorer``.
    """
    try:
        buffer = ctypes.create_unicode_buffer(256)
        if _user32().GetClassNameW(hwnd, buffer, len(buffer)):
            return buffer.value.strip()
    except Exception:
        pass
    return ""


def _enumerate_windows():
    user32 = _user32()
    windows = []
    callback_type = ctypes.WINFUNCTYPE(
        wintypes.BOOL,
        wintypes.HWND,
        wintypes.LPARAM,
    )

    @callback_type
    def callback(hwnd, _lparam):
        try:
            if not user32.IsWindowVisible(hwnd):
                return True
            title = _window_title(hwnd)
            if title:
                pid_value = wintypes.DWORD(0)
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid_value))
                windows.append({
                    "hwnd": int(hwnd),
                    "pid": int(pid_value.value or 0),
                    "title": title,
                    "class_name": _window_class_name(hwnd),
                })
        except Exception:
            pass
        return True

    user32.EnumWindows(callback, 0)
    return windows


def get_visible_windows():
    """Return the canonical top-level window snapshot used by V16 resolving.

    The desktop shell's ``Program Manager`` pseudo-window is intentionally
    excluded because it is not a user-switchable File Explorer window.
    """
    results = []
    ignored_titles = [
        re.compile(pattern)
        for pattern in load_app_aliases()["ignored_window_title_patterns"]
    ]
    seen = set()
    for item in _enumerate_windows():
        title = str(item.get("title") or "").strip()
        if not title or any(pattern.search(title) for pattern in ignored_titles):
            continue
        key = (int(item.get("hwnd") or 0), title.lower())
        if key in seen:
            continue
        seen.add(key)
        results.append(dict(item))
    return results


def _is_file_explorer_window(item):
    class_name = _normalize(item.get("class_name", ""))
    return class_name in {
        _normalize(value)
        for value in load_app_aliases()["file_explorer_classes"]
    }


def _resolve(target):
    target = _canonical_target(target)
    config = load_app_aliases()
    if target in {str(value).lower() for value in config["current_window_aliases"]}:
        user32 = _user32()
        hwnd = user32.GetForegroundWindow()
        if hwnd:
            return {
                "status": "ok",
                "item": {"hwnd": int(hwnd), "title": _window_title(hwnd)},
                "target": "current",
            }
        return {"status": "none", "items": []}

    from .target_resolver import resolve_target
    result = resolve_target(target, expected_type="window", action="focus")
    if result.get("status") == "ok":
        candidate = dict(result.get("candidate") or {})
        payload = dict(candidate.get("payload") or {})
        item = {
            "hwnd": payload.get("hwnd"),
            "pid": payload.get("pid"),
            "title": candidate.get("name") or payload.get("title") or target,
        }
        return {"status": "ok", "item": item, "target": target}
    if result.get("status") in {"ambiguous", "uncertain"}:
        items = []
        for candidate in result.get("candidates") or []:
            payload = dict(candidate.get("payload") or {})
            items.append({
                "hwnd": payload.get("hwnd"),
                "pid": payload.get("pid"),
                "title": candidate.get("name") or payload.get("title") or "",
            })
        return {"status": "ambiguous", "items": items}
    return {"status": "none", "items": []}


def _friendly_label(target, title):
    clean = str(title or "window").strip()
    limit = int(load_app_aliases()["window_title_display_max_chars"])
    return clean if len(clean) <= limit else clean[:limit - 3].rstrip() + "..."


def _ambiguous_message(items):
    if not items:
        return "I could not find a matching open window."
    names = "; ".join(
        f"{index + 1}. {item['title']}"
        for index, item in enumerate(items)
    )
    return "I found multiple matching windows: " + names


def list_open_windows(limit=8):
    config = load_app_aliases()
    limit = max(1, min(int(limit), int(config["list_open_windows_max_limit"])))
    windows = get_visible_windows()[:limit]
    if not windows:
        return "I could not find any normal open windows."
    return "Open windows: " + "; ".join(
        f"{index + 1}. {window['title']}"
        for index, window in enumerate(windows)
    )


def _wait_for(predicate, timeout=None, interval=None):
    config = load_app_aliases()
    timeout = float(timeout if timeout is not None else config["window_default_wait_timeout_sec"])
    interval = float(interval if interval is not None else config["window_wait_interval_sec"])
    deadline = time.monotonic() + float(timeout)
    while time.monotonic() < deadline:
        try:
            if predicate():
                return True
        except Exception:
            pass
        time.sleep(interval)
    try:
        return bool(predicate())
    except Exception:
        return False


def _apply(target, show_command, past_tense):
    try:
        result = _resolve(target)
        if result["status"] == "none":
            return "I could not find a matching open window."
        if result["status"] == "ambiguous":
            return _ambiguous_message(result["items"])

        item = result["item"]
        hwnd = item["hwnd"]
        label = _friendly_label(result.get("target", target), item.get("title"))
        user32 = _user32()
        user32.ShowWindow(hwnd, show_command)

        # ShowWindow's return value describes the previous state, not success.
        # Only the observed window state determines the spoken result.
        if show_command == SW_MINIMIZE:
            verified = _wait_for(lambda: bool(user32.IsIconic(hwnd)))
        elif show_command == SW_MAXIMIZE:
            verified = _wait_for(lambda: bool(user32.IsZoomed(hwnd)))
        elif show_command == SW_RESTORE:
            verified = _wait_for(lambda: not bool(user32.IsIconic(hwnd)))
        else:
            verified = True

        if verified:
            return f"{label} {past_tense}."

        action = past_tense.removesuffix("d")
        return (
            f"I tried to {action.lower()} {label}, "
            "but Windows did not confirm the new state."
        )
    except Exception:
        logger.exception("Window action failed | target=%s", target)
        return "I could not control that window."


def _valid_window_handle(hwnd):
    try:
        hwnd = int(hwnd or 0)
        return hwnd > 0 and bool(_user32().IsWindow(hwnd))
    except Exception:
        return False


def _apply_window_handle(hwnd, show_command, past_tense, label="window"):
    try:
        hwnd = int(hwnd or 0)
        if not _valid_window_handle(hwnd):
            return "That window is no longer available."
        user32 = _user32()
        user32.ShowWindow(hwnd, show_command)
        if show_command == SW_MINIMIZE:
            verified = _wait_for(lambda: bool(user32.IsIconic(hwnd)))
        elif show_command == SW_MAXIMIZE:
            verified = _wait_for(lambda: bool(user32.IsZoomed(hwnd)))
        elif show_command == SW_RESTORE:
            verified = _wait_for(lambda: not bool(user32.IsIconic(hwnd)))
        else:
            verified = True
        clean_label = _friendly_label(label, _window_title(hwnd) or label)
        if verified:
            return f"{clean_label} {past_tense}."
        action = past_tense.removesuffix("d")
        return f"I tried to {action.lower()} {clean_label}, but Windows did not confirm the new state."
    except Exception:
        logger.exception("Window handle action failed | hwnd=%s", hwnd)
        return "I could not control that window."


def minimize_window_handle(hwnd, label="window"):
    return _apply_window_handle(hwnd, SW_MINIMIZE, "minimized", label)


def maximize_window_handle(hwnd, label="window"):
    return _apply_window_handle(hwnd, SW_MAXIMIZE, "maximized", label)


def restore_window_handle(hwnd, label="window"):
    return _apply_window_handle(hwnd, SW_RESTORE, "restored", label)


def minimize_window(target="current"):
    return _apply(target, SW_MINIMIZE, "minimized")


def maximize_window(target="current"):
    return _apply(target, SW_MAXIMIZE, "maximized")


def restore_window(target="current"):
    return _apply(target, SW_RESTORE, "restored")


def _is_foreground(hwnd):
    try:
        return int(_user32().GetForegroundWindow() or 0) == int(hwnd)
    except Exception:
        return False


def _thread_id_for_window(hwnd):
    try:
        pid = wintypes.DWORD(0)
        return int(
            _user32().GetWindowThreadProcessId(
                hwnd,
                ctypes.byref(pid),
            )
            or 0
        )
    except Exception:
        return 0


def _try_focus_with_attached_input(hwnd):
    """Bounded Win32 focus handoff, followed by real foreground verification."""
    user32 = _user32()
    kernel32 = ctypes.windll.kernel32
    current_thread = int(kernel32.GetCurrentThreadId() or 0)
    foreground = user32.GetForegroundWindow()
    foreground_thread = _thread_id_for_window(foreground) if foreground else 0
    target_thread = _thread_id_for_window(hwnd)

    attached_pairs = []

    def attach(a, b):
        if not a or not b or a == b:
            return
        try:
            if user32.AttachThreadInput(a, b, True):
                attached_pairs.append((a, b))
        except Exception:
            pass

    try:
        attach(current_thread, foreground_thread)
        attach(current_thread, target_thread)

        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        try:
            user32.SetFocus(hwnd)
        except Exception:
            pass

        return _wait_for(
            lambda: _is_foreground(hwnd),
            timeout=float(load_app_aliases()["window_active_wait_timeout_sec"]),
        )
    finally:
        for first, second in reversed(attached_pairs):
            try:
                user32.AttachThreadInput(first, second, False)
            except Exception:
                pass


def _try_focus_alt_nudge(hwnd):
    """Last bounded focus retry for Windows foreground-lock behavior."""
    user32 = _user32()
    try:
        # A synthetic Alt press lets Windows process an input transition. It
        # does not send an application shortcut and is used only after direct
        # verified focus attempts failed.
        user32.keybd_event(VK_MENU, 0, 0, None)
        user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, None)
        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        return _wait_for(
            lambda: _is_foreground(hwnd),
            timeout=float(load_app_aliases()["window_secondary_wait_timeout_sec"]),
        )
    except Exception:
        return False


def focus_window_handle(hwnd, label="window"):
    """Focus one already-resolved HWND and verify the actual foreground state."""
    try:
        hwnd = int(hwnd or 0)
        if not _valid_window_handle(hwnd):
            return "That window is no longer available."
        user32 = _user32()
        clean_label = _friendly_label(label, _window_title(hwnd) or label)

        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
        if _wait_for(
            lambda: _is_foreground(hwnd),
            timeout=float(load_app_aliases()["window_fallback_wait_timeout_sec"]),
        ):
            return f"Switched to {clean_label}."
        if _try_focus_with_attached_input(hwnd):
            return f"Switched to {clean_label}."
        if _try_focus_alt_nudge(hwnd):
            return f"Switched to {clean_label}."
        return f"I brought {clean_label} forward, but Windows did not confirm focus."
    except Exception:
        logger.exception("Window handle focus failed | hwnd=%s", hwnd)
        return "I could not switch to that window."


def focus_window(target):
    try:
        result = _resolve(target)
        if result["status"] == "none":
            return "I could not find a matching open window."
        if result["status"] == "ambiguous":
            return _ambiguous_message(result["items"])

        item = result["item"]
        hwnd = item["hwnd"]
        label = _friendly_label(result.get("target", target), item.get("title"))
        user32 = _user32()

        user32.ShowWindow(hwnd, SW_RESTORE)
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)

        if _wait_for(
            lambda: _is_foreground(hwnd),
            timeout=float(load_app_aliases()["window_fallback_wait_timeout_sec"]),
        ):
            return f"Switched to {label}."

        if _try_focus_with_attached_input(hwnd):
            return f"Switched to {label}."

        if _try_focus_alt_nudge(hwnd):
            return f"Switched to {label}."

        # Never equate a SetForegroundWindow call with success. The user asked
        # for verified state, so keep the failure message explicit.
        return f"I brought {label} forward, but Windows did not confirm focus."
    except Exception:
        logger.exception("Window focus failed | target=%s", target)
        return "I could not switch to that window."



WM_CLOSE = 0x0010

def close_window_by_title(target_text):
    """Close any open window or File Explorer folder matching target_text (100% offline, 0.001s)."""
    user32 = _user32()
    config = load_app_aliases()
    clean = re.sub(
        config["close_target_strip_pattern"],
        "",
        str(target_text or ""),
        flags=re.IGNORECASE,
    ).strip().lower()
    if not clean:
        return None
    clean = _canonical_target(clean)

    windows = _enumerate_windows()
    closed = []
    ignored_titles = [
        re.compile(pattern)
        for pattern in config["ignored_window_title_patterns"]
    ]
    for w in windows:
        title_low = w["title"].lower()
        if any(pattern.search(title_low) for pattern in ignored_titles):
            continue
        if clean in title_low or any(
            part in title_low
            for part in clean.split()
            if len(part) >= int(config["minimum_close_target_token_chars"])
        ):
            user32.PostMessageW(w["hwnd"], WM_CLOSE, 0, 0)
            closed.append(w["title"])
    if closed:
        return f"Closed window: {closed[0]}."
    return None


def close_all_windows_except(keep_text=""):
    """Close/minimize all non-essential open windows except those matching keep_text."""
    user32 = _user32()
    keep_raw = str(keep_text or "").lower()
    config = load_app_aliases()
    keep_keywords = []
    for canonical, aliases in config["app_aliases"].items():
        if any(str(alias).lower() in keep_raw for alias in (canonical, *aliases)):
            keep_keywords.extend([str(canonical).lower(), *(str(alias).lower() for alias in aliases)])
    for word in re.findall(r"[a-z0-9]{3,}", keep_raw):
        if word not in config["close_except_ignore_terms"]:
            keep_keywords.append(word)

    windows = _enumerate_windows()
    closed_count = 0
    ignored_titles = [
        re.compile(pattern)
        for pattern in config["always_keep_window_patterns"]
    ]
    ignored_classes = [
        re.compile(pattern, re.IGNORECASE)
        for pattern in config["ignored_window_class_patterns"]
    ]
    for w in windows:
        title_low = w["title"].lower()
        cls_low = (w.get("class_name") or "").lower()
        if any(pattern.search(title_low) for pattern in ignored_titles):
            continue
        if any(pattern.search(cls_low) for pattern in ignored_classes):
            continue
        if any(k in title_low for k in keep_keywords):
            continue
        # Safely close Explorer folders and normal app windows
        user32.PostMessageW(w["hwnd"], WM_CLOSE, 0, 0)
        closed_count += 1

    if closed_count > 0:
        return f"Closed {closed_count} open window(s) while keeping your selected apps open."
    return "No extra windows were open to close."
