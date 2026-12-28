"""Cancellation and recovery for a single active chat, shared by desktop and web processes.

The stop request names a turn, never a PID or arbitrary command. The process
which owns that turn observes the request and stops its own runtime child.

A turn can also outlive the process that owned it: the desktop app can crash
or be closed while a response is streaming. The registration then still says
``running`` although nobody will ever finish it. Status reads and stop
requests detect that the owner has exited, record the turn as
``interrupted``, stop any runtime child it left behind, and close the turn's
event stream so every window watching it can settle instead of waiting.
"""

from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from typing import Any, Iterator
import uuid


_TURN_ID = re.compile(r"[A-Za-z0-9_.-]{1,180}\Z")
_TOKEN = re.compile(r"[a-f0-9]{32}\Z")
_TERMINAL_STATES = frozenset({"finished", "cancelled", "failed", "interrupted"})
# A process created this long after the run registered cannot be its owner:
# the operating system reused the PID after the original owner exited.
_PID_REUSE_TOLERANCE_SECONDS = 5.0
_MAX_RUNTIME_PROCESSES = 8
_MAX_RESULT_BYTES = 4 * 1024 * 1024
_RESULT_KEYS = (
    "ok", "reply", "finalMessage", "message", "runtime", "sessionId", "externalRuntimeSessionId",
    "route", "status", "error", "elapsedMs", "command", "toolTimeline", "filesChanged",
    "changeEvidenceAvailable", "readOnly", "compartment", "pendingQuestions", "promptHash",
    "turnReceipt", "proofArtifacts", "recovery", "processStopped", "cancelledByUser",
    "conversationPersistence", "completedAt", "proof", "turnCompletion",
)
INTERRUPTED_MESSAGE = "Neyvia closed while this response was running, so it could not finish."
RUNTIME_GONE_MESSAGE = "The agent process ended without a result, so Neyvia closed this response."


class ChatRunCancelled(RuntimeError):
    def __init__(self) -> None:
        run = _current_run.get()
        request = _read_json(run.stop_file) if run is not None else None
        source = str((request or {}).get("source") or "user")
        reason = str((request or {}).get("reason") or "")[:500]
        message = "Stopped by you." if source == "user" else f"Stopped by Neyvia ({source}): {reason or 'automatic guard'}. Resume this same chat to continue."
        super().__init__(message)
        self.recovery = {
            "code": "user_cancelled",
            "stopSource": source, "stopReason": reason,
            "sideEffects": "uncertain",
            "retrySafety": "reconcile_before_retry",
        }


class _ActiveRun:
    __slots__ = ("path", "stop_file", "token")

    def __init__(self, path: Path, stop_file: Path, token: str) -> None:
        self.path = path
        self.stop_file = stop_file
        self.token = token


_current_run: ContextVar[_ActiveRun | None] = ContextVar("neyvia_chat_run", default=None)


def _run_path(root: Path, turn_id: object) -> Path:
    value = str(turn_id or "").strip()
    if not _TURN_ID.fullmatch(value) or value in {".", ".."}:
        raise ValueError("Invalid chat turn id.")
    return Path(root) / ".agent_control" / "chat_runs" / f"{value}.json"


def _result_path(root: Path, turn_id: object) -> Path:
    state_path = _run_path(root, turn_id)
    return state_path.parent / "results" / state_path.name


def _write_json(path: Path, value: dict) -> None:
    # Readers briefly deny replacement on Windows. The shared durable writer
    # preserves complete bytes and retries that sharing conflict, rather than
    # losing a real completion and later calling its exited owner interrupted.
    from .durability import atomic_write_text
    atomic_write_text(path, json.dumps(value, ensure_ascii=True, separators=(",", ":")))


_write_state = _write_json


def _read_json(path: Path) -> dict | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def _listed_start_time(pid: int) -> float | None:
    """The start time in Windows' own process list, for a process that refuses to be opened (access denied).

    After a restart an old number often belongs to a Windows service, which refuses. Taken as "running, start unknown",
    it kept a cut-off chat busy for as long as that service ran. psutil reads the list, which is slower."""
    import psutil

    try:
        return psutil.Process(pid).create_time()
    except psutil.NoSuchProcess:
        return None
    except (psutil.Error, OSError):
        return 0.0  # it exists; its start time stays unknown


