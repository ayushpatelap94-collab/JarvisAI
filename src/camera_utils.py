import atexit
import threading
import time
import cv2

try:
    from .timing_log import mark
except ImportError:
    from timing_log import mark

_lock = threading.Lock()
_cap = None
_release_timer = None
_prewarm_thread = None

_CONFIGS = (
    ("DSHOW+MJPG", cv2.CAP_DSHOW, True),
    ("DSHOW", cv2.CAP_DSHOW, False),
    ("MSMF", cv2.CAP_MSMF, False),
    ("ANY", cv2.CAP_ANY, False),
)

def _open_new(index=0, width=480, height=360, warmup_frames=8, warmup_max_seconds=1.2):
    for name, backend, use_mjpg in _CONFIGS:
        started = time.perf_counter()
        cap = cv2.VideoCapture(index, backend)
        if not cap.isOpened():
            cap.release()
            mark(f"camera {name}: could not open ({time.perf_counter() - started:.2f}s)")
            continue

        if use_mjpg:
            cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        good = 0
        deadline = time.perf_counter() + warmup_max_seconds
        while good < warmup_frames and time.perf_counter() < deadline:
            ok, frame = cap.read()
            if ok and frame is not None:
                good += 1

        if good == 0:
            cap.release()
            mark(f"camera {name}: opened but gave no frames")
            continue

        mark(
            f"camera ready via {name}: "
            f"{int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))}x{int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))}, "
            f"warmup frames={good}, {time.perf_counter() - started:.2f}s"
        )
        return cap

    mark("camera: ALL backends failed")
    return None

def prewarm():
    global _prewarm_thread

    def _work():
        global _cap
        cap = _open_new()
        with _lock:
            if _cap is None:
                _cap = cap
            elif cap is not None:
                cap.release()

    with _lock:
        if _prewarm_thread is not None and _prewarm_thread.is_alive():
            return
        _prewarm_thread = threading.Thread(
            target=_work, name="camera-prewarm", daemon=True
        )
        _prewarm_thread.start()

def acquire_camera():
    global _cap, _release_timer
    with _lock:
        if _release_timer is not None:
            _release_timer.cancel()
            _release_timer = None
    thread = _prewarm_thread
    if thread is not None and thread.is_alive():
        thread.join(timeout=4.0)
    with _lock:
        if _cap is not None and _cap.isOpened():
            return _cap
        _cap = _open_new()
        return _cap

def release_camera_now():
    global _cap, _release_timer
    with _lock:
        if _release_timer is not None:
            try:
                _release_timer.cancel()
            except Exception:
                pass
        _release_timer = None
        if _cap is not None:
            try:
                _cap.release()
            except Exception:
                pass
            _cap = None

def release_camera_later(delay=2.0):
    global _release_timer
    with _lock:
        if _release_timer is not None:
            _release_timer.cancel()
        _release_timer = threading.Timer(delay, release_camera_now)
        _release_timer.daemon = True
        _release_timer.start()

atexit.register(release_camera_now)
