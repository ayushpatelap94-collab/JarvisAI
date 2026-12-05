"""Jarvis Phase 3C - safe Security Response / quarantine engine.

Design rules:
- Detection never triggers an automatic destructive action.
- Quarantine, restore, and permanent delete require explicit confirmation.
- Quarantined files are renamed to a non-executable .jarvis-quarantine blob.
- The original path/name, hash, risk score and reasons are stored locally.
- Jarvis project/system paths are protected from quarantine.
- Restore never silently overwrites an existing file.
- Every completed response action is written to the Security Guardian event log.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .config_loader import load_security_policy
from .file_manager import resolve_path_reference, start_index_build
from .security_guard import is_protected_mutation_path, resolve_policy_path
from .security_guardian import inspect_file

try:
    from .security_guardian import _record_event, _read_event_tail
except Exception:  # defensive compatibility
    _record_event = None
    _read_event_tail = None

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)


QUARANTINE_ROOT = Path(
    resolve_policy_path(load_security_policy()["security_quarantine_path"])
)
QUARANTINE_FILES_DIR = QUARANTINE_ROOT / "files"
QUARANTINE_INDEX = QUARANTINE_ROOT / "index.json"

PENDING_TIMEOUT_SECONDS = 120
_INDEX_LOCK = threading.RLock()
_PENDING_LOCK = threading.RLock()
_PENDING_ACTION = None

YES_VALUES = {
    "yes", "yeah", "yep", "yup", "haan", "han", "ha", "confirm",
    "yes confirm", "confirm it", "do it", "kar do", "kar de",
    "haan kar do", "haan kar de",
}
NO_VALUES = {
    "no", "nope", "nah", "nahi", "nahin", "cancel", "cancel it",
    "don't", "do not", "mat karo", "mat kar", "rehne do",
}


def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _path_key(path):
    try:
        return os.path.normcase(os.path.abspath(str(path))).rstrip("\\/")
    except Exception:
        return os.path.normcase(str(path)).rstrip("\\/")


def _is_same_or_child(path, parent):
    path_key = _path_key(path)
    parent_key = _path_key(parent)
    if not path_key or not parent_key:
        return False
    return path_key == parent_key or path_key.startswith(parent_key + os.sep)


def _is_protected_source(path):
    return is_protected_mutation_path(path)


def _load_index():
    with _INDEX_LOCK:
        if not QUARANTINE_INDEX.exists():
            return []
        try:
            data = json.loads(QUARANTINE_INDEX.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [item for item in data if isinstance(item, dict)]
        except Exception:
            logger.exception("Could not read quarantine index")
        return []


def _save_index(records):
    with _INDEX_LOCK:
        QUARANTINE_ROOT.mkdir(parents=True, exist_ok=True)
        tmp = QUARANTINE_INDEX.with_suffix(".json.tmp")
        payload = json.dumps(records, indent=2, ensure_ascii=False)
        with tmp.open("w", encoding="utf-8") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, QUARANTINE_INDEX)


def _refresh_file_index():
    try:
        start_index_build(force=True)
    except TypeError:
        try:
            start_index_build()
        except Exception:
            logger.debug("File index refresh unavailable", exc_info=True)
    except Exception:
        logger.debug("File index refresh unavailable", exc_info=True)


def _log_response(kind, severity, message, details=None):
    if _record_event is not None:
        try:
            _record_event(
                f"security_response_{kind}",
                severity,
                message,
                details or {},
                alert=False,
            )
            return
        except Exception:
            logger.exception("Could not append Security Guardian response event")


def _new_pending(action, payload):
    global _PENDING_ACTION
    with _PENDING_LOCK:
        _PENDING_ACTION = {
            "action": action,
            "payload": dict(payload or {}),
            "created_at": time.time(),
        }


def cancel_pending_security_action():
    global _PENDING_ACTION
    with _PENDING_LOCK:
        existed = _PENDING_ACTION is not None
        _PENDING_ACTION = None
        return existed


def has_pending_security_action():
    global _PENDING_ACTION
    with _PENDING_LOCK:
        if not _PENDING_ACTION:
            return False
        age = time.time() - float(_PENDING_ACTION.get("created_at", 0))
        if age > PENDING_TIMEOUT_SECONDS:
            _PENDING_ACTION = None
            return False
        return True


def _resolve_quarantine_number(number):
    try:
        index = int(str(number).strip())
    except Exception:
        return None, "Tell me the quarantine item number, for example restore quarantine 1."

    records = _load_index()
    active = [item for item in records if item.get("status", "quarantined") == "quarantined"]
    active.sort(key=lambda item: str(item.get("quarantined_at", "")), reverse=True)

    if index < 1 or index > len(active):
        return None, "That quarantine item number does not exist."
    return active[index - 1], None


def list_quarantine(limit=10):
    try:
        limit = max(1, min(int(limit), 20))
    except Exception:
        limit = 10

    records = _load_index()
    active = [item for item in records if item.get("status", "quarantined") == "quarantined"]
    active.sort(key=lambda item: str(item.get("quarantined_at", "")), reverse=True)
    active = active[:limit]

    if not active:
        return "Security quarantine is empty."

    lines = [f"Security quarantine: {len(active)} item{'s' if len(active) != 1 else ''}:"]
    for i, item in enumerate(active, start=1):
        risk = str(item.get("risk", "UNKNOWN")).upper()
        score = item.get("risk_score", 0)
        name = item.get("original_name", "Unknown file")
        lines.append(f"{i}. {name} — {risk} risk, score {score} out of 100")
    return "\n".join(lines)


def quarantine_status():
    records = _load_index()
    active = [item for item in records if item.get("status", "quarantined") == "quarantined"]
    if not active:
        return "Security quarantine is empty."
    return f"Security quarantine currently contains {len(active)} item{'s' if len(active) != 1 else ''}."


def _request_quarantine_path(path):
    file_path = Path(path)
    if not file_path.exists():
        return "That file no longer exists."
    if not file_path.is_file():
        return "I can quarantine one file at a time, not a folder."
    if _is_protected_source(file_path):
        return "That file is inside a protected system or Jarvis path, so I will not quarantine it."
    if _is_same_or_child(file_path, QUARANTINE_ROOT):
        return "That file is already inside Jarvis security quarantine."

    scan = inspect_file(file_path, include_signature=True)
    if not scan.get("ok"):
        return scan.get("message", "I could not inspect that file before quarantine.")

    payload = {
        "path": str(file_path),
        "name": file_path.name,
        "sha256": scan.get("sha256"),
        "size": file_path.stat().st_size,
        "mtime_ns": file_path.stat().st_mtime_ns,
        "risk": scan.get("risk", "UNKNOWN"),
        "risk_score": scan.get("risk_score", 0),
        "reasons": list(scan.get("reasons") or []),
    }
    _new_pending("quarantine", payload)

    risk = payload["risk"]
    score = payload["risk_score"]
    return (
        f"Quarantine {file_path.name}? The current local scan says {str(risk).lower()} risk, "
        f"score {score} out of 100. Say yes to confirm or no to cancel."
    )


def request_quarantine_reference(reference):
    item, message = resolve_path_reference(reference, kind="file")
    if item is None:
        return message
    return _request_quarantine_path(item.get("path", ""))


def request_quarantine_latest_alert():
    if _read_event_tail is None:
        return "I could not read the recent Security Guardian event log."
    try:
        events = _read_event_tail(100)
    except Exception:
        logger.exception("Could not read Guardian events for latest threat")
        return "I could not read the recent Security Guardian event log."

    for event in reversed(events):
        if str(event.get("kind", "")) != "download_file":
            continue
        path = str((event.get("details") or {}).get("path", "")).strip()
        if path and Path(path).is_file():
            return _request_quarantine_path(path)
    return "I could not find a recent risky downloaded file that still exists."


def request_restore_quarantine(number):
    item, error = _resolve_quarantine_number(number)
    if item is None:
        return error
    _new_pending("restore", {"id": item.get("id")})
    return (
        f"Restore {item.get('original_name', 'this file')} to its original location? "
        f"It was quarantined as {str(item.get('risk', 'unknown')).lower()} risk. "
        "Say yes to confirm or no to cancel."
    )


def request_delete_quarantine(number):
    item, error = _resolve_quarantine_number(number)
    if item is None:
        return error
    _new_pending("delete_quarantine", {"id": item.get("id")})
    return (
        f"Permanently delete quarantined file {item.get('original_name', 'this file')}? "
        "This cannot be undone. Say yes to confirm or no to cancel."
    )


def _find_record_by_id(record_id):
    records = _load_index()
    for index, item in enumerate(records):
        if str(item.get("id")) == str(record_id):
            return records, index, item
    return records, None, None


def _execute_quarantine(payload):
    source = Path(payload.get("path", ""))
    if not source.exists() or not source.is_file():
        return "That file changed or no longer exists. Quarantine cancelled."
    if _is_protected_source(source):
        return "That file is protected, so quarantine was cancelled."

    # TOCTOU guard: re-scan and compare the hash captured when confirmation was requested.
    current = inspect_file(source, include_signature=True)
    if not current.get("ok"):
        return "I could not verify the file again, so quarantine was cancelled."
    old_hash = payload.get("sha256")
    new_hash = current.get("sha256")
    if old_hash and new_hash and old_hash != new_hash:
        return "The file changed after the quarantine request, so I cancelled the action. Scan it again first."
    if not old_hash:
        try:
            stat_now = source.stat()
            if (
                int(payload.get("size", -1)) != int(stat_now.st_size)
                or int(payload.get("mtime_ns", -1)) != int(stat_now.st_mtime_ns)
            ):
                return "The file changed after the quarantine request, so I cancelled the action. Scan it again first."
        except Exception:
            return "I could not verify the file again, so quarantine was cancelled."

    QUARANTINE_FILES_DIR.mkdir(parents=True, exist_ok=True)
    record_id = uuid.uuid4().hex
    destination = QUARANTINE_FILES_DIR / f"{record_id}.jarvis-quarantine"
    if destination.exists():
        return "I could not create a unique quarantine location. Nothing was moved."

    records = _load_index()
    moved = False
    try:
        shutil.move(str(source), str(destination))
        moved = True
        if source.exists() or not destination.exists():
            raise RuntimeError("quarantine move verification failed")

        record = {
            "id": record_id,
            "status": "quarantined",
            "original_name": source.name,
            "original_path": str(source),
            "quarantined_path": str(destination),
            "quarantined_at": _utc_now_iso(),
            "sha256": current.get("sha256"),
            "risk": current.get("risk", "UNKNOWN"),
            "risk_score": current.get("risk_score", 0),
            "reasons": list(current.get("reasons") or []),
            "size": destination.stat().st_size,
        }
        records.append(record)
        _save_index(records)
        _refresh_file_index()
        message = (
            f"Quarantined {source.name}. It is stored with a non-executable quarantine name "
            "and was not run."
        )
        _log_response("quarantine", "INFO", message, record)
        return message
    except Exception:
        logger.exception("Security quarantine failed | source=%s", source)
        if moved and destination.exists() and not source.exists():
            try:
                source.parent.mkdir(parents=True, exist_ok=True)
                shutil.move(str(destination), str(source))
            except Exception:
                logger.exception("Quarantine rollback failed | source=%s", source)
                return (
                    "Quarantine encountered an error and rollback also failed. "
                    f"The file may still be isolated at {destination}."
                )
        return "I could not quarantine that file. Nothing was intentionally executed."


def _execute_restore(payload):
    records, index, item = _find_record_by_id(payload.get("id"))
    if item is None or index is None or item.get("status", "quarantined") != "quarantined":
        return "That quarantine item is no longer available."

    source = Path(item.get("quarantined_path", ""))
    destination = Path(item.get("original_path", ""))
    if not source.exists() or not source.is_file():
        return "The quarantined file is missing, so I could not restore it."
    if not destination.parent.exists():
        return "The original folder no longer exists, so I will not guess a restore location."
    if destination.exists():
        return "A file already exists at the original location, so I will not overwrite it."
    if _is_protected_source(destination):
        return "The original location is protected, so I will not restore there automatically."

    try:
        shutil.move(str(source), str(destination))
        if source.exists() or not destination.exists():
            raise RuntimeError("restore verification failed")
        item["status"] = "restored"
        item["restored_at"] = _utc_now_iso()
        records[index] = item
        _save_index(records)
        _refresh_file_index()
        message = f"Restored {item.get('original_name', destination.name)} to its original location."
        _log_response("restore", "INFO", message, {"id": item.get("id"), "path": str(destination)})
        return message
    except Exception:
        logger.exception("Security quarantine restore failed | source=%s", source)
        return "I could not restore that quarantined file."


def _execute_delete_quarantine(payload):
    records, index, item = _find_record_by_id(payload.get("id"))
    if item is None or index is None or item.get("status", "quarantined") != "quarantined":
        return "That quarantine item is no longer available."

    path = Path(item.get("quarantined_path", ""))
    try:
        if path.exists():
            if not path.is_file() or not _is_same_or_child(path, QUARANTINE_FILES_DIR):
                return "The quarantine record points outside the protected quarantine store, so I refused to delete it."
            path.unlink()
        if path.exists():
            return "I could not verify permanent deletion of that quarantined file."
        item["status"] = "deleted"
        item["deleted_at"] = _utc_now_iso()
        records[index] = item
        _save_index(records)
        message = f"Permanently deleted quarantined file {item.get('original_name', 'item')}."
        _log_response("delete", "INFO", message, {"id": item.get("id")})
        return message
    except Exception:
        logger.exception("Permanent quarantine delete failed | path=%s", path)
        return "I could not permanently delete that quarantined file."


def handle_pending_security_confirmation(command):
    global _PENDING_ACTION

    if not has_pending_security_action():
        return None

    text = str(command or "").strip().lower()
    if text in NO_VALUES:
        with _PENDING_LOCK:
            _PENDING_ACTION = None
        return "Security action cancelled."
    if text not in YES_VALUES:
        return None

    with _PENDING_LOCK:
        pending = _PENDING_ACTION
        _PENDING_ACTION = None

    if not pending:
        return None

    action = pending.get("action")
    payload = pending.get("payload") or {}
    if action == "quarantine":
        return _execute_quarantine(payload)
    if action == "restore":
        return _execute_restore(payload)
    if action == "delete_quarantine":
        return _execute_delete_quarantine(payload)
    return "The pending security action was invalid, so I cancelled it."
