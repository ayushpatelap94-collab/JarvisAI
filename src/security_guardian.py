"""Jarvis Phase 3B - local defensive Security Guardian.

This module is deliberately passive/safe:
- it never opens suspicious links,
- it never executes downloaded files,
- it never deletes or quarantines anything,
- it performs bounded local static analysis only,
- it watches Downloads and removable drives,
- it records security events and queues only meaningful alerts.

Phase 3B adds deeper file/content checks, extension mismatch detection,
stronger phishing URL heuristics, numeric risk scoring, and alert de-duplication.
No new third-party dependency is required.
"""

from __future__ import annotations

import ctypes
import hashlib
import ipaddress
import json
import os
import re
import subprocess
import threading
import time
import zipfile
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote, urlsplit

try:
    from .logger_config import get_logger

    logger = get_logger(__name__)
except Exception:
    import logging

    logger = logging.getLogger(__name__)


# =========================================================
# PATHS / STATE
# =========================================================

BASE_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BASE_DIR.parent
DATA_DIR = PROJECT_ROOT / "data"
SECURITY_LOG = DATA_DIR / "security_events.jsonl"

POLL_SECONDS = 2.5
MAX_HASH_BYTES = 1024 * 1024 * 1024  # 1 GiB safety cap
MAX_SCRIPT_SCAN_BYTES = 512 * 1024   # bounded static script scan
MAX_ARCHIVE_SCAN_BYTES = 300 * 1024 * 1024
MAX_ARCHIVE_MEMBERS = 600
MAX_RECENT_EVENTS = 150
MAX_ALERT_QUEUE = 25
DOWNLOAD_ALERT_DEDUPE_SECONDS = 120

_GUARDIAN_THREAD = None
_STOP_EVENT = threading.Event()
_STATE_LOCK = threading.RLock()
_ALERTS = deque(maxlen=MAX_ALERT_QUEUE)
_RECENT_EVENTS = deque(maxlen=MAX_RECENT_EVENTS)
_STARTED_AT = None
_WATCHED_DOWNLOADS = []
_KNOWN_DOWNLOAD_FILES = {}
_KNOWN_USB_DRIVES = set()
_DOWNLOAD_ALERT_CACHE = {}


# =========================================================
# LOCAL RISK DATA
# =========================================================

EXECUTABLE_EXTENSIONS = {
    ".exe", ".com", ".msi", ".msp", ".msix", ".appx", ".dll",
    ".sys", ".cpl",
}

SCRIPT_EXTENSIONS = {
    ".bat", ".cmd", ".ps1", ".psm1", ".vbs", ".vbe", ".js", ".jse",
    ".wsf", ".wsh", ".hta", ".scr", ".reg", ".jar", ".lnk",
}

RISKY_EXTENSIONS = EXECUTABLE_EXTENSIONS | SCRIPT_EXTENSIONS

DOCUMENT_LURE_EXTENSIONS = {
    ".pdf", ".doc", ".docx", ".docm", ".xls", ".xlsx", ".xlsm",
    ".ppt", ".pptx", ".pptm", ".jpg", ".jpeg", ".png", ".gif",
    ".txt", ".zip", ".rar", ".7z",
}

MACRO_DOCUMENT_EXTENSIONS = {".docm", ".xlsm", ".pptm"}
ARCHIVE_EXTENSIONS = {".zip"}

SHORTENER_DOMAINS = {
    "bit.ly", "tinyurl.com", "t.co", "goo.gl", "is.gd", "cutt.ly",
    "rb.gy", "shorturl.at", "tiny.cc", "rebrand.ly", "buff.ly", "ow.ly",
    "short.io", "s.id", "lnkd.in",
}

SUSPICIOUS_URL_WORDS = {
    "login", "verify", "verification", "account", "password", "passwd",
    "otp", "wallet", "bank", "secure", "security", "update", "unlock",
    "signin", "sign-in", "gift", "reward", "prize", "invoice", "payment",
    "kyc", "suspend", "suspended", "confirm",
}

SUSPICIOUS_FILE_WORDS = {
    "crack", "keygen", "activator", "patch", "hack", "invoice", "payment",
    "urgent", "password", "otp", "verify", "verification", "update",
    "unlock", "free", "prize",
}

# Brand words only contribute risk when they appear on a host that is not the
# brand's known official domain. This avoids penalizing normal official URLs.
BRAND_OFFICIAL_DOMAINS = {
    "microsoft": {"microsoft.com", "live.com", "office.com", "microsoftonline.com"},
    "google": {"google.com", "google.co.in", "gmail.com", "youtube.com"},
    "apple": {"apple.com", "icloud.com"},
    "paypal": {"paypal.com"},
    "amazon": {"amazon.com", "amazon.in", "amazonaws.com"},
    "instagram": {"instagram.com"},
    "facebook": {"facebook.com", "fb.com"},
    "whatsapp": {"whatsapp.com"},
    "github": {"github.com", "githubusercontent.com"},
    "dropbox": {"dropbox.com"},
    "netflix": {"netflix.com"},
    "sbi": {"sbi.co.in", "onlinesbi.sbi", "bank.sbi"},
    "hdfc": {"hdfcbank.com"},
    "icici": {"icicibank.com"},
    "axis": {"axisbank.com"},
}

