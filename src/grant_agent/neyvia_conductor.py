"""Goal planning and frozen routed DAGs on the existing detached Harness workers.

The web process only admits/reads/controls jobs. The leased worker owns each
connected turn, so restarting the web process cannot resend its side effects.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import time
from pathlib import Path

from .harness_jobs import HarnessJobStore, _atomic_write_json, _exclusive_job_lock, _read_job_payload, _utc_now
from .ui_command_bus import bus_for

COMMANDS = frozenset("conductor_" + op + "_command" for op in ("plan", "get", "list", "control", "review"))
MUTATIONS = COMMANDS - {"conductor_get_command", "conductor_list_command"}
TEXT = {"type": "string", "minLength": 1}
NOTE_LIMIT = 4000  # what a person writes when they send work back
DEFINITIONS = [
    ("conductor.plan", "Plan a goal into a frozen routed task tree in a detached job; execution waits for Start.",
     {"requestId": TEXT, "goal": TEXT, "folder": TEXT, "acceptanceChecks": {"type": "array", "minItems": 1, "items": TEXT},
      "maxRuntimeSeconds": {"type": "integer", "minimum": 30, "maximum": 86400}}, ["requestId", "goal", "folder", "acceptanceChecks"]),
    ("conductor.get", "Read the saved task tree, active run IDs and verification receipts, including after app restart.", {"id": TEXT}, ["id"]),
    ("conductor.list", "Page durable conductor jobs, including interrupted jobs with saved evidence.",
     {"limit": {"type": "integer", "minimum": 1, "maximum": 100}, "offset": {"type": "integer", "minimum": 0}}, []),
    ("conductor.control", "Start the reviewed plan, pause after the current turn, resume pending work, or stop the owned worker tree.",
     {"id": TEXT, "action": {"type": "string", "enum": ["start", "pause", "resume", "stop"]}}, ["id", "action"]),
]


def _conductor_job(store, identity, broker=None):
    from .connected_sessions.registry import ConnectedError
    try:
        job = store.load(identity)
    except KeyError as exc:
        raise ConnectedError("job_not_found", "That conductor job was not found", 404) from exc
    if not job.get("request", {}).get("conductor"):
        raise ValueError("That job is not a conductor job")
    return _settled(store, job, broker)


_ENDED = {"interrupted": "interrupted", "cancelled": "stopped", "failed": "failed"}


def _settled(store, job, broker=None):
    """A job whose worker is gone, with its tree in the same state. Only the worker saves the tree: one that was killed or
    stopped left its phase and its step 'running' there. Nothing goes on by itself, since that step may be half done."""
    if job.get("status") not in _ENDED or (job.get("conductor") or {}).get("phase") in {None, "completed", *_ENDED.values()}:
        return job
    path, agent = store.job_path(job["id"]), None
    with _exclusive_job_lock(path):
        saved, left = _read_job_payload(path, job["id"]), path.stat()
        state = saved.get("conductor") or {}
        if saved.get("status") not in _ENDED or state.get("phase") in {None, "completed", *_ENDED.values()}:
            return saved
        at = next(((number, task) for number, task in enumerate(state.get("tasks") or [], 1) if task.get("status") == "running"), None)
        if saved["status"] == "interrupted":
            saved["error"] = ("This PC or Neyvia stopped " + (f"while step {at[0]} ({at[1].get('title')}) was being worked on, so that step may be half "
                              "done. " if at else "before the plan was made. " if not state.get("tasks") else "after the plan was made and before the first "
                              "step began. " if all(task.get("status") == "waiting" for task in state["tasks"]) else "between two steps. ") +
                              "What was finished is kept, and nothing goes on by itself. Look at what is in the folder, then ask for the rest again.")
        state["phase"] = _ENDED[saved["status"]]
        if at:
            at[1].update(status="stopped" if saved["status"] == "cancelled" else "failed", pendingRequest=None,
                         **({} if saved["status"] == "cancelled" else {"error": saved.get("error")}))
        if (state.get("activeRun") or {}).get("state") in {"queued", "running", "waiting_approval", "waiting_input"}:
            state["activeRun"].update(state="interrupted", pendingRequest=None)
            agent = state["activeRun"].get("runId")
        _atomic_write_json(path, saved)
        os.utime(path, ns=(left.st_atime_ns, left.st_mtime_ns))  # it ended then, not now
    if agent and broker is not None:  # this says that nothing goes on, so the agent of that step ends too
        threading.Thread(target=broker.end_left_turn, args=(agent,), daemon=True, name="conductor-end-" + job["id"][-8:]).start()
    return store.load(job["id"], reconcile=False)


def call(service, name, args):
    if name == "conductor.review":
        raise ValueError("Only the person decides what was held for their review, in Neyvia's own window")
    return request(service.bus.root, name.removeprefix("conductor."), args, getattr(service, "backend", None))


def handle_command(backend, command, body):
    from .connected_sessions.registry import ConnectedError
    try:
        return request(backend.root, command.removeprefix("conductor_").removesuffix("_command"), body, backend)
    except ValueError as exc:
        raise ConnectedError("invalid_request", str(exc), 400) from exc
    except FileNotFoundError as exc:
        raise ConnectedError("job_not_found", "That conductor job was not found", 404) from exc


def _job_of(run_id):
    """The goal a turn belongs to; None for any other turn."""
    match = re.match(r"^(harness-job-conductor-[a-f0-9]{32})-", str(run_id or ""))
    return match[1] if match else None


def helper_stopped(root, run_id):
    """Whether the person stopped this helper or its whole goal, or the goal ended: known from the saved goal before the
    helper's own program has heard of it. False for a turn that belongs to no goal."""
    identity = _job_of(run_id)
    if identity is None:
        return False
    try:
        job = HarnessJobStore(root).load(identity, reconcile=False)
    except (KeyError, OSError, RuntimeError, ValueError):
        return True  # a helper of a goal that is not there works for nobody
    return job.get("status") != "running" or any(
        entry["message"]["command"] == "connected_session_stop_command" and entry["message"]["runId"] == run_id
        for entry in (job.get("conductorMessages") or {}).values())


