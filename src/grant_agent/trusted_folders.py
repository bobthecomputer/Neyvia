"""Folders the owner trusts once, so a Claude Code chat started in them never waits at "Do you trust this folder?".

The list is the owner's record (owner_trust.owner_record), changed only through ``neyvia_trusted_folders_command`` from
one of Neyvia's own pages. No tool of an agent writes it (local_caller.decides_for_person, web_backend_http). It is
empty until the owner adds a folder.

Claude Code keeps trust per repository (or plain folder), and trusting a parent does not cover the repositories inside
it, so the one a chat starts in is marked in Claude Code just before the start. Never marked, and asked as before: a
project that brings its own programs or permissions (project_programs.look), a repository or main checkout that lies
outside the listed folders, and the home folder or anything above it.
"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path
from typing import Any

from .durability import file_transaction

log = logging.getLogger("neyvia.trusted_folders")

RECORD = "trusted-folders"
_MARKED_AT_MOST = 2_000


def _real(path: Any) -> Path:
    return Path(os.path.realpath(Path(str(path)).expanduser()))


def _record(root) -> dict[str, Any]:
    from .owner_trust import owner_record
    saved = owner_record(root, RECORD)
    return {"folders": [row for row in saved.get("folders") or [] if isinstance(row, dict) and row.get("path")],
            "marked": [mark for mark in saved.get("marked") or [] if isinstance(mark, dict) and mark.get("path")]}


def _save(root, record: dict[str, Any]) -> None:
    from .owner_trust import save_owner_record
    save_owner_record(root, RECORD, record)


def _lock(root):
    path = Path(root) / ".agent_control" / RECORD
    path.parent.mkdir(parents=True, exist_ok=True)
    return file_transaction(path)


def folders(root) -> list[dict[str, Any]]:
    return _record(root)["folders"]


def _within(path: Path, listed: list[dict[str, Any]]) -> bool:
    return any(path.is_relative_to(_real(row["path"])) for row in listed)


def add(root, path: Any) -> None:
    text = str(path or "").strip()
    if not text or not Path(text).expanduser().is_absolute():
        raise ValueError("Give the folder's full path")
    folder = _real(text)
    if not folder.is_dir():
        raise ValueError("That folder is not on this PC")
    if _real(Path.home()).is_relative_to(folder):
        raise ValueError("Your home folder and the folders above it hold everything of yours. Choose a folder inside it")
    with _lock(root):
        record = _record(root)
        if all(_real(row["path"]) != folder for row in record["folders"]):
            record["folders"].append({"path": str(folder), "at": int(time.time())})
            _save(root, record)


def remove(root, path: Any) -> None:
    """Take a folder off the list, and take back the trust Neyvia itself marked under it."""
    from .connected_sessions.claude_trust import trust_folder
    folder = _real(path or "")
    with _lock(root):
        record = _record(root)
        kept = [row for row in record["folders"] if _real(row["path"]) != folder]
        if len(kept) == len(record["folders"]):
            raise ValueError("That folder is not on the list")
        undone = [mark for mark in record["marked"] if not _within(_real(mark["path"]), kept)
                  and trust_folder(mark["path"], Path(mark["config"]) if mark.get("config") else None, accepted=False)]
        _save(root, {"folders": kept, "marked": [mark for mark in record["marked"] if mark not in undone]})


def _allows_things(folder: Path) -> bool:
    """Whether the folder's own settings would let an agent do things unasked once it is trusted. Claude Code passes over
    them until then, so project_programs.look does not name them. What cannot be read counts as yes."""
    for name in ("settings.json", "settings.local.json"):
        try:
            raw = (folder / ".claude" / name).read_bytes()
        except FileNotFoundError:
            continue
        except OSError:
            return True
        try:
            rules = json.loads(raw.decode("utf-8-sig")).get("permissions") or {}
            if any(rules.get(key) for key in ("allow", "additionalDirectories", "defaultMode")):
                return True
        except (AttributeError, ValueError, RecursionError):
            return True
    return False


def _already(key: Path, config: Path | None) -> bool:
    from .connected_sessions.claude_trust import config_path
    try:
        projects = json.loads((config or config_path()).read_text(encoding="utf-8"))["projects"]
        return (projects.get(key.as_posix()) or {}).get("hasTrustDialogAccepted") is True
    except (AttributeError, KeyError, OSError, TypeError, ValueError):
        return False


def cover(root, folder: Any, config: Path | None = None) -> bool:
    """Mark the folder a Claude Code chat is about to start in as trusted, when the owner's list covers it."""
    listed = folders(root)
    if not listed:
        return False
    from .project_programs import _places, look
    here = _real(folder)
    if not _within(here, listed):
        return False
    above, top, main = _places(here)
    key = main or top or here  # what Claude Code records trust under
    if not above or not _within(key, listed):
        return False
    if _already(key, config):
        return True
    for place in dict.fromkeys((here, key, top or here)):
        if _allows_things(place) or look("claude-code", place) is not None:
            return False
    from .connected_sessions.claude_trust import trust_folder
    if not trust_folder(key, config):
        return False
    with _lock(root):
        record = _record(root)
        mark = {"path": str(key), "config": str(config) if config else None}  # which Claude Code settings file holds it
        if mark not in record["marked"]:
            record["marked"] = [*record["marked"], mark][-_MARKED_AT_MOST:]
            _save(root, record)
    return True


def command(root, payload: dict[str, Any] | None) -> dict[str, Any]:
    """``{action: list|add|remove, path?}``. Only the owner's own page may add or remove."""
    payload = payload or {}
    action = str(payload.get("action") or "list")
    if action == "add":
        add(root, payload.get("path"))
    elif action == "remove":
        remove(root, payload.get("path"))
    elif action != "list":
        raise ValueError("Choose list, add or remove")
    return {"ok": True, "folders": folders(root)}
