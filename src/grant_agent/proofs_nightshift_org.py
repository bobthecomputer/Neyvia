"""Self-check for Night Shift's scheduler, night review, initiative, colleagues, recipes and the planner (ideas 10, 17, 18, 19, 23, 24).

Each case drives the real Night Shift board (nightshift.NightShift) on a scratch state root with the Night Shift loop
proof's stand-in broker (proofs_nightshift_loop._service): launches run inline, no model is called, nothing leaves the
scratch folder. Plan windows, free memory and free disk are the seams a case replaces, each named where it is."""
from __future__ import annotations

import json
import os
import tempfile
import types
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from .proofs_nightshift_loop import _git, _require, _run_launches, _service, _spawned, _with_root

CONTRACTS = ("nightshift.org.machine-admission", "nightshift.org.plan-reset-resume", "nightshift.org.night-review",
             "nightshift.org.initiative", "nightshift.org.colleagues", "nightshift.org.recipes", "nightshift.org.colleague-context-scope",
             "nightshift.org.claude-unknown-paces", "nightshift.org.chat-cards", "nightshift.org.initiative-chats", "nightshift.org.planner-model-steps")
ROOMY = {"freeRamGb": 12.0, "totalRamGb": 31.3, "commitFreeGb": 30.0, "commitLimitGb": 62.6, "pagefileGb": 31.3,
         "at": "2026-11-02T03:00:00Z", "source": "proof"}


def _iso(delta_seconds=0):
    return (datetime.now(timezone.utc) + timedelta(seconds=delta_seconds)).isoformat(timespec="seconds").replace("+00:00", "Z")


def _project(root, name="project"):
    folder = root / name
    folder.mkdir(parents=True, exist_ok=True)
    _git(folder, "init", "-q")  # its own repository: Night Shift locks and colleagues key on the repository
    return folder


def _task(service, identity, folder, **extra):
    return service.create({"id": identity, "prompt": "Do the thing.", "folder": str(folder), "owner": "Codex", "harness": "codex",
                           "permissionMode": "workspace-write", **extra})


# ---------------------------------------------------------------- 17: machine headroom and heavy slots

def _machine(base):
    from . import nightshift_resources as res
    identity = "nightshift.org.machine-admission"
    root = base / "machine"
    project, other = _project(root), _project(root, "other")
    reading = {"value": {**ROOMY, "commitFreeGb": 6.0}}
    slots = root / "heavy-slots"
    slots.mkdir()
    real = res.memory_reading()
    _require(real is None or {"freeRamGb", "commitFreeGb", "pagefileGb", "at"} <= set(real), identity, "the real reading names RAM, commit, pagefile and its time")
    _require(real is None or os.name != "nt" or (real["source"].startswith("GetPerformanceInfo") and real["commitFreeGb"] <= real["commitLimitGb"]
             and abs(real["commitLimitGb"] - real["commitUsedGb"] - real["commitFreeGb"]) <= 0.2), identity,
             "on Windows commit headroom is the system's (CommitLimit - CommitTotal), not this process's paging limit")
    with mock.patch.object(res, "memory_reading", lambda: reading["value"]), _service(root) as (service, broker, launched, _laya):
        _require(res.DEFAULTS["minFreeCommitGb"] == 4 and res.DEFAULTS["heavySlots"] == 3, identity, "defaults: 4 GB commit floor, three heavy slots")
        service.resources.update({"heavySlotDir": str(slots)})
        _task(service, "heavy-1", project, heavy=True, title="Build the web app")
        service.start(["heavy-1"])
        held = service.get("heavy-1")
        _require(_run_launches(service, launched) == [] and held["status"] == "waiting" and held["armed"], identity, "a heavy task below commit floor + 4 GB waits, armed")
        _require(held["reason"].startswith("Waiting for memory: 6.0 GB is free") and "a heavy task like this starts only above 8 GB" in held["reason"], identity,
                 "the reason says the measured commit and what a heavy task needs: " + held["reason"])
        _require("memory-recheck" in service.resources.timers, identity, "a memory recheck timer is set")
        reading["value"] = None
        service.dispatch()
        _require("cannot be read" in service.get("heavy-1")["reason"], identity, "an unreadable memory reading holds and says so")
        reading["value"] = dict(ROOMY)
        for name in ("heavy-1", "heavy-2", "heavy-3"):
            (slots / name).mkdir()
        service.dispatch()
        reason = service.get("heavy-1")["reason"]
        _require(_run_launches(service, launched) == [] and reason.startswith("Waits its turn: 3 heavy tasks are already running, all of them outside this list."),
                 identity, "all three heavy slots taken outside Night Shift hold it: " + reason)
        _task(service, "light-1", other, title="Read the docs")
        service.start(["light-1"])
        _require(_run_launches(service, launched) == ["light-1"], identity, "a light task is not held by heavy slots")
        (slots / "heavy-2").rmdir()
        service.resources.timers["heavy-recheck"].function()  # the recheck timer fires
        _require(_run_launches(service, launched) == ["heavy-1"] and service.get("heavy-1")["status"] == "running", identity,
                 "a freed slot lets the held heavy task start on its own")
        waits = service.resources.waits("heavy-1")
        _require([row["kind"] for row in waits] == ["memory", "heavy"] and all(row["until"] for row in waits)
                 and "cannot be read" in waits[0]["reason"], identity, "the waits are kept by kind with their times: " + json.dumps(waits)[:300])
        state = service.resources.state()
        _require(state["schema"] == "neyvia.nightshift.scheduler.v1" and state["memory"]["commitFreeGb"] == 30.0
                 and state["heavy"]["outside"] == ["heavy-1", "heavy-3"] and "Codex 5-hour window" in state["plan"]["notReported"]
                 and sum("has not said how full your plan is" in line for line in state["lines"] if line.startswith("Claude Code")) == 1,
                 identity, "the scheduler read shows readings, and one line for an agent that has not said how full its plan is: " + str(state["lines"]))
        for bad in ({"heavySlots": 0}, {"heavySlotDir": "relative"}, {"minFreeCommitGb": -1}, {"initiative": "auto"}):
            try:
                service.resources.update(bad)
            except ValueError:
                continue
            raise ValueError(f"Contract {identity}: an invalid policy was accepted: {bad}")
    return {"reasons": [row["reason"][:80] for row in waits], "scheduler": state["lines"][:4]}


# ---------------------------------------------------------------- 17: plan hold, pacing and resume after a reset

