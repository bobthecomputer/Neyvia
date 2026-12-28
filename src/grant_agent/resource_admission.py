"""Shared host admission, retained wait budgets and priority for dictation.

Cooperating workspaces share kernel-backed reservations. Managed CPU child
trees can be suspended; retained memory/VRAM are never counted as freed.
"""
import os
import contextvars
import json
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack, contextmanager
from pathlib import Path
from .harness_jobs import _try_advisory_job_lock, _release_advisory_job_lock
from .state_recovery import database_address

ADMISSION_WAIT = "Waiting for CPU/RAM/GPU headroom"  # what it says when nothing was started; cl/host.py and self_check.py know it by this

CURRENT_LEASE = contextvars.ContextVar("neyvia_resource_lease", default=None)
_AUDIO_LEASE = contextvars.ContextVar("neyvia_audio_lease", default=None)
CALLER_RUN = contextvars.ContextVar("neyvia_caller_run", default="")  # the run whose tool call this thread serves
_NO_LEASE = object()  # a dictation going ahead without a ledger row; nested audio calls still share it
_MUTEX = threading.RLock()
_PATH_MUTEXES = {}
_RUN_LEASES = {}
_PRIORITY = {"background": 0, "interactive": 1, "asr": 2, "dictation": 2}


_TERMINAL_SEEN = {}  # (runStore, runId) -> (terminal, monotonic time read)


def _terminal_run(row):
    """Read only the exact run store that issued this host-wide reservation."""
    import sqlite3
    binding = row.get("runStore")
    if not binding or not row.get("runId"):
        return False
    # Every running agent checks in each second and each check-in read the run store once per ledger row, all
    # inside the ledger lock; with ten agents the lock never went quiet and new starts gave up with "ledger is
    # busy" (4 Dec night). A finished run stays finished, so that answer is kept; "still running" is reused for 2 s.
    key = (binding, row["runId"])
    seen = _TERMINAL_SEEN.get(key)
    if seen and (seen[0] or time.monotonic() - seen[1] < 2.0):
        return seen[0]
    try:
        with __import__("contextlib").closing(sqlite3.connect(database_address(Path(binding)), uri=True, timeout=.1)) as db:
            record = db.execute("SELECT state FROM connected_session_runs WHERE run_id=?", (row["runId"],)).fetchone()
        terminal = bool(record and record[0] in {"completed", "failed", "cancelled", "interrupted", "stop_unconfirmed"})
    except (OSError, sqlite3.Error):
        return False  # an unavailable store is never evidence of completion
    if len(_TERMINAL_SEEN) > 4096:
        _TERMINAL_SEEN.clear()
    _TERMINAL_SEEN[key] = (terminal, time.monotonic())
    return terminal


def caller_priority():
    """The priority of the chat this work is for: its own commands must not wait for that chat to end.

    23 Dec: a command in a chat the person started asked as "background", and background work yields to every
    "interactive" chat, so the command waited for its own chat while the chat waited for the command. Only a
    recorded live run counts; anything else, helpers included, stays background."""
    run = CALLER_RUN.get()
    chat = "" if run else os.environ.get("NEYVIA_CHAT_ID", "")
    if not run and not chat:
        return "background"
    try:
        rows = ResourceAdmission().snapshot()
    except (OSError, ValueError, TimeoutError):
        return "background"
    for row in rows:
        if row.get("priority") == "interactive" and row.get("runId") and (
                row["runId"] == run if run else _run_chat(row) == chat):
            return "interactive"
    return "background"


def _run_chat(row):
    import sqlite3
    try:
        with __import__("contextlib").closing(sqlite3.connect(database_address(Path(row["runStore"])), uri=True, timeout=.5)) as db:
            found = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (row["runId"],)).fetchone()
        return str(json.loads(found[0]).get("sessionId") or "") if found else ""
    except (KeyError, OSError, ValueError, sqlite3.Error):
        return ""


_CHAT_SEEN = {}  # runId -> (chat, monotonic time read); a new chat has no id until its provider answers


def _row_chat(row):
    seen = _CHAT_SEEN.get(row.get("runId"))
    if seen and (seen[0] or time.monotonic() - seen[1] < 2.0):
        return seen[0]
    chat = _run_chat(row) if row.get("runId") else ""
    if len(_CHAT_SEEN) > 4096:
        _CHAT_SEEN.clear()
    _CHAT_SEEN[row.get("runId")] = (chat, time.monotonic())
    return chat


def holds_others_up(row):
    """Whether background work waits for this row: speech, and a chat of the person that is working.

    A Persistent chat has no end to wait for. A chat that waits itself, for the person's answer or for its provider,
    computes nothing (``waitsFor``): a question left open in the evening held up the whole night's work."""
    return row["priority"] != "background" and not (row["priority"] == "interactive" and (row.get("persistent") or row.get("waitsFor")))


def waits_for(run):
    """What this turn waits for outside this computer: "answer", "approval", "capacity", or "" while it works."""
    if run.terminal:
        return ""
    return {"waiting_input": "answer", "waiting_approval": "approval"}.get(run.data.get("state"), "") or (
        "capacity" if getattr(run, "capacity_wait", None) is not None else "")


