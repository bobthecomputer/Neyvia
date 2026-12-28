"""The Neyvia backend owns the LAYA service: start it hidden, watch it, restart it, stop it with the backend.

LAYA is the small local model layer that answers routine decisions so the big model does not. Nothing
here needs an environment variable: the service address is the loopback port from configuration, and
`laya_service.endpoint()` asks this module before it looks at ``NEYVIA_LAYA_URL`` (which stays as an
explicit override for an external service).

Where things live:
  tools/laya/laya_system1/    the service, the small CPU model's code and the reversible memory
  tools/laya/laya/            Convai Innovations' LAYA package, used only by the larger transformer (Apache-2.0)
  tools/laya/question_sets/   Neyvia's question sets (browser state, taste triage, request routing)
  the small model             a 17 MB folder of data, found by ``laya_models.small_model``; never downloaded here
  the larger transformer      optional: "architecture": "transformer" with "model" and "python" in the configuration
  <workspace>/.neyvia/laya/   what was taught, and the log
  ~/.neyvia/laya/services/    one file for each workspace: how to reach its running service, and the key to teach it

When the service cannot start (no Python runtime, no weights, port taken by something else, local-only mode
forbids child processes, repeated crashes) the state says why and every caller keeps using its checked
big-model route.
"""
from __future__ import annotations

import atexit
import hashlib
import http.client
import json
import logging
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

# Loopback LAYA calls never go through a system proxy: Windows proxy auto-detection made every
# 127.0.0.1 request take ~1.8 s (15 Oct), which the .25 s hot-path health check read as 'unavailable'.
_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))
from pathlib import Path

from .laya_app_service import IN_USE, build, hold

REPO = Path(__file__).resolve().parents[2]
DEFAULTS = {
    "enabled": True,
    "port": 48841,
    "device": "cpu",
    "architecture": "fast-cpu",   # or "transformer": the larger model too, for questions outside the browser
    "project": "",                # folder of the small model; empty means the usual places (laya_models.places)
    "cpuCandidate": "",           # which model inside that folder; empty means its own
    "python": "",                 # another Python for the service; empty means the one running Neyvia
    "model": "",                  # folder of the larger transformer
    "memoryCapacity": 4096,
    "startTimeoutSeconds": 150,
    "cpuThreads": 4,
    "maxRestarts": 5,
    "restartWindowSeconds": 600,
}
CHOICES = {"device": (r"cpu|mps|cuda(:\d\d?)?", "cpu, mps, cuda or cuda:<number>"),
           "architecture": (r"fast-cpu|transformer", "fast-cpu or transformer")}  # a wrong word would stop the service
PORTS = 8  # a taken port moves LAYA to the next one, up to this many
LOG_BYTES = 8 * 1024 * 1024
_LOG_LOCK = threading.Lock()


def _capture_log(stream, path, limit=LOG_BYTES, tail=None):
    """Keep the newest two files even while one child stays alive for days, and the last words in ``tail``."""
    failed = False
    with stream:
        while chunk := stream.read1(min(65536, limit)):
            if tail is not None:
                tail[:] = (tail + chunk)[-2000:]
            try:
                with _LOG_LOCK:
                    if path.exists() and path.stat().st_size + len(chunk) > limit:
                        path.replace(path.with_suffix(".log.1"))
                    with path.open("ab") as out:
                        out.write(chunk)
                failed = False
            except OSError:
                # A full or unavailable disk must not leave the child blocked on a full pipe.
                if not failed:
                    logging.getLogger(__name__).exception("Could not write the LAYA service log")
                failed = True


RESERVED = {47881}
LOOK_AGAIN = 10  # seconds between two looks for a model that was not there
FROZEN = 10  # missed health answers in a row (50 s) after which a silent service is replaced; it answers during decisions
_LOCK = threading.RLock()       # which host is the current one
_CHANGING = threading.RLock()   # one start, restart or refresh at a time: two at once left a service without an owner
_HOST = None
# Set by the web backend once it accepts connections. LAYA's instant encoders are loaded only after
# that, and only after a separate low-priority process has primed their files and DLLs, so loading
# them never stands in the way of sign-in or any other request (loading native libraries in this
# process holds the Windows loader lock that every new request thread needs).
_SERVING = threading.Event()


def mark_serving():
    _SERVING.set()


def instant_ready() -> bool:
    """True when instant decisions may run now; False while the encoders are still warming up.
    Without a host (tests, command-line tools) nothing is being warmed, so nothing waits."""
    host = _HOST
    if host is None or not host.config.get("enabled", True):
        return True
    return host.encoders.get("state") in {"ready", "partial", "idle"}


WARMING_UP = "LAYA is warming up"


def _expand(value) -> Path:
    return Path(os.path.expandvars(os.path.expanduser(str(value))))


