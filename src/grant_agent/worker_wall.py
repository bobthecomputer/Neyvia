"""Walled workers: a child that tests, proves or builds gets its own state folder, ports and a stripped environment.

Neyvia's service names its state folder and address in its own environment (NEYVIA_UI_STATE_ROOT,
NEYVIA_UI_BACKEND_URL, ...) and every child process inherits them. A test that runs in such a child and uses
the default state folder therefore writes into the live install: on 31 Oct that put test voice settings
into Paul's real dictation.json and a fake question into his Needs-you list. The functions here are the one
place that decides what a child must not inherit, so the spawn sites call this instead of each keeping its
own list.

Not walled on purpose: the agent chats Neyvia starts for the person (Codex, Claude Code). Their Neyvia tools
are meant to reach the live service.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request
from pathlib import Path

from .subprocess_utils import hidden_windows_subprocess_kwargs

# Names that point a child at the live install: its state folder, its address, its secrets, its current run.
_POINTERS = re.compile(
    r"^(NEYVIA|FLUXIO|NX)_.*(STATE_ROOT|BACKEND|BACKEND_URL|WORKSPACE_ROOT|HOST_ROOT|NAS_ROOT|MEMORY_SCOPE|PROOF_ROOT|"
    r"CONVERSATION_ID|RUN_ID|GOAL_ROOT|TASK_ID|TASK_TEXT|OWNER_COOKIE|MAIN_TREE|SESSION|TOKEN|SECRET|COOKIE|API_KEY|PASSWORD)(_FILE)?$")
_CREDENTIAL = re.compile(r"(API_KEY|SECRET|PASSWORD|TOKEN|COOKIE)$", re.I)
LIVE_PORT = 47881
PORT_BLOCK = (48910, 48990)  # walled services; the gate uses 48871-48889 and 49081-49089, lanes 48401-48406
MARK = "NEYVIA_WALLED"


def points_at_live(name: str, credentials: bool = False) -> bool:
    """A name that points at the live install; with ``credentials`` also any key, secret, password or cookie."""
    return bool(_POINTERS.match(name)) or (credentials and bool(_CREDENTIAL.search(name)))


def strip_live(env: dict | None = None, *, site: str = "", child_root: str | Path | None = None, log: bool = True,
               credentials: bool = False) -> dict:
    """A copy of ``env`` without anything that points at the live install. Marks the child as walled.

    Provider keys stay unless ``credentials`` is true: a real-model proof needs them, a test run or a build does not.

    ``site`` names the spawn point; one line per call goes to .neyvia/wall-log.jsonl of the state folder the
    parent used, so there is a durable record of which names each kind of child did not get.
    """
    source = dict(os.environ if env is None else env)
    removed = sorted(name for name in source if points_at_live(name, credentials))
    clean = {name: value for name, value in source.items() if name not in removed}
    clean[MARK] = "1"
    if log and removed:
        _log(source.get("NEYVIA_UI_STATE_ROOT"), site, removed, child_root)
    return clean


def walled_env(base: dict | None = None, *, state_root: str | Path, port: int | None = None, site: str = "") -> dict:
    """Stripped environment plus the child's own state folder (created) and, with ``port``, its own address."""
    root = Path(state_root).resolve()
    refuse_live(root)
    mark_walled(root)
    env = strip_live(base, site=site, child_root=root, credentials=True)
    env["NEYVIA_UI_STATE_ROOT"] = str(root)
    # Task memory otherwise lives in the user's home folder, shared with the live install (speed lane, 1 Nov): the child gets its own.
    env["NEYVIA_TASK_MEMORY_ROOT"] = str(root / ".neyvia" / "task-memory")
    if port:
        env["NEYVIA_UI_BACKEND_URL"] = f"http://127.0.0.1:{int(port)}"
    return env


