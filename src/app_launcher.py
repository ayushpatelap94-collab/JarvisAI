import ctypes
from ctypes import wintypes
import json
import logging
import os
import re
import subprocess
import time
from difflib import SequenceMatcher

import psutil


# =========================================================
# LOGGER
# =========================================================

try:
    from .logger_config import get_logger

    logger = get_logger(__name__)

except Exception:
    logger = logging.getLogger(__name__)


# =========================================================
# APP CACHE
# =========================================================

_apps_cache = None
_apps_cache_time = 0

CACHE_TTL_SECONDS = 300


# =========================================================
# WINDOWS APP LIST
# =========================================================

def get_windows_apps(force_refresh=False):

    global _apps_cache
    global _apps_cache_time


    now = time.time()


    cache_valid = (
        _apps_cache is not None
        and (
            now - _apps_cache_time
            < CACHE_TTL_SECONDS
        )
    )


    if (
        cache_valid
        and not force_refresh
    ):

        return _apps_cache


    powershell_command = (
        "Get-StartApps | "
        "Select-Object Name, AppID | "
        "ConvertTo-Json -Compress"
    )


    try:

        started = time.perf_counter()


        result = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                powershell_command
            ],
            capture_output=True,
            text=True,
            timeout=5
        )


        elapsed = (
            time.perf_counter()
            - started
        )


        logger.info(
            "Get-StartApps completed in %.2f seconds",
            elapsed
        )


        if result.returncode != 0:

            logger.warning(
                "Get-StartApps failed: %s",
                result.stderr.strip()
            )


            if _apps_cache is None:
                _apps_cache = []


            return _apps_cache


        output = result.stdout.strip()


        if not output:

            if _apps_cache is None:
                _apps_cache = []


            _apps_cache_time = now


            return _apps_cache


        data = json.loads(
            output
        )


        if isinstance(
            data,
            dict
        ):

            data = [data]


        apps = []


        for app in data:

            name = str(
                app.get(
                    "Name",
                    ""
                )
            ).strip()


            app_id = str(
                app.get(
                    "AppID",
                    ""
                )
            ).strip()


            if (
                name
                and app_id
            ):

                apps.append(
                    {
                        "name": name,
                        "app_id": app_id
                    }
                )


        _apps_cache = apps
        _apps_cache_time = now


        logger.info(
            "Cached %s Windows apps",
            len(apps)
        )


        return _apps_cache


    except subprocess.TimeoutExpired:

        logger.warning(
            "Get-StartApps timed out"
        )


        if _apps_cache is None:
            _apps_cache = []


        return _apps_cache


    except Exception:

        logger.exception(
            "Failed to read Windows app list"
        )


        if _apps_cache is None:
            _apps_cache = []


        return _apps_cache


# =========================================================
# CLEAN APP NAME
# =========================================================

def clean_app_name(name):

    if not name:
        return ""


    name = str(
        name
    ).lower().strip()


    if name.startswith(
        "my "
    ):

        name = name[
            3:
        ].strip()


    remove_words = [
        "app",
        "application",
        "program"
    ]


    for word in remove_words:

        name = re.sub(
            r"\b"
            + re.escape(word)
            + r"\b",
            "",
            name
        )


    return " ".join(
        name.split()
    )


# =========================================================
# DISPLAY NAME NORMALIZER
# =========================================================

def _normalize_display_text(text):

    if not text:
        return ""


    text = (
        str(text)
        .lower()
        .strip()
    )


    text = re.sub(
        r"[^a-z0-9]+",
        " ",
        text
    )


    return " ".join(
        text.split()
    )


def _compact_text(text):

    return re.sub(
        r"[^a-z0-9]+",
        "",
        str(text).lower()
    )


# =========================================================
# FIND WINDOWS APP
# =========================================================

