import ctypes
import logging
import re
import threading
import time

import pyttsx3

from .config_loader import (
    get_assistant_name,
    get_stt_post_tts_cooldown_sec,
    get_tts_interrupt_key,
    get_tts_interrupt_poll_sec,
    get_tts_max_sentences,
    get_tts_max_spoken_chars,
    get_tts_rate,
    get_tts_overflow_suffix,
)
from .jarvis_state import (
    set_state,
    STANDBY,
    SPEAKING,
    ERROR,
)

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    logger = logging.getLogger(__name__)


_speak_lock = threading.Lock()
_speech_state_lock = threading.Lock()
_is_speaking = False
_current_engine = None
_last_spoken_text = ""
_last_spoken_at = 0.0
_interrupt_requested = threading.Event()


def is_speaking():
    with _speech_state_lock:
        return _is_speaking


def cooldown_remaining():
    with _speech_state_lock:
        if _is_speaking or not _last_spoken_at:
            return 0.0
        return max(
            0.0,
            get_stt_post_tts_cooldown_sec() - (time.monotonic() - _last_spoken_at),
        )


def last_spoken():
    with _speech_state_lock:
        return _last_spoken_text, _last_spoken_at


def clean_markdown(text):
    cleaned_lines = []
    for raw_line in str(text or "").splitlines():
        line = re.sub(r"^\s{0,3}#{1,6}\s*", "", raw_line)
        line = re.sub(r"^\s*(?:[-+*]\s+|\d+[.)]\s+)", "", line)
        line = line.replace("`", "")
        line = re.sub(r"\*{1,3}", "", line).strip()
        if line:
            cleaned_lines.append(line)
    return "\n".join(cleaned_lines)


def _concise_text(text):
    max_chars = get_tts_max_spoken_chars()
    max_sentences = get_tts_max_sentences()
    sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", text)
        if sentence.strip()
    ]
    if len(text) <= max_chars and len(sentences) <= max_sentences:
        return text

    suffix = clean_markdown(get_tts_overflow_suffix()).replace("\n", " ").strip()
    suffix_sentences = [
        sentence.strip()
        for sentence in re.split(r"(?<=[.!?])\s+", suffix)
        if sentence.strip()
    ][:max_sentences]
    suffix = " ".join(suffix_sentences)
    if len(suffix) > max_chars:
        suffix = suffix[:max_chars].rstrip()
    body_sentence_limit = max_sentences - len(suffix_sentences)
    body = " ".join(sentences[:body_sentence_limit])
    separator = " " if body and suffix else ""
    body_budget = max_chars - len(suffix) - len(separator)
    if len(body) > body_budget:
        body = body[:body_budget].rsplit(" ", 1)[0].rstrip(" ,;:-")
    return f"{body}{separator}{suffix}".strip()


def _virtual_key_code():
    import win32con

    key_name = get_tts_interrupt_key().strip().upper()
    if key_name == "ESC":
        key_name = "ESCAPE"
    key_name = key_name.replace("-", "_").replace(" ", "_")
    virtual_key = getattr(win32con, f"VK_{key_name}", None)
    if virtual_key is None:
        raise ValueError(f"Unsupported TTS interrupt key configured: {key_name}")
    return virtual_key


def _interrupt_key_is_pressed(virtual_key):
    user32 = ctypes.windll.user32
    user32.GetAsyncKeyState.restype = ctypes.c_short
    return user32.GetAsyncKeyState(virtual_key) < 0


def stop_speaking():
    with _speech_state_lock:
        engine = _current_engine
        active = _is_speaking
    if not active:
        return False

    _interrupt_requested.set()
    return True



import asyncio
import os
import tempfile

