"""Nightly self-improvement policy contracts (plan 36 B6): the owner's policy for the RSI loop, off by default.

Checked on scratch roots with the real rsi_policy, rsi_loop, NightShift, memory store and What's running reader, reusing
the self-improvement fixtures of proofs_nightshift_loop (a scratch git checkout with its own stub contract runner, the
broker, plan limits and LAYA stubbed, Night Shift's thread launches captured so the proof runs them inline). The policy's
clock is the one seam moved forward (``rsi_policy._clock``) so a night and a watch cadence pass in seconds.
"""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
import time
import types
import uuid
from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from unittest import mock

from .proofs_nightshift_loop import _git, _loop_root, _refused, _require, _run_launches, _service

CONTRACTS = ("rsi.policy.off-by-default", "rsi.policy.nightly-dormant-builds", "rsi.policy.watch-cadence",
             "rsi.policy.memory-records", "rsi.policy.off-stops-runs", "rsi.policy.switch-row", "rsi.policy.manual-checks")
STUB_CONTRACTS = ["stub.notes.needs-fix", "stub.other"]


@contextmanager
def _world(base, name):
    """A scratch Neyvia-like checkout with a stub proof area, its own worktrees folder, a real Night Shift and the
    workspace service whose follow-up timer would call rsi_policy.tick; the policy's clock is controllable."""
    from . import rsi_policy as P
    from . import nightshift_repair  # noqa: F401 - imported before REPO is patched (see proofs_nightshift_loop)
    from .neyvia_workspace_tools import workspace_for
    root = _loop_root(base, name)
    (root / "config" / "proofs" / "stub.json").write_text(json.dumps({"area": "stub", "contracts": [
        {"id": "stub.notes.needs-fix", "claim": "notes.txt says FIXED", "phase": "post"}, {"id": "stub.other", "claim": "other", "phase": "post"}]}), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "stub area")
    previous = os.environ.get("NEYVIA_RSI_WORKTREES")
    os.environ["NEYVIA_RSI_WORKTREES"] = str(base / (name + "-wt"))
    clock = {"now": P._clock()}
    try:
        with _service(root) as (service, broker, launched, laya), \
                mock.patch("grant_agent.nightshift_contracts.REPO", root), mock.patch("grant_agent.nightshift_repair.REPO", root), \
                mock.patch.object(P, "_clock", lambda: clock["now"]):
            world = types.SimpleNamespace(root=root, night=service, broker=broker, launched=launched, laya=laya, clock=clock,
                                          workspace=workspace_for(root))
            yield world
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_RSI_WORKTREES", None)
        else:
            os.environ["NEYVIA_RSI_WORKTREES"] = previous


def _tool(workspace, name, args=None):
    """The neyvia.* tool exactly as the registry dispatches it (WorkspaceTools' own routing; the proof-contract wrapper
    around every call reads the compiled manual catalog and is proven by its own area)."""
    return workspace._call_unchecked(name, args or {})


def _policy_launches(world):
    return [row for row in world.launched if row[0].startswith("rsi-policy-")]


def _run_policy_launches(world):
    """Run what tick handed to Night Shift (its threads run inline here); returns the run records."""
    out = []
    for row in _policy_launches(world):
        world.launched.remove(row)
        out.append(row[1](*row[2]))
    return out


def _needs_review(world, identity="t1"):
    """A Night Shift task whose contracts failed: the weakness the loop can build (area stub, its contract)."""
    world.night.create({"id": identity, "prompt": "x", "folder": str(world.root), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write",
                        "completionEvidence": {"type": "contracts", "area": "stub", "contracts": ["stub.notes.needs-fix"]}})
    world.night.needs_review(identity, "Completion evidence rejected: Contracts failed: stub.notes.needs-fix")


# ---------------------------------------------------------------- cases

