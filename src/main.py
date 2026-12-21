from .timing_log import mark
from .config_loader import (
    get_assistant_name,
    get_owner_name,
    get_wake_ack_reply,
    get_wake_prefixes,
)
from .camera_utils import prewarm as _prewarm_camera
_prewarm_camera()
mark("main.py started; camera prewarm launched")
import atexit
import json
import os
import re
import sys
import time


# =========================================================
# WINDOWED MODE SAFETY
# =========================================================

def _ensure_stdio():

    if sys.stdout is not None and sys.stderr is not None:
        return

    log_dir = os.path.abspath(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "logs"
        )
    )

    os.makedirs(
        log_dir,
        exist_ok=True
    )

    console_log = open(
        os.path.join(
            log_dir,
            "console.log"
        ),
        "a",
        encoding="utf-8",
        buffering=1
    )

    if sys.stdout is None:
        sys.stdout = console_log

    if sys.stderr is None:
        sys.stderr = console_log


_ensure_stdio()


# =========================================================
# LOGGING
# =========================================================

from .logger_config import (
    get_logger,
    install_global_exception_hooks
)
from .version import VERSION, DISPLAY_VERSION
from .build_identity import runtime_identity

install_global_exception_hooks()

logger = get_logger(__name__)


# =========================================================
# CRITICAL IMPORTS
# =========================================================

try:

    import psutil

    from src.llm_client import fast_chat as chat

    from .speak import clean_markdown, speak
    from .listen import listen, preload_whisper_async
    from .commands import execute_command
    from .ai_executor import ai_execute
    from .security_guardian import (
        start_security_guardian,
        stop_security_guardian,
        pop_security_alerts,
    )
    from .legacy_migration import prepare_legacy_snapshot
    from .memory_core import (
        initialize_memory,
        remember as memory_remember,
        forget as memory_forget,
        update as memory_update,
        summary as memory_summary,
        list_memories as memory_list,
        search_summary as memory_search_summary,
        memory_status as memory_core_status,
        build_relevant_context as memory_relevant_context,
        context_summary as memory_context_summary,
        answer_personal_question as memory_personal_question,
    )
    from .scheduler_core import (
        initialize_scheduler,
        handle_scheduler_command,
        pop_due_notifications,
    )
    from .routine_core import (
        initialize_routines,
        handle_routine_command,
    )
    from .app_intelligence import ensure_app_inventory
    from .system_intelligence import (
        start_system_intelligence,
        stop_system_intelligence,
    )
    from .phone_bridge import (
        start_phone_bridge,
        stop_phone_bridge,
        pop_phone_alerts,
    )
    from .performance_metrics import record_latency
    from .jarvis_state import (
        set_state,
        STANDBY,
        LISTENING,
        PROCESSING,
        EXECUTING,
        ERROR,
        OFFLINE,
    )
    from .hud_bridge import (
        initialize_hud_state,
        update_runtime as hud_update,
        publish_face_event,
        ingest_verified_command,
        record_action as hud_record_action,
        launch_hud,
        stop_hud,
        set_mode as hud_set_mode,
        start_live_telemetry,
        stop_live_telemetry,
    )

except Exception:

    logger.exception(
        "Critical startup import failed"
    )

    raise


# =========================================================
# CONSTANTS
# =========================================================

MODEL = "qwen3:8b"

MAX_HISTORY_MESSAGES = 8

BASE_DIR = os.path.dirname(__file__)

PROJECT_ROOT = os.path.abspath(
    os.path.join(
        BASE_DIR,
        ".."
    )
)

MEMORY_FILE = os.path.join(
    BASE_DIR,
    "memory.json"
)

CONVERSATION_FILE = os.path.join(
    BASE_DIR,
    "conversation_history.json"
)

LOCK_FILE = os.path.join(
    PROJECT_ROOT,
    "jarvis.lock"
)

_HUD_PROCESS = None


# =========================================================
# DUPLICATE INSTANCE PROTECTION
# =========================================================

def _current_lock_record():

    try:
        created = float(psutil.Process(os.getpid()).create_time())
    except Exception:
        created = 0.0

    return {
        "pid": int(os.getpid()),
        "create_time": created,
        "project_root": PROJECT_ROOT,
        "argv": list(sys.argv),
        "written_at": time.time(),
    }


def _read_lock_record():

    try:
        with open(LOCK_FILE, "r", encoding="utf-8") as file:
            raw = file.read().strip()
    except Exception:
        return None

    if not raw:
        return None

    # Backward compatibility with the old PID-only lock format.
    try:
        return {"pid": int(raw), "legacy": True}
    except Exception:
        pass

    try:
        record = json.loads(raw)
        if not isinstance(record, dict):
            return None
        record["pid"] = int(record.get("pid") or 0)
        return record
    except Exception:
        return None


def _lock_record_is_live(record):

    if not isinstance(record, dict):
        return False

    pid = int(record.get("pid") or 0)
    if pid <= 0:
        return False

    if pid == os.getpid():
        return True

    try:
        process = psutil.Process(pid)
        if not process.is_running():
            return False

        expected_created = float(record.get("create_time") or 0.0)
        if expected_created > 0:
            actual_created = float(process.create_time())
            # A reused Windows PID must not block Jarvis.
            if abs(actual_created - expected_created) > 1.0:
                return False
            return True

        # Legacy PID-only locks need an identity check because Windows can reuse
        # PIDs. Only another Python process actually running src.main counts.
        try:
            cmdline = " ".join(process.cmdline()).lower()
        except Exception:
            cmdline = ""

        project = PROJECT_ROOT.lower().replace("/", "\\")
        cmdline_norm = cmdline.replace("/", "\\")
        return (
            "src.main" in cmdline_norm
            or ("main.py" in cmdline_norm and project in cmdline_norm)
        )

    except (psutil.NoSuchProcess, psutil.ZombieProcess):
        return False
    except psutil.AccessDenied:
        # If the lock has a strong creation-time identity but Windows denies
        # further inspection, fail safe and treat it as live.
        return bool(record.get("create_time"))
    except Exception:
        logger.exception("Failed while validating Jarvis lock identity")
        return False


def _already_running():

    if not os.path.exists(LOCK_FILE):
        return False

    record = _read_lock_record()
    return _lock_record_is_live(record)


def _claim_instance_lock():
    """Atomically claim the single-instance lock.

    The old V16.3.6 flow checked the lock and wrote it in two separate steps,
    leaving a small race where simultaneous launches could both continue.
    This uses O_EXCL and removes only a verified-stale lock before retrying.
    """

    payload = json.dumps(_current_lock_record(), ensure_ascii=False, sort_keys=True)

    for _attempt in range(2):
        try:
            fd = os.open(
                LOCK_FILE,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                0o600,
            )
            try:
                os.write(fd, payload.encode("utf-8"))
                try:
                    os.fsync(fd)
                except Exception:
                    pass
            finally:
                os.close(fd)
            return True

        except FileExistsError:
            if _already_running():
                return False
            try:
                os.remove(LOCK_FILE)
            except FileNotFoundError:
                continue
            except Exception:
                logger.exception("Could not remove stale Jarvis lock file")
                return False

        except Exception:
            logger.exception("Could not create Jarvis lock file")
            return False

    return False


