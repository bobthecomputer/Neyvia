"""One backend policy and archive guard shared by people, tools and maintenance."""

from __future__ import annotations

import logging
import time
from contextvars import ContextVar
from pathlib import Path

from .connected_sessions.sidebar_cleanup import (
    DEFAULT_POLICY, SidebarSafetyObserver, archive_blocker, normalize_policy, stale, updated_epoch,
)


def session_row(service, identity, observer=None):
    summary = service.broker().find_summary(identity)
    saved = service.bus.get("sessions", {}).get(identity, {})
    if summary is None:
        return {**saved, "id": identity, "cleanup_safety": {"status": "session_unavailable"}}
    row = {**summary.public(), **saved}
    row.update(service.broker().sidebar_observation(summary, observer=observer))
    if "project" in saved:
        row["projectOverride"] = saved["project"]
    return row


def _observe_folders(observer, folders):
    """Check each distinct folder once, a few at a time (git and the process scan dominate)."""
    from concurrent.futures import ThreadPoolExecutor
    folders = [folder for folder in folders if folder]
    if not folders:
        return
    observer._jobs(Path(folders[0]))  # take the one process snapshot before the threads share it
    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(observer.observe, folders))


def _observed_row(broker, listed, saved, observer):
    """A listed chat plus the person's overlay and a fresh folder/process observation."""
    row = {**listed, **saved}
    if "project" in saved:
        row["projectOverride"] = saved["project"]
    summary = broker.find_summary(listed["id"], refresh=False)
    if summary is None:
        row["cleanup_safety"] = {"status": "session_unavailable"}
    else:
        row.update(broker.sidebar_observation(summary, observer=observer))
    return row


def _archive(service, identity):
    """The same reversible overlay session.archive writes; checked by the caller moments ago."""
    with service.lock:
        current = service.bus.get("sessions", {}).get(identity, {})
        service.bus.update("sessions", {identity: {**current, "archived": True}})
        return service.result("session.archived", {"id": identity, "archived": True})


# True while the owner's own click (neyvia_ui_api.PERSON_ACTIONS) is being served; agents and auto-tidy leave it False.
PERSON_ACTION: ContextVar[bool] = ContextVar("neyvia_person_action", default=False)
# What the project folder and its last run are like. Archiving only puts the chat away and changes nothing in the
# project, so none of these stops the person's own click. Agents and auto-tidy still keep such a chat.
FOLDER_REASONS = frozenset({"dirty_worktree", "running_jobs", "safety_unknown", "recent_failure"})


def archive_decision(row, *, person=False, now=None):
    """The reason to keep a chat, or "" to archive it. A pinned chat, or one that works or waits for the person, stays."""
    reason = archive_blocker(row, now)
    return "" if person and reason in FOLDER_REASONS else reason


def _archive_refusal(identity, row, reason):
    messages = {"dirty_worktree": "This chat may have uncommitted changes in its project. Review them before archiving.",
                "running_jobs": "This chat still has a running job. Stop it or wait for it to finish before archiving.",
                "running_or_needs_you": "This chat is running or waiting for your reply. Finish or stop it before archiving.",
                "pinned": "Unpin this chat before archiving it.",
                "safety_unknown": "The project's safety could not be checked. Nothing was archived.",
                "recent_failure": "This chat recently failed. Review the failure before archiving."}
    return {"ok": False, "status": "archive_protected", "id": identity, "reason": reason,
            "observation": row.get("cleanup_safety"), "error": messages.get(reason, "Kept this chat: " + reason.replace("_", " "))}


def guard_archive(service, identity, seen=None):
    """The refusal to show, or None when the chat may be archived. ``seen`` receives the chat's observed row."""
    row, source = {}, "session_observation"
    person = PERSON_ACTION.get()
    try:
        row = session_row(service, identity)
        if person:
            from .connected_sessions.runs import ACTIVE_STATES
            source = "broker_runs"
            if any(run.get("state") in ACTIVE_STATES for run in service.broker().store.session_runs(identity)):
                return _archive_refusal(identity, row, "running_jobs")
    except Exception as exc:  # fail closed with a distinct receipt and traceback, never a misleading dirty-folder reason
        logging.getLogger(__name__).exception("Archive safety read failed (%s) for %s", source, identity)
        return {**_archive_refusal(identity, row, "archive_evidence_unavailable"),
                "error": "Could not read this chat's archive safety records. Nothing was archived.",
                "evidenceError": {"source": source, "type": type(exc).__name__, "message": str(exc)}}
    if seen is not None:
        seen.update(row)
    reason = archive_decision(row, person=person)
    return _archive_refusal(identity, row, reason) if reason else None