def load_config(root=None) -> dict:
    """Repository defaults, then config/laya.json, then <root>/.neyvia/laya/config.json. That last one can lie in a
    project somebody downloaded: there it may switch LAYA off, but not name a program, a model or an address."""
    from .native_access import is_own_folder
    config = dict(DEFAULTS)
    from .addon_runtime import active
    try:
        installed = active("laya-weights")
        if installed:
            target = Path(installed["target"])
            config.update(model=str(target / "model"), project=str(target / "cpu"), port=48851)
    except (OSError, ValueError, KeyError, TypeError):
        pass  # a damaged record of the add-on; the small model is looked for everywhere else
    notices = []  # shown with the status: a setting that is ignored in silence looks like one that was followed
    for path in (REPO / "config" / "laya.json", Path(root) / ".neyvia" / "laya" / "config.json" if root else None):
        if path:
            try:
                value = json.loads(path.read_text(encoding="utf-8-sig"))
                if not isinstance(value, dict):
                    raise ValueError("expected one JSON object")
            except FileNotFoundError:
                continue
            except (OSError, ValueError) as exc:
                notices.append(f"LAYA's settings file {path} could not be read and is ignored: {exc}")
                continue
            foreign = path.parent.name == "laya" and not is_own_folder(root)
            for key, item in value.items():
                if foreign and (key == "port" or isinstance(DEFAULTS.get(key), str)):
                    notices.append(f"LAYA ignores {key} in {path}: only the settings in Neyvia's own folder may choose that")
                    continue
                if key not in DEFAULTS:
                    notices.append(f"LAYA does not know the setting {str(key)[:60]!r} in {path}")
                    continue
                if key in CHOICES and not re.fullmatch(CHOICES[key][0], str(item)):
                    notices.append(f"LAYA ignores {key} = {item!r} in {path}; it knows {CHOICES[key][1]}")
                    continue
                # A value of the wrong kind is ignored: it must not stop the backend from starting.
                if type(item) is type(DEFAULTS[key]) and (not isinstance(item, int) or isinstance(item, bool) or item > 0):
                    config[key] = item
                    if key == "enabled":
                        config["_enabledBy"] = str(path)
                else:
                    notices.append(f"LAYA ignores {key} = {item!r} in {path}")
    for notice in notices:
        logging.getLogger(__name__).warning("%s", notice)
    return {**config, "_notices": notices} if notices else config


def _asked(port: int, timeout: float):
    """(what a service on this port says about itself, or None; the nonce it was asked with)."""
    nonce = secrets.token_hex(16)
    try:
        with _LOOPBACK.open(f"http://127.0.0.1:{port}/v1/health?nonce={nonce}", timeout=timeout) as response:
            value = json.load(response)
        return value if value.get("status") == "ready" else None, nonce
    except (OSError, http.client.HTTPException, ValueError, AttributeError):  # also a program that does not speak HTTP
        return None, nonce


def _proves(health, nonce, token) -> bool:
    from .laya_models import system1
    return secrets.compare_digest(str(health.get("proof", "")).encode("utf-8", "replace"), system1("service").proof(token, nonce).encode())


def _health(port: int, timeout: float = 2.0, token: str = ""):
    """The service's health, or None. With a token, only a service that proves it was started with that token counts:
    another program on this port must not be asked to decide anything."""
    health, nonce = _asked(port, timeout)
    return health if health and (not token or _proves(health, nonce, token)) else None


def _service_file(root) -> Path:
    """Where a workspace's service is noted. Never in the workspace: on Windows a file there has the folder's own
    permissions, which often let every user of the computer read the key."""
    name = os.path.normcase(str(Path(root).resolve())).encode("utf-8", "surrogatepass")
    return Path.home() / ".neyvia" / "laya" / "services" / (hashlib.sha256(name).hexdigest()[:32] + ".json")


def _single_file(root) -> Path:
    """Where Neyvia noted it before (one file, in the workspace and in the home folder). Stand-ins still use it."""
    return Path(root).resolve() / ".neyvia" / "laya" / "service.json"


def _noted(path) -> dict:
    """Port and token in such a file, or {}. It says where to look; only a proof says that LAYA is there."""
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        usable = type(value.get("port")) is int and 0 < value["port"] < 65536 and value["port"] not in RESERVED
        return value if usable and isinstance(value.get("token"), str) and value["token"] else {}
    except (OSError, ValueError, AttributeError):
        return {}


def _own_notes(root) -> list:
    return [note for note in map(_noted, (_service_file(root), _single_file(root))) if note]


def _notes(root=None) -> list:
    """What is noted about running services, best first. A workspace has its own LAYA with its own memory, or uses that
    of the workspace it lies in. Any other folder uses the LAYA that was started last."""
    root = Path(root or Path.cwd()).resolve()

    def started(path):
        try:
            return path.stat().st_mtime
        except OSError:  # removed a moment ago
            return 0
    newest = sorted(_service_file(Path.home()).parent.glob("*.json"), key=started, reverse=True)[:4]
    files = [_service_file(root), _single_file(root), *map(_service_file, root.parents), *newest, _single_file(Path.home())]
    return [note for note in map(_noted, dict.fromkeys(files)) if note]


def _observe(root=None, timeout_s=.5) -> dict:
    """The noted service that proves itself now, with its health, or {}. Each port is asked once, however many old notes
    name it: a silent program there costs the whole time limit."""
    said = {}
    for note in _notes(root):
        port = note["port"]
        if port not in said:
            said[port] = _asked(port, timeout_s)
        health, nonce = said[port]
        if health and _proves(health, nonce, note["token"]):
            return {**note, "health": health}
    return {}


def _sweep(port, token):
    """Remove the notes of services that were ended by force: their process is gone, or their port is ours now. A service
    that runs writes a lost note again."""
    try:
        from psutil import pid_exists
    except ImportError:
        def pid_exists(pid):
            return True
    for path in _service_file(Path.home()).parent.glob("*.json"):
        note = _noted(path)
        gone = type(note.get("pid")) is int and note["pid"] > 0 and not pid_exists(note["pid"])
        if note and note["token"] != token and (gone or note["port"] == port):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # another program reads it; the next start tries again


