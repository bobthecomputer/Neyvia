"""Self-check for change history, scoped undo, morning/evening summaries and agent plans (ideas 58, 59, 60).

Each case drives the real code (change_history, day_summary, agents_overview.plan_view) on a scratch folder. Agent
edits are made through the real item producers the connected adapters use (claude_items.tool_data for a Claude Code
Edit, codex_items.diff_from_changes for a Codex fileChange), so the undo reads the same records a real chat stores.
The broker is a stand-in that serves those items, a project folder and a run store; no model is called, nothing
leaves the scratch folder."""
from __future__ import annotations

import difflib
import json
import os
import sqlite3
import tempfile
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

CONTRACTS = ("track.undo-scoped", "track.undo-conflict", "track.undo-recoverable", "track.today-limits",
             "track.day-summary", "track.agent-plan", "track.replay-pictures", "track.undo-write-races",
             "track.undo-exact-files", "track.redo-bound", "track.today-cost", "track.undo-recovery")


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


def _iso(at):
    return datetime.fromtimestamp(at).astimezone().isoformat(timespec="seconds")


class _Broker:
    def __init__(self, root, project):
        self.root, self.project, self.items, self.sessions = root, project, {}, []
        self.db = root / "runs.sqlite"
        with sqlite3.connect(self.db) as db:
            db.execute("CREATE TABLE IF NOT EXISTS connected_session_runs (runId TEXT, started REAL, data TEXT)")
        self.store = self

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.db)
        try:
            yield db
        finally:
            db.close()

    def add_run(self, run):
        with sqlite3.connect(self.db) as db:
            db.execute("INSERT INTO connected_session_runs VALUES (?,?,?)", (run["runId"], time.time(), json.dumps(run)))

    def read(self, session, **_):
        return {"items": list(self.items.get(session, [])), "has_earlier": False}

    def session_cwd(self, session):
        return str(getattr(self, "cwd_override", None) or self.project)

    def list_sessions(self, **_):
        return {"sessions": self.sessions}

    def find_summary(self, session, refresh=False):
        return None


def _agent(broker, session, title="Fix greeting", app="claude-code"):
    broker.items.setdefault(session, [])
    broker.sessions.append({"id": session, "title": title, "app": app, "cwd": str(broker.project), "updated_at": _iso(time.time())})

    def claude_edit(tool_id, path, old, new, at):
        from .connected_sessions.claude_items import apply_tool_result, tool_data
        from .connected_sessions.transparency import bounded_text
        target = broker.project / path
        text = target.read_bytes().decode()
        _require(text.count(old) == 1, f"fixture edit {old!r} not unique")
        target.write_bytes(text.replace(old, new, 1).encode())
        args = {"file_path": str(target), "old_string": old, "new_string": new}
        data = tool_data("Edit", args)
        apply_tool_result(data, text="ok", is_error=False, structured={"originalFile": text.replace("\r\n", "\n")})
        data["args"], data["argsTruncated"] = bounded_text(args)
        rows = broker.items[session]
        rows.append({"id": tool_id, "seq": len(rows) + 1, "kind": "tool", "at": _iso(at), "data": data})
        rows.append({"id": tool_id + ":diff", "seq": len(rows) + 1, "kind": "diff", "at": _iso(at), "data": data["diff"]})

    def codex_change(item_id, path, after, at):
        from .connected_sessions.codex_items import diff_from_changes
        target = broker.project / path
        before = target.read_text()
        diff = "".join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), n=1)).split("\n", 2)[2]
        target.write_text(after)
        data = diff_from_changes([{"path": str(target), "kind": {"type": "update"}, "diff": diff}], str(broker.project))
        rows = broker.items[session]
        rows.append({"id": item_id, "seq": len(rows) + 1, "kind": "tool", "at": _iso(at), "data": {"name": "fileChange", "status": "ok"}})
        rows.append({"id": item_id + ":diff", "seq": len(rows) + 1, "kind": "diff", "at": _iso(at), "data": {**data, "provider": "codex"}})
    return claude_edit, codex_change


def _setup(base, at=None):
    project = base / "project"
    project.mkdir(parents=True)
    (project / "app.py").write_bytes(b"def greet():\r\n    return 'hi'\r\n\r\ndef other():\r\n    return 1\r\n")
    (project / "notes.md").write_text("line a\nline b\nline c\n")
    state = base / "state"
    state.mkdir()
    broker = _Broker(base, project)
    now = time.time() if at is None else at
    claude_edit, codex_change = _agent(broker, "external:claude-code:pc:agent-a")
    claude_edit("t1", "app.py", "return 'hi'", "return 'hello'", now - 1800)
    claude_edit("t2", "app.py", "return 1", "return 2", now - 300)
    codex_change("c1", "notes.md", "line a\nline B!\nline c\n", now - 200)
    # The owner's own later edit elsewhere and another worker's file: never touched by this agent's undo.
    (project / "notes.md").write_text((project / "notes.md").read_text() + "owner added this\n")
    (project / "other-worker.txt").write_text("another agent's work\n")
    return broker, state, project, "external:claude-code:pc:agent-a"


def _undo_scoped(base):
    from . import change_history as ch
    broker, state, project, session = _setup(base)
    preview = ch.preview(broker, session, minutes=10)
    _require(preview["ok"] and sorted(c["id"] for c in preview["selected"]) == ["c1:diff", "t2:diff"], f"10-minute scope wrong: {preview['selected']}")
    _require((project / "app.py").read_bytes().count(b"return 2") == 1, "preview wrote to the project")
    done = ch.undo(broker, state, session, token=preview["token"], minutes=10)
    app, notes = (project / "app.py").read_bytes(), (project / "notes.md").read_text()
    _require(app == b"def greet():\r\n    return 'hello'\r\n\r\ndef other():\r\n    return 1\r\n", f"app.py after undo: {app!r}")
    _require(notes == "line a\nline b\nline c\nowner added this\n", f"notes after undo: {notes!r}")
    _require((project / "other-worker.txt").read_text() == "another agent's work\n", "another worker's file changed")
    one = ch.preview(broker, session, ids=["t1:diff"])
    ch.undo(broker, state, session, token=one["token"], ids=["t1:diff"])
    _require(b"return 'hi'" in (project / "app.py").read_bytes(), "single change undo did not apply")
    with mock.patch.dict(os.environ, {"NEYVIA_CHANGE_UNDO": "0"}):
        try:
            ch.preview(broker, session, ids=["t1:diff"])
            raise AssertionError("off switch did not refuse")
        except ch.UndoRefused as exc:
            _require(exc.code == "off", exc.code)
    return {"undone": done["receipt"]["changes"], "crlfKept": True, "ownerLineKept": True}


def _undo_conflict(base):
    from . import change_history as ch
    broker, state, project, session = _setup(base)
    # A later edit on the very line the agent changed: undo must refuse and write nothing.
    (project / "app.py").write_bytes((project / "app.py").read_bytes().replace(b"'hello'", b"'hello there'"))
    before = {p.name: p.read_bytes() for p in project.iterdir()}
    preview = ch.preview(broker, session, ids=["t1:diff", "t2:diff"])
    _require(not preview["ok"] and preview["refused"][0]["change"] == "t1:diff" and preview["refused"][0]["code"] == "conflict",
             f"conflict not reported: {preview['refused']}")
    try:
        ch.undo(broker, state, session, token=preview["token"], ids=["t1:diff", "t2:diff"])
        raise AssertionError("conflicting undo wrote")
    except ch.UndoRefused as exc:
        _require(exc.code == "conflict", exc.code)
    _require(before == {p.name: p.read_bytes() for p in project.iterdir()}, "a refused undo changed files (t2 was half-done)")
    # A file edited between preview and undo: refused too.
    clean = ch.preview(broker, session, ids=["t2:diff"])
    (project / "app.py").write_bytes((project / "app.py").read_bytes() + b"# typed after the preview\r\n")
    try:
        ch.undo(broker, state, session, token=clean["token"], ids=["t2:diff"])
        raise AssertionError("stale preview undo wrote")
    except ch.UndoRefused as exc:
        _require(exc.code == "changed_since_preview", exc.code)
    return {"refused": preview["refused"][0]["reason"], "stale": "changed_since_preview"}


