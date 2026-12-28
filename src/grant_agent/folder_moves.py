"""A project folder that got another name or place takes along what Neyvia keeps for it.

Memories, learned rules and plans are filed under the path of their folder. After a rename they are all still there, but
no chat in the folder is told them any more. Neyvia never guesses that two folders are one project: it asks the person with
an ordinary approval card (``offer``), when they point a chat at another folder and the earlier one is gone, or when they
open a Git project whose earlier folder beside it is gone (``opened``). Only a move the person makes in Neyvia's own Files
needs no question (``moved``).

What comes along: memories and pinned notes with their history, learned rules, the project brief, what was done in earlier
tasks, what was proved, the project's colleagues, night tasks (they wait until the person starts them again), planned chats
and routines, and rules that only limit agents. What does not: every permission for the old folder. It is asked for again.

A yes is written down first, and every step can be done twice, so one that was cut off is finished at the next start
(``finish``). Nothing the new folder already has is replaced.
"""
from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import re
import sqlite3
import subprocess
import threading
import time
from contextlib import closing
from pathlib import Path

from .service_handover import _elsewhere, _pieces, _same_place, _short
from .state_recovery import database_address
from .ui_command_bus import bus_for, now, state_root

log = logging.getLogger(__name__)
KEY = "folder-notes:"  # the question about one pair of folders
JOURNAL = "folder-notes:moves"  # every yes that is not carried out completely yet
CAME = "folder-notes:came"  # folder -> where its notes went: named as before again, it is asked about
MARKS = "folder-notes:marks"  # checkout -> hash of its first commit and its remote addresses
MOST_TRIES, MOST_MARKS = 5, 500
NIGHT_TASK = "This task's folder has another name or place now. Start the task again to let it work there."
_NARROW = ("read-only", "plan", "ask", "manual", "default")  # permission modes of a colleague that are nobody's extra permission
_DRIVE_LETTERS = os.name == "nt"  # the top folder is there only while its disk is
_working = threading.RLock()


# ---- is it the same folder? ---------------------------------------------------------------------

def _drive(path: str) -> str:
    """The disk or share a path is on, as far as its text says."""
    pieces = _pieces(path)
    if _short(path).startswith(("\\\\", "//")):
        return "/".join(pieces[:4])
    return pieces[0] if re.match(r"[A-Za-z]:", pieces[0]) else "/".join(pieces[:3])


def _can_be_away(path: str) -> bool:
    """On a disk that can be unplugged, or on another computer."""
    if _elsewhere(path):
        return True
    if os.name != "nt" or not re.match(r"[A-Za-z]:", _short(path)):
        return False
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(_short(path)[:2] + "\\") == 2


def gone(old: Path | str, new: Path | str) -> bool:
    """Whether the folder ``old`` is no longer there although its disk is. A disk that is unplugged, or a network folder that
    does not answer, says nothing about a rename. ``new`` is a folder that was just looked at."""
    old, new = Path(old), Path(new)
    if not old.is_absolute() or _can_be_away(str(old)) and _drive(str(old)) != _drive(str(new)):
        return False
    try:
        if os.path.lexists(old):  # another spelling of one folder ("Website", "website"), or a link left in the old place
            return str(old) != str(new) and os.path.samefile(old, new)
        above = next(parent for parent in old.parents if os.path.lexists(parent))
        # An empty folder there may be the place where a disk appears when it is connected.
        return above == new.parent or (above != Path(old.anchor) or _DRIVE_LETTERS) and any(not name.startswith(".") for name in os.listdir(above))
    except (OSError, StopIteration):
        return False


def _left(old: Path, new: Path, moved: bool) -> bool:
    """``gone``, or Neyvia moved it there itself (``moved``): then it needs no look at a disk that may be unplugged by now."""
    if gone(old, new):
        return True
    return moved and (_can_be_away(str(old)) and _drive(str(old)) != _drive(str(new)) or not os.path.lexists(old))


def _as_filed(old: Path, new: Path) -> Path:
    """The path memories are filed under: a chat may have saved it through a link above the folder (/tmp on a Mac). The
    folder itself is not followed, it may be a link to its new place by now."""
    if _can_be_away(str(old)) and _drive(str(old)) != _drive(str(new)):
        return old
    return Path(os.path.realpath(old.parent)) / old.name


