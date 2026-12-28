"""The ``python.kernel`` native tool: a persistent Python kernel per chat session (after Prime Agent).

The kernel is a detached process (kernel_repl.py) reachable on 127.0.0.1 with a token recorded in
``.agent_control/kernel/<session>.json``, so every tool host of the same session (native runtime turns, the
Neyvia MCP server behind Codex or Claude Code) talks to the same state. Cells run with top-level await,
output is captured, a trailing expression is shown, images (``show()``, matplotlib, page screenshots) come back
as artifact paths. Sub-agent requests from inside the kernel (``agent()``) are served here through the live
Neyvia service. Like ``terminal.exec`` the tool needs Full access: it runs arbitrary code on this PC.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import secrets
import threading
import socket
import subprocess
import sys
import time

from .fading_memory import scope_slug
from .provider_state_io import write_private_text
from .subprocess_utils import background_creationflags, own_python_path

READY_TIMEOUT = 40
QUEUE_WAIT = 3600  # a queued cell waits for the kernel's "started" event; a dead kernel closes the socket instead
MAX_OUTPUT = 65_536
TERMINAL_STATES = {"completed", "failed", "interrupted", "cancelled"}


class KernelClient:
    def __init__(self, root, session):
        self.root = Path(root).resolve()
        self.session = scope_slug(session or "default")
        self.dir = self.root / ".agent_control" / "kernel"
        self.state_path = self.dir / f"{self.session}.json"
        self.out_dir = self.dir / self.session
        self.restarted = False

    # ---------------------------------------------------------------- lifecycle
    def token_path(self):
        """The kernel's bearer token lives in the user's profile, not in the workspace the model can read."""
        digest = hashlib.sha256(f"{self.root}|{self.session}".encode("utf-8")).hexdigest()[:16]
        return Path.home() / ".neyvia" / "kernel" / f"{self.session[:40]}-{digest}.token"

    def _token(self):
        try:
            return self.token_path().read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _state(self):
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) and data.get("port") and data.get("pid") else None
        except (OSError, ValueError):
            return None

    def _connect(self, state, timeout=10):
        connection = socket.create_connection(("127.0.0.1", int(state["port"])), timeout=timeout)
        connection.sendall((json.dumps({"token": self._token()}) + "\n").encode("utf-8"))
        return connection

    class _Lock:
        """One lifecycle operation (ping/spawn/kill) per session at a time, across tool-host processes."""

        def __init__(self, path):
            path.parent.mkdir(parents=True, exist_ok=True)
            self.handle = open(path, "a")

        def __enter__(self):
            if os.name == "nt":
                import msvcrt
                deadline = time.time() + 60
                while True:
                    try:
                        msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
                        return self
                    except OSError:
                        if time.time() > deadline:
                            raise
                        time.sleep(0.1)
            import fcntl
            fcntl.flock(self.handle, fcntl.LOCK_EX)
            return self

        def __exit__(self, *_):
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
            self.handle.close()

    def _lock(self):
        return self._Lock(self.dir / f"{self.session}.lock")

    def _ping(self, state):
        try:
            with self._connect(state, timeout=3) as connection:
                return self._exchange(connection, {"id": "ping", "op": "ping"}, timeout=5).get("pong") is True
        except (OSError, ValueError):
            return False

    @staticmethod
    def _listen_port():
        """0 (any free port) normally. Inside a proof or gate worker, whose audit hook admits only its assigned loopback
        ports, the kernel must listen on one of those, or this host could never connect to it: the highest assigned
        port with nothing listening, so the fixture ports at the bottom of the block stay free."""
        ports = []
        block = os.environ.get("NEYVIA_GATE_ASSIGNED_PORTS", "")
        if "-" in block:
            try:
                first, last = map(int, block.split("-"))
                ports = list(range(first, last + 1))
            except ValueError:
                ports = []
        if not ports and os.environ.get("NEYVIA_PROOF_ALLOWED_PORTS"):
            try:
                ports = [int(port) for port in json.loads(os.environ["NEYVIA_PROOF_ALLOWED_PORTS"])]
            except (TypeError, ValueError):
                ports = []
        for port in sorted(set(ports), reverse=True):
            probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                probe.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
            finally:
                probe.close()
        if ports:
            raise RuntimeError("Every assigned proof port is in use; the Python kernel has no admitted port to listen on")
        return 0

    def spawn(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        self.out_dir.mkdir(parents=True, exist_ok=True)
        token = secrets.token_hex(16)
        token_file = self.token_path()  # outside the workspace: workspace.read must never hand the token to a model
        token_file.parent.mkdir(parents=True, exist_ok=True)
        write_private_text(token_file, token)  # with it anyone on this computer could run code as this person
        log = open(self.dir / f"{self.session}.log", "ab")
        from .saved_keys import without
        env = {**without(os.environ), "PYTHONPATH": own_python_path(),
               "PYTHONUTF8": "1", "NEYVIA_KERNEL_SESSION": self.session}
        # Its own hidden console. DETACHED_PROCESS makes Windows ignore CREATE_NO_WINDOW, and the Python a virtual
        # environment's launcher then starts opens a window of its own that ends the kernel when it is closed.
        flags = background_creationflags()
        process = subprocess.Popen([sys.executable, "-X", "utf8", "-P", "-m", "grant_agent.kernel_repl", "--root", str(self.root), "--session", self.session,
                                    "--token-file", str(token_file), "--out-dir", str(self.out_dir), "--port", str(self._listen_port())],
                                   cwd=str(self.root), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=log,
                                   creationflags=flags, start_new_session=os.name != "nt")
        first = {}

        def read_ready():  # a pipe read has no timeout of its own; the join below bounds it
            first["line"] = process.stdout.readline().decode("utf-8", errors="replace").strip()
        reader = threading.Thread(target=read_ready, daemon=True)
        reader.start()
        reader.join(READY_TIMEOUT)
        try:
            ready = json.loads(first.get("line") or "")
            if not (isinstance(ready, dict) and ready.get("ready") and ready.get("port") and ready.get("pid")):
                raise ValueError("not ready")
        except ValueError:
            self._terminate(process.pid)
            raise RuntimeError("The Python kernel did not start within %d s; see %s" % (READY_TIMEOUT, self.dir / f"{self.session}.log")) from None
        process.stdout.close()  # the kernel says nothing more here
        state = {"pid": ready["pid"], "port": ready["port"], "started": time.time(), "root": str(self.root), "session": self.session}
        temporary = self.state_path.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(state), encoding="utf-8")
        os.replace(temporary, self.state_path)
        return state

    def ensure(self):
        with self._lock():  # two hosts of one chat arriving together get the same kernel, not two
            state = self._state()
            if state and self._ping(state):
                return state
            if state:
                self.restarted = True
                self._kill(state)
            return self.spawn()

    def _owned(self, pid):
        """True only when the pid is a kernel of this session: a reused pid must never be killed."""
        try:
            import psutil
            arguments = psutil.Process(int(pid)).cmdline()
        except ImportError:
            return True  # no way to look: keep the previous behaviour on platforms without psutil
        except (psutil.Error, OSError, ValueError):
            return False
        return any("kernel_repl" in part for part in arguments) and self.session in arguments

    def _terminate(self, pid):
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            else:
                from .process_tree import stop_tree
                stop_tree(int(pid))
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    @staticmethod
    def _children(pid):
        try:
            import psutil
            return psutil.Process(int(pid)).children(recursive=True)
        except ImportError:
            return []
        except (psutil.Error, OSError, ValueError):
            return []

    @staticmethod
    def _end_left(pid, children=()):
        """End what the cells left running once the kernel itself has ended: a server, a training run. Only for a kernel
        this call has just seen alive; the number in an old state file says nothing about who has it today."""
        from .chat_run_control import process_started_at
        if os.name != "nt" and process_started_at(pid) is None:
            from .process_tree import stop_tree
            stop_tree(int(pid))  # the group keeps the kernel's number while one of its programs runs
        for child in children:
            try:
                child.kill()  # psutil refuses a number that has another program by now
            except Exception:  # noqa: BLE001 - it has ended, or may not be stopped
                pass

    def _kill_if_current(self, state):
        """Cleanup after a failed call: only the kernel this call talked to, and only if nobody replaced it since."""
        with self._lock():
            current = self._state()
            if current is None or current.get("pid") == state.get("pid"):
                self._kill(state)
                self._end_left(state.get("pid"))

    def _kill(self, state):
        if self._owned(state.get("pid")):
            self._terminate(state["pid"])
        for path in (self.state_path, self.token_path()):
            try:
                path.unlink()
            except OSError:
                pass

    def reset(self):
        with self._lock():
            state = self._state()
            if state:
                ours = self._owned(state["pid"])
                children = self._children(state["pid"]) if ours else []
                try:
                    with self._connect(state, timeout=3) as connection:
                        self._exchange(connection, {"id": "bye", "op": "shutdown"}, timeout=5)
                except (OSError, ValueError):
                    pass
                for _ in range(40):  # the kernel closes its browser on its worker thread, then exits
                    if not self._owned(state["pid"]):
                        break
                    time.sleep(0.25)
                self._kill(state)
                if ours:
                    self._end_left(state["pid"], children)
        return {"ok": True, "status": "reset", "session": self.session}

    def status(self):
        """Is this session's kernel running, and which cells has that very process run (state reuse is checkable)."""
        state = self._state()
        alive = bool(state and self._ping(state))
        pid = state.get("pid") if state else None
        cells = [row for row in self._cells() if pid is not None and row.get("pid") == pid]
        return {"ok": True, "session": self.session, "alive": alive, "pid": pid,
                "started": state.get("started") if state else None, "outputDir": str(self.out_dir),
                "cells": len(cells), "lastCell": cells[-1] if cells else None}

    # ---------------------------------------------------------------- cell ledger (what each kernel process ran)
    def cells_path(self):
        return self.dir / f"{self.session}.cells.jsonl"

    def _cells(self, limit=200):
        try:
            lines = self.cells_path().read_text(encoding="utf-8").rstrip("\n").split("\n")[-limit:]
        except OSError:
            return []
        rows = []
        for line in lines:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows

    def _record_cell(self, result):
        """Append the cell's outcome (not its code or output text) under the kernel pid that ran it."""
        row = {"at": time.time(), "cell": result.get("cell"), "pid": (result.get("kernel") or {}).get("pid"),
               "ok": bool(result.get("ok")), "status": result.get("status"), "ms": result.get("ms"),
               "result": None if result.get("result") is None else str(result["result"])[:2000],
               "error": (result.get("error") or {}).get("ename") if isinstance(result.get("error"), dict) else None,
               "lost": bool((result.get("kernel") or {}).get("lost"))}
        try:
            self.dir.mkdir(parents=True, exist_ok=True)
            with self.cells_path().open("a", encoding="utf-8") as ledger:
                ledger.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass  # the cell ran; a ledger that cannot be written only loses observability

    # ---------------------------------------------------------------- requests
    def _exchange(self, connection, request, *, timeout, on_host=None):
        # A cell may wait behind another host's cell: the deadline applies from the kernel's "started" event,
        # not from the moment the request was queued.
        connection.settimeout(QUEUE_WAIT if request.get("op") == "exec" else timeout)
        connection.sendall((json.dumps(request, ensure_ascii=False) + "\n").encode("utf-8"))
        reader = connection.makefile("r", encoding="utf-8")
        streams = {"stdout": [], "stderr": []}
        for line in reader:
            line = line.strip()
            if not line:
                continue
            event = json.loads(line)
            if event.get("started"):
                connection.settimeout(timeout)
                continue
            if event.get("stream") in streams:
                streams[event["stream"]].append(event.get("text", ""))
                continue
            if event.get("host"):
                value = on_host(event["host"]) if on_host else {"ok": False, "error": "This tool host cannot serve kernel requests."}
                connection.sendall((json.dumps({"op": "host_reply", "request": event["host"]["request"], "value": value}, ensure_ascii=False) + "\n").encode("utf-8"))
                continue
            if event.get("done"):
                return event
        raise OSError("The kernel closed the connection before the cell finished.")

    def execute(self, code, *, timeout=120, on_host=None):
        state = self.ensure()
        started = time.perf_counter()
        try:
            with self._connect(state, timeout=timeout + 15) as connection:
                event = self._exchange(connection, {"id": f"cell-{int(time.time() * 1000)}", "op": "exec", "code": code, "timeout": timeout},
                                       timeout=timeout + 15, on_host=on_host)
        except (OSError, ValueError) as exc:
            self._kill_if_current(state)
            self.restarted = True
            lost = {"ok": False, "status": "failed", "error": {"ename": type(exc).__name__, "evalue": str(exc), "traceback": ""},
                    "stdout": "", "stderr": "", "result": None, "images": [], "kernel": {"session": self.session, "pid": state.get("pid"), "restarted": self.restarted, "lost": True},
                    "message": "The kernel connection failed; its state is lost. The next call starts a fresh kernel.", "ms": round((time.perf_counter() - started) * 1000)}
            self._record_cell(lost)
            return lost
        if event.get("restartRequired"):
            self._kill_if_current(state)
            self.restarted = True
        result = {"ok": bool(event.get("ok")), "status": "completed" if event.get("ok") else "failed",
                  "stdout": _cap(event.get("stdout", "")), "stderr": _cap(event.get("stderr", "")), "result": event.get("result"),
                  "error": event.get("error"), "images": [str(p) for p in event.get("images", [])], "cell": event.get("cell"),
                  "ms": event.get("ms"), "artifacts": [str(p) for p in event.get("images", []) if str(p).lower().endswith((".png", ".jpg", ".jpeg"))],
                  "kernel": {"session": self.session, "pid": state.get("pid"), "restarted": self.restarted, "outputDir": str(self.out_dir)}}
        if event.get("restartRequired"):
            result["notice"] = ("The cell exceeded its timeout and the kernel was stopped; its state is lost and the next call "
                                "starts a fresh kernel.")
        elif self.restarted:
            result["notice"] = ("The Python kernel was restarted: variables, imports and open resources from before are gone; "
                                "recreate them before use.")
            self.restarted = False
        self._record_cell(result)
        return result