def _undo_recoverable(base):
    from . import change_history as ch
    broker, state, project, session = _setup(base)
    preview = ch.preview(broker, session, minutes=10)
    done = ch.undo(broker, state, session, token=preview["token"], minutes=10)["receipt"]
    saved = [row for row in done["files"] if row["saved"]]
    _require(len(saved) == 2 and all((state / ".neyvia" / "change-undo" / done["id"] / row["saved"]).exists() for row in saved),
             "replaced bytes were not kept")
    _require(not any(project.glob(".agent_control")), "undo wrote recovery data into the project")
    (project / "app.py").write_bytes((project / "app.py").read_bytes() + b"# later\r\n")
    redo = ch.redo(broker, state, done["id"])
    app, notes = (project / "app.py").read_bytes(), (project / "notes.md").read_text()
    _require(redo["how"] == "re-applied" and b"return 2" in app and app.endswith(b"# later\r\n"), f"redo lost work: {app!r}")
    _require(notes == "line a\nline B!\nline c\nowner added this\n", f"redo notes: {notes!r}")
    try:
        ch.redo(broker, state, done["id"])
        raise AssertionError("redo ran twice")
    except ch.UndoRefused as exc:
        _require(exc.code == "already_redone", exc.code)
    return {"receipt": done["id"], "redo": redo["how"]}


def _today_limits(base):
    from . import change_history as ch
    broker, state, project, session = _setup(base)
    now = time.time()
    rows = [{"app": "codex", "window": "weekly", "usedPercent": 80, "resetsAt": _iso(now + 3 * 86400), "at": _iso(now - 3600), "source": "app"},
            {"app": "claude-code", "window": "5h", "usedPercent": None, "resetsAt": None, "at": _iso(now), "source": "app"}]
    first = ch.today(broker, state, now=now - 3600, limits=rows)
    _require(first["limits"][0]["timeLeft"]["kind"] == "reset" and "pace not measurable" in first["limits"][0]["timeLeft"]["basis"], first["limits"][0])
    _require(first["limits"][1]["timeLeft"]["kind"] == "unknown", first["limits"][1])
    later = [{**rows[0], "usedPercent": 84, "at": _iso(now)}, rows[1]]
    second = ch.today(broker, state, now=now, limits=later)
    left = second["limits"][0]["timeLeft"]
    _require(second["limits"][0]["usedToday"] == 4 and left["kind"] == "estimate" and "80% → 84%" in left["basis"] and left["uncertainty"], second["limits"][0])
    agent = second["agents"][0]
    _require(agent["sessionId"] == session and {c["path"] for c in agent["changes"]} == {"app.py", "notes.md"}, agent)
    _require(agent["activeSeconds"] > 0 and agent["activeBasis"], agent)
    return {"left": left["basis"], "changes": len(agent["changes"])}


def _day_summary(base):
    from . import day_summary as ds
    now = datetime(2026, 11, 2, 12, tzinfo=timezone.utc).timestamp()
    broker, state, project, session = _setup(base, at=now)
    broker.add_run({"runId": "r1", "sessionId": session, "state": "completed", "startedAt": _iso(now - 400), "updatedAt": _iso(now - 100),
                    "usage": {"totalTokens": 1200}, "proof": {"verdict": "unproven", "checked": [], "notChecked": ["build not run"]}})
    broker.add_run({"runId": "r2", "sessionId": "external:codex:pc:b", "state": "completed", "startedAt": _iso(now - 300), "updatedAt": _iso(now - 50),
                    "proof": {"verdict": "shown", "checked": ["npm run build exited 0"], "source": "observed"}})
    broker.add_run({"runId": "r3", "sessionId": "external:codex:pc:c", "state": "failed", "startedAt": _iso(now - 200), "updatedAt": _iso(now - 20), "error": "tool crashed"})
    backend = type("Backend", (), {"root": state})()
    with mock.patch("grant_agent.connected_sessions.broker.broker_for", return_value=broker), \
            mock.patch("grant_agent.neyvia_nightshift.handle_command", side_effect=RuntimeError("Night Shift not started")):
        first = ds.build(backend, period="evening", tz="Europe/Paris", now=now, notify=True)
        again = ds.build(backend, period="evening", tz="Europe/Paris", now=now, notify=True)
        morning = ds.build(backend, period="morning", tz="Pacific/Auckland", now=now)
    outcomes = {row["sessionId"]: row["outcome"] for row in first["chats"]}
    _require(outcomes == {session: "unproven", "external:codex:pc:b": "checked", "external:codex:pc:c": "failed"}, outcomes)
    _require({row["sessionId"] for row in first["unfinished"]} == {session, "external:codex:pc:c"}, first["unfinished"])
    _require(first["notify"] is True and again["notify"] is False, "notification not exactly once")
    _require(first["window"]["timezone"] == "Europe/Paris" and first["window"]["from"][11:16] == "05:00"
             and first["window"]["from"][-6:] in {"+01:00", "+02:00"}, first["window"])
    _require(morning["window"]["timezone"] == "Pacific/Auckland" and "T18:00" in morning["window"]["from"], morning["window"])
    _require(morning["night"] == {"available": False, "error": "Night Shift not started"}, morning["night"])
    # Org's own review() over a recap with one done and one waiting task: passed through as is, linked to its chat.
    from .nightshift_recap import review
    recap = {"tasks": [{"id": "n1", "title": "Refactor logs", "status": "done", "sessionId": "external:codex:pc:n1", "evidence": {"type": "commit", "verifiedBy": "contract"}},
                       {"id": "n2", "title": "Bump deps", "status": "waiting", "reason": "Waiting for a heavy slot", "waitedSeconds": 4000,
                        "waits": [{"seconds": 4000, "reason": "Waiting for a heavy slot"}]}], "missions": [], "limits": {}}
    recap.update(review=review(recap), needsYou=[{"kind": "review", "id": "n2", "title": "Bump deps", "why": "Waiting"}], since="x", until="y")
    calls = []
    with mock.patch("grant_agent.connected_sessions.broker.broker_for", return_value=broker),             mock.patch("grant_agent.neyvia_nightshift.handle_command", side_effect=lambda b, name, args: calls.append(args) or recap):
        night = ds.build(backend, period="morning", tz="Europe/Paris", now=now)["night"]
    _require(night["available"] and night["done"][0]["sessionId"] == "external:codex:pc:n1" and night["notDone"][0]["why"] == "Waiting for a heavy slot", night)
    _require(any("waited" in risk for risk in night["risks"]) and night["limitsUsed"] == [], night)  # nothing measured, nothing said
    _require(calls and calls[0]["since"][11:16] == "18:00", calls)
    files = next(row["files"] for row in first["chats"] if row["sessionId"] == session)
    _require(len(files) == 2 and {Path(f).name for f in files} == {"app.py", "notes.md"}, files)
    # The morning/day boundary must not credit edits from the earlier window, even if the run updates afterward.
    from zoneinfo import ZoneInfo
    boundary = datetime(2026, 11, 2, 5, 1, tzinfo=ZoneInfo('Europe/Paris')).timestamp()
    early_broker, early_state, _, early_session = _setup(base/'boundary', at=boundary-300)
    early_broker.add_run({'runId':'boundary-run','sessionId':early_session,'state':'completed',
                         'startedAt':_iso(boundary-300),'updatedAt':_iso(boundary-10)})
    early_backend = type('Backend', (), {'root':early_state})()
    with mock.patch('grant_agent.connected_sessions.broker.broker_for', return_value=early_broker):
        early = ds.build(early_backend, period='evening', tz='Europe/Paris', now=boundary)
    _require(early['chats'] and early['chats'][0]['files'] == [] and early['counts']['filesChanged'] == 0,
             'summary credited edits before its05:00 window: ' + str(early))
    with mock.patch.dict(os.environ, {"NEYVIA_DAY_SUMMARY": "0"}):
        _require(ds.build(backend)["off"] is True, "off switch")
    return {"title": first["title"], "key": first["key"], "unfinished": len(first["unfinished"])}


