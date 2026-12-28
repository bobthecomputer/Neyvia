"""Admission and event-driven limits; cancellation retains the repository lock."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone

from . import nightshift_ledger as ledger

DEFAULTS = {"paused": False, "maxConcurrent": 4, "perHarness": {},
            "maxTaskSeconds": None, "maxTaskTokens": None, "gpuReservedFor": "ASR",
            "holdAtPlanPercent": 70, "perHarnessBudgets": {}, "maxNightSeconds": None,
            "quietGpuHours": None, "minFreeGb": 15,
            # Machine headroom and heavy work (idea 17): commit is RAM + pagefile; a heavy task needs its own slot.
            "minFreeCommitGb": 4, "minFreeRamGb": 2, "heavySlots": 3, "heavySlotDir": None,
            # Pacing: within this many points of the plan hold, one task at a time per app (null = no pacing).
            "paceBelowHoldPercent": 10,
            # A plan window the app does not report (or whose reading is stale or past its reset): "pace" runs one task of
            # that app at a time and shows this PC's measured use; "hold" waits for a reading (the old behaviour).
            "unknownLimit": "pace", "unknownPaceParallel": 1,
            # Initiative (nightshift_initiative): "propose" next steps for failed, stuck or long-waiting work, or "off".
            "initiative": "propose"}
DISK_RECHECK_SECONDS = 300
MACHINE_RECHECK_SECONDS = 60
FOLDER_RECHECK_SECONDS = 10
HEAVY_TASK_GB = 4  # every heavy job is capped at a 4 GB process tree; it needs that much commit on top of the floor


class Wait(str):
    """Why a task waits, in words for the person. ``kind`` is its family (wait_kind); ``until`` is when a plan limit frees up."""
    kind = until = None


def wait(kind, words, until=None):
    reason = Wait(words)
    reason.kind, reason.until = kind, until
    return reason


LIMIT_STOP = "Stopped at a limit: "  # a running task reached a limit the person set
LIMIT_STOPS = (LIMIT_STOP, "Resource limit")  # the second is how versions before this one saved it
TIME_STOP = LIMIT_STOP + "the time you allow for it is used up."


def free_bytes(path):
    """Free bytes on the drive holding path (a seam the disk-floor contract replaces)."""
    return shutil.disk_usage(path).free


DISK_ANSWER_SECONDS = 1
_ASKED = {}  # folder -> the look at its disk that has not come back yet


def folder_free_bytes(folder):
    """Free bytes on the disk this folder is on, wherever it is mounted; None when that disk does not answer. A network disk
    that went away can keep a caller for minutes, and every other task would wait with it."""
    def look(answer):
        place = folder
        try:
            while not place.exists() and place != place.parent:  # the launch makes the folder; its disk is the parent's
                place = place.parent
            answer.append(free_bytes(place))
        except OSError:
            pass
    earlier = _ASKED.get(str(folder))
    if earlier and earlier.is_alive():
        return None
    answer = []
    asked = _ASKED[str(folder)] = threading.Thread(target=look, args=(answer,), daemon=True, name="task-disk")
    asked.start()
    asked.join(DISK_ANSWER_SECONDS)
    if not asked.is_alive():
        _ASKED.pop(str(folder), None)
    return answer[0] if answer else None


def system_drive():
    """The drive that holds Windows and its pagefile; on a Mac or Linux the disk that holds the system and its swap."""
    return Path((os.environ.get("SystemDrive") or "C:") + os.sep) if os.name == "nt" else Path("/")


def drive_name(drive):
    return str(drive).rstrip("\\/") or "this computer's disk"


def task_disk_name(folder):
    """The disk a folder is on, in the words the person knows it by."""
    if sys.platform == "darwin" and folder.parts[1:2] == ("Volumes",) and len(folder.parts) > 2:
        return "the disk " + folder.parts[2]
    return drive_name(folder.anchor) if folder.drive else "its disk"


def new_swap_bytes(total):
    """What macOS can still add to its swap. It makes swap files only once it needs them, so the free swap it reports is
    often nothing on a Mac with plenty of room. Counted up to the size of its RAM, and never the last 15 GB of its disk."""
    if sys.platform != "darwin":
        return 0
    try:
        return max(0, min(total, free_bytes(system_drive()) - DEFAULTS["minFreeGb"] * 1024 ** 3))
    except OSError:
        return 0


def memory_reading():
    """Free RAM and commit headroom right now, in GB, or None when this PC cannot say (a contract seam).

    Commit is what Windows can still promise the whole system (RAM plus pagefile, CommitLimit - CommitTotal from
    GetPerformanceInfo, as the guarded launcher reads it); when it runs out the pagefile grows on C:. GlobalMemoryStatusEx's
    commit figure is this process's own paging limit, not the system's headroom, so it is not used. On a Mac commit counts
    the swap files macOS can still make; readyGb is the part that is there already, without making any.
    """
    at = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    gb = 1024 ** 3
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        class Performance(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD)] + [(name, ctypes.c_size_t) for name in (
                "commitTotal", "commitLimit", "commitPeak", "physicalTotal", "physicalAvailable", "systemCache", "kernelTotal",
                "kernelPaged", "kernelNonpaged", "pageSize")] + [(name, wintypes.DWORD) for name in ("handles", "processes", "threads")]
        info = Performance()
        info.cb = ctypes.sizeof(Performance)
        try:
            read = ctypes.windll.psapi.GetPerformanceInfo(ctypes.byref(info), info.cb)
        except (AttributeError, OSError):
            read = 0
        if not read or not info.pageSize or not info.commitLimit:
            return None  # unknown: admission holds instead of guessing
        page = info.pageSize
        return {"freeRamGb": round(info.physicalAvailable * page / gb, 1), "totalRamGb": round(info.physicalTotal * page / gb, 1),
                "commitFreeGb": round(max(0, info.commitLimit - info.commitTotal) * page / gb, 1),
                "commitFreeBytes": max(0, info.commitLimit - info.commitTotal) * page, "freeRamBytes": info.physicalAvailable * page,
                "commitLimitGb": round(info.commitLimit * page / gb, 1), "commitUsedGb": round(info.commitTotal * page / gb, 1),
                "pagefileGb": round(max(0, info.commitLimit - info.physicalTotal) * page / gb, 1), "at": at,
                "source": "GetPerformanceInfo (system commit)"}
    try:
        import psutil
        memory, swap = psutil.virtual_memory(), psutil.swap_memory()
    except Exception:  # noqa: BLE001 - no reading is reported as unknown, never guessed
        return None
    grows = new_swap_bytes(memory.total)
    available, total, commit = memory.available, memory.total, memory.available + swap.free + grows
    try:
        cap = Path("/sys/fs/cgroup/memory.max").read_text().strip()
        if cap != "max":
            maximum = int(cap)
            current = int(Path("/sys/fs/cgroup/memory.current").read_text())
            available = min(available, max(0, maximum - current))
            total = min(total, maximum)
            commit = min(commit, available)  # no promise of host swap to a bounded container
    except (FileNotFoundError, ValueError, PermissionError):
        pass
    return {"freeRamGb": round(available / gb, 1), "totalRamGb": round(total / gb, 1),
            "commitFreeBytes": commit, "freeRamBytes": available,
            "commitFreeGb": round(commit / gb, 1), "commitLimitGb": round((memory.total + swap.total + grows) / gb, 1),
            "readyGb": round((commit - grows) / gb, 1),
            "pagefileGb": round(swap.total / gb, 1), "at": at, "source": "psutil"}


def ready_gb(reading):
    """Memory that is free without the computer having to make room on its disk first."""
    return reading.get("readyGb", reading["commitFreeGb"])


def memory_hold(task, policy, reading):
    """A plain reason when free RAM or commit is below Night Shift's floor (more for a heavy task), else None."""
    commit_floor, ram_floor = policy.get("minFreeCommitGb"), policy.get("minFreeRamGb")
    if not commit_floor and not ram_floor:
        return None
    if reading is None:
        return wait("memory", "Waiting for memory: how much is free cannot be read right now. Neyvia looks again in a minute.")
    need = (commit_floor or 0) + (HEAVY_TASK_GB if task.get("heavy") else 0)
    if commit_floor and reading["commitFreeGb"] < need:  # commit: RAM plus the pagefile or swap on the disk
        return wait("memory", f"Waiting for memory: {reading['commitFreeGb']} GB is free, counting what fits on the disk, and "
                              f"{'a heavy task like this' if task.get('heavy') else 'background work'} starts only above {need} GB."
                              + " It starts by itself when there is room.")
    if ram_floor and reading["freeRamGb"] < ram_floor:
        return wait("memory", f"Waiting for memory: {reading['freeRamGb']} GB is free, and background work starts only above {ram_floor} GB."
                              + " It starts by itself when there is room.")
    return None


