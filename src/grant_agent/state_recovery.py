"""What Neyvia does when one of its own files on this computer is damaged.

A file that is there but cannot be read is never treated like a file that was never there: it is kept next to the
original as ``<name>.bad-<time>`` before anything new is written in its place, and the person is told in the bell.

Every database follows one rule. ``sound`` looks at it before its first use; damage that shows later, when a certain page
is read, leads to the same repair at once (``mend``). The damaged file is kept as a copy, and what can still be read is
written over it in one SQLite transaction, so everybody who has it open goes on with the repaired one. A store that
Neyvia can make again (a cache, an index) starts empty. The use that met the damage is done again, once, or ends with
``PutRight``, which says so. The chats themselves are never replaced: see ``ChatsUnreadable``. The stores everything
depends on are only repaired by the service and the programs that work for it (``open_or_replace``).

A store has one line above the function that opens it: ``in_order``, or ``watched`` when something else looks at the file
first. JSON files are read with ``read_saved``. A file that is busy or refused for a moment is not damaged: nothing is
moved and nothing is written over it.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import stat
import sys
import threading
import time
from contextlib import closing, contextmanager
from functools import partial, wraps
from inspect import isfunction, isgeneratorfunction
from pathlib import Path
from typing import Any, Callable, Iterable, NamedTuple, TypeVar
from urllib.parse import quote

from .durability import _replace_complete_file, atomic_write_bytes, atomic_write_json, file_transaction

log = logging.getLogger(__name__)
Opened = TypeVar("Opened")

_lock = threading.Lock()
_starting: Path | None = None  # the folder of the service that is starting in this process
_serving: Path | None = None  # and of the one that has started
_untold: list[tuple[Path, str, str, str, str]] = []  # folder, what it is about, what makes this one new, sentence, detail

# What each file holds, in the words the app uses.
_JSON_FILES = {
    "workspaces.json": "The list of projects could not be read, so Neyvia started a new one. Add your folders again.",
    "missions.json": "The list of goals could not be read, so Neyvia started a new one.",
    "workspace_actions.json": "The history of project actions could not be read, so Neyvia started a new one.",
    "autonomous_workflows.json": "The list of running workflows could not be read, so Neyvia started a new one.",
}

ECOSYSTEM_DAMAGED = ("The file with your connected accounts, handoffs and experiments was damaged, and "
                     "what could still be read is kept. Connect an account again if it is missing.")
RECENT_TURNS_LOST = "The record of recent turns was damaged. What could still be read is kept, and so are your chats."


def use_wal(db: sqlite3.Connection, seconds: float = 10.0) -> None:
    """Put a store that is being opened in its write-ahead mode. SQLite does not wait for this one, whatever the
    connection's timeout: of two programs that open a new file in the same moment, one hears "locked" at once."""
    until = time.monotonic() + seconds
    while True:
        try:
            if db.execute("PRAGMA journal_mode").fetchone()[0].lower() != "wal":
                db.execute("PRAGMA journal_mode=WAL")
            return
        except sqlite3.OperationalError as error:
            if getattr(error, "sqlite_errorcode", 0) & 0xFF not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) or time.monotonic() > until:
                raise
        time.sleep(0.05)


def damaged(error: BaseException) -> bool:
    """SQLite says the file itself is broken; busy, locked, full or missing files are something else."""
    if not isinstance(error, sqlite3.DatabaseError):
        return False
    code = getattr(error, "sqlite_errorcode", None)
    if code is not None:
        return code & 255 in {sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB}
    return "disk image is malformed" in str(error) or "file is not a database" in str(error)


# A read of the disk that failed (SQLITE_IOERR_READ, _SHORT_READ, _DATA, _CORRUPTFS): damage when it fails again.
_UNREADABLE = {10 | (1 << 8), 10 | (2 << 8), 10 | (32 << 8), 10 | (33 << 8)}


# SQLite never looks into a text, so a broken page inside a long one shows only when Python cannot read what it hands over.
_NO_TEXT = (UnicodeDecodeError, json.JSONDecodeError)
_FAILS = (sqlite3.DatabaseError, *_NO_TEXT)


def _garbled(error: BaseException) -> bool:
    return isinstance(error, _NO_TEXT) or isinstance(error, sqlite3.OperationalError) and str(error).startswith(
        ("Could not decode to UTF-8", "malformed JSON", "unsupported file format"))  # the second from an index that looks into a record


def shows_damage(error: BaseException) -> bool:
    return damaged(error) or getattr(error, "sqlite_errorcode", None) in _UNREADABLE or _garbled(error)


class PutRight(sqlite3.DatabaseError):
    """The file met here was damaged and has been repaired: the same request works now."""

    def __init__(self) -> None:
        super().__init__("One of the files Neyvia keeps on this computer was damaged. Neyvia has repaired it and kept what could "
                         "still be read. Please try again.")


class CannotRepair(sqlite3.OperationalError):
    pass


def database_address(path: str | Path, mode: str = "ro") -> str:
    """The address under which SQLite opens exactly this file, only to read it unless ``mode`` says otherwise ("rw", "rwc").

    Every address of a database file is made here. SQLite cuts a plain path at # or ? and reads %20 as a space. And
    ``as_uri()`` names a network folder as Windows does (\\\\nas\\work, a mapped drive, \\\\wsl.localhost) as
    file://nas/work, where SQLite takes nas for another computer and refuses it. service_handover.py has a copy."""
    text = quote(os.fsencode(path))
    return ("file://" if text.startswith("/") else "file:") + text + "?mode=" + mode


def readable(text: str) -> dict[str, Any] | None:
    """One saved record, or None when it cannot be read: the reader of a list then leaves out only this one."""
    try:
        record = json.loads(text)
    except (ValueError, TypeError):
        return None
    return record if isinstance(record, dict) else None


def bad_name(path: Path) -> Path:
    stamp = path.name + ".bad-" + time.strftime("%Y%m%d-%H%M%S")
    kept, number = path.with_name(stamp), 2
    while kept.exists():
        kept, number = path.with_name(f"{stamp}-{number}"), number + 1
    return kept


def _read_bytes(path: Path) -> bytes:
    for attempt in range(21):
        try:
            return path.read_bytes()
        except PermissionError:
            # Windows refuses a read while a virus scanner or another writer holds the file for a moment.
            if os.name != "nt" or attempt == 20:
                raise
            time.sleep(0.025)
    raise AssertionError("unreachable")


