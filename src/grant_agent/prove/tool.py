"""The one tool, ``neyvia.prove``: what it takes, who may run it, and its answer in plain words."""
from __future__ import annotations

import os
import re
import shlex
import subprocess
import sys
from pathlib import Path

from ..task_memory import strip_secrets
from .bite import bite
from .copies import ProveError
from .difference import difference
from .narrow import narrow
from .promises import Promises, needed, promises, shown
from .race import as_patch, race, take
from .session import session

DO = ("bite", "narrow", "race", "difference", "promises")
MAX_SECONDS = 1800

DESCRIPTION = (
    "Work on the change itself instead of trusting a green check. do=bite: would this check notice my change? It takes pieces of the change out in "
    "a copy and names the lines the check passes without. do=narrow: which of my edits broke it? do=race: try 2 to 6 fixes at once with one check and rank them. "
    "do=difference: what does the code do now that it didn't before, as calls and answers. do=promises: what earlier work rests on, kept and checked again. "
    "Runs your own check command in throwaway copies; your files are only written by race with apply.")

SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["do"],
    "properties": {
        "do": {"type": "string", "enum": list(DO)},
        "check": {"type": "string", "minLength": 1, "maxLength": 8000, "description": "The command, as you would type it in the project. For difference, any command that uses the changed code."},
        "folder": {"type": "string", "description": "The project folder. Default: the folder this chat works in."},
        "cwd": {"type": "string", "description": "Where the check runs, inside the project."},
        "shell": {"type": "string", "enum": ["auto", "powershell", "bash", "cmd", "python"]},
        "since": {"type": "string", "description": "What the change is compared with: a commit (default: the last one), or a folder that holds the earlier files."},
        "paths": {"type": "array", "items": {"type": "string"}, "maxItems": 100, "description": "Only these changed files or folders."},
        "fixes": {"type": "array", "minItems": 2, "maxItems": 6, "description": "race: each {name, patch} or {name, edits:[{path, old, new}]} or {name, files:{path: content}}.",
                  "items": {"type": "object", "properties": {"name": {"type": "string"}, "patch": {"type": "string"}, "edits": {"type": "array", "items": {"type": "object"}},
                                                               "files": {"type": "object"}}}},
        "apply": {"type": "string", "description": "race: write one fix into the project, by name, or best."},
        "race": {"type": "string", "description": "With apply: the id of an earlier race."},
        "claim": {"type": "string", "maxLength": 300, "description": "What now works, in plain words. bite keeps it as a promise when the check needs every part of the change; promises keeps it with check and files."},
        "files": {"type": "array", "items": {"type": "string"}, "maxItems": 20, "description": "promises: the lines the claim rests on, as path:from-to."},
        "again": {"type": "string", "description": "promises: check one again by id, or all."},
        "retire": {"type": "string", "description": "promises: give one up, by id, with why."},
        "why": {"type": "string", "maxLength": 300},
        "seconds": {"type": "integer", "minimum": 5, "maximum": MAX_SECONDS, "description": "Time for everything together. Default 300; a slow check stretches it to 540 by itself."},
        "runSeconds": {"type": "integer", "minimum": 1, "maximum": MAX_SECONDS, "description": "Time limit of one run (default 120)."},
        "chat": {"type": "string", "maxLength": 200, "description": "Filled in by Neyvia."},
    }}


def clean(value):
    """Nothing that looks like a secret leaves here, whatever a check printed or a function was given."""
    if isinstance(value, str):
        return strip_secrets(value)
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    return [clean(item) for item in value] if isinstance(value, (list, tuple)) else value


def quoted(part: str) -> str:
    """One word for a Windows terminal, always in quotes when it holds more than plain letters: Git Bash, Claude Code's
    Bash tool on Windows, drops the \\ of a bare path."""
    if re.search(r"[$`]", part) and "'" not in part:
        return "'" + part + "'"  # in "..." both Git Bash and PowerShell would fill in $HOME themselves
    line = subprocess.list2cmdline([part])
    if line.startswith('"') or re.fullmatch(r"[\w./:=,+-]+", part):
        return line
    return '"' + line + "\\" * (len(part) - len(part.rstrip("\\"))) + '"'


def terminal_line(arguments: dict, state_root) -> str:
    """The same question as a command for the caller's own terminal, where its own permissions decide."""
    argv = [sys.executable, str(Path(__file__).with_name("__main__.py")), str(arguments.get("do") or "bite"), "--state", str(state_root)]
    for key, value in arguments.items():
        if key in {"do", "chat", "fixes"} or value in (None, "", []):
            continue
        for item in value if isinstance(value, list) else [value]:
            argv += [f"--{key}", str(item)]
    argv += ["--fixes", "fixes.json"] if arguments.get("fixes") else []
    return " ".join(map(quoted, argv)) if os.name == "nt" else shlex.join(argv)


