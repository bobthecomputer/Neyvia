"""A small stand-in for the ``claude`` CLI that speaks its stream-json + control protocol.

Tests start it as ``[python, fake_claude_cli.py]``. The message shapes are the ones verified against
Claude Code 2.1.282 (system/init, stream_event, assistant per completed block, user tool_result,
control_request can_use_tool, result, control_response). The first user message picks a scenario:
``SCN:<name>`` anywhere in its text. Everything the CLI receives is appended to ``FAKE_CLAUDE_LOG``.
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import uuid

LOG = os.environ.get("FAKE_CLAUDE_LOG")
OUT_LOCK = threading.Lock()
HELP = """Usage: claude [options] [command] [prompt]

Options:
  --effort <level>                      Effort level for the current session
                                        (low, medium, high, xhigh, max)
  --model <model>                       Model for the current session.
  --permission-mode <mode>              Permission mode to use for the session
                                        (choices: "acceptEdits", "auto",
                                        "bypassPermissions", "manual",
                                        "dontAsk", "plan")
  -p, --print                           Print response and exit
"""
MODELS = [
    {"value": "default", "resolvedModel": "claude-opus-5-5[1m]", "displayName": "Default (recommended)", "description": "Use the default model", "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high"]},
    {"value": "sonnet", "resolvedModel": "claude-sonnet-5", "displayName": "Sonnet", "supportsEffort": True, "supportedEffortLevels": ["low", "medium", "high", "xhigh"]},
    {"value": "sonnet[1m]", "resolvedModel": "claude-sonnet-5[1m]", "displayName": "Sonnet (1M context)", "supportsEffort": True, "supportedEffortLevels": ["low", "medium"]},
    {"value": "haiku", "resolvedModel": "claude-haiku-4-5-20251001", "displayName": "Haiku"},
]


def log(kind: str, **data) -> None:
    if LOG:
        # Several actual probe processes share this fixture log. Windows text
        # append alone can overlap their file offsets; serialize the full record.
        with OUT_LOCK, open(LOG + ".lock", "a+b") as lock:
            lock.seek(0, os.SEEK_END)
            if lock.tell() == 0:
                lock.write(b"0")
                lock.flush()
            lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
            try:
                with open(LOG, "a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"kind": kind, **data}, ensure_ascii=False) + "\n")
            finally:
                lock.seek(0)
                if os.name == "nt":
                    msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def emit(obj: dict) -> None:
    with OUT_LOCK:
        sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
        sys.stdout.flush()


def out(text: str) -> None:
    sys.stdout.buffer.write((text + "\n").encode("utf-8"))
    sys.stdout.flush()


def subcommand(args: list[str]) -> bool:
    if args[:2] == ["agents", "--json"]:
        if os.environ.get("FAKE_CLAUDE_AGENTS_FAIL"):
            sys.exit(3)
        path = os.environ.get("FAKE_CLAUDE_AGENTS")
        out(open(path, encoding="utf-8").read() if path and os.path.exists(path) else "[]")
        return True
    if args[:2] == ["auth", "status"]:
        signed = os.environ.get("FAKE_CLAUDE_SIGNED_IN")
        signed_in = bool(signed and os.path.exists(signed))
        out(json.dumps({"loggedIn": signed_in, "authMethod": "claude.ai" if signed_in else "none",
                        "subscriptionType": "max" if signed_in else None}))
        return True
    if args[:2] == ["auth", "login"]:
        out("Opening browser to sign in\u2026")
        out("If the browser didn't open, visit: https://claude.com/cai/oauth/authorize?code=true&client_id=fake&state=s")
        sys.stdout.buffer.write("Paste code here if prompted > ".encode("utf-8"))
        sys.stdout.flush()
        code = sys.stdin.readline().strip()
        log("login", code=code)
        if code == "good-code#state-123":
            open(os.environ["FAKE_CLAUDE_SIGNED_IN"], "w").close()
            out("Login successful.")
            sys.exit(0)
        out("Login failed: Request failed with status code 400")
        sys.exit(1)
    if args[:1] == ["--help"]:
        out(HELP)
        return True
    if args[:2] == ["mcp", "list"]:
        out("Checking MCP server health...\n\nfiles: npx files-server - \u2713 Connected\nbrowser: npx browser-server - \u26a0 Needs authentication\nbroken: node broken.js - \u2717 Failed to connect")
        return True
    if args[:3] == ["plugin", "list", "--json"]:
        out(json.dumps([{"name": "docs-plugin", "enabled": True}, {"name": "old-plugin", "enabled": False}]))
        return True
    return False


class Cli:
    def __init__(self, args: list[str]):
        self.args = args
        self.resume = args[args.index("--resume") + 1] if "--resume" in args else None
        self.model = args[args.index("--model") + 1] if "--model" in args else "claude-haiku-4-5-20251001"
        self.mode = args[args.index("--permission-mode") + 1] if "--permission-mode" in args else "default"
        self.session_id = self.resume or os.environ.get("FAKE_CLAUDE_NEW_ID") or str(uuid.uuid4())
        self.interrupted = threading.Event()
        self.responses: dict[str, dict] = {}
        self.cond = threading.Condition()
        self.inbox: queue.Queue = queue.Queue()
        self.ignore_interrupt = False
        self.background: list[threading.Thread] = []

    # ---- stdin

    def read_stdin(self) -> None:
        for line in sys.stdin:
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            shown = json.loads(line)
            for block in ((shown.get("message") or {}).get("content") or []) if isinstance(shown.get("message"), dict) and isinstance(shown["message"].get("content"), list) else []:
                if isinstance(block, dict) and block.get("type") == "image":
                    block["source"]["data"] = f"<{len(block['source']['data'])} base64 chars>"
            log("stdin", msg=shown)
            kind = msg.get("type")
            if kind == "control_request":
                self.control(msg)
            elif kind == "control_response":
                response = msg.get("response") or {}
                with self.cond:
                    self.responses[str(response.get("request_id"))] = response
                    self.cond.notify_all()
            elif kind == "user":
                self.inbox.put(msg)
        self.inbox.put(None)

    def control(self, msg: dict) -> None:
        request = msg.get("request") or {}
        rid, subtype = msg.get("request_id"), request.get("subtype")
        body: dict = {}
        if subtype == "initialize":
            body = {"commands": [], "models": MODELS, "account": {}}
        elif subtype == "list_models":
            body = {"models": MODELS}
        elif subtype == "get_context_usage":
            body = {"totalTokens": 4200, "maxTokens": 200000, "rawMaxTokens": 200000, "percentage": 2, "model": self.model,
                    "autoCompactThreshold": 167000, "isAutoCompactEnabled": True}
            gate = os.environ.get("FAKE_CLAUDE_USAGE_GATE")
            if gate:  # a slow answer: the CLI goes on with its messages meanwhile
                def later():
                    while not os.path.exists(gate):
                        time.sleep(0.02)
                    emit({"type": "control_response", "response": {"subtype": "success", "request_id": rid, "response": body}})
                threading.Thread(target=later, daemon=True).start()
                return
        elif subtype == "interrupt":
            if os.environ.get("FAKE_CLAUDE_STUCK") == "1":
                return  # a CLI that never answers
            self.interrupted.set()
            body = {"still_queued": []}
        emit({"type": "control_response", "response": {"subtype": "success", "request_id": rid, "response": body}})

    def wait_response(self, rid: str, timeout: float = 60) -> dict | None:
        deadline = time.time() + timeout
        with self.cond:
            while rid not in self.responses:
                remaining = deadline - time.time()
                if remaining <= 0 or self.interrupted.is_set():
                    return None
                self.cond.wait(min(remaining, 0.2))
            return self.responses[rid]

    # ---- output helpers

    def init(self, session_id: str | None = None) -> None:
        emit({"type": "system", "subtype": "init", "session_id": session_id or self.session_id, "model": self.model,
              "permissionMode": self.mode, "cwd": os.getcwd(), "tools": ["Bash", "Agent", "AskUserQuestion"], "mcp_servers": [],
              "apiKeySource": "fake", "claude_code_version": "0-fake", "capabilities": ["interrupt_receipt_v1"]})

    def stream(self, blocks: list[dict], stop: str = "end_turn", parent: str | None = None, pace: float = 0.0) -> str:
        """Emit one API message the way the CLI does: stream events plus one `assistant` snapshot per completed block."""
        message_id = "msg_" + uuid.uuid4().hex[:12]
        model = "claude-sonnet-5" if parent else self.model  # a sub-agent runs on its own model
        sid = self.session_id
        usage = {"input_tokens": 100, "cache_read_input_tokens": 900, "cache_creation_input_tokens": 0, "output_tokens": 5}

        def event(payload: dict) -> None:
            emit({"type": "stream_event", "event": payload, "session_id": sid, "parent_tool_use_id": parent, "uuid": str(uuid.uuid4())})

        if parent is None:
            event({"type": "message_start", "message": {"id": message_id, "type": "message", "role": "assistant", "model": self.model,
                                                        "content": [], "usage": usage}})
        for index, block in enumerate(blocks):
            kind = block["type"]
            if kind == "text":
                event({"type": "content_block_start", "index": index, "content_block": {"type": "text", "text": ""}})
                for piece in block["text"].split("|"):
                    if self.interrupted.is_set():
                        return message_id
                    event({"type": "content_block_delta", "index": index, "delta": {"type": "text_delta", "text": piece}})
                    time.sleep(pace)
                block = {"type": "text", "text": block["text"].replace("|", "")}
            elif kind == "thinking":
                event({"type": "content_block_start", "index": index, "content_block": {"type": "thinking", "thinking": "", "signature": ""}})
                if block["thinking"]:
                    event({"type": "content_block_delta", "index": index, "delta": {"type": "thinking_delta", "thinking": block["thinking"]}})
            elif kind == "tool_use":
                event({"type": "content_block_start", "index": index, "content_block": {"type": "tool_use", "id": block["id"], "name": block["name"], "input": {}}})
                raw = json.dumps(block["input"])
                for chunk in (raw[: len(raw) // 2], raw[len(raw) // 2:]):
                    event({"type": "content_block_delta", "index": index, "delta": {"type": "input_json_delta", "partial_json": chunk}})
            emit({"type": "assistant", "message": {"id": message_id, "type": "message", "role": "assistant", "model": model,
                                                   "content": [block], "usage": usage}, "parent_tool_use_id": parent,
                  "session_id": sid, "uuid": str(uuid.uuid4()), "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())})
            event({"type": "content_block_stop", "index": index})
        if parent is None:
            event({"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 5}})
            event({"type": "message_stop"})
        return message_id

    def tool_result(self, tool_id: str, content, is_error: bool = False, structured=None) -> None:
        message = {"type": "user", "message": {"role": "user", "content": [{"tool_use_id": tool_id, "type": "tool_result", "content": content, **({"is_error": is_error} if is_error else {})}]},
                   "parent_tool_use_id": None, "session_id": self.session_id, "uuid": str(uuid.uuid4()),
                   "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())}
        if structured is not None:
            message["tool_use_result"] = structured
        emit(message)

    def result(self, text: str = "", *, error: bool = False, subtype: str = "success", terminal: str = "completed", extra: dict | None = None) -> None:
        emit({"type": "result", "subtype": "error_during_execution" if error and subtype == "success" else subtype, "is_error": error,
              "result": text, "session_id": self.session_id, "duration_ms": 12, "num_turns": 1, "total_cost_usd": 0.001,
              "usage": {"input_tokens": 100, "output_tokens": 5}, "terminal_reason": terminal, "stop_reason": None if error else "end_turn",
              "permission_denials": [], "api_error_status": None,
              "modelUsage": {self.model: {"inputTokens": 100, "outputTokens": 5, "contextWindow": 200000, "maxOutputTokens": 32000}}, **(extra or {})})

    # ---- scenarios

    def run_turn(self, msg: dict) -> None:
        content = msg["message"]["content"]
        text = content if isinstance(content, str) else " ".join(b.get("text", "") for b in content if b.get("type") == "text")
        scenario = text.split("SCN:", 1)[1].split()[0] if "SCN:" in text else "plain"
        log("turn", scenario=scenario)
        if scenario == "unread":  # it ends before it began on anything
            self._until_steered()
            os._exit(3)
        if scenario == "stray":  # a resumed session finishing earlier work before it takes in the new message
            self.result("Earlier work is done.")
        self.init(os.environ.get("FAKE_CLAUDE_FORK_ID") if scenario == "fork" else None)
        if "--replay-user-messages" in self.args:  # the real CLI echoes each message as it takes it in
            emit({"type": "user", "message": msg["message"], "isReplay": True, "parent_tool_use_id": None,
                  "session_id": self.session_id, "uuid": msg.get("uuid") or str(uuid.uuid4())})
        getattr(self, "scn_" + scenario, self.scn_plain)(text)

    def scn_plain(self, _text: str) -> None:
        self.stream([{"type": "text", "text": "Hel|lo| there"}])
        self.result("Hello there")

    def scn_think(self, _text: str) -> None:
        self.stream([{"type": "thinking", "thinking": ""}, {"type": "thinking", "thinking": "Weighing options."}, {"type": "text", "text": "Done"}])
        self.result("Done")

    def _bash_flow(self, command: str, tool_id: str) -> None:
        self.stream([{"type": "text", "text": "Running it."}, {"type": "tool_use", "id": tool_id, "name": "Bash", "input": {"command": command, "description": "Write the proof file"}}], stop="tool_use")
        rid = "req_" + uuid.uuid4().hex[:8]
        emit({"type": "control_request", "request_id": rid, "request": {"subtype": "can_use_tool", "tool_name": "Bash", "display_name": "Bash",
              "input": {"command": command, "description": "Write the proof file"}, "description": "Write the proof file", "tool_use_id": tool_id,
              "permission_suggestions": [{"type": "addRules", "rules": [], "behavior": "allow", "destination": "localSettings"}]}})
        answer = self.wait_response(rid)
        if answer is None:
            return
        reply = answer.get("response") or {}
        if reply.get("behavior") == "allow":
            self.tool_result(tool_id, "(Bash completed with no output)", structured={"stdout": "", "stderr": "", "interrupted": False})
            self.stream([{"type": "text", "text": "It worked."}])
            self.result("It worked.")
        else:
            self.tool_result(tool_id, reply.get("message") or "denied", is_error=True, structured="Error: " + str(reply.get("message")))
            self.stream([{"type": "text", "text": "Understood, I stopped."}])
            self.result("Understood, I stopped.", extra={"permission_denials": [{"tool_name": "Bash", "tool_use_id": tool_id}]})

    def scn_approve(self, _text: str) -> None:
        self._bash_flow("echo proof > proof.txt", "toolu_bash_1")

    def scn_ask(self, _text: str) -> None:
        tool_id = "toolu_ask_1"
        questions = [{"question": "Which color?", "header": "Color", "multiSelect": False,
                      "options": [{"label": "Blue", "description": "calm"}, {"label": "Green", "description": "fresh"}]}]
        self.stream([{"type": "tool_use", "id": tool_id, "name": "AskUserQuestion", "input": {"questions": questions}}], stop="tool_use")
        rid = "req_" + uuid.uuid4().hex[:8]
        emit({"type": "control_request", "request_id": rid, "request": {"subtype": "can_use_tool", "tool_name": "AskUserQuestion", "display_name": "AskUserQuestion",
              "input": {"questions": questions}, "tool_use_id": tool_id, "requires_user_interaction": True}})
        answer = self.wait_response(rid)
        if answer is None:
            return
        reply = answer.get("response") or {}
        if reply.get("behavior") == "allow":
            answers = (reply.get("updatedInput") or {}).get("answers") or {}
            self.tool_result(tool_id, f"Your questions have been answered: {answers}", structured={"questions": questions, "answers": answers})
            self.stream([{"type": "text", "text": "Noted."}])
            self.result("Noted.")
        else:
            self.tool_result(tool_id, "The user chose not to answer.", is_error=True)
            self.result("stopped")

    def scn_pause(self, _text: str) -> None:
        self.stream([{"type": "text", "text": "|".join(f"step{n} " for n in range(20))}], pace=0.1)
        self.result("paused")

    def scn_long(self, _text: str) -> None:
        self.stream([{"type": "text", "text": "|".join(f"word{n} " for n in range(2000))}], pace=0.05)
        if self.interrupted.is_set():
            emit({"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]}, "parent_tool_use_id": None, "session_id": self.session_id, "uuid": str(uuid.uuid4())})
            self.result("", error=True, terminal="aborted_streaming")
        else:
            self.result("finished")

    def scn_stuck(self, _text: str) -> None:
        self.stream([{"type": "text", "text": "started"}])
        while True:  # never finishes, ignores stdin closing
            time.sleep(0.2)

    def scn_silent(self, _text: str) -> None:
        while not self.interrupted.is_set():
            time.sleep(0.1)
        self.result("", error=True, terminal="aborted_streaming")

    def scn_paced(self, _text: str) -> None:
        ticks = int(os.environ.get("FAKE_CLAUDE_PACED_TICKS", "8"))
        self.stream([{"type": "text", "text": "|".join(f"tick{n} " for n in range(ticks))}], pace=float(os.environ.get("FAKE_CLAUDE_PACE", "0.4")))
        self.result("done")

    def scn_fork(self, _text: str) -> None:
        self.session_id = os.environ.get("FAKE_CLAUDE_FORK_ID", "forked-copy")
        self.stream([{"type": "text", "text": "in a copy"}])
        self.result("in a copy")

    def scn_compact(self, _text: str) -> None:
        emit({"type": "system", "subtype": "status", "status": "compacting", "session_id": self.session_id, "uuid": str(uuid.uuid4())})
        emit({"type": "system", "subtype": "status", "status": None, "compact_result": "success", "session_id": self.session_id, "uuid": str(uuid.uuid4())})
        emit({"type": "system", "subtype": "compact_boundary", "session_id": self.session_id, "uuid": str(uuid.uuid4()),
              "compact_metadata": {"trigger": "manual", "pre_tokens": 1725, "post_tokens": 811, "duration_ms": 200}})
        self.result("")

    def scn_fail(self, _text: str) -> None:
        sys.stderr.write("SECRET-STDERR-DETAIL token=abc123 path=C:\\Users\\someone\\private\n")
        sys.stderr.flush()
        emit({"type": "assistant", "message": {"id": "msg_err", "type": "message", "role": "assistant", "model": "<synthetic>",
                                               "content": [{"type": "text", "text": "Invalid API key"}], "usage": {}}, "error": "authentication_failed",
              "parent_tool_use_id": None, "session_id": self.session_id, "uuid": str(uuid.uuid4())})
        self.result("Invalid API key \u00b7 Please run /login", error=True, terminal="error", extra={"api_error_status": 401})

    def scn_agent(self, _text: str) -> None:
        tool_id = "toolu_agent_1"
        self.stream([{"type": "tool_use", "id": tool_id, "name": "Agent", "input": {"description": "Scan the repo", "subagent_type": "general-purpose", "prompt": "scan it", "run_in_background": False}}], stop="tool_use")
        for step in range(3):
            self.stream([{"type": "tool_use", "id": f"toolu_sub_{step}", "name": "Grep", "input": {"pattern": "x"}}], parent=tool_id)
            time.sleep(1.0)
        self.tool_result(tool_id, [{"type": "text", "text": "found it"}], structured={
            "status": "completed", "agentId": "aabbccdd", "agentType": "general-purpose", "totalToolUseCount": 3, "totalDurationMs": 4200,
            "totalTokens": 900, "resolvedModel": "claude-sonnet-5", "usage": {"input_tokens": 10, "output_tokens": 77, "cache_read_input_tokens": 800, "cache_creation_input_tokens": 90}})
        self.stream([{"type": "text", "text": "The agent is done."}])
        self.result("The agent is done.")

    def scn_stray(self, _text: str) -> None:
        time.sleep(4)  # a real turn takes a while: longer than the context probe that follows a result
        self.stream([{"type": "text", "text": "This turn's answer."}])
        self.result("This turn's answer.")

    def scn_background(self, _text: str) -> None:
        """Shapes from Claude Code 2.1.316: the turn ends while its background command runs; the CLI stays alive, then
        reports it (task_notification, a new init, a follow-up reply and result) and only then exits."""
        tool_id, task = "toolu_bg_1", "bgtask1"
        self.stream([{"type": "tool_use", "id": tool_id, "name": "Bash",
                      "input": {"command": "sleep 3; echo done > bg.txt", "run_in_background": True, "description": "Run the kit"}}], stop="tool_use")
        emit({"type": "system", "subtype": "task_started", "task_id": task, "task_type": "local_bash", "description": "Run the kit",
              "session_id": self.session_id})
        self.tool_result(tool_id, f"Command running in background with ID: {task}.")
        self.stream([{"type": "text", "text": "Started the kit."}])
        self.result("Started the kit.")
        seconds = float(os.environ.get("FAKE_CLAUDE_BG_SECONDS", "3"))

        def finish():
            time.sleep(seconds)
            emit({"type": "system", "subtype": "task_notification", "task_id": task, "status": "completed",
                  "summary": "Background command \"Run the kit\" completed (exit code 0)", "session_id": self.session_id})
            self.init()
            self.stream([{"type": "text", "text": "The kit finished: all checks passed."}])
            self.result("The kit finished: all checks passed.")

        thread = threading.Thread(target=finish, daemon=True)
        thread.start()
        self.background.append(thread)

    def _until_steered(self) -> None:
        while self.inbox.empty() and not self.interrupted.is_set():
            time.sleep(0.02)

    def scn_crash(self, _text: str) -> None:
        """The program dies while a message waits for it."""
        self.stream([{"type": "text", "text": "started"}])
        self._until_steered()
        os._exit(3)

    def scn_overloaded(self, _text: str) -> None:
        """This work fails while a message waits; the CLI then goes on with that message."""
        self.stream([{"type": "text", "text": "started"}])
        self._until_steered()
        self.result("API Error: overloaded", error=True, extra={"api_error_status": 529})

    def scn_image(self, _text: str) -> None:
        self.stream([{"type": "text", "text": "Saw the image."}])
        self.result("Saw the image.")

    # ---- main

    def main(self) -> int:
        threading.Thread(target=self.read_stdin, daemon=True).start()
        guard = threading.Timer(90, lambda: os._exit(9))  # never outlive a broken test
        guard.daemon = True  # nor hold the process open once its input closes: the real CLI exits then
        guard.start()
        last_error = False
        while True:
            msg = self.inbox.get()
            if msg is None:
                for thread in self.background:  # like the real CLI: stay alive until background work reports
                    thread.join()
                return 1 if last_error else 0
            self.run_turn(msg)


if __name__ == "__main__":
    argv = sys.argv[1:]
    log("start", argv=argv, cwd=os.getcwd(), pid=os.getpid(), host_session_env=bool(os.environ.get("CLAUDE_CODE_SESSION_ID")),
        entrypoint_env=bool(os.environ.get("CLAUDE_CODE_ENTRYPOINT")))
    if subcommand(argv):
        sys.exit(0)
    choices = ("acceptEdits", "auto", "bypassPermissions", "manual", "dontAsk", "plan")
    if "--permission-mode" in argv and argv[argv.index("--permission-mode") + 1] not in choices:
        # The real CLI (commander) refuses before reading stdin; the prompt is never in this line.
        sys.stderr.write(f"error: option '--permission-mode <mode>' argument '{argv[argv.index('--permission-mode') + 1]}' "
                         f"is invalid. Allowed choices are {', '.join(choices)}.\n")
        sys.exit(1)
    sys.exit(Cli(argv).main())
