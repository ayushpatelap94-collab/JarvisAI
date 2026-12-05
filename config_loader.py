from __future__ import annotations

import json
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = PROJECT_ROOT / "config" / "model_registry.json"

# Verified against Groq's model/deprecation pages (Nov 2026). Edit config/model_registry.json, not this file.
_DEFAULT_CFG = {
    "owner_name": os.environ.get("JARVIS_OWNER", "User"),
    "owner_role": "Creator & Boss of JarvisAI",
    "groq_models": {
        "chat_models": ["qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"],
        "vision_models": ["qwen/qwen3.8-27b"],
        "stt_model": "whisper-large-v3-turbo",
    },
}

_CACHE = {"mtime": None, "data": None}


def _deep_default() -> dict:
    return json.loads(json.dumps(_DEFAULT_CFG))


def load_registry() -> dict:
    """Registry file overrides defaults key by key; empty/missing values fall back to defaults. Cached by mtime."""
    try:
        if not REGISTRY_PATH.exists():
            try:
                REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)
                REGISTRY_PATH.write_text(json.dumps(_DEFAULT_CFG, indent=2, ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass
            return _deep_default()
        mtime = REGISTRY_PATH.stat().st_mtime
        if _CACHE["mtime"] == mtime and _CACHE["data"] is not None:
            return _CACHE["data"]
        user = json.loads(REGISTRY_PATH.read_text(encoding="utf-8-sig"))
        cfg = _deep_default()
        if isinstance(user, dict):
            for k in ("owner_name", "owner_role"):
                if user.get(k):
                    cfg[k] = str(user[k])
            gm = user.get("groq_models")
            if isinstance(gm, dict):
                for k in ("chat_models", "vision_models"):
                    if isinstance(gm.get(k), list) and gm[k]:
                        cfg["groq_models"][k] = [str(x) for x in gm[k]]
                if gm.get("stt_model"):
                    cfg["groq_models"]["stt_model"] = str(gm["stt_model"])
        _CACHE.update(mtime=mtime, data=cfg)
        return cfg
    except Exception:
        return _deep_default()


def get_owner_name() -> str:
    return str(load_registry().get("owner_name") or "User")


def get_project_root_str() -> str:
    return str(PROJECT_ROOT)


def get_chat_models() -> list:
    return list(load_registry()["groq_models"]["chat_models"])


def get_vision_models() -> list:
    return list(load_registry()["groq_models"]["vision_models"])


def get_stt_model() -> str:
    return str(load_registry()["groq_models"]["stt_model"])
