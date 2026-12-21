import ast
import sys
from .command_handlers import ORDERED_COMMAND_HANDLERS
import importlib
import os
import re
import subprocess
from pathlib import Path

from .config_loader import (
    get_assistant_name,
    get_numbered_selection_config,
    get_wake_prefixes,
    load_app_aliases,
)
from .action_memory import GLOBAL_ACTION_MEMORY
from .numbered_selection import parse_numbered_selection

_YT_NOISE_TERMS = (
    "youtube", "you tube", "per", "par", "pe", "me", "mein", "on", "play",
    "kar", "karo", "karde", "chala", "chalao", "search", "khol", "kholo",
    "open", "ka", "ki", "ke", "latest", "newest", "recent", "naya", "naye",
    "new", "video", "song", "gaana", "gana", "gaane", get_assistant_name(),
)
_YT_NOISE = re.compile(
    r"\b(?:" + "|".join(re.escape(term) for term in _YT_NOISE_TERMS) + r")\b",
    re.I,
)
_YT_CLOSE = re.compile(r"\b(close|band|bandh|exit|stop|hata|hatao|quit)\b", re.I)
_YT_LATEST = re.compile(r"\b(latest|newest|recent|naya|naye|new)\b", re.I)

def _handle_youtube(c):
    import urllib.parse, urllib.request, webbrowser
    if _YT_CLOSE.search(c):
        from .agent.tool_registry import tool_window_control
        return tool_window_control("close", "youtube")
    q = re.sub(r"\s+", " ", _YT_NOISE.sub(" ", c)).strip()
    if not q:
        webbrowser.open("https://www.youtube.com")
        return "YouTube khol diya."
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q)
    if _YT_LATEST.search(c):
        url += "&sp=CAI%3D"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Language": "en-US,en;q=0.9"})
        html = urllib.request.urlopen(req, timeout=4).read().decode("utf-8", "ignore")
        ids = re.findall(r'"videoRenderer":{"videoId":"([\w-]{11})"', html)
        if ids:
            webbrowser.open("https://www.youtube.com/watch?v=" + ids[0])
            return f"Playing {q} on YouTube."
    except Exception:
        pass
    webbrowser.open(url)
    return f"YouTube pe '{q}' search khol diya."


from .battery import get_battery
from .browser import open_website
from .app_launcher import open_app, close_app
from .file_manager import (
    find_and_open,
    find_only,
    open_search_result,
    close_search_result,
    close_known_folder,
    list_recent_files,
    open_recent_file,
    start_index_build,
    get_index_status,
    resolve_path_reference,
)

from .target_resolver import (
    open_target,
    select_disambiguation_candidate,
    window_target_action,
    format_target_resolution,
)
from .laptop_awareness import (
    format_awareness_status,
    refresh_laptop_awareness,
)
from .system_intelligence import (
    format_system_status,
    start_system_intelligence,
)
from .performance_metrics import (
    format_performance_status,
    timed_call,
)
from .phone_control import (
    format_phone_bridge_status,
    format_phone_pairing_code,
    format_phone_list,
    format_phone_notifications,
    format_phone_notification_diagnostics,
    phone_notification_relay_test,
    format_phone_sms,
    format_phone_calls,
    phone_flash,
    format_phone_control_status,
    phone_set_brightness,
    phone_brightness_step,
    phone_set_auto_brightness,
    phone_set_volume,
    phone_volume_step,
    phone_mute_media,
    phone_set_ringer_mode,
    phone_set_auto_rotate,
    phone_set_screen_timeout,
    phone_set_dnd,
    phone_lock,
    phone_accept_call,
    phone_reject_call,
    phone_camera_snapshot,
    phone_screen_snapshot,
    open_phone_screen,
    open_phone_camera,
    request_send_sms,
    handle_pending_phone_confirmation,
    request_unpair_phone,
)
from .phone_bridge import (
    start_phone_bridge,
    stop_phone_bridge,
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
    close_window_by_title,
    close_all_windows_except,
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
    handle_pending_delete_confirmation,
    cancel_pending_delete,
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
from .vision import analyze_screen, analyze_image_or_handwriting, export_last_analysis_to_pdf, get_last_pdf_path_info
from .security_guardian import (
    start_security_guardian,
    stop_security_guardian,
    security_guardian_status,
    list_security_events,
    list_security_alerts,
    describe_url_scan,
    describe_file_scan,
)

from .security_response import (
    request_quarantine_reference,
    request_quarantine_latest_alert,
    request_restore_quarantine,
    request_delete_quarantine,
    list_quarantine,
    quarantine_status,
    handle_pending_security_confirmation,
    cancel_pending_security_action,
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
    wifi_status,
    bluetooth_status,
    airplane_mode_status,
    energy_saver_status,
    mobile_hotspot_status,
    night_light_status,
    nearby_sharing_status,
    live_captions_status,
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


# =========================================================
# V11 KNOWN WINDOW TARGET NORMALIZATION
# =========================================================

def _canonical_window_target(value):
    target = re.sub(r"\s+", " ", str(value or "").lower().strip())
    for canonical, aliases in load_app_aliases()["app_aliases"].items():
        if target == str(canonical).lower() or target in {
            str(alias).lower() for alias in aliases
        }:
            return str(canonical)
    return target


def _configured_app_targets():
    return {
        re.sub(r"\s+", " ", str(name).strip().lower())
        for canonical, aliases in load_app_aliases()["app_aliases"].items()
        for name in (canonical, *aliases)
    }


def _configured_app_command(command):
    for canonical, aliases in load_app_aliases()["app_aliases"].items():
        for name in (canonical, *aliases):
            name = re.sub(r"\s+", " ", str(name).strip().lower())
            if command == f"open {name}":
                return open_target(str(canonical), expected_type="app")
            if command == f"close {name}":
                from .agent.tool_registry import tool_window_control
                return tool_window_control("close", str(canonical))
    return None


# =========================================================
# SAFE FILE EXPLORER WINDOW CLOSE
#
# IMPORTANT:
# We DO NOT taskkill explorer.exe anymore.
# explorer.exe also controls Windows desktop/taskbar.
#
# This closes only currently open File Explorer windows.
# =========================================================

def close_file_explorer_windows():

    powershell_script = r"""
$Shell = New-Object -ComObject Shell.Application

$Windows = @(
    $Shell.Windows() |
    Where-Object {
        $_.FullName -and
        ([System.IO.Path]::GetFileName($_.FullName) -ieq "explorer.exe")
    }
)

$Count = $Windows.Count

$Windows | ForEach-Object {
    $_.Quit()
}

Write-Output $Count
"""

    try:

        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                powershell_script
            ],
            capture_output=True,
            text=True,
            timeout=5
        )

        if result.returncode != 0:

            logger.warning(
                "Could not close File Explorer windows: %s",
                result.stderr.strip()
            )

            return (
                "I could not close File Explorer."
            )


        output = result.stdout.strip()

        try:
            closed_count = int(
                output.splitlines()[-1]
            )

        except Exception:
            closed_count = 0


        if closed_count > 0:

            logger.info(
                "Closed %s File Explorer window(s)",
                closed_count
            )

            return (
                f"Closed {closed_count} "
                "File Explorer window"
                + (
                    "s."
                    if closed_count != 1
                    else "."
                )
            )


        return (
            "No File Explorer windows are open."
        )


    except subprocess.TimeoutExpired:

        logger.warning(
            "Closing File Explorer windows timed out"
        )

        return (
            "File Explorer took too long to respond."
        )


    except Exception:

        logger.exception(
            "Safe File Explorer close failed"
        )

        return (
            "I could not close File Explorer."
        )


