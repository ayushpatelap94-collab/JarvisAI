"""Jarvis V16.1 - unified target resolver with fuzzy matching.

Safe scope: target discovery for non-destructive open/focus/window actions.
Fuzzy matching never authorizes delete, quarantine, shutdown, close-app, or
other destructive/sensitive actions.
"""

from __future__ import annotations

import os
import re
import subprocess
from difflib import SequenceMatcher
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

import psutil

from .config_loader import (
    PROJECT_ROOT,
    get_numbered_selection_config,
    get_window_switch_single_match_threshold,
    load_app_aliases,
)
from .action_memory import GLOBAL_ACTION_MEMORY
from .security_guard import is_protected_path

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)

from .app_intelligence import (
    compact_text,
    launch_app_candidate,
    normalize_text,
    search_apps,
    score_text_match,
    get_app_inventory_status,
)
from .file_manager import (
    find_and_open,
    find_items,
    find_launchable_targets,
    _special_path,
)
from .app_launcher import open_app
from .window_control import (
    focus_window,
    maximize_window,
    minimize_window,
    restore_window,
    get_visible_windows,
    focus_window_handle,
    maximize_window_handle,
    minimize_window_handle,
    restore_window_handle,
    get_foreground_window_handle,
)

def _similarity(query: str, values: Iterable[str]) -> float:
    """Use the same conservative fuzzy scorer as application intelligence."""
    return max((score_text_match(query, raw) for raw in values), default=0.0)


def _configured_score(key: str) -> float:
    return float(load_app_aliases()[key]) * 100.0


def _phonetic_code(value: str) -> str:
    letters = normalize_text(value).replace(" ", "")
    if not letters:
        return ""
    groups = load_app_aliases()["phonetic_groups"]
    codes = {letter: str(code) for code, members in groups.items() for letter in members}
    first = letters[0].upper()
    result = [first]
    previous = codes.get(first.lower(), "")
    for letter in letters[1:]:
        code = codes.get(letter, "")
        if code and code != previous:
            result.append(code)
        previous = code
    return "".join(result[:4]).ljust(4, "0")


def _file_version_metadata(executable_path: str) -> List[str]:
    if not executable_path:
        return []
    try:
        import win32api

        translations = win32api.GetFileVersionInfo(executable_path, r"\VarFileInfo\Translation")
        values = []
        for language, codepage in translations or []:
            for field in load_app_aliases()["metadata_fields"]:
                resource = rf"\StringFileInfo\{language:04x}{codepage:04x}\{field}"
                value = win32api.GetFileVersionInfo(executable_path, resource)
                if value:
                    values.append(str(value))
        return values
    except Exception:
        logger.debug("Executable version metadata unavailable for %s", executable_path, exc_info=True)
        return []


def _window_identity_values(window: Dict[str, object]) -> List[str]:
    values = [
        str(window.get(key) or "")
        for key in ("title", "exe", "process", "class_name", "ProductName", "FileDescription")
    ]
    executable_path = str(window.get("exe_path") or "")
    pid = int(window.get("pid") or 0)
    if pid:
        try:
            process = psutil.Process(pid)
            executable_path = executable_path or process.exe()
            values.append(process.name())
        except (psutil.NoSuchProcess, psutil.AccessDenied, OSError):
            pass
    if executable_path:
        values.append(Path(executable_path).name)
        values.extend(_file_version_metadata(executable_path))

    identities = {normalize_text(value) for value in values if value}
    for canonical, aliases in load_app_aliases().get("app_aliases", {}).items():
        configured_names = [str(canonical), *(str(alias) for alias in aliases)]
        if any(normalize_text(name) in identities for name in configured_names):
            values.extend(configured_names)
    return [value for value in values if value]


def _window_match_score(query: str, aliases: Iterable[str]) -> float:
    score = _similarity(query, aliases)
    if _phonetic_code(query):
        query_code = _phonetic_code(query)
        if any(query_code == _phonetic_code(alias) for alias in aliases):
            score = max(score, _configured_score("phonetic_match_score"))
    return score


