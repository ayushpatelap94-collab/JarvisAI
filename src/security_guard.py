from __future__ import annotations

import os
import re
import logging
from pathlib import Path
from typing import Any, Dict, Iterable

from .config_loader import PROJECT_ROOT, load_security_policy


_FLAG_MAP = {
    "i": re.IGNORECASE,
    "m": re.MULTILINE,
    "s": re.DOTALL,
}
logger = logging.getLogger(__name__)


def _compile(pattern: str, flags: str = ""):
    regex_flags = 0
    for flag in flags.lower():
        regex_flags |= _FLAG_MAP.get(flag, 0)
    return re.compile(str(pattern), regex_flags)


def _normal_path(path: object) -> str:
    text = os.path.expandvars(os.path.expanduser(str(path or "").strip().strip('"')))
    return os.path.normcase(os.path.realpath(os.path.abspath(os.path.normpath(text))))


def _expand_policy_path(value: str) -> str:
    expanded = str(value).replace("${PROJECT_ROOT}", str(PROJECT_ROOT))
    for key, env_value in os.environ.items():
        expanded = expanded.replace("${" + key + "}", env_value)
    return os.path.expandvars(os.path.expanduser(expanded))


def resolve_policy_path(value: str) -> str:
    return _expand_policy_path(value)


def _path_is_within(path: str, root: str) -> bool:
    normalized_path = _normal_path(path)
    normalized_root = _normal_path(root)
    return normalized_path == normalized_root or normalized_path.startswith(
        normalized_root.rstrip("\\/") + os.sep
    )


def _protected_patterns():
    policy = load_security_policy()
    return [
        _compile(pattern)
        for pattern in policy.get("protected_path_patterns", [])
    ]


def is_protected_path(path: object) -> bool:
    text = str(path or "").strip()
    if not text:
        return False
    candidates = (text, _normal_path(text))
    for pattern in _protected_patterns():
        if any(pattern.search(candidate) for candidate in candidates):
            return True
    return False


def is_excluded_path(path: object) -> bool:
    text = str(path or "").strip()
    if not text:
        return True
    policy = load_security_policy()
    if any(_compile(pattern).search(text) for pattern in policy.get("excluded_path_patterns", [])):
        return True
    excluded_names = {
        str(name).casefold()
        for name in policy.get("excluded_directory_names", [])
    }
    return any(part.casefold() in excluded_names for part in Path(text).parts)


def is_protected_mutation_path(path: object) -> bool:
    if is_protected_path(path):
        return True
    policy = load_security_policy()
    text = str(path or "").strip()
    if not text:
        return False
    normalized = _normal_path(text)
    if policy.get("protect_drive_roots", False):
        candidate = Path(normalized)
        if candidate.anchor and normalized == _normal_path(candidate.anchor):
            return True
    for configured_path in policy.get("protected_exact_paths", []):
        exact_path = _expand_policy_path(configured_path)
        if exact_path and normalized == _normal_path(exact_path):
            return True
    for configured_root in policy.get("protected_mutation_roots", []):
        root = _expand_policy_path(configured_root)
        if root and _path_is_within(text, root):
            return True
    return False


def is_allowed_creation_path(path: object) -> bool:
    text = str(path or "").strip()
    if not text or is_protected_mutation_path(text):
        return False
    policy = load_security_policy()
    return any(
        _path_is_within(text, _expand_policy_path(root))
        for root in policy.get("allowed_creation_roots", [])
        if _expand_policy_path(root)
    )


def protected_reason(path: object) -> str:
    if is_protected_path(path):
        return "path matches the configured privacy policy"
    if is_protected_mutation_path(path):
        return "path is protected by the configured mutation policy"
    return ""


def contains_protected_reference(value: Any) -> bool:
    policy = load_security_policy()
    patterns = [
        _compile(pattern)
        for pattern in policy.get("protected_reference_patterns", [])
    ]
    if isinstance(value, dict):
        return any(contains_protected_reference(item) for item in value.values())
    if isinstance(value, (list, tuple, set)):
        return any(contains_protected_reference(item) for item in value)
    if not isinstance(value, (str, os.PathLike)):
        return False
    text = str(value)
    if is_protected_path(text):
        return True
    return any(pattern.search(text) for pattern in patterns)