def control_turn(root, command, body):
    """Deliver standard connected controls to the worker that owns this turn.

    Returns None for ordinary chat runs; those retain their existing broker path.
    """
    run_id = str(body.get("runId") or "")
    identity = _job_of(run_id)
    if identity is None or command not in {"connected_session_answer_command", "connected_session_stop_command"}:
        return None
    store = HarnessJobStore(root)
    _conductor_job(store, identity)
    path = store.job_path(identity)
    with _exclusive_job_lock(path):
        job = _read_job_payload(path, identity)
        active = job.get("conductor", {}).get("activeRun") or {}
        if job["status"] != "running" or active.get("runId") != run_id or active.get("state") not in {"queued", "running", "waiting_approval", "waiting_input"}:
            raise ValueError("This conductor turn is no longer active")
        key = str(body.get("requestId") or "stop")
        messages = job.setdefault("conductorMessages", {})
        message_key = hashlib.sha256((run_id + ":" + key).encode()).hexdigest()
        message = {"command": command, "runId": run_id, "requestId": key, "response": body.get("response")}
        if message_key in messages:
            if messages[message_key]["message"] != message:
                raise ValueError("This turn control ID already represents another response")
        else:
            if command == "connected_session_answer_command" and (active.get("pendingRequest") or {}).get("requestId") != key:
                raise ValueError("This approval is no longer pending")
            messages[message_key] = {"message": message, "status": "queued"}
            _atomic_write_json(path, job)
    return {**active, "queued": True}


def request(root, operation, args, backend=None):
    from .connected_sessions.registry import ConnectedError
    from .connected_sessions.broker import loaded_broker
    store, broker = HarnessJobStore(root), loaded_broker(root)
    if operation == "get":
        return {"ok": True, "job": _conductor_job(store, args.get("id"), broker)}
    if operation == "list":
        limit, offset = args.get("limit", 25), args.get("offset", 0)
        if type(limit) is not int or not 1 <= limit <= 100 or type(offset) is not int or offset < 0:
            raise ValueError("Use limit 1–100 and offset >= 0")
        rows = [_settled(store, row, broker) for row in store.list(limit=100) if row.get("request", {}).get("conductor")]
        next_offset = offset + limit if offset + limit < len(rows) else None
        return {"ok": True, "jobs": rows[offset:offset + limit], "total": len(rows), "offset": offset,
                "limit": limit, "nextOffset": next_offset}
    if operation == "plan":
        from .neyvia_workspace_tools import WorkspaceTools
        goal, checks, identity = args.get("goal"), args.get("acceptanceChecks"), args.get("requestId")
        if not isinstance(goal, str) or not goal.strip() or len(goal) > 50000:
            raise ValueError("Supply a goal of 1–50000 characters")
        if not isinstance(identity, str) or not 1 <= len(identity) <= 200:
            raise ValueError("Supply a stable requestId")
        if not isinstance(checks, list) or not 1 <= len(checks) <= 30 or not all(isinstance(c, str) and c.strip() for c in checks):
            raise ValueError("Supply explicit acceptanceChecks")
        if not isinstance(args.get("folder"), str) or not args["folder"]:
            raise ValueError("Choose an existing working folder")
        folder = WorkspaceTools.safe_path(args["folder"])
        if not folder.is_dir():
            raise ValueError("Choose an existing working folder")
        budget = args.get("maxRuntimeSeconds", 1800)
        if type(budget) is not int or not 30 <= budget <= 86400:
            raise ValueError("maxRuntimeSeconds must be 30–86400")
        job_id = "harness-job-conductor-" + hashlib.sha256(identity.encode()).hexdigest()[:32]
        from .native_spawn_contracts import spawn_parent
        intent = {"goal": goal.strip(), "folder": str(folder), "acceptanceChecks": checks, "maxRuntimeSeconds": budget,
                  "parentSessionId": spawn_parent()}
        # A replay uses the saved routes, even when settings have changed since admission.
        if store.job_path(job_id).is_file():
            old = _conductor_job(store, job_id, broker)
            previous = old["request"]["intent"]
            if any(previous.get(key) != value for key, value in intent.items()
                   if key != "parentSessionId" or key in previous):
                raise ConnectedError("request_id_conflict", "requestId already represents different intent", 409)
            return {"ok": True, "job": old, "replayed": True}
        if going := _still_at_work(store, intent, broker):
            return {"ok": True, "job": going, "joined": True}
        from .neyvia_runtime import routing_profiles
        profiles = routing_profiles(root, backend)
        from .neyvia_runtime import enforce
        from .connected_sessions.broker import ConnectedBroker
        routes = {key: dict(value) for key, value in profiles.items() if key in {"planner", "executor", "verifier", "classifier"}}
        for route in routes.values():
            enforce(root, route["app"], ConnectedBroker._turn_options(route))
        from .chat_sharing import asking_chat
        intent["askedFor"] = asking_chat(root).get("session_id") or ""
        saved = {"conductor": True, "intent": intent, "routes": routes, "message": goal.strip(),
                 "workspacePath": str(folder), "harnessId": routes["planner"]["app"], "maxRuntimeSeconds": budget}
        store.create(saved, job_id=job_id)
        # Serialize the queued -> running transition so simultaneous identical requests attach.
        try:
            store.start(job_id)
        except RuntimeError:
            if store.load(job_id)["status"] == "queued":
                raise
        return {"ok": True, "job": store.load(job_id)}
    if operation == "control":
        identity, action = args.get("id"), args.get("action")
        job = _conductor_job(store, identity, broker)
        if action not in {"start", "pause", "resume", "stop"}:
            raise ValueError("Use start, pause, resume or stop")
        if action == "stop":
            store.cancel(identity)
            _record_control(store, identity, action)
            return {"ok": True, "job": _conductor_job(store, identity, broker)}
        path = store.job_path(identity)
        with _exclusive_job_lock(path):
            job = _read_job_payload(path, identity)
            phase = job.get("conductor", {}).get("phase")
            if job["status"] != "running":
                raise ConnectedError("run_not_active", "This worker is not running; inspect saved receipts before any new attempt", 409)
            if action in {"start", "resume"} and phase not in {"ready", "paused", "running"}:
                raise ValueError("Wait for the saved plan before starting")
            job["conductorControl"] = {"approved": action in {"start", "resume"} or job.get("conductorControl", {}).get("approved", False),
                                       "paused": action == "pause"}
            _stamp_control(job, action)
            _atomic_write_json(path, job)
        return {"ok": True, "job": store.load(identity)}
    if operation == "review":
        return _review(store, args)
    raise ValueError("Unknown conductor operation")


