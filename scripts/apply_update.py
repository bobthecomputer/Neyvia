"""Put changes into the running Neyvia.

    python scripts/apply_update.py                           everything in the checkout, as the Settings button does
    python scripts/apply_update.py --branch my-branch        only that branch, over what runs now
    python scripts/apply_update.py --commits abc123..def456  only those commits
    python scripts/apply_update.py --files src/a.py web/b.jsx  only those files, as they are in this folder

Add --dry-run to the last three to read the plan first. Nothing is changed by it.

    python scripts/apply_update.py rollback                  back to the version before the last update, also when
                                                             that update left Neyvia not answering
"""
from __future__ import annotations

import argparse
import http.client
import json
import os
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from grant_agent import neyvia_apply as update


def status(service):
    return service.call("neyvia_update_apply_status_command")


def follow(service, previous_started_at=0):
    started = time.monotonic()
    disconnected_at = None
    while True:
        try:
            value = status(service)
            disconnected_at = None
        except (OSError, RuntimeError) as exc:
            if isinstance(exc, RuntimeError) and not any(code in str(exc) for code in ("HTTP 401:", "HTTP 502:", "HTTP 503:", "HTTP 504:")):
                raise
            # A service swap ends this connection and its sign-in cookie. Keep
            # following the detached job instead of failing during its restart.
            disconnected_at = disconnected_at or time.monotonic()
            if time.monotonic() - disconnected_at > 900:
                raise RuntimeError("Neyvia has not reconnected. Check the update worker log. To go back to the version before: python scripts/apply_update.py rollback") from exc
            print("Reconnecting to Neyvia", flush=True)
            service = update.Service(int(service.origin.rsplit(":", 1)[1]))
            time.sleep(1)
            continue
        job = value.get("job") or {}
        if job.get("startedAt", 0) <= previous_started_at:
            if time.monotonic() - started > 60:
                raise RuntimeError("The update worker did not start. Check Settings, Updates and help before trying again.")
            time.sleep(1)
            continue
        print(job.get("message") or (value.get("pending") or {}).get("error") or "Checking update", flush=True)
        if job.get("stage") not in update.ACTIVE:
            if job.get("stage") != "done" and job.get("error"):
                # The reason lives in the job; "The update stopped" alone sent people to read job.json (8 Dec).
                print("Why: " + str(job["error"]).strip(), flush=True)
            if (job.get("resume") or {}).get("state") == "failed":
                return 1
            return (2 if job.get("result") == "restart_needed" else 0) if job.get("stage") == "done" else 1
        time.sleep(1)


def ship(args):
    """Lay one change over the running release. This folder's own code does it, so neither the checkout beside the
    releases nor the running service has to know how."""
    import psutil
    from grant_agent import apply_change
    tree = (args.folder or ROOT).resolve()
    home = apply_change.home_of(tree, args.port)
    os.environ["NX_MAIN_TREE"] = str(home)
    change = apply_change.freeze(tree, branch=args.branch, commits=args.commits, files=args.files, since=args.since, home=home)
    change["checkMinutes"] = args.check_minutes
    if args.dry_run:
        plan = apply_change.plan(home, change, update.live(home, args.port))
        print("\n".join(apply_change.words(plan)))
        return 1 if plan["blocked"] else 0
    path = update.state_dir(home, args.port) / "apply.json"
    pid = update.start_detached(home, "apply", args.port, resume_chats=args.resume_chats, change=change)
    print(f"Shipping {change['title']} to the app on port {args.port}. It keeps going if you close this window.", flush=True)
    said, planned = None, False
    while True:
        job = update.read_json(path)
        mine = (job.get("ship") or {}).get("id") == change["id"]
        if not mine:
            if not psutil.pid_exists(pid):
                log = path.with_name("apply-apply.log")
                print("The update did not start. Its log: " + str(log), flush=True)
                return 1
            message = "Waiting for another update to finish: " + str(job.get("message")) if job.get("stage") in update.ACTIVE else None
        else:
            if job.get("plan") and not planned:
                print("\n".join(job["plan"]), flush=True)
                planned = True
            message = job.get("message")
        if message and message != said:
            said = message
            print(f"{time.strftime('%H:%M:%S')} {message}", flush=True)
        if mine and job.get("stage") not in update.ACTIVE:
            if job.get("error"):
                print("Why: " + str(job["error"]).strip(), flush=True)
            if job.get("stage") != "done" or (job.get("resume") or {}).get("state") == "failed":
                return 1
            return 2 if job.get("result") == "restart_needed" else 0
        if mine and not psutil.pid_exists(int(job.get("pid") or 0)):
            print("The update worker stopped before it finished. Its log: " + str(path.with_name("apply-apply.log")), flush=True)
            return 1
        time.sleep(1)


