"""One cached, read-only agent graph for the pane, CL and native clients.

No scheduler or provider poller is started here. Source owners retain control;
their persisted records and the connected broker's cached inventory are read.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

from .ui_command_bus import now
from .summary_meaning import ended_label, proof
from .summary_signals import card_words

STATES = {"working", "waiting", "asking", "done", "failed", "stopped", "ended", "unknown"}


def state(value):
    return {"running": "working", "queued": "working", "starting": "working", "active": "working",
            "merging": "working", "checking": "working", "waiting_approval": "waiting", "waiting_input": "waiting",
            "blocked": "waiting", "needs_review": "waiting", "conflict": "waiting", "paused": "waiting", "completed": "done",
            "finished": "done", "merged": "done", "settled": "done", "ready": "done", "ok": "done",
            "error": "failed", "checks_failed": "failed", "interrupted": "stopped", "cancelled": "stopped",
            "idle": "done"}.get(value, value if value in STATES else "unknown")


def new_tokens(usage):
    if not isinstance(usage, dict):
        return None
    total, cached = usage.get("totalTokens"), usage.get("cachedInputTokens")
    if type(total) is int and type(cached) is int and 0 <= cached <= total:
        return total - cached
    return None


def stamp(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def node(identity, source, title, raw, *, parent=None, app="neyvia", session=None, run=None):
    started = raw.get("startedAt") or raw.get("since") or raw.get("createdAt")
    ended = raw.get("finishedAt") or raw.get("updatedAt")
    status = state(raw.get("state") or raw.get("status"))
    attention = raw.get("attention") or {}
    request_open = bool(attention.get("relevant")) if "relevant" in attention else bool(
        status in {"waiting", "asking"} and (raw.get("pendingRequest") or raw.get("question") and not raw.get("answer")))
    if status in {"waiting", "asking"} and not request_open:
        status = "unknown"
    start = stamp(started)
    end = stamp(ended) if status in {"done", "failed", "stopped", "ended"} else time.time()
    activity = raw.get("activity") or raw.get("lastActivity") or raw.get("reason")
    if activity == "Writing a reply" and status in {"done", "failed", "stopped", "ended"}:
        # The tail's live phrase outlives the turn; a finished card must not claim it is still writing.
        activity = "Reply written"
    # When the owner last showed life: its latest tool/plan event, else its last saved update. The pane turns a
    # "working" row that has been silent for minutes into "Quiet for Nm", so a wedged run is visible, never guessed.
    last = raw.get("lastActivityAt") or raw.get("updatedAt") or raw.get("finishedAt") or started
    return {"id": identity, "parentId": parent, "source": source, "app": app or "neyvia", "title": title or identity,
            "state": status, "activity": activity, "activityPending": bool(raw.get("activityPending")) and not activity,
            "attention": attention, "requestOpen": request_open,
            "lastUserAt": raw.get("last_user_at"), "lastAssistantAt": raw.get("last_assistant_at"), "statusSince": raw.get("status_since"),
            **({"outcomeLabel": ended_label(raw.get("lastReport") or activity),
                "proof": proof(raw.get("lastReport") or activity)} if status == "done" else {}),
            "lastActivityAt": last if isinstance(last, str) else None,
            "project": raw.get("project") or raw.get("folder") or raw.get("cwd") or raw.get("repo"),
            "worktree": raw.get("worktree") or raw.get("cwd"), "branch": raw.get("branch") or raw.get("git_branch"), "model": raw.get("model"),
            "startedAt": started, "elapsedSeconds": max(0, end - start) if start and end else None,
            "newTokens": new_tokens(raw.get("usage")), "sessionId": session, "runId": run,
            "actions": {"chat": bool(session), "watch": bool(session or run), "message": False, "stop": None}}


def plan_view(plan):
    """An agent's recorded checklist for its card: step text and state only, never a percentage (track, idea 58)."""
    rows = [item for item in (plan or {}).get("items") or [] if isinstance(item, dict) and item.get("text")]
    if not rows:
        return None
    return {"items": [{"text": str(item.get("active") if item.get("status") == "in_progress" and item.get("active") else item["text"])[:240],
                       "status": item.get("status") if item.get("status") in {"pending", "in_progress", "completed"} else "pending"}
                      for item in rows[:30]],
            "more": max(0, len(rows) - 30), "updatedAt": (plan or {}).get("updatedAt")}


