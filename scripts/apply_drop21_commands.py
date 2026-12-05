#!/usr/bin/env python
"""Drop 2.1 micro-patch for src/commands.py (idempotent).

Makes "X kholo" and "open X" try the verified open_app tool first (apps only, running window is focused, launch
is verified) and fall back to the old unified resolver when the name is not a confident app (folders, files ...).
Switch off any time with  "open_app_first": false  in config/features.json.

    python scripts/apply_drop21_commands.py
"""
from __future__ import annotations

import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parent.parent / "src" / "commands.py"

HELPER = '''# =========================================================
# APPS-FIRST OPEN  (Drop 2.1)
# =========================================================

def _open_prefer_app(name):
    """Verified open_app tool first. Returns the spoken reply, or None so the caller falls back to the old
    any-target resolver (files, folders, ambiguity messages ...)."""
    try:
        from .core.features import is_enabled
        if not is_enabled("open_app_first"):
            return None
        from .core.results import Status
        from .core.tool_spec import execute_tool
        res = execute_tool("open_app", {"name": name})
    except Exception:
        logger.exception("open_app tool failed; falling back to the unified resolver")
        return None
    if res.status in (Status.OK, Status.UNVERIFIED) and res.message:
        return res.message
    return None


'''

BANNER = "# =========================================================\n# MAIN COMMAND EXECUTOR\n"

REPL = [
    ('            return open_target(target_name, expected_type="any")\n\n    if command.startswith("open "):',
     '            return _open_prefer_app(target_name) or open_target(target_name, expected_type="any")\n\n    if command.startswith("open "):'),
    ('                result = open_target(target_name, expected_type="any")\n                if result:\n                    return result\n                return f"I could not find a safe target named {target_name}."',
     '                result = _open_prefer_app(target_name) or open_target(target_name, expected_type="any")\n                if result:\n                    return result\n                return f"I could not find a safe target named {target_name}."'),
]


def main() -> int:
    raw = TARGET.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    crlf = "\r\n" in text
    s = text.replace("\r\n", "\n")
    if "def _open_prefer_app(" in s:
        print("already applied - nothing to do")
        return 0
    if s.count(BANNER) != 1 or any(s.count(old) != 1 for old, _ in REPL):
        print("could not find the expected places in src/commands.py (file changed?). Nothing modified.")
        return 1
    backup = TARGET.with_suffix(".py.bak_drop21")
    backup.write_bytes(raw)
    s = s.replace(BANNER, HELPER + BANNER)
    for old, new in REPL:
        s = s.replace(old, new)
    out = s.replace("\n", "\r\n") if crlf else s
    data = out.encode("utf-8")
    TARGET.write_bytes((b"\xef\xbb\xbf" if bom else b"") + data)
    print(f"patched. Backup: {backup.name} (delete after checking).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
