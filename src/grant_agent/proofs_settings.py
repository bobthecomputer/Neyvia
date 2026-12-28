"""Canonical Settings contracts checked inside its existing SQLite transaction."""
from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

CONTRACTS = ("settings.revision-cas", "settings.invalid-preserves", "settings.canonical-mirrors",
             "settings.night-policy-event", "settings.legacy-theme", "settings.view-durable",
             "settings.local-only-blocks", "settings.proposal-gated")
NETWORK_ATTEMPTS = ("tcp", "connect_ex", "ipv6", "udp", "dns", "http", "https", "child", "conpty_child", "async_tcp")
# Local-only is process-wide, so the network check runs in its own short-lived Python process on a scratch root:
# turning it on there can never block the service or job that runs this self-check.
_LOCAL_ONLY_CHILD = r"""
import json, sys
sys.path.insert(0, sys.argv[1])
from grant_agent.neyvia_workspace_tools import WorkspaceTools
from grant_agent.neyvia_settings import SettingsConflict, call, get, update
service = WorkspaceTools(sys.argv[2])
out = {}
try:
    try:
        call(service, "settings.network_check", {})
    except SettingsConflict as error:
        out["whileOff"] = {"refused": True, "error": str(error)}
    else:
        out["whileOff"] = {"refused": False}
    update(service, {"localOnly": True}, get(service)["revision"])
    out["on"] = call(service, "settings.network_check", {})
    update(service, {"localOnly": False}, get(service)["revision"])
    out["afterOff"] = get(service)["network"]
finally:
    service.close()
print(json.dumps(out))
"""


def require(condition, contract, detail):
    if not condition:
        raise ValueError(f"Contract {contract}: {detail}")


def snapshot(db):
    keys = ("settings", "cleanupPolicy", "nightshift.resources", "density", "theme")
    return {"state": {row["key"]: row["value"] for row in db.execute(
        "SELECT key,value FROM state WHERE key IN (?,?,?,?,?)", keys)},
        "events": db.execute("SELECT COUNT(*) FROM events").fetchone()[0]}


def check_revision(expected, actual):
    if expected is not None and (type(expected) is not int or expected != actual):
        from .neyvia_settings import SettingsConflict
        raise SettingsConflict("Settings changed. Refresh and retry with the current revision.")


def check_rejection(db, before):
    require(snapshot(db) == before, "settings.invalid-preserves", "rejected patch changed canonical state or emitted events")


def check_committed(db, patch, value, previous_revision, revision, events):
    from .neyvia_settings import THEMES
    stored = {row["key"]: json.loads(row["value"]) for row in db.execute(
        "SELECT key,value FROM state WHERE key IN ('settings','cleanupPolicy','nightshift.resources','density','theme')")}
    require(revision == previous_revision + 1 and stored["settings"] == {**value, "revision": revision},
            "settings.revision-cas", "successful update must persist exactly one revision increment")
    expected = {"cleanupPolicy": value["cleanup"], "nightshift.resources": value["nightShift"],
                "density": {"level": value["density"]}, "theme": THEMES[value["theme"]]}
    require(all(stored[key] == wanted for key, wanted in expected.items()),
            "settings.canonical-mirrors", "canonical policy and legacy view storage disagree")
    resource_events = [event for event in events if event["action"] == "nightshift.resources.updated"]
    require(len(resource_events) == int("nightShift" in patch) and (not resource_events or resource_events[0]["payload"] == value["nightShift"]),
            "settings.night-policy-event", "night-policy update must emit exactly its saved normalized policy")
    for event in events:
        persisted = db.execute("SELECT action,payload FROM events WHERE id=?", (int(event["id"]),)).fetchone()
        require(persisted is not None and persisted["action"] == event["action"] and json.loads(persisted["payload"]) == event["payload"],
                "settings.night-policy-event", "returned event differs from persisted transaction event")
    require(stored["theme"] == THEMES[value["theme"]], "settings.legacy-theme", "legacy theme differs from canonical preference")


def check_view(bus, key, requested):
    require(bus.get(key) == requested, "settings.view-durable", "view preference must be durable before returning success")


