"""Phone bridge, notifications, calls, and SMS commands."""
from __future__ import annotations

import re
from ..config_loader import get_assistant_name
from ..file_operations import cancel_pending_delete
from ..phone_bridge import start_phone_bridge, stop_phone_bridge
from ..phone_control import format_phone_bridge_status, format_phone_calls, format_phone_control_status, format_phone_list, format_phone_notification_diagnostics, format_phone_notifications, format_phone_pairing_code, format_phone_sms, open_phone_camera, open_phone_screen, phone_accept_call, phone_brightness_step, phone_camera_snapshot, phone_flash, phone_lock, phone_mute_media, phone_notification_relay_test, phone_reject_call, phone_screen_snapshot, phone_set_auto_brightness, phone_set_auto_rotate, phone_set_brightness, phone_set_dnd, phone_set_ringer_mode, phone_set_screen_timeout, phone_set_volume, phone_volume_step, request_send_sms, request_unpair_phone

def handle_phone_commands(command: str, raw_command: str, cmd=None):
    if cmd is None:
        from .. import commands as cmd

    # =====================================================
    # V17 - PHONE INTEGRATION FAST PATH
    # =====================================================

    if command in {
        "phone status", "phone bridge status", "mobile status",
        "phone integration status", "phone connection status",
    }:
        return format_phone_bridge_status()

    if command in {"start phone bridge", "phone bridge on", "enable phone bridge"}:
        return start_phone_bridge()

    if command in {"stop phone bridge", "phone bridge off", "disable phone bridge"}:
        return stop_phone_bridge()

    if command in {
        "phone pairing code", "pair phone", "pair a phone", "add phone",
        "connect new phone", "new phone pairing code",
    }:
        return format_phone_pairing_code()

    if command in {"list phones", "show phones", "paired phones", "show paired phones"}:
        return format_phone_list()

    if command in {"phone notifications", "show phone notifications", "recent phone notifications"}:
        return format_phone_notifications(limit=20)

    if command in {
        "all phone notifications", "show all phone notifications", "phone notification history"
    }:
        return format_phone_notifications(limit=50)

    if command in {
        "phone notification diagnostics", "notification relay diagnostics",
        "phone notifications status", "notification listener status"
    }:
        return format_phone_notification_diagnostics()

    if command in {
        "phone notification test", "notification relay test", "test phone notifications"
    }:
        return phone_notification_relay_test()

    if command in {"phone sms", "show phone sms", "recent phone sms", "phone messages", "show phone messages"}:
        return format_phone_sms(limit=5)

    if command in {"phone calls", "show phone calls", "recent phone calls", "phone call status"}:
        return format_phone_calls(limit=5)

    # Device-specific notification/message queries.
    phone_event_match = re.fullmatch(
        r"(?:show\s+)?(.+?)\s+(notifications|sms|messages|calls)",
        command,
    )
    if phone_event_match and any(token in phone_event_match.group(1) for token in ("phone", "vivo", "realme", "android")):
        target = phone_event_match.group(1).replace("phone", "").strip()
        kind = phone_event_match.group(2)
        if kind == "notifications":
            return format_phone_notifications(target=target or None, limit=20)
        if kind in {"sms", "messages"}:
            return format_phone_sms(target=target or None, limit=5)
        return format_phone_calls(target=target or None, limit=5)

    # V17.2 Phone Control Center reliability.
    # Keep these routes before laptop volume/brightness controls so explicit
    # "phone ..." commands can never fall through to Windows system control.
    if command in {
        "phone controls", "phone control status", "phone controls status",
        "show phone controls", "show phone control status",
    }:
        return format_phone_control_status()

    flash_match = (
        re.fullmatch(
            r"(?:phone\s+)?(?:(.+?)\s+)?(?:flash|torch)\s+(on|off)",
            command,
        )
        or re.fullmatch(
            r"(?:turn\s+)?(on|off)\s+(?:the\s+)?(?:phone\s+)?(?:flash|torch)(?:\s+(?:on|for)\s+(.+?))?",
            command,
        )
    )
    if flash_match:
        groups = flash_match.groups()
        if len(groups) == 2 and groups[1] in {"on", "off"}:
            target, state = groups[0], groups[1]
        else:
            state, target = groups[0], groups[1]
        target = (target or "").strip()
        target = re.sub(r"\bphone\b", "", target).strip()
        return phone_flash(state == "on", target=target or None)

    brightness_set_match = re.fullmatch(
        r"(?:set\s+)?(?:the\s+)?phone\s+brightness(?:\s+to)?\s+(\d{1,3})(?:\s*(?:%|percent))?(?:\s+(?:on|for)\s+(.+))?",
        command,
    )
    if brightness_set_match:
        value = int(brightness_set_match.group(1))
        if value > 100:
            return "Phone brightness must be between 0 and 100 percent."
        return phone_set_brightness(value, target=(brightness_set_match.group(2) or "").strip() or None)

    brightness_step_match = (
        re.fullmatch(r"phone\s+brightness\s+(up|down)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(increase|raise|decrease|lower)\s+(?:the\s+)?phone\s+brightness(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if brightness_step_match:
        direction = brightness_step_match.group(1)
        target = (brightness_step_match.group(2) or "").strip() or None
        return phone_brightness_step(10 if direction in {"up", "increase", "raise"} else -10, target=target)

    auto_brightness_match = (
        re.fullmatch(r"phone\s+auto(?:matic)?\s+brightness\s+(on|off)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(?:turn\s+)?(on|off)\s+(?:the\s+)?phone\s+auto(?:matic)?\s+brightness(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if auto_brightness_match:
        return phone_set_auto_brightness(
            auto_brightness_match.group(1) == "on",
            target=(auto_brightness_match.group(2) or "").strip() or None,
        )

    volume_set_match = re.fullmatch(
        r"(?:set\s+)?(?:the\s+)?phone\s+(?:(media|ring|alarm)\s+)?volume(?:\s+to)?\s+(\d{1,3})(?:\s*(?:%|percent))?(?:\s+(?:on|for)\s+(.+))?",
        command,
    )
    if volume_set_match:
        stream = volume_set_match.group(1) or "media"
        value = int(volume_set_match.group(2))
        if value > 100:
            return "Phone volume must be between 0 and 100 percent."
        return phone_set_volume(value, stream=stream, target=(volume_set_match.group(3) or "").strip() or None)

    volume_step_match = (
        re.fullmatch(r"phone\s+(?:(media|ring|alarm)\s+)?volume\s+(up|down)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(increase|raise|decrease|lower)\s+(?:the\s+)?phone\s+(?:(media|ring|alarm)\s+)?volume(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if volume_step_match:
        groups = volume_step_match.groups()
        if groups[0] in {"media", "ring", "alarm", None} and groups[1] in {"up", "down"}:
            stream, direction, target = groups[0] or "media", groups[1], groups[2]
        else:
            direction, stream, target = groups[0], groups[1] or "media", groups[2]
        return phone_volume_step(10 if direction in {"up", "increase", "raise"} else -10, stream=stream, target=(target or "").strip() or None)

    mute_match = (
        re.fullmatch(r"(mute|unmute)\s+(?:the\s+)?phone(?:\s+media)?(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"phone\s+(mute|unmute)(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if mute_match:
        return phone_mute_media(mute_match.group(1) == "mute", target=(mute_match.group(2) or "").strip() or None)

    ringer_match = (
        re.fullmatch(r"(?:make|set)\s+(?:the\s+)?phone\s+(silent|vibrate|normal)(?:\s+mode)?(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"phone\s+(silent|vibrate|normal)(?:\s+mode)?(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if ringer_match:
        return phone_set_ringer_mode(ringer_match.group(1), target=(ringer_match.group(2) or "").strip() or None)

    rotate_match = (
        re.fullmatch(r"phone\s+(?:auto[ -]?)?rotate\s+(on|off)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(?:turn\s+)?(on|off)\s+(?:the\s+)?phone\s+(?:auto[ -]?)?rotate(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if rotate_match:
        return phone_set_auto_rotate(rotate_match.group(1) == "on", target=(rotate_match.group(2) or "").strip() or None)

    timeout_match = re.fullmatch(
        r"(?:set\s+)?(?:the\s+)?phone\s+screen\s+timeout(?:\s+to)?\s+(\d{1,4})\s*(seconds?|secs?|minutes?|mins?)(?:\s+(?:on|for)\s+(.+))?",
        command,
    )
    if timeout_match:
        value = int(timeout_match.group(1))
        unit = timeout_match.group(2)
        seconds = value * 60 if unit.startswith("min") else value
        if seconds < 5 or seconds > 3600:
            return "Phone screen timeout must be between 5 seconds and 60 minutes."
        return phone_set_screen_timeout(seconds, target=(timeout_match.group(3) or "").strip() or None)

    dnd_match = (
        re.fullmatch(r"phone\s+(?:dnd|do not disturb)\s+(on|off)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(?:turn\s+)?(on|off)\s+(?:the\s+)?(?:phone\s+)?(?:dnd|do not disturb)(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if dnd_match:
        return phone_set_dnd(dnd_match.group(1) == "on", target=(dnd_match.group(2) or "").strip() or None)

    lock_phone_match = re.fullmatch(r"lock\s+(?:my\s+|the\s+)?phone(?:\s+(?:on|for)\s+(.+))?", command)
    if lock_phone_match:
        return phone_lock(target=(lock_phone_match.group(1) or "").strip() or None)

    accept_call_match = re.fullmatch(r"(?:accept|answer|pick up)\s+(?:the\s+)?(?:phone\s+)?call(?:\s+on\s+(.+))?", command)
    if accept_call_match:
        return phone_accept_call(target=(accept_call_match.group(1) or "").strip() or None)

    reject_call_match = re.fullmatch(r"(?:reject|decline)\s+(?:the\s+)?(?:phone\s+)?call(?:\s+on\s+(.+))?", command)
    if reject_call_match:
        return phone_reject_call(target=(reject_call_match.group(1) or "").strip() or None)

    camera_match = re.fullmatch(
        r"(?:take|get|capture)\s+(?:a\s+)?(?:phone\s+)?camera\s+(?:snapshot|photo|picture)(?:\s+(?:from|on)\s+(.+))?",
        command,
    )
    if camera_match:
        return phone_camera_snapshot(target=(camera_match.group(1) or "").strip() or None)

    if command in {"open phone camera", "show phone camera", "phone camera"}:
        return open_phone_camera()
    camera_view_match = re.fullmatch(r"(?:open|show)\s+(.+?)\s+(?:phone\s+)?camera", command)
    if camera_view_match:
        return open_phone_camera(camera_view_match.group(1).strip())

    if command in {"open phone screen", "show phone screen", "phone screen", "live phone screen"}:
        return open_phone_screen()
    screen_view_match = re.fullmatch(r"(?:open|show)\s+(.+?)\s+(?:phone\s+)?screen", command)
    if screen_view_match:
        return open_phone_screen(screen_view_match.group(1).strip())

    if command in {"open latest phone screen frame", "phone screen snapshot"}:
        return phone_screen_snapshot()

    # Preserve SMS message capitalization from raw_command.
    sms_match = re.fullmatch(
        r"send\s+(?:an\s+)?sms\s+(?:to\s+)?([+0-9][0-9 +()-]{6,22})\s+(?:saying|message|text)\s+(.+?)(?:\s+(?:via|from)\s+(.+))?",
        raw_command,
        flags=re.IGNORECASE,
    )
    if sms_match:
        cancel_pending_delete()
        return request_send_sms(
            sms_match.group(1).strip(),
            sms_match.group(2).strip(),
            target=(sms_match.group(3) or "").strip() or None,
        )

    assistant_name_pattern = re.escape(get_assistant_name().lower())
    unpair_match = re.fullmatch(
        rf"(?:unpair\s+(?:phone\s+)?(.+?)(?:\s+from\s+{assistant_name_pattern})?"
        rf"|remove\s+phone\s+(.+?)(?:\s+from\s+{assistant_name_pattern})?"
        rf"|remove\s+(.+?)\s+from\s+{assistant_name_pattern})",
        command,
    )
    if unpair_match:
        cancel_pending_delete()
        return request_unpair_phone(
            (unpair_match.group(1) or unpair_match.group(2) or unpair_match.group(3)).strip()
        )

    return None
