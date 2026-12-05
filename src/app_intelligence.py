"""Jarvis V16.2 - application intelligence.

This module builds a local, persistent inventory of applications Jarvis can
reason about without hard-coding every program name.  It combines Windows
Start Apps, Start Menu/Desktop launchers, launchable items already present in
Jarvis's file index, and running-process observations.

The inventory is descriptive.  Only explicitly launchable candidates are
executed, and fuzzy matching itself never performs an action.
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
import subprocess
import threading
import time
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, Iterable, List, Optional

import psutil

from .config_loader import load_app_aliases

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
        "JARVIS_INTELLIGENCE_DB",
        str(DATA_DIR / "jarvis_intelligence.db"),
    )
)
FILE_INDEX_DB = Path(
    os.environ.get(
        "JARVIS_FILE_INDEX_DB",
        str(PROJECT_ROOT / "data" / "file_index.sqlite3"),
    )
)

_REFRESH_LOCK = threading.Lock()
_REFRESH_START_LOCK = threading.Lock()
_REFRESH_THREAD = None
_REFRESH_STATE = {
    "running": False,
    "last_started": 0.0,
    "last_finished": 0.0,
    "last_error": "",
    "count": 0,
}

APP_CACHE_TTL_SECONDS = 900
INVENTORY_BUILD_REVISION = 2
SOURCE_PRIORITY = {
    "start_apps": 100,
    "start_menu": 95,
    "desktop": 90,
    "app_paths": 88,
    "local_appdata": 86,
    "file_index_launcher": 80,
    "registry": 70,
    "process": 20,
}
LAUNCHABLE_EXTENSIONS = {".exe", ".lnk", ".url"}
REJECT_LAUNCH_WORDS = {
    "uninstall", "uninstaller", "setup", "installer", "updater", "update",
    "crashhandler", "redistributable", "benchmark", "repair", "remove",
}
PROCESS_DENYLIST = {
    "system", "registry", "idle", "smss", "csrss", "wininit", "services",
    "lsass", "svchost", "winlogon", "dwm", "fontdrvhost", "sihost",
    "taskhostw", "ctfmon", "explorer", "searchhost", "startmenuexperiencehost",
    "shellexperiencehost", "runtimebroker", "conhost", "audiodg",
}


def normalize_text(value: object) -> str:
    text = str(value or "").lower().strip()
    text = re.sub(r"\.(?:exe|lnk|url)$", "", text)
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def compact_text(value: object) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _connect() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS app_entities (
            entity_key TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            normalized_name TEXT NOT NULL,
            kind TEXT NOT NULL,
            app_id TEXT NOT NULL DEFAULT '',
            path TEXT NOT NULL DEFAULT '',
            source TEXT NOT NULL,
            aliases_json TEXT NOT NULL DEFAULT '[]',
            launchable INTEGER NOT NULL DEFAULT 0,
            updated_at REAL NOT NULL DEFAULT 0
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_entities_name ON app_entities(normalized_name)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_app_entities_source ON app_entities(source)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS intelligence_meta (
            meta_key TEXT PRIMARY KEY,
            meta_value TEXT NOT NULL DEFAULT ''
        )
        """
    )
    return conn


def _clean_display_name(name: object) -> str:
    text = str(name or "").strip()
    text = re.sub(r"\.(?:exe|lnk|url)$", "", text, flags=re.IGNORECASE)
    return text.strip()


def _generate_aliases(name: str) -> List[str]:
    normalized = normalize_text(name)
    if not normalized:
        return []

    aliases = {normalized}
    compact = compact_text(normalized)
    if len(compact) >= 3:
        aliases.add(compact)

    words = normalized.split()
    if len(words) >= 2:
        initials_all = "".join(word[0] for word in words if word)
        if len(initials_all) >= 2:
            aliases.add(initials_all)

        major_words = [word for word in words if len(word) > 1]
        if len(major_words) >= 2:
            initials_major = "".join(word[0] for word in major_words)
            if len(initials_major) >= 2:
                aliases.add(initials_major)

    for canonical, values in load_app_aliases().get("app_aliases", {}).items():
        if normalized == normalize_text(canonical) or normalized.startswith(normalize_text(canonical) + " "):
            aliases.update(normalize_text(alias) for alias in values)

    return sorted(alias for alias in aliases if alias)


def _entity_key(source: str, name: str, app_id: str = "", path: str = "") -> str:
    anchor = app_id or path or normalize_text(name)
    return f"{source}|{anchor}".lower()


def _make_entity(
    *,
    name: str,
    kind: str,
    source: str,
    app_id: str = "",
    path: str = "",
    launchable: bool = False,
) -> Optional[Dict[str, object]]:
    name = _clean_display_name(name)
    if not name:
        return None
    return {
        "entity_key": _entity_key(source, name, app_id, path),
        "name": name,
        "normalized_name": normalize_text(name),
        "kind": kind,
        "app_id": str(app_id or ""),
        "path": str(path or ""),
        "source": source,
        "aliases": _generate_aliases(name),
        "launchable": bool(launchable),
        "updated_at": time.time(),
    }


