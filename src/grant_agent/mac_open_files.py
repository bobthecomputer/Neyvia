"""Which programs of this account hold which files on a Mac, asked of macOS itself (libproc).

lsof answers the same question, but it first asks every connected disk; with a network drive that sleeps, that takes
minutes, and a clean-up that has to know what is in use would never happen on that Mac.
"""
from __future__ import annotations

import ctypes
import os
import queue
import threading
import time

# sys/proc_info.h: which question, and where the answer's path and addresses lie
_USER = 4  # PROC_UID_ONLY
_FILES, _FOLDERS, _FILE_PATH, _MAPPED = 1, 9, 2, 22
_VNODE = 1
_LOCKED = 0x4000  # in fi_openflags: a lock was taken with flock() through this open file, not merely asked for
_FOLDERS_SIZE, _FILE_SIZE, _MAPPED_SIZE = 2352, 1200, 1272
_PATH = 1024


class _File(ctypes.Structure):
    _fields_ = [("number", ctypes.c_int32), ("kind", ctypes.c_uint32)]


def _text(answer, start: int) -> str:
    return os.fsdecode(answer.raw[start:start + _PATH].split(b"\0", 1)[0])


def _library():
    library = ctypes.CDLL("/usr/lib/libproc.dylib")
    library.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    library.proc_pidfdinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
    library.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
    return library


def _open_files(library, pid: int):
    """What macOS says (proc_fileinfo, then the file's identity and path) about each file the program has open. It is the
    same buffer every time: read it before asking for the next."""
    size = library.proc_pidinfo(pid, _FILES, 0, None, 0)
    if size > 0:
        files = (_File * (size // 8 + 64))()  # it may open a few more meanwhile
        size = library.proc_pidinfo(pid, _FILES, 0, files, ctypes.sizeof(files))
        answer = ctypes.create_string_buffer(_FILE_SIZE)
        for file in files[:max(0, size) // 8]:
            if file.kind == _VNODE and library.proc_pidfdinfo(pid, file.number, _FILE_PATH, answer, _FILE_SIZE) == _FILE_SIZE:
                yield answer


def locked_by(pids, paths) -> bool:
    """True when each of these files is open, with a lock taken on it, in one of these programs. A program that only looks
    at a file, or was refused its lock, does not count."""
    wanted = {(found.st_dev & 0xFFFFFFFF, found.st_ino) for found in map(os.stat, paths)}
    library = _library()
    for pid in pids:
        for answer in _open_files(library, pid):
            flags, device, inode = (int.from_bytes(answer[start:end], "little") for start, end in ((0, 4), (24, 28), (32, 40)))
            if flags & _LOCKED:
                wanted.discard((device, inode))
        if not wanted:
            return True
    return False


def _held_by(library, pid: int) -> set[str]:
    found: set[str] = set()
    folders = ctypes.create_string_buffer(_FOLDERS_SIZE)
    if library.proc_pidinfo(pid, _FOLDERS, 0, folders, _FOLDERS_SIZE) == _FOLDERS_SIZE:
        found |= {_text(folders, 152), _text(folders, 1176 + 152)}
    for answer in _open_files(library, pid):
        found.add(_text(answer, 24 + 152))
    address, region = 0, ctypes.create_string_buffer(_MAPPED_SIZE)
    while library.proc_pidinfo(pid, _MAPPED, address, region, _MAPPED_SIZE) == _MAPPED_SIZE:
        found.add(_text(region, 96 + 152))
        following = int.from_bytes(region.raw[80:88], "little") + int.from_bytes(region.raw[88:96], "little")
        if following <= address:
            break
        address = following
    return found - {""}


def open_places(seconds: float = 60) -> list[tuple[int, str]] | None:
    """(PID, path) of every open file and folder, every mapped file (the program and its libraries) and every working
    folder of this account's programs. None when it did not all come in time or macOS did not even show this program: then
    nobody knows what is in use. Several programs are asked at once, so that one with a file on a slow disk holds up no other."""
    library = _library()
    room = library.proc_listpids(_USER, os.geteuid(), None, 0) + 4096
    numbers = (ctypes.c_int * (room // 4))()
    got = library.proc_listpids(_USER, os.geteuid(), numbers, room)
    asked: queue.SimpleQueue = queue.SimpleQueue()
    pids = {number for number in numbers[:max(0, got) // 4] if number > 0}
    if os.getpid() not in pids:
        return None
    for pid in pids:
        asked.put(pid)
    answers: queue.SimpleQueue = queue.SimpleQueue()

    def ask() -> None:
        while True:
            try:
                pid = asked.get_nowait()
            except queue.Empty:
                return
            try:
                answers.put((pid, _held_by(library, pid)))
            except Exception as error:  # noqa: BLE001 - told to the one who waits, below
                answers.put((pid, error))

    for _ in range(8):  # daemons: a disk that never answers keeps nobody from closing Neyvia
        threading.Thread(target=ask, name="open-files", daemon=True).start()
    until, places = time.monotonic() + seconds, []
    for _ in pids:
        try:
            pid, held = answers.get(timeout=max(0.01, until - time.monotonic()))
        except queue.Empty:
            return None
        if isinstance(held, Exception):
            return None
        places += [(pid, path) for path in held]
    return places