# =========================================================
# VISION / CLEANUP COMMANDS (confirmation gated)
# =========================================================

VISION_REQUIRE_CONFIRM = True      # False => screenshot bhejne se pehle poochna band
_PENDING_ACTION = {"name": None, "arg": None, "ts": 0.0}
_CONFIRM_TTL_SECONDS = 25
_YES_WORDS = {"haan", "han", "haa", "ha", "yes", "yeah", "yep", "ok", "okay", "confirm", "sure", "kardo", "theek", "thik"}
_NO_WORDS = {"nahi", "nahin", "no", "nope", "mat", "cancel", "ruk", "ruko", "stop"}
_QUESTION_WORDS = ("kitni", "kitna", "kitne", "how much", "check", "batao", "bata ", "kya hai", "status", "usage", "available", "?")


def _vision_run(name, arg):
    from .agent import vision_agent as va
    if name == "screen":
        return va.analyze_screen(arg)
    if name == "organize":
        return va.organize_folder(arg)
    if name == "boost":
        return va.boost_system_performance()
    return None


def _vision_ask(name, arg, question):
    import time as _t
    _PENDING_ACTION.update(name=name, arg=arg, ts=_t.time())
    return question + " (haan / nahi)"


def _handle_vision_commands(c):
    """Returns a reply string if the command was handled, else None."""
    import time as _t
    words = set(re.findall(r"[a-z]+", c))

    # 1) answer to a pending confirmation
    if _PENDING_ACTION["name"]:
        name, arg = _PENDING_ACTION["name"], _PENDING_ACTION["arg"]
        fresh = (_t.time() - _PENDING_ACTION["ts"]) <= _CONFIRM_TTL_SECONDS
        _PENDING_ACTION["name"] = None
        if fresh:
            if words & _NO_WORDS:
                return "Theek hai, cancel kar diya."
            if words & _YES_WORDS:
                return _vision_run(name, arg)
        # anything else: treat as a normal new command

    from .agent import vision_agent as va

    # 2) undo organize (safe, immediate)
    if "undo" in words and "organize" in words or "organize wapas" in c:
        return va.undo_last_organize("desktop" if "desktop" in c else "downloads" if "download" in c else "")

    # 3) screen reading: screenshot goes to cloud => ask first
    if any(w in c for w in ("screen par kya", "screen pe kya", "what is on my screen", "read my screen", "screen dekho", "screen padh", "look at my screen")):
        if VISION_REQUIRE_CONFIRM:
            return _vision_ask("screen", c, "Main screen ka screenshot Groq cloud pe bhejunga")
        return va.analyze_screen(c)

    # 4) organize Downloads / Desktop (Documents refused)
    if any(w in c for w in ("organize download", "downloads organize", "downloads saaf", "organize desktop", "desktop organize")):
        target = "desktop" if "desktop" in c else "downloads"
        return _vision_ask("organize", target, f"{target.title()} ki files category folders me move karunga (undo ho sakta hai)")

    # 5) temp cleanup: imperative phrases only, never for questions
    if (any(w in c for w in ("system boost", "boost system", "clean temp", "temp clean", "temp saaf", "pc fast kar", "memory clean", "ram free kar", "ram saaf"))
            and not any(q in c for q in _QUESTION_WORDS)):
        return _vision_ask("boost", "", "Temp folder ki 24 ghante se purani files delete karunga")

    # 6) clipboard (secret-looking text is refused inside)
    if any(w in c for w in ("clipboard padh", "clipboard read", "clipboard summar", "clipboard explain", "clipboard me kya", "clipboard mein kya", "clipboard kya", "jo copy kiya", "copied text", "copy kiya hua")):
        return va.process_clipboard(c)

    # 7) keyboard shortcuts: short commands only (avoid hijacking long sentences)
    if len(c.split()) <= 6 and any(w in c for w in ("scroll down", "neeche scroll", "niche scroll", "scroll up", "upar scroll", "new tab", "naya tab", "close tab", "tab band", "ye tab band", "next tab", "switch tab", "agla tab", "previous tab", "pichla tab", "fullscreen", "full screen", "save file", "file save")):
        res = va.trigger_app_shortcut(c)
        if res:
            return res
    return None