def _iter_start_apps() -> Iterable[Dict[str, object]]:
    if os.name != "nt":
        return []
    try:
        from .app_launcher import get_windows_apps
        rows = get_windows_apps(force_refresh=True)
    except Exception:
        logger.exception("V16 app intelligence could not read Get-StartApps")
        return []

    entities = []
    for row in rows or []:
        entity = _make_entity(
            name=str(row.get("name") or ""),
            kind="app",
            source="start_apps",
            app_id=str(row.get("app_id") or ""),
            launchable=True,
        )
        if entity:
            entities.append(entity)
    return entities


def _extract_display_icon_path(raw: object) -> str:
    text = str(raw or "").strip()
    if not text:
        return ""
    # Common registry format: "C:\\Path\\app.exe",0
    if text.startswith('"'):
        end = text.find('"', 1)
        candidate = text[1:end] if end > 1 else text.strip('"')
    else:
        candidate = text.split(',', 1)[0].strip()
    candidate = os.path.expandvars(candidate).strip().strip('"')
    return candidate


def _iter_registry_apps(max_items: int = 4000) -> Iterable[Dict[str, object]]:
    """Read installed-program display names from Windows uninstall registry.

    Registry entries improve awareness of traditional desktop software that may
    not appear in Get-StartApps.  An entry becomes launchable only when its
    DisplayIcon resolves to a real, non-installer executable.
    """
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:
        return []

    roots = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    )
    entities = []
    seen = set()

    for hive, base_path in roots:
        try:
            base = winreg.OpenKey(hive, base_path)
        except OSError:
            continue
        try:
            subkey_count = winreg.QueryInfoKey(base)[0]
            for index in range(subkey_count):
                if len(entities) >= max_items:
                    return entities
                try:
                    subkey_name = winreg.EnumKey(base, index)
                    with winreg.OpenKey(base, subkey_name) as key:
                        try:
                            display_name = str(winreg.QueryValueEx(key, "DisplayName")[0] or "").strip()
                        except OSError:
                            continue
                        if not display_name:
                            continue
                        try:
                            display_icon = winreg.QueryValueEx(key, "DisplayIcon")[0]
                        except OSError:
                            display_icon = ""
                except OSError:
                    continue

                normalized = normalize_text(display_name)
                if not normalized or normalized in seen:
                    continue
                seen.add(normalized)

                path_text = _extract_display_icon_path(display_icon)
                launchable = False
                if path_text:
                    try:
                        path = Path(path_text)
                        if (
                            path.suffix.lower() == ".exe"
                            and path.exists()
                            and not any(word in normalize_text(path.stem) for word in REJECT_LAUNCH_WORDS)
                        ):
                            launchable = True
                    except Exception:
                        path_text = ""

                entity = _make_entity(
                    name=display_name,
                    kind="installed_app",
                    source="registry",
                    path=path_text if launchable else "",
                    launchable=launchable,
                )
                if entity:
                    entities.append(entity)
        finally:
            try:
                winreg.CloseKey(base)
            except Exception:
                pass

    return entities


