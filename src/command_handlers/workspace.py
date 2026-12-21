"""Content search, workspace/file ops, clipboard, window control, and notes/to-do."""
from __future__ import annotations

import re
from ..app_intelligence import format_app_inventory_status, list_known_apps, refresh_app_inventory_async
from ..clipboard_control import clear_clipboard, read_clipboard, write_clipboard
from ..config_loader import get_assistant_name, load_app_aliases
from ..content_intelligence import build_content_index_async, content_index_status, format_content_search
from ..file_manager import close_known_folder, close_search_result, get_index_status, list_recent_files, open_recent_file, start_index_build
from ..file_operations import copy_reference, create_file, create_folder, move_reference, rename_reference, request_delete_reference
from ..laptop_awareness import format_awareness_status, refresh_laptop_awareness
from ..notes_todo_control import add_note, add_todo, complete_todo, delete_note, delete_todo, list_notes, list_todos
from ..security_response import cancel_pending_security_action
from ..target_resolver import format_target_resolution
from ..window_control import focus_window, list_open_windows, maximize_window, minimize_window, restore_window

def handle_workspace_commands(command: str, raw_command: str, cmd=None):
    if cmd is None:
        from .. import commands as cmd
    _canonical_window_target = cmd._canonical_window_target
    _configured_app_targets = cmd._configured_app_targets
    find_only = cmd.find_only
    open_search_result = cmd.open_search_result
    open_target = cmd.open_target
    window_target_action = cmd.window_target_action

    # =====================================================
    # V16.0-V16.3 - LAPTOP / APP / CONTENT INTELLIGENCE
    # =====================================================

    if command in {
        "laptop awareness",
        "laptop awareness status",
        "system awareness",
        f"{get_assistant_name().lower()} awareness status",
        "what do you know about this laptop",
    }:
        return format_awareness_status(refresh_apps=False)

    if command in {
        "refresh laptop awareness",
        "refresh system awareness",
        "update laptop awareness",
    }:
        return refresh_laptop_awareness()

    if command in {
        "application intelligence status",
        "app intelligence status",
        "apps intelligence status",
    }:
        return format_app_inventory_status()

    if command in {
        "refresh application intelligence",
        "refresh app intelligence",
        "update app intelligence",
        "scan installed apps",
    }:
        return refresh_app_inventory_async()

    if command in {
        "show known apps",
        "list known apps",
        "show discovered apps",
        # V16.3.1 narrow, harmless STT recoveries observed on the real laptop.
        # These phrases only list local app inventory; they never launch anything.
        "show non apps",
        "show no apps",
        "show now nips",
        "so now apps",
        "so known apps",
        "no apps",
    }:
        return list_known_apps(20)

    if command in {
        "build content index",
        "rebuild content index",
        "refresh content index",
        "index document contents",
        "index file contents",
    }:
        return build_content_index_async(force=command.startswith("rebuild"))

    if command in {
        "content index status",
        "content intelligence status",
        "document index status",
    }:
        return content_index_status()

    # V16.3.2 Resolver Consolidation: diagnostic target phrases now infer
    # explicit type words (folder/file/app/window) inside target_resolver.
    resolver_debug = re.fullmatch(
        r"(?:resolve|debug|test)\s+(?:the\s+)?target\s+(.+)",
        command,
    )
    if resolver_debug:
        return format_target_resolution(resolver_debug.group(1).strip())

    # V16.3.5 - explicit Jarvis/project content scope. Project source/log text
    # is opt-in so default "search my files" results stay focused on the
    # user's personal/non-project documents.
    project_alias_pattern = "|".join(
        re.escape(str(alias).lower())
        for alias in load_app_aliases()["project_name_aliases"]
    )
    project_content_patterns = (
        rf"(?:find|search|locate)\s+(?:in\s+)?(?:the\s+)?(?:{project_alias_pattern}\s+)?project\s+(?:files?\s+)?for\s+(.+)",
        r"(?:find|search|locate)\s+(?:my\s+)?code\s+for\s+(.+)",
        rf"(?:find|search)\s+(?:inside|within)\s+(?:the\s+)?{project_alias_pattern}\s+project\s+(?:for\s+)?(.+)",
    )
    for pattern in project_content_patterns:
        match = re.fullmatch(pattern, command)
        if match and match.group(1).strip():
            return format_content_search(match.group(1).strip(), limit=5, scope="project")

    # Deterministic local-content search.  These patterns run before ordinary
    # filename search so "which PDF contains Maxwell equations" is answered
    # from indexed file contents rather than being sent to the conversational AI.
    pdf_content_patterns = (
        # Natural local-content phrasing used during V16 typed testing.
        # Keep this deterministic and ahead of browser/web search.
        r"(?:find|search|locate)\s+(?:my\s+)?pdfs?\s+for\s+(.+)",
        r"(?:find|search|locate)\s+(?:my\s+)?pdfs?\s+(?:that\s+)?(?:contain|contains|containing|with|about)\s+(.+)",
        r"which\s+pdf\s+(?:contains|has|mentions)\s+(.+)",
    )
    for pattern in pdf_content_patterns:
        match = re.fullmatch(pattern, command)
        if match and match.group(1).strip():
            return format_content_search(
                match.group(1).strip(),
                limit=5,
                extensions={".pdf"},
            )

    content_patterns = (
        # "search my files for X" must always mean LOCAL document contents,
        # never a Google/web search. This exact phrase exposed a V16.3.3
        # routing gap on the real laptop.
        r"(?:find|search|locate)\s+(?:in\s+)?(?:my\s+)?(?:files?|documents?)\s+for\s+(.+)",
        r"(?:find|search|locate)\s+(?:my\s+)?(?:files?|documents?|pdfs?)\s+(?:that\s+)?(?:contain|contains|containing|with|about)\s+(.+)",
        r"(?:find|search)\s+(?:inside|within)\s+(?:my\s+)?(?:files?|documents?)\s+(?:for\s+)?(.+)",
        r"which\s+(?:file|document|pdf)\s+(?:contains|has|mentions)\s+(.+)",
        r"where\s+is\s+(.+?)\s+(?:written|mentioned)\s+in\s+(?:my\s+)?files",
        r"search\s+(?:my\s+)?file\s+contents\s+(?:for\s+)?(.+)",
        r"search\s+(?:my\s+)?document\s+contents\s+(?:for\s+)?(.+)",
    )
    for pattern in content_patterns:
        match = re.fullmatch(pattern, command)
        if match and match.group(1).strip():
            return format_content_search(match.group(1).strip(), limit=5)

    # =====================================================
    # PHASE 2A - FILE / WORKSPACE CONTROL
    # =====================================================

    if command in {
        "build file index",
        "rebuild file index",
        "refresh file index",
        "update file index",
        "index my files",
    }:
        return start_index_build(background=True)

    if command in {
        "file index status",
        "file search status",
        "index status",
    }:
        return get_index_status()

    result_match = re.fullmatch(
        r"(?:open|select)\s+(?:result|option)\s+(\d+)",
        command,
    )
    if result_match:
        return open_search_result(result_match.group(1))

    close_result_match = re.fullmatch(
        r"(?:close|dismiss)\s+(?:result|option)\s+(\d+)",
        command,
    )
    if close_result_match:
        return close_search_result(close_result_match.group(1))

    for project_alias in load_app_aliases()["project_folder_aliases"]:
        if command in {
            f"close {project_alias}",
            f"{project_alias} band karo",
        }:
            return close_known_folder(str(project_alias))

    if command in {
        "recent files",
        "show recent files",
        "list recent files",
        "latest files",
        "my recent files",
    }:
        return list_recent_files(5)

    recent_open = re.fullmatch(
        r"open\s+(?:my\s+)?recent\s+file(?:\s+(\d+))?",
        command,
    )
    if recent_open:
        return open_recent_file(recent_open.group(1) or 1)

    # Explicit local search must run BEFORE browser search routing.
    # This avoids "search file X" being consumed as a Google search.
    # "find and open" is checked first so it is not swallowed by the
    # more general "find ..." pattern below.
    open_search = re.fullmatch(
        r"^(?:find\s+and\s+open|locate\s+and\s+open)\s+(?:my\s+)?(.+)$",
        command,
    )
    if open_search:
        return open_target(open_search.group(1).strip(), expected_type="any")

    computer_search = re.fullmatch(
        r"^(?:find|search|locate)\s+(?:(?:in|on)\s+)?(?:my\s+)?"
        r"(?:computer|pc|laptop)(?:\s+(?:for|about))?\s+(.+)$",
        command,
    )
    if computer_search:
        target = computer_search.group(1).strip()
        if target:
            return find_only(target, kind="any", limit=5)

    local_search_patterns = (
        (r"^(?:find|search|locate)\s+(?:my\s+)?file\s+(.+)$", "file"),
        (r"^(?:find|search|locate)\s+(?:my\s+)?folder\s+(.+)$", "folder"),
        (r"^(?:find|locate)\s+(?:my\s+)?(.+)$", "any"),
    )
    for pattern, kind in local_search_patterns:
        match = re.fullmatch(pattern, command)
        if match:
            target = match.group(1).strip()
            if target:
                return find_only(target, kind=kind, limit=5)

    # =====================================================
    # PHASE 2A - CLIPBOARD
    # =====================================================

    if command in {
        "read clipboard",
        "show clipboard",
        "what is in clipboard",
        "what's in clipboard",
        "clipboard me kya hai",
        "clipboard mein kya hai",
        "clipboard kya hai",
    }:
        return read_clipboard()

    if command in {
        "clear clipboard",
        "empty clipboard",
        "clipboard clear kar",
        "clipboard clear karo",
    }:
        return clear_clipboard()

    clipboard_text = None
    match = re.fullmatch(r"copy\s+(.+?)\s+to\s+clipboard", command)
    if match:
        clipboard_text = match.group(1).strip()
    else:
        match = re.fullmatch(r"copy\s+to\s+clipboard\s+(.+)", command)
        if match:
            clipboard_text = match.group(1).strip()
    if clipboard_text:
        return write_clipboard(clipboard_text)

    # =====================================================
    # PHASE 2A / V11 - WINDOW CONTROL FAST PATH
    # =====================================================

    if command in {
        "list windows",
        "show open windows",
        "show windows",
        "open windows",
        "which windows are open",
    }:
        return list_open_windows()

    # Bare names of the two high-frequency apps mean "bring the already
    # open app forward". They do not launch a missing application.
    if command in _configured_app_targets():
        return focus_window(
            _canonical_window_target(command)
        )

    window_actions = (
        ("minimize", minimize_window),
        ("minimise", minimize_window),
        ("maximize", maximize_window),
        ("maximise", maximize_window),
        ("restore", restore_window),
        ("focus", focus_window),
    )

    for prefix, func in window_actions:
        if command == prefix:
            return func("current")
        if command.startswith(prefix + " "):
            target = command[len(prefix):].strip()
            normalized_action = {
                "minimise": "minimize",
                "maximise": "maximize",
            }.get(prefix, prefix)
            return window_target_action(normalized_action, target)

    # Natural spoken order: "chrome minimise" / "VS Code maximize".
    suffix_window_action = re.fullmatch(
        r"(.+?)\s+(minimize|minimise|maximize|maximise|restore|focus)",
        command,
    )
    if suffix_window_action:
        target = suffix_window_action.group(1).strip()
        action = suffix_window_action.group(2)
        normalized_action = {
            "minimise": "minimize",
            "maximise": "maximize",
        }.get(action, action)
        return window_target_action(normalized_action, target)

    # English switch forms. "to <app>" is accepted only for known apps;
    # keeping it bounded prevents normal conversational fragments from being
    # treated as window commands.
    switch_match = re.fullmatch(
        r"(?:switch(?:\s+to)?|go\s+to|focus(?:\s+on)?|bring\s+up)\s+(.+)",
        command,
    )
    if switch_match:
        target = switch_match.group(1).strip()
        return window_target_action("switch", target)

    to_known_match = re.fullmatch(r"to\s+(.+)", command)
    if to_known_match:
        raw_target = re.sub(r"\s+", " ", to_known_match.group(1).strip())
        if raw_target in _configured_app_targets():
            return focus_window(
                _canonical_window_target(raw_target)
            )

    # Common Hinglish order while Jarvis itself still replies in English.
    hinglish_switch = re.fullmatch(
        r"(.+?)\s+(?:pe|par|per)\s+switch(?:\s+(?:kar|karo|kar\s+de|kar\s+do))?",
        command,
    )
    if hinglish_switch:
        raw_target = re.sub(r"\s+", " ", hinglish_switch.group(1).strip())
        if len(raw_target) >= 3:
            return window_target_action("switch", raw_target)

    trailing_switch = re.fullmatch(
        r"(.+?)\s+switch(?:\s+(?:kar|karo|kar\s+de|kar\s+do))?",
        command,
    )
    if trailing_switch:
        raw_target = re.sub(r"\s+", " ", trailing_switch.group(1).strip())
        if len(raw_target) >= 3:
            return window_target_action("switch", raw_target)

    # =====================================================
    # PHASE 2B - NOTES / TO-DO
    # =====================================================

    if command in {
        "show notes", "list notes", "read notes", "my notes",
        "notes dikhao", "notes batao",
    }:
        return list_notes()

    note_delete = re.fullmatch(
        r"(?:delete|remove)\s+note\s+(\d+)",
        command,
    )
    if note_delete:
        return delete_note(note_delete.group(1))

    note_add_patterns = (
        r"(?:add|save)\s+(?:a\s+)?note\s+(.+)",
        r"note\s+down\s+(.+)",
        r"note\s+(?:kar|save)\s+(?:lo|do|kar)?\s*(.+)",
        # Natural shorthand: "note phase two is working".
        # List/read forms are handled above, so this does not consume
        # "show notes" or "read notes".
        r"note\s+(.+)",
    )
    for pattern in note_add_patterns:
        match = re.fullmatch(pattern, command)
        if match and match.group(1).strip():
            return add_note(match.group(1).strip())

    if command in {
        "show todo", "show todos", "show todo list", "show to do list",
        "list todo", "list todos", "list todo list", "my todo list",
        "my to do list", "todo list", "to do list",
        # Narrow ASR recoveries for spoken "show todo list".
        "so todo list", "so to do list",
        "s h o w todo list", "s h o w to do list",
    }:
        return list_todos()

    todo_complete = re.fullmatch(
        r"(?:complete|finish|done|mark\s+done)\s+(?:todo|to\s+do)(?:\s+item)?\s+(\d+)",
        command,
    )
    if todo_complete:
        return complete_todo(todo_complete.group(1))

    todo_delete = re.fullmatch(
        r"(?:delete|remove)\s+(?:todo|to\s+do)(?:\s+item)?\s+(\d+)",
        command,
    )
    if todo_delete:
        return delete_todo(todo_delete.group(1))

    todo_add = re.fullmatch(
        # "ek todo ..." is a common Hinglish/ASR rendering of
        # "add one todo ...".  Keep the recovery local to a sentence
        # that immediately contains the word todo/to-do.
        r"(?:add|save|ek)\s+(?:a\s+)?(?:todo|to\s+do)(?:\s+item)?\s+(.+)",
        command,
    )
    if todo_add:
        return add_todo(todo_add.group(1).strip())

    # =====================================================
    # PHASE 2B - SAFE FILE OPERATIONS
    # =====================================================

    # Create folder/file. If no location is said, Desktop is the safe
    # default because it is visible and easy to undo manually.
    #
    # Natural polite forms are accepted as well, for example:
    #   "can you create a folder named PythonLearning in E drive"
    #   "create a folder E:\\PythonLearning"
    #
    # A request that omits the name is handled deterministically with a
    # useful prompt instead of falling through to the conversational router.
    create_missing_name = re.fullmatch(
        r"(?:please\s+)?(?:(?:can|caan|could|would|will)\s+you\s+)?"
        r"(?:create|make)\s+(?:a\s+)?(folder|file)",
        raw_command,
        flags=re.IGNORECASE,
    )
    if create_missing_name:
        kind = create_missing_name.group(1).lower()
        return (
            f"Tell me the {kind} name and where to create it, for example "
            f"create a {kind} named PythonLearning in E drive."
        )

    # Destination-before-name phrasing, for example:
    #   "create a folder in e drive named ayush documents"
    #   "make a file on desktop called notes"
    create_location_first = re.fullmatch(
        r"(?:please\s+)?(?:(?:can|caan|could|would|will)\s+you\s+)?"
        r"(?:create|make)\s+(?:a\s+)?(folder|file)\s+"
        r"(?:on|in)\s+(desktop|downloads|documents|pictures|videos|music|e\s+drive|e:\\?)\s+"
        r"(?:called|named)\s+(.+)",
        raw_command,
        flags=re.IGNORECASE,
    )
    if create_location_first:
        kind = create_location_first.group(1).lower()
        location = create_location_first.group(2).strip()
        name = create_location_first.group(3).strip()
        if kind == "folder":
            return create_folder(name, location)
        return create_file(name, location)

    create_match = re.fullmatch(
        # Allow harmless ASR punctuation after "folder/file", e.g.
        # "create folder, jarvis test on desktop".
        r"(?:please\s+)?(?:(?:can|caan|could|would|will)\s+you\s+)?"
        r"(?:create|make)\s+(?:a\s+)?(folder|file)[\s,;:-]+"
        r"(?:called\s+|named\s+)?(.+?)"
        r"(?:\s+(?:on|in)\s+(desktop|downloads|documents|pictures|videos|music|e\s+drive|e:\\?))?",
        raw_command,
        flags=re.IGNORECASE,
    )
    if create_match:
        kind = create_match.group(1).lower()
        name = create_match.group(2).strip()
        location = (create_match.group(3) or "desktop").strip()
        if kind == "folder":
            return create_folder(name, location)
        return create_file(name, location)

    # Hinglish: "desktop pe test folder bana"
    create_hi = re.fullmatch(
        r"(desktop|downloads|documents|pictures|videos|music|e\s+drive)\s+(?:pe|par|mein|me)\s+(.+?)\s+(folder|file)\s+(?:bana|banao|bana\s+de|bana\s+do)",
        command,
    )
    if create_hi:
        location = create_hi.group(1).strip()
        name = create_hi.group(2).strip()
        kind = create_hi.group(3)
        if kind == "folder":
            return create_folder(name, location)
        return create_file(name, location)

    rename_match = re.fullmatch(
        r"rename\s+(.+?)\s+to\s+(.+)",
        command,
    )
    if rename_match:
        return rename_reference(rename_match.group(1).strip(), rename_match.group(2).strip())

    rename_hi = re.fullmatch(
        r"(.+?)\s+ka\s+naam\s+(.+?)\s+(?:kar|kar\s+do|kar\s+de)",
        command,
    )
    if rename_hi:
        return rename_reference(rename_hi.group(1).strip(), rename_hi.group(2).strip())

    copy_match = re.fullmatch(
        r"copy\s+(.+?)\s+to\s+(.+)",
        command,
    )
    if copy_match:
        return copy_reference(copy_match.group(1).strip(), copy_match.group(2).strip())

    move_match = re.fullmatch(
        r"move\s+(.+?)\s+to\s+(.+)",
        command,
    )
    if move_match:
        return move_reference(move_match.group(1).strip(), move_match.group(2).strip())

    # Polite/natural delete phrasing. The file-operations layer still asks
    # for explicit confirmation and uses the Recycle Bin.
    delete_polite = re.fullmatch(
        r"(?:please\s+)?(?:(?:can|caan|could|would|will)\s+you\s+)?"
        r"(?:delete|remove)\s+(.+)",
        raw_command,
        flags=re.IGNORECASE,
    )
    if delete_polite:
        reference = delete_polite.group(1).strip()
        if reference.lower() in {"folder", "a folder", "file", "a file"}:
            kind = "folder" if "folder" in reference.lower() else "file"
            return f"Tell me which {kind} you want to delete."
        cancel_pending_security_action()
        return request_delete_reference(reference)

    delete_match = re.fullmatch(
        r"(?:delete|remove)\s+(.+)",
        command,
    )
    if delete_match:
        cancel_pending_security_action()
        return request_delete_reference(delete_match.group(1).strip())

    delete_hi = re.fullmatch(
        r"(.+?)\s+(?:delete|remove)\s+(?:kar|karo|kar\s+do|kar\s+de)",
        command,
    )
    if delete_hi:
        cancel_pending_security_action()
        return request_delete_reference(delete_hi.group(1).strip())

    return None
