import os
import re
import sqlite3
import threading
from datetime import datetime, timedelta


# =========================================================
# PATHS / DATABASE
# =========================================================

BASE_DIR = os.path.dirname(__file__)
PROJECT_ROOT = os.path.abspath(os.path.join(BASE_DIR, ".."))
DEFAULT_DB_PATH = os.path.join(
    PROJECT_ROOT,
    "data",
    "productivity",
    "jarvis_schedule.db",
)
DB_PATH = os.path.abspath(
    os.environ.get("JARVIS_SCHEDULER_DB", DEFAULT_DB_PATH)
)

_DB_INIT_LOCK = threading.Lock()
_DB_INITIALIZED = False
_LAST_FIRED_ITEM = None


# =========================================================
# CONSTANTS
# =========================================================

VALID_KINDS = {"reminder", "timer", "alarm"}
WEEKDAYS = {
    "monday": 0,
    "tuesday": 1,
    "wednesday": 2,
    "thursday": 3,
    "friday": 4,
    "saturday": 5,
    "sunday": 6,
}

NUMBER_WORDS = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}


# =========================================================
# DATABASE HELPERS
# =========================================================

def _connect():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def initialize_scheduler():
    global _DB_INITIALIZED

    if _DB_INITIALIZED:
        return {
            "database": DB_PATH,
            "active_count": _count_active(),
        }

    with _DB_INIT_LOCK:
        if _DB_INITIALIZED:
            return {
                "database": DB_PATH,
                "active_count": _count_active(),
            }

        conn = _connect()
        try:
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS scheduled_items (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    kind TEXT NOT NULL,
                    message TEXT NOT NULL,
                    due_at TEXT NOT NULL,
                    recurrence TEXT NOT NULL DEFAULT 'none',
                    recurrence_value TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'active',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    last_fired_at TEXT,
                    source_text TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_scheduled_items_active_due
                ON scheduled_items(status, due_at)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schedule_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    schedule_id INTEGER,
                    event_type TEXT NOT NULL,
                    occurred_at TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT ''
                )
                """
            )
            conn.commit()
            _DB_INITIALIZED = True
        finally:
            conn.close()

    return {
        "database": DB_PATH,
        "active_count": _count_active(),
    }


def _ensure_initialized():
    if not _DB_INITIALIZED:
        initialize_scheduler()


def _now_value(now=None):
    if now is None:
        now = datetime.now()
    return now.replace(microsecond=0)


def _iso(dt):
    return dt.replace(microsecond=0).isoformat(timespec="seconds")


def _from_iso(value):
    return datetime.fromisoformat(str(value))


def _log_event(conn, schedule_id, event_type, detail="", now=None):
    when = _now_value(now)
    conn.execute(
        """
        INSERT INTO schedule_events(schedule_id, event_type, occurred_at, detail)
        VALUES (?, ?, ?, ?)
        """,
        (
            schedule_id,
            str(event_type),
            _iso(when),
            str(detail or ""),
        ),
    )


def _count_active(kind=None):
    _ensure_initialized()
    conn = _connect()
    try:
        if kind in VALID_KINDS:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM scheduled_items WHERE status='active' AND kind=?",
                (kind,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM scheduled_items WHERE status='active'"
            ).fetchone()
        return int(row["n"] if row else 0)
    finally:
        conn.close()


# =========================================================
# TEXT / TIME PARSING
# =========================================================

def _clean_text(text):
    value = str(text or "").strip().lower()
    value = value.replace("’", "'")
    value = value.replace("a.m.", "am").replace("p.m.", "pm")
    value = value.replace("a.m", "am").replace("p.m", "pm")
    value = re.sub(r"\s+", " ", value)
    return value.strip(" .,!?")


def _parse_number_phrase(value):
    text = _clean_text(value)
    if re.fullmatch(r"\d+(?:\.\d+)?", text):
        return float(text)

    if text in {"a", "an", "one"}:
        return 1.0

    tokens = re.findall(r"[a-z]+", text)
    if not tokens:
        return None

    total = 0
    current = 0
    saw = False
    for token in tokens:
        if token == "and":
            continue
        if token == "half":
            if len(tokens) == 1:
                return 0.5
            return None
        if token not in NUMBER_WORDS:
            return None
        saw = True
        number = NUMBER_WORDS[token]
        if number >= 20 and number % 10 == 0:
            current += number
        else:
            current += number
    if not saw:
        return None
    total += current
    return float(total)


def _parse_duration(text):
    q = _clean_text(text)

    half_hour = re.search(r"\b(?:half an hour|half hour)\b", q)
    if half_hour:
        return timedelta(minutes=30), half_hour.span()

    pattern = re.compile(
        r"\b(\d+(?:\.\d+)?|(?:one|two|three|four|five|six|seven|eight|nine|ten|"
        r"eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
        r"twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)(?:[- ](?:one|two|three|four|five|six|seven|eight|nine))?|a|an)\s*"
        r"(seconds?|secs?|minutes?|mins?|hours?|hrs?)\b",
        flags=re.IGNORECASE,
    )
    match = pattern.search(q)
    if not match:
        return None, None

    amount = _parse_number_phrase(match.group(1).replace("-", " "))
    if amount is None or amount <= 0:
        return None, None

    unit = match.group(2).lower()
    if unit.startswith("sec"):
        delta = timedelta(seconds=amount)
    elif unit.startswith("min"):
        delta = timedelta(minutes=amount)
    else:
        delta = timedelta(hours=amount)
    return delta, match.span()


def _parse_clock(text):
    q = _clean_text(text)
    # Accept: 8 pm, 8:30 pm, 8 30 pm, 20:30, 20 30.
    match = re.search(
        r"\b(\d{1,2})(?:(?::|\s)(\d{2}))?\s*(am|pm)?\b",
        q,
        flags=re.IGNORECASE,
    )
    if not match:
        return None, None, None

    hour = int(match.group(1))
    minute = int(match.group(2) or 0)
    ampm = (match.group(3) or "").lower()

    if minute > 59:
        return None, None, "I could not understand that time."

    if ampm:
        if not 1 <= hour <= 12:
            return None, None, "I could not understand that time."
        if ampm == "am":
            hour = 0 if hour == 12 else hour
        else:
            hour = 12 if hour == 12 else hour + 12
    else:
        if hour > 23:
            return None, None, "I could not understand that time."
        if 1 <= hour <= 12:
            return None, None, "Please say AM or PM so I schedule the correct time."

    return (hour, minute), match.span(), None


def _next_clock_datetime(hour, minute, now=None, day_offset=0):
    current = _now_value(now)
    target_date = (current + timedelta(days=day_offset)).date()
    target = datetime.combine(target_date, datetime.min.time()).replace(
        hour=hour,
        minute=minute,
        second=0,
    )
    if day_offset == 0 and target <= current:
        target += timedelta(days=1)
    return target


def _weekday_datetime(weekday, hour, minute, now=None, recurring=False):
    current = _now_value(now)
    days_ahead = (weekday - current.weekday()) % 7
    target = datetime.combine(
        (current + timedelta(days=days_ahead)).date(),
        datetime.min.time(),
    ).replace(hour=hour, minute=minute, second=0)

    if target <= current:
        target += timedelta(days=7)
    return target


def _format_clock(dt):
    hour = dt.hour
    suffix = "AM" if hour < 12 else "PM"
    h12 = hour % 12 or 12
    if dt.minute:
        return f"{h12}:{dt.minute:02d} {suffix}"
    return f"{h12} {suffix}"


def _format_due(dt, now=None):
    current = _now_value(now)
    today = current.date()
    if dt.date() == today:
        return f"today at {_format_clock(dt)}"
    if dt.date() == today + timedelta(days=1):
        return f"tomorrow at {_format_clock(dt)}"
    return f"{dt.strftime('%A, %d %B')} at {_format_clock(dt)}"


def _pretty_message(text):
    value = re.sub(r"\s+", " ", str(text or "")).strip(" .,!?")
    if not value:
        return ""
    return value[0].upper() + value[1:]


# =========================================================
# CRUD
# =========================================================

def _create_item(kind, message, due_at, recurrence="none", recurrence_value="", source_text="", now=None):
    _ensure_initialized()
    if kind not in VALID_KINDS:
        raise ValueError("Unsupported schedule kind")

    current = _now_value(now)
    due_at = due_at.replace(microsecond=0)
    message = _pretty_message(message) or ("Timer" if kind == "timer" else "Alarm" if kind == "alarm" else "Reminder")

    conn = _connect()
    try:
        # Deduplicate accidental immediate repeats of the same request.
        existing = conn.execute(
            """
            SELECT id FROM scheduled_items
            WHERE status='active' AND kind=? AND lower(message)=lower(?)
              AND due_at=? AND recurrence=? AND recurrence_value=?
            LIMIT 1
            """,
            (kind, message, _iso(due_at), recurrence, recurrence_value),
        ).fetchone()
        if existing:
            return int(existing["id"]), False

        cur = conn.execute(
            """
            INSERT INTO scheduled_items(
                kind, message, due_at, recurrence, recurrence_value,
                status, created_at, updated_at, source_text
            ) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?)
            """,
            (
                kind,
                message,
                _iso(due_at),
                recurrence,
                recurrence_value,
                _iso(current),
                _iso(current),
                str(source_text or ""),
            ),
        )
        schedule_id = int(cur.lastrowid)
        _log_event(conn, schedule_id, "created", source_text, now=current)
        conn.commit()
        return schedule_id, True
    finally:
        conn.close()


def _active_rows(kind=None):
    _ensure_initialized()
    conn = _connect()
    try:
        if kind in VALID_KINDS:
            rows = conn.execute(
                """
                SELECT * FROM scheduled_items
                WHERE status='active' AND kind=?
                ORDER BY due_at ASC, id ASC
                """,
                (kind,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT * FROM scheduled_items
                WHERE status='active'
                ORDER BY due_at ASC, id ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()


def _cancel_index(kind, index, now=None):
    rows = _active_rows(kind if kind in VALID_KINDS else None)
    if index < 1 or index > len(rows):
        label = kind if kind in VALID_KINDS else "schedule"
        return f"That {label} number does not exist."

    row = rows[index - 1]
    current = _now_value(now)
    conn = _connect()
    try:
        conn.execute(
            """
            UPDATE scheduled_items
            SET status='cancelled', updated_at=?
            WHERE id=? AND status='active'
            """,
            (_iso(current), row["id"]),
        )
        _log_event(conn, row["id"], "cancelled", now=current)
        conn.commit()
    finally:
        conn.close()

    return f"Cancelled {row['kind']} {index}: {row['message']}."


def list_schedule(kind=None, now=None, limit=20):
    rows = _active_rows(kind if kind in VALID_KINDS else None)
    label = {
        "reminder": "reminders",
        "timer": "timers",
        "alarm": "alarms",
    }.get(kind, "scheduled items")

    if not rows:
        return f"You have no active {label}."

    shown = rows[: max(1, int(limit))]
    header = f"Active {label}:"
    if len(rows) > len(shown):
        header = f"Active {label}: showing {len(shown)} of {len(rows)} items:"

    lines = [header]
    for number, row in enumerate(shown, start=1):
        due = _from_iso(row["due_at"])
        recurrence = str(row.get("recurrence") or "none")
        repeat = ""
        if recurrence == "daily":
            repeat = " — repeats daily"
        elif recurrence == "weekly":
            weekday = str(row.get("recurrence_value") or "").title()
            repeat = f" — repeats every {weekday}" if weekday else " — repeats weekly"
        lines.append(
            f"{number}. [{str(row['kind']).upper()}] {row['message']} — {_format_due(due, now=now)}{repeat}"
        )
    return "\n".join(lines)


def next_scheduled_item(kind=None, now=None):
    rows = _active_rows(kind if kind in VALID_KINDS else None)
    label = kind if kind in VALID_KINDS else "scheduled item"
    if not rows:
        plural = {"reminder": "reminders", "timer": "timers", "alarm": "alarms"}.get(kind, "scheduled items")
        return f"You have no active {plural}."
    row = rows[0]
    due = _from_iso(row["due_at"])
    return f"Your next {label} is {row['message']} {_format_due(due, now=now)}."


def scheduler_status(now=None):
    rows = _active_rows()
    if not rows:
        return "Productivity scheduler is active. There are no active reminders, timers, or alarms."

    counts = {kind: 0 for kind in VALID_KINDS}
    for row in rows:
        if row["kind"] in counts:
            counts[row["kind"]] += 1
    next_due = _from_iso(rows[0]["due_at"])
    return (
        "Productivity scheduler is active with "
        f"{counts['reminder']} reminder(s), {counts['timer']} timer(s), and {counts['alarm']} alarm(s). "
        f"Next: {rows[0]['message']} {_format_due(next_due, now=now)}."
    )


# =========================================================
# DUE EVENT CLAIMING
# =========================================================

def _advance_recurrence(due_at, recurrence, now):
    next_due = due_at
    step = timedelta(days=1 if recurrence == "daily" else 7)
    while next_due <= now:
        next_due += step
    return next_due


def pop_due_notifications(limit=1, now=None):
    global _LAST_FIRED_ITEM

    _ensure_initialized()
    current = _now_value(now)
    limit = max(1, min(int(limit), 10))
    notifications = []

    conn = _connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        rows = conn.execute(
            """
            SELECT * FROM scheduled_items
            WHERE status='active' AND due_at<=?
            ORDER BY due_at ASC, id ASC
            LIMIT ?
            """,
            (_iso(current), limit),
        ).fetchall()

        for row_obj in rows:
            row = dict(row_obj)
            due = _from_iso(row["due_at"])
            recurrence = str(row.get("recurrence") or "none")

            if recurrence in {"daily", "weekly"}:
                next_due = _advance_recurrence(due, recurrence, current)
                conn.execute(
                    """
                    UPDATE scheduled_items
                    SET due_at=?, last_fired_at=?, updated_at=?
                    WHERE id=? AND status='active'
                    """,
                    (_iso(next_due), _iso(current), _iso(current), row["id"]),
                )
            else:
                conn.execute(
                    """
                    UPDATE scheduled_items
                    SET status='completed', last_fired_at=?, updated_at=?
                    WHERE id=? AND status='active'
                    """,
                    (_iso(current), _iso(current), row["id"]),
                )

            _log_event(conn, row["id"], "fired", now=current)

            if row["kind"] == "timer":
                text = "Timer finished."
                if row["message"] and row["message"].lower() != "timer":
                    text += f" {row['message']}."
            elif row["kind"] == "alarm":
                text = f"Alarm: {row['message']}."
            else:
                text = f"Reminder: {row['message']}."

            notification = {
                "id": row["id"],
                "kind": row["kind"],
                "message": row["message"],
                "text": text,
                "fired_at": _iso(current),
            }
            notifications.append(notification)
            _LAST_FIRED_ITEM = notification

        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    return notifications


# =========================================================
# COMMAND PARSERS
# =========================================================

def _parse_relative_reminder(q, now):
    # remind me in 10 minutes to drink water
    match = re.match(r"^remind me (?:in|after) (.+?) to (.+)$", q)
    if match:
        delta, _ = _parse_duration(match.group(1))
        if delta:
            return match.group(2).strip(), now + delta

    # remind me to drink water in 10 minutes
    match = re.match(r"^remind me to (.+?) (?:in|after) (.+)$", q)
    if match:
        delta, _ = _parse_duration(match.group(2))
        if delta:
            return match.group(1).strip(), now + delta

    return None


def _parse_reminder_at(q, now):
    # Recurring daily.
    match = re.match(r"^remind me every day at (.+?) to (.+)$", q)
    if match:
        time_text, message = match.group(1), match.group(2)
    else:
        match = (
            re.match(r"^remind me to (.+?) every day at (.+)$", q)
            or re.match(r"^remind me every day to (.+?) at (.+)$", q)
        )
        if match:
            message, time_text = match.group(1), match.group(2)
        else:
            message = time_text = None

    if message is not None:
        clock, _, error = _parse_clock(time_text)
        if error:
            return {"error": error}
        if clock:
            due = _next_clock_datetime(clock[0], clock[1], now=now)
            return {
                "message": message.strip(),
                "due": due,
                "recurrence": "daily",
                "recurrence_value": "",
            }

    # Recurring weekday.
    weekday_names = "|".join(WEEKDAYS.keys())
    match = re.match(rf"^remind me every ({weekday_names}) at (.+?) to (.+)$", q)
    if not match:
        match = re.match(rf"^remind me to (.+?) every ({weekday_names}) at (.+)$", q)
        if match:
            message, weekday_name, time_text = match.group(1), match.group(2), match.group(3)
        else:
            message = weekday_name = time_text = None
    else:
        weekday_name, time_text, message = match.group(1), match.group(2), match.group(3)

    if message is not None:
        clock, _, error = _parse_clock(time_text)
        if error:
            return {"error": error}
        if clock:
            due = _weekday_datetime(WEEKDAYS[weekday_name], clock[0], clock[1], now=now, recurring=True)
            return {
                "message": message.strip(),
                "due": due,
                "recurrence": "weekly",
                "recurrence_value": weekday_name,
            }

    # tomorrow/today at TIME to MESSAGE
    match = re.match(r"^remind me (today|tomorrow) at (.+?) to (.+)$", q)
    if match:
        day_word, time_text, message = match.groups()
        clock, _, error = _parse_clock(time_text)
        if error:
            return {"error": error}
        if clock:
            due = _next_clock_datetime(
                clock[0], clock[1], now=now,
                day_offset=1 if day_word == "tomorrow" else 0,
            )
            # For explicit today, do not silently roll to tomorrow.
            if day_word == "today" and due.date() != now.date():
                return {"error": "That time has already passed today."}
            return {"message": message.strip(), "due": due, "recurrence": "none", "recurrence_value": ""}

    # remind me to MESSAGE tomorrow/today at TIME
    match = re.match(r"^remind me to (.+?) (today|tomorrow) at (.+)$", q)
    if match:
        message, day_word, time_text = match.groups()
        clock, _, error = _parse_clock(time_text)
        if error:
            return {"error": error}
        if clock:
            due = _next_clock_datetime(
                clock[0], clock[1], now=now,
                day_offset=1 if day_word == "tomorrow" else 0,
            )
            if day_word == "today" and due.date() != now.date():
                return {"error": "That time has already passed today."}
            return {"message": message.strip(), "due": due, "recurrence": "none", "recurrence_value": ""}

    # next weekday at TIME.
    match = re.match(rf"^remind me (?:on )?({weekday_names}) at (.+?) to (.+)$", q)
    if match:
        weekday_name, time_text, message = match.groups()
        clock, _, error = _parse_clock(time_text)
        if error:
            return {"error": error}
        if clock:
            due = _weekday_datetime(WEEKDAYS[weekday_name], clock[0], clock[1], now=now)
            return {"message": message.strip(), "due": due, "recurrence": "none", "recurrence_value": ""}

    match = re.match(rf"^remind me to (.+?) (?:on )?({weekday_names}) at (.+)$", q)
    if match:
        message, weekday_name, time_text = match.groups()
        clock, _, error = _parse_clock(time_text)
        if error:
            return {"error": error}
        if clock:
            due = _weekday_datetime(WEEKDAYS[weekday_name], clock[0], clock[1], now=now)
            return {"message": message.strip(), "due": due, "recurrence": "none", "recurrence_value": ""}

    # Generic at TIME.
    match = re.match(r"^remind me at (.+?) to (.+)$", q)
    if match:
        time_text, message = match.groups()
        clock, _, error = _parse_clock(time_text)
        if error:
            return {"error": error}
        if clock:
            due = _next_clock_datetime(clock[0], clock[1], now=now)
            return {"message": message.strip(), "due": due, "recurrence": "none", "recurrence_value": ""}

    match = re.match(r"^remind me to (.+?) at (.+)$", q)
    if match:
        message, time_text = match.groups()
        clock, _, error = _parse_clock(time_text)
        if error:
            return {"error": error}
        if clock:
            due = _next_clock_datetime(clock[0], clock[1], now=now)
            return {"message": message.strip(), "due": due, "recurrence": "none", "recurrence_value": ""}

    return None


def _handle_reminder(q, original, now):
    relative = _parse_relative_reminder(q, now)
    if relative:
        message, due = relative
        _, created = _create_item("reminder", message, due, source_text=original, now=now)
        if not created:
            return f"That reminder is already scheduled for {_format_due(due, now=now)}."
        return f"Reminder set for {_format_due(due, now=now)}: {_pretty_message(message)}."

    parsed = _parse_reminder_at(q, now)
    if parsed:
        if parsed.get("error"):
            return parsed["error"]
        _, created = _create_item(
            "reminder",
            parsed["message"],
            parsed["due"],
            recurrence=parsed["recurrence"],
            recurrence_value=parsed["recurrence_value"],
            source_text=original,
            now=now,
        )
        if not created:
            return f"That reminder is already scheduled for {_format_due(parsed['due'], now=now)}."
        if parsed["recurrence"] == "daily":
            return f"Daily reminder set for {_format_clock(parsed['due'])}: {_pretty_message(parsed['message'])}."
        if parsed["recurrence"] == "weekly":
            return (
                f"Weekly reminder set for every {parsed['recurrence_value'].title()} at "
                f"{_format_clock(parsed['due'])}: {_pretty_message(parsed['message'])}."
            )
        return f"Reminder set for {_format_due(parsed['due'], now=now)}: {_pretty_message(parsed['message'])}."

    if q.startswith("remind me"):
        if " at " in q and not re.search(r"\b(?:am|pm)\b", q):
            return "Please include a clear time with AM or PM."
        return (
            "Tell me when and what to remind you about. For example: "
            "remind me in 10 minutes to drink water."
        )
    return None


def _handle_timer(q, original, now):
    match = re.match(r"^(?:set|start)?\s*(?:a\s+)?timer(?:\s+for)?\s+(.+)$", q)
    if not match:
        return None

    rest = match.group(1).strip()
    delta, span = _parse_duration(rest)
    if not delta:
        return "Tell me the timer duration, for example: set timer for 10 minutes."

    message = "Timer"
    # Optional labels: "10 minutes for pasta" or "10 minutes to check tea".
    after = (rest[:span[0]] + " " + rest[span[1]:]).strip(" ,.-")
    after = re.sub(r"^(?:for|to)\s+", "", after).strip()
    if after:
        message = after

    due = now + delta
    _, created = _create_item("timer", message, due, source_text=original, now=now)
    if not created:
        return "That timer is already running."

    seconds = int(delta.total_seconds())
    if seconds % 3600 == 0:
        duration_text = f"{seconds // 3600} hour" + ("s" if seconds // 3600 != 1 else "")
    elif seconds % 60 == 0:
        duration_text = f"{seconds // 60} minute" + ("s" if seconds // 60 != 1 else "")
    else:
        duration_text = f"{seconds} seconds"
    return f"Timer set for {duration_text}."


def _handle_alarm(q, original, now):
    match = re.match(r"^(?:set\s+)?(?:an\s+)?alarm\s+(?:for|at)\s+(.+)$", q)
    if not match:
        return None

    rest = match.group(1).strip()
    day_offset = None
    day_match = re.search(r"\b(today|tomorrow)\b", rest)
    if day_match:
        day_offset = 1 if day_match.group(1) == "tomorrow" else 0
        rest = (rest[:day_match.start()] + " " + rest[day_match.end():]).strip(" ,.-")
        rest = re.sub(r"^at\s+", "", rest).strip()
    clock, span, error = _parse_clock(rest)
    if error:
        return error
    if not clock:
        return "Tell me the alarm time, for example: set alarm for 7 AM."

    if day_offset is None:
        due = _next_clock_datetime(clock[0], clock[1], now=now)
    else:
        due = (now + timedelta(days=day_offset)).replace(
            hour=clock[0], minute=clock[1], second=0, microsecond=0
        )
        if day_offset == 0 and due <= now:
            return "That time has already passed today."
    remaining = (rest[:span[0]] + " " + rest[span[1]:]).strip(" ,.-")
    remaining = re.sub(r"^(?:for|to|at)\s+", "", remaining).strip()
    message = remaining or f"Alarm for {_format_clock(due)}"
    _, created = _create_item("alarm", message, due, source_text=original, now=now)
    if not created:
        return f"That alarm is already set for {_format_due(due, now=now)}."
    return f"Alarm set for {_format_due(due, now=now)}."


def _handle_snooze(q, now):
    global _LAST_FIRED_ITEM
    match = re.match(r"^snooze(?: it)?(?: for)?\s+(.+)$", q)
    if not match:
        return None
    delta, _ = _parse_duration(match.group(1))
    if not delta:
        return "Tell me how long to snooze it for."
    if not _LAST_FIRED_ITEM:
        return "There is no recent reminder, timer, or alarm to snooze."

    item = dict(_LAST_FIRED_ITEM)
    kind = item.get("kind") if item.get("kind") in VALID_KINDS else "reminder"
    due = now + delta
    _create_item(kind, item.get("message") or "Reminder", due, source_text="snooze", now=now)
    minutes = max(1, round(delta.total_seconds() / 60))
    return f"Snoozed for {minutes} minute" + ("s." if minutes != 1 else ".")


def _looks_like_scheduler_command(q):
    if not q:
        return False
    if q.startswith("remind me") or re.match(r"^set\s+(?:a\s+)?reminder\b", q):
        return True
    if re.match(r"^(?:set|start)?\s*(?:a\s+)?timer\b", q):
        return True
    if re.match(r"^(?:set\s+)?(?:an\s+)?alarm\b", q):
        return True
    if q.startswith("snooze"):
        return True
    if re.match(r"^(?:cancel|delete|remove|stop)\s+(?:reminder|timer|alarm|schedule|scheduled item)\b", q):
        return True
    if q in {
        "scheduler status", "schedulier status", "schedule status", "productivity status", "reminder status",
        "show schedule", "show my schedule", "list schedule", "scheduled items",
        "show scheduled items", "show reminder", "show reminders", "show my reminder", "show my reminders",
        "list reminders", "my reminders", "what reminders do i have", "do i have any reminders",
        "show timers", "show my timers", "list timers", "my timers", "what timers do i have", "do i have any timers",
        "show alarms", "show my alarms", "list alarms", "my alarms", "what alarms do i have", "do i have any alarms",
        "next reminder", "next timer", "next alarm", "next scheduled item", "next schedule",
    }:
        return True
    return False


def handle_scheduler_command(text, now=None):
    """Handle only deterministic scheduling commands.

    Returns a response string for scheduler commands, otherwise None.
    """
    original = str(text or "").strip()
    q = _clean_text(original)

    # Narrow voice/ASR normalization for observed scheduler phrases. This is
    # local to the deterministic scheduler and does not alter normal speech.
    q = re.sub(r"^schedulier\s+status$", "scheduler status", q)
    q = re.sub(
        r"^(?:everyday|every day|daily)\s+remind me\b",
        lambda m: "remind me" if "every day" in q[m.end():] else "remind me every day",
        q,
    )

    if not _looks_like_scheduler_command(q):
        return None

    _ensure_initialized()
    current = _now_value(now)

    # Natural alias: "set a reminder ..." uses the same deterministic parser
    # as "remind me ...". This rewrite is local to scheduler commands only.
    reminder_alias = re.match(r"^set\s+(?:a\s+)?reminder(?:\s+(.+))?$", q)
    if reminder_alias:
        rest = (reminder_alias.group(1) or "").strip()
        if not rest:
            return "Tell me when and what to remind you about."
        if rest.startswith("for "):
            rest = "at " + rest[4:].strip()
        q = "remind me " + rest

    # Status / lists.
    if q in {
        "scheduler status",
        "schedule status",
        "productivity status",
        "reminder status",
    }:
        return scheduler_status(now=current)

    if q in {
        "show schedule",
        "show my schedule",
        "list schedule",
        "scheduled items",
        "show scheduled items",
    }:
        return list_schedule(now=current)

    if q in {
        "show reminder",
        "show reminders",
        "show my reminder",
        "show my reminders",
        "list reminders",
        "my reminders",
        "what reminders do i have",
        "do i have any reminders",
    }:
        return list_schedule("reminder", now=current)

    if q in {
        "show timers",
        "show my timers",
        "list timers",
        "my timers",
        "what timers do i have",
        "do i have any timers",
    }:
        return list_schedule("timer", now=current)

    if q in {
        "show alarms",
        "show my alarms",
        "list alarms",
        "my alarms",
        "what alarms do i have",
        "do i have any alarms",
    }:
        return list_schedule("alarm", now=current)

    if q == "next reminder":
        return next_scheduled_item("reminder", now=current)
    if q == "next timer":
        return next_scheduled_item("timer", now=current)
    if q == "next alarm":
        return next_scheduled_item("alarm", now=current)
    if q in {"next scheduled item", "next schedule"}:
        return next_scheduled_item(now=current)

    # Helpful incomplete scheduler prompts must not fall through to the LLM.
    if q in {"timer", "set timer", "start timer", "set a timer", "start a timer"}:
        return "Tell me the timer duration, for example: set timer for 10 minutes."
    if q in {"alarm", "set alarm", "set an alarm"}:
        return "Tell me the alarm time, for example: set alarm for 7 AM."
    if q in {"reminder", "set reminder", "set a reminder"}:
        return "Tell me when and what to remind you about."

    # Cancellation uses the current sorted active list for that kind.
    cancel_match = re.match(
        r"^(?:cancel|delete|remove|stop)\s+(reminder|timer|alarm|schedule|scheduled item)\s+(\d+)$",
        q,
    )
    if cancel_match:
        label, number = cancel_match.groups()
        kind = label if label in VALID_KINDS else None
        return _cancel_index(kind, int(number), now=current)

    # Snooze the most recently fired notification.
    snooze_result = _handle_snooze(q, current)
    if snooze_result is not None:
        return snooze_result

    # Creation commands.
    reminder_result = _handle_reminder(q, original, current)
    if reminder_result is not None:
        return reminder_result

    timer_result = _handle_timer(q, original, current)
    if timer_result is not None:
        return timer_result

    alarm_result = _handle_alarm(q, original, current)
    if alarm_result is not None:
        return alarm_result

    # The utterance was recognized as scheduler-related but no deterministic
    # parser accepted it. Do not fall through to the conversational model and
    # let it falsely claim a reminder/timer/alarm was created.
    return (
        "I could not understand that schedule request. "
        "Try: remind me every day at 8 PM to revise, set timer for 10 minutes, "
        "or show reminders."
    )
