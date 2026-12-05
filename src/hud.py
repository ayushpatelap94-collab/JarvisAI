import json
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
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Jarvis Capsule HUD")

        self.w, self.h_collapsed, self.h_expanded = 660, 42, 130
        self.expanded = False
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.attributes("-alpha", 0.92)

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

        self.lbl_status = tk.Label(self.top_bar, text="⚡ READY", bg=self.bg_col, fg=self.border_col, font=("Consolas", 10, "bold"))
        self.lbl_status.pack(side="left", padx=(12, 8), pady=8)

        self.lbl_text = tk.Label(self.top_bar, text="Jarvis Online", bg=self.bg_col, fg=self.text_col, font=("Consolas", 10), anchor="w")
        self.lbl_text.pack(side="left", fill="x", expand=True, padx=4)

        self.btn_expand = tk.Label(self.top_bar, text="▼", bg=self.bg_col, fg=self.border_col, font=("Consolas", 9, "bold"), cursor="hand2")
        self.btn_expand.pack(side="right", padx=(4, 10))
        self.btn_expand.bind("<Button-1>", lambda e: self.toggle_drawer())

        self.lbl_bat = tk.Label(self.top_bar, text="🔋 --%", bg=self.bg_col, fg=self.border_col, font=("Consolas", 10))
        self.lbl_bat.pack(side="right", padx=8)

        # Optional Expandable Drawer (Quick Wi-Fi/BT toggles & STT info)
        self.drawer = tk.Frame(self.main_wrap, bg="#0D131A")
        self.lbl_meta = tk.Label(self.drawer, text="STT: Online | Auth: Verified", bg="#0D131A", fg="#76a5b3", font=("Consolas", 9))
        self.lbl_meta.pack(anchor="w", padx=14, pady=(6, 4))

        btn_row = tk.Frame(self.drawer, bg="#0D131A")
        btn_row.pack(fill="x", padx=14, pady=4)
        tk.Button(btn_row, text="Toggle Wi-Fi", bg="#122636", fg="#00E5FF", relief="flat", font=("Consolas", 9), command=self._toggle_wifi).pack(side="left", padx=(0, 8))
        tk.Button(btn_row, text="Toggle Bluetooth", bg="#122636", fg="#00E5FF", relief="flat", font=("Consolas", 9), command=self._toggle_bt).pack(side="left", padx=8)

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
            self.btn_expand.config(text="▲")
        else:
            self.drawer.pack_forget()
            self.btn_expand.config(text="▼")
        self.root.geometry(f"{self.w}x{h}+{self.root.winfo_x()}+{self.root.winfo_y()}")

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
            if RUNTIME_FILE.exists():
                data = json.loads(RUNTIME_FILE.read_text(encoding="utf-8"))
                state = str(data.get("core_state", "")).upper()
                stt_mode = str(data.get("stt_mode", ""))

                if state == "OFFLINE" or str(data.get("mode", "")).upper() == "SHUTDOWN":
                    self.root.destroy()
                    return

                if state == "LISTENING":
                    self.lbl_status.config(text="🎤 LISTEN", fg="#00FF00")
                elif state in ("THINKING", "PROCESSING"):
                    self.lbl_status.config(text="🧠 THINK", fg="#9D00FF")
                elif state == "SPEAKING":
                    self.lbl_status.config(text="🔊 SPEAK", fg="#00E5FF")
                elif "OFFLINE" in stt_mode.upper():
                    self.lbl_status.config(text="🎤 OFFLINE", fg="#FF9900")
                else:
                    self.lbl_status.config(text="⚡ READY", fg="#00E5FF")

                acts = data.get("recent_actions") or []
                first_act = acts[0].get("text", "") if (acts and isinstance(acts[0], dict)) else ""
                act = first_act or data.get("message", "") or "Ready for command"
                clean_act = str(act).replace("\n", " ").strip()
                if len(clean_act) > 68:
                    clean_act = clean_act[:65] + "..."
                self.lbl_text.config(text=clean_act)
                self.lbl_meta.config(text=f"STT: {stt_mode or 'Online'} | State: {state or 'IDLE'}")

            bat = psutil.sensors_battery()
            if bat:
                plug = "⚡" if bat.power_plugged else "🔋"
                self.lbl_bat.config(text=f"{plug} {bat.percent}%")
        except Exception:
            pass

        self.root.after(200, self.update_ui)


if __name__ == "__main__":
    try:
        app = JarvisCapsule()
        app.root.mainloop()
    except KeyboardInterrupt:
        pass
