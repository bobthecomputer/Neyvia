"""Application egress boundary. Loopback services remain usable; children fail closed.

Installed before backend startup work. This is not a sandbox for hostile native
code or for other applications on the PC. Never log addresses, argv or secrets.
"""
from __future__ import annotations

import functools
import importlib.abc
import ipaddress
import json
import logging
import os
import re
import socket
import sqlite3
import ssl
import subprocess
import sys
import threading
import time
import urllib.request
import weakref
from contextlib import closing, contextmanager
from pathlib import Path
from urllib.parse import unquote

from .state_recovery import database_address

_lock = threading.RLock()
# Socket registration never reads policy. Keep accepted local sockets off the
# policy lock, which may wait for an unreadable/locked durable Settings store.
_socket_lock = threading.RLock()
_roots: set[Path] = set()
_owners = weakref.WeakKeyDictionary()
_sockets = weakref.WeakSet()
_targets = weakref.WeakKeyDictionary()
_children = {}
_idle_children = {}
_resume = {}
_resume_lock = threading.Lock()
_starting_children = 0
_installed = False
_blocked = 0
_proxies = (float("-inf"), frozenset())
# The one program that starts while Local only is on: the worker that runs a turn of Neyvia's own agent on a model of this
# computer. It installs this same policy before anything else (warm_sessions._serve), so it reaches this computer alone
# and starts no program. ``ROOTS_ENV`` tells it whose settings to go by; it does not run without them.
LOCAL_WORKER = (sys.executable, "-u", "-P", "-m", "grant_agent.warm_sessions", "--worker")
ROOTS_ENV, CHECK_ENV = "NEYVIA_LOCAL_ONLY_ROOTS", "NEYVIA_LOCAL_ONLY_CHECK"
_worker_start = threading.local()
_PROXY_PLACE = re.compile(r"(\[[^]]*\]|[^:]*)(?::(.*))?")


class LocalOnlyError(PermissionError):
    code = "local_only"
    status = 403


def enabled():
    with _lock:
        roots = set(_roots) | set(_owners.values())
    for root in roots:
        path = root / ".agent_control" / "ui_commands.sqlite3"
        if not path.exists():
            # Closed disposable backends can leave hundreds of registrations.
            # A removed state directory has no policy left to consult; Settings
            # registers it again before reading or writing a recreated store.
            if not root.exists():
                with _lock:
                    # Settings may have recreated it while this reader waited.
                    if not root.exists():
                        _roots.discard(root)
                        for owner, registered in list(_owners.items()):
                            if registered == root:
                                _owners.pop(owner, None)
            continue
        try:
            row = _settings_row(path)
            if row:
                saved = json.loads(row[0])
                if not isinstance(saved, dict) or type(saved.get("localOnly", False)) is not bool or saved.get("localOnly") is True:
                    return True
        except (sqlite3.Error, ValueError):
            # An unreadable existing policy cannot confer network authority.
            return True
    return False


def _settings_row(path):
    """The saved settings. While another connection is just closing the file, one look can fail: that is no reason to refuse
    a program with "Local-only mode", so it is looked at again twice."""
    for wait in (.05, .2, None):
        try:
            with closing(sqlite3.connect(database_address(path), uri=True, timeout=15)) as db:
                return db.execute("SELECT value FROM state WHERE key='settings'").fetchone()
        except sqlite3.OperationalError:
            if wait is None:
                raise
            time.sleep(wait)


def loopback(host):
    if isinstance(host, bytes):
        host = host.decode("ascii", errors="replace")
    try:
        address = ipaddress.ip_address(str(host).split("%")[0])
        return address.is_loopback or bool(getattr(address, "ipv4_mapped", None) and address.ipv4_mapped.is_loopback)
    except ValueError:
        return False


