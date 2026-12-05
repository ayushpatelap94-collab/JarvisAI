from __future__ import annotations
from ..config_loader import get_owner_name
from pathlib import Path
import psutil

PROJECT_ROOT = Path(__file__).resolve().parents[2]
from typing import Any, Dict
from ..explorer_context import get_explorer_snapshot, visible_windows
from ..action_memory import GLOBAL_ACTION_MEMORY
from ..security_guard import is_protected_path

def build_live_os_context() -> Dict[str, Any]:
    wins = visible_windows(limit=12, with_exe=True)
    fg_win = next((w for w in wins if w.get("foreground")), wins[0] if wins else None)
    preferred = (GLOBAL_ACTION_MEMORY.get("active_explorer") or [None])[0]
    if preferred and is_protected_path(preferred):
        preferred = None
    snap = get_explorer_snapshot(max_items=60, preferred_path=preferred)
    if snap.ok and snap.path and not is_protected_path(snap.path):
        GLOBAL_ACTION_MEMORY.set("active_explorer", [snap.path], source="context_builder")
    protected_explorer = bool(snap.path and is_protected_path(snap.path))
    explorer_items = [
        item
        for item in (snap.items if snap.ok and not protected_explorer else [])
        if not is_protected_path(item.get("path"))
    ]
    drives = [f"{d.device}" for d in psutil.disk_partitions(all=False) if d.fstype]
    mem = psutil.virtual_memory()
    bat = psutil.sensors_battery()
    return {
        "owner": get_owner_name(),
        "project_root": str(PROJECT_ROOT),
        "foreground_window": {"title": fg_win["title"], "exe": fg_win.get("exe", ""), "hwnd": fg_win["hwnd"]} if fg_win else None,
        "open_windows": [{"title": w["title"], "exe": w.get("exe", ""), "hwnd": w["hwnd"], "foreground": w["foreground"]} for w in wins],
        "explorer": {
            "is_open": bool(snap.ok and not protected_explorer),
            "path": snap.path if not protected_explorer else "",
            "title": snap.title if not protected_explorer else "",
            "selected": snap.selected if not protected_explorer else [],
            "items": [{"name": it["name"], "type": "folder" if it["is_dir"] else "file", "path": it["path"]} for it in explorer_items[:50]],
        },
        "recent_memory": GLOBAL_ACTION_MEMORY.dump(),
        "system": {"drives": drives, "ram_percent": mem.percent, "battery_percent": int(bat.percent) if bat else None},
    }

def format_context_for_prompt(ctx: Dict[str, Any]) -> str:
    lines = [f"OWNER: {ctx['owner']} | DRIVES: {', '.join(ctx['system']['drives'])}"]
    fg = ctx.get("foreground_window")
    if fg:
        lines.append(f"ACTIVE WINDOW: {fg['title']} ({fg['exe']})")
    if ctx.get("open_windows"):
        lines.append("OPEN WINDOWS: " + " | ".join(f"{w['title']} ({w['exe']})" for w in ctx["open_windows"][:8]))
    exp = ctx.get("explorer") or {}
    if exp.get("is_open"):
        lines.append(f"EXPLORER PATH: {exp.get('path') or exp.get('title')}")
        items = exp.get("items") or []
        if items:
            lines.append("EXPLORER ITEMS: " + ", ".join(f"[{i['type']}] {i['name']}" for i in items[:40]))
    return "\n".join(lines)
