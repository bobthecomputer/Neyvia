"""Mission activity timeline: one five-stage story for any piece of work, built only from durable records.

A mission id is `<kind>:<id>`: parallel:<run>, conductor:<job>, mission:<id>, night:<night id> or chat:<session>.
Nothing is copied: each read folds the owners' own records (Parallel run JSON and JSONL log, Conductor
jobs, the Night Shift database, the chat plan, the work board and Stop gate receipts) into
Timeline={missionId,kind,title,state,stages:[Stage x5],actors,counts,summary,actions,links,updatedAt,builtMs}.
Stage={id,label,status:pending|active|done|attention|skipped,note,events}; Event={missionId,at,stage,kind,
actor{app,model,label},summary,evidence[{kind,ref,label}],status:done|attention|info}.

Honesty rule: a stage is done only from evidence. "Issue detected" holds only real failure records
(merge conflict, failed merge, failed check, Stop gate hold, failed start, failed postcheck, a worker
question waiting, a blocked task). An issue counts as fixed only from its own resolution record and, for
failures, a passing check recorded after the last failure. Owner actions are offered, never performed.

HTTP GET /api/ui/mission-timeline?mission=id | ?chat=session | [?kind=&limit=] (list).
Tool neyvia.mission.timeline {mission?, chat?, limit?}. Bus event mission.timeline.changed {missionId,kind,updatedAt}.
Contracts: manuals/cl/mission-timeline.cl, runner grant_agent.proofs_mission_timeline.
"""
from __future__ import annotations

import hashlib
import json
import queue
import re
import sqlite3
import threading
import time
from pathlib import Path

from .state_recovery import database_address, readable

TEXT = {"type": "string", "minLength": 1}
DEFINITIONS = [
    ("mission.timeline", "Read the five-stage activity timeline (goal, work, issue, correction, review) of a mission: "
     "parallel:<run>, conductor:<job>, mission:<id>, night:<night> or chat:<session>. Without arguments, your own chat's "
     "mission or the recent missions.",
     {"mission": TEXT, "chat": TEXT, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}, []),
]
KINDS = ("parallel", "conductor", "mission", "night", "chat")
STAGES = (("goal", "Goal received"), ("work", "Work distributed"), ("issue", "Issue detected"),
          ("correction", "Correction verified"), ("review", "Ready for review"))
_ID = re.compile(r"(parallel|conductor|mission|night|chat):([\w:.@%-]{1,200})")  # %: a chat that has no id of its own yet (pending%3A...)
GATE_LOG = ("stop-gate", "receipts.jsonl")
GATE_LOG_LIMIT = 2_000_000

_cache: dict = {}
_epoch: dict = {}
_lock = threading.Lock()
_queue: "queue.Queue" = queue.Queue()
_worker: list = []


# ---------------------------------------------------------------- ids, actors, events

def parse(mission_id):
    match = _ID.fullmatch(str(mission_id or ""))
    if not match:
        raise ValueError("Use a mission id such as parallel:<run>, conductor:<job>, mission:<id>, night:<night> or chat:<session>")
    return match.group(1), match.group(2)


def app_of(value):
    text = str(value or "").casefold()
    for app, needle in (("claude", "claude"), ("codex", "codex"), ("opencode", "opencode"), ("laya", "laya"),
                        ("owner", "owner"), ("owner", "paul"), ("owner", "you")):
        if needle in text:
            return app
    return "neyvia"


def actor(app=None, model=None, label=None):
    kind = app_of(app)
    names = {"claude": "Claude", "codex": "Codex", "opencode": "OpenCode", "laya": "LAYA", "owner": "You", "neyvia": "Neyvia"}
    return {"app": kind, "model": model or None, "label": label or names[kind]}


def event(mission, at, stage, kind, who, summary, evidence=(), status="info", **extra):
    return {"missionId": mission, "at": at, "stage": stage, "kind": kind, "actor": who, "summary": " ".join(str(summary).split())[:400],
            "evidence": [e for e in evidence if e and e.get("ref")], "status": status, **extra}


def proof(kind, ref, label=None):
    return {"kind": kind, "ref": str(ref), "label": label or str(ref)[-60:]} if ref else None


def short(value, length=12):
    return str(value or "")[:length]


# ---------------------------------------------------------------- shared readers

def _stat(path):
    try:
        info = Path(path).stat()
        return info.st_mtime_ns, info.st_size
    except OSError:
        return None


def _jsonl(path):
    rows = []
    try:
        with Path(path).open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue  # a torn last line during a concurrent append
    except OSError:
        pass
    return rows


def gate_path(root):
    return Path(root) / ".agent_control" / GATE_LOG[0] / GATE_LOG[1]


def record_gate(root, receipt):
    """Append a Stop gate receipt; the owner keeps only the latest one in bus state."""
    if not isinstance(receipt, dict) or not receipt.get("session"):
        return
    path = gate_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(receipt) + "\n")
    if path.stat().st_size > GATE_LOG_LIMIT:
        rows = path.read_text(encoding="utf-8", errors="replace").splitlines()[-2000:]
        path.write_text("\n".join(rows) + "\n", encoding="utf-8")


def _same_session(a, b):
    a, b = str(a or ""), str(b or "")
    return bool(a and b) and (a == b or a.endswith(":" + b) or b.endswith(":" + a))


def gate_rows(root, session):
    return [row for row in _jsonl(gate_path(root)) if _same_session(row.get("session"), session)]


def board(root):
    try:
        return {"claims": [], "released": [], **json.loads((Path(root) / ".neyvia" / "work-board.json").read_text(encoding="utf-8"))}
    except (OSError, ValueError, TypeError):
        return {"claims": [], "released": []}


def bus(root):
    from .ui_command_bus import bus_for
    return bus_for(Path(root))


