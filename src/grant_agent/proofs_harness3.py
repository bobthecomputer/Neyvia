"""Self-check for the harness work of wave 42 (ideas 25-27, 32-33, 35, 43, 47 and the gateway fast path).

Offline and private: every case runs in a temporary folder with its own state (NEYVIA_UI_STATE_ROOT,
NEYVIA_TASK_MEMORY_ROOT); a model's answer, where one is needed, is a recorded one. Contracts: harness.* in
manuals/cl/memory.cl (area harness3).
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

KEYS = ("NEYVIA_UI_STATE_ROOT", "NEYVIA_TASK_MEMORY_ROOT", "NEYVIA_LEARNING", "NEYVIA_FIX_CONTRACTS",
        "NEYVIA_LEARNED_IN_MANUALS", "NEYVIA_TOOL_REPAIR", "NEYVIA_ATTEMPTS", "NEYVIA_CODEX_SHELL", "NEYVIA_CL_HELP_FULL",
        "NEYVIA_FIX_CONTRACT_LOG", "NEYVIA_CODEX_APP_SHELL")


@contextmanager
def _scratch():
    saved = {key: os.environ.get(key) for key in KEYS}
    with tempfile.TemporaryDirectory(prefix="h3-contract-") as folder:
        for key in KEYS:
            os.environ.pop(key, None)
        os.environ["NEYVIA_UI_STATE_ROOT"] = folder
        os.environ["NEYVIA_TASK_MEMORY_ROOT"] = str(Path(folder) / "task-memory")
        try:
            yield Path(folder)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _git(folder: Path, *args: str) -> str:
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True, check=True,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return done.stdout.strip()


GOOD_CHECK = ("from calc import total\n\ndef check() -> bool:\n    return total([2, 3], discount=0.2) == 4.0\n")
WEAK_CHECK = ("from calc import total\n\ndef check() -> bool:\n    return total([]) == 0\n")


def fix_from_chat(state: Path) -> bool:
    """A bug fixed in a turn becomes a contract only when its check fails on the start commit and passes now."""
    from . import fix_from_chat as fix
    default_off = fix.enabled() is False
    os.environ["NEYVIA_FIX_CONTRACTS"] = "1"
    repo = state / "proj"
    repo.mkdir()
    (repo / "calc.py").write_text("def total(items, discount=0.0):\n    return sum(items) * discount\n", encoding="utf-8")
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "start")
    start = fix.head_of(repo)
    (repo / "calc.py").write_text("def total(items, discount=0.0):\n    return sum(items) * (1 - discount)\n", encoding="utf-8")
    edited = [str(repo / "calc.py")]
    request = "The total is wrong when a discount is given, fix it"
    kept = fix.make(repo, start=start, request=request, edited=edited, write=lambda prompt, folder: (
        {"kind": "check", "name": "discount_total", "claim": "total now subtracts the discount", "code": GOOD_CHECK}, {}))
    weak = fix.make(repo, start=start, request=request, edited=edited, write=lambda prompt, folder: (
        {"kind": "check", "name": "plain_total", "claim": "total adds", "code": WEAK_CHECK}, {}))
    saved = repo / kept.get("file", "missing")
    index = json.loads((repo / ".neyvia/fix-contracts/index.json").read_text(encoding="utf-8"))
    now = fix.check_all(repo)
    not_bug = fix.make(repo, start=start, request="rename the variable", edited=edited, write=None)
    os.environ["NEYVIA_FIX_CONTRACTS"] = "0"
    off = fix.make(repo, start=start, request=request, edited=edited, write=None)
    off_head = fix.head_of(repo)
    return (kept["outcome"] == "kept" and not kept["old"]["ok"] and all(r["ok"] for r in kept["new"])
            and saved.is_file() and "def check" in saved.read_text(encoding="utf-8")
            and weak["outcome"] == "dropped" and "proves nothing" in weak["why"]
            and [row["name"] for row in index["contracts"]] == ["discount_total"]
            and len(now) == 1 and now[0]["ok"] and kept["cl"].startswith("-- @proof ")
            and not_bug["outcome"] == "not a bug report" and off["outcome"] == "off" and off_head is None and default_off)


def learned_in_manual(state: Path) -> bool:
    """Corrections made in two chats show in the manual of how the person works (paul_manual.home) with the C check a rejection added; a repeated
    tool error shows in its tool's own layer; the switch leaves the manuals as shipped."""
    from . import learned_rules
    from .cl.integration import learned_lines
    from .paul_manual import home
    rules = [
        {"id": "lr-cor-aaaa1111", "kind": "correction", "status": "active", "count": 2, "scope": "pc",
         "cl": "X Neyvia UI: render and look at every page before showing it", "check": "C rendered page -> looked at before shown"},
        {"id": "lr-cor-bbbb2222", "kind": "correction", "status": "candidate", "count": 1, "scope": "pc",
         "cl": "X one chat only: not a rule yet"},
        {"id": "lr-too-cccc3333", "kind": "tool", "status": "active", "count": 3, "scope": "pc",
         "signature": "neyvia.timer.start|boom", "cl": "X neyvia.timer.start: give a label"},
    ]
    path = learned_rules.store_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": "neyvia.learned-rules.v1", "rules": rules}), encoding="utf-8")
    person = learned_lines(home())
    timer = learned_lines("timer")
    files = learned_lines("files")
    os.environ["NEYVIA_LEARNED_IN_MANUALS"] = "0"
    off = learned_lines(home())
    os.environ.pop("NEYVIA_LEARNED_IN_MANUALS")
    os.environ["NEYVIA_LEARNING"] = "0"
    learning_off = learned_lines(home())
    return (person == ["X Neyvia UI: render and look at every page before showing it  (learned, lr-cor-aaaa1111)",
                       "C rendered page -> looked at before shown"]
            and timer == ["X neyvia.timer.start: give a label  (learned, lr-too-cccc3333)"]
            and files == [] and off == [] and learning_off == [])


