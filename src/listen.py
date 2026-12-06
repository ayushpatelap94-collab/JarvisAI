import logging
import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except Exception:
    pass
import re
import socket
import threading
import time
from difflib import SequenceMatcher

import numpy as np
import speech_recognition as sr

from .config_loader import (
    get_stt_echo_match_threshold,
    get_stt_echo_min_match_chars,
    get_stt_echo_suppression_window_sec,
    get_stt_speaking_poll_sec,
)


# =========================================================
# LOGGER
# =========================================================

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)

except Exception:
    logger = logging.getLogger(__name__)


def _hud_update(**updates):
    """Best-effort HUD telemetry. Never break speech input if HUD is absent."""
    try:
        from .hud_bridge import update_runtime
        update_runtime(**updates)
    except Exception:
        pass


# =========================================================
# BASIC SETTINGS
# =========================================================

SAMPLE_RATE = 16000

GOOGLE_LANGUAGE = "en-IN"

LISTEN_TIMEOUT_SECONDS = 5
PHRASE_TIME_LIMIT_SECONDS = 10


# =========================================================
# WHISPER SETTINGS
#
# "small" multilingual model is already downloaded.
#
# CPU + INT8 first:
# stability before GPU/CUDA optimisation.
# =========================================================

WHISPER_MODEL_NAME = os.environ.get(
    "JARVIS_WHISPER_MODEL",
    "small"
)

WHISPER_DEVICE = "cpu"

WHISPER_COMPUTE_TYPE = "int8"

WHISPER_CPU_THREADS = max(
    1,
    int(os.environ.get("JARVIS_WHISPER_CPU_THREADS", "6"))
)


# =========================================================
# INTERNET CACHE
#
# Avoid internet socket test before every single command.
# =========================================================

INTERNET_CACHE_SECONDS = 30

INTERNET_CHECK_TIMEOUT = 0.20

_last_internet_check = 0.0
_last_internet_status = None


def invalidate_internet_cache():
    """Force the next listen cycle to re-check connectivity.

    System controls call this after Wi-Fi or airplane-mode changes so
    Jarvis never keeps using a stale online/offline decision.
    """
    global _last_internet_check
    global _last_internet_status

    _last_internet_check = 0.0
    _last_internet_status = None

    logger.info("Internet status cache invalidated")



# =========================================================
# MICROPHONE / SPEECH DETECTION SETTINGS
#
# The laptop microphone itself is clear. The main problem was
# false speech triggers from room/system noise. We therefore:
#   1) recalibrate periodically,
#   2) clamp the energy threshold so it cannot become too low,
#   3) reject noise-only captures before Google/Whisper,
#   4) let Faster-Whisper VAD remove remaining silence/noise.
# =========================================================

CALIBRATION_INTERVAL_SECONDS = 120
CALIBRATION_DURATION_SECONDS = 0.55

MIN_ENERGY_THRESHOLD = 380
MAX_ENERGY_THRESHOLD = 1800

# Post-capture speech gate. These values are intentionally
# conservative so short confirmations such as "yes" still work.
MIN_AUDIO_DURATION_SECONDS = 0.20
FRAME_DURATION_MS = 20
MIN_ACTIVE_SPEECH_SECONDS = 0.10
MIN_CONSECUTIVE_ACTIVE_FRAMES = 3
MIN_FRAME_RMS = 180.0
NOISE_MULTIPLIER = 2.35
MIN_PEAK_AMPLITUDE = 450.0

_last_calibration_time = 0.0


# =========================================================
# GLOBAL GOOGLE SPEECH RECOGNIZER
# =========================================================

_recognizer = sr.Recognizer()

# Stable threshold between calibrations. Dynamic adaptation can
# sometimes drift too low and treat fan/keyboard noise as speech.
_recognizer.dynamic_energy_threshold = False
_recognizer.energy_threshold = 450

# Allow natural short pauses without chopping commands.
_recognizer.pause_threshold = 0.65
_recognizer.phrase_threshold = 0.18
_recognizer.non_speaking_duration = 0.50

try:
    _recognizer.operation_timeout = 5.0
except Exception:
    pass


# =========================================================
# WHISPER MODEL CACHE
#
# Model is loaded only once and then kept in memory.
# =========================================================

_whisper_model = None

_whisper_import_failed = False

_whisper_model_lock = threading.Lock()
_whisper_preload_started = False


# =========================================================
# SIMPLE TEXT ALIASES
# =========================================================

DIRECT_TEXT_ALIASES = {

    "b y": "bye",

    "good bye": "goodbye",

    "bye jarvis": "bye",

    "goodbye jarvis": "goodbye",

    "very good bye": "goodbye",

    "veri good bye": "goodbye",

    "good by": "goodbye",

    "bye bye": "goodbye",

    "hey jarvis goodbye": "goodbye",

    "hey jarvis good bye": "goodbye",

    "yeah": "yes",

    "yep": "yes",

    "yup": "yes",

    "yah": "yes",

    "haan": "yes",

    "han": "yes",

    "nope": "no",

    "nah": "no",

    "nahi": "no",

    # Phase 2A speech-recovery aliases. These are intentionally narrow
    # exact phrases so normal conversation is not aggressively rewritten.
    "minimum chrome": "minimize chrome",
    "chrome minimise": "minimize chrome",
    "chrome minimize": "minimize chrome",
    "chrome minimum": "minimize chrome",
    "minimum vs code": "minimize vs code",
    "vs code minimise": "minimize vs code",
    "vs code minimize": "minimize vs code",
    "minimum visual studio code": "minimize visual studio code",
    "visual studio code minimise": "minimize visual studio code",
    "visual studio code minimize": "minimize visual studio code",

    # V11 known-window aliases. These are deliberately limited to Chrome
    # and VS Code so ordinary one-word speech is not broadly rewritten.
    "chrome": "switch to chrome",
    "google chrome": "switch to chrome",
    "to chrome": "switch to chrome",
    "is to chrome": "switch to chrome",
    "switch chrome": "switch to chrome",
    "chrome switch": "switch to chrome",
    "chrome per switch kar": "switch to chrome",
    "chrome pe switch kar": "switch to chrome",
    "chrome par switch kar": "switch to chrome",
    "chrome pe switch karo": "switch to chrome",
    "chrome par switch karo": "switch to chrome",

    "vs code": "switch to vs code",
    "vscode": "switch to vs code",
    "visual studio": "switch to vs code",
    "visual studio code": "switch to vs code",
    "to vs code": "switch to vs code",
    "to visual studio": "switch to vs code",
    "switch vs code": "switch to vs code",
    "switch visual studio": "switch to vs code",
    "vs code switch": "switch to vs code",
    "vs code per switch kar": "switch to vs code",
    "vs code pe switch kar": "switch to vs code",
    "vs code par switch kar": "switch to vs code",

    # Phase 2B narrow ASR recoveries.
    "so todo list": "show todo list",
    "so to do list": "show to do list",
    "s h o w todo list": "show todo list",
    "s h o w to do list": "show to do list",

    # V16.3.1 app-inventory STT recoveries captured on the real laptop.
    # Keep these exact and side-effect free: they only map to a list command.
    "show non apps": "show known apps",
    "show no apps": "show known apps",
    "show now nips": "show known apps",
    "so now apps": "show known apps",
    "so known apps": "show known apps",
    "no apps": "show known apps",

    # Live battery phrases must reach the real battery provider.
    "kitne percent charge hai": "battery percentage",
    "kitna percent charge hai": "battery percentage",
    "kitni percent charge hai": "battery percentage",
    "charge kitna hai": "battery status",
    "charge kitni hai": "battery status",

    # Bare phrase means status; only explicit ON/OFF changes state.
    "power saving mode": "energy saver status",
    "power saving": "energy saver status",

    # Phase 3B security aliases. Keep these exact/narrow.
    "show security alert": "show security alerts",
    "show security status": "security status",
    "show guardian alert": "show guardian alerts",

    # Phase 3C safe response aliases. "isolate" is the preferred easy
    # voice word for quarantine.
    "isolate latest": "isolate latest threat",
    "isolate file": "isolate it",
    "show isolated file": "show isolated files",
    "isolated files": "show isolated files",
    "isolated file": "show isolated files",
    "show quarantine files": "show quarantine"
}


