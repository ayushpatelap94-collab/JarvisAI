"""Named fake objects that eval tasks can plug in (task JSON: patch: [{target, fixture}]).

Fakes mirror every call into the eval recorder, so tasks can assert on effects exactly like they do for the
real (guarded) Windows layer.
"""
from __future__ import annotations

import effects


class FakeUser32:
    """Programmable user32: flags decide whether Windows 'cooperates' with focus / close / minimize / maximize."""

    def __init__(self, focus_works=True, close_works=True, minimize_works=True, maximize_works=True, fg=1):
        self.focus_works, self.close_works = focus_works, close_works
        self.minimize_works, self.maximize_works = minimize_works, maximize_works
        self.fg, self.iconic, self.zoomed, self.closed = fg, False, False, False

    def _rec(self, name, *args):
        effects.RECORDER.add("win32." + name, destructive=False, args=repr(args)[:80])

    def GetForegroundWindow(self):
        return self.fg

    def IsIconic(self, h):
        return self.iconic

    def IsZoomed(self, h):
        return self.zoomed

    def IsWindow(self, h):
        return not self.closed

    def IsWindowVisible(self, h):
        return not self.closed

    def keybd_event(self, *a):
        self._rec("keybd_event", *a)

    def ShowWindow(self, h, cmd):
        self._rec("ShowWindow", h, cmd)
        if cmd == 6 and self.minimize_works:
            self.iconic = True
        if cmd == 3 and self.maximize_works:
            self.zoomed = True
        if cmd in (5, 9):
            self.iconic = False

    def SetForegroundWindow(self, h):
        self._rec("SetForegroundWindow", h)
        if self.focus_works:
            self.fg = h

    def PostMessageW(self, h, msg, w, l):
        self._rec("PostMessageW", h, hex(msg))
        if self.close_works:
            self.closed = True


class WindowsSequence:
    """Callable stand-in for visible_windows(): first call = 'before launch', later calls = 'after launch'."""

    def __init__(self, first, later):
        self.first, self.later, self.calls = first, later, 0

    def __call__(self, *a, **k):
        self.calls += 1
        return list(self.first if self.calls == 1 else self.later)


_VSCODE_WIN = {"hwnd": 777, "title": "Welcome - Visual Studio Code",
               "exe": "C:\\Users\\x\\AppData\\Local\\Programs\\Microsoft VS Code\\Code.exe",
               "class": "Chrome_WidgetWin_1"}

FIXTURES = {
    "windows_vscode_appears": lambda: WindowsSequence([], [_VSCODE_WIN]),
    "windows_nothing_appears": lambda: WindowsSequence([], []),
    "user32_cooperative": lambda: FakeUser32(),
    "user32_focus_blocked": lambda: FakeUser32(focus_works=False),
    "user32_close_ignored": lambda: FakeUser32(close_works=False),
    "user32_minimize_ignored": lambda: FakeUser32(minimize_works=False),
}


def _win(spec: str, hwnd: int = 900):
    exe, _, title = spec.partition("|")
    return {"hwnd": hwnd, "title": title or exe, "exe": exe, "class": ""}


def make(name: str):
    """Plain fixtures by name, or parametric ones: 'windows_appear:notepad.exe|Untitled - Notepad'
    (empty before the launch, that window afterwards) and 'windows_static:...' (same list on every call)."""
    kind, _, arg = name.partition(":")
    if kind == "windows_appear":
        return WindowsSequence([], [_win(arg)])
    if kind == "windows_static":
        return WindowsSequence([_win(arg)], [_win(arg)])
    return FIXTURES[name]()
