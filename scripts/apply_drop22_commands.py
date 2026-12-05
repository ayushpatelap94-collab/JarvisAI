#!/usr/bin/env python
"""Drop 2.2 micro-patch for src/commands.py (idempotent). Requires Drop 2.1 to be applied first.

Adds _open_catalog_first(): launch requests for apps listed in config/app_catalog.json ("open notepad",
"notepad kholo", "vs code khol do" ...) go through the verified open_app tool. Anything else, or any failure,
falls through to the existing code, so the old blocks keep working as the fallback.

    python scripts/apply_drop22_commands.py
"""
from __future__ import annotations

import sys
from pathlib import Path

TARGET = Path(__file__).resolve().parent.parent / "src" / "commands.py"

HELPER = '''def _open_catalog_first(command):
    """Catalog apps open through the verified open_app tool. None = not a catalog launch request (or it failed),
    so the caller continues with the old handlers."""
    try:
        from .core.features import is_enabled
        if not is_enabled("open_app_first"):
            return None
        from .core.intent_lexicon import extract_open_target
        from .core.app_catalog import find_app
        target = extract_open_target(command)
        if not target or find_app(target) is None:
            return None
        from .core.results import Status
        from .core.tool_spec import execute_tool
        res = execute_tool("open_app", {"name": target})
    except Exception:
        logger.exception("catalog open failed; falling back to the old handlers")
        return None
    if res.status in (Status.OK, Status.UNVERIFIED) and res.message:
        return res.message
    return None


'''

ANCHOR_FN = "def _open_prefer_app(name):"
ANCHOR_CALL = """        _vis_res = _handle_vision_commands(_c_low)
        if _vis_res is not None:
            return _vis_res
"""
CALL = """        _app_res = _open_catalog_first(command)
        if _app_res is not None:
            return _app_res
"""


def main() -> int:
    raw = TARGET.read_bytes()
    bom = raw.startswith(b"\xef\xbb\xbf")
    text = raw.decode("utf-8-sig")
    crlf = "\r\n" in text
    s = text.replace("\r\n", "\n")
    if "def _open_catalog_first(" in s:
        print("already applied - nothing to do")
        return 0
    if ANCHOR_FN not in s:
        print("Drop 2.1 is not applied yet (apply_drop21_commands.py). Nothing modified.")
        return 1
    if s.count(ANCHOR_CALL) != 1:
        print("could not find the expected place in execute_command (file changed?). Nothing modified.")
        return 1
    backup = TARGET.with_suffix(".py.bak_drop22")
    backup.write_bytes(raw)
    s = s.replace(ANCHOR_FN, HELPER + ANCHOR_FN, 1)
    s = s.replace(ANCHOR_CALL, ANCHOR_CALL + CALL, 1)
    out = s.replace("\n", "\r\n") if crlf else s
    TARGET.write_bytes((b"\xef\xbb\xbf" if bom else b"") + out.encode("utf-8"))
    print(f"patched. Backup: {backup.name} (delete after checking).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
