"""Contracts that the parallel and mission-plan manuals' own checks assert their goal.

Each check is read from its CL source and evaluated with the manual runner's own expect() against the real
neyvia.parallel.state / neyvia.verify.area answer after the real action ran on a scratch root: production Git,
worktrees, run store and connected broker with a finite local session transport (no provider run). Every check must
pass on that goal result and fail on results that miss it (the previous state, a wrong lane, a broken receipt).
"""
from __future__ import annotations

from copy import deepcopy
import os
from pathlib import Path
import subprocess
import sys
import time
import uuid

CONTRACTS = ("parallel.manual.checks-observe-goal", "parallel.manual.resolved-then-conflict", "mission-plan.manual.checks-observe-goal",
             "mission-plan.acceptance.verify-all-parsed")


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def checked(cases: list, identity: str, contract: str, case, *args):
    """Run one contract case and record what it observed; a case that raises leaves its failure on the record and re-raises.
    One that cannot look here (a program that is not on this computer) says so on its row, and the others go on."""
    started = time.perf_counter()
    row = {"id": identity, "contracts": [contract], "ok": False, "observed": None}
    cases.append(row)
    try:
        row["observed"] = case(*args)
        row["ok"] = True
    except Exception as error:  # noqa: BLE001 - the record names the failure before the self-check fails
        row["error"] = str(error)[:600]
        from .self_check import could_not_run
        if not could_not_run(row["error"]):
            raise
    finally:
        row["durationMs"] = round((time.perf_counter() - started) * 1000)
    return row["observed"]


# ---------------------------------------------------------------- parallel

def _idle(service, broker, run_id, seconds=30.0):
    """Wait until every lane's last turn ended, so deliveries start new turns instead of steering a finishing one."""
    from . import neyvia_parallel as owner
    deadline = time.monotonic() + seconds
    while True:
        run = owner.load(service.bus.root, run_id)
        busy = [row["id"] for row in [run["main"], *run["tracks"]] if row["runId"] and broker.get_run(row["runId"])["state"] in owner.ACTIVE]
        if not busy:
            return
        if time.monotonic() > deadline:
            raise TimeoutError("Local session fixture did not finish: " + ", ".join(busy))
        time.sleep(0.02)


def _lane(state, track):
    return next(row for row in state["run"]["tracks"] if row["id"] == track)


