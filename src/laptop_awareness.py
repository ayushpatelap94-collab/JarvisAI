"""Jarvis V16.0 - laptop awareness aggregator.

This module does not invent live state.  It reports only information obtained
from deterministic local sources: Jarvis indexes, Windows app discovery,
running processes, visible windows and mounted drives.
"""

from __future__ import annotations

import os
import sqlite3
import time
from pathlib import Path
from typing import Dict, List

import psutil

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)

from .app_intelligence import (
    ensure_app_inventory,
    get_app_inventory_status,
    refresh_app_inventory_async,
)
from .content_intelligence import get_content_stats
from .system_intelligence import get_system_snapshot
from .phone_bridge import phone_bridge_status

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FILE_INDEX_DB = Path(
    os.environ.get(
        "JARVIS_FILE_INDEX_DB",
        str(PROJECT_ROOT / "data" / "file_index.sqlite3"),
    )
)


def _file_index_count() -> int:
    if not FILE_INDEX_DB.exists():
        return 0
    try:
        conn = sqlite3.connect(str(FILE_INDEX_DB), timeout=5)
        count = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
        conn.close()
        return count
    except Exception:
        return 0


def _visible_windows() -> List[Dict[str, object]]:
    """Use the same canonical window inventory as the unified resolver."""
    try:
        from .window_control import get_visible_windows
        return list(get_visible_windows() or [])
    except Exception:
        return []


def _drive_snapshot() -> List[Dict[str, object]]:
    drives = []
    seen = set()
    try:
        partitions = psutil.disk_partitions(all=False)
    except Exception:
        partitions = []

    for part in partitions:
        mount = str(part.mountpoint or part.device or "").strip()
        if not mount or mount.lower() in seen:
            continue
        seen.add(mount.lower())
        try:
            usage = psutil.disk_usage(mount)
            drives.append(
                {
                    "mount": mount,
                    "fstype": str(part.fstype or ""),
                    "total_gb": round(usage.total / (1024 ** 3), 1),
                    "free_gb": round(usage.free / (1024 ** 3), 1),
                }
            )
        except Exception:
            drives.append({"mount": mount, "fstype": str(part.fstype or "")})
    return drives


def get_awareness_snapshot(refresh_apps: bool = False) -> Dict[str, object]:
    if refresh_apps:
        try:
            ensure_app_inventory(background=False)
        except Exception:
            logger.exception("Could not synchronously refresh app awareness")
    else:
        try:
            ensure_app_inventory(background=True)
        except Exception:
            pass

    app_status = get_app_inventory_status()
    content_status = get_content_stats()

    try:
        process_count = len(psutil.pids())
    except Exception:
        process_count = 0

    windows = _visible_windows()
    drives = _drive_snapshot()
    try:
        system = get_system_snapshot(max_age_seconds=5.0)
    except Exception:
        system = {}
    try:
        phones = phone_bridge_status()
    except Exception:
        phones = {}

    return {
        "timestamp": time.time(),
        "project_root": str(PROJECT_ROOT),
        "file_index_entries": _file_index_count(),
        "app_entities": int(app_status.get("count") or 0),
        "launchable_apps": int(app_status.get("launchable") or 0),
        "app_refresh_running": bool(app_status.get("running")),
        "running_processes": process_count,
        "visible_windows": len(windows),
        "content_documents": int(content_status.get("searchable") or 0),
        "content_index_running": bool(content_status.get("running")),
        "cpu_percent": (system.get("cpu") or {}).get("percent"),
        "ram_percent": (system.get("memory") or {}).get("percent"),
        "phones_connected": int(phones.get("connected") or 0),
        "phones_paired": int(phones.get("paired") or 0),
        "drives": drives,
    }


def format_awareness_status(refresh_apps: bool = False) -> str:
    snap = get_awareness_snapshot(refresh_apps=refresh_apps)
    drive_names = ", ".join(str(item.get("mount")) for item in snap["drives"]) or "none detected"
    return (
        "Laptop awareness: "
        f"{snap['file_index_entries']} indexed file/folder targets, "
        f"{snap['app_entities']} app entities ({snap['launchable_apps']} launchable), "
        f"{snap['running_processes']} running processes, "
        f"{snap['visible_windows']} visible windows, and "
        f"{snap['content_documents']} searchable content documents, "
        f"and {snap['phones_connected']} connected phone(s) out of {snap['phones_paired']} paired. "
        f"Detected drives: {drive_names}."
    )


def refresh_laptop_awareness() -> str:
    """Refresh fast-changing discovery without launching a full content crawl."""
    result = refresh_app_inventory_async()
    return (
        f"{result} File and content indexes remain separate so a refresh does not "
        "silently start a heavy disk-content scan."
    )
