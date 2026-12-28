"""Plan, act, check, repair: the coach's loop on every route (ideas 28, 31, 37 and 44).

The OpenCode coach took DeepSeek Flash from 22/30 to 30/30 by catching three things and sending one short
continuation: it stopped after a tool call, it edited and never ran the change, it said it works without proof. This
module puts that loop around every turn that does work, whatever runs it: Neyvia's own model, Neyvia over the Codex
CLI, connected Codex chats and Claude Code chats.

One turn:
1. The completion gate (``turn_completion.TurnCompletion``) watches the real tool calls. Nothing the model writes
   counts as proof; only commands Neyvia saw run after the last change, with their exit codes, and readbacks.
2. When the turn ends, the gate says what is unfinished. A turn that stopped early, edited without running, ended on
   a failing check or claims done without proof is sent back once, in the same session, with the evidence.
3. For a turn that claims a finished change, a cheap checker on a different provider than the builder reads the
   diff and the observed evidence and answers "proof holds" or "proof missing: ...". A chat that may not be sent to
   another company (chat_sharing) is checked by its own. The checker only reads. Its process is
   started when the turn first changes something, so its start-up time hides behind the agent's own work.
4. If proof is still missing after the one send-back, the finish card says so plainly ("Not checked: ...").

Chat-only turns (no edits, no commands, no claim) skip all of it: no scan, no checker, no extra wait.

Off switches: ``NEYVIA_TURN_LOOP=0`` turns the whole loop off (gate send-back, checker and finish-card proof), back to
the behaviour before. ``NEYVIA_TURN_CHECKER=0`` turns off only the second checker; ``NEYVIA_TURN_CHECKER=claude`` or
``=codex`` picks its provider instead of "the other one".

Every turn that did work leaves one receipt line in ``<state>/.agent_control/turn-loop/receipts.jsonl``: what was
caught, whether it was sent back, what the second round fixed, the checker's verdict and the time each part took.
The learn lane reads these to turn recurring mistakes into lasting lessons.
"""
from __future__ import annotations

import difflib
import json
import logging
import os
import queue
import re
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from . import opencode_coach as coach
from . import summary_meaning

SCHEMA = "neyvia.turn-loop/v1"
OFF_ENV = "NEYVIA_TURN_LOOP"
CHECKER_ENV = "NEYVIA_TURN_CHECKER"
CHECKER_SECONDS = 90
# Keep both first lines in sync with nxTurnControl.js so chat groups the repair with its turn.
SENDBACK_HEAD = "Neyvia sent this turn back once before it reaches the person."
FILE_CHECK_HEAD = "[Neyvia file check]"
CODEX_CHECK_MODEL = os.environ.get("NEYVIA_TURN_CHECKER_CODEX_MODEL", "gpt-6-luna")
CLAUDE_CHECK_MODEL = os.environ.get("NEYVIA_TURN_CHECKER_CLAUDE_MODEL", "haiku")
CODEX_CHECK_EFFORT = os.environ.get("NEYVIA_TURN_CHECKER_CODEX_EFFORT", "low")
CLAUDE_EFFORT_ENV = "NEYVIA_TURN_CHECKER_CLAUDE_EFFORT"  # low/medium/high: the Claude checker's --effort; empty = Claude Code's own
CLAUDE_CHECK_EFFORT = "low"  # unset variable: same agreement as Claude Code's own effort over 50 cases, 34% less model time
ALWAYS_ENV = "NEYVIA_TURN_CHECKER_ALWAYS"  # 1: ask the second checker even when a clean run already covers every change
REWARM_ENV = "NEYVIA_TURN_CHECKER_REWARM"  # 0: start the re-check's checker only when it is asked (cold, 3-4 s slower)
# Output that says a check did not really run, even when the shell reported exit 0 (a pipe hides the real code).
CD_PREFIX = re.compile(r"""^(?:cd|Set-Location)\s+(?:"[^"]*"|'[^']*'|\S+)\s*(?:&&|;)\s*""", re.I)
TROUBLE = re.compile(r"command not found|is not recognized|no such file|cannot find|not installed|traceback \(most recent|"
                     r"\berror:|\bfail(?:ed|ure|s)?\b|exception|exit=[1-9]", re.I)
CODEX_WEEKLY_STOP = 85.0
SNAPSHOT_FILES, SNAPSHOT_BYTES = 600, 3_000_000
# Tools that only look; anything else may change the checkout.
LOOKING = re.compile(r"(?:^|[._/-])(?:read|search|grep|glob|find|list|ls|view|describe|fetch|recall|status|inspect|query|"
                     r"screenshot|observe|webSearch|websearch|webfetch|todowrite|taskcreate|taskupdate|tasklist|taskget|"
                     r"toolsearch|skill|plan_update)$", re.I)
# Tools that put the result itself in front of the agent. Passing tests is not one of them.
LOOKED = re.compile(r"screenshot|computer|zoom|view_?image|imageview|read_page|preview|(?:^|[._])look(?:$|[._])|check[._](?:page|picture|sound|video)|render", re.I)
LOOKED_FILE = re.compile(r"^cat \".*\.(?:png|jpe?g|webp|gif)\"$", re.I)
CLAUDE_EDIT = {"Edit", "Write", "MultiEdit", "NotebookEdit"}
CLAUDE_SHELL = {"Bash", "PowerShell"}
CLAUDE_READ = {"Read", "Grep"}
CHAT_CLAIM = re.compile(r"\b(?:i (?:have |'ve )?(?:changed|fixed|updated|created|implemented|added|edited|wrote|built)|"
                        r"(?:changes?|fix|implementation|work) (?:is|are) (?:done|complete)|all (?:tests|checks) pass)", re.I)
CALL_KEYS = {"cmd", "command", "patch"}


def leaked_call(answer: str) -> bool:
    """The final reply is a tool call written out as text ({"cmd": "python - <<'PY' ..."}), so nothing it names ran.
    Luna ended a write-a-script task this way (2 Nov, scratch cxb-05). Data a task asked for ({"food": 12.5}) is not
    a call: it needs a command or patch key, or a tool name beside its arguments."""
    text = str(answer or "").strip()
    if text.startswith("```"):
        text = text.strip("`").removeprefix("json").strip()
    if not text.startswith("{") or len(text) > 20_000:
        return False
    try:
        value = json.loads(text, strict=False)
    except ValueError:
        return False
    if not isinstance(value, dict):
        return False
    keys = set(value)
    return bool(keys & CALL_KEYS and any(isinstance(value[k], str) for k in keys & CALL_KEYS)
                or {"tool", "name"} & keys and {"arguments", "args", "input"} & keys)


def enabled() -> bool:
    return os.environ.get(OFF_ENV, "1").strip().lower() not in {"0", "off", "false", "no"}


def builder_of(model: str = "", transport: str = "") -> str:
    """Which provider built the turn, so a different one checks it."""
    text = f"{model} {transport}".lower()
    return "claude" if "claude" in text or "anthropic" in text or "haiku" in text or "sonnet" in text or "opus" in text else \
        "codex" if "codex" in text or "gpt" in text else (str(model).split("/")[0] or "other")


def checker_provider(built_by: str, root: str | Path, chat: dict | None = None) -> str | None:
    """The provider that checks: not the one that built where the chat may go there, else the builder's own; none for a
    chat that may go to neither, such as one on this PC. The owner names one with NEYVIA_TURN_CHECKER.

    ``chat`` says which model the turn is with (chat_sharing.held_back); without it, ``built_by`` does."""
    if not enabled():
        return None
    forced = os.environ.get(CHECKER_ENV, "").strip().lower()
    if forced in {"0", "off", "false", "no"}:
        return None
    from .chat_sharing import held_back
    claude = (built_by or "").lower() in {"claude", "claude-code", "anthropic"}
    chat = chat or {"app": "claude-code" if claude else built_by}
    wanted = [forced] if forced in {"claude", "codex"} else ["codex", "claude"] if claude else ["claude", "codex"]
    return next((name for name in wanted if not held_back(root, {"claude": "anthropic", "codex": "openai"}[name], **chat)), None)