def without_service(port, action):
    """No Neyvia answers. Going back needs none: it is then most wanted, after an update that does not start."""
    said = ""
    if action == "rollback":
        done, said = update.roll_back_offline(port or update.PORT, ROOT)
        if done:
            print(said, flush=True)
            return 0
    print("\n".join(filter(None, (update.not_running(port, "--port"), said))), file=sys.stderr)
    return 1


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", choices=["apply", "rollback", "status", "worker"], default="apply")
    parser.add_argument("worker_action", nargs="?", choices=["apply", "rollback"])
    parser.add_argument("--port", type=int, help="the port the running Neyvia is on (found by itself when left out)")
    parser.add_argument("--log", type=Path)
    parser.add_argument("--resume-chats", action="store_true")
    parser.add_argument("--wait-only", action="store_true")
    parser.add_argument("--candidate")
    parser.add_argument("--branch", default="", help="ship only this branch")
    parser.add_argument("--commits", default="", help="ship only these commits: from..to, or one commit")
    parser.add_argument("--files", nargs="+", help="ship only these files or folders, as they are on disk")
    parser.add_argument("--since", default="", help="where the branch or the files started, when it is not where git says")
    parser.add_argument("--folder", type=Path, help="the checkout the change is in (this one)")
    parser.add_argument("--dry-run", action="store_true", help="say what would happen and change nothing")
    parser.add_argument("--check-minutes", type=float, default=10, help="how long the contracts of the changed files may run")
    parser.add_argument("--source", type=Path, default=ROOT, help=argparse.SUPPRESS)
    parser.add_argument("--change", type=Path, help=argparse.SUPPRESS)
    args = parser.parse_args()
    shipping = bool(args.branch or args.commits or args.files)
    if args.dry_run and not shipping:
        parser.error("--dry-run needs --branch, --commits or --files")
    if shipping and (args.action != "apply" or args.wait_only or args.candidate):
        parser.error("--branch, --commits and --files only go with apply")
    if args.resume_chats and args.wait_only:
        parser.error("--wait-only cannot be combined with --resume-chats")
    if args.action == "worker" or shipping:
        args.port = args.port or (None if args.action == "worker" else update.running_port()) or update.PORT
    if args.action == "worker":
        if not args.worker_action:
            parser.error("worker needs apply or rollback")
        if args.log:
            args.log.parent.mkdir(parents=True, exist_ok=True)
            sys.stdout = sys.stderr = args.log.open("a", encoding="utf-8", buffering=1)
        change = update.read_json(args.change) if args.change else None
        if args.source != ROOT:
            os.environ["NX_MAIN_TREE"] = str(args.source)
        with update.one_at_a_time(args.source, args.port):
            return update.run(args.source, args.worker_action, args.port, resume_now=args.resume_chats,
                              wait_only=args.wait_only, candidate=args.candidate, **({"change": change} if change else {}))
    if shipping:
        from grant_agent.apply_change import Refused
        try:
            return ship(args)
        except Refused as exc:
            print(exc, flush=True)
            return 1
    port = args.port or update.running_port()
    if port is None:
        return without_service(None, args.action)
    service = update.Service(port)
    try:
        now = status(service)
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 1
    except (OSError, ValueError, http.client.HTTPException):
        if update.answers_as_neyvia(port):
            raise
        return without_service(port, args.action)
    if args.action == "status":
        print(json.dumps(now, indent=2))
        return 0
    previous = (now.get("job") or {}).get("startedAt", 0)
    payload = {}
    if args.resume_chats:
        payload["resumeNow"] = True
    if args.wait_only:
        payload["waitOnly"] = True
    if args.candidate:
        # The backend chooses its own last prepared candidate, never a CLI path.
        job = status(service).get("job") or {}
        if job.get("readyStamp") != args.candidate:
            parser.error("--candidate must name the last prepared update")
        payload["retryRestart"] = True
    reply = service.call("neyvia_update_rollback_command" if args.action == "rollback" else "neyvia_update_apply_command", payload)
    return follow(service, previous - 1 if reply.get("restartingNow") else previous)


if __name__ == "__main__":
    raise SystemExit(main())