def _still_at_work(store, intent, broker):
    """The same goal in the same folder while its helpers still work: that work, instead of a second one beside it. Refused
    while a helper of work that ended there is still busy and cannot be stopped."""
    from .connected_sessions.registry import ConnectedError
    for row in store.list(limit=100):
        earlier = (row.get("request") or {}).get("intent") or {}
        if not (row.get("request") or {}).get("conductor") or earlier.get("folder") != intent["folder"]:
            continue
        row = _settled(store, row, broker)
        if row.get("status") in {"queued", "running"} and all(earlier.get(key) == intent[key] for key in ("goal", "acceptanceChecks")):
            return row
        agent = ((row.get("conductor") or {}).get("activeRun") or {})
        if (row.get("status") in _ENDED and broker is not None and agent.get("runId") and agent.get("state") not in {"completed", "failed"}
                and not broker.end_left_turn(agent["runId"])):
            raise ConnectedError("still_working", "A helper from the earlier try is still working in this folder and could not be stopped, so "
                                 "nothing new was started. Stop it in its own chat or restart the computer, then try again.", 409)
    return None


def _review(store, args):
    """The person's answer to work held for their review: accept it as it is, or send it back with what must change.

    Accepting never turns an unconfirmed check into a confirmed one: the check rows stay as they were and the task says who
    accepted it. The saved tree then goes on in a new worker, with the time that was left when the job stopped for the
    person (their thinking time is not counted), or with the plan's whole time limit again when they say ``moreTime``."""
    from .connected_sessions.registry import ConnectedError
    identity, action, note, more = args.get("id"), args.get("action"), args.get("note") or "", args.get("moreTime", False)
    if action not in {"accept", "send_back"}:
        raise ValueError("Use accept or send_back")
    if not isinstance(note, str) or len(note) > NOTE_LIMIT:
        raise ValueError(f"Write a note of at most {NOTE_LIMIT} characters")
    note = note.strip()
    if action == "send_back" and not note:
        raise ValueError("Write what must change, so the helper knows what to do")
    if not isinstance(more, bool):
        raise ValueError("moreTime must be true or false")
    _conductor_job(store, identity)
    path = store.job_path(identity)
    with _exclusive_job_lock(path):
        before = _read_job_payload(path, identity)
        job = json.loads(json.dumps(before))
        state = job.get("conductor") or {}
        held = next((task for task in state.get("tasks") or [] if task["status"] == "needs_review"), None)
        if job["status"] != "blocked" or state.get("phase") != "needs_review" or held is None:
            raise ConnectedError("nothing_to_review", "Nothing in this work waits for your review now", 409)
        final, named = held is state["tasks"][-1], args.get("task")
        entry = {"action": action, "task": held["id"], "note": note, "at": _now(),
                 "reason": (state.get("review") or {}).get("reason") or "; ".join((held.get("handin") or {}).get("reasons") or [])}
        if action == "accept":
            if named not in {None, held["id"]}:
                raise ConnectedError("nothing_to_review", "Another step waits for your review now", 409)
            held.update(status="completed", acceptedByPerson=entry)
            if held.get("handin"):
                held["handin"]["status"] = "accepted_by_person"
        else:
            redo = held
            if final:  # the check of the whole goal cannot be redone by itself: a helper changes the work, then it runs again
                work = [task for task in state["tasks"][:-1] if named in {None, held["id"], task["id"]}]
                if not work:
                    raise ValueError("Name one of the helpers of this work")
                redo = work[-1]
                held["status"] = "waiting"
            elif named not in {None, held["id"]}:
                raise ConnectedError("nothing_to_review", "Another step waits for your review now", 409)
            entry["redo"] = redo["id"]
            redo.pop("acceptedByPerson", None)
            # A held hand-in is measured from where its first attempt began; an accepted one starts from the work as it is.
            redo.update(status="waiting", sentBack={"note": note, "at": entry["at"], "keepScope": redo is held})
            for task in {redo["id"]: redo, held["id"]: held}.values():
                task["round"] = int(task.get("round") or 1) + 1
        state["reviews"] = [*(state.get("reviews") or []), entry]
        state.pop("review", None)
        _stamp_control(job, action)
        if all(task["status"] == "completed" for task in state["tasks"]):
            state["phase"] = "completed"
            job.update(status="completed", error="", finishedAt=_utc_now(), updatedAt=_utc_now(),
                       result={"status": "completed", "conductor": state})
            _atomic_write_json(path, job)
            relaunch = False
        else:
            _give_time_left(job, more)
            state["phase"] = "running"
            job["conductorControl"] = {"approved": True, "paused": False}
            for key in ("result", "executionQueue", "executionCapacity", "executionStartedAt", "executionFinishedAt",
                        "finishedAt", "blockedAt", "workerCommand"):
                job.pop(key, None)
            job.update(status="queued", pid=None, error="", updatedAt=_utc_now())
            _atomic_write_json(path, job)
            relaunch = True
    if relaunch:
        try:
            store.start(identity)
        except RuntimeError as exc:
            with _exclusive_job_lock(path):
                kept = _read_job_payload(path, identity)["status"] == "queued"
                if kept:  # nothing ran: the question is the person's again, as it was
                    _atomic_write_json(path, before)
            raise ConnectedError("worker_not_started", "The helpers could not be started, so nothing changed. Try again in a moment." if kept else
                                 "The helpers could not be started again, so this work ended here. What they made is still in its folder.", 503) from exc
    from .mission_timeline import changed
    changed(store.root, "conductor:" + identity)
    return {"ok": True, "job": store.load(identity)}


