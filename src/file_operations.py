import os
import ntpath
import re
import shutil
import subprocess
import time
from pathlib import Path

from .file_manager import (
    get_search_result,
    get_last_opened_result,
    resolve_path_reference,
    start_index_build,
)
from .config_loader import load_security_policy
from .security_guard import is_protected_mutation_path, is_protected_path

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)


# =========================================================
# PHASE 2B - SAFE FILE OPERATIONS
#
# Design rules:
# - Never overwrite an existing destination silently.
# - Never rename/move/delete the Jarvis project itself.
# - Delete always asks for confirmation and uses Recycle Bin.
# - Drive roots and Windows system directories are protected.
# =========================================================

_PENDING_DELETE = None
_LAST_CREATED_ITEM = None
PENDING_DELETE_TIMEOUT_SECONDS = 120

_RESERVED_WINDOWS_NAMES = {
    "con", "prn", "aux", "nul",
    *(f"com{i}" for i in range(1, 10)),
    *(f"lpt{i}" for i in range(1, 10)),
}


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


def _is_protected_mutation_path(path):
    return is_protected_mutation_path(path)


def _clean_reference(reference):
    text = str(reference or "").strip().strip('"')
    text = re.sub(r"^(?:the\s+)?(?:file|folder)\s+", "", text, flags=re.IGNORECASE)
    return text.strip()


def _safe_new_name(name, default_extension=None):
    name = str(name or "").strip().strip('"')
    name = re.sub(r"\s+", " ", name)
    name = name.rstrip(" .")

    if not name:
        return None

    if any(ch in name for ch in '<>:"/\\|?*'):
        return None

    stem = Path(name).stem.lower()
    if stem in _RESERVED_WINDOWS_NAMES:
        return None

    if default_extension and not Path(name).suffix:
        name += default_extension

    return name


def _resolve_source(reference, kind="any"):
    reference = _clean_reference(reference)
    if not reference:
        return None, "Tell me which file or folder you mean."

    item, message = resolve_path_reference(reference, kind=kind)
    if item is None:
        return None, message or "I could not find that file or folder."
    if is_protected_path(item.get("path", "")):
        return None, "That path is protected by the configured privacy policy."
    return item, None


def _resolve_destination_folder(destination):
    destination = _clean_reference(destination)
    if not destination:
        return None, "Tell me where you want it."

    item, message = resolve_path_reference(destination, kind="folder")
    if item is None:
        return None, message or "I could not find that destination folder."

    path = Path(item["path"])
    if not path.exists() or not path.is_dir():
        return None, "That destination folder does not exist."

    if _is_protected_mutation_path(path):
        return None, "That destination is protected, so I will not modify it."

    return path, None


def _windows_drive_root_text(path):
    """Return canonical ``X:\\`` for a Windows drive root, else None.

    ``ntpath`` is used deliberately so this helper remains testable on
    non-Windows development hosts while behaving identically on Windows.
    """
    text = str(path or "").strip().strip('"').replace("/", "\\")
    drive, tail = ntpath.splitdrive(text)
    if not drive or tail not in {"\\", ""}:
        return None
    # Bare ``E:`` is not the same thing as ``E:\\`` on Windows, so only
    # accept it here when the caller gave an explicit slash/root form.
    if tail == "" and not text.endswith("\\"):
        return None
    return drive.upper() + "\\"


def _is_system_drive_root(path):
    root = _windows_drive_root_text(path)
    if not root:
        return False
    policy = load_security_policy()
    system_drive = str(
        os.environ.get(policy.get("system_drive_environment_key", ""))
        or Path(os.environ.get("WINDIR") or Path.home()).drive
    ).rstrip("\\/")
    return root[:2].lower() == system_drive[:2].lower()


def _resolve_creation_destination_folder(destination):
    """Resolve a parent folder specifically for *creation* operations.

    Existing mutation safety stays strict for rename/move/delete. Creation is
    slightly different: creating a new child in a non-system data-drive root
    (for example ``E:\\PythonLearning``) is safe and should be allowed,
    while the Windows/system drive root and Jarvis/system folders remain
    protected.
    """
    destination = _clean_reference(destination)
    if not destination:
        return None, "Tell me where you want it."

    item, message = resolve_path_reference(destination, kind="folder")
    if item is None:
        return None, message or "I could not find that destination folder."

    path = Path(item["path"])
    if not path.exists() or not path.is_dir():
        return None, "That destination folder does not exist."

    # Allow only non-system drive roots as creation parents. We are not
    # modifying/deleting the root itself; we are creating one new child.
    if _windows_drive_root_text(path):
        policy = load_security_policy()
        if (
            _is_system_drive_root(path)
            or not policy.get("allow_non_system_drive_root_creation", False)
        ):
            return None, "The Windows system drive root is protected, so I will not create items there."
        return path, None

    if _is_protected_mutation_path(path):
        return None, "That destination is protected, so I will not modify it."

    return path, None


