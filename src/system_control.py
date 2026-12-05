import os
import re
import subprocess


from .windows_input import (
    press_volume_down as _native_volume_down,
    press_volume_up as _native_volume_up,
)

from .quick_settings_control import (
    get_toggle_state as _get_quick_toggle_state,
    set_toggle as _set_quick_toggle,
    set_volume as _set_volume,
    set_brightness as _set_brightness,
    change_brightness as _change_brightness,
    invoke_action as _invoke_quick_action,
)

from .direct_radio_control import (
    get_wifi_state as _get_direct_wifi_state,
    set_wifi_state as _set_direct_wifi_state,
    get_bluetooth_state as _get_direct_bluetooth_state,
    set_bluetooth_state as _set_direct_bluetooth_state,
)


# =========================================================
# LOGGER
# =========================================================

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)


def _speak(text):
    """Lazy TTS import so deterministic command imports stay lightweight."""
    from .speak import speak
    return speak(text)


def _listen():
    """Lazy STT import used only by interactive confirmations."""
    from .listen import listen
    return listen()


def _invalidate_internet_cache():
    """Lazy listen-module import after radio state changes."""
    from .listen import invalidate_internet_cache
    return invalidate_internet_cache()


def _capture_screenshot():
    """Lazy PyAutoGUI import used only when a screenshot is requested."""
    import pyautogui
    return pyautogui.screenshot()


# =========================================================
# WIFI
# =========================================================

def open_wifi_settings():

    try:

        subprocess.Popen(
            "start ms-settings:network-wifi",
            shell=True
        )

        logger.info(
            "Opened WiFi settings"
        )

        return "Opening WiFi settings."

    except Exception:

        logger.exception(
            "Failed to open WiFi settings"
        )

        return (
            "I could not open WiFi settings."
        )


# =========================================================
# BLUETOOTH
# =========================================================

def open_bluetooth_settings():

    try:

        subprocess.Popen(
            "start ms-settings:bluetooth",
            shell=True
        )

        logger.info(
            "Opened Bluetooth settings"
        )

        return (
            "Opening Bluetooth settings."
        )

    except Exception:

        logger.exception(
            "Failed to open Bluetooth settings"
        )

        return (
            "I could not open Bluetooth settings."
        )


# =========================================================
# SOUND
# =========================================================

def open_sound_settings():

    try:

        subprocess.Popen(
            "start ms-settings:sound",
            shell=True
        )

        logger.info(
            "Opened Sound settings"
        )

        return (
            "Opening Sound settings."
        )

    except Exception:

        logger.exception(
            "Failed to open Sound settings"
        )

        return (
            "I could not open Sound settings."
        )


# =========================================================
# SCREENSHOT
# =========================================================

def take_screenshot():

    try:

        import datetime

        pictures = os.path.join(
            os.path.expanduser("~"),
            "Pictures"
        )

        os.makedirs(
            pictures,
            exist_ok=True
        )

        timestamp = (
            datetime.datetime.now()
            .strftime(
                "%Y-%m-%d_%H-%M-%S"
            )
        )

        filename = (
            "Jarvis_Screenshot_"
            f"{timestamp}.png"
        )

        path = os.path.join(
            pictures,
            filename
        )

        screenshot = (
            _capture_screenshot()
        )

        screenshot.save(
            path
        )

        logger.info(
            "Screenshot saved: %s",
            path
        )

        try:
            from .action_memory import GLOBAL_ACTION_MEMORY
            GLOBAL_ACTION_MEMORY.set("created", [path], source="screenshot")
            GLOBAL_ACTION_MEMORY.set("screenshot", [path], source="screenshot")
        except Exception:
            pass

        return (
            "Screenshot saved in Pictures."
        )

    except Exception as error:

        logger.exception(
            "Screenshot failed"
        )

        return (
            "I could not take the screenshot."
        )


# =========================================================
# LOCK
# =========================================================