def find_app(app_name):

    search_name = clean_app_name(
        app_name
    )


    if not search_name:
        return None


    apps = get_windows_apps()


    # -----------------------------------------------------
    # EXACT MATCH
    # -----------------------------------------------------

    for app in apps:

        if (
            app["name"]
            .lower()
            .strip()
            == search_name
        ):

            return app


    # -----------------------------------------------------
    # NORMALIZED EXACT MATCH
    # -----------------------------------------------------

    normalized_search = (
        _normalize_display_text(
            search_name
        )
    )


    for app in apps:

        if (
            _normalize_display_text(
                app["name"]
            )
            == normalized_search
        ):

            return app


    # -----------------------------------------------------
    # STARTS-WITH MATCH
    # -----------------------------------------------------

    for app in apps:

        app_name_lower = (
            app["name"]
            .lower()
            .strip()
        )


        if app_name_lower.startswith(
            search_name
        ):

            return app


    # -----------------------------------------------------
    # WORD MATCH
    #
    # Example:
    #
    # ld player
    #     ↓
    # LDMultiPlayer
    #
    # Both "ld" and "player" are present.
    # -----------------------------------------------------

    search_words = (
        normalized_search.split()
    )


    if len(
        search_name
    ) >= 3:

        for app in apps:

            app_compact = (
                _compact_text(
                    app["name"]
                )
            )


            if all(
                _compact_text(word)
                in app_compact

                for word in search_words

                if word
            ):

                return app


    return None


# =========================================================
# OPEN APP
# =========================================================

def open_app(app_name):

    search_name = clean_app_name(
        app_name
    )


    if not search_name:
        return None


    app = find_app(
        search_name
    )


    # -----------------------------------------------------
    # Do not force another expensive PowerShell refresh
    # during the same command if nothing was found.
    # -----------------------------------------------------

    if not app:

        logger.info(
            "Windows app not found: %s",
            search_name
        )

        return None


    try:

        subprocess.Popen(
            [
                "explorer.exe",
                (
                    "shell:AppsFolder\\"
                    + app["app_id"]
                )
            ]
        )


        logger.info(
            "Opened Windows app: %s",
            app["name"]
        )


        return (
            f"Opening {app['name']}."
        )


    except Exception:

        logger.exception(
            "Failed to open Windows app: %s",
            app["name"]
        )


        return None


# =========================================================
# KNOWN SAFE PROCESS MAP
#
# These remain useful for common apps where we already know
# the exact executable names.
# =========================================================

KNOWN_PROCESSES = {

    "clock": [
        "time.exe",
        "clock.exe"
    ],

    "calculator": [
        "calculatorapp.exe",
        "calculator.exe",
        "calc.exe"
    ],

    "notepad": [
        "notepad.exe"
    ],

    "paint": [
        "mspaint.exe"
    ],

    "chrome": [
        "chrome.exe"
    ],

    "google chrome": [
        "chrome.exe"
    ],

    "spotify": [
        "spotify.exe"
    ],

    "discord": [
        "discord.exe"
    ],

    "steam": [
        "steam.exe"
    ],

    "xbox": [
        "xboxpcapp.exe",
        "xboxapp.exe"
    ],

    "vs code": [
        "code.exe"
    ],

    "vscode": [
        "code.exe"
    ],

    "visual studio code": [
        "code.exe"
    ]
}


# =========================================================
# NEVER TERMINATE GENERICALLY
# =========================================================

PROTECTED_PROCESSES = {

    "explorer.exe",

    "system",
    "system idle process",

    "wininit.exe",
    "winlogon.exe",

    "csrss.exe",
    "smss.exe",

    "services.exe",
    "lsass.exe",

    "svchost.exe",

    "dwm.exe",

    "fontdrvhost.exe",

    "registry",

    "memory compression"
}


# =========================================================
# PROCESS NAME NORMALIZER
# =========================================================

def _process_stem(
    process_name
):

    process_name = (
        str(process_name)
        .lower()
        .strip()
    )


    if process_name.endswith(
        ".exe"
    ):

        process_name = process_name[
            :-4
        ]


    process_name = re.sub(
        r"[^a-z0-9]+",
        " ",
        process_name
    )


    return " ".join(
        process_name.split()
    )


