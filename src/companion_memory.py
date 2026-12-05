"""Movie-Jarvis companion memory: dated reminders, proactive check-ins, and recent action log."""
from __future__ import annotations

import json
import os
import re
import time
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional

_DATA_FILE = Path(__file__).resolve().parent.parent / "data" / "companion_memory.json"

_ACTIVE_CHECKIN: dict | None = None
_RECENT_ACTIONS: list[dict] = []
_MAX_RECENT_ACTIONS = 12


def _default_store() -> dict:
    return {
        "events": [],
        "recent_actions": [],
        "last_day_checkin_date": "",
    }


def _load_store(path: Path | None = None) -> dict:
    target = path or _DATA_FILE
    if not target.exists():
        return _default_store()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            raw.setdefault("events", [])
            raw.setdefault("recent_actions", [])
            raw.setdefault("last_day_checkin_date", "")
            return raw
    except Exception:
        pass
    return _default_store()


def _save_store(data: dict, path: Path | None = None) -> None:
    target = path or _DATA_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        tmp = target.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, target)
    except Exception:
        pass


# =========================================================
# RECENT ACTION MEMORY
# =========================================================

_SKIP_ACTION_PREFIXES = (
    "exit", "quit", "bye", "ok exit", "ok, exit",
    "do you remember what you did", "what did you do", "abhi kya kiya",
)


def record_action(command: str, result: str, *, path: Path | None = None) -> None:
    cmd = (command or "").strip()
    res = (result or "").strip()
    if not cmd or not res:
        return
    low = cmd.lower()
    if any(low.startswith(p) for p in _SKIP_ACTION_PREFIXES):
        return
    entry = {
        "time": datetime.now().strftime("%I:%M %p"),
        "date": date.today().isoformat(),
        "command": cmd[:120],
        "result": res.splitlines()[0][:140],
    }
    _RECENT_ACTIONS.append(entry)
    if len(_RECENT_ACTIONS) > _MAX_RECENT_ACTIONS:
        del _RECENT_ACTIONS[:-_MAX_RECENT_ACTIONS]

    store = _load_store(path)
    saved = list(store.get("recent_actions") or [])
    saved.append(entry)
    store["recent_actions"] = saved[-8:]
    _save_store(store, path)


def get_recent_actions(limit: int = 5, *, path: Path | None = None) -> list[dict]:
    if _RECENT_ACTIONS:
        return _RECENT_ACTIONS[-limit:]
    store = _load_store(path)
    return list(store.get("recent_actions") or [])[-limit:]


def get_recent_actions_summary(limit: int = 4, *, path: Path | None = None) -> str:
    items = get_recent_actions(limit=limit, path=path)
    if not items:
        return "Abhi tak is session mein maine koi khaas system action run nahi kiya hai."
    parts = [f"{i}. {it['command']} -> {it['result']}" for i, it in enumerate(items, 1)]
    return "Abhi haal hi mein maine yeh kaam kiye hain: " + " | ".join(parts)


# =========================================================
# DATE & PERSONAL EVENT CAPTURE
# =========================================================

_WEEKDAYS = {
    "monday": 0, "somvar": 0, "somvaar": 0,
    "tuesday": 1, "mangalvar": 1, "mangalvaar": 1,
    "wednesday": 2, "budhvar": 2, "budhvaar": 2,
    "thursday": 3, "guruvar": 3, "guruvaar": 3,
    "friday": 4, "shukravar": 4, "shukravaar": 4,
    "saturday": 5, "shanivar": 5, "shanivaar": 5,
    "sunday": 6, "ravivar": 6, "ravivaar": 6,
}

_MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}

_QUESTION_RE = re.compile(
    r"\?|\b(who|what|when|where|why|how|kaun|kya|kab|kahan|kyun|kyu|kaise|kaisa|kaisi|kitna)\b",
    re.IGNORECASE,
)
_OS_CMD_PREFIX_RE = re.compile(
    r"^\s*(open|close|find|search|take|minimize|maximize|switch|delete|remove|play|lock|shutdown|restart|analyze)\b",
    re.IGNORECASE,
)
_EXPLICIT_REMEMBER_RE = re.compile(
    r"\b(yaad\s+rakhna|yaad\s+rakh|yaad\s+dilana|yaad\s+dila\s+dena|remind\s+me|remember\s+that|don'?t\s+let\s+me\s+forget|note\s+kar\s*lo|note\s+karle)\b",
    re.IGNORECASE,
)
_EVENT_TASK_RE = re.compile(
    r"\b(birthday|bday|b'day|anniversary|exam|paper|viva|demo|presentation|interview|meeting|appointment|"
    r"assignment|submission|submit|kaam\s+hai|kaam\s+karna|karna\s+hai|jana\s+hai|jaana\s+hai|dena\s+hai|"
    r"lena\s+hai|wish\s+karna|call\s+karna|have\s+to|need\s+to)\b",
    re.IGNORECASE,
)