def _cap(text):
    text = str(text or "")
    return text if len(text) <= MAX_OUTPUT else text[:MAX_OUTPUT] + f"\n[... truncated at {MAX_OUTPUT} chars ...]"


# -------------------------------------------------------------------- sub-agents through the live service

def service_post(path, value, *, opener=None, timeout=60):
    import http.cookiejar
    import urllib.request
    from .connected_sessions.forward import service_port
    port = service_port()
    base = f"http://127.0.0.1:{port}"
    if opener is None:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    request = urllib.request.Request(base + path, data=json.dumps(value).encode("utf-8"), headers={"Content-Type": "application/json"})
    with opener.open(request, timeout=timeout) as response:
        return json.load(response), opener


def host_requests(root):
    """Serve ``agent()`` / ``agents()`` from the kernel: start a connected chat and wait for its reply."""
    from urllib.error import HTTPError
    root = Path(root).resolve()

    def backend(opener, command, payload):
        try:
            answer, _ = service_post("/api/backend", {"command": command, "payload": payload}, opener=opener)
        except HTTPError as refused:  # the service says why, for example that the person has to allow it first
            try:
                answer = json.load(refused)
            except ValueError:
                raise refused from None
        if isinstance(answer, dict) and answer.get("ok") is False:
            raise RuntimeError(str(answer.get("error") or answer.get("message") or "backend refused"))
        return answer.get("data", answer) if isinstance(answer, dict) else answer

    def handle(request):
        kind = request.get("kind")
        try:
            _, opener = service_post("/api/auth/local-session", {})
            if kind == "agent.spawn":
                folder = request.get("folder") or str(root)
                options = {"permissionMode": request.get("permissionMode") or "read-only",
                           "parentSessionId": request.get("parentSessionId")}
                if request.get("model"):
                    options["model"] = request["model"]
                run = backend(opener, "connected_session_new_command", {"app": request.get("app") or "neyvia", "cwd": folder,
                                                                         "message": request.get("prompt") or "", "requestId": "kernel-" + secrets.token_hex(6),
                                                                         "options": options})
                return {"ok": True, "runId": run.get("runId"), "sessionId": run.get("sessionId"), "state": run.get("state")}
            if kind == "agent.wait":
                deadline = time.time() + float(request.get("timeout") or 900)
                run_id, session_id, cursor, state = request.get("runId"), request.get("sessionId"), None, None
                while time.time() < deadline:
                    polled = backend(opener, "connected_events_poll_command", {"cursor": cursor, "waitSeconds": 20})
                    cursor = polled.get("cursor")
                    for event in polled.get("events", []):
                        if event.get("type") == "run.state" and event.get("runId") == run_id:
                            state = event.get("state")
                            session_id = session_id or event.get("sessionId")
                    if state in TERMINAL_STATES:
                        break
                reply = ""
                if session_id:
                    page = backend(opener, "connected_session_read_command", {"id": session_id, "limit": 50})
                    for item in (page.get("items") or []):
                        if item.get("kind") == "assistant":
                            reply = str((item.get("data") or {}).get("text") or "")
                return {"ok": state == "completed", "runId": run_id, "sessionId": session_id, "state": state or "timeout", "reply": reply[:60_000]}
            return {"ok": False, "error": f"Unknown kernel host request {kind!r}."}
        except Exception as exc:  # the kernel cell must see the failure, not hang
            return {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:500]}

    return handle


