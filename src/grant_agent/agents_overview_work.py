"""Pieces of work for the Agents overview (plan 47 follow-up, 3 Dec 2026).

With seven tracks running at once the overview showed a lead chat and its six helpers as unrelated rows, no finish
times, nothing about the GPU queue and no warning when a retried helper launch left two live chats in one folder.
This module adds, from records that already exist and without starting anything:

- lineage: each chat row learns the chat that started it (``leadId``) and the piece of work it belongs to (``workId``,
  the top lead), from the run's ``parentSessionId``, the ``helper:<id>`` records and linked outside chats;
- estimates: a running ``neyvia.timer`` linked to a chat becomes that row's ``eta`` (remaining time, revisions);
- reported sub-agents: ``pack_report(agents=[...])`` from an outside chat become child rows with their own ETAs;
- the GPU queue: who holds the lock and who waits, read from the folder set in Settings (``gpuLock.folder``);
- duplicates: two live chats in the same folder and branch with the same task;
- waits: what each row waits on (you, the GPU, capacity, room on this PC, another chat, or what it reported).

Everything is a reading. Rows keep their own state; a wait or an estimate never changes it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path

LIVE = {"working", "waiting", "asking"}
AGENT_STATES = {"working": "working", "running": "working", "waiting": "working", "blocked": "working",
                "done": "done", "completed": "done", "finished": "done", "failed": "failed", "error": "failed",
                "stopped": "stopped", "cancelled": "stopped"}


def _iso(seconds):
    return datetime.fromtimestamp(seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def _stamp(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _path(value):
    if not isinstance(value, str) or not value.strip():
        return ""
    return os.path.normcase(os.path.normpath(value.strip())).rstrip("\\/")


# ---------------------------------------------------------------- estimates

def eta_from_timer(timer, at=None):
    """A running timer as the row's estimate: signed remaining time, the first estimate and every revision."""
    target, elapsed = timer.get("targetSeconds"), timer.get("elapsedSeconds")
    if not isinstance(target, (int, float)) or not isinstance(elapsed, (int, float)):
        return None
    revisions = [{"at": row.get("at"), "reason": row.get("reason"), "remainingSeconds": row.get("remainingSeconds")}
                 for row in timer.get("revisions") or [] if isinstance(row, dict)]
    return {"source": "timer", "timerId": timer.get("id"), "label": timer.get("label"), "at": at or _iso(time.time()),
            "remainingSeconds": round(target - elapsed, 1), "elapsedSeconds": round(elapsed, 1),
            "targetSeconds": round(target, 1), "originalTargetSeconds": timer.get("originalTargetSeconds"),
            "revisions": revisions[-5:], "revisionCount": len(timer.get("revisions") or []),
            "review": (timer.get("review") or {}).get("status")}


def eta_from_report(agent, reported_at, now=None):
    """An estimate an outside chat reported for one of its sub-agents, counted down from the moment it reported."""
    seconds = agent.get("etaSeconds")
    if not isinstance(seconds, (int, float)) or isinstance(seconds, bool) or seconds < 0:
        return None
    then = _stamp(reported_at)
    now = time.time() if now is None else now
    passed = max(0.0, now - then) if then else 0.0
    revisions = agent.get("revisions") or []
    return {"source": "report", "at": _iso(now), "reportedAt": reported_at, "reportedSeconds": seconds,
            "remainingSeconds": round(seconds - passed, 1), "originalTargetSeconds": agent.get("firstEtaSeconds"),
            "revisions": revisions[-5:], "revisionCount": len(revisions)}


# ---------------------------------------------------------------- lineage

