"""Attention contracts: production transitions and local encrypted push, never external services."""
from __future__ import annotations

import base64
import json
import os
import runpy
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlparse
from urllib.request import Request, urlopen

CONTRACTS = ("attention.transitions.once", "attention.failure-and-input", "attention.feed.durable",
             "attention.wait.signalled", "attention.agent.surfaces", "attention.delivery.local-push", "attention.http.settings")
REPO = Path(__file__).resolve().parents[2]


def require(value, message):
    if not value:
        raise ValueError("Attention contract: " + message)


def settle(owner):
    deadline = time.monotonic() + 60  # no claim here has a time limit; the first push of a process loads its libraries from a busy disk
    while time.monotonic() < deadline:
        with owner.connect() as db:
            pending = db.execute("SELECT 1 FROM deliveries WHERE status IN ('pending','sending') LIMIT 1").fetchone()
        if not pending:
            return
        owner.kick()
        time.sleep(.02)
    raise ValueError("Attention deliveries did not settle")


def run_state(service, event):
    """The production path: the broker hands every run state to run_event."""
    from .neyvia_notify import run_event
    run_event(service.bus.root, event)


def transitions(service):
    from .proofs_workflows import _night_shift
    from . import neyvia_missions as missions
    from . import neyvia_workflows as wf
    from .neyvia_notify import notifier
    owner = notifier(service.bus.root)
    service.bus.put("settings", {**service.bus.get("settings", {}), "notifications": {"webPush": False, "ntfyTopic": ""}})
    with _night_shift(service) as night:
        output = service.bus.root / "result.txt"
        output.write_text("The scratch result is ready.", encoding="utf-8")
        night.create({"id": "finish", "title": "Prepare the report", "owner": "Paul", "folder": str(service.bus.root), "prompt": "Prepare the report"})
        night.tick("finish", {"type": "file", "path": str(output)})
        night.emit("finish")
        night.tick("finish", {"type": "file", "path": str(output)})
        events = owner.feed()["events"]
        done = [e for e in events if e["ref"] == "task:finish"]
        require(len(done) == 1 and done[0]["state"] == "done" and done[0]["body"] == "Finished, and its check passed.", "real task completion emits once with readable result")
        with service.bus.connect() as db:
            count = db.execute("SELECT count(*) FROM events WHERE action='attention.raised' AND json_extract(payload,'$.ref')='task:finish'").fetchone()[0]
        require(count == 1, "exactly one UI attention event, including replay")
        missions.create(night, {"id": "mission-proof", "goal": "Prepare launch notes", "folder": str(service.bus.root),
                               "tasks": [{"id": "notes", "prompt": "Prepare notes", "owner": "Paul"}], "acceptanceChecks": ["Notes saved"]})
        with night.connect() as db:
            db.execute("UPDATE missions SET status='running' WHERE id='mission-proof'")
        night.tick("mission-proof:notes", {"type": "file", "path": str(output)})
        require(any(e["ref"] == "mission:mission-proof" and e["state"] == "needs_you" for e in owner.feed()["events"]), "mission review readiness needs the owner, never Done")
        night.create({"id": "input", "title": "Choose the release", "owner": "Paul", "folder": str(service.bus.root), "prompt": "Choose a release"})
        night.block("input", "Please choose the release channel")
    workflow = {"id": "notification-flow", "title": "Read the clock", "steps": [{"id": "clock", "kind": "tool", "tool": "neyvia.time.now", "args": {}, "check": {"op": "truthy", "path": "ok"}}]}
    completed = wf.start(service, workflow=workflow, inputs={}, wait=True)
    require(completed["run"]["status"] == "completed", "real workflow completed")
    failed_workflow = {**workflow, "id": "failure-flow", "title": "Check the report", "steps": [{**workflow["steps"][0], "check": {"op": "eq", "path": "ok", "value": False}, "retry": {"max": 0}}]}
    failed = wf.start(service, workflow=failed_workflow, inputs={}, wait=True)
    require(failed["run"]["status"] == "failed", "real workflow failed its declared check")
    run_state(service, {"type": "run.state", "runId": "approval-run", "sessionId": "chat-proof", "state": "waiting_approval", "pendingRequest": {"requestId": "publish", "title": "Approve publishing the report"}})
    from .claude_code_mods import record_report
    record_report(service.bus, {"session": "notify-claude", "kind": "turn", "state": "working", "turnId": "turn-1"})
    record_report(service.bus, {"session": "notify-claude", "kind": "turn", "state": "idle", "turnId": "turn-1", "answer": "The report is saved."})
    record_report(service.bus, {"session": "notify-claude", "kind": "turn", "state": "idle", "turnId": "turn-1", "answer": "The report is saved."})
    events = owner.feed()["events"]
    require(any(e["kind"] == "workflow" and e["state"] == "failed" and e["level"] == "error" for e in events), "failure has error level")
    # Only a real question or approval asks "needs you"; a blocked task is reported as stopped (31 Oct).
    require(any(e["ref"] == "task:input" and e["state"] == "failed" for e in events), "a blocked task is reported as stopped, not as a choice")
    require(any(e["ref"] == "request:approval-run:publish" and e["state"] == "needs_you" for e in events), "real run listener raises approval")
    require(len([e for e in events if e["ref"] == "run:claude:notify-claude:turn-1"]) == 1, "Claude completion report raises exactly once")
    return {"events": events, "workflowRun": completed["run"]["runId"], "failedWorkflowRun": failed["run"]["runId"]}


