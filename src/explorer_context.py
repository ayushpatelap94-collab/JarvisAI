from __future__ import annotations
import ctypes
import os
import stat
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

_IS_WIN = os.name == "nt"
EXPLORER_CLASS = "CabinetWClass"
_SKIP_CLASSES = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd",
                 "Windows.UI.Core.CoreWindow", "XamlExplorerHostIslandWindow"}

if _IS_WIN:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _dwm = ctypes.WinDLL("dwmapi")
    _ENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    _user32.EnumWindows.argtypes = [_ENUMPROC, wintypes.LPARAM]
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    _user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    _user32.IsWindowVisible.argtypes = [wintypes.HWND]
    _user32.IsIconic.argtypes = [wintypes.HWND]
    _user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    _user32.GetAncestor.restype = wintypes.HWND
    _user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _dwm.DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD]

class ComScope:
    def __enter__(self):
        import pythoncom
        self._pc = pythoncom
        try:
            pythoncom.CoInitialize()
            self._ok = True
        except Exception:
            self._ok = False
        return self

    def __exit__(self, *exc):
        if self._ok:
            try:
                self._pc.CoUninitialize()
            except Exception:
                pass
        return False

def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    _user32.GetClassNameW(hwnd, buf, 256)
    return buf.value

def _window_text(hwnd) -> str:
    n = _user32.GetWindowTextLengthW(hwnd)
    buf = ctypes.create_unicode_buffer(n + 1)
    _user32.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value

def _is_cloaked(hwnd) -> bool:
    val = wintypes.DWORD(0)
    try:
        _dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(val), ctypes.sizeof(val))
    except Exception:
        return False
    return bool(val.value)

def _exe_name(hwnd) -> str:
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    try:
        import psutil
        return psutil.Process(pid.value).name()
    except Exception:
        return ""

def visible_windows(limit: int = 30, with_exe: bool = False) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    if not _IS_WIN:
        return out
    fg = _user32.GetForegroundWindow() or 0

    @_ENUMPROC
    def _cb(hwnd, _lparam):
        try:
            if (_user32.IsWindowVisible(hwnd) and not _user32.IsIconic(hwnd) and not _is_cloaked(hwnd)):
                title = _window_text(hwnd)
                cls = _class_name(hwnd)
                if title.strip() and cls not in _SKIP_CLASSES:
                    r = wintypes.RECT()
                    _user32.GetWindowRect(hwnd, ctypes.byref(r))
                    out.append({
                        "hwnd": int(hwnd), "title": title, "class": cls,
                        "rect": (r.left, r.top, r.right, r.bottom),
                        "foreground": int(hwnd) == int(fg),
                        "exe": _exe_name(hwnd) if with_exe else "",
                    })
        except Exception:
            pass
        return True

    _user32.EnumWindows(_cb, 0)
    return out[:limit]

def pick_explorer_hwnd(allow_minimized: bool = True) -> Optional[int]:
    if not _IS_WIN:
        return None
    fg = _user32.GetForegroundWindow()
    if fg and _class_name(fg) == EXPLORER_CLASS:
        return int(fg)
    for w in visible_windows(limit=200):
        if w["class"] == EXPLORER_CLASS:
            return w["hwnd"]
    if allow_minimized:
        found = []
        @_ENUMPROC
        def _cb_min(hwnd, _lp):
            if _user32.IsWindowVisible(hwnd) and _class_name(hwnd) == EXPLORER_CLASS:
                found.append(int(hwnd))
                return False
            return True
        _user32.EnumWindows(_cb_min, 0)
        if found:
            return found[0]
    return None

def _norm_title(t: str) -> str:
    t = (t or "").strip().lower()
    for suf in (" - file explorer", " - windows explorer"):
        if t.endswith(suf):
            t = t[: -len(suf)]
    return t.strip()

def choose_active_tab(tab_titles: Sequence[str], window_title: str) -> Tuple[Optional[int], bool]:
    if not tab_titles:
        return None, True
    if len(tab_titles) == 1:
        return 0, False
    wt = _norm_title(window_title)
    hits = [i for i, t in enumerate(tab_titles) if _norm_title(t) == wt]
    if len(hits) == 1:
        return hits[0], False
    if len(hits) > 1:
        return hits[0], True
    return None, True

def _tabs_for_window(top_hwnd: int) -> List[Any]:
    import win32com.client
    shell = win32com.client.Dispatch("Shell.Application")
    wins = shell.Windows()
    found = []
    for i in range(wins.Count):
        try:
            w = wins.Item(i)
            if w is None:
                continue
            h = int(w.HWND)
            root = int(_user32.GetAncestor(h, 2) or h)
            if h == top_hwnd or root == top_hwnd:
                found.append(w)
        except Exception:
            continue
    return found

@dataclass
class ExplorerSnapshot:
    ok: bool = False
    hwnd: int = 0
    title: str = ""
    path: Optional[str] = None
    selected: List[str] = field(default_factory=list)
    focused: Optional[str] = None
    items: List[Dict[str, Any]] = field(default_factory=list)
    tab_count: int = 1
    tab_titles: List[str] = field(default_factory=list)
    ambiguous_tab: bool = False
    truncated: bool = False
    error: str = ""
    elapsed_ms: float = 0.0