def chat_titles(broker, rows):
    """The names of the chats behind these rows; one that is not known here (another copy of Neyvia's) is left out."""
    names = []
    for row in rows:
        chat = _row_chat(row) if row["priority"] == "interactive" and row.get("runStore") else ""
        try:
            summary = broker.find_summary(chat, refresh=False) if chat else None
        except Exception:  # noqa: BLE001 - a name is a courtesy; the wait is the same without it
            summary = None
        title = " ".join(str(getattr(summary, "title", None) or "").split())
        if title:
            names.append(title if len(title) <= 80 else title[:79].rstrip() + "\u2026")
    return list(dict.fromkeys(names))


def waiting_for(broker, rows):
    """The words for work that waits behind these rows: which chat, or the person's dictation."""
    if all(row["priority"] in {"dictation", "asr"} for row in rows):
        return "Waiting for your dictation to finish."
    names = chat_titles(broker, rows)
    if not names:
        return "Waiting for a chat to finish."
    more = sum(row["priority"] == "interactive" for row in rows) - 1
    return (f"Waiting for your chat \u201c{names[0]}\u201d" + (f" and {more} other{'s' if more > 1 else ''}" if more > 0 else "") + " to finish.")


def _has_folder(me, row):
    """Whether Neyvia's own work ``me`` lets this row's agent finish first, because it changes files in the same folder.

    Neyvia never puts a second one beside it by itself. An agent the person or another agent started is their choice. A chat
    of the person that waits for their answer changes nothing, and background work makes room again when it goes on."""
    return bool(me.get("byItself") and me["state"] == "queued" and me.get("folder") and row.get("folder") == me["folder"]
                and row["id"] != me["id"] and (row["state"] != "queued" or row["priority"] == "interactive")
                and not (row["priority"] == "interactive" and row.get("waitsFor") and not row.get("persistent"))
                and not any(chat == _row_chat(row) or chat.endswith(":pending%3A" + str(row.get("runId"))) for chat in me.get("leads") or []))


def _yields_to(me, row):
    """Whether this work gives way to that row: background work does, to speech and to the person's chats.

    It never waits for the chat it works for (``leads``): on 23 Dec a chat started two helpers and asked for their
    results, and they stayed "queued" because that same chat was running. Nor for one that does not work now
    (holds_others_up). Real memory, CPU and GPU limits still decide in _fits."""
    if _PRIORITY[row["priority"]] <= _PRIORITY[me["priority"]]:
        return False
    if row["priority"] != "interactive":
        return True
    return holds_others_up(row) and not (me.get("leads") and _row_chat(row) in me["leads"])


def caller_leads():
    """The chats the calling run works for, itself included: its checks and commands must not wait for them either."""
    run = CALLER_RUN.get()
    chat = "" if run else os.environ.get("NEYVIA_CHAT_ID", "")
    if not run and not chat:
        return []
    try:
        rows = ResourceAdmission().snapshot()
    except (OSError, ValueError, TimeoutError):
        return []
    for row in rows:
        if row.get("runId") and (row["runId"] == run if run else _row_chat(row) == chat):
            return list(dict.fromkeys([*(row.get("leads") or []), *filter(None, [_row_chat(row)])]))
    return []


def lead_chats(broker, parent):
    """The chat a helper works for, and the ones above it. An outside agent calls tools through its report chat, whose
    record names the agent's real chat, so both are here."""
    from .connected_sessions.registry import parse_session_id
    from .harness_mod_sessions import shown_id
    chats = []
    if parent and not parse_session_id(parent):  # Neyvia's own tools name its chat by the bare id of the conversation
        try:
            parent = broker._adapter("neyvia")._sid(str(parent))
        except Exception:  # noqa: BLE001 - as below
            pass
    while parent and parent not in chats and len(chats) < 12:
        chats.append(parent)
        above = ""
        try:
            above = str((broker.store.latest(parent) or {}).get("parentSessionId") or "")
            if not above and ":neyvia:" in parent:
                rows = broker._adapter("neyvia")._query("SELECT json_extract(metadata_json, '$.parentSessionId') FROM conversations "
                                                        "WHERE conversation_id = ?", (parent.rsplit(":", 1)[-1],))
                above = str((rows[0][0] if rows else "") or "")
        except Exception:  # noqa: BLE001 - an unreadable link only means this helper waits as before
            pass
        shown = shown_id(parent)
        if not above and shown not in chats:
            above = shown
        elif shown not in chats:
            chats.append(shown)
        parent = above
    return chats


def works_for(broker, run_id, chat):
    """Say which chat asked for a turn that Neyvia is about to start by itself. That chat may wait for the result, so the turn
    never waits for the chat. Not every such turn is a helper of that chat (``parentSessionId``), which is told when it ends."""
    kept = getattr(broker, "works_for", None)
    if chat and isinstance(kept, dict):
        kept[run_id] = str(chat)


def sweep_runs(root):
    """Upgrade old live-service rows, then sweep their authoritative terminal state."""
    try:
        if (machine_root() / "ledger.json").stat().st_size <= 4:
            return  # an empty list: nothing runs on this PC, so there is nothing to lock or sweep
    except FileNotFoundError:
        return
    store = str((Path(root) / ".agent_control/connected_chats.sqlite3").resolve())
    with ResourceAdmission().transaction() as rows:
        for row in list(rows):
            if not row.get("runStore") and row.get("pid") == os.getpid() and row.get("label", "").startswith("agent:"):
                row.update(runStore=store, runId=row["label"][6:])
            if _terminal_run(row):
                _resume_pinned(row.get("pausedProcesses", []))
                rows.remove(row)


