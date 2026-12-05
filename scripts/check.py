#!/usr/bin/env python
"""JarvisAI quality gate (Phase 1 / S0).

Run from the project root:   python scripts/check.py

HARD rules must always be 0 (syntax errors, undefined names, secrets in source, control characters,
imports that are unbound on some code path).
RATCHET rules may never go UP compared with scripts/check_baseline.json (silent excepts, duplicate defs,
hardcoded drive paths, {call()} placeholders in non-f-strings). They can only shrink.

Useful options:
  --init-baseline      write the baseline from the current tree (first time only)
  --update-baseline    lower the baseline after you fixed things (never raises it)
  --list RULE          print every finding of one rule (e.g. --list silent_except)
  --json FILE          write a machine-readable report
  --no-pyflakes        skip pyflakes (installed with: pip install pyflakes)
  --unit               also run the unit tests (python -m unittest discover -s tests/core)
  --eval               also run the quick eval suite and compare it with tests/eval/baseline
"""
from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCAN_DIRS = ("src", "scripts", "tests")
SKIP_PARTS = {"__pycache__", ".git", ".venv", "venv", "env", "node_modules", "site-packages", "reports"}
BASELINE_PATH = ROOT / "scripts" / "check_baseline.json"

HARD_RULES = ("syntax", "control_chars", "api_key_literal", "pyflakes_undefined", "unbound_import_use")
RATCHET_RULES = ("silent_except", "duplicate_def", "hardcoded_drive_path", "placeholder_in_plain_string")

_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_KEY_RES = [
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}"),
    re.compile(r"AIza[0-9A-Za-z_\-]{30,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{30,}"),
    re.compile(r"\bghp_[A-Za-z0-9]{30,}"),
]
_DRIVE_RE = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]")
_PLACEHOLDER_RE = re.compile(r"\{[A-Za-z_][A-Za-z0-9_.]*\([^{}]*\)\}")


@dataclass
class Finding:
    rule: str
    path: str
    line: int
    msg: str


# ---------------------------------------------------------------------------
# file discovery
# ---------------------------------------------------------------------------
def py_files(root: Path = ROOT):
    out = []
    for d in SCAN_DIRS:
        base = root / d
        if not base.exists():
            continue
        for p in sorted(base.rglob("*.py")):
            if any(part in SKIP_PARTS for part in p.parts):
                continue
            out.append(p)
    return out


def rel(p: Path, root: Path = ROOT) -> str:
    try:
        return p.relative_to(root).as_posix()
    except ValueError:
        return p.as_posix()


# ---------------------------------------------------------------------------
# AST helpers
# ---------------------------------------------------------------------------
def _set_parents(tree: ast.AST) -> None:
    for node in ast.walk(tree):
        for child in ast.iter_child_nodes(node):
            child._parent = node  # type: ignore[attr-defined]


_BLOCK_TYPES = (ast.If, ast.For, ast.AsyncFor, ast.While, ast.Try, ast.With, ast.AsyncWith, ast.ExceptHandler)
_FUNC_TYPES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)
try:  # py3.11+ try/except*
    _BLOCK_TYPES = _BLOCK_TYPES + (ast.TryStar,)  # type: ignore[attr-defined]
except AttributeError:
    pass
try:  # py3.10+ match
    _BLOCK_TYPES = _BLOCK_TYPES + (ast.Match,)  # type: ignore[attr-defined]
except AttributeError:
    pass


def _iter_scope(fn, into_nested: bool):
    """Yield nodes belonging to function `fn`. Nested defs are skipped unless into_nested."""
    stack = list(ast.iter_child_nodes(fn))
    while stack:
        node = stack.pop()
        yield node
        if isinstance(node, _FUNC_TYPES) and not into_nested:
            continue
        stack.extend(ast.iter_child_nodes(node))


def _enclosing_block(node, fn):
    cur = getattr(node, "_parent", None)
    while cur is not None and cur is not fn:
        if isinstance(cur, _BLOCK_TYPES):
            return cur
        cur = getattr(cur, "_parent", None)
    return None


def _handler_defines_or_exits(handler, nm: str) -> bool:
    """True if this except-handler leaves `nm` defined, or never falls through."""
    if handler.body and isinstance(handler.body[-1], (ast.Return, ast.Raise, ast.Continue, ast.Break)):
        return True
    for node in ast.walk(handler):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            if any((a.asname or a.name).split(".")[0] == nm for a in node.names):
                return True
        if isinstance(node, ast.Name) and node.id == nm and isinstance(node.ctx, ast.Store):
            return True
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == nm:
            return True
    return False


