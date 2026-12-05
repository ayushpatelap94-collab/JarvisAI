"""Unit tests for src/core (results, tool_spec) and the migrated window tool.

    python -m unittest discover -s tests/core -v
"""
import json
import logging
import tempfile
import unittest
from unittest import mock
from pathlib import Path
from typing import Literal, Optional

import _bootstrap  # noqa: F401  (must come before any src import)
from pydantic import BaseModel, Field

from src.core import features
from src.core.results import Evidence, Status, ToolResult
from src.core.tool_spec import PrivacyClass, RiskTier, ToolRegistry, ToolSpec, tool


# ---------------------------------------------------------------------------
class TestToolResult(unittest.TestCase):
    def test_constructors_and_str(self):
        self.assertEqual(str(ToolResult.ok("done")), "[OK] done")
        self.assertEqual(str(ToolResult.failed("nope")), "[FAILED] nope")
        self.assertEqual(ToolResult.denied("x").status, Status.DENIED)
        self.assertEqual(ToolResult.needs_confirmation("sure?").status, Status.NEEDS_CONFIRMATION)

    def test_verified_needs_evidence(self):
        self.assertFalse(ToolResult.ok("x").verified)                       # no evidence -> not verified
        self.assertTrue(ToolResult.ok("x", evidence=[Evidence(kind="a")]).verified)
        r = ToolResult.ok("x", evidence=[Evidence(kind="a"), Evidence(kind="b", ok=False)])
        self.assertFalse(r.verified)
        self.assertEqual([e.kind for e in r.failed_evidence()], ["b"])

    def test_from_evidence(self):
        good = ToolResult.from_evidence("yes", "no", [Evidence(kind="k")])
        bad = ToolResult.from_evidence("yes", "no", [Evidence(kind="k", ok=False)])
        none = ToolResult.from_evidence("yes", "no", [])
        self.assertEqual((good.status, good.message), (Status.OK, "yes"))
        self.assertEqual((bad.status, bad.message), (Status.UNVERIFIED, "no"))
        self.assertEqual(none.status, Status.UNVERIFIED)                    # no evidence is not success


# ---------------------------------------------------------------------------
class EchoParams(BaseModel):
    text: str = Field("", description="what to echo")
    mode: Literal["a", "b"] = "a"
    loud: bool = False
    count: int = 1
    note: Optional[str] = None


