"""The check after every switch: scripts/live_check.py run against the service that was just switched, in plain words.

`nx_promote serve` and Apply call ``check(port, root)`` at their very end. live_check.py itself stays read-only and
never signs in; this caller already holds the local owner's loopback session (Apply's own page check uses the same),
and hands it over through NEYVIA_SESSION_TOKEN so the voice, bell and chat checks run instead of saying SKIP.

Every failed line comes back with what to do. Off switch: NEYVIA_AFTER_SWITCH_CHECK=0.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .subprocess_utils import background_creationflags

REPO = Path(__file__).resolve().parents[2]
HIDDEN = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
LINE = re.compile(r"^(PASS|FAIL|SKIP)\s+([^:]+):\s*(.*)$")

# What to do when a check is red; the self-check line carries its own "Fix:".
WHAT_TO_DO = {
    "health": "Roll back now: uv run python scripts/apply_update.py rollback (or npm run apply -- rollback).",
    "self-check": "Open Settings, Updates and help, Neyvia's check of itself. Press the button beside what to do; if there is none, do what it says.",
    "voice ready": "Open Settings, Speech. If it says the speech engine stopped, press Start it again; if that does not help, roll back.",
    "bell matches Needs you": "Open the bell and Needs you once so both reload; if the counts still differ, restart the service.",
    "no stale test items": "Open Needs you and dismiss the items that came from a test run; real questions stay.",
    "a chat opens": "Restart the service; if chats still do not list, roll back.",
}


def enabled() -> bool:
    return os.environ.get("NEYVIA_AFTER_SWITCH_CHECK", "1") != "0"


def _session(port: int) -> str:
    """The local owner's loopback session cookie, the one Apply already signs in with."""
    from .neyvia_apply import Service
    service = Service(port)
    service.call("onboarding_state_command", {}, timeout=60)
    return next((c.value for c in service.cookies if c.name == "grand_agent_session"), "")


def _health(port: int) -> dict:
    import json
    from .local_caller import open_local
    with open_local(f"http://127.0.0.1:{port}/api/health", timeout=20) as response:
        return json.loads(response.read())


def check(port: int, root: Path | str | None, *, wait_for_self_check: float | None = None, session_token: str | None = None) -> dict:
    """Run live_check.py once (after letting a running self-check finish, up to ``wait_for_self_check`` seconds) and
    return {verdict, line, rows, seconds}. ``verdict`` is passed, failed, unreachable or off."""
    started = time.perf_counter()
    if not enabled():
        return {"verdict": "off", "line": "The check after the switch is switched off (NEYVIA_AFTER_SWITCH_CHECK=0).", "rows": []}
    wait = float(os.environ.get("NEYVIA_AFTER_SWITCH_WAIT", "150")) if wait_for_self_check is None else wait_for_self_check
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        try:
            if _health(port).get("selfCheck") != "running":
                break
        except OSError:
            pass
        time.sleep(3)
    env = dict(os.environ)
    try:
        env["NEYVIA_SESSION_TOKEN"] = session_token or _session(port)
    except Exception:  # noqa: BLE001 - without a session the signed-in checks say SKIP and why
        env.pop("NEYVIA_SESSION_TOKEN", None)
    command = [sys.executable, str(REPO / "scripts/live_check.py"), str(port)] + (["--root", str(root)] if root else [])
    try:
        done = subprocess.run(command, cwd=REPO, env=env, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=400, **HIDDEN)
        output, code = done.stdout, done.returncode
    except subprocess.TimeoutExpired:
        output, code = "", 2
    return summarize(output, code, port, round(time.perf_counter() - started, 1), no_self_check=_started_without_self_check(port))


NO_SELF_CHECK = ("this service was started with --skip-proof-self-check, so it never runs one; "
                 "start it without that option to get a self-check")
# A chat list that only answered too late is slow, not gone: rolling back at once would undo a working update (2 Nov,
# scratch 48418: the sidebar took 112-125 s on every switch while chats still listed).
SLOW_CHATS = ("Open the sidebar and give it a few minutes. If the chats then list, the update works and the list is "
              "only slow; if they never list, restart the service, then roll back.")


def summarize(output: str, code: int, port: int, seconds: float, *, no_self_check: bool = False) -> dict:
    """live_check.py's lines -> {verdict, line, rows}: every FAIL gets what to do, in plain words. A service started
    without its self-check says so as SKIP; "restart the service so it runs" would never make it run (2 Nov)."""
    rows = []
    for text in output.splitlines():
        found = LINE.match(text.strip())
        if found:
            verdict, name, reason = found.groups()
            if no_self_check and name.strip() == "self-check" and verdict == "FAIL" and "'unknown'" in reason:
                verdict, reason = "SKIP", NO_SELF_CHECK
            todo = WHAT_TO_DO.get(name.strip(), "Roll back if the app does not work.")
            if name.strip() == "a chat opens" and "timed out" in reason:
                todo = SLOW_CHATS
            rows.append({"check": name.strip(), "verdict": verdict, "reason": reason.strip(),
                         **({"whatToDo": todo} if verdict == "FAIL" else {})})
    failed = [row for row in rows if row["verdict"] == "FAIL"]
    passed = sum(row["verdict"] == "PASS" for row in rows)
    skipped = [row for row in rows if row["verdict"] == "SKIP"]
    if code == 2 or not rows:
        line = (f"After the switch the app on port {port} did not answer. "
                f"What to do: {WHAT_TO_DO['health']}")
        return {"verdict": "unreachable", "line": line, "rows": rows, "output": output[-2000:], "seconds": seconds}
    if failed:
        first = failed[0]
        line = (f"After the switch, {len(failed)} of {len(rows)} checks failed. {first['check'].capitalize()}: {first['reason']} "
                f"What to do: {first['whatToDo']}" + (f" ({len(failed) - 1} more in the details.)" if len(failed) > 1 else ""))
    else:
        line = (f"After the switch everything checked is fine: {passed} checks passed"
                + (f", {len(skipped)} skipped ({'; '.join(row['check'] + ': ' + row['reason'] for row in skipped)[:200]})" if skipped else "")
                + f" ({seconds:g} s).")
    return {"verdict": "failed" if failed else "passed", "line": line, "rows": rows, "seconds": seconds}


