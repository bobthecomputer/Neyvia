"""Neyvia's persistent Python kernel process (after Prime Agent's REPL; no Jupyter).

One process per chat session, listening on 127.0.0.1 with a token. State (a real ``__main__`` module) persists
across tool calls, turns and tool-host processes: the Neyvia MCP server for Codex or Claude Code and the native
runtime both reconnect to the same kernel through ``.agent_control/kernel/<session>.json``. Each cell runs with
top-level ``await`` allowed, its trailing expression is shown like a REPL, output is captured per cell, and
helpers from ``grant_agent.kernel_helpers`` (page rendering, layout and contrast measurement, sub-agents as
functions) are preloaded. Protocol: one JSON object per line, request ``{"id","op","code","timeout"}``, events
``{"id","stream","text"}`` and ``{"id","host",...}`` (a request to the tool host), final ``{"id","done":true,...}``.
"""
from __future__ import annotations

import ast
import contextlib
import ctypes
import inspect
import io
import json
import linecache
import os
import socket
import sys
import threading
import time
import traceback
import types

MAX_STREAM = 65_536
MAX_REPR = 20_000
MAX_FRAME = 4 * 1024 * 1024  # one JSON request line (code is capped at 200k chars by the tool schema)
IDLE_SECONDS = 4 * 3600


class _Writer(io.TextIOBase):
    """Captures a cell's stream; forwards chunks as events so long cells report progress."""

    def __init__(self, kernel, name):
        self.kernel, self.name = kernel, name
        self.buffer = []
        self.size = 0

    def writable(self):
        return True

    def write(self, text):
        if not text:
            return 0
        text = str(text)
        if self.size < MAX_STREAM:
            keep = text[:MAX_STREAM - self.size]
            self.buffer.append(keep)
            self.size += len(keep)
            self.kernel.event({"stream": self.name, "text": keep})
        elif not getattr(self, "_marked", False):
            self._marked = True
            self.buffer.append(f"\n[... {self.name} truncated at {MAX_STREAM} chars ...]")
        return len(text)

    def flush(self):
        return None

    def value(self):
        return "".join(self.buffer)


