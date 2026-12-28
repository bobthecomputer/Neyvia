"""What the desktop program asks of this app's Python before it starts the PC service.

``stop``: after an app update, end the service an earlier version of the app started. Never while an agent works,
unless the person asked for it.
``move``: bring the person's data out of the program's own folder, once: copy, compare, then switch. The old copy
stays where it is. When an older version was used again after that, the answer names the newer data it left there, and
``--use`` carries what the person chose: ``program`` (bring that over) or ``home`` (keep what is here). Nothing is deleted.
``owner``: which other program holds the port.

It runs as a file (``python -I service_handover.py stop ...``) before the packages are brought up to date, so it uses
psutil and the standard library only. The last line it prints is the answer, as JSON.
"""
from __future__ import annotations

import argparse
import calendar
from contextlib import closing, contextmanager
import functools
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import sys
import time
from urllib.parse import quote
import uuid

PLACES = ".agent_control/data_folder.json"  # where this data folder is, and where it was before
MARK = ".neyvia-home.json"  # in the data folder, once it is the one in use (src-tauri/src/pc_service.rs reads it)
ENTRY = "run_web_backend.py"
ACTIVE_RUNS = ("queued", "running", "waiting_approval", "waiting_input")
AGENTS = {"codex", "claude", "opencode", "hermes", "openclaw", "kimi", "grok", "agy", "cursor-agent", "gemini"}
SHELLS = {"zsh", "bash", "sh", "fish", "pwsh", "powershell", "cmd"}
# Work of Neyvia's own that runs in a process beside the service and is lost when that process ends.
OWN_WORK = {"grant_agent.neyvia_agent_cli", "grant_agent.harness_batches", "grant_agent.addon_runtime",
            "grant_agent.installed_programs", "grant_agent.neyvia_onboarding", "grant_agent.neyvia_evolver"}
# What the installer puts at the top of the program folder. Everything else in it came later and is the person's.
PROGRAM = {"MODULES.md", "VERSION", "backend-bundle-manifest.json", "backend-requirements.txt", ".claude-plugin", ".codex",
           "apps", "bin", "config", "docs", "manuals", "modules", "native", "packages", "plugins", "rust", "scripts",
           "sdk", "src", "src-tauri", "templates", "tools", "web", "__pycache__"}
# In these the person's own files lie between the shipped ones: settings, and skills saved for this folder.
SHARED = {"config", ".codex"}
# Project folders, and apps the person made beside the shipped ones, are opened by their full path, by chats too, so
# they stay where they are.
PROJECTS, APPS = "projects", "apps"


# ---------------------------------------------------------------- the running service

def _short(path: str) -> str:
    """Without Windows' long-path prefix, which the desktop program puts before a folder and other programs do not."""
    return path[4:] if path.startswith("\\\\?\\") and not path.upper().startswith("\\\\?\\UNC\\") else path


def _plain(path: str) -> str:
    """One spelling per file: without Windows' long-path prefix, links resolved, case folded where the system does."""
    return os.path.normcase(os.path.realpath(_short(path)))


def _option(args: list[str], name: str) -> str | None:
    for index, value in enumerate(args):
        if value == name and index + 1 < len(args):
            return args[index + 1]
        if value.startswith(name + "="):
            return value[len(name) + 1:]
    return None


def _args(process) -> list[str]:
    import psutil
    try:
        return process.cmdline()
    except (psutil.Error, OSError, SystemError):  # SystemError: psutil on a Mac, for a program that is just ending
        return []


def services(port: int, scripts: list[str]) -> list:
    """The processes that run one of these entry scripts on this port. On Windows a virtual environment's python.exe
    starts the real one with the same arguments, so one service is two processes there."""
    import psutil
    wanted = {_plain(script) for script in scripts}
    found = []
    for process in psutil.process_iter():
        args = _args(process)
        script = next((arg for arg in args[1:] if arg.endswith(".py")), "")  # what it runs, not what it was told about
        if script.endswith(ENTRY) and _plain(script) in wanted and _option(args, "--port") == str(port):
            found.append(process)
    return found


def _below(processes: list) -> list:
    """Everything these processes started that still belongs to them. Codex's own server is started apart from the
    service on purpose and is not in here: a turn on it goes on, and the next service follows it."""
    import psutil
    own, found = {process.pid for process in processes}, {}
    for process in processes:
        try:
            for child in process.children(recursive=True):
                if child.pid not in own:
                    found[child.pid] = child
        except psutil.Error:
            continue
    return list(found.values())


