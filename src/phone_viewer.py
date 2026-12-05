"""Tiny live viewer for user-authorized Android screen/camera frames."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path

from .phone_bridge import CAMERA_DIR, SCREEN_DIR


def _safe_device_id(value: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in str(value))[:80] or "phone"


class Viewer:
    def __init__(self, root: tk.Tk, path: Path, title: str):
        self.root = root
        self.path = path
        self.last_mtime = None
        self.photo = None
        self.label = tk.Label(root, text="Waiting for frames…", bg="#071014", fg="#8ef4ff", font=("Consolas", 14))
        self.label.pack(fill="both", expand=True)
        root.title(title)
        root.configure(bg="#071014")
        root.geometry("720x720")
        self._poll()

    def _poll(self):
        try:
            if self.path.exists():
                mtime = self.path.stat().st_mtime_ns
                if mtime != self.last_mtime:
                    self.last_mtime = mtime
                    self.photo = tk.PhotoImage(file=str(self.path))
                    # Keep original pixels; fit by letting the window be resized manually.
                    self.label.configure(image=self.photo, text="")
        except Exception as exc:
            self.label.configure(image="", text=f"Viewer error: {exc}")
        self.root.after(350, self._poll)


def open_phone_viewer(kind: str = "screen", device_id: str = "", name: str = "Phone") -> str:
    """Open a viewer for an already-authorized phone screen or camera stream."""
    viewer_kind = str(kind or "screen").strip().lower()
    safe_id = _safe_device_id(device_id)
    if viewer_kind not in {"screen", "camera"}:
        return "Viewer kind must be 'screen' or 'camera'."
    if not str(device_id or "").strip():
        return "Provide the paired phone's device ID to open its viewer."
    try:
        subprocess.Popen(
            [sys.executable, "-m", __name__, "--kind", viewer_kind,
             "--device-id", safe_id, "--name", str(name or "Phone")],
            close_fds=True,
        )
        return f"Opened the {viewer_kind} viewer for {name or 'Phone'}."
    except Exception as exc:
        return f"Could not open the phone viewer: {exc}"


JARVIS_TOOL_MODULE = True
JARVIS_TOOLS = {"open_phone_viewer": open_phone_viewer}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--kind", choices=["screen", "camera"], required=True)
    parser.add_argument("--device-id", required=True)
    parser.add_argument("--name", default="Phone")
    args = parser.parse_args()
    folder = SCREEN_DIR if args.kind == "screen" else CAMERA_DIR
    path = folder / f"{_safe_device_id(args.device_id)}.png"
    root = tk.Tk()
    Viewer(root, path, f"Jarvis {args.name} {args.kind.title()}")
    root.mainloop()


if __name__ == "__main__":
    main()
