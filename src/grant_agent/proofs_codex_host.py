"""Codex host contract (connected_sessions/codex_host.py): a turn's running command survives a service restart.

A real ``codex app-server`` (the installed CLI, its own scratch CODEX_HOME) runs a turn for a real broker and
CodexAdapter in a stand-in service process. A loopback stand-in for the model API answers the turn with one
``exec_command`` (a PowerShell process that sleeps, then writes a file) and, once the command's output is back,
one final message, so no model or token is used. The stand-in service is stopped the way ``nx_promote.serve``
stops the live one (``taskkill /T /F`` on its tree); a second stand-in service then starts on the same root.
The Neyvia tool gateway and computer-use servers are left out of the scratch threads; nothing live is touched.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .state_recovery import database_address

CONTRACT = "codex.host.commands-survive-restart"
CONTRACTS = (CONTRACT,)
MODEL_PORT = 48472
SLEEP_SECONDS = 20
SRC = Path(__file__).resolve().parents[1]


def require(value, message):
    if not value:
        raise AssertionError(f"{CONTRACT}: {message}")


def _codex_argv(port: int) -> list[str]:
    from .connected_sessions.codex_rpc import resolve_command
    argv = resolve_command()
    require(argv, "the Codex CLI is not installed")
    at = argv.index("app-server") + 1
    provider = f'model_providers.nxstand={{name="stand-in",base_url="http://127.0.0.1:{port}/v1",wire_api="responses",requires_openai_auth=false}}'
    return [*argv[:at], "-c", 'model_provider="nxstand"', "-c", 'model="stand-in"', "-c", provider, *argv[at:]]


def _model_server(port: int, work: Path):
    """The model API, scripted: run one long command, then say 'finished' once its output came back."""
    requests = []

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _reply(self, status, kind, data):
            self.send_response(status)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._reply(200, "application/json", json.dumps({"data": [], "models": []}).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            requests.append(self.path)
            n = len(requests)
            answered = any(isinstance(item, dict) and item.get("type") == "function_call_output" for item in body.get("input") or [])
            if answered:
                item = {"type": "message", "role": "assistant", "id": f"msg_{n}", "content": [{"type": "output_text", "text": "finished"}]}
            else:
                marker = str(body.get("input"))
                folder = work / ("second" if "second run" in marker else "first")
                command = (f"Set-Content -LiteralPath '{folder / 'started.txt'}' -Value $PID; Start-Sleep -Seconds {SLEEP_SECONDS}; "
                           f"Set-Content -LiteralPath '{folder / 'done.txt'}' -Value done") if os.name == "nt" else (
                           f"echo $$ > '{folder / 'started.txt'}'; sleep {SLEEP_SECONDS}; echo done > '{folder / 'done.txt'}'")
                item = {"type": "function_call", "id": f"fc_{n}", "call_id": f"call_{n}", "name": "exec_command",
                        "arguments": json.dumps({"cmd": command, "yield_time_ms": 30000 + SLEEP_SECONDS * 1000})}
            events = [{"type": "response.created", "response": {"id": f"resp_{n}"}},
                      {"type": "response.output_item.done", "item": item},
                      {"type": "response.completed", "response": {"id": f"resp_{n}", "usage": {
                          "input_tokens": 1, "output_tokens": 1, "total_tokens": 2}}}]
            self._reply(200, "text/event-stream", "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode())

    server = ThreadingHTTPServer(("127.0.0.1", port), Model)
    threading.Thread(target=server.serve_forever, daemon=True, name="codex-host-model").start()
    return server, requests


def _service(root: str, work: str, port: int, phase: str, label: str) -> None:
    """A stand-in Neyvia service: the real broker and Codex adapter on a scratch root. 'start' sends one turn and then
    serves until it is killed; 'follow' only starts (the broker picks up turns that outlived the last service)."""
    import logging
    from unittest import mock
    from . import cua_launch, neyvia_missions
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    from .connected_sessions.broker import ConnectedBroker
    from .connected_sessions.codex import CodexAdapter
    with mock.patch.object(cua_launch, "codex_config", lambda *a, **k: {}), \
            mock.patch.object(neyvia_missions, "chat_gateway_config", lambda *a, **k: {}):
        adapter = CodexAdapter(state_root=root, command=_codex_argv(port), detached=True, list_ttl=0)
        broker = ConnectedBroker(Path(root), adapters={"codex": adapter}, load_defaults=False, autostart=False, list_ttl=0)
        if phase == "start":
            broker.new("codex", str(Path(work) / label), f"Run the {label} run's long command.", f"survive-{label}",
                       {"permissionMode": "full"})
        while True:
            time.sleep(1)


def _spawn(base: Path, root: Path, work: Path, port: int, phase: str, label: str, home: Path) -> subprocess.Popen:
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    code = (f"import sys; sys.path.insert(0, {str(SRC)!r}); from grant_agent.proofs_codex_host import _service; "
            f"_service({str(root)!r}, {str(work)!r}, {port}, {phase!r}, {label!r})")
    env = {**os.environ, "CODEX_HOME": str(home), "NEYVIA_CODEX_DETACHED": "1", "PYTHONPATH": str(SRC)}
    log = open(base / f"service-{label}-{phase}.log", "ab")
    # '--root' as the live service has it: nx_promote reads the broker database through the owner's command line.
    return subprocess.Popen([sys.executable, "-c", code, "--root", str(root)], cwd=str(SRC.parent), env=env, stdout=log,
                            stderr=log, stdin=subprocess.DEVNULL, **hidden_windows_subprocess_kwargs(new_process_group=True))


def _run_row(database: Path, label: str) -> dict:
    if not database.is_file():
        return {}
    with sqlite3.connect(database_address(database.resolve()), uri=True, timeout=5) as db:
        rows = [(state, pid, data) for state, pid, data in db.execute(
            "SELECT state, pid, data FROM connected_session_runs WHERE run_id=?", (f"survive-{label}",))]
    if not rows:
        return {}
    state, pid, data = rows[0]
    return {"state": state, "pid": pid, **{k: v for k, v in json.loads(data).items() if k in ("detachedHost", "error", "sessionId")}}


def _wait(predicate, seconds: float, what: str):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(0.5)
    raise AssertionError(f"{CONTRACT}: timed out after {seconds:.0f} s waiting for {what() if callable(what) else what}")


def _command_started(service: subprocess.Popen, log: Path, folder: Path):
    """The number the turn's command wrote; a service that ended before that says why at once."""
    path = folder / "started.txt"
    written = path.read_text(encoding="utf-8-sig").strip() if path.is_file() else ""
    if not written and service.poll() is not None:
        said = log.read_text(encoding="utf-8", errors="replace").strip().splitlines()
        raise AssertionError(f"{CONTRACT}: the service ended before the turn's command started: {said[-1] if said else service.returncode}")
    return written


