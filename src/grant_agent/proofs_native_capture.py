"""Executable contract for capture ending at its runtime's exit, not pipe EOF.

Real child/grandchild processes; no provider, network, live state or tests tree.
The scratch HTTP before/after receipt is linked in manuals/cl/proofs.cl.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch

CONTRACT = "connected.native.capture-exit"
CONTRACTS = (CONTRACT,)

_CHILD = r'''
import json, os, subprocess, sys, time
from pathlib import Path
folder, mode = Path(sys.argv[1]), sys.argv[2]
holder = subprocess.Popen([sys.executable, "-S", "-c", "import time; time.sleep(60)"],
    stdin=subprocess.DEVNULL, stdout=sys.stdout, stderr=sys.stderr,
    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
(folder / "pids.json").write_text(json.dumps({"child":os.getpid(),"holder":holder.pid}))
if mode == "waiting":
    print("partial-output", flush=True)
    time.sleep(60)
else:
    # Exceed pipe capacity on both channels before consuming a large input.
    os.write(1, ("log\n" * 20000).encode())
    os.write(2, ("diagnostic\n" * 10000).encode())
    received = sys.stdin.read()
    message = "caf\u00e9 \U0001f331"
    event = json.dumps({"kind":"runtime.model_message", "message":message}, ensure_ascii=False).encode()
    # Split inside a UTF-8 code point; preserve events and the last non-newline receipt.
    cut = event.index(b"\xc3") + 1
    os.write(1, b"FLUXIO_EVENT:" + event[:cut])
    time.sleep(.03)
    os.write(1, event[cut:] + b"\r\n")
    if mode == "error":
        print('FLUXIO_EVENT:' + json.dumps({"kind":"runtime.error","message":"controlled capture failure"}), flush=True)
    print(json.dumps({"schema":"capture-proof.v1","output":message,"inputLength":len(received)}), end="", flush=True)
    (folder / "emitted.json").write_text(json.dumps({"at":time.time()}))
    sys.exit(7 if mode == "error" else 0)
'''


def _require(value, message):
    if not value:
        raise AssertionError(f"{CONTRACT}: {message}")


def _case(base, mode):
    import psutil
    from . import chat_run_control, web_backend

    folder = base / mode
    folder.mkdir(parents=True)
    script = folder / "child.py"
    script.write_text(_CHILD, encoding="utf-8")
    threads = {t.ident for t in threading.enumerate()}
    data = "input\n" * 40000
    events = []
    started = time.monotonic()
    seen = None
    cancelled = mode == "cancel"
    waiting = mode in {"timeout", "cancel"}

    def stop_requested():
        return cancelled and (folder / "pids.json").is_file()

    try:
        with patch.object(chat_run_control, "chat_cancellation_requested", stop_requested):
            try:
                result = web_backend._run_process_capture(
                    [sys.executable, "-S", str(script), str(folder), "waiting" if waiting else mode],
                    cwd=folder, timeout=1 if mode == "timeout" else 8,
                    stdin_text=None if waiting else data,
                    on_event=events.append if mode != "error" else None,
                )
            except (RuntimeError, chat_run_control.ChatRunCancelled) as exc:
                seen = exc
        elapsed = time.monotonic() - started
        pids = json.loads((folder / "pids.json").read_text())
        _require(not psutil.pid_exists(pids["child"]), "runtime was not reaped")
        if waiting:
            _require(seen is not None, "timeout/Stop did not interrupt a live runtime")
            _require(elapsed < 6, "timeout/Stop left a blocking capture")
            if cancelled:
                _require(isinstance(seen, chat_run_control.ChatRunCancelled), "Stop changed failure type")
                _require(seen.process_reaped and seen.process_tree_stopped, "Stop lost termination evidence")
            else:
                _require("timed out" in str(seen) and "partial-output" in str(seen), "timeout lost partial output")
        else:
            _require(psutil.pid_exists(pids["holder"]), "capture killed/waited for the inherited writer")
            _require(elapsed < 5, "capture waited for EOF after the runtime exited")
            if mode == "error":
                _require(seen is not None and str(seen) == "controlled capture failure", "runtime's real error was lost")
            else:
                _require(seen is None, f"successful runtime failed: {seen}")
                payload, stdout, stderr, _ = result
                _require(payload["output"] == "caf\u00e9 \U0001f331" and payload["inputLength"] == len(data), "final fragment or input lost")
                _require(stderr.count("diagnostic\n") == 10000 and stdout.count("log\n") == 20000, "pipe tail was truncated")
                _require(any(e.get("message") == payload["output"] for e in events), "split UTF-8 stream event lost")
        leaked = [t.name for t in threading.enumerate() if t.ident not in threads]
        _require(not leaked, f"capture leaked threads: {leaked}")
        return {"id": mode, "ok": True, "contracts": [CONTRACT], "seconds": round(elapsed, 3), "pids": pids}
    finally:
        # Only fixture-owned PIDs, never processes selected by name.
        if (folder / "pids.json").is_file():
            pids = json.loads((folder / "pids.json").read_text())
            for pid in pids.values():
                try:
                    proc = psutil.Process(pid)
                    # The fixture lasts at most seconds; reject a reused identity.
                    command = proc.cmdline()
                    if str(script) not in command and not ("-S" in command and "import time; time.sleep(60)" in command):
                        raise AssertionError("fixture PID identity changed; refusing to kill it")
                    proc.kill()
                    proc.wait(timeout=5)
                except psutil.NoSuchProcess:
                    pass
            _require(not any(psutil.pid_exists(pid) for pid in pids.values()), "fixture process survived cleanup")


def _owned_stop_procedure(base):
    from types import SimpleNamespace
    from .chat_run_control import active_chat_run, request_chat_cancellation, ChatRunCancelled
    from .connected_sessions.broker import ConnectedBroker, _LiveRun
    from .subprocess_utils import stop_owned_process, hidden_windows_subprocess_kwargs
    child = subprocess.Popen([sys.executable, "-S", "-c", "import time; time.sleep(60)"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=os.name != "nt", **hidden_windows_subprocess_kwargs(new_process_group=True))
    try:
        run = _LiveRun({"runId": "silent-scratch", "state": "running"}, object(), "turn")
        run.last_output = time.monotonic() - 3600
        host = SimpleNamespace(_lock=threading.RLock(), _live={"scratch": run}, idle_watchdog_seconds=1,
            _agent_status=lambda live: {"pid": child.pid, "alive": child.poll() is None})
        ConnectedBroker._watchdog(host, time.monotonic())
        _require(not run.stop_requested and child.poll() is None, "idle watchdog stopped a verified live agent")
        with active_chat_run(base, "guard-attribution"):
            request_chat_cancellation(base, "guard-attribution", source="idle_watchdog", reason="No output and no verified live agent process")
            failure = ChatRunCancelled()
            _require("idle_watchdog" in str(failure) and "Resume this same chat" in str(failure)
                and failure.recovery["stopSource"] == "idle_watchdog", "automatic Stop lost its source or continuation")
        _require(stop_owned_process(child) and child.poll() is not None, "Stop did not confirm/reap its owned process")
        _require(stop_owned_process(child), "an already-exited process was reported unconfirmed")
        return {"id": "stop-ownership", "ok": True, "pid": child.pid, "exitCode": child.returncode,
                "liveSilentAgentProtected": True, "alreadyExitedConfirmed": True, "guardMessage": str(failure)}
    finally:
        if child.poll() is None:
            stop_owned_process(child)


def self_check(scratch=None):
    with tempfile.TemporaryDirectory(prefix="native-capture-", dir=str(scratch) if scratch else None) as folder:
        cases = [_case(Path(folder), mode) for mode in ("success", "error", "timeout", "cancel")]
        cases.append(_owned_stop_procedure(Path(folder)))
    return {"ok": True, "cases": cases, "contracts": [CONTRACT], "failures": []}
