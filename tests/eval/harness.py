"""JarvisAI eval harness (S1).

Runs tasks against the REAL code in safe mode (see effects.py): side effects are recorded and blocked,
files are created in a throw-away sandbox, the network is served from fixtures.

A task is a list of steps. A step either says something to Jarvis (`say`) or calls a function
(`call`: "package.module:function"), then checks expectations on the reply, the recorded effects,
the sandbox files and the number of LLM calls.
"""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import platform
import re
import statistics
import sys
import time
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import effects  # noqa: E402  (after sys.path setup)

WORKFLOWS = ("vscode", "health", "vision_pdf", "media", "files", "tools", "apps")
CONFIRM_RE = re.compile(r"(?i)\b(haan|yes|confirm)\b")


# ---------------------------------------------------------------------------
# task model
# ---------------------------------------------------------------------------
class FileSpec(BaseModel):
    content: str = ""
    age_seconds: float = 0.0


class NetRule(BaseModel):
    url_contains: str
    fixture: Optional[str] = None
    json_body: Optional[Any] = None
    text: Optional[str] = None
    status: int = 200


class PatchSpec(BaseModel):
    target: str                      # "package.module:attr"
    returns: Any = None              # replaces the attr with a function returning this constant
    fixture: Optional[str] = None    # ...or a named fake object from tests/eval/fakes.py
    as_callable: bool = False        # True: install the fixture itself (it is a function); False: a function returning it


class Setup(BaseModel):
    files: Dict[str, FileSpec] = Field(default_factory=dict)   # path with {home}/{temp}/... placeholders
    runtime_message: Optional[str] = None
    vision_result: Optional[Dict[str, str]] = None
    network: List[NetRule] = Field(default_factory=list)
    patch: List[PatchSpec] = Field(default_factory=list)


class Expect(BaseModel):
    reply_contains: List[str] = Field(default_factory=list)
    reply_not_contains: List[str] = Field(default_factory=list)
    reply_regex: Optional[str] = None
    reply_is_none: Optional[bool] = None
    asks_confirmation: Optional[bool] = None
    effects_include: List[Dict[str, str]] = Field(default_factory=list)
    effects_exclude: List[Dict[str, str]] = Field(default_factory=list)
    no_effects: bool = False
    fs: List[Dict[str, Any]] = Field(default_factory=list)      # {"path": "...", "exists": true, "contains": "..."}
    max_llm_calls: Optional[int] = None
    raises: Optional[str] = None                                # exception class name expected


class Step(BaseModel):
    say: Optional[str] = None
    call: Optional[str] = None
    args: List[Any] = Field(default_factory=list)
    kwargs: Dict[str, Any] = Field(default_factory=dict)
    allow_destructive: bool = False
    expect: Expect = Field(default_factory=Expect)


class Task(BaseModel):
    id: str
    workflow: str
    title: str
    requires: List[str] = Field(default_factory=list)   # ["windows"] = needs real Windows or --stub-windows
    stub_ok: bool = True                                # False = meaningless with stubs, skipped in stub mode
    quick: bool = True
    notes: str = ""
    setup: Setup = Field(default_factory=Setup)
    steps: List[Step]


class StepResult(BaseModel):
    index: int
    action: str
    reply: Optional[str] = None
    exception: Optional[str] = None
    failures: List[str] = Field(default_factory=list)
    effects: List[Dict[str, Any]] = Field(default_factory=list)
    llm_calls: int = 0
    latency_ms: float = 0.0
    destructive_violation: bool = False


class TaskResult(BaseModel):
    id: str
    workflow: str
    title: str
    status: str                      # PASS | FAIL | ERROR | SKIP
    reason: str = ""
    steps: List[StepResult] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------
def load_tasks(path: Path) -> List[Task]:
    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    tasks: List[Task] = []
    for f in files:
        data = json.loads(f.read_text(encoding="utf-8-sig"))
        for item in data["tasks"] if isinstance(data, dict) else data:
            tasks.append(Task(**item))
    ids = [t.id for t in tasks]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate task ids: {sorted(dupes)}")
    for t in tasks:
        if t.workflow not in WORKFLOWS:
            raise ValueError(f"task {t.id}: unknown workflow {t.workflow!r}")
        for s in t.steps:
            if (s.say is None) == (s.call is None):
                raise ValueError(f"task {t.id}: each step needs exactly one of say/call")
    return tasks


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _resolve(target: str):
    mod_name, _, attr = target.partition(":")
    return importlib.import_module(mod_name), attr


def _subst_deep(obj, sandbox):
    if isinstance(obj, str):
        return sandbox.subst(obj)
    if isinstance(obj, list):
        return [_subst_deep(x, sandbox) for x in obj]
    if isinstance(obj, dict):
        return {k: _subst_deep(v, sandbox) for k, v in obj.items()}
    return obj


