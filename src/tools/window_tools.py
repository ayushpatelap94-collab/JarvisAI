"""window_control as a ToolSpec (Phase 1 / S2).

Behavior is the same as the old agent/tool_registry.tool_window_control (same messages on success), but every
action now OBSERVES the resulting window state and returns a structured ToolResult:
  focus / restore / maximize -> foreground window check (maximize also checks IsZoomed)
  minimize                   -> IsIconic
  close                      -> window really gone

NOTE: src/window_control.py already contains a richer implementation (ambiguity handling, several focus
strategies). Consolidating onto it is planned for a later drop; the ToolSpec below stays the same when that
happens, only the implementation behind it changes.
"""
from __future__ import annotations

import ctypes
import logging
import re
import time
from typing import Any, Dict, Literal, Optional, Tuple

from pydantic import BaseModel, Field, field_validator

from ..core.results import Evidence, ToolResult, UndoAction
from ..core.tool_spec import PrivacyClass, RiskTier, tool
from ..config_loader import load_app_aliases, load_window_aliases

logger = logging.getLogger(__name__)

TOOL_NAME = "window_control"
_CANONICAL_ACTIONS = ("focus", "minimize", "maximize", "restore", "close")

_USER32 = None


def _user32():
    """Lazy so this module imports on any OS; tests replace it with a fake."""
    global _USER32
    if _USER32 is None:
        import ctypes.wintypes as wt
        _u = ctypes.WinDLL("user32", use_last_error=True)
        _u.ShowWindow.argtypes = [wt.HWND, ctypes.c_int]
        _u.ShowWindow.restype = wt.BOOL
        _u.SetForegroundWindow.argtypes = [wt.HWND]
        _u.SetForegroundWindow.restype = wt.BOOL
        for _name in ("IsIconic", "IsZoomed", "IsWindow", "IsWindowVisible"):
            _fn = getattr(_u, _name)
            _fn.argtypes = [wt.HWND]
            _fn.restype = wt.BOOL
        _u.GetForegroundWindow.argtypes = []
        _u.GetForegroundWindow.restype = ctypes.c_size_t
        _u.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
        _u.PostMessageW.restype = wt.BOOL
        _u.keybd_event.argtypes = [wt.BYTE, wt.BYTE, wt.DWORD, ctypes.c_size_t]
        _u.keybd_event.restype = None
        _USER32 = _u
    return _USER32


def load_aliases() -> Dict[str, Tuple[str, ...]]:
    data: Dict[str, Tuple[str, ...]] = {}
    try:
        for alias, values in load_window_aliases().items():
            if isinstance(values, (list, tuple)):
                data[str(alias).lower()] = tuple(str(value).lower() for value in values)
        configured = load_app_aliases().get("app_aliases", {})
        for canonical, values in configured.items():
            if not isinstance(values, (list, tuple)):
                continue
            equivalents = tuple(dict.fromkeys((str(canonical).lower(), *(str(v).lower() for v in values))))
            data[str(canonical).lower()] = equivalents
            for alias in values:
                data[str(alias).lower()] = equivalents
    except Exception:
        logger.exception("Configured window aliases could not be loaded")
    return data


def normalize_action(action: Any) -> Optional[str]:
    act = str(action or "").strip().lower()
    aliases = load_app_aliases().get("window_action_aliases", {})
    act = next(
        (canonical for canonical, values in aliases.items() if act in {str(value).lower() for value in values}),
        act,
    )
    return act if act in load_app_aliases().get("window_actions", []) else None


def _find_window(target_name: str = "") -> Optional[Dict[str, Any]]:
    """Find an open top-level window by name/alias; empty target means the foreground window."""
    from ..explorer_context import visible_windows

    q = str(target_name or "").strip()
    wins = visible_windows(
        limit=int(load_app_aliases()["window_discovery_limit"]),
        with_exe=True,
    )
    ignored_titles = [
        re.compile(pattern)
        for pattern in load_app_aliases().get("ignored_window_title_patterns", [])
    ]
    ignored_processes = [
        re.compile(pattern)
        for pattern in load_app_aliases().get("ignored_process_patterns", [])
    ]
    user_wins = [
        window
        for window in wins
        if not any(pattern.search(str(window.get("title") or "")) for pattern in ignored_titles)
        and not any(pattern.search(str(window.get("exe") or "")) for pattern in ignored_processes)
    ] or wins
    if not q:
        return next((window for window in user_wins if window.get("foreground")), user_wins[0] if user_wins else None)

    from ..target_resolver import resolve_target
    result = resolve_target(q, expected_type="window", action="focus")
    if result.get("status") != "ok":
        return None
    candidate = dict(result.get("candidate") or {})
    payload = dict(candidate.get("payload") or {})
    if not payload.get("hwnd"):
        return None
    return {
        "hwnd": payload["hwnd"],
        "title": candidate.get("name") or payload.get("title") or q,
        "exe": payload.get("exe") or "",
        "pid": payload.get("pid") or 0,
    }


_find_matching_window = _find_window   # old name, kept for any outside import