def release_run(root, run_id):
    """Terminal control owns release; a stuck adapter thread cannot retain slots."""
    key = (str(Path(root).resolve()), run_id)
    with _MUTEX:
        lease = _RUN_LEASES.pop(key, None)
    if lease:
        lease.release()
    # Also cover a previous service's lease and records that predate run bindings.
    with ResourceAdmission().transaction() as rows:
        for row in list(rows):
            if ((row.get("runStore") == str((Path(root) / ".agent_control/connected_chats.sqlite3").resolve())
                 and row.get("runId") == run_id) or
                    (not row.get("runStore") and row.get("pid") == os.getpid() and row.get("label") == "agent:" + run_id)):
                _resume_pinned(row.get("pausedProcesses", []))
                rows.remove(row)



def machine_root():
    """One per-user host pool, also shared by separate installed workspaces."""
    override = os.environ.get("NEYVIA_RESOURCE_DIR")
    if override:
        path = Path(override)
        if not path.is_absolute():
            raise ValueError("NEYVIA_RESOURCE_DIR must be absolute")
        return path
    base = os.environ.get("LOCALAPPDATA") if os.name == "nt" else os.environ.get("XDG_RUNTIME_DIR")
    return Path(base or tempfile.gettempdir()) / ("Neyvia-resources-" + str(getattr(os, "getuid", lambda: "user")()))


def _open_guard(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR | getattr(os, "O_BINARY", 0), 0o600)
    if os.fstat(fd).st_size == 0:
        os.write(fd, b"0")  # msvcrt locks an actual persistent byte
    return fd


@contextmanager
def host_lock(path, timeout=30):
    """Stable inode/byte lock; never unlink a lock that another process can await."""
    deadline = time.monotonic() + timeout
    with _MUTEX:
        mutex = _PATH_MUTEXES.setdefault(str(Path(path).resolve()), threading.RLock())
    if not mutex.acquire(timeout=max(0, deadline - time.monotonic())):
        raise TimeoutError("Resource/ownership ledger is busy")
    try:
        fd = _open_guard(Path(path))
        held = False
        try:
            while not (held := _try_advisory_job_lock(fd)):
                if time.monotonic() >= deadline:
                    raise TimeoutError("Resource/ownership ledger is busy")
                time.sleep(.02)
            yield
        finally:
            if held:
                _release_advisory_job_lock(fd)
            os.close(fd)
    finally:
        mutex.release()


def _tree_pause(row, pause, rows=()):
    """Suspend only an explicitly registered child tree, with PID birth checks.

    psutil uses Windows thread suspension and POSIX SIGSTOP/SIGCONT. The server
    and other applications are never eligible. RAM/VRAM remain reserved.

    A tree is never paused by, or for, a process inside it. The self-check started a stand-in service, whose chat asked
    for room: that paused the self-check with the asking process in it, so it stopped while it held this ledger and no
    chat on the PC could start for five minutes. ``rows`` is the ledger, which says who is asking.
    """
    import psutil
    if not pause:
        _resume_pinned(row.get("pausedProcesses", []))
        return []
    target = row.get("process")
    if not target:
        return []
    from .chat_run_control import process_started_at
    try:
        parent = psutil.Process(target["pid"])
        if parent.create_time() != target["birth"] or parent.pid == os.getpid():
            return []
        # The one that asks for room may run inside this tree. Pausing it would stop it while it holds the ledger, and
        # then nothing on this computer could start until somebody ended it.
        if any(process.pid == os.getpid() for process in parent.children(recursive=True)):
            return []
        if pause:
            pinned = []
            def suspend(process):
                try:
                    birth = process.create_time()
                    # Do not undo somebody else's suspension when priority ends.
                    if process.status() != psutil.STATUS_STOPPED:
                        process.suspend()
                        pinned.append({"pid": process.pid, "birth": birth, "startedAt": process_started_at(process.pid) or 0.0})
                except psutil.NoSuchProcess:
                    pass  # an exited descendant does not invalidate the tree
            inside = {parent.pid, *(process.pid for process in parent.children(recursive=True))}
            asking = {other.get("pid") for other in rows if _yields_to(row, other)}
            if os.getpid() in inside or asking and asking <= inside:
                return []
            try:
                suspend(parent)
                for process in parent.children(recursive=True):
                    suspend(process)
                # Catch descendants born between enumeration and suspension.
                for process in parent.children(recursive=True):
                    suspend(process)
            except psutil.Error:
                _resume_pinned(pinned)
                raise
            return pinned
        _resume_pinned(row.get("pausedProcesses", []))
    except psutil.NoSuchProcess:
        return []
    return []


def _resume_pinned(rows):
    import psutil
    from .chat_run_control import process_replaced
    for row in reversed(rows):
        try:
            process = psutil.Process(row["pid"])
            # psutil's time moves when a Mac's clock is put right; the kernel's own does not. Without the second look
            # an agent paused before that would stay paused for good.
            if process.create_time() == row["birth"] or process_replaced(row["pid"], row.get("startedAt")) is False:
                process.resume()
        except psutil.NoSuchProcess:
            pass