# =========================================================
# WHISPER TRANSLATED COMMAND ALIASES
#
# Whisper may translate:
#
# "calculator khol de"
#        ↓
# "open the calculator"
#
# commands.py understands:
#
# "open calculator"
# =========================================================

COMMAND_ALIASES = {

    # -----------------------------------------------------
    # HINGLISH / STT PHONETIC MISHEARS (V15.3 REVIEW FIX)
    # -----------------------------------------------------
    "batery status": "battery status",
    "batery": "battery",
    "battery statas": "battery status",
    "insecurity status": "security status",
    "insecurity alerts": "show security alerts",
    "which to chrome": "switch to chrome",
    "which to vs code": "switch to vs code",
    "which to vscode": "switch to vs code",
    "which to": "switch to",


    # -----------------------------------------------------
    # CALCULATOR
    # -----------------------------------------------------

    "open the calculator":
        "open calculator",

    "start calculator":
        "open calculator",

    "start the calculator":
        "open calculator",

    "launch calculator":
        "open calculator",

    "launch the calculator":
        "open calculator",

    "close the calculator":
        "close calculator",

    "turn off the calculator":
        "close calculator",


    # -----------------------------------------------------
    # NOTEPAD
    # -----------------------------------------------------

    "open the notepad":
        "open notepad",

    "start notepad":
        "open notepad",

    "start the notepad":
        "open notepad",

    "close the notepad":
        "close notepad",


    # -----------------------------------------------------
    # FILE EXPLORER
    # -----------------------------------------------------

    "open explorer":
        "open file explorer",

    "open the explorer":
        "open file explorer",

    "open file explorer":
        "open file explorer",

    "open the file explorer":
        "open file explorer",

    "close explorer":
        "close file explorer",

    "close the explorer":
        "close file explorer",

    "close the file explorer":
        "close file explorer",


    # -----------------------------------------------------
    # CHROME
    # -----------------------------------------------------

    "open google chrome":
        "open chrome",

    "open the chrome":
        "open chrome",

    "start chrome":
        "open chrome",

    "launch chrome":
        "open chrome",

    "close google chrome":
        "close chrome",

    "close the chrome":
        "close chrome",


    # -----------------------------------------------------
    # VS CODE
    # -----------------------------------------------------

    "open visual studio code":
        "open vs code",

    "open vscode":
        "open vs code",

    "start visual studio code":
        "open vs code",

    "close visual studio code":
        "close vs code",

    "close vscode":
        "close vs code",


    # -----------------------------------------------------
    # SCREENSHOT
    # -----------------------------------------------------

    "take a screenshot":
        "take screenshot",

    "take the screenshot":
        "take screenshot",

    "take screenshot":
        "take screenshot",

    "capture screenshot":
        "take screenshot",

    "capture a screenshot":
        "take screenshot",

    "capture the screen":
        "take screenshot",

    "take a picture of the screen":
        "take screenshot",

    "take screenshot of the screen":
        "take screenshot",

    "take a screenshot of the screen":
        "take screenshot",


    # -----------------------------------------------------
    # VOLUME DOWN
    # -----------------------------------------------------

    "lower the volume":
        "volume down",

    "lower volume":
        "volume down",

    "decrease the volume":
        "volume down",

    "decrease volume":
        "volume down",

    "reduce the volume":
        "volume down",

    "reduce volume":
        "volume down",

    "turn down the volume":
        "volume down",

    "make the volume lower":
        "volume down",

    "volume decrease":
        "volume down",

    "turn the volume down":
        "volume down",


    # -----------------------------------------------------
    # VOLUME UP
    # -----------------------------------------------------

    "increase the volume":
        "volume up",

    "increase volume":
        "volume up",

    "raise the volume":
        "volume up",

    "raise volume":
        "volume up",

    "turn up the volume":
        "volume up",

    "make the volume louder":
        "volume up",

    "volume increase":
        "volume up",

    "turn the volume up":
        "volume up",


    # -----------------------------------------------------
    # MUTE
    # -----------------------------------------------------

    "mute the volume":
        "mute",

    "mute volume":
        "mute",

    "mute the sound":
        "mute",

    "mute sound":
        "mute",


    # -----------------------------------------------------
    # WIFI
    # -----------------------------------------------------

    "open wifi":
        "open wifi settings",

    "open the wifi":
        "open wifi settings",

    "open wi fi":
        "open wifi settings",

    "open wifi settings":
        "open wifi settings",

    "open the wifi settings":
        "open wifi settings",

    "open wi fi settings":
        "open wifi settings",


    # -----------------------------------------------------
    # BLUETOOTH
    # -----------------------------------------------------

    "open bluetooth":
        "open bluetooth settings",

    "open the bluetooth":
        "open bluetooth settings",

    "open the bluetooth settings":
        "open bluetooth settings",


    # -----------------------------------------------------
    # SOUND
    # -----------------------------------------------------

    "open sound":
        "open sound settings",

    "open the sound":
        "open sound settings",

    "open the sound settings":
        "open sound settings",


    # -----------------------------------------------------
    # BATTERY
    # -----------------------------------------------------

    "show battery status":
        "battery status",

    "show the battery status":
        "battery status",

    "check battery":
        "battery status",

    "check the battery":
        "battery status",

    "tell me the battery percentage":
        "battery percentage",

    "what is the battery percentage":
        "battery percentage",

    "how much battery is left":
        "battery status",


    # -----------------------------------------------------
    # DOWNLOADS
    # -----------------------------------------------------

    "open the downloads":
        "open downloads",

    "open downloads folder":
        "open downloads",

    "open the downloads folder":
        "open downloads",


    # -----------------------------------------------------
    # DESKTOP
    # -----------------------------------------------------

    "open the desktop":
        "open desktop",


    # -----------------------------------------------------
    # DOCUMENTS
    # -----------------------------------------------------

    "open the documents":
        "open documents",

    "open documents folder":
        "open documents",

    "open the documents folder":
        "open documents",


    # -----------------------------------------------------
    # E DRIVE
    # -----------------------------------------------------

    "open e drive":
        "open e drive",

    "open the e drive":
        "open e drive",


    # -----------------------------------------------------
    # LOCK
    # -----------------------------------------------------

    "lock the laptop":
        "lock laptop",

    "lock my laptop":
        "lock laptop",

    "lock the computer":
        "lock laptop",

    "lock my computer":
        "lock laptop",


    # -----------------------------------------------------
    # SHUTDOWN
    # -----------------------------------------------------

    "shut down laptop":
        "shutdown laptop",

    "shut down the laptop":
        "shutdown laptop",

    "shutdown the laptop":
        "shutdown laptop",

    "turn off laptop":
        "shutdown laptop",

    "turn off the laptop":
        "shutdown laptop",

    "switch off laptop":
        "shutdown laptop",

    "switch off the laptop":
        "shutdown laptop",


    # -----------------------------------------------------
    # RESTART
    # -----------------------------------------------------

    "restart the laptop":
        "restart laptop",

    "restart my laptop":
        "restart laptop",

    "restart the computer":
        "restart laptop",

    "reboot the laptop":
        "restart laptop",

    "reboot laptop":
        "restart laptop",


    # -----------------------------------------------------
    # CANCEL SHUTDOWN
    # -----------------------------------------------------

    "cancel the shutdown":
        "cancel shutdown",

    "cancel shutdown":
        "cancel shutdown",

    "stop shutdown":
        "cancel shutdown",

    "stop the shutdown":
        "cancel shutdown",

    "cancel restart":
        "cancel shutdown",


    # -----------------------------------------------------
    # ENERGY SAVER
    # -----------------------------------------------------

    "turn on battery saver":
        "energy saver on",

    "turn on energy saver":
        "energy saver on",

    "turn on power saving mode":
        "energy saver on",

    "turn off battery saver":
        "energy saver off",

    "turn off energy saver":
        "energy saver off",

    "turn off power saving mode":
        "energy saver off"
}