def _stop_tree(pid: int) -> None:
    """What nx_promote._stop does to the live service."""
    if os.name != "nt":
        import psutil
        try:
            tree = [psutil.Process(pid)]
            tree += tree[0].children(recursive=True)
        except psutil.Error:
            return  # it is gone
        for process in tree:
            try:
                process.kill()
            except psutil.Error:
                pass
        return
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=30, **hidden_windows_subprocess_kwargs())


class _Windows:
    """Every visible top-level window owned by a process of this proof (services, app-server, commands)."""

    def __init__(self):
        self.seen, self.pids, self._stop = [], set(), threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True, name="codex-host-windows")

    def watch(self, *pids):
        self.pids.update(pid for pid in pids if pid)

    def _tree(self):
        import psutil
        found = set()
        for pid in list(self.pids):
            try:
                process = psutil.Process(pid)
                found.add(pid)
                found.update(child.pid for child in process.children(recursive=True))
            except psutil.Error:
                continue
        return found

    def _watch(self):
        if os.name != "nt":
            return
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        while not self._stop.wait(0.4):
            owners = self._tree()
            if not owners:
                continue
            visible = []

            def each(hwnd, _):
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if pid.value in owners and user32.IsWindowVisible(hwnd):
                    visible.append(pid.value)
                return True
            user32.EnumWindows(ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)(each), 0)
            self.seen.extend(visible)

    def __enter__(self):
        if os.name == "nt":  # only there does a program without a window of its own open one
            self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        if self._thread.is_alive():
            self._thread.join(3)


