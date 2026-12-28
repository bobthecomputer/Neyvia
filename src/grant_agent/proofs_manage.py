"""Contracts for "managing everything is simple" (plan 37): What's running › Switched on lists everything Neyvia keeps on,
each in plain words with one control that turns it off through its owner, and Remove takes a held or finished row out of
What's running until it does something new. Every case runs on a scratch state root; nothing touches live data and no
case ever stops the PC's real speech engine, LAYA or the Claude Code add-on (those are only read)."""
from __future__ import annotations

import json
import subprocess
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

CONTRACTS = ("manage.switched-on.plain-controls", "manage.switch.owner-only", "manage.remove.until-new-activity",
             "manage.switched-on.model", "manage.stop.computer-use-and-hill-climbing", "manage.rsi.keep-or-decline")
REPO = Path(__file__).resolve().parents[2]
WEB = REPO / "web" / "src" / "neyvia" / "next"


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def checked(cases: list, identity: str, contract: str, case, *args):
    started = time.perf_counter()
    row = {"id": identity, "contracts": [contract], "ok": False, "observed": None}
    cases.append(row)
    try:
        row["observed"] = case(*args)
        row["ok"] = True
    except Exception as error:  # noqa: BLE001 - the record names the failure before the self-check fails
        row["error"] = str(error)[:600]
        raise
    finally:
        row["durationMs"] = round((time.perf_counter() - started) * 1000)
    return row["observed"]


def _items(service) -> dict:
    return {item["id"]: item for item in service.call("agents.switched_on", {})["items"]}


def _schedule(service, request_id: str, prompt: str, scope: dict | None = None):
    when = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    return service.call("schedule.create", {"when": when, "prompt": prompt, "scope": scope or {}, "requestId": request_id})


# ---------------------------------------------------------------- the list

def check_list(service) -> dict:
    identity = "manage.switched-on.plain-controls"
    _schedule(service, "manage-reminder", "Check the build")
    result = service.call("agents.switched_on", {})
    _require(result.get("ok") is True and result.get("errors") == [], identity, f"every owner was read: {result.get('errors')}")
    items = result["items"]
    ids = [item["id"] for item in items]
    _require(len(ids) == len(set(ids)), identity, "no item is listed twice")
    for required in ("switch:nightshift", "switch:auto-archive", "switch:cli-updates", "switch:local-only", "switch:danger",
                     "switch:claude-mod"):
        _require(required in ids, identity, f"{required} is always listed, on or off")
    jargon = ("workflow", "mission", "conductor", "orchestrat", "runtime", "harness", "toolautoupdate", "schedule:")
    for item in items:
        _require(item["group"] in result["groups"] and item["groupName"] == result["groups"][item["group"]], identity,
                 f"{item['id']} names its group")
        _require(isinstance(item["what"], str) and len(item["what"].split()) >= 6, identity,
                 f"{item['id']} says in a sentence what it does for the person: {item['what']!r}")
        _require(not any(word in (item["name"] + " " + item["what"]).lower() for word in jargon), identity,
                 f"{item['id']} uses no internal names: {item['name']!r}")
        control = item.get("control")
        if item["on"]:
            _require(isinstance(control, dict) and control.get("by") in {"service", "settings", "pane"} and control.get("label"),
                     identity, f"{item['id']} is on and has one control that turns it off")
        if control and control.get("by") == "settings":
            _require(isinstance(control.get("patch"), dict) and control.get("revision") is not None, identity,
                     f"{item['id']} carries the exact Settings change and the revision it was read at")
    reminder = next((item for item in items if item["id"] == "schedule:manage-reminder"), None)
    _require(reminder and reminder["group"] == "scheduled" and reminder["name"] == "Reminder: Check the build" and reminder["on"],
             identity, f"a waiting reminder is listed under Scheduled for later in plain words: {reminder}")
    _require(reminder["control"] == {"op": "off", "label": "Cancel", "by": "service"}, identity, "a reminder is cancelled by its owner")
    return {"items": len(items), "on": result["on"], "groups": sorted({item["group"] for item in items})}


# ---------------------------------------------------------------- switch

