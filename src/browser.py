import os
import shutil
import subprocess
import requests
import websocket
import json
import time
import re
from pathlib import Path
from urllib.parse import quote


# =========================================================
# CHROME SETTINGS
# =========================================================

PROJECT_ROOT = Path(__file__).resolve().parents[1]
CHROME_PROFILE = PROJECT_ROOT / "chrome-profile"


def _find_chrome_path():
    """Find Chrome using PATH, user configuration, or standard install locations."""
    configured = os.environ.get("JARVIS_CHROME_PATH")
    if configured and Path(configured).is_file():
        return configured
    found = shutil.which("chrome") or shutil.which("chrome.exe")
    if found:
        return found
    candidates = (
        Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Google/Chrome/Application/chrome.exe",
        Path(os.environ.get("LOCALAPPDATA", str(Path.home() / "AppData/Local"))) / "Google/Chrome/Application/chrome.exe",
    )
    return str(next((path for path in candidates if path.is_file()), "chrome.exe"))


CHROME_PATH = _find_chrome_path()

# SECURITY: explicitly bind the debug port to 127.0.0.1
# (this machine only) instead of relying on Chrome's
# default behaviour. Combined with --remote-allow-origins
# below, this means only processes running ON THIS LAPTOP
# can talk to Jarvis's Chrome control channel -- not other
# devices on the network, and not arbitrary websites.

CHROME_DEBUG_PORT = 9222
CHROME_DEBUG_HOST = "127.0.0.1"
CHROME_DEBUG_URL = f"http://{CHROME_DEBUG_HOST}:{CHROME_DEBUG_PORT}"


# =========================================================
# WEBSITE LIST
# =========================================================

WEBSITES = {
    "chatgpt": "https://chatgpt.com",
    "youtube": "https://youtube.com",
    "whatsapp": "https://web.whatsapp.com",
    "gmail": "https://mail.google.com",
    "spotify": "https://open.spotify.com",
    "instagram": "https://www.instagram.com",
    "telegram": "https://web.telegram.org",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "flipkart": "https://www.flipkart.com",
}


# =========================================================
# GET OPEN CHROME TABS
# =========================================================

def get_tabs():

    try:

        response = requests.get(
            f"{CHROME_DEBUG_URL}/json/list",
            timeout=3
        )

        return response.json()

    except Exception:

        return []


# =========================================================
# OPEN WEBSITE IN JARVIS CHROME
# =========================================================

def open_in_chrome(url):

    # FIRST TRY: existing Jarvis Chrome

    try:

        encoded_url = quote(
            url,
            safe=":/?=&%+-._~"
        )

        response = requests.put(
            f"{CHROME_DEBUG_URL}/json/new?{encoded_url}",
            timeout=3
        )

        if response.status_code in (200, 201):

            return True

    except Exception:

        pass


    # SECOND TRY: start Jarvis Chrome
    # SECURITY: --remote-debugging-address pins the debug
    # port to localhost only. --remote-allow-origins limits
    # which page origins may open a DevTools WebSocket to it.

    try:

        subprocess.Popen([
            CHROME_PATH,
            f"--remote-debugging-port={CHROME_DEBUG_PORT}",
            f"--remote-debugging-address={CHROME_DEBUG_HOST}",
            f"--remote-allow-origins={CHROME_DEBUG_URL}",
            "--user-data-dir=" + str(CHROME_PROFILE),
            url
        ])

        time.sleep(0.5)

        return True

    except Exception:

        return False


# =========================================================
# CLOSE SPECIFIC TAB
# =========================================================

def _send_close_command(ws_url):
    """
    Sends the tab-close command over the DevTools websocket
    and WAITS briefly for acknowledgement before closing the
    connection, instead of firing-and-forgetting. Returns
    True if we got any response (or timed out gracefully),
    False only if the connection itself failed.
    """

    try:

        ws = websocket.create_connection(
            ws_url,
            origin=CHROME_DEBUG_URL,
            timeout=3
        )

        ws.send(
            json.dumps({
                "id": 1,
                "method": "Page.close"
            })
        )

        try:

            # Wait briefly for Chrome to acknowledge the
            # command actually landed, instead of closing
            # the socket immediately.

            ws.recv()

        except Exception:

            # No response within timeout is fine -- the
            # command was still sent. We just don't want
            # to hang forever waiting.

            pass

        ws.close()

        return True

    except Exception:

        return False


