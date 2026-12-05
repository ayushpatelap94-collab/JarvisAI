"""Startup check: warn when a configured Groq model id no longer exists (deprecated/renamed).
Stdlib only. Call verify_models([...]) in a background thread at startup."""
from __future__ import annotations

import json
import os
import urllib.request


def list_groq_models(api_key: str, timeout: float = 5.0) -> list:
    req = urllib.request.Request(
        "https://api.groq.com/openai/v1/models",
        headers={"Authorization": f"Bearer {api_key}", "User-Agent": "JarvisAI/16"},
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return [m["id"] for m in json.loads(resp.read().decode("utf-8")).get("data", [])]


def find_missing(configured, available) -> list:
    have = set(available)
    return [m for m in configured if m not in have]


def verify_models(configured, api_key: str = "", log=print) -> list:
    key = api_key or os.environ.get("GROQ_API_KEY", "")
    if not key:
        return []
    try:
        available = list_groq_models(key)
    except Exception as e:
        log(f"[MODEL CHECK] skipped: {e}")
        return []
    missing = find_missing(configured, available)
    for m in missing:
        log(f"[MODEL CHECK] WARNING: '{m}' Groq par available nahi hai (deprecated/renamed). Config update karo.")
    return missing