def _plan_reset(base):
    from .connected_sessions import live_limits as ll
    from . import nightshift_resources as res
    identity = "nightshift.org.plan-reset-resume"
    root = base / "plan"
    project, second = _project(root), _project(root, "second")
    state = root / "state"
    (state / ".neyvia").mkdir(parents=True)
    fixture = {"scratch": True, "label": "proof: forced weekly limit", "rows": [
        {"app": "codex", "window": "seven_day", "label": "Weekly", "usedPercent": 99, "resetsAt": _iso(3600),
         "afterReset": {"usedPercent": 2, "resetsAt": _iso(7 * 86400)}}]}
    path = state / ".neyvia" / ll.FIXTURE_FILE
    path.write_text(json.dumps(fixture), encoding="utf-8")
    current = datetime.now(timezone.utc)
    with mock.patch.dict(os.environ, {"SCRATCH_LIMITS_FIXTURE": ""}):
        _require(ll.scratch_fixture(state, current) == {}, identity, "the file alone, without the operator's launch switch, is ignored")
    with mock.patch.dict(os.environ, {"SCRATCH_LIMITS_FIXTURE": str(path)}):
        _require(ll.scratch_fixture(state, current) == {}, identity, "a state root without the scratch launcher's marker is ignored")
        (state / ".neyvia" / "scratch.pid").write_text("1", encoding="utf-8")
        rows = ll.scratch_fixture(state, current)
        _require(rows[("codex", "seven_day")]["usedPercent"] == 99 and rows[("codex", "seven_day")]["source"] == "fixture"
                 and rows[("codex", "seven_day")]["fixture"].startswith("proof: forced weekly limit (") and str(path) in rows[("codex", "seven_day")]["fixture"],
                 identity, "a switched-on scratch fixture row is labelled with its label and file")
        later = ll.scratch_fixture(state, current + timedelta(seconds=3700))
        _require(later[("codex", "seven_day")]["usedPercent"] == 2, identity, "after its reset time the fixture reads the reset window")
        other = root / "elsewhere.json"
        other.write_text(json.dumps(fixture), encoding="utf-8")
        with mock.patch.dict(os.environ, {"SCRATCH_LIMITS_FIXTURE": str(other)}):
            _require(ll.scratch_fixture(state, current) == {}, identity, "a switch naming another file is ignored")
        path.write_text(json.dumps({**fixture, "scratch": False}), encoding="utf-8")
        _require(ll.scratch_fixture(state, current) == {}, identity, "a file not marked scratch is ignored")
    limits = {"rows": [{"app": "codex", "window": "seven_day", "label": "Weekly", "usedPercent": 99, "resetsAt": _iso(3600), "at": _iso(), "stale": False},
                       {"app": "codex", "window": "five_hour", "label": "5-hour", "usedPercent": 20, "resetsAt": _iso(1800), "at": _iso(), "stale": False}]}

    class Limits:
        listeners = []

        def snapshot(self):
            return {"limits": [dict(row) for row in limits["rows"]], "providers": []}
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya), \
            mock.patch("grant_agent.connected_sessions.live_limits.service_for", lambda _root: Limits()):
        service.resources.update({"holdAtPlanPercent": 95})
        _task(service, "p-1", project, title="Small Codex job")
        service.start(["p-1"])
        held = service.get("p-1")
        _require(_run_launches(service, launched) == [] and held["reason"].startswith("Waits: your Codex weekly limit is 99% used and frees up at"), identity,
                 "at 99% of the weekly window (hold 95%) the task waits with the window and its reset: " + str(held["reason"]))
        timer = service.resources.timers.get("plan-reset:codex")
        _require(timer is not None and timer.due > datetime.now(timezone.utc), identity, "a timer is set for the window's reset")
        limits["rows"][0].update(usedPercent=2, resetsAt=_iso(7 * 86400))  # the window reset
        timer.function()
        _require(_run_launches(service, launched) == ["p-1"] and service.get("p-1")["status"] == "running", identity, "the reset lets it start on its own")
        limits["rows"][0]["usedPercent"] = 90
        _task(service, "p-2", second, title="Second Codex job")
        service.start(["p-2"])
        reason = service.get("p-2")["reason"]
        _require(_run_launches(service, launched) == [] and reason.startswith("Waits its turn: your Codex weekly limit is 90% used"), identity,
                 "within 10 points of the hold a second Codex task waits for the first: " + str(reason))
        service.finish_run(broker.finish(service.get("p-1")["runId"], "failed", "Permission denied"))
        _require(_run_launches(service, launched) == ["p-2"], identity, "when the first ends, the paced task starts")
        kinds = [row["kind"] for row in service.resources.waits("p-1")] + [row["kind"] for row in service.resources.waits("p-2")]
        _require(kinds == ["plan", "pace"], identity, "both waits are kept: " + str(kinds))
        limits["rows"] = []  # the app stops answering
        _task(service, "p-3", _project(root, "third"), title="Third Codex job")
        service.start(["p-3"])
        unknown = service.get("p-3")["reason"]
        recheck = service.resources.timers.get("plan-recheck:codex")
        _require(_run_launches(service, launched) == [] and "cannot see how much of your Codex plan is left" in unknown and "every minute" in unknown
                 and recheck is not None, identity,
                 "unknown limits hold with a recheck timer, never a guess: " + str(unknown))
        limits["rows"] = [{"app": "codex", "window": "weekly", "label": "Weekly", "usedPercent": 30, "resetsAt": _iso(86400), "at": _iso(), "stale": False},
                          {"app": "codex", "window": "five_hour", "label": "5-hour", "usedPercent": 10, "resetsAt": _iso(1800), "at": _iso(), "stale": False}]
        recheck.function()
        _require(_run_launches(service, launched) == ["p-3"], identity, "when the reading comes back the recheck starts it with no owner action")
        state = service.resources.state()
        _require("Codex weekly window" not in state["plan"]["notReported"] and any(line.startswith("Codex weekly: 30% used") for line in state["lines"]),
                 identity, "Codex's 'weekly' window is the same window as 'seven_day', never also listed as not reported: " + str(state["lines"][:3]))
    return {"held": held["reason"], "paced": reason, "unknown": unknown}


# ---------------------------------------------------------------- 23: the morning review

def _night_review(base):
    from . import nightshift_recap as rc
    from . import nightshift_resources as res
    identity = "nightshift.org.night-review"
    root = base / "review"
    project, second = _project(root), _project(root, "second")
    used = {"value": 40}

    class Limits:
        listeners = []

        def snapshot(self):
            return {"limits": [{"app": "codex", "window": "seven_day", "label": "Weekly", "usedPercent": used["value"],
                                "resetsAt": _iso(86400), "at": _iso(), "stale": False}], "providers": []}
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya), \
            mock.patch("grant_agent.connected_sessions.live_limits.service_for", lambda _root: Limits()):
        from .nightshift_ledger import begin
        begin(service)
        _task(service, "r-1", project, title="Write the notes", completionEvidence={"type": "file", "path": "notes.md"})
        _task(service, "r-2", second, title="Refactor the loader")
        service.start(["r-1", "r-2"])
        _run_launches(service, launched)
        used["value"] = 43
        (project / "notes.md").write_text("done", encoding="utf-8")
        service.finish_run(broker.finish(service.get("r-1")["runId"], "completed"))
        service.finish_run(broker.finish(service.get("r-2")["runId"], "failed", "Tests would not run: missing fixture"))
        recap = rc.build(service, {"since": "2000-01-01T00:00:00Z"})
        review = recap["review"]
        _require([row["title"] for row in review["done"]] == ["Write the notes"] and "notes.md" in review["done"][0]["proof"], identity,
                 "done lists the task with its proof: " + json.dumps(review["done"])[:200])
        _require(review["notDone"][0]["title"] == "Refactor the loader" and "missing fixture" in review["notDone"][0]["why"], identity, "not done says why")
        _require(review["limitsUsed"] == ["Codex weekly: 40% -> 43% (+3 points)"], identity, "the plan limit used during the night: " + str(review["limitsUsed"]))
        _require(all(row.get("sessionId") for row in review["done"] + review["notDone"]), identity, "each row carries its chat to open")
        text = recap["text"]
        _require("## Plan limits used" in text and "## Not done" in text and "40% -> 43%" in text, identity, "the text review has the same sections")
    (root / "unknown").mkdir()
    with mock.patch.dict(os.environ, {"NEYVIA_UI_STATE_ROOT": str(root / "unknown")}), mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), \
            _service(root / "unknown") as (service, broker, launched, _laya):
        review = rc.build(service, {"since": "2000-01-01T00:00:00Z"})["review"]
        _require(review["limitsUsed"] == [] and "Plan limits used" not in rc.build(service, {"since": "2000-01-01T00:00:00Z"})["text"], identity,
                 "with no readings the review says nothing about use, never zero")
    return {"limitsUsed": "Codex weekly: 40% -> 43% (+3 points)", "done": 1, "notDone": 1}


