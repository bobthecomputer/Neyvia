"""The fixed id of this computer in this data folder: the one inside every chat id.

A computer's network name changes with a rename, another Wi-Fi or what a network hands out, and the id was made from that
name. It is written down once, beside what the computer itself can be told by (its board, see neyvia_devices), so the name is
only shown. The first start writes the id the chats already have. A folder that was copied to another computer gets an id
of its own there, so neither goes on with the other's work; two computers on one shared folder each keep their own.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import sys
import threading
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

_HAS_MARK = sys.platform == "darwin" or os.name == "nt"  # neyvia_devices._machine_mark

_known: dict[str, tuple[tuple, dict[str, Any]]] = {}  # data folder -> the computer it was asked on, and what is written of it
_lock = threading.Lock()
_read: tuple[Any, dict[str, str]] = (None, {})  # how the machine mark was read, and what it is
_service_folder: Path | None = None  # the data folder of the service this process is


def id_of_name(name: str) -> str:
    return hashlib.sha256(name.casefold().encode("utf-8")).hexdigest()[:12]


def _path(root: Path) -> Path:
    return root / ".neyvia" / "devices" / "computers.json"


def _mark() -> dict[str, str]:
    """Read once: every chat id asks for it, and a computer does not become another one while a program runs."""
    global _read
    from . import neyvia_devices
    read = neyvia_devices._machine_mark
    if _read[0] is not read or not _read[1]:
        _read = (read, read())
    return _read[1]


def _rows(path: Path) -> list[dict[str, Any]]:
    """The computers that used this folder. A file nobody can read as that is none; one that is held raises OSError."""
    from .state_recovery import _read_patiently
    raw = _read_patiently(path)
    try:
        rows = json.loads(raw.decode("utf-8-sig")).get("computers") if raw else []
    except (ValueError, AttributeError):
        rows = None
    return [row for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str) and row["id"].isalnum()
            and isinstance(row.get("machine"), dict) and row["machine"]] if isinstance(rows, list) else []


def _mine(rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    from .neyvia_devices import _from_other_computer
    if not _mark():  # it cannot be told just now: the only computer there ever was, else as if nothing was written
        return rows[0] if len(rows) == 1 and _HAS_MARK else None  # Linux never has one: a row there is another computer's
    return next((row for row in rows if not _from_other_computer(row)), None)


def _shared(root: Path) -> bool:
    from .service_handover import _elsewhere
    return _elsewhere(str(root))


def _saved(root: Path, field: str = "id") -> str:
    """What is written down for this computer: its id, or ``host``, the name it had then."""
    row = _saved_row(root)
    return str(row.get(field) or "") if row else ""


def _saved_row(root: Path) -> dict[str, Any] | None:
    key, path = str(root), _path(root)
    if key not in _known and not path.is_file():
        return None
    mark = tuple(sorted(_mark().items()))
    known = _known.get(key)
    if known and known[0] == mark:
        return known[1]
    try:
        mine = _mine(_rows(path))
    except OSError:
        return None
    if mine is None:
        return None
    _known[key] = (mark, mine)
    return mine


def saved_id(root: str | Path | None = None, field: str = "id") -> str:
    """This computer's written id: in ``root``, else in the data folder of the running service. "" when none is written."""
    from .native_access import own_state_root
    for folder in (root, _service_folder, own_state_root(), os.environ.get("NEYVIA_UI_STATE_ROOT")):
        if folder and (found := _saved(Path(folder), field)):
            return found
    return ""


def first_name() -> str:
    """The name this computer had when it was written down: the one that missions and their locks know it by."""
    return saved_id(field="host")


def settle(root: str | Path) -> str:
    """The service's start: write down the id of this computer in its data folder, once. Never fails a start; where nothing
    can be written, the id stays the same for as long as this service runs."""
    global _service_folder
    from .neyvia_devices import _atomic, _file_lock, _from_other_computer, _load_state, now
    root = Path(root)
    name = socket.gethostname().strip() or "This device"
    today, mark, path = id_of_name(name), _mark(), _path(root)
    with _lock:
        mine = _saved_row(root) or {"id": today, "host": name}
        try:
            if mark:
                path.parent.mkdir(parents=True, exist_ok=True)
                with _file_lock(path.parent):
                    rows, peers = _rows(path), path.with_name("peers.json")
                    found = _mine(rows)
                    if found is None:
                        copied = {row["id"] for row in rows} if rows else None
                        if copied is None and peers.is_file() and _from_other_computer(_load_state(peers)):
                            copied = {today}  # an older Neyvia wrote no id, and which name that computer had is not known
                        if today in (copied or ()) and not _shared(root):
                            today = id_of_name(name + "\0" + "\0".join(value for _, value in sorted(mark.items())))
                        found = {"id": today, "host": name, "since": now()}
                        rows.append(found)
                    before = found.get("name")
                    found.update(name=name, machine={**(found.get("machine") or {}), **mark}, seen=now())
                    _atomic(path, {"computers": rows})
                    mine = found
                    if before not in (None, name) and peers.is_file():
                        state = _load_state(peers)
                        if (state.get("here") or {}).get("name") == before:  # what other PCs call it follows the name
                            state["here"]["name"] = name
                            _atomic(peers, state)
        except Exception:  # noqa: BLE001 - a full disk or a held file
            log.warning("the id of this computer could not be written down", exc_info=True)
        _known[str(root)] = (tuple(sorted(mark.items())), mine)
        _service_folder = root
    return mine["id"]


def earlier_id(root: str | Path, device: str) -> bool:
    """Whether ``device`` can be an earlier id of this computer in this folder: the one of a name it had, or of the
    computer the folder was copied from. Never one of another computer that still uses this same folder."""
    if device == saved_id(root) or _shared(Path(root)):
        return False
    try:
        rows = _rows(_path(Path(root)))
    except OSError:
        return False
    mine = _mine(rows)
    return bool(mine) and not any(row["id"] == device and row is not mine and str(row.get("seen") or "") > str(mine.get("since") or "")
                                  for row in rows)
