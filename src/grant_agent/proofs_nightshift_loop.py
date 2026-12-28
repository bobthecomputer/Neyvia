"""Night Shift overnight loop contracts (plan 33 T4): capacity resume, contracts as completion evidence, repair tasks,
the morning recap, LAYA's hold visible on the board, and the self-improvement loop from observe to roll back.

Checked on a scratch state root with a real NightShift, its broker, plan limits, thread launches and LAYA stubbed
(the same seams proofs_suggest uses). The contracts-evidence case runs the real proof worker of this repository
(area suggest, its two card contracts, ~5 s); the loop cases run a scratch checkout's own stub runner so a contract
can be made to fail on purpose.
"""
from __future__ import annotations

from .runs_root import runs_root
import json
import os
import re
import shutil
import subprocess
import tempfile
import types
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

CONTRACTS = ("nightshift.loop.capacity-resume", "nightshift.loop.contracts-evidence", "nightshift.loop.repair-task",
             "nightshift.loop.recap", "nightshift.loop.hold-visible", "nightshift.reads.shared",
             "rsi.loop.observe-propose", "rsi.loop.isolated-build-promote-watch", "rsi.loop.laya-decides-and-learns",
             "nightshift.loop.recap-nights", "rsi.tool.created-from-gap", "rsi.store.private-listing-owner-publish", "rsi.loop.history-card",
             "nightshift.loop.capacity-budget", "nightshift.loop.review-laya-verdict", "nightshift.loop.recap-memory", "nightshift.loop.recap-seen",
             "nightshift.loop.disk-floor")
REPO = Path(__file__).resolve().parents[2]
SUGGEST_CARD_CONTRACTS = ["suggest.card.laya-verdict", "suggest.card.harness-shapes"]

STUB_RUNNER = r'''"""Scratch checkout's proof runner: reports every selected contract ok unless FAIL-CONTRACTS names it."""
import json, os, sys
from pathlib import Path
repo = Path(__file__).resolve().parents[1]
selected = json.loads(os.environ.get("NEYVIA_GATE_CONTRACTS") or "[]")
failing = set((repo / "FAIL-CONTRACTS").read_text().split()) if (repo / "FAIL-CONTRACTS").is_file() else set()
area = sys.argv[sys.argv.index("--area-worker") + 1]
marker = (repo / "notes.txt").read_text() if (repo / "notes.txt").is_file() else ""
cases = [{"id": "stub." + c, "contracts": [c], "ok": c not in failing and ("FIXED" in marker or not c.endswith(".needs-fix")),
          "observed": {"marker": marker.strip()[:40]}} for c in selected]
print(json.dumps({"area": area, "ok": all(case["ok"] for case in cases), "cases": cases, "contracts": selected}))
'''


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def _refused(identity, message, fn, *args, **kwargs):
    try:
        fn(*args, **kwargs)
    except ValueError:
        return
    raise ValueError(f"Contract {identity}: {message}")


class _Run:
    """The broker as Night Shift sees it: runs it started or continued, with the state the case sets."""

    def __init__(self, root):
        self.root, self.runs, self.calls, self.items = root, {}, [], {}
        self.forget = set()

    def add_event_listener(self, listener):
        pass

    def remove_event_listener(self, listener):
        pass

    def _start(self, kind, run_id, session, **extra):
        run = {"runId": run_id, "sessionId": session, "state": "running", "startedAt": "2026-10-15T01:00:00Z",
               "updatedAt": "2026-10-15T01:00:00Z", "error": None, "usage": {"totalTokens": 1200, "reportedByTransport": True,
               "inputTokens": 1000, "outputTokens": 200, "cachedInputTokens": 100}, **extra}
        self.runs[run_id] = run
        self.calls.append({"kind": kind, "runId": run_id, "sessionId": session, **extra})
        return run

    def new(self, app, cwd, message, request_id, options=None, sender=None, creation=None):
        return self._start("new", request_id, "sess-" + request_id[-6:], app=app, cwd=cwd, message=message, options=options,
                           creation=creation)

    def send(self, session_id, message, request_id, options=None, sender=None):
        if session_id in self.forget:
            from .connected_sessions.registry import ConnectedError
            raise ConnectedError("session_not_found", "That session was not found on this PC.", 404)
        return self._start("send", request_id, session_id, message=message, options=options)

    def get_run(self, run_id):
        if run_id not in self.runs:
            from .connected_sessions.registry import ConnectedError
            raise ConnectedError("run_not_found", "no run", 404)
        return dict(self.runs[run_id])

    def read(self, session_id, limit=200):
        return {"items": self.items.get(session_id, [])}

    def finish(self, run_id, state, error=None):
        self.runs[run_id].update(state=state, error=error, updatedAt="2026-10-15T01:30:00Z")
        return dict(self.runs[run_id])


class _Limits:
    def __init__(self):
        self.listeners = []

    def snapshot(self):
        return {"limits": [], "providers": []}


class _Laya:
    def __init__(self, default="keep"):
        self.default, self.answers, self.calls, self.learned = default, [], 0, []

    def system1(self, prompt, schema, *, scope, preconditions, timeout_s=2):
        self.calls += 1
        answer = self.answers.pop(0) if self.answers else self.default
        if answer == "unavailable":
            return {"available": False, "reason": "proof: LAYA is off"}
        if answer == "unsure":
            return {"available": True, "answer": "keep", "confidence": .5, "escalate": True}
        return {"available": True, "answer": answer, "confidence": .99, "escalate": False}

    def query(self, domain, input, **kwargs):
        return {"answer": None, "confidence": 0, "escalate": True, "reason": "no-episodes", "source": "laya-instant"}

    def learn(self, domain, input, label, source, **kwargs):
        self.learned.append({"domain": domain, "label": label, "source": source, "input": input})
        return {"learned": True, "domain": domain}


@contextmanager
def _service(root, laya=None):
    from . import laya_instant, laya_service
    from . import nightshift as n
    from . import neyvia_workspace_tools as w
    launched, broker, limits = [], _Run(root), _Limits()
    laya = laya or _Laya()
    for key in ("NEYVIA_RSI_REPO", "NEYVIA_RSI_WORKTREES"):  # the scratch root is the loop's whole world here
        os.environ.pop(key, None)
    with mock.patch.object(w.WorkspaceTools, "broker", lambda self: broker), \
            mock.patch("grant_agent.connected_sessions.live_limits.service_for", lambda _root: limits), \
            mock.patch.object(n.NightShift, "spawn", lambda self, target, args=(), name="nightshift": launched.append((name, target, args))), \
            mock.patch.object(laya_service, "system1", laya.system1), \
            mock.patch.object(laya_instant, "store", lambda _root: laya), \
            mock.patch("grant_agent.neyvia_suggest._instant_ready", lambda limit=0: True):
        service = n.NightShift(root, types.SimpleNamespace(root=root, username="Paul"))
        service.bus.put("nightshift.resources", {"holdAtPlanPercent": None, "minFreeGb": None})  # no plan-limit hold on a scratch root
        try:
            yield service, broker, launched, laya
        finally:
            from . import neyvia_suggest as s
            s.settle(15)
            service.close()
            w.workspace_for(root).close()


def _run_launches(service, launched):
    """Run the launches the dispatcher asked for (the proof's threads run inline)."""
    ran = []
    while launched:
        name, target, args = launched.pop(0)
        if name.startswith("nightshift-") and target == service.launch:
            target(*args)
            ran.append(args[0]["id"])
    return ran


def _git(cwd, *args):
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["git", "-c", "user.email=proof@neyvia.local", "-c", "user.name=Proof", *args], cwd=str(cwd), capture_output=True,
                          text=True, encoding="utf-8", timeout=120, **hidden_windows_subprocess_kwargs())
    if done.returncode:
        raise ValueError("git " + " ".join(args) + " failed: " + done.stderr[-300:])
    return done.stdout


def _scratch_checkout(root):
    """A tiny git checkout that looks like a Neyvia checkout to nightshift_contracts (its own stub runner)."""
    (root / "scripts").mkdir(parents=True, exist_ok=True)
    (root / "src" / "grant_agent").mkdir(parents=True, exist_ok=True)
    (root / "config" / "proofs").mkdir(parents=True, exist_ok=True)
    (root / "scripts" / "verify_proofs.py").write_text(STUB_RUNNER, encoding="utf-8")
    (root / "src" / "grant_agent" / "__init__.py").write_text("", encoding="utf-8")
    (root / "notes.txt").write_text("baseline\n", encoding="utf-8")
    (root / ".gitignore").write_text(".agent_control/\nnode_modules/\n", encoding="utf-8")
    _git(root, "init", "-q")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "scratch checkout")


# ---------------------------------------------------------------- Night Shift cases