def _proxy_ports(fresh):
    """Ports of this computer that the network settings or the environment name as the proxy to the internet. A proxy
    program here (Clash, cntlm, a company's client) hands on what it is given, so its port is not a local service."""
    global _proxies
    read, ports = _proxies
    if fresh or time.monotonic() - read > 1:  # up to half a millisecond to read: once per connection, not per piece sent
        found = set()
        for kind, proxy in urllib.request.getproxies().items():
            # Read the way urllib reads it, not as a page address: a password may hold # or ?, a port may trail a space.
            rest = proxy.strip().partition("://")[2] or proxy.strip()
            end = rest.find("/", max(rest.find("@"), 0))
            place = _PROXY_PLACE.fullmatch(unquote((rest[:end] if end >= 0 else rest).rpartition("@")[2]).strip())
            if kind != "no" and place and (place[1].lower().rstrip(".") == "localhost" or loopback(place[1].strip("[]"))):
                try:
                    found.update({int(place[2])} if place[2] else {80, 443, 1080})  # without a port each client has its own guess
                except ValueError:
                    continue
        ports = frozenset(found)
        _proxies = (time.monotonic(), ports)
    return ports


def stays_here(address, *, fresh=False):
    """The other end is on this computer, and is not a proxy to the internet."""
    if address in ("", b""):
        return True  # a socket pair, which has no name: asyncio wakes itself with one, and without it a turn stood still
    return isinstance(address, tuple) and bool(address) and loopback(address[0]) and address[1] not in _proxy_ports(fresh)


def model_address_stays_here(url):
    """An address a model is asked at, as the worker of a turn may use it: this computer's by its number, and no proxy."""
    from urllib.parse import urlsplit
    try:
        parts = urlsplit(str(url or ""))
        return (parts.scheme in ("http", "https") and not parts.username and not re.search(r"[\\\s]", str(url))
                and stays_here((parts.hostname, parts.port or (443 if parts.scheme == "https" else 80)), fresh=True))
    except ValueError:
        return False


@contextmanager
def local_worker_start():
    """Let this thread start ``LOCAL_WORKER``, and nothing else, while Local only is on. Only for a turn whose model is on
    this computer (warm_sessions.runs_here)."""
    before, _worker_start.allowed = getattr(_worker_start, "allowed", False), True
    try:
        yield
    finally:
        _worker_start.allowed, _worker_start.passing = before, False


def _is_local_worker(command):
    if not getattr(_worker_start, "allowed", False):
        return False
    if isinstance(command, str):  # Windows: one line by then
        return command == subprocess.list2cmdline(LOCAL_WORKER)
    return isinstance(command, (list, tuple)) and tuple(command) == LOCAL_WORKER


def _starts_local_worker(event, args):
    """The same start as Python reports it on its way: Popen itself, then on Windows CreateProcess.

    CPython garbles the command line it reports with CreateProcess (seen with 3.12 and 3.13), so that step cannot be
    compared. It is let through once, and only when it follows the worker's own Popen on this thread."""
    passing, _worker_start.passing = getattr(_worker_start, "passing", False), False
    if event == "_winapi.CreateProcess":
        return passing and args[0] in (None, sys.executable)
    _worker_start.passing = event == "subprocess.Popen" and args[0] in (None, sys.executable) and _is_local_worker(args[1])
    return _worker_start.passing


def worker_policy():
    """For the environment of a worker: whose settings its policy reads."""
    with _lock:
        roots = {root for root in (*_roots, *_owners.values()) if root.is_dir()}  # one that was removed has no settings left
    return {ROOTS_ENV: json.dumps(sorted(map(str, roots)))} if roots else {}


def install_for_worker():
    """The first thing a worker does, on or off: Local only may be switched on while it lives."""
    roots = json.loads(os.environ.get(ROOTS_ENV) or "[]") or [os.environ.get("NEYVIA_UI_STATE_ROOT")]
    if not all(isinstance(root, str) and root and Path(root).is_dir() for root in roots):
        raise SystemExit("This worker was not told whose settings to go by, so it did not start.")
    for root in roots:
        install(root)
    if port := os.environ.get(CHECK_ENV):
        print(json.dumps(_worker_check(int(port))), flush=True)
        raise SystemExit(0)


