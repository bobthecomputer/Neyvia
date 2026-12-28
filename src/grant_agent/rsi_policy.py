"""The owner's policy for the self-improvement loop (plan 36 B6): off by default, switched on by the owner only.

When on, Neyvia's follow-up timer (the same persistent loop that runs scheduled follow-ups, auto-archive and run
watches: ``WorkspaceTools._timers``) calls ``tick`` and, at the owner's nightly time, hands one run to Night Shift's
worker threads:

- observe → propose (``rsi_loop.observe`` / ``rsi_loop.propose``) for the weaknesses the loop can build itself;
- build: each new proposal gets its isolated worktree and Night Shift repair task, DORMANT (never armed: only the
  owner's start runs a worker);
- watch: every promoted candidate's contracts run again on the live tree on a cadence (``watchEveryHours`` after its
  last watch, not once), and a failure rolls the patch back (``rsi_loop.watch``).

Promotions and roll backs write memory records (``rsi_loop._remember``) whatever started them.

Nothing runs while the policy is off: ``tick`` returns None without touching Night Shift, and a run that was handed
over just before the owner turned it off checks again before it does anything. Turning it on (or changing it while
on) needs the owner: their click in the app (a person action), or their approval of that exact change
(``require_approval``; Danger mode counts as approval, as for every owner gate). Turning it off never needs approval.
The switch shows in What's running → Switched on (``agents_switched_on``), whose Turn off / Turn on use ``set_policy``.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCHEMA = "neyvia.rsi-policy.v1"
DEFAULTS = {"enabled": False, "nightlyAt": "03:00", "watchEveryHours": 24, "maxProposals": 3, "build": True, "maxBuilds": 2}
SETTINGS = tuple(DEFAULTS)
STALE_RUN = timedelta(hours=3)          # a run claimed longer ago than this died with its process: claim it again
WATCH_RETRY = timedelta(minutes=30)     # the live checkout was locked by a Night Shift task: try that watch again later
RUNS_KEPT = 200
_lock = threading.RLock()
_log = logging.getLogger(__name__)

DEFINITIONS = [
    ("rsi.policy", "Read the owner's nightly self-improvement policy: whether it is on (it is off until the owner turns it on), "
                   "the local time it runs, how often changes it promoted are checked again, the next run, the changes being "
                   "watched and the last run's result. Read-only.", {}, []),
    ("rsi.policy_set", "Change the nightly self-improvement policy. Turning it on or changing it while on needs the owner (their "
                       "click, or their approval of this exact change); turning it off never does and stops every later run. "
                       "When on, each night Neyvia observes weaknesses from normal use, proposes fixes and prepares them as "
                       "Night Shift tasks that wait for the owner to start them, and checks promoted changes again every "
                       "watchEveryHours, rolling back one whose contracts fail.",
     {"enabled": {"type": "boolean"}, "nightlyAt": {"type": "string", "pattern": "^([01][0-9]|2[0-3]):[0-5][0-9]$"},
      "watchEveryHours": {"type": "integer", "minimum": 1, "maximum": 168}, "maxProposals": {"type": "integer", "minimum": 1, "maximum": 10},
      "build": {"type": "boolean"}, "maxBuilds": {"type": "integer", "minimum": 0, "maximum": 5},
      "expectedRevision": {"type": "integer", "minimum": 0}}, []),
]


def _clock() -> datetime:
    """Now, in UTC (one seam, so a contract can move the night forward)."""
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z") if value else None


def _parse(value) -> datetime | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


# ---------------------------------------------------------------- stored policy and schedule

def _base(root) -> Path:
    from .rsi_loop import base_dir
    return base_dir(root)


def _read_json(path: Path) -> dict:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def _write_json(path: Path, value: dict) -> None:
    from .durability import atomic_write_json
    atomic_write_json(path, value, indent=1)


def read(root) -> dict:
    """The owner's policy as stored (defaults while never set: off)."""
    stored = _read_json(_base(root) / "policy.json")
    policy = {key: stored.get(key, default) for key, default in DEFAULTS.items()}
    try:
        policy = {**policy, **_validate({key: policy[key] for key in SETTINGS})}
    except ValueError:  # a hand-edited file never switches anything on
        policy = dict(DEFAULTS)
    return {**policy, "revision": int(stored.get("revision") or 0), "changedAt": stored.get("changedAt"), "changedBy": stored.get("changedBy") or "default"}