def _clean_query_for_type(query: str, expected_type: str) -> str:
    """Strip only explicit trailing type words that cannot be target identity.

    Do not globally remove words such as ``file`` because ``File Explorer`` is
    a real application/window name.  This narrow cleanup is applied only when
    the caller has already declared the expected target type.
    """
    q = normalize_text(query)
    expected_type = normalize_text(expected_type)
    if expected_type == "window":
        config = load_app_aliases()
        for prefix in sorted(config["window_command_prefixes"], key=len, reverse=True):
            prefix = normalize_text(prefix)
            if q == prefix:
                return ""
            if q.startswith(prefix + " "):
                q = q[len(prefix):].strip()
                break
        ignored = {normalize_text(term) for term in config["ignored_query_terms"]}
        q = " ".join(token for token in q.split() if token not in ignored).strip()
    suffixes = tuple(
        f" {normalize_text(suffix)}"
        for suffix in load_app_aliases()["target_type_suffix_aliases"].get(expected_type, [])
    )
    for suffix in suffixes:
        if q.endswith(suffix) and len(q) > len(suffix):
            q = q[:-len(suffix)].strip()
            break
    return q or normalize_text(query)

def _window_candidates(query: str) -> List[Dict[str, object]]:
    if os.name != "nt":
        return []
    try:
        windows = list(get_visible_windows() or [])
    except Exception:
        windows = []

    config = load_app_aliases()
    ignored_titles = [re.compile(pattern) for pattern in config["ignored_window_title_patterns"]]
    ignored_processes = [re.compile(pattern) for pattern in config["ignored_process_patterns"]]
    explorer_classes = {normalize_text(value) for value in config["file_explorer_classes"]}
    explorer_suffix = re.compile(config["file_explorer_title_suffix_pattern"], re.IGNORECASE)
    results = []
    seen = set()
    for window in windows:
        title = str(window.get("title") or "").strip()
        identity = _window_identity_values(window)
        pid = int(window.get("pid") or 0)
        hwnd = int(window.get("hwnd") or 0)
        if not title or hwnd <= 0:
            continue
        if any(pattern.search(title) for pattern in ignored_titles):
            continue
        if any(pattern.search(str(window.get("exe") or "")) for pattern in ignored_processes):
            continue
        normalized_title = normalize_text(title)

        aliases = [*identity, normalized_title]
        class_name = normalize_text(window.get("class_name") or "")
        is_file_explorer = class_name in explorer_classes
        if is_file_explorer:
            for name, app_aliases in config["app_aliases"].items():
                if normalize_text(name) == normalize_text(config["file_explorer_canonical_name"]):
                    aliases.extend([name, *app_aliases])
        if is_file_explorer or explorer_suffix.search(normalized_title):
            folder_label = explorer_suffix.sub("", normalized_title).strip()
            if folder_label and folder_label != normalized_title:
                aliases.extend([folder_label, compact_text(folder_label)])
        title_score = _window_match_score(query, [title, normalized_title])
        score = _window_match_score(query, aliases)
        if score < _configured_score("minimum_window_candidate_score"):
            continue
        key = (hwnd, title.lower())
        if key in seen:
            continue
        seen.add(key)
        results.append(
            {
                "type": "window",
                "name": title,
                "path": "",
                "source": "window_control",
                "score": round(score, 2),
                "confidence": round(score / 100.0, 3),
                "payload": {
                    "hwnd": hwnd,
                    "pid": pid,
                    "title": title,
                    "exe": str(window.get("exe") or ""),
                    "exe_path": str(window.get("exe_path") or ""),
                    "identity": identity,
                    "app_identity": [
                        normalize_text(value)
                        for value in identity
                        if normalize_text(value) != normalized_title
                    ],
                    "title_match_score": title_score,
                },
            }
        )
    return results


def _file_candidates(
    query: str,
    kind: str = "any",
    *,
    include_launchable_files: bool = False,
) -> List[Dict[str, object]]:
    results = []
    blocked_generic_exts = {".exe", ".msi", ".lnk", ".url", ".bat", ".cmd", ".ps1", ".scr", ".com"}
    for item in find_items(query, kind=kind, limit=8, remember=False):
        path_text = str(item.get("path") or "")
        if is_protected_path(path_text):
            continue
        name = str(item.get("name") or Path(path_text).name)
        is_dir = bool(item.get("is_dir"))
        type_name = "folder" if is_dir else "file"
        if (
            not is_dir
            and not include_launchable_files
            and Path(path_text).suffix.lower() in blocked_generic_exts
        ):
            continue
        # Re-score on a common 0-100 scale.  Ordinary name resolution must not
        # compare against the full path: every child of <project_root> contains
        # the word "jarvis", which previously made src/data look like 97%
        # matches for "open jarvis folder".  Full paths participate only when
        # the user actually speaks/types a path-like query.
        aliases = [name, Path(name).stem]
        try:
            candidate_path = Path(path_text)
            for alias, configured_path in load_app_aliases()["special_folder_aliases"].items():
                expanded_path = str(configured_path).replace("${PROJECT_ROOT}", str(PROJECT_ROOT))
                if os.path.normcase(str(candidate_path)) == os.path.normcase(expanded_path):
                    aliases.append(alias)
        except Exception:
            pass
        if re.search(r"(?:[a-zA-Z]:[\\/]|[\\/])", str(query)):
            aliases.append(path_text)
        score = _similarity(query, aliases)
        if score < _configured_score("minimum_file_candidate_score"):
            continue
        results.append(
            {
                "type": type_name,
                "name": name,
                "path": path_text,
                "source": "file_index",
                "score": round(score, 2),
                "confidence": round(score / 100.0, 3),
                "payload": dict(item),
            }
        )
    return results