def lock_pc():

    try:

        result = subprocess.run(
            [
                "rundll32.exe",
                "user32.dll,LockWorkStation"
            ],
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode != 0:

            logger.warning(
                "PC lock command failed: %s",
                result.stderr.strip()
            )

            return (
                "I could not lock the laptop."
            )

        logger.info(
            "PC lock requested"
        )

        return (
            "Locking your laptop."
        )

    except subprocess.TimeoutExpired:

        logger.warning(
            "PC lock command timed out"
        )

        return (
            "I could not lock the laptop."
        )

    except Exception:

        logger.exception(
            "Failed to lock PC"
        )

        return (
            "I could not lock the laptop."
        )


# =========================================================
# CONFIRMATION PARSER
# =========================================================

def _parse_confirmation(
    response
):

    if not response:

        return None

    text = (
        response
        .lower()
        .strip()
        .replace("’", "'")
    )

    # Normalize common negative contractions before tokenizing.
    # This is important for sensitive actions such as shutdown/restart.
    text = re.sub(
        r"\bdo\s+not\b",
        "dont",
        text
    )

    text = text.replace(
        "don't",
        "dont"
    )

    words = set(
        re.findall(
            r"[a-zA-Z]+",
            text
        )
    )


    # -----------------------------------------------------
    # NO ALWAYS WINS
    # -----------------------------------------------------

    no_words = {
        "no",
        "nope",
        "nahi",
        "nai",
        "nah",
        "not",
        "never",
        "mat",
        "cancel",
        "cancelled",
        "ruk",
        "ruko",
        "wait",
        "stop",
        "dont"
    }


    if words.intersection(
        no_words
    ):

        return False


    # -----------------------------------------------------
    # YES
    # -----------------------------------------------------

    yes_words = {
        "yes",
        "yeah",
        "yep",
        "yup",
        "haan",
        "han",
        "ha",
        "confirm",
        "confirmed",
        "pakka",
        "proceed"
    }


    if words.intersection(
        yes_words
    ):

        return True


    return None


# =========================================================
# SECURITY VERIFICATION
# =========================================================

def _verify_sensitive_action():

    # -----------------------------------------------------
    # VOICE AUTH
    #
    # Lazy import:
    # Resemblyzer/webrtcvad does not load during normal
    # Jarvis startup anymore.
    # -----------------------------------------------------

    try:

        from .voice_auth import (
            verify_voice,
            has_voice_profile
        )

        if has_voice_profile():

            verification_prompt = (
                "Confirmation received. "
                "For security, say "
                "confirm this action Jarvis."
            )

            print(
                "\nJarvis : "
                + verification_prompt
            )

            _speak(
                verification_prompt
            )

            voice_ok = (
                verify_voice(
                    duration_seconds=3
                )
            )

            if voice_ok:

                logger.info(
                    "Sensitive action authorized "
                    "by voice"
                )

                return True

            logger.warning(
                "Voice authentication failed"
            )

        else:

            logger.warning(
                "No voice profile available; "
                "using face fallback"
            )

    except Exception:

        logger.exception(
            "Voice authentication raised "
            "an exception"
        )


    # -----------------------------------------------------
    # FACE FALLBACK
    # -----------------------------------------------------

    try:

        fallback_message = (
            "Voice verification was not successful. "
            "Trying face verification."
        )

        print(
            "\nJarvis : "
            + fallback_message
        )

        _speak(
            fallback_message
        )

        from .face_auth import (
            verify_face
        )

        face_ok = bool(
            verify_face(
                timeout_seconds=6
            )
        )

        if face_ok:

            logger.info(
                "Sensitive action authorized "
                "by face"
            )

            _speak(
                "Face verified."
            )

            return True

        logger.warning(
            "Face authentication failed"
        )

    except Exception:

        logger.exception(
            "Face authentication raised "
            "an exception"
        )


    # -----------------------------------------------------
    # BOTH FAILED
    # -----------------------------------------------------

    denied_message = (
        "Identity verification failed. "
        "Action cancelled for safety."
    )

    print(
        "\nJarvis : "
        + denied_message
    )

    try:

        _speak(
            denied_message
        )

    except Exception:

        logger.exception(
            "Could not speak security "
            "denial message"
        )

    return False


# =========================================================
# CONFIRMATION HELPER
#
# Important improvement:
# Google missing one "yes" no longer instantly cancels.
# Jarvis gives up to 3 attempts.
# =========================================================

def confirm_action(
    question_text,
    max_attempts=3
):

    try:

        print(
            f"\nJarvis : {question_text}"
        )

        _speak(
            question_text
        )

    except Exception:

        logger.exception(
            "Could not speak confirmation question"
        )


    for attempt in range(
        1,
        max_attempts + 1
    ):

        try:

            response = _listen()

        except Exception:

            logger.exception(
                "Confirmation listening failed "
                "on attempt %s",
                attempt
            )

            response = ""


        decision = (
            _parse_confirmation(
                response
            )
        )


        # -------------------------------------------------
        # YES
        # -------------------------------------------------

        if decision is True:

            logger.info(
                "User verbally confirmed "
                "sensitive action"
            )

            return (
                _verify_sensitive_action()
            )


        # -------------------------------------------------
        # NO
        # -------------------------------------------------

        if decision is False:

            logger.info(
                "User cancelled sensitive action"
            )

            return False


        # -------------------------------------------------
        # NOT UNDERSTOOD
        # -------------------------------------------------

        logger.warning(
            "Confirmation not understood "
            "on attempt %s/%s",
            attempt,
            max_attempts
        )


        if attempt < max_attempts:

            retry_message = (
                "I didn't catch that. "
                "Please say yes or no."
            )

            print(
                "\nJarvis : "
                + retry_message
            )

            try:

                _speak(
                    retry_message
                )

            except Exception:

                logger.exception(
                    "Could not speak confirmation "
                    "retry message"
                )


    logger.warning(
        "Confirmation failed after "
        "%s attempts",
        max_attempts
    )

    return False


# =========================================================
# SHUTDOWN
# =========================================================

def shutdown_pc():

    confirmed = confirm_action(
        "Are you sure you want to shut down "
        "the laptop? Say yes to confirm."
    )

    if not confirmed:

        return (
            "Shutdown cancelled."
        )

    try:

        result = subprocess.run(
            [
                "shutdown",
                "/s",
                "/t",
                "10"
            ],
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode != 0:

            logger.error(
                "Failed to schedule shutdown: %s",
                result.stderr.strip()
            )

            return (
                "I could not schedule the shutdown."
            )

        logger.warning(
            "System shutdown scheduled "
            "in 10 seconds"
        )

        return (
            "Confirmed. Laptop will shut down "
            "in 10 seconds. "
            "Say cancel shutdown to stop it."
        )

    except Exception:

        logger.exception(
            "Failed to schedule shutdown"
        )

        return (
            "I could not schedule the shutdown."
        )


# =========================================================
# RESTART
# =========================================================

def restart_pc():

    confirmed = confirm_action(
        "Are you sure you want to restart "
        "the laptop? Say yes to confirm."
    )

    if not confirmed:

        return (
            "Restart cancelled."
        )

    try:

        result = subprocess.run(
            [
                "shutdown",
                "/r",
                "/t",
                "10"
            ],
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode != 0:

            logger.error(
                "Failed to schedule restart: %s",
                result.stderr.strip()
            )

            return (
                "I could not schedule the restart."
            )

        logger.warning(
            "System restart scheduled "
            "in 10 seconds"
        )

        return (
            "Confirmed. Laptop will restart "
            "in 10 seconds. "
            "Say cancel shutdown to stop it."
        )

    except Exception:

        logger.exception(
            "Failed to schedule restart"
        )

        return (
            "I could not schedule the restart."
        )


# =========================================================
# CANCEL SHUTDOWN / RESTART
# =========================================================

def cancel_shutdown():

    try:

        result = subprocess.run(
            [
                "shutdown",
                "/a"
            ],
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode == 0:

            logger.info(
                "Shutdown/restart cancelled"
            )

            return (
                "Shutdown or restart cancelled."
            )

        logger.warning(
            "No shutdown/restart could be aborted: %s",
            result.stderr.strip()
        )

        return (
            "There was no pending shutdown "
            "or restart to cancel."
        )

    except Exception:

        logger.exception(
            "Failed to cancel shutdown/restart"
        )

        return (
            "I could not cancel the shutdown "
            "or restart."
        )


# =========================================================
# VOLUME UP
# =========================================================

def volume_up():

    try:

        _native_volume_up(
            presses=5,
            interval=0.015,
        )

        return (
            "Volume increased."
        )

    except Exception:

        logger.exception(
            "Volume up failed"
        )

        return (
            "I could not increase the volume."
        )


# =========================================================
# VOLUME DOWN
# =========================================================

def volume_down():

    try:

        _native_volume_down(
            presses=5,
            interval=0.015,
        )

        return (
            "Volume decreased."
        )

    except Exception:

        logger.exception(
            "Volume down failed"
        )

        return (
            "I could not decrease the volume."
        )


# =========================================================
# EXACT VOLUME
# =========================================================

def set_volume(value):
    try:
        requested = int(round(float(value)))
    except Exception:
        return "Tell me a volume value from 0 to 100."

    if requested < 0 or requested > 100:
        return "Tell me a volume value from 0 to 100."

    result = _set_volume(requested)

    if result.get("ok"):
        actual = result.get("value")
        if actual is None:
            actual = requested
        return f"Volume set to {actual} percent."

    logger.warning(
        "Exact volume control failed | requested=%s error=%s",
        requested,
        result.get("error"),
    )

    return "I could not set the exact volume level."


# =========================================================
# VOLUME MAX / MIN
# =========================================================

def volume_max():
    result = _set_volume(100)

    if result.get("ok"):
        return "Volume set to maximum."

    # Media-key fallback preserves the old working behavior if the
    # Quick Settings slider is temporarily unavailable.
    try:
        _native_volume_up(
            presses=60,
            interval=0.006,
        )
        return "Volume set to maximum."
    except Exception:
        logger.exception("Volume max failed")
        return "I could not set the volume to maximum."


def volume_min():
    result = _set_volume(0)

    if result.get("ok"):
        return "Volume set to minimum."

    try:
        _native_volume_down(
            presses=60,
            interval=0.006,
        )
        return "Volume set to minimum."
    except Exception:
        logger.exception("Volume min failed")
        return "I could not set the volume to minimum."


# =========================================================
# VERIFIED WINDOWS QUICK SETTINGS CONTROLS
#
# These functions use the dedicated quick_settings_control
# engine. They read current state, change only when needed,
# and verify the resulting state before reporting success.
# =========================================================


def _toggle_control_message(control, desired_state):
    # Phase 6A V15.2: Wi-Fi and Bluetooth no longer open Win+A.
    # They use direct Windows radio APIs and verify the resulting state.
    # Other legacy Quick Settings controls keep their existing backend until
    # they receive their own direct implementation in a later polish batch.
    if control == "wifi":
        result = _set_direct_wifi_state(desired_state)
    elif control == "bluetooth":
        result = _set_direct_bluetooth_state(desired_state)
    else:
        result = _set_quick_toggle(
            control,
            desired_state,
        )

    label = result.get(
        "label",
        control,
    )

    state_word = (
        "on"
        if desired_state
        else "off"
    )

    if result.get("ok"):
        # Wi-Fi and airplane mode can change internet availability.
        # Invalidate the STT connectivity cache immediately so the next
        # listening cycle chooses Google/Whisper from the real state.
        if control in {"wifi", "airplane_mode"}:
            _invalidate_internet_cache()

        if result.get("changed"):
            return f"{label} turned {state_word}."
        return f"{label} is already {state_word}."

    logger.warning(
        "Control failed | control=%s desired=%s method=%s error=%s",
        control,
        desired_state,
        result.get("method", "quick_settings"),
        result.get("error"),
    )

    # Do not silently fall back to UI automation for direct radio controls.
    # If the direct API fails, Jarvis reports failure and leaves the desktop
    # untouched instead of opening Quick Settings.
    if control in {"wifi", "bluetooth"}:
        return f"I could not turn {state_word} {label} directly."

    return f"I could not turn {state_word} {label}."


# ---------------------------------------------------------
# QUICK CONTROL STATUS
# ---------------------------------------------------------

def quick_control_status(control):
    # Keep status checks aligned with the same direct backend used for
    # changing Wi-Fi/Bluetooth. This prevents opening Win+A just to read state.
    if control == "wifi":
        result = _get_direct_wifi_state()
    elif control == "bluetooth":
        result = _get_direct_bluetooth_state()
    else:
        result = _get_quick_toggle_state(
            control
        )

    label = result.get(
        "label",
        control
    )

    if not result.get("ok"):
        logger.warning(
            "Status failed | control=%s method=%s error=%s",
            control,
            result.get("method", "quick_settings"),
            result.get("error"),
        )
        return f"I could not read {label} status."

    state_word = (
        "on"
        if result.get("state")
        else "off"
    )

    return f"{label} is {state_word}."


def wifi_status():
    return quick_control_status("wifi")


def bluetooth_status():
    return quick_control_status("bluetooth")


def airplane_mode_status():
    return quick_control_status("airplane_mode")


def energy_saver_status():
    return quick_control_status("energy_saver")


def mobile_hotspot_status():
    return quick_control_status("mobile_hotspot")


def night_light_status():
    return quick_control_status("night_light")


def nearby_sharing_status():
    return quick_control_status("nearby_sharing")


def live_captions_status():
    return quick_control_status("live_captions")


# ---------------------------------------------------------
# WI-FI
# ---------------------------------------------------------

def wifi_on():
    return _toggle_control_message(
        "wifi",
        True,
    )


def wifi_off():
    return _toggle_control_message(
        "wifi",
        False,
    )


# ---------------------------------------------------------
# BLUETOOTH
# ---------------------------------------------------------

def bluetooth_on():
    return _toggle_control_message(
        "bluetooth",
        True,
    )


def bluetooth_off():
    return _toggle_control_message(
        "bluetooth",
        False,
    )


# ---------------------------------------------------------
# AIRPLANE MODE
# ---------------------------------------------------------

def airplane_mode_on():
    return _toggle_control_message(
        "airplane_mode",
        True,
    )


def airplane_mode_off():
    return _toggle_control_message(
        "airplane_mode",
        False,
    )


# ---------------------------------------------------------
# ENERGY SAVER - ACTUAL QUICK SETTINGS TOGGLE
# ---------------------------------------------------------

def energy_saver_on():
    return _toggle_control_message(
        "energy_saver",
        True,
    )


def energy_saver_off():
    return _toggle_control_message(
        "energy_saver",
        False,
    )


# ---------------------------------------------------------
# LIVE CAPTIONS
# ---------------------------------------------------------

def live_captions_on():
    return _toggle_control_message(
        "live_captions",
        True,
    )


def live_captions_off():
    return _toggle_control_message(
        "live_captions",
        False,
    )


# ---------------------------------------------------------
# MOBILE HOTSPOT
# ---------------------------------------------------------

def mobile_hotspot_on():
    return _toggle_control_message(
        "mobile_hotspot",
        True,
    )


def mobile_hotspot_off():
    return _toggle_control_message(
        "mobile_hotspot",
        False,
    )


# ---------------------------------------------------------
# NIGHT LIGHT
# ---------------------------------------------------------

def night_light_on():
    return _toggle_control_message(
        "night_light",
        True,
    )


def night_light_off():
    return _toggle_control_message(
        "night_light",
        False,
    )


# ---------------------------------------------------------
# NEARBY SHARING
# ---------------------------------------------------------

def nearby_sharing_on():
    return _toggle_control_message(
        "nearby_sharing",
        True,
    )


def nearby_sharing_off():
    return _toggle_control_message(
        "nearby_sharing",
        False,
    )


# ---------------------------------------------------------
# MUTE / UNMUTE - STATE AWARE
# ---------------------------------------------------------

def mute_volume():
    return _toggle_control_message(
        "mute",
        True,
    )


def unmute_volume():
    return _toggle_control_message(
        "mute",
        False,
    )


# ---------------------------------------------------------
# BRIGHTNESS
# ---------------------------------------------------------

def set_brightness(value):
    try:
        requested = int(round(float(value)))
    except Exception:
        return "Tell me a brightness value from 0 to 100."

    if requested < 0 or requested > 100:
        return "Tell me a brightness value from 0 to 100."

    result = _set_brightness(
        requested
    )

    if result.get("ok"):
        return (
            f"Brightness set to "
            f"{result.get('value')} percent."
        )

    return "I could not set the brightness."


def brightness_up():
    result = _change_brightness(
        10
    )

    if result.get("ok"):
        return (
            f"Brightness increased to "
            f"{result.get('value')} percent."
        )

    return "I could not increase the brightness."


def brightness_down():
    result = _change_brightness(
        -10
    )

    if result.get("ok"):
        return (
            f"Brightness decreased to "
            f"{result.get('value')} percent."
        )

    return "I could not decrease the brightness."


# ---------------------------------------------------------
# QUICK SETTINGS SUB-PANELS
# ---------------------------------------------------------

def _open_quick_action(control):
    result = _invoke_quick_action(
        control
    )

    label = result.get(
        "label",
        control,
    )

    if result.get("ok"):
        return f"Opening {label}."

    return f"I could not open {label}."


def open_accessibility_panel():
    return _open_quick_action(
        "accessibility"
    )


def open_cast_panel():
    return _open_quick_action(
        "cast"
    )


def open_project_panel():
    return _open_quick_action(
        "project"
    )