def _live_process(target):
    import psutil
    if not target:
        return False
    try:
        from .process_tree import is_zombie
        process = psutil.Process(target["pid"])
        return process.create_time() == target["birth"] and not is_zombie(process)
    except psutil.NoSuchProcess:
        return False


def effective_limits(rows, limits):
    """Different installed instances can only tighten one another's budgets."""
    result = dict(limits)
    for row in rows:
        for key, value in row.get("limits", {}).items():
            if key in result:
                combine = max if key in {"minFreeCommitMb", "minFreeRamMb"} else min
                result[key] = combine(result[key], value)
    return result


class ResourceAdmission:
    """Crash-released CPU, memory, GPU and heavy permits for managed work.

    All ledger decisions, including priority registration and resume, happen
    under the same host lock. A dead request cannot pin a slot. File age is
    never authority. Suspended jobs retain memory and GPU reservations.
    """

    def __init__(self):
        self.root = machine_root()
        self.root.mkdir(parents=True, exist_ok=True)

    def _rows(self, path, mine):
        try:
            rows = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return []
        except ValueError:
            rows = None
        if isinstance(rows, list) and all(isinstance(row, dict) for row in rows):
            return rows
        # A damaged ledger starts again only when nobody who got something from it still holds his guard: until then
        # an empty one would give the same memory or graphics card out twice.
        for guard in self.root.glob("*.guard"):
            if guard.name in {"ledger.guard", mine + ".guard"}:
                continue
            fd = _open_guard(guard)
            try:
                if not _try_advisory_job_lock(fd):
                    raise ValueError("Invalid resource ledger; refusing admission until the running jobs have ended")
                _release_advisory_job_lock(fd)
            finally:
                os.close(fd)
        from .state_recovery import read_saved
        return read_saved(path, None, "", shape=list, whole=lambda saved: all(isinstance(row, dict) for row in saved)) or []

    @contextmanager
    def transaction(self, mine=""):
        """``mine``: the lease that asks and holds its own guard already."""
        from .durability import atomic_write_json
        with host_lock(self.root / "ledger.guard"):
            path = self.root / "ledger.json"
            rows = self._rows(path, mine)
            before = json.dumps(rows, sort_keys=True)
            live = []
            for row in rows:
                if _terminal_run(row):
                    _resume_pinned(row.get("pausedProcesses", []))
                    continue
                fd = _open_guard(self.root / (row["id"] + ".guard"))
                try:
                    dead = _try_advisory_job_lock(fd)
                    if dead:
                        _release_advisory_job_lock(fd)
                        # A detached child can outlive its server. Its resources
                        # remain charged until that exact child lifetime ends.
                        if _live_process(row.get("process")) or any(_live_process(p) for p in row.get("pausedProcesses", [])):
                            row["orphanedOwner"] = True
                            live.append(row)
                        else:
                            _resume_pinned(row.get("pausedProcesses", []))
                    else:
                        live.append(row)
                finally:
                    os.close(fd)
            if not any(holds_others_up(r) for r in live):
                from .native_resource_profiles import scheduling_limits
                used = sum(r["cpu"] for r in live if r["state"] == "running")
                for row in live:
                    if row.get("orphanedOwner") and row["state"] == "preempted" and used + row["cpu"] <= scheduling_limits()["cpuSlots"]:
                        _tree_pause(row, False)
                        row.update(state="running", pausedProcesses=[])
                        used += row["cpu"]
            try:
                yield live
            finally:
                # Rewrite only on a real change: every running agent checks in, and a rewrite per check-in kept
                # the lock so busy that a new chat waited past the lock timeout (7 Nov "ledger is busy").
                if json.dumps(live, sort_keys=True) != before:
                    atomic_write_json(path, live)

    def snapshot(self):
        with self.transaction() as rows:
            return [dict(row) for row in rows]

    def lease(self, *, cpu=1, memory_mb=256, gpu=0, heavy=False, priority="background", label=""):
        return ResourceLease(self, cpu, memory_mb, gpu, heavy, priority, label)


