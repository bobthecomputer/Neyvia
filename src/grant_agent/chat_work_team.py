"""The workers of one in-chat plan as a team: their own folders, one shared board, and lessons from earlier plans.

The plan card stays the only surface (no new screen). This module adds what a good lead gives a team:
- each worker gets its own Git folder of the project (a worktree; writers on their own branch), so the merge
  desk can bring their work together at the end and nobody edits a file under someone else;
- one board per plan: workers post findings and decisions, read each other's posts, and every file a worker
  edits is claimed for it (the Claude Code hook in chat_work_guard refuses a second worker);
- lessons from earlier plans in the same project: plans that finished and were kept rank first, and a file
  that had to be added to a worker mid-run is given to the matching worker of the next similar plan from the
  start.

Off switches (environment): NEYVIA_CHAT_WORK_AUTO=0 (no automatic plan proposals in parent chats),
NEYVIA_CHAT_WORK_FOLDERS=0 (workers share the parent folder, as before), NEYVIA_CHAT_WORK_GUARD=0 (no worker
hook), NEYVIA_CHAT_WORK_LEARN=0 (no lessons), NEYVIA_CHAT_WORK_DESK=0 (no merge desk; see chat_work_desk).
NEYVIA_CHAT_WORK_TEAM=0 is the one switch for all five at once (plans then work as before this lane).
"""
from __future__ import annotations

from contextvars import ContextVar
from contextlib import contextmanager
import json
import os
import re
import shlex
import sqlite3
import sys
import time
from pathlib import Path

from . import chat_work_guard as guard
from .state_recovery import database_address

BOARD_CALLER = ContextVar("chat_work_board_caller", default=None)

KINDS = {"native": "neyvia", "claude-code": "claude-code", "codex": "codex"}
# Workers' models by kind and role. Native keeps chat_work_policy.ROUTES. Claude Code workers use Haiku 5.5 (the
# models lane's cheap route, 27/28 on its bench) and Opus 5.5 for architecture; Codex chats use the Native models.
MODELS = {"claude-code": {"build": "haiku", "review": "haiku", "volume": "haiku", "architecture": "opus"},
          "codex": {"build": "gpt-6.1-sol", "review": "gpt-6.1-sol", "volume": "gpt-6-luna", "architecture": "gpt-6-astra"}}
LABELS = {"neyvia": "Neyvia", "claude-code": "Claude Code", "codex": "Codex"}
WORKER_MARK = "This worker was dispatched from the approved plan."
# How Neyvia's own message to a chat begins when the helpers of a recipe have handed in (ask_for_review).
HANDED_IN = "The helpers of the recipe that the person ran in this chat have handed in their work."
PLAN_HANDED_IN = "The helpers of the plan in this chat have handed in their work."
INTEGRATOR_GUIDANCE = (
    'For workers you dispatch, remain the accountable integrator across handoffs. After work_follow, read '
    'work_state.handins. Inspect each assignment, actual changed files, acceptance check and supplied proof. '
    'Record your verdict with agents.message(action="review",workId,workerId,expectedRunId,scopeDigest,'
    'decision="accept"|"reject",text="actual evidence or the concrete missing work"). '
    'Use the exact current run and digest from the hand-in. Incomplete deliveries cannot be accepted; '
    'rejection attempts read-only feedback to the worker and retains its delivery status. '
    'A completed worker run is not acceptance: outcomeVerified requires every current hand-in to be accepted. '
    'Load orchestra for the review and scoped ask/steer/stop procedures.'
)
_VERBS = re.compile(r"\b(audit|fix|build|add|write|review|check|make|create|implement|test|refactor|design|update|rename|"
                    r"remove|document|research|compare|migrate|port|clean|improve|polish|translate|draft|prove|measure)\w*\b", re.I)


_SWITCHES: dict = {"path": None, "mtime": None, "values": {}}


def switch(name: str, default: str | None = None) -> str | None:
    """A switch from the environment, else from <state root>/.neyvia/chat-work-switches.json ({"NAME": "0"}).

    The file lets the owner (or a scratch service, whose launcher drops NEYVIA_* variables) set the same switches
    without restarting anything; the environment still wins."""
    if name in os.environ:
        return os.environ[name]
    root = os.environ.get("NEYVIA_UI_STATE_ROOT")
    if not root:
        return default
    path = Path(root) / ".neyvia" / "chat-work-switches.json"
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return default
    if _SWITCHES["path"] != path or _SWITCHES["mtime"] != mtime:
        try:
            values = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            values = {}
        _SWITCHES.update(path=path, mtime=mtime, values=values if isinstance(values, dict) else {})
    value = _SWITCHES["values"].get(name)
    return default if value is None else str(value)


TEAM_SWITCHES = {"NEYVIA_CHAT_WORK_AUTO", "NEYVIA_CHAT_WORK_FOLDERS", "NEYVIA_CHAT_WORK_GUARD", "NEYVIA_CHAT_WORK_LEARN",
                 "NEYVIA_CHAT_WORK_DESK", "NEYVIA_CHAT_WORK_LEARN_MODELS"}


def on(name: str) -> bool:
    if name in TEAM_SWITCHES and switch("NEYVIA_CHAT_WORK_TEAM", "1") == "0":
        return False
    return switch(name, "1") != "0"


# ------------------------------------------------------------------ routes

def route(role: str, kind: str | None, root=None) -> tuple[str, str]:
    """(app, model) for a worker; unknown kinds are refused, never substituted. With the state ``root``, a Neyvia worker takes
    the model a new Neyvia chat gets where its usual ChatGPT one cannot run."""
    from .chat_work_policy import ROUTES
    kind = kind or "native"
    if kind not in KINDS:
        raise ValueError("Worker kind must be one of: " + ", ".join(KINDS))
    if kind == "native":
        app, model = ROUTES[role]
        if root is not None:
            from .connected_sessions.neyvia_options import other_route
            model = other_route(root) or model
        return app, model
    return KINDS[kind], MODELS[kind][role]


def default_kind(main_chat_id: str) -> str:
    """Workers use the parent's own harness unless the plan names another kind."""
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(main_chat_id or "")
    if main_chat_id.startswith("external:claude-code:") or (parsed and parsed[0] == "claude-code"):
        return "claude-code"
    if parsed and parsed[0] == "codex":
        return "codex"
    kind = switch("NEYVIA_CHAT_WORK_KIND")
    return kind if kind in KINDS else "native"


def max_active(app: str) -> int:
    """Two heavy jobs at once (Native, Codex: unchanged); Claude Code workers are a CLI each, three at once."""
    raw = switch("NEYVIA_CHAT_WORK_MAX_ACTIVE")
    if raw and raw.isdigit():
        return max(1, min(6, int(raw)))
    return 3 if app == "claude-code" else 2


def active_jobs(broker, row) -> int:
    """Running jobs that compete for a slot; the parent chat proposing its own plan is not a worker job."""
    return sum(1 for run in broker.store.active() if run.get("sessionId") != row["mainChatId"])