def call(arguments: dict, *, folder, state_root, chat: dict | None = None, may_run: bool = True, cancelled=None) -> dict:
    """Answer one question. ``may_run``: the caller may run this command here without being asked; otherwise it gets
    the line for its own terminal. ``chat`` is who asks."""
    args = {key: value for key, value in arguments.items() if value is not None}
    do = args.get("do")
    if do not in DO:
        return {"ok": False, "error": "do is one of " + ", ".join(DO) + "."}
    where = Path(args.get("folder") or folder)
    common = {"cwd": args.get("cwd") or "", "shell": args.get("shell") or "auto", "limit_s": args.get("runSeconds")}
    seconds = float(min(MAX_SECONDS, args["seconds"])) if args.get("seconds") else None
    runs = not (do == "promises" and not args.get("claim") and not args.get("again") or do == "race" and args.get("race"))
    note = " In PowerShell, write & in front of it." if os.name == "nt" else ""
    try:
        if runs and not may_run:
            if do == "race":
                return {"ok": False, "status": "own_terminal", "error": "This chat asks before it runs commands, so run the race in your own terminal: write the fixes to fixes.json, then run the command." + note,
                        "command": terminal_line(args, state_root)}
            return {"ok": False, "status": "own_terminal", "error": "This chat asks before it runs commands. Run this in your own terminal instead; the answer is the same." + note,
                    "command": terminal_line(args, state_root)}
        if do == "promises":
            return clean(promises(Promises(state_root), where, {**args, "seconds": seconds or 300}, chat=chat or {"id": args.get("chat") or ""}))
        if do == "race":
            if args.get("race"):
                if not args.get("apply") or args["apply"] == "best":
                    raise ProveError("Say which fix to apply, by name.")
                if not may_run:
                    return {"ok": True, "verdict": "patch", "line": "Make this change with your own edit tool.", "patch": as_patch(args["race"], args["apply"])}
                done = take(args["race"], args["apply"])
                return {**done, "verdict": "applied" if done["ok"] else "refused", "line": f"{args['apply']} is in your files: {', '.join(done['files'])}." if done["ok"] else done["why"]}
            return clean(race(where, args.get("check") or "", args.get("fixes"), seconds=seconds, apply=args.get("apply") or "", cancelled=cancelled, **common))
        with session(where, args.get("check") or "", since=args.get("since") or "", paths=args.get("paths"), seconds=seconds, cancelled=cancelled, **common) as work:
            answer = {"bite": bite, "narrow": narrow, "difference": difference}[do](work)
            if do == "bite" and args.get("claim"):  # the check was seen to need every part of the change, so the claim can be kept
                rests = needed(work) if answer["verdict"] == "noticed" else []
                if rests:
                    answer["promise"] = shown(Promises(state_root).keep(work.project, args["claim"], work.check, rests, chat=chat or {"id": args.get("chat") or ""}, ms=answer["checkMs"]))
                else:
                    answer["notes"] = [*(answer.get("notes") or []), "The claim was not kept: the check does not prove all of the change yet."]
            return clean(answer)
    except (ProveError, ValueError, OSError, RuntimeError, TimeoutError) as error:
        return {"ok": False, "error": strip_secrets(str(error))[:600]}


def attach(registry, spec_type) -> None:
    """``neyvia.prove`` and its contracts in the native tool registry. It runs commands, so like terminal.exec it needs Full access."""
    from ..caller_paths import CALLER_FOLDER
    from ..ui_command_bus import state_root
    registry._specs["neyvia.prove"] = spec_type(
        name="neyvia.prove", description=DESCRIPTION, category="runtime", mutability_class="external_action", risk_level="high", requires_approval=True,
        parallel_safe=False, capabilities=("neyvia.prove", "terminal.exec"),
        aliases=("does the test notice my change", "mutation test", "which edit broke it", "bisect my diff", "delta debugging", "try several fixes", "compare patches",
                 "behaviour diff", "what changed in behaviour", "regression", "what rests on this line"),
        input_schema=SCHEMA)
    registry._handlers["neyvia.prove"] = lambda args: call(args, folder=CALLER_FOLDER.get() or registry.root, state_root=state_root(registry.root))
    registry._specs["neyvia.prove.contracts"] = spec_type(
        name="neyvia.prove.contracts", description="Run the contracts of neyvia.prove on small throwaway projects with a known truth; full=true runs the whole seeded set. No model calls.",
        category="manuals", mutability_class="read", parallel_safe=False,
        input_schema={"type": "object", "properties": {"full": {"type": "boolean"}}, "additionalProperties": False})

    def contracts(args):
        from .contracts import run
        return run(args)
    registry._handlers["neyvia.prove.contracts"] = contracts

