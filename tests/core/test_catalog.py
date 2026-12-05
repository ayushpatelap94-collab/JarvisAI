"""Unit tests for the app catalog, the verb lexicon, the catalog path of open_app and the commands hook (Drop 2.2).

    python -m unittest discover -s tests/core -v
"""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from test_core import FakeUser32

from src.core import app_catalog as cat
from src.core import features, intent_lexicon as lex
from src.core.results import Status, ToolResult
from src.tools import app_tools as at
from src.tools import window_tools as wt


def tmp_json(data) -> Path:
    p = Path(tempfile.mkdtemp()) / "x.json"
    p.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
    return p


class PathSwap(unittest.TestCase):
    """Point a module's config path at a temp file for the duration of a test."""
    def swap(self, module, attr, cache, value):
        old_val, old_cache = getattr(module, attr), dict(cache)
        setattr(module, attr, value)
        cache.update(mtime=None, data=None if "data" in cache and cache["data"] is None else cache.get("data"))
        self.addCleanup(lambda: (setattr(module, attr, old_val), cache.clear(), cache.update(old_cache)))


class TestLexicon(PathSwap):
    def test_launch_phrases(self):
        cases = {
            "open notepad": "notepad", "notepad kholo": "notepad", "vs code khol do": "vs code",
            "Open the Notepad, please!": "notepad", "calculator chalu karo": "calculator",
            "jarvis open chrome": "chrome", "notepad kholo please": "notepad", "ek calculator chalu karo": "calculator",
            "downloads kholo": "downloads", "start menu": "menu",
        }
        for text, want in cases.items():
            self.assertEqual(lex.extract_open_target(text), want, text)

    def test_non_launch_phrases(self):
        for text in ("", "kholo", "open", "what is open source", "ram free kar", "close notepad", None):
            self.assertIsNone(lex.extract_open_target(text), text)

    def test_config_extends_defaults_and_survives_corruption(self):
        self.swap(lex, "LEXICON_PATH", lex._CACHE, tmp_json({"open_suffix": ["shuru karo"], "fillers": ["bhai"]}))
        self.assertEqual(lex.extract_open_target("notepad shuru karo bhai"), "notepad")
        self.assertEqual(lex.extract_open_target("notepad kholo"), "notepad")        # defaults still work
        self.swap(lex, "LEXICON_PATH", lex._CACHE, tmp_json("{ nope"))
        with self.assertLogs("src.core.intent_lexicon", level="ERROR"):
            self.assertEqual(lex.extract_open_target("notepad kholo"), "notepad")


class TestCatalog(PathSwap):
    def test_shipped_catalog_is_valid_and_complete(self):
        entries = cat.load_catalog()
        self.assertEqual([e.name for e in entries],
                         ["File Explorer", "Calculator", "Notepad", "Paint", "Chrome", "VS Code", "Windows Settings", "Task Manager"])
        self.assertFalse(next(e for e in entries if e.name == "File Explorer").reuse_window)

    def test_find_app_by_alias_and_never_fuzzy(self):
        for alias, name in (("vscode", "VS Code"), ("Visual Studio Code", "VS Code"), ("calc", "Calculator"), ("SETTINGS", "Windows Settings")):
            self.assertEqual(cat.find_app(alias).name, name)
        for bad in ("", "menu", "notepad & calc", "notepad; del *", "vs codes", "note", "cal", "code", "visual studio", "set"):
            self.assertIsNone(cat.find_app(bad), bad)

    def test_invalid_entries_are_skipped_and_logged(self):
        good = {"name": "Good", "aliases": ["good"], "launch": {"type": "exec", "args": ["good.exe"]}, "exe": ["good.exe"]}
        self.swap(cat, "CATALOG_PATH", cat._CACHE, tmp_json({"apps": [
            good,
            {"name": "NoLaunchValue", "aliases": ["x"], "launch": {"type": "shell", "command": ""}, "exe": ["x.exe"]},
            {"name": "NoIdentity", "aliases": ["y"], "launch": {"type": "exec", "args": ["y.exe"]}},
            {"name": "BadType", "aliases": ["z"], "launch": {"type": "powershell", "command": "x"}, "exe": ["z.exe"]},
        ]}))
        with self.assertLogs("src.core.app_catalog", level="ERROR") as logs:
            names = [e.name for e in cat.load_catalog()]
        self.assertEqual(names, ["Good"])
        self.assertEqual(len(logs.records), 3)

    def test_missing_and_corrupt_catalog_are_empty_not_fatal(self):
        self.swap(cat, "CATALOG_PATH", cat._CACHE, Path(tempfile.mkdtemp()) / "none.json")
        self.assertEqual(cat.load_catalog(), [])
        self.swap(cat, "CATALOG_PATH", cat._CACHE, tmp_json("{ nope"))
        with self.assertLogs("src.core.app_catalog", level="ERROR"):
            self.assertEqual(cat.load_catalog(), [])

    def test_window_matching_rules(self):
        by = {e.name: e for e in cat.load_catalog()}
        self.assertTrue(cat.window_matches(by["Notepad"], {"title": "x", "exe": "C:\\Windows\\notepad.exe"}))
        self.assertTrue(cat.window_matches(by["Notepad"], {"title": "Untitled - Notepad", "exe": ""}))
        self.assertTrue(cat.window_matches(by["Windows Settings"], {"title": "Settings", "exe": "ApplicationFrameHost.exe"}))
        self.assertFalse(cat.window_matches(by["Windows Settings"], {"title": "Settings - Visual Studio Code", "exe": "Code.exe"}))
        self.assertTrue(cat.window_matches(by["VS Code"], {"title": "Settings - Visual Studio Code", "exe": "Code.exe"}))
        self.assertFalse(cat.window_matches(by["Calculator"], {"title": "Calculator tutorial - Chrome", "exe": "chrome.exe"}))
        self.assertFalse(cat.window_matches(by["Chrome"], {"title": "", "exe": ""}))


