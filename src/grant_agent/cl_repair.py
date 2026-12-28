"""Quiet repair for Neyvia tool calls (plan 40 idea 27): a call that cannot run as sent, for a known reason, is fixed and
run before the model sees an error; the answer says what changed in one line, and every repair is kept in the same
tool_repairs.jsonl log as terminal.exec repairs, where learned_rules reads it.

Measured on 2 Nov over six days of Claude Code chats: Haiku's Neyvia calls failed 306 of 555 times; 0 of its 180 failed
shell calls were tool mistakes (they were the programs' own failures), so the repairs live here, not in the shell.
The biggest causes: a direct files.mkdir refused as "use neyvia.cl" (46 of 46), neyvia.cl sent without `lines` (24),
lines sent as a list or as manual `A name(...)` lines (26), a refused direct call that already carried its own
observer-bound CL recipe (`recovery`), and a coordination call without an action id (12).

What is never changed: the grants, the goal checks, the effect checks and approvals. A recovery recipe runs through
neyvia.cl with its own G, so the host still checks the effect. Only recipes listed in AUTO_RECOVER run quietly; the
others (Apply update, system prompts, desktop, browser, Unity, workflows, LAYA makers) still go back to the model.
The two 3D makers (image.model3d, forge.model3d) run their start-and-answer recipe on every route instead
(neyvia_cl.RUN_RECIPE, under this same switch): their builds answer at once and go on in the background.
Off switch: NEYVIA_TOOL_REPAIR=0 (the same switch as terminal.exec's quiet repair)."""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import Path
from typing import Any

# Keys models use for the CL program when they do not use `lines` (seen: code, program; the rest are the same slip).
PROGRAM_KEYS = ("code", "program", "script", "text", "command", "source", "statements", "batch", "cl", "input", "line", "calls", "query", "request")
# The same for neyvia.cl.describe: what each wrong name means there.
DESCRIBE_KEYS = {"tool": "name", "action": "name", "procedure": "name", "toolName": "name", "manual": "layer", "family": "layer",
                 "id": "layer", "help": "layer", "search": "query", "q": "query", "text": "query", "topic": "query"}
# Direct calls whose refusal carries an observer-bound neyvia.cl recipe that is safe to run without a second model turn.
AUTO_RECOVER = ("neyvia.files.mkdir", "neyvia.timer.start", "neyvia.timer.lap", "neyvia.timer.stop", "neyvia.view.theme",
                "neyvia.pane.show", "neyvia.app.open", "neyvia.view.arrange", "neyvia.comments.add",
                "neyvia.comments.resolve", "neyvia.comments.send",
                "neyvia.atlas.look", "neyvia.atlas.add", "neyvia.atlas.propose", "neyvia.atlas.test", "neyvia.atlas.brief")
_QUOTED = re.compile(r"""^\s*(["'])(.*)\1\s*,?\s*$""")
_MANUAL_A = re.compile(r"^\s*A\s+([A-Za-z_][\w.\-]*\(.*\))\s*!?\s*$")
_STATEMENT = re.compile(r"^(G[:\s]|run\s|do\s|done\(|help\(|[A-Za-z_][\w.\-]*\()")


def enabled() -> bool:
    return os.environ.get("NEYVIA_TOOL_REPAIR", "1") != "0"


