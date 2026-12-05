"""Jarvis Phase 4A SQLite long-term memory core.

Design goals:
- explicit, local, persistent memory in SQLite (stdlib only)
- one-time migration from legacy src/memory.json
- duplicate suppression and simple conflict/supersession handling
- user-controlled remember / recall / forget / update operations
- small, relevance-filtered context for the local LLM
- no automatic conversion of conversation history into long-term memory

The legacy JSON file is intentionally left untouched as a rollback artifact.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
from typing import Iterable, Optional


BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "data" / "memory" / "jarvis_memory.db"
DB_PATH = Path(os.environ.get("JARVIS_MEMORY_DB", str(DEFAULT_DB_PATH)))

SCHEMA_VERSION = "1"
MAX_PROMPT_MEMORIES = 6
MAX_SEARCH_SCAN = 250

_STOPWORDS = {
    "a", "an", "and", "are", "at", "be", "do", "does", "for", "from",
    "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "that",
    "the", "this", "to", "was", "what", "when", "where", "which", "who",
    "with", "you", "your", "about", "tell", "remember", "know", "did",
}

_LIVE_STATE_TERMS = {
    "battery", "charging", "wifi", "wi-fi", "bluetooth", "volume",
    "brightness", "energy saver", "night light", "cpu", "ram", "gpu",
    "storage", "screen", "security status", "security guardian",
}

_SENSITIVE_PATTERNS = (
    r"\bpassword\b",
    r"\bpasscode\b",
    r"\botp\b",
    r"\bcvv\b",
    r"\bcredit\s*card\b",
    r"\bdebit\s*card\b",
    r"\bsecurity\s*code\b",
    r"\bapi\s*key\b",
    r"\baccess\s*token\b",
    r"\brefresh\s*token\b",
    r"\bprivate\s*key\b",
    r"\brecovery\s*(?:phrase|code)\b",
    r"\bseed\s*phrase\b",
)

_CATEGORY_HINTS = (
    ("education", ("college", "university", "course", "exam", "semester", "class", "study", "subject")),
    ("device", ("laptop", "phone", "computer", "processor", "gpu", "ram", "ssd", "device")),
    ("preference", ("prefer", "favorite", "favourite", "language", "style", "like", "choice")),
    ("project", ("jarvis", "project", "assistant", "model", "phase")),
    ("schedule", ("schedule", "routine", "meeting", "deadline", "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")),
    ("profile", ("name", "city", "from", "live", "mother tongue", "birthday", "age")),
)

_LAST_SEARCH_IDS: list[int] = []


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_space(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _normalize(text: str) -> str:
    text = _normalize_space(text).lower()
    text = re.sub(r"[^a-z0-9\s._+-]", " ", text)
    return _normalize_space(text)



def _canonicalize_memory_subject(subject: str) -> str:
    """Apply only narrow, high-confidence ASR corrections to memory subjects."""
    value = _normalize_space(subject)
    low = value.lower()

    # Common STT confusion seen in testing: "test exam" -> "taste exam".
    # Keep this tightly scoped to the educational phrase itself.
    low = re.sub(r"\b(?:taste|text|tests)\s+exam(?:ination)?\b", "test exam", low)

    return _normalize_space(low)


def _generic_memory_key(subject: str) -> str:
    return f"user.{_slug(_canonicalize_memory_subject(subject))}"


def _generic_statement(subject: str, value: str) -> str:
    subject = _canonicalize_memory_subject(subject)
    verb = "are" if subject.lower().endswith("s") else "is"
    return f"Your {subject} {verb} {value}."


def _slug(text: str) -> str:
    value = _normalize(text)
    value = re.sub(r"[^a-z0-9]+", ".", value).strip(".")
    return value[:120]


def _tokens(text: str) -> set[str]:
    return {
        token for token in re.findall(r"[a-z0-9]+", _normalize(text))
        if len(token) > 1 and token not in _STOPWORDS
    }


def _category_for(text: str) -> str:
    # Word/phrase-aware matching avoids accidental substring hits such as
    # classifying "programming" as a device fact merely because it contains
    # the letters "ram".
    q = f" {_normalize(text)} "
    for category, hints in _CATEGORY_HINTS:
        for hint in hints:
            if f" {_normalize(hint)} " in q:
                return category
    return "general"


def _contains_sensitive_secret(text: str) -> bool:
    q = str(text or "").lower()
    return any(re.search(pattern, q, flags=re.IGNORECASE) for pattern in _SENSITIVE_PATTERNS)


def _mentions_live_state(text: str) -> bool:
    """Match live-state terms as words/phrases, not accidental substrings.

    Example: the old substring check treated "programming" as live RAM state
    because it contains the letters "ram".
    """
    normalized = f" {_normalize(text)} "
    for term in _LIVE_STATE_TERMS:
        needle = f" {_normalize(term)} "
        if needle in normalized:
            return True
    return False


@contextmanager
def _connect():
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=5.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS memory_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS memories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_key TEXT,
            category TEXT NOT NULL,
            subject TEXT,
            value TEXT,
            statement TEXT NOT NULL,
            normalized_statement TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT 'explicit',
            confidence REAL NOT NULL DEFAULT 1.0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            last_used_at TEXT,
            use_count INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            supersedes_id INTEGER,
            legacy_path TEXT,
            FOREIGN KEY(supersedes_id) REFERENCES memories(id)
        );

        CREATE INDEX IF NOT EXISTS idx_memories_active
            ON memories(is_active, updated_at DESC);
        CREATE INDEX IF NOT EXISTS idx_memories_key
            ON memories(memory_key, is_active);
        CREATE INDEX IF NOT EXISTS idx_memories_category
            ON memories(category, is_active);

        CREATE TABLE IF NOT EXISTS memory_audit (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            memory_id INTEGER,
            action TEXT NOT NULL,
            detail TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY(memory_id) REFERENCES memories(id)
        );
        """
    )
    conn.execute(
        "INSERT OR REPLACE INTO memory_meta(key, value) VALUES('schema_version', ?)",
        (SCHEMA_VERSION,),
    )