def self_check(root):
    from .neyvia_workspace_tools import WorkspaceTools
    from .neyvia_settings import get, update, SettingsConflict
    started = time.perf_counter()
    base = Path(root).resolve()
    base.mkdir(parents=True, exist_ok=True)
    scratch = Path(tempfile.mkdtemp(prefix="settings-", dir=base))
    service = WorkspaceTools(scratch)
    cases = []

    def run(identity, contracts, action):
        from .contract_gate import wants
        if not wants(contracts):
            return
        try:
            action()
            cases.append({"id": identity, "contracts": contracts, "ok": True})
        except Exception as error:
            cases.append({"id": identity, "contracts": contracts, "ok": False, "error": str(error)})

    def observed_storage():
        with service.bus.connect() as db:
            return snapshot(db)

    def budgets():
        patch = {"nightShift": {"perHarnessBudgets": {"codex": {"maxTokens": 1234, "maxSeconds": 120}},
                 "maxNightSeconds": 300, "quietGpuHours": {"start": "22:00", "end": "06:00", "timeZone": "UTC"}}}
        before = get(service)
        saved = update(service, patch, before["revision"])
        policy = service.bus.get("nightshift.resources")
        require(all(policy[key] == item for key, item in patch["nightShift"].items()), "settings.canonical-mirrors", "night budgets/quiet hours changed")
        require(saved["revision"] == before["revision"] + 1, "settings.revision-cas", "revision did not increment once")
        resource_events = [event for event in saved["events"] if event["action"] == "nightshift.resources.updated"]
        require(len(resource_events) == 1 and resource_events[0]["payload"] == policy, "settings.night-policy-event", "night budget event mismatch")
        state = observed_storage()
        try:
            update(service, {"density": "grove"}, before["revision"])
        except SettingsConflict:
            pass
        else:
            raise ValueError("Stale Settings revision was accepted")
        require(observed_storage() == state and get(service)["settings"]["nightShift"] == policy, "settings.invalid-preserves", "stale update changed saved state")

    def invalid(patch):
        revision, state = get(service)["revision"], observed_storage()
        try:
            update(service, patch, revision)
        except ValueError:
            pass
        else:
            raise ValueError("Invalid night controls were accepted")
        require(observed_storage() == state and get(service)["revision"] == revision, "settings.invalid-preserves", "invalid controls wrote state/events")

    def legacy():
        result = service.call("view.theme", {"theme": "light"})
        require(result["ok"] and result["theme"] == "light" and get(service)["settings"]["theme"] == "morning", "settings.legacy-theme", "legacy theme changed a parallel preference")
        require(service.call("view.ambient", {"on": False})["ok"] and service.bus.get("ambient") is False, "settings.view-durable", "ambient preference not saved")
        require(service.call("view.transparency", {"level": "summaries"})["ok"] and service.bus.get("transparency") == "summaries", "settings.view-durable", "transparency preference not saved")

    manual_receipts = []

    def manual_startup():
        from .native_tools import NativeToolRegistry
        from . import neyvia_manuals
        from .neyvia_settings import call
        registry = NativeToolRegistry(scratch)

        def dispatch(tool, args, action_id=""):
            require(tool.startswith("neyvia.settings."), "settings.startup-scope", "out-of-area startup action")
            return call(service, tool[len("neyvia."):], args)

        observed = neyvia_manuals.call(service, "manual.observe", {"id": "settings", "state": "current"}, dispatcher=dispatch, registry=registry)
        require(observed.get("ok"), "settings.startup-observer", "current Settings observer failed")
        # record-setup-request reads the request time back through Settings; reenter-setup's own check needs the Setup
        # screen mounted in an open window, which a headless self-check does not have.
        completed = neyvia_manuals.call(service, "manual.run", {"id": "settings", "procedure": "record-setup-request", "inputs": {}}, dispatcher=dispatch, registry=registry)
        require(completed.get("ok") and completed.get("status") == "completed" and all(row["passed"] for row in completed["checks"]),
                "settings.startup-goal", f"setup procedure failed: {completed.get('error')}")
        manual_receipts.extend([{"id": "settings", "chapter": "overview", "observer": "current", "ok": True},
                                {"id": "settings", "chapter": "overview", "procedure": "record-setup-request", "runId": completed["runId"], "checks": len(completed["checks"]), "ok": True}])

    def local_only_blocks():
        import subprocess
        import sys
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        from .manual_check_proof import require as check_proves
        child_root = Path(tempfile.mkdtemp(prefix="local-only-", dir=base))
        done = subprocess.run([sys.executable, "-c", _LOCAL_ONLY_CHILD, str(Path(__file__).resolve().parents[1]), str(child_root)],
                              capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL, **hidden_windows_subprocess_kwargs())
        require(done.returncode == 0, "settings.local-only-blocks", f"network check process failed: {done.stderr[-400:]}")
        out = json.loads(done.stdout.strip().splitlines()[-1])
        require(out["whileOff"]["refused"], "settings.local-only-blocks", "the check ran while local-only was off")
        real = {"ok": True, **out["on"]} if "ok" not in out["on"] else out["on"]
        names = [row["name"] for row in real["checks"]]
        require(sorted(names) == sorted(NETWORK_ATTEMPTS) and all(row["blocked"] is True for row in real["checks"]) and real["ok"] is True,
                "settings.local-only-blocks", f"not every attempt was refused: {real['checks']}")
        require(real["network"]["blockedAttempts"] >= len(NETWORK_ATTEMPTS), "settings.local-only-blocks", "the policy counted fewer refusals than attempts")
        require(out["afterOff"]["localOnly"] is False, "settings.local-only-blocks", "local-only stayed on in the check process")
        got_through = {**real, "ok": False, "checks": [{"name": "tcp", "blocked": False, "error": "TimeoutError"}, *real["checks"][1:]]}
        nine = {**real, "checks": [row for row in real["checks"] if row["name"] != "async_tcp"]}
        off = {**real, "network": {**real["network"], "localOnly": False}}
        proof = check_proves("settings", "overview", "all-blocked", real, misses=[got_through, nine, off], tool="neyvia.settings.network_check")
        manual_receipts.append({**proof, "ok": True})

    def proposal_gated():
        from .neyvia_settings import call
        from .manual_check_proof import require as check_proves
        revision, state = get(service)["revision"], observed_storage()
        patch = {"density": "workshop" if get(service)["settings"]["density"] != "workshop" else "calm"}
        asked = call(service, "settings.propose", {"patch": patch, "expectedRevision": revision})
        require(asked["status"] == "approval_required" and asked.get("approvalId"), "settings.proposal-gated", f"proposal did not wait for the owner: {asked}")
        require(observed_storage()["state"] == state["state"] and get(service)["revision"] == revision,
                "settings.proposal-gated", "a proposal changed Settings before approval")
        before_approval = {"ok": True, **get(service)}
        service.approve(asked["approvalId"])
        retried = call(service, "settings.propose", {"patch": patch, "expectedRevision": revision})
        require(retried["status"] == "approved" and retried["revision"] == revision + 1 and retried["settings"]["density"] == patch["density"],
                "settings.proposal-gated", f"retry after approval did not return the applied receipt: {retried.get('status')}")
        fresh = {"ok": True, **get(service)}
        require(fresh["settings"]["density"] == patch["density"], "settings.proposal-gated", "approved change is not what Settings reads")
        proof = check_proves("settings", "overview", "applied", fresh, results={"proposal": retried}, misses=[before_approval], tool="neyvia.settings.get")
        manual_receipts.append({**proof, "ok": True})

    try:
        run("local_only_refuses_all_ten_attempts", ["settings.local-only-blocks"], local_only_blocks)
        run("proposal_waits_for_owner_then_reads_back", ["settings.proposal-gated"], proposal_gated)
        run("test_settings_preserve_night_budgets_quiet_hours_and_revision", list(CONTRACTS[:4]), budgets)
        for index, patch in enumerate([
            {"nightShift": {"perHarnessBudgets": {"codex": {"maxTokens": True}}}},
            {"nightShift": {"quietGpuHours": {"start": "24:01", "end": "06:00", "timeZone": "UTC"}}},
            {"nightShift": {"maxNightSeconds": 0}},
        ]):
            run(f"test_settings_reject_invalid_night_controls_without_writes[patch{index}]", ["settings.invalid-preserves"], lambda patch=patch: invalid(patch))
        run("test_legacy_theme_action_updates_canonical_preferences", ["settings.legacy-theme", "settings.view-durable"], legacy)
        run("grounded_settings_observer_and_procedure", [], manual_startup)
    finally:
        service.close()
    return {"ok": all(case["ok"] for case in cases), "contracts": list(CONTRACTS), "cases": cases,
            "failures": [case for case in cases if not case["ok"]], "durationMs": round((time.perf_counter() - started) * 1000, 3),
            "scratchRoot": str(scratch), "manualReceipts": manual_receipts,
            "frontier": "Seven catalog/native-launch/policy lifecycle cases remain unmapped; retain the test file."}