class Kernel:
    def __init__(self, root, session, out_dir):
        self.root, self.session, self.out_dir = root, session, out_dir
        self.module = types.ModuleType("__main__")
        self.module.__dict__.update({"__name__": "__main__", "__builtins__": __builtins__, "__file__": "<neyvia-kernel>"})
        sys.modules["__main__"] = self.module
        self.cells = 0
        self.current_id = None
        self.connection = None
        self.lock = threading.Lock()
        self.started = time.time()
        self.host_replies = {}
        self.host_event = threading.Condition()
        # One persistent worker thread runs every cell: Playwright and asyncio loops are thread-affine, so the
        # state a cell creates must be used from the same thread by the next cell.
        self.queue = __import__("queue").Queue()
        self.worker = threading.Thread(target=self._work, name="neyvia-kernel-worker", daemon=True)
        self.worker.start()

    def _work(self):
        while True:
            code, identity, connection, box, done, started = self.queue.get()
            self.connection, self.current_id = connection, identity
            started.set()
            self.event({"started": True})  # the client's own deadline starts here, not while the cell was queued
            try:
                box.update(self.execute(code, identity))
            except BaseException as exc:  # pragma: no cover - execute() already catches; keep the worker alive
                box.update({"ok": False, "stdout": "", "stderr": "", "result": None, "images": [], "cell": self.cells,
                            "error": {"ename": type(exc).__name__, "evalue": str(exc), "traceback": ""}})
            finally:
                self.connection, self.current_id = None, None
                done.set()

    def submit(self, code, identity, timeout, connection=None):
        """Run a cell on the worker; returns (outcome, finished). An unfinished cell was interrupted but may still run."""
        box, done, started = {}, threading.Event(), threading.Event()
        self.queue.put((code, identity, connection, box, done, started))
        started.wait()  # queue time is not run time: the timeout starts when this cell begins
        if done.wait(timeout):
            return box, True
        interrupt(self.worker)
        if done.wait(3):
            return box, True
        return box, False

    # ------------------------------------------------------------ transport
    def event(self, payload):
        connection = self.connection
        if connection is None:
            return
        line = json.dumps({"id": self.current_id, **payload}, ensure_ascii=False) + "\n"
        with self.lock:
            try:
                connection.sendall(line.encode("utf-8"))
            except OSError:
                pass

    def host_request(self, kind, payload, timeout=900):
        """Ask the tool host (the process that issued this cell) for something, e.g. to spawn a sub-agent."""
        identity = f"h{self.cells}-{int(time.time() * 1000)}"
        self.event({"host": {"request": identity, "kind": kind, **payload}})
        deadline = time.time() + timeout
        with self.host_event:
            while identity not in self.host_replies:
                remaining = deadline - time.time()
                if remaining <= 0:
                    raise TimeoutError(f"The tool host did not answer {kind} within {timeout} s.")
                self.host_event.wait(min(remaining, 5))
            return self.host_replies.pop(identity)

    def deliver_host_reply(self, identity, value):
        with self.host_event:
            self.host_replies[identity] = value
            self.host_event.notify_all()

    # ------------------------------------------------------------ execution
    def _compile(self, code, name):
        tree = ast.parse(code, filename=name, mode="exec")
        flags = ast.PyCF_ALLOW_TOP_LEVEL_AWAIT
        if tree.body and isinstance(tree.body[-1], ast.Expr):
            last = tree.body.pop()
            body = compile(ast.Module(body=tree.body, type_ignores=[]), name, "exec", flags=flags) if tree.body else None
            tail = compile(ast.Expression(body=last.value), name, "eval", flags=flags)
            return body, tail
        return compile(tree, name, "exec", flags=flags), None

    def _run(self, code_object, mode):
        import asyncio
        if code_object is None:
            return None
        if code_object.co_flags & inspect.CO_COROUTINE:  # top-level await compiled the cell as a coroutine
            coroutine = eval(code_object, self.module.__dict__)
            loop = self.module.__dict__.get("__neyvia_loop__")
            if loop is None or loop.is_closed():
                loop = asyncio.new_event_loop()
                self.module.__dict__["__neyvia_loop__"] = loop
            return loop.run_until_complete(coroutine)
        return eval(code_object, self.module.__dict__)

    def execute(self, code, identity):
        self.cells += 1
        name = f"<cell-{self.cells}>"
        linecache.cache[name] = (len(code), None, code.splitlines(True), name)
        stdout, stderr = _Writer(self, "stdout"), _Writer(self, "stderr")
        started = time.perf_counter()
        result_repr, error = None, None
        self.module.__dict__["__neyvia_images__"] = []
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                body, tail = self._compile(code, name)
                self._run(body, "exec")
                value = self._run(tail, "eval")
                if value is not None:
                    self.module.__dict__["_"] = value
                    result_repr = repr(value)
                    if len(result_repr) > MAX_REPR:
                        result_repr = result_repr[:MAX_REPR] + f"\n[... repr truncated at {MAX_REPR} chars ...]"
            except KeyboardInterrupt:
                error = {"ename": "KeyboardInterrupt", "evalue": "cell interrupted (timeout)", "traceback": ""}
            except SystemExit as exc:
                error = {"ename": "SystemExit", "evalue": str(exc.code), "traceback": ""}
            except BaseException as exc:  # a cell may raise anything; the kernel survives
                error = {"ename": type(exc).__name__, "evalue": str(exc),
                         "traceback": "".join(traceback.format_exception(exc)).replace(self.root, "<root>")[-8000:]}
        images = self._collect_figures()
        return {"ok": error is None, "stdout": stdout.value(), "stderr": stderr.value(), "result": result_repr,
                "error": error, "images": images, "cell": self.cells, "ms": round((time.perf_counter() - started) * 1000)}

    def _collect_figures(self):
        images = list(self.module.__dict__.get("__neyvia_images__") or [])
        pyplot = sys.modules.get("matplotlib.pyplot")
        if pyplot is not None:
            try:
                for number in pyplot.get_fignums():
                    path = os.path.join(self.out_dir, f"cell-{self.cells}-figure-{number}.png")
                    pyplot.figure(number).savefig(path, dpi=110, bbox_inches="tight")
                    images.append(path)
                pyplot.close("all")
            except Exception as exc:  # figure capture must never fail the cell
                images.append(f"(figure capture failed: {exc})")
        return images


def interrupt(thread):
    """Raise KeyboardInterrupt inside a running cell (pure-Python loops); blocking C calls need a restart."""
    ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(thread.ident), ctypes.py_object(KeyboardInterrupt))


