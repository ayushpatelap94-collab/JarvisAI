"""Fast, offline unit tests for Stage 1, Stage 2, Stage 4, and GitHub privacy rules."""
from __future__ import annotations

import pathlib
import tempfile
import unittest

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent


class TestStageUpgrades(unittest.TestCase):
    def test_wake_prefix_stripping(self):
        from src import smart_ears
        self.assertEqual(smart_ears.strip_wake_prefix("Hey Jarvis, open Notepad"), "open Notepad")
        self.assertEqual(smart_ears.strip_wake_prefix("ok jarvis exit"), "exit")
        self.assertEqual(smart_ears.strip_wake_prefix("Hey Jarvis"), "")
        self.assertEqual(smart_ears.strip_wake_prefix("open chrome"), "open chrome")

    def test_local_rag_chunking_and_empty_status(self):
        from src import local_rag
        sample = ("Artificial intelligence enables machines to learn from data. " * 25).strip()
        chunks = local_rag._chunk_text(sample, chunk_size=220, overlap=40)
        self.assertGreaterEqual(len(chunks), 3)
        self.assertTrue(all(len(c) >= 25 for c in chunks))
        self.assertEqual(local_rag._chunk_text("   "), [])

        with tempfile.TemporaryDirectory() as tmp:
            db_dir = pathlib.Path(tmp) / "rag_db"
            self.assertFalse(local_rag.has_indexed_documents(db_dir=db_dir))
            status = local_rag.get_status(db_dir=db_dir)
            self.assertIn("khali", status.lower())

    def test_web_agent_url_normalization(self):
        from src import web_agent
        self.assertEqual(web_agent._normalize_url("wikipedia"), "https://www.wikipedia.org")
        self.assertEqual(web_agent._normalize_url("example.com"), "https://example.com")
        self.assertEqual(web_agent._normalize_url("https://github.com/test"), "https://github.com/test")
        search_url = web_agent._normalize_url("python unit testing")
        self.assertTrue(search_url.startswith("https://www.google.com/search?q="))

    def test_gitignore_protects_private_files(self):
        gi = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8", errors="ignore")
        for required in (
            ".env",
            "data/",
            "config/owner_private.json",
            "face_data/face_model.yml",
            "live_screen.jpg",
            "*.zip",
        ):
            self.assertIn(required, gi, f"Missing .gitignore rule: {required}")


if __name__ == "__main__":
    unittest.main()
