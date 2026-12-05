from __future__ import annotations
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable, List, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
AUTO_PICK_SCORE = 95.0
NEAR_MARGIN = 3.0
LOCAL_BONUS = 5.0
LOCAL_MAX_DEPTH = 3
MAX_OPTIONS = 5

@dataclass
class Candidate:
    path: str
    score: float
    kind: str = "file"
    raw: Any = None
    local: bool = False
    depth: int = 99

@dataclass
class Resolution:
    status: str
    chosen: Optional[Candidate] = None
    options: List[Candidate] = field(default_factory=list)
    reason: str = ""

def _pct(score: float) -> float:
    try:
        s = float(score)
    except (TypeError, ValueError):
        return 0.0
    return s * 100.0 if 0.0 <= s <= 1.0 else s

def _clean(path: str) -> str:
    p = os.fspath(path)
    try:
        p = os.path.realpath(p)
    except OSError:
        p = os.path.abspath(p)
    if p.startswith("\\\\?\\") and not p.startswith("\\\\?\\UNC\\"):
        p = p[4:]
    return os.path.normpath(p)

def canonical_key(path: str) -> str:
    try:
        st = os.stat(os.fspath(path))
        if st.st_ino:
            return f"id:{st.st_dev}:{st.st_ino}"
    except OSError:
        pass
    return "path:" + os.path.normcase(_clean(path))

def _is_within(child: str, parent: str) -> bool:
    c = os.path.normcase(_clean(child))
    p = os.path.normcase(_clean(parent))
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False

def _depth_below(child: str, root: str) -> int:
    rel = os.path.relpath(_clean(child), _clean(root))
    return 0 if rel == "." else len(Path(rel).parts)

def _is_unusable_root(p: Path) -> bool:
    if p.parent == p:
        return True
    for env in ("SystemRoot", "windir", "ProgramFiles", "ProgramFiles(x86)"):
        base = os.environ.get(env)
        if base and _is_within(str(p), base):
            return True
    return False

def workspace_roots(extra: Iterable[str] = ()) -> List[str]:
    roots: List[str] = []
    for r in (PROJECT_ROOT, Path.cwd(), *extra):
        try:
            rp = Path(_clean(str(r)))
        except OSError:
            continue
        if _is_unusable_root(rp):
            continue
        if str(rp) not in roots:
            roots.append(str(rp))
    return roots

def dedupe(cands: Sequence[Candidate], drop_missing: bool = True) -> List[Candidate]:
    best: dict = {}
    order: List[str] = []
    for c in cands:
        if drop_missing and not os.path.exists(c.path):
            continue
        key = canonical_key(c.path)
        cur = best.get(key)
        if cur is None:
            best[key] = c
            order.append(key)
        elif _pct(c.score) > _pct(cur.score):
            best[key] = c
    out = [best[k] for k in order]
    for c in out:
        c.path = _clean(c.path)
    return out

def _mark_local(cands: Sequence[Candidate], roots: Sequence[str], max_depth: int) -> None:
    for c in cands:
        c.local, c.depth = False, 99
        for r in roots:
            if _is_within(c.path, r):
                d = _depth_below(c.path, r)
                if d <= max_depth and d < c.depth:
                    c.local, c.depth = True, d

def resolve(
    cands: Sequence[Candidate],
    *,
    roots: Optional[Sequence[str]] = None,
    auto_score: float = AUTO_PICK_SCORE,
    near_margin: float = NEAR_MARGIN,
    max_depth: int = LOCAL_MAX_DEPTH,
    max_options: int = MAX_OPTIONS,
) -> Resolution:
    unique = dedupe(cands)
    if not unique:
        return Resolution("none", reason="no existing matches")
    _mark_local(unique, workspace_roots() if roots is None else roots, max_depth)
    def eff(c: Candidate) -> float:
        return _pct(c.score) + (LOCAL_BONUS if c.local else 0.0)
    ranked = sorted(unique, key=lambda c: (-eff(c), c.depth, len(c.path)))
    if len(ranked) == 1:
        return Resolution("single", ranked[0], [], "only one real match")
    top = ranked[0]
    top_raw = _pct(top.score)
    best_other_raw = max(_pct(c.score) for c in ranked[1:])
    locals_ = [c for c in ranked if c.local and _pct(c.score) >= auto_score - near_margin]
    if top.local and top_raw >= auto_score:
        if len(locals_) == 1 and top_raw >= best_other_raw - near_margin:
            return Resolution("single", top, [], "local-first: only strong match in workspace")
        if len(locals_) > 1:
            return Resolution("ambiguous", None, locals_[:max_options], "several strong matches inside workspace")
    if top_raw >= auto_score and top_raw - best_other_raw > near_margin:
        return Resolution("single", top, [], "clear winner")
    close = [c for c in ranked if top_raw - _pct(c.score) <= near_margin]
    return Resolution("ambiguous", None, close[:max_options], "distinct close matches")

def describe(c: Candidate) -> str:
    p = Path(c.path)
    return f"{p.name or str(p)} {c.kind} in {p.parent.name or str(p.parent)}"

def prompt_text(options: Sequence[Candidate]) -> str:
    lines = [f"{i}. {describe(c)}" for i, c in enumerate(options, 1)]
    return "I found more than one place for that. " + "  ".join(lines) + "  Which number?"
