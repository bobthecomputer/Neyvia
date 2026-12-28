#!/usr/bin/env python
"""The native harness end to end with a scripted model: what the model really receives back from a tool call.

A model is not needed to prove the plumbing. This starts a tiny OpenAI-compatible server, runs the real `neyvia_agent`
loop against it, and lets the "model" call terminal.exec with a few ordinary commands (`cat`, `ls -la`, a search with no
match, `python3 -c`). The server records the exact tool result text it is sent back, so we can read what a model would
see: that a repaired call says what was repaired, and that a plain read says it was served without a shell.

    python scripts/harness_roundtrip.py [--port 48405] [--plain]

`--plain` switches the fast path and the quiet repair off (the old behaviour) for comparison. It proves nothing about
how well a model solves tasks.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ["Get-Content notes.txt", "ls -la", 'rg -n "nothing_matches_this" .', "python3 -c \"print('hi')\"",
            "Get-Content missing.txt", "head -n 1 notes.txt", "Set-Content -Path made.txt -Value x; Get-Content made.txt",
            "grep -rn alpha .", "search:read a file", "search:find text in the code"]


class Script:
    def __init__(self) -> None:
        self.sent: list[dict] = []
        self.results: list[str] = []
        self.step = 0
        self.lock = threading.Lock()


def make_handler(script: Script):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):  # quiet
            return

        def do_POST(self):  # noqa: N802
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
            with script.lock:
                # The harness trims old turns, so count requests here instead of counting tool messages in the history.
                if script.step > 0:
                    tool_messages = [m for m in body.get("messages", []) if m.get("role") == "tool"]
                    script.results.append(str(tool_messages[-1].get("content")) if tool_messages else "")
                if script.step >= len(COMMANDS):
                    message = {"role": "assistant", "content": "All commands ran."}
                    finish = "stop"
                else:
                    entry = COMMANDS[script.step]
                    if entry.startswith("search:"):
                        name, arguments = "neyvia_tools_search", {"query": entry[7:], "limit": 5}
                    else:
                        name = "neyvia_native_call"
                        arguments = {"tool_id": "terminal.exec",
                                     "arguments_json": json.dumps({"command": entry, "shell": "powershell"}),
                                     "action_id": f"roundtrip-{script.step}"}
                    message = {"role": "assistant", "content": None, "tool_calls": [{
                        "id": f"call_{script.step}", "type": "function",
                        "function": {"name": name, "arguments": json.dumps(arguments)}}]}
                    finish = "tool_calls"
                script.step += 1
            payload = {"id": "chatcmpl-script", "object": "chat.completion", "created": int(time.time()), "model": "scripted",
                       "choices": [{"index": 0, "message": message, "finish_reason": finish}],
                       "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15}}
            data = json.dumps(payload).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
    return Handler


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--port", type=int, default=48405)
    parser.add_argument("--plain", action="store_true")
    args = parser.parse_args()
    script = Script()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(script))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory() as temp:
        folder = Path(temp)
        (folder / "notes.txt").write_text("alpha\nbeta\n", encoding="utf-8")
        env = dict(os.environ, PYTHONPATH=str(ROOT / "src"), PYTHONIOENCODING="utf-8", SCRIPTED_KEY="x")
        if args.plain:
            env.update(NEYVIA_TOOL_FAST_PATH="0", NEYVIA_TOOL_REPAIR="0")
        command = [sys.executable, "-m", "grant_agent.neyvia_agent", "run the commands", "--root", str(folder), "--model", "scripted",
                   "--provider-id", "scripted", "--base-url", f"http://127.0.0.1:{args.port}/v1", "--api-key-env", "SCRIPTED_KEY",
                   "--transport", "chat-completions", "--allow-mutations", "--permission-mode", "full-access", "--max-turns", "12",
                   "--timeout-seconds", "150", "--json"]
        began = time.time()
        run = subprocess.run(command, cwd=folder, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace",
                             timeout=200, stdin=subprocess.DEVNULL)
        seconds = round(time.time() - began, 1)
    server.shutdown()
    print(f"harness exit {run.returncode} in {seconds} s; the scripted model got {len(script.results)} tool results back")
    for command, text in zip(COMMANDS, script.results):
        try:
            result = json.loads(text)
        except ValueError:
            result = {"raw": text[:200]}
        flat = {**result, **(result.get("toolResult") or {})} if isinstance(result, dict) else {}
        print(f"- {command}")
        if command.startswith("search:"):
            names = [row.get("name") for row in (result.get("native") or [])] if isinstance(result, dict) else []
            print(f"    keys {sorted(result) if isinstance(result, dict) else '?'}; native tools in order: {names}")
            continue
        print(f"    ok={flat.get('ok')} exitCode={flat.get('exitCode')} servedBy={flat.get('servedBy')} noMatch={flat.get('noMatch')} "
              f"repairs={[r.get('cause') for r in flat.get('repairs') or []]}")
        print(f"    stdout: {str(flat.get('stdout'))[:70]!r}")
        if not flat.get("ok"):
            print(f"    what the model saw: {text[:300]!r}")
    return 0 if len(script.results) == len(COMMANDS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
