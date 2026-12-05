import os
import re
import time
import base64
import textwrap
import subprocess
import requests
from pathlib import Path

try:
    from .llm_client import _get_groq_key, fast_chat
except ImportError:
    from llm_client import _get_groq_key, fast_chat

VISION_ENABLED = True
_LAST_VISION_RESULT = {
    "last_pdf_path": "",
    "title": "Jarvis_Analyzed_Notes",
    "raw_text": "",
    "corrected_text": "",
    "summary": "",
}

def _find_latest_image(custom_path=None):
    if custom_path and os.path.exists(custom_path):
        return custom_path
    home = Path.home()
    search_dirs = [
        home / "Downloads",
        home / "Desktop",
        home / "Pictures",
        home / "OneDrive" / "Desktop",
        home / "OneDrive" / "Pictures",
        Path(r"E:\JarvisAI"),
    ]
    candidates = []
    for d in search_dirs:
        if d.exists():
            for ext in ("*.jpg", "*.jpeg", "*.png", "*.webp"):
                for p in d.glob(ext):
                    if p.name not in ("live_screen.jpg",):
                        candidates.append(p)
    if not candidates:
        return None
    candidates.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    return str(candidates[0])

def _windows_native_ocr(image_path):
    """100% Offline Windows 10/11 WinRT Media.Ocr Engine via PowerShell (zero extra packages needed)."""
    abs_path = os.path.abspath(image_path).replace("'", "''")
    ps_script = (
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime; "
        "$null = [Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]; "
        "$null = [Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]; "
        "$null = [Windows.Graphics.Imaging.BitmapDecoder,Windows.Foundation,ContentType=WindowsRuntime]; "
        "function Await($op, $type) { "
        "  $m = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 } | Select-Object -First 1; "
        "  $gm = $m.MakeGenericMethod($type); "
        "  $t = $gm.Invoke($null, @($op)); "
        "  return $t.GetAwaiter().GetResult() "
        "} "
        f"$file = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync('{abs_path}')) ([Windows.Storage.StorageFile]); "
        "$stream = Await ($file.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream]); "
        "$dec = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder]); "
        "$bmp = Await ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap]); "
        "$eng = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages(); "
        "$res = Await ($eng.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult]); "
        "Write-Output $res.Text"
    )
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-Command", ps_script], capture_output=True, text=True, encoding="utf-8", errors="ignore", timeout=8)
        return (r.stdout or "").strip()
    except Exception:
        return ""

def capture_camera_page():
    try:
        import cv2
        try:
            from .camera_utils import open_camera_fast
        except ImportError:
            from camera_utils import open_camera_fast
        cap = open_camera_fast(width=1280, height=720)
        if cap is None:
            return None
        frame = None
        for _ in range(8):
            ok, f = cap.read()
            if ok and f is not None:
                frame = f
        cap.release()
        if frame is not None:
            out_path = os.path.join(r"E:\JarvisAI", "captured_page.jpg")
            cv2.imwrite(out_path, frame)
            return out_path
    except Exception:
        pass
    return None

def _encode_image_b64(image_path):
    with open(image_path, "rb") as f:
        return base64.b64encode(f.read()).decode("utf-8")

def analyze_image_or_handwriting(image_path=None, from_camera=False, custom_prompt=None):
    global _LAST_VISION_RESULT
    nl = chr(10)
    if from_camera:
        image_path = capture_camera_page()
        if not image_path:
            return "I could not capture a photo from the camera."
    elif not image_path:
        image_path = _find_latest_image()
        if not image_path:
            return "No image found in your Downloads, Desktop, or Pictures folder."

    b64 = _encode_image_b64(image_path)
    key = _get_groq_key()
    prompt = custom_prompt or (
        "Analyze this image or handwritten page carefully: "
        "1. Read and transcribe the text accurately. "
        "2. Check for any spelling, grammar, math, or factual errors and fix them. "
        "3. Provide a clean, well-structured corrected version ready for PDF export."
    )

    from .config_loader import get_vision_models
    vision_models = get_vision_models()

    if key:
        for vm in vision_models:
            try:
                resp = requests.post(
                    "https://api.groq.com/openai/v1/chat/completions",
                    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
                    json={
                        "model": vm,
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prompt},
                                    {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
                                ],
                            }
                        ],
                        "temperature": 0.2,
                        "max_tokens": 800,
                    },
                    timeout=10.0,
                )
                if resp.status_code == 200:
                    reply = resp.json()["choices"][0]["message"]["content"].strip()
                    if reply:
                        _LAST_VISION_RESULT["title"] = Path(image_path).stem
                        _LAST_VISION_RESULT["corrected_text"] = reply
                        return f"Analyzed {Path(image_path).name}:{nl}{reply}{nl}{nl}(Say iska pdf bana do to export as a PDF!)"
            except Exception:
                continue

    # Fallback: Offline Windows Native OCR + Groq Fast Brain Correction!
    ocr_text = _windows_native_ocr(image_path)
    if ocr_text:
        _LAST_VISION_RESULT["raw_text"] = ocr_text
        ai_res = fast_chat(
            messages=[
                {"role": "system", "content": "You are Jarvis Document & Handwritten Note Analyzer. Correct any OCR, spelling, grammar, formula, or factual mistakes in the extracted text and format it cleanly with clear bullet points."},
                {"role": "user", "content": f"Extracted text from {Path(image_path).name}:{nl}{ocr_text}{nl}{nl}Task: {prompt}"},
            ],
            options={"temperature": 0.2, "num_predict": 1200},
        )
        reply = (ai_res.get("message", {}).get("content") or ocr_text).strip()
        _LAST_VISION_RESULT["title"] = Path(image_path).stem
        _LAST_VISION_RESULT["corrected_text"] = reply
        print(f"\n[FULL VISION ANALYSIS - {Path(image_path).name}]\n{reply}\n")
        short_lines = [ln.strip("#* -") for ln in reply.splitlines() if ln.strip() and not ln.strip().startswith("|") and not ln.strip().startswith("---")]
        spoken = " ".join(short_lines[:3])[:280]
        return f"I analyzed {Path(image_path).name}. {spoken}. Say iska pdf bana do if you want me to export the full corrected document to PDF."

    return f"Found image {Path(image_path).name}, but could not extract text from it."