def _cleanup_lock_file():

    try:
        if not os.path.exists(LOCK_FILE):
            return

        record = _read_lock_record()
        if not isinstance(record, dict):
            return

        if int(record.get("pid") or 0) != os.getpid():
            return

        expected_created = float(record.get("create_time") or 0.0)
        if expected_created > 0:
            try:
                actual_created = float(psutil.Process(os.getpid()).create_time())
                if abs(actual_created - expected_created) > 1.0:
                    return
            except Exception:
                return

        os.remove(LOCK_FILE)

    except FileNotFoundError:
        pass
    except Exception:
        logger.exception("Could not remove Jarvis lock file")


atexit.register(_cleanup_lock_file)


def _stop_mic_at_exit():
    try:
        mod = sys.modules.get(f"{__package__}.listen") if __package__ else sys.modules.get("listen")
        if mod is not None and hasattr(mod, "stop_background_mic"):
            mod.stop_background_mic()
    except Exception:
        pass


atexit.register(_stop_mic_at_exit)


# =========================================================
# ATOMIC JSON WRITE
# =========================================================

def _atomic_json_write(
    path,
    data
):

    temp_path = (
        path + ".tmp"
    )

    try:

        with open(
            temp_path,
            "w",
            encoding="utf-8"
        ) as file:

            json.dump(
                data,
                file,
                ensure_ascii=False,
                indent=4
            )

            file.flush()

            os.fsync(
                file.fileno()
            )

        os.replace(
            temp_path,
            path
        )

    except Exception:

        logger.exception(
            "Failed to safely write JSON: %s",
            os.path.basename(path)
        )

        try:

            if os.path.exists(
                temp_path
            ):

                os.remove(
                    temp_path
                )

        except Exception:

            pass

        raise


# =========================================================
# TRUST / BASELINE GUARDS - V11.2
# =========================================================