def outside_heavy_holders(policy):
    """Heavy slots held outside Night Shift: each entry of heavySlotDir (a lock folder or file) is one held slot."""
    folder = policy.get("heavySlotDir")
    if not folder:
        return []
    try:
        return sorted(entry.name for entry in Path(folder).iterdir() if not entry.name.startswith("."))
    except OSError:
        return []


def asks_you(row):
    """What a running task that waits for the person says to the ones behind it, or "" (Resources.with_questions)."""
    return "“" + str(row.get("title") or "Another task") + "” waits for your " + row["waitsFor"] if row.get("waitsFor") else ""


def heavy_hold(task, running, policy):
    """A heavy task (build, browser, model proof) waits for one of the PC's heavy slots, Night Shift's and others'.

    A heavy task that waits for the person's answer keeps its slot: its build goes on the moment they answer, and two of
    them must not run then. So the reason names the question."""
    if not task.get("heavy") or not policy.get("heavySlots"):
        return None
    mine, outside = sum(bool(row.get("heavy")) for row in running), len(outside_heavy_holders(policy))
    if mine + outside < policy["heavySlots"]:
        return None
    asking = next(filter(None, (asks_you(row) for row in running if row.get("heavy"))), "")
    if asking:
        return wait("heavy", f"{asking} and keeps the place for heavy work. This starts by itself after that.")
    return wait("heavy", "Waits its turn: " + ("another heavy task is" if mine + outside == 1 else f"{mine + outside} heavy tasks are") + " already running"
                         + (f", {outside if mine else 'all'} of them outside this list" if outside and mine + outside > 1 else "") + "."
                         + (" It starts by itself when one is done." if mine + outside > 1 else " It starts by itself after that."))


def disk_hold(task, floor_gb):
    """A plain reason when the system's drive (C:, with the pagefile) or the task's own drive is below the floor, else None.
    Heavy jobs in parallel grow the pagefile or swap there; starting more work on a nearly full drive fails it for everyone."""
    if not floor_gb:
        return None
    folder, floor = Path(str(task.get("folder") or "")), floor_gb * 1024 ** 3
    try:
        free, where = free_bytes(system_drive()), drive_name(system_drive())
    except OSError:
        free = None
    if (free is None or free >= floor) and folder.is_absolute():
        # The folder itself is asked: on a Mac every disk is below "/", and on Windows a folder can be another disk too. A disk
        # that gives no answer is the launch's problem, not a reason to hold every task.
        free, where = folder_free_bytes(folder), task_disk_name(folder) + ", where this task works"
    if free is None or free >= floor:
        return None
    return wait("disk", f"Waiting for disk space: only {free / 1024 ** 3:.1f} GB is free on {where}, and background work keeps "
                        f"{floor_gb} GB free there. It starts by itself when you free some space. "
                        f"You can change the {floor_gb} GB under Limits and quiet hours.")


PLAN_APPS = {"claude-code": "Claude Code", "codex": "Codex", "opencode": "OpenCode"}
AGENTS = {**PLAN_APPS, "neyvia": "Neyvia"}


def start_model(task):
    """The model name a task's agent is started with. Neyvia's own agent takes a bare name for one of ChatGPT's, so a
    Claude model goes to it with its whole route, as the chat's model list sends it. Codex and Claude Code know only the
    bare name, so a whole route loses its front there."""
    from .chat_sharing import agent_of_model
    model, harness = task.get("model"), task.get("harness")
    if harness == "neyvia" and "|" not in str(model or "") and agent_of_model(model) == "claude-code":
        return "claude-code|claude-code|" + str(model).strip()
    if harness in ("codex", "claude-code") and "|" in str(model or "") and agent_of_model(model) == harness:
        return str(model).split("|")[-1].strip()
    return model


def positive(value, field):
    if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 1):
        raise ValueError(field + " must be a positive integer or null")
    return value


MOST_AT_ONCE = 100


def _not_a_slip(patch, current):
    """No PC runs more at once; such a number is a slip of the finger. One that was saved before stays as it is."""
    asked = [(patch.get("maxConcurrent"), current.get("maxConcurrent"))]
    if isinstance(patch.get("perHarness"), dict):
        asked += [(limit, (current.get("perHarness") or {}).get(app)) for app, limit in patch["perHarness"].items()]
    if any(isinstance(limit, int) and limit > MOST_AT_ONCE and limit != before for limit, before in asked):
        raise ValueError(f"At most {MOST_AT_ONCE} tasks can run at once. Leave it empty for no limit.")