# =========================================================
# WHISPER INITIAL PROMPT
#
# Gives Whisper context about words it may hear.
# =========================================================

WHISPER_INITIAL_PROMPT = """
This audio is spoken to Jarvis, a Windows computer assistant.

The speaker may use English, Indian English, Hindi, or Hinglish.

Common phrases and commands include:
Jarvis,
open calculator,
close calculator,
calculator khol de,
calculator band kar de,
open Notepad,
close Notepad,
open Chrome,
close Chrome,
open File Explorer,
close File Explorer,
screenshot lele,
take screenshot,
volume kam kar,
volume badha de,
volume down,
volume up,
max volume,
volume full kar de,
mute volume,
turn on WiFi,
turn off WiFi,
turn on Bluetooth,
turn off Bluetooth,
energy saver on,
energy saver off,
turn on night light,
turn off night light,
open WiFi settings,
open Bluetooth settings,
open sound settings,
open Downloads,
open Desktop,
open Documents,
open VS Code,
build file index,
file index status,
find Jarvis,
find file resume,
find folder Jarvis,
open result 1,
open result 2,
close result 1,
close result 2,
close Jarvis folder,
recent files,
read clipboard,
copy hello Jarvis to clipboard,
clear clipboard,
list windows,
minimize Chrome,
maximize Chrome,
restore Chrome,
switch to VS Code,
create folder test on desktop,
create file notes on desktop,
rename result 1 to college notes,
copy result 1 to documents,
gopi result 1 to documents,
move result 1 to downloads,
delete result 1,
yes confirm delete,
no cancel delete,
add note buy milk,
show notes,
delete note 1,
add todo finish assignment,
ek todo finish assignment,
show todo list,
complete todo 1,
remove todo 1,
battery status,
kitne percent charge hai,
battery kitne percent hai,
power saving mode,
security status,
show security alert,
show security alerts,
show security events,
check link example.com,
scan result 1,
deep scan result 1,
scan file result 1,
start security guardian,
stop security guardian,
isolate it,
isolate result 1,
show isolated files,
quarantine status,
restore isolated file 1,
delete isolated file 1,
laptop lock kar,
laptop band kar de,
shutdown laptop,
restart laptop,
cancel shutdown,
yes,
no,
haan,
nahi.

The speaker can also ask normal questions such as:
what is Python,
explain artificial intelligence,
what is Java,
what is C plus plus.

Translate Hindi or Hinglish speech into clear natural English
while preserving computer command meaning.
"""


# =========================================================
# CLEAN TEXT
# =========================================================


# =========================================================
# 10X HINGLISH + DEVANAGARI + GROQ WHISPER TURBO BOOSTER
# =========================================================
_DEVANAGARI_WORD_MAP = {
    "जार्विस": "jarvis", "जादिस": "jarvis", "जाविस": "jarvis", "जरविस": "jarvis",
    "यूट्यूब": "youtube", "यूटुक": "youtube", "यूटुब": "youtube", "यू ट्यूब": "youtube", "युटुब": "youtube",
    "टोटल": "total", "तोटर": "total", "तोटल": "total",
    "गेमिंग": "gaming", "गिमिंका": "gaming ka", "गेमिंगका": "gaming ka", "गिमिंग": "gaming",
    "अरिजीत": "arijit", "अरिजित": "arijit", "अर्जित": "arijit", "सिंह": "singh",
    "लेटेस्ट": "latest", "लेटेश": "latest", "नया": "naya", "नयी": "naya", "नई": "naya",
    "वीडियो": "video", "लिएडो": "video", "विडियो": "video", "गाना": "song", "सॉन्ग": "song",
    "सर्च": "search", "सचकर": "search kar", "सर्चकर": "search kar",
    "प्ले": "play", "प्लेगर": "play kar", "प्लेकर": "play kar", "चला": "play", "चलाओ": "play", "चलादे": "play",
    "खोल": "open", "खोलो": "open", "खोलदे": "open",
    "बंद": "close", "बंदकर": "close", "बंदकरो": "close",
    "ब्लूटूथ": "bluetooth", "वाईफाई": "wifi", "वायफाय": "wifi",
    "आवाज": "volume", "वॉल्यूम": "volume", "बैटरी": "battery",
    "पर": "per", "पे": "pe", "का": "ka", "की": "ki", "के": "ke", "और": "aur", "कर": "kar", "करो": "karo",
}

_DEV_CHARS = {
    'अ':'a','आ':'aa','इ':'i','ई':'ee','उ':'u','ऊ':'oo','ए':'e','ऐ':'ai','ओ':'o','औ':'au',
    'क':'k','ख':'kh','ग':'g','घ':'gh','च':'ch','छ':'chh','ज':'j','झ':'jh','ट':'t','ठ':'th',
    'ड':'d','ढ':'dh','ण':'n','त':'t','थ':'th','द':'d','ध':'dh','न':'n','प':'p','फ':'ph',
    'ब':'b','भ':'bh','म':'m','य':'y','र':'r','ल':'l','व':'v','श':'sh','ष':'sh','स':'s','ह':'h',
    'ा':'a','ि':'i','ी':'ee','ु':'u','ू':'oo','े':'e','ै':'ai','ो':'o','ौ':'au','ं':'n','्':'','ँ':'n','़':''
}