# =========================================================
# SAFE PROCESS CHECK
# =========================================================

def _is_protected_process(
    process_name,
    pid=None
):

    process_name = (
        str(process_name or "")
        .lower()
        .strip()
    )


    if pid == os.getpid():

        return True


    if process_name in PROTECTED_PROCESSES:

        return True


    return False


# =========================================================
# TERMINATE EXACT PROCESS NAME
# =========================================================

def _terminate_process_name(
    target_process
):

    target_process = (
        str(target_process)
        .lower()
        .strip()
    )


    closed_count = 0


    for proc in psutil.process_iter(
        [
            "pid",
            "name"
        ]
    ):

        try:

            proc_name = (
                proc.info.get(
                    "name"
                )
                or ""
            ).lower()


            if not proc_name:
                continue


            if _is_protected_process(
                proc_name,
                proc.pid
            ):

                continue


            if proc_name != target_process:

                continue


            proc.terminate()

            closed_count += 1


        except (
            psutil.NoSuchProcess,
            psutil.AccessDenied
        ):

            continue


        except Exception:

            logger.exception(
                "Error while terminating PID %s",
                getattr(
                    proc,
                    "pid",
                    "unknown"
                )
            )


    return closed_count


# =========================================================
# ENUMERATE VISIBLE WINDOWS
#
# This is the key generic-close improvement.
#
# Windows gives us:
#
# window title → PID
#
# Example:
#
# LDMultiPlayer → PID 22732
#
# We can then safely terminate that specific app process.
# =========================================================

def _get_visible_windows():

    windows = []


    try:

        user32 = ctypes.windll.user32


        EnumWindowsProc = ctypes.WINFUNCTYPE(
            ctypes.c_bool,
            wintypes.HWND,
            wintypes.LPARAM
        )


        def callback(
            hwnd,
            lparam
        ):

            try:

                if not user32.IsWindowVisible(
                    hwnd
                ):

                    return True


                length = (
                    user32.GetWindowTextLengthW(
                        hwnd
                    )
                )


                if length <= 0:

                    return True


                buffer = (
                    ctypes.create_unicode_buffer(
                        length + 1
                    )
                )


                user32.GetWindowTextW(
                    hwnd,
                    buffer,
                    length + 1
                )


                title = (
                    buffer.value
                    .strip()
                )


                if not title:

                    return True


                pid = wintypes.DWORD()


                user32.GetWindowThreadProcessId(
                    hwnd,
                    ctypes.byref(pid)
                )


                if pid.value <= 0:

                    return True


                windows.append(
                    {
                        "pid": int(
                            pid.value
                        ),
                        "title": title
                    }
                )


            except Exception:

                pass


            return True


        callback_reference = EnumWindowsProc(
            callback
        )


        user32.EnumWindows(
            callback_reference,
            0
        )


    except Exception:

        logger.exception(
            "Could not enumerate visible windows"
        )


    return windows


# =========================================================
# WINDOW TITLE MATCH
#
# Main target here is the RESOLVED Windows app name,
# not the user's raw speech.
#
# Example:
#
# user speech:
#     ld player
#
# Start Apps resolves:
#     LDMultiPlayer
#
# visible title:
#     LDMultiPlayer
#
# This avoids having to hard-code dnmultiplayerex.exe.
# =========================================================