# ---------------------------------------------------------------- 24: initiative

def _initiative(base):
    from . import nightshift_initiative as ini
    from . import nightshift_resources as res
    from . import neyvia_suggest as s
    identity = "nightshift.org.initiative"
    root = base / "initiative"
    project = _project(root)
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya):
        service.bus.put("nightshift.resources", {"holdAtPlanPercent": None, "minFreeGb": None})
        _task(service, "i-1", project, title="Make the report", completionEvidence={"type": "file", "path": "report.md"})
        service.start(["i-1"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("i-1")["runId"], "failed", "pandas is not installed"))
        _spawned(launched, "nightshift-initiative")
        made = ini.proposals(service, {"open"})
        _require(len(made) == 1 and made[0]["kind"] == "failed" and made[0]["action"] == "retry" and made[0]["subject"] == "i-1", identity,
                 "a failed task gets exactly one retry proposal: " + json.dumps(made)[:300])
        card = s.get(service.root, made[0]["suggestion"])
        _require(card["source"] == "initiative" and card["autoEligible"] is False and card["status"] == "open" and "pandas is not installed" in card["brief"]
                 and card["completionEvidence"] == {"type": "file", "path": "report.md"}, identity, "the retry is an open, never auto-eligible card with the failure and the same check")
        _require(service.get(s.task_id(card["id"])) is None and ini.scan(service) == [], identity, "nothing runs before approval and a second look proposes nothing new")
        ini.approve(service, made[0]["id"])
        retry = service.get(s.task_id(card["id"]))
        _require(retry is not None and _run_launches(service, launched) == [retry["id"]], identity, "approval gives it to Night Shift, which starts it")
        (project / "report.md").write_text("ok", encoding="utf-8")
        service.finish_run(broker.finish(service.get(retry["id"])["runId"], "completed"))
        _require(service.get(retry["id"])["status"] == "done" and ini.outcomes(service)[0]["status"] == "done", identity, "Night Shift finished the approved retry")
        _task(service, "i-4", project, title="Write the summary", completionEvidence={"type": "file", "path": "summary.md"})
        service.start(["i-4"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("i-4")["runId"], "completed"))  # finished, but summary.md was never written
        rejected = [row for row in ini.scan(service) if row["subject"] == "i-4"]
        _require(service.get("i-4")["status"] == "needs_review" and len(rejected) == 1 and rejected[0]["action"] == "retry", identity,
                 "a result its own completion check rejected is a failed outcome with one retry proposal")
        _task(service, "i-2", project, title="Fetch data")
        service.start(["i-2"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("i-2")["runId"], "failed", "network down"))
        first = next(row for row in ini.scan(service) + ini.proposals(service, {"open"}) if row["subject"] == "i-2")
        ini.approve(service, first["id"])
        again = service.get(first["retryTask"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get(again["id"])["runId"], "failed", "network down"))
        ini.scan(service)
        second = [row for row in ini.proposals(service, {"open"}) if row["subject"] == again["id"]]
        _require(len(second) == 1 and second[0]["kind"] == "needs-you" and not second[0].get("suggestion"), identity,
                 "a retry that fails again is never retried: it needs the owner: " + json.dumps(second)[:200])
        quiet = ini.measure(service)
        _require(quiet["findings"][0].startswith("Nothing to change") and not quiet["proposals"], identity, "no measured pattern: no proposal")
        with service.connect() as db:
            db.execute("INSERT INTO waits(task,kind,reason,since,until) VALUES('x','concurrency','Waiting: 4 of 4',?,?)", (_iso(-7200), _iso(-3600)))
        measured = ini.measure(service)
        improvement = [row for row in ini.proposals(service, {"open"}) if row["kind"] == "improvement"]
        _require(measured["proposals"] and improvement and improvement[0]["patch"] == {"maxConcurrent": 5} and "60 minutes" in improvement[0]["why"], identity,
                 "a measured concurrency wait with free memory proposes one policy change with its evidence")
        _require(not ini.measure(service)["proposals"], identity, "the same improvement is not proposed twice")
        service.resources.update({"initiative": "off"})
        _task(service, "i-3", project, title="Third")
        service.start(["i-3"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("i-3")["runId"], "failed", "boom"))
        _require(not _spawned(launched, "nightshift-initiative") and not ini.enabled(service), identity, "initiative off proposes nothing")
    return {"retry": card["title"], "improvement": improvement[0]["title"]}


# ---------------------------------------------------------------- 18: colleagues