def keep_copy(path: Path, root: Path, sentence: str = "") -> Path:
    """Copy a file Neyvia is about to write over although it could not read it. Raises when the copy cannot be made:
    then the file must stay as it is."""
    kept = atomic_write_bytes(bad_name(path), _read_bytes(path))  # readable by this person only, like the account file
    report(root, path, kept, sentence or _JSON_FILES.get(path.name) or f"{path.name} could not be read, so Neyvia started a new one.")
    return kept


def keep_if_damaged(path: Path, root: Path, sentence: str = "") -> Path | None:
    """Call before writing a JSON file whose reader answers "empty" when it cannot be parsed."""
    try:
        raw = _read_bytes(path)
    except FileNotFoundError:
        return None
    try:
        json.loads(raw.decode("utf-8-sig"))
        return None
    except ValueError:  # not UTF-8, not JSON, or empty: Neyvia never writes an empty one, a power cut can leave it
        return keep_copy(path, root, sentence)


def _saved(raw: bytes, shape: type) -> Any:
    try:
        value = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return None
    return value if isinstance(value, shape) else None


def _read_patiently(path: Path) -> bytes | None:
    """The file's bytes, None when there is no file. One that is refused for a moment is asked for again, then raises."""
    for attempt in range(4):
        try:
            return _read_bytes(path)
        except FileNotFoundError:
            return None
        except OSError:
            if attempt == 3:
                raise
            time.sleep(0.05)
    raise AssertionError("unreachable")


def read_saved(path: Path, root: str | Path | None, sentence: str, *, shape: type = dict, instead: Any = None,
               whole: Callable[[Any], bool] = lambda value: True) -> Any:
    """What one of Neyvia's own JSON files holds, or None when it was never written.

    A damaged or empty one is kept as a copy, ``instead`` (else an empty ``shape``) is written in its place and the bell
    says ``sentence``. For a file that decides what is allowed, ``instead`` is the strictest choice. ``whole`` says
    whether the parts it needs are there. A file that cannot be read right now raises OSError: it is not damaged, so
    nobody may go on with defaults and save them over it."""
    raw = _read_patiently(path)
    if raw is None:
        return None
    value = _saved(raw, shape)
    if value is not None and whole(value):
        return value
    with file_transaction(path.with_name(path.name + ".recovery")):
        raw = _read_patiently(path)  # somebody else may have put it right while this one waited
        if raw is None:
            return None
        value = _saved(raw, shape)
        if value is not None and whole(value):
            return value
        value = shape() if instead is None else instead
        kept = atomic_write_bytes(bad_name(path), raw)
        atomic_write_json(path, value)
        report(root, path, kept, sentence, apart=True)
    return json.loads(json.dumps(value))


def read_quietly(path: Path, root: str | Path | None, sentence: str, **how: Any) -> Any:
    """``read_saved`` for a screen or a turn that only reads: goes on without what cannot be read right now. Never save
    what it returns; a change starts from ``read_saved``, which raises then."""
    try:
        return read_saved(path, root, sentence, **how)
    except OSError:
        return None


def read_to_replace(path: Path, root: str | Path, sentence: str) -> dict[str, Any] | None:
    """What a file holds that is written anew right after this; None when there is none. A damaged one is kept as a copy
    first, and one that cannot be read right now raises OSError: then nothing may be written there."""
    raw = _read_patiently(path)
    if raw is None:
        return None
    value = _saved(raw, dict)
    if value is None:
        keep_copy(path, Path(root), sentence)
    return value


def each_record(paths: Iterable[Path], root: str | Path, sentence: str) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """The records of a list that keeps each one in its own file, and one row for each that cannot be read: one damaged
    record never empties the list. The bell says ``sentence`` once for each damaged file, which stays as it is."""
    found, unreadable = [], []
    for path in paths:
        try:
            raw = _read_patiently(path)
            record = None if raw is None else _saved(raw, dict)
        except OSError:
            unreadable.append({"file": path.name, "path": str(path), "error": "This record cannot be opened right now."})
            continue
        if raw is None:
            continue  # removed while the list was read
        if record is None:
            unreadable.append({"file": path.name, "path": str(path), "error": sentence})
            say_once(root, path, sentence)
        else:
            found.append(record)
    return found, unreadable


def _let_go(path: Path) -> None:
    """Close the connections to it that rest in this process."""
    from .kept_databases import let_go
    let_go(path)
    memory = sys.modules.get(__package__ + ".cue_memory")
    if memory is not None:
        memory.close_readers(path)