# =========================================================
# APPS-FIRST OPEN  (Drop 2.1)
# =========================================================

def _open_catalog_first(command):
    """Catalog apps open through the verified open_app tool. None = not a catalog launch request (or it failed),
    so the caller continues with the old handlers."""
    try:
        from .core.features import is_enabled
        if not is_enabled("open_app_first"):
            return None
        from .core.intent_lexicon import extract_open_target
        from .core.app_catalog import find_app
        target = extract_open_target(command)
        if not target or find_app(target) is None:
            return None
        from .core.results import Status
        from .core.tool_spec import execute_tool
        res = execute_tool("open_app", {"name": target})
    except Exception:
        logger.exception("catalog open failed; falling back to the old handlers")
        return None
    if res.status in (Status.OK, Status.UNVERIFIED) and res.message:
        return res.message
    return None


def _open_prefer_app(name):
    """Verified open_app tool first. Returns the spoken reply, or None so the caller falls back to the old
    any-target resolver (files, folders, ambiguity messages ...)."""
    try:
        from .core.features import is_enabled
        if not is_enabled("open_app_first"):
            return None
        from .core.results import Status
        from .core.tool_spec import execute_tool
        res = execute_tool("open_app", {"name": name})
    except Exception:
        logger.exception("open_app tool failed; falling back to the unified resolver")
        return None
    if res.status in (Status.OK, Status.UNVERIFIED) and res.message:
        return res.message
    return None


# =========================================================
# MAIN COMMAND EXECUTOR
# =========================================================

_DYNAMIC_COMMAND_HANDLERS = None


def _get_dynamic_command_handlers():
    """Load only modules explicitly opting in with JARVIS_COMMAND_MODULE = True."""
    global _DYNAMIC_COMMAND_HANDLERS
    if _DYNAMIC_COMMAND_HANDLERS is not None:
        return _DYNAMIC_COMMAND_HANDLERS

    src_root = Path(__file__).resolve().parent
    package_root = __package__ or "src"
    handlers = []
    for path in src_root.rglob("*.py"):
        if "__pycache__" in path.parts or path.name == "__init__.py":
            continue
        try:
            tree = ast.parse(path.read_text(encoding="utf-8-sig"))
            opted_in = any(
                isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == "JARVIS_COMMAND_MODULE" for target in node.targets)
                and ast.literal_eval(node.value) is True
                for node in tree.body
            )
        except (OSError, SyntaxError, ValueError):
            continue
        if not opted_in:
            continue
        relative = path.relative_to(src_root).with_suffix("")
        module_name = ".".join((package_root, *relative.parts))
        try:
            module = importlib.import_module(module_name)
            exported = getattr(module, "JARVIS_COMMAND_HANDLERS", ())
            handlers.extend(fn for fn in exported if callable(fn))
        except Exception:
            logger.exception("Opt-in command module failed to load: %s", module_name)

    _DYNAMIC_COMMAND_HANDLERS = handlers
    return handlers


def _handle_numbered_selection(command):
    raw_command = str(command or "").strip().strip(' \t\r\n"\'`“”‘’')
    wake_prefixes = "|".join(
        re.escape(str(prefix)) for prefix in get_wake_prefixes()
    )
    raw_command = re.sub(
        rf"^(?:(?:{wake_prefixes})\s+)?{re.escape(get_assistant_name())}\b[\s,;:!.-]*",
        "",
        raw_command,
        flags=re.IGNORECASE,
    ).strip()
    selection = parse_numbered_selection(raw_command)
    if not selection:
        GLOBAL_ACTION_MEMORY.clear_disambiguation()
        return None

    pending = GLOBAL_ACTION_MEMORY.get_disambiguation()
    if pending:
        selected = select_disambiguation_candidate(selection["index"])
        if selected is not None:
            return selected

    selection_config = get_numbered_selection_config()
    if (
        selection["explicit_result"]
        or selection["prefix"] in selection_config["result_selection_prefixes"]
    ):
        return open_search_result(str(selection["index"]))
    return None