def _split_explicit_windows_target(value):
    """Split ``E:\\Folder`` into (``Folder``, ``E:\\``)."""
    text = _clean_reference(value)
    if not re.match(r"^[a-zA-Z]:[\\/]", text):
        return None

    normalized = ntpath.normpath(text.replace("/", "\\"))
    parent, leaf = ntpath.split(normalized)
    if not parent or not leaf:
        return None
    return leaf, parent


def _refresh_index():
    try:
        start_index_build(background=True)
    except Exception:
        logger.exception("Could not refresh file index after file operation")


def _remember_created_item(path):
    """Remember the latest item created by Jarvis for narrow follow-ups.

    This is process-local context only.  A phrase such as ``delete that
    folder`` can resolve to this item, but deletion still goes through the
    normal explicit confirmation and Recycle Bin flow.
    """
    global _LAST_CREATED_ITEM
    try:
        item_path = Path(path)
        _LAST_CREATED_ITEM = {
            "path": str(item_path),
            "name": item_path.name or str(item_path),
            "kind": "folder" if item_path.is_dir() else "file",
            "created_at": time.time(),
        }
    except Exception:
        _LAST_CREATED_ITEM = None


def _recent_created_item(expected_kind=None):
    item = _LAST_CREATED_ITEM
    if not item:
        return None
    if time.time() - float(item.get("created_at", 0)) > 600:
        return None
    if expected_kind and item.get("kind") != expected_kind:
        return None
    path = Path(item.get("path", ""))
    if not path.exists():
        return None
    return dict(item)


def _normalize_delete_reference(reference):
    """Return ``(clean_reference, expected_kind)`` for delete language.

    The resolver should search *folders only* for ``delete X folder`` and
    *files only* for ``delete X file``.  Previously the noun was left inside
    the fuzzy query, which allowed unrelated files (for example a font with a
    similar word) into a folder-delete result list.
    """
    text = str(reference or "").strip().strip('"').strip("“”‘’")
    text = re.sub(r"\s+", " ", text).strip()
    if not text:
        return "", None

    lowered = text.lower()
    # Pronouns are resolved by context, not by fuzzy filename search.
    if lowered in {
        "that folder", "this folder", "the folder", "last folder", "recent folder",
    }:
        return lowered, "folder"
    if lowered in {
        "that file", "this file", "the file", "last file", "recent file",
    }:
        return lowered, "file"
    if lowered in {"it", "that", "this", "last item", "recent item"}:
        return lowered, None

    # "folder named X" / "file called X" / "folder X"
    leading = re.fullmatch(
        r"(?:the\s+)?(folder|file)\s+(?:(?:named|called)\s+)?(.+)",
        text,
        flags=re.IGNORECASE,
    )
    if leading:
        return leading.group(2).strip(), leading.group(1).lower()

    # "X folder" / "X file"
    trailing = re.fullmatch(r"(.+?)\s+(folder|file)", text, flags=re.IGNORECASE)
    if trailing:
        return trailing.group(1).strip(), trailing.group(2).lower()

    return text, None


def _context_candidates(expected_kind=None):
    """Return safe recent contextual items, newest first."""
    candidates = []

    created = _recent_created_item(expected_kind)
    if created:
        created = dict(created)
        created["context_at"] = float(created.get("created_at", 0))
        candidates.append(created)

    opened = get_last_opened_result(expected_kind=expected_kind, max_age_seconds=600)
    if opened:
        opened = dict(opened)
        opened["kind"] = "folder" if opened.get("is_dir") else "file"
        opened["context_at"] = float(opened.get("opened_at", 0))
        candidates.append(opened)

    candidates.sort(key=lambda item: float(item.get("context_at", 0)), reverse=True)
    return candidates


def _contextual_delete_item(reference, expected_kind=None):
    """Resolve narrow pronouns to the most recent grounded local item.

    Context can come from a Jarvis-created item or from the last file/folder
    the user explicitly opened (for example ``open result 1``).  The most
    recent matching context wins.  No arbitrary fuzzy search is used for
    pronouns such as ``that folder``.
    """
    text = str(reference or "").strip().lower()
    text = re.sub(r"\s+", " ", text)

    folder_pronouns = {
        "that folder", "this folder", "the folder", "last folder", "recent folder",
    }
    file_pronouns = {
        "that file", "this file", "the file", "last file", "recent file",
    }
    item_pronouns = {"it", "that", "this", "last item", "recent item"}

    if text in folder_pronouns:
        expected_kind = "folder"
    elif text in file_pronouns:
        expected_kind = "file"
    elif text not in item_pronouns:
        return None

    candidates = _context_candidates(expected_kind)
    return dict(candidates[0]) if candidates else None