def _window_matches_app_name(
    window_title,
    resolved_app_name
):

    title_normalized = (
        _normalize_display_text(
            window_title
        )
    )


    app_normalized = (
        _normalize_display_text(
            resolved_app_name
        )
    )


    if (
        not title_normalized
        or not app_normalized
    ):

        return False


    # -----------------------------------------------------
    # STRONGEST:
    # exact title
    # -----------------------------------------------------

    if title_normalized == app_normalized:

        return True


    title_compact = (
        _compact_text(
            window_title
        )
    )


    app_compact = (
        _compact_text(
            resolved_app_name
        )
    )


    if (
        not title_compact
        or not app_compact
    ):

        return False


    # -----------------------------------------------------
    # Common desktop pattern:
    #
    # document-name - Application Name
    #
    # Only allow for reasonably descriptive app names.
    # -----------------------------------------------------

    if len(
        app_compact
    ) >= 7:

        if title_normalized.endswith(
            app_normalized
        ):

            return True


        if title_normalized.startswith(
            app_normalized
        ):

            return True


    # -----------------------------------------------------
    # Very strong fuzzy similarity only.
    # -----------------------------------------------------

    similarity = (
        SequenceMatcher(
            None,
            title_compact,
            app_compact
        )
        .ratio()
    )


    if similarity >= 0.92:

        return True


    return False


# =========================================================
# TERMINATE SPECIFIC WINDOW PIDS
# =========================================================

def _terminate_window_pids(
    pids
):

    closed_count = 0

    unique_pids = set(
        int(pid)
        for pid in pids
        if pid
    )


    for pid in unique_pids:

        try:

            proc = psutil.Process(
                pid
            )


            proc_name = (
                proc.name()
                or ""
            ).lower()


            if _is_protected_process(
                proc_name,
                pid
            ):

                logger.warning(
                    (
                        "Blocked protected window process "
                        "PID=%s name=%s"
                    ),
                    pid,
                    proc_name
                )

                continue


            proc.terminate()

            closed_count += 1


            logger.info(
                (
                    "Terminated resolved app window "
                    "PID=%s process=%s"
                ),
                pid,
                proc_name
            )


        except (
            psutil.NoSuchProcess,
            psutil.AccessDenied
        ):

            continue


        except Exception:

            logger.exception(
                "Could not terminate PID %s",
                pid
            )


    return closed_count


# =========================================================
# CLOSE BY RESOLVED WINDOWS APP DISPLAY NAME
# =========================================================

def _close_resolved_app_windows(
    resolved_app
):

    if not isinstance(
        resolved_app,
        dict
    ):

        return 0


    display_name = str(
        resolved_app.get(
            "name",
            ""
        )
    ).strip()


    if not display_name:

        return 0


    windows = (
        _get_visible_windows()
    )


    matching_pids = []


    for window in windows:

        title = (
            window.get(
                "title",
                ""
            )
        )


        if not _window_matches_app_name(
            title,
            display_name
        ):

            continue


        matching_pids.append(
            window.get(
                "pid"
            )
        )


        logger.info(
            (
                "Resolved app window match | "
                "app='%s' | title='%s' | PID=%s"
            ),
            display_name,
            title,
            window.get(
                "pid"
            )
        )


    if not matching_pids:

        return 0


    return _terminate_window_pids(
        matching_pids
    )


# =========================================================
# CONSERVATIVE RAW WINDOW FALLBACK
#
# Used only if Start Apps could not resolve the app.
#
# Exact window-title matching only.
# No aggressive fuzzy process killing.
# =========================================================

def _close_exact_window_title(
    search_name
):

    target_normalized = (
        _normalize_display_text(
            search_name
        )
    )


    if not target_normalized:

        return 0


    windows = (
        _get_visible_windows()
    )


    pids = []


    for window in windows:

        title_normalized = (
            _normalize_display_text(
                window.get(
                    "title",
                    ""
                )
            )
        )


        if title_normalized != target_normalized:

            continue


        pids.append(
            window.get(
                "pid"
            )
        )


    if not pids:

        return 0


    return _terminate_window_pids(
        pids
    )


# =========================================================
# CLOSE APP
# =========================================================

