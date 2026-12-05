"""Security helpers for the Jarvis phone bridge.

Windows stores long-lived phone pairing secrets using DPAPI so the token is
bound to the local user profile.  Non-Windows fallback exists only so the
module can be unit-tested in CI; Jarvis itself runs on Windows.
"""

from __future__ import annotations

import base64
import ctypes
import hashlib
import hmac
import os
from ctypes import wintypes

_PREFIX_DPAPI = "dpapi:"
_PREFIX_TEST = "plain-test:"


if os.name == "nt":
    class DATA_BLOB(ctypes.Structure):
        _fields_ = [("cbData", wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_byte))]


    def _blob(data: bytes):
        buffer = ctypes.create_string_buffer(data)
        return DATA_BLOB(len(data), ctypes.cast(buffer, ctypes.POINTER(ctypes.c_byte))), buffer


def protect_secret(secret: str) -> str:
    raw = str(secret or "").encode("utf-8")
    if not raw:
        raise ValueError("secret is empty")

    if os.name != "nt":
        return _PREFIX_TEST + base64.urlsafe_b64encode(raw).decode("ascii")

    in_blob, keepalive = _blob(raw)
    out_blob = DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        "Jarvis phone pairing secret",
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptProtectData failed")
    try:
        encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
    return _PREFIX_DPAPI + base64.urlsafe_b64encode(encrypted).decode("ascii")


def unprotect_secret(value: str) -> str:
    text = str(value or "")
    if text.startswith(_PREFIX_TEST):
        if os.name == "nt":
            raise ValueError("plaintext test secrets are not permitted on Windows")
        return base64.urlsafe_b64decode(text[len(_PREFIX_TEST):].encode("ascii")).decode("utf-8")
    if not text.startswith(_PREFIX_DPAPI):
        raise ValueError("unknown protected secret format")
    if os.name != "nt":
        raise OSError("DPAPI secret can only be decrypted on Windows")

    encrypted = base64.urlsafe_b64decode(text[len(_PREFIX_DPAPI):].encode("ascii"))
    in_blob, keepalive = _blob(encrypted)
    out_blob = DATA_BLOB()
    crypt32 = ctypes.windll.crypt32
    kernel32 = ctypes.windll.kernel32
    CRYPTPROTECT_UI_FORBIDDEN = 0x1
    ok = crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("CryptUnprotectData failed")
    try:
        raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
    finally:
        kernel32.LocalFree(out_blob.pbData)
    return raw.decode("utf-8")


def hmac_for_challenge(secret: str, nonce: str, device_id: str) -> str:
    message = f"{nonce}|{device_id}".encode("utf-8")
    return hmac.new(str(secret).encode("utf-8"), message, hashlib.sha256).hexdigest()


def verify_challenge(secret: str, nonce: str, device_id: str, supplied: str) -> bool:
    expected = hmac_for_challenge(secret, nonce, device_id)
    return hmac.compare_digest(
        str(expected).encode("utf-8"),
        str(supplied or "").strip().lower().encode("utf-8", "replace"),
    )
