from __future__ import annotations

import base64
import io
import json
import os
import re
import shutil
import subprocess
import time
import urllib.request
from pathlib import Path

# ---------------------------------------------------------------------------
# Privacy: never upload a screenshot / clipboard that may hold secrets.
# Edit these lists freely.
# ---------------------------------------------------------------------------
_SENSITIVE_TITLE = re.compile(
    r"(password|passwd|log ?in|sign ?in|bank|netbanking|upi|paytm|phonepe|gpay|google pay|wallet|"
    r"\botp\b|credit card|debit card|cvv|incognito|private browsing|inprivate|keepass|bitwarden|"
    r"1password|lastpass|authenticator|aadhaar|aadhar|pan card|payment|checkout|whatsapp|telegram)",
    re.I,
)
_SECRET_WORDS = re.compile(r"(password|passwd|api[_ -]?key|secret|token|\botp\b|cvv|private key|BEGIN [A-Z ]*KEY)", re.I)
_TERMINAL_TITLE = re.compile(r"(powershell|command prompt|cmd\.exe|windows terminal|python|jarvis)", re.I)


def _load_groq_key() -> str:
    from ..llm_client import get_groq_api_key
    return get_groq_api_key()


def _get_active_window_title() -> str:
    try:
        import ctypes
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        length = user32.GetWindowTextLengthW(hwnd)
        if length > 0:
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            return buf.value
    except Exception:
        pass
    return "Unknown Window"


def _capture_screen_base64(max_dim: int = 1280) -> str:
    from PIL import ImageGrab, Image
    img = ImageGrab.grab()
    w, h = img.size
    if max(w, h) > max_dim:
        scale = max_dim / float(max(w, h))
        img = img.resize((int(w * scale), int(h * scale)), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, format="JPEG", quality=78)
    return base64.b64encode(buf.getvalue()).decode("ascii")


# ---------------------------------------------------------------------------
# Screen understanding (cloud). Caller must have asked the user first.
# ---------------------------------------------------------------------------
def analyze_screen(question: str = "Describe what is currently on my screen and help with any visible issue.") -> str:
    win_title = _get_active_window_title()
    if _SENSITIVE_TITLE.search(win_title):
        return "Safety: is window me private cheez (login/bank/password/chat) lag rahi hai, screenshot cloud pe nahi bhejunga."
    try:
        from ..security_guard import external_cloud_calls_allowed, is_privacy_sensitive_window
        if not external_cloud_calls_allowed():
            return "Safety: external cloud calls disabled hain, screenshot cloud pe nahi bhejunga."
        from ..explorer_context import visible_windows
        wins = visible_windows(limit=200, with_exe=True) or []
        if is_privacy_sensitive_window(wins):
            return "Safety: screen par koi private window (login/bank/password/chat) khuli hai, screenshot cloud pe nahi bhejunga."
        for w in wins:
            t = str(w.get("title") or "") if isinstance(w, dict) else str(w or "")
            if t and _SENSITIVE_TITLE.search(t):
                return "Safety: screen par koi private window (login/bank/password/chat) khuli hai, screenshot cloud pe nahi bhejunga."
    except Exception:
        return "Safety: windows verify nahi kar paya, screenshot cloud pe nahi bhejunga."
    api_key = _load_groq_key()
    if not api_key:
        return f"Abhi screen par '{win_title}' window active hai. (Groq key nahi mili, isliye screen padh nahi sakta.)"
    try:
        b64_img = _capture_screen_base64()
    except Exception as e:
        return f"Active window '{win_title}' hai, par screenshot nahi le paya: {e}"

    prompt_text = (
        f"Active Window Title: {win_title}\n"
        f"User Question: {question}\n"
        "Give a direct, concise, helpful answer in natural Hinglish or English matching the user's question. "
        "Keep it under 3 sentences so TTS can speak it clearly."
    )
    from ..config_loader import get_vision_models
    for model in get_vision_models():
        try:
            payload = {
                "model": model,
                "messages": [{"role": "user", "content": [
                    {"type": "text", "text": prompt_text},
                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
                ]}],
                "temperature": 0.2,
                "max_tokens": 1000,
            }
            req = urllib.request.Request(
                "https://api.groq.com/openai/v1/chat/completions",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json", "User-Agent": "JarvisAI/15.3"},
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                ans = json.loads(resp.read().decode("utf-8"))["choices"][0]["message"]["content"].strip()
                if ans:
                    try:
                        from .. import vision as _v
                        _v._LAST_VISION_RESULT.update({"title": win_title, "corrected_text": ans, "raw_text": ans})
                    except Exception:
                        pass
                    return ans
        except Exception:
            continue
    return f"Abhi screen par '{win_title}' window active hai (vision service jawab nahi de paayi)."


# ---------------------------------------------------------------------------
# Folder organizer: Downloads / Desktop only, skips fresh/partial files, fully undoable.
# ---------------------------------------------------------------------------
_CATEGORIES = {
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".svg", ".ico"},
    "Documents": {".pdf", ".docx", ".doc", ".txt", ".xlsx", ".xls", ".pptx", ".ppt", ".csv"},
    "Videos": {".mp4", ".mkv", ".avi", ".mov", ".webm"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".aac"},
    "Archives": {".zip", ".rar", ".7z", ".tar", ".gz"},
    "Installers": {".exe", ".msi"},
    "Code": {".py", ".js", ".ts", ".html", ".css", ".json", ".cpp", ".c", ".java"},
}
_PARTIAL_EXT = {".crdownload", ".part", ".tmp", ".download", ".opdownload", ".partial"}
_MANIFEST = ".jarvis_organize_undo.json"
_MIN_FILE_AGE_SECONDS = 600