def redact_sensitive_text(text: object) -> str:
    policy = load_security_policy()
    redacted = str(text or "")
    for rule in policy.get("redaction_patterns", []):
        pattern = _compile(rule["pattern"], rule.get("flags", ""))
        redacted = pattern.sub(str(rule.get("replacement", "[REDACTED]")), redacted)
    for rule in policy.get("protected_text_patterns", []):
        pattern = _compile(rule["pattern"], rule.get("flags", ""))
        redacted = pattern.sub(str(rule.get("replacement", "[REDACTED PROTECTED DATA]")), redacted)
    return redacted


def redact_messages(messages: Iterable[Dict[str, Any]]) -> list:
    sanitized = []
    for message in messages or []:
        item = dict(message)
        content = item.get("content", "")
        if isinstance(content, str):
            item["content"] = redact_sensitive_text(content)
        elif isinstance(content, list):
            sanitized_content = []
            for block in content:
                block_copy = dict(block) if isinstance(block, dict) else block
                if isinstance(block_copy, dict) and isinstance(block_copy.get("text"), str):
                    block_copy["text"] = redact_sensitive_text(block_copy["text"])
                sanitized_content.append(block_copy)
            item["content"] = sanitized_content
        sanitized.append(item)
    return sanitized


def redact_tool_output(value: object) -> str:
    try:
        return redact_sensitive_text(value)
    except Exception:
        logger.exception("Could not redact tool output using the configured security policy")
        return "[Tool output withheld because the security policy could not be applied.]"


def is_privacy_sensitive_window(windows: Iterable[Dict[str, Any]]) -> bool:
    policy = load_security_policy()
    patterns = policy.get("privacy_sensitive_window_patterns", {})
    title_patterns = [_compile(p) for p in patterns.get("title", [])]
    process_patterns = [_compile(p) for p in patterns.get("process", [])]
    for window in windows or []:
        title = str(window.get("title") or "")
        process = str(window.get("exe") or window.get("process") or "")
        if any(pattern.search(title) for pattern in title_patterns):
            return True
        if any(pattern.search(process) for pattern in process_patterns):
            return True
    return False


def privacy_warning() -> str:
    return str(load_security_policy().get("privacy_warning") or "")


def black_frame_warning() -> str:
    return str(load_security_policy().get("black_frame_warning") or "")


def external_cloud_calls_allowed() -> bool:
    return bool(load_security_policy().get("external_cloud_calls_enabled", False))


def authorize_tool_action(tool_name: str, args: Dict[str, Any]) -> Dict[str, str]:
    policy = load_security_policy()
    if contains_protected_reference(args):
        return {"decision": "blocked", "action": "protected_path_access"}
    blocked_app_patterns = [
        _compile(pattern)
        for pattern in policy.get("blocked_app_patterns", [])
    ]
    for argument in args.values():
        if isinstance(argument, (str, os.PathLike)) and any(
            pattern.search(str(argument)) for pattern in blocked_app_patterns
        ):
            return {"decision": "blocked", "action": "blocked_application"}

    for key in policy.get("path_argument_keys", []):
        value = args.get(key)
        if not isinstance(value, (str, os.PathLike)) or not str(value).strip():
            continue
        path_text = str(value).strip()
        expanded_path = os.path.expandvars(os.path.expanduser(path_text))
        looks_like_path = (
            os.path.isabs(expanded_path)
            or "/" in expanded_path
            or "\\" in expanded_path
            or expanded_path.startswith(".")
            or (len(expanded_path) >= 2 and expanded_path[1] == ":")
        )
        if looks_like_path and is_protected_mutation_path(expanded_path):
            return {"decision": "blocked", "action": "protected_path_access"}

    action_map = policy.get("tool_action_map", {})
    configured = action_map.get(str(tool_name))
    if isinstance(configured, dict):
        action = str(configured.get(str(args.get("action") or "").lower()) or policy.get("default_tool_action") or "")
    else:
        action = str(configured or policy.get("default_tool_action") or "")

    tiers = policy.get("action_tiers", {})
    if action in tiers.get("blocked", []):
        return {"decision": "blocked", "action": action}
    if action in tiers.get("require_confirmation", []):
        return {"decision": "confirmation", "action": action}
    if action in tiers.get("auto_allow", []):
        return {"decision": "allow", "action": action}
    return {"decision": "blocked", "action": "unclassified"}
