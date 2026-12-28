"""Contracts that the runtime manuals' own checks observe the goal of their procedure step.

Each case produces the step's goal with the real owner on a scratch state root (the native self-check, a hidden Git
note, a loopback HTTP fetch, a published output, the C8e hidden child and replay, an edge campaign), observes it
through the check's own read tool, and proves with manual_check_proof.require that the check passes on that real
result and fails on results that miss the goal (a run that ran nothing, a stale revision, another document, changed
bytes, another pane request, a replay of absent records). Nothing touches live data."""
from __future__ import annotations

from .runs_root import p22
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from copy import deepcopy
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
P22_ROOT = p22() / "manual-checks-runtime"
CONTRACTS = ("manual-checks.native-runtime.self-check-receipt", "manual-checks.native-applications.revisions-and-save",
             "manual-checks.tools-depth.cached-and-owned-body", "manual-checks.outputs.published-and-opened",
             "manual-checks.runtime-provider.child-and-replay", "manual-checks.edge-contracts.status-reads-campaign",
             "manual-checks.tools-depth.python-kernel-session", "manual-checks.native-runtime.status-not-ok-when-nothing-ran",
             "manual-checks.proofs-b-desktop.receipt-and-evidence")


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


def _root(base: Path, name: str) -> Path:
    from .proof_credential_guard import prepare_broker_fixture
    # Short scratch path: Windows Git refuses to initialize a repository whose absolute path nears the
    # 260-character limit, and this area nests several levels under the verifier's area root. A short
    # random directory (instead of the former long "<name>-" prefix) keeps the whole path well below it.
    root = Path(tempfile.mkdtemp(prefix="", dir=base)).resolve()
    prepare_broker_fixture(root)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    return root


def _registry(root: Path):
    from .native_tools import NativeToolRegistry
    from .neyvia_manuals import checked_action_output, unwrap
    registry = NativeToolRegistry(root)

    def call(tool, arguments):
        return unwrap(checked_action_output(registry, tool, registry.call(tool, arguments)))
    return registry, call


def _returns(manual_id, chapter, action, value, identity):
    """The saved step result satisfies the action's declared return type, which the checks' $result refs rely on."""
    from jsonschema import Draft202012Validator
    from .cl.manuals import cl_to_manual
    data = cl_to_manual((REPO / "manuals/cl" / (manual_id + ".cl")).read_text(encoding="utf-8"))
    error = next(Draft202012Validator(data["chapters"][chapter]["actions"][action]["returns"]).iter_errors(value), None)
    _require(error is None, identity, f"{manual_id}/{chapter}/{action} result violates its declared returns: {error and error.message[:200]}")


class _GateContracts:
    """Select the inner native self-check's own cases while this area's gate selection is active."""

    def __init__(self, identities):
        self.identities = identities

    def __enter__(self):
        self.previous = os.environ.get("NEYVIA_GATE_CONTRACTS")
        os.environ["NEYVIA_GATE_CONTRACTS"] = json.dumps(self.identities)

    def __exit__(self, *_):
        if self.previous is None:
            os.environ.pop("NEYVIA_GATE_CONTRACTS", None)
        else:
            os.environ["NEYVIA_GATE_CONTRACTS"] = self.previous


# ---------------------------------------------------------------- native-runtime: the self-check's own receipt

def check_native_runtime(base: Path) -> dict:
    from .manual_check_proof import evaluate, require
    identity = "manual-checks.native-runtime.self-check-receipt"
    root = _root(base, "native-runtime")
    registry, call = _registry(root)
    with _GateContracts(["native.events.append", "native.learning.usage"]):
        proof = call("neyvia.native.runtime.self-check", {})
    _returns("native-runtime", "native-runtime-proofs", "self-check", proof, identity)
    _require(proof["ok"] is True and len(proof["cases"]) == 2 and not proof["failures"], identity, f"the selected native cases ran and passed: {str(proof)[:300]}")
    args = evaluate("native-runtime", "native-runtime-proofs", "completed", {}, results={"proof": proof}, root=root)["args"]
    observed = call("workspace.read", args)
    # A self-check whose selection ran nothing answers ok:false (the tool call fails) and its receipt names no contract.
    with _GateContracts([identity]):
        empty_call = registry.call("neyvia.native.runtime.self-check", {})
    empty = empty_call["result"]
    _require(empty_call["ok"] is False and empty["ok"] is False and empty["cases"] == [] and empty.get("reason"), identity,
             "an empty selection runs no native case and is not ok")
    ran_nothing = call("workspace.read", {**args, "path": empty["receiptPath"]})
    failed = deepcopy(observed)
    failed["content"] = failed["content"].replace('"ok": true', '"ok": false', 1)
    observer = call("neyvia.native.runtime.observe", {})  # what the old check read: always ok
    proven = require("native-runtime", "native-runtime-proofs", "completed", observed, results={"proof": proof}, root=root,
                     tool="workspace.read", args={"maxChars": 400, "path": proof["receiptPath"]}, misses=[ran_nothing, failed, observer])
    return {"checks": [proven], "receipt": observed["path"], "contracts": proof["contracts"]}


# ---------------------------------------------------------------- native-applications: each revision and the save