# ------------------------------------------------------------------ worker folders

def _git(folder, *args, check=True):
    from .neyvia_parallel_git import git
    return git(folder, *args, check=check)


def repo_root(cwd) -> Path | None:
    result = _git(cwd, "rev-parse", "--show-toplevel", check=False)
    return Path(result.stdout.strip()).resolve() if result.returncode == 0 and result.stdout.strip() else None


def begin(row) -> dict | None:
    """At approval: the commit every worker starts from. None means workers share the parent folder."""
    if not on("NEYVIA_CHAT_WORK_FOLDERS"):
        return None
    top = repo_root(row["cwd"])
    if top is None:
        return None
    head = _git(top, "rev-parse", "--verify", "HEAD", check=False)
    if head.returncode:
        return None  # a repository without a first commit has nothing to branch from
    cwd = Path(row["cwd"]).resolve()
    container = top / ".neyvia-worktrees" / ("cw-" + row["id"][:10])
    if any(p.is_symlink() or p.is_junction() for p in (top / ".neyvia-worktrees", container) if p.exists()):
        raise ValueError("The worker folder container must not be a link")
    return {"repo": str(top), "prefix": cwd.relative_to(top).as_posix() if cwd != top else "",
            "commit": head.stdout.strip(), "container": str(container), "run": "cw-" + row["id"][:10],
            "dirty": [p for p in _git(top, "status", "--porcelain", "--", ".", ":(exclude).neyvia-worktrees").stdout.splitlines() if p]}


def branch(row, worker) -> str:
    return "chat-work/" + row["id"][:10] + "/w" + worker["id"]


def _exclude(repo: Path) -> None:
    raw = Path(_git(repo, "rev-parse", "--git-path", "info/exclude").stdout.strip())
    from .project_privacy import leave_out
    leave_out(repo, raw if raw.is_absolute() else repo / raw,
              ["/.neyvia-worktrees/", ".claude/settings.local.json", "/.agent_control/"])


def folder(row, worker, read_only: bool) -> str:
    """The worker's working folder: its own worktree when the plan has one, else the parent's folder."""
    team = row.get("team")
    if not team:
        return row["cwd"]
    repo, path = Path(team["repo"]), Path(team["container"]) / ("w" + worker["id"])
    if not path.exists():
        _exclude(repo)
        path.parent.mkdir(parents=True, exist_ok=True)
        from .neyvia_parallel_git import add_worktree
        add_worktree(repo, path, team["commit"], *(["--detach"] if read_only else ["-b", branch(row, worker)]))
    worker["folder"] = str(path)
    worker["branch"] = None if read_only else branch(row, worker)
    cwd = path / team["prefix"] if team["prefix"] else path
    if worker["app"] == "claude-code":
        if on("NEYVIA_CHAT_WORK_GUARD"):
            _write_hook(board_path(row), worker["id"], path, cwd)
        from .connected_sessions.claude_trust import trust_folder
        trust_folder(path)  # Neyvia made this folder for the owner's approved plan; no trust menu stops it
    return str(cwd)


def _write_hook(board: Path, worker_id: str, root: Path, cwd: Path) -> None:
    python = Path(sys.executable).as_posix()
    command = shlex.join([python, "-I", Path(guard.__file__).resolve().as_posix(), board.resolve().as_posix(),
                          worker_id, cwd.resolve().as_posix()])
    from .durability import atomic_write_text
    from .project_privacy import clear_way, lies_in, read_plain
    folder = root / ".claude"
    # Git on Windows, where it may not make links, writes a committed one as a plain file that names its target.
    as_file = folder.is_file() and not folder.is_symlink() and _git(root, "ls-files", "-s", "--", ".claude", check=False).stdout.startswith("120000 ")
    if as_file or folder.is_symlink() and not (folder.is_dir() and lies_in(folder, root)):
        # The project's link leads out of this worker's own copy, for example to the person's settings for every chat.
        # Here it becomes a folder; Git is told to keep the link, so this is no part of the worker's change.
        folder.unlink()
        _git(root, "update-index", "--skip-worktree", "--", ".claude", check=False)
    target = clear_way(folder / "settings.local.json")
    try:
        settings = json.loads(read_plain(target))
    except (OSError, ValueError):
        settings = {}
    settings = settings if isinstance(settings, dict) else {}
    if not isinstance(settings.get("hooks"), dict):
        settings["hooks"] = {}
    if not isinstance(settings["hooks"].get("PreToolUse"), list):
        settings["hooks"]["PreToolUse"] = []
    hooks = settings["hooks"]["PreToolUse"]
    hooks[:] = [h for h in hooks if "chat_work_guard" not in json.dumps(h)]
    hooks.append({"matcher": "Edit|Write|MultiEdit|NotebookEdit|Bash|PowerShell",
                  "hooks": [{"type": "command", "command": command, "timeout": 15}]})
    atomic_write_text(target, json.dumps(settings, indent=1))


# ------------------------------------------------------------------ the board

def board_path(row_or_id) -> Path:
    from .ui_command_bus import state_root
    identity = row_or_id["id"] if isinstance(row_or_id, dict) else str(row_or_id)
    if not re.fullmatch(r"[0-9a-f]{8,64}", identity):
        raise ValueError("Unknown work id")
    root = row_or_id.get("stateRoot") if isinstance(row_or_id, dict) else None
    return Path(root or state_root(Path.cwd())) / ".neyvia" / "chat-work" / (identity + ".board.json")


def sync(row, contracts: dict) -> None:
    """Declared owners on the board follow the plan: adding, rescoping or stopping a worker updates them."""
    path = board_path(row)
    with guard.locked(path):
        board = guard.read(path)
        guard.require_settled(board)
        board["workId"] = row["id"]
        board["workers"] = {w["id"]: {"title": contracts[w["id"]]["title"] if w["id"] in contracts else w["id"],
                                      "readOnly": contracts.get(w["id"], {}).get("readOnly", True),
                                      "files": contracts.get(w["id"], {}).get("files", []), "state": w["status"]}
                            for w in row["workers"]}
        guard.write(path, board)


def view(row) -> dict | None:
    path = board_path(row)
    if not path.is_file():
        return None
    board = guard.read(path)
    return {"posts": [{k: p[k] for k in ("id", "worker", "kind", "text", "files", "at", "readBy")} for p in board["posts"][-30:]],
            "claims": [c for c in board["claims"] if c.get("how") == "automatic"][-30:],
            "refusals": board["refusals"][-6:]}


