"""App catalog: what used to be hard-coded per-app blocks in commands.py, as editable data
(config/app_catalog.json). Launch values come ONLY from this file, never from the user's words, so a spoken
phrase can never become a shell command.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path, PureWindowsPath
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, ValidationError, model_validator

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = PROJECT_ROOT / "config" / "app_catalog.json"
_CACHE: Dict[str, Any] = {"mtime": None, "data": []}


class LaunchSpec(BaseModel):
    type: Literal["exec", "shell", "uri"]
    args: List[str] = Field(default_factory=list)     # exec: argv list, run without a shell
    command: str = ""                                  # shell: fixed command line from this file
    uri: str = ""                                      # uri: opened with the OS default handler

    @model_validator(mode="after")
    def _complete(self):
        needed = {"exec": bool(self.args), "shell": bool(self.command.strip()), "uri": bool(self.uri.strip())}
        if not needed[self.type]:
            raise ValueError(f"launch type '{self.type}' needs its value")
        return self


class AppEntry(BaseModel):
    name: str
    aliases: List[str] = Field(default_factory=list)
    launch: LaunchSpec
    exe: List[str] = Field(default_factory=list)              # process exe names of its windows
    title_exact: List[str] = Field(default_factory=list)      # windows whose whole title equals one of these
    title_contains: List[str] = Field(default_factory=list)   # windows whose title contains one of these
    reuse_window: bool = True                                 # True: focus a running window instead of launching again

    @model_validator(mode="after")
    def _has_identity(self):
        if not (self.exe or self.title_exact or self.title_contains):
            raise ValueError("entry needs exe, title_exact or title_contains so its window can be recognised")
        return self


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", str(text or "").lower()).split())


def load_catalog() -> List[AppEntry]:
    try:
        if not CATALOG_PATH.exists():
            return []
        mtime = CATALOG_PATH.stat().st_mtime
        if _CACHE["mtime"] == mtime:
            return list(_CACHE["data"])
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8-sig"))
        entries: List[AppEntry] = []
        for item in raw.get("apps", []):
            try:
                entries.append(AppEntry(**item))
            except (ValidationError, TypeError) as e:
                logger.error("app_catalog.json: skipped invalid entry %r (%s)", item.get("name") if isinstance(item, dict) else item, e)
        _CACHE.update(mtime=mtime, data=entries)
        return list(entries)
    except Exception:
        logger.exception("app_catalog.json unreadable; catalog is empty")
        return []


def find_app(name: str) -> Optional[AppEntry]:
    """Exact (normalised) match on the app name or one of its aliases; no fuzzy guessing here."""
    key = _norm(name)
    if not key:
        return None
    for entry in load_catalog():
        if key == _norm(entry.name) or key in {_norm(a) for a in entry.aliases}:
            return entry
    return None


def window_matches(entry: AppEntry, window: Dict[str, Any]) -> bool:
    title = str(window.get("title") or "")
    exe = PureWindowsPath(str(window.get("exe") or "")).name.lower()   # handles both \\ and / separators
    if exe and exe in {e.lower() for e in entry.exe}:
        return True
    if title.strip().lower() in {t.lower() for t in entry.title_exact}:
        return True
    low = title.lower()
    return any(t.lower() in low for t in entry.title_contains)
