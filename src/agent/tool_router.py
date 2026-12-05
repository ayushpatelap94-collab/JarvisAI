from __future__ import annotations
from ..config_loader import get_assistant_name, get_owner_name
from ..language_bridge import set_current_lang
import json
import logging
import re
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field
from .context_builder import build_live_os_context, format_context_for_prompt
from .tool_registry import TOOLS, execute_legacy_tool
from ..security_guard import redact_sensitive_text, redact_tool_output
from ..config_loader import load_security_policy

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
- search_local_files(query="<local filename or folder>", kind="file|folder|any", limit=5)
- open_website(query_or_url="<site name or URL>")
- create_folder_or_file(path="<full path>", is_folder=True|False, content="<code/text>")
- open_in_vscode(path="<path>")
- describe_self() -> Returns codebase facts & creator {get_owner_name()}."""

def _tools_v2_registry():
    """The new ToolRegistry when config/features.json has tools_v2=true, else None (legacy TOOLS only)."""
    try:
        from ..core.features import is_enabled
        if not is_enabled("tools_v2"):
            return None
        from ..core.tool_spec import REGISTRY, discover_tools
        discover_tools()
        return REGISTRY
    except Exception:
        logging.getLogger(__name__).exception("tools_v2 unavailable, using legacy tools")
        return None


def tool_schemas_text(registry=None) -> str:
    """Prompt text for legacy tools plus dynamically opted-in tools and v2 registry tools."""
    from .tool_registry import dynamic_tool_schema_lines
    if registry is None:
        return TOOL_SCHEMAS
    names = {spec.name for spec in registry.llm_visible_specs()}
    kept = [ln for ln in TOOL_SCHEMAS.split("\n") if not any(ln.startswith(f"- {n}(") for n in names)]
    return "\n".join(kept + dynamic_tool_schema_lines(names) + registry.schema_lines())


def run_autonomous_brain(user_command: str, llm_fn) -> Optional[str]:
    cmd = redact_sensitive_text((user_command or "").strip())
    if not cmd:
        return None
    ctx = redact_sensitive_text(format_context_for_prompt(build_live_os_context()))
    registry = _tools_v2_registry()
    schemas = tool_schemas_text(registry)
    blocked_apps = ", ".join(load_security_policy().get("blocked_app_patterns", []))
    prompt = f"""You are {get_assistant_name()}, an autonomous Windows OS agent built by {get_owner_name()}.
You have DIRECT control over {get_owner_name()}'s computer, files, windows, browser, and YouTube via the tools below.
NEVER say "I cannot access your computer" or "I am just a conversational assistant".
Never interact with applications matching these configured blocked patterns: {blocked_apps}.

LIVE OS CONTEXT:
{ctx}

{schemas}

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
            args = s.args or {}
            spec = registry.get(s.tool) if registry is not None else None
            fn = TOOLS.get(s.tool)
            if spec is None and fn is None:
                continue
            if spec is not None:
                try:
                    res = registry.execute(s.tool, args)
                    ran = True
                    if res.message:
                        notes.append(redact_tool_output(res.message))
                except Exception:
                    return None
                continue
            try:
                out = execute_legacy_tool(s.tool, args)
                ran = True
                if out:
                    notes.append(redact_tool_output(out))
            except Exception as e:
                notes.append(redact_tool_output(f"Error: {e}"))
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
