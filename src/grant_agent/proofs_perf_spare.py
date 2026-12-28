"""Spare adoption contracts using real retained interpreters, never a model turn."""
from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import sys
import tempfile
import time

ADOPTION = "perf-spare.adoption"
BOUNDS = "perf-spare.bounds"
IDLE = "perf-spare.idle"


def _wait(predicate, timeout=90):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        value = predicate()
        if value:
            return value
        time.sleep(.05)
    raise AssertionError("Spare contract timed out")


def _job(worker, cwd, bindings):
    env = {"NEYVIA_STREAM_EVENTS": "1", **bindings}
    worker.process.stdin.write(json.dumps({"args": ["--version"], "cwd": str(cwd), "env": env}) + "\n")
    worker.process.stdin.flush()
    rows, fragment, deadline = [], "", time.monotonic() + 30
    while time.monotonic() < deadline:
        try:
            source, line = worker.messages.get(timeout=.1)
        except queue.Empty:
            assert worker.process.poll() is None, "Worker exited"
            continue
        assert line is not None, "Worker closed its output"
        if source != "stdout":
            continue
        row = json.loads(line)
        if row.get("type") == "done":
            assert row["code"] == 0, rows
            return rows
        if row.get("type") == "stdout":
            fragment += row["text"]
            while "\n" in fragment:
                complete, fragment = fragment.split("\n", 1)
                if complete.startswith("FLUXIO_EVENT:"):
                    rows.append(json.loads(complete[len("FLUXIO_EVENT:"):]))
    raise AssertionError("Worker did not finish its version job")


def _adoption(root):
    from . import warm_sessions as pool
    assert not pool._workers and not pool._spare_settings, "Contract requires an isolated process"
    saved = {key: os.environ.get(key) for key in ("NEYVIA_WARM_PROJECTS", "NEYVIA_UI_STATE_ROOT")}
    os.environ.update(NEYVIA_WARM_PROJECTS="2", NEYVIA_UI_STATE_ROOT=str(root))
    env = {key: value for key, value in os.environ.items() if key not in pool.CONTEXT_KEYS}
    env["NEYVIA_UI_STATE_ROOT"] = str(root)
    project = root / "new-chat"
    project.mkdir()
    low_memory = pool._low_memory
    try:
        if low_memory(pool.SPARE_ROOM_GB):
            return {"skipped": "Actual memory pressure refuses optional spare creation"}
        pool._low_memory = lambda room_gb=0.0: False  # other programs' memory must not decide halfway through
        assert pool.start_spare(root, env)
        spare = _wait(lambda: next((w for w in pool._workers if w.spare and w.ready.is_set()), None))
        assert spare.preparation["startupContextKeys"] == ["NEYVIA_UI_STATE_ROOT"]
        pid = spare.process.pid
        adopted = pool._claim(project, env, reserve=True)
        assert adopted is spare and adopted.process.pid == pid and adopted.adopted and not adopted.spare
        assert adopted.cwd == str(project.resolve())
        first = _job(adopted, project, {"NEYVIA_TASK_TEXT": "first turn only", "NEYVIA_MEMORY_SCOPE": "first"})
        second = _job(adopted, project, {})
        a, b = first[0]["data"], second[0]["data"]
        assert a["cwd"] == b["cwd"] == str(project.resolve())
        assert a["pid"] == b["pid"] == pid
        assert set(a["boundContextKeys"]) == {"NEYVIA_TASK_TEXT", "NEYVIA_MEMORY_SCOPE"}
        assert not b["boundContextKeys"], "Prior turn's bindings survived replacement"
        pool._schedule_spare()
        replacement = _wait(lambda: next((w for w in pool._workers if w.spare and w.ready.is_set()), None))
        assert replacement.process.pid != pid and len(pool._workers) == 2
        assert not pool._schedule_spare(), "A second spare exceeded the bound"
        next_project = root / "next-chat"
        next_project.mkdir()
        second_adoption = pool._claim(next_project, env, reserve=True)
        assert second_adoption is replacement and len(pool._workers) == 2
        adopted.busy = False
        adopted.used = time.monotonic() - 10
        pool._schedule_spare()
        third = _wait(lambda: next((w for w in pool._workers if w.spare and w.ready.is_set()), None))
        assert adopted.process.poll() is not None and second_adoption.process.poll() is None
        assert len(pool._workers) == 2 and third.process.pid != replacement.process.pid
        return {"adoptedPid": pid, "replacementPid": replacement.process.pid,
                "firstTurnPid": a["pid"], "secondTurnPid": b["pid"],
                "firstTurnContextKeys": a["boundContextKeys"], "secondTurnContextKeys": b["boundContextKeys"],
                "sameProcessTwoTurns": True, "cwdRebound": True, "priorBindingsRemoved": True,
                "preparation": spare.preparation, "maxWorkersObserved": len(pool._workers),
                "idleRetiredForNextSpare": True, "busyAdoptionPreserved": True}
    finally:
        pool._low_memory = low_memory
        owned = list(pool._workers)
        pool.close()
        assert all(w.process.poll() is not None for w in owned)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _bounds(root):
    from . import warm_sessions as pool
    prior = os.environ.get("NEYVIA_WARM_PROJECTS")
    try:
        os.environ["NEYVIA_WARM_PROJECTS"] = "0"
        assert not pool.start_spare(root, {})
        assert pool._claim(root, {}, reserve=True) is None
        assert not pool._workers
        return {"disabledStartsNoWorker": True, "warmProjects": pool.limits()[0], "workerCount": len(pool._workers)}
    finally:
        pool.close()
        if prior is None:
            os.environ.pop("NEYVIA_WARM_PROJECTS", None)
        else:
            os.environ["NEYVIA_WARM_PROJECTS"] = prior


