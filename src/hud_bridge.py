import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from .version import VERSION

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data" / "hud"
RUNTIME_FILE = DATA_DIR / "runtime.json"
AUTH_FILE = DATA_DIR / "face_auth.json"
FACE_FRAME_FILE = DATA_DIR / "face_frame.png"
LOG_DIR = PROJECT_ROOT / "logs"

_LOCK = threading.RLock()
_LAST_FRAME_WRITE = 0.0
_TELEMETRY_STOP = threading.Event()
_TELEMETRY_THREAD = None


def _ensure_dirs():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def _read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return dict(default or {})


def _atomic_write_json(path, data):
    _ensure_dirs()
    path = Path(path)
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        for _attempt in range(5):
            try:
                os.replace(temp, path)
                return
            except OSError:  # includes Windows PermissionError while HUD reads
                if _attempt == 4:
                    raise
                time.sleep(0.02)
    except Exception:
        try:
            temp.unlink()
        except OSError:
            pass
        raise


def initialize_hud_state(version=None):
    _ensure_dirs()
    runtime = {
        "version": str(version or VERSION),
        "mode": "AUTH",
        "core_state": "STARTING",
        "message": "Initializing Jarvis...",
        "user_text": "",
        "assistant_text": "",
        "route": "",
        "action": "",
        "action_status": "",
        "execution_ms": None,
        "stt_mode": "Starting",
        "owner_verified": None,
        "guardian_active": False,
        "scheduler_active": False,
        "routines_active": False,
        "device_states": {
            "bluetooth": "UNKNOWN",
            "wifi": "UNKNOWN",
            "energy_saver": "UNKNOWN",
            "night_light": "UNKNOWN",
        },
        "recent_actions": [],
        "system_intelligence": {},
        "phone_integration": {},
        "updated_at": time.time(),
    }
    auth = {
        "phase": "STARTING",
        "message": "Preparing camera...",
        "attempt": 1,
        "confidence": None,
        "threshold": 70,
        "face_box": None,
        "frame_size": None,
        "liveness_score": None,
        "liveness_passed": None,
        "verified": None,
        "updated_at": time.time(),
    }
    with _LOCK:
        _atomic_write_json(RUNTIME_FILE, runtime)
        _atomic_write_json(AUTH_FILE, auth)
    try:
        FACE_FRAME_FILE.unlink(missing_ok=True)
    except Exception:
        pass
    return runtime


def update_runtime(**updates):
    with _LOCK:
        data = _read_json(RUNTIME_FILE, {})
        if "device_states" in updates and isinstance(updates["device_states"], dict):
            current = dict(data.get("device_states") or {})
            current.update(updates.pop("device_states"))
            updates["device_states"] = current
        data.update(updates)
        data["updated_at"] = time.time()
        _atomic_write_json(RUNTIME_FILE, data)
        return data


def set_mode(mode, **extra):
    return update_runtime(mode=str(mode).upper(), **extra)


def set_stt_mode(mode):
    return update_runtime(stt_mode=str(mode))


def record_action(label, status="complete"):
    text = str(label or "").strip()
    if not text:
        return
    with _LOCK:
        data = _read_json(RUNTIME_FILE, {})
        actions = list(data.get("recent_actions") or [])
        actions.insert(
            0,
            {
                "text": text[:140],
                "status": str(status or "complete"),
                "time": time.strftime("%H:%M:%S"),
            },
        )
        data["recent_actions"] = actions[:8]
        data["updated_at"] = time.time()
        _atomic_write_json(RUNTIME_FILE, data)


def publish_face_event(
    *,
    phase=None,
    message=None,
    attempt=None,
    confidence=None,
    threshold=None,
    face_box=None,
    frame_size=None,
    liveness_score=None,
    liveness_passed=None,
    verified=None,
    frame=None,
):
    global _LAST_FRAME_WRITE

    updates = {}
    for key, value in {
        "phase": phase,
        "message": message,
        "attempt": attempt,
        "confidence": confidence,
        "threshold": threshold,
        "face_box": list(face_box) if face_box is not None else None,
        "frame_size": list(frame_size) if frame_size is not None else None,
        "liveness_score": liveness_score,
        "liveness_passed": liveness_passed,
        "verified": verified,
    }.items():
        if value is not None or key in {"face_box", "verified", "liveness_passed"}:
            updates[key] = value

    with _LOCK:
        data = _read_json(AUTH_FILE, {})
        data.update(updates)
        data["updated_at"] = time.time()
        _atomic_write_json(AUTH_FILE, data)

    if frame is not None:
        now = time.monotonic()
        if now - _LAST_FRAME_WRITE >= 0.08:
            _LAST_FRAME_WRITE = now
            try:
                import cv2

                ok, encoded = cv2.imencode(
                    ".png",
                    frame,
                    [cv2.IMWRITE_PNG_COMPRESSION, 3],
                )
                if ok:
                    _ensure_dirs()
                    temp = FACE_FRAME_FILE.with_name(
                        f"{FACE_FRAME_FILE.stem}.{os.getpid()}.tmp.png"
                    )
                    temp.write_bytes(encoded.tobytes())
                    os.replace(temp, FACE_FRAME_FILE)
            except Exception:
                pass


