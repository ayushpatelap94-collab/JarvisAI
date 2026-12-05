"""User-facing phone integration commands for Jarvis V17."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .phone_verification import verify_phone_readback, volume_tolerance_from_data

from .phone_bridge import (
    CAMERA_DIR,
    SCREEN_DIR,
    create_pairing_code,
    list_paired_phones,
    phone_bridge_status,
    recent_phone_events,
    resolve_paired_phone,
    send_phone_command,
    start_phone_bridge,
    stop_phone_bridge,
    unpair_phone,
)

_PENDING_SMS = None
_PENDING_SMS_EXPIRES = 0.0
_PENDING_UNPAIR = None
_PENDING_UNPAIR_EXPIRES = 0.0
_PENDING_TIMEOUT = 120.0


def _device_label(device: dict | None) -> str:
    if not device:
        return "phone"
    return str(device.get("name") or device.get("device_id") or "phone")


def _command_error(response: dict, action: str) -> str:
    error = str(response.get("error") or "phone_action_failed")
    if error == "multiple_connected_devices":
        names = [str(item.get("name") or item.get("device_id")) for item in response.get("devices") or []]
        return f"More than one phone is connected: {', '.join(names)}. Tell me which phone to use."
    if error == "phone_not_connected":
        return "I could not find a connected paired phone."
    if error == "phone_command_timeout":
        return f"The phone did not confirm {action} in time."
    if error == "write_settings_required":
        return (
            "System-control access is required on the phone. Open Jarvis Phone Companion and tap "
            "ALLOW SYSTEM CONTROL, then allow Modify system settings."
        )
    if error == "notification_policy_access_required":
        return (
            "DND/ringer access is required on the phone. Open Jarvis Phone Companion and tap "
            "ALLOW DND / RINGER CONTROL, then enable Jarvis Phone Companion."
        )
    if error == "device_admin_required":
        return (
            "Remote lock needs owner approval. Open Jarvis Phone Companion, tap ENABLE REMOTE LOCK, "
            "and activate the Jarvis device-admin permission."
        )
    if error == "volume_fixed":
        return "Android reports that this phone uses a fixed-volume policy, so Jarvis cannot change that volume stream."
    if error == "invalid_value":
        return f"The phone rejected the value for {action}."
    if error == "setting_write_failed":
        return f"Android did not accept the requested {action} setting change."
    return f"The phone could not complete {action}: {error}."


def _format_age(timestamp) -> str:
    try:
        age = max(0, int(time.time() - float(timestamp)))
    except Exception:
        return "unknown"
    if age < 60:
        return f"{age}s ago"
    if age < 3600:
        return f"{age // 60}m ago"
    return f"{age // 3600}h ago"


def format_phone_bridge_status() -> str:
    status = phone_bridge_status()
    devices = status.get("devices") or []
    bridge = "running" if status.get("running") else "stopped"
    state = str(status.get("state") or "OFFLINE")
    identity = status.get("desktop_identity") if isinstance(status.get("desktop_identity"), dict) else {}
    version = identity.get("desktop_version") or "unknown"
    build_id = str(identity.get("build_id") or "unknown")
    source_hash = str(identity.get("source_sha256") or "")
    reported_at = str(identity.get("reported_at") or "unknown")
    source_short = source_hash[:12] + "..." if source_hash else "unknown"
    text = (
        f"Phone bridge is {bridge} on port {status.get('port')}; state={state}; "
        f"{status.get('connected', 0)} connected, {status.get('paired', 0)} paired; "
        f"desktop={version}; build={build_id}; source={source_short}; audit_time_utc={reported_at}."
    )
    if devices:
        rows = []
        for item in devices[:6]:
            phone_state = str(item.get("connection_state") or ("CONNECTED" if item.get("connected") else "OFFLINE"))
            status_data = item.get("status") if isinstance(item.get("status"), dict) else {}
            heartbeat = item.get("last_heartbeat") or status_data.get("last_heartbeat")
            retry_count = item.get("retry_count") or status_data.get("retry_count") or 0
            last_error = str(item.get("android_last_error") or item.get("last_error") or "").strip()
            android_identity = item.get("android_identity") if isinstance(item.get("android_identity"), dict) else {}
            app_version = str(android_identity.get("app_version") or "unknown")
            android_release = str(android_identity.get("android_release") or "unknown")
            manufacturer = str(android_identity.get("manufacturer") or "").strip()
            model = str(android_identity.get("model") or "").strip()
            apk_hash = str(android_identity.get("apk_sha256") or "")
            device_label = " ".join(part for part in (manufacturer, model) if part).strip() or _device_label(item)
            row = (
                f"{_device_label(item)} [{phone_state}, heartbeat={_format_age(heartbeat)}, retries={retry_count}, "
                f"app={app_version}, Android={android_release}, device={device_label}"
            )
            if apk_hash:
                row += f", apk={apk_hash[:12]}..."
            row += "]"
            if last_error:
                row += f" error={last_error[:120]}"
            rows.append(row)
        text += " Phones: " + "; ".join(rows) + "."
    return text


def format_phone_pairing_code() -> str:
    info = create_pairing_code()
    addresses = info.get("addresses") or []
    address_text = addresses[0] if addresses else "your laptop's LAN or Tailscale IP"
    return (
        f"Phone pairing code: {info['code']}. It expires in 5 minutes. "
        f"In the Android companion, enter laptop address {address_text} and port {info['port']}. "
        "For remote use, use the laptop's Tailscale IP instead of port-forwarding the bridge."
    )


def format_phone_list() -> str:
    devices = list_paired_phones()
    if not devices:
        return "No phones are paired yet. Say phone pairing code to pair one."
    lines = ["Paired phones:"]
    for index, item in enumerate(devices, 1):
        state = "connected" if item.get("connected") else "offline"
        status = item.get("status") or {}
        battery = status.get("battery_percent")
        suffix = f", battery {battery:.0f}%" if isinstance(battery, (int, float)) else ""
        lines.append(f"{index}. {_device_label(item)} — {state}{suffix}")
    return "\n".join(lines)


def format_phone_notifications(target: str | None = None, limit: int = 20) -> str:
    events = recent_phone_events(kind="notification", target=target, limit=limit)
    if not events:
        return "No recent relayed phone notifications are available in this session."
    lines = ["Recent phone notifications:"]
    for index, event in enumerate(events, 1):
        app = str(event.get("app_label") or event.get("app") or event.get("package") or "App").strip()
        title = str(event.get("title") or "").strip()
        text = str(event.get("text") or event.get("big_text") or event.get("raw_text") or "").strip()
        body = " — ".join(part for part in (title, text) if part) or "notification"
        body = " ".join(body.replace("\r", " ").replace("\n", " | ").split())
        device_name = str(event.get("device_name") or "phone")
        lines.append(f"{index}. {device_name}: {app}: {body}"[:900])
    return "\n".join(lines)


def format_phone_notification_diagnostics(target: str | None = None) -> str:
    device = resolve_paired_phone(target, connected_only=False)
    if device is None:
        return "I could not identify that paired phone."
    status = device.get("status") or {}
    caps = device.get("capabilities") or {}
    listener = status.get("notification_listener_connected")
    if listener is None:
        listener = caps.get("notification_listener_connected")
    pending = status.get("notification_queue_pending")
    last_package = str(status.get("notification_last_package") or "").strip()
    last_capture = status.get("notification_last_capture_at")
    recent = recent_phone_events(kind="notification", target=str(device.get("device_id")), limit=1)

    listener_text = "connected" if listener is True else "not connected" if listener is False else "unknown"
    parts = [
        f"Notification relay diagnostics for {_device_label(device)}:",
        f"listener={listener_text}",
        f"queued_on_phone={pending if isinstance(pending, (int, float)) else 'unknown'}",
        f"desktop_recent_notifications={'yes' if recent else 'no'}",
    ]
    if last_package:
        parts.append(f"last_captured_package={last_package}")
    if isinstance(last_capture, (int, float)) and last_capture > 0:
        age = max(0, int(time.time() - float(last_capture)))
        parts.append(f"last_capture={age}s ago")
    return " ".join(parts)


def phone_notification_relay_test(target: str | None = None) -> str:
    before = recent_phone_events(kind="notification", target=target, limit=10)
    before_ids = {str(item.get("event_id") or "") for item in before}
    response = send_phone_command("notification_relay_test", target=target, timeout=8.0)
    if not response.get("ok"):
        return _command_error(response, "notification relay self-test")

    deadline = time.time() + 3.0
    while time.time() < deadline:
        for event in recent_phone_events(kind="notification", target=target, limit=12):
            event_id = str(event.get("event_id") or "")
            title = str(event.get("title") or "")
            if event_id not in before_ids and "relay test" in title.lower():
                return "Notification relay self-test PASS. Android listener -> reliable phone queue -> desktop bridge -> event store is working."
        time.sleep(0.15)
    return (
        "The phone accepted the self-test command, but the test notification did not reach the desktop event store within 3 seconds. "
        "Run phone notification diagnostics next."
    )


def format_phone_sms(target: str | None = None, limit: int = 5) -> str:
    events = recent_phone_events(kind="sms", target=target, limit=limit)
    if not events:
        return "No recent relayed SMS messages are available in this session."
    lines = ["Recent phone SMS messages:"]
    for index, event in enumerate(events, 1):
        sender = str(event.get("from") or "unknown sender")
        text = str(event.get("text") or "").strip()
        lines.append(f"{index}. {sender}: {text}"[:500])
    return "\n".join(lines)


def format_phone_calls(target: str | None = None, limit: int = 5) -> str:
    events = recent_phone_events(kind="call", target=target, limit=limit)
    if not events:
        return "No recent relayed call events are available in this session."
    lines = ["Recent phone call events:"]
    for index, event in enumerate(events, 1):
        state = str(event.get("state") or "unknown")
        number = str(event.get("number") or "number unavailable")
        lines.append(f"{index}. {state}: {number}")
    return "\n".join(lines)


def phone_flash(enabled: bool, target: str | None = None) -> str:
    response = send_phone_command("flash", target=target, payload={"enabled": bool(enabled)})
    if not response.get("ok"):
        return _command_error(response, "flash control")
    return f"Turned {'on' if enabled else 'off'} the flash on {_device_label(response.get('device'))}."


def _phone_control(action: str, *, target: str | None = None, payload: dict | None = None, label: str) -> dict:
    response = send_phone_command(action, target=target, payload=payload or {}, timeout=8.0)
    if not response.get("ok"):
        return {"ok": False, "message": _command_error(response, label), "response": response}
    return {"ok": True, "message": "", "response": response}


def _verified_control(
    action: str,
    *,
    target: str | None,
    payload: dict,
    label: str,
    field: str,
    requested,
    tolerance: float = 0.0,
    accepted_actuals: set | None = None,
) -> dict:
    """Execute one control and require Android readback before declaring success."""
    result = _phone_control(action, target=target, payload=payload, label=label)
    if not result["ok"]:
        return result
    response = result["response"]
    data = response.get("data") if isinstance(response.get("data"), dict) else {}
    verdict = verify_phone_readback(
        field=field,
        requested=requested,
        data=data,
        tolerance=tolerance,
        accepted_actuals=accepted_actuals,
    )
    result["verification"] = verdict
    if verdict.ok:
        return result
    result["ok"] = False
    result["message"] = f"{verdict.status}: {label} was not verified. {verdict.detail}"
    return result


def format_phone_control_status(target: str | None = None) -> str:
    result = _phone_control("control_status", target=target, label="phone control status")
    if not result["ok"]:
        return result["message"]
    response = result["response"]
    data = response.get("data") or {}
    device = _device_label(response.get("device"))

    def yes_no(value):
        return "yes" if value is True else "no" if value is False else "unknown"

    brightness = data.get("brightness_percent")
    media = data.get("media_volume_percent")
    ring = data.get("ring_volume_percent")
    alarm = data.get("alarm_volume_percent")
    timeout = data.get("screen_timeout_seconds")
    lines = [f"Phone controls for {device}:"]
    if isinstance(brightness, (int, float)):
        lines.append(f"brightness={int(round(brightness))}%")
    lines.append(f"auto_brightness={yes_no(data.get('auto_brightness'))}")
    if isinstance(media, (int, float)):
        lines.append(f"media_volume={int(round(media))}%")
    if isinstance(ring, (int, float)):
        lines.append(f"ring_volume={int(round(ring))}%")
    if isinstance(alarm, (int, float)):
        lines.append(f"alarm_volume={int(round(alarm))}%")
    lines.append(f"media_muted={yes_no(data.get('media_muted'))}")
    lines.append(f"ringer_mode={data.get('ringer_mode', 'unknown')}")
    lines.append(f"auto_rotate={yes_no(data.get('auto_rotate'))}")
    if isinstance(timeout, (int, float)):
        lines.append(f"screen_timeout={int(round(timeout))}s")
    lines.append(f"dnd={data.get('dnd_mode', 'unknown')}")
    lines.append(f"system_control_access={yes_no(data.get('can_write_settings'))}")
    lines.append(f"dnd_access={yes_no(data.get('notification_policy_access'))}")
    lines.append(f"remote_lock_access={yes_no(data.get('device_admin_active'))}")
    identity = data.get("build_identity") if isinstance(data.get("build_identity"), dict) else {}
    if identity:
        lines.append(f"android_app={identity.get('app_version', 'unknown')}")
        lines.append(f"android={identity.get('android_release', 'unknown')}")
        lines.append(f"model={identity.get('manufacturer', '')} {identity.get('model', '')}".strip())
        apk_hash = str(identity.get("apk_sha256") or "")
        if apk_hash:
            lines.append(f"apk_sha256={apk_hash[:12]}...")
    return " ".join(lines)


def phone_set_brightness(percent: int, target: str | None = None) -> str:
    percent = max(0, min(100, int(percent)))
    result = _verified_control(
        "set_brightness", target=target, payload={"percent": percent}, label="brightness control",
        field="brightness_percent", requested=percent, tolerance=2.0,
    )
    if not result["ok"]:
        return result["message"]
    actual = (result["response"].get("data") or {}).get("brightness_percent")
    return f"Verified {_device_label(result['response'].get('device'))} brightness at {int(round(actual))}%."


def phone_brightness_step(delta_percent: int, target: str | None = None) -> str:
    delta = max(-100, min(100, int(delta_percent)))
    result = _phone_control(
        "brightness_step", target=target, payload={"delta_percent": delta}, label="brightness control"
    )
    if not result["ok"]:
        return result["message"]
    data = result["response"].get("data") or {}
    before = data.get("previous_brightness_percent")
    after = data.get("brightness_percent")
    if not isinstance(after, (int, float)):
        return "UNKNOWN: Android did not return brightness readback after the adjustment."
    if isinstance(before, (int, float)):
        moved = after > before if delta > 0 else after < before
        at_boundary = (delta > 0 and before >= 99) or (delta < 0 and before <= 1)
        if not moved and not at_boundary:
            return f"FAILED: brightness did not move in the requested direction (before={before}, actual={after})."
    return f"Verified {_device_label(result['response'].get('device'))} brightness at {int(round(after))}%."


def phone_set_auto_brightness(enabled: bool, target: str | None = None) -> str:
    result = _verified_control(
        "auto_brightness", target=target, payload={"enabled": bool(enabled)}, label="auto-brightness control",
        field="auto_brightness", requested=bool(enabled),
    )
    if not result["ok"]:
        return result["message"]
    return f"Verified auto brightness {'on' if enabled else 'off'} on {_device_label(result['response'].get('device'))}."


def phone_set_volume(percent: int, stream: str = "media", target: str | None = None) -> str:
    stream = str(stream or "media").lower().strip()
    percent = max(0, min(100, int(percent)))
    raw = _phone_control(
        "volume_set", target=target, payload={"stream": stream, "percent": percent},
        label=f"{stream} volume control",
    )
    if not raw["ok"]:
        return raw["message"]
    response = raw["response"]
    data = response.get("data") if isinstance(response.get("data"), dict) else {}
    verdict = verify_phone_readback(
        field="volume_percent", requested=percent, data=data,
        tolerance=volume_tolerance_from_data(data),
    )
    if not verdict.ok:
        return f"{verdict.status}: {stream} volume was not verified on {_device_label(response.get('device'))}. {verdict.detail}"
    actual = data.get("volume_percent")
    stream_current = data.get("stream_current")
    stream_max = data.get("stream_max")
    raw_levels = f" (raw {stream_current}/{stream_max})" if stream_current is not None and stream_max is not None else ""
    return f"Verified {stream} volume on {_device_label(response.get('device'))} at {int(round(actual))}%{raw_levels}."


def phone_volume_step(delta_percent: int, stream: str = "media", target: str | None = None) -> str:
    stream = str(stream or "media").lower().strip()
    delta = max(-100, min(100, int(delta_percent)))
    result = _phone_control(
        "volume_step", target=target, payload={"stream": stream, "delta_percent": delta},
        label=f"{stream} volume control",
    )
    if not result["ok"]:
        return result["message"]
    data = result["response"].get("data") or {}
    before = data.get("previous_percent")
    after = data.get("volume_percent")
    if not isinstance(after, (int, float)):
        return f"UNKNOWN: Android returned no {stream} volume readback."
    if isinstance(before, (int, float)):
        moved = after > before if delta > 0 else after < before
        at_boundary = (delta > 0 and before >= 99) or (delta < 0 and before <= 1)
        if not moved and not at_boundary:
            return f"FAILED: {stream} volume did not move in the requested direction (before={before}, actual={after})."
    return f"Verified {stream} volume on {_device_label(result['response'].get('device'))} at {int(round(after))}%."


def phone_mute_media(muted: bool, target: str | None = None) -> str:
    result = _verified_control(
        "media_mute", target=target, payload={"muted": bool(muted)}, label="media mute control",
        field="media_muted", requested=bool(muted),
    )
    if not result["ok"]:
        return result["message"]
    return f"Verified media {'muted' if muted else 'unmuted'} on {_device_label(result['response'].get('device'))}."


def phone_set_ringer_mode(mode: str, target: str | None = None) -> str:
    mode = str(mode or "").lower().strip()
    result = _verified_control(
        "ringer_mode", target=target, payload={"mode": mode}, label="ringer mode control",
        field="ringer_mode", requested=mode,
    )
    if not result["ok"]:
        return result["message"]
    return f"Verified {_device_label(result['response'].get('device'))} in {mode} mode."


def phone_set_auto_rotate(enabled: bool, target: str | None = None) -> str:
    result = _verified_control(
        "auto_rotate", target=target, payload={"enabled": bool(enabled)}, label="auto-rotate control",
        field="auto_rotate", requested=bool(enabled),
    )
    if not result["ok"]:
        return result["message"]
    return f"Verified auto rotate {'on' if enabled else 'off'} on {_device_label(result['response'].get('device'))}."


def phone_set_screen_timeout(seconds: int, target: str | None = None) -> str:
    seconds = int(seconds)
    result = _verified_control(
        "screen_timeout", target=target, payload={"seconds": seconds}, label="screen-timeout control",
        field="screen_timeout_seconds", requested=seconds, tolerance=1.0,
    )
    if not result["ok"]:
        return result["message"]
    return f"Verified screen timeout on {_device_label(result['response'].get('device'))} at {seconds} seconds."


def phone_set_dnd(enabled: bool, target: str | None = None) -> str:
    expected = {"priority", "alarms", "none"} if enabled else {"off"}
    result = _verified_control(
        "dnd", target=target, payload={"enabled": bool(enabled)}, label="Do Not Disturb control",
        field="dnd_mode", requested="on" if enabled else "off", accepted_actuals=expected,
    )
    if not result["ok"]:
        return result["message"]
    actual = (result["response"].get("data") or {}).get("dnd_mode")
    return f"Verified Do Not Disturb {'on' if enabled else 'off'} on {_device_label(result['response'].get('device'))} (Android mode={actual})."


def phone_lock(target: str | None = None) -> str:
    result = _verified_control(
        "lock_device", target=target, payload={}, label="remote lock",
        field="device_locked", requested=True,
    )
    if not result["ok"]:
        return result["message"]
    return f"Verified {_device_label(result['response'].get('device'))} is locked."


def phone_accept_call(target: str | None = None) -> str:
    response = send_phone_command("accept_call", target=target)
    if not response.get("ok"):
        return _command_error(response, "call acceptance")
    return f"Asked {_device_label(response.get('device'))} to accept the ringing call."


def phone_reject_call(target: str | None = None) -> str:
    response = send_phone_command("reject_call", target=target)
    if not response.get("ok"):
        return _command_error(response, "call rejection")
    return f"Asked {_device_label(response.get('device'))} to reject the ringing call."


def phone_camera_snapshot(target: str | None = None) -> str:
    response = send_phone_command("camera_snapshot", target=target, timeout=12.0)
    if not response.get("ok"):
        return _command_error(response, "camera snapshot")
    return (
        f"Requested a camera snapshot from {_device_label(response.get('device'))}. "
        "Camera Remote Mode must already be enabled on the phone."
    )


def phone_screen_snapshot(target: str | None = None) -> str:
    device = resolve_paired_phone(target, connected_only=False)
    if device is None:
        return "I could not identify that paired phone."
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(device.get("device_id")))[:80] or "phone"
    path = SCREEN_DIR / f"{safe}.png"
    if not path.exists():
        return "No phone screen frame has been received yet. Start Screen Share on the phone first."
    try:
        os.startfile(str(path))  # type: ignore[attr-defined]
    except Exception:
        subprocess.Popen(["explorer.exe", str(path)]) if os.name == "nt" else None
    return f"Opening the latest screen frame from {_device_label(device)}."


def _open_viewer(kind: str, target: str | None = None) -> str:
    device = resolve_paired_phone(target, connected_only=True)
    if device is None:
        return "I could not identify a connected phone for the viewer."
    command = [
        sys.executable,
        "-m",
        "src.phone_viewer",
        "--kind",
        kind,
        "--device-id",
        str(device.get("device_id")),
        "--name",
        _device_label(device),
    ]
    kwargs = {"cwd": str(Path(__file__).resolve().parent.parent)}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(command, **kwargs)
    return f"Opening live {kind} viewer for {_device_label(device)}."


def open_phone_screen(target: str | None = None) -> str:
    return _open_viewer("screen", target)


def open_phone_camera(target: str | None = None) -> str:
    return _open_viewer("camera", target)


def request_send_sms(number: str, message: str, target: str | None = None) -> str:
    global _PENDING_SMS, _PENDING_SMS_EXPIRES
    clean_number = re.sub(r"[^0-9+]", "", str(number or ""))
    clean_message = str(message or "").strip()
    if len(clean_number) < 7 or len(clean_number) > 18:
        return "That phone number does not look valid."
    if not clean_message:
        return "Tell me the SMS message to send."
    if len(clean_message) > 1000:
        return "The SMS text is too long for this command."
    device = resolve_paired_phone(target, connected_only=True)
    if device is None:
        connected = [item for item in list_paired_phones() if item.get("connected")]
        if len(connected) > 1 and not target:
            return "More than one phone is connected. Tell me which phone should send the SMS."
        return "I could not find a connected paired phone."
    _PENDING_SMS = {
        "number": clean_number,
        "message": clean_message,
        "target": str(device.get("device_id")),
        "device_name": _device_label(device),
    }
    _PENDING_SMS_EXPIRES = time.time() + _PENDING_TIMEOUT
    preview = clean_message if len(clean_message) <= 120 else clean_message[:117] + "..."
    return f"Send SMS to {clean_number} from {_device_label(device)} saying: {preview}? Say yes to confirm or no to cancel."


def handle_pending_phone_confirmation(text: str):
    global _PENDING_SMS, _PENDING_SMS_EXPIRES, _PENDING_UNPAIR, _PENDING_UNPAIR_EXPIRES
    command = str(text or "").lower().strip()
    yes = command in {"yes", "yeah", "yep", "confirm", "do it", "send it", "haan", "ha"}
    no = command in {"no", "nope", "cancel", "don't", "do not", "nahi"}

    if _PENDING_SMS is not None:
        if time.time() > _PENDING_SMS_EXPIRES:
            _PENDING_SMS = None
            return "The pending SMS confirmation expired."
        if yes:
            pending = _PENDING_SMS
            _PENDING_SMS = None
            response = send_phone_command(
                "send_sms",
                target=pending["target"],
                payload={"number": pending["number"], "message": pending["message"]},
                timeout=10.0,
            )
            if not response.get("ok"):
                return _command_error(response, "SMS sending")
            return f"SMS sent from {pending['device_name']} to {pending['number']}."
        if no:
            _PENDING_SMS = None
            return "SMS cancelled."
        return None

    if _PENDING_UNPAIR is not None:
        if time.time() > _PENDING_UNPAIR_EXPIRES:
            _PENDING_UNPAIR = None
            return "The pending phone unpair confirmation expired."
        if yes:
            target = _PENDING_UNPAIR
            _PENDING_UNPAIR = None
            return unpair_phone(target)
        if no:
            _PENDING_UNPAIR = None
            return "Phone unpair cancelled."
    return None


def request_unpair_phone(target: str) -> str:
    global _PENDING_UNPAIR, _PENDING_UNPAIR_EXPIRES
    device = resolve_paired_phone(target, connected_only=False)
    if device is None:
        return "I could not identify that paired phone."
    _PENDING_UNPAIR = str(device.get("device_id"))
    _PENDING_UNPAIR_EXPIRES = time.time() + _PENDING_TIMEOUT
    return f"Unpair {_device_label(device)} from Jarvis? Say yes to confirm or no to cancel."


def phone_connection_summary_for_hud() -> dict:
    status = phone_bridge_status()
    return {
        "bridge_running": bool(status.get("running")),
        "state": str(status.get("state") or "OFFLINE"),
        "paired": int(status.get("paired") or 0),
        "connected": int(status.get("connected") or 0),
        "desktop_identity": dict(status.get("desktop_identity") or {}),
        "devices": [
            {
                "name": _device_label(item),
                "connected": bool(item.get("connected")),
                "state": str(item.get("connection_state") or "OFFLINE"),
                "battery_percent": (item.get("status") or {}).get("battery_percent"),
                "last_heartbeat": item.get("last_heartbeat"),
                "last_successful_connection": item.get("last_successful_connection"),
                "retry_count": int(item.get("retry_count") or 0),
                "last_error": str(item.get("android_last_error") or item.get("last_error") or ""),
                "android_identity": dict(item.get("android_identity") or {}),
            }
            for item in (status.get("devices") or [])[:4]
        ],
    }

