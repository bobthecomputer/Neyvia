"""Move the current project-less conversation into a new project without losing its identity."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from .platform_config import default_projects_folder


def _is_link(path):
    """A symlink, or a Windows directory junction (made without admin rights, and not a symlink to pathlib)."""
    return path.is_symlink() or path.is_junction()


def _has_link(folder):
    """Stop at the first link instead of walking through it."""
    for top, folders, files in os.walk(folder):
        if any(_is_link(Path(top) / name) for name in folders + files):
            return True
    return False


def copy_files(source, target):
    """Never follow a link out of a private chat or overwrite a destination."""
    source, target = Path(source), Path(target)
    if _has_link(source):
        raise ValueError("This chat contains a file link. Move that link yourself before making a project.")
    # The private original is retained, including in the event of a partial copy failure.
    shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns(".agent_control", ".neyvia"))

    if _has_link(target):
        raise ValueError("A file link appeared while copying. The original chat is kept; choose a new destination after removing the link.")

def promote(service, identity, args):
    """Host-side implementation. Caller identity is resolved by make_project, never model arguments."""
    from .connected_sessions.projectless import owns
    broker = service.broker()
    with service.lock:
        saved = service.bus.get("sessions", {}).get(identity, {})
        previous = saved.get("madeProject")
        target = target_for(service, args)
        name = target.name
        if previous:
            if previous["path"] != str(target):
                raise ValueError("This chat already has a project. Its files have not been moved again.")
            return {"ok": True, **previous, "replayed": True}
        summary = broker.require_summary(identity)
        if not owns(service.bus.root, summary.cwd):
            raise ValueError("Make a project is for a chat started with No project. This chat already has a working folder.")
        if target.exists() or target.is_symlink():
            raise ValueError("That folder already exists. Choose a new name so no files are overwritten.")
        source = Path(summary.cwd)
        if target.is_relative_to(source) or source.is_relative_to(target):
            raise ValueError("Choose a project folder outside this chat's private file home.")
        if args.get("git"):
            from .subprocess_utils import git_missing
            if missing := git_missing():
                raise ValueError(missing)  # before the copy: half a project would only say that the folder already exists
        target.parent.mkdir(parents=True, exist_ok=True)
        copy_files(source, target)
        if args.get("git"):
            from .subprocess_utils import hidden_windows_subprocess_kwargs
            subprocess.run(["git", "init", str(target)], check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
        marker = {"name": name, "path": str(target)}
        # Register the project before publishing the new placement. The broker's saved executionFolder
        # applies to every next send (all adapters accept cwd when resuming the same conversation).
        service.bus.update("projects", {str(target): marker})
        receipt = {"id": identity, "path": str(target), "previousFolder": str(source), "copied": True,
                   "message": "Your project is ready. This conversation continues in it on the next message. The original files are kept in the private chat folder."}
        service.bus.update("sessions", {identity: {**saved, "project": str(target), "executionFolder": str(target), "madeProject": receipt}})
        broker._publish({"type": "session.updated", "session": {**summary.public(), "cwd": str(target), "project": str(target)}})
        service.bus.emit("session.moved", {"id": identity, "project": str(target), "folder": str(target)})
        return {"ok": True, **receipt}


def current_chat(service, scope=None):
    from .native_spawn_contracts import SPAWN_PARENT
    from .chat_work import CALLER_CHAT
    from .connected_sessions.registry import parse_session_id
    caller = CALLER_CHAT.get()
    if caller:
        from .connected_sessions.claude_items import session_identity
        identity = session_identity(caller)
    else:
        identity = str(SPAWN_PARENT.get() or scope or "")
        if identity.startswith(("http-owner:", "claude-")):
            identity = ""
    if not identity:
        raise ValueError("This tool needs a chat connected to Neyvia. Open the chat in Neyvia and ask there.")
    if identity.startswith("codex-run:"):
        identity = str(service.broker().get_run(identity.removeprefix("codex-run:")).get("sessionId") or "")
        if not identity:
            raise ValueError("This chat is still starting. Ask again when its first message appears.")
    if not parse_session_id(identity):
        adapter = service.broker()._adapter("neyvia")
        adapter._row(identity)
        identity = adapter._sid(identity)
    return identity


def make_project(service, args):
    """The folder is new, and the chat goes on working in it. Under the person's projects folder that is what they asked for;
    in a place the agent chose they allow it first, as for a chat started there."""
    from . import folder_rights
    folder_rights.refuse_reader(service.bus.root)
    identity = current_chat(service)
    if args.get("path") and folder_rights.asks_first(service.bus.root):
        target = target_for(service, args)
        if not target.exists() and folder_rights.outside(service.bus.root, target, default_projects_folder()):
            from .caller_paths import chat_record
            mode = folder_rights.right(chat_record(service.bus.root).get("permissionMode")) or "workspace"
            refusal = folder_rights.ask(service, target, mode, {"id": identity})
            if refusal:
                return refusal
    return promote(service, identity, args)


def target_for(service, args):
    name = str(args.get("name") or "").strip()
    if not name or name in {".", ".."} or any(c in name for c in '/\\:<>"|?*') or name.endswith((".", " ")):
        raise ValueError("Use a single folder name for the new project.")
    parent = Path(args["path"]).expanduser() if args.get("path") else default_projects_folder()
    if not parent.is_absolute():
        raise ValueError("Give an absolute parent folder for the project.")
    candidate = parent / name
    if _is_link(candidate):
        raise ValueError("That folder name is already a file link. Choose a new name so no existing destination is changed.")
    return service.safe_path(candidate)