def check_native_applications(base: Path) -> dict:
    from . import cua_native_procedures as native
    from .manual_check_proof import require
    identity = "manual-checks.native-applications.revisions-and-save"
    root = _root(base, "native-applications")
    guard_log = root / "guard.jsonl"
    original_guard = native.ZeroDisturbanceGuard

    class IsolatedGuard(original_guard):
        def __init__(self, *args, **kwargs):
            kwargs["external_log"] = guard_log
            super().__init__(*args, **kwargs)

    native.ZeroDisturbanceGuard = IsolatedGuard
    apps = native.NativeApplications(root, register_exit=False)
    session = other = None
    try:
        values = {"value" + str(n): f"Revision {n} of the owned note" for n in range(1, 6)}
        inputs = {"app": "Git", **values}
        before = apps.list_sessions({})
        opened = apps.open({"app": "Git"})
        session = opened["sessionId"]
        _returns("native-applications", "office", "open", opened, identity)
        results = {"opened": opened}
        sessions_args = {"sessionId": session}
        view = apps.list_sessions(sessions_args)
        proven = []
        _require(before["open"] == 0 and view["open"] == 1 and view["session"]["state"] == "open"
                 and (root / ".agent_control/native-application-sessions" / (session + ".json")).is_file(), identity,
                 "the opened session is listed live with its own ledger")
        for n in range(1, 6):
            key = "revision" + str(n)
            results[key] = apps.edit({"sessionId": session, "value": values["value" + str(n)]})
            observed = apps.observe({"sessionId": session, "expected": values["value" + str(n)], "persisted": False})
            misses = [{"ok": True}]
            if n > 1:  # the previous revision's view of this draft is stale now
                misses.append(apps.observe({"sessionId": session, "expected": values["value" + str(n - 1)], "persisted": False}))
            misses.append({**observed, "observed": values["value" + str(n - 1 if n > 1 else 2)]})
            proven.append(require("native-applications", "office", key, observed, inputs=inputs, results=results, root=root,
                                  tool="neyvia.nativeapp.observe", args={"expected": values["value" + str(n)], "persisted": False, "sessionId": session},
                                  misses=misses))
            if n == 4:  # save revision 4 so the final draft has an older saved artifact to be stale against
                apps.persist({"sessionId": session})
        stale_saved = apps.observe({"sessionId": session, "expected": values["value5"], "persisted": True})
        _require(stale_saved["ok"] is False and stale_saved["artifact"]["committedText"] == values["value4"], identity, "before the save, HEAD still holds revision 4")
        results["persist"] = apps.persist({"sessionId": session})
        saved = apps.observe({"sessionId": session, "expected": values["value5"], "persisted": True})
        unsaved = apps.observe({"sessionId": session, "expected": values["value5"], "persisted": False})
        proven.append(require("native-applications", "office", "persist", saved, inputs=inputs, results=results, root=root,
                              tool="neyvia.nativeapp.observe", args={"expected": values["value5"], "persisted": True, "sessionId": session},
                              misses=[stale_saved, unsaved, {**saved, "artifact": {**saved["artifact"], "committedText": values["value4"]}}, {"ok": True}]))
        still_open = apps.list_sessions(sessions_args)
        # A host that went away without closing leaves its ledger at "open": another host reads it as orphaned, not closed.
        orphaned = native.NativeApplications(root, register_exit=False).list_sessions(sessions_args)
        _require(orphaned["session"]["state"] == "orphaned", identity, "an unclosed session seen by another host is orphaned")
        results["closed"] = apps.close({"sessionId": session})
        session = None
        closed = apps.list_sessions(sessions_args)
        _require(results["closed"]["ok"] and closed["open"] == 0, identity, "the owned Git session closed cleanly and is no longer open")
        # Another owned session (one at a time: two live guards would see each other's processes) opened, then closed
        # unsaved: real rows for another session and for a close without a save.
        other = apps.open({"app": "Git"})["sessionId"]
        other_open = apps.list_sessions({"sessionId": other})
        apps.edit({"sessionId": other, "value": "An unsaved draft"})
        apps.close({"sessionId": other})
        unsaved_close = apps.list_sessions({"sessionId": other})
        other = None
        violated = deepcopy(view)
        violated["session"]["guard"].update(ok=False, violations=["foreground_change"])
        proven.insert(0, require("native-applications", "office", "opened", view, inputs=inputs, results=results, root=root,
                                 tool="neyvia.nativeapp.sessions", args=sessions_args,
                                 misses=[{**before, "session": None}, other_open, {**unsaved_close, "session": {**unsaved_close["session"], "sessionId": opened["sessionId"]}},
                                         violated, {**view, "session": {**view["session"], "app": "Mozilla Firefox"}}, {"ok": True}]))
        failed_exit = deepcopy(closed)
        failed_exit["session"]["processes"][-1]["exitCode"] = 1
        failed_exit["session"]["processesExitedCleanly"] = False
        guard_left = deepcopy(closed)
        guard_left["session"]["guard"].update(running=True, closed=False)
        proven.append(require("native-applications", "office", "closed", closed, inputs=inputs, results=results, root=root,
                              tool="neyvia.nativeapp.sessions", args=sessions_args,
                              misses=[still_open, orphaned, unsaved_close, {**unsaved_close, "session": {**unsaved_close["session"], "sessionId": opened["sessionId"]}},
                                      failed_exit, guard_left, {**closed, "session": {**closed["session"], "state": "close-failed", "ok": False}}, {"ok": True}]))
        # The closed record survives the host: a fresh host reads the same final state from the session's ledger.
        from .manual_check_proof import evaluate
        reread = native.NativeApplications(root, register_exit=False).list_sessions(sessions_args)
        _require(evaluate("native-applications", "office", "closed", reread, inputs=inputs, results=results, root=root)["passed"]
                 and reread["session"]["processes"] == closed["session"]["processes"], identity, "a fresh host reads the closed session from its ledger")
        return {"checks": proven, "commit": saved["artifact"]["commit"], "processes": len(closed["session"]["processes"])}
    finally:
        for left in (session, other):
            if left is not None:
                try:
                    apps.close({"sessionId": left})
                except Exception:  # noqa: BLE001 - best-effort release of the owned session
                    pass
        native.ZeroDisturbanceGuard = original_guard


