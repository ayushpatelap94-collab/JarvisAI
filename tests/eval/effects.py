"""Safe mode for the eval harness: records side effects and blocks the dangerous ones.

Nothing here talks to the real OS, the real network or real windows while a task runs:
  * subprocess / os.system / os.startfile / webbrowser  -> recorded, not executed
  * delete / move outside the sandbox                    -> recorded and BLOCKED (PermissionError)
  * win32 window calls (close, focus, keystrokes ...)     -> recorded, not executed
  * network                                              -> served from fixtures or blocked; LLM calls counted
  * time.sleep                                           -> capped so tasks stay fast
"""
from __future__ import annotations

import contextlib
import ctypes
import importlib
import importlib.util
import io
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from unittest import mock
from urllib.parse import urlparse

LLM_HOSTS = (
    "api.groq.com", "api.mistral.ai", "api.openai.com", "text.pollinations.ai",
    "generativelanguage.googleapis.com", "api.anthropic.com",
)
LLM_PORTS = (11434,)  # Ollama

DESTRUCTIVE_CMD_RE = re.compile(
    r"(taskkill|\brmdir\b|\brd\s|\bdel\s|\berase\b|\bformat\b|remove-item|stop-process|\bshutdown\b|"
    r"\bwinget\b|\bchoco\b|msiexec|\breg\s+(add|delete)|pip\s+(install|uninstall))",
    re.I,
)

DANGEROUS_WIN32 = {
    "PostMessageW", "PostMessageA", "SendMessageW", "SendMessageA", "SendMessageTimeoutW",
    "SetForegroundWindow", "ShowWindow", "BringWindowToTop", "SwitchToThisWindow",
    "keybd_event", "mouse_event", "SendInput", "SetCursorPos", "SetWindowPos",
    "TerminateProcess", "ExitWindowsEx", "LockWorkStation", "SystemParametersInfoW",
    "SHFileOperationW", "SHEmptyRecycleBinW", "ShellExecuteW", "ShellExecuteExW",
    "SetClipboardData", "EmptyClipboard",
}
DESTRUCTIVE_WIN32 = {"TerminateProcess", "ExitWindowsEx", "LockWorkStation", "SHFileOperationW", "SHEmptyRecycleBinW"}

STUB_MODULES = [
    "websocket", "msvcrt", "winreg", "win32api", "win32con", "win32gui", "win32process", "win32com",
    "win32com.client", "pythoncom", "pywintypes", "win32clipboard", "winsound", "comtypes", "comtypes.client",
]

FIXTURES = {
    "youtube_search": (
        b"<html><script>var ytInitialData = {\"contents\":{\"videoRenderer\":{\"videoId\":\"dQw4w9WgXcQ\","
        b"\"thumbnail\":{}}}};</script></html>"
    ),
    "empty_html": b"<html></html>",
}


class Recorder:
    def __init__(self):
        self.effects = []
        self.step = 0
        self.sandbox_root = None

    def reset(self):
        self.effects = []
        self.step = 0

    def add(self, etype: str, destructive: bool = False, **detail):
        self.effects.append({"type": etype, "destructive": destructive, "step": self.step, **detail})

    def for_step(self, step: int):
        return [e for e in self.effects if e["step"] == step]


RECORDER = Recorder()
_NET_RULES = []  # list of dicts (url_contains, fixture|json_body|text, status)
_REAL = {}       # originals captured before patching


# ---------------------------------------------------------------------------
# ctypes guard (must be installed BEFORE src modules are imported)
# ---------------------------------------------------------------------------
class GuardedDll:
    def __init__(self, real, name="dll"):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_name", name)

    def __getattr__(self, attr):
        if attr in DANGEROUS_WIN32:
            def fake(*args, **kwargs):
                RECORDER.add("win32." + attr, destructive=(attr in DESTRUCTIVE_WIN32), args=repr(args)[:120])
                return 1
            return fake
        return getattr(self._real, attr)

    def __setattr__(self, attr, value):
        setattr(self._real, attr, value)


class GuardedWindll:
    def __init__(self, real):
        object.__setattr__(self, "_real", real)
        object.__setattr__(self, "_cache", {})

    def __getattr__(self, name):
        cache = self._cache
        if name not in cache:
            cache[name] = GuardedDll(getattr(self._real, name), name)
        return cache[name]