def mark_walled(root: str | Path) -> Path:
    """Create the folder and mark it as a walled worker's own state, so state_root() never redirects it to the live one."""
    root = Path(root).resolve()
    refuse_live(root)
    marker = root / ".neyvia" / "walled-root"
    marker.parent.mkdir(parents=True, exist_ok=True)
    if not marker.is_file():
        marker.write_text("A walled worker's own state folder. Code given this folder keeps it." + chr(10), encoding="utf-8")
    return marker


def walled_id(root: str | Path) -> str:
    """What a walled service says on /health so a script can tell its own from any other; empty for a service in use."""
    root = Path(root).resolve()
    return hashlib.sha256(str(root).lower().encode()).hexdigest()[:16] if (root / ".neyvia" / "walled-root").is_file() else ""


def own_service(url: str | None, root: str | Path | None = None, timeout: float = 10) -> str:
    """The address of a script's own test service, once the service there has said it is one.

    Every script that starts the pack server or an adapter calls this first. 15 Dec: a first-calls run gave its pack
    server no address, the server fell back to the app in use, and the run's calls started a real helper there. So a
    missing address and the live port are refused before anything is sent, and the one thing then sent is a /health read.
    """
    if not url:
        raise ValueError("No address for the test service: set NEYVIA_UI_BACKEND_URL, or pass the one this script started. Nothing was sent.")
    parsed = urllib.parse.urlsplit(str(url))
    if parsed.hostname not in {"127.0.0.1", "localhost", "::1"} or not parsed.port:
        raise ValueError(f"{url} is not a service on this PC with a port of its own. Nothing was sent.")
    if parsed.port == LIVE_PORT:
        raise ValueError(f"Port {LIVE_PORT} is the Neyvia in use. Start a test service (worker_wall.start_service). Nothing was sent.")
    with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"{str(url).rstrip('/')}/health", timeout=timeout) as reply:
        said = str(json.loads(reply.read()).get("walled") or "")
    if not said or root is not None and said != walled_id(root):
        raise ValueError(f"The service on port {parsed.port} is not this script's own" + (f" (its state folder is not {Path(root).resolve()})" if said else
                         ": it does not run on a marked test folder (worker_wall.mark_walled)") + ". Only its health was read.")
    return str(url).rstrip("/")


def live_roots() -> set[Path]:
    """The state folders a walled child must never be given: the one this process runs on, the main tree's, and the controller's."""
    found = set()
    for name in ("NEYVIA_UI_STATE_ROOT", "NX_MAIN_TREE"):
        if os.environ.get(name):
            found.add(Path(os.environ[name]).resolve())
    found.add(Path(os.environ.get("NX_MAIN_TREE") or Path.home() / "Projects/Neyvia").resolve())
    return found


def refuse_live(root: Path) -> None:
    """A walled child needs a folder of its own: never the live one, nor the state folders inside it."""
    root = Path(root).resolve()
    for live in live_roots():
        if root in (live, live / ".neyvia", live / ".agent_control"):
            raise ValueError(f"{root} belongs to the running Neyvia; a walled worker needs a state folder of its own")


def leaks(env: dict, own_root: str | Path | None = None) -> list[str]:
    """Names in a child's environment that still point at the live install (empty means walled)."""
    own = str(Path(own_root).resolve()).lower() if own_root else None
    live = {str(path).lower() for path in live_roots()}
    out = []
    for name, value in env.items():
        text = str(value).lower()
        if name == "NEYVIA_UI_STATE_ROOT" and own and text == own:
            continue
        if name in {"NEYVIA_UI_BACKEND_URL", "NEYVIA_BACKEND"} and f":{LIVE_PORT}" not in text and name == "NEYVIA_UI_BACKEND_URL":
            continue
        if points_at_live(name, True) and name != MARK:
            if name in {"NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL", "NEYVIA_BACKEND"} or text in live or f":{LIVE_PORT}" in text or _CREDENTIAL.search(name):
                out.append(name)
    return sorted(out)


