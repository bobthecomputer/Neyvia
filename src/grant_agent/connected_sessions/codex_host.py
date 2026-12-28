"""A Codex app-server that outlives the Neyvia service.

A service restart (Apply update, ``nx_promote.serve`` stopping the service's process tree) used to end
``codex app-server --stdio`` with the service, and every command Codex was running for a turn with it.
Here the app-server is started once, hidden and outside the service's process tree, listening on a socket
in a folder only this user can open (Codex refuses any other). Each service talks to it through
``codex app-server proxy``, a child it may lose; ``ProxyProcess`` makes that look like the stdio process
``codex_rpc.AppServerConnection`` always drove. While no service is connected, turns and their commands keep
running; the next service resumes the thread and follows the turn to its end (``CodexAdapter.reattach``).

Run as a script (``pythonw -I codex_host.py launch SPEC``) it is the windowless launcher the service starts
through WMI, so the app-server's parent is gone and no job or tree of the service contains it.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Iterator, Sequence

START_WAIT_SECONDS = 30.0
HANDSHAKE_SECONDS = 15.0
FRAGMENT = 1 << 20  # the app-server accepts up to 16 MiB unfragmented; image turns can be larger
# One message from the app-server. The largest real one so far was a page of 262 MB (15 Dec); a broken program that never
# ends its message filled the computer's memory. Claude's reader has a limit too, a smaller one: it gets no such pages.
MESSAGE_BYTES = 384 << 20


class MessageTooLong(Exception):
    """The program goes on with one message past what this computer should have to hold."""


def whole_lines(stream: Any) -> Iterator[Any]:
    """The lines of a program's output, none longer than ``MESSAGE_BYTES``. ``ProxyProcess`` hands over whole messages."""
    if not hasattr(stream, "readline"):
        yield from stream or ()
        return
    while line := stream.readline(MESSAGE_BYTES):
        if len(line) >= MESSAGE_BYTES and line[-1:] not in ("\n", b"\n"):
            line = None
            raise MessageTooLong
        yield line
        line = None  # the wait for the next one holds nothing of this one


def lines_or_stop(process: Any, agent: str, refused: list[str]) -> Iterator[Any]:
    """``whole_lines`` of a program Neyvia started itself. One that goes past the limit is stopped, and ``refused`` then
    holds the sentence for the person."""
    try:
        yield from whole_lines(process.stdout)
    except MessageTooLong:
        from ..subprocess_utils import stop_owned_process
        from .codex_rpc import OutputTooLarge
        stop_owned_process(process)
        refused.append(str(OutputTooLarge(agent)))


_UPGRADE = (b"GET / HTTP/1.1\r\nHost: localhost\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            b"Sec-WebSocket-Key: bmV5dmlhLWNvZGV4LWhvc3Q=\r\nSec-WebSocket-Version: 13\r\n\r\n")


IN_SERVICE = False  # set by scripts/run_web_backend.py: only the Neyvia service keeps a detached app-server


def enabled() -> bool:
    """Detached in the service (whose app-server is reused by the next one); a plain child everywhere else, so a
    script or a command a chat runs never leaves an app-server behind. NEYVIA_CODEX_DETACHED=0/1 overrides."""
    configured = str(os.environ.get("NEYVIA_CODEX_DETACHED") or "").strip().lower()
    if configured:
        return configured not in {"0", "false", "no", "off"}
    return IN_SERVICE


SOCKET_PATH_MAX = 100  # AF_UNIX paths are limited to 108 bytes (SUN_LEN)


def _profile() -> Path:
    """The user's real profile folder, also when HOME/USERPROFILE point elsewhere (proof workers redirect them)."""
    if os.name == "nt":
        import ctypes
        import uuid
        from ctypes import wintypes
        guid = uuid.UUID("5E6C858F-0E22-4760-9AFE-EA3317B67173")  # FOLDERID_Profile
        buffer = ctypes.c_wchar_p()
        known = (ctypes.c_byte * 16).from_buffer_copy(guid.bytes_le)
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(known), 0, wintypes.HANDLE(0), ctypes.byref(buffer)) == 0:
            try:
                return Path(buffer.value)
            finally:
                ctypes.windll.ole32.CoTaskMemFree(buffer)
    return Path.home()


