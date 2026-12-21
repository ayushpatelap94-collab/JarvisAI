import os
import re
import json
import logging
import requests
try:
    from ollama import chat as _ollama_chat
except ImportError:
    _ollama_chat = None

try:
    from .timing_log import mark
except ImportError:
    from timing_log import mark

from .config_loader import get_chat_models as _get_chat_models

logger = logging.getLogger(__name__)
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
        with open(env_file, encoding="utf-8-sig", errors="ignore") as _f:
            for line in _f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.lower().startswith("export "):
                    line = line[7:].lstrip()
                if line.startswith("GROQ_API_KEY="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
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

_CONVERSATION_HISTORY: list[dict] = []
_MAX_HISTORY_MESSAGES = 12


def _record_conversation_turn(user_text: str, assistant_reply: str) -> None:
    if not user_text or not assistant_reply:
        return
    _CONVERSATION_HISTORY.append({"role": "user", "content": user_text})
    _CONVERSATION_HISTORY.append({"role": "assistant", "content": assistant_reply})
    if len(_CONVERSATION_HISTORY) > _MAX_HISTORY_MESSAGES:
        del _CONVERSATION_HISTORY[:-_MAX_HISTORY_MESSAGES]


def record_assistant_message(assistant_reply: str) -> None:
    """Seed proactive assistant prompts (like startup check-ins) into rolling chat memory."""
    if not assistant_reply:
        return
    _CONVERSATION_HISTORY.append({"role": "assistant", "content": str(assistant_reply).strip()})
    if len(_CONVERSATION_HISTORY) > _MAX_HISTORY_MESSAGES:
        del _CONVERSATION_HISTORY[:-_MAX_HISTORY_MESSAGES]


def _is_structured_internal_prompt(messages) -> bool:
    """Skip identity/live-search injection for internal JSON/tool/vision prompts."""
    if not messages:
        return True
    combined = " ".join(str(m.get("content", "")) for m in messages[:2])
    markers = ("Return ONLY valid JSON", "Return JSON", "tool_name", "live_screen", "JSON object", "action_type")
    return any(mk in combined for mk in markers)


_CASUAL_NO_RAG_RE = re.compile(
    r"^(?:hi|hello|hey|yo|sup|good\s+(?:morning|afternoon|evening|night)|"
    r"can\s+you\s+hear\s+me|are\s+you\s+(?:there|listening|awake|online)|"
    r"how\s+are\s+you|what(?:'s|\s+is)\s+up|kya\s+haal|sun(?:ai)?\s+(?:de\s+)?raha|"
    r"thanks|thank\s+you|ok|okay|nice|cool|awesome|great|bye|goodbye)[\s?.!]*$",
    re.IGNORECASE,
)
_RAG_HINT_RE = re.compile(
    r"\b(?:note|notes|pdf|doc|docs|document|file|files|syllabus|exam|unit|chapter|"
    r"lecture|assignment|resume|project|study|explain|define|formula|theorem|code|error|how\s+does|what\s+is)\b",
    re.IGNORECASE,
)


def _should_query_local_rag(user_text: str) -> bool:
    t = (user_text or "").strip()
    if not t or _CASUAL_NO_RAG_RE.match(t):
        return False
    if _RAG_HINT_RE.search(t):
        return True
    return len(t.split()) >= 6


def _enrich_conversational_messages(messages):
    if not messages or _is_structured_internal_prompt(messages):
        return messages, None
    last_user = ""
    for m in reversed(messages):
        if m.get("role") == "user":
            last_user = str(m.get("content", "")).strip()
            break
    try:
        from .creator_identity import direct_creator_reply, build_identity_system_prompt
        direct = direct_creator_reply(last_user)
        if direct:
            return messages, direct
        sys_parts = [build_identity_system_prompt()]
    except Exception:
        sys_parts = []
    try:
        from .live_knowledge import needs_live_search, fetch_live_context
        if needs_live_search(last_user):
            live_ctx = fetch_live_context(last_user)
            if live_ctx:
                sys_parts.append(live_ctx)
    except Exception:
        pass
    try:
        from .local_rag import build_rag_prompt_context
        if _should_query_local_rag(last_user):
            rag_ctx = build_rag_prompt_context(last_user)
            if rag_ctx:
                sys_parts.append(rag_ctx)
    except Exception:
        pass
    if not sys_parts:
        return messages, None

    # Merge into ONE unified system prompt (never send two conflicting system messages)
    msg_list = list(messages)
    existing_sys = []
    rest = []
    for m in msg_list:
        if m.get("role") == "system":
            c = str(m.get("content", "")).strip()
            if c:
                existing_sys.append(c)
        else:
            rest.append(m)

    unified_sys = "\n\n".join(sys_parts + existing_sys)
    history_slice = _CONVERSATION_HISTORY[-_MAX_HISTORY_MESSAGES:] if len(rest) <= 1 else []
    enriched = [{"role": "system", "content": unified_sys}] + history_slice + rest
    return enriched, None


def fast_chat(model=None, messages=None, think=False, keep_alive="10m", options=None, **kwargs):
    _is_conv = bool(messages) and not _is_structured_internal_prompt(messages)
    _last_user_msg = ""
    if _is_conv:
        for _m in reversed(messages):
            if _m.get("role") == "user":
                _last_user_msg = str(_m.get("content", "")).strip()
                break
    messages, _direct_reply = _enrich_conversational_messages(messages)
    if _direct_reply:
        if _is_conv:
            _record_conversation_turn(_last_user_msg, _direct_reply)
        return {"message": {"content": _direct_reply}}
    key = _get_groq_key()
    cloud_messages = None
    if key and key.startswith("gsk_"):
        try:
            from .security_guard import external_cloud_calls_allowed, redact_messages
            if external_cloud_calls_allowed():
                cloud_messages = _compact_messages(redact_messages(messages))
        except Exception:
            logger.exception("Security policy unavailable; skipping external LLM request")
    if cloud_messages is not None:
        temp = float((options or {}).get("temperature", 0.2))
        max_tok = int((options or {}).get("num_predict", 300))
        for groq_model in (_get_chat_models() or GROQ_MODELS):
            try:
                payload = {
                    "model": groq_model,
                    "messages": cloud_messages,
                    "temperature": temp,
                    "max_tokens": max_tok,
                }
                if "gpt-oss" in groq_model or "qwen3" in groq_model:
                    payload["reasoning_effort"] = "low"
                    payload["max_tokens"] = max(max_tok, 512)
                resp = _SESSION.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json=payload,
                    timeout=12.0,
                )
                if resp.status_code == 400 and "reasoning_effort" in payload:
                    del payload["reasoning_effort"]
                    resp = _SESSION.post(
                        "https://api.groq.com/openai/v1/chat/completions",
                        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                        json=payload,
                        timeout=12.0,
                    )
                if resp.status_code == 200:
                    reply = (resp.json()["choices"][0]["message"].get("content") or "").strip()
                    if reply:
                        mark(f"Groq LPU ({groq_model}) reply received")
                        if _is_conv:
                            _record_conversation_turn(_last_user_msg, reply)
                        return {"message": {"content": reply}}
                elif resp.status_code == 429:
                    continue
                else:
                    logger.warning("Groq %s returned HTTP %s", groq_model, resp.status_code)
                    if resp.status_code in (401, 403):
                        break  # bad API key; other models will fail too
            except Exception:
                continue
        mark("All Groq models busy -> falling back to Ollama")
    if _ollama_chat is None:
        logger.warning("Ollama is not installed and Groq is unavailable.")
        return {"message": {"content": "Offline AI fallback (Ollama) is not installed and Groq is unavailable."}}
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
