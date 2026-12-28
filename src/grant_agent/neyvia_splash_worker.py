"""DFlash-2 worker under the same Mac Q6 lease, model and SDK transport."""

from __future__ import annotations

import ctypes
import os
from pathlib import Path
import signal
import stat
import subprocess
import tempfile
import time

from . import neyvia_metal as metal
from . import neyvia_dflash as kit

_UNCONFIRMED = "Splash could not confirm engine activity. Leave running requests alone and refresh Local models."
_RECOVERING = "The Splash engine is unavailable or recovering. Existing requests will not be restarted."


class _UsageV0(ctypes.Structure):
    """macOS sys/resource.h, rusage_info_v0, stable across newer flavors."""

    _fields_ = [("uuid", ctypes.c_uint8 * 16)] + [
        (name, ctypes.c_uint64) for name in (
            "user_time", "system_time", "pkg_idle_wkups", "interrupt_wkups", "pageins",
            "wired_size", "resident_size", "phys_footprint", "proc_start_abstime", "proc_exit_abstime"
        )
    ]


def _mac_memory(pid):
    # The Metal buffers here are charged to the physical footprint. RSS
    # alone can be ten times smaller. On failure omit the UI measurement.
    try:
        read = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pid_rusage
        read.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.POINTER(_UsageV0)]
        read.restype = ctypes.c_int
        usage = _UsageV0()
        if read(pid, 0, ctypes.byref(usage)) == 0 and not usage.proc_exit_abstime:
            return usage.resident_size or None, usage.phys_footprint or None
    except (AttributeError, OSError):
        pass
    return None, None


def _models_ok(payload, visual):
    rows = payload.get("data") if isinstance(payload, dict) else None
    return (isinstance(rows, list) and len(rows) == 2 and all(isinstance(row, dict) for row in rows)
            and [r.get("id") for r in rows] == [metal.MODEL, kit.TARGET]
            and rows[1].get("root") == metal.MODEL
            and all(r.get("owned_by") == "splash" and r.get("context_length") == metal.WINDOW
                    and r.get("vision") is visual for r in rows))


def _status(data, path, visual, group):
    """Classify a single verified observation. Only a fresh, empty snapshot establishes idleness."""
    try:
        instance, transport, weights = data["instance"], data["transport"], data["weights"]
        pid = instance["pid"]
        if (type(pid) is not int or pid <= 1 or pid == group or os.getpgid(pid) != group
                or instance["host"] not in ("unix:" + path, "unix:" + os.path.realpath(path))
                or instance["port"] is not None
                or instance["model"] != kit.TARGET or data["vision"] is not visual
                or data["capabilities"]["max_context_tokens"] != metal.WINDOW):
            raise RuntimeError("The Splash endpoint does not match the private Q6 worker.")
        if (transport["ready"] is not True or transport["recovering"] is not False
                or transport["stopped"] is not False or data["ready"] is not True):
            raise RuntimeError(_RECOVERING)
        live = [transport["pending"], data["frontend"]["active"], data["frontend"]["waiting"],
                data["http"]["requests"]["active"], data["http"]["token_counts"]["active"]]
        admission, requests, scheduler = data["admission"], data["requests"], data["scheduler"]
        scheduled = [scheduler["queued"], *(admission[key] for key in
                     ("waiting", "waiting_concurrency", "waiting_memory", "suspended",
                      "held_behind_refusal", "restoring"))]
        scheduled.extend(scheduler[key] for key in
                         ("waiting_resources", "waiting_prefix", "waiting_mask", "prefilling", "decoding")
                         if key in scheduler)
        settled = [requests[key] for key in ("completed", "cancelled", "failed")]
        if "timed_out" in requests:
            settled.append(requests["timed_out"])
        submitted = requests["submitted"]
        age = transport["status_age_ms"]
        if (any(type(n) is not int or n < 0 for n in live + scheduled + settled + [submitted])
                or type(age) not in (int, float) or age < 0
                or any(type(x) is not bool for x in
                       (admission["draining"], transport["status_stale"], weights["released"], weights["restoring"]))):
            raise RuntimeError(_UNCONFIRMED)
        if admission["draining"]:
            raise RuntimeError(_RECOVERING)
        if transport["status_stale"] or age != 0:
            # /status can return a cached native snapshot under load. Its live
            # frontend counters still identify work, never an idle engine.
            if any(live):
                return "busy"
            raise RuntimeError(_UNCONFIRMED)
        if weights["restoring"] or admission["restoring"]:
            return "loading"
        if any(live) or any(scheduled) or submitted > sum(settled):
            return "busy"
        return "sleeping" if weights["released"] else "loaded"
    except (KeyError, TypeError, OSError, OverflowError) as exc:
        raise RuntimeError(_UNCONFIRMED) from exc


