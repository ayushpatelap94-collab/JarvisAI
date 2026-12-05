"""Jarvis V16.3.6 - local document/content intelligence.

The content index is local-only. It merges Jarvis's existing file index with a
fresh bounded scan of real Windows personal folders so newly created documents
become searchable immediately without rebuilding the whole file index first.
It extracts bounded text from common document/code formats and stores it in a
separate SQLite database for deterministic local search.

No file is executed or modified by this module.
"""

from __future__ import annotations

import html
import os
import re
import sqlite3
import threading
import time
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

from .security_guard import is_excluded_path, is_protected_path, redact_sensitive_text

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data" / "intelligence"
DB_PATH = Path(
    os.environ.get(
        "JARVIS_CONTENT_INDEX_DB",
        str(DATA_DIR / "jarvis_content.db"),
    )
)
FILE_INDEX_DB = Path(
    os.environ.get(
        "JARVIS_FILE_INDEX_DB",
        str(PROJECT_ROOT / "data" / "file_index.sqlite3"),
    )
)

CONTENT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".rtf",
    ".py", ".json", ".jsonl", ".csv", ".log", ".ini", ".cfg", ".conf",
    ".toml", ".yaml", ".yml", ".xml", ".html", ".htm", ".css",
    ".js", ".ts", ".java", ".c", ".cpp", ".h", ".hpp", ".cs",
    ".ps1", ".bat", ".cmd", ".sql",
    ".docx", ".pptx", ".xlsx", ".pdf",
}

PREFERRED_DOCUMENT_EXTENSIONS = {".pdf", ".docx", ".pptx", ".xlsx", ".txt", ".md", ".rtf"}
MAX_SOURCE_FILE_BYTES = int(os.environ.get("JARVIS_CONTENT_MAX_FILE_BYTES", str(25 * 1024 * 1024)))
MAX_EXTRACTED_CHARS = int(os.environ.get("JARVIS_CONTENT_MAX_CHARS", "250000"))
MAX_INDEX_FILES = int(os.environ.get("JARVIS_CONTENT_MAX_FILES", "12000"))

_BUILD_LOCK = threading.Lock()
_BUILD_START_LOCK = threading.Lock()
_BUILD_THREAD = None
_BUILD_STATE = {
    "running": False,
    "started_at": 0.0,
    "finished_at": 0.0,
    "scanned": 0,
    "indexed": 0,
    "skipped": 0,
    "errors": 0,
    "current_file": "",
    "last_error": "",
}


def _path_identity(path_value: object) -> str:
    """Return a stable local identity for path de-duplication.

    On Windows, normcase collapses drive/path case so the same document cannot
    accumulate duplicate content-index records after Explorer/OneDrive casing
    changes. The original path spelling is still stored for opening/display.
    """
    text = str(path_value or "").strip()
    if not text:
        return ""
    try:
        text = os.path.abspath(os.path.normpath(text))
    except Exception:
        pass
    return os.path.normcase(text)


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS documents (
            path TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            ext TEXT NOT NULL,
            size INTEGER NOT NULL DEFAULT 0,
            mtime REAL NOT NULL DEFAULT 0,
            extractor TEXT NOT NULL DEFAULT '',
            text_content TEXT NOT NULL DEFAULT '',
            indexed_at REAL NOT NULL DEFAULT 0,
            error TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_name ON documents(name)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_ext ON documents(ext)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_documents_mtime ON documents(mtime DESC)")

    try:
        conn.execute(
            """
            CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(
                path UNINDEXED,
                name,
                text_content
            )
            """
        )
        conn.execute(
            "CREATE TABLE IF NOT EXISTS content_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO content_meta(key, value) VALUES('fts5', '1')"
        )
    except sqlite3.OperationalError:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS content_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT OR REPLACE INTO content_meta(key, value) VALUES('fts5', '0')"
        )
    conn.commit()
    return conn


def _safe_document_path(path_text: str) -> bool:
    try:
        if is_protected_path(path_text) or is_excluded_path(path_text):
            return False
        return True
    except Exception:
        return False


def _decode_bytes(data: bytes) -> str:
    if not data:
        return ""
    encodings = ["utf-8", "utf-8-sig"]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        encodings.append("utf-16")
    encodings += ["cp1252", "latin-1"]
    for encoding in encodings:
        try:
            return data.decode(encoding)
        except Exception:
            continue
    return data.decode("utf-8", errors="ignore")