# "Do it on its own" once archived nothing while agents ask first (the usual level), so a person can have had it on for
# months. The first round that would now put chats away asks once; turning it on is a yes by itself.
FIRST_ARCHIVE = "chats-archive:first"


def _ask_first_archive(service, count, policy):
    many = "chats" if count != 1 else "chat"
    answer = service.require_approval(
        FIRST_ARCHIVE,
        f"{count} {many} {'were' if count != 1 else 'was'} not used for {policy['noFolderDays']} days ({policy['projectDays']} in a project). "
        "Approve: Neyvia puts them away, and later ones on its own. Decline: that is turned off. "
        "Nothing is deleted: they move to Fallen leaves and you can put them back.",
        always_ask=True, title=f"Put {count} old {many} away?")
    if answer is None:
        return True  # a yes that came in just now
    if service.bus.get("cleanupArchiveAsked") != answer.get("approvalId"):
        service.bus.put("cleanupArchiveAsked", answer.get("approvalId"))
    return False


def _first_archive_answer(service, on):
    """Take the person's answer to that question over; one the switch in Settings answered is closed."""
    asked = service.bus.get("cleanupArchiveAsked")
    if not asked:
        return on
    bus = service.owner_bus()
    request = bus.get("approval:" + asked) or {}
    decision = request.get("decision") or ("" if on and not service.bus.get("cleanupArchiveYes") else "approve" if on else "decline")
    if not decision:
        return on
    if request and not request.get("resolvedAt"):
        service.resolve_approval(asked, request, decision)
    elif decision == "approve" and on:
        service.bus.put("cleanupArchiveYes", True)
    elif on and not service.bus.get("cleanupArchiveYes"):
        from .neyvia_settings import update
        update(service, {"cleanup": {"autoArchive": False}})
        on = False
    bus.put("grant:" + FIRST_ARCHIVE, False)
    bus.put("denied:" + FIRST_ARCHIVE, False)  # turning it on again is a new choice
    service.bus.put("cleanupArchiveAsked", None)
    return on