def _worker_check(port):
    """What Check now asks of the worker: it cannot reach the internet, look up a name or start a program."""
    def tcp():
        with socket.socket() as stream:
            stream.settimeout(0.2)
            stream.connect(("192.0.2.1", port))
    rows = []
    for name, attempt in (("tcp", tcp), ("dns", lambda: socket.getaddrinfo("local-only-check.invalid", port)),
                          ("child", lambda: subprocess.run([sys.executable, "-c", "pass"], timeout=2, check=False))):
        try:
            attempt()
            rows.append({"name": name, "blocked": False})
        except LocalOnlyError:
            rows.append({"name": name, "blocked": True})
        except Exception as exc:  # noqa: BLE001 - not refused by the policy: it got through
            rows.append({"name": name, "blocked": False, "error": type(exc).__name__})
    return rows


def web_address_stays_here(url):
    """A web address on this computer that no proxy program hands on. Another device at home is not this computer."""
    from .browser_site_policy import is_this_pc, site_of
    try:
        host, port, scheme = site_of(url)
    except ValueError:
        return False
    return is_this_pc(host) and (port or (443 if scheme == "https" else 80)) not in _proxy_ports(False)


def refuse(words="Local-only mode is on, so this was not done. To allow it, turn off Keep everything on this PC in Settings, Privacy."):
    global _blocked
    _blocked += 1
    raise LocalOnlyError(words)


def check_internet():
    """For a step that has no other way than the internet."""
    if enabled():
        refuse()


# Libraries with compiled network code: neither the audit hook nor the wrapped socket sees what they send.
_COMPILED = frozenset({"primp"})  # the web and picture search (ddgs) sends through it


def _ask_first(module):
    """Every request of a compiled library asks the policy, whoever makes it."""
    def asking(call):
        @functools.wraps(call)
        def asked(*args, **kwargs):
            check_internet()
            return call(*args, **kwargs)
        return asked
    verbs = ("request", "get", "head", "options", "delete", "post", "put", "patch")
    for name in ("Client", "AsyncClient"):
        client = getattr(module, name, None)
        if isinstance(client, type):
            setattr(module, name, type(name, (client,), {verb: asking(getattr(client, verb)) for verb in verbs if hasattr(client, verb)}))
    for verb in verbs:
        if callable(getattr(module, verb, None)):
            setattr(module, verb, asking(getattr(module, verb)))


class _CompiledLibraries(importlib.abc.MetaPathFinder):
    """Loading one is slow, so it is changed when somebody loads it."""

    def find_spec(self, name, path=None, target=None):
        if name not in _COMPILED:
            return None
        spec = next((found for finder in sys.meta_path if finder is not self and hasattr(finder, "find_spec")
                     and (found := finder.find_spec(name, path, target))), None)
        if spec and spec.loader:
            load = spec.loader.exec_module
            def exec_module(module):
                load(module)
                _ask_first(module)
            spec.loader.exec_module = exec_module
        return spec


def check_address(address):
    if stays_here(address):
        return  # Literal loopback is permitted in both policy modes.
    if enabled():
        refuse()