def _agent_plan(base):
    from .agents_overview import plan_view
    from .connected_sessions.plan import latest_plan
    plan = latest_plan([{"seq": 1, "at": _iso(time.time()), "data": {"plan": {"op": "replace", "source": "todo", "items": [
        {"text": "Read the code", "status": "completed"}, {"text": "Fix it", "status": "in_progress", "active": "Fixing the greeting"},
        {"text": "Run the build", "status": "pending"}]}}}])
    view = plan_view(plan)
    _require(view and [row["status"] for row in view["items"]] == ["completed", "in_progress", "pending"], view)
    _require(view["items"][1]["text"] == "Fixing the greeting", view)
    _require(not any("percent" in json.dumps(view).lower() or "%" in row["text"] for row in view["items"]), "plan carries a percentage")
    _require(plan_view(None) is None and plan_view({"items": []}) is None, "empty plan should be absent, not invented")
    return {"steps": len(view["items"])}


def _replay_pictures(base):
    """Runs the real nxReplayStepModel.js under node: exact, approximate, absent, stale and mismatched-build cases."""
    import subprocess
    repo = Path(__file__).resolve().parents[2]
    model = (repo / "web/src/neyvia/next/nxReplayStepModel.js").as_uri()
    script = base / "check.mjs"
    script.write_text("""
import { stepPicture, isStep } from %s;
const T = 1_000_000;  // seconds
const frames = [{ id: "k1", t: T - 30, action: null }, { id: "k2", t: T + 5, action: "e7" }, { id: "k3", t: T + 20, action: null, build: "b2" }];
const at = s => s * 1000;
const out = {
  exact: stepPicture({ run: { key: "r" }, keyframes: frames, step: { at: at(T + 4), item: { kind: "screen-action", data: { id: "e7" } } }, nextAt: at(T + 40) }),
  approx: stepPicture({ run: { key: "r" }, keyframes: frames, step: { at: at(T + 1), item: { kind: "diff", data: {} } }, nextAt: at(T + 10) }),
  stale: stepPicture({ run: { key: "r" }, keyframes: frames, step: { at: at(T + 30), item: { kind: "tool", data: { category: "command" } } }, nextAt: at(T + 60) }),
  mismatch: stepPicture({ run: { key: "r" }, keyframes: frames, step: { at: at(T + 15), item: { kind: "diff", data: { build: "b1" } } }, nextAt: at(T + 25) }),
  sameBuild: stepPicture({ run: { key: "r" }, keyframes: frames, step: { at: at(T + 15), item: { kind: "diff", data: { build: "b2" } } }, nextAt: at(T + 25) }),
  noRun: stepPicture({ run: null, keyframes: frames, step: { at: at(T), item: { kind: "diff" } } }),
  readIsStep: isStep({ kind: "tool", data: { category: "read" } }),
};
console.log(JSON.stringify(Object.fromEntries(Object.entries(out).map(([k, v]) => [k, typeof v === "object" ? { kind: v.kind, frame: v.frame?.id || null, why: v.why } : v]))));
""" % json.dumps(model), encoding="utf-8")
    done = subprocess.run(["node", str(script)], capture_output=True, text=True, timeout=60)
    _require(done.returncode == 0, done.stderr[-500:])
    got = json.loads(done.stdout)
    _require(got["exact"]["kind"] == "exact" and got["exact"]["frame"] == "k2", got["exact"])
    _require(got["approx"]["kind"] == "approximate" and got["approx"]["frame"] == "k2" and "exact evidence is missing" in got["approx"]["why"], got["approx"])
    _require(got["stale"]["kind"] == "none" and "earlier steps" in got["stale"]["why"], got["stale"])
    _require(got["mismatch"]["kind"] == "none" and "different build" in got["mismatch"]["why"], got["mismatch"])
    _require(got["sameBuild"]["kind"] == "approximate" and "same build" in got["sameBuild"]["why"], got["sameBuild"])
    _require(got["noRun"]["kind"] == "none" and got["readIsStep"] is False, got)
    return {case: got[case]["kind"] for case in ("exact", "approx", "stale", "mismatch", "sameBuild", "noRun")}


def _snapshot(project):
    return {p.relative_to(project).as_posix(): p.read_bytes() for p in sorted(project.rglob("*")) if p.is_file()}


def _link_dir(link, target):
    """A directory junction (Windows) or symlink elsewhere: the escape a concurrent actor could swap in."""
    if os.name == "nt":
        import _winapi
        _winapi.CreateJunction(str(target), str(link))
    else:
        os.symlink(target, link, target_is_directory=True)


def _drop_link(link):
    """Remove only the disposable link, never what it leads to."""
    os.rmdir(link) if os.name == "nt" else os.unlink(link)


def _expect_refusal(call, code):
    from . import change_history as ch
    try:
        call()
    except ch.UndoRefused as exc:
        _require(exc.code == code, f"expected {code}, got {exc.code}: {exc}")
        return exc
    raise AssertionError(f"expected refusal {code}, but it ran")


@contextmanager
def _during_commit(change):
    """Interleave an external edit at the real path-resolution boundary; no production test hook."""
    import sys
    from . import change_history as ch
    resolve = ch._resolve
    def resolving(root, recorded):
        caller = sys._getframe(1)
        if caller.f_code.co_name == '_commit':
            change('rollback' if caller.f_locals.get('stop') is not None else 'before-file', Path(root) / recorded)
        return resolve(root, recorded)
    with mock.patch.object(ch, '_resolve', resolving):
        yield


