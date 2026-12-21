"""File Explorer, Calculator, Settings, Task Manager, common folders, and battery."""
from __future__ import annotations

import os
import re
import subprocess
from ..app_launcher import close_app
from ..battery import get_battery

def handle_builtin_app_commands(command: str, raw_command: str, cmd=None):
    if cmd is None:
        from .. import commands as cmd
    close_file_explorer_windows = cmd.close_file_explorer_windows
    logger = cmd.logger

    # =====================================================
    # FILE EXPLORER
    #
    # IMPORTANT:
    # Handle this BEFORE generic "close app".
    # =====================================================


    # -----------------------------------------------------
    # OPEN FILE EXPLORER
    # -----------------------------------------------------

    if (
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


    return None
