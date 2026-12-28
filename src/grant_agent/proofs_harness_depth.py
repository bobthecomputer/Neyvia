"""Contracts for the harness depth audit (plan 36): a proof area's own last verification is observable, and every manual
check that observes one requires that area's own row and that manual's own contracts, in either row shape.

``neyvia.verify.status`` answers for whatever ran last; manuals that claim an outcome must instead read the receipt of
the area that proves it. Every case runs the real verifier worker or the real check evaluator on a scratch root."""
from __future__ import annotations

import io
import json
import os
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONTRACTS = ("proofs.area-receipt", "proofs.observed-checks-bound", "agents.message.any-session-id", "proofs.stale-manual-isolated",
             "proofs.campaign-pins-declarations", "proofs.stale-manual-chat-start", "update.apply.stale-manuals-refused",
             "native.provider-key-rejected", "attention.scripted-runs-quiet", "cl.bare-change-host-checked", "cl.plan-runs-nothing", "cl.answers-in-time", "cl.help-opens-with-real-calls",
             "cl.no-dead-ends", "cl.checked-change-closes-itself", "cl.failure-says-why", "manual.drift-named-in-one-pass", "cl.describe-levels",
             "cl.lines-refusal-actionable", "cl.procedure-own-goal-not-copyable", "native.search-bounded", "native.read-outside-explained", "native.blocked-escalates", "manual.index-bounded")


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


def area_receipt_case(base: Path) -> dict:
    """Two real verifier runs of different areas: each keeps its own receipt, and neyvia.verify.area reads exactly it."""
    from .proof_readiness import area_receipt
    from .proof_verifier import run_verification
    from .neyvia_workspace_tools import workspace_for
    identity = "proofs.area-receipt"
    workspace = base / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_GATE_CONTRACTS")
    os.environ["NEYVIA_GATE_CONTRACTS"] = json.dumps(["workflow.panel.in-chat", "suggest.card.laya-verdict"])  # two fast real cases
    try:
        first = run_verification(workspace, areas=["workflows"], include_manuals=False, timeout_seconds=600)
        second = run_verification(workspace, areas=["suggest"], include_manuals=False, timeout_seconds=600)
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_GATE_CONTRACTS", None)
        else:
            os.environ["NEYVIA_GATE_CONTRACTS"] = previous
    latest = json.loads((workspace / ".agent_control/proofs/latest.json").read_text(encoding="utf-8"))
    _require([row["area"] for row in latest["areas"]] == ["suggest"], identity, f"latest.json holds only the newest run: {[row['area'] for row in latest['areas']]}")
    earlier = area_receipt(workspace, "workflows")
    _require(earlier is not None and earlier["area"] == "workflows" and earlier["at"] == first["at"], identity,
             f"the earlier area keeps its own receipt after another area ran: {str(earlier)[:300]}")
    _require(earlier["ok"] is True and "workflow.panel.in-chat" in [item if isinstance(item, str) else item.get("id") for item in earlier.get("contracts") or []], identity, f"the receipt carries that run's result and contracts: {earlier.get('contracts')}")
    suggest = area_receipt(workspace, "suggest")
    _require(suggest is not None and suggest["at"] == second["at"] and suggest["area"] == "suggest", identity, "the newer area answers with its own row")
    _require(area_receipt(workspace, "never-ran") is None, identity, "an area that never ran has no receipt")
    try:
        area_receipt(workspace, "../latest")
        _require(False, identity, "a path-like area name is refused")
    except ValueError:
        pass
    service = workspace_for(workspace)
    from .native_tools import NativeToolRegistry as Registry
    answered = Registry(workspace).call("neyvia.verify.area", {"area": "workflows"})
    answered = answered.get("result", answered) if isinstance(answered, dict) and "result" in answered and "area" not in answered else answered
    _require(answered.get("available") is True and (answered.get("area") or {}).get("at") == first["at"], identity,
             f"neyvia.verify.area returns the workflows receipt through the live tool registry: {str(answered)[:300]}")
    missing = Registry(workspace).call("neyvia.verify.area", {"area": "never-ran"})
    missing = missing.get("result", missing) if isinstance(missing, dict) and "result" in missing and "available" not in missing else missing
    _require(missing.get("available") is False and missing.get("area") is None and "runner" not in missing, identity,
             "a never-run area answers available:false")
    # Every manifested area is either run by an area worker (so it gets a receipt) or named as the gate's own step.
    from .contract_gate import proof_manifest_rows
    from .proof_verifier import ADAPTERS, RUNNERS
    gate_owned = sorted(row["area"] for row in proof_manifest_rows() if row["area"] not in ADAPTERS and row["area"] not in RUNNERS)
    _require(set(gate_owned) <= {"build", "fast-ui"}, identity, f"manifested areas with no runner: {gate_owned}")
    for name in gate_owned:
        owned = Registry(workspace).call("neyvia.verify.area", {"area": name})
        owned = owned.get("result", owned)
        _require(owned.get("available") is False and owned.get("runner"), identity, f"verify.area names the runner of the gate-run area {name}: {owned}")
    service.close()
    return {"workflowsAt": earlier["at"], "suggestAt": suggest["at"], "workflowsContracts": earlier["contracts"], "gateOwnedAreas": gate_owned}


def _observed_checks():
    from .cl.manuals import cl_to_manual
    for path in sorted((REPO / "manuals/cl").glob("*.cl")):
        text = path.read_text(encoding="utf-8")
        if '"tool":"neyvia.verify.area"' not in text:
            continue
        data = cl_to_manual(text)
        for chapter, body in data["chapters"].items():
            for key, row in body["checks"].items():
                if row["tool"] == "neyvia.verify.area":
                    yield data["id"], chapter, key, row


def _ids(schema) -> list[str]:
    found = []
    if isinstance(schema, dict):
        if "contains" in schema and isinstance(schema["contains"], dict):
            options = schema["contains"].get("anyOf") or [schema["contains"]]
            found += [option["const"] for option in options if isinstance(option.get("const"), str)]
        for value in schema.values():
            found += _ids(value)
    elif isinstance(schema, list):
        for value in schema:
            found += _ids(value)
    return list(dict.fromkeys(found))


def observed_checks_case() -> dict:
    """Every verify.area check names a real area and that area's own contracts; it passes on a passing row in either
    shape and fails when the area failed, a named contract failed, or another area's row comes back."""
    from .contract_gate import proof_manifest_rows
    from .manual_check_proof import evaluate
    identity = "proofs.observed-checks-bound"
    areas = {row["area"]: {item["id"] for item in row.get("contracts", [])} for row in proof_manifest_rows()}
    seen = []
    for manual, chapter, key, row in _observed_checks():
        name = row["args"]["area"]
        _require(name in areas, identity, f"{manual}/{chapter}/{key} observes an unknown area {name}")
        ids = _ids(row["expect"])
        _require(set(ids) <= areas[name], identity, f"{manual}/{chapter}/{key} requires contracts that area {name} does not run: {sorted(set(ids) - areas[name])}")
        listed = ids or sorted(areas[name])[:1]

        def answer(contracts, *, ok=True, area=name):
            return {"ok": True, "available": True, "area": {"area": area, "ok": ok, "at": "2026-10-15T00:00:00Z", "contracts": contracts}}
        verdict = lambda observed: evaluate(manual, chapter, key, observed)["passed"]
        # A check that also requires the area's evidence rows (checks, paths, ...) is stricter than a contracts-only row
        # can satisfy; its passing case is its own contract's job. Its failure cases are still required below.
        schema = (row["expect"] or {}).get("schema") or {}
        richer = sorted(set(((schema.get("properties") or {}).get("area") or {}).get("properties") or {}) - {"area", "ok", "at", "contracts"})
        if not richer:
            _require(verdict(answer(listed)) and verdict(answer([{"id": item, "status": "passed"} for item in listed])), identity,
                     f"{manual}/{chapter}/{key} fails on a passing row of its own area")
        _require(not verdict(answer(listed, ok=False)), identity, f"{manual}/{chapter}/{key} passes when its area failed")
        _require(not verdict({"ok": True, "available": False, "area": None}), identity, f"{manual}/{chapter}/{key} passes when its area never ran")
        if ids:
            broken = [{"id": item, "status": "passed"} for item in ids[1:]] + [{"id": ids[0], "status": "failed"}]
            _require(not verdict(answer(broken)) and not verdict(answer(ids[1:])), identity,
                     f"{manual}/{chapter}/{key} passes while its own contract {ids[0]} failed or is missing")
        seen.append({"check": f"{manual}/{chapter}/{key}", "area": name, "contracts": len(ids), **({"alsoRequires": richer} if richer else {})})
    _require(len(seen) >= 15, identity, f"the in-scope manuals observe their areas: {len(seen)} checks")
    return {"checks": len(seen), "manuals": sorted({row["check"].split("/")[0] for row in seen}), "withoutOwnContracts": [row["check"] for row in seen if not row["contracts"]],
            "evidenceBound": [row["check"] for row in seen if row.get("alsoRequires")]}


def message_any_id_case(base: Path) -> dict:
    """A message addressed by a session's own id lands on that session's canonical identity, returns the delivery event
    id, and agents.deliveries answers for it under either form, so the agents manual's send-message check passes for a
    raw id too; a running session of any app is found by its own id."""
    import uuid
    from unittest import mock
    from . import claude_code_activity, claude_code_mods
    from .agents_message import deliveries
    from .connected_sessions.authors import automation, sender_scope
    from .connected_sessions.claude_items import session_identity
    from .connected_sessions.model import Capabilities, SessionSummary
    from .manual_check_proof import require
    from .neyvia_agents_tools import call
    from .proofs_local_session_fixture import service_for
    identity = "agents.message.any-session-id"
    root = base / "message"
    root.mkdir(parents=True, exist_ok=True)
    service, broker, transport = service_for(root, "claude-code")
    try:
        raw, neighbour = str(uuid.uuid4()), str(uuid.uuid4())
        canonical = session_identity(raw)
        for chat in (canonical, session_identity(neighbour)):
            transport.sessions[chat] = SessionSummary(id=chat, app="claude-code", title="Local transport fixture", cwd=str(root),
                                                      capabilities=Capabilities(continue_session=True, stop=True))
        inputs = {"to": raw, "text": "Please re-run the failing step", "sender": "You", "requestId": "any-session-id-2"}
        send = lambda request, text: claude_code_mods.call(  # noqa: E731
            service, "message", {"to": raw, "text": text, "from": inputs["sender"], "requestId": request, "waitSeconds": 60})
        earlier = send("any-session-id-1", "an earlier note")
        before = call(service, "agents.deliveries", {"to": raw, "requestId": "any-session-id-1"})
        _require(earlier.get("delivered") and before["lastId"] == earlier.get("eventId") and before["last"]["to"] == canonical,
                 identity, f"the earlier delivery to the raw id reads back under it: {earlier} {before}")
        sent = send(inputs["requestId"], inputs["text"])
        _require(sent.get("delivered") and sent.get("session") == canonical and isinstance(sent.get("eventId"), int) and sent["eventId"] > before["lastId"],
                 identity, f"the send names the canonical session and its own event id: {sent}")
        asked = {"to": raw, "requestId": inputs["requestId"]}
        after = call(service, "agents.deliveries", asked)
        both = call(service, "agents.deliveries", {**asked, "to": canonical})
        _require(after == both and after["lastId"] == sent["eventId"] and after["last"]["to"] == canonical, identity,
                 f"both forms of the session read the same event: {after} {both}")
        stored = deliveries(root, raw)
        _require(stored["lastId"] == sent["eventId"] and stored["last"]["to"] == raw and stored["last"]["session"] == canonical, identity,
                 f"the record answers in the form asked and names the session: {stored}")
        other = call(service, "agents.deliveries", {"to": session_identity(neighbour)})
        _require(other == {"lastId": 0, "last": None}, identity, f"another session's id sees none of it: {other}")

        def refused(asked, words):
            try:
                return f"answered {call(service, 'agents.deliveries', asked)}"
            except PermissionError as exc:
                return "" if words in str(exc) else str(exc)
        unknown = refused({"to": str(uuid.uuid4())}, "No chat Neyvia knows has the id")
        _require(not unknown, identity, f"an id no chat has is refused, never read as an empty history: {unknown}")
        # Reading is open to every chat Neyvia knows; the receipt of a request belongs to the chat that sent it.
        with sender_scope(automation("mcp", canonical)):
            stranger = refused(asked, "This sender has no message with requestId")
        _require(not stranger, identity, f"another sender cannot claim the request: {stranger}")
        check = require("agents", "live-overview", "message-delivered", after, inputs=inputs, results={"before": before, "delivery": sent},
                        root=root, tool="neyvia.agents.deliveries", args=asked, misses=[
                            before, {key: value for key, value in after.items() if key != "receipt"},
                            {**after, "receipt": {**after["receipt"], "status": "queued"}},
                            {**after, "receipt": {key: value for key, value in after["receipt"].items() if key != "eventId"}},
                            {**after, "receipt": {key: value for key, value in after["receipt"].items() if key != "writer"}}])
        # Resolution: a running Codex session is found by its own thread id (stand-in: the broker's active-run row).
        thread = str(uuid.uuid4())
        running = {"sessionId": f"external:codex:{uuid.uuid4().hex[:8]}:{thread}", "app": "codex", "runId": "run-" + thread[:8], "state": "running"}
        with mock.patch.object(claude_code_activity, "_active_runs", lambda _broker: [running]):
            found = claude_code_activity._resolve(service, thread)
            prefix = claude_code_activity._resolve(service, thread[:12])
        _require(found[0] == running["sessionId"] and prefix[0] == running["sessionId"], identity,
                 f"a running Codex session resolves by its own id and an 8+ character prefix: {found} {prefix}")
        return {"raw": raw, "session": canonical, "eventIds": [before["lastId"], sent["eventId"]], "check": check, "codexResolved": found[0]}
    finally:
        broker.close()
        service.close()


