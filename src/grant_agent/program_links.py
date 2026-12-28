"""Programs that somebody pointed Neyvia at, such as a linked Craft app: Neyvia starts them later, without another question.

The person's own window links a program freely. When an agent or a script chooses one, the person is asked once, with the
exact full path, before it runs for the first time. The yes counts for exactly that file: for a script, and for a program
outside the usual places for installed programs, also for its content. A link whose yes is missing, was taken back or
belongs to another file is no link. A program that Neyvia finds by itself, where programs are installed, needs no answer.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

KEY = "linked-program:"
WATCHED = "program-links:watched"  # since when a program that somebody links needs the person's yes
_COMPILED = (b"MZ", b"\x7fELF", b"\xfe\xed\xfa\xce", b"\xfe\xed\xfa\xcf", b"\xce\xfa\xed\xfe", b"\xcf\xfa\xed\xfe",
             b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf", b"\xbe\xba\xfe\xca")


def _own_root() -> str:
    from .native_access import own_state_root
    return own_state_root() or os.environ.get("NEYVIA_UI_STATE_ROOT") or ""


def _bus(root: Any) -> Any:
    """Where the person's answers are (as WorkspaceTools.owner_bus); None where no Neyvia of a person runs."""
    from .native_access import is_own_folder, own_state_root
    from .ui_command_bus import bus_for
    if not _own_root():
        return None
    return bus_for(Path(_own_root()) if own_state_root() or root is None or not is_own_folder(root) else Path(root))


def _name(path: Any) -> str:
    return os.path.normcase(os.path.realpath(str(path)))


def _installed(path: Any) -> bool:
    """A compiled program in a usual place for installed programs. An update may replace it there; a chat cannot."""
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA")
        places = [os.environ.get("ProgramFiles"), os.environ.get("ProgramFiles(x86)"), local and os.path.join(local, "Programs")]
    else:
        places = ["/Applications", str(Path.home() / "Applications"), "/usr", "/opt"]
    if not any(place and Path(_name(path)).is_relative_to(_name(place)) for place in places):
        return False
    with open(path, "rb") as handle:
        return handle.read(4).startswith(_COMPILED)


def _with_content(path: Any) -> str:
    with open(path, "rb") as handle:
        return _name(path) + "\n" + hashlib.file_digest(handle, "sha256").hexdigest()


def _identity(path: Any, project: Any = None) -> str:
    """What a yes for this program counts for: its place, and its content too where somebody else could change it."""
    return _name(path) if _installed(path) and not (project and Path(_name(path)).is_relative_to(_name(project))) else _with_content(path)


def _key(files: list[str]) -> str:
    return KEY + hashlib.sha256(json.dumps(sorted(files)).encode("utf-8", "surrogatepass")).hexdigest()


def _card(programs: list[str]) -> tuple[str, dict[str, Any]]:
    from .project_commands import KEPT
    which = "this program" if len(programs) == 1 else "these programs"
    return f"Let Neyvia start {which} whenever a chat uses it" + KEPT + ": " + ", ".join(programs), {"programs": programs}


def allowed(root: Any, row: dict[str, Any], program: Any) -> bool:
    """Whether Neyvia may start this program of a saved link: the person's yes is there and still means this file."""
    from .neyvia_workspace_tools import danger_mode
    bus = _bus(root)
    if bus is None or not bus.get(WATCHED, False) or danger_mode(bus.root):
        return True
    try:
        files = row.get("approved")
        if not isinstance(files, list) or not all(isinstance(file, str) for file in files):
            files = [_identity(program)]  # linked before Neyvia asked: each program has an answer of its own (watch)
        if bus.get("grant:" + _key(files), False) is not True:
            return False
        return _name(program) in files and _installed(program) or _with_content(program) in files
    except OSError:
        return False


def ask(root: Any, programs: list[Any]) -> tuple[list[str], dict[str, Any] | None]:
    """(what the link must remember about the answer, why these programs may not be started yet or None). Call it before
    any of them runs."""
    bus = _bus(root)
    if bus is None or not bus.get(WATCHED, False):
        return [], None
    from .browser_site_policy import current_chat
    from .caller_paths import chat_folder
    from .local_caller import ASKED_BY_PERSON
    from .neyvia_workspace_tools import workspace_for
    service = workspace_for(Path(root or _own_root()))
    paths = [os.path.realpath(str(program)) for program in programs]
    files = [_identity(path, chat_folder(service.bus.root)) for path in paths]
    if ASKED_BY_PERSON.get() is True and not current_chat():
        service.note_answer(_key(files), *_card(paths))
        return files, None
    refused = service.require_approval(_key(files), *_card(paths), title="A chat wants to link a program")
    if refused is None:
        return files, None
    if refused.get("status") == "denied":
        return files, {**refused, "error": "Not linked: the person declined to let Neyvia start " + ", ".join(paths) + "."}
    return files, {**refused, "programs": paths, "message": "Not linked yet: Neyvia asks the person whether it may start "
                   + ", ".join(paths) + ". After a yes, make the same call again."}


def watch(service: Any) -> None:
    """At the start of the service: from now on a program that somebody links needs the person's yes. Those that are linked
    already were in use and stay so; each is listed with the person's answers, where it can be taken back."""
    from .craft_apps import linked_programs
    bus = service.owner_bus()
    if bus.get(WATCHED, False):
        return
    for program in linked_programs(service.bus.root):
        try:
            service.note_answer(_key([_identity(program)]), *_card([os.path.realpath(program)]))
        except OSError:
            continue  # it cannot be read, so it could not be started either
    bus.put(WATCHED, True)
