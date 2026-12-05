"""Focused routing, window matching, and security-policy regression tests."""

import unittest
import sys
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for path in (str(ROOT), str(ROOT / "tests" / "eval")):
    if path not in sys.path:
        sys.path.insert(0, path)

import effects

effects.install_global_guards(stub_windows=sys.platform != "win32")

from src import commands
from src import action_memory, file_manager
from src.config_loader import (
    get_numbered_selection_config,
    load_app_aliases,
    load_security_policy,
)
from src.routing_policy import classify_filesystem_request, is_recent_pdf_location_request
from src.numbered_selection import parse_numbered_selection
from src.security_guard import (
    authorize_tool_action,
    is_protected_path,
    redact_sensitive_text,
)
from src import target_resolver


class RoutingPrivacyUpgradeTests(unittest.TestCase):
    def test_numbered_result_selection_accepts_compact_and_ordinal_phrasing(self):
        with (
            mock.patch.object(commands, "_open_catalog_first", return_value=None),
            mock.patch.object(commands, "_handle_vision_commands", return_value=None),
            mock.patch.object(commands, "open_search_result", return_value="selected result") as open_result,
        ):
            self.assertEqual(commands.execute_command("open result4"), "selected result")
            open_result.assert_called_with("4")

            self.assertEqual(
                commands.execute_command("open fourth number screenshot folder"),
                "selected result",
            )
            open_result.assert_called_with("4")

        selection_config = get_numbered_selection_config()
        self.assertTrue(selection_config["ordinal_words"])

    def test_numbered_selection_parser_accepts_configured_phrases_and_ordinals(self):
        examples = {
            "first": 1,
            "second": 2,
            "third": 3,
            "fourth": 4,
            "1st": 1,
            "2nd": 2,
            "3rd": 3,
            "4th": 4,
            "open number 4": 4,
            "switch to 2": 2,
            "pick 1": 1,
            "open second one": 2,
            "open result2": 2,
        }
        for phrase, expected_index in examples.items():
            with self.subTest(phrase=phrase):
                self.assertEqual(
                    parse_numbered_selection(phrase)["index"],
                    expected_index,
                )

    def test_window_disambiguation_followup_selects_exact_candidate(self):
        memory = action_memory.GLOBAL_ACTION_MEMORY
        memory.set_disambiguation(
            [
                {
                    "type": "window",
                    "name": "Agents",
                    "payload": {"hwnd": 101},
                },
                {
                    "type": "window",
                    "name": "Release Notes",
                    "payload": {"hwnd": 202},
                },
            ],
            action="switch",
            expected_type="window",
            ttl_seconds=float(get_numbered_selection_config()["context_ttl_sec"]),
        )
        with (
            mock.patch.object(commands, "_open_catalog_first", return_value=None),
            mock.patch.object(commands, "_handle_vision_commands", return_value=None),
            mock.patch.object(target_resolver, "focus_window_handle", return_value="switched"),
        ):
            self.assertEqual(commands.execute_command("switch to 2"), "switched")
            target_resolver.focus_window_handle.assert_called_once_with(202, "Release Notes")
            memory.set_disambiguation(
                [
                    {"type": "window", "name": "Agents", "payload": {"hwnd": 101}},
                    {"type": "window", "name": "Release Notes", "payload": {"hwnd": 202}},
                ],
                action="switch",
                expected_type="window",
                ttl_seconds=float(get_numbered_selection_config()["context_ttl_sec"]),
            )
            target_resolver.focus_window_handle.reset_mock()
            self.assertEqual(commands.execute_command("open second one"), "switched")
            target_resolver.focus_window_handle.assert_called_once_with(202, "Release Notes")
        self.assertIsNone(memory.get_disambiguation())

    @unittest.skipUnless(__import__("os").name == "nt", "live-window matching requires Windows")
    def test_window_tie_break_prefers_other_active_app_window_with_title_match(self):
        windows = [
            {"title": "Agents", "exe": "Code.exe", "hwnd": 101, "pid": 0},
            {
                "title": "Release Notes - Visual Studio Code",
                "exe": "Code.exe",
                "hwnd": 202,
                "pid": 0,
            },
        ]
        with (
            mock.patch.object(target_resolver, "get_visible_windows", return_value=windows),
            mock.patch.object(target_resolver, "get_foreground_window_handle", return_value=101),
        ):
            resolution = target_resolver.resolve_target(
                "vs code",
                expected_type="window",
                action="switch",
            )

        self.assertEqual(resolution["status"], "ambiguous")
        self.assertEqual(resolution["candidates"][0]["payload"]["hwnd"], 202)

    def test_excluded_search_directories_are_filtered_from_local_results(self):
        excluded = {
            "path": r"C:\Android\Sdk\sources\android\opengl\Result.java",
            "name": "Result.java",
            "is_dir": False,
            "score": 500,
        }
        allowed = {
            "path": r"C:\Users\tester\Documents\screenshot folder",
            "name": "screenshot folder",
            "is_dir": True,
            "score": 500,
        }
        with (
            mock.patch.object(file_manager, "search_index", return_value=[excluded, allowed]),
            mock.patch.object(file_manager, "_index_has_data", return_value=True),
        ):
            results = file_manager.find_items("screenshot folder", remember=False)

        self.assertEqual([item["name"] for item in results], ["screenshot folder"])
        self.assertTrue(load_app_aliases()["search_excluded_dirs"])

    def test_search_minimum_relevance_score_is_configured(self):
        row = (
            r"C:\Users\tester\Documents\unrelated.txt",
            "unrelated.txt",
            "unrelated.txt",
            "unrelated",
            ".txt",
            0,
            0,
            0,
            1,
        )
        connection = mock.Mock()
        connection.execute.return_value.fetchall.return_value = [row] * 20
        with (
            mock.patch.object(file_manager, "_index_has_data", return_value=True),
            mock.patch.object(file_manager, "_connect", return_value=connection),
            mock.patch.object(file_manager, "_score_candidate", return_value=100),
        ):
            self.assertEqual(file_manager.search_index("query"), [])

    def test_execute_command_configured_routes_do_not_shadow_config_loaders(self):
        with (
            mock.patch.object(commands, "open_target", return_value="opened folder") as open_target,
            mock.patch.object(commands, "window_target_action", return_value="switched window") as switch_window,
            mock.patch.object(commands, "find_only", return_value="local folder search") as find_only,
        ):
            self.assertEqual(commands.execute_command("open screenshot folder"), "opened folder")
            open_target.assert_called_once_with("screenshot", expected_type="folder")

            self.assertEqual(commands.execute_command("switch to chrome"), "switched window")
            switch_window.assert_called_once_with("switch", "chrome")

            switch_window.reset_mock()
            self.assertEqual(commands.execute_command("switch to vs code"), "switched window")
            switch_window.assert_called_once_with("switch", "vs code")

            self.assertEqual(
                commands.execute_command("screenshot folder in file manager"),
                "local folder search",
            )
            find_only.assert_called_once_with("screenshot", kind="folder", limit=5)

    def test_screenshot_folder_search_uses_local_file_search(self):
        calls = []
        with mock.patch.object(
            commands,
            "find_only",
            side_effect=lambda target, **kwargs: calls.append((target, kwargs)) or "local search",
        ):
            result = commands.execute_command("can you find my screenshot folder")

        self.assertEqual(result, "local search")
        self.assertEqual(calls, [("screenshot", {"kind": "folder", "limit": 5})])

    def test_file_manager_folder_query_does_not_match_recent_pdf(self):
        query = "screenshot folder in file manager"
        request = classify_filesystem_request(query)

        self.assertEqual(request, {"target": "screenshot", "kind": "folder"})
        self.assertFalse(is_recent_pdf_location_request(query))
        calls = []
        with mock.patch.object(
            commands,
            "find_only",
            side_effect=lambda target, **kwargs: calls.append((target, kwargs)) or "Explorer folder search",
        ):
            self.assertEqual(commands.execute_command(query), "Explorer folder search")
        self.assertEqual(len(calls), 1)

    @unittest.skipUnless(__import__("os").name == "nt", "live-window matching requires Windows")
    def test_vs_code_process_matches_generic_window_title(self):
        windows = [{
            "title": "Agents",
            "exe": "Code.exe",
            "hwnd": 101,
            "pid": 0,
        }]
        query = target_resolver._clean_query_for_type("switch to vs code", "window")
        with mock.patch.object(target_resolver, "get_visible_windows", return_value=windows):
            resolution = target_resolver.resolve_target(
                query,
                expected_type="window",
                action="focus",
            )

        self.assertEqual(resolution["status"], "ok")
        candidates = resolution["candidates"]
        self.assertEqual(len(candidates), 1)
        self.assertGreaterEqual(
            candidates[0]["confidence"],
            float(load_app_aliases()["single_clear_window_threshold"]),
        )

    @unittest.skipUnless(__import__("os").name == "nt", "live-window matching requires Windows")
    def test_phonetic_crone_matches_single_chrome_window(self):
        windows = [{
            "title": "Downloads",
            "exe": "chrome.exe",
            "hwnd": 202,
            "pid": 0,
        }]
        query = target_resolver._clean_query_for_type("minimize crone", "window")
        with mock.patch.object(target_resolver, "get_visible_windows", return_value=windows):
            resolution = target_resolver.resolve_target(
                query,
                expected_type="window",
                action="minimize",
            )

        self.assertEqual(resolution["status"], "ok")
        candidates = resolution["candidates"]
        self.assertEqual(len(candidates), 1)
        self.assertGreaterEqual(
            candidates[0]["confidence"],
            float(load_app_aliases()["fuzzy_match_threshold"]),
        )

    def test_security_policy_redacts_secrets_and_blocks_protected_paths(self):
        policy = load_security_policy()
        secret = "gsk_" + ("a" * 24)
        self.assertNotIn(secret, redact_sensitive_text("api_key=" + secret))
        protected_path = r"C:\Users\tester\project\.env"
        self.assertTrue(is_protected_path(protected_path))
        self.assertEqual(
            authorize_tool_action("open_item", {"target": protected_path})["decision"],
            "blocked",
        )
        self.assertEqual(
            authorize_tool_action("window_control", {"action": "close"})["decision"],
            "allow",
        )
        self.assertTrue(policy["protected_path_patterns"])


if __name__ == "__main__":
    unittest.main()
