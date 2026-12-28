"""Who is whose parent, for every process on the PC, from one OS snapshot.

On Windows psutil answers ``Process.ppid()`` by taking a snapshot of every process and keeping one row, so
``process_iter(["ppid"])`` and ``Process.parents()`` take one whole-PC snapshot per process or per level.
15 Dec 2026, live PC with 504 processes: ``process_iter(["pid", "ppid"])`` took 38.7 s; the single snapshot
below took 0.078 s and gave the same answer. The Codex lock-holder refresh ran the slow form every 30 s per
locked chat, which kept the service's interpreter busy and made the sidebar take 16-73 s to load.

That one snapshot still reads every thread on the PC: 181 ms of CPU with 867 processes the same evening, most of it
with the interpreter held. Windows 11 24H2 and later answer the same question without the threads in 1.6 ms.
"""
from __future__ import annotations

import os
import signal
import struct
import sys
import threading
import time

_TTL_SECONDS = 2.0
_BASIC_PROCESSES = 252  # SystemBasicProcessInformation: process, parent and name of every process, no threads
_room = 1 << 18
_cache: tuple[float, dict[int, int]] | None = None
_lock = threading.Lock()


def light_pairs() -> dict[int, int] | None:
    """pid -> parent pid from the Windows query that reads no threads, or None where Windows does not offer it."""
    global _room
    if os.name != "nt" or struct.calcsize("P") != 8:
        return None
    import ctypes
    query, used = ctypes.WinDLL("ntdll").NtQuerySystemInformation, ctypes.c_ulong()
    for _ in range(4):
        buffer = ctypes.create_string_buffer(_room)
        status = query(_BASIC_PROCESSES, buffer, len(buffer), ctypes.byref(used)) & 0xFFFFFFFF
        if status != 0xC0000004:  # anything but "the list is longer than that"
            break
        _room = used.value + (1 << 16)
    if status:
        return None
    raw, rows, at, step = buffer.raw[:used.value], {}, 0, True
    while step:
        step, pid, parent = struct.unpack_from("<I4xQQ", raw, at)
        rows[pid] = parent
        at += step
    return rows if os.getpid() in rows else None


def quicken_psutil() -> bool:
    """Let this process's ``Process.ppid``, ``parents`` and ``children`` use the light query: each of them takes a
    whole snapshot, and ``parents`` one per level. Called once where a Neyvia service or worker starts."""
    import psutil
    slow = getattr(psutil._psplatform, "ppid_map", None)  # noqa: SLF001
    if slow is None or getattr(psutil, "_ppid_map", None) is not slow or light_pairs() is None:
        return False

    def ppid_map():
        rows = light_pairs()
        return slow() if rows is None else rows
    psutil._psplatform.ppid_map = psutil._ppid_map = ppid_map  # noqa: SLF001
    return True


def _snapshot() -> dict[int, int]:
    light = light_pairs()
    if light is not None:
        return light
    import psutil
    try:
        fast = getattr(psutil._psplatform, "ppid_map", None)  # noqa: SLF001 - one snapshot for every process
    except AttributeError:
        fast = None
    if fast is not None:
        try:
            return {int(pid): int(ppid) for pid, ppid in fast().items()}
        except Exception:  # noqa: BLE001 - fall back to the portable form below
            pass
    rows = {}
    for proc in psutil.process_iter(["pid", "ppid"]):
        ppid = proc.info.get("ppid")
        if ppid is not None:
            rows[int(proc.info["pid"])] = int(ppid)
    return rows


def is_zombie(process) -> bool:
    """True for a finished process its parent has not collected. Windows has none, and asking there costs a
    snapshot of every thread on the PC (43 ms on 15 Dec 2026, under the interpreter lock), so it is not asked."""
    if os.name == "nt":
        return False
    import psutil
    return process.status() == psutil.STATUS_ZOMBIE