def codex_weekly(root: Path | None = None) -> float | None:
    """Codex's weekly use from the live limits file Neyvia keeps (read only)."""
    candidates = [Path(os.environ["NEYVIA_LIVE_LIMITS_FILE"])] if os.environ.get("NEYVIA_LIVE_LIMITS_FILE") else []
    candidates += [Path(root) / ".neyvia" / "live-limits.json"] if root else []
    candidates += [Path.home() / "Projects" / "Neyvia" / ".neyvia" / "live-limits.json"]
    for path in candidates:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        for row in data.get("limits") or []:
            if row.get("app") == "codex" and row.get("window") == "weekly" and isinstance(row.get("usedPercent"), (int, float)):
                return float(row["usedPercent"])
    return None


def _hidden() -> dict:
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    return hidden_windows_subprocess_kwargs()


def _which(name: str) -> str | None:
    import shutil
    return shutil.which(name)


# ---------------------------------------------------------------------------------------------------------------------
# The second checker


def shown_command(command: str) -> str:
    """The command as the finish card shows it: the shell wrapper and a leading change into the work folder left out."""
    from .turn_completion import _inner
    return CD_PREFIX.sub("", _inner(command).strip(), count=1)


def card_command(command: str, root: Path | None = None) -> str:
    """A command for a finish-card row anyone may see: shown_command, the work folder as <project> and the home
    folder as ~. 12 Dec: a failed check row printed '"C:\\Windows\\...\\powershell.exe" -Command 'python
    C:/Users/<name>/.ney…' under a finished answer."""
    text = shown_command(str(command or ""))
    for base, name in ((root, "<project>"), (Path.home(), "~")):
        if base is None:
            continue
        for form in (str(base), Path(base).as_posix(), str(base).replace("\\", "\\\\")):
            text = text.replace(form, name)
            text = text.replace(form.lower(), name)
    return text