def serve(root, session, token, out_dir, port=0):
    """Accept tool-host connections; each runs on its own thread so a ping, a host reply or a second host's
    cell is read while a cell is running (cells themselves are serialised on the kernel's worker thread)."""
    kernel = Kernel(root, session, out_dir)
    from grant_agent import kernel_helpers
    kernel_helpers.install(kernel)
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.bind(("127.0.0.1", int(port)))  # 0: any free port; a proof run passes one of its assigned ports
    server.listen(8)
    server.settimeout(30)
    port = server.getsockname()[1]
    sys.__stdout__.write(json.dumps({"ready": True, "port": port, "pid": os.getpid()}) + "\n")
    sys.__stdout__.flush()
    # The host reads that one line only. A program that a cell starts without capturing its output writes here too: it
    # hung once this pipe was full, or died when the host had gone. From now on it goes to the kernel's log, as stderr does.
    os.dup2(2, 1)
    state = {"activity": time.time(), "stop": False}

    def send(connection, payload):
        with kernel.lock:
            try:
                connection.sendall((json.dumps(payload, ensure_ascii=False) + "\n").encode("utf-8"))
            except OSError:
                pass

    def run_cell(connection, request):
        identity = request.get("id")
        outcome, finished = kernel.submit(str(request.get("code") or ""), identity, float(request.get("timeout") or 120), connection)
        if not finished:
            send(connection, {"id": identity, "done": True, "ok": False, "stdout": "", "stderr": "", "result": None, "images": [], "cell": kernel.cells,
                              "error": {"ename": "TimeoutError", "evalue": "cell still running after the timeout; the kernel is being restarted", "traceback": ""},
                              "restartRequired": True})
            # The worker is stuck in C code, so cooperative cleanup is impossible here; the client that received
            # restartRequired stops this process tree within seconds. Exit as a fallback.
            time.sleep(5)
            os._exit(3)
        send(connection, {"id": identity, "done": True, **outcome})
        state["activity"] = time.time()

    def talk(connection):
        with connection:
            reader = connection.makefile("r", encoding="utf-8")
            try:
                connection.settimeout(5)  # a client that never presents the token is dropped quickly
                if json.loads(reader.readline(4096)).get("token") != token:
                    return
                connection.settimeout(None)
            except (ValueError, OSError):
                return
            while True:
                line = reader.readline(MAX_FRAME)
                if not line:
                    return
                if not line.endswith("\n"):
                    return  # an over-long frame is a protocol violation, not something to buffer
                line = line.strip()
                if not line:
                    continue
                try:
                    request = json.loads(line)
                except ValueError:
                    continue
                state["activity"] = time.time()
                operation, identity = request.get("op"), request.get("id")
                if operation == "host_reply":
                    kernel.deliver_host_reply(request.get("request"), request.get("value"))
                elif operation == "ping":
                    send(connection, {"id": identity, "done": True, "pong": True, "cells": kernel.cells, "pid": os.getpid(), "uptime": round(time.time() - kernel.started)})
                elif operation == "shutdown":
                    send(connection, {"id": identity, "done": True, "bye": True})
                    state["stop"] = True
                    return
                elif operation == "exec":
                    # The cell runs on the kernel worker; this thread keeps reading so the host's replies to
                    # the cell's own requests (agent.spawn, ...) arrive while the cell is waiting for them.
                    threading.Thread(target=run_cell, args=(connection, request), daemon=True).start()

    while not state["stop"]:
        try:
            connection, _ = server.accept()
        except socket.timeout:
            if time.time() - state["activity"] > IDLE_SECONDS:
                break
            continue
        threading.Thread(target=talk, args=(connection,), daemon=True).start()
    # Playwright objects belong to the worker thread: close them there, bounded, before the process ends.
    kernel.submit("__neyvia_shutdown__()", "shutdown", 15)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", required=True)
    parser.add_argument("--session", required=True)
    parser.add_argument("--token-file", required=True)
    parser.add_argument("--out-dir", required=True)
    parser.add_argument("--port", type=int, default=0)
    args = parser.parse_args(argv)
    # A kernel cell that starts a console child (git, node, a script) must not put a console host
    # window on the owner's input desktop: computer use treats an owned visible window as a breach
    # and every console host reports IsWindowVisible. This is the same default the app process
    # installs at startup (subprocess_utils.install_hidden_subprocess_default).
    from grant_agent.subprocess_utils import install_hidden_subprocess_default
    install_hidden_subprocess_default()
    from grant_agent.tool_discovery import never_from_this_folder
    never_from_this_folder()
    token = open(args.token_file, encoding="utf-8").read().strip()
    os.makedirs(args.out_dir, exist_ok=True)
    os.chdir(args.root)
    sys.path.insert(0, os.getcwd())  # a cell may import the project's modules; the kernel itself started without them (-P)
    serve(args.root, args.session, token, args.out_dir, args.port)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