def _write_private(path, text):
    """Replace a file that only this person may read; on Windows its folder has to see to that."""
    path.parent.mkdir(parents=True, exist_ok=True)
    draft = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as handle:
        handle.write(text)
    os.replace(draft, path)


def _can_bind(port: int) -> bool:
    """True when the service could have this port; then nobody listens there."""
    with socket.socket() as probe:
        if os.name != "nt":
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)  # as the service does
        try:
            probe.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _port_taken(port: int) -> bool:
    """True when somebody answers there, and when the port is reserved without a listener."""
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0 or not _can_bind(port)


def _cannot_write(folder) -> str:
    """Why nothing can be saved in this folder; empty when it can."""
    probe = folder / f"write-test-{os.getpid()}.tmp"
    try:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            probe.write_bytes(b"LAYA")
        finally:
            probe.unlink(missing_ok=True)
    except OSError as exc:
        return exc.strerror or str(exc)
    return ""


class _KillOnClose:
    """Windows job object: the child dies with the backend even if the backend is killed."""

    def __init__(self):
        self.handle = None
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes
            kernel = ctypes.windll.kernel32
            kernel.CreateJobObjectW.restype = wintypes.HANDLE
            handle = kernel.CreateJobObjectW(None, None)

            class Basic(ctypes.Structure):
                _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                            ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                            ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                            ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]

            class IoCounters(ctypes.Structure):
                _fields_ = [(name, ctypes.c_uint64) for name in ("a", "b", "c", "d", "e", "f")]

            class Extended(ctypes.Structure):
                _fields_ = [("Basic", Basic), ("Io", IoCounters), ("ProcessMemoryLimit", ctypes.c_size_t),
                            ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                            ("PeakJobMemoryUsed", ctypes.c_size_t)]
            info = Extended()
            info.Basic.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            if kernel.SetInformationJobObject(handle, 9, ctypes.byref(info), ctypes.sizeof(info)):
                self.handle, self._kernel = handle, kernel
        except Exception:
            self.handle = None

    def add(self, process) -> bool:
        if not self.handle:
            return False
        try:
            return bool(self._kernel.AssignProcessToJobObject(self.handle, int(process._handle)))
        except Exception:
            return False


class _Warmup:
    """Loads the instant encoders once per process. It outlives a restart of the service, which does not use them."""

    def __init__(self, root):
        self.root, self.state = root, {"state": "waiting"}
        self.ending, self.child, self.lock = threading.Event(), None, threading.Lock()
        self.thread = threading.Thread(target=self._run, name="neyvia-laya-encoders", daemon=True)
        self.thread.start()

    def useful(self) -> bool:
        """False when it ended without the text encoder: the model may have been installed since."""
        return self.state["state"] in {"waiting", "warming"} or bool(self.state.get("text", {}).get("ready"))

    def stop(self):
        self.ending.set()
        with self.lock:
            if self.child and self.child.poll() is None:
                self.child.kill()

    def _run(self):
        """Off the request path: wait until the backend serves, give the first page and sign-in a
        quiet moment, prime the encoders' files in a throwaway low-priority process, then load them
        here (now a short, cache-warm step)."""
        started = time.perf_counter()
        _SERVING.wait(timeout=float(os.environ.get("NEYVIA_LAYA_SERVE_WAIT_SECONDS", "120")))
        if self.ending.wait(float(os.environ.get("NEYVIA_LAYA_WARMUP_DELAY_SECONDS", "5"))):
            return
        self.state = {"state": "warming"}
        primed = self._prime_in_child()
        if not self.ending.is_set():
            self.state = {**self._load(), "primed": primed, "sinceStartMs": (time.perf_counter() - started) * 1000}

    def _prime_in_child(self) -> bool:
        from .laya_models import small_model
        if small_model() is None:
            return False  # the text encoder is part of the model: the child would only start and fail
        code = "; ".join(["import sys", "sys.path.insert(0, %r)" % str(REPO / "src"),
                          "from grant_agent.laya_instant import encode, routing_encoder",
                          "encode('LAYA encoder warmup')", "routing_encoder()",
                          "from grant_agent.taste_vision import preload", "preload()"])
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW | 0x00004000  # BELOW_NORMAL_PRIORITY_CLASS
        job = _KillOnClose()
        try:
            with self.lock:
                if self.ending.is_set():
                    return False
                self.child = subprocess.Popen([sys.executable, "-c", code], cwd=str(REPO), stdin=subprocess.DEVNULL,
                                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags, close_fds=True)
            job.add(self.child)
            return self.child.wait(timeout=float(os.environ.get("NEYVIA_LAYA_PRIME_TIMEOUT_SECONDS", "240"))) == 0
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
            return False
        except (OSError, ValueError):
            return False

    def _load(self) -> dict:
        started, result = time.perf_counter(), {}
        for name in ("text", "vision"):
            try:
                if name == "text":
                    from .laya_instant import encode, store, routing_encoder
                    encode("LAYA encoder warmup")
                    routing_encoder()
                    encode("Route a request to its documented action", "routing")
                    store(str(self.root)).refresh()
                    from .laya_instant_ingest import watch
                    watch(self.root)
                else:
                    from .taste_vision import preload
                    preload()
                result[name] = {"ready": True}
            except Exception as exc:
                result[name] = {"ready": False, "reason": str(exc)[:240]}
        return {**result, "state": "ready" if all(value["ready"] for value in result.values()) else "partial",
                "elapsedMs": (time.perf_counter() - started) * 1000}