def check_parallel(root: Path) -> dict:
    from .manual_check_proof import require
    from . import neyvia_parallel as owner
    from . import neyvia_parallel_git as vcs
    from .proofs_local_session_fixture import service_for
    from .proofs_parallel_outcomes import repository, committed
    identity = "parallel.manual.checks-observe-goal"
    service, broker, _transport = service_for(root / "state")
    repo = repository(root / "repo")
    proven = []

    def call(name, args):
        # The tool's own dispatch target (WorkspaceTools routes neyvia.parallel.* here with no owner approval).
        return owner.call(service, name, args, owner=name == "parallel.start")  # the person starts the run, with its check

    def state(run_id):
        return call("parallel.state", {"run": run_id})

    def prove(key, observed, misses, inputs, results):
        proven.append(require("parallel", "overview", key, observed, misses=misses, inputs=inputs, results=results,
                              root=service.bus.root, tool="neyvia.parallel.state", args={"run": observed["run"]["id"]}))

    try:
        check = subprocess.list2cmdline([sys.executable, "-c", "from pathlib import Path; assert Path('value.txt').read_text().strip() == 'combined'"])
        tracks = [{"id": name, "title": name, "brief": "Write local committed evidence", "agent": "codex"} for name in ("first", "second")]
        inputs = {"repo": str(repo), "goal": "Combine local fixture changes", "tracks": tracks}
        # start: a live run, every lane on its own branch and worktree with a session, in the requested track order
        started = call("parallel.start", {**inputs, "main": {"agent": "codex"}, "checkCommand": check, "allowFinish": True})
        run_id = started["run"]["id"]
        _idle(service, broker, run_id)
        live = state(run_id)
        _require(live["run"]["state"] == "working" and len(live["run"]["tracks"]) == 2, identity, "the fixture run starts")
        failed = deepcopy(live); failed["run"].update(state="failed", error="Parallel start failed", startFailure={"settleable": True})
        sessionless = deepcopy(live); sessionless["run"]["tracks"][1].update(session=None, runId=None, state="starting", checkoutReady=False)
        reordered = deepcopy(live); reordered["run"]["mergeOrder"] = ["second", "first"]
        unchecked = deepcopy(live); unchecked["run"]["main"]["checkoutReady"] = False
        prove("start-observed", live, [failed, sessionless, reordered, unchecked], inputs, {"receipt": started})
        # ask: the worker's question is recorded pending on its lane and delivered to the main agent
        asking = {"run": run_id, "track": "first", "question": "Which value?"}
        asked = call("parallel.ask", asking)
        _idle(service, broker, run_id)
        pending = state(run_id)
        answered_already = deepcopy(pending); _lane(answered_already, "first")["questions"][0]["answer"] = "Already answered"
        undelivered = deepcopy(pending); _lane(undelivered, "first")["questions"][0]["delivery"] = None
        other_lane = deepcopy(pending); other_lane["run"]["tracks"][0]["id"] = "second-copy"
        prove("ask-observed", pending, [live, answered_already, undelivered, other_lane], asking, {"receipt": asked})
        # answer: the pending question carries the main agent's answer, delivered, and the lane goes back to work
        answering = {"run": run_id, "track": "first", "answer": "Use first"}
        answered = call("parallel.answer", answering)
        _idle(service, broker, run_id)
        resolved_question = state(run_id)
        _require(_lane(resolved_question, "first")["state"] == "working", identity, "an answered lane returns to work")
        wrong_answer = deepcopy(resolved_question); _lane(wrong_answer, "first")["questions"][0]["answer"] = "Use second"
        still_asking = deepcopy(resolved_question); _lane(still_asking, "first")["state"] = "asking"
        prove("answer-observed", resolved_question, [pending, wrong_answer, still_asking], answering, {"receipt": answered})
        # done: a clean committed branch is recorded done with its summary and commits beyond base
        committed(_lane(resolved_question, "first")["worktree"], "first")
        committed(_lane(resolved_question, "second")["worktree"], "second")
        finishing = {"run": run_id, "track": "first", "summary": "first changes"}
        done = call("parallel.done", finishing)
        _idle(service, broker, run_id)
        first_done = state(run_id)
        _require(_lane(first_done, "first")["state"] == "done", identity, "the first lane is done while the second still works")
        no_commit = deepcopy(first_done); _lane(no_commit, "first")["commitsAhead"] = 0
        other_summary = deepcopy(first_done); _lane(other_summary, "first")["summary"] = "second changes"
        prove("done-observed", first_done, [resolved_question, no_commit, other_summary], finishing, {"receipt": done})
        # the last done merges in track order: second conflicts with first and the run pauses on it
        call("parallel.done", {"run": run_id, "track": "second", "summary": "second changes"})
        _idle(service, broker, run_id)
        # merge while the conflict is pending: still paused on the conflicting track, its files and both sides kept
        merging = {"run": run_id}
        paused_receipt = call("parallel.merge", merging)
        paused = state(run_id)
        _require(paused["run"]["state"] == "conflict" and paused["run"]["conflict"]["files"] == ["value.txt"], identity, "the fixture conflicts")
        empty_conflict = deepcopy(paused); empty_conflict["run"]["conflict"]["files"] = []
        prove("merge-observed", paused, [first_done, empty_conflict], merging, {"receipt": paused_receipt})
        # resolved: the staged resolution is committed, every track merged and the checks ran on the merge
        folder = Path(paused["run"]["integrationWorktree"])
        (folder / "value.txt").write_text("combined\n"); vcs.git(folder, "add", "value.txt")
        resolved_receipt = call("parallel.resolved", merging)
        _idle(service, broker, run_id)
        ready = state(run_id)
        _require(ready["run"]["state"] == "ready" and ready["run"]["checks"]["passed"], identity, "the resolution passes its checks")
        lingering = deepcopy(ready); lingering["run"]["conflict"] = deepcopy(paused["run"]["conflict"])
        half_merged = deepcopy(ready); half_merged["run"]["tracks"][1].update(state="conflict", mergeResult={"status": "conflict", "files": ["value.txt"]})
        failed_ready = deepcopy(ready); failed_ready["run"]["checks"]["passed"] = False
        prove("resolved-observed", ready, [paused, lingering, half_merged, failed_ready], merging, {"receipt": resolved_receipt})
        # merge with every track merged: the checks rerun on the integration head and the run is ready again
        remerged_receipt = call("parallel.merge", merging)
        remerged = state(run_id)
        prove("merge-observed", remerged, [first_done, half_merged, failed_ready], merging, {"receipt": remerged_receipt})
        # finish: the base branch fast-forwards to exactly the commit the checks passed on
        finished_receipt = call("parallel.finish", merging)
        finished = state(run_id)
        _require(vcs.git(repo, "rev-parse", "HEAD").stdout.strip() == finished["run"]["checks"]["commit"], identity, "base now holds the checked commit")
        base_commit = finished["run"]["baseCommit"]
        stale = deepcopy(finished); stale["run"]["finish"]["commit"] = base_commit
        elsewhere = deepcopy(finished); elsewhere["run"]["finish"]["into"] = "release"
        prove("finish-observed", finished, [remerged, stale, elsewhere], merging, {"receipt": finished_receipt})
        # stop: no lane session is active and nothing was settled away
        stopped_receipt = call("parallel.stop", merging)
        stopped = state(run_id)
        running = deepcopy(stopped); running["run"]["tracks"][0]["liveState"] = "running"
        removed = deepcopy(stopped); removed["run"]["main"]["state"] = "settled"
        prove("stop-observed", stopped, [finished, running, removed], merging, {"receipt": stopped_receipt})
        # settle: every lane settled, every worktree removed, merged branches deleted and the integration branch kept
        settled_receipt = call("parallel.settle", merging)
        settled = state(run_id)
        _require(not (repo / ".neyvia-worktrees" / run_id).exists() and len(vcs.worktrees(repo)) == 1, identity, "settle removed every owned worktree")
        _require(vcs.git(repo, "show-ref", "--verify", "refs/heads/" + settled["run"]["integrationBranch"]).returncode == 0, identity, "the integration branch is retained")
        refused = deepcopy(settled); refused["run"]["receipt"]["tracks"][0].update(status="failed", error="Settle refuses uncommitted work: first")
        dropped = deepcopy(settled); dropped["run"]["receipt"]["keptBranches"] = []
        prove("settle-observed", settled, [stopped, refused, dropped], merging, {"receipt": settled_receipt})
        return {"checks": proven, "run": run_id, "finishedCommit": finished["run"]["finish"]["commit"],
                "receipt": {key: settled["run"]["receipt"][key] for key in ("deletedBranches", "keptBranches", "removed")}}
    finally:
        broker.close(); service.close()