def _pair(old: Path, new: Path) -> tuple[Path, Path]:
    """The two folders that were renamed. A chat may work in a part of a Git project: then the project is what moved."""
    from .task_memory import repository_at, storage_directory
    one, other, found = old, new, (old, new)
    while True:
        if (other / ".git").exists() and (storage_directory() / f"cues-{repository_at(one)}.sqlite3").is_file() and gone(one, other):
            found = one, other
        if one.name != other.name or one.parent == other.parent or one.parent == one or other.parent == other:
            return found
        one, other = one.parent, other.parent


def _place(old: Path, new: Path):
    """``where(folder)``: the new place of the folder that was renamed, or of one that lay in it and came along; else None.
    ``named``: also of one that is only named and need not exist."""
    before = _pieces(str(old))

    def where(folder, *, named: bool = False) -> Path | None:
        if not isinstance(folder, str) or not folder or _pieces(folder)[:len(before)] != before:
            return None
        place = new.joinpath(*_pieces(folder, compare=False)[len(before):])
        return place if named or place == new or place.is_dir() else None
    return where


# ---- what is filed for it -----------------------------------------------------------------------

def _shared_store(root: Path) -> Path:
    from .task_memory import scoped_storage_root, storage_directory
    if scoped_storage_root() is not None:
        return storage_directory() / "cues-private.sqlite3"
    return root / ".agent_control" / "private_memory" / "store.sqlite3"


def _rows(path: Path, query: str, values=()) -> list[sqlite3.Row]:
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=5)) as db:
            db.row_factory = sqlite3.Row
            return db.execute(query, values).fetchall()
    except sqlite3.Error:  # damaged, or without this table: whoever writes it puts it right
        return []


def _filed(root: Path, old: Path, where) -> list[tuple[Path, str, str, Path]]:
    """(memory file, owner, project, new folder) of everything remembered for the folder and for projects inside it. The file
    of a Git project is named after the path it had, so the folders Neyvia knows are tried."""
    from .task_memory import repository_at, storage_directory
    bus, shared = bus_for(root), _shared_store(root)
    scopes = _rows(shared, "SELECT owner,project,path FROM scopes")
    found = [(shared, row["owner"], row["project"], place) for row in scopes if (place := where(row["path"]))]
    known = {str(old), *(row["path"] or "" for row in scopes), *(bus.get("projects") or {})}
    for chat in (bus.get("sessions") or {}).values():
        known |= {value for key in ("executionFolder", "project") if isinstance(chat, dict) and isinstance(value := chat.get(key), str)}
    folders = {}
    for path in known:
        if where(path):
            for folder in (Path(path), *Path(path).parents):  # a chat may work in a part of a Git project
                if not (place := where(str(folder))):
                    break
                folders[str(folder)] = place
    for folder, place in folders.items():
        identity = repository_at(folder)
        source = storage_directory() / f"cues-{identity}.sqlite3"
        found += [(source, row["owner"], identity, place) for row in _rows(source, "SELECT owner FROM scopes WHERE project=?", (identity,))]
    return found


def kept(root, old, new) -> dict:
    """How many notes and memories are filed for the folder ``old``, and whether Neyvia learned something else there."""
    from . import learned_rules, project_brief
    from .memory_scope import WRITTEN_AGAIN
    root, old = Path(state_root(root)), Path(old)
    where, notes = _place(old, Path(new)), 0
    for source, owner, project, _ in _filed(root, old, where):
        for row in _rows(source, "SELECT data FROM memories WHERE owner=? AND project=? AND status IN ('active','pending')", (owner, project)):
            notes += (json.loads(row["data"]).get("provenance") or {}).get("kind") not in WRITTEN_AGAIN
    try:
        rules = learned_rules.load(root)["rules"]
        learned = any(isinstance(rule, dict) and rule.get("status") == "active" and where(str(rule.get("scope") or "")) for rule in rules)
    except OSError:
        learned = False
    return {"notes": notes, "learned": learned or project_brief.store_path(old, root).is_file()}


def _something(found: dict) -> bool:
    return bool(found["notes"] or found["learned"])


# ---- the question -------------------------------------------------------------------------------

def _question(old: Path, new: Path) -> str:
    return KEY + hashlib.sha256(json.dumps([_pieces(str(old)), _pieces(str(new))]).encode("utf-8", "surrogatepass")).hexdigest()


