"""SQLite task board. Completion events, rather than a polling script, release work."""
from __future__ import annotations

import json
import os
import re
import sqlite3
import threading
import time
import uuid
from contextvars import ContextVar
import atexit
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .connected_sessions.runs import is_pending
from .state_recovery import open_again, readable, watched
from .ui_command_bus import bus_for, now, state_root
from .neyvia_workspace_tools import workspace_for

RESTART_STOP = "Neyvia restarted while this task was running"  # how every such reason begins: going on is the person's choice
RESTART_BLOCKED = (RESTART_STOP + ", and it is not certain how far the agent got. "
                   "Look at what is there, then press Start to begin the task again from the beginning.")
RESTART_TWICE = (RESTART_STOP + ", and not for the first time. Look at what is there, then press Start: the task goes on in the same chat.")
RESTART_BEGINS = "Neyvia restarted before the agent had this task. It starts again from the beginning."
RESTART_CONTINUE_MESSAGE = ("Neyvia restarted while this task was running, so your last turn was cut off. Check the current "
                            "state first (files, git status, commands you started, what you already reported) and do not "
                            "repeat work that already finished. Then finish the task and report the result.")
STARTED_BEFORE = "You started this task in an earlier version of Neyvia"  # which held it back; going on is the person's choice
STILL_WANTED = STARTED_BEFORE + ", and it has waited since. Press Start if you still want it."
LENT = ContextVar("nightshift_lent", default=None)  # set for one start that Danger mode allowed instead of the person
OWNER = "Owner"  # the person's own task: listed and ticked, never run by an agent
ON_HOLD = "On hold: "  # before what the person wrote when they put a task on hold (neyvia_nightshift.handle_command)
# How a task says that the person themselves stopped it, paused its chat or put it on hold. That is their choice: never a
# failure, a notice, or something they still have to deal with.
PERSON_STOPS = ("Stopped by owner", "Stopped by you", "Paused by you", ON_HOLD.strip(),
                # A chat's own words about a Stop or Pause, on tasks that an earlier version saved with them.
                "Pause requested by you", "Stopped before the app started", "Stopped. The agent process running this turn")
AGENT_STOP = "An agent stopped this task."  # not their own stop: they hear about it


def task_owner(value):
    """Who a task belongs to. Boards and tasks saved by older versions named the person "Paul"."""
    return OWNER if str(value or "").strip().casefold() in {"owner", "you", "me", "paul"} else str(value or "Neyvia")


NOT_CHECKED = "Finished. Nobody checked it, so have a look."  # a task without a check that ran to its end


def person_stopped(task):
    return (task or {}).get("status") == "blocked" and str(task.get("reason") or "").startswith(PERSON_STOPS)


