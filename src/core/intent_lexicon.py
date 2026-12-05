"""Verb lexicon for launch requests, kept in config/intent_verbs.json (defaults below, file extends them).

extract_open_target("vs code khol do") -> "vs code";  extract_open_target("open the notepad please") -> "notepad".
It only separates the verb from the target phrase. What the target MEANS is decided by the app catalog /
resolver, so a new verb or filler word is a config edit, not a code change.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
LEXICON_PATH = PROJECT_ROOT / "config" / "intent_verbs.json"

_DEFAULTS: Dict[str, List[str]] = {
    "open_prefix": ["open", "launch", "start", "run"],
    "open_suffix": ["kholo", "khol do", "khol de", "khol", "chalu karo", "chalu kar do", "chalu kar", "chalao",
                    "chala do", "open karo", "open kar do", "open kar", "start karo", "start kar do", "start kar"],
    "fillers": ["please", "jarvis", "mujhe", "zara", "the", "app", "application", "ko", "ek"],
}
_CACHE: Dict[str, object] = {"mtime": None, "data": None}


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(text or "").lower()).split())


def load_lexicon() -> Dict[str, List[str]]:
    data = {k: list(v) for k, v in _DEFAULTS.items()}
    try:
        if LEXICON_PATH.exists():
            mtime = LEXICON_PATH.stat().st_mtime
            if _CACHE["mtime"] != mtime:
                raw = json.loads(LEXICON_PATH.read_text(encoding="utf-8-sig"))
                _CACHE.update(mtime=mtime, data={k: [_norm(x) for x in v if _norm(x)]
                                                 for k, v in raw.items() if k in _DEFAULTS and isinstance(v, list)})
            for key, extra in (_CACHE["data"] or {}).items():
                data[key] = list(dict.fromkeys(data[key] + extra))
    except Exception:
        logger.exception("intent_verbs.json unreadable; using built-in defaults")
    return data


def extract_open_target(command: str) -> Optional[str]:
    """Return the target phrase of a launch request, or None when the text is not a launch request."""
    text = _norm(command)
    if not text:
        return None
    lex = load_lexicon()
    fillers = set(lex["fillers"])
    words = text.split()
    while words and words[0] in fillers:      # "jarvis open chrome", "please notepad kholo"
        words.pop(0)
    while words and words[-1] in fillers:     # "notepad kholo please"
        words.pop()
    text = " ".join(words)
    target = None
    for verb in sorted(lex["open_prefix"], key=len, reverse=True):
        if text.startswith(verb + " "):
            target = text[len(verb):].strip()
            break
    if target is None:
        for verb in sorted(lex["open_suffix"], key=len, reverse=True):
            if text.endswith(" " + verb):
                target = text[: -len(verb)].strip()
                break
    if not target:
        return None
    words = [w for w in target.split() if w not in fillers]
    return " ".join(words) or None
