import json
import os
import time
from pathlib import Path

try:
    from .logger_config import get_logger
    logger = get_logger(__name__)
except Exception:
    import logging
    logger = logging.getLogger(__name__)


PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "data"
NOTES_FILE = DATA_DIR / "notes.json"
TODOS_FILE = DATA_DIR / "todos.json"


def _atomic_write(path, data):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    temp = Path(str(path) + ".tmp")
    with open(temp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(temp, path)


def _load_list(path):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except Exception:
        logger.exception("Could not read %s", path.name)
        return []


def _clean_text(text):
    return " ".join(str(text or "").strip().split())


def add_note(text):
    text = _clean_text(text)
    if not text:
        return "Tell me what note you want to save."
    notes = _load_list(NOTES_FILE)
    notes.append({"text": text, "created_at": time.time()})
    try:
        _atomic_write(NOTES_FILE, notes)
        return "Note saved."
    except Exception:
        logger.exception("Could not save note")
        return "I could not save that note."


def list_notes():
    notes = _load_list(NOTES_FILE)
    if not notes:
        return "You do not have any saved notes."
    lines = [f"You have {len(notes)} note" + ("s:" if len(notes) != 1 else ":")]
    for index, note in enumerate(notes, start=1):
        lines.append(f"{index}. {note.get('text', '')}")
    return "\n".join(lines)


def delete_note(number):
    notes = _load_list(NOTES_FILE)
    try:
        index = int(number) - 1
    except Exception:
        return "Tell me the note number to delete."
    if index < 0 or index >= len(notes):
        return "That note number does not exist."
    removed = notes.pop(index)
    try:
        _atomic_write(NOTES_FILE, notes)
        return f"Deleted note {index + 1}: {removed.get('text', '')}"
    except Exception:
        logger.exception("Could not delete note")
        return "I could not delete that note."


def add_todo(text):
    text = _clean_text(text)
    if not text:
        return "Tell me what you want to add to your to-do list."
    todos = _load_list(TODOS_FILE)
    todos.append({"text": text, "done": False, "created_at": time.time()})
    try:
        _atomic_write(TODOS_FILE, todos)
        return "Added to your to-do list."
    except Exception:
        logger.exception("Could not save to-do")
        return "I could not add that to your to-do list."


def list_todos():
    todos = _load_list(TODOS_FILE)
    if not todos:
        return "Your to-do list is empty."
    lines = [f"You have {len(todos)} to-do item" + ("s:" if len(todos) != 1 else ":")]
    for index, todo in enumerate(todos, start=1):
        state = "Done" if todo.get("done") else "Pending"
        lines.append(f"{index}. {todo.get('text', '')} — {state}")
    return "\n".join(lines)


def complete_todo(number):
    todos = _load_list(TODOS_FILE)
    try:
        index = int(number) - 1
    except Exception:
        return "Tell me the to-do number to complete."
    if index < 0 or index >= len(todos):
        return "That to-do number does not exist."
    if todos[index].get("done"):
        return f"To-do {index + 1} is already complete."
    todos[index]["done"] = True
    todos[index]["completed_at"] = time.time()
    try:
        _atomic_write(TODOS_FILE, todos)
        return f"Completed to-do {index + 1}: {todos[index].get('text', '')}"
    except Exception:
        logger.exception("Could not complete to-do")
        return "I could not update that to-do item."


def delete_todo(number):
    todos = _load_list(TODOS_FILE)
    try:
        index = int(number) - 1
    except Exception:
        return "Tell me the to-do number to remove."
    if index < 0 or index >= len(todos):
        return "That to-do number does not exist."
    removed = todos.pop(index)
    try:
        _atomic_write(TODOS_FILE, todos)
        return f"Removed to-do {index + 1}: {removed.get('text', '')}"
    except Exception:
        logger.exception("Could not remove to-do")
        return "I could not remove that to-do item."