def _iter_app_paths_registry(max_items: int = 2000) -> Iterable[Dict[str, object]]:
    """Discover executable registrations from the Windows App Paths registry.

    App Paths is a useful source for traditional and per-user desktop programs
    that may not expose a Start-menu shortcut.  Only existing .exe targets are
    marked launchable.
    """
    if os.name != "nt":
        return []
    try:
        import winreg
    except Exception:
        return []

    roots = (
        (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\App Paths"),
        (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\App Paths"),
    )
    entities = []
    seen = set()
    for hive, base_path in roots:
        try:
            base = winreg.OpenKey(hive, base_path)
        except OSError:
            continue
        try:
            count = winreg.QueryInfoKey(base)[0]
            for index in range(count):
                if len(entities) >= max_items:
                    return entities
                try:
                    subkey_name = winreg.EnumKey(base, index)
                    with winreg.OpenKey(base, subkey_name) as key:
                        try:
                            raw_path = winreg.QueryValueEx(key, None)[0]
                        except OSError:
                            continue
                except OSError:
                    continue

                path_text = os.path.expandvars(str(raw_path or "")).strip().strip('"')
                if not path_text:
                    continue
                path = Path(path_text)
                try:
                    if path.suffix.lower() != ".exe" or not path.exists():
                        continue
                except Exception:
                    continue
                name = _clean_display_name(path.stem or subkey_name)
                normalized = normalize_text(name)
                if not normalized or normalized in seen:
                    continue
                if any(word in normalized for word in REJECT_LAUNCH_WORDS):
                    continue
                seen.add(normalized)
                entity = _make_entity(
                    name=name,
                    kind="executable",
                    source="app_paths",
                    path=str(path),
                    launchable=True,
                )
                if entity:
                    entities.append(entity)
        finally:
            try:
                winreg.CloseKey(base)
            except Exception:
                pass
    return entities


def _iter_per_user_local_apps(max_items: int = 1800) -> Iterable[Dict[str, object]]:
    """Conservatively discover per-user apps under LOCALAPPDATA.

    This specifically covers Squirrel/Electron-style installations (for
    example an app root containing ``app-<version>\\App.exe``) and the common
    ``LOCALAPPDATA\\Programs`` tree.  The scan is bounded and rejects updater,
    installer and helper executables so fuzzy matching never turns a random
    cache binary into a launch target.
    """
    if os.name != "nt":
        return []
    local_raw = os.environ.get("LOCALAPPDATA")
    if not local_raw:
        return []
    local = Path(local_raw)
    try:
        if not local.exists() or not local.is_dir():
            return []
    except Exception:
        return []

    skip_roots = {
        "microsoft", "packages", "temp", "temporary internet files",
        "crashdumps", "connecteddevicesplatform", "d3dscache", "fontcache",
        "history", "inetcache", "tiledata", "virtualstore", "comms",
        "placeholdertilelogo", "pub", "elevateddiagnostics",
    }
    reject_stems = {
        "update", "updater", "installer", "setup", "uninstall", "uninstaller",
        "squirrel", "crashpad_handler", "notification_helper", "helper",
    }

    entities = []
    seen_paths = set()

    def add_exe(exe: Path, descriptive_parent: str = ""):
        if len(entities) >= max_items:
            return
        try:
            if exe.suffix.lower() != ".exe" or not exe.exists() or not exe.is_file():
                return
        except Exception:
            return
        stem = _clean_display_name(exe.stem)
        normalized = normalize_text(stem)
        if not normalized or normalized in reject_stems:
            return
        if any(word in normalized for word in REJECT_LAUNCH_WORDS):
            return
        key = str(exe).lower()
        if key in seen_paths:
            return
        seen_paths.add(key)

        entity = _make_entity(
            name=stem,
            kind="executable",
            source="local_appdata",
            path=str(exe),
            launchable=True,
        )
        if not entity:
            return
        parent_alias = normalize_text(descriptive_parent)
        if parent_alias and len(parent_alias) >= 3:
            aliases = set(entity.get("aliases") or [])
            aliases.add(parent_alias)
            aliases.update(_generate_aliases(parent_alias))
            entity["aliases"] = sorted(aliases)
        entities.append(entity)

    # Common per-user installer location.  Bound traversal depth and volume.
    programs = local / "Programs"
    if programs.exists() and programs.is_dir():
        base_depth = len(programs.parts)
        visited = 0
        for current, dirnames, filenames in os.walk(str(programs), topdown=True):
            visited += 1
            if visited > 700 or len(entities) >= max_items:
                break
            current_path = Path(current)
            depth = len(current_path.parts) - base_depth
            if depth >= 3:
                dirnames[:] = []
            else:
                dirnames[:] = [d for d in dirnames if not d.startswith('.')]
            parent_label = current_path.name
            for filename in filenames:
                if filename.lower().endswith('.exe'):
                    add_exe(current_path / filename, parent_label)

    # Squirrel/Electron apps commonly live directly under LOCALAPPDATA with
    # versioned app-* subfolders.  Scan only roots that look app-specific.
    try:
        children = [p for p in local.iterdir() if p.is_dir()]
    except Exception:
        children = []
    for child in children[:350]:
        if len(entities) >= max_items:
            break
        root_name = normalize_text(child.name)
        if not root_name or root_name in skip_roots or child.name.startswith('.'):
            continue

        candidate_dirs = [child]
        try:
            for sub in child.iterdir():
                if not sub.is_dir():
                    continue
                sub_name = sub.name.lower()
                if sub_name.startswith("app-") or sub_name in {"current", "bin"}:
                    candidate_dirs.append(sub)
        except Exception:
            pass

        for candidate_dir in candidate_dirs[:25]:
            try:
                exes = list(candidate_dir.glob("*.exe"))[:80]
            except Exception:
                exes = []
            for exe in exes:
                exe_name = normalize_text(exe.stem)
                if not exe_name:
                    continue
                relation = (
                    exe_name == root_name
                    or exe_name in root_name
                    or root_name in exe_name
                    or SequenceMatcher(None, compact_text(exe_name), compact_text(root_name)).ratio()
                    >= float(load_app_aliases()["executable_match_min_similarity"])
                )
                if relation:
                    add_exe(exe, child.name)
    return entities


def _launcher_directories() -> List[Path]:
    candidates = []
    appdata = os.environ.get("APPDATA")
    programdata = os.environ.get("ProgramData")
    userprofile = os.environ.get("USERPROFILE")
    public = os.environ.get("PUBLIC")
    onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")

    if appdata:
        candidates.append(Path(appdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if programdata:
        candidates.append(Path(programdata) / "Microsoft" / "Windows" / "Start Menu" / "Programs")
    if userprofile:
        candidates.append(Path(userprofile) / "Desktop")
    if public:
        candidates.append(Path(public) / "Desktop")
    if onedrive:
        candidates.append(Path(onedrive) / "Desktop")

    unique = []
    seen = set()
    for path in candidates:
        key = str(path).lower()
        if key not in seen:
            seen.add(key)
            unique.append(path)
    return unique


def _iter_launcher_files(max_items: int = 5000) -> Iterable[Dict[str, object]]:
    entities = []
    seen = set()
    for root in _launcher_directories():
        if not root.exists() or not root.is_dir():
            continue
        try:
            iterator = root.rglob("*")
            for path in iterator:
                if len(entities) >= max_items:
                    return entities
                if not path.is_file() or path.suffix.lower() not in LAUNCHABLE_EXTENSIONS:
                    continue
                key = str(path).lower()
                if key in seen:
                    continue
                seen.add(key)
                lower_name = normalize_text(path.stem)
                if any(word in lower_name for word in REJECT_LAUNCH_WORDS):
                    continue
                entity = _make_entity(
                    name=path.stem,
                    kind="shortcut" if path.suffix.lower() in {".lnk", ".url"} else "executable",
                    source="start_menu" if "start menu" in key else "desktop",
                    path=str(path),
                    launchable=True,
                )
                if entity:
                    entities.append(entity)
        except Exception:
            logger.debug("Could not scan launcher directory: %s", root, exc_info=True)
    return entities


def _iter_file_index_launchers(max_items: int = 6000) -> Iterable[Dict[str, object]]:
    if not FILE_INDEX_DB.exists():
        return []
    entities = []
    try:
        conn = sqlite3.connect(str(FILE_INDEX_DB), timeout=5)
        rows = conn.execute(
            """
            SELECT path, name, ext_lower
            FROM files
            WHERE is_dir = 0
              AND ext_lower IN ('.exe', '.lnk', '.url')
            ORDER BY mtime DESC
            LIMIT ?
            """,
            (int(max_items),),
        ).fetchall()
        conn.close()
    except Exception:
        logger.exception("Could not read launchers from Jarvis file index")
        return []

    for path_text, name, ext in rows:
        path = Path(str(path_text or ""))
        if os.name == "nt":
            try:
                if not path.exists():
                    continue
            except Exception:
                continue
        path_parts = {part.lower() for part in path.parts}
        # Generic app opening must not discover installers/shortcuts from the
        # Downloads folder.  Desktop/Start Menu launchers are collected by a
        # separate, intentional source above; game/program launchers elsewhere
        # on local drives remain discoverable.
        if "downloads" in path_parts:
            continue
        clean_name = _clean_display_name(name or path.name)
        normalized = normalize_text(clean_name)
        if not normalized or any(word in normalized for word in REJECT_LAUNCH_WORDS):
            continue
        ext = str(ext or "").lower()
        entity = _make_entity(
            name=clean_name,
            kind="shortcut" if ext in {".lnk", ".url"} else "executable",
            source="file_index_launcher",
            path=str(path),
            launchable=True,
        )
        if entity:
            entities.append(entity)
    return entities


def _iter_running_processes(max_items: int = 1200) -> Iterable[Dict[str, object]]:
    entities = []
    seen = set()
    try:
        iterator = psutil.process_iter(["pid", "name", "exe"])
    except Exception:
        return []

    for proc in iterator:
        if len(entities) >= max_items:
            break
        try:
            name = str(proc.info.get("name") or "").strip()
            exe = str(proc.info.get("exe") or "").strip()
            clean = _clean_display_name(name)
            normalized = normalize_text(clean)
            if not normalized or normalized in PROCESS_DENYLIST:
                continue
            key = (normalized, exe.lower())
            if key in seen:
                continue
            seen.add(key)
            entity = _make_entity(
                name=clean,
                kind="running_process",
                source="process",
                path=exe,
                launchable=False,
            )
            if entity:
                entities.append(entity)
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
        except Exception:
            continue
    return entities


def refresh_app_inventory() -> str:
    """Refresh the persistent application inventory synchronously."""
    if not _REFRESH_LOCK.acquire(blocking=False):
        return "Application intelligence refresh is already running."

    _REFRESH_STATE.update(
        running=True,
        last_started=time.time(),
        last_error="",
    )

    conn = None
    try:
        collected: Dict[str, Dict[str, object]] = {}
        for source_rows in (
            _iter_start_apps(),
            _iter_registry_apps(),
            _iter_app_paths_registry(),
            _iter_launcher_files(),
            _iter_per_user_local_apps(),
            _iter_file_index_launchers(),
            _iter_running_processes(),
        ):
            for entity in source_rows or []:
                collected[str(entity["entity_key"])] = entity

        # Never replace a previously useful inventory with an empty snapshot
        # because one Windows discovery source had a transient failure.
        if not collected:
            _REFRESH_STATE.update(
                last_error="No application targets were discovered.",
            )
            return (
                "I could not refresh application intelligence because Windows "
                "returned no app targets. The previous inventory was kept."
            )

        rows = [
            (
                entity["entity_key"], entity["name"], entity["normalized_name"],
                entity["kind"], entity["app_id"], entity["path"], entity["source"],
                json.dumps(entity["aliases"], ensure_ascii=False),
                int(bool(entity["launchable"])), entity["updated_at"],
            )
            for entity in collected.values()
        ]

        conn = _connect()
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("DELETE FROM app_entities")
        conn.executemany(
            """
            INSERT OR REPLACE INTO app_entities
            (entity_key, name, normalized_name, kind, app_id, path, source,
             aliases_json, launchable, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.execute(
            "INSERT OR REPLACE INTO intelligence_meta(meta_key, meta_value) "
            "VALUES ('app_inventory_revision', ?)",
            (str(INVENTORY_BUILD_REVISION),),
        )
        count = int(conn.execute("SELECT COUNT(*) FROM app_entities").fetchone()[0])
        conn.commit()

        _REFRESH_STATE.update(
            last_finished=time.time(),
            count=count,
            last_error="",
        )
        logger.info("V16 application inventory refreshed | entities=%s", count)
        return f"Application intelligence is ready with {count} discovered app targets."

    except Exception as exc:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        _REFRESH_STATE.update(last_error=str(exc))
        logger.exception("V16 application inventory refresh failed")
        return "I could not refresh application intelligence. The previous inventory was kept."

    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
        _REFRESH_STATE["running"] = False
        _REFRESH_LOCK.release()


def refresh_app_inventory_async() -> str:
    global _REFRESH_THREAD

    with _REFRESH_START_LOCK:
        if _REFRESH_STATE["running"]:
            return "Application intelligence refresh is already running."
        if _REFRESH_THREAD is not None and _REFRESH_THREAD.is_alive():
            return "Application intelligence refresh is already running."

        thread = threading.Thread(
            target=refresh_app_inventory,
            name="JarvisAppIntelligence",
            daemon=True,
        )
        _REFRESH_THREAD = thread
        try:
            thread.start()
        except Exception:
            _REFRESH_THREAD = None
            logger.exception("Could not start application intelligence refresh thread")
            return "I could not start the application intelligence refresh."

    return "Application intelligence refresh started in the background."


def _inventory_revision() -> int:
    try:
        conn = _connect()
        row = conn.execute(
            "SELECT meta_value FROM intelligence_meta WHERE meta_key = 'app_inventory_revision'"
        ).fetchone()
        conn.close()
        return int(row[0]) if row else 0
    except Exception:
        return 0


def _inventory_needs_refresh() -> bool:
    try:
        conn = _connect()
        row = conn.execute(
            "SELECT COUNT(*), MAX(updated_at) FROM app_entities"
        ).fetchone()
        conn.close()
        count = int(row[0] or 0)
        latest = float(row[1] or 0.0)
        revision_stale = _inventory_revision() < INVENTORY_BUILD_REVISION
        return revision_stale or count == 0 or (time.time() - latest) > APP_CACHE_TTL_SECONDS
    except Exception:
        return True


def ensure_app_inventory(background: bool = True) -> None:
    if not _inventory_needs_refresh() or _REFRESH_STATE["running"]:
        return
    if background:
        refresh_app_inventory_async()
    else:
        refresh_app_inventory()


def _token_phrase_contains(container_tokens: List[str], needle_tokens: List[str]) -> bool:
    """Return True when needle_tokens occur contiguously inside container_tokens.

    This is deliberately token-aware.  V16.3's first fuzzy matcher treated very
    short generated initials such as ``rd`` (Recovery Drive) as ordinary
    substrings.  That made ``discord`` look like a strong match for unrelated
    apps.  Token-aware containment prevents that class of false positive.
    """
    if not container_tokens or not needle_tokens or len(needle_tokens) > len(container_tokens):
        return False
    width = len(needle_tokens)
    for index in range(len(container_tokens) - width + 1):
        if container_tokens[index:index + width] == needle_tokens:
            return True
    return False


def score_text_match(query: object, candidate: object) -> float:
    """Shared 0-100 fuzzy score used by app and unified target matching.

    Design goals:
    - exact/compact-exact matches stay strongest;
    - one-character STT mistakes remain recoverable;
    - short generated acronyms/initials are exact-only (no substring boost);
    - full token phrases beat generic parent/child substring matches;
    - weak character resemblance alone never receives an action-grade score.
    """
    q = normalize_text(query)
    value = normalize_text(candidate)
    scoring = load_app_aliases()["text_match_scoring"]
    if not q or not value:
        return 0.0

    q_compact = compact_text(q)
    value_compact = compact_text(value)
    if not q_compact or not value_compact:
        return 0.0

    if value == q:
        return float(scoring["exact_score"])
    if value_compact == q_compact:
        return float(scoring["compact_exact_score"])

    q_tokens = q.split()
    value_tokens = value.split()

    # Generated two/three-letter initials are useful when the user says the
    # exact acronym, but they must never become a substring/fuzzy shortcut.
    # Example fixed by this guard: discord -> Recovery Drive via alias "rd".
    short_alias = (
        len(value_tokens) == 1
        and len(value_compact) <= int(scoring["short_alias_max_chars"])
        and value_compact.isalnum()
    )
    if short_alias:
        return 0.0

    best = 0.0

    # Strong token-phrase containment.  Query "file explorer" should match
    # "Downloads File Explorer" more strongly than bare "explorer".
    if len(q_compact) >= int(scoring["phrase_min_chars"]) and _token_phrase_contains(value_tokens, q_tokens):
        best = max(best, float(scoring["phrase_containment_score"]))

    # Reverse containment is intentionally weaker: a generic candidate like
    # "explorer" should not tie a more specific "file explorer" title.
    if len(value_compact) >= int(scoring["phrase_min_chars"]) and _token_phrase_contains(q_tokens, value_tokens):
        best = max(best, float(scoring["reverse_containment_score"]))

    # Prefix relationships are useful for app editions/version suffixes, but
    # are below exact and full-phrase matches so they preserve a confidence gap.
    if len(q_compact) >= int(scoring["phrase_min_chars"]) and value.startswith(q + " "):
        best = max(best, float(scoring["prefix_score"]))
    if len(value_compact) >= int(scoring["phrase_min_chars"]) and q.startswith(value + " "):
        best = max(best, float(scoring["reverse_prefix_score"]))

    ratio = SequenceMatcher(None, q_compact, value_compact).ratio()

    # Single-token typo recovery (discrod -> discord) without letting short
    # aliases or loosely similar words cross the automatic-action threshold.
    if len(q_tokens) == 1 and len(value_tokens) == 1:
        if min(len(q_compact), len(value_compact)) >= int(scoring["single_token_min_chars"]):
            thresholds = scoring["single_token_typo_thresholds"]
            scores = scoring["single_token_typo_scores"]
            if ratio >= float(thresholds[0]):
                best = max(best, float(scores[0]))
            elif ratio >= float(thresholds[1]):
                best = max(best, float(scores[1]))
            elif ratio >= float(thresholds[2]):
                best = max(best, float(scores[2]))
            else:
                best = max(best, ratio * float(scoring["single_token_ratio_multiplier"]))
        return min(100.0, best)

    q_set = set(q_tokens)
    value_set = set(value_tokens)
    overlap = 0.0
    coverage = 0.0
    if q_set and value_set:
        overlap = len(q_set & value_set) / max(1, len(q_set | value_set))
        coverage = len(q_set & value_set) / max(1, len(q_set))

    weights = scoring["multi_token_weights"]
    fuzzy = (
        ratio * float(weights["ratio"])
        + overlap * float(weights["overlap"])
        + coverage * float(weights["coverage"])
    )
    if ratio >= float(scoring["multi_token_high_ratio_threshold"]):
        fuzzy = max(fuzzy, float(scoring["multi_token_high_ratio_score"]))
    elif (
        ratio >= float(scoring["multi_token_medium_ratio_threshold"])
        and coverage >= float(scoring["multi_token_coverage_threshold"])
    ):
        fuzzy = max(fuzzy, float(scoring["multi_token_medium_ratio_score"]))

    best = max(best, fuzzy)
    return min(100.0, best)


def _score_name(query: str, candidate_name: str, aliases: Iterable[str]) -> float:
    values = [candidate_name, *list(aliases)]
    return max((score_text_match(query, value) for value in values), default=0.0)

def search_apps(query: str, limit: int = 8, launchable_only: bool = False) -> List[Dict[str, object]]:
    query = normalize_text(query)
    if not query:
        return []

    # First use stays deterministic: if no inventory exists, build it now so
    # the current command can resolve.  Once data exists, stale refreshes are
    # background-only so an ordinary "open X" command is never blocked by a
    # periodic full app scan.
    try:
        status = get_app_inventory_status()
        revision_stale = _inventory_revision() < INVENTORY_BUILD_REVISION
        if int(status.get("count") or 0) <= 0 or revision_stale:
            refresh_app_inventory()
        elif _inventory_needs_refresh():
            refresh_app_inventory_async()
    except Exception:
        logger.debug("Could not preflight application inventory", exc_info=True)

    try:
        conn = _connect()
        sql = "SELECT * FROM app_entities"
        params = []
        if launchable_only:
            sql += " WHERE launchable = 1"
        rows = conn.execute(sql, params).fetchall()
        conn.close()
    except Exception:
        logger.exception("Could not search application intelligence")
        return []

    ranked = []
    source_bonus = {
        "start_apps": 2.5,
        "start_menu": 2.0,
        "desktop": 1.8,
        "app_paths": 1.7,
        "local_appdata": 1.6,
        "file_index_launcher": 1.0,
        "registry": 0.8,
        "process": 0.0,
    }

    for row in rows:
        try:
            aliases = json.loads(row["aliases_json"] or "[]")
        except Exception:
            aliases = []
        score = _score_name(query, row["name"], aliases)
        if score < float(load_app_aliases()["app_search_min_score"]):
            continue
        score = min(100.0, score + source_bonus.get(row["source"], 0.0))
        item = dict(row)
        item["aliases"] = aliases
        item["score"] = round(score, 2)
        item["confidence"] = round(score / 100.0, 3)
        item["launchable"] = bool(item.get("launchable"))
        ranked.append(item)

    ranked.sort(
        key=lambda item: (
            -float(item.get("score") or 0.0),
            0 if item.get("launchable") else 1,
            len(str(item.get("name") or "")),
        )
    )

    # Collapse the same visible application discovered through multiple
    # Windows sources.  Keep the best launchable representation and preserve
    # every contributing source for diagnostics.
    grouped = {}
    for item in ranked:
        key = normalize_text(item.get("name"))
        if not key:
            continue
        current = grouped.get(key)
        if current is None:
            clone = dict(item)
            clone["sources"] = [str(item.get("source") or "")]
            grouped[key] = clone
            continue
        sources = set(current.get("sources") or [])
        sources.add(str(item.get("source") or ""))
        current_rank = (
            1 if current.get("launchable") else 0,
            SOURCE_PRIORITY.get(str(current.get("source") or ""), 0),
            float(current.get("score") or 0.0),
        )
        new_rank = (
            1 if item.get("launchable") else 0,
            SOURCE_PRIORITY.get(str(item.get("source") or ""), 0),
            float(item.get("score") or 0.0),
        )
        if new_rank > current_rank:
            replacement = dict(item)
            replacement["sources"] = sorted(s for s in sources if s)
            grouped[key] = replacement
        else:
            current["sources"] = sorted(s for s in sources if s)
            current["score"] = max(float(current.get("score") or 0.0), float(item.get("score") or 0.0))
            current["confidence"] = round(float(current["score"]) / 100.0, 3)

    unique = list(grouped.values())
    unique = _merge_equivalent_search_results(unique)
    unique.sort(
        key=lambda item: (
            -float(item.get("score") or 0.0),
            0 if item.get("launchable") else 1,
            -SOURCE_PRIORITY.get(str(item.get("source") or ""), 0),
            len(str(item.get("name") or "")),
        )
    )
    return unique[: max(1, int(limit))]


def _canonical_alias_set(item: Dict[str, object]) -> set[str]:
    """Return meaningful aliases that can identify the same discovered app.

    Very short generated initials are deliberately excluded.  This helper is
    used only to collapse duplicate Windows discovery records for the current
    search; it never authorizes a launch by itself.
    """
    values = {normalize_text(item.get("name"))}
    for alias in item.get("aliases") or []:
        values.add(normalize_text(alias))
    return {
        value for value in values
        if value
        and len(compact_text(value)) >= int(load_app_aliases()["app_meaningful_alias_min_chars"])
    }


def _merge_equivalent_search_results(items: List[Dict[str, object]]) -> List[Dict[str, object]]:
    """Collapse query-equivalent app records discovered through different APIs.

    Example: ``chrome`` from App Paths and ``Google Chrome`` from Start Apps
    share the meaningful alias ``chrome``.  Treating them as two independent
    100% candidates creates a false ambiguity even though they describe the
    same application.  We merge only when BOTH records are already strong
    matches (>= 90) and share a meaningful alias, so this does not turn loose
    fuzzy resemblance into an identity claim.
    """
    merged: List[Dict[str, object]] = []

    for raw in items:
        item = dict(raw)
        item_aliases = _canonical_alias_set(item)
        placed = False

        for index, current in enumerate(merged):
            current_aliases = _canonical_alias_set(current)
            shared = item_aliases & current_aliases
            if not shared:
                continue
            if min(float(item.get("score") or 0.0), float(current.get("score") or 0.0)) < float(
                load_app_aliases()["app_dedupe_min_score"]
            ):
                continue

            current_name = normalize_text(current.get("name"))
            item_name = normalize_text(item.get("name"))
            # At least one shared alias must be a real display identity of one
            # record.  This avoids merging unrelated products that merely have
            # a broad generated alias in common.
            if not any(alias in {current_name, item_name} for alias in shared):
                continue

            sources = set(current.get("sources") or [])
            sources.add(str(current.get("source") or ""))
            sources.update(item.get("sources") or [])
            sources.add(str(item.get("source") or ""))

            current_rank = (
                1 if current.get("launchable") else 0,
                SOURCE_PRIORITY.get(str(current.get("source") or ""), 0),
                float(current.get("score") or 0.0),
            )
            item_rank = (
                1 if item.get("launchable") else 0,
                SOURCE_PRIORITY.get(str(item.get("source") or ""), 0),
                float(item.get("score") or 0.0),
            )

            if item_rank > current_rank:
                preferred = dict(item)
            else:
                preferred = dict(current)

            preferred["sources"] = sorted(source for source in sources if source)
            preferred["aliases"] = sorted(current_aliases | item_aliases)
            preferred["score"] = max(
                float(current.get("score") or 0.0),
                float(item.get("score") or 0.0),
            )
            preferred["confidence"] = round(float(preferred["score"]) / 100.0, 3)
            merged[index] = preferred
            placed = True
            break

        if not placed:
            merged.append(item)

    return merged


def launch_app_candidate(candidate: Dict[str, object]) -> Optional[str]:
    """Launch a previously resolved, explicitly launchable app candidate."""
    if not isinstance(candidate, dict) or not candidate.get("launchable"):
        return None

    name = str(candidate.get("name") or "Application").strip()
    source = str(candidate.get("source") or "")
    app_id = str(candidate.get("app_id") or "").strip()
    path_text = str(candidate.get("path") or "").strip()

    try:
        if source == "start_apps" and app_id:
            subprocess.Popen(["explorer.exe", f"shell:AppsFolder\\{app_id}"])
            logger.info("V16 launch request | start-app=%s | app_id=%s", name, app_id)
            return f"Launching {name}."

        if path_text:
            path = Path(path_text)
            if path.suffix.lower() not in LAUNCHABLE_EXTENSIONS:
                return None
            if not path.exists():
                return None
            normalized = normalize_text(path.stem)
            if any(word in normalized for word in REJECT_LAUNCH_WORDS):
                return None
            try:
                os.startfile(str(path))
            except AttributeError:
                subprocess.Popen([str(path)])
            logger.info("V16 launch request | path=%s", path)
            return f"Launching {name}."
    except Exception:
        logger.exception("Could not launch resolved app target: %s", name)
        return None

    return None


def get_app_inventory_status() -> Dict[str, object]:
    try:
        conn = _connect()
        count = int(conn.execute("SELECT COUNT(*) FROM app_entities").fetchone()[0])
        launchable = int(
            conn.execute("SELECT COUNT(*) FROM app_entities WHERE launchable = 1").fetchone()[0]
        )
        latest = float(
            conn.execute("SELECT COALESCE(MAX(updated_at), 0) FROM app_entities").fetchone()[0]
            or 0.0
        )
        conn.close()
    except Exception:
        count = 0
        launchable = 0
        latest = 0.0

    return {
        "count": count,
        "launchable": launchable,
        "running": bool(_REFRESH_STATE["running"]),
        "last_refresh": latest,
        "database": str(DB_PATH),
    }


def list_known_apps(limit: int = 20) -> str:
    ensure_app_inventory(background=False)
    try:
        conn = _connect()
        rows = conn.execute(
            """
            SELECT name, source, launchable, app_id, path
            FROM app_entities
            ORDER BY launchable DESC, name COLLATE NOCASE ASC
            """
        ).fetchall()
        conn.close()
    except Exception:
        return "I could not read the application inventory."

    if not rows:
        return "Application intelligence has no discovered apps yet."

    grouped = {}
    for row in rows:
        key = normalize_text(row["name"])
        if not key:
            continue
        item = {
            "name": row["name"],
            "source": row["source"],
            "launchable": bool(row["launchable"]),
            "app_id": row["app_id"],
            "path": row["path"],
            "sources": {row["source"]},
        }
        current = grouped.get(key)
        if current is None:
            grouped[key] = item
            continue
        current["sources"].add(row["source"])
        current_rank = (
            1 if current["launchable"] else 0,
            SOURCE_PRIORITY.get(current["source"], 0),
        )
        item_rank = (
            1 if item["launchable"] else 0,
            SOURCE_PRIORITY.get(item["source"], 0),
        )
        if item_rank > current_rank:
            item["sources"] = set(current["sources"])
            grouped[key] = item

    items = sorted(
        grouped.values(),
        key=lambda item: (
            0 if item["launchable"] else 1,
            normalize_text(item["name"]),
        ),
    )[: max(1, min(int(limit), 50))]

    lines = [f"Application intelligence knows {len(items)} shown apps:"]
    for index, item in enumerate(items, start=1):
        suffix = "launchable" if item["launchable"] else "observed"
        sources = "+".join(sorted(s for s in item["sources"] if s))
        lines.append(f"{index}. {item['name']} — {suffix} — {sources}")
    return "\n".join(lines)


def format_app_inventory_status() -> str:
    status = get_app_inventory_status()
    if status["running"]:
        return (
            f"Application intelligence is refreshing. It currently has {status['count']} "
            f"app entities, including {status['launchable']} launchable targets."
        )
    if status["count"] <= 0:
        return "Application intelligence has not discovered apps yet. Say refresh application intelligence."
    return (
        f"Application intelligence is ready with {status['count']} app entities, "
        f"including {status['launchable']} launchable targets."
    )
