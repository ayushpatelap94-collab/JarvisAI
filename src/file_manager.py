import os
import re
import sqlite3
import subprocess
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path

from .config_loader import load_app_aliases
from .security_guard import contains_protected_reference, is_excluded_path, is_protected_path

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
INDEX_DB = Path(os.environ.get("JARVIS_FILE_INDEX_DB", str(DATA_DIR / "file_index.sqlite3")))
SEARCH_CACHE = DATA_DIR / "last_file_search.json"

_INDEX_THREAD = None
_INDEX_LOCK = threading.Lock()
_INDEX_START_LOCK = threading.Lock()
_INDEX_PROGRESS = {
    "running": False,
    "started_at": 0.0,
    "scanned": 0,
    "indexed": 0,
    "current_root": "",
    "error": "",
}
_LAST_RESULTS = []
_LAST_OPENED_RESULT = None

def _safe_name(text):
    return re.sub(r"\s+", " ", str(text or "").strip().lower())


def _project_drive_root():
    drive = PROJECT_ROOT.drive
    if drive:
        return Path(drive + "\\")
    return None


# Windows Explorer Known Folder aliases.  Do not assume that Desktop or
# Documents live directly under %USERPROFILE%: OneDrive and enterprise
# policies can redirect them.  The registry values below are the same
# per-user locations Explorer uses.
def _registry_user_shell_folder(canonical_name):
    """Resolve a redirected Windows user folder from Explorer's registry.

    Returns None outside Windows or when the value is unavailable.  This is
    deliberately best-effort and never falls back to a fuzzy file-index hit.
    """
    try:
        import winreg
    except Exception:
        return None

    config = load_app_aliases()
    value_names = config["known_folder_registry_values"].get(canonical_name, ())
    if not value_names:
        return None

    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            config["known_folder_registry_path"],
        ) as key:
            for value_name in value_names:
                try:
                    raw, _ = winreg.QueryValueEx(key, value_name)
                except OSError:
                    continue
                if not raw:
                    continue
                expanded = os.path.expandvars(str(raw)).strip().strip('"')
                if expanded:
                    return Path(expanded)
    except Exception:
        logger.debug(
            "Could not resolve Windows known folder from registry: %s",
            canonical_name,
            exc_info=True,
        )
    return None


def _known_user_folder(name):
    """Return the real Explorer path for a common per-user folder.

    Registry is preferred so OneDrive/redirection is respected.  Conservative
    fallbacks are tried only when they actually exist.
    """
    normalized = _safe_name(name)
    config = load_app_aliases()
    canonical = config["known_folder_aliases"].get(normalized, normalized)
    if canonical not in config["known_folder_registry_values"]:
        return None

    candidates = []

    registry_path = _registry_user_shell_folder(canonical)
    if registry_path is not None:
        candidates.append(registry_path)

    display_name = canonical.title()

    # Standard non-redirected location.
    candidates.append(Path.home() / display_name)

    # Common OneDrive redirection fallback if the registry lookup is blocked.
    for env_name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        base = os.environ.get(env_name)
        if base:
            candidates.append(Path(base) / display_name)

    seen = set()
    for candidate in candidates:
        try:
            key = str(candidate).lower()
        except Exception:
            continue
        if key in seen:
            continue
        seen.add(key)
        try:
            if candidate.exists() and candidate.is_dir():
                return candidate
        except Exception:
            continue

    return None


def _is_known_user_folder_alias(text):
    return _safe_name(text) in load_app_aliases()["known_folder_aliases"]


def _default_roots():
    roots = []

    for canonical in load_app_aliases()["known_folder_registry_values"]:
        path = _known_user_folder(canonical)
        if path is not None:
            roots.append(path)

    if PROJECT_ROOT.exists():
        roots.append(PROJECT_ROOT)

    drive_root = _project_drive_root()
    if drive_root and drive_root.exists():
        roots.append(drive_root)

    unique = []
    seen = set()
    for root in roots:
        try:
            key = str(root.resolve()).lower()
        except Exception:
            key = str(root).lower()
        if key not in seen:
            seen.add(key)
            unique.append(root)
    return unique