class SplashWorker(metal.MetalWorker):
    decoder = "dflash2"

    def _checked_socket(self):
        path = Path(self.socket)
        try:
            parent, sock = path.parent.lstat(), path.lstat()
            if (path.parent.parent == Path("/tmp") and path.parent.name.startswith("neyvia-q6-")
                    and path.name == "inference.sock" and parent.st_uid == os.getuid()
                    and parent.st_mode & 0o077 == 0 and stat.S_ISDIR(parent.st_mode)
                    and sock.st_uid == os.getuid() and stat.S_ISSOCK(sock.st_mode)):
                return str(path)
        except OSError:
            pass
        raise RuntimeError("The private Splash socket is unavailable.")

    def _snapshot(self):
        process = self.process
        path = self._checked_socket()
        if process is None or process.poll() is not None:
            raise RuntimeError(_RECOVERING)
        state = _status(metal._get(path, "/status", .6), path, self.visual, process.pid)
        if process is not self.process or process.poll() is not None:
            raise RuntimeError(_RECOVERING)
        return state

    def _engine_memory(self):
        # The launcher is a separate process. Only report an identifiable engine.
        proc = self.process
        if not proc or proc.poll() is not None:
            return None, None
        try:
            import psutil
        except ImportError:
            return None, None
        try:
            binary = kit.settings()[0] / kit.PACKAGE / "engine" / ("splash-compact" if self.compact else "splash")
            engines = [child for child in psutil.Process(proc.pid).children(recursive=True)
                       if Path(child.exe()) == binary and os.getpgid(child.pid) == proc.pid]
            if len(engines) == 1:
                child = engines[0]
                memory = _mac_memory(child.pid)
                if child.is_running() and proc is self.process and proc.poll() is None:
                    return memory
        except (OSError, RuntimeError, psutil.Error):
            pass
        return None, None

    def info(self):
        issue = metal.check_files()
        detail = self.failure
        if issue:
            state = "unavailable"
        elif self.loading:
            state = "loading"
        elif self.running():
            try:
                state = self._snapshot()
                if self._faulted():
                    state, detail = "error", _RECOVERING
            except RuntimeError as exc:
                state, detail = "error", str(exc)
        elif self.process is not None:
            state, detail = "error", "The Splash worker exited. Release it and check the model files."
        else:
            state = "error" if detail else "ready"
        visual = not issue and (self.visual if self.running() else kit.settings()[2])
        loaded = state in ("loaded", "busy")
        resident, footprint = self._engine_memory() if loaded else (None, None)
        return {"model": metal.MODEL, "name": metal.TITLE, "state": state,
                "available": not issue, "issue": issue or detail, "context": metal.WINDOW,
                "slots": metal.SLOTS, "poolTokens": None, "idleSeconds": kit.IDLE,
                "residentBytes": resident, "footprintBytes": footprint, "loaded": loaded,
                "images": visual, "imageIssue": "" if visual else issue or "The local image encoder is unavailable.",
                "bytes": sum(n for n, _ in metal.PARTS) + (metal.images.SIZE if visual else 0),
                "decoder": "dflash2"}

    def _wait_ready(self):
        deadline = time.monotonic() + 180
        while time.monotonic() < deadline:
            if not self.running():
                raise RuntimeError("DFlash-2 stopped during startup. Verify the files and check available memory, or choose Standard Q6.")
            try:
                path = self._checked_socket()
            except RuntimeError:
                path = ""
            if path and metal._get(path, "/health", 1.0) == {"status": "ok"}:
                models = metal._get(path, "/v1/models", 1.0)
                if models is not None:
                    if not _models_ok(models, self.visual):
                        raise RuntimeError("Splash did not advertise the required Q6 alias, context and image profile.")
                    try:
                        if self._snapshot() == "loaded":
                            return
                    except RuntimeError:
                        pass  # The native engine may still be warming.
            time.sleep(.25)
        raise RuntimeError("Splash did not confirm a ready, resident Q6 engine within three minutes.")

    def ensure(self, progress=None):
        with self.lock:
            issue = metal.check_files()
            if issue:
                raise RuntimeError(issue)
            if self.running():
                if self._faulted():
                    raise RuntimeError(_RECOVERING)
                self._snapshot()
                self.last_dispatch = time.monotonic()
                return self.socket
            self.close()
            self.loading, self.failure = True, ""
            try:
                if progress:
                    progress("Preparing Compact Q6 in memory…" if self.compact else
                             "Loading Q6 for parallel drafts…" if self.wide else "Loading Qwen4 35B Q6 with DFlash-2…")
                self._claim()
                self.folder = tempfile.TemporaryDirectory(prefix="neyvia-q6-", dir="/tmp")
                self.socket = str(Path(self.folder.name) / "inference.sock")
                self.visual = kit.settings()[2]
                self.process = kit.start(self.socket, metal.MODEL, metal.images.NAME, self._lease,
                                         profile="compact" if self.compact else "wide" if self.wide else "default")
                self._wait_ready()
                self.last_dispatch = time.monotonic()
                return self.socket
            except BaseException as exc:
                self.failure = str(exc) if isinstance(exc, RuntimeError) else "The local DFlash-2 worker could not start."
                self.close()
                raise
            finally:
                self.loading = False

    def load(self):
        # Splash has no model-only wake RPC. An ordinary turn restores released
        # weights automatically. For explicit load, reopen an idle sleeper.
        with self.lock:
            if self.running() and self._snapshot() == "sleeping":
                self._unload_idle(self.last_dispatch)
            self.ensure()

    def idle_socket(self):
        if self.loading or not self.running() or self._faulted():
            return ""
        try:
            path = self.socket
            return path if self._snapshot() == "loaded" and self.socket == path else ""
        except RuntimeError:
            return ""

    def _unload_idle(self, dispatched):
        if not self.lock.acquire(blocking=False):
            raise RuntimeError("The Splash worker is starting. Wait for it to finish loading.")
        try:
            if self.running() and (self.last_dispatch != dispatched or self._chat_in_use()
                                   or self._snapshot() not in ("loaded", "sleeping")):
                raise RuntimeError("Q6 is in use. Wait for the chat to finish before unloading.")
            self.close()
            self.failure = ""
        finally:
            self.lock.release()

    def close(self):
        with self.lock:
            if self.running():
                process = self.process
                process.terminate()
                try:
                    process.wait(timeout=kit.SHUTDOWN + 10)
                except subprocess.TimeoutExpired:
                    if process.poll() is None and os.getpgid(process.pid) == process.pid:
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
            super().close()  # The parent releases its lock and private directory last.