@functools.cache
def _mac_process_alive():
    # The desktop runs this file with -I, before the package is installed.
    # Load only its standard-library sibling, never the project or cwd.
    import runpy
    return runpy.run_path(str(Path(__file__).with_name("chat_run_control.py")))["process_alive"]


def _agent_gone(updated: float, agent: dict) -> bool:
    """The run's agent process has ended and nothing changed for two minutes: stuck, not working."""
    if not agent.get("pid") or time.time() - updated < 120:
        return False
    if sys.platform == "darwin":
        return not _mac_process_alive()(agent["pid"], agent.get("startedAt"), updated)
    import psutil
    try:
        started = psutil.Process(int(agent["pid"])).create_time()
    except (psutil.Error, TypeError, ValueError):
        return True
    return bool(agent.get("startedAt")) and abs(started - float(agent["startedAt"])) > 2.0


def _database_address(path: Path) -> str:
    """``state_recovery.database_address`` for this file, which also runs alone, without the rest of Neyvia."""
    text = quote(os.fsencode(path.resolve()))
    return ("file://" if text.startswith("/") else "file:") + text + "?mode=ro"


def _working_chats(root: str, pids: set[int], everything: bool) -> int:
    database = Path(root) / ".agent_control" / "connected_chats.sqlite3"
    if not database.is_file():
        return 0
    db = sqlite3.connect(_database_address(database), uri=True, timeout=5)
    try:
        columns = {row[1] for row in db.execute("PRAGMA table_info(connected_session_runs)")}
        birth = "owner_started" if "owner_started" in columns else "0"
        rows = db.execute(f"SELECT pid, updated, state, data, {birth} FROM connected_session_runs WHERE state IN (?,?,?,?)",
                          ACTIVE_RUNS).fetchall()
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return 0
        raise
    finally:
        db.close()
    count = 0
    for pid, updated, state, data, birth in rows:
        if pid not in pids:
            continue  # left by a service that is gone
        if sys.platform == "darwin" and not _mac_process_alive()(pid, birth, updated):
            continue  # a restarted service was assigned the old one's number
        try:
            info = json.loads(data or "{}")
        except ValueError:
            info = {}
        if state == "running" and info.get("detachedHost") and not everything:
            continue  # it runs on Codex's own server and goes on without this service
        if not _agent_gone(float(updated or 0), info.get("agentProcess") or {}):
            count += 1
    return count


def _is_work(process) -> bool:
    import psutil
    args = _args(process)
    if not args:
        return False
    module = args[args.index("-m") + 1] if "-m" in args[:-1] else ""
    if module == "grant_agent.cli":
        return "mission-watchdog" not in args
    if module in OWN_WORK:
        return True
    try:
        name = process.name().casefold().removesuffix(".exe")
        if name in AGENTS:
            # A server that waits for the next turn, a version check and the turn loop's one-shot checker are no turn.
            return not {"app-server", "serve", "--version", "--no-session-persistence"} & set(args)
        # A command the person has running in Neyvia's terminal: a shell started plain (pwsh -NoLogo, zsh -l) that runs
        # something. One started for a script or a single command is a helper's.
        plain = all(arg.startswith("-") and arg.casefold() not in {"-c", "-command", "-file", "-encodedcommand"} for arg in args[1:])
        return name in SHELLS and plain and bool(process.children())
    except psutil.Error:
        return False


def working(found: list, everything: bool = False) -> int:
    """How many things a stop of this service would cut off right now."""
    pids = {process.pid for process in found}
    roots = {root for process in found if (root := _option(_args(process), "--root"))}
    chats = sum(_working_chats(root, pids, everything) for root in roots)
    if chats:
        return chats
    work = {process.pid: process for process in _below(found) if _is_work(process)}
    return sum(not _second_half(process, work) for process in work.values())


def _second_half(process, work: dict) -> bool:
    """On Windows a virtual environment's python.exe starts the real one with the same arguments: one piece of work."""
    import psutil
    if os.name != "nt":
        return False
    try:
        parent = work.get(process.ppid())
    except psutil.Error:
        return False
    return parent is not None and _args(parent)[1:] == _args(process)[1:]


def _ended(process) -> bool:
    import psutil
    try:
        # A finished program its own parent has not collected yet does nothing any more. Windows has none.
        return not process.is_running() or (os.name != "nt" and process.status() == psutil.STATUS_ZOMBIE)
    except psutil.NoSuchProcess:
        return True
    except psutil.Error:
        return False


def _end(processes: list, patience: float) -> list:
    import psutil
    for act in ("terminate", "kill"):
        for process in processes:
            try:
                getattr(process, act)()
            except psutil.Error:
                pass
        until = time.monotonic() + patience
        while (processes := [process for process in processes if not _ended(process)]) and time.monotonic() < until:
            time.sleep(0.1)
        if not processes:
            break
    return processes


