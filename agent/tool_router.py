from __future__ import annotations
from ..config_loader import get_owner_name
from ..language_bridge import set_current_lang
import json
import logging
import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field
from .context_builder import build_live_os_context, format_context_for_prompt
from .tool_registry import TOOLS

class ToolStep(BaseModel):
    tool: str
    args: Dict[str, Any] = Field(default_factory=dict)

class LLMDecision(BaseModel):
    detected_lang: str = Field(default="hi")
    mode: str = Field(default="reply")
    steps: List[ToolStep] = Field(default_factory=list)
    reply: str = Field(default="")

TOOL_SCHEMAS = f"""AVAILABLE TOOLS:
- window_control(action="maximize|minimize|restore|focus|close", target="<window name or empty>")
- open_item(target="<folder, file, drive like E:, or app>", parent="", expected_type="any")
- inspect_explorer(question="<question>")
- play_on_youtube(query="<song or video query>")
- open_website(query_or_url="<site name or URL>")
- create_folder_or_file(path="<full path>", is_folder=True|False, content="<code/text>")
- open_in_vscode(path="<path>")
- describe_self() -> Returns codebase facts & creator {get_owner_name()}."""

def run_autonomous_brain(user_command: str, llm_fn) -> Optional[str]:
    cmd = (user_command or "").strip()
    if not cmd:
        return None
    ctx = format_context_for_prompt(build_live_os_context())
    prompt = f"""You are JARVIS, an Autonomous Windows 11 OS Agent built by {get_owner_name()}.
You have DIRECT control over Ayush's computer, files, windows, browser, and YouTube via the tools below.
NEVER say "I cannot access your computer" or "I am just a conversational assistant".
NEVER touch Tor Browser (E:\tor).

LIVE OS CONTEXT:
{ctx}

{TOOL_SCHEMAS}

LANGUAGE RULE:
- If USER COMMAND has ANY Hindi/Hinglish words (e.g. "tu kaise bana hai", "gaane chala"), set "detected_lang": "hi" and write "reply" in fluent Hinglish/Hindi.
- If USER COMMAND is 100% pure English, set "detected_lang": "en" and write "reply" in crisp English.
- Keep "reply" short (1-2 sentences).

Return ONLY valid JSON:
{{"detected_lang": "hi"|"en", "mode": "tool"|"reply", "steps": [{{"tool": "...", "args": {{}}}}], "reply": "..."}}

USER COMMAND: {cmd}"""

    raw = llm_fn(prompt)
    if not raw:
        return None
    m = re.search(r"\{.*\}", str(raw), flags=re.S)
    if not m:
        return None
    try:
        decision = LLMDecision(**json.loads(m.group(0)))
    except Exception:
        return None

    set_current_lang(decision.detected_lang)
    if decision.steps:
        notes = []
        ran = False
        for s in decision.steps:
            fn = TOOLS.get(s.tool)
            if fn:
                try:
                    out = fn(**(s.args or {}))
                    ran = True
                    if out: notes.append(str(out))
                except Exception as e:
                    notes.append(f"Error: {e}")
        if not ran:
            return None
        return f"{decision.reply} ({' | '.join(notes)})" if (decision.reply and notes) else (decision.reply or " | ".join(notes) or "Done, Boss.")
    
    return None



def try_fast_os_reflex(command: str):
    """Single LLM front-door (runs only after deterministic handlers missed).
    Schema-driven tool calling with live OS context. Returns None for plain chat so main's normal LLM answers."""
    try:
        from ..ai_router import ask_groq_fast
        return run_autonomous_brain(str(command or ""), ask_groq_fast)
    except Exception:
        logging.getLogger(__name__).exception("agent brain failed")
        return None