@timed_call("deterministic_command")
def execute_command(command):
    if command:
        selection_result = _handle_numbered_selection(command)
        if selection_result is not None:
            return selection_result
        _c_low = str(command).lower().strip()
        _normalized = re.sub(r"[^a-z0-9]+", " ", _c_low).strip()

        from .routing_policy import classify_filesystem_request
        filesystem_request = classify_filesystem_request(command)
        if filesystem_request:
            return find_only(
                filesystem_request["target"],
                kind=filesystem_request["kind"],
                limit=5,
            )

        # Keep simple conversational controls local and ahead of all LLM routers.
        if _normalized in {
            "exit", "quit", "bye", "goodbye", "good bye", "okay exit",
            "ok exit", "band karo",
        }:
            return "__EXIT__"

        _td_blocked = re.search(
            r"\b(?:open|close|create|delete|rename|move|copy|file|folder|complexity|table)\b",
            _normalized,
        )
        _td_time = bool(re.search(
            r"\b(?:what(?:s| is| s)? (?:the )?(?:current |local )?time|tell me (?:the )?(?:current )?time|"
            r"current time|local time|time kya|kya time|kitne baje|samay|taim|time and date|date and time)\b",
            _normalized,
        )) or _normalized == "time"
        _td_date = bool(re.search(
            r"\b(?:what(?:s| is| s)? (?:the )?(?:current |today(?: s|s)? )?date|tell me (?:the )?(?:today(?: s|s)? )?date|"
            r"today(?: s|s)? date|date kya|kya date|tarikh|time and date|date and time)\b",
            _normalized,
        )) or _normalized == "date"
        if not _td_blocked and (_td_time or _td_date):
            from datetime import datetime
            now = datetime.now()
            asks_time = _td_time
            asks_date = _td_date
            if asks_time and asks_date:
                return now.strftime("It is %I:%M %p on %A, %B %d, %Y.")
            if asks_date:
                return now.strftime("Today is %A, %B %d, %Y.")
            return now.strftime("The current local time is %I:%M %p.")

        if (
            not re.search(
                r"\b(?:phone|timeout|cast|project|full ?screen|screenshot|screen ?shot|pdf)\b",
                _normalized,
            )
            and any(phrase in _normalized for phrase in (
                "what is on my screen", "whats on my screen", "what s on my screen", "read my screen",
                "screen pe kya hai", "screen par kya hai", "screen per kya hai",
                "screen dekh", "skreen dekh",
                "explain my screen", "explain this screen",
                "describe my screen", "describe this screen",
                "check my screen", "look at my screen", "see my screen",
                "analyze screen", "analyse screen",
                "analyze my screen", "analyse my screen",
                "analyze this screen", "analyse this screen",
                "analyze the screen", "analyse the screen",
                "screen padh", "screen check",
            ))
        ):
            try:
                from .vision import analyze_screen as _analyze_screen
                _screen_result = _analyze_screen(str(command))
                return str(_screen_result or "I could not read the screen right now.")
            except Exception as _screen_error:
                logger.exception("Screen analysis failed")
                return f"I could not analyze the screen: {_screen_error}"

        _vis_res = _handle_vision_commands(_c_low)
        if _vis_res is not None:
            return _vis_res
        _app_res = _open_catalog_first(command)
        if _app_res is not None:
            return _app_res
        if (
            "youtube" in _c_low
            or "you tube" in _c_low
            or (
                any(m in _c_low for m in ("video", "song", "gaana", "gana"))
                and any(a in _c_low for a in ("play", "chala", "chalao", "search"))
                and any(y in _c_low for y in ("youtube", "latest", "naya", "naye", "new", "recent"))
                and not any(f in _c_low for f in ("folder", "file", "delete", "move", "copy", "rename"))
            )
        ):
            _yt_res = _handle_youtube(_c_low)
            if _yt_res:
                return _yt_res
        if any(p in _c_low for p in ("reveal in explorer", "show in explorer", "show in folder", "folder mein dikha")):
            try:
                from .file_actions import reveal_in_explorer
                from .vision import get_last_pdf_path
                target_p = get_last_pdf_path()
                if target_p:
                    reveal_in_explorer(target_p)
                    return f"Revealed in File Explorer: {target_p}"
                return "Abhi tak koi PDF export nahi hui."
            except Exception:
                pass
        if any(p in _c_low for p in ("iska pdf bana", "pdf bana do", "make pdf", "export to pdf", "save as pdf", "convert to pdf")):
            return export_last_analysis_to_pdf()
        if any(p in _c_low for p in ("kitni ram", "ram kitni", "how much ram", "ram status", "memory status", "available ram")):
            import psutil
            vm = psutil.virtual_memory()
            free_gb = vm.available / (1024 ** 3)
            total_gb = vm.total / (1024 ** 3)
            return f"Boss, abhi {free_gb:.1f} GB RAM free hai (out of {total_gb:.1f} GB, {vm.percent}% used)."
        # Smart File Explorer / File Manager window switcher
        if any(k in _c_low for k in ("switch to file manager", "switch to file explorer", "switch to explorer", "file manager par jao", "file explorer kholo", "switch to downloads", "switch to this pc")):
            try:
                import ctypes
                import psutil
                user32 = ctypes.windll.user32
                found_hwnd = None

                def _enum_cb(hwnd, _):
                    nonlocal found_hwnd
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    length = user32.GetWindowTextLengthW(hwnd)
                    if length <= 0:
                        return True
                    buf = ctypes.create_unicode_buffer(length + 1)
                    user32.GetWindowTextW(hwnd, buf, length + 1)
                    title = buf.value.strip()
                    if not title or title in ("Program Manager", "Windows Input Experience", "Settings"):
                        return True
                    pid = ctypes.c_ulong()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                    try:
                        pname = psutil.Process(pid.value).name().lower()
                        if pname == "explorer.exe" or "file explorer" in title.lower():
                            found_hwnd = (hwnd, title)
                            return False
                    except Exception:
                        pass
                    return True

                WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
                user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
                if found_hwnd:
                    hwnd, title = found_hwnd
                    if user32.IsIconic(hwnd):
                        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                    user32.SetForegroundWindow(hwnd)
                    return f"Switched to File Explorer ({title})."
                else:
                    os.startfile("explorer.exe")
                    return "Opened File Explorer."
            except Exception:
                pass




    if not command:
        return None


    # Keep a case-preserving normalized copy for operations where the user's
    # exact spelling matters (file/folder names). Routing still uses the
    # lower-case command below.
    raw_command = str(command).strip()
    raw_command = raw_command.strip(' \t\r\n\"\'`“”‘’')
    raw_command = re.sub(r"\s+", " ", raw_command)
    wake_prefixes = "|".join(
        re.escape(str(prefix)) for prefix in get_wake_prefixes()
    )
    raw_command = re.sub(
        rf"^(?:(?:{wake_prefixes})\s+)?{re.escape(get_assistant_name())}\b[\s,;:!.-]*",
        "",
        raw_command,
        flags=re.IGNORECASE,
    ).strip()

    if not raw_command:
        return None

    command = raw_command.lower()
    numbered_selection = parse_numbered_selection(command)
    if numbered_selection:
        pending_disambiguation = GLOBAL_ACTION_MEMORY.get_disambiguation()
        if pending_disambiguation:
            selected = select_disambiguation_candidate(numbered_selection["index"])
            if selected is not None:
                return selected
        selection_config = get_numbered_selection_config()
        if (
            numbered_selection["explicit_result"]
            or numbered_selection["prefix"]
            in selection_config["result_selection_prefixes"]
        ):
            return open_search_result(str(numbered_selection["index"]))

    configured_app_result = _configured_app_command(command)
    if configured_app_result is not None:
        return configured_app_result

    command = command.replace(
        "wi fi",
        "wifi"
    ).replace(
        "blue tooth",
        "bluetooth"
    )
    command = command.replace("aeroplane", "airplane").replace("aero plane", "airplane")

    # Phone actions that can send data or change pairing require explicit
    # confirmation and are consumed before ordinary command routing.
    pending_phone_result = handle_pending_phone_confirmation(command)
    if pending_phone_result is not None:
        return pending_phone_result

    # Phase 3C security-response confirmations are checked before normal
    # routing. They consume only explicit yes/no confirmation phrases.
    pending_security_result = handle_pending_security_confirmation(command)
    if pending_security_result is not None:
        return pending_security_result

    # Phase 2B delete confirmation remains deterministic as well.
    pending_delete_result = handle_pending_delete_confirmation(command)
    if pending_delete_result is not None:
        return pending_delete_result

    # Modular domain handlers (src/command_handlers/)
    _self_mod = sys.modules[__name__]
    for _domain_handler in ORDERED_COMMAND_HANDLERS:
        _domain_result = _domain_handler(command, raw_command, _self_mod)
        if _domain_result is not None:
            return _domain_result

    # =====================================================
    # WEBSITE COMMANDS
    # =====================================================

    try:

        result = open_website(
            command
        )

        if result:

            return result

    except Exception:

        logger.exception(
            "Website command failed"
        )


    # =====================================================
    # V16 TARGET OPEN ROUTING
    # Explicit file/folder forms are handled below; generic "open my X"
    # is handled by the unified resolver after those forms.
    # =====================================================

    # Preserve the V15.x natural local-search behavior for generic
    # "find my X" / "locate X" phrases. More specific file/content search
    # commands were already handled above, so this is only the fallback.
    generic_find_target = re.fullmatch(
        r"(?:find|locate)\s+(?:my\s+)?(.+)",
        command,
    )
    if generic_find_target:
        target = generic_find_target.group(1).strip()
        if target:
            return open_target(target, expected_type="any")

    # =====================================================
    # V16.1 - EXPLICIT LOCAL FILE/FOLDER OPEN
    # Unified target resolver + fuzzy matching.
    # =====================================================

    explicit_local_open = re.fullmatch(
        r"open\s+(?:my\s+)?(.+?)\s+(folder|file)",
        command,
    )
    leading_local_open = re.fullmatch(
        r"open\s+(?:my\s+)?(folder|file)\s+(.+)",
        command,
    )

    if explicit_local_open:
        target = explicit_local_open.group(1).strip()
        kind_word = explicit_local_open.group(2)
        return open_target(target, expected_type=kind_word)

    if leading_local_open:
        kind_word = leading_local_open.group(1)
        target = leading_local_open.group(2).strip()
        return open_target(target, expected_type=kind_word)

    trailing_local_open = re.fullmatch(
        (
            r"(?:my\s+)?(.+?)\s+(folder|file)\s+"
            r"(?:open|khol|kholo|khol\s+do|khol\s+de)"
        ),
        command,
    )

    if trailing_local_open:
        target = trailing_local_open.group(1).strip()
        kind_word = trailing_local_open.group(2)
        return open_target(target, expected_type=kind_word)


    # =====================================================
    # V16.1/V16.2 - UNIFIED AUTOMATIC TARGET OPEN
    # Apps, existing windows, files, folders and safe launchers are resolved
    # by one confidence-scored target system. Websites were handled above.
    # =====================================================

    hinglish_open = re.fullmatch(
        r"(.+?)\s+(?:khol|kholo|khol\s+do|khol\s+de)",
        command,
    )
    if hinglish_open:
        target_name = hinglish_open.group(1).strip()
        if target_name.startswith("mera ") or target_name.startswith("meri "):
            target_name = target_name.split(" ", 1)[1].strip()
        if target_name.startswith("my "):
            target_name = target_name[3:].strip()
        if len(target_name) >= 2:
            return _open_prefer_app(target_name) or open_target(target_name, expected_type="any")

    if command.startswith("open "):
        target_name = command[5:].strip()
        if target_name.startswith("my "):
            target_name = target_name[3:].strip()

        if target_name:
            try:
                result = _open_prefer_app(target_name) or open_target(target_name, expected_type="any")
                if result:
                    return result
                return f"I could not find a safe target named {target_name}."
            except Exception:
                logger.exception("Unified target open failed: %s", target_name)
                return f"I could not open {target_name}."


    
    
    # =====================================================
    # SCREEN CONTEXT TARGET OPENING & SCREEN QUERY ROUTING
    # =====================================================
    if any(k in command for k in ("screen par", "screen per", "dikh raha", "dikh rha", "visible", "yeh folder", "ye folder", "wahi folder", "kya chal raha", "kya dikh", "can you read", "read my screen", "what is on my screen", "what's on my screen")):
        if any(q in command for q in ("kya chal raha", "kya dikh", "can you read", "read my screen", "what is", "what's", "dekho")):
            return analyze_screen(command)
        folder_aliases = sorted(
            load_app_aliases()["screen_context_folder_aliases"],
            key=len,
            reverse=True,
        )
        for folder_alias in folder_aliases:
            if re.search(rf"\b{re.escape(str(folder_alias))}\b", command, re.IGNORECASE):
                return open_target(str(folder_alias), expected_type="folder")

    
    # =====================================================
    # PDF PATH / LOCATION QUERY RECALL
    # =====================================================
    from .routing_policy import is_recent_pdf_location_request
    if is_recent_pdf_location_request(command):
        return get_last_pdf_path_info()

    
    # =====================================================
    # LIVE OS ROUTER (Explorer Context, Cut/Copy/Paste/Delete/Admin, Scoped "X in Y", Action Memory)
    # =====================================================
    try:
        from .action_memory import is_imperative_create
    except Exception:  # keep the name defined on every path (used by the PDF handler below)
        def is_imperative_create(_text):
            return False
    try:
        for _handler in _get_dynamic_command_handlers():
            live_os_reply = _handler(command)
            if live_os_reply:
                return live_os_reply
        from .agent.tool_router import try_fast_os_reflex
        fast_reflex_reply = try_fast_os_reflex(command)
        if fast_reflex_reply:
            return fast_reflex_reply
    except Exception as _live_err:
        logger.exception("Live OS / fast reflex router error: %s", _live_err)

    # =====================================================
    # SCREEN PDF GENERATION ("create a pdf of the screen" — guarded against questions!)
    # =====================================================
    if "pdf" in command and any(s in command for s in ("screen", "dikh", "visible")) and is_imperative_create(command):
        analyze_screen("Summarize the current screen contents clearly for PDF export.")
        return export_last_analysis_to_pdf()

    
    # =====================================================
    # SMART PATH / FOLDER OPENING ("open karo is paath tak")
    # =====================================================
    if any(k in command for k in ("open", "kholo", "khul")) and any(w in command for w in ("paath", "path", "folder", "location", "desktop", "pdf")):
        from .vision import _LAST_VISION_RESULT
        last_pdf = _LAST_VISION_RESULT.get("last_pdf_path", "")
        if last_pdf and os.path.exists(last_pdf):
            folder = os.path.dirname(last_pdf)
            os.startfile(folder)
            return f"Opening folder containing your PDF: {os.path.basename(folder)}"
        desktop = os.path.join(os.path.expanduser("~"), "OneDrive", "Desktop")
        if not os.path.exists(desktop):
            desktop = os.path.join(os.path.expanduser("~"), "Desktop")
        if os.path.exists(desktop):
            os.startfile(desktop)
            return "Opening your Desktop folder."

        # =====================================================
    # SCREEN-CONTEXT & NATURAL HINGLISH OPEN ROUTING
    # =====================================================
    if any(k in command for k in ("shown on the screen", "on the screen", "screen par jo", "screen per jo", "dikh raha", "dikh rha")) and any(w in command for w in ("open", "kholo", "khol", "khul")):
        cleaned = command
        for junk in (
            "which is shown on the screen", "shown on the screen", "on the screen",
            "screen par jo", "screen per jo", "jo screen par", "jo screen per",
            "dikh raha hai", "dikh rha hai", "dikh raha", "dikh rha",
            "use open karo", "use open kar", "ko open karo", "ko open kar",
            "open karo", "open kar", "open", "kholo", "khol de"
        ):
            cleaned = cleaned.replace(junk, " ")
        cleaned = " ".join(cleaned.split()).strip()
        if cleaned:
            exp_type = "folder" if "folder" in command else ("file" if "file" in command else "any")
            res = open_target(cleaned, expected_type=exp_type)
            if res:
                return res

    # =====================================================
    # SMART VISION: HANDWRITTEN NOTES / IMAGE / PDF EXPORT
    # =====================================================
    if any(k in command for k in (
        "make pdf", "create pdf", "export pdf", "save as pdf",
        "pdf bana", "pdf bna", "iska pdf", "notes ka pdf"
    )):
        return export_last_analysis_to_pdf()

    if any(k in command for k in (
        "analyze image", "analyse image", "analyze photo", "analyse photo",
        "check handwritten", "handwritten page", "copy ka page", "analyze notes",
        "analyse notes", "read my notes", "photo dekh", "image dekh", "page check kar"
    )):
        use_cam = any(c in command for c in ("camera", "webcam", "cam"))
        return analyze_image_or_handwriting(from_camera=use_cam)

    if any(k in command for k in ("analyze screen", "analyse screen", "what is on my screen", "screen dekho", "screen check kar", "read screen")):
        return analyze_screen(command)

    # =====================================================
    # 100% OFFLINE SELECTIVE BULK CLOSE ("close all except X")
    # =====================================================
    if (
        command in ("close all", "close everything", "close all windows", "sab band kar do", "sab band kar de")
        or ("chhodkar" in command and "band" in command)
        or ("chhod kar" in command and "band" in command)
        or ("except" in command and "close" in command)
    ):
        return close_all_windows_except(command)


    # =====================================================
    # GENERIC CLOSE APP FALLBACK
    #
    # Keep this AFTER known apps, websites, files/folders,
    # and other special handlers. This prevents expensive
    # generic app discovery from stealing fast close paths.
    # =====================================================

    if (
        command.startswith(
            "close "
        )

        or command.endswith(
            " ko band kar de"
        )

        or command.endswith(
            " ko band karo"
        )

        or command.endswith(
            " band kar de"
        )

        or command.endswith(
            " band karo"
        )
    ):

        app_name = command

        if app_name.startswith(
            "close "
        ):

            app_name = (
                app_name[6:]
                .strip()
            )

        app_name = app_name.replace(
            " ko band kar de",
            ""
        ).strip()

        app_name = app_name.replace(
            " ko band karo",
            ""
        ).strip()

        app_name = app_name.replace(
            " band kar de",
            ""
        ).strip()

        app_name = app_name.replace(
            " band karo",
            ""
        ).strip()

        if app_name:

            try:

                # 1. Try closing matching folder or window title first if it says 'folder'/'file'/'window'
                if any(w in app_name for w in ("folder", "file", "window", "explorer", "src", "jarvis")):
                    win_res = close_window_by_title(app_name)
                    if win_res:
                        return win_res

                result = close_app(
                    app_name
                )

                if result:

                    return result

                win_res = close_window_by_title(app_name)
                if win_res:
                    return win_res

                return (
                    f"I could not safely find a running app or open window named {app_name}."
                )

            except Exception:

                logger.exception(
                    "Generic app close failed: %s",
                    app_name
                )

                return (
                    f"I could not close {app_name}."
                )


    # =====================================================
    # NO COMMAND
    # =====================================================

    return None