def _special_folder_candidates(query: str) -> List[Dict[str, object]]:
    aliases = load_app_aliases()["special_folder_aliases"]
    threshold = _configured_score("minimum_special_folder_score")
    ranked = []
    for alias in aliases:
        score = _similarity(query, [alias])
        if score < threshold:
            continue
        try:
            path = _special_path(alias)
        except Exception:
            path = None
        if path is None:
            continue
        try:
            if not path.exists() or not path.is_dir():
                continue
        except Exception:
            continue
        ranked.append(
            {
                "type": "folder",
                "name": path.name or str(path),
                "path": str(path),
                "source": "known_folder",
                "score": round(score, 2),
                "confidence": round(score / 100.0, 3),
                "payload": {"path": str(path), "alias": alias},
            }
        )
    ranked.sort(key=lambda item: -float(item.get("score") or 0.0))
    return ranked[:3]


def _app_candidates(query: str, launchable_only: bool = True) -> List[Dict[str, object]]:
    results = []
    for item in search_apps(query, limit=10, launchable_only=launchable_only):
        results.append(
            {
                "type": "app",
                "name": str(item.get("name") or "Application"),
                "path": str(item.get("path") or ""),
                "source": str(item.get("source") or "app_intelligence"),
                "score": float(item.get("score") or 0.0),
                "confidence": float(item.get("confidence") or 0.0),
                "payload": dict(item),
            }
        )
    return results


def _indexed_launchable_candidates(query: str) -> List[Dict[str, object]]:
    """Expose V15.4's generic safe launcher discovery as V16 app candidates.

    This is an on-demand fallback only when ordinary Windows application
    intelligence has no strong app match.  The underlying helper keeps its
    legacy ambiguity guard and refuses very short queries.
    """
    try:
        rows = list(find_launchable_targets(query, limit=3, safe_only=True) or [])
    except Exception:
        logger.debug("V16 indexed launchable discovery failed", exc_info=True)
        rows = []

    results: List[Dict[str, object]] = []
    for item in rows:
        path_text = str(item.get("path") or "")
        if not path_text:
            continue
        launch_score = int(item.get("launch_score") or 0)
        if launch_score < float(load_app_aliases()["indexed_launcher_min_score"]):
            continue
        # Preserve room above this generic fallback for exact Windows app
        # identities while still allowing a strong indexed launcher to beat a
        # similarly named container folder.
        score = min(
            _configured_score("indexed_launcher_max_score"),
            max(0.0, launch_score / float(load_app_aliases()["indexed_launcher_score_scale"])),
        )
        path = Path(path_text)
        display = path.stem or path.name or str(path)
        payload = dict(item)
        payload.update(
            {
                "name": display,
                "path": path_text,
                "source": "file_index_launcher",
                "launchable": True,
                "kind": "shortcut" if path.suffix.lower() in {".lnk", ".url"} else "executable",
            }
        )
        results.append(
            {
                "type": "app",
                "name": display,
                "path": path_text,
                "source": "file_index_launcher",
                "score": round(score, 2),
                "confidence": round(score / 100.0, 3),
                "payload": payload,
            }
        )
    return results


def _is_same_or_child_path(child_text: str, parent_text: str) -> bool:
    try:
        child = Path(child_text).resolve(strict=False)
        parent = Path(parent_text).resolve(strict=False)
        return child == parent or parent in child.parents
    except Exception:
        child = str(child_text or "").lower().rstrip("\\/")
        parent = str(parent_text or "").lower().rstrip("\\/")
        return bool(child and parent and (child == parent or child.startswith(parent + os.sep.lower())))


