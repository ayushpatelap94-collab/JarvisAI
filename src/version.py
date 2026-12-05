"""Single shared source of truth for the Jarvis desktop/Android build version."""

from __future__ import annotations

import json
from pathlib import Path

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_VERSION_FILE = _PROJECT_ROOT / "config" / "jarvis_version.json"
_FALLBACK = {
    "version": "17.2.1-dev",
    "display_version": "v17.2.1 DEV",
    "build_id": "v17.2.1-autoconnect-handshake-20260923",
    "android_version_code": 4,
}

try:
    _data = json.loads(_VERSION_FILE.read_text(encoding="utf-8"))
    if not isinstance(_data, dict):
        raise ValueError("shared version config is not an object")
except Exception:
    _data = dict(_FALLBACK)

VERSION = str(_data.get("version") or _FALLBACK["version"])
DISPLAY_VERSION = str(_data.get("display_version") or _FALLBACK["display_version"])
BUILD_ID = str(_data.get("build_id") or _FALLBACK["build_id"])
ANDROID_VERSION_CODE = int(_data.get("android_version_code") or _FALLBACK["android_version_code"])
CONSOLE_TITLE = f"JARVIS AI {DISPLAY_VERSION}"
