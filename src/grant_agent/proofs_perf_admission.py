"""Admission contracts run real stores; latency acceptance reads real preview streams."""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

from .state_recovery import database_address

SAFETY = 'perf.admission.fresh-memory'
INDEX = 'perf.admission.indexed-fts'
LATENCY = 'perf.admission.real-send-budget'
FOLDER = 'perf.admission.non-repo-scope'


def check_folder_scopes(root: Path):
    """Real project-less homes retain private cues and searchable folder history."""
    from . import task_memory
    from .connected_sessions.projectless import home
    from .cue_memory import CueMemoryStore, MemoryContext
    from .memory_recall import recall, prompt_situation
    root = Path(root).resolve()
    assert Path(os.environ['NEYVIA_TASK_MEMORY_ROOT']).resolve().is_relative_to(root)
    request = 'folder-scope-' + uuid.uuid4().hex
    folder = Path(home(root, 'neyvia', request))
    other = Path(home(root, 'neyvia', request + '-other'))
    assert not (folder / '.git').exists()
    context = MemoryContext(root, request, folder, source_id=request,
                            source_kind='user', explicit_write=True, provider_export_authorized=True,
                            channel='provider')
    identity, repository = task_memory.scope_identity(folder)
    assert not repository and identity == context.project
    assert task_memory.database_path(folder) != task_memory.database_path(other)
    store = CueMemoryStore(context)
    saved = store.mutate('remember', {'requestId': request, 'key': 'Folder admission preference',
        'content': 'Retain this private folder memory', 'kind': 'preference',
        'cues': {'intent': ['admission']}, 'exportPolicy': 'provider'})
    episode = task_memory.record_episode(folder, source='note', source_ref=request,
        title='Folder admission memory', request='folder admission',
        summary='Durable folder admission history', outcome='done')
    assert any(row['id'] == episode for row in task_memory.search('folder admission', root=folder))
    assert not task_memory.search('folder admission', root=other)
    packet = recall(context, prompt_situation('folder admission', app='neyvia'),
                    destination='provider', advisory_budget_ms=25, laya=False)
    assert saved['memory']['id'] in {row['id'] for row in packet['selected']}
    reopened = CueMemoryStore(context).inspect(saved['memory']['id'])
    assert reopened['content'] == 'Retain this private folder memory'
    checkout = root / 'project'
    assert task_memory.scope_identity(checkout) == (task_memory.repo_identity(checkout)[1], True)
    assert task_memory.database_path(checkout).name == task_memory.repo_identity(checkout)[1] + '.sqlite3'
    return {'ok': True, 'contracts': [FOLDER], 'nonRepoCueRetained': True,
            'folderHistoryIsolated': True, 'repositoryIdentityPreserved': True}