def analyze_screen(question=None):
    try:
        from .explorer_context import build_screen_facts, describe_snapshot, get_explorer_snapshot
        q_raw = str(question or "").strip()
        q_lower = q_raw.lower()

        # Fast-path: If File Explorer is the active/visible subject and user asks what is on screen / in folder,
        # give exact Windows Shell facts + optional background summary without hallucinating fake folders!
        facts = build_screen_facts(max_items=35)
        snap = facts.get("explorer")

        import pyautogui
        from PIL import ImageDraw
        shot_path = os.path.join(r"E:\JarvisAI", "live_screen.jpg")
        img = pyautogui.screenshot().convert("RGB")

        # Mask out File Explorer rectangles before OCR so sidebar/wrapped filenames never contaminate OCR!
        masked_img = img.copy()
        draw = ImageDraw.Draw(masked_img)
        for rect in (facts.get("mask_rects") or []):
            try:
                l, t, r, b = rect
                draw.rectangle([max(0, l), max(0, t), r, b], fill=(0, 0, 0))
            except Exception:
                pass
        masked_img.save(shot_path, "JPEG", quality=85)

        lang_instruction = ""
        if any(w in q_lower for w in ("hindi", "hindhi", "हिंदी", "hinglish", "kya", "dikh", "chal raha")):
            lang_instruction = " Reply in clear, natural Hinglish/Hindi."

        authoritative_block = facts.get("facts_text", "")
        q = (
            f"{q_raw or 'Summarize what is visible on my screen right now.'}\n\n"
            f"IMPORTANT SYSTEM GROUND TRUTH (100% EXACT WINDOWS SHELL DATA):\n{authoritative_block}\n"
            f"STRICT RULE: For any File Explorer window, report the exact folder path and exact file/folder names ONLY from the SYSTEM GROUND TRUTH above. Never invent folder names from OCR.{lang_instruction}"
        )
        return analyze_image_or_handwriting(image_path=shot_path, custom_prompt=q)
    except Exception as e:
        return f"Could not analyze screen: {e}"

def _write_simple_pdf(text: str, path: str) -> None:
    """Dependency-free multi-page text PDF (A4, Helvetica 11pt, word-wrapped). Latin-1 text only:
    characters outside cp1252 (e.g. Devanagari) become '?'. Use reportlab + a TTF font for Hindi."""
    import textwrap

    def esc(t):
        return t.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    lines = []
    for para in str(text).splitlines():
        lines.extend(textwrap.wrap(para, 92) or [""])
    per_page = 52
    pages = [lines[i:i + per_page] for i in range(0, len(lines), per_page)] or [[""]]
    n = len(pages)
    kids = " ".join(f"{4 + 2 * i} 0 R" for i in range(n))
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{kids}] /Count {n} >>".encode("latin-1"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>",
    ]
    for i, pl in enumerate(pages):
        body = "BT /F1 11 Tf 14 TL 50 810 Td\n" + "\n".join(f"({esc(l)}) '" for l in pl) + "\nET"
        stream = body.encode("cp1252", "replace")
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * i} 0 R >>".encode("latin-1")
        )
        objs.append(f"<< /Length {len(stream)} >>\nstream\n".encode("latin-1") + stream + b"\nendstream")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for idx, o in enumerate(objs, 1):
        offsets.append(len(out))
        out += f"{idx} 0 obj\n".encode("latin-1") + o + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode("latin-1")
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode("latin-1")
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode("latin-1")
    with open(path, "wb") as f:
        f.write(bytes(out))


def export_last_analysis_to_pdf(output_filename=None):
    try:
        from pathlib import Path
        import datetime

        last_text = (_LAST_VISION_RESULT.get("corrected_text") or _LAST_VISION_RESULT.get("raw_text") or "").strip()
        if not last_text:
            return "No recent vision analysis available to export."

        desktop = Path.home() / "Desktop"
        if not desktop.exists():
            desktop = Path.home() / "OneDrive" / "Desktop"
        if not desktop.exists():
            desktop = Path.cwd()

        timestamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        pdf_path = desktop / (output_filename or f"Jarvis_Smart_Notes_{timestamp}.pdf")
        _write_simple_pdf(last_text, str(pdf_path))
        _LAST_VISION_RESULT["last_pdf_path"] = str(pdf_path)
        try:
            from .action_memory import GLOBAL_ACTION_MEMORY
            GLOBAL_ACTION_MEMORY.set("created", [str(pdf_path)], source="pdf_export")
        except Exception:
            pass
        try:
            os.startfile(str(pdf_path))
        except Exception:
            pass
        return f"PDF ban gayi aur Desktop par save hui: {pdf_path.name}"
    except Exception as e:
        return f"PDF export fail hua: {e}"

def get_last_pdf_path_info():
    p = _LAST_VISION_RESULT.get("last_pdf_path")
    if p and os.path.exists(p):
        return f"Last exported PDF path is: {p}"
    return "No recent PDF export found."


def get_last_pdf_path() -> str:
    """Raw path of the last exported PDF ('' if none)."""
    p = _LAST_VISION_RESULT.get("last_pdf_path", "")
    return p if p and os.path.exists(p) else ""
