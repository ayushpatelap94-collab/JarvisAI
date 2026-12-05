import ast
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

    # =====================================================
    # V17 - PHONE INTEGRATION FAST PATH
    # =====================================================

    if command in {
        "phone status", "phone bridge status", "mobile status",
        "phone integration status", "phone connection status",
    }:
        return format_phone_bridge_status()

    if command in {"start phone bridge", "phone bridge on", "enable phone bridge"}:
        return start_phone_bridge()

    if command in {"stop phone bridge", "phone bridge off", "disable phone bridge"}:
        return stop_phone_bridge()

    if command in {
        "phone pairing code", "pair phone", "pair a phone", "add phone",
        "connect new phone", "new phone pairing code",
    }:
        return format_phone_pairing_code()

    if command in {"list phones", "show phones", "paired phones", "show paired phones"}:
        return format_phone_list()

    if command in {"phone notifications", "show phone notifications", "recent phone notifications"}:
        return format_phone_notifications(limit=20)

    if command in {
        "all phone notifications", "show all phone notifications", "phone notification history"
    }:
        return format_phone_notifications(limit=50)

    if command in {
        "phone notification diagnostics", "notification relay diagnostics",
        "phone notifications status", "notification listener status"
    }:
        return format_phone_notification_diagnostics()

    if command in {
        "phone notification test", "notification relay test", "test phone notifications"
    }:
        return phone_notification_relay_test()

    if command in {"phone sms", "show phone sms", "recent phone sms", "phone messages", "show phone messages"}:
        return format_phone_sms(limit=5)

    if command in {"phone calls", "show phone calls", "recent phone calls", "phone call status"}:
        return format_phone_calls(limit=5)

    # Device-specific notification/message queries.
    phone_event_match = re.fullmatch(
        r"(?:show\s+)?(.+?)\s+(notifications|sms|messages|calls)",
        command,
    )
    if phone_event_match and any(token in phone_event_match.group(1) for token in ("phone", "vivo", "realme", "android")):
        target = phone_event_match.group(1).replace("phone", "").strip()
        kind = phone_event_match.group(2)
        if kind == "notifications":
            return format_phone_notifications(target=target or None, limit=20)
        if kind in {"sms", "messages"}:
            return format_phone_sms(target=target or None, limit=5)
        return format_phone_calls(target=target or None, limit=5)

    # V17.2 Phone Control Center reliability.
    # Keep these routes before laptop volume/brightness controls so explicit
    # "phone ..." commands can never fall through to Windows system control.
    if command in {
        "phone controls", "phone control status", "phone controls status",
        "show phone controls", "show phone control status",
    }:
        return format_phone_control_status()

    flash_match = (
        re.fullmatch(
            r"(?:phone\s+)?(?:(.+?)\s+)?(?:flash|torch)\s+(on|off)",
            command,
        )
        or re.fullmatch(
            r"(?:turn\s+)?(on|off)\s+(?:the\s+)?(?:phone\s+)?(?:flash|torch)(?:\s+(?:on|for)\s+(.+?))?",
            command,
        )
    )
    if flash_match:
        groups = flash_match.groups()
        if len(groups) == 2 and groups[1] in {"on", "off"}:
            target, state = groups[0], groups[1]
        else:
            state, target = groups[0], groups[1]
        target = (target or "").strip()
        target = re.sub(r"\bphone\b", "", target).strip()
        return phone_flash(state == "on", target=target or None)

    brightness_set_match = re.fullmatch(
        r"(?:set\s+)?(?:the\s+)?phone\s+brightness(?:\s+to)?\s+(\d{1,3})(?:\s*(?:%|percent))?(?:\s+(?:on|for)\s+(.+))?",
        command,
    )
    if brightness_set_match:
        value = int(brightness_set_match.group(1))
        if value > 100:
            return "Phone brightness must be between 0 and 100 percent."
        return phone_set_brightness(value, target=(brightness_set_match.group(2) or "").strip() or None)

    brightness_step_match = (
        re.fullmatch(r"phone\s+brightness\s+(up|down)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(increase|raise|decrease|lower)\s+(?:the\s+)?phone\s+brightness(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if brightness_step_match:
        direction = brightness_step_match.group(1)
        target = (brightness_step_match.group(2) or "").strip() or None
        return phone_brightness_step(10 if direction in {"up", "increase", "raise"} else -10, target=target)

    auto_brightness_match = (
        re.fullmatch(r"phone\s+auto(?:matic)?\s+brightness\s+(on|off)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(?:turn\s+)?(on|off)\s+(?:the\s+)?phone\s+auto(?:matic)?\s+brightness(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if auto_brightness_match:
        return phone_set_auto_brightness(
            auto_brightness_match.group(1) == "on",
            target=(auto_brightness_match.group(2) or "").strip() or None,
        )

    volume_set_match = re.fullmatch(
        r"(?:set\s+)?(?:the\s+)?phone\s+(?:(media|ring|alarm)\s+)?volume(?:\s+to)?\s+(\d{1,3})(?:\s*(?:%|percent))?(?:\s+(?:on|for)\s+(.+))?",
        command,
    )
    if volume_set_match:
        stream = volume_set_match.group(1) or "media"
        value = int(volume_set_match.group(2))
        if value > 100:
            return "Phone volume must be between 0 and 100 percent."
        return phone_set_volume(value, stream=stream, target=(volume_set_match.group(3) or "").strip() or None)

    volume_step_match = (
        re.fullmatch(r"phone\s+(?:(media|ring|alarm)\s+)?volume\s+(up|down)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(increase|raise|decrease|lower)\s+(?:the\s+)?phone\s+(?:(media|ring|alarm)\s+)?volume(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if volume_step_match:
        groups = volume_step_match.groups()
        if groups[0] in {"media", "ring", "alarm", None} and groups[1] in {"up", "down"}:
            stream, direction, target = groups[0] or "media", groups[1], groups[2]
        else:
            direction, stream, target = groups[0], groups[1] or "media", groups[2]
        return phone_volume_step(10 if direction in {"up", "increase", "raise"} else -10, stream=stream, target=(target or "").strip() or None)

    mute_match = (
        re.fullmatch(r"(mute|unmute)\s+(?:the\s+)?phone(?:\s+media)?(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"phone\s+(mute|unmute)(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if mute_match:
        return phone_mute_media(mute_match.group(1) == "mute", target=(mute_match.group(2) or "").strip() or None)

    ringer_match = (
        re.fullmatch(r"(?:make|set)\s+(?:the\s+)?phone\s+(silent|vibrate|normal)(?:\s+mode)?(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"phone\s+(silent|vibrate|normal)(?:\s+mode)?(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if ringer_match:
        return phone_set_ringer_mode(ringer_match.group(1), target=(ringer_match.group(2) or "").strip() or None)

    rotate_match = (
        re.fullmatch(r"phone\s+(?:auto[ -]?)?rotate\s+(on|off)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(?:turn\s+)?(on|off)\s+(?:the\s+)?phone\s+(?:auto[ -]?)?rotate(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if rotate_match:
        return phone_set_auto_rotate(rotate_match.group(1) == "on", target=(rotate_match.group(2) or "").strip() or None)

    timeout_match = re.fullmatch(
        r"(?:set\s+)?(?:the\s+)?phone\s+screen\s+timeout(?:\s+to)?\s+(\d{1,4})\s*(seconds?|secs?|minutes?|mins?)(?:\s+(?:on|for)\s+(.+))?",
        command,
    )
    if timeout_match:
        value = int(timeout_match.group(1))
        unit = timeout_match.group(2)
        seconds = value * 60 if unit.startswith("min") else value
        if seconds < 5 or seconds > 3600:
            return "Phone screen timeout must be between 5 seconds and 60 minutes."
        return phone_set_screen_timeout(seconds, target=(timeout_match.group(3) or "").strip() or None)

    dnd_match = (
        re.fullmatch(r"phone\s+(?:dnd|do not disturb)\s+(on|off)(?:\s+(?:on|for)\s+(.+))?", command)
        or re.fullmatch(r"(?:turn\s+)?(on|off)\s+(?:the\s+)?(?:phone\s+)?(?:dnd|do not disturb)(?:\s+(?:on|for)\s+(.+))?", command)
    )
    if dnd_match:
        return phone_set_dnd(dnd_match.group(1) == "on", target=(dnd_match.group(2) or "").strip() or None)

    lock_phone_match = re.fullmatch(r"lock\s+(?:my\s+|the\s+)?phone(?:\s+(?:on|for)\s+(.+))?", command)
    if lock_phone_match:
        return phone_lock(target=(lock_phone_match.group(1) or "").strip() or None)

    accept_call_match = re.fullmatch(r"(?:accept|answer|pick up)\s+(?:the\s+)?(?:phone\s+)?call(?:\s+on\s+(.+))?", command)
    if accept_call_match:
        return phone_accept_call(target=(accept_call_match.group(1) or "").strip() or None)

    reject_call_match = re.fullmatch(r"(?:reject|decline)\s+(?:the\s+)?(?:phone\s+)?call(?:\s+on\s+(.+))?", command)
    if reject_call_match:
        return phone_reject_call(target=(reject_call_match.group(1) or "").strip() or None)

    camera_match = re.fullmatch(
        r"(?:take|get|capture)\s+(?:a\s+)?(?:phone\s+)?camera\s+(?:snapshot|photo|picture)(?:\s+(?:from|on)\s+(.+))?",
        command,
    )
    if camera_match:
        return phone_camera_snapshot(target=(camera_match.group(1) or "").strip() or None)

    if command in {"open phone camera", "show phone camera", "phone camera"}:
        return open_phone_camera()
    camera_view_match = re.fullmatch(r"(?:open|show)\s+(.+?)\s+(?:phone\s+)?camera", command)
    if camera_view_match:
        return open_phone_camera(camera_view_match.group(1).strip())

    if command in {"open phone screen", "show phone screen", "phone screen", "live phone screen"}:
        return open_phone_screen()
    screen_view_match = re.fullmatch(r"(?:open|show)\s+(.+?)\s+(?:phone\s+)?screen", command)
    if screen_view_match:
        return open_phone_screen(screen_view_match.group(1).strip())

    if command in {"open latest phone screen frame", "phone screen snapshot"}:
        return phone_screen_snapshot()

    # Preserve SMS message capitalization from raw_command.
    sms_match = re.fullmatch(
        r"send\s+(?:an\s+)?sms\s+(?:to\s+)?([+0-9][0-9 +()-]{6,22})\s+(?:saying|message|text)\s+(.+?)(?:\s+(?:via|from)\s+(.+))?",
        raw_command,
        flags=re.IGNORECASE,
    )
    if sms_match:
        cancel_pending_delete()
        return request_send_sms(
            sms_match.group(1).strip(),
            sms_match.group(2).strip(),
            target=(sms_match.group(3) or "").strip() or None,
        )

    assistant_name_pattern = re.escape(get_assistant_name().lower())
    unpair_match = re.fullmatch(
        rf"(?:unpair\s+(?:phone\s+)?(.+?)(?:\s+from\s+{assistant_name_pattern})?"
        rf"|remove\s+phone\s+(.+?)(?:\s+from\s+{assistant_name_pattern})?"
        rf"|remove\s+(.+?)\s+from\s+{assistant_name_pattern})",
        command,
    )
    if unpair_match:
        cancel_pending_delete()
        return request_unpair_phone(
            (unpair_match.group(1) or unpair_match.group(2) or unpair_match.group(3)).strip()
        )

    # =====================================================
    # V16.4/V17 - VERIFIED SYSTEM INTELLIGENCE + PERFORMANCE
    # =====================================================

    if command in {
        "status", "system status", "pc status", "computer status", "laptop status",
        "device status", "overall status", "overall system status", "full status",
        "full system status", "quick status", "show status", "show system status",
        "check status", "check system status", "system intelligence status",
        "verified system status",
    }:
        return format_system_status()

    if command in {"start system intelligence", "refresh system intelligence"}:
        return start_system_intelligence()

    if command in {
        "performance status",
        "latency status",
        f"{get_assistant_name().lower()} performance",
        "speed status",
    }:
        return format_performance_status()

    # =====================================================
    # PHASE 3C - SAFE SECURITY RESPONSE
    # =====================================================

    if command in {
        "quarantine status",
        "security quarantine status",
        "isolation status",
    }:
        return quarantine_status()

    if command in {
        "show quarantine",
        "show quarantined files",
        "list quarantine",
        "show isolated files",
        "list isolated files",
        "isolated files",
        "isolated file",
    }:
        return list_quarantine(10)

    if command in {
        "quarantine it",
        "isolate it",
        "isolate latest threat",
        "quarantine latest threat",
        "secure it",
    }:
        cancel_pending_delete()
        return request_quarantine_latest_alert()

    quarantine_match = re.fullmatch(
        r"(?:quarantine|isolate|secure)\s+((?:result|option)\s+\d+)",
        command,
        flags=re.IGNORECASE,
    )
    if quarantine_match:
        cancel_pending_delete()
        return request_quarantine_reference(quarantine_match.group(1))

    restore_quarantine_match = re.fullmatch(
        r"(?:restore|recover)\s+(?:quarantine(?:d)?(?:\s+file)?|isolated(?:\s+file)?)\s+(\d+)",
        command,
        flags=re.IGNORECASE,
    )
    if restore_quarantine_match:
        cancel_pending_delete()
        return request_restore_quarantine(restore_quarantine_match.group(1))

    delete_quarantine_match = re.fullmatch(
        r"(?:delete|remove)\s+(?:quarantine(?:d)?(?:\s+file)?|isolated(?:\s+file)?)\s+(\d+)",
        command,
        flags=re.IGNORECASE,
    )
    if delete_quarantine_match:
        cancel_pending_delete()
        return request_delete_quarantine(delete_quarantine_match.group(1))

    # =====================================================
    # PHASE 3B - SECURITY GUARDIAN
    # =====================================================

    if command in {
        "security status",
        "show security status",
        "guardian status",
        "security guardian status",
        "is guardian running",
    }:
        return security_guardian_status()

    if command in {
        "start guardian",
        "start security guardian",
        "guardian on",
        "security guardian on",
        "enable guardian",
    }:
        return start_security_guardian()

    if command in {
        "stop guardian",
        "stop security guardian",
        "guardian off",
        "security guardian off",
        "disable guardian",
    }:
        return stop_security_guardian()

    if command in {
        "security alert",
        "security alerts",
        "guardian alert",
        "guardian alerts",
        "show security alert",
        "show security alerts",
        "show guardian alert",
        "show guardian alerts",
        "recent security alert",
        "recent security alerts",
    }:
        return list_security_alerts(5)

    if command in {
        "recent security events",
        "security events",
        "show security events",
        "guardian events",
    }:
        return list_security_events(5)

    link_match = re.match(
        r"^(?:check|scan|analy[sz]e)\s+(?:this\s+)?link\s+(.+)$",
        command,
        flags=re.IGNORECASE,
    )
    if link_match:
        return describe_url_scan(
            link_match.group(1).strip()
        )

    link_safe_match = re.match(
        r"^(?:is|check if)\s+(?:this\s+)?link\s+safe\s+(.+)$",
        command,
        flags=re.IGNORECASE,
    )
    if link_safe_match:
        return describe_url_scan(
            link_safe_match.group(1).strip()
        )

    file_scan_match = re.match(
        r"^(?:security\s+)?(?:(?:deep|threat)\s+)?(?:check|scan|inspect|analy[sz]e)\s+"
        r"(?:(?:file\s+)(.+)|((?:result|option)\s+\d+))$",
        command,
        flags=re.IGNORECASE,
    )
    if file_scan_match:
        reference = (
            file_scan_match.group(1)
            or file_scan_match.group(2)
            or ""
        ).strip()
        item, message = resolve_path_reference(
            reference,
            kind="file",
        )
        if item is not None:
            return describe_file_scan(
                item.get("path", "")
            )
        return message


    # A bare on/off is unsafe to guess. Ask for the target instead of
    # sending it to the conversational model.
    if command in {
        "on",
        "off",
        "turn on",
        "turn off",
        "enable",
        "disable",
    }:
        return (
            "Which control do you want me to change? "
            "For example, say turn on Bluetooth or turn off Wi-Fi."
        )


    # =====================================================
    # SYSTEM CONTROL
    # =====================================================


    # -----------------------------------------------------
    
    # Fast Hinglish & Question Variants for Bluetooth / Wi-Fi / Status
    if re.fullmatch(r"bluetooth\s+(?:status\s*)?(?:kya|kaisa|kitna)(?:\s+hai)?|kya\s+bluetooth\s+(?:on|chalu|off|band)\s+hai", command):
        return bluetooth_status()
    if re.fullmatch(r"wifi\s+(?:status\s*)?(?:kya|kaisa)(?:\s+hai)?|kya\s+wifi\s+(?:on|chalu|off|band)\s+hai", command):
        return wifi_status()
    if re.fullmatch(r"(?:bluetooth\s+(?:ko\s+)?(?:on|chalu|enable)\s+kar(?:\s*de|\s*do|o)?|(?:on|chalu)\s+kar(?:\s*de|\s*do)?\s+bluetooth)", command):
        return bluetooth_on()
    if re.fullmatch(r"(?:bluetooth\s+(?:ko\s+)?(?:off|band|bandh|disable)\s+kar(?:\s*de|\s*do|o)?|(?:off|band|bandh)\s+kar(?:\s*de|\s*do)?\s+bluetooth)", command):
        return bluetooth_off()
    if re.fullmatch(r"(?:wifi\s+(?:ko\s+)?(?:on|chalu|enable)\s+kar(?:\s*de|\s*do|o)?|(?:on|chalu)\s+kar(?:\s*de|\s*do)?\s+wifi)", command):
        return wifi_on()
    if re.fullmatch(r"(?:wifi\s+(?:ko\s+)?(?:off|band|bandh|disable)\s+kar(?:\s*de|\s*do|o)?|(?:off|band|bandh)\s+kar(?:\s*de|\s*do)?\s+wifi)", command):
        return wifi_off()

    # QUICK CONTROL STATUS
    # Bare names such as "bluetooth" should report state instead
    # of falling through to the AI router.
    # -----------------------------------------------------

    if command in {
        "wifi",
        "wifi status",
        "check wifi",
        "is wifi on",
        "is wifi off",
    }:
        return wifi_status()

    elif command in {
        "bluetooth",
        "bluetooth status",
        "check bluetooth",
        "is bluetooth on",
        "is bluetooth off",
    }:
        return bluetooth_status()

    elif command in {
        "airplane mode",
        "airplane mode status",
        "flight mode",
        "flight mode status",
    }:
        return airplane_mode_status()

    elif command in {
        "energy saver",
        "energy saver status",
        "battery saver",
        "battery saver status",
        "power saving",
        "power saving mode",
        "power saver",
        "power saver mode",
        "battery saving mode",
    }:
        # Bare power-saving phrases are state queries, not implicit ON.
        # This prevents the conversational model from claiming that a
        # live Windows setting was changed when no action was executed.
        return energy_saver_status()

    elif command in {
        "mobile hotspot",
        "hotspot",
        "hotspot status",
        "mobile hotspot status",
    }:
        return mobile_hotspot_status()

    elif command in {
        "night light",
        "night light status",
    }:
        return night_light_status()

    elif command in {
        "nearby sharing",
        "nearby sharing status",
    }:
        return nearby_sharing_status()

    elif command in {
        "live captions",
        "live captions status",
    }:
        return live_captions_status()


    # -----------------------------------------------------
    # WI-FI ACTUAL ON / OFF
    # -----------------------------------------------------

    elif command in {
        "wifi on",
        "on wifi",
        "turn on wifi",
        "switch on wifi",
        "enable wifi",
        "wifi enable",
        "wifi chalu",
        "wifi chalu kar",
        "wifi chalu karo",
        "wifi on kar",
        "wifi on karo",
        "wifi ko on kar",
        "wifi ko on karo",
    }:
        return wifi_on()

    elif command in {
        "wifi off",
        "off wifi",
        "turn off wifi",
        "switch off wifi",
        "disable wifi",
        "wifi disable",
        "wifi band",
        "wifi band kar",
        "wifi band karo",
        "wifi off kar",
        "wifi off karo",
        "wifi ko off kar",
        "wifi ko off karo",
    }:
        return wifi_off()


    # -----------------------------------------------------
    # BLUETOOTH ACTUAL ON / OFF
    # -----------------------------------------------------

    elif command in {
        "bluetooth on",
        "on bluetooth",
        "turn on bluetooth",
        "switch on bluetooth",
        "enable bluetooth",
        "bluetooth enable",
        "bluetooth chalu",
        "bluetooth chalu kar",
        "bluetooth chalu karo",
        "bluetooth on kar",
        "bluetooth on karo",
        "bluetooth ko on kar",
        "bluetooth ko on karo",
    }:
        return bluetooth_on()

    elif command in {
        "bluetooth off",
        "off bluetooth",
        "turn off bluetooth",
        "switch off bluetooth",
        "disable bluetooth",
        "bluetooth disable",
        "bluetooth band",
        "bluetooth band kar",
        "bluetooth band karo",
        "bluetooth off kar",
        "bluetooth off karo",
        "bluetooth ko off kar",
        "bluetooth ko off karo",
    }:
        return bluetooth_off()


    # -----------------------------------------------------
    # AIRPLANE MODE
    # -----------------------------------------------------

    elif command in {
        "airplane mode on",
        "turn on airplane mode",
        "enable airplane mode",
        "flight mode on",
        "turn on flight mode",
    }:
        return airplane_mode_on()

    elif command in {
        "airplane mode off",
        "turn off airplane mode",
        "disable airplane mode",
        "flight mode off",
        "turn off flight mode",
    }:
        return airplane_mode_off()


    # -----------------------------------------------------
    # MOBILE HOTSPOT
    # -----------------------------------------------------

    elif command in {
        "mobile hotspot on",
        "hotspot on",
        "turn on hotspot",
        "turn on mobile hotspot",
        "enable hotspot",
    }:
        return mobile_hotspot_on()

    elif command in {
        "mobile hotspot off",
        "hotspot off",
        "turn off hotspot",
        "turn off mobile hotspot",
        "disable hotspot",
    }:
        return mobile_hotspot_off()


    # -----------------------------------------------------
    # NIGHT LIGHT
    # -----------------------------------------------------

    elif command in {
        "night light on",
        "turn on night light",
        "enable night light",
    }:
        return night_light_on()

    elif command in {
        "night light off",
        "turn off night light",
        "disable night light",
    }:
        return night_light_off()


    # -----------------------------------------------------
    # NEARBY SHARING
    # -----------------------------------------------------

    elif command in {
        "nearby sharing on",
        "turn on nearby sharing",
        "enable nearby sharing",
    }:
        return nearby_sharing_on()

    elif command in {
        "nearby sharing off",
        "turn off nearby sharing",
        "disable nearby sharing",
    }:
        return nearby_sharing_off()


    # -----------------------------------------------------
    # LIVE CAPTIONS
    # -----------------------------------------------------

    elif command in {
        "live captions on",
        "turn on live captions",
        "enable live captions",
    }:
        return live_captions_on()

    elif command in {
        "live captions off",
        "turn off live captions",
        "disable live captions",
    }:
        return live_captions_off()


    # -----------------------------------------------------
    # ACCESSIBILITY
    #
    # The Quick Settings Accessibility tile is a submenu, not one
    # global on/off toggle. Opening it is valid; "turn off
    # accessibility" is ambiguous and must not blindly invoke the tile.
    # -----------------------------------------------------

    elif command in {
        "turn on accessibility",
        "accessibility on",
        "enable accessibility",
        "open accessibility",
        "accessibility panel",
        "open accessibility panel",
    }:
        return open_accessibility_panel()

    elif command in {
        "turn off accessibility",
        "accessibility off",
        "disable accessibility",
        "close accessibility",
    }:
        return (
            "Accessibility is a menu, not one switch. "
            "Tell me which feature to turn off, such as Narrator, "
            "Magnifier, or Live captions."
        )


    # -----------------------------------------------------
    # QUICK SETTINGS SUB-PANELS
    # -----------------------------------------------------

    elif command in {
        "open cast",
        "cast screen",
        "open cast panel",
    }:
        return open_cast_panel()

    elif command in {
        "open project",
        "project screen",
        "open project panel",
    }:
        return open_project_panel()


    # -----------------------------------------------------
    # SETTINGS PAGES - intentionally separate from ON/OFF
    # -----------------------------------------------------

    elif command in {
        "open wifi settings",
        "wifi settings",
    }:
        return open_wifi_settings()

    elif command in {
        "open bluetooth settings",
        "bluetooth settings",
    }:
        return open_bluetooth_settings()


    # -----------------------------------------------------
    # SOUND SETTINGS
    # -----------------------------------------------------

    elif (
        "open sound settings" in command
        or "open sound" in command
    ):

        return open_sound_settings()


    # -----------------------------------------------------
    # SCREENSHOT
    # -----------------------------------------------------

    elif (
        "take screenshot" in command
        or "take a screenshot" in command
        or "screenshot lelo" in command
        or "screenshot le" in command
        or "screenshot le lo" in command
    ):

        return take_screenshot()


    # =====================================================
    # SCREEN VISION
    # =====================================================

    elif (
        "what is on my screen" in command
        or "what's on my screen" in command
        or "whats on my screen" in command
        or "screen pe kya hai" in command
        or "explain my screen" in command
        or "explain this screen" in command
        or "read my screen" in command
        or "describe my screen" in command
        or "describe this screen" in command
        or "check my screen" in command
        or "look at my screen" in command
        or "see my screen" in command
    ):

        return analyze_screen()


    # =====================================================
    # VOLUME
    # =====================================================

    # Exact presets first so phrases such as "volume half kar de"
    # never fall into the generic volume-down branch.
    elif command in {
        "max volume",
        "maximum volume",
        "volume max",
        "volume maximum",
        "full volume",
        "volume full",
        "volume full kar de",
        "volume full karde",
        "volume ful kar de",
        "volume ful karde",
        "full kar de",
        "full karde",
        "ful kar de",
        "ful karde",
        "set volume to maximum",
        "set volume to max",
        "set volume to 100",
        "set volume to 100 percent",
        "volume 100",
        "volume 100 percent",
        "volume hundred",
    }:
        return volume_max()

    elif command in {
        "half volume",
        "volume half",
        "volume half kar de",
        "volume half karde",
        "volume aadha kar de",
        "volume aadha karde",
        "aadha volume",
        "set volume to half",
    }:
        return set_volume(50)

    elif command in {
        "min volume",
        "minimum volume",
        "volume min",
        "volume minimum",
        "set volume to minimum",
        "set volume to min",
        "set volume to 0",
        "set volume to 0 percent",
        "volume 0",
        "volume 0 percent",
        "volume zero",
    }:
        return volume_min()

    elif (
        volume_match := re.fullmatch(
            r"(?:set\s+)?(?:the\s+)?volume"
            r"(?:\s+ko)?(?:\s+(?:to|at))?\s+"
            r"(\d{1,3})(?:\s*(?:%|percent))?"
            r"(?:\s+(?:kar\s*de|karde|kar\s*do|kardo))?",
            command,
        )
    ):
        return set_volume(
            int(volume_match.group(1))
        )

    elif (
        reverse_volume_match := re.fullmatch(
            r"(\d{1,3})(?:\s*(?:%|percent))?\s+volume"
            r"(?:\s+(?:kar\s*de|karde|kar\s*do|kardo))?",
            command,
        )
    ):
        return set_volume(
            int(reverse_volume_match.group(1))
        )

    # Relative controls remain fast media-key actions.
    elif (
        "volume up" in command
        or "increase volume" in command
        or "volume increase" in command
        or "volume badha" in command
        or "volume bada" in command
    ):
        return volume_up()

    elif (
        "volume down" in command
        or "decrease volume" in command
        or "volume decrease" in command
        or "volume kam" in command
        or "volume ghata" in command
    ):
        return volume_down()

    elif command in {
        "mute",
        "mute volume",
        "volume mute",
        "sound mute",
    }:
        return mute_volume()

    elif command in {
        "unmute",
        "unmute volume",
        "volume unmute",
        "sound unmute",
    }:
        return unmute_volume()

    # =====================================================
    # BRIGHTNESS
    # =====================================================

    elif command in {
        "max brightness",
        "maximum brightness",
        "brightness max",
        "brightness maximum",
        "full brightness",
        "brightness full",
        "brightness full kar de",
        "brightness full karde",
        "set brightness to maximum",
        "set brightness to max",
        "set brightness to 100",
        "set brightness to 100 percent",
    }:
        return set_brightness(100)

    elif command in {
        "half brightness",
        "brightness half",
        "brightness half kar de",
        "brightness half karde",
        "brightness aadhi kar de",
        "brightness aadhi karde",
        "aadhi brightness",
        "set brightness to half",
    }:
        return set_brightness(50)

    elif command in {
        "min brightness",
        "minimum brightness",
        "brightness min",
        "brightness minimum",
        "brightness zero",
        "set brightness to minimum",
        "set brightness to min",
        "set brightness to 0",
        "set brightness to 0 percent",
    }:
        return set_brightness(0)

    elif command in {
        "brightness up",
        "increase brightness",
        "brightness badha de",
        "brightness badhao",
    }:
        return brightness_up()

    elif command in {
        "brightness down",
        "decrease brightness",
        "brightness kam kar",
        "brightness ghata de",
    }:
        return brightness_down()

    elif (
        brightness_match := re.fullmatch(
            r"(?:set\s+)?(?:the\s+)?brightness"
            r"(?:\s+ko)?(?:\s+(?:to|at))?\s+"
            r"(\d{1,3})(?:\s*(?:%|percent))?"
            r"(?:\s+(?:kar\s*de|karde|kar\s*do|kardo))?",
            command,
        )
    ):
        return set_brightness(
            int(brightness_match.group(1))
        )

    elif (
        reverse_brightness_match := re.fullmatch(
            r"(\d{1,3})(?:\s*(?:%|percent))?\s+brightness"
            r"(?:\s+(?:kar\s*de|karde|kar\s*do|kardo))?",
            command,
        )
    ):
        return set_brightness(
            int(reverse_brightness_match.group(1))
        )


    # =====================================================
    # POWER MODE
    # =====================================================


    # -----------------------------------------------------
    # ENERGY SAVER ON
    # -----------------------------------------------------

    elif (
        "turn on energy saver" in command
        or "energy saver on" in command
        or "battery saver on" in command
        or "power saving on" in command
    ):

        return energy_saver_on()


    # -----------------------------------------------------
    # ENERGY SAVER OFF
    # -----------------------------------------------------

    elif (
        "turn off energy saver" in command
        or "energy saver off" in command
        or "battery saver off" in command
        or "power saving off" in command
    ):

        return energy_saver_off()


    # =====================================================
    # LOCK
    # =====================================================

    elif (
        "lock laptop" in command
        or "lock computer" in command
        or "lock my laptop" in command
        or "laptop lock kar" in command
    ):

        return lock_pc()


    # =====================================================
    # SHUTDOWN
    # =====================================================

    elif (
        "shutdown laptop" in command
        or "shutdown computer" in command
        or "shut down laptop" in command
        or "shut down computer" in command
        or "laptop band kar de" in command
        or "laptop band karo" in command
    ):

        return shutdown_pc()


    # =====================================================
    # RESTART
    # =====================================================

    elif (
        "restart laptop" in command
        or "restart computer" in command
        or "reboot laptop" in command
    ):

        return restart_pc()


    # =====================================================
    # CANCEL SHUTDOWN / RESTART
    # =====================================================

    elif (
        "cancel shutdown" in command
        or "cancel shut down" in command
        or "cancel restart" in command
    ):

        return cancel_shutdown()


    # -----------------------------------------------------
    # AMBIGUOUS QUICK-CONTROL SPEECH
    #
    # Offline ASR can occasionally return a sentence containing control
    # names without a reliable action word. Never invent a state change.
    # -----------------------------------------------------

    elif (
        "wifi" in command
        and "bluetooth" in command
        and not re.search(
            r"\b(turn|switch|enable|disable|on|off|status|check)\b",
            command
        )
        and not command.startswith(
            (
                "what ",
                "why ",
                "how ",
                "explain ",
                "difference ",
            )
        )
    ):
        return (
            "I heard Wi-Fi and Bluetooth, but not a clear action. "
            "Please say exactly turn on or turn off the control you want."
        )


    # =====================================================
    # FILE EXPLORER
    #
    # IMPORTANT:
    # Handle this BEFORE generic "close app".
    # =====================================================


    # -----------------------------------------------------
    # OPEN FILE EXPLORER
    # -----------------------------------------------------

    elif (
        command == "open file explorer"
        or command == "open explorer"
        or command == "open files"
    ):

        try:

            subprocess.Popen(
                ["explorer.exe"]
            )

            return (
                "Opening File Explorer."
            )

        except Exception:

            logger.exception(
                "Could not open File Explorer"
            )

            return (
                "I could not open File Explorer."
            )


    # -----------------------------------------------------
    # CLOSE FILE EXPLORER WINDOWS SAFELY
    # -----------------------------------------------------

    elif (
        command == "close file explorer"
        or command == "close explorer"
        or command == "file explorer band karo"
        or command == "explorer band karo"
    ):

        return close_file_explorer_windows()




    # =====================================================
    # CALCULATOR
    # =====================================================

    if (
        command == "open calculator"
        or command == "calculator"
    ):

        try:

            subprocess.Popen(
                ["calc.exe"]
            )

            return (
                "Opening Calculator."
            )

        except Exception:

            logger.exception(
                "Could not open Calculator"
            )

            return (
                "I could not open Calculator."
            )


    elif command == "close calculator":

        result = close_app(
            "calculator"
        )

        if result:
            return result

        return (
            "Calculator is not open."
        )


    # =====================================================
    # NOTEPAD
    # =====================================================

    elif command == "open notepad":

        try:

            subprocess.Popen(
                ["notepad.exe"]
            )

            return (
                "Opening Notepad."
            )

        except Exception:

            logger.exception(
                "Could not open Notepad"
            )

            return (
                "I could not open Notepad."
            )


    elif command == "close notepad":

        result = close_app(
            "notepad"
        )

        if result:
            return result

        return (
            "Notepad is not open."
        )


    # =====================================================
    # PAINT
    # =====================================================

    elif command == "open paint":

        try:

            subprocess.Popen(
                ["mspaint.exe"]
            )

            return (
                "Opening Paint."
            )

        except Exception:

            logger.exception(
                "Could not open Paint"
            )

            return (
                "I could not open Paint."
            )


    elif command == "close paint":

        result = close_app(
            "paint"
        )

        if result:
            return result

        return (
            "Paint is not open."
        )


    # =====================================================
    # WINDOWS SETTINGS
    # =====================================================

    elif (
        command == "open setting"
        or command == "open settings"
    ):

        try:

            subprocess.Popen(
                "start ms-settings:",
                shell=True
            )

            return (
                "Opening Windows Settings."
            )

        except Exception:

            logger.exception(
                "Could not open Windows Settings"
            )

            return (
                "I could not open Windows Settings."
            )


    elif (
        command == "close setting"
        or command == "close settings"
    ):

        # SystemSettings.exe is not the Windows shell,
        # so closing this specific process is acceptable.

        try:

            result = subprocess.run(
                [
                    "taskkill",
                    "/f",
                    "/im",
                    "SystemSettings.exe"
                ],
                capture_output=True,
                text=True,
                timeout=5
            )

            if result.returncode == 0:

                return (
                    "Closing Windows Settings."
                )

            logger.info(
                "Windows Settings close returned code %s: %s",
                result.returncode,
                (result.stderr or result.stdout).strip()
            )

            return (
                "Windows Settings is not open or could not be closed."
            )

        except subprocess.TimeoutExpired:

            logger.warning(
                "Closing Windows Settings timed out"
            )

            return (
                "Windows Settings took too long to close."
            )

        except Exception:

            logger.exception(
                "Could not close Windows Settings"
            )

            return (
                "I could not close Windows Settings."
            )


    # =====================================================
    # TASK MANAGER
    # =====================================================

    elif command == "open task manager":

        try:

            subprocess.Popen(
                ["taskmgr.exe"]
            )

            return (
                "Opening Task Manager."
            )

        except Exception:

            logger.exception(
                "Could not open Task Manager"
            )

            return (
                "I could not open Task Manager."
            )


    elif command == "close task manager":

        try:

            result = subprocess.run(
                [
                    "taskkill",
                    "/f",
                    "/im",
                    "Taskmgr.exe"
                ],
                capture_output=True,
                text=True,
                timeout=5
            )

            if result.returncode == 0:

                return (
                    "Closing Task Manager."
                )

            logger.info(
                "Task Manager close returned code %s: %s",
                result.returncode,
                (result.stderr or result.stdout).strip()
            )

            return (
                "Task Manager is not open or could not be closed."
            )

        except subprocess.TimeoutExpired:

            logger.warning(
                "Closing Task Manager timed out"
            )

            return (
                "Task Manager took too long to close."
            )

        except Exception:

            logger.exception(
                "Could not close Task Manager"
            )

            return (
                "I could not close Task Manager."
            )


    elif drive_match := re.fullmatch(r"open\s+([a-z])\s+drive", command):
        drive_path = f"{drive_match.group(1).upper()}:\\"
        if os.path.exists(drive_path):
            try:
                os.startfile(drive_path)
                return f"Opening {drive_match.group(1).upper()} drive."
            except Exception:
                logger.exception("Could not open drive path: %s", drive_path)
        return "I could not open that drive."


    # =====================================================
    # DOWNLOADS
    # =====================================================

    elif command == "open downloads":

        try:

            subprocess.Popen(
                [
                    "explorer.exe",
                    "shell:Downloads"
                ]
            )

            return (
                "Opening Downloads."
            )

        except Exception:

            logger.exception(
                "Could not open Downloads"
            )

            return (
                "I could not open Downloads."
            )


    # =====================================================
    # DESKTOP
    # =====================================================

    elif command == "open desktop":

        try:

            subprocess.Popen(
                [
                    "explorer.exe",
                    "shell:Desktop"
                ]
            )

            return (
                "Opening Desktop."
            )

        except Exception:

            logger.exception(
                "Could not open Desktop"
            )

            return (
                "I could not open Desktop."
            )


    # =====================================================
    # DOCUMENTS
    # =====================================================

    elif command == "open documents":

        try:

            subprocess.Popen(
                [
                    "explorer.exe",
                    "shell:Documents"
                ]
            )

            return (
                "Opening Documents."
            )

        except Exception:

            logger.exception(
                "Could not open Documents"
            )

            return (
                "I could not open Documents."
            )


    # =====================================================
    # BATTERY
    #
    # Slightly safer than old:
    #     if "battery" in command
    # =====================================================

    elif (
        command == "battery"
        or "battery status" in command
        or "battery percentage" in command
        or "how much battery" in command
        or "kitni battery" in command
        or command == "battery kitni hai"
        or command == "battery kitna hai"
        or "battery kitni bachi" in command
        or "battery kitna bacha" in command
        or re.fullmatch(
            r"(?:battery\s+)?kitn[aei]\s+percent\s+(?:charge|battery)(?:\s+hai)?",
            command,
        )
        or re.fullmatch(
            r"(?:battery\s+)?(?:charge|battery)\s+kitn[aei]\s+percent(?:\s+hai)?",
            command,
        )
        or re.fullmatch(
            r"(?:battery\s+)?charge\s+kitn[aei](?:\s+hai)?",
            command,
        )
        or re.fullmatch(
            r"battery\s+kitn[aei]\s+percent(?:\s+hai)?",
            command,
        )
    ):

        # Always query the real battery provider. Never let the LLM guess
        # a live percentage from conversation context.
        return get_battery()


    # =====================================================
    # V16.0-V16.3 - LAPTOP / APP / CONTENT INTELLIGENCE
    # =====================================================

    if command in {
        "laptop awareness",
        "laptop awareness status",
        "system awareness",
        f"{get_assistant_name().lower()} awareness status",
        "what do you know about this laptop",
    }:
        return format_awareness_status(refresh_apps=False)

    if command in {
        "refresh laptop awareness",
        "refresh system awareness",
        "update laptop awareness",
    }:
        return refresh_laptop_awareness()

    if command in {
        "application intelligence status",
        "app intelligence status",
        "apps intelligence status",
    }:
        return format_app_inventory_status()

    if command in {
        "refresh application intelligence",
        "refresh app intelligence",
        "update app intelligence",
        "scan installed apps",
    }:
        return refresh_app_inventory_async()

    if command in {
        "show known apps",
        "list known apps",
        "show discovered apps",
        # V16.3.1 narrow, harmless STT recoveries observed on the real laptop.
        # These phrases only list local app inventory; they never launch anything.
        "show non apps",
        "show no apps",
        "show now nips",
        "so now apps",
        "so known apps",
        "no apps",
    }:
        return list_known_apps(20)

    if command in {
        "build content index",
        "rebuild content index",
        "refresh content index",
        "index document contents",
        "index file contents",
    }:
        return build_content_index_async(force=command.startswith("rebuild"))

    if command in {
        "content index status",
        "content intelligence status",
        "document index status",
    }:
        return content_index_status()

    # V16.3.2 Resolver Consolidation: diagnostic target phrases now infer
    # explicit type words (folder/file/app/window) inside target_resolver.
    resolver_debug = re.fullmatch(
        r"(?:resolve|debug|test)\s+(?:the\s+)?target\s+(.+)",
        command,
    )
    if resolver_debug:
        return format_target_resolution(resolver_debug.group(1).strip())

    # V16.3.5 - explicit Jarvis/project content scope. Project source/log text
    # is opt-in so default "search my files" results stay focused on the
    # user's personal/non-project documents.
    project_alias_pattern = "|".join(
        re.escape(str(alias).lower())
        for alias in load_app_aliases()["project_name_aliases"]
    )
    project_content_patterns = (
        rf"(?:find|search|locate)\s+(?:in\s+)?(?:the\s+)?(?:{project_alias_pattern}\s+)?project\s+(?:files?\s+)?for\s+(.+)",
        r"(?:find|search|locate)\s+(?:my\s+)?code\s+for\s+(.+)",
        rf"(?:find|search)\s+(?:inside|within)\s+(?:the\s+)?{project_alias_pattern}\s+project\s+(?:for\s+)?(.+)",
    )
    for pattern in project_content_patterns:
        match = re.fullmatch(pattern, command)
        if match and match.group(1).strip():
            return format_content_search(match.group(1).strip(), limit=5, scope="project")

    # Deterministic local-content search.  These patterns run before ordinary
    # filename search so "which PDF contains Maxwell equations" is answered
    # from indexed file contents rather than being sent to the conversational AI.
    pdf_content_patterns = (
        # Natural local-content phrasing used during V16 typed testing.
        # Keep this deterministic and ahead of browser/web search.
        r"(?:find|search|locate)\s+(?:my\s+)?pdfs?\s+for\s+(.+)",
        r"(?:find|search|locate)\s+(?:my\s+)?pdfs?\s+(?:that\s+)?(?:contain|contains|containing|with|about)\s+(.+)",
        r"which\s+pdf\s+(?:contains|has|mentions)\s+(.+)",
    )
    for pattern in pdf_content_patterns:
        match = re.fullmatch(pattern, command)
        if match and match.group(1).strip():
            return format_content_search(
                match.group(1).strip(),
                limit=5,
                extensions={".pdf"},
            )

    content_patterns = (
        # "search my files for X" must always mean LOCAL document contents,
        # never a Google/web search. This exact phrase exposed a V16.3.3
        # routing gap on the real laptop.
        r"(?:find|search|locate)\s+(?:in\s+)?(?:my\s+)?(?:files?|documents?)\s+for\s+(.+)",
        r"(?:find|search|locate)\s+(?:my\s+)?(?:files?|documents?|pdfs?)\s+(?:that\s+)?(?:contain|contains|containing|with|about)\s+(.+)",
        r"(?:find|search)\s+(?:inside|within)\s+(?:my\s+)?(?:files?|documents?)\s+(?:for\s+)?(.+)",
        r"which\s+(?:file|document|pdf)\s+(?:contains|has|mentions)\s+(.+)",
        r"where\s+is\s+(.+?)\s+(?:written|mentioned)\s+in\s+(?:my\s+)?files",
        r"search\s+(?:my\s+)?file\s+contents\s+(?:for\s+)?(.+)",
        r"search\s+(?:my\s+)?document\s+contents\s+(?:for\s+)?(.+)",
    )
    for pattern in content_patterns:
        match = re.fullmatch(pattern, command)
        if match and match.group(1).strip():
            return format_content_search(match.group(1).strip(), limit=5)

    # =====================================================
    # PHASE 2A - FILE / WORKSPACE CONTROL
    # =====================================================

    if command in {
        "build file index",
        "rebuild file index",
        "refresh file index",
        "update file index",
        "index my files",
    }:
        return start_index_build(background=True)

    if command in {
        "file index status",
        "file search status",
        "index status",
    }:
        return get_index_status()

    result_match = re.fullmatch(
        r"(?:open|select)\s+(?:result|option)\s+(\d+)",
        command,
    )
    if result_match:
        return open_search_result(result_match.group(1))

    close_result_match = re.fullmatch(
        r"(?:close|dismiss)\s+(?:result|option)\s+(\d+)",
        command,
    )
    if close_result_match:
        return close_search_result(close_result_match.group(1))

    for project_alias in load_app_aliases()["project_folder_aliases"]:
        if command in {
            f"close {project_alias}",
            f"{project_alias} band karo",
        }:
            return close_known_folder(str(project_alias))

    if command in {
        "recent files",
        "show recent files",
        "list recent files",
        "latest files",
        "my recent files",
    }:
        return list_recent_files(5)

    recent_open = re.fullmatch(
        r"open\s+(?:my\s+)?recent\s+file(?:\s+(\d+))?",
        command,
    )
    if recent_open:
        return open_recent_file(recent_open.group(1) or 1)

    # Explicit local search must run BEFORE browser search routing.
    # This avoids "search file X" being consumed as a Google search.
    # "find and open" is checked first so it is not swallowed by the
    # more general "find ..." pattern below.
    open_search = re.fullmatch(
        r"^(?:find\s+and\s+open|locate\s+and\s+open)\s+(?:my\s+)?(.+)$",
        command,
    )
    if open_search:
        return open_target(open_search.group(1).strip(), expected_type="any")

    computer_search = re.fullmatch(
        r"^(?:find|search|locate)\s+(?:(?:in|on)\s+)?(?:my\s+)?"
        r"(?:computer|pc|laptop)(?:\s+(?:for|about))?\s+(.+)$",
        command,
    )
    if computer_search:
        target = computer_search.group(1).strip()
        if target:
            return find_only(target, kind="any", limit=5)

    local_search_patterns = (
        (r"^(?:find|search|locate)\s+(?:my\s+)?file\s+(.+)$", "file"),
        (r"^(?:find|search|locate)\s+(?:my\s+)?folder\s+(.+)$", "folder"),
        (r"^(?:find|locate)\s+(?:my\s+)?(.+)$", "any"),
    )
    for pattern, kind in local_search_patterns:
        match = re.fullmatch(pattern, command)
        if match:
            target = match.group(1).strip()
            if target:
                return find_only(target, kind=kind, limit=5)

    # =====================================================
    # PHASE 2A - CLIPBOARD
    # =====================================================

    if command in {
        "read clipboard",
        "show clipboard",
        "what is in clipboard",
        "what's in clipboard",
        "clipboard me kya hai",
        "clipboard mein kya hai",
        "clipboard kya hai",
    }:
        return read_clipboard()

    if command in {
        "clear clipboard",
        "empty clipboard",
        "clipboard clear kar",
        "clipboard clear karo",
    }:
        return clear_clipboard()

    clipboard_text = None
    match = re.fullmatch(r"copy\s+(.+?)\s+to\s+clipboard", command)
    if match:
        clipboard_text = match.group(1).strip()
    else:
        match = re.fullmatch(r"copy\s+to\s+clipboard\s+(.+)", command)
        if match:
            clipboard_text = match.group(1).strip()
    if clipboard_text:
        return write_clipboard(clipboard_text)

    # =====================================================
    # PHASE 2A / V11 - WINDOW CONTROL FAST PATH
    # =====================================================

    if command in {
        "list windows",
        "show open windows",
        "show windows",
        "open windows",
        "which windows are open",
    }:
        return list_open_windows()

    # Bare names of the two high-frequency apps mean "bring the already
    # open app forward". They do not launch a missing application.
    if command in _configured_app_targets():
        return focus_window(
            _canonical_window_target(command)
        )

    window_actions = (
        ("minimize", minimize_window),
        ("minimise", minimize_window),
        ("maximize", maximize_window),
        ("maximise", maximize_window),
        ("restore", restore_window),
        ("focus", focus_window),
    )

    for prefix, func in window_actions:
        if command == prefix:
            return func("current")
        if command.startswith(prefix + " "):
            target = command[len(prefix):].strip()
            normalized_action = {
                "minimise": "minimize",
                "maximise": "maximize",
            }.get(prefix, prefix)
            return window_target_action(normalized_action, target)

    # Natural spoken order: "chrome minimise" / "VS Code maximize".
    suffix_window_action = re.fullmatch(
        r"(.+?)\s+(minimize|minimise|maximize|maximise|restore|focus)",
        command,
    )
    if suffix_window_action:
        target = suffix_window_action.group(1).strip()
        action = suffix_window_action.group(2)
        normalized_action = {
            "minimise": "minimize",
            "maximise": "maximize",
        }.get(action, action)
        return window_target_action(normalized_action, target)

    # English switch forms. "to <app>" is accepted only for known apps;
    # keeping it bounded prevents normal conversational fragments from being
    # treated as window commands.
    switch_match = re.fullmatch(
        r"(?:switch(?:\s+to)?|go\s+to|focus(?:\s+on)?|bring\s+up)\s+(.+)",
        command,
    )
    if switch_match:
        target = switch_match.group(1).strip()
        return window_target_action("switch", target)

    to_known_match = re.fullmatch(r"to\s+(.+)", command)
    if to_known_match:
        raw_target = re.sub(r"\s+", " ", to_known_match.group(1).strip())
        if raw_target in _configured_app_targets():
            return focus_window(
                _canonical_window_target(raw_target)
            )

    # Common Hinglish order while Jarvis itself still replies in English.
    hinglish_switch = re.fullmatch(
        r"(.+?)\s+(?:pe|par|per)\s+switch(?:\s+(?:kar|karo|kar\s+de|kar\s+do))?",
        command,
    )
    if hinglish_switch:
        raw_target = re.sub(r"\s+", " ", hinglish_switch.group(1).strip())
        if len(raw_target) >= 3:
            return window_target_action("switch", raw_target)

    trailing_switch = re.fullmatch(
        r"(.+?)\s+switch(?:\s+(?:kar|karo|kar\s+de|kar\s+do))?",
        command,
    )
    if trailing_switch:
        raw_target = re.sub(r"\s+", " ", trailing_switch.group(1).strip())
        if len(raw_target) >= 3:
            return window_target_action("switch", raw_target)

    # =====================================================
    # PHASE 2B - NOTES / TO-DO
    # =====================================================

    if command in {
        "show notes", "list notes", "read notes", "my notes",
        "notes dikhao", "notes batao",
    }:
        return list_notes()

    note_delete = re.fullmatch(
        r"(?:delete|remove)\s+note\s+(\d+)",
        command,
    )
    if note_delete:
        return delete_note(note_delete.group(1))

    note_add_patterns = (
        r"(?:add|save)\s+(?:a\s+)?note\s+(.+)",
        r"note\s+down\s+(.+)",
        r"note\s+(?:kar|save)\s+(?:lo|do|kar)?\s*(.+)",
        # Natural shorthand: "note phase two is working".
        # List/read forms are handled above, so this does not consume
        # "show notes" or "read notes".
        r"note\s+(.+)",
    )
    for pattern in note_add_patterns:
        match = re.fullmatch(pattern, command)
        if match and match.group(1).strip():
            return add_note(match.group(1).strip())

    if command in {
        "show todo", "show todos", "show todo list", "show to do list",
        "list todo", "list todos", "list todo list", "my todo list",
        "my to do list", "todo list", "to do list",
        # Narrow ASR recoveries for spoken "show todo list".
        "so todo list", "so to do list",
        "s h o w todo list", "s h o w to do list",
    }:
        return list_todos()

    todo_complete = re.fullmatch(
        r"(?:complete|finish|done|mark\s+done)\s+(?:todo|to\s+do)(?:\s+item)?\s+(\d+)",
        command,
    )
    if todo_complete:
        return complete_todo(todo_complete.group(1))

    todo_delete = re.fullmatch(
        r"(?:delete|remove)\s+(?:todo|to\s+do)(?:\s+item)?\s+(\d+)",
        command,
    )
    if todo_delete:
        return delete_todo(todo_delete.group(1))

    todo_add = re.fullmatch(
        # "ek todo ..." is a common Hinglish/ASR rendering of
        # "add one todo ...".  Keep the recovery local to a sentence
        # that immediately contains the word todo/to-do.
        r"(?:add|save|ek)\s+(?:a\s+)?(?:todo|to\s+do)(?:\s+item)?\s+(.+)",
        command,
    )
    if todo_add:
        return add_todo(todo_add.group(1).strip())

    # =====================================================
    # PHASE 2B - SAFE FILE OPERATIONS
    # =====================================================

    # Create folder/file. If no location is said, Desktop is the safe
    # default because it is visible and easy to undo manually.
    #
    # Natural polite forms are accepted as well, for example:
    #   "can you create a folder named PythonLearning in E drive"
    #   "create a folder E:\\PythonLearning"
    #
    # A request that omits the name is handled deterministically with a
    # useful prompt instead of falling through to the conversational router.
    create_missing_name = re.fullmatch(
        r"(?:please\s+)?(?:(?:can|caan|could|would|will)\s+you\s+)?"
        r"(?:create|make)\s+(?:a\s+)?(folder|file)",
        raw_command,
        flags=re.IGNORECASE,
    )
    if create_missing_name:
        kind = create_missing_name.group(1).lower()
        return (
            f"Tell me the {kind} name and where to create it, for example "
            f"create a {kind} named PythonLearning in E drive."
        )

    # Destination-before-name phrasing, for example:
    #   "create a folder in e drive named ayush documents"
    #   "make a file on desktop called notes"
    create_location_first = re.fullmatch(
        r"(?:please\s+)?(?:(?:can|caan|could|would|will)\s+you\s+)?"
        r"(?:create|make)\s+(?:a\s+)?(folder|file)\s+"
        r"(?:on|in)\s+(desktop|downloads|documents|pictures|videos|music|e\s+drive|e:\\?)\s+"
        r"(?:called|named)\s+(.+)",
        raw_command,
        flags=re.IGNORECASE,
    )
    if create_location_first:
        kind = create_location_first.group(1).lower()
        location = create_location_first.group(2).strip()
        name = create_location_first.group(3).strip()
        if kind == "folder":
            return create_folder(name, location)
        return create_file(name, location)

    create_match = re.fullmatch(
        # Allow harmless ASR punctuation after "folder/file", e.g.
        # "create folder, jarvis test on desktop".
        r"(?:please\s+)?(?:(?:can|caan|could|would|will)\s+you\s+)?"
        r"(?:create|make)\s+(?:a\s+)?(folder|file)[\s,;:-]+"
        r"(?:called\s+|named\s+)?(.+?)"
        r"(?:\s+(?:on|in)\s+(desktop|downloads|documents|pictures|videos|music|e\s+drive|e:\\?))?",
        raw_command,
        flags=re.IGNORECASE,
    )
    if create_match:
        kind = create_match.group(1).lower()
        name = create_match.group(2).strip()
        location = (create_match.group(3) or "desktop").strip()
        if kind == "folder":
            return create_folder(name, location)
        return create_file(name, location)

    # Hinglish: "desktop pe test folder bana"
    create_hi = re.fullmatch(
        r"(desktop|downloads|documents|pictures|videos|music|e\s+drive)\s+(?:pe|par|mein|me)\s+(.+?)\s+(folder|file)\s+(?:bana|banao|bana\s+de|bana\s+do)",
        command,
    )
    if create_hi:
        location = create_hi.group(1).strip()
        name = create_hi.group(2).strip()
        kind = create_hi.group(3)
        if kind == "folder":
            return create_folder(name, location)
        return create_file(name, location)

    rename_match = re.fullmatch(
        r"rename\s+(.+?)\s+to\s+(.+)",
        command,
    )
    if rename_match:
        return rename_reference(rename_match.group(1).strip(), rename_match.group(2).strip())

    rename_hi = re.fullmatch(
        r"(.+?)\s+ka\s+naam\s+(.+?)\s+(?:kar|kar\s+do|kar\s+de)",
        command,
    )
    if rename_hi:
        return rename_reference(rename_hi.group(1).strip(), rename_hi.group(2).strip())

    copy_match = re.fullmatch(
        r"copy\s+(.+?)\s+to\s+(.+)",
        command,
    )
    if copy_match:
        return copy_reference(copy_match.group(1).strip(), copy_match.group(2).strip())

    move_match = re.fullmatch(
        r"move\s+(.+?)\s+to\s+(.+)",
        command,
    )
    if move_match:
        return move_reference(move_match.group(1).strip(), move_match.group(2).strip())

    # Polite/natural delete phrasing. The file-operations layer still asks
    # for explicit confirmation and uses the Recycle Bin.
    delete_polite = re.fullmatch(
        r"(?:please\s+)?(?:(?:can|caan|could|would|will)\s+you\s+)?"
        r"(?:delete|remove)\s+(.+)",
        raw_command,
        flags=re.IGNORECASE,
    )
    if delete_polite:
        reference = delete_polite.group(1).strip()
        if reference.lower() in {"folder", "a folder", "file", "a file"}:
            kind = "folder" if "folder" in reference.lower() else "file"
            return f"Tell me which {kind} you want to delete."
        cancel_pending_security_action()
        return request_delete_reference(reference)

    delete_match = re.fullmatch(
        r"(?:delete|remove)\s+(.+)",
        command,
    )
    if delete_match:
        cancel_pending_security_action()
        return request_delete_reference(delete_match.group(1).strip())

    delete_hi = re.fullmatch(
        r"(.+?)\s+(?:delete|remove)\s+(?:kar|karo|kar\s+do|kar\s+de)",
        command,
    )
    if delete_hi:
        cancel_pending_security_action()
        return request_delete_reference(delete_hi.group(1).strip())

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