def _off_by_default(base):
    from . import rsi_policy as P
    identity = "rsi.policy.off-by-default"
    with _world(base, "off") as world:
        _needs_review(world)  # a buildable weakness exists: still nothing may run
        fresh = _tool(world.workspace, "rsi.policy")
        _require(fresh["enabled"] is False and fresh["scheduled"] is False and fresh["nextRunAt"] is None and fresh["revision"] == 0
                 and fresh["changedBy"] == "default" and fresh["schema"] == P.SCHEMA, identity, "a fresh PC has the policy off with nothing scheduled: " + str(fresh)[:300])
        world.clock["now"] = world.clock["now"] + timedelta(days=3)
        _require(P.tick(world.workspace, night=world.night) is None and not _policy_launches(world), identity,
                 "while off, the follow-up timer's tick schedules nothing and hands nothing to Night Shift, even days later")
        _require(not (P._base(world.root) / "schedule.json").exists(), identity, "no schedule is written while off")
        asked = P.set_policy(world.workspace, {"enabled": True}, person=False)
        _require(asked["ok"] is False and asked["status"] == "approval_required" and asked["approvalId"] and asked["policy"]["enabled"] is False, identity,
                 "an agent cannot turn it on: the owner is asked (approval_required) and it stays off")
        _require(P.tick(world.workspace, night=world.night) is None and not _policy_launches(world), identity, "an unanswered request schedules nothing")
        _refused(identity, "a time that is not HH:MM is refused", P.set_policy, world.workspace, {"enabled": True, "nightlyAt": "25:00"}, person=True)
        _refused(identity, "an unknown field is refused", P.set_policy, world.workspace, {"autoArm": True}, person=True)
        _refused(identity, "a stale revision is refused", P.set_policy, world.workspace, {"enabled": True, "expectedRevision": 7}, person=True)
        from . import rsi_loop as L
        _require(L.candidates(world.root) == [] and not [t for t in world.night.tasks() if t["id"].startswith("rsi-")], identity,
                 "nothing was observed into candidates or tasks")
        return {"policy": {key: fresh[key] for key in ("enabled", "scheduled", "nextRunAt", "revision")}, "agentAsked": asked["status"]}


def _nightly_dormant(base):
    from . import rsi_loop as L
    from . import rsi_policy as P
    identity = "rsi.policy.nightly-dormant-builds"
    with _world(base, "nightly") as world:
        _needs_review(world)
        turned = P.set_policy(world.workspace, {"enabled": True, "nightlyAt": "03:00"}, person=True)
        policy = turned["policy"]
        expected = P._iso(P.next_nightly(policy, world.clock["now"]))
        _require(turned["ok"] and policy["enabled"] and policy["changedBy"] == "owner" and policy["revision"] == 1 and policy["nextRunAt"] == expected, identity,
                 "the owner's click turns it on and schedules the next 03:00 local: " + str(policy.get("nextRunAt")) + " vs " + str(expected))
        delay = P.tick(world.workspace, night=world.night)
        _require(isinstance(delay, float) and 0 < delay <= 24 * 3600 + 60 and not _policy_launches(world), identity,
                 "before 03:00 the tick only says when to wake: " + str(delay))
        world.clock["now"] = P._parse(policy["nextRunAt"]) + timedelta(minutes=1)
        P.tick(world.workspace, night=world.night)
        P.tick(world.workspace, night=world.night)  # a second tick while the first run is claimed starts nothing more
        launches = _policy_launches(world)
        _require([row[0] for row in launches] == ["rsi-policy-nightly"], identity, "at 03:00 one nightly run goes to Night Shift's workers: " + str([r[0] for r in launches]))
        claimed = P.view(world.root)
        _require(claimed["running"] and claimed["nextRunAt"] == P._iso(P.next_nightly(policy, world.clock["now"])), identity,
                 "the run is claimed and the next night is scheduled before it starts")
        record = _run_policy_launches(world)[0]
        _require(record["ok"] and record["observed"] >= 1 and len(record["buildable"]) == 1 and len(record["proposed"]) == 1
                 and record["proposed"][0]["kind"] == "repair" and not record["errors"], identity, "the run observed and proposed the buildable weakness: " + str(record)[:400])
        built = record["built"]
        _require(len(built) == 1 and built[0]["armed"] is False and built[0]["status"] == "waiting", identity, "its build is prepared dormant")
        task = world.night.get(built[0]["taskId"])
        candidate = L.get(world.root, record["proposed"][0]["candidateId"])
        _require(task["status"] == "waiting" and task["armed"] is False and task["folder"] == candidate["isolation"]["path"] != str(world.root)
                 and task["completionEvidence"]["contracts"] == ["stub.notes.needs-fix"] and candidate["state"] == "building", identity,
                 "the Night Shift task waits unarmed in the isolated worktree with the contracts as its evidence")
        world.night.dispatch()
        _require(not [row for row in world.launched if row[0] == "nightshift-" + task["id"]] and world.night.get(task["id"])["status"] == "waiting", identity,
                 "Night Shift's dispatcher never starts the dormant build: only the owner's start arms it")
        # the next night: the same weakness replays its candidate and nothing is built twice
        world.clock["now"] = P._parse(P.view(world.root)["nextRunAt"]) + timedelta(minutes=1)
        P.tick(world.workspace, night=world.night)
        second = _run_policy_launches(world)
        _require(len(second) == 1 and second[0]["proposed"][0]["replayed"] and second[0]["built"] == [] and
                 len([t for t in world.night.tasks() if t["id"].startswith("rsi-")]) == 1, identity, "the next night replays the proposal and builds nothing twice")
        after = P.view(world.root)
        runs = (P._base(world.root) / "policy-runs.jsonl").read_text(encoding="utf-8").splitlines()
        _require(after["runs"] == 2 and after["lastRun"]["runId"] == second[0]["runId"] and len(runs) == 2 and after["running"] is None, identity,
                 "each run is recorded (last run, run count, receipts) and released")
        # The follow-up timer's own loop (WorkspaceTools._timers, the scheduler behind reminders and auto-archive) runs the
        # tick: a due night reaches Night Shift without anyone calling tick, through the live Night Shift service.
        from . import nightshift as n
        world.clock["now"] = P._parse(after["nextRunAt"]) + timedelta(minutes=1)
        with mock.patch.dict(n._services, {str(world.night.root): world.night}):
            world.workspace.start_timers()
            deadline = time.monotonic() + 15
            while not _policy_launches(world) and time.monotonic() < deadline:
                time.sleep(.05)
            world.workspace.close()
        _require([row[0] for row in _policy_launches(world)] == ["rsi-policy-nightly"], identity,
                 "the follow-up timer hands the due night to Night Shift by itself: " + str([row[0] for row in world.launched]))
        world.launched.clear()
        return {"proposed": record["proposed"][0]["candidateId"], "task": task["id"], "armed": task["armed"], "nights": 3, "timer": "follow-up timer"}