def free_ports(count: int = 2, block: tuple[int, int] = PORT_BLOCK) -> list[int]:
    """Ports nobody listens on in the walled block, so two workers never share one and none touches 47881."""
    ports = []
    for port in range(block[0], block[1] + 1):
        with socket.socket() as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                ports.append(port)
        if len(ports) == count:
            return ports
    raise RuntimeError("No free walled port is left; stop an unused walled service first")


def _log(parent_root, site, removed, child_root) -> None:
    if not parent_root:
        return
    main = Path(os.environ.get("NX_MAIN_TREE") or Path.home() / "Projects/Neyvia").resolve()
    if Path(parent_root).resolve() == main:
        # A shell that inherited the live tree as its state folder must not get a log line written into it (1 Nov).
        parent_root = Path(__file__).resolve().parents[2]
    try:
        path = Path(parent_root) / ".neyvia" / "wall-log.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "pid": os.getpid(), "site": site,
                                     "childStateRoot": str(child_root) if child_root else None, "notPassed": removed}) + "\n")
    except OSError:
        pass  # the record is a courtesy; a spawn must never fail because it could not be written


# ------------------------------------------------------------------ walled services

def _info_path(root: Path, name: str) -> Path:
    return Path(root) / ".neyvia" / f"walled-{name}.json"


def start_service(root: str | Path, *, name: str, static_root: str | Path, port: int | None = None,
                  python: str | None = None, timeout: float = 180) -> dict:
    """Start the web backend from ``root`` on its own state folder and port, hidden, with a stripped environment."""
    root = Path(root).resolve()
    port = port or free_ports(1)[0]
    if port == LIVE_PORT:
        raise ValueError("Port 47881 is the live Neyvia")
    env = walled_env(state_root=root, port=port, site="walled-service:" + name)
    env["PYTHONPATH"] = str(root / "src")
    log = open(root / ".neyvia" / f"walled-{name}.log", "ab")
    process = subprocess.Popen([python or sys.executable, "scripts/run_web_backend.py", "--host", "127.0.0.1", "--port", str(port),
                                "--root", str(root), "--skip-runtime-auto-update", "--static-root", str(static_root)],
                               cwd=root, env=env, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=os.name != "nt",
                               **hidden_windows_subprocess_kwargs(new_process_group=True))
    info = {"name": name, "pid": process.pid, "port": port, "root": str(root), "startedAt": time.time(), "leaks": leaks(env, root)}
    _info_path(root, name).write_text(json.dumps(info), encoding="utf-8")
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if json.loads(urllib.request.build_opener(urllib.request.ProxyHandler({})).open(f"http://127.0.0.1:{port}/api/health", timeout=3).read()).get("ok"):
                return {**info, "ok": True}
        except Exception:
            if process.poll() is not None:
                raise RuntimeError(f"The walled service exited; see {root / '.neyvia' / f'walled-{name}.log'}")
            time.sleep(2)
    raise RuntimeError(f"The walled service did not answer on {port} within {int(timeout)} s (pid {process.pid} left for you to stop)")


def stop_service(root: str | Path, name: str) -> dict:
    """Stop the walled service this folder started, by the PID it recorded and no other."""
    path = _info_path(Path(root).resolve(), name)
    if not path.is_file():
        return {"stopped": False, "reason": "no walled service recorded"}
    info = json.loads(path.read_text(encoding="utf-8"))
    from .chat_run_control import process_replaced
    if process_replaced(info["pid"], 0, info.get("startedAt")) is not False:
        path.unlink(missing_ok=True)  # it ended by itself, and another program may have its number now
        return {"stopped": False, "reason": "the recorded service is no longer running"}
    if os.name == "nt":
        code = subprocess.run(["taskkill", "/PID", str(info["pid"]), "/T", "/F"], capture_output=True,
                              **hidden_windows_subprocess_kwargs()).returncode
    else:
        from .process_tree import stop_tree
        if not stop_tree(int(info["pid"])):
            return {"stopped": False, "pid": info["pid"], "reason": "part of the service is still running; stop it again"}
        code = 0
    path.unlink(missing_ok=True)
    return {"stopped": True, "pid": info["pid"], "exit": code}