# =========================================================
# COMPANION MEMORY, RECENT SCREENSHOT & CURRENT TAB WRAPPER
# =========================================================

def _close_active_tab_shortcut() -> str:
    try:
        import ctypes
        import time as _t
        user32 = ctypes.windll.user32
        hwnd = user32.GetForegroundWindow()
        buf = ctypes.create_unicode_buffer(256)
        user32.GetWindowTextW(hwnd, buf, 256)
        title = buf.value or ""
        if "jarvis capsule hud" in title.lower():
            return "Browser ya editor window par click karke dubara boliye, abhi Jarvis HUD active hai."
        VK_CONTROL = 0x11
        VK_W = 0x57
        KEYEVENTF_KEYUP = 0x0002
        user32.keybd_event(VK_CONTROL, 0, 0, 0)
        user32.keybd_event(VK_W, 0, 0, 0)
        _t.sleep(0.03)
        user32.keybd_event(VK_W, 0, KEYEVENTF_KEYUP, 0)
        user32.keybd_event(VK_CONTROL, 0, KEYEVENTF_KEYUP, 0)
        return "Current tab band kar diya hai."
    except Exception:
        return "Current tab close nahi ho paya."


def _open_latest_screenshot_direct() -> str:
    import glob
    import os as _os
    candidates = []
    try:
        mem_shots = GLOBAL_ACTION_MEMORY.get("screenshot") or []
        for p in mem_shots:
            if p and _os.path.isfile(p):
                candidates.append(p)
    except Exception:
        pass
    if not candidates:
        home = _os.path.expanduser("~")
        search_dirs = [
            _os.path.join(home, "Pictures"),
            _os.path.join(home, "Pictures", "Screenshots"),
            _os.path.join(home, "OneDrive", "Pictures"),
            _os.path.join(home, "OneDrive", "Pictures", "Screenshots"),
        ]
        found = []
        for d in search_dirs:
            if _os.path.isdir(d):
                found.extend(glob.glob(_os.path.join(d, "*.png")))
                found.extend(glob.glob(_os.path.join(d, "*.jpg")))
        if found:
            found.sort(key=lambda p: _os.path.getmtime(p), reverse=True)
            candidates.append(found[0])
    if not candidates:
        return "Pictures folder mein koi recent screenshot nahi mila."
    target = candidates[0]
    try:
        _os.startfile(target)
        try:
            GLOBAL_ACTION_MEMORY.set("opened_file", [target], source="latest_screenshot")
        except Exception:
            pass
        return f"Aapka latest screenshot khol diya hai: {_os.path.basename(target)}."
    except Exception:
        return "Latest screenshot open nahi ho paya."


