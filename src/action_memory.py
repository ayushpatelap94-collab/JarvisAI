from __future__ import annotations
import re
import time
from copy import deepcopy
from dataclasses import dataclass
from typing import Dict, List, Optional

KEYS = ("created", "opened_file", "opened_folder", "selected", "copied", "cut",
        "deleted", "active_explorer")

@dataclass
class Reference:
    kind: str
    paths: List[str]
    reason: str

class ActionMemory:
    def __init__(self, ttl_seconds: float = 900.0):
        self.ttl = ttl_seconds
        self._d: Dict[str, tuple] = {}
        self._disambiguation = None

    def set(self, key: str, paths, source: str = "") -> None:
        if isinstance(paths, str):
            paths = [paths]
        paths = [p for p in (paths or []) if p]
        if paths:
            self._d[key] = (list(paths), time.time(), source)

    def get(self, key: str) -> List[str]:
        e = self._d.get(key)
        if not e or time.time() - e[1] > self.ttl:
            return []
        return list(e[0])

    def clear(self, key: Optional[str] = None) -> None:
        if key is None:
            self._d.clear()
            self._disambiguation = None
        else:
            self._d.pop(key, None)
            if key == "disambiguation":
                self._disambiguation = None

    def set_disambiguation(
        self,
        candidates: List[dict],
        *,
        action: str,
        expected_type: str,
        ttl_seconds: float,
    ) -> None:
        clean_candidates = [deepcopy(item) for item in candidates if isinstance(item, dict)]
        if not clean_candidates:
            self.clear("disambiguation")
            return
        self._disambiguation = {
            "candidates": clean_candidates,
            "action": str(action or ""),
            "expected_type": str(expected_type or ""),
            "expires_at": time.time() + max(0.0, float(ttl_seconds)),
        }

    def get_disambiguation(self) -> Optional[dict]:
        if not self._disambiguation:
            return None
        if time.time() > float(self._disambiguation["expires_at"]):
            self._disambiguation = None
            return None
        return deepcopy(self._disambiguation)

    def clear_disambiguation(self) -> None:
        self._disambiguation = None

    def dump(self) -> Dict[str, List[str]]:
        return {k: self.get(k) for k in KEYS if self.get(k)}

    def resolve_reference(self, text: str,
                          live_selection: Optional[List[str]] = None,
                          live_explorer_path: Optional[str] = None) -> Optional[Reference]:
        t = _norm(text)
        if _CREATED.search(t):
            p = self.get("created")
            if p:
                return Reference("items", p, "jo abhi banaya tha")
        if _DELETED.search(t):
            p = self.get("deleted")
            if p:
                return Reference("items", p, "jo abhi delete kiya tha")
        if _COPIED.search(t):
            p = self.get("cut") or self.get("copied")
            if p:
                return Reference("items", p, "jo abhi copy/cut kiya tha")
        if _HERE.search(t):
            f = live_explorer_path or (self.get("active_explorer") or [None])[0] or (self.get("opened_folder") or [None])[0]
            if f:
                return Reference("folder", [f], "current folder")
        if _THIS.search(t):
            if live_selection:
                return Reference("items", list(live_selection), "Explorer me selected")
            for key, why in (("selected", "last selected"), ("created", "abhi banayi file"),
                             ("opened_file", "abhi khuli file"), ("opened_folder", "abhi khula folder")):
                p = self.get(key)
                if p:
                    return Reference("items", p, why)
        return None

def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("?", " ").replace(",", " ")).strip()

_CREATED = re.compile(r"\b(jo|which|that)\s+(abhi\s+|just\s+|recently\s+)?(tune|tumne|aapne|you)\s+"
                      r"(banaya|banayi|bnaya|liya|li|created|made|generated|took|captured)\b"
                      r"|\b(recently|just)\s+(taken|captured|created|saved)(\s+by\s+you)?\b"
                      r"|\b(latest|recent|last)\s+screenshot\b"
                      r"|\bjo abhi bana(ya|yi)\b|\bjust created\b|\bwhich you created\b")
_DELETED = re.compile(r"\b(jo|which)\s+(abhi\s+)?delete\s+(kiya|kia|ki)\b|\bjust deleted\b|\bundo\b|\bwapas\b")
_COPIED = re.compile(r"\bjo\s+(abhi\s+)?(copy|cut)\s+(kiya|kia)\b|\bwhat i (just )?copied\b")
_HERE = re.compile(r"\b(yahan|yaha|here|is folder me|is folder mein|isi folder|this folder|current folder)\b")
_THIS = re.compile(r"\b(isko|iska|isse|ise|usko|uska)\b|\b(is|yeh|ye|this|that|wo|woh)\s+"
                   r"(file|folder|pdf|image|photo|screenshot|video|document|installer|item)\b")

_QUESTION = re.compile(r"\?|\b(kya|kyun|kyu|kaise|kaun|kitna|kitne|can you|could you|do you|"
                       r"are you|is there|what|why|how|dekh pa|dikh raha|dikh rahi|bata)\b")
_STATE = re.compile(r"\b(bana hua|bani hui|bana hai|bani hai|bana h|already|exists?|"
                    r"dikh raha|dikh rahi|dikhai de)\b")
_CREATE = re.compile(r"\b(bana\s?o|bana\s?do|bana\s?de|bana\s?dena|create|make|generate|export)\b")

def is_question(text: str) -> bool:
    return bool(_QUESTION.search(_norm(text)))

def is_imperative_create(text: str) -> bool:
    t = _norm(text)
    if _QUESTION.search(t) or _STATE.search(t):
        return False
    return bool(_CREATE.search(t))

GLOBAL_ACTION_MEMORY = ActionMemory()
