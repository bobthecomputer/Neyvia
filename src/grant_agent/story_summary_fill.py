"""Write chat summaries in the background for the chats a person is likely to look at.

A summary used to be written only when a chat's Story or the agents overview was opened for a working chat, so on
31 Oct 7 of 78 chats had one. This keeps a bounded pass running: working chats first, then the most recently active
ones, at most a few per pass and a fixed number per day, one model call at a time (connected_story_summary owns the
model call, the cache and the 4-at-once limit). A chat that cannot be summarised keeps a plain reason on its card.

It uses the person's own Codex plan without being asked, so it is the setting ``storyRecaps``: off on a new
installation, on where it already ran. It is read before every pass, so a change counts without a restart.
"""
from __future__ import annotations

import json
import logging
import os
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from .state_recovery import read_saved

PASS_SECONDS = int(os.environ.get("NEYVIA_SUMMARY_PASS_SECONDS") or 90)  # time between passes
QUIET_SECONDS = 15 * 60    # the longest wait after a pass that found nothing to write and no chat event since
PER_PASS = 4               # chats looked at in one pass
RECENT_DAYS = 30           # a chat idle for longer than this is summarised only when opened
SIGNED_OUT_SECONDS = 3600  # between two tries, one chat each, while Codex is signed out
DAILY_LIMIT = 60           # summaries asked for in a rolling day, so a long chat list cannot spend the model budget
_log = logging.getLogger(__name__)
_started = {}
_asked = {}                # (state folder, chat) -> when it was last asked for, so a slow summary is not counted twice
_settled = {}              # (state folder, chat) -> its last change when there was nothing more to write for it
_lock = threading.Lock()


def _stamp(value):
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return 0.0


def _budget(root):
    return Path(root) / ".neyvia" / "story-summaries" / "fill-budget.json"


def _spent(root, add=0):
    """Summaries asked for in the last 24 hours (and record ``add`` more)."""
    path = _budget(root)
    try:
        # Without the count nobody knows what is left of the day, so a damaged one is a day that is used up.
        saved = read_saved(path, root, "The count of today's chat summaries could not be read, so Neyvia writes new ones again tomorrow.",
                           shape=list, instead=[time.time()] * DAILY_LIMIT, whole=lambda rows: all(isinstance(row, (int, float)) for row in rows))
    except OSError:
        return DAILY_LIMIT  # cannot be read right now
    times = [t for t in saved or [] if time.time() - t < 86400]
    if add:
        times += [time.time()] * add
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(times), encoding="utf-8")
        except OSError:
            pass
    return len(times)


def _remember(root, done):
    """Keep the last pass where it can be read (what was looked at, what is missing and why); never fails a pass."""
    try:
        path = Path(root) / ".neyvia" / "story-summaries" / "fill-status.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), **done}, ensure_ascii=False, indent=1), encoding="utf-8")
    except OSError:
        pass


def _updated(session):
    return max(_stamp(session.get("updated_at")), _stamp(session.get("status_since")), _stamp(session.get("updatedAt")))


def candidates(broker, *, now=None):
    """Working chats first, then recent ones, newest first. Harness runs and archived chats are left out."""
    from .chat_sharing import LOCAL, place
    now = now or time.time()
    listing = broker.list_sessions(limit=80, offset=0, include_harness=False, include_archived=False, observe=False, include_running=True)
    rows = []
    for session in listing.get("sessions") or []:
        if place(session.get("model"), str(session.get("app") or ""), str(session.get("model_provider") or "")) == LOCAL:
            continue  # a chat on a model served on this computer is never sent to a cloud model to be summarised
        updated = _updated(session)
        working = session.get("status") in {"working", "running", "queued", "starting"}
        if working or now - updated <= RECENT_DAYS * 86400:
            rows.append((0 if working else 1, -updated, session))
    return [session for _, _, session in sorted(rows, key=lambda row: row[:2])]