def _connect():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(INDEX_DB), timeout=10)
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS files (
            path TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            name_lower TEXT NOT NULL,
            stem_lower TEXT NOT NULL,
            ext_lower TEXT NOT NULL,
            is_dir INTEGER NOT NULL,
            size INTEGER NOT NULL DEFAULT 0,
            mtime REAL NOT NULL DEFAULT 0,
            depth INTEGER NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_name_lower ON files(name_lower)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_stem_lower ON files(stem_lower)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_mtime ON files(mtime DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_files_is_dir ON files(is_dir)")
    return conn


def _should_skip_dir(path):
    return is_excluded_path(path) or _is_search_excluded_path(path)


def _is_search_excluded_path(path):
    excluded = {
        str(name).strip().lower()
        for name in load_app_aliases()["search_excluded_dirs"]
        if str(name).strip()
    }
    return any(part.lower() in excluded for part in Path(path).parts)


def _row_for_path(path):
    try:
        stat = path.stat()
        is_dir = int(path.is_dir())
        size = 0 if is_dir else int(stat.st_size)
        mtime = float(stat.st_mtime)
        name = path.name or str(path)
        stem = path.stem if not is_dir else name
        depth = max(0, len(path.parts) - 1)
        return (
            str(path),
            name,
            name.lower(),
            stem.lower(),
            path.suffix.lower(),
            is_dir,
            size,
            mtime,
            depth,
        )
    except (OSError, PermissionError):
        return None


def _scan_root(
    root,
    conn,
    seen_paths,
    batch,
    max_entries,
    table_name="files",
):
    root = Path(root)
    if not root.exists():
        return False

    if table_name not in {"files", "files_staging"}:
        raise ValueError("Unsupported file-index table name")

    insert_sql = f"""
        INSERT OR REPLACE INTO {table_name}
        (path, name, name_lower, stem_lower, ext_lower, is_dir, size, mtime, depth)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
    """

    for current, dirnames, filenames in os.walk(str(root), topdown=True):
        current_path = Path(current)

        filtered = []
        for dirname in dirnames:
            child = current_path / dirname
            if not _should_skip_dir(child):
                filtered.append(dirname)
        dirnames[:] = filtered

        entries = [current_path / d for d in dirnames]
        entries.extend(current_path / f for f in filenames)

        for path in entries:
            if _INDEX_PROGRESS["indexed"] >= max_entries:
                return True

            try:
                key = os.path.normcase(os.path.abspath(os.path.normpath(str(path))))
            except Exception:
                key = str(path).lower()
            if key in seen_paths:
                continue
            seen_paths.add(key)
            _INDEX_PROGRESS["scanned"] += 1

            row = _row_for_path(path)
            if row is None:
                continue

            batch.append(row)
            _INDEX_PROGRESS["indexed"] += 1

            if len(batch) >= 750:
                conn.executemany(insert_sql, batch)
                conn.commit()
                batch.clear()

    return False


def rebuild_index(max_entries=200000):
    with _INDEX_LOCK:
        if _INDEX_PROGRESS["running"]:
            return "File index build is already running."
        _INDEX_PROGRESS.update(
            running=True,
            started_at=time.time(),
            scanned=0,
            indexed=0,
            current_root="",
            error="",
        )

    conn = None
    try:
        conn = _connect()
        old_count = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])

        # Build into a staging table. The live index remains readable and intact
        # until the new scan has completed successfully.
        conn.execute("DROP TABLE IF EXISTS files_staging")
        conn.execute(
            """
            CREATE TABLE files_staging (
                path TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                name_lower TEXT NOT NULL,
                stem_lower TEXT NOT NULL,
                ext_lower TEXT NOT NULL,
                is_dir INTEGER NOT NULL,
                size INTEGER NOT NULL DEFAULT 0,
                mtime REAL NOT NULL DEFAULT 0,
                depth INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        conn.commit()

        seen_paths = set()
        batch = []
        limit_hit = False

        for root in _default_roots():
            _INDEX_PROGRESS["current_root"] = str(root)
            limit_hit = _scan_root(
                root,
                conn,
                seen_paths,
                batch,
                max_entries,
                table_name="files_staging",
            )
            if limit_hit:
                break

        if batch:
            conn.executemany(
                """
                INSERT OR REPLACE INTO files_staging
                (path, name, name_lower, stem_lower, ext_lower, is_dir, size, mtime, depth)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                batch,
            )
            conn.commit()
            batch.clear()

        staging_count = int(
            conn.execute("SELECT COUNT(*) FROM files_staging").fetchone()[0]
        )

        # A transient root/discovery failure must not wipe an existing useful
        # index. Empty is accepted only when there was no live index before.
        if staging_count <= 0 and old_count > 0:
            raise RuntimeError(
                "File-index rebuild produced no entries; previous index preserved."
            )

        # Atomic live-index replacement. If the process crashes before COMMIT,
        # SQLite rolls this transaction back and readers keep the previous data.
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM files")
        conn.execute(
            """
            INSERT INTO files
            (path, name, name_lower, stem_lower, ext_lower, is_dir, size, mtime, depth)
            SELECT path, name, name_lower, stem_lower, ext_lower, is_dir, size, mtime, depth
            FROM files_staging
            """
        )
        conn.execute("DROP TABLE files_staging")
        conn.commit()

        count = int(conn.execute("SELECT COUNT(*) FROM files").fetchone()[0])
        logger.info("File index rebuilt | entries=%s | limit_hit=%s", count, limit_hit)

        # V16.2: launcher discovery depends partly on this index. Refresh app
        # intelligence only after the new file index has committed.
        try:
            from .app_intelligence import refresh_app_inventory_async
            refresh_app_inventory_async()
        except Exception:
            logger.debug("Could not schedule V16 app inventory refresh", exc_info=True)

        if limit_hit:
            return f"File index ready with {count} items. The safety limit was reached."
        return f"File index ready with {count} items."

    except Exception as error:
        _INDEX_PROGRESS["error"] = str(error)
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
            try:
                conn.execute("DROP TABLE IF EXISTS files_staging")
                conn.commit()
            except Exception:
                pass
        logger.exception("File index build failed")
        return "I could not build the file index. The previous index was preserved."

    finally:
        if conn is not None:
            conn.close()
        _INDEX_PROGRESS["running"] = False
        _INDEX_PROGRESS["current_root"] = ""


