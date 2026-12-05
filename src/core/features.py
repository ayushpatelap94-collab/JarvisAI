"""Feature flags for Phase 1 rollout. Flip a flag in config/features.json to enable a new component;
flip it back to restore the old behavior (this is the rollback switch)."""
from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
FEATURES_PATH = PROJECT_ROOT / "config" / "features.json"

_DEFAULTS = {
    "permissions_enforce": False,
    "audit": False,
    "router_v2": False,
    "privacy_gate": False,
    "tools_v2": False,
    "open_app_first": True,   # apps-first resolution for "X kholo" / "open X" (falls back to the old resolver)
}

_CACHE = {"mtime": None, "data": None}


def load_features() -> dict:
    """Defaults overridden by config/features.json. Missing or corrupt file means defaults. Cached by mtime."""
    try:
        if not FEATURES_PATH.exists():
            return dict(_DEFAULTS)
        mtime = FEATURES_PATH.stat().st_mtime
        if _CACHE["mtime"] == mtime and _CACHE["data"] is not None:
            return dict(_CACHE["data"])
        raw = json.loads(FEATURES_PATH.read_text(encoding="utf-8-sig"))
        merged = dict(_DEFAULTS)
        if isinstance(raw, dict):
            for key, value in raw.items():
                if isinstance(value, bool):
                    merged[str(key)] = value
        _CACHE.update(mtime=mtime, data=merged)
        return dict(merged)
    except Exception:
        return dict(_DEFAULTS)


def is_enabled(name: str) -> bool:
    return bool(load_features().get(name, False))
