"""Stand-in for interactive Claude Code, as Neyvia's plan-limits (terminal) mode starts it.

``fake_claude_terminal.py --settings <file> (--session-id <id> | --resume <id>) [flags]``

Like the real program it takes no prompt argument (a ``--`` message is refused: Neyvia has one delivery path). It runs
SessionStart, draws a prompt box, then reads the message from its terminal the way Neyvia types it: one bracketed paste
(``ESC[200~ ... ESC[201~``) and Enter. With ``FAKE_CLAUDE_UNSENT=1`` the first Enter leaves the paste in the box
("[Pasted text #1 +N lines]"), as Claude Code did with Paul's 16 Nov first message, and a later Enter submits it.
With ``FAKE_CLAUDE_DROP_FIRST=1`` the first paste is lost and the box shows its empty placeholder, as the real CLI did
with a short message typed while it was still starting (17 Nov); the message has to be typed again.
It runs the hooks named in ``--settings`` the way Claude Code does (stdin JSON, stdout decision), writes
the session transcript to ``$FAKE_CLAUDE_PROJECTS/<id>.jsonl`` and then stays open like the real
interactive program until it is closed. The message picks the behavior:

  /compact    writes a compaction boundary (no prompt hook, as Claude Code does for a local command)

  approve-me  a Bash call that needs a PermissionRequest decision
  ask-me      an AskUserQuestion call answered through PreToolUse
  hang        waits for Escape on stdin, then stays open without Stop
  fail        StopFailure with rate_limit
  die         exits with code 3 before finishing
  report-context  runs the owned status-line command with a measured window
  gated       replies once the file $FAKE_CLAUDE_GATE exists
  otherwise   replies "echo: <message>"

With ``FAKE_CLAUDE_TAKE_SECONDS`` it goes on with what is typed meanwhile, that long after its Stop hook, as Claude Code
does with a queued message. With ``FAKE_CLAUDE_LOSE=1`` it never begins on one. With ``FAKE_CLAUDE_ABSORB=1`` a gated
turn takes one message in while it works, which only its transcript says.
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path


def log(entry: dict) -> None:
    target = os.environ.get("FAKE_CLAUDE_LOG")
    if target:
        with open(target, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")


def read_typed(unsent: bool, drop_first: bool = False) -> str | None:
    """The message typed into the prompt box: one bracketed paste, then Enter; None when the terminal closes first."""
    buffer, enters = b"", 0
    while True:
        chunk = sys.stdin.buffer.read(1)
        if not chunk:
            return None
        buffer += chunk
        if chunk != b"\r" or b"\x1b[201~" not in buffer:
            continue
        enters += 1
        if drop_first:
            drop_first, buffer, enters = False, b"", 0
            print('> Try "create a util logging.py that..."\n? for shortcuts', flush=True)
            continue
        start, end = buffer.find(b"\x1b[200~"), buffer.rfind(b"\x1b[201~")
        text = buffer[start + 6:end].decode("utf-8") if 0 <= start < end else ""
        if unsent and enters == 1:
            print(f"> [Pasted text #1 +{text.count(chr(10)) + 1} lines] paste again to expand", flush=True)
            continue
        return text


def main(argv: list[str]) -> int:
    if "--" in argv:
        print("A prompt argument reached plan-limits Claude Code; Neyvia types every message.", flush=True)
        return 2
    flags = argv
    value = lambda name: flags[flags.index(name) + 1] if name in flags else None  # noqa: E731
    settings = json.loads(Path(value("--settings")).read_text(encoding="utf-8"))
    sid = value("--session-id") or value("--resume")
    log({"argv": argv, "mode": "terminal"})
    transcript = Path(os.environ["FAKE_CLAUDE_PROJECTS"]) / f"{sid}.jsonl"
    transcript.parent.mkdir(parents=True, exist_ok=True)
    cwd = os.getcwd()
    counter = {"n": 0, "parent": None}

    def hook(event: str, payload: dict, target: str | None = None) -> str:
        out = ""
        for group in settings.get("hooks", {}).get(event, []):
            if group.get("matcher") and group["matcher"] != target:
                continue
            for entry in group.get("hooks", []):
                body = {"session_id": sid, "transcript_path": str(transcript), "cwd": cwd, "hook_event_name": event, **payload}
                done = subprocess.run([entry["command"], *entry.get("args", [])], input=json.dumps(body), capture_output=True,
                                      text=True, timeout=120)
                out += done.stdout
        return out

    def record(kind: str, message_body: dict, **extra) -> None:
        counter["n"] += 1
        uid = f"{sid[:8]}-t{counter['n']:04d}-{uuid.uuid4().hex[:4]}"
        rec = {"parentUuid": counter["parent"], "isSidechain": False, "type": kind, "uuid": uid,
               "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()), "userType": "external", "entrypoint": "cli",
               "cwd": cwd, "sessionId": sid, "version": "2.1.282", "message": message_body, **extra}
        counter["parent"] = uid
        with transcript.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps(rec, separators=(",", ":")) + "\n")

    def say(text: str, msg_id: str) -> None:
        record("assistant", {"id": msg_id, "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                             "content": [{"type": "text", "text": text}],
                             "usage": {"input_tokens": 12, "cache_read_input_tokens": 200, "output_tokens": 4}}, apiBlockIndex=0)

    def tool_use(tool_id: str, name: str, tool_input: dict, msg_id: str) -> None:
        record("assistant", {"id": msg_id, "type": "message", "role": "assistant", "model": "claude-opus-5-5",
                             "content": [{"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}],
                             "usage": {"input_tokens": 12, "cache_read_input_tokens": 200, "output_tokens": 4}}, apiBlockIndex=0)

    def tool_result(tool_id: str, text: str) -> None:
        record("user", {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_id, "content": text}]})

    def stay_open() -> int:
        while True:
            chunk = sys.stdin.buffer.read(1)
            if not chunk:
                return 0

    hook("SessionStart", {"source": "resume" if "--resume" in flags else "startup"})
    print("> \n? for shortcuts", flush=True)
    message = read_typed(os.environ.get("FAKE_CLAUDE_UNSENT") == "1", os.environ.get("FAKE_CLAUDE_DROP_FIRST") == "1")
    if message is None:
        return 0
    log({"typed": message, "mode": "terminal"})
    if message.strip().lower().startswith("/compact"):
        record("user", {"role": "user", "content": "<command-name>/compact</command-name>"})
        counter["n"] += 1
        uid = f"{sid[:8]}-c{counter['n']:04d}"
        with transcript.open("a", encoding="utf-8", newline="\n") as handle:
            handle.write(json.dumps({"parentUuid": counter["parent"], "type": "system", "subtype": "compact_boundary", "uuid": uid,
                                     "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime()), "sessionId": sid, "cwd": cwd,
                                     "compactMetadata": {"trigger": "manual", "preTokens": 900, "postTokens": 100}}) + "\n")
        counter["parent"] = uid
        return stay_open()
    hook("UserPromptSubmit", {"prompt": message})
    record("user", {"role": "user", "content": message})
    if message.startswith("approve-me"):
        tool_use("toolu_T1", "Bash", {"command": "echo hi"}, "msg_t1")
        out = hook("PermissionRequest", {"tool_name": "Bash", "tool_input": {"command": "echo hi"}, "tool_use_id": "toolu_T1"})
        decision = json.loads(out)["hookSpecificOutput"]["decision"] if out.strip() else {"behavior": "none"}
        tool_result("toolu_T1", "hi" if decision["behavior"] == "allow" else "denied")
        say(f"permission: {decision['behavior']}", "msg_t2")
    elif message.startswith("ask-me"):
        question = {"questions": [{"question": "Pick a color", "header": "Color", "multiSelect": False,
                                   "options": [{"label": "Red", "description": ""}, {"label": "Blue", "description": ""}]}]}
        tool_use("toolu_Q1", "AskUserQuestion", question, "msg_q1")
        out = hook("PreToolUse", {"tool_name": "AskUserQuestion", "tool_input": question, "tool_use_id": "toolu_Q1"}, "AskUserQuestion")
        reply = json.loads(out)["hookSpecificOutput"] if out.strip() else {}
        answer = ((reply.get("updatedInput") or {}).get("answers") or {}).get("Pick a color", "none")
        tool_result("toolu_Q1", f"User answered: {answer}")
        say(f"picked: {answer}", "msg_q2")
    elif message.startswith("hang"):
        while sys.stdin.buffer.read(1) not in (b"\x1b", b""):
            pass
        record("user", {"role": "user", "content": [{"type": "text", "text": "[Request interrupted by user]"}]})
        return stay_open()
    elif message.startswith("fail"):
        hook("StopFailure", {"error": "rate_limit"})
        return stay_open()
    elif message.startswith("die"):
        return 3
    else:
        if message.startswith("gated") and os.environ.get("FAKE_CLAUDE_ABSORB") == "1":  # taken into the work under way
            typed = read_typed(False)
            log({"typed": typed, "mode": "terminal"})
            record("attachment", {}, attachment={"type": "queued_command", "prompt": typed, "commandMode": "prompt"})
        while message.startswith("gated") and not os.path.exists(os.environ["FAKE_CLAUDE_GATE"]):
            time.sleep(0.02)
        say(f"echo: {message}", "msg_e1")
    if message.startswith("report-context") and settings.get("statusLine"):
        payload = {"session_id": sid, "model": {"id": "claude-opus-5-5"},
                   "context_window": {"context_window_size": 400000,
                                      "current_usage": {"input_tokens": 12, "cache_read_input_tokens": 200}}}
        done = subprocess.run(shlex.split(settings["statusLine"]["command"]), input=json.dumps(payload),
                              text=True, capture_output=True, timeout=15)
        if done.returncode:
            raise RuntimeError("Sample status-line command failed")
    hook("Stop", {"last_assistant_message": "done", "stop_hook_active": False})
    take = os.environ.get("FAKE_CLAUDE_TAKE_SECONDS")
    while take and (message := read_typed(False)) is not None:
        time.sleep(float(take))
        if os.environ.get("FAKE_CLAUDE_LOSE") == "1":
            continue
        log({"typed": message, "mode": "terminal"})
        hook("UserPromptSubmit", {"prompt": message})
        record("user", {"role": "user", "content": message})
        say(f"echo: {message}", "msg_e" + str(counter["n"]))
        hook("Stop", {"last_assistant_message": "done", "stop_hook_active": False})
    return stay_open()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