def move_aside(path: Path, replacement: Path | None = None) -> Path:
    """Rename a damaged database with its two companions: all of them, or none. With ``replacement`` the new file takes
    the place of the old one in one step, so there is no moment, not even after a power cut, without any file."""
    _let_go(path)
    kept, moved = bad_name(path), []
    try:
        # The companions go first: a log left beside a new database would be read into it.
        for ending in ("-wal", "-shm"):
            source, target = Path(str(path) + ending), Path(str(kept) + ending)
            if source.exists():
                _replace_complete_file(source, target)
                moved.append((source, target))
        if replacement is None:
            _replace_complete_file(path, kept)
        else:
            os.close(os.open(kept, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
            shutil.copyfile(path, kept)
            shutil.copymode(path, kept)
            _replace_complete_file(replacement, path)
    except OSError:
        for source, target in moved:
            os.replace(target, source)
        raise
    return kept


def _empty(path: Path) -> bool:
    """There, but without a single byte: what a power cut can leave. SQLite opens that as a new database without a word."""
    try:
        return path.stat().st_size == 0
    except OSError:
        return False


def starting(root: str | Path) -> None:
    global _starting
    root = Path(root).resolve()
    chats = root / ".agent_control" / "crashproof.sqlite3"
    with _lock:
        _starting = root
        if _empty(chats):
            _untold.append((root, chats.name, time.strftime("%Y%m%d-%H%M%S"),
                            "The file with your chats was empty, so the list starts empty. If you had chats, put back a copy from your backup.",
                            f"The file is {chats}. Close Neyvia before you put a copy back."))


def started() -> None:
    """The service has opened what it needs, the bell too."""
    global _starting, _serving
    with _lock:
        _starting, _serving = None, _starting or _serving
    tell()


_helping: Path | None = None  # the data folder of the service that started this program for a chat


def helping(root: str | Path) -> None:
    """This program does one chat's work for the service. It repairs what it finds damaged there in place, which everybody
    who has the file open survives; it never puts another file in its place."""
    global _helping
    _helping = Path(root).resolve()


def _may_replace(path: Path) -> bool:
    """Whether this process is the service the file belongs to."""
    return any(folder is not None and path.resolve().is_relative_to(folder) for folder in (_starting, _serving))


def _no_database() -> sqlite3.DatabaseError:
    error = sqlite3.DatabaseError("file is not a database")
    error.sqlite_errorcode, error.sqlite_errorname = sqlite3.SQLITE_NOTADB, "SQLITE_NOTADB"
    return error


def open_or_replace(path: Path, opener: Callable[[], Opened], sentence: str | Callable[[dict[str, int]], str], *,
                    check: Callable[[Opened], object] | None = None,
                    fresh: Callable[[Path], Path] | None = None,
                    fill: Callable[[Path, Path], object] | None = None,
                    after: Callable[[], object] | None = None) -> Opened:
    """Open a database the service cannot do without. A damaged one is kept aside and a new one takes its place, now or
    when the damage shows in use. A chat's own program (``helping``) repairs in place; any other one gets the error.

    ``check`` reads what the start needs next, so damage in a file too large to read through shows now. ``fresh`` writes
    the new file, for a store whose empty state would allow more than the person had chosen, and answers where it is; an
    empty file counts as damaged there. ``fill`` and ``after``: see ``sound``.
    """
    root = path.parent.parent
    serves = _may_replace(path)
    if not serves:
        if _helping is None or not path.resolve().is_relative_to(_helping):
            return opener()
        _looked.add(_name(path))  # the service has looked at it
        _in_use.add(_name(path))
    _essential.add(_name(path))
    if serves and fresh is not None and _empty(path):
        time.sleep(0.5)  # another program may be making its very first version of this file right now
        with file_transaction(path.with_name(path.name + ".recovery")):
            if _empty(path):
                try:
                    kept = move_aside(path, fresh(path))
                except OSError as error:
                    raise _refused(path, error) from error
                # The caller may hold the lock of the settings store or of the bell itself, so another thread tells it.
                report(root, path, kept, sentence if isinstance(sentence, str) else sentence({}), apart=True)

    def attempt() -> Opened:
        opened = opener()
        if check is not None:
            check(opened)
        return opened

    try:
        sound(path, root, sentence, fill=fill, after=after)
        try:
            return attempt()
        except PutRight:
            pass
        except _FAILS as error:
            if not shows_damage(error):
                raise
            look_again(path)
        # Outside the except block, so what the failed attempt still held open is closed.
        sound(path, root, sentence, fill=fill, after=after)
        return attempt()
    except CannotRepair as error:
        if _starting is None:
            raise
        raise RuntimeError(f"Neyvia cannot start. {error}") from error


def _name(path: Path) -> str:
    """One name for a file, whichever way a caller spells it."""
    return os.path.realpath(path)


_looked: set[str] = set()  # the databases read through in this process
_suspect: set[str] = set()  # those that showed damage in use: read through whatever their size


class _Rule(NamedTuple):
    """How one database is put right; kept from its first opening, for damage that shows later."""
    root: str | Path
    sentence: str | Callable[[dict[str, int]], str] | None
    fill: Callable[[Path, Path], object] | None
    after: Callable[[], object] | None


_rules: dict[str, _Rule] = {}
_essential: set[str] = set()  # their rules stay, however many chats have a store of their own
_repaired: dict[str, list[float]] = {}  # when each file was repaired in this process
_REPAIRS_AN_HOUR = 3  # a disk that breaks the new file too must not be filled with copies
_in_vain: dict[str, tuple[float, CannotRepair]] = {}  # when a repair last failed, and why
_TRY_AGAIN = 30.0  # seconds until the next try: each one copies the whole file


def look_again(path: Path) -> None:
    """This file showed damage after it was read through: the next opening reads all of it once more."""
    _looked.discard(_name(path))
    _suspect.add(_name(path))


_texts_read: dict[str, float] = {}  # when every text of a file was last read and found good


def _worth_a_look(path: Path, error: BaseException) -> bool:
    """A text that cannot be read may also come from elsewhere: for that alone a file is not read through again at once."""
    return shows_damage(error) and not (isinstance(error, _NO_TEXT) and time.monotonic() - _texts_read.get(_name(path), float("-inf")) < 60)


def mend(path: Path, error: BaseException) -> bool:
    """Damage showed while a database was used. Put the file right now, by the rule it was opened with. True: the same
    use can be tried again, once. Call it with no connection of one's own left in a transaction on that file."""
    if isinstance(error, PutRight):
        return True
    if not _worth_a_look(path, error):
        return False
    look_again(path)
    rule = _rules.get(_name(path))
    if rule is None:
        return False
    began = time.monotonic()
    try:
        sound(path, *rule)
        # A text that is none may come from anywhere: only a repair, also one by another part a moment ago, is a reason to try again.
        return not isinstance(error, _NO_TEXT) or _repaired_since(path, began - 5)
    except (sqlite3.Error, OSError):
        log.warning("%s could not be repaired now", path, exc_info=True)
        return False


def _repaired_since(path: Path, began: float) -> bool:
    return any(at >= began for at in _repaired.get(_name(path), ()))


_all_in_order = float("-inf")  # when a look through all of them last found nothing


def mend_all(error: BaseException | None) -> bool:
    """The same where nobody knows any more which file an error is about: looks through those opened in this process.
    True when one of them was damaged and is in order now."""
    global _all_in_order
    if isinstance(error, PutRight):
        return True
    if error is None or not shows_damage(error) or isinstance(error, ChatsUnreadable) or time.monotonic() - _all_in_order < 60:
        return False
    done = False
    for name in list(_rules):
        before = len(_repaired.get(name, ()))
        path = Path(name)
        if path.is_file() and mend(path, error):
            done = done or len(_repaired.get(name, ())) > before
    if not done:
        _all_in_order = time.monotonic()
    return done


def stays_damaged(error: BaseException) -> bool:
    """Whether the error is about one of these files, and it could not be put right."""
    return isinstance(error, CannotRepair) or shows_damage(error) and any(name in _suspect and os.path.exists(name) for name in list(_rules))


class _MendingCursor(sqlite3.Cursor):
    def execute(self, *args):
        return self.connection._once_more(super().execute, *args)

    def executemany(self, *args):
        return self.connection._once_more(super().executemany, *args)

    def executescript(self, *args):
        return self.connection._once_more(super().executescript, *args)

    def _read(self, read, *args):
        try:
            return read(*args)
        except _FAILS as error:
            if shows_damage(error):
                super().execute("SELECT NULL").fetchall()  # a text Python could not read leaves the reading, and its lock, open
            self.connection._met(error)
            raise

    def fetchone(self):
        return self._read(super().fetchone)

    def fetchmany(self, *args):
        return self._read(super().fetchmany, *args)

    def fetchall(self):
        return self._read(super().fetchall)

    def __next__(self):
        return self._read(super().__next__)


class MendingConnection(sqlite3.Connection):
    """For a connection that stays open or is handed out: ``sqlite3.connect(path, factory=MendingConnection)``. Damage it
    meets is put right. What stood alone is done again; what was part of a transaction ends with it and ``PutRight``."""

    def cursor(self, factory=_MendingCursor):
        return super().cursor(factory)

    def _met(self, error: BaseException, *, again: bool = False) -> None:
        if isinstance(error, PutRight) or not shows_damage(error):
            return
        path = next((row[2] for row in super().execute("PRAGMA database_list", ()) if row[1] == "main"), "")
        self.rollback()
        began = time.monotonic()
        if path and mend(Path(path), error) and not again and _repaired_since(Path(path), began - 5):
            raise PutRight() from error

    def _once_more(self, use, *args):
        alone = not self.in_transaction
        try:
            return use(*args)
        except _FAILS as error:
            if not shows_damage(error) or isinstance(error, PutRight):
                raise
            self._met(error, again=alone)
            if not alone:
                raise
        return use(*args)

    def execute(self, *args):  # sqlite3's own three do not ask ``cursor`` above
        return self.cursor().execute(*args)

    def executemany(self, *args):
        return self.cursor().executemany(*args)

    def executescript(self, *args):
        return self.cursor().executescript(*args)


_inside = threading.local()


@contextmanager
def _using(paths: Path | tuple[Path, ...]):
    """One use of these files by this thread. Only the outermost one repairs: inside it, a connection further out may
    still be in the middle of its work on the same file. Answers whether this is the outermost."""
    held = _inside.__dict__.setdefault("held", [])
    names = [str(path) for path in ((paths,) if isinstance(paths, Path) else paths)]
    outermost = not any(name in held for name in names)
    held.extend(names)
    try:
        yield outermost
    finally:
        del held[len(held) - len(names):]


def once_more(place: Callable[..., Path | tuple[Path, ...]], again: Callable[..., object] | None = None):
    """Put above a function that is one whole use of a store: when damage shows, the file is put right and the use is
    done again, once. ``place`` gets the same arguments and says which file or files it uses; ``again`` gets them too, before the
    second time."""
    def around(use):
        @wraps(use)
        def used(*args, **kwargs):
            paths = place(*args, **kwargs)
            try:
                with _using(paths) as outermost:
                    return use(*args, **kwargs)
            except _FAILS as error:
                if not outermost or not paths or not all([mend(path, error) for path in ((paths,) if isinstance(paths, Path) else paths)]):
                    raise
            if again is not None:
                again(*args, **kwargs)
            return use(*args, **kwargs)
        return used
    return around


def take_lock(db: sqlite3.Connection, path: Path) -> None:
    """For a database that is only a lock, with nothing in it: damage of it must not stop what waits for the lock."""
    try:
        db.execute("BEGIN IMMEDIATE")
    except sqlite3.DatabaseError as error:
        if not mend(path, error):
            raise
        db.execute("BEGIN IMMEDIATE")


def reads_again(use):
    """Put above what only reads, from files that others opened: after a repair it reads once more."""
    @wraps(use)
    def used(*args, **kwargs):
        try:
            return use(*args, **kwargs)
        except _FAILS as error:
            if not mend_all(error):
                raise
        return use(*args, **kwargs)
    return used


def repeats(again: Callable[[Any], object] | None = None, but: tuple[str, ...] = ()):
    """Put above a store class whose public methods are one use each of the file ``self.path``: ``once_more`` for all.
    ``but`` names those that also do something outside the file, which must not happen twice."""
    def around(cls):
        for name, use in list(vars(cls).items()):
            if isfunction(use) and not hasattr(use, "__wrapped__") and not isgeneratorfunction(use) and not name.startswith("_") and name not in ("close", *but):
                setattr(cls, name, once_more(lambda self, *_, **__: self.path,
                                             None if again is None else lambda self, *_, **__: again(self))(use))
        return cls
    return around


def _is_json(value: bytes | None) -> bool:
    try:
        return value is None or json.loads(value) is not Ellipsis
    except (ValueError, RecursionError):
        return False


def not_json(db: sqlite3.Connection, table: str, column: str) -> str:
    """The condition for the rows of ``table`` whose JSON cannot be read, by the reader Neyvia itself uses."""
    db.create_function("is_json", 1, _is_json, deterministic=True)
    return f'"{table}" NOT INDEXED WHERE NOT is_json(CAST("{column}" AS BLOB))'


class WholeRecords:
    """For ``fill``: a row whose JSON cannot be read any more would stop everybody who reads the table. Names each table
    with its column; ``then`` puts in order what is left. The same names tell ``_broken`` what to look into."""

    def __init__(self, then: Callable[[Path, Path], object] | None = None, /, **columns: str) -> None:
        self.then, self.columns = then, columns

    def places(self, db: sqlite3.Connection) -> list[str]:
        there = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return [not_json(db, table, column) for table, column in self.columns.items() if table in there]

    def __call__(self, damaged: Path, fresh: Path) -> None:
        with closing(sqlite3.connect(fresh)) as db, db:
            for place in self.places(db):
                db.execute(f"DELETE FROM {place}")
        if self.then is not None:
            self.then(damaged, fresh)


_SEARCH_PARTS = re.compile(r"fts\d*_(data|idx|content|docsize|config)$")


def _copy_readable(path: Path, target: Path) -> dict[str, int]:
    """Write a new database with every row of ``path`` that can still be read. How many, by table."""
    copied: dict[str, int] = {}
    with closing(sqlite3.connect(path, timeout=15)) as old, closing(sqlite3.connect(target)) as new:
        old.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        old.text_factory = lambda raw: raw.decode("utf-8", "replace")
        old.execute("PRAGMA writable_schema=ON")  # else a file whose end is cut off is refused as a whole
        try:
            tables = old.execute("SELECT name, sql FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'").fetchall()
        except _FAILS:
            tables = []
        for name, sql in tables:
            if _SEARCH_PARTS.search(name):
                continue  # a part of a search table, which makes its own
            try:
                new.execute(sql)
                new.execute(f'SELECT count(*) FROM "{name}"')  # its name and the statement that made it still agree
            except (sqlite3.Error, UnicodeDecodeError):
                continue
            for order in ("", " DESC"):  # from both ends: a broken place in the middle hides only itself
                try:
                    for row in old.execute(f'SELECT rowid, * FROM "{name}" ORDER BY rowid{order}'):
                        new.execute(f'INSERT OR IGNORE INTO "{name}"(rowid, {", ".join(_columns(new, name))}) '
                                    f'VALUES ({", ".join("?" * len(row))})', row)
                except (sqlite3.Error, UnicodeDecodeError):
                    continue
            copied[name] = new.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
            if "AUTOINCREMENT" in sql.upper():
                _count_on(old, new, name)
        try:
            indexes = [row[0] for row in old.execute("SELECT sql FROM sqlite_master WHERE type='index' AND sql IS NOT NULL")]
        except _FAILS:
            indexes = []
        for sql in indexes:  # some openers make theirs only together with the table
            try:
                new.execute(sql)
            except (sqlite3.Error, UnicodeDecodeError):
                continue
        new.commit()
    return copied


def _columns(db: sqlite3.Connection, table: str) -> list[str]:
    return ['"' + row[1] + '"' for row in db.execute(f'PRAGMA table_info("{table}")')]


def _count_on(old: sqlite3.Connection, new: sqlite3.Connection, table: str) -> None:
    """A window remembers the last number it saw, so a new row never gets one that was given before. When nobody can tell
    any more which that was, the numbers go on at the seconds since 1970, far above any count."""
    try:
        last = 0 if old is new else int(old.execute("SELECT seq FROM sqlite_sequence WHERE name=?", (table,)).fetchone()[0])
        last = last or int(time.time())
    except (sqlite3.Error, TypeError, ValueError):  # ValueError also when the message of SQLite holds broken text
        last = int(time.time())
    if not new.execute("UPDATE sqlite_sequence SET seq=max(seq,?) WHERE name=?", (last, table)).rowcount:
        new.execute("INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)", (table, last))


def _count_far_on(path: Path, copied: dict[str, int]) -> None:
    """The same for a table of which not even the name could be read any more, so it was made again."""
    with closing(sqlite3.connect(path, timeout=15)) as db, db:
        for name, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall():
            if name not in copied and "AUTOINCREMENT" in (sql or "").upper():
                _count_on(db, db, name)


_IN_MEMORY = 256 << 20


def _whole_table(db: sqlite3.Connection, table: str) -> bool:
    """Whether every row of ``table`` is there; its indexes may be broken, they are made again."""
    try:
        found = db.execute("SELECT rootpage FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone()
        said = [str(row[0]) for row in db.execute(f"PRAGMA integrity_check('{table}')")] if found else ["missing"]
    except _FAILS:
        return _whole_without_indexes(db, table)
    lines = [line for text in said for line in text.splitlines() if not line.startswith(("*** in database", "ok"))]
    trees = {int(match[1]) for line in lines if (match := re.match(r"Tree (\d+) ", line))}
    return found is not None and found[0] not in trees and all(
        line.startswith("Tree ") or trees and re.match(r"row \d+ missing from index|wrong # of entries in index", line) for line in lines)


def _whole_without_indexes(db: sqlite3.Connection, table: str) -> bool:
    """SQLite gives up on a table when the first page of one of its indexes is broken. So it looks at a copy in memory, in
    which the table has none."""
    try:
        pages, size = (db.execute(f"PRAGMA {name}").fetchone()[0] for name in ("page_count", "page_size"))
        if pages * size > _IN_MEMORY:
            return False
        data = bytearray(db.serialize())
        data[18:20] = b"\1\1"  # it has no log there
        with closing(sqlite3.connect(":memory:", isolation_level=None)) as copy:
            copy.deserialize(bytes(data))
            columns = ", ".join(_columns(copy, table))
            copy.execute("PRAGMA writable_schema=ON")
            copy.execute("DELETE FROM sqlite_master WHERE type='index' AND tbl_name=?", (table,))
            copy.execute("UPDATE sqlite_master SET sql=? WHERE type='table' AND name=?", (f'CREATE TABLE "{table}" ({columns})', table))
            copy.execute("PRAGMA writable_schema=RESET")
            return copy.execute(f"PRAGMA integrity_check('{table}')").fetchall() == [("ok",)]
    except (sqlite3.Error, UnicodeDecodeError, AttributeError, MemoryError, OverflowError):  # a Python without ``serialize``: nobody can tell
        return False


def lost_of(path: Path, tables: Iterable[str]) -> list[str]:
    """For ``fill``: which of these tables of a damaged database are not complete any more."""
    with closing(sqlite3.connect(path, timeout=15)) as db:
        db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
        return [table for table in tables if not _whole_table(db, table)]


_descriptors: dict[tuple[int, int], int] = {}


@contextmanager
def _bytes_of(path: Path):
    """The file itself, below SQLite. On a Mac and on Linux SQLite loses its locks on a file when any part of the same
    process closes it, so there this one stays open; a file is repaired three times an hour at most. No other program
    does this work: with a damaged settings file nobody knows whether one may be started."""
    if os.name == "nt":
        file = os.open(path, os.O_RDWR | os.O_BINARY)
        try:
            yield file
        finally:
            os.close(file)
        return
    state = path.stat()
    file = _descriptors.get((state.st_dev, state.st_ino))
    if file is None:
        file = _descriptors[state.st_dev, state.st_ino] = os.open(path, os.O_RDWR)
    yield file


def _copied(path: Path) -> Path:
    """Keep a copy of a damaged database, with its log, beside it."""
    kept = bad_name(path)
    for ending in ("", "-wal"):
        source, target = Path(str(path) + ending), Path(str(kept) + ending)
        if ending and _missing_or_empty(source):
            continue
        try:
            _copy_bytes(source, target)
            shutil.copymode(source, target)
        except BaseException:
            for name in (kept, Path(str(kept) + "-wal")):
                name.unlink(missing_ok=True)
            raise
    return kept


def _missing_or_empty(path: Path) -> bool:
    return not path.exists() or _empty(path)


def _copy_bytes(source: Path, target: Path) -> None:
    with _bytes_of(source) as old, os.fdopen(os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600), "wb") as new:
        size, at = os.fstat(old).st_size, 0
        while at < size:
            part = b""
            for length in (1 << 20, 4096):  # a broken place on the disk hides only itself
                try:
                    os.lseek(old, at, os.SEEK_SET)
                    part = os.read(old, min(length, size - at))
                    break
                except PermissionError:
                    raise
                except OSError:
                    part = b"\0" * min(4096, size - at)
            if not part:
                break  # it became shorter meanwhile
            new.write(part)
            at += len(part)


class _Changed(Exception):
    """Somebody saved something in a file while its rows were read."""


class _NotKept(sqlite3.DatabaseError):
    """The file was written over and is not in order: from here on only the copy holds what was there."""


def _write_over(path: Path, fresh: Path, same: Callable[[], bool] = lambda: True) -> None:
    """Give a damaged database the contents of ``fresh`` in one SQLite transaction. Whoever has it open, in this program or
    another, goes on with the new contents, and a power cut leaves the old or the new file, never half of one. ``same``
    says whether the file is still the one ``fresh`` was made from."""
    for again in (True, False):
        written = False
        try:
            with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as db, closing(sqlite3.connect(fresh)) as new:
                try:
                    db.execute("SELECT count(*) FROM sqlite_master").fetchone()  # it also finds out how the file is shared
                except _FAILS as error:
                    if again and getattr(error, "sqlite_errorcode", 0) & 255 == sqlite3.SQLITE_NOTADB:
                        raise
                until = time.monotonic() + 5

                def waited(status, _left, _all) -> None:
                    if status not in {sqlite3.SQLITE_OK, sqlite3.SQLITE_DONE} and time.monotonic() > until:
                        raise TimeoutError("another program is using the file")
                db.setconfig(sqlite3.SQLITE_DBCONFIG_RESET_DATABASE, True)  # its old pages count for nothing
                if not same():
                    raise _Changed()
                new.backup(db, progress=waited, sleep=0.05)
                written = True
                db.setconfig(sqlite3.SQLITE_DBCONFIG_RESET_DATABASE, False)
                # SQLite numbered the tables from one again. Who has the file open must see that they are others now.
                db.execute(f"PRAGMA schema_version={int.from_bytes(os.urandom(4), 'big') >> 1}")
            with closing(sqlite3.connect(path, timeout=5)) as db:  # as everybody will see it from now on
                if db.execute("PRAGMA quick_check(1)").fetchone()[0] != "ok":
                    raise sqlite3.DatabaseError("the disk did not keep the repaired file")
            return
        except _FAILS as error:
            if getattr(error, "sqlite_errorcode", 0) & 255 in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                raise
            if not again:
                raise _NotKept(str(error)) from error if written else error
        # Its first part does not say any more how the file is written, so SQLite could not write it rightly.
        with closing(sqlite3.connect(fresh)) as new:
            _give_header(path, new)


def _give_header(path: Path, new: sqlite3.Connection) -> None:
    """A file without a readable first part does not say that it has a log, and then nobody can lock it while others have
    it open. Those hundred bytes are given back first; the damaged ones are in the copy."""
    size = new.execute("PRAGMA page_size").fetchone()[0]
    way = b"\2\2" if Path(str(path) + "-shm").exists() else b"\1\1"
    header = b"SQLite format 3\0" + size.to_bytes(2, "big") + way + b"\0\x40\x20\x20" + b"\0" * 76
    with _bytes_of(path) as file:
        os.lseek(file, 0, os.SEEK_SET)
        os.write(file, header)
        os.fsync(file)


def _with_readable_rows(path: Path, fill: Callable[[Path, Path], object] | None = None, *, rows: bool = True) -> tuple[Path, dict[str, int]]:
    """Keep a copy of a damaged database and put its readable rows in its place, in one step. ``fill`` gets the damaged and
    the new file, and puts the new one in order before anybody can read it."""
    _let_go(path)
    fresh = path.with_name(path.name + ".new")
    try:
        for last in (False, False, False, True):
            with closing(sqlite3.connect(path, timeout=5, isolation_level=None)) as still:
                kept, copied = _gather(still, path, fresh, fill, rows)
                version = None if last else _version(still)
                if still.in_transaction:
                    still.rollback()
                try:
                    # Who waited for the lock may be quicker than the writing over: what it saves then must not be lost.
                    _write_over(path, fresh, lambda: version is None or _version(still) == version)
                    return kept, copied
                except _NotKept:
                    raise  # the copy is all that is left of the old file
                except _Changed:
                    _forget_copy(kept)
                    continue
                except (sqlite3.Error, UnicodeDecodeError, OSError) as error:
                    _forget_copy(kept)
                    if isinstance(error, TimeoutError) or _name(path) in _in_use:
                        raise  # swapping a file others have open can end them
                    log.warning("%s could not be written over (%s), so another file takes its place", path, error)
            break
        return move_aside(path, fresh), copied
    finally:
        fresh.unlink(missing_ok=True)


def _gather(still: sqlite3.Connection, path: Path, fresh: Path, fill: Callable[[Path, Path], object] | None, rows: bool) -> tuple[Path, dict[str, int]]:
    """Make ``fresh`` with what can still be read, and a copy of the damaged file. ``still`` keeps everybody from writing to it."""
    fresh.unlink(missing_ok=True)
    os.close(os.open(fresh, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))  # private from its first byte
    os.chmod(fresh, stat.S_IMODE(path.stat().st_mode) | 0o600)  # then open to nobody the damaged one was closed to
    still.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)
    try:
        still.execute("PRAGMA writable_schema=ON")
        still.execute("BEGIN IMMEDIATE")
    except _FAILS as error:
        if not shows_damage(error):
            raise
    kept = _copied(path)
    try:
        copied = _copy_readable(path, fresh) if rows else {}
        if fill is not None:
            fill(path, fresh)
        return kept, copied
    except BaseException:
        _forget_copy(kept)
        raise


def _version(db: sqlite3.Connection) -> int | None:
    """A number that changes when another connection saves something; None when the file is too broken to tell."""
    try:
        return db.execute("PRAGMA data_version").fetchone()[0]
    except _FAILS:
        return None


def _forget_copy(kept: Path) -> None:
    for ending in ("", "-wal"):
        Path(str(kept) + ending).unlink(missing_ok=True)


READ_THROUGH = 64 * 1024 * 1024  # 30 ms; a larger file is only read through once it showed damage in use
_in_use: set[str] = set()  # the databases that were in order when they were opened, so somebody may have them open


def _a_text_is_broken(db: sqlite3.Connection, name: str) -> bool:
    """Looks into every text, which SQLite's own check does not: a broken page inside a long one leaves the file in order."""
    for table, sql in db.execute("SELECT name, sql FROM sqlite_master WHERE type='table'").fetchall():
        if not (sql or "").upper().startswith("CREATE VIRTUAL"):
            for _ in db.execute(f'SELECT * FROM "{table}" NOT INDEXED'):
                pass
    rule = _rules.get(name)
    return rule is not None and isinstance(rule.fill, WholeRecords) and any(
        db.execute(f"SELECT 1 FROM {place} LIMIT 1").fetchone() for place in rule.fill.places(db))


def _broken(path: Path) -> bool:
    """Whether SQLite calls this file damaged. Missing, empty, busy or refused is something else: whoever opens it next
    makes the tables, waits, or gets that error."""
    name = _name(path)
    for left in (2, 1, 0):
        try:
            size = path.stat().st_size
            if not size:
                return False
            with closing(sqlite3.connect(database_address(path.absolute(), 'rw'), uri=True, timeout=2)) as db:
                try:
                    db.execute("SELECT count(*) FROM sqlite_master").fetchone()
                    if size <= READ_THROUGH or name in _suspect:
                        # The longer check also finds an index that no longer fits its table.
                        check = "integrity_check" if name in _suspect else "quick_check"
                        if db.execute(f"PRAGMA {check}(1)").fetchone()[0] != "ok" or name in _suspect and _a_text_is_broken(db, name):
                            raise _no_database()
                        if name in _suspect:
                            _texts_read[name] = time.monotonic()
                except _FAILS:
                    db.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, True)  # its log stays as it is
                    raise
        except (OSError, sqlite3.Error, *_NO_TEXT) as error:
            if damaged(error) or _garbled(error):
                return True
            if not shows_damage(error):
                return False
            if not left:
                return True  # the disk refused the same read three times
            time.sleep(0.1)
            continue
        break
    _looked.add(name)
    _in_use.add(name)
    _suspect.discard(name)
    return False