# ---------------------------------------------------------------- tools-depth: cached document and the owned HTTP body

class _Pages(BaseHTTPRequestHandler):
    bodies = {}

    def do_GET(self):  # noqa: N802 - http.server API
        body = self.bodies.get(self.path)
        if body is None:
            self.send_error(404)
            return
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *_):
        return


def check_tools_depth(base: Path) -> dict:
    from .manual_check_proof import require
    identity = "manual-checks.tools-depth.cached-and-owned-body"
    root = _root(base, "tools-depth")
    _, call = _registry(root)
    from .python_kernel import KernelClient
    # A gate worker admits only its assigned loopback ports; outside a gate this is 0 (any free port).
    server = ThreadingHTTPServer(("127.0.0.1", KernelClient._listen_port()), type("Pages", (_Pages,), {"bodies": {
        "/note": "Owned loopback note: cached identity and quote-backed passages. " * 3,
        "/other": "A different loopback page with other words entirely."}}))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}/note"
        other_url = url.replace("/note", "/other")
        # cited-research step 1: web.fetch(maxChars 512) then the cached-document check
        fetched = call("web.fetch", {"url": url, "maxChars": 512})
        _returns("tools-depth", "tools", "web.fetch", fetched, identity)
        inputs = {"url": url, "query": "quote-backed"}
        observed = call("web.read", {"document": fetched["document"], "maxChars": 512})
        other = call("web.read", {"document": call("web.fetch", {"url": other_url, "maxChars": 512})["document"], "maxChars": 512})
        server.RequestHandlerClass.bodies = {**server.RequestHandlerClass.bodies, "/note": "The note changed after it was cached."}
        changed = call("web.fetch", {"url": url, "maxChars": 512, "refresh": True})
        _require(changed["document"] != fetched["document"], identity, "changed bytes produce a new immutable document")
        newer = call("web.read", {"document": changed["document"], "maxChars": 512})
        proven = [require("tools-depth", "tools", "cached-document", observed, inputs=inputs, results={"fetched": fetched}, root=root,
                          tool="web.read", args={"document": fetched["document"], "maxChars": 512},
                          misses=[newer, other, {"document": fetched["document"]}, {**observed, "textSha256": newer["textSha256"]}])]
        # fetch-owned-http-body: an exact, untruncated HTTP 200 body retained under this fetch's handle
        owned_inputs = {"url": url, "maxAgeSeconds": 0, "maxChars": 1000, "refresh": True}
        body = call("web.fetch", {"url": url, "maxAgeSeconds": 0, "maxChars": 1000, "refresh": True})
        owned = call("web.read", {"document": body["document"], "maxChars": 100000})
        proven.append(require("tools-depth", "tools", "owned-http-body", owned, inputs=owned_inputs, results={"observed": body}, root=root,
                              tool="web.read", args={"document": body["document"], "maxChars": 100000},
                              misses=[observed, {**owned, "status": None}, {**owned, "responseTruncated": True},
                                      {**owned, "contentSha256": fetched["contentSha256"]}]))
        # fetch-owned-http-body step 2: web.body re-hashes the retained original bytes (never fetches again).
        retained = call("web.body", {"document": body["document"]})
        _returns("tools-depth", "tools", "web.body", retained, identity)
        stored = root / ".agent_control/web_document_bodies" / (body["document"] + ".bin")
        original = stored.read_bytes()
        _require(retained["intact"] and retained["bytes"] == len(original), identity, "the retained bytes re-hash to the fetch-time hash")
        stored.write_bytes(original.replace(b"changed", b"CHANGED"))
        try:
            tampered = call("web.body", {"document": body["document"]})
        finally:
            stored.write_bytes(original)
        stored.rename(stored.with_suffix(".gone"))
        try:
            missing = call("web.body", {"document": body["document"]})
        finally:
            stored.with_suffix(".gone").rename(stored)
        _require(tampered["status"] == "changed" and missing["status"] == "missing", identity, "changed and removed bytes are reported, not repaired")
        earlier = call("web.body", {"document": fetched["document"]})  # another (earlier) document of the same URL, intact
        proven.append(require("tools-depth", "tools", "retained-body", retained, inputs=owned_inputs, results={"observed": body, "retained": retained},
                              root=root, tool="web.body", args={"document": body["document"]},
                              misses=[tampered, missing, earlier, {**retained, "recordedSha256": tampered["currentSha256"]}, {"ok": True}]))
        _require(call("web.body", {"document": body["document"]})["intact"], identity, "restored bytes verify again")
        return {"checks": proven, "documents": [fetched["document"], body["document"]], "retainedBytes": retained["bytes"]}
    finally:
        server.shutdown()
        server.server_close()