def _windows_process_started_at(pid: int) -> float | None:
    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
    kernel.GetExitCodeProcess.restype = wintypes.BOOL
    kernel.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(FILETIME)] * 4
    kernel.GetProcessTimes.restype = wintypes.BOOL
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel.CloseHandle.restype = wintypes.BOOL
    handle = kernel.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return _listed_start_time(pid) if ctypes.get_last_error() == 5 else None
    try:
        exit_code = wintypes.DWORD()
        if not kernel.GetExitCodeProcess(handle, ctypes.byref(exit_code)) or exit_code.value != 259:
            return None  # 259 is STILL_ACTIVE
        creation, exited, kernel_time, user_time = FILETIME(), FILETIME(), FILETIME(), FILETIME()
        if not kernel.GetProcessTimes(handle, ctypes.byref(creation), ctypes.byref(exited),
                                      ctypes.byref(kernel_time), ctypes.byref(user_time)):
            return 0.0
        ticks = (int(creation.high) << 32) | int(creation.low)
        return ticks / 10_000_000 - 11_644_473_600
    finally:
        kernel.CloseHandle(handle)


def _mac_process_started_at(pid: int) -> float | None:
    """The kernel's own record of a process (sysctl kern.proc.pid), readable for every user's processes.

    Its start time never changes. psutil's create_time() moves with a later clock correction, by an amount that
    differs per process, so a saved value could not be compared with it."""
    import ctypes

    query = (ctypes.c_int * 4)(1, 14, 1, pid)  # CTL_KERN, KERN_PROC, KERN_PROC_PID
    record, size = ctypes.create_string_buffer(648), ctypes.c_size_t(648)  # struct kinfo_proc
    if ctypes.CDLL(None, use_errno=True).sysctl(query, 4, record, ctypes.byref(size), None, ctypes.c_size_t(0)):
        raise OSError(ctypes.get_errno(), "The process record could not be read")
    if not size.value:
        return None
    # Check the returned extern_proc before trusting its start timeval. A
    # short read or a different layout must never identify another process.
    raw = record.raw
    if size.value < 44 or int.from_bytes(raw[40:44], "little") != pid:
        raise OSError("Unexpected process record")
    if raw[36] == 5:  # p_stat is SZOMB: it has exited
        return None
    seconds = int.from_bytes(raw[:8], "little")
    micros = int.from_bytes(raw[8:12], "little")
    if not seconds or micros >= 1_000_000:
        raise OSError("Invalid process start time")
    return seconds + micros / 1_000_000


def _posix_process_started_at(pid: int) -> float | None:
    if sys.platform == "darwin":
        try:
            return _mac_process_started_at(pid)
        except OSError:
            pass  # only whether it exists can be told, below
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except PermissionError:
        pass  # another user's process: it exists, and its start time can still be read
    except OSError:
        return None
    if sys.platform == "darwin":
        return 0.0  # sysctl failed. The Linux /proc format cannot establish a Mac process identity.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="ascii", errors="replace")
        fields = stat[stat.rindex(")") + 2:].split()
        if fields and fields[0] == "Z":
            return None  # A zombie has exited; only its exit status remains.
        start_ticks = int(fields[19])
        boot_time = next(
            int(line.split()[1])
            for line in Path("/proc/stat").read_text(encoding="ascii").splitlines()
            if line.startswith("btime ")
        )
        return boot_time + start_ticks / os.sysconf("SC_CLK_TCK")
    except (OSError, ValueError, IndexError, StopIteration):
        return 0.0


def process_started_at(pid: object) -> float | None:
    """Return a live process's start time; 0.0 when alive but unknown, None when gone."""
    try:
        value = int(pid)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return None
    if value <= 0 or (sys.platform == "darwin" and value > 0x7fffffff):  # sysctl takes a signed C int
        return None
    try:
        return _windows_process_started_at(value) if os.name == "nt" else _posix_process_started_at(value)
    except OSError:
        return None


