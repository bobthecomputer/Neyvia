"""Plan 40 track proofs; stdlib only, disposable repos and private memory home.

Run: PYTHONPATH=src python -m grant_agent.proofs_task_memory
T2/T3 can add their own functions without changing T1's acceptance journey.
"""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

from .subprocess_utils import hidden_windows_subprocess_kwargs


def _git(root, *args):
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                          encoding="utf-8", check=True, **hidden_windows_subprocess_kwargs()).stdout.strip()


def _wait(broker, run_id):
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        # Terminal state is published before the end hook. Retirement closes that race.
        with broker._lock:
            live = run_id in broker._live
        if not live:
            return broker.store.load(run_id)
        time.sleep(.03)
    import traceback
    import threading
    for thread in threading.enumerate():
        if thread.name == "connected-session-run-" + run_id:
            print("".join(traceback.format_stack(sys._current_frames()[thread.ident])))
    raise AssertionError("Connected run did not retire")


def prove_t1(scratch):
    """Prove run capture, shared worktree identity, redaction and ranked lookups."""
    from . import task_memory as memory
    from .connected_sessions.broker import ConnectedBroker
    from .cue_memory import CueMemoryStore, MemoryContext
    from .proofs_local_session_fixture import LocalTransport

    root = Path(scratch) / "repo"
    root.mkdir()
    _git(root, "init", "-b", "main")
    _git(root, "config", "user.email", "proof@example.invalid")
    _git(root, "config", "user.name", "Task Memory Proof")
    (root / "sample.py").write_text("def target():\n    return 1\n\ndef untouched():\n    return 0\n", encoding="utf-8")
    (root / "gone.py").write_text("def removed():\n    return 1\n", encoding="utf-8")
    (root / "view.tsx").write_text("export const View = () => {\n  return 1;\n};\nexport function Other() {\n  return 0;\n}\n", encoding="utf-8")
    _git(root, "add", ".")
    _git(root, "commit", "-qm", "Initial fixture")
    peer = Path(scratch) / "peer"
    _git(root, "worktree", "add", "-b", "peer", str(peer))
    # Earlier work in a touched file and an unrelated file must stay out of this episode.
    (root / "sample.py").write_text((root / "sample.py").read_text().replace("return 0", "return 9"), encoding="utf-8")
    (root / "earlier.py").write_text("def earlier():\n    return 9\n", encoding="utf-8")

    class Executor(LocalTransport):
        def start_turn(self, session_id, message, options, *, cwd, run_id, emit):
            if "Inspect" in message or "Fail" in message:
                rows = memory.search("capture connected evidence", root=Path(cwd) / ".")
                assert rows and rows[0]["source_ref"] == "t1-first"
                if "Fail" in message:
                    raise RuntimeError("Controlled executor failure")
                return super().start_turn(session_id, message, options, cwd=cwd, run_id=run_id, emit=emit)
            process = subprocess.run([sys.executable, "-I", "-c", "from pathlib import Path; p=Path('sample.py'); p.write_text(p.read_text().replace('return 1', 'return 2'))"],
                                     cwd=cwd, capture_output=True, check=True, **hidden_windows_subprocess_kwargs())
            assert process.returncode == 0
            (root / "view.tsx").write_text((root / "view.tsx").read_text().replace("return 1", "return 2"), encoding="utf-8")
            (root / "gone.py").unlink()
            (root / "fresh.py").write_text("class Fresh:\n    def work(self):\n        return True\n", encoding="utf-8")
            (root / "proof").mkdir()
            (root / "proof" / "receipt.json").write_text('{"ok":true}', encoding="utf-8")
            # Synthetic credential file: the capture must never read or index it.
            (root / "auth.json").write_text('{"token":"fixture-only"}', encoding="utf-8")
            _git(root, "add", "sample.py", "view.tsx", "gone.py", "fresh.py")
            _git(root, "commit", "-qm", "Capture connected evidence")
            emit({"type": "item.added", "item": {"id": "edit-receipt", "kind": "tool", "data": {
                "name": "executor", "category": "command", "status": "ok", "exitCode": 0}}})
            emit({"type": "completion.receipt", "doneStatus": "ok", "outputPaths": [str(root / "proof/receipt.json")],
                  "skillReceipts": {"capture": {"receipt": "proof/receipt.json"}}})
            identity = super().start_turn(session_id, message, options, cwd=cwd, run_id=run_id, emit=emit)
            emit({"type": "item.added", "sessionId": identity, "item": {"id": "final", "kind": "assistant", "data": {"text": "Captured connected evidence."}}})
            emit({"type": "item.delta", "sessionId": identity, "itemId": "final", "textDelta": " Verified symbols."})
            emit({"type": "item.updated", "sessionId": identity, "item": {"id": "final", "kind": "assistant", "data": {"text": "Captured connected evidence. Verified symbols."}}})
            return identity

    home = Path(scratch) / "home"
    # The unrelated product-wide impact warmer need not index this source checkout.
    with patch.object(Path, "home", return_value=home), patch("grant_agent.neyvia_impact.warm"), patch("grant_agent.task_memory_maintenance.schedule"):
        broker = ConnectedBroker(root, adapters={"codex": Executor(root)}, load_defaults=False, autostart=False)
        try:
            broker.new("codex", str(root), "Implement capture connected evidence", "t1-first", memory_owner="fixture-owner")
            run = _wait(broker, "t1-first")
            episode = memory.get_episode(run["taskMemoryEpisode"], root=root)
            assert episode["outcome"] == "done" and episode["intent_kind"]
            assert episode["summary"] == "Captured connected evidence. Verified symbols."
            files = {f["path"]: f for f in episode["files"]}
            assert set(files) == {"sample.py", "view.tsx", "gone.py", "fresh.py", "proof/receipt.json"}, files
            assert files["sample.py"]["symbols"] == ["target"]
            assert files["sample.py"]["lines_added"] == files["sample.py"]["lines_removed"] == 1
            assert files["view.tsx"]["symbols"] == ["View"]
            assert files["gone.py"]["change"] == "deleted" and files["gone.py"]["symbols"] == ["removed"]
            assert files["fresh.py"]["change"] == "added" and files["fresh.py"]["symbols"] == ["Fresh", "Fresh.work"]
            assert episode["commits"] == [_git(root, "rev-parse", "HEAD")]
            assert any(str(m["receipt"]).endswith("receipt.json") for m in episode["measurements"])
            assert memory.database_path(root) == memory.database_path(peer)
            broker.new("codex", str(peer), "Inspect captured task evidence", "t1-peer-run")
            peer_run = _wait(broker, "t1-peer-run")
            assert memory.get_episode(peer_run["taskMemoryEpisode"], root=peer)["files"] == []
            broker.new("codex", str(peer), "Fail after inspecting task evidence", "t1-failed")
            failed = _wait(broker, "t1-failed")
            assert memory.get_episode(failed["taskMemoryEpisode"], root=peer)["outcome"] == "failed"
            # The wall consumes the actual diff-derived file list, including command-only edits.
            context = MemoryContext(root=root, owner="fixture-owner", project_path=root)
            wall = next(row for row in CueMemoryStore(context).snapshot()["memories"] if row["key"] == "Project skeleton")
            assert "Changed: " in wall["content"] and "sample.py" in wall["content"]
            assert "earlier.py" not in wall["content"]
            # Replay an episode: no second row or stale FTS document.
            replay_id = memory.record_episode(root, episode)
            assert replay_id == episode["id"]
            assert len([e for e in memory.search("capture connected evidence", root=root) if e["id"] == replay_id]) == 1
            # Raw DB and FTS must contain no credential values, including nested JSON.
            secrets = ["sk-fixtureSensitive123456789", "bearerFixtureValue", "passwordFixtureValue", "nestedFixtureValue"]
            private = memory.record_episode(root, source="note", source_ref="redaction", request="token=" + secrets[0],
                summary="Authorization: Bearer " + secrets[1] + ' password="' + secrets[2] + '"',
                decisions=[{"api_key": secrets[3]}], measurements=[{"name": "x", "value": "password=" + secrets[2]}],
                open_items=["token=" + secrets[1]], done_means="password=" + secrets[2],
                commits=["sk-fixtureSensitive123456789"])
            with closing(sqlite3.connect(memory.database_path(root))) as db, db:
                dump = "\n".join(db.iterdump())
                count = db.execute("SELECT count(*) FROM episodes WHERE source='neyvia-run'").fetchone()[0]
                assert count == 3
            assert all(s not in dump for s in secrets)
            assert memory.get_episode(private, root=root)["decisions"] == [{"api_key": "[REDACTED]"}]
            # Real FTS paths/symbols, bounded fields, boosts, updates and literal query parsing.
            ranked = memory.record_episode(root, source="note", source_ref="ranked", request="continuation orbit " * 400,
                                           intent_kind="diagnosis", files=[{"path": "engine/coach.py", "symbols": ["orbit_assess"]}])
            other = memory.record_episode(root, source="note", source_ref="other", request="continuation orbit", intent_kind="writing")
            assert len(memory.get_episode(ranked, root=root)["request"]) == 4000
            assert memory.search("continuation", intent_kind="writing", root=root)[0]["id"] == other
            assert memory.search("continuation", paths=["engine"], root=root)[0]["id"] == ranked
            assert memory.search('" OR (orbit) -- *', root=root)
            assert memory.search("!!!", root=root) == []
            assert memory.search("orbit_assess", root=root)[0]["id"] == ranked
            memory.upsert_episode_files(ranked, [{"path": "engine/coach.py", "symbols": ["replacement_symbol"]}], root=root)
            assert memory.search("replacement_symbol", root=root)[0]["id"] == ranked
            assert not memory.search("assess", root=root)
            try:
                memory.upsert_episode_files(ranked, [{"path": "../escape"}], root=root)
                raise AssertionError("Unsafe path accepted")
            except ValueError:
                pass
            # Existing code-map tables survive reopening/migrations.
            with closing(sqlite3.connect(memory.database_path(root))) as db, db:
                db.execute("CREATE TABLE symbols(proof TEXT)")
                db.execute("INSERT INTO symbols VALUES('keeper')")
            memory.get_episode(ranked, root=root)
            with closing(sqlite3.connect(memory.database_path(root))) as db, db:
                assert db.execute("SELECT proof FROM symbols").fetchone()[0] == "keeper"
            assert memory.file_change("empty.py", "", "def added():\n    return 1\n")["change"] == "modified"
            assert memory.file_change("multiline.js", "function multi()\n{\n  return 1;\n}\n", "function multi()\n{\n  return 2;\n}\n")["symbols"] == ["multi"]
            assert memory.file_change("exports.ts", "export const version = 1;\n", "export const version = 2;\n")["symbols"] == ["version"]
            return {"track": "T1", "connected_runs": count, "worktrees": 2, "first_episode_files": len(files),
                    "symbols": sorted({s for f in files.values() for s in f["symbols"]}),
                    "commits": len(episode["commits"]), "measurements": len(episode["measurements"]),
                    "checks": "connected capture, peer recall, failure, dirty exclusion, wall, replay, secrets, FTS, boosts, schema coexistence: PASS"}
        finally:
            broker.close()