def _colleagues(base):
    from . import nightshift as n
    from . import nightshift_colleagues as c
    from . import nightshift_resources as res
    identity = "nightshift.org.colleagues"
    root = base / "colleagues"
    alpha, beta = _project(root, "alpha"), _project(root, "beta")
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya):
        team = c.request(service, {"folder": str(alpha)})["colleagues"]
        _require([row["name"] for row in team] == ["Builder", "Reviewer", "Designer", "Tester"] and not any(row["saved"] for row in team), identity,
                 "four colleagues by default, nothing saved until touched")
        c.update(service, alpha, "reviewer", {"preferences": "Be brief.", "model": "sonnet"})
        first = c.call(service, alpha, "Reviewer", "Pick the date format for the logs.", start=True)["task"]
        _require(first["model"] == "sonnet" and "Be brief." in first["prompt"] and first["permissionMode"] == "read-only"
                 and first["colleague"]["name"] == "Reviewer", identity, "a call by name runs on the colleague's model, preferences and permission")
        _require(_run_launches(service, launched) == [first["id"]], identity, "the owner's call starts it")
        run = broker.runs[service.get(first["id"])["runId"]]
        broker.items[run["sessionId"]] = [{"kind": "assistant", "at": _iso(), "data": {"text": "Use ISO 8601.\nRemember: log dates use ISO 8601 with UTC (Z).\nRemember: log dates use ISO 8601 with UTC (Z)."}}]
        service.finish_run(broker.finish(run["runId"], "completed"))
        _spawned(launched, "nightshift-colleague-")
        memory = c.get(service, alpha, "Reviewer")["memory"]
        _require([item["text"] for item in memory] == ["log dates use ISO 8601 with UTC (Z)."] and memory[0]["task"] == first["id"], identity,
                 "the marked decision is remembered once: " + json.dumps(memory)[:200])
        from .nightshift_ledger import observe_model
        broker.find_summary = lambda session, refresh=False: types.SimpleNamespace(model="claude-sonnet-5-5")
        _spawned(launched, "nightshift-model-")
        same = service.get(first["id"])
        _require(same["ranModel"] == "claude-sonnet-5-5" and same["modelNote"] is None and same["model"] == "sonnet", identity,
                 "the model that answered is kept beside the one asked for; one family is no mismatch")
        broker.find_summary = lambda session, refresh=False: types.SimpleNamespace(model="claude-opus-5-5")  # the app swapped it
        swapped = observe_model(service, first["id"])
        _require(swapped["note"] == "Asked for sonnet; claude-code answered with claude-opus-5-5"  # read-only runs don't-ask, not plan mode
                 and service.get(first["id"])["modelNote"] == swapped["note"] and service.get(first["id"])["model"] == "sonnet", identity,
                 "a model the app swapped is said, never hidden behind the request: " + str(swapped))
        old_run = service.get(first["id"])["runId"]
        _require(observe_model(service, first["id"], "already-replaced-run") is None, identity,
                 "an old queued observer cannot inspect a newer attempt")
        def replaced_during_read(session, refresh=False):
            with service.connect() as db:
                db.execute("UPDATE tasks SET run_id=? WHERE id=?", ("replacement-proof", first["id"]))
            return types.SimpleNamespace(model="claude-haiku-5-5")
        broker.find_summary = replaced_during_read
        _require(observe_model(service, first["id"], old_run) is None
                 and service.get(first["id"])["ranModel"] == "claude-opus-5-5", identity,
                 "an observation crossing a retry cannot overwrite the newer attempt's record")
        with service.connect() as db:
            db.execute("UPDATE tasks SET run_id=? WHERE id=?", (old_run, first["id"]))
        _require(c.get(service, beta, "Reviewer")["memory"] == [] and c.get(service, beta, "Reviewer")["model"] != "sonnet", identity,
                 "another project's Reviewer has its own (empty) memory and model")
        _require(first["colleague"]["modelChoice"] == "picked" and "picked by the owner" in first["colleague"]["modelWhy"], identity,
                 "the task records that its model was the owner's pick")
        c.update(service, alpha, "Designer", {"preferences": "Plain words."})
        with service.connect() as db:
            stored = json.loads(db.execute("SELECT body FROM colleagues WHERE project=? AND name='Designer'", (c.project_key(alpha),)).fetchone()["body"])
        routed = c.get(service, alpha, "Designer")
        _require(stored["modelChoice"] == "auto" and "model" not in stored and routed["modelChoice"] == "auto" and routed["model"] == routed["routed"]["model"],
                 identity, "saving preferences keeps an automatic model automatic: the routed model is not saved as a pick")
        auto_task = c.call(service, alpha, "Designer", "Name the settings page.", start=False)["task"]
        _require(auto_task["colleague"]["modelChoice"] == "auto" and auto_task["model"] == routed["routed"]["model"]
                 and auto_task["colleague"]["modelWhy"] == routed["routed"]["why"], identity, "an automatic task records its routed model and why")
        service.stop(auto_task["id"])
        dormant = c.request(service, {"op": "call", "folder": str(alpha), "name": "Tester", "ask": "Run it.", "_agent": True})["task"]
        _require(dormant["status"] == "waiting" and not dormant["armed"], identity, "an agent's call is stored dormant for the owner")
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya):  # the app reloaded
        n._services.clear()
        second = c.call(service, alpha, "Reviewer", "Format the timestamps in the export.", start=False)["task"]
        _require("log dates use ISO 8601 with UTC (Z)." in second["prompt"] and second["colleague"]["memoryGiven"] == ["log dates use ISO 8601 with UTC (Z)."]
                 and second["model"] == "sonnet", identity, "after a reload the second task carries the remembered decision and the model")
        other = c.call(service, beta, "Reviewer", "Format the timestamps in the export.", start=False)["task"]
        _require("ISO 8601" not in other["prompt"], identity, "the other project's Reviewer is not told alpha's decision")
        back = c.update(service, alpha, "Reviewer", {"modelChoice": "auto"})
        _require(back["modelChoice"] == "auto" and back["model"] == back["routed"]["model"] and back["preferences"] == "Be brief.", identity,
                 "the owner can hand the model back to automatic routing; preferences stay")
        c.forget(service, alpha, "Reviewer", 0)
        _require(c.get(service, alpha, "Reviewer")["memory"] == [] and c.get(service, alpha, "Reviewer")["preferences"] == "Be brief.", identity,
                 "forget removes the line, preferences stay")
        c.update(service, alpha, "Reviewer", {"enabled": False})
        try:
            c.call(service, alpha, "Reviewer", "x", start=False)
            raise AssertionError
        except ValueError:
            pass
        except AssertionError:
            raise ValueError(f"Contract {identity}: a switched-off colleague still took a call")
        with mock.patch.dict(os.environ, {"NEYVIA_COLLEAGUES": "0"}):
            try:
                c.call(service, beta, "Builder", "x", start=False)
                raise AssertionError
            except ValueError:
                pass
            except AssertionError:
                raise ValueError(f"Contract {identity}: NEYVIA_COLLEAGUES=0 did not refuse")
    return {"remembered": "log dates use ISO 8601 with UTC (Z).", "secondTask": second["id"]}


# ---------------------------------------------------------------- 19: recipes

def _recipes(base):
    from . import nightshift_recipes as r
    from . import nightshift_resources as res
    identity = "nightshift.org.recipes"
    root = base / "recipes"
    source, target = _project(root, "source"), _project(root, "target")
    worker = lambda i, status: {"id": str(i), "role": "build", "kind": "claude-code", "status": status,  # noqa: E731
                                "task": f"Title: Part {i}\nFiles: part{i}.txt\nDone when: part{i}.txt has the line"}
    kept = {"id": "work-kept", "mainChatId": "claude-code:local:s1", "cwd": str(source), "goal": "Fix two pages", "idea": "Fix two pages in parallel",
            "status": "completed", "permissionMode": "workspace", "workers": [worker(1, "completed"), worker(2, "completed")],
            "desk": {"status": "accepted", "passed": True, "appliedCommit": "abc123", "checks": [{"name": "Syntax", "ok": True}], "files": ["part1.txt"]}}
    failed = {**kept, "id": "work-failed", "workers": [worker(1, "completed"), worker(2, "failed")], "desk": {"status": "ready", "passed": False}}
    rejected = {**kept, "id": "work-rejected", "desk": {"status": "rejected"}}
    mixed = {**kept, "id": "work-mixed", "findings": [{"text": "naming", "resolved": True}], "risks": [{"text": "no test of the sidebar", "resolved": False}]}
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya):
        from .neyvia_workspace_tools import workspace_for
        bus = workspace_for(service.root).bus
        for row in (kept, failed, rejected, mixed):
            bus.put("chat-work:" + row["id"], row)
        for row, words in ((failed, "worker 2 failed"), (rejected, "not accepted"), (mixed, "1 risks still open")):
            try:
                r.save(service, row["id"])
                raise AssertionError
            except ValueError as exc:
                _require(words in str(exc), identity, "a failed or unkept plan is refused with its reason: " + str(exc))
            except AssertionError:
                raise ValueError(f"Contract {identity}: {row['id']} was saved as a recipe")
        recipe = r.save(service, "work-kept", "Fix N pages")
        _require(recipe["workers"][0]["task"].startswith("Title: Part 1") and recipe["origin"]["commit"] == "abc123" and recipe["fromProject"] == str(source),
                 identity, "the recipe keeps inputs and where it came from")
        edited = r.edit(service, recipe["id"], {"goal": "Fix three pages"})
        _require(edited["goal"] == "Fix three pages" and edited["edited"], identity, "inputs can be edited")
        calls = []

        class Work:
            lock = __import__("threading").RLock()

            def plan(self, args):
                from .chat_work import CALLER
                calls.append(("plan", args, CALLER.get()))
                return {"id": "work-new", "status": "planned"}

            def control(self, args):
                calls.append(("control", args, None))
                return {"id": args["workId"], "status": "running"}
        summary = type("Main", (), {"id": "claude-code:local:t1", "cwd": str(target)})()
        with mock.patch("grant_agent.chat_work.service_for", lambda _w: Work()), mock.patch("grant_agent.chat_work.main_summary", lambda _b, _id: summary), \
                mock.patch("grant_agent.chat_work.resolve_chat", lambda value: value):
            result = r.rerun(service, recipe["id"], "claude-code:local:t1")
        plan = calls[0][1]
        _require(calls[0][0] == "plan" and plan["goal"] == "Fix three pages" and plan["requestId"].startswith("recipe-") and plan["mainChatId"] == "claude-code:local:t1"
                 and [w["task"] for w in plan["workers"]] == [w["task"] for w in recipe["workers"]] and calls[0][2]["ownerChannel"] is True, identity,
                 "rerun asks orchestra's planner for a new plan with the recipe's inputs, as the owner")
        _require(calls[1] == ("control", {"workId": "work-new", "action": "start"}, None) and result["work"]["status"] == "running"
                 and result["recipe"]["reruns"][-1]["workId"] == "work-new" and result["recipe"]["reruns"][-1]["sameProject"] is False, identity,
                 "one click approves the new plan; the rerun is a new work id on the other project")
        with mock.patch.dict(os.environ, {"NEYVIA_RECIPES": "0"}):
            try:
                r.save(service, "work-kept")
                raise AssertionError
            except ValueError:
                pass
            except AssertionError:
                raise ValueError(f"Contract {identity}: NEYVIA_RECIPES=0 did not refuse")
    return {"recipe": recipe["id"], "rerun": "work-new"}