def nightshift_db(root):
    path = Path(root) / ".agent_control" / "nightshift.sqlite3"
    if not path.exists():
        return None
    db = sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)
    db.row_factory = sqlite3.Row
    return db


# ---------------------------------------------------------------- stage folding

FAILURES = {"merge.conflict", "merge.failed", "checks.failed", "gate.held", "start.failed", "resolved.failed",
            "task.blocked", "task.needs_review", "task.failed"}


def fold(mission, kind, title, state, events, issues, actions, actors, links=(), updated=None, working=False):
    """Turn ordered events and tracked issues into the five stages and the settled summary.

    issues: [{id, kind, at, resolvedAt|None, verified: bool}] built by the source owner from its records.
    working: agents are still on their tasks, so Work distributed stays the lit stage.
    """
    events = sorted(events, key=lambda e: str(e.get("at") or ""))
    # A failure event keeps its record; once its own resolution exists it no longer reads as open.
    fixed_at = {str(i.get("at")) for i in issues if i.get("resolvedAt")}
    events = [{**e, "status": "done"} if e["stage"] == "issue" and e["status"] == "attention" and str(e.get("at")) in fixed_at else e
              for e in events]
    for index, e in enumerate(events):  # stable per record: the same owner record keeps its id across reads
        e["id"] = hashlib.sha256(json.dumps([mission, e.get("at"), e["kind"], e.get("track"), e["summary"]]).encode()).hexdigest()[:16]
    by_stage = {key: [e for e in events if e["stage"] == key] for key, _ in STAGES}
    open_issues = [i for i in issues if not i.get("resolvedAt")]
    unverified = [i for i in issues if i.get("resolvedAt") and not i.get("verified")]
    reached_review = state in {"review", "done"}
    running = state in {"running", "attention"}
    status = {}
    status["goal"] = "done" if by_stage["goal"] else "pending"
    status["work"] = ("active" if working and state == "running" else "pending" if working and state == "stopped" else "done") if by_stage["work"] else "pending"
    if issues:
        status["issue"] = "attention" if open_issues else "done"
        status["correction"] = "done" if not open_issues and not unverified else ("active" if running else "pending")
    else:
        status["issue"] = status["correction"] = "skipped" if reached_review else "pending"
    status["review"] = "done" if state == "done" else ("active" if state == "review" else "pending")
    if state in {"failed", "stopped"} and status["review"] == "pending":
        status["review"] = "pending"
    if running and not any(value in {"active", "attention"} for value in status.values()):
        order = [key for key, _ in STAGES]
        for index, key in enumerate(order):
            if status[key] == "pending" and all(status[k] in {"done", "skipped"} for k in order[:index]):
                status[key] = "active"
                break
    notes = {"issue": ("No issues" if status["issue"] == "skipped" else
                       f"{len(open_issues)} open" if open_issues else f"{len(issues)} found"),
             "correction": ("No issues" if status["correction"] == "skipped" else
                            "Waiting for a passing check" if unverified and not open_issues else
                            f"{len(issues) - len(open_issues)} of {len(issues)} fixed" if issues else ""),
             "review": ("Waiting for you" if actions and status["review"] == "active" else "")}
    stages = [{"id": key, "label": label, "status": status[key], "note": notes.get(key, ""), "events": by_stage[key]}
              for key, label in STAGES]
    agents = [a for a in actors if a["app"] not in {"owner", "neyvia"}]
    fixed = len([i for i in issues if i.get("resolvedAt") and i.get("verified")])
    checks_passed = len([e for e in events if e["kind"] in {"checks.passed", "gate.passed"}])
    checks_failed = len([e for e in events if e["kind"] in {"checks.failed", "gate.held"}])
    counts = {"agents": len(agents), "issues": len(issues), "fixed": fixed, "open": len(open_issues),
              "checksPassed": checks_passed, "checksFailed": checks_failed}
    tail = {"review": "ready for review", "done": "done", "failed": "failed", "stopped": "stopped"}.get(state, "in progress")
    parts = [f"{len(agents)} agent{'s' if len(agents) != 1 else ''}",
             (f"{fixed} issue{'s' if fixed != 1 else ''} fixed" if issues else "no issues"),
             f"{checks_passed} check{'s' if checks_passed != 1 else ''} passed", tail]
    if open_issues:
        parts[1] = f"{len(open_issues)} issue{'s' if len(open_issues) != 1 else ''} open"
    return {"missionId": mission, "kind": kind, "title": " ".join(str(title or mission).split())[:200], "state": state,
            "stages": stages, "actors": actors, "counts": counts, "summary": " · ".join(parts), "actions": actions,
            "links": list(links), "updatedAt": updated or (events[-1]["at"] if events else None)}


def _actors(rows):
    seen, out = set(), []
    for row in rows:
        key = (row["app"], row.get("model"), row["label"])
        if key not in seen:
            seen.add(key)
            out.append(row)
    return out


# ---------------------------------------------------------------- Parallel runs