def check_switch(service, root: Path) -> dict:
    identity = "manage.switch.owner-only"
    _schedule(service, "manage-cancel", "Look at the logs")
    _require(_items(service).get("schedule:manage-cancel", {}).get("on") is True, identity, "the follow-up is listed as waiting")
    cancelled = service.call("agents.switch", {"id": "schedule:manage-cancel"})
    _require(cancelled.get("ok") is True and cancelled["on"] is False and cancelled["item"] is None, identity,
             f"Cancel goes through the schedule owner and the item is gone from the list: {cancelled}")
    from .follow_ups import find
    stored = find(service.bus, "manage-cancel") or {}
    _require(stored.get("status") == "cancelled", identity, f"the schedule owner's own record says cancelled: {stored.get('status')}")
    try:
        service.call("agents.switch", {"id": "schedule:manage-cancel"})
        raise AssertionError("a second Cancel of the same item was accepted")
    except ValueError as error:
        _require("any more" in str(error), identity, f"a stale id is refused in plain words: {error}")

    off = service.call("agents.switch", {"id": "switch:fading-history"})
    from .fading_history import history_setting
    _require(off["on"] is False and history_setting(root).get("mode") == "full", identity, f"Turn off sets shorter history off: {off}")
    override = json.loads((root / ".agent_control" / "neyvia_context_history.json").read_text(encoding="utf-8"))
    _require(override.get("history") == "full", identity, "the choice is kept with this PC's state, never in config/")
    back = service.call("agents.switch", {"id": "switch:fading-history", "on": True})
    _require(back["on"] is True and history_setting(root).get("mode") != "full", identity, "Turn on puts it back")

    for own in ("switch:local-only", "switch:danger", "switch:nightshift", "switch:auto-archive", "switch:cli-updates"):
        try:
            service.call("agents.switch", {"id": own})
            raise AssertionError(f"{own} was switched by an agent")
        except PermissionError as error:
            _require("Settings" in str(error), identity, f"{own} is the person's own setting and points to Settings: {error}")
    try:
        service.call("agents.switch", {"id": "schedule:does-not-exist"})
        raise AssertionError("an unknown id was accepted")
    except ValueError:
        pass
    try:
        service.call("agents.switch", {"id": "switch:fading-history", "on": "yes"})
        raise AssertionError("a non-boolean on was accepted")
    except ValueError:
        pass
    return {"cancelled": "manage-cancel", "fading": [off["on"], back["on"]]}


# ---------------------------------------------------------------- Remove / Put back

def _held_run(service, run_id: str, status: str = "blocked") -> Path:
    from .neyvia_autopilot import storage
    path = storage(service) / (run_id + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"schema": "neyvia.autopilot.v1", "runId": run_id, "requestId": "manage-" + run_id[:6],
                                "text": "Rename the switch", "sessionId": "", "scopeTools": [], "status": status,
                                "items": [{"ask": "Rename it", "status": "pending"}], "models": [], "tokens": {},
                                "startedAt": time.time() - 900}), encoding="utf-8")
    return path


def _until(service, predicate, seconds: float = 30.0) -> dict:
    from .agents_overview import overview
    deadline = time.monotonic() + seconds
    graph = {}
    while time.monotonic() < deadline:
        graph = overview(service)
        if not graph.get("loading") and predicate(graph):
            return graph
        time.sleep(0.25)
    return graph