def _refused(path: Path, error: BaseException) -> CannotRepair:
    return CannotRepair(f"Neyvia's file {path} is damaged and could not be moved aside ({getattr(error, 'strerror', None) or error}). "
                        "Close every other copy of Neyvia and start it again. Nothing was deleted.")


_turns: dict[str, threading.RLock] = {}
_WAIT = 60.0  # seconds one part of the service waits for another one's repair


@contextmanager
def _turn(path: Path, name: str):
    """One repair of a file at a time, here and in other programs. Whoever waits may hold something the repair needs, so
    nobody waits for ever."""
    turn = _turns.setdefault(name, threading.RLock())
    if not turn.acquire(timeout=_WAIT):
        raise CannotRepair(f"Neyvia's file {path} was damaged and is still being repaired. Please try again in a minute.")
    try:
        with file_transaction(path.with_name(path.name + ".recovery")):
            yield
    finally:
        turn.release()


def sound(path: Path, root: str | Path, sentence: str | Callable[[dict[str, int]], str] | None = None,
          fill: Callable[[Path, Path], object] | None = None, after: Callable[[], object] | None = None, *, apart: bool = True) -> bool:
    """Call before opening a database. True when it was damaged and is in order again. Without a ``sentence`` the store
    holds nothing of the person and starts empty without a word. ``fill`` gets the damaged and the new file before the new
    one counts. ``after`` makes the tables again, for a store that makes them only once."""
    name = _name(path)
    if name not in _rules and len(_rules) >= 256:
        _rules.pop(next((old for old in list(_rules) if old not in _essential), ""), None)
    _rules[name] = _Rule(root, sentence, fill, after)
    if name in _looked:
        return False
    if name in _in_vain and time.monotonic() - _in_vain[name][0] < _TRY_AGAIN:
        raise CannotRepair(str(_in_vain[name][1]))
    if not _broken(path):
        return False
    with _turn(path, name):
        if not _broken(path):
            return False  # somebody else has put it right while this one waited
        lately = [at for at in _repaired.get(name, ()) if time.monotonic() - at < 3600]
        if len(lately) >= _REPAIRS_AN_HOUR:
            raise CannotRepair(f"Neyvia's file {path} was repaired {len(lately)} times in the last hour and is damaged again. The disk "
                               "of this computer may be failing: copy what matters to you to another disk, then have it checked.")
        try:
            kept, copied = _with_readable_rows(path, fill, rows=sentence is not None)
        except (OSError, sqlite3.Error, UnicodeDecodeError) as error:
            refused = _refused(path, error)
            if isinstance(error, _NotKept):
                _repaired[name] = [*lately, time.monotonic()]  # its copy stays, and there must not be ever more of them
            if not isinstance(error, TimeoutError) and getattr(error, "sqlite_errorcode", 0) & 255 not in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
                _in_vain[name] = (time.monotonic(), refused)
            raise refused from error
        _in_vain.pop(name, None)
        _repaired[name] = [*lately, time.monotonic()]
        _suspect.discard(name)
        _looked.add(name)
        _in_use.add(name)
        if after is not None:
            after()
            if sentence is not None:
                _count_far_on(path, copied)
        if sentence is None:
            log.warning("%s was damaged. Neyvia makes it again; the old one is kept as %s", path, kept)
        else:
            # ``apart``: the caller may hold the lock of the bell or of the settings, so another thread tells it.
            report(root, path, kept, sentence if isinstance(sentence, str) else sentence(copied), apart=apart)
    return True