def _meta_get(conn: sqlite3.Connection, key: str) -> Optional[str]:
    row = conn.execute("SELECT value FROM memory_meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def _meta_set(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO memory_meta(key, value) VALUES(?, ?)",
        (key, str(value)),
    )


def _audit(conn: sqlite3.Connection, memory_id: Optional[int], action: str, detail: str = "") -> None:
    conn.execute(
        "INSERT INTO memory_audit(memory_id, action, detail, created_at) VALUES(?, ?, ?, ?)",
        (memory_id, action, detail, _utc_now()),
    )


def _insert_memory(
    conn: sqlite3.Connection,
    *,
    statement: str,
    category: str,
    memory_key: Optional[str] = None,
    subject: Optional[str] = None,
    value: Optional[str] = None,
    source: str = "explicit",
    confidence: float = 1.0,
    legacy_path: Optional[str] = None,
    supersedes_id: Optional[int] = None,
) -> int:
    now = _utc_now()
    cursor = conn.execute(
        """
        INSERT INTO memories(
            memory_key, category, subject, value, statement,
            normalized_statement, source, confidence, created_at, updated_at,
            is_active, supersedes_id, legacy_path
        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
        """,
        (
            memory_key,
            category,
            subject,
            value,
            _normalize_space(statement),
            _normalize(statement),
            source,
            float(confidence),
            now,
            now,
            supersedes_id,
            legacy_path,
        ),
    )
    memory_id = int(cursor.lastrowid)
    _audit(conn, memory_id, "created", source)
    return memory_id


def _legacy_statement(path: str, value) -> tuple[str, str, Optional[str], Optional[str], str]:
    """Return statement, category, subject, value_text, memory_key."""
    p = path.lower()
    value_text = str(value)

    known = {
        "name": (f"Your name is {value_text}.", "profile", "name", "profile.name"),
        "course": (f"You study {value_text}.", "education", "course", "education.course"),
        "year": (f"You are in {value_text}.", "education", "year", "education.year"),
        "college": (f"Your college is {value_text}.", "education", "college", "education.college"),
        "university": (f"Your university is {value_text}.", "education", "university", "education.university"),
        "city": (f"You are from {value_text}.", "profile", "location", "profile.location"),
        "personal_facts.mother_tongue": (f"Your mother tongue is {value_text}.", "profile", "mother tongue", "profile.mother_tongue"),
        "personal_facts.favorite_programming_language": (f"Your favourite programming language is {value_text}.", "preference", "favourite programming language", "preference.favorite_programming_language"),
        "preferences.answer_style": (f"You prefer {value_text} answers.", "preference", "answer style", "preference.answer_style"),
        "preferences.language": (f"Your preferred conversation language is {value_text}.", "preference", "conversation language", "preference.language"),
        "preferences.hindi_script": (f"Hindi script preference is {value_text}.", "preference", "Hindi script", "preference.hindi_script"),
    }
    if p in known:
        statement, category, subject, key = known[p]
        return statement, category, subject, value_text, key

    if p.startswith("laptop."):
        subject = p.split(".", 1)[1].replace("_", " ")
        return f"Your laptop {subject} is {value_text}.", "device", f"laptop {subject}", value_text, f"device.{p}"

    if p.startswith("assistant_project."):
        subject = p.split(".", 1)[1].replace("_", " ")
        return f"Your Jarvis project {subject} is {value_text}.", "project", f"Jarvis {subject}", value_text, f"project.{p}"

    subject = path.replace(".", " ").replace("_", " ")
    category = _category_for(subject)
    key = f"legacy.{_slug(path)}"
    return f"Your {subject} is {value_text}.", category, subject, value_text, key