# Weighted, static indicators. No command here is ever executed.
SCRIPT_RULES = [
    (re.compile(r"(?i)(?<![A-Za-z0-9_])(?:-enc|-encodedcommand)(?![A-Za-z0-9_])"), 35, "encoded PowerShell command"),
    (re.compile(r"(?i)frombase64string\s*\("), 30, "Base64 decoding often used for obfuscation"),
    (re.compile(r"(?i)\b(?:invoke-expression|iex)\b"), 25, "dynamic command execution"),
    (re.compile(r"(?i)\b(?:downloadstring|downloadfile|invoke-webrequest|iwr|wget|curl)\b"), 20, "downloads content from the network"),
    (re.compile(r"(?i)\bstart-bitstransfer\b|\bbitsadmin\b"), 25, "BITS network transfer command"),
    (re.compile(r"(?i)\bcertutil\b[^\r\n]{0,100}(?:-urlcache|-decode)"), 30, "certutil download or decode behavior"),
    (re.compile(r"(?i)\bmshta\b|\bregsvr32\b[^\r\n]{0,80}/i:|\brundll32\b[^\r\n]{0,100}javascript:"), 35, "living-off-the-land execution pattern"),
    (re.compile(r"(?i)\b(?:set-mppreference|add-mppreference)\b[^\r\n]{0,120}(?:exclusion|disable)"), 45, "security-tool configuration tampering"),
    (re.compile(r"(?i)\bvssadmin\b[^\r\n]{0,100}delete\s+shadows"), 45, "shadow-copy deletion command"),
    (re.compile(r"(?i)\bbcdedit\b[^\r\n]{0,120}(?:recoveryenabled\s+no|bootstatuspolicy\s+ignoreallfailures)"), 40, "recovery configuration tampering"),
    (re.compile(r"(?i)\bschtasks\b[^\r\n]{0,120}/create\b"), 20, "scheduled-task persistence command"),
    (re.compile(r"(?i)\b(?:wscript|cscript)\b[^\r\n]{0,100}\.(?:vbs|js|jse|wsf)\b"), 15, "script-host execution"),
]


# =========================================================
# RISK HELPERS
# =========================================================

def _clamp_score(score):
    try:
        return max(0, min(int(round(score)), 100))
    except Exception:
        return 0


def _risk_from_score(score):
    score = _clamp_score(score)
    if score >= 70:
        return "HIGH"
    if score >= 30:
        return "MEDIUM"
    return "LOW"


def _severity_rank(severity):
    return {
        "HIGH": 4,
        "MEDIUM": 3,
        "WARNING": 3,  # compatibility with Phase 3A logs
        "LOW": 2,
        "INFO": 1,
    }.get(str(severity).upper(), 0)


# =========================================================
# EVENT LOGGING
# =========================================================

def _utc_now_iso():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _write_event(event):
    try:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        with SECURITY_LOG.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    except Exception:
        logger.exception("Security Guardian could not write event log")


def _record_event(kind, severity, message, details=None, alert=False):
    event = {
        "timestamp": _utc_now_iso(),
        "kind": str(kind),
        "severity": str(severity).upper(),
        "message": str(message),
        "details": details or {},
    }

    with _STATE_LOCK:
        _RECENT_EVENTS.append(event)
        if alert:
            _ALERTS.append(event)

    _write_event(event)

    log_method = (
        logger.warning
        if event["severity"] in {"HIGH", "MEDIUM", "WARNING"}
        else logger.info
    )
    log_method(
        "Security event | kind=%s severity=%s message=%s",
        event["kind"],
        event["severity"],
        event["message"],
    )
    return event


def pop_security_alerts(limit=2):
    try:
        limit = max(1, min(int(limit), 5))
    except Exception:
        limit = 2

    alerts = []
    with _STATE_LOCK:
        while _ALERTS and len(alerts) < limit:
            alerts.append(_ALERTS.popleft())
    return alerts


def _read_event_tail(limit=60):
    events = []
    if not SECURITY_LOG.exists():
        return events
    try:
        with SECURITY_LOG.open("r", encoding="utf-8", errors="ignore") as handle:
            lines = deque(handle, maxlen=max(1, int(limit)))
        for line in lines:
            try:
                events.append(json.loads(line))
            except Exception:
                continue
    except Exception:
        logger.exception("Could not read Security Guardian event log")
    return events


# =========================================================
# WINDOWS KNOWN FOLDER RESOLUTION
# =========================================================