_RE_CLOSE_CUR_TAB = re.compile(
    r"\b(close\s+(?:this|the|my)?\s*current\s+tab|close\s+this\s+tab|current\s+tab\s+band\s+kar|ye\s+tab\s+band\s+kar|is\s+tab\s+ko\s+band\s+kar)\b",
    re.IGNORECASE,
)
_RE_OPEN_RECENT_SHOT = re.compile(
    r"\b(open|show|kholo|dikhao)\b.*\bscreenshot\b.*\b(recent|recently|latest|last|taken|abhi|just)\b"
    r"|\b(open|show|kholo|dikhao)\s+(?:the\s+|my\s+)?(recent|latest|last)\s+screenshot\b"
    r"|\b(latest|recent|last)\s+screenshot\s+(kholo|dikhao|open)\b",
    re.IGNORECASE,
)
_RE_RECENT_ACTIONS = re.compile(
    r"\b(do\s+you\s+remember\s+what\s+you\s+did|what\s+did\s+you\s+(?:just\s+)?do(?:\s+recently)?|"
    r"abhi\s+kya\s+kiya|tune\s+abhi\s+kya\s+kiya|last\s+actions?)\b",
    re.IGNORECASE,
)

_orig_execute_command = execute_command



_RE_RAG_INDEX = re.compile(
    r"\b(index|scan|refresh|update)\s+(?:my\s+)?(knowledge|knowledge\s+base|notes|pdfs?|documents?)\b",
    re.IGNORECASE,
)
_RE_RAG_STATUS = re.compile(
    r"\b(knowledge\s+(?:base\s+)?status|indexed\s+(?:files|notes|pdfs?)|show\s+(?:my\s+)?knowledge\s+base)\b",
    re.IGNORECASE,
)
_RE_RAG_OPEN = re.compile(
    r"\b(open|show|kholo)\s+(?:my\s+)?knowledge\s+folder\b",
    re.IGNORECASE,
)
_RE_RAG_SEARCH = re.compile(
    r"\b(?:search|check|find\s+in|look\s+up\s+in)\s+(?:my\s+)?(?:notes|knowledge|pdfs?)\s+(?:for|about)\s+(.+)$",
    re.IGNORECASE,
)