class ResourceLease:
    def __init__(self, pool, cpu, memory_mb, gpu, heavy, priority, label):
        if priority not in _PRIORITY:
            raise ValueError("Unknown resource priority")
        if any(isinstance(v, bool) or not isinstance(v, int) or v < 0 for v in (cpu, memory_mb, gpu)):
            raise ValueError("Resource reservations must be non-negative integers")
        self.pool, self.fd = pool, None
        self.row = {"id": uuid.uuid4().hex, "pid": os.getpid(), "cpu": cpu, "memoryMb": memory_mb,
                    "gpu": gpu, "heavy": bool(heavy), "priority": priority, "label": str(label)[:160],
                    "state": "queued", "createdAt": time.time()}
        self._stop = threading.Event()
        self._release_lock = threading.RLock()
        self._thread = None
        self._wait_depth = 0
        self.on_yield = self.on_resume = None
        self.folder_taken = None  # for Neyvia's own work: what this program knows of its folder (ConnectedBroker.folder_taken)

    def _fits(self, rows, limits):
        from .nightshift_resources import memory_reading
        me = self.row
        limits = effective_limits(rows, limits)
        others = [r for r in rows if r["id"] != me["id"] and r["state"] != "queued"]
        rank = _PRIORITY[me["priority"]]
        if any(_has_folder(me, r) for r in rows):
            return False
        # The person at the keyboard, typing or speaking, never waits: not for CPU slots, a free-RAM reserve, the
        # GPU slot or each other. A dictation request allocates nothing new (the speech engine is already loaded in
        # its own process), and a chat must never sit behind one ("Waiting for dictation to finish."): on 9 Nov, with
        # 1 GB free RAM, every dictation piece waited 120 s for headroom and then failed, and chats queued behind it.
        # Only background work yields to them. Suspended helpers still retain their real memory.
        if rank > 0:
            return True
        if any(_yields_to(me, r) for r in rows):
            return False
        priority = False
        if not priority and me["gpu"] > limits["backgroundGpuSlots"]:
            raise ValueError("GPU is reserved for dictation; background GPU admission is disabled")
        # Oldest first among equals: every waiter polls every 50 ms, so whichever looked first when room appeared
        # took it and an early start could starve (7 Dec: a dictation lane waited 59 min while helpers queued
        # after it started). Yield only to an older waiter that asks for no more than this one, so it fits whenever
        # this one would and a large request can never block smaller ones behind it.
        if me["state"] == "queued" and any(
                r["id"] != me["id"] and r["state"] == "queued" and r["priority"] == me["priority"] and not r.get("waitsForFolder")
                and r.get("createdAt", 0) < me.get("createdAt", 0)
                and all(r[key] <= me[key] for key in ("cpu", "memoryMb", "gpu", "heavy"))
                for r in rows):
            return False
        for key, cap in (("cpu", "cpuSlots"), ("memoryMb", "memoryMb"), ("gpu", "gpuSlots"), ("heavy", "heavySlots")):
            used = sum(r[key] for r in others if key != "cpu" or r["state"] == "running")
            if me[key] + used > limits[cap]:
                return False
        reading = memory_reading()
        if reading is None:
            return False
        # Conservative double-accounting keeps promises safe before allocations
        # become visible in OS readings, including simultaneous cold starts.
        reserved = sum(r["memoryMb"] for r in others) + me["memoryMb"] + (0 if priority else 512)
        commit_mb = reading.get("commitFreeBytes", reading.get("commitFreeGb", 0) * 1024**3) / 1024**2
        ram_mb = reading.get("freeRamBytes", reading.get("freeRamGb", 0) * 1024**3) / 1024**2
        return (commit_mb >= limits["minFreeCommitMb"] + reserved
                and ram_mb >= limits["minFreeRamMb"] + reserved)

    def _make_room(self, rows):
        """Background work that must yield to this row stops here, before this one goes on."""
        for row in rows:
            if row["state"] == "running" and not row["gpu"] and _yields_to(row, self.row):
                row["pausedProcesses"] = _tree_pause(row, True, rows)
                row["state"] = "preempted"

    def stand_by(self, reason):
        """Say what this turn waits for ("" when it works again). The permit and its memory stay; only its precedence
        rests, so background work goes on meanwhile and makes room again in the same step in which the turn goes on."""
        with self.pool.transaction() as rows:
            row = next((r for r in rows if r["id"] == self.row["id"]), None)
            if row is None or row.get("waitsFor", "") == reason:
                return
            row["waitsFor"] = self.row["waitsFor"] = reason
            if not reason and row["priority"] != "background":
                import psutil
                try:
                    self._make_room(rows)
                except psutil.Error:
                    pass  # one could not be paused now; each background permit looks for itself every second (checkpoint)

    def acquire(self, timeout=120, cancelled=None, waiting=None):
        from .native_resource_profiles import scheduling_limits
        if self.fd is not None:
            raise RuntimeError("Lease already acquired")
        limits = scheduling_limits()
        self.row["limits"] = limits
        if self.row["priority"] == "background" and "leads" not in self.row:
            self.row["leads"] = caller_leads()
        for key, cap in (("cpu", "cpuSlots"), ("memoryMb", "memoryMb"), ("gpu", "gpuSlots")):
            if self.row[key] > limits[cap]:
                raise ValueError(f"Job requests more {key} than the machine limit")
        self.fd = _open_guard(self.pool.root / (self.row["id"] + ".guard"))
        if not _try_advisory_job_lock(self.fd):
            os.close(self.fd)
            self.fd = None
            raise RuntimeError("Could not acquire a unique resource lease")
        deadline = time.monotonic() + timeout
        said, first, look = 0.0, None, 0.0
        try:
            while True:
                if self._stop.is_set() or (cancelled and cancelled()):
                    raise InterruptedError("Stopped while waiting for resources")
                admitted, ahead = False, None
                # Asked before the list is locked: it may read a disk. A folder that is taken is looked at once a second.
                if self.folder_taken and (not first or time.monotonic() >= look):
                    first, look = self.folder_taken(), time.monotonic() + 1
                try:
                    with self.pool.transaction(self.row["id"]) as rows:
                        if self._stop.is_set() or _terminal_run(self.row):
                            raise InterruptedError("Stopped while waiting for resources")
                        if not any(r["id"] == self.row["id"] for r in rows):
                            rows.append(dict(self.row))
                        if self.row["priority"] != "background":
                            self._make_room(rows)
                        in_folder = [dict(r) for r in rows if _has_folder(self.row, r)] if self.row.get("byItself") else []
                        # One that waits for its folder keeps no place in the line for memory: another folder may be free.
                        self.row["waitsForFolder"] = bool(first or in_folder)
                        next(r for r in rows if r["id"] == self.row["id"])["waitsForFolder"] = self.row["waitsForFolder"]
                        if not first and self._fits(rows, limits):
                            self.row["state"] = "running"
                            next(r for r in rows if r["id"] == self.row["id"]).update(self.row)
                            admitted = True
                        elif waiting and time.monotonic() - said >= 1:
                            ahead = first or [*in_folder, *(dict(r) for r in rows if _yields_to(self.row, r))]
                except TimeoutError:
                    # A busy ledger is one more reason to wait, not a failure: a start waiting for room failed
                    # whole chats with "Resource/ownership ledger is busy" when the lock stayed held past 30 s
                    # (4 Dec night: three queued helper starts died in the same second).
                    pass
                if admitted:
                    break
                if ahead is not None:
                    waiting(ahead)
                    said = time.monotonic()
                if time.monotonic() >= deadline:
                    raise TimeoutError(ADMISSION_WAIT + " or dictation priority")
                time.sleep(.05)
            self._thread = threading.Thread(target=self._monitor, daemon=True)
            self._thread.start()
            return self
        except BaseException:
            self.release()
            raise

    def _monitor(self):
        while not self._stop.wait(1.0):
            try:
                self.checkpoint(wait=False)
                self._memory_cutoff()
            except Exception:
                # Keep the permit and retry; failed observation cannot grant it.
                continue

    def _memory_cutoff(self):
        """Enforce the declared child-tree budget, including while preempted."""
        if not self.row.get("process") or not self.row.get("enforceMemory"):
            return
        import psutil
        try:
            parent = psutil.Process(self.row["process"]["pid"])
            if parent.create_time() != self.row["process"]["birth"]:
                return
            tree = [parent] + parent.children(recursive=True)
            used = sum(max(p.memory_info().rss, getattr(p.memory_info(), "private", 0)) for p in tree)
            if used > self.row["memoryMb"] * 1024**2:
                with self.pool.transaction() as rows:
                    row = next(r for r in rows if r["id"] == self.row["id"])
                    row["error"] = "Managed process tree exceeded its memory reservation"
                    self.row.update(row)
                for process in reversed(tree):
                    try:
                        process.kill()
                    except psutil.NoSuchProcess:
                        pass
        except psutil.NoSuchProcess:
            pass

    def attach(self, process, *, enforce_memory=False):
        import psutil
        if process.pid == os.getpid():
            raise ValueError("The shared server cannot be preempted")
        try:
            birth = psutil.Process(process.pid).create_time()
        except psutil.NoSuchProcess:
            return False  # a fast command may already have completed normally
        with self.pool.transaction() as rows:
            row = next(r for r in rows if r["id"] == self.row["id"])
            row["process"] = {"pid": process.pid, "birth": birth}
            if row["state"] == "preempted":
                row["pausedProcesses"] = _tree_pause(row, True, rows)
            row["enforceMemory"] = enforce_memory
            self.row.update(row)
        self.checkpoint(wait=False)
        return True

    def checkpoint(self, wait=True):
        from .native_resource_profiles import scheduling_limits
        while self.fd is not None:
            blocked = False
            stack = ExitStack()
            try:
                rows = stack.enter_context(self.pool.transaction())
            except TimeoutError:
                # Busy ledger: keep the permit already held and look again; a failed look neither grants nor revokes.
                if not wait or self._stop.wait(.25):
                    return
                continue
            with stack:
                row = next((r for r in rows if r["id"] == self.row["id"]), None)
                if row is None:
                    return
                if row.get("error"):
                    raise RuntimeError(row["error"])
                # Only background work yields; a chat keeps running while Paul dictates.
                priority = row["priority"] == "background" and any(_yields_to(row, r) for r in rows)
                if priority:
                    if row["state"] == "running" and not row["gpu"]:
                        row["pausedProcesses"] = _tree_pause(row, True, rows)
                        row["state"] = "preempted"
                    # A deliberately enabled GPU holder must be able to finish
                    # and release VRAM; waiting behind its ASR waiter deadlocks.
                    blocked = not bool(row["gpu"])
                elif row["state"] == "preempted":
                    self.row.update(row)
                    if self._fits(rows, scheduling_limits()):
                        _tree_pause(row, False)
                        row.update(state="running", pausedProcesses=[])
                    else:
                        blocked = True
                self.row.update(row)
            if not blocked or not wait:
                return
            if self._stop.wait(.05):
                return

    @contextmanager
    def waiting(self, reason="external wait"):
        """Yield CPU only. Loaded models, RAM/VRAM and live children stay charged."""
        if self._wait_depth:
            self._wait_depth += 1
            try:
                yield
            finally:
                self._wait_depth -= 1
            return
        cpu = self.row["cpu"]
        self._wait_depth = 1
        try:
            with self.pool.transaction() as rows:
                row = next((r for r in rows if r["id"] == self.row["id"]), None)
                if row is None:
                    raise InterruptedError("This turn has ended")
                row.update(cpu=0, waitReason=str(reason)[:160])
                self.row.update(row)
            if self.on_yield:
                self.on_yield()
            yield
        finally:
            if self.on_resume:
                self.on_resume()
            self._wait_depth = 0
            # Re-admit the existing continuation, never invoke the action again.
            from .native_resource_profiles import scheduling_limits
            while self.fd is not None:
                with self.pool.transaction() as rows:
                    self.row["cpu"] = cpu
                    if self._fits(rows, scheduling_limits()):
                        row = next((r for r in rows if r["id"] == self.row["id"]), None)
                        if row is None:
                            break
                        row.update(cpu=cpu, waitReason="")
                        break
                time.sleep(.05)

    def release(self):
        self._stop.set()
        # Never join the monitor here: terminal control may hold a broker lock
        # needed by the worker, and the monitor may itself be awaiting the ledger.
        with self._release_lock:
            if self.fd is None:
                return
            try:
                with self.pool.transaction() as rows:
                    for row in rows:
                        if row["id"] == self.row["id"]:
                            _resume_pinned(row.get("pausedProcesses", []))
                    rows[:] = [r for r in rows if r["id"] != self.row["id"]]
            finally:
                _release_advisory_job_lock(self.fd)
                os.close(self.fd)
                self.fd = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *exc):
        self.release()