def _list_dir(path: str, max_items: int, include_hidden: bool):
    items, truncated = [], False
    try:
        with os.scandir(path) as it:
            entries = list(it)
    except OSError:
        return items, truncated
    rows = []
    for e in entries:
        try:
            st = e.stat(follow_symlinks=False)
            attrs = getattr(st, "st_file_attributes", 0)
            hidden = bool(attrs & (stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM)) if hasattr(stat, "FILE_ATTRIBUTE_HIDDEN") else e.name.startswith(".")
            if hidden and not include_hidden:
                continue
            is_dir = e.is_dir(follow_symlinks=False)
            rows.append({
                "name": e.name, "path": e.path, "is_dir": is_dir,
                "ext": "" if is_dir else os.path.splitext(e.name)[1].lower(),
                "size": 0 if is_dir else st.st_size, "modified": st.st_mtime,
            })
        except OSError:
            continue
    rows.sort(key=lambda r: (not r["is_dir"], r["name"].lower()))
    if len(rows) > max_items:
        truncated = True
        rows = rows[:max_items]
    return rows, truncated

def get_explorer_snapshot(max_items: int = 200, include_hidden: bool = False,
                          hwnd: Optional[int] = None,
                          preferred_path: Optional[str] = None) -> ExplorerSnapshot:
    t0 = time.perf_counter()
    snap = ExplorerSnapshot()
    if not _IS_WIN:
        snap.error = "Windows only"
        return snap
    try:
        target = hwnd or pick_explorer_hwnd()
        if not target:
            snap.error = "Koi File Explorer window visible nahi hai"
            return snap
        snap.hwnd = int(target)
        snap.title = _window_text(target)

        with ComScope():
            tabs = _tabs_for_window(int(target))
            if not tabs:
                snap.error = "Explorer window mili par Shell view nahi mila"
                return snap

            titles = []
            for w in tabs:
                try:
                    titles.append(str(w.LocationName))
                except Exception:
                    titles.append("")
            snap.tab_count, snap.tab_titles = len(tabs), titles

            idx, amb = choose_active_tab(titles, snap.title)
            if idx is None or amb:
                if preferred_path:
                    want = os.path.normcase(os.path.abspath(preferred_path))
                    for i, w in enumerate(tabs):
                        try:
                            p = str(w.Document.Folder.Self.Path)
                        except Exception:
                            continue
                        if os.path.normcase(p) == want:
                            idx, amb = i, False
                            break
                if idx is None:
                    idx = 0
            snap.ambiguous_tab = bool(amb)

            w = tabs[idx]
            doc = w.Document
            raw_path = str(doc.Folder.Self.Path)
            snap.path = raw_path if os.path.isdir(raw_path) else None
            snap.title = titles[idx] or snap.title

            try:
                sel = doc.SelectedItems()
                for i in range(sel.Count):
                    p = sel.Item(i).Path
                    if p:
                        snap.selected.append(str(p))
            except Exception:
                pass
            try:
                fi = doc.FocusedItem
                snap.focused = str(fi.Path) if fi is not None else None
            except Exception:
                pass

            if snap.path:
                snap.items, snap.truncated = _list_dir(snap.path, max_items, include_hidden)
            else:
                try:
                    fol_items = doc.Folder.Items()
                    n = min(fol_items.Count, max_items)
                    for i in range(n):
                        it = fol_items.Item(i)
                        snap.items.append({"name": str(it.Name), "path": str(it.Path),
                                           "is_dir": bool(it.IsFolder), "ext": "",
                                           "size": 0, "modified": 0})
                    snap.truncated = fol_items.Count > n
                except Exception:
                    pass
        snap.ok = True
    except Exception as exc:
        snap.error = f"{type(exc).__name__}: {exc}"
    finally:
        snap.elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return snap

def describe_snapshot(s: ExplorerSnapshot, max_names: int = 10) -> str:
    if not s.ok:
        return s.error or "Explorer ki jaankari nahi mili."
    name = os.path.basename(s.path.rstrip("\\/")) if s.path else s.title
    parts = [f"Explorer me '{name or s.path}' folder khula hai (Path: {s.path}), jisme {len(s.items)} items hain."]
    names = [("Folder: " if i["is_dir"] else "File: ") + i["name"] for i in s.items[:max_names]]
    if names:
        parts.append("Items: " + " | ".join(names) + ("..." if len(s.items) > max_names else "."))
    if s.selected:
        parts.append("Selected: " + ", ".join(os.path.basename(p) for p in s.selected[:5]) + ".")
    return " ".join(parts)

def build_screen_facts(max_items: int = 40) -> Dict[str, Any]:
    wins = visible_windows(limit=12, with_exe=True)
    lines = ["WINDOWS API FACTS (authoritative, exact):"]
    for i, w in enumerate(wins):
        tag = " [FOREGROUND]" if w["foreground"] else ""
        lines.append(f"{i + 1}. {w['title']} ({w['exe'] or w['class']}){tag}")
    snap = None
    masks = []
    if any(w["class"] == EXPLORER_CLASS for w in wins):
        snap = get_explorer_snapshot(max_items=max_items)
        masks = [w["rect"] for w in wins if w["class"] == EXPLORER_CLASS]
        if snap.ok:
            try:
                from .security_guard import is_protected_path as _is_prot
            except Exception:
                def _is_prot(p):
                    _low = str(p or "").replace("\\", "/").lower()
                    return any(t in _low for t in (".env", ".ssh", "face_data"))
            if not (snap.path and _is_prot(snap.path)):
                lines.append(f"EXPLORER PATH: {snap.path or snap.title}")
                for it in snap.items[:max_items]:
                    _ip = it.get("path") or os.path.join(snap.path or "", it["name"])
                    if _is_prot(_ip):
                        continue
                    lines.append(f"  - {'[folder]' if it['is_dir'] else '[file]'} {it['name']}")
                _sel = [s for s in (snap.selected or []) if not _is_prot(s)]
                if _sel:
                    lines.append("EXPLORER SELECTED: " + " | ".join(_sel))
    lines.append("RULE: Explorer contents must come ONLY from the facts above.")
    return {"facts_text": "\n".join(lines), "mask_rects": masks, "explorer": snap}