def stop(port: int, scripts: list[str], *, force: bool = False, everything: bool = False, patience: float = 15) -> dict:
    """End the service on this port when it runs one of these scripts. ``everything`` also waits for turns that would
    survive a restart, for a stop after which the data moves to another folder."""
    found = services(port, scripts)
    if not found:
        return {"state": "none"}
    if not force:
        try:
            count = working(found, everything)
        except (OSError, sqlite3.Error) as exc:  # cannot tell, so nothing is cut off
            return {"state": "busy", "count": 0, "error": str(exc)[:300]}
        if count:
            return {"state": "busy", "count": count}
    helpers = _below(found)
    left = _end(found, patience) + _end(helpers, 5)
    if left:
        return {"state": "failed", "error": "The earlier Neyvia service did not stop."}
    return {"state": "stopped", "helpers": len(helpers)}


def owner(port: int) -> dict:
    """The program that listens on this port, by name, as far as this account may see it."""
    import psutil
    for process in psutil.process_iter():
        try:
            if any(row.status == psutil.CONN_LISTEN and row.laddr and row.laddr.port == port
                   for row in process.net_connections(kind="tcp")):
                return {"state": "found", "name": process.name().removesuffix(".exe")}
        except (psutil.Error, OSError, RuntimeError, SystemError):
            # A process can exit during macOS descriptor enumeration.
            continue
    return {"state": "none"}


# ---------------------------------------------------------------- the person's data

class CannotMove(RuntimeError):
    pass


def holds_data(root: Path) -> bool:
    """Neyvia has run with this folder. ``provisioning`` alone is a note about compiled files, not anybody's data, and
    ``.gitignore`` only keeps the folder out of Git (project_privacy.py)."""
    try:
        return any(entry.name not in ("provisioning", ".gitignore") for entry in os.scandir(root / ".agent_control"))
    except OSError:
        return False


def _last_used(root: Path) -> float:
    times = []
    for name in ("connected_chats.sqlite3", "connected_chats.sqlite3-wal", "ui_commands.sqlite3", "ui_commands.sqlite3-wal",
                 "neyvia_web_admin.json"):
        try:
            times.append((root / ".agent_control" / name).stat().st_mtime)
        except OSError:
            pass
    return max(times, default=0.0)


def _long(path: Path) -> str:
    """Windows opens paths over 260 characters only with this prefix."""
    text = os.path.abspath(path)
    return "\\\\?\\" + text if os.name == "nt" and not text.startswith("\\\\") else text


def _shipped(program: Path) -> dict[str, set[str]]:
    """Every file the installer wrote, as a/b/c, with its fingerprints, from the installer's own lists. A file that was
    rewritten for the public copy has another one in the list of the sources than in the list of what was packed."""
    found: dict[str, set[str]] = {}
    try:
        manifest = json.loads((program / "backend-bundle-manifest.json").read_text(encoding="utf-8"))
        for key in ("moduleSourceHashes", "requiredSourceHashes", "sourceHashes", "sharedHashes"):
            for name, digest in (manifest.get(key) or {}).items():
                found.setdefault(name, set()).add(str(digest))
    except (OSError, ValueError, AttributeError, TypeError):
        return {}
    return found


def _changed(path: str, shipped: set[str] | None) -> bool:
    if not shipped:
        return True
    with open(path, "rb") as reader:
        return hashlib.file_digest(reader, "sha256").hexdigest() not in shipped


def _persons_files(program: Path) -> tuple[list[tuple[str, os.stat_result]], list[str], list[str]]:
    """(files with their size and time, folders, what cannot be copied) that are the person's, relative to the folder."""
    base, shipped = _long(program), _shipped(program)
    files, folders, left = [], [], []

    def take(folder: str, relative: str, own: bool) -> None:
        with os.scandir(folder) as entries:
            for entry in sorted(entries, key=lambda item: item.name):
                name = f"{relative}/{entry.name}" if relative else entry.name
                if entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()):
                    if own:
                        left.append(name)  # what it points to stays where it is
                elif entry.is_dir(follow_symlinks=False):
                    if own:
                        folders.append(name)
                    take(entry.path, name, own)
                elif entry.is_file(follow_symlinks=False):
                    if own or (shipped and _changed(entry.path, shipped.get(name))):
                        files.append((name, entry.stat(follow_symlinks=False)))

    with os.scandir(base) as top:
        entries = sorted(top, key=lambda item: item.name)
    for entry in entries:
        if entry.name == PROJECTS:
            left.append(entry.name)
        elif entry.name == APPS and entry.is_dir(follow_symlinks=False):
            ours = {name.split("/")[1] for name in shipped if name.startswith(APPS + "/")}
            if ours:
                left += [f"{APPS}/{name}" for name in sorted(os.listdir(entry.path)) if name not in ours]
        elif entry.name in SHARED and entry.is_dir(follow_symlinks=False):
            take(entry.path, entry.name, False)
        elif entry.name in PROGRAM:
            continue
        elif entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()):
            left.append(entry.name)
        elif entry.is_dir(follow_symlinks=False):
            folders.append(entry.name)
            take(entry.path, entry.name, True)
        elif entry.is_file(follow_symlinks=False) and entry.name not in shipped:
            files.append((entry.name, entry.stat(follow_symlinks=False)))
    return files, folders, left