def _prove_distillation_race(root, directory, model):
    from . import task_memory as memory
    from . import task_memory_distill as distiller
    identity = memory.record_episode(root, source='codex', source_ref='concurrent-source', places=['openai'],
                                     request='Harness continuation', summary='Old evidence')

    def racing_model(*args):
        response = model(*args)
        memory.record_episode(root, source='codex', source_ref='concurrent-source', summary='New final evidence')
        return response

    with patch.object(distiller, 'json_call', side_effect=racing_model):
        result = distiller.distill(root, directory=directory, batch_size=20)
    assert result['deferred'] == 1 and result['remaining'] == 1
    assert memory.get_episode(identity, root=root)['summary'] == 'New final evidence'
    with memory._read_database(root) as db:
        assert not db.execute('SELECT 1 FROM task_distillations WHERE episode_id=?', (identity,)).fetchone()


def _prove_topic_locations(root):
    from . import task_memory as memory
    from .task_briefing import briefing, relevant_episodes, _literal_keys
    from .code_map import CodeMap
    (root / 'docs/research').mkdir(parents=True)
    (root / 'docs/research/ledger.md').write_text('# Research ledger\n', encoding='utf-8')
    memory.record_episode(root, source='note', source_ref='research-doc', title='LAYA reproducible research methods',
                          request='LAYA research methods', summary='Record methods, models, repetitions, uncertainty and costs.',
                          files=[{'path': 'docs/research/ledger.md', 'symbols': []}])
    assert 'docs/research/ledger.md: [document, line 1]' in briefing('LAYA reproducible research methods and costs', root=root)
    misleading = memory.record_episode(root, source='note', source_ref='wrong-topic', title='Task memory implementation',
                                        summary='Capture episodes in SQLite.', request='Complete UI release candidates',
                                        decisions=['Keep UI consistent and preserve release boundaries.'])
    assert misleading not in [r['id'] for r in relevant_episodes('Finish the frontend UI across workspace modes', root=root)]
    assert _literal_keys('one: fn({hidden: 1}), two: "comma, hidden: 2", ...dynamic(), three: () => ({inner: 1})') == ['one', 'two', 'three']
    (root / 'web/src').mkdir(parents=True)
    (root / 'web/src/App.jsx').write_text('const MODES = { agent: View, settings: View };\nexport function App() { return null; }\n', encoding='utf-8')
    CodeMap(root).refresh()
    memory.record_episode(root, source='note', source_ref='ui-routes', title='UI workspace modes',
                          request='Finish the UI workspace modes', summary='Agent and settings layouts need verification.',
                          files=[{'path': 'web/src/App.jsx', 'symbols': ['App']}])
    section = briefing('Finish the UI workspace modes', root=root)
    assert 'MODES@1' in section and 'agent, settings' in section and 'Suggested current gate (not past proof)' in section
    memory.record_episode(root, source='note', source_ref='film-ref', title='Rebuild rejected film',
                          request='Finish the trailer film', summary='Saved D:/outputs/historical-film.mp4; new cut remains unverified.')
    section = briefing('Finish the trailer film', root=root)
    assert 'Source artifact refs (unverified)' in section and 'historical-film.mp4' in section