def base_dir() -> Path:
    # In the user's profile, like Codex's own control socket: under %LOCALAPPDATA% (whose inherited ACL carries
    # sandbox and app-container entries) the socket is created but every connect fails with WSAEINVAL.
    configured = os.environ.get("NEYVIA_CODEX_HOST_DIR")
    return Path(configured) if configured else _profile() / ".neyvia-codex-host"


def _split(argv: Sequence[str]) -> tuple[list[str], list[str]]:
    """(launcher up to ``app-server``, the server's own options without the stdio transport)."""
    items = list(argv)
    at = items.index("app-server")
    return items[:at + 1], [item for item in items[at + 1:] if item not in ("--stdio", "--listen", "stdio://")]


def _present(path: str | Path) -> bool:
    """Whether the socket file exists. On Windows stat, lstat and Path.exists() fail on an AF_UNIX socket file
    (WinError 1920) even while it is listening, so look in its folder instead."""
    path = Path(path)
    try:
        return path.name in os.listdir(path.parent)
    except OSError:
        return False


def _hidden() -> dict[str, Any]:
    if os.name != "nt":
        return {"start_new_session": True}
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    info.wShowWindow = 0
    return {"creationflags": subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP, "startupinfo": info}


def signin_identity(home: str | None = None) -> str | None:
    """Which sign-in Codex's own file holds, as a short digest: it stays the same while Codex renews that sign-in. "none" when
    there is no such file (signed out, or kept in the system's key store), None when the file cannot be read just now."""
    path = Path(home or os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "auth.json"
    try:
        saved = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return "none"
    except (OSError, ValueError):
        return None  # Codex may be writing it
    if not isinstance(saved, dict):
        return None
    tokens = saved.get("tokens") if isinstance(saved.get("tokens"), dict) else {}
    key = saved.get("OPENAI_API_KEY")
    person = ""  # one workspace account can have several people
    try:
        import base64
        claims = str(tokens.get("id_token") or "").split(".")[1]
        person = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4))).get("sub")
    except (IndexError, ValueError, AttributeError):
        pass
    mode = saved.get("auth_mode") or ("apikey" if key else "chatgpt")
    return hashlib.sha256(json.dumps([str(mode).lower(), key, tokens.get("account_id"), person]).encode()).hexdigest()[:16]


class HostedServer:
    """The running app-server itself, for whoever has to know whether it still runs. No Popen: a launcher started it."""

    def __init__(self, record: dict[str, Any]) -> None:
        self.pid, self._record = int(record["pid"]), record

    def poll(self) -> int | None:
        return None if CodexHost._running(self._record) else 0