def stale_manual_case() -> dict:
    """A manual edited after its last compile (source projection != compiled artifact) still governs its tools at run
    time through its own source projection; reading it strictly still refuses the stale artifact.

    Stand-in: the edit is simulated in memory (the agents manual's source projection gains a stricter deliveries input
    and the admission manifest is emptied), so no repo file changes."""
    from copy import deepcopy
    from unittest import mock
    from . import neyvia_manuals as nm, proof_contracts as pc
    identity = "proofs.stale-manual-isolated"
    record = next(row for row in nm.records() if row["id"] == "agents")
    original = nm._compiled_manual_source

    def edited(raw):
        data = deepcopy(original(raw))
        if data.get("id") == "agents":
            for chapter in data["chapters"].values():
                for action in chapter["actions"].values():
                    if action["tool"] == "neyvia.agents.deliveries":
                        data["schemas"][action["schema"]] = {"type": "object", "required": ["to"],
                                                             "properties": {"to": {"type": "string", "minLength": 9}}}
        return data

    def clear():
        pc._action_rows.cache_clear()
        pc._catalog.cache_clear()
    clear()
    try:
        with mock.patch.object(nm, "_compiled_manifest", lambda *a, **k: {}), mock.patch.object(nm, "_compiled_manual_source", edited):
            try:
                nm.document(record)
                _require(False, identity, "a strict read of the edited manual accepts its stale compiled artifact")
            except ValueError as error:
                _require("stale" in str(error), identity, f"the strict read names the stale artifact: {error}")
            rows = pc.before_action("neyvia.agents.deliveries", {"to": "external:claude-code:dev:session"})
            _require(any(row["id"].startswith("agents.") for row in rows), identity, f"the edited manual still governs its tool: {[row['id'] for row in rows]}")
            try:
                pc.before_action("neyvia.agents.deliveries", {"to": "short"})
                _require(False, identity, "the source's stricter input is not enforced: the stale artifact still governs")
            except pc.ContractViolation as error:
                refused = str(error)
            other = pc.before_action("neyvia.verify.area", {"area": "workflows"})
    finally:
        clear()
    return {"governedBy": [row["id"] for row in rows], "refusedBySource": refused, "otherToolRows": len(other)}


def campaign_pin_case(base: Path) -> dict:
    """The c7 campaign's pinned declarations on a scratch tree, with a real second writer: a manual edited while it is
    being read is re-read; one edited after the read is reported, not failed; changed code still fails the receipt;
    a manual that never holds still refuses the run."""
    import threading
    from .proof_contracts import source_digest
    from .proof_snapshot import pin, settle
    identity = "proofs.campaign-pins-declarations"
    tree = base / "pin"
    for name, text in {"manuals/cl/a.cl": "A 1\n", "config/proofs/a.json": "{}\n", "src/code.py": "x = 1\n"}.items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text(text, encoding="utf-8")
    sources = ["manuals/cl/a.cl", "config/proofs/a.json", "src/code.py"]
    reads = []

    def load():
        text = (tree / "manuals/cl/a.cl").read_text(encoding="utf-8")
        reads.append(text)
        if len(reads) == 1:  # another session saves the manual while the campaign is reading it
            writer = threading.Thread(target=lambda: (tree / "manuals/cl/a.cl").write_text("A 2\n", encoding="utf-8"))
            writer.start()
            writer.join()
        return text
    before, snapshot = pin(tree, sources, load, source_digest)
    _require(reads == ["A 1\n", "A 2\n"] and snapshot == "A 2\n" and before["manuals/cl/a.cl"] == source_digest(tree / "manuals/cl/a.cl"),
             identity, f"a manual saved during the read is read again and bound as read: {reads}")
    (tree / "manuals/cl/a.cl").write_text("A 3\n", encoding="utf-8")  # edited after the pin, during the run
    moved = settle(tree, before, source_digest)
    _require(moved == {"sourceStable": True, "codeChangedDuringRun": [], "declarationsChangedDuringRun": ["manuals/cl/a.cl"]}, identity,
             f"a later manual edit is reported, not failed: {moved}")
    (tree / "src/code.py").write_text("x = 2\n", encoding="utf-8")
    broken = settle(tree, before, source_digest)
    _require(broken["sourceStable"] is False and broken["codeChangedDuringRun"] == ["src/code.py"], identity, f"changed code still fails: {broken}")
    counter = iter(range(100))

    def restless():
        (tree / "config/proofs/a.json").write_text('{"n": %d}\n' % next(counter), encoding="utf-8")
    try:
        pin(tree, sources, restless, source_digest)
        _require(False, identity, "a manifest that never holds still is accepted")
    except RuntimeError as error:
        refused = str(error)
    script = (REPO / "scripts/verify_c7_edges.py").read_text(encoding="utf-8")
    _require("pin(SOURCE, sources, snapshot, source_digest)" in script and "settle(SOURCE, before, source_digest)" in script, identity,
             "the c7 campaign pins its declarations and settles with them")
    return {"reads": len(reads), "reported": moved["declarationsChangedDuringRun"], "codeFailed": broken["codeChangedDuringRun"], "refused": refused}


# Stand-in for "the agents manual was edited after its last compile", shared by the chat-start case (in process) and
# the release case (in the child that proves a frozen service): the manual loses its admission (every other manual
# keeps its own) and its source projection gains a stricter deliveries input, so no repo file changes.
_STALE_PATCH = '''
from copy import deepcopy
import grant_agent.neyvia_manuals as _nm
_original = _nm._compiled_manual_source
def _edited(raw):
    data = deepcopy(_original(raw))
    if data.get("id") == "agents":
        for chapter in data["chapters"].values():
            for action in chapter["actions"].values():
                if action["tool"] == "neyvia.agents.deliveries":
                    data["schemas"][action["schema"]] = {"type": "object", "required": ["to"],
                                                         "properties": {"to": {"type": "string", "minLength": 9}}}
    return data
_real_manifest = _nm._compiled_manifest()
_admitted = {**_real_manifest, "manuals": {key: row for key, row in _real_manifest.get("manuals", {}).items() if key != "agents"}}
'''
_STALE_APPLY = "_nm._compiled_manifest = lambda *a, **k: _admitted\n_nm._compiled_manual_source = _edited\n"


def stale_manual_start_case() -> dict:
    """A chat's start loads the manual index and every manual. One manual edited after its last compile still loads
    through its own validated source projection (the edit is what the chat sees), is named once on stderr with the fix,
    and stale_manuals() names exactly it; a strict read still refuses it (21 Oct: a stale forge artifact in the release
    refused every native chat start)."""
    import contextlib
    import io
    from unittest import mock
    from . import neyvia_manuals as nm
    identity = "proofs.stale-manual-chat-start"
    space = {}
    exec(_STALE_PATCH, space)  # defines the stand-in only; the patch below is undone when the case ends
    record = next(row for row in nm.records() if row["id"] == "agents")
    stderr = io.StringIO()
    with mock.patch.object(nm, "_compiled_manifest", lambda *a, **k: space["_admitted"]), \
            mock.patch.object(nm, "_compiled_manual_source", space["_edited"]), \
            mock.patch.object(nm, "STALE_SEEN", set()), contextlib.redirect_stderr(stderr):
        try:
            nm.document(record)
            _require(False, identity, "a strict read accepts the stale compiled artifact")
        except ValueError as error:
            _require("stale" in str(error), identity, f"the strict read names the stale artifact: {error}")
        loaded = nm.get_manual("agents")[2]
        again = nm.get_manual("agents")[2]
        listed = nm.index()
        stale = nm.stale_manuals()
    schemas = [loaded["schemas"][action["schema"]] for chapter in loaded["chapters"].values()
               for action in chapter["actions"].values() if action["tool"] == "neyvia.agents.deliveries"]
    _require(schemas and all(row.get("properties", {}).get("to", {}).get("minLength") == 9 for row in schemas), identity,
             f"the chat sees the edited source, not the stale artifact: {schemas[:1]}")
    _require(again == loaded and any(row["id"] == "agents" for row in listed["manuals"]), identity,
             "the manual index still lists the stale manual and repeated loads agree")
    warned = [line for line in stderr.getvalue().splitlines() if "agents artifact is stale" in line]
    _require(len(warned) == 1 and "cl_compile_manuals.py" in warned[0], identity, f"stale manual named once with the fix: {stderr.getvalue()[-400:]}")
    _require(stale == ["agents"], identity, f"stale_manuals names exactly the edited manual: {stale}")
    return {"warned": warned[0], "stale": stale, "indexed": len(listed["manuals"])}