def _undo_write_races(base):
    """Real filesystem interleavings during commit/rollback, after preview and plan."""
    import threading
    from . import change_history as ch
    out = {}
    # 1. Between plan and the first write: the first file gains an owner edit. Refused, nothing written by undo.
    broker, state, project, session = _setup(base / "a")
    preview = ch.preview(broker, session, minutes=10)
    def owner_edits_first(stage, path=None):
        if stage == "before-file" and path is not None and path.name == "notes.md":
            path.write_bytes(path.read_bytes() + b"owner typed during undo\n")
    with _during_commit(owner_edits_first):
        before = _snapshot(project)
        exc = _expect_refusal(lambda: ch.undo(broker, state, session, token=preview["token"], minutes=10), "changed_during_write")
    after = _snapshot(project)
    _require(after["notes.md"].endswith(b"owner typed during undo\n") and after["app.py"] == before["app.py"], "undo wrote despite a changed preimage")
    _require("Nothing was changed" in str(exc) and ch.load_receipt(state, exc.detail["receipt"])["state"] == "rolled-back", str(exc))
    out["planToWrite"] = exc.code
    # 2. Between the two file writes: the first file is written, then the second changes. The first is put back.
    broker, state, project, session = _setup(base / "b")
    preview = ch.preview(broker, session, minutes=10)
    order = []
    def edit_second(stage, path=None):
        if stage == "before-file":
            order.append(path.name)
            if len(order) == 2:
                path.write_bytes(path.read_bytes() + (b"# other worker\r\n" if path.suffix == ".py" else b"other worker\n"))
    before = _snapshot(project)
    with _during_commit(edit_second):
        exc = _expect_refusal(lambda: ch.undo(broker, state, session, token=preview["token"], minutes=10), "changed_during_write")
    after = _snapshot(project)
    second = order[1]
    first_name = order[0]
    _require(after[first_name] == before[first_name], f"{first_name} not rolled back to its preimage")
    _require(after[second].endswith(b"other worker\n") or after[second].endswith(b"# other worker\r\n"), "the other worker's edit was lost")
    receipt = ch.load_receipt(state, exc.detail["receipt"])
    _require(receipt["state"] == "rolled-back" and receipt["writtenBeforeStop"] == [first_name], receipt)
    out["betweenFiles"] = f"{first_name} written then put back; {second} refused"
    # 3. Rollback blocked: after the first file is written someone edits it too. It is NOT overwritten; recovery needed.
    broker, state, project, session = _setup(base / "c")
    preview = ch.preview(broker, session, minutes=10)
    order = []
    def edit_both(stage, path=None):
        if stage == "before-file":
            order.append(path)
            if len(order) == 2:
                order[0].write_bytes(order[0].read_bytes() + b"late edit to the file undo already wrote\n")
                path.write_bytes(path.read_bytes() + b"\n")
    with _during_commit(edit_both):
        exc = _expect_refusal(lambda: ch.undo(broker, state, session, token=preview["token"], minutes=10), "recovery_needed")
    late = order[0].read_bytes()
    _require(late.endswith(b"late edit to the file undo already wrote\n"), "rollback overwrote a newer edit")
    receipt = ch.load_receipt(state, exc.detail["receipt"])
    saved = [r for r in receipt["files"] if r["label"] == order[0].name][0]["saved"]
    _require(receipt["state"] == "recovery-needed" and receipt["unrestored"][0]["path"] == order[0].name
             and (state / ".neyvia" / "change-undo" / receipt["id"] / saved).exists() and "Nothing was changed" not in str(exc), receipt)
    # That record opens in the owner's recovery preview, read only: the late-edited file differs, nothing is suggested.
    pv = ch.recovery_preview(broker, state, receipt["id"], session)
    row = [f for f in pv["files"] if f["path"] == order[0].name][0]
    _require(pv["kind"] == "recovery-needed" and row["status"] == "different" and not row["suggested"]
             and order[0].read_bytes() == late and ch.undo_states(state)[0]["state"] == "recovery-needed", pv)
    out["rollbackBlocked"] = "recovery-needed, newer edit kept, preimage saved, recovery preview offered"
    # 4. Concurrent undo and redo: the second waits for the lock, then times out as busy; nothing interleaves.
    broker, state, project, session = _setup(base / "d")
    one = ch.preview(broker, session, ids=["t1:diff"])
    done = ch.undo(broker, state, session, token=one["token"], ids=["t1:diff"])["receipt"]
    preview = ch.preview(broker, session, minutes=10)
    hold, entered, results = threading.Event(), threading.Event(), {}
    def slow(stage, path=None):
        if stage == "before-file" and not entered.is_set():
            entered.set(); hold.wait(5)
    def run_undo():
        try:
            results["undo"] = ch.undo(broker, state, session, token=preview["token"], minutes=10)["receipt"]["state"]
        except ch.UndoRefused as exc:
            results["undo"] = exc.code
    with _during_commit(slow), mock.patch.object(ch, "LOCK_WAIT_S", 0.3):
        worker = threading.Thread(target=run_undo)
        worker.start()
        _require(entered.wait(5), "undo never reached its write phase")
        busy = _expect_refusal(lambda: ch.redo(broker, state, done["id"], session), "busy")
        hold.set()
        worker.join(10)
    _require(results.get("undo") == "done", results)
    again = ch.redo(broker, state, done["id"], session)  # after the lock frees, the waiting redo runs on top
    _require(again["how"] == "re-applied" and b"return 'hello'" in (project / "app.py").read_bytes(), again)
    out["concurrent"] = f"redo during undo: {busy.code}; undo then {results['undo']}; redo retried: {again['how']}"
    # 5. A junction swapped in between plan and write: the path now resolves outside the folder. Refused; outside untouched.
    broker, state, project, session = _setup(base / "e")
    sub = project / "pkg"
    sub.mkdir()
    (sub / "mod.txt").write_text("one\ntwo\nthree\n")
    _, codex_change = _agent(broker, session)
    codex_change("c9", "pkg/mod.txt", "one\nTWO\nthree\n", time.time() - 30)
    outside = base / "e" / "outside"
    outside.mkdir()
    (outside / "mod.txt").write_text("one\nTWO\nthree\n")
    preview = ch.preview(broker, session, ids=["c9:diff"])
    _require(preview["ok"], preview["refused"])
    def swap(stage, path=None):
        if stage == "before-file" and path.name == "mod.txt":
            sub.rename(project / "pkg-moved")
            _link_dir(sub, outside)
    with _during_commit(swap):
        exc = _expect_refusal(lambda: ch.undo(broker, state, session, token=preview["token"], ids=["c9:diff"]), "outside_folder")
    _require((outside / "mod.txt").read_text() == "one\nTWO\nthree\n", "undo wrote through a junction outside the folder")
    _drop_link(sub)
    out["junctionEscape"] = exc.code
    # 6. A changed project directory must also be refused during rollback, before reading/writing outside bytes.
    broker, state, project, session = _setup(base / 'f')
    preview = ch.preview(broker, session, minutes=10)
    outside = base / 'f' / 'outside'
    outside.mkdir()
    moved = project.with_name(project.name + '-kept')
    order = []
    outside_before = {}
    def redirect_project(stage, path=None):
        if stage != 'before-file':
            return
        order.append(path)
        if len(order) == 2:
            for name, content in _snapshot(project).items():
                (outside / name).write_bytes(content)
            outside_before.update(_snapshot(outside))
            project.rename(moved)
            _link_dir(project, outside)
    try:
        with _during_commit(redirect_project):
            exc = _expect_refusal(lambda: ch.undo(broker, state, session, token=preview['token'], minutes=10), 'recovery_needed')
        _require(_snapshot(outside) == outside_before, 'rollback crossed a redirected project folder')
        receipt = ch.load_receipt(state, exc.detail['receipt'])
        _require(receipt['state'] == 'recovery-needed' and receipt['unrestored'], receipt)
    finally:
        if project.is_symlink() or project.is_junction():
            _drop_link(project)  # preserving both real folders
    out['rollbackEscape'] = 'outside bytes unchanged; recoverable partial operation reported'
    out['nativeWriteGuard'] = _native_write_guard(base/'native')
    return out


def _posix_write_guard(base):
    """Mac and Linux: no share locks, so a rival can act during the write. Its version is kept, nothing leaves the folder."""
    from . import change_history as ch, undo_file_guard as guard
    if not guard.supported():
        try:
            guard.replace_checked(base, base/'file', b'before', b'after', max_bytes=100)
        except guard.FileGuardError as error:
            _require(error.code == 'unsupported_host', error)
            return {'host': 'unsupported writes refused'}
        raise AssertionError('unprotected write allowed')
    put, out = guard._put, {}

    def refused(name, during, code):
        broker, state, project, session = _setup(base/name)
        target = project/'notes.md'
        before = target.read_bytes()
        preview = ch.preview(broker, session, ids=['c1:diff'])
        calls = []

        def racing(stream, data):
            calls.append(True)
            return during(stream, data, target) if len(calls) == 1 else put(stream, data)
        with mock.patch.object(guard, '_put', racing):
            error = _expect_refusal(lambda: ch.undo(broker, state, session, token=preview['token'], ids=['c1:diff']), code)
        _require('Nothing was changed' in str(error) and ch.load_receipt(state, error.detail['receipt'])['state'] == 'rolled-back', error)
        out[name] = code
        return target, before

    def replaced(stream, data, target):
        rival = target.with_name('rival.tmp')
        rival.write_bytes(b'other worker')
        os.replace(rival, target)
        put(stream, data)

    def linked(stream, data, target):
        put(stream, data)
        os.link(target, target.parent.parent/'alias.txt')

    def broken(stream, data, target):
        stream.seek(0); stream.write(b'BROKEN')
        raise OSError('injected write interruption')
    target, _ = refused('replacedMeanwhile', replaced, 'changed_during_write')
    _require(target.read_bytes() == b'other worker', 'the other program\'s version was lost')
    target, before = refused('linkedMeanwhile', linked, 'linked_file')
    _require(target.read_bytes() == (target.parent.parent/'alias.txt').read_bytes() == before, 'a link kept changed bytes')
    target, before = refused('writeFault', broken, 'write_failed')
    _require(target.read_bytes() == before, 'a failed write was not restored')
    return out