def _board_caller(binding, identity):
    """Resolve a launch-bound board caller from durable service records, without changing its file grants.

    The MCP server supplies service/project/session from its launcher, never tool arguments. Only this board
    operation uses the service store: a worker cannot use this binding to control another chat or project.
    """
    if not re.fullmatch(r"[0-9a-f]{8,64}", str(identity)):
        raise ValueError("Unknown work id")
    native_worker = len(binding) == 5 and binding[3] == "native-worker"
    if len(binding) != (5 if native_worker else 3):
        raise PermissionError("Invalid board caller binding")
    state, project, scope = binding[:3]
    if native_worker and not scope.startswith("codex-run:"):
        raise PermissionError("Native board caller requires an exact run")
    state, project = Path(state), Path(project)
    if not state.is_absolute() or not project.is_absolute() or not scope:
        raise PermissionError("The board needs its launch-bound service, project and session")
    state, project = state.resolve(), project.resolve()
    from .connected_sessions.registry import chat_of_turn
    try:
        path = state / ".agent_control" / "ui_commands.sqlite3"
        with sqlite3.connect(database_address(path), uri=True) as db:
            saved = db.execute("SELECT value FROM state WHERE key=?", ("chat-work:" + identity,)).fetchone()
        row = json.loads(saved[0]) if saved else None
        if not isinstance(row, dict) or row.get("id") != identity:
            raise PermissionError("This service has no such plan")
        path = state / ".agent_control" / "connected_chats.sqlite3"
        with sqlite3.connect(database_address(path), uri=True) as db:
            if native_worker:
                saved = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (scope[len("codex-run:"):],)).fetchone()
            else:
                chat = chat_of_turn(db, scope) if scope.startswith("codex-run:") else scope
                saved = db.execute("SELECT data FROM connected_session_runs WHERE session_key=? ORDER BY rowid DESC LIMIT 1", (chat,)).fetchone()
        run = json.loads(saved[0]) if saved else None
        if not isinstance(run, dict) or not run.get("sessionId"):
            raise PermissionError("The board caller has no saved connected run")
        session = run["sessionId"]
        if not scope.startswith("codex-run:") and session != scope:
            raise PermissionError("The saved run belongs to another session")
        if session == row.get("mainChatId") and not native_worker:
            worker, folder = "you", row.get("cwd")
        else:
            if native_worker:
                matches = [item for item in row.get("workers", []) if item.get("id") == binding[4]]
                member = matches[0] if len(matches) == 1 else None
            else:
                member = next((item for item in row.get("workers", []) if item.get("sessionId") == session), None)
            if member is None:
                raise PermissionError("This session is not a worker of that plan")
            worker = str(member["id"])
            folder = ((member.get("recoveryDispatch") or {}).get("cwd") if native_worker else None)
            if not folder:
                folder = (str(Path(member['folder']) / ((row.get('team') or {}).get('prefix') or ''))
                          if member.get('folder') else row.get('cwd'))
        if not folder or Path(folder).resolve() != project:
            raise PermissionError("The board caller is outside its saved project folder")
        if run.get("workspaceRoot") and Path(run["workspaceRoot"]).resolve() != project:
            raise PermissionError("The saved run belongs to another project folder")
        row = {**row, "stateRoot": str(state)}
        if not board_path(row).resolve().is_relative_to(state):
            raise PermissionError("The plan board leaves its service state folder")
        return row, worker
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError) as error:
        raise PermissionError("The board caller could not be verified from this service's saved run") from error


def call(work, args) -> dict:
    """agents.work_board: post, read or claim on this plan's board."""
    action = args.get("action", "read")
    if BOARD_CALLER.get() is not None:
        row, worker = _board_caller(BOARD_CALLER.get(), args["workId"])
        if args.get("workerId") is not None and str(args["workerId"]) != worker:
            raise PermissionError("A board caller may act only as its own worker")
    else:
        row = work.load(args["workId"])
        worker = str(args.get("workerId") or "you")
        from .chat_work import CALLER_CHAT
        if CALLER_CHAT.get():  # the mod supplies a Claude bare identity; MCP uses the generic binding above
            from .connected_sessions.claude_items import session_identity
            me = session_identity(CALLER_CHAT.get())
            if me == row.get("mainChatId"):
                worker = "you"
            else:
                member = next((w for w in row["workers"] if w.get("sessionId") == me), None)
                if member is None:
                    raise PermissionError("This session is not a worker of that plan")
                worker = str(member["id"])
            if args.get("workerId") is not None and str(args["workerId"]) != worker:
                raise PermissionError("A board caller may act only as its own worker")
    path = board_path(row)
    if worker != "you" and worker not in {w["id"] for w in row["workers"]}:
        raise ValueError("Choose a worker of this plan (workerId), or leave it out to post as the owner.")
    if action == "post":
        posted = guard.post(path, worker, args.get("kind", "note"), args.get("text", ""), args.get("files"))
        return {"ok": True, "post": posted, "board": view(row)}
    if action == "claim":
        if worker == "you":
            raise ValueError("Only a worker claims files.")
        result = guard.claim(path, worker, list(args.get("files") or []))
        return {"ok": result["ok"], **result,
                "message": "Claimed." if result["ok"] else "Refused: " + "; ".join(r["path"] + " (" + r["reason"] + ")" for r in result["refused"])}
    handins = row.get('handins', {})
    if worker != 'you':
        handins = {worker: handins[worker]} if worker in handins else {}
    return {"ok": True, 'handins': handins, **guard.read_posts(path, worker, args.get("since"))}


def brief(row, worker) -> str:
    """What every worker is told about its folder and the board."""
    lines = ["Plan board: work id " + row["id"] + ", you are worker " + worker["id"] + ". Before you start and before you finish, "
             "read the board with agents.work_board {workId, workerId, action:\"read\"}; post a finding or decision others "
             "need with action \"post\" (kind finding|decision|question). Files you edit are claimed for you; an edit to a "
             "file another worker owns is refused: post on the board instead of working around it."]
    if row.get("team"):
        lines.append("You work in your own copy of the project (" + str(worker.get("folder") or "") + "). Leave your changes "
                     "uncommitted; Neyvia's merge desk brings every worker's copy together and checks it.")
    lines.append("Never stop processes by name (taskkill /IM, Stop-Process -Name or piped, pkill, killall); stop only a "
                 "process you started, by its id.")
    return "\n" + "\n".join(lines)


# ------------------------------------------------------------------ lessons from earlier plans

_WEIGHT = {"user-kept": 3.0, "completed": 1.0, "survived": 1.0, "rejected": -2.0, "reverted": -3.0, "failed": -1.0}


def _words(text) -> set:
    from .memory_recall import words
    return {w for w in words(text) if len(w) > 2}


def precedents(cwd, goal, *, limit=3) -> list[dict]:
    """Earlier plans in this project like this goal, finished-and-kept first; advisory, from normal use only."""
    if not on("NEYVIA_CHAT_WORK_LEARN"):
        return []
    from .learning_results import advisory, read
    terms = _words(goal)
    if not terms:
        return []
    ranked = []
    for row in advisory(read, cwd, loop="main-chat", limit=100, default=[]):
        overlap = len(terms & _words(row["question"])) / max(1, len(terms))
        if overlap < 0.34 or not row["outcomes"]:
            continue
        kinds = [o["kind"] for o in row["outcomes"]]
        weight = max([_WEIGHT.get(k, 0.0) for k in kinds] or [0.0])
        if "rejected" in kinds or "reverted" in kinds:
            weight = min(weight, -2.0)
        ranked.append((weight + overlap, row, kinds))
    ranked.sort(key=lambda r: (r[0], r[1]["observed_at"]), reverse=True)
    from .chat_reading import from_readable_chats  # a plan's goal is in the words of the chat that made it
    ranked = from_readable_chats(ranked, lambda r: {"sessionId": (r[1]["source"] or {}).get("mainChatId")}, limit)
    return [_lesson(row, kinds) for _, row, kinds in ranked]