def _lineage(service, broker, rows):
    """{session id: the session id of the chat that started it}, from every record that says so."""
    parents = {row["sessionId"]: row["leadSessionId"] for row in rows.values()
               if row.get("sessionId") and row.get("leadSessionId") and not row.get("parentId")}
    with service.bus.connect() as db:
        for (value,) in db.execute("SELECT value FROM state WHERE key LIKE 'helper:%' AND json_extract(value,'$.sessionId') IS NOT NULL"):
            record = json.loads(value)
            if record.get("mainChatId"):
                parents.setdefault(record["sessionId"], record["mainChatId"])
    try:
        from .harness_mod_sessions import linked_session_id
        adapter = broker._adapter("neyvia")
        since = _iso(time.time() - 7 * 86400)
        found = adapter._query(
            "SELECT conversation_id, json_extract(metadata_json, '$.parentSessionId') FROM conversations WHERE deleted_at IS NULL "
            "AND json_extract(metadata_json, '$.parentSessionId') IS NOT NULL AND updated_at > ?", (since,))
        for cid, parent in found:
            if parent:
                parents.setdefault(linked_session_id(cid), parent)
    except Exception:  # noqa: BLE001 - lineage is advisory; rows stay as they are
        pass
    from .harness_mod_sessions import shown_id
    return {child: shown_id(parent) for child, parent in parents.items()}  # a folded report chat's chat leads


def link_work(service, broker, rows):
    parents = _lineage(service, broker, rows)
    by_session = {row["sessionId"]: key for key, row in rows.items()
                  if row.get("sessionId") and not row.get("parentId") and key.startswith("session:")}
    for session, key in by_session.items():
        parent = parents.get(session)
        if parent and parent != session and parent in by_session:
            rows[key]["leadId"] = by_session[parent]
    for key in by_session.values():
        row, seen, top = rows[key], {key}, key
        while rows[top].get("leadId") and rows[top]["leadId"] not in seen:
            seen.add(rows[top]["leadId"])
            top = rows[top]["leadId"]
        if top != key:
            row["workId"] = top
            rows[top]["workId"] = top
    for row in rows.values():
        row.setdefault("role", "helper" if row.get("leadId") else "lead" if row.get("workId") else None)


# ---------------------------------------------------------------- reported sub-agents

def reported_agents(service, rows, node):
    from .harness_mod_sessions import linked_session_id
    saved = service.bus.get("harnessModAgents", {}) or {}
    now = time.time()
    for cid, entry in saved.items():
        key = "session:" + linked_session_id(cid)
        parent = rows.get(key)
        if not parent or not isinstance(entry, dict):
            continue
        if entry.get("waitingOn"):
            parent["reportedWait"] = str(entry["waitingOn"])[:200]
        for agent in entry.get("agents") or []:
            name = str(agent.get("name") or "").strip()[:80]
            if not name:
                continue
            child_id = key + ":reported:" + hashlib.sha1(name.encode()).hexdigest()[:10]
            state = AGENT_STATES.get(str(agent.get("state") or "").lower(), "unknown")
            child = node(child_id, "sessions", name,
                         {"state": state, "activity": agent.get("step") or None, "lastActivityAt": agent.get("reportedAt") or entry.get("at"),
                          "startedAt": agent.get("since") or entry.get("at")},
                         parent=key, app=parent.get("app"), session=parent.get("sessionId"))
            child.update(project=parent.get("project"), worktree=parent.get("worktree"), branch=parent.get("branch"),
                         newTokens=None, reported=True, isAgent=False,  # counted with the chat that reported it
                         actions={**child["actions"], "message": False, "stop": None, "watch": False})
            if agent.get("waitingOn"):
                child["reportedWait"] = str(agent["waitingOn"])[:200]
            if state == "working":
                child["eta"] = eta_from_report(agent, agent.get("reportedAt") or entry.get("at"), now)
            rows[child_id] = child


# ---------------------------------------------------------------- GPU queue

def gpu_folder(service):
    settings = service.bus.get("settings", {}) or {}
    folder = ((settings.get("gpuLock") or {}) if isinstance(settings, dict) else {}).get("folder") or ""
    return folder if isinstance(folder, str) and folder.strip() and Path(folder).is_absolute() else ""


