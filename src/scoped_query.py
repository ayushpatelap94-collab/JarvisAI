from __future__ import annotations
import os
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Callable, List, Optional, Set

try:
    from .target_dedupe import Candidate, Resolution, resolve
except ImportError:
    from target_dedupe import Candidate, Resolution, resolve

_LEAD = {"open", "show", "launch", "play", "start", "find", "jarvis", "please", "plz",
         "mujhe", "ek", "the", "a", "kholo", "khol", "dikhao"}
_TRAIL = {"kholo", "khol", "do", "de", "karo", "kar", "dikhao", "dikha", "chalao", "chala",
          "open", "show", "play", "wo", "woh", "vo", "use", "usko", "isko", "please", "plz",
          "na", "hai", "h", "he", "wala", "wali", "wale", "dena", "zara", "folder", "file"}
_EN_MARK = {"in", "inside", "within", "from", "under"}
_HI_MARK1 = {"me", "mein", "mai"}
_HI_MARK2 = {("ke", "andar"), ("ke", "ander"), ("ke", "bheetar"), ("ke", "bhitar")}
_HERE = {"yahan", "yaha", "here", "isme", "is folder", "this folder", "current folder",
         "isi folder", "is folder me"}

TYPE_WORDS = {
    "pdf": {".pdf"},
    "image": {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"},
    "images": {".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif"},
    "photo": {".jpg", ".jpeg", ".png", ".webp"}, "photos": {".jpg", ".jpeg", ".png", ".webp"},
    "pic": {".jpg", ".jpeg", ".png", ".webp"}, "pics": {".jpg", ".jpeg", ".png", ".webp"},
    "video": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "videos": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "song": {".mp3", ".wav", ".flac", ".m4a"}, "songs": {".mp3", ".wav", ".flac", ".m4a"},
    "music": {".mp3", ".wav", ".flac", ".m4a"},
    "doc": {".doc", ".docx"}, "docx": {".docx"}, "word": {".doc", ".docx"},
    "excel": {".xls", ".xlsx", ".csv"}, "sheet": {".xls", ".xlsx", ".csv"},
    "ppt": {".ppt", ".pptx"}, "pptx": {".pptx"},
    "zip": {".zip", ".rar", ".7z"},
    "installer": {".exe", ".msi"}, "setup": {".exe", ".msi"},
    "text": {".txt", ".md"}, "txt": {".txt"},
}
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", "$recycle.bin", "system volume information"}

_KNOWN_IDS = {
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "videos": "{18989B1D-99B5-455B-841C-AB7C74E4DDFC}",
    "music": "{4BD8D571-6D19-48D3-BE97-422220080E43}",
}
_ALIASES = {"download": "downloads", "document": "documents", "docs": "documents",
            "picture": "pictures", "photos": "pictures", "video": "videos", "song": "music",
            "songs": "music"}

@dataclass
class ScopedQuery:
    parent_text: str
    child_text: str
    exts: Set[str] = field(default_factory=set)

@dataclass
class ScopedResult:
    parent: str
    query: ScopedQuery
    resolution: Resolution

def _tokens(text: str) -> List[str]:
    t = text.lower().replace("?", " ").replace(",", " ").replace(".", " ")
    return [x for x in t.split() if x]

def _clean_child(tokens: List[str]) -> List[str]:
    toks = list(tokens)
    while toks and toks[0] in ("jo", "wo", "woh", "vo", "wala", "wali", "the", "a"):
        toks.pop(0)
    while len(toks) > 1 and toks[-1] in _TRAIL:
        toks.pop()
    return toks

def parse_scoped_query(text: str) -> Optional[ScopedQuery]:
    toks = _tokens(text)
    while toks and toks[0] in _LEAD:
        toks.pop(0)
    while toks and toks[-1] in _TRAIL:
        toks.pop()
    if len(toks) < 3:
        return None
    for i in range(len(toks) - 1):
        if (toks[i], toks[i + 1]) in _HI_MARK2 and i >= 1:
            parent, child = toks[:i], _clean_child(toks[i + 2:])
            return _build(parent, child)
    for i, tk in enumerate(toks):
        if tk in _HI_MARK1 and 1 <= i < len(toks) - 1:
            return _build(toks[:i], _clean_child(toks[i + 1:]))
    for i in range(len(toks) - 2, 0, -1):
        if toks[i] in _EN_MARK:
            parent = [x for x in toks[i + 1:] if x != "the"]
            return _build(parent, _clean_child(toks[:i]))
    return None

def _build(parent: List[str], child: List[str]) -> Optional[ScopedQuery]:
    parent = [x for x in parent if x not in ("jo", "folder")]
    if not parent or not child:
        return None
    ctext = " ".join(child)
    exts: Set[str] = set()
    if len(child) == 1 and child[0] in TYPE_WORDS:
        exts = set(TYPE_WORDS[child[0]])
    return ScopedQuery(" ".join(parent), ctext, exts)

def known_folder(name: str) -> Optional[str]:
    key = _ALIASES.get(name.lower().strip(), name.lower().strip())
    if key not in _KNOWN_IDS:
        return None
    try:
        import pywintypes
        from win32com.shell import shell
        p = shell.SHGetKnownFolderPath(pywintypes.IID(_KNOWN_IDS[key]), 0, 0)
        if p and os.path.isdir(p):
            return p
    except Exception:
        pass
    home = os.environ.get("USERPROFILE") or os.path.expanduser("~")
    p = os.path.join(home, key.capitalize())
    return p if os.path.isdir(p) else None

def resolve_parent(parent_text: str,
                   find_parent: Optional[Callable[[str], Optional[str]]] = None,
                   explorer_path: Optional[str] = None,
                   last_folder: Optional[str] = None) -> Optional[str]:
    t = parent_text.lower().strip()
    if t in _HERE:
        for p in (explorer_path, last_folder):
            if p and os.path.isdir(p):
                return p
        return None
    p = known_folder(t)
    if p:
        return p
    if find_parent:
        try:
            p = find_parent(parent_text)
            if p and os.path.isdir(p):
                return p
        except Exception:
            pass
    return None

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[_\-.]+", " ", s.lower())).strip()

def name_score(query: str, name: str) -> float:
    q = _norm(query)
    n = _norm(os.path.splitext(name)[0] if os.path.splitext(name)[1] else name)
    if not q or not n:
        return 0.0
    if q == n:
        return 100.0
    ratio = SequenceMatcher(None, q, n).ratio() * 100.0
    qt, nt = set(q.split()), set(n.split())
    cover = (len(qt & nt) / len(qt)) if qt else 0.0
    contains = 88.0 + 10.0 * min(1.0, len(q) / len(n)) if q in n else 0.0
    token = 70.0 + 25.0 * cover if cover == 1.0 else 70.0 * cover
    return max(ratio, contains, token)

def search_in_parent(parent: str, child_text: str, exts: Optional[Set[str]] = None,
                     max_depth: int = 3, max_entries: int = 20000,
                     min_score: float = 60.0) -> List[Candidate]:
    named: List[Candidate] = []
    typed: List[Candidate] = []
    seen = 0
    base = parent.rstrip("\\/").count(os.sep)
    for root, dirs, files in os.walk(parent):
        depth = root.count(os.sep) - base
        for name in dirs + files:
            seen += 1
            full = os.path.join(root, name)
            is_dir = name in dirs
            sc = name_score(child_text, name)
            if sc >= min_score:
                named.append(Candidate(full, sc, "folder" if is_dir else "file"))
            if exts and not is_dir and depth <= 1 and os.path.splitext(name)[1].lower() in exts:
                typed.append(Candidate(full, 96.0, "file"))
        dirs[:] = [d for d in dirs if d.lower() not in _SKIP_DIRS and depth + 1 < max_depth]
        if seen >= max_entries:
            break
    if exts and not any(c.score >= 90 for c in named):
        return typed or named
    return named

def resolve_scoped(text: str,
                   find_parent: Optional[Callable[[str], Optional[str]]] = None,
                   explorer_path: Optional[str] = None,
                   last_folder: Optional[str] = None) -> Optional[ScopedResult]:
    q = parse_scoped_query(text)
    if q is None:
        return None
    parent = resolve_parent(q.parent_text, find_parent, explorer_path, last_folder)
    if not parent:
        return None
    cands = search_in_parent(parent, q.child_text, q.exts)
    return ScopedResult(parent, q, resolve(cands, roots=[parent]))