class CodexHost:
    """One detached app-server per Neyvia root and Codex command; shared by every connection to it."""

    def __init__(self, state_root: Path) -> None:
        self.state_root = Path(state_root)
        self._lock = threading.Lock()
        self.record: dict[str, Any] = {}
        self._retired = False
        self._retire_lock = threading.Lock()

    def _key(self, argv: Sequence[str], env: dict[str, str]) -> str:
        identity = json.dumps([str(self.state_root).casefold(), list(argv), env.get("CODEX_HOME") or ""])
        return hashlib.sha256(identity.encode()).hexdigest()[:12]

    @staticmethod
    def _running(record: dict[str, Any]) -> bool:
        try:
            import psutil
            process = psutil.Process(int(record.get("pid") or 0))
            return process.is_running() and str(record["key"]) in " ".join(process.cmdline())
        except (ImportError, ValueError, KeyError, OSError):
            return False
        except Exception:  # noqa: BLE001 - psutil.Error: gone or not ours
            return False

    def alive(self) -> bool:
        return bool(self.record) and self._running(self.record) and _present(self.record["socket"])

    @property
    def server_pid(self) -> int | None:
        return int(self.record["pid"]) if self.record else None

    def ensure(self, argv: Sequence[str], env: dict[str, str]) -> dict[str, Any]:
        """The running app-server for this command, started detached and hidden when none is."""
        key = self._key(argv, env)
        folder = base_dir()
        path = folder / f"{key}.json"
        if not self._retired:
            self._retired = True
            try:
                retire_orphans(keep=key)
            except Exception:  # noqa: BLE001 - tidying never blocks a chat
                pass
        with self._lock:
            try:
                record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                record = {}
            if record.get("key") == key and self._running(record) and _present(record["socket"]):
                self.record = record
                return record
            # Its logs are this person's: closed to other accounts from the start. (Windows would also shut out Codex's sandbox.)
            folder.mkdir(mode=0o777 if os.name == "nt" else 0o700, parents=True, exist_ok=True)
            socket = folder / key / "s"  # Codex creates the folder itself, private to this user
            if len(str(socket)) > SOCKET_PATH_MAX:
                raise OSError(f"The Codex socket path is too long for a Unix socket: {socket}")
            if _present(socket):
                try:
                    socket.unlink()  # left by a server that is gone
                except OSError:
                    pass
            launcher, options = _split(argv)
            command = [*launcher, *options, "--listen", f"unix://{socket}"]
            spec = {"key": key, "socket": str(socket), "argv": command, "env": dict(env), "cwd": str(folder),
                    "log": str(folder / f"{key}.log"), "record": str(path), "signIn": signin_identity(env.get("CODEX_HOME"))}
            path.unlink(missing_ok=True)
            started = time.monotonic()
            if os.name == "nt":
                _launch_detached(folder, spec)
            elif sys.platform != "darwin" or not _launch_apart(folder, spec):
                _launch(spec)
            while time.monotonic() - started < START_WAIT_SECONDS:
                try:
                    record = json.loads(path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    record = {}
                if record and not self._running(record) and time.monotonic() - started > 2:
                    break
                if record and _present(socket):
                    self.record = record
                    return record
                time.sleep(0.1)
            detail = ""
            try:
                detail = Path(spec["log"]).read_text(encoding="utf-8", errors="replace").strip()[-400:]
            except OSError:
                pass
            raise OSError(f"Codex app-server did not start listening. {detail}".strip())

    def connect(self, argv: Sequence[str], env: dict[str, str], options: dict[str, Any]) -> "ProxyProcess":
        record = self.ensure(argv, env)
        launcher, _ = _split(argv)
        kwargs = {key: value for key, value in options.items() if key in ("creationflags", "startupinfo", "start_new_session")}
        proxy = ProxyProcess([*launcher, "proxy", "--sock", record["socket"]], env, kwargs, server_pid=int(record["pid"]))
        proxy.hosted = HostedServer(dict(record))
        return proxy

    def signed_in_as(self, identity: str | None) -> None:
        """The running server took another sign-in by itself; a later service reads that here."""
        with self._lock:
            if not self.record or self.record.get("signIn") == identity:
                return
            self.record["signIn"] = identity
            path = Path(self.record["record"])
            try:
                temporary = Path(str(path) + ".tmp")
                temporary.write_text(json.dumps(self.record), encoding="utf-8")
                os.replace(temporary, path)
            except OSError:
                pass  # at worst Codex starts again once more than needed

    def retire_draining(self, pid: int, grace: float) -> None:
        """End the server ``pid``, which was told to quit: it takes no chat until its running turns end.

        It gets ``grace`` seconds to finish by itself. Then a second quit signal makes Codex stop at once together with
        the commands it started; ``stop`` is the last resort, since it gives them no time to finish."""
        with self._retire_lock:
            with self._lock:
                record = dict(self.record)
            if int(record.get("pid") or 0) != pid:
                return  # another request replaced it meanwhile
            deadline = time.monotonic() + grace
            while self._running(record) and time.monotonic() < deadline:
                time.sleep(0.25)
            if self._running(record) and os.name != "nt":
                import signal
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
                deadline = time.monotonic() + 10.0
                while self._running(record) and time.monotonic() < deadline:
                    time.sleep(0.1)
            if self._running(record):
                self.stop()

    def stop(self) -> None:
        """Stop the app-server and everything it runs (a wedged server, an idle one, a CLI update)."""
        with self._lock:
            record, self.record = self.record, {}
        if not record or not self._running(record):
            return
        pid = int(record["pid"])
        if os.name == "nt":
            from ..subprocess_utils import hidden_windows_subprocess_kwargs
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10, check=False,
                           **hidden_windows_subprocess_kwargs())
        else:
            from ..process_tree import stop_tree
            stop_tree(pid)  # _running has just read this server's own key in its command line
        try:
            Path(record["record"]).unlink(missing_ok=True)
        except (OSError, KeyError):
            pass