def _handle_local_rag_command(raw_cmd: str):
    if _RE_RAG_OPEN.search(raw_cmd):
        import os as _os
        from .local_rag import DEFAULT_KNOWLEDGE_DIR
        DEFAULT_KNOWLEDGE_DIR.mkdir(parents=True, exist_ok=True)
        _os.startfile(str(DEFAULT_KNOWLEDGE_DIR))
        return f"Knowledge folder khol diya hai: {DEFAULT_KNOWLEDGE_DIR}. Apne PDFs ya notes yahan daal kar 'index knowledge' boliye."

    if _RE_RAG_STATUS.search(raw_cmd):
        from .local_rag import get_status
        return get_status()

    if _RE_RAG_INDEX.search(raw_cmd):
        from .local_rag import index_path
        res = index_path()
        if not res.get("ok"):
            return str(res.get("message") or "Knowledge indexing fail ho gaya.")
        return (
            f"Knowledge base scan complete: {res['indexed_files']} naye/updated files "
            f"({res['chunks_added']} chunks) index hue, {res['skipped_files']} already up-to-date the."
        )

    m = _RE_RAG_SEARCH.search(raw_cmd)
    if m:
        query = m.group(1).strip(" ?.")
        from .local_rag import search_knowledge
        hits = search_knowledge(query, top_k=2, max_distance=0.52)
        if not hits:
            return f"Aapke indexed notes mein '{query}' se milta kuch nahi mila. Agar nayi file daali hai toh 'index knowledge' boliye."
        top = hits[0]
        snippet = top["text"].replace("\n", " ")[:240]
        return f"[{top['source']}] se mila: {snippet}"

    return None