def _try_guarantees_name(node, nm: str, fn) -> bool:
    """`try: import x / except ...: return|raise|import x again|x = None` leaves x usable after the try."""
    cur = node
    while cur is not None and cur is not fn:
        parent = getattr(cur, "_parent", None)
        if isinstance(parent, ast.Try) and cur in parent.body:
            return all(_handler_defines_or_exits(h, nm) for h in parent.handlers)
        cur = parent
    return False


def rule_unbound_import_use(tree: ast.AST, path: str):
    """A name imported inside an if/try/with/for block of a function is local to the WHOLE function.
    Using it on a path where that block did not run raises UnboundLocalError / NameError."""
    out = []
    for fn in ast.walk(tree):
        if not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        imports = defaultdict(list)
        assigned = set()
        for node in _iter_scope(fn, into_nested=False):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    nm = (a.asname or a.name).split(".")[0]
                    if nm != "*":
                        imports[nm].append(node)
            elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
                assigned.add(node.id)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                assigned.update(node.names)
        params = {a.arg for a in fn.args.args + fn.args.kwonlyargs + fn.args.posonlyargs}
        if fn.args.vararg:
            params.add(fn.args.vararg.arg)
        if fn.args.kwarg:
            params.add(fn.args.kwarg.arg)
        for nm, nodes in imports.items():
            if nm in assigned or nm in params:
                continue
            ranges = []
            for n in nodes:
                blk = _enclosing_block(n, fn)
                if blk is None or _try_guarantees_name(n, nm, fn):
                    ranges.append((n.lineno, fn.end_lineno))
                else:
                    ranges.append((n.lineno, blk.end_lineno))
            reported = set()
            for use in _iter_scope(fn, into_nested=True):
                if isinstance(use, ast.Name) and use.id == nm and isinstance(use.ctx, ast.Load):
                    if any(lo <= use.lineno <= hi for lo, hi in ranges):
                        continue
                    key = use.lineno
                    if key in reported:
                        continue
                    reported.add(key)
                    out.append(Finding(
                        "unbound_import_use", path, use.lineno,
                        f"'{nm}' is imported locally in {fn.name}() (line {nodes[0].lineno}) but used where that import may not have run",
                    ))
    return out


def rule_silent_except(tree: ast.AST, path: str):
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ExceptHandler):
            if len(node.body) == 1 and isinstance(node.body[0], (ast.Pass, ast.Continue)):
                out.append(Finding("silent_except", path, node.lineno, "except block swallows the error silently"))
    return out


def rule_duplicate_def(tree: ast.AST, path: str):
    out = []

    def scan(body):
        seen = {}
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                decos = " ".join(ast.unparse(d) for d in node.decorator_list) if node.decorator_list else ""
                if re.search(r"\.(setter|getter|deleter)\b|overload|\.register", decos):
                    continue
                if node.name in seen:
                    out.append(Finding("duplicate_def", path, node.lineno,
                                       f"'{node.name}' defined again (first at line {seen[node.name]})"))
                else:
                    seen[node.name] = node.lineno
            if isinstance(node, ast.ClassDef):
                scan(node.body)

    scan(tree.body)  # type: ignore[attr-defined]
    return out


def _is_docstring_like(node) -> bool:
    parent = getattr(node, "_parent", None)
    return isinstance(parent, ast.Expr)


def rule_strings(tree: ast.AST, path: str):
    out = []
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Constant) and isinstance(node.value, str)):
            continue
        parent = getattr(node, "_parent", None)
        if isinstance(parent, ast.JoinedStr) or _is_docstring_like(node):
            continue
        s = node.value
        if _DRIVE_RE.search(s):
            out.append(Finding("hardcoded_drive_path", path, node.lineno, f"drive-letter path in code: {s[:60]!r}"))
        if _PLACEHOLDER_RE.search(s):
            is_format = (isinstance(parent, ast.Attribute) and parent.attr == "format")
            if not is_format:
                out.append(Finding("placeholder_in_plain_string", path, node.lineno,
                                   f"looks like an f-string placeholder but string is not an f-string: {s[:60]!r}"))
    return out