def _capacity(base):
    from . import nightshift_resume as r
    identity = "nightshift.loop.capacity-resume"
    root = base / "capacity"
    project = root / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    with _service(root) as (service, broker, launched, _laya):
        task = service.create({"id": "cap-1", "prompt": "Do the thing.", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
        service.start(["cap-1"])
        _require(_run_launches(service, launched) == ["cap-1"], identity, "an armed task launches")
        run_id = service.get("cap-1")["runId"]
        _require(broker.calls[-1]["kind"] == "new", identity, "a first attempt starts a new session")
        service.finish_run(broker.finish(run_id, "failed", "The selected model is at capacity. Please try again later."))
        after = service.get("cap-1")
        _require(after["status"] == "waiting" and after["armed"] and after["resume"]["sessionId"] == broker.runs[run_id]["sessionId"]
                 and after["resume"]["attempts"] == 1 and after["reason"].startswith("Waiting for model capacity"), identity,
                 "a capacity failure leaves the task waiting, armed, with its session to continue and a visible reason")
        with service.connect() as db:
            _require(db.execute("SELECT COUNT(*) FROM locks").fetchone()[0] == 0, identity, "the folder lock is released while it waits")
        _require(r.blocked_until(after) is not None and "capacity:cap-1" in service.resources.timers, identity, "a timer wakes the dispatcher when the retry is due")
        service.dispatch()
        _require(not [row for row in launched if row[1] == service.launch], identity, "the dispatcher must not relaunch before the retry is due")
        # due now: the same session continues with the continue message, as a new ledger attempt
        with service.connect() as db:
            body = json.loads(db.execute("SELECT body FROM tasks WHERE id='cap-1'").fetchone()[0])
            body["resume"]["due"] = "2020-01-01T00:00:00Z"
            db.execute("UPDATE tasks SET body=? WHERE id='cap-1'", (json.dumps(body),))
        service.dispatch()
        _require(_run_launches(service, launched) == ["cap-1"], identity, "the due task relaunches")
        last = broker.calls[-1]
        _require(last["kind"] == "send" and last["sessionId"] == broker.runs[run_id]["sessionId"] and r.CONTINUE_MESSAGE in last["message"],
                 identity, "the retry continues the same session with the continue message instead of restarting the task")
        with service.connect() as db:
            _require(db.execute("SELECT COUNT(*) FROM attempts WHERE task='cap-1'").fetchone()[0] == 2, identity, "every retry is its own ledger attempt")
        run2 = service.get("cap-1")["runId"]
        service.finish_run(broker.finish(run2, "interrupted", "overloaded_error: server overloaded; retry later"))
        third = service.get("cap-1")
        _require(third["status"] == "waiting" and third["resume"]["attempts"] == 2 and r.delay_seconds(2) >= r.delay_seconds(1) * 0.9, identity,
                 "a second capacity failure waits again, longer, with the attempt count")
        # the app forgot the session: the task starts fresh and says so
        broker.forget.add(third["resume"]["sessionId"])
        with service.connect() as db:
            body = json.loads(db.execute("SELECT body FROM tasks WHERE id='cap-1'").fetchone()[0])
            body["resume"]["due"] = "2020-01-01T00:00:00Z"
            db.execute("UPDATE tasks SET body=? WHERE id='cap-1'", (json.dumps(body),))
        service.dispatch()
        _run_launches(service, launched)
        _require(broker.calls[-1]["kind"] == "new" and service.get("cap-1")["resume"]["fresh"] is True, identity,
                 "a forgotten session falls back to a fresh start, recorded on the task")
        run3 = service.get("cap-1")["runId"]
        service.finish_run(broker.finish(run3, "failed", "Permission denied by the harness"))
        _require(service.get("cap-1")["status"] == "blocked" and not service.get("cap-1").get("resume"), identity,
                 "a failure that is not capacity still blocks the task and forgets the resume state")
        # stop while waiting for capacity: the wait ends
        other = service.create({"id": "cap-2", "prompt": "x", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
        service.start(["cap-2"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("cap-2")["runId"], "failed", "Model is at capacity"))
        service.stop("cap-2")
        stopped = service.get("cap-2")
        _require(stopped["status"] == "blocked" and not stopped.get("resume") and "capacity:cap-2" not in service.resources.timers, identity,
                 "the owner's Stop ends the capacity wait")
        _require(r.capacity_error("HTTP 529 overloaded") and not r.capacity_error("Permission denied") and not r.capacity_error(""), identity,
                 "capacity words are recognised and ordinary errors are not")
        return {"attempts": 3, "resumedWith": "send", "fresh": True, "blockedOnOtherError": True}


def _contracts_evidence(base):
    identity = "nightshift.loop.contracts-evidence"
    root = base / "contracts"
    root.mkdir(parents=True, exist_ok=True)
    with _service(root) as (service, broker, launched, _laya):
        _refused(identity, "an unknown contract id is refused when the task is stored", service.create,
                 {"id": "c-bad", "prompt": "x", "folder": str(REPO), "owner": "Claude", "harness": "claude-code", "permissionMode": "workspace-write",
                  "completionEvidence": {"type": "contracts", "area": "suggest", "contracts": ["suggest.card.no-such-contract"]}})
        _refused(identity, "an unknown area is refused", service.create,
                 {"id": "c-bad2", "prompt": "x", "folder": str(REPO), "owner": "Claude", "harness": "claude-code", "permissionMode": "workspace-write",
                  "completionEvidence": {"type": "contracts", "area": "no-such-area", "contracts": ["x"]}})
        service.create({"id": "c-1", "prompt": "Make the card contracts pass.", "folder": str(REPO), "owner": "Claude", "harness": "claude-code",
                        "permissionMode": "workspace-write", "completionEvidence": {"type": "contracts", "area": "suggest", "contracts": SUGGEST_CARD_CONTRACTS}})
        service.start(["c-1"])
        _require(_run_launches(service, launched) == ["c-1"], identity, "the task launches in this repository")
        before = service.get("c-1")["evidenceBefore"]["contracts"]
        _require(before.get("known") is True and before.get("ok") is True, identity, "the baseline records the contracts' state before the attempt")
        service.finish_run(broker.finish(service.get("c-1")["runId"], "completed"))
        done = service.get("c-1")
        evidence = done.get("evidence") or {}
        inner = evidence.get("evidence") if evidence.get("type") == "run" else evidence  # declared contracts evidence is stored as itself
        _require(done["status"] == "done" and evidence.get("verified") and inner.get("type") == "contracts"
                 and set(inner.get("contracts") or []) == set(SUGGEST_CARD_CONTRACTS) and all(inner["results"][c]["ok"] for c in SUGGEST_CARD_CONTRACTS)
                 and Path(inner["receipt"]).is_file(), identity, "a completed run is done only with the contracts passing, each recorded, with a saved receipt")
        receipt = json.loads(Path(inner["receipt"]).read_text(encoding="utf-8"))
        _require(receipt["area"] == "suggest" and receipt["ok"] and receipt["repo"] == str(REPO) and "--area-worker" in receipt["command"], identity,
                 "the receipt names the area, the checkout and the focused worker command")
        # a contract the worker reports failing cannot pass: the task needs review naming it (a scratch checkout whose runner fails one)
        scratch = _loop_root(base, "contracts-scratch")
        (scratch / "config" / "proofs" / "stub.json").write_text(json.dumps({"area": "stub", "contracts": [
            {"id": "stub.good", "claim": "passes", "phase": "post"}, {"id": "stub.never-passes", "claim": "the runner reports it failing", "phase": "post"}]}), encoding="utf-8")
        _git(scratch, "add", "-A")
        _git(scratch, "commit", "-q", "-m", "stub area")
        (scratch / "FAIL-CONTRACTS").write_text("stub.never-passes\n", encoding="utf-8")
        from . import nightshift_repair  # noqa: F401 - imported before REPO is patched, or its own REPO would be born patched and never restored
        with mock.patch("grant_agent.nightshift_contracts.REPO", scratch), mock.patch("grant_agent.nightshift_repair.REPO", scratch):
            service.create({"id": "c-2", "prompt": "x", "folder": str(scratch), "owner": "Claude", "harness": "claude-code", "permissionMode": "workspace-write",
                            "completionEvidence": {"type": "contracts", "area": "stub", "contracts": ["stub.good", "stub.never-passes"]}})
            service.start(["c-2"])
            _run_launches(service, launched)
            service.finish_run(broker.finish(service.get("c-2")["runId"], "completed"))
        failed = service.get("c-2")
        reason = str(failed.get("reason"))
        _require(failed["status"] == "needs_review" and "stub.never-passes" in reason and "stub.good" not in reason.split("not reported")[0].split(" — ")[0].replace("stub.never-passes", ""),
                 identity, "a contract the worker reports failing leaves the task needing review naming that contract only: " + reason[:160])
        saved = re.search(r"Receipt: (\S+contracts-receipt\.json)", reason)
        receipt2 = json.loads(Path(saved.group(1)).read_text(encoding="utf-8")) if saved else {}
        _require(receipt2.get("results", {}).get("stub.good", {}).get("ok") is True and receipt2.get("results", {}).get("stub.never-passes", {}).get("ok") is False
                 and receipt2.get("failing") == ["stub.never-passes"] and receipt2.get("ok") is False, identity,
                 "the saved receipt records the passing contract passing and the failing one explicitly failing (not merely omitted)")
        return {"passed": SUGGEST_CARD_CONTRACTS, "receipt": inner["receipt"], "failedCase": reason[:120]}


def _repair_task(base):
    from . import nightshift_repair as rp
    identity = "nightshift.loop.repair-task"
    root = base / "repair"
    root.mkdir(parents=True, exist_ok=True)
    with _service(root) as (service, _broker, launched, _laya):
        _refused(identity, "a read-only repair worker is refused", rp.create, service, {"area": "suggest", "contracts": SUGGEST_CARD_CONTRACTS, "permissionMode": "read-only"})
        _refused(identity, "a folder that is not a Neyvia checkout is refused", rp.create, service, {"area": "suggest", "contracts": SUGGEST_CARD_CONTRACTS, "folder": str(root)})
        _refused(identity, "unknown contracts are refused", rp.create, service, {"area": "suggest", "contracts": ["suggest.nope"]})
        result = rp.create(service, {"area": "suggest", "contracts": SUGGEST_CARD_CONTRACTS, "harness": "codex", "notes": ["Keep the chip wording."]})
        task = result["task"]
        prompt = task["prompt"]
        _require(task["status"] == "waiting" and not task["armed"] and not result["started"] and not any(row[0] == "nightshift-" + task["id"] for row in launched),
                 identity, "the repair task is stored dormant")
        _require(task["folder"] == str(REPO) and task["permissionMode"] == "workspace-write" and task["harness"] == "codex"
                 and task["completionEvidence"] == {"type": "contracts", "area": "suggest", "contracts": SUGGEST_CARD_CONTRACTS}, identity,
                 "it works in this checkout with write access and the contracts as its completion evidence")
        from .nightshift_contracts import contract_rows
        rows = contract_rows("suggest", SUGGEST_CARD_CONTRACTS)
        _require(all(row["id"] in prompt and str(row["claim"])[:60] in prompt for row in rows) and "verify_proofs.py" in prompt
                 and "--area-worker suggest" in prompt and "credential" in prompt and "No git commit" in prompt and "Keep the chip wording." in prompt,
                 identity, "the prompt carries each contract's claim, the focused verification command, the rules and the owner's notes")
        again = rp.create(service, {"area": "suggest", "contracts": SUGGEST_CARD_CONTRACTS, "harness": "codex"})
        _require(again["task"]["id"] == task["id"] and len([t for t in service.tasks() if t["id"] == task["id"]]) == 1, identity, "creating it again is idempotent")
        started = rp.create(service, {"area": "suggest", "contracts": SUGGEST_CARD_CONTRACTS, "harness": "codex"}, start=True)
        _require(started["started"] and started["task"]["armed"], identity, "only an explicit start arms it")
        listing = rp.request(service, {"op": "areas"})
        _require(any(row["id"] == "suggest" for row in listing["areas"]), identity, "the owner can list proof areas")
        return {"task": task["id"], "promptChars": len(prompt)}


def _recap(base):
    from . import neyvia_suggest as s
    from . import nightshift_recap as rc
    identity = "nightshift.loop.recap"
    root = base / "recap"
    project = root / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    with _service(root) as (service, broker, launched, _laya):
        empty = rc.build(service)
        _require(empty["counts"]["tasks"] == 0 and empty["unseen"] is False and "Nothing ran" in empty["text"], identity, "an empty night says nothing ran and is not unseen")
        from .neyvia_missions import create as mission
        mission(service, {"id": "m1", "goal": "Repair the thing", "folder": str(project), "acceptanceChecks": ["it works"],
                          "tasks": [{"id": "a", "prompt": "Fix a.", "title": "Fix a", "harness": "codex", "owner": "Codex", "permissionMode": "workspace-write",
                                     "completionEvidence": {"type": "file", "path": "out.txt"}},
                                    {"id": "b", "prompt": "Verify a.", "harness": "codex", "owner": "Codex", "permissionMode": "read-only", "needs": ["a"]}]})
        with service.connect() as db:
            db.execute("UPDATE missions SET status='running' WHERE id='m1'")
        service.start(["m1:a", "m1:b"])
        _run_launches(service, launched)
        run_a = service.get("m1:a")["runId"]
        broker.items[broker.runs[run_a]["sessionId"]] = [
            {"kind": "tool", "at": "2026-10-15T01:05:00Z", "data": {"name": "Edit", "input": json.dumps({"file_path": "src/a.py"}), "status": "ok"}},
            {"kind": "tool", "at": "2026-10-15T01:06:00Z", "data": {"name": "apply_patch", "input": "*** Begin Patch\n*** Update File: web/b.js\n*** End Patch", "status": "ok"}},
            {"kind": "assistant", "at": "2026-10-15T01:07:00Z", "data": {"text": "Fixed a by changing the loader. Done."}}]
        service.finish_run(broker.finish(run_a, "failed", "Model is at capacity"))
        with service.connect() as db:
            body = json.loads(db.execute("SELECT body FROM tasks WHERE id='m1:a'").fetchone()[0])
            body["resume"]["due"] = "2020-01-01T00:00:00Z"
            db.execute("UPDATE tasks SET body=? WHERE id='m1:a'", (json.dumps(body),))
        service.dispatch()
        _run_launches(service, launched)
        run_a2 = service.get("m1:a")["runId"]
        broker.items[broker.runs[run_a2]["sessionId"]] = broker.items[broker.runs[run_a]["sessionId"]]
        (project / "out.txt").write_text("done", encoding="utf-8")
        service.finish_run(broker.finish(run_a2, "completed"))
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("m1:b")["runId"], "failed", "Permission denied"))
        held = s.propose(root, {"title": "Held idea", "brief": "Do y.", "why": "why", "project": str(project), "autoEligible": True})["suggestion"]
        s._hold(root, held, {"why": "held", "route": "laya", "confidence": .9, "at": "2026-10-15T01:20:00Z"})
        recap = rc.build(service)
        counts = recap["counts"]
        _require(counts["tasks"] == 2 and counts["done"] == 1 and counts["verified"] == 1 and counts["blocked"] == 1 and counts["capacityRetries"] == 1
                 and counts["missions"] == 1 and counts["suggestionsHeld"] == 1 and counts["attempts"] == 3, identity,
                 "counts come from the ledger: tasks, done with verified evidence, blocked, capacity retries, attempts, held suggestions")
        a = next(row for row in recap["missions"][0]["tasks"] if row["id"] == "m1:a")
        _require(a["status"] == "done" and a["evidence"]["type"] == "file" and a["evidence"]["verified"] and a["attempts"] == 2 and a["capacityRetries"] == 1
                 and a["files"] == ["src/a.py", "web/b.js"] and "changing the loader" in a["lastMessage"] and a["sessionId"] and a["tokens"] == 2400, identity,
                 "a task row carries its evidence, attempts, capacity retries, the files it edited, its last words, its chat and its tokens")
        b = next(row for row in recap["missions"][0]["tasks"] if row["id"] == "m1:b")
        _require(b["status"] == "blocked" and "Permission denied" in b["reason"], identity, "a blocked task shows why")
        kinds = {(row["kind"], row["id"]) for row in recap["needsYou"]}
        _require(("blocked", "m1:b") in kinds and ("held", held["id"]) in kinds, identity, "what needs the owner lists blocked tasks and LAYA holds")
        text = recap["text"]
        _require("## Mission: Repair the thing" in text and "**Fix a**" in text, identity, "the text recap names the mission and its tasks")
        _require("## Needs you" in text and "- held **Held idea**: held by LAYA" in text and "1 capacity retry" in text and "files: src/a.py, web/b.js" in text,
                 identity, "the text recap has needs-you, suggestions, capacity retries and files sections")
        _require(recap["unseen"] is True, identity, "activity after the last look makes the recap unseen")
        seen = rc.request(service, {"op": "seen"})
        after = rc.build(service, {"since": recap["since"]})
        _require(seen["seenAt"] and after["unseen"] is False and after["seenAt"] == seen["seenAt"], identity, "Got it marks the recap seen until there is new activity")
        _require(rc.build(service)["counts"]["tasks"] == 0, identity, "after Got it the default window starts at the last look")
        reopened = rc.build(service, {"scope": "latest-night"})
        _require(reopened["counts"]["tasks"] == counts["tasks"] and reopened["unseen"] is False, identity,
                 "reopening the recap on purpose shows the latest night again, still marked seen")
        return {"tasks": counts["tasks"], "needsYou": [row["kind"] for row in recap["needsYou"]], "textChars": len(text)}


def _hold_visible():
    identity = "nightshift.loop.hold-visible"
    jsx = (REPO / "web/src/neyvia/next/NxNightShiftSuggestions.jsx").read_text(encoding="utf-8")
    css = (REPO / "web/src/neyvia/next/nxSuggestion.css").read_text(encoding="utf-8")
    row = jsx[jsx.index("function Row("):jsx.index("export function NightSuggestions")]
    _require("const verdict = hold === undefined ? layaText(row) : hold;" in row, identity, "every row asks layaText for LAYA's word unless told otherwise")
    _require('className={`nx-ns-suggest-hold is-${verdict.tone}`}' in row and 'nx-ns-suggest-hold-chip">{verdict.label}' in row and "verdict.note" in row,
             identity, "the row renders a chip with the label and the plain reason")
    for group in ("auto.map(row =>", "waiting.map(row =>", "taken.slice(0, 8).map(row =>"):
        start = jsx.index(group)
        snippet = jsx[start:start + 400]
        _require("hold={" not in snippet, identity, "no group hides the verdict by passing its own hold: " + group)
    _require(".nx-ns-suggest-hold.is-held .nx-ns-suggest-hold-chip" in css and ".nx-ns-suggest-hold.is-approved .nx-ns-suggest-hold-chip" in css, identity,
             "the chip is styled for held and approved")
    return {"groups": 3, "chip": True}


def _shared_reads():
    """Night Shift reads are shared and paced: one in-flight call per command, a short cache, 30 s between event reloads."""
    identity = "nightshift.reads.shared"
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    script = r"""
import assert from 'node:assert/strict';
import { sharedRead, forgetReads, reloadDelay, isNightShiftRead, readStats, resetReads, READ_CACHE_MS, MIN_RELOAD_MS, SETTLE_MS } from './src/neyvia/next/nxNightShiftReads.js';
let calls = [];
const call = (action, payload) => new Promise(resolve => setTimeout(() => { calls.push(action); resolve({ action, n: calls.length }); }, 20));
resetReads();
const [a, b, c] = await Promise.all([sharedRead(call, 'summary'), sharedRead(call, 'summary'), sharedRead(call, 'recap')]);
assert.deepEqual(calls, ['summary', 'recap']); assert.equal(a, b); assert.equal(c.action, 'recap');
assert.equal((await sharedRead(call, 'summary')).n, 1, 'a reader within the cache window gets the last answer without a call');
assert.equal((await sharedRead(call, 'summary', {}, { force: true })).n, 3, 'force reads again');
forgetReads();
assert.equal((await sharedRead(call, 'summary')).n, 4, 'after a write the next read calls again');
assert.equal((await sharedRead(call, 'summary', {}, { now: Date.now() + READ_CACHE_MS + 1 })).n, 5, 'a stale answer is read again');
assert.equal((await sharedRead(call, 'recap', { scope: 'latest-night' })).action, 'recap'); assert.equal(calls.length, 6, 'another payload is another key');
const failing = () => Promise.reject(new Error('down'));
resetReads();
await assert.rejects(sharedRead(failing, 'summary'));
await assert.rejects(sharedRead(failing, 'summary'), 'a failure caches nothing: the next reader retries');
assert.equal(readStats().calls, 2);
assert.equal(reloadDelay(0, 1000), SETTLE_MS); assert.equal(reloadDelay(1000, 1000 + 5000), MIN_RELOAD_MS - 5000); assert.equal(reloadDelay(1000, 1000 + MIN_RELOAD_MS + 1), SETTLE_MS);
assert.ok(MIN_RELOAD_MS >= 30000 && READ_CACHE_MS >= 1000);
assert.ok(isNightShiftRead('summary') && isNightShiftRead('recap', { scope: 'latest-night' }) && isNightShiftRead('resources', {}) && isNightShiftRead('tasks'));
assert.ok(!isNightShiftRead('recap', { op: 'seen' }) && !isNightShiftRead('resources', { policy: {} }) && !isNightShiftRead('tick', { id: 'x' }));
console.log(JSON.stringify({ sharedInFlight: true, cached: true, forgetOnWrite: true, failureNotCached: true, paced: true }));
"""
    path = REPO / "web" / "proof-nightshift-reads.mjs"
    path.write_text(script, encoding="utf-8")
    try:
        done = subprocess.run(["node", str(path)], cwd=str(REPO), capture_output=True, text=True, encoding="utf-8", timeout=120, **hidden_windows_subprocess_kwargs())
    finally:
        path.unlink(missing_ok=True)
    _require(done.returncode == 0, identity, "shared read model failed: " + (done.stderr or done.stdout)[-800:])
    api = (REPO / "web/src/neyvia/next/nxNightShiftApi.js").read_text(encoding="utf-8")
    _require("if (isNightShiftRead(action, payload)) return sharedRead(rawCall, action, payload, options);" in api and "forgetReads();" in api,
             identity, "nightshift() routes reads through the shared read and forgets the cache after a write")
    _require("reloadDelay(loadedAt.current, Date.now())" in api and "document.hidden && loadedAt.current) { dirty.current = true;" in api
             and 'addEventListener("visibilitychange", shown)' in api and "const RUNNING_TICK_MS = MIN_RELOAD_MS;" in api,
             identity, "useNightShift paces event reloads, pauses while hidden and ticks at MIN_RELOAD_MS")
    recap = (REPO / "web/src/neyvia/next/NxNightRecap.jsx").read_text(encoding="utf-8")
    _require("reloadDelay(loadedAt.current, Date.now())" in recap and "document.hidden && loadedAt.current) { dirty.current = true;" in recap
             and 'await load({ force: true })' in recap, identity, "the recap paces its reloads, pauses while hidden and forces a fresh read after Got it")
    return json.loads(done.stdout.strip().splitlines()[-1])


# ---------------------------------------------------------------- the self-improvement loop

def _loop_root(base, name):
    root = base / name
    root.mkdir(parents=True, exist_ok=True)
    _scratch_checkout(root)
    return root


def _observe_propose(base):
    from . import rsi_loop as L
    from . import neyvia_suggest as s
    identity = "rsi.loop.observe-propose"
    root = _loop_root(base, "observe")
    with _service(root) as (service, broker, launched, _laya):
        service.create({"id": "t1", "prompt": "x", "folder": str(root), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write",
                        "completionEvidence": {"type": "contracts", "area": "suggest", "contracts": SUGGEST_CARD_CONTRACTS}})
        service.needs_review("t1", "Completion evidence rejected: Contracts failed: suggest.card.laya-verdict")
        held = s.propose(root, {"title": "Agent idea", "brief": "Do z.", "why": "z", "project": str(root), "autoEligible": True})["suggestion"]
        s._hold(root, held, {"why": "held", "route": "laya", "confidence": .9, "at": "2026-10-15T01:20:00Z"})
        observed = L.observe(service, {"limit": 20})
        kinds = {row["kind"]: row for row in observed["weaknesses"]}
        _require("nightshift" in kinds and kinds["nightshift"]["contracts"] == SUGGEST_CARD_CONTRACTS and kinds["nightshift"]["area"] == "suggest"
                 and "Contracts failed" in kinds["nightshift"]["detail"], identity, "a task that needed review is a weakness naming its contracts")
        _require("suggestion" in kinds and kinds["suggestion"]["suggestionId"] == held["id"], identity, "a held agent suggestion is a weakness")
        _require(observed["weaknesses"][0]["kind"] == "nightshift" and (Path(L.base_dir(root)) / "observe.json").is_file(), identity,
                 "weaknesses are scored (verification failures first) and the observation is saved")
        proposal = L.propose(service, {"weaknessId": kinds["nightshift"]["id"]})["candidate"]
        _require(proposal["state"] == "proposed" and proposal["kind"] == "repair" and proposal["contracts"] == SUGGEST_CARD_CONTRACTS, identity,
                 "a contract-bound weakness becomes a repair candidate")
        suggestion = s.get(root, proposal["suggestionId"])
        _require(suggestion and suggestion["source"] == "rsi" and suggestion["autoEligible"] is False and suggestion["status"] == "open", identity,
                 "the candidate is also a suggestion (source rsi) for the owner's cards, never auto-eligible: only the loop builds it, in isolation")
        again = L.propose(service, {"weaknessId": kinds["nightshift"]["id"]})
        _require(again.get("replayed") and again["candidate"]["id"] == proposal["id"], identity, "proposing the same weakness again replays")
        plain = L.propose(service, {"weaknessId": kinds["suggestion"]["id"]})["candidate"]
        _require(plain["kind"] == "task" and s.get(root, plain["suggestionId"])["autoEligible"] is False, identity,
                 "a weakness without contracts becomes a task for the owner, never auto-eligible")
        _refused(identity, "a task candidate cannot be built by the loop", L.build, service, {"candidateId": plain["id"]})
        return {"weaknesses": sorted(kinds), "candidate": proposal["id"]}


def _build_promote_watch(base):
    from . import rsi_loop as L
    identity = "rsi.loop.isolated-build-promote-watch"
    root = _loop_root(base, "loop")
    (root / "config" / "proofs" / "stub.json").write_text(json.dumps({"area": "stub", "contracts": [
        {"id": "stub.notes.needs-fix", "claim": "notes.txt says FIXED", "phase": "post"}, {"id": "stub.other", "claim": "other", "phase": "post"}]}), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "stub area")
    (root / "notes.txt").write_text("baseline\nlive edit not committed\n", encoding="utf-8")  # the live tree's uncommitted change
    (root / "node_modules").mkdir(exist_ok=True)  # the live tree's dependencies (ignored by git), linked into the worktree
    (root / "node_modules" / "sentinel.txt").write_text("live dependency\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=never-copied\n", encoding="utf-8")  # an untracked credential-looking file stays behind
    previous = os.environ.get("NEYVIA_RSI_WORKTREES")
    os.environ["NEYVIA_RSI_WORKTREES"] = str(base / "worktrees")
    from . import nightshift_repair  # noqa: F401 - imported before REPO is patched (see _contracts_evidence)
    try:
        with _service(root) as (service, broker, launched, laya), \
                mock.patch("grant_agent.nightshift_contracts.REPO", root), mock.patch("grant_agent.nightshift_repair.REPO", root):
            weakness = {"id": "wk-stub", "kind": "contracts", "title": "notes must say FIXED", "detail": "stub.notes.needs-fix fails", "area": "stub",
                        "contracts": ["stub.notes.needs-fix", "stub.other"], "score": .7, "folder": str(root)}
            candidate = L.propose(service, {"weakness": weakness})["candidate"]
            built = L.build(service, {"candidateId": candidate["id"], "harness": "codex", "start": True})
            cand, task = built["candidate"], built["task"]
            worktree = Path(cand["isolation"]["path"])
            _require(cand["state"] == "building" and cand["isolation"]["isolated"] and worktree.is_dir() and worktree != root
                     and (worktree / "notes.txt").read_text(encoding="utf-8") == "baseline\nlive edit not committed\n"
                     and cand["isolation"]["carriedTrackedChanges"] is True and _git(worktree, "status", "--porcelain").strip() == "", identity,
                     "the build is isolated in a worktree carrying the live tree's tracked changes, committed as its baseline")
            _require(not (worktree / ".env").exists() and ".env" in cand["isolation"]["leftBehindSample"]
                     and (os.name != "nt" or (worktree / "node_modules" / "sentinel.txt").is_file()), identity,
                     "credential-looking untracked files stay behind and the live dependencies are linked in")
            _require(task["folder"] == str(worktree) and task["completionEvidence"]["contracts"] == weakness["contracts"] and task["armed"] and built["started"],
                     identity, "the repair task works in the worktree with the contracts as its evidence, armed by the owner's start")
            _require(_run_launches(service, launched) == [task["id"]], identity, "Night Shift launches it")
            before = service.get(task["id"])["evidenceBefore"]["contracts"]
            _require(before["known"] and before["ok"] is False and before["failing"] == ["stub.notes.needs-fix"], identity,
                     "the contracts are recorded failing before the worker starts")
            # the worker's work: notes.txt fixed in the worktree
            (worktree / "notes.txt").write_text("baseline\nlive edit not committed\nFIXED\n", encoding="utf-8")
            service.finish_run(broker.finish(service.get(task["id"])["runId"], "completed"))
            done = service.get(task["id"])
            _require(done["status"] == "done" and done["evidence"]["failedBefore"] == ["stub.notes.needs-fix"], identity,
                     "the task is done when its contracts pass in the worktree, noting which failed before")
            hooks = [row for row in launched if row[0].startswith("rsi-loop-")]
            _require(len(hooks) == 1, identity, "Night Shift hands the finished task to the loop")
            hooks[0][1](*hooks[0][2])
            cand = L.get(root, candidate["id"])
            _require(cand["state"] == "watched" and cand["files"] == ["notes.txt"] and Path(cand["patch"]).is_file() and cand["decision"]["decision"] == "keep"
                     and cand["decision"]["route"] == "laya" and cand["promotedBy"] == "loop" and cand["lastWatch"]["ok"] and laya.calls >= 1, identity,
                     "verify captures the patch, LAYA keeps it, the loop promotes it and watches it on the live tree")
            _require((root / "notes.txt").read_text(encoding="utf-8") == "baseline\nlive edit not committed\nFIXED\n", identity,
                     "promotion applied exactly the worker's change to the live tree, over the uncommitted live edit")
            receipts = L.events(root, candidate["id"])
            _require([row["kind"] for row in receipts] == ["proposed", "built-task", "started", "verified", "decided", "promoted", "watched"], identity,
                     "every step left an event: " + ", ".join(row["kind"] for row in receipts))
            _refused(identity, "a promoted candidate cannot be held (it is rolled back instead)", L.request, service, {"op": "hold", "candidateId": candidate["id"]})
            # a regression on the live tree rolls the patch back
            (root / "FAIL-CONTRACTS").write_text("stub.other\n", encoding="utf-8")
            rolled = L.watch(service, cand)
            _require(rolled["state"] == "rolled_back" and rolled["rolledBackBy"] == "loop" and "Regression" in rolled["reason"] and rolled["revertClean"]
                     and (root / "notes.txt").read_text(encoding="utf-8") == "baseline\nlive edit not committed\n", identity,
                     "a regression seen by a later watch rolls the patch back and records why")
            (root / "FAIL-CONTRACTS").unlink()
            # LAYA holds: nothing is promoted; the owner's keep promotes it and teaches LAYA
            laya.default = "hold"
            weakness2 = {**weakness, "id": "wk-stub2", "title": "notes must say FIXED twice"}
            second = L.propose(service, {"weakness": weakness2, "brief": "Append FIXED again."})["candidate"]
            built2 = L.build(service, {"candidateId": second["id"], "harness": "codex", "start": True})
            worktree2 = Path(built2["candidate"]["isolation"]["path"])
            _run_launches(service, launched)
            (worktree2 / "notes.txt").write_text("baseline\nlive edit not committed\nFIXED\nFIXED\n", encoding="utf-8")
            service.finish_run(broker.finish(service.get(built2["task"]["id"])["runId"], "completed"))
            hook = [row for row in launched if row[0].startswith("rsi-loop-")][-1]
            hook[1](*hook[2])
            held = L.get(root, second["id"])
            _require(held["state"] == "held" and held["decision"]["why"] == "held" and "FIXED\nFIXED" not in (root / "notes.txt").read_text(encoding="utf-8"), identity,
                     "LAYA's hold keeps the patch off the live tree, with the reason for the owner")
            kept = L.request(service, {"op": "keep", "candidateId": second["id"]})["candidate"]
            _require(kept["state"] == "watched" and kept["promotedBy"] == "owner" and "FIXED\nFIXED" in (root / "notes.txt").read_text(encoding="utf-8"), identity,
                     "the owner's Keep promotes a held candidate")
            back = L.request(service, {"op": "rollback", "candidateId": second["id"], "reason": "Not wanted"})["candidate"]
            _require(back["state"] == "rolled_back" and "FIXED\nFIXED" not in (root / "notes.txt").read_text(encoding="utf-8"), identity,
                     "the owner's Roll back reverts it")
            import time
            deadline = time.monotonic() + 10
            while len(laya.learned) < 2 and time.monotonic() < deadline:
                time.sleep(.05)
            labels = [(row["domain"], row["label"]) for row in laya.learned]
            _require(labels == [(L.LAYA_DOMAIN, "keep"), (L.LAYA_DOMAIN, "hold")], identity, "Keep teaches LAYA keep and Roll back teaches hold: " + str(labels))
            _require(set(laya.learned[0]["input"]) == {"question", "context", "options"} and laya.learned[0]["input"]["options"] == ["keep", "hold"], identity,
                     "the lesson uses the observation LAYA was asked with")
            # a worker that changed nothing, or whose contracts failed, is never promoted
            recap = L.recap_rows(root, "2020-01-01T00:00:00Z")
            _require({row["id"] for row in recap["rolledBack"]} == {candidate["id"], second["id"]}, identity, "the recap sees the rolled-back candidates")
            status = L.status(root)
            _require(status["counts"]["rolled_back"] == 2 and status["publicPromotion"] is False, identity, "status counts states and never promotes publicly")
            dropped = L.request(service, {"op": "discard", "candidateId": candidate["id"]})
            _require(dropped["discard"]["removed"] and not worktree.exists() and (root / "notes.txt").is_file()
                     and (root / "node_modules" / "sentinel.txt").is_file() and (os.name != "nt" or "node_modules" in dropped["discard"]["unlinked"]), identity,
                     "the owner's Discard removes the worktree (junctions unlinked first) and leaves the live tree and its dependencies alone")
            return {"candidate": candidate["id"], "events": [row["kind"] for row in receipts], "worktree": str(worktree), "layaLessons": labels}
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_RSI_WORKTREES", None)
        else:
            os.environ["NEYVIA_RSI_WORKTREES"] = previous


def _laya_decides(base):
    """decide: contracts failing or an empty patch hold before LAYA is asked; unsure and unavailable hold with the reason."""
    from . import rsi_loop as L
    identity = "rsi.loop.laya-decides-and-learns"
    root = _loop_root(base, "decide")
    with _service(root) as (service, _broker, _launched, laya):
        base_candidate = {"id": "cand-x", "kind": "repair", "title": "t", "brief": "b", "weakness": {"id": "w", "title": "w"}, "area": "stub",
                          "contracts": ["stub.a"], "folder": str(root), "files": ["notes.txt"], "diffstat": " notes.txt | 1 +",
                          "proof": {"results": {"stub.a": {"ok": True}}}}
        failing = L._save(root, {**base_candidate, "id": "cand-fail", "proof": {"results": {"stub.a": {"ok": False}}}}, "built")
        _require(L.decide(service, failing)["decision"]["why"] == "contracts" and laya.calls == 0, identity, "failing contracts hold without asking LAYA")
        empty = L._save(root, {**base_candidate, "id": "cand-empty", "files": []}, "built")
        _require(L.decide(service, empty)["decision"]["why"] == "empty" and laya.calls == 0, identity, "an empty patch holds without asking LAYA")
        laya.answers = ["unsure", "unavailable", "hold", "keep"]
        outcomes = []
        for name in ("u", "n", "h", "k"):
            row = L._save(root, {**base_candidate, "id": "cand-" + name}, "built")
            outcomes.append(L.decide(service, row))
        _require([row["decision"]["why"] for row in outcomes] == ["unsure", "unavailable", "held", "keep"]
                 and [row["state"] for row in outcomes] == ["held", "held", "held", "kept"], identity,
                 "unsure, unavailable and hold each hold with their reason; only a confident keep keeps")
        _require(all("LAYA" in row["reason"] for row in outcomes), identity, "the reason names LAYA for the owner")
        _refused(identity, "a held candidate is not promoted by the loop", L.promote, service, outcomes[2], by="loop")
        return {"holds": ["contracts", "empty", "unsure", "unavailable", "held"], "keep": outcomes[3]["id"]}


_TOOL_RUNS = {}


def _tool_receipts(root, tool, failures, successes, message):
    """Native tool receipts as the runtime writes them (runtime_diagnostics reads these): refusals with a reason."""
    folder = root / ".agent_control" / "tool_receipts"
    folder.mkdir(parents=True, exist_ok=True)
    for index in range(failures + successes):
        ok = index >= failures
        row = {"schema": "fluxio.native_tool_receipt.v1", "tool": tool, "ok": ok, "duration_ms": 12 + index,
               **({} if ok else {"failure": {"kind": "unknown", "message": message, "policyOwnerKnown": True}})}
        (folder / f"receipt-{tool.replace('.', '-')}-{index:03d}.json").write_text(json.dumps(row), encoding="utf-8")


def _tool_scenario(base):
    """One tool made from a real-shaped gap: refusals mined from tool receipts → LAYA judges the shape → SDK scaffold in the
    worktree with the gap receipt → the worker fills it in → contracts → LAYA keeps → promoted → private listing → the
    owner's publish → roll back removes the listing. Shared by the tool, store and history contracts."""
    if str(base) in _TOOL_RUNS:
        return _TOOL_RUNS[str(base)]
    from . import rsi_loop as L
    root = _loop_root(base, "tool")
    (root / "config" / "proofs" / "nightshift-loop.json").write_text(json.dumps({"area": "nightshift-loop", "contracts": [
        {"id": c, "claim": "stub " + c, "phase": "post"} for c in L.TOOL_CONTRACTS]}), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "stub area")
    (root / "node_modules").mkdir(exist_ok=True)
    _tool_receipts(root, "neyvia.session.archive", 38, 1, "Kept this chat: running jobs")
    _tool_receipts(root, "neyvia.plan.update", 1, 42, "Tool argument '$.explanation' violates maxLength.")
    previous = os.environ.get("NEYVIA_RSI_WORKTREES")
    os.environ["NEYVIA_RSI_WORKTREES"] = str(base / "worktrees")
    from . import nightshift_repair  # noqa: F401 - imported before REPO is patched (see _contracts_evidence)
    out = {}
    try:
        with _service(root) as (service, broker, launched, laya), \
                mock.patch("grant_agent.nightshift_contracts.REPO", root), mock.patch("grant_agent.nightshift_repair.REPO", root), \
                mock.patch("grant_agent.source_marketplace.LIVE_ROOTS", []):  # the scratch root sits inside this checkout; a real tool lives in apps/, which the store accepts
            observed = L.observe(service, {"limit": 20})
            by_tool = {row.get("tool"): row for row in observed["weaknesses"] if row["kind"] == "tool"}
            archive = by_tool.get("neyvia.session.archive")
            out["observe"] = {"archive": archive and {"shape": archive["shape"], "gap": archive["gap"]["failures"]}, "plan": "neyvia.plan.update" in by_tool}
            laya.answers = ["tool"]
            candidate = L.propose(service, {"weaknessId": archive["id"]} if archive else {"weakness": {"id": "none", "title": "none"}})["candidate"]
            out["propose"] = {"kind": candidate["kind"], "shape": candidate.get("shape"), "tool": candidate.get("tool"), "contracts": candidate["contracts"]}
            (root / "FAIL-CONTRACTS").write_text(L.TOOL_CONTRACTS[0] + "\n", encoding="utf-8")  # the stub runner fails the tool contract until the worker is done
            built = L.build(service, {"candidateId": candidate["id"], "harness": "codex", "start": True})
            worktree = Path(built["candidate"]["isolation"]["path"])
            project = worktree / candidate["tool"]["path"]
            scaffold = built["candidate"]["isolation"].get("tool") or {}
            before = L.tool_check(project) if project.is_dir() else {"ok": False, "problems": ["no project"]}
            out["scaffold"] = {"path": str(project), "files": sorted(p.name for p in project.iterdir()) if project.is_dir() else [], "instance": scaffold.get("instance"),
                               "gap": json.loads((project / "neyvia.gap.json").read_text(encoding="utf-8")) if (project / "neyvia.gap.json").is_file() else None,
                               "readme": "## What gap this fills" in ((project / "README.md").read_text(encoding="utf-8") if (project / "README.md").is_file() else ""),
                               "checkBefore": before, "liveHasNoApp": not (root / candidate["tool"]["path"]).exists(), "taskContracts": built["task"]["completionEvidence"]["contracts"]}
            _run_launches(service, launched)
            out["evidenceBefore"] = service.get(built["task"]["id"])["evidenceBefore"]["contracts"]
            # the worker's work in the worktree: the tool does something, the gap receipt says how, the stub contract passes
            (project / "www" / "app.js").write_text("// archive blockers: running jobs and dirty worktree paths, read before archive is called\n" +
                                                    (project / "www" / "app.js").read_text(encoding="utf-8"), encoding="utf-8")
            gap = json.loads((project / "neyvia.gap.json").read_text(encoding="utf-8"))
            gap["implementedBy"] = {"how": "Lists each chat's running jobs and dirty worktree paths so an agent clears them before calling archive.", "files": ["www/app.js"]}
            (project / "neyvia.gap.json").write_text(json.dumps(gap, indent=1), encoding="utf-8")
            out["checkCommentOnly"] = L.tool_check(project)  # a comment and a description are not a tool
            contract = json.loads((project / "host-contract.json").read_text(encoding="utf-8"))
            goal = "app.state().blockers is a list and 'Blockers' in web.text()"
            contract.update(goal=goal, actions={"refresh": {"post": "isinstance(app.state().blockers, list)"}, "clear": {"post": "app.state().blockers == []"}},
                            journey=[{"via": "api", "action": "refresh", "expect": "list"}], procedure={"name": "archive.blockers", "steps": "journey", "goal": goal})
            (project / "host-contract.json").write_text(json.dumps(contract, indent=1), encoding="utf-8")
            manual = (project / "manual.cl").read_text(encoding="utf-8").splitlines()
            manual = [("P archive.blockers() G: " + goal) if line.startswith("P ") else ("G complete: " + goal) if line.startswith("G ") else line for line in manual]
            (project / "manual.cl").write_text("\n".join(manual) + "\nA app.act(name: \"refresh\"|\"clear\") ~\n", encoding="utf-8")
            (worktree / "FAIL-CONTRACTS").unlink()
            out["checkAfter"] = L.tool_check(project)
            service.finish_run(broker.finish(service.get(built["task"]["id"])["runId"], "completed"))
            hook = [row for row in launched if row[0].startswith("rsi-loop-")][-1]
            hook[1](*hook[2])
            cand = L.get(root, candidate["id"])
            out["promoted"] = {"state": cand["state"], "decidedBy": cand.get("decidedBy"), "decision": cand.get("decision"), "measure": cand.get("measure"),
                               "listing": cand.get("listing"), "liveApp": (root / candidate["tool"]["path"] / "neyvia.gap.json").is_file(), "layaCalls": laya.calls}
            out["history"] = L.history(root)["rows"]
            if (cand.get("listing") or {}).get("state") != "listed":
                raise ValueError("Contract rsi.store.private-listing-owner-publish: the promoted tool was not listed: " + json.dumps(cand.get("listing"))[:600]
                                 + " | candidate " + json.dumps({k: cand.get(k) for k in ("state", "reason", "decision")})[:400])
            _refused("rsi.store.private-listing-owner-publish", "publish needs a listed tool", L.request, service, {"op": "publish", "candidateId": "cand-none"})
            published = L.request(service, {"op": "publish", "candidateId": candidate["id"]})["candidate"]
            out["publish"] = published.get("listing")
            out["historyAfterPublish"] = L.history(root)["rows"]
            from .source_marketplace import SourceMarketplace
            from .neyvia_application_contract import load_sdk_applications
            out["registryAfterPublish"] = [row["applicationId"] for row in load_sdk_applications(root)]
            store = SourceMarketplace(root)
            store.set_enabled(cand["listing"]["itemId"], True)  # the owner switched the tool on; roll back must still remove it
            out["storeBeforeRollback"] = sorted(store._load()["items"])
            back = L.request(service, {"op": "rollback", "candidateId": candidate["id"], "reason": "Not wanted"})["candidate"]
            out["rolledBack"] = {"state": back["state"], "listing": back.get("listing"), "decidedBy": back.get("decidedBy"), "liveApp": (root / candidate["tool"]["path"]).exists(),
                                 "store": sorted(SourceMarketplace(root)._load()["items"]), "registry": [row["applicationId"] for row in load_sdk_applications(root)]}
            out["historyAfterRollback"] = L.history(root)["rows"]
            L.request(service, {"op": "discard", "candidateId": candidate["id"]})
            out["candidate"] = candidate["id"]
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_RSI_WORKTREES", None)
        else:
            os.environ["NEYVIA_RSI_WORKTREES"] = previous
    _TOOL_RUNS[str(base)] = out
    return out


def _tool_from_gap(base):
    identity = "rsi.tool.created-from-gap"
    run = _tool_scenario(base)
    archive = run["observe"]["archive"]
    _require(archive and archive["shape"] == "tool" and archive["gap"] == 38 and run["observe"]["plan"] is False, identity,
             "a tool refused 38 of 39 calls (its receipts) is a gap shaped like a missing tool; one rejected argument is not")
    _require(run["propose"]["kind"] == "tool" and run["propose"]["shape"]["by"] == "laya" and run["propose"]["shape"]["shape"] == "tool"
             and run["propose"]["contracts"] == list(__import__("grant_agent.rsi_loop", fromlist=["x"]).TOOL_CONTRACTS) and run["propose"]["tool"]["path"].startswith("apps/"),
             identity, "LAYA judged the shape (recorded as by laya) and the candidate is a tool bound to the tool contract: " + json.dumps(run["propose"]["shape"]))
    scaffold = run["scaffold"]
    _require({"neyvia.app.json", "manual.cl", "host-contract.json", "neyvia.gap.json", "README.md", "www", "server.py"} <= set(scaffold["files"]) and scaffold["liveHasNoApp"],
             identity, "the SDK app is scaffolded in the worktree only: " + ", ".join(scaffold["files"]))
    gap = scaffold["gap"] or {}
    _require(gap.get("schema") == "neyvia.rsi-gap.v1" and gap["gap"]["title"].startswith("neyvia.session.archive fails") and gap["gap"]["failures"] == 38
             and gap["implementedBy"] is None and scaffold["readme"] and str(scaffold["instance"]).startswith("rsi-"), identity,
             "the gap receipt names the gap and its evidence, the README explains it, the store-safe instance id is set")
    _require(scaffold["checkBefore"]["ok"] is False and any("implementedBy" in p for p in scaffold["checkBefore"]["problems"])
             and any("template" in p for p in scaffold["checkBefore"]["problems"]), identity, "a scaffold alone is not a tool: " + str(scaffold["checkBefore"]["problems"]))
    _require(run["evidenceBefore"]["ok"] is False and scaffold["taskContracts"] == ["rsi.tool.created-from-gap"], identity, "the worker's task carries the tool contract, failing before it starts")
    _require(run["checkCommentOnly"]["ok"] is False and any("counter" in p for p in run["checkCommentOnly"]["problems"]), identity,
             "a comment plus a description is not a tool: the contract must declare the tool's own procedure and actions")
    _require(run["checkAfter"]["ok"] is True, identity, "the worker's implementation completes the tool: " + str(run["checkAfter"]["problems"]))
    # this checkout's own loop-made tools (when this contract is a worker's completion evidence, that is the candidate being built)
    from . import rsi_loop as L
    own = {str(project.relative_to(REPO)): L.tool_check(project) for project in L.tool_projects(REPO)}
    incomplete = {path: check["problems"] for path, check in own.items() if not check["ok"]}
    _require(not incomplete, identity, "every loop-made tool in this checkout must be complete: " + json.dumps(incomplete)[:600])
    promoted = run["promoted"]
    _require(promoted["state"] == "watched" and promoted["liveApp"] and promoted["measure"]["metric"] == "gap" and "no tool" in promoted["measure"]["before"]
             and "verified by rsi.tool.created-from-gap" in promoted["measure"]["after"], identity, "the tool is promoted with its before → after measure: " + json.dumps(promoted["measure"]))
    return {"candidate": run["candidate"], "tool": run["propose"]["tool"]["path"], "measure": promoted["measure"], "shape": run["propose"]["shape"],
            "checkoutTools": {path: check["ok"] for path, check in own.items()}}


def _store_listing(base):
    identity = "rsi.store.private-listing-owner-publish"
    run = _tool_scenario(base)
    listing = run["promoted"]["listing"] or {}
    _require(listing.get("state") == "listed" and listing.get("visibility") == "private" and listing.get("publish") == {"state": "draft"} and listing.get("itemId")
             and listing["itemId"] in run["storeBeforeRollback"], identity, "a promoted tool is listed privately in the owner's library as a draft: " + json.dumps(listing)[:300])
    _require(run["history"][0]["canPublish"] is True and run["promoted"]["decidedBy"] == "laya", identity, "the owner may publish it; the loop did not")
    publish = (run["publish"] or {}).get("publish") or {}
    _require(publish.get("by") == "owner" and publish.get("state") in {"proposed", "refused"} and run["historyAfterPublish"][0]["canPublish"] is False
             and (run["publish"] or {}).get("visibility") == ("proposed" if publish.get("state") == "proposed" else "private"), identity,
             "publish is the owner's click, answered by the application registry (proposed, or refused with its problems), never 'published': " + json.dumps(publish)[:300])
    _require(publish.get("state") != "proposed" or publish.get("applicationId") in run["registryAfterPublish"], identity, "a proposal is a real registry entry")
    back = run["rolledBack"]
    _require(back["state"] == "rolled_back" and (back["listing"] or {}).get("state") == "removed" and back["listing"]["itemId"] not in back["store"] and not back["liveApp"]
             and not back["registry"], identity, "rolling the tool back removes its listing, withdraws the proposal and removes its files")
    return {"itemId": listing.get("itemId"), "publish": publish.get("state"), "problems": publish.get("problems")}


def _history_card(base):
    identity = "rsi.loop.history-card"
    run = _tool_scenario(base)
    rows = run["historyAfterRollback"]
    row = rows[0] if rows else {}
    _require(len(rows) == 1 and row["kind"] == "tool" and row["state"] == "rolled_back" and row["decidedBy"] == "owner" and row["rolledBackBy"] == "owner"
             and row["canRollBack"] is False and row["canPublish"] is False, identity, "the history shows the rolled-back change and who decided last")
    live = run["history"][0]
    _require(live["state"] == "watched" and live["decidedBy"] == "laya" and live["decision"]["by"] == "laya" and live["decision"]["confidence"] is not None
             and live["measure"]["before"] and live["measure"]["after"] and live["canRollBack"] is True, identity,
             "a live promotion names LAYA's decision with its confidence and its before → after")
    jsx = (REPO / "web" / "src" / "neyvia" / "next" / "NxRsiHistory.jsx").read_text(encoding="utf-8")
    thread = (REPO / "web" / "src" / "neyvia" / "next" / "NxThread.jsx").read_text(encoding="utf-8")
    _require('"rsi_loop_command"' in jsx and 'op: "history"' in jsx and 'act("rollback")' in jsx and 'act("publish")' in jsx and "What got better" in jsx
             and ">Undo it<" in jsx and ">Publish<" in jsx and "decidedBy" in jsx, identity, "the card reads the history and offers Undo it and Publish, naming who decided")
    _require("NxRsiHistory" in thread and "<NxRsiHistory" in thread, identity, "the card lives inside the normal chat thread")
    return {"rows": len(rows), "lastState": row.get("state"), "decidedBy": [live["decidedBy"], row.get("decidedBy")]}


def _manual_checks(base):
    """The nightshift-loop manual's own checks observe through read tools and assert each procedure's goal on real results."""
    from . import nightshift_recap as rc
    from . import nightshift_repair as rp
    from . import rsi_loop as L
    from . import neyvia_suggest as s
    from .manual_check_proof import evaluate, require
    identity = "nightshift.loop.manual-checks"
    root = _loop_root(base, "manual-checks")
    (root / "config" / "proofs" / "stub.json").write_text(json.dumps({"area": "stub", "contracts": [
        {"id": "stub.notes.needs-fix", "claim": "notes.txt says FIXED", "phase": "post"}]}), encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "stub area")
    previous = os.environ.get("NEYVIA_RSI_WORKTREES")
    os.environ["NEYVIA_RSI_WORKTREES"] = str(base / "manual-checks-worktrees")
    rows = []
    try:
        with _service(root) as (service, _broker, _launched, _laya),                 mock.patch("grant_agent.nightshift_contracts.REPO", root), mock.patch("grant_agent.nightshift_repair.REPO", root):
            recap = rc.build(service)
            rows.append(require("nightshift-loop", "overview", "recap-built", recap, tool="neyvia.nightshift.recap",
                                misses=[{}, {**recap, "text": ""}, {**recap, "schema": "other"}, {**recap, "scope": ""},
                                        {**recap, "counts": {**recap["counts"], "tasks": "0"}}, {**recap, "counts": {**recap["counts"], "done": None}},
                                        {**recap, "counts": {**recap["counts"], "needsReview": -1}}]))
            inputs = {"area": "stub", "contracts": ["stub.notes.needs-fix"]}
            stored = rp.create(service, {**inputs, "folder": str(root)})
            task = service.get(stored["task"]["id"])
            evidence = task["completionEvidence"]
            rows.append(require("nightshift-loop", "overview", "repair-stored", task, inputs=inputs, results={"repair": stored},
                                tool="neyvia.nightshift.task", args={"id": task["id"]},
                                misses=[{**task, "armed": True}, {**task, "status": "running"}, {**task, "permissionMode": "read-only"},
                                        {**task, "completionEvidence": {**evidence, "contracts": ["stub.other"]}}]))
            # A task that needed review names its contracts: the weakness the loop can build; a held agent idea is only a suggestion.
            service.create({"id": "t1", "prompt": "x", "folder": str(root), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write",
                            "completionEvidence": {"type": "contracts", "area": "stub", "contracts": ["stub.notes.needs-fix"]}})
            service.needs_review("t1", "Completion evidence rejected: Contracts failed: stub.notes.needs-fix")
            idea = s.propose(root, {"title": "Agent idea", "brief": "Do z.", "why": "z", "project": str(root), "autoEligible": True})["suggestion"]
            s._hold(root, idea, {"why": "held", "route": "laya", "confidence": .9, "at": "2026-10-15T01:20:00Z"})
            observed = L.observe(service, {"limit": 20})
            by_kind = {row["kind"]: row for row in observed["weaknesses"]}
            _require(observed["buildable"] == [by_kind["nightshift"]["id"]] and by_kind["suggestion"]["id"] not in observed["buildable"], identity,
                     "observe lists only what the loop can build: the contract-bound weakness, not the held suggestion")
            rows.append(require("nightshift-loop", "overview", "observed", observed, tool="neyvia.rsi.observe",
                                misses=[{**observed, "buildable": []}, {**observed, "sources": observed["sources"][:2]}]))
            proposed = L.propose(service, {"weaknessId": observed["buildable"][0]})
            rows.append(require("nightshift-loop", "overview", "proposed", L.status(root), results={"proposed": proposed}, tool="neyvia.rsi.status"))
            plain = L.propose(service, {"weaknessId": by_kind["suggestion"]["id"]})
            _require(not evaluate("nightshift-loop", "overview", "proposed", L.status(root), results={"proposed": plain})["passed"], identity,
                     "the proposed check fails for a candidate the loop cannot build (kind task)")
            built = L.build(service, {"candidateId": proposed["candidate"]["id"], "harness": "codex"})
            dormant = service.get(built["task"]["id"])
            _require(dormant["folder"] == built["candidate"]["isolation"]["path"] != str(root), identity, "the build's task works in the isolated worktree")
            rows.append(require("nightshift-loop", "overview", "built-dormant", dormant, results={"built": built}, tool="neyvia.nightshift.task",
                                args={"id": dormant["id"]}, misses=[{**dormant, "armed": True}, {**dormant, "folder": str(root)}]))
            # What got better (plan 37 B9): the real history read; a held row must offer Keep and Don't keep, nothing publishes.
            history = L.history(root)
            held_row = {"id": "c-held", "state": "held", "canRollBack": False, "canPublish": False}
            rows.append(require("nightshift-loop", "overview", "history-read", history, tool="neyvia.rsi.history", args={},
                                misses=[{**history, "schema": "other"}, {**history, "publicPromotion": True}, {**history, "waiting": -1},
                                        {**history, "rows": [held_row]}, {**history, "rows": [{**held_row, "state": "building"}]}, {"rows": []}]))
            return {"checks": rows, "buildable": len(observed["buildable"]), "weaknesses": sorted(by_kind)}
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_RSI_WORKTREES", None)
        else:
            os.environ["NEYVIA_RSI_WORKTREES"] = previous


def _recap_nights(base):
    """The text recap names each night: its id, attempts and first/last activity (the RSI loop's first real target, 15 Oct)."""
    from . import nightshift_recap as rc
    identity = "nightshift.loop.recap-nights"
    root = base / "nights"
    project = root / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    with _service(root) as (service, broker, launched, _laya):
        service.create({"id": "n-1", "prompt": "x", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
        service.start(["n-1"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("n-1")["runId"], "failed", "Permission denied"))
        recap = rc.build(service)
        _require(len(recap["nights"]) == 1 and recap["nights"][0]["attempts"] == 1, identity, "the recap carries the night rows")
        night = recap["nights"][0]
        text = recap["text"]
        _require("## Nights" in text, identity, "the text recap has a Nights section")
        section = text[text.index("## Nights"):]
        marker = chr(10) + "## "
        section = section[:section.index(marker)] if marker in section else section
        _require(night["nightId"] in section and "1 attempt" in section and rc._clock(night["firstActivity"]) in section and rc._clock(night["lastActivity"]) in section,
                 identity, "each night line names the night id, its attempts and when it first and last ran")
        _require("Nights" not in rc.build(service, {"since": "2100-01-01T00:00:00Z"})["text"], identity, "an empty window has no Nights section")
        return {"night": night["nightId"], "line": next(line for line in section.splitlines() if night["nightId"] in line)[:160]}


# ---------------------------------------------------------------- B5 / B24 / B22 (15 Oct): LAYA on needs_review, capacity ceiling, recap memory and seen

def _due_now(service, identity):
    with service.connect() as db:
        body = json.loads(db.execute("SELECT body FROM tasks WHERE id=?", (identity,)).fetchone()[0])
        body["resume"]["due"] = "2020-01-01T00:00:00Z"
        db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), identity))


def _spawned(launched, prefix):
    """Run the background jobs the board asked for whose name starts with ``prefix`` (the proof's threads run inline)."""
    ran = []
    for entry in [row for row in launched if row[0].startswith(prefix)]:
        launched.remove(entry)
        ran.append(entry[1](*entry[2]))
    return ran


def _capacity_budget(base):
    """B24: Night Shift's capacity resume is bounded per task by the shared capacity budget; past it the task is held,
    blocked with a reason naming the hold, its session kept, and the owner's Start resumes it with a fresh budget."""
    from . import nightshift_recap as rc
    from . import nightshift_resume as r
    from .model_capacity import capacity_budget
    identity = "nightshift.loop.capacity-budget"
    root = base / "capacity-budget"
    project = root / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_CAPACITY_WAIT_SECONDS")
    os.environ["NEYVIA_CAPACITY_WAIT_SECONDS"] = "100"  # first wait (60-72 s) fits, the second (120-144 s) does not
    try:
        with _service(root) as (service, broker, launched, _laya):
            _require(capacity_budget() == 100.0, identity, "the shared budget override is read")
            service.create({"id": "cb-1", "prompt": "Do the thing.", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
            service.start(["cb-1"])
            _run_launches(service, launched)
            first = service.get("cb-1")["runId"]
            session = broker.runs[first]["sessionId"]
            service.finish_run(broker.finish(first, "failed", "The selected model is at capacity."))
            waiting = service.get("cb-1")
            _require(waiting["status"] == "waiting" and waiting["armed"] and waiting["resume"]["due"] and not waiting["resume"]["held"]
                     and waiting["resume"]["budgetAttempts"] == 1 and "capacity:cb-1" in service.resources.timers, identity,
                     "inside the budget a capacity failure waits, armed, with a timer")
            _due_now(service, "cb-1")
            service.dispatch()
            _run_launches(service, launched)
            second = service.get("cb-1")["runId"]
            service.finish_run(broker.finish(second, "interrupted", "overloaded_error: server overloaded; retry later"))
            held = service.get("cb-1")
            hold = held["resume"]["held"] or {}
            _require(held["status"] == "blocked" and not held["armed"] and held["reason"].startswith(r.HOLD_PREFIX)
                     and "NEYVIA_CAPACITY_WAIT_SECONDS" in held["reason"] and "Start resumes it" in held["reason"]
                     and hold.get("reason") == "capacity_budget" and hold.get("budgetSeconds") == 100 and held["resume"]["sessionId"] == session
                     and held["resume"]["due"] is None, identity, "past the budget the task is held with a reason naming the hold, its session kept: "
                     + str(held.get("reason"))[:200])
            with service.connect() as db:
                _require(db.execute("SELECT COUNT(*) FROM locks").fetchone()[0] == 0, identity, "a held task holds no folder lock")
            _require("capacity:cb-1" not in service.resources.timers and r.blocked_until(held) is None, identity, "a held task has no wake-up timer")
            service.dispatch()
            _require(not [row for row in launched if row[0] == "nightshift-cb-1"], identity, "a held task is never relaunched on its own")
            recap = rc.build(service, {"since": "2000-01-01T00:00:00Z"})
            row = next(item for item in recap["needsYou"] if item["id"] == "cb-1")
            _require(row["kind"] == "capacity" and row["why"] == held["reason"] and recap["counts"]["capacityHeld"] == 1, identity,
                     "the recap lists the hold under needs-you with its reason")
            # the owner's Start resumes the same session, and the budget starts again from there
            service.start(["cb-1"])
            _require(_run_launches(service, launched) == ["cb-1"], identity, "the owner's Start relaunches the held task")
            last = broker.calls[-1]
            _require(last["kind"] == "send" and last["sessionId"] == session and r.CONTINUE_MESSAGE in last["message"], identity,
                     "the resume continues the same session instead of starting over")
            third = service.get("cb-1")["runId"]
            service.finish_run(broker.finish(third, "failed", "Model is at capacity"))
            again = service.get("cb-1")
            _require(again["status"] == "waiting" and again["armed"] and again["resume"]["budgetAttempts"] == 1 and again["resume"]["attempts"] == 3
                     and not again["resume"]["held"], identity, "after the owner's resume the budget and backoff restart; the retry count keeps growing")
            service.stop("cb-1")
            # each task has its own budget: a second task's first failure still waits
            service.create({"id": "cb-2", "prompt": "Other.", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
            service.start(["cb-2"])
            _run_launches(service, launched)
            service.finish_run(broker.finish(service.get("cb-2")["runId"], "failed", "Model is at capacity"))
            _require(service.get("cb-2")["status"] == "waiting", identity, "the budget is per task")
            return {"heldReason": held["reason"][:160], "budgetSeconds": hold.get("budgetSeconds"), "resumedSession": session}
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_CAPACITY_WAIT_SECONDS", None)
        else:
            os.environ["NEYVIA_CAPACITY_WAIT_SECONDS"] = previous


def _review_verdict(base):
    """B5: every needs_review item gets LAYA's verdict with its reason, stored on the task and shown in the recap; with a
    declared completion contract the verdict is advisory and never completes the task."""
    from . import nightshift_recap as rc
    from . import nightshift_review as rv
    identity = "nightshift.loop.review-laya-verdict"
    root = base / "review"
    project = root / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    laya = _Laya("needs_owner")
    with _service(root, laya) as (service, broker, launched, _laya):
        def attempt(task_id, report):
            service.create({"id": task_id, "title": "Write " + task_id, "prompt": "Write out/" + task_id + ".md saying DONE.", "folder": str(project),
                            "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write",
                            "completionEvidence": {"type": "file", "path": "out/" + task_id + ".md", "contains": "DONE"}})
            service.start([task_id])
            _run_launches(service, launched)
            run_id = service.get(task_id)["runId"]
            broker.items[broker.runs[run_id]["sessionId"]] = [{"kind": "assistant", "at": "2026-10-15T01:06:00Z", "data": {"text": report}}]
            service.finish_run(broker.finish(run_id, "completed"))
            return service.get(task_id)

        rejected = attempt("rv-1", "I could not write the file; the folder was read-only.")
        _require(rejected["status"] == "needs_review" and not rejected.get("laya") and laya.calls == 0, identity,
                 "the review itself is immediate; LAYA's reading follows in the background")
        _spawned(launched, "nightshift-review-")
        reviewed = service.get("rv-1")
        verdict = reviewed.get("laya") or {}
        _require(reviewed["status"] == "needs_review" and verdict.get("decision") == "needs_owner" and verdict.get("advisory") == "contract"
                 and "does not show that everything you asked for is done" in verdict.get("reason", "") and "The check of this task decides" in verdict["reason"]
                 and verdict.get("rejected", "").startswith("Completion evidence rejected") and laya.calls == 1, identity,
                 "a rejected contract's task gets LAYA's advisory verdict with its reason, stored on the task")
        laya.answers = ["verified"]
        claimed = attempt("rv-2", "Wrote it, all done.")
        _spawned(launched, "nightshift-review-")
        claimed = service.get("rv-2")
        _require(claimed["status"] == "needs_review" and claimed["laya"]["decision"] == "verified" and claimed["evidence"] is None, identity,
                 "even a LAYA 'verified' never completes a task whose declared contract rejected the result")
        _require(rv.attach(service, "rv-2") is None and laya.calls == 2, identity, "a verdict is attached once")
        recap = rc.build(service, {"since": "2000-01-01T00:00:00Z"})
        rows = {row["id"]: row for row in recap["needsYou"] if row["kind"] == "review"}
        _require(rows["rv-1"]["laya"]["decision"] == "needs_owner" and rows["rv-1"]["laya"]["reason"] == verdict["reason"]
                 and recap["counts"]["layaReviewed"] == 2, identity, "the recap's needs-you rows carry LAYA's verdict and reason")
        _require("LAYA: " + verdict["reason"] in recap["text"], identity, "the text recap shows LAYA's reason beside the item")
        return {"verdicts": [verdict["decision"], claimed["laya"]["decision"]], "reason": verdict["reason"][:120]}


def _recap_memory(base):
    """B5: the morning recap is written as a memory record (memory ledger public API) that later chats recall through
    memory.recall, in the owner's default scope and in the project the task worked in; one record per night."""
    from types import SimpleNamespace
    from . import nightshift_memory as nm
    from . import nightshift_recap as rc
    from .neyvia_memory_tools import agent_call
    identity = "nightshift.loop.recap-memory"
    root = base / "memory"
    project = root / "project"
    project.mkdir(parents=True, exist_ok=True)
    _git(project, "init", "-q")  # its own repository: memory scopes follow the repository, and the scratch root sits inside one
    # Repository-scoped memory lives in the task-memory store: keep it inside this case, never the host's own store.
    with mock.patch.dict(os.environ, {"NEYVIA_TASK_MEMORY_ROOT": str(root / "task-memory")}), _service(root) as (service, broker, launched, _laya):
        backend = service.backend
        from .ui_command_bus import UICommandBus
        UICommandBus(root).put("settings", {"otherCompanyModels": True})  # the later chats below do not say whose model reads
        _require(nm.remember(service, rc.build(service))["skipped"] == "Nothing ran in this night", identity, "an empty night writes nothing")
        service.create({"id": "mem-1", "title": "Repair the parquet loader", "prompt": "Fix it.", "folder": str(project), "owner": "Codex",
                        "harness": "codex", "permissionMode": "workspace-write", "completionEvidence": {"type": "file", "path": "loader.txt"}})
        service.start(["mem-1"])
        _run_launches(service, launched)
        run_id = service.get("mem-1")["runId"]
        broker.items[broker.runs[run_id]["sessionId"]] = [
            {"kind": "tool", "at": "2026-10-15T01:05:00Z", "data": {"name": "Edit", "input": json.dumps({"file_path": "src/loader.py"}), "status": "ok"}},
            {"kind": "assistant", "at": "2026-10-15T01:06:00Z", "data": {"text": "Fixed the loader."}}]
        (project / "loader.txt").write_text("fixed", encoding="utf-8")
        service.finish_run(broker.finish(run_id, "completed"))
        quiet = [row for row in launched if row[0] == "nightshift-recap-memory"]
        _require(service.get("mem-1")["status"] == "done" and quiet, identity, "the night going quiet asks for the recap to be kept in memory")
        written = _spawned(launched, "nightshift-recap-memory")[0]
        _require([row["op"] for row in written["written"]] == ["remembered", "remembered"] and written["written"][1]["project"] == str(project.resolve()),
                 identity, "one record in the owner's default scope and one in the task's project: " + json.dumps(written)[:300])

        def recall(intent, folder=None, **cues):
            return agent_call(backend, "Paul", "neyvia.memory.recall", {"situation": {"intent": intent, **cues}, "budget": 1024}, project=folder)

        later = recall("What did Night Shift do last night?")
        _require(written["written"][0]["id"] in later["section"] and "Repair the parquet loader" in later["section"]
                 and "1 done" in later["section"] and later["selected"][0]["id"] == written["written"][0]["id"], identity,
                 "a later chat's memory.recall returns the recap record: " + later["section"][:300])
        here = recall("anything about the loader", str(project), files=["src/loader.py"])
        _require(written["written"][1]["id"] in here["section"] and "in project" in here["section"], identity,
                 "a chat in the project recalls its own night by the files it edited")
        _require(not recall("bake a loaf of bread")["selected"], identity, "an unrelated situation does not recall it")
        again = nm.record_night(service)
        _require([row["op"] for row in again["written"]] == ["unchanged", "unchanged"], identity, "the same night is not written twice")
        service.create({"id": "mem-2", "title": "Second job", "prompt": "x", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
        service.start(["mem-2"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("mem-2")["runId"], "failed", "Permission denied"))
        seen = rc.request(service, {"op": "seen"})  # the owner's Got it keeps the night (now changed) in memory too
        ops = [row["op"] for row in seen["memory"]["written"]]
        _require(ops == ["corrected", "corrected"] and seen["memory"]["written"][0]["id"] == written["written"][0]["id"]
                 and seen["memory"]["written"][0]["revision"] == 2, identity, "a changed night corrects its record (revision 2), never duplicates it")
        from .cue_memory import CueMemoryStore, MemoryContext
        rows = CueMemoryStore(MemoryContext(root, "Paul", root)).snapshot(include_pending=True, limit=200)["memories"]
        _require(sum(1 for row in rows if row["key"].casefold().startswith("night shift recap")) == 1, identity, "one record per night in a scope")
        _require("Second job" in recall("night shift recap")["section"], identity, "recall returns the corrected record")
        service.backend = SimpleNamespace(root=root, username="")
        _require(nm.record_night(service)["skipped"].startswith("No PC owner"), identity, "without an owner nothing is written")
        service.backend = backend
        return {"key": written["key"], "records": [row["id"] for row in written["written"]], "recalled": later["selected"][0]["id"]}


HOME_PREDICATE = "const show = force || (recap.unseen && recap.counts && (recap.counts.tasks || recap.counts.suggestionsTaken || recap.counts.suggestionsHeld || recap.counts.rsiPromoted || recap.counts.rsiRolledBack));"


def _home_shows(recap, force=False):
    """NxNightRecap's own rule for showing the recap on the home screen (HOME_PREDICATE, checked against the file)."""
    counts = recap.get("counts") or {}
    return bool(force or (recap.get("unseen") and counts and (counts.get("tasks") or counts.get("suggestionsTaken") or counts.get("suggestionsHeld")
                                                         or counts.get("rsiPromoted") or counts.get("rsiRolledBack"))))


def _recap_seen(base):
    """B22: the owner's Got it is a persisted operation (neyvia.nightshift.recap_seen, artifact_write) and the desktop command;
    after it a reload (a fresh board on the same root) reports the recap seen and the home screen no longer shows it."""
    from types import SimpleNamespace
    from . import neyvia_nightshift as nn
    from . import nightshift as n
    from . import nightshift_recap as rc
    identity = "nightshift.loop.recap-seen"
    jsx = (REPO / "web/src/neyvia/next/NxNightRecap.jsx").read_text(encoding="utf-8")
    _require(HOME_PREDICATE in jsx and 'await nightshift("recap", { op: "seen", at: recap.until }); await load({ force: true });' in jsx, identity,
             "the home recap shows on that rule and its Got it calls the recap seen operation, then reloads")
    root = base / "seen"
    project = root / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    with _service(root) as (service, broker, launched, _laya):
        service.create({"id": "s-1", "prompt": "x", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
        service.start(["s-1"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("s-1")["runId"], "failed", "Permission denied"))
        before = rc.build(service)
        _require(before["unseen"] is True and before["seen"] is False and _home_shows(before), identity, "new activity shows the recap on home")
        _refused(identity, "a malformed at is refused", rc.request, service, {"op": "seen", "at": "yesterday-ish"})
        key = str(n.state_root(root))
        with n._lock:
            n._services[key] = service  # the tool and the desktop command reach this board as nightshift_for would
        try:
            workspace = SimpleNamespace(bus=SimpleNamespace(root=root), backend=service.backend)
            marked = nn.call(workspace, "nightshift.recap_seen", {"at": "2999-01-01T00:00:00Z"})
            _require(marked["seen"] is True and marked["seenAt"] <= rc.now() and marked["memory"]["written"], identity,
                     "the tool marks it seen (a future at is clamped to now) and keeps the night in memory")
            after = nn.handle_command(service.backend, "nightshift_recap_command", {"op": "read"})
        finally:
            with n._lock:
                n._services.pop(key, None)
        _require(after["seen"] is True and after["unseen"] is False and after["seenAt"] == marked["seenAt"] and not _home_shows(after), identity,
                 "the desktop read right after reports it seen; home no longer shows it")
        from .manual_check_proof import require
        checked = require("nightshift-loop", "overview", "recap-seen-recorded", after, results={"seen": marked}, tool="neyvia.nightshift.recap", args={},
                          misses=[before, {**after, "seenAt": "2000-01-01T00:00:00Z"}, {**after, "seen": False}, {**after, "unseen": True}])
    with _service(root) as (service, broker, launched, _laya):  # reload: a fresh board on the same root
        reloaded = rc.build(service)
        _require(reloaded["seenAt"] == marked["seenAt"] and reloaded["seen"] is True and not _home_shows(reloaded), identity,
                 "after a reload the recap is still seen and absent from home")
        _require(_home_shows(rc.build(service, {"scope": "latest-night"}), force=True), identity, "the Night Shift widget can still bring it back on purpose")
        service.create({"id": "s-2", "prompt": "y", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
        service.start(["s-2"])
        _run_launches(service, launched)
        service.finish_run(broker.finish(service.get("s-2")["runId"], "failed", "Permission denied"))
        fresh = rc.build(service)
        _require(fresh["unseen"] is True and fresh["seen"] is False and _home_shows(fresh), identity, "new activity after Got it shows it again")
        return {"seenAt": marked["seenAt"], "absentAfterReload": True, "backOnNewActivity": True, "manualCheck": checked}


# ---------------------------------------------------------------- entry

def _disk_floor(base):
    """The system's drive (C:, with the pagefile) or the task's own drive below the floor holds new work with a plain reason; the real
    dispatcher admits it again on its own once space is back. Free space is the one seam (nightshift_resources.free_bytes)."""
    from . import nightshift_resources as res
    identity = "nightshift.loop.disk-floor"
    root = base / "disk-floor"
    project = root / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    system, named = (str(res.system_drive()).rstrip("\\/").upper(),) * 2 if os.name == "nt" else ("/", "this computer's disk")
    free = {"system": 40 * 1024 ** 3, "work": 40 * 1024 ** 3}
    drive_of = lambda path: "system" if str(path).upper().startswith(system) else "work"  # noqa: E731
    real = res.free_bytes
    _require(real(root) > 0, identity, "the real free-space read answers for the scratch drive")
    with mock.patch.object(res, "free_bytes", lambda path: free[drive_of(path)]), _service(root) as (service, broker, launched, _laya):
        _require(res.DEFAULTS["minFreeGb"] == 15, identity, "the default floor is 15 GB")
        service.bus.put("nightshift.resources", {"holdAtPlanPercent": None, "minFreeGb": 15})  # _service turns the floor off for other cases
        policy = service.resources.policy()
        _require(policy["minFreeGb"] == 15, identity, "the floor in force is 15 GB")
        service.create({"id": "df-1", "prompt": "Do the thing.", "folder": str(project), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
        free["system"] = 9 * 1024 ** 3
        service.start(["df-1"])
        held = service.get("df-1")
        _require(_run_launches(service, launched) == [] and held["status"] == "waiting" and held["armed"], identity, "below the floor on the system's drive the task waits, armed, never launched")
        reason = held.get("reason") or ""
        _require(reason.startswith("Waiting for disk space: only 9.0 GB is free on " + named) and "15 GB" in reason
                 and "starts by itself" in reason, identity, "the reason says which drive, how much is free and the floor: " + reason[:200])
        _require("disk-recheck" in service.resources.timers, identity, "a recheck timer wakes the board, since nothing else would")
        with service.connect() as db:
            _require(db.execute("SELECT COUNT(*) FROM locks").fetchone()[0] == 0, identity, "a held task holds no folder lock")
        work = None
        if not str(project).upper().startswith(system):
            # The task's own drive counts too (C: fine, the work drive low).
            free.update(system=40 * 1024 ** 3, work=10 * 1024 ** 3)
            service.dispatch()
            work = service.get("df-1").get("reason") or ""
            _require(_run_launches(service, launched) == [] and work.startswith("Waiting for disk space: only 10.0 GB is free on " + project.anchor.rstrip("\\/")),
                     identity, "the task's own drive below the floor holds it too: " + work[:200])
            _require("where this task works" in work, identity, "the work drive's reason says why that drive counts: " + work[:200])
        free.update(system=40 * 1024 ** 3, work=40 * 1024 ** 3)
        service.dispatch()
        _require(_run_launches(service, launched) == ["df-1"] and service.get("df-1")["status"] == "running", identity,
                 "once space is back the same dispatcher admits it")
        service.finish_run(broker.finish(service.get("df-1")["runId"], "completed", "Done."))
        # The floor is the owner's: off (null) admits at any free space, a bad value is refused.
        service.resources.update({"minFreeGb": None})
        free["system"] = 1 * 1024 ** 3
        other = root / "project-2"
        (other / ".git").mkdir(parents=True, exist_ok=True)
        service.create({"id": "df-2", "prompt": "x", "folder": str(other), "owner": "Codex", "harness": "codex", "permissionMode": "workspace-write"})
        service.start(["df-2"])
        _require(_run_launches(service, launched) == ["df-2"], identity, "with the floor off a task starts even on a full drive")
        _refused(identity, "a floor that is not a positive whole number is refused", service.resources.update, {"minFreeGb": 0})
        _require(res.disk_hold({"folder": str(project)}, 15) is not None and res.disk_hold({"folder": str(project)}, None) is None, identity,
                 "disk_hold names the hold only when a floor is set and space is below it")
    return {"floorGb": 15, "reason": reason, "workDriveReason": work, "recheckSeconds": res.DISK_RECHECK_SECONDS}


UI_TRUTH_CONTRACT = "nightshift.truth.headless-ui"
UI_TRUTH_SCRIPT = r"""
import {chromium} from 'playwright';
import {mkdir,writeFile} from 'node:fs/promises';
const cfg=JSON.parse(process.env.NIGHTSHIFT_TRUTH_UI), shots=cfg.shots;
await mkdir(shots,{recursive:true});
const browser=await chromium.launch({headless:true});
const context=await browser.newContext({viewport:{width:1440,height:1100},reducedMotion:'reduce'});
const page=await context.newPage(), errors=[], requests=[];
page.on('pageerror',e=>errors.push(String(e)));
page.setDefaultTimeout(20000);
const assert=(ok,message)=>{if(!ok)throw Error(message)};
const fixture=async(op,args={})=>{const r=await fetch(cfg.backend+'/fixture',{method:'POST',headers:{'content-type':'application/json'},body:JSON.stringify({op,...args})});const data=await r.json();if(!data.ok)throw Error(data.error);return data.data;};
const dep='/@fs/'+cfg.repo.replaceAll('\\','/')+'/node_modules/.vite/deps/';
const nsSource=await(await fetch('http://127.0.0.1:1454/src/neyvia/next/NxNightShift.jsx')).text();
const bellSource=await(await fetch('http://127.0.0.1:1454/src/neyvia/next/NxNotifications.jsx')).text();
const storeUrl=nsSource.match(/from "([^"]+nxOsStore\.js[^"]*)"/)[1];
const noticeUrl=bellSource.match(/from "([^"]+nxNotifications\.js[^"]*)"/)[1];
const html=`<!doctype html><html><head><meta charset="utf-8"><title>Night Shift scoped proof</title><style>html,body{margin:0;background:#101820;color:#f3f6f8}#root{height:1050px}.nx{height:100%;display:flex;flex-direction:column;padding:16px;box-sizing:border-box}.proof-top{display:flex;justify-content:space-between;padding:8px 0 16px;font:14px system-ui}</style>
<script type="module">import RefreshRuntime from '/@react-refresh';RefreshRuntime.injectIntoGlobalHook(window);window.$RefreshReg$=()=>{};window.$RefreshSig$=()=>(type)=>type;window.__vite_plugin_react_preamble_installed__=true;</script>
<script type="module" src="/@vite/client"></script></head><body><div id="root"></div><script type="module">
import React from '${dep}react.js';import ReactDOM from '${dep}react-dom_client.js';const {createRoot}=ReactDOM;
import '/src/neyvia/next/nxTokens.css';import '/src/neyvia/next/nxThemes.css';import '/src/neyvia/next/nxShell.css';import '/src/neyvia/next/nxOs.css';import '/src/neyvia/next/nxMotion.css';import '/src/neyvia/next/nxIdentities.css';import '/src/neyvia/next/nxLook.css';import '/src/neyvia/next/nxTouch.css';
import {NxNightShift} from '/src/neyvia/next/NxNightShift.jsx';
import {NxNightRecap} from '/src/neyvia/next/NxNightRecap.jsx';
import {NxNotificationBell} from '/src/neyvia/next/NxNotifications.jsx';
import {syncAttention} from '${noticeUrl}';import {getOs} from '${storeUrl}';window.truthNotices=()=>getOs().notices;
window.truthSync=()=>syncAttention();
const recap=new URLSearchParams(location.search).has('recap');
createRoot(document.getElementById('root')).render(React.createElement('div',{className:'nx'},React.createElement('header',{className:'proof-top'},'Scoped scratch Night Shift — no real provider work',React.createElement(NxNotificationBell)),recap?React.createElement(NxNightRecap,{force:true}):React.createElement(NxNightShift,{folders:[{path:${JSON.stringify(cfg.root)},name:'Scoped proof folder'}]})));
</script></body></html>`;
await page.route('**/truth-ui*',route=>route.fulfill({contentType:'text/html',body:html}));
let closing=false;await page.route('**/api/**',async route=>{if(closing)return route.abort();try{const req=route.request(); assert(new URL(req.url()).host==='127.0.0.1:1454','Unexpected API host');const response=await route.fetch({url:cfg.backend+new URL(req.url()).pathname+new URL(req.url()).search});const body=await response.text();requests.push({request:req.postDataJSON(),path:new URL(req.url()).pathname,status:response.status(),response:JSON.parse(body)});await route.fulfill({response,body});}catch(error){if(!closing)throw error;}});
const shot=async name=>{const path=shots+'/'+name+'.png';await page.evaluate(()=>document.fonts.ready);await page.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));await page.screenshot({path,fullPage:true,animations:'disabled'});return path};
const report={contract:UI_TRUTH_CONTRACT,ok:false,checks:[],shots:[],limitations:['Production components served by Vite; intercepted APIs execute the new backend against an owned scratch root and a synthetic worker transcript; no real provider outcome or live service is claimed.']};
try{
 await page.goto('http://127.0.0.1:1454/truth-ui');
 const form=page.getByRole('form',{name:'What should be done next'});
 await form.getByRole('textbox',{name:'What should be done next'}).fill('Write result.txt with the exact text DONE.');
 await form.getByRole('button',{name:'When it starts'}).click();await page.getByRole('menu').getByText('When I press Start',{exact:true}).click();
 await form.getByRole('button',{name:'More choices'}).click();
 await form.getByLabel('Name',{exact:true}).fill('Observed UI output');await form.getByLabel('Short id, optional').fill('ui-output');
 await form.getByLabel('The file to check').fill('result.txt');await form.getByLabel('The words it should contain').fill('DONE');
 assert((await form.innerText()).includes('Your PC checks this'),'The box does not say who checks the result');
 report.shots.push(await shot('01-authored-done-when'));
 await form.getByRole('button',{name:'Add it',exact:true}).click();await page.locator('[data-ns-task="ui-output"]').waitFor();
 const openTask=async id=>page.locator(`[data-ns-task="${id}"] button`).first().click();
 await fixture('finish',{id:'ui-output'});await page.reload();await openTask('ui-output');
 await page.getByRole('button',{name:'Check it again',exact:true}).click();await page.getByRole('button',{name:'Check it now',exact:true}).click();
 await page.getByRole('alert').filter({hasText:'Evidence file does not exist'}).waitFor();
 report.shots.push(await shot('02-missing-outcome-rejected'));
 assert(!await page.getByRole('button',{name:'Agent run',exact:true}).count(),'Dead bare-run button is still offered');
 await fixture('write',{text:'DONE from the owned fixture'});await page.getByRole('button',{name:'Check it now',exact:true}).click();
 await page.getByText('Finished, and its check passed',{exact:true}).waitFor();report.shots.push(await shot('03-observed-check-passed'));
 const witness=requests.find(row=>row.request?.command==='nightshift_tick_command'&&row.response.ok);
 assert(witness?.request.payload.evidence.evidence.type==='file'&&witness.response.data.evidence.verified===true,'UI run did not submit and verify its nested outcome');
 report.checks.push({id:'ui-shaped-witness',ok:true,observed:witness});
 await fixture('prose');await page.reload();await openTask('ui-prose');
 const prose=await page.locator('.nx-page').innerText();assert(/Finished, not checked|the check didn't pass/.test(prose)&&!prose.includes('its check passed'),'A report nobody checked looks verified');
 const held=await fixture('state');assert(held.tasks.find(t=>t.id==='ui-dependent').status==='waiting','Prose released dependent');report.shots.push(await shot('04-prose-held-for-review'));
 report.checks.push({id:'prose-does-not-release',ok:true,observed:held.tasks});
 await fixture('mission-review');await page.reload();await page.getByRole('button',{name:'More for this list'}).waitFor();await page.waitForFunction(()=>Boolean(window.truthSync));await page.evaluate(()=>window.truthSync());const notice=await page.evaluate(()=>window.truthNotices().find(row=>row.id==='attention-catchup'));report.catchupNotices=await page.evaluate(()=>window.truthNotices());assert(notice&&notice.level==='warning'&&notice.message.includes('ready for review'),'Catch-up state: '+JSON.stringify(report.catchupNotices));report.checks.push({id:'review-catchup',ok:true,observed:notice});await page.getByRole('button',{name:/^Notifications/}).click();
 await page.locator('.nx-notification-row').filter({hasText:'Mission UI acceptance'}).getByText('Ready for review',{exact:true}).waitFor();report.shots.push(await shot('05-mission-review-not-done'));
 const missionRow=page.locator('.nx-notification-row').filter({hasText:'Mission UI acceptance'});assert(!(await missionRow.getAttribute('class')).includes('is-done'),'Review notice has success presentation');
 await fixture('mission-accept');await page.reload();await page.getByRole('button',{name:'More for this list'}).waitFor();await page.getByRole('button',{name:/^Notifications/}).click();await page.locator('.nx-notification-row').filter({hasText:'Mission UI acceptance'}).getByText('Accepted',{exact:true}).waitFor();report.shots.push(await shot('06-mission-accepted-after-review'));
 await fixture('retry');await page.reload();await page.getByRole('button',{name:'More for this list'}).waitFor();await page.getByRole('button',{name:/^Notifications/}).click();
 await page.waitForFunction(()=>[...document.querySelectorAll('.nx-notification-row')].filter(row=>row.textContent.includes('Retry UI task')).length===2);assert(await page.locator('.nx-notification-row').filter({hasText:'Retry UI task'}).count()===2,'Same-state retry disappeared from bell');report.shots.push(await shot('07-retry-delivered-twice'));
 await page.goto('http://127.0.0.1:1454/truth-ui?recap=1');await page.getByRole('region',{name:'Night Shift report: while you were away'}).waitFor();report.shots.push(await shot('08-recap-separates-report-and-check'));
 assert(errors.length===0,errors.join('\n'));report.ok=true;report.requests=requests;report.browserErrors=errors;
}finally{report.browserErrors=errors; report.requests=requests; if(!report.ok){report.failureText=await page.locator("body").innerText();report.shots.push(await shot("failure"));} await writeFile(shots+'/ui-receipt.json',JSON.stringify(report,null,2));closing=true;await context.close();await browser.close();}
console.log(JSON.stringify(report));
"""


def _headless_truth_ui(base):
    """A CL-owned mounted production journey. APIs are intercepted to this new backend, never 47881."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from urllib.parse import urlparse
    from .nightshift_summary import summary
    from .nightshift_recap import build
    from . import neyvia_missions as missions
    from .neyvia_notify import notifier
    root = runs_root() / "d16/nightshift-truth" / ('ui-' + uuid.uuid4().hex[:8])
    root.mkdir(parents=True)
    (root / '.git').mkdir()
    previous = os.environ.get('NEYVIA_UI_STATE_ROOT')
    os.environ['NEYVIA_UI_STATE_ROOT'] = str(root)
    try:
        with _service(root, _Laya('verified')) as (service, broker, launched, _laya):
            service.bus.put('settings', {'notifications': {'webPush': False, 'ntfyTopic': ''}})
            def finish(identity):
                service.start([identity]); _run_launches(service, launched)
                task = service.get(identity); run = broker.runs[task['runId']]
                broker.items[run['sessionId']] = [{'kind':'assistant','at':'2026-10-15T01:06:00Z','data':{'text':'Done: all requested work completed and verified.'}}]
                service.finish_run(broker.finish(run['runId'], 'completed'))
                return service.get(identity)
            def fixture(body):
                op=body['op']
                if op=='finish': return finish(body['id'])
                if op=='write': (root/'result.txt').write_text(body['text'],encoding='utf-8'); return {'written':True}
                if op=='state': return {'tasks':service.tasks()}
                if op=='prose':
                    args={'folder':str(root),'owner':'Codex','harness':'codex','prompt':'Produce a real output'}
                    service.create({**args,'id':'ui-prose','title':'Prose only result'})
                    service.create({**args,'id':'ui-dependent','title':'Wait for observed completion','needs':['ui-prose']})
                    service.start(['ui-dependent'])
                    return finish('ui-prose')
                if op=='mission-review':
                    missions.create(service, {'id':'ui-mission','goal':'Mission UI acceptance','folder':str(root),'tasks':[{'id':'output','owner':'Paul','prompt':'Review fixture output'}],'acceptanceChecks':['Owner review required']})
                    with service.connect() as db: db.execute("UPDATE missions SET status='running' WHERE id='ui-mission'")
                    return service.tick('ui-mission:output',{'type':'file','path':str(root/'result.txt')})
                if op=='mission-accept':
                    with service.connect() as db:
                        row=db.execute("SELECT body FROM missions WHERE id='ui-mission'").fetchone(); body=json.loads(row[0])
                        body['acceptanceChecks']=['neyvia.workspace.read(path:"result.txt") matches {type:"object" properties:{content:{const:"DONE from the owned fixture"}} required:["content"]}']
                        db.execute("UPDATE missions SET body=? WHERE id='ui-mission'",(json.dumps(body),))
                    return service.emit('ui-mission:output')
                if op=='retry':
                    service.create({'id':'ui-retry','title':'Retry UI task','folder':str(root),'owner':'Paul','prompt':'Review fixture'})
                    service.block('ui-retry','First result needs review');service.start(['ui-retry']);return service.block('ui-retry','Second result needs review')
                raise ValueError('Unknown owned fixture operation')
            class Handler(BaseHTTPRequestHandler):
                def log_message(self,*args): pass
                def do_GET(self): self.answer({})
                def do_POST(self): self.answer(json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or '{}'))
                def answer(self,body):
                    try:
                        path=urlparse(self.path).path
                        if path=='/fixture': data=fixture(body)
                        elif path=='/api/ui/attention': data=notifier(root).feed()
                        elif path=='/api/ui/mission-timeline':
                            from .mission_timeline import http
                            from urllib.parse import parse_qs
                            data=http(root,parse_qs(urlparse(self.path).query))
                        elif path=='/api/backend':
                            action=body['command'].removeprefix('nightshift_').removesuffix('_command')
                            args=body.get('payload') or {}
                            if not body['command'].startswith('nightshift_'): raise ValueError('Unowned command refused')
                            data=service.request(action,args,'GET' if action in {'summary','tasks','recap'} or action=='resources' and not args else 'POST')
                        else: raise ValueError('Unowned endpoint refused: '+path)
                        payload={'ok':True,'data':data}; status=200
                    except Exception as exc: payload={'ok':False,'error':str(exc)}; status=400
                    encoded=json.dumps(payload).encode();self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(encoded)));self.end_headers();self.wfile.write(encoded)
            from .proof_ports import proof_port
            port=proof_port(48461)
            server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            try:
                env={**os.environ,'NIGHTSHIFT_TRUTH_UI':json.dumps({'backend':f'http://127.0.0.1:{port}','repo':str(REPO),'root':str(root),'shots':str(Path(tempfile.gettempdir())/'neyvia-proof-shots/nightshift')})}
                script=UI_TRUTH_SCRIPT.replace('contract:UI_TRUTH_CONTRACT','contract:'+json.dumps(UI_TRUTH_CONTRACT))
                done=subprocess.run(['node','--input-type=module','-e',script],cwd=REPO,env=env,capture_output=True,text=True,encoding='utf-8',timeout=240,**__import__('grant_agent.subprocess_utils',fromlist=['hidden_windows_subprocess_kwargs']).hidden_windows_subprocess_kwargs())
                if done.returncode: raise ValueError(done.stderr[-5000:])
                return json.loads(done.stdout)
            finally: server.shutdown();server.server_close();thread.join(5)
    finally:
        if previous is None: os.environ.pop('NEYVIA_UI_STATE_ROOT',None)
        else: os.environ['NEYVIA_UI_STATE_ROOT']=previous
        shutil.rmtree(root,ignore_errors=True)  # each run makes one with a new name, in the person's own runs folder


TRUTH_CONTRACTS = ("nightshift.completion.observed-only", "nightshift.evidence.ui-payload", "nightshift.completion.authorable")


def _ui_payload(task, value=None, author=None):
    """Execute the served form's pure payload builder, rather than a Python imitation."""
    script = "import {completionPayload,authoredCompletion} from './web/src/neyvia/next/nxNightShiftModel.js'; let s=''; for await(const c of process.stdin)s+=c; const a=JSON.parse(s); console.log(JSON.stringify(a.author ? authoredCompletion(...a.author) : completionPayload(a.task,a.value)));"
    done = subprocess.run(["node", "--input-type=module", "-e", script], cwd=REPO, input=json.dumps({"task": task, "value": value or {}, "author": author}),
                          capture_output=True, text=True, timeout=30, **__import__("grant_agent.subprocess_utils", fromlist=["hidden_windows_subprocess_kwargs"]).hidden_windows_subprocess_kwargs())
    if done.returncode:
        raise ValueError(done.stderr[-2000:])
    return json.loads(done.stdout)


def _completion_truth(base):
    from . import nightshift_review as review
    from .nightshift_summary import summary
    from .nightshift_recap import build
    from .native_tools import NativeToolRegistry
    identity = TRUTH_CONTRACTS[0]
    root = base / "truth"
    project = base / "truth-output-outside-service"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    with _service(root, _Laya("verified")) as (service, broker, launched, _laya):
        args = {"folder": str(project), "owner": "Codex", "harness": "codex", "prompt": "Write result.txt saying DONE"}
        task = service.create({**args, "id": "asserted", "title": "Report only"})
        service.create({**args, "id": "dependent", "needs": ["asserted"]})
        service.start(["asserted", "dependent"])
        _run_launches(service, launched)
        task = service.get("asserted")
        run = broker.runs[task["runId"]]
        broker.items[run["sessionId"]] = [{"kind": "assistant", "at": "2026-10-15T01:06:00Z", "data": {"text": "Done: result created and verified."}}]
        service.finish_run(broker.finish(task["runId"], "completed"))
        asserted = service.get("asserted")
        _require(asserted["status"] == "needs_review" and asserted["laya"]["decision"] == "verified" and asserted["evidence"] is None
                 and service.get("dependent")["status"] == "waiting" and len(broker.calls) == 1, identity,
                 "NEGATIVE: confident report classification cannot complete work or launch a dependent")
        _refused(identity, "bare completed run must fail", service.tick, task["id"], {"type": "run", "runId": task["runId"]})
        _refused(identity, "forged LAYA evidence must fail", service.tick, task["id"], {"type": "run", "runId": task["runId"], "evidence": {"type": "laya", "verified": True}})
        _refused(identity, "unchecked owner checkbox must fail", service.tick, task["id"], _ui_payload(asserted, {"accepted": False, "note": "read"}))
        label_script = "import {evidenceView} from './web/src/neyvia/next/nxNightShiftModel.js'; import {checkedProofsEModel} from './web/src/neyvia/next/nxProofsEContracts.js'; const rows=[{type:'run',runId:'unknown'}, {type:'run',runId:'asserted',verified:true,verifiedBy:'laya',evidence:{type:'laya'}}, {type:'run',runId:'observed',verified:true,evidence:{type:'file'}}, {type:'command',command:'echo done',exitCode:0}];const views=rows.map(evidenceView);if(views[0].label!=='Outcome not verified'||!views[1].label.includes('not verified')||views[2].label!=='Observed completion check passed'||!views[3].label.includes('not verified'))throw Error('Unsupported success label');let caught=false;try{checkedProofsEModel('nightshift.evidenceView',[rows[0]],{kind:'run',label:'Agent run finished',detail:'unknown',sessionId:'',runId:'unknown'})}catch{caught=true}if(!caught)throw Error('Old success label escaped contract');console.log(JSON.stringify(views));"
        labels = subprocess.run(["node", "--input-type=module", "-e", label_script], cwd=REPO, capture_output=True, text=True, timeout=30,
                                **__import__("grant_agent.subprocess_utils", fromlist=["hidden_windows_subprocess_kwargs"]).hidden_windows_subprocess_kwargs())
        _require(labels.returncode == 0, identity, "old success wording must fail the actual runtime model contract: " + labels.stderr[-1000:])
        before = summary(service)
        _refused(identity, "worker cannot forge owner acceptance", service.tick, task["id"], {"type":"owner", "accepted":True, "note":"looks fine"})
        output = project / "result.txt"
        output.write_text("DONE", encoding="utf-8")
        check = _ui_payload({}, author=["file", "result.txt", "DONE"])
        declared = service.request("create", {**args, "id": "observed", "title": "Observed output", "completionEvidence": check}, "POST")
        _require("neyvia.workspace.read" in declared["completionEvidence"]["condition"] and str(output) in declared["completionEvidence"]["path"], TRUTH_CONTRACTS[2], "UI authoring binds the existing read-only CL observer and exact expected text")
        service.create({**args, "id": "observed-dependent", "needs": ["observed"]})
        service.start(["observed", "observed-dependent"])
        _run_launches(service, launched)
        declared = service.get("observed")
        run = broker.runs[declared["runId"]]
        broker.items[run["sessionId"]] = [{"kind": "assistant", "at": "2026-10-15T01:06:00Z", "data": {"text": "Done: wrote output"}}]
        service.finish_run(broker.finish(run["runId"], "completed"))
        _require(service.get("observed")["status"] == "needs_review", identity, "NEGATIVE: an unchanged old output cannot pass")
        payload = _ui_payload(service.get("observed"))
        blocked_payload = _ui_payload({**service.get("observed"), "status": "blocked"})
        _require(blocked_payload["type"] == "file", TRUTH_CONTRACTS[1], "a failed or stopped run offers the declared outcome check without claiming transport success")
        _require(payload["type"] == "run" and payload["evidence"]["type"] == "file", TRUTH_CONTRACTS[1], "served Agent run payload includes the real declared witness")
        output.write_text("WRONG", encoding="utf-8")
        _refused(identity, "changed but wrong output must fail", service.tick, "observed", payload)
        output.write_text("DONE and newly observed", encoding="utf-8")
        with mock.patch.object(NativeToolRegistry, "call", return_value={"ok": False, "error": "observer unavailable"}):
            _refused(identity, "an unavailable observer cannot pass", service.tick, "observed", payload)
        _refused(identity, "owner cannot bypass the authored check", service.tick, "observed", {"type": "owner", "accepted": True, "note": "looks fine"})
        done = service.request("tick", {"id": "observed", "evidence": payload}, "POST")
        _require(done["status"] == "done" and done["evidence"]["evidence"]["observations"] and done["evidence"]["verified"], identity,
                 "fresh real read-only CL observation accepts changed bytes in the authored task folder, including outside the service root")
        _require(service.get("observed-dependent")["status"] == "running", identity, "only the observed outcome releases its dependent")
        recap = build(service, {"since": "2000-01-01T00:00:00Z"})
        _require(recap["counts"]["verified"] == 1 and recap["counts"]["layaAccepted"] == 0, identity, "owner acceptance and report classification do not inflate observed verification")
        return {"negativeCasesCaught": ["prose-only-success", "dependent-released-by-prose", "bare-run", "forged-laya", "unchecked-owner", "unchanged-output", "wrong-output", "unavailable-observer", "owner-bypass"],
                "authoredCheck": declared["completionEvidence"], "uiPayload": payload, "observed": done["evidence"], "summaryBefore": before, "summaryAfter": summary(service), "recap": recap}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-nightshift-loop-")) / ("loop-" + uuid.uuid4().hex[:6])).resolve()
    base.mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    cases = []
    try:
        for name, contract, fn in (("capacity", "nightshift.loop.capacity-resume", lambda: _with_root(base / "capacity", _capacity, base)),
                                   ("contracts", "nightshift.loop.contracts-evidence", lambda: _with_root(base / "contracts", _contracts_evidence, base)),
                                   ("repair", "nightshift.loop.repair-task", lambda: _with_root(base / "repair", _repair_task, base)),
                                   ("recap", "nightshift.loop.recap", lambda: _with_root(base / "recap", _recap, base)),
                                   ("hold-visible", "nightshift.loop.hold-visible", _hold_visible),
                                   ("shared-reads", "nightshift.reads.shared", _shared_reads),
                                   ("observe", "rsi.loop.observe-propose", lambda: _with_root(base / "observe", _observe_propose, base)),
                                   ("loop", "rsi.loop.isolated-build-promote-watch", lambda: _with_root(base / "loop", _build_promote_watch, base)),
                                   ("decide", "rsi.loop.laya-decides-and-learns", lambda: _with_root(base / "decide", _laya_decides, base)),
                                   ("recap-nights", "nightshift.loop.recap-nights", lambda: _with_root(base / "nights", _recap_nights, base)),
                                   ("tool", "rsi.tool.created-from-gap", lambda: _with_root(base / "tool", _tool_from_gap, base)),
                                   ("store", "rsi.store.private-listing-owner-publish", lambda: _with_root(base / "tool", _store_listing, base)),
                                   ("history", "rsi.loop.history-card", lambda: _with_root(base / "tool", _history_card, base)),
                                   ("manual-checks", "nightshift.loop.manual-checks", lambda: _with_root(base / "manual-checks", _manual_checks, base)),
                                   ("capacity-budget", "nightshift.loop.capacity-budget", lambda: _with_root(base / "capacity-budget", _capacity_budget, base)),
                                   ("review", "nightshift.loop.review-laya-verdict", lambda: _with_root(base / "review", _review_verdict, base)),
                                   ("recap-memory", "nightshift.loop.recap-memory", lambda: _with_root(base / "memory", _recap_memory, base)),
                                   ("recap-seen", "nightshift.loop.recap-seen", lambda: _with_root(base / "seen", _recap_seen, base)),
                                   ("disk-floor", "nightshift.loop.disk-floor", lambda: _with_root(base / "disk-floor", _disk_floor, base))):
            if wants(contract):
                cases.append({"id": "nightshift-loop." + name, "contracts": [contract], "ok": True, "observed": fn()})
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    if wants(UI_TRUTH_CONTRACT):
        case = {"id": UI_TRUTH_CONTRACT, "contracts": [UI_TRUTH_CONTRACT]}
        try:
            cases.append({**case, "ok": True, "observed": _headless_truth_ui(base)})
        except Exception as exc:  # noqa: BLE001 - a missing test browser sets aside this contract only, never the ones after it
            cases.append({**case, "ok": False, "error": f"{type(exc).__name__}: {exc}"[:4000]})
    if any(wants(contract) for contract in TRUTH_CONTRACTS):
        try:
            observed = _with_root(base / "truth", _completion_truth, base)
            cases.append({"id": "nightshift-completion-truth", "contracts": list(TRUTH_CONTRACTS), "ok": True, "observed": observed})
        finally:
            if previous is None:
                os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
            else:
                os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]})}


def _with_root(root, fn, base):
    root.mkdir(parents=True, exist_ok=True)
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    return fn(base)