def _schedule(root) -> dict:
    return _read_json(_base(root) / "schedule.json")


def _write_schedule(root, value: dict) -> None:
    _write_json(_base(root) / "schedule.json", value)


def _validate(patch: dict) -> dict:
    if not isinstance(patch, dict):
        raise ValueError("The policy patch is an object")
    unknown = set(patch) - set(SETTINGS)
    if unknown:
        raise ValueError("Unknown policy field " + ", ".join(sorted(unknown)) + "; use " + ", ".join(SETTINGS))
    out = {}
    for key, value in patch.items():
        if key in {"enabled", "build"}:
            if type(value) is not bool:
                raise ValueError(key + " is true or false")
        elif key == "nightlyAt":
            if not isinstance(value, str) or len(value) != 5 or value[2] != ":" or not value.replace(":", "").isdigit() \
                    or not (0 <= int(value[:2]) <= 23 and 0 <= int(value[3:]) <= 59):
                raise ValueError("nightlyAt is a local time HH:MM, for example 03:00")
        else:
            low, high = {"watchEveryHours": (1, 168), "maxProposals": (1, 10), "maxBuilds": (0, 5)}[key]
            if type(value) is not int or not low <= value <= high:
                raise ValueError(f"{key} is a whole number from {low} to {high}")
        out[key] = value
    return out


def next_nightly(policy: dict, after: datetime) -> datetime:
    """The first moment strictly after ``after`` when the local clock shows the policy's nightlyAt."""
    local = after.astimezone()
    hour, minute = int(policy["nightlyAt"][:2]), int(policy["nightlyAt"][3:])
    for offset in range(0, 3):
        day = (local + timedelta(days=offset)).date()
        candidate = datetime(day.year, day.month, day.day, hour, minute).astimezone()  # local wall time, DST-aware
        if candidate > local:
            return candidate.astimezone(timezone.utc)
    raise ValueError("No next nightly time")  # unreachable: a wall time recurs within two days


def _watch_plan(root, policy, schedule, now):
    """Promoted candidates and when each is due again: cadence after its last watch, held back after a locked try."""
    from .rsi_loop import candidates
    cadence = timedelta(hours=policy["watchEveryHours"])
    holds = schedule.get("watchHold") or {}
    rows = []
    for row in candidates(root, states=("promoted", "watched"), limit=500):
        last = _parse((row.get("lastWatch") or {}).get("at")) or _parse(row.get("promotedAt")) or now
        due = last + cadence
        hold = _parse(holds.get(row["id"]))
        if hold and hold > due:
            due = hold
        rows.append({"id": row["id"], "title": row.get("title"), "state": row["state"], "lastWatchAt": _iso(last), "nextWatchAt": _iso(due),
                     "watches": len(row.get("watches") or []), "due": due})
    return rows


def view(root) -> dict:
    """What rsi.policy returns: the policy, whether anything is scheduled, the next run and watches, the last run."""
    with _lock:
        policy, schedule = read(root), _schedule(root)
    enabled = policy["enabled"]
    watching = []
    if enabled:
        try:
            watching = _watch_plan(root, policy, schedule, _clock())
        except Exception as exc:  # noqa: BLE001 - an unreadable ledger never hides the policy
            _log.warning("RSI policy: candidates unreadable: %s", exc)
    next_watch = min((row["due"] for row in watching), default=None)
    return {"ok": True, "schema": SCHEMA, **policy, "scheduled": enabled,
            "nextRunAt": schedule.get("nextRunAt") if enabled else None, "nextWatchAt": _iso(next_watch) if enabled else None,
            "watching": [{key: value for key, value in row.items() if key != "due"} for row in watching],
            "running": schedule.get("running") if enabled else None, "lastRun": schedule.get("lastRun"), "lastWatch": schedule.get("lastWatch"),
            "runs": int(schedule.get("runs") or 0)}