@contextmanager
def mending(path: Path, look: Callable[[], object] | None = None):
    """Around one use of a database by its own context manager: damage that shows is put right at once, and ``PutRight``
    says so to whoever used it. ``look`` is what looked at the file before, for a rule that may be forgotten by now."""
    began = time.monotonic()
    try:
        with _using(path) as outermost:
            yield
    except _FAILS as error:
        if not outermost or isinstance(error, (PutRight, ChatsUnreadable)) or not _worth_a_look(path, error):
            raise
        name = _name(path)
        look_again(path)
        if look is not None:
            look()
        elif name in _rules:
            sound(path, *_rules[name])
        if _repaired_since(path, began):
            raise PutRight() from error
        raise


def watched(place: Callable[..., Path], look: Callable[..., object] | None = None):
    """``mending`` above a context manager that opens a store some other place has looked at with ``sound``."""
    def around(opener):
        @wraps(opener)
        @contextmanager
        def used(*args, **kwargs):
            again = partial(look, *args, **kwargs) if look is not None else None
            if again is not None:
                again()
            with mending(place(*args, **kwargs), again), opener(*args, **kwargs) as db:
                yield db
        return used
    return around


def in_order(place: Callable[..., tuple[Path, str | Path]], sentence: str | Callable[[dict[str, int]], str] | None = None, *,
             after: Callable[..., object] | None = None, fill: Callable[[Path, Path], object] | None = None):
    """Put above the function that opens a store, a context manager or one that answers a connection. ``place`` gets the
    same arguments and says which file it is and for which folder the bell rings. ``after`` makes the tables of a store
    that makes them only once. Damage that shows in use is put right at once."""
    def look(*args, **kwargs) -> bool:
        path, root = place(*args, **kwargs)
        return sound(path, root, sentence, fill, partial(after, *args, **kwargs) if after is not None else None)

    def around(opener):
        if hasattr(opener, "__wrapped__"):  # a @contextmanager
            return watched(lambda *args, **kwargs: place(*args, **kwargs)[0], look)(opener)

        @wraps(opener)
        def opened(*args, **kwargs):
            look(*args, **kwargs)
            try:
                return opener(*args, **kwargs)
            except PutRight:
                return opener(*args, **kwargs)
            except _FAILS as error:
                if not shows_damage(error):
                    raise
                look_again(place(*args, **kwargs)[0])
            look(*args, **kwargs)
            return opener(*args, **kwargs)
        return opened
    return around


