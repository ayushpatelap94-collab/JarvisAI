import os
import re
import sqlite3
import threading
import time
from datetime import datetime


# =========================================================
# PATHS / DATABASE
# =========================================================

BASE_DIR = os.path.dirname(__file__)
PROJECT_ROOT = os.path.abspath(os.path.join(BASE_DIR, ".."))
DEFAULT_DB_PATH = os.path.join(
    PROJECT_ROOT,
    "data",
    "productivity",
    "jarvis_routines.db",
)
DB_PATH = os.path.abspath(
    os.environ.get("JARVIS_ROUTINE_DB", DEFAULT_DB_PATH)
)

_DB_INIT_LOCK = threading.Lock()
_DB_INITIALIZED = False

_DRAFT_LOCK = threading.Lock()
_DRAFT = None
_DRAFT_TTL_SECONDS = 30 * 60

_PENDING_LOCK = threading.Lock()
_PENDING_ACTION = None
_PENDING_TTL_SECONDS = 120


# =========================================================
# DATABASE
# =========================================================

def _connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _now():
    return datetime.now().replace(microsecond=0)


def _iso(dt=None):
    return (dt or _now()).isoformat(timespec="seconds")


def initialize_routines():
    global _DB_INITIALIZED

    if _DB_INITIALIZED:
        return {
            "database": DB_PATH,
            "routine_count": _count_routines(),
        }

    with _DB_INIT_LOCK:
        if _DB_INITIALIZED:
            return {
                "database": DB_PATH,
                "routine_count": _count_routines(),
            }

        conn = _connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS routines (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    name_key TEXT NOT NULL UNIQUE,
                    failure_policy TEXT NOT NULL DEFAULT 'stop',
                    allow_scheduled INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS routine_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    routine_id INTEGER NOT NULL,
                    position INTEGER NOT NULL,
                    command TEXT NOT NULL,
                    risk_level TEXT NOT NULL DEFAULT 'safe',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(routine_id) REFERENCES routines(id) ON DELETE CASCADE,
                    UNIQUE(routine_id, position)
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS routine_runs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    routine_id INTEGER NOT NULL,
                    initiated_by TEXT NOT NULL DEFAULT 'voice',
                    started_at TEXT NOT NULL,
                    finished_at TEXT,
                    status TEXT NOT NULL DEFAULT 'running',
                    summary TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY(routine_id) REFERENCES routines(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS routine_run_steps (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    run_id INTEGER NOT NULL,
                    step_position INTEGER NOT NULL,
                    command TEXT NOT NULL,
                    result TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    occurred_at TEXT NOT NULL,
                    FOREIGN KEY(run_id) REFERENCES routine_runs(id) ON DELETE CASCADE
                )
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_routine_steps_order ON routine_steps(routine_id, position)"
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_routine_runs_recent ON routine_runs(started_at DESC)"
            )
            conn.commit()
            _DB_INITIALIZED = True
        finally:
            conn.close()

    return {
        "database": DB_PATH,
        "routine_count": _count_routines(),
    }


def _ensure_initialized():
    if not _DB_INITIALIZED:
        initialize_routines()


def _count_routines():
    _ensure_initialized()
    conn = _connect()
    try:
        row = conn.execute("SELECT COUNT(*) AS n FROM routines").fetchone()
        return int(row["n"] if row else 0)
    finally:
        conn.close()


# =========================================================
# TEXT HELPERS
# =========================================================

def _clean_text(text):
    q = str(text or "").strip().lower()
    q = q.replace("’", "'")
    q = re.sub(r"\s+", " ", q)
    return q.strip(" .,!?")


def _clean_name(name):
    value = str(name or "").strip()
    value = re.sub(r"\s+", " ", value)
    value = value.strip(" .,!?")
    return value


def _name_key(name):
    return re.sub(r"[^a-z0-9]+", " ", _clean_text(name)).strip()


def _title_name(name):
    cleaned = _clean_name(name)
    if not cleaned:
        return "Routine"
    return " ".join(word.capitalize() for word in cleaned.split())


def _yes(text):
    return _clean_text(text) in {
        "yes", "yeah", "yep", "confirm", "yes confirm", "do it",
        "haan", "ha", "han", "kar do", "kardo",
    }


def _no(text):
    return _clean_text(text) in {
        "no", "nope", "cancel", "do not", "don't", "dont",
        "nahi", "nahin", "mat karo", "mat karna",
    }


# =========================================================
# SAFETY POLICY
# =========================================================

# Phase 5B intentionally starts with a conservative routine step policy.
# Routines are user-triggered but can execute multiple actions quickly, so
# destructive / irreversible / arbitrary-shell actions are not stored as steps.
_BLOCKED_STEP_PATTERNS = [
    (r"\b(?:delete|erase|wipe|format)\b", "destructive file or data action"),
    (r"\b(?:shutdown|shut down|restart|reboot|log off|logoff|sign out)\b", "power or session action"),
    (r"\b(?:quarantine|isolate|restore quarantine|restore isolated|permanently delete)\b", "security-response action"),
    (r"\b(?:powershell|command prompt|cmd\.exe|terminal command|shell command)\b", "arbitrary shell action"),
    (r"\b(?:run|execute)\s+(?:script|command|code|powershell|cmd)\b", "arbitrary code execution"),
    (r"\b(?:create|rename|move)\s+(?:file|folder)\b", "file mutation action"),
    (r"\b(?:move|rename)\s+(?:result|option)\s+\d+\b", "file mutation action"),
]

_ALLOWED_STEP_HINTS = [
    r"^(?:open|launch)\b",
    r"^(?:switch|focus|minimize|minimise|maximize|maximise|restore)\b",
    r"^(?:chrome|vs code|visual studio|notepad|calculator|settings)\b",
    r"^(?:wifi|wi-fi|bluetooth|airplane mode|flight mode|energy saver|battery saver|night light|hotspot|mobile hotspot|brightness|volume|battery|charge)\b",
    r"^(?:turn|enable|disable|increase|decrease|set|mute|unmute)\b",
    r"^(?:take|capture)\s+(?:a\s+)?screenshot\b",
    r"^(?:clipboard|read clipboard|clear clipboard)\b",
    r"^(?:find|locate|open result|open option|recent files|list windows|show open windows)\b",
]


def validate_routine_step(command):
    raw = str(command or "").strip()
    q = _clean_text(raw)

    if not q:
        return False, "", "The routine step is empty."

    if len(raw) > 220:
        return False, "", "That routine step is too long."

    # Prevent recursive orchestration and schedule-to-action escalation.
    if re.search(r"\b(?:routine|reminder|timer|alarm|schedule|snooze)\b", q):
        return False, "", "A routine step cannot start another routine or scheduler action in Phase 5B."

    for pattern, reason in _BLOCKED_STEP_PATTERNS:
        if re.search(pattern, q, flags=re.IGNORECASE):
            return False, "", f"I will not store that routine step because it is a {reason}."

    if not any(re.search(pattern, q, flags=re.IGNORECASE) for pattern in _ALLOWED_STEP_HINTS):
        return False, "", (
            "That action is not in the Phase 5B routine allowlist yet. "
            "Use a safe Windows action such as opening an app, switching a window, "
            "changing brightness or volume, toggling a verified setting, or taking a screenshot."
        )

    return True, raw, "safe"


def _result_failed(result):
    text = _clean_text(result)
    if not text:
        return True
    failure_markers = (
        "i could not",
        "could not",
        "failed",
        "not found",
        "does not exist",
        "unavailable",
        "not available",
        "unable to",
        "tell me",
        "say yes to confirm",
        "say no to cancel",
    )
    return any(marker in text for marker in failure_markers)


# =========================================================
# DRAFT BUILDER
# =========================================================

def _get_draft():
    global _DRAFT
    with _DRAFT_LOCK:
        if not _DRAFT:
            return None
        if time.time() - float(_DRAFT.get("updated_ts", 0)) > _DRAFT_TTL_SECONDS:
            _DRAFT = None
            return None
        return {
            "name": _DRAFT["name"],
            "steps": list(_DRAFT["steps"]),
            "failure_policy": _DRAFT.get("failure_policy", "stop"),
            "updated_ts": _DRAFT.get("updated_ts", 0),
        }


def _set_draft(name, steps=None, failure_policy="stop"):
    global _DRAFT
    with _DRAFT_LOCK:
        _DRAFT = {
            "name": _clean_name(name),
            "steps": list(steps or []),
            "failure_policy": failure_policy if failure_policy in {"stop", "continue"} else "stop",
            "updated_ts": time.time(),
        }


def _touch_draft(mutator):
    global _DRAFT
    with _DRAFT_LOCK:
        if not _DRAFT:
            return None
        if time.time() - float(_DRAFT.get("updated_ts", 0)) > _DRAFT_TTL_SECONDS:
            _DRAFT = None
            return None
        mutator(_DRAFT)
        _DRAFT["updated_ts"] = time.time()
        return {
            "name": _DRAFT["name"],
            "steps": list(_DRAFT["steps"]),
            "failure_policy": _DRAFT.get("failure_policy", "stop"),
        }


def _clear_draft():
    global _DRAFT
    with _DRAFT_LOCK:
        _DRAFT = None


def _draft_summary():
    draft = _get_draft()
    if not draft:
        return "There is no routine being edited right now."
    if not draft["steps"]:
        return f"Routine draft {_title_name(draft['name'])} has no steps yet."
    lines = [
        f"Routine draft {_title_name(draft['name'])}: {len(draft['steps'])} step"
        + ("." if len(draft["steps"]) == 1 else "s:")
    ]
    for index, command in enumerate(draft["steps"], start=1):
        lines.append(f"{index}. {command}")
    lines.append(f"Failure policy: {draft['failure_policy']} on error.")
    return "\n".join(lines)


# =========================================================
# ROUTINE CRUD
# =========================================================

def _get_routine(name):
    _ensure_initialized()
    key = _name_key(name)
    if not key:
        return None
    conn = _connect()
    try:
        return conn.execute(
            "SELECT * FROM routines WHERE name_key=?",
            (key,),
        ).fetchone()
    finally:
        conn.close()


def _get_steps(routine_id):
    _ensure_initialized()
    conn = _connect()
    try:
        return conn.execute(
            "SELECT * FROM routine_steps WHERE routine_id=? ORDER BY position",
            (int(routine_id),),
        ).fetchall()
    finally:
        conn.close()


def _save_new_routine(name, steps, failure_policy="stop"):
    _ensure_initialized()
    clean = _clean_name(name)
    key = _name_key(clean)
    if not key:
        return False, "Tell me a routine name."
    if not steps:
        return False, "Add at least one step before saving the routine."
    if _get_routine(clean):
        return False, f"A routine named {_title_name(clean)} already exists."

    now = _iso()
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        cur = conn.execute(
            """
            INSERT INTO routines(name, name_key, failure_policy, allow_scheduled, created_at, updated_at)
            VALUES (?, ?, ?, 0, ?, ?)
            """,
            (clean, key, failure_policy, now, now),
        )
        routine_id = int(cur.lastrowid)
        for position, command in enumerate(steps, start=1):
            ok, normalized, risk = validate_routine_step(command)
            if not ok:
                conn.rollback()
                return False, risk
            conn.execute(
                """
                INSERT INTO routine_steps(routine_id, position, command, risk_level, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (routine_id, position, normalized, risk, now, now),
            )
        conn.commit()
    finally:
        conn.close()

    return True, f"Saved {_title_name(clean)} routine with {len(steps)} step" + ("." if len(steps) == 1 else "s.")


def list_routines(limit=20):
    _ensure_initialized()
    conn = _connect()
    try:
        rows = conn.execute(
            """
            SELECT r.*, COUNT(s.id) AS step_count
            FROM routines r
            LEFT JOIN routine_steps s ON s.routine_id = r.id
            GROUP BY r.id
            ORDER BY r.updated_at DESC, r.id DESC
            LIMIT ?
            """,
            (int(limit),),
        ).fetchall()
    finally:
        conn.close()

    if not rows:
        return "There are no saved routines."

    lines = [f"Saved routines: {len(rows)} " + ("result:" if len(rows) == 1 else "results:")]
    for index, row in enumerate(rows, start=1):
        lines.append(
            f"{index}. {_title_name(row['name'])} — {int(row['step_count'])} step"
            + ("" if int(row["step_count"]) == 1 else "s")
            + f" — {row['failure_policy']} on error"
        )
    return "\n".join(lines)


def show_routine(name):
    row = _get_routine(name)
    if not row:
        return f"I could not find a routine named {_title_name(name)}."
    steps = _get_steps(row["id"])
    lines = [
        f"{_title_name(row['name'])} routine: {len(steps)} "
        + ("step:" if len(steps) == 1 else "steps:")
    ]
    for step in steps:
        lines.append(f"{step['position']}. {step['command']}")
    lines.append(f"Failure policy: {row['failure_policy']} on error.")
    return "\n".join(lines)


def _add_step_to_saved(name, command):
    row = _get_routine(name)
    if not row:
        return f"I could not find a routine named {_title_name(name)}."
    ok, normalized, risk_or_message = validate_routine_step(command)
    if not ok:
        return risk_or_message

    conn = _connect()
    try:
        max_row = conn.execute(
            "SELECT COALESCE(MAX(position), 0) AS n FROM routine_steps WHERE routine_id=?",
            (row["id"],),
        ).fetchone()
        position = int(max_row["n"] if max_row else 0) + 1
        now = _iso()
        conn.execute(
            """
            INSERT INTO routine_steps(routine_id, position, command, risk_level, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (row["id"], position, normalized, risk_or_message, now, now),
        )
        conn.execute("UPDATE routines SET updated_at=? WHERE id=?", (now, row["id"]))
        conn.commit()
    finally:
        conn.close()

    return f"Added step {position} to {_title_name(row['name'])} routine: {normalized}."


def _replace_step(name, number, command):
    row = _get_routine(name)
    if not row:
        return f"I could not find a routine named {_title_name(name)}."
    ok, normalized, risk_or_message = validate_routine_step(command)
    if not ok:
        return risk_or_message
    conn = _connect()
    try:
        step = conn.execute(
            "SELECT * FROM routine_steps WHERE routine_id=? AND position=?",
            (row["id"], int(number)),
        ).fetchone()
        if not step:
            return f"Step {number} does not exist in {_title_name(row['name'])} routine."
        now = _iso()
        conn.execute(
            "UPDATE routine_steps SET command=?, risk_level=?, updated_at=? WHERE id=?",
            (normalized, risk_or_message, now, step["id"]),
        )
        conn.execute("UPDATE routines SET updated_at=? WHERE id=?", (now, row["id"]))
        conn.commit()
    finally:
        conn.close()
    return f"Updated step {number} in {_title_name(row['name'])} routine."


def _remove_step(name, number):
    row = _get_routine(name)
    if not row:
        return f"I could not find a routine named {_title_name(name)}."
    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        step = conn.execute(
            "SELECT * FROM routine_steps WHERE routine_id=? AND position=?",
            (row["id"], int(number)),
        ).fetchone()
        if not step:
            conn.rollback()
            return f"Step {number} does not exist in {_title_name(row['name'])} routine."
        conn.execute("DELETE FROM routine_steps WHERE id=?", (step["id"],))
        remaining = conn.execute(
            "SELECT id, position FROM routine_steps WHERE routine_id=? ORDER BY position",
            (row["id"],),
        ).fetchall()
        for new_pos, remaining_step in enumerate(remaining, start=1):
            if int(remaining_step["position"]) != new_pos:
                conn.execute(
                    "UPDATE routine_steps SET position=?, updated_at=? WHERE id=?",
                    (new_pos, _iso(), remaining_step["id"]),
                )
        conn.execute("UPDATE routines SET updated_at=? WHERE id=?", (_iso(), row["id"]))
        conn.commit()
    finally:
        conn.close()
    return f"Removed step {number} from {_title_name(row['name'])} routine."


def _rename_routine(old_name, new_name):
    row = _get_routine(old_name)
    if not row:
        return f"I could not find a routine named {_title_name(old_name)}."
    clean_new = _clean_name(new_name)
    key_new = _name_key(clean_new)
    if not key_new:
        return "Tell me the new routine name."
    existing = _get_routine(clean_new)
    if existing and int(existing["id"]) != int(row["id"]):
        return f"A routine named {_title_name(clean_new)} already exists."
    conn = _connect()
    try:
        conn.execute(
            "UPDATE routines SET name=?, name_key=?, updated_at=? WHERE id=?",
            (clean_new, key_new, _iso(), row["id"]),
        )
        conn.commit()
    finally:
        conn.close()
    return f"Renamed {_title_name(old_name)} routine to {_title_name(clean_new)}."


def _set_failure_policy(name, policy):
    policy = "continue" if policy == "continue" else "stop"
    row = _get_routine(name)
    if not row:
        return f"I could not find a routine named {_title_name(name)}."
    conn = _connect()
    try:
        conn.execute(
            "UPDATE routines SET failure_policy=?, updated_at=? WHERE id=?",
            (policy, _iso(), row["id"]),
        )
        conn.commit()
    finally:
        conn.close()
    return f"{_title_name(row['name'])} routine will now {policy} on error."


# =========================================================
# DELETE CONFIRMATION
# =========================================================

def _set_pending_delete(row):
    global _PENDING_ACTION
    with _PENDING_LOCK:
        _PENDING_ACTION = {
            "type": "delete_routine",
            "routine_id": int(row["id"]),
            "name": str(row["name"]),
            "created_ts": time.time(),
        }


def _get_pending_action():
    global _PENDING_ACTION
    with _PENDING_LOCK:
        if not _PENDING_ACTION:
            return None
        if time.time() - float(_PENDING_ACTION.get("created_ts", 0)) > _PENDING_TTL_SECONDS:
            _PENDING_ACTION = None
            return None
        return dict(_PENDING_ACTION)


def _clear_pending_action():
    global _PENDING_ACTION
    with _PENDING_LOCK:
        _PENDING_ACTION = None


def _handle_pending_confirmation(text):
    pending = _get_pending_action()
    if not pending:
        return None

    if _no(text):
        name = pending.get("name", "routine")
        _clear_pending_action()
        return f"Cancelled. {_title_name(name)} routine was not deleted."

    if not _yes(text):
        return None

    _clear_pending_action()
    if pending.get("type") != "delete_routine":
        return "Cancelled the pending routine action."

    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM routines WHERE id=?",
            (pending["routine_id"],),
        ).fetchone()
        if not row:
            return "That routine no longer exists."
        conn.execute("DELETE FROM routine_steps WHERE routine_id=?", (row["id"],))
        conn.execute("DELETE FROM routine_runs WHERE routine_id=?", (row["id"],))
        conn.execute("DELETE FROM routines WHERE id=?", (row["id"],))
        conn.commit()
    finally:
        conn.close()

    return f"Deleted {_title_name(pending['name'])} routine."


# =========================================================
# EXECUTION / HISTORY
# =========================================================

def run_routine(name, executor, initiated_by="voice"):
    if executor is None:
        return "Routine execution is unavailable right now."

    row = _get_routine(name)
    if not row:
        return f"I could not find a routine named {_title_name(name)}."
    steps = _get_steps(row["id"])
    if not steps:
        return f"{_title_name(row['name'])} routine has no steps."

    conn = _connect()
    started = _iso()
    try:
        cur = conn.execute(
            """
            INSERT INTO routine_runs(routine_id, initiated_by, started_at, status, summary)
            VALUES (?, ?, ?, 'running', '')
            """,
            (row["id"], initiated_by, started),
        )
        run_id = int(cur.lastrowid)
        conn.commit()
    finally:
        conn.close()

    success_count = 0
    failure_count = 0
    stopped_at = None
    last_failure = ""

    for step in steps:
        command = str(step["command"])
        step_started = time.perf_counter()
        try:
            result = executor(command)
        except Exception as exc:
            result = f"Routine executor error: {type(exc).__name__}."
        duration_ms = max(0, int((time.perf_counter() - step_started) * 1000))
        result_text = str(result or "Command was not recognized.").strip()
        failed = _result_failed(result_text)
        status = "failed" if failed else "success"

        conn = _connect()
        try:
            conn.execute(
                """
                INSERT INTO routine_run_steps(run_id, step_position, command, result, status, duration_ms, occurred_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    int(step["position"]),
                    command,
                    result_text[:2000],
                    status,
                    duration_ms,
                    _iso(),
                ),
            )
            conn.commit()
        finally:
            conn.close()

        if failed:
            failure_count += 1
            last_failure = result_text
            if str(row["failure_policy"]) == "stop":
                stopped_at = int(step["position"])
                break
        else:
            success_count += 1

    if failure_count == 0:
        run_status = "completed"
        summary = f"{success_count} of {len(steps)} steps succeeded."
        spoken = f"{_title_name(row['name'])} routine completed. {summary}"
    elif stopped_at is not None:
        run_status = "failed"
        summary = (
            f"Stopped at step {stopped_at}. {success_count} step"
            + ("" if success_count == 1 else "s")
            + f" succeeded before the failure. {last_failure}"
        )
        spoken = f"{_title_name(row['name'])} routine stopped at step {stopped_at}. {last_failure}"
    else:
        run_status = "completed_with_errors"
        summary = f"{success_count} succeeded and {failure_count} failed."
        spoken = f"{_title_name(row['name'])} routine finished with errors. {summary}"

    conn = _connect()
    try:
        conn.execute(
            "UPDATE routine_runs SET finished_at=?, status=?, summary=? WHERE id=?",
            (_iso(), run_status, summary[:2000], run_id),
        )
        conn.commit()
    finally:
        conn.close()

    return spoken


def routine_history(name=None, limit=10):
    _ensure_initialized()
    conn = _connect()
    try:
        if name:
            row = _get_routine(name)
            if not row:
                return f"I could not find a routine named {_title_name(name)}."
            runs = conn.execute(
                """
                SELECT rr.*, r.name
                FROM routine_runs rr
                JOIN routines r ON r.id=rr.routine_id
                WHERE rr.routine_id=?
                ORDER BY rr.id DESC LIMIT ?
                """,
                (row["id"], int(limit)),
            ).fetchall()
        else:
            runs = conn.execute(
                """
                SELECT rr.*, r.name
                FROM routine_runs rr
                JOIN routines r ON r.id=rr.routine_id
                ORDER BY rr.id DESC LIMIT ?
                """,
                (int(limit),),
            ).fetchall()
    finally:
        conn.close()

    if not runs:
        return "There is no routine run history yet."

    lines = [f"Routine history: {len(runs)} recent run" + (":" if len(runs) != 1 else ":")]
    for index, run in enumerate(runs, start=1):
        when = str(run["started_at"]).replace("T", " ")
        lines.append(
            f"{index}. {_title_name(run['name'])} — {run['status']} — {when} — {run['summary']}"
        )
    return "\n".join(lines)


def routine_status():
    count = _count_routines()
    draft = _get_draft()
    draft_text = " No routine draft is active."
    if draft:
        draft_text = f" {_title_name(draft['name'])} routine is currently being edited."
    return (
        f"Routine automation is active with {count} saved routine"
        + ("." if count == 1 else "s.")
        + draft_text
        + " Scheduled routine execution is disabled in Phase 5B."
    )


# =========================================================
# COMMAND ROUTER
# =========================================================

def _normalize_routine_command(text):
    q = _clean_text(text)
    # Narrow ASR variants for the word routine only where the utterance already
    # looks like a routine-management command.
    if re.search(r"\b(?:routine|routin|routeen|routinee)\b", q):
        q = re.sub(r"\b(?:routin|routeen|routinee)\b", "routine", q)
    return q


def _looks_like_routine_command(q):
    if not q:
        return False
    if re.match(r"(?:what|whats|what's|why|how|explain|define|tell me|suggest|give me|recommend)\b", q):
        return False
    if re.search(r"\broutines?\b", q):
        return True
    if q.startswith("add step") or q.startswith("replace step") or q.startswith("remove step"):
        return True
    if q in {"save routine", "finish routine", "show current routine", "show routine draft", "cancel routine setup"}:
        return True
    return False


def handle_routine_command(text, executor=None):
    """Handle deterministic routine-management commands.

    Returns a response string when the utterance belongs to Phase 5B routines,
    otherwise returns None so the rest of Jarvis can handle it.
    """
    original = str(text or "").strip()
    q = _normalize_routine_command(original)

    # Pending routine-definition deletion owns yes/no only while active.
    pending_result = _handle_pending_confirmation(q)
    if pending_result is not None:
        return pending_result

    if not _looks_like_routine_command(q):
        return None

    _ensure_initialized()

    if q in {"routine status", "routines status", "automation routine status"}:
        return routine_status()

    if q in {"show routines", "list routines", "my routines", "show my routines"}:
        return list_routines()

    if q in {"show current routine", "show routine draft", "current routine", "routine draft"}:
        return _draft_summary()

    if q in {"save routine", "finish routine", "save current routine", "finish current routine"}:
        draft = _get_draft()
        if not draft:
            return "There is no routine draft to save."
        ok, message = _save_new_routine(
            draft["name"],
            draft["steps"],
            draft.get("failure_policy", "stop"),
        )
        if ok:
            _clear_draft()
        return message

    if q in {"cancel routine setup", "cancel routine draft", "discard routine", "discard routine draft"}:
        if not _get_draft():
            return "There is no routine draft to cancel."
        name = _get_draft()["name"]
        _clear_draft()
        return f"Discarded {_title_name(name)} routine draft."

    # One-shot or builder creation:
    # create routine study
    # create study routine
    # create study routine with open chrome then open vs code
    create_match = re.match(r"^create\s+routine\s+(.+)$", q)
    if create_match:
        body = create_match.group(1).strip()
    else:
        create_match = re.match(r"^create\s+(.+?)\s+routine(?:\s+with\s+(.+))?$", q)
        if create_match:
            name_part = create_match.group(1).strip()
            with_part = (create_match.group(2) or "").strip()
            body = name_part + (f" with {with_part}" if with_part else "")
        else:
            body = None

    if body is not None:
        if " with " in body:
            name, steps_text = body.split(" with ", 1)
            raw_steps = [part.strip() for part in re.split(r"\s+(?:and\s+)?then\s+", steps_text) if part.strip()]
        else:
            name = body
            raw_steps = []

        name = _clean_name(name)
        if not name:
            return "Tell me the routine name."
        if _get_routine(name):
            return f"A routine named {_title_name(name)} already exists."

        validated_steps = []
        for raw_step in raw_steps:
            ok, normalized, risk_or_message = validate_routine_step(raw_step)
            if not ok:
                return f"I did not create the routine. Step {len(validated_steps)+1}: {risk_or_message}"
            validated_steps.append(normalized)

        _set_draft(name, validated_steps)
        if validated_steps:
            return (
                f"Started {_title_name(name)} routine with {len(validated_steps)} step"
                + ("." if len(validated_steps) == 1 else "s.")
                + " Say save routine when you are finished."
            )
        return (
            f"Started {_title_name(name)} routine. Say add step followed by a safe action, "
            "then say save routine when you are finished."
        )

    add_saved_match = re.match(r"^add\s+step\s+(.+?)\s+to\s+(?:the\s+)?(.+?)\s+routine$", original, flags=re.IGNORECASE)
    if add_saved_match:
        command, name = add_saved_match.groups()
        return _add_step_to_saved(name.strip(), command.strip())

    add_match = re.match(r"^(?:add\s+step|routine\s+step)\s+(.+)$", original, flags=re.IGNORECASE)
    if add_match:
        draft = _get_draft()
        if not draft:
            return "Start a routine first, for example: create study routine."
        command = add_match.group(1).strip()
        ok, normalized, risk_or_message = validate_routine_step(command)
        if not ok:
            return risk_or_message

        updated = _touch_draft(lambda d: d["steps"].append(normalized))
        position = len(updated["steps"])
        return f"Added step {position}: {normalized}."

    replace_match = re.match(
        r"^replace\s+step\s+(\d+)\s+(?:in|of)\s+(.+?)\s+routine\s+with\s+(.+)$",
        original,
        flags=re.IGNORECASE,
    )
    if replace_match:
        number, name, command = replace_match.groups()
        return _replace_step(name.strip(), int(number), command.strip())

    remove_match = re.match(
        r"^remove\s+step\s+(\d+)\s+from\s+(.+?)\s+routine$",
        original,
        flags=re.IGNORECASE,
    )
    if remove_match:
        number, name = remove_match.groups()
        return _remove_step(name.strip(), int(number))

    rename_match = re.match(
        r"^rename\s+(?:routine\s+)?(.+?)\s+(?:routine\s+)?to\s+(.+)$",
        original,
        flags=re.IGNORECASE,
    )
    if rename_match:
        old_name, new_name = rename_match.groups()
        return _rename_routine(old_name.strip(), new_name.strip())

    policy_match = re.match(
        r"^set\s+(.+?)\s+routine\s+(?:failure\s+policy\s+)?to\s+(stop|continue)(?:\s+on\s+error)?$",
        q,
    )
    if policy_match:
        name, policy = policy_match.groups()
        return _set_failure_policy(name.strip(), policy)

    policy_match_2 = re.match(
        r"^set\s+(.+?)\s+routine\s+to\s+(stop|continue)\s+on\s+error$",
        q,
    )
    if policy_match_2:
        name, policy = policy_match_2.groups()
        return _set_failure_policy(name.strip(), policy)

    run_patterns = [
        r"^(?:run|start)\s+routine\s+(.+)$",
        r"^(?:run|start)\s+(.+?)\s+routine$",
    ]
    for pattern in run_patterns:
        match = re.match(pattern, original, flags=re.IGNORECASE)
        if match:
            return run_routine(match.group(1).strip(), executor=executor)

    history_match = re.match(r"^routine\s+history(?:\s+for\s+(.+))?$", original, flags=re.IGNORECASE)
    if history_match:
        name = (history_match.group(1) or "").strip()
        return routine_history(name or None)

    show_match = re.match(r"^show\s+(?:the\s+)?(.+?)\s+routine$", original, flags=re.IGNORECASE)
    if show_match:
        name = show_match.group(1).strip()
        if _name_key(name) in {"current", "draft"}:
            return _draft_summary()
        return show_routine(name)

    show_match_2 = re.match(r"^show\s+routine\s+(.+)$", original, flags=re.IGNORECASE)
    if show_match_2:
        return show_routine(show_match_2.group(1).strip())

    delete_match = re.match(r"^(?:delete|remove)\s+(?:routine\s+)?(.+?)(?:\s+routine)?$", original, flags=re.IGNORECASE)
    if delete_match:
        name = delete_match.group(1).strip()
        row = _get_routine(name)
        if not row:
            return f"I could not find a routine named {_title_name(name)}."
        _set_pending_delete(row)
        return f"Delete {_title_name(row['name'])} routine? Say yes to confirm or no to cancel."

    # If the utterance clearly belongs to routines but no deterministic form
    # matched, do not let the conversational LLM pretend it changed a routine.
    return (
        "I could not understand that routine command. You can say create study routine, "
        "add step open Chrome, save routine, run study routine, show routines, or routine history."
    )
