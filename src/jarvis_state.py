import json
import os
import threading
import time


# =================================================
# JARVIS STATES
# =================================================

STANDBY = "STANDBY"
LISTENING = "LISTENING"
PROCESSING = "PROCESSING"
EXECUTING = "EXECUTING"
SPEAKING = "SPEAKING"
ERROR = "ERROR"
OFFLINE = "OFFLINE"


# =================================================
# SHARED STATE FILE
# Used so Jarvis and HUD can run in separate processes
# and still see the same current state.
# =================================================

PROJECT_ROOT = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        ".."
    )
)

DATA_DIR = os.path.join(
    PROJECT_ROOT,
    "data"
)

STATE_FILE = os.path.join(
    DATA_DIR,
    "jarvis_state.json"
)

os.makedirs(
    DATA_DIR,
    exist_ok=True
)


# =================================================
# STATE MANAGER
# =================================================

class JarvisState:

    def __init__(self):

        self._lock = threading.RLock()

        self._state = STANDBY
        self._message = "Jarvis is ready."
        self._updated_at = time.time()

        self._listeners = []

        # Do NOT overwrite an existing state file.
        if not os.path.exists(STATE_FILE):

            self._write_state_file(
                self._state,
                self._message,
                self._updated_at
            )

        else:

            self._load_from_file()


    # =================================================
    # WRITE SHARED STATE
    # =================================================

    def _write_state_file(
        self,
        state,
        message,
        updated_at
    ):

        data = {
            "state": state,
            "message": message,
            "updated_at": updated_at
        }

        temp_file = (
            STATE_FILE
            + f".{os.getpid()}.tmp"
        )

        try:

            with open(
                temp_file,
                "w",
                encoding="utf-8"
            ) as file:

                json.dump(
                    data,
                    file,
                    ensure_ascii=False,
                    indent=2
                )

            os.replace(
                temp_file,
                STATE_FILE
            )

        except Exception as e:

            print(
                "Jarvis State File Error:",
                e
            )

            try:

                if os.path.exists(temp_file):

                    os.remove(temp_file)

            except Exception:
                pass


    # =================================================
    # READ SHARED STATE
    # =================================================

    def _load_from_file(self):

        try:

            with open(
                STATE_FILE,
                "r",
                encoding="utf-8"
            ) as file:

                data = json.load(file)

            self._state = data.get(
                "state",
                self._state
            )

            self._message = data.get(
                "message",
                self._message
            )

            self._updated_at = data.get(
                "updated_at",
                self._updated_at
            )

            return True

        except Exception:

            return False


    # =================================================
    # CHANGE STATE
    # =================================================

    def set(
        self,
        state,
        message=""
    ):

        with self._lock:

            self._state = state
            self._message = message
            self._updated_at = time.time()

            self._write_state_file(
                self._state,
                self._message,
                self._updated_at
            )

            listeners = list(
                self._listeners
            )

        # Notify same-process listeners.
        for callback in listeners:

            try:

                callback(
                    self._state,
                    self._message
                )

            except Exception as e:

                print(
                    "Jarvis State Listener Error:",
                    e
                )


    # =================================================
    # GET CURRENT STATE
    # =================================================

    def get(self):

        with self._lock:

            # Refresh from shared file first.
            self._load_from_file()

            return {
                "state": self._state,
                "message": self._message,
                "updated_at": self._updated_at
            }


    # =================================================
    # SAME-PROCESS SUBSCRIBERS
    # =================================================

    def subscribe(
        self,
        callback
    ):

        with self._lock:

            if callback not in self._listeners:

                self._listeners.append(
                    callback
                )


    def unsubscribe(
        self,
        callback
    ):

        with self._lock:

            if callback in self._listeners:

                self._listeners.remove(
                    callback
                )


# =================================================
# GLOBAL STATE INSTANCE
# =================================================

jarvis_state = JarvisState()


# =================================================
# HELPERS
# =================================================

def set_state(
    state,
    message=""
):

    jarvis_state.set(
        state,
        message
    )


def get_state():

    return jarvis_state.get()


def subscribe(
    callback
):

    jarvis_state.subscribe(
        callback
    )


def unsubscribe(
    callback
):

    jarvis_state.unsubscribe(
        callback
    )