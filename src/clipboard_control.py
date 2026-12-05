import ctypes
from ctypes import wintypes
import time

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)

CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002


def _apis():
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32

    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalFree.restype = wintypes.HGLOBAL
    return user32, kernel32


def _open_clipboard(retries=8):
    user32, kernel32 = _apis()
    for _ in range(retries):
        if user32.OpenClipboard(None):
            return user32, kernel32
        time.sleep(0.04)
    return None, None


def read_clipboard():
    try:
        user32, kernel32 = _open_clipboard()
        if user32 is None:
            return "I could not access the clipboard."
        try:
            handle = user32.GetClipboardData(CF_UNICODETEXT)
            if not handle:
                return "The clipboard does not contain text."
            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                return "I could not read the clipboard text."
            try:
                text = ctypes.wstring_at(pointer)
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

        text = str(text or "").strip()
        if not text:
            return "The clipboard is empty."
        if len(text) > 1200:
            text = text[:1200] + "..."
        return "Clipboard contains: " + text

    except Exception:
        logger.exception("Clipboard read failed")
        return "I could not read the clipboard."


def write_clipboard(text):
    text = str(text or "")
    if not text:
        return "Tell me what text you want copied to the clipboard."

    handle = None
    try:
        user32, kernel32 = _open_clipboard()
        if user32 is None:
            return "I could not access the clipboard."

        try:
            encoded = (text + "\0").encode("utf-16-le")
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(encoded))
            if not handle:
                return "I could not allocate clipboard memory."

            pointer = kernel32.GlobalLock(handle)
            if not pointer:
                kernel32.GlobalFree(handle)
                handle = None
                return "I could not write to the clipboard."

            try:
                ctypes.memmove(pointer, encoded, len(encoded))
            finally:
                kernel32.GlobalUnlock(handle)

            if not user32.EmptyClipboard():
                return "I could not clear the old clipboard content."
            if not user32.SetClipboardData(CF_UNICODETEXT, handle):
                return "I could not place the text on the clipboard."
            handle = None  # ownership transferred to Windows
        finally:
            user32.CloseClipboard()

        return "Copied to clipboard."

    except Exception:
        logger.exception("Clipboard write failed")
        return "I could not copy that to the clipboard."
    finally:
        if handle:
            try:
                _, kernel32 = _apis()
                kernel32.GlobalFree(handle)
            except Exception:
                pass


def clear_clipboard():
    try:
        user32, _ = _open_clipboard()
        if user32 is None:
            return "I could not access the clipboard."
        try:
            if not user32.EmptyClipboard():
                return "I could not clear the clipboard."
        finally:
            user32.CloseClipboard()
        return "Clipboard cleared."
    except Exception:
        logger.exception("Clipboard clear failed")
        return "I could not clear the clipboard."