def feed_and_wait(service):
    from types import SimpleNamespace
    from . import ui_visibility
    from .neyvia_notify import Attention, notifier
    owner = notifier(service.bus.root)
    service.call("attention.wait", {"ref": "missing", "timeoutSeconds": 0})  # reads the tool's manual once; not what is timed here
    before = owner.feed()["cursor"]
    result = []
    waiting = threading.Event()
    def wait():
        waiting.set()
        result.append(service.call("attention.wait", {"ref": "run:wait-proof", "states": ["done"], "sinceCursor": before, "timeoutSeconds": 5}))
    thread = threading.Thread(target=wait)
    thread.start()
    waiting.wait(1)
    time.sleep(.1)
    started = time.monotonic()
    run_state(service, {"type": "run.state", "runId": "wait-proof", "sessionId": "wait-chat", "state": "completed"})
    thread.join(2)
    latency = time.monotonic() - started
    require(not thread.is_alive() and result and not result[0]["timedOut"] and latency < 2, "workspace wait unblocked within two seconds")
    def never(seconds):
        raise ValueError("Attention contract: an answer waited for a Neyvia window to redraw while none is open")
    with mock.patch.object(ui_visibility, "time", SimpleNamespace(time=time.time, monotonic=time.monotonic, sleep=never)):
        immediate = service.call("attention.wait", {"ref": "run:wait-proof", "sinceCursor": before, "timeoutSeconds": 0})
    require(immediate["event"]["id"] == result[0]["event"]["id"], "saved cursor catches already completed event")
    timeout = service.call("attention.wait", {"ref": "missing", "timeoutSeconds": .05})
    require(timeout["timedOut"] and timeout["event"] is None, "timeout is a clean result")
    with owner.connect() as db:
        db.execute("INSERT INTO feed(payload) VALUES(?)", (json.dumps({"cursor": "1", "title": "1"}),))
    reopened = Attention(service.bus)
    page = reopened.feed(before)
    require(len(page["events"]) == 1 and page["events"][0]["ref"] == "run:wait-proof", "new feed reader catches missed event")
    reopened.read({"ids": [page["events"][0]["id"]]})
    require(reopened.feed(before)["events"][0]["read"], "read marker survives reopened reader")
    require(reopened.raise_event("run", "run:wait-proof", "done", "Replay") is None, "dedup survives reopening")
    whole = reopened.feed()
    held = {"after": whole["version"], "epoch": whole["epoch"]}
    quiet = reopened.feed(**held)
    require(not quiet["full"] and quiet["events"] == [] and quiet["unread"] == whole["unread"], "an up-to-date reader gets no rows")
    reopened.raise_event("job", "job:changes-proof", "done", "Changes check", "Saved.")
    changed = reopened.feed(**held)
    require([e["ref"] for e in changed["events"]] == ["job:changes-proof"] and not changed["full"], "a reader gets only the notice that changed")
    marked = reopened.read({"ids": [changed["events"][0]["id"]], "after": changed["version"], "epoch": changed["epoch"]})
    require([(e["ref"], e["read"]) for e in marked["events"]] == [("job:changes-proof", True)], "marking read sends that row again")
    require(reopened.feed(after=marked["version"], epoch="another-database")["full"], "a reader of another database gets the full list")
    return {"latencyMs": round(latency * 1000, 2), "cursor": page["cursor"], "timeout": timeout, "cutOff": interrupted_delivery(reopened)}


