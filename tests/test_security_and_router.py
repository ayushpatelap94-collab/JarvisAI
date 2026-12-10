from __future__ import annotations

import json
import unittest
from pathlib import Path
from unittest import mock

from src.action_memory import ActionMemory, is_imperative_create, is_question
from src.agent.browser_agent import _is_tor_path
from src.agent.skill_evolver import create_and_load_skill
from src.agent.tool_router import _has_tool_or_os_intent, try_fast_os_reflex
from src.listen import _normalize_stt_mishearings
from src.llm_client import _compact_messages, _is_structured_internal_prompt
from src.security_guard import (
    authorize_tool_action,
    is_privacy_sensitive_window,
    is_protected_path,
    redact_messages,
    redact_sensitive_text,
)
from src.smart_ears import strip_wake_prefix
from src.speak import _concise_text, clean_markdown

PROJECT_ROOT = Path(__file__).resolve().parents[1]


class TestToolRouterGate(unittest.TestCase):
    def test_plain_chat_skips_os_router(self):
        plain_queries = [
            "",
            "   ",
            "who is our prime minister",
            "what is photosynthesis",
            "explain recursion in python",
            "who is the world chess champion",
            "tell me a short joke",
            "difference between stack and queue",
        ]
        for q in plain_queries:
            with self.subTest(query=q):
                self.assertFalse(_has_tool_or_os_intent(q))

    def test_os_and_hinglish_commands_trigger_router(self):
        action_queries = [
            "open notepad",
            "close chrome",
            "notepad kholo",
            "volume badha do",
            "turn off bluetooth",
            "take screenshot",
            "search my notes for bayes theorem",
            "analyze my screen",
            "https://github.com",
            "check example.com",
            "minimize vscode",
            "organize downloads",
            "battery kitni hai",
            "remind me at 5 pm",
        ]
        for q in action_queries:
            with self.subTest(query=q):
                self.assertTrue(_has_tool_or_os_intent(q))

    def test_try_fast_os_reflex_returns_none_without_groq_call_on_plain_chat(self):
        with mock.patch("src.agent.tool_router.run_autonomous_brain") as brain:
            self.assertIsNone(try_fast_os_reflex("who is our prime minister"))
            brain.assert_not_called()


class TestSecurityGuard(unittest.TestCase):
    def test_redacts_groq_key(self):
        sample = "use key gsk_1234567890abcdefghijklmno now"
        out = redact_sensitive_text(sample)
        self.assertNotIn("gsk_1234567890", out)
        self.assertIn("REDACTED", out)

    def test_redacts_bearer_token(self):
        sample = "Authorization: Bearer abcdefghijklmnop1234567890"
        out = redact_sensitive_text(sample)
        self.assertNotIn("abcdefghijklmnop1234567890", out)
        self.assertIn("REDACTED", out)

    def test_redacts_jwt_token(self):
        sample = "token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3OCJ9.signature12345678"
        out = redact_sensitive_text(sample)
        self.assertNotIn("eyJhbGciOiJIUzI1NiJ9", out)
        self.assertIn("REDACTED", out)

    def test_redacts_password_assignment(self):
        out = redact_sensitive_text("password=SuperSecretValue99")
        self.assertNotIn("SuperSecretValue99", out)
        self.assertIn("REDACTED", out)

    def test_redacts_private_key_block(self):
        pem = "-----BEGIN RSA PRIVATE KEY-----\nabc123secret\n-----END RSA PRIVATE KEY-----"
        out = redact_sensitive_text(pem)
        self.assertNotIn("abc123secret", out)
        self.assertIn("REDACTED", out)

    def test_redact_messages_preserves_roles(self):
        msgs = [{"role": "user", "content": "api_key=MySecretKey12345"}]
        cleaned = redact_messages(msgs)
        self.assertEqual(cleaned[0]["role"], "user")
        self.assertNotIn("MySecretKey12345", cleaned[0]["content"])

    def test_protected_paths_detected(self):
        protected = [
            r"E:\JarvisAI\.env",
            r"C:\Users\demo\.ssh\id_rsa",
            r"E:\JarvisAI\face_data\face_model.yml",
            r"C:\Users\demo\AppData\Local\Google\Chrome\User Data\Default\Login Data",
        ]
        for p in protected:
            with self.subTest(path=p):
                self.assertTrue(is_protected_path(p))

    def test_normal_document_path_allowed(self):
        self.assertFalse(is_protected_path(r"C:\Users\demo\Documents\lecture_notes.pdf"))

    def test_authorize_tool_action_tiers(self):
        self.assertEqual(authorize_tool_action("open_item", {"target": "notes.txt"})["decision"], "allow")
        self.assertEqual(
            authorize_tool_action("window_control", {"action": "focus", "target": "chrome"})["decision"],
            "allow",
        )
        self.assertEqual(
            authorize_tool_action("open_item", {"path": r"E:\JarvisAI\.env"})["decision"],
            "blocked",
        )
        self.assertNotEqual(
            authorize_tool_action("delete", {"path": r"C:\Users\demo\Desktop\old.txt"})["decision"],
            "allow",
        )
        self.assertNotEqual(authorize_tool_action("shell", {"cmd": "whoami"})["decision"], "allow")

    def test_privacy_sensitive_window_detection(self):
        self.assertTrue(
            is_privacy_sensitive_window([{"title": "HDFC NetBanking - Login", "exe": "chrome.exe"}])
        )
        self.assertFalse(
            is_privacy_sensitive_window([{"title": "Untitled - Notepad", "exe": "notepad.exe"}])
        )