def check_remove(service) -> dict:
    from unittest.mock import patch
    from .agents_overview import check_graph
    from .neyvia_nightshift import call as nightshift_call
    identity = "manage.remove.until-new-activity"
    removed_file = Path(service.bus.root) / ".agent_control" / "agents_removed.json"
    present = lambda row_id: lambda graph: any(row["id"] == row_id for row in graph.get("nodes") or [])
    removed = lambda graph, row_id: next((entry for entry in graph.get("removed") or [] if entry["id"] == row_id), None)

    def nightshift(name, args):
        with patch("grant_agent.nightshift.workspace_for", lambda *a, **k: service):
            return nightshift_call(service, name, args)

    # A held Night Shift task: Remove hides it, Put back returns it, and new activity on it brings it back by itself.
    task = nightshift("nightshift.create", {"title": "Check the release notes", "prompt": "Read the release notes",
                                            "owner": "Paul", "folder": str(service.bus.root)})
    row_id = "nightshift:" + task["id"]
    graph = _until(service, present(row_id))
    row = next((row for row in graph.get("nodes") or [] if row["id"] == row_id), None)
    _require(row is not None and row["state"] != "working" and row["actions"].get("remove") is True, identity,
             f"a held task is listed with Remove: {row and (row['state'], row['actions'])}")
    answer = service.call("agents.dismiss", {"id": row_id})
    _require(answer.get("ok") is True and answer["removed"]["id"] == row_id, identity, "Remove is accepted")
    graph = _until(service, lambda graph: not present(row_id)(graph))
    _require(not present(row_id)(graph), identity, "the row is gone from What's running at once")
    _require((removed(graph, row_id) or {}).get("by") == "you", identity, f"it is listed under Removed: {graph.get('removed')}")
    check_graph(graph)  # the totals and parents still add up without it
    kept = next(item for item in nightshift("nightshift.tasks", {})["tasks"] if item["id"] == task["id"])
    _require(kept["status"] == task["status"], identity, "nothing is deleted or stopped: the task's own record is untouched")
    _require(row_id in json.loads(removed_file.read_text(encoding="utf-8")), identity, "the Remove survives a reload or restart (kept on this PC)")

    restored = service.call("agents.restore", {"id": row_id})
    _require(restored["restored"] is True, identity, "Put back is accepted")
    graph = _until(service, present(row_id))
    _require(present(row_id)(graph) and removed(graph, row_id) is None, identity, "Put back brings it back")

    service.call("agents.dismiss", {"id": row_id})
    _until(service, lambda graph: not present(row_id)(graph))
    time.sleep(1.2)  # new activity must be later than the Remove's own reading of the row
    nightshift("nightshift.edit", {"id": task["id"], "patch": {"title": "Check the release notes again"}, "expectedUpdatedAt": kept["updatedAt"]})
    graph = _until(service, present(row_id))
    _require(present(row_id)(graph), identity, "a removed task that changes comes back by itself")
    _require(row_id not in json.loads(removed_file.read_text(encoding="utf-8")), identity,
             "the spent Remove is forgotten, so a later change shows it again")

    # A held Autopilot run is removed through Autopilot's own Remove (the chat card's button): the run is marked
    # dismissed, never resumes, and is not put back. Status and receipts stay as recorded.
    run_id = "c" * 32
    run_row = "autopilot:" + run_id
    path = _held_run(service, run_id)
    graph = _until(service, present(run_row))
    answer = service.call("agents.dismiss", {"id": run_row})
    _require(answer.get("ok") is True and answer["removed"]["by"] == "autopilot", identity, f"Autopilot's own Remove is used: {answer}")
    graph = _until(service, lambda graph: not present(run_row)(graph))
    _require(not present(run_row)(graph) and (removed(graph, run_row) or {}).get("by") == "autopilot", identity,
             f"the run is gone and listed as removed from its chat: {graph.get('removed')}")
    record = json.loads(path.read_text(encoding="utf-8"))
    _require(record.get("dismissed") is True and record["status"] == "blocked", identity, "the run is marked removed; its status is kept")
    _require(run_row not in json.loads(removed_file.read_text(encoding="utf-8")), identity, "one Remove, kept by its owner")
    try:
        service.call("agents.restore", {"id": run_row})
        raise AssertionError("a removed Autopilot run was put back")
    except ValueError as error:
        _require("never resumes" in str(error), identity, f"Put back is refused in plain words: {error}")

    working = "autopilot:" + "f" * 32
    _held_run(service, "f" * 32, status="running")
    _until(service, present(working))
    try:
        service.call("agents.dismiss", {"id": working})
        raise AssertionError("a working row was removed")
    except ValueError as error:
        _require("Stop it first" in str(error), identity, f"a working row is refused in plain words: {error}")
    try:
        service.call("agents.dismiss", {"id": "autopilot:" + "d" * 32})
        raise AssertionError("an unknown row was removed")
    except ValueError:
        pass
    return {"task": row_id, "removedThenBack": True, "autopilot": run_row}