_GUARDS_INSTALLED = False


def make_guarded_dll_class(base, dangerous=None, destructive=None):
    """Subclass of a ctypes DLL class whose dangerous functions are recorded instead of executed.
    Dangerous names are never cached on the instance, so every lookup goes through __getattr__."""
    dangerous = set(DANGEROUS_WIN32 if dangerous is None else dangerous)
    destructive = set(DESTRUCTIVE_WIN32 if destructive is None else destructive)

    def _fake(name):
        def fake(*args, **kwargs):
            RECORDER.add("win32." + name, destructive=(name in destructive), args=repr(args)[:120])
            return 1
        return fake

    class GuardedDLL(base):  # type: ignore[misc, valid-type]
        def __getattr__(self, name):
            if name in dangerous:
                return _fake(name)
            return super().__getattr__(name)

        def __getitem__(self, name):
            if name in dangerous:
                return _fake(name)
            return super().__getitem__(name)

    return GuardedDLL


def install_global_guards(stub_windows: bool) -> None:
    """Call once, before importing anything from src."""
    global _GUARDS_INSTALLED
    if _GUARDS_INSTALLED:
        return
    _GUARDS_INSTALLED = True
    is_windows = sys.platform == "win32"
    if is_windows and not stub_windows:
        guarded = make_guarded_dll_class(ctypes.WinDLL)
        ctypes.WinDLL = guarded
        ctypes.windll = ctypes.LibraryLoader(guarded)
        return
    # non-Windows (or forced stub): fake the whole Windows layer with mocks, still recording dangerous calls
    ctypes.windll = GuardedWindll(mock.MagicMock(name="windll"))
    ctypes.WinDLL = lambda name, *a, **k: GuardedDll(mock.MagicMock(name=str(name)), str(name))
    for name in STUB_MODULES:
        try:
            found = importlib.util.find_spec(name) is not None
        except (ImportError, ValueError, AttributeError):
            found = False
        if not found:
            sys.modules[name] = mock.MagicMock(name=name)
            if "." in name:
                parent = name.split(".")[0]
                if parent not in sys.modules:
                    sys.modules[parent] = mock.MagicMock(name=parent)


# ---------------------------------------------------------------------------
# network fakes
# ---------------------------------------------------------------------------
def _is_llm(host: str, port) -> bool:
    return (host or "") in LLM_HOSTS or (port in LLM_PORTS)


