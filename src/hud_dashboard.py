import json
import math
import os
import sqlite3
import subprocess
import sys
import threading
import time
import tkinter as tk
from datetime import datetime
from pathlib import Path

import psutil

from .hud_bridge import (
    PROJECT_ROOT,
    RUNTIME_FILE,
    AUTH_FILE,
    FACE_FRAME_FILE,
    record_action,
)

try:
    from .direct_radio_control import (
        get_wifi_state as _direct_get_wifi_state,
        set_wifi_state as _direct_set_wifi_state,
        get_bluetooth_state as _direct_get_bluetooth_state,
        set_bluetooth_state as _direct_set_bluetooth_state,
    )
except Exception:
    _direct_get_wifi_state = None
    _direct_set_wifi_state = None
    _direct_get_bluetooth_state = None
    _direct_set_bluetooth_state = None

BG = "#02080d"
PANEL = "#06121a"
PANEL_2 = "#081821"
CYAN = "#28e6ff"
CYAN_DIM = "#0a7890"
CYAN_FAINT = "#073746"
TEXT = "#d8f7ff"
MUTED = "#7ba8b5"
GREEN = "#34e89e"
AMBER = "#ffbf5b"
RED = "#ff657a"

SECURITY_LOG = PROJECT_ROOT / "data" / "security_events.jsonl"
MEMORY_DB = PROJECT_ROOT / "data" / "memory" / "jarvis_memory.db"
SCHEDULE_DB = PROJECT_ROOT / "data" / "productivity" / "jarvis_schedule.db"
ROUTINE_DB = PROJECT_ROOT / "data" / "productivity" / "jarvis_routines.db"
HUD_LOG = PROJECT_ROOT / "logs" / "hud.log"


def _log(message):
    try:
        HUD_LOG.parent.mkdir(parents=True, exist_ok=True)
        with HUD_LOG.open("a", encoding="utf-8") as handle:
            handle.write(f"{datetime.now().isoformat(timespec='seconds')} {message}\n")
    except Exception:
        pass


def _read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return {}


def _short(text, limit=86):
    value = str(text or "").replace("\n", " ").strip()
    if len(value) <= limit:
        return value
    return value[: max(0, limit - 1)].rstrip() + "…"


def _query_one(path, sql, params=()):
    try:
        conn = sqlite3.connect(str(path), timeout=0.15)
        try:
            row = conn.execute(sql, params).fetchone()
            return row
        finally:
            conn.close()
    except Exception:
        return None


def _query_all(path, sql, params=()):
    try:
        conn = sqlite3.connect(str(path), timeout=0.15)
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()
    except Exception:
        return []