def _index_worker():
    try:
        rebuild_index()
    except Exception:
        logger.exception("Background file index worker failed")
        _INDEX_PROGRESS["running"] = False


def start_index_build(background=True):
    global _INDEX_THREAD

    if not background:
        return rebuild_index()

    with _INDEX_START_LOCK:
        if _INDEX_PROGRESS["running"]:
            return "File index build is already running."
        if _INDEX_THREAD is not None and _INDEX_THREAD.is_alive():
            return "File index build is already running."

        thread = threading.Thread(
            target=_index_worker,
            name="JarvisFileIndexer",
            daemon=True,
        )
        _INDEX_THREAD = thread
        try:
            thread.start()
        except Exception:
            _INDEX_THREAD = None
            logger.exception("Could not start file index thread")
            return "I could not start the file index build."

    return "File index build started in the background."


def get_index_status():
    if _INDEX_PROGRESS["running"]:
        root = _INDEX_PROGRESS["current_root"] or "files"
        return (
            f"File index is building. Indexed {_INDEX_PROGRESS['indexed']} items so far. "
            f"Currently scanning {root}."
        )

    if not INDEX_DB.exists():
        return "File index has not been built yet. Say build file index."

    try:
        conn = _connect()
        count = conn.execute("SELECT COUNT(*) FROM files").fetchone()[0]
        conn.close()
        if count <= 0:
            return "File index is empty. Say rebuild file index."
        return f"File index is ready with {count} items."
    except Exception:
        logger.exception("Could not read file index status")
        return "I could not read the file index status."


def _index_has_data():
    if not INDEX_DB.exists():
        return False
    try:
        conn = _connect()
        row = conn.execute("SELECT 1 FROM files LIMIT 1").fetchone()
        conn.close()
        return bool(row)
    except Exception:
        return False


def _score_candidate(query, row):
    path, name, name_lower, stem_lower, ext_lower, is_dir, size, mtime, depth = row
    query = _safe_name(query)
    tokens = [t for t in re.split(r"[^a-z0-9]+", query) if t]

    score = 0
    if name_lower == query or stem_lower == query:
        score += 1200
    elif name_lower.startswith(query) or stem_lower.startswith(query):
        score += 850
    elif query in name_lower or query in stem_lower:
        score += 650

    if tokens:
        name_hits = sum(1 for token in tokens if token in name_lower or token in stem_lower)
        path_hits = sum(1 for token in tokens if token in path.lower())
        score += name_hits * 140
        score += path_hits * 25
        if name_hits == len(tokens):
            score += 250

    # V16 fuzzy ranking.  This improves typo/STT tolerance without changing
    # the old strong-auto-open threshold in find_and_open().  In other words,
    # fuzzy similarity helps discovery/ranking, but legacy file opening still
    # remains conservative unless the V16 unified resolver explicitly selects
    # a high-confidence target.
    q_compact = re.sub(r"[^a-z0-9]+", "", query)
    name_compact = re.sub(r"[^a-z0-9]+", "", stem_lower or name_lower)
    config = load_app_aliases()
    if (
        q_compact
        and name_compact
        and len(q_compact) >= int(config["file_search_min_fuzzy_query_chars"])
    ):
        fuzzy_ratio = SequenceMatcher(None, q_compact, name_compact).ratio()
        thresholds = config["file_search_fuzzy_thresholds"]
        scores = config["file_search_fuzzy_scores"]
        if fuzzy_ratio >= float(thresholds[0]):
            score += int(scores[0])
        elif fuzzy_ratio >= float(thresholds[1]):
            score += int(scores[1])
        elif fuzzy_ratio >= float(thresholds[2]):
            score += int(scores[2])

    if is_dir:
        score += 15

    # Prefer shallower paths when names are otherwise similar.
    score += max(0, 60 - min(int(depth), 60))

    # Small recency bonus, capped so name quality always dominates.
    age_days = max(0.0, (time.time() - float(mtime or 0)) / 86400.0)
    if age_days < 7:
        score += 40
    elif age_days < 30:
        score += 25
    elif age_days < 180:
        score += 10

    return score


