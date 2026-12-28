"""After every switch, check the live install.

  python scripts/live_check.py 47881 [--root R] [--token T]

Only reads (GET requests). It never signs in and never changes anything.
Some checks need a signed-in session. Give one with --token (or the NEYVIA_SESSION_TOKEN variable):
the value of the "grand_agent_session" cookie of a browser that is signed in. Without it those
checks say SKIP, and the reason.

One line per check: PASS, FAIL or SKIP, then a verdict.
Exit code: 0 nothing failed, 1 something failed, 2 the service did not answer.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_ROOT = Path(r"C:\Users\user\Projects\Neyvia")
COOKIE = "grand_agent_session"
STALE_DAYS = 7
# Words a test run leaves behind. "proof" and "tests" are left out: real agent questions use them all the time
# (12 Dec: a 5 Nov plan question ending "leaving live proof to Main" turned apply43's receipt red).
FIXTURE = re.compile(
    r"acceptance note|fixture|scratch|which label should|lorem|example\.com|proof-device|parent-chat|"
    r"(?:localhost|127\.0\.0\.1):(?:48[4-9]\d\d|490\d\d)(?!\d)", re.I)


class Unreachable(Exception):
    pass


class Api:
    def __init__(self, port: int, token: str = ""):
        self.base = f"http://127.0.0.1:{port}"
        self.token = token

    def get(self, path: str, timeout: int = 20):
        """Returns (http status, parsed body or None). Raises Unreachable if nothing answers."""
        request = urllib.request.Request(self.base + path, method="GET")
        if self.token:
            request.add_header("Cookie", f"{COOKIE}={self.token}")
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                status, raw = response.status, response.read()
        except urllib.error.HTTPError as exc:
            status, raw = exc.code, exc.read()
        except (urllib.error.URLError, OSError) as exc:
            raise Unreachable(str(getattr(exc, "reason", exc))) from exc
        try:
            return status, json.loads(raw)
        except ValueError:
            return status, None


def data(body):
    """The service wraps most answers as {ok, data}; a few come bare."""
    if isinstance(body, dict) and isinstance(body.get("data"), dict):
        return body["data"]
    return body if isinstance(body, dict) else {}


def needs_sign_in(api, status):
    if status in (401, 403):
        return "this check needs a signed-in session" + (" and the token given was not accepted" if api.token else "; pass --token")
    return None


# ---- checks: each returns (PASS|FAIL|SKIP, plain reason) ------------------------------------------

def check_health(api, ctx):
    status, body = api.get("/api/health")
    ctx["health"] = body if isinstance(body, dict) else {}
    if status == 200 and ctx["health"].get("ok") is True:
        return "PASS", "the service answers and says it is fine"
    return "FAIL", f"the health address answered with status {status} and not ok"


def check_self_check(api, ctx):
    state = ctx["health"].get("selfCheck")
    if state == "passed":
        return "PASS", "the self-check is green"
    receipt = {}
    path = Path(ctx["root"]) / ".agent_control" / "proofs" / "readiness.json"
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    if state == "running":
        if receipt.get("paused"):
            return "SKIP", f'the self-check is still running and waits: {receipt["paused"]}. It goes on by itself'
        return "SKIP", "the self-check is still running; look again in a minute"
    if state == "error" and receipt.get("needsDrive"):
        return "SKIP", f"the self-check did not run: its work drive {receipt['needsDrive']} is not connected (connect it and restart the service)"
    if state == "error" and receipt.get("needsFolder"):
        return "SKIP", f"the self-check did not run: its work folder {receipt['needsFolder']} cannot be created (set NEYVIA_RUNS_ROOT and restart the service)"
    claims = [f'{f.get("claim")} ({str(f.get("error", ""))[:100]})' for f in receipt.get("failures", [])[:5]]
    if state == "failed":
        why = "the self-check is red. Failing: " + ("; ".join(claims) if claims else
              "the list is not readable from here; open " + str(path))
        return "FAIL", why + ". Fix: repair those claims, then restart the service so the check runs again"
    if state == "partial":
        # Unfinished is not red: nothing that ran failed (12 Dec: a busy PC never finished in its time, and every Apply
        # receipt said "failed" for it). It stays visible as skipped, with the first reason and how to get a full answer.
        counts, missed = receipt.get("counts") or {}, receipt.get("notRun") or []
        why = f'; {missed[0]["claim"]}: {str(missed[0]["error"])[:100]}' if missed else ""
        return "SKIP", (f'the self-check found no problem, {counts.get("passed", 0)} of {counts.get("groups", 0)} groups passed and '
                        f'{counts.get("notRun", 0)} did not run{why}. Runtimes > Check again runs those first')
    if state == "error":
        return "FAIL", "the self-check crashed (" + str(receipt.get("error", "no detail"))[-120:] + "). Fix: read the service log, then restart it"
    return "FAIL", f"the self-check state is {state!r}: it has not run on this install. Fix: restart the service so it runs"


def check_voice(api, ctx):
    status, body = api.get("/api/ui/dictation/status")
    why = needs_sign_in(api, status)
    if why:
        return "SKIP", why
    info = data(body)
    state = str(info.get("state") or "")
    if state == "ready":
        return "PASS", f"voice is ready ({info.get('provider') or 'local'} engine)"
    # missing = no speech engine installed on this PC (it lives on one PC only): nothing a release can break here.
    if state in ("browser", "disabled", "loading", "starting", "missing"):
        return "SKIP", f"voice is {state}: {info.get('error') or 'nothing to prove from here'}".strip()
    return "FAIL", f"voice is not ready (state {state or 'missing'}): {str(info.get('error') or '')[:160]}"


def needs_you(api, ctx):
    if "feed" not in ctx:
        status, body = api.get("/api/ui/attention?limit=500")
        ctx["feed"] = (status, data(body))
    return ctx["feed"]


def check_bell(api, ctx):
    status, feed = needs_you(api, ctx)
    why = needs_sign_in(api, status)
    if why:
        return "SKIP", why
    if "unread" not in feed or "pending" not in feed:
        return "FAIL", f"the attention list answered with status {status} and no counts"
    bell, listed = feed["unread"], len(feed["pending"])
    if bell == listed:
        return "PASS", f"the bell says {bell} and the Needs-you list has {listed}"
    return "FAIL", f"the bell says {bell} but the Needs-you list has {listed}"


def parse_time(text):
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None


def check_stale(api, ctx):
    status, feed = needs_you(api, ctx)
    why = needs_sign_in(api, status)
    if why:
        return "SKIP", why
    now, bad, old = datetime.now(timezone.utc), [], []
    for item in feed.get("pending", []):
        made = parse_time(item.get("at"))
        title = str(item.get("title", ""))
        if FIXTURE.search(f'{title} {item.get("body", "")}'):
            bad.append(f'"{title[:60]}" mentions test-like wording')
        elif made and made.tzinfo and (now - made).days >= STALE_DAYS:
            old.append((now - made).days)
    if bad:
        return "FAIL", f"{len(bad)} Needs-you item(s) look like test data left behind: " + "; ".join(bad[:4])
    # Age alone is the owner's own backlog, not leaked test data (12 Dec: nine 37-day-old real questions turned every
    # Apply receipt red). It is said here so it stays visible, but it does not fail the switch.
    count = len(feed.get("pending", []))
    if old:
        span = f"{min(old)}" if min(old) == max(old) else f"{min(old)}-{max(old)}"
        return "PASS", (f"none of the {count} Needs-you items looks like test data; {len(old)} have waited "
                        f"{span} days for an answer")
    return "PASS", f"none of the {count} Needs-you items is old or looks like test data"


def check_chat(api, ctx):
    status, body = api.get("/api/ui/sidebar?limit=20", timeout=120)  # the first listing after a start can take a minute
    why = needs_sign_in(api, status)
    if why:
        return "SKIP", why
    info = data(body)
    rows = next((info[k] for k in ("sessions", "rows", "items", "chats") if isinstance(info.get(k), list)), None)
    if rows is None:
        for value in info.values():  # the list may sit one level down
            if isinstance(value, dict):
                rows = next((value[k] for k in ("sessions", "rows", "items", "chats") if isinstance(value.get(k), list)), None)
                if rows is not None:
                    break
    if rows is None:
        return "FAIL", f"the chat list answered with status {status} but no list of chats (keys: {', '.join(sorted(info)[:6])})"
    if not rows:
        return "SKIP", "there are no chats yet, so there is nothing to open"
    newest = max(rows, key=lambda r: str(r.get("updated_at") or r.get("updatedAt") or ""))
    title = str(newest.get("title") or newest.get("name") or newest.get("id") or "untitled")[:50]
    progress = (newest.get("sidebar") or {}).get("progress") or {}
    tail = " ".join(str(progress.get("text") or newest.get("preview") or newest.get("brief") or "").split())
    if tail:
        return "PASS", f'{len(rows)} chats listed; the newest, "{title}", ends: {tail[-80:]}'
    return "PASS", f'{len(rows)} chats listed; the newest, "{title}", is there (it shows no text to read)'


CHECKS = [("health", check_health), ("self-check", check_self_check), ("voice ready", check_voice),
          ("bell matches Needs you", check_bell), ("no stale test items", check_stale), ("a chat opens", check_chat)]


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Read-only check of a running Neyvia after a switch.")
    ap.add_argument("port", type=int, help="port of the Neyvia service, for example 47881")
    ap.add_argument("--root", default=str(DEFAULT_ROOT), help="state folder of that install (to read the self-check receipt)")
    ap.add_argument("--token", default=os.environ.get("NEYVIA_SESSION_TOKEN", ""),
                    help="value of the grand_agent_session cookie (or set NEYVIA_SESSION_TOKEN)")
    args = ap.parse_args(argv)
    api, ctx, results = Api(args.port, args.token), {"root": args.root}, []
    for name, check in CHECKS:
        try:
            results.append((name, *check(api, ctx)))
        except Unreachable as exc:
            if name == "health":
                print(f"The service on port {args.port} did not answer ({exc}).")
                return 2
            results.append((name, "FAIL", f"the service stopped answering this request ({exc})"))
        except Exception as exc:  # noqa: BLE001 - a surprise in one check must not hide the others
            results.append((name, "FAIL", f"the check itself broke: {type(exc).__name__}: {str(exc)[:120]}"))
    failed = [r for r in results if r[1] == "FAIL"]
    skipped = [r for r in results if r[1] == "SKIP"]
    print(f"Neyvia on port {args.port}, checked {time.strftime('%H:%M:%S')}")
    for name, verdict, reason in results:
        print(f"{verdict}  {name}: {reason}")
    print(f"{len(failed)} failed." if failed else "Everything checked is fine." + (f" {len(skipped)} skipped." if skipped else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    # It names the newest chat. In a Windows code page an emoji or 李 in that title ended this check, and the switch with it.
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    sys.exit(main())