def _native_write_guard(base):
    """Actual independent writers at the held-handle write boundary, plus recoverable write faults."""
    import subprocess, sys
    from . import change_history as ch, undo_file_guard as guard
    if os.name != 'nt':
        return _posix_write_guard(base)
    script = '''import os,sys,json
from pathlib import Path
p=Path(sys.argv[1]); op=sys.argv[2]; base=Path(sys.argv[3]).resolve()
assert p.resolve().is_relative_to(base)
try:
 if op=='write': p.write_bytes(b'other worker')
 elif op=='replace':
  other=base/'replacement.tmp'; other.write_bytes(b'other replacement'); os.replace(other,p)
 elif op=='delete': p.unlink()
 elif op=='read': p.read_bytes()
 elif op=='move':
  dest=p.parent.with_name('moved-project'); assert dest.resolve().is_relative_to(base); p.parent.rename(dest)
 elif op=='hardlink': os.link(p,base/'linked-alias.txt')
 print(json.dumps({'op':op,'allowed':True}))
except OSError as e: print(json.dumps({'op':op,'allowed':False,'errno':e.errno,'winerror':e.winerror}))
'''
    def child(path, op, root, allowed=False):
        result = subprocess.run([sys.executable, '-c', script, str(path), op, str(root)],
                                capture_output=True, text=True, timeout=15)
        _require(result.returncode == 0, result.stderr[-500:])
        answer = json.loads(result.stdout)
        _require(answer['allowed'] == allowed, answer)
        return answer
    broker, state, project, session = _setup(base/'protected')
    target = project/'notes.md'
    preview = ch.preview(broker,session,ids=['c1:diff'])
    put = guard._put
    attempts=[]
    def racing(stream, data):
        attempts.extend(child(target,op,project.parent) for op in ('write','replace','delete','read','move'))
        return put(stream,data)
    with mock.patch.object(guard,'_put',racing):
        done = ch.undo(broker,state,session,token=preview['token'],ids=['c1:diff'])
    _require(done['ok'] and all(not row['allowed'] for row in attempts), attempts)
    # A hard link already outside the project must never acquire the undo's new bytes.
    broker, state, project, session = _setup(base/'prelinked')
    target = project/'notes.md'; before=target.read_bytes()
    alias=project.parent/'existing-alias.txt'; os.link(target,alias)
    preview=ch.preview(broker,session,ids=['c1:diff'])
    _expect_refusal(lambda: ch.undo(broker,state,session,token=preview['token'],ids=['c1:diff']), 'linked_file')
    _require(target.read_bytes() == alias.read_bytes() == before, 'existing hard-link bytes changed')
    # Windows permits hard-link creation despite share locks. Detect it during write and restore both names.
    broker, state, project, session = _setup(base/'newlink')
    target=project/'notes.md'; before=target.read_bytes(); linked=[]
    preview=ch.preview(broker,session,ids=['c1:diff'])
    def link_during_write(stream,data):
        put(stream,data)
        if not linked:
            linked.append(child(target,'hardlink',project.parent,allowed=True))
            child(project.parent/'linked-alias.txt','read',project.parent)
            child(project.parent/'linked-alias.txt','write',project.parent)
    with mock.patch.object(guard,'_put',link_during_write):
        _expect_refusal(lambda: ch.undo(broker,state,session,token=preview['token'],ids=['c1:diff']), 'linked_file')
    _require(target.read_bytes() == (project.parent/'linked-alias.txt').read_bytes() == before,
             'link created during write retained changed bytes')
    faults={}
    for fail_restore in (False,True):
        broker,state,project,session=_setup(base/('failed-restore' if fail_restore else 'restored'))
        target=project/'notes.md'; before=target.read_bytes(); calls=[]
        preview=ch.preview(broker,session,ids=['c1:diff'])
        def interrupted(stream,data):
            calls.append(True)
            if len(calls)==1 or fail_restore:
                stream.seek(0);stream.write(b'BROKEN');os.fsync(stream.fileno())
                raise OSError('injected write interruption')
            put(stream,data)
        with mock.patch.object(guard,'_put',interrupted):
            error=_expect_refusal(lambda: ch.undo(broker,state,session,token=preview['token'],ids=['c1:diff']),
                                  'recovery_needed' if fail_restore else 'write_failed')
        receipt=ch.load_receipt(state,error.detail['receipt'])
        if fail_restore:
            saved=receipt['files'][0]['saved']
            _require(receipt['state']=='recovery-needed' and receipt['unrestored'] and
                     'Nothing was changed' not in str(error) and target.read_bytes().startswith(b'BROKEN') and
                     (state/'.neyvia/change-undo'/receipt['id']/saved).read_bytes()==before, receipt)
        else:
            _require(target.read_bytes()==before and receipt['state']=='rolled-back', receipt)
        faults[str(fail_restore)]=receipt['state']
    fresh=project/'new-file.txt'; calls=[]
    def interrupted_create(stream,data):
        calls.append(True)
        if len(calls)==1:
            stream.write(b'partial');raise OSError('create interrupted')
        put(stream,data)
    with mock.patch.object(guard,'_put',interrupted_create):
        try:
            guard.replace_checked(project,fresh,None,b'new content',max_bytes=100)
        except guard.FileGuardError as error:
            _require(not error.partial and error.code=='write_failed' and not fresh.exists(), error)
        else:
            raise AssertionError('injected create failure succeeded')
    # An actual process death during a write must leave durable before-bytes and no falsely finished undo.
    broker,state,project,session=_setup(base/'process-death')
    target=project/'notes.md'; before=target.read_bytes(); marker=state/'partial-write.json'
    crash_code = '''import os,sys,time,json
from pathlib import Path
from grant_agent import change_history as ch,undo_file_guard as guard
project,state,marker=map(Path,sys.argv[1:4]); target=project/'notes.md'
change=ch.Change('crash',sys.argv[4],None,str(target),'replace',ops=[('line b','line B!')],
                 original=target.read_text(encoding='utf-8').replace('line B!','line b'))
planned=ch.plan(str(project),[change])
def interrupted(stream,data):
 stream.seek(0);stream.write(b'PARTIAL');os.fsync(stream.fileno())
 marker.write_text(json.dumps({'pid':os.getpid()}),encoding='utf8');time.sleep(30)
guard._put=interrupted
with ch._serialized(state):ch.write(state,sys.argv[4],str(project),planned,action='undo',selected=['crash'])
'''
    env={**os.environ,'PYTHONPATH':os.pathsep.join(filter(None,[str(Path(__file__).resolve().parents[1]),os.environ.get('PYTHONPATH')]))}
    process=subprocess.Popen([sys.executable,'-c',crash_code,str(project),str(state),str(marker),session],
                             stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,env=env)
    import psutil
    created=psutil.Process(process.pid).create_time()
    try:
        deadline=time.monotonic()+8
        while not marker.exists() and process.poll() is None and time.monotonic()<deadline:
            time.sleep(.02)
        _require(marker.exists() and json.loads(marker.read_text(encoding='utf8'))['pid']==process.pid,
                 'owned crash child never reached its persisted partial write')
        actor=psutil.Process(process.pid)
        _require(abs(actor.create_time()-created)<.1 and str(marker) in actor.cmdline(), 'crash child identity changed')
        process.terminate()  # only this owned, identity-checked disposable child
        process.wait(timeout=8)
    finally:
        if process.poll() is None:
            actor=psutil.Process(process.pid)
            if abs(actor.create_time()-created)<.1:
                process.terminate();process.wait(timeout=8)
        if process.stderr:
            process.stderr.close()
    receipt=ch.receipts(state)[0]
    saved=(state/'.neyvia/change-undo'/receipt['id']/receipt['files'][0]['saved']).read_bytes()
    _require(receipt['state']=='writing' and saved==before and target.read_bytes().startswith(b'PARTIAL'), receipt)
    _expect_refusal(lambda: ch.redo(broker,state,receipt['id'],session),'not_redoable')
    # Fixture recovery only: the product's interrupted-receipt UI journey remains a separate acceptance check.
    guard.replace_checked(project,target,target.read_bytes(),saved,max_bytes=ch.MAX_FILE_BYTES)
    _require(target.read_bytes()==before,'durable before bytes could not recover the interrupted fixture')
    owner=psutil.Process(); handles=owner.num_handles()
    for i in range(20):
        current=target.read_bytes()
        guard.replace_checked(project,target,current,b'bounded handle check\n' if i%2==0 else before,max_bytes=ch.MAX_FILE_BYTES)
    growth=owner.num_handles()-handles
    _require(growth<=2 and target.read_bytes()==before, f'undo native handles grew by {growth} over20writes')
    return {'independentAttempts':attempts,'existingHardLink':'refused','newHardLink':'before bytes restored',
            'writeFaults':faults,'failedCreation':'no empty file left',
            'processDeath':'partial write not marked done; full before bytes durable; guarded fixture recovery succeeded',
            'handleGrowthOver20Writes':growth}