def _suppress_container_folders(
    candidates: List[Dict[str, object]],
    expected_type: str,
    action: str,
) -> List[Dict[str, object]]:
    """Prefer a safely resolved launcher over the folder that merely contains it.

    For a generic request such as ``open gta``, a strongly matched executable
    inside ``GTA V`` is the actionable target; returning/opening the container
    folder is misleading.  Explicit ``... folder`` requests are untouched.
    """
    if normalize_text(expected_type) != "any" or normalize_text(action) != "open":
        return candidates

    launchers = [
        item for item in candidates
        if item.get("type") == "app"
        and item.get("source") == "file_index_launcher"
        and float(item.get("score") or 0.0) >= _configured_score("automatic_resolution_threshold")
    ]
    if not launchers:
        return candidates

    kept: List[Dict[str, object]] = []
    for item in candidates:
        if item.get("type") != "folder":
            kept.append(item)
            continue
        folder_path = str(item.get("path") or "")
        folder_score = float(item.get("score") or 0.0)
        suppress = any(
            _is_same_or_child_path(str(app.get("path") or ""), folder_path)
            and float(app.get("score") or 0.0)
            >= folder_score - float(load_app_aliases()["container_suppression_margin"])
            for app in launchers
        )
        if not suppress:
            kept.append(item)
    return kept


def _type_bias(candidate_type: str, expected_type: str, action: str) -> float:
    """Apply only safety penalties, not confidence-inflating bonuses.

    V16.3 added +8/+9 bonuses and then capped at 100.  That could turn a 90%
    prefix match into the same 100% score as an exact target, erasing the gap
    needed by ambiguity protection.  Candidate generation already knows the
    requested type, so positive bonuses are unnecessary.
    """
    candidate_type = normalize_text(candidate_type)
    expected_type = normalize_text(expected_type) or "any"
    action = normalize_text(action)

    if expected_type in {"file", "folder", "app", "window"}:
        return (
            0.0
            if candidate_type == expected_type
            else -float(load_app_aliases()["type_mismatch_penalty"])
        )

    if action in load_app_aliases()["window_actions"]:
        return (
            0.0
            if candidate_type == "window"
            else -float(load_app_aliases()["type_mismatch_penalty"])
        )

    # Generic open keeps the raw match confidence.  Stable sorting below may
    # prefer an already-open window without pretending the textual match was
    # stronger than it really was.
    return 0.0

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _canonical_file_key(path_text: str) -> Optional[str]:
    """NTFS hardware identity (st_dev + st_ino) with normcase(realpath) fallback.
    Returns None if the path no longer exists on disk (drops stale SQLite index rows).
    """
    if not path_text or is_protected_path(path_text):
        return None
    try:
        p = os.path.abspath(os.path.expanduser(str(path_text)))
        if not os.path.exists(p):
            return None
        try:
            st = os.stat(p)
            if getattr(st, "st_ino", 0):
                return f"ino:{st.st_dev}:{st.st_ino}"
        except OSError:
            pass
        return "path:" + os.path.normcase(os.path.realpath(p))
    except Exception:
        return None


def _active_context_roots() -> List[Path]:
    """Return active context directories: direct children of open Explorer windows + PROJECT_ROOT + cwd."""
    roots: List[Path] = []
    for base in (PROJECT_ROOT, Path.cwd()):
        try:
            resolved = base.resolve()
            if resolved.parent != resolved and resolved not in roots:
                roots.append(resolved)
        except Exception:
            pass

    # Check open File Explorer window titles to know what folder the user is looking at on screen!
    try:
        config = load_app_aliases()
        explorer_classes = {normalize_text(value) for value in config["file_explorer_classes"]}
        explorer_suffix = re.compile(config["file_explorer_title_suffix_pattern"], re.IGNORECASE)
        for w in (get_visible_windows() or []):
            cls = normalize_text(w.get("class_name") or "")
            title = str(w.get("title") or "").strip()
            if cls in explorer_classes or explorer_suffix.search(title):
                folder_label = explorer_suffix.sub("", title).strip()
                if not folder_label:
                    continue
                # Check if folder_label matches PROJECT_ROOT or a subfolder inside PROJECT_ROOT
                root_aliases = {
                    normalize_text(alias)
                    for alias, configured_path in config["special_folder_aliases"].items()
                    if os.path.normcase(
                        str(configured_path).replace("${PROJECT_ROOT}", str(PROJECT_ROOT))
                    ) == os.path.normcase(str(PROJECT_ROOT))
                }
                if normalize_text(folder_label) in root_aliases and PROJECT_ROOT not in roots:
                    roots.insert(0, PROJECT_ROOT)
                else:
                    sub = PROJECT_ROOT / folder_label
                    if sub.exists() and sub.is_dir() and sub.resolve() not in roots:
                        roots.insert(0, sub.resolve())
    except Exception:
        pass
    return roots


