"""ToolSpec + ToolRegistry (Phase 1 / S2).

A tool is described once (name, parameters, risk tier, privacy class, verification) and everything else is
derived from that description: argument validation, the LLM prompt lines, permission decisions (S4) and audit
records (S3). Tools live in src/tools/*.py and are discovered automatically.
"""
from __future__ import annotations

import importlib
import logging
import pkgutil
import time
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import Any, Callable, Dict, Iterable, List, Literal, Optional, Tuple, Type, Union, get_args, get_origin

from pydantic import BaseModel, ValidationError

from .results import Evidence, Status, ToolResult
from ..security_guard import authorize_tool_action, redact_tool_output
from ..config_loader import load_security_policy

logger = logging.getLogger(__name__)


class RiskTier(IntEnum):
    T0 = 0   # read-only
    T1 = 1   # reversible
    T2 = 2   # destructive / irreversible / external (mandatory confirmation, enforced in S4)
    T3 = 3   # privileged / sensitive (browser profile, credentials, security tools)


class PrivacyClass(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    SENSITIVE = "sensitive"


@dataclass
class ToolSpec:
    name: str
    description: str
    params_model: Type[BaseModel]
    fn: Callable[..., Any]
    risk_tier: RiskTier = RiskTier.T1
    privacy_class: PrivacyClass = PrivacyClass.INTERNAL
    verification: str = "self"                       # "self": tool returns evidence | "hook": verify() | "none"
    verify: Optional[Callable[[BaseModel, ToolResult], Any]] = None
    risk_fn: Optional[Callable[[Dict[str, Any]], RiskTier]] = None   # tier can depend on the arguments
    timeout_s: float = 10.0                          # advisory in S2 (enforced by the exec choke point in S4)
    idempotent: bool = False
    roles: Tuple[str, ...] = ()
    llm_visible: bool = True

    def risk_for(self, args: Optional[Dict[str, Any]] = None) -> RiskTier:
        if self.risk_fn is not None:
            try:
                return RiskTier(self.risk_fn(dict(args or {})))
            except Exception:
                logger.exception("risk_fn failed for %s; using the highest tier", self.name)
                return RiskTier.T3
        return self.risk_tier

    # ----- prompt generation -----
    def schema_line(self) -> str:
        parts = []
        for fname, finfo in self.params_model.model_fields.items():
            parts.append(f'{fname}="{_hint(finfo.annotation, fname, finfo.description)}"')
        return f"- {self.name}({', '.join(parts)}) -> {self.description}"


def _hint(annotation: Any, name: str, description: Optional[str]) -> str:
    origin = get_origin(annotation)
    if origin is Union:  # Optional[X] -> X
        inner = [a for a in get_args(annotation) if a is not type(None)]
        if inner:
            return _hint(inner[0], name, description)
    if origin is Literal:
        return "|".join(str(a) for a in get_args(annotation))
    if annotation is bool:
        return "true|false"
    if annotation in (int, float):
        return "<number>"
    if origin in (list, List):
        return "<list>"
    return f"<{description or name}>"


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: Dict[str, ToolSpec] = {}

    # ----- registration / lookup -----
    def register(self, spec: ToolSpec, replace: bool = False) -> ToolSpec:
        if spec.name in self._tools and not replace:
            raise ValueError(f"tool '{spec.name}' is already registered")
        self._tools[spec.name] = spec
        return spec

    def unregister(self, name: str) -> None:
        self._tools.pop(name, None)

    def get(self, name: str) -> Optional[ToolSpec]:
        return self._tools.get(str(name))

    def names(self) -> List[str]:
        return sorted(self._tools)

    def specs(self) -> List[ToolSpec]:
        return [self._tools[n] for n in self.names()]

    def llm_visible_specs(self) -> List[ToolSpec]:
        return [s for s in self.specs() if s.llm_visible]

    def schema_lines(self) -> List[str]:
        return [s.schema_line() for s in self.llm_visible_specs()]

    # ----- execution -----
    def execute(self, name: str, args: Optional[Dict[str, Any]] = None) -> ToolResult:
        started = time.perf_counter()
        spec = self.get(name)
        if spec is None:
            return ToolResult.failed(f"Tool '{name}' registered nahi hai.", tool=str(name), code="unknown_tool")
        try:
            params = spec.params_model(**(args or {}))
        except ValidationError as e:
            problems = "; ".join(f"{'.'.join(str(p) for p in err['loc']) or 'args'}: {err['msg']}" for err in e.errors())
            return ToolResult.failed(f"{name}: invalid arguments ({problems})", tool=spec.name, code="invalid_arguments")
        except TypeError as e:
            return ToolResult.failed(f"{name}: invalid arguments ({e})", tool=spec.name, code="invalid_arguments")

        try:
            decision = authorize_tool_action(spec.name, params.model_dump())
        except Exception:
            logger.exception("security policy evaluation failed for tool %s", spec.name)
            return ToolResult.denied(
                "The security policy could not be applied, so the tool was not run.",
                tool=spec.name,
                code="security_policy_unavailable",
            )
        if decision["decision"] == "blocked":
            policy = load_security_policy()
            message = (
                policy["blocked_path_message"]
                if decision["action"] == "protected_path_access"
                else policy["blocked_action_message"]
            )
            return ToolResult.denied(
                str(message),
                tool=spec.name,
                code="security_policy_blocked",
                observation={"action": decision["action"]},
            )
        if decision["decision"] == "confirmation":
            policy = load_security_policy()
            return ToolResult.needs_confirmation(
                str(policy["confirmation_message_template"]).format(action=decision["action"]),
                tool=spec.name,
                code="confirmation_required",
                observation={"action": decision["action"]},
            )

        try:
            raw = spec.fn(**params.model_dump())
        except Exception as e:  # noqa: BLE001 - a tool must never crash the agent loop
            logger.exception("tool %s raised", spec.name)
            result = ToolResult.failed(f"{spec.name} fail hua: {type(e).__name__}: {e}", tool=spec.name, code="exception")
            result.latency_ms = round((time.perf_counter() - started) * 1000, 1)
            return result

        result = self._coerce(raw, spec)
        try:
            result.message = redact_tool_output(result.message)
        except Exception:
            logger.exception("Could not redact tool result for %s", spec.name)
            return ToolResult.denied(
                "Tool output was withheld because it could not be safely redacted.",
                tool=spec.name,
                code="redaction_failed",
            )
        result = self._run_verify(spec, params, result)
        result = self._enforce_evidence(result)
        result.latency_ms = round((time.perf_counter() - started) * 1000, 1)
        if result.latency_ms > spec.timeout_s * 1000:
            logger.warning("tool %s took %.1fs (advisory timeout %.1fs)", spec.name, result.latency_ms / 1000, spec.timeout_s)
        return result

    @staticmethod
    def _coerce(raw: Any, spec: ToolSpec) -> ToolResult:
        if isinstance(raw, ToolResult):
            if not raw.tool:
                raw.tool = spec.name
            return raw
        if raw is None:
            return ToolResult.failed(f"{spec.name} ne koi result nahi diya.", tool=spec.name, code="no_result")
        if isinstance(raw, dict):
            return ToolResult.ok(str(raw.get("message", "")), tool=spec.name, code="legacy_dict", observation=dict(raw))
        return ToolResult.ok(str(raw), tool=spec.name, code="legacy_str")

    @staticmethod
    def _run_verify(spec: ToolSpec, params: BaseModel, result: ToolResult) -> ToolResult:
        if spec.verify is None or result.status != Status.OK:
            return result
        try:
            found = spec.verify(params, result)
        except Exception as e:  # noqa: BLE001
            logger.exception("verify hook of %s raised", spec.name)
            result.evidence.append(Evidence(kind="verify_error", detail=f"{type(e).__name__}: {e}", ok=False))
            return result
        if found is None:
            return result
        if isinstance(found, bool):
            found = [Evidence(kind="verify", ok=found)]
        elif isinstance(found, Evidence):
            found = [found]
        result.evidence.extend(found)
        return result

    @staticmethod
    def _enforce_evidence(result: ToolResult) -> ToolResult:
        """OK is only allowed when every piece of evidence is positive."""
        bad = result.failed_evidence()
        if result.status == Status.OK and bad:
            why = ", ".join(e.detail or e.kind for e in bad)
            result.status = Status.UNVERIFIED
            result.message = f"{result.message} (confirm nahi hua: {why})".strip()
            if not result.code:
                result.code = "unverified"
        return result


REGISTRY = ToolRegistry()


def tool(name: str, description: str, params: Type[BaseModel], *, risk: RiskTier = RiskTier.T1,
         privacy: PrivacyClass = PrivacyClass.INTERNAL, verification: str = "self",
         verify: Optional[Callable] = None, risk_fn: Optional[Callable] = None, timeout_s: float = 10.0,
         idempotent: bool = False, roles: Iterable[str] = (), llm_visible: bool = True,
         registry: Optional[ToolRegistry] = None):
    """Decorator: register `fn` as a tool. The function is returned unchanged (still directly callable)."""
    def deco(fn: Callable) -> Callable:
        (registry or REGISTRY).register(ToolSpec(
            name=name, description=description, params_model=params, fn=fn, risk_tier=risk, privacy_class=privacy,
            verification=verification, verify=verify, risk_fn=risk_fn, timeout_s=timeout_s, idempotent=idempotent,
            roles=tuple(roles), llm_visible=llm_visible,
        ), replace=True)   # replace=True keeps module reloads harmless
        return fn
    return deco


_DISCOVERED = {"done": False}


def discover_tools(force: bool = False) -> List[str]:
    """Import every module in the sibling `tools` package so their @tool decorators run. Idempotent."""
    if _DISCOVERED["done"] and not force:
        return REGISTRY.names()
    root = (__package__ or "src.core").rsplit(".", 1)[0]
    try:
        pkg = importlib.import_module(f"{root}.tools")
    except Exception:
        logger.exception("could not import %s.tools", root)
        return REGISTRY.names()
    for info in pkgutil.iter_modules(pkg.__path__):
        if info.name.startswith("_"):
            continue
        try:
            importlib.import_module(f"{root}.tools.{info.name}")
        except Exception:
            logger.exception("tool module %s failed to import", info.name)
    _DISCOVERED["done"] = True
    return REGISTRY.names()


def execute_tool(name: str, args: Optional[Dict[str, Any]] = None) -> ToolResult:
    discover_tools()
    return REGISTRY.execute(name, args)
