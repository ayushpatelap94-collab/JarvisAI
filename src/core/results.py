"""Structured tool results (Phase 1 / S2).

Rule: a tool is only `OK` when its effect was OBSERVED (evidence). If the action was attempted but the
resulting state could not be confirmed the status is `UNVERIFIED`, and Jarvis must say so instead of
claiming success.
"""
from __future__ import annotations

from enum import Enum
from typing import Any, Dict, Iterable, List, Optional

from pydantic import BaseModel, Field


class Status(str, Enum):
    OK = "OK"
    FAILED = "FAILED"
    DENIED = "DENIED"
    NEEDS_CONFIRMATION = "NEEDS_CONFIRMATION"
    UNVERIFIED = "UNVERIFIED"


class Evidence(BaseModel):
    """One observation that proves (ok=True) or disproves (ok=False) the intended effect."""
    kind: str
    detail: str = ""
    ok: bool = True


class UndoAction(BaseModel):
    """How to reverse a successful action, expressed as another tool call."""
    description: str
    tool: str
    args: Dict[str, Any] = Field(default_factory=dict)


class ToolResult(BaseModel):
    status: Status
    message: str = ""
    tool: str = ""
    code: str = ""                      # machine-readable reason: invalid_arguments, no_window, exception ...
    observation: Dict[str, Any] = Field(default_factory=dict)
    evidence: List[Evidence] = Field(default_factory=list)
    side_effects: List[str] = Field(default_factory=list)
    undo: Optional[UndoAction] = None
    latency_ms: float = 0.0

    # ----- views -----
    @property
    def is_ok(self) -> bool:
        return self.status == Status.OK

    @property
    def verified(self) -> bool:
        """True only when there is at least one piece of evidence and all of it is positive."""
        return bool(self.evidence) and all(e.ok for e in self.evidence)

    def failed_evidence(self) -> List[Evidence]:
        return [e for e in self.evidence if not e.ok]

    def __str__(self) -> str:
        return f"[{self.status.value}] {self.message}"

    # ----- constructors -----
    @classmethod
    def ok(cls, message: str = "", **kw) -> "ToolResult":
        return cls(status=Status.OK, message=message, **kw)

    @classmethod
    def failed(cls, message: str, **kw) -> "ToolResult":
        return cls(status=Status.FAILED, message=message, **kw)

    @classmethod
    def unverified(cls, message: str, **kw) -> "ToolResult":
        return cls(status=Status.UNVERIFIED, message=message, **kw)

    @classmethod
    def denied(cls, message: str, **kw) -> "ToolResult":
        return cls(status=Status.DENIED, message=message, **kw)

    @classmethod
    def needs_confirmation(cls, message: str, **kw) -> "ToolResult":
        return cls(status=Status.NEEDS_CONFIRMATION, message=message, **kw)

    @classmethod
    def from_evidence(cls, ok_message: str, unverified_message: str, evidence: Iterable[Evidence], **kw) -> "ToolResult":
        """OK when every piece of evidence is positive, otherwise UNVERIFIED with the honest message."""
        ev = list(evidence)
        if ev and all(e.ok for e in ev):
            return cls.ok(ok_message, evidence=ev, **kw)
        kw.pop("undo", None)            # nothing is known to have happened, so there is nothing to undo
        kw.pop("side_effects", None)
        return cls.unverified(unverified_message, evidence=ev, **kw)