def _expand_windows_path(value):
    if not value:
        return None
    expanded = os.path.expandvars(str(value).strip())
    try:
        return str(Path(expanded).expanduser().resolve())
    except Exception:
        return os.path.abspath(os.path.expanduser(expanded))


def _registry_downloads_folder():
    if os.name != "nt":
        return None
    try:
        import winreg

        key_path = r"Software\Microsoft\Windows\CurrentVersion\Explorer\User Shell Folders"
        value_names = [
            "{374DE290-123F-4565-9164-39C4925E467B}",
            "Downloads",
        ]
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
            for value_name in value_names:
                try:
                    value, _ = winreg.QueryValueEx(key, value_name)
                    resolved = _expand_windows_path(value)
                    if resolved and Path(resolved).is_dir():
                        return resolved
                except OSError:
                    continue
    except Exception:
        logger.debug("Could not resolve Downloads from registry", exc_info=True)
    return None


def _downloads_folders():
    candidates = []
    registry_path = _registry_downloads_folder()
    if registry_path:
        candidates.append(registry_path)

    home = Path.home()
    candidates.append(str(home / "Downloads"))

    onedrive = os.environ.get("OneDrive") or os.environ.get("OneDriveConsumer")
    if onedrive:
        candidates.append(str(Path(onedrive) / "Downloads"))

    unique = []
    seen = set()
    for candidate in candidates:
        try:
            path = str(Path(candidate).expanduser().resolve())
        except Exception:
            path = os.path.abspath(os.path.expanduser(candidate))
        key = os.path.normcase(path)
        if key in seen or not os.path.isdir(path):
            continue
        seen.add(key)
        unique.append(path)
    return unique


# =========================================================
# HASH / SIGNATURE / FILE HEURISTICS
# =========================================================

def _sha256_file(path):
    file_path = Path(path)
    try:
        size = file_path.stat().st_size
    except OSError:
        return None, "unavailable"

    if size > MAX_HASH_BYTES:
        return None, "skipped_large_file"

    digest = hashlib.sha256()
    try:
        with file_path.open("rb") as handle:
            while True:
                chunk = handle.read(1024 * 1024)
                if not chunk:
                    break
                digest.update(chunk)
        return digest.hexdigest(), "ok"
    except (OSError, PermissionError):
        return None, "unreadable"


def _zone_identifier(path):
    """Read Windows Mark-of-the-Web when present; fail quietly elsewhere."""
    if os.name != "nt":
        return None

    ads_path = str(path) + ":Zone.Identifier"
    try:
        with open(ads_path, "r", encoding="utf-8", errors="ignore") as handle:
            data = handle.read(4096)
    except (OSError, PermissionError):
        return None

    zone_match = re.search(r"(?im)^ZoneId\s*=\s*(\d+)", data)
    host_match = re.search(r"(?im)^HostUrl\s*=\s*(.+)$", data)
    ref_match = re.search(r"(?im)^ReferrerUrl\s*=\s*(.+)$", data)

    result = {}
    if zone_match:
        result["zone_id"] = int(zone_match.group(1))
    if host_match:
        result["host_url"] = host_match.group(1).strip()
    if ref_match:
        result["referrer_url"] = ref_match.group(1).strip()
    return result or None


def _authenticode_status(path):
    """Best-effort Windows signature status for executable/script files."""
    if os.name != "nt":
        return None

    env = os.environ.copy()
    env["JARVIS_SCAN_FILE"] = str(path)
    script = (
        "$s=Get-AuthenticodeSignature -LiteralPath $env:JARVIS_SCAN_FILE; "
        "$o=[PSCustomObject]@{Status=[string]$s.Status; "
        "Signer=if($s.SignerCertificate){$s.SignerCertificate.Subject}else{''}}; "
        "$o|ConvertTo-Json -Compress"
    )

    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            capture_output=True,
            text=True,
            timeout=6,
            env=env,
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        parsed = json.loads(result.stdout.strip().splitlines()[-1])
        return {
            "status": str(parsed.get("Status", "Unknown")),
            "signer": str(parsed.get("Signer", "")),
        }
    except Exception:
        logger.debug("Authenticode check failed for %s", path, exc_info=True)
        return None


def _double_extension_risk(filename):
    lowered = filename.lower().rstrip(" .")
    suffixes = Path(lowered).suffixes
    if len(suffixes) < 2:
        return False
    return suffixes[-1] in RISKY_EXTENSIONS and suffixes[-2] in DOCUMENT_LURE_EXTENSIONS


