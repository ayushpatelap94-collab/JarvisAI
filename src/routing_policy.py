from __future__ import annotations

import re
from typing import Dict, Optional

from .config_loader import load_intent_patterns


def classify_filesystem_request(text: object) -> Optional[Dict[str, str]]:
    command = str(text or "").strip()
    if not command:
        return None
    for rule in load_intent_patterns().get("filesystem_requests", []):
        match = re.fullmatch(str(rule["pattern"]), command, flags=re.IGNORECASE)
        if not match:
            continue
        groups = match.groupdict()
        target = str(groups.get("target") or "").strip(" .?!")
        if not target:
            continue
        kind = str(groups.get("kind") or rule.get("kind") or "any").lower()
        kind = str(rule.get("kind_map", {}).get(kind, kind))
        return {"target": target, "kind": kind}
    return None


def is_filesystem_request(text: object) -> bool:
    return classify_filesystem_request(text) is not None


def is_recent_pdf_location_request(text: object) -> bool:
    command = str(text or "").strip()
    if not command:
        return False
    return any(
        re.fullmatch(pattern, command, flags=re.IGNORECASE)
        for pattern in load_intent_patterns().get("recent_pdf_location", [])
    )