def check_parallel_later_conflict(root: Path) -> dict:
    """parallel.resolved records which conflict it resolved (run.resolutions; a later conflict's resolvedTracks and
    resolvedCommit), so resolved-observed accepts "resolved, then paused on the next track's conflict" and still refuses
    the unresolved pause. Three real worktree branches all rewrite one file: second conflicts with first, then third
    conflicts with the resolution."""
    from .manual_check_proof import require
    from . import neyvia_parallel as owner
    from . import neyvia_parallel_git as vcs
    from .proofs_local_session_fixture import service_for
    from .proofs_parallel_outcomes import repository, committed
    identity = "parallel.manual.resolved-then-conflict"
    service, broker, _transport = service_for(root / "state")
    repo = repository(root / "repo")

    def call(name, args):
        return owner.call(service, name, args, owner=name == "parallel.start")  # the person starts the run, with its check

    try:
        check = subprocess.list2cmdline([sys.executable, "-c", "from pathlib import Path; assert Path('value.txt').read_text().strip() == 'all three'"])
        tracks = [{"id": name, "title": name, "brief": "Write local committed evidence", "agent": "codex"} for name in ("first", "second", "third")]
        started = call("parallel.start", {"repo": str(repo), "goal": "Combine three changes", "tracks": tracks, "main": {"agent": "codex"}, "checkCommand": check})
        run_id = started["run"]["id"]
        _idle(service, broker, run_id)
        live = call("parallel.state", {"run": run_id})
        for name in ("first", "second", "third"):
            committed(_lane(live, name)["worktree"], name)
        for name in ("first", "second", "third"):
            call("parallel.done", {"run": run_id, "track": name, "summary": name + " changes"})
            _idle(service, broker, run_id)
        merging = {"run": run_id}
        paused = call("parallel.state", merging)
        conflict = paused["run"]["conflict"]
        _require(paused["run"]["state"] == "conflict" and conflict["track"] == "second" and conflict["resolvedTracks"] == []
                 and conflict["resolvedCommit"] is None and not paused["run"].get("resolutions"), identity, "the first conflict has nothing resolved before it")
        folder = Path(paused["run"]["integrationWorktree"])
        (folder / "value.txt").write_text("first and second\n"); vcs.git(folder, "add", "value.txt")
        first_receipt = call("parallel.resolved", merging)
        _idle(service, broker, run_id)
        later = call("parallel.state", merging)
        conflict = later["run"]["conflict"]
        resolved = later["run"]["resolutions"]
        merged_second = _lane(later, "second")["mergeResult"]["commit"]
        _require(later["run"]["state"] == "conflict" and conflict["track"] == "third" and conflict["resolvedTracks"] == ["second"]
                 and conflict["resolvedCommit"] == merged_second == resolved[0]["commit"] and resolved[0]["track"] == "second"
                 and resolved[0]["files"] == ["value.txt"] and _lane(later, "second")["state"] == "merged", identity,
                 "the resolution is recorded and the later conflict names the resolved track and the commit it stopped on: " + str(conflict)[:300])
        _require(vcs.git(folder, "rev-parse", "HEAD").stdout.strip() == merged_second, identity, "the integration head is the recorded resolution commit")
        unrecorded = deepcopy(later); unrecorded["run"]["conflict"].update(resolvedTracks=[], resolvedCommit=None); unrecorded["run"].pop("resolutions")
        no_commit = deepcopy(later); no_commit["run"]["conflict"]["resolvedCommit"] = None
        forgotten = deepcopy(later); forgotten["run"]["resolutions"] = []
        proven = [require("parallel", "overview", "resolved-observed", later, misses=[paused, unrecorded, no_commit, forgotten], inputs=merging,
                          results={"receipt": first_receipt}, root=service.bus.root, tool="neyvia.parallel.state", args=merging)]
        # The later conflict resolved too: the run is ready with both resolutions recorded, in order.
        (folder / "value.txt").write_text("all three\n"); vcs.git(folder, "add", "value.txt")
        second_receipt = call("parallel.resolved", merging)
        _idle(service, broker, run_id)
        ready = call("parallel.state", merging)
        _require(ready["run"]["state"] == "ready" and ready["run"]["checks"]["passed"] and ready["run"]["conflict"] is None
                 and [row["track"] for row in ready["run"]["resolutions"]] == ["second", "third"], identity, "both resolutions are kept in order")
        lingering = deepcopy(ready); lingering["run"]["conflict"] = deepcopy(later["run"]["conflict"])
        unlogged = deepcopy(ready); unlogged["run"]["resolutions"] = []
        proven.append(require("parallel", "overview", "resolved-observed", ready, misses=[paused, lingering, unlogged], inputs=merging,
                              results={"receipt": second_receipt}, root=service.bus.root, tool="neyvia.parallel.state", args=merging))
        call("parallel.stop", merging)
        call("parallel.settle", merging)
        return {"checks": proven, "run": run_id, "resolutions": ready["run"]["resolutions"]}
    finally:
        broker.close(); service.close()