def _romanize_and_fix_hinglish(text: str) -> str:
    if not text:
        return ""
    t = str(text).strip()
    # 1. Replace known Devanagari words first
    for k in [k for k in _DEVANAGARI_WORD_MAP if " " in k]:
        t = t.replace(k, " " + _DEVANAGARI_WORD_MAP[k] + " ")
    t = " ".join(_DEVANAGARI_WORD_MAP.get(w, w) for w in t.split())
    # 2. Transliterate any remaining Devanagari characters to Roman
    if any("\u0900" <= ch <= "\u097f" for ch in t):
        out = []
        for ch in t:
            if "\u0900" <= ch <= "\u097f":
                out.append(_DEV_CHARS.get(ch, ""))
            else:
                out.append(ch)
        t = "".join(out)
    t = t.lower()
    # 3. Fix common phonetic STT mishears in Hinglish
    phonetic_fixes = [
        (r"\b(jadis|javis|jarvis|javed)\b", "jarvis"),
        (r"\b(yutuk|yutub|utube|you tube|youtub)\b", "youtube"),
        (r"\b(totar|toter)\s*(giminka|gamingka|gaming)\b", "total gaming ka"),
        (r"\b(letesh|latesh)\b", "latest"),
        (r"\b(liydo|liyedo|vidiyo|vedio)\b", "video"),
        (r"\b(sachkar|sarch kar|sach kar)\b", "search kar"),
        (r"\b(plegar|ple kar|play gar|play gr)\b", "play kar"),
        (r"\blatest\s+to\s+video\b", "latest video"),
    ]
    for pat, rep in phonetic_fixes:
        t = re.sub(pat, rep, t, flags=re.I)
    return re.sub(r"\s+", " ", t).strip()

def _recognize_with_groq_whisper(audio) -> str:
    """Ultra-fast Cloud Whisper-large-v3-turbo fallback (0.3s, Roman Hinglish)."""
    try:
        import io, json, os, urllib.request
        from pathlib import Path
        try:
            from .security_guard import external_cloud_calls_allowed
            if not external_cloud_calls_allowed():
                return ""
        except Exception:
            return ""
        api_key = os.getenv("GROQ_API_KEY")
        if not api_key:
            for p in (Path(__file__).resolve().parent.parent / ".env", Path(__file__).resolve().parent / ".env", Path(__file__).resolve().parent.parent / "config.py"):
                if not p.exists():
                    continue
                for line in p.read_text(encoding="utf-8", errors="ignore").splitlines():
                    s = line.strip()
                    if not s or s.startswith("#"):
                        continue
                    if s.lower().startswith("export "):
                        s = s[7:].lstrip()
                    key, sep, val = s.partition("=")
                    if sep and key.strip() == "GROQ_API_KEY":
                        api_key = val.strip().strip('"').strip("'")
                        if api_key:
                            os.environ["GROQ_API_KEY"] = api_key
                            break
                if api_key:
                    break
        if not api_key:
            return ""
        wav_bytes = audio.get_wav_data(convert_rate=16000, convert_width=2)
        boundary = "----JarvisGroqSTTBoundary987654"
        prompt_hint = "Jarvis. Hinglish commands in Roman script: open, close, play, search, YouTube, Chrome, Bluetooth, WiFi, volume, battery."
        body = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="speech.wav"\r\n'
            f"Content-Type: audio/wav\r\n\r\n"
        ).encode("utf-8") + wav_bytes + (
            f"\r\n--{boundary}\r\n"
            f'Content-Disposition: form-data; name="model"\r\n\r\nwhisper-large-v3-turbo\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="prompt"\r\n\r\n{prompt_hint}\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="temperature"\r\n\r\n0\r\n'
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="response_format"\r\n\r\njson\r\n'
            f"--{boundary}--\r\n"
        ).encode("utf-8")
        req = urllib.request.Request(
            "https://api.groq.com/openai/v1/audio/transcriptions",
            data=body,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": f"multipart/form-data; boundary={boundary}",
                "User-Agent": "JarvisAI/15.3",
            },
        )
        res = json.loads(urllib.request.urlopen(req, timeout=6.0).read().decode("utf-8"))
        txt = res.get("text", "").strip()
        if txt:
            _norm = txt.lower().strip(" .,!?")
            _hint = prompt_hint.lower().strip(" .,!?")
            if _norm == _hint or (len(_norm.split()) >= 4 and _norm in _hint):
                txt = ""   # Whisper echoed its own prompt (silence/noise)
        if txt:
            _set_internet_status(True)
            _hud_update(stt_mode="Online - Groq Whisper")
            return _normalize_command(_romanize_and_fix_hinglish(txt))
    except Exception as e:
        logger.debug(f"Groq Whisper fallback skipped: {e}")
    return ""



def _is_youtube_playing_window_open() -> bool:
    """Returns True if an active browser window title contains YouTube."""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        found = False
        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
        def _cb(hwnd, _lparam):
            nonlocal found
            if user32.IsWindowVisible(hwnd):
                length = user32.GetWindowTextLengthW(hwnd)
                if length > 0:
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value.lower()
                    if "youtube" in title:
                        found = True
                        return False
            return True
        user32.EnumWindows(WNDENUMPROC(_cb), 0)
        return found
    except Exception:
        return False

_DIRECT_MEDIA_SAFE_WORDS = re.compile(
    r"\b(jarvis|close|band|bandh|stop|pause|play|resume|mute|unmute|volume|awaaz|awaz|"
    r"youtube|bluetooth|wifi|wi-fi|airplane|aeroplane|battery|brightness|exit|quit|bye|"
    r"open|khol|kholo|switch|next|previous|minimise|minimize|maximise|maximize|turn)\b",
    re.I,
)

def _filter_media_echo(text: str) -> str:
    if not text:
        return ""
    if _is_youtube_playing_window_open() and not _DIRECT_MEDIA_SAFE_WORDS.search(text):
        logger.info("Ignored background media/song lyric (say 'Jarvis' to command while YouTube is playing): %s", text)
        return ""
    return text