def open_again(path: Path, root: str | Path, opener: Callable[[], Opened], sentence: str | Callable[[dict[str, int]], str],
               after: Callable[[], object] | None = None, fill: Callable[[Path, Path], object] | None = None) -> Opened:
    """Open a database that is not opened before the service runs. ``opener`` makes its tables; it is called again when
    damage that shows later was put right, or ``after`` when more than that is needed. ``sentence`` says so in the bell; a function gets the number of rows by table."""
    sound(path, root, sentence, fill, after or opener, apart=False)
    try:
        return opener()
    except _FAILS as error:
        if not mend(path, error):
            raise
    return opener()


class ChatsUnreadable(sqlite3.DatabaseError):
    """The chat database holds the only copy of the chats, so Neyvia never replaces it: it says what the person can do."""

    sqlite_errorcode, sqlite_errorname = sqlite3.SQLITE_CORRUPT, "SQLITE_CORRUPT"

    def __init__(self, path: Path):
        super().__init__(
            f"Neyvia cannot read its chats, because the file {path} is damaged. Neyvia has not deleted anything. "
            "Close Neyvia and copy that file to a safe place, with the files beside it that end in -wal and -shm. "
            "Then put back a copy from your own backup, or move the damaged files away to start with an empty chat list.")


def report(root: str | Path | None, path: Path, kept: Path, sentence: str, *, apart: bool = False) -> None:
    log.warning("%s could not be read. It is kept as %s", path, kept)
    if root is None:  # a command without a service has no bell, only its own output
        return
    notice(root, path.name, kept.name, sentence, f"The damaged file is kept as {kept}.", apart=apart)


