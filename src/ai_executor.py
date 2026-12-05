import logging
import re

from urllib.parse import quote


from .ai_router import understand_command

from .app_launcher import (
    open_app,
    close_app
)

from .file_manager import (
    find_and_open,
    find_only,
    open_search_result,
    list_recent_files,
    open_recent_file,
    start_index_build,
    get_index_status,
)

from .target_resolver import (
    open_target,
    window_target_action,
    format_target_resolution,
)
from .laptop_awareness import (
    format_awareness_status,
    refresh_laptop_awareness,
)
from .system_intelligence import format_system_status
from .performance_metrics import format_performance_status
from .phone_control import (
    format_phone_bridge_status,
    format_phone_pairing_code,
    format_phone_list,
    format_phone_notifications,
    phone_flash,
    phone_accept_call,
    phone_reject_call,
    phone_camera_snapshot,
    open_phone_screen,
)
from .app_intelligence import (
    refresh_app_inventory_async,
    format_app_inventory_status,
    list_known_apps,
)
from .content_intelligence import (
    build_content_index_async,
    content_index_status,
    format_content_search,
)
from .clipboard_control import (
    read_clipboard,
    write_clipboard,
    clear_clipboard,
)
from .window_control import (
    list_open_windows,
    minimize_window,
    maximize_window,
    restore_window,
    focus_window,
)
from .file_operations import (
    create_folder,
    create_file,
    rename_reference,
    copy_reference,
    move_reference,
    request_delete_reference,
)
from .notes_todo_control import (
    add_note,
    list_notes,
    delete_note,
    add_todo,
    list_todos,
    complete_todo,
    delete_todo,
)

from .browser import (
    get_website_url,
    get_website_key,
    open_in_chrome,
    close_tab,
    google_search,
    youtube_search
)

from .battery import (
    get_battery
)

from .vision import (
    analyze_screen
)

from .system_control import (
    open_wifi_settings,
    open_bluetooth_settings,
    open_sound_settings,
    lock_pc,
    shutdown_pc,
    restart_pc,
    cancel_shutdown,
    take_screenshot,
    volume_up,
    volume_down,
    volume_max,
    volume_min,
    set_volume,
    mute_volume,
    unmute_volume,
    wifi_on,
    wifi_off,
    bluetooth_on,
    bluetooth_off,
    airplane_mode_on,
    airplane_mode_off,
    energy_saver_on,
    energy_saver_off,
    live_captions_on,
    live_captions_off,
    mobile_hotspot_on,
    mobile_hotspot_off,
    night_light_on,
    night_light_off,
    nearby_sharing_on,
    nearby_sharing_off,
    brightness_up,
    brightness_down,
    set_brightness,
    open_accessibility_panel,
    open_cast_panel,
    open_project_panel,
)


# =========================================================
# LOGGER
# =========================================================

try:
    from .logger_config import get_logger

    logger = get_logger(__name__)

except Exception:
    logger = logging.getLogger(__name__)


# =========================================================
# TARGET CLEANER
# =========================================================

def _clean_target(target):

    if target is None:
        return ""

    return (
        str(target)
        .strip()
    )


# =========================================================
# WEBSITE URL CHECK
# =========================================================

def _looks_like_domain(text):

    text = (
        str(text)
        .lower()
        .strip()
    )

    return bool(
        re.fullmatch(
            r"(?:https?://)?"
            r"(?:www\.)?"
            r"[a-z0-9-]+"
            r"(?:\.[a-z0-9-]+)+"
            r"(?:/[^\s]*)?",
            text
        )
    )


# =========================================================
# OPEN WEBSITE DIRECTLY
#
# No commands.py parsing.
# =========================================================