def prove_t4b(scratch):
    """Prove paraphrased recall, unrelated empty results, moved/deleted symbols, source-hash caching and replay."""
    from unittest.mock import patch
    from . import task_memory as memory
    from . import task_memory_distill as distiller
    from .task_briefing import briefing, relevant_episodes
    from .code_map import CodeMap
    from .cl.tokens import count_tokens
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    from .task_memory_backfill import session_episode
    from collections import Counter

    base = Path(scratch) / 't4b'
    root, home = base / 'repo', base / 'home'
    root.mkdir(parents=True)
    home.mkdir()
    subprocess.run(['git', 'init', str(root)], check=True, capture_output=True,
                   **hidden_windows_subprocess_kwargs())
    from .ui_command_bus import UICommandBus
    UICommandBus(root)  # the saved settings, which decide what may be sent
    (root / 'src').mkdir()
    (root / 'src/coach.py').write_text('def continuation():\n    return True\n', encoding='utf-8')
    subprocess.run(['git', '-C', str(root), 'add', '.'], check=True, capture_output=True,
                   **hidden_windows_subprocess_kwargs())
    subprocess.run(['git', '-C', str(root), '-c', 'user.name=Proof', '-c', 'user.email=proof@example.invalid',
                    'commit', '-m', 'Fixture'], check=True, capture_output=True,
                   **hidden_windows_subprocess_kwargs())
    calls = []
    plan = dict(id='bounded-plan', source='plan', title='Long plan', outcome='unknown', request='Long plan',
                summary='intro ' * 400, decisions=['section ' + str(i) + ' detail ' * 100 for i in range(30)],
                open_items=['last-track acceptance'], done_means='Prove the final track.',
                files=[{'path': 'src/coach.py', 'symbols': ['continuation']}])
    bounded = distiller.bounded_input(plan)
    assert bounded['files'] and 'last-track acceptance' in bounded['sections'] and len(json.dumps(bounded, ensure_ascii=False)) <= 6000
    transcript = base / 'topics.jsonl'
    transcript.write_text('\n'.join(json.dumps(r) for r in [
        {'type': 'session_meta', 'payload': {'cwd': str(root)}},
        *[{'type': 'response_item', 'payload': {'role': role, 'phase': 'final_answer' if role == 'assistant' else 'user',
            'content': [{'type': 'output_text' if role == 'assistant' else 'input_text', 'text': text}]}}
          for role, text in [
              ('user', 'Repair harness continuation and benchmark observed completion across all repository tasks.'),
              ('assistant', 'Continuation verified.'),
              ('user', 'Keep coach measurements and inspect retries.'), ('assistant', 'Retry verified.'),
              ('user', 'Next, complete the UI.'),
              ('assistant', 'Frontend verified.')]]
    ]), encoding='utf-8')
    parts = session_episode(transcript, 'codex', [root], Counter(), split=True)
    assert len(parts) == 2 and parts[0]['summary'] == 'Retry verified.' and parts[1]['summary'] == 'Frontend verified.'
    with patch.object(Path, 'home', return_value=home), patch('grant_agent.task_memory_maintenance.schedule'):
        for i in range(20):
            memory.record_episode(root, source='codex', source_ref=str(i), request='Repair harness continuation', places=['openai'],
                                  summary='Verified continuation. Keep observer ownership. Retry still pending.',
                                  finished_at='2026-10-22T12:00:00Z',
                                  files=[{'path': 'src/coach.py', 'symbols': ['continuation', 'vanished']}])
        memory.record_episode(root, source='claude-code', source_ref='hook', request='Stop hook feedback: continue')
        memory.record_episode(root, source='note', source_ref='MEMORY.md', request='Raw memory index')

        def model(prompt, schema, selected_model, directory):
            assert selected_model == 'gpt-6-astra'
            inputs = json.loads(prompt.split('\n', 1)[1])
            assert set(schema['properties']['episodes']['required']) == {row['id'] for row in inputs}
            assert all(len(json.dumps(row, ensure_ascii=False)) <= 6000 for row in inputs)
            calls.append(len(inputs))
            results = []
            for row in inputs:
                results.append(dict(id=row['id'], title='Harness continuation ' + row['id'][:5],
                                    summary='Verified continuation; retry pending.', decisions=['Keep observer ownership'],
                                    done_means='Observed continuation and retry pass.', open_items=['Verify retry'],
                                    outcome='partial', outcome_evidence='Retry still pending.', skip=False,
                                    files=[{'path': 'src/coach.py', 'symbols': ['continuation', 'vanished']},
                                           {'path': 'invented.py', 'symbols': ['invented']}],
                                    measurements=[{'name': 'reads', 'value': '2', 'unit': 'files', 'receipt': 'proof/reads.json'}]))
            return {'episodes': {r['id']: {k: v for k, v in r.items() if k != 'id'} for r in results}}, {'directory': 'fixture-only', 'seconds': 0,
                                           'usage': {'input_tokens': 0, 'output_tokens': 0}}

        with patch.object(distiller, 'json_call', side_effect=model):
            first = distiller.distill(root, directory=base / 'receipts', batch_size=20)
            with memory._read_database(root) as db:
                state = db.execute('SELECT * FROM task_distillations WHERE skip=0 LIMIT 1').fetchone()
                cached = db.execute('SELECT result_json FROM task_distillation_cache WHERE source_hash=?', (state['source_hash'],)).fetchone()
                raw, result = json.loads(state['raw_json']), json.loads(cached[0])
            assert distiller._apply(root, raw, result, 'fixture-revised-input-version', 'fixture-only')
            again = distiller.distill(root, directory=base / 'receipts', batch_size=20)
            assert calls == [20] and first['distilled'] == 20 and again['distilled'] == 0
            assert first['skipped'] == 2 and again['cached'] == 22
            recalled = memory.search('harness continuation', root=root)
            assert recalled and all(r['outcome'] == 'partial' for r in recalled)
            assert all(not any(f['path'] == 'invented.py' for f in r['files']) for r in recalled)
            original = memory.get_episode(recalled[0]['id'], root=root)
            memory.record_episode(root, source='codex', source_ref=original['source_ref'],
                                  request='Repair harness continuation', summary='Verified continuation. Keep observer ownership. Retry still pending.',
                                  title='Repair harness continuation', decisions=[], done_means='', open_items=[], outcome='unknown',
                                  measurements=[], files=[{'path': 'src/coach.py', 'symbols': ['continuation', 'vanished']}])
            replay = distiller.distill(root, directory=base / 'receipts', batch_size=20)
            assert replay['distilled'] == 0 and calls == [20]
        assert not relevant_episodes('ui', root=root) and not relevant_episodes('harness', root=root)
        assert relevant_episodes('Boost coach recovery from completed work', root=root)
        assert not briefing('bake sourdough bread', root=root)
        CodeMap(root).refresh()
        for budget in (1, 80, 200, 900):
            section = briefing('harness continuation', root=root, budget_tokens=budget)
            assert count_tokens(section) <= budget
        section = briefing('harness continuation', root=root)
        assert 'continuation@1' in section and 'vanished@' not in section
        assert 'reads 2 files' in section and '\\"name\\"' not in section
        (root / 'src/coach.py').write_text('\n\ndef continuation():\n    return True\n', encoding='utf-8')
        moved = briefing('harness continuation', root=root)
        assert 'continuation@3' in moved and 'continuation@1' not in moved
        failed = memory.record_episode(root, source='codex', source_ref='failed-model', places=['openai'],
                                       request='Harness continuation retry', summary='New evidence')
        with patch.object(distiller, 'json_call', side_effect=RuntimeError('Fixture failure')):
            try:
                distiller.distill(root, directory=base / 'receipts', batch_size=20)
                raise AssertionError('Model failure was hidden')
            except RuntimeError:
                pass
        assert memory.get_episode(failed, root=root)['summary'] == 'New evidence'
        sha = _git(root, 'rev-parse', 'HEAD')
        memory.record_episode(root, source='codex', source_ref=original['source_ref'], commits=[sha])
        receipt_id = memory.record_episode(root, source='git', source_ref=sha, commits=[sha],
                                           request='Harness continuation receipt',
                                           files=[{'path': 'src/coach.py', 'symbols': ['continuation']}])
        assert distiller.link_episodes(root) == 1
        with memory._read_database(root) as db:
            link = db.execute('SELECT episode_id FROM task_episode_links WHERE member_id=?', (receipt_id,)).fetchone()
            assert link[0] == original['id']
        assert receipt_id not in [r['id'] for r in memory.search('harness continuation receipt', root=root)]
        _prove_distillation_race(root, base / 'receipts', model)
        _prove_topic_locations(root)
        _prove_ui_acceptance(root)
    return {'track': 'T4b', 'checks': 'session topics, bounded batches, evidence, noise, cache, import replay, no fabricated paths, '
            'generic floor, compact measurements, current symbols, budgets, visible model failure, commit grouping, newer-source race: PASS'}