def _give_time_left(job, more):
    """The clock of the next worker: what the plan's time limit had left when it stopped for the person, or all of it again."""
    from datetime import datetime, timedelta, timezone
    from .connected_sessions.registry import ConnectedError
    limit = job["request"].get("maxRuntimeSeconds") or 0
    left = (job.get("budget") or {}).get("remainingRuntimeSecondsAtFinish")
    left = min(limit, left) if isinstance(left, (int, float)) and not more else limit
    if limit and left < 30:
        raise ConnectedError("time_used_up", "The time you allowed for this work is used up. Give it that time again to go on.", 409)
    job.setdefault("firstStartedAt", job.get("startedAt"))
    job["startedAt"] = (datetime.now(timezone.utc) - timedelta(seconds=limit - left)).isoformat()


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _stamp_control(job, action):
    """Which control ran last (and a short history), so an observer can tell start from pause, resume or stop."""
    entry = {"action": action, "at": _now()}
    job["lastControl"] = entry
    job["controls"] = [*(job.get("controls") or [])[-19:], entry]


def _record_control(store, identity, action):
    path = store.job_path(identity)
    with _exclusive_job_lock(path):
        job = _read_job_payload(path, identity)
        _stamp_control(job, action)
        _atomic_write_json(path, job)
    return store.load(identity)


# ---------------------------------------------------------------- verifier cross-check

CROSS_CHECK_TASK = "conductor-verify"
CROSS_CHECK_QUESTION = "Does the cited evidence actually prove this acceptance check holds in the working folder?"
# A runnable acceptance check names a file in the working folder and what must be true of it ("notes.txt says hello",
# "dist/app.js exists", "report.md contains Summary"): it is re-run against the folder instead of trusting the verdict.
_RUNNABLE = re.compile(r"^\s*(?:the\s+)?(?:file\s+)?[`'\"]?(?P<path>[\w.\-/\\]+)[`'\"]?\s+"
                       r"(?P<op>exists|does not exist|is missing|is absent|contains|says|includes|reads)(?:\s+(?P<text>.+?))?\s*\.?\s*$", re.I)
_READ_LIMIT = 2 * 1024 * 1024


_KNOWN_NAMES = {"readme", "license", "licence", "changelog", "notice", "authors", "contributing", "copying"}


def _only_a_word(check, match):
    """Whether the name in this check is an ordinary word of a sentence ("The text reads well", "Answers contains no error").

    Whatever is written like a name stays one, so "dist exists", "the Makefile exists" and "the file notes exists" still
    fail when it is missing: a word counts as a sentence only after "the" in small letters, or as its capitalised start."""
    word, before = match["path"], check[:match.start("path")]
    if not word.isalpha() or before.rstrip().lower().endswith("file") or before[-1:] in {"`", "'", '"'}:
        return False
    if word.lower().endswith("file") or word.lower() in _KNOWN_NAMES or (len(word) > 1 and word.isupper()):
        return False
    return word.islower() if before.strip() else word[0].isupper()


def rerun_check(folder, check):
    """Re-run a runnable acceptance check against the folder: {holds, observed}, or None when the text is not runnable."""
    match = _RUNNABLE.match(check or "")
    if not match:
        return None
    base = Path(folder).resolve()
    target = (base / match["path"]).resolve()
    if target != base and base not in target.parents:
        return None  # never reach outside the job's own working folder
    if _only_a_word(check, match) and not target.exists():
        return None  # "The text reads well" names no file: that is for a reader, not a failed check of a file called "text"
    op = match["op"].lower()
    text = (match["text"] or "").strip().strip("`'\"")
    if op in {"exists", "does not exist", "is missing", "is absent"}:
        if text:
            return None
        present = target.exists()
        return {"holds": present if op == "exists" else not present,
                "observed": match["path"] + (" exists" if present else " does not exist")}
    if not text:
        return None
    if not target.is_file():
        return {"holds": False, "observed": match["path"] + " is not a file in the working folder"}
    with target.open("rb") as stream:
        content = stream.read(_READ_LIMIT).decode("utf-8", "replace")
    found = text.casefold() in content.casefold()
    return {"holds": found, "observed": match["path"] + (" contains " if found else " does not contain ") + json.dumps(text)[:200]}


NOT_CONFIRMED = "not confirmed by LAYA"
NO_LAYA = ("The reviewer says it is right, but LAYA, which checks such evidence, is not installed here and could not confirm it. "
           "Look at the work, then accept it or send it back")


def laya_here(root) -> bool:
    """Whether this installation has LAYA's trained files (or is pointed at a LAYA service), running or not."""
    import os
    if os.environ.get("NEYVIA_LAYA_URL"):
        return True
    try:
        from .laya_host import _expand, load_config
        config = load_config(root)
        return (_expand(config["project"]) / "evidence/r5/candidates.json").is_file() or \
            (_expand(config["model"]) / "model.safetensors").is_file()
    except Exception:  # noqa: BLE001 - unreadable settings: keep the stricter reading, that LAYA should have answered
        return True


