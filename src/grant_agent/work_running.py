"""What Neyvia is doing right now that an update would cut off: chat turns, missions, routines, app jobs, dictation,
and programs in Neyvia's own terminals.

Words typed in the file editor and not saved yet count too, for two days after they were typed.

Automatic updates ask this before they install or restart anything, and wait while the answer is not empty. It only
reads, and starts nothing. A record whose program has ended does not count: one left behind by a crash or a power cut
must not hold updates back for good.

``python -m grant_agent.work_running --root <state folder>`` answers for a service that is too old to be asked. Only the
service itself knows about dictation, its terminals and the jobs on its own threads, so that answer covers chats and
missions.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
import threading
import time
from collections.abc import Iterator
from datetime import datetime
from pathlib import Path

from .chat_run_control import process_alive as _alive
from .state_recovery import database_address

ACTIVE_RUNS = ("queued", "running", "waiting_approval", "waiting_input")
ACTIVE_SESSIONS = {"queued", "launching", "running", "waiting_for_approval"}
# Finished work leaves its small file behind. A running one touched its own within this time.
RECENT_SECONDS = 2 * 24 * 3600
STARTING_SECONDS = 120


def _agent_gone(row: dict, updated: float) -> bool:
    """The turn's own program ended and nothing changed for two minutes: the turn is stuck, not working."""
    return (bool(row.get("pid")) and time.time() - updated > STARTING_SECONDS
            and not _alive(row["pid"], row.get("startedAt"), updated))


def chats(root: Path) -> int:
    """Chat turns that run, wait their turn, or wait for the person: a restart loses each of them."""
    database = root / ".agent_control" / "connected_chats.sqlite3"
    if not database.is_file():
        return 0
    db = sqlite3.connect(database_address(database.resolve()), uri=True, timeout=3)
    try:
        columns = {row[1] for row in db.execute("PRAGMA table_info(connected_session_runs)")}
        if not columns:
            return 0  # no chat has run here yet
        # Match the standalone desktop check for stores older than owner_started.
        birth = "owner_started" if "owner_started" in columns else "0"
        rows = db.execute(f"SELECT session_key, pid, {birth}, updated, data FROM connected_session_runs WHERE state IN (?,?,?,?)",
                          ACTIVE_RUNS).fetchall()
    finally:
        db.close()
    working = set()
    for session, pid, started, updated, data in rows:
        try:
            agent = json.loads(data or "{}").get("agentProcess")
        except (ValueError, AttributeError):
            agent = None
        if _alive(pid, started, updated or 0) and not _agent_gone(agent if isinstance(agent, dict) else {}, float(updated or 0)):
            working.add(session)
    return len(working)


def _recent(folder: Path, pattern: str) -> Iterator[tuple[dict, float]]:
    for path in folder.glob(pattern):
        try:
            changed = path.stat().st_mtime
            row = json.loads(path.read_text(encoding="utf-8")) if time.time() - changed < RECENT_SECONDS else None
        except (OSError, ValueError):
            continue  # removed or replaced while it was read; a running one is there at the next look
        if isinstance(row, dict):
            yield row, changed


def direct_turns(root: Path) -> int:
    """Turns that run without the connected chats: the desktop's own command, and older pages."""
    return sum(row.get("state") == "running" and _alive(row.get("processId"), row.get("processStartedAt"), row.get("startedAt") or 0)
               for row, _ in _recent(root / ".agent_control" / "chat_runs", "*.json"))


def _epoch(value) -> float:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def missions(root: Path) -> int:
    """Missions with a live agent program, and mission steps that run as a command of their own."""
    found = 0
    for row, changed in _recent(root / ".agent_control" / "runtime_sessions", "delegate_*.json"):
        if row.get("status") not in ACTIVE_SESSIONS:
            continue
        seen = _epoch(row.get("heartbeat_at") or row.get("updated_at"))
        started = any(row.get(pid) and _alive(row[pid], row.get(at), seen)
                      for pid, at in (("pid", "pid_started_at"), ("supervisor_pid", "supervisor_started_at")))
        if started or not (row.get("pid") or row.get("supervisor_pid")) and time.time() - changed < STARTING_SECONDS:
            found += 1
    return found or _mission_steps(root)