def same_process_start(started: float, recorded: float) -> bool:
    """Compare known starts. Darwin's kernel timeval survives JSON and SQLite exactly."""
    if sys.platform == "darwin":
        return started == recorded
    return abs(started - recorded) <= 2.0


def process_replaced(pid: object, recorded_start: object, seen_at: object = 0.0) -> bool | None:
    """Whether a saved process number now belongs to another program: the system gives old numbers out again.

    ``recorded_start`` is the start time saved with the number (0 when it could not be read then). ``seen_at`` is any
    moment the recorded process was known to run, in epoch seconds: a program that started later is another one.
    None when nobody can tell: the number is free, its start time cannot be read, or nothing was saved to compare.
    Something about to stop the process needs False here, not just "still running"."""
    return _start_replaced(process_started_at(pid), recorded_start, seen_at)


def _start_replaced(started: float | None, recorded_start: object, seen_at: object) -> bool | None:
    if not started:
        return None
    try:
        recorded = float(recorded_start or 0)  # type: ignore[arg-type]
        if recorded:
            return not same_process_start(started, recorded)
        seen = float(seen_at or 0)  # type: ignore[arg-type]
    except (TypeError, ValueError, OverflowError):
        return None
    return started > seen + _PID_REUSE_TOLERANCE_SECONDS if seen else None


def process_alive(pid: object, recorded_start: object, seen_at: object = 0.0) -> bool:
    """Keep possibly live work busy. This conservative check never grants control of a PID."""
    started = process_started_at(pid)
    return started is not None and _start_replaced(started, recorded_start, seen_at) is not True


def this_worker() -> dict:
    """The program a run is being worked on by, saved with the run, so that the next one can tell whether it is still there."""
    return {"pid": os.getpid(), "startedAt": process_started_at(os.getpid())}


def worker_place(worker: object) -> str:
    """Where the program saved with a run (``this_worker``) is: "here", "elsewhere" (it still works), or "gone"."""
    worker = worker if isinstance(worker, dict) else {}
    pid = worker.get("pid")
    if not process_alive(pid, worker.get("startedAt")):
        return "gone"
    return "here" if int(pid) == os.getpid() else "elsewhere"


def _owner_alive(state: dict) -> bool:
    return process_alive(state.get("processId"), state.get("processStartedAt"), state.get("startedAt"))