def _direct_context_candidates(query: str, expected_type: str) -> List[Dict[str, object]]:
    """Directly scan the active Explorer window folder and PROJECT_ROOT for instant common-sense matches."""
    results: List[Dict[str, object]] = []
    for root_idx, root in enumerate(_active_context_roots()):
        try:
            for child in root.iterdir():
                is_dir = child.is_dir()
                if is_protected_path(child):
                    continue
                type_name = "folder" if is_dir else "file"
                if expected_type in {"file", "folder"} and type_name != expected_type:
                    continue
                aliases = [child.name, child.stem, compact_text(child.name)]
                score = _similarity(query, aliases)
                if score < _configured_score("minimum_direct_context_score"):
                    continue
                results.append(
                    {
                        "type": type_name,
                        "name": child.name,
                        "path": str(child),
                        "source": "active_workspace",
                        "score": round(score, 2),
                        "confidence": round(score / 100.0, 3),
                        "local_rank": 0 if root_idx == 0 else 1,
                        "payload": {"path": str(child), "name": child.name, "is_dir": is_dir},
                    }
                )
        except Exception:
            continue
    return results


def _context_locality_tuple(item: Dict[str, object], query: str) -> Tuple[int, int, int]:
    """Return (locality_tier, depth, path_len) for sorting. Lower is better."""
    if item.get("type") not in {"file", "folder"}:
        return (2, 99, 999)
    path_text = str(item.get("path") or "")
    if not path_text:
        return (3, 99, 999)
    try:
        p = Path(path_text).resolve()
        p_norm = os.path.normcase(str(p))
        for idx, root in enumerate(_active_context_roots()):
            r_norm = os.path.normcase(str(root))
            if p_norm.startswith(r_norm + os.sep):
                rel_parts = p.relative_to(root).parts
                depth = len(rel_parts)
                # Tier 0: direct child (depth 1) of active window/workspace!
                if depth == 1:
                    return (0 if idx == 0 else 1, depth, len(p_norm))
                if depth <= 3:
                    return (1, depth, len(p_norm))
    except Exception:
        pass
    return (2, 99, len(path_text))


def _dedupe_candidates(candidates: List[Dict[str, object]]) -> List[Dict[str, object]]:
    """Collapse duplicate physical paths (NTFS File-ID + normcase) and drop missing files."""
    unique: List[Dict[str, object]] = []
    seen_index: Dict[object, int] = {}
    for item in candidates:
        candidate_type = str(item.get("type") or "")
        if candidate_type == "app":
            key = ("app", normalize_text(item.get("name")))
        elif candidate_type in {"file", "folder"}:
            canon = _canonical_file_key(str(item.get("path") or ""))
            if canon is None:
                continue  # Drop stale/deleted index entry!
            key = (candidate_type, canon)
        else:
            payload = item.get("payload") or {}
            key = ("window", int(payload.get("pid") or 0), str(item.get("name") or "").lower())

        if key in seen_index:
            existing = unique[seen_index[key]]
            if float(item.get("score") or 0.0) > float(existing.get("score") or 0.0):
                unique[seen_index[key]] = item
            continue
        seen_index[key] = len(unique)
        unique.append(item)
    return unique