@contextmanager
def useful_wait(reason="external wait"):
    lease = CURRENT_LEASE.get()
    if lease is None:
        yield
    else:
        with lease.waiting(reason):
            yield


@contextmanager
def dictation_priority(label="dictation/ASR"):
    """Nested transcription/fallback calls share a single priority request."""
    if _AUDIO_LEASE.get() is not None:
        yield None if _AUDIO_LEASE.get() is _NO_LEASE else _AUDIO_LEASE.get()
        return
    with useful_wait(label):
        # Priority is a courtesy to background work, never a gate on speech: if the ledger can't be had within a
        # second (busy, unreadable), the audio goes through without it.
        lease = ResourceAdmission().lease(cpu=1, memory_mb=512, gpu=1, priority="dictation", label=label)
        try:
            lease.acquire(timeout=1.0)
        except (OSError, RuntimeError, ValueError, InterruptedError):
            lease = None
        token = _AUDIO_LEASE.set(lease or _NO_LEASE)
        try:
            yield lease
        finally:
            _AUDIO_LEASE.reset(token)
            if lease is not None:
                lease.release()


def run_agent(broker, run, execute):
    """Product broker hook: cap turns and register their actual child for ASR.

    No adapter process is guessed from a name. Only child_status for this run
    can register a process, and the lease pins its creation time.
    """
    pool = ResourceAdmission()
    priority = run.data.get("resourcePriority", "background")
    # An agent chat waits on its model most of the time, so it takes no CPU slot: only real free RAM and
    # commit (checked in _fits) decide how many run at once: the
    # hardware is the only limit. (The CPU slot made the 5th Codex helper wait an hour behind 4 others.)
    lease = pool.lease(cpu=0, memory_mb=512, priority=priority, label="agent:" + run.data["runId"])
    lease.row.update(runStore=str(broker.db_path.resolve()), runId=run.data["runId"])
    if run.data.get("effort") == "persistent":
        lease.row["persistent"] = True
    if priority == "background":
        asked = getattr(broker, "works_for", {}).pop(run.data["runId"], None)
        lease.row["leads"] = list(dict.fromkeys([*lead_chats(broker, run.data.get("parentSessionId")), *lead_chats(broker, asked)]))
    from .connected_sessions.runs import only_reads, starts_by_itself
    if not only_reads(run.data) and (folder := broker.folder_key(run.data.get("workspaceRoot"))):
        lease.row["folder"] = folder
        if priority == "background" and starts_by_itself(run.data):
            lease.row["byItself"] = True
            lease.folder_taken = lambda: broker.folder_taken(folder, leads=lease.row["leads"], but=run.data["runId"])
    key = (str(broker.root.resolve()), run.data["runId"])
    with _MUTEX:
        _RUN_LEASES[key] = lease
    stopped = threading.Event()
    watcher = None
    token = None
    from .orchestration_planner import TURN_POLICY
    policy_token = TURN_POLICY.set({"approvalAvailable": bool(run.data.get("approvalAvailable"))})
    try:
        if run.stop_requested or run.terminal:
            return
        helpers = [r for r in pool.snapshot() if r["state"] != "queued" and _yields_to(r, lease.row)]
        if priority == "interactive" and helpers:
            run.data["resourceNote"] = f"Making room for your chat: {len(helpers)} background helpers are yielding. They continue when your chat finishes."
        # An interactive chat is admitted at once (_fits), so it never shows a wait. Background work can wait.
        elsewhere = run.data.get("waiting") if getattr(run, "held_by", None) else None
        if priority == "background":
            run.data["waiting"] = {"reason": "resources", "message": "Waiting for room on this PC, or for your chat and dictation to finish.",
                                   "since": run.data["startedAt"]}
            broker._persist(run)
            broker._publish_run_state(run)
        # A chat turn waits for room as long as it takes: it stays visibly "waiting" and Stop still works.
        # The old 120 s limit failed long background work whenever free RAM dipped (9 Nov: a goal chat
        # failed with "Waiting for CPU/RAM/GPU headroom" while the PC had 2.6 GB free).
        def say(ahead):
            """What is waited for can change while it waits: the chat it names ended, and now memory is short."""
            in_folder = [] if isinstance(ahead, str) else [row for row in ahead if _has_folder(lease.row, row)]
            message = (ahead if isinstance(ahead, str) else broker.folder_words(broker.store.load(in_folder[0]["runId"]) or {},
                                                                                                      in_folder[0]["priority"] == "interactive")
                       if in_folder else waiting_for(broker, ahead) + " This goes on by itself after that." if ahead else
                       "Waiting for free memory on this PC. This goes on by itself when there is room.")
            told = run.data.get("waiting") or {}
            if told.get("reason") == "resources" and told.get("message") != message:
                run.data["waiting"] = {**told, "message": message}
                broker._persist(run)
                broker._publish_run_state(run)

        lease.acquire(timeout=float("inf"), cancelled=lambda: run.stop_requested or run.terminal, waiting=say)
        if elsewhere:
            run.data["waiting"] = elsewhere  # there is room now, but another app still has this chat: it goes on saying so
        else:
            run.data.pop("waiting", None)
        # The idle watchdog counts silence from here, when the turn really starts, not from when it was queued.
        run.last_output = time.monotonic()
        broker._persist(run)
        if run.stop_requested or run.terminal:
            return
        broker._publish_run_state(run)
        token = CURRENT_LEASE.set(lease)
        def follow():
            told = ""
            while not stopped.wait(.1):
                if run.terminal or run.stop_requested:
                    lease.release()
                    return
                reason = waits_for(run)
                if reason != told:
                    try:
                        lease.stand_by(reason)
                        told = reason
                    except (OSError, ValueError, TimeoutError):
                        pass  # the list is busy: it is told in the next look, and nothing is given up meanwhile
                probe = getattr(run.adapter, "child_status", None)
                try:
                    state = probe(run.data["runId"]) if callable(probe) else None
                    if state and state.get("alive") and state.get("pid"):
                        from types import SimpleNamespace
                        if (lease.row.get("process") or {}).get("pid") != int(state["pid"]):
                            lease.attach(SimpleNamespace(pid=int(state["pid"])))
                except (OSError, ValueError, RuntimeError):
                    continue
        watcher = threading.Thread(target=follow, daemon=True)
        watcher.start()
        lease.checkpoint()
        if not (run.stop_requested or run.terminal):
            return execute()
    except Exception as error:
        if not run.terminal:
            broker._set_state(run, "cancelled" if run.stop_requested else "failed", error=str(error))
            broker._retire(run)
    finally:
        stopped.set()
        if watcher:
            watcher.join()
        if token is not None:
            CURRENT_LEASE.reset(token)
        lease.release()
        TURN_POLICY.reset(policy_token)
        with _MUTEX:
            if _RUN_LEASES.get(key) is lease:
                _RUN_LEASES.pop(key, None)


