#!/usr/bin/env python
"""Checks whether the v4 patch set (plus the Drop 1 micro-fix) is really present in src/.

    python scripts/verify_v4.py

For every file it looks for a marker that only the fixed version has. It also warns when v4 files were
extracted into the project ROOT instead of src/ (they would silently do nothing there).
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "src"

# (file, must_contain, must_not_contain, what it fixes)
CHECKS = [
    ("config_loader.py", ['"openai/gpt-oss-20b"'], [], "model registry has safe defaults (empty defaults disable Groq)"),
    ("agent/skill_evolver.py", ['Path(get_project_root_str()) / "src"'], ['Path(r"{get_project_root_str()}'], "describe_self path is a real path"),
    ("agent/tool_router.py", ['TOOL_SCHEMAS = f"""'], [], "tool prompt is an f-string"),
    ("agent/vision_agent.py", ["_LAST_VISION_RESULT.update"], [], "screen analysis is remembered for 'iska pdf bana do'"),
    ("vision.py", ["def get_last_pdf_path()"], ["def record_vision_text"], "PDF helpers (no globals() hack)"),
    ("commands.py", ["get_last_pdf_path()", "def is_imperative_create"], ["export_last_vision_to_pdf", "get_last_pdf_path_info()\n                target_p"],
     "no local-import shadowing, PDF command uses the real exporter"),
    ("llm_client.py", ["return _get_groq_key()"], [], "one shared Groq key reader"),
    ("main.py", ["_stop_mic_at_exit", "verify_models"], [], "mic stopped at exit, model check at startup"),
    ("phone_viewer.py", [], [], "phone viewer present (phone_control launches it)"),
]
STRAY_ROOT_NAMES = ["commands.py", "config_loader.py", "vision.py", "llm_client.py", "main.py", "agent"]


def read(path: Path) -> str:
    return path.read_bytes().decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


def main() -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    bad = 0
    print(f"project root: {ROOT}")
    for rel, need, forbid, why in CHECKS:
        p = SRC / rel
        if not p.exists():
            print(f"  [MISSING] src/{rel:24} {why}")
            bad += 1
            continue
        text = read(p) if p.suffix == ".py" else ""
        missing = [m for m in need if m not in text]
        present = [m for m in forbid if m in text]
        if missing or present:
            print(f"  [OLD    ] src/{rel:24} {why}")
            bad += 1
        else:
            print(f"  [ok     ] src/{rel:24} {why}")
    strays = [n for n in STRAY_ROOT_NAMES if (ROOT / n).exists()]
    if strays:
        print(f"\n  WARNING: found {strays} in the project ROOT ({ROOT}).")
        print("  v4 files must be extracted into the src\\ folder, not the project root. Move/delete those stray copies.")
    print()
    if bad:
        print(f"RESULT: {bad} file(s) are not at v4 yet -> extract jarvis_phase1_drop1_1.zip into the project root, then run this again.")
        return 1
    print("RESULT: v4 fully present")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