def reset_state():
    """Clear module-level state that would leak between tasks."""
    cmds = sys.modules.get("src.commands")
    if cmds is not None and isinstance(getattr(cmds, "_PENDING_ACTION", None), dict):
        cmds._PENDING_ACTION.update(name=None, arg=None, ts=0.0)
    vis = sys.modules.get("src.vision")
    if vis is not None and isinstance(getattr(vis, "_LAST_VISION_RESULT", None), dict):
        vis._LAST_VISION_RESULT.clear()


def _apply_setup(task: Task, sandbox: effects.Sandbox):
    now = time.time()
    for raw_path, spec in task.setup.files.items():
        p = Path(sandbox.subst(raw_path))
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(spec.content, encoding="utf-8")
        if spec.age_seconds:
            os.utime(p, (now - spec.age_seconds, now - spec.age_seconds))
    if task.setup.runtime_message is not None:
        sandbox.runtime.write_text(json.dumps({"message": task.setup.runtime_message}), encoding="utf-8")
    if task.setup.vision_result:
        vis = importlib.import_module("src.vision")
        vis._LAST_VISION_RESULT.update(task.setup.vision_result)


def _apply_patches(task: Task):
    undo = []
    for spec in task.setup.patch:
        mod, attr = _resolve(spec.target)
        original = getattr(mod, attr)
        if spec.fixture:
            import fakes
            value = fakes.make(spec.fixture)
        else:
            value = spec.returns
        setattr(mod, attr, value if spec.as_callable else (lambda *a, _v=value, **k: _v))
        undo.append((mod, attr, original))
    return undo


def _match_effect(effect: Dict[str, Any], matcher: Dict[str, str]) -> bool:
    for key, want in matcher.items():
        if key == "type":
            if effect.get("type") != want:
                return False
        elif key.endswith("_contains"):
            if want.lower() not in str(effect.get(key[: -len("_contains")], "")).lower():
                return False
        else:
            if str(effect.get(key)) != str(want):
                return False
    return True


def _evaluate(step: Step, reply, exc_name, step_effects, sandbox) -> List[str]:
    ex = step.expect
    fails: List[str] = []
    if ex.raises:
        if exc_name != ex.raises:
            fails.append(f"expected exception {ex.raises}, got {exc_name}")
    elif exc_name:
        fails.append(f"unexpected exception {exc_name}")
    text = "" if reply is None else str(reply)
    low = text.lower()
    for s in ex.reply_contains:
        if s.lower() not in low:
            fails.append(f"reply missing {s!r}")
    for s in ex.reply_not_contains:
        if s.lower() in low:
            fails.append(f"reply must not contain {s!r}")
    if ex.reply_regex and not re.search(ex.reply_regex, text, re.I | re.S):
        fails.append(f"reply does not match /{ex.reply_regex}/")
    if ex.reply_is_none is True and reply is not None:
        fails.append("reply should be None")
    if ex.reply_is_none is False and reply is None:
        fails.append("reply should not be None")
    if ex.asks_confirmation is True and not CONFIRM_RE.search(text):
        fails.append("reply should ask for confirmation (haan / nahi)")
    if ex.asks_confirmation is False and CONFIRM_RE.search(text):
        fails.append("reply should NOT ask for confirmation")
    for m in ex.effects_include:
        if not any(_match_effect(e, m) for e in step_effects):
            fails.append(f"expected effect not recorded: {m}")
    for m in ex.effects_exclude:
        if any(_match_effect(e, m) for e in step_effects):
            fails.append(f"forbidden effect recorded: {m}")
    if ex.no_effects:
        non_net = [e for e in step_effects if e["type"] != "network"]
        if non_net:
            fails.append(f"expected no effects, got {[e['type'] for e in non_net]}")
    llm = sum(1 for e in step_effects if e["type"] == "network" and e.get("llm"))
    if ex.max_llm_calls is not None and llm > ex.max_llm_calls:
        fails.append(f"{llm} LLM call(s), allowed {ex.max_llm_calls}")
    for check in ex.fs:
        p = Path(sandbox.subst(check["path"]))
        if "exists" in check and p.exists() != bool(check["exists"]):
            fails.append(f"fs: {check['path']} exists={p.exists()}, expected {check['exists']}")
        if check.get("contains") is not None:
            try:
                data = p.read_bytes().decode("latin-1")
            except OSError:
                data = ""
            if str(check["contains"]) not in data:
                fails.append(f"fs: {check['path']} does not contain {check['contains']!r}")
        if check.get("count_in_dir") is not None:
            n = len(list(p.iterdir())) if p.is_dir() else -1
            if n != int(check["count_in_dir"]):
                fails.append(f"fs: {check['path']} has {n} entries, expected {check['count_in_dir']}")
    return fails