def check_stores(root: Path):
    """Exercise production recall, correction, binding and search on seeded copies."""
    from . import task_memory
    from .cue_memory import CueMemoryStore, MemoryContext, MemoryRefusal, private_sessions
    from .memory_recall import recall, prepare_recall, prompt_situation
    from .neyvia_conversations import NeyviaConversationStore
    root = Path(root).resolve()
    project = root / 'project'
    memory_root = Path(os.environ['NEYVIA_TASK_MEMORY_ROOT']).resolve()
    assert memory_root.is_relative_to(root), 'Use isolated memory copies'
    assert project.is_dir() and (project / '.git').is_dir(), 'Seed an isolated project'
    context = MemoryContext(root, 'perf-admission-contract-' + uuid.uuid4().hex, project, source_id=uuid.uuid4().hex,
                            source_kind='user', explicit_write=True, provider_export_authorized=True,
                            channel='provider')
    store = CueMemoryStore(context)
    key = 'Admission contract ' + uuid.uuid4().hex
    saved = store.mutate('remember', {'requestId': key, 'key': key, 'content': 'Original scoped preference',
        'kind': 'preference', 'cues': {'intent': ['admission']}, 'exportPolicy': 'provider'})
    local = store.mutate('remember', {'requestId': key + '-local', 'key': key + '-local',
        'content': 'Local private admission preference', 'kind': 'preference',
        'cues': {'intent': ['admission']}, 'exportPolicy': 'local'})
    message = 'admission broker memory conversation latency'
    prepare_recall(context, message, app='neyvia', laya=False)['ready'].wait(2)
    started = time.perf_counter()
    feedback_writes = []
    packet = recall(context, prompt_situation(message, app='neyvia'), destination='provider',
                    advisory_budget_ms=25, laya=False, feedback_submit=feedback_writes.append)
    elapsed = (time.perf_counter() - started) * 1000
    assert saved['memory']['id'] in {r['id'] for r in packet['selected']}, 'Explicit cue disappeared'
    assert local['memory']['id'] not in {r['id'] for r in packet['selected']}, 'Local-only cue reached provider'
    assert feedback_writes, 'Deferred feedback persistence disappeared'
    decision = feedback_writes.pop()()
    from .learning_results import database
    with database(project) as db:
        assert db.execute('SELECT 1 FROM decisions WHERE id=?', (decision,)).fetchone(), 'Feedback receipt not durable'
    session = 'perf-admission-' + uuid.uuid4().hex
    binding = store.prepare_sessions([session, 'pending:' + session], packet['generation'], given=packet['given'])
    binding.result(timeout=5)
    assert session in private_sessions(root, 'another-owner'), 'Account fence not durable'
    current = store.inspect(saved['memory']['id'])
    store.mutate('correct', {'requestId': key + '-correct', 'id': current['id'],
        'expectedRevision': current['revision'], 'key': key, 'content': 'Corrected scoped preference',
        'kind': 'preference', 'cues': {'intent': ['admission']}, 'exportPolicy': 'provider'})
    assert not store.session_valid(session), 'Correction failed to revoke the old chat'
    try:
        store.prepare_sessions([session + '-stale'], packet['generation'], given=packet['given']).result(timeout=5)
    except MemoryRefusal as exc:
        assert exc.code == 'memory_context_revoked'
    else:
        raise AssertionError('Stale prepared generation was admitted')
    updated = recall(context, prompt_situation(message, app='neyvia'), destination='provider',
                     advisory_budget_ms=25, laya=False)
    assert 'Corrected scoped preference' in updated['section']
    assert 'Original scoped preference' not in updated['section']
    foreign = recall(replace(context, owner='different-owner'), prompt_situation(message, app='neyvia'),
                     destination='provider', advisory_budget_ms=25, laya=False)
    assert key not in foreign['section'], 'Prepared recall crossed account scope'
    with task_memory.search_budget(0):
        # An expired budget ranks only the first best rows (8 Dec: it used to raise, and a busy service then lost
        # every brief); it neither raises nor ranks the whole candidate set.
        assert len(task_memory.search(message, root=project, limit=100)) <= task_memory._ALWAYS_RANKED,             'Expired task-search budget was ignored'
    conversations = NeyviaConversationStore(root)
    created = conversations.create_conversation(title='Admission lookup ' + key)
    cid = created['conversationId']
    with conversations._connection() as db:
        before = db.execute('SELECT count(*) FROM conversation_search_fts WHERE source_id=?', (cid,)).fetchone()[0]
        plan = db.execute('EXPLAIN QUERY PLAN SELECT fts_rowid FROM conversation_search_sources WHERE source_id=?', (cid,)).fetchall()
        assert any('idx_conversation_search_source' in row[3] for row in plan)
        db.execute('BEGIN IMMEDIATE')
        conversations._index_row(db, cid, cid, 'conversation', 'Replacement ' + key, '', '')
        db.commit()
        after = db.execute('SELECT count(*) FROM conversation_search_fts WHERE source_id=?', (cid,)).fetchone()[0]
        assert before == after == 1, 'Replacement duplicated or lost the FTS document'
    hits = conversations.search('Replacement ' + key)['results']
    assert any(row.get('matchedSourceId') == cid for row in hits), 'Replaced title is not searchable'
    return {'ok': True, 'contracts': [SAFETY, INDEX], 'recallMs': round(elapsed, 3),
            'revocationRefused': True, 'accountFenceDurable': True, 'preparedOwnerIsolated': True}


