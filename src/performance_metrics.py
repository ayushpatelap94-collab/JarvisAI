"""Lightweight in-process latency instrumentation for Jarvis V17.

Design goals:
- No external dependencies.
- Negligible overhead on deterministic fast paths.
- Thread-safe rolling measurements with p50/p95 reporting.
- Never blocks the command path on disk I/O.
"""

from __future__ import annotations

import functools
import math
import threading
import time
from collections import defaultdict, deque
from contextlib import contextmanager

_LOCK = threading.RLock()
_MAX_SAMPLES = 256
_SAMPLES: dict[str, deque[float]] = defaultdict(lambda: deque(maxlen=_MAX_SAMPLES))
_LAST: dict[str, float] = {}


def _percentile(values, percentile: float) -> float | None:
    if not values:
        return None
    ordered = sorted(float(v) for v in values)
    if len(ordered) == 1:
        return ordered[0]
    position = (len(ordered) - 1) * (percentile / 100.0)
    lower = math.floor(position)
    upper = math.ceil(position)
    if lower == upper:
        return ordered[lower]
    fraction = position - lower
    return ordered[lower] * (1.0 - fraction) + ordered[upper] * fraction


def record_latency(stage: str, seconds: float) -> None:
    name = str(stage or "unknown").strip() or "unknown"
    value = max(0.0, float(seconds))
    with _LOCK:
        _SAMPLES[name].append(value)
        _LAST[name] = value


@contextmanager
def measure(stage: str):
    started = time.perf_counter()
    try:
        yield
    finally:
        record_latency(stage, time.perf_counter() - started)


def timed_call(stage: str):
    """Decorator used on hot-path functions such as execute_command()."""

    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            started = time.perf_counter()
            try:
                return func(*args, **kwargs)
            finally:
                record_latency(stage, time.perf_counter() - started)

        return wrapper

    return decorator


def get_performance_snapshot() -> dict:
    with _LOCK:
        result = {}
        for stage, samples in _SAMPLES.items():
            values = list(samples)
            if not values:
                continue
            result[stage] = {
                "count": len(values),
                "last_ms": round(_LAST.get(stage, values[-1]) * 1000.0, 2),
                "avg_ms": round((sum(values) / len(values)) * 1000.0, 2),
                "p50_ms": round((_percentile(values, 50.0) or 0.0) * 1000.0, 2),
                "p95_ms": round((_percentile(values, 95.0) or 0.0) * 1000.0, 2),
            }
        return result


def clear_performance_metrics() -> None:
    with _LOCK:
        _SAMPLES.clear()
        _LAST.clear()


def format_performance_status(limit: int = 8) -> str:
    snapshot = get_performance_snapshot()
    if not snapshot:
        return "Performance metrics are ready, but no measured commands have run in this session yet."

    preferred = [
        "deterministic_command",
        "stt",
        "ai_router",
        "ai_brain",
        "tts",
        "cycle_total",
        "system_snapshot",
        "phone_command",
    ]
    keys = [key for key in preferred if key in snapshot]
    keys.extend(key for key in snapshot if key not in keys)
    keys = keys[: max(1, int(limit))]

    lines = ["Jarvis performance metrics (current process):"]
    for key in keys:
        stats = snapshot[key]
        lines.append(
            f"- {key}: last {stats['last_ms']:.1f} ms, "
            f"avg {stats['avg_ms']:.1f} ms, p50 {stats['p50_ms']:.1f} ms, "
            f"p95 {stats['p95_ms']:.1f} ms ({stats['count']} samples)"
        )
    return "\n".join(lines)
