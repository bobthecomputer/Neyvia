"""The self-check's receipt: starting it, reading it, its plain verdict and its fix button.

self_check.py does the checking, in its own hidden low-priority process. This module is the service's side: it writes
and reads .agent_control/proofs/readiness.json and never runs a check itself.
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path

SETTLE_SECONDS = 45.0  # a service that just started loads its chats first
QUIET_SECONDS = 120.0  # without a key or pointer moved this long, nobody is at the computer


def _path(root):
    return Path(root) / ".agent_control/proofs/readiness.json"


def _write(root, payload):
    from .durability import atomic_write_json
    path = _path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, payload)


def _in_release():
    """True when this code runs from a frozen release (releases/<stamp>/backend with release.json beside it).

    A release is sealed and shares unchanged files with other releases through hard links, so rebuilding its module
    map in place would rewrite those releases too (2 Nov); there the fix is a new update, not the map button."""
    return (Path(__file__).resolve().parents[2].parent / "release.json").is_file()


def _fix_for(error):
    """One plain next step for a failure text; the default is to run the check again after looking at the cause.

    ``action`` names what the fix button runs (see fix()): "module-map" rebuilds the module map, "rerun" runs the
    self-check again; no action means only the person can do it, and the label says what."""
    text = str(error or "")
    if any(phrase in text for phrase in ("Module map drifted", "Generated module documentation drifted",
                                          "Module documentation has stale owners")):
        if _in_release():
            return {"label": "Apply the update again: this installed version's module map does not match its own files.",
                    "tool": "update_apply", "action": None, "who": "you"}
        return {"label": "Rebuild the module map from the source (it is out of date), then check again.", "tool": "verify",
                "action": "module-map", "button": "Rebuild the module map"}
    if "can't open file" in text and "scripts" in text:
        return {"label": "Apply the update again: this version was packed without a script the self-check runs.", "tool": "update_apply",
                "action": None, "who": "you"}
    return {"label": "Run the self-check again; if it fails the same way, the cause above is the one to fix.", "tool": "verify",
            "action": "rerun", "button": "Check again"}


def plain(data):
    """The self-check as a person reads it: what was checked, what failed and why, what could not run, one thing to do.

    Added beside the receipt's own fields (nothing is removed), so the screen shows this instead of building it.
    """
    state = data.get("state")
    counts = data.get("counts") or {}
    total, passed, missed, single = (counts.get(key, 0) for key in ("groups", "passed", "notRun", "cannot"))
    failures = [row for row in data.get("failures") or [] if isinstance(row, dict)]
    count = data.get("failureCount", len(failures))
    skipped = [{"what": str(row.get("claim")), "why": str(row.get("error"))[:300]} for row in data.get("notRun") or [] if isinstance(row, dict)][:6]
    again = {"label": "Check again: what did not run goes first.", "tool": "verify", "action": "rerun", "button": "Check again"}
    if state == "passed":
        return {"verdict": "green", "headline": "Self-check passed" + (f": all {total} groups." if total else "."), "failed": [], "notRun": [],
                "fix": None}
    if state == "running":
        done = f" {total} of {total + data.get('todo', 0)} groups done, {counts.get('failed', 0) or 'none'} with a problem." if total else ""
        if data.get("paused"):
            return {"verdict": "checking", "headline": f"The self-check waits: {data['paused']}." + done + " It goes on by itself.",
                    "failed": [], "notRun": [], "fix": {"label": "It can also go on now, while you work.", "tool": "verify",
                                                        "action": "rerun", "button": "Go on now"}}
        return {"verdict": "checking", "headline": "The self-check is running." + done + " Neyvia works normally meanwhile.", "failed": [],
                "notRun": [], "fix": None}
    if state == "partial":
        left = " ".join(([f"{missed} did not run."] if missed else []) + ([f"{single} single checks cannot run on this PC."] if single else []))
        return {"verdict": "partial", "headline": f"No problem found: {passed} of {total} groups passed. {left}".strip(), "failed": [],
                "notRun": skipped, "fix": again if data.get("waiting") else None}
    if state == "failed":
        shown = [{"what": str(row.get("claim")), "why": str(row.get("error"))[:300]} for row in failures[:6]]
        fix = _fix_for(shown[0]["why"] if shown else "")
        # The card shows the headline and this line; the failed rows sit in collapsed details, so the line names the
        # first one and its reason itself (2 Nov, scratch 48423: "the cause above" pointed at nothing).
        if shown and fix.get("action") == "rerun":
            fix = {**fix, "label": f"{shown[0]['what']} failed: {' '.join(shown[0]['why'].split())[:160]}. Fix that and check again "
                                   "(if it passes with no fix, the failure was a one-off)."}
        note = f" {missed} of {total} groups did not run." if missed else ""
        return {"verdict": "red", "headline": f"Self-check found {count} problem{'s' if count != 1 else ''}." + note + " Neyvia still works.",
                "failed": shown, "notRun": skipped, "fix": fix}
    if state == "error":
        why = str(data.get("error") or "It stopped before it could finish.")[:300]
        return {"verdict": "red", "headline": "The self-check could not finish. Neyvia still works.",
                "failed": [{"what": "self-check", "why": why}], "notRun": [], "fix": _fix_for(why)}
    return {"verdict": "unknown", "headline": data["reason"] if data.get("stopped") else "No self-check has run yet.", "failed": [],
            "notRun": [], "fix": {**again, "label": "Run the self-check."}}


def _birth(pid):
    """When this process started, so a reused process number is never taken for the checker; None when it is gone."""
    import psutil
    try:
        return round(psutil.Process(int(pid)).create_time(), 2)
    except (psutil.Error, TypeError, ValueError):
        return None


def status(root):
    try:
        data = json.loads(_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {"state": "unknown", "reason": "No self-check has been started on this workspace"}
    if data.get("state") == "running" and (data.get("birth") is None or _birth(data.get("pid")) != data["birth"]):
        # The checker died mid-run (or the PC restarted); do not claim it is still running.
        data = {**data, "state": "unknown", "reason": "The process that ran this self-check is gone"}
    return {**data, "plain": plain(data)}


def area_receipt(root, area, chapter=None):
    """One area's newest verification row (proof_verifier keeps one per area and per adapter chapter).

    A chapter is answered by its own chapter run or by a newer whole-area run, whichever is newer; a receipt
    written before per-area rows existed is read from latest.json. Unknown or never-run areas give None.
    """
    import re
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(area or "")) or (chapter and not re.fullmatch(r"[a-z0-9][a-z0-9-]*", str(chapter))):
        raise ValueError("area and chapter are proof area / adapter chapter names")
    folder = Path(root) / ".agent_control/proofs/areas"
    rows = []
    for name in ([area + "~" + chapter] if chapter else []) + [area]:
        try:
            row = json.loads((folder / (name + ".json")).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(row, dict) and (not row.get("chapters") or not chapter or chapter in row["chapters"]):
            rows.append(row)
    if not rows:
        try:
            report = json.loads((Path(root) / ".agent_control/proofs/latest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None
        rows = [{**row, "at": report.get("at"), "sourceStable": report.get("sourceStable"), "chapters": report.get("selectedAdapterChapters")}
                for row in report.get("areas") or [] if isinstance(row, dict) and row.get("area") == area]
        rows = [row for row in rows if not row.get("chapters") or (chapter and chapter in row["chapters"])]
    return max(rows, key=lambda row: str(row.get("at") or "")) if rows else None


def _idle_seconds():
    """Seconds since a key or the pointer was last moved on this computer; None where that cannot be read."""
    import sys
    try:
        if os.name == "nt":
            from .waiting_agents import _windows_signals
            return float(_windows_signals()["idleSeconds"])
        if sys.platform == "darwin":
            import ctypes
            read = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics").CGEventSourceSecondsSinceLastEventType
            read.restype, read.argtypes = ctypes.c_double, (ctypes.c_int32, ctypes.c_uint32)
            return float(read(0, 0xFFFFFFFF))  # this sign-in's input, of any kind
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        pass
    return None


def _on_battery():
    import psutil
    try:
        battery = psutil.sensors_battery()
    except (AttributeError, OSError, RuntimeError, psutil.Error):  # no such reading on this system
        return False
    return battery is not None and battery.power_plugged is False


def _asked(root):
    """The note that somebody asked for the check that is standing aside: it goes on, whoever uses the computer."""
    return _path(root).with_name("self-check-asked")


def _go_on(root, data):
    """Somebody asks for a self-check while the automatic one runs: from now on that one no longer waits. False when it never did."""
    if not data.get("considerate"):
        return False
    _asked(root).touch()
    return True


def held_back(root, *, idle=_idle_seconds, on_battery=_on_battery, now=time.time):
    """Why a self-check nobody asked for waits, in the words the screen shows, or an empty string."""
    if _asked(root).exists():
        return ""
    if on_battery():
        return "this computer runs on its battery"
    from .ui_command_bus import bus_for
    from .ui_visibility import KEY, MAX_AGE
    try:
        shown = list(bus_for(root).get(KEY, {}).values())
    except (OSError, ValueError, sqlite3.Error):
        return ""  # nothing says that somebody is looking
    looking = [row for row in shown if row.get("visible") and row.get("focused") and 0 <= now() - row.get("observedAt", 0) <= MAX_AGE]
    if not looking:
        return ""
    # A window left in front of an empty chair does not count; a phone or another computer says nothing about this one's keys.
    resting = idle()
    here_only = all(row.get("desktop") for row in looking)
    return "" if here_only and resting is not None and resting >= QUIET_SECONDS else "you are using Neyvia"


def run_here(root, *, seconds, wait=0.0, owner=0, only=None, considerate=False):
    """Run the self-check in this process (self_check.main calls it) and keep the receipt current; returns an exit code."""
    import psutil
    from . import self_check
    from .runs_root import runs_root
    started, born = time.time(), _birth(owner) if owner else None
    mine = {"pid": os.getpid(), "birth": _birth(os.getpid()), "startedAt": started, "timeoutSeconds": seconds,
            **({"considerate": True} if considerate else {})}

    def alive():
        return not owner or (born is not None and _birth(owner) == born)

    def follow_owner():
        while alive():
            time.sleep(2)
        for child in psutil.Process().children(recursive=True):  # only what this checker started itself
            try:
                child.kill()
            except psutil.Error:
                pass
        self_check.clear_work(root)
        os._exit(3)
    if os.name == "nt":
        psutil.Process().nice(psutil.BELOW_NORMAL_PRIORITY_CLASS)
    else:
        try:
            os.nice(10)  # the groups it starts go lower still (contract_resources)
        except OSError:
            pass  # a Mac refuses it to a program that is at the very end already
    if owner:
        threading.Thread(target=follow_owner, name="self-check-owner", daemon=True).start()
    _write(root, {"state": "running", **mine})
    time.sleep(wait)
    work = runs_root()
    try:
        # Scratch goes in the runs folder: D:/NeyviaRuns, or C:/NeyviaRuns when D: is gone (the D: drive failed on
        # 22 Nov and the self-check used to refuse to run at all).
        (work / "P22").mkdir(parents=True, exist_ok=True)
        result = self_check.run(root, seconds=seconds, only=only, alive=alive, publish=lambda payload: _write(root, {**payload, **mine}),
                                **({"hold": lambda: held_back(root)} if considerate else {}))
    except OSError as exc:
        result = {"state": "error", "needsFolder": str(work), "failures": [],
                  "error": f"The self-check could not run: its work folder {work} cannot be created ({exc.strerror or exc}). "
                           "Neyvia works normally; set NEYVIA_RUNS_ROOT to a folder with free space and restart the service."} \
            if not work.is_dir() else {"state": "error", "failures": [], "error": str(exc)[-600:]}
    except Exception as exc:  # noqa: BLE001 - the receipt must say why
        result = {"state": "error", "error": f"{type(exc).__name__}: {exc}"[-600:], "failures": []}
    finally:
        self_check.clear_work(root)
    mine.pop("considerate", None)  # it is over: a click starts a new one
    _asked(root).unlink(missing_ok=True)
    _write(root, {**result, **mine, "finishedAt": time.time(), "durationMs": int((time.time() - started) * 1000)})
    return 0 if result["state"] == "passed" else 1


def _start(root, seconds, wait=0.0, only=None, considerate=False):
    """Start the checker as its own hidden low-priority process; the receipt says at once that it runs."""
    import subprocess
    import sys
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    source = Path(__file__).resolve().parents[1]
    _asked(root).unlink(missing_ok=True)
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(source), os.environ.get("PYTHONPATH")])), "PYTHONUTF8": "1"}
    command = [sys.executable, "-m", "grant_agent.self_check", "--root", str(root), "--seconds", str(seconds), "--wait", str(wait),
               "--owner", str(os.getpid()), *(["--considerate"] if considerate else []), *(["--only", *only] if only else [])]
    _write(root, {"state": "running", "startedAt": time.time(), "pid": os.getpid(), "birth": _birth(os.getpid()), "timeoutSeconds": seconds})
    from .local_network_policy import LocalOnlyError, register_idle_child, stop_child
    with _path(root).with_name("self-check.log").open("wb") as stream:
        try:
            process = subprocess.Popen(command, cwd=source.parent, env=env, stdin=subprocess.DEVNULL, stdout=stream, stderr=stream,
                                       **hidden_windows_subprocess_kwargs())
        except LocalOnlyError:
            _did_not_run(root, "The self-check does not run while Local only is on.")
            raise
    process.stopped_on_purpose = False

    def stop():
        process.stopped_on_purpose = True
        return stop_child(process)
    register_idle_child(process, kind="Self-check", busy=lambda: False, stop=stop)
    return process


def _did_not_run(root, reason):
    """The receipt of a check that was stopped on purpose or not allowed to start: no result, and nothing is wrong."""
    _write(root, {"state": "unknown", "stopped": True, "reason": reason, "failures": [], "finishedAt": time.time()})


def _ended(root, process, timeout=None):
    """Wait for the checker; one that died before it wrote a result says so, with the reason its log gives."""
    import subprocess
    from .self_check import what_matters
    try:
        process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        return  # it is finishing its last group
    if json.loads(_path(root).read_text(encoding="utf-8")).get("state") == "running":
        if getattr(process, "stopped_on_purpose", False):
            _did_not_run(root, "The self-check was stopped before it finished.")
            return
        why = what_matters(_path(root).with_name("self-check.log").read_text(encoding="utf-8", errors="replace"))
        _write(root, {"state": "error", "failures": [], "finishedAt": time.time(),
                      "error": f"The self-check stopped before it wrote a result (exit code {process.returncode}). {why}".strip()})


def run_now(root, *, timeout_seconds=55.0, only=None):
    """Run the self-check and wait for it; one that is already running is reported instead of started twice (and no longer
    waits for the person)."""
    data = status(root)
    if data["state"] == "running":
        _go_on(root, data)
    else:
        _ended(root, _start(root, timeout_seconds, only=only), timeout_seconds + 90)
    return status(root)


def _fix_timeout(previous):
    """The time limit of a self-check started by the fix button. After a run that ran out of time, "Check again" with
    the same limit fails the same way on the same busy PC (2 Nov, scratch 48423; 13 Nov: 600 s on a busy PC), so it gets
    twice that limit and at least NEYVIA_PROOF_FIX_TIMEOUT_SECONDS (1800), at most 2 hours.
    Off: NEYVIA_PROOF_FIX_LONGER=0 keeps the startup limit."""
    startup = float(os.environ.get("NEYVIA_PROOF_STARTUP_TIMEOUT_SECONDS", "600"))
    ran_out = previous.get("state") == "partial"
    if not ran_out or os.environ.get("NEYVIA_PROOF_FIX_LONGER", "1") == "0":
        return startup
    limit = float(previous.get("timeoutSeconds") or startup)
    return min(max(2 * limit, float(os.environ.get("NEYVIA_PROOF_FIX_TIMEOUT_SECONDS", "1800"))), 7200.0)


def fix(root, action):
    """The fix button: run the fix the red step names, then start the self-check again. Returns what was done."""
    import subprocess
    import sys
    previous = status(root)
    if previous.get("state") == "running":
        if action == "rerun" and _go_on(root, previous):
            return {"ok": True, "done": "The self-check goes on now, also while you use Neyvia.", "selfCheck": status(root)}
        return {"ok": False, "error": "The self-check is running; wait for it to finish."}
    done = ""
    if action == "module-map" and _in_release():
        return {"ok": False, "error": "This is an installed version; it is never changed in place. Apply the update again."}
    if action == "module-map":
        repo = Path(__file__).resolve().parents[2]
        result = subprocess.run([sys.executable, str(repo / "scripts/generate_module_map.py")], cwd=repo, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=900,
                                **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        if result.returncode:
            return {"ok": False, "error": "The module map could not be rebuilt: " + " ".join((result.stderr or result.stdout).split())[-400:]}
        done = "Rebuilt the module map. "
    elif action != "rerun":
        return {"ok": False, "error": "This step has no automatic fix; follow what it says."}
    limit = _fix_timeout(previous)
    start_background(root, timeout_seconds=limit)
    longer = f" It has {int(limit)} s this time." if limit > float(os.environ.get("NEYVIA_PROOF_STARTUP_TIMEOUT_SECONDS", "600")) else ""
    return {"ok": True, "done": done + "The self-check is running again." + longer, "selfCheck": status(root)}


def start_background(root, *, timeout_seconds=600.0, wait=0.0, considerate=False):
    """Start the self-check without waiting for it. ``considerate``: nobody asked for it, so it waits while the person
    uses Neyvia or the computer runs on its battery (held_back)."""
    process = _start(root, timeout_seconds, wait, considerate=considerate)
    threading.Thread(target=_ended, args=(root, process), name="self-check-ended", daemon=True).start()
    return process


def after_local_only(root, **options):
    """Local only stopped the self-check or kept it from starting: run it now that it is off."""
    if status(root).get("stopped"):
        start_background(root, **options)
