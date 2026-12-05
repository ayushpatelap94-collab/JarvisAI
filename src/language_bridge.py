from __future__ import annotations
import msvcrt
import threading

STOP_SPEAKING_EVENT = threading.Event()
CURRENT_LANG = "hi"

def set_current_lang(lang: str) -> None:
    global CURRENT_LANG
    CURRENT_LANG = "en" if str(lang).lower().startswith("en") else "hi"

def get_current_lang() -> str:
    return CURRENT_LANG

def check_barge_in() -> bool:
    try:
        while msvcrt.kbhit():
            ch = msvcrt.getch()
            if ch in (b"\x1b", b" "):
                STOP_SPEAKING_EVENT.set()
                return True
    except Exception:
        pass
    return STOP_SPEAKING_EVENT.is_set()