def _lesson(row, kinds) -> dict:
    kept = next((o["evidence"] for o in reversed(row["outcomes"]) if o["kind"] in {"user-kept", "rejected"}), None) or {}
    shape = kept.get("shape") or []
    added = [o["evidence"] for o in row["outcomes"] if o["kind"] == "superseded" and (o["evidence"] or {}).get("type") == "scope-change"]
    verdict = "kept" if "user-kept" in kinds else "rejected" if "rejected" in kinds else "finished" if "completed" in kinds else "unfinished"
    parts = [verdict.capitalize() + ": " + (str(len(shape)) + " workers (" + ", ".join(s["title"] for s in shape[:4]) + ")" if shape else "a plan")]
    for change in added:
        if change.get("added"):
            parts.append("worker \"" + change["title"] + "\" needed " + ", ".join(change["added"]) + " mid-run")
    for conflict in kept.get("conflicts") or []:
        parts.append(("easy conflict in " if conflict.get("resolved") else "conflict in ") + conflict["file"])
    went = {}  # per worker id: how it ended (completed, failed, blocked...) with its model, time and tokens
    for o in row["outcomes"]:
        evidence = o["evidence"] or {}
        if o["kind"] in {"completed", "failed", "blocked"} and evidence.get("workerId"):
            went[str(evidence["workerId"])] = {"kind": o["kind"], "model": evidence.get("model"), "seconds": evidence.get("seconds"),
                                               "tokens": evidence.get("tokens"), "state": evidence.get("state"),
                                               "role": evidence.get("role"), "task": evidence.get("task")}
    return {"decisionId": row["id"], "asOf": row["observed_at"], "goal": str(row["question"])[:200], "verdict": verdict,
            "shape": shape, "scopeAdds": [c for c in added if c.get("added")], "went": went, "line": "; ".join(parts)[:300]}


def apply(goal, workers: list[dict], cwd) -> dict | None:
    """Shape a new plan by the best earlier one: a file a matching worker needed mid-run is owned from the start.

    Only grows the write scope of the most similar non-read-only worker of the same role, and only when no other
    worker of the new plan owns that file; ownership validation still runs afterwards on the result.
    """
    from .orchestration_planner import contract
    lessons = precedents(cwd, goal)
    best = next((l for l in lessons if l["verdict"] in {"kept", "finished"}), None)
    if not best:
        # An unfinished or rejected plan teaches no file split, but how its workers went still sets their models.
        stepped = model_steps(lessons, workers, cwd)
        if stepped:
            return {"lessons": lessons, "applied": [], "models": stepped, "line": " ".join(s["line"] for s in stepped), "from": stepped[0]["from"]}
        return {"lessons": lessons, "applied": [], "line": ""} if lessons else None
    applied = []
    wants = [dict(c, why="it was added mid-run last time") for c in best["scopeAdds"]]
    if best["verdict"] == "kept":
        # A kept plan's final file split carries forward too: a file learned at plan time is not a mid-run addition,
        # so the next similar plan lost it (2 Nov: index.html, learned for the second plan, gone in the third).
        wants += [{"title": s["title"], "role": s.get("role"), "added": s["files"], "why": "as in your kept plan"}
                  for s in best["shape"] if not s.get("readOnly") and s.get("files") and "." not in s["files"]]
    for change in wants:
        title_words = _words(change["title"])
        candidates = []
        for w in workers:
            c = contract(w, cwd)
            if c["readOnly"] or w.get("role") != change.get("role", w.get("role")):
                continue
            score = len(title_words & _words(c["title"])) / max(1, len(title_words))
            candidates.append((score, w, c))
        candidates.sort(key=lambda r: r[0], reverse=True)
        if not candidates or candidates[0][0] < 0.5:
            continue
        _, target, c = candidates[0]
        owned_elsewhere = {f.casefold() for w in workers if w is not target for f in contract(w, cwd)["files"]}
        missing = [f for f in dict.fromkeys(change["added"]) if f.casefold() not in {x.casefold() for x in c["files"]} and f.casefold() not in owned_elsewhere]
        if not missing:
            continue
        target["task"] = re.sub(r"^([ \t]*Files:[ \t]*)(.+)$", lambda m: m[1] + m[2].rstrip() + ", " + ", ".join(missing),
                                target["task"], count=1, flags=re.M | re.I)
        applied.append({"worker": c["title"], "files": missing, "why": change["why"]})
    stepped = model_steps(lessons, workers, cwd)
    line = ""
    if applied:
        line = ("Learned from your " + best["verdict"] + " plan of " + best["asOf"][:10] + ": " +
                "; ".join("\"" + a["worker"] + "\" owns " + ", ".join(a["files"]) + " from the start (" + a["why"] + ")" for a in applied) + ".")
    elif not stepped:
        line = "Earlier similar plan (" + best["verdict"] + "): " + best["line"]
    if stepped:
        line = (line + " " if line else "") + " ".join(s["line"] for s in stepped)
    return {"lessons": lessons, "applied": applied, "models": stepped, "line": line, "from": best["decisionId"]}


# Models a worker can step between, cheapest first, per kind (native routes end with the Codex model name).
LADDERS = {"claude-code": ("haiku", "sonnet", "opus"), "codex": ("gpt-6-luna", "gpt-6.1-sol", "gpt-6-astra")}
QUICK_SECONDS, SMALL_TOKENS = 8 * 60, 200_000


def _rung(kind, model):
    ladder = LADDERS.get("codex" if kind == "native" else kind)
    if not ladder or not model:
        return None, None
    name = str(model).rsplit("|", 1)[-1]
    return (ladder, ladder.index(name)) if name in ladder else (ladder, None)


def _with_rung(model, name):
    model = str(model)
    return model.rsplit("|", 1)[0] + "|" + name if "|" in model else name


