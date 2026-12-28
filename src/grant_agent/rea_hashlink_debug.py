"""Opt-in crash evidence for one HashLink process created on its owned desktop.

This module never attaches to a PID. The dedicated creator thread also owns the
Win32 debug loop. It leaves exceptions to the target, apart from loader startup
breakpoints, and writes only below the fresh observer run directory.
"""
from __future__ import annotations

import ctypes as C
from ctypes import wintypes as W
import hashlib
import json
import os
from pathlib import Path
import queue
import threading
import time

DEBUG_ONLY_THIS_PROCESS = 0x00000002
DBG_CONTINUE = 0x00010002
DBG_EXCEPTION_NOT_HANDLED = 0x80010001
_DUMP_LOCK = threading.Lock()


class EXCEPTION_RECORD(C.Structure):
    pass


EXCEPTION_RECORD._fields_ = [
    ("ExceptionCode", W.DWORD), ("ExceptionFlags", W.DWORD),
    ("ExceptionRecord", C.POINTER(EXCEPTION_RECORD)), ("ExceptionAddress", C.c_void_p),
    ("NumberParameters", W.DWORD), ("ExceptionInformation", C.c_size_t * 15),
]


class EXCEPTION_DEBUG_INFO(C.Structure):
    _fields_ = [("ExceptionRecord", EXCEPTION_RECORD), ("dwFirstChance", W.DWORD)]


class CREATE_PROCESS_DEBUG_INFO(C.Structure):
    _fields_ = [("hFile", W.HANDLE), ("hProcess", W.HANDLE), ("hThread", W.HANDLE),
                ("lpBaseOfImage", C.c_void_p), ("dwDebugInfoFileOffset", W.DWORD),
                ("nDebugInfoSize", W.DWORD), ("lpThreadLocalBase", C.c_void_p),
                ("lpStartAddress", C.c_void_p), ("lpImageName", C.c_void_p),
                ("fUnicode", W.WORD)]


class CREATE_THREAD_DEBUG_INFO(C.Structure):
    _fields_ = [("hThread", W.HANDLE), ("lpThreadLocalBase", C.c_void_p),
                ("lpStartAddress", C.c_void_p)]


class LOAD_DLL_DEBUG_INFO(C.Structure):
    _fields_ = [("hFile", W.HANDLE), ("lpBaseOfDll", C.c_void_p),
                ("dwDebugInfoFileOffset", W.DWORD), ("nDebugInfoSize", W.DWORD),
                ("lpImageName", C.c_void_p), ("fUnicode", W.WORD)]


class OUTPUT_DEBUG_STRING_INFO(C.Structure):
    _fields_ = [("lpDebugStringData", C.c_void_p), ("fUnicode", W.WORD),
                ("nDebugStringLength", W.WORD)]


class DEBUG_UNION(C.Union):
    _fields_ = [("Exception", EXCEPTION_DEBUG_INFO),
                ("CreateProcessInfo", CREATE_PROCESS_DEBUG_INFO),
                ("CreateThread", CREATE_THREAD_DEBUG_INFO),
                ("LoadDll", LOAD_DLL_DEBUG_INFO), ("UnloadDll", C.c_void_p),
                ("DebugString", OUTPUT_DEBUG_STRING_INFO),
                ("ExitCode", W.DWORD), ("RipInfo", W.DWORD * 2)]


class DEBUG_EVENT(C.Structure):
    _fields_ = [("dwDebugEventCode", W.DWORD), ("dwProcessId", W.DWORD),
                ("dwThreadId", W.DWORD), ("u", DEBUG_UNION)]


class FLOATING_SAVE_AREA(C.Structure):
    _fields_ = [(name, W.DWORD) for name in
                ("ControlWord", "StatusWord", "TagWord", "ErrorOffset",
                 "ErrorSelector", "DataOffset", "DataSelector")]
    _fields_ += [("RegisterArea", W.BYTE * 80), ("Cr0NpxState", W.DWORD)]


class WOW64_CONTEXT(C.Structure):
    _fields_ = [(name, W.DWORD) for name in
                ("ContextFlags", "Dr0", "Dr1", "Dr2", "Dr3", "Dr6", "Dr7")]
    _fields_ += [("FloatSave", FLOATING_SAVE_AREA)]
    _fields_ += [(name, W.DWORD) for name in
                ("SegGs", "SegFs", "SegEs", "SegDs", "Edi", "Esi", "Ebx", "Edx",
                 "Ecx", "Eax", "Ebp", "Eip", "SegCs", "EFlags", "Esp", "SegSs")]
    _fields_ += [("ExtendedRegisters", W.BYTE * 512)]