def _host_of(root: Path, home: Path, port: int):
    from .connected_sessions.codex_host import CodexHost, base_dir
    host = CodexHost(root)
    key = host._key(_codex_argv(port), {"CODEX_HOME": str(home)})
    try:
        host.record = json.loads((base_dir() / f"{key}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        host.record = {}
    return host, key


def _survive_procedure(base: Path) -> dict:
    import psutil
    from . import neyvia_apply
    from .proof_ports import proof_port
    nx_promote = neyvia_apply._promote(SRC.parent)
    port = proof_port(MODEL_PORT)
    root, work, home = base / "root", base / "work", base / "home"
    for folder in (root, work / "first", work / "second", home):
        folder.mkdir(parents=True, exist_ok=True)
    database = root / ".agent_control" / "connected_chats.sqlite3"
    _codex_argv(port)
    model, requests = _model_server(port, work)
    started: list[subprocess.Popen] = []
    observed: dict = {}
    host = None
    try:
        with _Windows() as windows:
            # 1. Service A starts a turn; Codex runs the long command for it.
            first = _spawn(base, root, work, port, "start", "first", home)
            started.append(first)
            windows.watch(first.pid)
            command_pid = int(_wait(lambda: _command_started(first, base / "service-first-start.log", work / "first"), 120,
                                    lambda: f"the turn's command to start (run: {_run_row(database, 'first')})"))
            windows.watch(command_pid)
            host, key = _host_of(root, home, port)
            require(host.alive(), f"the app-server runs detached with a record and a socket: {host.record}")
            windows.watch(host.server_pid)
            server = psutil.Process(host.server_pid)
            require(first.pid not in {p.pid for p in server.parents()}, "the app-server is outside the service's process tree")
            require(host.server_pid in {p.pid for p in psutil.Process(command_pid).parents()},
                    "the command runs under the detached app-server")
            row = _run_row(database, "first")
            require(row.get("state") == "running" and row.get("detachedHost") is True and row.get("pid") == first.pid,
                    f"the run is recorded as running on the detached host, owned by service A: {row}")
            # 2. The restart neither waits for nor stops this chat: it is not an active turn to nx_promote, and Apply update
            # sorts it as surviving (not stopped and resumed).
            require(nx_promote._active_turn_children(first.pid) == [], "nx_promote.serve does not wait for a surviving turn")
            chats = neyvia_apply.working_chats(root)
            require([c.get("survives") for c in chats] == [True], f"Apply update keeps the chat running through the restart: {chats}")
            # 3. The restart: service A's whole tree is killed, as nx_promote.serve does.
            _stop_tree(first.pid)
            _wait(lambda: first.poll() is not None, 20, "service A to stop")
            require(psutil.pid_exists(command_pid) and host.alive(), "the command and the app-server outlive service A")
            require(not (work / "first" / "done.txt").exists(), "the command was still running when service A stopped")
            observed["afterRestart"] = {"commandAlive": True, "serviceStopped": first.returncode}
            # 4. Service B starts on the same root, follows the same run to its end.
            follow = _spawn(base, root, work, port, "follow", "first", home)
            started.append(follow)
            windows.watch(follow.pid)
            owned = _wait(lambda: (lambda r: r if r.get("pid") == follow.pid else None)(_run_row(database, "first")), 90,
                          "service B to take the run over")
            observed["takenOver"] = owned
            final = _wait(lambda: (lambda r: r if r.get("state") not in ("queued", "running", "waiting_approval", "waiting_input")
                                   else None)(_run_row(database, "first")), SLEEP_SECONDS + 90, "the followed turn to end")
            require(final.get("state") == "completed" and not final.get("error"), f"the followed turn completes cleanly: {final}")
            require((work / "first" / "done.txt").read_text(encoding="utf-8-sig").strip() == "done",
                    "the command ran to its end and wrote its result")
            require(len(requests) >= 2, f"the command's output reached the model after the restart: {requests}")
            observed["followed"] = final
            # 5. The failure path: when the app-server dies with the service, the next service ends the run as
            # interrupted (with a reason) instead of leaving it working forever.
            _stop_tree(follow.pid)
            second = _spawn(base, root, work, port, "start", "second", home)
            started.append(second)
            windows.watch(second.pid)
            _wait(lambda: _command_started(second, base / "service-second-start.log", work / "second"), 120, "the second turn's command to start")
            host, _ = _host_of(root, home, port)
            windows.watch(host.server_pid)
            _stop_tree(second.pid)
            host.stop()
            again = _spawn(base, root, work, port, "follow", "second", home)
            started.append(again)
            windows.watch(again.pid)
            lost = _wait(lambda: (lambda r: r if r.get("state") not in ("queued", "running") else None)(_run_row(database, "second")),
                         120, "the run on the stopped app-server to end")
            require(lost.get("state") == "interrupted" and lost.get("error"), f"a turn whose app-server is gone ends as interrupted: {lost}")
            observed["hostGone"] = lost
        require(not windows.seen, f"no window appeared for the services, the app-server or the commands: {sorted(set(windows.seen))}")
        observed["windows"] = 0
        return observed
    finally:
        for process in started:
            if process.poll() is None:
                _stop_tree(process.pid)
        try:
            host, key = _host_of(root, home, port)
            host.stop()
            from .connected_sessions.codex_host import base_dir
            for _ in range(20):  # the stopped app-server lets go of its socket folder a moment later
                shutil.rmtree(base_dir() / key, ignore_errors=True)
                if not (base_dir() / key).exists():
                    break
                time.sleep(0.5)
            for leftover in base_dir().glob(f"{key}.*"):
                leftover.unlink(missing_ok=True)
        except Exception:  # noqa: BLE001 - cleanup only
            pass
        model.shutdown()
        model.server_close()


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-codex-host-")).resolve() / "codex-host"
    cases = []
    if wants(CONTRACT):
        shutil.rmtree(base, ignore_errors=True)
        base.mkdir(parents=True)
        cases.append({"id": CONTRACT, "contracts": [CONTRACT], "ok": True, "observed": _survive_procedure(base)})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "the installed Codex CLI's real app-server (scratch CODEX_HOME), real brokers and Codex adapters in "
                        "stand-in service processes killed by tree like nx_promote.serve, a loopback stand-in model API, real "
                        "shell commands; no live service, chat, model or token"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