def _open_questions(bus) -> list[tuple[str, dict]]:
    with bus.connect() as db:
        rows = db.execute("SELECT key,value FROM state WHERE key LIKE 'approval:%'").fetchall()
    asked = [(row["key"][9:], json.loads(row["value"])) for row in rows]
    return [(identity, request) for identity, request in asked if str(request.get("key") or "").startswith(KEY) and not request.get("resolvedAt")]


def _not_a_project(root: Path, folder: Path) -> bool:
    from .connected_sessions.projectless import owns
    return owns(root, str(folder)) or folder == Path.home() or folder == root or folder in root.parents


def offer(root, old, new, *, session: str = "", moved: bool = False) -> dict | None:
    """Ask the person whether what is kept for ``old`` comes along to ``new``. None when there is nothing to ask.
    ``moved``: Neyvia moved the folder there itself."""
    from .neyvia_workspace_tools import workspace_for
    if not old or not new:
        return None
    root, new = Path(state_root(root)).resolve(), Path(new).resolve()
    old, new = _pair(_as_filed(Path(old), new), new)
    if _same_place(str(old), str(new)) or new in old.parents or not new.is_dir() or _not_a_project(root, old) or _not_a_project(root, new) or not _left(old, new, moved):
        return None
    found = kept(root, old, new)
    if not _something(found):
        return None
    count = found["notes"]
    what = (f"{count} {'note' if count == 1 else 'notes'}" + (" and what it learned there" if found["learned"] else "")) if count else "what it learned there"
    return workspace_for(root).require_approval(
        _question(old, new),
        f"The folder {old} is not there any more. If it is {new} now, Neyvia can bring along what it kept for it: {what}. "
        "Planned chats and routines then go on in the new folder. Night tasks wait until you start them again, and what you allowed "
        "for the old folder is asked again. If these are two different projects, choose no: the notes then stay with the old folder.",
        {"from": str(old), "to": str(new), **found, **({"moved": True} if moved else {})}, always_ask=True,
        title=f"Bring the notes of {old.name} along to {new.name if new.name != old.name else 'its new place'}?", session=session)


def answered(tools, identity: str, asked: dict) -> dict:
    """The person said yes to the question: it counts for this one move."""
    if asked.get("resolvedAt"):
        if asked.get("decision") == "approve":
            return {"approved": True, "id": identity}
        raise ValueError("This question is out of date. Nothing was changed.")
    old, new = Path(asked["details"]["from"]), Path(asked["details"]["to"])
    moved = asked["details"].get("moved") is True
    if not _left(old, new, moved):
        tools.resolve_approval(identity, asked, "replaced")  # a later rename is a question of its own
        raise ValueError(f"{old} is there again, or its disk is not connected, so its notes stay with it. Nothing was moved.")
    if not new.is_dir():
        raise ValueError(f"{new} is not there at the moment. Nothing was moved. Answer again when it is back, or choose no.")
    with tools.lock:
        _write_down(tools.bus.root, old, new, moved=moved)  # first: a yes that is cut off is carried out at the next start
        answer = tools._approve(identity)
        tools.owner_bus().put("grant:" + asked["key"], False)  # the same rename later is a question of its own
        for other, request in _open_questions(tools.owner_bus()):
            if _same_place(request["details"]["from"], str(old)):
                tools.resolve_approval(other, request, "replaced")  # the notes can go to one place only
        finish(tools.bus.root)
    return answer


def asked_for_chat(broker, session_id: str, before: str | None, folder: str) -> dict | None:
    """The person pointed a chat at another folder."""
    try:
        return (offer(broker.root, before, folder, session=session_id) if before else None) or opened(broker.root, folder, session=session_id)
    except Exception:  # noqa: BLE001 - the chat's folder is changed; the question can come the next time
        log.warning("Neyvia could not look whether the notes of the earlier folder come along", exc_info=True)
        return None


# ---- a Git project that is opened under another name --------------------------------------------

def _mark(checkout: Path) -> str:
    """What stays the same when a checkout is renamed: its first commit and where it comes from. "" when it has no such thing."""
    from .git_look import run

    def ask(*args):
        done = run(checkout, *args, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20)
        return done.stdout.split("\n") if done.returncode == 0 else []
    if ask("rev-parse", "--is-shallow-repository")[:1] != ["false"]:
        return ""
    first = sorted(filter(None, ask("rev-list", "--max-parents=0", "HEAD")))
    # Only a hash of them is kept, without a name and password an address may hold.
    remotes = sorted({re.sub(r"://[^/@]*@", "://", line.partition(" ")[2].strip()) for line in ask("config", "--get-regexp", r"^remote\..*\.url$") if line})
    return hashlib.sha256("\n".join([*first, "", *remotes]).encode("utf-8")).hexdigest() if first and any(remotes) else ""


