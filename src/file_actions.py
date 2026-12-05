from __future__ import annotations
import os
import struct
import subprocess
import time
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple

try:
    from .explorer_context import ComScope
    from .security_guard import (
        is_protected_path,
        protected_reason as configured_protected_reason,
    )
except ImportError:
    from explorer_context import ComScope
    from security_guard import is_protected_path, protected_reason as configured_protected_reason

DROPEFFECT_COPY, DROPEFFECT_MOVE = 1, 2
CF_HDROP = 15
_ADMIN_EXT = {".exe", ".bat", ".cmd", ".msi", ".ps1", ".lnk"}

@dataclass
class OpResult:
    ok: bool
    message: str
    paths: List[str] = field(default_factory=list)
    needs_confirmation: bool = False

def _n(p: str) -> str:
    return os.path.normcase(os.path.realpath(p)).rstrip("\\/")

def _inside(child: str, parent: str) -> bool:
    c, p = _n(child), _n(parent)
    return c == p or c.startswith(p + os.sep)

def protected_reason(path: str) -> Optional[str]:
    return configured_protected_reason(path) or None

def _is_fixed_drive(path: str) -> bool:
    try:
        import win32file
        drive = os.path.splitdrive(os.path.abspath(path))[0]
        if not drive or drive.startswith("\\\\"):
            return False
        return win32file.GetDriveType(drive + "\\") == win32file.DRIVE_FIXED
    except Exception:
        return False

def _existing(paths: Iterable[str]) -> List[str]:
    seen, out = set(), []
    for p in paths:
        if not p:
            continue
        a = os.path.abspath(p)
        k = os.path.normcase(a)
        if os.path.exists(a) and k not in seen:
            seen.add(k)
            out.append(a)
    return out

def _open_clipboard(retries: int = 10, delay: float = 0.05) -> None:
    import win32clipboard
    last = None
    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
            return
        except Exception as exc:
            last = exc
            time.sleep(delay)
    raise OSError(f"Clipboard busy: {last}")

def _dropfiles_blob(paths: Sequence[str]) -> bytes:
    return struct.pack("<Iiiii", 20, 0, 0, 0, 1) + ("\0".join(paths) + "\0\0").encode("utf-16-le")

def set_clipboard_files(paths: Sequence[str], cut: bool = False) -> OpResult:
    try:
        good = _existing(paths)
        if not good:
            return OpResult(False, "Koi valid file/folder nahi mila.")
        if any(is_protected_path(path) for path in good):
            return OpResult(False, "Protected file/folder clipboard me nahi daalunga.")
        if cut:
            for p in good:
                why = protected_reason(p)
                if why:
                    return OpResult(False, f"'{os.path.basename(p)}' ko cut nahi karunga ({why}).")
        import win32clipboard
        fmt = win32clipboard.RegisterClipboardFormat("Preferred DropEffect")
        effect = struct.pack("<I", DROPEFFECT_MOVE if cut else DROPEFFECT_COPY)
        _open_clipboard()
        try:
            win32clipboard.EmptyClipboard()
            win32clipboard.SetClipboardData(CF_HDROP, _dropfiles_blob(good))
            win32clipboard.SetClipboardData(fmt, effect)
        finally:
            win32clipboard.CloseClipboard()
        verb = "cut" if cut else "copy"
        names = ", ".join(os.path.basename(x) for x in good[:3])
        return OpResult(True, f"{names} {verb} ho gaya. Ab Ctrl+V ya 'yahan paste karo' bolo.", good)
    except Exception as exc:
        return OpResult(False, f"Clipboard error: {type(exc).__name__}: {exc}")

def read_clipboard_files() -> Tuple[List[str], int]:
    import win32clipboard
    _open_clipboard()
    try:
        if not win32clipboard.IsClipboardFormatAvailable(CF_HDROP):
            return [], 0
        files = [str(f) for f in win32clipboard.GetClipboardData(CF_HDROP)]
        effect = DROPEFFECT_COPY
        fmt = win32clipboard.RegisterClipboardFormat("Preferred DropEffect")
        if win32clipboard.IsClipboardFormatAvailable(fmt):
            raw = bytes(win32clipboard.GetClipboardData(fmt))
            if len(raw) >= 4:
                effect = struct.unpack("<I", raw[:4])[0]
        return files, effect
    finally:
        win32clipboard.CloseClipboard()