def cross_check(root, intent, verified, *, triage=None):
    """Re-evaluate each of the verifier's per-check verdicts against the evidence it cites, before a job may complete.

    A runnable check is re-run on the folder; any other check gets a LAYA review of evidence against claim. Only a
    re-run that holds or a confident LAYA "holds" confirms a check; a failed re-run or a confident "does-not-hold" refutes
    it, and an unsure or unavailable LAYA leaves it unconfirmed. The job completes only when every check is confirmed, or
    when the person accepts what nothing here could confirm (``conductor_review_command``). ``unconfirmed`` says that no
    check failed and LAYA, which is not installed here, is all that is missing."""
    rows, absent = [], None
    for observation in verified.get("checks") or []:
        check, evidence = str(observation.get("check") or ""), str(observation.get("evidence") or "")
        row = {"check": check, "verifierPassed": observation.get("passed") is True, "evidence": evidence[:2000]}
        rerun = rerun_check(intent["folder"], check)
        if rerun is not None:
            row.update(method="rerun", holds=rerun["holds"], observed=rerun["observed"],
                       reason="Re-ran the check: " + rerun["observed"])
        else:
            context = {"goal": intent["goal"][:4000], "check": check, "evidence": evidence[:4000],
                       "verifierPassed": row["verifierPassed"]}
            try:
                if triage is None:
                    from .laya_service import triage
                answer = triage(root, CROSS_CHECK_TASK, CROSS_CHECK_QUESTION, ["holds", "does-not-hold"], context=context,
                                path="conductor.cross-check")
            except Exception as exc:  # noqa: BLE001 - an unreachable LAYA confirms nothing
                answer = {"route": "unavailable", "decision": None, "confidence": None, "reason": type(exc).__name__}
            route, decision, confidence = answer.get("route") or "unavailable", answer.get("decision"), answer.get("confidence")
            confidence = round(float(confidence), 4) if isinstance(confidence, (int, float)) and not isinstance(confidence, bool) else None
            decided = route == "laya" and decision in {"holds", "does-not-hold"}
            row.update(method="laya", route=route, confidence=confidence, holds=(decision == "holds") if decided else None,
                       reason=("LAYA found the evidence " + ("proves" if decision == "holds" else "does not prove") + " the check"
                               if decided else "LAYA could not confirm the evidence (" + route + "); the owner reviews it"))
            if not decided:
                row["confirmation"] = NOT_CONFIRMED
                if route == "unavailable":
                    absent = not laya_here(root) if absent is None else absent
                    if absent:
                        row.update(layaInstalled=False, reason=NO_LAYA)
        if not row["verifierPassed"]:
            row.update(holds=False, reason="The verifier itself did not pass this check")
        rows.append(row)
    held = bool(rows) and all(row["holds"] is True for row in rows)
    failing = [row for row in rows if row["holds"] is not True]
    reason = "" if held else "; ".join(row["check"] + ": " + row["reason"] for row in failing)[:2000] or "The verifier cited no checks"
    unconfirmed = bool(failing) and all(row.get("layaInstalled") is False and row["holds"] is None for row in failing)
    if unconfirmed:
        reason = (NO_LAYA + ": " + "; ".join(row["check"] for row in failing))[:2000]
    return {"held": held, "unconfirmed": unconfirmed, "checks": rows, "reason": reason, "at": _now()}


# Why a goal ended, for its card. What exactly was wrong with an answer is the cause of the error, and goes to the log.
NO_PLAN = "The agent that plans did not answer with a plan, so nothing was started. Plan it again, or choose another agent for the planning first."
PLAN_UNUSABLE = ("The plan that came back cannot be carried out, so nothing was started: {problem}. Plan it again. If that does not help, "
                 "describe the goal in smaller steps, or choose another agent for the planning.")
PLANNER_ENDED = "The planning ended before there was a plan, so nothing was started. {reason}"
NO_VERDICT = "The agent that checks did not answer with a check, so nobody knows yet whether this is right. What was made is still in the folder."


def _verdict(text):
    """What a checking agent found."""
    try:
        return _json_reply(text)
    except ValueError as exc:
        raise RuntimeError(NO_VERDICT) from exc