def servers_at_work() -> bool:
    """Whether a detached app-server that a Neyvia of this person started still runs. It works on without Neyvia."""
    for path in base_dir().glob("*.json"):
        try:
            if not path.name.endswith(".spec.json") and CodexHost._running(json.loads(path.read_text(encoding="utf-8"))):
                return True
        except (OSError, ValueError, AttributeError):
            continue
    return False


ORPHAN_IDLE_SECONDS = 30 * 60


def retire_orphans(*, keep: str = "", idle_seconds: float = ORPHAN_IDLE_SECONDS) -> list[dict[str, Any]]:
    """Stop detached app-servers nobody can use any more, and return what was stopped.

    Each Neyvia root (a scratch service, a worktree, a bench) gets its own app-server, and nothing ended them when that
    service went away, so they piled up (15 on 25 Oct 2026, the oldest five days old). One is an orphan only when all
    hold: no ``app-server proxy`` is connected to its socket, it runs no command (no child process besides Codex's own
    code-mode host), and its log has been quiet for ``idle_seconds``. A server a service still uses, or one finishing
    a turn while no service is connected, is left alone."""
    try:
        import psutil
    except ImportError:
        return []
    folder = base_dir()
    connected: set[str] = set()
    for process in psutil.process_iter(["cmdline"]):
        try:
            line = [str(part) for part in process.info.get("cmdline") or []]
        except Exception:  # noqa: BLE001 - a process that went away
            continue
        if "proxy" in line and "--sock" in line and line.index("--sock") + 1 < len(line):
            connected.add(str(Path(line[line.index("--sock") + 1])).casefold())
    retired = []
    now = time.time()
    for path in sorted(folder.glob("*.json")):
        if path.name.endswith(".spec.json"):
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            key, pid, socket = str(record["key"]), int(record["pid"]), str(record["socket"])
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if key == keep or str(Path(socket)).casefold() in connected:
            continue
        log = folder / f"{key}.log"
        try:
            if now - log.stat().st_mtime < idle_seconds:
                continue
        except OSError:
            pass
        if not CodexHost._running(record):
            path.unlink(missing_ok=True)
            continue
        try:
            server = psutil.Process(pid)
            own = {child.pid for child in server.children() if child.name().casefold() in {"codex.exe", "codex"}}
            working = [child for child in server.children(recursive=True) if child.pid not in own
                       and child.name().casefold() not in {"codex-code-mode-host.exe", "codex-code-mode-host", "conhost.exe"}]
        except Exception:  # noqa: BLE001 - gone between checks
            continue
        if working:
            continue
        host = CodexHost(folder)
        host.record = record
        host.stop()
        retired.append({"key": key, "pid": pid, "startedAt": record.get("startedAt")})
    return retired