class LayaHost:
    def __init__(self, root, config=None):
        self.root = Path(root).resolve()
        self.config = config or load_config(self.root)
        self.port, self.token = int(self.config["port"]), ""
        self.project = None          # folder of the small model, once found
        self.state = "idle"          # idle | starting | ready | restarting | external | unavailable | disabled | stopped
        self.reason = ""
        # Why it is not running, as a stable code the UI turns into plain words, and the technical
        # detail (paths, exception text, log) the UI keeps behind a disclosure.
        # off | port-reserved | port-taken | code-missing | runtime-missing | model-missing | spawn-failed | local-only
        # | in-use | crashed | too-slow. Each has its line in PROBLEM_LINE of web/src/neyvia/next/nxLayaModel.js.
        self.problem = ""
        self.detail = ""
        self.process = None
        self.pid = None
        self.started_at = None
        self.restarts, self.notices = [], []
        self.tail, self.log_thread = bytearray(), None  # the last words of the child, for when its log cannot be written
        self.unannounced, self.small_only, self.other_build = False, False, False
        self.build = ""  # of this Neyvia; read in _preflight, because nothing here may fail
        self.last_health = None
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.thread = None
        self.job = _KillOnClose()
        self.directory = self.root / ".neyvia" / "laya"
        self.memory = self.directory / "system2.sqlite"  # the service locks it, and _share waits for that lock
        self.warmup = None

    # ----- public
    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def ready(self) -> bool:
        return self.state in {"ready", "external"}

    @property
    def encoders(self) -> dict:
        return self.warmup.state if self.warmup else {"state": "idle"}

    def start(self, *, warm_encoders=True):
        with self.lock:
            if warm_encoders and self.config.get("enabled", True) and self.warmup is None:
                self.warmup = _Warmup(self.root)
            if self.thread and self.thread.is_alive():
                return self
            self.stopping.clear()
            threading.Thread(target=self._remove_old_weights, name="neyvia-laya-cleanup", daemon=True).start()
            self.problem = self.detail = ""
            problem = self._preflight()
            if problem:
                self.state = "disabled" if not self.config.get("enabled", True) else "unavailable"
                self.reason = problem
                if self.problem != "model-missing":
                    return self
            # _preflight may have adopted a healthy service already on the port. Overwriting that with
            # "starting" made the watcher spawn a second child with this install's own runtime,
            # which failed with FileNotFoundError wherever that runtime does not exist.
            elif self.state != "external":
                self.state = "starting"
                self.reason = "Loading the local model"
            self.thread = threading.Thread(target=self._watch, name="neyvia-laya-host", daemon=True)
            self.thread.start()
        return self

    def _remove_old_weights(self):
        """Older versions left a 1.6 GB copy of the larger model's weights here, which nothing reads. Only that folder,
        and only where it really is: a link may lead to somebody's own files."""
        folder = self.directory / "cpu-weights"
        try:
            if folder.is_dir() and folder.resolve() == folder:  # self.root is resolved, so any link on the way shows
                shutil.rmtree(folder, ignore_errors=True)  # what is in use goes at the next start
        except OSError:
            pass

    def stop(self):
        self.stopping.set()
        with self.lock:
            process, self.process = self.process, None
            if self.state not in {"unavailable", "disabled"}:
                self.state = "stopped"
        self._end(process)
        if process:
            self._withdraw()

    @staticmethod
    def _end(process):
        if process and process.poll() is None:
            try:
                from .local_network_policy import stop_child
                stop_child(process)
            except Exception:
                process.kill()

    def status(self) -> dict:
        from .laya_outcomes import DROPPED, PENDING
        dropped = [f"{DROPPED[self.root]} lessons were dropped because LAYA's service was away for long; the newest {PENDING} are kept."
                   ] if DROPPED.get(self.root) else []
        with self.lock:
            larger = self.config.get("architecture") == "transformer" and self.config["model"]
            model_path = self.root / _expand(self.config["model"]) if larger else self.project
            return {"state": self.state, "ready": self.ready(), "reason": self.reason, "problem": self.problem, "detail": self.detail,
                    "port": self.port, "pid": self.pid,
                    "owned": self.process is not None, "startedAt": self.started_at, "restarts": len(self.restarts),
                    "device": self.config.get("device"), "architecture": self.config.get('architecture'), "model": {"path": str(model_path or "")},
                    "serviceCode": str(REPO / "tools" / "laya"), "log": str(self.directory / "service.log"),
                    "health": self.last_health, "instantEncoders": dict(self.encoders),
                    "notices": [*self.config.get("_notices", []), *self.notices, *dropped, *(self.last_health or {}).get("notices", [])]}

    # ----- internals
    def _python(self) -> Path:
        return self.root / _expand(self.config["python"]) if self.config.get("python") else Path(sys.executable)

    def _adopt(self) -> bool:
        """Use the service that already runs for this workspace, once it proves itself. Not one of another version of
        Neyvia: after an update it does not know the new questions."""
        self.other_build = False
        for note in _own_notes(self.root):
            health = _health(note["port"], token=note["token"])
            if health and health.get("build") != self.build:
                self.other_build = True
            elif health:
                with self.lock:
                    if self.stopping.is_set():
                        return False
                    self.port, self.token, self.state = note["port"], note["token"], "external"
                    self.reason, self.problem, self.detail = "Using the LAYA service this workspace already runs", "", ""
                return True
        return False

    def _take_port(self) -> bool:
        """Adopt our own service, or find a free port. False when every candidate is in use."""
        if self._adopt():
            return True
        for port in range(int(self.config["port"]), int(self.config["port"]) + PORTS):
            if port not in RESERVED and port <= 65535 and not _port_taken(port):
                self.port = port
                return True
        return False

    def _window(self) -> float:
        """How long a failed start counts: long enough for every try, also when each one used its whole start time."""
        return max(float(self.config["restartWindowSeconds"]),
                   int(self.config["maxRestarts"]) * (float(self.config["startTimeoutSeconds"]) + 60))

    def _preflight(self) -> str:
        def fail(problem, reason, detail=""):
            self.problem, self.detail = problem, detail
            return reason
        if not self.config.get("enabled", True):
            return fail("off", "LAYA is switched off in its settings", f'"enabled" is false in {self.config.get("_enabledBy", "the settings")}')
        if self.port in RESERVED or not 1024 <= self.port <= 65535:
            return fail("port-reserved", f"Port {self.port} is not allowed for LAYA", 'Choose another "port" in config/laya.json')
        if self.config.get("_command"):
            return fail("port-taken", f"Port {self.port} is used by another program") if _port_taken(self.port) else ""
        service = REPO / "tools" / "laya" / "laya_system1" / "service.py"
        if not service.is_file():
            return fail("code-missing", "The LAYA service code is missing from this install (tools/laya)", f"Expected {service}")
        try:
            self.build = build()
        except OSError as exc:
            return fail("code-missing", f"A file of the LAYA service cannot be read: {exc.filename or service.parent}", f"{type(exc).__name__}: {exc}")
        python = self._python()
        if not python.is_file():
            return fail("runtime-missing", f"The LAYA Python runtime is missing: {python}", f'Expected {python} (config "python")')
        from . import laya_models
        chosen = self.config.get("project", "")
        name = self.config.get("cpuCandidate") or ""
        project = self.project = laya_models.small_model(self.root, chosen, name)
        self.notices = laya_models.not_followed(self.root, chosen, project, name)
        if not project:
            return fail("model-missing", laya_models.NOT_INSTALLED,
                        "Looked in: " + "; ".join(map(str, laya_models.places(self.root, chosen))))
        try:
            files = laya_models.system1("files")
            folder, name, settings, checksums, _ = files.describe(project, name or None)
            files.verify(folder, checksums)
            known = laya_models.measured().get(name) or {}
            if settings != known.get("settings") or any(checksums[file] != known["artifact_sha256"][file] for file in files.NEEDED):
                self.notices.append("This LAYA model is not the one Neyvia was measured with. "
                                    "It still gives hints; browser decisions do not use it.")
        except FileNotFoundError as exc:
            return fail("model-missing", f"LAYA's small model in {project} is incomplete. "
                        "Delete that folder and unpack laya-small-g3-c2.zip again.", str(exc))
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
            changed = "checksum" in str(exc)
            if type(exc) is ValueError and not changed and "model.json" not in str(exc):
                # The files are fine; another copy of them would not help.
                return fail("model-missing", f"LAYA cannot use the small model in {project}. {exc}." + (
                    ' Correct "cpuCandidate" in LAYA\'s settings.' if self.config.get("cpuCandidate") else ""), str(exc))
            return fail("model-missing", f"LAYA's small model in {project} " + (
                "does not match its recorded checksums" if changed else "could not be read") +
                ". Delete that folder and unpack laya-small-g3-c2.zip again.", f"{type(exc).__name__}: {exc}")
        if self.config.get("architecture") == "transformer":
            model = self.root / _expand(self.config["model"]) if self.config.get("model") else None
            if not model or not (model / "model.safetensors").is_file():
                return fail("model-missing", "The larger LAYA model is switched on but its folder is missing"
                            + (f": {model}" if model else ""), 'Expected model.safetensors in the "model" folder')
        if not self._take_port():
            first = int(self.config["port"])
            return fail("port-taken", f"Ports {first} to {first + PORTS - 1} are all used by other programs",
                        'Choose another "port" in config/laya.json')
        denied = "" if self.state == "external" else _cannot_write(self.directory)
        if denied:
            return fail("spawn-failed", f"LAYA cannot write to {self.directory}: {denied}", "LAYA keeps what it learned and its log there")
        return ""

    def _spawn(self):
        tools = REPO / "tools" / "laya"
        self.directory.mkdir(parents=True, exist_ok=True)
        log_path = self.directory / "service.log"
        # The proof goes to the child in its environment, never on the command line other programs can list.
        self.token = secrets.token_hex(32)
        threads = str(self.config["cpuThreads"])
        device, _, card = str(self.config["device"]).partition(":")
        env = {**os.environ, "PYTHONUNBUFFERED": "1", "PYTHONIOENCODING": "utf-8", "USE_TF": "0",
               "HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "NEYVIA_LAYA_TOKEN": self.token,
               "LAYA_WEIGHT_DTYPE": "bfloat16" if device == "cuda" else "float32",
               "LAYA_CUDA_GRAPHS": "1" if device == "cuda" else "0", "LAYA_CPU_THREADS": threads,
               "LAYA_SOURCE": str(tools), "PYTHONPATH": str(REPO / "src"), "PYTHONDONTWRITEBYTECODE": "1",
               "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1", "VECLIB_MAXIMUM_THREADS": "1"}
        if device != "cuda":
            env["CUDA_VISIBLE_DEVICES"] = ""
        elif card:
            # The service sees only this card, counted among those this computer shows; none, when there are fewer.
            shown = [name for name in env.get("CUDA_VISIBLE_DEVICES", "").split(",") if name.strip()]
            env["CUDA_VISIBLE_DEVICES"] = next(iter(shown[int(card):]), "") if shown else card
        elif not env.get("CUDA_VISIBLE_DEVICES"):
            # An empty value hides every GPU; torch then fails each decision
            # with "Invalid device id" although the service reported ready.
            env.pop("CUDA_VISIBLE_DEVICES", None)
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP
        command = [str(self._python()), "-m", "grant_agent.laya_app_service", "--project", str(self.project),
                   "--candidate", self.config.get("cpuCandidate", ""), "--port", str(self.port),
                   "--database", str(self.memory), "--question-sets", str(tools / "question_sets"),
                   "--memory-capacity", str(self.config["memoryCapacity"]), "--parent", str(os.getpid())]
        if self.config.get("architecture") == "transformer" and not self.small_only:
            command += ["--model", str(self.root / _expand(self.config["model"])), "--device", device,
                        "--calibration", str(tools / "calibration-base.json")]
        command = self.config.get("_command") or command  # tests substitute a stand-in service
        process = subprocess.Popen(command, cwd=str(REPO / "tools" / "laya"), stdin=subprocess.DEVNULL,
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env, creationflags=flags, close_fds=True)
        self.job.add(process)
        self.tail = bytearray()
        self.log_thread = threading.Thread(target=_capture_log, args=(process.stdout, log_path, LOG_BYTES, self.tail),
                                           name="laya-service-log", daemon=True)
        self.log_thread.start()
        try:
            from .local_network_policy import register_idle_child, stop_child
            register_idle_child(process, kind="LAYA service", busy=lambda: False, stop=lambda: stop_child(process))
        except Exception:
            pass
        with self.lock:
            if not self.stopping.is_set():
                self.process, self.pid, self.started_at = process, process.pid, time.time()
                return
        self._end(process)  # stop() came while the child was being created

    def _note_file(self) -> Path:
        # A stand-in service is only for its own test, so nobody else may find it.
        return (_single_file if self.config.get("_command") else _service_file)(self.root)

    def _announce(self):
        """Tell other programs how to reach the service: when it starts to answer, and again when the note got lost."""
        path = self._note_file()
        if _noted(path).get("token") == self.token:
            return
        try:
            _write_private(path, json.dumps({"workspace": str(self.root), "port": self.port, "pid": self.pid, "token": self.token}))
            self.unannounced = False
            if not self.config.get("_command"):
                _sweep(self.port, self.token)
        except OSError:
            if not self.unannounced:
                logging.getLogger(__name__).exception("Could not note the LAYA service in %s", path)
            self.unannounced = True
        if self.stopping.is_set():
            self._withdraw()

    def _withdraw(self):
        """Remove the note of a service that ended, so nobody looks for it."""
        path = self._note_file()
        try:
            if _noted(path).get("token") == self.token:
                path.unlink(missing_ok=True)
        except OSError:
            pass  # whoever reads it still asks for the proof

    def _probe(self):
        return _health(self.port, token=self.token)

    def _spawn_failure(self, exc):
        """Name the cause of a failed start, with the paths needed to fix it."""
        program = Path((self.config.get("_command") or [str(self._python())])[0])
        cwd = REPO / "tools" / "laya"
        lines = [f"{type(exc).__name__}: {exc}", f"Program: {program}", f"Working folder: {cwd}", f"Log: {self.directory / 'service.log'}"]
        if isinstance(exc, PermissionError):
            return ("local-only" if getattr(exc, "code", "") == "local_only" else "spawn-failed"), "\n".join(lines)
        if isinstance(exc, FileNotFoundError):
            # Popen's WinError 2 does not say which file was missing; check the two it needs.
            if not program.is_file():
                return "runtime-missing", "\n".join([f"{program} does not exist", *lines])
            if not cwd.is_dir():
                return "code-missing", "\n".join([f"{cwd} does not exist", *lines])
        return "spawn-failed", "\n".join(lines)

    def _until_allowed(self) -> bool:
        """Wait until Local-only mode is off, then start as if for the first time. False when Neyvia ends first."""
        from .local_network_policy import enabled
        while not self.stopping.wait(5):
            if not enabled():
                with self.lock:
                    self.restarts, self.problem, self.detail = [], "", ""
                    self.state, self.reason = "starting", "Loading the local model"
                return True
        return False

    def _until_installed(self) -> bool:
        """Look for the model until one is there, then start with it. False when Neyvia ends first or something else is wrong."""
        while not self.stopping.wait(LOOK_AGAIN):
            with self.lock:
                self.problem = self.detail = ""
                problem = self._preflight()  # a model that is still being copied fails its checksums and is looked at again
                if not problem:
                    if self.state != "external":
                        self.state, self.reason = "starting", "Loading the local model"
                    if self.warmup and not self.warmup.useful():
                        self.warmup = _Warmup(self.root)
                    return True
                self.reason = problem
                if self.problem != "model-missing":
                    return False
        return False

    def _share(self) -> bool:
        """Another Neyvia window has this workspace's memory: use its LAYA as soon as that answers, or start our own when
        the window closed. False when Neyvia ends first."""
        end = time.monotonic() + float(self.config["startTimeoutSeconds"])
        while not self._adopt():
            free = hold(self.memory, wait=0)
            late = time.monotonic() > end
            with self.lock:
                if self.stopping.is_set():
                    if free is not None:
                        os.close(free)
                    return False
                self.state, self.problem, self.detail = "starting", "", ""
                self.reason = ("Another version of Neyvia still uses this workspace's LAYA" if self.other_build
                               else "Another Neyvia window is starting LAYA for this workspace")
                if free is None and late:
                    self.state, self.problem, self.detail = "unavailable", "in-use", f"In use: {self.memory}"
                    self.reason = (self.reason if self.other_build else "Another Neyvia window uses this workspace's LAYA but does not answer"
                                   ) + ". Close that window; LAYA then starts here by itself."
            if free is not None:
                os.close(free)
                return True
            if self.stopping.wait(2):
                return False
        return True

    def _watch(self):
        deadline, missed, slow = time.monotonic(), 0, False
        while not self.stopping.is_set():
            with self.lock:
                process, state = self.process, self.state
            if state == "unavailable":
                if self.problem == "model-missing" and self._until_installed():
                    continue
                return
            if state == "external":
                health = self._probe()
                self.last_health = health
                missed = 0 if health else missed + 1
                if missed >= 3 or missed and _can_bind(self.port):
                    # Its owner stopped it (another Neyvia window closed, say): start our own.
                    with self.lock:
                        if self.stopping.is_set():
                            return
                        self.state = "starting"
                    problem = self._preflight()
                    with self.lock:
                        if self.stopping.is_set():
                            self.problem = self.detail = ""  # stop() already said what is shown
                            return
                        if problem:
                            self.state, self.reason = "unavailable", problem
                        elif self.state != "external":
                            self.reason = "Loading the local model"
                    missed = 0
                    continue
                self.stopping.wait(2)
                continue
            if process is None:
                now = time.monotonic()
                self.restarts = [t for t in self.restarts if now - t < self._window()]
                if len(self.restarts) >= int(self.config["maxRestarts"]):
                    failed = f"did not become ready within {self.config['startTimeoutSeconds']} s" if slow else "stopped"
                    said = bytes(self.tail).decode("utf-8", "replace").strip().splitlines()[-8:]
                    with self.lock:
                        if self.stopping.is_set():
                            return
                        self.state, self.reason = "unavailable", f"The LAYA service {failed}, {len(self.restarts)} times in a row; see {self.directory / 'service.log'}"
                        self.problem = "too-slow" if slow else "crashed"
                        self.detail = "\n".join([f"Log: {self.directory / 'service.log'}", *said])
                    return
                if self.restarts:
                    delay = min(60, 2 ** len(self.restarts))
                    with self.lock:
                        if self.stopping.is_set():
                            return
                        self.state = "restarting"
                        self.reason = f"{'It was too slow to start' if slow else 'It stopped by itself'}; trying again in {delay} s"
                    if self.stopping.wait(delay):
                        return
                try:
                    self._spawn()
                except (OSError, PermissionError, ValueError) as exc:
                    with self.lock:
                        if self.stopping.is_set():
                            return
                        self.state = "unavailable"
                        self.problem, self.detail = self._spawn_failure(exc)
                        self.reason = ("Local-only mode does not allow Neyvia to start the LAYA service" if self.problem == "local-only"
                                       else f"The LAYA service could not start: {type(exc).__name__}: {exc}")
                    if self.problem == "local-only" and self._until_allowed():
                        continue
                    return
                deadline, missed = time.monotonic() + float(self.config["startTimeoutSeconds"]), 0
                with self.lock:
                    if not self.stopping.is_set():
                        self.state, self.reason = "starting", "Loading the local model"
                continue
            if process.poll() is not None:
                with self.lock:
                    self.process, self.pid = None, None
                if process.returncode == IN_USE:
                    if self._share():
                        continue
                    return
                with self.lock:
                    if self.stopping.is_set():
                        return
                    self.state, self.reason = "restarting", f"The LAYA service exited with code {process.returncode}"
                self.restarts.append(time.monotonic())
                slow = False
                self.log_thread.join(1)  # its last words may still be on their way
                if not self.config.get("_command") and _port_taken(self.port):
                    # Someone took the port while it was down: another program, or this workspace's other window.
                    self._take_port()
                continue
            health = self._probe()
            self.last_health = health
            missed = 0 if health else missed + 1
            if health:
                self._announce()
            with self.lock:
                # stop() can detach the child while the health request is in flight.
                # Never revive its state or attempt to kill a detached process.
                if self.stopping.is_set() or self.process is not process:
                    return
                if health:
                    self.state, self.reason = "ready", ""
                elif self.state == "ready" and missed < FROZEN:
                    # One missed probe is not a crash; the process is alive, so say so.
                    self.reason = "The LAYA service is busy or slow to answer"
                elif self.state == "ready" or time.monotonic() > deadline:
                    slow = self.state != "ready"
                    self.state, self.process, self.pid = "restarting", None, None
                    self.reason = "The LAYA service did not become ready in time" if slow else "The LAYA service stopped answering"
                    if slow and self.config.get("architecture") == "transformer" and not self.small_only:
                        self.small_only = True
                        self.notices.append("The larger LAYA model did not load in time on this computer; the small one answers alone.")
                    self._end(process)
                    self.restarts.append(time.monotonic())
            self.stopping.wait(3 if self.state == "ready" else .25)