def opened(root, folder, *, session: str = "") -> dict | None:
    """The person works in this folder. When it is a Git project Neyvia sees here for the first time, and the same one lay
    beside it in a folder that is gone, that one was renamed: ask. The same when its notes went to another folder and that
    is gone now. Anything less certain is left alone."""
    from .task_memory import repo_identity
    folder = Path(folder)
    went = (bus_for(Path(state_root(root))).get(CAME) or {}).get(str(folder))
    if went and (asked := offer(root, went, folder, session=session)):
        return asked
    checkout = next((parent for parent in (folder, *folder.parents) if (parent / ".git").is_dir()), None)
    if checkout is None:
        return None
    bus = bus_for(Path(state_root(root)))
    if str(checkout) in (bus.get(MARKS) or {}):
        return None
    try:
        checkout, mark = repo_identity(checkout)[0], _mark(checkout)
    except (OSError, ValueError, UnicodeError):  # not a repository Git can read; a time-out is an OSError too
        return None
    except Exception:  # noqa: BLE001 - subprocess.TimeoutExpired: a very long history is not asked about again
        mark = ""
    marks = bus.get(MARKS) or {}
    bus.update(MARKS, {str(checkout): mark})
    if len(marks) > MOST_MARKS:
        bus.put(MARKS, dict(list((bus.get(MARKS) or {}).items())[-MOST_MARKS:]))
    if not mark:
        return None
    before = [path for path, other in marks.items() if other == mark and Path(path) != checkout and Path(path).parent == checkout.parent
              and gone(path, checkout)]
    return offer(root, before[0], checkout, session=session) if len(before) == 1 else None


def place_now(root, folder) -> Path | None:
    """Where a folder that is gone seems to be now: where its notes went, or the one Git project beside it with the same first
    commit and address. Only to be named to the person; None when nothing or more than one fits."""
    folder, bus = Path(folder), bus_for(Path(state_root(root)))
    came, marks, until = bus.get(CAME) or {}, bus.get(MARKS) or {}, time.monotonic() + 5
    for old in (folder, *folder.parents):
        # They are filed under the real folder; the chat may name it through a link (on a Mac /var is one).
        filed = next((name for name in (str(old), os.path.join(os.path.realpath(old.parent), old.name)) if name in came or name in marks), "")
        place = Path(came[filed]) if filed in came else None
        if place is None and marks.get(filed) and not _can_be_away(str(old)):
            same = []
            try:
                beside = [entry.path for entry in os.scandir(old.parent) if entry.is_dir(follow_symlinks=False)]
                for path in beside:
                    if time.monotonic() > until:
                        return None
                    if os.path.isdir(os.path.join(path, ".git")) and _mark(Path(path)) == marks[filed]:
                        same.append(Path(path))
            except (OSError, ValueError, subprocess.TimeoutExpired):
                return None
            place = same[0] if len(same) == 1 else None
        if place is not None:
            place = place / folder.relative_to(old)
            return place if place.is_dir() else None
    return None


def look_at(root, folder, *, session: str = "") -> None:
    """``opened`` beside the work: a chat never waits for it."""
    def look():
        try:
            opened(root, folder, session=session)
        except Exception:  # noqa: BLE001
            log.warning("Neyvia could not look whether a project was renamed", exc_info=True)
    threading.Thread(target=look, name="neyvia-folder-renamed", daemon=True).start()


# ---- a move in Neyvia's own Files ---------------------------------------------------------------