def model_steps(lessons, workers, cwd) -> list[dict]:
    """Change a worker's model by how its counterpart did in the most similar earlier plan (idea 10), from normal use only:
    a worker that failed, stalled or needed you steps up one model; one that finished quickly and cheaply on the top model
    in a plan you kept steps down one. Only the most similar same-role worker is changed, at most one rung, and the card
    says why. NEYVIA_CHAT_WORK_LEARN_MODELS=0 keeps the routed models."""
    if not on("NEYVIA_CHAT_WORK_LEARN_MODELS"):
        return []
    from .orchestration_planner import contract
    out, changed = [], set()
    for lesson in lessons:
        shapes = {str(s["id"]): s for s in lesson.get("shape") or [] if s.get("id") is not None}  # older plans saved no ids
        for worker_id, went in (lesson.get("went") or {}).items():
            before = shapes.get(worker_id) or {}
            title = before.get("title") or next(iter((went.get("task") or "").splitlines()), "")
            role = before.get("role") or went.get("role")
            model = went.get("model") or before.get("model")
            if not title or not role or not model:
                continue
            words = _words(title)
            best, score = None, 0.0
            for w in workers:
                if w.get("id") in changed or w.get("role") != role:
                    continue
                overlap = len(words & _words(contract(w, cwd)["title"])) / max(1, len(words))
                if overlap > score:
                    best, score = w, overlap
            if not best or score < 0.5 or str(best.get("model")).rsplit("|", 1)[-1] != str(model).rsplit("|", 1)[-1]:
                continue  # only when the new worker would run on the same model the earlier one did
            ladder, index = _rung(best.get("kind") or "native", best.get("model"))
            if index is None:
                continue
            short = str(model).rsplit("|", 1)[-1]
            minutes = round((went.get("seconds") or 0) / 60, 1)
            if went["kind"] in {"failed", "blocked"} and index + 1 < len(ladder):
                new = ladder[index + 1]
                state = {"needs_attention": "needed you", "failed": "failed", "interrupted": "stalled", "cancelled": "was stopped",
                         "waiting_approval": "waited for an approval", "waiting_input": "waited for an answer",
                         "resume_pending": "stalled"}.get(went.get("state") or went["kind"], "did not finish")
                why = f"on {short} it {state} last time"
            elif (went["kind"] == "completed" and lesson["verdict"] == "kept" and index == len(ladder) - 1 and index > 0
                  and isinstance(went.get("seconds"), (int, float)) and went["seconds"] <= QUICK_SECONDS
                  and isinstance(went.get("tokens"), int) and went["tokens"] <= SMALL_TOKENS):
                new = ladder[index - 1]
                why = f"on {short} it finished in {minutes} min with {went['tokens'] // 1000}k tokens and you kept the result"
            else:
                continue
            best["model"] = _with_rung(best["model"], new)
            changed.add(best.get("id"))
            out.append({"worker": contract(best, cwd)["title"], "from": lesson["decisionId"], "was": short, "now": new,
                        "line": f"Learned from your {lesson['verdict']} plan of {lesson['asOf'][:10]}: \"{contract(best, cwd)['title']}\" "
                                f"runs on {new}, not {short} ({why})."})
    return out


def shape(row) -> list[dict]:
    from .orchestration_planner import contract
    out = []
    for w in row["workers"]:
        c = contract(w, row["cwd"])
        out.append({"id": w["id"], "title": c["title"], "role": w["role"], "kind": w.get("kind", "native"),
                    "files": c["files"], "readOnly": c["readOnly"], "status": w["status"],
                    "model": w.get("model"), "seconds": w.get("seconds"), "tokens": w.get("tokens")})
    return out


# ------------------------------------------------------------------ the parent's planning note (Claude Code, Codex)

def substantial(text: str) -> bool:
    """Cheap local gate, no model: two or more deliverables in a request of some length."""
    from .neyvia_intent_plan import needs_checklist
    text = text if isinstance(text, str) else ""
    if WORKER_MARK in text or HANDED_IN in text or PLAN_HANDED_IN in text or len(text.split()) < 10:
        return False
    return needs_checklist(text) or len({m.lower() for m in _VERBS.findall(text)}) >= 2


def planner_note(text: str, cwd: str | None, *, parent: str | None = None) -> str:
    """The planning policy for a top-level chat's substantial request; empty for workers and small requests."""
    if parent or not on("NEYVIA_CHAT_WORK_AUTO") or not substantial(text):
        return ""
    from .orchestration_planner import PLANNER_CORE
    note = ("Neyvia orchestration: if this request has two or more substantial independent parts (for example two audits, "
            "or an audit and its fixes), propose a plan in this chat BEFORE doing the work yourself. Unless the person "
            "asked you to work alone. Call the CL procedure main-chat-work.plan with mainChatId=\"this\" (Neyvia fills in "
            "this chat) and a fresh requestId, through neyvia cl:\n"
            "G: agents.work_state(mainChatId=\"this\", requestId=\"<id>\")[\"status\"] != \"not_started\"\n"
            "run main-chat-work.plan(mainChatId=\"this\", requestId=\"<id>\", goal=\"...\", idea=\"...\", workers=[...])\n"
            "(no done line: the run line already checks G)\n" + PLANNER_CORE + '\n' + INTEGRATOR_GUIDANCE)
    lessons = precedents(cwd, text) if cwd else []
    if lessons:
        note += "\nEarlier plans in this project (kept ones first; repeat what worked, avoid what was rejected):\n" + \
                "\n".join("- " + l["line"] for l in lessons)
    return note


# ------------------------------------------------------------------ accountable hand-ins

HANDIN_SAYS = {'done': 'what is done', 'proof': 'how it was checked', 'not done': 'what is not done yet', 'risks': 'what could go wrong'}