# ---------------------------------------------------------------- mission-plan

OLD_MISSION_PLAN_EXPECT = {"op": "schema", "path": "", "schema": {"type": "object", "required": ["area"], "properties": {"area": {
    "type": "object", "required": ["ok", "contracts"], "properties": {"ok": {"const": True}, "contracts": {
        "type": "array", "minItems": 4, "allOf": [{"contains": {"const": name}} for name in
                                                  ("missions.shapeMission", "missions.draftProblems", "missions.createRequest", "missions.planPrompt")]}}}}}}


def check_mission_plan(root: Path) -> dict:
    """The proofs-e-models check reads its own area's real verification row: the area ran, passed, and the four
    mission model contracts it names each passed (runner rows list contracts as {id, status} objects)."""
    from .manual_check_proof import require
    from .neyvia_manuals import expect
    from .neyvia_workspace_tools import WorkspaceTools
    from .proof_verifier import _run_area
    from .durability import atomic_write_json
    identity = "mission-plan.manual.checks-observe-goal"
    service = WorkspaceTools(root / "state")
    try:
        never_ran = service.call("verify.area", {"area": "proofs-e-models"})
        area_root = (root / "proofs-e-models").resolve(); area_root.mkdir(parents=True)
        row = _run_area("proofs-e-models", area_root)  # the production model runner, as the verifier runs it
        _require(row.get("ok") is True, identity, f"the proofs-e-models runner passes: {str(row)[:300]}")
        # Persist the area row the way proof_verifier.run_verification keeps each area's own last run.
        atomic_write_json(Path(service.bus.root) / ".agent_control/proofs/areas/proofs-e-models.json",
                          {**row, "at": "2026-10-15T00:00:00+00:00", "sourceStable": True, "chapters": None})
        observed = service.call("verify.area", {"area": "proofs-e-models"})
        failing = deepcopy(observed); failing["area"]["ok"] = False
        regressed = deepcopy(observed)
        next(c for c in regressed["area"]["contracts"] if c["id"] == "missions.planPrompt")["status"] = "failed"
        missing = deepcopy(observed)
        missing["area"]["contracts"] = [c for c in missing["area"]["contracts"] if c["id"] != "missions.createRequest"]
        foreign = deepcopy(observed); foreign["area"]["area"] = "proofs-e-shell"
        proven = [require("mission-plan", "proofs-e-models", "observed", observed, root=service.bus.root,
                          tool="neyvia.verify.area", args={"area": "proofs-e-models"},
                          misses=[never_ran, failing, regressed, missing, foreign])]
        old_on_real = expect(observed, OLD_MISSION_PLAN_EXPECT, {}, {}, service.bus.root)
        _require(not old_on_real, identity, "the replaced check (bare contract-id strings) could not pass on a real runner row")
        return {"checks": proven, "contracts": len(observed["area"]["contracts"]), "replacedCheckPassedOnRealRow": old_on_real}
    finally:
        close = getattr(service, "close", None)
        if close:
            close()


