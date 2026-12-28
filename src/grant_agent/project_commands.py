"""What a project's own files ask Neyvia to run or use, such as a check in .neyvia/checks.json.

The project can be a stranger's download, and a worker can write the file too, so what stands there is a proposal: the
person approves the exact command once for that project. Neyvia then runs it whenever the project's checks run. Danger
mode answers this question like every other.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any

WAITING = ("Not run yet: this command comes from the project's own files, so Neyvia runs it only after you approve it. "
           "Your answer counts for this exact command in this project.")
DECLINED = "Not run: you declined this command."
QUESTION = "Run this project's own check in "
KEPT = " (your answer, yes or no, counts from now on)"


def saved(text: str | None) -> dict[str, Any]:
    """What a .neyvia settings file says; {} for a missing or damaged one."""
    try:
        value = json.loads(text or "")
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def brought_along(root: str | Path) -> bool:
    """Whether settings in this folder came with a project, rather than from the folder where Neyvia keeps its own."""
    from .native_access import is_own_folder, own_state_root
    # Not ui_command_bus.state_root: a file in the project, or a project in a temporary folder, would count as Neyvia's own.
    named = own_state_root() or os.environ.get("NEYVIA_UI_STATE_ROOT")
    return bool(named) and not is_own_folder(root)


def _folder_and_key(project: str | Path, command: str) -> tuple[str, str]:
    folder = os.path.normcase(os.path.realpath(str(project)))  # one project, whichever link leads to it
    return folder, "project-command:" + hashlib.sha256((folder + "\n" + command).encode("utf-8")).hexdigest()


def _card(folder: str, command: str, question: str) -> tuple[str, dict[str, str]]:
    shown = command if len(command) <= 500 else f"{command[:500]} ... and {len(command) - 500} more characters, see the details"
    return question + folder + KEPT + ": " + shown, {"project": folder, "command": command}


def approve(service: Any, project: str | Path, command: str, question: str = QUESTION) -> None:
    """The person set this themselves, in Neyvia: that is their approval. It is listed with their other answers."""
    folder, key = _folder_and_key(project, command)
    service.note_answer(key, *_card(folder, command, question))


def approved(service: Any, project: str | Path, command: str) -> bool:
    """Whether the person's yes for this command is there. Asks nothing."""
    return service.owner_bus().get("grant:" + _folder_and_key(project, command)[1], False) is True


def declined(service: Any, project: str | Path, command: str) -> bool:
    """Whether the person said no to this command. Asks nothing."""
    return bool(service.owner_bus().get("denied:" + _folder_and_key(project, command)[1], False))


def refusal(service: Any, project: str | Path, command: str, question: str = QUESTION,
            waiting: str = WAITING, declined: str = DECLINED) -> str | None:
    """Why this command may not run now, in plain words; None once the person approved it for this project."""
    folder, key = _folder_and_key(project, command)
    asked = service.require_approval(key, *_card(folder, command, question))
    if asked is None:
        return None
    return declined if asked.get("status") == "denied" else waiting
