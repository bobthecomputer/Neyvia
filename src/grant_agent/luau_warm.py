"""Warm luau-lsp: load Roblox's type definitions once, then type-check a Rojo project's Luau in about a second.

`luau-lsp analyze` reloads the 0.9 MB Roblox definitions file on every run, which costs 11-17 s on this PC before a
single line of game code is checked. roblox.project runs that check on every change, so the definitions load was most
of the time a build-and-check took. This module keeps one `luau-lsp lsp` per project folder alive behind a small
loopback daemon:

* the daemon binds 127.0.0.1 on a free port and records {pid, port, token} in ~/.neyvia/tools/roblox/luau-warm.json;
* `check(folder, files, ...)` posts the file list; the daemon opens or refreshes each file in the language server and
  pulls its diagnostics, formatted like `luau-lsp analyze --formatter=plain` so callers keep their parsing;
* a changed Rojo sourcemap (a script added, moved or removed) is announced with workspace/didChangeWatchedFiles and
  the server reloads it in place: 0.3 s instead of a 7-11 s restart, same findings as a fresh server;
* the daemon exits by itself after IDLE_SECONDS without a request, and stops its language servers with it.

No window opens (the processes are created without a console) and nothing listens beyond loopback. When anything
fails, `check` returns None and the caller runs the cold `luau-lsp analyze` as before.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .subprocess_utils import own_python_path

IDLE_SECONDS = 20 * 60
# Each project folder keeps its own ~0.4 GB language server. The daemon itself only idles out when nobody checks
# anything, which never happens while several game chats and their helper worktrees lint: on 7 Dec it held ten
# servers (3.5 GB, some unused for six hours) and the PC ran out of commit memory. A folder's server now stops after
# CLIENT_IDLE_SECONDS unused, and at most MAX_CLIENTS stay warm (least recently used goes first).
CLIENT_IDLE_SECONDS = 10 * 60
MAX_CLIENTS = 4
STATE = Path.home() / ".neyvia" / "tools" / "roblox" / "luau-warm.json"
SEVERITY = {1: "E", 2: "W", 3: "I", 4: "H"}


def _quiet() -> dict[str, Any]:
    if os.name == "nt":
        return {"creationflags": 0x08000000}  # CREATE_NO_WINDOW
    return {}


def _uri(path: Path) -> str:
    return path.resolve().as_uri()


class LspClient:
    """One `luau-lsp lsp --stdio` for one project folder, spoken to over JSON-RPC."""

    def __init__(self, root: Path, exe: Path, definitions: Path, sourcemap: Path | None):
        self.root = root
        self.sourcemap = sourcemap
        self.sourcemap_sha = _sha(sourcemap) if sourcemap and sourcemap.is_file() else ""
        self.proc = subprocess.Popen([str(exe), "lsp", "--stdio", f"--definitions=@roblox={definitions}"], cwd=root,
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, **_quiet())
        self.next_id = 0
        self.pending: dict[int, dict[str, Any]] = {}
        self.cond = threading.Condition()
        self.versions: dict[str, int] = {}
        self.texts: dict[str, str] = {}
        self.lock = threading.Lock()  # one check at a time per server
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        settings = self._settings()
        self.request("initialize", {
            "processId": os.getpid(),
            "rootUri": _uri(root),
            "workspaceFolders": [{"uri": _uri(root), "name": root.name}],
            "capabilities": {
                "textDocument": {"diagnostic": {"dynamicRegistration": False}, "publishDiagnostics": {}},
                "workspace": {"configuration": True, "workspaceFolders": True,
                              "didChangeWatchedFiles": {"dynamicRegistration": False}},
            },
            "initializationOptions": {},
        }, timeout=120)
        self.notify("initialized", {})
        self.notify("workspace/didChangeConfiguration", {"settings": settings})

    def _settings(self) -> dict[str, Any]:
        sourcemap = {"enabled": bool(self.sourcemap), "autogenerate": False}
        if self.sourcemap:
            try:
                sourcemap["sourcemapFile"] = str(self.sourcemap.relative_to(self.root)).replace("\\", "/")
            except ValueError:
                sourcemap["sourcemapFile"] = str(self.sourcemap)
        return {"luau-lsp": {"sourcemap": sourcemap, "platform": {"type": "roblox"},
                             "diagnostics": {"workspace": False}, "completion": {"enabled": False}}}

    # ---------------------------------------------------------------------------------------------- wire
    def _send(self, message: dict[str, Any]) -> None:
        body = json.dumps(message).encode("utf-8")
        assert self.proc.stdin is not None
        self.proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(body) + body)
        self.proc.stdin.flush()

    def _read(self) -> None:
        out = self.proc.stdout
        assert out is not None
        while True:
            length = 0
            while True:
                line = out.readline()
                if not line:
                    return
                line = line.strip()
                if not line:
                    break
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":")[1])
            if not length:
                continue
            message = json.loads(out.read(length).decode("utf-8", "replace"))
            if "id" in message and "method" in message:
                self._answer(message)
            elif "id" in message:
                with self.cond:
                    self.pending[int(message["id"])] = message
                    self.cond.notify_all()

    def _answer(self, message: dict[str, Any]) -> None:
        """Requests from the server: settings, capability registration, progress tokens."""
        method = message.get("method")
        result: Any = None
        if method == "workspace/configuration":
            items = (message.get("params") or {}).get("items") or []
            settings = self._settings()
            result = [settings.get(str(item.get("section") or "").split(".")[0], {}) for item in items]
        self._send({"jsonrpc": "2.0", "id": message["id"], "result": result})

    def request(self, method: str, params: dict[str, Any], timeout: float = 60) -> Any:
        with self.cond:
            self.next_id += 1
            rid = self.next_id
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.time() + timeout
        with self.cond:
            while rid not in self.pending:
                left = deadline - time.time()
                if left <= 0 or self.proc.poll() is not None:
                    raise TimeoutError(f"luau-lsp did not answer {method}")
                self.cond.wait(min(left, 0.5))
            reply = self.pending.pop(rid)
        if "error" in reply:
            raise RuntimeError(f"luau-lsp {method}: {reply['error']}")
        return reply.get("result")

    def notify(self, method: str, params: dict[str, Any]) -> None:
        self._send({"jsonrpc": "2.0", "method": method, "params": params})

    # ---------------------------------------------------------------------------------------------- check
    def check(self, files: list[Path]) -> list[str]:
        with self.lock:
            for path in files:
                uri = _uri(path)
                text = path.read_text(encoding="utf-8", errors="replace")
                if uri not in self.versions:
                    self.versions[uri] = 1
                    self.notify("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": "luau", "version": 1,
                                                                          "text": text}})
                elif self.texts.get(uri) != text:
                    self.versions[uri] += 1
                    self.notify("textDocument/didChange", {"textDocument": {"uri": uri, "version": self.versions[uri]},
                                                           "contentChanges": [{"text": text}]})
                self.texts[uri] = text
            lines: list[str] = []
            for path in files:
                result = self.request("textDocument/diagnostic", {"textDocument": {"uri": _uri(path)}}, timeout=120) or {}
                try:
                    rel = str(path.resolve().relative_to(self.root.resolve()))
                except ValueError:
                    rel = str(path)
                for item in result.get("items") or []:
                    start = (item.get("range") or {}).get("start") or {}
                    end = (item.get("range") or {}).get("end") or {}
                    severity = SEVERITY.get(int(item.get("severity") or 1), "E")
                    message = str(item.get("message") or "").replace("\n", " ")
                    lines.append(f"{rel}:{int(start.get('line', 0)) + 1}:{int(start.get('character', 0)) + 1}-"
                                 f"{int(end.get('character', 0)) + 1}: ({severity}) {message}")
            return lines

    def reload_sourcemap(self) -> None:
        """The Rojo sourcemap changed on disk: luau-lsp re-reads it when told the file changed."""
        if not self.sourcemap:
            return
        with self.lock:
            self.sourcemap_sha = _sha(self.sourcemap)
            self.notify("workspace/didChangeWatchedFiles", {"changes": [{"uri": _uri(self.sourcemap), "type": 2}]})

    def stop(self) -> None:
        try:
            self.request("shutdown", {}, timeout=5)
            self.notify("exit", {})
        except Exception:
            pass
        try:
            self.proc.wait(timeout=5)
        except Exception:
            self.proc.kill()


def _sha(path: Path | None) -> str:
    if not path or not path.is_file():
        return ""
    return hashlib.sha256(path.read_bytes()).hexdigest()


# -------------------------------------------------------------------------------------------------- daemon
class _Daemon:
    def __init__(self) -> None:
        self.clients: dict[str, LspClient] = {}
        self.lock = threading.Lock()
        self.last = time.time()
        self.token = secrets.token_hex(16)

    def client(self, root: Path, exe: Path, definitions: Path, sourcemap: Path | None) -> LspClient:
        key = str(root.resolve()).lower()
        with self.lock:
            current = self.clients.get(key)
            if current and current.proc.poll() is not None:
                current = None
            if current and current.sourcemap_sha != _sha(sourcemap):
                if sourcemap and current.sourcemap == sourcemap:
                    current.reload_sourcemap()
                else:
                    current.stop()
                    current = None
            if not current:
                self._evict(keep=MAX_CLIENTS - 1)
                current = LspClient(root, exe, definitions, sourcemap)
                self.clients[key] = current
            current.used = time.time()
            return current

    def _evict(self, keep: int = MAX_CLIENTS, idle: float | None = None) -> None:
        """Stop servers unused for `idle` seconds, then the least recently used beyond `keep`. Caller holds self.lock.

        A server in the middle of a check (its lock held) is never stopped; it is looked at again next time."""
        now = time.time()
        order = sorted(self.clients.items(), key=lambda item: getattr(item[1], "used", 0))
        excess = max(0, len(order) - keep)
        for index, (key, c) in enumerate(order):
            stale = c.proc.poll() is not None or (idle is not None and now - getattr(c, "used", 0) > idle)
            if not (stale or index < excess):
                continue
            if not c.lock.acquire(blocking=False):
                continue
            try:
                del self.clients[key]
                c.stop()
            finally:
                c.lock.release()

    def stop(self) -> None:
        for c in list(self.clients.values()):
            c.stop()


def serve() -> None:
    daemon = _Daemon()

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args: Any) -> None:  # quiet
            return

        def do_POST(self) -> None:  # noqa: N802
            if self.headers.get("X-Token") != daemon.token:
                self.send_response(403)
                self.end_headers()
                return
            daemon.last = time.time()
            try:
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
                root = Path(body["root"])
                sourcemap = Path(body["sourcemap"]) if body.get("sourcemap") else None
                started = time.time()
                c = daemon.client(root, Path(body["exe"]), Path(body["definitions"]), sourcemap)
                lines = c.check([Path(f) for f in body.get("files") or []])
                reply = {"ok": True, "lines": lines, "ms": int((time.time() - started) * 1000)}
            except Exception as exc:  # the caller falls back to the cold CLI
                reply = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            data = json.dumps(reply).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            daemon.last = time.time()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    STATE.parent.mkdir(parents=True, exist_ok=True)
    from .provider_state_io import write_private_text
    write_private_text(STATE, json.dumps({"pid": os.getpid(), "port": server.server_address[1], "token": daemon.token,
                                          "started": time.time()}))

    def idle() -> None:
        while time.time() - daemon.last < IDLE_SECONDS:
            time.sleep(15)
            with daemon.lock:
                daemon._evict(idle=CLIENT_IDLE_SECONDS)
        server.shutdown()

    threading.Thread(target=idle, daemon=True).start()
    try:
        server.serve_forever()
    finally:
        daemon.stop()
        try:
            if json.loads(STATE.read_text(encoding="utf-8")).get("pid") == os.getpid():
                STATE.unlink()
        except Exception:
            pass


# -------------------------------------------------------------------------------------------------- client
def _state() -> dict[str, Any] | None:
    try:
        return json.loads(STATE.read_text(encoding="utf-8"))
    except Exception:
        return None


def _post(state: dict[str, Any], payload: dict[str, Any], timeout: float) -> dict[str, Any]:
    req = urllib.request.Request(f"http://127.0.0.1:{state['port']}/check", data=json.dumps(payload).encode("utf-8"),
                                 headers={"Content-Type": "application/json", "X-Token": state["token"]}, method="POST")
    from .local_caller import open_local
    with open_local(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _start_daemon() -> dict[str, Any] | None:
    flags = 0
    if os.name == "nt":
        # no console window (DETACHED_PROCESS would make Windows ignore that and show one for a virtual environment's
        # Python); its own group, so it outlives the caller; out of the caller's job when the job allows it
        flags = 0x08000000 | 0x00000200 | 0x01000000
    env = dict(os.environ, PYTHONPATH=own_python_path())
    argv = [sys.executable, "-P", "-m", "grant_agent.luau_warm", "serve"]
    try:
        subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=flags)
    except OSError:
        if os.name != "nt":
            return None
        # a job that forbids breakaway: start without that flag
        subprocess.Popen(argv, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, creationflags=flags & ~0x01000000)
    deadline = time.time() + 10
    before = STATE.stat().st_mtime if STATE.is_file() else 0
    while time.time() < deadline:
        if STATE.is_file() and STATE.stat().st_mtime > before:
            return _state()
        time.sleep(0.1)
    return None


def check(root: Path, files: list[Path], *, exe: Path, definitions: Path, sourcemap: Path | None,
          timeout: float = 240) -> dict[str, Any] | None:
    """Diagnostics from the warm server: {"lines": [...], "ms": n, "warm": bool}, or None to fall back to the CLI."""
    payload = {"root": str(root), "files": [str(f) for f in files], "exe": str(exe), "definitions": str(definitions),
               "sourcemap": str(sourcemap) if sourcemap else None}
    state = _state()
    for attempt in range(2):
        if state:
            try:
                reply = _post(state, payload, timeout)
                if reply.get("ok"):
                    return {"lines": reply.get("lines") or [], "ms": reply.get("ms"), "warm": attempt == 0}
                return None
            except Exception:
                state = None
        if attempt == 0:
            state = _start_daemon()
    return None


def stop() -> bool:
    """Stop the daemon this module started (it records its own pid)."""
    state = _state()
    if not state:
        return False
    try:
        import psutil
        daemon = psutil.Process(int(state["pid"]))
        if "luau_warm" not in " ".join(daemon.cmdline()):
            return False  # the recorded pid was reused by something else: never stop it
        # Killing only the daemon left its language servers running with no owner (a hard kill skips its cleanup).
        for child in daemon.children(recursive=True):
            try:
                child.kill()
            except psutil.Error:
                pass
        daemon.kill()
    except Exception:
        return False
    try:
        STATE.unlink()
    except Exception:
        pass
    return True


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        serve()