def _shell_op(op: int, sources: List[str], dest: Optional[str], flags: int):
    from win32com.shell import shell
    joined_src = "\0".join(sources) + "\0"
    rc, ab = shell.SHFileOperation((0, op, joined_src, dest, flags, None, None))
    return rc, bool(ab)

def paste_into(dest_dir: str) -> OpResult:
    try:
        dest = os.path.abspath(dest_dir)
        if not os.path.isdir(dest):
            return OpResult(False, "Paste ke liye valid folder nahi mila.")
        if is_protected_path(dest) or protected_reason(dest):
            return OpResult(False, "Protected folder me paste nahi karunga.")
        files, effect = read_clipboard_files()
        files = _existing(files)
        if not files:
            return OpResult(False, "Clipboard me koi file/folder nahi hai.")
        if any(is_protected_path(path) for path in files):
            return OpResult(False, "Protected file/folder ko paste nahi karunga.")
        for f in files:
            if os.path.isdir(f) and _inside(dest, f):
                return OpResult(False, f"'{os.path.basename(f)}' ko apne hi andar paste nahi kar sakte.")
        from win32com.shell import shellcon
        move = bool(effect & DROPEFFECT_MOVE)
        op = shellcon.FO_MOVE if move else shellcon.FO_COPY
        flags = shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMMKDIR
        rc, aborted = _shell_op(op, files, dest, flags)
        if rc != 0 or aborted:
            return OpResult(False, "Paste cancel ho gaya ya fail hua.", files)
        if move:
            import win32clipboard
            _open_clipboard()
            try:
                win32clipboard.EmptyClipboard()
            finally:
                win32clipboard.CloseClipboard()
        return OpResult(True, f"{len(files)} item {'move' if move else 'paste'} ho gaye -> {os.path.basename(dest) or dest}", files)
    except Exception as exc:
        return OpResult(False, f"Paste error: {type(exc).__name__}: {exc}")

def delete_to_recycle(paths: Sequence[str], max_items: int = 25) -> OpResult:
    try:
        targets = _existing(paths)
        if not targets:
            return OpResult(False, "Delete karne ke liye kuch mila nahi.")
        if len(targets) > max_items:
            return OpResult(False, f"{len(targets)} items ek saath delete nahi karunga.", needs_confirmation=True)
        for t in targets:
            why = protected_reason(t)
            if why:
                return OpResult(False, f"'{os.path.basename(t)}' delete nahi karunga ({why}).")
            if not _is_fixed_drive(t):
                return OpResult(False, f"'{os.path.basename(t)}' ki drive pe Recycle Bin nahi hota.")
        from win32com.shell import shellcon
        flags = shellcon.FOF_ALLOWUNDO | shellcon.FOF_NOCONFIRMATION | shellcon.FOF_SILENT
        rc, aborted = _shell_op(shellcon.FO_DELETE, targets, None, flags)
        gone = [t for t in targets if not os.path.exists(t)]
        if rc != 0 or aborted or len(gone) != len(targets):
            return OpResult(False, "Delete poora nahi hua.", gone)
        names = ", ".join(os.path.basename(x) for x in gone[:3])
        return OpResult(True, f"'{names}' ko Recycle Bin me bhej diya.", gone)
    except Exception as exc:
        return OpResult(False, f"Delete error: {type(exc).__name__}: {exc}")