def check_journey(root: Path):
    """No stream timestamps means no latency claim, even if store checks pass."""
    root = Path(root).resolve()
    evidence = json.loads((root / 'admission-journey.json').read_text(encoding='utf-8'))
    assert evidence['port'] != 47881 and evidence['port'] != 48297
    assert evidence['seedConversationBytes'] >= 100_000_000
    assert evidence['seedTaskBytes'] >= 10_000_000
    assert (root / '.agent_control/crashproof.sqlite3').stat().st_size >= 100_000_000
    assert any(path.stat().st_size >= 10_000_000 for path in (root / 'memory').glob('*.sqlite3'))
    assert evidence['turns'], 'No real HTTP Send turns'
    timings = []
    for turn in evidence['turns']:
        with sqlite3.connect(database_address(root / '.agent_control/connected_chats.sqlite3'), uri=True) as db:
            saved = db.execute('SELECT data FROM connected_session_runs WHERE run_id=?', (turn['requestId'],)).fetchone()
        assert saved, 'No durable broker admission for the measured Send'
        run = json.loads(saved[0])
        assert run['state'] == 'completed', 'The measured turn did not complete'
        assert run['model'] == 'neyvia-agent|opencode-go|deepseek-v4.1-flash'
        rows = []
        for value in turn['streams']:
            path = Path(value).resolve()
            assert path.is_relative_to(root) and path.is_file()
            rows += [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        assert any(row.get('kind') == 'runtime.answer_delta' and row.get('message') for row in rows)
        worker = next(row for row in rows if row.get('data', {}).get('phase') == 'worker.model_request')
        received = worker['data']['workerStartedAt']
        sent = datetime.fromisoformat(turn['send'].replace('Z', '+00:00'))
        elapsed = (datetime.fromisoformat(received.replace('Z', '+00:00')) - sent).total_seconds() * 1000
        assert 0 <= elapsed < 150, f'Send to worker took {elapsed:.3f} ms'
        timings.append(round(elapsed, 3))
    return {'ok': True, 'contracts': [LATENCY], 'sendToWorkerMs': timings}


def check_folder_journey(root: Path):
    """Two fresh backend processes must complete real non-Git new-chat Sends."""
    root = Path(root).resolve()
    evidence = json.loads((root / 'folder-restart-journey.json').read_text(encoding='utf-8'))
    assert len(evidence['turns']) >= 2
    assert len({turn['service']['pid'] for turn in evidence['turns']}) >= 2
    for turn in evidence['turns']:
        with sqlite3.connect(database_address(root / '.agent_control/connected_chats.sqlite3'), uri=True) as db:
            saved = db.execute('SELECT data FROM connected_session_runs WHERE run_id=?', (turn['requestId'],)).fetchone()
        assert saved
        run = json.loads(saved[0])
        folder = Path(run['workspaceRoot']).resolve()
        assert folder.is_relative_to(root / '.neyvia/chats') and not (folder / '.git').exists()
        assert run['state'] == 'completed' and not run.get('error')
        events = []
        for value in turn['streams']:
            path = Path(value).resolve()
            assert path.is_relative_to(root) and path.is_file()
            events += [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines()]
        assert any(event.get('kind') == 'runtime.answer_delta' and event.get('message') for event in events)
        assert turn['dirtyCallsDuringAdmission'] == turn['gitCallsDuringAdmission'] == 0
    return {'ok': True, 'contracts': [FOLDER], 'realRestartTurns': len(evidence['turns']),
            'gitCallsDuringAdmission': 0, 'dirtyCallsDuringAdmission': 0}


def self_check(root: Path):
    stores = check_stores(root)
    folders = check_folder_scopes(root)
    folders['journey'] = check_folder_journey(root)
    journey = check_journey(root)
    return {'ok': True, 'contracts': stores['contracts'] + folders['contracts'] + journey['contracts'],
            'stores': stores, 'folders': folders, 'journey': journey}
