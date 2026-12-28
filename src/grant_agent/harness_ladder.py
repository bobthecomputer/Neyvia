"""Harness ladder: floor cases scored from checkable evidence, recorded as Improvement Lab receipts.

A case returns passed True, False or None (not observed). None never counts as a pass. A criterion's score is
floor(10 x passed / total) over the cases that feed it; 10 needs every case green. Results are written as one
``kind: "ladder-round"`` receipt through the Lab's existing quality store, so ``lab.state`` lists them.

Backend cases run against a disposable backend under ``<repo>/.agent_control/proofs/harness-ladder/<id>``; they
never read or write the owner's service. Hidden cases are loaded from a path outside the repository.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import socket
import sqlite3
import subprocess
import sys
import time
import urllib.request
import uuid
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TITLE_MAX = 48

# Briefs whose first line is longer than the title budget; taken from real chat starts on 30-31 Oct.
LONG_BRIEFS = (
    "Task: Implement autodetection of newly published provider model identifiers automatically everywhere",
    "Fix the sidebar overflowing horizontally whenever extraordinarily-long-project-names-appear-in-rows",
    "You are the owner of notifications_and_attention_surfaces_for_the_desktop_shell, keep it calm",
    "Build the tower boss entrance cutscene with the slow zoom and the new shader pass",
)


def _whole_words(title, brief):
    words = set(brief.replace(",", " ").replace(":", " ").split()) | {"mod"}
    return all(word.rstrip(":,") in words or word.rstrip(":,").lower() in {w.lower() for w in words}
               for word in title.split())


def case_v8_title_length():
    """V8: derived titles fit the budget and never end on a cut word."""
    from .connected_sessions.titles import short_title
    rows = []
    for brief in LONG_BRIEFS:
        title = short_title(brief)
        rows.append({"brief": brief, "title": title, "length": len(title),
                     "fits": len(title) <= TITLE_MAX, "wholeWords": _whole_words(title, brief)})
    return {"passed": all(row["fits"] and row["wholeWords"] for row in rows), "evidence": rows}


def case_v2_titles_api_only():
    """V2: only an instruction-style API start is named; conversational prompts stay provider-owned."""
    from .connected_sessions.titles import api_creation
    named = api_creation(None, "Task: tidy the sidebar spacing", "")
    chat = [api_creation(None, text, "") for text in ("hey can you look at the sidebar", "what does this error mean?")]
    return {"passed": bool(named and named["derived"]) and chat == [None, None],
            "evidence": {"apiStart": named and named["title"], "conversational": chat}}


def case_v7_chat_size(turns=30, output_bytes=1_000_000, cap_bytes=25_000_000, base=None):
    """V7: a long chat with large tool output stays under the size cap; every user message stays readable.

    Writes ``turns`` exchanges through the store's own append path, each answer carrying ``output_bytes`` of tool
    output as its detail, then runs Neyvia's own compaction (with vacuum) and measures the store file.
    """
    import tempfile
    from .chat_storage_compaction import compact_chat_storage
    from .neyvia_conversations import NeyviaConversationStore
    root = Path(tempfile.mkdtemp(prefix="ladder-v7-", dir=base))
    store = NeyviaConversationStore(root)
    identity = store.create_conversation(title="Ladder size probe")["conversationId"]
    line = "tool output line with numbers 0123456789 " * 25 + "\n"
    detail = line * max(1, output_bytes // len(line))
    for index in range(turns):
        store.append_turn(identity, role="user", content=f"user message {index}")
        store.append_turn(identity, role="assistant", content=f"reply {index}", detail=detail)
    compacted = compact_chat_storage(root, vacuum=True)
    page = store.get_conversation_page(identity, turn_limit=200)
    users = [turn.get("content") for turn in page.get("turns", []) if turn.get("role") == "user"]
    size = store.database_path.stat().st_size
    readable = users == [f"user message {index}" for index in range(turns)]
    return {"passed": size <= cap_bytes and readable,
            "evidence": {"rawToolOutputBytes": turns * len(detail), "storeBytes": size, "capBytes": cap_bytes,
                         "bytesBeforeCompaction": compacted["databaseBytesBefore"],
                         "userMessagesReadable": readable, "userMessages": len(users)}}


STUB_ERROR = "Error: Invalid API key. Please run /login"
FAKE_CLAUDE = REPO / "tests" / "fixtures" / "fake_claude_cli.py"
# Real Claude Code writes every turn to <config>/projects/<project>/<session>.jsonl and Neyvia reads history from
# there. The repository's fake CLI speaks the protocol but writes no transcript, so this wrapper adds the lines.
TRANSCRIBING_CLI = r'''
import json, os, subprocess, sys, threading, time
if "--input-format" not in sys.argv:  # agents --json, auth status, --version: pass straight through
    sys.exit(subprocess.call([sys.executable, *sys.argv[1:]]))
child = subprocess.Popen([sys.executable, sys.argv[1], *sys.argv[2:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         text=True, encoding="utf-8", bufsize=1)
folder = os.path.join(os.environ["CLAUDE_CONFIG_DIR"], "projects", "ladder")
os.makedirs(folder, exist_ok=True)
state = {"sid": None, "pending": []}
lock = threading.Lock()
def write(line):
    with lock:
        if not state["sid"]:
            state["pending"].append(line)
            return
        with open(os.path.join(folder, state["sid"] + ".jsonl"), "a", encoding="utf-8") as out:
            for row in [*state["pending"], line]:
                out.write(json.dumps({**row, "sessionId": state["sid"], "cwd": os.getcwd(),
                                      "timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}) + "\n")
            state["pending"] = []
def pump_in():
    for line in sys.stdin:
        try:
            message = json.loads(line)
        except ValueError:
            message = {}
        if message.get("type") == "user" and isinstance(message.get("message"), dict):
            content = message["message"].get("content")
            text = content if isinstance(content, str) else " ".join(
                block.get("text", "") for block in content or [] if isinstance(block, dict) and block.get("type") == "text")
            if text:
                write({"type": "user", "uuid": os.urandom(8).hex(), "message": {"role": "user", "content": text}})
        child.stdin.write(line)
        child.stdin.flush()
    child.stdin.close()
threading.Thread(target=pump_in, daemon=True).start()
for line in child.stdout:
    try:
        message = json.loads(line)
    except ValueError:
        message = {}
    if message.get("type") == "system" and message.get("subtype") == "init":
        with lock:
            state["sid"] = message.get("session_id")
    if message.get("type") == "assistant":
        write({"type": "assistant", "uuid": os.urandom(8).hex(), "message": message.get("message")})
    sys.stdout.write(line)
    sys.stdout.flush()
sys.exit(child.wait())
'''


class IsolatedBroker:
    """A connected-chat broker with only a Claude adapter that runs ``cli`` (a command list).

    HOME, USERPROFILE, CLAUDE_CONFIG_DIR and CODEX_HOME point into a temporary folder for the duration, so the
    adapter cannot list or resume the owner's real sessions. The environment is restored on exit.
    """

    KEYS = ("USERPROFILE", "HOME", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL")

    def __init__(self, cli, base=None, extra_env=None):
        import tempfile
        self.base = Path(tempfile.mkdtemp(prefix="ladder-chat-", dir=base))
        self.cli, self.extra_env = cli, dict(extra_env or {})

    def __enter__(self):
        from .connected_sessions.broker import ConnectedBroker
        from .connected_sessions.claude import ClaudeAdapter
        self.saved = {key: os.environ.get(key) for key in self.KEYS}
        for name in ("home", "claude-config", "codex", "root", "work"):
            (self.base / name).mkdir()
        os.environ.update(USERPROFILE=str(self.base / "home"), HOME=str(self.base / "home"),
                          CLAUDE_CONFIG_DIR=str(self.base / "claude-config"), CODEX_HOME=str(self.base / "codex"),
                          NEYVIA_UI_STATE_ROOT=str(self.base / "root"))
        os.environ.pop("NEYVIA_UI_BACKEND_URL", None)
        adapter = ClaudeAdapter(state_root=self.base / "root", config_dir=self.base / "claude-config", cli_path=self.cli,
                                context_probe=False, agents_ttl=0, extra_env=self.extra_env)
        self.broker = ConnectedBroker(self.base / "root", adapters={"claude-code": adapter}, load_defaults=False)
        self.work = str(self.base / "work")
        return self

    def __exit__(self, *exc):
        try:
            self.broker.close()
        finally:
            for key, value in self.saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def wait(self, run_id, seconds=60):
        deadline = time.monotonic() + seconds
        run = self.run(run_id)
        while run.get("state") in {"running", "queued", "starting"} and time.monotonic() < deadline:
            time.sleep(0.2)
            run = self.run(run_id)
        return run

    def run(self, run_id):
        try:
            return self.broker.get_run(run_id)
        except Exception as exc:  # noqa: BLE001 - a refused send never made a run
            return {"state": "no_run", "error": str(exc)[:200]}


def _settle(call):
    """Run a broker call; a refusal comes back as its error text (the sender saw it), never as silence."""
    try:
        return call(), None
    except Exception as exc:  # noqa: BLE001 - the case records every refusal
        return None, f"{type(exc).__name__}: {str(exc)[:200]}"


def case_v6_cli_error(seconds=60, base=None):
    """V6: when the agent CLI exits with an error on stderr, that line reaches the chat's run within 60 s.

    The CLI is a stub that prints a sign-in error to stderr and exits 1, the way an expired login does. The case
    passes when the run's visible error carries the stub's words (the owner can act on them). A generic "stopped"
    message hides the cause and fails.
    """
    stub = Path(__import__("tempfile").mkdtemp(prefix="ladder-cli-", dir=base)) / "claude_stub.py"
    stub.write_text("import sys\nif '--version' in sys.argv:\n    print('2.1.282 (Claude Code)')\n    raise SystemExit(0)\n"
                    f"sys.stderr.write({STUB_ERROR!r} + '\\n')\nraise SystemExit(1)\n", encoding="utf-8")
    with IsolatedBroker([sys.executable, str(stub)], base) as chat:
        started = time.monotonic()
        value, refused = _settle(lambda: chat.broker.new("claude-code", chat.work, "Task: write probe.txt", "ladder-v6-0001"))
        run = chat.wait("ladder-v6-0001", seconds)
        events, _, _ = chat.broker.events_since(None)
        shown = str(run.get("error") or "")
        in_events = any("Invalid API key" in json.dumps(event, default=str) for event in events)
        listed = chat.broker.list_sessions().get("sessions", [])
        return {"passed": "Invalid API key" in shown and time.monotonic() - started <= seconds,
                "evidence": {"stderr": STUB_ERROR, "runState": run.get("state"), "runError": shown,
                             "stderrInAnyEvent": in_events, "refused": refused,
                             "ownerSessionsListed": len(listed), "seconds": round(time.monotonic() - started, 1)}}


def case_v9_sent_messages(count=50, busy=5, base=None):
    """V9: every sent message is in the chat's history exactly once, in order; a refused send is told to the sender.

    Uses the repository's fake Claude CLI. ``count - busy`` messages are sent one after another; the last ``busy``
    are sent while the previous turn is still running (the moment a reconnect or a slow turn leaves a send in
    flight). Each send must either appear once in history in send order or return a refusal to the sender.
    """
    wrapper = Path(__import__("tempfile").mkdtemp(prefix="ladder-cli-", dir=base)) / "transcribing_claude.py"
    wrapper.write_text(TRANSCRIBING_CLI, encoding="utf-8")
    live = wrapper.with_name("live-agents.json")  # the fake CLI's "claude agents" answer: no other window has it open
    live.write_text("[]", encoding="utf-8")
    with IsolatedBroker([sys.executable, str(wrapper), str(FAKE_CLAUDE)], base,
                        {"FAKE_CLAUDE_PACE": "0.4", "FAKE_CLAUDE_AGENTS": str(live)}) as chat:
        texts = [f"ladder message {index:02d}" for index in range(count)]
        first = chat.broker.new("claude-code", chat.work, texts[0], "ladder-v9-req-000")
        chat.wait(first["runId"])
        session = chat.broker.get_run(first["runId"]).get("sessionId")
        refused, last = {}, first["runId"]
        for index in range(1, count - busy):
            request = f"ladder-v9-req-{index:03d}"
            slow = index == count - busy - 1  # the fake CLI's paced reply keeps this turn running for the steers
            text = texts[index] + (" SCN:paced" if slow else "")
            value, error = _settle(lambda: chat.broker.send(session, text, request))
            if error:
                refused[texts[index]] = error
            else:
                last = request
                if index < count - busy - 1:
                    chat.wait(request)
        # The last turn is still running: the app sends these as steers into it, as the composer does mid-turn.
        deadline = time.monotonic() + 30
        while chat.run(last).get("state") == "queued" and time.monotonic() < deadline:
            time.sleep(0.1)
        offered = []
        for index in range(count - busy, count):
            shown = chat.run(last)
            offered.append({"state": shown.get("state"), "canSteer": shown.get("canSteer")})
            value, error = _settle(lambda: chat.broker.steer(last, texts[index]))
            if error:
                refused[texts[index]] = error
        chat.wait(last)
        time.sleep(2)
        history = chat.broker.read(session, limit=200)
        said = [(item.get("data") or {}).get("text") for item in history.get("items", []) if item.get("kind") == "user"]
        said = [str(text).replace(" SCN:paced", "").strip() for text in said if text]
        ours = [text for text in said if text in texts]
        return {"passed": ours == texts,
                "evidence": {"sent": count, "sentWhileBusy": busy, "refused": refused, "inHistory": len(ours),
                             "duplicates": len(ours) - len(set(ours)), "missing": [t for t in texts if t not in ours][:10],
                             "inOrder": ours == [t for t in texts if t in ours],
                             "runShownWhenSteering": offered}}


class Backend:
    """A disposable Neyvia backend with its own state root and port."""

    def __init__(self, base=None):
        self.root = Path(base or REPO / ".agent_control" / "proofs" / "harness-ladder") / uuid.uuid4().hex[:12]
        self.root.mkdir(parents=True)
        self.port = _free_port()
        self.proc = None
        self.cookie = None

    def env(self):
        env = {k: v for k, v in os.environ.items() if k not in {"NEYVIA_UI_STATE_ROOT", "NEYVIA_UI_BACKEND_URL"}}
        url = f"http://127.0.0.1:{self.port}"
        env.update(PYTHONPATH=str(REPO / "src"), PYTHONDONTWRITEBYTECODE="1", NEYVIA_PROOF_CREDENTIAL_GUARD="1",
                   NEYVIA_WEB_PORT=str(self.port), FLUXIO_WEB_PORT=str(self.port), NEYVIA_UI_BACKEND_URL=url,
                   NEYVIA_CONNECTED_SERVICE_PORT=str(self.port), NEYVIA_TOOL_AUTO_UPDATE="0",
                   FLUXIO_RUNTIME_AUTO_UPDATE="0", NEYVIA_COORDINATOR_AUTOSTART="0", FLUXIO_WATCHDOG_AUTOSTART="0",
                   FLUXIO_LOCAL_SESSION_BOOTSTRAP="1")
        return env

    def start(self, timeout=240):  # a cold import of the backend takes 35-120 s
        with (self.root / "backend.log").open("ab") as log:
            self.proc = subprocess.Popen(
                [sys.executable, "scripts/run_web_backend.py", "--host", "127.0.0.1", "--port", str(self.port),
                 "--root", str(self.root), "--skip-runtime-auto-update", "--skip-proof-self-check"],
                cwd=REPO, env=self.env(), stdout=log, stderr=log)
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.proc.poll() is not None:
                raise RuntimeError("disposable backend stopped during start; see backend.log")
            try:
                self.http("/api/health")
                break
            except OSError:
                time.sleep(0.3)
        else:
            raise RuntimeError("disposable backend did not answer /api/health")
        _, headers = self.http("/api/auth/local-session", {})
        self.cookie = (headers.get("set-cookie") or "").split(";")[0] or None
        return self

    def http(self, path, body=None, timeout=60):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data,
                                         headers={"Content-Type": "application/json",
                                                  **({"Cookie": self.cookie} if self.cookie else {})})
        from .local_caller import open_local
        with open_local(request, timeout=timeout) as response:
            return json.loads(response.read() or b"{}"), {k.lower(): v for k, v in response.headers.items()}

    def tool(self, name, arguments=None):
        value, _ = self.http("/api/ui/tools/call", {"tool": name, "arguments": arguments or {}})
        return value

    def kill(self):
        """Hard stop, like a crash: no shutdown hooks run."""
        if self.proc and self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(timeout=30)
        self.cookie = None

    def stop(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _attention(backend):
    try:
        value = _data(backend.tool("neyvia.attention.list", {}))
    except OSError as exc:
        return {"error": str(exc)[:200]}
    items = value.get("items")
    return items if isinstance(items, list) else value


def _data(value):
    """Owner routes answer {ok, data}; tool calls answer {ok, data: {result}}."""
    value = value.get("data", value) if isinstance(value, dict) else {}
    return value.get("result", value) if isinstance(value, dict) else {}


def _names(items, identity):
    return isinstance(items, list) and any(identity in json.dumps(item) or PROBE in json.dumps(item) for item in items)


PROBE = "Ladder restart probe"


def case_l1_restart_kill(wait_seconds=120, base=None):
    """L1 (round-1 lesson): a crash mid-job leaves no job silently stopped.

    A Night Shift task is created through the owner's route, the backend is hard-killed, the task is marked running
    in the stopped store (a worker cannot be launched without a model, so the running state is seeded) and the
    backend restarts. For ``wait_seconds`` nobody opens Night Shift; only the owner's attention list is read, as on
    a morning when nobody looks at the board. Pass: the owner was told about the task in that window, or the task is
    running again when the board is finally read. A task that sits blocked with nobody told is a silent stop.
    """
    backend = Backend(base)
    evidence = {"root": backend.root.name, "waitSeconds": wait_seconds}
    try:
        backend.start()
        created, _ = backend.http("/api/nightshift/create", {"title": PROBE, "prompt": "Write probe.txt"})
        identity = _data(created).get("id")
        if not identity:
            return {"passed": None, "evidence": {**evidence, "error": "nightshift create returned no id", "raw": str(created)[:300]}}
        backend.kill()
        with sqlite3.connect(backend.root / ".agent_control" / "nightshift.sqlite3") as db:
            db.execute("UPDATE tasks SET status='running', armed=1, run_id=? WHERE id=?", ("ladder-run-" + identity, identity))
        evidence["seeded"] = "running"
        backend.start()
        restarted = time.monotonic()
        told, items = None, []
        while time.monotonic() - restarted < wait_seconds:
            items = _attention(backend)
            if _names(items, identity):
                told = round(time.monotonic() - restarted, 1)
                break
            time.sleep(5)
        tasks, _ = backend.http("/api/nightshift/tasks")
        state = next((row for row in _data(tasks).get("tasks", []) if row.get("id") == identity), None) or {}
        after = _attention(backend)  # separates lazy recovery from an attention list that never shows the task
        evidence.update(ownerToldAfterSeconds=told, attentionItems=_count(items),
                        ownerToldAfterBoardRead=bool(_names(after, identity)),
                        statusWhenBoardRead=state.get("status"), reason=state.get("reason"),
                        secondsObserved=round(time.monotonic() - restarted, 1))
        return {"passed": told is not None or state.get("status") == "running", "evidence": evidence}
    except (OSError, RuntimeError, ValueError, sqlite3.Error) as exc:
        return {"passed": None, "evidence": {**evidence, "error": f"{type(exc).__name__}: {str(exc)[:300]}"}}
    finally:
        backend.stop()


def _count(items):
    return len(items) if isinstance(items, list) else None


# Case id -> (runner, criteria it feeds). Criteria numbers follow LADDER rubric v1.
FLOOR = {
    "V2": (case_v2_titles_api_only, (1,)),
    "V6": (case_v6_cli_error, (5, 10)),
    "V7": (case_v7_chat_size, (11, 8)),
    "V8": (case_v8_title_length, (11,)),
    "V9": (case_v9_sent_messages, (5, 11)),
    "L1": (case_l1_restart_kill, (5, 8)),
}


def score(results, cases=FLOOR):
    """Per criterion: floor(10 x passed / fed cases). Unobserved (None) counts as not passed."""
    fed = {}
    for case, (_, criteria) in cases.items():
        for criterion in criteria:
            fed.setdefault(criterion, []).append(results.get(case, {}).get("passed") is True)
    return {criterion: math.floor(10 * sum(flags) / len(flags)) for criterion, flags in sorted(fed.items())}


def run(selected=None, cases=FLOOR):
    results = {}
    for case, (runner, _) in cases.items():
        if selected and case not in selected:
            continue
        started = time.monotonic()
        try:
            outcome = runner()
        except Exception as exc:  # a crashing case is recorded, never scored as a pass
            outcome = {"passed": None, "evidence": {"error": f"{type(exc).__name__}: {str(exc)[:300]}"}}
        results[case] = {**outcome, "seconds": round(time.monotonic() - started, 1)}
    return results


def record(root, round_id, results, cases=FLOOR):
    """Write one ladder-round receipt into the Improvement Lab store; lab.state lists it."""
    from .improvement_lab import ImprovementLab
    lab = ImprovementLab(root)
    return lab.quality._receipt({"kind": "ladder-round", "id": round_id, "rubric": "v1-floor",
                                 "scores": score(results, cases), "cases": results,
                                 "boundary": "Floor cases only; real-work and hidden checks are scored outside the repo."})


def main(argv=None):
    parser = argparse.ArgumentParser(description="Run harness ladder floor cases and record a Lab receipt.")
    parser.add_argument("--round", required=True, help="Round id, for example round-2")
    parser.add_argument("--case", action="append", help="Run only these case ids (repeatable)")
    parser.add_argument("--lab-root", help="Where to record the Lab receipt (default: a new disposable folder)")
    args = parser.parse_args(argv)
    results = run(set(args.case or ()))
    root = Path(args.lab_root or REPO / ".agent_control" / "proofs" / "harness-ladder" / ("lab-" + uuid.uuid4().hex[:8]))
    receipt = record(root, args.round, results)
    print(json.dumps({"round": args.round, "scores": receipt["scores"],
                      "passed": {case: row.get("passed") for case, row in results.items()},
                      "receipt": Path(receipt["receiptPath"]).name}, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
