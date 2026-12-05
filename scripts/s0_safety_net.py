#!/usr/bin/env python
"""S0 safety net for JarvisAI Phase 1.

Run ONCE from the project root:   python scripts/s0_safety_net.py

What it does (in order):
  1. preflight (git available? src/ present?)
  2. makes sure .gitignore keeps secrets and personal data OUT of git
  3. zip backup next to the project folder (not inside it)
  4. git init (if needed) + local git identity
  5. writes the quality-gate baseline (scripts/check.py --init-baseline)
  6. shows what will be committed and asks you to confirm
  7. commit + tag `pre-phase1`   <- your rollback point

Rollback later:   git reset --hard pre-phase1      (throws away everything after the tag)
                  git checkout pre-phase1 -- src   (restores only src/)

Options: --dry-run (print only) | --yes (no questions) | --no-backup | --include-env | --retag | --reset-baseline
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

GITIGNORE_MARK = "# --- JarvisAI Phase 1 (managed by s0_safety_net.py) ---"
GITIGNORE_LINES = [
    "# secrets",
    ".env",
    ".env.*",
    "*.key",
    "*.pem",
    "# personal data and runtime state",
    "src/memory.json",
    "src/conversation_history.json",
    "data/",
    "logs/",
    "models/",
    "*.pkl",
    "*.npy",
    "*.npz",
    "*.db",
    "*.sqlite",
    "*.sqlite3",
    "*.wav",
    "# python",
    "__pycache__/",
    "*.pyc",
    ".venv/",
    "venv/",
    "# eval output (baseline/ is tracked on purpose)",
    "tests/eval/reports/",
    "tests/eval/.sandbox/",
]

# directories we never walk into (big or regenerable); code rollback does not need them
BACKUP_SKIP_DIRS = {"__pycache__", ".git", "logs", ".venv", "venv", "env", "node_modules", "data", "models",
                    ".sandbox", "reports", "site-packages", ".idea", ".vscode"}
BACKUP_MAX_FILE_MB = 50
SUSPICIOUS_NAMES = ("password", "passwd", "secret", "token", "credential", "face", "voice", "embedding", "id_rsa")
BIG_FILE_BYTES = 5 * 1024 * 1024
TAG = "pre-phase1"


def say(msg: str = "") -> None:
    print(msg, flush=True)


def run(cmd, check=True, dry=False, cwd=ROOT):
    shown = " ".join(str(c) for c in cmd)
    if dry:
        say(f"  [dry-run] {shown}")
        return subprocess.CompletedProcess(cmd, 0, "", "")
    proc = subprocess.run(cmd, cwd=str(cwd), capture_output=True, text=True)
    if check and proc.returncode != 0:
        say(f"  ERROR running: {shown}")
        say((proc.stdout or "") + (proc.stderr or ""))
        raise SystemExit(1)
    return proc


def have_git() -> bool:
    try:
        return subprocess.run(["git", "--version"], capture_output=True).returncode == 0
    except FileNotFoundError:
        return False


def ensure_gitignore(dry: bool) -> None:
    path = ROOT / ".gitignore"
    existing = path.read_text(encoding="utf-8") if path.exists() else ""
    if GITIGNORE_MARK in existing:
        say("  .gitignore already managed - ok")
        return
    block = "\n" + GITIGNORE_MARK + "\n" + "\n".join(GITIGNORE_LINES) + "\n"
    if dry:
        say("  [dry-run] would add Phase 1 block to .gitignore")
        return
    path.write_text(existing + block, encoding="utf-8")
    say("  .gitignore updated (secrets, personal data, logs, data/ are ignored)")


def make_backup(include_env: bool, dry: bool, max_mb: int = BACKUP_MAX_FILE_MB, include_data: bool = False) -> None:
    stamp = time.strftime("%Y%m%d_%H%M%S")
    target = ROOT.parent / f"{ROOT.name}_backup_pre-phase1_{stamp}.zip"
    skip_dirs = set(BACKUP_SKIP_DIRS)
    if include_data:
        skip_dirs -= {"data", "models"}
    if dry:
        say(f"  [dry-run] would write backup: {target}")
        return
    count, skipped_big, skipped_dirs = 0, [], set()
    started = time.time()
    try:
        with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
            for dirpath, dirnames, filenames in os.walk(ROOT):
                kept = []
                for d in dirnames:           # prune IN PLACE so os.walk never enters heavy folders
                    if d in skip_dirs:
                        skipped_dirs.add(d)
                    else:
                        kept.append(d)
                dirnames[:] = kept
                for name in filenames:
                    p = Path(dirpath) / name
                    if not include_env and name == ".env":
                        continue
                    try:
                        size = p.stat().st_size
                    except OSError:
                        continue
                    if size > max_mb * 1024 * 1024:
                        skipped_big.append(f"{p.relative_to(ROOT).as_posix()} ({size // (1024 * 1024)} MB)")
                        continue
                    zf.write(p, p.relative_to(ROOT).as_posix())
                    count += 1
                    if count % 200 == 0:
                        say(f"    ... {count} files ({time.time() - started:.0f}s)")
    except KeyboardInterrupt:
        try:
            target.unlink()
        except OSError:
            pass
        say("  interrupted - partial backup removed. Re-run, or use --no-backup and make your own copy.")
        raise SystemExit(130)
    say(f"  backup written: {target}  ({count} files, {target.stat().st_size // 1024} KB, {time.time() - started:.0f}s)")
    if skipped_dirs:
        say(f"  not backed up (heavy/regenerable folders): {', '.join(sorted(skipped_dirs))}   (use --include-data to add data/ and models/)")
    for item in skipped_big[:8]:
        say(f"  skipped big file: {item}")
    if not include_env:
        say("  note: .env was NOT included (secrets). Keep your own copy of it.")


def ensure_repo(dry: bool) -> None:
    if (ROOT / ".git").exists():
        say("  git repo already exists - ok")
    else:
        run(["git", "init"], dry=dry)
        say("  git init done" if not dry else "  [dry-run] git repo would be created")
    name = run(["git", "config", "user.name"], check=False, dry=dry).stdout.strip()
    email = run(["git", "config", "user.email"], check=False, dry=dry).stdout.strip()
    if not name:
        run(["git", "config", "user.name", "Jarvis Dev"], dry=dry)
    if not email:
        run(["git", "config", "user.email", "jarvis-dev@localhost"], dry=dry)


def verify_secrets_ignored(dry: bool) -> None:
    if dry:
        return
    env = ROOT / ".env"
    if env.exists():
        ok = run(["git", "check-ignore", "-q", ".env"], check=False).returncode == 0
        if not ok:
            say("  ABORT: .env is not ignored by git. Fix .gitignore first.")
            raise SystemExit(1)
        tracked = run(["git", "ls-files", ".env"], check=False).stdout.strip()
        if tracked:
            say("  ABORT: .env is already tracked by git. Run: git rm --cached .env  and commit, then re-run.")
            raise SystemExit(1)
    say("  secrets check passed (.env is ignored and untracked)")


def preview_commit(assume_yes: bool, dry: bool) -> None:
    if dry:
        say("  [dry-run] would stage everything and show a summary")
        return
    run(["git", "add", "-A"])
    files = [f for f in run(["git", "diff", "--cached", "--name-only"]).stdout.splitlines() if f.strip()]
    say(f"  files to be committed: {len(files)}")
    tops = {}
    for f in files:
        top = f.split("/")[0]
        tops[top] = tops.get(top, 0) + 1
    for k, v in sorted(tops.items(), key=lambda kv: -kv[1])[:8]:
        say(f"    {k:28} {v}")
    flagged = []
    for f in files:
        p = ROOT / f
        low = f.lower()
        name_hit = (not low.endswith((".py", ".md", ".json"))) and any(s in low for s in SUSPICIOUS_NAMES)
        if name_hit or (p.exists() and p.stat().st_size > BIG_FILE_BYTES):
            flagged.append(f)
    if flagged:
        say("  CHECK THESE (sensitive-looking name or > 5 MB):")
        for f in flagged[:15]:
            say(f"    {f}")
    if not assume_yes:
        answer = input("  Commit these files and create the rollback tag? [y/N] ").strip().lower()
        if answer != "y":
            run(["git", "reset", "-q"])
            say("  cancelled - nothing committed. Add entries to .gitignore and run again.")
            raise SystemExit(1)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--yes", action="store_true")
    ap.add_argument("--no-backup", action="store_true")
    ap.add_argument("--include-env", action="store_true")
    ap.add_argument("--retag", action="store_true")
    ap.add_argument("--reset-baseline", action="store_true")
    ap.add_argument("--include-data", action="store_true", help="also back up data/ and models/ (can be large)")
    ap.add_argument("--max-file-mb", type=int, default=BACKUP_MAX_FILE_MB)
    ap.add_argument("--root", default=None, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    global ROOT
    if args.root:
        ROOT = Path(args.root).resolve()

    say("== S0 safety net ==")
    say("1) preflight")
    if not have_git():
        say("  git is not installed. Install Git for Windows (https://git-scm.com) and re-run.")
        return 1
    if not (ROOT / "src").exists():
        say(f"  src/ not found under {ROOT}. Run this from the JarvisAI project root.")
        return 1
    say(f"  project root: {ROOT}")

    say("2) .gitignore")
    ensure_gitignore(args.dry_run)

    say("3) backup")
    if args.no_backup:
        say("  skipped (--no-backup)")
    else:
        make_backup(args.include_env, args.dry_run, args.max_file_mb, args.include_data)

    say("4) git repo")
    ensure_repo(args.dry_run)
    verify_secrets_ignored(args.dry_run)

    say("5) quality-gate baseline")
    check = ROOT / "scripts" / "check.py"
    baseline_file = ROOT / "scripts" / "check_baseline.json"
    if baseline_file.exists() and not args.reset_baseline:
        say("  baseline already exists - kept (so the ratchet cannot be reset by accident; use --reset-baseline to rebuild)")
    elif check.exists():
        if args.dry_run:
            say("  [dry-run] would run: python scripts/check.py --init-baseline")
        else:
            proc = subprocess.run([sys.executable, str(check), "--init-baseline", "--root", str(ROOT)],
                                  cwd=str(ROOT), capture_output=True, text=True)
            say(proc.stdout.rstrip())
            if proc.returncode != 0:
                say("  baseline was NOT written because hard findings exist. Fix them first (see list above).")
                return 1
    else:
        say("  scripts/check.py missing - skipped")

    say("6) review what will be committed")
    preview_commit(args.yes, args.dry_run)

    say("7) commit + tag")
    if args.dry_run:
        say(f"  [dry-run] git commit + git tag -a {TAG}")
        return 0
    has_tag = run(["git", "tag", "-l", TAG], check=False).stdout.strip() == TAG
    if has_tag and not args.retag:
        say(f"  tag '{TAG}' already exists - keeping the old rollback point (use --retag to move it)")
        run(["git", "commit", "-q", "--allow-empty", "-m", "S0: re-run safety net"], check=False)
    else:
        run(["git", "commit", "-q", "--allow-empty", "-m", "S0: baseline before Phase 1"])
        run(["git", "tag", "-a", "-f", TAG, "-m", "State before Phase 1 foundations"])
        say(f"  committed and tagged '{TAG}'")
    say("")
    say("DONE. Rollback anytime:  git reset --hard pre-phase1   (or: git checkout pre-phase1 -- src)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
