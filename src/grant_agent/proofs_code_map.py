"""Plan 40 proofs. Each parallel track owns its own function; no test framework.

Run: PYTHONPATH=src python -m grant_agent.proofs_task_memory
T3 fixtures are disposable, contain no chat history, and never use the live tree.
"""
from __future__ import annotations

import json
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile

from .subprocess_utils import hidden_windows_subprocess_kwargs


def prove_t3_code_map() -> dict:
    from .code_map import CodeMap, extract_symbols, repository_identity

    checks = []

    def check(condition, message):
        if not condition:
            raise AssertionError(message)
        checks.append(message)

    def git(root, *args):
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True,
                                encoding="utf-8", timeout=15,
                                **hidden_windows_subprocess_kwargs())
        if result.returncode:
            raise RuntimeError("Fixture git command failed")
        return result.stdout.strip()

    with tempfile.TemporaryDirectory(prefix="neyvia-task-memory-t3-") as temp:
        scratch = Path(temp)
        root = scratch / "repo"
        root.mkdir()
        git(root, "init", "-q")
        git(root, "config", "user.name", "Task memory proof")
        git(root, "config", "user.email", "proof@localhost")
        git(root, "config", "core.autocrlf", "false")
        python = root / "coach.py"
        python.write_text('class Coach:\n    """Coach continuation."""\n    @decorate\n    async def assess(self, request: str, token="private-default") -> bool:\n        """Check continuation; password=private-doc."""\n        def nested():\n            return True\n        return nested()\n\ndef continuation():\n    return 1\n', encoding="utf-8")
        ts = ('// function fakeComment() {}\n'
              'const literal = "function fakeString() {}";\n'
              'const template = `class FakeTemplate { method() {} }`;\n'
              'const regex = /function fakeRegex\\(\\) {}/;\n'
              'export async function assess<T>(value: T): Promise<T> {\n  return value;\n}\n'
              'export const continuation = <T,>(\n value: T,\n fallback = () => ({ok: true})\n): T => {\n return value;\n};\n'
              'export class Coach {\n public async assess(value: string): Promise<string> {\n  return value;\n }\n}\n'
              'export const expression = (value: number) => (\n value + 1\n);\n')
        (root / "coach.tsx").write_text(ts, encoding="utf-8")
        (root / "manual.cl").write_text('P continue-task(request:str):result=neyvia.coach.assess(request:request)\nA coach.assess(request:str) -> result\n', encoding="utf-8")
        (root / "credentials.py").write_text('raise RuntimeError("must not read")', encoding="utf-8")
        (root / "empty").mkdir()
        git(root, "add", ".")
        git(root, "commit", "-qm", "Fixture source")
        db_path = scratch / "memory.sqlite3"
        index = CodeMap(root, db_path=db_path)
        full = index.refresh(force=True)
        check(full["files"] == 3 and not full["errors"], "Python, TSX and CL indexed; credential file excluded")
        locations = index.where("assess")
        check({s["name"] for s in locations} == {"Coach.assess", "assess", "coach.assess"} and len(locations) == 4,
              "Exact leaf lookup returns Python, TS and CL symbols")
        py = next(s for s in locations if s["path"] == "coach.py")
        check(py["line_start"] == 3 and py["line_end"] == 8 and "async def assess" in py["signature"],
              "Python decorators, async signatures and end lines retained")
        check(index.where("Coach.assess.nested")[0]["line_start"] == 6, "Nested Python qualified symbols")
        check(index.where("continuation")[1]["line_end"] == 13, "Multiline generic TS arrow has full body range")
        check(index.where("expression")[0]["line_end"] == 21, "Multiline expression arrow has full range")
        check(not any(index.where(name) for name in ("fakeComment", "fakeString", "FakeTemplate", "fakeRegex")),
              "Comments, strings, templates and regexes do not create symbols")
        quotes = extract_symbols("quotes.js", 'const regex = /"/; const literal = "function fakeAfter() {}"; export const realAfter = () => {};')
        check(any(s["name"] == "realAfter" for s in quotes) and not any(s["name"] == "fakeAfter" for s in quotes),
              "Quotes inside regexes cannot consume later strings or declarations")
        typed = extract_symbols("edge.ts", '/** Return a shape. */\nexport function shape(): {ok:boolean} {\n return {ok:true};\n}\nclass Coach {\n assess(): Promise<{ok:boolean}> {\n const obj = {nested() {return 1;}};\n return Promise.resolve({ok:true});\n }\n}\n')
        check(typed[0]["line_end"] == 4 and typed[0]["doc"] == "Return a shape." and
              next(s for s in typed if s["name"] == "Coach.assess")["line_end"] == 9 and
              not any(s["name"] == "Coach.nested" for s in typed),
              "TS object return types, JSDoc and direct method ownership")
        fields = extract_symbols("field.ts", 'class Coach {\n readonly continuation = (x: number) => {\n return x;\n };\n}\n')
        check(next(s for s in fields if s["name"] == "Coach.continuation")["line_start"] == 2,
              "Class arrow fields have qualified names and exact declaration lines")
        check(index.where("continue-task")[0]["kind"] == "procedure" and index.where("coach.assess")[0]["kind"] == "action",
              "CL procedure and action names retain locations")
        check(index.find_symbols("coach continuation")[0]["path"] in {"coach.py", "coach.tsx"}, "Ranked FTS search")
        with closing(sqlite3.connect(db_path)) as db, db:
            check(not any(secret in str(db.execute("SELECT signature,doc FROM symbols").fetchall())
                          for secret in ("private-default", "private-doc")), "Defaults and credential assignments never stored")
            db.execute("CREATE TABLE episode_files(episode_id INTEGER,path TEXT,symbols TEXT)")
            db.executemany("INSERT INTO episode_files VALUES(?,?,?)", [(7, "coach.py", '["assess"]'),
                                                                    (8, "coach.py", '["continuation"]')])
        check(index.where("Coach.assess")[0]["episode_ids"] == [7], "Episode links match path and touched symbol")
        unchanged = index.refresh()
        check(unchanged["indexed"] == unchanged["reused"] == 0, "Unchanged refresh parses and reads zero files")
        before = python.stat()
        python.write_text(python.read_text(encoding="utf-8").replace("continuation", "changed_name"), encoding="utf-8")
        os.utime(python, ns=(before.st_atime_ns, before.st_mtime_ns + 1_000_000_000))
        check(not index.where("continuation") or all(s["path"] != "coach.py" for s in index.where("continuation")),
              "Mtime change refreshes working edits even when size is unchanged")
        check(python.stat().st_size == before.st_size and index.where("changed_name")[0]["path"] == "coach.py",
              "Renamed symbol replaces stale row")
        (root / "new.js").write_text('export const fresh = (x) => { return x; };', encoding="utf-8")
        check(index.where("fresh")[0]["path"] == "new.js", "Untracked source indexed on lookup")
        (root / "new.js").unlink()
        check(not index.where("fresh"), "Deleted source removes symbols and FTS entries")
        (root / "empty" / "first.js").write_text("export function first() {}", encoding="utf-8")
        check(index.where("first")[0]["path"] == "empty/first.js", "Cached paths discover a first file in an empty directory")
        (root / ".gitignore").write_text("ignored.py\n", encoding="utf-8")
        (root / "ignored.py").write_text("def ignored():\n    pass\n", encoding="utf-8")
        check(not index.where("ignored"), "Git ignore rules honored for untracked source")
        (root / ".gitignore").write_text("# allowed now\n", encoding="utf-8")
        check(index.where("ignored")[0]["path"] == "ignored.py", "Ignore-file edits invalidate cached source paths")
        python.write_text("def broken(:\n", encoding="utf-8")
        check(not any(s["path"] == "coach.py" for s in index.where("assess")) and index.last_refresh["errors"],
              "Syntax failure removes stale locations and reports bounded error")
        git(root, "checkout", "--", "coach.py")
        check(index.where("Coach.assess")[0]["path"] == "coach.py", "Repaired syntax automatically reindexed")
        peer = scratch / "peer"
        git(root, "worktree", "add", "-q", "--detach", str(peer))
        try:
            other = CodeMap(peer, db_path=db_path)
            check(other.repo_id == index.repo_id and repository_identity(root)[2] == repository_identity(peer)[2],
                  "Worktrees share repo identity and default database path")
            (peer / "coach.py").write_text("def peer_only():\n    return 1\n", encoding="utf-8")
            check(other.where("peer_only") and all(s["path"] != "coach.py" for s in other.where("Coach.assess")),
                  "Peer dirty worktree has its own fresh locations")
            check(index.where("Coach.assess")[0]["path"] == "coach.py" and not index.where("peer_only"),
                  "Switching callers reconciles shared index instead of leaking peer symbols")
            with ThreadPoolExecutor(max_workers=2) as pool:
                own = pool.submit(index.where, "Coach.assess")
                peer_result = pool.submit(other.where, "peer_only")
                check(any(s["path"] == "coach.py" for s in own.result()) and peer_result.result(),
                      "Concurrent worktree lookups query their own atomic refreshed snapshot")
            git(peer, "add", "coach.py")
            git(peer, "commit", "-qm", "Peer change")
            check(other.where("peer_only")[0]["head_commit"] == git(peer, "rev-parse", "HEAD"), "HEAD changes update symbol provenance")
        finally:
            git(root, "worktree", "remove", "--force", str(peer))
        # Secret-shaped docs are sanitized even without T1 installed.
        secret = "sk-" + "z" * 24
        cleaned = extract_symbols("safe.py", f'def safe():\n    """Bearer {secret}"""\n    pass\n')
        check(secret not in str(cleaned), "Bearer/key redaction independent of T1")
        fixture = {"full": full, "unchanged": unchanged}

    # Real checkout performance and named plan-40 retrieval gates. Store stays local.
    real = CodeMap(Path(__file__).resolve().parents[2])
    full = real.refresh(force=True)
    incremental = real.refresh()
    coach = real.find_symbols("coach continuation", 5)
    assess = real.where("assess")
    check(full["seconds"] < 60, f'Real full index under 60 seconds ({full["seconds"]}s)')
    check(incremental["seconds"] < 2 and incremental["indexed"] == 0,
          f'Real unchanged refresh under 2 seconds ({incremental["seconds"]}s)')
    check(any(s["path"] == "src/grant_agent/opencode_coach.py" and s["name"] == "continuation" for s in coach),
          "Real coach continuation search finds the implementation in top five")
    check(any(s["path"] == "src/grant_agent/opencode_coach.py" and s["line_start"] == 153 for s in assess),
          "Real where(assess) returns opencode_coach.py:153")
    return {"ok": True, "track": "T3", "checks": checks, "fixture": fixture,
            "full": full, "incremental": incremental,
            "coach_continuation": [s["location"] for s in coach], "assess": [s["location"] for s in assess]}


if __name__ == "__main__":
    print(json.dumps(prove_t3_code_map(), indent=2))
