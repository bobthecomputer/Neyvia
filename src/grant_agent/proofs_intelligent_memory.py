"""Focused memory-manual CL contracts and read-only historical replay.

Controlled typed responses prove boundary handling, not LAYA model accuracy.
Replay uses past requests/observed file changes; it cannot prove causality or
invent historical citations of newly introduced reference ids.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
from unittest.mock import patch

from . import learning_results as results
from . import memory_intelligence as intelligence
from . import task_memory
from .cl.tokens import count_tokens
from .cue_memory import CueMemoryStore, MemoryContext
from .memory_recall import recall
from .subprocess_utils import hidden_windows_subprocess_kwargs

CONTRACTS = ('memory.unified-relevance', 'memory.normal-use-learning', 'memory.dated-state',
             'memory.consolidation-receipts', 'memory.shared-results', 'memory.laya-down')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def _save(context, key, content, **extra):
    return CueMemoryStore(context).mutate('remember', {'key': key, 'content': content,
        'cues': {'intent': [key]}, 'exportPolicy': 'provider', 'requestId': results.key([key, extra]), **extra})['memory']


def self_check(root):
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='memory-contract-', dir=root, ignore_cleanup_errors=True) as directory:  # a draft's recall may still be reading
        work = Path(directory)
        subprocess.run(['git', 'init', '-q', str(work)], check=True, capture_output=True,
                       **hidden_windows_subprocess_kwargs())
        context = MemoryContext(work, 'memory-contract-owner', work, 'turn-1', 'user_action', True, True)
        with patch('grant_agent.memory_scope.store_path', lambda _: work / 'cue.sqlite3'), \
             patch.object(task_memory, 'database_path', lambda _=None: work / 'tasks.sqlite3'):
            memo = _save(context, 'launch signal', 'Use the mint-seven launch signal.')
            private = _save(context, 'private launch signal', 'private-canary', exportPolicy='local')
            unrelated = _save(context, 'orchard pruning', 'Prune the orchard in late winter.')
            decoy = _save(context, 'launch decoy', 'Prune the orchard in late winter.', cues={'intent': ['launch signal']})
            episode = task_memory.record_episode(work, source='note', source_ref='launch-episode',
                title='Launch signal implementation', summary='Wire mint-seven launch signal in launch.py',
                finished_at=datetime.now(timezone.utc).isoformat(), files=[{'path': 'launch.py', 'change': 'added'}])
            from .working_memory import WorkingMemoryStore
            working = WorkingMemoryStore(work, 'session-contract')
            working.record_decision('Keep the launch signal in launch.py', source='contract')
            from .context_engine import DurableContextEngine
            engine = DurableContextEngine(work, 'session-contract', max_context_tokens=12000, reserve_tokens=1000)
            engine.append('tool', 'Observed launch signal in launch.py', kind='observation', source='contract')
            engine.append('system', 'Protected objective must remain verbatim.', kind='goal', source='contract')
            records, _ = intelligence.collect(context, {'intent': 'launch signal'}, destination='provider',
                                               session_id='session-contract')
            require(any(r['source'] == 'task' for r, _ in records), 'Task episodes were not federated')
            require(any(r['source'] == 'working' for r, _ in records), 'Bound working memory missing')
            require(any(r['source'] == 'context' for r, _ in records), 'Bound context history missing')
            require(not any('Protected objective' in r['content'] for r, _ in records), 'Protected context duplicated as memory')
            require(private['id'] not in {r['id'] for r, _ in records}, 'Private memo crossed provider boundary')
            other = replace(context, owner='other-owner')
            other_records, _ = intelligence.collect(other, {'intent': 'launch signal'}, destination='provider')
            require(memo['id'] not in {r['id'] for r, _ in other_records}, 'Cue memory crossed account scope')
            def typed(_prompt, schema, **kwargs):
                candidates = kwargs['preconditions']['candidates']
                return {'available': True, 'escalate': False, 'confidence': .99,
                        'answer': {k: 'use' if 'launch' in v['claim'].lower() else 'ignore' for k, v in candidates.items()}}
            ranked, metadata = intelligence.rank(context, records, {'intent': 'launch signal'}, system1_fn=typed)
            require(metadata['route'] == 'laya', 'Typed responses were not admitted')
            require(unrelated['id'] not in {r['id'] for r, _ in ranked}, 'Unrelated memory was admitted')
            require(decoy['id'] not in {r['id'] for r, _ in ranked}, 'Typed relevance did not reject a misleading cue match')
            require(intelligence.inspect(context, 'task:' + episode)['record']['id'] == episode, 'Stable episode id failed')
            # Malformed and down services must not acquire decision authority.
            for answer in ({'available': True, 'answer': {'m0': 'use'}, 'escalate': False, 'confidence': float('nan')},
                           {'available': False, 'reason': 'contract-down'}):
                _, down = intelligence.rank(context, records, {'intent': 'launch signal'}, system1_fn=lambda *a, **k: answer)
                require(down['route'] != 'laya' and any('LAYA' in n for n in down['notes']), 'Bad service gained authority')
            packet = recall(context, {'intent': 'launch signal'}, budget=1024, destination='provider', laya=False)
            require(packet['tokens'] == count_tokens(packet['section']) <= 1024, 'Context budget inaccurate')
            require(memo['id'] in {r['id'] for r in packet['selected']}, 'Relevant cue missing')
            feedback = intelligence.finish_turn(context, packet, {'state': 'completed', 'runId': 'run-contract'},
                                                'Used [' + memo['id'] + '] to keep the launch signal.')
            require(feedback['learned'] > 0, 'Normal use produced no executable-memory outbox row')
            with results.database(work) as db:
                learned = [dict(r) for r in db.execute('SELECT * FROM recall_feedback')]
            require(any(r['memory_id'] == memo['id'] and r['label'] == 'use' for r in learned), 'Citation signal lost')
            require(any(r['label'] == 'ignore' for r in learned), 'Ignored recalled memories produced no weak evidence')
            require(all('mint-seven' not in r['input'] for r in learned), 'Memory bodies duplicated into feedback')
            require(intelligence.finish_turn(context, packet, {'state': 'failed', 'runId': 'failed'})['learned'] == 0,
                    'Failed turn supplied a false negative')
            require(intelligence.finish_turn(context, packet, {'state': 'completed', 'runId': 'truncated'},
                    'partial answer', answer_complete=False)['learned'] == 0, 'Truncated output supplied false negatives')
            # The standalone mod uses the same outbox via its existing completion report.
            mod_context = replace(context, source_id='claude-code:standalone-session')
            results.remember_mod_packet(mod_context, packet)
            with patch('grant_agent.task_memory_maintenance.schedule', lambda *a, **k: None):
                finished_mod = results.finish_mod_turn(work, 'standalone-session', '[' + memo['id'] + ']')
            require(finished_mod['packets'] == 1, 'Standalone mod completion lost its recall packet')
            usage = _save(context, 'usage quota', 'Usage is 71% and the service is running.')
            dated = recall(context, {'intent': 'usage quota'}, budget=1024, laya=False)
            require('71%' in dated['section'] and 'as of' in dated['section'] and 'rule={"maxAgeSeconds":86400}' in dated['section'],
                    'A 71% figure reached the agent without its date and one-day limit')
            # The fresh live source is independent of stored claims; no text substitution.
            from .reading_freshness import limit_rows
            fresh = limit_rows([{'usedPercent': 3, 'at': time.time(), 'resetsAt': time.time()+3600}])[0]
            require(fresh['usedPercent'] == 3 and not fresh['stale'], 'Fresh live usage did not remain distinct')
            _save(context, 'launch duplicate', memo['content'])
            _save(context, 'expired status', 'The old worker is running.', expiresAt='2026-01-01T00:00:00Z')
            with patch('grant_agent.cue_memory.now', lambda: '2020-01-01T00:00:00Z'):
                wall = _save(context, 'protected project map', 'Observed project structure: launch.py', kind='map')
            from .project_wall import refresh_map
            refresh_map(context)
            historical_context = replace(context, source_kind='project_map')
            historical_maps = [_save(historical_context, f'Project skeleton [scope {i:08x}]', ('old tree branch ' * 100), kind='map') for i in range(8)]
            bounded = recall(context, {'intent': 'launch signal'}, destination='provider', laya=False)
            require(not bounded['omittedProjectWall'] and bounded['tokens'] <= 1024, 'Imported maps blocked the current project wall')
            require(wall['id'] in {r['id'] for r in bounded['selected']}, 'Human map lost its mandatory context')
            require(all(CueMemoryStore(context).inspect(r['id'])['content'] == r['content'] for r in historical_maps), 'Historical maps were changed')
            require(any('imported automatic maps' in n for n in bounded['notes']), 'Historical map treatment was hidden')
            # Delivery is independently exercised below; consolidation must work when it cannot deliver.
            with patch.object(results, 'deliver_feedback', lambda _: {'pending': len(learned), 'delivered': 0}):
                consolidation = intelligence.consolidate(context)
            states = results.memory_states(work, intelligence.scope(context))
            require(any(r['status'] == 'duplicate' for r in states.values()), 'Duplicate has no consolidation receipt')
            require(any(r['status'] == 'expired' for r in states.values()), 'Expired memory not dropped')
            require(wall['id'] not in {r['id'] for r in states.values()}, 'Mandatory project wall silently suppressed by age')
            require(CueMemoryStore(context).inspect(memo['id'])['content'] == memo['content'], 'Consolidation destroyed original')
            from .memory import MemoryStore
            legacy = MemoryStore(work / '.agent_memory.json').add('legacy-session', 'launch', 'Legacy launch signal', [], 'note')
            from .transition_memory import TransitionStore, atomic_json
            operation, effect = {'type': 'observe-launch'}, {'launch': 'mint-seven'}
            receipt = work / 'transition-receipt.json'
            atomic_json(receipt, {'status': 'completed', 'operation': operation, 'effect': effect,
                                 'checks': [{'passed': True, 'kind': 'disposable-observer'}]})
            transition = TransitionStore(work).learn({'type':'launch'}, {}, operation, effect, {'type':'escalate'},
                        {'receiptPath':str(receipt)}, {'workspace':str(work)})
            night = work / '.agent_control/nightshift.sqlite3'
            from contextlib import closing
            with closing(sqlite3.connect(night)) as db, db:
                db.execute('CREATE TABLE attempts(run_id TEXT,started TEXT,finished TEXT)')
                db.execute('INSERT INTO attempts VALUES(?,?,?)',('night-contract',results.now(),results.now()))
            local, _ = intelligence.collect(context, {'intent': 'launch signal'}, session_id='session-contract')
            require({'legacy','transition','nightshift','laya','result','context','working','task','cue'} <=
                    {r['source'] for r,_ in local}, 'A required existing memory source was not federated')
            require(intelligence.inspect(context, 'legacy:'+legacy.id)['record']['content'] == 'Legacy launch signal', 'Legacy reference did not resolve')
            require(intelligence.inspect(context, 'transition:'+transition['id'])['record']['effect'] == effect, 'Transition reference did not resolve')
            require(intelligence.inspect(context, 'nightshift:night-contract')['record']['run_id'] == 'night-contract', 'Night Shift reference did not resolve')
            links = []
            for loop in ('options', 'evolver', 'laya', 'nightshift'):
                identity = results.decide(work, loop=loop, question='same objective', options=['A','B'], chosen='B', source=loop)
                results.observe(work, identity, 'contract-passed', {'contract': 'disposable-observer', 'passed': True})
                links.append(identity)
            require(len(results.read(work, limit=30)) >= 4, 'Cross-loop read failed')
            require(all(results.read(work, decision_id=i)[0]['outcomes'] for i in links), 'Later outcome not joined')
            require(not results.read(work, scope='other-account'), 'Shared read crossed private scope')
            examples = results.relevant(work, 'same objective', limit=5)
            require({'options', 'evolver', 'laya', 'nightshift'} <= {r['loop'] for r in examples}, 'Cross-loop outcome examples not available to next decisions')
            # Existing frozen encoder store: actual executable rows and exact learned lookup.
            delivery = results.deliver_feedback(work)
            executable = {'delivered': delivery['delivered'], 'pending': delivery['pending'], 'errors': delivery['errors']}
            missing = None
            if not delivery['delivered']:
                from .laya_instant import encoder
                try:
                    encoder()
                except (OSError, ImportError) as exc:  # no word model on this PC: the rows wait, visibly, and only the delivery is not shown here
                    missing = exc
                    require(delivery['pending'] > 0 and delivery['errors'], 'Without its encoder the feedback must stay pending')
            require(missing or delivery['delivered'] > 0, 'Executable-memory delivery was not proven: ' + str(delivery['errors']))
            if delivery['delivered']:
                from .laya_instant import store
                target = next(r for r in learned if r['label'] == 'use')
                answer = store(work).query('memory-relevance:' + target['scope'], json.loads(target['input']), labels=['use','ignore'])
                executable['answer'] = answer.get('answer')
                require(answer.get('answer') == 'use' and not answer.get('escalate'), 'Executable feedback did not change next lookup')
            observation = {'selected': len(packet['selected']), 'contextTokens': packet['tokens'],
                           'encoder': packet['embedding']['encoder'], 'feedbackRows': len(learned),
                           'executableMemory': executable, 'consolidationChanges': consolidation['changes'],
                           'oldUsage': 71, 'freshIndependentUsage': 3,
                           'typedService': 'controlled boundary responses; not live model accuracy',
                           'fallbackVisible': True, 'stableIdRecoverable': True}
    unproven = {'memory.normal-use-learning': str(missing)} if missing else {}
    return {'ok': not unproven, 'contracts': [c for c in CONTRACTS if c not in unproven],
            'checks': [{'contract': c, 'ok': c not in unproven, **({'error': unproven[c]} if c in unproven else {})} for c in CONTRACTS],
            'observed': observation}


def replay(root, *, limit=20):
    """Replay the production recall API on a disposable chronological history copy."""
    from .memory_recall import prompt_situation
    with task_memory._read_database(root) as db:
        if db is None:
            return {'ok': False, 'reason': 'No real chat history'}
        raw = db.execute("SELECT * FROM episodes WHERE source IN ('codex','claude-code','neyvia-run') "
                         "AND request<>'' AND summary<>'' ORDER BY finished_at DESC LIMIT ?", (min(100, max(1, limit)) + 80,)).fetchall()
        episodes = [task_memory._episode(db, row) for row in raw][::-1]
    cases, baseline_tokens, selected_tokens = [], 0, 0
    baseline_hits, selected_hits, baseline_count, selected_count = 0, 0, 0, 0
    baseline_paths, selected_paths, latencies = 0, 0, []
    with tempfile.TemporaryDirectory(prefix='neyvia-chat-replay-') as directory:
        work = Path(directory)
        subprocess.run(['git','init','-q',str(work)],capture_output=True,check=True,**hidden_windows_subprocess_kwargs())
        context = MemoryContext(work,'historical-replay',work,channel='provider')
        with patch('grant_agent.memory_scope.store_path', lambda _: work/'cues.sqlite3'), \
             patch.object(task_memory,'database_path',lambda _=None: work/'tasks.sqlite3'):
            for index, current in enumerate(episodes):
                if index >= max(1,len(episodes)-limit):
                    previous = episodes[max(0,index-80):index]
                    # Keep exactly the same 80-record historical baseline in the production search index.
                    with task_memory._database(work) as db:
                        keep = [r['id'] for r in previous]
                        if keep:
                            db.execute('DELETE FROM episodes_fts WHERE rowid IN (SELECT rowid FROM episodes WHERE id NOT IN ('+','.join('?' for _ in keep)+'))',keep)
                            db.execute('DELETE FROM episodes WHERE id NOT IN ('+','.join('?' for _ in keep)+')',keep)
                    turn = replace(context,source_id=current['id'])
                    started = time.perf_counter()
                    packet = recall(turn,prompt_situation(current['request']),budget=1024,destination='provider')
                    latencies.append((time.perf_counter()-started)*1000)
                    selected_ids = {r['id'] for r in packet['selected']}
                    chosen = [r for r in previous if 'task:'+r['id'] in selected_ids]
                    touched = {f['path'] for f in current['files']}
                    def paths(rows):
                        return set().union(*({f['path'] for f in r['files']} for r in rows)) if rows else set()
                    def evidence(row):
                        return row['id'] in current['summary'] or bool(paths([row]) & touched)
                    bh,sh = sum(evidence(r) for r in previous),sum(evidence(r) for r in chosen)
                    all_text = ''.join('M task:'+r['id']+' '+json.dumps(r['title']+'\n'+r['summary'])+' as of '+
                                       str(r.get('finished_at') or r.get('started_at'))+'\n' for r in previous)
                    base,kept=count_tokens(all_text),packet['tokens']
                    baseline_tokens+=base;selected_tokens+=kept
                    baseline_hits+=bh;selected_hits+=sh;baseline_count+=len(previous);selected_count+=len(chosen)
                    bp,sp=len(paths(previous)&touched),len(paths(chosen)&touched)
                    baseline_paths+=bp;selected_paths+=sp
                    cases.append({'chatId':results.key(current['source_ref']),'at':current['finished_at'],'source':current['source'],
                        'baselineTokens':base,'selectedTokens':kept,'baselineMemories':len(previous),'selectedMemories':len(chosen),
                        'baselineUseEvidence':bh,'selectedUseEvidence':sh,'baselineUsefulPaths':bp,'selectedUsefulPaths':sp,
                        'encoder':packet['embedding']['encoder'],'route':packet['route'],'notes':packet['notes']})
                # Only after recalling/observing this historical turn may it become a future memory.
                task_memory.record_episode(work,current)
    ordered=sorted(latencies)
    return {'ok':bool(cases),'chats':len(cases),'cases':cases,'baselineTokens':baseline_tokens,'selectedTokens':selected_tokens,
        'tokensSaved':baseline_tokens-selected_tokens,'tokensSavedPercent':round(100*(1-selected_tokens/max(1,baseline_tokens)),2),
        'baselineUseEvidenceRate':round(baseline_hits/max(1,baseline_count),4),
        'selectedUseEvidenceRate':round(selected_hits/max(1,selected_count),4),
        'useEvidenceRetained':round(selected_hits/max(1,baseline_hits),4),
        'usefulPathCoverageRetained':round(selected_paths/max(1,baseline_paths),4),
        'recallP50Ms':round(ordered[len(ordered)//2],2) if ordered else None,
        'recallP95Ms':round(ordered[min(len(ordered)-1,int(len(ordered)*.95))],2) if ordered else None,
        'boundary':'Production recall API with chronological copies of real requests/answers/file changes. Historical id citation or same changed file is use evidence, not causal proof. No future episode in recall; no historical chats received this new packet. LAYA unavailable is visible.',
        'baseline':'All 80 preceding real chat episode projections; production selected cap 3 records/1024 tokens.'}