def resolve_target(
    query: str,
    *,
    expected_type: str = "any",
    action: str = "open",
    limit: int = 6,
) -> Dict[str, object]:
    requested_action = normalize_text(action) or "open"
    GLOBAL_ACTION_MEMORY.clear_disambiguation()
    query = str(query or "").strip()
    expected_type = normalize_text(expected_type) or "any"
    action = requested_action
    query = _clean_query_for_type(query, expected_type)
    if not query:
        return {"status": "none", "query": query, "candidates": []}

    candidates: List[Dict[str, object]] = []

    window_action_aliases = load_app_aliases()["window_action_aliases"]
    action = next(
        (
            canonical
            for canonical, aliases in window_action_aliases.items()
            if action == canonical or action in {normalize_text(alias) for alias in aliases}
        ),
        action,
    )
    if expected_type in {"any", "window", "app"} or action in load_app_aliases()["window_actions"]:
        candidates.extend(_window_candidates(query))

    if expected_type in {"any", "app"} and action == "open":
        app_candidates = _app_candidates(query, launchable_only=True)
        candidates.extend(app_candidates)
        # Use indexed executable/shortcut discovery only when Windows app
        # intelligence does not already have a strong identity for the target.
        if not any(
            float(item.get("score") or 0.0)
            >= _configured_score("automatic_resolution_threshold")
            for item in app_candidates
        ):
            candidates.extend(_indexed_launchable_candidates(query))

    if expected_type in {"any", "file", "folder"} and action == "open":
        if expected_type in {"any", "folder"}:
            candidates.extend(_special_folder_candidates(query))
        file_kind = expected_type if expected_type in {"file", "folder"} else "any"
        candidates.extend(_direct_context_candidates(query, file_kind))
        candidates.extend(
            _file_candidates(
                query,
                kind=file_kind,
                include_launchable_files=(expected_type == "file"),
            )
        )

    for item in candidates:
        adjusted = float(item.get("score") or 0.0) + _type_bias(
            str(item.get("type") or ""), expected_type, action
        )
        item["base_score"] = float(item.get("score") or 0.0)
        item["score"] = round(max(0.0, min(100.0, adjusted)), 2)
        item["confidence"] = round(float(item["score"]) / 100.0, 3)

    candidates = [
        item
        for item in candidates
        if float(item.get("score") or 0.0)
        >= _configured_score("minimum_resolver_candidate_score")
    ]
    candidates = _suppress_container_folders(candidates, expected_type, action)
    # Deduplicate physical paths BEFORE ranking and disambiguation!
    candidates = _dedupe_candidates(candidates)
    for item in candidates:
        item["_ctx_tuple"] = _context_locality_tuple(item, query)

    config = load_app_aliases()
    window_switch_aliases = {
        normalize_text(alias)
        for canonical in config["window_switch_actions"]
        for alias in (canonical, *config["window_action_aliases"].get(canonical, []))
    }
    is_switch_request = requested_action in window_switch_aliases
    foreground_hwnd = get_foreground_window_handle() if is_switch_request else 0
    title_match_threshold = _configured_score("fuzzy_match_threshold")
    title_bonus = float(config["window_title_tie_break_bonus"])
    active_penalty = float(config["window_switch_active_tie_break_penalty"])
    tie_tolerance = float(config["window_switch_tie_score_tolerance"])

    def _same_app(left, right):
        left_payload = left.get("payload") or {}
        right_payload = right.get("payload") or {}
        left_identity = set(left_payload.get("app_identity") or [])
        right_identity = set(right_payload.get("app_identity") or [])
        return bool(left_identity and right_identity and left_identity.intersection(right_identity))

    for item in candidates:
        payload = item.get("payload") or {}
        title_score = float(payload.get("title_match_score") or 0.0)
        bonus = title_bonus if title_score >= title_match_threshold else 0.0
        penalty = 0.0
        hwnd = int(payload.get("hwnd") or 0)
        if is_switch_request and foreground_hwnd and hwnd == foreground_hwnd:
            has_tied_alternative = any(
                other is not item
                and other.get("type") == "window"
                and _same_app(item, other)
                and abs(
                    float(item.get("score") or 0.0)
                    - float(other.get("score") or 0.0)
                ) <= tie_tolerance
                for other in candidates
            )
            if has_tied_alternative:
                penalty = active_penalty
        item["_tie_break_score"] = float(item.get("score") or 0.0) + bonus - penalty

    candidates.sort(
        key=lambda item: (
            -float(item.get("_tie_break_score") or 0.0),
            -float((item.get("payload") or {}).get("title_match_score") or 0.0),
            item.get("_ctx_tuple", (2, 99, 999))[0],
            item.get("_ctx_tuple", (2, 99, 999))[1],
            0 if item.get("type") == "window" and action == "open" else 1,
            len(str(item.get("name") or "")),
            item.get("_ctx_tuple", (2, 99, 999))[2],
        )
    )
    candidates = candidates[: max(1, int(limit))]

    if not candidates:
        return {"status": "none", "query": query, "candidates": []}

    top = candidates[0]
    top_score = float(top.get("score") or 0.0)
    window_switch_threshold = (
        get_window_switch_single_match_threshold()
        if expected_type == "window" and action in load_app_aliases()["window_switch_actions"]
        else None
    )
    single_window_match = (
        window_switch_threshold is not None
        and len(candidates) == 1
        and top.get("type") == "window"
        and float(top.get("confidence") or 0.0) >= window_switch_threshold
    )
    if top_score < _configured_score("minimum_top_candidate_score") and not single_window_match:
        return {"status": "none", "query": query, "candidates": []}
    second_score = float(candidates[1].get("score") or 0.0) if len(candidates) > 1 else 0.0
    gap = top_score - second_score

    required_auto_threshold = _configured_score("automatic_resolution_threshold")
    if (
        expected_type == "any"
        and action == "open"
        and top.get("type") in {"file", "folder"}
        and top.get("source") == "file_index"
    ):
        required_auto_threshold = _configured_score("file_index_auto_threshold")

    # Local-First Common Sense Rule:
    # If the top match is inside our active Explorer window or direct workspace (tier 0/1)
    # with a strong score (>= 90%), and the 2nd candidate is NOT in the same locality tier/depth,
    # open the workspace match immediately without annoying disambiguation!
    top_ctx = top.get("_ctx_tuple", (2, 99, 999))
    second_ctx = candidates[1].get("_ctx_tuple", (2, 99, 999)) if len(candidates) > 1 else (9, 99, 999)
    local_workspace_winner = (
        top_score >= _configured_score("local_workspace_match_threshold")
        and top_ctx[0] <= 1
        and (len(candidates) == 1 or (top_ctx[0], top_ctx[1]) < (second_ctx[0], second_ctx[1]))
    )
    auto = (
        single_window_match
        or local_workspace_winner
        or (
            top_score >= _configured_score("very_strong_match_threshold")
            and (len(candidates) == 1 or gap >= float(load_app_aliases()["very_strong_match_gap"]))
        )
        or (
            top_score >= _configured_score("automatic_resolution_threshold")
            and (len(candidates) == 1 or gap >= float(load_app_aliases()["automatic_resolution_gap"]))
        )
    )

    if auto:
        return {
            "status": "ok",
            "query": query,
            "candidate": top,
            "candidates": candidates,
            "gap": round(gap, 2),
        }

    status = "uncertain" if len(candidates) == 1 else "ambiguous"
    if status == "ambiguous":
        selection_config = get_numbered_selection_config()
        GLOBAL_ACTION_MEMORY.set_disambiguation(
            candidates[: int(selection_config["display_limit"])],
            action=requested_action,
            expected_type=expected_type,
            ttl_seconds=float(selection_config["context_ttl_sec"]),
        )
    return {
        "status": status,
        "query": query,
        "candidates": candidates,
        "gap": round(gap, 2),
    }


