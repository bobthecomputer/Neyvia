"""Where native tool receipts are kept, which calls need none, and how long each one stays.

Receipts are written to ``.agent_control/tool_receipts/<day>/<id>_<tool>.json``. Before 15 Dec all of them went into
one flat folder: 194,424 files on one PC, 152,158 of them from a screen asking ``neyvia.timer.list`` again and
again, and listing the folder took 50 seconds.

What keeps a receipt: a change, a failure, or anything an agent called. A screen of the Neyvia window that only reads
and gets its answer leaves none (``window_reads``).
How long: a successful plain read stays ``READ_DAYS``, and so does any answer to the ``POLLED`` question; changes and
failures stay ``KEEP_DAYS``. A receipt another
record cites stays for good, and a receipt never moves, so a path written down anywhere keeps working, also one in the
old flat folder.
"""
from __future__ import annotations

import contextvars
import json
import os
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime
from pathlib import Path
from typing import Callable, Iterable

from .state_recovery import database_address

READ_DAYS = 14
KEEP_DAYS = 365
# The question the window asked without end. Nearly all old receipts are its answers, so they are judged by name alone:
# opening a file costs ten times as much as removing it.
POLLED = "neyviatimerlist"
BATCH = 100                    # files opened or removed between two rests
BUSY_SHARE = 0.25              # the sweep works at most this share of the time and rests for the remainder
DAY = re.compile(r"\d{4}-\d\d-\d\d")
RECEIPT_NAME = re.compile(r"tool_[0-9a-f]{12}")
HEAD = re.compile(rb'\A\s*\{\s*"tool":\s*"[^"]+",\s*"ok":\s*(true|false)')
# Records that point at receipts: (store under .agent_control, table, column).
CITED_IN = (("nightshift.sqlite3", "tasks", "evidence"), ("nightshift.sqlite3", "tasks", "body"),
            ("information.sqlite3", "facts", "anchors"), ("ui_commands.sqlite3", "state", "value"),
            ("connected_chats.sqlite3", "connected_session_runs", "data"),
            ("connected_chats.sqlite3", "connected_session_jobs", "data"))
STATE_FILE = "kept.json"

_window = contextvars.ContextVar("neyvia_window_read", default=False)


@contextmanager
def window_reads(active: bool):
    """Calls made inside come from a screen of the window (``active``), not from an agent or a saved workflow."""
    token = _window.set(bool(active))
    try:
        yield
    finally:
        _window.reset(token)


def needs_none(ok: bool, mutability: str) -> bool:
    return _window.get() and ok and mutability == "read"


def folder(root) -> Path:
    return Path(root) / ".agent_control" / "tool_receipts"


def path_for(base: Path, created_at: str, name: str) -> Path:
    return base / str(created_at)[:10] / name


def owns(base: Path, path: Path) -> bool:
    """True for a receipt's own place in ``base``: a day folder, or the old flat folder."""
    return path.parent == base or bool(DAY.fullmatch(path.parent.name)) and path.parent.parent == base


def _days(base: Path) -> list[Path]:
    try:
        return sorted((base / name for name in os.listdir(base) if DAY.fullmatch(name)), reverse=True)
    except OSError:
        return []


def _files(place: Path) -> Iterable[os.DirEntry]:
    try:
        with os.scandir(place) as entries:
            for entry in entries:
                if entry.name.endswith(".json") and entry.name != STATE_FILE:
                    yield entry
    except OSError:
        return


def newest(root, limit: int) -> tuple[list[Path], int]:
    """The newest receipts, and how many more the folders read for them hold. Folders older than the answer are not
    opened, so this stays quick however long the history is."""
    base = folder(root)
    rows: list[tuple[float, str]] = []
    for place in [*_days(base), base]:
        for entry in _files(place):
            try:
                rows.append((entry.stat().st_mtime, entry.path))
            except OSError:
                continue
        if len(rows) >= limit:
            break
    rows.sort(reverse=True)
    return [Path(path) for _, path in rows[:limit]], max(0, len(rows) - limit)