def layout_contract():
    """Check actual debugger ABI without starting or attaching any process."""
    bits = C.sizeof(C.c_void_p) * 8
    observed = {"hostBits": bits, "exceptionRecord": C.sizeof(EXCEPTION_RECORD),
                "debugEvent": C.sizeof(DEBUG_EVENT), "eventUnionOffset": DEBUG_EVENT.u.offset,
                "wow64Context": C.sizeof(WOW64_CONTEXT), "wow64EipOffset": WOW64_CONTEXT.Eip.offset}
    expected = {64: (152, 176, 16), 32: (80, 96, 12)}[bits]
    if tuple(observed[k] for k in ("exceptionRecord", "debugEvent", "eventUnionOffset")) != expected:
        raise RuntimeError("Win32 debugger ABI layout mismatch: " + str(observed))
    if observed["wow64Context"] != 716 or observed["wow64EipOffset"] != 184:
        raise RuntimeError("WOW64 context layout mismatch: " + str(observed))
    return observed


def validate_debug(value):
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) - {"enabled", "minidump", "maxEvents", "memoryBytes"}:
        raise ValueError("debug requires enabled/minidump/maxEvents/memoryBytes only")
    if value.get("enabled") is not True:
        raise ValueError("Omit debug to disable; opt in with debug.enabled=true")
    result = {"enabled": True, "minidump": value.get("minidump", True),
              "maxEvents": value.get("maxEvents", 4096), "memoryBytes": value.get("memoryBytes", 256)}
    if not isinstance(result["minidump"], bool):
        raise ValueError("debug.minidump must be boolean")
    for name, low, high in (("maxEvents", 32, 20000), ("memoryBytes", 64, 4096)):
        if type(result[name]) is not int or not low <= result[name] <= high:
            raise ValueError("debug." + name + " outside bounded range")
    layout_contract()
    return result