class ProcessAdmission:
    def __init__(self, root):
        self.base = Path(root) / ".agent_control" / "process_admission"
        self.base.mkdir(parents=True, exist_ok=True)
        self.descriptor = None
        self.slot = None
        self.machine_lease = None

    def acquire(self, actor):
        if self.descriptor is not None:
            return True
        slots = ["operator-reserve", "shared-0", "shared-1"] if actor == "operator" else ["shared-0", "shared-1"]
        for slot in slots:
            fd = _open_guard(self.base / (slot + ".guard"))
            try:
                acquired = _try_advisory_job_lock(fd)
            except BaseException:
                os.close(fd)
                raise
            if acquired:
                self.descriptor, self.slot = fd, slot
                try:
                    self.machine_lease = ResourceAdmission().lease(cpu=1, memory_mb=4096, heavy=True, label="managed program")
                    self.machine_lease.acquire(timeout=0)
                except TimeoutError:
                    self.release()
                    return False
                except BaseException:
                    self.release()
                    raise
                return True
            os.close(fd)
        return False

    def release(self):
        if self.machine_lease is not None:
            self.machine_lease.release()
            self.machine_lease = None
        if self.descriptor is not None:
            try:
                _release_advisory_job_lock(self.descriptor)
            finally:
                os.close(self.descriptor)
                self.descriptor = None



def inherited_resource():
    """A traced descendant shares its actual ancestor's tree reservation.

    An environment string alone never creates an exemption: the OS ancestry
    must lead to the live recorded process with the same creation time.
    """
    identity = os.environ.get("NEYVIA_RESOURCE_PARENT_ID")
    if not identity:
        return False
    import psutil
    from .process_tree import ancestors
    candidates = [psutil.Process()]
    for pid in ancestors(os.getpid()):
        try:
            candidates.append(psutil.Process(pid))
        except psutil.Error:
            break
    pool = ResourceAdmission()
    # A proof worker gets its own home folder, so its own ledger is empty: the ancestor's reservation is looked up in the
    # ledger that holds it (15 Dec: every worker asked for 4 GB a second time and gave up after 45 s on a busy PC).
    pool.root = Path(os.environ.get("NEYVIA_RESOURCE_PARENT_DIR") or pool.root)
    for row in pool.snapshot():
        target = row.get("process") or {}
        if row["id"] == identity and row["state"] != "queued":
            return any(p.pid == target.get("pid") and p.create_time() == target.get("birth") for p in candidates)
    return False