_RE_WEB_OPEN = re.compile(r"^\s*(?:web|agent)\s+(?:open|go\s+to|visit|browse)\s+(.+)$", re.IGNORECASE)
_RE_WEB_SEARCH = re.compile(r"^\s*(?:web|agent)\s+search\s+(?:for\s+)?(.+)$", re.IGNORECASE)
_RE_WEB_CLICK = re.compile(r"^\s*(?:web|agent)\s+click(?:\s+on)?\s+(.+)$", re.IGNORECASE)
_RE_BARE_CLICK = re.compile(r"^\s*click\s+(?:on\s+)?(.+)$", re.IGNORECASE)
_RE_WEB_TYPE_IN = re.compile(r"^\s*(?:web|agent)\s+type\s+(.+?)\s+(?:in|into)\s+(.+)$", re.IGNORECASE)
_RE_WEB_TYPE = re.compile(r"^\s*(?:web|agent)\s+type\s+(.+)$", re.IGNORECASE)
_RE_WEB_SUMMARY = re.compile(
    r"\b(web\s+summar(?:y|ize)|agent\s+summar(?:y|ize)|summarize\s+(?:this\s+)?(?:web)?page|"
    r"read\s+(?:this\s+)?webpage|is\s+page\s+ka\s+summary|page\s+summary)\b",
    re.IGNORECASE,
)
_RE_WEB_LINKS = re.compile(r"\b(web\s+links|show\s+clickable\s+links|page\s+links|agent\s+links)\b", re.IGNORECASE)
_RE_WEB_SCROLL = re.compile(r"^\s*(?:web|agent)\s+scroll\s+(up|down)\b", re.IGNORECASE)
_RE_WEB_NAV = re.compile(r"^\s*(?:web|agent)\s+(back|forward)\b", re.IGNORECASE)
_RE_WEB_CLOSE = re.compile(r"\b(close\s+(?:the\s+)?(?:web\s+agent|agent\s+browser)|web\s+close|agent\s+close)\b", re.IGNORECASE)


def _handle_web_agent_command(raw_cmd: str):
    if _RE_WEB_CLOSE.search(raw_cmd):
        from . import web_agent
        return web_agent.web_close()

    m = _RE_WEB_OPEN.match(raw_cmd)
    if m:
        from . import web_agent
        return web_agent.web_open(m.group(1).strip(" .?"))

    m = _RE_WEB_SEARCH.match(raw_cmd)
    if m:
        from . import web_agent
        q = m.group(1).strip(" .?")
        return web_agent.web_type(q, press_enter=True) if web_agent.is_open() else web_agent.web_open(q)

    m = _RE_WEB_CLICK.match(raw_cmd)
    if m:
        from . import web_agent
        return web_agent.web_click(m.group(1).strip(" .?"))

    m = _RE_WEB_TYPE_IN.match(raw_cmd)
    if m:
        from . import web_agent
        return web_agent.web_type(m.group(1).strip(), field=m.group(2).strip(" .?"), press_enter=True)

    m = _RE_WEB_TYPE.match(raw_cmd)
    if m:
        from . import web_agent
        return web_agent.web_type(m.group(1).strip(), press_enter=True)

    if _RE_WEB_SUMMARY.search(raw_cmd):
        from . import web_agent
        return web_agent.web_summarize()

    if _RE_WEB_LINKS.search(raw_cmd):
        from . import web_agent
        return web_agent.web_links()

    m = _RE_WEB_SCROLL.match(raw_cmd)
    if m:
        from . import web_agent
        return web_agent.web_scroll(m.group(1).lower())

    m = _RE_WEB_NAV.match(raw_cmd)
    if m:
        from . import web_agent
        return web_agent.web_back() if m.group(1).lower() == "back" else web_agent.web_forward()

    # Only allow bare "click on <target>" when Web Agent browser is actively open
    m = _RE_BARE_CLICK.match(raw_cmd)
    if m:
        from . import web_agent
        if web_agent.is_open():
            return web_agent.web_click(m.group(1).strip(" .?"))

    return None


def _companion_wrapped_execute_command(command):
    raw_cmd = str(command or "").strip()
    if raw_cmd:
        try:
            from .companion_memory import (
                answer_companion_query,
                get_recent_actions_summary,
                maybe_capture_event,
                maybe_handle_checkin_reply,
                record_action,
            )
            checkin_reply = maybe_handle_checkin_reply(raw_cmd)
            if checkin_reply:
                return checkin_reply

            if _RE_CLOSE_CUR_TAB.search(raw_cmd):
                res = _close_active_tab_shortcut()
                record_action(raw_cmd, res)
                return res

            if _RE_OPEN_RECENT_SHOT.search(raw_cmd):
                res = _open_latest_screenshot_direct()
                record_action(raw_cmd, res)
                return res

            if _RE_RECENT_ACTIONS.search(raw_cmd):
                return get_recent_actions_summary()

            web_ans = _handle_web_agent_command(raw_cmd)
            if web_ans:
                record_action(raw_cmd, web_ans)
                return web_ans

            rag_ans = _handle_local_rag_command(raw_cmd)
            if rag_ans:
                record_action(raw_cmd, rag_ans)
                return rag_ans

            comp_ans = answer_companion_query(raw_cmd)
            if comp_ans:
                return comp_ans

            saved_msg = maybe_capture_event(raw_cmd)
            if saved_msg:
                record_action(raw_cmd, saved_msg)
                return saved_msg
        except Exception:
            pass

    result = _orig_execute_command(command)
    if raw_cmd and isinstance(result, str) and result.strip():
        try:
            from .companion_memory import record_action
            record_action(raw_cmd, result)
        except Exception:
            pass
    return result


execute_command = _companion_wrapped_execute_command
