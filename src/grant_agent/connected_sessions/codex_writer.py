"""Read-only probes of Codex's cross-process writer lock (never touch rollouts)."""
from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
from typing import Any
from ..proofs_a_providers import checked


def foreign_writer(thread: dict[str, Any], *, owner: str, own_pid: int | None = None) -> dict[str, Any] | None:
    """External lock ownership outlives activity; connection-local status wins.

    idle/active/systemError means loaded by this app-server, not an external
    writer. A completed turn disappears from the adapter's active runs while its
    connection retains the lock. notLoaded (or legacy missing status) still
    requires the OS-lock/rollout probe, even when the foreign owner is idle.
    """
    from .codex_items import rollout_activity
    if isinstance(thread.get("status"), dict) and thread["status"].get("type") in {"idle", "active", "systemError"}:
        return None
    locked = active_writer(str(thread.get("id") or ""), thread.get("path"))
    if locked is False:
        with _HOLDERS_LOCK:  # free now: whoever takes it next is asked for, not remembered
            for key in [key for key in _HOLDERS if key[1].endswith(os.path.normcase(f"{thread.get('id')}.lock"))]:
                del _HOLDERS[key]
        return None
    # 19 Oct: Neyvia's own app-server held this lock mid-turn and the chat read "working in the Codex app",
    # refusing Paul's message. Whoever holds the lock decides: our app-server (or its child) is not foreign.
    if locked is True and own_pid and _held_by(own_pid, _lock_path(str(thread.get("id") or ""), thread.get("path"))):
        return None
    activity = rollout_activity(thread.get("path"), held=locked is True)
    if locked is not True and not activity["inProgress"]:
        return None
    return {"owner": owner, "since": activity.get("since"), "ageSeconds": activity.get("ageSeconds"),
            "working": bool(activity["inProgress"]) if locked is True else True}


def _codex_home(rollout_path: Any) -> Path:
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if rollout_path:
        for parent in Path(str(rollout_path)).parents:
            if parent.name in ("sessions", "archived_sessions"):
                return parent.parent
    return home


def _lock_path(thread_id: str, rollout_path: Any) -> Path:
    return _codex_home(rollout_path) / "thread-writer-locks" / f"{thread_id}.lock"


# Who holds a lock changes when a chat is opened or closed somewhere, not between two status polls; a Restart
# Manager query takes from tens of milliseconds to over a second and ran every 2 s per locked chat, inside chat
# listings (2 Nov: ~500 of 5515 live samples, list p95 spikes of 2-8 s on a scratch copy). 9 Nov: at 10 s per lock the
# background refreshes alone kept about a third of a core busy (391 of 1110 live samples), which starved requests on a
# PC short of memory ("Reconnecting to Neyvia"). The lock probe stays fresh on every call; only "is the holder us" lags.
# 15 Dec: one query is 1.8 s of processor time with 740 processes, and one per lock took two cores for seconds after
# every chat list. The locks that were ours are now asked about together, and less often: one that is let go is seen at
# once by the probe, which forgets the answer.
HOLDER_TTL_SECONDS = 30.0
OURS_TTL_SECONDS = 300.0
_HOLDERS: dict[tuple[int, str], list] = {}  # key -> [computed_at, answer, refreshing]
_DUE: list[tuple[tuple[int, str], Path]] = []  # answers to look up again, waiting for the one refreshing thread
_HOLDERS_LOCK = threading.Lock()


def _held_by(own_pid: int, path: Path) -> bool:
    """True when every process holding ``path`` open is ``own_pid`` or runs under it.

    The first answer for a lock is computed in place; after that the last answer is returned at once and, once
    old enough, recomputed by the background thread. The lock probe itself (active_writer) stays
    fresh on every call, so a released lock is seen at once; only "is the holder us" may lag by about that long."""
    key = (int(own_pid), os.path.normcase(str(path)))
    with _HOLDERS_LOCK:
        entry = _HOLDERS.get(key)
        if entry is not None:
            if time.monotonic() - entry[0] >= (OURS_TTL_SECONDS if entry[1] else HOLDER_TTL_SECONDS) and not entry[2]:
                entry[2] = True
                _DUE.append((key, path))
                if len(_DUE) == 1:
                    threading.Thread(target=_refresh_holders, name='codex-lock-holders', daemon=True).start()
            return entry[1]
    answer = _held_by_now(own_pid, path)
    with _HOLDERS_LOCK:
        if len(_HOLDERS) > 256:
            _HOLDERS.clear()
        _HOLDERS[key] = [time.monotonic(), answer, False]
    return answer