def _import_legacy_json(conn: sqlite3.Connection, legacy_path: Path) -> int:
    try:
        data = json.loads(legacy_path.read_text(encoding="utf-8"))
    except Exception:
        return 0
    if not isinstance(data, dict):
        return 0

    imported = 0

    def add_scalar(path: str, value) -> None:
        nonlocal imported
        if value is None or isinstance(value, (dict, list)):
            return
        statement, category, subject, value_text, key = _legacy_statement(path, value)
        existing = conn.execute(
            "SELECT id FROM memories WHERE is_active = 1 AND memory_key = ? LIMIT 1",
            (key,),
        ).fetchone()
        if existing:
            return
        _insert_memory(
            conn,
            statement=statement,
            category=category,
            memory_key=key,
            subject=subject,
            value=value_text,
            source="legacy_json",
            confidence=1.0,
            legacy_path=path,
        )
        imported += 1

    def walk(obj, prefix: str = "") -> None:
        nonlocal imported
        if isinstance(obj, dict):
            for key, value in obj.items():
                path = f"{prefix}.{key}" if prefix else str(key)
                if key == "custom_memories" and isinstance(value, list):
                    for item in value:
                        text = _normalize_space(str(item))
                        if text:
                            _remember_in_conn(conn, text, source="legacy_custom")
                            imported += 1
                    continue
                if key == "interests" and isinstance(value, list):
                    for item in value:
                        text = _normalize_space(str(item))
                        if not text:
                            continue
                        statement = f"You are interested in {text}."
                        norm = _normalize(statement)
                        exists = conn.execute(
                            "SELECT id FROM memories WHERE is_active = 1 AND normalized_statement = ? LIMIT 1",
                            (norm,),
                        ).fetchone()
                        if not exists:
                            _insert_memory(
                                conn,
                                statement=statement,
                                category="preference",
                                memory_key=f"interest.{_slug(text)}",
                                subject="interest",
                                value=text,
                                source="legacy_json",
                                legacy_path=path,
                            )
                            imported += 1
                    continue
                walk(value, path)
        elif isinstance(obj, list):
            for index, value in enumerate(obj):
                walk(value, f"{prefix}.{index}")
        else:
            add_scalar(prefix, obj)

    walk(data)
    return imported