_WATCH = {}


def _watch_scenario(base):
    """A candidate the loop promoted for real (build → Night Shift verifies → LAYA keeps → promote), then the policy's
    cadence watches it twice: once fine, then a regression rolls it back. Shared by the watch and memory contracts."""
    if str(base) in _WATCH:
        return _WATCH[str(base)]
    from . import rsi_loop as L
    from . import rsi_policy as P
    from .cue_memory import MemoryContext, agent_context
    from .memory_recall import recall
    identity = "rsi.policy.watch-cadence"
    out = {}
    with _world(base, "watch") as world:
        root = world.root
        weakness = {"id": "wk-policy", "kind": "contracts", "title": "notes must say FIXED", "detail": "stub.notes.needs-fix fails", "area": "stub",
                    "contracts": list(STUB_CONTRACTS), "score": .7, "folder": str(root)}
        candidate = L.propose(world.night, {"weakness": weakness})["candidate"]
        built = L.build(world.night, {"candidateId": candidate["id"], "harness": "codex", "start": True})  # the owner's start
        worktree = Path(built["candidate"]["isolation"]["path"])
        _run_launches(world.night, world.launched)
        (worktree / "notes.txt").write_text("baseline\nFIXED\n", encoding="utf-8")
        world.night.finish_run(world.broker.finish(world.night.get(built["task"]["id"])["runId"], "completed"))
        hook = [row for row in world.launched if row[0].startswith("rsi-loop-")][-1]
        hook[1](*hook[2])
        promoted = L.get(root, candidate["id"])
        _require(promoted["state"] == "watched" and len(promoted["watches"]) == 1 and "FIXED" in (root / "notes.txt").read_text(encoding="utf-8"), identity,
                 "the loop promoted the candidate and watched it once")
        turned = P.set_policy(world.workspace, {"enabled": True, "watchEveryHours": 6}, person=True)
        _require(turned["policy"]["watchEveryHours"] == 6 and [row["id"] for row in turned["policy"]["watching"]] == [candidate["id"]], identity,
                 "the policy lists the promoted change it watches")
        now = world.clock["now"]
        P.tick(world.workspace, night=world.night)
        _require(not [row for row in _policy_launches(world) if row[0] == "rsi-policy-watch"], identity, "a change watched just now is not due")
        next_watch = P._parse(P.view(root)["nextWatchAt"])
        _require(next_watch and timedelta(hours=5, minutes=50) <= next_watch - now <= timedelta(hours=6, minutes=10), identity,
                 "the next watch is the cadence after the last one: " + str(P.view(root)["nextWatchAt"]))
        world.clock["now"] = now + timedelta(hours=7)
        P.tick(world.workspace, night=world.night)
        records = [row for row in _run_policy_launches(world) if row.get("kind") == "watch"]
        first = L.get(root, candidate["id"])
        _require(len(records) == 1 and records[0]["results"] == [{"id": candidate["id"], "state": "watched", "ok": True, "rolledBack": False, "reason": None}]
                 and len(first["watches"]) == 2 and first["watches"][-1]["label"] == "cadence" and first["watches"][-1]["ok"], identity,
                 "on the cadence the contracts run again on the live tree and pass: " + str(records)[:300])
        (root / "FAIL-CONTRACTS").write_text("stub.other\n", encoding="utf-8")  # a later change on the live tree breaks a contract
        world.clock["now"] = now + timedelta(hours=14)
        P.tick(world.workspace, night=world.night)
        records = [row for row in _run_policy_launches(world) if row.get("kind") == "watch"]
        rolled = L.get(root, candidate["id"])
        _require(len(records) == 1 and records[0]["results"][0]["rolledBack"] and rolled["state"] == "rolled_back" and rolled["rolledBackBy"] == "loop"
                 and rolled["revertClean"] and len(rolled["watches"]) == 3 and "FIXED" not in (root / "notes.txt").read_text(encoding="utf-8"), identity,
                 "the next cadence watch sees the regression and rolls the patch back off the live tree")
        (root / "FAIL-CONTRACTS").unlink()
        world.clock["now"] = now + timedelta(hours=30)
        P.tick(world.workspace, night=world.night)
        _require(not [row for row in _policy_launches(world) if row[0] == "rsi-policy-watch"] and P.view(root)["watching"] == [], identity,
                 "a rolled-back change is no longer watched")
        out["watch"] = {"candidate": candidate["id"], "watches": [row["label"] for row in rolled["watches"]], "state": rolled["state"]}
        # memory: the promotion and the roll back are records later chats recall
        memories = {row["event"]: row for row in rolled.get("memories") or []}
        chat = agent_context(MemoryContext(root, "Paul", root, channel="provider"))
        asked = recall(chat, {"intent": "what did the self-improvement loop change here"}, budget=1024, destination="provider")
        by_file = recall(chat, {"intent": "tidy the notes", "files": ["notes.txt"]}, budget=1024, destination="provider")
        other = root / "elsewhere"
        other.mkdir(exist_ok=True)
        subprocess.run(["git", "init", "-q", str(other)], check=True, capture_output=True, timeout=60)  # memory follows the repository
        elsewhere = recall(agent_context(MemoryContext(root, "Paul", other, channel="provider")), {"intent": "what did the self-improvement loop change here"},
                           budget=1024, destination="provider")
        unrelated = recall(chat, {"intent": "bake bread"}, budget=1024, destination="provider")
        out["memory"] = {"memories": memories, "asked": asked, "byFile": by_file, "elsewhere": elsewhere, "unrelated": unrelated}
        # no signed-in owner: the memory is not written and says why; the candidate is untouched
        orphan = L._save(root, {"id": "cand-orphan", "kind": "repair", "title": "orphan", "contracts": ["stub.other"], "area": "stub", "files": ["notes.txt"]}, "rolled_back")
        signed_in, world.workspace.backend = world.workspace.backend, None
        try:
            missing = L._remember(types.SimpleNamespace(root=world.night.root, backend=None), orphan, "rolled_back")
        finally:
            world.workspace.backend = signed_in
        out["orphan"] = missing
    _WATCH[str(base)] = out
    return out