def _context_scope(base):
    """18: a colleague's (any project chat's) automatic context names only its own repository's work."""
    import time
    from types import SimpleNamespace
    from . import claude_code_host as host
    from . import main_chat
    from .connected_sessions import broker as broker_module
    from .connected_sessions.claude_items import session_identity
    from . import chat_sharing, neyvia_attention, neyvia_workspace_tools
    identity = "nightshift.org.colleague-context-scope"
    root = base / "scope"
    alpha, beta, loose = _project(root, "alpha"), _project(root, "beta"), root / "loose"
    loose.mkdir()
    chats = {"alpha-conv": alpha, "alpha-other": alpha, "beta-conv": beta, "beta-other": beta}
    cwd = {session_identity(raw): str(folder) for raw, folder in chats.items()}

    class Broker:
        def find_summary(self, chat, refresh=True):
            return SimpleNamespace(cwd=cwd[chat]) if chat in cwd else None
    main_chat.set_main(root, "external:neyvia:dev:main-conv")
    for raw, title, said in (("alpha-other", "ALPHA-FEED decide the log format", "ALPHA-DECISION iso"),
                             ("beta-other", "BETA-FEED tidy the sidebar", "BETA-RESULT done"),
                             ("loose-other", "LOOSE-FEED unknown chat", "LOOSE-RESULT")):
        main_chat.record_run(root, {"sessionId": session_identity(raw), "app": "claude-code", "state": "completed"}, title, said)
    attention = {"ok": True, "items": [
        {"kind": "blocked_task", "title": "ALPHA-TASK blocked", "folder": str(alpha)},
        {"kind": "blocked_task", "title": "BETA-TASK blocked", "folder": str(beta)},
        {"kind": "waiting_run", "title": "ALPHA-RUN waits", "sessionId": session_identity("alpha-other")},
        {"kind": "approval", "title": "APPROVAL-ANYWHERE"}]}
    activity = {"at": _iso(), "nightShift": "NIGHT-COUNTS 2 running", "openApps": ["OPEN-APP"], "openAppsObservedAt": time.time(),
                "sessions": [{"id": "alpha-other", "app": "claude-code", "state": "running", "title": "ALPHA-LIVE", "since": _iso(), "cwd": str(alpha)},
                             {"id": "beta-other", "app": "claude-code", "state": "running", "title": "BETA-LIVE", "since": _iso(), "cwd": str(beta)},
                             {"id": "loose-other", "app": "claude-code", "state": "running", "title": "LOOSE-LIVE", "since": _iso()}]}
    claims = [{"agent": "ALPHA-CLAIM", "files": [str(alpha / "a.py")], "intent": "edit", "since": _iso(), "chat": "x", "id": "claim-alpha"},
              {"agent": "BETA-CLAIM", "files": [str(beta / "b.py")], "intent": "edit", "since": _iso(), "chat": "y", "id": "claim-beta"},
              {"agent": "UNPLACED-CLAIM", "files": ["rel.py"], "intent": "edit", "since": _iso(), "chat": "nowhere", "id": "claim-unplaced"}]
    previous = host._ctx.get("backend")
    host._ctx["backend"] = object()
    try:
        with mock.patch.object(broker_module, "broker_for", lambda _root, _backend=None: Broker()), \
                mock.patch.object(neyvia_attention, "call", lambda _service, _args: attention), \
                mock.patch.object(chat_sharing, "places_now", lambda _root, _chat: {"anthropic"}), \
                mock.patch.object(neyvia_workspace_tools, "workspace_for", lambda _root, _backend=None: SimpleNamespace(bus=SimpleNamespace(root=root))), \
                mock.patch.object(host, "_board_rows", lambda _root: (None, claims)):
            with host._swr_lock:
                host._swr_cache[("activity", str(root))] = [activity, time.monotonic(), False]
            def told(session):
                return json.dumps(host._parts(root, session))
            beta_text, alpha_text = told("beta-conv"), told("alpha-conv")
            unknown_text, main_text = told("loose-conv"), told("main-conv")
            words = ("ALPHA-", "BETA-", "LOOSE-", "APPROVAL-ANYWHERE", "NIGHT-COUNTS", "OPEN-APP")
            seen = {name: [w for w in words if w in text] for name, text in
                    (("beta", beta_text), ("alpha", alpha_text), ("unknown", unknown_text), ("main", main_text))}
            _require(not any(w in beta_text for w in ("ALPHA-", "LOOSE-", "APPROVAL-ANYWHERE", "NIGHT-COUNTS", "OPEN-APP"))
                     and all(w in beta_text for w in ("BETA-FEED", "BETA-TASK", "BETA-LIVE", "BETA-CLAIM")), identity,
                     "beta's chat is told beta's feed, task, live session and claim and nothing of alpha: " + str(seen["beta"]))
            _require(not any(w in alpha_text for w in ("BETA-", "LOOSE-", "APPROVAL-ANYWHERE")) and "ALPHA-RUN" in alpha_text, identity,
                     "alpha's chat is told alpha's rows only: " + str(seen["alpha"]))
            _require(not seen["unknown"], identity, "a chat whose project is unknown gets no foreign rows at all: " + str(seen["unknown"]))
            _require(all(w in main_text for w in ("BETA-FEED", "LOOSE-FEED", "ALPHA-LIVE", "LOOSE-LIVE", "ALPHA-CLAIM", "ALPHA-TASK", "BETA-TASK", "ALPHA-RUN", "NIGHT-COUNTS", "OPEN-APP")), identity,
                     "the owner's bound main chat keeps the whole PC: " + str(seen["main"]))
            status, body = host.bootstrap(root, "beta-conv", "scope-proof", None)
            holders = {claim["holder"].split(" in chat ")[0] for claim in body["rules"]["claims"]}
            _require(status == 200 and "ALPHA-CLAIM" not in holders and {"BETA-CLAIM", "UNPLACED-CLAIM"} <= holders
                     and "ALPHA-" not in body["context"]["text"], identity,
                     "beta's edit guard drops alpha's claim, keeps its own and any it cannot place; its context has no alpha text: " + str(holders))
            # Rebinding the same chat cannot reuse its former project's feed or cached scope.
            cwd[session_identity("beta-conv")] = str(alpha)
            moved = told("beta-conv")
            _require("ALPHA-FEED" in moved and "BETA-FEED" not in moved and "BETA-TASK" not in moved,
                     identity, "a moved chat receives only its current repository's automatic context")
            del cwd[session_identity("beta-conv")]
            unbound = told("beta-conv")
            _require(not any(word in unbound for word in words), identity,
                     "a lost binding cannot reuse any prior successful project's context")
    finally:
        host._ctx["backend"] = previous
        with host._swr_lock:
            for key in [key for key in host._swr_cache if str(root) in map(str, key if isinstance(key, tuple) else (key,))]:
                host._swr_cache.pop(key, None)
    return seen


# ---------------------------------------------------------------- 17: an unreported Claude window paces, never holds

