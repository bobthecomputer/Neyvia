"""Awareness: a shared work board (who works on which files), the impact map and the intent checklist.

The board is a small JSON file in the workspace state root so every process (the PC service, the desktop
bridge, an MCP server per agent) sees the same claims. Claims are exclusive: a conflicting writer is refused before editing.
Kernel leases distinguish live claims from claims left by a crashed process.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .state_recovery import read_saved
from .ui_command_bus import now, state_root

TEXT = {"type": "string"}
FILES = {"type": "array", "items": TEXT, "minItems": 1, "maxItems": 100}
from .neyvia_intent_plan import PLAN_FIELDS
DEFINITIONS = [
    ("work.claim", "Exclusively claim files before changing them. A live overlapping writer is refused before any write. "
                   " Re-claiming the same files as the same agent refreshes it.",
     {"files": FILES, "intent": TEXT, "agent": TEXT, "chat": TEXT, "app": TEXT}, ["files", "intent"]),
    ("work.release", "Release a claim when your change is committed or abandoned.", {"id": TEXT}, ["id"]),
    ("work.list", "Read the work board: active claims (agent, chat, files, intent, since). Pass files to see only the "
                  "claims that overlap them.", {"files": {"type": "array", "items": TEXT}, "agent": TEXT}, []),
    ("impact", "Given changed files (or none: the repository's uncommitted changes), list what they connect to: UI "
               "commands, backend handlers, desktop bridge, Tauri, tests and manuals, plus broken links.",
     {"paths": {"type": "array", "items": TEXT}, "gaps": {"type": "boolean"}}, []),
    ("intent.checklist", "Turn a long (often dictated) request into a checklist of asks. Returns a prompt and a JSON "
                         "schema for you to fill; no model is called.", {"text": TEXT}, ["text"]),
    ("plan.update", "Publish or update your model-authored intent checklist. Mark each step completed as soon as it is done (the person watches the ticks); keep one step in_progress. Use the same sessionId when known; an empty plan clears it. No hidden model call.", PLAN_FIELDS, ["plan"]),
]

AWARENESS_COMMANDS = frozenset({"work_board_list_command", "work_board_claim_command", "work_board_release_command", "impact_map_command"})
STALE_HOURS = 12
MAX_CLAIMS = 200
_lock = threading.Lock()


# ---------------------------------------------------------------- the board store

def board_path(root) -> Path:
    return state_root(Path(root)) / ".neyvia" / "work-board.json"


class _FileLock:
    """Stable OS lock; a slow live writer is never evicted by file age."""
    def __init__(self, path: Path):
        from .resource_admission import host_lock
        self.guard = host_lock(path.with_suffix(".guard"), timeout=5)

    def __enter__(self):
        return self.guard.__enter__()

    def __exit__(self, *exc):
        return self.guard.__exit__(*exc)


_claim_guards = {}


def _claim_guard_path(root, identity):
    return board_path(root).parent / "work-claims" / (identity + ".guard")


def _close_claim(root, identity):
    from .harness_jobs import _release_advisory_job_lock
    fd = _claim_guards.pop((str(board_path(root)), identity), None)
    if fd is not None:
        try:
            _release_advisory_job_lock(fd)
        finally:
            os.close(fd)


def _canonical(root, value):
    candidate = Path(str(value).replace("\\", "/").rstrip("/*"))
    if not candidate.is_absolute():
        candidate = Path(root) / candidate
    return str(candidate.resolve()).replace("\\", "/").casefold().rstrip("/")


def _conflicts(root, left, right):
    a, b = _canonical(root, left), _canonical(root, right)
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def _read(path: Path) -> dict:
    data = read_saved(path, path.parents[1], "The list of files that agents are working on could not be read, so it starts empty. "
                      "Agents that were already at work may now change the same file.",
                      whole=lambda data: all(isinstance(data.get(key) or [], list) and all(isinstance(row, dict) for row in data.get(key) or [])
                                             for key in ("claims", "released"))) or {}
    return {"schema": "neyvia.work-board.v1", "claims": list(data.get("claims") or []), "released": list(data.get("released") or [])}


def _write(path: Path, data: dict):
    from .execution_ownership import atomic_file_replace
    atomic_file_replace(path, json.dumps(data, indent=1, ensure_ascii=False).encode("utf-8"))


def _norm(value) -> str:
    text = str(value or "").strip().replace("\\", "/")
    while text.startswith("./"):
        text = text[2:]
    if not text or len(text) > 400:
        raise ValueError("Each file is a non-empty path under 400 characters")
    if os.name == "nt":
        parts = text.split("/")
        if text.startswith(("//?/", "//./")) or any(p.endswith((".", " ")) for p in parts if p not in {".", ".."}):
            raise ValueError("Device paths and ambiguous Windows path components cannot be claimed")
        if any(":" in p for p in parts[1:]):
            raise ValueError("Windows alternate data streams cannot be claimed")
    return text


def _key(path: str) -> str:
    return path.casefold().rstrip("/*")


def overlaps(left: str, right: str) -> bool:
    """Same file, or one is a folder that contains the other; absolute and relative forms match by suffix."""
    from .proofs_awareness import check_overlap
    result = _overlaps(left, right)
    check_overlap(left, right, result)
    return result


def _overlaps(left: str, right: str) -> bool:
    a, b = _key(left), _key(right)
    if a == b or b.startswith(a + "/") or a.startswith(b + "/"):
        return True
    absolute = lambda p: ":" in p[:3] or p.startswith("/")
    if absolute(a) != absolute(b):
        long, short = (a, b) if absolute(a) else (b, a)
        return long.endswith("/" + short) or ("/" + short + "/") in (long + "/")
    return False


def _age_minutes(since: str) -> int:
    try:
        started = datetime.fromisoformat(since.replace("Z", "+00:00"))
    except ValueError:
        return 0
    return max(0, int((datetime.now(timezone.utc) - started).total_seconds() // 60))


_live_memo: dict = {}
LIVE_MEMO_SECONDS = 2.0


def _owner_live(root, claim):
    """A persisted run beats an age heuristic, including after a backend crash. One claim() reads every row's liveness
    three times (cleanup, overlaps, the persisted contract); the answer is kept two seconds so a busy board still answers
    the edit guard in time (4 Dec: claims took 9-33 s against the guard's 2 s and every write was refused for an hour)."""
    key = (str(root), claim.get("id"), claim.get("runId"), claim.get("chat"))
    hit = _live_memo.get(key)
    if hit and time.monotonic() - hit[0] < LIVE_MEMO_SECONDS:
        return hit[1]
    value = _owner_live_now(root, claim)
    if len(_live_memo) > 2000:
        _live_memo.clear()
    _live_memo[key] = (time.monotonic(), value)
    return value


def _owner_live_now(root, claim):
    kernel_live = None
    if claim.get("kernelLease"):
        from .resource_admission import _open_guard
        from .harness_jobs import _try_advisory_job_lock, _release_advisory_job_lock
        fd = _open_guard(_claim_guard_path(root, claim["id"]))
        try:
            if _try_advisory_job_lock(fd):
                _release_advisory_job_lock(fd)
                return False
        finally:
            os.close(fd)
        # A known terminal run may release its server-held claim. Missing
        # ownership evidence never turns an old heartbeat into permission.
        kernel_live = True
    import sqlite3
    path = state_root(Path(root)) / ".agent_control" / "connected_chats.sqlite3"
    if not path.is_file():
        return kernel_live
    try:
        with sqlite3.connect(database_address(path.resolve()), uri=True, timeout=1) as db:
            db.row_factory = sqlite3.Row
            if claim.get("runId"):
                row = db.execute("SELECT * FROM connected_session_runs WHERE run_id=?", (claim["runId"],)).fetchone()
            elif claim.get("chat"):
                # Mod claims use raw Claude ids; broker claims use canonical ids.
                row = db.execute("SELECT * FROM connected_session_runs WHERE session_key=? OR session_key LIKE ? "
                                 "ORDER BY rowid DESC LIMIT 1", (claim["chat"], "%:" + claim["chat"])).fetchone()
            else:
                return kernel_live
        if row is None:
            return kernel_live
        if row["state"] not in {"queued", "running", "waiting_approval", "waiting_input"}:
            return False
        if kernel_live:
            return True
        from .chat_run_control import process_replaced, process_started_at
        return (process_started_at(row["pid"]) is not None
                and process_replaced(row["pid"], row["owner_started"], row["updated"]) is not True)
    except (OSError, sqlite3.Error):
        return kernel_live  # unavailable evidence never revokes a live kernel claim


def _view(claim: dict, root=None) -> dict:
    age = _age_minutes(claim.get("since", ""))
    inactivity = _age_minutes(claim.get("updatedAt") or claim.get("since", ""))
    live = _owner_live(root, claim) if root is not None else None
    return {**claim, "ageMinutes": age, "stale": not live if live is not None else inactivity >= STALE_HOURS * 60}


def _brief(claim: dict, files) -> dict:
    shared = [path for path in claim["files"] if any(overlaps(path, other) for other in files)]
    return {"id": claim["id"], "agent": claim["agent"], "chat": claim.get("chat"), "intent": claim["intent"],
            "since": claim["since"], "files": shared}


def _same_chat(a, b) -> bool:
    """Mod claims use raw Claude ids; broker claims use canonical ids (external:claude-code:<host>:<raw>)."""
    if not a or not b:
        return a == b
    return a == b or a.endswith(":" + b) or b.endswith(":" + a)


def _same_owner(row: dict, chat, run) -> bool:
    """One owner: the same chat under any spelling, or the same Neyvia run under another chat id (a run's roles)."""
    return bool(chat and _same_chat(row.get("chat"), chat)) or bool(run and run != "adhoc" and row.get("runId") == run)


def _held_message(conflicts: list) -> str:
    """Who blocks, since when, and how to clear it: a refusal that names nobody sends agents around the board."""
    parts = []
    for row in conflicts:
        since = str(row.get("since") or "")
        who = row["agent"] + (f" in chat {row['chat']}" if row.get("chat") else "") + (f" ({row['app']})" if row.get("app") else "")
        parts.append(f"{', '.join(row['files'][:3])} is held by {who} since {since[11:16] or '?'} UTC "
                     f"({_age_minutes(since)} min ago), claim {row['id']}"
                     + (f": \"{str(row['intent'])[:120]}\". " if row.get("intent") else ". ") +
                     "Ask the holder with neyvia.message" + (f" to={row['chat']}" if row.get("chat") else "")
                     + f"; if that chat has finished, free the files with neyvia.work.release id={row['id']}.")
    return "File ownership conflict; no write allowed. " + " ".join(parts)


def claim(root, args: dict) -> dict:
    raw = args.get("files")
    if isinstance(raw, str):
        raw = [raw]
    if not isinstance(raw, list) or not 1 <= len(raw) <= 100:
        raise ValueError("files is a list of 1-100 paths")
    files = list(dict.fromkeys(_norm(value) for value in raw))
    intent = " ".join(str(args.get("intent") or "").split())
    if not 1 <= len(intent) <= 300:
        raise ValueError("intent is one short sentence (1-300 characters): what you change and why")
    agent = " ".join(str(args.get("agent") or "").split())[:80] or "agent"
    chat = str(args.get("chat") or "").strip()[:200] or None
    app = str(args.get("app") or "").strip()[:40] or None
    run = str(args.get("runId") or "").strip()[:120] or None
    path = board_path(root)
    with _lock, _FileLock(path):
        from .proofs_awareness import before, after
        board = _read(path)
        dead = [row for row in board["claims"] if _view(row, root)["stale"]]
        if dead:
            board["claims"] = [row for row in board["claims"] if row not in dead]
            board["released"] = ([{**row, "releasedAt": now(), "reason": "Owner ended or crashed"} for row in dead]
                                 + board["released"])[:30]
            for row in dead:
                _close_claim(root, row["id"])
            _write(path, board)
        capture = before("work.claim", args, root, locked=True)
        claimant = f"{os.getpid()}:{threading.get_ident()}"
        same = next((row for row in board["claims"] if row["agent"] == agent and _same_chat(row.get("chat"), chat)
                     and (chat or row.get("claimant") == claimant)
                     and {_key(f) for f in row["files"]} == {_key(f) for f in files}), None)
        others = [_brief(row, files) for row in board["claims"]
                  if row is not same and not _view(row, root)["stale"] and not (row["agent"] == agent and _same_chat(row.get("chat"), chat))
                  and any(overlaps(a, b) for a in row["files"] for b in files)]
        conflicts = [{**_brief(row, files), "app": row.get("app")} for row in board["claims"]
                     if row is not same and not _same_owner(row, chat, run)
                     and any(_conflicts(root, a, b) for a in row["files"] for b in files)]
        if conflicts:
            from .chat_reading import shown
            raise PermissionError(_held_message(shown(root, "work.claim", conflicts)))
        if same:
            same.update(intent=intent, updatedAt=now(), **({"app": app} if app else {}))
            record, refreshed = same, True
        else:
            if len(board["claims"]) >= MAX_CLAIMS:
                raise ValueError(f"The board holds {MAX_CLAIMS} claims; release finished ones first")
            record = {"id": "w-" + uuid.uuid4().hex[:10], "agent": agent, "chat": chat, "app": app, "files": files,
                      "intent": intent, "since": now(), "updatedAt": now()}
            from .resource_admission import _open_guard
            from .harness_jobs import _try_advisory_job_lock
            fd = _open_guard(_claim_guard_path(root, record["id"]))
            if not _try_advisory_job_lock(fd):
                os.close(fd)
                raise RuntimeError("Unable to lock a new ownership claim")
            _claim_guards[(str(path), record["id"])] = fd
            record["kernelLease"] = True
            record["claimant"] = claimant
            board["claims"].append(record)
            refreshed = False
        if args.get("runId"):
            record["runId"] = str(args["runId"])[:120]
        _write(path, board)
        result = {"ok": True, "claim": _view(record, root), "refreshed": refreshed, "overlaps": others}
        after("work.claim", args, result, root, capture)
    message = ("Claimed. " if not refreshed else "Claim refreshed. ") + (
        "Also in these files: " + "; ".join(f"{row['agent']} ({row['intent']})" for row in others)
        + ". Claims from this conversation share ownership." if others else "Nobody else is in these files.")
    return {**result, "message": message}


def release(root, args: dict) -> dict:
    identity = str(args.get("id") or "").strip()
    if not identity:
        raise ValueError("id is required (from work.claim or work.list)")
    path = board_path(root)
    with _lock, _FileLock(path):
        from .proofs_awareness import before, after
        capture = before("work.release", args, root, locked=True)
        board = _read(path)
        row = next((item for item in board["claims"] if item["id"] == identity), None)
        if not row:
            raise ValueError("No active claim with that id; see work.list")
        board["claims"].remove(row)
        board["released"] = ([{**row, "releasedAt": now()}] + board["released"])[:30]
        _write(path, board)
        _close_claim(root, identity)
        result = {"ok": True, "released": row["id"], "files": row["files"], "message": "Released " + ", ".join(row["files"][:3])
                  + (f" and {len(row['files']) - 3} more" if len(row["files"]) > 3 else "")}
        after("work.release", args, result, root, capture)
    return result


def board_list(root, args: dict | None = None) -> dict:
    args = args or {}
    board = _read(board_path(root))
    claims = [_view(row, root) for row in board["claims"]]
    files = [_norm(value) for value in (args.get("files") or [])]
    if files:
        claims = [row for row in claims if any(overlaps(a, b) for a in row["files"] for b in files)]
    if args.get("agent"):
        claims = [row for row in claims if row["agent"] == args["agent"]]
    claims.sort(key=lambda row: row["since"], reverse=True)
    result = {"ok": True, "claims": claims, "count": len(claims), "stale": sum(row["stale"] for row in claims),
              "recentlyReleased": board["released"][:5], "staleAfterHours": STALE_HOURS, "observedAt": now()}
    from .proofs_awareness import check_list
    check_list(args, result, board, root)
    return result


def release_owner(root, *, run_id=None, session=None):
    """Release only this turn's claims; raw and canonical Claude session ids agree."""
    if run_id == "adhoc":
        run_id = None  # each external session owns its own claims
    if not run_id and not session:
        return []
    path = board_path(root)
    if not path.exists():
        return []
    with _lock, _FileLock(path):
        board = _read(path)
        matched = [row for row in board["claims"] if
                   (run_id and row.get("runId") == run_id) or
                   (not row.get("runId") and session and _same_chat(row.get("chat"), session))]
        if matched:
            board["claims"] = [row for row in board["claims"] if row not in matched]
            board["released"] = ([{**row, "releasedAt": now(), "reason": "Owning turn ended"} for row in matched]
                                 + board["released"])[:30]
            _write(path, board)
            for row in matched:
                _close_claim(root, row["id"])
        return [row["id"] for row in matched]


# ---------------------------------------------------------------- intent checklist

INTENT_SCHEMA = {
    "type": "object", "required": ["items"],
    "properties": {
        "items": {"type": "array", "items": {"type": "object", "required": ["ask", "doneWhen", "status"], "properties": {
            "ask": {"type": "string", "description": "One concrete ask, imperative, plain words"},
            "quote": {"type": "string", "description": "The words of the message it comes from"},
            "kind": {"type": "string", "enum": ["build", "fix", "remove", "check", "explain", "plan", "decide"]},
            "doneWhen": {"type": "string", "description": "CL 1.1 observer G expression proving the result the person would see or use; publish it with the plan"},
            "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
            "needsPerson": {"type": "boolean", "description": "True if it needs the person's decision, sign-in, install or spend"}}}},
        "dropped": {"type": "array", "items": {"type": "object", "properties": {"quote": {"type": "string"}, "why": {"type": "string"}}}},
        "questions": {"type": "array", "items": {"type": "string"}, "description": "Only what blocks; ask once, together"},
    },
}
INTENT_RULES = """1. It is often dictated. Read through sound-alikes and fix them silently when the topic fits (the manual below, when there is one, gives the odds): cloud/clothe code = Claude Code; code x/codec = Codex; Nevia/NYVIA/nvidia native, any odd word ending in VIA = Neyvia (Native); team = theme (near light/dark); scale = skill (near agents); spoon = spawn; pi pass/by pass = bypass; tail/age scale = Tailscale; get up = GitHub; RMS/LMS = Hermes; NASA/the mask = NAS (about files); five or limit = 5-hour limit; T3 cloud = T3 Code; whisper tree = Whisper v3; "those X work" = "does X work"; L-A-Y-A spelled out = LAYA. Repeated passages are one ask, not two.
2. Later words win, but only for what they name. "forget what I said about X", "no actually", "scratch that", "oh it's the browser, sorry" drop X alone (put X under dropped with the reason); an ask next to X stays. If you cannot tell what a correction covers, keep the ask and add one question.
3. Keep the scope they give. "do a plan for this one" is a plan, not a build; "maybe", "if you want" stay optional (say so in the ask); "prepare the push, we push later" means prepare only.
4. Their questions are asks: "is X good enough?", "does X work?", "can you spawn agents?" become check or explain items answered with evidence.
5. Not asks: permissions ("you can spawn agents"), praise, thanks, thinking aloud. Constraints ("don't make a branch") ride on the ask they limit, or become one item when they stand alone.
6. One ask per item, in their order. Split "and also" lists; never fold one topic into another. Keep their words in quote.
7. Implied asks count: if they complain something is broken or useless, the ask is to fix or remove it and prove it.
8. doneWhen proves the user-visible result with a CL 1.1 read-only observer expression, never "code written" or "report made". Publish it as optional doneWhen on each plan step; the host checks it before done(). If the observer is unmapped, report that frontier rather than inventing a condition.
9. needsPerson only for decisions, sign-ins, installs over 200 MB, spending, promotion to live, or global config.
10. questions only for what truly blocks; everything else gets a reasonable reversible assumption."""
INTENT_PROMPT = """Turn the person's message into a checklist of asks. Fill the schema; do not answer the asks yet.
Rules:
""" + INTENT_RULES + """
{manual}
After filling it, publish each ask as {step: ask, status} via Native update_plan(plan_json), MCP plan_update(plan), or Claude Code's TaskCreate/TaskUpdate (TodoWrite on older versions). Keep it updated after verified progress; blocked asks remain pending with an explanation.
Message:
<<<
{text}
>>>"""


def intent_checklist(args: dict) -> dict:
    text = str(args.get("text") or "").strip()
    if not text:
        raise ValueError("text is the message to turn into a checklist")
    if len(text) > 40000:
        raise ValueError("text is limited to 40,000 characters; split the message")
    from .paul_manual import brief, home, profile
    manual = brief(level=2)
    prompt = INTENT_PROMPT.replace("{manual}", manual).replace("{text}", text)
    return {"ok": True, "prompt": prompt, "schema": INTENT_SCHEMA,
            "manual": f"neyvia.manual.load(id='{home()}')",
            "personManual": {"rules": len(profile()["rules"]), "judgements": len(profile()["judgements"]), "applied": bool(manual)},
            "providerCalls": 0}


# ---------------------------------------------------------------- tool and command entry points

def call(service, name: str, args: dict) -> dict:
    root = service.bus.root
    if name == "work.claim":
        from .execution_ownership import WRITER
        identity = WRITER.get()
        return claim(root, {**args, **({"chat": identity} if identity else {})})
    if name == "work.release":
        return release(root, args)
    if name == "work.list":
        return board_list(root, args)
    if name == "impact":
        from .neyvia_impact import impact
        return impact(args.get("paths") or [], gaps=args.get("gaps", True))
    if name == "intent.checklist":
        return intent_checklist(args)
    if name == "plan.update":
        from .neyvia_intent_plan import publish_plan
        return publish_plan(root, args)
    raise ValueError("Unknown awareness action")


def _last_project(root, user: str) -> Path | None:
    """The folder of the chat that ran last and works in a project."""
    import sqlite3
    from contextlib import closing
    from .caller_paths import _holds_home
    from .cue_memory import private_sessions
    path = Path(root) / ".agent_control/connected_chats.sqlite3"
    if not path.is_file():
        return None
    try:
        with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
            rows = db.execute("SELECT session_key, json_extract(data, '$.workspaceRoot') FROM connected_session_runs "
                              "ORDER BY rowid DESC LIMIT 50").fetchall()
    except sqlite3.Error:
        return None
    private = private_sessions(root, user)
    folders = (Path(str(folder)) for key, folder in rows if folder and key not in private)
    return next((folder for folder in folders if folder.is_dir() and not _holds_home(folder)), None)


# A file in the top folder of a project that says it is one, for a project not kept in Git.
PROJECT_MARKS = frozenset({"package.json", "pyproject.toml", "setup.py", "cargo.toml", "go.mod", "pom.xml", "build.gradle", "build.gradle.kts",
                           "composer.json", "gemfile", "cmakelists.txt", "pubspec.yaml", "package.swift", "project.godot", "projectsettings", "mod.conf"})


def _project_around(folder: Path) -> Path | None:
    """The project a folder lies in, by what lies in the folders above it. The home folder is none."""
    from .caller_paths import _holds_home
    for place in (folder, *folder.parents):
        if _holds_home(place):
            return None
        try:
            names = {name.lower() for name in os.listdir(place)}
        except OSError:
            return None
        if ".git" in names or names & PROJECT_MARKS or any(name.endswith((".sln", ".uproject", ".xcodeproj")) for name in names):
            return place
    return None


def _called(kind: str, name: str, otherwise: str) -> str:
    """What a sentence for the person calls a project or a file. The window hides a sentence that looks like code, so a
    name like my_game is left out of it."""
    plain = len(name) < 60 and name.count(".") < 2 and re.fullmatch(r"[^\W_]+(?:[ .&-]+[^\W_]+)*", name)
    return f"{kind} {name}" if plain else otherwise


def person_impact(root, payload: dict, user: str = "") -> dict:
    """What a change touches in the person's own project: the one the files they name lie in, else the folder or chat the
    window names, else that of the chat that ran last. Neyvia's own source keeps its map of commands and loose ends."""
    import subprocess
    from .caller_paths import _holds_home
    from .cua_policy import _chat_record
    from .git_look import run
    from .neyvia_impact import REPO, impact, project_impact
    from .subprocess_utils import git_missing
    named = [str(path).strip() for path in payload.get("paths") or [] if str(path).strip()]
    told = payload.get("folder") or _chat_record(root, {"chatId": payload.get("chatId")}).get("workspaceRoot")
    start = Path(str(told)).expanduser() if told else _last_project(root, user)
    paths = []
    for name in named:
        path = Path(name).expanduser()
        if not path.is_absolute():
            if start is None:
                raise ValueError("Write the full path of each file, so Neyvia knows which project it is in.")
            path = start / path
        paths.append(path.resolve())
    if paths:
        # A file that was just deleted still belongs to the nearest folder that is there.
        inside = paths[0].parent
        while not inside.is_dir() and inside.parent != inside:
            inside = inside.parent
        if start is None or not paths[0].is_relative_to(start.resolve()):
            from .neyvia_files_tools import places
            known = [row["path"] for row in places(root) if row["kind"] == "project" and paths[0].is_relative_to(row["path"])]
            start = Path(max(known, key=len)) if known else _project_around(inside)
            if start is None:  # the folder of the file alone would show too little, and "nothing uses it" would be a guess
                raise ValueError("Neyvia cannot tell which project this file is in. Open a chat in the folder of that project, then check again.")
    if start is None:
        if (REPO / ".git").exists():
            return impact(gaps=payload.get("gaps", True))
        raise ValueError("Open a chat in your project first, or write the full path of a file you are changing.")
    start = start.resolve()
    if not start.is_dir():
        raise ValueError("The folder of this project is not there any more. Write the full path of a file you are changing.")
    called = _called("The project", start.name, "This project" if told or paths else "The project of your last chat")
    missing, top = git_missing(), None
    if not missing:
        try:
            top = run(start, "rev-parse", "--show-toplevel", capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            missing = "Git did not answer."
    project = Path(top.stdout.decode("utf-8", "replace").strip()).resolve() if top and not top.returncode and top.stdout.strip() else None
    kept = next((folder for folder in (start, *start.parents) if (folder / ".git").exists()), None)
    if project and _holds_home(project) or kept and _holds_home(kept):  # a home folder kept in Git is not one project
        project = kept = None
    if kept and not project and not missing:
        missing = "The Git folder of this project could not be read."
    if REPO.resolve() in (project, start):
        return impact(paths, gaps=payload.get("gaps", True))
    if project is None and not paths:
        if _holds_home(start):
            raise ValueError("That is not the folder of one project. Open a chat in your project, or write the full path of a file you are changing.")
        raise ValueError(f"{missing} Until then, name the files you are changing." if missing else
                         f"{called} is not kept in Git, so Neyvia cannot tell what you changed. Name the files you are changing instead.")
    place = project or kept or start
    if _holds_home(place):
        raise ValueError("That file is not in a project folder, so there is nothing to look through.")
    if not all(path.is_relative_to(place) for path in paths):
        raise ValueError("These files are in different projects. Check one project at a time.")
    names = [path.relative_to(place).as_posix() for path in paths]
    try:
        if project:
            tracked = set(run(place, "ls-files", "-z", capture_output=True, timeout=30, stdin=subprocess.DEVNULL)
                          .stdout.decode("utf-8", "replace").split("\0")) if names else set()
        else:
            tracked = set()
        absent = next((name for name, path in zip(names, paths) if not path.is_file() and name not in tracked), None)
        if absent:
            raise ValueError(_called("The file", Path(absent).name, "One of these files") + " is not there. Check its path, then try again.")
        return project_impact(place, names, is_git=project is not None)
    except subprocess.SubprocessError:
        raise ValueError("Git took too long to answer about this project, so nothing was checked. Try again.") from None


def handle_command(root, command: str, payload: dict, user: str = "") -> dict:
    payload = payload or {}
    if command == "work_board_list_command":
        return board_list(root, payload)
    if command == "work_board_claim_command":
        return claim(root, {**payload, "agent": payload.get("agent") or "Owner"})
    if command == "work_board_release_command":
        return release(root, payload)
    if command == "impact_map_command":
        from .browser_site_policy import current_chat
        from .local_caller import ASKED_BY_PERSON
        if ASKED_BY_PERSON.get() is True and not current_chat():
            return person_impact(root, payload, user)
        from .neyvia_impact import impact
        return impact(payload.get("paths") or [], gaps=payload.get("gaps", True))
    raise ValueError("Unknown awareness command")


# Intelligent UI (web/src/neyvia/next/nxGenUi.js): the catalog every harness is taught, in one short note. The
# renderer draws only these types; keep the two lists in step (scripts/p22_genui_journey.mjs checks it).
GENUI_TYPES = ("text", "stat", "row", "card", "slider", "input", "select", "choice", "chips", "toggle", "button", "table",
               "chart", "steps", "progress", "image", "images", "audio", "compare", "atlas", "context", "recap", "launch")
from .report_cards import prompt as _report_card_prompt
from .state_recovery import database_address
GENUI_PROMPT = _report_card_prompt()