def _stop_process_tree(pid: int, *, expected_start: float | None = None) -> bool:
    try:
        if os.name == "nt":
            completed = subprocess.run(  # noqa: S603
                ["taskkill.exe", "/PID", str(pid), "/T", "/F"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=10, check=False, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            return completed.returncode == 0
        from .process_tree import stop_tree
        return stop_tree(pid, expected_start=expected_start)
    except (OSError, subprocess.SubprocessError):
        return False


def _stop_orphaned_runtime_processes(state: dict) -> list[dict]:
    """Stop runtime children an exited owner left behind, only if their identity still matches."""
    outcomes = []
    for entry in state.get("runtimeProcesses") or []:
        if not isinstance(entry, dict):
            continue
        pid = entry.get("processId")
        try:
            recorded = float(entry.get("processStartedAt") or 0)
        except (TypeError, ValueError, OverflowError):
            recorded = 0.0
        started = process_started_at(pid)
        if started is None:
            outcomes.append({"processId": pid, "state": "already_exited"})
        elif not recorded or not started or not same_process_start(started, recorded):
            # Without a matching identity the PID may now belong to something else.
            outcomes.append({"processId": pid, "state": "identity_unverified"})
        else:
            stopped = _stop_process_tree(int(pid), expected_start=started)
            outcomes.append({"processId": pid, "state": "stopped" if stopped else "stop_failed"})
    return outcomes


def stop_recorded_processes(root: Path, turn_id: object) -> bool:
    """End the runtime children a turn recorded (a second Stop); True when none of them runs any more."""
    outcomes = _stop_orphaned_runtime_processes(_read_json(_run_path(root, turn_id)) or {})
    return all(row["state"] in ("already_exited", "stopped") for row in outcomes)


def _close_stream(root: Path, turn_id: str, status: str, message: str) -> None:
    from .chat_stream import append_chat_stream

    try:
        append_chat_stream(root, turn_id, {"kind": "runtime.done", "status": status, "message": message})
    except (OSError, ValueError):
        pass


def _mark_interrupted(root: Path, path: Path, state: dict) -> dict:
    current = _read_json(path)
    if current is None or current.get("token") != state.get("token") or current.get("state") != "running":
        # The owner finished, or a newer invocation replaced it, after our read.
        return current or state
    interrupted = {
        **current,
        "state": "interrupted",
        "finishedAt": time.time(),
        "interruptedReason": "owner_process_exited",
        "runtimeProcessOutcomes": _stop_orphaned_runtime_processes(current),
    }
    _write_state(path, interrupted)
    for stop_file in path.parent.glob(f"{path.stem}.*.stop"):
        stop_file.unlink(missing_ok=True)
    _close_stream(root, path.stem, "interrupted", INTERRUPTED_MESSAGE)
    return interrupted


def _runtime_alive(entry: dict) -> bool:
    return process_alive(entry.get("processId"), entry.get("processStartedAt"))


def runtime_processes(root: Path, turn_id: object) -> dict | None:
    """The runtime children a turn recorded, ``{"state", "processes", "alive"}``, or None before it recorded any.

    ``alive`` is False once every one has exited (a reused pid with another start time counts as exited)."""
    state = _read_json(_run_path(root, turn_id)) or {}
    processes = [entry for entry in state.get("runtimeProcesses") or [] if isinstance(entry, dict) and entry.get("processId")]
    if not processes:
        return None
    return {"state": state.get("state"), "processes": processes, "alive": any(_runtime_alive(entry) for entry in processes)}


def interrupt_runtime_gone(root: Path, turn_id: object) -> bool:
    """End a running turn whose runtime children have all exited although its owner lives; True when it did.

    Its service call never returned (22 Oct: two Native turns stayed running for good after their agent CLI
    exited). With the owner alive, status reads kept the turn running, so the chat refused new messages as busy
    elsewhere. The connected-sessions broker calls this once it has ended such a run. The stop request is left in
    place, so the call ends the turn itself if it ever wakes, and its own final write then replaces this one."""
    path = _run_path(root, turn_id)
    found = runtime_processes(root, turn_id)
    if found is None or found["alive"] or found["state"] != "running":
        return False
    current = _read_json(path)
    if current is None or current.get("state") != "running":
        return False
    _write_state(path, {**current, "state": "interrupted", "finishedAt": time.time(),
                        "interruptedReason": "runtime_process_exited"})
    _close_stream(Path(root), path.stem, "interrupted", RUNTIME_GONE_MESSAGE)
    return True


@contextmanager
def active_chat_run(root: Path, turn_id: object) -> Iterator[None]:
    """Register the active turn without imposing any elapsed-time deadline."""
    if not str(turn_id or "").strip():
        yield
        return
    path = _run_path(root, turn_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    _result_path(root, turn_id).unlink(missing_ok=True)
    nonce = uuid.uuid4().hex
    stop_file = path.with_name(f"{path.stem}.{nonce}.stop")
    state = {
        "turnId": path.stem, "token": nonce, "state": "running",
        "processId": os.getpid(), "processStartedAt": process_started_at(os.getpid()) or 0.0,
        "startedAt": time.time(),
    }
    _write_state(path, state)
    context_token = _current_run.set(_ActiveRun(path, stop_file, nonce))
    terminal = "finished"
    try:
        yield
    except ChatRunCancelled:
        terminal = "cancelled"
        raise
    except BaseException:
        terminal = "failed"
        raise
    finally:
        _current_run.reset(context_token)
        # Never overwrite the metadata for a newer invocation of this turn.
        try:
            current = _read_json(path)
            if current is not None and current.get("token") == nonce:
                _write_state(path, {**current, "state": terminal, "finishedAt": time.time()})
        finally:
            stop_file.unlink(missing_ok=True)


def note_runtime_process(pid: object) -> None:
    """Remember a runtime child so it can be stopped if its owner disappears."""
    run = _current_run.get()
    if run is None:
        return
    started = process_started_at(pid)
    if not started:
        return
    try:
        current = _read_json(run.path)
        if current is None or current.get("token") != run.token:
            return
        processes = [item for item in current.get("runtimeProcesses") or [] if isinstance(item, dict)]
        processes.append({"processId": int(pid), "processStartedAt": started})  # type: ignore[arg-type]
        _write_state(run.path, {**current, "runtimeProcesses": processes[-_MAX_RUNTIME_PROCESSES:]})
    except (OSError, ValueError, TypeError):
        pass


def chat_cancellation_requested() -> bool:
    run = _current_run.get()
    return run is not None and run.stop_file.is_file()


def expect_codex_inventory(root: Path, turn_id: str, session_id: str) -> None:
    """Record the host's inventory expectation before launching its Native child.

    This is an internal controller operation, not a command or model tool. A
    child record cannot declare that its own missing invocations were complete.
    """
    run = _current_run.get()
    path = _run_path(root, turn_id)
    if (run is None or run.path.resolve() != path.resolve()
            or not isinstance(session_id, str) or not session_id or len(session_id) > 240):
        raise ValueError('Only the active Native controller can declare inventory coverage')
    current = _read_json(path)
    if (current is None or current.get('token') != run.token
            or current.get('state') != 'running' or current.get('processId') != os.getpid()):
        raise ValueError('Native controller registration changed')
    expected = {'schema': 'neyvia.codex-invocations.v1', 'sessionId': session_id}
    if current.get('codexInventoryExpected') not in (None, expected):
        raise ValueError('Native inventory expectation changed')
    _write_state(path, {**current, 'codexInventoryExpected': expected})


def _compartment_without_session_window(compartment: dict[str, Any], result: dict[str, Any]) -> dict[str, Any]:
    """Keep this turn's compartment, not its copy of the session's messages and receipts.

    Nothing that reads a recorded result uses the session window, and the
    persisted conversation turn rebuilds it; record where that turn is.
    """
    from .turn_compartment import WINDOW_KEYS, without_window

    if not any(key in compartment for key in WINDOW_KEYS):
        return compartment
    trimmed = without_window(compartment)
    persistence = result.get("conversationPersistence")
    if isinstance(persistence, dict) and persistence.get("turnId"):
        trimmed["windowRef"] = {
            "conversationId": persistence.get("conversationId"),
            "turnId": persistence.get("turnId"),
        }
    from .proofs_a_control import require
    require(trimmed == {**{key: value for key, value in compartment.items() if key not in WINDOW_KEYS},
                        **({"windowRef": {"conversationId": persistence.get("conversationId"), "turnId": persistence["turnId"]}}
                           if isinstance(persistence, dict) and persistence.get("turnId") else {})},
            "control.result-compaction", "removing the session copy changed turn metadata")
    return trimmed


def compact_recorded_results(root: Path, *, dry_run: bool = False) -> dict[str, Any]:
    """Remove the session window from results recorded before it was left out."""
    report = {"files": 0, "compacted": 0, "bytesBefore": 0, "bytesAfter": 0, "dryRun": dry_run}
    directory = Path(root) / ".agent_control" / "chat_runs" / "results"
    for path in sorted(directory.glob("*.json")) if directory.is_dir() else []:
        value = _read_json(path)
        if value is None:
            continue
        size = path.stat().st_size
        report["files"] += 1
        report["bytesBefore"] += size
        compartment = value.get("compartment")
        if not isinstance(compartment, dict):
            report["bytesAfter"] += size
            continue
        trimmed = _compartment_without_session_window(compartment, value)
        if trimmed is compartment:
            report["bytesAfter"] += size
            continue
        value["compartment"] = trimmed
        encoded = json.dumps(value, ensure_ascii=True, separators=(",", ":"), default=str)
        report["compacted"] += 1
        report["bytesAfter"] += len(encoded.encode("ascii"))
        if not dry_run:
            _write_json(path, value)
    return report


_RESULT_LOCKS = tuple(threading.RLock() for _ in range(64))


def record_chat_run_result(root: Path, turn_id: object, result: dict[str, Any]) -> None:
    """Keep the final result so a window that reconnects later can show it."""
    if not isinstance(result, dict):
        return
    from .harness_jobs import _exclusive_job_lock
    path = _result_path(root, turn_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = _RESULT_LOCKS[hash(str(path.resolve()).casefold()) % len(_RESULT_LOCKS)]
    with lock, _exclusive_job_lock(path, timeout_seconds=30):
        _record_chat_run_result_locked(root, turn_id, result)


def _record_chat_run_result_locked(root: Path, turn_id: object, result: dict[str, Any]) -> None:
    compact = {key: result[key] for key in _RESULT_KEYS if key in result}
    compact.setdefault("completedAt", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
    if isinstance(compact.get("compartment"), dict):
        compact["compartment"] = _compartment_without_session_window(compact["compartment"], result)
    encoded = json.dumps(compact, ensure_ascii=True, separators=(",", ":"), default=str)
    receipt = compact.get("turnReceipt")
    usage = receipt.get("usage") if isinstance(receipt, dict) else None
    # Drop the compartment first if the result is still oversized, and keep
    # the turn's usage even when its receipt has to go.
    for keys in (("compartment",), ("toolTimeline", "turnReceipt")):
        if len(encoded) <= _MAX_RESULT_BYTES:
            break
        for key in keys:
            compact.pop(key, None)
        if isinstance(usage, dict):
            compact["usage"] = usage
        compact["resultTruncated"] = True
        encoded = json.dumps(compact, ensure_ascii=True, separators=(",", ":"), default=str)
    _write_json(_result_path(root, turn_id), json.loads(encoded))
    from .proofs_a_control import check_recorded_result
    check_recorded_result(result, _read_json(_result_path(root, turn_id)))


def chat_run_status(root: Path, turn_id: object) -> dict[str, Any]:
    """Report whether a turn is really running, reconciling one whose owner exited."""
    path = _run_path(root, turn_id)
    state = _read_json(path)
    result = _read_json(_result_path(root, turn_id))
    if state is None:
        return {"ok": True, "turnId": path.stem, "status": "unknown", "result": result}
    status = str(state.get("state") or "unknown")
    if status == "running" and not _owner_alive(state):
        state = _mark_interrupted(Path(root), path, state)
        status = str(state.get("state") or "interrupted")
    stream = Path(root) / ".agent_control" / "chat_streams" / f"{path.stem}.jsonl"
    try:
        last_activity = stream.stat().st_mtime
    except OSError:
        last_activity = None
    return {
        "ok": True,
        "turnId": path.stem,
        "status": status,
        "startedAt": state.get("startedAt"),
        "finishedAt": state.get("finishedAt"),
        "lastActivityAt": last_activity,
        "stopRequested": status == "running" and any(path.parent.glob(f"{path.stem}.*.stop")),
        "interruptedReason": state.get("interruptedReason", ""),
        "message": (RUNTIME_GONE_MESSAGE if state.get("interruptedReason") == "runtime_process_exited" else INTERRUPTED_MESSAGE)
        if status == "interrupted" else "",
        "result": result if status in _TERMINAL_STATES else None,
    }


def request_chat_cancellation(root: Path, turn_id: object, *, source: str = "user", reason: str = "") -> dict:
    path = _run_path(root, turn_id)
    state = _read_json(path)
    if state is None:
        return {"ok": False, "status": "not_running", "turnId": path.stem}
    nonce = str(state.get("token") or "")
    if state.get("state") != "running" or not _TOKEN.fullmatch(nonce):
        return {"ok": True, "status": "already_finished", "turnId": path.stem, "state": state.get("state")}
    if not _owner_alive(state):
        _mark_interrupted(Path(root), path, state)
        return {"ok": True, "status": "interrupted", "turnId": path.stem, "message": INTERRUPTED_MESSAGE}
    stop_file = path.with_name(f"{path.stem}.{nonce}.stop")
    if not stop_file.exists():
        _write_json(stop_file, {"token": nonce, "source": str(source)[:80], "reason": str(reason)[:500], "requestedAt": time.time()})
    return {"ok": True, "status": "stop_requested", "turnId": path.stem}