def close_app(app_name):

    search_name = clean_app_name(
        app_name
    )


    if not search_name:

        return None


    # -----------------------------------------------------
    # VERY SHORT NAMES ARE UNSAFE
    #
    # Example:
    # close x
    #
    # must not terminate arbitrary processes.
    # -----------------------------------------------------

    if len(
        search_name
    ) < 3:

        logger.warning(
            "Blocked unsafe short close request: %s",
            search_name
        )

        return None


    # =====================================================
    # STAGE 1
    # KNOWN SAFE PROCESS MAP
    # =====================================================

    known_processes = (
        KNOWN_PROCESSES.get(
            search_name
        )
    )


    if known_processes:

        total_closed = 0


        for process_name in known_processes:

            total_closed += (
                _terminate_process_name(
                    process_name
                )
            )


        if total_closed > 0:

            logger.info(
                (
                    "Closed known app '%s'; "
                    "processes=%s"
                ),
                search_name,
                total_closed
            )


            return (
                f"Closing {search_name}."
            )


    # =====================================================
    # STAGE 2
    # EXACT PROCESS NAME
    #
    # Still conservative:
    # no substring process killing.
    # =====================================================

    normalized_search = (
        _process_stem(
            search_name
        )
    )


    if len(
        normalized_search
    ) >= 3:

        closed_count = 0


        for proc in psutil.process_iter(
            [
                "pid",
                "name"
            ]
        ):

            try:

                raw_name = (
                    proc.info.get(
                        "name"
                    )
                    or ""
                )


                proc_name_lower = (
                    raw_name
                    .lower()
                    .strip()
                )


                if (
                    not proc_name_lower
                    or _is_protected_process(
                        proc_name_lower,
                        proc.pid
                    )
                ):

                    continue


                normalized_process = (
                    _process_stem(
                        raw_name
                    )
                )


                if (
                    normalized_process
                    != normalized_search
                ):

                    continue


                proc.terminate()

                closed_count += 1


            except (
                psutil.NoSuchProcess,
                psutil.AccessDenied
            ):

                continue


            except Exception:

                logger.exception(
                    (
                        "Exact process close failed "
                        "for PID %s"
                    ),
                    getattr(
                        proc,
                        "pid",
                        "unknown"
                    )
                )


        if closed_count > 0:

            logger.info(
                (
                    "Closed exact process '%s'; "
                    "matched=%s"
                ),
                search_name,
                closed_count
            )


            return (
                f"Closing {search_name}."
            )


    # =====================================================
    # STAGE 3
    # RESOLVE USER NAME THROUGH WINDOWS START APPS
    #
    # Example:
    #
    # ld player
    #     ↓
    # LDMultiPlayer
    #     ↓
    # visible window title
    #     ↓
    # correct PID
    # =====================================================

    resolved_app = (
        find_app(
            search_name
        )
    )


    if resolved_app:

        closed_count = (
            _close_resolved_app_windows(
                resolved_app
            )
        )


        if closed_count > 0:

            display_name = (
                resolved_app.get(
                    "name",
                    search_name
                )
            )


            logger.info(
                (
                    "Generic app close resolved "
                    "'%s' -> '%s'; closed=%s"
                ),
                search_name,
                display_name,
                closed_count
            )


            return (
                f"Closing {display_name}."
            )


        logger.info(
            (
                "Resolved Windows app '%s' "
                "but no safe visible-window "
                "process was found"
            ),
            resolved_app.get(
                "name",
                search_name
            )
        )


    # =====================================================
    # STAGE 4
    # EXACT WINDOW TITLE FALLBACK
    #
    # Useful for portable/non-Start-menu applications.
    # =====================================================

    closed_count = (
        _close_exact_window_title(
            search_name
        )
    )


    if closed_count > 0:

        logger.info(
            (
                "Closed exact-title app '%s'; "
                "windows=%s"
            ),
            search_name,
            closed_count
        )


        return (
            f"Closing {search_name}."
        )


    # =====================================================
    # NOTHING SAFE FOUND
    # =====================================================

    logger.info(
        (
            "No safe process/window match "
            "found for: %s"
        ),
        search_name
    )


    return None