def _refresh_holders() -> None:
    time.sleep(0.5)  # a chat list asks about its chats one after another: take them together
    with _HOLDERS_LOCK:
        due = _DUE[:]
        _DUE.clear()
        ours: dict[int, list[Path]] = {}
        for key, path in due:
            if _HOLDERS.get(key, (0, False))[1]:
                ours.setdefault(key[0], []).append(path)
    try:
        # Only when every holder of all these files is still ours is that the answer for each of them.
        still = {own_pid for own_pid, paths in ours.items() if _held_by_now(own_pid, *paths)}
        for key, path in due:
            answer = key[0] in still and path in ours[key[0]] or _held_by_now(key[0], path)
            with _HOLDERS_LOCK:
                _HOLDERS[key] = [time.monotonic(), answer, False]
    finally:
        with _HOLDERS_LOCK:
            for key, _path in due:  # after a failure the last answers stay and the next poll tries again
                if key in _HOLDERS:
                    _HOLDERS[key][2] = False


def _held_by_now(own_pid: int, *paths: Path) -> bool:
    holders = lock_holders(*paths)
    if not holders:
        return sys.platform == "darwin" and _ours_on_mac(own_pid, *paths)
    try:
        from ..process_tree import parent_map, runs_under
        # One OS snapshot for every holder (process_iter(["ppid"]) took 38 s on Windows with 500 processes).
        parents = parent_map()
        return all(runs_under(pid, own_pid, parents=parents) for pid in holders)
    except Exception:  # noqa: BLE001 - a holder that cannot be traced counts as foreign
        return False


def _ours_on_mac(own_pid: int, *paths: Path) -> bool:
    """The same question on a Mac, where only our app-server and what runs under it are asked: a look at every program
    can take many seconds. Only one program at a time can have this lock, so when one of ours has it nobody else does."""
    try:
        from ..mac_open_files import locked_by
        from ..process_tree import parent_map, runs_under
        from .registry import bounded
        parents = parent_map()
        family = {own_pid, *(pid for pid in parents if runs_under(pid, own_pid, parents=parents))}
        return bounded(lambda: locked_by(family, paths), 3, "who holds this chat")  # one with a file on a slow disk can take long
    except Exception:  # noqa: BLE001 - not known who holds it: it counts as foreign
        return False


def lock_holders(*paths: Path) -> list[int]:
    """Process ids with one of ``paths`` open; empty when unknown (non-Windows or the query failed). Read-only."""
    if os.name != "nt":
        return []
    found = [_using(path) for path in paths]
    if None not in found:
        return sorted(set().union(*found))
    return _restart_manager(*paths)


def _using(path: Path) -> set[int] | None:
    """The same answer from the file system itself (FileProcessIdsUsingFileInformation), without this process; None when
    it does not say. About 0.15 s of processor time where the Restart Manager takes 1.3 s (16 Dec, 700 processes: three
    open Codex chats kept a fifth of a core busy all night)."""
    import ctypes
    from ctypes import wintypes
    kernel, system = ctypes.WinDLL("kernel32", use_last_error=True), ctypes.WinDLL("ntdll")
    kernel.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel.CreateFileW.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    system.NtQueryInformationFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG, ctypes.c_int]
    system.NtQueryInformationFile.restype = ctypes.c_long
    handle = kernel.CreateFileW(str(path), 0x80, 7, None, 3, 0x02000000, None)  # its attributes only, shared with everyone
    if handle in (None, wintypes.HANDLE(-1).value):
        return None
    try:
        rows, about = (ctypes.c_size_t * 1024)(), (ctypes.c_size_t * 2)()
        if system.NtQueryInformationFile(handle, about, rows, ctypes.sizeof(rows), 47):
            return None
        count = wintypes.ULONG.from_buffer(rows).value
        return {int(pid) for pid in rows[1:1 + count]} - {os.getpid()} if count < 1024 else None
    finally:
        kernel.CloseHandle(handle)


