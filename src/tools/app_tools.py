"""open_app as a ToolSpec (Phase 1 / Drop 2.1).

No new resolver: it sits on top of the existing confidence-scored target_resolver and app_intelligence launcher.
What it adds:
  * known apps from config/app_catalog.json open without any inventory (replaces the hard-coded per-app blocks)
  * apps only (files/folders named like the app, e.g. a "core" folder, can no longer make "vs code" ambiguous)
  * an already running window is focused instead of launching a second copy
  * the launch is VERIFIED: a new window of that app must appear, otherwise the result is UNVERIFIED
  * ambiguity is returned as NEEDS_CONFIRMATION (never guessed)
"""
from __future__ import annotations

import logging
import os
import re
import subprocess
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Set

from pydantic import BaseModel, Field

from ..core.results import Evidence, ToolResult
from ..core.tool_spec import PrivacyClass, RiskTier, tool
from . import window_tools as _wt   # module reference, so tests/eval can patch window_tools._user32

logger = logging.getLogger(__name__)

TOOL_NAME = "open_app"
LAUNCH_VERIFY_SECONDS = 6.0


def _verify_seconds() -> float:
    return LAUNCH_VERIFY_SECONDS


# ---- thin seams over the existing modules (patched by tests / eval) ----
def _resolve_window(name: str) -> Dict[str, Any]:
    from ..target_resolver import resolve_target
    return resolve_target(name, expected_type="window", action="focus")


def _resolve_app(name: str) -> Dict[str, Any]:
    from ..target_resolver import resolve_target
    return resolve_target(name, expected_type="app", action="open")


def _launch(payload: Dict[str, Any]):
    from ..app_intelligence import launch_app_candidate
    return launch_app_candidate(payload)


def _visible_windows() -> List[Dict[str, Any]]:
    from ..explorer_context import visible_windows
    return visible_windows(limit=40, with_exe=True)


def _ambiguity_text(result: Dict[str, Any]) -> str:
    from ..target_resolver import _ambiguity_message
    return _ambiguity_message(result)


# ---- verification helpers ----
def _compact(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(text or "").lower())


def _new_window_matches(before: Set[int], display: str, path_text: str) -> bool:
    """True if a window that did not exist before the launch looks like it belongs to this app."""
    name_c = _compact(display)
    stem_c = _compact(PureWindowsPath(path_text).stem) if path_text else ""
    tokens = [t for t in re.findall(r"[a-z0-9]{3,}", str(display or "").lower())]
    for w in _visible_windows():
        try:
            if int(w.get("hwnd")) in before:
                continue
        except (TypeError, ValueError):
            logger.debug("window without a usable hwnd skipped: %r", w)
            continue
        exe_c = _compact(PureWindowsPath(str(w.get("exe") or "")).stem or w.get("exe"))
        hay = f"{w.get('title', '')} {w.get('exe', '')} {w.get('class', '')}".lower()
        hay_c = _compact(hay)
        if name_c and name_c in hay_c:
            return True
        if stem_c and stem_c in exe_c:
            return True
        if tokens and all(t in hay for t in tokens):
            return True
    return False


# ---- catalog seams (config/app_catalog.json) ----
def _catalog_find(name: str):
    from ..core.app_catalog import find_app
    return find_app(name)


def _window_matches(entry, window) -> bool:
    from ..core.app_catalog import window_matches
    return window_matches(entry, window)


def _launch_catalog(spec) -> bool:
    """Run a catalog launch spec. The command comes from the config file only, never from the user's words."""
    try:
        if spec.type == "exec":
            subprocess.Popen(list(spec.args))
        elif spec.type == "shell":
            subprocess.Popen(spec.command, shell=True)
        else:
            os.startfile(spec.uri)
        return True
    except Exception:
        logger.exception("catalog launch failed (%s)", getattr(spec, "type", "?"))
        return False


def _hwnd(window) -> int:
    try:
        return int(window.get("hwnd"))
    except (TypeError, ValueError, AttributeError):
        return 0