def validate_policy(current, patch):
    if not isinstance(patch, dict) or set(patch) - set(DEFAULTS):
        raise ValueError("Unknown resource control")
    _not_a_slip(patch, current)
    value = {**current, **patch}
    if not isinstance(value["paused"], bool) or not isinstance(value["perHarness"], dict):
        raise ValueError("paused must be boolean; perHarness must be an object")
    for key in ("maxConcurrent", "maxTaskSeconds", "maxTaskTokens", "maxNightSeconds", "minFreeGb", "minFreeCommitGb", "minFreeRamGb", "heavySlots"):
        positive(value[key], key)
    if value["heavySlotDir"] is not None and (not isinstance(value["heavySlotDir"], str) or not Path(value["heavySlotDir"]).is_absolute()):
        raise ValueError("heavySlotDir must be an absolute folder or null")
    pace = value["paceBelowHoldPercent"]
    if pace is not None and (not isinstance(pace, int) or isinstance(pace, bool) or not 0 <= pace <= 99):
        raise ValueError("paceBelowHoldPercent must be 0-99 or null")
    if value["initiative"] not in {"propose", "off"}:
        raise ValueError("initiative is propose or off")
    if value["unknownLimit"] not in {"pace", "hold"}:
        raise ValueError("unknownLimit is pace or hold")
    parallel = value["unknownPaceParallel"]
    if not isinstance(parallel, int) or isinstance(parallel, bool) or not 1 <= parallel <= 4:
        raise ValueError("unknownPaceParallel must be 1-4")
    for app, limit in value["perHarness"].items():
        if app not in ledger.HARNESSES:
            raise ValueError("Unknown harness")
        positive(limit, app)
    budgets = value["perHarnessBudgets"]
    if not isinstance(budgets, dict):
        raise ValueError("perHarnessBudgets must be an object")
    for app, budget in budgets.items():
        if app not in ledger.HARNESSES or not isinstance(budget, dict) or set(budget) - {"maxTokens", "maxSeconds"}:
            raise ValueError("Unknown harness budget")
        for key, limit in budget.items():
            positive(limit, key)
    quiet = value["quietGpuHours"]
    if quiet is not None:
        if not isinstance(quiet, dict) or set(quiet) != {"start", "end", "timeZone"}:
            raise ValueError("quietGpuHours requires start, end and timeZone")
        if quiet["timeZone"] not in {"local", "UTC"} or any(not isinstance(quiet[key], str) or not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", quiet[key]) for key in ("start", "end")):
            raise ValueError("quietGpuHours requires HH:MM times and local or UTC timeZone")
    if value["gpuReservedFor"] is not None and not isinstance(value["gpuReservedFor"], str):
        raise ValueError("gpuReservedFor must be a name or null")
    hold = value["holdAtPlanPercent"]
    if hold is not None and (not isinstance(hold, int) or isinstance(hold, bool) or not 1 <= hold <= 100):
        raise ValueError("holdAtPlanPercent must be 1-100 or null")
    return value


def quiet_window(policy, current=None):
    """Return active flag and next civil-time boundary; equal endpoints mean all day."""
    quiet = policy.get("quietGpuHours")
    if not quiet:
        return False, None
    current = current or datetime.now(timezone.utc)
    current = current.astimezone(timezone.utc) if quiet["timeZone"] == "UTC" else current.astimezone()
    start, end = (int(value[:2]) * 60 + int(value[3:]) for value in (quiet["start"], quiet["end"]))
    minute = current.hour * 60 + current.minute
    active = start == end or (start <= minute < end if start < end else minute >= start or minute < end)
    if start == end:
        return True, None
    boundaries = []
    for offset in (0, 1, 2):
        date = current.date() + timedelta(days=offset)
        for value in (start, end):
            naive = datetime.combine(date, datetime.min.time()).replace(hour=value // 60, minute=value % 60)
            boundary = naive.replace(tzinfo=timezone.utc) if quiet["timeZone"] == "UTC" else naive.astimezone()
            if boundary > current:
                boundaries.append(boundary)
    return active, min(boundaries) if boundaries else None


def wait_kind(reason):
    """The family of a wait reason, so a reason whose numbers change every minute stays one wait, not many."""
    if getattr(reason, "kind", None):
        return reason.kind
    text = str(reason or "").casefold()
    for kind, words in (("paused", ("paused",)), ("disk", (" free on ",)), ("memory", ("memory", " of ram")),
                        ("heavy", ("heavy slot",)), ("pace", ("pacing",)), ("plan", ("plan limit", " limit at ", "account limit", "plan windows")),
                        ("gpu", ("gpu",)), ("budget", ("budget", "wall time")), ("concurrency", ("run at once", "concurrency")),
                        ("capacity", ("capacity",)), ("mission", ("mission",))):
        if any(word in text for word in words):
            return kind
    return "other"


EXPECTED_WINDOWS = {"codex": ("five_hour", "seven_day"), "claude-code": ("five_hour", "seven_day")}
WINDOW_WORDS = {"five_hour": "5-hour", "seven_day": "weekly"}
# Apps whose unreported window paces instead of holding: Claude Code reports a window only while it limits on it (on
# this PC the 5-hour one never since 25 Oct), so "unknown = hold" stopped every Claude task. OpenCode never reports one.
# Codex reports its weekly window through the live RPC; an unreadable Codex reading still holds new work, as before. Only
# a Codex that answered "this sign-in has no plan windows" (an API key, for example) paces: see Resources.paces.
PACED_APPS = {"claude-code", "opencode"}
WINDOW_SAME = {"weekly": "seven_day", "5h": "five_hour"}  # Codex names its week "weekly", Claude "seven_day": one window


def window_key(name):
    return WINDOW_SAME.get(name, name)


UNSAID = "has not said how full your plan is"


def one_at_a_time(app, parallel):
    return f"{PLAN_APPS[app]} {UNSAID}, so only {'one' if parallel == 1 else parallel} of its tasks run{'s' if parallel == 1 else ''} at a time."


EVERY_MINUTE = "Neyvia looks again every minute."


def plan_full(app, row, used, when):
    """A plan limit at or above the hold, with when it frees up on this computer's clock."""
    window = WINDOW_WORDS.get(window_key(row.get("window")), str(row.get("label") or row.get("window")))
    local = when.astimezone()
    return wait("plan", f"Waits: your {PLAN_APPS[app]} {window} limit is {round(used)}% used and frees up "
                        f"{'' if local.date() == datetime.now().astimezone().date() else f'{local:%A} '}at {local:%H:%M} ({100 - round(used)}% left until then).", until=when)


def allowed_time(seconds):
    """A time the person allows, as they would say it."""
    for size, word in ((3600, "hour"), (60, "minute"), (1, "second")):
        if seconds >= size and not seconds % size:
            return f"{seconds // size} {word}{'' if seconds == size else 's'}"


def gpu_hold(policy):
    """The person's own limit on the graphics card, when it is in force now."""
    if policy["gpuReservedFor"]:
        return wait("gpu", f"Waiting for the graphics card: you keep it for {gpu_kept_for(policy)}. You can change that under Limits and quiet hours.")
    active, until = quiet_window(policy)
    if active:
        return wait("gpu", "Waiting for the graphics card: it rests in your quiet hours" + (f", until {until.astimezone():%H:%M}." if until else "."))
    return None


def gpu_kept_for(policy):
    kept = str(policy.get("gpuReservedFor") or "")
    return {"asr": "dictation"}.get(kept.lower(), kept)


class Resources:
    def __init__(self, service):
        self.service = service
        self.timers = {}
        ledger.initialize(service)
        with service.connect() as db:  # why each task waited, in plain words, with when it started and ended
            db.execute("CREATE TABLE IF NOT EXISTS waits (task TEXT NOT NULL, kind TEXT NOT NULL, reason TEXT NOT NULL, "
                       "since TEXT NOT NULL, until TEXT)")

    # ------------------------------------------------------------------ why a task waits, kept with its times

    def note_wait(self, identity, reason):
        """Open (or reword) the task's current wait; a new kind of reason closes the old wait and opens another."""
        from .ui_command_bus import now
        kind = wait_kind(reason)
        with self.service.connect() as db:
            row = db.execute("SELECT rowid, kind FROM waits WHERE task=? AND until IS NULL ORDER BY rowid DESC LIMIT 1", (identity,)).fetchone()
            if row and row["kind"] == kind:
                db.execute("UPDATE waits SET reason=? WHERE rowid=?", (reason, row["rowid"]))
                return
            stamp = now()
            if row:
                db.execute("UPDATE waits SET until=? WHERE rowid=?", (stamp, row["rowid"]))
            db.execute("INSERT INTO waits(task,kind,reason,since) VALUES(?,?,?,?)", (identity, kind, reason, stamp))

    def end_wait(self, identity):
        from .ui_command_bus import now
        with self.service.connect() as db:
            db.execute("UPDATE waits SET until=? WHERE task=? AND until IS NULL", (now(), identity))

    def waits(self, identity=None, since=""):
        query = "SELECT task, kind, reason, since, until FROM waits WHERE (until IS NULL OR until >= ?)"
        args = [since or ""]
        if identity:
            query, args = query + " AND task=?", args + [identity]
        with self.service.connect() as db:
            rows = [dict(row) for row in db.execute(query + " ORDER BY rowid", args)]
        current = datetime.now(timezone.utc)
        for row in rows:
            end = ledger.timestamp(row["until"]) if row["until"] else current
            row["seconds"] = max(0, round((end - ledger.timestamp(row["since"])).total_seconds()))
        return rows

    # ------------------------------------------------------------------ one read of everything the scheduler weighs

    def state(self):
        """Every reading admission uses, each with its time, and every waiting task with why and for how long.

        Unknown or stale readings say so; a window the app does not report is listed as not reported, never guessed."""
        policy = self.policy()
        current = datetime.now(timezone.utc)
        plan = {"rows": [], "notReported": [], "error": None}
        try:
            from .connected_sessions.live_limits import service_for
            snapshot = service_for(self.service.broker.root).snapshot()
            for row in snapshot["limits"]:
                plan["rows"].append({key: row.get(key) for key in ("app", "window", "label", "usedPercent", "resetsAt", "at", "source",
                                                                  "status", "stale", "ageSeconds", "fixture")})
            for app, windows in EXPECTED_WINDOWS.items():
                seen = {window_key(row.get("window")) for row in plan["rows"] if row.get("app") == app}
                plan["notReported"] += [f"{PLAN_APPS[app]} {WINDOW_WORDS[window]} window" for window in windows if window not in seen]
            plan["providers"] = [{key: row.get(key) for key in ("app", "status", "checkedAt", "error", "stale")} for row in snapshot["providers"]]
        except Exception as exc:  # noqa: BLE001 - shown as unknown, never as fine
            plan["error"] = "Plan limits could not be read: " + type(exc).__name__
        memory = memory_reading()
        system = system_drive()
        try:
            disk = {"drive": drive_name(system), "freeGb": round(free_bytes(system) / 1024 ** 3, 1)}
        except OSError:
            disk = {"drive": drive_name(system), "freeGb": None}
        tasks = self.service.tasks()
        running = [task for task in tasks if task["status"] == "running"]
        open_waits = {row["task"]: row for row in self.waits() if not row["until"]}
        waiting = []
        for task in tasks:
            if task["status"] == "waiting" and task["armed"]:
                wait = open_waits.get(task["id"]) or {}
                waiting.append({"id": task["id"], "title": task.get("title"), "reason": task.get("reason") or "Ready to start",
                                "kind": wait.get("kind"), "since": wait.get("since"), "seconds": wait.get("seconds")})
        lines = []
        for row in plan["rows"]:
            used = row.get("usedPercent")
            when = f", resets {ledger.timestamp(row['resetsAt']).astimezone():%a %H:%M}" if row.get("resetsAt") else ""
            label = f"{PLAN_APPS.get(row.get('app'), row.get('app'))} {WINDOW_WORDS.get(window_key(row.get('window')), row.get('label') or row.get('window'))}"
            fixture = f" [scratch fixture: {row['fixture']}]" if row.get("fixture") else ""
            if isinstance(used, (int, float)):
                lines.append(f"{label}: {round(used)}% used, {100 - round(used)}% left{when}" + (" (this may be out of date)" if row.get("stale") else "") + fixture)
        from .nightshift_usage import gpu_reading, latest, words
        measured = {window: row for window in self.unknown_windows("claude-code") if (row := latest(window))}
        unknown = {app: self.unknown_windows(app) for app in EXPECTED_WINDOWS}
        for app, name in PLAN_APPS.items():  # an agent that is here and has not said how full its plan is gets one line
            if not (unknown.get(app) or app not in EXPECTED_WINDOWS) or self.agent_here(app)[0] is False:
                continue
            if policy.get("unknownLimit", "pace") == "pace" and self.paces(app):
                lines.append(one_at_a_time(app, policy.get("unknownPaceParallel") or 1))
            elif not any(row.get("app") == app for row in plan["rows"]):
                lines.append(f"{name} {UNSAID} yet.")
        for window, row in measured.items():
            lines.append(f"Claude Code used {words(row)} on this computer in the last " + ("5 hours" if window == "five_hour" else "7 days"))
        if plan["error"]:
            lines.append("How full your plans are could not be read just now.")
        if memory:
            lines.append(f"Memory: {memory['freeRamGb']} GB free now, room for {ready_gb(memory)} GB more before this computer slows down")
        if disk["freeGb"] is not None:
            lines.append(f"Disk space: {disk['freeGb']} GB free on {disk['drive']}")
        from .resource_admission import ResourceAdmission, effective_limits
        machine = ResourceAdmission().snapshot()
        from .native_resource_profiles import scheduling_limits
        machine_limits = effective_limits(machine, scheduling_limits())
        outside = outside_heavy_holders(policy)
        mine = [task["id"] for task in running if task.get("heavy")]
        lines.append("Heavy tasks (builds, renders): " + (f"{len(mine) + len(outside)} of {policy['heavySlots']} running" if policy.get("heavySlots") else "no limit"))
        quiet = quiet_window(policy, current)[0]
        gpu = gpu_reading()
        if gpu:
            lines.append(f"Graphics card: {gpu['name']}, {gpu['memoryUsedGb']} of {gpu['memoryTotalGb']} GB used, {gpu['busyPercent']}% busy; "
                         + ("kept for " + gpu_kept_for(policy) if policy.get("gpuReservedFor") else "quiet hours now" if quiet else "free for this list"))
        return {"schema": "neyvia.nightshift.scheduler.v1", "at": current.isoformat(timespec="seconds").replace("+00:00", "Z"),
                "policy": policy, "machine": machine, "machineLimits": machine_limits, "plan": plan, "memory": memory, "disk": disk,
                "heavy": {"total": policy.get("heavySlots"), "nightShift": mine, "outside": outside},
                "gpu": {"reservedFor": policy.get("gpuReservedFor"), "quietNow": quiet, "reading": gpu},
                "measured": measured, "unknownWindows": unknown,
                "running": [{"id": task["id"], "title": task.get("title"), "harness": task.get("harness"), "heavy": bool(task.get("heavy"))} for task in running],
                "waiting": waiting, "lines": lines}

    def policy(self):
        return {**DEFAULTS, **self.service.bus.get("nightshift.resources", {})}

    def update(self, patch):
        value = validate_policy(self.policy(), patch)
        with self.service.lock:
            from .neyvia_settings import update
            from .neyvia_workspace_tools import workspace_for
            update(workspace_for(self.service.bus.root, self.service.backend), {"nightShift": value})
            self.refresh_timers()
            for task in self.service.tasks():
                if task["status"] == "running" and task.get("runId"):
                    self.watch(task)
            self.service.dispatch()
        return value

    def wait_reason(self, task, running):
        policy = self.policy()
        self.refresh_timers()
        from .resource_admission import ResourceAdmission, holds_others_up, waiting_for
        ahead = [row for row in ResourceAdmission().snapshot() if holds_others_up(row)]
        if ahead:
            self.wake_at(datetime.now(timezone.utc) + timedelta(seconds=1), "dictation-priority")
            return wait("turn", waiting_for(self.service.broker, ahead) + " This starts by itself after that.")
        running = self.with_questions(running)
        working = [row for row in running if not row.get("waitsFor")]  # a task that waits for an answer uses no place
        if policy["paused"]:
            return wait("paused", "Work on its own is paused")
        held = disk_hold(task, policy.get("minFreeGb"))
        if held:
            # Nothing else wakes the board when space comes back: look again in a few minutes.
            self.wake_at(datetime.now(timezone.utc) + timedelta(seconds=DISK_RECHECK_SECONDS), "disk-recheck")
            return held
        totals = ledger.summary(self.service)
        if policy["maxNightSeconds"] and totals["night"]["elapsedSeconds"] >= policy["maxNightSeconds"]:
            return wait("budget", f"Your limit of {allowed_time(policy['maxNightSeconds'])} for this list is used up. Raise that under Limits and quiet hours.")
        budget = policy["perHarnessBudgets"].get(task["harness"]) or {}
        usage = totals["perHarness"][task["harness"]]
        token_cap = budget.get("maxTokens") or policy["maxTaskTokens"] or task.get("limits", {}).get("maxTaskTokens")
        if token_cap and task["harness"] == "opencode":
            return wait("budget", "OpenCode does not say how many tokens it uses, so it cannot keep to a token limit. Take that limit off, or give this to another agent.")
        agent = AGENTS[task["harness"]]
        if budget.get("maxTokens") and usage["unknownCompletedRuns"]:
            return wait("budget", f"{agent} has not said how many tokens its last tasks used, so Neyvia cannot tell whether the {budget['maxTokens']:,} you allow it are used up.")
        for maximum, observed, allowed in (("maxTokens", "reportedTokens", lambda: f"{budget['maxTokens']:,} tokens"),
                                           ("maxSeconds", "elapsedSeconds", lambda: allowed_time(budget["maxSeconds"]))):
            if budget.get(maximum) and usage[observed] >= budget[maximum]:
                return wait("budget", f"{agent} has used up the {allowed()} you allow it. Raise that under Limits and quiet hours.")
        if any(budget.get(key) for key in ("maxTokens", "maxSeconds")) and any(row["harness"] == task["harness"] for row in running):
            asking = next(filter(None, (asks_you(row) for row in running if row["harness"] == task["harness"])), "")
            return wait("budget", (asking + f". {agent}" if asking else f"Waits its turn: {agent}")
                        + " has a limit on its time or tokens, so it does one task at a time.")
        held = memory_hold(task, policy, memory_reading())
        if held:
            self.wake_at(datetime.now(timezone.utc) + timedelta(seconds=MACHINE_RECHECK_SECONDS), "memory-recheck")
            return held
        held = heavy_hold(task, running, policy)
        if held:
            if outside_heavy_holders(policy):  # a slot freed outside Night Shift wakes nothing here: look again soon
                self.wake_at(datetime.now(timezone.utc) + timedelta(seconds=MACHINE_RECHECK_SECONDS), "heavy-recheck")
            return held
        limit = policy["maxConcurrent"]
        if limit and len(working) >= limit:
            return wait("concurrency", "Waits its turn: " + ("another task is" if len(working) == 1 else f"{len(working)} tasks are") + " already running.")
        limit, same = policy["perHarness"].get(task["harness"]), sum(row["harness"] == task["harness"] for row in working)
        if limit and same >= limit:
            return wait("concurrency", f"Waits its turn: {agent} is already busy with " + ("another task." if same == 1 else f"{same} tasks."))
        if task.get("requiresGpu"):
            held = gpu_hold(policy)
            if held:
                return held
            using = next((row for row in running if row.get("requiresGpu")), None)
            if using:
                return wait("gpu", "Waiting for the graphics card: " + (asks_you(using) + " and keeps it." if asks_you(using) else "another task is using it."))
        held = self.not_set_up(task)
        if held:
            return held
        hold = self.hold_for(task)
        return (self.plan_hold(task, hold) or (self.unknown_pace(task, working) if hold else None)
                or self.pace_hold(task, working, hold, policy.get("paceBelowHoldPercent")))

    def folder_hold(self, folder, running, task=None):
        """Two tasks never write in one folder at once; say which one has it. Nor does a task begin beside a chat that works
        there, or that a restart cut off and that goes on there first."""
        from .nightshift import folder_lock_key
        there = next((row for row in self.with_questions(running) if folder_lock_key(row["folder"]) == folder), None)
        if there is None:
            taken = getattr(self.service.broker, "folder_taken", None)
            if task is None or taken is None or task["permissionMode"] in {"read-only", "plan"}:
                return None
            from .resource_admission import lead_chats
            words = taken(folder, leads=[*lead_chats(self.service.broker, task.get("parentSessionId")),
                                         *lead_chats(self.service.broker, task.get("askedFor")),
                                         *filter(None, ((task.get(key) or {}).get("sessionId") for key in ("resume", "continueChat")))])
            if words:  # a chat that ends wakes nothing here: look again soon
                self.wake_at(datetime.now(timezone.utc) + timedelta(seconds=FOLDER_RECHECK_SECONDS), "folder-recheck")
            return wait("folder", words) if words else None
        if there.get("waitsFor"):
            return wait("folder", asks_you(there) + ", and it works in the same folder. This starts by itself after that.")
        return wait("folder", f"Waits its turn: “{there.get('title') or 'another task'}” works in the same folder. This starts by itself after that.")

    def with_questions(self, running):
        """The running tasks, each with ``waitsFor``: "answer" or "approval" while its chat waits for the person, else ""."""
        rows = []
        for row in running:
            if "waitsFor" in row:  # looked at once for the whole board (NightShift.dispatch)
                rows.append(row)
                continue
            try:
                state = (self.service.broker.get_run(row["runId"]) or {}).get("state") if row.get("runId") else ""
            except Exception:  # noqa: BLE001 - a run that cannot be read counts as working
                state = ""
            rows.append({**row, "waitsFor": {"waiting_input": "answer", "waiting_approval": "approval"}.get(state, "")})
        return rows

    def hold_for(self, task):
        """The plan percentage that holds this task: its mission's own number, else the general one. Starting a task and
        watching it run must use the same number."""
        hold = self.policy()["holdAtPlanPercent"]
        if task.get("missionId"):
            from .neyvia_missions import records
            mission = next((row for row in records(self.service) if row["id"] == task["missionId"]), {})
            hold = mission.get("holdAtPlanPercent", hold)
        return hold

    def agent_here(self, app):
        """(can this agent run on this computer, why not). None when nobody can tell now. It looks only at this computer."""
        registry = getattr(self.service.broker, "registry", None)
        if registry is None or app not in PLAN_APPS:
            return None, None
        adapter, ready, why = registry.availability(app)
        return (None if not ready and (adapter is None or "could not be checked" in str(why)) else bool(ready)), str(why or "")

    def not_set_up(self, task):
        """What to do when the agent this task is for cannot run here, else None. It asks only this computer, never an account;
        an agent that could not be looked at now is left to the start itself, which waits longer and gives its own reason."""
        app = self.plan_app(task)
        here, why = self.agent_here(app)
        if here is not False:
            return None
        if "Local-only" in why or why.startswith("Neyvia found "):  # it is here; what stops it is said with what helps
            words = why + " Then this starts by itself."
        else:
            if task["harness"] == "neyvia" and app == "codex":  # for Neyvia's own agent an OpenAI key does as well
                from .connected_sessions.neyvia_options import _codex_missing
                if not _codex_missing(self.service.backend):
                    return None
            words = f"{PLAN_APPS[app]} isn't set up on this computer yet. Set it up in Connections, then this starts by itself."
        self.wake_at(datetime.now(timezone.utc) + timedelta(seconds=MACHINE_RECHECK_SECONDS), "setup-recheck:" + app)
        return wait("setup", words)

    def codex_signed_out(self):
        """Whether Connections or the last look at its plan saw Codex here without a sign-in, and no key stands in for it."""
        from .connected_sessions.live_limits import service_for
        from .connected_sessions.neyvia_options import _OWN_KEYS, _keys_present, setup_state
        needed, _ = setup_state(self.service.root, self.service.backend)
        if "not signed in" in needed.get(("codex", "openai-codex"), ""):
            return True
        try:
            return any(row.get("app") == "codex" and row.get("signedOut") for row in service_for(self.service.broker.root).snapshot()["providers"]) \
                and not _keys_present(self.service.backend, _OWN_KEYS["codex"])
        except Exception:  # noqa: BLE001 - unknown is not signed out
            return False

    def remaining_limits(self, task):
        """Return attempt limits without changing the user's stored task definition."""
        policy = self.policy()
        totals = ledger.summary(self.service)
        budget = policy["perHarnessBudgets"].get(task["harness"]) or {}
        usage = totals["perHarness"][task["harness"]]
        limits = {}
        for key, cap, used in (("maxTaskTokens", "maxTokens", "reportedTokens"), ("maxTaskSeconds", "maxSeconds", "elapsedSeconds")):
            values = [value for value in (policy[key], task.get("limits", {}).get(key)) if value is not None]
            if budget.get(cap):
                values.append(max(0.0, budget[cap] - usage[used]))
            if key == "maxTaskSeconds" and policy["maxNightSeconds"]:
                values.append(max(0.0, policy["maxNightSeconds"] - totals["night"]["elapsedSeconds"]))
            limits[key] = min(values) if values else None
        return limits

    def plan_app(self, task):
        app = task.get("harness")
        if app == "neyvia":
            route = str(start_model(task) or "").split("|")
            provider = route[1] if len(route) == 3 else "openai-codex" if task.get("model") else self.usual_provider()
            app = {"openai-codex": "codex", "claude-code": "claude-code"}.get(provider, "neyvia")
            if app == "codex" and self.key_alone():
                app = "neyvia"  # it runs on the person's OpenAI key: there is no plan to look after, and none to wait for
        return app

    def key_alone(self):
        """Neyvia's own agent has an OpenAI key and no Codex plan here. Kept for a few seconds, like ``usual_provider``."""
        read = self.__dict__.get("_key_alone")
        if read is None or time.monotonic() - read[0] > 15:
            from .connected_sessions.neyvia_options import openai_key_alone
            read = self._key_alone = (time.monotonic(), openai_key_alone(self.service.root, self.service.backend))
        return read[1]

    def usual_provider(self):
        """What Neyvia's own agent runs on when a task names no model: Codex, or without it the first one that is set up here,
        the same as for a new chat. Kept for a few seconds: one look at the list asks for every task."""
        read = self.__dict__.get("_usual")
        if read is None or time.monotonic() - read[0] > 15:
            from .connected_sessions.neyvia_options import start_route
            try:
                provider = start_route(self.service.root, self.service.backend)[1]
            except Exception:  # noqa: BLE001 - what is set up cannot be read now: its own default stands
                provider = "openai-codex"
            read = self._usual = (time.monotonic(), provider)
        return read[1]

    def pace_hold(self, task, running, hold, margin):
        """Close to the hold, run one task per app at a time instead of several (pacing, not a stop)."""
        app = self.plan_app(task)
        if not hold or margin is None or app not in PLAN_APPS or not any(self.plan_app(row) == app for row in running):
            return None
        from .connected_sessions.live_limits import service_for
        try:
            rows = [row for row in service_for(self.service.broker.root).snapshot()["limits"] if row.get("app") == app]
        except Exception:  # noqa: BLE001 - plan_hold already reported unreadable limits
            return None
        near = [row for row in rows if isinstance(row.get("usedPercent"), (int, float)) and not isinstance(row.get("usedPercent"), bool)
                and hold - margin <= row["usedPercent"] < hold]
        if not near:
            return None
        row = max(near, key=lambda item: item["usedPercent"])
        window = WINDOW_WORDS.get(window_key(row.get("window")), row.get("label") or row.get("window"))
        return wait("pace", f"Waits its turn: your {PLAN_APPS[app]} {window} limit is {round(row['usedPercent'])}% used, {100 - round(row['usedPercent'])}% left, so only one of its tasks "
                            f"runs at a time. At {hold}% they all wait.")

    def _no_plan(self, app):
        """True when the app itself answered that its sign-in has no plan windows, so no later reading can bring one."""
        from .connected_sessions.live_limits import service_for
        try:
            return any(row.get("app") == app and row.get("noPlan") for row in service_for(self.service.broker.root).snapshot()["providers"])
        except Exception:  # noqa: BLE001 - unknown is not "has no plan"
            return False

    def paces(self, app):
        """Whether an unknown window of this app paces its tasks instead of holding them."""
        return app in PACED_APPS or (app in PLAN_APPS and self._no_plan(app))

    def unknown_windows(self, app):
        """The plan windows of this app with no usable reading now: never reported, stale, or reset since the last reading
        (a reading whose reset time has passed says nothing about the new window)."""
        if app not in EXPECTED_WINDOWS:
            return []
        from .connected_sessions.live_limits import service_for
        try:
            rows = [row for row in service_for(self.service.broker.root).snapshot()["limits"] if row.get("app") == app]
        except Exception:  # noqa: BLE001 - nothing readable: every window is unknown
            rows = []
        current = datetime.now(timezone.utc)
        known = set()
        for row in rows:
            used, resets = row.get("usedPercent"), row.get("resetsAt")
            if row.get("stale") or isinstance(used, bool) or not isinstance(used, (int, float)):
                continue
            try:
                if resets and ledger.timestamp(resets) <= current:
                    continue
            except ValueError:
                continue
            known.add(window_key(row.get("window")))
        return [window for window in EXPECTED_WINDOWS[app] if window not in known]

    def unknown_pace(self, task, running):
        """An unknown window paces (one task of that app at a time) instead of holding."""
        app = self.plan_app(task)
        if self.policy().get("unknownLimit", "pace") != "pace" or not self.paces(app):
            return None
        if app in EXPECTED_WINDOWS and not self.unknown_windows(app):
            return None
        parallel = self.policy().get("unknownPaceParallel") or 1
        if sum(self.plan_app(row) == app for row in running) < parallel:
            return None
        return wait("pace", "Waits its turn: " + one_at_a_time(app, parallel))

    def plan_hold(self, task, hold):
        if self.policy().get("unknownLimit", "pace") == "pace" and self.paces(self.plan_app(task)):
            return self._known_hold(task, hold)
        reason = self._plan_hold(task, hold)
        if reason and not reason.until:  # unknown, stale, incomplete or rejected: look again in a minute (a reset has its own timer)
            self.wake_at(datetime.now(timezone.utc) + timedelta(seconds=MACHINE_RECHECK_SECONDS), "plan-recheck:" + self.plan_app(task))
        return reason

    def _known_hold(self, task, hold):
        """Hold only on what an app really reported: a window at or above the hold until its reset, or a rejected account.
        A window nobody reported, a stale reading or one whose reset has passed never holds by itself (it paces)."""
        app = self.plan_app(task)
        if not hold or app not in PLAN_APPS:
            return None
        from .connected_sessions.live_limits import service_for
        try:
            rows = [row for row in service_for(self.service.broker.root).snapshot()["limits"] if row.get("app") == app]
        except Exception:  # noqa: BLE001 - unreadable limits pace through unknown_pace, they do not hold
            return None
        current = datetime.now(timezone.utc)
        for row in rows:
            if row.get("status") == "rejected" and not row.get("stale"):
                self.wake_at(current + timedelta(seconds=MACHINE_RECHECK_SECONDS), "plan-recheck:" + app)
                return wait("plan", f"Waits: {PLAN_APPS[app]} says your account limit is reached. {EVERY_MINUTE}")
            used, resets = row.get("usedPercent"), row.get("resetsAt")
            if isinstance(used, bool) or not isinstance(used, (int, float)) or used < hold or not resets:
                continue
            try:
                when = ledger.timestamp(resets)
            except ValueError:
                continue
            if when <= current:
                continue
            self.wake_at(when, "plan-reset:" + app)
            return plan_full(app, row, used, when)
        return None

    def _plan_hold(self, task, hold):
        app = self.plan_app(task)
        if not hold or app not in PLAN_APPS:
            return None
        from .connected_sessions.live_limits import service_for
        try:
            root = getattr(getattr(self.service, "broker", None), "root", None)
            if root is None:
                return wait("plan", f"Waits: Neyvia cannot see how much of your plan is left. {EVERY_MINUTE}")
            state = service_for(root).snapshot()
            rows = [row for row in state["limits"] if row.get("app") == app]
        except Exception:
            return wait("plan", f"Waits: Neyvia cannot see how much of your plan is left. {EVERY_MINUTE}")
        if not rows and (app == "opencode" or self._no_plan(app)):  # only with unknownLimit "hold": a refresh cannot help
            return wait("plan", f"Waits: {PLAN_APPS[app]} does not say how full your plan is, and this list waits for that. "
                                "To let it start, turn off “Wait when a plan is nearly used up” under Limits and quiet hours.")
        if not rows or any(row.get("stale") for row in rows):
            if app == "codex" and self.codex_signed_out():
                return wait("plan", "Waits: Codex isn't signed in on this computer. Sign in under Connections, then this starts by itself.")
            return wait("plan", f"Waits: Neyvia cannot see how much of your {PLAN_APPS[app]} plan is left. {EVERY_MINUTE}")
        if app == "claude-code" and not {"five_hour", "seven_day"} <= {row.get("window") for row in rows}:
            return wait("plan", f"Waits: Claude Code has not said how much of both its limits is left. {EVERY_MINUTE}")
        current = datetime.now(timezone.utc)
        for row in rows:
            used, resets = row.get("usedPercent"), row.get("resetsAt")
            if row.get("status") == "rejected":
                return wait("plan", f"Waits: {PLAN_APPS[app]} says your account limit is reached. {EVERY_MINUTE}")
            if isinstance(used, bool) or not isinstance(used, (int, float)) or not resets:
                return wait("plan", f"Waits: Neyvia cannot see how much of your {PLAN_APPS[app]} plan is left. {EVERY_MINUTE}")
            if used < hold:
                continue
            try:
                when = ledger.timestamp(resets)
            except ValueError:
                continue
            if when <= current:
                continue
            self.wake_at(when, "plan-reset:" + app)
            return plan_full(app, row, used, when)
        return None

    def wake_at(self, when, key="plan-reset", callback=None):
        delay = max(0.05, (when - datetime.now(timezone.utc)).total_seconds() + 0.05)
        timer = self.timers.get(key)
        if timer and timer.is_alive() and getattr(timer, "due", None) == when:
            return
        self.release(key)
        def wake():
            with self.service.lock:
                if self.service.closed.is_set():
                    return
                if self.timers.get(key) is timer:
                    self.timers.pop(key, None)
                (callback or self.service.dispatch)()
        timer = threading.Timer(delay, wake)
        timer.daemon, timer.due = True, when
        self.timers[key] = timer
        timer.start()

    def refresh_timers(self):
        policy = self.policy()
        _, boundary = quiet_window(policy)
        if boundary:
            self.wake_at(boundary, "quiet-boundary", self.policy_boundary)
        else:
            self.release("quiet-boundary")
        if policy["maxNightSeconds"]:
            deadline = ledger.timestamp(ledger.period(self.service)["startedAt"]) + timedelta(seconds=policy["maxNightSeconds"])
            if deadline > datetime.now(timezone.utc):
                self.wake_at(deadline, "night-deadline", self.policy_boundary)
            else:
                self.release("night-deadline")
        else:
            self.release("night-deadline")

    def policy_boundary(self):
        self.refresh_timers()
        for task in self.service.tasks():
            if task["status"] == "running" and task.get("runId"):
                self.watch(task)
        self.service.dispatch()

    def release(self, identity):
        timer = self.timers.pop(identity, None)
        if timer:
            timer.cancel()

    def watch(self, task):
        if not task:
            return
        with self.service.lock:
            self.release(task["id"])
            try:
                run = self.service.broker.get_run(task["runId"])
            except Exception as exc:
                if getattr(exc, "code", None) == "run_not_found":
                    return
                raise
            if task["status"] != "running" or run["state"] in {"completed", "failed", "cancelled", "interrupted"}:
                return
            policy = self.policy()
            # Running work stops only for a limit the app really reported. A reading that failed or grew old (a slow
            # moment, no network, a PC that slept) keeps new tasks from starting, but it is no reason to cut one off.
            plan_reason = self._known_hold(task, self.hold_for(task))
            if plan_reason:
                self.service.stop(task["id"], LIMIT_STOP + plan_reason.removeprefix("Waits: ").removesuffix(" " + EVERY_MINUTE))
                return
            totals = ledger.summary(self.service)
            if policy["maxNightSeconds"] and totals["night"]["elapsedSeconds"] >= policy["maxNightSeconds"]:
                self.service.stop(task["id"], LIMIT_STOP + f"your limit of {allowed_time(policy['maxNightSeconds'])} for this list is used up.")
                return
            if task.get("requiresGpu") and gpu_hold(policy):
                self.service.stop(task["id"], LIMIT_STOP + (f"you keep the graphics card for {gpu_kept_for(policy)}." if policy["gpuReservedFor"]
                                                            else "your quiet hours for the graphics card began."))
                return
            row = ledger.attempt(self.service, task["runId"])
            saved = json.loads(row["effective_limits"]) if row and row["effective_limits"] else {}
            limits = {}
            for key in ("maxTaskTokens", "maxTaskSeconds"):
                values = [value for value in (policy[key], task.get("limits", {}).get(key), saved.get(key)) if value is not None]
                limits[key] = min(values) if values else None
            tokens = (run.get("usage") or {}).get("totalTokens")
            reported = bool((run.get("usage") or {}).get("reportedByTransport"))
            budget = policy["perHarnessBudgets"].get(task["harness"]) or {}
            usage = totals["perHarness"][task["harness"]]
            if budget.get("maxTokens") and usage["reportedTokens"] >= budget["maxTokens"]:
                self.service.stop(task["id"], LIMIT_STOP + f"{AGENTS[task['harness']]} has used up the {budget['maxTokens']:,} tokens you allow it.")
                return
            if limits["maxTaskTokens"] is not None and run.get("usage") and (tokens is None or not reported):
                self.service.stop(task["id"], LIMIT_STOP + f"it has a token limit, and {AGENTS[task['harness']]} does not say how many tokens it uses.")
                return
            if limits["maxTaskTokens"] is not None and isinstance(tokens, int) and not isinstance(tokens, bool) and tokens >= limits["maxTaskTokens"]:
                self.service.stop(task["id"], LIMIT_STOP + f"it used {tokens:,} tokens, and you allow {limits['maxTaskTokens']:,} for one task.")
                return
            started = ledger.timestamp(row["started"]) if row and row["started"] else (ledger.timestamp(run["startedAt"]) if run.get("startedAt") else datetime.now(timezone.utc))
            elapsed = (datetime.now(timezone.utc) - started).total_seconds()
            deadlines = []
            if limits["maxTaskSeconds"] is not None:
                deadlines.append(limits["maxTaskSeconds"] - elapsed)
            if budget.get("maxSeconds"):
                deadlines.append(budget["maxSeconds"] - usage["elapsedSeconds"])
            if policy["maxNightSeconds"]:
                deadlines.append(policy["maxNightSeconds"] - totals["night"]["elapsedSeconds"])
            if deadlines:
                remaining = min(deadlines)
                if remaining <= 0:
                    self.expire(task["id"], task["runId"])
                else:
                    self.wake_at(datetime.now(timezone.utc) + timedelta(seconds=remaining), task["id"], lambda: self.expire(task["id"], task["runId"]))
            self.refresh_timers()

    def expire(self, identity, run_id):
        with self.service.lock:
            if self.service.closed.is_set():
                return
            task = self.service.get(identity)
            if task and task["status"] == "running" and task["runId"] == run_id:
                self.service.stop(identity, TIME_STOP)
