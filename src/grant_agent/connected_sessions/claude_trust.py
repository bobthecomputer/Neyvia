"""Recognize Claude Code's startup folder-trust menu (never answered automatically), and pre-trust folders Neyvia creates
or the owner listed (trusted_folders)."""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path

from ..provider_state_io import write_private_text

TRUST_TOOL = "ClaudeFolderTrust"
_CHOICE = re.compile(r"(?P<selected>[>❯])?\s*(?P<label>No, exit|Yes, I trust this folder)")


@dataclass(frozen=True)
class TrustMenu:
    detail: str
    labels: tuple[str, ...]
    selected: int

    def keys(self, approve: bool) -> str:
        target = self.labels.index("Yes, I trust this folder" if approve else "No, exit")
        movement = "\x1b[B" if target > self.selected else "\x1b[A"
        return movement * abs(target - self.selected) + "\r"


def config_path() -> Path:
    custom = os.environ.get("CLAUDE_CONFIG_DIR")
    return Path(custom) / ".claude.json" if custom else Path.home() / ".claude.json"


def trust_folder(folder: str | Path, config: Path | None = None, *, accepted: bool = True) -> bool:
    """Mark a folder Neyvia created for the owner (a Parallel worktree) as trusted in Claude Code, or take that back.

    Sets only ``projects[<folder>].hasTrustDialogAccepted``; every other key is kept. Claude Code
    rewrites this file itself, so the write is re-read and retried once. False when it can't be done, and for a
    worktree of a project that brings its own permissions and that the person has not trusted in Claude Code.
    """
    from .. import proof_credential_guard
    if config is None and proof_credential_guard._INSTALLED and not os.environ.get("CLAUDE_CONFIG_DIR"):
        return False  # a proof never writes the owner's real Claude Code settings
    path = Path(os.path.realpath(config or config_path()))  # a link into the person's dotfiles stays a link
    key = str(Path(folder).resolve()).replace("\\", "/")
    for _ in range(2):
        try:
            data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        except (OSError, ValueError):
            return False  # never replace a file we can't read
        if not isinstance(data, dict):
            return False
        projects = data.setdefault("projects", {})
        if not isinstance(projects, dict):
            return False
        if ((projects.get(key) or {}).get("hasTrustDialogAccepted") is True) is accepted:
            return True
        from ..project_programs import loosens
        project = loosens(folder) if accepted else None
        if project and not any((projects.get(path.as_posix()) or {}).get("hasTrustDialogAccepted") is True
                               for path in (project, *project.parents)):
            return False  # its own list of allowed commands would count then, and the person never trusted this project
        projects[key] = {**(projects.get(key) if isinstance(projects.get(key), dict) else {}), "hasTrustDialogAccepted": accepted}
        temporary = path.with_name(f"{path.name}.neyvia-{os.getpid()}.tmp")
        try:
            write_private_text(temporary, json.dumps(data, indent=2))  # it holds the person's Claude account
            os.replace(temporary, path)
        except OSError:
            temporary.unlink(missing_ok=True)
            return False
        try:
            if ((json.loads(path.read_text(encoding="utf-8")).get("projects") or {}).get(key) or {}).get("hasTrustDialogAccepted") is accepted:
                return True
        except (OSError, ValueError):
            pass
    return False


def trust_menu(text: str) -> TrustMenu | None:
    # Output is bounded by the terminal owner. Use the latest complete startup frame.
    start = text.rfind("Quick safety check:")
    if start < 0:
        return None
    frame = text[start:]
    end = frame.find("Esc to cancel")
    if end < 0:
        return None
    if frame[end + len("Esc to cancel"):].strip():
        return None  # A later screen replaced this menu; never act on buffered history.
    frame = frame[:end + len("Esc to cancel")]
    if "Is this a project you created or one you trust?" not in frame or "Enter to confirm" not in frame:
        return None
    choices = list(_CHOICE.finditer(frame))
    labels = tuple(match.group("label") for match in choices)
    selected = [index for index, match in enumerate(choices) if match.group("selected")]
    if len(choices) != 2 or set(labels) != {"No, exit", "Yes, I trust this folder"} or len(selected) != 1:
        return None
    return TrustMenu(frame, labels, selected[0])