# ---------------------------------------------------------------------------
# collecting
# ---------------------------------------------------------------------------
def collect(files, root: Path = ROOT):
    findings = []
    for p in files:
        rp = rel(p, root)
        raw = p.read_bytes()
        text = raw.decode("utf-8-sig", errors="replace")
        for m in _CONTROL_RE.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            findings.append(Finding("control_chars", rp, line, f"control character {m.group(0)!r} in source"))
            break  # one per file is enough
        for kre in _KEY_RES:
            km = kre.search(text)
            if km:
                line = text.count("\n", 0, km.start()) + 1
                findings.append(Finding("api_key_literal", rp, line, "secret-like key committed in source"))
                break
        try:
            tree = ast.parse(text, filename=str(p))
        except SyntaxError as e:
            findings.append(Finding("syntax", rp, e.lineno or 0, f"SyntaxError: {e.msg}"))
            continue
        try:
            compile(text, str(p), "exec", dont_inherit=True)
        except SyntaxError as e:
            findings.append(Finding("syntax", rp, e.lineno or 0, f"SyntaxError: {e.msg}"))
            continue
        _set_parents(tree)
        findings += rule_unbound_import_use(tree, rp)
        findings += rule_silent_except(tree, rp)
        findings += rule_duplicate_def(tree, rp)
        findings += rule_strings(tree, rp)
    return findings


def run_pyflakes(root: Path = ROOT):
    """Returns (findings, status). status: 'ok' | 'missing'."""
    dirs = [str(root / d) for d in SCAN_DIRS if (root / d).exists()]
    try:
        proc = subprocess.run([sys.executable, "-m", "pyflakes", *dirs], capture_output=True, text=True, timeout=300)
    except Exception as e:  # pragma: no cover
        return [], f"error: {e}"
    if "No module named pyflakes" in (proc.stderr or ""):
        return [], "missing"
    out = []
    for line in (proc.stdout or "").splitlines():
        m = re.match(r"(.+?):(\d+):(?:\d+:?)?\s*(.*)", line)
        if not m:
            continue
        path, lineno, msg = m.group(1), int(m.group(2)), m.group(3)
        low = msg.lower()
        if low.startswith("undefined name") or "referenced before assignment" in low:
            if any(part in SKIP_PARTS for part in Path(path).parts):
                continue
            out.append(Finding("pyflakes_undefined", rel(Path(path), root), lineno, msg))
    return out, "ok"


# ---------------------------------------------------------------------------
# baseline (ratchet)
# ---------------------------------------------------------------------------
def counts_from(findings):
    total = Counter()
    per_file = {r: Counter() for r in RATCHET_RULES}
    for f in findings:
        if f.rule in RATCHET_RULES:
            total[f.rule] += 1
            per_file[f.rule][f.path] += 1
    return ({r: total.get(r, 0) for r in RATCHET_RULES},
            {r: dict(per_file[r]) for r in RATCHET_RULES})


def load_baseline():
    if not BASELINE_PATH.exists():
        return None
    try:
        return json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except Exception:
        return None


def write_baseline(counts, per_file):
    data = {"created": time.strftime("%Y-%m-%d %H:%M:%S"), "counts": counts, "per_file": per_file}
    BASELINE_PATH.write_text(json.dumps(data, indent=2, sort_keys=True), encoding="utf-8")


def ratchet_violations(counts, per_file, baseline):
    bad = []
    for rule in RATCHET_RULES:
        base_total = baseline["counts"].get(rule, 0)
        if counts[rule] > base_total:
            bad.append(f"{rule}: {counts[rule]} > baseline {base_total}")
        base_files = baseline["per_file"].get(rule, {})
        for path, n in per_file[rule].items():
            if n > base_files.get(path, 0):
                bad.append(f"{rule}: {path} has {n} (baseline {base_files.get(path, 0)})")
    return bad


