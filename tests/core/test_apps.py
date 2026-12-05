"""Unit tests for the open_app tool and the apps-first routing helper (Drop 2.1).

    python -m unittest discover -s tests/core -v
"""
import json
import tempfile
import unittest
from pathlib import Path

import _bootstrap  # noqa: F401
from test_core import FakeUser32

from src.core import features
from src.core.results import Status, ToolResult
from src.tools import app_tools as at
from src.tools import window_tools as wt

VSCODE_APP = {"status": "ok", "candidates": [], "candidate": {
    "type": "app", "name": "Visual Studio Code", "path": "", "score": 97,
    "payload": {"launchable": True, "source": "start_apps", "app_id": "Microsoft.VisualStudioCode", "name": "Visual Studio Code"}}}
VSCODE_WIN = {"hwnd": 777, "title": "Welcome - Visual Studio Code", "exe": "C:\\Programs\\Microsoft VS Code\\Code.exe", "class": "x"}


class AppCase(unittest.TestCase):
    def setUp(self):
        self._orig = {n: getattr(at, n) for n in ("_resolve_window", "_resolve_app", "_launch", "_visible_windows", "_verify_seconds", "_catalog_find")}
        at._catalog_find = lambda name: None          # these tests cover the resolver path; the catalog has its own tests
        self._orig_wt = wt._user32
        self.launched = []
        self.windows_calls = 0
        at._resolve_window = lambda name: {"status": "none", "candidates": []}
        at._resolve_app = lambda name: VSCODE_APP
        at._launch = lambda payload: (self.launched.append(payload), "Launching VS Code.")[1]
        at._verify_seconds = lambda: 0.2
        self.after_launch = [VSCODE_WIN]
        def windows():
            self.windows_calls += 1
            return [] if self.windows_calls == 1 else self.after_launch
        at._visible_windows = windows
        self.fake = FakeUser32()
        wt._user32 = lambda: self.fake

    def tearDown(self):
        for n, v in self._orig.items():
            setattr(at, n, v)
        wt._user32 = self._orig_wt


class TestOpenApp(AppCase):
    def test_launch_is_verified_by_a_new_window(self):
        r = at.open_app_impl("vs code")
        self.assertEqual((r.status, r.message), (Status.OK, "Opening Visual Studio Code."))
        self.assertTrue(r.verified)
        self.assertEqual(self.launched[0]["app_id"], "Microsoft.VisualStudioCode")
        self.assertEqual(r.observation["already_running"], False)

    def test_launched_but_no_window_is_unverified(self):
        self.after_launch = []
        r = at.open_app_impl("vs code")
        self.assertEqual(r.status, Status.UNVERIFIED)
        self.assertIn("abhi dikhi nahi", r.message)
        self.assertEqual(len(self.launched), 1)                       # it did try

    def test_preexisting_window_does_not_count_as_verification(self):
        calls = {"n": 0}
        def windows():
            calls["n"] += 1
            return [VSCODE_WIN]                                       # same hwnd before and after
        at._visible_windows = windows
        self.assertEqual(at.open_app_impl("vs code").status, Status.UNVERIFIED)

    def test_running_window_is_focused_not_relaunched(self):
        at._resolve_window = lambda name: {"status": "ok", "candidate": {"type": "window", "name": "main.py - Visual Studio Code", "payload": {"hwnd": 101}}}
        r = at.open_app_impl("vs code")
        self.assertEqual((r.status, r.message), (Status.OK, "Switched to main.py - Visual Studio Code."))
        self.assertTrue(r.observation["already_running"])
        self.assertEqual(self.launched, [])
        self.fake_blocked = FakeUser32(focus_works=False)
        wt._user32 = lambda: self.fake_blocked
        self.assertEqual(at.open_app_impl("vs code").status, Status.UNVERIFIED)

    def test_ambiguous_asks_and_launches_nothing(self):
        at._resolve_app = lambda name: {"status": "ambiguous", "candidates": [
            {"type": "app", "name": "Visual Studio Code", "score": 88}, {"type": "app", "name": "Visual Studio 2022", "score": 86}]}
        r = at.open_app_impl("visual studio")
        self.assertEqual((r.status, r.code), (Status.NEEDS_CONFIRMATION, "ambiguous"))
        self.assertEqual([c["name"] for c in r.observation["candidates"]], ["Visual Studio Code", "Visual Studio 2022"])
        self.assertEqual(self.launched, [])

    def test_not_found_empty_and_launch_failed(self):
        at._resolve_app = lambda name: {"status": "none", "candidates": []}
        self.assertEqual(at.open_app_impl("flurbo").code, "not_found")
        self.assertEqual(at.open_app_impl("   ").code, "empty_name")
        at._resolve_app = lambda name: VSCODE_APP
        at._launch = lambda payload: None
        r = at.open_app_impl("vs code")
        self.assertEqual((r.status, r.code), (Status.FAILED, "launch_failed"))

    def test_resolver_returning_a_file_is_never_launched(self):
        at._resolve_app = lambda name: {"status": "ok", "candidates": [], "candidate": {"type": "folder", "name": "core", "payload": {}}}
        self.assertEqual(at.open_app_impl("code").code, "not_found")
        self.assertEqual(self.launched, [])

    def test_spec_is_registered_and_validated(self):
        from src.core.tool_spec import REGISTRY, discover_tools
        discover_tools()
        spec = REGISTRY.get("open_app")
        self.assertEqual(spec.schema_line(),
                         '- open_app(name="<app name, e.g. vs code, notepad, chrome>") -> '
                         'Open an installed app by name (or focus it if already running). The result is verified.')
        bad = REGISTRY.execute("open_app", {})
        self.assertEqual((bad.status, bad.code), (Status.FAILED, "invalid_arguments"))
        self.assertEqual(self.launched, [])