# ---------------------------------------------------------------- tools-depth: the Python kernel session (Full access only)

def check_python_kernel(base: Path) -> dict:
    """The python-kernel-session procedure runs through the agent gateway's own dispatch: refused before any kernel
    starts in a Workspace run, completed in a Full-access run, and each status check fails on a kernel that did not
    keep the setup's state (a restarted kernel, a failed cell, another process, a stopped or still-running kernel)."""
    from .manual_check_proof import require
    from .neyvia_gateway import NeyviaToolGateway
    from .neyvia_manuals import run as run_manual
    from .neyvia_workspace_tools import workspace_for
    identity = "manual-checks.tools-depth.python-kernel-session"
    root = _root(base, "kernel")
    service = workspace_for(root)
    session = "manual-proof"
    inputs = {"session": session, "setup": "kernel_marker = 'neyvia-' + str(6 * 7)\nkernel_marker",
              "probe": "kernel_marker.upper()", "expected": "'NEYVIA-42'"}
    procedure = {"id": "tools-depth", "chapter": "tools", "procedure": "python-kernel-session", "inputs": inputs}
    # A gateway keeps the permission it was started with, so the Full-access run below gets one of its own.
    gateway = NeyviaToolGateway(root, allow_mutations=True, permission_mode="workspace", managed_capabilities=False)
    from .neyvia_manuals import checked_action_output, unwrap
    call = lambda tool, arguments: unwrap(checked_action_output(gateway.native, tool, gateway.native.call(tool, arguments)))  # noqa: E731
    status = lambda: call("python.kernel.status", {"session": session})  # noqa: E731
    try:
        refused = run_manual(service, procedure, gateway.native, gateway.call_native)
        untouched = status()
        _require(refused["status"] == "failed" and "Full access" in str(refused.get("error")) and refused["nextStep"] == 0
                 and untouched["alive"] is False and untouched["pid"] is None and untouched["cells"] == 0, identity,
                 f"a Workspace run is refused before any kernel starts: {str(refused.get('error'))[:200]}")
        gateway = NeyviaToolGateway(root, allow_mutations=True, permission_mode="full-access", managed_capabilities=False)
        done = run_manual(service, procedure, gateway.native, gateway.call_native)
        _require(done["status"] == "completed" and [row["check"] for row in done["checks"]] == ["kernel-started", "kernel-reused", "kernel-stopped"]
                 and all(row["passed"] for row in done["checks"]), identity, f"a Full-access run completes: {str(done.get('error'))[:300]}")
        results = done["results"]
        started, reused, stopped = (row["observed"] for row in done["checks"])
        pid = results["started"]["kernel"]["pid"]
        # Real misses: a fresh kernel that never ran the setup (the probe fails: NameError), and a failed setup cell.
        call("python.kernel", {"session": session, "reset": True})
        restarted = call("python.kernel", {"session": session, "code": "1 + 1"})
        fresh = status()
        probe_lost = _kernel_cell(call, session, inputs["probe"])
        lost_state = status()
        call("python.kernel", {"session": session, "reset": True})
        _kernel_cell(call, session, "raise ValueError('setup failed')")
        failed_setup = status()
        _require(fresh["pid"] != pid and restarted["kernel"]["pid"] == fresh["pid"] and probe_lost["ok"] is False
                 and lost_state["lastCell"]["error"] == "NameError" and failed_setup["lastCell"]["ok"] is False, identity,
                 "a restarted kernel has lost the setup state and a failed cell is recorded as failed")
        rebind = lambda view: {**view, "pid": pid, "lastCell": {**view["lastCell"], "pid": pid}}  # noqa: E731 - isolate the cell outcome
        proven = [
            require("tools-depth", "tools", "kernel-started", started, inputs=inputs, results=results, root=root, tool="python.kernel.status",
                    args={"session": session}, misses=[untouched, fresh, rebind(failed_setup), reused, stopped, {"ok": True}]),
            require("tools-depth", "tools", "kernel-reused", reused, inputs=inputs, results=results, root=root, tool="python.kernel.status",
                    args={"session": session}, misses=[started, lost_state, rebind(lost_state), {**reused, "pid": fresh["pid"]}, stopped, {"ok": True}]),
            require("tools-depth", "tools", "kernel-stopped", stopped, inputs=inputs, results=results, root=root, tool="python.kernel.status",
                    args={"session": session}, misses=[reused, failed_setup, {"ok": True}]),
        ]
        return {"checks": proven, "refusedBeforeStart": True, "kernelPid": pid}
    finally:
        try:
            call("python.kernel", {"session": session, "reset": True})  # stop only this session's own kernel
        except Exception:  # noqa: BLE001 - best effort; the kernel exits with its owner process otherwise
            pass


def _kernel_cell(call, session, code):
    """Run a cell whose failure is the observation (unwrap raises on ok:false); the status read shows its outcome."""
    try:
        return call("python.kernel", {"session": session, "code": code, "timeout": 30})
    except RuntimeError as exc:
        return {"ok": False, "error": str(exc)}


