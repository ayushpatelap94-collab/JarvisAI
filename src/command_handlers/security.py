"""System intelligence, safe security response, and Security Guardian commands."""
from __future__ import annotations

import re
from ..config_loader import get_assistant_name
from ..file_manager import resolve_path_reference
from ..file_operations import cancel_pending_delete
from ..performance_metrics import format_performance_status
from ..security_guardian import describe_file_scan, describe_url_scan, list_security_alerts, list_security_events, security_guardian_status, start_security_guardian, stop_security_guardian
from ..security_response import list_quarantine, quarantine_status, request_delete_quarantine, request_quarantine_latest_alert, request_quarantine_reference, request_restore_quarantine
from ..system_intelligence import format_system_status, start_system_intelligence

def handle_security_commands(command: str, raw_command: str, cmd=None):
    if cmd is None:
        from .. import commands as cmd

    # =====================================================
    # V16.4/V17 - VERIFIED SYSTEM INTELLIGENCE + PERFORMANCE
    # =====================================================

    if command in {
        "status", "system status", "pc status", "computer status", "laptop status",
        "device status", "overall status", "overall system status", "full status",
        "full system status", "quick status", "show status", "show system status",
        "check status", "check system status", "system intelligence status",
        "verified system status",
    }:
        return format_system_status()

    if command in {"start system intelligence", "refresh system intelligence"}:
        return start_system_intelligence()

    if command in {
        "performance status",
        "latency status",
        f"{get_assistant_name().lower()} performance",
        "speed status",
    }:
        return format_performance_status()

    # =====================================================
    # PHASE 3C - SAFE SECURITY RESPONSE
    # =====================================================

    if command in {
        "quarantine status",
        "security quarantine status",
        "isolation status",
    }:
        return quarantine_status()

    if command in {
        "show quarantine",
        "show quarantined files",
        "list quarantine",
        "show isolated files",
        "list isolated files",
        "isolated files",
        "isolated file",
    }:
        return list_quarantine(10)

    if command in {
        "quarantine it",
        "isolate it",
        "isolate latest threat",
        "quarantine latest threat",
        "secure it",
    }:
        cancel_pending_delete()
        return request_quarantine_latest_alert()

    quarantine_match = re.fullmatch(
        r"(?:quarantine|isolate|secure)\s+((?:result|option)\s+\d+)",
        command,
        flags=re.IGNORECASE,
    )
    if quarantine_match:
        cancel_pending_delete()
        return request_quarantine_reference(quarantine_match.group(1))

    restore_quarantine_match = re.fullmatch(
        r"(?:restore|recover)\s+(?:quarantine(?:d)?(?:\s+file)?|isolated(?:\s+file)?)\s+(\d+)",
        command,
        flags=re.IGNORECASE,
    )
    if restore_quarantine_match:
        cancel_pending_delete()
        return request_restore_quarantine(restore_quarantine_match.group(1))

    delete_quarantine_match = re.fullmatch(
        r"(?:delete|remove)\s+(?:quarantine(?:d)?(?:\s+file)?|isolated(?:\s+file)?)\s+(\d+)",
        command,
        flags=re.IGNORECASE,
    )
    if delete_quarantine_match:
        cancel_pending_delete()
        return request_delete_quarantine(delete_quarantine_match.group(1))

    # =====================================================
    # PHASE 3B - SECURITY GUARDIAN
    # =====================================================

    if command in {
        "security status",
        "show security status",
        "guardian status",
        "security guardian status",
        "is guardian running",
    }:
        return security_guardian_status()

    if command in {
        "start guardian",
        "start security guardian",
        "guardian on",
        "security guardian on",
        "enable guardian",
    }:
        return start_security_guardian()

    if command in {
        "stop guardian",
        "stop security guardian",
        "guardian off",
        "security guardian off",
        "disable guardian",
    }:
        return stop_security_guardian()

    if command in {
        "security alert",
        "security alerts",
        "guardian alert",
        "guardian alerts",
        "show security alert",
        "show security alerts",
        "show guardian alert",
        "show guardian alerts",
        "recent security alert",
        "recent security alerts",
    }:
        return list_security_alerts(5)

    if command in {
        "recent security events",
        "security events",
        "show security events",
        "guardian events",
    }:
        return list_security_events(5)

    link_match = re.match(
        r"^(?:check|scan|analy[sz]e)\s+(?:this\s+)?link\s+(.+)$",
        command,
        flags=re.IGNORECASE,
    )
    if link_match:
        return describe_url_scan(
            link_match.group(1).strip()
        )

    link_safe_match = re.match(
        r"^(?:is|check if)\s+(?:this\s+)?link\s+safe\s+(.+)$",
        command,
        flags=re.IGNORECASE,
    )
    if link_safe_match:
        return describe_url_scan(
            link_safe_match.group(1).strip()
        )

    file_scan_match = re.match(
        r"^(?:security\s+)?(?:(?:deep|threat)\s+)?(?:check|scan|inspect|analy[sz]e)\s+"
        r"(?:(?:file\s+)(.+)|((?:result|option)\s+\d+))$",
        command,
        flags=re.IGNORECASE,
    )
    if file_scan_match:
        reference = (
            file_scan_match.group(1)
            or file_scan_match.group(2)
            or ""
        ).strip()
        item, message = resolve_path_reference(
            reference,
            kind="file",
        )
        if item is not None:
            return describe_file_scan(
                item.get("path", "")
            )
        return message


    # A bare on/off is unsafe to guess. Ask for the target instead of
    # sending it to the conversational model.
    if command in {
        "on",
        "off",
        "turn on",
        "turn off",
        "enable",
        "disable",
    }:
        return (
            "Which control do you want me to change? "
            "For example, say turn on Bluetooth or turn off Wi-Fi."
        )


    return None
