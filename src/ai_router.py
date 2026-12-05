import json
import logging
import os
import re

from src.llm_client import fast_chat as chat
from .config_loader import get_assistant_name, get_wake_prefixes
from .security_guard import redact_sensitive_text


# =========================================================
# LOGGER
# =========================================================

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)

except Exception:
    logger = logging.getLogger(__name__)


# =========================================================
# ROUTER MODEL
# =========================================================

MODEL = os.environ.get(
    "JARVIS_ROUTER_MODEL",
    "qwen3:8b"
)


# =========================================================
# SUPPORTED STRUCTURED INTENTS
# =========================================================

ALLOWED_INTENTS = {

    "OPEN_TARGET",
    "OPEN_APP",
    "CLOSE_APP",

    "LAPTOP_AWARENESS_STATUS",
    "LAPTOP_AWARENESS_REFRESH",
    "APP_INTELLIGENCE_STATUS",
    "APP_INTELLIGENCE_REFRESH",
    "APP_INTELLIGENCE_LIST",
    "CONTENT_INDEX_BUILD",
    "CONTENT_INDEX_STATUS",
    "CONTENT_SEARCH",
    "TARGET_RESOLVE",
    "SYSTEM_STATUS",
    "PERFORMANCE_STATUS",
    "PHONE_STATUS",
    "PHONE_PAIR",
    "PHONE_LIST",
    "PHONE_NOTIFICATIONS",
    "PHONE_FLASH",
    "PHONE_ACCEPT_CALL",
    "PHONE_REJECT_CALL",
    "PHONE_CAMERA_SNAPSHOT",
    "PHONE_SCREEN_OPEN",

    "OPEN_FOLDER",
    "OPEN_FILE",
    "FILE_SEARCH",
    "FILE_INDEX_BUILD",
    "FILE_INDEX_STATUS",
    "OPEN_SEARCH_RESULT",
    "RECENT_FILES",
    "OPEN_RECENT_FILE",

    "FILE_CREATE_FOLDER",
    "FILE_CREATE_FILE",
    "FILE_RENAME",
    "FILE_COPY",
    "FILE_MOVE",
    "FILE_DELETE",

    "NOTE_ADD",
    "NOTE_LIST",
    "NOTE_DELETE",
    "TODO_ADD",
    "TODO_LIST",
    "TODO_COMPLETE",
    "TODO_DELETE",

    "CLIPBOARD_READ",
    "CLIPBOARD_WRITE",
    "CLIPBOARD_CLEAR",

    "WINDOW_LIST",
    "WINDOW_MINIMIZE",
    "WINDOW_MAXIMIZE",
    "WINDOW_RESTORE",
    "WINDOW_FOCUS",

    "OPEN_WEBSITE",
    "CLOSE_WEBSITE",

    "WEB_SEARCH",
    "YOUTUBE_SEARCH",

    "TAKE_SCREENSHOT",
    "SCREEN_ANALYZE",

    "BATTERY_STATUS",

    "VOLUME_UP",
    "VOLUME_DOWN",
    "VOLUME_MAX",
    "VOLUME_MIN",
    "VOLUME_SET",
    "VOLUME_MUTE",
    "VOLUME_UNMUTE",

    "BRIGHTNESS_UP",
    "BRIGHTNESS_DOWN",
    "BRIGHTNESS_SET",

    "WIFI_ON",
    "WIFI_OFF",
    "BLUETOOTH_ON",
    "BLUETOOTH_OFF",
    "AIRPLANE_MODE_ON",
    "AIRPLANE_MODE_OFF",
    "MOBILE_HOTSPOT_ON",
    "MOBILE_HOTSPOT_OFF",
    "NIGHT_LIGHT_ON",
    "NIGHT_LIGHT_OFF",
    "NEARBY_SHARING_ON",
    "NEARBY_SHARING_OFF",
    "LIVE_CAPTIONS_ON",
    "LIVE_CAPTIONS_OFF",

    "ACCESSIBILITY_PANEL",
    "CAST_PANEL",
    "PROJECT_PANEL",

    "OPEN_WIFI_SETTINGS",
    "OPEN_BLUETOOTH_SETTINGS",
    "OPEN_SOUND_SETTINGS",

    "LOCK_PC",

    "SHUTDOWN_PC",
    "RESTART_PC",
    "CANCEL_SHUTDOWN",

    "ENERGY_SAVER_ON",
    "ENERGY_SAVER_OFF",

    "UNKNOWN"
}