def check_graph(result):
    """Executable agents.live-overview contract, checked on every real read."""
    nodes, edges = result["nodes"], result["edges"]
    by_id = {row["id"]: row for row in nodes}
    assert len(by_id) == len(nodes), "Overview repeated an agent identity"
    for row in nodes:
        assert row["state"] in STATES
        assert row["newTokens"] is None or type(row["newTokens"]) is int and row["newTokens"] >= 0
        path, parent = {row["id"]}, row.get("parentId")
        while parent:
            assert parent in by_id and parent not in path, "Overview parent is missing or cyclic"
            path.add(parent)
            parent = by_id[parent].get("parentId")
    assert all(edge["from"] in by_id and edge["to"] in by_id for edge in edges)
    # Pieces of work: a helper's lead and its piece of work are rows of this same reading, the piece is led by a row
    # that is its own top, and every estimate is a measured number with the time it was measured.
    for row in nodes:
        assert not row.get("leadId") or row["leadId"] in by_id and row["leadId"] != row["id"], "Helper lead is missing"
        assert not row.get("workId") or by_id.get(row["workId"], {}).get("workId") == row["workId"], "Piece of work has no lead"
        eta = row.get("eta")
        assert eta is None or isinstance(eta.get("remainingSeconds"), (int, float)) and eta.get("at"), "Estimate without a measurement"
        assert not row.get("waits") or row["waits"].get("kind") in {"you", "gpu", "capacity", "chat", "other"} and row["waits"].get("text")
    assert all(len(entry["ids"]) > 1 and all(key in by_id for key in entry["ids"]) for entry in result.get("duplicates") or [])
    agents = [row for row in nodes if row.get("isAgent", True)]
    assert result["totals"]["working"] == sum(row["state"] == "working" for row in agents)
    assert result["totals"]["waiting"] == sum(row["state"] in {"waiting", "asking"} for row in agents)


class Overview:
    def __init__(self, service):
        self.service = service
        self.lock = threading.Lock()
        self.value = None
        self.built = 0
        self.refreshing = False
        self.last_event = 0
        service.broker().add_event_listener(self.changed)
        if os.environ.get("NEYVIA_SUMMARY_FILL", "1") != "0":
            # Chats nobody has opened still get a summary: a bounded background pass (story_summary_fill).
            from .story_summary_fill import start as start_summary_fill
            start_summary_fill(service)

    def changed(self, event):
        if event.get("type") not in {"session.updated", "run.state", "run.updated", "usage.updated", "item.upsert", "item.delta", "item.updated", "item.completed", "digest.updated"}:
            return
        # A burst of tool/token events costs at most one invalidation per second.
        with self.lock:
            if time.monotonic() - self.last_event < 1:
                return
            self.last_event = time.monotonic()
            self.built = 0
        self.service.bus.emit("agents.overview.changed", {"at": now()})

    def read(self):
        with self.lock:
            if self.value is None:
                self.value = {"at": None, "nodes": [], "edges": [], "totals": {"working": 0, "waiting": 0,
                              "newTokensLastHour": None}, "limits": [], "sources": [], "loading": True}
            if not self.refreshing and time.monotonic() - self.built >= 3:
                self.refreshing = True
                threading.Thread(target=self.refresh, name="agents-overview", daemon=True).start()
            snapshot = {**self.value, "refreshing": self.refreshing}
        return current_snapshot(self.service.broker(), snapshot)

    def refresh(self):
        try:
            value = aggregate(self.service)
        except Exception as exc:  # preserve last observations with an explicit failed refresh
            with self.lock:
                self.value = {**self.value, "error": str(exc), "loading": False}
        else:
            signature = {k: value[k] for k in ("nodes", "edges", "totals")}
            signature["nodes"] = [{k: v for k, v in row.items() if k != "elapsedSeconds"} for row in value["nodes"]]
            digest = hashlib.sha256(json.dumps(signature, sort_keys=True).encode()).hexdigest()
            with self.lock:
                changed = digest != self.value.get("revision")
                self.value = {**value, "revision": digest, "loading": False}
            if changed:
                self.service.bus.emit("agents.overview.changed", {"revision": digest, "at": value["at"]})
        finally:
            with self.lock:
                self.built, self.refreshing = time.monotonic(), False