# -------------------------------------------------------------------- native tool

def tool_spec(spec_type):
    return spec_type(
        name="python.kernel", category="runtime", mutability_class="external_action", risk_level="high",
        requires_approval=True, parallel_safe=False, capabilities=("python.kernel", "terminal.exec"),
        aliases=("python repl", "run python", "persistent python", "ipython", "render page", "measure contrast", "web design audit"),
        description=("Run Python in a persistent kernel for this chat: variables, imports and objects survive across calls and "
                     "turns; top-level await works; the trailing expression is shown; print output is returned (64 KiB cap). "
                     "Preloaded: page(url_or_file_or_html, width=, height=) renders in headless Chromium with .screenshot(), "
                     ".layout(selector), .contrast() (WCAG issues with selectors and colours), .overflow(), .audit(), .set_css(css), "
                     ".click/.type/.evaluate; contrast_ratio(fg, bg); image_diff(a, b, out); show(path) attaches an image; "
                     "bash(cmd); agent(prompt, app='neyvia' (default)|'codex'|'claude-code', folder=, wait=True) runs a child chat as a function and "
                     "agents([...]) runs several in parallel. Screenshots are saved under .agent_control/kernel/<session>/ and "
                     "returned as artifacts to view. Needs Full access, like terminal.exec. reset: true discards the kernel state."),
        input_schema={"type": "object", "additionalProperties": False,
                      "properties": {"code": {"type": "string", "maxLength": 200_000},
                                     "timeout": {"type": "integer", "minimum": 1, "maximum": 900},
                                     "reset": {"type": "boolean"}, "status": {"type": "boolean"},
                                     "session": {"type": "string", "maxLength": 160}},
                      "required": []})


