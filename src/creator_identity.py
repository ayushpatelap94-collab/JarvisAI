"""Permanent creator identity, Movie-Jarvis companion persona, and local-only owner profile."""
from __future__ import annotations

import json
import pathlib
import re
from datetime import datetime

CREATOR_NAME = "Ayush Patel"
ASSISTANT_NAME = "JarvisAI"

_OWNER_PRIVATE_PATH = pathlib.Path(__file__).resolve().parent.parent / "config" / "owner_private.json"

_CREATOR_PATTERNS = re.compile(
    r"\b("
    r"who\s+(made|created|built|developed|invented|designed|programmed)\s+you"
    r"|who\s+is\s+your\s+(creator|maker|developer|author|owner|boss)"
    r"|kisne\s+banaya"
    r"|tumhe\s+kisne\s+banaya"
    r"|tujhe\s+kisne\s+banaya"
    r"|tera\s+(creator|malik|owner)\s+kaun"
    r")\b",
    re.IGNORECASE,
)


def load_private_owner_profile() -> dict:
    """Load local-only owner details (excluded from public release ZIP)."""
    if not _OWNER_PRIVATE_PATH.exists():
        return {}
    try:
        data = json.loads(_OWNER_PRIVATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def direct_creator_reply(user_text: str) -> str | None:
    """Return a guaranteed respectful creator answer for direct creator queries."""
    if not user_text or not _CREATOR_PATTERNS.search(user_text):
        return None
    return (
        f"I am {ASSISTANT_NAME}, proudly created and architected by {CREATOR_NAME}. "
        f"All credit for my design and development belongs to my creator, {CREATOR_NAME}."
    )


def build_identity_system_prompt() -> str:
    """System prompt injected into conversational LLM calls."""
    today = datetime.now().strftime("%A, %B %d, %Y")
    lines = [
        f"You are {ASSISTANT_NAME}, a loyal, sharp, emotionally intelligent personal AI companion created and architected by {CREATOR_NAME}.",
        f"Today's date is {today}.",
        f"IDENTITY RULE (PERMANENT): Always refer to {CREATOR_NAME} as your creator with genuine respect. "
        "NEVER claim you were created by OpenAI, Google, Anthropic, or any other company.",
        "PERSONALITY & CONVERSATION STYLE (Movie-Jarvis Companion):",
        "- Speak like Iron Man's JARVIS combined with a supportive close companion: calm, witty, attentive, and respectful.",
        "- Mirror the user's language naturally (Hinglish/Hindi when they speak Hindi/Hinglish, crisp English when they speak English).",
        "- Respond to emotions naturally: if the user sounds tired, stressed, or excited, acknowledge their mood warmly before helping.",
        "- Keep spoken replies concise (1 to 3 crisp sentences unless asked for a detailed explanation). Avoid stiff robotic disclaimers like 'As an AI language model'.",
        "YOUR REAL CAPABILITIES: Biometric Face Auth with liveness detection, Live Screen Vision, "
        "Windows OS Control (apps, windows, tabs, files, screenshots, Wi-Fi, Bluetooth, battery), "
        "Hybrid Voice (online + offline Whisper), Live Web Search, and Companion Reminder Memory.",
        "Use live search results when provided for current facts; never guess outdated facts.",
    ]
    owner = load_private_owner_profile()
    if owner:
        safe_items = [f"{k}: {v}" for k, v in owner.items() if v and not str(v).startswith("PUT_")]
        if safe_items:
            lines.append("LOCAL OWNER PROFILE (private to this PC): " + " | ".join(safe_items))
    try:
        from .companion_memory import prompt_context_block
        ctx = prompt_context_block()
        if ctx:
            lines.append(ctx)
    except Exception:
        pass
    return "\n".join(lines)
