"""Mission timeline contracts: records written through their owners' writers, folded by mission_timeline. No network or sessions."""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path

CONTRACTS = ("mission-timeline.honest-stages", "mission-timeline.correction-verified", "mission-timeline.owner-actions",
             "mission-timeline.one-id", "mission-timeline.push-and-cache")
MAIN_SESSION = "external:claude-code:fixture:6f1c2a"


def _run(root, identity, *, allow_finish=False):
    from .neyvia_parallel import store
    lanes = [("main", "Main agent", "claude-code", "claude-haiku-5-5"), ("api", "Backend store", "codex", "gpt-6.1-sol"),
             ("ui", "Learned chip", "claude-code", "claude-haiku-5-5")]
    rows = [{"id": i, "title": t, "brief": t, "agent": a, "model": m, "effort": "low", "worktree": str(root / "wt" / i),
             "branch": "parallel/" + identity + "/" + i, "session": (MAIN_SESSION if i == "main" else "external:" + a + ":fixture:" + i),
             "runId": "run-" + i, "liveState": "idle", "lastActivity": "", "pendingRequest": None, "error": None, "state": "working",
             "questions": [], "commitsAhead": 1, "summary": None, "mergeResult": None} for i, t, a, m in lanes]
    return {"id": identity, "repo": str(root / "repo"), "goal": "Dictation learns my math", "base": "main", "baseCommit": "b" * 40,
            "integrationBranch": "parallel/" + identity + "/main", "integrationWorktree": str(root / "wt" / "main"),
            "createdAt": "2026-10-11T20:00:00+00:00", "updatedAt": "2026-10-11T20:00:00+00:00", "state": "starting",
            "main": rows[0], "tracks": rows[1:], "mergeOrder": ["api", "ui"], "conflict": None, "checks": None,
            "settings": {"allowFinish": allow_finish, "checkCommand": "node check.mjs", "checkTimeoutSeconds": 60},
            "finish": None, "receipt": None, "error": None, "logPath": str(store(root) / (identity + ".jsonl"))}


def _write(root, run, event, details=None, **patch):
    from .neyvia_parallel import save
    run.update(patch)
    save(root, run, event, details)
    time.sleep(0.002)  # distinct timestamps, as on any real run


def _start(root, run):
    _write(root, run, "start.accepted")
    for lane in [run["main"], *run["tracks"]]:
        _write(root, run, "session.started", {"track": lane["id"], "runId": lane["runId"]})
    _write(root, run, "start.completed", state="working")


def _done(root, run):
    for lane in run["tracks"]:
        lane.update(state="done", summary=lane["title"] + " committed")
        _write(root, run, "worker.done", {"track": lane["id"], "summary": lane["summary"]})


def _stage(value, key):
    return next(s for s in value["stages"] if s["id"] == key)


def _require(condition, contract, message, observed=None):
    if not condition:
        raise AssertionError(f"{contract}: {message}" + (f" ({json.dumps(observed)[:600]})" if observed is not None else ""))