def parent_map(max_age: float = _TTL_SECONDS) -> dict[int, int]:
    """pid -> parent pid for every running process; shared by callers for ``max_age`` seconds."""
    global _cache
    now = time.monotonic()
    with _lock:
        if _cache is not None and now - _cache[0] < max_age:
            return _cache[1]
    rows = _snapshot()
    with _lock:
        _cache = (time.monotonic(), rows)
    return rows


def ancestors(pid: int, *, limit: int = 64, parents: dict[int, int] | None = None) -> list[int]:
    """``pid``'s parent, grandparent and so on (nearest first), stopping at a loop, pid 0 or ``limit``."""
    parents = parent_map() if parents is None else parents
    chain, seen, current = [], {int(pid)}, parents.get(int(pid))
    while current and current not in seen and len(chain) < limit:
        chain.append(current)
        seen.add(current)
        current = parents.get(current)
    return chain


def runs_under(pid: int, root: int, *, parents: dict[int, int] | None = None) -> bool:
    """True when ``pid`` is ``root`` or one of its descendants."""
    return int(pid) == int(root) or int(root) in ancestors(pid, parents=parents)


def stop_tree(pid: int, process=None, *, grace: float = 1.0, expected_start: float | None = None) -> bool:
    """macOS and Linux: end ``pid`` and everything it started, and say whether nothing of it is left running.

    A command, an agent and a background program each lead a group of their own, so ending one group left the others
    running: Stop ended the agent, not the build it had started. The tree is first asked to end; what still runs after
    ``grace`` seconds is ended without being asked. A caller that is part of the tree itself goes on and can report.

    The caller answers for ``pid``: it holds its Popen (``process``), or has just compared the saved start time
    (``chat_run_control.process_replaced``). Every signal here goes to one number whose start time is still the one
    read when it was found, never to a whole group, which could be this process's own."""
    from .chat_run_control import process_started_at, same_process_start
    from .contract_resources import _posix_family

    pid, complete, here = int(pid), True, os.getpid()
    if pid <= 1:
        return False  # an empty record, or the system's first program: every other program descends from it
    # A recorded Native worker can exit between the caller's check and this
    # lookup. Keep its verified birth for both family discovery and signals.
    born: dict[int, float | None] = {pid: expected_start if expected_start is not None else process_started_at(pid)}
    if process is not None and process.poll() is not None:
        born[pid] = None  # it has ended and was collected: whoever has its number now is another program

    def runs(member: int) -> bool | None:
        """None once it has ended; False when its number belongs to another program by now."""
        nonlocal complete
        started, before = process_started_at(member), born[member]
        if started is None or before is None:
            return None if started is None else False
        if sys.platform == "darwin" and (not started or not before):
            complete = False  # an unreadable birth cannot authorize a signal or prove a stop
            return False
        return not started or not before or same_process_start(started, before)

    def find() -> list[int]:
        """The members of the tree that were not known yet."""
        nonlocal complete
        try:
            family = _posix_family({member for member in born if runs(member) is not False})
        except OSError:
            family, complete = set(), False  # what cannot be listed cannot be called stopped
        fresh = {member: process_started_at(member) for member in family - born.keys()}
        # Oldest first, so a parent always comes before what it started: a shell whose step ended before the shell itself
        # was told to end went on with the next step of its script.
        order = sorted((started, member) for member, started in fresh.items() if started is not None)
        born.update((member, started) for started, member in order)
        return [member for _, member in order]

    def send(members, what: int) -> None:
        for member in members:
            if member != here and runs(member):
                try:
                    os.kill(member, what)
                except OSError:
                    pass  # it has just ended, or runs as another user: what is left is counted below

    def left(seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while any(member != here and runs(member) for member in born):
            if time.monotonic() >= deadline:
                return True
            time.sleep(0.02)
            if process is not None:
                process.poll()  # collect it
        return False

    find()
    if grace > 0:
        send(born, signal.SIGTERM)
        left(grace)
        find()
    # A stopped process starts nothing new, so nothing slips away between the look and the end.
    waiting = list(born)
    for _ in range(20):
        send(waiting, signal.SIGSTOP)
        waiting = find()
        if not waiting:
            break
    send(born, signal.SIGKILL)
    return not left(3.0) and complete