def search_index(query, kind="any", limit=5):
    query = _safe_name(query)
    if not query:
        return []

    if not _index_has_data():
        return []

    tokens = [t for t in re.split(r"[^a-z0-9]+", query) if t]
    primary = max(tokens, key=len) if tokens else query
    like = f"%{primary}%"

    where = "(name_lower LIKE ? OR stem_lower LIKE ? OR lower(path) LIKE ?)"
    params = [like, like, like]
    if kind == "file":
        where += " AND is_dir = 0"
    elif kind == "folder":
        where += " AND is_dir = 1"

    try:
        conn = _connect()
        rows = conn.execute(
            f"""
            SELECT path, name, name_lower, stem_lower, ext_lower, is_dir, size, mtime, depth
            FROM files
            WHERE {where}
            ORDER BY mtime DESC
            LIMIT 350
            """,
            params,
        ).fetchall()

        # V16 fuzzy candidate widening.  A misspelling such as "jarves" or
        # "chrom" may have no literal SQL hit.  Pull a bounded prefix pool and
        # let _score_candidate() perform the expensive similarity calculation
        # only on that small set.
        if len(rows) < max(20, int(limit) * 4):
            prefixes = []
            for token in sorted(tokens, key=len, reverse=True):
                if len(token) >= 5:
                    prefix = token[:3]
                elif len(token) >= 3:
                    prefix = token[:2]
                else:
                    continue
                if prefix not in prefixes:
                    prefixes.append(prefix)
                if len(prefixes) >= 3:
                    break

            extra_rows = []
            for prefix in prefixes:
                fuzzy_where = "(name_lower LIKE ? OR stem_lower LIKE ? OR lower(path) LIKE ?)"
                fuzzy_params = [f"%{prefix}%", f"%{prefix}%", f"%{prefix}%"]
                if kind == "file":
                    fuzzy_where += " AND is_dir = 0"
                elif kind == "folder":
                    fuzzy_where += " AND is_dir = 1"
                extra_rows.extend(
                    conn.execute(
                        f"""
                        SELECT path, name, name_lower, stem_lower, ext_lower, is_dir, size, mtime, depth
                        FROM files
                        WHERE {fuzzy_where}
                        ORDER BY mtime DESC
                        LIMIT 500
                        """,
                        fuzzy_params,
                    ).fetchall()
                )

            if extra_rows:
                seen_paths = {str(row[0]).lower() for row in rows}
                for row in extra_rows:
                    key = str(row[0]).lower()
                    if key not in seen_paths:
                        rows.append(row)
                        seen_paths.add(key)

        conn.close()
    except Exception:
        logger.exception("File index search failed | query=%s", query)
        return []

    ranked = []
    min_relevance_score = float(load_app_aliases()["search_min_relevance_score"])
    for row in rows:
        score = _score_candidate(query, row)
        if score >= min_relevance_score:
            ranked.append((score, row))

    ranked.sort(key=lambda item: (-item[0], -float(item[1][7] or 0), len(item[1][0])))
    results = []
    for score, row in ranked[: max(1, int(limit))]:
        results.append(
            {
                "path": row[0],
                "name": row[1],
                "is_dir": bool(row[5]),
                "mtime": float(row[7] or 0),
                "score": int(score),
            }
        )
    return results


def _bounded_fallback_search(query, kind="any", limit=5):
    query = _safe_name(query)
    if not query:
        return []

    results = []
    visited_dirs = 0
    max_dirs = 2500
    max_depth_from_root = 5

    for root in _default_roots():
        root = Path(root)
        if not root.exists():
            continue
        root_depth = len(root.parts)

        for current, dirnames, filenames in os.walk(str(root), topdown=True):
            visited_dirs += 1
            if visited_dirs > max_dirs:
                break

            current_path = Path(current)
            depth = len(current_path.parts) - root_depth
            if depth >= max_depth_from_root:
                dirnames[:] = []
            else:
                dirnames[:] = [
                    d for d in dirnames
                    if not _should_skip_dir(current_path / d)
                ]

            candidates = []
            if kind != "file":
                candidates.extend((current_path / d, True) for d in dirnames)
            if kind != "folder":
                candidates.extend((current_path / f, False) for f in filenames)

            for path, is_dir in candidates:
                name = path.name.lower()
                stem = path.stem.lower()
                literal_match = (
                    query in name
                    or query in stem
                    or all(t in name for t in query.split())
                )
                fuzzy_match = False
                if not literal_match:
                    q_compact = re.sub(r"[^a-z0-9]+", "", query)
                    stem_compact = re.sub(r"[^a-z0-9]+", "", stem)
                    if min(len(q_compact), len(stem_compact)) >= int(
                        load_app_aliases()["file_content_fuzzy_min_chars"]
                    ):
                        fuzzy_match = (
                            SequenceMatcher(None, q_compact, stem_compact).ratio()
                            >= float(load_app_aliases()["file_content_fuzzy_threshold"])
                        )

                if literal_match or fuzzy_match:
                    try:
                        mtime = path.stat().st_mtime
                    except Exception:
                        mtime = 0
                    pseudo = (
                        str(path), path.name, name, stem, path.suffix.lower(), int(is_dir), 0, mtime, len(path.parts)
                    )
                    score = _score_candidate(query, pseudo)
                    if score >= float(load_app_aliases()["search_min_relevance_score"]):
                        results.append((score, pseudo))

            if len(results) >= 50:
                break
        if visited_dirs > max_dirs or len(results) >= 50:
            break

    results.sort(key=lambda x: (-x[0], -float(x[1][7] or 0), len(x[1][0])))
    return [
        {
            "path": row[0],
            "name": row[1],
            "is_dir": bool(row[5]),
            "mtime": float(row[7] or 0),
            "score": int(score),
        }
        for score, row in results[:limit]
    ]


def _remember_results(results):
    global _LAST_RESULTS
    _LAST_RESULTS = list(results or [])[:10]


def remember_external_results(results):
    """Allow another trusted local index (for example V16 content search)
    to populate the existing numbered-result context used by open result N.
    """
    normalized = []
    for item in list(results or [])[:10]:
        path = str(item.get("path") or "") if isinstance(item, dict) else ""
        if not path:
            continue
        candidate = dict(item)
        candidate.setdefault("name", Path(path).name or path)
        candidate.setdefault("is_dir", False)
        candidate.setdefault("mtime", 0.0)
        candidate.setdefault("score", 0)
        normalized.append(candidate)
    _remember_results(normalized)