def one_pass(service, *, per_pass=PER_PASS, now=None):
    """Ask for the summaries that are missing or out of date. Returns what it did, for the receipt and the tests of a person."""
    from .connected_story import moments
    from .connected_story_account import account
    from .connected_story_summary import COMPANY, SIGNED_OUT, no_model, summary
    from .chat_sharing import held_back, recaps_by_themselves, rules
    broker = service.broker()
    root = service.bus.root
    done = {"asked": 0, "ready": 0, "waiting": 0, "unavailable": [], "skippedForBudget": False, "empty": 0, "kept": 0}
    if not recaps_by_themselves(root):
        return {**done, "off": True}  # nothing is written down either: this folder is made by the first recap
    chosen_rules = rules(root)  # a kept chat is looked at again once the person changes one
    if _spent(root) >= DAILY_LIMIT:  # nothing can be asked for, so no chat needs to be listed or read either
        done["skippedForBudget"] = True
        _remember(root, done)
        return done
    reason, known = no_model(root)
    if reason and (reason != SIGNED_OUT or known < SIGNED_OUT_SECONDS):
        done["noModel"] = reason  # trying again every pass would only fill the day's budget with the same refusal
        _remember(root, done)
        return done
    per_pass = 1 if reason else per_pass
    began = time.time()
    _remember(root, {"phase": "listing chats"})
    chosen = candidates(broker, now=now)
    done["candidates"] = len(chosen)
    done["listingSeconds"] = round(time.time() - began, 1)
    _remember(root, {**done, "phase": "writing summaries"})
    for session in chosen:
        if done["asked"] >= per_pass:
            break
        key = (str(root), session["id"])
        if _updated(session) and _settled.get(key) in (_updated(session), (_updated(session), chosen_rules)):
            done["kept" if isinstance(_settled[key], tuple) else "ready"] += 1
            continue  # nothing was written there since: reading the whole chat again would say the same
        about = {"models": [session.get("model")], "provider": session.get("model_provider") or ""}
        # The app settles it, except for Neyvia's own chats, whose turns name their model: a chat that stays is not read.
        if session.get("app") not in (None, "neyvia") and held_back(root, COMPANY, session["id"], app=session["app"], **about):
            done["kept"] += 1
            _settled[key] = (_updated(session), chosen_rules)
            continue
        if _spent(root) >= DAILY_LIMIT:
            done["skippedForBudget"] = True
            break
        try:
            page = broker.read(session["id"], limit=120)
        except Exception as error:  # a chat that cannot be read is skipped, not retried in a tight loop
            done["unavailable"].append({"id": session["id"], "reason": "Its history could not be read (" + str(error)[:80] + ")."})
            continue
        items = page.get("items") or []
        if not items:
            done["empty"] += 1
            _settled[key] = _updated(session)
            continue
        rows = moments(items, [])
        complete = not bool(page.get("has_earlier") or page.get("hasEarlier") or page.get("truncated"))
        run = (broker.latest_run(session["id"]) if hasattr(broker, "latest_run") else None) or {}
        about["models"].append(run.get("model"))
        result = summary(root, session["id"], items, rows, account(items, rows), complete, overview=True,
                         notify=broker._publish, **about)
        if result["state"] == "ready":
            done["ready"] += 1
            _settled[key] = _updated(session)
            continue
        if result.get("held"):
            done["kept"] += 1
            _settled[key] = (_updated(session), chosen_rules)
            continue
        if result["state"] == "updating":
            if time.time() - _asked.get(key, 0) > 600:
                _asked[key] = time.time()
                _spent(root, add=1)
            done["asked"] += 1
        elif result["state"] == "unavailable":
            done["unavailable"].append({"id": session["id"], "reason": result.get("reason")})
        else:
            done["waiting"] += 1
    _remember(root, done)
    return done


def start(service):
    """Run the background pass for this service once; later calls for the same state folder do nothing."""
    key = str(Path(service.bus.root).resolve())
    with _lock:
        if key in _started:
            return _started[key]
        def loop():
            time.sleep(min(20, PASS_SECONDS))  # let the service finish starting before the first pass
            while True:
                seen, quiet, spent = None, False, False
                try:
                    seen = service.broker().head()
                    done = one_pass(service)
                    quiet, spent = not done["asked"] and not done["waiting"] and not done.get("off"), done["skippedForBudget"]
                except Exception as error:  # the pass must never take the service down
                    _log.warning("Summary pass failed: %s", error)
                time.sleep(QUIET_SECONDS if spent else PASS_SECONDS)
                if quiet and not spent:
                    service.broker().wait_events(seen, QUIET_SECONDS - PASS_SECONDS)
        thread = threading.Thread(target=loop, name="story-summary-fill", daemon=True)
        thread.start()
        _started[key] = thread
        return thread
