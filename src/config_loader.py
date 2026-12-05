from __future__ import annotations

import json
import math
import os
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
REGISTRY_PATH = PROJECT_ROOT / "config" / "model_registry.json"
APP_ALIASES_PATH = PROJECT_ROOT / "config" / "app_aliases.json"
WINDOW_ALIASES_PATH = PROJECT_ROOT / "config" / "window_aliases.json"
INTENT_PATTERNS_PATH = PROJECT_ROOT / "config" / "intent_patterns.json"
SECURITY_POLICY_PATH = PROJECT_ROOT / "config" / "security_policy.json"

# Verified against Groq's model/deprecation pages (Nov 2026). Edit config/model_registry.json, not this file.
_DEFAULT_CFG = {
    "owner_name": os.environ.get("JARVIS_OWNER", "User"),
    "owner_role": "Creator & Boss of JarvisAI",
    "groq_models": {
        "chat_models": ["qwen/qwen3.8-27b", "openai/gpt-oss-20b", "openai/gpt-oss-120b"],
        "vision_models": ["qwen/qwen3.8-27b"],
        "stt_model": "whisper-large-v3-turbo",
    },
    "assistant_name": "Jarvis",
    "wake_prefixes": ["hey", "hi", "hello", "ok", "okay"],
    "wake_ack_reply": "Yes?",
    "tts_max_spoken_chars": 250,
    "tts_max_sentences": 2,
    "tts_overflow_suffix": "Full details are on your screen.",
    "tts_rate": 175,
    "tts_interrupt_key": "esc",
    "tts_interrupt_poll_sec": 0.02,
    "stt_post_tts_cooldown_sec": 1.8,
    "stt_speaking_poll_sec": 0.05,
    "stt_echo_match_threshold": 0.85,
    "stt_echo_suppression_window_sec": 8.0,
    "stt_echo_min_match_chars": 12,
    "window_switch_single_match_threshold": 0.75,
    "vision_capture_settle_ms": 120,
    "vision_black_frame_mean_threshold": 2.0,
    "vision_privacy_window_scan_limit": 200,
    "vision_capture_path": "live_screen.jpg",
    "vision_camera_capture_path": "captured_page.jpg",
}

_CACHE = {"mtime": None, "data": None}
_DOCUMENT_CACHE = {}
_STRING_SETTINGS = ("assistant_name", "wake_ack_reply", "tts_overflow_suffix", "tts_interrupt_key")
_STRING_SETTINGS += ("vision_capture_path", "vision_camera_capture_path")
_INTEGER_SETTINGS = (
    "tts_max_spoken_chars",
    "tts_max_sentences",
    "tts_rate",
    "stt_echo_min_match_chars",
    "vision_capture_settle_ms",
    "vision_privacy_window_scan_limit",
)
_FLOAT_SETTINGS = {
    "tts_interrupt_poll_sec": (0.0, None),
    "stt_post_tts_cooldown_sec": (0.0, None),
    "stt_speaking_poll_sec": (0.0, None),
    "stt_echo_match_threshold": (0.0, 1.0),
    "stt_echo_suppression_window_sec": (0.0, None),
    "window_switch_single_match_threshold": (0.0, 1.0),
    "vision_black_frame_mean_threshold": (0.0, 255.0),
}


def _deep_default() -> dict:
    return json.loads(json.dumps(_DEFAULT_CFG))


def _load_config_document(path: Path, *, required: bool) -> dict:
    if not path.exists():
        if required:
            raise RuntimeError(f"Required configuration file is missing: {path}")
        return {}
    try:
        mtime = path.stat().st_mtime
        cached = _DOCUMENT_CACHE.get(str(path))
        if cached and cached["mtime"] == mtime:
            return json.loads(json.dumps(cached["data"]))
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError(f"Configuration root must be an object: {path}")
        _DOCUMENT_CACHE[str(path)] = {"mtime": mtime, "data": data}
        return json.loads(json.dumps(data))
    except (OSError, json.JSONDecodeError, ValueError) as error:
        if required:
            raise RuntimeError(f"Could not load required configuration: {path}") from error
        raise RuntimeError(f"Could not load configuration: {path}") from error


def load_app_aliases() -> dict:
    return _load_config_document(APP_ALIASES_PATH, required=True)