def gpu_queue(folder):
    """Who holds the one-GPU lock in ``folder`` and who waits for it (gpulock.py: gpu.mutex, gpu.info, gpu.lock).

    The holder is the live process gpu.info names (the old O_EXCL gpu.lock counts too); waiters are the live
    ``gpulock.py run`` processes of that same folder that do not hold it, oldest first. Nothing is locked or taken
    here, so reading can never delay a waiter."""
    import psutil
    root = Path(folder)
    if not (root / "gpu.mutex").exists() and not (root / "gpu.lock").exists() and not (root / "gpulock.py").exists():
        return {"folder": folder, "available": False, "error": "No GPU lock in this folder (gpulock.py, gpu.mutex or gpu.lock)"}
    from .process_tree import parent_map
    lockers, parents = {}, parent_map()
    for process in psutil.process_iter(["pid", "cmdline", "create_time"]):
        cmd = process.info.get("cmdline") or []
        index = next((i for i, arg in enumerate(cmd) if Path(arg).name.lower() == "gpulock.py"), None)
        if index is None or cmd[index + 1:index + 2] != ["run"]:
            continue
        try:
            cwd = process.cwd()
        except (psutil.Error, OSError):
            cwd = ""
        script = Path(cmd[index])
        script = script if script.is_absolute() else Path(cwd) / script
        try:
            if _path(str(script.resolve().parent)) != _path(str(root.resolve())):
                continue
        except OSError:
            continue
        label = " ".join(cmd[cmd.index("--") + 1:]) if "--" in cmd else ""
        lockers[process.info["pid"]] = {"pid": process.info["pid"], "ppid": parents.get(process.info["pid"]), "label": label[:240],
                                        "since": _iso(process.info.get("create_time") or time.time()), "cwd": cwd}
    # A launcher (py.exe, a venv's python.exe) and the interpreter it started both carry the command line: keep the child.
    for pid in [pid for pid in lockers if any(row["ppid"] == pid for row in lockers.values())]:
        lockers.pop(pid, None)
    holder = None
    for name in ("gpu.info", "gpu.lock"):
        try:
            parts = (root / name).read_text(encoding="utf-8", errors="replace").split(" ", 2)
            pid, started = int(parts[0]), float(parts[1])
        except (OSError, ValueError, IndexError):
            continue
        if pid in lockers or psutil.pid_exists(pid):
            row = lockers.pop(pid, None) or {"pid": pid, "label": (parts[2] if len(parts) > 2 else "").strip()[:240], "cwd": ""}
            holder = {**row, "since": _iso(started), "label": row.get("label") or (parts[2] if len(parts) > 2 else "").strip()[:240]}
            break
    waiters = sorted(lockers.values(), key=lambda row: row["since"])
    return {"folder": folder, "available": True, "holder": holder, "waiters": waiters, "at": _iso(time.time())}


def _owner(rows, cwd):
    """The one live chat whose folder holds this process's folder; nobody when two chats share it."""
    place = _path(cwd)
    if not place:
        return None
    best, length, tie = None, -1, False
    for key, row in rows.items():
        if row.get("parentId") or row.get("state") not in LIVE:
            continue
        folder = _path(row.get("worktree") or row.get("project"))
        if folder and (place == folder or place.startswith(folder + os.sep)):
            if len(folder) > length:
                best, length, tie = key, len(folder), False
            elif len(folder) == length:
                tie = True
    return None if tie else best


def attach_gpu(queue, rows):
    if not queue.get("available"):
        return
    holder = queue.get("holder")
    if holder:
        holder["rowId"] = _owner(rows, holder.get("cwd"))
        if holder["rowId"]:
            rows[holder["rowId"]]["gpu"] = {"holds": True, "since": holder["since"]}
    for place, waiter in enumerate(queue.get("waiters") or [], 1):
        waiter["rowId"] = _owner(rows, waiter.get("cwd"))
        if waiter["rowId"] and not rows[waiter["rowId"]].get("gpu"):
            rows[waiter["rowId"]]["gpu"] = {"holds": False, "place": place, "since": waiter["since"]}


# ---------------------------------------------------------------- duplicates

def _task(title):
    text = re.sub(r"^(codex cli helper|codex cli|codex app|codex sub-agent|claude code|opencode|grok)\s*·\s*", "", str(title or "").lower())
    return " ".join(re.sub(r"[^\w\s]", " ", text).split())


def duplicates(rows):
    """Two live chats in the same folder and branch doing the same task: usually a launch retried after a restart."""
    groups = {}
    for key, row in rows.items():
        if row.get("parentId") or row.get("state") not in LIVE or not row.get("sessionId"):
            continue
        folder, task = _path(row.get("worktree") or row.get("project")), _task(row.get("title"))
        if folder and task:
            groups.setdefault((folder, str(row.get("branch") or ""), task), []).append(key)
    found = []
    for (folder, branch, _), keys in groups.items():
        if len(keys) < 2:
            continue
        keys.sort(key=lambda key: rows[key].get("createdAt") or rows[key].get("startedAt") or "")
        sample = rows[keys[0]]
        found.append({"ids": keys, "title": sample.get("title"), "folder": sample.get("worktree") or sample.get("project"),
                      "branch": sample.get("branch") or None})
        for key in keys:
            rows[key]["duplicates"] = [other for other in keys if other != key]
    return found


