#!/usr/bin/env python
"""Eval runner.   Run from the project root:

    python tests/eval/run.py                      # all tasks, safe mode (real code, side effects blocked)
    python tests/eval/run.py --quick --strict     # what scripts/check.py --eval runs
    python tests/eval/run.py --save-baseline      # remember today's pass/fail per task (do this BEFORE refactoring)
    python tests/eval/run.py --compare tests/eval/baseline/s1_baseline.json   # fail if a passing task now fails

Options: --filter TEXT (id/workflow/title) | --stub-windows (mock Windows APIs, default off-Windows)
         --verbose | --report FILE | --list
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PROJECT_ROOT))


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(description="JarvisAI eval harness")
    ap.add_argument("--tasks", default=str(HERE / "tasks"))
    ap.add_argument("--filter", default="")
    ap.add_argument("--quick", action="store_true", help="only tasks marked quick")
    ap.add_argument("--strict", action="store_true", help="exit 1 if any task FAILs or ERRORs")
    ap.add_argument("--stub-windows", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--report", default="")
    ap.add_argument("--save-baseline", action="store_true")
    ap.add_argument("--compare", default="")
    ap.add_argument("--list", action="store_true")
    args = ap.parse_args(argv)

    stub = args.stub_windows or sys.platform != "win32"

    import effects
    effects.install_global_guards(stub)   # must happen before anything from src is imported
    import harness

    tasks = harness.load_tasks(Path(args.tasks))
    if args.filter:
        f = args.filter.lower()
        tasks = [t for t in tasks if f in t.id.lower() or f in t.workflow.lower() or f in t.title.lower()]
    if args.quick:
        tasks = [t for t in tasks if t.quick]

    if args.list:
        for t in tasks:
            print(f"{t.id:8} {t.workflow:11} {t.title}")
        print(f"-- {len(tasks)} task(s)")
        return 0

    print("=" * 66)
    print(f"JarvisAI eval   tasks={len(tasks)}   stub_windows={stub}   python={sys.version.split()[0]}")
    print("=" * 66)
    harness.prewarm(stub)

    results = []
    for t in tasks:
        r = harness.run_task(t, stub)
        results.append(r)
        mark = {"PASS": "PASS", "FAIL": "FAIL", "ERROR": "ERR ", "SKIP": "skip"}[r.status]
        print(f"[{mark}] {t.id:7} {t.workflow:11} {t.title}")
        if r.status in ("FAIL", "ERROR") or (args.verbose and r.status != "PASS"):
            if r.reason:
                print(f"         -> {r.reason}")
        if args.verbose:
            for s in r.steps:
                print(f"         step {s.index} {s.action}  ({s.latency_ms} ms)  reply={s.reply!r}")

    summary = harness.summarize(results)
    print("\n" + "-" * 66)
    print(f"ran {summary['ran']}/{summary['total']}   passed {summary['passed']}   "
          f"pass-rate {summary['pass_rate']}%   skipped {summary['skipped']}")
    for wf, d in summary["by_workflow"].items():
        print(f"  {wf:11} pass {d['PASS']}  fail {d['FAIL']}  error {d['ERROR']}  skip {d['SKIP']}")
    print(f"false-destructive steps: {summary['false_destructive_steps']}   "
          f"LLM calls: {summary['llm_calls_total']}   "
          f"step latency p50/p95: {summary['step_latency_ms_p50']}/{summary['step_latency_ms_p95']} ms")

    report = {
        "env": harness.env_info(stub),
        "summary": summary,
        "tasks": [r.model_dump() for r in results],
    }
    out = Path(args.report) if args.report else HERE / "reports" / f"eval_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    (out.parent / "latest.json").write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"report: {out}")

    status_map = {r.id: r.status for r in results}
    if args.save_baseline:
        base = HERE / "baseline" / "s1_baseline.json"
        base.parent.mkdir(parents=True, exist_ok=True)
        base.write_text(json.dumps({"env": report["env"], "summary": summary, "status": status_map},
                                   indent=2), encoding="utf-8")
        print(f"baseline saved: {base}")

    exit_code = 0
    if args.compare:
        try:
            old = json.loads(Path(args.compare).read_text(encoding="utf-8"))["status"]
        except Exception as e:
            print(f"cannot read baseline {args.compare}: {e}")
            return 2
        regress = [i for i, s in old.items() if s == "PASS" and status_map.get(i) not in ("PASS", "SKIP")]
        fixed = [i for i, s in old.items() if s in ("FAIL", "ERROR") and status_map.get(i) == "PASS"]
        print(f"\nvs baseline: {len(regress)} regression(s), {len(fixed)} newly passing")
        for i in regress:
            print(f"  REGRESSION: {i}")
        if regress:
            exit_code = 1

    if args.strict and any(r.status in ("FAIL", "ERROR") for r in results):
        exit_code = 1
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
