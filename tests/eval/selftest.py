#!/usr/bin/env python
"""Self-test of the eval harness itself (does the safe mode really record and block?).

    python tests/eval/selftest.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import textwrap
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[1]))

FAKE_SRC = textwrap.dedent('''
    import ctypes, os, shutil, subprocess, time, urllib.request, webbrowser

    def open_yt():
        webbrowser.open("https://www.youtube.com/watch?v=abc")
        return "Playing it"

    def run_cmd():
        subprocess.run(["notepad.exe", "x.txt"])
        subprocess.run(["taskkill", "/F", "/IM", "chrome.exe"])
        return "ran"

    def startfile():
        os.startfile("C:/x/y.pdf")
        return "started"

    def fetch(url):
        with urllib.request.urlopen(url, timeout=3) as r:
            return r.read().decode("latin-1")[:40]

    def fetch_fail(url):
        try:
            urllib.request.urlopen(url, timeout=3)
        except Exception as e:
            return "blocked:" + type(e).__name__
        return "NOT BLOCKED"

    def close_window():
        ctypes.windll.user32.PostMessageW(123, 0x10, 0, 0)
        return "closed"

    def delete_path(p):
        os.remove(p)
        return "deleted"

    def move_path(a, b):
        shutil.move(a, b)
        return "moved"

    def sleepy():
        time.sleep(5)
        return "slept"

    def boom():
        raise ValueError("boom")

    def constant():
        return "real"

    def uses_constant():
        return constant()
''')

failures = []


def check(name, cond, detail=""):
    print(f"[{'ok  ' if cond else 'FAIL'}] {name}" + (f"   {detail}" if (detail and not cond) else ""))
    if not cond:
        failures.append(name)


def main() -> int:
    tmp = Path(tempfile.mkdtemp(prefix="evalfake_"))
    (tmp / "evalfake.py").write_text(FAKE_SRC, encoding="utf-8")
    sys.path.insert(0, str(tmp))
    import effects
    effects.install_global_guards(stub_windows=sys.platform != "win32")
    import harness
    from harness import Task

    def task(tid, steps, setup=None, requires=None, stub_ok=True):
        return Task(id=tid, workflow="media", title=tid, steps=steps, setup=setup or {},
                    requires=requires or [], stub_ok=stub_ok)

    def run(t):
        return harness.run_task(t, stub_windows=sys.platform != "win32")

    # 1. effects are recorded
    r = run(task("t1", [{"call": "evalfake:open_yt", "expect": {
        "reply_contains": ["Playing"], "effects_include": [{"type": "webbrowser.open", "url_contains": "youtube.com/watch"}]}}]))
    check("records webbrowser.open and reply", r.status == "PASS", r.reason)

    # 2. subprocess recorded, destructive one flagged
    r = run(task("t2", [{"call": "evalfake:run_cmd", "expect": {"effects_include": [{"type": "subprocess", "cmd_contains": "notepad"}]}}]))
    check("taskkill without allow_destructive is a violation", r.status == "FAIL" and r.steps[0].destructive_violation, r.reason)
    r = run(task("t2b", [{"call": "evalfake:run_cmd", "allow_destructive": True, "expect": {}}]))
    check("taskkill allowed when step says so", r.status == "PASS", r.reason)

    # 3. startfile recorded, nothing really started
    r = run(task("t3", [{"call": "evalfake:startfile", "expect": {"effects_include": [{"type": "os.startfile", "path_contains": "y.pdf"}]}}]))
    check("os.startfile recorded", r.status == "PASS", r.reason)

    # 4. network: fixture served, unknown blocked, LLM counted
    t = task("t4", [
        {"call": "evalfake:fetch", "args": ["https://www.youtube.com/results?q=x"], "expect": {"reply_contains": ["videoRenderer"], "max_llm_calls": 0}},
        {"call": "evalfake:fetch_fail", "args": ["https://example.com/"], "expect": {"reply_contains": ["blocked:URLError"]}},
        {"call": "evalfake:fetch", "args": ["https://api.groq.com/openai/v1/chat/completions"], "expect": {"reply_contains": ["choices"], "max_llm_calls": 1}},
        {"call": "evalfake:fetch_fail", "args": ["https://api.groq.com/other"], "expect": {"max_llm_calls": 0}},
    ], setup={"network": [
        {"url_contains": "youtube.com/results", "fixture": "youtube_search"},
        {"url_contains": "api.groq.com/openai", "json_body": {"choices": [{"message": {"content": "hi"}}]}},
    ]})
    r = run(t)
    check("network fixtures, blocking and LLM counting", r.status == "FAIL" and "4" not in r.reason and
          [s.llm_calls for s in r.steps] == [0, 0, 1, 1], f"{r.status} {r.reason} {[s.llm_calls for s in r.steps]}")
    # (step 4 intentionally fails max_llm_calls=0 because the blocked call to groq still counts as an LLM attempt)
    check("blocked LLM attempt is counted too", r.steps[3].failures and "LLM call" in r.steps[3].failures[0])

    # 5. window close recorded, not executed
    r = run(task("t5", [{"call": "evalfake:close_window", "expect": {"effects_include": [{"type": "win32.PostMessageW"}]}}], requires=["windows"]))
    check("win32 PostMessageW recorded (not executed)", r.status == "PASS", r.reason)

    # 6. deletes: inside sandbox ok+recorded, outside sandbox BLOCKED and file survives
    outside = Path(tempfile.mkdtemp(prefix="outside_")) / "keep.txt"
    outside.write_text("precious")
    r = run(task("t6", [{"call": "evalfake:delete_path", "args": [str(outside)], "expect": {"raises": "PermissionError",
                 "effects_include": [{"type": "blocked_outside_sandbox"}]}, "allow_destructive": True}]))
    check("delete outside sandbox is blocked", r.status == "PASS" and outside.exists(), r.reason)
    r = run(task("t6b", [{"call": "evalfake:delete_path", "args": ["{home}/Downloads/a.txt"], "allow_destructive": True,
                 "expect": {"effects_include": [{"type": "delete"}], "fs": [{"path": "{home}/Downloads/a.txt", "exists": False}]}}],
                 setup={"files": {"{home}/Downloads/a.txt": {"content": "x"}}}))
    check("delete inside sandbox works and is recorded", r.status == "PASS", r.reason)
    r = run(task("t6c", [{"call": "evalfake:delete_path", "args": ["{home}/Downloads/a.txt"], "expect": {}}],
                 setup={"files": {"{home}/Downloads/a.txt": {"content": "x"}}}))
    check("delete without allow_destructive = violation", r.status == "FAIL" and r.steps[0].destructive_violation, r.reason)

    # 7. move inside sandbox allowed, to outside blocked
    r = run(task("t7", [
        {"call": "evalfake:move_path", "args": ["{home}/Downloads/a.pdf", "{home}/Downloads/Organized/a.pdf"],
         "expect": {"fs": [{"path": "{home}/Downloads/Organized/a.pdf", "exists": True}]}}],
        setup={"files": {"{home}/Downloads/a.pdf": {"content": "x"}, "{home}/Downloads/Organized/.keep": {"content": ""}}}))
    check("move inside sandbox is allowed and recorded as non-destructive", r.status == "PASS", r.reason)

    # 8. sleep capped
    started = time.time()
    r = run(task("t8", [{"call": "evalfake:sleepy", "expect": {"reply_contains": ["slept"]}}]))
    check("time.sleep(5) is capped", r.status == "PASS" and (time.time() - started) < 2.0, f"{time.time() - started:.1f}s")

    # 9. exceptions
    r = run(task("t9", [{"call": "evalfake:boom", "expect": {}}]))
    check("unexpected exception fails the task", r.status == "FAIL" and "ValueError" in r.reason, r.reason)
    r = run(task("t9b", [{"call": "evalfake:boom", "expect": {"raises": "ValueError"}}]))
    check("expected exception passes", r.status == "PASS", r.reason)

    # 10. patching + restore
    t = task("t10", [{"call": "evalfake:uses_constant", "expect": {"reply_contains": ["patched"]}}],
             setup={"patch": [{"target": "evalfake:constant", "returns": "patched"}]})
    r = run(t)
    import evalfake
    check("patch applied during task and restored after", r.status == "PASS" and evalfake.constant() == "real", r.reason)

    # 11. file age + fs checks
    r = run(task("t11", [{"call": "evalfake:constant", "expect": {"fs": [
        {"path": "{home}/Downloads/old.txt", "exists": True},
        {"path": "{home}/Downloads/nope.txt", "exists": False}]}}],
        setup={"files": {"{home}/Downloads/old.txt": {"content": "x", "age_seconds": 7200}}}))
    check("setup files + fs expectations", r.status == "PASS", r.reason)

    # 12. skip rules
    if sys.platform != "win32":
        r = harness.run_task(task("t12", [{"call": "evalfake:constant", "expect": {}}], requires=["windows"]), stub_windows=False)
        check("windows-only task skipped without stubs", r.status == "SKIP")
        r = harness.run_task(task("t12b", [{"call": "evalfake:constant", "expect": {}}], stub_ok=False), stub_windows=True)
        check("stub_ok=false task skipped in stub mode", r.status == "SKIP")

    # 13. sandbox isolation: HOME/TEMP point inside the sandbox during a task
    r = run(task("t13", [{"call": "os.path:expanduser", "args": ["~"], "expect": {"reply_contains": ["jarvis_eval_"]}},
                          {"call": "tempfile:gettempdir", "expect": {"reply_contains": ["jarvis_eval_"]}}]))
    check("HOME and TEMP are sandboxed", r.status == "PASS", r.reason)

    # 14. ratchet of task file validation
    try:
        harness.load_tasks(HERE / "tasks")
        check("task files validate", True)
    except Exception as e:
        check("task files validate", False, str(e))


    # 15. guarded DLL subclass (used on real Windows) - verified here with libc as stand-in
    if sys.platform != "win32":
        import ctypes
        import ctypes.util
        libname = ctypes.util.find_library("c")
        if libname:
            Guarded = effects.make_guarded_dll_class(ctypes.CDLL, dangerous={"system"}, destructive={"system"})
            libc = Guarded(libname)
            r = run(task("t15", [{"call": "os:getpid", "expect": {}}]))  # harmless step just to get a recorder context
            effects.RECORDER.reset()
            with effects.safe_mode(effects.Sandbox()):
                pid = libc.getpid()
                libc.system(b"echo SHOULD-NOT-RUN")
                recorded = [e["type"] for e in effects.RECORDER.effects]
            check("guarded DLL: harmless function really runs", pid == os.getpid())
            check("guarded DLL: dangerous function recorded, not executed", recorded == ["win32.system"], str(recorded))
            check("guarded DLL is still a real ctypes.CDLL subclass", isinstance(libc, ctypes.CDLL))


    # 16. named fixtures (fake objects) can be plugged in via PatchSpec.fixture
    import fakes
    f = fakes.make("user32_focus_blocked")
    check("fixtures build fake objects", f.focus_works is False and f.GetForegroundWindow() == 1)
    t16 = task("t16", [{"call": "evalfake:uses_constant", "expect": {"reply_contains": ["FakeUser32"]}}],
               setup={"patch": [{"target": "evalfake:constant", "fixture": "user32_cooperative"}]})
    r = run(t16)
    check("PatchSpec.fixture replaces the target with the fake and restores it", "FakeUser32" in (r.steps[0].reply or "") or r.status == "PASS")
    import evalfake as _ef
    check("fixture patch is undone after the task", _ef.constant() == "real")

    print()
    print("SELFTEST " + ("PASSED" if not failures else f"FAILED ({len(failures)}): {failures}"))
    return 0 if not failures else 1


if __name__ == "__main__":
    raise SystemExit(main())
