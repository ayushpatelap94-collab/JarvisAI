import json
import os
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
import psutil

try:
    from .hud_bridge import PROJECT_ROOT, RUNTIME_FILE, AUTH_FILE, FACE_FRAME_FILE, record_action
except ImportError:
    SRC_DIR = Path(__file__).parent
    PROJECT_ROOT = SRC_DIR.parent
    RUNTIME_FILE = PROJECT_ROOT / ".jarvis_runtime.json"
    AUTH_FILE = PROJECT_ROOT / ".jarvis_auth.json"
    FACE_FRAME_FILE = PROJECT_ROOT / ".jarvis_face_frame.png"
    def record_action(*args, **kwargs): pass

try:
    from .direct_radio_control import (
        get_wifi_state as _get_wifi,
        set_wifi_state as _set_wifi,
        get_bluetooth_state as _get_bt,
        set_bluetooth_state as _set_bt,
    )
except Exception:
    _get_wifi = _set_wifi = _get_bt = _set_bt = None


class JarvisCapsule:
    def __init__(self, preview=False):
        self.preview = bool(preview)
        self.dash_proc = None
        self.root = tk.Tk()
        self.root.title("Jarvis Capsule HUD")

        self.w, self.h_collapsed, self.h_expanded = 680, 42, 112
        self.expanded = False
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.92)
        self.root.bind("<Control-Shift-Q>", lambda _e: self.close_all())

        sw = self.root.winfo_screenwidth()
        self.pos_x = int((sw - self.w) / 2)
        self.pos_y = 12
        self.root.geometry(f"{self.w}x{self.h_collapsed}+{self.pos_x}+{self.pos_y}")

        self.bg_col = "#090A0F"
        self.border_col = "#00E5FF"
        self.text_col = "#FFFFFF"
        self.root.configure(bg=self.border_col)

        self.main_wrap = tk.Frame(self.root, bg=self.bg_col)
        self.main_wrap.pack(fill="both", expand=True, padx=1, pady=1)

        # Top Capsule Bar
        self.top_bar = tk.Frame(self.main_wrap, bg=self.bg_col, height=40)
        self.top_bar.pack(fill="x", side="top")

        self.lbl_status = tk.Label(self.top_bar, text="? READY", bg=self.bg_col, fg=self.border_col, font=("Consolas", 10, "bold"))
        self.lbl_status.pack(side="left", padx=(12, 8), pady=8)

        self.lbl_text = tk.Label(self.top_bar, text="Jarvis Online", bg=self.bg_col, fg=self.text_col, font=("Consolas", 10), anchor="w")
        self.lbl_text.pack(side="left", fill="x", expand=True, padx=4)

        self.btn_expand = tk.Label(self.top_bar, text="?", bg=self.bg_col, fg=self.border_col, font=("Consolas", 9, "bold"), cursor="hand2")
        self.btn_expand.pack(side="right", padx=(4, 10))
        self.btn_expand.bind("<Button-1>", lambda e: self.toggle_drawer())

        self.btn_dash = tk.Label(
            self.top_bar,
            text="DASH",
            bg="#102533",
            fg=self.border_col,
            font=("Consolas", 8, "bold"),
            padx=6,
            pady=2,
            cursor="hand2",
        )
        self.btn_dash.pack(side="right", padx=(4, 6))
        self.btn_dash.bind("<Button-1>", lambda e: self.open_dashboard(fullscreen=False))

        self.lbl_bat = tk.Label(self.top_bar, text="?? --%", bg=self.bg_col, fg=self.border_col, font=("Consolas", 10))
        self.lbl_bat.pack(side="right", padx=6)

        # Expandable Quick Drawer (Wi-Fi/BT + Full Dashboard modes)
        self.drawer = tk.Frame(self.main_wrap, bg="#0D131A")
        self.lbl_meta = tk.Label(self.drawer, text="STT: Online | State: READY", bg="#0D131A", fg="#76a5b3", font=("Consolas", 9))
        self.lbl_meta.pack(anchor="w", padx=14, pady=(6, 4))

        btn_row = tk.Frame(self.drawer, bg="#0D131A")
        btn_row.pack(fill="x", padx=14, pady=4)
        btn_cfg = dict(bg="#122636", fg="#00E5FF", activebackground="#1b3a52", activeforeground="#FFFFFF", relief="flat", font=("Consolas", 9), padx=8, pady=2, cursor="hand2")
        tk.Button(btn_row, text="Toggle Wi-Fi", command=self._toggle_wifi, **btn_cfg).pack(side="left", padx=(0, 8))
        tk.Button(btn_row, text="Toggle Bluetooth", command=self._toggle_bt, **btn_cfg).pack(side="left", padx=(0, 8))
        tk.Button(btn_row, text="Large HUD", command=lambda: self.open_dashboard(fullscreen=False), **btn_cfg).pack(side="left", padx=(0, 8))
        tk.Button(btn_row, text="Fullscreen HUD", command=lambda: self.open_dashboard(fullscreen=True), **btn_cfg).pack(side="left", padx=(0, 8))
        tk.Button(btn_row, text="Close", bg="#26131a", fg="#ff657a", activebackground="#3d1c28", activeforeground="#FFFFFF", relief="flat", font=("Consolas", 9), padx=8, pady=2, cursor="hand2", command=self.close_all).pack(side="right")

        for w in (self.top_bar, self.lbl_status, self.lbl_text, self.lbl_bat):
            w.bind("<Button-1>", self.start_drag)
            w.bind("<B1-Motion>", self.do_drag)
            w.bind("<Double-Button-1>", lambda e: self.toggle_drawer())

        self.update_ui()

    def toggle_drawer(self):
        self.expanded = not self.expanded
        h = self.h_expanded if self.expanded else self.h_collapsed
        if self.expanded:
            self.drawer.pack(fill="both", expand=True, padx=2, pady=(0, 2))
            self.btn_expand.config(text="?")
        else:
            self.drawer.pack_forget()
            self.btn_expand.config(text="?")
        self.root.geometry(f"{self.w}x{h}+{self.root.winfo_x()}+{self.root.winfo_y()}")

    def open_dashboard(self, fullscreen=False):
        if self.dash_proc is not None and self.dash_proc.poll() is None:
            return
        cmd = [
            sys.executable,
            "-m",
            "src.hud_dashboard",
            "--dashboard",
            "--fullscreen" if fullscreen else "--windowed",
        ]
        if self.preview:
            cmd.append("--preview")
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            self.dash_proc = subprocess.Popen(
                cmd,
                cwd=str(PROJECT_ROOT),
                env=os.environ.copy(),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            if self.expanded:
                self.toggle_drawer()
            self.root.withdraw()
        except Exception:
            self.dash_proc = None

    def _stop_dashboard(self):
        if self.dash_proc is not None and self.dash_proc.poll() is None:
            try:
                self.dash_proc.terminate()
            except Exception:
                pass
        self.dash_proc = None

    def close_all(self):
        self._stop_dashboard()
        try:
            self.root.destroy()
        except Exception:
            pass

    def _toggle_radio(self, getter, setter):
        if not (getter and setter):
            return
        def _work():
            try:
                cur = getter()
                if isinstance(cur, dict) and cur.get("ok"):
                    setter(not bool(cur.get("state")))
            except Exception:
                pass
        threading.Thread(target=_work, daemon=True).start()

    def _toggle_wifi(self):
        self._toggle_radio(_get_wifi, _set_wifi)

    def _toggle_bt(self):
        self._toggle_radio(_get_bt, _set_bt)

    def start_drag(self, e):
        self.x = e.x_root - self.root.winfo_x()
        self.y = e.y_root - self.root.winfo_y()

    def do_drag(self, e):
        self.root.geometry(f"+{e.x_root - self.x}+{e.y_root - self.y}")

    def update_ui(self):
        try:
            if self.dash_proc is not None:
                rc = self.dash_proc.poll()
                if rc is not None:
                    self.dash_proc = None
                    if rc == 42:
                        self.root.destroy()
                        return
                    self.root.deiconify()
                    self.root.attributes("-topmost", True)
                    self.root.lift()

            if RUNTIME_FILE.exists():
                data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
                state = str(data.get("core_state", "")).upper()
                stt_mode = str(data.get("stt_mode", ""))

                if not self.preview and (state == "OFFLINE" or str(data.get("mode", "")).upper() == "SHUTDOWN"):
                    self.close_all()
                    return

                if state == "LISTENING":
                    self.lbl_status.config(text="?? LISTEN", fg="#00FF00")
                elif state in ("THINKING", "PROCESSING"):
                    self.lbl_status.config(text="?? THINK", fg="#9D00FF")
                elif state == "SPEAKING":
                    self.lbl_status.config(text="?? SPEAK", fg="#00E5FF")
                elif "OFFLINE" in stt_mode.upper():
                    self.lbl_status.config(text="?? OFFLINE", fg="#FF9900")
                else:
                    self.lbl_status.config(text="? READY", fg="#00E5FF")

                acts = data.get("recent_actions") or []
                first_act = acts[0].get("text", "") if (acts and isinstance(acts[0], dict)) else ""
                act = first_act or data.get("message", "") or "Ready for command"
                clean_act = str(act).replace("\n", " ").strip()
                if len(clean_act) > 64:
                    clean_act = clean_act[:61] + "..."
                self.lbl_text.config(text=clean_act)
                self.lbl_meta.config(text=f"STT: {stt_mode or 'Online'} | State: {state or 'IDLE'}")

            bat = psutil.sensors_battery()
            if bat:
                plug = "?" if bat.power_plugged else "??"
                self.lbl_bat.config(text=f"{plug} {bat.percent}%")
        except Exception:
            pass

        self.root.after(200, self.update_ui)


if __name__ == "__main__":
    try:
        app = JarvisCapsule(preview="--preview" in sys.argv[1:])
        app.root.mainloop()
    except KeyboardInterrupt:
        pass