def _watch_cadence(base):
    return _watch_scenario(base)["watch"]


def _memory_records(base):
    identity = "rsi.policy.memory-records"
    out = _watch_scenario(base)
    memories, asked, by_file = out["memory"]["memories"], out["memory"]["asked"], out["memory"]["byFile"]
    promoted, rolled = memories.get("promoted") or {}, memories.get("rolled_back") or {}
    _require(promoted.get("written") and promoted["status"] == "active" and promoted["kind"] == "fact"
             and rolled.get("written") and rolled["status"] == "active" and rolled["kind"] == "pitfall", identity,
             "the promotion (a fact) and the roll back (a pitfall) were each written as active memory records: " + str(memories)[:400])
    ids = {row["id"] for row in asked["selected"]}
    _require({promoted["id"], rolled["id"]} <= ids and "Self-improvement promoted" in asked["section"] and "rolled back" in asked["section"]
             and "regression" in asked["section"].lower(), identity, "a later chat asking about self-improvement recalls both, with the roll back's reason")
    _require({promoted["id"], rolled["id"]} <= {row["id"] for row in by_file["selected"]}, identity, "a later chat touching the changed file recalls them by that file")
    _require(not out["memory"]["elsewhere"]["selected"] and not out["memory"]["unrelated"]["selected"], identity,
             "another project's chat, or an unrelated question, recalls nothing from them")
    orphan = out["orphan"]
    _require(orphan["state"] == "rolled_back" and orphan["memories"][-1]["written"] is False and "owner" in orphan["memories"][-1]["error"], identity,
             "without a signed-in owner nothing is written, the reason is kept and the candidate's state is untouched")
    return {"promoted": promoted["id"], "rolledBack": rolled["id"], "recalled": sorted(ids), "tokens": asked["tokens"]}