def parallel_parts(root, identity, mission=None):
    from .neyvia_parallel import UNCHECKED, load, only_unchecked
    run = load(root, identity)
    mission = mission or "parallel:" + identity
    lanes = {row["id"]: row for row in [run["main"], *run["tracks"]]}
    def lane_actor(track):
        row = lanes.get(track) or {}
        return actor(row.get("agent"), row.get("model"), (row.get("title") or track or "Main agent"))
    main = lane_actor("main")
    log = _jsonl(run.get("logPath") or Path(root) / ".agent_control" / "parallel" / (identity + ".jsonl"))
    events, issues, actors = [], [], []
    run_log = proof("log", run.get("logPath"), "Run log")
    tracks = ", ".join(row["title"] for row in run["tracks"])
    last_failure = None
    for row in log:
        at, name, details = row.get("at"), row.get("event"), row.get("details") or {}
        track = details.get("track")
        if name == "start.accepted":
            events.append(event(mission, at, "goal", "goal.received", actor("owner"),
                                f"Goal received: {run['goal']}", [run_log]))
            events.append(event(mission, at, "goal", "goal.split", main,
                                f"Split into {len(run['tracks'])} track{'s' if len(run['tracks']) != 1 else ''}: {tracks}", [run_log], "done"))
        elif name == "session.started":
            who = lane_actor(track)
            actors.append(who)
            row_lane = lanes.get(track) or {}
            engine = " ".join(x for x in (actor(who["app"])["label"], who.get("model")) if x)
            events.append(event(mission, at, "work", "agent.started", who,
                                ("Main agent started on " + engine if track == "main" else f"{who['label']} → {engine}"),
                                [proof("chat", row_lane.get("session"), "Chat"), proof("log", row_lane.get("branch"), row_lane.get("branch"))], "done", track=track))
        elif name == "start.completed":
            events.append(event(mission, at, "work", "branches.started", main,
                                f"{len(run['tracks']) + 1} parallel branches started", [run_log], "done"))
        elif name == "start.failed":
            issues.append({"id": "start", "kind": name, "at": at, "resolvedAt": None, "verified": False})
            last_failure = at
            events.append(event(mission, at, "issue", "start.failed", main, "Start failed: " + str(details.get("error") or ""), [run_log], "attention"))
        elif name == "question.recorded":
            question = next((q for q in (lanes.get(track) or {}).get("questions") or [] if q.get("id") == details.get("id")), details)
            answered = question.get("answeredAt")
            issues.append({"id": "question:" + str(details.get("id")), "kind": "question", "at": at, "resolvedAt": answered, "verified": True})
            events.append(event(mission, at, "issue", "question.waiting", lane_actor(track),
                                f"{lane_actor(track)['label']} asked the main agent: {details.get('question')}", [run_log],
                                "done" if answered else "attention", track=track))
            if answered:
                events.append(event(mission, answered, "correction", "question.answered", main,
                                    f"Main agent answered {lane_actor(track)['label']}: {question.get('answer')}",
                                    [proof("chat", (lanes.get(track) or {}).get("session"), "Worker chat")], "done", track=track))
        elif name == "worker.done":
            events.append(event(mission, at, "work", "track.done", lane_actor(track),
                                f"{lane_actor(track)['label']} done: {details.get('summary')}", [proof("log", (lanes.get(track) or {}).get('branch'))], "done", track=track))
        elif name == "merge.conflict":
            files = details.get("files") or []
            issues.append({"id": "conflict:" + str(track), "kind": name, "at": at, "resolvedAt": None, "verified": False, "track": track})
            last_failure = at
            events.append(event(mission, at, "issue", "merge.conflict", main,
                                f"Merge conflict bringing in {lane_actor(track)['label']}: {', '.join(files)}",
                                [proof("file", Path(run["integrationWorktree"]) / f, f) for f in files[:6]], "attention", track=track))
        elif name == "merge.failed":
            issues.append({"id": "merge:" + str(len(issues)), "kind": name, "at": at, "resolvedAt": None, "verified": False})
            last_failure = at
            events.append(event(mission, at, "issue", "merge.failed", main, "Merge failed: " + str(run.get("error") or "")[:200], [run_log], "attention"))
        elif name == "resolved.failed":
            issues.append({"id": "resolve:" + str(len(issues)), "kind": name, "at": at, "resolvedAt": None, "verified": False})
            last_failure = at
            events.append(event(mission, at, "issue", "resolved.failed", main, "Conflict resolution refused: " + str(details.get("error") or "")[:200], [run_log], "attention"))
        elif name == "conflict.resolved":
            for issue in issues:
                if issue["id"] in {"conflict:" + str(track)} or issue["kind"] == "resolved.failed":
                    issue["resolvedAt"] = issue["resolvedAt"] or at
            events.append(event(mission, at, "correction", "conflict.resolved", main,
                                f"Conflict resolved by the main agent and committed", [proof("commit", details.get("commit"), short(details.get("commit"), 8))], "done", track=track))
        elif name == "merge.completed":
            events.append(event(mission, at, "review", "merge.completed", main, f"Merged {lane_actor(track)['label']}",
                                [proof("commit", details.get("commit"), short(details.get("commit"), 8))], "done", track=track))
            for issue in issues:
                if issue["kind"] == "merge.failed":
                    issue["resolvedAt"] = issue["resolvedAt"] or at
        elif name == "checks.completed":
            receipt = [proof("receipt", details.get("command"), "Check: " + str(details.get("command"))),
                       proof("commit", details.get("commit"), short(details.get("commit"), 8))]
            if details.get("passed") and details.get("command"):
                after_failure = last_failure is not None
                events.append(event(mission, at, "correction" if after_failure else "review", "checks.passed", actor("neyvia", label="Checks"),
                                    ("Checks pass again: " if after_failure else "Checks passed: ") + str(details["command"]),
                                    receipt, "done"))
                for issue in issues:
                    if issue.get("resolvedAt") or issue["kind"] == "checks.failed":
                        issue["resolvedAt"] = issue["resolvedAt"] or at
                        issue["verified"] = True
            else:
                issues.append({"id": "checks:" + str(at), "kind": "checks.failed", "at": at, "resolvedAt": None, "verified": False})
                last_failure = at
                events.append(event(mission, at, "issue", "checks.failed", actor("neyvia", label="Checks"), UNCHECKED if not details.get("command") else
                                    f"Check failed (exit {details.get('exitCode')}): {details['command']}", receipt, "attention"))
        elif name == "finish.owner_approved":
            events.append(event(mission, at, "review", "finish.approved", actor("owner"), f"You approved Finish into {details.get('into')}" + (" without a check" if details.get("unchecked") else ""), [run_log], "done"))
        elif name == "finish.completed":
            finish = run.get("finish") or {}
            events.append(event(mission, at, "review", "finish.completed", main, f"Finished into {finish.get('into') or run['base']}",
                                [proof("commit", finish.get("commit"), short(finish.get("commit"), 8))], "done"))
        elif name == "settle.completed":
            events.append(event(mission, at, "review", "settled", main, "Worktrees cleaned up; branches kept or deleted per receipt", [run_log], "done"))
    # Stop gate holds of the main agent are failures too; a later pass verifies the fix.
    for receipt in gate_rows(root, run["main"].get("session")):
        if receipt.get("passed"):
            if any(i["kind"] == "gate.held" and not i.get("verified") for i in issues):
                for issue in issues:
                    if issue["kind"] == "gate.held":
                        issue.update(resolvedAt=issue.get("resolvedAt") or receipt["at"], verified=True)
                events.append(event(mission, receipt["at"], "correction", "gate.passed", main, "Stop gate passed: " + str(receipt.get("note")), [proof("receipt", "stop-gate:" + str(receipt["at"]), "Gate receipt")], "done"))
        else:
            issues.append({"id": "gate:" + str(receipt.get("at")), "kind": "gate.held", "at": receipt.get("at"), "resolvedAt": None, "verified": False})
            events.append(event(mission, receipt.get("at"), "issue", "gate.held", main,
                                f"Held back {receipt.get('blocks') or 1}× by checks: " + ", ".join(receipt.get("failing") or []) or str(receipt.get("note")),
                                [proof("receipt", "stop-gate:" + str(receipt.get("at")), "Gate receipt")], "attention"))
    run_ids = {row.get("runId") for row in lanes.values() if row.get("runId")} | {identity}
    for claim in [*board(root).get("claims", []), *board(root).get("released", [])]:
        if claim.get("runId") in run_ids:
            events.append(event(mission, claim.get("since"), "work", "files.claimed", actor(claim.get("app") or claim.get("agent"), label=claim.get("agent")),
                                f"{claim.get('agent')} claimed {len(claim.get('files') or [])} file(s): {claim.get('intent')}",
                                [proof("file", f, Path(f).name) for f in (claim.get("files") or [])[:4]], "done"))
    actions = []
    unchecked = only_unchecked(run)
    seen = {"commit": run["checks"]["commit"]} if (run.get("checks") or {}).get("commit") else {}  # the press is a yes to this result
    if not unchecked and run["state"] == "ready" and not run.get("finish") and not run["settings"].get("allowFinish") and (run.get("checks") or {}).get("passed"):
        actions.append({"id": "finish:" + identity, "label": "Finish into " + str(run["base"]), "kind": "parallel.finish", "protected": True,
                        "into": run["base"],
                        "request": {"path": "/api/ui/parallel", "body": {"operation": "finish", "run": identity, "into": run["base"], "approved": True, **seen}}})
    elif unchecked and not run.get("finish"):  # the person sees that nothing checked it, and decides
        actions.append({"id": "finish:" + identity, "label": f"Finish into {run['base']} without a check", "kind": "parallel.finish", "protected": True,
                        "into": run["base"], "unchecked": True,
                        "request": {"path": "/api/ui/parallel", "body": {"operation": "finish", "run": identity, "into": run["base"], "approved": True, **seen}}})
    open_issues = any(not i.get("resolvedAt") for i in issues)
    state = {"finished": "done", "settled": "done" if run.get("finish") else "stopped", "failed": "failed", "stopped": "stopped",
             "ready": "review"}.get(run["state"], "attention" if open_issues else "running")
    if state == "review" and open_issues:
        state = "attention"
    actors = _actors([actor("owner"), main, *[lane_actor(t["id"]) for t in run["tracks"]]])
    return {"title": run["goal"], "state": state, "events": events, "issues": issues, "actions": actions,
            "actors": actors, "updated": run.get("updatedAt"), "run": run, "working": run["state"] in {"starting", "working"}}


