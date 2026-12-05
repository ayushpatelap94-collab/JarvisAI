import os
import logging


# =========================================================
# CONFIG
# =========================================================

SAMPLE_RATE = 16000

PROFILE_PATH = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        "..",
        "voice_profile.npy"
    )
)

SIMILARITY_THRESHOLD = 0.75


# =========================================================
# LOGGER
# =========================================================

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    logger = logging.getLogger(__name__)


# =========================================================
# LAZY-LOADED LIBRARIES
#
# Heavy voice-recognition libraries are NOT loaded when
# Jarvis starts. They are loaded only when voice auth is
# actually required.
# =========================================================

_np = None
_sd = None
_VoiceEncoder = None
_preprocess_wav = None
_encoder = None


def _load_dependencies():

    global _np
    global _sd
    global _VoiceEncoder
    global _preprocess_wav

    if (
        _np is not None
        and _sd is not None
        and _VoiceEncoder is not None
        and _preprocess_wav is not None
    ):
        return True

    try:

        import numpy as np
        import sounddevice as sd

        from resemblyzer import (
            VoiceEncoder,
            preprocess_wav
        )

        _np = np
        _sd = sd
        _VoiceEncoder = VoiceEncoder
        _preprocess_wav = preprocess_wav

        return True

    except Exception:

        logger.exception(
            "Voice authentication dependencies "
            "could not be loaded"
        )

        return False


# =========================================================
# ENCODER
# =========================================================

def _get_encoder():

    global _encoder

    if not _load_dependencies():
        return None

    if _encoder is None:

        print(
            "Loading voice recognition model "
            "(first time only)..."
        )

        logger.info(
            "Loading voice recognition model"
        )

        _encoder = _VoiceEncoder()

    return _encoder


# =========================================================
# RECORD AUDIO
# =========================================================

def _record(duration_seconds):

    if not _load_dependencies():
        return None

    try:

        audio = _sd.rec(
            int(
                duration_seconds
                * SAMPLE_RATE
            ),
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32"
        )

        _sd.wait()

        return audio.flatten()

    except Exception:

        logger.exception(
            "Voice authentication recording failed"
        )

        return None


# =========================================================
# AUDIO VALIDATION
# =========================================================

def _audio_is_valid(audio):

    if audio is None:
        return False

    if len(audio) == 0:
        return False

    try:

        rms = float(
            _np.sqrt(
                _np.mean(
                    _np.square(audio)
                )
            )
        )

        logger.info(
            "Voice authentication RMS: %.5f",
            rms
        )

        # Extremely low audio generally means silence,
        # unavailable microphone, or failed capture.
        if rms < 0.001:

            print(
                "Voice verification audio was too quiet."
            )

            return False

        return True

    except Exception:

        logger.exception(
            "Could not validate voice audio"
        )

        return False


# =========================================================
# PROFILE STATUS
# =========================================================

def has_voice_profile():

    return os.path.isfile(
        PROFILE_PATH
    )


# =========================================================
# ENROLL VOICE
# =========================================================

