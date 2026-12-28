"""Measure concurrent PATH lookups and inspect the recorded Apply skip. No service calls."""
import argparse
import concurrent.futures
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import types

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from grant_agent import connected_claude_chats, neyvia_apply
from grant_agent.state_recovery import database_address


def measure(module):
    lookups = []
    barrier = threading.Barrier(8)

    def observe(frame, event, arg):
        if event == "call" and frame.f_code is module._find_cli.__code__:
            lookups.append(threading.current_thread().name)

    def lookup(_):
        barrier.wait(timeout=10)
        return str(module._cli_path())

    previous = threading.getprofile()
    threading.setprofile(observe)
    try:
        with concurrent.futures.ThreadPoolExecutor(8) as workers:
            paths = list(workers.map(lookup, range(8)))
    finally:
        threading.setprofile(previous)
    return {"readers": len(paths), "pathSearches": len(lookups), "executables": sorted(set(paths))}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    args = parser.parse_args()
    file = "src/grant_agent/connected_claude_chats.py"
    source = subprocess.check_output(["git", "show", "0e693646a:" + file], cwd=ROOT)
    original = types.ModuleType("grant_agent.baseline_claude_lookup")
    original.__package__ = "grant_agent"
    exec(compile(source, file, "exec"), original.__dict__)
    report = {"before": measure(original), "after": measure(connected_claude_chats)}
    store = args.data_root / ".agent_control" / "connected_chats.sqlite3"
    with sqlite3.connect(database_address(store.resolve()), uri=True) as db:
        row = db.execute("SELECT session_key,state,data FROM connected_session_runs WHERE run_id=?",
                         ("ui-ergonomics-10dec",)).fetchone()
    if row:
        report["checkpoint"] = {"runId": "ui-ergonomics-10dec", "sessionId": row[0],
                                "state": row[1], "providerSession": json.loads(row[2]).get("sessionId")}
        # tries=0 prevents any network send, even if a future store now contains a real provider session.
        result, = neyvia_apply.resume_chats(1, [report["checkpoint"]], "offline", tries=0, data_root=args.data_root)
        report["decision"] = {key: result.get(key) for key in ("title", "resumed", "skipped", "error")}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
