from __future__ import annotations

import os
import subprocess
import sys
import tkinter as tk
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ICON_PATH = ROOT / "assets" / "jarvis.ico"
LOG_PATH = ROOT / "logs" / "launcher.log"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _get_python_exe() -> str:
    candidate = Path(sys.executable).with_name("python.exe")
    return str(candidate if candidate.exists() else Path(sys.executable))


class JarvisLauncher:
    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.proc: subprocess.Popen | None = None
        self._log_fh = None

        self.root.title("JarvisAI")
        self.root.geometry("340x185")
        self.root.resizable(False, False)
        self.root.configure(bg="#0b1020")
        if ICON_PATH.exists():
            try:
                self.root.iconbitmap(str(ICON_PATH))
            except Exception:
                pass

        # Center window on screen
        self.root.update_idletasks()
        x = (self.root.winfo_screenwidth() - 340) // 2
        y = (self.root.winfo_screenheight() - 185) // 2
        self.root.geometry(f"340x185+{x}+{y}")

        tk.Label(
            root,
            text="JARVIS AI",
            font=("Segoe UI", 16, "bold"),
            fg="#38bdf8",
            bg="#0b1020",
        ).pack(pady=(18, 4))

        self.status_var = tk.StringVar(value="●  Stopped")
        self.status_lbl = tk.Label(
            root,
            textvariable=self.status_var,
            font=("Segoe UI", 10, "bold"),
            fg="#94a3b8",
            bg="#0b1020",
        )
        self.status_lbl.pack(pady=(0, 16))

        btn_frame = tk.Frame(root, bg="#0b1020")
        btn_frame.pack(pady=4)

        self.start_btn = tk.Button(
            btn_frame,
            text="Start",
            width=12,
            font=("Segoe UI", 10, "bold"),
            bg="#0ea5e9",
            fg="#ffffff",
            activebackground="#0284c7",
            activeforeground="#ffffff",
            relief="flat",
            cursor="hand2",
            pady=7,
            command=self.start_jarvis,
        )
        self.start_btn.pack(side="left", padx=8)

        self.stop_btn = tk.Button(
            btn_frame,
            text="Stop",
            width=12,
            font=("Segoe UI", 10, "bold"),
            bg="#334155",
            fg="#94a3b8",
            activebackground="#dc2626",
            activeforeground="#ffffff",
            relief="flat",
            cursor="hand2",
            pady=7,
            state="disabled",
            command=self.stop_jarvis,
        )
        self.stop_btn.pack(side="left", padx=8)

        self.info_var = tk.StringVar(value="Ready")
        tk.Label(
            root,
            textvariable=self.info_var,
            font=("Segoe UI", 8),
            fg="#64748b",
            bg="#0b1020",
        ).pack(pady=(12, 0))

        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self._poll_process()

    def _close_log(self) -> None:
        if self._log_fh:
            try:
                self._log_fh.close()
            except Exception:
                pass
            self._log_fh = None

    def _set_running_ui(self, running: bool, note: str = "") -> None:
        if running and self.proc is not None:
            self.status_var.set(f"●  Running  (PID {self.proc.pid})")
            self.status_lbl.configure(fg="#22c55e")
            self.start_btn.configure(state="disabled", bg="#1e293b", fg="#64748b")
            self.stop_btn.configure(state="normal", bg="#ef4444", fg="#ffffff")
            self.info_var.set(note or "Jarvis active — logs/launcher.log")
        else:
            self.status_var.set("●  Stopped")
            self.status_lbl.configure(fg="#94a3b8")
            self.start_btn.configure(state="normal", bg="#0ea5e9", fg="#ffffff")
            self.stop_btn.configure(state="disabled", bg="#334155", fg="#94a3b8")
            self.info_var.set(note or "Ready")

    def start_jarvis(self) -> None:
        if self.proc is not None and self.proc.poll() is None:
            return
        try:
            LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
            self._close_log()
            self._log_fh = open(LOG_PATH, "w", encoding="utf-8", errors="replace")

            env = os.environ.copy()
            env["PYTHONIOENCODING"] = "utf-8"
            env["PYTHONUNBUFFERED"] = "1"

            self.proc = subprocess.Popen(
                [_get_python_exe(), "-m", "src.main"],
                cwd=str(ROOT),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=self._log_fh,
                stderr=subprocess.STDOUT,
                creationflags=CREATE_NO_WINDOW,
            )
            self._set_running_ui(True)
        except Exception as exc:
            self._close_log()
            self.proc = None
            self._set_running_ui(False, f"Start failed: {exc}")

    def stop_jarvis(self) -> None:
        if self.proc is None:
            self._set_running_ui(False)
            return
        pid = self.proc.pid
        if self.proc.poll() is None:
            try:
                subprocess.run(
                    ["taskkill", "/F", "/T", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=CREATE_NO_WINDOW,
                    timeout=5,
                )
            except Exception:
                try:
                    self.proc.kill()
                except Exception:
                    pass
        self.proc = None
        self._close_log()
        self._set_running_ui(False, "Stopped")

    def _poll_process(self) -> None:
        if self.proc is not None:
            code = self.proc.poll()
            if code is not None:
                self.proc = None
                self._close_log()
                msg = "Exited normally" if code == 0 else f"Stopped (exit {code}) — check logs/launcher.log"
                self._set_running_ui(False, msg)
        self.root.after(500, self._poll_process)

    def on_close(self) -> None:
        self.stop_jarvis()
        self.root.destroy()


def main() -> None:
    root = tk.Tk()
    JarvisLauncher(root)
    root.mainloop()


if __name__ == "__main__":
    main()