def moved(root, old, new, *, by_person: bool) -> None:
    """Files moved this folder, or Undo moved it back. The person's own move takes the notes along; after an agent's the
    person is asked, and also when the new place already has notes of its own."""
    try:
        old, new = Path(old), Path(new)
        if not new.is_dir() or new.is_symlink():
            return
        from .neyvia_workspace_tools import workspace_for
        tools = workspace_for(root)
        for identity, request in _open_questions(tools.owner_bus()):
            if _same_place(request["details"]["from"], str(new)):
                tools.resolve_approval(identity, request, "replaced")  # it is back where the question said it was gone
        root = Path(state_root(root)).resolve()
        if not _something(kept(root, old, new)):
            return
        if not by_person or _something(kept(root, new, old)):
            offer(root, old, new, moved=True)
            return
        with tools.lock:
            _write_down(root, old, new, moved=True)
            finish(root)
    except Exception:  # noqa: BLE001 - the folder is moved; a chat that is pointed at it asks again
        log.warning("the notes of a moved folder did not follow", exc_info=True)


# ---- the move -----------------------------------------------------------------------------------

def _write_down(root, old: Path, new: Path, *, moved: bool = False) -> None:
    bus_for(Path(root)).update(JOURNAL, {hashlib.sha256(f"{old}\n{new}".encode("utf-8", "surrogatepass")).hexdigest()[:24]:
                                         {"from": str(old), "to": str(new), "at": now(), "tries": 0, **({"moved": True} if moved else {})}})


def finish(root) -> None:
    """Carry out every move that was agreed to and is not complete. Called after a yes and when the service starts."""
    root = Path(state_root(root)).resolve()
    if not (root / ".agent_control" / "ui_commands.sqlite3").is_file():
        return
    with _working:
        bus = bus_for(root)
        for name, entry in sorted((bus.get(JOURNAL) or {}).items(), key=lambda item: str(item[1].get("at"))):
            old, new = Path(entry["from"]), Path(entry["to"])
            if not new.is_dir():
                continue  # its disk may be away
            moving = _left(old, new, entry.get("moved") is True)
            if moving:
                bus.update(CAME, {str(old): str(new)})
            done = not moving or _carry(root, old, new) or entry.get("tries", 0) + 1 >= MOST_TRIES
            with bus.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT value FROM state WHERE key=?", (JOURNAL,)).fetchone()
                left = json.loads(row[0]) if row else {}
                if done:
                    left.pop(name, None)
                elif name in left:
                    left[name]["tries"] = left[name].get("tries", 0) + 1
                db.execute("INSERT OR REPLACE INTO state VALUES(?,?)", (JOURNAL, json.dumps(left)))


def _carry(root: Path, old: Path, new: Path) -> bool:
    from . import learned_rules, project_brief, service_handover
    from .memory_scope import repository_scope
    from .task_memory import _repo_identity
    repository_scope.cache_clear()  # asked before the folder was there, it answered "no Git project"
    _repo_identity.cache_clear()
    where, complete = _place(old, new), True
    for step in (lambda: _memories(root, old, where), lambda: _episodes(root, old, where), lambda: learned_rules.follow_moved_data(root, where),
                 lambda: project_brief.follow_moved_data(root, where),
                 lambda: service_handover._follow_night_tasks(root, where, NIGHT_TASK, running=False), lambda: _colleagues(root, where),
                 lambda: _planned(root, where), lambda: _limits(root, where), lambda: _promises(root, where), lambda: _choices(root, where)):
        try:
            step()
        except Exception:  # noqa: BLE001 - one file nobody can read keeps none of the others back; it is tried again
            log.warning("something kept for a renamed folder did not follow yet", exc_info=True)
            complete = False
    return complete


def _memories(root: Path, old: Path, where) -> None:
    from .cue_memory import CueMemoryStore, MemoryContext, binding_changed
    from .memory_scope import _file_under, _take_from
    for source, owner, project, place in _filed(root, old, where):
        context = MemoryContext(root, owner, place)
        if context.project == project:
            continue
        store = CueMemoryStore(context)
        with store.connect() as db:
            if store.path == source:
                scope = db.execute("SELECT * FROM scopes WHERE owner=? AND project=?", (owner, project)).fetchone()
                if scope is not None:
                    _file_under(db, owner, scope, context.project, str(context.place))
                continue
            _take_from(store, db, source, lambda path: None, only=project)
        # Now they are safe in the new file. Only what arrived there leaves the old one; the marks of private chats stay in both.
        there = {row["id"] for row in _rows(store.path, "SELECT id FROM memories WHERE owner=? AND project=?", (owner, context.project))}
        with closing(sqlite3.connect(database_address(source, "rw"), uri=True, timeout=5)) as db, db:
            db.execute("PRAGMA secure_delete=ON")
            db.executemany("DELETE FROM memories WHERE owner=? AND project=? AND id=?", [(owner, project, identity) for identity in there])
    with CueMemoryStore._ready_lock:
        CueMemoryStore._ready.clear()
    binding_changed()