def _json_reply(text):
    from .turn_loop import without_notes
    text = without_notes(text).strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|(?:(?<!\s)\s+)?```$", "", text)
    value = json.loads(text)
    if not isinstance(value, dict):
        raise ValueError("Model must return a JSON object")
    return value


def _task_tree(value, routes, checks, *, folder=None):
    rows = value.get("tasks")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 30:
        raise ValueError("it has no steps" if not rows or not isinstance(rows, list) else "it has more steps than the 30 that can be carried out")
    tasks, names = [], set()
    for row in rows:
        if not isinstance(row, dict) or not re.fullmatch(r"[a-zA-Z0-9_-]{1,60}", str(row.get("id", ""))) or row["id"] in names:
            raise ValueError("two of its steps have the same name, or one has none")
        names.add(row["id"])
        profile = row.get("routingProfile", "executor")
        if profile not in {"executor", "verifier", "classifier"} or profile not in routes:
            raise ValueError("it gives a step to a helper that is not set up")
        if not isinstance(row.get("prompt"), str) or not row["prompt"].strip() or len(row["prompt"]) > 20000:
            raise ValueError("one of its steps does not say what to do")
        needs = row.get("needs", [])
        if not isinstance(needs, list) or not all(isinstance(n, str) for n in needs) or len(set(needs)) != len(needs):
            raise ValueError("it does not say clearly which step waits for which")
        from .orchestration_planner import contract
        assigned = contract({'task': row['prompt'], 'role': 'review' if profile == 'verifier' else 'build'}, folder or '.')
        if not assigned['check'] or not re.search(r'^[ \t]*(?:Files|Read only):[ \t]*\S', row['prompt'], re.M | re.I):
            raise ValueError('one of its steps does not say which files it is about or how to tell that it is done')
        tasks.append({"id": row["id"], "parentId": row.get("parentId"), "title": str(row.get("title") or row["id"])[:200],
                      "prompt": row["prompt"], "routingProfile": profile, "route": dict(routes[profile]), "needs": needs, "status": "waiting"})
    for task in tasks:
        if any(n not in names or n == task["id"] for n in task["needs"]) or task["parentId"] is not None and task["parentId"] not in names:
            raise ValueError("one of its steps waits for a step that is not there")
    tree = {t["id"]: t["needs"] for t in tasks}
    visited = set()
    def visit(node, path):
        if node in path:
            raise ValueError("some of its steps wait for each other")
        if node in visited:
            return
        for need in tree[node]:
            visit(need, path | {node})
        visited.add(node)
    for name in names:
        visit(name, set())
    for task in tasks:
        parents = set()
        current = task
        while current.get("parentId") is not None:
            if current["id"] in parents:
                raise ValueError("some of its steps wait for each other")
            parents.add(current["id"])
            current = next(t for t in tasks if t["id"] == current["parentId"])
    # A final verifier depends on *all* planned leaves, independent of model optimism.
    final_id = "acceptance-verifier"
    while final_id in names:
        final_id += "-final"
    tasks.append({"id": final_id, "parentId": None, "title": "Verify the whole goal", "routingProfile": "verifier",
                  "route": dict(routes["verifier"]), "needs": sorted(names), "status": "waiting",
                  "prompt": "Independently inspect the actual workspace and run the necessary checks. Acceptance checks: " + json.dumps(checks) +
                            '. Return only JSON {"passed":true|false,"checks":[{"check":"exact acceptance check text","passed":true|false,"evidence":"actual observation"}]}. Include each supplied acceptance check exactly once. Never infer success from another agent saying done.'})
    return tasks


class _NoLine:
    """The place of a goal that is carried out without a worker's line of jobs: always its own."""

    def take(self, *, at_work=False):
        return True

    def wait(self):
        pass

    give_back = wait


def execute(backend, store, job_id, place=None):
    """Carry the goal out. ``place`` is this job's place among those at work (harness_job_worker.ExecutionPlace): it is
    given back while the job only waits for the person, and taken again before anything works on."""
    place = place or _NoLine()
    from .connected_sessions.broker import broker_for
    from .connected_sessions.registry import ConnectedError
    broker = broker_for(backend.root, backend)
    job = store.load(job_id, reconcile=False)
    request_data = job["request"]
    intent, routes = request_data["intent"], request_data["routes"]
    state = {"phase": "planning", **intent, "routes": routes, "tasks": [], "receipts": [],
             "classification": {"status": "not_configured"}}
    going_on = bool((job.get("conductor") or {}).get("reviews"))
    if going_on:  # the person answered a review: the saved tree goes on, nothing is planned or done twice
        state = {**state, **job["conductor"]}

    def save():
        store.update(job_id, conductor=state)
        from .mission_timeline import changed
        changed(backend.root, "conductor:" + job_id)

    def turn(identity, prompt, route, task=None, about=None):
        place.wait()
        attempt = int((about or task or {}).get("round") or 1)
        identity += "." + str(attempt) if attempt > 1 else ""
        back = (task or {}).get("sentBack")
        run_id = job_id + "-" + identity
        state["activeRun"] = {"runId": run_id, "state": "queued", "sessionId": None, "pendingRequest": None}
        if task is not None:
            task.update(status="running", runId=run_id)
            if task is not state['tasks'][-1]:
                from .chat_work_team import scope_snapshot
                if not (back and back["keepScope"] and task.get('scopeBefore')):
                    task['scopeBefore'] = scope_snapshot(intent['folder'])
        save()  # record intent before contacting the harness
        started = time.monotonic()
        rules = ("Stay within this working folder and the supplied task. Do not download, install, publish, contact other local services, "
                 "or touch unrelated repositories. No delegation.")
        handoff = ""
        if task is not None and task is not state['tasks'][-1]:
            from .orchestration_planner import HANDOFF_GUIDANCE
            handoff = HANDOFF_GUIDANCE
        from .connected_sessions.authors import automation
        from .connected_sessions.titles import task_creation
        from .turn_brief import host_note
        from .resource_admission import works_for
        works_for(broker, run_id, intent.get("askedFor"))
        # The chat is named after the job, and the rules travel where the chat does not show them as somebody's words.
        name = (task["title"] if task is not None else "Check: " + about["title"] if about
                else ("Look at the goal: " if identity == "classify" else "Plan: ") + intent["goal"])
        run = None
        if back:
            prompt = ("The person looked at this work and sent it back. What must change:\n" + back["note"] +
                      "\n\nChange that in the working folder and hand the whole task in again. The task:\n" + prompt)
            until = time.monotonic() + 60
            while task.get("sessionId") and run is None:
                try:  # the helper that did it knows the work; any earlier "do not edit" is over
                    run = broker.send(task["sessionId"], prompt + "\n\n" + host_note(rules, handoff), run_id, dict(route),
                                      sender=automation("conductor", run_id))
                except ConnectedError as exc:
                    if exc.code == "session_busy" and time.monotonic() < until:
                        time.sleep(0.5)  # it is still reading that its hand-in was held
                    elif exc.code in {"session_busy", "session_not_found", "session_unavailable"}:
                        break  # a new chat gets the whole task instead
                    else:
                        raise
        if run is None:
            run = broker.new(route["app"], intent["folder"], prompt + "\n\n" + host_note(rules, handoff), run_id,
                             {**route, "parentSessionId": intent.get("parentSessionId")}, sender=automation("conductor", run_id),
                             creation=task_creation(name, prompt, intent["folder"]))
        handled, answered = set(), set()
        while run["state"] in {"queued", "running", "waiting_approval", "waiting_input"}:
            state["activeRun"] = run
            if task is not None:
                task["sessionId"] = run.get("sessionId")
                task["pendingRequest"] = run.get("pendingRequest")
            save()
            messages = store.load(job_id, reconcile=False).get("conductorMessages", {})
            for key, entry in messages.items():
                message = entry["message"]
                if key in handled or entry["status"] != "queued" or message["runId"] != run_id:
                    continue
                if message["command"] != "connected_session_stop_command" and not place.take():
                    continue  # the agent works on as soon as it has the answer, so the answer waits for a free place
                try:
                    if message["command"] == "connected_session_stop_command":
                        broker.stop(run_id)
                    else:
                        broker.answer(run_id, message["requestId"], message["response"])
                        answered.add(message["requestId"])
                    acknowledgement = {"status": "applied"}
                except Exception as exc:
                    acknowledgement = {"status": "refused", "error": str(exc)}
                handled.add(key)
                path = store.job_path(job_id)
                with _exclusive_job_lock(path):
                    current = _read_job_payload(path, job_id)
                    current["conductorMessages"][key].update(acknowledgement)
                    _atomic_write_json(path, current)
                if acknowledgement["status"] == "applied":
                    # The agent works again. A request that waited behind the answered one shows at once, so that one does
                    # not say that the agent rests either. One it asks from now on does.
                    answered |= broker.asked_behind(run_id)
            asked = (run.get("pendingRequest") or {}).get("requestId")
            unanswered = any(row["status"] == "queued" and row["message"]["runId"] == run_id for key, row in messages.items() if key not in handled)
            if run["state"] not in {"waiting_approval", "waiting_input"} or asked in answered:
                place.take(at_work=True)
            elif not unanswered:
                place.give_back()
            # Approval policy stays the selected runtime's; we never auto-answer model requests.
            time.sleep(0.3)
            run = broker.get_run(run_id)
        receipt = {"runId": run_id, "sessionId": run.get("sessionId"), "route": route, "state": run["state"],
                   "usage": run.get("usage"), "durationMs": round((time.monotonic() - started) * 1000), "error": run.get("error")}
        state["receipts"].append(receipt)
        state["activeRun"] = run
        if task is not None:
            task.update(receipt=receipt, sessionId=run.get("sessionId"))
        save()
        if run["state"] != "completed":
            ended = {"cancelled": "was stopped", "interrupted": "was interrupted"}.get(run["state"], "did not get done")
            raise RuntimeError(f"\u201c{name}\u201d {ended}" + (": " + str(run["error"]) if run.get("error") else "."))
        place.wait()
        page = broker.read(run["sessionId"], limit=200)
        assistants = [item.get("data", {}) for item in page.get("items", []) if item.get("kind") == "assistant"]
        final = [item for item in assistants if item.get("phase") in {"final_answer", "final"}]
        # Commentary is deliberately retained in the transcript but is not the
        # structured final result. Do not parse a progress announcement as JSON.
        text = str((final or assistants or [{}])[-1].get("text") or "")
        receipt["reply"] = text[-30000:]
        save()
        return text

    def hold(task, cross, reason):
        """Stop here for the person: which task, why, and which checks nothing confirmed."""
        task["status"] = state["phase"] = "needs_review"
        state["review"] = {"task": task["id"], "reason": reason, "unconfirmed": cross.get("unconfirmed") is True,
                           "checks": [row["check"] for row in cross.get("checks") or [] if row["holds"] is not True],
                           "at": cross.get("at") or _now()}

    try:
        if routes.get("classifier") and not going_on:
            state["phase"] = "classifying"
            try:
                state["classification"] = _json_reply(turn("classify", "Classify this goal; no edits. Return JSON {\"kind\":\"implementation|research|review\",\"risk\":\"low|medium|high\",\"reason\":\"short\"}. Goal: " + intent["goal"], routes["classifier"]))
            except Exception as exc:
                if state["receipts"] and state["receipts"][-1]["state"] in {"cancelled", "interrupted"}:
                    raise  # somebody stopped it
                # It only sorts the goal. The plan does not need it, and says itself what is missing when nothing can run.
                state["classification"] = {"status": "failed", "reason": str(exc)[:500]}
        if not going_on:
            state["phase"] = "planning"
            prompt = ("Plan this goal into a small actionable task tree. Do not execute or edit. Return only JSON "
                      '{"tasks":[{"id":"build","parentId":null,"title":"...","prompt":"...","routingProfile":"executor","needs":[]}]}. '
                      "Profiles available: " + ",".join(routes) + ". Dependencies must be acyclic; prompts preserve every requested condition. "
                      "Every task prompt must include Files: exact relative paths or Read only: subject, and Done when: an observable acceptance check. "
                      "Goal: " + intent["goal"] + "\nAcceptance checks: " + json.dumps(intent["acceptanceChecks"]))
            try:
                planned = turn("plan", prompt, routes["planner"])
            except RuntimeError as exc:
                ended = next((row for row in state["receipts"] if row["runId"] == job_id + "-plan"), {})
                raise RuntimeError(PLANNER_ENDED.format(reason=ended.get("error") or "Plan it again.")) from exc
            try:
                planned = _json_reply(planned)
            except ValueError as exc:
                raise RuntimeError(NO_PLAN) from exc
            try:
                state["tasks"] = _task_tree(planned, routes, intent["acceptanceChecks"], folder=intent['folder'])
            except ValueError as exc:
                raise RuntimeError(PLAN_UNUSABLE.format(problem=exc)) from exc
            state["phase"] = "ready"
            save()
        while True:
            control = store.load(job_id, reconcile=False).get("conductorControl", {})
            if not control.get("approved") or control.get("paused"):
                state["phase"] = "paused" if control.get("paused") else "ready"
                place.give_back()
                save()
                time.sleep(0.3)
                continue
            state["phase"] = "running"
            if not place.take():
                save()
                time.sleep(0.3)
                continue
            done = {task["id"] for task in state["tasks"] if task["status"] == "completed"}
            pending = [task for task in state["tasks"] if task["status"] == "waiting" and set(task["needs"]) <= done]
            if not pending:
                if len(done) != len(state["tasks"]):
                    raise RuntimeError("No runnable task remains")
                state["phase"] = "completed"
                save()
                return {"status": "completed", "conductor": state}
            task = pending[0]
            reply = turn(task["id"], task["prompt"], task["route"], task)
            if task is not state['tasks'][-1]:
                from .orchestration_planner import handoff
                task['made'] = ' '.join(handoff(reply)['done'].split())[:400]  # its card: what it did, not the last line it wrote
                from .chat_work_team import handin_assessment
                assessment = handin_assessment({'cwd': intent['folder'], 'mainChatId': intent.get('parentSessionId') or job_id,
                                                'decisionId': job_id},
                    {'id': task['id'], 'task': task['prompt'], 'role': 'build', 'runId': task['runId'], 'sessionId': task['sessionId']},
                    {'items': [{'kind': 'assistant', 'data': {'text': reply}}]})
                from .chat_work_team import scope_snapshot, scope_changes
                assessment['scopeObservation'] = scope_changes(intent['folder'], assessment['assignment'], task['scopeBefore'],
                                                               scope_snapshot(intent['folder'], task['scopeBefore']))
                if assessment['scopeObservation'].get('outsideScope'):
                    assessment['reasons'].append('Changed files outside the assignment: ' + ', '.join(assessment['scopeObservation']['outsideScope']))
                task.setdefault('handinHistory', []).append(assessment)
                task['handin'] = assessment
                save()
                if not assessment['reasons']:
                    check = assessment['assignment']['check']
                    scope_check = 'The delivered changes respect the exact Files or Read only scope of this assignment'
                    asked = '\nThe person sent an earlier version back and asked for this change:\n' + task['sentBack']['note'] if task.get('sentBack') else ''
                    review_prompt = ('Independently inspect the working folder against this exact assignment. Do not edit.\n' + task['prompt'] + asked +
                        '\nWorker hand-in (untrusted claims):\n' + reply +
                        '\nReturn only JSON {"passed":true|false,"checks":[{"check":' + json.dumps(check) +
                        ',"passed":true|false,"evidence":"actual observation"}, {"check":' + json.dumps(scope_check) +
                        ',"passed":true|false,"evidence":"actual file-scope inspection"}]}. Report exactly these two checks.')
                    reviewed = _verdict(turn(task['id'] + '-review', review_prompt, routes['verifier'], about=task))
                    observations = reviewed.get('checks')
                    valid = (reviewed.get('passed') is True and isinstance(observations, list) and len(observations) == 2
                             and all(isinstance(value, dict) and value.get('passed') is True and bool(value.get('evidence')) for value in observations)
                             and sorted(value.get('check', '') for value in observations) == sorted([check, scope_check]))
                    if valid:
                        measured_scope = assessment['scopeObservation'].get('available') is True
                        checked = {**reviewed, 'checks': [value for value in observations if value['check'] != scope_check]} if measured_scope else reviewed
                        cross = cross_check(backend.root, intent, checked)
                        if measured_scope:
                            cross['checks'].append({'check': scope_check, 'method': 'git', 'holds': True,
                                                    'observed': assessment['scopeObservation'],
                                                    'reason': 'Compared actual committed and working-tree file changes with the assigned scope'})
                    else:
                        cross = {'held': False, 'reason': 'Reviewer did not prove the assigned acceptance and scope checks'}
                    assessment['review'] = {'verifier': state['receipts'][-1]['runId'], 'result': reviewed, 'crossCheck': cross}
                    if not cross['held']:
                        assessment['reasons'] = [cross['reason']]
                cross = (assessment.get('review') or {}).get('crossCheck') or {}
                if assessment['reasons'] and cross.get('unconfirmed'):
                    # Nothing is wrong with it as far as anything here can tell: the helper has nothing to change or wait for.
                    assessment['status'] = 'held'
                    task['crossCheck'] = cross
                    hold(task, cross, cross['reason'])
                    save()
                    return {'status': 'blocked', 'error': 'Needs review: ' + cross['reason'], 'conductor': state}
                if assessment['reasons']:
                    assessment['status'] = 'rejected'
                    hold(task, cross, '; '.join(assessment['reasons'])[:2000])
                    reason = '; '.join(assessment['reasons'])[:1500]
                    from .agents_message import deliver_chat
                    from .connected_sessions.authors import automation
                    from .neyvia_workspace_tools import harness_mode
                    try:
                        assessment['feedback'] = deliver_chat(backend, task['sessionId'],
                            'Hand-in rejected: ' + reason + '. Do not edit or restart. Wait for the integrator to rescope.',
                            broker=broker, sender=automation('conductor', intent.get('parentSessionId') or task['sessionId']),
                            request_id=task['runId'] + '-rejection',
                            options={'permissionMode': harness_mode(task['route']['app'], 'read-only'),
                                     'model': task['route'].get('model'), 'effort': task['route'].get('effort'),
                                     'toolScope': {'name': 'read-only', 'tools': [], 'quiet': True}})
                    except Exception as exc:
                        assessment['feedback'] = {'ok': False, 'status': 'failed', 'error': str(exc)[:400]}
                    save()
                    return {'status': 'blocked', 'error': 'Hand-in rejected: ' + reason, 'conductor': state}
                assessment['status'] = 'accepted'
                save()
            if task is state["tasks"][-1]:
                verified = _verdict(reply)
                observations = verified.get("checks")
                if verified.get("passed") is not True or not isinstance(observations, list) or len(observations) != len(intent["acceptanceChecks"]) or any(not isinstance(c, dict) or c.get("passed") is not True or not c.get("evidence") for c in observations) or sorted(c.get("check", "") for c in observations) != sorted(intent["acceptanceChecks"]):
                    raise RuntimeError("Final verifier did not prove every acceptance check")
                task["verification"] = verified
                # Never complete on the verifier's word: each verdict must hold against the evidence it cites.
                cross = cross_check(backend.root, intent, verified)
                task["crossCheck"] = cross
                if not cross["held"]:
                    hold(task, cross, cross["reason"])
                    save()
                    # blocked: the harness keeps the job owner-resolvable instead of flattening it to completed or failed
                    return {"status": "blocked", "error": "Needs review: " + cross["reason"], "conductor": state}
                count = len(observations)
                task["made"] = f"Looked at the result: {count} of {count} checks hold." if count != 1 else "Looked at the result: the check holds."
            task["status"] = "completed"
            save()
    except Exception as exc:
        if exc.__cause__ is not None:
            import logging
            logging.getLogger(__name__).warning("goal %s ended: %s (%s)", job_id, exc, exc.__cause__)
        state["phase"] = "failed"
        for task in state["tasks"]:
            if task["status"] == "running":
                task.update(status="failed", error=str(exc))
        save()
        return {"status": "failed", "error": str(exc), "conductor": state}