# ---------------------------------------------------------------- the owner sets it

def set_policy(workspace, patch, *, person=False) -> dict:
    """Change the policy. Turning it on, or changing it while on, needs the owner: ``person`` (their click in the app)
    or their approval of this exact change at this revision. Turning it off is always allowed."""
    root = workspace.bus.root
    patch = dict(patch or {})
    expected = patch.pop("expectedRevision", None)
    patch = _validate(patch)
    if not patch:
        raise ValueError("Say what to change: enabled, nightlyAt, watchEveryHours, maxProposals, build or maxBuilds")
    with _lock:
        current = read(root)
        if expected is not None and (type(expected) is not int or expected != current["revision"]):
            raise ValueError("The policy changed (revision " + str(current["revision"]) + "); read neyvia.rsi.policy and try again")
        wanted = {**{key: current[key] for key in SETTINGS}, **patch}
        changed = [key for key in SETTINGS if wanted[key] != current[key]]
        if not changed:
            return {"ok": True, "changed": False, "policy": view(root)}
        widens = wanted["enabled"]  # on, or a change while on; turning it off only narrows what runs
        by = "owner" if person else "agent"
        if widens and not person:
            details = {"patch": patch, "revision": current["revision"]}
            key = "rsi-policy:" + hashlib.sha256(json.dumps(details, sort_keys=True).encode("utf-8")).hexdigest()[:24]
            what = ("Turn on nightly self-improvement" if not current["enabled"] else "Change nightly self-improvement") + \
                f": every night at {wanted['nightlyAt']} Neyvia proposes fixes and prepares them as Night Shift tasks that wait for you, " \
                f"and checks the changes it promoted every {wanted['watchEveryHours']} h"
            refusal = workspace.require_approval(key, what, details)
            if refusal:
                return {**refusal, "ok": False, "policy": view(root)}
            from .neyvia_workspace_tools import danger_mode
            by = "danger-mode" if danger_mode(root) and not workspace.bus.get("grant:" + key, False) else "owner-approved"
        stored = {**{key: wanted[key] for key in SETTINGS}, "schema": SCHEMA, "revision": current["revision"] + 1, "changedAt": _iso(_clock()),
                  "changedBy": by}
        from .state_recovery import read_to_replace
        read_to_replace(_base(root) / "policy.json", root, "Your settings for nightly self-improvement could not be read, so it was off. What you chose now counts.")
        _write_json(_base(root) / "policy.json", stored)
        schedule = _schedule(root)
        if wanted["enabled"]:
            if not current["enabled"] or "nightlyAt" in changed or not _parse(schedule.get("nextRunAt")):
                schedule["nextRunAt"] = _iso(next_nightly(wanted, _clock()))
        else:
            schedule.pop("nextRunAt", None)  # nothing is due while off; a run already handed over checks again first
            schedule.pop("watchHold", None)
        _write_schedule(root, schedule)
    _wake(workspace)
    try:
        workspace.bus.emit("rsi.policy.changed", {"enabled": wanted["enabled"], "by": by, "revision": stored["revision"]})
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "changed": True, "fields": changed, "policy": view(root)}


def _wake(workspace):
    """The follow-up timer recomputes its next wake (the policy's next run) at once."""
    event = getattr(workspace, "wake", None)
    if event is not None:
        event.set()


# ---------------------------------------------------------------- the schedule: called by the follow-up timer