# ---------------------------------------------------------------- verifier receipts as proof_verifier writes them

def _desktop_area_receipt(root: Path, *, at=None, source_stable=True) -> dict:
    """Run the real proofs-b-desktop self-check in the workspace's own proof scratch and keep its area row exactly as
    proof_verifier.run_verification does (areas/<area>.json = {**row, at, sourceStable, chapters})."""
    import uuid
    from datetime import datetime, timezone
    from .durability import atomic_write_json
    from .proofs_b_desktop import self_check as desktop_check
    area_root = root / ".agent_control/proofs/scratch" / uuid.uuid4().hex / "proofs-b-desktop"
    row = {"area": "proofs-b-desktop", **desktop_check(area_root)}
    kept = {**row, "at": at or datetime.now(timezone.utc).isoformat(), "sourceStable": source_stable, "chapters": None}
    atomic_write_json(root / ".agent_control/proofs/areas/proofs-b-desktop.json", kept)
    return row


def _verification_report(root: Path, areas: list, *, contracts_ok: bool, source_stable=True) -> dict:
    """latest.json with proof_verifier.run_verification's own report keys (a partial area run, so never complete)."""
    from datetime import datetime, timezone
    from .durability import atomic_write_json
    report = {"schema": "neyvia.proofs.v1", "at": datetime.now(timezone.utc).isoformat(), "ok": False, "contractsOk": contracts_ok,
              "complete": False, "scratchRoot": str(root / ".agent_control/proofs/scratch"), "areas": areas, "manualSelfChecks": [],
              "coverage": {"coveragePercent": 0}, "failures": 0 if contracts_ok else 1, "blocked": 0, "skipped": 0, "skippedContracts": [],
              "durationMs": 1, "sourceBindings": {}, "sourceStable": source_stable, "sourceDigestAlgorithm": "utf8-LF-sha256"}
    atomic_write_json(root / ".agent_control/proofs/latest.json", report)
    return report


# ---------------------------------------------------------------- B17: status tools never say ok when nothing ran

def check_status_not_ok(base: Path) -> dict:
    import time as clock
    from .neyvia_workspace_tools import workspace_for
    from .proof_readiness import _birth, _write as write_readiness
    identity = "manual-checks.native-runtime.status-not-ok-when-nothing-ran"
    root = _root(base, "status")
    registry, call = _registry(root)
    service = workspace_for(root)
    observed = {}
    # 1. The native self-check: an empty selection ran nothing and is not ok; a selection that ran a case is.
    with _GateContracts([identity]):
        empty = registry.call("neyvia.native.runtime.self-check", {})
    with _GateContracts(["native.events.append"]):
        one = call("neyvia.native.runtime.self-check", {})
    _require(empty["ok"] is False and empty["result"]["ok"] is False and empty["result"]["cases"] == [] and empty["result"].get("reason")
             and one["ok"] is True and one["contracts"], identity, f"native self-check: empty {str(empty.get('result'))[:200]}")
    observed["nativeEmpty"] = empty["result"]["reason"]
    # 2. The edge campaign status before any campaign ran.
    edges = registry.call("neyvia.verify.edges.status", {})
    _require(edges["ok"] is False and edges["result"] == {**edges["result"], "ok": False, "available": False, "status": "never-run"}, identity,
             f"edges status never ran: {str(edges.get('result'))[:200]}")
    # 3. neyvia.verify.status: never ran, then the newest real receipt decides ok.
    never = service.call("verify.status", {})
    _require(never["ok"] is False and never["available"] is False and never["ran"] == 0, identity, "verify.status never ran")
    row = _desktop_area_receipt(root)
    _verification_report(root, [row], contracts_ok=True)
    passed = service.call("verify.status", {})
    _require(passed["ok"] is True and passed["receipt"] == "areas" and passed["ran"] == len(row["contracts"]) == 20 and "reason" not in passed,
             identity, f"a passing area run is ok: {str(passed)[:300]}")
    _verification_report(root, [], contracts_ok=True)
    nothing = service.call("verify.status", {})
    _verification_report(root, [row], contracts_ok=False, source_stable=False)
    unstable = service.call("verify.status", {})
    _require(nothing["ok"] is False and nothing["ran"] == 0 and "No contract ran" in nothing["reason"]
             and unstable["ok"] is False and unstable["contractsOk"] is False, identity, "an empty or failed area run is not ok")
    # The self-check's receipt, when newer, answers instead (proof_readiness writes it).
    later = clock.time() + 5
    write_readiness(root, {"state": "running", "startedAt": later, "pid": os.getpid(), "birth": _birth(os.getpid())})
    running = service.call("verify.status", {})
    write_readiness(root, {"state": "passed", "contractsOk": True, "complete": True, "ran": 0, "failures": [], "failureCount": 0, "startedAt": later, "finishedAt": later})
    selected_none = service.call("verify.status", {})
    write_readiness(root, {"state": "passed", "contractsOk": True, "complete": True, "ran": 20, "failures": [], "failureCount": 0, "startedAt": later, "finishedAt": later})
    impact_passed = service.call("verify.status", {})
    write_readiness(root, {"state": "passed", "contractsOk": True, "complete": True, "ran": 20, "failures": [], "failureCount": 0, "startedAt": 1.0, "finishedAt": 2.0})
    older = service.call("verify.status", {})
    _require(running["ok"] is False and running["receipt"] == "self-check" and "still running" in running["reason"]
             and selected_none["ok"] is False and selected_none["ran"] == 0
             and impact_passed["ok"] is True and impact_passed["ran"] == 20
             and older["receipt"] == "areas" and older["ok"] is False, identity,
             "the newest receipt answers: a running or empty self-check is not ok, a passing one is, an older one is ignored")
    # Through the registry a not-ok status is a failed tool call, so a manual check reading it can never pass on it.
    wrapped = registry.call("neyvia.verify.status", {})
    _require(wrapped["ok"] is False and wrapped["result"]["ok"] is False, identity, "the registry reports the not-ok status as failed")
    return {"native": observed["nativeEmpty"], "edges": edges["result"]["status"], "verifyStatus": {
        "never": never["reason"], "passedRan": passed["ran"], "nothing": nothing["reason"], "unstable": unstable["reason"],
        "running": running["reason"], "impactNone": selected_none["reason"], "impactPassedRan": impact_passed["ran"]}}