def clear_external_results():
    """Clear numbered-result context after a search that produced no results."""
    _remember_results([])


def _format_results(results, heading="I found"):
    if not results:
        return "I could not find a matching file or folder."
    lines = [f"{heading} {len(results)} result" + ("s:" if len(results) != 1 else ":")]
    for i, item in enumerate(results, start=1):
        kind = "Folder" if item.get("is_dir") else "File"
        lines.append(f"{i}. {item.get('name')} — {kind} — {item.get('path')}")
    if len(results) > 1:
        lines.append("Say open result 1, open result 2, and so on.")
    return "\n".join(lines)


def _result_for_path(path, score=5000):
    path = Path(path)
    try:
        stat = path.stat()
        return {
            "path": str(path),
            "name": path.name or str(path),
            "is_dir": path.is_dir(),
            "mtime": float(stat.st_mtime),
            "score": int(score),
        }
    except Exception:
        return None


def _remember_opened_result(item):
    """Remember the most recently *opened* local file/folder.

    This is intentionally process-local and time-bounded by the reader.  It
    gives narrow follow-ups such as ``delete that folder`` a grounded subject
    after ``open result 1`` without guessing from a fresh fuzzy search.
    """
    global _LAST_OPENED_RESULT
    if not item:
        return
    try:
        path = Path(str(item.get("path") or ""))
        if not path.exists():
            return
        _LAST_OPENED_RESULT = {
            "path": str(path),
            "name": item.get("name") or path.name or str(path),
            "is_dir": bool(item.get("is_dir", path.is_dir())),
            "opened_at": time.time(),
        }
    except Exception:
        logger.debug("Could not remember opened file/folder context", exc_info=True)


def get_last_opened_result(expected_kind=None, max_age_seconds=600):
    """Return the recent opened local item for safe pronoun follow-ups.

    ``expected_kind`` may be ``file`` or ``folder``.  Stale or missing paths
    are never returned.
    """
    item = _LAST_OPENED_RESULT
    if not item:
        return None
    try:
        if time.time() - float(item.get("opened_at", 0)) > float(max_age_seconds):
            return None
        path = Path(str(item.get("path") or ""))
        if not path.exists():
            return None
        is_dir = bool(item.get("is_dir", path.is_dir()))
        if expected_kind == "folder" and not is_dir:
            return None
        if expected_kind == "file" and is_dir:
            return None
        result = dict(item)
        result["is_dir"] = is_dir
        return result
    except Exception:
        return None


def _is_runtime_internal_path(path):
    """Return True for Jarvis runtime/cache files that should not
    dominate generic search or the human-facing recent-files list.

    Explicit searches for a concrete filename still work; this filter is
    only used for generic aliases/recent-file presentation.
    """
    return is_excluded_path(path) or is_protected_path(path)


def find_items(query, kind="any", limit=5, remember=True):
    if contains_protected_reference(query):
        return []
    requested_limit = max(1, int(limit))
    results = search_index(query, kind=kind, limit=max(requested_limit * 3, 10))
    if not results:
        results = _bounded_fallback_search(
            query,
            kind=kind,
            limit=max(requested_limit * 3, 10),
        )
        if not _index_has_data() and not _INDEX_PROGRESS["running"]:
            start_index_build(background=True)

    # Known locations such as "jarvis", "downloads" and "documents"
    # should always rank ahead of similarly named runtime artifacts.
    results = [
        item
        for item in results
        if not is_protected_path(item.get("path"))
        and not is_excluded_path(item.get("path"))
        and not _is_search_excluded_path(item.get("path"))
    ]

    special = _special_path(query)
    special_result = None
    if (
        special is not None
        and not is_protected_path(special)
        and not is_excluded_path(special)
    ):
        allowed = (
            kind == "any"
            or (kind == "folder" and special.is_dir())
            or (kind == "file" and special.is_file())
        )
        if allowed:
            special_result = _result_for_path(special, score=10000)

    merged = []
    seen = set()
    if special_result is not None:
        merged.append(special_result)
        seen.add(str(special_result["path"]).lower())

    for item in results:
        key = str(item.get("path", "")).lower()
        if not key or key in seen:
            continue
        # For a generic known-location query, do not clutter the first
        # results with Jarvis database/log/lock files. Users can still
        # find those explicitly by filename.
        if special_result is not None and _is_runtime_internal_path(item.get("path", "")):
            continue
        merged.append(item)
        seen.add(key)
        if len(merged) >= requested_limit:
            break

    merged = merged[:requested_limit]
    if remember:
        _remember_results(merged)
    return merged


def find_only(query, kind="any", limit=5):
    results = find_items(query, kind=kind, limit=limit)
    return _format_results(results)


def _open_path(path):
    path = str(path)
    if is_protected_path(path) or not os.path.exists(path):
        return False
    try:
        os.startfile(path)
        return True
    except AttributeError:
        try:
            subprocess.Popen(["explorer.exe", path])
            return True
        except Exception:
            return False
    except Exception:
        logger.exception("Could not open path: %s", path)
        return False