def stale_manual_release_case() -> dict:
    """Apply update's frozen-service check, run in its own child process as build_service runs it, against this tree
    with the agents manual made stale in that child: it exits 4 and its last stderr line names the manual and the
    command that fixes it, which build_service raises as the update's error. Full releases (nx_promote) refuse a
    candidate with stale manuals the same way."""
    import subprocess
    import sys
    from .neyvia_apply import SERVICE_CHECK
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    identity = "update.apply.stale-manuals-refused"
    child = "import sys; sys.path.insert(0, sys.argv[1])\n" + _STALE_PATCH + _STALE_APPLY + "\nexec(__import__('grant_agent.neyvia_apply', fromlist=['x']).SERVICE_CHECK)\n"
    started = time.perf_counter()
    result = subprocess.run([sys.executable, "-c", child, str(REPO / "src")], cwd=str(REPO), capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=600, **hidden_windows_subprocess_kwargs())
    last = (result.stderr.strip().splitlines() or [""])[-1]
    _require(result.returncode == 4, identity, f"a stale manual stops the update with exit 4, got {result.returncode}: {result.stderr[-600:]}")
    _require(last.startswith("Stale compiled manuals: agents.") and "scripts/cl_compile_manuals.py" in last, identity,
             f"the update's error names the stale manual and the fix: {last}")
    # A cache the release would not admit (its compiler hashes differ or a hashed file is missing): manuals are fresh.
    uncached = ("import sys; sys.path.insert(0, sys.argv[1])\nimport grant_agent.neyvia_manuals as _nm\n"
                "_nm.stale_manuals = lambda: []\n_nm._compiled_manifest = lambda *a, **k: {}\n"
                "exec(__import__('grant_agent.neyvia_apply', fromlist=['x']).SERVICE_CHECK)\n")
    cache = subprocess.run([sys.executable, "-c", uncached, str(REPO / "src")], cwd=str(REPO), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=600, **hidden_windows_subprocess_kwargs())
    cache_last = (cache.stderr.strip().splitlines() or [""])[-1]
    _require(cache.returncode == 4 and "manual cache is out of date" in cache_last and "scripts/build_fixcl_manual_cache.py" in cache_last,
             identity, f"an unadmitted manual cache stops the update and names the fix: {cache.returncode} {cache.stderr[-400:]}")
    apply_source = (REPO / "src/grant_agent/neyvia_apply.py").read_text(encoding="utf-8")
    _require('"-c", SERVICE_CHECK, str(backend / "src")' in apply_source and "result.returncode == 4" in apply_source, identity,
             "build_service runs this exact check and raises its last line on exit 4")
    from .neyvia_manuals import _COMPILER_FILES
    from .neyvia_apply import RELEASE_SCRIPTS
    _require("build_fixcl_manual_cache.py" in RELEASE_SCRIPTS and "for name in RELEASE_SCRIPTS" in apply_source
             and all(name.startswith("src/") or name.removeprefix("scripts/") in RELEASE_SCRIPTS for name in _COMPILER_FILES),
             identity, "every file the manual cache's admission hashes ships in the release (src/ and the frozen cache builder)")
    promote = (REPO / "scripts/nx_promote.py").read_text(encoding="utf-8")
    _require("stale_manuals()" in promote and "Candidate has stale compiled manuals" in promote, identity,
             "nx_promote refuses a candidate with stale manuals")
    return {"exit": result.returncode, "error": last, "cacheError": cache_last, "seconds": round(time.perf_counter() - started, 1)}


def credential_rejected_case(base: Path) -> dict:
    """A compatibility-route key the provider refuses fails the run in seconds with words that name the key's setting,
    before any model or tool work: a key not accepted before is checked against the provider's /models list, and only
    the provider's own 401 refuses it. It is remembered by fingerprint only (never the key) and asked about again next
    time. A 403, a web page and an unreachable provider never block the run, and a 401 inside the run maps to the same words.
    Stand-in: the provider's HTTP answer (urllib's urlopen), so no key leaves the machine."""
    import urllib.error
    from types import SimpleNamespace
    from unittest import mock
    from . import neyvia_agent as agent
    identity = "native.provider-key-rejected"
    env = "DEEPSEEK_API_KEY"  # any key a person can save: the words name its company as the Settings card does
    company = agent._key_label(env)
    _require(company, identity, "a key a person can save has its company's name")
    root = base / "credential"
    root.mkdir(parents=True, exist_ok=True)
    (root / "credential-checks.json").unlink(missing_ok=True)
    config = SimpleNamespace(base_url="https://provider.invalid/v1", provider_id="gateway")
    calls = []

    def answer(status, body):
        def urlopen(request, timeout=None):
            calls.append((request.full_url, request.get_header("Authorization"), timeout))
            if isinstance(status, Exception):
                raise status
            if status >= 400:
                raise urllib.error.HTTPError(request.full_url, status, "refused", {}, io.BytesIO(body))
            return mock.MagicMock(__enter__=lambda self: SimpleNamespace(status=status, read=io.BytesIO(body).read), __exit__=lambda *a: False)
        return urlopen

    def gate(status, body=b'{"data": []}'):
        with mock.patch("urllib.request.urlopen", answer(status, body)):
            started = time.perf_counter()
            try:
                agent._credential_gate(config, env, root)
                return None, time.perf_counter() - started
            except agent.ProviderCredentialRejected as error:
                return str(error), time.perf_counter() - started
    with mock.patch.dict(os.environ, {env: "proof-key-one"}):
        first, seconds = gate(401)
        _require(first and company in first and "Settings, Connections" in first and seconds < 9, identity,
                 f"a refused key fails at once and names its setting: {first}")
        _require(calls == [("https://provider.invalid/v1/models", "Bearer proof-key-one", 8)], identity, f"one bounded /models check: {calls}")
        memo = (root / "credential-checks.json").read_text(encoding="utf-8")
        _require("proof-key-one" not in memo and '"rejected"' in memo, identity, "the memo keeps a fingerprint, never the key")
        second, _ = gate(200)
        _require(second is None and len(calls) == 2, identity, f"a refused key is asked about again and works once its provider takes it: {second} {calls}")
        trusted, _ = gate(401)
        _require(trusted is None and len(calls) == 2, identity, "an accepted key is not checked on every run")
    page = b"<!doctype html><title>Sign in to this network</title>"
    with mock.patch.dict(os.environ, {env: "proof-key-two"}):
        for number, (status, body) in enumerate([(403, b'{"error": "not this model"}'), (403, page), (401, page), (200, page),
                                                 (OSError("unreachable"), b"")], 3):
            open_gate, _ = gate(status, body)
            _require(open_gate is None and len(calls) == number, identity, f"{status!r} says nothing about the key and never blocks the run: {open_gate}")
        memo = json.loads((root / "credential-checks.json").read_text(encoding="utf-8"))[env]
        _require(memo["fingerprint"] != agent._credential_fingerprint(env), identity, "nothing was remembered about a key nobody judged")
    rejected = type("AuthenticationError", (Exception,), {"status_code": 401})("Error code: 401 - invalid api key")
    failure = agent._failure_for_agent_exception(rejected, max_turns=8, session_id="proof", session_database=root / "s.db",
                                                 credential_env=env)
    _require(failure and failure["code"] == "provider_credential_rejected" and company in failure["message"], identity,
             f"a 401 inside the run uses the same words: {failure}")
    return {"refused": first, "networkCalls": len(calls), "inRun": failure["code"]}


def quiet_scripted_runs_case() -> dict:
    """A chat a script or agent starts or continues through POST /api/backend (no Origin or Sec-Fetch-Site, which every
    browser and the desktop WebView send) keeps its run in the sidebar but raises no desktop or phone notice; the same
    request from a page still notifies, and a client cannot set the flag itself (21 Oct: agent lanes failing overnight
    popped notices on the owner's screen). Stand-ins: the backend's account and dispatch, and the attention sink."""
    import tempfile
    from types import SimpleNamespace
    from unittest import mock
    from . import neyvia_notify, web_backend, cue_memory
    from .connected_sessions import api, broker as broker_module
    identity = "attention.scripted-runs-quiet"
    seen, calls, events, raised = {}, {}, [], []
    folder = tempfile.mkdtemp(prefix="quiet-runs-")

    class Backend:
        root = folder
        username = "owner"
        def authenticated_session(self, handler): return {"username": "owner"}
        def dispatch(self, command, payload):
            seen[command] = payload
            return {"runId": "r"}

    class FakeBroker:
        def _latest_runs(self, sessions, recover=False): return {}
        def new(self, *args, **kwargs): calls["new"] = kwargs; return {}
        def send(self, *args, **kwargs): calls["send"] = kwargs; return {}
    command = "connected_session_new_command"
    flags = {}
    with mock.patch.object(web_backend, "_json_response", lambda *a, **k: None), \
            mock.patch.object(cue_memory, "private_sessions", lambda root, account: set()):
        for name, headers in (("script", {}), ("desktop", {"Origin": "http://tauri.localhost"}), ("browser", {"Sec-Fetch-Site": "same-origin"})):
            api.respond_connected_command(SimpleNamespace(headers=headers), Backend(), command, {"message": "x", "_quiet": name != "script"})
            flags[name] = seen[command]["_quiet"]
    _require(flags == {"script": True, "desktop": False, "browser": False}, identity, f"only header-less API calls are quiet: {flags}")
    with mock.patch.object(broker_module, "broker_for", lambda *a, **k: FakeBroker()):
        api.handle_connected_command(Backend(), "connected_session_new_command", {"app": "neyvia", "cwd": folder, "message": "x", "requestId": "r", "_quiet": True})
        api.handle_connected_command(Backend(), "connected_session_send_command", {"id": "s", "message": "x", "requestId": "r", "_quiet": "yes"})
    _require(calls["new"].get("quiet") is True and calls["send"].get("quiet") is False, identity, f"the broker receives only a real true: {calls}")
    publisher = SimpleNamespace(_publish=events.append)
    for name, state in (("quiet", "completed"), ("quiet-broken", "failed"), ("person", "completed")):
        data = {"runId": "run-" + name, "sessionId": "s", "state": state, **({"error": "boom"} if state == "failed" else {}),
                **({"quiet": True} if name != "person" else {})}
        broker_module.ConnectedBroker._publish_run_state(publisher, SimpleNamespace(data=data, reply_text=""))
    with mock.patch.object(neyvia_notify, "raise_attention", lambda *args, **kwargs: raised.append(args[2])):
        for event in events:
            neyvia_notify.run_event(folder, event, broker=None)
    _require([event.get("quiet") for event in events] == [True, True, None], identity, f"the run's state event carries quiet: {events}")
    # A quiet run that simply ends says nothing; one that breaks is told once, under the key its overseer's own report uses.
    _require(raised == ["job:run:run-quiet-broken", "run:run-person"], identity, f"only the person's run and a broken one raise a notice: {raised}")
    broker_source = (REPO / "src/grant_agent/connected_sessions/broker.py").read_text(encoding="utf-8")
    _require('run.data["quiet"] = True' in broker_source, identity, "the broker keeps quiet on the run it starts")
    return {"flags": flags, "notices": raised}


def _cl_protocol(work: Path, tools):
    from .neyvia_gateway import NeyviaToolGateway
    from .cl.protocol import Protocol
    # The Files API uses the full-access tier. Give this scratch gateway only the
    # named mutation, never the default set of full-access tools.
    mode = "full-access" if tools and "neyvia.files.mkdir" in tools else ""
    gateway = NeyviaToolGateway(work, allow_mutations=tools is not None, permission_mode=mode,
                               allowed_mutation_tools=tools, managed_capabilities=False)
    return Protocol(gateway, lazy_manuals=True)