class TestRegistry(unittest.TestCase):
    def setUp(self):
        self.reg = ToolRegistry()
        self._authorization = mock.patch(
            "src.core.tool_spec.authorize_tool_action",
            return_value={"decision": "allow", "action": "read"},
        )
        self._authorization.start()

    def tearDown(self):
        self._authorization.stop()

    def add(self, fn, **kw):
        defaults = dict(name="echo", description="Echo text back.", params_model=EchoParams, fn=fn)
        defaults.update(kw)
        return self.reg.register(ToolSpec(**defaults))

    def test_duplicate_registration_is_rejected(self):
        self.add(lambda **k: "x")
        with self.assertRaises(ValueError):
            self.add(lambda **k: "y")
        self.add(lambda **k: "z", )  if False else None
        self.reg.register(ToolSpec(name="echo", description="d", params_model=EchoParams, fn=lambda **k: "y"), replace=True)

    def test_unknown_tool(self):
        r = self.reg.execute("nope", {})
        self.assertEqual((r.status, r.code), (Status.FAILED, "unknown_tool"))

    def test_invalid_arguments_do_not_run_the_tool(self):
        calls = []
        self.add(lambda **k: calls.append(k) or "ran")
        r = self.reg.execute("echo", {"mode": "zzz"})
        self.assertEqual((r.status, r.code), (Status.FAILED, "invalid_arguments"))
        self.assertIn("mode", r.message)
        self.assertEqual(calls, [])

    def test_exception_becomes_failed_and_is_logged(self):
        def boom(**k):
            raise RuntimeError("kaboom")
        self.add(boom)
        with self.assertLogs("src.core.tool_spec", level="ERROR"):
            r = self.reg.execute("echo", {})
        self.assertEqual((r.status, r.code), (Status.FAILED, "exception"))
        self.assertIn("kaboom", r.message)

    def test_legacy_return_values_are_wrapped(self):
        self.add(lambda **k: "hello")
        r = self.reg.execute("echo", {"text": "hi"})
        self.assertEqual((r.status, r.message, r.code), (Status.OK, "hello", "legacy_str"))
        self.assertFalse(r.verified)                                        # legacy strings carry no evidence
        self.reg.register(ToolSpec(name="d", description="d", params_model=EchoParams, fn=lambda **k: {"message": "m", "x": 1}))
        self.assertEqual(self.reg.execute("d").observation["x"], 1)
        self.reg.register(ToolSpec(name="n", description="d", params_model=EchoParams, fn=lambda **k: None))
        self.assertEqual(self.reg.execute("n").code, "no_result")

    def test_fault_injection_ok_with_bad_evidence_is_downgraded(self):
        """A tool that claims OK while its own evidence says the state did not change must NOT be OK."""
        self.add(lambda **k: ToolResult.ok("done", evidence=[Evidence(kind="state", detail="unchanged", ok=False)]))
        r = self.reg.execute("echo")
        self.assertEqual(r.status, Status.UNVERIFIED)
        self.assertIn("unchanged", r.message)

    def test_verify_hook_adds_evidence_or_downgrades(self):
        self.add(lambda **k: "ok", verification="hook", verify=lambda p, res: True)
        self.assertTrue(self.reg.execute("echo").verified)
        self.reg.register(ToolSpec(name="v2", description="d", params_model=EchoParams, fn=lambda **k: "ok",
                                   verify=lambda p, res: Evidence(kind="file", detail="missing", ok=False)))
        self.assertEqual(self.reg.execute("v2").status, Status.UNVERIFIED)
        def explode(p, res):
            raise ValueError("verify broke")
        self.reg.register(ToolSpec(name="v3", description="d", params_model=EchoParams, fn=lambda **k: "ok", verify=explode))
        with self.assertLogs("src.core.tool_spec", level="ERROR"):
            r3 = self.reg.execute("v3")
        self.assertEqual(r3.status, Status.UNVERIFIED)

    def test_failed_result_is_never_verified(self):
        called = []
        self.add(lambda **k: ToolResult.failed("bad"), verify=lambda p, r: called.append(1) or True)
        self.assertEqual(self.reg.execute("echo").status, Status.FAILED)
        self.assertEqual(called, [])                                        # verify only runs on OK

    def test_dynamic_risk_tier(self):
        spec = self.add(lambda **k: "x", risk_tier=RiskTier.T1,
                        risk_fn=lambda a: RiskTier.T2 if a.get("loud") else RiskTier.T1)
        self.assertEqual(spec.risk_for({}), RiskTier.T1)
        self.assertEqual(spec.risk_for({"loud": True}), RiskTier.T2)
        bad = self.add(lambda **k: "x", name="b", risk_fn=lambda a: 1 / 0)
        with self.assertLogs("src.core.tool_spec", level="ERROR"):
            self.assertEqual(bad.risk_for({}), RiskTier.T3)                 # a broken risk function fails closed

    def test_schema_line_golden(self):
        spec = self.add(lambda **k: "x")
        self.assertEqual(
            spec.schema_line(),
            '- echo(text="<what to echo>", mode="a|b", loud="true|false", count="<number>", note="<note>") -> Echo text back.')

    def test_llm_visibility_and_listing(self):
        self.add(lambda **k: "x")
        self.reg.register(ToolSpec(name="hidden", description="h", params_model=EchoParams, fn=lambda **k: "x", llm_visible=False))
        self.assertEqual(self.reg.names(), ["echo", "hidden"])
        self.assertEqual([s.name for s in self.reg.llm_visible_specs()], ["echo"])
        self.assertEqual(len(self.reg.schema_lines()), 1)

    def test_decorator_registers_and_returns_function(self):
        @tool("deco_tool", "Decorated.", EchoParams, registry=self.reg, roles=("x",))
        def f(text="", **kw):
            return f"got {text}"
        self.assertEqual(f(text="a"), "got a")                              # still directly callable
        self.assertEqual(self.reg.execute("deco_tool", {"text": "b"}).message, "got b")
        self.assertEqual(self.reg.get("deco_tool").roles, ("x",))