def _open_website_direct(target):

    target = _clean_target(
        target
    )


    if not target:
        return None


    # -----------------------------------------------------
    # 1. Known website from browser.py
    # -----------------------------------------------------

    known_url = (
        get_website_url(
            target
        )
    )


    if known_url:

        if open_in_chrome(
            known_url
        ):

            return (
                f"Opening {target.title()}."
            )

        return (
            f"I could not open {target}."
        )


    # -----------------------------------------------------
    # 2. User supplied full URL
    # -----------------------------------------------------

    lower_target = (
        target.lower()
    )


    if (
        lower_target.startswith(
            "http://"
        )
        or lower_target.startswith(
            "https://"
        )
    ):

        if open_in_chrome(
            target
        ):

            return (
                f"Opening {target}."
            )

        return (
            "I could not open that website."
        )


    # -----------------------------------------------------
    # 3. User supplied domain:
    #
    # reddit.com
    # wikipedia.org
    # github.com
    # -----------------------------------------------------

    if _looks_like_domain(
        target
    ):

        url = (
            "https://"
            + target
        )


        if open_in_chrome(
            url
        ):

            return (
                f"Opening {target}."
            )

        return (
            f"I could not open {target}."
        )


    # -----------------------------------------------------
    # 4. Unknown website name
    #
    # Do NOT blindly assume .com.
    #
    # Example:
    # wikipedia -> wikipedia.org
    #
    # Instead search for its official website.
    # -----------------------------------------------------

    search_query = (
        f"{target} official website"
    )


    search_url = (
        "https://www.google.com/search?q="
        + quote(
            search_query
        )
    )


    if open_in_chrome(
        search_url
    ):

        return (
            f"I could not resolve the exact address "
            f"for {target}, so I searched for its "
            f"official website."
        )


    return (
        f"I could not open {target}."
    )


# =========================================================
# CLOSE WEBSITE DIRECTLY
# =========================================================

def _close_website_direct(target):

    target = _clean_target(
        target
    )


    if not target:
        return None


    # -----------------------------------------------------
    # Known website
    # -----------------------------------------------------

    keyword = (
        get_website_key(
            target
        )
    )


    if keyword:

        return close_tab(
            keyword
        )


    # -----------------------------------------------------
    # Domain supplied directly
    # -----------------------------------------------------

    cleaned = (
        target
        .lower()
        .strip()
    )


    cleaned = re.sub(
        r"^https?://",
        "",
        cleaned
    )


    cleaned = re.sub(
        r"^www\.",
        "",
        cleaned
    )


    cleaned = (
        cleaned
        .split(
            "/",
            1
        )[0]
    )


    if "." in cleaned:

        return close_tab(
            cleaned
        )


    return (
        f"I could not identify the "
        f"{target} website tab."
    )


# =========================================================
# DIRECT STRUCTURED EXECUTOR
# =========================================================