def close_tab(url_keyword):

    tabs = get_tabs()

    for tab in tabs:

        if tab.get("type") != "page":
            continue

        url = tab.get("url", "").lower()

        if url_keyword.lower() in url:

            ws_url = tab.get(
                "webSocketDebuggerUrl"
            )

            if not ws_url:
                continue

            if _send_close_command(ws_url):

                return f"Closed {url_keyword} tab."

            return (
                f"Could not close the {url_keyword} tab."
            )

    return f"{url_keyword} tab is not open."


# =========================================================
# CLOSE ALL MATCHING TABS
# =========================================================

def close_all_tabs(url_keyword):

    tabs = get_tabs()

    closed = 0

    for tab in tabs:

        if tab.get("type") != "page":
            continue

        url = tab.get("url", "").lower()

        if url_keyword.lower() not in url:
            continue

        ws_url = tab.get(
            "webSocketDebuggerUrl"
        )

        if not ws_url:
            continue

        if _send_close_command(ws_url):

            closed += 1

    if closed == 0:

        return f"No {url_keyword} tabs are open."

    return (
        f"Closed {closed} "
        f"{url_keyword} tab(s)."
    )


# =========================================================
# WEBSITE URL
# =========================================================

def get_website_url(name):

    name = name.lower().strip()

    aliases = {

        "chatgpt": "chatgpt",
        "chat gpt": "chatgpt",

        "youtube": "youtube",

        "whatsapp": "whatsapp",

        "gmail": "gmail",

        "spotify": "spotify",

        "instagram": "instagram",

        "telegram": "telegram",

        "x": "x",
        "twitter": "x",

        "flipkart": "flipkart",
    }

    key = aliases.get(name)

    if key:

        return WEBSITES[key]

    return None


# =========================================================
# WEBSITE CLOSE KEYWORD
# =========================================================

def get_website_key(name):

    name = name.lower().strip()

    aliases = {

        "chatgpt": "chatgpt.com",
        "chat gpt": "chatgpt.com",

        "youtube": "youtube.com",

        "whatsapp": "web.whatsapp.com",

        "gmail": "mail.google.com",

        "spotify": "open.spotify.com",

        "instagram": "instagram.com",

        "telegram": "web.telegram.org",

        "x": "x.com",
        "twitter": "x.com",

        "flipkart": "flipkart.com",
    }

    return aliases.get(name)


# =========================================================
# SPLIT MULTIPLE NAMES OUT OF A COMMAND
# Handles "youtube and gmail", "youtube, gmail",
# "youtube and open gmail" etc. all in ONE pass, so the
# separators never conflict with each other (this is what
# caused "open X and open Y" to parse incorrectly before).
# =========================================================

_SEPARATOR_PATTERN = re.compile(
    r"\s*(?:,|\band\b|\bopen\b)\s*"
)


def _split_names(text):

    parts = _SEPARATOR_PATTERN.split(text)

    return [
        part.strip()
        for part in parts
        if part.strip()
    ]


# =========================================================
# OPEN MULTIPLE WEBSITES
# =========================================================

def open_multiple_websites(command):

    text = command.lower().strip()

    if text.startswith("open "):

        text = text[5:].strip()

    names = _split_names(text)

    opened = []

    for name in names:

        url = get_website_url(name)

        if url:

            if open_in_chrome(url):

                opened.append(name)

            time.sleep(0.3)

    if opened:

        return (
            "Opening "
            + ", ".join(opened)
            + "."
        )

    return None


# =========================================================
# CLOSE MULTIPLE WEBSITES
# =========================================================