# ---------------------------------------------------------------------------
class FakeUser32:
    """Programmable stand-in for user32. Behavior flags decide whether Windows 'cooperates'."""
    def __init__(self, focus_works=True, close_works=True, minimize_works=True, maximize_works=True, fg=1):
        self.focus_works, self.close_works = focus_works, close_works
        self.minimize_works, self.maximize_works = minimize_works, maximize_works
        self.fg, self.iconic, self.zoomed, self.closed, self.calls = fg, False, False, False, []

    def GetForegroundWindow(self): return self.fg
    def IsIconic(self, h): return self.iconic
    def IsZoomed(self, h): return self.zoomed
    def IsWindow(self, h): return not self.closed
    def IsWindowVisible(self, h): return not self.closed
    def keybd_event(self, *a): self.calls.append("keybd_event")

    def ShowWindow(self, h, cmd):
        self.calls.append(f"ShowWindow:{cmd}")
        if cmd == 6 and self.minimize_works: self.iconic = True
        if cmd == 3 and self.maximize_works: self.zoomed = True
        if cmd in (5, 9): self.iconic = False

    def SetForegroundWindow(self, h):
        self.calls.append("SetForegroundWindow")
        if self.focus_works: self.fg = h

    def PostMessageW(self, h, msg, w, l):
        self.calls.append(f"PostMessageW:{msg:#x}")
        if self.close_works: self.closed = True


class WindowToolCase(unittest.TestCase):
    def setUp(self):
        from src.tools import window_tools
        self._security_patches = [
            mock.patch(
                "src.core.tool_spec.authorize_tool_action",
                return_value={"decision": "allow", "action": "window_switch"},
            ),
            mock.patch(
                "src.agent.tool_registry.authorize_tool_action",
                return_value={"decision": "allow", "action": "window_switch"},
            ),
        ]
        for patcher in self._security_patches:
            patcher.start()
        self.wt = window_tools
        self._orig = (window_tools._user32, window_tools._find_window)
        window_tools._find_window = lambda target="": {"hwnd": 101, "title": "YouTube - Chrome"}
        self.set_fake(FakeUser32())

    def tearDown(self):
        self.wt._user32, self.wt._find_window = self._orig
        for patcher in self._security_patches:
            patcher.stop()

    def set_fake(self, fake):
        self.fake = fake
        self.wt._user32 = lambda: fake