def _undo_exact_files(base):
    from . import change_history as ch
    from .connected_sessions.codex_items import diff_from_changes
    broker, state, project, session = _setup(base)
    rows = broker.items[session]
    now = time.time()

    def add_item(item_id, data):
        rows.append({"id": item_id, "seq": len(rows) + 1, "kind": "tool", "at": _iso(now - 20), "data": {"name": "fileChange", "status": "ok"}})
        rows.append({"id": item_id + ":diff", "seq": len(rows) + 1, "kind": "diff", "at": _iso(now - 20), "data": data})
    # The lines of a patch are the same for "a\nb" and "a\nb\n": without the mark of the whole file it is not undoable.
    (project / "made.txt").write_text("alpha\nbeta\n")
    made = {**diff_from_changes([{"path": str(project / "made.txt"), "kind": {"type": "add"}, "diff": "alpha\nbeta\n"}], str(project)), "provider": "codex"}
    add_item("x1", {key: value for key, value in made.items() if key != "wholeFiles"})
    marked, = ch.changes_from_items(session, [{"id": "x0:diff", "seq": 1, "kind": "diff", "data": made}])
    _require(marked.undoable and marked.ops == ["alpha\nbeta\n"], marked.public())
    # Codex add of an empty file is exact (a lone newline would be recorded as one line).
    (project / "empty.txt").write_bytes(b"")
    add_item("x2", {**diff_from_changes([{"path": str(project / "empty.txt"), "kind": {"type": "add"}, "diff": ""}], str(project)), "provider": "codex"})
    # A git-style patch with its end-of-file marker: exact content "a\nb" with no final newline.
    (project / "noeol.txt").write_bytes(b"a\nb")
    add_item("x3", {"files": [{"path": "noeol.txt", "kind": "add"}], "provider": "opencode",
                    "patch": "diff --git a/noeol.txt b/noeol.txt\n--- /dev/null\n+++ b/noeol.txt\n@@ -0,0 +1,2 @@\n+a\n+b\n\\ No newline at end of file\n"})
    found = {c.id: c for c in ch.changes_from_items(session, rows)}
    _require(not found["x1:diff"].undoable and "ended with a newline" in found["x1:diff"].reason, found["x1:diff"].public())
    _require(found["x2:diff"].undoable and found["x2:diff"].ops == [""], found["x2:diff"].public())
    _require(found["x3:diff"].undoable and found["x3:diff"].ops == ["a\nb"], found["x3:diff"].ops)
    # The owner added a trailing newline (and one blank line to the empty file): both are real edits, never removed.
    (project / "noeol.txt").write_bytes(b"a\nb\n")
    (project / "empty.txt").write_bytes(b"\n")
    pv = ch.preview(broker, session, ids=["x2:diff", "x3:diff"])
    _require(not pv["ok"] and {r["change"] for r in pv["refused"]} == {"x2:diff", "x3:diff"}, pv["refused"])
    _require((project / "noeol.txt").read_bytes() == b"a\nb\n" and (project / "empty.txt").read_bytes() == b"\n", "an owner edit was removed")
    # Exactly as the agent wrote them: removed, then Redo recreates the exact bytes.
    (project / "noeol.txt").write_bytes(b"a\nb")
    (project / "empty.txt").write_bytes(b"")
    pv = ch.preview(broker, session, ids=["x2:diff", "x3:diff"])
    done = ch.undo(broker, state, session, token=pv["token"], ids=["x2:diff", "x3:diff"])["receipt"]
    _require(not (project / "noeol.txt").exists() and not (project / "empty.txt").exists(), "exact files not removed")
    ch.redo(broker, state, done["id"], session)
    _require((project / "noeol.txt").read_bytes() == b"a\nb" and (project / "empty.txt").read_bytes() == b"", "redo did not recreate exact bytes")
    # Mixed line endings: undoing one line changes only that line's bytes; no other ending is rewritten.
    (project / "mixed.txt").write_bytes(b"one\r\ntwo\nthree\r\n")
    claude_edit, _ = _agent(broker, session)
    claude_edit("m1", "mixed.txt", "two", "TWO", now - 10)
    pv = ch.preview(broker, session, ids=["m1:diff"])
    ch.undo(broker, state, session, token=pv["token"], ids=["m1:diff"])
    _require((project / "mixed.txt").read_bytes() == b"one\r\ntwo\nthree\r\n", (project / "mixed.txt").read_bytes())
    # An empty file edited by a hunk patch keeps its exact (empty) end of file when reversed.
    _require(ch.apply_hunks("", [ch.Hunk(0, [], ["x"])], reverse=False) == "x" and ch.apply_hunks("x", [ch.Hunk(0, [], ["x"])], reverse=True) == "", "empty-file hunk")
    return {"unmarkedAdd": "not undoable", "codexAdd": "exact", "ownerTrailingNewline": "refused", "exactRoundTrip": done["id"], "mixedEndings": "byte-exact"}


def _redo_bound(base):
    from . import change_history as ch
    broker, state, project, session = _setup(base)
    pv = ch.preview(broker, session, minutes=10)
    done = ch.undo(broker, state, session, token=pv["token"], minutes=10)["receipt"]
    out = {}
    out["wrongChat"] = _expect_refusal(lambda: ch.redo(broker, state, done["id"], "external:codex:pc:other"), "wrong_chat").code
    elsewhere = base / "elsewhere"
    elsewhere.mkdir()
    broker.cwd_override = str(elsewhere)
    out["projectMoved"] = _expect_refusal(lambda: ch.redo(broker, state, done["id"], session), "project_changed").code
    broker.cwd_override = str(base / "gone")
    out["projectGone"] = _expect_refusal(lambda: ch.redo(broker, state, done["id"], session), "project_changed").code
    broker.cwd_override = None
    path = state / ".neyvia" / "change-undo" / done["id"] / "receipt.json"
    good = path.read_bytes()
    damaged = json.loads(good)
    damaged["files"][0]["saved"] = "../../../../outside.before"
    path.write_text(json.dumps(damaged))
    out["damaged"] = _expect_refusal(lambda: ch.redo(broker, state, done["id"], session), "invalid_receipt").code
    moved = json.loads(good)
    moved["files"][0]["label"] = "../escape.txt"
    path.write_text(json.dumps(moved))
    out["pathEscape"] = _expect_refusal(lambda: ch.redo(broker, state, done["id"], session), "outside_folder").code
    path.write_bytes(good)
    out["badId"] = _expect_refusal(lambda: ch.redo(broker, state, "../x", session), "invalid_receipt").code
    ok = ch.redo(broker, state, done["id"], session)
    _require(ok["how"] == "re-applied", ok)
    out["boundRedo"] = ok["how"]
    return out