def _clean_text(text):
    text = _romanize_and_fix_hinglish(text)

    if not text:
        return ""


    text = str(
        text
    )


    text = (
        text
        .replace(
            "Wi-Fi",
            "wifi"
        )
        .replace(
            "wi-fi",
            "wifi"
        )
        .replace(
            "Wi Fi",
            "wifi"
        )
        .replace(
            "wi fi",
            "wifi"
        )
    )


    text = (
        text
        .lower()
        .strip()
    )


    text = text.strip(
        " \t\r\n.,!?;:"
    )


    text = re.sub(
        r"\s+",
        " ",
        text
    )

    # Natural speech often starts a command with "let's". Strip it only
    # when the next word is clearly an action verb, so ordinary conversation
    # is not rewritten.
    text = re.sub(
        r"^(?:let['’]?s|lets)\s+(?=(?:reduce|lower|decrease|increase|raise|turn|set|switch|minimi[sz]e|maximi[sz]e|open|close|mute|unmute)\b)",
        "",
        text,
    )

    # Google/Whisper can occasionally hear the command word "copy" as
    # "jupy/jupi".  Correct it only in the very specific structured form
    # used by Phase 2B so ordinary speech is not rewritten.
    text = re.sub(
        r"^(?:jupy|jupi|juppy|copyy|gopi)\s+(?=(?:result|option)\s+\d+\s+to\s+)",
        "copy ",
        text,
    )

    # Hinglish "ek todo ..." is a narrow, command-shaped phrase.
    # Normalize only when todo/to-do immediately follows "ek".
    text = re.sub(
        r"^ek\s+(?=(?:todo|to\s+do)\b)",
        "add ",
        text,
    )

    # Google/Whisper may hear the word "show" as "so" or spell it.
    # Limit this correction to the exact todo-list request.
    text = re.sub(
        r"^(?:so|s\s+h\s+o\s+w)\s+(?=(?:todo|to\s+do)\s+list$)",
        "show ",
        text,
    )


    if text in DIRECT_TEXT_ALIASES:

        text = DIRECT_TEXT_ALIASES[
            text
        ]


    return text.strip()


# =========================================================
# NORMALIZE WHISPER OUTPUT
# =========================================================

def _normalize_command(text):

    cleaned = (
        _clean_text(
            text
        )
    )


    if not cleaned:
        return ""


    canonical = (
        COMMAND_ALIASES.get(
            cleaned
        )
    )


    if canonical:

        logger.info(
            "STT normalized: '%s' -> '%s'",
            cleaned,
            canonical
        )

        return canonical


    return cleaned


# =========================================================
# INTERNET STATUS
# =========================================================

def _set_internet_status(value):

    global _last_internet_status
    global _last_internet_check


    _last_internet_status = bool(
        value
    )


    _last_internet_check = (
        time.monotonic()
    )


def has_internet(force=False):

    global _last_internet_status
    global _last_internet_check


    now = (
        time.monotonic()
    )


    if (
        not force
        and _last_internet_status is not None
        and (
            now
            - _last_internet_check
            < INTERNET_CACHE_SECONDS
        )
    ):

        return (
            _last_internet_status
        )


    endpoints = [

        (
            "1.1.1.1",
            443
        ),

        (
            "8.8.8.8",
            53
        )
    ]


    for host, port in endpoints:

        try:

            connection = (
                socket.create_connection(
                    (
                        host,
                        port
                    ),
                    timeout=(
                        INTERNET_CHECK_TIMEOUT
                    )
                )
            )


            connection.close()


            _set_internet_status(
                True
            )


            return True


        except OSError:

            continue


    _set_internet_status(
        False
    )


    return False


# =========================================================
# LOAD FASTER-WHISPER
#
# Lazy load:
# Whisper does NOT load during normal online startup.
#
# First offline/fallback request loads it.
#
# local_files_only=True:
# use already-downloaded model.
# =========================================================

def _get_whisper_model():
    """Load Faster-Whisper once, safely across foreground/background calls."""
    global _whisper_model
    global _whisper_import_failed

    if _whisper_model is not None:
        return _whisper_model

    if _whisper_import_failed:
        return None

    with _whisper_model_lock:
        if _whisper_model is not None:
            return _whisper_model

        if _whisper_import_failed:
            return None

        try:
            from faster_whisper import WhisperModel
        except Exception:
            _whisper_import_failed = True
            logger.exception("Could not import faster-whisper")
            return None

        print("Loading offline Whisper model...")
        started = time.perf_counter()

        try:
            _whisper_model = WhisperModel(
                WHISPER_MODEL_NAME,
                device=WHISPER_DEVICE,
                compute_type=WHISPER_COMPUTE_TYPE,
                cpu_threads=WHISPER_CPU_THREADS,
                num_workers=1,
                local_files_only=True,
            )
        except Exception:
            logger.exception("Could not load offline Whisper model")
            return None

        logger.info(
            "Offline Whisper model loaded in %.2f seconds | threads=%s",
            time.perf_counter() - started,
            WHISPER_CPU_THREADS,
        )
        print("Offline Whisper ready.")
        return _whisper_model


def preload_whisper_async(delay_seconds=3.0):
    """Warm Whisper after startup without blocking Jarvis's main loop."""
    global _whisper_preload_started

    # Coordinate with any foreground fallback that may start loading at the
    # same time. The lock is released before the worker calls the loader.
    with _whisper_model_lock:
        if _whisper_preload_started or _whisper_model is not None:
            return False
        _whisper_preload_started = True

    def worker():
        try:
            time.sleep(max(0.0, float(delay_seconds)))
            _get_whisper_model()
        except Exception:
            logger.exception("Background Whisper preload failed")

    threading.Thread(
        target=worker,
        name="JarvisWhisperPreload",
        daemon=True,
    ).start()
    return True


# =========================================================
# CAPTURE MICROPHONE AUDIO
#
# One recording is captured.
#
# That same audio can be used by Google or Whisper.
# =========================================================

import queue as _bg_queue_mod

_audio_q = _bg_queue_mod.Queue()
_mic_bg = None
_stop_listening_bg = None
_bg_lock = threading.Lock()
_AUDIO_MAX_AGE_SECONDS = 6.0


def _is_jarvis_speaking():
    """True while Jarvis's own TTS is playing (so it never hears itself)."""
    try:
        from .speak import is_speaking
        return bool(is_speaking())
    except Exception:
        pass
    try:
        import json
        from .hud_bridge import RUNTIME_FILE
        if RUNTIME_FILE.exists():
            rt = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
            return str(rt.get("core_state", "")).upper() == "SPEAKING"
    except Exception:
        pass
    return False


def _speech_cooldown_remaining():
    try:
        from .speak import cooldown_remaining
        return cooldown_remaining()
    except Exception:
        return 0.0


def _wait_until_speech_finishes():
    _deadline = time.monotonic() + 25.0
    while _is_jarvis_speaking() and time.monotonic() < _deadline:
        time.sleep(get_stt_speaking_poll_sec())
    remaining = _speech_cooldown_remaining()
    if remaining > 0:
        time.sleep(remaining)
    while True:
        try:
            _audio_q.get_nowait()
        except _bg_queue_mod.Empty:
            break


def _bg_audio_callback(recognizer, audio):
    # Runs in the SpeechRecognition background thread.
    try:
        if _is_jarvis_speaking() or _speech_cooldown_remaining() > 0:
            return
        if not _looks_like_real_speech(audio):
            return
        # keep only the freshest phrases; never replay old ones
        while _audio_q.qsize() >= 2:
            try:
                _audio_q.get_nowait()
            except Exception:
                break
        _audio_q.put((time.monotonic(), audio))
    except Exception:
        logger.exception("Background audio callback failed")