def _special_path(query):
    q = _safe_name(query)

    config = load_app_aliases()
    canonical = config["known_folder_aliases"].get(q, q)
    user_folder = _known_user_folder(canonical)
    if user_folder is not None:
        return user_folder

    configured = config["special_folder_aliases"].get(q)
    if not configured:
        return None
    if configured.startswith("${KNOWN_FOLDER:") and configured.endswith("}"):
        folder_name = configured[len("${KNOWN_FOLDER:"):-1]
        return _known_user_folder(folder_name)
    path_text = configured.replace("${PROJECT_ROOT}", str(PROJECT_ROOT))
    path = Path(path_text)
    if path.exists():
        return path
    return None



# =========================================================
# LEGACY SAFE LAUNCHABLE FALLBACK (V16 COMPATIBILITY ONLY)
#
# V16 application intelligence + unified target resolution are now the
# primary launch path. Keep this older helper generic for compatibility; do
# not grow a per-game/per-app hard-coded alias table here.
# =========================================================

_LAUNCHABLE_EXTENSIONS = {".exe", ".lnk", ".url"}

_LAUNCH_QUERY_ALIASES = {}

_LAUNCH_REJECT_WORDS = {
    "uninstall",
    "uninstaller",
    "setup",
    "installer",
    "updater",
    "update",
    "crashhandler",
    "redistributable",
    "benchmark",
}


def _launch_terms(query):
    query = _safe_name(query)
    if not query:
        return []

    terms = [query]

    for alias in _LAUNCH_QUERY_ALIASES.get(query, ()):
        alias = _safe_name(alias)
        if alias and alias not in terms:
            terms.append(alias)

    return terms


def _launch_candidate_score(query, item):
    path = Path(str(item.get("path") or ""))
    suffix = path.suffix.lower()

    if suffix not in _LAUNCHABLE_EXTENSIONS:
        return -1

    stem = _safe_name(path.stem)
    name = _safe_name(path.name)
    full_path = _safe_name(str(path))

    if not stem:
        return -1

    reject_text = f"{stem} {name}"

    if any(word in reject_text for word in _LAUNCH_REJECT_WORDS):
        return -1

    score = 0

    for term in _launch_terms(query):
        if stem == term:
            score = max(score, 10000)
        elif name == term:
            score = max(score, 9800)
        elif stem.startswith(term) or term.startswith(stem):
            score = max(score, 8800)
        elif term in stem:
            score = max(score, 8200)
        else:
            tokens = [
                token
                for token in term.split()
                if len(token) >= 2
            ]

            if (
                tokens
                and all(
                    token in stem or token in full_path
                    for token in tokens
                )
            ):
                score = max(score, 7600)

    # Generic preference only: shortcuts are normally safer/more intentional
    # launch targets than raw executables. No product-specific ranking.
    if suffix == ".lnk":
        score += 100
    elif suffix == ".url":
        score += 80
    elif suffix == ".exe":
        score += 60

    return score


def find_launchable_targets(query, limit=8, safe_only=True):
    """Return strongly matched executable/shortcut candidates without opening.

    This exposes the useful V15.4 launcher discovery to the V16 unified target
    resolver.  It stays generic: no per-game or per-app alias table is used.
    Very short queries are rejected so abbreviations such as ``gt`` cannot
    accidentally become prefix-authorized executable launches.
    """

    query = _safe_name(query)

    if not query:
        return []

    compact_query = re.sub(r"[^a-z0-9]+", "", query.lower())
    if len(compact_query) < 3:
        return []

    candidates = []
    seen = set()

    def add_candidates(items):
        for item in items:
            path = str(item.get("path") or "")
            key = path.lower()

            if not path or key in seen:
                continue

            seen.add(key)

            score = _launch_candidate_score(
                query,
                item,
            )

            if score < 0:
                continue

            enriched = dict(item)
            enriched["launch_score"] = int(score)
            candidates.append(enriched)

    for term in _launch_terms(query):
        indexed = search_index(
            term,
            kind="file",
            limit=35,
        )
        add_candidates(indexed)

        # If the index is stale or has no suitable launcher, do a bounded
        # local fallback search. It is intentionally not an unbounded drive scan.
        has_strong_for_term = any(
            int(item.get("launch_score") or 0) >= 8200
            for item in candidates
        )

        if not has_strong_for_term:
            fallback = _bounded_fallback_search(
                term,
                kind="file",
                limit=25,
            )
            add_candidates(fallback)

    candidates.sort(
        key=lambda item: (
            -int(item.get("launch_score") or 0),
            len(str(item.get("path") or "")),
        )
    )

    candidates = [
        item for item in candidates
        if int(item.get("launch_score") or 0) >= 8200
    ]

    if not candidates:
        return []

    if safe_only and len(candidates) > 1:
        top_score = int(candidates[0].get("launch_score") or 0)
        second_score = int(candidates[1].get("launch_score") or 0)
        # Preserve the legacy V15.4 safety rule: do not guess between nearly
        # equal executable/shortcut candidates.
        if top_score - second_score < 100:
            return []

    return candidates[: max(1, int(limit))]


