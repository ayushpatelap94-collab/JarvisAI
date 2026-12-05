"""Shared test setup: project on sys.path and the Windows layer guarded/stubbed (same guards the eval harness uses)."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for p in (str(ROOT), str(ROOT / "tests" / "eval")):
    if p not in sys.path:
        sys.path.insert(0, p)

import effects  # noqa: E402  (tests/eval/effects.py)

effects.install_global_guards(stub_windows=sys.platform != "win32")