def tick(workspace, *, night=None) -> float | None:
    """Hand what is due to Night Shift's worker threads; return seconds until the next due moment, None when off.

    Called with the workspace lock held by the follow-up timer: it only reads two small files and the candidate ledger
    and claims what it starts, so a second tick never starts the same run twice. Never raises into the timer."""
    try:
        root = workspace.bus.root
        with _lock:
            policy = read(root)
            if not policy["enabled"]:
                return None
            now = _clock()
            schedule = _schedule(root)
            starts = []
            next_run = _parse(schedule.get("nextRunAt"))
            if next_run is None:
                next_run = next_nightly(policy, now)
                schedule["nextRunAt"] = _iso(next_run)
            running = schedule.get("running") or {}
            busy = bool(running) and (_parse(running.get("since")) or now) > now - STALE_RUN
            if now >= next_run and not busy:
                run_id = "rsi-night-" + uuid.uuid4().hex[:10]
                schedule["running"] = {"kind": "nightly", "runId": run_id, "since": _iso(now), "dueAt": _iso(next_run)}
                next_run = next_nightly(policy, now)
                schedule["nextRunAt"] = _iso(next_run)
                starts.append(("rsi-policy-nightly", run_nightly, run_id))
            plan = _watch_plan(root, policy, schedule, now)
            due = [row["id"] for row in plan if row["due"] <= now]
            watching = schedule.get("watchRunning") or {}
            watch_busy = bool(watching) and (_parse(watching.get("since")) or now) > now - STALE_RUN
            if due and not watch_busy:
                run_id = "rsi-watch-" + uuid.uuid4().hex[:10]
                schedule["watchRunning"] = {"runId": run_id, "since": _iso(now), "candidates": due}
                starts.append(("rsi-policy-watch", run_watch, run_id))
            _write_schedule(root, schedule)
        if starts:
            if night is None:
                from .nightshift import nightshift_for
                night = nightshift_for(root, getattr(workspace, "backend", None))
            for name, target, run_id in starts:
                night.spawn(target, (night, run_id), name)
        later = [next_run if next_run > now else now + timedelta(minutes=1)]  # a due run still claimed by a live one: look again soon
        later += [row["due"] for row in plan if row["due"] > now]
        return max(1.0, min((moment - now).total_seconds() for moment in later))
    except Exception as exc:  # noqa: BLE001 - the follow-up timer also runs reminders and auto-archive: never break it
        _log.warning("RSI policy tick failed: %s", exc)
        return 300.0