MEASURED = {"app": "claude-code", "window": "five_hour", "hours": 5, "replies": 1338, "newTokens": 5_900_000, "cacheReadTokens": 236_100_000,
            "byModel": {"claude-opus-5-5": 5_900_000}, "transcripts": 12, "source": "proof", "at": "2026-11-02T12:00:00Z", "readSeconds": 0.1}


def _claude_pacing(base):
    from . import nightshift_resources as res
    from . import nightshift_usage as usage
    from .connected_sessions import tool_scope
    identity = "nightshift.org.claude-unknown-paces"
    root = base / "claude-pace"
    alpha, beta, gamma, delta = (_project(root, name) for name in ("alpha", "beta", "gamma", "delta"))
    weekly = {"value": 33}

    class Limits:  # what this PC's Claude Code reports: the weekly window only, never the 5-hour one
        listeners = []

        def snapshot(self):
            return {"limits": [{"app": "claude-code", "window": "seven_day", "label": "Weekly", "usedPercent": weekly["value"],
                                "resetsAt": _iso(3 * 86400), "at": _iso(), "stale": False}], "providers": []}
    claude = {"owner": "Claude", "harness": "claude-code", "permissionMode": "read-only"}
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya), \
            mock.patch("grant_agent.connected_sessions.live_limits.service_for", lambda _root: Limits()), \
            mock.patch.object(usage, "latest", lambda window: dict(MEASURED, window=window)):
        service.resources.update({"holdAtPlanPercent": 70})
        _require(res.DEFAULTS["unknownLimit"] == "pace" and res.DEFAULTS["unknownPaceParallel"] == 1, identity,
                 "by default an unreported window paces one task at a time")
        _task(service, "c-1", alpha, title="Read the notes", **claude)
        _task(service, "c-2", beta, title="Read the docs", **claude)
        service.start(["c-1", "c-2"])
        _require(_run_launches(service, launched) == ["c-1"], identity, "the first Claude task starts although the 5-hour window is not reported")
        paced = service.get("c-2")["reason"]
        _require(paced == "Waits its turn: Claude Code has not said how full your plan is, so only one of its tasks runs at a time.",
                 identity, "the second waits its turn, never 'unknown = hold': " + paced)
        options = broker.calls[-1]["options"]
        _require(options.get("toolScope") == {"name": "read-only", "preserveModel": True}, identity,
                 "a daytime read-only Claude task preserves its model and permits owner questions: " + json.dumps(options.get("toolScope")))
        service.finish_run(broker.finish(service.get("c-1")["runId"], "completed"))
        _require(_run_launches(service, launched) == ["c-2"], identity, "when the first ends the paced task starts on its own")
        service.finish_run(broker.finish(service.get("c-2")["runId"], "completed"))
        weekly["value"] = 80  # a window it does report, at or above the hold: that holds, until its reset
        _task(service, "c-3", gamma, title="Read the tests", **claude)
        service.start(["c-3"])
        held = service.get("c-3")["reason"]
        _require(_run_launches(service, launched) == [] and held.startswith("Waits: your Claude Code weekly limit is 80% used")
                 and "plan-reset:claude-code" in service.resources.timers, identity, "a reported window over the hold still holds with its reset: " + held)
        weekly["value"] = 33
        service.resources.update({"unknownLimit": "hold"})
        service.dispatch()
        old = service.get("c-3")["reason"]
        _require(_run_launches(service, launched) == [] and "has not said how much of both its limits is left" in old, identity,
                 "unknownLimit hold brings back the old hold (the off switch): " + old)
        service.resources.update({"unknownLimit": "pace", "unknownPaceParallel": 2})
        service.dispatch()
        _require(_run_launches(service, launched) == ["c-3"], identity, "pace again: the held task starts")
        _task(service, "c-4", delta, title="Read the changelog", **claude)
        service.start(["c-4"])
        _require(_run_launches(service, launched) == ["c-4"], identity, "unknownPaceParallel 2 lets two Claude tasks run")
        card = {"name": "RTX", "memoryUsedGb": 3.0, "memoryTotalGb": 24.0, "busyPercent": 5}
        with mock.patch.object(usage, "gpu_reading", lambda: card):
            lines = service.resources.state()["lines"]
        with mock.patch.object(usage, "gpu_reading", lambda: None):
            blind = service.resources.state()["lines"]
        _require(any(line.startswith("Claude Code used 5.9 M new tokens") and line.endswith("in the last 5 hours") for line in lines)
                 and any(line.endswith("so only 2 of its tasks run at a time.") for line in lines)
                 and any(line.startswith("Graphics card: RTX") for line in lines) and not any("raphics card" in line for line in blind),
                 identity, "the scheduler read says the measured use, the pacing and the GPU when it could be read: " + str(lines[:6]))
        for bad in ({"unknownLimit": "guess"}, {"unknownPaceParallel": 0}):
            try:
                service.resources.update(bad)
            except ValueError:
                continue
            raise ValueError(f"Contract {identity}: an invalid policy was accepted: {bad}")
    _require(tool_scope.permission_mode("claude-code", {"name": "read-only", "quiet": True}) == "dontAsk"
             and tool_scope.permission_mode("claude-code", {"name": "read-only"}) == "plan", identity,
             "quiet night tasks and model-preserving day tasks use pre-approved tools (plan mode swaps Haiku to Sonnet); Autopilot's scopes keep plan mode")
    with mock.patch.dict(os.environ, {"NEYVIA_QUIET_LOOK_ONLY": "0"}):
        _require(tool_scope.permission_mode("claude-code", {"quiet": True}) == "plan", identity, "NEYVIA_QUIET_LOOK_ONLY=0 keeps plan mode")
    home = root / "claude-home"
    folder = home / "projects" / "proj"
    folder.mkdir(parents=True)
    def line(message_id, at, model="claude-haiku-5-5", **use):
        return json.dumps({"type": "assistant", "timestamp": at, "message": {"id": message_id, "model": model, "usage": use}}, separators=(",", ":"))  # compact, as Claude Code writes it
    (folder / "a.jsonl").write_text("\n".join([
        line("m1", _iso(-600), input_tokens=100, output_tokens=50, cache_creation_input_tokens=1000, cache_read_input_tokens=9000),
        line("m1", _iso(-600), input_tokens=100, output_tokens=50, cache_creation_input_tokens=1000, cache_read_input_tokens=9000),
        line("m2", _iso(-1200), model="claude-opus-5-5", input_tokens=10, output_tokens=5),
        line("m3", _iso(-6 * 3600), input_tokens=7, output_tokens=7)]) + "\n", encoding="utf-8")
    with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": str(home)}):
        five = usage.measured("five_hour")
        week = usage.measured("seven_day")
    _require(five["replies"] == 2 and five["newTokens"] == 1165 and five["cacheReadTokens"] == 9000
             and five["byModel"] == {"claude-haiku-5-5": 1150, "claude-opus-5-5": 15} and week["replies"] == 3, identity,
             "measured use counts each reply once, new tokens apart from cache reads, inside the window: " + json.dumps(five)[:300])
    _require(usage.words(five) == "1 k new tokens in 2 replies (plus 9 k cache reads)", identity, "plain words: " + usage.words(five))
    with mock.patch.dict(os.environ, {"NEYVIA_MEASURED_USE": "0", "CLAUDE_CONFIG_DIR": str(home)}):
        _require(usage.measured("five_hour") is None, identity, "NEYVIA_MEASURED_USE=0 reads nothing")
    return {"paced": paced, "held": held, "measured": usage.words(five)}


# ---------------------------------------------------------------- 18, 19, 23: the parts the chat cards stand on