class OwnedCrashTrace:
    def __init__(self, directory, config):
        if os.name != "nt":
            raise RuntimeError("Owned Win32 crash tracing requires Windows")
        self.config = validate_debug(config)
        self.directory = Path(directory).resolve() / "debug"
        self.directory.mkdir()
        self.path = self.directory / "events.jsonl"
        self.stream = self.path.open("x", encoding="utf-8", buffering=1)
        self.ready = queue.Queue(maxsize=1)
        self.stop_event = threading.Event()
        self.process = self.thread = None
        self.modules = {}
        self.process_handle = None
        self.count = 0
        self.overflow = False
        self.error = None
        self.creator_thread = None
        self._configure()

    def _configure(self):
        self.k = C.WinDLL("kernel32", use_last_error=True)
        declarations = {
            "WaitForDebugEventEx": ([C.POINTER(DEBUG_EVENT), W.DWORD], W.BOOL),
            "ContinueDebugEvent": ([W.DWORD, W.DWORD, W.DWORD], W.BOOL),
            "DebugSetProcessKillOnExit": ([W.BOOL], W.BOOL),
            "ReadProcessMemory": ([W.HANDLE, C.c_void_p, C.c_void_p, C.c_size_t, C.POINTER(C.c_size_t)], W.BOOL),
            "GetFinalPathNameByHandleW": ([W.HANDLE, W.LPWSTR, W.DWORD, W.DWORD], W.DWORD),
            "OpenThread": ([W.DWORD, W.BOOL, W.DWORD], W.HANDLE),
            "CloseHandle": ([W.HANDLE], W.BOOL),
        }
        for name, (args, result) in declarations.items():
            function = getattr(self.k, name)
            function.argtypes, function.restype = args, result
        name = "Wow64GetThreadContext" if C.sizeof(C.c_void_p) == 8 else "GetThreadContext"
        self.get_context = getattr(self.k, name)
        self.get_context.argtypes = [W.HANDLE, C.POINTER(WOW64_CONTEXT)]
        self.get_context.restype = W.BOOL

    def _write(self, value, *, critical=False):
        if self.count >= self.config["maxEvents"] and not critical:
            self.overflow = True
            return
        self.count += 1
        value.update(index=self.count, unixTime=time.time())
        self.stream.write(json.dumps(value, ensure_ascii=False, allow_nan=False) + "\n")
        self.stream.flush()

    def _read(self, address, length):
        if not address or not self.process_handle:
            return b""
        buffer = C.create_string_buffer(length)
        got = C.c_size_t()
        ok = self.k.ReadProcessMemory(self.process_handle, int(address), buffer, length, C.byref(got))
        return buffer.raw[:got.value] if ok or got.value else b""

    def _file_path(self, handle):
        if not handle:
            return None
        buffer = C.create_unicode_buffer(32768)
        got = self.k.GetFinalPathNameByHandleW(handle, buffer, len(buffer), 0)
        return buffer.value if 0 < got < len(buffer) else None

    def _module(self, base, handle):
        try:
            path = self._file_path(handle)
            header = self._read(base, 64)
            size = None
            if header[:2] == b"MZ" and len(header) == 64:
                pe = int.from_bytes(header[60:64], "little")
                if 64 <= pe <= 1048576:
                    optional = self._read(base + pe, 84)
                    if optional[:4] == b"PE\0\0" and len(optional) == 84:
                        size = int.from_bytes(optional[80:84], "little")
            result = {"base": hex(base), "path": path, "imageSize": size}
            self.modules[base] = result
            return result
        finally:
            if handle:
                self.k.CloseHandle(handle)

    def _location(self, address):
        for base in sorted(self.modules, reverse=True):
            module = self.modules[base]
            if base <= address and module["imageSize"] and address < base + module["imageSize"]:
                return {"module": module["path"], "base": hex(base), "rva": hex(address - base)}
        return None

    def _registers(self, tid):
        handle = self.k.OpenThread(0x0008 | 0x0040, False, tid)
        if not handle:
            return {"error": "OpenThread", "winerror": C.get_last_error()}
        try:
            context = WOW64_CONTEXT()
            context.ContextFlags = 0x00010003
            if not self.get_context(handle, C.byref(context)):
                return {"error": "x86 context unavailable", "winerror": C.get_last_error()}
            return {name.lower(): hex(getattr(context, name)) for name in
                    ("Eax", "Ebx", "Ecx", "Edx", "Esi", "Edi", "Ebp", "Esp", "Eip", "EFlags")}
        finally:
            self.k.CloseHandle(handle)

    def _dump(self, pid):
        import msvcrt
        path = self.directory / (str(self.count + 1) + "-second-chance.dmp")
        library = C.WinDLL("dbghelp", use_last_error=True)
        function = library.MiniDumpWriteDump
        function.argtypes = [W.HANDLE, W.DWORD, W.HANDLE, W.DWORD, C.c_void_p, C.c_void_p, C.c_void_p]
        function.restype = W.BOOL
        with _DUMP_LOCK, path.open("xb") as stream:
            ok = function(self.process_handle, pid, msvcrt.get_osfhandle(stream.fileno()), 0x00001000,
                          None, None, None)
            error = C.get_last_error() if not ok else None
        return {"path": str(path), "ok": bool(ok), "winerror": error,
                "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                "kind": "MiniDumpNormal|MiniDumpWithThreadInfo", "exceptionStreamIncluded": False,
                "exceptionEvidence": "second-chance event and x86 registers in events.jsonl"}

    def launch(self, create_owned_process):
        """Callback must be the existing exact pinned private-desktop launcher."""
        if self.thread:
            raise ValueError("Crash trace admits exactly one owned creation")
        self.thread = threading.Thread(target=self._run, args=(create_owned_process,), daemon=True,
                                       name="hashlink-owned-debug")
        self.thread.start()
        try:
            result = self.ready.get(timeout=60)
        except queue.Empty:
            self.stop_event.set()
            raise RuntimeError("Owned debug creation timed out")
        if isinstance(result, BaseException):
            raise result
        return result

    def _run(self, create_owned_process):
        self.creator_thread = threading.get_native_id()
        queued = False
        try:
            self.process = create_owned_process()
            if not self.k.DebugSetProcessKillOnExit(True):
                raise C.WinError(C.get_last_error())
            self._write({"event": "owned-launch", "pid": self.process.pid,
                         "creatorThreadId": self.creator_thread, "debugFlags": DEBUG_ONLY_THIS_PROCESS,
                         "scope": "one process created by the pinned private-desktop launcher"}, critical=True)
            self.ready.put(self.process)
            queued = True
            initial_breakpoints = set()
            while not self.stop_event.is_set():
                if self.count >= self.config["maxEvents"]:
                    self.overflow = True
                    raise RuntimeError("Owned debug event budget exhausted")
                event = DEBUG_EVENT()
                if not self.k.WaitForDebugEventEx(C.byref(event), 100):
                    error = C.get_last_error()
                    if error in (0, 121, 258):
                        continue
                    raise C.WinError(error)
                status = DBG_CONTINUE
                exit_event = False
                row = {"pid": int(event.dwProcessId), "threadId": int(event.dwThreadId),
                       "eventCode": int(event.dwDebugEventCode)}
                try:
                    if event.dwProcessId != self.process.pid:
                        raise RuntimeError("Debug event is not from the one owned process")
                    code = event.dwDebugEventCode
                    if code == 3:
                        value = event.u.CreateProcessInfo
                        self.process_handle = value.hProcess
                        row.update(event="create-process", module=self._module(int(value.lpBaseOfImage or 0), value.hFile))
                    elif code == 6:
                        value = event.u.LoadDll
                        row.update(event="load-dll", module=self._module(int(value.lpBaseOfDll or 0), value.hFile))
                    elif code == 7:
                        base = int(event.u.UnloadDll or 0)
                        row.update(event="unload-dll", base=hex(base), module=self.modules.pop(base, None))
                    elif code == 1:
                        value = event.u.Exception
                        record = value.ExceptionRecord
                        address, exception = int(record.ExceptionAddress or 0), int(record.ExceptionCode)
                        first = bool(value.dwFirstChance)
                        row.update(event="exception", code=hex(exception), flags=hex(record.ExceptionFlags),
                                   address=hex(address), location=self._location(address), firstChance=first,
                                   parameters=[hex(x) for x in record.ExceptionInformation[:min(record.NumberParameters, 15)]])
                        status = DBG_EXCEPTION_NOT_HANDLED
                        if first and exception in (0x80000003, 0x4000001F) and exception not in initial_breakpoints:
                            initial_breakpoints.add(exception)
                            status = DBG_CONTINUE
                            row["loaderBreakpointHandled"] = True
                        else:
                            row["registersX86"] = self._registers(event.dwThreadId)
                            origin = max(0, address - 32)
                            row["faultWindow"] = {"address": hex(origin),
                                                  "hex": self._read(origin, self.config["memoryBytes"]).hex()}
                            esp = row["registersX86"].get("esp")
                            if esp:
                                row["stackWindow"] = {"address": esp,
                                    "hex": self._read(int(esp, 16), self.config["memoryBytes"]).hex()}
                        if not first and self.config["minidump"]:
                            try:
                                row["minidump"] = self._dump(event.dwProcessId)
                            except Exception as error:
                                row["minidump"] = {"ok": False, "error": type(error).__name__ + ": " + str(error)}
                    elif code == 8:
                        value = event.u.DebugString
                        raw = self._read(int(value.lpDebugStringData or 0), min(int(value.nDebugStringLength) * (2 if value.fUnicode else 1), 16384))
                        row.update(event="debug-string", text=raw.decode("utf-16-le" if value.fUnicode else "mbcs", "replace").rstrip("\0"))
                    elif code == 5:
                        exit_event = True
                        row.update(event="exit-process", exitCode=int(event.u.ExitCode))
                    elif code == 4:
                        row.update(event="exit-thread", exitCode=int(event.u.ExitCode))
                    elif code == 2:
                        row.update(event="create-thread", startAddress=hex(int(event.u.CreateThread.lpStartAddress or 0)))
                    else:
                        row.update(event="other")
                    self._write(row, critical=code in (1, 3, 5))
                finally:
                    if not self.k.ContinueDebugEvent(event.dwProcessId, event.dwThreadId, status):
                        raise C.WinError(C.get_last_error())
                if exit_event:
                    break
        except BaseException as error:
            self.error = type(error).__name__ + ": " + str(error)
            try:
                self._write({"event": "debug-loop-failure", "error": self.error}, critical=True)
            finally:
                if not queued:
                    self.ready.put(error)
        finally:
            if self.process:
                try:
                    if self.process.poll() is None:
                        self.process.terminate()
                except (OSError, RuntimeError):
                    pass
            self._write({"event": "debug-loop-finished", "truncated": self.overflow,
                         "error": self.error}, critical=True)
            self.stream.close()

    def snapshot(self):
        return {"events": str(self.path), "directory": str(self.directory), "count": self.count,
                "creatorThreadId": self.creator_thread, "alive": bool(self.thread and self.thread.is_alive()),
                "error": self.error, "truncated": self.overflow, "attachedToExistingProcess": False}

    def close(self):
        # Caller closes its owned job first, while this thread keeps pumping exit
        # events; only then request this debugger thread to finish.
        if self.thread:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                self.stop_event.set()
                self.thread.join(timeout=2)
        else:
            self.stream.close()
        return self.snapshot()