def cited(root) -> set[str]:
    """Ids of the receipts another record points at."""
    found: set[str] = set()
    for name, table, column in CITED_IN:
        store = Path(root) / ".agent_control" / name
        if not store.is_file():
            continue
        try:
            with closing(sqlite3.connect(database_address(store.resolve()), uri=True, timeout=5)) as db:
                for (text,) in db.execute(f'SELECT "{column}" FROM "{table}" WHERE instr("{column}", \'tool_receipts\') > 0'):
                    found.update(RECEIPT_NAME.findall(str(text)))
        except sqlite3.OperationalError as error:
            if "no such" not in str(error):
                raise  # a store that cannot be read now may cite anything: remove nothing this time
    return found


def _succeeded(path: str) -> bool:
    """From the first bytes of a receipt; anything that does not read as a success counts as worth keeping."""
    try:
        with open(path, "rb") as handle:
            match = HEAD.match(handle.read(512))
    except OSError:
        return False
    return bool(match) and match[1] == b"true"


def _read_state(base: Path) -> dict:
    try:
        value = json.loads((base / STATE_FILE).read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(base: Path, state: dict) -> None:
    temporary = base / (STATE_FILE + ".tmp")
    temporary.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(temporary, base / STATE_FILE)


def sweep(root, *, reads: Iterable[str], now: float | None = None, stop: Callable[[], bool] = lambda: False,
          seconds: float | None = None, rest: Callable[[float], object] = time.sleep, dry: bool = False) -> dict:
    """Remove the receipts whose time is up, in small batches with rests in between. ``reads`` names the tools that
    only read. A stopped sweep needs no bookmark: what it removed is gone, and what stays is told apart by its name
    and date, without opening it. Only an old receipt of a read is opened, to keep it when it records a failure.
    ``dry`` opens and removes nothing and counts every one whose time is up by name and date."""
    base, now, began = folder(root), time.time() if now is None else now, time.monotonic()
    result = {"looked": 0, "removed": 0, "bytes": 0, "finished": True}
    if not base.is_dir():
        return result
    state, keep = _read_state(base), None
    reading = {re.sub(r"[^a-z0-9]+", "", tool.casefold()) for tool in reads}

    def place(where: Path) -> float:
        """Go through one folder; the date of its newest receipt of a read. Raises StopIteration when time is up."""
        nonlocal keep
        newest, worked, turn = 0.0, 0, time.monotonic()
        for entry in _files(where):
            result["looked"] += 1
            if result["looked"] % 1000 == 0 and stop():
                raise StopIteration
            stat = entry.stat()
            age = (now - stat.st_mtime) / 86400
            tool = re.sub(r"[^a-z0-9]+", "", entry.name[18:-5].casefold())
            plain = tool in reading
            if plain:
                newest = max(newest, stat.st_mtime)
            if age <= (READ_DAYS if plain else KEEP_DAYS):
                continue
            if dry:
                keep = cited(root) if keep is None else keep
                if entry.name[:17] not in keep:
                    result["removed"] += 1
                    result["bytes"] += stat.st_size
                continue
            worked += 1
            if worked % BATCH == 0:
                if stop() or seconds is not None and time.monotonic() - began > seconds:
                    raise StopIteration
                rest((time.monotonic() - turn) * (1 - BUSY_SHARE) / BUSY_SHARE)
                turn = time.monotonic()
            if age <= KEEP_DAYS and tool != POLLED and not _succeeded(entry.path):
                continue
            if keep is None:
                keep = cited(root)
            if entry.name[:17] in keep:
                continue
            try:
                os.unlink(entry.path)
                result["removed"] += 1
                result["bytes"] += stat.st_size
            except OSError:
                pass
        return newest

    today = datetime.fromtimestamp(now).date()
    done = state.setdefault("days", {})
    try:
        for day in _days(base):
            age = (today - datetime.strptime(day.name, "%Y-%m-%d").date()).days
            phase = "all" if age > KEEP_DAYS + 1 else "reads" if age > READ_DAYS + 1 else ""
            if not phase or done.get(day.name) == phase:
                continue
            place(day)
            if dry:
                continue
            done[day.name] = phase
            try:
                day.rmdir()  # only an empty one goes
                done.pop(day.name)
            except OSError:
                pass
            _save_state(base, state)
        if now >= float(state.get("flatNext") or 0):
            # Nothing is added to the flat folder any more: look again when its last read has run out, then monthly.
            newest = place(base)
            if dry:
                return result
            state["flatNext"] = max(now + 86400, newest + READ_DAYS * 86400) if now - newest <= READ_DAYS * 86400 else now + 30 * 86400
            _save_state(base, state)
    except StopIteration:
        result["finished"] = False
    return result