def _delete_resolution_message(message):
    """Make an ambiguous resolver prompt action-correct for deletion."""
    text = str(message or "")
    if not text:
        return text
    text = text.replace(
        "Say open result 1, open result 2, and so on.",
        "Say delete result 1, delete result 2, and so on.",
    )
    return text


def create_folder(name, location="desktop"):
    explicit = _split_explicit_windows_target(name)
    if explicit:
        raw_name, explicit_parent = explicit
        folder_name = _safe_new_name(raw_name)
        location = explicit_parent
    else:
        folder_name = _safe_new_name(name)

    if not folder_name:
        return "That folder name is not valid on Windows."

    destination, error = _resolve_creation_destination_folder(location or "desktop")
    if destination is None:
        return error

    target = destination / folder_name
    if target.exists():
        return f"{folder_name} already exists there. I did not overwrite anything."

    try:
        target.mkdir(parents=False, exist_ok=False)
        _remember_created_item(target)
        _refresh_index()
        return f"Created folder {folder_name} in {destination.name or str(destination)}."
    except Exception:
        logger.exception("Create folder failed | target=%s", target)
        return "I could not create that folder."


def create_file(name, location="desktop"):
    explicit = _split_explicit_windows_target(name)
    if explicit:
        raw_name, explicit_parent = explicit
        file_name = _safe_new_name(raw_name, default_extension=".txt")
        location = explicit_parent
    else:
        file_name = _safe_new_name(name, default_extension=".txt")

    if not file_name:
        return "That file name is not valid on Windows."

    _blocked_ext = {
        "." + str(e).strip().lower().lstrip(".")
        for e in load_security_policy().get("creation_blocked_extensions", [])
    }
    if Path(str(file_name).rstrip(". ")).suffix.lower() in _blocked_ext:
        return f"{file_name} is a blocked file type, so I did not create it."

    destination, error = _resolve_creation_destination_folder(location or "desktop")
    if destination is None:
        return error

    target = destination / file_name
    if target.exists():
        return f"{file_name} already exists there. I did not overwrite anything."

    try:
        target.touch(exist_ok=False)
        _remember_created_item(target)
        _refresh_index()
        return f"Created file {file_name} in {destination.name or str(destination)}."
    except Exception:
        logger.exception("Create file failed | target=%s", target)
        return "I could not create that file."


def rename_reference(reference, new_name):
    item, error = _resolve_source(reference)
    if item is None:
        return error

    source = Path(item["path"])
    if _is_protected_mutation_path(source):
        return "That item is protected, so I will not rename it."

    clean_name = _safe_new_name(new_name)
    if not clean_name:
        return "That new name is not valid on Windows."

    if source.is_file() and not Path(clean_name).suffix and source.suffix:
        clean_name += source.suffix

    destination = source.with_name(clean_name)
    if destination.exists():
        return f"{clean_name} already exists there. I did not overwrite anything."

    try:
        source.rename(destination)
        _refresh_index()
        return f"Renamed {source.name} to {destination.name}."
    except Exception:
        logger.exception("Rename failed | source=%s | destination=%s", source, destination)
        return "I could not rename that item."


def copy_reference(reference, destination_reference):
    item, error = _resolve_source(reference)
    if item is None:
        return error

    source = Path(item["path"])
    destination_folder, error = _resolve_destination_folder(destination_reference)
    if destination_folder is None:
        return error

    if source.is_dir() and _is_same_or_child(destination_folder, source):
        return "I can't copy a folder into itself or one of its subfolders."

    destination = destination_folder / source.name
    if destination.exists():
        return f"{source.name} already exists in that folder. I did not overwrite anything."

    try:
        if source.is_dir():
            shutil.copytree(source, destination)
        else:
            shutil.copy2(source, destination)
        _refresh_index()
        return f"Copied {source.name} to {destination_folder.name or str(destination_folder)}."
    except Exception:
        logger.exception("Copy failed | source=%s | destination=%s", source, destination)
        return "I could not copy that item."


def move_reference(reference, destination_reference):
    item, error = _resolve_source(reference)
    if item is None:
        return error

    source = Path(item["path"])
    if _is_protected_mutation_path(source):
        return "That item is protected, so I will not move it."

    destination_folder, error = _resolve_destination_folder(destination_reference)
    if destination_folder is None:
        return error

    destination = destination_folder / source.name
    if destination.exists():
        return f"{source.name} already exists in that folder. I did not overwrite anything."

    if source.is_dir() and _is_same_or_child(destination_folder, source):
        return "I cannot move a folder inside itself."

    try:
        shutil.move(str(source), str(destination))
        _refresh_index()
        return f"Moved {source.name} to {destination_folder.name or str(destination_folder)}."
    except Exception:
        logger.exception("Move failed | source=%s | destination=%s", source, destination)
        return "I could not move that item."