# ---------------------------------------------------------------------------
# main
# ---------------------------------------------------------------------------
def main(argv=None) -> int:
    global ROOT, BASELINE_PATH
    try:
        sys.stdout.reconfigure(errors="replace")  # Windows consoles with cp1252
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="JarvisAI quality gate")
    ap.add_argument("--init-baseline", action="store_true")
    ap.add_argument("--update-baseline", action="store_true")
    ap.add_argument("--force", action="store_true", help="with --init-baseline: allow hard findings")
    ap.add_argument("--list", metavar="RULE")
    ap.add_argument("--json", metavar="FILE")
    ap.add_argument("--no-pyflakes", action="store_true")
    ap.add_argument("--eval", action="store_true")
    ap.add_argument("--unit", action="store_true")
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)
    args = ap.parse_args(argv)

    root = Path(args.root)
    ROOT = root
    BASELINE_PATH = root / "scripts" / "check_baseline.json"

    t0 = time.time()
    files = py_files(root)
    findings = collect(files, root)
    pf_status = "skipped"
    if not args.no_pyflakes:
        pf, pf_status = run_pyflakes(root)
        findings += pf

    # ratchet rules judge production code (src/) only; dev tools and tests may legitimately contain such strings
    findings = [f for f in findings if f.rule in HARD_RULES or f.path.startswith("src/")]
    hard = [f for f in findings if f.rule in HARD_RULES]
    counts, per_file = counts_from(findings)

    if args.list:
        sel = [f for f in findings if f.rule == args.list]
        for f in sorted(sel, key=lambda x: (x.path, x.line)):
            print(f"{f.path}:{f.line}: {f.msg}")
        print(f"-- {len(sel)} finding(s) for rule '{args.list}'")
        return 0

    print("=" * 66)
    print("JarvisAI quality gate")
    print("=" * 66)
    print(f"files scanned: {len(files)}   pyflakes: {pf_status}")
    if pf_status == "missing":
        print("  note: pyflakes not installed (pip install pyflakes) - undefined-name check skipped")

    print("\nHARD rules (must be 0):")
    for rule in HARD_RULES:
        n = sum(1 for f in findings if f.rule == rule)
        flag = "OK  " if n == 0 else "FAIL"
        print(f"  [{flag}] {rule:22} {n}")
    for f in hard[:40]:
        print(f"      {f.path}:{f.line}: {f.msg}")
    if len(hard) > 40:
        print(f"      ... and {len(hard) - 40} more (use --list RULE)")

    baseline = load_baseline()
    print("\nRATCHET rules (may only go down):")
    ratchet_bad = []
    if args.init_baseline:
        if hard and not args.force:
            print("  refusing to create a baseline while HARD findings exist (fix them, or use --force)")
            return 1
        write_baseline(counts, per_file)
        baseline = load_baseline()
        print(f"  baseline written: {BASELINE_PATH.relative_to(root).as_posix()}")
    elif args.update_baseline and baseline:
        lowered = {r: min(counts[r], baseline['counts'].get(r, counts[r])) for r in RATCHET_RULES}
        lowered_pf = {}
        for r in RATCHET_RULES:
            old = baseline["per_file"].get(r, {})
            lowered_pf[r] = {p: min(n, old.get(p, n)) for p, n in per_file[r].items()}
        write_baseline(lowered, lowered_pf)
        baseline = load_baseline()
        print("  baseline lowered to current counts (never raised)")
    if baseline is None:
        print("  no baseline yet - run:  python scripts/check.py --init-baseline")
        for rule in RATCHET_RULES:
            print(f"  [info] {rule:28} {counts[rule]}")
    else:
        ratchet_bad = ratchet_violations(counts, per_file, baseline)
        for rule in RATCHET_RULES:
            base = baseline["counts"].get(rule, 0)
            flag = "OK  " if counts[rule] <= base else "FAIL"
            note = "" if counts[rule] == base else f"  (improved by {base - counts[rule]})" if counts[rule] < base else ""
            print(f"  [{flag}] {rule:28} {counts[rule]:4}  baseline {base}{note}")
        for line in ratchet_bad[:20]:
            print(f"      {line}")

    unit_rc = 0
    if args.unit:
        print("\nUNIT TESTS:")
        unit_rc = subprocess.call([sys.executable, "-m", "unittest", "discover", "-s", str(root / "tests" / "core")], cwd=str(root))

    eval_rc = 0
    if args.eval:
        print("\nEVAL (quick):")
        cmd = [sys.executable, str(root / "tests" / "eval" / "run.py"), "--quick"]
        base = root / "tests" / "eval" / "baseline" / "s1_baseline.json"
        if base.exists():
            cmd += ["--compare", str(base)]   # fail only if a task that passed at baseline now fails
        else:
            print("  (no eval baseline yet - run: python tests/eval/run.py --save-baseline)")
        eval_rc = subprocess.call(cmd)

    ok = (not hard) and (not ratchet_bad) and eval_rc == 0 and unit_rc == 0 and baseline is not None
    if baseline is None and not hard and not args.init_baseline:
        ok = False
    print("\n" + ("RESULT: PASS" if ok else "RESULT: FAIL") + f"   ({time.time() - t0:.1f}s)")

    if args.json:
        Path(args.json).write_text(json.dumps({
            "ok": ok,
            "hard": [f.__dict__ for f in hard],
            "counts": counts,
            "ratchet_violations": ratchet_bad,
        }, indent=2), encoding="utf-8")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