def enroll_voice():

    if not _load_dependencies():

        print(
            "Voice authentication libraries "
            "are unavailable."
        )

        return False

    encoder = _get_encoder()

    if encoder is None:
        return False

    embeddings = []

    phrases = [
        "Hello Jarvis, this is my voice.",
        "I am the owner of this device.",
        "Confirm this action, Jarvis."
    ]

    print("=" * 50)
    print("VOICE ENROLLMENT")
    print(
        "You'll record 3 short phrases, "
        "5 seconds each."
    )
    print("=" * 50)

    for i, phrase in enumerate(
        phrases,
        start=1
    ):

        input(
            f"\n[{i}/3] Say something like: "
            f"\"{phrase}\"\n"
            "Press ENTER when ready, then speak..."
        )

        print(
            "Recording (5 seconds)..."
        )

        audio = _record(5)

        if not _audio_is_valid(
            audio
        ):

            print(
                "Recording failed or was too quiet."
            )

            logger.warning(
                "Voice enrollment recording %s invalid",
                i
            )

            return False

        try:

            wav = _preprocess_wav(
                audio,
                source_sr=SAMPLE_RATE
            )

            embedding = (
                encoder.embed_utterance(
                    wav
                )
            )

            embeddings.append(
                embedding
            )

            print("Got it.")

        except Exception:

            logger.exception(
                "Voice enrollment embedding failed"
            )

            print(
                "Voice enrollment failed."
            )

            return False

    try:

        profile = _np.mean(
            embeddings,
            axis=0
        )

        profile_norm = (
            _np.linalg.norm(
                profile
            )
        )

        if (
            not _np.isfinite(
                profile
            ).all()
            or profile_norm == 0
        ):

            logger.error(
                "Generated voice profile is invalid"
            )

            return False

        temp_path = (
            PROFILE_PATH
            + ".tmp.npy"
        )

        _np.save(
            temp_path,
            profile
        )

        os.replace(
            temp_path,
            PROFILE_PATH
        )

        logger.info(
            "Voice profile enrolled successfully"
        )

        print(
            "\nVoice profile saved successfully."
        )

        print(
            f"Saved to: {PROFILE_PATH}"
        )

        return True

    except Exception:

        logger.exception(
            "Could not save voice profile"
        )

        print(
            "Could not save voice profile."
        )

        return False


# =========================================================
# VERIFY VOICE
#
# SECURITY RULE:
#
# Missing profile -> False
# Technical error -> False
# Bad recording -> False
#
# Sensitive commands must FAIL CLOSED.
# =========================================================

def verify_voice(
    duration_seconds=3
):

    if not has_voice_profile():

        print(
            "No voice profile enrolled."
        )

        logger.warning(
            "Voice verification denied because "
            "no voice profile exists"
        )

        return False

    if not _load_dependencies():

        logger.error(
            "Voice verification denied because "
            "dependencies are unavailable"
        )

        return False

    try:

        profile = _np.load(
            PROFILE_PATH,
            allow_pickle=False
        )

    except Exception:

        logger.exception(
            "Could not load voice profile"
        )

        return False

    try:

        if (
            not _np.isfinite(
                profile
            ).all()
        ):

            logger.error(
                "Voice profile contains invalid values"
            )

            return False

        profile_norm = (
            _np.linalg.norm(
                profile
            )
        )

        if profile_norm == 0:

            logger.error(
                "Voice profile has zero norm"
            )

            return False

    except Exception:

        logger.exception(
            "Voice profile validation failed"
        )

        return False

    encoder = _get_encoder()

    if encoder is None:

        return False

    print(
        "Recording voice for verification..."
    )

    audio = _record(
        duration_seconds
    )

    if not _audio_is_valid(
        audio
    ):

        logger.warning(
            "Voice verification denied due "
            "to invalid audio"
        )

        return False

    try:

        wav = _preprocess_wav(
            audio,
            source_sr=SAMPLE_RATE
        )

        embedding = (
            encoder.embed_utterance(
                wav
            )
        )

        embedding_norm = (
            _np.linalg.norm(
                embedding
            )
        )

        if embedding_norm == 0:

            logger.error(
                "Voice embedding has zero norm"
            )

            return False

        similarity = float(
            _np.dot(
                profile,
                embedding
            )
            /
            (
                profile_norm
                * embedding_norm
            )
        )

        print(
            f"Voice match score: "
            f"{similarity:.2f}"
        )

        logger.info(
            "Voice match score: %.4f",
            similarity
        )

        matched = (
            similarity
            >= SIMILARITY_THRESHOLD
        )

        if matched:

            logger.info(
                "Voice verification successful"
            )

        else:

            logger.warning(
                "Voice verification failed"
            )

        return matched

    except Exception:

        logger.exception(
            "Voice verification processing failed"
        )

        return False