def execute_structured_intent(data):

    if not isinstance(
        data,
        dict
    ):

        return None


    intent = (
        str(
            data.get(
                "intent",
                "UNKNOWN"
            )
        )
        .strip()
        .upper()
    )


    target = _clean_target(
        data.get(
            "target",
            ""
        )
    )


    value = _clean_target(
        data.get(
            "value",
            ""
        )
    )


    logger.info(
        (
            "Direct AI Executor | "
            "intent=%s | target='%s' | value='%s'"
        ),
        intent,
        target,
        value
    )


    # =====================================================
    # APP CONTROL
    # =====================================================

    if intent == "OPEN_TARGET":
        if not target:
            return None
        return open_target(target, expected_type="any")

    if intent == "OPEN_APP":

        if not target:
            return None

        result = open_target(
            target,
            expected_type="app",
        )

        if result:
            return result

        return (
            f"I could not find an installed "
            f"app named {target}."
        )


    if intent == "CLOSE_APP":

        if not target:
            return None


        result = close_app(
            target
        )


        if result:
            return result


        return (
            f"I could not safely find a running "
            f"app named {target}."
        )


    # =====================================================
    # FILE / FOLDER
    # =====================================================

    if intent in {
        "OPEN_FOLDER",
        "OPEN_FILE"
    }:

        if not target:
            return None

        expected_type = "folder" if intent == "OPEN_FOLDER" else "file"
        result = open_target(
            target,
            expected_type=expected_type,
        )

        if result:
            return result

        return (
            f"I could not find {target}."
        )


    # =====================================================
    # V16.0-V16.3 - INTELLIGENCE
    # =====================================================

    if intent == "LAPTOP_AWARENESS_STATUS":
        return format_awareness_status(refresh_apps=False)

    if intent == "LAPTOP_AWARENESS_REFRESH":
        return refresh_laptop_awareness()

    if intent == "APP_INTELLIGENCE_STATUS":
        return format_app_inventory_status()

    if intent == "APP_INTELLIGENCE_REFRESH":
        return refresh_app_inventory_async()

    if intent == "APP_INTELLIGENCE_LIST":
        return list_known_apps(20)

    if intent == "CONTENT_INDEX_BUILD":
        return build_content_index_async(force=value.lower() == "force")

    if intent == "CONTENT_INDEX_STATUS":
        return content_index_status()

    if intent == "CONTENT_SEARCH":
        if not target:
            return None
        extension_filter = None
        if value.lower().strip() in {"pdf", ".pdf"}:
            extension_filter = {".pdf"}
        return format_content_search(
            target,
            limit=5,
            extensions=extension_filter,
        )

    if intent == "TARGET_RESOLVE":
        if not target:
            return None
        return format_target_resolution(target)

    if intent == "SYSTEM_STATUS":
        return format_system_status()

    if intent == "PERFORMANCE_STATUS":
        return format_performance_status()

    if intent == "PHONE_STATUS":
        return format_phone_bridge_status()

    if intent == "PHONE_PAIR":
        return format_phone_pairing_code()

    if intent == "PHONE_LIST":
        return format_phone_list()

    if intent == "PHONE_NOTIFICATIONS":
        return format_phone_notifications(target=target or None, limit=5)

    if intent == "PHONE_FLASH":
        if value.lower() not in {"on", "off"}:
            return "Tell me whether to turn the phone flash on or off."
        return phone_flash(value.lower() == "on", target=target or None)

    if intent == "PHONE_ACCEPT_CALL":
        return phone_accept_call(target=target or None)

    if intent == "PHONE_REJECT_CALL":
        return phone_reject_call(target=target or None)

    if intent == "PHONE_CAMERA_SNAPSHOT":
        return phone_camera_snapshot(target=target or None)

    if intent == "PHONE_SCREEN_OPEN":
        return open_phone_screen(target=target or None)

    # =====================================================
    # PHASE 2A - FILE / WORKSPACE
    # =====================================================

    if intent == "FILE_SEARCH":
        if not target:
            return None
        kind = value.lower() if value.lower() in {"file", "folder", "any"} else "any"
        return find_only(target, kind=kind, limit=5)

    if intent == "FILE_INDEX_BUILD":
        return start_index_build(background=True)

    if intent == "FILE_INDEX_STATUS":
        return get_index_status()

    if intent == "OPEN_SEARCH_RESULT":
        number = value or target
        return open_search_result(number)

    if intent == "RECENT_FILES":
        return list_recent_files(5)

    if intent == "OPEN_RECENT_FILE":
        return open_recent_file(value or target or 1)

    # =====================================================
    # PHASE 2B - SAFE FILE OPERATIONS
    # =====================================================

    if intent == "FILE_CREATE_FOLDER":
        return create_folder(target, value or "desktop")

    if intent == "FILE_CREATE_FILE":
        return create_file(target, value or "desktop")

    if intent == "FILE_RENAME":
        if not target or not value:
            return "Tell me the item and its new name."
        return rename_reference(target, value)

    if intent == "FILE_COPY":
        if not target or not value:
            return "Tell me what to copy and where to copy it."
        return copy_reference(target, value)

    if intent == "FILE_MOVE":
        if not target or not value:
            return "Tell me what to move and where to move it."
        return move_reference(target, value)

    if intent == "FILE_DELETE":
        return request_delete_reference(target)

    # =====================================================
    # PHASE 2B - NOTES / TO-DO
    # =====================================================

    if intent == "NOTE_ADD":
        return add_note(value or target)

    if intent == "NOTE_LIST":
        return list_notes()

    if intent == "NOTE_DELETE":
        return delete_note(value or target)

    if intent == "TODO_ADD":
        return add_todo(value or target)

    if intent == "TODO_LIST":
        return list_todos()

    if intent == "TODO_COMPLETE":
        return complete_todo(value or target)

    if intent == "TODO_DELETE":
        return delete_todo(value or target)

    # =====================================================
    # PHASE 2A - CLIPBOARD
    # =====================================================

    if intent == "CLIPBOARD_READ":
        return read_clipboard()

    if intent == "CLIPBOARD_WRITE":
        return write_clipboard(value or target)

    if intent == "CLIPBOARD_CLEAR":
        return clear_clipboard()

    # =====================================================
    # PHASE 2A - WINDOW CONTROL
    # =====================================================

    if intent == "WINDOW_LIST":
        return list_open_windows()

    if intent == "WINDOW_MINIMIZE":
        if not target or target.lower() == "current":
            return minimize_window("current")
        return window_target_action("minimize", target)

    if intent == "WINDOW_MAXIMIZE":
        if not target or target.lower() == "current":
            return maximize_window("current")
        return window_target_action("maximize", target)

    if intent == "WINDOW_RESTORE":
        if not target or target.lower() == "current":
            return restore_window("current")
        return window_target_action("restore", target)

    if intent == "WINDOW_FOCUS":
        if not target:
            return None
        return window_target_action("focus", target)

    # =====================================================
    # WEBSITE
    # =====================================================

    if intent == "OPEN_WEBSITE":

        return _open_website_direct(
            target
        )


    if intent == "CLOSE_WEBSITE":

        return _close_website_direct(
            target
        )


    # =====================================================
    # SEARCH
    # =====================================================

    if intent == "WEB_SEARCH":

        if not target:
            return None


        result = google_search(
            target
        )


        if result:
            return result


        return (
            "I could not open the web search."
        )


    if intent == "YOUTUBE_SEARCH":

        if not target:
            return None


        result = youtube_search(
            target
        )


        if result:
            return result


        return (
            "I could not open the YouTube search."
        )


    # =====================================================
    # SCREEN
    # =====================================================

    if intent == "TAKE_SCREENSHOT":

        return take_screenshot()


    if intent == "SCREEN_ANALYZE":

        return analyze_screen()


    # =====================================================
    # BATTERY
    # =====================================================

    if intent == "BATTERY_STATUS":

        return get_battery()


    # =====================================================
    # VOLUME
    # =====================================================

    if intent == "VOLUME_UP":

        return volume_up()


    if intent == "VOLUME_DOWN":

        return volume_down()


    if intent == "VOLUME_MAX":

        return volume_max()


    if intent == "VOLUME_MIN":

        return volume_min()


    if intent == "VOLUME_SET":

        normalized_value = value.lower().strip()

        if normalized_value in {"half", "aadha", "50 percent", "50%"}:
            return set_volume(50)

        if normalized_value in {"full", "maximum", "max", "100 percent", "100%"}:
            return set_volume(100)

        if normalized_value in {"minimum", "min", "zero", "0 percent", "0%"}:
            return set_volume(0)

        match = re.search(
            r"\d{1,3}",
            normalized_value
        )

        if not match:
            return "Tell me a volume value from 0 to 100."

        return set_volume(
            int(match.group(0))
        )


    if intent == "VOLUME_MUTE":

        return mute_volume()


    if intent == "VOLUME_UNMUTE":

        return unmute_volume()


    if intent == "BRIGHTNESS_UP":

        return brightness_up()


    if intent == "BRIGHTNESS_DOWN":

        return brightness_down()


    if intent == "BRIGHTNESS_SET":

        normalized_value = value.lower().strip()

        if normalized_value in {"half", "aadhi", "50 percent", "50%"}:
            return set_brightness(50)

        if normalized_value in {"full", "maximum", "max", "100 percent", "100%"}:
            return set_brightness(100)

        if normalized_value in {"minimum", "min", "zero", "0 percent", "0%"}:
            return set_brightness(0)

        match = re.search(
            r"\d{1,3}",
            normalized_value
        )

        if not match:
            return "Tell me a brightness value from 0 to 100."

        return set_brightness(
            int(match.group(0))
        )


    # =====================================================
    # VERIFIED WINDOWS QUICK CONTROLS
    # =====================================================

    quick_dispatch = {
        "WIFI_ON": wifi_on,
        "WIFI_OFF": wifi_off,
        "BLUETOOTH_ON": bluetooth_on,
        "BLUETOOTH_OFF": bluetooth_off,
        "AIRPLANE_MODE_ON": airplane_mode_on,
        "AIRPLANE_MODE_OFF": airplane_mode_off,
        "ENERGY_SAVER_ON": energy_saver_on,
        "ENERGY_SAVER_OFF": energy_saver_off,
        "LIVE_CAPTIONS_ON": live_captions_on,
        "LIVE_CAPTIONS_OFF": live_captions_off,
        "MOBILE_HOTSPOT_ON": mobile_hotspot_on,
        "MOBILE_HOTSPOT_OFF": mobile_hotspot_off,
        "NIGHT_LIGHT_ON": night_light_on,
        "NIGHT_LIGHT_OFF": night_light_off,
        "NEARBY_SHARING_ON": nearby_sharing_on,
        "NEARBY_SHARING_OFF": nearby_sharing_off,
        "ACCESSIBILITY_PANEL": open_accessibility_panel,
        "CAST_PANEL": open_cast_panel,
        "PROJECT_PANEL": open_project_panel,
    }

    if intent in quick_dispatch:
        return quick_dispatch[intent]()


    # =====================================================
    # SETTINGS
    # =====================================================

    if intent == "OPEN_WIFI_SETTINGS":

        return open_wifi_settings()


    if intent == "OPEN_BLUETOOTH_SETTINGS":

        return open_bluetooth_settings()


    if intent == "OPEN_SOUND_SETTINGS":

        return open_sound_settings()


    # =====================================================
    # POWER / SECURITY
    # =====================================================

    if intent == "LOCK_PC":

        return lock_pc()


    if intent == "SHUTDOWN_PC":

        # IMPORTANT:
        # shutdown_pc() itself performs confirmation
        # and identity verification.
        return shutdown_pc()


    if intent == "RESTART_PC":

        # Existing confirmation/security remains intact.
        return restart_pc()


    if intent == "CANCEL_SHUTDOWN":

        return cancel_shutdown()




    # =====================================================
    # UNKNOWN
    # =====================================================

    return None


# =========================================================
# PUBLIC AI EXECUTOR
# =========================================================

def ai_execute(user_command):

    if not user_command:

        return None


    try:

        data = understand_command(
            user_command
        )


        if not isinstance(
            data,
            dict
        ):

            logger.warning(
                "AI Router returned a non-dict result"
            )

            return (
                "I could not understand that computer action."
            )


        intent = (
            str(
                data.get(
                    "intent",
                    "UNKNOWN"
                )
            )
            .strip()
            .upper()
        )


        # UNKNOWN means the router did not identify a supported
        # computer action. main.py decides whether it should be
        # treated as ordinary conversation.
        if intent == "UNKNOWN":

            return None


        result = execute_structured_intent(
            data
        )


        if result:

            return result


        # A real structured action was identified but produced no
        # response. Never silently turn that failed command into a
        # conversational AI question.
        logger.warning(
            "Structured action returned no response | intent=%s",
            intent
        )

        return (
            "I could not complete that computer action."
        )


    except Exception as error:

        logger.exception(
            "AI Executor failed: %s",
            error
        )


        return (
            "I could not complete that computer action."
        )