def open_launchable_target(query):
    """Open one strongly matched executable/shortcut from Jarvis search.

    This compatibility helper now uses the same discovery routine exported to
    the V16 unified resolver, keeping one launcher source of truth.
    """

    candidates = find_launchable_targets(query, limit=1, safe_only=True)
    if not candidates:
        return None

    top = candidates[0]
    path = str(top.get("path") or "")
    top_score = int(top.get("launch_score") or 0)

    if not path or not os.path.exists(path):
        return None

    if _open_path(path):
        logger.info(
            (
                "Opened launchable target | "
                "query=%s | path=%s | score=%s"
            ),
            query,
            path,
            top_score,
        )

        display = Path(path).stem or Path(path).name
        return f"Opening {display}."

    return None



def find_and_open(query):
    query = str(query or "").strip()
    if not query:
        return None

    direct = Path(os.path.expandvars(os.path.expanduser(query.strip('"'))))
    if direct.exists():
        if _open_path(direct):
            _remember_opened_result(_result_for_path(direct, score=10000))
            return f"Opening {direct.name or str(direct)}."

    special = _special_path(query)
    if special is not None and _open_path(special):
        _remember_opened_result(_result_for_path(special, score=10000))
        return f"Opening {special.name or str(special)}."

    results = find_items(query, limit=5)
    if not results:
        return None

    if len(results) == 1:
        top = results[0]
        if _open_path(top["path"]):
            _remember_opened_result(top)
            return f"Opening {top['name']}."
        return f"I found {top['name']}, but I could not open it."

    top = results[0]
    second = results[1]
    strong = top["score"] >= 900 and (top["score"] - second["score"] >= 120)
    if strong:
        if _open_path(top["path"]):
            _remember_opened_result(top)
            return f"Opening {top['name']}."

    return _format_results(results, heading="I found")


def open_search_result(number):
    try:
        index = int(number) - 1
    except Exception:
        return "Please say a result number, for example open result 2."

    if index < 0 or index >= len(_LAST_RESULTS):
        return "That result number is not available. Search for the file again first."

    item = _LAST_RESULTS[index]
    if _open_path(item["path"]):
        _remember_opened_result(item)
        return f"Opening {item['name']}."
    return f"I could not open {item['name']}."


def _close_explorer_folder_path(path):
    """Close only Explorer windows displaying the exact folder path."""
    try:
        target = Path(path)
        if not target.exists() or not target.is_dir():
            return 0
        target = str(target.resolve())
    except Exception:
        target = str(path)

    powershell_script = r"""
$ErrorActionPreference = 'SilentlyContinue'
$TargetRaw = $env:JARVIS_TARGET_FOLDER
if ([string]::IsNullOrWhiteSpace($TargetRaw)) {
    Write-Output 0
    exit 0
}
try { $Target = [System.IO.Path]::GetFullPath($TargetRaw).TrimEnd('\\') }
catch { $Target = $TargetRaw.TrimEnd('\\') }

$Shell = New-Object -ComObject Shell.Application
$Count = 0
foreach ($Window in @($Shell.Windows())) {
    try {
        $ExeName = [System.IO.Path]::GetFileName([string]$Window.FullName)
        if ($ExeName -ine 'explorer.exe') { continue }
        $FolderPath = $null
        try { $FolderPath = [string]$Window.Document.Folder.Self.Path } catch {}
        if ([string]::IsNullOrWhiteSpace($FolderPath)) { continue }
        try { $Candidate = [System.IO.Path]::GetFullPath($FolderPath).TrimEnd('\\') }
        catch { $Candidate = $FolderPath.TrimEnd('\\') }
        if ($Candidate -ieq $Target) {
            $Window.Quit()
            $Count++
        }
    } catch {}
}
Write-Output $Count
"""
    env = os.environ.copy()
    env["JARVIS_TARGET_FOLDER"] = target
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", powershell_script],
            capture_output=True,
            text=True,
            timeout=6,
            env=env,
        )
        if result.returncode != 0:
            logger.warning(
                "Explorer folder close failed | path=%s | stderr=%s",
                target,
                result.stderr.strip(),
            )
            return 0
        output = result.stdout.strip().splitlines()
        if not output:
            return 0
        try:
            return max(0, int(output[-1].strip()))
        except Exception:
            return 0
    except subprocess.TimeoutExpired:
        logger.warning("Explorer folder close timed out | path=%s", target)
        return 0
    except Exception:
        logger.exception("Explorer folder close failed | path=%s", target)
        return 0


def close_search_result(number):
    try:
        index = int(number) - 1
    except Exception:
        return "Please say a result number, for example close result 2."
    if index < 0 or index >= len(_LAST_RESULTS):
        return "That result number is not available. Search for the folder again first."
    item = _LAST_RESULTS[index]
    if not item.get("is_dir"):
        return (
            f"{item.get('name', 'That result')} is a file. "
            "I can only close folder results safely right now."
        )
    count = _close_explorer_folder_path(item.get("path", ""))
    if count > 0:
        return f"Closed {item.get('name', 'the folder')}."
    return f"{item.get('name', 'That folder')} is not open in File Explorer."