def _audit(event, args):
    if event not in {"socket.connect", "socket.sendto", "socket.getaddrinfo", "socket.gethostbyname",
                     "socket.gethostbyaddr", "subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "_winapi.CreateProcess", "os.startfile", "os.startfile/2"}:
        return
    if event == "socket.connect":
        with _socket_lock:
            _targets[args[0]] = args[1]
        if stays_here(args[1], fresh=True):
            return
    elif event == "socket.sendto":
        if stays_here(args[-1]):
            return
    elif event in {"socket.getaddrinfo", "socket.gethostbyname", "socket.gethostbyaddr"}:
        if loopback(args[0]):
            return
    elif _starts_local_worker(event, args):
        return
    with _lock:
        if not enabled():
            return
        if event == "socket.connect":
            check_address(args[1])
        elif event == "socket.sendto":
            check_address(args[-1])
        else:
            refuse()


def _forget_ended():
    """Let go of programs that are over. Only the running ones matter here; held on to, each keeps a Windows handle and
    its output for as long as the service runs (16 Dec: 25,475 of them after 70 minutes)."""
    for pid, child in tuple(_children.items()):
        if child.poll() is not None:
            _children.pop(pid, None)
    # A direct chat can register an idle server without the process-wide
    # Popen hook. Its entry alone can keep the server's pipes open forever.
    for pid, (child, _, _, _) in tuple(_idle_children.items()):
        if child.poll() is not None:
            _idle_children.pop(pid, None)


# A mission or a batch job runs on after the program that started it has ended, so it is no child of this one.
_APART = ("mission-action", "mission-start", "grant_agent.harness_batches", "harness_job_worker.py")


def _working_apart():
    """The missions and batch jobs of these state folders that run in programs of their own."""
    import psutil
    roots = {os.path.normcase(str(root)) for root in (*_roots, *_owners.values())}
    own = os.path.basename(sys.executable).lower()
    found = {}
    for process in psutil.process_iter(["name"]):
        name = str(process.info["name"] or "").lower()
        if "python" not in name and name != own:
            continue
        try:
            words = process.cmdline()
            root = words[words.index("--root") + 1]
        except (psutil.Error, OSError, ValueError, IndexError, SystemError):  # the last: psutil on a Mac, for a program that is just ending
            continue
        if (any(Path(word).name in _APART for word in words[1:words.index("--root")])
                and os.path.normcase(str(Path(root).resolve())) in roots):
            found[process.pid] = {"pid": process.pid, "kind": "A mission or batch job"}
    return found


# What a program that Neyvia started does, for the person who waits for it. Ours are Python programs that name their part.
_OURS = (("grant_agent.warm_sessions", "A chat with Neyvia"), ("grant_agent.task_memory_maintenance", "Learning from past chats"),
         ("grant_agent.memory_embedding_process", "Searching what Neyvia learned"), ("grant_agent.kernel_repl", "Python code of a chat"),
         ("grant_agent.python_kernel", "Python code of a chat"), ("grant_agent.read_apart", "Reading a file"),
         ("grant_agent.neyvia_evolver", "An Evolver run"), ("grant_agent.neyvia_scroll", "Scroll Study"),
         ("grant_agent.cloud_sessions", "A cloud task"), ("mission-watchdog", "The watch over long tasks"), *((word, "A mission or batch job") for word in _APART))
# The same for a service that registered itself, by the name it gave.
_SERVICES = {"Chat worker": "A chat with Neyvia", "Codex app server": "Codex", "Dictation engine": "Dictation",
             "LAYA service": "LAYA", "Mission watchdog": "A mission or batch job"}
_KNOWN = {"codex": "Codex", "claude": "Claude Code", "opencode": "OpenCode", "git": "Git", "gh": "GitHub"}


def _in_plain_words(process):
    """What a program is, by its name and, for Python, by the part of Neyvia it runs."""
    name = re.sub(r"\.(exe|cmd|bat)$", "", process.name(), flags=re.I)
    if "python" not in name.lower():
        return _KNOWN.get(name.lower(), name)
    try:
        words = " ".join(process.cmdline())
    except Exception:  # noqa: BLE001 - a program that is just ending, or one that may not be read
        words = ""
    return next((label for part, label in _OURS if part in words), "A Python program")


def child_inventory():
    with _lock:
        _forget_ended()
        children = {pid: {"pid": pid, "kind": "A program"} for pid in _children}
        try:
            import psutil
            for process in psutil.Process().children(recursive=True):
                try:
                    if process.is_running():
                        # Windows creates this console host for the backend itself.
                        # It is not a CLI/MCP job; require the OS executable path,
                        # never exempt an arbitrary child merely by its name.
                        console = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "conhost.exe"
                        if os.path.normcase(process.exe()) == os.path.normcase(str(console)):
                            continue
                        children[process.pid] = {"pid": process.pid, "kind": _in_plain_words(process)}
                except psutil.NoSuchProcess:
                    pass
                except psutil.AccessDenied:
                    children[process.pid] = {"pid": process.pid, "kind": "unverified child"}
            children = {**_working_apart(), **children}
            for pid in children.keys() & _idle_children.keys():
                kind = _idle_children[pid][1]
                children[pid]["kind"] = _SERVICES.get(kind, kind)
        except ImportError:
            pass  # audited Popen starts remain tracked when psutil is unavailable
        return list(children.values())


def register_idle_child(process, *, kind, busy, stop):
    """Only the component owning a child can attest it is safe to stop."""
    with _lock:
        _forget_ended()
        _idle_children[process.pid] = (process, kind, busy, stop)


def stop_child(process):
    """Terminate this owned process tree without launching another child CLI."""
    if process.poll() is not None:
        return True
    try:
        import psutil
        parent = psutil.Process(process.pid)
        children = parent.children(recursive=True)
        for child in reversed(children):
            try:
                child.kill()
            except psutil.NoSuchProcess:
                pass
        parent.kill()
        _, alive = psutil.wait_procs([parent, *children], timeout=3)
        if alive:
            return False
    except ImportError:
        process.kill()
    except (ProcessLookupError, psutil.NoSuchProcess):
        pass
    process.wait(timeout=3)
    return True


def stop_idle_children():
    """Refuse active/unknown jobs before stopping any idle owned services."""
    from .neyvia_settings import SettingsConflict
    callbacks = _idle_callbacks()
    if callbacks is None:
        names = sorted({row["kind"] for row in _held_up_by(child_inventory())})
        raise SettingsConflict((f"Still running: {', '.join(names)}. " if names else "")
                               + "Finish or stop active backend child jobs before enabling local-only mode")
    for stop in callbacks:
        if stop() is False:
            raise SettingsConflict("A helper started working. Finish or stop active backend child jobs before enabling local-only mode")
    if active_children():
        raise SettingsConflict("Backend child jobs did not stop; local-only mode was not enabled")


def _held_up_by(inventory):
    """Of these programs the ones Local only waits for: it stops Neyvia's own idle services itself, with what they started."""
    idle = set()
    for pid, (process, _kind, busy, _stop) in tuple(_idle_children.items()):
        if process.poll() is None and not busy():
            idle.add(pid)
            try:
                import psutil
                idle.update(child.pid for child in psutil.Process(pid).children(recursive=True))
            except Exception:  # noqa: BLE001 - it ended just now, or psutil is not there
                continue
    return [row for row in inventory if row["pid"] not in idle]


def _idle_callbacks():
    """How to stop each idle service of our own, or None while a program runs that none of them owns."""
    from .neyvia_settings import SettingsConflict
    inventory = child_inventory()
    covered = set()
    callbacks = []
    for pid, (process, kind, busy, stop) in tuple(_idle_children.items()):
        if process.poll() is not None:
            _idle_children.pop(pid, None)
            continue
        if busy():
            raise SettingsConflict(f"Still running: {_SERVICES.get(kind, kind)}. Finish or stop active backend child jobs before enabling local-only mode")
        covered.add(pid)
        try:
            import psutil
            covered.update(child.pid for child in psutil.Process(pid).children(recursive=True))
        except ImportError:
            pass
        except psutil.NoSuchProcess:
            continue
        callbacks.append(stop)
    if _starting_children or any(row["pid"] not in covered for row in inventory):
        return None
    return callbacks


def _something_works():
    from .neyvia_settings import SettingsConflict
    try:
        return _idle_callbacks() is None
    except SettingsConflict:
        return True


def when_turned_off(name, start):
    """Local only stops Neyvia's own helpers and refuses them at a start. ``start`` brings one back once it is off;
    it has to do nothing for a helper that runs."""
    with _lock:
        _resume[name] = start


def resume():
    """Bring back what Local only stopped or refused, in the background. Nothing happens while it is on."""
    with _lock:
        helpers = tuple(_resume.items())
    if not helpers or enabled():
        return

    def run():
        with _resume_lock:
            for name, start in helpers:
                if enabled():
                    return
                try:
                    start()
                except LocalOnlyError:
                    return  # it was turned on again meanwhile
                except Exception:  # noqa: BLE001 - one helper that cannot start must not keep the others away
                    logging.getLogger(__name__).warning("%s did not start again after Local only was turned off", name, exc_info=True)
    threading.Thread(target=run, name="neyvia-local-only-off", daemon=True).start()


def active_children():
    with _lock:
        return _starting_children + len(child_inventory())


@contextmanager
def child_start(command=None):
    """Serialize native child launches that bypass Python subprocess auditing."""
    global _starting_children
    with _lock:
        if not _is_local_worker(command) and enabled():
            refuse()
        _starting_children += 1
    try:
        yield
    finally:
        with _lock:
            _starting_children -= 1


@contextmanager
def transition(local_only):
    """Serialize starts, socket I/O and activation; caller commits within this lock."""
    if local_only:
        # A look at Git or at the list of programs is over in a moment; only what is still there after that is work.
        # Waited for without the lock, which a program that is just starting needs too.
        deadline = time.monotonic() + 3
        while _something_works() and time.monotonic() < deadline:
            time.sleep(0.1)
    with _lock:
        if local_only:
            stop_idle_children()
            with _socket_lock:
                streams = [(stream, _targets.get(stream)) for stream in tuple(_sockets)]
            for stream, target in streams:
                try:
                    peer = target or stream.getpeername()
                    if isinstance(peer, tuple) and not stays_here(peer):
                        stream.close()
                except OSError:
                    pass
        yield


def _one_per_program(rows):
    """Without the second process of a virtual environment on Windows: its python.exe only starts the base Python, and
    one job must not be named and counted twice."""
    if os.name != "nt":
        return rows
    try:
        import psutil
    except ImportError:
        return rows
    listed, kept = {row["pid"] for row in rows}, []
    for row in rows:
        try:
            process = psutil.Process(row["pid"])
            parent = process.parent()
            if (parent and parent.pid in listed and (Path(parent.exe()).parent.parent / "pyvenv.cfg").is_file()
                    and process.cmdline()[1:] == parent.cmdline()[1:]):
                continue
        except (psutil.Error, OSError):  # it is just ending, or may not be read: it stays named
            pass
        kept.append(row)
    return kept


def status():
    local = enabled()
    with _lock:
        children = _one_per_program(_held_up_by(child_inventory()))  # listing every program takes a while: once for the list and its number
        active = _starting_children + len(children)
    return {"localOnly": local, "enforced": _installed, "policy": "loopback-only" if local else "online",
            "blockedAttempts": _blocked, "activeChildren": active, "children": children}


def release(owner):
    """Release only this closed service's registration; other owners remain."""
    with _lock:
        before = dict(_owners)
        _owners.pop(owner, None)
        from .proofs_d_host import check_policy_release
        check_policy_release(owner, before, dict(_owners))


def install(root, *, owner=None):
    global _installed
    with _lock:
        if owner is None:
            _roots.add(Path(root).resolve())
        else:
            _owners[owner] = Path(root).resolve()
            from .proofs_d_host import require
            require(_owners.get(owner) == Path(root).resolve(), "d.host.policy-owner", "Settings owner registration differs from its selected root")
        if _installed:
            return
        sys.addaudithook(_audit)
        for name in _COMPILED & set(sys.modules):
            _ask_first(sys.modules[name])
        sys.meta_path.insert(0, _CompiledLibraries())
        original_socket = socket.socket.__init__
        @functools.wraps(original_socket)
        def socket_init(stream, *args, **kwargs):
            original_socket(stream, *args, **kwargs)
            with _socket_lock:
                _sockets.add(stream)
        socket.socket.__init__ = socket_init
        def wrap_lookup(original):
            @functools.wraps(original)
            def guarded(*args, **kwargs):
                if loopback(args[0] if args else kwargs.get("host")):
                    return original(*args, **kwargs)
                with _lock:
                    if enabled() and not loopback(args[0] if args else kwargs.get("host")):
                        refuse()
                return original(*args, **kwargs)
            return guarded
        for name in ("getaddrinfo", "gethostbyname", "gethostbyname_ex", "gethostbyaddr"):
            setattr(socket, name, wrap_lookup(getattr(socket, name)))

        def wrap_io(original, *, destination=False):
            @functools.wraps(original)
            def guarded(stream, *args, **kwargs):
                address = args[-1] if destination and args else None
                if not destination:
                    try:
                        address = stream.getpeername()
                    except OSError:
                        pass
                if stays_here(address):
                    if destination:
                        with _socket_lock:
                            _targets[stream] = address
                    return original(stream, *args, **kwargs)
                with _lock:
                    if destination and args:
                        with _socket_lock:
                            _targets[stream] = args[-1]
                    if destination:
                        peer = args[-1] if args else None
                    else:
                        try:
                            peer = stream.getpeername()
                        except OSError:
                            peer = None
                    # Literal loopback is permitted by every policy. Avoid a
                    # SQLite policy read for each bounded localhost body chunk.
                    if not stays_here(peer) and enabled():
                        if destination:
                            check_address(args[-1])
                        else:
                            if peer is not None:
                                check_address(peer)
                return original(stream, *args, **kwargs)
            return guarded
        for cls, names in ((socket.socket, ("connect", "connect_ex", "send", "sendall", "sendto", "sendfile")),
                           (ssl.SSLSocket, ("send", "sendall", "write"))):
            for name in names:
                setattr(cls, name, wrap_io(getattr(cls, name), destination=name in {"connect", "connect_ex", "sendto"}))
        if hasattr(socket.socket, "sendmsg"):
            original_sendmsg = socket.socket.sendmsg
            def sendmsg(stream, buffers, ancdata=(), flags=0, address=None):
                if stays_here(address):
                    return original_sendmsg(stream, buffers, ancdata, flags, address)
                if address is not None:
                    with _lock:
                        check_address(address)
                return wrap_io(original_sendmsg)(stream, buffers, ancdata, flags, address)
            socket.socket.sendmsg = sendmsg
        original_child = subprocess.Popen.__init__
        @functools.wraps(original_child)
        def child_init(child, *args, **kwargs):
            with child_start(args[0] if args else kwargs.get("args")):
                original_child(child, *args, **kwargs)
                with _lock:
                    _forget_ended()
                    _children[child.pid] = child
        subprocess.Popen.__init__ = child_init
        if sys.platform == "win32":
            # Windows asyncio uses overlapped Winsock directly, bypassing socket.connect/send.
            from asyncio.windows_events import IocpProactor
            def proactor_io(original, name):
                @functools.wraps(original)
                def guarded(proactor, stream, *args, **kwargs):
                    address = None
                    if isinstance(stream, socket.socket):
                        if name == "connect":
                            address = args[0]
                        elif name == "sendto":
                            address = kwargs.get("addr", args[2] if len(args) > 2 else None)
                        else:
                            try:
                                address = stream.getpeername()
                            except OSError:
                                pass
                        if stays_here(address, fresh=name == "connect"):
                            if name in {"connect", "sendto"}:
                                with _socket_lock:
                                    _targets[stream] = address
                            return original(proactor, stream, *args, **kwargs)
                    with _lock:
                        if isinstance(stream, socket.socket):
                            address = None
                            if name == "connect":
                                address = args[0]
                            elif name == "sendto":
                                address = kwargs.get("addr", args[2] if len(args) > 2 else None)
                            if address is not None:
                                with _socket_lock:
                                    _targets[stream] = address
                                check_address(address)
                            elif enabled():
                                check_address(stream.getpeername())
                        return original(proactor, stream, *args, **kwargs)
                return guarded
            for name in ("connect", "send", "sendto", "sendfile"):
                setattr(IocpProactor, name, proactor_io(getattr(IocpProactor, name), name))
        _installed = True