class NightShift:
    def __init__(self, root: Path, backend):
        self.root, self.backend = state_root(root), backend
        self.bus = bus_for(root)
        self.path = self.root / ".agent_control" / "nightshift.sqlite3"
        self.lock = threading.RLock()
        self.closed = threading.Event()
        self.workers = set()
        self.unreadable = set()  # ids of saved tasks that cannot be read, each told once
        self.asked = []  # ids of tasks from an earlier version that ask whether they are still wanted
        self.workers_lock = threading.Lock()
        open_again(self.path, self.root, self._create, self._after_damage, after=self._create_all)
        self.broker = workspace_for(root, backend).broker()
        from .nightshift_resources import Resources
        from . import nightshift_ledger
        nightshift_ledger.initialize(self)
        self.resources = Resources(self)
        from .connected_sessions.live_limits import service_for
        self.plan_limits = service_for(self.broker.root)
        self.plan_limits.listeners.append(self.on_limits)
        self.broker.add_event_listener(self.on_event)
        atexit.register(self.close)
        # An interrupted service is never blindly resent into the same repository.
        for task in self.tasks():
            if task["status"] == "done" and (task.get("evidence") or {}).get("type") == "run" and (not (task.get("evidence") or {}).get("verified") or (task.get("evidence") or {}).get("verifiedBy") == "laya" or ((task.get("evidence") or {}).get("evidence") or {}).get("type") == "laya"):
                self.needs_review(task["id"], NOT_CHECKED)
            if task["status"] == "running":
                self._recover_running(task)
        for identity in self.asked:
            self.emit(identity)
        self.resources.refresh_timers()
        from .nightshift_initiative import arm
        arm(self)  # proposes next steps for failed, stuck or long-waiting work on the board's own timer; never runs them
        self.spawn(self.dispatch, name="nightshift-recovery")

    def _create(self):
        with self.connect() as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            db.executescript("""
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, body TEXT NOT NULL, status TEXT NOT NULL,
                    armed INTEGER NOT NULL DEFAULT 0, folder TEXT NOT NULL, run_id TEXT,
                    evidence TEXT, reason TEXT, updated TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS tasks_by_status ON tasks(status, updated);
                CREATE TABLE IF NOT EXISTS locks (folder TEXT PRIMARY KEY, task TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS attempts (run_id TEXT PRIMARY KEY, task TEXT NOT NULL, usage TEXT);
            """)
            if "tasks" in tables and "waits" not in tables:
                self._ask_again(db)

    def _ask_again(self, db):
        """The first start with a board of the public v0.2.2, which kept no list of what tasks wait for. It held a task back
        for as long as it could not read the plan limits, so one started weeks ago would begin now without a word. A task
        older than a day asks once more. Those that only wait for another task stay as they are: they follow that one."""
        rows = db.execute("SELECT id,body,status,armed,updated FROM tasks").fetchall()
        done = {row["id"] for row in rows if row["status"] == "done"}
        day_ago = datetime.fromtimestamp(time.time() - 86400, timezone.utc).isoformat()
        for row in rows:
            try:
                needs = set(json.loads(row["body"]).get("needs") or [])
            except (ValueError, TypeError, AttributeError):
                continue  # it cannot be read, so it does not start either
            if row["status"] == "waiting" and row["armed"] and str(row["updated"]) < day_ago and needs <= done:
                db.execute("UPDATE tasks SET status='blocked',armed=0,reason=? WHERE id=?", (STILL_WANTED, row["id"]))
                self.asked.append(row["id"])

    def _create_all(self):
        """After a repair. Without the board's lock: whoever holds it may be waiting for this repair."""
        from . import nightshift_ledger
        self._create()
        with self.connect() as db:
            nightshift_ledger.make_tables(db)
        self._night_ledger_ready = False  # the running night may be among what was lost

    def _after_damage(self, copied):
        """The rows that could be read may be older than what happened since, so nothing starts from them by itself."""
        with self.connect() as db:
            db.execute("UPDATE tasks SET armed=0")
        if not self.tasks():
            return "The Night Shift board could not be read, so Neyvia started an empty one. Add your tasks again."
        return ("The Night Shift board was damaged; the tasks that could still be read are back and on hold. "
                "Look at them and start the ones you still want.")

    def _recover_running(self, task):
        """A task that was running when the service stopped. Its run is still live (an app-server turn the broker
        adopted): its own events settle it. It ended on its own: settle it as usual. It was cut off by the restart
        and its saved session can continue: continue it there once, told to check its state first. Its agent certainly
        never got the task (it still waited for room): it waits its turn again. Otherwise: blocked, with one notice."""
        from . import nightshift_ledger
        run = None
        if task.get("runId"):
            try:
                run = self.broker.get_run(task["runId"])
            except Exception as exc:  # noqa: BLE001 - an unreadable run is treated as lost: blocked, never resent
                if getattr(exc, "code", None) != "run_not_found":
                    import logging
                    logging.getLogger(__name__).warning("Night Shift could not read run %s: %s", task["runId"], exc)
        if run and run.get("state") in {"queued", "running", "waiting_approval", "waiting_input"}:
            return
        if run and run.get("state") in {"completed", "failed", "cancelled"}:
            # It ended before the stop (or failed on its own): settle it as if its last event had arrived.
            self.spawn(self.finish_run, (run,), "nightshift-recovery-" + task["id"])
            return
        nightshift_ledger.finish(self, task)
        resume = task.get("resume") or {}
        session = (run or {}).get("sessionId")
        if task["armed"] and run and run.get("neverSent"):
            # The task goes out again as it did: to the chat it was to go on in, or from its beginning to a new one.
            self._forget_unstarted(task, RESTART_BEGINS)
            return
        # A chat stays in its folder: when that is gone, because Neyvia's data folder was moved, nothing goes on in it by itself.
        from .service_handover import _elsewhere
        place = str((run or {}).get("workspaceRoot") or task["folder"])
        here = _elsewhere(place) or Path(place).is_dir()  # a network drive that is away is not waited for
        if session and here and task["armed"] and resume.get("why") != "restart" and self._never_began({"resume": {"sessionId": session}}) is None:
            body = {key: value for key, value in task.items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt"}}
            body["resume"] = {**resume, "sessionId": session, "due": None, "lastRunId": task["runId"], "fresh": False,
                              "why": "restart", "restartedAt": now()}
            with self.connect() as db:
                db.execute("UPDATE tasks SET body=?,status='waiting',armed=1,reason=?,updated=? WHERE id=?",
                           (json.dumps(body), "Continuing after a restart (same session)", now(), task["id"]))
                db.execute("DELETE FROM locks WHERE task=?", (task["id"],))
            self.emit(task["id"])
            return
        self.block(task["id"], RESTART_TWICE if resume.get("why") == "restart" and resume.get("sessionId") else RESTART_BLOCKED)

    def _forget_unstarted(self, task, reason):
        """Put the task back to waiting. A chat that never started is no chat to continue, so it is not kept as one."""
        body = {key: value for key, value in task.items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt"}}
        if self._never_began(task) is not None:
            body.pop("resume", None)
        with self.connect() as db:
            db.execute("UPDATE tasks SET body=?,status='waiting',armed=1,reason=?,updated=? WHERE id=?",
                       (json.dumps(body), reason, now(), task["id"]))
            db.execute("DELETE FROM locks WHERE task=?", (task["id"],))
        self.emit(task["id"])

    def _never_began(self, task):
        """What the broker says of the chat this task was to continue (``never_began``); None without such a chat."""
        session = (task.get("resume") or {}).get("sessionId")
        return self.broker.never_began(session) if is_pending(session) else None

    def spawn(self, target, args=(), name="nightshift"):
        def work():
            try:
                if not self.closed.is_set():
                    target(*args)
            finally:
                with self.workers_lock:
                    self.workers.discard(threading.current_thread())
        with self.workers_lock:
            if self.closed.is_set():
                return
            thread = threading.Thread(target=work, name=name, daemon=True)
            self.workers.add(thread)
            thread.start()

    def close(self):
        self.closed.set()
        if self.on_limits in self.plan_limits.listeners:
            self.plan_limits.listeners.remove(self.on_limits)
        self.broker.remove_event_listener(self.on_event)
        with self.lock:
            for identity in list(self.resources.timers):
                self.resources.release(identity)
        with self.workers_lock:
            workers = list(self.workers)
        for thread in workers:
            if thread is not threading.current_thread():
                thread.join(2)

    def on_limits(self):
        """Fresh quotas release waiting tasks; crossed quotas stop owned attempts."""
        with self.lock:
            if self.closed.is_set():
                return
            for task in self.tasks("status='running'"):
                if task.get("runId"):
                    self.resources.watch(task)
            self.dispatch()

    @watched(lambda self: self.path)
    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def tasks(self, where="1", values=()):
        """Every saved task, finished ones too, or those that ``where`` (SQL) names: nothing else is read then."""
        with self.connect() as db:
            rows = self.saved(db, where, values)
        return self.read(rows)

    @staticmethod
    def saved(db, where="1", values=()):
        return db.execute("SELECT * FROM tasks WHERE status!='unreadable' AND " + where + " ORDER BY rowid", tuple(values)).fetchall()

    def read(self, rows):
        tasks = []
        for row in rows:
            try:
                body = json.loads(row["body"])
                tasks.append({**body, "owner": task_owner(body.get("owner")), "status": row["status"], "armed": bool(row["armed"]),
                              "runId": row["run_id"], "evidence": json.loads(row["evidence"]) if row["evidence"] else None,
                              "reason": row["reason"], "updatedAt": row["updated"]})
            except (ValueError, TypeError, AttributeError):
                self._unreadable(row["id"])  # it hides only itself, not the board
        return tasks

    def _unreadable(self, identity):
        if identity in self.unreadable:
            return
        self.unreadable.add(identity)
        try:
            from .neyvia_notify import raise_attention
            raise_attention(self.root, "job", "job:night-task-unreadable:" + str(identity)[:160], "failed", "Night Shift",
                            "One Night Shift task could not be read, so it is not on the board. Add it again if you still need it.",
                            transition="unreadable")
        except Exception:  # noqa: BLE001 - the other tasks still have to show
            import logging
            logging.getLogger(__name__).warning("could not tell about the unreadable task %s", identity, exc_info=True)

    def get(self, identity):
        return next(iter(self.tasks("id=?", (identity,))), None)

    def _running(self, run_id):
        return next(iter(self.tasks("status='running' AND run_id=?", (run_id,))), None)

    def emit(self, identity):
        task = self.get(identity)
        if task and (task["status"] != "waiting" or not task["armed"]):
            self.resources.end_wait(identity)  # a wait ends when the task starts, finishes, blocks or is disarmed
        self.bus.emit("nightshift.task.updated", task)
        from .neyvia_notify import task_event
        task_event(self, task)
        from .mission_timeline import changed
        from .nightshift_ledger import period
        changed(self.root, lambda: ["night:" + period(self)["nightId"]],
                *(["mission:" + task["missionId"]] if task and task.get("missionId") else []))
        return task

    def prepare(self, args):
        identity = str(args.get("id") or uuid.uuid4().hex)
        if not re.fullmatch(r"[\w:.-]{1,160}", identity):
            raise ValueError("Use a task ID of 1–160 letters, numbers, dots, colons or hyphens")
        if not args.get("folder"):  # the project of the chat that puts it on the list, else a private folder
            from .caller_paths import chat_folder
            args = {**args, "folder": chat_folder(self.root)}
        owner = task_owner(args.get("owner"))
        prompt = str(args.get("prompt") or "").strip()
        if not prompt:
            raise ValueError("A stored prompt is required")
        from .connected_sessions.projectless import home
        harness = args.get("harness") or {"Codex": "codex", "Claude": "claude-code", OWNER: None}.get(owner, "neyvia")
        from .chat_sharing import cannot_run
        clash = cannot_run(harness, args.get("model"))
        if clash:  # said now, while the person is choosing, and not when the task would start hours later
            raise ValueError(clash)
        folder = workspace_for(self.root).safe_path(args.get("folder") or home(self.root, harness or "neyvia", "task:" + identity), allow_live=True)
        if not folder.is_dir():
            raise ValueError("Task folder does not exist")
        needs = args.get("needs") or []
        if not isinstance(args.get("requiresGpu", False), bool) or not isinstance(args.get("heavy", False), bool):
            raise ValueError("requiresGpu and heavy must be booleans")
        if not isinstance(needs, list) or not all(isinstance(item, str) for item in needs) or identity in needs:
            raise ValueError("needs must contain other task IDs")
        task = {"id": identity, "owner": owner, "title": str(args.get("title") or prompt[:100]),
                "prompt": prompt, "folder": str(folder), "harness": harness,
                "model": args.get("model"), "permissionMode": args.get("permissionMode") or "read-only",
                "effort": args.get("effort"), "needs": needs, "requiresGpu": bool(args.get("requiresGpu", False)),
                "heavy": bool(args.get("heavy", False)),  # a build, browser or model proof: it needs one of the PC's heavy slots
                "completionEvidence": args.get("completionEvidence")}
        from .native_spawn_contracts import spawn_parent
        task["parentSessionId"] = args.get("parentSessionId") or spawn_parent()
        from .chat_sharing import asking_chat
        task["askedFor"] = asking_chat(self.root).get("session_id") or ""  # it may wait for this task: the task never waits for it
        from .nightshift_evidence import author_check
        task["completionEvidence"] = author_check(self, task, task["completionEvidence"])
        if isinstance(task["completionEvidence"], dict) and task["completionEvidence"].get("type") == "contracts":
            from .nightshift_contracts import validate
            task["completionEvidence"] = validate(task["completionEvidence"])  # the contracts must exist before the task is stored
        if args.get("transport") is not None:
            from .connected_sessions.broker import ConnectedBroker
            task["transport"] = ConnectedBroker._turn_options(args).transport
        if args.get("routingProfile") is not None:
            from .neyvia_runtime import PROFILE_NAMES
            if args["routingProfile"] not in PROFILE_NAMES:
                raise ValueError("Unknown routing profile")
            task["routingProfile"] = args["routingProfile"]
        from .nightshift_resources import positive
        if not isinstance(args.get("limits") or {}, dict):
            raise ValueError("limits must be an object")
        task["limits"] = {key: positive(value, key) for key, value in (args.get("limits") or {}).items()}
        if set(task["limits"]) - {"maxTaskSeconds", "maxTaskTokens"}:
            raise ValueError("Unknown task limit")
        if isinstance(args.get("lent"), dict):  # its full access is there only while Danger mode is on (danger_access.lent)
            task["lent"] = args["lent"]
        if args.get("missionId"):
            task["missionId"] = str(args["missionId"])
        from .autonomous_policy import prepare
        task.update(prepare(args))
        return task

    def create(self, args):
        task = self.prepare(args)
        with self.lock, self.connect() as db:
            saved = db.execute("SELECT 1 FROM tasks WHERE id=?", (task["id"],)).fetchone()
            if saved and self.get(task["id"]) is not None:
                raise ValueError("Task ID already exists")
            if saved:  # it cannot be read, so the board does not show it: it stays in the file and gives its name back
                db.execute("UPDATE tasks SET id=?,status='unreadable',armed=0 WHERE id=?", (f"{task['id']}.unreadable-{time.time_ns()}", task["id"]))
                db.execute("DELETE FROM locks WHERE task=?", (task["id"],))
            db.execute("INSERT INTO tasks(id,body,status,folder,updated) VALUES(?,?,?,?,?)",
                       (task["id"], json.dumps(task), "waiting", os.path.normcase(task["folder"]), now()))
        return self.emit(task["id"])

    def edit(self, identity, patch, expected_updated_at):
        """Replace a dormant task under CAS, preserving attempts and completion evidence."""
        fields = {"title", "prompt", "owner", "folder", "harness", "model", "effort", "permissionMode", "transport",
                  "needs", "requiresGpu", "heavy", "limits", "completionEvidence", "routingProfile", "mode"}
        if not isinstance(patch, dict) or not patch or set(patch) - fields:
            raise ValueError("Supply a nonempty patch of editable task fields")
        if not isinstance(expected_updated_at, str) or not expected_updated_at:
            raise ValueError("Read nightshift.tasks and supply the task's expectedUpdatedAt")
        with self.lock, self.connect() as db:
            db.execute("BEGIN IMMEDIATE")
            rows = db.execute("SELECT * FROM tasks").fetchall()
            row = next((item for item in rows if item["id"] == identity), None)
            if row is None:
                raise ValueError("Unknown task")
            if row["updated"] != expected_updated_at:
                raise ValueError("Task changed. Read nightshift.tasks and retry with its current updatedAt")
            if row["status"] not in {"waiting", "blocked"} or row["run_id"] or row["evidence"]:
                raise ValueError("Only dormant tasks without a harness attempt or completed evidence can be edited")
            if db.execute("SELECT 1 FROM attempts WHERE task=?", (identity,)).fetchone():
                raise ValueError("A task with a recorded attempt cannot be edited; create a new task")
            original = json.loads(row["body"])
            task = self.prepare({**original, **patch, "id": identity})
            if "mode" not in original and "mode" not in patch:
                task.pop("mode", None)
                task.pop("notBefore", None)
            graph = {item["id"]: body for item in rows if (body := readable(item["body"])) is not None}
            graph[identity] = task
            self.validate_graph([identity], graph)
            db.execute("UPDATE tasks SET body=?,folder=?,armed=0,updated=? WHERE id=?",
                       (json.dumps(task), os.path.normcase(task["folder"]), now(), identity))
        return self.emit(identity)

    def tick(self, identity, evidence):
        with self.lock:
            task = self.get(identity)
            if not task:
                raise ValueError("Unknown task")
            if task["status"] == "done":
                if self.check_evidence(task, evidence) != task["evidence"]:
                    raise ValueError("Completed task evidence is immutable")
                return task
            if any(not self.get(need) or self.get(need)["status"] != "done" for need in task["needs"]):
                raise ValueError("Prerequisites are not done")
            if task["status"] == "running" and (not task.get("runId") or self.broker.get_run(task["runId"])["state"] != "completed"):
                raise ValueError("Wait for the running harness to complete before ticking")
            return self.complete(identity, self.check_evidence(task, evidence))

    def complete(self, identity, checked):
        """Release dependents only after an observed outcome witness."""
        if not checked.get("verified"):
            raise ValueError("Completion requires an observed task-matching outcome")
        if checked.get("verifiedBy") == "laya" or (checked.get("evidence") or {}).get("type") == "laya":
            raise ValueError("Report classification cannot complete a task")
        from .version_loop import nightshift_record
        task = self.get(identity)
        delivery = nightshift_record(task, {"runId": task.get("runId") or identity, "state": "completed"}, checked=checked)
        with self.lock:
            with self.connect() as db:
                db.execute("UPDATE tasks SET status='done',evidence=?,reason=NULL,updated=? WHERE id=?",
                           (json.dumps(checked), now(), identity))
                db.execute("DELETE FROM locks WHERE task=?", (identity,))
            result = {**self.emit(identity), "bestSoFar": {k: delivery[k] for k in ("version", "why", "cards")}}
            self.resources.release(identity)
            self.dispatch()
            return result

    def accept(self, identity):
        """The person says this task is done: they looked at the result, or it was theirs to do. Kept as their word, never
        as a passed check. Only their own click reaches this (neyvia_nightshift); agents tick with observed evidence."""
        with self.lock:
            task = self.get(identity)
            if not task:
                raise ValueError("This task is no longer on the list.")
            if task["status"] == "done":
                return task
            if task["status"] == "running":
                raise ValueError("This task is still running. Wait until it ends, or stop it first.")
            if task.get("completionEvidence") or identity.endswith(":verify-all"):
                raise ValueError("This task has its own check. It counts as done when that check passes, so check the result again.")
            chat = None
            if task.get("runId"):
                try:
                    chat = self.broker.get_run(task["runId"]).get("sessionId")
                except Exception as exc:
                    if getattr(exc, "code", None) != "run_not_found":
                        raise
            said = {"type": "owner", "ownerAccepted": True, "verified": False, "basis": "person", "note": "You marked it done.", "at": now(),
                    **({"runId": task["runId"]} if task.get("runId") else {}), **({"sessionId": chat} if chat else {})}
            self.resources.release("capacity:" + identity)
            from .nightshift_resume import clear
            clear(self, identity)
            with self.connect() as db:
                db.execute("UPDATE tasks SET status='done',armed=0,evidence=?,reason=NULL,updated=? WHERE id=?", (json.dumps(said), now(), identity))
                db.execute("DELETE FROM locks WHERE task=?", (identity,))
            self.resources.release(identity)
            result = self.emit(identity)
            self.dispatch()
            return result

    def remove(self, identity):
        """Take a task off the list because the person asked. Its chat, its files and what it used stay where they are."""
        with self.lock:
            task = self.get(identity)
            if not task:
                return {"id": identity, "removed": True}
            if task["status"] == "running":
                raise ValueError("This task is still running. Stop it first, then remove it.")
            if task.get("missionId"):
                raise ValueError("This task belongs to a team, so it cannot be removed on its own.")
            others = [other for other in self.tasks() if identity in other["needs"]]
            waiting = next((other for other in others if other["status"] != "done"), None)
            if waiting:
                raise ValueError(f"“{waiting['title']}” starts after this task. Change that first, then remove this one.")
            self.resources.release("capacity:" + identity)
            self.resources.release(identity)
            with self.connect() as db:
                for other in others:  # finished ones: they no longer point at a task that is gone
                    body = json.loads(db.execute("SELECT body FROM tasks WHERE id=?", (other["id"],)).fetchone()["body"])
                    body["needs"] = [need for need in body["needs"] if need != identity]
                    db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), other["id"]))
                for table, key in (("tasks", "id"), ("locks", "task"), ("waits", "task")):
                    db.execute(f"DELETE FROM {table} WHERE {key}=?", (identity,))
            from .neyvia_notify import settle_task
            settle_task(self, identity)
            self.bus.emit("nightshift.task.removed", {"id": identity})
            self.dispatch()
            return {"id": identity, "removed": True}

    def check_evidence(self, task, evidence):
        from .nightshift_evidence import check
        return check(self, task, evidence)

    def needs_review(self, identity, reason, laya=None):
        """Release the attempt's lock, but never release its dependent tasks.

        Every needs_review item gets LAYA's verdict on the worker's report (nightshift_review): the pre-sort's when it
        made this decision (``laya``), otherwise an advisory one attached in the background."""
        task = self.get(identity)
        body = {key: value for key, value in (task or {}).items() if key not in {"status", "armed", "runId", "evidence", "reason", "updatedAt", "laya"}}
        if laya:
            body["laya"] = laya
        with self.connect() as db:
            if task:
                db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), identity))
            db.execute("UPDATE tasks SET status='needs_review',armed=0,evidence=NULL,reason=?,updated=? WHERE id=?",
                       (reason, now(), identity))
            db.execute("DELETE FROM locks WHERE task=?", (identity,))
        self.resources.release(identity)
        result = self.emit(identity)
        if task and not laya:
            from .nightshift_review import attach
            self.spawn(attach, (self, identity), "nightshift-review-" + identity)
        return result

    def block(self, identity, reason):
        with self.lock:
            return self._block(identity, reason)

    def _block(self, identity, reason):
        task = self.get(identity)
        if not task:
            raise ValueError("Unknown task")
        if task["status"] == "done":
            raise ValueError("Completed task evidence is immutable")
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("A blocked reason is required")
        if task["status"] == "running" and task.get("runId"):
            try:
                run = self.broker.get_run(task["runId"])
            except Exception as exc:
                if getattr(exc, "code", None) != "run_not_found":
                    raise
                run = {"state": "interrupted"}
            if run["state"] not in {"completed", "failed", "interrupted", "cancelled"}:
                raise ValueError("Stop the active harness before releasing its folder lock")
        with self.connect() as db:
            db.execute("UPDATE tasks SET status='blocked',armed=0,reason=?,updated=? WHERE id=?", (reason, now(), identity))
            db.execute("DELETE FROM locks WHERE task=?", (identity,))
        self.resources.release(identity)
        return self.emit(identity)

    def stop(self, identity, reason="Stopped by owner"):
        with self.lock:
            task = self.get(identity)
            if not task:
                raise ValueError("Unknown task")
            if task["status"] == "done":
                return task
            with self.connect() as db:
                db.execute("UPDATE tasks SET armed=0,reason=?,updated=? WHERE id=?", (reason, now(), identity))
            self.resources.release("capacity:" + identity)
            from .nightshift_resume import clear
            clear(self, identity)
            self.emit(identity)
            if task["status"] == "running" and task.get("runId"):
                try:
                    self.broker.stop(task["runId"])
                except Exception as exc:
                    # A launch still being claimed observes the disarm in on_event.
                    if getattr(exc, "code", None) != "run_not_found":
                        raise
            elif task["status"] != "done":
                self.block(identity, reason)
            return self.get(identity)

    def _do_over(self, task):
        """The person has a finished or stopped task done again: a run of its own, the earlier one kept in its history.

        What the last run left on the task (its session to resume, the verdict on its report, its evidence) is not carried
        into the new one, and tasks that need this one wait for how the new run ends."""
        self.resources.release("capacity:" + task["id"])
        left = {"status", "armed", "runId", "evidence", "reason", "updatedAt", "laya", "resume", "capacityRetries", "evidenceBefore"}
        body = {key: value for key, value in task.items() if key not in left}
        if task.get("runId"):
            body["earlierRuns"] = [*(task.get("earlierRuns") or []),
                                   {"runId": task["runId"], "endedAt": task.get("updatedAt"), "reason": task.get("reason")}][-20:]
        with self.connect() as db:
            db.execute("UPDATE tasks SET body=?,armed=1,status='waiting',run_id=NULL,evidence=NULL,reason=NULL,updated=? WHERE id=?",
                       (json.dumps(body), now(), task["id"]))
        self.emit(task["id"])
        from .neyvia_notify import settle_task
        settle_task(self, task["id"])  # "have a look" is answered

    def _new_rounds(self, task):
        """Asked again after its rounds were used up, a task begins new ones instead of being refused at once."""
        from .version_loop import nightshift_rounds_ended
        try:
            if not nightshift_rounds_ended(task):
                return
        except (OSError, sqlite3.Error):
            return  # the launch says so itself
        with self.connect() as db:
            body = json.loads(db.execute("SELECT body FROM tasks WHERE id=?", (task["id"],)).fetchone()[0])
            body["again"] = int(body.get("again") or 0) + 1
            db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), task["id"]))

    def lend(self, identities, marker):
        """Who gave these tasks their full access: Danger mode (``marker``), or the person themselves (None)."""
        for identity in identities:
            with self.connect() as db:
                row = db.execute("SELECT body FROM tasks WHERE id=?", (identity,)).fetchone()
                body = json.loads(row[0]) if row else {}
                if body.get("lent") != marker:
                    body = {**{key: value for key, value in body.items() if key != "lent"}, **({"lent": marker} if marker else {})}
                    db.execute("UPDATE tasks SET body=? WHERE id=?", (json.dumps(body), identity))

    def start(self, identities, *, validate_only=False, again=False):
        """Arm these tasks. ``again``: the person named them one by one, so one that waits for their look is done over
        (a plan that goes on leaves such a task as it is)."""
        if not isinstance(identities, list) or not identities:
            raise ValueError("Select task IDs to start; import never starts tasks implicitly")
        with self.lock:
            selected = [self.get(identity) for identity in identities]
            if any(task is None for task in selected):
                raise ValueError("Unknown task")
            self.validate_graph(identities)
            if not validate_only:
                selected = [self._where_the_data_is(task) for task in selected]
            for task in selected:
                if task["owner"] == OWNER:
                    continue
                if task["harness"] not in {"codex", "claude-code", "neyvia", "opencode"}:
                    raise ValueError("Unsupported harness; no provider substitution")
                workspace_for(self.root).safe_path(task["folder"], allow_live=True)
                if not Path(task["folder"]).is_dir():
                    raise ValueError("Task folder does not exist")
                from .neyvia_workspace_tools import harness_mode
                harness_mode(task["harness"], task["permissionMode"])
            if validate_only:
                return {"tasks": selected}
            for task in selected:
                if task["owner"] == OWNER:
                    continue
                if again and task["status"] in {"needs_review", "blocked"}:
                    self._new_rounds(task)
                if again and task["status"] == "needs_review":
                    self._do_over(self.get(task["id"]))
                    continue
                if again and task["status"] == "blocked" and self._never_began(task) is not None:
                    self._forget_unstarted(self.get(task["id"]), None)  # it can only begin from its beginning
                    continue
                with self.connect() as db:
                    db.execute("UPDATE tasks SET armed=1, status=CASE WHEN status='blocked' THEN 'waiting' ELSE status END WHERE id=?",
                               (task["id"],))
            self.dispatch()
        from .nightshift_board import page
        return page(self)

    def _where_the_data_is(self, task):
        """A task that ran or stopped in the program's folder while the data still was there starts where the data is now,
        and one that continues its chat starts where that chat goes on."""
        from .connected_sessions.projectless import here
        from .service_handover import goes_on_in_a_chat, now_at, task_in
        folder = str((here if goes_on_in_a_chat(task) else now_at)(self.root, task["folder"]))
        if folder == str(Path(task["folder"])) or task["status"] not in {"waiting", "blocked", "needs_review"}:
            return task
        with self.connect() as db:
            body = json.loads(db.execute("SELECT body FROM tasks WHERE id=?", (task["id"],)).fetchone()[0])
            db.execute("UPDATE tasks SET body=?,folder=? WHERE id=?", (json.dumps(task_in(body, folder)), os.path.normcase(folder), task["id"]))
        return self.get(task["id"])

    def validate_graph(self, identities, tasks=None):
        tasks = tasks if tasks is not None else {task["id"]: task for task in self.tasks()}
        visited = set()
        def visit(identity, path):
            if identity not in tasks:
                raise ValueError("Missing prerequisite: " + identity)
            if identity in path:
                raise ValueError("Cyclic prerequisites")
            if identity in visited:
                return
            for need in tasks[identity]["needs"]:
                visit(need, path | {identity})
            visited.add(identity)
        for identity in identities:
            visit(identity, set())

    def dispatch(self):
        with self.lock:
            if self.closed.is_set():
                return
            try:  # suggestions given to Night Shift (and auto-eligible ones while a night is live) become its next tasks
                from .neyvia_suggest import feed
                feed(self)
            except Exception as exc:  # noqa: BLE001 - a bad suggestion never stops the board
                import logging
                logging.getLogger(__name__).warning("Night Shift could not take suggestions: %s", exc)
            tasks = self.tasks()
            done = {task["id"] for task in tasks if task["status"] == "done"}
            running = self.resources.with_questions([task for task in tasks if task["status"] == "running"])
            for task in tasks:
                if task["status"] != "waiting" or not task["armed"] or task["owner"] == OWNER or not set(task["needs"]) <= done:
                    continue
                from .nightshift_resume import blocked_until
                if blocked_until(task):
                    continue  # waiting for model capacity; its timer wakes the dispatcher when the retry is due
                from .autonomous_policy import wait_reason
                reason = wait_reason(self, task) or self.resources.wait_reason(task, running)
                if task.get("missionId"):
                    from .neyvia_missions import admission, remaining_limits
                    reason = admission(self, task["missionId"]) or reason
                folder = folder_lock_key(task["folder"])
                reason = reason or self.resources.folder_hold(folder, running, task)
                if reason:
                    if task.get("reason") != reason:
                        with self.connect() as db:
                            db.execute("UPDATE tasks SET reason=? WHERE id=?", (reason, task["id"]))
                        self.resources.note_wait(task["id"], reason)
                        self.emit(task["id"])
                    continue
                if task.get("missionId"):
                    task["limits"] = remaining_limits(self, task)
                effective_limits = self.resources.remaining_limits(task)
                from .nightshift_evidence import baseline
                try:
                    task["evidenceBefore"] = baseline(self, task)
                except (ValueError, OSError) as exc:
                    self.needs_review(task["id"], "Completion contract cannot be observed: " + str(exc))
                    continue
                # Persist an attempt ID before contacting the harness. A crash is never resent.
                run_id = "night-" + uuid.uuid4().hex
                with self.connect() as db:
                    db.execute("BEGIN IMMEDIATE")
                    if db.execute("SELECT 1 FROM locks WHERE folder=?", (folder,)).fetchone():
                        continue
                    db.execute("INSERT INTO locks VALUES(?,?)", (folder, task["id"]))
                    db.execute("UPDATE tasks SET body=?,status='running',run_id=?,reason=NULL,updated=? WHERE id=?",
                               (json.dumps({k: v for k, v in task.items() if k not in {"status", "armed", "runId", "evidence", "reason", "updatedAt"}}),
                                run_id, now(), task["id"]))
                    db.execute("INSERT INTO attempts(run_id,task) VALUES(?,?)", (run_id, task["id"]))
                task = self.get(task["id"])
                self.resources.end_wait(task["id"])
                from .nightshift_ledger import record
                record(self, task, effective_limits)
                running.append(task)
                self.emit(task["id"])
                self.spawn(self.launch, (task,), "nightshift-" + task["id"])

    def launch(self, task):
        try:
            from .version_loop import nightshift_instructions
            try:
                notes = [nightshift_instructions(task)]
            except (OSError, sqlite3.Error):
                with self.connect() as db:
                    earlier = db.execute("SELECT count(*) FROM attempts WHERE task=? AND run_id<>?", (task["id"], task["runId"])).fetchone()[0]
                if earlier:
                    raise
                notes = [""]  # a first run has no earlier version to go by
                import logging
                logging.getLogger(__name__).warning("Night Shift could not open the kept versions for %s", task["id"], exc_info=True)
            if not self.get(task["id"])["armed"]:
                from .nightshift_ledger import finish
                finish(self, task)
                self.block(task["id"], self.get(task["id"])["reason"])
                self.dispatch()
                return
            from .danger_access import still
            if still(self.root, task["permissionMode"], task.get("lent")) != task["permissionMode"]:
                raise ValueError("Danger mode gave this task its full access, and it is off now, so the task did not start. "
                                 "Start it again to give it full access yourself, or choose less access for it.")
            from .neyvia_workspace_tools import harness_mode
            from .nightshift_resources import start_model
            from .resource_admission import works_for
            works_for(self.broker, task["runId"], task.get("askedFor"))
            options = {"model": start_model(task), "effort": task.get("effort"), "transport": task.get("transport"),
                       "parentSessionId": task.get("parentSessionId"),
                       "permissionMode": harness_mode(task["harness"], task["permissionMode"]),
                       **({} if task.get("lent") else {"accessFrom": "person"})}
            if task["harness"] == "claude-code" and task["permissionMode"] in {"read-only", "plan"}:
                # Read-only Claude Code work runs under the broker's quiet look-only scope (dontAsk, write/shell/web tools
                # off, Neyvia's read tools only), not plan mode, which runs Haiku as Sonnet and stops at ExitPlanMode.
                options["toolScope"] = ({"name": "read-only", "preserveModel": True} if task.get("mode") == "autonomous"
                                        else {"name": "read-only", "quiet": True})
            if (task.get("resume") or {}).get("sessionId"):
                from .nightshift_resume import resume_run
                run = resume_run(self, task, options, notes)  # capacity came back: continue the same session
            elif (task.get("continueChat") or {}).get("sessionId"):
                # An approved initiative step for one of the owner's chats (nightshift_initiative): it runs in that chat.
                from .connected_sessions.authors import automation
                from .autonomous_policy import prompt as task_prompt
                run = self.broker.send(task["continueChat"]["sessionId"], task_prompt(task, notes=notes), task["runId"], options,
                                       sender=automation("nightshift", task["id"]))
            else:
                from .autonomous_policy import prompt as task_prompt
                if task.get("missionId"):
                    # T6 (15 Oct): a mission's fading memory wakes every worker (constant-size, age-faded, zoomable).
                    try:
                        from .fading_tools import wake_packet_text
                        packet = wake_packet_text(self.root, "mission:" + str(task["missionId"]), chat={
                            "app": task["harness"], **({"models": [options["model"]]} if options["model"] else {})})
                    except (OSError, ValueError):
                        packet = ""
                    notes.append(packet)
                from .connected_sessions.authors import automation
                from .connected_sessions.titles import task_creation
                run = self.broker.new(task["harness"], task["folder"], task_prompt(task, notes=notes), task["runId"], options,
                                      sender=automation("nightshift", task["id"]),
                                      creation=task_creation(task["title"], task["prompt"], task["folder"]))
            with self.connect() as db:
                db.execute("UPDATE tasks SET run_id=? WHERE id=?", (run["runId"], task["id"]))
                db.execute("UPDATE attempts SET run_id=? WHERE run_id=?", (run["runId"], task["runId"]))
            from .nightshift_ledger import rename_run
            rename_run(self, task["runId"], run["runId"])
            self.emit(task["id"])
            self.resources.watch(self.get(task["id"]))
            # A short task may finish before new() returns its session ID.
            self.finish_run(self.broker.get_run(run["runId"]))
        except Exception as exc:
            from .nightshift_ledger import finish
            finish(self, self.get(task["id"]))
            self.block(task["id"], str(exc))
            self.dispatch()

    def on_event(self, event):
        if self.closed.is_set():
            return
        # The connected broker owns question delivery, including Night Shift workers.
        if event.get("type") == "usage.updated":
            with self.connect() as db:
                db.execute("UPDATE attempts SET usage=? WHERE run_id=?", (json.dumps(event.get("usage")), event.get("runId")))
        if event.get("type") == "usage.updated" or (event.get("type") == "run.state" and event.get("state") in {"running", "queued"}):
            task = self._running(event.get("runId"))
            if task:
                action = (lambda: self.resources.watch(self.get(task["id"]))) if task["armed"] else (lambda: self.stop(task["id"], task["reason"]))
                self.spawn(action, name="nightshift-resources")
        if event.get("type") == "run.state" and event.get("state") in {"waiting_input", "waiting_approval"}:
            self.spawn(self.dispatch, name="nightshift-question")  # it works on nothing until the person answers: others may
        if event.get("type") == "run.state" and event.get("state") in {"completed", "failed", "interrupted", "cancelled"}:
            self.spawn(self.finish_run, (event,), "nightshift-completion")

    def finish_run(self, run):
        if run.get("state") not in {"completed", "failed", "interrupted", "cancelled"}:
            return
        presorted = None
        if run["state"] == "completed":
            # Read the report outside the board lock; this classification is advisory only.
            current = self._running(run.get("runId"))
            if current and current["armed"] and not current.get("completionEvidence"):
                from .nightshift_review import presort
                presorted = presort(self, current, run)
        with self.lock:
            task = self._running(run.get("runId"))
            if not task:
                return
            if run["state"] == "interrupted" and task["armed"] and run.get("neverSent"):
                # The service before this one ended only after this board was opened (else _recover_running does this).
                from .nightshift_ledger import finish
                finish(self, task)
                self.resources.release(task["id"])
                self._forget_unstarted(task, RESTART_BEGINS)
                self.dispatch()
                return
            if run["state"] != "completed" or not task.get("completionEvidence"):
                from .version_loop import nightshift_record
                try:
                    nightshift_record(task, run)
                except (OSError, sqlite3.Error):  # the copy is not kept; the task still ends as its run did
                    import logging
                    logging.getLogger(__name__).warning("Night Shift could not keep a version of %s", task["id"], exc_info=True)
            from .nightshift_ledger import finish
            finish(self, task)
            self.resources.release(task["id"])
            from .nightshift_resume import capacity_error, clear, schedule
            if not task["armed"]:
                clear(self, task["id"])
                self.block(task["id"], task["reason"] or "Stopped by owner")
            elif run["state"] == "completed" and not task.get("completionEvidence"):
                clear(self, task["id"])
                from .nightshift_review import presort
                laya = presorted or presort(self, task, run)
                self.needs_review(task["id"], NOT_CHECKED, laya=laya)
            elif run["state"] == "completed":
                clear(self, task["id"])
                try:
                    self.tick(task["id"], task["completionEvidence"])
                except Exception as exc:
                    from .version_loop import nightshift_record
                    nightshift_record(task, {**run, "error": str(exc)})
                    self.needs_review(task["id"], "Completion evidence rejected: " + str(exc))
            elif run["state"] in {"failed", "interrupted"} and capacity_error(run):
                schedule(self, task, run)  # the same session continues when capacity is back; never a blocked task
            elif run["state"] in {"failed", "interrupted", "cancelled"}:
                clear(self, task["id"])
                from .version_loop import task_stop
                self.block(task["id"], task_stop(run) or str(run.get("error") or run["state"]))
            self.dispatch()
            if not self.tasks("(status='running' OR status='waiting' AND armed)"):
                from .nightshift_memory import record_night  # the night went quiet: keep its recap in memory for later chats
                self.spawn(record_night, (self,), "nightshift-recap-memory")
            from .nightshift_ledger import observe_model  # the model that answered, beside the one asked for
            self.spawn(observe_model, (self, task["id"], run["runId"]), "nightshift-model-" + task["id"])
            if run["state"] == "completed" and task.get("colleague"):
                from .nightshift_colleagues import learn  # the colleague keeps the decisions its report marked "Remember:"
                self.spawn(learn, (self, task["id"]), "nightshift-colleague-" + task["id"])
            ended = self.get(task["id"]) or {}
            from .nightshift_initiative import OWNER_STOPS, enabled, scan
            if ended.get("status") == "blocked" and not str(ended.get("reason") or "").startswith(OWNER_STOPS) and enabled(self):
                self.spawn(scan, (self,), "nightshift-initiative")  # a failed run gets its proposed next step at once
        if task["id"].startswith("rsi-"):  # a self-improvement candidate's build finished: the loop verifies, decides, promotes
            from .rsi_loop import on_task_event
            self.spawn(on_task_event, (self, task["id"]), "rsi-loop-" + task["id"])

    def request(self, action, body, method):
        if action == "suggestions":
            from .neyvia_suggest import request
            return request(self, body)
        if action == "recap":  # the morning recap built from this board's receipts (nightshift_recap)
            from .nightshift_recap import request as recap
            return recap(self, body)
        if action == "recap_seen" and method == "POST":  # the owner's Got it on the recap, as its own tool (persisted; the recap then reports seen)
            from .nightshift_recap import mark_seen
            return mark_seen(self, (body or {}).get("at"))
        if action == "repair":  # a source-repair task verified by CL contracts (nightshift_repair)
            from .nightshift_repair import request as repair
            return repair(self, body, method)
        if action == "resources":
            return self.resources.policy() if method == "GET" else self.resources.update(body)
        if action == "scheduler":  # every reading admission weighs, with its time, and why each task waits
            return self.resources.state()
        if action == "initiative":  # proposed next steps and the daily self-measurement (nightshift_initiative)
            from .nightshift_initiative import request as initiative
            return initiative(self, body)
        if action == "colleagues":  # Builder, Reviewer, Designer, Tester per project (nightshift_colleagues)
            from .nightshift_colleagues import request as colleagues
            return colleagues(self, body)
        if action == "recipes":  # saved successful orchestrations, rerun in one click (nightshift_recipes)
            from .nightshift_recipes import request as recipes
            return recipes(self, body)
        if method == "GET" and action == "tasks":
            from .nightshift_board import page
            return page(self, body)
        if method == "GET" and action == "task":
            task = self.get(body["id"])
            if task is None:
                raise ValueError("Unknown task")
            return task
        if method == "GET" and action == "summary":
            from .nightshift_summary import summary
            return summary(self, brief=(body or {}).get("brief") is True)
        if method != "POST":
            raise ValueError("Unknown Night Shift route")
        if action == "create":
            return self.create(body)
        if action in {"edit", "reparent"}:
            patch = {"needs": body["needs"]} if action == "reparent" else body["patch"]
            return self.edit(body["id"], patch, body.get("expectedUpdatedAt"))
        if action == "begin":
            from .nightshift_ledger import begin
            result = begin(self)
            self.dispatch()
            return result
        if action == "tick":
            return self.tick(body["id"], body["evidence"])
        if action == "start":
            marker = LENT.get()
            LENT.set(None)
            self.lend(body["ids"], marker)
            return self.start(body["ids"], again=True)
        if action == "block":
            return self.block(body["id"], body["reason"])
        if action == "stop":
            return self.stop(body["id"])
        if action == "import":
            from .nightshift_import import import_board
            return import_board(self, body)
        raise ValueError("Unknown Night Shift route")


_services = {}
_lock = threading.Lock()


def folder_lock_key(folder):
    path = Path(folder).resolve()
    # Nested working directories in one checkout still share the same write lock.
    repository = next((parent for parent in (path, *path.parents) if (parent / ".git").exists()), path)
    return os.path.normcase(str(repository))


def recover_at_start(root, backend):
    """Run when the service starts: a board that exists is opened now, so its recovery (``_recover_running``) does not
    wait for someone to open Night Shift. No board, nothing to do (none is created)."""
    if not (state_root(root) / ".agent_control" / "nightshift.sqlite3").is_file():
        return None
    return nightshift_for(root, backend)


def nightshift_for(root, backend):
    key = str(state_root(root))
    with _lock:
        if key not in _services:
            _services[key] = NightShift(root, backend)
        return _services[key]


def refresh_settings(root):
    """Apply changed limits to an already-live scheduler without creating one."""
    with _lock:
        service = _services.get(str(state_root(root)))
    if service is not None:
        with service.lock:
            for task in service.tasks():
                if task["status"] == "running" and task.get("runId"):
                    service.resources.watch(task)
            service.dispatch()