def call(service, name, args):
    if name == "sidebar.policy":
        if "policy" not in args:
            return {"ok": True, "policy": normalize_policy(service.bus.get("cleanupPolicy", DEFAULT_POLICY)),
                    "lastArchive": service.bus.get("cleanupLastArchive")}
        # Only what was sent changes: a rule that is not named keeps its value, also one that another window just saved.
        named = {key: normalize_policy(args["policy"])[key] for key in args["policy"] if key in DEFAULT_POLICY}
        from .neyvia_settings import update
        policy = normalize_policy(update(service, {"cleanup": named})["settings"]["cleanup"])
        service.start_timers()
        service.wake.set()
        return service.result("sidebar.policy", {"policy": policy})
    if name != "sidebar.tidy":
        raise ValueError("Unknown sidebar operation")
    if args.get("undoLast") is True:
        return _undo_last(service)
    policy = normalize_policy(service.bus.get("cleanupPolicy", DEFAULT_POLICY))
    dry_run = bool(args.get("dryRun")) or args.get("confirmed") is not True
    candidates, protected, archived, now = [], [], [], time.time()
    archive_levels, unasked = [], []
    put_back = dict(service.bus.get("cleanupPutBack") or {})
    broker = service.broker()
    observer = SidebarSafetyObserver(service.bus.get("projects", {}).values())
    saved_rows = service.bus.get("sessions", {})
    # A chat younger than the shorter rule can't be stale under either one: skip it
    # before the folder and process checks, which are the slow part.
    youngest = min(policy["noFolderDays"], policy["projectDays"]) * 86400
    offset, old = 0, []
    while True:
        # One fresh listing; summaries are read from it, never refetched per chat.
        page = broker.list_sessions(include_archived=True, limit=500, offset=offset, force=offset == 0, observe=False)
        for listed in page["sessions"]:
            saved = saved_rows.get(listed["id"], {})
            if not (listed.get("archived") or saved.get("archived") or now - updated_epoch(listed) <= youngest):
                old.append((listed, saved))
        if page.get("nextOffset") is None:
            break
        offset = page["nextOffset"]
    _observe_folders(observer, {listed.get("cwd") for listed, _ in old})
    for listed, saved in old:
        row = _observed_row(broker, listed, saved, observer)
        if not stale(row, policy, now):
            continue
        blocker = archive_blocker(row, now)
        if blocker:
            protected.append({"id": row["id"], "reason": blocker})
            continue
        if args.get("automatic") is True and saved.get("archived") is False:
            # Somebody put this chat back: it counts as used then, or the next minute would put it away again.
            since = put_back.setdefault(row["id"], now)
            if now - since <= policy["projectDays" if row.get("projectOverride", row.get("project_known")) else "noFolderDays"] * 86400:
                protected.append({"id": row["id"], "reason": "put_back"})
                continue
        candidates.append(row["id"])
        if args.get("automatic") is True:
            from .neyvia_settings import effective_initiative, project_initiative
            place = row.get("projectOverride") or row.get("cwd")
            level = effective_initiative(service, place)
            if project_initiative(service, place) == "suggest":
                continue  # this project alone was told to ask
            if level == "suggest" and not service.bus.get("cleanupArchiveYes"):
                unasked.append(row["id"])
                continue
        if not dry_run:
            _archive(service, row["id"])
            archived.append(row["id"])
            if args.get("automatic") is True:
                archive_levels.append(level)
    if unasked and not dry_run and _ask_first_archive(service, len(unasked), policy):
        service.bus.put("cleanupArchiveYes", True)
        for identity in unasked:
            _archive(service, identity)
        archived += unasked
        archive_levels.append("suggest")
    # Put away again, by Neyvia or by hand: the next time somebody puts it back counts anew.
    left = {identity: at for identity, at in put_back.items()
            if identity not in archived and not saved_rows.get(identity, {}).get("archived")}
    if not dry_run and left != (service.bus.get("cleanupPutBack") or {}):
        service.bus.put("cleanupPutBack", left)
    result = {"ok": True, "policy": policy, "candidates": candidates, "archived": archived,
              "protected": protected, "dryRun": dry_run, "observedAt": now,
              "status": "confirmation_required" if args.get("confirmed") is not True and not args.get("dryRun") else "preview" if dry_run else "completed"}
    if not dry_run:
        service.bus.put("cleanupLastRun", result)
        if archived:  # kept until undone or replaced, so an automatic tidy can be undone later too
            service.bus.put("cleanupLastArchive", {"archived": archived, "at": now, "automatic": args.get("automatic") is True})
            if args.get("automatic") is True:
                if set(archive_levels) != {"silent"}:
                    service.bus.emit("notify", {"level": "info", "message": f"Archived {len(archived)} old chat{'s' if len(archived) != 1 else ''}. Settings can put them back."})
        elif candidates and not unasked and args.get("automatic") is True:
            suggested = sorted(candidates)
            if service.bus.get("cleanupSuggestedIds") != suggested:
                service.bus.emit("notify", {"level": "info", "message": f"Archive {len(candidates)} old chat{'s' if len(candidates) != 1 else ''}? Settings shows which.", "action": "settings", "target": "tidy"})
                service.bus.put("cleanupSuggestedIds", suggested)
    return result


def _undo_last(service):
    """Restore every chat the last tidy archived (one write, not one call per chat)."""
    last = service.bus.get("cleanupLastArchive") or {}
    restored = []
    with service.lock:
        rows = service.bus.get("sessions", {})
        for identity in last.get("archived", []):
            if rows.get(identity, {}).get("archived"):
                rows[identity] = {**rows[identity], "archived": False}
                restored.append(identity)
        if restored:
            service.bus.update("sessions", {identity: rows[identity] for identity in restored})
        service.bus.put("cleanupLastArchive", None)
    for identity in restored:
        service.bus.emit("session.archived", {"id": identity, "archived": False})
    return {"ok": True, "restored": restored, "status": "restored"}


def automatic_tick(service):
    policy = normalize_policy(service.bus.get("cleanupPolicy", DEFAULT_POLICY))
    if not _first_archive_answer(service, policy["autoArchive"]):
        return None
    last = service.bus.get("cleanupAutomaticAt", 0)
    since = time.time() - last
    remaining = 60 - since
    if remaining <= 0 or since < 0:  # a last run in the future: the clock was put back since
        try:
            call(service, "sidebar.tidy", {"confirmed": True, "automatic": True})
        except Exception as error:
            service.bus.put("cleanupLastRun", {"observedAt": time.time(), "error": str(error)})
        service.bus.put("cleanupAutomaticAt", time.time())
        return 60
    return remaining