def _today_cost(base):
    from . import change_history as ch
    broker, state, project, session = _setup(base)
    for index in range(40):
        broker.sessions.append({"id": f"external:codex:pc:slow{index}", "title": f"Slow chat {index}", "app": "codex",
                                "cwd": str(project), "updated_at": _iso(time.time() - index)})
    reads = []
    real_read = broker.read
    def slow_read(sid, **kw):
        reads.append(sid)
        time.sleep(0.05)
        return real_read(sid, **kw)
    broker.read = slow_read
    ch._SCANS.clear()
    started = time.time()
    first = ch.today(broker, state, budget=0.6)
    first_s = time.time() - started
    _require(first_s < 1.5 and first["notScanned"], f"first read took {first_s:.2f}s, notScanned={len(first['notScanned'])}")
    count_first = len(reads)
    started = time.time()
    second = ch.today(broker, state, budget=0.6)
    second_s = time.time() - started
    _require(second["fromCache"] >= first["sessionsScanned"] - 1, (second["fromCache"], first["sessionsScanned"]))
    # A summary window (from 18:00) scanning the same chat keeps its own entry and does not evict Today's.
    ch.scan(broker, session, broker.sessions[0]["updated_at"], time.time() - 6 * 3600)
    third = ch.today(broker, state, budget=0.6)
    _require(third["fromCache"] >= second["fromCache"], (third["fromCache"], second["fromCache"]))
    # The owner route: listing is slow too (as on a busy PC), the request still answers within the wait, says it is
    # reading (n of m), and a later read has every chat; an undo made meanwhile shows at once, not after the next build.
    real_list = broker.list_sessions
    def slow_list(**kw):
        time.sleep(0.8)
        return real_list(**kw)
    broker.list_sessions = slow_list
    ch._SCANS.clear()
    ch._TODAY.clear()
    started = time.time()
    live = ch.today_live(broker, state, wait=0.5)
    live_s = time.time() - started
    _require(live_s < 1.2 and live["refreshing"] and live["pending"] and not live["agents"], (live_s, live.get("refreshing")))
    one = ch.preview(broker, session, ids=["t1:diff"])
    receipt = ch.undo(broker, state, session, token=one["token"], ids=["t1:diff"])["receipt"]
    during = ch.today_live(broker, state, wait=0.1)
    _require(during["recentUndos"] and during["recentUndos"][0]["id"] == receipt["id"], "an undo made during the build was not shown")
    deadline = time.time() + 20
    while time.time() < deadline:
        full = ch.today_live(broker, state, wait=1)
        if not full["refreshing"] and not full.get("pending"):
            break
    _require(not full["refreshing"] and full["sessionsScanned"] == len(broker.sessions) and not full["notScanned"]
             and any(a["sessionId"] == session for a in full["agents"]), (full["sessionsScanned"], len(full["notScanned"])))
    started = time.time()
    again = ch.today_live(broker, state)
    _require(time.time() - started < 0.5 and not again["refreshing"], "a fresh full result was not served at once")
    return {"chats": len(broker.sessions), "firstReadS": round(first_s, 2), "scannedFirst": first["sessionsScanned"],
            "notScannedFirst": len(first["notScanned"]), "readsFirst": count_first, "secondReadS": round(second_s, 2),
            "fromCacheSecond": second["fromCache"], "liveFirstS": round(live_s, 2), "liveFullBuildMs": full["builtMs"],
            "liveListMs": full["listMs"], "liveAllRead": full["sessionsScanned"]}


def _crash_child(base, while_alive=None):
    """A real, owned child process that undoes two changes and is terminated part way: app.py fully written, notes.md
    cut off after a partial write, while it still holds the undo lock. Returns the fixture and the receipt it left."""
    import subprocess, sys, psutil
    from . import change_history as ch
    broker, state, project, session = _setup(base)
    marker = state / 'partial-write.json'
    code = '''import os,sys,time,json
from pathlib import Path
from grant_agent import change_history as ch,undo_file_guard as guard
project,state,marker=map(Path,sys.argv[1:4]); session=sys.argv[4]
def edit(id,name,old,new):
 path=project/name
 return ch.Change(id,session,None,str(path),'replace',ops=[(old,new)],original=path.read_text(encoding='utf-8').replace(new,old))
changes=[edit('b','app.py','return 1','return 2'),edit('a','notes.md','line b','line B!')]
planned=ch.plan(str(project),changes)
real=guard._put
def interrupted(stream,data):
 if b'line b' not in data: return real(stream,data)
 stream.seek(0);stream.write(b'PARTIAL');os.fsync(stream.fileno())
 marker.write_text(json.dumps({'pid':os.getpid()}),encoding='utf8');time.sleep(30)
guard._put=interrupted
with ch._serialized(state):ch.write(state,session,str(project),planned,action='undo',selected=['b','a'])
'''
    before = _snapshot(project)
    env = {**os.environ, 'PYTHONPATH': os.pathsep.join(filter(None, [str(Path(__file__).resolve().parents[1]), os.environ.get('PYTHONPATH')]))}
    process = subprocess.Popen([sys.executable, '-c', code, str(project), str(state), str(marker), session],
                               stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, env=env)
    created = psutil.Process(process.pid).create_time()
    alive = None
    try:
        deadline = time.monotonic() + 15
        while not marker.exists() and process.poll() is None and time.monotonic() < deadline:
            time.sleep(.02)
        _require(marker.exists() and json.loads(marker.read_text(encoding='utf8'))['pid'] == process.pid,
                 'owned crash child never reached its partial write: ' + (process.stderr.read().decode()[-800:] if process.poll() is not None else 'still running'))
        actor = psutil.Process(process.pid)
        _require(abs(actor.create_time() - created) < .1 and str(marker) in actor.cmdline(), 'crash child identity changed')
        alive = while_alive(broker, state, project, session) if while_alive else None
        process.terminate()  # only this owned, identity-checked disposable child
        process.wait(timeout=8)
    finally:
        if process.poll() is None:
            actor = psutil.Process(process.pid)
            if abs(actor.create_time() - created) < .1:
                process.terminate(); process.wait(timeout=8)
        if process.stderr:
            process.stderr.close()
    receipt = ch.receipts(state)[0]
    return broker, state, project, session, receipt, before, alive