# ---------------------------------------------------------------------------
class CatalogToolCase(unittest.TestCase):
    def setUp(self):
        names = ("_visible_windows", "_verify_seconds", "_launch_catalog", "_catalog_find")
        self._orig = {n: getattr(at, n) for n in names}
        self._orig_wt = wt._user32
        self.launched = []
        self.windows = []                   # what is on screen before the launch
        self.after = []                     # what is on screen after
        self.calls = 0
        def vis():
            self.calls += 1
            return list(self.windows if self.calls == 1 else self.after)
        at._visible_windows = vis
        at._verify_seconds = lambda: 0.2
        at._launch_catalog = lambda spec: (self.launched.append(spec), True)[1]
        self.fake = FakeUser32()
        wt._user32 = lambda: self.fake

    def tearDown(self):
        for n, v in self._orig.items():
            setattr(at, n, v)
        wt._user32 = self._orig_wt


class TestOpenCatalogApp(CatalogToolCase):
    def test_launch_then_new_window_is_ok(self):
        self.after = [{"hwnd": 900, "title": "Untitled - Notepad", "exe": "notepad.exe"}]
        r = at.open_app_impl("notepad")
        self.assertEqual((r.status, r.message), (Status.OK, "Opening Notepad."))
        self.assertEqual(self.launched[0].args, ["notepad.exe"])
        self.assertEqual(r.observation["source"], "catalog")

    def test_no_new_window_is_unverified(self):
        r = at.open_app_impl("notepad")
        self.assertEqual(r.status, Status.UNVERIFIED)
        self.assertIn("abhi dikhi nahi", r.message)
        self.assertEqual(len(self.launched), 1)

    def test_running_app_is_focused_not_launched_again(self):
        self.windows = [{"hwnd": 55, "title": "Calculator", "exe": "ApplicationFrameHost.exe"}]
        r = at.open_app_impl("calc")
        self.assertEqual((r.status, r.message), (Status.OK, "Switched to Calculator."))
        self.assertEqual(self.launched, [])
        self.assertTrue(r.observation["already_running"])

    def test_file_explorer_always_opens_a_new_window(self):
        self.windows = [{"hwnd": 55, "title": "Downloads", "exe": "explorer.exe"}]
        self.after = [{"hwnd": 55, "title": "Downloads", "exe": "explorer.exe"}, {"hwnd": 56, "title": "This PC", "exe": "explorer.exe"}]
        r = at.open_app_impl("file explorer")
        self.assertEqual((r.status, len(self.launched)), (Status.OK, 1))

    def test_window_that_existed_before_does_not_verify_a_launch(self):
        self.windows = [{"hwnd": 55, "title": "Downloads", "exe": "explorer.exe"}]
        self.after = list(self.windows)
        self.assertEqual(at.open_app_impl("file explorer").status, Status.UNVERIFIED)

    def test_launch_failure(self):
        at._launch_catalog = lambda spec: False
        r = at.open_app_impl("notepad")
        self.assertEqual((r.status, r.code), (Status.FAILED, "launch_failed"))

    def test_launch_kinds_use_the_right_call(self):
        calls = []
        real_popen, real_start = at.subprocess.Popen, getattr(at.os, "startfile", None)
        at.subprocess.Popen = lambda *a, **k: calls.append(("popen", a, k))
        at.os.startfile = lambda uri: calls.append(("startfile", uri))
        try:
            at._launch_catalog = self._orig["_launch_catalog"]
            L = cat.LaunchSpec
            self.assertTrue(at._launch_catalog(L(type="exec", args=["calc.exe"])))
            self.assertTrue(at._launch_catalog(L(type="shell", command="start chrome")))
            self.assertTrue(at._launch_catalog(L(type="uri", uri="ms-settings:")))
        finally:
            at.subprocess.Popen = real_popen
            if real_start is None:
                del at.os.startfile
            else:
                at.os.startfile = real_start
        self.assertEqual(calls[0], ("popen", (["calc.exe"],), {}))
        self.assertEqual(calls[1], ("popen", ("start chrome",), {"shell": True}))
        self.assertEqual(calls[2], ("startfile", "ms-settings:"))

    def test_user_words_never_become_a_command(self):
        for evil in ("notepad & calc", "notepad; shutdown /s", "code && del /q *"):
            at._catalog_find = self._orig["_catalog_find"]
            self.assertIsNone(at._catalog_find(evil))