def close_multiple_websites(command):

    text = command.lower().strip()

    if text.startswith("close "):

        text = text[6:].strip()

    names = _split_names(text)

    results = []

    for name in names:

        keyword = get_website_key(name)

        if keyword:

            results.append(
                close_tab(keyword)
            )

    if results:

        return " ".join(results)

    return None


# =========================================================
# YOUTUBE SEARCH
# =========================================================

def youtube_search(search_text):

    search_text = search_text.strip()

    if search_text.startswith("for "):

        search_text = search_text[4:].strip()

    if not search_text:

        return None

    search_url = (
        "https://www.youtube.com/results?search_query="
        + quote(search_text)
    )

    if open_in_chrome(search_url):

        return (
            f"Searching YouTube for "
            f"{search_text}."
        )

    return "Could not open YouTube search."


# =========================================================
# GOOGLE SEARCH
# =========================================================

def google_search(search_text):

    search_text = search_text.strip()

    if search_text.startswith("for "):

        search_text = search_text[4:].strip()

    if not search_text:

        return None

    search_url = (
        "https://www.google.com/search?q="
        + quote(search_text)
    )

    if open_in_chrome(search_url):

        return (
            f"Searching Google for "
            f"{search_text}."
        )

    return "Could not open Google search."


# =========================================================
# MAIN WEBSITE CONTROLLER
# =========================================================

def open_website(command):

    command = command.lower().strip()


    # =====================================================
    # OPEN YOUTUBE AND SEARCH
    # =====================================================

    if (
        command.startswith("open ")
        and " and search " in command
    ):

        before_search, search_text = command.split(
            " and search ",
            1
        )

        website_part = before_search[5:].strip()

        if "youtube" in website_part:

            return youtube_search(
                search_text
            )

        opened = open_multiple_websites(
            before_search
        )

        google_result = google_search(
            search_text
        )

        if opened:

            return (
                opened
                + " "
                + google_result
            )

        return google_result


    # =====================================================
    # CLOSE ALL
    # =====================================================

    if command.startswith("close all "):

        website_name = command[10:].strip()

        keyword = get_website_key(
            website_name
        )

        if keyword:

            return close_all_tabs(
                keyword
            )


    # =====================================================
    # CLOSE MULTIPLE
    # =====================================================

    if (
        command.startswith("close ")
        and (
            " and " in command
            or "," in command
        )
    ):

        result = close_multiple_websites(
            command
        )

        if result:

            return result


    # =====================================================
    # CLOSE ONE WEBSITE
    # =====================================================

    if command.startswith("close "):

        website_name = command[6:].strip()

        keyword = get_website_key(
            website_name
        )

        if keyword:

            return close_tab(
                keyword
            )


    # =====================================================
    # YOUTUBE SEARCH
    # =====================================================

    if "search youtube" in command:

        search_text = command.split(
            "search youtube",
            1
        )[1].strip()

        return youtube_search(
            search_text
        )


    # =====================================================
    # GOOGLE SEARCH
    # =====================================================

    if command.startswith("search "):

        search_text = command[7:].strip()

        return google_search(
            search_text
        )


    # =====================================================
    # OPEN WEBSITE (multi)
    # =====================================================

    if command.startswith("open "):

        result = open_multiple_websites(
            command
        )

        if result:

            return result


    # =====================================================
    # SINGLE WEBSITE
    # =====================================================

    if command.startswith("open "):

        website_name = command[5:].strip()

        url = get_website_url(
            website_name
        )

        if url:

            if open_in_chrome(url):

                return (
                    f"Opening "
                    f"{website_name.title()}."
                )

            return (
                f"Could not open "
                f"{website_name.title()}."
            )


    # =====================================================
    # WEBSITE WITHOUT "OPEN"
    # =====================================================

    for name, url in WEBSITES.items():

        if command == name:

            if open_in_chrome(url):

                return (
                    f"Opening "
                    f"{name.title()}."
                )


    # =====================================================
    # NO COMMAND
    # =====================================================

    return None