# ---------------------------------------------------------------- the pane's model

MODEL_SCRIPT = r"""
import { switchedOnView, controlKind, GROUP_ORDER } from %s;
const items = [
  { id: "a", group: "switches", name: "A", what: "x", on: true, control: { by: "settings" } },
  { id: "b", group: "services", name: "B", what: "x", on: true, control: { by: "service" } },
  { id: "a", group: "switches", name: "A twice", what: "x", on: true, control: { by: "settings" } },
  { id: "c", group: "scheduled", name: "C", what: "x", on: false, control: null },
  { id: "d", group: "nope", name: "D", what: "x", on: true, control: { by: "shell" } },
];
const view = switchedOnView({ items, errors: [{ group: "sharing", error: "x" }] });
console.log(JSON.stringify({ groups: view.groups.map(g => [g.key, g.items.map(i => i.id)]), off: view.off.map(i => i.id), on: view.on,
  summary: view.summary, errors: view.errors.length, kinds: items.map(controlKind), order: GROUP_ORDER,
  empty: switchedOnView(null).summary, none: switchedOnView({ items: [items[3]] }).summary }));
"""


def _iso_ago(seconds: float) -> str:
    return (datetime.now(timezone.utc) - timedelta(seconds=seconds)).isoformat(timespec="seconds").replace("+00:00", "Z")


def check_stop(service) -> dict:
    """Computer use is a What's running row whose Stop is the session's own End; a hill-climbing run is a Jobs row in
    Switched on whose Stop ends its worker for real (neyvia_evolver.cancel), never just the card that follows it."""
    import sys
    import psutil
    from .neyvia_cua import handle_command
    from .neyvia_evolver import _jobs, _worker_process, job
    identity = "manage.stop.computer-use-and-hill-climbing"
    root = Path(service.bus.root)
    sid = "s-" + "c" * 24
    folder = root / ".neyvia" / "cua"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "sessions.json").write_text(json.dumps({"sessions": [{
        "id": sid, "owner": {"chatId": "native", "app": "neyvia", "title": "Fill the expense form"}, "status": "active", "control": "agent",
        "pausedReason": None, "foreground": False, "allow": [{"app": "notepad.exe"}], "windows": [], "focusWindow": None, "approvals": [],
        "counts": {"agent": 4, "paul": 0}, "startedAt": _iso_ago(600), "lastActionAt": _iso_ago(60), "logSeq": 0}]}), encoding="utf-8")
    row_id = "cua:" + sid
    find = lambda graph: next((row for row in graph.get("nodes") or [] if row["id"] == row_id), None)
    graph = _until(service, lambda graph: find(graph) is not None)
    row = find(graph)
    _require(row is not None and row["source"] == "computer-use" and row["state"] == "working" and "notepad.exe" in (row["activity"] or ""), identity,
             f"a computer-use session is a working row that says which app it uses: {row and (row['source'], row['state'], row['activity'])}")
    _require(row["actions"]["stop"] == {"kind": "cua", "id": sid} and row["actions"]["watch"] and row["isAgent"] is False, identity,
             f"it carries Stop (the session's own End) and Watch, and is not counted as a second agent: {row['actions']}")
    ended = handle_command(root, "cua_end_command", {"sessionId": sid}, owner=True)
    _require(ended.get("status") == "ended", identity, "the session's own End ends it")
    graph = _until(service, lambda graph: (find(graph) or {}).get("state") == "ended")
    row = find(graph)
    _require(row is not None and row["state"] == "ended" and row["actions"]["stop"] is None, identity,
             f"after End the row says ended and has no Stop: {row and (row['state'], row['actions'])}")

    # A hill-climbing run: a stand-in worker this case starts (its command line matches the real --worker child).
    request = "manage-stop-run"
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", "-m", "grant_agent.neyvia_evolver", "--worker", str(root), request],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    try:
        with _jobs(root) as (db, _):
            db.execute("INSERT INTO jobs(id,domain,payload,state,pid,created) VALUES(?,?,?,?,?,?)",
                       (request, "manual_json_local_v1", json.dumps({"domain": "manual_json_local_v1", "maxTrials": 1}, sort_keys=True), "running", child.pid, time.time()))
        item = _items(service).get("evolver-job:" + request)
        _require(item is not None and item["group"] == "jobs" and item["on"] and item["control"] == {"op": "off", "label": "Stop", "by": "service"}, identity,
                 f"a running hill-climbing job is under Jobs in progress with Stop: {item}")
        _require("current version stays" in item["what"] and "evolver" not in item["what"].casefold(), identity, "it says in plain words what Stop does")
        answer = service.call("agents.switch", {"id": "evolver-job:" + request, "on": False})
        _require(answer.get("ok") is True and answer["item"] is None, identity, f"Stop is accepted and the job leaves the list: {answer.get('item')}")
        saved = job(root, request)["job"]
        _require(saved["state"] == "cancelled" and "Stopped by you" in (saved.get("error") or ""), identity, f"the job reads cancelled: {saved['state']}")
        _require(child.wait(timeout=15) is not None and _worker_process(child.pid) is None, identity, "the worker process is gone")
        again = None
        try:
            from .neyvia_evolver import cancel
            cancel(root, request)
        except ValueError as error:
            again = str(error)
        _require(again and "already ended" in again, identity, f"a second Stop is refused in plain words: {again}")
    finally:
        if child.poll() is None and psutil.pid_exists(child.pid):
            child.kill()
    mobile = _check_mobile_stop(service, identity)
    return {"computerUse": {"before": "working", "after": row["state"]}, "hillClimb": saved["state"], "workerExit": child.returncode,
            "mobile": mobile}