class TestWindowTool(WindowToolCase):
    def test_focus_ok_has_evidence_and_legacy_message(self):
        r = self.wt.window_control_impl("focus", "youtube")
        self.assertEqual((r.status, r.message), (Status.OK, "Switched to YouTube - Chrome."))
        self.assertTrue(r.verified)
        self.assertEqual(r.evidence[0].kind, "foreground_window")

    def test_focus_blocked_is_unverified_with_legacy_message(self):
        self.set_fake(FakeUser32(focus_works=False))
        r = self.wt.window_control_impl("focus", "youtube")
        self.assertEqual(r.status, Status.UNVERIFIED)
        self.assertIn("focus blocked", r.message)
        self.assertFalse(r.verified)

    def test_minimize_verified_and_undo(self):
        r = self.wt.window_control_impl("minimize", "youtube")
        self.assertEqual((r.status, r.message), (Status.OK, "Minimized YouTube - Chrome."))
        self.assertEqual(r.undo.tool, "window_control")
        self.assertEqual(r.undo.args["action"], "restore")

    def test_minimize_that_does_not_happen_is_unverified(self):
        self.set_fake(FakeUser32(minimize_works=False))
        r = self.wt.window_control_impl("minimize", "x")
        self.assertEqual(r.status, Status.UNVERIFIED)
        self.assertIsNone(r.undo)
        self.assertEqual(r.side_effects, [])

    def test_maximize_needs_both_foreground_and_zoom(self):
        self.assertEqual(self.wt.window_control_impl("maximize", "x").status, Status.OK)
        self.set_fake(FakeUser32(maximize_works=False))
        r = self.wt.window_control_impl("maximize", "x")
        self.assertEqual(r.status, Status.UNVERIFIED)
        self.assertIn("maximize nahi hua", r.message)

    def test_close_verified_and_ignored(self):
        r = self.wt.window_control_impl("close", "youtube")
        self.assertEqual((r.status, r.message), (Status.OK, "Closed YouTube - Chrome."))
        self.assertIn("PostMessageW:0x10", self.fake.calls)
        self.set_fake(FakeUser32(close_works=False))
        r = self.wt.window_control_impl("close", "youtube")
        self.assertEqual(r.status, Status.UNVERIFIED)
        self.assertIn("abhi bhi khuli hai", r.message)

    def test_no_window_and_unknown_action(self):
        self.wt._find_window = lambda target="": None
        r = self.wt.window_control_impl("focus", "zzz")
        self.assertEqual((r.status, r.code, r.message), (Status.FAILED, "no_window", "Koi matching open window nahi mili (zzz)."))
        self.assertEqual(self.wt.window_control_impl("explode", "x").code, "unknown_action")

    def test_action_aliases(self):
        for alias, canon in (("band", "close"), ("switch", "focus"), ("minimise", "minimize"), ("Full Screen", "maximize"), ("normal", "restore")):
            self.assertEqual(self.wt.normalize_action(alias), canon)
        self.assertIsNone(self.wt.normalize_action("delete"))

    def test_registered_spec_and_validation(self):
        from src.core.tool_spec import REGISTRY, discover_tools
        discover_tools()
        spec = REGISTRY.get("window_control")
        self.assertIsNotNone(spec)
        self.assertEqual(spec.risk_tier, RiskTier.T1)
        self.assertEqual(spec.privacy_class, PrivacyClass.INTERNAL)
        self.assertEqual(spec.schema_line(),
                         '- window_control(action="focus|minimize|maximize|restore|close", target="<window name, or empty for the active window>") -> '
                         'Focus, minimize, maximize, restore or close an already open window (result is verified).')
        self.assertEqual(REGISTRY.execute("window_control", {"action": "band", "target": "yt"}).message, "Closed YouTube - Chrome.")
        bad = REGISTRY.execute("window_control", {"action": "explode"})
        self.assertEqual((bad.status, bad.code), (Status.FAILED, "invalid_arguments"))
        self.assertEqual(self.fake.calls.count("PostMessageW:0x10"), 1)    # invalid call did not touch the window

    def test_legacy_wrapper_returns_same_strings(self):
        from src.agent.tool_registry import tool_window_control
        self.assertEqual(tool_window_control("focus", "youtube"), "Switched to YouTube - Chrome.")
        self.assertEqual(tool_window_control("minimise", "x"), "Minimized YouTube - Chrome.")
        self.assertEqual(tool_window_control("explode", "x"), "Unknown window action: explode")


class TestAliasConfig(unittest.TestCase):
    def test_aliases_are_loaded_from_configuration(self):
        from src.tools import window_tools as wt
        with mock.patch.object(
            wt,
            "load_window_aliases",
            return_value={"notes": ["notepad", "notepad.exe"]},
        ), mock.patch.object(
            wt,
            "load_app_aliases",
            return_value={"app_aliases": {"google chrome": ["chrome", "brave"]}},
        ):
            aliases = wt.load_aliases()
        self.assertEqual(aliases["notes"], ("notepad", "notepad.exe"))
        self.assertEqual(aliases["google chrome"], ("google chrome", "chrome", "brave"))
        self.assertEqual(aliases["brave"], ("google chrome", "chrome", "brave"))