def _ambiguity_message(result: Dict[str, object]) -> str:
    display_limit = int(get_numbered_selection_config()["display_limit"])
    candidates = list(result.get("candidates") or [])[:display_limit]
    if not candidates:
        return "I could not find a safe matching target."
    if result.get("status") == "uncertain" and len(candidates) == 1:
        item = candidates[0]
        return (
            f"I found one possible target, {item.get('name')}, at "
            f"{int(round(float(item.get('score') or 0)))}% confidence, so I will not guess."
        )
    lines = ["I found multiple close targets, so I will not guess:"]
    for index, item in enumerate(candidates, start=1):
        type_name = str(item.get("type") or "target").title()
        p_str = str(item.get("path") or "")
        parent_label = f" (in {Path(p_str).parent.name})" if p_str and Path(p_str).parent.name else ""
        lines.append(
            f"{index}. {item.get('name')}{parent_label} — {type_name} — {int(round(float(item.get('score') or 0)))}% match"
        )
    lines.append("Please say the more specific target name or include app, file, or folder.")
    return "\n".join(lines)


def select_disambiguation_candidate(index: int) -> Optional[str]:
    selection = GLOBAL_ACTION_MEMORY.get_disambiguation()
    if not selection:
        return None
    candidates = list(selection.get("candidates") or [])
    if index < 1 or index > len(candidates):
        return "That selection number is not available."

    candidate = dict(candidates[index - 1])
    GLOBAL_ACTION_MEMORY.clear_disambiguation()
    candidate_type = str(candidate.get("type") or "")
    payload = dict(candidate.get("payload") or {})
    action = normalize_text(selection.get("action") or "open")

    if candidate_type == "window":
        if action == "open":
            action = normalize_text(
                get_numbered_selection_config()["window_open_selection_action"]
            )
        action_aliases = load_app_aliases()["window_action_aliases"]
        canonical = next(
            (
                name
                for name, aliases in action_aliases.items()
                if action == normalize_text(name)
                or action in {normalize_text(alias) for alias in aliases}
            ),
            action,
        )
        handlers = {
            "focus": focus_window_handle,
            "minimize": minimize_window_handle,
            "maximize": maximize_window_handle,
            "restore": restore_window_handle,
        }
        handler = handlers.get(canonical)
        if handler is None:
            return "That window action is not supported."
        return handler(payload.get("hwnd"), str(candidate.get("name") or "window"))

    if action != "open":
        return "That target action is not supported for this selection."
    if candidate_type == "app":
        return launch_app_candidate(payload) or "I could not open that selected application."
    if candidate_type in {"file", "folder"}:
        return _open_path(
            str(candidate.get("path") or ""),
            str(candidate.get("name") or "target"),
        ) or "I could not open that selected target."
    return "That selection is no longer available."