def _normalize_guard_text(text):
    cleaned = str(text or "").lower().strip()
    cleaned = cleaned.replace("’", "'")
    cleaned = re.sub(r"[^a-z0-9\s'-]+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _looks_like_screen_vision_request(text):
    q = _normalize_guard_text(text)
    if not q:
        return False

    markers = (
        "what is on my screen",
        "what's on my screen",
        "whats on my screen",
        "check my screen",
        "check what is on my screen",
        "look at my screen",
        "look at the screen",
        "see my screen",
        "describe my screen",
        "describe this screen",
        "read my screen",
        "explain my screen",
        "explain this screen",
        "screen pe kya hai",
        "screen par kya hai",
    )

    return any(marker in q for marker in markers)


def _looks_like_unverified_broad_status_request(text):
    q = _normalize_guard_text(text)
    if not q:
        return False

    # Specific status commands are handled by deterministic tools before
    # this guard. Keep these exclusions so future natural aliases can still
    # reach the command router instead of being treated as a broad summary.
    specific_markers = (
        "battery status",
        "battery percentage",
        "wifi status",
        "wi-fi status",
        "bluetooth status",
        "energy saver status",
        "battery saver status",
        "night light status",
        "security status",
        "guardian status",
        "quarantine status",
        "file index status",
        "index status",
    )
    if any(marker in q for marker in specific_markers):
        return False

    broad_exact = {
        "status",
        "good status",
        "system status",
        "pc status",
        "computer status",
        "laptop status",
        "device status",
        "overall status",
        "overall system status",
        "full status",
        "full system status",
        "quick status",
        "show status",
        "show system status",
        "check status",
        "check system status",
        "give me status",
        "give me system status",
    }
    if q in broad_exact:
        return True

    return bool(
        re.fullmatch(
            r"(?:can you |please )?(?:show|check|give|tell me)?\s*"
            r"(?:my )?(?:system|pc|computer|laptop|device)?\s*status",
            q,
        )
    )


def _sanitize_conversation_history(data):
    """Drop only history pairs that could teach the AI to fake live state.

    This is intentionally narrow. It does not delete normal study/chat
    history and does not touch memory.json.
    """
    if not isinstance(data, list):
        return [], False

    cleaned = []
    changed = False
    i = 0

    while i < len(data):
        item = data[i]
        role = str(item.get("role", "")) if isinstance(item, dict) else ""
        content = str(item.get("content", "")) if isinstance(item, dict) else ""

        if role == "user" and (
            _looks_like_screen_vision_request(content)
            or _looks_like_unverified_broad_status_request(content)
        ):
            changed = True
            i += 1
            if i < len(data):
                next_item = data[i]
                if isinstance(next_item, dict) and next_item.get("role") == "assistant":
                    i += 1
            continue

        cleaned.append(item)
        i += 1

    return cleaned, changed


# Preserve the legacy memory/history files once before any cleanup. This is
# read-only preparation for the upcoming SQLite memory migration; the current
# memory.json remains the active memory source in V11.2.
try:
    legacy_snapshot_dir = prepare_legacy_snapshot(BASE_DIR, PROJECT_ROOT)
except Exception:
    legacy_snapshot_dir = None
    logger.exception("Could not prepare V11.2 legacy-memory snapshot")

try:
    _memory_init = initialize_memory(
        legacy_memory_file=MEMORY_FILE,
        legacy_snapshot_dir=legacy_snapshot_dir,
    )
    logger.info(
        "SQLite memory ready | active=%s imported_now=%s db=%s",
        _memory_init.get("active_count"),
        _memory_init.get("imported_now"),
        _memory_init.get("database"),
    )
except Exception:
    logger.exception("Could not initialize Phase 4A SQLite memory")


# =========================================================
# CONVERSATION HISTORY
# =========================================================

def load_conversation_history():

    try:

        with open(
            CONVERSATION_FILE,
            "r",
            encoding="utf-8"
        ) as file:

            data = json.load(
                file
            )

        if isinstance(
            data,
            list
        ):

            sanitized, changed = _sanitize_conversation_history(data)

            if changed:
                logger.warning(
                    "Removed untrusted live-state/screen entries from conversation history"
                )
                try:
                    _atomic_json_write(
                        CONVERSATION_FILE,
                        sanitized[-MAX_HISTORY_MESSAGES:]
                    )
                except Exception:
                    logger.exception(
                        "Could not persist sanitized conversation history"
                    )

            return sanitized[
                -MAX_HISTORY_MESSAGES:
            ]

        return []

    except FileNotFoundError:

        return []

    except Exception:

        logger.exception(
            "Could not load conversation history"
        )

        return []


conversation_history = (
    load_conversation_history()
)


def save_conversation_history(
    history
):

    try:

        _atomic_json_write(
            CONVERSATION_FILE,
            history[
                -MAX_HISTORY_MESSAGES:
            ]
        )

    except Exception:

        pass


def add_to_history(
    role,
    content
):

    conversation_history.append(
        {
            "role": role,
            "content": content
        }
    )

    while (
        len(conversation_history)
        > MAX_HISTORY_MESSAGES
    ):

        conversation_history.pop(
            0
        )

    save_conversation_history(
        conversation_history
    )


# =========================================================
# PHASE 4A SQLITE MEMORY WRAPPERS
# =========================================================

def add_memory(text):
    return memory_remember(text)


def forget_memory(text):
    return memory_forget(text)


def get_memory_summary():
    return memory_summary()


def personal_question(question):
    return memory_personal_question(question)


# =========================================================
# SYSTEM PROMPT
# =========================================================

# Track the immediately previous *actual user utterance* for Phase 4B
# follow-up resolution. This is session-only context and is never saved as
# long-term memory. It deliberately includes deterministic-memory turns,
# because those turns do not get appended to conversation_history.
_session_last_user_question = ""
_session_previous_user_question = ""


def _last_user_question_for_memory():
    if _session_previous_user_question:
        return _session_previous_user_question

    # Fallback for startup / older saved conversational history.
    for item in reversed(conversation_history):
        if isinstance(item, dict) and item.get("role") == "user":
            return str(item.get("content", "")).strip()
    return ""


def _is_short_followup(question):
    """Return True only for genuinely ambiguous short follow-up phrases."""
    q = re.sub(r"[^a-z0-9\s']+", " ", str(question or "").lower())
    q = re.sub(r"\s+", " ", q).strip()

    exact = {
        "what about that",
        "what about it",
        "and that",
        "and what about that",
        "tell me more",
        "tell me more about that",
        "more about that",
        "explain that",
        "explain it",
        "why is that",
        "how about that",
        "what else",
    }
    if q in exact:
        return True

    # Keep this deliberately narrow. We do not want a normal new question to
    # inherit an unrelated previous topic just because it contains a pronoun.
    return bool(re.fullmatch(r"(?:what|how) about (?:that|it)", q))


def _followup_anchor_for_prompt(question):
    if not _is_short_followup(question):
        return ""
    return _last_user_question_for_memory()


def build_system_prompt(question=""):
    owner_name = get_owner_name()
    # Phase 4B uses smart, bounded retrieval. The complete memory database is
    # never placed in the prompt. Short follow-ups may use only the immediately
    # previous user topic to improve retrieval.
    previous_user_question = _last_user_question_for_memory()
    memory_text = memory_relevant_context(
        question,
        limit=6,
        previous_user_question=previous_user_question,
    )

    followup_anchor = _followup_anchor_for_prompt(question)
    if followup_anchor:
        followup_text = (
            "CURRENT FOLLOW-UP CONTEXT:\n"
            f"The user's immediately previous topic was: {followup_anchor}\n"
            "The current message is a short follow-up. Treat words such as "
            "'that' or 'it' as referring to this immediately previous topic, "
            "unless the current message clearly names a different subject.\n"
        )
    else:
        followup_text = ""

    return f"""
You are {get_assistant_name()}, {owner_name}'s personal AI assistant.

RELEVANT LONG-TERM MEMORY:
{memory_text}

{followup_text}
PERSONALIZATION RULES - PHASE 4B:
1. Use only the relevant memories above when they genuinely improve the answer.
2. Apply memories naturally; do not recite or mention the memory system unless {owner_name} asks.
3. For advice, planning, recommendations, or comparisons, combine relevant memory with reasoning instead of merely repeating a stored fact.
4. If the retrieved memory does not answer the question, say what is missing rather than inventing personal details.
5. Do not treat conversation history as permanent memory.
6. A stored preference is a preference, not an instruction to fabricate facts or bypass safety.

CORE RULES:
7. Give concise, natural answers, normally one or two sentences.
8. Keep routine answers under 50 words unless {owner_name} asks for detail.
9. Never mention Qwen, Alibaba, or Ollama.
10. Always maintain your identity as JarvisAI created by Ayush Patel, with active microphone hearing and spoken voice output.
11. Never invent facts. If unsure, say so.
12. Use conversation history for follow-up questions.

ACTION SAFETY:
13. You are JarvisAI's live voice conversation brain; Windows OS actions are executed by Jarvis's deterministic tools.
14. Never claim that you opened, closed, switched, minimized, maximized, changed, copied, moved, deleted, created, saved, completed, quarantined, restored, or toggled anything unless a deterministic Jarvis tool actually returned that verified result for the current request.
15. Never invent live computer state such as battery, charging, Wi-Fi, Bluetooth, Energy Saver, volume, brightness, open windows, files, notes, to-dos, reminders, timers, alarms, scheduled items, saved routines, routine steps, routine run results, quarantine contents, or security alerts. If a deterministic tool did not provide the state, say you cannot verify it.
16. Never claim that a link or file is safe, malicious, scanned, or verified unless Security Guardian returned that result.
17. Screen Vision requires running the grounded vision tool (for example, "analyze my screen"). Never claim to see, read, inspect, or describe the current screen unless a verified vision result was supplied in this turn.
18. Never provide a combined live-system status from memory or conversation history. Live computer state must come from deterministic tools in the current request.

REGIONAL DEFAULT:
- Default country and region is India (Indian context, INR, IST, Indian public figures and laws) for ambiguous local queries like "our prime minister", unless another country is explicitly named.

LANGUAGE MODE - PHASE 4B:
19. Understand English, Hindi, and Hinglish input.
20. Mirror the user's language: reply in crisp English for English input, and natural Roman Hinglish (never Devanagari) for Hindi/Hinglish input.
21. Never output Devanagari script.
22. Keep spoken wording short and natural, especially after routine computer actions.
"""


# =========================================================
# RESPONSE + TTS TIMING
# =========================================================

def _prepare_text_for_speech(text):
    """Keep detailed terminal text, but speak a cleaner version."""
    raw = str(text or "").strip()
    if not raw:
        return ""

    spoken_parts = []
    result_pattern = re.compile(
        r"^(\d+)\.\s+(.+?)\s+[—–-]\s+(?:File|Folder)\s+[—–-]\s+.+$",
        flags=re.IGNORECASE,
    )

    for raw_line in raw.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = result_pattern.match(line)
        if match:
            number, name = match.groups()
            spoken_parts.append(f"Result {number}. {name}.")
        else:
            spoken_parts.append(clean_markdown(line).replace("\n", " "))

    speech = " ".join(spoken_parts)
    speech = speech.replace("%", " percent ")
    speech = speech.replace("&", " and ")
    speech = speech.replace("+", " plus ")
    speech = re.sub(r"[\\/|_,;:]+", " ", speech)
    speech = re.sub(r"[—–]+", " ", speech)
    speech = re.sub(r"[\[\]{}<>`~*#^]+", " ", speech)
    speech = re.sub(r"(?<=\w)\.(?=[A-Za-z0-9]{1,6}\b)", " ", speech)
    speech = re.sub(r"\s+", " ", speech).strip()
    return speech


def respond(
    text
):
    assistant_name = get_assistant_name()

    try:
        hud_update(
            core_state="SPEAKING",
            assistant_text=str(text or ""),
            message=f"{assistant_name} is speaking.",
        )
    except Exception:
        pass

    print(
        f"\n{assistant_name} :"
    )

    print(
        text
    )

    tts_started = (
        time.perf_counter()
    )

    try:
        speech_text = _prepare_text_for_speech(
            text
        )
        if speech_text:
            speak(
                speech_text
            )
    except Exception:
        logger.exception(
            "Text-to-speech failed"
        )
        try:
            set_state(
                ERROR,
                "Speech output failed."
            )
            hud_update(
                core_state="ERROR",
                message="Speech output failed.",
            )
        except Exception:
            pass
    finally:
        _tts_elapsed = time.perf_counter() - tts_started
        logger.info(
            "TTS stage: %.2f seconds",
            _tts_elapsed
        )
        try:
            record_latency("tts", _tts_elapsed)
        except Exception:
            pass
        try:
            set_state(
                STANDBY,
                "Waiting for your command."
            )
            hud_update(
                core_state="STANDBY",
                message="Waiting for your command.",
            )
        except Exception:
            pass


# =========================================================
# FACE CHECK
# =========================================================

def run_startup_face_check():
    mark("face check starting")

    print(
        "Checking who's there..."
    )

    try:

        from .face_auth import (
            verify_face
        )

        # Two independent attempts reduce ordinary startup false negatives
        # from blink/angle/camera warm-up without weakening authentication.
        for attempt in range(2):

            attempt_number = attempt + 1

            publish_face_event(
                phase="STARTING",
                message=f"Authentication attempt {attempt_number} of 2.",
                attempt=attempt_number,
                verified=None,
            )

            def _face_event(**payload):
                payload["attempt"] = attempt_number
                publish_face_event(**payload)

            if bool(
                verify_face(
                    timeout_seconds=5,
                    event_callback=_face_event,
                )
            ):
                return True

            if attempt == 0:
                logger.info(
                    "Startup face check missed first attempt; retrying"
                )
                publish_face_event(
                    phase="RETRY",
                    message="First attempt was not verified. Retrying...",
                    attempt=2,
                    verified=None,
                )
                time.sleep(0.5)

        return False

    except Exception:

        logger.exception(
            "Startup face verification failed"
        )

        try:
            publish_face_event(
                phase="FAILED",
                message="Face verification encountered an internal error.",
                verified=False,
            )
        except Exception:
            pass

        return False


# =========================================================
# FAST AI-ROUTER GATE
#
# PURPOSE:
#
# Normal questions should NOT go through Qwen twice.
#
# Example:
#
# "what is python"
#      ↓
# AI Brain directly
#
# "bhai calculator khol de"
#      ↓
# AI Router
# =========================================================

def looks_like_action_request(
    question
):

    if not question:
        return False


    q = (
        question
        .lower()
        .strip()
    )


    # -----------------------------------------------------
    # DIRECT COMMAND STARTERS
    # -----------------------------------------------------

    direct_action_pattern = (
        r"^(please\s+)?"
        r"(open|close|start|launch|run|find|locate|"
        r"search|take|capture|turn|set|increase|decrease|"
        r"enable|disable|switch|minimize|maximize|restore|focus|"
        r"mute|unmute|lock|shutdown|restart|reboot|cancel|copy|clear|"
        r"create|make|rename|move|delete|remove|add|save|complete|finish|mark|"
        r"quarantine|isolate|recover)"
        r"\b"
    )


    if re.search(
        direct_action_pattern,
        q
    ):

        return True


    # -----------------------------------------------------
    # POLITE COMMANDS
    # -----------------------------------------------------

    polite_action_pattern = (
        r"^(can you|could you|would you)\s+"
        r"(please\s+)?"
        r"(open|close|start|launch|run|find|locate|"
        r"search|take|capture|turn|set|increase|decrease|"
        r"enable|disable|switch|minimize|maximize|restore|focus|"
        r"mute|unmute|lock|shutdown|restart|reboot|cancel|copy|clear|"
        r"create|make|rename|move|delete|remove|add|save|complete|finish|mark|"
        r"quarantine|isolate|recover)"
        r"\b"
    )


    if re.search(
        polite_action_pattern,
        q
    ):

        return True


    # Security-response read commands should never fall through to the
    # conversational model and invent quarantine/security state.
    if re.search(
        r"^(?:show|list)\s+(?:security|guardian|quarantine|quarantined|isolated)\b",
        q,
    ):
        return True


    # -----------------------------------------------------
    # SYSTEM-CONTROL SUBJECT STARTERS
    # -----------------------------------------------------

    system_control_pattern = (
        r"^(wifi|wi-fi|bluetooth|airplane mode|flight mode|"
        r"energy saver|battery saver|power saving|power saver|mobile hotspot|hotspot|"
        r"night light|nearby sharing|live captions|brightness|volume|battery|charge|phone|mobile)\b"
    )

    if re.search(
        system_control_pattern,
        q
    ):
        return True

    reverse_toggle_pattern = (
        r"^(on|off)\s+"
        r"(wifi|wi-fi|bluetooth|airplane mode|flight mode|"
        r"energy saver|battery saver|power saving|power saver|mobile hotspot|hotspot|"
        r"night light|nearby sharing|live captions)\b"
    )

    if re.search(
        reverse_toggle_pattern,
        q
    ):
        return True


    workspace_subject_pattern = (
        r"^(clipboard|recent files|latest files|file index|index status|list windows|show open windows|"
        r"notes|my notes|todo|to do|todo list|to do list|ek todo|ek to do|performance|system intelligence|paired phones)\b"
    )

    if re.search(
        workspace_subject_pattern,
        q
    ):
        return True

    # -----------------------------------------------------
    # NORMAL QUESTION STARTERS
    #
    # These normally belong directly to the AI brain.
    # Fast commands have already been checked before
    # this function is called.
    # -----------------------------------------------------

    question_starters = (
        "what ",
        "what's ",
        "whats ",
        "why ",
        "who ",
        "when ",
        "where ",
        "which ",
        "how ",
        "explain ",
        "define ",
        "tell me ",
        "difference between ",
        "meaning of ",
        "kya hai",
        "kya hota",
        "kyu ",
        "kyun ",
        "kaise "
    )


    if q.startswith(
        question_starters
    ):

        return False


    # -----------------------------------------------------
    # HINGLISH ACTION PHRASES
    # -----------------------------------------------------

    hinglish_actions = (
        " khol",
        " kholo",
        " khol de",
        " khol do",

        " band kar",
        " band karo",
        " band kar de",
        " band kar do",

        " chalu kar",
        " chalu karo",

        " on kar",
        " on karo",

        " off kar",
        " off karo",

        " badha",
        " bada de",
        " badha de",

        " kam kar",
        " kam karo",

        " ghata",
        " ghata de",

        " screenshot le",

        " lock kar",

        " restart kar",

        " shutdown kar",

        " search kar",

        " find kar",

        " dhund",
        " dhoond",

        " bana",
        " banao",
        " naam ",
        " delete kar",
        " remove kar",
        " copy kar",
        " move kar"
    )


    padded_q = (
        " " + q + " "
    )


    for marker in hinglish_actions:

        if marker in padded_q:

            return True


    # -----------------------------------------------------
    # IMPORTANT SYSTEM ACTION WORDS
    # -----------------------------------------------------

    action_words = {
        "open",
        "close",
        "launch",
        "start",
        "run",
        "find",
        "locate",
        "screenshot",
        "mute",
        "unmute",
        "shutdown",
        "restart",
        "reboot",
        "lock",
        "create",
        "make",
        "rename",
        "move",
        "delete",
        "remove",
        "add",
        "save",
        "complete"
    }


    words = set(
        re.findall(
            r"[a-z0-9]+",
            q
        )
    )


    if words.intersection(
        action_words
    ):

        return True


    return False


# =========================================================
# AI BRAIN
# =========================================================

def ask_ai_brain(
    question
):

    started = (
        time.perf_counter()
    )


    # Persisted conversation history is useful for ordinary dialogue, but it can
    # overpower the immediately previous deterministic-memory turn. For a short
    # ambiguous follow-up, use only the explicit current-session anchor from the
    # system prompt and relevant SQLite memories. This prevents an older topic
    # (for example, college/further studies) from hijacking "what about that".
    history_for_request = (
        []
        if _is_short_followup(question)
        else conversation_history
    )

    messages = (

        [
            {
                "role": "system",
                "content":
                    build_system_prompt(question)
            }
        ]

        + history_for_request

        + [
            {
                "role": "user",
                "content": question
            }
        ]
    )


    response = chat(

        model=MODEL,

        messages=messages,

        keep_alive="30m",

        think=False,

        options={
            "temperature": 0.55,
            "num_predict": 600
        }
    )


    answer = (
        response[
            "message"
        ][
            "content"
        ]
        .strip()
    )

    # Defensive output guard: model-control syntax is never useful as a spoken
    # user answer. Ask for a clearer question instead of exposing it.
    if re.search(r"/no[_\s-]*think\b", answer, flags=re.IGNORECASE):
        logger.warning("Suppressed model-control text in AI response")
        answer = "Could you repeat the question with the topic you want to know about?"


    logger.info(
        "AI brain stage: %.2f seconds",
        (
            time.perf_counter()
            - started
        )
    )


    return answer


# =========================================================
# TOTAL CYCLE TIMER
# =========================================================

def log_cycle_time(
    cycle_started,
    route
):

    elapsed = (
        time.perf_counter()
        - cycle_started
    )

    logger.info(
        "TOTAL cycle [%s]: %.2f seconds",
        route,
        elapsed
    )
    try:
        record_latency("cycle_total", elapsed)
    except Exception:
        pass

    try:
        hud_update(
            route=str(route),
            execution_ms=round(elapsed * 1000.0, 1),
        )
    except Exception:
        pass


# =========================================================
# WAKE-WORD NORMALIZATION
#
# Speech can include "hey Jarvis" before either a command or a normal
# question. Strip only a leading wake phrase; do not alter the rest.
# =========================================================

def _strip_wake_prefix(text):
    if not text:
        return ""

    cleaned = str(text).strip()
    assistant_name = get_assistant_name().strip()
    if not assistant_name:
        return cleaned
    prefixes = [
        re.escape(prefix.strip())
        for prefix in get_wake_prefixes()
        if prefix.strip()
    ]
    optional_prefix = (
        rf"(?:(?:{'|'.join(prefixes)})\s+)?"
        if prefixes
        else ""
    )

    cleaned = re.sub(
        rf"^{optional_prefix}{re.escape(assistant_name)}\b[\s,;:!.-]*",
        "",
        cleaned,
        flags=re.IGNORECASE,
    ).strip()

    return cleaned


def _is_bare_wake_phrase(text):
    normalize = lambda value: " ".join(re.findall(r"\w+", str(value or "").casefold()))
    assistant_name = normalize(get_assistant_name())
    if not assistant_name:
        return False
    phrases = {assistant_name}
    phrases.update(
        normalize(f"{prefix} {get_assistant_name()}")
        for prefix in get_wake_prefixes()
        if str(prefix).strip()
    )
    return normalize(text) in phrases


# =========================================================
# EXIT COMMAND DETECTION
#
# Exact matching was too brittle for speech recognition.
# Examples such as "veri good bye" should still stop Jarvis,
# while ordinary sentences containing unrelated words should not.
# =========================================================

def _is_exit_command(text):
    if not text:
        return False

    cleaned = str(text).lower().strip()
    cleaned = cleaned.replace("’", "'")
    cleaned = re.sub(r"[^a-z0-9\s']+", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()

    exact = {
        "bye",
        "goodbye",
        "good bye",
        "exit",
        "quit",
        "stop jarvis",
        "jarvis stop",
        "stop assistant",
        "stop listening",
        "band ho ja",
        "band hoja",
        "bye jarvis",
        "goodbye jarvis",
        "good bye jarvis",
    }

    if cleaned in exact:
        return True

    # Speech often adds polite/filler words before the actual exit request.
    # Keep this full-string anchored so a normal sentence containing "stop"
    # does not accidentally terminate Jarvis.
    stop_filler = (
        r"(?:please|ok|okay|alright|very|veri|good|thanks|thank you|"
        r"theek hai|thik hai|acha|accha|jarvis)"
    )
    if re.fullmatch(
        rf"(?:{stop_filler}\s+)*"
        r"stop\s+(?:jarvis|assistant|listening)",
        cleaned,
    ):
        return True

    bye_filler = (
        r"(?:ok|okay|alright|very|veri|good|thanks|thank you|"
        r"theek hai|thik hai|acha|accha|jarvis)"
    )
    return bool(
        re.fullmatch(
            rf"(?:{bye_filler}\s+)*"
            r"(?:bye|good bye|goodbye)"
            r"(?:\s+jarvis)?",
            cleaned,
        )
    )


# =========================================================
# ONE ASSISTANT CYCLE
# =========================================================

def run_one_cycle():

    cycle_started = (
        time.perf_counter()
    )


    # =====================================================
    # PHASE 3B - PENDING SECURITY ALERT
    #
    # Guardian monitoring runs in a background thread. Alerts are
    # spoken only from the main assistant loop so TTS does not race
    # the microphone from a worker thread. One alert per cycle also
    # prevents a noisy burst if several events happen together.
    # =====================================================

    try:
        guardian_alerts = pop_security_alerts(
            limit=1
        )
    except Exception:
        logger.exception(
            "Could not read Security Guardian alert queue"
        )
        guardian_alerts = []

    if guardian_alerts:
        alert = guardian_alerts[0]
        severity = str(
            alert.get("severity", "INFO")
        ).upper()
        message = str(
            alert.get("message", "Security event detected.")
        )
        prefix = (
            "Security alert"
            if severity in {"HIGH", "MEDIUM", "WARNING"}
            else "Security Guardian"
        )
        action_hint = ""
        if str(alert.get("kind", "")) == "download_file" and severity in {"HIGH", "MEDIUM", "WARNING"}:
            action_hint = " Say isolate it if you want me to quarantine this file."
        try:
            hud_record_action(
                f"{prefix}: {message}",
                status=(
                    "failed"
                    if severity == "HIGH"
                    else "complete"
                ),
            )
        except Exception:
            pass
        respond(
            f"{prefix}: {message}{action_hint}"
        )


    # =====================================================
    # V17 - PHONE ALERTS
    # Call ringing and SMS events are surfaced from the main loop so phone
    # worker threads never race the microphone/TTS directly.
    # =====================================================

    try:
        phone_alerts = pop_phone_alerts(limit=1)
    except Exception:
        logger.exception("Could not read phone alert queue")
        phone_alerts = []

    if phone_alerts:
        event = phone_alerts[0]
        kind = str(event.get("kind") or "")
        device_name = str(event.get("device_name") or "your phone")
        if kind == "call":
            number = str(event.get("number") or "unknown number")
            message = f"Incoming call on {device_name} from {number}."
        elif kind == "sms":
            sender = str(event.get("from") or "unknown sender")
            body = str(event.get("text") or "").strip()
            message = f"SMS on {device_name} from {sender}: {body[:180]}"
        else:
            message = f"Phone event on {device_name}."
        try:
            hud_record_action(message, status="complete")
        except Exception:
            pass
        respond(message)

    # =====================================================
    # PHASE 5A - DUE PRODUCTIVITY EVENT
    #
    # Scheduling is persistent in SQLite, but notifications are spoken only
    # from the main assistant loop. This prevents a scheduler worker from
    # racing the microphone/TTS. One event per cycle keeps simultaneous
    # reminders from becoming a noisy burst.
    # =====================================================

    try:
        schedule_notifications = pop_due_notifications(limit=1)
    except Exception:
        logger.exception("Could not read due productivity notifications")
        schedule_notifications = []

    if schedule_notifications:
        scheduled_text = schedule_notifications[0].get("text", "Scheduled reminder.")
        try:
            hud_record_action(
                scheduled_text,
                status="complete",
            )
        except Exception:
            pass
        respond(scheduled_text)


    # =====================================================
    # STT
    # =====================================================

    try:
        set_state(
            LISTENING,
            "Listening for your command."
        )
        hud_update(
            core_state="LISTENING",
            message="Listening for your command.",
            action="",
            action_status="",
        )
    except Exception:
        pass

    stt_started = (
        time.perf_counter()
    )


    question = listen()


    _stt_elapsed = time.perf_counter() - stt_started
    logger.info(
        "STT stage: %.2f seconds",
        _stt_elapsed
    )
    try:
        record_latency("stt", _stt_elapsed)
    except Exception:
        pass


    if not question:

        log_cycle_time(
            cycle_started,
            "NO_INPUT"
        )

        return True


    # Normalize an optional wake word before all deterministic routing.
    original_question = question
    question = _strip_wake_prefix(question)

    if not question:
        if _is_bare_wake_phrase(original_question):
            log_cycle_time(cycle_started, "WAKE_ACK")
            respond(get_wake_ack_reply())
            return True
        log_cycle_time(
            cycle_started,
            "WAKE_ONLY"
        )
        return True

    question_lower = (
        question
        .lower()
        .strip()
    )

    try:
        set_state(
            PROCESSING,
            "Understanding your request."
        )
        hud_update(
            core_state="PROCESSING",
            user_text=question,
            action=question,
            action_status="PROCESSING",
            message="Understanding your request.",
        )
    except Exception:
        pass

    # Phase 4B follow-up continuity must observe every real user turn, not
    # only turns that reach the conversational LLM. For the current request,
    # preserve the previous utterance before updating the session topic.
    global _session_last_user_question, _session_previous_user_question
    _session_previous_user_question = _session_last_user_question
    _session_last_user_question = question


    logger.info(
        "Input received; length=%d",
        len(question)
    )

    # Very short incomplete STT fragments should not be sent to the LLM.
    # This also prevents model-control text such as "/no_think" from leaking
    # into a reply when the user only said an unfinished "what is".
    if question_lower in {
        "what is",
        "what's",
        "what are",
        "who is",
        "who are",
        "tell me about",
    }:
        respond("What would you like to know about?")
        log_cycle_time(cycle_started, "INCOMPLETE_QUERY")
        return True


    # =====================================================
    # EXIT
    # =====================================================

    if _is_exit_command(
        question_lower
    ):

        respond(
            "Bye! Have a nice day."
        )

        log_cycle_time(
            cycle_started,
            "EXIT"
        )

        return False


    # =====================================================
    # PHASE 5B - CONTROLLED ROUTINES / AUTOMATION
    #
    # Routine management and execution is deterministic. A saved routine can
    # only contain Phase 5B allowlisted steps, and scheduled routine execution
    # is deliberately disabled. The existing command engine is used as the
    # action executor so each Windows action keeps its own verification logic.
    # =====================================================

    try:
        routine_result = handle_routine_command(
            question,
            executor=execute_command,
        )
    except Exception:
        logger.exception("Routine automation command failed")
        routine_result = "I could not update or run that routine because of an internal error."

    if routine_result:
        respond(routine_result)
        log_cycle_time(cycle_started, "ROUTINE")
        return True


    # =====================================================
    # PHASE 5A - PRODUCTIVITY SCHEDULER
    #
    # Deterministic reminders/timers/alarms are handled before memory, the
    # generic command router, and the LLM. Scheduled text is notification-only:
    # it never executes a Windows action automatically.
    # =====================================================

    try:
        scheduler_result = handle_scheduler_command(question)
    except Exception:
        logger.exception("Productivity scheduler command failed")
        scheduler_result = "I could not update the schedule because of an internal error."

    if scheduler_result:
        respond(scheduler_result)
        log_cycle_time(cycle_started, "SCHEDULER")
        return True


    # =====================================================
    # SQLITE MEMORY STATUS / LIST / SEARCH / UPDATE
    # =====================================================

    if question_lower in {
        "memory status",
        "long term memory status",
        "long-term memory status",
    }:
        respond(memory_core_status())
        log_cycle_time(cycle_started, "MEMORY_STATUS")
        return True

    if question_lower in {
        "show memories",
        "show memory",
        "list memories",
        "list memory",
        "show long term memory",
        "show long-term memory",
    }:
        respond(memory_list())
        log_cycle_time(cycle_started, "MEMORY_LIST")
        return True

    if question_lower in {
        "search memory",
        "search memories",
        "search memo",
        "find memory",
        "find memories",
        "find memo",
    }:
        respond("Tell me what memory you want me to search for.")
        log_cycle_time(cycle_started, "MEMORY_SEARCH_NEEDS_QUERY")
        return True

    # Phase 4B transparency/debug command: show exactly which long-term
    # facts would be supplied to the conversational AI for a topic.
    context_match = re.match(
        # Narrow ASR repair for the explicit debug command only:
        # "memory context for ..." is sometimes heard as "memory contest for ..."
        # or "memory contact for ...". Requiring "for" on the ASR aliases avoids
        # hijacking an ordinary conversational question about a memory contest.
        r"^(?:show\s+)?memory\s+(?:context(?:\s+for)?|(?:contest|contact|content)\s+for)\s+(.+)$",
        question,
        flags=re.IGNORECASE,
    )
    if context_match:
        respond(memory_context_summary(context_match.group(1).strip()))
        log_cycle_time(cycle_started, "MEMORY_CONTEXT")
        return True

    search_memory_match = re.match(
        r"^(?:search|find)\s+(?:my\s+)?memor(?:y|ies)\s+(?:for\s+)?(.+)$",
        question,
        flags=re.IGNORECASE,
    )
    if search_memory_match:
        result = memory_search_summary(search_memory_match.group(1).strip())
        respond(result)
        log_cycle_time(cycle_started, "MEMORY_SEARCH")
        return True

    update_memory_match = re.match(
        r"^update\s+memory\s+(.+?)\s+to\s+(.+)$",
        question,
        flags=re.IGNORECASE,
    )
    if update_memory_match:
        result = memory_update(
            update_memory_match.group(1).strip(),
            update_memory_match.group(2).strip(),
        )
        respond(result)
        log_cycle_time(cycle_started, "MEMORY_UPDATE")
        return True

    # =====================================================
    # MEMORY SUMMARY
    # =====================================================

    if (
        "what do you remember about me"
        in question_lower

        or

        "what do you know about me"
        in question_lower
    ):

        result = (
            get_memory_summary()
        )

        respond(
            result
        )

        log_cycle_time(
            cycle_started,
            "MEMORY"
        )

        return True


    # =====================================================
    # REMEMBER
    # =====================================================

    remember_triggers = [
        "remember that ",
        "remember this ",
        "remember "
    ]

    remember_text = None


    for trigger in remember_triggers:

        if question_lower.startswith(
            trigger
        ):

            remember_text = question[
                len(trigger):
            ].strip()

            break


    if remember_text:

        result = add_memory(
            remember_text
        )

        respond(
            result
        )

        log_cycle_time(
            cycle_started,
            "REMEMBER"
        )

        return True


    # =====================================================
    # FORGET
    # =====================================================

    forget_triggers = [
        "forget that ",
        "forget this ",
        "forget "
    ]

    forget_text = None


    for trigger in forget_triggers:

        if question_lower.startswith(
            trigger
        ):

            forget_text = question[
                len(trigger):
            ].strip()

            break


    if forget_text:

        result = forget_memory(
            forget_text
        )

        respond(
            result
        )

        log_cycle_time(
            cycle_started,
            "FORGET"
        )

        return True


    # =====================================================
    # PERSONAL QUESTION / SHORT FOLLOW-UP RESOLUTION
    # =====================================================

    from .routing_policy import is_filesystem_request
    if is_filesystem_request(question):
        filesystem_result = execute_command(question)
        if filesystem_result:
            respond(filesystem_result)
            log_cycle_time(cycle_started, "FILESYSTEM_SEARCH")
            return True

    # A deterministic personal-memory reply (for example, "tell me about my
    # test exam") does not enter the conversational LLM history. If the very
    # next utterance is an ambiguous short follow-up such as "what about that",
    # first resolve it against the immediately previous user topic. This keeps
    # personal facts grounded in SQLite and prevents stale conversational
    # history from hijacking the reference.
    if _is_short_followup(question):
        followup_anchor = _last_user_question_for_memory()
        if followup_anchor:
            anchored_personal_result = personal_question(followup_anchor)
            if anchored_personal_result:
                respond(anchored_personal_result)
                log_cycle_time(cycle_started, "PERSONAL_FOLLOWUP")
                return True

    personal_result = (
        personal_question(
            question
        )
    )


    if personal_result:

        respond(
            personal_result
        )

        log_cycle_time(
            cycle_started,
            "PERSONAL_MEMORY"
        )

        return True


    # =====================================================
    # FAST DETERMINISTIC COMMANDS
    # =====================================================

    command_started = (
        time.perf_counter()
    )


    try:
        set_state(
            EXECUTING,
            "Executing verified local command."
        )
        hud_update(
            core_state="EXECUTING",
            message="Executing local command.",
            route="FAST_COMMAND",
            action=question,
            action_status="EXECUTING",
        )
    except Exception:
        pass

    result = execute_command(
        question
    )

    if result == "__EXIT__":
        respond("Bye! Have a nice day.")
        log_cycle_time(cycle_started, "EXIT")
        return False

    logger.info(
        "Fast command stage: %.3f seconds",
        (
            time.perf_counter()
            - command_started
        )
    )


    if result:

        try:
            ingest_verified_command(
                question,
                result,
            )
            result_lower = str(result).lower()
            failed = any(
                marker in result_lower
                for marker in (
                    "i could not",
                    "could not",
                    "failed",
                    "unable to",
                )
            )
            hud_update(
                action_status=(
                    "FAILED"
                    if failed
                    else "COMPLETE"
                ),
            )
        except Exception:
            pass

        respond(
            result
        )

        log_cycle_time(
            cycle_started,
            "FAST_COMMAND"
        )

        return True


    # =====================================================
    # V11.2 TRUST GUARD
    #
    # Never let the conversational model improvise current screen content or
    # a broad live-system summary. Specific verified status commands have
    # already had their chance in execute_command() above.
    # =====================================================

    if _looks_like_screen_vision_request(question):
        respond(
            "Say 'analyze my screen' to capture and inspect your screen. "
            "I will not guess screen contents without running the vision tool."
        )
        log_cycle_time(cycle_started, "SCREEN_VISION_HINT")
        return True

    if _looks_like_unverified_broad_status_request(question):
        respond(
            "I will not guess live system state. Ask for a specific verified status, "
            "such as battery, Wi-Fi, Bluetooth, Energy Saver, Night Light, or Security Guardian."
        )
        log_cycle_time(cycle_started, "LIVE_STATE_GUARD")
        return True


    # =====================================================
    # DECIDE WHETHER AI ROUTER IS EVEN NEEDED
    # =====================================================

    command_like = (
        looks_like_action_request(
            question
        )
    )


    # =====================================================
    # AI COMMAND ROUTER
    #
    # Only runs for command-like requests.
    # =====================================================

    if command_like:

        router_started = (
            time.perf_counter()
        )


        ai_result = ai_execute(
            question
        )


        _router_elapsed = time.perf_counter() - router_started
        logger.info(
            "AI router stage: %.2f seconds",
            _router_elapsed
        )
        try:
            record_latency("ai_router", _router_elapsed)
        except Exception:
            pass


        if ai_result:

            respond(
                ai_result
            )

            log_cycle_time(
                cycle_started,
                "AI_COMMAND"
            )

            return True


        # The input looked like a computer action, but the router
        # did not identify a supported structured intent. Do not
        # send it to the conversational brain; otherwise a failed
        # command can turn into an unrelated explanation.
        respond(
            "I could not identify a supported computer action "
            "for that request."
        )

        log_cycle_time(
            cycle_started,
            "UNHANDLED_ACTION"
        )

        return True


    else:

        logger.info(
            "AI router skipped: conversational query"
        )


    # =====================================================
    # DIRECT AI BRAIN
    # =====================================================

    answer = ask_ai_brain(
        question
    )


    respond(
        answer
    )


    add_to_history(
        "user",
        question
    )

    add_to_history(
        "assistant",
        answer
    )


    log_cycle_time(
        cycle_started,
        "AI_BRAIN"
    )


    return True


# =========================================================
# MAIN
# =========================================================

def main():

    try:
        import threading as _th
        from .model_check import verify_models
        from .config_loader import get_chat_models, get_vision_models, get_stt_model
        _models = list(dict.fromkeys(get_chat_models() + get_vision_models() + [get_stt_model()]))
        _th.Thread(target=verify_models, args=(_models,), daemon=True).start()
    except Exception:
        pass

    if not _claim_instance_lock():

        print(
            "Jarvis is already running. "
            "Exiting this instance."
        )

        logger.warning(
            "Duplicate Jarvis launch blocked"
        )

        return


    logger.info(
        "Jarvis process started; PID=%s",
        os.getpid()
    )

    global _HUD_PROCESS
    try:
        initialize_hud_state(
            version=VERSION
        )
        _HUD_PROCESS = launch_hud()
        mark("HUD launched")
        hud_set_mode(
            "AUTH",
            core_state="AUTHENTICATING",
            message="Waiting for identity verification.",
        )
        # Give the separate HUD process a brief chance to create its window
        # before the camera begins producing authentication frames.
        time.sleep(0.35)
    except Exception:
        logger.exception(
            "HUD could not start; Jarvis core will continue"
        )
        _HUD_PROCESS = None


    print(
        "==================================="
    )

    print(
        f"        JARVIS AI {DISPLAY_VERSION}"
    )

    print(
        "==================================="
    )


    # =====================================================
    # FACE CHECK
    # =====================================================

    mark("calling run_startup_face_check")
    owner_detected = (
        run_startup_face_check()
    )


    if owner_detected:

        try:
            publish_face_event(
                phase="VERIFIED",
                message="Face and liveness verified. Access granted.",
                verified=True,
                liveness_passed=True,
            )
            time.sleep(0.65)
            hud_set_mode(
                "DASHBOARD",
                owner_verified=True,
                core_state="STANDBY",
                message="Jarvis core online.",
            )
        except Exception:
            pass

        try:
            from .companion_memory import build_startup_greeting
            _startup_greeting = build_startup_greeting(get_owner_name(), get_assistant_name())
        except Exception:
            _startup_greeting = f"Welcome back, {get_owner_name()}. {get_assistant_name()} is online and ready."
        try:
            from .llm_client import record_assistant_message
            record_assistant_message(_startup_greeting)
        except Exception:
            pass
        respond(_startup_greeting)

        logger.info(
            "Startup face check recognized owner"
        )


    else:

        # SECURITY: authentication is fail-closed. V16.3.6 continued into the
        # full command loop even when the owner was not verified, which made
        # startup face authentication informational rather than protective.
        try:
            publish_face_event(
                phase="FAILED",
                message="Owner identity was not verified. Access denied.",
                verified=False,
            )
            time.sleep(0.35)
            hud_set_mode(
                "AUTH",
                owner_verified=False,
                core_state="LOCKED",
                message="Owner verification failed. Jarvis command access is locked.",
            )
        except Exception:
            pass

        respond(
            "Owner verification failed. Jarvis command access is locked."
        )

        logger.warning(
            "Startup face check did not recognize owner; command loop blocked"
        )

        try:
            stop_hud(_HUD_PROCESS)
        except Exception:
            logger.exception("HUD shutdown failed after authentication denial")

        _cleanup_lock_file()
        return


    # =====================================================
    # PHASE 3A - START SECURITY GUARDIAN
    # =====================================================

    try:
        guardian_start_message = (
            start_security_guardian()
        )
        logger.info(
            "Security Guardian startup: %s",
            guardian_start_message
        )
        try:
            hud_update(
                guardian_active=True
            )
        except Exception:
            pass
    except Exception:
        logger.exception(
            "Security Guardian could not start; Jarvis will continue"
        )

    # =====================================================
    # PHASE 5A - INITIALIZE PRODUCTIVITY SCHEDULER
    # =====================================================

    try:
        scheduler_info = initialize_scheduler()
        logger.info(
            "Productivity scheduler startup: active=%s database=%s",
            scheduler_info.get("active_count"),
            scheduler_info.get("database"),
        )
        try:
            hud_update(
                scheduler_active=True
            )
        except Exception:
            pass
    except Exception:
        logger.exception(
            "Productivity scheduler could not initialize; Jarvis will continue"
        )

    # =====================================================
    # PHASE 5B - INITIALIZE ROUTINE AUTOMATION
    # =====================================================

    try:
        routine_info = initialize_routines()
        logger.info(
            "Routine automation startup: routines=%s database=%s",
            routine_info.get("routine_count"),
            routine_info.get("database"),
        )
        try:
            hud_update(
                routines_active=True
            )
        except Exception:
            pass
    except Exception:
        logger.exception(
            "Routine automation could not initialize; Jarvis will continue"
        )

    # =====================================================
    # V16.4/V17 - VERIFIED SYSTEM INTELLIGENCE + PHONE BRIDGE
    # =====================================================

    try:
        identity = runtime_identity()
        logger.info(
            "Jarvis build identity: version=%s build_id=%s source_sha256=%s",
            identity.get("desktop_version"), identity.get("build_id"), identity.get("source_sha256"),
        )
    except Exception:
        logger.exception("Could not record Jarvis build identity")

    try:
        logger.info("System Intelligence startup: %s", start_system_intelligence())
    except Exception:
        logger.exception("System Intelligence could not start; Jarvis will continue")

    try:
        logger.info("Phone bridge startup: %s", start_phone_bridge())
    except Exception:
        logger.exception("Phone bridge could not start; Jarvis will continue")

    try:
        start_live_telemetry()
    except Exception:
        logger.exception("HUD live telemetry could not start; Jarvis will continue")

    # =====================================================
    # V16.0/V16.2 - WARM APPLICATION AWARENESS
    # =====================================================

    try:
        ensure_app_inventory(background=True)
        logger.info("V16 application awareness warm-up scheduled")
    except Exception:
        logger.exception(
            "Application intelligence warm-up could not start; Jarvis will continue"
        )

    # Warm the already-downloaded offline STT model in the background.
    # The delay keeps startup responsive while removing the cold-load pause
    # from the first Google timeout later in the session.
    try:
        preload_whisper_async(delay_seconds=3.0)
    except Exception:
        logger.exception("Could not schedule Whisper preload")


    # =====================================================
    # MAIN LOOP
    # =====================================================

    try:

        while True:

            try:

                should_continue = (
                    run_one_cycle()
                )


                if not should_continue:

                    break


            except KeyboardInterrupt:

                print(
                    "\nJarvis stopped by keyboard."
                )

                logger.info(
                    "Jarvis stopped by KeyboardInterrupt"
                )

                break


            except Exception:

                logger.exception(
                    "Unhandled error inside assistant cycle"
                )


                error_message = (
                    "Sorry, an internal error occurred. "
                    "I am still running."
                )


                print(
                    "\nJarvis :"
                )

                print(
                    error_message
                )


                try:

                    speak(
                        error_message
                    )

                except Exception:

                    logger.exception(
                        "TTS failed while reporting error"
                    )


    finally:

        try:
            stop_security_guardian()
        except Exception:
            logger.exception(
                "Security Guardian shutdown failed"
            )

        try:
            stop_live_telemetry()
        except Exception:
            logger.exception("HUD live telemetry shutdown failed")

        try:
            stop_phone_bridge()
        except Exception:
            logger.exception("Phone bridge shutdown failed")

        try:
            stop_system_intelligence()
        except Exception:
            logger.exception("System Intelligence shutdown failed")

        try:
            set_state(
                OFFLINE,
                "Jarvis is offline."
            )
            hud_update(
                core_state="OFFLINE",
                message="Jarvis is shutting down.",
            )
            stop_hud(
                _HUD_PROCESS
            )
        except Exception:
            logger.exception(
                "HUD shutdown failed"
            )

        logger.info(
            "Jarvis process stopping"
        )

        _cleanup_lock_file()


# =========================================================
# START
# =========================================================

if __name__ == "__main__":

    main()