import logging
import os
import sys
import threading
from logging.handlers import RotatingFileHandler


# =========================================================
# PATHS
# =========================================================

PROJECT_ROOT = os.path.abspath(
    os.path.join(
        os.path.dirname(__file__),
        ".."
    )
)

LOG_DIR = os.path.join(
    PROJECT_ROOT,
    "logs"
)

LOG_FILE = os.path.join(
    LOG_DIR,
    "jarvis.log"
)

ERROR_LOG_FILE = os.path.join(
    LOG_DIR,
    "errors.log"
)


# =========================================================
# LOG SETTINGS
# =========================================================

MAX_LOG_SIZE = 2 * 1024 * 1024  # 2 MB
BACKUP_COUNT = 3

_configured = False


# =========================================================
# CREATE FILE HANDLER
# =========================================================

def _make_file_handler(path, level):

    handler = RotatingFileHandler(
        path,
        maxBytes=MAX_LOG_SIZE,
        backupCount=BACKUP_COUNT,
        encoding="utf-8"
    )

    handler.setLevel(level)

    handler.setFormatter(
        logging.Formatter(
            (
                "%(asctime)s | "
                "%(levelname)s | "
                "%(name)s | "
                "%(message)s"
            ),
            datefmt="%Y-%m-%d %H:%M:%S"
        )
    )

    return handler


# =========================================================
# SETUP LOGGING
# =========================================================

def setup_logging():

    global _configured

    if _configured:
        return

    os.makedirs(
        LOG_DIR,
        exist_ok=True
    )

    root_logger = logging.getLogger()

    root_logger.setLevel(
        logging.INFO
    )

    # Prevent duplicate handlers
    root_logger.handlers.clear()


    # -----------------------------------------------------
    # NORMAL LOG FILE
    # -----------------------------------------------------

    root_logger.addHandler(
        _make_file_handler(
            LOG_FILE,
            logging.INFO
        )
    )


    # -----------------------------------------------------
    # ERROR-ONLY LOG FILE
    # -----------------------------------------------------

    root_logger.addHandler(
        _make_file_handler(
            ERROR_LOG_FILE,
            logging.ERROR
        )
    )


    # -----------------------------------------------------
    # TERMINAL WARNINGS / ERRORS
    # -----------------------------------------------------

    if sys.stdout is not None:

        console_handler = logging.StreamHandler(
            sys.stdout
        )

        console_handler.setLevel(
            logging.WARNING
        )

        console_handler.setFormatter(
            logging.Formatter(
                "%(levelname)s: %(message)s"
            )
        )

        root_logger.addHandler(
            console_handler
        )


    _configured = True


# =========================================================
# GET LOGGER
# =========================================================

def get_logger(name):

    setup_logging()

    return logging.getLogger(
        name
    )


# =========================================================
# GLOBAL CRASH HANDLER
# =========================================================

def install_global_exception_hooks():

    setup_logging()

    logger = logging.getLogger(
        "jarvis.crash"
    )


    # -----------------------------------------------------
    # MAIN THREAD CRASH
    # -----------------------------------------------------

    def handle_exception(
        exc_type,
        exc_value,
        exc_traceback
    ):

        if issubclass(
            exc_type,
            KeyboardInterrupt
        ):

            sys.__excepthook__(
                exc_type,
                exc_value,
                exc_traceback
            )

            return


        logger.critical(
            "Unhandled top-level exception",
            exc_info=(
                exc_type,
                exc_value,
                exc_traceback
            )
        )


    sys.excepthook = handle_exception


    # -----------------------------------------------------
    # BACKGROUND THREAD CRASH
    # -----------------------------------------------------

    if hasattr(
        threading,
        "excepthook"
    ):

        def handle_thread_exception(args):

            logger.critical(
                (
                    "Unhandled exception in "
                    "background thread: %s"
                ),
                getattr(
                    args.thread,
                    "name",
                    "unknown"
                ),
                exc_info=(
                    args.exc_type,
                    args.exc_value,
                    args.exc_traceback
                )
            )


        threading.excepthook = (
            handle_thread_exception
        )