def _send_to_recycle_bin(path):
    powershell_script = r"""
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName Microsoft.VisualBasic
$Target = $env:JARVIS_DELETE_PATH
if ([string]::IsNullOrWhiteSpace($Target)) { throw 'Missing target path' }
if (-not (Test-Path -LiteralPath $Target)) { throw 'Target does not exist' }

if (Test-Path -LiteralPath $Target -PathType Container) {
    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteDirectory(
        $Target,
        [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs,
        [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin
    )
}
else {
    [Microsoft.VisualBasic.FileIO.FileSystem]::DeleteFile(
        $Target,
        [Microsoft.VisualBasic.FileIO.UIOption]::OnlyErrorDialogs,
        [Microsoft.VisualBasic.FileIO.RecycleOption]::SendToRecycleBin
    )
}
"""

    env = os.environ.copy()
    env["JARVIS_DELETE_PATH"] = str(path)

    result = subprocess.run(
        ["powershell", "-NoProfile", "-NonInteractive", "-Command", powershell_script],
        capture_output=True,
        text=True,
        timeout=20,
        env=env,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or result.stdout.strip() or "Recycle Bin operation failed")


def request_delete_reference(reference):
    global _PENDING_DELETE

    clean_reference, expected_kind = _normalize_delete_reference(reference)
    if not clean_reference:
        return "Tell me which file or folder you want to delete."

    item = _contextual_delete_item(clean_reference, expected_kind=expected_kind)
    if item is None:
        # A pronoun with no grounded context must never fall through to a
        # fuzzy filename search. That could target an unrelated item.
        if clean_reference.lower() in {
            "that folder", "this folder", "the folder", "last folder", "recent folder",
            "that file", "this file", "the file", "last file", "recent file",
            "it", "that", "this", "last item", "recent item",
        }:
            noun = expected_kind or "item"
            return f"I do not have a recent {noun} context. Name it or search/open it first."

        item, error = _resolve_source(clean_reference, kind=expected_kind or "any")
        if item is None:
            return _delete_resolution_message(error)

    path = Path(item["path"])
    if _is_protected_mutation_path(path):
        return "That item is protected, so I will not delete it."

    _PENDING_DELETE = {
        "path": str(path),
        "name": path.name or str(path),
        "created_at": time.time(),
    }

    return (
        f"Delete {path.name or str(path)} to the Recycle Bin? "
        "Say yes to confirm or no to cancel."
    )


def has_pending_delete():
    global _PENDING_DELETE
    if not _PENDING_DELETE:
        return False
    if time.time() - float(_PENDING_DELETE.get("created_at", 0)) > PENDING_DELETE_TIMEOUT_SECONDS:
        _PENDING_DELETE = None
        return False
    return True


def cancel_pending_delete():
    """Clear any unconfirmed Phase 2B delete request.

    Used by newer confirmation-based subsystems so two independent pending
    destructive actions cannot accidentally overlap.
    """
    global _PENDING_DELETE
    existed = _PENDING_DELETE is not None
    _PENDING_DELETE = None
    return existed


def handle_pending_delete_confirmation(command):
    global _PENDING_DELETE

    if not has_pending_delete():
        return None

    text = str(command or "").strip().lower()

    yes_values = {
        "yes", "yeah", "yep", "haan", "ha", "confirm", "confirm delete",
        "yes confirm", "yes delete", "delete it", "kar do", "kar de", "do it",
        "haan kar do", "haan kar de", "haan delete kar do", "haan delete kar de",
    }
    no_values = {
        "no", "nope", "nahi", "nahin", "cancel", "cancel delete",
        "don't", "do not", "mat karo", "mat kar", "rehne do",
    }

    if text in no_values:
        _PENDING_DELETE = None
        return "Delete cancelled."

    if text not in yes_values:
        return None

    pending = _PENDING_DELETE
    _PENDING_DELETE = None

    path = Path(pending["path"])
    if not path.exists():
        return "That item no longer exists. Delete cancelled."
    if _is_protected_mutation_path(path):
        return "That item is protected, so I will not delete it."

    try:
        _send_to_recycle_bin(path)
        _refresh_index()
        return f"Moved {pending['name']} to the Recycle Bin."
    except subprocess.TimeoutExpired:
        logger.warning("Recycle Bin delete timed out | path=%s", path)
        return "The delete operation took too long, so I could not confirm it completed."
    except Exception:
        logger.exception("Recycle Bin delete failed | path=%s", path)
        return "I could not move that item to the Recycle Bin."