def _finish(root, key, run_id, record):
    with _lock:
        schedule = _schedule(root)
        if (schedule.get(key) or {}).get("runId") == run_id:
            schedule.pop(key, None)
        if key == "running":
            schedule["lastRun"] = record
            schedule["runs"] = int(schedule.get("runs") or 0) + 1
        else:
            schedule["lastWatch"] = record
            holds = schedule.get("watchHold") or {}
            for row in record.get("results") or []:
                if row.get("skipped"):
                    holds[row["id"]] = _iso(_clock() + WATCH_RETRY)
                else:
                    holds.pop(row["id"], None)
            schedule["watchHold"] = holds
        _write_schedule(root, schedule)
        path = _base(root) / "policy-runs.jsonl"
        try:
            lines = [line for line in path.read_text(encoding="utf-8").split("\n") if line][-(RUNS_KEPT - 1):] if path.is_file() else []
        except OSError:
            lines = []
        lines.append(json.dumps(record, ensure_ascii=False))
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def run_nightly(night, run_id) -> dict:
    """One nightly pass: observe → propose the buildable weaknesses → prepare dormant builds for new proposals."""
    from . import rsi_loop as L
    root = night.root
    record = {"schema": SCHEMA, "kind": "nightly", "runId": run_id, "startedAt": _iso(_clock()), "observed": 0, "buildable": [],
              "proposed": [], "built": [], "errors": []}
    try:
        policy = read(root)
        if not policy["enabled"]:
            record.update(skipped=True, reason="Turned off before the run started")
            return record
        observed = L.observe(night, {"limit": 20})
        by_id = {row["id"]: row for row in observed["weaknesses"]}
        record.update(observed=len(observed["weaknesses"]), buildable=list(observed["buildable"]))
        for identity in observed["buildable"][:policy["maxProposals"]]:
            try:
                answer = L.propose(night, {"weakness": by_id[identity]})
                candidate = answer["candidate"]
                record["proposed"].append({"weaknessId": identity, "candidateId": candidate["id"], "kind": candidate.get("kind"),
                                           "state": candidate["state"], "replayed": bool(answer.get("replayed"))})
            except Exception as exc:  # noqa: BLE001 - one weakness that cannot be proposed never stops the others
                record["errors"].append({"step": "propose", "weaknessId": identity, "error": str(exc)[:300]})
        if policy["build"]:
            for row in record["proposed"]:
                if len(record["built"]) >= policy["maxBuilds"]:
                    break
                if row["state"] != "proposed" or row["kind"] not in {"repair", "tool"}:
                    continue  # already building, built, held or promoted: the owner's board has it
                if not read(root)["enabled"]:
                    record["errors"].append({"step": "build", "error": "Turned off during the run; no more builds"})
                    break
                try:
                    built = L.build(night, {"candidateId": row["candidateId"]})  # never started: the task waits for the owner
                    task = built["task"]
                    if task.get("armed") or built.get("started"):
                        raise ValueError("A nightly build must stay dormant")
                    record["built"].append({"candidateId": row["candidateId"], "taskId": task["id"], "status": task["status"],
                                            "armed": bool(task.get("armed")), "folder": task.get("folder")})
                except Exception as exc:  # noqa: BLE001
                    record["errors"].append({"step": "build", "candidateId": row["candidateId"], "error": str(exc)[:300]})
        record["ok"] = True
    except Exception as exc:  # noqa: BLE001 - the run records its own failure instead of raising into Night Shift
        record.update(ok=False, error=str(exc)[:400])
        _log.warning("RSI nightly run failed: %s", exc)
    finally:
        record["finishedAt"] = _iso(_clock())
        _finish(root, "running", run_id, record)
        try:
            night.bus.emit("rsi.policy.ran", {"runId": run_id, "proposed": len(record["proposed"]), "built": len(record["built"])})
        except Exception:  # noqa: BLE001
            pass
    return record


def run_watch(night, run_id) -> dict:
    """Watch every promoted candidate that is due: its contracts again on the live tree; a failure rolls it back."""
    from . import rsi_loop as L
    root = night.root
    schedule = _schedule(root)
    due = list(((schedule.get("watchRunning") or {}).get("candidates")) or [])
    record = {"schema": SCHEMA, "kind": "watch", "runId": run_id, "startedAt": _iso(_clock()), "results": []}
    try:
        for identity in due:
            if not read(root)["enabled"]:
                record.update(stopped="Turned off during the run")
                break
            candidate = L.get(root, identity)
            if not candidate or candidate["state"] not in {"promoted", "watched"}:
                continue
            try:
                after = L.watch(night, candidate, label="cadence")
                record["results"].append({"id": identity, "state": after["state"], "ok": after["state"] == "watched",
                                          "rolledBack": after["state"] == "rolled_back", "reason": after.get("reason") if after["state"] != "watched" else None})
            except ValueError as exc:  # the live checkout is a running task's: try again after WATCH_RETRY
                record["results"].append({"id": identity, "skipped": True, "reason": str(exc)[:300]})
    finally:
        record["finishedAt"] = _iso(_clock())
        _finish(root, "watchRunning", run_id, record)
    return record


# ---------------------------------------------------------------- tools

def call(workspace, name, args):
    args = args if isinstance(args, dict) else {}
    if name == "rsi.policy":
        return view(workspace.bus.root)
    if name == "rsi.policy_set":
        from .neyvia_sidebar_cleanup import PERSON_ACTION
        return set_policy(workspace, args, person=PERSON_ACTION.get())
    raise ValueError("Unknown RSI policy tool")