def _detect_magic_type(path):
    """Small bounded header check; returns a generic file family or None."""
    try:
        with open(path, "rb") as handle:
            header = handle.read(16)
    except (OSError, PermissionError):
        return None

    if header.startswith(b"MZ"):
        return "PE"
    if header.startswith(b"%PDF-"):
        return "PDF"
    if header.startswith(b"\x89PNG\r\n\x1a\n"):
        return "PNG"
    if header.startswith(b"\xff\xd8\xff"):
        return "JPEG"
    if header.startswith((b"GIF87a", b"GIF89a")):
        return "GIF"
    if header.startswith((b"PK\x03\x04", b"PK\x05\x06", b"PK\x07\x08")):
        return "ZIP"
    if header.startswith(b"Rar!\x1a\x07"):
        return "RAR"
    if header.startswith(b"7z\xbc\xaf\x27\x1c"):
        return "7Z"
    if header.startswith(b"\x1f\x8b"):
        return "GZIP"
    if header.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return "OLE"
    return None


def _extension_magic_findings(path, extension, actual_type):
    if not actual_type:
        return 0, []

    score = 0
    reasons = []

    pe_expected = {".exe", ".dll", ".sys", ".cpl", ".scr"}
    zip_expected = {".zip", ".docx", ".xlsx", ".pptx", ".docm", ".xlsm", ".pptm", ".jar", ".msix", ".appx"}
    expected = {
        ".pdf": {"PDF"},
        ".png": {"PNG"},
        ".jpg": {"JPEG"},
        ".jpeg": {"JPEG"},
        ".gif": {"GIF"},
        ".rar": {"RAR"},
        ".7z": {"7Z"},
        ".doc": {"OLE"},
        ".xls": {"OLE"},
        ".ppt": {"OLE"},
    }
    if extension in pe_expected:
        expected[extension] = {"PE"}
    if extension in zip_expected:
        expected[extension] = {"ZIP"}

    if actual_type == "PE" and extension not in pe_expected:
        score += 70
        reasons.append("file content is a Windows executable but the visible extension is different")
        return score, reasons

    allowed = expected.get(extension)
    if allowed and actual_type not in allowed:
        score += 45
        reasons.append(
            f"file header looks like {actual_type} content but the extension is {extension or 'missing'}"
        )
    return score, reasons


def _read_text_sample(path, max_bytes=MAX_SCRIPT_SCAN_BYTES):
    try:
        with open(path, "rb") as handle:
            raw = handle.read(max_bytes)
    except (OSError, PermissionError):
        return None

    if not raw:
        return ""

    # Only treat as UTF-16 when a BOM is present; otherwise permissive UTF-8.
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = raw.decode("utf-16")
            if text:
                return text
        except UnicodeError:
            pass
    return raw.decode("utf-8-sig", errors="ignore")


def _script_content_findings(path, extension):
    if extension not in SCRIPT_EXTENSIONS - {".lnk", ".jar", ".scr"}:
        return 0, []

    text = _read_text_sample(path)
    if text is None:
        return 0, []

    score = 0
    reasons = []
    seen_labels = set()
    for pattern, weight, label in SCRIPT_RULES:
        if pattern.search(text):
            score += weight
            if label not in seen_labels:
                seen_labels.add(label)
                reasons.append(label)

    # Dense escape/concatenation patterns can be an obfuscation hint, but this
    # is deliberately low weight to reduce false positives in legitimate code.
    if len(text) >= 500:
        symbol_density = sum(text.count(ch) for ch in ("^", "`", "+", "\\x"))
        if symbol_density >= 80:
            score += 10
            reasons.append("script contains unusually dense obfuscation-like syntax")

    return min(score, 75), reasons


def _archive_name_findings(path, extension):
    if extension != ".zip":
        return 0, []
    try:
        if Path(path).stat().st_size > MAX_ARCHIVE_SCAN_BYTES:
            return 0, []
    except OSError:
        return 0, []

    try:
        with zipfile.ZipFile(path, "r") as archive:
            names = archive.namelist()[:MAX_ARCHIVE_MEMBERS]
    except Exception:
        return 0, []

    risky_members = []
    disguised_members = []
    for raw_name in names:
        member = Path(raw_name.replace("\\", "/")).name
        if not member:
            continue
        ext = Path(member).suffix.lower()
        if _double_extension_risk(member):
            disguised_members.append(member)
        elif ext in RISKY_EXTENSIONS:
            risky_members.append(member)

    score = 0
    reasons = []
    if disguised_members:
        score += 45
        reasons.append("ZIP contains a double-extension executable or script")
    elif risky_members:
        score += 20
        reasons.append("ZIP contains executable or script files")
    return score, reasons