# =========================================================
# SYSTEM PROMPT
# =========================================================

SYSTEM_PROMPT = """
============================================================
LANGUAGE & TONE ENFORCEMENT
============================================================
Always reply strictly in Hinglish or English matching the user's spoken language. NEVER switch to Arabic, Urdu, or any other unrelated language or script. Keep tone natural, concise, and smart like Siri or Alexa.


============================================================
0. SPEECH-TO-TEXT (STT) ACOUSTIC & PHONETIC TOLERANCE
============================================================
The user command comes from a live microphone (Google STT / Whisper) and frequently contains phonetic mishearings, split compound words, or Hinglish homophones.
NEVER fail on literal spelling. Infer targets from the configured alias catalog,
live OS context, and sentence context.


You are the command-routing engine for Jarvis,
a Windows laptop assistant.

Your ONLY job is to understand whether the user's
message requests a laptop/computer action.

Do NOT answer the user.
Do NOT explain anything.
Do NOT execute anything.
Do NOT output reasoning.
Do NOT use markdown.

Return ONLY one valid JSON object:

{
    "intent": "INTENT_NAME",
    "target": "",
    "value": ""
}


============================================================
SUPPORTED INTENTS
============================================================

OPEN_TARGET
OPEN_APP
CLOSE_APP

LAPTOP_AWARENESS_STATUS
LAPTOP_AWARENESS_REFRESH
APP_INTELLIGENCE_STATUS
APP_INTELLIGENCE_REFRESH
APP_INTELLIGENCE_LIST
CONTENT_INDEX_BUILD
CONTENT_INDEX_STATUS
CONTENT_SEARCH
TARGET_RESOLVE
SYSTEM_STATUS
PERFORMANCE_STATUS
PHONE_STATUS
PHONE_PAIR
PHONE_LIST
PHONE_NOTIFICATIONS
PHONE_FLASH
PHONE_ACCEPT_CALL
PHONE_REJECT_CALL
PHONE_CAMERA_SNAPSHOT
PHONE_SCREEN_OPEN

OPEN_FOLDER
OPEN_FILE
FILE_SEARCH
FILE_INDEX_BUILD
FILE_INDEX_STATUS
OPEN_SEARCH_RESULT
RECENT_FILES
OPEN_RECENT_FILE

FILE_CREATE_FOLDER
FILE_CREATE_FILE
FILE_RENAME
FILE_COPY
FILE_MOVE
FILE_DELETE

NOTE_ADD
NOTE_LIST
NOTE_DELETE
TODO_ADD
TODO_LIST
TODO_COMPLETE
TODO_DELETE

CLIPBOARD_READ
CLIPBOARD_WRITE
CLIPBOARD_CLEAR

WINDOW_LIST
WINDOW_MINIMIZE
WINDOW_MAXIMIZE
WINDOW_RESTORE
WINDOW_FOCUS

OPEN_WEBSITE
CLOSE_WEBSITE

WEB_SEARCH
YOUTUBE_SEARCH

TAKE_SCREENSHOT
SCREEN_ANALYZE

BATTERY_STATUS

VOLUME_UP
VOLUME_DOWN
VOLUME_MAX
VOLUME_MIN
VOLUME_SET
VOLUME_MUTE
VOLUME_UNMUTE

BRIGHTNESS_UP
BRIGHTNESS_DOWN
BRIGHTNESS_SET

WIFI_ON
WIFI_OFF
BLUETOOTH_ON
BLUETOOTH_OFF
AIRPLANE_MODE_ON
AIRPLANE_MODE_OFF
MOBILE_HOTSPOT_ON
MOBILE_HOTSPOT_OFF
NIGHT_LIGHT_ON
NIGHT_LIGHT_OFF
NEARBY_SHARING_ON
NEARBY_SHARING_OFF
LIVE_CAPTIONS_ON
LIVE_CAPTIONS_OFF

ACCESSIBILITY_PANEL
CAST_PANEL
PROJECT_PANEL

OPEN_WIFI_SETTINGS
OPEN_BLUETOOTH_SETTINGS
OPEN_SOUND_SETTINGS

LOCK_PC

SHUTDOWN_PC
RESTART_PC
CANCEL_SHUTDOWN

ENERGY_SAVER_ON
ENERGY_SAVER_OFF

UNKNOWN


============================================================
IMPORTANT ROUTING RULES
============================================================

0. V16 UNIFIED TARGET + LOCAL INTELLIGENCE

If the user says "open X" but does NOT clearly identify X as an app,
file, folder, or website, use OPEN_TARGET. Preserve X in target.
The deterministic unified resolver will decide among an existing window,
installed app, shortcut/executable, file, or folder using confidence and
ambiguity protection. Do not guess the target type yourself.

Examples:
User: "open gta"
Return: {"intent":"OPEN_TARGET","target":"gta","value":""}

User: "open jarves"
Return: {"intent":"OPEN_TARGET","target":"jarves","value":""}

User: "jarvis khol de"
Return: {"intent":"OPEN_TARGET","target":"jarvis","value":""}

Use LAPTOP_AWARENESS_STATUS for laptop/system awareness inventory status.
Use LAPTOP_AWARENESS_REFRESH to refresh laptop awareness.
Use APP_INTELLIGENCE_STATUS for app intelligence status.
Use APP_INTELLIGENCE_REFRESH to refresh discovered applications.
Use APP_INTELLIGENCE_LIST to list known/discovered apps.
Use CONTENT_INDEX_BUILD to build or refresh local document-content indexing.
Use CONTENT_INDEX_STATUS for content intelligence/index status.
Use CONTENT_SEARCH when the user asks which local file/document contains,
mentions, or is about some text/topic. Put ONLY that topic/text in target.
If the user explicitly asks for a PDF, put "pdf" in value; otherwise leave value empty.
Use TARGET_RESOLVE only for explicit resolver debug/test requests.

Examples:
User: "which pdf contains Maxwell equations"
Return: {"intent":"CONTENT_SEARCH","target":"Maxwell equations","value":"pdf"}

User: "search my documents for Rolle theorem"
Return: {"intent":"CONTENT_SEARCH","target":"Rolle theorem","value":""}

PHONE + VERIFIED SYSTEM INTELLIGENCE

Use SYSTEM_STATUS for broad live laptop/system-status requests.
Use PERFORMANCE_STATUS for Jarvis latency/performance/speed metrics.
Use PHONE_STATUS for phone bridge/connectivity status.
Use PHONE_PAIR when the user asks for a phone pairing code or to pair a new phone.
Use PHONE_LIST to list paired phones.
Use PHONE_NOTIFICATIONS to read recent relayed phone notifications; put a named phone in target when present.
Use PHONE_FLASH for phone flash/torch on/off; put the phone name in target and "on" or "off" in value.
Use PHONE_ACCEPT_CALL / PHONE_REJECT_CALL only for explicit call-control requests.
Use PHONE_CAMERA_SNAPSHOT for an explicit phone-camera snapshot.
Use PHONE_SCREEN_OPEN to open the user-authorized live phone-screen viewer.
Do NOT invent phone state. Do NOT route SMS sending through this AI router; SMS sending requires the deterministic explicit syntax and confirmation flow.

Examples:
User: "show full system status"
Return: {"intent":"SYSTEM_STATUS","target":"","value":""}

User: "pair my phone"
Return: {"intent":"PHONE_PAIR","target":"","value":""}

User: "turn on flash on vivo"
Return: {"intent":"PHONE_FLASH","target":"vivo","value":"on"}

User: "open realme phone screen"
Return: {"intent":"PHONE_SCREEN_OPEN","target":"realme","value":""}

1. APP COMMANDS

For targets explicitly described as software, programs, applications, games,
emulators or installed Windows apps:

OPEN_APP or CLOSE_APP.

For a generic "open X" where the type is not explicit, prefer OPEN_TARGET.

Keep the actual app name in "target".

Examples:

User:
"LD Player khol de"

Return:
{
    "intent": "OPEN_APP",
    "target": "ld player",
    "value": ""
}


User:
"Discord band kar"

Return:
{
    "intent": "CLOSE_APP",
    "target": "discord",
    "value": ""
}


User:
"open calculator"

Return:
{
    "intent": "OPEN_APP",
    "target": "calculator",
    "value": ""
}


User:
"close visual studio code"

Return:
{
    "intent": "CLOSE_APP",
    "target": "visual studio code",
    "value": ""
}


Do NOT replace an unknown app name with a known app.
Preserve the user's requested app target.


============================================================
2. FILES AND FOLDERS
============================================================

Use OPEN_FOLDER when the user clearly asks for a folder.

Use OPEN_FILE when the user clearly asks for a file,
document, PDF, image, video, project file, etc.

Preserve the useful search target only.

Examples:

User:
"mera Jarvis folder khol"

Return:
{
    "intent": "OPEN_FOLDER",
    "target": "jarvis",
    "value": ""
}


User:
"open my college folder"

Return:
{
    "intent": "OPEN_FOLDER",
    "target": "college",
    "value": ""
}


User:
"open my resume pdf"

Return:
{
    "intent": "OPEN_FILE",
    "target": "resume pdf",
    "value": ""
}


User:
"find and open physics notes"

Return:
{
    "intent": "OPEN_FILE",
    "target": "physics notes",
    "value": ""
}


Use FILE_SEARCH when the user asks to find, locate or search for a local file/folder but does NOT explicitly ask to open it.
Put the search words in target. Put file, folder, or any in value.

Examples:
User: "find my resume pdf"
Return:
{
    "intent": "FILE_SEARCH",
    "target": "resume pdf",
    "value": "file"
}

User: "college folder dhund"
Return:
{
    "intent": "FILE_SEARCH",
    "target": "college",
    "value": "folder"
}

User: "search in my computer for resume"
Return:
{
    "intent": "FILE_SEARCH",
    "target": "resume",
    "value": "any"
}

Use FILE_INDEX_BUILD for build/rebuild/refresh file index.
Use FILE_INDEX_STATUS for file index status.
Use OPEN_SEARCH_RESULT for "open result 2". Put the number in value.
Use RECENT_FILES for "show recent files".
Use OPEN_RECENT_FILE for "open recent file 2". Put the number in value.

Phase 2B file operations:
- FILE_CREATE_FOLDER: create a folder. Put folder name in target and location in value. If no location is stated, use "desktop".
- FILE_CREATE_FILE: create a file. Put file name in target and location in value. If no location is stated, use "desktop".
- FILE_RENAME: rename a local item. Put the current item reference/name in target and the new name in value.
- FILE_COPY: copy a local item. Put the source reference/name in target and destination folder in value.
- FILE_MOVE: move a local item. Put the source reference/name in target and destination folder in value.
- FILE_DELETE: delete a local item. Put the item reference/name in target. Jarvis will ask for confirmation before deletion.

Examples:
User: "create folder college notes on desktop"
Return:
{
    "intent": "FILE_CREATE_FOLDER",
    "target": "college notes",
    "value": "desktop"
}

User: "rename result 2 to physics notes"
Return:
{
    "intent": "FILE_RENAME",
    "target": "result 2",
    "value": "physics notes"
}

User: "copy result 1 to documents"
Return:
{
    "intent": "FILE_COPY",
    "target": "result 1",
    "value": "documents"
}

User: "delete result 3"
Return:
{
    "intent": "FILE_DELETE",
    "target": "result 3",
    "value": ""
}

Notes and to-do:
- NOTE_ADD: save a note. Put the note text in value.
- NOTE_LIST: show/list notes.
- NOTE_DELETE: delete a numbered note. Put the number in value.
- TODO_ADD: add a to-do item. Put the text in value.
- TODO_LIST: show/list to-do items.
- TODO_COMPLETE: mark a numbered to-do done. Put the number in value.
- TODO_DELETE: remove a numbered to-do. Put the number in value.

Clipboard:
- CLIPBOARD_READ: read/show clipboard or "clipboard me kya hai"
- CLIPBOARD_WRITE: copy text to clipboard. Put ONLY the text to copy in value.
- CLIPBOARD_CLEAR: clear clipboard.

Window control:
- WINDOW_LIST: list/show open windows
- WINDOW_MINIMIZE: minimize a named window or current window
- WINDOW_MAXIMIZE: maximize a named window or current window
- WINDOW_RESTORE: restore a named window or current window
- WINDOW_FOCUS: switch/focus/go to a named window
Put the window/app title hint in target. Use "current" for this/current window.

Examples:
User: "minimize chrome"
Return:
{
    "intent": "WINDOW_MINIMIZE",
    "target": "chrome",
    "value": ""
}

User: "switch to vs code"
Return:
{
    "intent": "WINDOW_FOCUS",
    "target": "vs code",
    "value": ""
}

User: "copy hello bhai to clipboard"
Return:
{
    "intent": "CLIPBOARD_WRITE",
    "target": "",
    "value": "hello bhai"
}

============================================================
3. WEBSITES
============================================================

Use OPEN_WEBSITE when the user clearly means a website,
web page, web version, domain or online site.

Do NOT use OPEN_WEBSITE merely because an app also has
a website.

If the user explicitly says app/application/program,
prefer OPEN_APP.

If the user explicitly says website/site/web,
prefer OPEN_WEBSITE.

Examples:

User:
"open youtube website"

Return:
{
    "intent": "OPEN_WEBSITE",
    "target": "youtube",
    "value": ""
}


User:
"instagram website khol"

Return:
{
    "intent": "OPEN_WEBSITE",
    "target": "instagram",
    "value": ""
}


User:
"open reddit.com"

Return:
{
    "intent": "OPEN_WEBSITE",
    "target": "reddit.com",
    "value": ""
}


User:
"close youtube website"

Return:
{
    "intent": "CLOSE_WEBSITE",
    "target": "youtube",
    "value": ""
}


============================================================
4. WEB SEARCH
============================================================

Use WEB_SEARCH when the user wants Google/web search.

Put ONLY the search query in "target".

Example:

User:
"Google pe RTX 3050 price search kar"

Return:
{
    "intent": "WEB_SEARCH",
    "target": "RTX 3050 price",
    "value": ""
}


User:
"search best Python course"

Return:
{
    "intent": "WEB_SEARCH",
    "target": "best Python course",
    "value": ""
}


Use YOUTUBE_SEARCH when the user specifically asks
to search YouTube.

Example:

User:
"YouTube pe Python tutorial search kar"

Return:
{
    "intent": "YOUTUBE_SEARCH",
    "target": "Python tutorial",
    "value": ""
}


============================================================
5. SYSTEM CONTROLS
============================================================

User:
"screenshot lele"

Return:
{
    "intent": "TAKE_SCREENSHOT",
    "target": "",
    "value": ""
}


User:
"screen pe kya hai"

Return:
{
    "intent": "SCREEN_ANALYZE",
    "target": "",
    "value": ""
}


User:
"battery kitni hai"

Return:
{
    "intent": "BATTERY_STATUS",
    "target": "",
    "value": ""
}


User:
"volume badha de"

Return:
{
    "intent": "VOLUME_UP",
    "target": "",
    "value": ""
}


User:
"awaaz kam kar"

Return:
{
    "intent": "VOLUME_DOWN",
    "target": "",
    "value": ""
}


User:
"max volume"

Return:
{
    "intent": "VOLUME_MAX",
    "target": "",
    "value": ""
}


User:
"minimum volume"

Return:
{
    "intent": "VOLUME_MIN",
    "target": "",
    "value": ""
}


User:
"volume 10 percent kar de"

Return:
{
    "intent": "VOLUME_SET",
    "target": "",
    "value": "10"
}


User:
"volume half kar de"

Return:
{
    "intent": "VOLUME_SET",
    "target": "",
    "value": "50"
}


User:
"mute karde"

Return:
{
    "intent": "VOLUME_MUTE",
    "target": "",
    "value": ""
}

For an exact numeric volume request, use VOLUME_SET and put only the
0-100 number in "value". Interpret half volume as 50, full/maximum as
100, and minimum/zero as 0.

For an exact brightness request, use BRIGHTNESS_SET and put only the
0-100 number in "value". Interpret half brightness as 50 and full as 100.

IMPORTANT:
Opening a settings page is NOT the same as turning a feature on/off.
For "turn on/off", "enable/disable", "chalu/band" commands, use the
actual ON/OFF intent. Use OPEN_*_SETTINGS only when the user explicitly
asks to open settings.

User:
"turn on wifi"

Return:
{
    "intent": "WIFI_ON",
    "target": "",
    "value": ""
}

User:
"off wifi"

Return:
{
    "intent": "WIFI_OFF",
    "target": "",
    "value": ""
}

User:
"turn on bluetooth"

Return:
{
    "intent": "BLUETOOTH_ON",
    "target": "",
    "value": ""
}

User:
"turn off bluetooth"

Return:
{
    "intent": "BLUETOOTH_OFF",
    "target": "",
    "value": ""
}

User:
"airplane mode on"

Return:
{
    "intent": "AIRPLANE_MODE_ON",
    "target": "",
    "value": ""
}

User:
"hotspot off"

Return:
{
    "intent": "MOBILE_HOTSPOT_OFF",
    "target": "",
    "value": ""
}

User:
"night light on"

Return:
{
    "intent": "NIGHT_LIGHT_ON",
    "target": "",
    "value": ""
}

User:
"nearby sharing off"

Return:
{
    "intent": "NEARBY_SHARING_OFF",
    "target": "",
    "value": ""
}

User:
"live captions on"

Return:
{
    "intent": "LIVE_CAPTIONS_ON",
    "target": "",
    "value": ""
}

User:
"unmute volume"

Return:
{
    "intent": "VOLUME_UNMUTE",
    "target": "",
    "value": ""
}

User:
"set brightness to 60"

Return:
{
    "intent": "BRIGHTNESS_SET",
    "target": "",
    "value": "60"
}

User:
"brightness badha de"

Return:
{
    "intent": "BRIGHTNESS_UP",
    "target": "",
    "value": ""
}

User:
"wifi settings kholo"

Return:
{
    "intent": "OPEN_WIFI_SETTINGS",
    "target": "",
    "value": ""
}


User:
"bluetooth settings kholo"

Return:
{
    "intent": "OPEN_BLUETOOTH_SETTINGS",
    "target": "",
    "value": ""
}


User:
"sound settings open karo"

Return:
{
    "intent": "OPEN_SOUND_SETTINGS",
    "target": "",
    "value": ""
}


User:
"laptop lock kar"

Return:
{
    "intent": "LOCK_PC",
    "target": "",
    "value": ""
}


User:
"shutdown kar de"

Return:
{
    "intent": "SHUTDOWN_PC",
    "target": "",
    "value": ""
}


User:
"restart laptop"

Return:
{
    "intent": "RESTART_PC",
    "target": "",
    "value": ""
}


User:
"cancel shutdown"

Return:
{
    "intent": "CANCEL_SHUTDOWN",
    "target": "",
    "value": ""
}


User:
"battery saver on kar"

Return:
{
    "intent": "ENERGY_SAVER_ON",
    "target": "",
    "value": ""
}


User:
"energy saver off kar"

Return:
{
    "intent": "ENERGY_SAVER_OFF",
    "target": "",
    "value": ""
}


IMPORTANT ACCESSIBILITY RULE:
The Windows Quick Settings "Accessibility" tile opens a submenu; it is
NOT one global on/off switch.

- "open accessibility", "show accessibility", or
  "turn on accessibility" -> ACCESSIBILITY_PANEL
- "turn off accessibility" or "disable accessibility" -> UNKNOWN
  because the user must specify a feature such as Narrator, Magnifier,
  or Live captions. Never map "turn off accessibility" to
  ACCESSIBILITY_PANEL.


============================================================
6. NORMAL CONVERSATION
============================================================

If the user is asking a normal question,
requesting an explanation, chatting, studying,
asking mathematics, programming knowledge,
or anything that does NOT require controlling
the laptop:

Return UNKNOWN.

Examples:

User:
"what is Python"

Return:
{
    "intent": "UNKNOWN",
    "target": "",
    "value": ""
}


User:
"explain artificial intelligence"

Return:
{
    "intent": "UNKNOWN",
    "target": "",
    "value": ""
}


User:
"calculator kya hota hai"

Return:
{
    "intent": "UNKNOWN",
    "target": "",
    "value": ""
}


============================================================
FINAL RULE
============================================================

Return ONLY valid JSON.

Never output text before or after the JSON.
"""