def quiet_repair(state: Path) -> bool:
    """The neyvia.cl call shapes Haiku got wrong run as meant, each repair named; a direct folder change gets its CL
    lines; NEYVIA_TOOL_REPAIR=0 runs every call as sent."""
    from . import cl_repair
    from .neyvia_cl import mutation_recovery
    keyed, r1 = cl_repair.cl_arguments({"code": 'G: files.stat(path="d").kind == "folder"\nfiles.mkdir(path="d")\ndone()'})
    listed, r2 = cl_repair.cl_arguments({"lines": ['G: files.stat(path="d").kind == "folder"', 'files.mkdir(path="d")', "done()"]})
    quoted, r3 = cl_repair.cl_arguments({"lines": '"files.mkdir(path=\\"d\\")"\nA files.mkdir(path="e")'})
    same, r4 = cl_repair.cl_arguments({"lines": 'files.mkdir(path="d")'})
    refused = mutation_recovery("neyvia.files.mkdir", {"path": "drafts"}, None)
    call = cl_repair.recovery_call("neyvia.files.mkdir", refused)
    os.environ["NEYVIA_TOOL_REPAIR"] = "0"
    off, r5 = cl_repair.cl_arguments({"code": "done()"})
    return ("lines" in keyed and [r["cause"] for r in r1] == ["cl-lines-key"]
            and listed["lines"].count("\n") == 2 and [r["cause"] for r in r2] == ["cl-lines-list"]
            and quoted["lines"] == 'files.mkdir(path="d")\nfiles.mkdir(path="e")'
            and {r["cause"] for r in r3} == {"cl-quoted-line", "cl-manual-a-line"}
            and r4 == [] and same == {"lines": 'files.mkdir(path="d")'}
            and call is not None and call["tool"] == "neyvia.cl" and call["arguments"]["lines"].startswith("G: files.stat(path='drafts')")
            and "Neyvia fixed this call" in cl_repair.note(r1) and off == {"code": "done()"} and r5 == [])


def attempts_off_by_default(state: Path) -> bool:
    """One attempt unless the turn or NEYVIA_ATTEMPTS asks; capped at 4; Claude Code chats that may edit and have a
    check command only; anything else runs once and says why."""
    from .attempts import Attempts, wanted
    from .connected_sessions.model import TurnOptions
    folder = state / "proj"
    folder.mkdir()
    full = TurnOptions(permission_mode="bypassPermissions", attempts=3)
    none_yet, why_none = Attempts.for_turn({"app": "claude-code"}, full, "fix it", str(folder))
    (folder / ".neyvia").mkdir()
    (folder / ".neyvia/checks.json").write_text(json.dumps({"checkCommand": "python check.py"}), encoding="utf-8")
    several, why = Attempts.for_turn({"app": "claude-code"}, full, "fix it", str(folder))
    codex, why_codex = Attempts.for_turn({"app": "codex"}, full, "fix it", str(folder))
    default = wanted(TurnOptions())
    os.environ["NEYVIA_ATTEMPTS"] = "9"
    capped = wanted(TurnOptions())
    return (default == 1 and capped == 4 and none_yet is None and "checks" in why_none
            and several is not None and several.count == 3 and several.check == "python check.py" and why == ""
            and codex is None and "Claude Code" in why_codex)


