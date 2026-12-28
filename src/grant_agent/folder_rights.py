"""Which folder a chat's rights hold for, and the one question before work with rights starts in another folder.

A chat that may change files or run commands may do that in its own folder. What it starts (a helper, a team, another
chat, an agent step of a routine) may only read in any other folder until the person allowed exactly that folder with
exactly that right. Every way in asks here, with the question ``session.new`` has always asked, so one yes counts for all
of them and a no as well. See ``ask`` for its key: the real folder, links followed and spelled as the disk spells it.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any


def right(mode: Any) -> str | None:
    """"workspace" or "full-access", what this permission mode lets an agent do beyond reading; None when it only reads.
    A name nobody knows counts as everything."""
    from .connected_sessions.program_rights import rank
    return {1: "workspace", 2: "full-access"}.get(rank(mode))


def spelled(folder: Any) -> Path:
    """The real folder, links followed, named as the disk names it: one folder has one answer, however it was typed."""
    path = Path(folder).expanduser().resolve()  # on Windows this gives the disk's own spelling
    if sys.platform == "darwin" and path.is_dir():
        import fcntl
        try:
            handle = os.open(path, os.O_RDONLY)
        except OSError:
            return path
        try:
            return Path(os.fsdecode(fcntl.fcntl(handle, fcntl.F_GETPATH, bytes(1024)).split(b"\0", 1)[0]))
        except OSError:
            return path
        finally:
            os.close(handle)
    return path


def _same(first: Path, second: Path) -> bool:
    try:
        return os.path.samefile(first, second)
    except OSError:
        return first == second


def _holds(own: Path, folder: Path) -> bool:
    from .caller_paths import _holds_home
    if _same(own, folder):
        return True
    # A chat in the home folder, above it or on a whole disk has no project: the folders in there are not its own.
    return not _holds_home(own) and any(_same(own, parent) for parent in folder.parents)


def _project_of_copy(root: Any, folder: Path) -> Path | None:
    """The same place in the project, for a folder in a copy that Neyvia made of it (a Git worktree of its own)."""
    if ".neyvia-worktrees" not in folder.parts:
        return None
    from .agent_cleanup import made_worktrees
    for row in made_worktrees(root).values():
        copy = Path(row["path"]).resolve()
        if copy.parent.parent.name == ".neyvia-worktrees" and (folder == copy or copy in folder.parents):
            return copy.parents[2] / folder.relative_to(copy)
    return None


def outside(root: Any, folder: Any, *own: Any) -> bool:
    """Whether ``folder`` is none of these own folders, nothing in them and no copy Neyvia made of them. Without a known
    own folder every folder is another one."""
    folder = spelled(folder)
    places = [spelled(place) for place in own if place]
    if any(_holds(place, folder) for place in places):
        return False
    source = _project_of_copy(root, folder)
    return source is None or not any(_holds(place, source) for place in places)


def turn_folder(broker: Any, session_id: str, now: Any) -> str | None:
    """The folder a chat's newest turn was started in, when the chat is still in it. Claude Code names the subfolder its shell
    last went to (``now``) as the chat's folder, and the project around it is still the chat's own. A chat that was moved
    somewhere else has left it."""
    try:
        root = ((broker.store.latest_many([session_id]) or {}).get(session_id) or {}).get("workspaceRoot")
    except Exception:  # noqa: BLE001 - an unknown folder is nobody's own
        return None
    return root if root and now and _holds(spelled(root), spelled(now)) else None


def ask(service: Any, folder: Any, mode: str, details: dict | None = None) -> dict | None:
    """None once the person allowed ``mode`` chats in this very folder; else the answer that a card waits, or their no."""
    place = str(spelled(folder))
    return service.require_approval("session:" + os.path.normcase(place) + ":" + mode, f"Approve {mode} chats in {place}",
                                    {**(details or {}), "folder": place})


def _routine_access() -> str | None:
    """The access of the routine whose step is calling now, or None."""
    from .neyvia_workflows import _NESTED, CALLING_ACCESS
    return None if _NESTED.get() is None else CALLING_ACCESS.get() or "read-only"


def asks_first(root: Any) -> bool:
    """Whether an agent without Full access calls. The person's own window and a chat with Full access are not asked."""
    if access := _routine_access():
        return access != "full-access"
    from .browser_site_policy import acting_agent
    from .caller_paths import chat_record
    from .cua_policy import FULL_ACCESS
    return acting_agent() and chat_record(root).get("permissionMode") not in FULL_ACCESS


def refuse_reader(root: Any) -> None:
    """A chat the person lets only read, or one in plan mode, makes no folder: not with a tool, and not with a yes from
    when it might write. A chat without a known mode, such as one of an outside program, is not judged here."""
    from .caller_paths import chat_record
    record = chat_record(root)
    mode = record.get("permissionMode")
    if mode == "ask":  # Codex's "Ask for approval": it may write after a yes, and Codex asks for its own commands
        raise ValueError("This chat asks the person before it changes files, and this tool does not ask. No folder was made. "
                         "Make it with your own command, so the person sees the question.")
    if mode and right(mode) is None and record.get("planApproved") is not True:  # "Start work on this plan?": they said yes
        raise ValueError("This chat may only read or plan just now, so no folder was made. Put the folder in your plan, or ask "
                         "the person to let this chat change files.")