# ---------------------------------------------------------------- B11: proofs-b-desktop reads its own receipt and evidence

def check_proofs_b_desktop(base: Path) -> dict:
    from .manual_check_proof import evaluate, require
    from .neyvia_manuals import run as run_manual
    from .neyvia_workspace_tools import workspace_for
    identity = "manual-checks.proofs-b-desktop.receipt-and-evidence"
    root = _root(base, "desktop")
    registry, call = _registry(root)
    never = call("neyvia.verify.area", {"area": "proofs-b-desktop"})
    row = _desktop_area_receipt(root)
    receipt = call("neyvia.verify.area", {"area": "proofs-b-desktop"})
    _returns("proofs-b-desktop", "proofs-b-desktop", "area-receipt", receipt, identity)
    results = {"receipt": receipt}
    docs_args = evaluate("proofs-b-desktop", "proofs-b-desktop", "docs-evidence-kept", {}, results=results, root=root)["args"]
    dash_args = evaluate("proofs-b-desktop", "proofs-b-desktop", "dashboard-kept", {}, results=results, root=root)["args"]
    docs = call("workspace.read", docs_args)
    dashboard = call("workspace.read", dash_args)
    export_manifest = call("workspace.read", {**dash_args, "path": receipt["area"]["checks"][9]["path"]})  # the neighbouring row's file
    cut = call("workspace.read", {**docs_args, "maxChars": 200})  # a truncated read of the right file
    missing_one = deepcopy(receipt)
    missing_one["area"]["contracts"].remove("desktop.gateway.reconcile")
    no_refusal = deepcopy(receipt)
    no_refusal["area"]["rejections"] = [r for r in no_refusal["area"]["rejections"] if r.get("contract") != "desktop.bridge.allowlist"]
    moved = deepcopy(receipt)
    moved["area"]["checks"][10]["path"] = moved["area"]["checks"][10]["path"].replace("dashboard.html", "dashboard.txt")
    failed_case = deepcopy(receipt)
    failed_case["area"]["checks"][4]["ok"] = False
    no_docs_error = deepcopy(docs)
    no_docs_error["content"] = no_docs_error["content"].replace('"status": "error"', '"status": "ok"')
    one_bundle = deepcopy(dashboard)
    one_bundle["content"] = one_bundle["content"].replace("scratch-other", "")
    proven = [
        require("proofs-b-desktop", "proofs-b-desktop", "contracts-observed", receipt, results=results, root=root, tool="neyvia.verify.area",
                args={"area": "proofs-b-desktop"}, misses=[never, missing_one, no_refusal, moved, failed_case, {**receipt, "area": {**receipt["area"], "ok": False}}]),
        require("proofs-b-desktop", "proofs-b-desktop", "docs-evidence-kept", docs, results=results, root=root, tool="workspace.read", args=docs_args,
                misses=[dashboard, cut, no_docs_error, {"ok": True}]),
        require("proofs-b-desktop", "proofs-b-desktop", "dashboard-kept", dashboard, results=results, root=root, tool="workspace.read", args=dash_args,
                misses=[export_manifest, docs, one_bundle, {"ok": True}]),
    ]
    # The whole read procedure through the real manual runner, on this real receipt.
    done = run_manual(workspace_for(root), {"id": "proofs-b-desktop", "chapter": "proofs-b-desktop", "procedure": "read-desktop-receipt", "inputs": {}},
                      registry, lambda tool, arguments, action_id="": registry.call(tool, arguments))
    _require(done["status"] == "completed" and all(row["passed"] for row in done["checks"]) and len(done["checks"]) == 3, identity,
             f"the read procedure completes on the real receipt: {str(done.get('error'))[:200]}")
    return {"checks": proven, "contracts": len(row["contracts"]), "procedure": done["status"]}


# ---------------------------------------------------------------- outputs: published bytes and the opened preview

