"""Advisory reading of worker reports. Classification never observes or verifies the outcome."""
from __future__ import annotations

import hashlib
import json

from .ui_command_bus import now

LAYA_TASK = "nightshift-review"
OPTIONS = ["verified", "needs_owner"]
# "verified" is the legacy classifier token, never an outcome-verification flag.
QUESTION = ("Read this Night Shift worker's own report and list of filenames against its brief. "
            "You have no file contents or outcome observations. This is advisory report classification only. "
            "Answer verified if the report claims the full brief is done, otherwise needs_owner. "
            "The token verified does not verify the work or release dependent tasks.")
TIMEOUT_S = 8
REPORT_CHARS = 1200  # the end of the report; about what the larger LAYA model reads beside the question
BRIEF_CHARS = 1500


def report(service, task) -> dict:
    """The worker's report from the saved transcript of the task's run: last words and edited files."""
    from .nightshift_recap import _files_and_last, _transcript
    run, items = _transcript(service, task.get("runId")) if task.get("runId") else (None, [])
    files, total, last = _files_and_last(items) if items else ([], 0, "")
    text = str(last or "").strip()
    return {"runId": task.get("runId"), "sessionId": (run or {}).get("sessionId"), "lastMessage": text[-REPORT_CHARS:],
            "files": files, "filesTotal": total, "sha256": hashlib.sha256(text.encode("utf-8")).hexdigest() if text else None}


def context(task, worker, rejected=None) -> dict:
    """What LAYA sees: the report, the brief (the stored prompt), and why it needs review when a contract rejected it.

    LAYA gets the fields sorted by name and may read only the beginning, so the numbers keep the report first."""
    observation = {"1_report": worker.get("lastMessage") or "", "2_brief": str(task.get("prompt") or "")[:BRIEF_CHARS],
                   "3_title": str(task.get("title") or "")[:200], "files": list(worker.get("files") or [])[:12],
                   "completionContract": (task.get("completionEvidence") or {}).get("type")}
    if rejected:
        observation["rejected"] = str(rejected)[:400]
    while len(json.dumps(observation, ensure_ascii=False)) > 7000 and len(observation["2_brief"]) > 200:
        observation["2_brief"] = observation["2_brief"][:len(observation["2_brief"]) // 2]  # LAYA's encoder reads at most 8192 characters
    return observation


def _reason(why, advisory):
    """What the task's own report says, in the words of the person reading the list (who said it and how sure it was stay
    in ``route`` and ``confidence``)."""
    text = {"verified": "Its report says everything you asked for is done. Nobody checked the result itself.",
            "needs_owner": "Its report does not show that everything you asked for is done.",
            "unsure": "Its report does not say clearly whether everything you asked for is done.",
            "unavailable": "Neyvia could not read its report. Open its chat to see what it did.",
            "no-report": "It left no report. Open its chat to see what it did."}[why]
    return text + (" The check of this task decides whether it counts as done." if advisory == "contract" else "")


def verdict(service, task, *, rejected=None, advisory=None, decide=None) -> dict:
    """LAYA's verdict on one task's report. ``decide`` replaces the triage call (proofs pass a stub; never a model).
    ``advisory`` ("contract" or "owner") marks a verdict that cannot complete the task, and says who decides."""
    worker = report(service, task)
    if not worker["lastMessage"]:
        why, route, confidence, decision = "no-report", None, None, None
    else:
        try:
            if decide is not None:
                answer = decide(task, worker)
            else:
                from . import laya_service
                answer = laya_service.triage(service.root, LAYA_TASK, QUESTION, OPTIONS, context=context(task, worker, rejected),
                                             path="nightshift.review", timeout_s=TIMEOUT_S)
        except Exception as exc:  # noqa: BLE001 - LAYA never stops the board; it just doesn't decide
            answer = {"route": "unavailable", "decision": None, "confidence": None, "reason": type(exc).__name__}
        route, decision, confidence = answer.get("route"), answer.get("decision"), answer.get("confidence")
        why = (decision if route == "laya" and decision in OPTIONS else "unsure" if route == "escalate" else "unavailable")
    confidence = round(float(confidence), 4) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None
    return {"decision": "verified" if why == "verified" else "needs_owner", "why": why, "route": route, "confidence": confidence,
            "reason": _reason(why, advisory), "advisory": advisory, "at": now(),
            "report": {key: worker[key] for key in ("runId", "sessionId", "sha256", "files", "filesTotal")},
            "rejected": str(rejected)[:300] if rejected else None}


def presort(service, task, run, *, decide=None) -> dict:
    """A completed run of a task without a completion contract: LAYA pre-sorts the report (see the module text)."""
    return verdict(service, {**task, "runId": run.get("runId") or task.get("runId")}, advisory="owner", decide=decide)


def evidence(task, run, laya) -> dict:
    """A report classification is an assertion, never an outcome witness."""
    return {"type": "report", "runId": run.get("runId"), "verified": False,
            "basis": "worker-report", "asserted": laya.get("decision") == "verified", "review": laya}


def store(service, identity, laya) -> dict | None:
    """Save the verdict on the task (body field ``laya``) when it still needs review; the reason stays the task's own."""
    with service.lock:
        task = service.get(identity)
        if not task or task["status"] != "needs_review":
            return None
        body = {key: value for key, value in task.items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt"}}
        body["laya"] = laya
        with service.connect() as db:
            db.execute("UPDATE tasks SET body=? WHERE id=? AND status='needs_review'", (json.dumps(body), identity))
        return service.emit(identity)


def attach(service, identity, *, decide=None) -> dict | None:
    """Advisory verdict for a needs_review task that has none yet (spawned by ``NightShift.needs_review``)."""
    task = service.get(identity)
    if not task or task["status"] != "needs_review" or task.get("laya"):
        return None
    laya = verdict(service, task, rejected=task.get("reason"), advisory="contract" if task.get("completionEvidence") else "owner", decide=decide)
    return store(service, identity, laya)