def _prove_ui_acceptance(root):
    from . import task_memory as memory
    from .task_briefing import relevant_episodes
    acceptance = memory.record_episode(root, source='plan', source_ref='ui-delivery-plan', title='Frontend workspace delivery plan',
        summary='Restore editable workspace modes.', done_means='Start, edit, save and resume in the running workspace.',
        open_items=['Verify the editable workflow.'], finished_at='2026-10-01T00:00:00Z')
    for i in range(6):
        memory.record_episode(root, source='note', source_ref='ui-audit-' + str(i), title='Frontend workspace mode audit ' + str(i),
            summary='Found missing UI workspace modes and thin frontend layouts.', finished_at='2026-10-22T00:00:00Z')
    assert acceptance in [r['id'] for r in relevant_episodes('Finish all frontend workspace modes', root=root)[:4]]
    production = memory.record_episode(root, source='note', source_ref='not-observation', title='Finish game-art cleanup tools',
        request='LAYA local visual observation', summary='LAYA inspected visual frames and game sprites with receipts.')
    sensor = memory.record_episode(root, source='note', source_ref='observation', title='LAYA observation receipts',
        summary='Capture local visual frames with current attribution and perception receipts.')
    found = [r['id'] for r in memory.search('LAYA local visual observation receipts', root=root)]
    assert production not in found and sensor in found


def main():
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="neyvia-task-memory-") as scratch:
        result = prove_t1(scratch)
        result['T4b'] = prove_t4b(scratch)
        result["seconds"] = round(time.monotonic() - started, 3)
        print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