def current_snapshot(broker, snapshot):
    """Overlay cheap durable run facts on cached provider/tail observations.

    Start, Stop and answer transitions are control facts; they never wait for
    the three-second overview or ten-second provider cache to catch up.
    """
    from .connected_sessions.attention import current_run_reading, request_attention
    from .connected_sessions.runs import public_run
    from .connected_sessions.titles import visible_title
    nodes = [dict(row) for row in snapshot.get("nodes", [])]
    known = {row.get("sessionId") for row in nodes if row.get("source") == "sessions"}
    for run in broker.store.active():
        sid = run.get("sessionId")
        if not sid or sid in known or run.get("delivery"):
            continue
        summary = broker._summaries.get(sid)
        raw = {**(summary.public() if summary else {}), **public_run(run)}
        title = summary.title if summary else visible_title(str(run.get("taskText") or "Agent run").splitlines()[0])
        nodes.append(node("session:" + sid, "sessions", title, raw, app=run.get("app"), session=sid, run=run["runId"]))
        known.add(sid)
    latest = broker.store.latest_many([row["sessionId"] for row in nodes if row.get("source") == "sessions" and row.get("sessionId")])
    questions = broker.stored_questions() if hasattr(broker, "stored_questions") else {}
    for row in nodes:
        run = latest.get(row.get("sessionId")) if row.get("source") == "sessions" else None
        if not run or run.get("delivery"):
            continue
        reading = {"status": "working" if row["state"] == "working" else "idle",
                   "last_user_at": row.get("lastUserAt"), "status_since": row.get("statusSince")}
        attention = row.get("attention") or {}
        if run.get("state") in {"queued", "running", "waiting_input", "waiting_approval"} and not run.get("pendingRequest"):
            attention = request_attention(questions.get(row.get("sessionId")), run, row.get("lastUserAt"),
                                          session_status="working", last_message_at=row.get("lastAssistantAt"))
        effective, attention = current_run_reading(reading, run, attention)
        if attention.get("relevant"):
            effective = "waiting_input"
        row.update(state=state(effective), attention=attention, requestOpen=bool(attention.get("relevant")), runId=run["runId"])
        if row["state"] in {"waiting", "asking"} and not row["requestOpen"]:
            row["state"] = "unknown"
        if run.get("state") in {"completed", "failed", "interrupted", "cancelled"} and effective == run["state"]:
            row["lastActivityAt"] = run.get("updatedAt") or row.get("lastActivityAt")
            if row.get("activity") == "Writing a reply":
                row["activity"] = "Reply written"
    agents = [row for row in nodes if row.get("isAgent", True)]
    totals = {**snapshot.get("totals", {}), "working": sum(row["state"] == "working" for row in agents),
              "waiting": sum(row["state"] in {"waiting", "asking"} for row in agents)}
    return {**snapshot, "nodes": nodes, "totals": totals}


_services = {}
_lock = threading.Lock()
_tail_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="agents-tail")


def overview(service):
    key = str(service.bus.root.resolve())
    with _lock:
        reader = _services.get(key)
        if reader is None:
            reader = _services[key] = Overview(service)
    return reader.read()