def handin_assessment(row, worker, page):
    """Review completeness and the assigned scope; never infer acceptance from exit zero."""
    import hashlib
    from .orchestration_planner import contract
    from .neyvia_conductor import rerun_check
    messages = [item for item in page.get('items') or [] if item.get('kind') == 'assistant'
                and (item.get('data') or {}).get('text') and not item['data'].get('intentReport')]  # Neyvia's own card is no hand-in
    finals = [item for item in messages if (item.get('data') or {}).get('phase') in {'final', 'final_answer'}]
    text = str(((finals or messages or [{}])[-1].get('data') or {}).get('text') or '')
    assigned = contract(worker, row['cwd'])
    sections = {}
    heading = None
    for line in text.splitlines():
        match = re.fullmatch(r'\s*(?:#{1,6}\s*)?(?:\*\*)?(Done|Proof|Not done|Risks)(?:\*\*)?\s*:?\s*', line, re.I)
        if match:
            heading = match[1].lower()
            sections.setdefault(heading, [])
        elif heading:
            sections[heading].append(line)
    sections = {name: '\n'.join(lines).strip() for name, lines in sections.items()}
    reasons = []
    absent = [name for name in HANDIN_SAYS if not sections.get(name)]
    if absent:
        said = [HANDIN_SAYS[name] for name in absent]
        reasons.append('Its answer does not say ' + ' or '.join([', '.join(said[:-1]), said[-1]] if said[1:] else said)
                       + ' (under ' + ', '.join(name.capitalize() for name in absent) + ')')
    if sections.get('not done', '').casefold().rstrip('.') not in {'none', 'nothing', 'n/a'}:
        reasons.append('The worker reports unfinished work')
    if sections.get('proof', '').casefold().rstrip('.') in {'none', 'nothing', 'n/a'}:
        reasons.append('No evidence was supplied')
    check = assigned['check']
    if not check:
        reasons.append('The assignment has no Done when acceptance check')
    execution = Path(worker.get('folder') or row['cwd'])
    if worker.get('folder') and row.get('team'):
        execution /= row['team'].get('prefix') or ''
    observed = rerun_check(execution, check) if check else None
    if observed is not None and not observed['holds']:
        reasons.append('Acceptance check failed: ' + observed['observed'])
    changed = None
    if worker.get('folder') and row.get('team'):
        result = _git(worker['folder'], 'status', '--porcelain=v1', '-z', '--untracked-files=all')
        entries = result.stdout.split('\0')
        changed, index = [], 0
        while index < len(entries):
            entry = entries[index]
            index += 1
            if not entry:
                continue
            paths = [entry[3:]]
            if entry[0] in 'RC' or entry[1] in 'RC':
                if index < len(entries):
                    paths.append(entries[index])
                    index += 1
            changed.extend(paths)
        if row['team'].get('commit'):
            changed.extend(name for name in _git(worker['folder'], 'diff', '--name-only', '-z',
                                                row['team']['commit'], 'HEAD', '--').stdout.split('\0') if name)
        changed = list(dict.fromkeys(changed))
        # Host-created guard and runtime state are not worker deliverables.
        changed = [name for name in changed if name != '.claude/settings.local.json'
                   and not name.startswith('.agent_control/')]
        prefix = (row['team'].get('prefix') or '').strip('/')
        allowed = [prefix if p == '.' and prefix else ((prefix + '/') if prefix else '') + p for p in assigned['files']]
        outside = [name for name in changed if assigned['readOnly'] or not any(
            path == '.' or name == path or name.startswith(path.rstrip('/') + '/') for path in allowed)]
        if outside:
            reasons.append('Changes outside assigned scope: ' + ', '.join(outside[:20]))
    payload = json.dumps({'task': worker['task'], 'decisionId': row.get('decisionId'), 'contract': assigned}, sort_keys=True)
    return {'schema': 'neyvia.worker-handin.v1', 'workerId': worker['id'],
            'integrator': row['mainChatId'], 'decisionId': row.get('decisionId'),
            'runId': worker.get('effectiveRunId') or worker.get('runId'), 'sessionId': worker.get('sessionId'),
            'scopeDigest': hashlib.sha256(payload.encode()).hexdigest(), 'assignment': assigned,
            'handinDigest': hashlib.sha256(text.encode()).hexdigest(), 'sections': sections,
            'changedFiles': changed, 'acceptanceObservation': observed,
            'status': 'rejected' if reasons else 'needs_review', 'reasons': reasons,
            'at': time.time()}


def reconcile_handins(work, identity):
    """Harvest outside the plan fence; commit only against the same saved assignment/run."""
    from .chat_work_recovery import plan_control_fence
    row = work.load(identity)
    broker = work.service.broker()
    harvested = []
    for worker in row.get('workers', []):
        run_id = worker.get('effectiveRunId') or worker.get('runId')
        if not run_id or not worker.get('sessionId') or worker.get('status') != 'completed':
            continue
        previous = (row.get('handins') or {}).get(worker['id'])
        if previous and previous.get('runId') == run_id and previous.get('task') == worker['task']:
            continue
        run = broker.get_run(run_id)
        if run.get('state') != 'completed' or run.get('sessionId') != worker['sessionId']:
            continue
        page = broker.read(worker['sessionId'], limit=200)
        if (page.get('run') or {}).get('runId') != run_id:
            continue  # A later unrelated turn is not this worker's hand-in.
        assessment = handin_assessment(row, worker, page)
        assessment['task'] = worker['task']
        harvested.append(assessment)
    if not harvested:
        return
    committed = []
    with plan_control_fence(work.bus.root, identity), work.lock:
        current = work.load(identity)
        for assessment in harvested:
            worker = next(w for w in current['workers'] if w['id'] == assessment['workerId'])
            if ((worker.get('effectiveRunId') or worker.get('runId')) != assessment['runId']
                    or worker['task'] != assessment['task'] or worker['status'] != 'completed'):
                continue
            previous = current.setdefault('handins', {}).get(worker['id'])
            if previous and previous.get('runId') == assessment['runId'] and previous.get('task') == assessment['task']:
                continue  # A concurrent harvest or lead verdict already owns this hand-in.
            if previous:
                current.setdefault('handinHistory', []).append(previous)
            current['handins'][worker['id']] = assessment
            worker['integration'] = {k: assessment[k] for k in ('runId', 'scopeDigest', 'status', 'reasons')}
            committed.append(assessment)
        work.save(current)
    # Provider calls must not run under the plan fence or shared work lock.
    for assessment in committed:
        if assessment['status'] == 'rejected' and current.get('integrationVersion') == 1 and current.get('status') == 'running':
            send_rejection(work, identity, assessment['workerId'])


def send_rejection(work, identity, worker_id):
    """Send one read-only feedback turn; uncertain delivery is retained, never replayed."""
    from .agents_message import deliver_chat
    from .connected_sessions.authors import Sender
    from .neyvia_workspace_tools import harness_mode
    from .chat_work_recovery import plan_control_fence
    row = work.load(identity)
    entry = row['handins'][worker_id]
    worker = next(w for w in row['workers'] if w['id'] == worker_id)
    text = ('Hand-in rejected by the main chat for worker ' + worker_id + ': ' + '; '.join(entry['reasons']) +
            '. This is feedback only. Do not edit or restart work; wait for a new scoped assignment.')[:2000]
    request = 'handin-rejection-' + entry['runId'] + '-' + entry['scopeDigest'][:16]
    try:
        if row['status'] in {'paused', 'stopping', 'stopped'} or worker.get('adopted'):
            raise PermissionError('Feedback is withheld for a paused, stopped or observational worker')
        result = deliver_chat(work.service, worker['sessionId'], text,
            sender=Sender('agent', row['mainChatId'], 'plan-integrator:' + identity), request_id=request,
            options={'permissionMode': harness_mode(worker['app'], 'read-only'), 'model': worker.get('model'),
                     'effort': None if worker['app'] == 'claude-code' else 'medium',
                     'toolScope': {'name': 'read-only', 'tools': [], 'quiet': True}})
    except Exception as exc:
        result = {'ok': False, 'status': 'failed', 'error': str(exc)[:400], 'requestId': request}
    with plan_control_fence(work.bus.root, identity), work.lock:
        current = work.load(identity)
        saved = current.get('handins', {}).get(worker_id)
        if saved and saved['runId'] == entry['runId'] and saved['scopeDigest'] == entry['scopeDigest']:
            saved['feedback'] = {k: result.get(k) for k in ('ok', 'status', 'requestId', 'runId', 'error', 'receipt')}
            work.save(current)


SETTLED = {'pending', 'completed', 'failed', 'cancelled', 'interrupted', 'needs_attention'}
ASK_TRIES = 3