def _reader_holds():
    """Bytes the Codex reader still holds after a 16 MB answer was delivered, while it waits for the next one."""
    import gc
    import struct
    import threading
    import tracemalloc
    from types import SimpleNamespace
    from .connected_sessions import codex_host, codex_rpc
    body = json.dumps({"id": 1, "result": {"data": ["x" * 4000] * 4000}}).encode()
    waiting = threading.Event()
    parts = [bytes([0x81, 127]), struct.pack(">Q", len(body)), body]

    def read(_size):
        if parts:
            return parts.pop(0)
        waiting.set()
        done.wait(60)
        return b""
    done, proxy = threading.Event(), object.__new__(codex_host.ProxyProcess)
    proxy.process = SimpleNamespace(stdout=SimpleNamespace(read=read), stdin=None)
    proxy.stdout = proxy._messages()
    connection, pending = object.__new__(codex_rpc.AppServerConnection), SimpleNamespace(
        method="thread/turns/list", event=threading.Event(), error=None, result=None)
    connection._trace, connection._lock, connection._pending, connection._agent = None, threading.RLock(), {"1": pending}, "Codex"
    connection._generation = connection._answered_generation = 1
    connection._process = None
    size = len(body)
    del body
    tracemalloc.start()
    try:
        before = tracemalloc.get_traced_memory()[0]
        threading.Thread(target=connection._read_stdout, args=(1, proxy), daemon=True).start()
        assert pending.event.wait(60) and waiting.wait(60)
        assert len(pending.result["data"]) == 4000, "the answer arrived whole"
        pending.result = None
        connection._pending.clear()
        gc.collect()
        held = tracemalloc.get_traced_memory()[0] - before
    finally:
        tracemalloc.stop()
        done.set()
    assert held < size / 20, f"the reader still holds {held} bytes of a delivered answer"
    return {"answerBytes": size, "heldWhileWaiting": held}