def _is_step(line: list[str]) -> bool:
    """A mission step, or a job or batch started on the Harnesses page: programs of their own that belong to one state folder."""
    if "grant_agent.cli" in line:
        return any(word.startswith("mission-") and word != "mission-watchdog" for word in line)
    return "grant_agent.harness_batches" in line or any(word.endswith("harness_job_worker.py") for word in line[1:3])


def _mission_steps(root: Path) -> int:
    import psutil
    found = 0
    for process in psutil.process_iter():
        try:
            line = process.cmdline()
        except (psutil.Error, OSError, SystemError):
            continue  # another account's, or one that is just ending (a SystemError on a Mac)
        if "--root" in line[:-1] and _is_step(line):
            try:
                found += Path(line[line.index("--root") + 1]).resolve() == root
            except OSError:
                continue
    return found


def _loaded(name: str):
    """A part of this service, only when something already used it: looking must not start one."""
    return sys.modules.get(f"{__package__}.{name}")


def dictation(root: Path) -> int:
    module = _loaded("neyvia_dictation")
    return int(module is not None and module._audio_busy(root))


def jobs(root: Path) -> int:
    """Routines, Autopilot runs, picture and app jobs, and installs a person started: threads of this service."""
    found = 0
    for name, registry in (("neyvia_workflows", "_ACTIVE"), ("neyvia_autopilot", "_WORKERS"), ("neyvia_image_studio", "_THREADS"),
                           ("neyvia_forge", "_BUILDS")):
        module = _loaded(name)
        found += sum(thread.is_alive() for thread in list(getattr(module, registry).values())) if module else 0
    if module := _loaded("app_desks"):
        found += len(module._live)
    if module := _loaded("connections_install"):
        found += sum(job.get("state") == "installing" for job in list(module._jobs.values()))
    return found + sum(thread.name == "neyvia-image-generation" for thread in threading.enumerate())


def terminals(root: Path) -> int:
    """Neyvia's own terminals in which a program runs: the person's build or server, or a helper that runs as a command.
    A shell that waits at its prompt has started none."""
    module = _loaded("neyvia_panes")
    if module is None:
        return 0
    import psutil
    found = 0
    for terminal in list(module._terminals.values()):
        try:
            found += bool(terminal.alive and psutil.Process(terminal.proc.pid).children())
        except psutil.NoSuchProcess:
            continue  # it just ended
    return found


def unsaved(root: Path) -> int:
    """Files with words the person typed in the editor and has not saved. They are kept (file_drafts.py), but an update that
    comes by itself still waits for them."""
    from .file_drafts import unsaved as files
    return files(root)


KINDS = {"chats": chats, "turns": direct_turns, "missions": missions, "dictation": dictation, "jobs": jobs}


def running(root: str | Path, *, restart: bool = False) -> dict[str, int]:
    """How much of each kind of work runs now; empty when an update would cut nothing off.

    ``restart``: the service itself would end, and its terminals and the window with it. An update of an agent tool leaves
    those alone, and looks for that tool among the running programs itself.
    A record that cannot be read counts as work: an update can wait, a cut-off turn cannot be given back."""
    root = Path(root).resolve()
    found = {}
    for kind, look in {**KINDS, **({"terminals": terminals, "unsaved": unsaved} if restart else {})}.items():
        try:
            number = look(root)
        except Exception:  # noqa: BLE001 - every kind is asked, and one that fails holds the update
            number = 1
        if number:
            found[kind] = number
    return found


def for_the_desktop(root: str | Path) -> dict:
    """What the desktop program asks before it updates itself: may it restart now, and what did the person choose."""
    from .neyvia_settings import app_update_choice
    try:
        choice = app_update_choice(root)
    except Exception:  # noqa: BLE001 - nobody can tell what was chosen, so nothing is installed unasked
        choice = "ask"
    found = running(root, restart=True)
    # Unsaved words alone only put off an update: they are kept, so ending the service cuts nothing off.
    return {"working": bool(found), **({"onlyUnsaved": True} if set(found) == {"unsaved"} else {}), "appAutoUpdate": choice}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Say whether Neyvia works on something an update would cut off.")
    parser.add_argument("--root", required=True)
    print(json.dumps(for_the_desktop(parser.parse_args(argv).root)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