def ingest_verified_command(question, result):
    q = str(question or "").lower()
    r = str(result or "").strip()
    lower = r.lower()
    if not r:
        return

    failure = any(
        marker in lower
        for marker in (
            "i could not",
            "could not",
            "failed",
            "unable to",
            "did not confirm",
        )
    )
    status = "failed" if failure else "complete"
    record_action(r, status=status)

    state_updates = {}
    if "bluetooth" in q or "bluetooth" in lower:
        if "bluetooth is on" in lower or "bluetooth turned on" in lower:
            state_updates["bluetooth"] = "ON"
        elif "bluetooth is off" in lower or "bluetooth turned off" in lower:
            state_updates["bluetooth"] = "OFF"

    if "wi-fi" in q or "wifi" in q or "wi-fi" in lower or "wifi" in lower:
        if any(x in lower for x in ("wi-fi is on", "wifi is on", "wi-fi turned on", "wifi turned on")):
            state_updates["wifi"] = "ON"
        elif any(x in lower for x in ("wi-fi is off", "wifi is off", "wi-fi turned off", "wifi turned off")):
            state_updates["wifi"] = "OFF"

    if "energy saver" in q or "battery saver" in q or "energy saver" in lower:
        if "energy saver is on" in lower or "energy saver turned on" in lower:
            state_updates["energy_saver"] = "ON"
        elif "energy saver is off" in lower or "energy saver turned off" in lower:
            state_updates["energy_saver"] = "OFF"

    if "night light" in q or "night light" in lower:
        if "night light is on" in lower or "night light turned on" in lower:
            state_updates["night_light"] = "ON"
        elif "night light is off" in lower or "night light turned off" in lower:
            state_updates["night_light"] = "OFF"

    if state_updates:
        update_runtime(device_states=state_updates)


def start_live_telemetry():
    """Publish shared verified system/phone snapshots into HUD runtime JSON."""
    global _TELEMETRY_THREAD
    if _TELEMETRY_THREAD is not None and _TELEMETRY_THREAD.is_alive():
        return
    _TELEMETRY_STOP.clear()

    def worker():
        while not _TELEMETRY_STOP.is_set():
            try:
                from .system_intelligence import system_snapshot_for_hud
                system_data = system_snapshot_for_hud()
            except Exception:
                system_data = {}
            try:
                from .phone_control import phone_connection_summary_for_hud
                phone_data = phone_connection_summary_for_hud()
            except Exception:
                phone_data = {}
            updates = {
                "system_intelligence": system_data,
                "phone_integration": phone_data,
            }
            device_states = {}
            if system_data.get("wifi"):
                device_states["wifi"] = system_data.get("wifi")
            if system_data.get("bluetooth"):
                device_states["bluetooth"] = system_data.get("bluetooth")
            if device_states:
                updates["device_states"] = device_states
            try:
                update_runtime(**updates)
            except Exception:
                pass
            _TELEMETRY_STOP.wait(2.5)

    _TELEMETRY_THREAD = threading.Thread(
        target=worker,
        name="JarvisHUDLiveTelemetry",
        daemon=True,
    )
    _TELEMETRY_THREAD.start()


def stop_live_telemetry():
    _TELEMETRY_STOP.set()
    thread = _TELEMETRY_THREAD
    if thread is not None and thread.is_alive() and thread is not threading.current_thread():
        thread.join(timeout=1.0)


def launch_hud():
    _ensure_dirs()
    env = os.environ.copy()
    env["JARVIS_HUD_CHILD"] = "1"

    executable = Path(sys.executable)
    if os.name == "nt":
        pythonw = executable.with_name("pythonw.exe")
        if pythonw.exists():
            executable = pythonw

    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)

    try:
        process = subprocess.Popen(
            [str(executable), "-m", "src.hud"],
            cwd=str(PROJECT_ROOT),
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        )
        return process
    except Exception:
        return None


def stop_hud(process=None):
    try:
        update_runtime(mode="SHUTDOWN", core_state="OFFLINE")
    except Exception:
        pass

    if process is None:
        return

    try:
        process.wait(timeout=0.8)
        return
    except Exception:
        pass

    try:
        process.terminate()
    except Exception:
        pass