class TestNewWindowMatching(unittest.TestCase):
    def setUp(self):
        self._orig = at._visible_windows

    def tearDown(self):
        at._visible_windows = self._orig

    def set(self, wins):
        at._visible_windows = lambda: wins

    def test_matches_by_name_exe_or_tokens(self):
        self.set([{"hwnd": 5, "title": "Untitled - Notepad", "exe": "notepad.exe", "class": ""}])
        self.assertTrue(at._new_window_matches(set(), "Notepad", ""))
        self.set([{"hwnd": 6, "title": "song title", "exe": "C:\\x\\Spotify.exe", "class": ""}])
        self.assertTrue(at._new_window_matches(set(), "Music Player", "C:\\x\\Spotify.exe"))     # exe stem
        self.set([{"hwnd": 7, "title": "Visual Studio Code", "exe": "", "class": ""}])
        self.assertTrue(at._new_window_matches(set(), "Visual Studio Code", ""))

    def test_ignores_old_unrelated_and_malformed_windows(self):
        self.set([{"hwnd": 5, "title": "Untitled - Notepad", "exe": "notepad.exe", "class": ""}])
        self.assertFalse(at._new_window_matches({5}, "Notepad", ""))                            # existed before
        self.set([{"hwnd": 8, "title": "Some Other App", "exe": "other.exe", "class": ""}])
        self.assertFalse(at._new_window_matches(set(), "Notepad", ""))
        self.set([{"hwnd": None, "title": "Notepad", "exe": "notepad.exe"}, {"title": "Notepad"}])
        self.assertFalse(at._new_window_matches(set(), "Notepad", ""))


# ---------------------------------------------------------------------------
class TestOpenPreferApp(unittest.TestCase):
    def setUp(self):
        from src import commands
        from src.core import tool_spec
        self.commands, self.tool_spec = commands, tool_spec
        self._orig_exec = tool_spec.execute_tool
        self._orig_path, self._orig_cache = features.FEATURES_PATH, dict(features._CACHE)
        features.FEATURES_PATH = Path(tempfile.mkdtemp()) / "features.json"
        self.calls = []
        self.reply = ToolResult.ok("Opening X.")
        tool_spec.execute_tool = lambda name, args=None: (self.calls.append((name, args)), self.reply)[1]
        self.set_flag(True)

    def tearDown(self):
        self.tool_spec.execute_tool = self._orig_exec
        features.FEATURES_PATH = self._orig_path
        features._CACHE.clear(); features._CACHE.update(self._orig_cache)

    def set_flag(self, on):
        features.FEATURES_PATH.write_text(json.dumps({"open_app_first": on}), encoding="utf-8")
        features._CACHE.update(mtime=None, data=None)

    def test_ok_and_unverified_are_spoken(self):
        self.assertEqual(self.commands._open_prefer_app("vs code"), "Opening X.")
        self.assertEqual(self.calls, [("open_app", {"name": "vs code"})])
        self.reply = ToolResult.unverified("launched but not seen")
        self.assertEqual(self.commands._open_prefer_app("vs code"), "launched but not seen")

    def test_ambiguous_failed_and_denied_fall_back_to_the_old_resolver(self):
        for res in (ToolResult.needs_confirmation("which one?"), ToolResult.failed("not found"), ToolResult.denied("no")):
            self.reply = res
            self.assertIsNone(self.commands._open_prefer_app("x"))

    def test_flag_off_does_not_even_call_the_tool(self):
        self.set_flag(False)
        self.assertIsNone(self.commands._open_prefer_app("vs code"))
        self.assertEqual(self.calls, [])

    def test_default_flag_is_on_and_tool_crash_falls_back(self):
        features.FEATURES_PATH = Path(tempfile.mkdtemp()) / "missing.json"
        features._CACHE.update(mtime=None, data=None)
        self.assertTrue(features.is_enabled("open_app_first"))
        self.set_flag(True)
        def boom(*a, **k):
            raise RuntimeError("kaboom")
        self.tool_spec.execute_tool = boom
        with self.assertLogs("src.commands", level="ERROR"):
            self.assertIsNone(self.commands._open_prefer_app("x"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