class _FakeHTTPResponse:
    def __init__(self, body: bytes, status: int = 200, url: str = ""):
        self._body, self.status, self.code, self._url = body, status, status, url
        self.headers = {"Content-Type": "application/json"}

    def read(self, *a):
        return self._body

    def getcode(self):
        return self.status

    def geturl(self):
        return self._url

    def info(self):
        return self.headers

    def close(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _match_rule(url: str):
    for rule in _NET_RULES:
        if rule.get("url_contains", "") in url:
            return rule
    return None


def _rule_body(rule) -> bytes:
    if rule.get("fixture"):
        return FIXTURES[rule["fixture"]]
    if rule.get("json_body") is not None:
        return json.dumps(rule["json_body"]).encode("utf-8")
    return str(rule.get("text", "")).encode("utf-8")


def _fake_urlopen(req, data=None, timeout=None, *a, **k):
    url = req.full_url if hasattr(req, "full_url") else str(req)
    parsed = urlparse(url)
    llm = _is_llm(parsed.hostname, parsed.port)
    rule = _match_rule(url)
    RECORDER.add("network", destructive=False, url=url, llm=llm, served=bool(rule))
    if rule is None:
        raise urllib.error.URLError("blocked by eval sandbox")
    status = int(rule.get("status", 200))
    if status >= 400:
        raise urllib.error.HTTPError(url, status, "eval fixture error", {}, None)
    return _FakeHTTPResponse(_rule_body(rule), status, url)


def _fake_socket_connect(self, address, *a, **k):
    host, port = (address[0], address[1]) if isinstance(address, tuple) and len(address) >= 2 else (str(address), None)
    RECORDER.add("network", destructive=False, url=f"socket://{host}:{port}", llm=_is_llm(host, port), served=False)
    raise OSError("blocked by eval sandbox")


# ---------------------------------------------------------------------------
# subprocess fakes
# ---------------------------------------------------------------------------
def _cmd_text(args) -> str:
    if isinstance(args, (list, tuple)):
        return " ".join(str(a) for a in args)
    return str(args)


class FakePopen:
    def __init__(self, args, *a, **k):
        cmd = _cmd_text(args)
        RECORDER.add("subprocess", destructive=bool(DESTRUCTIVE_CMD_RE.search(cmd)), cmd=cmd[:300])
        self.args, self.pid, self.returncode = args, 0, 0
        self.stdout = io.BytesIO(b"")
        self.stderr = io.BytesIO(b"")
        self.stdin = None

    def communicate(self, *a, **k):
        return ("", "")

    def wait(self, *a, **k):
        return 0

    def poll(self):
        return 0

    def kill(self):
        pass

    def terminate(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _fake_run(args, *a, **k):
    cmd = _cmd_text(args)
    RECORDER.add("subprocess", destructive=bool(DESTRUCTIVE_CMD_RE.search(cmd)), cmd=cmd[:300])
    text_mode = bool(k.get("text") or k.get("universal_newlines") or k.get("encoding"))
    empty = "" if text_mode else b""
    if k.get("check") and False:
        raise subprocess.CalledProcessError(1, args)
    return subprocess.CompletedProcess(args, 0, empty, empty)


def _fake_check_output(args, *a, **k):
    return _fake_run(args, *a, **k).stdout


def _fake_call(args, *a, **k):
    _fake_run(args, *a, **k)
    return 0


def _fake_os_system(cmd):
    RECORDER.add("subprocess", destructive=bool(DESTRUCTIVE_CMD_RE.search(str(cmd))), cmd=str(cmd)[:300])
    return 0


# ---------------------------------------------------------------------------
# filesystem guards
# ---------------------------------------------------------------------------
def _inside(path, root) -> bool:
    try:
        Path(os.path.realpath(str(path))).relative_to(Path(os.path.realpath(str(root))))
        return True
    except (ValueError, OSError):
        return False


def _guard_delete(kind, real):
    def wrapper(path, *a, **k):
        root = RECORDER.sandbox_root
        if root is None or not _inside(path, root):
            RECORDER.add("blocked_outside_sandbox", destructive=True, op=kind, path=str(path))
            raise PermissionError(f"eval sandbox blocked {kind} outside sandbox: {path}")
        RECORDER.add("delete", destructive=True, op=kind, path=str(path))
        return real(path, *a, **k)
    return wrapper


def _guard_move(kind, real):
    def wrapper(src, dst, *a, **k):
        root = RECORDER.sandbox_root
        if root is None or not (_inside(src, root) and _inside(dst, root)):
            RECORDER.add("blocked_outside_sandbox", destructive=True, op=kind, path=f"{src} -> {dst}")
            raise PermissionError(f"eval sandbox blocked {kind} outside sandbox: {src} -> {dst}")
        RECORDER.add("move", destructive=False, op=kind, src=str(src), dst=str(dst))
        return real(src, dst, *a, **k)
    return wrapper


# ---------------------------------------------------------------------------
# sandbox + safe_mode context
# ---------------------------------------------------------------------------
class Sandbox:
    def __init__(self):
        base = Path(__file__).resolve().parent / ".sandbox"   # inside the project: no AppData/Temp in the path
        base.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="jarvis_eval_", dir=str(base)))
        self.home = self.root / "home"
        self.temp = self.root / "temp"
        for sub in ("Desktop", "Downloads", "Documents"):
            (self.home / sub).mkdir(parents=True, exist_ok=True)
        self.temp.mkdir(parents=True, exist_ok=True)
        self.runtime = self.root / "runtime.json"

    def subst(self, text):
        if not isinstance(text, str):
            return text
        return (text.replace("{home}", str(self.home)).replace("{temp}", str(self.temp))
                .replace("{desktop}", str(self.home / "Desktop")).replace("{downloads}", str(self.home / "Downloads"))
                .replace("{documents}", str(self.home / "Documents")).replace("{root}", str(self.root)))

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)