def _extract_due_date(text: str, today: date | None = None) -> tuple[Optional[date], str]:
    base = today or date.today()
    low = text.lower()

    if re.search(r"\b(day\s+after\s+tomorrow|parso|parson)\b", low):
        return base + timedelta(days=2), "parso"
    if re.search(r"\b(tomorrow|kal)\b", low):
        return base + timedelta(days=1), "kal"
    if re.search(r"\b(today|aaj)\b", low):
        return base, "aaj"

    for name, idx in _WEEKDAYS.items():
        if re.search(rf"\b{name}\b", low):
            delta = (idx - base.weekday()) % 7
            if delta == 0:
                delta = 7
            return base + timedelta(days=delta), name.capitalize()

    m1 = re.search(
        r"\b(\d{1,2})\s+(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b",
        low,
    )
    m2 = re.search(
        r"\b(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\s+(\d{1,2})\b",
        low,
    )
    day_num, mon_str = None, None
    if m1:
        day_num, mon_str = int(m1.group(1)), m1.group(2)
    elif m2:
        mon_str, day_num = m2.group(1), int(m2.group(2))

    if day_num and mon_str:
        mon = _MONTHS.get(mon_str[:3])
        if mon and 1 <= day_num <= 31:
            try:
                candidate = date(base.year, mon, day_num)
                if candidate < base:
                    candidate = date(base.year + 1, mon, day_num)
                return candidate, candidate.strftime("%d %b")
            except ValueError:
                pass

    return None, ""