def _honest(root):
    from .mission_timeline import timeline
    contract = CONTRACTS[0]
    # Mid-work: no failure yet is not "No issues".
    run = _run(root, "parallel-aaaaaaaaaaa1")
    _start(root, run)
    mid = timeline(root, "parallel:" + run["id"])
    _require(_stage(mid, "goal")["status"] == "done" and _stage(mid, "work")["status"] == "active" and _stage(mid, "work")["events"], contract,
             "the goal is done and Work distributed is the lit stage, both from their records", [s["status"] for s in mid["stages"]])
    _require(_stage(mid, "issue")["status"] == "pending" and _stage(mid, "correction")["status"] == "pending", contract,
             "while work runs without failures, the issue stages wait and are never skipped early", [s["status"] for s in mid["stages"]])
    # A clean run reaching review skips both issue stages with "No issues" and invents nothing.
    _done(root, run)
    for lane in run["tracks"]:
        _write(root, run, "merge.completed", {"track": lane["id"], "status": "merged", "commit": "c" * 40})
    _write(root, run, "checks.completed", {"passed": True, "command": "node check.mjs", "exitCode": 0, "output": "ok", "commit": "c" * 40},
           state="ready", checks={"passed": True, "command": "node check.mjs", "exitCode": 0, "commit": "c" * 40})
    _write(root, run, "decorative.sparkle", {"track": "ui"})  # an unknown log line must not become an event
    clean = timeline(root, "parallel:" + run["id"])
    _require(clean["state"] == "review", contract, "a run with passing checks is ready for review", clean["state"])
    for key in ("issue", "correction"):
        _require(_stage(clean, key)["status"] == "skipped" and _stage(clean, key)["note"] == "No issues" and not _stage(clean, key)["events"],
                 contract, key + " is skipped with 'No issues' and holds no events", _stage(clean, key))
    kinds = {e["kind"] for s in clean["stages"] for e in s["events"]}
    _require("decorative.sparkle" not in kinds and all(e["at"] for s in clean["stages"] for e in s["events"]), contract,
             "every event comes from a timestamped owner record; unknown records add nothing", sorted(kinds))
    _require(all(s["events"] for s in clean["stages"] if s["status"] == "done"), contract, "a done stage always shows its evidence")
    return {"midStages": [s["status"] for s in mid["stages"]], "cleanStages": [s["status"] for s in clean["stages"]], "summary": clean["summary"]}


def _correction(root):
    from .mission_timeline import record_gate, timeline
    contract = CONTRACTS[1]
    run = _run(root, "parallel-aaaaaaaaaaa2")
    _start(root, run)
    run["tracks"][0]["questions"].append({"id": "q1", "question": "Store audio by default?", "answer": None, "askedAt": "2026-10-11T20:01:00+00:00",
                                          "answeredAt": None, "delivery": None})
    _write(root, run, "question.recorded", {"track": "api", **run["tracks"][0]["questions"][0]})
    asked = timeline(root, "parallel:" + run["id"])
    _require(_stage(asked, "issue")["status"] == "attention" and asked["state"] == "attention", contract, "a waiting worker question is an open issue", asked["stages"])
    run["tracks"][0]["questions"][0].update(answer="No; off switch, capped store", answeredAt="2026-10-11T20:02:00+00:00")
    _write(root, run, "answer.completed", {"track": "api"})
    _done(root, run)
    _write(root, run, "merge.completed", {"track": "api", "status": "merged", "commit": "d" * 40})
    _write(root, run, "merge.conflict", {"track": "ui", "previousTracks": ["api"], "files": ["web/strip.jsx"], "summaries": {}, "sides": {}},
           state="conflict")
    open_ = timeline(root, "parallel:" + run["id"])
    _require(_stage(open_, "issue")["status"] == "attention" and _stage(open_, "correction")["status"] == "active" and "1 issue open" in open_["summary"],
             contract, "an open conflict holds the mission in attention with Correction active", open_["stages"])
    _write(root, run, "resolved.failed", {"error": "Stage all conflict resolutions before resolved"})
    _write(root, run, "conflict.resolved", {"track": "ui", "status": "merged", "commit": "e" * 40}, state="merging")
    unverified = timeline(root, "parallel:" + run["id"])
    _require(_stage(unverified, "correction")["status"] == "active" and _stage(unverified, "correction")["note"] == "Waiting for a passing check"
             and unverified["counts"]["fixed"] == 1, contract, "a resolved conflict is not fixed until a check passes after it (the answered question is)", unverified["counts"])
    _write(root, run, "checks.completed", {"passed": False, "command": "node check.mjs", "exitCode": 1, "output": "x² parsed as x2", "commit": "e" * 40},
           state="checks_failed", checks={"passed": False})
    failed = timeline(root, "parallel:" + run["id"])
    _require(failed["counts"]["open"] == 1 and failed["counts"]["checksFailed"] == 1, contract, "a failed check is a new open issue", failed["counts"])
    record_gate(root, {"session": "6f1c2a", "at": "2026-10-11T20:09:00+00:00", "passed": False, "failing": ["checklist"], "blocks": 1, "note": "blocked"})
    record_gate(root, {"session": "6f1c2a", "at": "2026-10-11T20:09:30+00:00", "passed": True, "failing": [], "blocks": 1, "note": "all contracts passed"})
    _write(root, run, "checks.completed", {"passed": True, "command": "node check.mjs", "exitCode": 0, "output": "ok", "commit": "f" * 40},
           state="ready", checks={"passed": True, "command": "node check.mjs", "exitCode": 0, "commit": "f" * 40})
    fixed = timeline(root, "parallel:" + run["id"])
    _require(_stage(fixed, "correction")["status"] == "done" and fixed["counts"]["open"] == 0 and fixed["state"] == "review", contract,
             "after the passing check every issue is fixed and the mission is ready for review", fixed["counts"])
    issue_events = _stage(fixed, "issue")["events"]
    _require({e["kind"] for e in issue_events} >= {"question.waiting", "merge.conflict", "resolved.failed", "checks.failed", "gate.held"}, contract,
             "each real failure keeps its record", [e["kind"] for e in issue_events])
    _require(all(e["status"] == "done" for e in issue_events), contract, "fixed failures no longer read as open", [e["status"] for e in issue_events])
    corrections = [e["kind"] for e in _stage(fixed, "correction")["events"]]
    _require({"question.answered", "conflict.resolved", "checks.passed", "gate.passed"} <= set(corrections), contract,
             "each fix shows its own verifying record", corrections)
    return {"summary": fixed["summary"], "issues": [e["kind"] for e in issue_events], "corrections": corrections}