def status_tool_spec(spec_type):
    """Read-only twin of ``python.kernel status: true``: no code runs, no kernel starts, no approval needed."""
    return spec_type(
        name="python.kernel.status", category="runtime", mutability_class="read", risk_level="low",
        requires_approval=False, parallel_safe=True, capabilities=("python.kernel",),
        aliases=("kernel status", "python kernel state"),
        description=("Read a chat's persistent Python kernel without running code: whether it is alive, its process id, "
                     "and how many cells that very process has run with the last cell's outcome (ok, result repr, error name). "
                     "Never starts, resets or runs the kernel."),
        input_schema={"type": "object", "additionalProperties": False,
                      "properties": {"session": {"type": "string", "maxLength": 160}}, "required": []})


def status_handler(registry):
    def run(args):
        session = args.get("session") or os.environ.get("NEYVIA_KERNEL_SESSION") or "default"
        return KernelClient(registry.root, session).status()
    return run


def handler(registry):
    def run(args):
        session = args.get("session") or os.environ.get("NEYVIA_KERNEL_SESSION") or "default"
        client = KernelClient(registry.root, session)
        if args.get("reset"):
            outcome = client.reset()
            if not args.get("code"):
                return outcome
        if args.get("status") and not args.get("code"):
            return client.status()
        if not args.get("code"):
            raise ValueError("Give code to run, or status: true / reset: true.")
        return client.execute(str(args["code"]), timeout=int(args.get("timeout") or 120), on_host=host_requests(registry.root))
    return run