def _copy(source: str, target: str) -> None:
    """Copy one file and read the copy back: it has to be the same bytes, on the disk."""
    wrote = hashlib.sha256()
    with open(source, "rb") as reader, open(target, "xb") as writer:
        while chunk := reader.read(1 << 20):
            wrote.update(chunk)
            writer.write(chunk)
        writer.flush()
        os.fsync(writer.fileno())
    shutil.copystat(source, target, follow_symlinks=False)
    with open(target, "rb") as reader:
        if hashlib.file_digest(reader, "sha256").digest() != wrote.digest():
            raise CannotMove("A copied file is not the same as the original.")


STAMP = "%Y-%m-%dT%H:%M:%SZ"


def _patiently(action, *paths) -> None:
    """Rename or remove. Windows refuses while anything in a folder is open, and a virus scanner or the search index reads
    new files just after they are written, so there it is tried again for ten seconds."""
    for attempt in range(41):
        try:
            action(*paths)
            return
        except PermissionError:
            if os.name != "nt" or attempt == 40:
                raise
            time.sleep(.25)


def _write_mark(folder: Path, **facts) -> None:
    body = {"schema": "neyvia.data_home/1", "since": time.strftime(STAMP, time.gmtime()), **facts}
    part = folder / (MARK + ".part")
    part.write_text(json.dumps(body, indent=2) + "\n", encoding="utf-8")
    _patiently(os.replace, part, folder / MARK)


@functools.lru_cache(maxsize=16)
def moved_from(home: str) -> Path | None:
    """The program folder this data folder's content came from, when it did."""
    try:
        before = json.loads((Path(home) / MARK).read_text(encoding="utf-8")).get("movedFrom")
        return Path(before) if before else None
    except (OSError, ValueError, AttributeError, TypeError):
        return None


def _spellings(folder: Path) -> set[str]:
    """How earlier versions may have written this folder down. Only its text is compared with what they wrote: looking a
    stored path up could reach out to another computer."""
    return {os.path.normcase(_short(text)) for text in (str(folder), os.path.realpath(folder), os.path.realpath(_short(str(folder))))}


