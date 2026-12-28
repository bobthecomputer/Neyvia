"""Task-memory proofs. T2 uses disposable histories, never personal transcripts."""
from __future__ import annotations

import json
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing, ExitStack
from pathlib import Path
from types import SimpleNamespace


def prove_t2_backfill() -> dict:
    from .task_memory_backfill import Backfill, claude_folder, connected_episode, git, repository, request_text, scrub, session_episode

    checks = 0

    def require(condition, message):
        nonlocal checks
        if not condition:
            raise AssertionError(message)
        checks += 1

    def jsonl(path, rows):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")

    with tempfile.TemporaryDirectory(prefix="task-memory-t2-") as temporary, ExitStack() as resources:
        def make_backfill(*args, **kwargs):
            value = Backfill(*args, **kwargs)
            resources.callback(value.close)
            return value
        base = Path(temporary)
        root, other, home = base / "repo", base / "worktree", base / "home"
        root.mkdir()
        git(root, "init", "-b", "main")
        git(root, "config", "user.name", "T2 proof")
        git(root, "config", "user.email", "proof@example.invalid")
        (root / "app.py").write_text("def render():\n    return 1\n", encoding="utf-8")
        git(root, "add", "app.py")
        git(root, "commit", "-m", "Complete the UI renderer")
        git(root, "checkout", "-b", "harness")
        (root / "app.py").write_text("def render():\n    return 2\n", encoding="utf-8")
        git(root, "add", "app.py")
        git(root, "commit", "-m", "Improve harness by an order of magnitude")
        git(root, "checkout", "main")
        git(root, "worktree", "add", str(other), "harness")
        require(repository(root)[0] == repository(other)[0], "worktrees must share a repository id")
        credential = "sk-" + "disposable_fixture_1234567890"
        projects = home / ".claude/projects"
        claude = projects / claude_folder(root.resolve()) / "session.jsonl"
        jsonl(claude, [
            {"type": "user", "cwd": str(root), "timestamp": "2026-10-22T12:00:00Z", "message": {
                "role": "user", "content": "Complete the UI. password=" + credential}},
            {"type": "assistant", "message": {"role": "assistant", "content": [
                {"type": "tool_use", "name": "Edit", "input": {
                    "file_path": str(root / "app.py"), "new_string": "def render(): return 3"}}]}},
            {"type": "user", "message": {"role": "user", "content": [
                {"type": "tool_result", "content": "[main abcdef123] Complete render"}]}},
            {"type": "assistant", "timestamp": "2026-10-22T12:01:00Z", "message": {
                "role": "assistant", "content": [{"type": "text", "text": "Renderer verified. Bearer " + credential}]}},
        ])
        codex = home / ".codex/sessions/2026/session.jsonl"
        jsonl(codex, [
            {"type": "session_meta", "payload": {"cwd": str(other)}},
            {"type": "response_item", "payload": {"role": "user", "content": [
                {"type": "input_text", "text": "# AGENTS.md instructions for this repo"}]}},
            {"type": "event_msg", "payload": {"type": "user_message", "message": "Harness order of magnitude"}},
            {"type": "response_item", "payload": {"role": "user", "content": [
                {"type": "input_text", "text": "Harness order of magnitude"}]}},
            {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "apply_patch",
                "input": "*** Begin Patch\n*** Update File: app.py\n@@\n+def assess(): return 1\n*** End Patch"}},
            {"type": "response_item", "payload": {"type": "function_call", "name": "exec_command", "arguments": json.dumps({
                "cmd": "Set-Content -LiteralPath 'report.md' 'verified'"})}},
            {"type": "response_item", "payload": {"type": "custom_tool_call", "name": "exec", "input":
                'text(await tools.apply_patch(' + json.dumps("*** Begin Patch\n*** Add File: widget.ts\n+export const widget = () => 1;\n*** End Patch") + '));'}},
            {"type": "response_item", "payload": {"role": "assistant", "phase": "final_answer",
                "content": [{"type": "output_text", "text": "Harness verified"}]}},
            {"type": "response_item", "payload": {"type": "function_call_output", "output": "[harness 123abcd] Measured harness"}},
        ])
        no_request = codex.with_name("no-request.jsonl")
        jsonl(no_request, [{"type": "session_meta", "payload": {"cwd": str(root)}}])
        unrelated = codex.with_name("unrelated.jsonl")
        jsonl(unrelated, [{"type": "session_meta", "payload": {"cwd": str(base / "elsewhere")}},
                          {"type": "event_msg", "payload": {"type": "user_message", "message": "Unrelated work"}}])
        malformed = claude.with_name("malformed.jsonl")
        malformed.write_bytes(b'{broken\n{"type":"user","message":{"role":"user","content":"Recover truncated input"}}\n{"type":')
        control = root / ".agent_control"
        control.mkdir()
        with closing(sqlite3.connect(control / "connected_chats.sqlite3")) as db, db:
            db.execute("CREATE TABLE connected_session_runs(data TEXT)")
            db.execute("INSERT INTO connected_session_runs VALUES(?)", (json.dumps({
                "runId": "proof-run", "taskText": "Finish the UI", "state": "completed",
                "filesChanged": [str(root / "app.py")], "reply": "UI finished", "updatedAt": "2026-10-22T12:01:00Z"}),))
        result = control / "chat_runs/results/turn.json"
        result.parent.mkdir(parents=True)
        with closing(sqlite3.connect(control / "crashproof.sqlite3")) as db, db:
            db.execute("CREATE TABLE conversation_turns(turn_id TEXT,conversation_id TEXT,role TEXT,content TEXT,created_at TEXT)")
            db.executemany("INSERT INTO conversation_turns VALUES(?,?,?,?,?)", [
                ("user-1", "chat-1", "user", "Measure harness", "2026-10-22T12:00:00Z"),
                ("assistant-1", "chat-1", "assistant", "Harness measured", "2026-10-22T12:01:00Z"),
            ])
        result.write_text(json.dumps({"status": "completed", "reply": "Harness measurements recorded", "elapsedMs": 42,
            "compartment": {"windowRef": {"turnId": "assistant-1"}, "history": {"appendedMessages": 2}}}), encoding="utf-8")
        plans = base / "plans"
        plans.mkdir()
        (plans / "one.md").write_text("# UI completion\n## Decisions\nUse renderer.\n## Open items\n- [ ] Verify small screens\nDone when responsive.\n", encoding="utf-8")
        notes = projects / claude_folder(root.resolve()) / "memory"
        notes.mkdir(parents=True)
        (notes / "lesson.md").write_text("# Harness lesson\n## Decision\nMeasure before changing.\n", encoding="utf-8")

        dry = make_backfill(root, home=home, dry_run=True, use_store=False)
        dry.mine(plans)
        dry.export()
        require(not dry.directory.exists(), "dry-run must not create persistent state")
        require(dry.db.execute("SELECT count(*) FROM staged").fetchone()[0] == 9, "all six sources are parsed")
        dry.close()

        backfill = make_backfill(root, home=home, use_store=False)
        backfill.mine(plans)
        backfill.export()
        archive = backfill.archive.read_text(encoding="utf-8")
        rows = [json.loads(line) for line in archive.splitlines()]
        require(credential not in archive and "[REDACTED]" in archive, "all saved text must strip secrets")
        require({r["source"] for r in rows} == {"git", "claude-code", "codex", "neyvia-run", "plan", "note"}, "source coverage")
        require(len(rows) == len({(r["source"], r["source_ref"]) for r in rows}), "one episode per source ref")
        require(all(r["request"] for r in rows), "skip requestless sessions")
        require(all(len(r["request"]) <= 4000 and len(r["summary"]) <= 2000 for r in rows), "bounded text")
        commit_rows = [r for r in rows if r["source"] == "git"]
        require(len(commit_rows) == 2, "all branches, including branch outside current HEAD")
        require(all("render" in r["files"][0]["symbols"] for r in commit_rows), "diff function symbols")
        codex_row = next(r for r in rows if r["source"] == "codex")
        require(codex_row["request"] == "Harness order of magnitude", "ignore startup and deduplicate protocol copies")
        require({r["path"] for r in codex_row["files"]} == {"app.py", "report.md", "widget.ts"}, "patch, orchestrated patch and command paths")
        require(codex_row["commits"] == ["123abcd"], "commit receipt")
        require(codex_row["summary"] == "Harness verified", "final assistant message")
        require(any(r["measurements"] and r["measurements"][0]["value"] == 42 for r in rows), "chat result measurement")
        require(next(r for r in rows if r["source"] == "plan")["open_items"], "plan open sections")
        require(backfill.stats["claude-code"]["malformed_lines"] == 2, "truncated lines are counted and recoverable")
        require(backfill.search("harness order of magnitude")[0]["source"] in ("git", "codex"), "relevant harness history ranks first")
        require("UI" in backfill.search("complete the UI")[0]["title"], "relevant UI history ranks first")
        backfill.close()

        resumed = make_backfill(other, home=home, use_store=False)
        resumed.mine(plans)
        resumed.export()
        require(resumed.archive.read_text(encoding="utf-8") == archive, "cross-worktree rerun is idempotent")
        require(sum(s["staged"] for s in resumed.stats.values()) == 0, "unchanged inputs avoid parsing")
        resumed.close()
        with claude.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps({"type": "assistant", "message": {"role": "assistant", "content": "New final summary"}}) + "\n")
        resumed = make_backfill(root, home=home, use_store=False)
        resumed.mine(plans)
        resumed.export()
        updated = [json.loads(line) for line in resumed.archive.read_text(encoding="utf-8").splitlines()]
        require(len(updated) == len(rows), "growing sessions upsert without duplicate episodes")
        require(any(r["summary"] == "New final summary" for r in updated), "growing session refreshes summary")

        recorded, file_calls = [], []
        def record_episode(root, **row):
            recorded.append(row)
            return "episode-" + str(len(recorded))
        def upsert_episode_files(root, episode_id, files):
            file_calls.append((episode_id, files))
        resumed.store = SimpleNamespace(record_episode=record_episode, upsert_episode_files=upsert_episode_files)
        resumed.deliver()
        resumed.deliver()
        require(len(recorded) == len(rows) == len(file_calls), "store delivery checkpoints prevent duplicate replay")
        resumed.close()
        future = make_backfill(root, home=home, dry_run=True, since="2100-01-01", use_store=False)
        future.mine(plans)
        require(future.db.execute("SELECT count(*) FROM staged").fetchone()[0] == 0, "since skips older episodes")
        future.close()
        require("abc123456789012345" not in scrub("api_key=abc123456789012345"), "generic API-key stripping")
        require("two secret words" not in scrub('password="two secret words"'), "quoted secrets are removed entirely")
        require('disposable_value' not in scrub('OPENAI_API_KEY="disposable_value"'), 'environment-variable credentials')
        require(request_text('<system-reminder>Ephemeral host status</system-reminder>Complete the UI') == 'Complete the UI',
                "a host reminder must not discard the real request after it")
        long_session = projects / claude_folder(root.resolve()) / 'long-session.jsonl'
        jsonl(long_session, [
            {"type": "user", "message": {"role": "user", "content": f"Earlier request {i}"}} for i in range(45)
        ] + [{"type": "user", "message": {"role": "user", "content":
              '<system-reminder>Host context</system-reminder>' + 'Keep the implementation maintainable. ' * 40 + 'Improve harness by an order of magnitude.'}}])
        late = session_episode(long_session, 'claude-code', repository(root)[1], Counter())
        require('order of magnitude' in late['request'] and late['measurements'][0]['value'] == 46,
                'late substantial requests survive long histories and wrappers')
        require("fixture-key-body" not in scrub("-----BEGIN PRIVATE KEY-----\nfixture-key-body\n-----END PRIVATE KEY-----"), "private-key blocks")
        # Delivery failures must leave a retryable checkpoint, not mark success.
        failed = make_backfill(root, home=base / "failed-home", use_store=False)
        failed.accept("note", "retry", "1", lambda: {**rows[0], "source": "note", "source_ref": "retry"})
        def unavailable(**kwargs):
            raise OSError("fixture unavailable")
        failed.store = SimpleNamespace(record_episode=unavailable, upsert_episode_files=upsert_episode_files)
        failed.deliver()
        require(failed.stats["note"]["errors"] == 1 and failed.db.execute("SELECT delivered FROM staged").fetchone()[0] is None,
                "failed store writes remain retryable")
        attempts = 0
        def locked_once(**kwargs):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise sqlite3.OperationalError('database is locked')
            return 'recovered-episode'
        failed.store.record_episode = locked_once
        failed.deliver()
        require(attempts == 2 and failed.db.execute("SELECT delivered FROM staged").fetchone()[0] is not None,
                'contended store delivery retries serially after concurrent writes finish')
        failed.close()
        stats = Counter()
        require(session_episode(unrelated, "codex", repository(root)[1], stats) is None, "external cwd excluded")
        require(connected_episode({"reply": "No request"}, "missing", repository(root)[1]) is None, "requestless result skipped")
        require(connected_episode({"compartment": {"history": {"appendedMessages": 2}}}, "compact", repository(root)[1]) is None,
                "compact history counters are not message arrays")
    return {"track": "T2", "checks": checks, "status": "passed"}


if __name__ == "__main__":
    print(json.dumps(prove_t2_backfill(), sort_keys=True))