def _resolve_organize_target(name: str):
    key = str(name or "downloads").lower()
    home = Path.home()
    if "document" in key:
        return None
    return home / ("Desktop" if "desktop" in key else "Downloads")


def organize_folder(folder_name: str = "downloads") -> str:
    target = _resolve_organize_target(folder_name)
    if target is None:
        return "Documents folder ko main organize nahi karta (safety). Downloads ya Desktop bolo."
    if not target.exists():
        return f"Folder nahi mila: {target}"

    now = time.time()
    moves = []
    for item in target.iterdir():
        try:
            if (not item.is_file() or item.name.startswith(".") or item.is_symlink()
                    or item.suffix.lower() in (".lnk", ".ini") or item.suffix.lower() in _PARTIAL_EXT
                    or now - item.stat().st_mtime < _MIN_FILE_AGE_SECONDS):
                continue
            ext = item.suffix.lower()
            for cat, exts in _CATEGORIES.items():
                if ext in exts:
                    dest_dir = target / f"Organized_{cat}"
                    dest = dest_dir / item.name
                    if dest.exists():
                        dest = dest_dir / f"{item.stem}_{int(now)}{item.suffix}"
                    dest_dir.mkdir(exist_ok=True)
                    shutil.move(str(item), str(dest))
                    moves.append({"from": str(item), "to": str(dest)})
                    break
        except Exception:
            continue

    if not moves:
        return f"{target.name} me sort karne layak nayi file nahi mili (10 min se purani files hi uthata hu)."
    try:
        (target / _MANIFEST).write_text(json.dumps(moves, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass
    return f"Done Boss! {target.name} ki {len(moves)} files organize kar di. Galti ho to 'undo organize' bolo."


def undo_last_organize(folder_name: str = "") -> str:
    key = str(folder_name or "").lower()
    candidates = [Path.home() / "Desktop"] if "desktop" in key else [Path.home() / "Downloads"] if "download" in key else [Path.home() / "Downloads", Path.home() / "Desktop"]
    for target in candidates:
        mf = target / _MANIFEST
        if not mf.exists():
            continue
        try:
            moves = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        restored = 0
        for m in moves:
            src, dst = Path(m["to"]), Path(m["from"])
            try:
                if not src.exists():
                    continue
                if dst.exists():
                    dst = dst.with_name(f"{dst.stem}_restored{dst.suffix}")
                shutil.move(str(src), str(dst))
                restored += 1
            except Exception:
                continue
        for d in target.glob("Organized_*"):
            try:
                d.rmdir()  # only removes if empty
            except OSError:
                pass
        try:
            mf.unlink()
        except Exception:
            pass
        return f"Undo ho gaya: {restored} files wapas {target.name} me rakh di."
    return "Undo ke liye koi pichla organize record nahi mila."


# ---------------------------------------------------------------------------
# Temp cleanup: only files/folders untouched for 24h; no working-set trimming.
# ---------------------------------------------------------------------------
def _tree_size(p: Path) -> int:
    try:
        if p.is_file():
            return p.stat().st_size
        return sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
    except Exception:
        return 0


def boost_system_performance(temp_dir=None, min_age_hours: float = 24.0) -> str:
    import tempfile
    base = Path(temp_dir) if temp_dir else Path(tempfile.gettempdir())
    cutoff = time.time() - min_age_hours * 3600
    removed, freed = 0, 0
    if base.exists():
        for item in base.iterdir():
            try:
                if item.name.lower().startswith(("jarvis", ".jarvis")):
                    continue
                if item.stat().st_mtime > cutoff:
                    continue
                size = _tree_size(item)
                if item.is_symlink() or item.is_file():
                    item.unlink()
                elif item.is_dir():
                    shutil.rmtree(item)
                removed += 1
                freed += size
            except Exception:
                continue  # in use / permission denied: leave it
    return f"Temp cleanup done: {removed} purane items hataye, ~{freed // (1024 * 1024)} MB disk khali hua."


# ---------------------------------------------------------------------------
# Keyboard shortcuts (FAILSAFE stays ON: mouse to a screen corner aborts pyautogui)
# ---------------------------------------------------------------------------
def trigger_app_shortcut(action: str = "") -> str:
    import pyautogui
    act = str(action or "").lower().strip()
    risky = any(k in act for k in ("close tab", "tab band", "save file", "file save", "fullscreen", "full screen"))
    if risky and _TERMINAL_TITLE.search(_get_active_window_title()):
        return "Safety: abhi terminal/Jarvis window active hai, wahan ye shortcut nahi bhejunga."

    if any(k in act for k in ("scroll down", "neeche scroll", "niche scroll")):
        pyautogui.scroll(-650); return "Scrolled down."
    if any(k in act for k in ("scroll up", "upar scroll")):
        pyautogui.scroll(650); return "Scrolled up."
    if any(k in act for k in ("new tab", "naya tab")):
        pyautogui.hotkey("ctrl", "t"); return "Opened a new tab."
    if any(k in act for k in ("close tab", "tab band", "ye tab band")):
        pyautogui.hotkey("ctrl", "w"); return "Closed active tab."
    if any(k in act for k in ("next tab", "switch tab", "agla tab")):
        pyautogui.hotkey("ctrl", "tab"); return "Switched to next tab."
    if any(k in act for k in ("previous tab", "pichla tab")):
        pyautogui.hotkey("ctrl", "shift", "tab"); return "Switched to previous tab."
    if any(k in act for k in ("fullscreen", "full screen", "bada screen")):
        pyautogui.press("f11"); return "Toggled fullscreen."
    if any(k in act for k in ("save file", "file save", "save kar")):
        pyautogui.hotkey("ctrl", "s"); return "Saved current file."
    return ""


# ---------------------------------------------------------------------------
# Clipboard
# ---------------------------------------------------------------------------
def _get_clipboard_text() -> str:
    try:
        flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-Clipboard -Raw"],
            capture_output=True, timeout=4, creationflags=flags,
        )
        txt = out.stdout.decode("utf-8", "ignore").strip()
        if txt:
            return txt
    except Exception:
        pass
    r = None
    try:
        import tkinter as tk
        r = tk.Tk()
        r.withdraw()
        return str(r.clipboard_get() or "").strip()
    except Exception:
        return ""
    finally:
        try:
            if r is not None:
                r.destroy()
        except Exception:
            pass


def _looks_secret(text: str) -> bool:
    if _SECRET_WORDS.search(text):
        return True
    s = text.strip()
    return " " not in s and "\n" not in s and len(s) >= 20 and bool(re.search(r"\d", s)) and bool(re.search(r"[A-Za-z]", s))


def process_clipboard(instruction: str = "Summarize or explain this copied text briefly.") -> str:
    clip_text = _get_clipboard_text()
    if not clip_text:
        return "Clipboard abhi khali hai, Boss. Pehle koi text copy (Ctrl+C) karo."
    if _looks_secret(clip_text):
        return "Safety: clipboard me password/token jaisa kuch lag raha hai, usse AI ko nahi bhejunga."
    try:
        from ..security_guard import external_cloud_calls_allowed, redact_sensitive_text
        _cloud_ok = bool(external_cloud_calls_allowed())
    except Exception:
        _cloud_ok = False
    if not _cloud_ok:
        return f"Cloud AI disabled hai, isliye local preview: {clip_text[:300].strip()}"
    clip_text = redact_sensitive_text(clip_text)
    prompt = (
        f"User instruction: {instruction}\n\nCopied Clipboard Content:\n{clip_text[:3500]}\n\n"
        "Give a clear, concise response in 2-3 sentences matching the user's language (Hinglish/English)."
    )
    try:
        from ..llm_client import fast_chat
        res = fast_chat(messages=[{"role": "user", "content": prompt}], options={"temperature": 0.2, "num_predict": 260})
        ans = (res.get("message") or {}).get("content", "") if isinstance(res, dict) else str(res or "")
        if ans and ans.strip():
            return ans.strip()
    except Exception:
        pass
    return f"Clipboard mein yeh text copy hai: {clip_text.replace(chr(10), ' ')[:140]}"