STILL_RUNNING = " The self-check is still running; its result is added here when it ends."


def follow_wanted() -> bool:
    """The after-switch check does not wait for a running self-check; a helper adds its verdict later (2 Nov: the wait
    was up to 150 s of every switch; 13 Nov: a busy PC's self-check ran its full 600 s, longer than any wait).
    Off: NEYVIA_AFTER_SWITCH_FOLLOW=0 waits up to NEYVIA_AFTER_SWITCH_WAIT as before."""
    return os.environ.get("NEYVIA_AFTER_SWITCH_FOLLOW", "1") != "0"


def self_check_running(after: dict) -> bool:
    return any(row.get("check") == "self-check" and row.get("verdict") == "SKIP" and "still running" in row.get("reason", "")
               for row in after.get("rows") or [])


def follow(port: int, root: Path | str | None, job_path: Path | str, started_at: float, *, wait: float | None = None,
           poll: float = 10.0) -> dict:
    """Wait for the self-check that was still running when the after-switch check ran, check again, and write the new
    verdict and line into that same apply.json job. A newer job in the file is left alone."""
    from .neyvia_apply import read_json, save
    wait = float(os.environ.get("NEYVIA_AFTER_SWITCH_FOLLOW_WAIT", "1800")) if wait is None else wait
    deadline, state = time.monotonic() + wait, "running"
    while time.monotonic() < deadline:
        try:
            state = _health(port).get("selfCheck")
        except OSError:
            state = "unreachable"
        if state != "running":
            break
        time.sleep(poll)
    if state == "running":
        after = {"verdict": "unknown", "rows": [], "line": f"The self-check was still running {wait / 60:g} minutes after "
                 "the switch; Settings, Updates and help shows its result when it ends."}
    else:
        after = check(port, root, wait_for_self_check=0)
    job_path = Path(job_path)
    job = read_json(job_path)
    if job.get("startedAt") != started_at:
        return {"written": False, "why": "a newer update replaced this job", **after}
    old = str((job.get("afterSwitch") or {}).get("line") or "")
    message = str(job.get("message") or "")
    job["message"] = (message.replace(old, after["line"]) if old and old in message else message + " " + after["line"]).strip()
    job["afterSwitch"] = {**after, "followed": True, "followedAt": time.time()}
    save(job_path, job)
    return {"written": True, **after}


def start_follow(port: int, root: Path | str | None, job_path: Path, started_at: float) -> int | None:
    """The follow helper as its own hidden process, so the Apply worker can exit; returns its PID."""
    flags = background_creationflags()  # not DETACHED_PROCESS too: Windows would then ignore CREATE_NO_WINDOW
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, [str(REPO / "src"), os.environ.get("PYTHONPATH")]))}
    command = [sys.executable, "-m", "grant_agent.after_switch", "follow", str(port), str(root or ""), str(job_path), repr(started_at)]
    process = subprocess.Popen(command, cwd=REPO, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, creationflags=flags, **({"start_new_session": True} if os.name != "nt" else {}))
    return process.pid


def _started_without_self_check(port: int) -> bool:
    """Whether the service listening on ``port`` was started with --skip-proof-self-check (test services are)."""
    try:
        import psutil
        from .local_pages import tcp_connections
        for pid, connection in tcp_connections():
            if connection.laddr and connection.laddr.port == port and pid and (connection.status == psutil.CONN_LISTEN
                    or (connection.status == psutil.CONN_NONE and not connection.raddr)):
                return "--skip-proof-self-check" in psutil.Process(pid).cmdline()
    except Exception:  # noqa: BLE001 - unknown start options keep the plain FAIL line
        return False
    return False


def root_of(port: int) -> Path | None:
    """The state folder of the service listening on ``port`` (its --root argument), so the self-check receipt is read
    from the install that was switched, not from a source checkout."""
    try:
        import psutil
        from .local_pages import tcp_connections
        for pid, connection in tcp_connections():
            if connection.laddr and connection.laddr.port == port and pid and (connection.status == psutil.CONN_LISTEN
                    or (connection.status == psutil.CONN_NONE and not connection.raddr)):
                args = psutil.Process(pid).cmdline()
                for index, argument in enumerate(args):
                    if argument == "--root" and index + 1 < len(args):
                        return Path(args[index + 1])
                    if argument.startswith("--root="):
                        return Path(argument[7:])
    except Exception:  # noqa: BLE001 - the self-check line then names the receipt it could not read
        return None
    return None


if __name__ == "__main__" and len(sys.argv) == 6 and sys.argv[1] == "follow":
    follow(int(sys.argv[2]), sys.argv[3] or None, sys.argv[4], float(sys.argv[5]))