def inspect_file(path, include_signature=True):
    file_path = Path(path)
    if not file_path.exists():
        return {"ok": False, "risk": "UNKNOWN", "message": "That file no longer exists."}
    if not file_path.is_file():
        return {
            "ok": False,
            "risk": "UNKNOWN",
            "message": "Security scan currently accepts one file, not a folder.",
        }

    name = file_path.name
    extension = file_path.suffix.lower()
    reasons = []
    score = 0

    if extension in EXECUTABLE_EXTENSIONS:
        score += 35
        reasons.append(f"executable file type {extension}")
    elif extension in SCRIPT_EXTENSIONS:
        score += 35
        reasons.append(f"script or shortcut file type {extension}")

    if extension in MACRO_DOCUMENT_EXTENSIONS:
        score += 10
        reasons.append("macro-enabled Office document type")

    if _double_extension_risk(name):
        score += 50
        reasons.append("double extension can disguise the real file type")

    if "\u202e" in name:
        score += 70
        reasons.append("filename contains a right-to-left override character")

    lower_name = name.lower()
    lure_words = sorted(word for word in SUSPICIOUS_FILE_WORDS if word in lower_name)
    if lure_words and extension in RISKY_EXTENSIONS:
        score += 15
        reasons.append("risky filename wording: " + ", ".join(lure_words[:3]))

    motw = _zone_identifier(file_path)
    if motw and motw.get("zone_id") in {3, 4}:
        score += 10
        reasons.append("Windows marks the file as downloaded from the Internet")

    actual_type = _detect_magic_type(file_path)
    magic_score, magic_reasons = _extension_magic_findings(
        file_path, extension, actual_type
    )
    score += magic_score
    reasons.extend(magic_reasons)

    script_score, script_reasons = _script_content_findings(file_path, extension)
    score += script_score
    reasons.extend(script_reasons)

    archive_score, archive_reasons = _archive_name_findings(file_path, extension)
    score += archive_score
    reasons.extend(archive_reasons)

    signature = None
    if include_signature and extension in (EXECUTABLE_EXTENSIONS | {".ps1", ".psm1"}):
        signature = _authenticode_status(file_path)
        if signature:
            status = signature.get("status", "Unknown").lower()
            if status == "valid":
                score -= 10
            elif status in {"notsigned", "hashmismatch", "nottrusted", "unknownerror"}:
                score += 25
                reasons.append("digital signature is missing or not valid")

    score = _clamp_score(score)
    risk = _risk_from_score(score)
    sha256, hash_status = _sha256_file(file_path)

    # Keep reasons deterministic and non-duplicated.
    unique_reasons = []
    for reason in reasons:
        if reason not in unique_reasons:
            unique_reasons.append(reason)

    return {
        "ok": True,
        "risk": risk,
        "risk_score": score,
        "path": str(file_path),
        "name": name,
        "extension": extension or "none",
        "detected_type": actual_type,
        "reasons": unique_reasons,
        "sha256": sha256,
        "hash_status": hash_status,
        "motw": motw,
        "signature": signature,
    }


def describe_file_scan(path):
    result = inspect_file(path, include_signature=True)
    if not result.get("ok"):
        return result.get("message", "I could not inspect that file.")

    risk = result["risk"]
    score = result.get("risk_score", 0)
    name = result["name"]
    reasons = result.get("reasons") or []
    sha256 = result.get("sha256")
    signature = result.get("signature") or {}

    if risk == "LOW":
        first = f"Deep local security check for {name}: low heuristic risk, score {score} out of 100."
    else:
        first = f"Security warning for {name}: {risk.lower()} risk, score {score} out of 100."

    reason_text = (
        " Reasons: " + "; ".join(reasons[:5]) + "."
        if reasons
        else " No obvious static warning signs were found."
    )

    signature_text = ""
    if signature:
        status = signature.get("status", "Unknown")
        if str(status).lower() == "valid":
            signer = signature.get("signer", "").strip()
            signer = signer[:120]
            signature_text = f" Authenticode signature is valid{f' ({signer})' if signer else ''}."
        else:
            signature_text = f" Authenticode status: {status}."

    if sha256:
        hash_text = f" SHA-256: {sha256}."
    elif result.get("hash_status") == "skipped_large_file":
        hash_text = " SHA-256 was skipped because the file is larger than the safety limit."
    else:
        hash_text = " SHA-256 could not be read."

    return (
        first
        + reason_text
        + signature_text
        + hash_text
        + " Static analysis cannot prove that a file is safe or malicious. I did not run it."
    )


# =========================================================
# URL / PHISHING HEURISTICS
# =========================================================

def _normalize_url(raw_url):
    text = str(raw_url or "").strip().strip("<>()[]{}\"'")
    text = text.rstrip(".,;!?")
    if not text:
        return None
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", text):
        text = "https://" + text
    return text


def _host_matches_official(host, domains):
    for domain in domains:
        if host == domain or host.endswith("." + domain):
            return True
    return False