def _start_background_mic():
    global _mic_bg, _stop_listening_bg
    with _bg_lock:
        if _stop_listening_bg is not None:
            return True
        try:
            _mic_bg = sr.Microphone(sample_rate=16000)
            with _mic_bg as source:
                _recognizer.adjust_for_ambient_noise(source, duration=CALIBRATION_DURATION_SECONDS)
            _recognizer.energy_threshold = max(
                MIN_ENERGY_THRESHOLD,
                min(float(_recognizer.energy_threshold), MAX_ENERGY_THRESHOLD),
            )
            _stop_listening_bg = _recognizer.listen_in_background(
                _mic_bg, _bg_audio_callback, phrase_time_limit=PHRASE_TIME_LIMIT_SECONDS
            )
            logger.info("Background microphone started; energy threshold=%.1f", _recognizer.energy_threshold)
            return True
        except Exception:
            logger.exception("Background microphone init failed; using single-shot capture")
            _stop_listening_bg = None
            return False


def stop_background_mic():
    global _stop_listening_bg
    with _bg_lock:
        if _stop_listening_bg is not None:
            try:
                _stop_listening_bg(wait_for_stop=False)
            except Exception:
                pass
            _stop_listening_bg = None


def _capture_audio(backend_name=None):
    """Returns an AudioData, or None when nothing real was heard (same contract as before)."""
    print(f"🎤 Bolo... ({backend_name or 'Online'})")
    if _start_background_mic():
        deadline = time.monotonic() + LISTEN_TIMEOUT_SECONDS
        while True:
            left = deadline - time.monotonic()
            if left <= 0:
                logger.info("Speech timeout: no speech detected")
                return None
            try:
                ts, audio = _audio_q.get(timeout=left)
            except _bg_queue_mod.Empty:
                logger.info("Speech timeout: no speech detected")
                return None
            if time.monotonic() - ts <= _AUDIO_MAX_AGE_SECONDS:
                return audio  # stale phrases are silently dropped
    # fallback: old single-shot capture
    try:
        with sr.Microphone() as source:
            audio = _recognizer.listen(
                source, timeout=LISTEN_TIMEOUT_SECONDS, phrase_time_limit=PHRASE_TIME_LIMIT_SECONDS
            )
        return audio if _looks_like_real_speech(audio) else None
    except sr.WaitTimeoutError:
        return None
    except (IOError, OSError) as e:
        logger.warning("Audio device I/O transient ignored: %s", e)
        return None
    except Exception:
        logger.exception("Microphone capture failed")
        return None



def _audio_to_numpy(audio):

    if audio is None:

        return None


    try:

        raw_audio = (
            audio.get_raw_data(

                convert_rate=(
                    SAMPLE_RATE
                ),

                convert_width=2
            )
        )


        samples = (
            np.frombuffer(

                raw_audio,

                dtype=np.int16
            )
        )


        if samples.size == 0:

            return None


        waveform = (

            samples.astype(
                np.float32
            )

            / 32768.0
        )


        return waveform


    except Exception:

        logger.exception(
            "Could not convert audio for Whisper"
        )

        return None


# =========================================================
# AUDIO QUALITY / SPEECH GATE
# =========================================================

def _audio_duration_seconds(audio):

    waveform = _audio_to_numpy(audio)

    if waveform is None:
        return 0.0

    return float(waveform.size) / float(SAMPLE_RATE)


def _max_consecutive_true(values):

    best = 0
    current = 0

    for value in values:
        if bool(value):
            current += 1
            best = max(best, current)
        else:
            current = 0

    return best


def _looks_like_real_speech(audio):

    waveform = _audio_to_numpy(audio)

    if waveform is None:
        return False

    duration = float(waveform.size) / float(SAMPLE_RATE)

    if duration < MIN_AUDIO_DURATION_SECONDS:
        logger.info(
            "Audio rejected: too short (%.2f sec)",
            duration
        )
        return False

    # Convert back to int16-like amplitude for easier thresholds.
    samples = np.abs(
        waveform.astype(np.float32) * 32768.0
    )

    if samples.size == 0:
        return False

    peak = float(np.max(samples))

    frame_size = max(
        1,
        int(SAMPLE_RATE * FRAME_DURATION_MS / 1000)
    )

    frame_count = samples.size // frame_size

    if frame_count <= 0:
        return False

    trimmed = samples[: frame_count * frame_size]
    frames = trimmed.reshape(frame_count, frame_size)

    frame_rms = np.sqrt(
        np.mean(frames * frames, axis=1)
    )

    # Low percentile approximates the noise floor because recordings
    # contain some silence before/after the spoken phrase.
    noise_floor = max(
        35.0,
        float(np.percentile(frame_rms, 25))
    )

    active_threshold = max(
        MIN_FRAME_RMS,
        noise_floor * NOISE_MULTIPLIER
    )

    active_frames = frame_rms >= active_threshold
    active_count = int(np.count_nonzero(active_frames))

    active_seconds = (
        active_count * FRAME_DURATION_MS / 1000.0
    )

    consecutive = _max_consecutive_true(
        active_frames
    )

    logger.info(
        (
            "Audio gate | duration=%.2f sec | peak=%.0f | "
            "noise=%.0f | active=%.2f sec | consecutive=%d"
        ),
        duration,
        peak,
        noise_floor,
        active_seconds,
        consecutive
    )

    if peak < MIN_PEAK_AMPLITUDE:
        return False

    if active_seconds < MIN_ACTIVE_SPEECH_SECONDS:
        return False

    if consecutive < MIN_CONSECUTIVE_ACTIVE_FRAMES:
        return False

    try:
        from .smart_ears import has_human_speech
        if not has_human_speech(waveform, SAMPLE_RATE):
            logger.info("Audio rejected by Silero VAD (non-speech noise)")
            return False
    except Exception:
        pass

    return True


# =========================================================
# GOOGLE RESULT REVIEW
#
# Google sometimes returns one wrong fragment instead of raising
# UnknownValueError (for example a multi-word command becoming one
# unrelated word). In suspicious cases, Whisper reviews the SAME audio.
# =========================================================

TRUSTED_SINGLE_WORD_RESULTS = {
    "yes",
    "no",
    "bye",
    "goodbye",
    "exit",
    "quit",
    "mute",
    "unmute",
    "stop",
    "cancel",
    "battery",
    "calculator",
    "hello",
    "hi"
}

SUSPICIOUS_TRAILING_WORDS = {
    "and",
    "or",
    "the",
    "a",
    "an",
    "to",
    "of",
    "for",
    "with"
}


def _google_result_needs_whisper_review(text, audio):

    cleaned = _clean_text(text)

    if not cleaned:
        return True

    words = re.findall(
        r"[a-z0-9]+",
        cleaned
    )

    if not words:
        return True

    duration = _audio_duration_seconds(audio)

    if (
        len(words) == 1
        and words[0] not in TRUSTED_SINGLE_WORD_RESULTS
        and duration >= 0.55
    ):
        return True

    if (
        len(words) >= 2
        and words[-1] in SUSPICIOUS_TRAILING_WORDS
        and duration >= 0.80
    ):
        return True

    return False