def parallel(root, identity):
    mission = "parallel:" + identity
    parts = parallel_parts(root, identity, mission)
    return fold(mission, "parallel", parts["title"], parts["state"], parts["events"], parts["issues"], parts["actions"],
                parts["actors"], updated=parts["updated"], working=parts["working"])


# ---------------------------------------------------------------- Conductor goals

def conductor(root, identity):
    from .neyvia_conductor import request
    job = request(root, "get", {"id": identity})["job"]
    mission = "conductor:" + identity
    tree = job.get("conductor") or (job.get("result") or {}).get("conductor") or {}
    intent = (job.get("request") or {}).get("intent") or {}
    events, issues, who = [], [], []
    job_ref = proof("receipt", "conductor:" + identity, "Conductor job")
    events.append(event(mission, job.get("createdAt"), "goal", "goal.received", actor("owner"), "Goal received: " + str(intent.get("goal") or ""), [job_ref]))
    tasks = tree.get("tasks") or []
    began = job.get("firstStartedAt") or job.get("startedAt")  # a job that went on after a review has a newer worker clock
    if tasks:
        events.append(event(mission, began or job.get("createdAt"), "goal", "goal.split", actor("neyvia", label="Conductor"),
                            f"Planned {len(tasks)} task{'s' if len(tasks) != 1 else ''}: " + ", ".join(str(t.get("title")) for t in tasks[:6]), [job_ref], "done"))
    for task in tasks:
        route = task.get("route") or (task.get("receipt") or {}).get("route") or {}
        person = actor(route.get("app") or route.get("agent") or route.get("harness"), route.get("model"), task.get("title"))
        receipt = task.get("receipt") or {}
        if task.get("runId") or task.get("sessionId") or receipt:
            who.append(person)
            events.append(event(mission, began, "work", "task.assigned", person, f"{task.get('title')} → {person['model'] or person['app']}",
                                [proof("chat", task.get("sessionId") or receipt.get("sessionId"), "Chat")], "done"))
        verification = task.get("verification") or {}
        if task.get("status") == "failed" or verification.get("passed") is False:
            issues.append({"id": "task:" + str(task.get("id")), "kind": "task.failed", "at": job.get("updatedAt"), "resolvedAt": None, "verified": False})
            events.append(event(mission, job.get("updatedAt"), "issue", "task.failed", person,
                                f"{task.get('title')} failed: " + str(receipt.get("error") or verification.get("reason") or task.get("error") or "check did not pass")[:200], [job_ref], "attention"))
        elif task.get("status") == "completed":
            events.append(event(mission, job.get("finishedAt") or job.get("updatedAt"), "review", "task.completed", person,
                                f"{task.get('title')} completed" + (", accepted by you" if task.get("acceptedByPerson") else
                                                                    " and verified" if verification.get("passed") else ""), [job_ref], "done"))
    titles = {task.get("id"): str(task.get("title")) for task in tasks}
    for review in tree.get("reviews") or []:
        accepted = review.get("action") == "accept"
        title = titles.get(review.get("redo") or review.get("task"), "")
        events.append(event(mission, review.get("at"), "review", "review.accepted" if accepted else "review.sent-back", actor("owner"),
                            f"You accepted {title} as it was" if accepted else f"You sent {title} back: " + str(review.get("note"))[:200],
                            [job_ref], "done"))
    phase = tree.get("phase") or job.get("status")
    if phase == "needs_review":
        # The verifier's verdict did not hold when Neyvia re-checked its evidence: the owner resolves it.
        review = tree.get("review") or {}
        issues.append({"id": "review:" + identity, "kind": "verifier.not-held", "at": review.get("at") or job.get("updatedAt"),
                       "resolvedAt": None, "verified": False})
        events.append(event(mission, review.get("at") or job.get("updatedAt"), "issue", "verifier.not-held", actor("neyvia", label="Conductor"),
                            "Needs your review: " + str(review.get("reason") or "a verifier check did not hold")[:200], [job_ref], "attention"))
    open_issues = any(not i.get("resolvedAt") for i in issues)
    state = ("done" if phase == "completed" and not open_issues else "failed" if phase == "failed" or job.get("status") == "failed"
             else "stopped" if phase in {"interrupted", "stopped"} or phase == "paused" and job.get("status") != "running" else "attention" if open_issues else "running")
    if state == "done":
        events.append(event(mission, job.get("finishedAt") or job.get("updatedAt"), "review", "goal.completed", actor("neyvia", label="Conductor"),
                            "All tasks completed", [job_ref], "done"))
    return fold(mission, "conductor", intent.get("goal"), state, events, issues, [], _actors([actor("owner"), *who]),
                updated=job.get("updatedAt"), working=any(t.get("status") in {"waiting", "running"} for t in tasks))