def get_numbered_selection_config() -> dict:
    config = load_app_aliases().get("numbered_selection")
    if not isinstance(config, dict):
        raise RuntimeError("The numbered_selection configuration is missing or invalid")
    return config


def load_window_aliases() -> dict:
    return _load_config_document(WINDOW_ALIASES_PATH, required=False)


def load_intent_patterns() -> dict:
    return _load_config_document(INTENT_PATTERNS_PATH, required=True)


def load_security_policy() -> dict:
    return _load_config_document(SECURITY_POLICY_PATH, required=True)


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
            for key in _STRING_SETTINGS:
                value = user.get(key)
                if isinstance(value, str) and (value.strip() or key == "tts_overflow_suffix"):
                    cfg[key] = value.strip()
            prefixes = user.get("wake_prefixes")
            if isinstance(prefixes, list):
                cfg["wake_prefixes"] = [
                    str(prefix).strip()
                    for prefix in prefixes
                    if str(prefix).strip()
                ]
            for key in _INTEGER_SETTINGS:
                if key in user:
                    try:
                        cfg[key] = max(1, int(user[key]))
                    except (TypeError, ValueError, OverflowError):
                        pass
            for key, (minimum, maximum) in _FLOAT_SETTINGS.items():
                if key in user:
                    try:
                        value = float(user[key])
                        if (
                            math.isfinite(value)
                            and value >= minimum
                            and (maximum is None or value <= maximum)
                            and (
                                key not in {"tts_interrupt_poll_sec", "stt_speaking_poll_sec"}
                                or value > minimum
                            )
                        ):
                            cfg[key] = value
                    except (TypeError, ValueError, OverflowError):
                        pass
        _CACHE.update(mtime=mtime, data=cfg)
        return cfg
    except Exception:
        return _deep_default()


def get_owner_name() -> str:
    name = str(load_registry().get("owner_name") or "User").strip()
    if name.lower() == "user":
        try:
            from .creator_identity import load_private_owner_profile
            priv_name = str(load_private_owner_profile().get("owner_name") or "").strip()
            if priv_name:
                return priv_name
        except Exception:
            pass
    return name or "User"


def get_project_root_str() -> str:
    return str(PROJECT_ROOT)


def get_chat_models() -> list:
    return list(load_registry()["groq_models"]["chat_models"])


def get_vision_models() -> list:
    return list(load_registry()["groq_models"]["vision_models"])


def get_stt_model() -> str:
    return str(load_registry()["groq_models"]["stt_model"])


def get_config_value(key: str):
    return load_registry()[key]


def get_assistant_name() -> str:
    return str(get_config_value("assistant_name"))


def get_wake_prefixes() -> list:
    return list(get_config_value("wake_prefixes"))


def get_wake_ack_reply() -> str:
    return str(get_config_value("wake_ack_reply"))


def get_tts_max_spoken_chars() -> int:
    return int(get_config_value("tts_max_spoken_chars"))


def get_tts_max_sentences() -> int:
    return int(get_config_value("tts_max_sentences"))


def get_tts_overflow_suffix() -> str:
    return str(get_config_value("tts_overflow_suffix"))


def get_tts_interrupt_key() -> str:
    return str(get_config_value("tts_interrupt_key"))


def get_tts_rate() -> int:
    return int(get_config_value("tts_rate"))


def get_tts_interrupt_poll_sec() -> float:
    return float(get_config_value("tts_interrupt_poll_sec"))


def get_stt_post_tts_cooldown_sec() -> float:
    return float(get_config_value("stt_post_tts_cooldown_sec"))


def get_stt_speaking_poll_sec() -> float:
    return float(get_config_value("stt_speaking_poll_sec"))


def get_stt_echo_match_threshold() -> float:
    return float(get_config_value("stt_echo_match_threshold"))


def get_stt_echo_suppression_window_sec() -> float:
    return float(get_config_value("stt_echo_suppression_window_sec"))


def get_stt_echo_min_match_chars() -> int:
    return int(get_config_value("stt_echo_min_match_chars"))


def get_window_switch_single_match_threshold() -> float:
    return float(get_config_value("window_switch_single_match_threshold"))


def get_vision_capture_path() -> Path:
    return PROJECT_ROOT / str(get_config_value("vision_capture_path"))


def get_vision_camera_capture_path() -> Path:
    return PROJECT_ROOT / str(get_config_value("vision_camera_capture_path"))