def _open_path(path_text: str, display_name: str) -> Optional[str]:
    if not path_text:
        return None
    path = Path(path_text)
    try:
        if not path.exists():
            return None
        try:
            os.startfile(str(path))
        except AttributeError:
            if path.is_dir():
                subprocess.Popen(["explorer.exe", str(path)])
            else:
                subprocess.Popen([str(path)])
        logger.info("V16 resolved path open | path=%s", path)
        return f"Opening {display_name or path.name or str(path)}."
    except Exception:
        logger.exception("V16 could not open resolved path: %s", path)
        return None


def open_target(query: str, expected_type: str = "any") -> Optional[str]:
    """Resolve and open/focus one safe target.  No destructive actions."""
    result = resolve_target(query, expected_type=expected_type, action="open")
    status = result.get("status")

    if status in {"ambiguous", "uncertain"}:
        return _ambiguity_message(result)

    if status == "ok":
        candidate = dict(result.get("candidate") or {})
        candidate_type = candidate.get("type")

        if candidate_type == "window":
            # Use the exact HWND that the unified resolver selected.  Do not
            # re-resolve the title through a second, independent window matcher.
            payload = dict(candidate.get("payload") or {})
            response = focus_window_handle(
                payload.get("hwnd"),
                str(candidate.get("name") or query),
            )
            if response:
                return response

        if candidate_type == "app":
            response = launch_app_candidate(dict(candidate.get("payload") or {}))
            if response:
                return response

        if candidate_type in {"file", "folder"}:
            response = _open_path(
                str(candidate.get("path") or ""),
                str(candidate.get("name") or query),
            )
            if response:
                return response

    # Compatibility fallbacks preserve V15.x behavior if the new intelligence
    # database is empty/stale or Windows discovery temporarily fails.
    if expected_type in {"file", "folder"}:
        return find_and_open(query)

    # Once V16 application intelligence is populated, do not fall back to the
    # older fuzzy app launcher after a failed safe resolution.  That fallback
    # could re-introduce the exact false-positive class the unified resolver is
    # designed to prevent.  Legacy app opening is allowed only when the V16
    # inventory is genuinely unavailable/empty.
    try:
        inventory_count = int(get_app_inventory_status().get("count") or 0)
    except Exception:
        inventory_count = 0

    if inventory_count <= 0 and expected_type in {"any", "app"}:
        return open_app(query)

    return None


def resolve_window_target(query: str, action: str = "focus") -> Tuple[Optional[Dict[str, object]], Optional[str]]:
    result = resolve_target(query, expected_type="window", action=action)
    if result.get("status") in {"ambiguous", "uncertain"}:
        return None, _ambiguity_message(result)
    if result.get("status") != "ok":
        return None, "I could not find a matching open window."
    candidate = dict(result.get("candidate") or {})
    return candidate, None


def window_target_action(action: str, query: str) -> str:
    candidate, error = resolve_window_target(query, action=action)
    if error:
        return error
    candidate = dict(candidate or {})
    payload = dict(candidate.get("payload") or {})
    hwnd = payload.get("hwnd")
    label = str(candidate.get("name") or query)
    action_map = {
        "focus": focus_window_handle,
        "switch": focus_window_handle,
        "minimize": minimize_window_handle,
        "maximize": maximize_window_handle,
        "restore": restore_window_handle,
    }
    func = action_map.get(normalize_text(action))
    if func is None:
        return "That window action is not supported."
    return func(hwnd, label)


def format_target_resolution(query: str, expected_type: str = "any", action: str = "open") -> str:
    raw_query = str(query or "").strip()
    if normalize_text(expected_type) == "any":
        qn = normalize_text(raw_query)
        inferred = None
        for suffix, kind in ((" folder", "folder"), (" directory", "folder"), (" file", "file"), (" document", "file"), (" app", "app"), (" application", "app"), (" window", "window")):
            if qn.endswith(suffix) and len(qn) > len(suffix):
                inferred = kind
                break
        if inferred:
            expected_type = inferred
    result = resolve_target(raw_query, expected_type=expected_type, action=action, limit=5)
    if result.get("status") == "none":
        return f"Unified resolver found no safe target for {query}."
    display_limit = int(get_numbered_selection_config()["display_limit"])
    candidates = list(result.get("candidates") or [])[:display_limit]
    lines = [f"Unified resolver: {result.get('status')} for {query}."]
    for index, item in enumerate(candidates, start=1):
        lines.append(
            f"{index}. {item.get('name')} — {item.get('type')} — "
            f"{int(round(float(item.get('score') or 0)))}% — {item.get('source')}"
        )
    return "\n".join(lines)
