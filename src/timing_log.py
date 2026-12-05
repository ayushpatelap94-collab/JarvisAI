import os
import threading
import time

_T0 = time.perf_counter()
_LOCK = threading.Lock()
_LOG_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "data", "timing.log"
)

def _write(text):
    try:
        os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
        with _LOCK:
            with open(_LOG_PATH, "a", encoding="utf-8") as f:
                f.write(text + "\n")
    except Exception:
        pass

_write("---------------- new run ----------------")

def mark(label):
    elapsed = time.perf_counter() - _T0
    line = f"[TIMING] {elapsed:7.3f}s  {label}"
    print(line, flush=True)
    _write(time.strftime("%H:%M:%S") + " " + line)
