"""Words typed in the file editor and not saved yet, kept on this computer so that they outlive the window, a crash and
an update.

The editor has no autosave. Its words lived in the window alone, so closing Neyvia, a crash or an update that installs by
itself took them away without a question. Now the person's own window hands them over while they type (``file.hold`` of
POST /api/ui/panes) and asks for them when it starts again (``file.held``). They go once the same words are in the file,
when the person throws them away (``file.drop``), and by themselves after ``DAYS`` without a change (state_retention.py).

They are as private as the file they belong to: one small file for each in Neyvia's own folder, readable by this account
only, closed to agents and other accounts, left out of Git and of every copy Neyvia sends elsewhere, and deleted with the
rest of Neyvia's data. A file that may hold keys or passwords gets no second copy: only that something in it is not saved
is written down, so an update still waits and the window can say what was lost.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

FOLDER = ".agent_control/file_drafts"
NAME = r"[0-9a-f]{32}\.json"
MAX_FILES = 40
MAX_ONE = 4 * 1024 * 1024      # twice what the editor can save
MAX_ALL = 32 * 1024 * 1024
DAYS = 90
RECENT_SECONDS = 2 * 24 * 3600  # words left longer than this no longer hold up an update: it does not harm them
_SIGN_INS = {".netrc", "_netrc", ".npmrc", ".pypirc"}
_lock = threading.RLock()
_deliveries: OrderedDict[tuple[Path, str], int] = OrderedDict()


def _late(place: Path, args: dict) -> bool:
    """Under _lock, remember the newest request even when a discard leaves no draft file.

    Only requests in flight to this service need ordering. Keep no draft text or permanent
    records for discarded files. Older clients without a sequence still work as before.
    """
    editor, order = args.get("editor"), args.get("order")
    if not (isinstance(editor, str) and 0 < len(editor) <= 128 and type(order) is int and order > 0):
        return False
    key = (place, editor)
    if order <= _deliveries.get(key, 0):
        return True
    _deliveries[key] = order
    _deliveries.move_to_end(key)
    if len(_deliveries) > 4096:
        _deliveries.popitem(last=False)
    return False

WHY_NOT = {
    "secret": "This file can hold keys or passwords, so Neyvia keeps no copy of what you typed. Save it before you close Neyvia.",
    "too_big": "This is more text than Neyvia can keep for you. Save the file before you close Neyvia.",
    "too_many": "Neyvia already keeps unsaved words for many files, so these are not kept. Save this file, or save or throw away some of the others.",
}


def folder(root) -> Path:
    from .ui_command_bus import state_root
    return state_root(Path(root)) / FOLDER


def _place(root, path) -> Path:
    """Where the words for a file are. The path is taken as the window got it, never looked up: the file may be gone."""
    named = os.path.normcase(str(path or "").strip())
    if not named:
        raise ValueError("Give a path")
    return folder(root) / (hashlib.sha256(named.encode("utf-8", "surrogatepass")).hexdigest()[:32] + ".json")


def _places(root) -> list[Path]:
    try:
        with os.scandir(folder(root)) as found:
            return [Path(entry.path) for entry in found if re.fullmatch(NAME, entry.name) and entry.is_file(follow_symlinks=False)]
    except FileNotFoundError:
        return []


def _read(place: Path) -> dict | None:
    """One file's record; None when there is none or it cannot be read."""
    from .state_recovery import _read_bytes, readable
    try:
        record = readable(_read_bytes(place).decode("utf-8"))
    except (OSError, UnicodeDecodeError):
        return None
    return record if record and isinstance(record.get("path"), str) else None


def _write(place: Path, record: dict) -> None:
    from .durability import atomic_write_json
    place.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    atomic_write_json(place, record, indent=None)  # made for this account only; the old words stay until the new are whole


def _same(first: str, second: str) -> bool:
    return first.replace("\r\n", "\n") == second.replace("\r\n", "\n")


def _on_disk(path: Path) -> tuple[str, str | None]:
    """(the file's hash as the editor knows it, its text). ("", None) when there is no file; no text when it is not one
    the editor opens."""
    from .neyvia_panes import MAX_EDIT_BYTES, _decode
    if not path.is_file():
        return "", None
    if path.stat().st_size > MAX_EDIT_BYTES:
        return "-", None
    data = path.read_bytes()
    decoded = _decode(data)
    return hashlib.sha256(data).hexdigest(), decoded[0] if decoded else None


def _may_hold_keys(root, path: Path) -> bool:
    from .chat_changes import may_hold_secrets
    from .neyvia_files_tools import closed_to_agents
    if may_hold_secrets(path.as_posix()) or path.name.casefold() in _SIGN_INS:
        return True
    library = Path.home().resolve() / "Library"  # where a Mac keeps iCloud Drive, Dropbox, OneDrive and Google Drive
    cloud = any(library / name in path.parents for name in ("Mobile Documents", "CloudStorage"))
    return not cloud and closed_to_agents(root, path)


