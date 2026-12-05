"""Lightweight CPU-only Silero VAD and openWakeWord ('hey_jarvis') helpers.

Designed to degrade gracefully when optional packages are not installed.
"""
from __future__ import annotations

import logging
import os
import re
import threading
import numpy as np

logger = logging.getLogger(__name__)

_VAD_LOCK = threading.Lock()
_VAD_MODEL = None
_VAD_FAILED = False

_OWW_LOCK = threading.Lock()
_OWW_MODEL = None
_OWW_FAILED = False

WAKE_WORD_ENABLED = os.environ.get("JARVIS_WAKE_WORD", "1").strip().lower() not in {"0", "false", "off", "no"}
WAKE_WORD_THRESHOLD = float(os.environ.get("JARVIS_WAKE_THRESHOLD", "0.32"))
VAD_THRESHOLD = float(os.environ.get("JARVIS_VAD_THRESHOLD", "0.42"))
AWAKE_WINDOW_SECONDS = float(os.environ.get("JARVIS_AWAKE_WINDOW", "20.0"))

_WAKE_PREFIX_RE = re.compile(
    r"^\s*(?:hey|hi|ok|okay|hello|yo)?\s*,?\s*jarvis[h]?\b[\s,.:!?-]*",
    re.IGNORECASE,
)


def _get_vad():
    global _VAD_MODEL, _VAD_FAILED
    if _VAD_MODEL is not None or _VAD_FAILED:
        return _VAD_MODEL
    with _VAD_LOCK:
        if _VAD_MODEL is not None or _VAD_FAILED:
            return _VAD_MODEL
        try:
            from silero_vad import load_silero_vad
            _VAD_MODEL = load_silero_vad(onnx=True)
            logger.info("Silero VAD (ONNX CPU) loaded.")
        except Exception as exc:
            _VAD_FAILED = True
            logger.warning("Silero VAD unavailable, using energy gate only: %s", exc)
    return _VAD_MODEL


def has_human_speech(waveform: np.ndarray, sample_rate: int = 16000) -> bool:
    """Return True if Silero VAD detects speech in float32 [-1, 1] waveform (fail-open if unavailable)."""
    if waveform is None or waveform.size == 0:
        return False
    vad = _get_vad()
    if vad is None:
        return True
    try:
        import torch
        from silero_vad import get_speech_timestamps
        tensor = torch.from_numpy(np.asarray(waveform, dtype=np.float32).copy())
        with _VAD_LOCK:
            segments = get_speech_timestamps(
                tensor,
                vad,
                sampling_rate=sample_rate,
                threshold=VAD_THRESHOLD,
                min_speech_duration_ms=160,
            )
        return len(segments) > 0
    except Exception as exc:
        logger.debug("Silero VAD check skipped: %s", exc)
        return True


def _get_wake_model():
    global _OWW_MODEL, _OWW_FAILED
    if not WAKE_WORD_ENABLED or _OWW_MODEL is not None or _OWW_FAILED:
        return _OWW_MODEL
    with _OWW_LOCK:
        if _OWW_MODEL is not None or _OWW_FAILED:
            return _OWW_MODEL
        try:
            from openwakeword.model import Model
            _OWW_MODEL = Model(wakeword_models=["hey_jarvis"], inference_framework="onnx")
            logger.info("openWakeWord ('hey_jarvis' ONNX CPU) loaded.")
        except Exception as exc:
            _OWW_FAILED = True
            logger.warning("openWakeWord unavailable, running in continuous listen mode: %s", exc)
    return _OWW_MODEL


def wake_word_available() -> bool:
    return WAKE_WORD_ENABLED and (_get_wake_model() is not None)


def detect_wake_word(audio, sample_rate: int = 16000) -> tuple[bool, float]:
    """Scan SpeechRecognition AudioData for 'hey_jarvis'. Returns (detected, peak_score)."""
    model = _get_wake_model()
    if model is None or audio is None:
        return True, 1.0
    try:
        raw = audio.get_raw_data(convert_rate=sample_rate, convert_width=2)
        pcm = np.frombuffer(raw, dtype=np.int16)
        if pcm.size == 0:
            return False, 0.0
        # Pad 400ms trailing silence so short "Hey Jarvis" clips flush through feature buffers
        padded = np.concatenate([pcm, np.zeros(6400, dtype=np.int16)])
        chunk = 1280
        peak = 0.0
        with _OWW_LOCK:
            model.reset()
            for start in range(0, padded.size - chunk + 1, chunk):
                preds = model.predict(padded[start : start + chunk])
                for score in preds.values():
                    val = float(score)
                    if val > peak:
                        peak = val
            model.reset()
        return (peak >= WAKE_WORD_THRESHOLD), peak
    except Exception as exc:
        logger.debug("Wake word inference failed: %s", exc)
        return True, 1.0


def strip_wake_prefix(text: str) -> str:
    """Remove leading 'Hey Jarvis' wake phrase so the rest of the command runs cleanly."""
    if not text:
        return ""
    return _WAKE_PREFIX_RE.sub("", text).strip()