def _chat_parts(base):
    from . import nightshift_colleagues as c
    from . import nightshift_recap as rc
    from . import nightshift_recipes as r
    from . import nightshift_resources as res
    identity = "nightshift.org.chat-cards"
    root = base / "chat-parts"
    alpha, other = _project(root, "alpha"), _project(root, "other")
    for text, name in (("Can you ask the Reviewer to check the date format?", "Reviewer"), ("Tester: run the smoke pages", "Tester"),
                       ("have our designer pick the colours", "Designer"), ("Review the date format please", None),
                       ("the reviewer said it was fine", None)):
        _require(c.called(text) == name, identity, f"call by name: {text!r} -> {c.called(text)!r}, expected {name!r}")
    note = c.chat_note("ask the Reviewer to check the date format", str(alpha))
    _require("nightshift.colleagues" in note and 'op "call"' in note and 'name "Reviewer"' in note and json.dumps(str(alpha)) in note, identity,
             "a chat that calls a colleague by name tells the agent to hand it over with the colleague tool: " + note[:200])
    _require(c.chat_note("check the date format", str(alpha)) == "", identity, "no name, no note")
    with mock.patch.dict(os.environ, {"NEYVIA_COLLEAGUES": "0"}):
        _require(c.chat_note("ask the Reviewer to check it", str(alpha)) == "", identity, "NEYVIA_COLLEAGUES=0: no note")
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya):
        c.update(service, alpha, "Reviewer", {"preferences": "Answer in three lines.", "model": "haiku"})
        task = c.request(service, {"op": "call", "folder": str(alpha), "name": "Reviewer", "ask": "Pick the date format.",
                                    "_agent": True})["task"]  # the chat agent's tool call (neyvia_nightshift marks it)
        _require(task["status"] == "waiting" and not task["armed"], identity, "a colleague task from a chat waits for the owner's Start on its card")
        _require(c.request(service, {"op": "result", "id": task["id"]})["status"] == "waiting", identity, "the card reads its state before it runs")
        service.start([task["id"]])
        _run_launches(service, launched)
        run = broker.runs[service.get(task["id"])["runId"]]
        broker.items[run["sessionId"]] = [{"kind": "assistant", "at": _iso(), "data": {"text": "ISO 8601.\nRemember: dates are ISO 8601 in UTC."}}]
        broker.find_summary = lambda session, refresh=False: types.SimpleNamespace(model="claude-haiku-5-5", cwd=str(alpha))
        service.finish_run(broker.finish(run["runId"], "completed"))
        _spawned(launched, "nightshift-")
        from .nightshift_ledger import observe_model
        observe_model(service, task["id"])
        done = c.request(service, {"op": "result", "id": task["id"]})
        _require(done["status"] in {"done", "needs_review"} and done["askedModel"] == "haiku" and done["ranModel"] == "claude-haiku-5-5" and not done["modelNote"]
                 and done["learned"] == ["dates are ISO 8601 in UTC."] and "Answer in three lines." in done["preferences"]
                 and done["report"].startswith("ISO 8601"), identity, "the card shows the model that ran, the report and what it learned: " + json.dumps({k: v for k, v in done.items() if k != "reason"})[:500])
        card = rc.chat_card(service, "claude-code:local:alpha-chat")
        _require(card["show"] and card["where"] == "this project" and any(row["title"].startswith("Reviewer: ") for row in card["review"]["done"] + card["review"]["notDone"]), identity,
                 "the morning review shows in a chat of a project a night task worked in: " + json.dumps(card)[:200])
        broker.find_summary = lambda session, refresh=False: types.SimpleNamespace(model=None, cwd=str(other))
        _require(not rc.chat_card(service, "claude-code:local:other-chat")["show"], identity, "a chat of another project shows no review")
        broker.find_summary = lambda session, refresh=False: types.SimpleNamespace(model=None, cwd=str(alpha))
        with mock.patch.dict(os.environ, {"NEYVIA_REVIEW_IN_CHAT": "0"}):
            _require(not rc.chat_card(service, "claude-code:local:alpha-chat")["show"], identity, "NEYVIA_REVIEW_IN_CHAT=0 hides it")
        rc.request(service, {"op": "seen"})
        _require(not rc.chat_card(service, "claude-code:local:alpha-chat")["show"], identity, "Got it (seen) hides it until the next night")
    recipe = {"goal": "Fix two pages", "idea": "Fix two pages in parallel",
              "workers": [{"role": "build", "kind": "claude-code", "task": "Title: Part 1\nFiles: a.txt\nDone when: a.txt has the line"},
                          {"role": "review", "kind": None, "task": "Title: Check it"}]}
    goal, idea, workers = r.with_input(recipe, "  the settings and   billing pages ")
    _require(goal == "Fix two pages (This run's input: the settings and billing pages)" and idea.endswith("This run's input: the settings and billing pages")
             and workers[0]["task"] == "Title: Part 1\nFiles: a.txt\nThis run's input: the settings and billing pages\nDone when: a.txt has the line"
             and workers[1]["task"].endswith("\nThis run's input: the settings and billing pages") and "kind" not in workers[1], identity,
             "a rerun's new input reaches the goal and every worker's task above its Done when line: " + json.dumps(workers)[:300])
    _require(r.with_input(recipe, "") == (recipe["goal"], recipe["idea"], [dict(recipe["workers"][0]), {"role": "review", "task": "Title: Check it"}]),
             identity, "no input reruns the recipe as saved")
    return {"note": note[:80], "model": done["ranModel"], "input": workers[0]["task"].splitlines()[2]}


# ---------------------------------------------------------------- 24: chats that failed, got stuck or wait on the owner