# ---------------------------------------------------------------- Night Shift missions and nights

def _night_tasks(db, where, params=()):
    rows = db.execute("SELECT * FROM tasks " + where + " ORDER BY rowid", params).fetchall()
    return [{**body, "status": row["status"], "runId": row["run_id"],
             "evidence": json.loads(row["evidence"]) if row["evidence"] else None, "reason": row["reason"], "updatedAt": row["updated"]}
            for row in rows if (body := readable(row["body"])) is not None]


def _task_events(mission, tasks, attempts):
    events, issues, who = [], [], []
    by_task = {}
    for row in attempts:
        by_task.setdefault(row["task"], []).append(row)
    for task in tasks:
        person = actor(task.get("harness"), task.get("model"), task.get("title"))
        for attempt in by_task.get(task["id"], []):
            who.append(person)
            events.append(event(mission, attempt["started"], "work", "task.started", person,
                                f"{person['label']} taken by {person['model'] or person['app']}", [proof("chat", attempt["run_id"], "Run")], "done"))
        evidence = task.get("evidence") or {}
        chip = proof(evidence.get("type") or "receipt", evidence.get("path") or evidence.get("sha") or evidence.get("hash") or evidence.get("runId"),
                     evidence.get("type"))
        if task["status"] == "blocked":
            issues.append({"id": "task:" + task["id"], "kind": "task.blocked", "at": task["updatedAt"], "resolvedAt": None, "verified": False})
            events.append(event(mission, task["updatedAt"], "issue", "task.blocked", person, f"{task.get('title')} blocked: {task.get('reason')}", [chip], "attention"))
        elif task["status"] == "needs_review":
            issues.append({"id": "task:" + task["id"], "kind": "task.needs_review", "at": task["updatedAt"], "resolvedAt": None, "verified": False})
            events.append(event(mission, task["updatedAt"], "issue", "task.needs_review", person,
                                f"{task.get('title')}: postcheck did not verify ({task.get('reason')})", [chip], "attention"))
        elif task["status"] == "done":
            events.append(event(mission, task["updatedAt"], "review", "task.done", person,
                                f"{task.get('title')} done" + (" with verified evidence" if evidence.get("verified") else ""), [chip],
                                "done" if evidence.get("verified") else "info"))
    return events, issues, who