def _wait_for(predicate, timeout: Optional[float] = None, interval: Optional[float] = None) -> bool:
    config = load_app_aliases()
    timeout = float(timeout if timeout is not None else config["window_wait_timeout_sec"])
    interval = float(interval if interval is not None else config["window_wait_interval_sec"])
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            if predicate():
                return True
        except Exception:
            logger.debug("wait predicate raised; retrying", exc_info=True)
        time.sleep(interval)
    try:
        return bool(predicate())
    except Exception:
        logger.debug("final wait predicate raised", exc_info=True)
        return False


def _force_foreground(u, hwnd: int) -> bool:
    """Bring a window to front. Windows blocks background processes from stealing focus; a synthetic ALT
    key press lifts that lock. Returns whether the window really is the foreground window afterwards."""
    try:
        u.ShowWindow(hwnd, 9 if u.IsIconic(hwnd) else 5)
        if int(u.GetForegroundWindow() or 0) == hwnd:
            return True
        u.keybd_event(0x12, 0, 0, 0)
        u.SetForegroundWindow(hwnd)
        u.keybd_event(0x12, 0, 2, 0)
        time.sleep(float(load_app_aliases()["window_foreground_delay_sec"]))
        return int(u.GetForegroundWindow() or 0) == hwnd
    except Exception:
        logger.exception("focus attempt failed for hwnd=%s", hwnd)
        return False


def _undo_restore(title: str) -> UndoAction:
    return UndoAction(description="Window wapas restore karo", tool=TOOL_NAME, args={"action": "restore", "target": title})


FOCUS_BLOCKED = "{title} window mili, par Windows ne usse front me aane nahi diya (focus blocked)."


def window_control_impl(action: str = "maximize", target: str = "") -> ToolResult:
    act = normalize_action(action)
    if act is None:
        return ToolResult.failed(f"Unknown window action: {str(action or '').strip().lower()}",
                                 tool=TOOL_NAME, code="unknown_action")
    w = _find_window(target)
    if not w:
        return ToolResult.failed(f"Koi matching open window nahi mili ({target or 'active'}).",
                                 tool=TOOL_NAME, code="no_window")
    hwnd, title = int(w["hwnd"]), str(w["title"])
    u = _user32()
    obs = {"hwnd": hwnd, "title": title, "action": act}
    base = {"tool": TOOL_NAME, "observation": obs}

    if act in ("focus", "restore", "maximize"):
        if act == "maximize":
            u.ShowWindow(hwnd, 3)
        elif act == "restore":
            u.ShowWindow(hwnd, 9)  # SW_RESTORE
        fg_ok = _force_foreground(u, hwnd)
        evidence = [Evidence(kind="foreground_window", detail=title, ok=fg_ok)]
        verb = {"focus": "Switched to", "restore": "Restored", "maximize": "Maximized"}[act]
        if act == "maximize" and fg_ok:
            zoomed = _wait_for(lambda: bool(u.IsZoomed(hwnd)))
            evidence.append(Evidence(kind="window_maximized", detail=title, ok=zoomed))
            bad_msg = f"Maximize request bheji, par {title} maximize nahi hua (confirm nahi hua)."
        else:
            bad_msg = FOCUS_BLOCKED.format(title=title)
        undo = _undo_restore(title) if act == "maximize" else None
        return ToolResult.from_evidence(f"{verb} {title}.", bad_msg, evidence,
                                        side_effects=[f"window.{act}:{title}"], undo=undo, **base)

    if act == "minimize":
        u.ShowWindow(hwnd, 6)
        iconic = _wait_for(lambda: bool(u.IsIconic(hwnd)))
        return ToolResult.from_evidence(
            f"Minimized {title}.", f"Minimize request bheji, par {title} minimize nahi hua (confirm nahi hua).",
            [Evidence(kind="window_minimized", detail=title, ok=iconic)],
            side_effects=[f"window.minimize:{title}"], undo=_undo_restore(title), **base)

    # close
    u.PostMessageW(hwnd, 0x0010, 0, 0)
    gone = _wait_for(
        lambda: not (u.IsWindow(hwnd) and u.IsWindowVisible(hwnd)),
        timeout=float(load_app_aliases()["window_close_wait_timeout_sec"]),
    )
    return ToolResult.from_evidence(
        f"Closed {title}.", f"Close request bheji, par {title} abhi bhi khuli hai (shayad save prompt hai).",
        [Evidence(kind="window_closed", detail=title, ok=gone)],
        side_effects=[f"window.close:{title}"], **base)


class WindowControlParams(BaseModel):
    action: Literal["focus", "minimize", "maximize", "restore", "close"] = Field(
        "maximize", description="window action")
    target: str = Field("", description="window name, or empty for the active window")

    @field_validator("action", mode="before")
    @classmethod
    def _canonical_action(cls, v):
        act = str(v or "maximize").strip().lower()
        aliases = load_app_aliases().get("window_action_aliases", {})
        return next(
            (
                canonical
                for canonical, values in aliases.items()
                if act in {str(value).lower() for value in values}
            ),
            act,
        )


tool(
    name=TOOL_NAME,
    description="Focus, minimize, maximize, restore or close an already open window (result is verified).",
    params=WindowControlParams,
    risk=RiskTier.T1,
    privacy=PrivacyClass.INTERNAL,
    verification="self",
    roles=("os", "window"),
)(window_control_impl)