def attempts_pick_best(state: Path) -> bool:
    """Attempts run in their own copies; the project's check judges each; the one that passes is copied back, the
    copies are deleted and the chat's own turn gets the request back to check and finish."""
    from .attempts import Attempts
    folder = state / "proj"
    folder.mkdir()
    (folder / "calc.py").write_text("def add(a, b):\n    return a - b\n", encoding="utf-8")
    (folder / "check.py").write_text("import sys\nfrom calc import add\nsys.exit(0 if add(2, 3) == 5 else 1)\n", encoding="utf-8")
    several = Attempts(3, "claude-haiku-5-5", folder, "add is wrong, fix it", "python check.py", "bypassPermissions", 60)
    bodies = {0: "    return a * b\n", 1: "    return a + b\n", 2: None}

    def fake(index, stopped):
        row = several.rows[index]
        if bodies[index]:
            Path(row["folder"], "calc.py").write_text("def add(a, b):\n" + bodies[index], encoding="utf-8")
        row["seconds"] = 1.0
    several._one = fake
    message = several.run()
    receipt = several.receipt()
    return ((folder / "calc.py").read_text(encoding="utf-8").endswith("return a + b\n") and several.kept == 1
            and not several.work.exists() and "add is wrong, fix it" in message
            and receipt.get("count") == 3 and sum(1 for row in receipt.get("attempts", []) if row["check"]["passed"]) == 1)


def gateway_fast_path(state: Path) -> bool:
    """Off by default for Codex app chats (it measured slower there); with NEYVIA_CODEX_APP_SHELL=1 a chat in Full access
    gets Neyvia's fast command tool (terminal.exec, approved, with its note); other modes and NEYVIA_CODEX_SHELL=0 do not."""
    from . import neyvia_missions
    from .neyvia_intent_plan import codex_thread_params

    def row(mode):
        config = neyvia_missions.chat_gateway_config(str(state), mode, "codex-run:contract", str(state))
        shell = neyvia_missions.gateway_shell_of(config)
        note = codex_thread_params(True, shell=shell)["developerInstructions"]
        return shell, "neyvia.terminal.exec" in config["mcp_servers.neyvia"]["tools"], "neyvia_terminal_exec" in note
    default = row("full")
    os.environ["NEYVIA_CODEX_APP_SHELL"] = "1"
    full, ask, read = row("full"), row("ask"), row("read-only")
    os.environ["NEYVIA_CODEX_SHELL"] = "0"
    off = row("full")
    return (default == ("", False, False) and full == ("prefer", True, True) and ask == ("", False, False)
            and read == ("", False, False) and off == ("", False, False))


def help_compact(state: Path) -> bool:
    """help(layer) at level 1 keeps every action, says what the layer's own procedures are for instead of the goal that
    checks them, and lists its self-checks and other manuals' procedures by name; level 2 and NEYVIA_CL_HELP_FULL=1 give the whole manual."""
    from .cl.integration import compact_help
    long_goal = "G: " + "x" * 900
    lines = ["L workspace v2 -- files", "A workspace.read(path) ~", f"P workspace.edit(path) {long_goal}", f"P workspace.proof-1() {long_goal}",
             f"P notes.capture(path) {long_goal}", "X workspace: keep CRLF"]
    short = compact_help("workspace", list(lines), {"workspace.edit": "Edit one file", "workspace.proof-1": "It holds"}, {"workspace.proof-1"})
    text = "\n".join(short)
    os.environ["NEYVIA_CL_HELP_FULL"] = "1"
    full = compact_help("workspace", list(lines))
    return ("A workspace.read(path) ~" in short and "P workspace.edit(path) -- Edit one file" in short
            and "P self-checks of this layer, by name: proof-1" in short
            and 'help("workspace", 2)' in text and len(text) < len("\n".join(lines)) and "notes" in text
            and not any(line.startswith("P notes.capture") for line in short) and full == lines)


CASES = {"harness.fix-from-chat": fix_from_chat, "harness.learned-in-manual": learned_in_manual,
         "harness.quiet-repair": quiet_repair, "harness.attempts-off-by-default": attempts_off_by_default,
         "harness.attempts-pick-best": attempts_pick_best, "harness.gateway-fast-path": gateway_fast_path,
         "harness.help-compact": help_compact}
CONTRACTS = tuple(CASES)


def self_check(root=None):
    wanted = set(json.loads(os.environ.get("NEYVIA_GATE_CONTRACTS") or "[]")) or set(CASES)
    cases = []
    for identity, case in CASES.items():
        if identity not in wanted:
            continue
        with _scratch() as state:
            try:
                ok, error = bool(case(state)), None
            except Exception as exc:  # noqa: BLE001 - a raised case is a failed contract with its reason
                ok, error = False, f"{type(exc).__name__}: {str(exc)[:300]}"
        cases.append({"id": identity, "contracts": [identity], "ok": ok, **({"error": error} if error else {})})
    return {"ok": all(case["ok"] for case in cases), "contracts": [case["id"] for case in cases], "cases": cases}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