def aggregate(service):
    from .connected_sessions.dashboard import doing_now, running_inventory, subagents
    from .connected_sessions.live_limits import service_for
    from .connected_sessions.runs import public_run
    from .harness_mod_sessions import shown_id
    broker = service.broker()
    rows, edges, sources = {}, [], []
    from .claude_code_host import _swr, _swr_cache, _swr_lock

    def source(name, read):
        key = ("agents-source", str(broker.root), name)
        with _swr_lock:
            _swr_cache.setdefault(key, [None, 0.0, False])
        def compute():
            try:
                return {"value": read(), "at": now(), "error": None}
            except Exception as exc:
                with _swr_lock:
                    previous = _swr_cache.get(key, [None])[0]
                return {"value": (previous or {}).get("value", []),
                        "at": (previous or {}).get("at"), "error": str(exc)[:300]}
        cached = _swr(key, 10, compute)
        sources.append({"id": name, "available": bool(cached and not cached["error"]),
                        "at": cached["at"] if cached else None,
                        **({"error": cached["error"] if cached else "First observation pending"}
                           if not cached or cached["error"] else {})})
        return cached["value"] if cached else []

    inventory = source("sessions", lambda: running_inventory(broker)[0])
    # Recent owned runs keep completed/failed/stopped results inspectable. Active
    # inventory is never truncated by recency or by this history query.
    # Only what this loop reads of each recent run, picked inside SQLite: whole records are about 37 KB each, and
    # decoding 200 of them every refresh was most of this pane's share of the service's one interpreter (18 Dec).
    # The rows the pane shows get their whole records from latest_many below.
    picked = ", ".join(f"'{field}', json_extract(data, '$.{field}')" for field in
                       ("sessionId", "updatedAt", "app", "taskText", "workspaceRoot", "model"))
    with broker.store.connect() as db:
        try:
            recent = [json.loads(row[0]) for row in db.execute(
                f"SELECT json_object({picked}) FROM connected_session_runs ORDER BY started DESC LIMIT 200")]
        except sqlite3.OperationalError:  # a record SQLite cannot read: Python reads them, as before
            recent = [json.loads(row[0]) for row in db.execute("SELECT data FROM connected_session_runs ORDER BY started DESC LIMIT 200")]
    latest = {}
    for run in recent:
        latest.setdefault(run.get("sessionId"), run)
    seen = {row["id"] for row in inventory}
    for session, run in latest.items():
        if not isinstance(session, str):
            continue  # a queued new chat has not received its provider identity yet
        if session not in seen and (stamp(run.get("updatedAt")) or 0) > time.time() - 3600:
            # New owned turns must appear immediately, even while a provider's
            # inventory is refreshing. The run store is their actual authority.
            summary = broker.find_summary(session, refresh=False)
            inventory.append(summary.public() if summary else {
                "id": session, "app": run.get("app"), "title": (run.get("taskText") or "Agent run").splitlines()[0][:140],
                "cwd": run.get("workspaceRoot"), "model": run.get("model")})
            seen.add(session)
    latest.update(broker.store.latest_many([row["id"] for row in inventory]))
    inventory.sort(key=lambda row: (latest.get(row["id"], {}).get("state") not in
                                   {"queued", "running", "waiting_approval", "waiting_input"},
                                   row.get("status") != "working"))
    def read(session):
        # Share each tail across overview refreshes; a slow provider read cannot
        # spawn duplicate reads for the same session during an event burst.
        key = ("agents-tail", str(broker.root), session["id"])
        # Release QA M14: a tail not read yet is None, not an empty page, so its row says it is still being read
        # instead of "No activity line reported" (every row said so right after the service started).
        with _swr_lock:
            _swr_cache.setdefault(key, [None, 0.0, False])
        def compute():
            try:
                return _tail_pool.submit(broker.read, session["id"], limit=120).result()
            except Exception as exc:
                # A busy app (several native chats at once) fails a refresh now and then: keep the last good tail,
                # its step and its time, instead of reporting a working chat as quiet since its start.
                with _swr_lock:
                    last = (_swr_cache.get(key) or [None])[0]
                if last and not last.get("error"):
                    raise
                return {"items": [], "error": str(exc)[:160]}
        return _swr(key, 10, compute)
    pages = {session["id"]: read(session) for session in inventory}
    # A first read runs in the background and is never waited for: the overview returns what it has, marks the
    # unread rows, and says it is still reading so the pane asks again (the pending source drives its re-read).
    still_reading = any(page is None for page in pages.values())
    if still_reading:
        sources.append({"id": "activity", "available": False, "at": None, "error": "First observation pending"})
    for session in inventory:
        identity = "session:" + session["id"]
        # The persisted latest turn is already in this one query. Do not recover
        # old turns or refresh every provider summary during an aggregate read.
        run = public_run(latest[session["id"]]) if session["id"] in latest else {}
        pending = pages[session["id"]] is None
        page = pages[session["id"]] or {}
        error = page.get("error")
        doing = (doing_now(page.get("items") or [], page.get("plan")) or {}) if not error else {}
        activity = "Activity unavailable: " + error[:160] if error else doing.get("text")
        # The newest of: the latest tool/plan event, the run's own update and the session's last saved change.
        seen = [value for value in (doing.get("at"), run.get("lastActivityAt"), run.get("updatedAt"), session.get("updated_at"), session.get("status_since")) if isinstance(value, str)]
        attention = (page.get("session") or session).get("attention") or {}
        current = page.get("session") or session
        from .connected_sessions.attention import current_run_reading
        effective, attention = current_run_reading(current, run, attention)
        # When this turn began: its run's own start, unless the chat has gone on without that run since. Not when the
        # chat was made: that can be days before.
        began = (run.get("startedAt") if effective == run.get("state") else None) or session.get("status_since") or session.get("last_user_at")
        if attention.get("relevant"):
            effective = "waiting_input"
        raw = {**session, **run, "state": effective, "attention": attention,
               "lastReport": next((card_words(item.get("data", {}).get("text"))[:4096] for item in reversed(page.get("items") or [])
                                   if item.get("kind") == "assistant" and isinstance(item.get("data"), dict)), ""),
               "startedAt": began, "activity": activity,
               "activityPending": pending,
               "lastActivityAt": max(seen, key=lambda value: stamp(value) or 0) if seen else None}
        row = rows[identity] = node(identity, "sessions", session.get("title"), raw, app=session.get("app"),
                                    session=session["id"], run=run.get("runId"))
        # A background chat (codex exec, a harness run) is not in the sidebar, so the footer's "N chats working"
        # cannot count it; the pane says how many of its working rows are such chats instead of disagreeing silently.
        row["background"] = bool(session.get("background"))
        # The chat that started this one (a helper's lead) and what its turn is held on (capacity, room on this PC):
        # read by agents_overview_work into pieces of work and waits.
        row["leadSessionId"] = shown_id(run.get("parentSessionId")) or None  # a folded report chat's chat
        row["createdAt"] = session.get("created_at")  # when the chat began (startedAt follows its current turn)
        row["runWaiting"] = run.get("waiting") if isinstance(run.get("waiting"), dict) else None
        row["plan"] = plan_view(page.get("plan")) if not pending and not error else None
        # Reuse Story's producer and cache, not a second template for this pane.
        if not pending and not error:
            from .chat_sharing import recaps_by_themselves
            from .connected_story import moments
            from .connected_story_account import account
            from .connected_story_summary import summary as story_summary
            items = page.get("items") or []
            story_rows = moments(items, [])
            row["storySummary"] = story_summary(service.bus.root, session["id"], items, story_rows,
                                                account(items, story_rows),
                                                not bool(page.get("has_earlier") or page.get("hasEarlier") or page.get("truncated")),
                                                overview=True, notify=broker._publish,
                                                models=(session.get("model"), run.get("model")),
                                                provider=session.get("model_provider") or "",
                                                ask=recaps_by_themselves(service.bus.root))  # Home reads this list too
        row["actions"]["message"] = bool(run.get("canSteer") or session.get("app") in {"claude-code", "neyvia"})
        if run.get("canStop"):
            row["actions"]["stop"] = {"kind": "session", "id": run["runId"]}
        from .agents_overview_sources import session_subagents
        for child in session_subagents((page or {}).get("items") or [], raw, broker):
            child_id = identity + ":" + str(child["id"])
            child_row = node(child_id, "sessions", child["title"], {**child, "activity": child.get("now")},
                             parent=identity, app=row["app"], session=session["id"], run=row["runId"])
            # Subagent input/output alone cannot distinguish cache reads.
            child_row["newTokens"] = None
            child_row["project"] = row["project"]
            child_row["worktree"], child_row["branch"] = row["worktree"], row["branch"]
            if child.get("durationMs") is not None:
                child_row["elapsedSeconds"] = max(0, child["durationMs"] / 1000)
            child_row["actions"] = {**row["actions"], "message": False, "stop": None}
            child_row["plan"] = plan_view(child.get("plan"))
            rows[child_id] = child_row

    from .agents_overview_sources import orchestration
    orchestration(service, rows, edges, source)
    # Pieces of work (lead + helpers + reported sub-agents), estimates, the GPU queue, duplicates and waits.
    from .agents_overview_work import work as shape_work
    work = shape_work(service, broker, rows, source, node)
    # Rows the person removed (held, waiting, finished) stay out until they do something new; the rest get Remove.
    from .agents_switched_on import hide_removed
    removed = hide_removed(service, rows)
    for row in rows.values():
        if row.get("parentId"):
            edges.append({"from": row["parentId"], "to": row["id"], "kind": "parent"})
    # Message metadata is emitted by the real shared message boundary. No inbox
    # text is copied into this overview, and failed deliveries create no edge.
    with service.bus.connect() as db:
        messages = db.execute("SELECT payload FROM events WHERE action='agents.message.sent' ORDER BY id DESC LIMIT 100").fetchall()
    for (payload,) in messages:
        message = json.loads(payload)
        sender = (message.get("sender") or {}).get("identity") or message.get("from")
        if re.fullmatch(r"[0-9a-fA-F-]{8,64}", str(sender or "")):
            from .connected_sessions.claude_items import session_identity
            sender = session_identity(sender)
        a, b = "session:" + shown_id(str(sender)), "session:" + shown_id(str(message.get("to")))
        if a in rows and b in rows:
            edges.append({"from": a, "to": b, "kind": "messaged", "at": message.get("at")})
    from .usage_report import overview_usage
    usage = overview_usage(service.bus.root)
    session_tokens = usage.pop("sessionNewTokens", {})
    for row in rows.values():
        if row.get("sessionId") and row["newTokens"] is None and not row.get("parentId"):
            raw_id = row["sessionId"].rsplit(":", 1)[-1]
            key = next((key for key in session_tokens if key == raw_id or key.endswith(raw_id)), None)
            if key:
                row["newTokens"] = session_tokens[key]
    # Plain reports: each chat's newest turn summary (with checked / claimed / felt lines) and whether Paul has read it.
    from .plain_reports import latest as latest_turns
    turns = {sid: row for sid, row in latest_turns(service.bus.root).items() if row.get("at", 0) > time.time() - 7 * 86400}
    for row in rows.values():
        if row.get("sessionId") and not row.get("parentId") and row["sessionId"] in turns:
            row["turnSummary"] = turns[row["sessionId"]]
    # Waiting on Paul: the newest thing each chat decided on its own (or held for him) in the last day stays on its row.
    from .waiting_agents import decisions as waiting_decisions
    newest_decision: dict[str, dict] = {}
    for decision in waiting_decisions(service.bus.root, since=time.time() - 86400, limit=200):
        newest_decision.setdefault(decision["sessionId"], decision)
    for row in rows.values():
        if row.get("sessionId") in newest_decision:
            decision = newest_decision[row["sessionId"]]
            row["decidedAlone"] = {key: decision.get(key) for key in ("id", "at", "held", "heldWhy", "choice", "question", "why", "kind")}
    agents = [row for row in rows.values() if row.get("isAgent", True)]
    result = {"at": now(), "nodes": list(rows.values()), "turns": turns, "edges": [e for e in edges if e["from"] in rows and e["to"] in rows],
              "totals": {"working": sum(row["state"] == "working" for row in agents),
                         "waiting": sum(row["state"] in {"waiting", "asking"} for row in agents),
                         "partial": any(not source["available"] for source in sources), **usage},
              "limits": service_for(broker.root).snapshot()["limits"], "sources": sources, "removed": removed,
              "gpu": work["gpu"], "duplicates": [entry for entry in work["duplicates"] if all(key in rows for key in entry["ids"])],
              # The chat list and every other source are read the same way: a first read still running counts too.
              "stillReading": still_reading or any(source.get("error") == "First observation pending" for source in sources)}
    check_graph(result)
    return result