def host_for(root=None):
    return _HOST


def _failed(root, exc) -> LayaHost:
    """The host when it could not even be set up. Built without reading anything: the backend must start whatever happens here."""
    host = LayaHost(root, dict(DEFAULTS))
    host.state, host.reason = "unavailable", f"LAYA could not start: {type(exc).__name__}: {str(exc)[:160]}"
    host.problem, host.detail = "spawn-failed", f"{type(exc).__name__}: {exc}"
    return host


def start(root) -> LayaHost:
    """Start (once per process) and return the host. Safe to call again; never raises."""
    global _HOST
    with _CHANGING, _LOCK:
        if _HOST is None:
            try:
                _HOST = LayaHost(root).start()
            except Exception as exc:
                _HOST = _failed(root, exc)
            atexit.register(stop)
        return _HOST


def stop():
    with _LOCK:
        host = _HOST
    if host:
        host.stop()
        if host.warmup:
            host.warmup.stop()


def restart(root) -> LayaHost:
    """Stop the current host (and the child it owns) and start a fresh one with the current
    configuration. Never raises: the new host's state says what happened, including local-only
    mode refusing the child (the watcher reports that as problem "local-only")."""
    with _CHANGING:
        return _restart(root)


def _restart(root) -> LayaHost:
    global _HOST
    with _LOCK:
        old, first = _HOST, _HOST is None
    if old:
        old.stop()
        if old.thread and old.thread.is_alive():
            old.thread.join(timeout=8)
    with _LOCK:
        try:
            fresh = LayaHost(root)
            if old and old.warmup and old.warmup.useful():
                fresh.warmup = old.warmup  # already loaded, or loading; do not warm them twice
            _HOST = fresh.start()
        except Exception as exc:
            _HOST = _failed(root, exc)
        if first:
            atexit.register(stop)
        host = _HOST
    # Give the watcher a moment to try the child, so the answer usually carries the outcome.
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline and host.state == "starting" and host.process is None and host.thread and host.thread.is_alive():
        time.sleep(0.05)
    return host