def mission(root, identity):
    db = nightshift_db(root)
    if db is None:
        raise ValueError("Mission not found")
    with db:
        row = db.execute("SELECT * FROM missions WHERE id=?", (identity,)).fetchone()
        if not row:
            raise ValueError("Mission not found")
        body = json.loads(row["body"])
        tasks = [t for t in _night_tasks(db, "") if t.get("missionId") == identity]
        attempts = [dict(a) for a in db.execute("SELECT * FROM attempts ORDER BY started").fetchall()
                    if a["task"] in {t["id"] for t in tasks}] if tasks else []
    mission_id = "mission:" + identity
    events, issues, who = _task_events(mission_id, tasks, attempts)
    events.append(event(mission_id, body.get("createdAt") or row["updated"], "goal", "goal.received", actor("owner"), "Goal received: " + str(body.get("goal") or ""),
                        [proof("receipt", mission_id, "Mission")]))
    if tasks:
        events.append(event(mission_id, body.get("createdAt") or row["updated"], "goal", "goal.split", actor("neyvia", label="Missions"),
                            f"Planned {len(tasks)} task{'s' if len(tasks) != 1 else ''}: " + ", ".join(str(t.get("title")) for t in tasks[:6]), [], "done"))
    done = tasks and all(t["status"] == "done" and (t.get("evidence") or {}).get("verified") for t in tasks)
    open_issues = any(not i.get("resolvedAt") for i in issues)
    state = ("done" if done and row["status"] != "running" else "review" if done else "stopped" if row["status"] == "stopped"
             else "attention" if open_issues else "running" if row["status"] in {"running", "paused"} else "running")
    value = fold(mission_id, "mission", body.get("goal"), state, events, issues, [], _actors([actor("owner"), *who]), updated=row["updated"],
                 working=any(t["status"] in {"running", "waiting"} for t in tasks))
    if row["status"] == "draft":  # saved only: no work is under way before the person's yes
        for stage in value["stages"]:
            stage.update({"goal": {"status": "active", "note": "Not started yet"}, "work": {"status": "pending"}}.get(stage["id"], {}))
        value["summary"] = value["summary"].replace("in progress", "not started yet")
    return value


def night(root, identity):
    db = nightshift_db(root)
    if db is None:
        raise ValueError("Night not found")
    with db:
        period = db.execute("SELECT * FROM night_periods WHERE night_id=?", (identity,)).fetchone()
        if not period:
            raise ValueError("Night not found")
        attempts = [dict(a) for a in db.execute("SELECT * FROM attempts WHERE night_id=? ORDER BY started", (identity,)).fetchall()]
        ids = {a["task"] for a in attempts}
        tasks = [t for t in _night_tasks(db, "") if t["id"] in ids]
        later = db.execute("SELECT started FROM night_periods WHERE started>? ORDER BY started LIMIT 1", (period["started"],)).fetchone()
    mission_id = "night:" + identity
    events, issues, who = _task_events(mission_id, tasks, attempts)
    events.append(event(mission_id, period["started"], "goal", "goal.received", actor("neyvia", label="Night Shift"),
                        f"Night Shift started with {len(tasks)} task{'s' if len(tasks) != 1 else ''}" + (": " + ", ".join(str(t.get("title")) for t in tasks[:5]) if tasks else ""),
                        [proof("brief", mission_id, "Morning brief")]))
    running = any(t["status"] == "running" for t in tasks) or any(not a["finished"] for a in attempts)
    open_issues = any(not i.get("resolvedAt") for i in issues)
    if attempts and not running:
        finished = max(str(a["finished"] or "") for a in attempts)
        verified = len([t for t in tasks if t["status"] == "done" and (t.get("evidence") or {}).get("verified")])
        events.append(event(mission_id, finished, "review", "brief.ready", actor("neyvia", label="Night Shift"),
                            f"Morning brief: {verified} of {len(tasks)} task{'s' if len(tasks) != 1 else ''} done with verified evidence",
                            [proof("brief", mission_id, "Morning brief")], "done"))
    state = ("running" if running else "attention" if open_issues and not later else
             "done" if later or (period["active"] == 0) else "review" if attempts else "running")
    if open_issues and state == "running":
        state = "attention"
    return fold(mission_id, "night", "Night Shift " + str(period["started"])[:10], state, events, issues, [],
                _actors([*who]), updated=(attempts[-1]["finished"] or attempts[-1]["started"]) if attempts else period["started"], working=running)


# ---------------------------------------------------------------- chats with a goal

def _linked_runs(root, session, mission_id):
    folder = Path(root) / ".agent_control" / "parallel"
    out = []
    for path in sorted(folder.glob("parallel-*.json"), key=lambda p: p.stat().st_mtime) if folder.exists() else []:
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if run.get("missionId") == mission_id or _same_session((run.get("main") or {}).get("session"), session):
            out.append(run["id"])
    return out


def linked_ids(root, session):
    return ["parallel:" + run for run in _linked_runs(root, session, "chat:" + session)]


def _autopilot_working(root, session):
    """Whether the chat's newest Autopilot run goes on; None without one."""
    found = []
    for path in (Path(root) / ".neyvia" / "autopilot").glob("*.json"):
        try:
            found.append((path.stat().st_mtime, path))
        except OSError:
            continue  # replaced while it was looked at
    for _, path in sorted(found, key=lambda row: row[0], reverse=True)[:40]:
        try:
            run = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if run.get("sessionId") == session:
            return run.get("status") in {"planning", "running"}
    return None


def _chat_now(root, session):
    """(title, working) of a chat, as the chat list has it. working is None when this process cannot tell."""
    title, working = None, _autopilot_working(root, session)
    from .connected_sessions.broker import loaded_broker
    from .connected_sessions.registry import make_session_id, parse_session_id
    broker = loaded_broker(Path(root))
    if broker is not None:
        parsed = parse_session_id(session)
        # Claude Code's own hooks name a chat by its bare id.
        known = session if parsed else make_session_id("claude-code", broker.host["deviceId"], session)
        try:
            summary = broker.find_summary(known, refresh=bool(parsed and parsed[0] == "neyvia"))
        except Exception:  # noqa: BLE001 - without it the card still shows the steps
            summary = None
        if summary is not None:
            title = summary.title
            if summary.status != "unknown":  # what its app does cannot be seen now: that is not "nothing works on it"
                working = bool(working) or summary.status in {"working", "waiting_approval", "waiting_input"}
    return title, working


