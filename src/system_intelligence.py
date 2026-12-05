"""Verified, cached system intelligence for Jarvis V17.

This module is deliberately read-only.  It gathers live state from Windows/
psutil and exposes one shared snapshot for voice, text-console and HUD users.
Expensive probes are cached and refreshed in a background worker so ordinary
commands remain fast.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path

import psutil

from .performance_metrics import measure

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

_LOCK = threading.RLock()
_STOP = threading.Event()
_THREAD = None
_SNAPSHOT: dict = {}
_LAST_NET = None
_LAST_NET_TS = None
_LAST_GPU = None
_LAST_GPU_TS = 0.0
_REFRESH_SECONDS = 2.5
_GPU_TTL_SECONDS = 8.0
_RADIO_TTL_SECONDS = 15.0
_LAST_RADIOS = None
_LAST_RADIOS_TS = 0.0


def _bytes(value: float | int) -> str:
    size = float(value or 0)
    units = ("B", "KB", "MB", "GB", "TB")
    index = 0
    while size >= 1024.0 and index < len(units) - 1:
        size /= 1024.0
        index += 1
    return f"{size:.1f} {units[index]}"


def _safe_radio_snapshot() -> dict:
    global _LAST_RADIOS, _LAST_RADIOS_TS
    now = time.monotonic()
    if _LAST_RADIOS is not None and now - _LAST_RADIOS_TS < _RADIO_TTL_SECONDS:
        return dict(_LAST_RADIOS)

    result = {"wifi": "UNKNOWN", "bluetooth": "UNKNOWN"}
    if os.name == "nt":
        try:
            from .direct_radio_control import get_wifi_state
            state = get_wifi_state()
            if state.get("ok"):
                result["wifi"] = "ON" if state.get("state") else "OFF"
        except Exception:
            logger.debug("Wi-Fi status probe failed", exc_info=True)
        try:
            from .direct_radio_control import get_bluetooth_state
            state = get_bluetooth_state()
            if state.get("ok"):
                result["bluetooth"] = "ON" if state.get("state") else "OFF"
        except Exception:
            logger.debug("Bluetooth status probe failed", exc_info=True)

    _LAST_RADIOS = dict(result)
    _LAST_RADIOS_TS = now
    return result


def _gpu_snapshot() -> dict:
    global _LAST_GPU, _LAST_GPU_TS
    now = time.monotonic()
    if _LAST_GPU is not None and now - _LAST_GPU_TS < _GPU_TTL_SECONDS:
        return dict(_LAST_GPU)

    data = {"available": False, "name": None, "utilization_percent": None, "memory_used_mb": None, "memory_total_mb": None}
    command = [
        "nvidia-smi",
        "--query-gpu=name,utilization.gpu,memory.used,memory.total",
        "--format=csv,noheader,nounits",
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=1.5,
            creationflags=(getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0),
        )
        if completed.returncode == 0 and completed.stdout.strip():
            line = completed.stdout.strip().splitlines()[0]
            parts = [part.strip() for part in line.split(",")]
            if len(parts) >= 4:
                data = {
                    "available": True,
                    "name": parts[0],
                    "utilization_percent": float(parts[1]),
                    "memory_used_mb": float(parts[2]),
                    "memory_total_mb": float(parts[3]),
                }
    except Exception:
        pass

    _LAST_GPU = dict(data)
    _LAST_GPU_TS = now
    return data


def _storage_snapshot() -> list[dict]:
    targets = []
    if os.name == "nt":
        for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
            root = f"{letter}:\\"
            if os.path.exists(root):
                targets.append(root)
    else:
        targets = [str(Path.home()), "/"]

    seen = set()
    drives = []
    for target in targets:
        try:
            resolved = os.path.abspath(target)
            key = os.path.normcase(resolved)
            if key in seen:
                continue
            seen.add(key)
            usage = shutil.disk_usage(target)
            drives.append({
                "path": target,
                "total": int(usage.total),
                "used": int(usage.used),
                "free": int(usage.free),
                "percent": round((usage.used / usage.total * 100.0) if usage.total else 0.0, 1),
            })
        except Exception:
            continue
    return drives


def _battery_snapshot() -> dict:
    try:
        battery = psutil.sensors_battery()
    except Exception:
        battery = None
    if battery is None:
        return {"present": False, "percent": None, "plugged": None, "seconds_left": None}
    return {
        "present": True,
        "percent": round(float(battery.percent), 1),
        "plugged": bool(battery.power_plugged),
        "seconds_left": None if battery.secsleft in {psutil.POWER_TIME_UNKNOWN, psutil.POWER_TIME_UNLIMITED} else int(battery.secsleft),
    }


def _network_snapshot() -> dict:
    global _LAST_NET, _LAST_NET_TS
    now = time.monotonic()
    counters = psutil.net_io_counters()
    if counters is None:
        from types import SimpleNamespace
        counters = SimpleNamespace(
            bytes_sent=0, bytes_recv=0, packets_sent=0, packets_recv=0,
            errin=0, errout=0, dropin=0, dropout=0,
        )
    upload_bps = download_bps = 0.0
    if _LAST_NET is not None and _LAST_NET_TS is not None:
        elapsed = max(0.001, now - _LAST_NET_TS)
        upload_bps = max(0.0, (counters.bytes_sent - _LAST_NET.bytes_sent) / elapsed)
        download_bps = max(0.0, (counters.bytes_recv - _LAST_NET.bytes_recv) / elapsed)
    _LAST_NET = counters
    _LAST_NET_TS = now

    active = []
    try:
        stats = psutil.net_if_stats()
        addrs = psutil.net_if_addrs()
        for name, stat in stats.items():
            if not stat.isup:
                continue
            ips = []
            for addr in addrs.get(name, []):
                if getattr(addr, "family", None) == socket.AF_INET and not str(addr.address).startswith("127."):
                    ips.append(str(addr.address))
            if ips:
                active.append({"name": name, "ipv4": ips})
    except Exception:
        pass

    return {
        "upload_bps": round(upload_bps, 1),
        "download_bps": round(download_bps, 1),
        "bytes_sent": int(counters.bytes_sent),
        "bytes_received": int(counters.bytes_recv),
        "interfaces": active,
    }


def _window_count() -> int | None:
    if os.name != "nt":
        return None
    try:
        from .window_control import get_visible_windows
        return len(get_visible_windows())
    except Exception:
        return None


def collect_system_snapshot() -> dict:
    """Collect a fresh verified snapshot.  No settings are changed."""
    with measure("system_snapshot"):
        try:
            cpu_percent = round(float(psutil.cpu_percent(interval=None)), 1)
        except Exception:
            cpu_percent = None
        try:
            memory = psutil.virtual_memory()
            memory_data = {
                "percent": round(float(memory.percent), 1),
                "used": int(memory.used),
                "total": int(memory.total),
                "available": int(memory.available),
            }
        except Exception:
            memory_data = {"percent": None, "used": None, "total": None, "available": None}

        try:
            process_count = len(psutil.pids())
        except Exception:
            process_count = None

        radios = _safe_radio_snapshot()
        snapshot = {
            "timestamp": time.time(),
            "cpu": {
                "percent": cpu_percent,
                "logical_cores": psutil.cpu_count(logical=True),
                "physical_cores": psutil.cpu_count(logical=False),
            },
            "memory": memory_data,
            "storage": _storage_snapshot(),
            "battery": _battery_snapshot(),
            "network": _network_snapshot(),
            "gpu": _gpu_snapshot(),
            "wifi": radios.get("wifi", "UNKNOWN"),
            "bluetooth": radios.get("bluetooth", "UNKNOWN"),
            "process_count": process_count,
            "window_count": _window_count(),
            "hostname": socket.gethostname(),
        }

    with _LOCK:
        _SNAPSHOT.clear()
        _SNAPSHOT.update(snapshot)
    return dict(snapshot)


def get_system_snapshot(max_age_seconds: float = 4.0, refresh_if_stale: bool = True) -> dict:
    with _LOCK:
        snapshot = dict(_SNAPSHOT)
    age = time.time() - float(snapshot.get("timestamp") or 0.0)
    if snapshot and age <= max(0.0, float(max_age_seconds)):
        return snapshot
    if refresh_if_stale:
        return collect_system_snapshot()
    return snapshot


def _worker() -> None:
    while not _STOP.is_set():
        try:
            collect_system_snapshot()
        except Exception:
            logger.exception("System Intelligence refresh failed")
        _STOP.wait(_REFRESH_SECONDS)


def start_system_intelligence() -> str:
    global _THREAD
    with _LOCK:
        if _THREAD is not None and _THREAD.is_alive():
            return "System Intelligence is already running."
        _STOP.clear()
        _THREAD = threading.Thread(target=_worker, name="JarvisSystemIntel", daemon=True)
        _THREAD.start()
    return "System Intelligence started."


def stop_system_intelligence() -> str:
    _STOP.set()
    thread = _THREAD
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=1.0)
    return "System Intelligence stopped."


def format_system_status() -> str:
    snap = get_system_snapshot()
    cpu = snap.get("cpu") or {}
    memory = snap.get("memory") or {}
    battery = snap.get("battery") or {}
    gpu = snap.get("gpu") or {}
    network = snap.get("network") or {}

    parts = []
    if cpu.get("percent") is not None:
        parts.append(f"CPU {cpu['percent']:.0f}%")
    if memory.get("percent") is not None:
        parts.append(f"RAM {memory['percent']:.0f}%")
    if battery.get("present") and battery.get("percent") is not None:
        charging = " charging" if battery.get("plugged") else ""
        parts.append(f"battery {battery['percent']:.0f}%{charging}")
    if gpu.get("available"):
        parts.append(f"GPU {gpu.get('utilization_percent', 0):.0f}%")
    parts.append(f"Wi-Fi {snap.get('wifi', 'UNKNOWN')}")
    parts.append(f"Bluetooth {snap.get('bluetooth', 'UNKNOWN')}")
    if snap.get("process_count") is not None:
        parts.append(f"{snap['process_count']} processes")
    if snap.get("window_count") is not None:
        parts.append(f"{snap['window_count']} visible windows")

    drives = []
    for item in snap.get("storage") or []:
        drives.append(f"{item['path']} {item['percent']:.0f}% used")
    if drives:
        parts.append("storage " + ", ".join(drives[:4]))

    down = float(network.get("download_bps") or 0.0)
    up = float(network.get("upload_bps") or 0.0)
    parts.append(f"network down {_bytes(down)}/s, up {_bytes(up)}/s")

    return "Verified system status: " + "; ".join(parts) + "."


def system_snapshot_for_hud() -> dict:
    """Return compact values suitable for hud_bridge JSON state."""
    snap = get_system_snapshot(max_age_seconds=5.0)
    return {
        "cpu_percent": (snap.get("cpu") or {}).get("percent"),
        "ram_percent": (snap.get("memory") or {}).get("percent"),
        "battery_percent": (snap.get("battery") or {}).get("percent"),
        "battery_plugged": (snap.get("battery") or {}).get("plugged"),
        "gpu_percent": (snap.get("gpu") or {}).get("utilization_percent"),
        "network_down_bps": (snap.get("network") or {}).get("download_bps"),
        "network_up_bps": (snap.get("network") or {}).get("upload_bps"),
        "wifi": snap.get("wifi"),
        "bluetooth": snap.get("bluetooth"),
        "process_count": snap.get("process_count"),
        "window_count": snap.get("window_count"),
        "storage": snap.get("storage") or [],
        "updated_at": snap.get("timestamp"),
    }