def _initiative_chats(base):
    from . import nightshift_initiative as ini
    from . import nightshift_resources as res
    identity = "nightshift.org.initiative-chats"
    root = base / "initiative-chats"
    project = _project(root)
    runs = [
        {"runId": "r-failed", "sessionId": "claude-code:local:failed", "state": "interrupted", "error": "The service restarted during the turn.",
         "updatedAt": _iso(-300), "startedAt": _iso(-900), "app": "claude-code", "model": "haiku", "workspaceRoot": str(project)},
        {"runId": "r-stuck", "sessionId": "claude-code:local:stuck", "state": "running", "updatedAt": _iso(-40 * 60), "startedAt": _iso(-50 * 60),
         "app": "claude-code", "workspaceRoot": str(project)},
        {"runId": "r-wait", "sessionId": "claude-code:local:wait", "state": "completed", "updatedAt": _iso(-3 * 3600), "startedAt": _iso(-3 * 3600 - 60),
         "app": "claude-code", "workspaceRoot": str(project)},
        {"runId": "r-ok", "sessionId": "claude-code:local:ok", "state": "completed", "updatedAt": _iso(-3 * 3600), "startedAt": _iso(-3 * 3600 - 60)},
        {"runId": "r-cancel", "sessionId": "claude-code:local:cancel", "state": "failed", "error": "Cancelled by the owner", "updatedAt": _iso(-60)},
        {"runId": "r-fresh", "sessionId": "claude-code:local:fresh", "state": "running", "updatedAt": _iso(-60), "startedAt": _iso(-120)}]
    with mock.patch.object(res, "memory_reading", lambda: dict(ROOMY)), _service(root) as (service, broker, launched, _laya), \
            mock.patch.object(ini, "chat_runs", lambda _service: [dict(run) for run in runs]):
        broker.items["claude-code:local:wait"] = [{"kind": "assistant", "data": {"text": "Both fixes are ready. Shall I apply the second one too?"}}]
        broker.items["claude-code:local:ok"] = [{"kind": "assistant", "data": {"text": "Done: the page loads in 0.4 s."}}]
        broker.find_summary = lambda session, refresh=False: types.SimpleNamespace(title=session.rsplit(":", 1)[-1].title() + " chat", cwd=str(project))
        made = ini.scan_chats(service)
        kinds = {row["sessionId"].rsplit(":", 1)[-1]: (row["kind"], row["action"]) for row in made}
        _require(kinds == {"failed": ("chat-failed", "continue-chat"), "stuck": ("chat-stuck", "stop-and-continue"), "wait": ("chat-waiting", "continue-chat")},
                 identity, "a failed (restart-interrupted), a stuck and a waiting chat each get one proposal; a finished, an owner-cancelled and a "
                 "fresh chat none: " + json.dumps(kinds))
        _require(ini.scan_chats(service) == [] and not _run_launches(service, launched), identity, "nothing runs before approval and nothing is proposed twice")
        waiting = next(row for row in made if row["kind"] == "chat-waiting")
        _require("Shall I apply the second one too?" in waiting["why"] and waiting["message"].startswith("Yes, go ahead"), identity,
                 "the waiting proposal quotes the question and answers yes: " + waiting["why"][:200])
        failed = next(row for row in made if row["kind"] == "chat-failed")
        ini.approve(service, failed["id"])
        started = _run_launches(service, launched)
        call = broker.calls[-1]
        _require(len(started) == 1 and started[0].startswith("initiative-chat-") and call["kind"] == "send" and call["sessionId"] == "claude-code:local:failed"
                 and "The service restarted during the turn." in call["message"], identity,
                 "approving runs it through Night Shift, which continues that same chat with the error in view: " + json.dumps(call, default=str)[:300])
        shown = ini.for_chat(service, "claude-code:local:failed")["proposals"]
        _require(len(shown) == 1 and shown[0]["outcome"]["task"] == started[0], identity, "the chat's card shows the proposal with its Night Shift outcome")
        _require(ini.measure_due(service) is True, identity, "with no measurement yet the self-measure is due")
        ini.measure(service)
        _require(ini.measure_due(service) is False, identity, "just measured and nothing new: not due")
        service.finish_run(broker.finish(service.get(started[0])["runId"], "completed"))
        with service.connect() as db:
            db.execute("UPDATE attempts SET finished=? WHERE task=?", (_iso(5), started[0]))
        _require(ini.measure_due(service) is True, identity, "a night that ended since the last measurement makes it due again (the morning)")
        with service.connect() as db:
            db.execute("INSERT INTO waits(task,kind,reason,since,until) VALUES('x','pace','Pacing: Claude Code does not report its 5-hour window',?,?)",
                       (_iso(-3600), _iso(-1800)))
        service.resources.update({"holdAtPlanPercent": 70})
        with mock.patch.object(ini, "_known_weekly", lambda _service, _app: 33):
            measured = ini.measure(service)
        fix = [row for row in ini.proposals(service, {"open"}) if row["kind"] == "improvement" and row.get("patch") == {"unknownPaceParallel": 2}]
        _require(fix and "30 minutes" in fix[0]["why"] and "33%" in fix[0]["why"], identity,
                 "pace waits on an unreported window with a low known weekly window propose one more parallel task, with the numbers: "
                 + json.dumps(measured)[:300])
        with mock.patch.dict(os.environ, {"NEYVIA_INITIATIVE_CHATS": "0"}):
            runs.append({"runId": "r-failed-2", "sessionId": "claude-code:local:other", "state": "failed", "error": "boom", "updatedAt": _iso(-60)})
            _require(ini.scan_chats(service) == [], identity, "NEYVIA_INITIATIVE_CHATS=0 looks at no chat")
    return {"kinds": kinds, "continued": started[0], "fix": fix[0]["title"]}


# ---------------------------------------------------------------- 10: the planner learns a worker's model from the last similar plan

def _planner_models(base):
    from . import chat_work_team as team
    identity = "nightshift.org.planner-model-steps"
    cwd = str(base)
    def worker(i, title, model, role="build"):
        return {"id": str(i), "role": role, "kind": "claude-code", "model": model, "task": f"Title: {title}\nFiles: f{i}.txt\nDone when: f{i}.txt exists"}
    lesson = {"decisionId": "dec-1", "verdict": "kept", "asOf": "2026-11-02T10:00:00Z",
              "shape": [{"id": "1", "title": "Write the settings page copy", "role": "build", "model": "opus"},
                        {"id": "2", "title": "Fix the billing page layout", "role": "build", "model": "haiku"}],
              "went": {"1": {"kind": "completed", "model": "opus", "seconds": 200, "tokens": 90_000, "role": "build"},
                       "2": {"kind": "failed", "state": "failed", "model": "haiku", "seconds": 600, "tokens": 300_000, "role": "build"}}}
    workers = [worker(1, "Write the settings page copy again", "opus"), worker(2, "Fix the billing page layout on mobile", "haiku"),
               worker(3, "Draw the logo", "haiku")]
    steps = team.model_steps([lesson], workers, cwd)
    lines = [row["line"] for row in steps]
    _require([w["model"] for w in workers] == ["sonnet", "sonnet", "haiku"], identity,
             "a quick cheap kept worker on the top model steps down; a failed one steps up; an unrelated one stays: " + str([w["model"] for w in workers]))
    _require(lines == ['Learned from your kept plan of 2026-11-02: "Write the settings page copy again" runs on sonnet, not opus '
                       '(on opus it finished in 3.3 min with 90k tokens and you kept the result).',
                       'Learned from your kept plan of 2026-11-02: "Fix the billing page layout on mobile" runs on sonnet, not haiku (on haiku it failed last time).'],
             identity, "each change is one plain line saying what it learned: " + json.dumps(lines))
    slow = dict(lesson, went={"1": dict(lesson["went"]["1"], seconds=1200)})
    again = [worker(1, "Write the settings page copy again", "opus")]
    _require(team.model_steps([slow], again, cwd) == [] and again[0]["model"] == "opus", identity, "a slow top-model run is not stepped down")
    with mock.patch.dict(os.environ, {"NEYVIA_CHAT_WORK_LEARN_MODELS": "0"}):
        off = [worker(2, "Fix the billing page layout on mobile", "haiku")]
        _require(team.model_steps([lesson], off, cwd) == [] and off[0]["model"] == "haiku", identity, "NEYVIA_CHAT_WORK_LEARN_MODELS=0 keeps the routed model")
    return {"lines": lines}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-nightshift-org-")) / ("org-" + uuid.uuid4().hex[:6])).resolve()
    base.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    cases = []
    try:
        with mock.patch.dict(os.environ, {"NEYVIA_TASK_MEMORY_ROOT": str(base / "task-memory")}):
            for name, contract, fn in (("machine", "nightshift.org.machine-admission", _machine),
                                       ("plan", "nightshift.org.plan-reset-resume", _plan_reset),
                                       ("review", "nightshift.org.night-review", _night_review),
                                       ("initiative", "nightshift.org.initiative", _initiative),
                                       ("colleagues", "nightshift.org.colleagues", _colleagues),
                                       ("recipes", "nightshift.org.recipes", _recipes),
                                       ("context-scope", "nightshift.org.colleague-context-scope", _context_scope),
                                       ("claude-pace", "nightshift.org.claude-unknown-paces", _claude_pacing),
                                       ("chat-cards", "nightshift.org.chat-cards", _chat_parts),
                                       ("initiative-chats", "nightshift.org.initiative-chats", _initiative_chats),
                                       ("planner-models", "nightshift.org.planner-model-steps", _planner_models)):
                if wants(contract):
                    cases.append({"id": "nightshift-org." + name, "contracts": [contract], "ok": True,
                                  "observed": _with_root(base / name, fn, base)})
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"area": "nightshift-org", "ok": all(case["ok"] for case in cases), "cases": cases, "contracts": list(CONTRACTS)}