def ask_for_review(work, identity):
    """The main chat's own turn is often over when its helpers hand in, and in a chat where the person ran a kept recipe
    its agent does not even know of them. So it is asked to read them, once for each hand-in, as soon as no helper works any
    more. A chat that is at work may be reading them right now: it is asked only if its turn ends without a verdict.

    The message goes the ordinary way between chats: with the chat's own model and access, as the next turn of a chat that
    is busy, and never into one that the person stopped. There it waits until they have written to the chat again."""
    from .agents_message import deliver_chat
    from .chat_work_recovery import plan_control_fence
    from .connected_sessions.authors import Sender
    from .learning_results import key
    row = work.load(identity)
    if not (row.get('recipe') or row.get('asksMain')) or row['status'] not in {'running', 'needs_attention'} or any(w['status'] not in SETTLED for w in row['workers']):
        return
    waiting = [(worker, entry) for worker in row['workers'] if (entry := (row.get('handins') or {}).get(worker['id']))
               and not entry.get('review') and not _asked(work, entry) and entry['status'] in {'needs_review', 'rejected'}
               and entry['runId'] == (worker.get('effectiveRunId') or worker.get('runId'))]
    if not waiting:
        if row.get('reviewHeld'):  # read in the meantime, or the person has them
            with plan_control_fence(work.bus.root, identity), work.lock:
                current = work.load(identity)
                _hold(current, None)
                work.save(current)
        return
    batch, before = key([identity, *(entry['runId'] for _, entry in waiting)])[:24], row.get('reviewAsk') or {}
    tries = before.get('tries', 0) if before.get('batch') == batch else 0
    if tries >= ASK_TRIES or not row.get('recipe') and work.service.broker().at_work(row['mainChatId']):
        return
    request, held = f'handed-in-{batch}-{tries}', None
    try:
        answer = deliver_chat(work.service, row['mainChatId'], review_request(row, waiting), request_id=request,
                              sender=Sender('agent', waiting[-1][1]['sessionId'], 'chat-work'))
    except PermissionError:
        answer, held = None, ('The helpers have handed in. Nobody has read their work yet, because this chat was stopped or waits for '
                              'you. Write to it, and it reads their work next.')
    except Exception as exc:  # noqa: BLE001 - the hand-ins are saved; the next look asks again
        answer = {'status': 'failed', 'error': str(exc)}
    asked = answer is not None and answer['status'] != 'failed'
    if answer is not None and not asked:
        held = ('The helpers have handed in, but this chat could not be asked to read their work: ' + str(answer.get('error') or 'no reason given')[:300])
    with plan_control_fence(work.bus.root, identity), work.lock:
        current = work.load(identity)
        if asked:
            for worker, entry in waiting:
                saved = (current.get('handins') or {}).get(worker['id'])
                if saved and saved['runId'] == entry['runId']:
                    saved['asked'] = [request, waiting[-1][1]['sessionId']]
        ask = {'batch': batch, 'tries': tries if answer is None else tries + 1}
        if (current.get('reviewAsk'), current.get('reviewHeld'), asked) == (ask, held, False):
            return  # the same hold as at the last look
        current['reviewAsk'] = ask
        _hold(current, held)
        work.save(current)


def _hold(row, held):
    """Say on the card why the chat was not asked, or, without a reason, what the card said before."""
    before = row.get('reviewHeld')
    if held and not before:
        row['messageBeforeHold'] = row['message']
    said = row.pop('messageBeforeHold', None) if not held else None
    if held or row['message'] == before:
        row['message'] = held or said or 'The helpers have handed in.'
    row['reviewHeld'] = held


def _asked(work, entry):
    """Whether the chat was asked about this hand-in. A message that was dropped before it went in (Stop) asked nothing."""
    if not entry.get('asked'):
        return False
    from .agents_message import delivery_record
    from .connected_sessions.authors import Sender
    request, by = entry['asked']
    return (delivery_record(work.bus.root, request, sender=Sender('agent', by, 'chat-work')) or {}).get('status') != 'failed'


def review_request(row, waiting):
    """What the chat's agent is asked: the exact hand-ins, and how to answer each."""
    from .orchestration_planner import contract
    lines = []
    for worker, entry in waiting:
        title = contract(worker, row['cwd'])['title']
        changed = ', '.join((entry.get('changedFiles') or [])[:20]) or 'none'
        where = f" Folder: {worker['folder']}." if worker.get('folder') else ''
        lines.append(f"- Helper {worker['id']}, {title}. Changed files: {changed}.{where} " + (
            f"Its report waits for your verdict: workerId={json.dumps(worker['id'])}, expectedRunId={json.dumps(entry['runId'])}, "
            f"scopeDigest={json.dumps(entry['scopeDigest'])}." if entry['status'] == 'needs_review' else
            'Its report was sent back by itself: ' + '; '.join(entry.get('reasons') or ['it is not complete']) +
            '. Say what is missing; the person can write to this helper on the card.'))
    return ((HANDED_IN + ' You lead them now, like helpers you asked for yourself.\n\n' if row.get('recipe') else PLAN_HANDED_IN + '\n\n') +
            f"Goal: {row['goal']}\nworkId: {row['id']}\n" + '\n'.join(lines) + '\n\n'
            'For every report that waits: read it with neyvia.agents.work_state(workId), look at the changed files in that folder and at '
            'the proof, then give your verdict with neyvia.agents.message(action="review", workId, workerId, expectedRunId, scopeDigest, '
            'decision="accept" or "reject", text="what you saw, or what is missing"). Once every report is accepted, Neyvia merges the '
            'work into one change and the person accepts it on the card in this chat. Do not accept that change yourself, do not do '
            'the helpers\' work again and do not start others. End with a short answer: what was done and what is still open.')


def review_handin(work, args):
    """Only the main chat reviews a particular run and scope; the ledger survives handoffs."""
    from .connected_sessions.authors import current_sender
    from .chat_work_recovery import plan_control_fence
    from . import chat_work_desk as desk
    identity, worker_id = args['workId'], str(args.get('workerId') or '')
    with plan_control_fence(work.bus.root, identity), work.lock:
        row = work.load(identity)
        principal = current_sender()
        from .agent_message_authority import sender_session
        if principal.author != 'person' and sender_session(work.service.broker(), principal) != row['mainChatId']:
            raise PermissionError('Only the assigned main chat can review worker hand-ins')
        entry = row.get('handins', {}).get(worker_id)
        if not entry or args.get('expectedRunId') != entry['runId'] or args.get('scopeDigest') != entry['scopeDigest']:
            raise ValueError('Read the current hand-in and supply its exact runId and scopeDigest')
        decision, reason = args.get('decision'), str(args.get('text') or '').strip()
        if decision not in {'accept', 'reject'} or not reason:
            raise ValueError('Review needs accept or reject and the evidence/reason in text')
        worker = next(w for w in row['workers'] if w['id'] == worker_id)
        if (entry.get('task') != worker['task'] or entry['runId'] != (worker.get('effectiveRunId') or worker.get('runId'))
                or worker.get('status') != 'completed' or entry.get('decisionId') != row.get('decisionId')):
            raise ValueError('This assignment or worker run changed; inspect the new hand-in')
        if decision == 'accept':
            rendered = '\n\n'.join(name.title() + '\n' + content for name, content in entry['sections'].items())
            fresh = handin_assessment(row, worker, {'items': [{'kind': 'assistant', 'data': {'text': rendered}}]})
            if fresh['reasons'] or fresh['scopeDigest'] != entry['scopeDigest']:
                raise ValueError('Incomplete or out-of-scope hand-in cannot be accepted: ' + '; '.join(fresh['reasons']))
        row.setdefault('handinHistory', []).append(json.loads(json.dumps(entry)))
        entry.update(status='accepted' if decision == 'accept' else 'rejected',
                     review={'by': principal.identity, 'author': principal.author, 'reason': reason, 'at': time.time()})
        if decision == 'reject':
            entry['reasons'] = [reason]
            if row['status'] == 'completed':
                row.update(status='running', message='A hand-in was rejected: ' + reason)
            desk.set_aside(row)
        worker = next(w for w in row['workers'] if w['id'] == worker_id)
        worker['integration'] = {k: entry[k] for k in ('runId', 'scopeDigest', 'status', 'reasons')}
        if row['status'] in {'running', 'completed'} and all_accepted(row):
            row.update(status='completed', message='The main chat accepted every current worker hand-in.')
            if desk.wanted(row) and not row.get('desk'):
                desk.start(work, row)  # nothing follows a completed plan any more, so its one change is prepared from here
        work.save(row)
    if decision == 'reject':
        send_rejection(work, identity, worker_id)
    handin = work.load(identity)['handins'][worker_id]
    return {'ok': True, 'to': handin['sessionId'], 'handin': handin}  # agents.message always answers whose chat it was about