def _open_catalog_entry(entry) -> ToolResult:
    base = {"tool": TOOL_NAME}
    windows = _visible_windows()
    if entry.reuse_window:
        for w in windows:
            if _hwnd(w) and _window_matches(entry, w):
                title = str(w.get("title") or entry.name)
                ok = _wt._force_foreground(_wt._user32(), _hwnd(w))
                return ToolResult.from_evidence(
                    f"Switched to {title}.", _wt.FOCUS_BLOCKED.format(title=title),
                    [Evidence(kind="foreground_window", detail=title, ok=ok)],
                    observation={"app": entry.name, "hwnd": _hwnd(w), "already_running": True, "source": "catalog"},
                    side_effects=[f"window.focus:{title}"], **base)
    before = {_hwnd(w) for w in windows if _hwnd(w)}
    if not _launch_catalog(entry.launch):
        return ToolResult.failed(f"{entry.name} launch nahi ho paaya.", code="launch_failed",
                                 observation={"app": entry.name, "source": "catalog"}, **base)
    appeared = _wt._wait_for(
        lambda: any(_hwnd(w) and _hwnd(w) not in before and _window_matches(entry, w) for w in _visible_windows()),
        timeout=_verify_seconds(), interval=0.25)
    return ToolResult.from_evidence(
        f"Opening {entry.name}.",
        f"{entry.name} launch ki, par uski window abhi dikhi nahi (app slow ho sakta hai).",
        [Evidence(kind="app_window", detail=entry.name, ok=appeared)],
        observation={"app": entry.name, "already_running": False, "source": "catalog"},
        side_effects=[f"app.launch:{entry.name}"], **base)


def open_app_impl(name: str) -> ToolResult:
    q = str(name or "").strip()
    base = {"tool": TOOL_NAME}
    if not q:
        return ToolResult.failed("App ka naam batao.", code="empty_name", **base)

    # 0) known apps from config/app_catalog.json (no inventory needed, nothing guessed)
    entry = _catalog_find(q)
    if entry is not None:
        return _open_catalog_entry(entry)

    # 1) already running -> focus it (no second copy)
    win = _resolve_window(q)
    cand = win.get("candidate") if win.get("status") == "ok" else None
    if cand and cand.get("type") == "window":
        payload = dict(cand.get("payload") or {})
        hwnd, title = int(payload.get("hwnd") or 0), str(cand.get("name") or q)
        if hwnd:
            ok = _wt._force_foreground(_wt._user32(), hwnd)
            return ToolResult.from_evidence(
                f"Switched to {title}.", _wt.FOCUS_BLOCKED.format(title=title),
                [Evidence(kind="foreground_window", detail=title, ok=ok)],
                observation={"hwnd": hwnd, "title": title, "already_running": True},
                side_effects=[f"window.focus:{title}"], **base)

    # 2) installed app
    res = _resolve_app(q)
    status = res.get("status")
    candidates = list(res.get("candidates") or [])
    if status in ("ambiguous", "uncertain"):
        return ToolResult.needs_confirmation(
            _ambiguity_text(res), code="ambiguous",
            observation={"candidates": [{"name": c.get("name"), "type": c.get("type"), "score": c.get("score")}
                                        for c in candidates[:4]]}, **base)
    app = res.get("candidate") if status == "ok" else None
    if not app or app.get("type") != "app":
        return ToolResult.failed(f"{q} naam ka koi app nahi mila.", code="not_found", **base)

    display = str(app.get("name") or q)
    payload = dict(app.get("payload") or {})
    before = set()
    for w in _visible_windows():
        try:
            before.add(int(w.get("hwnd")))
        except (TypeError, ValueError):
            logger.debug("window without a usable hwnd ignored in snapshot: %r", w)
    if not _launch(payload):
        return ToolResult.failed(f"{display} launch nahi ho paaya.", code="launch_failed",
                                 observation={"app": display}, **base)
    appeared = _wt._wait_for(lambda: _new_window_matches(before, display, str(app.get("path") or payload.get("path") or "")),
                         timeout=_verify_seconds(), interval=0.25)
    return ToolResult.from_evidence(
        f"Opening {display}.",
        f"{display} launch ki, par uski window abhi dikhi nahi (app slow ho sakta hai).",
        [Evidence(kind="app_window", detail=display, ok=appeared)],
        observation={"app": display, "already_running": False},
        side_effects=[f"app.launch:{display}"], **base)


class OpenAppParams(BaseModel):
    name: str = Field(..., description="app name, e.g. vs code, notepad, chrome")


tool(
    name=TOOL_NAME,
    description="Open an installed app by name (or focus it if already running). The result is verified.",
    params=OpenAppParams,
    risk=RiskTier.T1,
    privacy=PrivacyClass.INTERNAL,
    verification="self",
    timeout_s=15.0,
    roles=("os", "app"),
)(open_app_impl)