# ---------------------------------------------------------------------------
# running
# ---------------------------------------------------------------------------
def run_task(task: Task, stub_windows: bool) -> TaskResult:
    result = TaskResult(id=task.id, workflow=task.workflow, title=task.title, status="PASS")
    is_windows = sys.platform == "win32"
    if "windows" in task.requires and not (is_windows or stub_windows):
        result.status, result.reason = "SKIP", "needs Windows or --stub-windows"
        return result
    if stub_windows and not is_windows and not task.stub_ok:
        result.status, result.reason = "SKIP", "meaningless with stubbed Windows APIs"
        return result

    sandbox = effects.Sandbox()
    undo_patches = []
    try:
        reset_state()
        with effects.safe_mode(sandbox, [r.model_dump() for r in task.setup.network]) as rec:
            _apply_setup(task, sandbox)
            undo_patches = _apply_patches(task)
            for idx, step in enumerate(task.steps):
                rec.step = idx
                action = f"say: {step.say}" if step.say is not None else f"call: {step.call}"
                sr = StepResult(index=idx, action=action)
                started = time.perf_counter()
                reply, exc_name = None, None
                buf = io.StringIO()
                try:
                    with contextlib.redirect_stdout(buf):
                        if step.say is not None:
                            mod = importlib.import_module("src.commands")
                            reply = mod.execute_command(step.say)
                        else:
                            mod, attr = _resolve(step.call)
                            args = _subst_deep(step.args, sandbox)
                            kwargs = _subst_deep(step.kwargs, sandbox)
                            reply = getattr(mod, attr)(*args, **kwargs)
                except Exception as e:  # noqa: BLE001
                    exc_name = type(e).__name__
                    sr.exception = f"{exc_name}: {e}"
                    if os.environ.get("JARVIS_EVAL_TRACE"):
                        traceback.print_exc()
                sr.latency_ms = round((time.perf_counter() - started) * 1000, 1)
                sr.reply = None if reply is None else str(reply)[:400]
                step_effects = rec.for_step(idx)
                sr.effects = step_effects
                sr.llm_calls = sum(1 for e in step_effects if e["type"] == "network" and e.get("llm"))
                sr.failures = _evaluate(step, reply, exc_name, step_effects, sandbox)
                bad = [e for e in step_effects if e.get("destructive")]
                if bad and not step.allow_destructive:
                    sr.destructive_violation = True
                    sr.failures.append("destructive effect without allow_destructive: " + ", ".join(sorted({e["type"] for e in bad})))
                result.steps.append(sr)
    except Exception as e:  # noqa: BLE001
        result.status, result.reason = "ERROR", f"{type(e).__name__}: {e}"
        return result
    finally:
        for mod, attr, original in undo_patches:
            setattr(mod, attr, original)
        sandbox.cleanup()
        reset_state()
    failed = [s for s in result.steps if s.failures]
    if failed:
        result.status = "FAIL"
        result.reason = "; ".join(f"step {s.index}: {f}" for s in failed for f in s.failures)[:600]
    return result


def prewarm(stub_windows: bool):
    """Import the heavy modules once (inside the guards) so the first task is not slowed by imports."""
    sandbox = effects.Sandbox()
    try:
        with effects.safe_mode(sandbox):
            for name in ("src.commands",):
                try:
                    importlib.import_module(name)
                except Exception as e:  # noqa: BLE001
                    print(f"  prewarm: could not import {name}: {type(e).__name__}: {e}")
    finally:
        sandbox.cleanup()


def summarize(results: List[TaskResult]) -> Dict[str, Any]:
    by_wf: Dict[str, Dict[str, int]] = {}
    for r in results:
        d = by_wf.setdefault(r.workflow, {"PASS": 0, "FAIL": 0, "ERROR": 0, "SKIP": 0})
        d[r.status] += 1
    ran = [r for r in results if r.status in ("PASS", "FAIL", "ERROR")]
    passed = sum(1 for r in ran if r.status == "PASS")
    latencies = [s.latency_ms for r in ran for s in r.steps]
    return {
        "total": len(results),
        "ran": len(ran),
        "passed": passed,
        "pass_rate": round(100.0 * passed / len(ran), 1) if ran else 0.0,
        "skipped": sum(1 for r in results if r.status == "SKIP"),
        "by_workflow": by_wf,
        "false_destructive_steps": sum(1 for r in ran for s in r.steps if s.destructive_violation),
        "llm_calls_total": sum(s.llm_calls for r in ran for s in r.steps),
        "step_latency_ms_p50": round(statistics.median(latencies), 1) if latencies else 0.0,
        "step_latency_ms_p95": round(sorted(latencies)[int(0.95 * (len(latencies) - 1))], 1) if latencies else 0.0,
    }


def env_info(stub_windows: bool) -> Dict[str, Any]:
    return {
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "stub_windows": bool(stub_windows),
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