# ---------------------------------------------------------------------------
class TestRouterV2(WindowToolCase):
    def setUp(self):
        super().setUp()
        self.tmp = Path(tempfile.mkdtemp())
        self._old_path, self._old_cache = features.FEATURES_PATH, dict(features._CACHE)
        features.FEATURES_PATH = self.tmp / "features.json"
        features._CACHE.update(mtime=None, data=None)
        from src.agent import tool_router
        self.tr = tool_router
        self._ctx = (tool_router.build_live_os_context, tool_router.format_context_for_prompt)
        tool_router.build_live_os_context = lambda: {}
        tool_router.format_context_for_prompt = lambda c: "ctx"

    def tearDown(self):
        features.FEATURES_PATH = self._old_path
        features._CACHE.clear(); features._CACHE.update(self._old_cache)
        self.tr.build_live_os_context, self.tr.format_context_for_prompt = self._ctx
        super().tearDown()

    def flag(self, on):
        features.FEATURES_PATH.write_text(json.dumps({"tools_v2": on}), encoding="utf-8")
        features._CACHE.update(mtime=None, data=None)

    def llm(self, tool_name, args):
        reply = json.dumps({"detected_lang": "en", "mode": "tool", "reply": "",
                            "steps": [{"tool": tool_name, "args": args}]})
        self.prompts = []
        return lambda prompt: (self.prompts.append(prompt), reply)[1]

    def test_flag_off_uses_legacy_prompt_and_tools(self):
        self.flag(False)
        self.assertIsNone(self.tr._tools_v2_registry())
        self.assertEqual(self.tr.tool_schemas_text(None), self.tr.TOOL_SCHEMAS)
        out = self.tr.run_autonomous_brain("band kar", self.llm("window_control", {"action": "close", "target": "yt"}))
        self.assertEqual(out, "Closed YouTube - Chrome.")                   # legacy TOOLS path (string)
        self.assertIn('window_control(action="maximize|minimize|restore|focus|close"', self.prompts[0])

    def test_flag_on_generates_schema_once_and_uses_registry(self):
        self.flag(True)
        out = self.tr.run_autonomous_brain("band kar", self.llm("window_control", {"action": "close", "target": "yt"}))
        self.assertEqual(out, "Closed YouTube - Chrome.")
        prompt = self.prompts[0]
        self.assertEqual(prompt.count("- window_control("), 1)             # legacy line replaced, not duplicated
        self.assertIn('action="focus|minimize|maximize|restore|close"', prompt)
        self.assertIn("- open_item(", prompt)                              # legacy-only tools are still listed

    def test_flag_on_failure_is_reported_not_swallowed(self):
        self.flag(True)
        out = self.tr.run_autonomous_brain("x", self.llm("window_control", {"action": "explode"}))
        self.assertIn("invalid arguments", out)

    def test_flag_on_unverified_result_is_spoken_honestly(self):
        self.flag(True)
        self.set_fake(FakeUser32(close_works=False))
        out = self.tr.run_autonomous_brain("x", self.llm("window_control", {"action": "close", "target": "yt"}))
        self.assertIn("abhi bhi khuli hai", out)
        self.assertNotIn("Closed", out)

    def test_unknown_tool_still_returns_none(self):
        self.flag(True)
        self.assertIsNone(self.tr.run_autonomous_brain("x", self.llm("no_such_tool", {})))

    def test_prompt_has_no_stray_tab_or_hardcoded_name(self):
        self.flag(False)
        self.tr.run_autonomous_brain("x", self.llm("no_such_tool", {}))
        self.assertNotIn("\t", self.prompts[0])
        self.assertNotIn("Ayush's", self.prompts[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
