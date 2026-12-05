#!/usr/bin/env python
"""One-time micro-fix for src/commands.py (the only existing file Drop 1 touches).

`is_imperative_create` was imported inside a try-block together with another import. If that block failed
early, the later "make a PDF of the screen" handler would crash with UnboundLocalError. This hoists the import
into its own guarded block. Idempotent: running it twice is harmless.

    python scripts/apply_fix_commands.py
"""
from __future__ import annotations

import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parent.parent / "src" / "commands.py"

OLD = """    try:
        from .live_os_router import handle_live_os_command
        from .action_memory import is_imperative_create
        live_os_reply"""

NEW = """    try:
        from .action_memory import is_imperative_create
    except Exception:  # keep the name defined on every path (used by the PDF handler below)
        def is_imperative_create(_text):
            return False
    try:
        from .live_os_router import handle_live_os_command
        live_os_reply"""


def main() -> int:
    raw = TARGET.read_bytes()
    had_bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    crlf = "\r\n" in text
    norm = text.replace("\r\n", "\n")
    if NEW in norm:
        print("already applied - nothing to do")
        return 0
    if norm.count(OLD) != 1:
        print("could not find the expected block in src/commands.py (file changed?). Nothing modified.")
        print("Send me the lines around 'from .live_os_router import handle_live_os_command' and I will adapt the fix.")
        return 1
    backup = TARGET.with_suffix(".py.bak_drop1")
    backup.write_bytes(raw)
    out = norm.replace(OLD, NEW)
    if crlf:
        out = out.replace("\n", "\r\n")
    data = out.encode("utf-8")
    if had_bom:
        data = b"\xef\xbb\xbf" + data
    TARGET.write_bytes(data)
    print(f"fixed. Backup saved as {backup.name} (delete it after checking).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