# =========================================================
# WHISPER OFFLINE RECOGNITION
# =========================================================

def _recognize_with_whisper(audio):

    _hud_update(stt_mode="Offline - Whisper")

    if audio is None:

        return ""


    model = (
        _get_whisper_model()
    )


    if model is None:

        return ""


    waveform = (
        _audio_to_numpy(
            audio
        )
    )


    if waveform is None:

        return ""


    started = (
        time.perf_counter()
    )


    try:

        segments, info = (
            model.transcribe(

                waveform,

                task="transcribe",
            language=None,

                beam_size=2,

                temperature=0.0,

                condition_on_previous_text=False,

                initial_prompt=(
                    WHISPER_INITIAL_PROMPT
                ),

                without_timestamps=True,

                word_timestamps=False,

                vad_filter=True,

                vad_parameters={
                    "threshold": 0.35,
                    "min_speech_duration_ms": 100,
                    "min_silence_duration_ms": 350,
                    "speech_pad_ms": 180
                }
            )
        )


        pieces = []


        # Actual inference happens while iterating.
        for segment in segments:

            segment_text = (
                segment.text
                .strip()
            )


            if segment_text:

                pieces.append(
                    segment_text
                )


        text = (
            " ".join(
                pieces
            )
        )


        elapsed = (
            time.perf_counter()
            - started
        )


        detected_language = getattr(
            info,
            "language",
            "unknown"
        )


        language_probability = getattr(
            info,
            "language_probability",
            None
        )


        if language_probability is not None:

            logger.info(
                (
                    "Whisper STT completed in %.2f sec | "
                    "language=%s | probability=%.2f"
                ),
                elapsed,
                detected_language,
                language_probability
            )


        else:

            logger.info(
                (
                    "Whisper STT completed in %.2f sec | "
                    "language=%s"
                ),
                elapsed,
                detected_language
            )


        cleaned = (
            _normalize_command(
                text
            )
        )


        if cleaned:

            logger.info(
                "Whisper transcription: %s",
                cleaned
            )


        return cleaned


    except Exception:

        logger.exception(
            "Whisper transcription failed"
        )

        return ""


# =========================================================
# GOOGLE ONLINE RECOGNITION
#
# Google fails:
# same audio is immediately tried with Whisper.
# =========================================================

def _recognize_with_google(audio):

    if audio is None:
        return ""

    try:
        started = time.perf_counter()

        raw_text = _recognizer.recognize_google(
            audio,
            language=GOOGLE_LANGUAGE
        )

        elapsed = time.perf_counter() - started

        _set_internet_status(True)
        _hud_update(stt_mode="Online - Google")

        logger.info(
            "Google STT completed in %.2f seconds",
            elapsed
        )

        text = _normalize_command(
            raw_text
        )

        # Google can occasionally produce a short wrong fragment
        # rather than saying it did not understand. Let Whisper
        # review suspicious output using the same captured audio.
        if _google_result_needs_whisper_review(
            text,
            audio
        ):
            logger.info(
                "Google transcript looked incomplete; "
                "asking Whisper to review the same audio"
            )

            whisper_text = _recognize_with_whisper(
                audio
            )

            if whisper_text:
                logger.info(
                    "Whisper review selected: %s",
                    whisper_text
                )
                return whisper_text

        return text

    except sr.UnknownValueError:

        # Google service responded, so internet is alive.
        _set_internet_status(True)

        # This used to be WARNING and flooded the terminal even for
        # harmless misses. Keep it in logs without noisy console spam.
        logger.info(
            "Google could not understand speech; "
            "trying Whisper on same audio"
        )

        return _recognize_with_whisper(
            audio
        )

    except sr.RequestError as error:

        _set_internet_status(False)
        _hud_update(stt_mode="Offline - Whisper")

        logger.warning(
            "Google STT unavailable: %s. Switching to Whisper.",
            error
        )

        return _recognize_with_whisper(
            audio
        )

    except (TimeoutError, socket.timeout, OSError) as error:

        # Network transitions (especially immediately after Jarvis
        # turns Wi-Fi off) can surface as raw socket/timeout errors
        # instead of SpeechRecognition.RequestError. These are normal
        # fallback events, not crashes, so do not print a traceback.
        _set_internet_status(False)
        _hud_update(stt_mode="Offline - Whisper")

        logger.warning(
            "Google STT network failure (%s). Switching to Whisper.",
            type(error).__name__
        )

        return _recognize_with_whisper(
            audio
        )

    except Exception as error:

        # Recognition failures must never flood the terminal with a
        # traceback. Keep one concise warning and continue offline.
        _set_internet_status(False)
        _hud_update(stt_mode="Offline - Whisper")

        logger.warning(
            "Google STT failed (%s). Switching to Whisper.",
            type(error).__name__
        )

        return _recognize_with_whisper(
            audio
        )


# =========================================================
# PUBLIC LISTEN FUNCTION
#
# Other project files still simply call:
#
# listen()
# =========================================================

def listen():

    started = (
        time.perf_counter()
    )


    # =====================================================
    # SELECT PRIMARY ENGINE
    # =====================================================

    online = (
        has_internet()
    )


    if online:

        backend_name = (
            "Online - Google"
        )

    else:

        backend_name = (
            "Offline - Whisper"
        )


    _wait_until_speech_finishes()

    _hud_update(
        stt_mode=backend_name,
        core_state="LISTENING",
        message="Listening for your command.",
    )

    # =====================================================
    # RECORD AUDIO ONCE
    # =====================================================

    audio = (
        _capture_audio(
            backend_name
        )
    )


    if audio is None:

        logger.info(
            (
                "STT cycle ended without speech | "
                "total=%.2f sec"
            ),
            (
                time.perf_counter()
                - started
            )
        )


        return ""


    # =====================================================
    # RECOGNIZE
    # =====================================================

    if online:

        text = (
            _recognize_with_groq_whisper(audio) or _recognize_with_google(audio)
        )


    else:

        text = (
            _recognize_with_whisper(
                audio
            )
        )


    # =====================================================
    # NOTHING UNDERSTOOD
    # =====================================================

    if not text:

        # Stay quiet on silence/noise/unusable speech. Repeating
        # "Samajh nahi aaya" made the assistant feel noisy and could
        # itself trigger another listening cycle in speaker-heavy rooms.
        # The event remains available in logs for diagnostics.
        logger.info(
            (
                "STT produced no usable text | "
                "total=%.2f sec"
            ),
            (
                time.perf_counter()
                - started
            )
        )

        return ""


    # =====================================================
    # SUCCESS
    # =====================================================

    print(
        f"Tum : {text}"
    )


    logger.info(
        (
            "STT complete | primary=%s | "
            "total=%.2f sec | text_length=%d"
        ),
        (
            "Google"
            if online
            else "Whisper"
        ),
        (
            time.perf_counter()
            - started
        ),
        len(text)
    )


    text = _flush_and_filter_self_echo(_filter_media_echo(text))
    text = _normalize_stt_mishearings(text)
    return text

