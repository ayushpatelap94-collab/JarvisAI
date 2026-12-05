"""Live current-affairs / GK web search helper using ddgs (no API key needed)."""
from __future__ import annotations

import logging
import re
from datetime import datetime

logger = logging.getLogger(__name__)

_LIVE_QUERY_PATTERNS = re.compile(
    r"\b("
    r"who\s+is|who\s+are|current|latest|today|now|recent|news|update"
    r"|president|prime\s+minister|pm\s+of|cm\s+of|chief\s+minister|governor|ceo\s+of"
    r"|captain|coach|winner|score|match|world\s+cup|ipl|election|minister"
    r"|price\s+of|stock|bitcoin|weather|temperature|2025|2026|2027"
    r")\b",
    re.IGNORECASE,
)


def needs_live_search(user_text: str) -> bool:
    if not user_text or len(user_text.strip()) < 4:
        return False
    return bool(_LIVE_QUERY_PATTERNS.search(user_text))


def fetch_live_context(query: str, max_results: int = 4) -> str:
    """Fetch top live web snippets for current GK questions."""
    try:
        from ddgs import DDGS
    except ImportError:
        return ""
    try:
        with DDGS(timeout=4) as ddgs:
            results = list(ddgs.text(query, max_results=max_results) or [])
        if not results:
            return ""
        today = datetime.now().strftime("%B %d, %Y")
        snippets = [f"LIVE WEB SEARCH RESULTS (fetched {today}) ? USE THESE FOR CURRENT FACTS:"]
        for i, r in enumerate(results[:max_results], 1):
            title = (r.get("title") or "").strip()
            body = (r.get("body") or "").strip()
            if title or body:
                snippets.append(f"{i}. {title}: {body}")
        return "\n".join(snippets)
    except Exception as exc:
        logger.debug("Live search skipped: %s", exc)
        return ""
