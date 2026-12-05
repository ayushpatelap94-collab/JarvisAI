from __future__ import annotations
import os
import re
from pathlib import Path
from typing import Optional

from .action_memory import GLOBAL_ACTION_MEMORY, is_imperative_create, is_question
from .explorer_context import describe_snapshot, get_explorer_snapshot
from .file_actions import (
    delete_to_recycle,
    open_path,
    paste_into,
    restore_from_recycle,
    reveal_in_explorer,
    run_as_admin,
    set_clipboard_files,
)
from .scoped_query import name_score, resolve_scoped
from .target_dedupe import prompt_text
from .security_guard import is_protected_path
from .target_resolver import open_target, resolve_target


def _sync_explorer_memory():
    snap = get_explorer_snapshot(
        preferred_path=(GLOBAL_ACTION_MEMORY.get("active_explorer") or [None])[0]
    )
    if snap.ok and snap.path and not is_protected_path(snap.path):
        GLOBAL_ACTION_MEMORY.set("active_explorer", [snap.path], source="explorer")
    if snap.ok and snap.selected:
        _safe_selected = [p for p in snap.selected if not is_protected_path(p)]
        if _safe_selected:
            GLOBAL_ACTION_MEMORY.set("selected", _safe_selected, source="explorer_selection")
    try:
        from .vision import _LAST_VISION_RESULT
        last_pdf = _LAST_VISION_RESULT.get("last_pdf_path", "")
        if last_pdf and os.path.exists(last_pdf):
            if not GLOBAL_ACTION_MEMORY.get("created"):
                GLOBAL_ACTION_MEMORY.set("created", [last_pdf], source="vision_pdf")
    except Exception:
        pass
    return snap