def _episodes(root: Path, old: Path, where) -> None:
    """What was done in earlier tasks. The earlier file keeps its own record: tasks are told apart by their id."""
    from .task_memory import (EPISODES_DAMAGED, _database, _folder_identity, _take_episodes, database_path, make_missing_tables, repository_at,
                              scope_identity, storage_directory)
    from .state_recovery import sound
    places = {str(old): where(str(old)), **{path: place for path in (bus_for(root).get("projects") or {}) if (place := where(path))}}
    for path, place in places.items():
        for name in (repository_at(path), "folder-" + _folder_identity(path)):
            source = storage_directory() / f"{name}.sqlite3"
            if not source.is_file() or source == database_path(place):
                continue
            sound(source, root, EPISODES_DAMAGED, fill=make_missing_tables)
            with _database(place) as db, closing(sqlite3.connect(database_address(source), uri=True, timeout=5)) as there:
                there.row_factory = sqlite3.Row
                db.execute("BEGIN IMMEDIATE")
                _take_episodes(db, there, scope_identity(place)[0])


def _colleagues(root: Path, where) -> None:
    from .nightshift import folder_lock_key
    path = root / ".agent_control" / "nightshift.sqlite3"
    moving = [(row, place) for row in _rows(path, "SELECT project,name,body FROM colleagues") if (place := where(row["project"]))]
    if not moving:
        return
    with closing(sqlite3.connect(path, timeout=5)) as db, db:
        for row, place in moving:
            body = json.loads(row["body"])
            if body.get("permissionMode") not in _NARROW:
                body.pop("permissionMode", None)  # as every new colleague has it; more is the person's to allow again
            db.execute("UPDATE OR IGNORE colleagues SET project=?,body=? WHERE project=? AND name=?",
                       (folder_lock_key(place), json.dumps(body, ensure_ascii=False), row["project"], row["name"]))


def _planned(root: Path, where) -> None:
    """Chats and routines planned for later, and routines handed to a night task: they work in the new folder."""
    from .durability import atomic_write_json
    from .follow_ups import change_scopes

    def scope_there(scope: dict) -> dict:
        return {**scope, **{key: str(place) for key in ("folder", "workFolder") if (place := where(scope.get(key)))}}
    change_scopes(bus_for(root), scope_there)
    for path in (root / ".neyvia" / "workflows" / "grants").glob("*.json"):
        try:
            grant = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(grant, dict) and (place := where(grant.get("workFolder"))):
            atomic_write_json(path, {**grant, "workFolder": str(place)})


def _limits(root: Path, where) -> None:
    """The scopes an agent asked for and the person approved only ever limit a chat, so they stay in force in the new place."""
    from .permission_scopes import _path, follow_folder
    if _path(root).is_file():
        follow_folder(root, where)


def _promises(root: Path, where) -> None:
    from .prove.promises import Promises
    store = Promises(root)
    if not any(where(project) for project in store.projects()):
        return
    with store.edit() as rows:
        there = {(row["project"], row["claim"]) for row in rows}
        for row in rows:
            place = where(row["project"])
            if place and (str(place), row["claim"]) not in there:
                row["project"] = str(place)


def _choices(root: Path, where) -> None:
    """The choices for a project that hold Neyvia back. One that lets it do more is a permission, and is asked for again."""
    bus = bus_for(root)
    projects = bus.get("projects") or {}
    for path, row in projects.items():
        place = where(path)
        if place and isinstance(row, dict) and row.get("screenControl") == "ask_each_time":
            bus.update_row("projects", str(place), {}, {"name": place.name, "path": str(place), "screenControl": "ask_each_time"})
    with bus.connect() as db:
        db.execute("BEGIN IMMEDIATE")
        saved = db.execute("SELECT value FROM state WHERE key='settings'").fetchone()
        settings = (json.loads(saved[0]) if saved else None) or {}
        levels = settings.get("projectInitiative") or {}
        more = {str(place): level for path, level in levels.items() if level == "suggest" and (place := where(path)) and str(place) not in levels}
        if more:
            db.execute("INSERT OR REPLACE INTO state VALUES('settings',?)", (json.dumps({**settings, "projectInitiative": {**levels, **more}}),))