def _off_stops(base):
    from . import rsi_loop as L
    from . import rsi_policy as P
    identity = "rsi.policy.off-stops-runs"
    with _world(base, "stop") as world:
        _needs_review(world)
        # a promoted change whose watch is overdue, so both kinds of run are due
        L._save(world.root, {"id": "cand-overdue", "kind": "repair", "title": "overdue", "contracts": ["stub.other"], "area": "stub",
                             "promotedAt": "2026-01-01T00:00:00Z", "lastWatch": {"at": "2026-01-01T00:00:00Z", "ok": True}, "watches": []}, "watched")
        P.set_policy(world.workspace, {"enabled": True}, person=True)
        world.clock["now"] = P._parse(P.view(world.root)["nextRunAt"]) + timedelta(minutes=1)
        P.tick(world.workspace, night=world.night)
        _require(sorted(row[0] for row in _policy_launches(world)) == ["rsi-policy-nightly", "rsi-policy-watch"], identity, "while on, both are due and handed over")
        off = P.set_policy(world.workspace, {"enabled": False}, person=False)  # an agent may always turn it off
        _require(off["ok"] and off["policy"]["enabled"] is False and off["policy"]["changedBy"] == "agent" and off["policy"]["nextRunAt"] is None
                 and off["policy"]["scheduled"] is False, identity, "turning it off needs no approval and clears the schedule")
        records = {row["kind"]: row for row in _run_policy_launches(world)}
        _require(records["nightly"].get("skipped") and records["nightly"]["proposed"] == [] and records["nightly"]["observed"] == 0, identity,
                 "a run handed over just before it was turned off does nothing")
        _require(records["watch"].get("stopped") and records["watch"]["results"] == [] and len(L.get(world.root, "cand-overdue").get("watches") or []) == 0, identity,
                 "a watch handed over just before does not run either")
        _require(L.candidates(world.root, states=("proposed", "building")) == [], identity, "no candidate was proposed or built")
        for days in (1, 2, 30):
            world.clock["now"] = world.clock["now"] + timedelta(days=days)
            _require(P.tick(world.workspace, night=world.night) is None and not _policy_launches(world), identity, f"{days} days later nothing runs")
        return {"skipped": records["nightly"]["reason"], "watchStopped": records["watch"]["stopped"]}


def _switch_row(base):
    from . import agents_switched_on as S
    from . import rsi_policy as P
    from .neyvia_sidebar_cleanup import PERSON_ACTION
    identity = "rsi.policy.switch-row"
    with _world(base, "switch") as world:
        workspace = world.workspace

        def row():
            listed = _tool(workspace, "agents.switched_on")
            return next((item for item in listed["items"] if item["id"] == "switch:rsi-nightly"), None)

        first = row()
        _require(first and first["on"] is False and first["group"] == "switches" and first["control"] == {"op": "on", "label": "Turn on", "by": "service"}
                 and "Off" in first["what"], identity, "the switch is listed off by default with Turn on: " + str(first)[:300])
        asked = S.switch(workspace, "switch:rsi-nightly", True)
        _require(asked["result"]["status"] == "approval_required" and asked["on"] is False and P.read(world.root)["enabled"] is False, identity,
                 "an agent's Turn on asks the owner and leaves it off")
        workspace.approve(asked["result"]["approvalId"])
        approved = S.switch(workspace, "switch:rsi-nightly", True)
        _require(approved["on"] is True and P.read(world.root)["changedBy"] == "owner-approved", identity, "after the owner approves that exact change it turns on")
        shown = row()
        _require(shown["on"] and shown["control"] == {"op": "off", "label": "Turn off", "by": "service"} and "Every night at 03:00" in shown["what"]
                 and "Next run" in shown["detail"], identity, "on, the row says what it does, when it runs next, and offers Turn off: " + str(shown)[:300])
        stopped = S.switch(workspace, "switch:rsi-nightly", False)
        _require(stopped["on"] is False and P.read(world.root)["enabled"] is False and P.tick(workspace, night=world.night) is None, identity,
                 "Turn off in Switched on turns the policy off and nothing is scheduled")
        token = PERSON_ACTION.set(True)
        try:
            clicked = S.switch(workspace, "switch:rsi-nightly", True)
        finally:
            PERSON_ACTION.reset(token)
        _require(clicked["on"] is True and P.read(world.root)["changedBy"] == "owner", identity, "the person's own click turns it on without a prompt")
        return {"off": first["state"], "approved": approved["on"], "detail": shown["detail"], "personClick": clicked["on"]}