def _check_mobile_stop(service, identity) -> dict:
    """A Mobile Studio build through its real job runner: the program it runs is registered with the job (the runner's own
    _run), the job shows under Jobs in progress with Stop, Stop ends that program and leaves the job stopped."""
    import sys
    import psutil
    from . import neyvia_mobile_studio as ms
    root = Path(service.bus.root) / "manage-mobile-app"
    root.mkdir(parents=True, exist_ok=True)
    seen = {}

    def work(step):
        step("Running Gradle")
        seen["started"] = time.monotonic()
        ms._run([sys.executable, "-c", "import time; time.sleep(120)"], timeout=180)
        return {"artifact": "never reached"}

    started = ms._start_job(service, "build", "android", root, work, 0)
    job_id = started["job"]["id"]
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline and not [p for p in ms._children.get(job_id) or [] if p.poll() is None]:
        time.sleep(0.1)
    programs = [p.pid for p in ms._children.get(job_id) or [] if p.poll() is None]
    _require(programs, identity, "the build's program is running and registered with its job")
    item = _items(service).get("mobile-job:" + job_id)
    _require(item is not None and item["group"] == "jobs" and item["control"] == {"op": "off", "label": "Stop", "by": "service"}
             and item["name"] == "Mobile Studio: building the Android app" and item["pane"] == "app:mobile-studio", identity,
             f"a running Mobile Studio build is under Jobs in progress with Stop: {item}")
    _require("what was already built is kept" in item["what"], identity, "it says in plain words what Stop does")
    answer = service.call("agents.switch", {"id": "mobile-job:" + job_id, "on": False})
    _require(answer.get("ok") is True and answer["item"] is None, identity, f"Stop is accepted and the build leaves the list: {answer.get('item')}")
    record = ms.job_record(service, job_id)
    _require(record["status"] == "stopped" and record["step"] == "Stopped by you", identity, f"the job reads stopped: {record['status']}")
    _require(not any(psutil.pid_exists(pid) and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE for pid in programs), identity,
             "the program the build started is gone")
    refused = ms.stop(service, {"job": job_id})
    _require(refused["ok"] is False and "isn't running any more" in refused["error"], identity, f"a second Stop is refused in plain words: {refused}")
    return {"status": record["status"], "ended": len(programs)}