def _match_item_in_snapshot(snap, query_text: str) -> Optional[dict]:
    """Find a matching item directly inside the currently open Explorer window."""
    if not snap or not snap.ok or not snap.items:
        return None
    cleaned = query_text.lower()
    for junk in (
        "screen par jo", "screen per jo", "screen par", "screen per", "on the screen",
        "which is shown on the screen", "shown on the screen", "dikh raha hai", "dikh rha hai",
        "dikh raha", "dikh rha", "bana hua hai", "bana hai", "karke ek", "naam ka", "naam ki",
        "folder", "file", "pdf", "image", "photo", "signature", "installer", "setup",
        "use", "usko", "isko", "iska", "iski", "ko", "ka", "ki", "open", "kholo", "khol",
        "copy", "cut", "delete", "remove", "hatao", "run as administrator", "run as admin",
        "path", "paath", "location", "batao", "bata", "karo", "kar", "de", "do", "hai", "kya",
        "tum", "tu", "mujhe", "dekh", "pa", "rahe", "raha", "ho", "can", "you", "see", "the", "a"
    ):
        cleaned = re.sub(rf"\b{re.escape(junk)}\b", " ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()

    # Check if user asked by type (e.g. "is pdf ka path", "signature image")
    raw_low = query_text.lower()
    if not cleaned:
        if "pdf" in raw_low:
            pdfs = [it for it in snap.items if it.get("ext") == ".pdf"]
            if len(pdfs) == 1:
                return pdfs[0]
        if "signature" in raw_low or "image" in raw_low or "photo" in raw_low:
            imgs = [it for it in snap.items if it.get("ext") in {".jpg", ".jpeg", ".png", ".webp"}]
            if len(imgs) == 1:
                return imgs[0]
        return None

    best_it, best_sc = None, 0.0
    for it in snap.items:
        sc = name_score(cleaned, it["name"])
        if sc > best_sc:
            best_sc, best_it = sc, it
    if best_it and best_sc >= 68.0:
        return best_it
    return None


def _resolve_target_paths_from_context(command: str, snap, allow_selected_fallback: bool = True):
    """Resolve target file/folder paths using: 1) Pronouns/ActionMemory, 2) Open Explorer items, 3) Unified Resolver."""
    ref = GLOBAL_ACTION_MEMORY.resolve_reference(
        command,
        live_selection=snap.selected if snap and snap.ok else None,
        live_explorer_path=snap.path if snap and snap.ok else None,
    )
    if ref and ref.paths:
        _paths = [p for p in ref.paths if not is_protected_path(p)]
        if _paths:
            return _paths

    it = _match_item_in_snapshot(snap, command)
    if it and it.get("path") and not is_protected_path(it["path"]):
        return [it["path"]]

    if allow_selected_fallback and snap and snap.ok and snap.selected:
        return [p for p in snap.selected if not is_protected_path(p)]

    return []


def handle_live_os_command(raw_command: str) -> Optional[str]:
    """Fast, deterministic OS-level handler for Explorer inspection, Cut/Copy/Paste/Delete/Admin,
    Path inspection, Action Memory pronouns, and Scoped Parent-Child navigation.
    Returns a response string if handled, or None to fall through.
    """
    cmd = str(raw_command or "").strip().lower()
    if not cmd:
        return None

    snap = _sync_explorer_memory()

    # 1. INSPECTION QUESTIONS ABOUT VISIBLE ITEMS ("screen par mobile devices folder bana hua hai kya tum dekh pa rahe ho?")
    if any(w in cmd for w in ("dekh pa", "dikh raha", "dikh rha", "kya kya dikh", "kya-kya dikh", "what is in this folder", "is folder me kya")):
        if snap and snap.ok:
            matched_item = _match_item_in_snapshot(snap, cmd)
            if matched_item and any(q in cmd for q in ("dekh pa", "hai kya", "can you see", "dikh raha hai kya")):
                kind = "Folder" if matched_item["is_dir"] else f"File ({matched_item['ext'] or 'file'})"
                return (
                    f"Haan bhai, bilkul dekh pa raha hu! '{os.path.basename(snap.path or snap.title)}' folder "
                    f"(Path: {snap.path}) ke andar '{matched_item['name']}' [{kind}] saaf dikh raha hai. "
                    f"Iska exact path hai: {matched_item['path']}"
                )
            if any(q in cmd for q in ("is folder me", "folder me kya", "explorer me kya")):
                return describe_snapshot(snap)

    # 2. UNDO / RESTORE FROM RECYCLE BIN ("undo delete", "wapas laao", "restore")
    if any(w in cmd for w in ("undo", "restore", "wapas la", "wapas kar")) and any(
        k in cmd for k in ("delete", "file", "folder", "undo", "restore", "wapas")
    ):
        deleted = GLOBAL_ACTION_MEMORY.get("deleted")
        if deleted:
            res = restore_from_recycle(deleted[0])
            return res.message
        return "Abhi haal me koi file delete nahi ki gayi hai jise restore kiya ja sake."

    # 3. PASTE INTO ACTIVE EXPLORER OR NAMED FOLDER ("yahan paste kar do", "paste here", "paste")
    if re.search(r"\b(?:paste|pest)\b", cmd):
        dest = snap.path if (snap and snap.ok and snap.path) else None
        if not dest:
            dest = (GLOBAL_ACTION_MEMORY.get("opened_folder") or [None])[0]
        if not dest:
            return "Paste karne ke liye pehle koi File Explorer folder kholo."
        res = paste_into(dest)
        return res.message

    # 4. COPY / CUT VISIBLE OR SELECTED OR NAMED ITEM ("mobile devices ko copy karo", "isko cut karo")
    if re.search(r"\b(?:copy|cut|kat)\b", cmd) and not any(x in cmd for x in ("text", "code")):
        is_cut = bool(re.search(r"\b(?:cut|kat)\b", cmd))
        targets = _resolve_target_paths_from_context(cmd, snap)
        if targets:
            res = set_clipboard_files(targets, cut=is_cut)
            if res.ok:
                GLOBAL_ACTION_MEMORY.set("cut" if is_cut else "copied", res.paths)
            return res.message

    # 5. SAFE RECYCLE BIN DELETE ("delete this file which you created", "isko delete kar do", "mobile devices delete karo")
    if any(w in cmd for w in ("delete", "remove", "hatao", "uda do", "dlt")):
        # Check "created" reference first so it NEVER searches SQLite for the word "created"!
        if any(k in cmd for k in ("created", "banaya", "banayi", "bnaya", "made", "generated")):
            created = GLOBAL_ACTION_MEMORY.get("created")
            if not created:
                try:
                    from .vision import _LAST_VISION_RESULT
                    lp = _LAST_VISION_RESULT.get("last_pdf_path", "")
                    if lp and os.path.exists(lp):
                        created = [lp]
                except Exception:
                    pass
            if created:
                res = delete_to_recycle(created)
                if res.ok:
                    GLOBAL_ACTION_MEMORY.set("deleted", res.paths)
                    GLOBAL_ACTION_MEMORY.clear("created")
                return res.message
            return "Abhi haal me maine koi file ya PDF create nahi kiya hai."

        _rest = re.sub(
            r"\b(?:delete|remove|hatao|uda|do|de|dena|dlt|isko|ise|ye|yeh|is|ko|this|it|file|folder|kar|karo|kardo|karde|please)\b",
            " ",
            cmd,
        )
        _bare = not re.sub(r"\W+", " ", _rest).strip()
        targets = _resolve_target_paths_from_context(cmd, snap, allow_selected_fallback=_bare)
        if targets:
            res = delete_to_recycle(targets)
            if res.ok:
                GLOBAL_ACTION_MEMORY.set("deleted", res.paths)
            return res.message

    # 6. RUN AS ADMINISTRATOR ("run as administrator", "admin me chalao")
    if any(w in cmd for w in ("run as administrator", "run as admin", "admin me")):
        _rest = re.sub(
            r"\b(?:run|as|administrator|admin|me|chalao|chala|do|de|dena|isko|ise|ye|yeh|is|ko|this|it|file|kar|karo|kardo|karde|please)\b",
            " ",
            cmd,
        )
        _bare = not re.sub(r"\W+", " ", _rest).strip()
        targets = _resolve_target_paths_from_context(cmd, snap, allow_selected_fallback=_bare)
        if targets:
            return run_as_admin(targets[0]).message
        return "Run as Administrator karne ke liye Explorer me kisi executable (.exe/.bat/.msi) ka naam bolo ya use select karo."

    # 7. EXACT PATH / LOCATION QUERY ("is pdf ka exact path batao", "iska path kya hai", "mobile devices ka path")
    if any(w in cmd for w in ("path", "paath", "location", "kahan par", "kahan per", "kahan save", "kahan sev")):
        if not any(o in cmd for o in ("open", "kholo", "khol")):
            targets = _resolve_target_paths_from_context(cmd, snap)
            if targets:
                p = targets[0]
                return f"Iska exact path hai: {p}"
            if snap and snap.ok and snap.path and any(w in cmd for w in ("folder", "explorer", "iska", "yahan")):
                return f"Abhi khule hue folder ka exact path hai: {snap.path}"

    # 8. SCOPED PARENT-CHILD NAVIGATION ("open videos in GTA V", "Downloads me jo PDF hai wo kholo")
    if any(w in cmd for w in ("open", "kholo", "khol", "show", "dikhao", "play", "chalao")):
        def _find_parent_folder(parent_query: str) -> Optional[str]:
            r = resolve_target(parent_query, expected_type="folder", action="open")
            cand = r.get("candidate") or (r.get("candidates") or [None])[0]
            if cand and cand.get("path"):
                return str(cand["path"])
            return None

        scoped = resolve_scoped(
            cmd,
            find_parent=_find_parent_folder,
            explorer_path=snap.path if (snap and snap.ok) else None,
            last_folder=(GLOBAL_ACTION_MEMORY.get("opened_folder") or [None])[0],
        )
        if scoped is not None:
            res = scoped.resolution
            if res.status == "single" and res.chosen:
                op = open_path(res.chosen.path)
                if op.ok:
                    GLOBAL_ACTION_MEMORY.set(
                        "opened_folder" if res.chosen.kind == "folder" else "opened_file",
                        [res.chosen.path],
                    )
                return op.message
            if res.status == "ambiguous":
                return prompt_text(res.options)
            return f"'{scoped.parent}' ke andar '{scoped.query.child_text}' nahi mila."

        # Direct open of an item visible in the active Explorer window ("screen par jo mobile devices folder dikh raha hai use open karo")
        if snap and snap.ok:
            matched_item = _match_item_in_snapshot(snap, cmd)
            if matched_item and (
                any(k in cmd for k in ("screen", "dikh", "yeh", "ye", "is ", "isko", "use"))
                or name_score(cmd.replace("open", "").replace("folder", "").replace("file", "").strip(), matched_item["name"]) >= 85.0
            ):
                op = open_path(matched_item["path"])
                if op.ok:
                    GLOBAL_ACTION_MEMORY.set(
                        "opened_folder" if matched_item["is_dir"] else "opened_file",
                        [matched_item["path"]],
                    )
                return op.message

    return None


JARVIS_COMMAND_MODULE = True
JARVIS_COMMAND_HANDLERS = (handle_live_os_command,)