def _clean_event_title(text: str) -> str:
    cleaned = re.sub(
        r"\b(jarvis|please|yaad\s+rakhna|yaad\s+rakh|yaad\s+dilana|yaad\s+dila\s+dena|"
        r"remind\s+me\s+(?:to|that|about)?|remember\s+that|don'?t\s+let\s+me\s+forget\s+(?:to|that)?|"
        r"note\s+kar\s*lo|note\s+karle|ki)\b",
        " ",
        text,
        flags=re.IGNORECASE,
    )
    cleaned = re.sub(r"\b(aaj|kal|parso|parson|today|tomorrow|day\s+after\s+tomorrow)\b", " ", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,.-:;")
    if not cleaned:
        cleaned = text.strip()
    # Gentle perspective flip so Jarvis refers to it naturally
    replacements = [
        (r"\bmere\b", "aapke"),
        (r"\bmera\b", "aapka"),
        (r"\bmeri\b", "aapki"),
        (r"\bmujhe\b", "aapko"),
        (r"\bmy\b", "your"),
        (r"\bi\s+have\s+to\b", "you have to"),
        (r"\bi\s+need\s+to\b", "you need to"),
    ]
    for pat, rep in replacements:
        cleaned = re.sub(pat, rep, cleaned, flags=re.IGNORECASE)
    return cleaned[:120].strip()


def maybe_capture_event(command: str, *, today: date | None = None, path: Path | None = None) -> Optional[str]:
    text = (command or "").strip()
    if len(text) < 8 or _OS_CMD_PREFIX_RE.search(text):
        return None

    has_explicit = bool(_EXPLICIT_REMEMBER_RE.search(text))
    if not has_explicit and _QUESTION_RE.search(text):
        return None

    due_date, date_label = _extract_due_date(text, today=today)
    has_event_task = bool(_EVENT_TASK_RE.search(text))

    if not (has_explicit or (due_date is not None and has_event_task)):
        return None

    base_today = today or date.today()
    if due_date is None:
        due_date = base_today
        date_label = "aaj"

    title = _clean_event_title(text)
    if len(title) < 3:
        return None

    store = _load_store(path)
    events = list(store.get("events") or [])
    due_iso = due_date.isoformat()

    # Deduplicate same day + similar title
    for ev in events:
        if ev.get("status") == "pending" and ev.get("due_date") == due_iso and ev.get("title", "").lower() == title.lower():
            return f"Yeh pehle se yaad hai ? {date_label} ({due_date.strftime('%d %b')}) ke liye: {title}."

    events.append({
        "id": uuid.uuid4().hex[:8],
        "title": title,
        "due_date": due_iso,
        "status": "pending",
        "created_at": datetime.now().isoformat(timespec="seconds"),
    })
    store["events"] = events[-50:]
    _save_store(store, path)

    nice_date = due_date.strftime("%d %B")
    return f"Bilkul, maine yaad rakh liya hai ? {date_label} ({nice_date}): {title}. Main waqt par yaad dila dunga."


# =========================================================
# PROACTIVE STARTUP GREETING & CHECK-IN REPLY
# =========================================================

def build_startup_greeting(
    owner_name: str,
    assistant_name: str = "JarvisAI",
    *,
    now: datetime | None = None,
    path: Path | None = None,
) -> str:
    global _ACTIVE_CHECKIN
    current = now or datetime.now()
    today_d = current.date()
    today_iso = today_d.isoformat()
    tomorrow_iso = (today_d + timedelta(days=1)).isoformat()
    yesterday_iso = (today_d - timedelta(days=1)).isoformat()

    first_name = (owner_name or "User").strip().split()[0]
    hour = current.hour
    if hour < 12:
        salutation = f"Good morning, {first_name}"
    elif hour < 17:
        salutation = f"Good afternoon, {first_name}"
    else:
        salutation = f"Good evening, {first_name}"

    store = _load_store(path)
    pending = [ev for ev in (store.get("events") or []) if ev.get("status") == "pending"]
    due_today = [ev for ev in pending if ev.get("due_date") == today_iso]
    overdue = [ev for ev in pending if ev.get("due_date") == yesterday_iso]
    due_tomorrow = [ev for ev in pending if ev.get("due_date") == tomorrow_iso]

    if due_today:
        item = due_today[0]
        _ACTIVE_CHECKIN = {"id": item["id"], "title": item["title"], "ts": time.time()}
        extra = f" Iske alawa {len(due_today) - 1} aur kaam aaj ke liye note hai." if len(due_today) > 1 else ""
        return (
            f"{salutation}. {assistant_name} online hai. "
            f"Yaad dilana tha, aaj {item['title']} ? kya aapne kar liya?{extra}"
        )

    if overdue:
        item = overdue[0]
        _ACTIVE_CHECKIN = {"id": item["id"], "title": item["title"], "ts": time.time()}
        return (
            f"{salutation}. {assistant_name} online hai. "
            f"Kal ka ek kaam pending dikh raha hai: {item['title']} ? ho gaya kya?"
        )

    ask_day = store.get("last_day_checkin_date") != today_iso
    if ask_day:
        store["last_day_checkin_date"] = today_iso
        _save_store(store, path)

    if due_tomorrow:
        item = due_tomorrow[0]
        if ask_day:
            return (
                f"{salutation}. {assistant_name} ready hai. "
                f"Waise kal ke liye yaad hai: {item['title']}. Aaj ka din kaisa raha?"
            )
        return f"{salutation}. {assistant_name} ready hai. Kal ke liye yaad rakhna: {item['title']}."

    if ask_day:
        if hour >= 17:
            return f"{salutation}. {assistant_name} online hai. Aaj ka din kaisa raha, {first_name}? Sab theek chal raha hai?"
        return f"{salutation}. {assistant_name} online aur ready hai. Aaj kya plan hai, {first_name}?"

    return f"Welcome back, {first_name}. {assistant_name} is online and ready."


_DONE_REPLY_RE = re.compile(
    r"^\s*(haan|ha|han|yes|yeah|yep|done|ho\s+gaya|hogaya|kar\s+liya|karliya|kar\s+diya|kardiya|"
    r"wish\s+kar\s+diya|complete|completed|finished|haan\s+kar\s+liya|haan\s+ho\s+gaya|yes\s+done|yes\s+i\s+did)\b",
    re.IGNORECASE,
)
_DEFER_REPLY_RE = re.compile(
    r"^\s*(nahi|nhi|no|nope|abhi\s+nahi|abhi\s+nhi|not\s+yet|later|baad\s+mein|baad\s+me|bhool\s+gaya)\b",
    re.IGNORECASE,
)


def maybe_handle_checkin_reply(command: str, *, path: Path | None = None) -> Optional[str]:
    global _ACTIVE_CHECKIN
    if not _ACTIVE_CHECKIN:
        return None
    if time.time() - float(_ACTIVE_CHECKIN.get("ts", 0)) > 300:
        _ACTIVE_CHECKIN = None
        return None

    text = (command or "").strip()
    if not text or len(text.split()) > 8:
        return None

    if _DONE_REPLY_RE.search(text):
        target_id = _ACTIVE_CHECKIN["id"]
        title = _ACTIVE_CHECKIN["title"]
        store = _load_store(path)
        for ev in store.get("events") or []:
            if ev.get("id") == target_id:
                ev["status"] = "done"
                ev["completed_at"] = datetime.now().isoformat(timespec="seconds")
        _save_store(store, path)
        _ACTIVE_CHECKIN = None
        return f"Bahut badhiya! Maine '{title}' ko completed mark kar diya hai."

    if _DEFER_REPLY_RE.search(text):
        title = _ACTIVE_CHECKIN["title"]
        _ACTIVE_CHECKIN = None
        return f"Koi baat nahi, main '{title}' pending hi rakh raha hoon ? baad mein phir yaad dila dunga."

    return None


# =========================================================
# QUERY SAVED EVENTS & LLM CONTEXT BLOCK
# =========================================================

_EVENT_QUERY_RE = re.compile(
    r"\b(aaj\s+kya\s+(?:karna|plan|yaad)\s+hai|kal\s+kya\s+(?:hai|karna\s+hai|plan\s+hai)|"
    r"what\s+do\s+i\s+have\s+(?:today|tomorrow)|my\s+upcoming\s+(?:events|reminders|tasks)|"
    r"show\s+(?:my\s+)?reminders|mere\s+(?:events|reminders|kaam)\s+batao|kya\s+yaad\s+dilana\s+tha)\b",
    re.IGNORECASE,
)


def answer_companion_query(command: str, *, today: date | None = None, path: Path | None = None) -> Optional[str]:
    text = (command or "").strip()
    if not text or not _EVENT_QUERY_RE.search(text):
        return None
    base = today or date.today()
    store = _load_store(path)
    pending = [ev for ev in (store.get("events") or []) if ev.get("status") == "pending"]
    if not pending:
        return "Abhi aapke koi pending personal reminders ya events save nahi hain. Kuch yaad rakhwana ho toh bol dijiye."

    pending.sort(key=lambda e: e.get("due_date", "9999-99-99"))
    low = text.lower()
    if "kal" in low or "tomorrow" in low:
        t_iso = (base + timedelta(days=1)).isoformat()
        filtered = [e for e in pending if e.get("due_date") == t_iso]
        if not filtered:
            return "Kal ke liye abhi koi specific event ya kaam save nahi hai."
        pending = filtered
    elif "aaj" in low or "today" in low:
        t_iso = base.isoformat()
        filtered = [e for e in pending if e.get("due_date") == t_iso]
        if not filtered:
            return "Aaj ke liye koi pending reminder nahi hai."
        pending = filtered

    lines = [f"{i}. [{e['due_date']}] {e['title']}" for i, e in enumerate(pending[:5], 1)]
    return "Yeh cheezein maine aapke liye yaad rakhi hain: " + " | ".join(lines)


def prompt_context_block(*, path: Path | None = None) -> str:
    store = _load_store(path)
    parts = []
    pending = [ev for ev in (store.get("events") or []) if ev.get("status") == "pending"]
    if pending:
        pending.sort(key=lambda e: e.get("due_date", "9999-99-99"))
        ev_str = "; ".join(f"{e['due_date']}: {e['title']}" for e in pending[:6])
        parts.append("UPCOMING PERSONAL REMINDERS FOR OWNER: " + ev_str)
    actions = get_recent_actions(limit=4, path=path)
    if actions:
        act_str = "; ".join(f"{a['command']} ({a['result']})" for a in actions)
        parts.append("RECENT JARVIS OS ACTIONS: " + act_str)
    return "\n".join(parts)