# =========================================================
# DEFAULT RESULT
# =========================================================

def _unknown_result():

    return {
        "intent": "UNKNOWN",
        "target": "",
        "value": ""
    }


# =========================================================
# EXTRACT JSON SAFELY
# =========================================================

def _extract_json(text):

    if not text:

        return None


    text = str(
        text
    ).strip()


    text = text.replace(
        "```json",
        ""
    )


    text = text.replace(
        "```JSON",
        ""
    )


    text = text.replace(
        "```",
        ""
    )


    text = text.strip()


    try:

        return json.loads(
            text
        )


    except Exception:

        pass


    # -----------------------------------------------------
    # Safety fallback:
    # extract first {...} block if model added extra text.
    # -----------------------------------------------------

    match = re.search(
        r"\{.*\}",
        text,
        flags=re.DOTALL
    )


    if not match:

        return None


    try:

        return json.loads(
            match.group(0)
        )


    except Exception:

        return None


# =========================================================
# VALIDATE ROUTER RESULT
# =========================================================

def _validate_result(data):

    if not isinstance(
        data,
        dict
    ):

        return _unknown_result()


    intent = str(
        data.get(
            "intent",
            "UNKNOWN"
        )
    ).strip().upper()


    if intent not in ALLOWED_INTENTS:

        logger.warning(
            "Router returned unsupported intent: %s",
            intent
        )

        return _unknown_result()


    target = str(
        data.get(
            "target",
            ""
        )
        or ""
    ).strip()


    value = str(
        data.get(
            "value",
            ""
        )
        or ""
    ).strip()


    # -----------------------------------------------------
    # Intents requiring a target
    # -----------------------------------------------------

    target_required = {

        "OPEN_TARGET",
        "OPEN_APP",
        "CLOSE_APP",
        "CONTENT_SEARCH",
        "TARGET_RESOLVE",

        "OPEN_FOLDER",
        "OPEN_FILE",
        "FILE_SEARCH",
        "FILE_CREATE_FOLDER",
        "FILE_CREATE_FILE",
        "FILE_RENAME",
        "FILE_COPY",
        "FILE_MOVE",
        "FILE_DELETE",
        "WINDOW_FOCUS",

        "OPEN_WEBSITE",
        "CLOSE_WEBSITE",

        "WEB_SEARCH",
        "YOUTUBE_SEARCH"
    }


    if (
        intent in target_required
        and not target
    ):

        logger.warning(
            "Router intent %s had no target",
            intent
        )

        return _unknown_result()


    return {
        "intent": intent,
        "target": target,
        "value": value
    }