def cl_arguments(args: dict[str, Any]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Fix the shape of a neyvia.cl call before it runs. Returns (arguments, repairs); unchanged when nothing applies.

    Only the caller's own text is moved or unwrapped; no statement is invented."""
    if not enabled() or not isinstance(args, dict):
        return args, []
    repairs: list[dict[str, str]] = []
    args = dict(args)
    lines = args.get("lines")
    if not lines or isinstance(lines, str) and not lines.strip():
        call = _json_call(args)
        key = next((k for k in PROGRAM_KEYS if _program(args.get(k))), None)
        if "help" in args or "layer" in args:
            # help="files" asked for a layer's help; help='help("files")' is the line itself.
            asked = str(args.pop("help", None) or args.pop("layer", None) or "").strip()
            args["lines"] = asked if _STATEMENT.match(asked) else "help(" + (json.dumps(asked) if asked and asked.lower() != "true" else "") + ")"
            repairs.append({"cause": "cl-help-key", "change": "send help as a line: lines=" + json.dumps(args["lines"], ensure_ascii=False)})
        elif call:
            args = {k: v for k, v in args.items() if k not in _CALL_KEYS} | {"lines": call}
            repairs.append({"cause": "cl-json-call", "change": "the call came as JSON; as a line it is " + call[:200]})
        elif key:
            args["lines"] = args.pop(key)
            repairs.append({"cause": "cl-lines-key", "change": f"the program came as `{key}`; ran it as `lines`"})
    lines = args.get("lines")
    if isinstance(lines, str) and lines.lstrip()[:1] in ("{", "["):
        lines = _json_lines(lines) or lines
    if isinstance(lines, dict):
        lines = [lines]
    if isinstance(lines, list) and lines and all(isinstance(item, str) or _json_call(item) for item in lines):
        args["lines"] = "\n".join(item if isinstance(item, str) else _json_call(item) for item in lines)
        repairs.append({"cause": "cl-lines-list", "change": "lines is one text with one call per line; ran " + args["lines"].splitlines()[0][:160]})
    lines = args.get("lines")
    if isinstance(lines, str):
        fixed, changed = [], set()
        for line in lines.splitlines():
            quoted = _QUOTED.match(line)
            if quoted and _STATEMENT.match(quoted.group(2).strip()):
                line = quoted.group(2).strip().replace('\\"', '"')
                changed.add("cl-quoted-line")
            manual = _MANUAL_A.match(line)
            if manual:
                line = manual.group(1)
                changed.add("cl-manual-a-line")
            fixed.append(line)
        if changed:
            args["lines"] = "\n".join(fixed)
            for cause in sorted(changed):
                repairs.append({"cause": cause, "change": {"cl-quoted-line": "a statement line was in quotes; ran it unquoted",
                                                           "cl-manual-a-line": "a manual `A name(...)` line was meant as the call; ran the call"}[cause]})
    return args, repairs


def _json_lines(text: str) -> Any:
    """The program when its text is JSON: one call, a list, or one call per line."""
    for pieces in ([text], [line for line in text.splitlines() if line.strip()]):
        try:
            rows = [json.loads(piece) for piece in pieces]
        except ValueError:
            continue
        rows = rows[0] if len(rows) == 1 and isinstance(rows[0], list) else rows
        if all(isinstance(row, str) or _json_call(row) for row in rows):
            return rows
    return None


_CALL_KEYS = ("tool", "action", "name", "run", "procedure", "arguments", "args", "inputs")


def _program(value: Any) -> bool:
    return bool(value) and (isinstance(value, str) and bool(value.strip()) or isinstance(value, (list, dict)))


def _json_call(value: Any) -> str:
    """A tool call written as JSON ({"tool": "files.mkdir", "arguments": {...}}) as its CL line, '' when it is not one."""
    if not isinstance(value, dict):
        return ""
    procedure = value.get("run") or value.get("procedure")
    name = procedure or value.get("tool") or value.get("action") or value.get("name")
    inner = next((value[key] for key in ("arguments", "args", "inputs") if key in value), {})
    if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z_][\w-]*(?:\.[\w-]+)+", name.strip()) or not isinstance(inner, dict):
        return ""
    name = name.strip().removeprefix("neyvia.")
    return (("run " if procedure else "") + name + "("
            + ", ".join(f"{key}={json.dumps(item, ensure_ascii=False, default=str)}" for key, item in inner.items()) + ")")


def describe_arguments(args: Any) -> Any:
    """describe(tool="files.mkdir") reads name=, describe(search="mkdir") reads query=; a key already given wins."""
    if not enabled() or not isinstance(args, dict):
        return args
    fixed = dict(args)
    for wrong, right in DESCRIBE_KEYS.items():
        if wrong in fixed and isinstance(fixed[wrong], str) and not fixed.get(right):
            fixed[right] = fixed.pop(wrong)
    return fixed


def recovery_call(name: str, refused: Any) -> dict[str, Any] | None:
    """The neyvia.cl call to run in place of a refused direct call, when its recipe may run quietly."""
    if not enabled() or name not in AUTO_RECOVER or not isinstance(refused, dict) or refused.get("status") != "cl_goal_required":
        return None
    recovery = refused.get("recovery") or {}
    if recovery.get("tool") != "neyvia.cl" or not isinstance((recovery.get("arguments") or {}).get("lines"), str):
        return None
    return {"tool": "neyvia.cl", "arguments": dict(recovery["arguments"])}


def needs_action_id(result: Any) -> bool:
    return enabled() and isinstance(result, dict) and result.get("status") == "action_id_required"


def note(repairs: list[dict[str, str]]) -> str:
    return "Neyvia fixed this call before running it: " + "; ".join(row["change"] for row in repairs) + "."


def record(root: str | Path, tool: str, repairs: list[dict[str, str]], *, worked: bool, chat: str = "") -> None:
    """Keep each repair in tool_repairs.jsonl (the log terminal.exec repairs use), with the tool and the chat."""
    try:
        folder = Path(root) / ".agent_control"
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "tool_repairs.jsonl", "a", encoding="utf-8") as handle:
            for row in repairs:
                handle.write(json.dumps({"at": round(time.time(), 3), "tool": tool, "chat": chat, "worked": worked, **row},
                                        ensure_ascii=False) + "\n")
    except OSError:
        pass