@contextmanager
def legacy_board_context(workspace, broker, work_id, current, binding):
    """Bind a published legacy Native worker under the canonical save lock.

    An unpublished launch refuses until its exact mapping is saved. No session
    or run ID from tool arguments can stand in for the host credential.
    """
    from .chat_work_transition import store_lock
    with store_lock(workspace.bus):
        _, checked = binding()
        if (checked['runId'], checked['grantDigest']) != (current['runId'], current['grantDigest']):
            raise PermissionError('Agent binding changed')
        row = workspace.bus.get('chat-work:' + str(work_id))
        if row and current['sessionId'] == row.get('mainChatId'):
            yield  # The main chat retains ChatWork.load's original memory/scope checks.
            return
        if not row or row.get('recoveryPolicy') or not row.get('decisionId') or row.get('status') != 'running':
            raise PermissionError('The plan is not approved and running')
        workers = [worker for worker in row.get('workers', []) if worker.get('sessionId') == current['sessionId']
                   and worker.get('runId') == current['runId']]
        run = broker.store.run_binding(current['runId']) or {}
        if (len(workers) != 1 or workers[0].get('stopRequested') or workers[0].get('adopted')
                or workers[0].get('status') not in {'dispatched', 'queued', 'running'}
                or run.get('parentSessionId') != row['mainChatId'] or current['sessionId'] == row['mainChatId']):
            raise PermissionError('The exact worker launch mapping is not yet published or has stopped')
        token = BOARD_CALLER.set((str(workspace.bus.root.resolve()), current['project'],
                                  'codex-run:' + current['runId'], 'native-worker', workers[0]['id']))
        try:
            yield
        finally:
            BOARD_CALLER.reset(token)


def accepted(row, worker):
    entry = row.get('handins', {}).get(worker['id'], {})
    return bool(entry.get('status') == 'accepted' and entry.get('task') == worker['task']
                and entry.get('decisionId') == row.get('decisionId')
                and entry.get('runId') == (worker.get('effectiveRunId') or worker.get('runId'))
                and worker.get('status') == 'completed')


def all_accepted(row):
    return bool(row.get('workers')) and all(accepted(row, worker) for worker in row['workers'])


def ready(row, worker):
    from .orchestration_planner import ready as execution_ready, contract
    members = {member['id']: member for member in row['workers']}
    return execution_ready(row, worker) and all(accepted(row, members[need]) for need in contract(worker, row['cwd'])['needs'])


def require_handins(row):
    if not all_accepted(row):
        raise ValueError('The main chat must accept every current worker hand-in before merging or accepting this plan')


def scope_snapshot(folder, before=None):
    """Private Git delivery-state snapshot; never saves file bodies or effects."""
    import hashlib
    base = repo_root(folder)
    if base is None:
        return {'available': False, 'reason': 'No Git baseline; independent scope review is required'}
    names = set()
    head = _git(base, 'rev-parse', '--verify', '-q', 'HEAD', check=False).stdout.strip()  # '' in a new project without a commit
    rows = _git(base, 'status', '--porcelain=v1', '-z', '--untracked-files=all').stdout.split('\0')
    index = 0
    while index < len(rows):
        row = rows[index]
        index += 1
        if not row:
            continue
        names.add(row[3:])
        if row[0] in 'RC' or row[1] in 'RC':
            if index < len(rows):
                names.add(rows[index])
                index += 1
    if before and before.get('available'):
        if before['repo'] != str(base):
            raise ValueError('The task Git scope changed')
        if head and head != before['commit']:  # after the very first commit, everything in it is new
            since = ['diff', '--name-only', '-z', before['commit'], 'HEAD', '--'] if before['commit'] else ['ls-tree', '-r', '-z', '--name-only', '--full-tree', 'HEAD']
            names.update(name for name in _git(base, *since).stdout.split('\0') if name)
    states = {}
    for name in names:
        if any(part == '.agent_control' for part in Path(name).parts) or name == '.claude/settings.local.json':
            continue
        path = base / name
        if path.is_symlink():
            states[name] = {'kind': 'symlink', 'target': os.readlink(path)}
        elif path.is_file():
            digest = hashlib.sha256()
            with path.open('rb') as stream:
                for block in iter(lambda: stream.read(128 * 1024), b''):
                    digest.update(block)
            states[name] = {'kind': 'file', 'sha256': digest.hexdigest()}
        elif path.exists():
            states[name] = {'kind': 'directory'}
        else:
            states[name] = {'kind': 'missing'}
    return {'available': True, 'repo': str(base), 'commit': head, 'files': states}


def scope_changes(folder, assignment, before, after):
    if not before.get('available') or not after.get('available'):
        return {'available': False, 'reason': 'The task has no comparable Git delivery baseline'}
    changed = sorted(name for name in set(before['files']) | set(after['files']) if before['files'].get(name) != after['files'].get(name))
    prefix = Path(folder).resolve().relative_to(Path(after['repo'])).as_posix()
    prefix = '' if prefix == '.' else prefix + '/'
    allowed = [prefix.rstrip('/') if path == '.' and prefix else prefix + path for path in assignment['files']]
    def owns(name):
        if os.name == 'nt':
            name = name.casefold()
        for path in allowed:
            path = path.casefold() if os.name == 'nt' else path
            if path == '.' or name == path or name.startswith(path.rstrip('/') + '/'):
                return True
        return False
    outside = [name for name in changed if assignment['readOnly'] or not owns(name)]
    return {'available': True, 'changedFiles': changed, 'outsideScope': outside}