def _store_changes(root):
    """The change signal the loops wait on, and the pool of open connections it runs beside."""
    import sqlite3
    import threading
    from contextlib import closing
    from .database_changes import DatabaseChanges
    from .ui_command_bus import UICommandBus
    (root / "idle-bus").mkdir()
    bus = UICommandBus(root / "idle-bus")
    with bus.connect() as db:                     # taken before the pool exists and given back to it afterwards
        bus.keep_open()
        db.execute("SELECT 1")
    errors = []

    def use():
        try:
            for number in range(20):
                bus.put("k", number)
                bus.emit("proof.step", {"n": number})
        except Exception as error:  # noqa: BLE001 - reported below
            errors.append(repr(error))
    threads = [threading.Thread(target=use) for _ in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(60)
    watch = DatabaseChanges(bus.path)
    try:
        last = int(bus.since(0)[-1]["id"])
        assert not errors and last == 120, errors
        first = watch.version()
        assert first is not None and watch.version() == first and bus.since(last) == bus.since(last) == []
        with closing(sqlite3.connect(bus.path)) as outside:
            outside.execute("INSERT INTO events(ts,action,payload) VALUES('t','outside','{}')")
            outside.commit()
        assert watch.version() != first and [row["action"] for row in bus.since(last)] == ["outside"], "a commit elsewhere is seen at once"
    finally:
        watch.close()
        bus.close_kept()
    return {"threads": len(threads), "events": last}


def _window_reads(root):
    """A screen that only reads leaves no receipt; an agent's same call and a screen's change do."""
    from .tool_receipts import needs_none, window_reads
    with window_reads(True):
        assert needs_none(True, "read") and not needs_none(False, "read") and not needs_none(True, "workspace_write")
    with window_reads(False):
        assert not needs_none(True, "read")
    assert not needs_none(True, "read")
    return True


def _list_pages():
    """The later pages of a chat list come from the reading its first page made; the last one lets it go."""
    import threading
    from types import SimpleNamespace
    from .connected_sessions.broker import ConnectedBroker as Broker
    made = []

    def rows(**_asked):
        made.append(1)
        return (list(range(1200)),)

    def page(listed, *, limit, offset, **_asked):
        chosen = listed[offset:] if limit is None else listed[offset:offset + limit]
        return {"sessions": chosen, "nextOffset": offset + len(chosen) if offset + len(chosen) < len(listed) else None}
    broker = SimpleNamespace(_listing=None, _listing_rows=rows, _listing_page=page, _lock=threading.RLock())
    offset, got = 0, []
    while offset is not None:
        answer = Broker.list_sessions(broker, include_archived=True, limit=500, offset=offset)
        got += answer["sessions"]
        offset = answer["nextOffset"]
    assert got == list(range(1200)) and len(made) == 1 and broker._listing is None, (len(got), len(made))
    assert len(Broker.list_sessions(broker, include_archived=True, limit=None)["sessions"]) == 1200 and len(made) == 2
    return {"pages": 3, "readings": 1}


def _restarted_rows(root):
    """After a restart a quiet chat's row comes from the kept copy; a written one, and one that waits, are read."""
    from types import SimpleNamespace
    from .connected_story_store import navigation_preview
    from .neyvia_sidebar_projection import project
    state = root / "idle-rows"
    (state / ".agent_control").mkdir(parents=True)
    quiet, reads = (time.time_ns() - 3600 * 10**9, 500, 0, 0, 0), []
    running = []                                  # kept alive: what is read is remembered per service object

    def service(marker, text="Done: the page is ready."):
        """A newly started service reading the same chat."""
        def read(identity, **_asked):
            reads.append(identity)
            items = [{"id": f"s{seq}", "seq": seq, "kind": kind, "at": "2026-12-15T10:00:00Z", "data": data} for seq, (kind, data) in enumerate((
                ("user", {"text": "Make the page"}), ("tool", {"name": "Bash", "status": "ok", "input": {"command": "ls"}, "output": "x" * 5000}),
                ("assistant", {"text": text})), 1)]
            return {"session": {"id": identity, "app": "claude-code"}, "items": items, "has_earlier": False}
        running.append(SimpleNamespace(root=state, read=read, _host_check=lambda _identity: None, latest_run=lambda _identity: {"state": "seen"},
                               _adapter=lambda _app: SimpleNamespace(change_marker=lambda _identity: marker)))
        return running[-1]

    def row(broker, name="one"):
        identity = "external:claude-code:pc:" + name
        page = navigation_preview(broker, state, identity)
        assert not page.get("readError") and not page.get("readPending"), page
        shown = project({"id": identity, "app": "claude-code"}, page)
        shown.pop("observedAt")
        return {**shown, "taskHistory": page["taskHistory"]}
    first = row(service(quiet))
    assert len(reads) == 1 and first["preview"]["text"] == "Done: the page is ready.", first
    assert row(service(quiet)) == first and len(reads) == 1, "a restart shows the same row without reading the chat"
    moved = row(service((quiet[0] + 1, 600, 0, 0, 0), "One more thing."))
    assert len(reads) == 2 and moved["preview"]["text"] == "One more thing.", "a chat written since is read"
    short = quiet[:2]  # a Codex chat's mark: its one file's date and size
    assert row(service(short), "codex") == row(service(short), "codex") and len(reads) == 3, "a Codex chat's row is kept as well"
    now = (time.time_ns(), 500, 0, 0, 0)
    row(service(now), "busy")
    row(service(now), "busy")
    assert len(reads) == 5, "a chat still being written is not kept"
    (state / ".agent_control" / "chat_rows.sqlite3").write_bytes(b"damaged" * 100)
    assert row(service(quiet)) == first and len(reads) == 6, "a damaged store costs one read"
    return {"reads": len(reads)}


def _restarted_transcripts(root):
    """After a restart the chat list opens no transcript that has not changed, and shows the same as before."""
    from .connected_sessions import claude, claude_transcript
    state, config = root / "idle-facts", root / "idle-claude"
    (state / ".agent_control").mkdir(parents=True)
    folder = config / "projects" / "one"
    folder.mkdir(parents=True)

    def write(name, *texts):
        path = folder / (name + ".jsonl")
        path.write_text("".join(json.dumps({"type": kind, "timestamp": f"2026-12-15T10:0{at}:00Z", "cwd": "C:/work", "message": {
            "role": kind, "model": "m1", "content": text, "usage": {"input_tokens": 7}}}) + "\n" for at, (kind, text) in enumerate(texts)), encoding="utf-8")
        os.utime(path, (time.time() - 3600,) * 2)
        return path
    names = ["00000000-0000-4000-8000-00000000000" + str(number) for number in range(3)]
    paths = [write(name, ("user", "Ask " + name[-1]), ("assistant", "Done")) for name in names]
    opened, inner = [], claude_transcript.read_bytes

    def counted(path, start, end):
        opened.append(Path(path).stem[-1])
        return inner(path, start, end)

    def listed():
        """What a newly started service lists."""
        adapter = claude.ClaudeAdapter(state_root=state, config_dir=config)
        adapter._agents_entries = lambda force=False: None
        opened.clear()
        return {row.id[-1]: row.public() for row in adapter.list_sessions()}
    claude_transcript.read_bytes = counted
    try:
        first = listed()
        assert len(first) == 3 and opened, first
        assert listed() == first and not opened, f"a restart opens no unchanged transcript: {opened}"
        write(names[1], ("user", "Ask 1"), ("assistant", "Done"), ("user", "More"), ("assistant", "Done again"))
        paths[2].unlink()
        after = listed()
        assert set(opened) == {"1"} and set(after) == {"0", "1"} and after["1"]["updated_at"] > first["1"]["updated_at"], (opened, after)
        assert listed() == after and not opened, "what was read for a changed chat is kept in turn"
    finally:
        claude_transcript.read_bytes = inner
    return {"transcripts": 3}


def _lock_questions():
    """Who holds the locks of open Codex chats is asked in one query for all that were ours, and again for each when
    somebody else holds one of them."""
    from .connected_sessions import codex_writer as writer
    from . import process_tree
    asked, foreign = [], set()
    folder = Path("C:/locks" if os.name == "nt" else "/locks")
    paths = [folder / f"chat-{number}.lock" for number in range(5)]
    saved = writer.lock_holders, process_tree.parent_map, writer.active_writer, dict(writer._HOLDERS)

    def holders(*files):
        asked.append(len(files))
        return [2 if path in foreign else 1 for path in files]

    def answers():
        for entry in writer._HOLDERS.values():
            entry[0] -= writer.OURS_TTL_SECONDS
        asked.clear()
        for path in paths:
            writer._held_by(1, path)
        _wait(lambda: not any(entry[2] for entry in writer._HOLDERS.values()))
        return [writer._held_by(1, path) for path in paths]
    writer.lock_holders, process_tree.parent_map = holders, lambda: {}
    writer._HOLDERS.clear()
    try:
        assert all(writer._held_by(1, path) for path in paths) and asked == [1] * 5
        assert all(answers()) and asked == [5], f"one query for five locks: {asked}"
        foreign.add(paths[3])
        assert answers() == [True, True, True, False, True], "another program's lock is never called ours"
        writer.active_writer = lambda _identity, _path: False
        assert writer.foreign_writer({"id": "chat-0"}, owner="app", own_pid=1) is None
        assert not any("chat-0" in key[1] for key in writer._HOLDERS), "a lock that was let go is asked about anew"
    finally:
        writer.lock_holders, process_tree.parent_map, writer.active_writer = saved[:3]
        writer._HOLDERS.clear()
        writer._HOLDERS.update(saved[3])
    return {"queries": 1, "locks": 5}


def _process_tree():
    """The light process list gives each process the parent the library gives it, at a tenth of the cost or less."""
    import psutil
    from . import process_tree
    first = process_tree.light_pairs()
    if first is None:
        return "not offered by this Windows"
    started = time.process_time()
    slow = psutil._psplatform.cext.ppid_map()
    taken = time.process_time() - started
    started = time.process_time()
    for _ in range(10):
        again = process_tree.light_pairs()
    light = (time.process_time() - started) / 10
    both = set(first) & set(again)
    assert len(both) > 10 and all(slow.get(pid, first[pid]) == first[pid] for pid in both if first[pid] == again[pid])
    assert os.getpid() in again and again[os.getpid()] == os.getppid()
    assert light <= max(0.02, taken / 10), f"{light:.4f} s against {taken:.4f} s"
    return {"processes": len(again), "lightMs": round(light * 1000, 1), "libraryMs": round(taken * 1000, 1)}


def _idle(root):
    return {"processes": _process_tree(), "locks": _lock_questions(), "transcripts": _restarted_transcripts(root), "rows": _restarted_rows(root), "reader": _reader_holds(), "changes": _store_changes(root), "windowReads": _window_reads(root), "list": _list_pages()}


def self_check(scratch=None):
    from .contract_gate import wants
    parent = Path(scratch or tempfile.gettempdir()).resolve()
    root = Path(tempfile.mkdtemp(prefix="perf-spare-", dir=parent)).resolve()
    assert root != parent and root.is_relative_to(parent)
    checks = {ADOPTION: lambda: _adoption(root), BOUNDS: lambda: _bounds(root), IDLE: lambda: _idle(root)}
    cases = []
    for identity, check in checks.items():
        if wants(identity):
            observed = check()
            cases.append({"id": identity, "contracts": [identity], "ok": "skipped" not in observed,
                          "observed": observed})
    return {"ok": bool(cases) and all(row["ok"] for row in cases), "cases": cases,
            "contracts": [row["id"] for row in cases],
            "boundary": "real subprocess pool and CLI version jobs; no chat/model/latency claim"}


if __name__ == "__main__":
    result = self_check(sys.argv[1] if len(sys.argv) > 1 else None)
    print(json.dumps(result, indent=2))
    raise SystemExit(0 if result["ok"] else 1)