def _step_name(items):
    """The step in progress, else the next one, else the last: what the work is about now."""
    row = next((i for status in ("in_progress", "pending") for i in items if i.get("status") == status), None) or (items or [{}])[-1]
    return row.get("text")


def turn_changed(root, session):
    """A turn began or ended in a chat: a chat with a checklist shows it on its card."""
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(session)
    if parsed:
        changed(root, lambda: ["chat:" + name for name in (session, parsed[2]) if (bus(root).get("plan:" + name) or {}).get("items")])


def chat(root, session):
    mission_id = "chat:" + session
    state_bus = bus(root)
    plan = state_bus.get("plan:" + session) or {}
    items = plan.get("items") or []
    linked = _linked_runs(root, session, mission_id)
    if not items and not linked:
        return None
    title, at_work = _chat_now(root, session)
    who = actor(session if ":" in session else "claude", label="This chat")
    events, issues, actions, actors = [], [], [], [actor("owner"), who]
    if items:
        events.append(event(mission_id, plan.get("updatedAt"), "goal", "goal.received", who,
                            f"Goal became a {len(items)}-step checklist: " + "; ".join(str(i.get("text")) for i in items[:4]),
                            [proof("chat", session, "Chat")], "done"))
        working = [i for i in items if i.get("status") in {"in_progress", "completed"}]
        if working:
            events.append(event(mission_id, plan.get("updatedAt"), "work", "checklist.progress", who,
                                f"{len([i for i in items if i.get('status') == 'completed'])} of {len(items)} steps done", [proof("chat", session, "Chat")], "done"))
    for claim in [*board(root).get("claims", []), *board(root).get("released", [])]:
        if _same_session(claim.get("chat"), session):
            events.append(event(mission_id, claim.get("since"), "work", "files.claimed", actor(claim.get("app") or claim.get("agent"), label=claim.get("agent")),
                                f"{claim.get('agent')} claimed {len(claim.get('files') or [])} file(s): {claim.get('intent')}",
                                [proof("file", f, Path(f).name) for f in (claim.get("files") or [])[:4]], "done"))
    held = None
    for receipt in gate_rows(root, session):
        if receipt.get("passed"):
            if held:
                held.update(resolvedAt=receipt["at"], verified=True)
                events.append(event(mission_id, receipt["at"], "correction", "gate.passed", who, "Stop gate passed: " + str(receipt.get("note")),
                                    [proof("receipt", "stop-gate:" + str(receipt["at"]), "Gate receipt")], "done"))
                held = None
        else:
            held = {"id": "gate:" + str(receipt.get("at")), "kind": "gate.held", "at": receipt.get("at"), "resolvedAt": None, "verified": False}
            issues.append(held)
            events.append(event(mission_id, receipt.get("at"), "issue", "gate.held", who,
                                f"Held back {receipt.get('blocks') or 1}× by checks: " + (", ".join(receipt.get("failing") or []) or str(receipt.get("note"))),
                                [proof("receipt", "stop-gate:" + str(receipt.get("at")), "Gate receipt")], "attention"))
    child_states = []
    for run_id in linked:
        try:
            parts = parallel_parts(root, run_id, mission_id)
        except ValueError:
            continue
        events.extend({**e, "missionId": "parallel:" + run_id} for e in parts["events"])
        issues.extend({**i, "id": run_id + ":" + i["id"]} for i in parts["issues"])
        actions.extend(parts["actions"])
        actors.extend(parts["actors"])
        child_states.append(parts["state"])
    complete = bool(items) and all(i.get("status") == "completed" for i in items)
    open_issues = any(not i.get("resolvedAt") for i in issues)
    if complete and items:
        events.append(event(mission_id, plan.get("updatedAt"), "review", "checklist.complete", who, "Every checklist step completed",
                            [proof("chat", session, "Chat")], "done"))
    if open_issues:
        state = "attention"
    elif child_states and all(s == "done" for s in child_states) and (complete or not items):
        state = "done"
    elif actions or (child_states and all(s in {"review", "done"} for s in child_states)) or (complete and not child_states):
        state = "review"
    elif at_work is False and not any(s == "running" for s in child_states):
        state = "stopped"  # steps are left and nothing works on them
    else:
        state = "running"
    return fold(mission_id, "chat", title or _step_name(items) or (parallel_parts(root, linked[-1])["title"] if linked else session),
                state, events, issues, actions, _actors(actors), links=["parallel:" + r for r in linked], updated=plan.get("updatedAt"),
                working=not complete or any(s == "running" for s in child_states))


# ---------------------------------------------------------------- cache, reads, list

BUILDERS = {"parallel": parallel, "conductor": conductor, "mission": mission, "night": night, "chat": chat}


def _fingerprint(root, kind, identity):
    root = Path(root)
    files = [gate_path(root), root / ".neyvia" / "work-board.json"]
    if kind in {"parallel", "chat"}:
        folder = root / ".agent_control" / "parallel"
        files += [folder / (identity + ".json"), folder / (identity + ".jsonl")] if kind == "parallel" else sorted(folder.glob("parallel-*.json*")) if folder.exists() else []
    if kind in {"mission", "night"}:
        files += [root / ".agent_control" / "nightshift.sqlite3", root / ".agent_control" / "nightshift.sqlite3-wal"]
    if kind == "conductor":
        files += list((root / ".agent_control" / "harness_jobs").glob("*" + identity[-32:] + "*.json"))
    now = _chat_now(root, identity) if kind == "chat" else None  # a turn begins and ends without touching these files
    with _lock:
        epoch = _epoch.get(str(root), 0)
    return (epoch, now, tuple((str(p), _stat(p)) for p in files))


