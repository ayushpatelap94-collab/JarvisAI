from __future__ import annotations
import ast
import ctypes, os, re, subprocess, time, webbrowser
import importlib
import inspect
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional
from pydantic import BaseModel, Field
from ..explorer_context import get_explorer_snapshot, visible_windows
from ..file_actions import open_path
from ..action_memory import GLOBAL_ACTION_MEMORY
from ..scoped_query import name_score, resolve_scoped
from ..target_resolver import open_target, resolve_target
from ..security_guard import (
    authorize_tool_action,
    is_allowed_creation_path,
    redact_tool_output,
)
from ..config_loader import load_app_aliases, load_security_policy

class ToolCallStep(BaseModel):
    tool: str = Field(...)
    args: Dict[str, Any] = Field(default_factory=dict)


def tool_window_control(action: str = "maximize", target: str = "") -> str:
    """Legacy string interface. The implementation lives in src/tools/window_tools.py (verified, structured)."""
    from ..tools.window_tools import normalize_action, window_control_impl

    if normalize_action(action) is None:
        return window_control_impl(action, target).message
    decision = authorize_tool_action("window_control", {"action": action, "target": target})
    if decision["decision"] != "allow":
        return _security_decision_message(decision)
    return redact_tool_output(window_control_impl(action, target).message)


def _security_decision_message(decision: Dict[str, str]) -> str:
    policy = load_security_policy()
    if decision["decision"] == "blocked":
        message = (
            policy["blocked_path_message"]
            if decision["action"] == "protected_path_access"
            else policy["blocked_action_message"]
        )
        return str(message)
    return str(policy["confirmation_message_template"]).format(action=decision["action"])


def execute_legacy_tool(name: str, args: Dict[str, Any]) -> str:
    fn = TOOLS.get(name)
    if fn is None:
        raise KeyError(f"Unknown legacy tool: {name}")
    decision = authorize_tool_action(name, args)
    if decision["decision"] != "allow":
        return _security_decision_message(decision)
    return redact_tool_output(fn(**args))

def tool_open_item(target: str, parent: str = "", expected_type: str = "any") -> str:
    t = (target or "").strip()
    if not t:
        return "Open karne ke liye target ka naam batao."
    tl = t.lower()
    drive_terms = "|".join(
        re.escape(str(term))
        for term in load_app_aliases()["drive_target_terms"]
    )
    dm = re.search(
        rf"\b(?:{drive_terms})\s*([a-z])\b|^([a-z]):?$",
        tl,
    )
    if dm:
        letter = (dm.group(1) or dm.group(2)).upper()
        dp = f"{letter}:\\"
        if os.path.exists(dp):
            GLOBAL_ACTION_MEMORY.set("opened_folder", [dp])
            return open_path(dp).message
    snap = get_explorer_snapshot()
    if snap.ok and snap.items:
        best_it, best_sc = None, 0.0
        for it in snap.items:
            sc = name_score(t, it["name"])
            if sc > best_sc:
                best_sc, best_it = sc, it
        if best_it and best_sc >= 72.0:
            p = best_it["path"]
            GLOBAL_ACTION_MEMORY.set("opened_folder" if best_it["is_dir"] else "opened_file", [p])
            return open_path(p).message
    return open_target(t, expected_type=expected_type if expected_type in ("file", "folder", "app") else "any") or f"Could not find {t}."

def tool_inspect_explorer(question: str = "") -> str:
    snap = get_explorer_snapshot(max_items=100)
    if not snap.ok:
        if str(question or "").strip():
            return tool_search_local_files(question)
        return "No File Explorer window is open. Local folders can be searched with search_local_files."
    folders = [i["name"] for i in snap.items if i["is_dir"]]
    files = [i["name"] for i in snap.items if not i["is_dir"]]
    parts = [f"Abhi File Explorer me '{snap.path or snap.title}' khula hai (Total {len(snap.items)} items)."]
    if folders:
        parts.append(f"Folders ({len(folders)}): " + ", ".join(folders[:20]))
    if files:
        parts.append(f"Files ({len(files)}): " + ", ".join(files[:20]))
    return " | ".join(parts)


def tool_search_local_files(query: str, kind: str = "any", limit: int = 5) -> str:
    """Search local user folders and the current JarvisAI workspace without Explorer."""
    from ..file_manager import find_only

    query = str(query or "").strip()
    natural_query = re.match(
        r"^(?:please\s+)?(?:find|search|locate)\s+"
        r"(?:(?:in|on)\s+)?(?:my\s+)?(?:computer|pc|laptop)\s+(?:for\s+)?(.+)$",
        query,
        flags=re.IGNORECASE,
    )
    if not natural_query:
        natural_query = re.match(
            r"^(?:please\s+)?(?:find|search|locate)\s+(?:my\s+)?"
            r"(?:file|folder)s?\s+(.+)$",
            query,
            flags=re.IGNORECASE,
        )
    if natural_query:
        query = natural_query.group(1).strip()

    requested_kind = str(kind or "").lower()
    normalized_kind = requested_kind if requested_kind in {"file", "folder", "any"} else "any"
    return find_only(query, kind=normalized_kind, limit=limit)