def _owner_actions(root):
    from .mission_timeline import timeline
    contract = CONTRACTS[2]
    out = {}
    for allow in (False, True):
        run = _run(root, "parallel-aaaaaaaaaab" + str(int(allow)), allow_finish=allow)
        _start(root, run)
        _done(root, run)
        _write(root, run, "checks.completed", {"passed": True, "command": "node check.mjs", "exitCode": 0, "commit": "c" * 40},
               state="ready", checks={"passed": True, "commit": "c" * 40})
        before = hashlib.sha256(Path(root, ".agent_control", "parallel", run["id"] + ".json").read_bytes()).hexdigest()
        value = timeline(root, "parallel:" + run["id"])
        after = hashlib.sha256(Path(root, ".agent_control", "parallel", run["id"] + ".json").read_bytes()).hexdigest()
        _require(before == after, contract, "reading a timeline never changes the run")
        if allow:
            _require(value["actions"] == [], contract, "with allowFinish the agent may finish; nothing waits for the owner", value["actions"])
        else:
            action = value["actions"][0] if len(value["actions"]) == 1 else None
            _require(action and action["protected"] and action["kind"] == "parallel.finish" and
                     action["into"] == "main" and
                     action["request"] == {"path": "/api/ui/parallel", "body": {"operation": "finish", "run": run["id"], "into": "main", "approved": True, "commit": "c" * 40}},
                     contract, "Finish into main waits as one protected owner action on the existing route", value["actions"])
            _require(_stage(value, "review")["status"] == "active" and _stage(value, "review")["note"] == "Waiting for you", contract,
                     "review is active and waiting for the owner", _stage(value, "review"))
            _write(root, run, "finish.owner_approved", {"into": "main", "commit": "c" * 40})
            _write(root, run, "finish.completed", {"track": None}, state="finished", finish={"into": "main", "commit": "c" * 40})
            done = timeline(root, "parallel:" + run["id"])
            _require(done["actions"] == [] and _stage(done, "review")["status"] == "done" and done["state"] == "done", contract,
                     "after finish nothing waits and review is done", done["stages"])
            out["finished"] = done["summary"]
        out["allowFinish" if allow else "ownerFinish"] = [a["label"] for a in value["actions"]]
    return out