class Checker:
    """A read-only checker on another provider. ``warm()`` starts its process early; ``ask()`` sends one prompt."""

    def __init__(self, provider: str, *, root: Path):
        self.provider, self.root = provider, Path(root)
        self.process: subprocess.Popen | None = None
        self.lines: queue.Queue = queue.Queue()
        self.started_at = None
        self.model = CLAUDE_CHECK_MODEL if provider == "claude" else CODEX_CHECK_MODEL
        self.skipped = ""
        self.ended = False  # the turn is over: nothing is started any more
        self._timer: threading.Timer | None = None
        self._starting = threading.Lock()

    def argv(self, cli: str) -> list[str]:
        """The checker's command line: no tools at all for Claude, a read-only sandbox and no MCP servers for Codex."""
        if self.provider == "claude":
            return [cli, "-p", "--model", self.model, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                    "--no-session-persistence", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose",
                    *(["--effort", effort] if (effort := os.environ.get(CLAUDE_EFFORT_ENV, CLAUDE_CHECK_EFFORT).strip()) else [])]
        return [cli, "exec", "--json", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral", "--model", self.model,
                "-c", f'model_reasoning_effort="{CODEX_CHECK_EFFORT}"', "-c", "mcp_servers={}", "-c", "project_doc_max_bytes=0",
                "-c", 'base_instructions="You check finished work for Neyvia. You only read; you never run or change anything."',
                "-c", 'developer_instructions=""', "--cd", str(self._folder()), "-"]

    def _folder(self) -> Path:
        # An empty folder of its own: the checker must not pick up the project's instructions or touch its files.
        folder = self.root / ".agent_control" / "turn-loop" / "checker"
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def warm(self) -> None:
        """Start the checker now and leave it waiting for its prompt on stdin, so its start-up hides behind the turn."""
        with self._starting:
            if not self.ended:
                self._warm()

    def _warm(self) -> None:
        if self.process is not None or self.skipped:
            return
        # A turn that dies before it is checked must not leave the checker waiting: it is stopped after 45 minutes.
        self._forget_timer()
        self._timer = threading.Timer(2700, self.close)
        self._timer.daemon = True
        self._timer.start()
        if self.provider == "codex":
            self._warm_codex()
            return
        cli = _which("claude")
        if not cli:
            self.skipped = "Claude Code is not installed on this PC"
            return
        env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("NEYVIA_MOD", "CLAUDE_CODE_SSE", "CLAUDECODE"))}
        argv = self.argv(cli)
        try:
            self.process = subprocess.Popen(argv, cwd=self._folder(), env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", **_hidden())
        except OSError as exc:
            self.skipped = "Claude Code could not start: " + type(exc).__name__
            return
        self.started_at = time.monotonic()
        # Each process gets its own queue: the end marker of the first check's process must not end the second check.
        self.lines = queue.Queue()
        threading.Thread(target=self._pump, args=(self.process, self.lines), name="turn-loop-checker", daemon=True).start()

    @staticmethod
    def _pump(process, lines) -> None:
        from .connected_sessions.codex_host import lines_or_stop
        try:
            for line in lines_or_stop(process, "Claude Code", []):
                lines.put(line)
        except (OSError, ValueError):
            pass
        lines.put(None)

    def _forget_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            timer.cancel()

    def end(self) -> None:
        """The turn is over, however it ended: stop a checker that still waits, and start no other."""
        self.ended = True
        self.close()

    def close(self) -> None:
        with self._starting:
            process, self.process = self.process, None
            self._forget_timer()
        if process is None:
            return
        from .connected_sessions.claude_stream import kill_process_tree
        if self.provider == "codex":
            # An unused codex exec must not see its stdin close: it would send an empty prompt. Stop it instead.
            kill_process_tree(process)
            return
        try:
            if process.stdin:
                process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            from .connected_sessions.claude_stream import kill_process_tree
            kill_process_tree(process)

    def ask(self, prompt: str) -> dict:
        began = time.monotonic()
        try:
            if self.provider == "claude":
                text, usage = self._ask_claude(prompt)
            else:
                text, usage = self._ask_codex(prompt)
        except Exception as exc:  # noqa: BLE001 - a checker failure never fails the turn
            text, usage = "", {"error": type(exc).__name__ + ": " + str(exc)[:200]}
        finally:
            self.close()
        verdict = parse_verdict(text)
        if not verdict and not self.skipped:
            self.skipped = usage.get("error") or "the checker gave no verdict"
        return {"provider": self.provider, "model": self.model, "verdict": verdict.get("verdict") if verdict else "skipped",
                "reason": verdict.get("reason", "") if verdict else self.skipped, "raw": text[:600],
                "seconds": round(time.monotonic() - began, 2),
                "warmSeconds": round(max(0.0, began - self.started_at), 2) if self.started_at else 0.0, "usage": usage}

    def _ask_claude(self, prompt: str) -> tuple[str, dict]:
        if self.process is None:
            self.warm()
        if self.process is None:
            return "", {"error": self.skipped}
        message = {"type": "user", "message": {"role": "user", "content": [{"type": "text", "text": prompt}]},
                   "parent_tool_use_id": None, "uuid": str(uuid.uuid4())}
        self.process.stdin.write(json.dumps(message) + "\n")
        self.process.stdin.flush()
        deadline = time.monotonic() + CHECKER_SECONDS
        while time.monotonic() < deadline:
            try:
                line = self.lines.get(timeout=max(0.1, deadline - time.monotonic()))
            except queue.Empty:
                break
            if line is None:
                break
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if event.get("type") == "result":
                usage = event.get("usage") or {}
                return str(event.get("result") or ""), {"costUsd": event.get("total_cost_usd"), "durationMs": event.get("duration_ms"),
                    "inputTokens": usage.get("input_tokens"), "outputTokens": usage.get("output_tokens"),
                    "cacheReadTokens": usage.get("cache_read_input_tokens"), "cacheWriteTokens": usage.get("cache_creation_input_tokens")}
        return "", {"error": "the Claude checker did not answer within %d s" % CHECKER_SECONDS}

    def _warm_codex(self) -> None:
        weekly = codex_weekly(self.root)
        if weekly is not None and weekly >= CODEX_WEEKLY_STOP:
            self.skipped = f"Codex has used {weekly:.0f}% of its week, {100 - weekly:.0f}% left (the checker stops at {CODEX_WEEKLY_STOP:.0f}% used)"
            return
        cli = _which("codex")
        if not cli:
            self.skipped = "Codex is not installed on this PC"
            return
        # Read-only sandbox, no MCP servers, no project instructions; codex exec reads the prompt from stdin when it comes.
        argv = self.argv(cli)
        try:
            self.process = subprocess.Popen(argv, cwd=self._folder(), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace", **_hidden())
        except OSError as exc:
            self.skipped = "Codex could not start: " + type(exc).__name__
            return
        self.started_at = time.monotonic()

    def _ask_codex(self, prompt: str) -> tuple[str, dict]:
        if self.process is None:
            self._warm_codex()
        if self.process is None:
            return "", {"error": self.skipped}
        process, self.process = self.process, None
        try:
            stdout, _ = process.communicate(prompt, timeout=CHECKER_SECONDS)
        except subprocess.TimeoutExpired:
            from .connected_sessions.claude_stream import kill_process_tree
            kill_process_tree(process)
            return "", {"error": "the Codex checker did not answer within %d s" % CHECKER_SECONDS}
        text, usage = "", {}
        for line in (stdout or "").split("\n"):
            try:
                event = json.loads(line)
            except ValueError:
                continue
            item = event.get("item") or {}
            if item.get("type") in {"agent_message", "agentMessage"} and item.get("text"):
                text = item["text"]
            if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
                usage = {"inputTokens": event["usage"].get("input_tokens"), "outputTokens": event["usage"].get("output_tokens"),
                         "cachedInputTokens": event["usage"].get("cached_input_tokens")}
        if not text:
            usage["error"] = "Codex checker gave no answer (exit %s)" % process.returncode
        return text, usage


VERDICT = re.compile(r"^[^\w\n]*proof\s+(holds|missing)\b\s*[:.\-–—]?\s*(.*)$", re.I | re.M)


def parse_verdict(text: str) -> dict | None:
    match = VERDICT.search(str(text or ""))
    if not match:
        return None
    holds = match[1].lower() == "holds"
    reason = match[2].strip()
    if not holds and not reason:
        rest = str(text).split(match[0], 1)[-1].strip().splitlines()
        reason = rest[0].strip() if rest else ""
    return {"verdict": "holds" if holds else "missing", "reason": reason[:300]}


CHECK_PROMPT = """You check another agent's finished work for Neyvia. You cannot run anything; you only read what is below.

Question: does the OBSERVED EVIDENCE establish the result actually requested, including later steers and restrictions?
Compare every ask with the actual output. What concrete defect would a demanding specialist reject? Stop if none. Never predict the person's reaction.
Rules:
- Evidence is only what Neyvia observed: tool operations and their outputs, commands with their exit codes, and file readbacks. Check what was observed after the relevant change.
- The agent's own words ("tested", "works", "verified") are claims, not evidence.
- Determine whether the requested result is an accurate report or prose artifact ABOUT supplied observations, or a change to the behavior being discussed. Mentioning code or quoting source checks in a report does not itself request or prove a code change. Distinguish quoted source observations from actions the agent actually performed.
- For a factual report, observed source reads and an observed readback of the finished report may establish accuracy if the available evidence supports its material claims and requested distinctions. Do not demand a command or a code change when the request forbids or does not require one. Missing source content or unsupported claims remain missing proof.
- Readback only proves what content says. It cannot establish that changed runnable logic works, that a hydrated UI was interacted with, or that benchmark measurements are real. Those require relevant observed execution, interaction, or genuine measured evidence respectively. Do not infer these from a report about them.
- For requested behavioral changes, proof requires an appropriate observed exercise of the changed behavior with results fitting the request; respect any additional UI or other acceptance requirements. A failed or irrelevant check, insufficient observations, or a diff that does not meet the request is missing proof.
Answer with exactly one first line:
PROOF HOLDS
or
PROOF MISSING: <one short plain sentence naming what is not shown>
Then at most two short lines of reasons. Nothing else.

=== REQUEST ===
{request}

=== DIFF ({files} changed; Neyvia hides keys and passwords as [REDACTED] here, the files hold the real value) ===
{diff}

=== OBSERVED EVIDENCE (recorded by Neyvia, not written by the agent) ===
{evidence}

=== AGENT'S FINAL REPORT (claims only) ===
{answer}
"""


# ---------------------------------------------------------------------------------------------------------------------
# One turn


class TurnLoop:
    """One turn's plan-act-check-repair state. Routes call observe*/finish; everything else stays here."""

    def __init__(self, root: str | Path, *, run_id: str = "", route: str, built_by: str, request: str = "",
                 state_root: str | Path | None = None, gate=None, session_id: str = "", version_rounds: int = 2, full_access: bool = False, chat: dict | None = None):
        self.root = Path(root).resolve()
        self.state_root = Path(state_root) if state_root else self.root
        self.run_id = run_id or uuid.uuid4().hex
        self.session_id = session_id or self.run_id
        self.version_rounds = version_rounds
        self.route, self.built_by, self.request = route, built_by, str(request or "")
        self.steers: list[str] = []  # messages the person added while the turn ran (steered); the checker reads them too
        self._inputs: dict[str, int] = {}
        self.started = time.monotonic()
        self.touched = False
        self.caught: list[dict] = []
        self.rounds: list[dict] = []
        self.check: dict | None = None
        self.checks: list[dict] = []
        self.sent_back = False
        self.cancelled = False
        self.cut_short = False
        self.snapshot: dict[str, bytes] | None = None
        self.overhead = 0.0
        self.gate = gate
        self._tools: dict[str, tuple] = {}
        self._claude: dict[str, str] = {}
        self._work: queue.Queue | None = None
        self.closed = False
        self.full_access = full_access  # this chat's commands run without asking: only then may Neyvia run its check again
        self._watch = None
        self._ready = threading.Event()
        self._error = ""
        self.skipped_easy = False  # a clean run covered every change, so the second checker was not asked
        self._unseen = False  # a tool of this turn was not looked at, so what it changed cannot be told apart
        self.early = False  # a tool started before the starting scan finished: a change it made may be missed
        self.looked_ns = 0  # when the agent last looked at a result itself (situation_lessons.py)
        provider = checker_provider(built_by, self.state_root, chat)
        self.checker = Checker(provider, root=self.state_root) if provider else None
        if gate is not None:
            self._ready.set()
        else:
            # The first scan of a large checkout takes about 1.4 s (11,000 files); it runs while the model thinks,
            # so the first words of a reply never wait for it. Every observation waits for it first.
            threading.Thread(target=self._baseline, name="turn-loop-baseline", daemon=True).start()

    def _baseline(self) -> None:
        began = time.perf_counter()
        try:
            from .turn_completion import TurnCompletion
            self.gate = TurnCompletion(self.root, run_id=self.run_id)
            if self.route in {"neyvia-native", "neyvia-codex"}:
                from .chat_changes import watch
                self.gate.changes = watch(self.gate)
            if not self.gate.use_git:
                self.snapshot = self._snapshot()
        except Exception as exc:  # noqa: BLE001 - no gate means the turn runs as before
            self._error = type(exc).__name__ + ": " + str(exc)[:200]
            self.gate = None
        finally:
            self.overhead += time.perf_counter() - began
            self._ready.set()
            if self.closed:
                self.gate = self.snapshot = None

    def close(self) -> None:
        """The turn is over: let go of its file snapshot, its worker thread and a checker nobody asked. Every route that
        starts a loop calls this however the turn ended; without it each turn stayed in memory for as long as the service
        ran, and a turn whose agent died left its checker running for 45 minutes."""
        self.closed = True
        if self._work is not None:
            self._work.put(None)
        self.gate = self.snapshot = None
        if self.checker is not None:
            self.checker.end()

    def _snapshot(self) -> dict[str, bytes] | None:
        """Small folders that are not git checkouts keep their starting bytes, so the checker can read a real diff."""
        paths = list(self.gate.metadata)
        if len(paths) > SNAPSHOT_FILES:
            return None
        found, total = {}, 0
        for path in paths:
            try:
                data = (self.root / path).read_bytes()
            except OSError:
                continue
            total += len(data)
            if total > SNAPSHOT_BYTES:
                return None
            found[path] = data
        return found

    def ready(self, timeout: float = 30.0) -> bool:
        self._ready.wait(timeout)
        return self.gate is not None

    # -- observing ------------------------------------------------------------------------------------------------

    def _mark(self, tool: str, command: Any = None) -> None:
        if command or not LOOKING.search(str(tool or "")):
            if not self.touched and self.checker is not None and not self.cancelled:
                self.checker.warm()  # the first change: start the checker so its start-up hides behind the work
            self.touched = True

    def observe(self, data: dict) -> None:
        if not self.ready():
            self._unseen = True
            return
        arguments = data.get("input") if isinstance(data.get("input"), dict) else {}
        identity = str(data.get("callId") or "")
        if data.get("status") == "started":
            self._tools[identity] = (data.get("tool"), data.get("command") or arguments.get("command"))
            if (data.get("command") or arguments.get("command")) and not data.get("readback"):
                self._mark(data.get("tool"), True)
        else:
            tool, command = self._tools.pop(identity, (None, None))
            if not str(command or "").startswith(("cat \"", "grep -n -E ")):
                self._mark(data.get("tool") or tool, data.get("command") or arguments.get("command") or command)
            if LOOKED.search(str(data.get("tool") or tool or "")) or LOOKED_FILE.match(str(command or "")):
                self.looked_ns = time.perf_counter_ns()
        self.gate.observe(data)

    # Claude Code chats: the CLI runs its own tools, so Neyvia sees them on its event stream. The gate's file scan can take
    # over a second on a large checkout, so observations run on a worker thread and never hold up the chat's events.

    def observe_later(self, data: dict) -> None:
        if self.closed:
            return
        if not self._ready.is_set():
            self.early = True
        if self._work is None:
            self._work = queue.Queue()
            threading.Thread(target=self._drain, name="turn-loop-observe", daemon=True).start()
        self._work.put({**data, "atNs": time.perf_counter_ns()})

    def _drain(self) -> None:
        while True:
            data = self._work.get()
            try:
                if data is None:
                    return
                if not self.closed:
                    self.observe(data)
            except Exception:  # noqa: BLE001 - a broken observation leaves the gate without that call, never the chat
                self._unseen = True
            finally:
                self._work.task_done()

    def settle(self) -> None:
        if self._work is not None and not self.closed:
            self._work.join()

    def observe_claude_start(self, tool_id: str, name: str, tool_input: dict) -> None:
        tool_input = tool_input if isinstance(tool_input, dict) else {}
        if name in CLAUDE_SHELL:
            data = {"tool": "shell", "command": str(tool_input.get("command") or ""), "background": bool(tool_input.get("run_in_background"))}
        elif name in CLAUDE_EDIT:
            data = {"tool": "edit", "input": {"path": tool_input.get("file_path") or tool_input.get("notebook_path") or ""}}
        elif name in CLAUDE_READ and self.touched:  # before any change a read proves nothing (and costs a rescan)
            # Claude reads files with its own tools where Codex runs Get-Content or rg: the same readback, so the gate
            # weighs it the same way (enough for CSS or JSON, never for code) and the checker sees what was read.
            if name == "Read":
                command = 'cat "%s"' % (tool_input.get("file_path") or "")
            else:
                command = "grep -n -E %s %s" % (json.dumps(str(tool_input.get("pattern") or "")), tool_input.get("path") or tool_input.get("glob") or ".")
            data = {"tool": "shell", "command": command, "readback": True}
        else:
            data = {"tool": name, "input": tool_input}
        self._claude[tool_id] = data["tool"]
        self.observe_later({**data, "callId": tool_id, "status": "started"})

    def observe_claude_result(self, tool_id: str, text: str, is_error: bool) -> None:
        tool = self._claude.pop(tool_id, None)
        if tool is None:
            return
        data = {"callId": tool_id, "status": "error" if is_error else "completed", "output": str(text or "")[-4000:],
                "error": str(text or "")[-600:] if is_error else None}
        if tool == "shell":
            # Claude marks a non-zero exit as an error result ("Exit code 1 ..."); success has no code in its text.
            found = re.search(r"exit code[: ]+(-?\d+)", str(text or "")[:200], re.I)
            data["exitCode"] = int(found[1]) if found else (1 if is_error else 0)
        self.observe_later(data)

    def attach_gateway(self, gateway) -> None:
        """Neyvia's own model: every native tool goes through gateway.call_native; watch it there."""
        original = gateway.call_native

        def call(tool_id, arguments=None, *, action_id=""):
            identity = uuid.uuid4().hex
            self.observe({"tool": tool_id, "callId": identity, "input": arguments or {}, "status": "started", "here": True})
            args, began = arguments or {}, time.monotonic()
            file = self.root / str(args.get("path") or ".") if tool_id in {"workspace.write", "workspace.patch", "workspace.edit"} else None
            if file is not None and not any(file.is_relative_to(place) for place in (self.root, Path(self.root).resolve())):
                file = None  # the tool refuses it, and only looking at a path on another computer would already sign in there
            was = file.read_bytes() if file is not None and file.is_file() else None
            try:
                result = original(tool_id, arguments, action_id=action_id)
            except Exception as exc:
                self.observe({"callId": identity, "status": "failed", "error": type(exc).__name__})
                raise
            self.observe({"callId": identity, "status": "completed", "output": result})
            done = isinstance(result, dict) and result.get("ok") is not False
            if file is not None and done:
                self.prove(lambda watch: watch.edit(str(file), was=was))
            elif tool_id == "workspace.read" and done:
                self.prove(lambda watch: watch.read(str(args.get("path") or ""), int(args.get("startLine") or 1), int(args.get("endLine") or 10 ** 9)))
            elif tool_id == "terminal.exec" and done:
                ran = result.get("toolResult") or result.get("result") or {}
                self.prove(lambda watch: watch.ran(str(args.get("command") or ""), ok=ran.get("exitCode") == 0, ms=int((time.monotonic() - began) * 1000),
                                                   cwd=str(args.get("cwd") or ""), shell=str(args.get("shell") or "auto")))
            notes = self.prove(lambda watch: watch.notes())
            return {"neyviaNote": " ".join(notes), **result} if notes and isinstance(result, dict) else result

        gateway.call_native = call

    # -- the change itself (prove/turn.py): would the check notice it, and what rests on the lines it touches ----------

    def prove(self, tell):
        """Tell this chat's watcher something, or ask it. It never breaks a turn and never waits."""
        if os.environ.get("NEYVIA_PROVE_TURNS", "").strip() == "0":
            return None
        try:
            if self._watch is None:
                from .prove import turn
                if self.route == "claude-chat":  # the mod inside Claude Code tells the watcher, by the same session id
                    self._watch = turn.known(self.session_id)
                    if self._watch is None:
                        return None
                else:
                    self._watch = turn.Watcher(self.root, state_root=turn.state_root(self.state_root), chat={"id": self.session_id, "title": turn.title_of(self.request)}, may_run=self.full_access)
            return tell(self._watch)
        except Exception:  # noqa: BLE001 - help for the agent, never a reason to lose the turn
            logging.getLogger(__name__).info("The turn's change could not be looked at", exc_info=True)
            return None

    def notes(self) -> list[str]:
        """What a Codex turn should be told now, each once; the route steers it into the running turn."""
        from .prove.turn import HEAD
        return [HEAD + text.removeprefix("Neyvia: ") for text in self.prove(lambda watch: watch.notes()) or []]

    def _prove_codex(self, item: dict) -> None:
        kind, ok = item.get("type"), not item.get("error") and item.get("status") not in {"failed", "declined"}
        if kind == "fileChange" and ok:
            from .prove.turn import diff_pairs
            for change in item.get("changes") or []:
                kind_of = change.get("kind")
                kind_of = kind_of.get("type") if isinstance(kind_of, dict) else kind_of
                told = {"was": None} if kind_of == "add" else {"was": str(change.get("diff") or "").encode()} if kind_of == "delete" else {"pairs": diff_pairs(str(change.get("diff") or ""))}
                self.prove(lambda watch: watch.edit(str(change.get("path") or ""), **told))
        elif kind == "commandExecution":
            for action in item.get("commandActions") or []:
                if isinstance(action, dict) and action.get("type") == "read" and action.get("path"):
                    self.prove(lambda watch: watch.read(str(action["path"])))
            self.prove(lambda watch: watch.ran(str(item.get("command") or ""), ok=ok and item.get("exitCode") == 0, ms=int(item.get("durationMs") or 0), cwd=str(item.get("cwd") or "")))

    def steered(self, text: str) -> None:
        """A message the person added while this turn ran. The request the checker judges is the original plus these;
        before this a steered extra file read as unrequested work (2 Nov, scratch steer-1323)."""
        text = str(text or "").strip()
        if text and text not in self.steers:
            self.steers.append(text)

    def asked(self) -> str:
        """The request as the person shaped it: the first message, then what they added while it worked."""
        if not self.steers:
            return self.request
        return (self.request + "\n\n" + "\n".join("Added by the person while it worked: " + text for text in self.steers)).strip()

    def observe_codex(self, method: str, params: dict) -> None:
        item = params.get("item") or {}
        if method == "item/completed" and item.get("type") == "userMessage":
            # A turn's first user message is its own input (the request or the send-back); a later one in the same
            # turn is a steer. Counted before ready(), since the first one arrives while the baseline scan runs.
            turn = str(params.get("turnId") or "")
            self._inputs[turn] = self._inputs.get(turn, 0) + 1
            if self._inputs[turn] > 1 and not str(((item.get("content") or [{}])[0] or {}).get("text") or "").startswith("Neyvia note"):
                self.steered(" ".join(str(part.get("text") or "") for part in item.get("content") or []
                                      if isinstance(part, dict) and part.get("type") == "text"))
        # A baseline protects observed tools. Streaming text, token counts and
        # status notifications carry no evidence and need not wait for disk.
        if (method not in {"item/started", "item/completed"}
                or item.get("type") in {"reasoning", "userMessage", "plan", "todoList"}
                or (item.get("type") == "agentMessage" and method != "item/completed")):
            return
        if not self.ready():
            self._unseen = True
            return
        if method == "item/started" and item.get("type") in {"commandExecution", "fileChange", "mcpToolCall"}:
            self._mark(item.get("tool") or item.get("type"), item.get("command"))
        self.gate.observe_codex(method, params)
        if method == "item/completed":
            self._prove_codex(item)

    # -- finishing ------------------------------------------------------------------------------------------------

    def chat_only(self, answer: str) -> bool:
        return not self.touched and not CHAT_CLAIM.search(str(answer or "")) and not leaked_call(answer)

    def finish(self, answer: str, *, reported: str = "completed", cl: dict | None = None, failure: bool = False,
               allow_repair: bool = True, pending: bool = False, message_kind: str | None = None) -> tuple[str | None, dict]:
        """Returns (send-back text or None, completion receipt). Call again after the send-back round."""
        self.settle()
        began = time.perf_counter()
        answer = str(answer or "")
        failure = failure or self.cancelled or reported in {"interrupted", "cancelled", "stop_unconfirmed"}
        final_answer = message_kind == "final_answer"
        if final_answer:
            allow_repair = False
        if self.chat_only(answer) and not (cl and cl.get("active")):
            self.overhead += time.perf_counter() - began
            return None, {"schema": "neyvia.turn-completion/v1", "applicable": False, "verifiedOutcome": "not_applicable",
                          "doneStatus": "not_applicable", "issues": [], "changedFiles": {}, "chatOnly": True}
        if not self.ready() or self.gate is None:
            return None, {"schema": "neyvia.turn-completion/v1", "applicable": False, "verifiedOutcome": "not_applicable",
                          "doneStatus": "not_applicable", "issues": [], "changedFiles": {}, "gateError": self._error}
        self.gate.unsure = self.gate.unsure or self._unseen
        receipt = self.gate.assess(answer, reported=reported, cl=cl, pending=pending, failure=failure)
        cl_blocked = bool(cl and cl.get('active') and cl.get('status') == 'blocked')
        if cl_blocked:
            allow_repair = False  # Same authority cannot repair a host permission refusal.
        issues = list(receipt["issues"])
        if (reported == "completed" and not (failure or pending or (cl and cl.get("active")))
                and receipt["changedFiles"]):
            from .meditation import review_changed
            review = review_changed(self.gate, self.asked(), receipt["changedFiles"], len(self.rounds) + 1,
                                    claim=answer if allow_repair else "")
            if review:
                receipt["meditation"] = review
                if review["findings"]:
                    if review["stop"]:
                        allow_repair = False
                    issues.append({"code": "output-mismatch", "evidence": " ".join(review["findings"])})
                    receipt["issues"] = issues
                    if receipt["verifiedOutcome"] == "done":
                        receipt.update(verifiedOutcome="unverified", doneStatus="unverified")
        if reported == "completed" and self.touched and not answer.strip():
            # Stopped right after a tool call, with no final answer: the coach's most common catch.
            issues.append({"code": "stopped", "reason": "no final answer"})
            receipt["issues"] = issues
            if receipt["verifiedOutcome"] in {"done", "not_applicable"}:
                receipt.update(verifiedOutcome="unverified", doneStatus="unverified", applicable=True)
        if reported == "completed" and leaked_call(answer):
            issues.append({"code": "leaked-call", "evidence": "Your last reply was a tool call written as text, so nothing in it ran. "
                           "Make that call with the real tool, finish the task, then answer with what you ran and its result."})
            receipt["issues"] = issues
            if receipt["verifiedOutcome"] in {"done", "not_applicable"}:
                receipt.update(verifiedOutcome="unverified", doneStatus="unverified", applicable=True)
        round_index = len(self.rounds)
        self.rounds.append({"round": round_index + 1, "outcome": receipt["verifiedOutcome"], "issues": [i["code"] for i in issues],
                            "changedFiles": sorted(receipt["changedFiles"])[:20], "atSeconds": round(time.monotonic() - self.started, 1)})
        text = None
        read_back = [] if cl_blocked else self._read_back(receipt)
        checked_this_round = False
        if read_back and not final_answer and not failure and not pending and self.checker is not None and len(self.checks) < 2:
            # The gate wants a run, but the agent read the changed files back after its last edit. For a stylesheet or a
            # label that is the right proof, so the second checker decides before anything is sent back.
            self.overhead += time.perf_counter() - began
            self.check = self._second_check(answer, receipt)
            checked_this_round = True
            began = time.perf_counter()
            self.checks.append(self.check)
            if self.check["verdict"] == "holds":
                receipt["issues"] = issues = [i for i in issues if i["code"] != "unverified"]
                receipt.update(verifiedOutcome="done", doneStatus="done", readbackAgreed=read_back)
                self.rounds[-1].update(outcome="done", issues=[], readbackAgreed=read_back)
        if allow_repair and not self.sent_back and not failure and not pending and reported == "completed":
            text = self._repair_text(receipt)
        easy = text is None and self.check is None and self._clean_run(receipt)
        if easy:
            self.skipped_easy = True
        if text is None and not final_answer and not cl_blocked and not easy and not failure and receipt["applicable"] and receipt["changedFiles"] and self.checker is not None \
                and len(self.checks) < 2 and not checked_this_round and (self.check is None or self.check.get("verdict") == "missing"):
            # Only a turn that changed something gets the second checker; a chat reply never does.
            self.overhead += time.perf_counter() - began
            self.check = self._second_check(answer, receipt)
            began = time.perf_counter()
            self.checks.append(self.check)
            checked_this_round = True
        if text is None and checked_this_round and (self.check or {}).get("verdict") == "missing" and allow_repair and not self.sent_back and not pending:
            text = ("Neyvia's second check (another model read the request, diff and observed evidence) says proof is missing: "
                    + (self.check["reason"] or "the requested result is not established")
                    + "\nAddress the missing evidence for the result actually requested, respecting its restrictions. "
                      "For a factual report, compare the report with observed sources and read it back; for changed runnable "
                      "behavior, exercise that behavior where allowed. Report what was observed and any remaining limits. "
                      "This is the one send-back; if you cannot prove it, say what is not checked.")
        elif text is not None and checked_this_round and (self.check or {}).get("verdict") == "missing":
            text += "\nNeyvia's second check also found proof missing: " + (self.check.get("reason") or "the requested result is not established")
        if round_index == 0:
            self.caught = list(issues)
            if (self.check or {}).get("verdict") == "missing":
                self.caught.append({"code": "checker", "reason": self.check.get("reason", "")})
        from .version_loop import turn_round
        try:
            text, receipt = turn_round(self, answer, receipt, text)
        except Exception as exc:  # noqa: BLE001 - keeping saved copies is after-turn work; it never fails the turn
            # 18 Nov (robot24): the store refused a changed auth.py after the final reply had arrived, the error
            # escaped finish(), and the whole turn was saved as failed with an empty reply.
            receipt["versionError"] = f"{type(exc).__name__}: {exc}"[:300]
        if text is None and not (final_answer or failure or pending) and reported == "completed" and receipt.get("changedFiles"):
            text = self._look_first(answer, receipt, allow_repair) or None
        if text is not None:
            file_check = [i["code"] for i in issues] == ["output-mismatch"]
            text = (FILE_CHECK_HEAD if file_check else SENDBACK_HEAD) + "\n" + text
            self.sent_back = True
            self.gate.repairs = max(self.gate.repairs, 1)
            if self.checker is not None and len(self.checks) < 2 and os.environ.get(REWARM_ENV, "").strip() != "0":
                # ask() closed the first process; start the next one now so its start-up (3-4 s) hides behind the repair round.
                self.checker.warm()
        elif self.checker is not None and self.checker.process is not None:
            self.checker.close()  # warmed but not used in the last round (chat-only, failed, clean, or nothing changed)
        self.overhead += time.perf_counter() - began
        receipt["turnLoop"] = self.receipt(final=text is None)
        if text is not None:  # a turn that goes back anyway takes along what the agent has not been told
            text += "".join("\n" + note for note in self.prove(lambda watch: watch.notes()) or [])
        receipt["proof"] = self.proof(receipt.get("deliveryAnswer", answer), receipt) if text is None else None
        if text is None:
            if self.route != "claude-chat" and reported == "completed":
                self.prove(lambda watch: watch.ended(answer))
            self._record(receipt)
        return text, receipt

    def _look_first(self, answer: str, receipt: dict, allow_repair: bool) -> str:
        """A lesson from the person finding tested work wrong on sight: look at it before calling it finished."""
        from .situation_lessons import before_done
        edited = max((call["atNs"] for call in self.gate.calls if call["tool"] == "edit"), default=0)
        return before_done(self.state_root, self.root, receipt["changedFiles"], claimed=bool(answer.strip()),
                           looked=self.looked_ns > edited, can_send_back=allow_repair and not self.sent_back)

    def _clean_run(self, receipt: dict) -> bool:
        """An easy turn: the gate is satisfied by runs that cover every changed file, and no run's output shows trouble.
        Such turns skip the second checker (it agreed on every one of them in the 1 Nov bench); NEYVIA_TURN_CHECKER_ALWAYS=1 asks anyway."""
        if os.environ.get(ALWAYS_ENV, "").strip() in {"1", "true", "yes"}:
            return False
        if receipt.get("verifiedOutcome") != "done" or receipt.get("issues") or not receipt.get("changedFiles"):
            return False
        runs = [c for c in receipt.get("evidence") or [] if c.get("kind") == "command"]
        covered = {p for c in runs for p in c.get("files") or {}}
        if not runs or any(p not in covered for p in receipt["changedFiles"]):
            return False
        return not any(TROUBLE.search(str(c.get("output") or "")) for c in runs)

    def _read_back(self, receipt: dict) -> list[str]:
        """Files the gate calls unverified that a successful command named after the last edit (a readback), or []."""
        issues = receipt.get("issues") or []
        if not issues or any(i["code"] != "unverified" for i in issues) or self.gate is None:
            return []
        files = [f for i in issues for f in i.get("files") or []]
        calls = [c for c in self.gate.calls if c.get("file") not in (receipt.get("changedByOthers") or {})]
        last_edit = max((c["atNs"] for c in calls if c["tool"] == "edit"), default=0)
        after = [c for c in calls if c["tool"] == "shell" and c.get("exit") == 0 and c["status"] == "completed" and c["atNs"] > last_edit]
        found = [f for f in files if any(f in c["command"] or Path(f).name in c["command"] for c in after)]
        return files if files and len(found) == len(files) else []

    def _repair_text(self, receipt: dict) -> str | None:
        if not receipt["applicable"] or receipt["verifiedOutcome"] not in {"failed", "unverified"}:
            return None
        if [i["code"] for i in receipt["issues"]] == ["output-mismatch"]:
            check = receipt["meditation"]
            trial = check.get("challenge")
            observation = (f" Removing only JSON whitespace gives {trial['after']} bytes."
                           if trial and trial["decision"] == "refuted" else "")
            edit = check.get("repairHint", receipt["issues"][0]["evidence"])
            return f"{edit}{observation} Save just the content. Recheck."
        known = [i for i in receipt["issues"] if i["code"] in {"failed-run", "edit-failed", "shell", "stopped"}]
        unverified = [i for i in receipt["issues"] if i["code"] == "unverified"]
        extra = [("The Neyvia CL task is not finished (" + str(i.get("evidence") or "no successful done()") + "). Read the result "
                  "with a read-only observer in a G line, fix what fails, then call done(\"summary\") in neyvia.cl; a reply alone "
                  "does not finish it.") if i["code"] == "acceptance" else i.get("evidence") or i["code"]
                 for i in receipt["issues"] if i not in known and i not in unverified]
        guidance = ["The gate did not verify " + ", ".join(i.get("files") or []) + " after the change. "
                    "Provide evidence appropriate to the requested result and its restrictions: compare a factual report "
                    "with observed sources and read it back, or exercise changed runnable behavior where allowed. "
                    "Do not claim behavior was exercised from a readback alone." for i in unverified]
        continuation = coach.continuation(known).replace(
            "When it is done, end with a short final answer: what changed, the command you ran, and its result.",
            "When finished, give a short account of what changed and the evidence actually observed.")
        return (continuation + ("\n" + "\n".join(guidance + [str(e) for e in extra]) if guidance or extra else "")
                + "\nContinue only this same task in this session. Do not repeat changes that are already made. This is the one "
                  "send-back: if you cannot prove it, say plainly what is not checked.")

    def _second_check(self, answer: str, receipt: dict) -> dict:
        began = time.monotonic()
        prompt = CHECK_PROMPT.format(request=self.asked()[-3000:] or "(not recorded)", files=len(receipt["changedFiles"]),
                                     diff=self.diff(receipt["changedFiles"]), evidence=self.evidence_text(receipt),
                                     answer=answer[-2500:] or "(no final report)")
        from .chat_sharing import clean
        result = self.checker.ask(clean(prompt))
        result["turnSeconds"] = round(began - self.started, 1)
        return result

    # -- what the checker and the finish card read ------------------------------------------------------------------

    def diff(self, changed: dict, limit: int = 12_000) -> str:
        parts: list[str] = []
        paths = sorted(changed)[:20]
        if self.gate.use_git:
            try:
                from .git_look import run
                tracked = run(self.root, "diff", "--no-color", "--", *paths, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=15).stdout
                parts.append(tracked)
            except (OSError, subprocess.TimeoutExpired):
                pass
        for path in paths:
            if self.gate.use_git and path in "".join(parts):
                continue
            before = (self.snapshot or {}).get(path)
            try:
                after = (self.root / path).read_bytes() if changed[path] != "deleted" else b""
            except OSError:
                after = b""
            old = before.decode("utf-8", "replace").splitlines(keepends=True) if before is not None else []
            new = after.decode("utf-8", "replace").splitlines(keepends=True)
            label = "a/" + path if before is not None else "/dev/null"
            parts.append("".join(difflib.unified_diff(old, new, label, "b/" + path, n=3)))
        text = "\n".join(p for p in parts if p.strip())
        return text[:limit] + ("\n... (diff cut at %d characters)" % limit if len(text) > limit else "") if text else "(no readable diff)"

    @staticmethod
    def _fit_evidence(entries: list[tuple[str, str]], limit: int, *, latest=None, background=()) -> str:
        """Keep commands paired with their results even when later readbacks are long."""
        if not entries:
            return "(nothing was run)"

        def shorten(text: str, size: int, head: int) -> str:
            if len(text) <= size:
                return text
            marker = " [...] "
            if size <= len(marker) + 1:
                return marker[:size]
            room = size - len(marker)
            first = max(1, room * head // 3)
            return text[:first] + marker + text[-(room - first):]

        # A long directory listing should not crowd out the latest verified run.
        # Distribute spare space from small entries, then render in event order.
        if sum(len(h) + len(o) + 1 for h, o in entries) <= limit + 1:
            return "\n".join(h + o for h, o in entries)
        capacity = max(2, limit // 48)
        if len(entries) > capacity:
            removed = len(entries) - capacity + 1
            entries = [("[earlier observations omitted]", "")] + entries[removed:]
            latest = latest - removed + 1 if latest is not None and latest >= removed else None
            background = {i - removed + 1 for i in background if i >= removed}
        weights = [4 if i == latest else 1 if i in background else 2 for i in range(len(entries))]
        shares = sum(weights)
        remaining = limit - (len(entries) - 1)
        lines = [""] * len(entries)
        shortest_first = sorted(range(len(entries)), key=lambda j: (len(entries[j][0]) + len(entries[j][1])) / weights[j])
        for i in shortest_first:
            header, output = entries[i]
            size = remaining * weights[i] // shares
            shares -= weights[i]
            header = shorten(header, max(min(80, size // 2), size // 5, size - len(output)), 1)
            budget = size - len(header)
            # A short list of individual results can have long paths or diagnostics.
            # Keep each line identifiable instead of losing the middle cases.
            if len(output) > budget and output.startswith("\n    "):
                rows = output[5:].strip().splitlines()
                if 1 < len(rows) <= min(8, budget // 48):
                    output = "\n    " + TurnLoop._fit_evidence([("", row.strip()) for row in rows], budget - 5)
            lines[i] = header + shorten(output, budget, 2)
            remaining -= len(lines[i])
        return "\n".join(lines)

    def evidence_text(self, receipt: dict) -> str:
        lines = []
        latest = None
        background = set()
        others = receipt.get("changedByOthers") or {}
        verified = {c["command"] for c in receipt.get("evidence") or [] if c.get("kind") == "command" and c.get("command")}
        # The gate's runs and edits, plus the other commands it saw (listings, status reads), in the order they ran.
        calls = sorted(self.gate.calls[-40:] + [dict(c, other=True) for c in getattr(self.gate, "seen_commands", [])[-20:]],
                       key=lambda c: c["atNs"])
        for call in calls:
            if call["tool"] == "edit" and call.get("file") in others:
                continue
            if call.get("other"):
                background.add(len(lines))
                said = [line for line in str(call.get("output") or "").strip().splitlines() if not line.startswith("Shell cwd was reset")]
                tail = "\n    ".join(said if len(said) <= 12 else said[:4] + ["[...]"] + said[-7:])
                lines.append((f"- ran (does not exercise a changed file) `{call['command']}` -> exit {call.get('exit')}",
                              f"\n    {tail}" if tail else ""))
            elif call["tool"] == "shell":
                if call.get("exit") == 0 and call["command"][:1000] in verified:
                    latest = len(lines)
                # Long scripts end with the command that matters (go run, node -e ...), so keep both ends.
                command = call["command"] if len(call["command"]) <= 600 else call["command"][:200] + " [...] " + call["command"][-400:]
                said = [line for line in str(call.get("output") or call.get("error") or "").strip().splitlines()
                        if not line.startswith("Shell cwd was reset")]
                tail = "\n    ".join(said if len(said) <= 24 else said[:4] + ["[...]"] + said[-19:])
                lines.append((f"- ran `{command}` -> exit {call.get('exit')}", f"\n    {tail}" if tail else ""))
            elif call["tool"] == "edit":
                lines.append((f"- {'changed' if call['status'] == 'completed' else 'FAILED to change'} {call.get('file') or '(a file)'}", ""))
        for check in receipt.get("evidence") or []:
            if check.get("kind") == "harness-readback":
                lines.append(("- Neyvia read back " + ", ".join(check["files"]) + (" (it parses)" if check.get("parsed") else ""), ""))
            elif check.get("kind") == "ui-interaction-reload":
                lines.append(("- a browser check clicked, reloaded and read back " + str(check.get("url") or "the page"), ""))
        for call in getattr(self.gate, 'observed_tools', []):
            # Transport observations include real readbacks and stateful tools.
            # They inform the independent checker; they do not satisfy file coverage themselves.
            lines.append(('- observed tool ' + call['name'] + ' ' + json.dumps(call['arguments'], ensure_ascii=False, default=str)
                          + ' -> ' + call['status'], '\n    ' + call['output']))
        covered = [p for c in receipt.get("evidence") or [] for p in c.get("files", {})]
        if receipt["changedFiles"]:
            lines.append(("Neyvia's own gate: " + ("every changed file was exercised after its last change"
                         if not [p for p in receipt["changedFiles"] if p not in covered] else
                         "not exercised after the last change: " + ", ".join(p for p in receipt["changedFiles"] if p not in covered)), ""))
        if others:
            lines.append(("Not this turn's work: another chat or the person changed " + ", ".join(sorted(others)[:20]) + " meanwhile", ""))
        limit = 14000 if getattr(self.gate, 'observed_tools', []) else 6000
        return self._fit_evidence(lines, limit, latest=latest, background=background)

    def proof(self, answer: str, receipt: dict) -> dict | None:
        """The finish card's proof: from what was observed, not from the report's wording."""
        if not enabled():
            return None
        if not receipt.get("applicable"):
            return None  # chat-only: the card keeps reading the report as before
        said = summary_meaning.proof(answer)
        checked = []
        for check in receipt.get("evidence") or []:
            if check.get("kind") == "command":
                checked.append(f"Ran {card_command(check['command'], self.root)[:120]} (exit 0)")
            elif check.get("kind") == "harness-readback":
                checked.append("Read back " + ", ".join(list(check["files"])[:3]))
            elif check.get("kind") == "ui-interaction-reload":
                checked.append("Clicked, reloaded and read back the page")
        if receipt.get("readbackAgreed"):
            checked.append("Read back " + ", ".join(receipt["readbackAgreed"][:3]) + " after the last change")
        cl = receipt.get("clReadback") or {}
        if cl.get("status") == "completed":
            # A CL task Neyvia rechecked after the turn: its observer goals and the effect checks of its changes.
            root = str(self.root).replace("\\", "\\\\")
            for check in cl.get("goalChecks") or []:
                if not (check.get("passed") and check.get("observed")):
                    continue
                for row in check.get("comparisons") or [{"expression": (check.get("name") or "a change") + " effect"}]:
                    text = str(row.get("expression") or "")
                    for prefix in (root + "\\\\", str(self.root) + "\\", self.root.as_posix() + "/"):
                        text = text.replace(prefix, "")
                    for whole in (root, str(self.root), self.root.as_posix()):
                        text = text.replace(whole, "<project>")
                    checked.append("CL done() checked " + text[:110])
        not_checked = []
        for issue in receipt.get("issues") or []:
            code = issue["code"]
            if code == "unverified":
                not_checked.append("nothing ran " + ", ".join(issue.get("files", [])[:4]) + " after it changed")
            elif code == "failed-run":
                not_checked.append(f"the last check failed (exit {issue.get('exit')}): {card_command(issue.get('command') or '', self.root)[:100]}")
            elif code == "edit-failed":
                not_checked.append(f"an edit to {issue.get('file')} failed and was not redone")
            elif code == "stopped":
                not_checked.append("the agent stopped before a final answer")
            elif code == "leaked-call":
                not_checked.append("the reply is a tool call written as text; nothing in it ran")
            elif code == "unsupported-claim":
                not_checked.append("it says done but changed nothing Neyvia could see")
            elif code == "ui-readback":
                not_checked.append("the page was not clicked, reloaded and read back")
            elif code == "acceptance":
                not_checked.append("the task's own checks did not pass")
            else:
                not_checked.append(str(issue.get("evidence") or code)[:140])
        change = self.prove(lambda watch: watch.card())
        if change and change["unproven"]:
            not_checked.append(f"the check passes without {', '.join(change['unproven'][:3])}: nothing proves {'it' if len(change['unproven']) == 1 else 'them'} yet, or "
                               + ("it isn't needed" if len(change["unproven"]) == 1 else "they aren't needed"))
        elif change and change["noticed"] == change["of"]:
            checked.insert(1, "Neyvia took " + ("the change" if change["of"] == 1 else f"each of the {change['of']} changes") + " out in a copy, and the check failed without it")
        if receipt.get("versionError"):
            not_checked.append("Neyvia could not keep a saved copy of this round's files: " + receipt["versionError"][:120])
        # The last check that gave a verdict counts: a later check that did not answer clears nothing.
        verdicts = [c for c in self.checks if c.get("verdict") in ("holds", "missing")]
        if verdicts and verdicts[-1]["verdict"] == "missing":
            not_checked.append("second check (" + verdicts[-1]["provider"].title() + "): " + (verdicts[-1]["reason"] or "proof missing"))
        not_checked = list(dict.fromkeys(not_checked))[:4]
        verdict = "partial" if not_checked else "shown" if checked else "unproven" if said["claimsDone"] else "none"
        line = {"partial": "Not everything was checked.", "shown": "Neyvia saw these checks run.",
                "unproven": "It says it is done but nothing was run or looked at.", "none": ""}[verdict]
        if verdict == "shown" and self.check and self.check.get("verdict") == "holds":
            line = "Neyvia saw these checks run, and a second model agrees the proof holds."
        return {"verdict": verdict, "claimsDone": said["claimsDone"], "checked": checked[:3], "notChecked": not_checked,
                "line": line, "source": "observed", "sentBack": self.sent_back,
                **({"changedByOthers": sorted(receipt["changedByOthers"])[:20]} if receipt.get("changedByOthers") else {})}

    def receipt(self, *, final: bool) -> dict:
        return {"schema": SCHEMA, "runId": self.run_id, "route": self.route, "builtBy": self.built_by, "final": final,
                "caught": [{k: v for k, v in i.items() if k in {"code", "files", "file", "command", "exit", "claimed", "reason"}}
                           for i in self.caught],
                "sentBack": self.sent_back, "rounds": self.rounds, **({"steers": len(self.steers)} if self.steers else {}), "check": self.check, "checks": self.checks,
                "gateOverheadMs": round(self.overhead * 1000 + (self.gate.overhead_ms if self.gate else 0), 1),
                "checkerSeconds": round(sum(c.get("seconds") or 0 for c in self.checks), 2),
                "turnSeconds": round(time.monotonic() - self.started, 1), **({"earlyTool": True} if self.early else {}),
                **({"checkerSkipped": "a clean run covered every change"} if self.skipped_easy else {})}

    def _record(self, receipt: dict) -> None:
        try:
            # One place per service (NEYVIA_UI_STATE_ROOT), so the learn lane reads every chat's receipts together.
            base = Path(os.environ["NEYVIA_UI_STATE_ROOT"]) if os.environ.get("NEYVIA_UI_STATE_ROOT") else self.state_root
            folder = base / ".agent_control" / "turn-loop"
            folder.mkdir(parents=True, exist_ok=True)
            row = {**receipt["turnLoop"], "at": time.strftime("%Y-%m-%dT%H:%M:%S"), "root": str(self.root),
                   "outcome": receipt.get("verifiedOutcome"), "proof": receipt.get("proof")}
            with open(folder / "receipts.jsonl", "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        except OSError:
            pass


def caught_line(receipt: dict) -> str:
    """One plain line for the chat while the turn is sent back."""
    loop = receipt.get("turnLoop") or {}
    words = {"unverified": "the change was never run", "failed-run": "the last check failed", "edit-failed": "an edit failed",
             "shell": "a command used the wrong shell", "stopped": "it stopped before finishing",
             "unsupported-claim": "it says done without proof", "acceptance": "the task's own checks did not pass",
             "ui-readback": "the page was not tried", "checker": "a second model found no proof"}
    found = [words.get(i.get("code"), str(i.get("code"))) for i in loop.get("caught") or []]
    return "Checking the work: " + (", ".join(dict.fromkeys(found)) or "proof is missing") + ". Sent back once to finish it."


def _sum_usage(first: dict | None, second: dict | None) -> dict | None:
    if not first or not second:
        return first or second
    total = dict(second)
    for key in ("inputTokens", "outputTokens", "totalTokens", "cachedInputTokens", "reasoningTokens"):
        if isinstance(first.get(key), int) and isinstance(second.get(key), int):
            total[key] = first[key] + second[key]
    if isinstance(first.get("requestUsage"), list) and isinstance(second.get("requestUsage"), list):
        total["requestUsage"] = first["requestUsage"] + second["requestUsage"]
    return total


AFTER_TURN_FAILED = "The reply arrived, but Neyvia's after-turn check stopped with an error, so this turn was not checked"
LOOK_FAILED = "Neyvia could not check whether this work is complete, so the answer above is not checked."
GOAL_OPEN, CHECK_CUT_SHORT, TASK_OPEN = "Goal remains unfinished (", "Verification did not complete (", "CL task remains unfinished: "


def without_notes(answer: str) -> str:
    """An answer as the agent gave it, without what Neyvia itself wrote under it for the person. For a program that asked for
    JSON: a note must not make such an answer unreadable, and other words after it still must."""
    from .version_loop import CHANGED_AFTER_CHECK, EARLIER_ROUND_BETTER, WENT_ON_AFTER
    starts = [at for note in (AFTER_TURN_FAILED, LOOK_FAILED, GOAL_OPEN, CHECK_CUT_SHORT, TASK_OPEN,
                              EARLIER_ROUND_BETTER, WENT_ON_AFTER, CHANGED_AFTER_CHECK, "```neyvia-ui")
              if (at := answer.find("\n\n" + note)) >= 0]
    return answer[:min(starts)] if starts else answer


def safe_finish(loop: TurnLoop, answer: str, **kwargs) -> tuple[str | None, dict]:
    """``loop.finish`` for routes whose reply has already arrived: an error in the after-turn check never fails the turn.

    The Claude route always guarded its check this way; the native and Codex routes did not, and on 18 Nov a refused
    snapshot turned robot24's finished turn into a failed one with an empty reply. The turn keeps its answer and the
    receipt says, in plain words, that the check did not run."""
    try:
        return loop.finish(answer, **kwargs)
    except Exception as exc:  # noqa: BLE001
        reason = f"{type(exc).__name__}: {exc}"[:300]
        try:
            rounds = loop.receipt(final=True)
        except Exception:  # noqa: BLE001
            rounds = None
        return None, {"schema": "neyvia.turn-completion/v1", "applicable": False, "verifiedOutcome": "not_applicable",
                      "doneStatus": "not_applicable", "issues": [], "changedFiles": {}, "afterTurnError": reason,
                      "afterTurnNote": AFTER_TURN_FAILED + " (" + reason + ").", "turnLoop": rounds}


def codex_rounds(loop: TurnLoop, streamed: dict, stream_once, prompt: str, emit, cl=None, *, stop_at_final=False) -> dict:
    """Neyvia over the Codex CLI: check the finished round and, at most once, run one more round with the send-back.

    ``cl`` reads the run's CL task state. Native callers set ``stop_at_final``: a public final answer ends the turn,
    while unfinished batches can still receive a repair prompt. Task evidence stays separate from turn completion.
    Other callers retain their existing bounded repair policy."""
    def task():
        try:
            state = cl() if cl else None
        except Exception:
            return None
        return state if isinstance(state, dict) and state.get("active") else None
    failed = bool(streamed.get("failure"))
    from .turn_messages import message_kind
    kind = message_kind(streamed.get("messageKind")) if stop_at_final and str(streamed.get("output") or "").strip() else None
    text, receipt = safe_finish(loop, str(streamed.get("output") or ""), reported="failed" if failed else "completed", failure=failed,
                                cl=task(), message_kind=kind)
    if text:
        emit({"kind": "runtime.progress", "message": caught_line(receipt),
              "data": {"eventType": "turn.loop_sendback", "turnLoop": receipt["turnLoop"]}})
        # A warm thread keeps the conversation; a cold start still sees the original request and the files on disk.
        again = stream_once(prompt + "\n\n[Neyvia check after your first attempt. Your changes are already on disk.]\n" + text, text)
        failed_again = bool(again.get("failure"))
        if failed_again:
            loop.cut_short = True  # the answer below is the first round's; the files are what this round left
            streamed = {**streamed, "turnLoopRoundFailure": again.get("failure")}
        else:
            streamed = {**again, "toolEvents": list(dict.fromkeys([*(streamed.get("toolEvents") or []), *(again.get("toolEvents") or [])])),
                        "usage": _sum_usage(streamed.get("usage"), again.get("usage")),
                        "durationMs": (streamed.get("durationMs") or 0) + (again.get("durationMs") or 0),
                        "firstRoundOutput": streamed.get("output")}
        # A failed follow-up leaves streamed pointing to the first reply.
        # Keep that fallback for display, never as the new round's answer.
        _, receipt = safe_finish(loop, "" if failed_again else str(again.get("output") or ""),
                                 reported="failed" if failed_again else "completed", failure=failed_again,
                                 allow_repair=False, cl=task())
    if receipt.get("afterTurnNote") and str(streamed.get("output") or "").strip():
        streamed["output"] = str(streamed["output"]) + "\n\n" + receipt["afterTurnNote"]
    if receipt.get("deliveryAnswer") is not None:
        from .version_loop import delivery_text
        streamed["output"] = delivery_text(receipt)
    return {**streamed, "turnCompletion": receipt, "turnLoop": receipt.get("turnLoop"), "proof": receipt.get("proof")}


def start(root, **kwargs) -> TurnLoop | None:
    """A loop for one turn, or None when it is switched off or there is no folder to watch."""
    if not enabled() or not root:
        return None
    try:
        if not Path(root).is_dir():
            return None
    except OSError:
        return None
    return TurnLoop(root, **kwargs)