def _undo_recovery(base):
    """Owner recovery of an interrupted undo: read-only preview, explicit chosen restore, its own reversible receipt."""
    import threading
    from types import SimpleNamespace
    from . import change_history as ch
    if not ch.host_supported():
        _expect_refusal(lambda: ch.recover(None, base, '20260101-000000-abcdef', 's', token='', files=['x']), 'unsupported_host')
        return {'host': 'unsupported: restore refused; Windows journey not exercised'}

    def while_alive(broker, state, project, session):
        # The child still holds the undo lock: its receipt is "running", never called crashed, and nothing is offered.
        rid = ch.receipts(state)[0]['id']
        listed = ch.undo_states(state)[0]
        preview = ch.recovery_preview(broker, state, rid, session)
        _require(listed['state'] == 'running' and not listed['recoverable'] and preview.get('running') and not preview['ok'],
                 (listed, preview))
        return {'listed': listed['state'], 'preview': 'running, nothing offered'}
    broker, state, project, session, receipt, before, alive = _crash_child(base, while_alive)
    rid = receipt['id']
    app, notes, other = project / 'app.py', project / 'notes.md', project / 'other-worker.txt'
    _require(receipt['state'] == 'writing' and notes.read_bytes().startswith(b'PARTIAL') and b'return 1' in app.read_bytes(), receipt)
    listed = ch.undo_states(state)[0]
    _require(listed['state'] == 'interrupted' and listed['recorded'] == 'writing' and listed['recoverable'], listed)
    _expect_refusal(lambda: ch.redo(broker, state, rid, session), 'not_redoable')
    after_crash = _snapshot(project)
    # 1. Preview: read only, per-file status and current vs saved diff.
    pv = ch.recovery_preview(broker, state, rid, session)
    status = {f['path']: f['status'] for f in pv['files']}
    _require(pv['ok'] and pv['kind'] == 'writing' and status == {'app.py': 'written', 'notes.md': 'different'}
             and [f['path'] for f in pv['files'] if f['suggested']] == ['app.py'], pv)
    _require('+line a' in [f for f in pv['files'] if f['path'] == 'notes.md'][0]['diff'], pv['files'])
    _require(_snapshot(project) == after_crash, 'recovery preview wrote')
    # 2. The owner edits app.py after the preview: the restore is refused and nothing changes.
    app.write_bytes(app.read_bytes() + b'# owner kept working\r\n')
    owner_edit = _snapshot(project)
    _expect_refusal(lambda: ch.recover(broker, state, rid, session, token=pv['token'], files=['app.py', 'notes.md']), 'changed_since_preview')
    _require(_snapshot(project) == owner_edit, 'stale recovery wrote')
    # 3. Look again; app.py is now "different" (the owner's edit) and is left alone; only notes.md is chosen.
    pv = ch.recovery_preview(broker, state, rid, session)
    _require({f['path']: f['status'] for f in pv['files']} == {'app.py': 'different', 'notes.md': 'different'}
             and not any(f['suggested'] for f in pv['files']), pv['files'])
    _expect_refusal(lambda: ch.recover(broker, state, rid, session, token=pv['token'], files=['../escape.txt']), 'invalid_request')
    _expect_refusal(lambda: ch.recover(broker, state, rid, session, token=pv['token'], files=[]), 'invalid_request')
    done = ch.recover(broker, state, rid, session, token=pv['token'], files=['notes.md'])
    now = _snapshot(project)
    _require(now['notes.md'] == before['notes.md'] and now['app.py'] == owner_edit['app.py']
             and now['other-worker.txt'] == before['other-worker.txt'] and done['left'] == ['app.py'], (done, now))
    inverse = done['receipt']
    _require(inverse['action'] == 'recover' and inverse['state'] == 'done' and inverse['recovers'] == rid, inverse)
    _require((state / '.neyvia' / 'change-undo' / inverse['id'] / inverse['files'][0]['saved']).read_bytes().startswith(b'PARTIAL'),
             'the restore did not keep what it replaced')
    listed = {r['id']: r for r in ch.undo_states(state)}
    _require(listed[rid]['state'] == 'interrupted' and listed[rid]['recoveredBy'][0]['files'] == ['notes.md']
             and listed[inverse['id']]['recoverable'], listed[rid])
    # 4. The restore is itself reversible: preview its inverse and put the replaced bytes back, then restore again.
    back = ch.recovery_preview(broker, state, inverse['id'], session)
    _require(back['kind'] == 'reverse-recovery' and back['files'][0]['status'] == 'written', back)
    ch.recover(broker, state, inverse['id'], session, token=back['token'], files=['notes.md'])
    _require(notes.read_bytes().startswith(b'PARTIAL'), 'reverse recovery did not put the replaced bytes back')
    pv = ch.recovery_preview(broker, state, rid, session)
    ch.recover(broker, state, rid, session, token=pv['token'], files=['notes.md'])
    _require(notes.read_bytes() == before['notes.md'], 'second restore failed')
    out = {'whileAlive': alive, 'afterExit': 'interrupted', 'ownerEditAfterPreview': 'changed_since_preview',
           'chosenRestore': 'notes.md restored; app.py with owner edit untouched', 'inverse': 'reverse-recovery put PARTIAL back'}
    # 5. Refusals, each with nothing written.
    pv = ch.recovery_preview(broker, state, rid, session)
    steady = _snapshot(project)
    refusals = {}
    refusals['otherChat'] = _expect_refusal(lambda: ch.recovery_preview(broker, state, inverse['id'], 'external:other:chat'), 'wrong_chat').code
    refusals['noChat'] = _expect_refusal(lambda: ch.recovery_preview(broker, state, rid, ''), 'invalid_request').code
    refusals['badId'] = _expect_refusal(lambda: ch.recovery_preview(broker, state, '../../x', session), 'invalid_receipt').code
    clean = _setup(base / 'finished')
    one = ch.preview(clean[0], clean[3], ids=['t1:diff'])
    finished = ch.undo(clean[0], clean[1], clean[3], token=one['token'], ids=['t1:diff'])['receipt']
    refusals['doneUndo'] = _expect_refusal(lambda: ch.recovery_preview(clean[0], clean[1], finished['id'], clean[3]), 'not_recoverable').code
    elsewhere = base / 'elsewhere'
    elsewhere.mkdir()
    broker.cwd_override = str(elsewhere)
    refusals['projectMoved'] = _expect_refusal(lambda: ch.recover(broker, state, rid, session, token=pv['token'], files=['app.py']), 'project_changed').code
    broker.cwd_override = None
    folder = state / '.neyvia' / 'change-undo' / rid
    receipt_path = folder / 'receipt.json'
    good = receipt_path.read_bytes()
    damaged = json.loads(good)
    damaged['files'][0]['saved'] = '../../outside.before'
    receipt_path.write_text(json.dumps(damaged))
    refusals['tamperedSavedName'] = _expect_refusal(lambda: ch.recovery_preview(broker, state, rid, session), 'invalid_receipt').code
    receipt_path.write_bytes(good)
    saved = folder / json.loads(good)['files'][0]['saved']
    kept = saved.read_bytes()
    saved.write_bytes(kept + b'tampered')
    refusals['wrongSavedHash'] = _expect_refusal(lambda: ch.recover(broker, state, rid, session, token=pv['token'], files=['app.py']), 'saved_damaged').code
    saved.write_bytes(kept)
    outside = base / 'outside-store'
    folder.rename(outside)
    _link_dir(folder, outside)
    try:
        refusals['savedThroughJunction'] = _expect_refusal(lambda: ch.recover(broker, state, rid, session, token=pv['token'], files=['app.py']), 'saved_untrusted').code
    finally:
        _drop_link(folder)
        outside.rename(folder)
    with mock.patch.object(ch, 'host_supported', lambda: False):
        refusals['unsupportedHost'] = _expect_refusal(lambda: ch.recover(broker, state, rid, session, token=pv['token'], files=['app.py']), 'unsupported_host').code
        _require(ch.recovery_preview(broker, state, rid, session)['hostSupported'] is False, 'preview did not say the host is unsupported')
    with mock.patch.dict(os.environ, {'NEYVIA_CHANGE_UNDO': '0'}):
        refusals['off'] = _expect_refusal(lambda: ch.recovery_preview(broker, state, rid, session), 'off').code
    # Another undo/redo holding the lock: recovery waits, then says busy; it never interleaves.
    hold, entered = threading.Event(), threading.Event()
    def holder():
        with ch._serialized(state):
            entered.set(); hold.wait(5)
    worker = threading.Thread(target=holder)
    worker.start()
    try:
        _require(entered.wait(5), 'lock holder never started')
        with mock.patch.object(ch, 'LOCK_WAIT_S', 0.3):
            refusals['concurrent'] = _expect_refusal(lambda: ch.recover(broker, state, rid, session, token=pv['token'], files=['app.py']), 'busy').code
        _require(ch.recovery_preview(broker, state, rid, session).get('running'), 'preview during another operation not shown as running')
    finally:
        hold.set(); worker.join(10)
    _require(_snapshot(project) == steady, 'a refused recovery changed files')
    # The owner route: same functions, body cannot name a folder or path.
    from .connected_sessions import broker as broker_module
    backend = SimpleNamespace(root=str(state))
    with mock.patch.object(broker_module, 'broker_for', lambda root, backend=None: broker):
        routed = ch.http(backend, 'POST', {}, {'op': 'recovery', 'receipt': rid, 'session': session, 'folder': str(elsewhere)})
        bad = ch.http(backend, 'POST', {}, {'op': 'recover', 'receipt': rid, 'session': session, 'token': routed['token'], 'files': 'app.py'})
    _require(routed['ok'] and routed['receipt'] == rid and bad['code'] == 'invalid_request', (routed, bad))
    # Finally the owner chooses to restore app.py too (their later edit is saved in the new receipt first).
    done = ch.recover(broker, state, rid, session, token=routed['token'], files=['app.py'])
    _require(app.read_bytes() == before['app.py'] and (state / '.neyvia' / 'change-undo' / done['receipt']['id'] / done['receipt']['files'][0]['saved']).read_bytes().endswith(b'# owner kept working\r\n'), done)
    _require(not ch.recovery_preview(broker, state, rid, session)['ok'], 'nothing should be left to recover')
    out['refusals'] = refusals
    out['route'] = 'recovery/recover via owner route; body folder ignored; bad files refused'
    return out


CASES = (("track.undo-scoped", _undo_scoped), ("track.undo-conflict", _undo_conflict), ("track.undo-recoverable", _undo_recoverable),
         ("track.today-limits", _today_limits), ("track.day-summary", _day_summary), ("track.agent-plan", _agent_plan),
         ("track.replay-pictures", _replay_pictures), ("track.undo-write-races", _undo_write_races),
         ("track.undo-exact-files", _undo_exact_files), ("track.redo-bound", _redo_bound), ("track.today-cost", _today_cost),
         ("track.undo-recovery", _undo_recovery))


def self_check(scratch=None) -> dict:
    cases = []
    for identity, case in CASES:
        base = Path(tempfile.mkdtemp(prefix="track-", dir=scratch))
        started = time.time()
        try:
            cases.append({"id": identity, "ok": True, "result": case(base), "ms": int((time.time() - started) * 1000)})
        except Exception as exc:  # noqa: BLE001 - a failed case is reported, never hidden
            cases.append({"id": identity, "ok": False, "error": f"{type(exc).__name__}: {exc}"})
    return {"area": "track-history", "ok": all(case["ok"] for case in cases), "cases": cases, "contracts": list(CONTRACTS)}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1, default=str))
