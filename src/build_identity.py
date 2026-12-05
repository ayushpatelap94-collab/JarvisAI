"""Build/source identity helpers for reproducible Jarvis real-device audits."""

from __future__ import annotations

import hashlib
import platform
import sys
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from .version import BUILD_ID, DISPLAY_VERSION, VERSION

SRC_DIR = Path(__file__).resolve().parent


@lru_cache(maxsize=1)
def source_fingerprint() -> str:
    """Return a deterministic SHA-256 fingerprint of current runtime Python source."""
    digest = hashlib.sha256()
    for path in sorted(SRC_DIR.glob("*.py"), key=lambda item: item.name.lower()):
        digest.update(path.name.encode("utf-8"))
        digest.update(b"\0")
        digest.update(path.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def runtime_identity() -> dict:
    return {
        "desktop_version": VERSION,
        "display_version": DISPLAY_VERSION,
        "build_id": BUILD_ID,
        "source_sha256": source_fingerprint(),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "reported_at": datetime.now(timezone.utc).isoformat(),
    }
