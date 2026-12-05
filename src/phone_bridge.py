"""Secure local/Tailscale phone bridge for Jarvis V17.

Protocol: newline-delimited JSON over TCP.  For remote use, run the link over
Tailscale (WireGuard encrypted).  Do not expose this port directly to the
public Internet.

Authentication:
- One-time pairing code authorizes a new device.
- Desktop issues a random long-lived secret, stored with Windows DPAPI.
- Every reconnect uses a fresh server nonce + HMAC-SHA256 challenge.

The Android companion is intentionally visible: foreground notifications are
required for its long-running bridge/camera/screen services.
"""

from __future__ import annotations

import base64
import json
import os
import queue
import secrets
import socket
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

from .phone_security import protect_secret, unprotect_secret, verify_challenge
from .performance_metrics import measure
from .build_identity import runtime_identity
from .version import BUILD_ID, VERSION

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:  # pragma: no cover
    import logging
    logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PHONE_DIR = PROJECT_ROOT / "data" / "phone"
DEVICES_FILE = PHONE_DIR / "devices.json"
EVENTS_FILE = PHONE_DIR / "events.jsonl"
SCREEN_DIR = PHONE_DIR / "screens"
CAMERA_DIR = PHONE_DIR / "camera"

DEFAULT_HOST = os.environ.get("JARVIS_PHONE_HOST", "0.0.0.0")
DEFAULT_PORT = int(os.environ.get("JARVIS_PHONE_PORT", "8765"))
MAX_MESSAGE_BYTES = 7 * 1024 * 1024
PAIRING_TTL_SECONDS = 300
EVENT_MEMORY_LIMIT = 500
PERSIST_EVENTS = os.environ.get("JARVIS_PHONE_PERSIST_EVENTS", "0").strip() == "1"
HEARTBEAT_STALE_SECONDS = float(os.environ.get("JARVIS_PHONE_STALE_SECONDS", "65"))
START_READY_TIMEOUT_SECONDS = 1.5


def _ensure_dirs() -> None:
    for path in (PHONE_DIR, SCREEN_DIR, CAMERA_DIR):
        path.mkdir(parents=True, exist_ok=True)


def _atomic_json(path: Path, data: dict) -> None:
    _ensure_dirs()
    temp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def _read_json(path: Path, default: dict | None = None) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else dict(default or {})
    except Exception:
        return dict(default or {})


def _normalize(value: str) -> str:
    return " ".join(str(value or "").lower().strip().split())


def _local_ipv4_addresses() -> list[str]:
    result = []
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, family=socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and ip not in result:
                result.append(ip)
    except Exception:
        pass
    # UDP trick usually resolves the interface that would reach the Internet,
    # without actually sending traffic.
    try:
        probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        probe.settimeout(0.2)
        probe.connect(("8.8.8.8", 80))
        ip = probe.getsockname()[0]
        probe.close()
        if ip and not ip.startswith("127.") and ip not in result:
            result.insert(0, ip)
    except Exception:
        pass
    return result


def _safe_image_write(folder: Path, device_id: str, encoded: str, extension: str = ".png") -> str | None:
    try:
        raw = base64.b64decode(encoded, validate=True)
        if not raw or len(raw) > 6 * 1024 * 1024:
            return None
        safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in device_id)[:80] or "phone"
        path = folder / f"{safe}{extension}"
        temp = path.with_name(f"{path.stem}.{os.getpid()}.tmp{extension}")
        temp.write_bytes(raw)
        os.replace(temp, path)
        return str(path)
    except Exception:
        return None


@dataclass
class _PendingRequest:
    event: threading.Event = field(default_factory=threading.Event)
    response: dict | None = None