def bare_change_case(base: Path) -> dict:
    """One change needs no G: the host takes the snapshot, reads the result back and says what it saw, for a change with
    its own effect module and for one without. A change the caller has no grant for is refused before anything is read,
    in one sentence that says who can do it. A G still counts, a procedure brings its own, and neither raises a grant.
    (21 Oct: "Author observer-based G before the first mutation" sent lanes back to the raw terminal; 15 Dec: 267 of
    1,194 tool actions had no line an agent could write at all.)"""
    import uuid
    from unittest import mock
    identity = "cl.bare-change-host-checked"
    work = base / ("cl-bare-" + uuid.uuid4().hex[:8])
    work.mkdir(parents=True)
    (work / "a.txt").write_text("hello", encoding="utf-8")

    def write(name):
        return "from pathlib import Path; Path('" + name + "').write_text('done')"
    with mock.patch.dict(os.environ, {"NEYVIA_LANGUAGE_GATE": "0"}):
        protocol = _cl_protocol(work, {"terminal.exec", "workspace.write", "memory.ledger.note"})
        bare = protocol.run('workspace.write(path="b.txt", content="x")')
        _require(bare["ok"] and (work / "b.txt").read_text(encoding="utf-8") == "x" and bare["results"][0]["ran"] is True, identity,
                 f"a bare change runs: {bare['text'][-300:]}")
        _require("I host checked: read back with workspace.read" in bare["text"], identity, f"the host says how it checked: {bare['text'][:400]}")
        terminal = protocol.run('terminal.exec(command="' + write("bare.txt") + '", shell="python")')
        ran = (work / "bare.txt").exists()  # a PC short of memory answers "busy, it did not start", and then it must not have
        _require(terminal["ok"] and ran or terminal["status"] == "busy" and not ran, identity, f"a bare command runs: {terminal['text'][-300:]}")
        plain = protocol.run('do memory.ledger.note(text="the blue door")')
        _require(plain["ok"] and "I host checked: " in plain["text"], identity, f"a change with no effect module is checked too: {plain['text'][:400]}")
        wrong = _cl_protocol(work, {"workspace.write"}).run('G: workspace.read(path="a.txt")["content"] == "bye"\nworkspace.write(path="c.txt", content="x")\ndone("wrote c")')
        _require(not wrong["ok"] and wrong["doneStatus"] == "refused", identity, f"a goal that is not met still stops done(): {wrong['text'][-300:]}")
        unmet = _cl_protocol(work, {"workspace.write"})
        unmet.run('G: workspace.read(path="a.txt")["content"] == "bye"\nworkspace.write(path="d.txt", content="x")\ndone("wrote d")')
        again = unmet.run('done("wrote d")')
        _require(not again["ok"] and again["doneStatus"] == "refused", identity, f"asking again does not shake off a goal that is not met: {again['text'][-300:]}")
        denied_protocol = _cl_protocol(work, {"workspace.write"})
        loaded = len(denied_protocol.manual_documents)
        denied = denied_protocol.run('do session.archive(id="x")')
        _require(not denied["ok"] and denied["results"][0]["ran"] is False and "this chat may not do it, the person can, in Neyvia. Ask them:" in denied["text"],
                 identity, f"what only the person may do says so: {denied['text'][-300:]}")
        _require(len(denied_protocol.manual_documents) - loaded <= 3, identity,  # the two every chat starts with, and the tool's own
                 f"a change without a grant loads no catalog of manuals first: {sorted(denied_protocol.manual_documents)}")
        procedure = ('run workspace.execute-scoped-command(command="' + write("{}") + '", cwd=".", maxOutputChars=1000, '
                     'shell="python", timeoutMs=20000)')
        own = _cl_protocol(work, {"terminal.exec"}).run(procedure.format("own.txt") + '\ndone("ran")')
        ran = (work / "own.txt").exists()
        _require(own["ok"] and "R workspace.execute-scoped-command ok +G" in own["text"] and own["doneStatus"] == "ok" and ran
                 or "busy" in own["text"] and not own["ok"] and not ran, identity, f"a procedure brings its own check: {own['text'][-300:]}")
        ungranted = _cl_protocol(work, set()).run(procedure.format("denied.txt"))
        _require(not ungranted["ok"] and not (work / "denied.txt").exists(), identity,
                 f"without the caller's grant the procedure does not run: {ungranted['text'][-200:]}")
    return {"checked": bare["results"][0].get("checked"), "person": denied["text"].splitlines()[-1][:160], "ungranted": ungranted["status"]}


def closes_itself_case(base: Path) -> dict:
    """A chat whose changes were each checked by the host ends there: the turn's own check runs done() for it, in the
    chat's process and from the record a tool server left, and reports completed. A file changed back afterwards, a goal
    the chat wrote itself and a change that failed each still keep the task open. (Until 15 Dec one host-checked write
    in a native chat was sent back with "Author observer G if absent ... call done()", a whole extra round.)"""
    import uuid
    from types import SimpleNamespace
    from unittest import mock
    from .neyvia_agent import _product_cl_completion
    from .neyvia_gateway import NeyviaToolGateway
    identity = "cl.checked-change-closes-itself"
    found = {}
    for case, lines in (("plain", 'do workspace.write(path="a.txt", content="x")'),
                        ("goal", 'G: workspace.read(path="a.txt")["content"] == "x"\ndo workspace.write(path="a.txt", content="x")'),
                        ("failed", 'do workspace.write(path="a.txt", content="x")\ndo workspace.write(path="a.txt", content="y", expectedSha256="' + "0" * 64 + '")')):
        chat = base / ("closes-" + case + "-" + uuid.uuid4().hex[:8])
        chat.mkdir(parents=True)
        scope, task = "conversation_" + uuid.uuid4().hex, "cl-task-" + uuid.uuid4().hex
        with mock.patch.dict(os.environ, {"NEYVIA_LANGUAGE_GATE": "0", "NEYVIA_PROOF_ROOT": str(chat), "NEYVIA_PROOF_CONVERSATION_ID": scope}):
            gateway = NeyviaToolGateway(chat, allow_mutations=True, action_scope=scope, allowed_mutation_tools={"workspace.write"}, managed_capabilities=False)
            gateway.cl_task_id, gateway.task_goal_root = task, chat
            gateway.call_native("neyvia.cl", {"lines": lines})
            config = SimpleNamespace(root=chat, control_root=chat, session_id=scope, allow_mutations=True,
                                     native_mutation_tools=("workspace.write",), permission_mode="workspace")
            from_record = _product_cl_completion(config, None, task)  # another process, reading the saved record
            if case == "plain":
                (chat / "a.txt").write_text("changed back", encoding="utf-8")
                undone = _product_cl_completion(config, None, task)
                _require(undone["status"] == "incomplete" and undone["reason"], identity, f"a change that no longer holds is not finished: {undone}")
                (chat / "a.txt").write_text("x", encoding="utf-8")
            live = _product_cl_completion(config, gateway, task)
        found[case] = (from_record["status"], live["status"])
        _require(from_record["active"] and live["active"], identity, f"{case} is a task: {from_record} {live}")
    _require(found == {"plain": ("completed", "completed"), "goal": ("incomplete", "incomplete"), "failed": ("incomplete", "incomplete")},
             identity, f"only the host-checked change closes itself: {found}")
    return found


def failure_says_why_case() -> dict:
    """A tool that fails says why on the line the model reads, and one that never started says that nothing ran and
    leaves nothing pending. (15 Dec: a command that gave up waiting for memory answered "R terminal.exec failed r1"
    and an unrelated line about vite builds, because the reason sat one level deeper than the host looked.)"""
    from .cl.host import HostContext
    from .resource_admission import ADMISSION_WAIT
    identity = "cl.failure-says-why"
    said = {"message": "boom: no such codec"}
    seen = []
    tool = [{"name": "terminal.exec", "inputSchema": {"type": "object", "properties": {"command": {"type": "string"}}}}]
    contract = {"terminal.exec": {"checks": [{"name": "ran", "observer": True, "effect": True, "subjectKey": "ran", "check": lambda *a: True}]}}
    host = HostContext(tool, lambda name, args, **kw: seen.append(name) or {"ok": False, "status": "failed", "failure": dict(said), "toolResult": {}},
                       contracts=contract, procedures={}, manual_view=lambda layer, level: "X vite build run through terminal.exec directly times out -> Use build-check\n")
    failed = host.execute('terminal.exec(command="print(1)")')
    _require(not failed["ok"] and "F boom: no such codec" in failed["text"] and "vite" not in failed["text"], identity, f"the reason is on the line: {failed['text']}")
    built = host.execute('terminal.exec(command="npx vite build")')
    _require("X vite build" in built["text"], identity, f"a pitfall about this very call is still shown: {built['text']}")
    host.pending_actions.clear()
    said["message"] = ADMISSION_WAIT + " or dictation priority"
    waited = host.execute('terminal.exec(command="print(1)")')
    _require(waited["results"][0]["ran"] is False and "R terminal.exec busy" in waited["text"] and "did not start" in waited["text"]
             and not host.pending_actions, identity, f"a command that never started says so: {waited['text']}")
    return {"failed": failed["text"].splitlines()[:2], "busy": waited["text"].splitlines()[:2]}


def plan_case(base: Path) -> dict:
    """plan() as a batch's first line says what every line would do, with every mistake at once, and runs nothing; the
    same lines without it then run. A batch that meets a refusal names the mistakes in the lines below it too."""
    import uuid
    from unittest import mock
    identity = "cl.plan-runs-nothing"
    work = base / ("cl-plan-" + uuid.uuid4().hex[:8])
    work.mkdir(parents=True)
    (work / "a.txt").write_text("hello", encoding="utf-8")
    lines = 'workspace.read(path="a.txt")\ndo workspace.write(path="b.txt", content="x")\nG: workspace.read(path="b.txt")["content"] == "x"\n'
    with mock.patch.dict(os.environ, {"NEYVIA_LANGUAGE_GATE": "0"}):
        protocol = _cl_protocol(work, {"workspace.write"})
        with mock.patch.object(protocol.gateway, "call_native", side_effect=AssertionError("plan() called a tool")):
            planned = protocol.run("plan()\nworkspace.read(path=\"a.txt\")\ndo workspace.write(path=\"b.txt\", content=\"x\")")
            broken = protocol.run('plan()\ndo workspace.write(path="b.txt")\ndo session.archive(id="x")\nfiles.rename(a="b")')
        rows = planned["text"].splitlines()
        _require(planned["ok"] and rows[0] == "R plan ok: nothing ran" and "-> reads" in rows[1] and "b.txt is new" in rows[2]
                 and "read back with workspace.read" in rows[2], identity, f"each line says what it would do: {planned['text']}")
        _require(not (work / "b.txt").exists() and not protocol.host.identities and not protocol.host.goals, identity, "plan() leaves nothing behind")
        wrong = [line for line in broken["text"].splitlines() if line.startswith("X ")]
        _require(not broken["ok"] and len(wrong) == 3 and "needs content" in wrong[0] and "this chat may not do it, the person can" in wrong[1] and "Unknown action" in wrong[2],
                 identity, f"every mistake is named at once: {broken['text']}")
        ran = protocol.run(lines + 'done("wrote b")')
        _require(ran["ok"] and ran["doneStatus"] == "ok" and (work / "b.txt").exists(), identity, f"the same lines then run: {ran['text'][-300:]}")
        stopped = protocol.run('do workspace.write(path="c.txt")\ndo workspace.write(path="d.txt", content="x")\nfiles.rename(a="b")')
        _require(not stopped["ok"] and not (work / "d.txt").exists() and "the 2 lines below it did not run, and these would be refused too" in stopped["text"],
                 identity, f"a refusal names the later mistakes: {stopped['text']}")
    return {"plan": rows[1:], "mistakes": wrong}


def answers_in_time_case(base: Path) -> dict:
    """A call that outlives the caller's own time limit is answered inside it: still running, or still queued and not
    started, with the line that fetches its answer later. That line waits for the same call and never runs it again,
    only for the session that made it; without a limit nothing changes. (10 Dec: session.archive outlived the bridge's
    90 s on every try, and the chat could not tell whether it had run.) The bridge sends the limit on both its routes."""
    import threading
    from . import mod_call_lanes as lanes
    identity = "cl.answers-in-time"
    runs, release = [], threading.Event()

    def slow():
        runs.append(1)
        release.wait(20)
        return {"ok": True, "result": {"made": "cut.mp4"}}
    body = {"tool": "neyvia.video.render", "args": {"path": "a"}, "answerWithin": 1}
    started = time.monotonic()
    first = lanes.within(body, slow, who="a")["result"]
    took = time.monotonic() - started
    _require(first["status"] == "running" and took < 3 and first["next"]["tool"] == "neyvia.cl", identity, f"answered in {took:.1f} s: {first}")
    line = first["next"]["arguments"]["lines"]
    ask = {"tool": "neyvia.cl", "args": {"lines": line}, "answerWithin": 10}
    fail = lambda: _require(False, identity, "still() ran something")
    _require(lanes.within(ask, fail, who="b")["result"]["status"] == "unknown_call", identity, "another chat cannot read the call")
    release.set()
    answer = lanes.within(ask, fail, who="a")
    _require(answer == {"ok": True, "result": {"made": "cut.mp4"}} and runs == [1], identity, f"still() gives the call's own answer once: {answer} {runs}")
    for _ in range(lanes.HEAVY_SLOTS):
        lanes.HEAVY.acquire()
    try:
        def waits():
            with lanes.heavy_slot(True):
                return {"ok": True}
        queued = lanes.within({**body, "tool": "neyvia.image.make"}, waits, who="a")["result"]
    finally:
        for _ in range(lanes.HEAVY_SLOTS):
            lanes.HEAVY.release()
    _require(queued["status"] == "queued" and "has not started" in queued["text"], identity, f"a waiting call says it has not started: {queued}")
    _require(lanes.within({"tool": "x"}, lambda: "inline", who="") == "inline", identity, "no limit, no change")
    for copy in ("plugins/neyvia-core/mcp/neyvia_mcp.py", "plugins/neyvia/core/mcp/neyvia_mcp.py"):
        bridge = (REPO / copy).read_text(encoding="utf-8")
        _require(bridge.count('"answerWithin": body["answerWithin"]') == 2, identity, f"{copy} sends its limit on both routes")
    return {"first": first["text"].splitlines()[0], "queued": queued["status"], "seconds": round(took, 1)}