def _brand_impersonation_findings(host):
    lowered = host.lower()
    compact = re.sub(r"[^a-z0-9]", "", lowered)
    tokens = [part for part in re.split(r"[^a-z0-9]+", lowered) if part]
    findings = []
    for brand, official_domains in BRAND_OFFICIAL_DOMAINS.items():
        if _host_matches_official(host, official_domains):
            continue

        # Longer brand names are distinctive enough for compact matching.
        # Short names (SBI/HDFC/ICICI/Axis) require a hostname token match to
        # avoid noisy substring false positives.
        if len(brand) >= 6:
            present = brand in compact
        else:
            present = brand in tokens

        if present:
            findings.append(brand)
    return findings


def inspect_url(raw_url):
    normalized = _normalize_url(raw_url)
    if not normalized:
        return {"ok": False, "risk": "UNKNOWN", "message": "Tell me the link you want me to check."}

    try:
        parsed = urlsplit(normalized)
    except Exception:
        return {"ok": False, "risk": "UNKNOWN", "message": "I could not parse that link."}

    host = (parsed.hostname or "").lower().strip(".")
    if not host:
        return {"ok": False, "risk": "UNKNOWN", "message": "That does not look like a complete web link."}

    reasons = []
    score = 0
    scheme = parsed.scheme.lower()

    if scheme not in {"http", "https"}:
        score += 70
        reasons.append(f"unusual URL scheme {scheme}")
    elif scheme == "http":
        score += 10
        reasons.append("connection is plain HTTP, not HTTPS")

    if host in SHORTENER_DOMAINS or any(host.endswith("." + d) for d in SHORTENER_DOMAINS):
        score += 45
        reasons.append("shortened URL hides the final destination")

    try:
        ipaddress.ip_address(host.strip("[]"))
        score += 45
        reasons.append("link uses a raw IP address instead of a normal domain")
    except ValueError:
        pass

    if "xn--" in host:
        score += 40
        reasons.append("domain uses Punycode and may visually imitate another name")

    if parsed.username or parsed.password or "@" in parsed.netloc:
        score += 50
        reasons.append("URL contains user-info or an @ sign that can obscure the real host")

    brand_hits = _brand_impersonation_findings(host)
    if brand_hits:
        score += 60
        reasons.append("brand name appears on a non-official domain: " + ", ".join(brand_hits[:2]))

    decoded_path = unquote(parsed.path + "?" + parsed.query).lower()
    keyword_hits = sorted(
        word for word in SUSPICIOUS_URL_WORDS
        if word in decoded_path or word in host
    )
    if keyword_hits:
        score += 15
        reasons.append("credential or urgency wording: " + ", ".join(keyword_hits[:4]))

    if re.search(r"(?i)https?://", unquote(parsed.query or "")):
        score += 20
        reasons.append("query contains another embedded web address")

    if host.count(".") >= 4:
        score += 20
        reasons.append("domain has an unusually deep subdomain chain")

    if host.count("-") >= 4:
        score += 10
        reasons.append("domain contains many hyphens")

    if len(normalized) > 180:
        score += 10
        reasons.append("URL is unusually long")

    if normalized.count("%") >= 5:
        score += 10
        reasons.append("URL contains heavy percent-encoding")

    try:
        port = parsed.port
    except ValueError:
        port = None
        score += 20
        reasons.append("URL contains an invalid port")
    if port and port not in {80, 443}:
        score += 10
        reasons.append(f"URL uses non-standard port {port}")

    score = _clamp_score(score)
    risk = _risk_from_score(score)
    return {
        "ok": True,
        "risk": risk,
        "risk_score": score,
        "url": normalized,
        "host": host,
        "reasons": reasons,
    }


def describe_url_scan(raw_url):
    result = inspect_url(raw_url)
    if not result.get("ok"):
        return result.get("message", "I could not inspect that link.")

    risk = result["risk"]
    score = result.get("risk_score", 0)
    host = result["host"]
    reasons = result.get("reasons") or []

    if risk == "LOW":
        return (
            f"Local phishing check for {host}: low heuristic risk, score {score} out of 100. "
            "No obvious phishing indicators were found. I did not open the link. "
            "This does not prove the site is safe."
        )

    return (
        f"Security warning for {host}: {risk.lower()} phishing risk, score {score} out of 100. "
        f"Reasons: {'; '.join(reasons[:5])}. "
        "I did not open the link."
    )


# =========================================================
# DOWNLOAD WATCHER
# =========================================================

def _snapshot_downloads(folders):
    snapshot = {}
    for folder in folders:
        try:
            for entry in os.scandir(folder):
                if not entry.is_file(follow_symlinks=False):
                    continue
                try:
                    stat = entry.stat(follow_symlinks=False)
                    snapshot[os.path.normcase(entry.path)] = (stat.st_size, stat.st_mtime_ns)
                except OSError:
                    continue
        except (OSError, PermissionError):
            logger.debug("Could not snapshot Downloads folder %s", folder, exc_info=True)
    return snapshot