def _held_candidate(root: Path, identity: str, title: str, patch_text: str) -> dict:
    import hashlib
    from . import rsi_loop
    folder = rsi_loop.base_dir(root) / identity
    folder.mkdir(parents=True, exist_ok=True)
    patch = folder / "candidate.patch"
    patch.write_text(patch_text, encoding="utf-8", newline="\n")
    return rsi_loop._save(root, {"id": identity, "kind": "repair", "title": title, "brief": "Fix it", "weakness": {"id": "wk-" + identity[-10:], "title": title},
                                 "area": "manage", "contracts": ["manage.switched-on.model"], "folder": str(root), "files": ["notes.txt"],
                                 "patch": str(patch), "patchSha256": hashlib.sha256(patch_text.encode("utf-8")).hexdigest(),
                                 "measure": {"before": "1 failing check", "after": "0 failing checks"},
                                 "isolation": {"path": str(rsi_loop.worktrees_dir(root) / identity), "isolated": True}},
                          "held", ("held", {"why": "unsure"}), decision={"decision": "hold", "why": "unsure", "route": "escalate"}, reason="LAYA unsure: your call")


def check_rsi(service) -> dict:
    """What got better lists a built change held for the owner first, with Keep (only while its verified patch is intact)
    and Don't keep; Don't keep (op decline) ends it for good: declined, out of the card and the Night Shift report's
    Needs you, its suggestion dismissed, and LAYA taught hold. A decided or promoted change is refused in plain words."""
    from unittest.mock import patch as mock
    from .nightshift import nightshift_for
    identity = "manage.rsi.keep-or-decline"
    root = Path(service.bus.root)
    with mock("grant_agent.nightshift.workspace_for", lambda *a, **k: service):
        night = nightshift_for(root, service.backend)
        return _check_rsi(service, night, root, identity)


def _check_rsi(service, night, root, identity) -> dict:
    from . import neyvia_suggest, rsi_loop
    from .nightshift_recap import build as recap
    patch = "diff --git a/notes.txt b/notes.txt\nnew file mode 100644\n--- /dev/null\n+++ b/notes.txt\n@@ -0,0 +1 @@\n+kept\n"
    held = _held_candidate(root, "cand-" + "a" * 12, "Fix: the switch label", patch)
    suggestion = neyvia_suggest.propose(root, {"title": "Fix: the switch label", "brief": "Fix it", "why": "Found by the self-improvement loop",
                                               "project": None, "autoEligible": False}, source="rsi")["suggestion"]
    held = rsi_loop._save(root, held, None, None, suggestionId=suggestion["id"])
    broken = _held_candidate(root, "cand-" + "b" * 12, "Fix: the timer chip", patch)
    Path(broken["patch"]).write_text(patch + "+changed afterwards\n", encoding="utf-8")
    history = service.call("rsi.history", {})
    rows = {row["id"]: row for row in history["rows"]}
    _require(history["waiting"] == 2 and [row["state"] for row in history["rows"][:2]] == ["held", "held"], identity,
             f"held changes come first in What got better: {[(row['id'], row['state']) for row in history['rows']]}")
    _require(rows[held["id"]]["canKeep"] is True and rows[held["id"]]["canDecline"] is True and rows[held["id"]]["canRollBack"] is False, identity,
             f"a held change with its verified patch offers Keep and Don't keep: {rows[held['id']]}")
    _require(rows[broken["id"]]["canKeep"] is False and "no longer go live" in rows[broken["id"]]["reason"], identity,
             "a held change whose patch changed cannot be kept and says why")
    needs = [row for row in recap(night)["needsYou"] if row.get("id") == held["id"]]
    _require(needs and needs[0]["action"] == "rsi" and needs[0].get("state") == "held", identity, f"the Night Shift report asks for it with its state: {needs}")
    answer = rsi_loop.request(night, {"op": "decline", "candidateId": held["id"]})
    _require(answer["candidate"]["state"] == "declined" and answer["candidate"]["reason"] == "Not kept: you said no", identity,
             f"Don't keep ends it as declined: {answer['candidate']['state']}")
    _require(neyvia_suggest.get(root, suggestion["id"])["status"] == "dismissed", identity, "its suggestion is dismissed")
    _require(any(event["kind"] == "declined" for event in rsi_loop.events(root, held["id"])), identity, "the decision is in the candidate's events")
    after = service.call("rsi.history", {})
    _require(held["id"] not in {row["id"] for row in after["rows"]} and after["waiting"] == 1, identity, "it leaves What got better")
    needs = [row for row in recap(night)["needsYou"] if row.get("id") == held["id"]]
    _require(not needs, identity, "and the Night Shift report's Needs you")
    refusals = []
    for state, op in (("declined", "decline"), ("promoted", "decline")):
        target = rsi_loop.get(root, held["id"]) if state == "declined" else rsi_loop._save(root, broken, "promoted", None, promotedAt="2026-10-15T12:00:00Z")
        try:
            rsi_loop.request(night, {"op": op, "candidateId": target["id"]})
            refusals.append(None)
        except ValueError as error:
            refusals.append(str(error))
    _require(refusals[0] and refusals[0].startswith("Already decided") and refusals[1] and "rolled back instead" in refusals[1], identity,
             f"a decided or promoted change is refused in plain words: {refusals}")
    _require(rsi_loop.LABEL_FOR["decline"] == "hold" and "declined" in rsi_loop.STATES, identity, "LAYA learns hold from Don't keep")
    return {"waitingBefore": history["waiting"], "waitingAfter": after["waiting"], "refusals": refusals}