def help_opens_case(base: Path) -> dict:
    """help(layer) opens with one or two calls someone would write, and every such line of every layer is accepted by the
    live schema of the tool it names; the primer's own examples name calls that exist too (until 15 Dec the first line
    it taught, run notes.capture(...), named a procedure no manual has)."""
    import re
    from jsonschema import Draft202012Validator
    from .cl import examples
    from neyvia_cl.parser import parse_action
    identity = "cl.help-opens-with-real-calls"
    work = base / "cl-help-opens"
    work.mkdir(parents=True, exist_ok=True)
    protocol = _cl_protocol(work, None)
    shown = protocol.run('help("files")')["text"].splitlines()
    _require(shown[0].startswith('E files.list(') and shown[1].startswith("E do files.move("), identity, f"the first two lines are calls: {shown[:3]}")
    _require(sum(len(line) for line in shown) < 2600, identity, "help(\"files\") stays short")
    host, layers = protocol.host, 0
    calls = [line.strip() for line in (REPO / "docs/standard/1.1/primer.md").read_text(encoding="utf-8").splitlines()
             if re.match(r"  (do |run )?\w+\.\w+\(", line)]
    _require(len(calls) >= 2, identity, "the primer shows real calls")
    for layer in sorted({host.layer(name) for name in host.tools}):
        rows = examples.lines(host, layer)
        layers += bool(rows)
        calls += rows
    for line in calls:
        action = parse_action(line)
        if action.name.startswith("web.c"):
            continue
        _require(action.name in host.tools, identity, f"{line} names a live tool")
        schema = host._schema(action.name)
        args = {("from" if key == "source" and "source" not in schema["properties"] else key): value for key, value in action.arguments.items()}
        Draft202012Validator(schema).validate(args)
    _require(layers >= 140, identity, f"{layers} layers open with a call")
    return {"layers": layers, "calls": len(calls), "files": shown[:2]}


def no_dead_end_case(base: Path) -> dict:
    """Every registered tool, once per value of its action, ends in one of three answers for an agent with that grant: it
    reads, it runs with a host check, or a sentence says that only the person can do it. Nothing is executed."""
    identity = "cl.no-dead-ends"
    work = base / "cl-dead-ends"
    work.mkdir(parents=True, exist_ok=True)
    protocol = _cl_protocol(work, None)
    protocol.run("help()")
    specs = protocol.gateway.native._specs
    granted = _cl_protocol(work, set(specs))
    granted.run("help()")
    counts = {"reads": 0, "host checks it": 0, "effect module": 0, "person": 0}
    dead = []
    for name, spec in sorted(specs.items()):
        if name in {"neyvia.cl", "neyvia.cl.describe"}:
            continue
        fields = spec.input_schema.get("properties") or {}
        verb = next((key for key in ("action", "op", "operation", "mode") if isinstance(fields.get(key, {}).get("enum"), list)), None)
        for value in fields[verb]["enum"] if verb else [None]:
            args = {verb: value} if verb else {}
            if not protocol._mutating(name, args):
                counts["reads"] += 1
                continue
            said = protocol.grant_refusal(name)
            _require(said and said.count(". ") <= 2 and ("Ask the" in said or "Ask them" in said), identity, f"{name} without a grant: {said}")
            if granted.grant_refusal(name):
                counts["person"] += 1
            elif not granted._has_adapter(name, args):
                rows = granted._checks(name, args)
                if not any(row.get("observer") for row in rows):
                    dead.append(name + (" " + str(value) if value else ""))
                counts["host checks it"] += 1
            else:
                counts["effect module"] += 1
    _require(not dead, identity, f"{len(dead)} tool actions have no answer: {dead[:20]}")
    return counts


def manuals_ground_case(base: Path) -> dict:
    """One pass over every manual names every entry whose tool changed under it, and stops at none; a manual with a
    changed tool still loads, marks that entry alone and says which procedures wait for it (until 15 Dec the first changed
    action, e.g. neyvia.dictation.math, refused the whole manual)."""
    from . import manual_contracts, neyvia_manuals
    from .native_tools import NativeToolRegistry
    identity = "manual.drift-named-in-one-pass"
    work = base / "manual-drift"
    work.mkdir(parents=True, exist_ok=True)
    registry, drifted = NativeToolRegistry(work), {}
    total = 0
    for record in neyvia_manuals.records():
        total += 1
        try:
            neyvia_manuals.validate(neyvia_manuals.document(record)[1], registry)  # as the product grounds it
        except manual_contracts.ToolDrift as error:
            drifted[record["id"]] = [row["problem"] for row in error.rows]
    _require(total >= 190 and not drifted, identity, f"{len(drifted)} of {total} manuals name changed tools: {json.dumps(drifted)[:1500]}")
    return {"manuals": total, "drifted": 0}


def describe_levels_case(base: Path) -> dict:
    """cl.describe and help() take any level from 0 up: a level above 2 reads as 2, the fullest, with one Q line that
    says so and lists the levels, through a layer, an exact action name and a CL help() line; the native and core tool
    schemas accept it; a level that cannot be served (1 without a layer, a negative one) says which levels exist
    (21 Oct: a native lane's cl.describe level=3 was rejected, so it never read the checks)."""
    from jsonschema import Draft202012Validator
    from .cl.host import LEVELS
    from .neyvia_cl import DEFINITIONS
    identity = "cl.describe-levels"
    work = base / "cl-levels"
    work.mkdir(parents=True, exist_ok=True)
    protocol = _cl_protocol(work, None)
    two = protocol.describe(level=2, layer="workspace")
    three = protocol.describe(level=3, layer="workspace")
    first, _, rest = three.partition("\n")
    _require(first.startswith("Q level 3 reads as 2, the fullest level.") and LEVELS in first, identity, f"level 3 says it reads as 2: {first}")
    _require(set(two.splitlines()) <= set(rest.splitlines()) and "P workspace.execute-scoped-command" in rest, identity,
             "level 3 holds every line of level 2")
    named = protocol.describe(level=3, name="workspace.read")
    _require(named.startswith("Q level 3") and "workspace.read" in named, identity, f"an exact action at level 3: {named[:200]}")
    line = protocol.run('help("workspace", 3)')
    _require(line["ok"] and "Q level 3 reads as 2" in line["text"], identity, "a CL help() line accepts level 3")
    refusals = []
    for args in ({"level": 1}, {"level": -1, "layer": "workspace"}):
        try:
            protocol.describe(**args)
            refusals.append(None)
        except ValueError as error:
            refusals.append(str(error))
    _require(all(refusal and LEVELS in refusal for refusal in refusals), identity, f"unservable levels name the levels: {refusals}")
    schemas = [dict(properties)["level"] for name, _, properties, _ in DEFINITIONS if name == "cl.describe"]
    _require(len(schemas) == 1 and all(Draft202012Validator(schema).is_valid(3) and not Draft202012Validator(schema).is_valid(-1)
                                        for schema in schemas), identity, f"the tool schemas accept level 3: {schemas}")
    return {"level3": first, "refusal": refusals[0]}


def lines_refusal_case(base: Path) -> dict:
    """neyvia.cl without a usable program (no lines, blank, scopeTools not a list) is refused the same way, and the
    obvious other forms (help= or code= for lines, a list of lines, a JSON call) run the same way and say the plain form, on every route that runs CL: the workspace tool, the owner HTTP route the Claude Code mod uses, the native
    gateway and the Codex MCP server. The refusal says nothing ran, carries the real input schema and a read-only
    next step (cl.describe primer); it binds no task, creates or renews no owner command and writes no lines. A
    usable program still runs (2 Nov: a real Haiku chat got a bare {"error": "'lines'"} after its task was rebound)."""
    from types import SimpleNamespace
    from .neyvia_cl import call, call_owner, owner_protocol
    from .neyvia_gateway import NeyviaToolGateway
    from .neyvia_mcp_stdio import CompactNeyviaMCPServer
    from .neyvia_workspace_tools import workspace_for
    from . import claude_code_host, neyvia_cl
    from unittest import mock
    identity = "cl.lines-refusal-actionable"
    work = base / "cl-lines"
    work.mkdir(parents=True, exist_ok=True)
    workspace = workspace_for(work, SimpleNamespace(root=work, username="owner"))
    session = {"username": "owner", "sessionId": "cl-lines"}
    def refused(answer):
        return (answer.get("ok") is False and answer.get("status") == "cl_input_refused" and "nothing ran" in answer["error"]
                and answer["inputSchema"]["required"] == ["lines"] and "lines" in answer["inputSchema"]["properties"]
                and answer["recovery"] == {"tool": "neyvia.cl.describe", "arguments": {"primer": True}})
    bad = [{"task": "Open example.com"}, {"lines": None}, {"lines": " \n"}, {"lines": 'help("notes")', "scopeTools": "neyvia.notes.read"}]
    owner = [call_owner(workspace, "neyvia.cl", dict(args), session=session, owner="owner") for args in bad]
    _require(all(refused(answer) for answer in owner), identity, f"owner route refusals: {owner}")
    _require("cl-lines" not in (getattr(workspace, "owner_cl_protocols", None) or {}), identity,
             "a refused program created an owner command")
    protocol = owner_protocol(workspace, session, "owner")
    first = call_owner(workspace, "neyvia.cl", {"lines": 'help("notes")', "task": "first intent"}, session=session, owner="owner")
    call_owner(workspace, "neyvia.cl", {"task": "second intent"}, session=session, owner="owner")
    _require(first["ok"] and protocol.gateway.cl_task_text == "first intent" and protocol.host.task_text == "first intent",
             identity, "a refused program rebound the owner's task")
    _require(refused(call(workspace, "cl", {"task": "x"})) and call(workspace, "cl", {"lines": 'help("notes")'})["ok"],
             identity, "workspace route")
    (work / "a.txt").write_text("hello", encoding="utf-8")
    for form in ({"help": "notes"}, {"code": 'workspace.read(path="a.txt")'}, {"lines": ['workspace.read(path="a.txt")']},
                 {"lines": 'workspace.read(\n  path="a.txt",\n)'}, {"lines": '1. workspace.read(path="a.txt");  # the greeting'},
                 {"lines": '{"tool": "workspace.read", "arguments": {"path": "a.txt"}}'}, {"lines": 'look(do="file", path="a.txt")'},
                 {"lines": 'workspace.write(file="b.txt", text="one\ttwo")'}, {"lines": 'change(do="write", path="c.txt", content="x")'},
                 {"lines": 'cl_describe(name="neyvia.files.mkdir")'}, {"lines": 'show(h1)'}):
        taken = call_owner(workspace, "neyvia.cl", dict(form), session=session, owner="owner")
        _require(taken["ok"] and taken["text"].startswith("I "), identity, f"{form} runs and says the plain form: {taken['text'][:300]}")
    passed = call_owner(workspace, "neyvia.cl", {"lines": 'workspace.read(path="a.txt", colour="red")'}, session=session, owner="owner")
    _require(passed["ok"] and "I workspace.read has no field colour; it takes path, " in passed["text"], identity,
             f"a field the tool passes over is named: {passed['text'][:300]}")
    from .connected_sessions.authors import Sender
    agent = {"session": session, "owner": "owner", "protocol": protocol, "principal": Sender("agent", "run-1", "mcp", "a chat")}
    told = call_owner(workspace, "neyvia.cl", {"lines": 'workspace.read(path="a.txt")', "task": "another intent"}, **agent)
    _require(told["ok"] and "task= left out" in told["text"] and protocol.gateway.cl_task_text == protocol.host.task_text == "first intent",
             identity, f"a chat's own task stays and its call still runs: {told['text'][:300]}")
    _require(call_owner(workspace, "neyvia.cl.describe", {"level": 0, "task": "another intent"}, **agent)["ok"]
             and protocol.gateway.cl_task_text == "first intent", identity, "describe keeps the chat's own task too")
    _require((work / "b.txt").read_text(encoding="utf-8") == "one\ttwo" and (work / "c.txt").is_file(), identity, "what was read as meant is what was written")
    for line, says in (('change(do="chat archive", id="mod_x")', "session.archive did not run: this chat may not do it"),
                       ('change(path="a.txt")', "files.move arguments: needs to"), ('look(do="trash", path="a.txt")', "X line 1 -> ")):
        kept = call_owner(workspace, "neyvia.cl", {"lines": line}, session=session, owner="owner")
        _require(not kept["ok"] and says in kept["text"] and (work / "a.txt").is_file(), identity, f"{line} does not get past its own tool's rules: {kept['text'][:300]}")
    gateway = NeyviaToolGateway(work, allow_mutations=False, permission_mode="read-only", managed_capabilities=False)
    _require(refused(gateway.call_native("neyvia.cl", {})) and gateway.call_native("neyvia.cl", {"lines": 'help("notes")'})["ok"],
             identity, "native gateway route")
    server = CompactNeyviaMCPServer(work, read_only=True)
    def mcp(arguments):
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "neyvia.cl", "arguments": arguments}})["result"]
    missing = mcp({})
    _require(missing["isError"] and refused(missing["structuredContent"]) and not mcp({"lines": 'help("notes")'})["isError"],
             identity, f"Codex MCP route: {missing}")
    with mock.patch.object(claude_code_host, "_pack", return_value={"tools": [{"neyviaName": "neyvia.cl", "name": "cl", "description": neyvia_cl.ABOUT, "inputSchema": missing["structuredContent"]["inputSchema"]}]}), \
            mock.patch.object(neyvia_cl, "owner_protocol", side_effect=AssertionError("invalid CL created a mod interpreter")), \
            mock.patch("grant_agent.agent_message_authority.mod_call_admission",  # who may call is its own contract; this workspace has no chats
                       side_effect=lambda workspace, body, auth: (agent["principal"], body, auth)):
        mod = claude_code_host.call_tool(workspace, work, {"session": "cl-lines", "tool": "cl", "args": {"task": "third intent"}},
                                        auth=session, owner="owner")
    _require(refused(mod) and protocol.gateway.cl_task_text == "first intent", identity, "mod boundary refused before interpreter")
    return {"refusal": owner[0]["error"].split(".")[0], "routes": 5}