def surfaces(service):
    from .native_tools import NativeToolRegistry
    from . import claude_code_host
    from .neyvia_workflows import DRAFT_TOOLS
    module = runpy.run_path(str(REPO / "plugins/neyvia/mcp/neyvia_mcp.py"))
    names = {"attention.wait", "attention.feed", "mission.list", "nightshift.tasks", "nightshift.task", "nightshift.summary", "nightshift.recap"}
    require(names <= module["PORTED"] and {"neyvia." + name for name in names} <= set(module["POLICY"]["tools"]) and names <= claude_code_host.DIRECT, "plugin manifest, mirror and host expose all coordination reads")
    registry = NativeToolRegistry(service.bus.root)
    for name in names:
        require(registry.describe("neyvia." + name)["mutability_class"] == "read", "native/Codex registry read classification: " + name)
    require({"neyvia.attention.wait", "neyvia.attention.feed"} <= set(DRAFT_TOOLS), "workflow allow-list contains attention tools")
    class Backend:
        def request(self, path, body=None, timeout=90):
            self.timeout = timeout
            return {"ok": True, "result": service.call("attention.wait", {"sinceCursor": "0", "timeoutSeconds": 0})}
    backend = Backend()
    server = module["Server"](backend)
    server.names = {"attention_wait": "neyvia.attention.wait"}
    answer = server.call("attention_wait", {"timeoutSeconds": 1800})
    value = json.loads(answer["content"][0]["text"])
    require(backend.timeout == 1830 and value.get("event"), "MCP timeout survives 30-minute wait and event is retained")
    return {"tools": sorted(names), "mcpTimeout": backend.timeout, "mcpEvent": value["event"]["id"], "codexSurface": "shared NativeToolRegistry; no separate Codex mod allow-list found"}