def check_outputs(base: Path) -> dict:
    """Files scopes refuse the live Neyvia tree, so this owned state lives under the P22 run root (as the other
    output journeys do) and is reached through the same workspace service the neyvia.artifact.* tools call."""
    import uuid
    from .manual_check_proof import require
    from .neyvia_workspace_tools import workspace_for
    identity = "manual-checks.outputs.published-and-opened"
    root = (P22_ROOT / ("outputs-" + uuid.uuid4().hex)).resolve()
    root.relative_to(P22_ROOT)
    root.mkdir(parents=True)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    service = workspace_for(root)

    def call(tool, arguments):
        return service.call(tool.removeprefix("neyvia."), arguments)
    (root / "reports").mkdir()
    report, second = root / "reports/weekly.txt", root / "reports/other.txt"
    report.write_text("Weekly report: three outputs published.\n", encoding="utf-8")
    second.write_text("Another output.\n", encoding="utf-8")
    inputs = {"path": "reports/weekly.txt", "kind": "report", "requestId": "manual-checks-runtime-1"}
    published = call("neyvia.artifact.publish", inputs)
    observed = call("neyvia.artifact.get", {"id": published["artifact"]["id"]})
    report.write_text("Weekly report: rewritten after publishing.\n", encoding="utf-8")
    changed = call("neyvia.artifact.get", {"id": published["artifact"]["id"]})
    _require(changed["availability"] == "changed", identity, "rewritten bytes read as changed")
    report.write_text("Weekly report: three outputs published.\n", encoding="utf-8")
    as_file = call("neyvia.artifact.publish", {"path": "reports/weekly.txt", "kind": "file"})
    proven = [require("outputs", "overview", "published-bytes", observed, inputs=inputs, results={"published": published}, root=root,
                      tool="neyvia.artifact.get", args={"id": published["artifact"]["id"]},
                      misses=[changed, call("neyvia.artifact.get", {"id": as_file["artifact"]["id"]}), {"ok": True, "artifact": published["artifact"]},
                              {**observed, "currentSha256": changed["currentSha256"]}])]
    opened = call("neyvia.artifact.open", {"id": published["artifact"]["id"]})
    _returns("outputs", "overview", "artifact.open", opened, identity)
    state = call("neyvia.state", {})
    results = {"published": published, "opened": opened}
    other = call("neyvia.artifact.publish", {"path": "reports/other.txt", "kind": "report"})
    call("neyvia.artifact.open", {"id": other["artifact"]["id"]})
    other_state = call("neyvia.state", {})
    from .cl.renderer_effects import show
    show(service, {"kind": "outputs", "target": published["artifact"]["path"]})  # the Outputs panel, not this preview
    outputs_pane = call("neyvia.state", {})
    proven.append(require("outputs", "overview", "preview-requested", state, inputs=inputs, results=results, root=root,
                          tool="neyvia.state", args={}, misses=[other_state, outputs_pane, {**state, "pane": None}]))
    shutil.rmtree(root, ignore_errors=True)  # each run makes one with a new name, in the person's own runs folder
    return {"checks": proven, "paneId": opened["paneId"]}


# ---------------------------------------------------------------- runtime-provider: the hidden child and its replay