def describe_refusal_case(base: Path) -> dict:
    """neyvia.cl.describe with an argument it does not have (format=...) is refused by name on every CL route
    (workspace tool, owner HTTP route, native gateway, Codex MCP server): nothing is read, the real input schema and a
    level-0 describe step come back, and a host key starting with an underscore or the task binding still passes. A
    usable describe still reads, and query= finds tools by words (2 Nov, scratch clsb-1250: query= came back as a raw
    Python TypeError)."""
    from types import SimpleNamespace
    from .neyvia_cl import call, call_owner
    from .neyvia_gateway import NeyviaToolGateway
    from .neyvia_mcp_stdio import CompactNeyviaMCPServer
    from .neyvia_workspace_tools import workspace_for
    identity = "cl.describe-unknown-argument-refused"
    work = base / "cl-describe"
    work.mkdir(parents=True, exist_ok=True)
    workspace = workspace_for(work, SimpleNamespace(root=work, username="owner"))
    session = {"username": "owner", "sessionId": "cl-describe"}
    def refused(answer):
        return (answer.get("ok") is False and answer.get("code") == "unknown_describe_argument" and "no format argument" in answer["error"]
                and "nothing was read" in answer["error"] and "name" in answer["inputSchema"]["properties"]
                and answer["recovery"] == {"tool": "neyvia.cl.describe", "arguments": {"level": 0}})
    owner = call_owner(workspace, "neyvia.cl.describe", {"format": "json"}, session=session, owner="owner")
    _require(refused(owner), identity, f"owner route: {owner}")
    _require(call_owner(workspace, "neyvia.cl.describe", {"level": 0, "task": "read the index"}, session=session, owner="owner")["ok"],
             identity, "a usable describe with a task binding was refused on the owner route")
    _require(refused(call(workspace, "cl.describe", {"format": "json", "level": 1})) and call(workspace, "cl.describe", {"level": 0})["ok"],
             identity, "workspace route")
    gateway = NeyviaToolGateway(work, allow_mutations=False, permission_mode="read-only", managed_capabilities=False)
    _require(refused(gateway.call_native("neyvia.cl.describe", {"format": "json"}))
             and gateway.call_native("neyvia.cl.describe", {"level": 0})["ok"], identity, "native gateway route")
    server = CompactNeyviaMCPServer(work, read_only=True)
    def mcp(arguments):
        return server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "neyvia.cl.describe", "arguments": arguments}})["result"]
    unknown = mcp({"format": "json"})
    _require(unknown["isError"] and refused(unknown["structuredContent"]) and not mcp({"level": 0})["isError"],
             identity, f"Codex MCP route: {unknown}")
    found = call_owner(workspace, "neyvia.cl.describe", {"query": "make a folder"}, session=session, owner="owner")
    _require(found["ok"] and found["text"].startswith("A files.mkdir(") and 'help("files")' in found["text"], identity,
             f"query= finds the plain call first: {found['text'][:400]}")
    return {"refusal": owner["error"].split(";")[0], "routes": 4}


def procedure_own_goal_case(base: Path) -> dict:
    """A procedure whose G reads results its own steps save (browser.open-obscura-tab: opened = its browser.open
    result) is described as checking that G itself after its steps, with the run line, never as a G a caller can copy;
    a caller G that names the saved result is still refused, with the procedure and run line in the refusal, while
    any other unknown name keeps the plain refusal. The procedure's G is a real observer read bound to the saved
    result: complete passes, loading does not (2 Nov: a Haiku chat copied 'G: ...opened.tabId...' from describe
    and got only "Unknown goal binding: opened")."""
    from unittest import mock
    identity = "cl.procedure-own-goal-not-copyable"
    work = base / "cl-own-goal"
    work.mkdir(parents=True, exist_ok=True)
    protocol = _cl_protocol(work, None)
    described = protocol.describe(level=2, name="browser.open-obscura-tab")
    line = next((row for row in described.splitlines() if row.startswith("P browser.open-obscura-tab(")), "")
    _require("checks its own G after its steps (opened = its browser.open result)" in line and " G: " not in line
             and 'run browser.open-obscura-tab(...) then done("summary")' in line, identity, f"describe line: {line}")
    copied = protocol.run('G: browser.observe(tabId=opened.tabId)["readyState"] == "complete"\ndone("opened")')
    _require(not copied["ok"] and "Unknown goal binding: opened. opened is saved by a step inside browser.open-obscura-tab" in copied["text"]
             and "run browser.open-obscura-tab(...)" in copied["text"], identity, f"copied G refusal: {copied['text'][-400:]}")
    other = protocol.run('G: notes.read(path=nothere)["content"] == "x"')
    _require(not other["ok"] and "Unknown goal binding: nothere" in other["text"] and "is saved by a step inside" not in other["text"], identity,
             f"other unknown names stay plain: {other['text'][-200:]}")
    host, reads = protocol.host, []
    goal = host.procedures[host._procedure_key("browser.open-obscura-tab")]["goal"]
    for state in ("loading", "complete"):
        def observe(name, positional, arguments, state=state):
            reads.append((name, dict(arguments)))
            return {"readyState": state}
        with mock.patch.object(host, "_observer", observe):
            checked = host.evaluate(goal, {"opened": {"tabId": "tab-7"}})
        _require(checked["passed"] is (state == "complete"), identity, f"{state} -> {checked['passed']}")
    _require([args.get("tabId") for _, args in reads] == ["tab-7", "tab-7"], identity, f"the G reads the saved tab: {reads}")
    return {"line": line[:90], "copied": "refused with run line", "observer": reads[0][0]}


def refused_change_case(base: Path) -> dict:
    """A change refused before it runs (a missing argument, here) is not a change done() waits on: after the same folder is
    made and checked by the Files procedure, done() passes. A change that did run and failed still blocks done(),
    and the refusal names that call and why, not "Q G []" (2 Nov, real native Neyvia chat clmk-1226: a bare mkdir
    refused for want of a G kept every later done() at "refused -G", so a made and checked folder stayed unfinished)."""
    import uuid
    from unittest import mock
    identity = "cl.refused-change-not-pending"
    work = base / ("cl-refused-" + uuid.uuid4().hex[:8])
    work.mkdir(parents=True)
    folder = (work / "drafts").as_posix()
    with mock.patch.dict(os.environ, {"NEYVIA_LANGUAGE_GATE": "0"}):
        protocol = _cl_protocol(work, {"neyvia.files.mkdir"})
        bare = protocol.run('files.mkdir()')
        _require(not bare["ok"] and "needs path" in bare["text"] and not (work / "drafts").exists(), identity,
                 f"a change without its argument is refused and nothing runs: {bare['text'][-200:]}")
        made = protocol.run('run files.verify-effect-files-mkdir(path="' + folder + '")')
        _require(made["ok"] and "ok +G" in made["text"] and (work / "drafts").is_dir(), identity, f"the procedure makes and checks it: {made['text'][-300:]}")
        done = protocol.run('done("Made the drafts folder; files.stat reads it as a folder.")')
        _require(done["ok"] and done["doneStatus"] == "ok", identity, f"done() passes after the refused change: {done['text'][-400:]}")
        again = _cl_protocol(work, {"neyvia.files.mkdir"})
        failed = again.run('G: files.stat(path="' + folder + '")["kind"] == "folder"\nfiles.mkdir(path="' + folder + '")')
        blocked = again.run('done("The drafts folder is there.")')
    _require(not failed["ok"] and "already exists" in failed["text"], identity, f"a second mkdir runs and fails: {failed['text'][-200:]}")
    _require(not blocked["ok"] and blocked["doneStatus"] == "refused" and '"action":"files.mkdir"' in blocked["text"]
             and "has not passed its effect checks" in blocked["text"], identity, f"a failed change that ran still blocks done(), by name: {blocked['text'][:400]}")
    return {"afterRefusal": done["doneStatus"], "afterFailedRun": blocked["doneStatus"], "reason": blocked["text"].splitlines()[1][:160]}