def hold(root, args) -> dict:
    """Keep the unsaved text of one file in place of what was kept for it before. ``held`` says whether it is kept."""
    from .neyvia_files_tools import guard
    path = guard(root, args.get("path"))
    text = args.get("text")
    if not isinstance(text, str):
        raise ValueError("text is required")
    if path.is_dir():
        raise ValueError("That is a folder")
    place = _place(root, path)
    record = {"path": str(path), "text": text, "hash": str(args.get("hash") or "")[:64], "at": time.time(),
              **({"eol": args["eol"]} if args.get("eol") in ("lf", "crlf") else {}), **({"bom": True} if args.get("bom") else {})}
    with _lock:
        if _late(place, args):
            return {"ok": True, "path": str(path), "held": False, "reason": "superseded"}
        try:
            on_disk = _on_disk(path)[1]
        except OSError:
            on_disk = None  # a file that cannot be read right now is no reason to lose the words
        if on_disk is not None and _same(on_disk, text):
            place.unlink(missing_ok=True)
            return {"ok": True, "path": str(path), "held": False, "reason": "saved"}
        size = len(text.encode("utf-8", "surrogatepass"))
        why = "secret" if _may_hold_keys(root, path) else "too_big" if size > MAX_ONE else ""
        if not why:
            others = [other for other in _places(root) if other != place]
            if len(others) >= MAX_FILES or size + sum(_size(other) for other in others) > MAX_ALL:
                why = "too_many"
        if not why:
            _write(place, record)
            return {"ok": True, "path": str(path), "held": True, "at": record["at"]}
        before = _read(place)
        if why != "secret" and before and isinstance(before.get("text"), str):
            os.utime(place)  # older words of this file are better than none; they stay, and an update still waits
        elif why != "too_many":
            _write(place, {**record, "text": None, "why": why})
    return {"ok": True, "path": str(path), "held": False, "reason": why, "message": WHY_NOT[why]}


def _size(place: Path) -> int:
    try:
        return place.stat().st_size
    except OSError:
        return 0


def drop(root, args) -> dict:
    """The person threw the words away."""
    place = _place(root, args.get("path"))
    with _lock:
        if _late(place, args):
            return {"ok": True, "path": str(args["path"]), "dropped": False, "reason": "superseded"}
        there = place.exists()
        place.unlink(missing_ok=True)
    return {"ok": True, "path": str(args["path"]), "dropped": there}


def saved(root, path, text: str) -> None:
    """The editor saved this text to the file. Words typed since stay kept, with the version they were typed on."""
    place = _place(root, path)
    try:
        with _lock:
            record = _read(place)
            if record and (record.get("text") is None or _same(str(record["text"]), text)):
                place.unlink(missing_ok=True)
    except OSError:
        pass  # the file is saved; ``held`` finds that nothing is left to keep


def _state(root, record: dict) -> tuple[str, str | None]:
    """How the file is now beside the kept words: "same" as when they were typed, "changed", "missing", or "closed" when
    it is in no place Files may open any more. And its text."""
    from .neyvia_files_tools import guard
    try:
        digest, text = _on_disk(guard(root, record["path"]))
    except (ValueError, OSError):
        return "closed", None
    return "missing" if not digest and record.get("hash") else "same" if digest == record.get("hash", "") else "changed", text


def _row(root, place: Path) -> dict | None:
    record = _read(place)
    if record is None:
        return None
    disk, on_disk = _state(root, record)
    text = record.get("text") if isinstance(record.get("text"), str) else None
    if text is not None and on_disk is not None and _same(on_disk, text):
        place.unlink(missing_ok=True)  # Neyvia ended between saving the file and letting go of the words
        return None
    return {"path": record["path"], "name": Path(record["path"]).name, "at": record.get("at"), "hash": record.get("hash", ""),
            "held": text is not None, "disk": disk, "changedSince": disk != "same", "characters": len(text or ""),
            **({"text": text, **{key: record[key] for key in ("eol", "bom") if key in record}} if text is not None else
               {"reason": record.get("why") or "secret"})}


def held(root, args) -> dict:
    """What is kept: every file without its words, newest first; with a path, that one file and its words."""
    with _lock:
        if args.get("path"):
            return {"ok": True, "path": str(args["path"]), "draft": _row(root, _place(root, args["path"]))}
        rows = [row for row in (_row(root, place) for place in _places(root)) if row]
    for row in rows:
        row.pop("text", None)
    return {"ok": True, "drafts": sorted(rows, key=lambda row: -float(row["at"] or 0))}


def unsaved(root) -> int:
    """How many files have words that were typed lately and are not saved. Only looks: nothing is read or written."""
    now, found = time.time(), 0
    for place in _places(root):
        try:
            found += now - place.stat().st_mtime < RECENT_SECONDS
        except FileNotFoundError:
            continue  # saved just now
    return found