def restore_from_recycle(original_path: str) -> OpResult:
    """100% deterministic Windows Recycle Bin restore via native $I/$R metadata + Shell COM fallback."""
    try:
        import glob
        import shutil
        want_abs = os.path.abspath(original_path)
        if is_protected_path(want_abs):
            return OpResult(False, "Protected path par restore nahi karunga.")
        want_norm = os.path.normcase(want_abs)
        drive = os.path.splitdrive(want_abs)[0]

        # Method 1: Direct Windows $Recycle.Bin $I metadata header parser (instant & 100% exact)
        if drive:
            rb_root = drive + os.sep + "$Recycle.Bin"
            if os.path.isdir(rb_root):
                candidates = []
                for sid_dir in os.listdir(rb_root):
                    sid_path = os.path.join(rb_root, sid_dir)
                    if not os.path.isdir(sid_path):
                        continue
                    try:
                        for fname in os.listdir(sid_path):
                            if not fname.startswith("$I"):
                                continue
                            i_path = os.path.join(sid_path, fname)
                            r_path = os.path.join(sid_path, "$R" + fname[2:])
                            if not os.path.exists(r_path):
                                continue
                            raw = open(i_path, "rb").read()
                            if len(raw) <= 28:
                                continue
                            # Windows Vista/10/11 $I header (version 2): path starts at byte 28 (UTF-16-LE)
                            ver = int.from_bytes(raw[:8], "little")
                            offset = 28 if ver == 2 else 24
                            rec_path = raw[offset:].decode("utf-16-le", errors="ignore").split(chr(0))[0]
                            if os.path.normcase(os.path.abspath(rec_path)) == want_norm:
                                candidates.append((os.path.getmtime(i_path), i_path, r_path))
                    except Exception:
                        continue
                if candidates:
                    candidates.sort(reverse=True)
                    _, i_path, r_path = candidates[0]
                    os.makedirs(os.path.dirname(want_abs), exist_ok=True)
                    shutil.move(r_path, want_abs)
                    try:
                        os.remove(i_path)
                    except Exception:
                        pass
                    if os.path.exists(want_abs):
                        return OpResult(True, f"'{os.path.basename(want_abs)}' ko Recycle Bin se wapas restore kar diya.", [want_abs])

        # Method 2: Shell.Application COM fallback
        import win32com.client
        with ComScope():
            sh = win32com.client.Dispatch("Shell.Application")
            rb = sh.NameSpace(10)
            items = rb.Items()
            for i in range(items.Count):
                item = items.Item(i)
                try:
                    r_path = str(item.Path or "")
                    orig_dir = str(rb.GetDetailsOf(item, 1) or "")
                    name = str(item.Name or "")
                    ext = os.path.splitext(r_path)[1]
                except Exception:
                    continue
                for cand in (name, name + ext):
                    if os.path.normcase(os.path.join(orig_dir, cand)) == want_norm and os.path.exists(r_path):
                        os.makedirs(os.path.dirname(want_abs), exist_ok=True)
                        shutil.move(r_path, want_abs)
                        return OpResult(True, f"'{os.path.basename(want_abs)}' ko Recycle Bin se wapas restore kar diya.", [want_abs])
        return OpResult(False, "Recycle Bin me ye item nahi mila.")
    except Exception as exc:
        return OpResult(False, f"Restore error: {type(exc).__name__}: {exc}")

def run_as_admin(path: str) -> OpResult:
    try:
        p = os.path.abspath(path)
        if not os.path.isfile(p):
            return OpResult(False, "Ye file exist nahi karti.")
        if is_protected_path(p):
            return OpResult(False, "Protected file ko admin se run nahi karunga.")
        ext = os.path.splitext(p)[1].lower()
        if ext not in _ADMIN_EXT:
            return OpResult(False, f"{ext or 'is'} type ko admin se run nahi karunga.")
        import pywintypes, win32api
        target, params = p, None
        if ext == ".msi":
            target, params = "msiexec.exe", f'/i "{p}"'
        elif ext == ".ps1":
            target, params = "powershell.exe", f'-NoProfile -File "{p}"'
        try:
            win32api.ShellExecute(0, "runas", target, params, os.path.dirname(p), 1)
        except pywintypes.error as e:
            if e.winerror in (1223, 5):
                return OpResult(False, "UAC cancel hua, kuch run nahi hua.")
            raise
        return OpResult(True, f"'{os.path.basename(p)}' Run as Administrator chalu ho rahi hai.", [p])
    except Exception as exc:
        return OpResult(False, f"Run as admin error: {type(exc).__name__}: {exc}")

def open_path(path: str) -> OpResult:
    try:
        p = os.path.abspath(path)
        if not os.path.exists(p):
            return OpResult(False, "Path exist nahi karta.")
        if is_protected_path(p):
            return OpResult(False, "Protected path open nahi karunga.")
        os.startfile(p)
        return OpResult(True, f"Opening {os.path.basename(p) or p}.", [p])
    except Exception as exc:
        return OpResult(False, f"Open error: {type(exc).__name__}: {exc}")

def reveal_in_explorer(path: str) -> OpResult:
    try:
        p = os.path.abspath(path)
        if not os.path.exists(p):
            return OpResult(False, "Path exist nahi karta.")
        if is_protected_path(p):
            return OpResult(False, "Protected path Explorer me reveal nahi karunga.")
        subprocess.Popen(f'explorer.exe /select,"{p}"')
        return OpResult(True, f"Explorer me {os.path.basename(p)} dikha diya.", [p])
    except Exception as exc:
        return OpResult(False, f"Reveal error: {type(exc).__name__}: {exc}")