def _download_alert_should_emit(path, risk):
    now = time.monotonic()
    key = os.path.normcase(str(path))
    new_rank = _severity_rank(risk)
    with _STATE_LOCK:
        previous = _DOWNLOAD_ALERT_CACHE.get(key)
        if previous:
            previous_time, previous_risk = previous
            if (
                now - previous_time < DOWNLOAD_ALERT_DEDUPE_SECONDS
                and new_rank <= _severity_rank(previous_risk)
            ):
                return False
        _DOWNLOAD_ALERT_CACHE[key] = (now, risk)

        stale_before = now - (DOWNLOAD_ALERT_DEDUPE_SECONDS * 3)
        stale_keys = [k for k, (ts, _) in _DOWNLOAD_ALERT_CACHE.items() if ts < stale_before]
        for stale_key in stale_keys:
            _DOWNLOAD_ALERT_CACHE.pop(stale_key, None)
    return True


def _handle_new_download(path):
    file_path = Path(path)
    extension = file_path.suffix.lower()

    if extension in {".crdownload", ".part", ".partial", ".tmp", ".download"}:
        return

    # Phase 3B additionally inspects ZIPs and macro-enabled Office files.
    worth_inspecting = (
        extension in RISKY_EXTENSIONS
        or extension in MACRO_DOCUMENT_EXTENSIONS
        or extension in ARCHIVE_EXTENSIONS
        or _double_extension_risk(file_path.name)
    )
    if not worth_inspecting:
        return

    time.sleep(0.35)
    result = inspect_file(file_path, include_signature=True)
    if not result.get("ok"):
        return

    risk = result.get("risk", "LOW")
    score = result.get("risk_score", 0)

    # Stay quiet for ordinary low-risk ZIP/macro files. Executable/script
    # downloads are still surfaced even when signed, because execution risk
    # itself is meaningful context for the owner.
    if risk == "LOW" and extension not in RISKY_EXTENSIONS:
        return
    if risk == "LOW" and extension in RISKY_EXTENSIONS:
        risk = "MEDIUM"
        score = max(score, 30)

    if not _download_alert_should_emit(file_path, risk):
        return

    reasons = result.get("reasons") or ["risky executable or script file type"]
    message = (
        f"New risky file detected in Downloads: {file_path.name}. "
        f"Risk {risk.lower()}, score {score} out of 100. "
        f"{'; '.join(reasons[:3])}. I did not run it."
    )

    _record_event(
        "download_file",
        risk,
        message,
        {
            "path": str(file_path),
            "risk_score": score,
            "sha256": result.get("sha256"),
            "extension": result.get("extension"),
            "detected_type": result.get("detected_type"),
            "signature": result.get("signature"),
        },
        alert=True,
    )


def _poll_downloads():
    global _KNOWN_DOWNLOAD_FILES

    with _STATE_LOCK:
        folders = list(_WATCHED_DOWNLOADS)
        previous = dict(_KNOWN_DOWNLOAD_FILES)

    current = _snapshot_downloads(folders)
    changed_paths = []
    for key, state in current.items():
        if key not in previous or previous.get(key) != state:
            changed_paths.append(key)

    with _STATE_LOCK:
        _KNOWN_DOWNLOAD_FILES = current

    for path in changed_paths:
        try:
            _handle_new_download(path)
        except Exception:
            import logging
            logging.getLogger(__name__).exception("Security Guardian failed while scanning download: %s", path)


# =========================================================
# USB / REMOVABLE DRIVE WATCHER
# =========================================================

def _removable_drives():
    if os.name != "nt":
        return set()

    drives = set()
    try:
        get_drive_type = ctypes.windll.kernel32.GetDriveTypeW
        DRIVE_REMOVABLE = 2
        for letter in "DEFGHIJKLMNOPQRSTUVWXYZ":
            root = f"{letter}:\\"
            try:
                if os.path.exists(root) and get_drive_type(root) == DRIVE_REMOVABLE:
                    drives.add(root)
            except Exception:
                continue
    except Exception:
        logger.debug("USB drive enumeration failed", exc_info=True)
    return drives


def _poll_usb():
    global _KNOWN_USB_DRIVES

    current = _removable_drives()
    with _STATE_LOCK:
        previous = set(_KNOWN_USB_DRIVES)
        _KNOWN_USB_DRIVES = set(current)

    inserted = sorted(current - previous)
    removed = sorted(previous - current)

    for drive in inserted:
        _record_event(
            "usb_inserted",
            "INFO",
            f"Removable USB drive detected at {drive}",
            {"drive": drive},
            alert=True,
        )

    for drive in removed:
        _record_event(
            "usb_removed",
            "INFO",
            f"Removable USB drive removed from {drive}",
            {"drive": drive},
            alert=False,
        )


# =========================================================
# BACKGROUND WORKER / PUBLIC API
# =========================================================