# =========================================================
# UNDERSTAND COMMAND
# =========================================================

def understand_command(user_command):

    if not user_command:

        return _unknown_result()


    user_command = redact_sensitive_text(str(
        user_command
    ).strip())

    prefixes = [
        re.escape(str(prefix).strip())
        for prefix in get_wake_prefixes()
        if str(prefix).strip()
    ]
    optional_prefix = rf"(?:(?:{'|'.join(prefixes)})\s+)?" if prefixes else ""
    user_command = re.sub(
        rf"^{optional_prefix}{re.escape(get_assistant_name().strip())}\b[\s,;:!.-]*",
        "",
        user_command,
        flags=re.IGNORECASE,
    ).strip()


    if not user_command:

        return _unknown_result()


    try:

        response = chat(

            model=MODEL,

            messages=[
                {
                    "role": "system",
                    "content": SYSTEM_PROMPT
                },
                {
                    "role": "user",
                    "content": user_command
                }
            ],

            # Router classification does not need
            # Qwen reasoning tokens.
            think=False,

            # Keep Qwen loaded for faster subsequent use.
            keep_alive="10m",

            options={
                "temperature": 0.0,
                "num_predict": 100
            }
        )


        text = response[
            "message"
        ][
            "content"
        ].strip()


        data = _extract_json(
            text
        )


        validated = _validate_result(
            data
        )


        logger.info(
            (
                "AI Router | command='%s' | "
                "intent=%s | target='%s'"
            ),
            user_command,
            validated["intent"],
            validated["target"]
        )


        return validated


    except Exception as error:

        logger.exception(
            "AI Router failed: %s",
            error
        )


        return _unknown_result()

def _inject_live_os_state(prompt_text: str) -> str:
    try:
        from .agent.context_builder import build_live_os_context, format_context_for_prompt
        ctx = format_context_for_prompt(build_live_os_context())
        return redact_sensitive_text(f"[LIVE OS STATE: {ctx}]\n\nUser: {prompt_text}")
    except Exception:
        return prompt_text


def ask_groq_fast(prompt: str) -> str:
    try:
        from .llm_client import fast_chat
        res = fast_chat(messages=[{"role": "user", "content": redact_sensitive_text(prompt)}],
                        options={"temperature": 0.1, "num_predict": 300})
        text = (res.get("message") or {}).get("content", "") if isinstance(res, dict) else str(res or "")
        if text.strip():
            return text.strip()
    except Exception:
        pass
    return ""