def check_runtime_provider(base: Path) -> dict:
    from .manual_check_proof import require
    identity = "manual-checks.runtime-provider.child-and-replay"
    root = _root(base, "runtime-provider")
    # The procedure's exercise step runs exactly this command through terminal.exec in the owned cwd.
    command = "import runpy; runpy.run_path(r'" + str(REPO / "scripts/c8e_bug_checks.py") + "')['run']('runtime-provider', '.')"
    environment = {**os.environ, "NEYVIA_C8_SOURCE": str(REPO), "NEYVIA_C8_PORTS": "48889", "PYTHONPATH": str(REPO / "src")}
    environment.pop("NEYVIA_GATE_CONTRACTS", None)
    environment.pop("NEYVIA_RESOURCE_DIR", None)  # the journey keeps its own list of running work in its own folder
    done = subprocess.run([sys.executable, "-c", command], cwd=root, env=environment, capture_output=True, text=True, timeout=180,
                          creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    _require(done.returncode == 0, identity, f"the hidden child journey ran: {done.stderr[-400:]}")
    _, call = _registry(root)
    effect = "c8e-effects/runtime-provider/effect.json"
    results = {"executed": {"exitCode": 0, "stdout": done.stdout}}
    for name in ("fresh0", "fresh1", "fresh2"):
        results[name] = call("workspace.read", {"path": effect})
        _returns("runtime-provider", "local-content-cache", "read-effect", results[name], identity)
    child = call("workspace.read", {"path": "runtime-child.txt"})
    replay = call("neyvia.efficiency.extract", {"field": "/replay", "path": effect, "useScript": True})
    missing = call("neyvia.efficiency.extract", {"field": "/missingReplay", "path": effect, "useScript": True})
    status = call("neyvia.efficiency.extract", {"field": "/replay/latestStatus", "path": effect, "useScript": True})  # the old single field
    inputs = {"command": command, "expectedMarker": f"C8e runtime-provider at {root}\n"}
    other_bytes = {**replay, "answer": {**replay["answer"], "sourceSha256": "0" * 64}}
    effect_path = root / effect
    original = effect_path.read_bytes()
    unfinished = json.loads(original)
    unfinished["replay"]["latestStatus"] = "running"
    unfinished["missingReplay"]["latestStatus"] = "completed"
    effect_path.write_text(json.dumps(unfinished, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        changed_replay = call("neyvia.efficiency.extract", {"field": "/replay", "path": effect, "useScript": True})
        changed_missing = call("neyvia.efficiency.extract", {"field": "/missingReplay", "path": effect, "useScript": True})
    finally:
        effect_path.write_bytes(original)
    edited = root / "runtime-child.txt"
    child_bytes = edited.read_bytes()
    edited.write_text("C8e invented child output", encoding="utf-8")
    try:
        wrong_child = call("workspace.read", {"path": "runtime-child.txt"})
    finally:
        edited.write_bytes(child_bytes)
    # The changed effect was read by no procedure step: rebind its sha so only the replayed state can fail it.
    rebound = lambda value, save: {**value, "answer": {**value["answer"], "sourceSha256": results[save]["sha256"]}}  # noqa: E731
    proven = [
        require("runtime-provider", "local-content-cache", "child-output", child, inputs=inputs, results=results, root=root,
                tool="workspace.read", args={"path": "runtime-child.txt"}, misses=[wrong_child, {**child, "truncated": True}]),
        require("runtime-provider", "local-content-cache", "actual-replay-completed", replay, inputs=inputs, results=results, root=root,
                tool="neyvia.efficiency.extract", misses=[rebound(missing, "fresh1"), rebound(changed_replay, "fresh1"), other_bytes, rebound(status, "fresh1")]),
        require("runtime-provider", "local-content-cache", "missing-receipt-not-invented", missing, inputs=inputs, results=results, root=root,
                tool="neyvia.efficiency.extract", misses=[rebound(replay, "fresh2"), rebound(changed_missing, "fresh2"),
                                                          {**missing, "answer": {**missing["answer"], "sourceSha256": "0" * 64}}]),
    ]
    return {"checks": proven, "effectSha256": results["fresh1"]["sha256"]}


# ---------------------------------------------------------------- edge-contracts: the status reads this campaign's receipt

def check_edge_contracts(base: Path) -> dict:
    from .manual_check_proof import require
    from .neyvia_workspace_tools import workspace_for
    identity = "manual-checks.edge-contracts.status-reads-campaign"
    root = _root(base, "edge-contracts")
    service = workspace_for(root)
    never = service.call("verify.edges.status", {})
    _require(never.get("available") is False, identity, "a fresh workspace has never run a campaign")
    inputs = {"port": 48731}
    campaign = service.call("verify.edges", {"port": 48731, "schemaOnly": True, "semanticFixtures": False})
    _require(campaign.get("available") is True and campaign.get("receipt"), identity, f"the schema campaign wrote its receipt: {str(campaign)[:300]}")
    _returns("edge-contracts", "campaign", "run", campaign, identity)
    status = service.call("verify.edges.status", {})
    results = {"campaign": campaign, "fresh": status}
    elsewhere = {**status, "receipt": str(Path(campaign["receipt"]).with_name("another.json"))}
    proven = [
        require("edge-contracts", "campaign", "passed", status, inputs=inputs, results=results, root=root, tool="neyvia.verify.edges.status",
                misses=[never, {**status, "receiptIntact": False}, {**status, "ok": False}, elsewhere, {**status, "explicitPort": 48732}]),
        require("edge-contracts", "campaign", "fresh", status, inputs=inputs, results=results, root=root, tool="neyvia.verify.edges.status",
                misses=[never, {**status, "sourceCurrent": False}, {**status, "receiptIntact": False}, elsewhere]),
    ]
    return {"checks": proven, "receipt": campaign["receipt"], "counts": status.get("counts")}


def _short_scratch_base(scratch):
    """The proofs root instead of the verifier's deep area root. The native-applications check initializes a Git
    repository and then `git add`s a note; its .git/objects/... files add ~56 more characters, so the repository
    path itself must stay well under Windows Git's limit. Nesting under .../.agent_control/proofs directly (with
    short directory names) instead of under scratch/<uuid>/<area> keeps the whole path short."""
    path = Path(scratch).resolve()
    for ancestor in (path, *path.parents):
        if ancestor.name == "proofs" and ancestor.parent.name == ".agent_control":
            return ancestor
    return path


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    parent = _short_scratch_base(scratch) if scratch else REPO / ".agent_control/proofs"
    parent.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="m-", dir=parent)).resolve()
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    cases = []
    try:
        for contract, case in (("manual-checks.native-runtime.self-check-receipt", check_native_runtime),
                               ("manual-checks.native-applications.revisions-and-save", check_native_applications),
                               ("manual-checks.tools-depth.cached-and-owned-body", check_tools_depth),
                               ("manual-checks.tools-depth.python-kernel-session", check_python_kernel),
                               ("manual-checks.native-runtime.status-not-ok-when-nothing-ran", check_status_not_ok),
                               ("manual-checks.proofs-b-desktop.receipt-and-evidence", check_proofs_b_desktop),
                               ("manual-checks.outputs.published-and-opened", check_outputs),
                               ("manual-checks.runtime-provider.child-and-replay", check_runtime_provider),
                               ("manual-checks.edge-contracts.status-reads-campaign", check_edge_contracts)):
            if wants(contract):
                checked(cases, contract.removeprefix("manual-checks."), contract, case, base)
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]})}