def notice(root: str | Path, name: str, transition: str, sentence: str, detail: str, *, apart: bool = False) -> None:
    """One line for the bell about a file or folder that Neyvia had to put right by itself."""
    with _lock:
        _untold.append((Path(root), "damaged-file:" + name, transition, sentence, detail))
        waiting = _starting is not None  # the bell itself may not be open yet; started() tells it
    if waiting:
        return
    if apart:
        threading.Thread(target=tell, name="neyvia-damaged-file-notice").start()  # a short command waits for it at its end
    else:
        tell()


_said: set[str] = set()


def say_once(root: str | Path, path: Path, sentence: str) -> None:
    """Something the person should know about one of Neyvia's files that is not used and stays as it is."""
    with _lock:
        if str(path) in _said:
            return
        _said.add(str(path))
        _untold.append((Path(root), "damaged-file:" + path.name, hashlib.sha256(str(path).encode("utf-8", "replace")).hexdigest()[:16], sentence, f"The file is {path}."))
        waiting = _starting is not None
    log.warning("%s The file is %s", sentence, path)
    if not waiting:
        tell()


def say(root: str | Path, name: str, transition: str, sentence: str) -> None:
    """Something else the person should know from the start, found while a store is being opened: told once it is open."""
    with _lock:
        _untold.append((Path(root), name, transition, sentence, ""))
        waiting = _starting is not None
    if not waiting:
        threading.Thread(target=tell, name="neyvia-start-notice").start()