def _restart_manager(*paths: Path) -> list[int]:
    import ctypes
    from ctypes import wintypes

    class Unique(ctypes.Structure):
        _fields_ = [("dwProcessId", wintypes.DWORD), ("ProcessStartTime", wintypes.FILETIME)]

    class Info(ctypes.Structure):
        _fields_ = [("Process", Unique), ("strAppName", wintypes.WCHAR * 256), ("strServiceShortName", wintypes.WCHAR * 64),
                    ("ApplicationType", ctypes.c_int), ("AppStatus", wintypes.ULONG), ("TSSessionId", wintypes.DWORD),
                    ("bRestartable", wintypes.BOOL)]

    try:
        rm = ctypes.WinDLL("rstrtmgr")
        session, key = wintypes.DWORD(), ctypes.create_unicode_buffer(64)
        if rm.RmStartSession(ctypes.byref(session), 0, key):
            return []
        try:
            files = (wintypes.LPCWSTR * len(paths))(*map(str, paths))
            if rm.RmRegisterResources(session, len(paths), files, 0, None, 0, None):
                return []
            need, count, reasons = wintypes.UINT(0), wintypes.UINT(0), wintypes.DWORD()
            rm.RmGetList(session, ctypes.byref(need), ctypes.byref(count), None, ctypes.byref(reasons))
            if not need.value:
                return []
            rows = (Info * need.value)()
            count = wintypes.UINT(need.value)
            if rm.RmGetList(session, ctypes.byref(need), ctypes.byref(count), rows, ctypes.byref(reasons)):
                return []
            return [int(rows[i].Process.dwProcessId) for i in range(count.value)]
        finally:
            rm.RmEndSession(session)
    except (OSError, AttributeError):
        return []


@checked("providers.codex.lock")
def active_writer(thread_id: str, rollout_path: Any) -> bool | None:
    """True while locked, False when released, None for legacy/unreadable stores.

    Probe an existing file only; neither create/remove locks nor rely on their age.
    The OS releases the probe immediately and releases crashed writers' locks too.
    """
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    if rollout_path:
        for parent in Path(str(rollout_path)).parents:
            if parent.name in ("sessions", "archived_sessions"):
                home = parent.parent
                break
    from ..proofs_e_host import check_writer_home, writer_result
    check_writer_home(home, rollout_path)
    directory = home / "thread-writer-locks"
    if not directory.is_dir():
        return writer_result(None, "legacy")
    if not isinstance(thread_id, str) or not thread_id or any(c in thread_id for c in "/\\\x00") or thread_id in (".", ".."):
        return writer_result(None, "invalid-id")
    # Include the .lock suffix in the portable component bound. Windows may
    # report an overlong name as FileNotFoundError; that is not a missing writer.
    try:
        identity_bytes = thread_id.encode("utf-8")
    except UnicodeEncodeError:
        return writer_result(None, "invalid-id")
    if len(identity_bytes) > 250:
        return writer_result(None, "invalid-id")
    try:
        with (directory / f"{thread_id}.lock").open("rb") as file:
            if os.name == "nt":
                return _windows_locked(file)
            import fcntl
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return writer_result(True, "locked")
            fcntl.flock(file, fcntl.LOCK_UN)
            return writer_result(False, "released")
    except FileNotFoundError:
        return writer_result(False, "missing")
    except OSError as exc:
        error = getattr(exc, "winerror", None)
        return writer_result(True if error in (32, 33) else None, "os-error", error)


def _windows_locked(file: Any) -> bool | None:
    import ctypes
    import msvcrt
    from ctypes import wintypes
    from ..proofs_e_host import writer_result

    class Overlapped(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                 wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(Overlapped)]
    kernel.LockFileEx.restype = wintypes.BOOL
    kernel.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD,
                                   wintypes.DWORD, ctypes.POINTER(Overlapped)]
    kernel.UnlockFileEx.restype = wintypes.BOOL
    handle = msvcrt.get_osfhandle(file.fileno())
    overlapped = Overlapped()
    if not kernel.LockFileEx(handle, 3, 0, 1, 0, ctypes.byref(overlapped)):
        error = ctypes.get_last_error()
        return writer_result(True if error in (32, 33) else None, "os-error", error)
    kernel.UnlockFileEx(handle, 0, 1, 0, ctypes.byref(overlapped))
    return writer_result(False, "released")