# Voice options:
# "en-GB-RyanNeural"   -> British Jarvis Style (Default)
# "en-IN-PrabhatNeural" -> Indian English Male
# "en-US-AndrewNeural"  -> Natural US Male
EDGE_TTS_VOICE = os.environ.get("JARVIS_VOICE", "hi-IN-MadhurNeural")
EDGE_TTS_RATE = os.environ.get("JARVIS_VOICE_RATE", "-6%")
EDGE_TTS_PITCH = os.environ.get("JARVIS_VOICE_PITCH", "-12Hz")


def _speak_edge_tts(text: str, virtual_key) -> bool:
    """Speak using Microsoft Neural Voice via edge-tts + pygame. Returns True on success."""
    try:
        import edge_tts
        import pygame
    except ImportError:
        return False

    tmp_path = None
    try:
        fd, tmp_path = tempfile.mkstemp(prefix="jarvis_tts_", suffix=".mp3")
        os.close(fd)

        async def _generate():
            comm = edge_tts.Communicate(text, voice=EDGE_TTS_VOICE, rate=EDGE_TTS_RATE, pitch=EDGE_TTS_PITCH)
            await comm.save(tmp_path)

        asyncio.run(_generate())

        if not pygame.mixer.get_init():
            pygame.mixer.init()

        pygame.mixer.music.load(tmp_path)
        pygame.mixer.music.play()

        while pygame.mixer.music.get_busy():
            if _interrupt_requested.is_set() or (
                virtual_key is not None and _interrupt_key_is_pressed(virtual_key)
            ):
                _interrupt_requested.set()
                pygame.mixer.music.stop()
                break
            time.sleep(get_tts_interrupt_poll_sec())

        pygame.mixer.music.unload()
        return True
    except Exception as exc:
        logger.warning("edge-tts unavailable, falling back to pyttsx3: %s", exc)
        return False
    finally:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def _create_engine():
    engine = pyttsx3.init()
    engine.setProperty("rate", get_tts_rate())

    try:
        voices = engine.getProperty("voices")
        for voice in voices:
            if "david" in voice.name.lower():
                engine.setProperty("voice", voice.id)
                break
    except Exception:
        logger.exception("Could not inspect available TTS voices")

    return engine


def speak(text):
    global _is_speaking, _current_engine, _last_spoken_text, _last_spoken_at

    text = clean_markdown(text).strip()
    if not text:
        return
    text = _concise_text(text)

    with _speak_lock:
        engine = None
        loop_started = False
        utterance_started = False

        with _speech_state_lock:
            _is_speaking = True
            _current_engine = None
        _interrupt_requested.clear()

        try:
            set_state(SPEAKING, f"{get_assistant_name()} is speaking...")
            try:
                virtual_key = _virtual_key_code()
            except Exception:
                logger.exception("Could not resolve the configured TTS interrupt key")
                virtual_key = None

            utterance_started = True
            if not (os.environ.get("JARVIS_TTS_ENGINE", "pyttsx3").strip().lower() == "edge" and _speak_edge_tts(text, virtual_key)):
                engine = _create_engine()
                with _speech_state_lock:
                    _current_engine = engine
                engine.say(text)
                engine.startLoop(False)
                loop_started = True
                while engine.isBusy():
                    if _interrupt_requested.is_set() or (
                        virtual_key is not None and _interrupt_key_is_pressed(virtual_key)
                    ):
                        _interrupt_requested.set()
                        engine.stop()
                        break
                    engine.iterate()
                    time.sleep(get_tts_interrupt_poll_sec())

            set_state(STANDBY, "Waiting for your command.")

        except Exception:
            logger.exception("Speech output failed")
            set_state(ERROR, "Speech output failed.")

        finally:
            if engine is not None:
                try:
                    engine.stop()
                except Exception:
                    logger.exception("Could not cleanly stop the TTS engine")
                if loop_started:
                    try:
                        engine.endLoop()
                    except Exception:
                        logger.exception("Could not cleanly end the TTS event loop")

            with _speech_state_lock:
                if utterance_started:
                    _last_spoken_text = text
                    _last_spoken_at = time.monotonic()
                _current_engine = None
                _is_speaking = False
