import os
import re
import json
import requests
from ollama import chat as _ollama_chat

try:
    from .timing_log import mark
except ImportError:
    from timing_log import mark

from .config_loader import get_chat_models as _get_chat_models
GROQ_MODELS = _get_chat_models()
OLLAMA_FALLBACK_MODEL = "qwen3:8b"
_GROQ_KEY = None
_SESSION = requests.Session()

def _get_groq_key():
    global _GROQ_KEY
    if _GROQ_KEY:
        return _GROQ_KEY
    env_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".env")
    if os.path.exists(env_file):
        for line in open(env_file, encoding="utf-8-sig", errors="ignore"):
            line = line.strip()
            if "GROQ_API_KEY=" in line:
                val = line.split("GROQ_API_KEY=", 1)[1].strip().strip('"').strip("'")
                if val.startswith("gsk_"):
                    _GROQ_KEY = val
                    return _GROQ_KEY
    _GROQ_KEY = os.environ.get("GROQ_API_KEY", "").strip()
    return _GROQ_KEY

def _compact_messages(messages):
    if not messages:
        return []
    nl = chr(10)
    out = []
    for m in messages:
        content = m.get("content", "")
        if m.get("role") == "system" and len(content) > 1500:
            content = re.sub(r"={10,}", "", content)
            content = nl.join([ln.strip() for ln in content.splitlines() if ln.strip()])
        out.append({"role": m.get("role", "user"), "content": content.strip()})
    return out

def fast_chat(model=None, messages=None, think=False, keep_alive="10m", options=None, **kwargs):
    key = _get_groq_key()
    if key and key.startswith("gsk_"):
        compacted = _compact_messages(messages)
        temp = float((options or {}).get("temperature", 0.2))
        max_tok = int((options or {}).get("num_predict", 300))
        for groq_model in GROQ_MODELS:
            try:
                payload = {
                    "model": groq_model,
                    "messages": compacted,
                    "temperature": temp,
                    "max_tokens": max_tok,
                }
                if "gpt-oss" in groq_model or "qwen3" in groq_model:
                    payload["reasoning_effort"] = "low"
                resp = _SESSION.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=payload,
                    timeout=5.0,
                )
                if resp.status_code == 400 and "reasoning_effort" in payload:
                    del payload["reasoning_effort"]
                    resp = _SESSION.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json=payload,
                        timeout=5.0,
                    )
                if resp.status_code == 200:
                    reply = (resp.json()["choices"][0]["message"].get("content") or "").strip()
                    if reply:
                        mark(f"Groq LPU ({groq_model}) reply received")
                        return {"message": {"content": reply}}
                elif resp.status_code == 429:
                    continue
            except Exception:
                continue
        mark("All Groq models busy -> falling back to Ollama")
    return _ollama_chat(
        model=model or OLLAMA_FALLBACK_MODEL,
        messages=messages,
        think=think,
        keep_alive=keep_alive,
        options=options,
        **kwargs
    )


def get_groq_api_key() -> str:
    """Single shared Groq key reader (env var or .env)."""
    return _get_groq_key()