def files_relative_case(base: Path) -> dict:
    """A relative Files path means the tool's own root (a chat's tool server runs with --root = its project), never the
    process's working folder: G files.stat(path="drafts"), files.mkdir(path="drafts") and done() act on and read the
    same folder of the project, while this process sits elsewhere (2 Nov, real chat clsb-1241: the G read the tool
    server's cwd, so done() stayed refused although the folder was made). Paths outside every place stay refused."""
    import uuid
    from unittest import mock
    from .neyvia_files_tools import guard
    identity = "files.relative-path-own-root"
    work = base / ("files-rel-" + uuid.uuid4().hex[:8])
    elsewhere = base / ("cwd-" + uuid.uuid4().hex[:8])
    work.mkdir(parents=True)
    elsewhere.mkdir(parents=True)
    before = os.getcwd()
    try:
        os.chdir(elsewhere)
        with mock.patch.dict(os.environ, {"NEYVIA_LANGUAGE_GATE": "0"}):
            ran = _cl_protocol(work, {"neyvia.files.mkdir"}).run(
                'G: files.stat(path="drafts")["kind"] == "folder"\nfiles.mkdir(path="drafts")\ndone("Made the drafts folder.")')
    finally:
        os.chdir(before)
    _require(ran["ok"] and ran["doneStatus"] == "ok" and (work / "drafts").is_dir() and not (elsewhere / "drafts").exists(),
             identity, f"relative G, change and done() use the project: {ran['text'][-400:]}")
    refused = []
    # What leads out of every place on this kind of computer; a drive letter is an ordinary folder name off Windows.
    for outside in (("C:/Windows/System32/drivers", "\\\\server\\share\\x") if os.name == "nt" else ("/usr/share/drivers", "../../outside")):
        try:
            guard(work, outside)
            refused.append(None)
        except ValueError as error:
            refused.append(str(error))
    _require(all(refused), identity, f"paths outside every place stay refused: {refused}")
    return {"done": ran["doneStatus"], "made": str((work / "drafts").relative_to(base)), "outside": refused[0]}


def completion_recheck_case(base: Path) -> dict:
    """The check after a native turn reads the same action receipts the turn's tool server wrote: a chat whose tool
    server keeps receipts under NEYVIA_PROOF_ROOT ran workspace.execute-scoped-command and done() passed, and the
    recheck (neyvia_agent._product_cl_completion, a fresh gateway) says completed, not "Current observer G no longer
    passes" (2 Nov, real chat clsb-1250: the recheck looked for the command's receipt in the chat folder). Without that
    root the same recheck cannot read the receipt and stays incomplete."""
    import uuid
    from types import SimpleNamespace
    from unittest import mock
    from .neyvia_agent import _product_cl_completion
    from .neyvia_gateway import NeyviaToolGateway
    identity = "cl.completion-recheck-same-receipts"
    chat = base / ("recheck-chat-" + uuid.uuid4().hex[:8])
    receipts = base / ("recheck-state-" + uuid.uuid4().hex[:8])
    chat.mkdir(parents=True)
    receipts.mkdir(parents=True)
    scope, task = "conversation_" + uuid.uuid4().hex, "cl-task-" + uuid.uuid4().hex
    environment = {"NEYVIA_LANGUAGE_GATE": "0", "NEYVIA_PROOF_ROOT": str(receipts), "NEYVIA_PROOF_CONVERSATION_ID": scope}
    command = "from pathlib import Path; Path('drafts').mkdir()"
    with mock.patch.dict(os.environ, environment):
        gateway = NeyviaToolGateway(chat, allow_mutations=True, action_scope=scope, action_root=receipts,
                                    allowed_mutation_tools={"terminal.exec"}, managed_capabilities=False)
        gateway.cl_task_id, gateway.task_goal_root = task, chat
        ran = gateway.call_native("neyvia.cl", {"lines": 'run workspace.execute-scoped-command(command="' + command + '", cwd=".", '
                                                         'maxOutputChars=1000, shell="python", timeoutMs=20000)\n'
                                                         'G: files.stat(path="drafts")["kind"] == "folder"\ndone("Made drafts.")'})
        config = SimpleNamespace(root=chat, control_root=chat, session_id=scope, allow_mutations=True,
                                 native_mutation_tools=("terminal.exec",), permission_mode="workspace")
        rechecked = _product_cl_completion(config, None, task)
        with mock.patch.dict(os.environ, {"NEYVIA_PROOF_ROOT": ""}):
            elsewhere = _product_cl_completion(config, None, task)
    _require(ran.get("ok") and ran.get("doneStatus") == "ok" and (chat / "drafts").is_dir(), identity, f"the run finished: {str(ran.get('text'))[-300:]}")
    _require(rechecked["active"] and rechecked["status"] == "completed", identity, f"the recheck reads the same receipts: {rechecked.get('reason')}")
    _require(elsewhere["status"] != "completed", identity, "a recheck that cannot read the receipts must not call the task completed")
    return {"recheck": rechecked["status"], "withoutReceipts": elsewhere.get("reason")}


def saved_turn_proof_case(base: Path) -> dict:
    """A saved native Neyvia turn keeps what its finish card and transcript read: the observed proof (from the turn
    loop), its usage and the messages steered into it survive the transcript page, so the card says "Neyvia saw" with
    the CL checks instead of "No checks shown" (2 Nov, real chat clsb-1303: the page dropped them)."""
    import uuid
    from .neyvia_conversations import NeyviaConversationStore
    from .connected_sessions.neyvia_items import turn_items
    identity = "native.saved-turn-keeps-proof"
    store = NeyviaConversationStore(base / ("saved-proof-" + uuid.uuid4().hex[:8]))
    conversation = store.create_conversation(title="saved proof")["conversationId"]
    proof = {"verdict": "shown", "checked": ["CL done() checked files.stat(path='drafts')['kind'] == 'folder'"], "notChecked": [],
             "line": "Neyvia saw these checks run.", "source": "observed", "sentBack": True, "claimsDone": False}
    usage = {"requests": 2, "inputTokens": 100, "outputTokens": 20, "totalTokens": 120, "reportedByTransport": True}
    store.append_turn(conversation, role="user", content="Make drafts")
    store.append_turn(conversation, role="assistant", content="Made drafts.", metadata={"runtimeResult": {
        "runtime": "neyvia-agent", "status": "completed", "proof": proof, "usage": usage,
        "steeredMessages": [{"text": "also check it", "at": 1793620000.0}]}})
    turn = [t for t in store.get_conversation_page(conversation, turn_limit=4)["turns"] if t["role"] == "assistant"][0]
    items, _ = turn_items(turn=turn, ordinal=1)
    main = items[-1]
    _require(main.data.get("proof") == proof and main.data.get("usage") == usage, identity, f"the card's proof and usage survive: {main.data}")
    _require(any(item.kind == "user" and item.data.get("steered") for item in items), identity, "the steered message stays in the transcript")
    return {"proof": main.data["proof"]["verdict"], "usage": main.data["usage"]["totalTokens"], "steered": True}


