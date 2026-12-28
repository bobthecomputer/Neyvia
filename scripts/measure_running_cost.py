"""Bounded read-only probes against an existing Neyvia checkout. Print only metrics."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from itertools import islice
import fnmatch

SRC = Path(__file__).resolve().parents[1] / "src"
sys.path.insert(0, str(SRC))
from grant_agent.state_recovery import database_address  # noqa: E402


def timed(call, *args):
    started = time.perf_counter_ns()
    value = call(*args)
    return value, (time.perf_counter_ns() - started) / 1e6


def measure(live, transcript, scratch):
    from grant_agent.connected_sessions import claude_plan_history as plans
    from grant_agent import laya_ledger, usage_scan_cache, usage_report

    out = {}
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(scratch)
    stat = transcript.stat()
    size = stat.st_size
    with transcript.open("rb") as stream:
        stream.seek(max(0, size - 65536))
        stream.readline()
        prefix = stream.tell()
    plans.read_plan_history(transcript, prefix, 8)
    warm, after = timed(plans.read_plan_history, transcript, size, 8)
    plans._history.clear()
    full, before = timed(plans.read_plan_history, transcript, size, 8)
    assert full == warm
    out["plan"] = dict(before_ms=before, after_ms=after, bytes=size, prefix=prefix, items=len(full))
    signature = stat.st_mtime_ns, stat.st_dev, stat.st_ino
    db = usage_scan_cache._open(scratch)
    try:
        full, before = timed(usage_scan_cache._scan, db, str(transcript), size, signature, "claude")
    finally:
        db.close()
    db = usage_scan_cache._open(scratch)
    try:
        warm, after = timed(usage_scan_cache._scan, db, str(transcript), size, signature, "claude")
    finally:
        db.close()
    assert warm == full == usage_report._scan_claude(str(transcript), timestamps=True)
    out["usage"] = dict(before_ms=before, after_ms=after, usage_rows=len(full), bytes=size)

    folder = live / ".agent_control/tool_receipts"
    def prior_sample():
        return list(folder.glob("*.json"))[:80]
    def new_sample():
        with os.scandir(folder) as entries:
            return list(islice((folder / e.name for e in entries if fnmatch.fnmatch(e.name, "*.json")), 80))
    old, before = timed(prior_sample)
    new, after = timed(new_sample)
    assert old == new
    out["receipts"] = dict(before_ms=before, after_ms=after, matched=len(new),
                           ordered_names_sha256=hashlib.sha256("\n".join(p.name for p in new).encode()).hexdigest())

    old, before = timed(laya_ledger._ledger_rows, live, 5000)
    new, after = timed(laya_ledger._ledger_rows, live, 5000)
    assert old == new
    out["ledger"] = dict(before_ms=before, after_ms=after, rows=len(old))

    live_path = live / ".agent_control/ui_commands.sqlite3"
    source = sqlite3.connect(database_address(live_path), uri=True)
    mem = sqlite3.connect(":memory:")
    try:
        mem.execute("CREATE TABLE events(id INTEGER PRIMARY KEY, action TEXT)")
        mem.executemany("INSERT INTO events VALUES(?,?)", source.execute("SELECT id,action FROM events"))
        sql = "SELECT id FROM events WHERE action='pane.show' ORDER BY id DESC LIMIT 1"
        old, before = timed(lambda: mem.execute(sql).fetchone())
        mem.execute("CREATE INDEX events_pane_show ON events(id) WHERE action='pane.show'")
        new, after = timed(lambda: mem.execute(sql).fetchone())
        assert old == new
        out["pane"] = dict(before_ms=before, after_ms=after,
                           rows=mem.execute("SELECT count(*) FROM events").fetchone()[0],
                           query_plan=mem.execute("EXPLAIN QUERY PLAN " + sql).fetchone()[3])
    finally:
        mem.close()
        source.close()

    return out


def measure_handshake(live, scratch):
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(scratch)
    requests = [{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2024-11-05",
                 "capabilities":{},"clientInfo":{"name":"cost-probe","version":"1"}}},
                {"jsonrpc":"2.0","id":2,"method":"tools/list","params":{}}]
    def handshake(module):
        # Sparse worktrees omit manuals, plugins and primer assets. Load the transport
        # under test with its real dependencies from the supplied complete checkout.
        launch = ("import importlib.util,runpy,sys; "
                  "spec=importlib.util.spec_from_file_location('grant_agent.mcp_protocol',sys.argv.pop(1)); "
                  "protocol=importlib.util.module_from_spec(spec); sys.modules[spec.name]=protocol; "
                  "spec.loader.exec_module(protocol); module=runpy.run_path(sys.argv.pop(1),run_name='grant_agent.cost_probe'); "
                  "raise SystemExit(module['serve'](sys.argv[1],read_only=True))")
        result = subprocess.run([sys.executable, "-B", "-c", launch, str(SRC / "grant_agent/mcp_protocol.py"), str(module), str(scratch)], input="".join(json.dumps(r)+"\n" for r in requests),
                                capture_output=True, text=True, timeout=40, check=True,
                                env={**os.environ,"PYTHONPATH":str(live / "src"), "NEYVIA_PROOF_CONVERSATION_ID":"",
                                     "NEYVIA_QUESTION_ROOT":str(scratch), "NEYVIA_PROOF_ROOT":str(scratch)})
        answers = [json.loads(line) for line in result.stdout.splitlines()]
        assert len(answers) == 2 and all("result" in r for r in answers), answers
        assert answers[1]["result"]["tools"]
        return answers
    original = scratch / "original.py"
    source = subprocess.check_output(["git", "show",
        "0e693646a:src/grant_agent/neyvia_mcp_stdio.py"], cwd=SRC.parent)
    original.write_bytes(source)
    before, old_ms = timed(handshake, original)
    after, new_ms = timed(handshake, SRC / "grant_agent/neyvia_mcp_stdio.py")
    assert before == after, "Negotiation changed"
    digest = hashlib.sha256(json.dumps(after, sort_keys=True).encode()).hexdigest()
    return dict(before_ms=old_ms, after_ms=new_ms, tools=len(after[1]["result"]["tools"]),
                wire_sha256=digest)



if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("live", type=Path)
    parser.add_argument("transcript", type=Path, nargs="?")
    config = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        result = (measure(config.live.resolve(), config.transcript.resolve(), Path(tmp)) if config.transcript
                  else measure_handshake(config.live.resolve(), Path(tmp)))
        print(json.dumps(result, indent=2))