_PLAN = """# Two-track plan
| Track | Worktree | Backend | Vite |
|---|---|---|---|
| api | api | 8101 | 5101 |
| web | web | 8102 | 5102 |

## §0 Shared
Keep every change small.

## §1 api: service
Build the API.

## §2 web: page
Build the page.
"""

REPORTS = {
    "pass": "Reran the api and web acceptance checks from their worktrees and the integration.\nVERDICT\napi: PASS\nweb: PASS\noverall: PASS\n",
    "fail": "api checks pass; web acceptance fails: the page does not load.\nVERDICT\napi: PASS\nweb: FAIL\noverall: FAIL\n",
    "unparsed": "I looked at both tracks and they seem fine to me.\n",
}


def check_mission_acceptance(root: Path) -> dict:
    """A plan mission's acceptance comes from its verify-all report: the production NightShift launches the verify-all
    task through the production ConnectedBroker, whose codex turn is a real child process answering with a prepared
    report; mission.list parses that reply. Pass -> accepted; fail and unparsed -> needs_owner with the reason."""
    import json
    import shutil
    import tempfile
    from unittest import mock
    from .manual_check_proof import require
    from . import neyvia_missions as missions
    from . import nightshift as n
    from . import neyvia_workspace_tools as w
    from .proofs_orchestra import exchange_broker
    identity = "mission-plan.acceptance.verify-all-parsed"
    state = (root / "state").resolve()
    state.mkdir(parents=True, exist_ok=True)
    # Plan worktrees live outside the repository: plan folders may not be inside the protected live Neyvia tree.
    projects = Path(tempfile.mkdtemp(prefix="mvp-")).resolve()
    broker, transports = exchange_broker(state)
    limits = type("Limits", (), {"listeners": [], "snapshot": lambda self: {"limits": [], "providers": []}})()
    observed = {}
    try:
        with mock.patch.object(w.WorkspaceTools, "broker", lambda self: broker), \
                mock.patch("grant_agent.connected_sessions.live_limits.service_for", lambda _root: limits):
            service = n.NightShift(state, None)
            service.bus.put("nightshift.resources", {"holdAtPlanPercent": None})  # no plan-limit hold on a scratch root
            try:
                for case, report in REPORTS.items():
                    mid = "m-" + case
                    lead = projects / case
                    for track in ("api", "web"):
                        (lead / track / ".git").mkdir(parents=True)
                    (lead / "plan.md").write_text(_PLAN, encoding="utf-8")
                    missions.call(service, "mission.from_plan", {"planPath": str(lead / "plan.md"), "folder": str(lead), "id": mid,
                                                                 "acceptanceChecks": ["The verifier reports overall PASS"], "holdAtPlanPercent": None})
                    verify = mid + ":verify-all"
                    _require("VERDICT\napi: PASS or FAIL\nweb: PASS or FAIL\noverall: PASS or FAIL" in service.get(verify)["prompt"], identity,
                             "the verify-all prompt asks for the closing verdict block naming every planned track")
                    pending = next(row for row in missions.call(service, "mission.list", {})["missions"] if row["id"] == mid)
                    _require(pending["acceptance"] == "pending" and pending["verification"] is None, identity, "a dormant plan mission is pending")
                    # The builds are settled by their owner (their evidence is outside this contract); the verifier then runs for real.
                    with service.connect() as db:
                        db.execute("UPDATE tasks SET status='done',evidence=?,updated=? WHERE id IN (?,?)",
                                   (json.dumps({"type": "file", "verified": True, "note": "settled before verification"}), "2026-10-15T00:00:00Z",
                                    mid + ":api-build", mid + ":web-build"))
                        db.execute("UPDATE missions SET status='running' WHERE id=?", (mid,))
                    (lead / ".fixture-reply.txt").write_text(report, encoding="utf-8")
                    service.start([verify])
                    deadline = time.monotonic() + 60
                    while service.get(verify)["status"] in {"waiting", "running"}:
                        if time.monotonic() > deadline:
                            raise TimeoutError("verify-all did not finish: " + str(service.get(verify)))
                        time.sleep(0.05)
                    task = service.get(verify)
                    run = broker.get_run(task["runId"])
                    _require(run["state"] == "completed" and any(call[2] == task["runId"] and "VERDICT" in call[1] for call in transports["codex"].calls),
                             identity, "the verify-all prompt reached the codex fixture through the broker and its turn completed")
                    listed = missions.call(service, "mission.list", {})
                    row = next(item for item in listed["missions"] if item["id"] == mid)
                    observed[case] = {"listing": listed, "row": row, "task": task}
                    again = next(item for item in missions.call(service, "mission.list", {})["missions"] if item["id"] == mid)
                    _require(again["verification"] == row["verification"], identity, "the parsed verdict is kept for the run, not re-guessed")
                # The morning recap puts a mission its verifier did not pass under "needs you", with the reason.
                from .nightshift_recap import build as recap
                night = recap(service, {"transcripts": False})
                flagged = {row["id"]: row for row in night["needsYou"] if row["kind"] == "mission"}
                _require(set(flagged) == {"m-fail", "m-unparsed"} and "web" in flagged["m-fail"]["why"]
                         and {row["id"]: row["acceptance"] for row in night["missions"]}.get("m-pass") == "accepted", identity,
                         "the recap lists exactly the missions the verifier did not pass, naming why: " + json.dumps(night["needsYou"])[:400])
            finally:
                service.close()
        ok, fail, unparsed = observed["pass"]["row"], observed["fail"]["row"], observed["unparsed"]["row"]
        _require(ok["acceptance"] == "accepted" and ok["verification"]["verdict"] == "pass" and ok["verification"]["tracks"] == {"api": "PASS", "web": "PASS"}
                 and ok["verification"]["source"]["runId"] == observed["pass"]["task"]["runId"] and ok["executionStatus"] == "finished",
                 identity, "a PASS report accepts the mission, naming the run it read: " + json.dumps(ok["verification"])[:400])
        _require(fail["acceptance"] == "needs_owner" and fail["verification"]["verdict"] == "fail" and fail["verification"]["tracks"]["web"] == "FAIL"
                 and "web" in fail["verification"]["reason"], identity, "a FAIL report needs the owner, naming the failing track: " + json.dumps(fail["verification"])[:400])
        _require(unparsed["acceptance"] == "needs_owner" and unparsed["verification"]["verdict"] == "unparsed"
                 and unparsed["verification"]["missing"] == ["api", "web"] and "overall" in unparsed["verification"]["reason"],
                 identity, "a report without verdicts is unparsed and needs the owner: " + json.dumps(unparsed["verification"])[:400])
        # The manual's check: passes on the accepted mission, fails on every other outcome of the same real runs.
        passing = observed["pass"]["listing"]
        other = deepcopy(passing); other["missions"] = [dict(row, id="m-other") if row["id"] == "m-pass" else row for row in other["missions"]]
        before = deepcopy(passing); before["missions"] = [dict(row, acceptance="pending", verification=None) if row["id"] == "m-pass" else row for row in before["missions"]]
        overall_only = deepcopy(passing)
        target = next(row for row in overall_only["missions"] if row["id"] == "m-pass")
        target["verification"]["tracks"]["web"] = "FAIL"
        swapped = lambda case: dict(passing, missions=[dict(observed[case]["row"], id="m-pass") if row["id"] == "m-pass" else row for row in passing["missions"]])  # noqa: E731
        proven = [require("mission-plan", "orchestration", "verify-all-pass", passing, inputs={"id": "m-pass"}, root=state, tool="neyvia.mission.list", args={},
                          misses=[swapped("fail"), swapped("unparsed"), other, before, overall_only])]
        return {"checks": proven, "verdicts": {case: observed[case]["row"]["verification"]["verdict"] for case in observed},
                "acceptance": {case: observed[case]["row"]["acceptance"] for case in observed},
                "boundary": "Production NightShift, mission store, from_plan compiler and ConnectedBroker; the codex turn is a child process "
                            "(proofs_orchestra.ExchangeTransport) replying with a prepared report. Builder tasks are marked done directly."}
    finally:
        broker.close()
        shutil.rmtree(projects, ignore_errors=True)


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-manual-checks-parallel-")) / "mcp").resolve()  # short: Git worktree metadata paths are length-bound on Windows
    base.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    cases = []
    try:
        for contract, case in (("parallel.manual.checks-observe-goal", check_parallel),
                               ("parallel.manual.resolved-then-conflict", check_parallel_later_conflict),
                               ("mission-plan.manual.checks-observe-goal", check_mission_plan),
                               ("mission-plan.acceptance.verify-all-parsed", check_mission_acceptance)):
            if not wants(contract):
                continue
            root = base / uuid.uuid4().hex[:8]
            root.mkdir(parents=True)
            os.environ["NEYVIA_UI_STATE_ROOT"] = str(root / "state")
            try:
                checked(cases, contract, contract, case, root)
            except Exception:  # noqa: BLE001 - recorded on the case row; later contracts still run
                pass
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": [case["id"] for case in cases if case["ok"]],
            "boundary": "Production parallel Git/worktree/run store and broker with a finite local session transport; "
                        "the production proofs-e-models runner and verify.area reader. No provider run."}