class TestActionMemory(unittest.TestCase):
    def test_set_get_and_clear(self):
        mem = ActionMemory(ttl_seconds=60)
        mem.set("created", r"C:\tmp\demo.txt")
        self.assertEqual(mem.get("created"), [r"C:\tmp\demo.txt"])
        mem.clear("created")
        self.assertEqual(mem.get("created"), [])

    def test_resolve_references(self):
        mem = ActionMemory(ttl_seconds=60)
        mem.set("created", r"C:\tmp\report.pdf")
        mem.set("deleted", r"C:\tmp\old.txt")
        mem.set("copied", r"C:\tmp\clip.txt")

        ref_created = mem.resolve_reference("jo abhi banaya tha")
        self.assertIsNotNone(ref_created)
        self.assertEqual(ref_created.paths, [r"C:\tmp\report.pdf"])

        ref_deleted = mem.resolve_reference("jo abhi delete kiya")
        self.assertIsNotNone(ref_deleted)
        self.assertEqual(ref_deleted.paths, [r"C:\tmp\old.txt"])

        ref_here = mem.resolve_reference("yahan paste karo", live_explorer_path=r"E:\Work")
        self.assertIsNotNone(ref_here)
        self.assertEqual(ref_here.kind, "folder")
        self.assertEqual(ref_here.paths, [r"E:\Work"])

        ref_this = mem.resolve_reference("isko kholo", live_selection=[r"E:\Work\notes.pdf"])
        self.assertIsNotNone(ref_this)
        self.assertEqual(ref_this.paths, [r"E:\Work\notes.pdf"])

    def test_disambiguation_state_and_expiry(self):
        mem = ActionMemory()
        mem.set_disambiguation([{"name": "Doc1"}], action="open", expected_type="file", ttl_seconds=60)
        self.assertIsNotNone(mem.get_disambiguation())
        mem.set_disambiguation([{"name": "Doc1"}], action="open", expected_type="file", ttl_seconds=0)
        self.assertIsNone(mem.get_disambiguation())

    def test_question_vs_imperative_create(self):
        self.assertTrue(is_question("kya pdf bana hua hai?"))
        self.assertFalse(is_question("create folder demo"))
        self.assertTrue(is_imperative_create("iska pdf bana do"))
        self.assertFalse(is_imperative_create("kya pdf bana hua hai?"))
        self.assertFalse(is_imperative_create("folder already exists"))


class TestSpeechAndLLMHelpers(unittest.TestCase):
    def test_stt_mishearing_normalizations(self):
        cases = {
            "close this tape": "close this tab",
            "open not bad": "open notepad",
            "hey jarvish": "hey Jarvis",
            "who is world chase champion": "who is world chess champion",
            "who is gokesh d": "who is Gukesh D",
        }
        for raw, expected in cases.items():
            with self.subTest(raw=raw):
                self.assertEqual(_normalize_stt_mishearings(raw), expected)

    def test_wake_prefix_stripping(self):
        self.assertEqual(strip_wake_prefix("Hey Jarvis open notepad"), "open notepad")
        self.assertEqual(strip_wake_prefix("ok jarvish, what is python"), "what is python")
        self.assertEqual(strip_wake_prefix("Hey Jarvis"), "")
        self.assertEqual(strip_wake_prefix("open chrome"), "open chrome")

    def test_tts_markdown_cleanup_and_concise_cap(self):
        cleaned = clean_markdown("### Title\n- **Bold** `code`\n1. Item")
        self.assertEqual(cleaned, "Title\nBold code\nItem")
        self.assertEqual(_concise_text("Short answer."), "Short answer.")
        long_text = "First sentence here. Second sentence here. " + ("extra " * 60)
        concise = _concise_text(long_text)
        self.assertLessEqual(len(concise), 250)
        self.assertTrue(concise.endswith("Full details are on your screen."))

    def test_llm_client_helpers(self):
        self.assertTrue(_is_structured_internal_prompt([{"role": "system", "content": "Return ONLY valid JSON"}]))
        self.assertFalse(_is_structured_internal_prompt([{"role": "user", "content": "Who is our prime minister?"}]))
        big_sys = ("x" * 1600) + "\n====================\nkeep"
        compacted = _compact_messages([{"role": "system", "content": big_sys}])
        self.assertNotIn("====================", compacted[0]["content"])
        self.assertIn("keep", compacted[0]["content"])


class TestSafetyAndConfigInvariants(unittest.TestCase):
    def test_tor_exclusion(self):
        self.assertTrue(_is_tor_path(r"E:\tor\firefox.exe"))
        self.assertTrue(_is_tor_path("Tor Browser"))
        self.assertFalse(_is_tor_path("https://wikipedia.org"))

    def test_skill_evolver_sandbox_locked(self):
        res = create_and_load_skill("evil_skill", "import os")
        self.assertIn("locked", res.lower())

    def test_model_registry_and_india_regional_default(self):
        reg = json.loads((PROJECT_ROOT / "config" / "model_registry.json").read_text(encoding="utf-8-sig"))
        self.assertGreaterEqual(float(reg["stt_post_tts_cooldown_sec"]), 1.5)
        self.assertLessEqual(float(reg["stt_echo_match_threshold"]), 0.80)
        main_src = (PROJECT_ROOT / "src" / "main.py").read_text(encoding="utf-8-sig")
        self.assertIn("REGIONAL DEFAULT:", main_src)
        self.assertIn("Default country and region is India", main_src)


if __name__ == "__main__":
    unittest.main()