def _repair_known_asr_subjects(conn: sqlite3.Connection) -> int:
    """Repair only known ASR-created duplicate subjects, once."""
    repair_key = "asr_subject_repair_v1"
    if _meta_get(conn, repair_key) == "done":
        return 0

    rows = conn.execute(
        """
        SELECT * FROM memories
        WHERE is_active = 1
          AND memory_key LIKE 'user.%'
          AND subject IS NOT NULL
        ORDER BY updated_at ASC, id ASC
        """
    ).fetchall()

    groups: dict[str, list[sqlite3.Row]] = {}
    changed_keys: set[str] = set()

    for row in rows:
        original_subject = _normalize_space(str(row["subject"] or ""))
        canonical_subject = _canonicalize_memory_subject(original_subject)
        canonical_key = _generic_memory_key(canonical_subject)
        groups.setdefault(canonical_key, []).append(row)
        if original_subject.lower() != canonical_subject:
            changed_keys.add(canonical_key)

    repaired = 0
    now = _utc_now()

    for canonical_key in changed_keys:
        group = groups.get(canonical_key, [])
        if not group:
            continue

        # The most recently updated fact wins.
        winner = max(group, key=lambda row: (str(row["updated_at"]), int(row["id"])))
        winner_id = int(winner["id"])
        canonical_subject = _canonicalize_memory_subject(str(winner["subject"] or ""))
        value = _normalize_space(str(winner["value"] or ""))
        statement = _generic_statement(canonical_subject, value) if value else str(winner["statement"])

        for row in group:
            row_id = int(row["id"])
            if row_id == winner_id:
                continue
            conn.execute(
                "UPDATE memories SET is_active = 0, updated_at = ? WHERE id = ?",
                (now, row_id),
            )
            _audit(conn, row_id, "superseded_asr_repair", statement)
            repaired += 1

        conn.execute(
            """
            UPDATE memories
            SET memory_key = ?, subject = ?, statement = ?,
                normalized_statement = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                canonical_key,
                canonical_subject,
                statement,
                _normalize(statement),
                now,
                winner_id,
            ),
        )
        _audit(conn, winner_id, "asr_subject_normalized", canonical_subject)
        repaired += 1

    _meta_set(conn, repair_key, "done")
    _meta_set(conn, "asr_subject_repair_count", str(repaired))
    return repaired


def initialize_memory(
    *,
    legacy_memory_file: Optional[str] = None,
    legacy_snapshot_dir: Optional[str] = None,
) -> dict:
    """Create the DB and perform a one-time legacy JSON import."""
    with _connect() as conn:
        _create_schema(conn)
        imported = 0
        migration_key = "legacy_memory_import_v1"

        if _meta_get(conn, migration_key) != "done":
            candidates: list[Path] = []
            if legacy_memory_file:
                candidates.append(Path(legacy_memory_file))
            if legacy_snapshot_dir:
                candidates.append(Path(legacy_snapshot_dir) / "memory.json")
            candidates.append(BASE_DIR / "memory.json")

            source = next((path for path in candidates if path.exists()), None)
            if source is not None:
                imported = _import_legacy_json(conn, source)
                _meta_set(conn, "legacy_memory_source", str(source))
            _meta_set(conn, migration_key, "done")
            _meta_set(conn, "legacy_memory_imported_at", _utc_now())
            _meta_set(conn, "legacy_memory_import_count", str(imported))

        repaired = _repair_known_asr_subjects(conn)

        active_count = conn.execute(
            "SELECT COUNT(*) AS c FROM memories WHERE is_active = 1"
        ).fetchone()["c"]

    return {
        "database": str(DB_PATH),
        "active_count": int(active_count),
        "imported_now": int(imported),
        "repaired_now": int(repaired),
    }


def _parse_structured(text: str) -> tuple[Optional[str], Optional[str], Optional[str], str, str]:
    """Return key, subject, value, statement, category."""
    raw = _normalize_space(text).rstrip(" .")
    low = raw.lower()

    patterns = (
        (r"^(?:my name is|i am called)\s+(.+)$", "profile.name", "name", "Your name is {value}.", "profile"),
        (r"^(?:i am from|i'm from|i live in|i stay in)\s+(.+)$", "profile.location", "location", "You are from {value}.", "profile"),
        (r"^(?:i study|i am studying|i'm studying)\s+(.+)$", "education.course", "course", "You study {value}.", "education"),
        (r"^my college is\s+(.+)$", "education.college", "college", "Your college is {value}.", "education"),
        (r"^my university is\s+(.+)$", "education.university", "university", "Your university is {value}.", "education"),
        (r"^my mother tongue is\s+(.+)$", "profile.mother_tongue", "mother tongue", "Your mother tongue is {value}.", "profile"),
        (r"^my favou?rite programming language is\s+(.+)$", "preference.favorite_programming_language", "favourite programming language", "Your favourite programming language is {value}.", "preference"),
        (r"^i prefer\s+(.+)$", None, "preference", "You prefer {value}.", "preference"),
    )
    for pattern, key, subject, template, category in patterns:
        match = re.match(pattern, low, flags=re.IGNORECASE)
        if match:
            # Pull the value from the original string using the matched span length.
            value = raw[match.start(1): match.end(1)].strip()
            if key is None:
                key = f"preference.{_slug(subject + '.' + value)}"
            return key, subject, value, template.format(value=value), category

    # Generic "my X is/are Y" gives us an updateable semantic key.
    match = re.match(r"^my\s+(.{1,80}?)\s+(?:is|are)\s+(.+)$", raw, flags=re.IGNORECASE)
    if match:
        subject = _canonicalize_memory_subject(_normalize_space(match.group(1)))
        value = _normalize_space(match.group(2))
        subject_low = subject.lower()

        # Keep common legacy/profile subjects on the same semantic key so a
        # new explicit memory supersedes the migrated value instead of
        # creating a conflicting parallel fact.
        semantic_keys = {
            "year": "education.year",
            "city": "profile.location",
            "location": "profile.location",
            "answer style": "preference.answer_style",
            "conversation language": "preference.language",
            "hindi script": "preference.hindi_script",
        }
        if subject_low.startswith("laptop "):
            suffix = _slug(subject_low[len("laptop "):])
            key = f"device.laptop.{suffix}"
        else:
            key = semantic_keys.get(subject_low, _generic_memory_key(subject))

        category = _category_for(subject + " " + value)
        statement = _generic_statement(subject, value)
        return key, subject, value, statement, category

    # Generic first-person fact. Kept as a fact but not forced into a conflict key.
    if re.match(r"^(?:i|i'm|i am|i have|i use|i like)\b", low):
        statement = raw
        if low.startswith("i "):
            statement = "You " + raw[2:]
        elif low.startswith("i'm "):
            statement = "You are " + raw[4:]
        elif low.startswith("i am "):
            statement = "You are " + raw[5:]
        elif low.startswith("i have "):
            statement = "You have " + raw[7:]
        elif low.startswith("i use "):
            statement = "You use " + raw[6:]
        elif low.startswith("i like "):
            statement = "You like " + raw[7:]
        return None, None, None, statement.rstrip(".") + ".", _category_for(raw)

    # Preserve explicit user's wording for facts that don't match a template.
    return None, None, None, raw.rstrip(".") + ".", _category_for(raw)


def _remember_in_conn(conn: sqlite3.Connection, text: str, source: str = "explicit") -> tuple[str, Optional[int], str]:
    raw = _normalize_space(text)
    if not raw:
        return "Tell me what you want me to remember.", None, "empty"

    if _contains_sensitive_secret(raw):
        return (
            "I will not store passwords, OTPs, security codes, API keys, tokens, private keys, or recovery secrets in memory.",
            None,
            "blocked_sensitive",
        )

    key, subject, value, statement, category = _parse_structured(raw)
    normalized = _normalize(statement)
    now = _utc_now()

    duplicate = conn.execute(
        "SELECT id FROM memories WHERE is_active = 1 AND normalized_statement = ? ORDER BY id DESC LIMIT 1",
        (normalized,),
    ).fetchone()
    if duplicate:
        conn.execute(
            "UPDATE memories SET updated_at = ?, use_count = use_count + 1 WHERE id = ?",
            (now, duplicate["id"]),
        )
        _audit(conn, int(duplicate["id"]), "duplicate_seen", raw)
        return "I already remember that.", int(duplicate["id"]), "duplicate"

    supersedes_id: Optional[int] = None
    if key:
        old = conn.execute(
            "SELECT id, statement FROM memories WHERE is_active = 1 AND memory_key = ? ORDER BY id DESC LIMIT 1",
            (key,),
        ).fetchone()
        if old:
            supersedes_id = int(old["id"])
            conn.execute(
                "UPDATE memories SET is_active = 0, updated_at = ? WHERE id = ?",
                (now, supersedes_id),
            )
            _audit(conn, supersedes_id, "superseded", statement)

    memory_id = _insert_memory(
        conn,
        statement=statement,
        category=category,
        memory_key=key,
        subject=subject,
        value=value,
        source=source,
        confidence=1.0,
        supersedes_id=supersedes_id,
    )

    if supersedes_id is not None:
        return f"Updated. I now remember that {statement[0].lower() + statement[1:]}", memory_id, "updated"
    return f"Remembered: {statement}", memory_id, "created"


def remember(text: str) -> str:
    with _connect() as conn:
        _create_schema(conn)
        message, _, _ = _remember_in_conn(conn, text, source="explicit")
        return message


def update(subject: str, value: str) -> str:
    subject = _normalize_space(subject)
    value = _normalize_space(value)
    if not subject or not value:
        return "Say what memory you want to update and the new value."
    return remember(f"my {subject} is {value}")


def _row_score(row: sqlite3.Row, query: str) -> float:
    q_norm = _normalize(query)
    q_tokens = _tokens(query)
    statement = str(row["statement"])
    s_norm = _normalize(statement)
    s_tokens = _tokens(statement)
    subject = _normalize(str(row["subject"] or ""))
    key = _normalize(str(row["memory_key"] or ""))

    if not q_norm:
        return 0.0
    score = 0.0
    if q_norm == s_norm:
        score += 100.0
    if subject and subject in q_norm:
        score += 12.0
    if subject and q_norm in subject:
        score += 8.0
    if key and any(token in key for token in q_tokens):
        score += 3.0
    overlap = q_tokens & s_tokens
    score += 4.0 * len(overlap)
    if q_tokens and overlap:
        score += 8.0 * (len(overlap) / max(1, len(q_tokens)))
    return score


def search(query: str, limit: int = 6) -> list[dict]:
    query = _normalize_space(query)
    if not query:
        return []
    with _connect() as conn:
        _create_schema(conn)
        rows = conn.execute(
            """
            SELECT * FROM memories
            WHERE is_active = 1
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            """,
            (MAX_SEARCH_SCAN,),
        ).fetchall()

        ranked = sorted(
            ((row, _row_score(row, query)) for row in rows),
            key=lambda item: (item[1], item[0]["updated_at"], item[0]["id"]),
            reverse=True,
        )
        chosen = [(row, score) for row, score in ranked if score >= 5.0][: max(1, int(limit))]
        now = _utc_now()
        result = []
        for row, score in chosen:
            conn.execute(
                "UPDATE memories SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
                (now, row["id"]),
            )
            result.append(
                {
                    "id": int(row["id"]),
                    "category": row["category"],
                    "statement": row["statement"],
                    "score": round(float(score), 2),
                    "updated_at": row["updated_at"],
                }
            )
        return result


def _active_rows(limit: int = 50) -> list[sqlite3.Row]:
    with _connect() as conn:
        _create_schema(conn)
        return conn.execute(
            """
            SELECT * FROM memories WHERE is_active = 1
            ORDER BY CASE category
                WHEN 'profile' THEN 0
                WHEN 'education' THEN 1
                WHEN 'preference' THEN 2
                WHEN 'device' THEN 3
                WHEN 'project' THEN 4
                ELSE 5 END,
                updated_at DESC, id DESC
            LIMIT ?
            """,
            (max(1, int(limit)),),
        ).fetchall()


def summary(limit: int = 12) -> str:
    rows = _active_rows(limit)
    if not rows:
        return "I do not have any long-term memories saved yet."
    statements = [str(row["statement"]) for row in rows]
    return "I remember: " + " ".join(statements)


def list_memories(limit: int = 20) -> str:
    global _LAST_SEARCH_IDS
    rows = _active_rows(limit)
    if not rows:
        _LAST_SEARCH_IDS = []
        return "Long-term memory is empty."
    with _connect() as conn:
        _create_schema(conn)
        total_active = int(
            conn.execute("SELECT COUNT(*) AS c FROM memories WHERE is_active = 1").fetchone()["c"]
        )
    _LAST_SEARCH_IDS = [int(row["id"]) for row in rows]
    if len(rows) < total_active:
        lines = [f"Long-term memory: showing {len(rows)} of {total_active} active items:"]
    else:
        lines = [f"Long-term memory: {len(rows)} active item{'s' if len(rows) != 1 else ''}:"]
    for index, row in enumerate(rows, 1):
        lines.append(f"{index}. [{str(row['category']).upper()}] {row['statement']}")
    return "\n".join(lines)


def search_summary(query: str, limit: int = 5) -> str:
    global _LAST_SEARCH_IDS
    results = search(query, limit=limit)
    if not results:
        _LAST_SEARCH_IDS = []
        return "I could not find a relevant long-term memory."
    _LAST_SEARCH_IDS = [item["id"] for item in results]
    lines = [f"I found {len(results)} relevant memor{'y' if len(results) == 1 else 'ies'}:"]
    for index, item in enumerate(results, 1):
        lines.append(f"{index}. {item['statement']}")
    return "\n".join(lines)


def _deactivate_id(conn: sqlite3.Connection, memory_id: int, detail: str = "user_forget") -> bool:
    row = conn.execute(
        "SELECT id FROM memories WHERE id = ? AND is_active = 1",
        (int(memory_id),),
    ).fetchone()
    if not row:
        return False
    conn.execute(
        "UPDATE memories SET is_active = 0, updated_at = ? WHERE id = ?",
        (_utc_now(), int(memory_id)),
    )
    _audit(conn, int(memory_id), "forgotten", detail)
    return True


def forget_list_number(number: int) -> str:
    try:
        index = int(number) - 1
    except Exception:
        return "That memory number is invalid."
    if index < 0 or index >= len(_LAST_SEARCH_IDS):
        return "That memory number is not available. Say show memories first."
    memory_id = _LAST_SEARCH_IDS[index]
    with _connect() as conn:
        _create_schema(conn)
        row = conn.execute("SELECT statement FROM memories WHERE id = ? AND is_active = 1", (memory_id,)).fetchone()
        if not row:
            return "That memory is no longer active."
        if _deactivate_id(conn, memory_id):
            return f"Forgotten: {row['statement']}"
    return "I could not forget that memory."


def forget(query: str) -> str:
    raw = _normalize_space(query)
    if not raw:
        return "Tell me what you want me to forget."

    number_match = re.fullmatch(r"(?:memory\s+)?(\d+)", raw, flags=re.IGNORECASE)
    if number_match:
        return forget_list_number(int(number_match.group(1)))

    with _connect() as conn:
        _create_schema(conn)
        rows = conn.execute(
            "SELECT * FROM memories WHERE is_active = 1 ORDER BY updated_at DESC, id DESC LIMIT ?",
            (MAX_SEARCH_SCAN,),
        ).fetchall()
        ranked = sorted(
            ((row, _row_score(row, raw)) for row in rows),
            key=lambda item: item[1],
            reverse=True,
        )
        ranked = [(row, score) for row, score in ranked if score >= 8.0]
        if not ranked:
            return "I could not find that memory."

        best_row, best_score = ranked[0]
        # Avoid deleting the wrong thing when two matches are nearly tied.
        if len(ranked) > 1 and ranked[1][1] >= best_score - 2.0:
            return search_summary(raw, limit=5) + " Say show memories and then say forget memory 1, 2, and so on."

        statement = str(best_row["statement"])
        if _deactivate_id(conn, int(best_row["id"]), detail=raw):
            return f"Forgotten: {statement}"
        return "I could not forget that memory."


def memory_status() -> str:
    with _connect() as conn:
        _create_schema(conn)
        active = int(conn.execute("SELECT COUNT(*) AS c FROM memories WHERE is_active = 1").fetchone()["c"])
        archived = int(conn.execute("SELECT COUNT(*) AS c FROM memories WHERE is_active = 0").fetchone()["c"])
        imported = _meta_get(conn, "legacy_memory_import_count") or "0"
    return (
        f"Long-term memory is active with {active} active memories and {archived} archived memories. "
        f"Legacy migration imported {imported} items."
    )


# =========================================================
# PHASE 4B - SMART CONTEXT RETRIEVAL
# =========================================================

# Related concepts are used only for retrieval. They never create memories and
# never change the user's stored wording. The map is intentionally small and
# deterministic so a normal question does not pull the whole profile into the
# prompt.
_SMART_CONCEPTS = {
    "college": {"college", "university", "course", "study", "class", "schedule", "routine"},
    "university": {"college", "university", "course", "study", "exam"},
    "study": {"study", "college", "course", "subject", "exam", "schedule", "routine"},
    "exam": {"exam", "test", "study", "subject", "schedule"},
    "gym": {"gym", "workout", "fitness", "schedule", "routine"},
    "workout": {"gym", "workout", "fitness", "schedule", "routine"},
    "laptop": {"laptop", "computer", "device", "processor", "ram", "gpu", "storage", "ssd"},
    "computer": {"laptop", "computer", "device", "processor", "ram", "gpu", "storage"},
    "jarvis": {"jarvis", "project", "assistant", "model", "windows", "python", "laptop"},
    "project": {"jarvis", "project", "assistant", "model", "python", "windows"},
    "language": {"language", "hinglish", "hindi", "english", "answer", "style", "reply"},
    "reply": {"language", "answer", "style", "reply", "short", "direct"},
    "schedule": {"schedule", "routine", "time", "college", "gym", "exam"},
    "routine": {"schedule", "routine", "time", "college", "gym"},
}

_REASONING_CUES = (
    "should i", "what should", "what can i", "what do you recommend",
    "recommend", "suggest", "plan", "help me plan", "better for me",
    "after my", "before my", "after college", "before college",
    "how should", "when should", "what would be best", "which is better",
)

_last_context_ids: list[int] = []
_last_context_query: str = ""


def _expanded_query_tokens(query: str) -> set[str]:
    base = _tokens(query)
    expanded = set(base)
    for token in list(base):
        expanded.update(_SMART_CONCEPTS.get(token, set()))
    return expanded


def _smart_row_score(row: sqlite3.Row, query: str) -> float:
    # Preserve the strict lexical score, then add a small boost for a related
    # concept. Exact/subject matches still dominate.
    score = _row_score(row, query)
    expanded = _expanded_query_tokens(query)
    statement_tokens = _tokens(str(row["statement"]))
    related_overlap = expanded & statement_tokens
    direct_overlap = _tokens(query) & statement_tokens

    if related_overlap:
        score += 2.25 * len(related_overlap)
    if direct_overlap:
        score += 1.5 * len(direct_overlap)

    subject = _normalize(str(row["subject"] or ""))
    if subject and any(token in subject for token in expanded):
        score += 3.0

    # A small category boost helps schedule/device/project facts rank together,
    # but is intentionally too weak to make an unrelated category-only fact
    # enter context by itself.
    q_low = _normalize(query)
    category = str(row["category"] or "general")
    if category == "education" and any(x in q_low for x in ("college", "university", "study", "exam", "class")):
        score += 1.5
    elif category == "device" and any(x in q_low for x in ("laptop", "computer", "device", "gpu", "ram")):
        score += 1.5
    elif category == "project" and any(x in q_low for x in ("jarvis", "project", "assistant")):
        score += 1.5
    elif category == "preference" and any(x in q_low for x in ("prefer", "preference", "language", "reply", "style")):
        score += 1.5
    elif category == "schedule" and any(x in q_low for x in ("schedule", "routine", "time", "after", "before", "when")):
        score += 1.5

    return score


def smart_search(query: str, limit: int = 6) -> list[dict]:
    """Retrieve a small, diverse set of memories for conversational context."""
    query = _normalize_space(query)
    if not query or _mentions_live_state(query):
        return []

    with _connect() as conn:
        _create_schema(conn)
        rows = conn.execute(
            """
            SELECT * FROM memories
            WHERE is_active = 1
            ORDER BY updated_at DESC, id DESC
            LIMIT ?
            """,
            (MAX_SEARCH_SCAN,),
        ).fetchall()

        ranked = sorted(
            ((row, _smart_row_score(row, query)) for row in rows),
            key=lambda item: (item[1], item[0]["updated_at"], item[0]["id"]),
            reverse=True,
        )

        # Require a meaningful signal. This prevents broad profile dumping.
        candidates = [(row, score) for row, score in ranked if score >= 6.0]

        chosen: list[tuple[sqlite3.Row, float]] = []
        per_category: dict[str, int] = {}
        for row, score in candidates:
            category = str(row["category"] or "general")
            # Diversity guard: at most three memories from one category unless
            # there are not enough other relevant facts.
            if per_category.get(category, 0) >= 3 and len(chosen) >= 2:
                continue
            chosen.append((row, score))
            per_category[category] = per_category.get(category, 0) + 1
            if len(chosen) >= max(1, int(limit)):
                break

        now = _utc_now()
        result = []
        for row, score in chosen:
            conn.execute(
                "UPDATE memories SET last_used_at = ?, use_count = use_count + 1 WHERE id = ?",
                (now, row["id"]),
            )
            result.append({
                "id": int(row["id"]),
                "category": str(row["category"]),
                "statement": str(row["statement"]),
                "score": round(float(score), 2),
                "updated_at": row["updated_at"],
            })
        return result


def build_relevant_context(
    question: str,
    limit: int = MAX_PROMPT_MEMORIES,
    previous_user_question: str = "",
) -> str:
    global _last_context_ids, _last_context_query

    q = _normalize_space(question)
    if not q:
        _last_context_ids = []
        _last_context_query = ""
        return "No relevant personal memory was retrieved for this request."

    # Short follow-ups can borrow the immediately previous user topic for
    # retrieval only. This does not save the conversation as long-term memory.
    followup_low = q.lower()
    followup = (
        len(q.split()) <= 9
        and (
            followup_low.startswith(("what about", "and ", "then ", "after that", "before that"))
            or any(token in followup_low.split() for token in ("that", "it", "this", "then"))
        )
    )
    retrieval_query = q
    if followup and _normalize_space(previous_user_question):
        retrieval_query = f"{previous_user_question} {q}"

    results = smart_search(retrieval_query, limit=limit)
    _last_context_ids = [item["id"] for item in results]
    _last_context_query = retrieval_query

    if not results:
        return "No relevant personal memory was retrieved for this request."

    return "\n".join(
        f"- [{item['category']}] {item['statement']}"
        for item in results
    )


def context_summary(query: str, limit: int = 6) -> str:
    """User-visible debug view of what Phase 4B would personalize with."""
    q = _normalize_space(query)
    if not q:
        return "Tell me the topic you want me to check memory context for."
    results = smart_search(q, limit=limit)
    if not results:
        return "No relevant long-term memory would be used for that topic."
    lines = [f"Memory context for {q}: {len(results)} relevant item{'s' if len(results) != 1 else ''}:"]
    for index, item in enumerate(results, 1):
        lines.append(f"{index}. [{item['category'].upper()}] {item['statement']}")
    return "\n".join(lines)


def answer_personal_question(question: str) -> Optional[str]:
    q = _normalize_space(question)
    q_low = q.lower()
    if not q:
        return None
    if _mentions_live_state(q):
        return None

    action_or_recent_cues = (
        "find ", "open ", "search ", "show ", "close ", "delete ", "remove ",
        "play ", "call ", "launch ", "start ", "screenshot", "file", "folder",
        "what you did", "did you do", "recently", "just did", "last action",
        "birthday", "tomorrow", "kal ", "parso", "reminder", "reminders", "karna hai", "upcoming",
    )
    if any(cue in q_low for cue in action_or_recent_cues):
        return None

    personal_cues = (
        "my ", "about me", "do you remember", "did i tell you", "what did i tell you",
        "where do i", "where am i from", "who am i", "what do you know about me",
    )
    if not any(cue in q_low for cue in personal_cues):
        return None

    if "what do you remember about me" in q_low or "what do you know about me" in q_low:
        return summary()

    # Advice/planning questions should go to the AI brain with a small relevant
    # memory context. Returning a raw fact here would turn questions like
    # "what should I do after my college?" into "Your college is ...".
    if any(cue in q_low for cue in _REASONING_CUES):
        return None

    results = search(q, limit=3)
    if not results:
        explicit_mem_cues = (
            "about me", "did i tell you", "what did i tell you",
            "do you remember", "where do i", "where am i from", "who am i",
        )
        if any(cue in q_low for cue in explicit_mem_cues):
            return "I do not have a relevant long-term memory for that yet."
        return None
    if results[0]["score"] >= 9.0:
        if len(results) == 1 or results[0]["score"] >= results[1]["score"] + 3.0:
            return results[0]["statement"]
        return " ".join(item["statement"] for item in results[:2])
    return None


def db_path() -> str:
    return str(DB_PATH)