def timeline(root, mission_id):
    kind, identity = parse(mission_id)
    started = time.perf_counter()
    key = (str(Path(root)), kind + ":" + identity)
    print_ = _fingerprint(root, kind, identity)
    with _lock:
        cached = _cache.get(key)
    if cached and cached[0] == print_:
        return cached[1] and {**cached[1], "builtMs": round((time.perf_counter() - started) * 1000, 2), "cached": True}
    value = BUILDERS[kind](root, identity)
    with _lock:
        _cache[key] = (print_, value)
        if len(_cache) > 256:
            _cache.pop(next(iter(_cache)))
    return None if value is None else {**value, "builtMs": round((time.perf_counter() - started) * 1000, 2), "cached": False}


def missions(root, kind=None, limit=12):
    root = Path(root)
    rows = []
    if kind in {None, "parallel"}:
        folder = root / ".agent_control" / "parallel"
        for path in sorted(folder.glob("parallel-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit] if folder.exists() else []:
            rows.append(("parallel:" + path.stem, path.stat().st_mtime))
    if kind in {None, "conductor"}:
        folder = root / ".agent_control" / "harness_jobs"
        for path in sorted(folder.glob("harness-job-conductor-*.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit] if folder.exists() else []:
            rows.append(("conductor:" + path.stem, path.stat().st_mtime))
    if kind in {None, "mission", "night"}:
        db = nightshift_db(root)
        if db is not None:
            with db:
                if kind in {None, "mission"} and db.execute("SELECT name FROM sqlite_master WHERE name='missions'").fetchone():
                    rows += [("mission:" + r["id"], _epoch_of(r["updated"])) for r in db.execute("SELECT id,updated FROM missions ORDER BY updated DESC LIMIT ?", (limit,))]
                if kind in {None, "night"} and db.execute("SELECT name FROM sqlite_master WHERE name='night_periods'").fetchone():
                    rows += [("night:" + r["night_id"], _epoch_of(r["started"])) for r in
                             db.execute("SELECT p.night_id,p.started FROM night_periods p WHERE EXISTS (SELECT 1 FROM attempts a WHERE a.night_id=p.night_id) ORDER BY started DESC LIMIT ?", (limit,))]
    out = []
    for identity, _ in sorted(rows, key=lambda r: r[1], reverse=True)[:limit]:
        try:
            value = timeline(root, identity)
        except (ValueError, OSError, KeyError, TypeError, AttributeError, RuntimeError):  # one damaged record hides only itself
            continue
        if value:
            out.append({k: value[k] for k in ("missionId", "kind", "title", "state", "summary", "counts", "updatedAt")} |
                       {"stages": [{"id": s["id"], "status": s["status"], "note": s["note"]} for s in value["stages"]]})
    return out


def _epoch_of(value):
    from datetime import datetime
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


# ---------------------------------------------------------------- push: mission.timeline.changed

def changed(root, *missions_or_resolver):
    """Invalidate cached timelines and push the change, off the caller's thread (SQLite commits can take a second)."""
    with _lock:
        _epoch[str(Path(root))] = _epoch.get(str(Path(root)), 0) + 1
        if not _worker or not _worker[0].is_alive():
            thread = threading.Thread(target=_drain, name="mission-timeline-push", daemon=True)
            _worker[:] = [thread]
            thread.start()
    _queue.put((Path(root), missions_or_resolver))


def _drain():
    from .ui_command_bus import now
    while True:
        root, items = _queue.get()
        pending = {(root, items)}
        time.sleep(0.2)  # coalesce bursts (a merge writes several log lines)
        while not _queue.empty():
            pending.add(_queue.get())
        sent = set()
        for root, items in pending:
            ids = []
            for item in items:
                try:
                    ids.extend(item() if callable(item) else [item])
                except Exception:
                    continue
            for identity in ids:
                if not identity or (root, identity) in sent:
                    continue
                sent.add((root, identity))
                try:
                    kind, _ = parse(identity)
                    bus(root).emit("mission.timeline.changed", {"missionId": identity, "kind": kind, "updatedAt": now()})
                except Exception:
                    continue


# ---------------------------------------------------------------- tool and HTTP

def call(service, name, args):
    if name != "mission.timeline":
        raise ValueError("Unknown mission timeline tool")
    unknown = set(args) - {"mission", "chat", "limit"}
    if unknown:
        raise ValueError("Unknown argument: " + ", ".join(sorted(unknown)))
    return read(service.bus.root, args)


def read(root, args):
    if args.get("mission"):
        value = timeline(root, args["mission"])
        if value is None:
            raise ValueError("This mission has no goal or linked work yet")
        return {"ok": True, "timeline": value}
    chat_id = args.get("chat")
    if not chat_id:
        from .neyvia_cua import NATIVE_CLIENT
        client = NATIVE_CLIENT.get() or {}
        chat_id = client.get("chatId") if client.get("chatId") not in {None, "native", "obscura"} else None
    if chat_id:
        return {"ok": True, "timeline": timeline(root, "chat:" + str(chat_id))}
    limit = args.get("limit", 12)
    if type(limit) is not int or not 1 <= limit <= 50:
        raise ValueError("limit must be 1–50")
    return {"ok": True, "missions": missions(root, args.get("kind"), limit)}


def http(root, query):
    args = {key: values[0] for key, values in query.items() if values}
    if "limit" in args:
        args["limit"] = int(args["limit"])
    if args.get("kind") and args["kind"] not in KINDS:
        raise ValueError("kind must be one of " + ", ".join(KINDS))
    return read(root, args)