def _guardian_worker():
    logger.info("Security Guardian worker started")
    while not _STOP_EVENT.wait(POLL_SECONDS):
        try:
            _poll_downloads()
        except Exception:
            logger.exception("Security Guardian Downloads poll failed")

        try:
            _poll_usb()
        except Exception:
            logger.exception("Security Guardian USB poll failed")

    logger.info("Security Guardian worker stopped")


def start_security_guardian():
    global _GUARDIAN_THREAD, _STARTED_AT, _WATCHED_DOWNLOADS
    global _KNOWN_DOWNLOAD_FILES, _KNOWN_USB_DRIVES

    with _STATE_LOCK:
        if _GUARDIAN_THREAD is not None and _GUARDIAN_THREAD.is_alive():
            return "Security Guardian is already running."

        _STOP_EVENT.clear()
        _WATCHED_DOWNLOADS = _downloads_folders()
        _KNOWN_DOWNLOAD_FILES = _snapshot_downloads(_WATCHED_DOWNLOADS)
        _KNOWN_USB_DRIVES = _removable_drives()
        _STARTED_AT = time.time()

        _GUARDIAN_THREAD = threading.Thread(
            target=_guardian_worker,
            name="JarvisSecurityGuardian",
            daemon=True,
        )
        _GUARDIAN_THREAD.start()

    _record_event(
        "guardian_started",
        "INFO",
        "Security Guardian Phase 3B started.",
        {"downloads": list(_WATCHED_DOWNLOADS)},
        alert=False,
    )
    return "Security Guardian Phase 3B is active."


def stop_security_guardian():
    global _GUARDIAN_THREAD, _STARTED_AT

    with _STATE_LOCK:
        thread = _GUARDIAN_THREAD
        if thread is None or not thread.is_alive():
            _GUARDIAN_THREAD = None
            _STARTED_AT = None
            return "Security Guardian is already stopped."
        _STOP_EVENT.set()

    thread.join(timeout=4.0)
    if thread.is_alive():
        return "Security Guardian stop requested. It is finishing the current safe scan."

    with _STATE_LOCK:
        _GUARDIAN_THREAD = None
        _STARTED_AT = None

    _record_event("guardian_stopped", "INFO", "Security Guardian stopped.", alert=False)
    return "Security Guardian stopped."


def security_guardian_status():
    with _STATE_LOCK:
        running = bool(_GUARDIAN_THREAD is not None and _GUARDIAN_THREAD.is_alive())
        downloads = list(_WATCHED_DOWNLOADS)
        usb = sorted(_KNOWN_USB_DRIVES)
        queued = len(_ALERTS)

    state = "active" if running else "stopped"
    watched = len(downloads)
    usb_count = len(usb)
    return (
        f"Security Guardian Phase 3B is {state}. "
        f"Watching {watched} Downloads location{'s' if watched != 1 else ''}; "
        f"{usb_count} removable drive{'s' if usb_count != 1 else ''} currently detected; "
        f"{queued} pending alert{'s' if queued != 1 else ''}."
    )


def list_security_events(limit=5):
    try:
        limit = max(1, min(int(limit), 10))
    except Exception:
        limit = 5

    with _STATE_LOCK:
        events = list(_RECENT_EVENTS)[-limit:]

    if not events:
        events = _read_event_tail(limit)

    if not events:
        return "No Security Guardian events are recorded yet."

    rendered = [f"Recent security events: {len(events)} result{'s' if len(events) != 1 else ''}:"]
    for index, event in enumerate(reversed(events), start=1):
        severity = str(event.get("severity", "INFO")).upper()
        message = str(event.get("message", "Security event"))
        rendered.append(f"{index}. {severity} — {message}")
    return "\n".join(rendered)


def list_security_alerts(limit=5):
    """Show recent threat alerts, prioritizing HIGH before MEDIUM."""
    try:
        limit = max(1, min(int(limit), 10))
    except Exception:
        limit = 5

    events = _read_event_tail(80)
    if not events:
        with _STATE_LOCK:
            events = list(_RECENT_EVENTS)

    threat_events = [
        event for event in events
        if str(event.get("severity", "INFO")).upper() in {"HIGH", "MEDIUM", "WARNING"}
    ]
    if not threat_events:
        return "No medium or high Security Guardian alerts are recorded."

    # Priority first, then newest timestamp first. Stable and deterministic.
    threat_events.sort(
        key=lambda event: (
            _severity_rank(event.get("severity")),
            str(event.get("timestamp", "")),
        ),
        reverse=True,
    )
    threat_events = threat_events[:limit]

    rendered = [f"Security alerts: {len(threat_events)} result{'s' if len(threat_events) != 1 else ''}:"]
    for index, event in enumerate(threat_events, start=1):
        severity = str(event.get("severity", "INFO")).upper()
        if severity == "WARNING":
            severity = "MEDIUM"
        message = str(event.get("message", "Security event"))
        rendered.append(f"{index}. {severity} — {message}")
    return "\n".join(rendered)