def refresh_installation(root):
    """Pick up changed settings or a newly installed model in the running backend. Nothing else is a reason to restart:
    a LAYA that the person stopped stays stopped, and one that crashed keeps its limit."""
    with _CHANGING:
        host = _HOST
        if host is None:
            return start(root)
        if host.stopping.is_set():
            return host
        config = load_config(host.root)
        found = host.state == "unavailable" and host.problem.endswith("-missing") and not LayaHost(host.root, config)._preflight()
        return restart(host.root) if found or host.config != config else host


def current_url():
    """The loopback URL when the service is ready, else None. Before you send anything, ask ``proven``."""
    host = _HOST
    if host is not None:
        return host.url if host.ready() else None
    observed = status()
    return f"http://127.0.0.1:{observed['port']}" if observed.get("ready") else None


def proven(root=None, *, timeout_s=.5) -> dict:
    """The LAYA to ask now: its ``url``, ``token`` and ``health``, after it proved itself a moment ago. ValueError says why
    there is none.

    Ask again before every use. LAYA moves to another port when its own was taken, and the program that took it must get
    neither a question nor the key."""
    host = _HOST
    if host is None:
        found = _observe(root, timeout_s) if load_config(root)["enabled"] else {}
        reason = "Neyvia has not started LAYA for this folder"
    elif host.ready():
        port, token = host.port, host.token
        health = _health(port, timeout=timeout_s, token=token)
        found = {"port": port, "token": token, "health": health} if health else {}
        reason = "it is busy, or starting again"
    else:
        found, reason = {}, host.reason
    if not found:
        raise ValueError(reason)
    return {**found, "url": f"http://127.0.0.1:{found['port']}"}