def opened_push(body, key, auth):
    """What a phone reads from one encrypted web push (RFC 8291, aes128gcm, one record)."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    from cryptography.hazmat.primitives.kdf.hkdf import HKDF
    derive = lambda salt, secret, info, length: HKDF(algorithm=hashes.SHA256(), length=length, salt=salt, info=info).derive(secret)
    salt, sender, sealed = body[:16], body[21:21 + body[20]], body[21 + body[20]:]
    own = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    shared = key.exchange(ec.ECDH(), ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), sender))
    secret = derive(auth, shared, b"WebPush: info\x00" + own + sender, 32)
    opened = AESGCM(derive(salt, secret, b"Content-Encoding: aes128gcm\x00", 16)).decrypt(
        derive(salt, secret, b"Content-Encoding: nonce\x00", 12), sealed, None).rstrip(b"\x00")
    require(opened.endswith(b"\x02"), "an encrypted push ends with the last-record mark")
    return opened[:-1]


def local_delivery_and_http(service):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from . import neyvia_ui_api as api
    from . import delivery_receipt as delivery
    from .neyvia_notify import notifier
    owner = notifier(service.bus.root)
    settle(owner)
    received = []
    key = ec.generate_private_key(ec.SECP256R1())
    auth = os.urandom(16)
    encode = lambda data: base64.urlsafe_b64encode(data).rstrip(b"=").decode()
    backend = SimpleNamespace(root=service.bus.root, username="proof", authenticated_session=lambda h: {"username": h.headers.get("X-Owner", "proof")})
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        def log_message(self, *args):
            pass
        def do_GET(self):
            api.serve(backend, self, urlparse(self.path), "GET")
        def do_POST(self):
            if self.path.startswith("/push") or self.path == "/notify-proof":
                body = self.rfile.read(int(self.headers.get("Content-Length", "0")))
                value = json.loads(opened_push(body, key, auth)) if self.path.startswith("/push") else body.decode()
                received.append({"path": self.path, "payload": value})
                self.send_response(503 if self.path == "/push-fail" else 201)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            api.serve(backend, self, urlparse(self.path), "POST")
    server = None
    from .proof_ports import proof_port
    for port in (proof_port(48481), *range(48480, 48500)):  # the checks' own runner admits only the port it assigned
        try:
            server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
            break
        except OSError:
            continue
    require(server is not None, "a permitted scratch port is available")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    def request(path, body=None, username="proof"):
        data = None if body is None else json.dumps(body).encode()
        with urlopen(Request(base + path, data=data, headers={
                "Content-Type": "application/json", "X-Owner": username, "Sec-Fetch-Site": "same-origin"}), timeout=10) as response:
            return json.load(response)
    # A phone's address is always https. The product's own sender does all its work; only the last hop is plain, to this check's server.
    import http.client
    import urllib.error
    import urllib.request
    from . import web_push
    class PlainLoopback(urllib.request.HTTPSHandler):
        def https_open(self, request):
            require(request.host == f"127.0.0.1:{server.server_port}", "the check's pushes stay on this computer")
            return self.do_open(http.client.HTTPConnection, request)
    plain = SimpleNamespace(error=urllib.error, request=SimpleNamespace(
        Request=Request, build_opener=lambda *handlers: urllib.request.build_opener(PlainLoopback(), *handlers)))
    phone = "https" + base.removeprefix("http")
    # Only startup binding is replaced: requests execute the actual authenticated production HTTP handler.
    with mock.patch.object(api, "bind_backend", lambda backend: None), mock.patch.object(web_push, "urllib", plain), \
            mock.patch.object(delivery, "_web_push_sender", lambda private_key: (web_push.webpush, private_key)), mock.patch.dict(os.environ, {"FLUXIO_WEB_PUSH_PUBLIC_KEY": "", "VAPID_PUBLIC_KEY": "", "FLUXIO_WEB_PUSH_PRIVATE_KEY": "", "VAPID_PRIVATE_KEY": ""}):
        try:
            settings = request("/api/ui/attention/settings")
            require(settings["settings"]["kinds"]["run"]["done"] is False, "chat done off by default")
            request("/api/ui/attention/settings", {"settings": {"webPush": True, "ntfyTopic": "notify-proof", "ntfyServer": base}})
            delivery.generate_web_push_vapid_config(service.bus.root, subject="mailto:notify-proof@localhost")
            subscription = {"endpoint": phone + "/push", "keys": {"auth": encode(auth), "p256dh": encode(key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint))}}
            delivery.record_web_push_subscription(service.bus.root, subscription=subscription)
            cursor = request("/api/ui/attention")["cursor"]
            started = time.monotonic()
            run_state(service, {"type": "run.state", "runId": "push-proof", "state": "failed", "error": "The report could not be saved", "sessionId": "push-chat"})
            transition_ms = (time.monotonic() - started) * 1000
            settle(owner)
            push = next(r for r in received if r["path"] == "/push")
            require(push["payload"]["body"] == "The report could not be saved." and "push-chat" in push["payload"]["url"], "encrypted push reached local endpoint with readable result and route")
            require(any(r["path"] == "/notify-proof" for r in received), "configured ntfy was delivered locally")
            receipts = delivery.load_delivery_receipts(service.bus.root, limit=500)
            require(any(r.channel == "web_push" and r.status == "delivered" and r.mission_id == "run:push-proof" for r in receipts), "real push delivery receipt was written")
            page = request("/api/ui/attention?since=" + cursor)
            require(len(page["events"]) == 1 and page["events"][0]["ref"] == "run:push-proof", "HTTP feed catches missed events after cursor")
            read = request("/api/ui/attention/read", {"all": True})
            require(all(e["read"] for e in read["events"]) and read["unread"] == len(read["pending"]),
                    "HTTP mark-all-read persisted; only open choices still count")
            before_count = len(received)
            run_state(service, {"type": "run.state", "runId": "quiet-chat", "state": "completed"})
            settle(owner)
            require(len(received) == before_count, "done chat stays in feed without off-screen delivery")
            request("/api/ui/attention/settings", {"settings": {"kinds": {"run": {"failed": False}}}})
            run_state(service, {"type": "run.state", "runId": "quiet-failure", "state": "failed"})
            settle(owner)
            require(len(received) == before_count, "per-kind state toggle suppresses push and ntfy")
            request("/api/ui/attention/settings", {"settings": {"kinds": {"run": {"failed": True}}}})
            delivery.record_web_push_subscription(service.bus.root, subscription=subscription, status="unsubscribed")
            delivery.record_web_push_subscription(service.bus.root, subscription={**subscription, "endpoint": phone + "/push-fail"})
            run_state(service, {"type": "run.state", "runId": "delivery-failure", "state": "failed"})
            settle(owner)
            require(any(r.channel == "web_push" and r.status == "error" and r.mission_id == "run:delivery-failure" for r in delivery.load_delivery_receipts(service.bus.root, 500)), "push failure preserves transition and records transport error")
            return {"endpoint": base, "received": received, "transitionMs": round(transition_ms, 2), "receiptsPath": str(delivery.delivery_receipts_path(service.bus.root)), "httpCursor": page["cursor"]}
        finally:
            server.shutdown()
            server.server_close()
            thread.join(2)


TRUTH_CONTRACTS = ("attention.mission.review-before-done", "attention.transitions.retry")


def interrupted_delivery(owner):
    """A notice whose delivery a restart cut off half way goes out once its time is up, without waiting for another notice."""
    from .neyvia_notify import Attention
    settle(owner)
    with owner.connect() as db:
        row = db.execute("SELECT id FROM deliveries ORDER BY CAST(id AS INTEGER) DESC LIMIT 1").fetchone()
        db.execute("UPDATE deliveries SET status='sending',lease=?,outcome=NULL WHERE id=?", (time.time() + 1, row["id"]))
    Attention(owner.bus)  # the service starts again
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        with owner.connect() as db:
            status = db.execute("SELECT status FROM deliveries WHERE id=?", (row["id"],)).fetchone()[0]
        if status != "sending":
            break
        time.sleep(.05)
    require(status != "sending", "a delivery that a restart cut off waited for the next notice")
    return {"after": status}


def transition_truth(service):
    from .proofs_workflows import _night_shift
    from . import neyvia_missions as missions
    from .neyvia_notify import Attention, notifier
    owner = notifier(service.bus.root)
    service.bus.put("settings", {**service.bus.get("settings", {}), "notifications": {"webPush": False, "ntfyTopic": ""}})
    with _night_shift(service) as night:
        root = service.bus.root
        output = root / "retry-output.txt"
        output.write_text("ready", encoding="utf-8")
        night.create({"id": "retry-truth", "owner": "Paul", "folder": str(root), "prompt": "Review output"})
        night.block("retry-truth", "First failure needs review")
        night.emit("retry-truth")
        night.start(["retry-truth"])
        night.block("retry-truth", "Second failure needs review")
        night.emit("retry-truth")
        rows = [e for e in owner.feed()["events"] if e["ref"] == "task:retry-truth"]
        require(len(rows) == 2 and len({e["transitionId"] for e in rows}) == 2,
                "NEGATIVE: new same-state transitions must survive; replay emits only once")
        # Actual task restarts with different run IDs must both deliver the same failure state.
        from .neyvia_notify import task_event
        base = night.get("retry-truth")
        for run_id in ("attempt-one", "attempt-two"):
            failed = {**base, "status": "needs_review", "runId": run_id}
            task_event(night, failed)
            task_event(night, failed)
        rows = [e for e in owner.feed()["events"] if e["ref"] == "task:retry-truth"]
        require(len(rows) == 4, "NEGATIVE: retry same failure cannot be suppressed by the first attempt")
        missions.create(night, {"id": "review-truth", "goal": "Review the launch notes", "folder": str(root),
                               "tasks": [{"id": "notes", "owner": "Paul", "prompt": "Prepare notes"}], "acceptanceChecks": ["Notes look right"]})
        with night.connect() as db:
            db.execute("UPDATE missions SET status='running' WHERE id='review-truth'")
        night.tick("review-truth:notes", {"type": "file", "path": str(output)})
        review = [e for e in owner.feed()["events"] if e["ref"] == "mission:review-truth"]
        require(len(review) == 1 and review[0]["state"] == "needs_you" and review[0]["level"] == "warning"
                and review[0]["phase"] == "evidence_ready_for_review", "NEGATIVE: review readiness cannot say Done or use success level")
        night.emit("review-truth:notes")
        require(len([e for e in owner.feed()["events"] if e["ref"] == "mission:review-truth"]) == 1, "review replay is idempotent")
        # The same mission later has a grounded acceptance condition, evaluated by the real CL verifier.
        with night.connect() as db:
            row = db.execute("SELECT body FROM missions WHERE id='review-truth'").fetchone()
            body = json.loads(row[0])
            body["acceptanceChecks"] = ['neyvia.workspace.read(path:"retry-output.txt") matches {type:"object" properties:{content:{const:"ready"}} required:["content"]}']
            db.execute("UPDATE missions SET body=? WHERE id='review-truth'", (json.dumps(body),))
        night.emit("review-truth:notes")
        night.emit("review-truth:notes")
        rows = [e for e in owner.feed()["events"] if e["ref"] == "mission:review-truth"]
        require([e["state"] for e in rows] == ["needs_you", "done"] and rows[-1]["phase"] == "accepted", "review then accepted are distinct, replay-idempotent transitions")
        settle(owner)
        # Upgrade a real legacy first-state marker and a legacy review-as-done feed row.
        with owner.connect() as db:
            db.execute("INSERT OR IGNORE INTO seen VALUES('task:legacy-retry','needs_you')")
            legacy={"kind":"mission","ref":"mission:legacy-review","state":"done","level":"success","title":"Legacy review","body":"All task evidence is ready for review.","at":"2026-10-19T01:00:00Z","href":"/control"}
            cursor=db.execute("INSERT INTO feed(payload) VALUES(?)",(json.dumps(legacy),)).lastrowid
        reopened = Attention(owner.bus)
        try:
            task_event(night,{"id":"legacy-retry","title":"Legacy retry","status":"needs_review","runId":"new-attempt","updatedAt":"2026-10-19T02:00:00Z"})
            require(any(e["ref"]=="task:legacy-retry" for e in reopened.feed()["events"]), "NEGATIVE: legacy first-state marker cannot suppress a new attempt")
            migrated=next(e for e in reopened.feed()["events"] if e["ref"]=="mission:legacy-review")
            require(migrated["state"]=="needs_you" and migrated["level"]=="warning", "legacy review-as-done is repaired when the store reopens")
            night.emit("review-truth:notes")
            require(len([e for e in reopened.feed()["events"] if e["ref"] == "mission:review-truth"]) == 2, "transition keys survive reopen")
        finally:
            settle(reopened)
        return {"negativeCasesCaught": ["review-ready-as-done", "same-state-retry-lost", "replay-duplicate", "accepted-suppressed-after-review", "legacy-first-state-suppression", "legacy-review-as-done"], "missionEvents": rows, "retryEvents": [e for e in owner.feed()["events"] if e["ref"] == "task:retry-truth"]}


def self_check(scratch=None):
    import tempfile
    from .contract_gate import wants
    from .neyvia_workspace_tools import workspace_for
    from .neyvia_notify import notifier
    root = (Path(scratch or tempfile.mkdtemp(prefix="proofs-notify-")) / "notify-a").resolve()
    root.mkdir(parents=True, exist_ok=True)
    cases = []
    with mock.patch.dict(os.environ, {"NEYVIA_UI_STATE_ROOT": str(root)}):
        service = workspace_for(root)
        try:
            for ids, run in [(CONTRACTS[:2], lambda: transitions(service)),
                             (CONTRACTS[2:4], lambda: feed_and_wait(service)),
                             ((CONTRACTS[4],), lambda: surfaces(service)),
                             (CONTRACTS[5:], lambda: local_delivery_and_http(service)),
                             (TRUTH_CONTRACTS, lambda: transition_truth(service))]:
                if not any(wants(identity) for identity in ids):
                    continue
                started = time.monotonic()
                row = {"id": ids[0], "contracts": list(ids), "ok": False}
                cases.append(row)
                try:
                    row.update(ok=True, observed=run())
                except Exception as exc:
                    row.update(ok=False, error=str(exc))
                    raise
                finally:
                    row["durationMs"] = round((time.monotonic() - started) * 1000)
                    (root / "notify-a-progress.json").write_text(json.dumps({"cases": cases}, indent=2), encoding="utf-8")
            settle(notifier(root))
        finally:
            service.close()
    result = {"ok": True, "cases": cases, "contracts": sorted({identity for row in cases for identity in row["contracts"]}), "scratchRoot": str(root)}
    path = root / "notify-a-receipt.json"
    path.write_text(json.dumps(result, indent=2), encoding="utf-8")
    return result