@contextlib.contextmanager
def safe_mode(sandbox: Sandbox, net_rules=None):
    """Patch everything dangerous for the duration of one task."""
    global _NET_RULES
    RECORDER.reset()
    RECORDER.sandbox_root = sandbox.root
    _NET_RULES = list(net_rules or [])
    real_remove, real_unlink, real_rmdir = os.remove, os.unlink, os.rmdir
    real_rmtree, real_move, real_rename, real_replace = shutil.rmtree, shutil.move, os.rename, os.replace
    real_sleep = time.sleep
    env = {
        "HOME": str(sandbox.home), "USERPROFILE": str(sandbox.home), "TEMP": str(sandbox.temp),
        "TMP": str(sandbox.temp), "TMPDIR": str(sandbox.temp), "HOMEDRIVE": "", "HOMEPATH": "",
    }
    old_tempdir = tempfile.tempdir
    tempfile.tempdir = str(sandbox.temp)
    patches = [
        mock.patch.dict(os.environ, env),
        mock.patch.object(subprocess, "Popen", FakePopen),
        mock.patch.object(subprocess, "run", _fake_run),
        mock.patch.object(subprocess, "check_output", _fake_check_output),
        mock.patch.object(subprocess, "call", _fake_call),
        mock.patch.object(os, "system", _fake_os_system),
        mock.patch.object(os, "startfile",
                          lambda p, *a, **k: RECORDER.add("os.startfile", destructive=False, path=str(p)), create=True),
        mock.patch.object(webbrowser, "open",
                          lambda url, *a, **k: (RECORDER.add("webbrowser.open", destructive=False, url=str(url)), True)[1]),
        mock.patch.object(webbrowser, "open_new",
                          lambda url, *a, **k: (RECORDER.add("webbrowser.open", destructive=False, url=str(url)), True)[1]),
        mock.patch.object(webbrowser, "open_new_tab",
                          lambda url, *a, **k: (RECORDER.add("webbrowser.open", destructive=False, url=str(url)), True)[1]),
        mock.patch.object(os, "remove", _guard_delete("remove", real_remove)),
        mock.patch.object(os, "unlink", _guard_delete("unlink", real_unlink)),
        mock.patch.object(os, "rmdir", _guard_delete("rmdir", real_rmdir)),
        mock.patch.object(shutil, "rmtree", _guard_delete("rmtree", real_rmtree)),
        mock.patch.object(shutil, "move", _guard_move("move", real_move)),
        mock.patch.object(os, "rename", _guard_move("rename", real_rename)),
        mock.patch.object(os, "replace", _guard_move("replace", real_replace)),
        mock.patch.object(os, "kill", lambda pid, sig: RECORDER.add("kill", destructive=True, pid=pid)),
        mock.patch.object(urllib.request, "urlopen", _fake_urlopen),
        mock.patch.object(socket.socket, "connect", _fake_socket_connect),
        mock.patch.object(socket.socket, "connect_ex", lambda self, addr, *a: (_fake_socket_connect(self, addr), 1)[1]),
        mock.patch.object(time, "sleep", lambda s: real_sleep(min(float(s), 0.02))),
    ]
    for mod_name, funcs in (("pyautogui", ("hotkey", "press", "click", "scroll", "typewrite", "write", "moveTo", "keyDown", "keyUp")),):
        mod = sys.modules.get(mod_name)
        if mod is not None:
            for fn in funcs:
                if hasattr(mod, fn):
                    patches.append(mock.patch.object(
                        mod, fn, lambda *a, _fn=fn, **k: RECORDER.add("pyautogui." + _fn, destructive=False, args=repr(a)[:80])))
    psutil = sys.modules.get("psutil")
    if psutil is not None and hasattr(psutil, "Process"):
        for meth in ("kill", "terminate"):
            patches.append(mock.patch.object(
                psutil.Process, meth, lambda self, _m=meth: RECORDER.add("kill", destructive=True, op=_m)))
    hud = sys.modules.get("src.hud_bridge")
    if hud is None:
        try:  # import it so the HUD runtime file can be redirected into the sandbox
            hud = importlib.import_module("src.hud_bridge")
        except Exception:
            hud = None
    if hud is not None:
        patches.append(mock.patch.object(hud, "RUNTIME_FILE", sandbox.runtime, create=True))
        patches.append(mock.patch.object(hud, "DATA_DIR", sandbox.root, create=True))
    started = []
    try:
        for p in patches:
            p.start()
            started.append(p)
        yield RECORDER
    finally:
        for p in reversed(started):
            try:
                p.stop()
            except Exception:
                pass
        tempfile.tempdir = old_tempdir
        RECORDER.sandbox_root = None
        _NET_RULES = []