@functools.lru_cache(maxsize=16)
def _former(home: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """(the program's folder the data left, every folder that held this data's private chats)"""
    before = moved_from(home)
    left = tuple(sorted(_spellings(before))) if before else ()
    held = {*left, *(os.path.normcase(_short(row["path"])) for row in places(home)["before"] if row["for"] == "data")}
    return left, tuple(sorted(os.path.normcase(os.path.join(folder, ".neyvia", "chats")) for folder in held))


def now_at(home: Path, folder: Path | str) -> Path:
    """The folder that stands for ``folder`` since the data left the program's folder: the data folder for the program's,
    and its private chat folders for the ones in there and in every earlier place of the data folder. Every other folder
    stands for itself."""
    text = os.path.normcase(_short(str(folder)))
    left, chats = _former(str(home))
    if text in left:
        return Path(home)
    if os.path.dirname(text) in chats:
        return Path(home) / ".neyvia" / "chats" / os.path.basename(text)
    return Path(folder)


# ---------------------------------------------------------------- a data folder the person moved, copied or restored

def general_folder() -> str:
    """The folder that stands for the person's general preferences (memory_capture.global_context). It lies in their home
    folder, so it has another path for another user name."""
    return os.path.realpath(Path.home() / ".neyvia" / "task-memory" / "general-preferences")


def places(home: Path | str) -> dict:
    """{"data": path, "general": path, "before": [{"for": "data" or "general", "path", "left"}]}: where the service last
    ran with this data folder and where it was before. ``left`` names one departure, so each is followed once."""
    try:
        saved = json.loads((Path(home) / PLACES).read_text(encoding="utf-8"))
        rows = [row for row in saved["before"] if all(isinstance(row.get(key), str) and row[key] for key in ("for", "path", "left"))]
        return {"data": str(saved["data"]), "general": str(saved["general"]), "before": rows}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {"data": "", "general": "", "before": []}


def _pieces(path: str, *, compare: bool = True) -> list[str]:
    """The folders of a path, also of one that was written on Windows and is read on a Mac."""
    text = _short(path)
    if os.name == "nt" or re.match(r"[A-Za-z]:[\\/]|\\\\", text):
        text = (text.casefold() if compare else text).replace("\\", "/")
    return text.rstrip("/").split("/")


def _same_place(one: str, other: str) -> bool:
    return bool(one and other) and _pieces(one) == _pieces(other)


def _elsewhere(path: str) -> bool:
    """On another computer or a network drive: looking there can sign in to it, or wait for hours when it is away."""
    if _short(path).startswith(("\\\\", "//", "/Volumes/", "/net/", "/mnt/", "/media/")):
        return True
    if os.name != "nt" or not re.match(r"[A-Za-z]:", _short(path)):
        return False
    import ctypes
    return ctypes.windll.kernel32.GetDriveTypeW(_short(path)[:2] + "\\") == 4  # a drive letter for a folder on another computer


def _anothers(general: str) -> bool:
    """Whether the home folder that held these general preferences may still be somebody's: two people who sign in to one
    computer can use the same data folder, and each has preferences of their own."""
    owner = re.split(r"[\\/]\.neyvia[\\/]task-memory[\\/]", general)[0]
    return _elsewhere(owner) or os.path.lexists(owner)


def still_data(former: str) -> bool:
    """Whether Neyvia's data still lies in this earlier place, because the folder was copied, not moved."""
    return not _elsewhere(former) and holds_data(Path(former))


def moved_project(home: Path | str, former: str, folder: str) -> Path | None:
    """Where a project is that lay inside the data folder and came along with it: gone in the earlier place, here in this
    one. None for every other folder; a project outside the data folder is nobody's to move."""
    inside, rest = _pieces(former), _pieces(folder, compare=False)[len(_pieces(former)):]
    if not rest or _pieces(folder)[:len(inside)] != inside or ".." in rest or _elsewhere(folder):
        return None
    now = Path(home).joinpath(*rest)
    return now if now.is_dir() and not os.path.lexists(folder) else None


def _known_places(home: Path) -> set[str]:
    """The earlier places of a data folder from before Neyvia noted them: its watchdog writes down which folder it watches."""
    found = set()
    try:
        with open(home / ".agent_control" / "self_improvement_evidence" / "watchdog_history.jsonl", encoding="utf-8", errors="replace") as lines:
            for line in lines:
                if match := re.search(r'"root": ?("(?:[^"\\]|\\.)*")', line[:4096]):
                    found.add(json.loads(match[1]))
    except (OSError, ValueError):
        pass
    return {path for path in found if path}


def _known_general(home: Path) -> set[str]:
    path = home / ".agent_control" / "private_memory" / "store.sqlite3"
    if not path.is_file():
        return set()
    try:
        with closing(sqlite3.connect(_database_address(path), uri=True, timeout=5)) as db:
            return {row[0] for row in db.execute("SELECT path FROM scopes") if isinstance(row[0], str)
                    and re.search(r"[\\/]\.neyvia[\\/]task-memory[\\/]general-preferences$", row[0])}
    except sqlite3.Error:
        return set()


def _follow_projects(home: Path, where) -> None:
    """Projects of the list that were the data folder itself, or lay in it, are opened where they are now."""
    path = home / ".agent_control" / "workspaces.json"
    try:
        projects = json.loads(path.read_text(encoding="utf-8"))
        moved = [(row, place) for row in projects if isinstance(row.get("root_path"), str) and (place := where(row["root_path"]))]
    except (OSError, ValueError, AttributeError, TypeError):
        return  # missing, or not readable as a list of projects: it stays as it is
    if moved:
        for row, place in moved:
            row["root_path"] = str(place)
        part = path.with_name(path.name + ".moved")
        part.write_text(json.dumps(projects, indent=2, ensure_ascii=False), encoding="utf-8")
        _patiently(os.replace, part, path)


def task_in(task: dict, place: Path | str) -> dict:
    """The night task with its folder in the new place, and with it the file its check looks for in that folder."""
    check, before = task.get("completionEvidence"), _pieces(task["folder"])
    if isinstance(check, dict) and isinstance(check.get("path"), str) and _pieces(check["path"])[:len(before)] == before:
        path = str(Path(place).joinpath(*_pieces(check["path"], compare=False)[len(before):]))
        moved = {**check, "path": path}
        if isinstance(check.get("condition"), str):
            moved["condition"] = check["condition"].replace(repr(check["path"]), repr(path))
        task = {**task, "completionEvidence": moved}
    return {**task, "folder": str(place)}


def _follow_night_tasks(home: Path, where, reason: str = "", *, running: bool = True) -> None:
    """A night task that waits or stopped in the data folder, or in a project that lay in it, names the folder where it is
    now. To work in a folder is a permission too, so a task that was to start by itself is started again by the person.
    One that was cut off while it ran follows when its folder is gone: the board then says how it ended (nightshift.py).
    ``running``: False while the service works, when a task that runs is one that somebody looks after."""
    path = home / ".agent_control" / "nightshift.sqlite3"
    if not path.is_file():
        return
    try:
        with closing(sqlite3.connect(path, timeout=5)) as db, db:
            for identity, body, armed, status in db.execute(
                    "SELECT id, body, armed, status FROM tasks WHERE status IN ('waiting','blocked','needs_review','running')").fetchall():
                task = json.loads(body)
                place = where(task["folder"]) if isinstance(task.get("folder"), str) and not goes_on_in_a_chat(task) else None
                if place and status == "running" and (not running or _elsewhere(task["folder"]) or os.path.lexists(task["folder"])):
                    continue
                if place:
                    db.execute("UPDATE tasks SET body=?, folder=? WHERE id=?",
                               (json.dumps(task_in(task, place)), os.path.normcase(str(place)), identity))
                    if status != "running":
                        db.execute("UPDATE tasks SET armed=0 WHERE id=?", (identity,))
                    if armed and status != "running":
                        db.execute("UPDATE tasks SET reason=? WHERE id=?", (reason or TASK_MOVED, identity))
    except (sqlite3.Error, ValueError, AttributeError, TypeError):
        pass  # not readable: the board looks after itself when it is opened


TASK_MOVED = "Neyvia's data folder is in another place now, and this task's folder with it. Start the task again to let it work there."


def settle(home: Path | str, *carry) -> None:
    """When the service starts: note where the data folder is now, and where it was when that is somewhere else.

    What a person told Neyvia outside any project belongs to the installation, and is filed under the path of its folder;
    memory_scope.py follows the places noted here. Each ``carry(home, where)`` moves something else that may follow, before
    the new place is noted; ``where(folder)`` is the new place of the data folder or of a project that came along in it,
    or None. A permission given for a folder is not among it: it is asked for again."""
    home = Path(os.path.realpath(home))
    from .state_recovery import read_to_replace
    read_to_replace(home / PLACES, home, "Where Neyvia's folder was before could not be read. If something you told Neyvia outside a project is missing, "
                    "tell it again.")
    known, now, fresh = places(home), {"data": str(home), "general": general_folder()}, []
    for kind, find in (("data", _known_places), ("general", _known_general)):
        former = {known[kind]} if known[kind] else find(home)
        former = {path for path in former if not _same_place(path, now[kind])}
        if kind == "general" and not fresh:  # only the home folder is another one: renamed, or another person's?
            former = {path for path in former if not _anothers(path)}
        fresh += [{"for": kind, "path": path, "left": uuid.uuid4().hex} for path in sorted(former)]
    before = [row for row in known["before"] if not any(_same_place(row["path"], other) for other in (*now.values(), *(new["path"] for new in fresh)))]
    before += fresh

    def where(folder: str) -> Path | None:
        if any(row["for"] == "data" and _same_place(folder, row["path"]) for row in fresh):
            return home
        return next((place for row in before if row["for"] == "data" and (place := moved_project(home, row["path"], folder))), None)
    if any(row["for"] == "data" for row in before):
        for act in (_follow_projects, _follow_night_tasks, *carry):
            try:
                act(home, where)
            except OSError:
                raise  # the disk or another program: all of it is tried again at the next start
            except Exception:  # noqa: BLE001  a file nobody can read as what it should be never keeps the memories back
                logging.getLogger(__name__).warning("something of an earlier place of the data folder did not follow", exc_info=True)
    if {**now, "before": before} != known:
        path = home / PLACES
        path.parent.mkdir(parents=True, exist_ok=True)
        part = path.with_name(f"{path.name}.{os.getpid()}.part")  # two services may start on one folder
        part.write_text(json.dumps({"schema": "neyvia.data_folder/1", **now, "before": before}, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        _patiently(os.replace, part, path)
        _former.cache_clear()


def goes_on_in_a_chat(task: dict) -> bool:
    """Whether a night task continues the chat it already has: that chat stays in its folder, and the task with it."""
    return bool((task.get("resume") or {}).get("sessionId"))


def _follow_work(part: Path, program: Path, home: Path) -> None:
    """What was set for the program folder as a project, and night work that waits or stopped there, follow the data."""
    before, now = _spellings(program), str(home.resolve())

    def same(path) -> bool:
        return isinstance(path, str) and os.path.normcase(_short(path)) in before

    def change(name: str, act) -> None:
        path = part / ".agent_control" / name
        if path.is_file():
            try:
                with closing(sqlite3.connect(path, timeout=5)) as db, db:
                    act(db)
            except (sqlite3.Error, ValueError, AttributeError, TypeError):
                pass  # not readable: it stays as it was copied

    def levels(db) -> None:
        row = db.execute("SELECT value FROM state WHERE key='settings'").fetchone()
        settings = json.loads(row[0]) if row else {}
        chosen = settings.get("projectInitiative") or {}
        if any(map(same, chosen)):
            settings["projectInitiative"] = {now if same(path) else path: level for path, level in chosen.items()}
            db.execute("UPDATE state SET value=? WHERE key='settings'", (json.dumps(settings),))

    def tasks(db) -> None:
        for identity, body in db.execute("SELECT id, body FROM tasks WHERE status IN ('waiting','blocked','needs_review')").fetchall():
            task = json.loads(body)
            if same(task.get("folder")) and not goes_on_in_a_chat(task):
                db.execute("UPDATE tasks SET body=?, folder=? WHERE id=?", (json.dumps(task_in(task, now)), os.path.normcase(now), identity))
    change("ui_commands.sqlite3", levels)
    change("nightshift.sqlite3", tasks)


def _follow(part: Path, program: Path, home: Path) -> None:
    """The first project is the data folder itself: left on the old path, agents would go on writing into the program."""
    _follow_work(part, program, home)
    path = part / ".agent_control" / "workspaces.json"
    try:
        projects = json.loads(path.read_text(encoding="utf-8"))
        ours = [row for row in projects if row.get("root_path") and Path(row["root_path"]).is_dir() and os.path.samefile(row["root_path"], program)]
    except (OSError, ValueError, AttributeError, TypeError):
        return  # missing, or not readable as a list of projects: it stays as it was copied
    if ours:
        for row in ours:
            row["root_path"] = str(home)
        path.write_text(json.dumps(projects, indent=2, ensure_ascii=False), encoding="utf-8")


def _mark(home: Path) -> dict:
    try:
        mark = json.loads((home / MARK).read_text(encoding="utf-8"))
        return mark if isinstance(mark, dict) else {}
    except (OSError, ValueError):
        return {}


def _used_since(program: Path, home: Path) -> float:
    """When an older version last wrote in the program folder, if that was after the data moved and after the person last
    chose between the two; else 0. A minute's grace: the service that was stopped for the move may write its last then."""
    mark, settled = _mark(home), 0.0
    for name in ("since", "keptAt"):
        try:
            settled = max(settled, calendar.timegm(time.strptime(mark[name], STAMP)))
        except (KeyError, TypeError, ValueError):
            continue
    used = _last_used(program)
    return used if used > (settled or (home / MARK).stat().st_mtime) + 60 else 0.0


def _users(program: Path) -> tuple[list, list]:
    """(what a service left running, other programs) that use this folder now."""
    import psutil
    helpers, users = [], []
    for process in psutil.process_iter():
        args = _args(process)
        if (root := _option(args, "--root")) and _plain(root) == _plain(str(program)):
            helper = "mission-watchdog" in args or "grant_agent.self_check" in args
            (helpers if helper else users).append(process)
    return helpers, users


def _take(file) -> bool:
    try:
        if os.name == "nt":
            import msvcrt
            file.seek(0)
            msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False


@contextmanager
def _only_one(home: Path, wait: float):
    """One move at a time, also when Neyvia is opened twice in the same moment. The system frees this when a move ends,
    however it ends. False: another one still runs."""
    path = home.parent / "state" / "data-move.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a+b") as file:
        until = time.monotonic() + wait
        while not (ours := _take(file)) and time.monotonic() < until:
            time.sleep(0.2)
        yield ours


def move(program: Path, home: Path, *, use: str = "", wait: float = 3600) -> dict:
    """Copy the person's data from the program folder to its own folder, compare it, and only then use it.

    Until the last step nothing that is in use has changed: a copy that fails or is cut off leaves Neyvia on the old
    folder, and the next start tries again. ``use`` is the person's answer once both folders were used (see above)."""
    program, home = Path(program), Path(home)
    try:
        # Neyvia may have been closed and opened again: a copy that began goes on, and it is the one that counts.
        with _only_one(home, wait) as ours:
            if not ours:
                return {"state": "busy", "error": "Another move of the same data is still running."}
            moved = (home / MARK).is_file()
            if moved:
                used = _used_since(program, home)
                if used and use == "home":
                    _write_mark(home, **{**_mark(home), "keptAt": time.strftime(STAMP, time.gmtime()), "otherDataIn": str(program)})
                elif used and use != "program":
                    return {"state": "done", "already": True, "newerDataIn": _short(str(program)), "lastUsed": time.strftime("%Y-%m-%d", time.localtime(used))}
                if not used or use == "home":
                    return {"state": "done", "already": True}
            if not holds_data(program):
                os.makedirs(home, mode=0o700, exist_ok=True)
                _write_mark(home, movedFrom=None)
                return {"state": "done", "files": 0}
            for folder in (program, home) if moved else (program,):
                helpers, users = _users(folder)
                if users:
                    return {"state": "busy", "error": "Something Neyvia started still uses the data."}
                _end(helpers, 5)
            if not moved and holds_data(home) and _last_used(home) >= _last_used(program):
                # Another edition of Neyvia already keeps newer data there. It stays; the older data stays too.
                _write_mark(home, movedFrom=None, olderDataIn=str(program))
                return {"state": "done", "files": 0, "olderDataIn": str(program)}
            return _move(program, home)
    except CannotMove as exc:
        return {"state": "failed", "error": str(exc)}
    except OSError as exc:
        return {"state": "failed", "error": f"{exc.strerror or exc} ({exc.filename})" if exc.filename else str(exc)}


def _holding(files) -> list:
    """The listed files that hold data. Merely reading a database makes its index (-shm) and an empty log (-wal) appear."""
    return [(name, stat.st_size, stat.st_mtime_ns) for name, stat in files
            if not (name.endswith("-shm") or (name.endswith("-wal") and not stat.st_size))]


def _move(program: Path, home: Path) -> dict:
    files, folders, left = _persons_files(program)
    size = sum(stat.st_size for _, stat in files)
    home.parent.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(home.parent).free
    needed = size + (256 << 20)  # the data, and room that stays free for everything else
    if free < needed:
        raise CannotMove(f"There is not enough free space: {-(-needed >> 20)} MB are needed, with the 256 MB that have to stay free, "
                         f"and {free >> 20} MB are free.")
    part = home.with_name(home.name + ".moving")
    if part.exists():
        _patiently(shutil.rmtree, _long(part))  # only ever an unfinished copy
    source, target = _long(program), _long(part)
    os.makedirs(target, mode=0o700)
    for name in folders:
        os.makedirs(os.path.join(target, *name.split("/")), exist_ok=True)
    for name, _ in files:
        where = os.path.join(target, *name.split("/"))
        os.makedirs(os.path.dirname(where), exist_ok=True)
        _copy(os.path.join(source, *name.split("/")), where)
    again, _, _ = _persons_files(program)
    if _holding(again) != _holding(files):
        raise CannotMove("The data changed while it was copied.")
    _follow(part, program, home)
    _write_mark(part, movedFrom=str(program), files=len(files), bytes=size, **({"leftThere": left} if left else {}))
    answer = {"state": "done", "files": len(files), "bytes": size, "left": len(left)}
    aside = None
    if home.exists():
        if any(home.iterdir()):
            aside = home.with_name(f"{home.name}-before-{time.strftime('%Y%m%d-%H%M%S')}")
            _patiently(os.replace, home, aside)
            answer["setAside"] = str(aside)
        else:
            _patiently(os.rmdir, home)
    try:
        _patiently(os.replace, part, home)
    except OSError:  # on Windows while another program, such as a virus scanner, still reads the new files
        if aside:
            _patiently(os.replace, aside, home)  # what was in use stays in use
        raise
    return answer


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="action", required=True)
    ending = commands.add_parser("stop")
    ending.add_argument("--port", type=int, required=True)
    ending.add_argument("--script", action="append", required=True)
    ending.add_argument("--force", action="store_true")
    ending.add_argument("--everything", action="store_true")
    moving = commands.add_parser("move")
    moving.add_argument("--program", required=True)
    moving.add_argument("--home", required=True)
    moving.add_argument("--use", choices=("program", "home"), default="")
    asking = commands.add_parser("owner")
    asking.add_argument("--port", type=int, required=True)
    args = parser.parse_args(argv)
    if args.action == "stop":
        answer = stop(args.port, args.script, force=args.force, everything=args.everything)
    elif args.action == "move":
        answer = move(Path(args.program), Path(args.home), use=args.use)
    else:
        answer = owner(args.port)
    print(json.dumps(answer), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