# ---------------------------------------------------------------- waits

def _kind(words):
    text = words.lower()
    return ("gpu" if "gpu" in text else "you" if re.search(r"\b(approval|answer|you|person|owner|paul)\b", text)
            else "capacity" if re.search(r"capacity|rate.?limit|quota|limit", text)
            else "chat" if re.search(r"\b(chat|helper|agent|lead|review)\b", text) else "other")


def waits(rows, queue):
    holder_label = ((queue or {}).get("holder") or {}).get("label") or ""
    holder_row = ((queue or {}).get("holder") or {}).get("rowId")
    members = {}
    for key, row in rows.items():
        if row.get("leadId"):
            members.setdefault(row["leadId"], []).append(key)
    for key, row in rows.items():
        wait = None
        run_wait = row.get("runWaiting") or {}
        if row.get("state") == "waiting":
            wait = {"kind": "you", "text": (row.get("attention") or {}).get("reason") or "your approval"}
        elif row.get("state") == "asking":
            wait = {"kind": "you", "text": (row.get("attention") or {}).get("reason") or "your answer"}
        elif row.get("gpu") and not row["gpu"].get("holds"):
            held = rows.get(holder_row, {}).get("title") if holder_row else holder_label.split(" ", 1)[-1][-60:] or "another job"
            wait = {"kind": "gpu", "text": f"the GPU · {_ordinal(row['gpu']['place'])} in line, held by {held}", "since": row["gpu"]["since"]}
        elif run_wait.get("reason") == "capacity":
            retry = run_wait.get("retryInSeconds")
            wait = {"kind": "capacity", "text": run_wait["message"] if run_wait.get("resetsAt") and run_wait.get("message") else
                    "provider capacity" + (f" · retries in {int(retry)} s" if isinstance(retry, (int, float)) else ""),
                    "since": run_wait.get("since")}
        elif run_wait.get("reason") == "resources":
            wait = {"kind": "capacity", "text": run_wait.get("message") or "room on this PC", "since": run_wait.get("since")}
        elif run_wait.get("reason") == "elsewhere":
            wait = {"kind": "chat", "text": run_wait.get("message") or "the same chat open elsewhere", "since": run_wait.get("since")}
        elif row.get("reportedWait"):
            wait = {"kind": _kind(row["reportedWait"]), "text": row["reportedWait"]}
        else:
            working = [rows[member] for member in members.get(key, []) if rows[member].get("state") in LIVE]
            waiting_tool = re.search(r"helper[._ ]wait|waiting (for|on) (its |the )?helper", str(row.get("activity") or ""), re.I)
            if working and (row.get("state") != "working" or waiting_tool):
                names = ", ".join(str(member.get("title") or "")[:40] for member in working[:3])
                wait = {"kind": "chat", "text": f"its helper{'s' if len(working) > 1 else ''}: {names}" + (f" and {len(working) - 3} more" if len(working) > 3 else "")}
        if wait:
            row["waits"] = wait


def _ordinal(number):
    return f"{number}{'th' if 10 <= number % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(number % 10, 'th')}"


def work(service, broker, rows, source, node):
    """Run every step above on the overview's rows; returns the top-level additions (gpu, duplicates)."""
    link_work(service, broker, rows)
    reported_agents(service, rows, node)
    folder = gpu_folder(service)
    queue = source("gpu", lambda: gpu_queue(folder)) if folder else None
    if isinstance(queue, dict) and queue.get("available"):
        # Rows are fresh on every read; the cached queue keeps its processes, not its row ids.
        queue = {**queue, "holder": dict(queue["holder"]) if queue.get("holder") else None,
                 "waiters": [dict(row) for row in queue.get("waiters") or []]}
        attach_gpu(queue, rows)
    found = duplicates(rows)
    waits(rows, queue)
    return {"gpu": queue if isinstance(queue, dict) else None, "duplicates": found}