_TELL_AGAIN = (5, 60, 600)  # seconds; the bell's own file may be the damaged one
_failed_to_tell = 0


def tell() -> None:
    """Put what was found in the bell. Never fails: the files are already safe. What the bell does not take now is told
    a little later."""
    global _failed_to_tell
    with _lock:
        rows, _untold[:] = list(_untold), []
    left = []
    for root, name, transition, sentence, detail in rows:
        try:
            from .ui_command_bus import state_root
            if not (state_root(root) / ".agent_control" / "ui_commands.sqlite3").exists():
                continue  # a scratch folder: nobody looks at its bell
            from .neyvia_notify import raise_attention
            raise_attention(root, "job", "job:" + name, "done", "Neyvia", sentence, transition=transition,
                            report={"text": f"{sentence} {detail}".strip(), "lines": []})
        except Exception:  # noqa: BLE001
            log.warning("could not tell about %s", name, exc_info=True)
            left.append((root, name, transition, sentence, detail))
    with _lock:
        _untold[:0] = left
        _failed_to_tell = _failed_to_tell + 1 if left else 0
        wait = _TELL_AGAIN[_failed_to_tell - 1] if 0 < _failed_to_tell <= len(_TELL_AGAIN) else None
    if wait is not None:
        again = threading.Timer(wait, tell)
        again.name, again.daemon = "neyvia-tell-again", True
        again.start()