_BLOCKED_EXT = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".lnk", ".msi", ".scr", ".dll", ".reg", ".com"}

def _safe_target(path: str) -> Optional[str]:
    """Return an absolute path only when the configured creation policy permits it."""
    p = os.path.abspath(os.path.expanduser(str(path or "")))
    if not is_allowed_creation_path(p):
        return None
    return p

def tool_create_folder_or_file(path: str, is_folder: bool = True, content: str = "") -> str:
    p = _safe_target(path)
    if not p:
        return "Safety: ye location configured policy ke mutabik allowed nahi hai."
    if is_folder:
        os.makedirs(p, exist_ok=True)
        GLOBAL_ACTION_MEMORY.set("created", [p])
        return f"Folder ready: {p}"
    if os.path.splitext(p.rstrip(". "))[1].lower() in {
        str(extension).lower()
        for extension in load_security_policy()["creation_blocked_extensions"]
    }:
        return "Safety: executable/script file type banana blocked hai."
    if os.path.exists(p):
        return f"Safety: {os.path.basename(p)} pehle se hai, overwrite nahi karunga."
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(content or "")
    GLOBAL_ACTION_MEMORY.set("created", [p])
    return f"File written: {p}"

def tool_open_in_vscode(path: str) -> str:
    p = os.path.abspath(str(path or ""))
    if any(ch in p for ch in '&|<>^%"`\n\r'):
        return "Safety: path me special characters hain, VS Code me nahi khol sakta."
    if not os.path.exists(p):
        return f"Path nahi mila: {p}"
    subprocess.Popen(["cmd.exe", "/c", load_app_aliases()["vscode_cli_command"], p], shell=False)
    return f"Opened {os.path.basename(p)} in VS Code."

TOOLS: Dict[str, Callable[..., str]] = {
    "window_control": tool_window_control,
    "open_item": tool_open_item,
    "inspect_explorer": tool_inspect_explorer,
    "search_local_files": tool_search_local_files,
    "create_folder_or_file": tool_create_folder_or_file,
    "open_in_vscode": tool_open_in_vscode,
}

from .browser_agent import play_on_youtube, open_website_with_health_check
from .skill_evolver import describe_self_architecture
TOOLS["play_on_youtube"] = play_on_youtube
TOOLS["open_website"] = lambda query_or_url="", **kw: open_website_with_health_check(query_or_url)
TOOLS["describe_self"] = lambda **kw: describe_self_architecture()


def _discover_opt_in_tools() -> List[str]:
    """Discover only modules that opt in via a literal JARVIS_TOOL_MODULE = True."""
    src_root = Path(__file__).resolve().parents[1]
    package_root = (__package__ or "src.agent").rsplit(".", 1)[0]
    added = []
    for path in src_root.rglob("*.py"):
        if "__pycache__" in path.parts or path.name == "__init__.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            opted_in = any(
                isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == "JARVIS_TOOL_MODULE" for target in node.targets)
                and ast.literal_eval(node.value) is True
                for node in tree.body
            )
        except (OSError, SyntaxError, ValueError):
            continue
        if not opted_in:
            continue
        relative = path.relative_to(src_root).with_suffix("")
        module_name = ".".join((package_root, *relative.parts))
        try:
            module = importlib.import_module(module_name)
            exports = getattr(module, "JARVIS_TOOLS", {})
            if isinstance(exports, dict):
                for name, fn in exports.items():
                    if isinstance(name, str) and callable(fn) and name not in TOOLS:
                        TOOLS[name] = fn
                        added.append(name)
        except Exception:
            continue
    return added


DYNAMIC_TOOL_NAMES = _discover_opt_in_tools()


def dynamic_tool_schema_lines(exclude=()):
    lines = []
    for name in DYNAMIC_TOOL_NAMES:
        if name in exclude:
            continue
        fn = TOOLS.get(name)
        if not fn:
            continue
        try:
            params = [
                f'{p.name}="{getattr(p.annotation, "__name__", "value")}"'
                for p in inspect.signature(fn).parameters.values()
                if p.kind in (p.POSITIONAL_OR_KEYWORD, p.KEYWORD_ONLY)
            ]
            _doc_lines = (inspect.getdoc(fn) or "").splitlines()
            description = _doc_lines[0] if _doc_lines else ""
            lines.append(f"- {name}({', '.join(params)}) -> {description}")
        except (TypeError, ValueError):
            lines.append(f"- {name}()")
    return lines