def search_bounded_case(base: Path) -> dict:
    """workspace.search, the route a native agent is told to use instead of a recursive terminal command, walks a large
    workspace with ripgrep when it is on the PATH (os.walk alone took 20 s on this 55,000-file source tree, so every
    search ran out of its 30 s budget empty, and the lanes' Get-ChildItem -Recurse timed out the same way on 21 Oct).
    Its policy is unchanged: hidden files searched, links and junctions not followed, excluded and generated folders,
    binary files and the include glob respected. An empty query finds files by name, one row per file. A terminal
    command that looks like a recursive search and times out names that route; any other timeout does not."""
    import shutil
    import subprocess
    from .research import search_workspace_detailed
    from .native_commands import execute_local_command
    identity = "native.search-bounded"
    root = base / "search" / "root"
    outside = base / "search" / "outside"
    for folder in (root / "src", root / "node_modules" / "pkg", root / "deep" / "target", outside):
        folder.mkdir(parents=True, exist_ok=True)
    for index in range(400):
        (root / "src" / f"part{index % 20}").mkdir(exist_ok=True)
        (root / "src" / f"part{index % 20}" / f"file_{index}.txt").write_text("alpha\nbeta\ngamma\n", encoding="utf-8")
    (root / "src" / "hit.txt").write_text("the needle line\n", encoding="utf-8")
    (root / "target").write_text("needle in a file named target\n", encoding="utf-8")
    (root / "deep" / "target" / "gen.txt").write_text("needle in generated output\n", encoding="utf-8")
    (root / "node_modules" / "pkg" / "dep.txt").write_text("needle in a package\n", encoding="utf-8")
    (root / "src" / "blob.bin").write_bytes(b"needle\x00\x01")
    (outside / "secret.txt").write_text("needle outside\n", encoding="utf-8")
    linked = False
    if os.name == "nt" and not (root / "link").exists():
        subprocess.run(["cmd", "/c", "mklink", "/J", str(root / "link"), str(outside)], capture_output=True,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    linked = (root / "link").exists()
    rg = bool(shutil.which("rg"))
    found = search_workspace_detailed(root, "needle", "**/*", 50)
    if linked:
        os.rmdir(root / "link")  # removes the junction only, so no later cleanup of the scratch root can follow it
    paths = sorted(Path(row["path"]).as_posix() for row in found["matches"])
    _require(paths == ["src/hit.txt", "target"] and found["complete"], identity, f"policy kept: {paths} {found}")
    _require(not rg or found.get("walker") == "rg", identity, f"ripgrep walks the folder when it is on the PATH: {found}")
    names = search_workspace_detailed(root, "", "**/file_1*.txt", 200)
    rows = [Path(row["path"]).name for row in names["matches"]]
    _require(len(rows) == len(set(rows)) == 111 and names["complete"], identity, f"empty query lists each file once: {len(rows)}")
    narrowed = search_workspace_detailed(root, "", "src/part3/*.txt", 200)
    _require(len(narrowed["matches"]) == 20, identity, f"a fixed folder prefix narrows the walk: {len(narrowed['matches'])}")
    started = time.perf_counter()
    source = search_workspace_detailed(REPO, "", "**/goal_loop.py", 20)
    seconds = round(time.perf_counter() - started, 2)
    if rg:
        _require(any(Path(row["path"]).as_posix() == "src/grant_agent/goal_loop.py" for row in source["matches"]) and seconds < 10,
                 identity, f"a name search over the whole source tree answers in seconds: {seconds} s {source['complete']}")
    shell = "powershell" if os.name == "nt" else "bash"
    pause = "; Start-Sleep 5" if shell == "powershell" else "; sleep 5"
    recursive = execute_local_command({"command": "Get-ChildItem -Recurse . | Out-Null" + pause if shell == "powershell"
                                       else "find . -name '*.txt' > /dev/null" + pause, "shell": shell, "timeoutMs": 1500}, default_cwd=root)
    other = execute_local_command({"command": ("Start-Sleep 5" if shell == "powershell" else "sleep 5"), "shell": shell, "timeoutMs": 1500},
                                  default_cwd=root)
    _require(recursive["status"] == "timed_out" and "workspace.search" in recursive["error"] and "empty query" in recursive["error"],
             identity, f"a timed-out recursive search names the route: {recursive['error']}")
    _require(other["status"] == "timed_out" and "workspace.search" not in other["error"], identity, f"other timeouts stay plain: {other['error']}")
    return {"ripgrep": rg, "junction": linked, "sourceTreeSeconds": seconds, "files": len(rows)}


def read_outside_case(base: Path) -> dict:
    """workspace.read of a file outside the chat's folder is refused with words that say why (a chat reads only its own
    workspace folder) and what to do instead (a read-only terminal.exec command in Full access, or ask the person or
    the starting agent to copy it in or start the chat there), naming both folders; nothing of the file is read
    (21 Oct: a lane got only "path must stay inside the workspace root")."""
    from .native_tools import NativeToolRegistry
    identity = "native.read-outside-explained"
    root = base / "read" / "workspace"
    root.mkdir(parents=True, exist_ok=True)
    (root / "inside.txt").write_text("inside", encoding="utf-8")
    secret = base / "read" / "outside.txt"
    secret.write_text("outside-content-marker", encoding="utf-8")
    registry = NativeToolRegistry(root)
    refusals = []
    for path in (str(secret), "../outside.txt"):
        receipt = registry.call("workspace.read", {"path": path})
        refusals.append(receipt["error"])
        _require(receipt["ok"] is False and "outside-content-marker" not in json.dumps(receipt), identity, "nothing of the file is read")
    for error in refusals:
        _require("inside the workspace root" in error and str(root.resolve()) in error and str(secret.resolve()) in error
                 and "reads only its own workspace folder" in error and "terminal.exec" in error
                 and ("Get-Content -LiteralPath" in error or os.name != "nt" and "head -n 200 " in error)
                 and "copy it into the workspace" in error, identity, f"the refusal says why and what to use: {error}")
    inside = registry.call("workspace.read", {"path": "inside.txt"})
    _require(inside["ok"] and inside["result"]["content"] == "inside", identity, "a file inside still reads")
    return {"refusal": refusals[0][:160]}


def blocked_escalates_case(base: Path) -> dict:
    """A native chat that is blocked asks instead of stopping: recording the goal as blocked, or ending a reply that
    declares itself BLOCKED, raises one question (the blocker, what was tried, three ways on) that the person or the
    agent that started the chat answers with its next message, so the run ends waiting for input, never as blocked
    (21 Oct: a lane stopped as BLOCKED after 40 minutes on a budget it set itself; its lead found out by reading it)."""
    from .agent_questions import answer_pending_question, list_questions
    from .goal_loop import BLOCKED_OPTIONS, GOAL_TOOL_DESCRIPTION, GoalLoop, declares_blocked, escalate_blocked
    identity = "native.blocked-escalates"
    root = base / "blocked"
    root.mkdir(parents=True, exist_ok=True)
    (root / ".agent_control" / "agent_questions.json").unlink(missing_ok=True)
    loop = GoalLoop(root, "lane-1")
    loop.activate("Make the validator accept the new move set")
    loop.update("blocked", blocker="The shared validator refuses every build", evidence="Four rebuilds with different flags")
    asked = escalate_blocked(root, "lane-1", "The shared validator refuses every build", "Four rebuilds with different flags")
    _require(asked and asked["question"].startswith("Blocked: The shared validator refuses every build")
             and asked["options"] == BLOCKED_OPTIONS and "Four rebuilds" in asked["context"], identity, f"the blocker becomes a question: {asked}")
    _require(escalate_blocked(root, "lane-1", "again") is None and len(list_questions(root, "lane-1")) == 1, identity, "one question at a time")
    loop.after_round(requests=1, pending_question=True)
    _require(loop.stop_reason == "input_required", identity, f"the run ends waiting for input, not blocked: {loop.stop_reason}")
    replies = {"BLOCKED: shared validator": True, "**Status: BLOCKED** after 4 attempts": True, "- BLOCKED on the validator": True,
               "I unblocked the build.": False, "Nothing is blocked now.": False, "": False}
    _require({text: declares_blocked(text) for text in replies} == replies, identity, "only a reply that declares itself BLOCKED is caught")
    reply = escalate_blocked(root, "lane-2", "BLOCKED: shared validator refuses the build")
    _require(reply and "shared validator" in reply["question"], identity, "a BLOCKED reply asks too")
    answered = answer_pending_question(root, "lane-1", "Use the fixture validator and continue")
    _require(answered and answered["status"] == "answered" and not list_questions(root, "lane-1"), identity, "the next message answers it")
    _require("not a blocker" in GOAL_TOOL_DESCRIPTION and "question" in GOAL_TOOL_DESCRIPTION, identity, "the goal tool says blocked asks")
    agent = (REPO / "src/grant_agent/neyvia_agent.py").read_text(encoding="utf-8")
    chat = (REPO / "src/grant_agent/web_backend_chat.py").read_text(encoding="utf-8")
    _require("escalate_blocked(question_root(selected.control_root or selected.root), selected.session_id, blocker, evidence)" in agent
             and "declares_blocked(output," in agent and "escalate_blocked(question_root(control_root), selected.session_id, output)" in agent
             and "answer_pending_question(runtime_workspace, session_id" in chat, identity,
             "the native chat raises it on blocked and on a BLOCKED reply, and a sent message answers it")
    return {"question": asked["question"][:120], "stop": loop.stop_reason}


def manual_index_bound_case(base: Path) -> dict:
    """neyvia.manual.index through the tool path (/api/ui/tools/call runs the same gateway call) answers a repeated call
    within half a second of index() itself, with the same manuals and chapters a full get_manual() load gives for that
    workspace; a promoted revision changes that workspace's index at once and no other, a catalog change is a fresh
    read, and callers get their own copy (21 Oct: 10-12 s per warm call, 63 s on the live service before an apply)."""
    from . import neyvia_manuals as nm
    from .neyvia_gateway import NeyviaToolGateway
    identity = "manual.index-bounded"
    work = base / "index"
    root = work / ".neyvia"
    root.mkdir(parents=True, exist_ok=True)

    def full(selected):
        return {"schema": "neyvia.manual-index.v2", "load": "neyvia.manual.load(id, chapter)",
                "manuals": [{"id": row["id"], "description": row["description"],
                             "chapters": list(nm.get_manual(row["id"], selected)[2]["chapters"])} for row in nm.records()]}

    gateway = NeyviaToolGateway(work, allow_mutations=True, action_scope="http-owner:contract", permission_mode="workspace")
    started = time.perf_counter()
    first = gateway.call_native("neyvia.manual.index", {})
    cold = time.perf_counter() - started
    _require(first.get("ok") and len(first["result"]["manuals"]) == len(nm.records()), identity, f"the tool answers: {str(first)[:300]}")
    warm, direct = [], []
    for _ in range(3):
        started = time.perf_counter()
        receipt = gateway.call_native("neyvia.manual.index", {})
        warm.append(time.perf_counter() - started)
        started = time.perf_counter()
        nm.index(root)
        direct.append(time.perf_counter() - started)
    _require(min(warm) <= min(direct) + 0.5, identity, f"a repeated call is within 0.5 s of index(): {warm} vs {direct}")
    _require({key: receipt["result"][key] for key in ("schema", "manuals", "load")} == nm.index(root) == full(root),
             identity, "the tool and index() give what a full manual load gives")
    data = nm.get_manual("neyvia")[2]
    first_chapter = next(iter(data["chapters"]))
    data["chapters"]["renamed-for-contract"] = data["chapters"].pop(first_chapter)
    raw = json.dumps(data).encode()
    import hashlib
    sha = hashlib.sha256(raw).hexdigest()
    (root / "manual-versions" / "neyvia").mkdir(parents=True, exist_ok=True)
    (root / "manual-versions" / "neyvia" / (sha + ".json")).write_bytes(raw)
    (root / "manual-versions" / "neyvia.json").write_text(json.dumps({"sha256": sha}), encoding="utf-8")
    chapters = lambda result: next(row for row in result["manuals"] if row["id"] == "neyvia")["chapters"]
    revised = gateway.call_native("neyvia.manual.index", {})["result"]
    _require("renamed-for-contract" in chapters(revised) and revised["manuals"] == full(root)["manuals"], identity,
             "a promoted revision shows at once, as a full load shows it")
    _require("renamed-for-contract" not in chapters(nm.index()), identity, "a revision changes only its own workspace")
    chapters(revised).append("caller-edit")
    _require("caller-edit" not in chapters(nm.index(root)), identity, "each caller gets its own copy")
    stamp, reads = nm.catalog_stamp, []
    original = nm.document
    try:
        nm.catalog_stamp = lambda **kwargs: stamp(**kwargs) + (("contract-edit", time.time_ns(), 0),)
        nm.document = lambda *args, **kwargs: reads.append(1) or original(*args, **kwargs)
        changed = nm.index(root)
        _require(len(reads) == len(nm.records()) and "renamed-for-contract" in chapters(changed), identity,
                 "a catalog change reads the manuals again")
    finally:
        nm.catalog_stamp, nm.document = stamp, original
    return {"coldS": round(cold, 2), "warmS": [round(value, 3) for value in warm],
            "indexS": [round(value, 3) for value in direct], "manuals": len(revised["manuals"])}


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-harness-depth-")) / "harness-depth").resolve()
    base.mkdir(parents=True, exist_ok=True)
    cases = []
    if wants("proofs.observed-checks-bound"):
        checked(cases, "proofs.observed", "proofs.observed-checks-bound", observed_checks_case)
    if wants("proofs.area-receipt"):
        checked(cases, "proofs.area", "proofs.area-receipt", area_receipt_case, base)
    if wants("proofs.stale-manual-isolated"):
        checked(cases, "proofs.stale", "proofs.stale-manual-isolated", stale_manual_case)
    if wants("proofs.campaign-pins-declarations"):
        checked(cases, "proofs.pin", "proofs.campaign-pins-declarations", campaign_pin_case, base)
    if wants("agents.message.any-session-id"):
        checked(cases, "agents.message", "agents.message.any-session-id", message_any_id_case, base)
    if wants("proofs.stale-manual-chat-start"):
        checked(cases, "proofs.stale-start", "proofs.stale-manual-chat-start", stale_manual_start_case)
    if wants("update.apply.stale-manuals-refused"):
        checked(cases, "update.stale", "update.apply.stale-manuals-refused", stale_manual_release_case)
    if wants("native.provider-key-rejected"):
        checked(cases, "native.key", "native.provider-key-rejected", credential_rejected_case, base)
    if wants("attention.scripted-runs-quiet"):
        checked(cases, "attention.quiet", "attention.scripted-runs-quiet", quiet_scripted_runs_case)
    if wants("cl.bare-change-host-checked"):
        checked(cases, "cl.bare", "cl.bare-change-host-checked", bare_change_case, base)
    if wants("cl.plan-runs-nothing"):
        checked(cases, "cl.plan", "cl.plan-runs-nothing", plan_case, base)
    if wants("cl.answers-in-time"):
        checked(cases, "cl.in-time", "cl.answers-in-time", answers_in_time_case, base)
    if wants("cl.help-opens-with-real-calls"):
        checked(cases, "cl.help-opens", "cl.help-opens-with-real-calls", help_opens_case, base)
    if wants("cl.checked-change-closes-itself"):
        checked(cases, "cl.closes", "cl.checked-change-closes-itself", closes_itself_case, base)
    if wants("cl.failure-says-why"):
        checked(cases, "cl.why", "cl.failure-says-why", failure_says_why_case)
    if wants("cl.no-dead-ends"):
        checked(cases, "cl.dead-ends", "cl.no-dead-ends", no_dead_end_case, base)
    if wants("manual.drift-named-in-one-pass"):
        checked(cases, "manual.drift", "manual.drift-named-in-one-pass", manuals_ground_case, base)
    if wants("cl.describe-levels"):
        checked(cases, "cl.levels", "cl.describe-levels", describe_levels_case, base)
    if wants("cl.lines-refusal-actionable"):
        checked(cases, "cl.lines", "cl.lines-refusal-actionable", lines_refusal_case, base)
    if wants("cl.describe-unknown-argument-refused"):
        checked(cases, "cl.describe-args", "cl.describe-unknown-argument-refused", describe_refusal_case, base)
    if wants("cl.procedure-own-goal-not-copyable"):
        checked(cases, "cl.own-goal", "cl.procedure-own-goal-not-copyable", procedure_own_goal_case, base)
    if wants("cl.refused-change-not-pending"):
        checked(cases, "cl.refused", "cl.refused-change-not-pending", refused_change_case, base)
    if wants("files.relative-path-own-root"):
        checked(cases, "files.relative", "files.relative-path-own-root", files_relative_case, base)
    if wants("cl.completion-recheck-same-receipts"):
        checked(cases, "cl.recheck", "cl.completion-recheck-same-receipts", completion_recheck_case, base)
    if wants("native.saved-turn-keeps-proof"):
        checked(cases, "native.saved-proof", "native.saved-turn-keeps-proof", saved_turn_proof_case, base)
    if wants("native.search-bounded"):
        checked(cases, "native.search", "native.search-bounded", search_bounded_case, base)
    if wants("native.read-outside-explained"):
        checked(cases, "native.read", "native.read-outside-explained", read_outside_case, base)
    if wants("native.blocked-escalates"):
        checked(cases, "native.blocked", "native.blocked-escalates", blocked_escalates_case, base)
    if wants("manual.index-bounded"):
        checked(cases, "manual.index", "manual.index-bounded", manual_index_bound_case, base)
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]}),
            "failed": [[case["contracts"][0], case.get("error")] for case in cases if not case["ok"]]}


if __name__ == "__main__":
    import sys
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