def _manual_checks(base):
    from . import agents_switched_on as S
    from . import rsi_policy as P
    from .manual_check_proof import require
    with _world(base, "manual") as world:
        rows = []
        turned = P.set_policy(world.workspace, {"enabled": True}, person=True)
        on_view = _tool(world.workspace, "rsi.policy")
        rows.append(require("nightshift-loop", "overview", "policy-on", on_view, results={"set": turned}, tool="neyvia.rsi.policy", args={},
                            misses=[{**on_view, "enabled": False}, {**on_view, "nextRunAt": None, "scheduled": False}, {**on_view, "revision": 0},
                                    {**on_view, "changedBy": "agent"}]))
        listed = S.switched_on(world.workspace)
        flipped = [{**item, "on": False, "control": {"op": "on", "label": "Turn on", "by": "service"}} if item["id"] == "switch:rsi-nightly" else item for item in listed["items"]]
        rows.append(require("nightshift-loop", "overview", "switch-shown", listed, results={"set": turned}, tool="neyvia.agents.switched_on", args={},
                            misses=[{**listed, "items": flipped}, {**listed, "items": [item for item in listed["items"] if item["id"] != "switch:rsi-nightly"]}]))
        # an agent running nightly-on gets approval_required: the check fails on that real reply, it never passes on an unchanged policy
        P.set_policy(world.workspace, {"enabled": False}, person=True)
        refused = P.set_policy(world.workspace, {"enabled": True}, person=False)
        from .manual_check_proof import evaluate
        _require(not evaluate("nightshift-loop", "overview", "policy-on", _tool(world.workspace, "rsi.policy"), results={"set": refused})["passed"],
                 "rsi.policy.manual-checks", "policy-on fails when the owner was only asked")
        off = P.set_policy(world.workspace, {"enabled": False, "nightlyAt": "02:00"}, person=False)
        off_view = _tool(world.workspace, "rsi.policy")
        rows.append(require("nightshift-loop", "overview", "policy-off", off_view, results={"set": off}, tool="neyvia.rsi.policy", args={},
                            misses=[{**off_view, "enabled": True}, {**off_view, "nextRunAt": "2026-10-16T01:00:00Z", "scheduled": True},
                                    {**off_view, "revision": off_view["revision"] - 1}]))
        return {"checks": rows}


# ---------------------------------------------------------------- entry

def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-rsi-policy-")) / ("rp-" + uuid.uuid4().hex[:6])).resolve()
    base.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    cases = []
    try:
        for name, contract, fn in (("off-by-default", "rsi.policy.off-by-default", lambda: _with_root(base / "off", _off_by_default, base)),
                                   ("nightly", "rsi.policy.nightly-dormant-builds", lambda: _with_root(base / "nightly", _nightly_dormant, base)),
                                   ("watch", "rsi.policy.watch-cadence", lambda: _with_root(base / "watch", _watch_cadence, base)),
                                   ("memory", "rsi.policy.memory-records", lambda: _with_root(base / "watch", _memory_records, base)),
                                   ("off-stops", "rsi.policy.off-stops-runs", lambda: _with_root(base / "stop", _off_stops, base)),
                                   ("switch-row", "rsi.policy.switch-row", lambda: _with_root(base / "switch", _switch_row, base)),
                                   ("manual-checks", "rsi.policy.manual-checks", lambda: _with_root(base / "manual", _manual_checks, base))):
            if wants(contract):
                started = time.monotonic()
                observed = fn()
                cases.append({"id": "rsi-policy." + name, "contracts": [contract], "ok": True, "observed": observed,
                              "seconds": round(time.monotonic() - started, 2)})
    finally:
        _WATCH.pop(str(base), None)
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]})}


def _with_root(root, fn, base):
    root.mkdir(parents=True, exist_ok=True)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    return fn(base)