def _gpu_metrics():
    creationflags = 0
    if os.name == "nt":
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        output = subprocess.check_output(
            [
                "nvidia-smi",
                "--query-gpu=utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            timeout=1.0,
            stderr=subprocess.DEVNULL,
            creationflags=creationflags,
        ).strip().splitlines()[0]
        parts = [p.strip() for p in output.split(",")]
        return {
            "gpu": int(float(parts[0])),
            "vram_used": int(float(parts[1])),
            "vram_total": int(float(parts[2])),
            "temp": int(float(parts[3])),
        }
    except Exception:
        return {"gpu": None, "vram_used": None, "vram_total": None, "temp": None}


class BarMetric(tk.Frame):
    def __init__(self, parent, name):
        super().__init__(parent, bg=PANEL)
        self.name_label = tk.Label(
            self, text=name.upper(), bg=PANEL, fg=MUTED, font=("Consolas", 9)
        )
        self.name_label.pack(anchor="w")
        row = tk.Frame(self, bg=PANEL)
        row.pack(fill="x", pady=(2, 0))
        self.canvas = tk.Canvas(
            row, height=7, bg=PANEL, highlightthickness=0, bd=0
        )
        self.canvas.pack(side="left", fill="x", expand=True)
        self.value_label = tk.Label(
            row, text="--", width=8, anchor="e", bg=PANEL, fg=TEXT,
            font=("Consolas", 10, "bold")
        )
        self.value_label.pack(side="right", padx=(8, 0))
        self.value = 0

    def set(self, value=None, text=None):
        if value is not None:
            try:
                self.value = max(0, min(float(value), 100))
            except Exception:
                self.value = 0
        self.value_label.configure(text=text if text is not None else f"{self.value:.0f}%")
        self.after_idle(self._draw)

    def _draw(self):
        self.canvas.delete("all")
        width = max(40, self.canvas.winfo_width())
        self.canvas.create_rectangle(0, 1, width, 6, fill="#0b2833", outline="")
        fill = int(width * self.value / 100.0)
        if fill > 0:
            self.canvas.create_rectangle(0, 1, fill, 6, fill=CYAN, outline="")


class Panel(tk.Frame):
    def __init__(self, parent, title):
        super().__init__(
            parent,
            bg=PANEL,
            highlightbackground=CYAN_FAINT,
            highlightcolor=CYAN_FAINT,
            highlightthickness=1,
            bd=0,
        )
        head = tk.Frame(self, bg=PANEL)
        head.pack(fill="x", padx=12, pady=(9, 5))
        tk.Label(
            head,
            text=title.upper(),
            bg=PANEL,
            fg=CYAN,
            font=("Consolas", 10, "bold"),
        ).pack(side="left")
        tk.Frame(self, bg=CYAN_FAINT, height=1).pack(fill="x", padx=10)
        self.body = tk.Frame(self, bg=PANEL)
        self.body.pack(fill="both", expand=True, padx=12, pady=9)


class ActionStatusRow(tk.Frame):
    """HUD row with a real action button, not a decorative control."""

    def __init__(self, parent, name, command):
        super().__init__(parent, bg=PANEL)
        self.name = str(name).upper()
        self.command = command
        self.label = tk.Label(
            self,
            text=f"{self.name:<12} UNKNOWN",
            anchor="w",
            justify="left",
            bg=PANEL,
            fg=MUTED,
            font=("Consolas", 10),
        )
        self.label.pack(side="left", fill="x", expand=True)

        self.button = tk.Button(
            self,
            text="CHECK",
            command=self.command,
            cursor="hand2",
            relief="flat",
            bd=0,
            padx=8,
            pady=2,
            bg=PANEL_2,
            fg=CYAN,
            activebackground=CYAN_FAINT,
            activeforeground=TEXT,
            highlightthickness=1,
            highlightbackground=CYAN_FAINT,
            font=("Consolas", 8, "bold"),
        )
        self.button.pack(side="right", padx=(8, 0))
        self.pack(fill="x", pady=4)

    def set_state(self, state, detail=None, busy=False):
        state = str(state or "UNKNOWN").upper()
        if state == "ON":
            color = GREEN
            button_text = "TURN OFF"
        elif state == "OFF":
            color = RED
            button_text = "TURN ON"
        else:
            color = MUTED
            button_text = "CHECK"

        if busy:
            button_text = "WORKING…"
            self.button.configure(state="disabled", fg=MUTED)
        else:
            self.button.configure(state="normal", fg=CYAN)

        suffix = f"  {detail}" if detail else ""
        self.label.configure(
            text=f"{self.name:<12} {state}{suffix}",
            fg=color,
        )
        self.button.configure(text=button_text)


class HoverPopup:
    """Small transient detail card shown while the pointer is over a HUD item."""

    def __init__(self, root, widget, title, provider):
        self.root = root
        self.widget = widget
        self.title = title
        self.provider = provider
        self.window = None
        self.value_label = None
        self.show_job = None
        self.hide_job = None
        self.refresh_job = None
        self.pointer_x = 0
        self.pointer_y = 0
        self._bound_widgets = []
        self._bind_tree(widget)

    def _bind_tree(self, widget):
        self._bound_widgets.append(widget)
        widget.bind("<Enter>", self._on_enter, add="+")
        widget.bind("<Motion>", self._on_motion, add="+")
        widget.bind("<Leave>", self._on_leave, add="+")
        try:
            for child in widget.winfo_children():
                self._bind_tree(child)
        except Exception:
            pass

    def _cancel_job(self, name):
        job = getattr(self, name, None)
        if job:
            try:
                self.root.after_cancel(job)
            except Exception:
                pass
            setattr(self, name, None)

    def _on_enter(self, event):
        self.pointer_x = event.x_root
        self.pointer_y = event.y_root
        self._cancel_job("hide_job")
        if self.show_job is None:
            self.show_job = self.root.after(180, self._show)

    def _on_motion(self, event):
        self.pointer_x = event.x_root
        self.pointer_y = event.y_root
        if self.window is not None:
            self._place()

    def _on_leave(self, _event):
        self._cancel_job("show_job")
        self._cancel_job("hide_job")
        # Short grace period prevents flicker when moving between child widgets
        # inside the same metric/card.
        self.hide_job = self.root.after(90, self.hide)

    def _show(self):
        self.show_job = None
        if not self.root.winfo_exists():
            return
        if self.window is None:
            win = tk.Toplevel(self.root)
            win.withdraw()
            win.overrideredirect(True)
            try:
                win.attributes("-topmost", True)
            except Exception:
                pass
            win.configure(bg=CYAN_DIM)

            shell = tk.Frame(win, bg="#031017", padx=1, pady=1)
            shell.pack(fill="both", expand=True, padx=1, pady=1)
            head = tk.Label(
                shell,
                text=self.title.upper(),
                anchor="w",
                bg="#031017",
                fg=CYAN,
                font=("Consolas", 9, "bold"),
                padx=10,
                pady=7,
            )
            head.pack(fill="x")
            tk.Frame(shell, bg=CYAN_FAINT, height=1).pack(fill="x", padx=8)
            self.value_label = tk.Label(
                shell,
                text="Loading…",
                anchor="w",
                justify="left",
                bg="#031017",
                fg=TEXT,
                font=("Consolas", 9),
                padx=10,
                pady=9,
                wraplength=390,
            )
            self.value_label.pack(fill="both", expand=True)
            self.window = win

        self._refresh()
        self.window.deiconify()
        self.window.lift()
        self._place()

    def _place(self):
        if self.window is None:
            return
        try:
            self.window.update_idletasks()
            width = max(280, self.window.winfo_reqwidth())
            height = max(80, self.window.winfo_reqheight())
            sw = self.root.winfo_screenwidth()
            sh = self.root.winfo_screenheight()
            x = self.pointer_x + 18
            y = self.pointer_y + 18
            if x + width + 8 > sw:
                x = max(8, self.pointer_x - width - 18)
            if y + height + 8 > sh:
                y = max(8, self.pointer_y - height - 18)
            self.window.geometry(f"+{int(x)}+{int(y)}")
        except Exception:
            pass

    def _refresh(self):
        if self.window is None or self.value_label is None:
            return
        try:
            value = self.provider()
            if isinstance(value, (list, tuple)):
                value = "\n".join(str(item) for item in value)
            value = str(value or "No additional information available.")
        except Exception as exc:
            value = f"Details temporarily unavailable.\n{type(exc).__name__}"
        try:
            self.value_label.configure(text=value)
            self._place()
            self._cancel_job("refresh_job")
            self.refresh_job = self.root.after(900, self._refresh)
        except Exception:
            pass

    def hide(self):
        self.hide_job = None
        self._cancel_job("refresh_job")
        if self.window is not None:
            try:
                self.window.withdraw()
            except Exception:
                pass

    def destroy(self):
        self._cancel_job("show_job")
        self._cancel_job("hide_job")
        self._cancel_job("refresh_job")
        if self.window is not None:
            try:
                self.window.destroy()
            except Exception:
                pass
            self.window = None


class SystemDetailSampler:
    """Lazy background sampler for Windows details used by hover cards."""

    def __init__(self):
        self._lock = threading.Lock()
        self._cache = {
            "wifi": {},
            "bluetooth": {},
            "hotspot": {},
        }
        self._last_at = {"wifi": 0.0, "bluetooth": 0.0, "hotspot": 0.0}
        self._inflight = set()

    def snapshot(self, kind):
        with self._lock:
            return dict(self._cache.get(kind) or {})

    def request(self, kind, max_age=6.0):
        if kind not in self._cache:
            return
        now = time.monotonic()
        with self._lock:
            if kind in self._inflight:
                return
            if now - self._last_at.get(kind, 0.0) < max_age:
                return
            self._inflight.add(kind)
        threading.Thread(
            target=self._refresh_kind,
            args=(kind,),
            name=f"JarvisHUD-{kind}",
            daemon=True,
        ).start()

    def _refresh_kind(self, kind):
        try:
            if kind == "wifi":
                value = self._wifi()
            elif kind == "bluetooth":
                value = self._bluetooth()
            elif kind == "hotspot":
                value = self._hotspot()
            else:
                value = {}
            with self._lock:
                self._cache[kind] = value or {}
                self._last_at[kind] = time.monotonic()
        finally:
            with self._lock:
                self._inflight.discard(kind)

    def _run(self, args, timeout=2.0):
        creationflags = 0
        if os.name == "nt":
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            return subprocess.check_output(
                args,
                text=True,
                encoding="utf-8",
                errors="ignore",
                timeout=timeout,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            ).strip()
        except Exception:
            return ""

    def _powershell_json(self, script, timeout=3.2):
        if os.name != "nt":
            return None
        output = self._run(
            ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
            timeout=timeout,
        )
        if not output:
            return None
        try:
            return json.loads(output)
        except Exception:
            return None

    def _wifi(self):
        if os.name != "nt":
            return {}
        output = self._run(["netsh", "wlan", "show", "interfaces"], timeout=1.8)
        if not output:
            return {}
        info = {}
        wanted = {
            "name": "interface",
            "state": "state",
            "ssid": "ssid",
            "signal": "signal",
            "radio type": "radio",
            "channel": "channel",
            "receive rate (mbps)": "rx_mbps",
            "transmit rate (mbps)": "tx_mbps",
            "authentication": "authentication",
        }
        for raw in output.splitlines():
            if ":" not in raw:
                continue
            key, value = raw.split(":", 1)
            key = key.strip().lower()
            if key == "bssid":
                continue
            mapped = wanted.get(key)
            if mapped and mapped not in info:
                info[mapped] = value.strip()
        return info

    def _bluetooth(self):
        script = r'''
$items = @(Get-PnpDevice -Class Bluetooth -PresentOnly -ErrorAction SilentlyContinue |
    Where-Object { $_.FriendlyName -and $_.Status -eq 'OK' } |
    Select-Object FriendlyName, Status)
[pscustomobject]@{ Items = $items } | ConvertTo-Json -Compress -Depth 4
'''
        data = self._powershell_json(script, timeout=3.5)
        if not isinstance(data, dict):
            return {}
        items = data.get("Items") or []
        if isinstance(items, dict):
            items = [items]
        skip_terms = (
            "enumerator", "radio", "adapter", "rfcomm", "generic attribute",
            "device identification service", "microsoft bluetooth", "le generic",
        )
        names = []
        for item in items:
            if not isinstance(item, dict):
                continue
            name = str(item.get("FriendlyName") or "").strip()
            if not name or any(term in name.lower() for term in skip_terms):
                continue
            if name not in names:
                names.append(name)
        return {"present_devices": names[:8]}

    def _hotspot(self):
        script = r'''
$svc = Get-Service -Name icssvc -ErrorAction SilentlyContinue
$adapters = @(Get-NetAdapter -IncludeHidden -ErrorAction SilentlyContinue |
    Where-Object { $_.InterfaceDescription -match 'Wi-Fi Direct|Mobile Hotspot' } |
    Select-Object -First 6 Name, Status, LinkSpeed)
[pscustomobject]@{
    ServiceStatus = if ($svc) { [string]$svc.Status } else { 'Unavailable' }
    Adapters = $adapters
} | ConvertTo-Json -Compress -Depth 4
'''
        data = self._powershell_json(script, timeout=3.5)
        if not isinstance(data, dict):
            return {}
        adapters = data.get("Adapters") or []
        if isinstance(adapters, dict):
            adapters = [adapters]
        clean = []
        for item in adapters:
            if isinstance(item, dict):
                clean.append({
                    "name": str(item.get("Name") or "").strip(),
                    "status": str(item.get("Status") or "").strip(),
                    "speed": str(item.get("LinkSpeed") or "").strip(),
                })
        return {
            "service": str(data.get("ServiceStatus") or "Unavailable"),
            "adapters": clean,
        }


class JarvisHUD:
    def __init__(self, start_fullscreen=True, force_dashboard=False, preview=False):
        self.root = tk.Tk()
        self.root.title("JARVIS HUD")
        self.root.configure(bg=BG)
        self.fullscreen = bool(start_fullscreen)
        self.force_dashboard = bool(force_dashboard)
        self.preview = bool(preview)
        self._exit_code = 0
        self.btn_fs = None
        if self.fullscreen:
            self.root.attributes("-fullscreen", True)
        else:
            self._apply_windowed_geometry()
        self.root.bind("<Escape>", self._leave_fullscreen)
        self.root.bind("<F11>", self._toggle_fullscreen)
        self.root.bind("<Control-Shift-Q>", self._close_all)
        self.root.protocol("WM_DELETE_WINDOW", self._collapse_to_capsule)
        self.mode = None
        self.auth_canvas = None
        self.core_canvas = None
        self.face_image = None
        self.auth_angle = 0.0
        self.core_angle = 0.0
        self.last_runtime = {}
        self.last_auth = {}
        self.prev_net = psutil.net_io_counters()
        self.prev_net_at = time.monotonic()
        self.net_down = 0.0
        self.net_up = 0.0
        self.gpu_cache = _gpu_metrics()
        self.last_gpu_at = time.monotonic()
        self.last_dashboard_refresh = 0.0
        self.hover_popups = []
        self.detail_sampler = SystemDetailSampler()

        # HUD-side direct-control state. The UI uses the same native radio
        # backend as voice commands, and never opens Quick Settings.
        self.direct_states = {"wifi": None, "bluetooth": None}
        self.direct_busy = {"wifi": False, "bluetooth": False}
        self.direct_last_poll = {"wifi": 0.0, "bluetooth": 0.0}
        self.hud_action = {}
        self._direct_poll_started = False

        self.root.after(80, self._poll)
        self.root.after(60, self._animate)

    def _apply_windowed_geometry(self):
        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        w = min(1360, max(960, sw - 80))
        h = min(800, max(620, sh - 90))
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2)
        self.root.geometry(f"{w}x{h}+{x}+{y}")

    def _sync_fs_button(self):
        btn = getattr(self, "btn_fs", None)
        if btn is not None:
            try:
                btn.configure(text="WINDOWED" if self.fullscreen else "FULLSCREEN")
            except Exception:
                pass

    def _collapse_to_capsule(self, _event=None):
        self._exit_code = 0
        try:
            self.root.destroy()
        except Exception:
            pass

    def _close_all(self, _event=None):
        self._exit_code = 42
        try:
            self.root.destroy()
        except Exception:
            pass

    def _leave_fullscreen(self, _event=None):
        if self.fullscreen:
            self.fullscreen = False
            self.root.attributes("-fullscreen", False)
            self._apply_windowed_geometry()
            self._sync_fs_button()

    def _toggle_fullscreen(self, _event=None):
        self.fullscreen = not self.fullscreen
        self.root.attributes("-fullscreen", self.fullscreen)
        if not self.fullscreen:
            self._apply_windowed_geometry()
        self._sync_fs_button()

    def _clear(self):
        for popup in self.hover_popups:
            try:
                popup.destroy()
            except Exception:
                pass
        self.hover_popups = []
        for child in self.root.winfo_children():
            child.destroy()

    def _poll(self):
        try:
            runtime = _read_json(RUNTIME_FILE)
            auth = _read_json(AUTH_FILE)
            default_mode = "DASHBOARD" if (self.force_dashboard or self.preview) else "AUTH"
            mode = str(runtime.get("mode") or default_mode).upper()
            core_state = str(runtime.get("core_state") or "").upper()

            if not self.preview and (mode == "SHUTDOWN" or core_state == "OFFLINE"):
                self._exit_code = 42
                self.root.destroy()
                return

            if (self.force_dashboard or self.preview) and mode in {"AUTH", "SHUTDOWN"}:
                mode = "DASHBOARD"

            if mode != self.mode:
                self.mode = mode
                self._clear()
                if mode == "AUTH":
                    self._build_auth()
                else:
                    self._build_dashboard()

            self.last_runtime = runtime
            self.last_auth = auth

            if mode == "AUTH":
                self._update_auth(auth)
            else:
                now = time.monotonic()
                if now - self.last_dashboard_refresh >= 0.45:
                    self.last_dashboard_refresh = now
                    self._update_dashboard(runtime)
        except Exception as exc:
            _log(f"poll error: {exc!r}")
        finally:
            try:
                self.root.after(90, self._poll)
            except Exception:
                pass

    def _build_auth(self):
        canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0)
        canvas.pack(fill="both", expand=True)
        self.auth_canvas = canvas

    def _update_auth(self, auth):
        if not self.auth_canvas:
            return
        c = self.auth_canvas
        c.delete("dynamic")
        w = max(900, c.winfo_width())
        h = max(650, c.winfo_height())

        c.create_text(
            42, 38, anchor="w", text="J.A.R.V.I.S // IDENTITY GATE",
            fill=CYAN, font=("Consolas", 20, "bold"), tags="dynamic"
        )
        c.create_text(
            w - 42, 38, anchor="e",
            text=datetime.now().strftime("%H:%M:%S  |  %d %b %Y"),
            fill=MUTED, font=("Consolas", 11), tags="dynamic"
        )
        c.create_line(32, 68, w - 32, 68, fill=CYAN_FAINT, tags="dynamic")

        box_w, box_h = 640, 500
        x0 = (w - box_w) / 2
        y0 = (h - box_h) / 2 - 20
        x1, y1 = x0 + box_w, y0 + box_h
        c.create_rectangle(
            x0, y0, x1, y1, outline=CYAN_DIM, width=2, tags="dynamic"
        )

        image_x = x0 + 80
        image_y = y0 + 55
        image_w, image_h = 480, 360
        if FACE_FRAME_FILE.exists():
            try:
                self.face_image = tk.PhotoImage(file=str(FACE_FRAME_FILE))
                c.create_image(
                    image_x, image_y, anchor="nw",
                    image=self.face_image, tags="dynamic"
                )
            except Exception:
                c.create_rectangle(
                    image_x, image_y, image_x + image_w, image_y + image_h,
                    fill="#020d12", outline=CYAN_FAINT, tags="dynamic"
                )
        else:
            c.create_rectangle(
                image_x, image_y, image_x + image_w, image_y + image_h,
                fill="#020d12", outline=CYAN_FAINT, tags="dynamic"
            )
            c.create_text(
                image_x + image_w / 2, image_y + image_h / 2,
                text="CAMERA INITIALIZING", fill=MUTED,
                font=("Consolas", 13), tags="dynamic"
            )

        # Actual detected face bounds supplied by the authentication module.
        face_box = auth.get("face_box")
        frame_size = auth.get("frame_size") or [480, 360]
        if face_box and len(face_box) == 4:
            try:
                fx, fy, fw, fh = [float(v) for v in face_box]
                src_w, src_h = [max(1.0, float(v)) for v in frame_size[:2]]
                sx = image_w / src_w
                sy = image_h / src_h
                bx0 = image_x + fx * sx
                by0 = image_y + fy * sy
                bx1 = bx0 + fw * sx
                by1 = by0 + fh * sy
                c.create_rectangle(
                    bx0, by0, bx1, by1, outline=CYAN, width=2, tags="dynamic"
                )
                point = 8
                for px, py in ((bx0, by0), (bx1, by0), (bx0, by1), (bx1, by1)):
                    c.create_oval(
                        px - point/2, py - point/2, px + point/2, py + point/2,
                        fill=CYAN, outline="", tags="dynamic"
                    )
                cx, cy = (bx0 + bx1) / 2, (by0 + by1) / 2
                for radius in (max(fw*sx, fh*sy)*0.62, max(fw*sx, fh*sy)*0.74):
                    if radius > 5:
                        c.create_arc(
                            cx-radius/2, cy-radius/2, cx+radius/2, cy+radius/2,
                            start=self.auth_angle, extent=245,
                            style="arc", outline=CYAN_DIM, width=2, tags="dynamic"
                        )
            except Exception:
                pass

        # Decorative scan line: it indicates scanning, not a measured value.
        scan_phase = (math.sin(time.monotonic() * 2.4) + 1) / 2
        scan_y = image_y + 15 + scan_phase * (image_h - 30)
        c.create_line(
            image_x + 12, scan_y, image_x + image_w - 12, scan_y,
            fill=CYAN_DIM, width=1, tags="dynamic"
        )

        phase = str(auth.get("phase") or "SCANNING").upper()
        message = str(auth.get("message") or "Scanning...")
        confidence = auth.get("confidence")
        threshold = auth.get("threshold")
        live = auth.get("liveness_passed")
        verified = auth.get("verified")

        if verified is True:
            status_color = GREEN
            headline = "ACCESS GRANTED"
        elif verified is False and phase in {"FAILED", "DENIED"}:
            status_color = RED
            headline = "IDENTITY NOT VERIFIED"
        else:
            status_color = CYAN
            headline = "AUTHENTICATING"

        c.create_text(
            w / 2, y1 + 38, text=headline,
            fill=status_color, font=("Consolas", 18, "bold"), tags="dynamic"
        )
        c.create_text(
            w / 2, y1 + 70, text=message,
            fill=TEXT, font=("Consolas", 11), tags="dynamic"
        )

        info_y = y0 + 22
        left_x = x0 - 250
        c.create_text(
            left_x, info_y, anchor="w", text="AUTHENTICATION",
            fill=CYAN, font=("Consolas", 11, "bold"), tags="dynamic"
        )
        c.create_text(
            left_x, info_y + 34, anchor="w",
            text=f"PHASE        {phase}", fill=TEXT,
            font=("Consolas", 10), tags="dynamic"
        )
        c.create_text(
            left_x, info_y + 62, anchor="w",
            text=f"ATTEMPT      {auth.get('attempt', 1)}", fill=TEXT,
            font=("Consolas", 10), tags="dynamic"
        )
        conf_text = "--" if confidence is None else f"{float(confidence):.1f}"
        c.create_text(
            left_x, info_y + 90, anchor="w",
            text=f"MATCH SCORE  {conf_text}", fill=TEXT,
            font=("Consolas", 10), tags="dynamic"
        )
        c.create_text(
            left_x, info_y + 118, anchor="w",
            text=f"THRESHOLD    {threshold if threshold is not None else '--'}",
            fill=MUTED, font=("Consolas", 10), tags="dynamic"
        )
        live_text = "PASS" if live is True else ("FAIL" if live is False else "WAITING")
        live_color = GREEN if live is True else (RED if live is False else MUTED)
        c.create_text(
            left_x, info_y + 146, anchor="w",
            text=f"LIVENESS     {live_text}", fill=live_color,
            font=("Consolas", 10, "bold"), tags="dynamic"
        )

        c.create_text(
            w - 315, info_y, anchor="w", text="OWNER PROFILE",
            fill=CYAN, font=("Consolas", 11, "bold"), tags="dynamic"
        )
        c.create_text(
            w - 315, info_y + 34, anchor="w", text="IDENTITY     AYUSH",
            fill=TEXT, font=("Consolas", 10), tags="dynamic"
        )
        c.create_text(
            w - 315, info_y + 62, anchor="w", text="MODE         LOCAL FACE AUTH",
            fill=TEXT, font=("Consolas", 10), tags="dynamic"
        )
        c.create_text(
            w - 315, info_y + 90, anchor="w", text="CAMERA       LIVE",
            fill=GREEN, font=("Consolas", 10), tags="dynamic"
        )
        c.create_text(
            w - 315, info_y + 118, anchor="w",
            text="TRACKING     REAL FACE BOUNDS",
            fill=MUTED, font=("Consolas", 10), tags="dynamic"
        )

    def _build_dashboard(self):
        self.root.configure(bg=BG)

        header = tk.Frame(self.root, bg=BG, height=64)
        header.pack(fill="x", padx=18, pady=(10, 0))
        header.pack_propagate(False)
        tk.Label(
            header, text="JARVIS AI", bg=BG, fg=TEXT,
            font=("Consolas", 24, "bold")
        ).pack(side="left")
        self.version_label = tk.Label(
            header, text="v15.3", bg=BG, fg=CYAN,
            font=("Consolas", 10, "bold")
        )
        self.version_label.pack(side="left", padx=(8, 0), pady=(12, 0))
        self.header_state = tk.Label(
            header, text="ONLINE", bg=BG, fg=GREEN,
            font=("Consolas", 11, "bold")
        )
        self.header_state.pack(side="left", padx=40)
        tk.Button(
            header,
            text="? CAPSULE",
            command=self._collapse_to_capsule,
            cursor="hand2",
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            bg=PANEL_2,
            fg=CYAN,
            activebackground=CYAN_FAINT,
            activeforeground=TEXT,
            highlightthickness=1,
            highlightbackground=CYAN_DIM,
            font=("Consolas", 9, "bold"),
        ).pack(side="right", padx=(8, 0))
        self.btn_fs = tk.Button(
            header,
            text="WINDOWED" if self.fullscreen else "FULLSCREEN",
            command=self._toggle_fullscreen,
            cursor="hand2",
            relief="flat",
            bd=0,
            padx=10,
            pady=4,
            bg=PANEL_2,
            fg=TEXT,
            activebackground=CYAN_FAINT,
            activeforeground=CYAN,
            highlightthickness=1,
            highlightbackground=CYAN_FAINT,
            font=("Consolas", 9, "bold"),
        )
        self.btn_fs.pack(side="right", padx=(14, 0))
        self.header_time = tk.Label(
            header, text="", bg=BG, fg=TEXT,
            font=("Consolas", 15, "bold")
        )
        self.header_time.pack(side="right")
        self.header_owner = tk.Label(
            header, text="AYUSH // LOCAL SYSTEM", bg=BG, fg=MUTED,
            font=("Consolas", 10)
        )
        self.header_owner.pack(side="right", padx=30)

        tk.Frame(self.root, bg=CYAN_FAINT, height=1).pack(fill="x", padx=18)

        body = tk.Frame(self.root, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=12)
        body.grid_columnconfigure(0, weight=23, uniform="body")
        body.grid_columnconfigure(1, weight=49, uniform="body")
        body.grid_columnconfigure(2, weight=28, uniform="body")
        body.grid_rowconfigure(0, weight=1)

        self.left = tk.Frame(body, bg=BG)
        self.center = tk.Frame(body, bg=BG)
        self.right = tk.Frame(body, bg=BG)
        self.left.grid(row=0, column=0, sticky="nsew", padx=(0, 7))
        self.center.grid(row=0, column=1, sticky="nsew", padx=7)
        self.right.grid(row=0, column=2, sticky="nsew", padx=(7, 0))

        self._build_left()
        self._build_center()
        self._build_right()

        footer = tk.Frame(self.root, bg="#030d13", height=45)
        footer.pack(fill="x", padx=18, pady=(0, 10))
        footer.pack_propagate(False)
        self.footer_left = tk.Label(
            footer, text="", bg="#030d13", fg=MUTED, font=("Consolas", 9)
        )
        self.footer_left.pack(side="left", padx=12)
        self.footer_right = tk.Label(
            footer,
            text="ESC: WINDOWED | F11: FULLSCREEN | CAPSULE BTN: MINI HUD | CTRL+SHIFT+Q: CLOSE HUD",
            bg="#030d13", fg="#406a75", font=("Consolas", 8)
        )
        self.footer_right.pack(side="right", padx=12)

    def _add_hover(self, widget, title, provider):
        popup = HoverPopup(self.root, widget, title, provider)
        self.hover_popups.append(popup)
        return popup

    def _format_bytes(self, value):
        try:
            value = float(value)
        except Exception:
            return "--"
        units = ["B", "KB", "MB", "GB", "TB"]
        for unit in units:
            if abs(value) < 1024.0 or unit == units[-1]:
                return f"{value:.1f} {unit}"
            value /= 1024.0
        return "--"

    def _hover_cpu(self):
        freq = psutil.cpu_freq()
        logical = psutil.cpu_count(logical=True)
        physical = psutil.cpu_count(logical=False)
        usage = psutil.cpu_percent(interval=None)
        lines = [
            f"Usage            {usage:.0f}%",
            f"Physical cores   {physical if physical is not None else '--'}",
            f"Logical cores    {logical if logical is not None else '--'}",
        ]
        if freq:
            lines.append(f"Current clock    {freq.current / 1000:.2f} GHz")
            if freq.max:
                lines.append(f"Max clock        {freq.max / 1000:.2f} GHz")
        return "\n".join(lines)

    def _hover_ram(self):
        ram = psutil.virtual_memory()
        return "\n".join([
            f"Usage            {ram.percent:.0f}%",
            f"Used             {self._format_bytes(ram.used)}",
            f"Available        {self._format_bytes(ram.available)}",
            f"Total            {self._format_bytes(ram.total)}",
        ])

    def _hover_gpu(self):
        gpu = self.gpu_cache or {}
        if gpu.get("gpu") is None:
            return "NVIDIA telemetry is currently unavailable."
        return "\n".join([
            f"GPU usage        {gpu.get('gpu')}%",
            f"Temperature      {gpu.get('temp')} °C",
            f"VRAM used        {gpu.get('vram_used')} MB",
            f"VRAM total       {gpu.get('vram_total')} MB",
        ])

    def _hover_disk(self):
        disk = self._project_disk_usage()
        if not disk:
            return "Project drive telemetry is unavailable."
        drive = PROJECT_ROOT.drive or str(PROJECT_ROOT)
        return "\n".join([
            f"Drive            {drive}",
            f"Usage            {disk.percent:.0f}%",
            f"Used             {self._format_bytes(disk.used)}",
            f"Free             {self._format_bytes(disk.free)}",
            f"Total            {self._format_bytes(disk.total)}",
        ])

    def _hover_battery(self):
        battery = psutil.sensors_battery()
        if not battery:
            return "Battery telemetry is unavailable."
        source = "AC power / charging" if battery.power_plugged else "Battery power"
        lines = [
            f"Charge           {battery.percent:.0f}%",
            f"Power source     {source}",
        ]
        if not battery.power_plugged and battery.secsleft not in {
            psutil.POWER_TIME_UNKNOWN, psutil.POWER_TIME_UNLIMITED
        }:
            secs = max(0, int(battery.secsleft))
            hours, rem = divmod(secs, 3600)
            minutes = rem // 60
            lines.append(f"Estimated left   {hours}h {minutes}m")
        return "\n".join(lines)

    def _hover_wifi(self):
        self.detail_sampler.request("wifi")
        snap = self.detail_sampler.snapshot("wifi")
        connected = self._network_connected()
        lines = [f"Network state    {'CONNECTED' if connected else 'OFFLINE'}"]
        if snap:
            if snap.get("interface"):
                lines.append(f"Adapter          {snap['interface']}")
            if snap.get("state"):
                lines.append(f"Wi-Fi state      {snap['state']}")
            if snap.get("ssid"):
                lines.append(f"SSID             {snap['ssid']}")
            if snap.get("signal"):
                lines.append(f"Signal           {snap['signal']}")
            if snap.get("radio"):
                lines.append(f"Radio            {snap['radio']}")
            if snap.get("channel"):
                lines.append(f"Channel          {snap['channel']}")
            if snap.get("rx_mbps"):
                lines.append(f"Link receive     {snap['rx_mbps']} Mbps")
            if snap.get("tx_mbps"):
                lines.append(f"Link transmit    {snap['tx_mbps']} Mbps")
        else:
            lines.append("Wi-Fi details    Waiting for Windows telemetry…")
        return "\n".join(lines)

    def _hover_bluetooth(self):
        devices = self.last_runtime.get("device_states") or {}
        verified_state = str(devices.get("bluetooth") or "UNKNOWN").upper()
        self.detail_sampler.request("bluetooth")
        snap = self.detail_sampler.snapshot("bluetooth")
        lines = [f"Verified state   {verified_state}"]

        connected = self.last_runtime.get("bluetooth_connected_devices")
        if isinstance(connected, list):
            names = [str(x).strip() for x in connected if str(x).strip()]
            lines.append(f"Connected        {len(names)}")
            for name in names[:5]:
                lines.append(f"  • {name}")
        else:
            # PnP presence is useful context but is not presented as a verified
            # Bluetooth connection state.
            present = snap.get("present_devices") or []
            lines.append("Connected        Not verified by current backend")
            if present:
                lines.append("Windows present device entries:")
                for name in present[:5]:
                    lines.append(f"  • {name}")
            else:
                lines.append("Devices          No present device entries found")
        return "\n".join(lines)

    def _hover_hotspot(self):
        devices = self.last_runtime.get("device_states") or {}
        state = str(devices.get("hotspot") or "UNKNOWN").upper()
        self.detail_sampler.request("hotspot")
        snap = self.detail_sampler.snapshot("hotspot")
        lines = [f"Verified state   {state}"]
        lines.append(f"Windows service  {snap.get('service') or 'Unknown'}")
        adapters = snap.get("adapters") or []
        if adapters:
            lines.append("Wi-Fi Direct adapters:")
            for item in adapters[:4]:
                name = item.get("name") or "Unnamed"
                status = item.get("status") or "Unknown"
                speed = item.get("speed") or ""
                lines.append(f"  • {name}: {status}{' / ' + speed if speed else ''}")
        else:
            lines.append("Wi-Fi Direct     No active adapter details")
        if state == "UNKNOWN":
            lines.append("Note             Hotspot ON/OFF is not guessed")
        return "\n".join(lines)

    def _hover_stt(self):
        mode = str(self.last_runtime.get("stt_mode") or "--")
        online = "Google" in mode or "Online" in mode
        return "\n".join([
            f"Current backend  {mode}",
            f"Internet needed  {'Yes for current backend' if online else 'No'}",
            "Fallback         Faster-Whisper (offline)",
        ])

    def _hover_network(self):
        lines = [
            f"Download now     {self.net_down / 1024 / 1024:.2f} MB/s",
            f"Upload now       {self.net_up / 1024 / 1024:.2f} MB/s",
        ]
        try:
            active = []
            for name, stat in psutil.net_if_stats().items():
                lname = name.lower()
                if stat.isup and "loopback" not in lname and not lname.startswith("lo"):
                    speed = f"{stat.speed} Mbps" if getattr(stat, "speed", 0) else "speed unknown"
                    active.append(f"  • {name} / {speed}")
            lines.append(f"Active adapters  {len(active)}")
            lines.extend(active[:5])
        except Exception:
            pass
        return "\n".join(lines)

    def _hover_security(self):
        event = self._security_summary()
        guardian = bool(self.last_runtime.get("guardian_active"))
        lines = [f"Guardian         {'ACTIVE' if guardian else 'STARTING'}"]
        if event:
            lines.append(f"Severity         {str(event.get('severity') or 'INFO').upper()}")
            if event.get("message"):
                lines.append(f"Latest event     {_short(event.get('message'), 130)}")
            stamp = event.get("timestamp") or event.get("time")
            if stamp:
                lines.append(f"Event time       {stamp}")
        else:
            lines.append("Latest event     None recorded")
        return "\n".join(lines)

    def _hover_scheduler(self):
        rows = _query_all(
            SCHEDULE_DB,
            "SELECT kind, message, due_at FROM scheduled_items WHERE status='active' ORDER BY due_at ASC LIMIT 8",
        )
        if not rows:
            return "Active items     0\nNo reminders, timers, or alarms are active."
        lines = [f"Active items     {len(rows)} shown"]
        for kind, message, due_at in rows:
            try:
                due = datetime.fromisoformat(str(due_at)).strftime("%d %b %I:%M %p")
            except Exception:
                due = str(due_at)
            lines.append(f"• {str(kind).upper()} / {_short(message, 42)} / {due}")
        return "\n".join(lines)

    def _hover_routines(self):
        rows = _query_all(
            ROUTINE_DB,
            "SELECT r.name, COUNT(s.id) FROM routines r LEFT JOIN routine_steps s ON s.routine_id=r.id GROUP BY r.id, r.name ORDER BY r.updated_at DESC LIMIT 8",
        )
        if not rows:
            return "Saved routines   0"
        lines = [f"Saved routines   {len(rows)} shown"]
        lines.extend(f"• {name} / {count} steps" for name, count in rows)
        return "\n".join(lines)

    def _hover_memory(self):
        count = self._memory_count()
        return "\n".join([
            f"Active memories   {count}",
            "Storage          SQLite long-term memory",
            "Live system data is not stored as personal memory.",
        ])

    def _hover_recent(self):
        actions = self.last_runtime.get("recent_actions") or []
        if not actions:
            return "No recent verified actions in this session."
        lines = [f"Recent actions   {len(actions)}"]
        for item in actions[:8]:
            state = "FAILED" if item.get("status") == "failed" else "OK"
            lines.append(f"• {item.get('time', '--:--')} / {state} / {_short(item.get('text'), 58)}")
        return "\n".join(lines)

    def _hover_core(self):
        runtime = self.last_runtime
        execution = runtime.get("execution_ms")
        try:
            execution_text = f"{float(execution):.0f} ms" if execution is not None else "--"
        except Exception:
            execution_text = "--"
        return "\n".join([
            f"Core state       {str(runtime.get('core_state') or 'STANDBY').upper()}",
            f"Route / intent   {runtime.get('route') or '--'}",
            f"Current action   {_short(runtime.get('action'), 70) or '--'}",
            f"Action status    {str(runtime.get('action_status') or '--').upper()}",
            f"Execution time   {execution_text}",
        ])

    def _hover_voice_console(self):
        runtime = self.last_runtime
        user_text = str(runtime.get("user_text") or "--")
        assistant_text = str(runtime.get("assistant_text") or "--")
        route = str(runtime.get("route") or "--")
        action = str(runtime.get("action") or "--")
        status = str(runtime.get("action_status") or "--").upper()
        return "\n".join([
            f"YOU      {user_text}",
            "",
            f"JARVIS   {assistant_text}",
            "",
            f"INTENT   {route}",
            f"ACTION   {action}",
            f"STATUS   {status}",
        ])

    def _set_hud_action(self, text, status="EXECUTING", detail=""):
        self.hud_action = {
            "text": str(text or ""),
            "status": str(status or "EXECUTING").upper(),
            "detail": str(detail or ""),
            "at": time.monotonic(),
        }

    def _poll_direct_state(self, kind, force=False):
        if kind not in {"wifi", "bluetooth"}:
            return
        if self.direct_busy.get(kind):
            return

        now = time.monotonic()
        max_age = 4.0 if kind == "wifi" else 18.0
        if not force and now - self.direct_last_poll.get(kind, 0.0) < max_age:
            return

        self.direct_last_poll[kind] = now

        def worker():
            try:
                getter = (
                    _direct_get_wifi_state
                    if kind == "wifi"
                    else _direct_get_bluetooth_state
                )
                if getter is None:
                    return
                result = getter()
                if result.get("ok") and result.get("state") is not None:
                    self.direct_states[kind] = bool(result.get("state"))
            except Exception as exc:
                _log(f"direct {kind} status error: {exc!r}")

        threading.Thread(
            target=worker,
            name=f"JarvisHUD-{kind}-state",
            daemon=True,
        ).start()

    def _start_direct_toggle(self, kind):
        if kind not in {"wifi", "bluetooth"}:
            return
        if self.direct_busy.get(kind):
            return

        current = self.direct_states.get(kind)
        if current is None:
            # First click on an unknown state is a real status check, not a guess.
            self._set_hud_action(
                f"Checking {kind.title()} state",
                "EXECUTING",
                "Direct Windows backend",
            )
            self._poll_direct_state(kind, force=True)
            return

        desired = not bool(current)
        self.direct_busy[kind] = True
        label = "Wi-Fi" if kind == "wifi" else "Bluetooth"
        verb = "Turning on" if desired else "Turning off"
        self._set_hud_action(
            f"{verb} {label}",
            "EXECUTING",
            "Direct Windows control",
        )

        def worker():
            result = {}
            try:
                setter = (
                    _direct_set_wifi_state
                    if kind == "wifi"
                    else _direct_set_bluetooth_state
                )
                if setter is None:
                    raise RuntimeError("direct_radio_backend_unavailable")

                result = setter(desired)
                ok = bool(result.get("ok")) and result.get("state") == desired
                if ok:
                    self.direct_states[kind] = desired
                    action_text = f"{label} turned {'on' if desired else 'off'} from HUD."
                    self._set_hud_action(
                        action_text,
                        "COMPLETE",
                        str(result.get("method") or "verified direct backend"),
                    )
                    try:
                        record_action(action_text, status="complete")
                    except Exception:
                        pass
                else:
                    error = str(result.get("error") or "state did not verify")
                    self._set_hud_action(
                        f"{label} direct control failed",
                        "FAILED",
                        error,
                    )
                    try:
                        record_action(
                            f"{label} HUD control failed: {error}",
                            status="failed",
                        )
                    except Exception:
                        pass
            except Exception as exc:
                self._set_hud_action(
                    f"{label} direct control failed",
                    "FAILED",
                    str(exc),
                )
                try:
                    record_action(
                        f"{label} HUD control failed: {exc}",
                        status="failed",
                    )
                except Exception:
                    pass
            finally:
                self.direct_busy[kind] = False
                self.direct_last_poll[kind] = 0.0
                self._poll_direct_state(kind, force=True)

        threading.Thread(
            target=worker,
            name=f"JarvisHUD-{kind}-toggle",
            daemon=True,
        ).start()

    def _build_left(self):
        p = Panel(self.left, "System Metrics")
        p.pack(fill="x", pady=(0, 10))
        self.cpu_metric = BarMetric(p.body, "CPU")
        self.ram_metric = BarMetric(p.body, "RAM")
        self.gpu_metric = BarMetric(p.body, "GPU")
        self.disk_metric = BarMetric(p.body, "Project Drive")
        for metric in (self.cpu_metric, self.ram_metric, self.gpu_metric, self.disk_metric):
            metric.pack(fill="x", pady=5)
        self._add_hover(self.cpu_metric, "CPU details", self._hover_cpu)
        self._add_hover(self.ram_metric, "Memory details", self._hover_ram)
        self._add_hover(self.gpu_metric, "GPU details", self._hover_gpu)
        self._add_hover(self.disk_metric, "Project drive", self._hover_disk)

        p2 = Panel(self.left, "Device Status")
        p2.pack(fill="x", pady=(0, 10))
        self.battery_label = self._info_label(p2.body)

        self.wifi_control = ActionStatusRow(
            p2.body,
            "Wi-Fi",
            lambda: self._start_direct_toggle("wifi"),
        )
        self.network_label = self.wifi_control.label

        self.bluetooth_control = ActionStatusRow(
            p2.body,
            "Bluetooth",
            lambda: self._start_direct_toggle("bluetooth"),
        )
        self.bluetooth_label = self.bluetooth_control.label

        self.hotspot_label = self._info_label(p2.body)
        self.stt_label = self._info_label(p2.body)

        self._add_hover(self.battery_label, "Battery", self._hover_battery)
        self._add_hover(self.wifi_control, "Wi-Fi / network", self._hover_wifi)
        self._add_hover(self.bluetooth_control, "Bluetooth", self._hover_bluetooth)
        self._add_hover(self.hotspot_label, "Mobile hotspot", self._hover_hotspot)
        self._add_hover(self.stt_label, "Speech recognition", self._hover_stt)

        # Populate direct radio state in the background. Bluetooth is sampled
        # less frequently because Windows WinRT access is more expensive.
        self._poll_direct_state("wifi", force=True)
        self._poll_direct_state("bluetooth", force=True)

        p3 = Panel(self.left, "Network")
        p3.pack(fill="both", expand=True)
        self.net_label = tk.Label(
            p3.body, text="", justify="left", anchor="nw",
            bg=PANEL, fg=TEXT, font=("Consolas", 11)
        )
        self.net_label.pack(fill="both", expand=True)
        self._add_hover(self.net_label, "Live network telemetry", self._hover_network)

    def _info_label(self, parent):
        label = tk.Label(
            parent, text="", anchor="w", justify="left",
            bg=PANEL, fg=TEXT, font=("Consolas", 10)
        )
        label.pack(fill="x", pady=5)
        return label

    def _build_center(self):
        core_panel = Panel(self.center, "Jarvis Core")
        core_panel.pack(fill="both", expand=True, pady=(0, 10))
        self.core_canvas = tk.Canvas(
            core_panel.body, bg="#020c12", highlightthickness=0
        )
        self.core_canvas.pack(fill="both", expand=True)
        self._add_hover(self.core_canvas, "Jarvis core", self._hover_core)

        trans = Panel(self.center, "Voice Console")
        trans.pack(fill="x")
        self.user_label = tk.Label(
            trans.body, text="YOU  >",
            anchor="w", justify="left", wraplength=760,
            bg=PANEL, fg=TEXT, font=("Consolas", 10)
        )
        self.user_label.pack(fill="x", pady=3)
        self.jarvis_label = tk.Label(
            trans.body, text="JARVIS  >",
            anchor="w", justify="left", wraplength=760,
            bg=PANEL, fg=CYAN, font=("Consolas", 10, "bold")
        )
        self.jarvis_label.pack(fill="x", pady=3)
        self.intent_label = tk.Label(
            trans.body, text="INTENT  >",
            anchor="w", justify="left",
            bg=PANEL, fg=MUTED, font=("Consolas", 9)
        )
        self.intent_label.pack(fill="x", pady=(8, 2))
        self.action_label = tk.Label(
            trans.body, text="ACTION  >",
            anchor="w", justify="left",
            bg=PANEL, fg=MUTED, font=("Consolas", 9)
        )
        self.action_label.pack(fill="x", pady=2)
        self._add_hover(trans, "Voice console", self._hover_voice_console)

        def _fit_console(event):
            wl = max(260, int(event.width) - 24)
            try:
                cur = int(float(self.user_label.cget("wraplength")))
            except Exception:
                cur = 0
            if abs(wl - cur) > 8:
                self.user_label.configure(wraplength=wl)
                self.jarvis_label.configure(wraplength=wl)

        trans.body.bind("<Configure>", _fit_console, add="+")

    def _build_right(self):
        sec = Panel(self.right, "Security Guardian")
        sec.pack(fill="x", pady=(0, 10))
        self.security_status = self._info_label(sec.body)
        self.security_event = self._info_label(sec.body)
        self._add_hover(sec, "Security Guardian", self._hover_security)

        sched = Panel(self.right, "Reminders / Scheduler")
        sched.pack(fill="x", pady=(0, 10))
        self.schedule_label = tk.Label(
            sched.body, text="", anchor="nw", justify="left",
            bg=PANEL, fg=TEXT, font=("Consolas", 9)
        )
        self.schedule_label.pack(fill="x")
        self._add_hover(sched, "Scheduler", self._hover_scheduler)

        rm = tk.Frame(self.right, bg=BG)
        rm.pack(fill="x", pady=(0, 10))
        rm.grid_columnconfigure(0, weight=1)
        rm.grid_columnconfigure(1, weight=1)
        routines = Panel(rm, "Routines")
        memory = Panel(rm, "Memory")
        routines.grid(row=0, column=0, sticky="nsew", padx=(0, 5))
        memory.grid(row=0, column=1, sticky="nsew", padx=(5, 0))
        self.routines_label = tk.Label(
            routines.body, text="", anchor="nw", justify="left",
            bg=PANEL, fg=TEXT, font=("Consolas", 9)
        )
        self.routines_label.pack(fill="both", expand=True)
        self.memory_label = tk.Label(
            memory.body, text="", anchor="center", justify="center",
            bg=PANEL, fg=CYAN, font=("Consolas", 15, "bold")
        )
        self.memory_label.pack(fill="both", expand=True)
        self._add_hover(routines, "Routines", self._hover_routines)
        self._add_hover(memory, "Memory", self._hover_memory)

        recent = Panel(self.right, "Recent Actions")
        recent.pack(fill="both", expand=True)
        self.recent_label = tk.Label(
            recent.body, text="", anchor="nw", justify="left",
            bg=PANEL, fg=MUTED, font=("Consolas", 9)
        )
        self.recent_label.pack(fill="both", expand=True)
        self._add_hover(recent, "Recent actions", self._hover_recent)

    def _network_connected(self):
        try:
            for name, stat in psutil.net_if_stats().items():
                lname = name.lower()
                if stat.isup and "loopback" not in lname and not lname.startswith("lo"):
                    return True
        except Exception:
            pass
        return False

    def _project_disk_usage(self):
        try:
            path = str(PROJECT_ROOT.anchor or PROJECT_ROOT)
            if os.name == "nt":
                path = str(PROJECT_ROOT.drive + "\\")
            return psutil.disk_usage(path)
        except Exception:
            try:
                return psutil.disk_usage(str(PROJECT_ROOT))
            except Exception:
                return None

    def _refresh_network_rates(self):
        now = time.monotonic()
        current = psutil.net_io_counters()
        elapsed = max(0.05, now - self.prev_net_at)
        self.net_down = max(0.0, (current.bytes_recv - self.prev_net.bytes_recv) / elapsed)
        self.net_up = max(0.0, (current.bytes_sent - self.prev_net.bytes_sent) / elapsed)
        self.prev_net = current
        self.prev_net_at = now

    def _security_summary(self):
        if not SECURITY_LOG.exists():
            return None
        try:
            with SECURITY_LOG.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                handle.seek(max(0, size - 16384), os.SEEK_SET)
                lines = handle.read().decode("utf-8", errors="ignore").splitlines()
            for line in reversed(lines):
                try:
                    return json.loads(line)
                except Exception:
                    continue
        except Exception:
            return None
        return None

    def _schedule_summary(self):
        rows = _query_all(
            SCHEDULE_DB,
            """
            SELECT kind, message, due_at
            FROM scheduled_items
            WHERE status='active'
            ORDER BY due_at ASC
            LIMIT 4
            """,
        )
        if not rows:
            return "No active reminders, timers, or alarms."
        out = []
        for kind, message, due_at in rows:
            try:
                due = datetime.fromisoformat(str(due_at)).strftime("%d %b  %I:%M %p")
            except Exception:
                due = str(due_at)
            out.append(f"• {str(kind).upper():8} {_short(message, 28)}\n  {due}")
        return "\n".join(out)

    def _routine_summary(self):
        rows = _query_all(
            ROUTINE_DB,
            """
            SELECT r.name, COUNT(s.id)
            FROM routines r
            LEFT JOIN routine_steps s ON s.routine_id=r.id
            GROUP BY r.id, r.name
            ORDER BY r.updated_at DESC
            LIMIT 4
            """,
        )
        if not rows:
            return "No saved routines."
        return "\n".join(f"• {name}  [{count} steps]" for name, count in rows)

    def _memory_count(self):
        row = _query_one(
            MEMORY_DB,
            "SELECT COUNT(*) FROM memories WHERE is_active=1",
        )
        return int(row[0]) if row else 0

    def _update_dashboard(self, runtime):
        self.header_time.configure(text=datetime.now().strftime("%I:%M:%S %p   %d %b %Y"))
        verified = runtime.get("owner_verified")
        self.header_owner.configure(
            text="AYUSH // VERIFIED" if verified is True else "AYUSH // AUTH NOT CONFIRMED",
            fg=GREEN if verified is True else AMBER,
        )

        cpu = psutil.cpu_percent(interval=None)
        ram = psutil.virtual_memory()
        disk = self._project_disk_usage()
        battery = psutil.sensors_battery()
        if time.monotonic() - self.last_gpu_at > 4.0:
            self.gpu_cache = _gpu_metrics()
            self.last_gpu_at = time.monotonic()
        gpu = self.gpu_cache

        self.cpu_metric.set(cpu, f"{cpu:.0f}%")
        self.ram_metric.set(ram.percent, f"{ram.percent:.0f}%")
        if gpu["gpu"] is None:
            self.gpu_metric.set(0, "--")
        else:
            self.gpu_metric.set(gpu["gpu"], f"{gpu['gpu']}%")
        if disk:
            self.disk_metric.set(disk.percent, f"{disk.percent:.0f}%")
        else:
            self.disk_metric.set(0, "--")

        if battery:
            charge = "CHARGING" if battery.power_plugged else "ON BATTERY"
            self.battery_label.configure(
                text=f"BATTERY      {battery.percent:.0f}%   {charge}",
                fg=GREEN if battery.power_plugged else TEXT,
            )
        else:
            self.battery_label.configure(text="BATTERY      --")

        self.detail_sampler.request("wifi", max_age=8.0)
        self._poll_direct_state("wifi")
        self._poll_direct_state("bluetooth")

        wifi_direct = self.direct_states.get("wifi")
        wifi_state = "ON" if wifi_direct is True else ("OFF" if wifi_direct is False else "UNKNOWN")
        wifi_info = self.detail_sampler.snapshot("wifi")
        wifi_connection = str(wifi_info.get("state") or "").strip().upper()
        wifi_detail = "CONNECTED" if wifi_connection == "CONNECTED" and wifi_state == "ON" else None
        self.wifi_control.set_state(
            wifi_state,
            detail=wifi_detail,
            busy=self.direct_busy.get("wifi", False),
        )

        devices = runtime.get("device_states") or {}
        bt_direct = self.direct_states.get("bluetooth")
        if bt_direct is None:
            runtime_bt = str(devices.get("bluetooth") or "UNKNOWN").upper()
            bt_state = runtime_bt if runtime_bt in {"ON", "OFF"} else "UNKNOWN"
        else:
            bt_state = "ON" if bt_direct else "OFF"
        self.bluetooth_control.set_state(
            bt_state,
            busy=self.direct_busy.get("bluetooth", False),
        )
        hotspot = str(devices.get("hotspot") or "UNKNOWN").upper()
        self.hotspot_label.configure(
            text=f"HOTSPOT      {hotspot}",
            fg=GREEN if hotspot == "ON" else (RED if hotspot == "OFF" else MUTED),
        )
        self.stt_label.configure(
            text=f"STT          {runtime.get('stt_mode', '--')}",
            fg=CYAN,
        )

        self._refresh_network_rates()
        self.net_label.configure(
            text=(
                f"DOWNLOAD     {self.net_down / 1024 / 1024:6.2f} MB/s\n\n"
                f"UPLOAD       {self.net_up / 1024 / 1024:6.2f} MB/s\n\n"
                f"GPU TEMP     {gpu['temp'] if gpu['temp'] is not None else '--'} °C\n"
                f"VRAM         "
                + (
                    f"{gpu['vram_used']} / {gpu['vram_total']} MB"
                    if gpu["vram_used"] is not None
                    else "--"
                )
            )
        )

        self.user_label.configure(text=f"YOU     > {_short(runtime.get('user_text'), 120)}")
        self.jarvis_label.configure(text=f"JARVIS  > {_short(runtime.get('assistant_text'), 150)}")
        self.intent_label.configure(text=f"INTENT  > {runtime.get('route') or '--'}")
        action_status = str(runtime.get("action_status") or "").upper()
        execution = runtime.get("execution_ms")
        suffix = ""
        if execution is not None:
            try:
                suffix = f"   [{float(execution):.0f} ms]"
            except Exception:
                pass
        self.action_label.configure(
            text=f"ACTION  > {_short(runtime.get('action'), 90)}"
                 f"   {action_status}{suffix}"
        )

        security = self._security_summary()
        guardian = bool(runtime.get("guardian_active"))
        self.security_status.configure(
            text=f"STATUS       {'ACTIVE' if guardian else 'STARTING'}",
            fg=GREEN if guardian else AMBER,
        )
        if security:
            sev = str(security.get("severity", "INFO")).upper()
            self.security_event.configure(
                text=f"LAST EVENT   {sev}\n{_short(security.get('message'), 70)}",
                fg=RED if sev == "HIGH" else (AMBER if sev in {"MEDIUM", "WARNING"} else MUTED),
            )
        else:
            self.security_event.configure(text="LAST EVENT   No security events yet.", fg=MUTED)

        self.schedule_label.configure(text=self._schedule_summary())
        self.routines_label.configure(text=self._routine_summary())
        self.memory_label.configure(text=f"{self._memory_count()}\nMEMORIES")

        actions = runtime.get("recent_actions") or []
        if actions:
            lines = []
            for item in actions[:7]:
                lines.append(
                    f"{item.get('time', '--:--')}  "
                    f"{'✓' if item.get('status') != 'failed' else '×'}  "
                    f"{_short(item.get('text'), 43)}"
                )
            self.recent_label.configure(text="\n\n".join(lines))
        else:
            self.recent_label.configure(text="No recent actions yet.")

        state = str(runtime.get("core_state") or "STANDBY").upper()
        self.header_state.configure(
            text=state,
            fg=RED if state == "ERROR" else (CYAN if state not in {"STANDBY", "OFFLINE"} else GREEN),
        )
        self.footer_left.configure(
            text=(
                f"NET ↓ {self.net_down / 1024 / 1024:.2f} MB/s  "
                f"↑ {self.net_up / 1024 / 1024:.2f} MB/s     "
                f"CPU {cpu:.0f}%     RAM {ram.percent:.0f}%     "
                f"GPU {gpu['gpu'] if gpu['gpu'] is not None else '--'}%"
            )
        )

    def _animate(self):
        try:
            if self.mode == "AUTH" and self.auth_canvas:
                self.auth_angle = (self.auth_angle + 5.5) % 360
                self._update_auth(self.last_auth)
            elif self.mode != "AUTH" and self.core_canvas:
                self.core_angle = (self.core_angle + 3.5) % 360
                self._draw_core(self.last_runtime)
        except Exception as exc:
            _log(f"animation error: {exc!r}")
        finally:
            try:
                self.root.after(70, self._animate)
            except Exception:
                pass

    def _draw_core(self, runtime):
        c = self.core_canvas
        if not c:
            return
        c.delete("all")
        w = max(400, c.winfo_width())
        h = max(300, c.winfo_height())
        cx, cy = w / 2, h * 0.40
        radius = min(w, h) * 0.20

        runtime_state = str(runtime.get("core_state") or "STANDBY").upper()
        hud_action = self.hud_action or {}
        hud_action_recent = (
            hud_action
            and time.monotonic() - float(hud_action.get("at", 0.0)) < 6.0
        )

        if hud_action_recent:
            state = str(hud_action.get("status") or "EXECUTING").upper()
            if state == "FAILED":
                state = "ERROR"
            message = str(hud_action.get("text") or "")
            detail = str(hud_action.get("detail") or "")
        else:
            state = runtime_state
            message = str(runtime.get("message") or "Jarvis core online.")
            detail = ""

        # Top contextual line.
        guardian = "GUARDIAN ACTIVE" if runtime.get("guardian_active") else "GUARDIAN STARTING"
        stt = str(runtime.get("stt_mode") or "--")
        c.create_text(
            22, 20,
            anchor="nw",
            text=f"STT  {stt}",
            fill=MUTED,
            font=("Consolas", 9),
        )
        c.create_text(
            w - 22, 20,
            anchor="ne",
            text=guardian,
            fill=GREEN if runtime.get("guardian_active") else AMBER,
            font=("Consolas", 9, "bold"),
        )

        # Technical center line + multi-ring state core.
        c.create_line(0, cy, w, cy, fill="#062b38", width=1)

        speed = {
            "LISTENING": 1.25,
            "PROCESSING": 1.75,
            "THINKING": 1.75,
            "EXECUTING": 2.15,
            "VERIFYING": 2.4,
            "SPEAKING": 1.5,
            "ERROR": 0.7,
        }.get(state, 0.75)

        ring_specs = (
            (radius * 1.52, 1, 252, 1.0),
            (radius * 1.30, 2, 208, -1.35),
            (radius * 1.08, 2, 172, 1.75),
        )
        for rr, width, extent, direction in ring_specs:
            c.create_arc(
                cx - rr, cy - rr, cx + rr, cy + rr,
                start=self.core_angle * direction * speed,
                extent=extent,
                style="arc",
                outline=CYAN_DIM if width == 1 else CYAN,
                width=width,
            )

        pulse_rate = 5.5 if state in {"LISTENING", "SPEAKING"} else 2.6
        pulse = 0.84 + 0.12 * math.sin(time.monotonic() * pulse_rate)
        cr = radius * 0.32 * pulse

        state_color = (
            RED if state == "ERROR"
            else GREEN if state in {"STANDBY", "COMPLETE", "VERIFIED"}
            else CYAN
        )
        c.create_oval(
            cx-cr, cy-cr, cx+cr, cy+cr,
            fill="#06384c",
            outline=state_color,
            width=2,
        )
        c.create_oval(
            cx-cr*0.43, cy-cr*0.43, cx+cr*0.43, cy+cr*0.43,
            fill=state_color,
            outline="",
        )

        # State-driven activity marks. These show computational state only;
        # they are deliberately not labelled as measured microphone amplitude.
        for i in range(38):
            x = cx - radius * 2.02 + i * (radius * 4.04 / 37)
            amp = 4
            if state in {"LISTENING", "PROCESSING", "THINKING", "EXECUTING", "VERIFYING", "SPEAKING"}:
                wave_speed = 4.8 if state in {"LISTENING", "SPEAKING"} else 3.2
                amp += 7 + 11 * abs(math.sin(time.monotonic() * wave_speed + i * 0.48))
            c.create_line(
                x, cy-amp, x, cy+amp,
                fill=CYAN if state in {"LISTENING", "SPEAKING"} else CYAN_DIM,
                width=1,
            )

        # State title + real current task.
        c.create_text(
            cx,
            cy + radius * 1.72,
            text=state,
            fill=state_color,
            font=("Consolas", 19, "bold"),
        )
        c.create_text(
            cx,
            cy + radius * 2.04,
            text=_short(message, 78),
            fill=TEXT if hud_action_recent else MUTED,
            font=("Consolas", 10, "bold" if hud_action_recent else "normal"),
        )
        if detail:
            c.create_text(
                cx,
                cy + radius * 2.28,
                text=_short(detail, 82),
                fill=MUTED,
                font=("Consolas", 8),
            )

        # Current command/action cards make the center useful instead of empty.
        card_y = max(cy + radius * 2.52, h - 112)
        left_x = 22
        gap = 12
        card_w = (w - 44 - gap) / 2
        card_h = 50

        for x0, title, value in (
            (
                left_x,
                "CURRENT INPUT",
                _short(runtime.get("user_text") or "Waiting for command…", 46),
            ),
            (
                left_x + card_w + gap,
                "CURRENT ACTION",
                _short(
                    hud_action.get("text")
                    if hud_action_recent
                    else (runtime.get("action") or runtime.get("route") or "Standby"),
                    46,
                ),
            ),
        ):
            c.create_rectangle(
                x0, card_y, x0 + card_w, card_y + card_h,
                fill="#04131b",
                outline=CYAN_FAINT,
                width=1,
            )
            c.create_text(
                x0 + 10, card_y + 10,
                anchor="nw",
                text=title,
                fill=CYAN_DIM,
                font=("Consolas", 8, "bold"),
            )
            c.create_text(
                x0 + 10, card_y + 29,
                anchor="nw",
                text=value,
                fill=TEXT,
                font=("Consolas", 9),
            )

        # Functional state pipeline. Highlighting follows actual core/action state.
        stage_y = h - 34
        stages = [
            ("LISTEN", {"LISTENING"}),
            ("THINK", {"PROCESSING", "THINKING"}),
            ("EXECUTE", {"EXECUTING"}),
            ("VERIFY", {"VERIFYING"}),
            ("DONE", {"COMPLETE", "VERIFIED", "STANDBY"}),
        ]
        usable = w - 80
        step = usable / max(1, len(stages) - 1)
        active_index = None
        for idx, (_label, aliases) in enumerate(stages):
            if state in aliases:
                active_index = idx
                break

        for idx, (label, _aliases) in enumerate(stages):
            x = 40 + idx * step
            if idx < len(stages) - 1:
                nx = 40 + (idx + 1) * step
                c.create_line(
                    x + 7, stage_y, nx - 7, stage_y,
                    fill=CYAN_FAINT,
                    width=1,
                )
            active = idx == active_index
            completed = active_index is not None and idx < active_index and state != "ERROR"
            fill = state_color if active else (GREEN if completed else "#0a2631")
            outline = state_color if active else CYAN_DIM
            c.create_oval(
                x - 5, stage_y - 5, x + 5, stage_y + 5,
                fill=fill,
                outline=outline,
                width=1,
            )
            c.create_text(
                x, stage_y + 14,
                text=label,
                fill=state_color if active else (GREEN if completed else MUTED),
                font=("Consolas", 7, "bold" if active else "normal"),
            )

    def run(self):
        self.root.mainloop()


def main():
    args = set(sys.argv[1:])
    start_fs = "--windowed" not in args
    force_dash = "--dashboard" in args
    preview = "--preview" in args
    code = 0
    try:
        app = JarvisHUD(
            start_fullscreen=start_fs,
            force_dashboard=force_dash,
            preview=preview,
        )
        app.run()
        code = int(getattr(app, "_exit_code", 0))
    except Exception as exc:
        _log(f"fatal HUD error: {exc!r}")
    if code:
        sys.exit(code)


if __name__ == "__main__":
    main()
