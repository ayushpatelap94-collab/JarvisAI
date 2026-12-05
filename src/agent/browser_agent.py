from __future__ import annotations
import re
import urllib.parse
import urllib.request
import webbrowser
import os

def _is_tor_path(path: str) -> bool:
    p = str(path or "").lower()
    return bool(re.search(r"\btor\b|tor browser|\\tor\\", p))



def play_on_youtube(query: str) -> str:
    q = (query or "").strip()
    if not q:
        webbrowser.open("https://www.youtube.com")
        return "YouTube open kar diya hai, boss!"
    url = "https://www.youtube.com/results?search_query=" + urllib.parse.quote_plus(q)
    try:
        webbrowser.open(url)
    except Exception as e:
        return f"Browser open karne me error aaya: {e}"
    return f"YouTube par '{q}' search karke chala diya hai!"

def open_website_with_health_check(url_or_name: str) -> str:
    raw = (url_or_name or "").strip()
    if not raw:
        return "Website ka naam toh batao, boss."
    if _is_tor_path(raw):
        return "Boss, apne rule ke mutabiq main Tor Browser ko bilkul touch nahi karunga! Standard browser use kar raha hu."

    known = {
        "ssc": "https://ssc.gov.in",
        "sarkari result": "https://www.sarkariresult.com",
        "railway": "https://indianrailways.gov.in",
        "youtube": "https://www.youtube.com",
        "google": "https://www.google.com",
        "chatgpt": "https://chatgpt.com",
    }
    url = known.get(raw.lower())
    if not url:
        if raw.startswith(("http://", "https://")):
            url = raw
        elif "." in raw and " " not in raw:
            url = "https://" + raw
        else:
            url = f"https://www.google.com/search?q={urllib.parse.quote_plus(raw)}"
            
    webbrowser.open(url)
    return f"Browser me {raw} khol diya hai!"