def current_key(root=None) -> str:
    """The key that lets this program teach the running service, for ``X-LAYA-Key``. Ask for it each time: every start has a new one."""
    if os.environ.get("NEYVIA_LAYA_URL"):  # somebody else's service must not get ours
        return os.environ.get("NEYVIA_LAYA_TOKEN", "")
    host = _HOST
    return host.token if host is not None else _observe(root).get("token", "")


def off(root=None) -> str:
    """Why LAYA must decide nothing now, also not from what this process remembers: the person switched it off or
    stopped it. Empty when it may, and for somebody else's service, which these settings do not concern."""
    if os.environ.get("NEYVIA_LAYA_URL"):
        return ""
    host = _HOST
    if host is not None and host.stopping.is_set():
        return "LAYA was stopped"
    config = host.config if host is not None else load_config(root)
    return "" if config.get("enabled", True) else "LAYA is switched off in its settings"


def absent(root=None) -> str:
    """Why a lesson for the service would only lie on the disk: LAYA is off, or has no model. Empty when it has a use."""
    if off(root) or os.environ.get("NEYVIA_LAYA_URL"):
        return off(root)
    host = _HOST
    if host is None:
        from .laya_models import small_model
        missing = small_model(root, load_config(root)["project"]) is None
    else:
        missing = host.problem == "model-missing"
    return "LAYA is not installed" if missing else ""


def status(root=None, *, timeout_s=.5) -> dict:
    host = _HOST
    if host is None:
        config = load_config(root)
        # Tool adapters do not own the backend's process-local host. Observe its
        # service instead of claiming it is down or starting a copy.
        found = _observe(root, timeout_s) if config["enabled"] else {}
        if found:
            return {"state": "external", "ready": True, "owned": False, "port": found["port"], "enabled": True,
                    "reason": "Observed the LAYA service Neyvia already runs on this computer"}
        return {"state": "not-started", "ready": False, "reason": "The backend has not started the LAYA service in this process",
                "port": config["port"], "enabled": config["enabled"]}
    return host.status()
