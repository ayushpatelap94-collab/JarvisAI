"""Central read-after-write verifier for Jarvis phone controls.

Android action acceptance is never treated as proof that a requested setting
actually changed.  Callers pass the requested expectation and the Android
returned readback; this module classifies the result as PASS/FAILED/UNKNOWN.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class VerificationResult:
    status: str
    field: str
    requested: Any
    actual: Any
    detail: str

    @property
    def ok(self) -> bool:
        return self.status == "PASS"


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    try:
        return float(str(value))
    except Exception:
        return None


def _diagnostic(data: dict) -> str:
    parts = []
    for key in (
        "stream", "requested_percent", "previous_percent", "volume_percent",
        "stream_min", "stream_max", "stream_current", "volume_fixed",
        "requested", "previous", "actual", "device_locked", "device_admin_active",
    ):
        if key in data:
            parts.append(f"{key}={data.get(key)}")
    return ", ".join(parts)


def verify_phone_readback(
    *,
    field: str,
    requested: Any,
    data: dict | None,
    tolerance: float = 0.0,
    accepted_actuals: set[Any] | None = None,
) -> VerificationResult:
    data = dict(data or {})
    if field not in data:
        detail = f"Android returned no readback field '{field}'."
        diag = _diagnostic(data)
        if diag:
            detail += f" Diagnostic: {diag}."
        return VerificationResult("UNKNOWN", field, requested, None, detail)

    actual = data.get(field)
    if accepted_actuals is not None:
        match = actual in accepted_actuals
    elif isinstance(requested, bool):
        match = isinstance(actual, bool) and actual is requested
    else:
        req_num = _number(requested)
        act_num = _number(actual)
        if req_num is not None and act_num is not None:
            match = abs(req_num - act_num) <= max(0.0, float(tolerance))
        else:
            match = str(actual).lower().strip() == str(requested).lower().strip()

    diag = _diagnostic(data)
    if match:
        detail = f"Verified {field}: requested={requested}, actual={actual}."
        if diag:
            detail += f" Diagnostic: {diag}."
        return VerificationResult("PASS", field, requested, actual, detail)

    detail = f"Readback mismatch for {field}: requested={requested}, actual={actual}."
    if diag:
        detail += f" Diagnostic: {diag}."
    return VerificationResult("FAILED", field, requested, actual, detail)


def volume_tolerance_from_data(data: dict | None) -> float:
    """Allow at most one Android stream step plus rounding noise."""
    data = dict(data or {})
    min_value = _number(data.get("stream_min"))
    max_value = _number(data.get("stream_max"))
    if min_value is None or max_value is None or max_value <= min_value:
        return 2.0
    step_percent = 100.0 / (max_value - min_value)
    return max(2.0, step_percent + 1.0)