def _flush_and_filter_self_echo(text: str) -> str:
    """Drop a recent TTS echo or remove its leading words before routing."""
    if not text:
        return ""
    from .speak import last_spoken

    said, spoken_at = last_spoken()
    if (
        not said
        or not spoken_at
        or time.monotonic() - spoken_at > get_stt_echo_suppression_window_sec()
    ):
        return text

    threshold = get_stt_echo_match_threshold()
    min_match_chars = get_stt_echo_min_match_chars()
    heard_tokens = list(re.finditer(r"\w+", text.casefold()))
    said_words = re.findall(r"\w+", said.casefold())
    heard_words = [match.group(0) for match in heard_tokens]
    normalized_heard = " ".join(heard_words)
    normalized_said = " ".join(said_words)

    if (
        len(normalized_heard) >= min_match_chars
        and SequenceMatcher(None, normalized_heard, normalized_said, autojunk=False).ratio() >= threshold
    ):
        return ""

    for token_count in range(len(heard_words), 0, -1):
        prefix = heard_words[:token_count]
        normalized_prefix = " ".join(prefix)
        if len(normalized_prefix) < min_match_chars:
            continue
        for start in range(len(said_words) - token_count + 1):
            spoken_chunk = said_words[start:start + token_count]
            if SequenceMatcher(None, prefix, spoken_chunk, autojunk=False).ratio() >= threshold:
                remainder = text[heard_tokens[token_count - 1].end():]
                return re.sub(r"^[^\w]+", "", remainder).strip()
    return text


_STT_FIX_RULES = (
    (re.compile(r"\b(current|this|that|new|next|previous|last|active)\s+tape\b", re.IGNORECASE), r"\1 tab"),
    (re.compile(r"\b(close|open|switch|reopen)\s+(?:the\s+)?tape\b", re.IGNORECASE), r"\1 tab"),
    (re.compile(r"\b(ives|ayus|aayus|aayush)\s+pat[ie]l\b", re.IGNORECASE), "Ayush Patel"),
    (re.compile(r"\bjarvish\b", re.IGNORECASE), "Jarvis"),
    (re.compile(r"\b(open|close|switch\s+to|maximize|minimize|focus)\s*,?\s*not\s+bad\b", re.IGNORECASE), r"\1 notepad"),
    (re.compile(r"\b(world|grandmaster|fide|gotham|gautam|gukesh|magnus|carlsen|anand|play|playing)\s+chase\b", re.IGNORECASE), r"\1 chess"),
    (re.compile(r"\bchase\s+(champion|championship|player|players|game|board|match|tournament|rating|elo|grandmaster|world\s+champion)\b", re.IGNORECASE), r"chess \1"),
    (re.compile(r"\b(?:kukes[-\s]?d|gokestee|gokesh\s*d?)\b", re.IGNORECASE), "Gukesh D"),
)


def _normalize_stt_mishearings(text: str) -> str:
    if not text:
        return ""
    cleaned = text
    for pattern, repl in _STT_FIX_RULES:
        cleaned = pattern.sub(repl, cleaned)
    return cleaned


# =========================================================
# SMART EARS: WAKE WORD STANDBY + ACTIVE FOLLOW-UP WINDOW
# =========================================================

_AWAKE_UNTIL = time.monotonic() + 25.0
_LAST_SEEN_SPOKEN_AT = 0.0
_STANDBY_NOTIFIED = False
_LAST_WAKE_TRIGGERED = False


def _refresh_awake_if_jarvis_spoke() -> None:
    global _AWAKE_UNTIL, _LAST_SEEN_SPOKEN_AT, _STANDBY_NOTIFIED
    try:
        from .speak import last_spoken
        from .smart_ears import AWAKE_WINDOW_SECONDS
        _, spoken_at = last_spoken()
        if spoken_at and spoken_at > _LAST_SEEN_SPOKEN_AT:
            _LAST_SEEN_SPOKEN_AT = spoken_at
            _AWAKE_UNTIL = time.monotonic() + AWAKE_WINDOW_SECONDS
            _STANDBY_NOTIFIED = False
    except Exception:
        pass


def _wait_for_wake_word_audio():
    """Wait quietly in standby until 'Hey Jarvis' is detected. Returns AudioData or None."""
    global _AWAKE_UNTIL, _STANDBY_NOTIFIED, _LAST_WAKE_TRIGGERED
    from .smart_ears import AWAKE_WINDOW_SECONDS, detect_wake_word

    if not _STANDBY_NOTIFIED:
        print('[STANDBY] "Hey Jarvis" bolo...')
        _hud_update(
            core_state="STANDBY",
            message='Standby mode. Say "Hey Jarvis" to wake.',
        )
        _STANDBY_NOTIFIED = True

    if not _start_background_mic():
        return None

    try:
        ts, audio = _audio_q.get(timeout=LISTEN_TIMEOUT_SECONDS)
    except _bg_queue_mod.Empty:
        return None

    if time.monotonic() - ts > _AUDIO_MAX_AGE_SECONDS:
        return None

    detected, score = detect_wake_word(audio, SAMPLE_RATE)
    logger.info("Wake word check | detected=%s | score=%.3f", detected, score)
    if not detected:
        return None

    _AWAKE_UNTIL = time.monotonic() + AWAKE_WINDOW_SECONDS
    _STANDBY_NOTIFIED = False
    _LAST_WAKE_TRIGGERED = True
    _hud_update(
        core_state="LISTENING",
        message="Wake word detected. Listening...",
    )
    print(f"[WAKE] Hey Jarvis detected! (score={score:.2f})")
    return audio


_orig_capture_audio = _capture_audio
_orig_listen = listen


def _smart_capture_audio(backend_name=None):
    global _LAST_WAKE_TRIGGERED
    _LAST_WAKE_TRIGGERED = False
    _refresh_awake_if_jarvis_spoke()
    try:
        from .smart_ears import wake_word_available
        if wake_word_available() and time.monotonic() > _AWAKE_UNTIL:
            return _wait_for_wake_word_audio()
    except Exception:
        pass
    return _orig_capture_audio(backend_name)


def _smart_ears_listen_wrapped():
    global _AWAKE_UNTIL, _STANDBY_NOTIFIED
    text = _orig_listen()
    if not text:
        return ""
    try:
        from .smart_ears import AWAKE_WINDOW_SECONDS, strip_wake_prefix
        _AWAKE_UNTIL = time.monotonic() + AWAKE_WINDOW_SECONDS
        _STANDBY_NOTIFIED = False
        cleaned = strip_wake_prefix(text)
        if _LAST_WAKE_TRIGGERED and not cleaned:
            # User only said "Hey Jarvis" ? acknowledge and immediately listen for command
            try:
                from .speak import speak
                speak("Ji, boliye?")
            except Exception:
                print("Jarvis : Ji, boliye?")
            return ""
        if cleaned:
            return cleaned
    except Exception:
        pass
    return text


_capture_audio = _smart_capture_audio
listen = _smart_ears_listen_wrapped