def close_known_folder(query):
    """Close a known folder alias without treating it as an application."""
    query = str(query or "").strip()
    if not query:
        return None
    target = _special_path(query)
    if target is None:
        direct = Path(os.path.expandvars(os.path.expanduser(query.strip('"'))))
        if direct.exists() and direct.is_dir():
            target = direct
    if target is None or not target.exists() or not target.is_dir():
        return None
    count = _close_explorer_folder_path(target)
    label = target.name or str(target)
    if count > 0:
        return f"Closed {label}."
    return f"{label} is not open in File Explorer."


def _recent_file_results(limit=5):
    requested_limit = max(1, min(int(limit), 10))
    try:
        conn = _connect()
        # Pull a wider window and filter Jarvis runtime/cache artifacts in
        # Python so the list reflects files the user is actually likely to
        # care about.
        rows = conn.execute(
            """
            SELECT path, name, mtime
            FROM files
            WHERE is_dir = 0
            ORDER BY mtime DESC
            LIMIT 120
            """
        ).fetchall()
        conn.close()
    except Exception:
        logger.exception("Could not query recent files")
        return None

    results = []
    for row in rows:
        if _is_runtime_internal_path(row[0]):
            continue
        results.append(
            {
                "path": row[0],
                "name": row[1],
                "is_dir": False,
                "mtime": row[2],
                "score": 0,
            }
        )
        if len(results) >= requested_limit:
            break
    return results


def list_recent_files(limit=5):
    if not _index_has_data():
        if not _INDEX_PROGRESS["running"]:
            start_index_build(background=True)
        return "File index is not ready yet. I started building it in the background."

    results = _recent_file_results(limit)
    if results is None:
        return "I could not read recent files."
    if not results:
        return "I could not find any recent user files yet."

    _remember_results(results)
    return _format_results(results, heading="Your recent files are")


def open_recent_file(number=1):
    if not _index_has_data():
        if not _INDEX_PROGRESS["running"]:
            start_index_build(background=True)
        return "File index is not ready yet. I started building it in the background."

    try:
        idx = max(1, int(number))
    except Exception:
        idx = 1

    results = _recent_file_results(max(idx, 5))
    if results is None:
        return "I could not read recent files."
    if idx > len(results):
        return "I could not find that recent file."

    item = results[idx - 1]
    if _open_path(item["path"]):
        _remember_opened_result(item)
        return f"Opening {item['name']}."
    return f"I found {item['name']}, but I could not open it."


# =========================================================
# PHASE 2B - PUBLIC PATH RESOLUTION HELPERS
# =========================================================

def get_search_result(number):
    """Return a copy of a remembered search result by 1-based number."""
    try:
        index = int(number) - 1
    except Exception:
        return None
    if index < 0 or index >= len(_LAST_RESULTS):
        return None
    return dict(_LAST_RESULTS[index])


def resolve_path_reference(reference, kind="any"):
    """Resolve a safe human reference to one concrete existing path.

    Returns (item, message). If resolution is ambiguous, item is None and
    message contains a numbered result list; those results are remembered so
    the next command can use "result 1", "result 2", etc.
    """
    reference = str(reference or "").strip().strip('"')
    if not reference:
        return None, "Tell me which file or folder you mean."

    result_match = re.fullmatch(r"(?:result|option)\s+(\d+)", reference, flags=re.IGNORECASE)
    if result_match:
        item = get_search_result(result_match.group(1))
        if item is None:
            return None, "That result number is not available. Search for the item again first."
        if kind == "file" and item.get("is_dir"):
            return None, "That result is a folder, not a file."
        if kind == "folder" and not item.get("is_dir"):
            return None, "That result is a file, not a folder."
        if not Path(item.get("path", "")).exists():
            return None, "That result no longer exists. Search again first."
        return item, None

    direct = Path(os.path.expandvars(os.path.expanduser(reference)))
    if direct.exists():
        if contains_protected_reference(reference) or is_protected_path(direct):
            return None, "That path is protected, so I can't access it."
        direct_item = _result_for_path(direct, score=10000)
        if direct_item is not None:
            if kind == "file" and direct_item.get("is_dir"):
                return None, "That path is a folder, not a file."
            if kind == "folder" and not direct_item.get("is_dir"):
                return None, "That path is a file, not a folder."
            return direct_item, None

    special = _special_path(reference)
    if special is not None:
        special_item = _result_for_path(special, score=10000)
        if special_item is not None:
            if kind == "file" and special_item.get("is_dir"):
                return None, "That location is a folder, not a file."
            if kind == "folder" and not special_item.get("is_dir"):
                return None, "That location is a file, not a folder."
            return special_item, None

    # A known Windows location must never degrade into a fuzzy index search.
    # Otherwise an unavailable/redirected Desktop can accidentally resolve to
    # a folder merely containing the word "Desktop" in its name.
    if _is_known_user_folder_alias(reference):
        return None, (
            f"I could not safely resolve your Windows {reference.title()} folder. "
            "I did not create or move anything."
        )

    results = find_items(reference, kind=kind, limit=5)
    if not results:
        return None, "I could not find a matching file or folder."

    if len(results) == 1:
        return dict(results[0]), None

    top = results[0]
    second = results[1]
    strong = top.get("score", 0) >= 900 and (
        top.get("score", 0) - second.get("score", 0) >= 120
    )
    if strong:
        return dict(top), None

    return None, _format_results(results, heading="I found")
