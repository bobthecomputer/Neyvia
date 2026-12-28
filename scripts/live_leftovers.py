"""Leftover detector: did a test or a night run leave junk in Paul's live Neyvia?

It only reads. It never writes under the live folder.

  python scripts/live_leftovers.py snapshot [--root R] [--out FILE]
      Remember what the live state looks like now (saved in this worktree's .neyvia/leftovers).
  python scripts/live_leftovers.py report [--since FILE|latest] [--root R]
      Compare the live state now with that snapshot and say, in plain words, what changed,
      who most likely changed it, and whether it looks like leaked test data.

Exit code: 0 nothing suspicious, 1 looks like leaked test data, 2 could not read.
Secrets are never stored: keys named like password, secret, token, api key or cookie are hidden,
and the sign-in sessions file is only counted.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

DEFAULT_ROOT = Path(r"C:\Users\user\Projects\Neyvia")
HERE = Path(__file__).resolve().parent.parent
SECRET = re.compile(r"password|secret|token|api.?key|cookie", re.I)
FIXTURE = re.compile(
    r"acceptance note|fixture|scratch|\bproof\b|which label should|lorem|example\.com|\btests?\b|"
    r"(?:localhost|127\.0\.0\.1):(?:48[4-9]\d\d|490\d\d)\b", re.I)

TESTPORT = re.compile(r"(?<!\d)(?:48[4-9]\d\d|490\d\d)(?!\d)")

# What is watched, and why.  (name, path under the root, how to read it, reason)
WATCH = [
    ("voice settings", ".neyvia/dictation.json", "json", "31 Oct: a test wrote voice settings here"),
    ("voice engine owner", ".neyvia/dictation-engine.owner.json", "json", "says which voice engine the app talks to"),
    ("needs-you / bell feed", ".neyvia/attention.sqlite3", "attention", "31 Oct: a fake question showed in Needs you"),
    ("chat runs", ".agent_control/connected_chats.sqlite3", "sessions", "list of chats and their runs; shows who started what"),
    ("plan limits", ".neyvia/plan-limits.json", "json", "usage limits shown to Paul"),
    ("live limits", ".neyvia/live-limits.json", "json", "live usage limits from the providers"),
    ("work board", ".neyvia/work-board.json", "workboard", "who claims which files"),
    ("story summaries", ".neyvia/story-summaries", "folder", "chat summaries; new files mean new summarised chats"),
    ("autopilot receipts", ".neyvia/autopilot-model", "folder", "receipts of the Autopilot model"),
    ("sign-in sessions", ".neyvia/web-auth-sessions.sqlite3", "authcount", "only counted; a jump means many new sign-ins"),
    ("self-check receipt", ".agent_control/proofs/readiness.json", "json", "result of the startup self-check"),
]


def redact(value, key=""):
    if SECRET.search(key):
        return "(hidden)"
    if isinstance(value, dict):
        return {k: redact(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [redact(v) for v in value[:50]]
    return value


def sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def open_copy(path: Path):
    """Open a read-only copy of a sqlite file (with its wal/shm) so the live files are never touched."""
    tmp = Path(tempfile.mkdtemp(prefix="leftovers-"))
    for suffix in ("", "-wal", "-shm"):
        src = Path(str(path) + suffix)
        if src.exists():
            shutil.copy2(src, tmp / (path.name + suffix))
    db = sqlite3.connect((tmp / path.name).as_uri() + "?mode=ro", uri=True)
    return db, tmp


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def summarise(kind: str, path: Path):
    if kind == "json":
        data = read_json(path)
        return redact(data) if isinstance(data, dict) else {"items": len(data)}
    if kind == "workboard":
        claims = read_json(path).get("claims", [])
        return {"claims": [{"id": c.get("id"), "agent": c.get("agent"), "chat": c.get("chat"),
                            "files": c.get("files", [])[:5], "since": c.get("since"),
                            "intent": str(c.get("intent", ""))[:80]} for c in claims]}
    if kind == "folder":
        names = sorted(p.name for p in path.iterdir())
        return {"count": len(names), "names": names[:2000]}
    db, tmp = open_copy(path)
    try:
        if kind == "authcount":
            return {"count": db.execute("SELECT count(*) FROM web_auth_sessions").fetchone()[0]}
        if kind == "sessions":
            rows = db.execute("SELECT session_key, app, state, pid, max(updated), count(*) FROM connected_session_runs "
                              "GROUP BY session_key").fetchall()
            return {"sessions": {r[0]: {"app": r[1], "lastState": r[2], "pid": r[3], "updated": r[4], "runs": r[5]}
                                 for r in rows}}
        rows = []
        for cursor, payload, read in db.execute("SELECT cursor, payload, read FROM feed ORDER BY cursor"):
            e = json.loads(payload)
            rows.append({"id": cursor, "title": e.get("title"), "body": str(e.get("body", ""))[:160], "kind": e.get("kind"),
                         "ref": e.get("ref"), "state": e.get("state"), "created": e.get("at"), "read": bool(read),
                         "actionable": bool(e.get("actionable")), "resolved": bool(e.get("resolvedAt")),
                         "origin": {k: e[k] for k in ("origin", "source", "session", "sessionId", "chatSessionId",
                                                      "requestId", "updatedBy") if k in e},
                         "href": e.get("href")})
        return {"count": len(rows), "rows": rows}
    finally:
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)


def take(root: Path) -> dict:
    items = {}
    for name, rel, kind, reason in WATCH:
        path = root / rel
        item = {"path": str(path), "reason": reason, "kind": kind, "exists": path.exists()}
        if path.exists():
            st = path.stat()
            item.update(size=st.st_size, mtime=st.st_mtime)
            try:
                if path.is_file():
                    item["sha256"] = sha(path)
                item["summary"] = summarise(kind, path)
            except Exception as exc:  # noqa: BLE001 - one unreadable file must not stop the rest
                item["error"] = f"{type(exc).__name__}: {str(exc)[:120]}"
        items[name] = item
    return {"takenAt": time.time(), "takenAtText": time.strftime("%Y-%m-%d %H:%M:%S"), "root": str(root), "items": items}


# ---- comparing -----------------------------------------------------------------------------------

def flat(value, prefix=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield from flat(v, f"{prefix}{k}.")
    elif isinstance(value, list):
        yield prefix.rstrip("."), json.dumps(value, ensure_ascii=False)
    else:
        yield prefix.rstrip("."), value


def differences(name, kind, old, new):
    """Plain-English change lines for one item as (text, suspicious, evidence)."""
    out = []
    if kind in ("json",):
        a, b = dict(flat(old or {})), dict(flat(new or {}))
        for k in sorted(set(a) | set(b)):
            if a.get(k) != b.get(k):
                text = f"{k}: {a.get(k, '(none)')!r} became {b.get(k, '(none)')!r}"
                out.append((text, bool(FIXTURE.search(f"{k} {b.get(k)}") or TESTPORT.search(str(b.get(k)))), []))
    elif kind == "attention":
        old_ids = {r["id"]: r for r in (old or {}).get("rows", [])}
        for r in new["rows"]:
            before = old_ids.get(r["id"])
            if before is None or (before["state"], before["read"], before["resolved"]) != (r["state"], r["read"], r["resolved"]):
                verb = "new" if before is None else "changed"
                text = f'{verb} row {r["id"]}: "{r["title"]}" ({r["kind"]}, {r["state"]}, made {r["created"]})'
                bad = bool(FIXTURE.search(f'{r["title"]} {r["body"]} {r["ref"]} {r["href"]}')) and before is None
                out.append((text, bad, [f"{k}={v}" for k, v in r["origin"].items()] + [f'ref={r["ref"]}']))
        new_ids = {r["id"] for r in new["rows"]}
        gone = [i for i in old_ids if i not in new_ids]
        if gone:
            out.append((f"{len(gone)} row(s) removed (ids {gone[:5]})", False, []))
    elif kind == "sessions":
        a, b = (old or {}).get("sessions", {}), new.get("sessions", {})
        for k in sorted(set(a) | set(b)):
            if k not in a:
                out.append((f"new chat {k} ({b[k]['app']}, {b[k]['runs']} run(s))", bool(FIXTURE.search(k)), [f"app={b[k]['app']}", f"pid={b[k]['pid']}"]))
            elif k not in b:
                out.append((f"chat {k} removed", False, []))
            elif a[k]["runs"] != b[k]["runs"]:
                out.append((f"chat {k} has {b[k]['runs'] - a[k]['runs']} new run(s)", False, [f"app={b[k]['app']}"]))
    elif kind == "workboard":
        a = {c["id"]: c for c in (old or {}).get("claims", [])}
        b = {c["id"]: c for c in new.get("claims", [])}
        for i in sorted(set(b) - set(a)):
            out.append((f"new claim by {b[i]['agent']} on {', '.join(b[i]['files'][:2]) or 'no files'}", False, [f"chat={b[i]['chat']}"]))
        for i in sorted(set(a) - set(b)):
            out.append((f"claim by {a[i]['agent']} released", False, []))
    elif kind == "folder":
        a, b = set((old or {}).get("names", [])), set(new.get("names", []))
        if a != b:
            out.append((f"{len(b - a)} new and {len(a - b)} removed file(s) (now {len(b)})", False, []))
    elif kind == "authcount":
        a, b = (old or {}).get("count"), new.get("count")
        if a != b:
            out.append((f"sign-in sessions went from {a} to {b}", False, []))
    return out


# ---- who -----------------------------------------------------------------------------------------

def processes():
    """Running programs that could write Neyvia state: (pid, name, started, command line)."""
    cmd = ("Get-CimInstance Win32_Process | Where-Object { $_.Name -match 'python|node|codex|claude|neyvia' } | "
           "ForEach-Object { '{0}|{1}|{2}|{3}' -f $_.ProcessId, $_.Name, $_.CreationDate, $_.CommandLine }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", cmd], capture_output=True,
                           text=True, timeout=40, creationflags=0x08000000)
    except (OSError, subprocess.SubprocessError):
        return []
    rows = []
    for line in r.stdout.splitlines():
        parts = line.split("|", 3)
        if len(parts) == 4 and parts[3].strip():
            rows.append((parts[0], parts[1], parts[2], parts[3].strip()))
    return rows


def suspects(root: Path):
    """Programs that write this root, or that look like a test run (scratch ports 484xx-490xx, proof, gate)."""
    found = []
    root_text = str(root).lower().replace("/", "\\")
    for pid, name, started, line in processes():
        low = line.lower().replace("/", "\\")
        why = []
        if "run_web_backend" in low and root_text in low:
            why.append("this is the live service for the folder; it writes these files for real")
        port = re.search(r"--port[ =](48[4-9]\d\d|490\d\d)(?!\d)", line)
        if port:
            root_arg = re.search(r"--root[ =](\S+)", line)
            why.append(f"scratch service on test port {port.group(1)}" + (f" for {root_arg.group(1)}" if root_arg else ""))
        if "python" in name.lower() and re.search(r"gate\.py|pytest|run_proofs?|proof_verifier|nx_promote|scratch\.py", low):
            why.append("a proof, gate or promote script is running")
        if why:
            found.append((pid, name, line[:150], why))
    return found[:8]


# ---- commands ------------------------------------------------------------------------------------

def leftovers_dir() -> Path:
    return HERE / ".neyvia" / "leftovers"


def cmd_snapshot(args) -> int:
    root = Path(args.root)
    if not root.is_dir():
        print(f"Cannot read {root}: the folder does not exist.")
        return 2
    snap = take(root)
    out = Path(args.out) if args.out else leftovers_dir() / (time.strftime("%Y%m%d-%H%M%S") + ".json")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(snap, indent=1, ensure_ascii=False), encoding="utf-8")
    seen = sum(1 for i in snap["items"].values() if i["exists"])
    print(f"Saved a snapshot of {seen} of {len(WATCH)} watched items.")
    for name, item in snap["items"].items():
        if item.get("error"):
            print(f"  could not read {name}: {item['error']}")
    print(f"File: {out}")
    return 0


def cmd_report(args) -> int:
    since = args.since
    if since == "latest":
        files = sorted(leftovers_dir().glob("*.json")) if leftovers_dir().is_dir() else []
        if not files:
            print("Cannot read: there is no snapshot yet. Run the snapshot command first.")
            return 2
        since = files[-1]
    try:
        old = json.loads(Path(since).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print(f"Cannot read the snapshot {since}: {exc}")
        return 2
    root = Path(args.root or old["root"])
    if not root.is_dir():
        print(f"Cannot read {root}: the folder does not exist.")
        return 2
    now = take(root)
    lines, bad = [], 0
    for name, item in now["items"].items():
        before = old["items"].get(name, {})
        if item.get("error"):
            lines.append(f"- {name}: could not be read now ({item['error']})")
            continue
        if before.get("exists") and not item["exists"]:
            lines.append(f"- {name}: was there, now removed ({item['reason']})")
            continue
        if not before.get("exists") and item["exists"]:
            lines.append(f"- {name}: did not exist before, now there ({item['reason']})")
            continue
        if not item["exists"] or before.get("sha256") == item.get("sha256") and before.get("summary") == item.get("summary"):
            continue
        changes = differences(name, item["kind"], before.get("summary"), item.get("summary"))
        if not changes:
            when = time.strftime("%H:%M:%S", time.localtime(item["mtime"]))
            lines.append(f"- {name}: file was rewritten at {when}, nothing visible changed in it")
            continue
        flagged = [c for c in changes if c[1]]
        bad += len(flagged)
        lines.append(f"- {name} ({item['reason']}):")
        for text, suspicious, evidence in changes[:12]:
            lines.append(f"    {'LOOKS LIKE TEST DATA: ' if suspicious else ''}{text}")
            if suspicious and evidence:
                lines.append("      record says: " + "; ".join(evidence))
        if len(changes) > 12:
            lines.append(f"    ... and {len(changes) - 12} more")
    print(f"{bad} things look like leaked test data." if bad else "Nothing leaked.")
    print(f"Compared {root} now with the snapshot from {old['takenAtText']}.")
    print("Changes:" if lines else "No watched item changed.")
    print("\n".join(lines))
    if lines:
        print("Who most likely did it:")
        found = suspects(root)
        for pid, name, line, why in found:
            print(f"  - {name} (pid {pid}): {'; '.join(why)}")
            print(f"    {line}")
        if not found:
            print("  - Cannot tell who: no running program looks like the writer. The records above are all the evidence there is.")
        elif bad:
            print("  Only the rows marked 'record says' name their own source. Process matches are possible writers, not proof.")
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Detect test data left in the live Neyvia state (read-only).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("snapshot", help="remember the live state now")
    s.add_argument("--root", default=str(DEFAULT_ROOT), help="state root (default: Paul's live Neyvia folder)")
    s.add_argument("--out", help="snapshot file (default: this worktree's .neyvia/leftovers/<time>.json)")
    r = sub.add_parser("report", help="say what changed since a snapshot")
    r.add_argument("--since", default="latest", help='snapshot file or "latest"')
    r.add_argument("--root", help="state root (default: the one stored in the snapshot)")
    args = ap.parse_args(argv)
    return cmd_snapshot(args) if args.cmd == "snapshot" else cmd_report(args)


if __name__ == "__main__":
    sys.exit(main())