# ---------------------------------------------------------------------------
class TestOpenCatalogFirst(unittest.TestCase):
    def setUp(self):
        from src import commands
        from src.core import tool_spec
        self.commands, self.tool_spec = commands, tool_spec
        self._orig_exec = tool_spec.execute_tool
        self._orig_path, self._orig_cache = features.FEATURES_PATH, dict(features._CACHE)
        features.FEATURES_PATH = Path(tempfile.mkdtemp()) / "features.json"
        self.calls, self.reply = [], ToolResult.ok("Opening Notepad.")
        tool_spec.execute_tool = lambda name, args=None: (self.calls.append((name, args)), self.reply)[1]
        self.flag(True)

    def tearDown(self):
        self.tool_spec.execute_tool = self._orig_exec
        features.FEATURES_PATH = self._orig_path
        features._CACHE.clear(); features._CACHE.update(self._orig_cache)

    def flag(self, on):
        features.FEATURES_PATH.write_text(json.dumps({"open_app_first": on}), encoding="utf-8")
        features._CACHE.update(mtime=None, data=None)

    def test_catalog_launch_requests_use_the_tool(self):
        for text in ("open notepad", "notepad kholo", "vs code khol do", "jarvis open the paint please"):
            self.calls.clear()
            self.assertEqual(self.commands._open_catalog_first(text), "Opening Notepad.", text)
            self.assertEqual(self.calls[0][0], "open_app")

    def test_everything_else_is_left_to_the_old_handlers(self):
        for text in ("open downloads", "downloads kholo", "close notepad", "ram free kar", "what is open source", "open flurbo"):
            self.assertIsNone(self.commands._open_catalog_first(text), text)
        self.assertEqual(self.calls, [])

    def test_unverified_is_spoken_failures_fall_back(self):
        self.reply = ToolResult.unverified("launched but not seen")
        self.assertEqual(self.commands._open_catalog_first("open notepad"), "launched but not seen")
        for res in (ToolResult.failed("x"), ToolResult.needs_confirmation("x"), ToolResult.denied("x")):
            self.reply = res
            self.assertIsNone(self.commands._open_catalog_first("open notepad"))

    def test_flag_off_and_crash(self):
        self.flag(False)
        self.assertIsNone(self.commands._open_catalog_first("open notepad"))
        self.flag(True)
        def boom(*a, **k):
            raise RuntimeError("kaboom")
        self.tool_spec.execute_tool = boom
        with self.assertLogs("src.commands", level="ERROR"):
            self.assertIsNone(self.commands._open_catalog_first("open notepad"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