@dataclass
class _ClientSession:
    device_id: str
    name: str
    sock: socket.socket
    address: tuple
    capabilities: dict
    send_lock: threading.Lock = field(default_factory=threading.Lock)
    connected_at: float = field(default_factory=time.time)
    authenticated_at: float = field(default_factory=time.time)
    last_seen: float = field(default_factory=time.time)
    last_heartbeat: float = field(default_factory=time.time)

    def send(self, payload: dict) -> None:
        data = (json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self.send_lock:
            self.sock.sendall(data)


class PhoneBridgeServer:
    def __init__(self, host: str = DEFAULT_HOST, port: int = DEFAULT_PORT, heartbeat_stale_seconds: float = HEARTBEAT_STALE_SECONDS):
        self.host = host
        self.port = int(port)
        self.heartbeat_stale_seconds = max(2.0, float(heartbeat_stale_seconds))
        self._stop = threading.Event()
        self._ready = threading.Event()
        self._start_error: str | None = None
        self._server_socket: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._lock = threading.RLock()
        self._clients: dict[str, _ClientSession] = {}
        self._pending: dict[str, _PendingRequest] = {}
        self._events: deque[dict] = deque(maxlen=EVENT_MEMORY_LIMIT)
        self._alerts: queue.Queue = queue.Queue(maxsize=64)
        self._seen_event_ids: set[str] = set()
        self._seen_event_order: deque[str] = deque()
        self._pairing_code: str | None = None
        self._pairing_expiry = 0.0
        self._pairing_failed_attempts = 0
        self._pairing_ip_failures: dict[str, list[float]] = {}
        self._devices = _read_json(DEVICES_FILE, {"devices": {}})
        if not isinstance(self._devices.get("devices"), dict):
            self._devices = {"devices": {}}

    # ---------------- lifecycle ----------------
    def start(self) -> str:
        with self._lock:
            if self._thread is not None and self._thread.is_alive() and self._server_socket is not None:
                return f"Phone bridge is already running on port {self.port}."
            self._stop.clear()
            self._ready.clear()
            self._start_error = None
            self._thread = threading.Thread(target=self._serve, name="JarvisPhoneBridge", daemon=True)
            self._thread.start()
        self._ready.wait(START_READY_TIMEOUT_SECONDS)
        if self._server_socket is None:
            detail = self._start_error or "bridge did not become ready"
            return f"Phone bridge FAILED to start: {detail}."
        return f"Phone bridge started on port {self.port}."

    def stop(self) -> str:
        self._stop.set()
        self._ready.set()
        sock = self._server_socket
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass
        with self._lock:
            sessions = list(self._clients.values())
            self._clients.clear()
        for session in sessions:
            try:
                session.sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                session.sock.close()
            except Exception:
                pass
        thread = self._thread
        if thread is not None and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=1.2)
        return "Phone bridge stopped."

    def is_running(self) -> bool:
        thread = self._thread
        return bool(thread is not None and thread.is_alive() and not self._stop.is_set())

    # ---------------- pairing/device store ----------------
    def create_pairing_code(self) -> dict:
        with self._lock:
            self._pairing_code = f"{secrets.randbelow(1_000_000):06d}"
            self._pairing_expiry = time.time() + PAIRING_TTL_SECONDS
            self._pairing_failed_attempts = 0
            code = self._pairing_code
        return {
            "code": code,
            "expires_in_seconds": PAIRING_TTL_SECONDS,
            "port": self.port,
            "addresses": _local_ipv4_addresses(),
        }

    def _consume_pairing_code(self, code: str, client_ip: str = "") -> bool:
        with self._lock:
            now = time.time()
            ip_key = str(client_ip or "")
            recent = [t for t in self._pairing_ip_failures.get(ip_key, []) if t > now - 60.0]
            if recent:
                self._pairing_ip_failures[ip_key] = recent
            else:
                self._pairing_ip_failures.pop(ip_key, None)
            if len(recent) >= 5:
                return False
            if not self._pairing_code or now > self._pairing_expiry:
                self._pairing_code = None
                return False
            if not secrets.compare_digest(
                str(code or "").strip().encode("utf-8"), self._pairing_code.encode("utf-8")
            ):
                recent.append(now)
                self._pairing_ip_failures[ip_key] = recent
                self._pairing_failed_attempts += 1
                if self._pairing_failed_attempts >= 5:
                    self._pairing_code = None
                    self._pairing_expiry = 0.0
                return False
            self._pairing_code = None
            self._pairing_expiry = 0.0
            self._pairing_failed_attempts = 0
            self._pairing_ip_failures.pop(ip_key, None)
            return True

    def _save_device(self, device_id: str, name: str, secret: str, capabilities: dict | None = None) -> None:
        with self._lock:
            devices = self._devices.setdefault("devices", {})
            prior = dict(devices.get(device_id) or {})
            devices[device_id] = {
                "device_id": device_id,
                "name": str(name or prior.get("name") or "Android phone")[:120],
                "secret": protect_secret(secret),
                "paired_at": prior.get("paired_at") or time.time(),
                "last_seen": time.time(),
                "connection_state": prior.get("connection_state") or "OFFLINE",
                "last_successful_connection": prior.get("last_successful_connection"),
                "last_heartbeat": prior.get("last_heartbeat"),
                "last_error": prior.get("last_error") or "",
                "retry_count": int(prior.get("retry_count") or 0),
                "capabilities": dict(capabilities or prior.get("capabilities") or {}),
            }
            _atomic_json(DEVICES_FILE, self._devices)

    def _touch_device(self, session: _ClientSession, status: dict | None = None) -> None:
        with self._lock:
            item = self._devices.setdefault("devices", {}).get(session.device_id)
            if not isinstance(item, dict):
                return
            item["name"] = session.name
            now = time.time()
            item["last_seen"] = now
            item["last_heartbeat"] = session.last_heartbeat
            item["connection_state"] = "CONNECTED"
            item["last_successful_connection"] = item.get("last_successful_connection") or session.authenticated_at
            item["last_error"] = ""
            item["capabilities"] = dict(session.capabilities or {})
            if status:
                item["status"] = dict(status)
                state = str(status.get("connection_state") or "CONNECTED").upper()
                if state in {"OFFLINE", "CONNECTING", "AUTHENTICATING", "CONNECTED", "RETRYING"}:
                    item["android_reported_state"] = state
                item["retry_count"] = int(status.get("retry_count") or 0)
                item["android_last_error"] = str(status.get("last_error") or "")[:500]
                identity = status.get("build_identity")
                if isinstance(identity, dict):
                    item["android_identity"] = dict(identity)
            try:
                _atomic_json(DEVICES_FILE, self._devices)
            except Exception:
                logger.debug("Could not persist phone heartbeat", exc_info=True)

    def _update_device_connection(self, device_id: str, **fields) -> None:
        with self._lock:
            item = self._devices.setdefault("devices", {}).get(device_id)
            if not isinstance(item, dict):
                return
            item.update(fields)
            try:
                _atomic_json(DEVICES_FILE, self._devices)
            except Exception:
                logger.debug("Could not persist phone connection metadata", exc_info=True)

    def _mark_disconnected(self, device_id: str, error: str = "socket_closed") -> None:
        now = time.time()
        self._update_device_connection(
            device_id,
            connection_state="RETRYING",
            last_disconnected_at=now,
            last_error=str(error or "socket_closed")[:500],
        )

    def unpair(self, target: str) -> str:
        device = self.resolve_device(target, connected_only=False)
        if device is None:
            return "I could not identify that paired phone."
        device_id = device["device_id"]
        with self._lock:
            session = self._clients.pop(device_id, None)
            self._devices.setdefault("devices", {}).pop(device_id, None)
            _atomic_json(DEVICES_FILE, self._devices)
        if session:
            try:
                session.sock.close()
            except Exception:
                pass
        return f"Unpaired {device.get('name') or device_id}."

    # ---------------- server/auth ----------------
    def _serve(self) -> None:
        _ensure_dirs()
        try:
            server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server.bind((self.host, self.port))
            self.port = int(server.getsockname()[1])
            server.listen(8)
            server.settimeout(0.8)
            self._server_socket = server
            self._start_error = None
            self._ready.set()
            logger.info("Phone bridge listening on %s:%s", self.host, self.port)
        except Exception as exc:
            logger.exception("Phone bridge failed to bind")
            self._start_error = f"{exc.__class__.__name__}: {exc}"
            self._server_socket = None
            self._ready.set()
            return

        while not self._stop.is_set():
            try:
                client, address = server.accept()
                client.settimeout(35.0)
                threading.Thread(
                    target=self._handle_client,
                    args=(client, address),
                    name=f"JarvisPhoneClient-{address[0]}",
                    daemon=True,
                ).start()
            except socket.timeout:
                continue
            except OSError:
                break
            except Exception:
                logger.exception("Phone bridge accept failed")

        try:
            server.close()
        except Exception:
            pass

    def _read_message(self, reader) -> dict | None:
        line = reader.readline(MAX_MESSAGE_BYTES + 1)
        if not line or len(line) > MAX_MESSAGE_BYTES:
            return None
        try:
            value = json.loads(line.decode("utf-8"))
            return value if isinstance(value, dict) else None
        except Exception:
            return None

    def _handle_client(self, sock: socket.socket, address: tuple) -> None:
        session = None
        reader = sock.makefile("rb")
        try:
            nonce = secrets.token_urlsafe(24)
            sock.sendall((json.dumps({"type": "challenge", "nonce": nonce, "protocol": 2, "desktop_version": VERSION, "build_id": BUILD_ID, "desktop_identity": runtime_identity()}) + "\n").encode("utf-8"))
            first = self._read_message(reader)
            if not first:
                return

            msg_type = str(first.get("type") or "").lower()
            device_id = str(first.get("device_id") or "").strip()[:160]
            name = str(first.get("name") or "Android phone").strip()[:120]
            capabilities = first.get("capabilities") if isinstance(first.get("capabilities"), dict) else {}
            client_identity = first.get("build_identity") if isinstance(first.get("build_identity"), dict) else {}
            if not device_id:
                return

            post_session_reply = None
            if msg_type == "pair":
                if not self._consume_pairing_code(
                    str(first.get("code") or ""),
                    client_ip=str(address[0]) if address else "",
                ):
                    sock.sendall(b'{"type":"error","error":"invalid_or_expired_pairing_code"}\n')
                    return
                secret = secrets.token_urlsafe(32)
                self._save_device(device_id, name, secret, capabilities)
                # Do not acknowledge pairing until the server has committed the
                # live session. This avoids a client-observed success racing ahead
                # of desktop connection state on fast clients/Windows scheduling.
                post_session_reply = {"type": "paired", "token": secret, "device_id": device_id}
            elif msg_type == "auth":
                self._update_device_connection(device_id, connection_state="AUTHENTICATING", last_error="")
                with self._lock:
                    stored = dict(self._devices.get("devices", {}).get(device_id) or {})
                if not stored:
                    sock.sendall(b'{"type":"error","error":"device_not_paired"}\n')
                    return
                try:
                    secret = unprotect_secret(stored.get("secret", ""))
                except Exception:
                    sock.sendall(b'{"type":"error","error":"pairing_secret_unavailable"}\n')
                    return
                if not verify_challenge(secret, nonce, device_id, str(first.get("mac") or "")):
                    sock.sendall(b'{"type":"error","error":"authentication_failed"}\n')
                    return
                # Same invariant for reconnect: authenticated is only emitted after
                # _clients + persistent CONNECTED metadata are committed.
                post_session_reply = {"type": "authenticated"}
            else:
                return

            sock.settimeout(self.heartbeat_stale_seconds)
            session = _ClientSession(device_id, name, sock, address, capabilities)
            session.last_heartbeat = time.time()
            with self._lock:
                old = self._clients.get(device_id)
                self._clients[device_id] = session
            if old and old.sock is not sock:
                try:
                    old.sock.close()
                except Exception:
                    pass
            self._update_device_connection(
                device_id,
                connection_state="CONNECTED",
                last_successful_connection=time.time(),
                last_error="",
                retry_count=0,
                android_identity=dict(client_identity or {}),
            )
            self._touch_device(session)
            self._record_event({"kind": "connection", "device_id": device_id, "name": name, "state": "connected", "desktop_version": VERSION, "build_id": BUILD_ID})
            if post_session_reply is not None:
                session.send(post_session_reply)

            while not self._stop.is_set():
                try:
                    message = self._read_message(reader)
                except socket.timeout:
                    raise TimeoutError(f"no phone traffic for {self.heartbeat_stale_seconds:.0f}s")
                if not message:
                    break
                session.last_seen = time.time()
                self._handle_message(session, message)
        except Exception as exc:
            if session is not None:
                self._mark_disconnected(session.device_id, f"{exc.__class__.__name__}: {exc}")
            logger.debug("Phone client disconnected/failed: %s", address, exc_info=True)
        finally:
            if session is not None:
                was_current = False
                with self._lock:
                    if self._clients.get(session.device_id) is session:
                        self._clients.pop(session.device_id, None)
                        was_current = True
                if was_current:
                    current = self._devices.get("devices", {}).get(session.device_id, {})
                    if str(current.get("connection_state") or "") == "CONNECTED":
                        self._mark_disconnected(session.device_id, "socket_closed")
                    self._record_event({"kind": "connection", "device_id": session.device_id, "name": session.name, "state": "disconnected"})
            try:
                reader.close()
            except Exception:
                pass
            try:
                sock.close()
            except Exception:
                pass

    # ---------------- messages/events ----------------
    def _handle_message(self, session: _ClientSession, message: dict) -> None:
        msg_type = str(message.get("type") or "").lower()
        if msg_type == "heartbeat":
            status = message.get("status") if isinstance(message.get("status"), dict) else {}
            session.last_heartbeat = time.time()
            session.last_seen = session.last_heartbeat
            caps = message.get("capabilities") if isinstance(message.get("capabilities"), dict) else None
            if caps is not None:
                session.capabilities = caps
            self._touch_device(session, status=status)
            try:
                session.send({"type": "heartbeat_ack", "time": time.time(), "desktop_version": VERSION, "build_id": BUILD_ID})
            except Exception:
                pass
            return

        if msg_type == "action_result":
            request_id = str(message.get("request_id") or "")
            with self._lock:
                pending = self._pending.get(request_id)
            if pending is not None:
                pending.response = dict(message)
                pending.event.set()
            return

        if msg_type != "event":
            return

        event = dict(message)
        event["device_id"] = session.device_id
        event["device_name"] = session.name
        event.setdefault("time", time.time())
        event["received_at"] = time.time()
        kind = str(event.get("kind") or "unknown")
        event_id = str(event.get("event_id") or "").strip()

        if event_id and self._event_id_seen(event_id):
            try:
                session.send({"type": "event_ack", "event_id": event_id, "time": time.time()})
            except Exception:
                pass
            return

        if kind in {"screen_frame", "camera_frame"}:
            encoded = str(event.pop("data", "") or "")
            folder = SCREEN_DIR if kind == "screen_frame" else CAMERA_DIR
            path = _safe_image_write(folder, session.device_id, encoded, extension=".png")
            if path:
                event["path"] = path
            else:
                event["frame_error"] = "invalid_or_oversize_frame"

        self._record_event(event)
        if event_id:
            self._remember_event_id(event_id)
            try:
                session.send({"type": "event_ack", "event_id": event_id, "time": time.time()})
            except Exception:
                logger.debug("Could not acknowledge phone event %s", event_id, exc_info=True)


    def _event_id_seen(self, event_id: str) -> bool:
        if not event_id:
            return False
        with self._lock:
            return event_id in self._seen_event_ids

    def _remember_event_id(self, event_id: str) -> None:
        if not event_id:
            return
        with self._lock:
            if event_id in self._seen_event_ids:
                return
            self._seen_event_ids.add(event_id)
            self._seen_event_order.append(event_id)
            while len(self._seen_event_order) > 1200:
                expired = self._seen_event_order.popleft()
                self._seen_event_ids.discard(expired)

    def _record_event(self, event: dict) -> None:
        event = dict(event)
        event.setdefault("time", time.time())
        with self._lock:
            self._events.append(event)
        try:
            kind = str(event.get("kind") or "")
            should_alert = kind == "sms" or (kind == "call" and str(event.get("state") or "").lower() == "ringing")
            if should_alert:
                try:
                    self._alerts.put_nowait(dict(event))
                except queue.Full:
                    try:
                        self._alerts.get_nowait()
                    except Exception:
                        pass
                    try:
                        self._alerts.put_nowait(dict(event))
                    except Exception:
                        pass
        except Exception:
            pass
        if PERSIST_EVENTS:
            try:
                _ensure_dirs()
                with EVENTS_FILE.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps(event, ensure_ascii=False) + "\n")
            except Exception:
                logger.debug("Could not append phone event", exc_info=True)

    # ---------------- queries/actions ----------------
    def list_devices(self) -> list[dict]:
        now = time.time()
        stale_sessions = []
        with self._lock:
            for device_id, session in list(self._clients.items()):
                if now - max(session.last_seen, session.last_heartbeat) > self.heartbeat_stale_seconds:
                    stale_sessions.append((device_id, session))
                    self._clients.pop(device_id, None)
            stored = [dict(value) for value in self._devices.get("devices", {}).values() if isinstance(value, dict)]
            connected = set(self._clients)
        for device_id, session in stale_sessions:
            try:
                session.sock.close()
            except Exception:
                pass
            self._mark_disconnected(device_id, "heartbeat_stale")

        result = []
        for item in stored:
            item.pop("secret", None)
            is_connected = item.get("device_id") in connected
            item["connected"] = is_connected
            if is_connected:
                item["connection_state"] = "CONNECTED"
            else:
                state = str(item.get("connection_state") or "OFFLINE").upper()
                disconnected_at = float(item.get("last_disconnected_at") or 0.0)
                if state == "RETRYING" and disconnected_at and now - disconnected_at > 180.0:
                    state = "OFFLINE"
                if state not in {"OFFLINE", "CONNECTING", "AUTHENTICATING", "RETRYING"}:
                    state = "OFFLINE"
                item["connection_state"] = state
            result.append(item)
        return sorted(result, key=lambda item: (not item.get("connected"), _normalize(item.get("name"))))

    def resolve_device(self, target: str | None, connected_only: bool = True) -> dict | None:
        devices = self.list_devices()
        if connected_only:
            devices = [item for item in devices if item.get("connected")]
        if not devices:
            return None
        text = _normalize(target or "")
        if not text:
            return devices[0] if len(devices) == 1 else None

        exact = [item for item in devices if text in {_normalize(item.get("name")), _normalize(item.get("device_id"))}]
        if len(exact) == 1:
            return exact[0]
        contains = [item for item in devices if text in _normalize(item.get("name")) or text in _normalize(item.get("device_id"))]
        if len(contains) == 1:
            return contains[0]
        return None

    def recent_events(self, kind: str | None = None, target: str | None = None, limit: int = 10) -> list[dict]:
        device = self.resolve_device(target, connected_only=False) if target else None
        device_id = device.get("device_id") if device else None
        with self._lock:
            events = list(self._events)
        filtered = []
        for event in reversed(events):
            if kind and str(event.get("kind")) != kind:
                continue
            if device_id and event.get("device_id") != device_id:
                continue
            filtered.append(dict(event))
            if len(filtered) >= max(1, int(limit)):
                break
        return filtered

    def send_command(self, action: str, target: str | None = None, payload: dict | None = None, timeout: float = 8.0) -> dict:
        with measure("phone_command"):
            device = self.resolve_device(target, connected_only=True)
            if device is None:
                connected = [item for item in self.list_devices() if item.get("connected")]
                if len(connected) > 1 and not target:
                    return {"ok": False, "error": "multiple_connected_devices", "devices": connected}
                return {"ok": False, "error": "phone_not_connected"}
            device_id = str(device.get("device_id"))
            with self._lock:
                session = self._clients.get(device_id)
            if session is None:
                return {"ok": False, "error": "phone_not_connected"}

            request_id = uuid.uuid4().hex
            pending = _PendingRequest()
            with self._lock:
                self._pending[request_id] = pending
            try:
                session.send({
                    "type": "command",
                    "request_id": request_id,
                    "action": str(action),
                    "payload": dict(payload or {}),
                })
                if not pending.event.wait(max(0.5, float(timeout))):
                    return {"ok": False, "error": "phone_command_timeout", "device": device}
                response = dict(pending.response or {})
                response.setdefault("device", device)
                return response
            except Exception as exc:
                return {"ok": False, "error": f"send_failed:{exc}", "device": device}
            finally:
                with self._lock:
                    self._pending.pop(request_id, None)

    def pop_alerts(self, limit: int = 1) -> list[dict]:
        items = []
        for _ in range(max(0, int(limit))):
            try:
                items.append(self._alerts.get_nowait())
            except queue.Empty:
                break
        return items

    def status(self) -> dict:
        devices = self.list_devices()
        connected = sum(1 for item in devices if item.get("connected"))
        if not self.is_running():
            state = "OFFLINE"
        elif connected:
            state = "CONNECTED"
        elif any(str(item.get("connection_state")) == "AUTHENTICATING" for item in devices):
            state = "AUTHENTICATING"
        elif any(str(item.get("connection_state")) == "RETRYING" for item in devices):
            state = "RETRYING"
        else:
            state = "CONNECTING" if devices else "OFFLINE"
        return {
            "running": self.is_running(),
            "state": state,
            "host": self.host,
            "port": self.port,
            "addresses": _local_ipv4_addresses(),
            "paired": len(devices),
            "connected": connected,
            "desktop_identity": runtime_identity(),
            "devices": devices,
        }


_SERVER = PhoneBridgeServer()


def start_phone_bridge() -> str:
    return _SERVER.start()


def stop_phone_bridge() -> str:
    return _SERVER.stop()


def create_pairing_code() -> dict:
    if not _SERVER.is_running():
        _SERVER.start()
        time.sleep(0.05)
    return _SERVER.create_pairing_code()


def phone_bridge_status() -> dict:
    return _SERVER.status()


def list_paired_phones() -> list[dict]:
    return _SERVER.list_devices()


def recent_phone_events(kind: str | None = None, target: str | None = None, limit: int = 10) -> list[dict]:
    return _SERVER.recent_events(kind=kind, target=target, limit=limit)


def send_phone_command(action: str, target: str | None = None, payload: dict | None = None, timeout: float = 8.0) -> dict:
    return _SERVER.send_command(action=action, target=target, payload=payload, timeout=timeout)


def unpair_phone(target: str) -> str:
    return _SERVER.unpair(target)


def pop_phone_alerts(limit: int = 1) -> list[dict]:
    return _SERVER.pop_alerts(limit=limit)


def resolve_paired_phone(target: str | None = None, connected_only: bool = True) -> dict | None:
    return _SERVER.resolve_device(target, connected_only=connected_only)