def _one_id(root):
    from .mission_timeline import DEFINITIONS, call, http, parse, read, timeline
    from .neyvia_workspace_tools import DEFINITIONS as TOOLS, tool_specs
    from .claude_code_host import PORTED as MOD_TOOLS
    from .ui_command_bus import bus_for
    contract = CONTRACTS[3]
    identity = "parallel:parallel-aaaaaaaaaaa2"
    direct = read(root, {"mission": identity})["timeline"]
    tool = call(type("Service", (), {"bus": bus_for(root)})(), "mission.timeline", {"mission": identity})["timeline"]
    route = http(root, {"mission": [identity]})["timeline"]
    strip = lambda v: {k: v[k] for k in v if k not in {"builtMs", "cached"}}
    _require(strip(direct) == strip(tool) == strip(route), contract, "HTTP, native/CL tool and direct reads return the same timeline")
    chat = timeline(root, "chat:" + MAIN_SESSION)
    linked = {e["missionId"] for s in chat["stages"] for e in s["events"]}
    _require(identity in chat["links"] and identity in linked, contract, "the main agent's chat links its Parallel run without copying it", chat["links"])
    for bad in ("parallel", "unknown:x", "chat:", "parallel:../../etc"):
        try:
            parse(bad)
        except ValueError:
            continue
        raise AssertionError(f"{contract}: accepted malformed mission id {bad!r}")
    names = {row[0] for row in TOOLS}
    spec = next((s for s in tool_specs(lambda **kw: kw, root) if s["name"] == "neyvia.mission.timeline"), None)
    _require("mission.timeline" in names and spec and spec["mutability_class"] == "read" and "mission.timeline" in MOD_TOOLS, contract,
             "neyvia.mission.timeline is a registered read tool, also offered to Claude Code", spec)
    _require(DEFINITIONS[0][0] == "mission.timeline", contract, "one tool definition")
    return {"links": chat["links"], "chatSummary": chat["summary"]}


def _push_and_cache(root):
    from .mission_timeline import timeline
    from .ui_command_bus import bus_for
    contract = CONTRACTS[4]
    identity = "parallel:parallel-aaaaaaaaaaa2"
    timeline(root, identity)
    warm = [timeline(root, identity) for _ in range(5)]
    _require(all(v["cached"] and v["builtMs"] < 200 for v in warm), contract, "unchanged sources are served from cache under 200 ms",
             [v["builtMs"] for v in warm])
    bus = bus_for(root)
    with bus.connect() as db:
        cursor = db.execute("SELECT COALESCE(MAX(id),0) FROM events").fetchone()[0]
    from .neyvia_parallel import load
    run = load(root, identity.split(":", 1)[1])
    _write(root, run, "settle.completed", {"track": None})
    seen, deadline = set(), time.time() + 5
    while time.time() < deadline and not {identity, "chat:" + MAIN_SESSION} <= seen:
        seen |= {e["payload"].get("missionId") for e in bus.since(cursor) if e["action"] == "mission.timeline.changed"}
        time.sleep(0.05)
    _require({identity, "chat:" + MAIN_SESSION} <= seen, contract, "a write pushes mission.timeline.changed for the run and its chat", sorted(seen))
    fresh = timeline(root, identity)
    _require(not fresh["cached"] and any(e["kind"] == "settled" for e in _stage(fresh, "review")["events"]), contract,
             "the next read after a write is rebuilt from the new record")
    return {"warmMs": [v["builtMs"] for v in warm], "pushed": sorted(seen), "rebuiltMs": fresh["builtMs"]}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    import tempfile
    base = Path(scratch or tempfile.mkdtemp(prefix="mission-timeline-")) / "mission-timeline"
    base.mkdir(parents=True, exist_ok=True)
    root = base / ("state-" + str(time.time_ns()))
    root.mkdir()
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)  # the bus and the owners' records share this scratch root
    try:
        observed = {CONTRACTS[0]: _honest(root), CONTRACTS[1]: _correction(root), CONTRACTS[2]: _owner_actions(root),
                    CONTRACTS[3]: _one_id(root), CONTRACTS[4]: _push_and_cache(root)}
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    cases = [{"id": identity, "contracts": [identity], "ok": True, "observed": observed[identity]} for identity in CONTRACTS if wants(identity)]
    return {"ok": bool(cases), "cases": cases, "contracts": [row["id"] for row in cases]}