def check_model() -> dict:
    identity = "manage.switched-on.model"
    script = MODEL_SCRIPT % json.dumps((WEB / "nxSwitchedOnModel.js").resolve().as_uri())
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    out = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, encoding="utf-8", timeout=60, check=True,
                         **hidden_windows_subprocess_kwargs())
    view = json.loads(out.stdout.strip().splitlines()[-1])
    _require(view["groups"] == [["services", ["b"]], ["switches", ["a", "d"]]], identity, f"groups keep a fixed order, each id once: {view['groups']}")
    _require(view["off"] == ["c"] and view["on"] == 3, identity, "what is off folds under the list")
    _require(view["kinds"] == ["settings", "service", "settings", None, None], identity, "only the three known controls are buttons")
    _require(view["summary"].startswith("3 things are on.") and view["none"] == "Nothing extra is switched on."
             and view["empty"].startswith("Reading"), identity, f"the summary says how many are on in plain words: {view}")
    _require(view["errors"] == 1, identity, "an unreadable owner is shown, never hidden")
    pane = (WEB / "NxSwitchedOn.jsx").read_text(encoding="utf-8")
    overview = (WEB / "NxAgentsOverview.jsx").read_text(encoding="utf-8")
    _require("NxSwitchedOn" in overview and "removeRow" in overview, identity, "Activity opens Running in the background and offers Remove")
    _require("Put back" in pane and "comes back by itself" in pane, identity, "Removed rows say they return and offer Put back")
    return view


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    from .proofs_local_session_fixture import service_for
    root = (Path(scratch or tempfile.mkdtemp(prefix="proofs-manage-")) / "manage").resolve()
    root.mkdir(parents=True, exist_ok=True)
    service, broker, _transport = service_for(root)
    cases = []
    try:
        if wants("manage.switched-on.plain-controls"):
            checked(cases, "manage.list", "manage.switched-on.plain-controls", check_list, service)
        if wants("manage.switch.owner-only"):
            checked(cases, "manage.switch", "manage.switch.owner-only", check_switch, service, root)
        if wants("manage.remove.until-new-activity"):
            checked(cases, "manage.remove", "manage.remove.until-new-activity", check_remove, service)
        if wants("manage.switched-on.model"):
            checked(cases, "manage.model", "manage.switched-on.model", check_model)
        if wants("manage.rsi.keep-or-decline"):
            checked(cases, "manage.rsi", "manage.rsi.keep-or-decline", check_rsi, service)
        if wants("manage.stop.computer-use-and-hill-climbing"):
            checked(cases, "manage.stop", "manage.stop.computer-use-and-hill-climbing", check_stop, service)
    finally:
        broker.close()
        service.close()
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]})}