def _launch_detached(folder: Path, spec: dict[str, Any]) -> None:
    """Start the launcher through WMI: no window, and no process tree or job of the service holds it."""
    from ..subprocess_utils import hidden_windows_subprocess_kwargs, powershell_quoted as quote
    spec_path = folder / f"{spec['key']}.spec.json"
    spec_path.write_text(json.dumps(spec), encoding="utf-8")
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    command = subprocess.list2cmdline([str(windowless if windowless.is_file() else python), "-I", str(Path(__file__).resolve()),
                                       "launch", str(spec_path)])
    launch = ("$s = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0}; "
              f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{CommandLine={quote(command)}; "
              f"CurrentDirectory={quote(folder)}; ProcessStartupInformation=$s}}; "
              "if ($r.ReturnValue -ne 0) { throw \"Win32_Process.Create returned $($r.ReturnValue)\" }; $r.ProcessId")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", launch], capture_output=True, text=True, encoding="utf-8", errors="console",
                            timeout=60, **hidden_windows_subprocess_kwargs())
    if result.returncode or not result.stdout.strip().isdigit():
        spec_path.unlink(missing_ok=True)
        raise OSError(f"Codex app-server could not be started detached: {(result.stderr or result.stdout).strip()[:400]}")


def _launch_apart(folder: Path, spec: dict[str, Any]) -> bool:
    """macOS: start the launcher through launchd, so the server is in no group of Neyvia's. False when launchd refuses.

    Force Quit in the Dock signals every program of the app's group (its coalition), however detached: on 23 Dec it told
    Codex to shut down in the middle of a Persistent turn. A coalition is inherited and only launchd makes a new one.
    The job exists for the start alone: nothing is installed, and it never starts again by itself."""
    import plistlib
    label, domain = f"com.neyvia.codex-host.{spec['key']}", f"gui/{os.getuid()}"
    spec_path, job_path = folder / f"{spec['key']}.spec.json", folder / f"{spec['key']}.plist"
    record = Path(spec["record"])

    def launchctl(*args: str) -> int:
        return subprocess.run(["/bin/launchctl", *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=15).returncode

    started = False
    try:
        for path, data in ((spec_path, json.dumps(spec).encode("utf-8")), (job_path, plistlib.dumps({
                "Label": label, "RunAtLoad": True, "AbandonProcessGroup": True,
                "ProcessType": "Interactive",  # launchd slows other jobs down
                "ProgramArguments": [sys.executable, "-IB", str(Path(__file__).resolve()), "launch", str(spec_path)]}))):
            path.unlink(missing_ok=True)
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as file:  # the environment
                file.write(data)
        launchctl("bootout", f"{domain}/{label}")  # one left by a start that was cut off
        if launchctl("bootstrap", domain, str(job_path)) == 0:
            deadline = time.monotonic() + 10.0
            while not record.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    finally:
        try:
            launchctl("bootout", f"{domain}/{label}")  # ends the launcher, never the server it started
        except (OSError, subprocess.SubprocessError):
            pass
        started = record.exists()
        for path in (spec_path, job_path):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
    return started


def _spawn_for_itself(argv: Sequence[str], cwd: str, env: dict[str, str], log: int) -> int:
    """macOS: start ``argv`` in its own session as the app its own folder permissions are asked for. Returns its pid.

    macOS charges what a process opens to the app that started it, for as long as it lives. This server outlives
    Neyvia, so after an update its commands still asked as the previous Neyvia build. macOS keeps one answer per app
    and an unsigned build counts as another app, so the two builds cancelled each other's approval and the person was
    asked for Documents again every few seconds (23 Dec). Codex is signed by its maker, so its own approval stays."""
    import ctypes
    import signal
    libc = ctypes.CDLL(None)
    disclaim = libc.responsibility_spawnattrs_setdisclaim  # AttributeError where macOS lacks it: the caller falls back
    attributes, actions, pid = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_int()

    def check(code: int) -> None:
        if code:
            raise OSError(code, os.strerror(code))

    text = lambda values: (ctypes.c_char_p * (len(values) + 1))(*map(os.fsencode, values), None)
    check(libc.posix_spawnattr_init(ctypes.byref(attributes)))
    try:
        check(libc.posix_spawn_file_actions_init(ctypes.byref(actions)))
        try:
            defaults = ctypes.c_uint32(1 << (signal.SIGPIPE - 1))  # Python ignores SIGPIPE; its children must not
            check(libc.posix_spawnattr_setsigdefault(ctypes.byref(attributes), ctypes.byref(defaults)))
            # SETSIGDEF | SETSID | CLOEXEC_DEFAULT: only the three streams below reach the server
            check(libc.posix_spawnattr_setflags(ctypes.byref(attributes), ctypes.c_short(0x0004 | 0x0400 | 0x4000)))
            check(disclaim(ctypes.byref(attributes), 1))
            check(libc.posix_spawn_file_actions_addopen(ctypes.byref(actions), 0, b"/dev/null", os.O_RDONLY, 0))
            for stream in (1, 2):
                check(libc.posix_spawn_file_actions_adddup2(ctypes.byref(actions), log, stream))
            check(libc.posix_spawn_file_actions_addchdir_np(ctypes.byref(actions), os.fsencode(cwd)))
            check(libc.posix_spawnp(ctypes.byref(pid), os.fsencode(argv[0]), ctypes.byref(actions), ctypes.byref(attributes),
                                    text(list(argv)), text([f"{key}={value}" for key, value in env.items()])))
        finally:
            libc.posix_spawn_file_actions_destroy(ctypes.byref(actions))
    finally:
        libc.posix_spawnattr_destroy(ctypes.byref(attributes))

    def reap() -> None:
        try:
            os.waitpid(pid.value, 0)
        except OSError:
            pass
    threading.Thread(target=reap, daemon=True, name="codex-host-reaper").start()
    return pid.value


def _launch(spec: dict[str, Any]) -> None:
    """Start the app-server hidden with the service's environment, record it, and return (the launcher then exits)."""
    with open(spec["log"], "ab") as log:
        started = None
        if sys.platform == "darwin":
            try:
                started = _spawn_for_itself(spec["argv"], spec["cwd"], spec["env"], log.fileno())
            except (OSError, AttributeError, ValueError, TypeError) as error:
                log.write(f"Codex could not start under its own name, so it runs under Neyvia's: {error}\n".encode())
                log.flush()
        if started is None:
            started = subprocess.Popen(spec["argv"], cwd=spec["cwd"], env=spec["env"], stdin=subprocess.DEVNULL, stdout=log,
                                       stderr=log, **_hidden()).pid
    record = {"key": spec["key"], "pid": started, "socket": spec["socket"], "record": spec["record"],
              "startedAt": time.time(), "argv": spec["argv"], "signIn": spec.get("signIn")}
    temporary = Path(spec["record"] + ".tmp")
    temporary.write_text(json.dumps(record), encoding="utf-8")
    os.replace(temporary, spec["record"])


class _Writer:
    """``stdin`` of the stdio protocol: each flushed line goes out as one WebSocket text message."""

    def __init__(self, owner: "ProxyProcess") -> None:
        self._owner, self._buffer = owner, ""

    def write(self, text: str) -> int:
        self._buffer += text
        return len(text)

    def flush(self) -> None:
        *lines, self._buffer = self._buffer.split("\n")
        for line in lines:
            if line:
                self._owner.send(line.encode("utf-8"))

    def close(self) -> None:
        try:
            self._owner.send(b"", 8)
        except (OSError, ValueError):
            pass
        try:
            self._owner.process.stdin.close()
        except (OSError, ValueError):
            pass


class ProxyProcess:
    """``codex app-server proxy`` with WebSocket framing hidden: line-delimited JSON on ``stdin``/``stdout``.

    ``pid`` is the proxy (the service's own child); ``server_pid`` the detached app-server whose processes
    hold Codex's thread locks."""

    def __init__(self, argv: list[str], env: dict[str, str], options: dict[str, Any], *, server_pid: int) -> None:
        self.process = subprocess.Popen(argv, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                        **options)
        self.pid, self.server_pid = self.process.pid, server_pid
        self._send_lock = threading.Lock()
        self.stdin = _Writer(self)
        self.stderr = io.TextIOWrapper(self.process.stderr, encoding="utf-8", errors="replace")
        status: list[bytes] = []

        def handshake() -> None:
            head = b""
            while not head.endswith(b"\r\n\r\n") and len(head) < 8192:
                byte = self.process.stdout.read(1)
                if not byte:
                    break
                head += byte
            status.append(head)

        self.process.stdin.write(_UPGRADE)
        self.process.stdin.flush()
        reader = threading.Thread(target=handshake, daemon=True, name="codex-proxy-handshake")
        reader.start()
        reader.join(HANDSHAKE_SECONDS)
        if not status or b" 101 " not in status[0].split(b"\r\n", 1)[0]:
            self.kill()
            raise OSError("The Codex app-server did not accept the connection.")
        self.stdout = self._messages()

    @property
    def returncode(self) -> int | None:
        return self.process.returncode

    def poll(self) -> int | None:
        return self.process.poll()

    def wait(self, timeout: float | None = None) -> int:
        return self.process.wait(timeout)

    def kill(self) -> None:
        try:
            self.process.kill()
        except OSError:
            pass

    def send(self, data: bytes, opcode: int = 1) -> None:
        chunks = [data[at:at + FRAGMENT] for at in range(0, len(data), FRAGMENT)] or [b""]
        with self._send_lock:
            for n, chunk in enumerate(chunks):
                first, last = n == 0, n == len(chunks) - 1
                size, mask = len(chunk), os.urandom(4)
                head = bytes([(0x80 if last else 0) | (opcode if first else 0)])
                head += (bytes([0x80 | size]) if size < 126 else bytes([0x80 | 126]) + struct.pack(">H", size) if size < 65536
                         else bytes([0x80 | 127]) + struct.pack(">Q", size))
                key = (mask * (size // 4 + 1))[:size]
                body = (int.from_bytes(chunk, "big") ^ int.from_bytes(key, "big")).to_bytes(size, "big") if size else b""
                self.process.stdin.write(head + mask + body)
            self.process.stdin.flush()

    def _messages(self):
        read = self.process.stdout.read
        message = payload = b""
        try:
            while True:
                head = read(2)
                if len(head) < 2:
                    return
                opcode, size = head[0] & 0x0F, head[1] & 0x7F
                if size == 126:
                    size = struct.unpack(">H", read(2))[0]
                elif size == 127:
                    size = struct.unpack(">Q", read(8))[0]
                if size + len(message) > MESSAGE_BYTES:
                    message = payload = b""
                    raise MessageTooLong
                if head[1] & 0x80:
                    read(4)  # a server never masks; tolerate it anyway
                payload = read(size) if size else b""
                if opcode == 8:
                    return
                if opcode == 9:
                    try:
                        self.send(payload, 10)
                    except (OSError, ValueError):
                        return
                    continue
                if opcode == 10:
                    continue
                message = message + payload if message else payload
                if head[0] & 0x80:
                    # Nothing of a message is held while waiting for the next one: a long turn's page is one message
                    # of 262 MB, and it stayed in memory as bytes, as text and as objects until Codex spoke again (15 Dec).
                    text, message, payload = message.decode("utf-8", "replace"), b"", b""
                    yield text
                    text = ""
        except (OSError, ValueError):
            return
        finally:
            self.process.stdout.close()


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "launch":
    spec_file = Path(sys.argv[2])
    loaded = json.loads(spec_file.read_text(encoding="utf-8"))
    spec_file.unlink(missing_ok=True)  # it carries the service's environment
    _launch(loaded)