def _bounded(text: str) -> str:
    text = str(text or "").replace("\x00", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text[:MAX_EXTRACTED_CHARS].strip()


def _redact_sensitive_text(text: str) -> str:
    return redact_sensitive_text(text)


def _extract_plain(path: Path) -> Tuple[str, str]:
    """Extract ordinary text files without rejecting legitimate UTF-16 text.

    Windows PowerShell 5.1 commonly writes ``Set-Content`` text as UTF-16 LE.
    The old binary guard saw the embedded NUL bytes and rejected those files
    before ``_decode_bytes`` had a chance to decode them.  Detect UTF-16 first
    (BOM or the characteristic alternating-NUL pattern), while still rejecting
    genuinely binary data that merely has a text-like extension.
    """
    data = path.read_bytes()
    if not data:
        return "", "empty"

    sample = data[:4096]

    # BOM-backed UTF-16 is unambiguous and is the normal Windows PowerShell
    # 5.1 Set-Content representation.
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return _bounded(data.decode("utf-16")), "plain-utf16"
        except UnicodeDecodeError:
            return "", "invalid UTF-16 text"

    if b"\x00" in sample and path.suffix.lower() not in {".rtf"}:
        # UTF-16 without a BOM usually has NULs concentrated on every other
        # byte for Latin-script text. Require a strong alternating pattern so
        # arbitrary binary files are not misclassified as text.
        even = sample[0::2]
        odd = sample[1::2]
        even_ratio = (even.count(0) / max(1, len(even)))
        odd_ratio = (odd.count(0) / max(1, len(odd)))

        encoding = None
        if odd_ratio >= 0.30 and even_ratio <= 0.10:
            encoding = "utf-16-le"
        elif even_ratio >= 0.30 and odd_ratio <= 0.10:
            encoding = "utf-16-be"

        if encoding:
            try:
                return _bounded(data.decode(encoding)), f"plain-{encoding}"
            except UnicodeDecodeError:
                pass
        return "", "binary-looking text file"

    return _bounded(_decode_bytes(data)), "plain"


def _xml_text(xml_bytes: bytes) -> str:
    text = _decode_bytes(xml_bytes)
    # Preserve paragraph/cell boundaries before stripping tags.
    text = re.sub(r"</(?:w:p|a:p|row|c|si|t)>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    return html.unescape(text)


def _extract_docx(path: Path) -> Tuple[str, str]:
    chunks = []
    with zipfile.ZipFile(path, "r") as archive:
        names = archive.namelist()
        wanted = [
            name for name in names
            if name == "word/document.xml"
            or re.fullmatch(r"word/(?:header|footer)\d+\.xml", name)
        ]
        for name in wanted:
            chunks.append(_xml_text(archive.read(name)))
    return _bounded("\n".join(chunks)), "docx-xml"


def _extract_pptx(path: Path) -> Tuple[str, str]:
    chunks = []
    with zipfile.ZipFile(path, "r") as archive:
        names = sorted(
            name for name in archive.namelist()
            if re.fullmatch(r"ppt/slides/slide\d+\.xml", name)
            or re.fullmatch(r"ppt/notesSlides/notesSlide\d+\.xml", name)
        )
        for name in names:
            chunks.append(_xml_text(archive.read(name)))
    return _bounded("\n".join(chunks)), "pptx-xml"


def _extract_xlsx(path: Path) -> Tuple[str, str]:
    chunks = []
    with zipfile.ZipFile(path, "r") as archive:
        names = archive.namelist()
        if "xl/sharedStrings.xml" in names:
            chunks.append(_xml_text(archive.read("xl/sharedStrings.xml")))
        worksheet_names = sorted(
            name for name in names if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", name)
        )
        for name in worksheet_names[:100]:
            chunks.append(_xml_text(archive.read(name)))
    return _bounded("\n".join(chunks)), "xlsx-xml"


def _extract_pdf(path: Path) -> Tuple[str, str]:
    reader_cls = None
    extractor_name = ""
    try:
        from pypdf import PdfReader  # type: ignore
        reader_cls = PdfReader
        extractor_name = "pypdf"
    except Exception:
        try:
            from PyPDF2 import PdfReader  # type: ignore
            reader_cls = PdfReader
            extractor_name = "PyPDF2"
        except Exception:
            return "", "PDF text extractor unavailable (install pypdf)"

    chunks = []
    try:
        reader = reader_cls(str(path))
        for page in reader.pages:
            try:
                chunks.append(page.extract_text() or "")
            except Exception:
                continue
            if sum(len(chunk) for chunk in chunks) >= MAX_EXTRACTED_CHARS:
                break
    except Exception as exc:
        return "", f"PDF extraction failed: {type(exc).__name__}"
    return _bounded("\n".join(chunks)), extractor_name


def extract_text(path: Path) -> Tuple[str, str]:
    ext = path.suffix.lower()
    if ext not in CONTENT_EXTENSIONS:
        return "", "unsupported extension"
    try:
        size = int(path.stat().st_size)
    except Exception:
        return "", "unreadable"
    if size <= 0:
        return "", "empty"
    if size > MAX_SOURCE_FILE_BYTES:
        return "", "file exceeds content-index size limit"

    try:
        if ext == ".docx":
            return _extract_docx(path)
        if ext == ".pptx":
            return _extract_pptx(path)
        if ext == ".xlsx":
            return _extract_xlsx(path)
        if ext == ".pdf":
            return _extract_pdf(path)
        return _extract_plain(path)
    except (PermissionError, OSError):
        return "", "file could not be read"
    except zipfile.BadZipFile:
        return "", "document container is invalid"
    except Exception as exc:
        logger.debug("Content extraction failed: %s", path, exc_info=True)
        return "", f"extraction failed: {type(exc).__name__}"


def _indexed_source_files(limit: int = MAX_INDEX_FILES) -> List[Tuple[str, str, str, int, float]]:
    if not FILE_INDEX_DB.exists():
        return []
    placeholders = ",".join("?" for _ in CONTENT_EXTENSIONS)
    try:
        conn = sqlite3.connect(str(FILE_INDEX_DB), timeout=10)
        rows = conn.execute(
            f"""
            SELECT path, name, ext_lower, size, mtime
            FROM files
            WHERE is_dir = 0
              AND ext_lower IN ({placeholders})
              AND size > 0
              AND size <= ?
            ORDER BY mtime DESC
            LIMIT ?
            """,
            (*sorted(CONTENT_EXTENSIONS), MAX_SOURCE_FILE_BYTES, max(1, int(limit))),
        ).fetchall()
        conn.close()
        return rows
    except Exception:
        logger.exception("Could not enumerate content candidates from file index")
        return []


def _dedupe_existing_roots(roots: Iterable[Path]) -> List[Path]:
    unique: List[Path] = []
    seen = set()
    for raw in roots:
        try:
            path = Path(raw).expanduser()
            if not path.exists() or not path.is_dir():
                continue
            try:
                key = os.path.normcase(str(path.resolve()))
            except Exception:
                key = os.path.normcase(str(path.absolute()))
            if key in seen:
                continue
            seen.add(key)
            unique.append(path)
        except Exception:
            continue
    return unique


def _fresh_personal_roots() -> List[Path]:
    """Return bounded user-content roots using the same Windows locations Explorer uses.

    V16.3.5 relied only on the persistent file-index database. That meant a file
    created after the last file-index rebuild could not appear in Content
    Intelligence even after saying "build content index". V16.3.6 keeps the
    efficient file-index source, but supplements it with a fresh scan of the
    user's common document locations.
    """
    roots: List[Path] = []

    # Reuse the project-wide Known Folder resolver so OneDrive/redirection is
    # respected on the real Windows laptop.
    try:
        from .file_manager import _known_user_folder
        for name in ("documents", "desktop", "downloads"):
            try:
                resolved = _known_user_folder(name)
            except Exception:
                resolved = None
            if resolved is not None:
                roots.append(Path(resolved))
    except Exception:
        pass

    # Conservative fallbacks for unusual environments or tests.
    home = Path.home()
    for name in ("Documents", "Desktop", "Downloads"):
        roots.append(home / name)

    for env_name in ("OneDrive", "OneDriveConsumer", "OneDriveCommercial"):
        raw = os.environ.get(env_name)
        if not raw:
            continue
        base = Path(os.path.expandvars(raw))
        roots.extend([base / "Documents", base / "Desktop"])

    # Optional test/advanced roots. Semicolon matches Windows PATH-style use.
    extra = os.environ.get("JARVIS_CONTENT_EXTRA_ROOTS", "")
    if extra:
        for raw in extra.split(";"):
            raw = raw.strip().strip('"')
            if raw:
                roots.append(Path(os.path.expandvars(raw)))

    return _dedupe_existing_roots(roots)


def _fresh_personal_source_files(
    limit: int = MAX_INDEX_FILES,
) -> List[Tuple[str, str, str, int, float]]:
    """Freshly enumerate content files from personal roots without mutating them."""
    rows: List[Tuple[str, str, str, int, float]] = []
    seen = set()
    max_dirs = max(500, int(os.environ.get("JARVIS_CONTENT_FRESH_MAX_DIRS", "6000")))
    visited_dirs = 0

    for root in _fresh_personal_roots():
        if len(rows) >= max(1, int(limit)) or visited_dirs >= max_dirs:
            break
        try:
            walker = os.walk(str(root), topdown=True)
        except Exception:
            continue

        for current, dirnames, filenames in walker:
            visited_dirs += 1
            if visited_dirs > max_dirs:
                break

            # Keep the direct scan bounded and skip the same noisy/sensitive
            # directory classes as the content extractor.
            dirnames[:] = [
                name for name in dirnames
                if not is_excluded_path(Path(current) / name)
                and not name.startswith(".")
            ]

            current_path = Path(current)
            for filename in filenames:
                if len(rows) >= max(1, int(limit)):
                    break
                path = current_path / filename
                ext = path.suffix.lower()
                if ext not in CONTENT_EXTENSIONS:
                    continue
                path_text = str(path)
                if not _safe_document_path(path_text):
                    continue
                try:
                    stat = path.stat()
                except (OSError, PermissionError):
                    continue
                size = int(stat.st_size)
                if size <= 0 or size > MAX_SOURCE_FILE_BYTES:
                    continue
                try:
                    key = os.path.normcase(str(path.resolve()))
                except Exception:
                    key = os.path.normcase(path_text)
                if key in seen:
                    continue
                seen.add(key)
                rows.append((path_text, path.name, ext, size, float(stat.st_mtime)))

    rows.sort(key=lambda row: float(row[4] or 0.0), reverse=True)
    return rows[:max(1, int(limit))]


def _content_source_files(
    limit: int = MAX_INDEX_FILES,
) -> List[Tuple[str, str, str, int, float]]:
    """Merge persistent file-index candidates with fresh personal-folder state.

    Fresh personal metadata intentionally wins for duplicate paths, so modified
    documents are re-read even if the broader file index is older.
    """
    limit = max(1, int(limit))
    indexed = _indexed_source_files(limit)
    fresh = _fresh_personal_source_files(limit)

    merged: Dict[str, Tuple[str, str, str, int, float]] = {}
    for row in indexed:
        path_text = str(row[0])
        key = _path_identity(path_text)
        merged[key] = (path_text, str(row[1]), str(row[2]), int(row[3] or 0), float(row[4] or 0.0))

    # Fresh personal enumeration overrides stale file-index metadata.
    for row in fresh:
        path_text = str(row[0])
        key = _path_identity(path_text)
        merged[key] = row

    rows = list(merged.values())
    rows.sort(key=lambda row: float(row[4] or 0.0), reverse=True)
    return rows[:limit]


def _fts_enabled(conn: sqlite3.Connection) -> bool:
    try:
        row = conn.execute("SELECT value FROM content_meta WHERE key='fts5'").fetchone()
        return bool(row and str(row[0]) == "1")
    except Exception:
        return False


def _delete_document(conn: sqlite3.Connection, path: str) -> None:
    conn.execute("DELETE FROM documents WHERE path = ?", (path,))
    if _fts_enabled(conn):
        try:
            conn.execute("DELETE FROM documents_fts WHERE path = ?", (path,))
        except sqlite3.OperationalError:
            pass


def _upsert_document(
    conn: sqlite3.Connection,
    *,
    path: str,
    name: str,
    ext: str,
    size: int,
    mtime: float,
    extractor: str,
    text_content: str,
    error: str,
) -> None:
    conn.execute(
        """
        INSERT OR REPLACE INTO documents
        (path, name, ext, size, mtime, extractor, text_content, indexed_at, error)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            path, name, ext, int(size), float(mtime), extractor,
            text_content, time.time(), error,
        ),
    )
    if _fts_enabled(conn):
        try:
            conn.execute("DELETE FROM documents_fts WHERE path = ?", (path,))
            if text_content:
                conn.execute(
                    "INSERT INTO documents_fts(path, name, text_content) VALUES (?, ?, ?)",
                    (path, name, text_content),
                )
        except sqlite3.OperationalError:
            pass


def build_content_index(force: bool = False, max_files: int = MAX_INDEX_FILES) -> str:
    if not _BUILD_LOCK.acquire(blocking=False):
        return "Content index build is already running."

    _BUILD_STATE.update(
        running=True,
        started_at=time.time(),
        scanned=0,
        indexed=0,
        skipped=0,
        errors=0,
        current_file="",
        last_error="",
    )

    conn = None
    try:
        source_rows = _content_source_files(max_files)
        if not source_rows:
            return (
                "I could not find content-indexable files in the current file index "
                "or the current personal document folders."
            )

        conn = _connect()
        existing_rows = list(
            conn.execute(
                "SELECT path, size, mtime, text_content, error FROM documents"
            )
        )

        # Identity map avoids duplicate records that differ only by Windows path
        # casing. Prefer the most recently encountered row and clean older twins
        # during this build.
        existing = {}
        duplicate_existing_paths = []
        for row in existing_rows:
            stored_path = str(row["path"] or "")
            identity = _path_identity(stored_path)
            if not identity:
                continue
            if identity in existing:
                duplicate_existing_paths.append(stored_path)
                continue
            existing[identity] = (
                stored_path,
                int(row["size"]),
                float(row["mtime"]),
                bool(str(row["text_content"] or "").strip()),
                str(row["error"] or ""),
            )

        for duplicate_path in duplicate_existing_paths:
            _delete_document(conn, duplicate_path)

        seen_identities = set()

        for path_text, name, ext, size, mtime in source_rows:
            _BUILD_STATE["scanned"] += 1
            _BUILD_STATE["current_file"] = str(path_text)
            path_text = str(path_text)
            identity = _path_identity(path_text)
            if not identity:
                _BUILD_STATE["skipped"] += 1
                continue
            seen_identities.add(identity)

            if not _safe_document_path(path_text):
                _BUILD_STATE["skipped"] += 1
                continue

            path = Path(path_text)
            try:
                if not path.exists() or not path.is_file():
                    _BUILD_STATE["skipped"] += 1
                    continue
            except Exception:
                _BUILD_STATE["skipped"] += 1
                continue

            previous = existing.get(identity)
            if (
                not force
                and previous is not None
                and previous[1] == int(size or 0)
                and abs(previous[2] - float(mtime or 0.0)) < 0.001
                and previous[3]
            ):
                # If only the path spelling/case changed, migrate the row to the
                # fresh canonical spelling without re-extracting the document.
                previous_path = previous[0]
                if previous_path != path_text:
                    old_row = conn.execute(
                        "SELECT name, ext, size, mtime, extractor, text_content, error "
                        "FROM documents WHERE path = ?",
                        (previous_path,),
                    ).fetchone()
                    if old_row is not None:
                        _delete_document(conn, previous_path)
                        _upsert_document(
                            conn,
                            path=path_text,
                            name=str(name or path.name),
                            ext=str(ext or path.suffix.lower()),
                            size=int(old_row["size"] or 0),
                            mtime=float(old_row["mtime"] or 0.0),
                            extractor=str(old_row["extractor"] or ""),
                            text_content=str(old_row["text_content"] or ""),
                            error=str(old_row["error"] or ""),
                        )
                _BUILD_STATE["skipped"] += 1
                continue

            text_content, extractor_or_error = extract_text(path)
            if text_content:
                text_content = _redact_sensitive_text(text_content)
            error = ""
            extractor = extractor_or_error
            if not text_content:
                error = extractor_or_error
                extractor = ""
                if "unavailable" not in error and error not in {"empty", "unsupported extension"}:
                    _BUILD_STATE["errors"] += 1

            # Remove an old differently-cased identity before inserting.
            if previous is not None and previous[0] != path_text:
                _delete_document(conn, previous[0])

            _upsert_document(
                conn,
                path=path_text,
                name=str(name or path.name),
                ext=str(ext or path.suffix.lower()),
                size=int(size or 0),
                mtime=float(mtime or 0.0),
                extractor=extractor,
                text_content=text_content,
                error=error,
            )
            if text_content:
                _BUILD_STATE["indexed"] += 1

            if _BUILD_STATE["scanned"] % 50 == 0:
                conn.commit()

        # Remove stale records only when source enumeration was not capped.
        source_was_limited = len(source_rows) >= max(1, int(max_files))
        if seen_identities and not source_was_limited:
            stale_paths = [
                row[0]
                for identity, row in existing.items()
                if identity not in seen_identities
            ]
            for stale_path in stale_paths:
                _delete_document(conn, stale_path)

        conn.commit()
        total = int(
            conn.execute("SELECT COUNT(*) FROM documents WHERE text_content <> ''").fetchone()[0]
        )
        logger.info(
            "V16.3.7 content index complete | searchable=%s | scanned=%s | indexed_now=%s | skipped=%s | errors=%s",
            total, _BUILD_STATE["scanned"], _BUILD_STATE["indexed"],
            _BUILD_STATE["skipped"], _BUILD_STATE["errors"],
        )
        return (
            f"Content intelligence is ready with {total} searchable documents. "
            f"Scanned {_BUILD_STATE['scanned']} candidates in this pass."
        )
    except Exception as exc:
        _BUILD_STATE["last_error"] = str(exc)
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        logger.exception("Content index build failed")
        return "I could not build the content intelligence index."
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        _BUILD_STATE["running"] = False
        _BUILD_STATE["current_file"] = ""
        _BUILD_STATE["finished_at"] = time.time()
        _BUILD_LOCK.release()


def build_content_index_async(force: bool = False) -> str:
    global _BUILD_THREAD

    with _BUILD_START_LOCK:
        if _BUILD_STATE["running"]:
            return "Content index build is already running."
        if _BUILD_THREAD is not None and _BUILD_THREAD.is_alive():
            return "Content index build is already running."

        thread = threading.Thread(
            target=build_content_index,
            kwargs={"force": force},
            name="JarvisContentIndexer",
            daemon=True,
        )
        _BUILD_THREAD = thread
        try:
            thread.start()
        except Exception:
            _BUILD_THREAD = None
            logger.exception("Could not start content index thread")
            return "I could not start content intelligence indexing."

    return "Content intelligence indexing started in the background."


def content_index_status() -> str:
    if _BUILD_STATE["running"]:
        current = Path(str(_BUILD_STATE["current_file"] or "")).name or "files"
        return (
            f"Content index is building. Scanned {_BUILD_STATE['scanned']} files and "
            f"indexed {_BUILD_STATE['indexed']} changed documents so far. "
            f"Currently reading {current}."
        )

    if not DB_PATH.exists():
        return "Content intelligence has not been built yet. Say build content index."
    try:
        conn = _connect()
        searchable = int(
            conn.execute("SELECT COUNT(*) FROM documents WHERE text_content <> ''").fetchone()[0]
        )
        personal_count, project_count = _content_scope_counts(conn)
        failed = int(
            conn.execute("SELECT COUNT(*) FROM documents WHERE error <> ''").fetchone()[0]
        )
        total_records = int(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0])
        conn.close()
        if searchable <= 0 and total_records <= 0:
            return "Content intelligence is initialized but not built yet. Say build content index."
        parts = [
            f"Content intelligence is ready with {searchable} searchable documents",
            f"{personal_count} personal/non-project and {project_count} Jarvis-project",
        ]
        message = ". ".join(parts) + "."
        if failed:
            message += f" {failed} skipped or unreadable document records."
        message += " Default 'search my files' searches personal/non-project content only."
        return message
    except Exception:
        logger.exception("Could not read content index status")
        return "I could not read content intelligence status."


def get_content_stats() -> Dict[str, object]:
    if not DB_PATH.exists():
        return {
            "searchable": 0,
            "failed": 0,
            "last_indexed": 0.0,
            "running": bool(_BUILD_STATE["running"]),
            "fts5": False,
            "database": str(DB_PATH),
        }
    try:
        conn = _connect()
        searchable = int(
            conn.execute("SELECT COUNT(*) FROM documents WHERE text_content <> ''").fetchone()[0]
        )
        failed = int(conn.execute("SELECT COUNT(*) FROM documents WHERE error <> ''").fetchone()[0])
        latest = float(
            conn.execute("SELECT COALESCE(MAX(indexed_at), 0) FROM documents").fetchone()[0]
            or 0.0
        )
        fts = _fts_enabled(conn)
        conn.close()
    except Exception:
        searchable = failed = 0
        latest = 0.0
        fts = False
    return {
        "searchable": searchable,
        "failed": failed,
        "last_indexed": latest,
        "running": bool(_BUILD_STATE["running"]),
        "fts5": fts,
        "database": str(DB_PATH),
    }



def _normalized_path_text(path_text: str) -> str:
    try:
        return os.path.normcase(os.path.abspath(str(path_text or "")))
    except Exception:
        return os.path.normcase(str(path_text or ""))


def _is_project_path(path_text: str) -> bool:
    """True only for files inside the active Jarvis project tree."""
    try:
        candidate = _normalized_path_text(path_text)
        project = _normalized_path_text(str(PROJECT_ROOT))
        return candidate == project or candidate.startswith(project + os.sep)
    except Exception:
        return False


def _scope_sql(scope: str, alias: str = "") -> Tuple[str, List[str]]:
    """Return a conservative path filter for content-search scope.

    Default/personal searches exclude Jarvis's own source/log/runtime tree so
    test/example strings in commands.py or ai_router.py do not masquerade as
    the user's documents.  Project search is opt-in and searches only Jarvis.
    """
    scope = str(scope or "personal").strip().lower()
    prefix = f"{alias}." if alias else ""
    project = _normalized_path_text(str(PROJECT_ROOT)).rstrip("\\/") + os.sep
    project_like = project.replace("\\", "\\\\") + "%"
    # SQLite LIKE sees ordinary backslashes as ordinary characters; no ESCAPE
    # clause is needed. Keep the normalized path style used on this platform.
    project_like = project + "%"
    if scope in {"project", "jarvis", "code"}:
        return f" AND lower({prefix}path) LIKE lower(?)", [project_like]
    if scope in {"all", "everything"}:
        return "", []
    return f" AND lower({prefix}path) NOT LIKE lower(?)", [project_like]


def _content_scope_counts(conn: sqlite3.Connection) -> Tuple[int, int]:
    project = _normalized_path_text(str(PROJECT_ROOT)).rstrip("\\/") + os.sep + "%"
    project_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM documents WHERE text_content <> '' AND lower(path) LIKE lower(?)",
            (project,),
        ).fetchone()[0]
    )
    personal_count = int(
        conn.execute(
            "SELECT COUNT(*) FROM documents WHERE text_content <> '' AND lower(path) NOT LIKE lower(?)",
            (project,),
        ).fetchone()[0]
    )
    return personal_count, project_count


def _query_tokens(query: str) -> List[str]:
    stop = {
        "the", "a", "an", "my", "me", "about", "containing", "contains",
        "file", "files", "document", "documents", "pdf", "where", "which",
        "find", "search", "for", "in", "inside", "that", "has", "have",
    }
    tokens = [
        token for token in re.findall(r"[a-z0-9]+", str(query or "").lower())
        if len(token) >= 2 and token not in stop
    ]
    return tokens[:12]


def _snippet(text: str, tokens: Iterable[str], width: int = 180) -> str:
    compact = re.sub(r"\s+", " ", str(text or "")).strip()
    if not compact:
        return ""
    lower = compact.lower()
    positions = [lower.find(token.lower()) for token in tokens if token and token.lower() in lower]
    position = min(positions) if positions else 0
    start = max(0, position - width // 3)
    end = min(len(compact), start + width)
    piece = compact[start:end].strip()
    if start > 0:
        piece = "…" + piece
    if end < len(compact):
        piece += "…"
    return piece


def _normalize_extension_filter(extensions: Optional[Iterable[str]]) -> List[str]:
    if not extensions:
        return []
    normalized = []
    for value in extensions:
        ext = str(value or "").lower().strip()
        if not ext:
            continue
        if not ext.startswith("."):
            ext = "." + ext
        if ext in CONTENT_EXTENSIONS and ext not in normalized:
            normalized.append(ext)
    return normalized


def search_content(
    query: str,
    limit: int = 5,
    extensions: Optional[Iterable[str]] = None,
    scope: str = "personal",
) -> List[Dict[str, object]]:
    tokens = _query_tokens(query)
    if not tokens or not DB_PATH.exists():
        return []

    limit = max(1, min(int(limit), 10))
    ext_filter = _normalize_extension_filter(extensions)
    ext_placeholders = ",".join("?" for _ in ext_filter)

    try:
        conn = _connect()
        rows = []
        if _fts_enabled(conn):
            fts_query = " AND ".join(f'"{token}"' for token in tokens)
            ext_clause = (
                f" AND d.ext IN ({ext_placeholders})"
                if ext_filter else ""
            )
            scope_clause, scope_params = _scope_sql(scope, alias="d")
            try:
                rows = conn.execute(
                    f"""
                    SELECT d.path, d.name, d.ext, d.mtime, d.text_content,
                           bm25(documents_fts) AS rank
                    FROM documents_fts
                    JOIN documents d ON d.path = documents_fts.path
                    WHERE documents_fts MATCH ?{ext_clause}{scope_clause}
                    ORDER BY rank ASC
                    LIMIT ?
                    """,
                    (fts_query, *ext_filter, *scope_params, limit * 4),
                ).fetchall()
            except sqlite3.OperationalError:
                rows = []

        if not rows:
            where = " AND ".join("lower(text_content) LIKE ?" for _ in tokens)
            params = [f"%{token}%" for token in tokens]
            ext_clause = (
                f" AND ext IN ({ext_placeholders})"
                if ext_filter else ""
            )
            scope_clause, scope_params = _scope_sql(scope)
            rows = conn.execute(
                f"""
                SELECT path, name, ext, mtime, text_content, 0.0 AS rank
                FROM documents
                WHERE text_content <> '' AND {where}{ext_clause}{scope_clause}
                ORDER BY mtime DESC
                LIMIT ?
                """,
                (*params, *ext_filter, *scope_params, limit * 4),
            ).fetchall()
        conn.close()
    except Exception:
        logger.exception("Content search failed | query=%s", query)
        return []

    ranked = []
    query_lower = str(query or "").lower()
    for row in rows:
        text_content = str(row["text_content"] or "")
        lower = text_content.lower()
        hits = sum(lower.count(token) for token in tokens)
        token_coverage = sum(1 for token in tokens if token in lower) / max(1, len(tokens))
        ext = str(row["ext"] or "").lower()
        preferred = 12.0 if ext in PREFERRED_DOCUMENT_EXTENSIONS else 0.0
        name_bonus = 10.0 if any(token in str(row["name"]).lower() for token in tokens) else 0.0
        exact_phrase = 20.0 if query_lower.strip() and query_lower.strip() in lower else 0.0
        score = preferred + name_bonus + exact_phrase + token_coverage * 55.0 + min(20.0, hits * 2.0)
        ranked.append(
            {
                "path": row["path"],
                "name": row["name"],
                "ext": ext,
                "score": round(score, 2),
                "snippet": _snippet(text_content, tokens),
            }
        )

    ranked.sort(key=lambda item: (-float(item["score"]), len(str(item["path"]))))
    return ranked[:limit]


def format_content_search(
    query: str,
    limit: int = 5,
    extensions: Optional[Iterable[str]] = None,
    scope: str = "personal",
) -> str:
    def _clear_numbered_results() -> None:
        try:
            from .file_manager import clear_external_results
            clear_external_results()
        except Exception:
            pass

    if _BUILD_STATE["running"]:
        _clear_numbered_results()
        return (
            "Content index is still building. Wait until content index status "
            "says it is ready, then search again."
        )

    if not DB_PATH.exists():
        _clear_numbered_results()
        return "Content intelligence has not been built yet. Say build content index first."

    try:
        conn = _connect()
        searchable_count = int(
            conn.execute("SELECT COUNT(*) FROM documents WHERE text_content <> ''").fetchone()[0]
        )
        conn.close()
    except Exception:
        searchable_count = 0
    if searchable_count <= 0:
        _clear_numbered_results()
        return "Content intelligence has no searchable documents yet. Say build content index first."

    ext_filter = _normalize_extension_filter(extensions)
    results = search_content(query, limit=limit, extensions=ext_filter, scope=scope)
    if not results:
        _clear_numbered_results()
        kind = " " + "/".join(ext.lstrip(".").upper() for ext in ext_filter) if ext_filter else ""
        scope_label = "Jarvis project" if str(scope).lower() in {"project", "jarvis", "code"} else "personal/non-project"
        return f"I could not find indexed{kind} {scope_label} document content matching {query}."

    # Reuse the existing numbered-result context so the natural follow-up
    # "open result 1" opens a document found by content intelligence too.
    try:
        from .file_manager import remember_external_results
        remember_external_results(results)
    except Exception:
        logger.debug("Could not publish content results to file result context", exc_info=True)

    label = " content match" + ("es:" if len(results) != 1 else ":")
    if ext_filter:
        label = " " + "/".join(ext.lstrip(".").upper() for ext in ext_filter) + label
    scope_prefix = "Jarvis-project" if str(scope).lower() in {"project", "jarvis", "code"} else "personal"
    lines = [f"I found {len(results)} {scope_prefix}{label}"]
    for index, item in enumerate(results, start=1):
        lines.append(f"{index}. {item['name']} — {item['path']}")
        if item.get("snippet"):
            lines.append(f"   {item['snippet']}")
    return "\n".join(lines)
