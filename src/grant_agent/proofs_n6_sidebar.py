"""Sidebar acceptance receipts on disposable stores, including old-schema migration."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3
import statistics
import time
from types import SimpleNamespace

CONTRACTS = ('sidebar.requests.relevant', 'sidebar.runs.terminal', 'sidebar.backing.owned', 'sidebar.runtime.materialized', 'sidebar.activity.ordering', 'sidebar.question.inline', 'sidebar.question.detached', 'sidebar.question.notifications')


def self_check(root):
    from .connected_sessions.attention import request_attention
    from .connected_sessions.neyvia import NeyviaAdapter
    from .connected_sessions.titles import visible_title
    from .connected_sessions.codex_activity import backing_owners, owned_backing
    from .neyvia_conversations import NeyviaConversationStore
    from .conversation_activity import install_runtime_projection, install_backing_projection
    from .agents_overview import node
    root = Path(root); root.mkdir(parents=True, exist_ok=True)
    cases = []
    def check(name, contract, action):
        try:
            observed = action()
            cases.append({'id': name, 'contracts': [contract], 'ok': True, 'observed': observed})
        except Exception as exc:
            cases.append({'id': name, 'contracts': [contract], 'ok': False, 'error': str(exc)})
    def requests():
        q = {'questionId':'q', 'status':'pending', 'createdAt':'2026-11-06T10:00:00Z', 'question':'Which device?'}
        run = {'state':'running', 'startedAt':'2026-11-06T09:00:00Z'}
        assert request_attention(q, run)['relevant']
        observations = []
        for state in ('completed', 'cancelled', 'interrupted', 'failed'):
            value = request_attention(q, {**run, 'state':state})
            assert not value['relevant'] and value['reason']; observations.append(value)
        assert not request_attention(q, session_status='idle')['relevant']
        assert request_attention(q, {**run,'state':'completed','updatedAt':'2026-11-06T09:30:00Z'}, session_status='working')['relevant']
        assert not request_attention(q, run, '2026-11-06T10:01:00Z')['relevant']
        assert not request_attention(q, run, last_message_at='2026-11-06T10:01:00Z')['relevant']
        assert not request_attention(q, {**run,'startedAt':'2026-11-06T10:02:00Z'})['relevant']
        assert not request_attention({**q,'status':'answered'},run)['relevant']
        assert request_attention(None, {'state':'waiting_approval','pendingRequest':{'requestId':'a'}})['relevant']
        # Even an old pendingRequest cannot inflate overview counts when relevance is explicitly false.
        shaped = node('s','sessions','Old choice', {'state':'waiting_input','pendingRequest':{'requestId':'q'},
                                                  'attention': {'relevant':False}})
        assert not shaped['requestOpen'] and shaped['state'] == 'unknown'
        return observations
    def activity_events():
        from .connected_sessions.broker import ConnectedBroker, _LiveRun
        from .connected_sessions.model import SessionSummary
        from .proofs_local_session_fixture import LocalTransport
        from .connected_sessions.registry import make_session_id
        from .external_chat_inventory import _host
        from .connected_sessions.runs import iso
        transport=LocalTransport(root/'activity')
        broker=ConnectedBroker(transport.root,adapters={'codex':transport},load_defaults=False,autostart=False)
        sid=make_session_id('codex',_host()['deviceId'],'activity')
        data={'runId':'activity-run','sessionId':sid,'app':'codex','state':'running',
              'startedAt':iso(time.time()-60),'updatedAt':iso(time.time()-30),'canStop':False,'canSteer':False}
        live=_LiveRun(data,transport,'send')
        broker.store.claim(data,'activity',None,is_free=lambda _:True,
            register=lambda:broker._live.__setitem__('activity-run',live),unregister=lambda:None)
        broker.store.save(data)
        try:
            broker._on_event(live,{'type':'run.activity','at':iso(time.time()-1)})
            activity=live.data['lastActivityAt']
            summary=SessionSummary(id=sid,app='codex',title='Live activity',updated_at=data['startedAt'])
            first=broker._decorate(summary);second=broker._decorate(summary)
            assert first.updated_at==second.updated_at==activity
            assert broker.store.latest(sid)['lastActivityAt']==activity
            return {'eventAt':activity,'firstListAt':first.updated_at,'secondListAt':second.updated_at}
        finally:broker.close()
    def endings():
        from .connected_sessions.runs import RunStore
        store = RunStore(root/'run-order.sqlite', 'proof', lambda _: True)
        try:
            for run_id, state in [('old','completed'), ('new','running')]:
                data = {'runId':run_id, 'sessionId':'same-chat', 'app':'codex', 'state':state}
                store.claim(data, run_id, None, is_free=lambda _:True, register=lambda:None, unregister=lambda:None)
                store.save(data)
            # An older worker's late final receipt must never replace the current turn.
            store.save({'runId':'old','sessionId':'same-chat','app':'codex','state':'completed'})
            assert store.latest('same-chat')['runId'] == 'new'
            assert store.latest_many([f'absent-{i}' for i in range(500)] + ['same-chat'])['same-chat']['runId'] == 'new'
            assert store.latest_many([]) == {}
        finally:
            store.close()
        from .connected_sessions.attention import current_run_reading
        state, attention = current_run_reading({'status':'working','status_since':'2026-11-06T09:00:00Z'},
            {'state':'cancelled','updatedAt':'2026-11-06T10:00:00Z'}, {'relevant':True})
        assert state == 'cancelled' and not attention['relevant']
        state, _ = current_run_reading({'status':'idle'}, {'state':'running','updatedAt':'2026-11-06T10:00:00Z'}, {})
        assert state == 'running'
        state, _ = current_run_reading({'status':'idle','last_user_at':'2026-11-06T10:00:01Z'}, {'state':'running','updatedAt':'2026-11-06T10:00:00Z'}, {})
        assert state == 'running'  # The provider can append this run's user message after admission.
        from .agents_overview import current_snapshot
        live_record = {'runId':'live', 'sessionId':'s', 'app':'codex', 'state':'running',
                       'startedAt':'2026-11-06T09:00:00Z','updatedAt':'2026-11-06T10:00:00Z'}
        class Store:
            def active(self): return [live_record] if live_record['state']=='running' else []
            def latest_many(self, ids): return {'s':live_record}
        broker = SimpleNamespace(store=Store(),_summaries={})
        first = current_snapshot(broker, {'nodes':[], 'totals':{}})
        assert first['totals']['working'] == 1
        live_record.update(state='cancelled',updatedAt='2026-11-06T10:01:00Z')
        second = current_snapshot(broker, first)
        assert second['totals']['working'] == 0 and second['nodes'][0]['state']=='stopped'
        observed=[]
        for status, wanted in [('completed','completed'),('stopped','cancelled'),('interrupted','cancelled'),('cancelled','cancelled'),('incomplete','interrupted')]:
            run=SimpleNamespace(stop=False, abandoned=False, agent_error='',run_id='r',turn_id='t',live=SimpleNamespace(session_id='s'))
            events=[]
            NeyviaAdapter._finish(run,{'result':{'status':status}},events.append)
            assert events[-1]['state']==wanted and events[-1]['pendingRequest'] is None
            observed.append(events[-1])
        return observed
    def recovered_attention():
        from unittest.mock import patch
        from .neyvia_notify import Attention, notifier
        from .agent_questions import request_question, list_questions
        from .connected_sessions.runs import RunStore, iso
        from .connected_sessions.neyvia import NeyviaAdapter
        home = root/'recovered-attention'
        sid = NeyviaAdapter._sid('conversation-proof')
        store = RunStore(home/'.agent_control/connected_chats.sqlite3', 'proof', lambda _: True)
        data = {'runId':'asking','sessionId':sid,'app':'neyvia','state':'running',
                'startedAt':iso(time.time()-60),'updatedAt':iso(time.time()-60)}
        try:
            store.claim(data,'asking',None,is_free=lambda _:True,register=lambda:None,unregister=lambda:None)
            store.save(data)
            with patch.object(Attention, 'kick', return_value=None):
                q = request_question(home, 'conversation-proof', 'Which device?', ['Phone','Desktop'], conversation_id='conversation-proof')
                owner = notifier(home)
                assert owner.feed()['unread'] == 1
                data.update(state='cancelled',updatedAt=iso(time.time()))
                store.save(data)
                feed = owner.feed()
                assert feed['unread'] == 0 and not feed['pending']
                saved = list_questions(home,pending_only=False)[0]
                assert saved['status']=='expired' and saved['supersededBecause']=='The run that asked has ended.'
                assert owner.feed()['unread'] == 0
                return {'questionId':q['questionId'],'reason':saved['supersededBecause'],'recoveredWaiting':0}
        finally:
            store.close()
    check('notification_recovery_cannot_revive_an_ended_question',CONTRACTS[0],recovered_attention)
    def ownership():
        store=NeyviaConversationStore(root/'owners')
        chat=store.create_conversation(title='Owner')['conversationId']
        turn=store.append_turn(chat,role='assistant',content='Saved result',metadata={'runtimeResult':{
            'runtime':'codex','externalRuntimeSessionId':'legacy-thread','status':'completed'}})
        with store._connection() as db:
            db.execute('DROP TRIGGER conversation_backing_insert')
            db.execute('DROP TRIGGER conversation_backing_update')
            db.execute('DROP INDEX idx_turn_codex_backing')
            db.execute('ALTER TABLE conversation_turns DROP COLUMN backing_codex_thread_id')
            db.commit()
        owners=backing_owners(store.root)
        assert owned_backing({'id':'legacy-thread'},owners)
        assert not owned_backing({'id':'ordinary','name':'<neyvia-continuity>'},owners)
        assert owned_backing({'id':'tagged','threadSource':'neyvia-native-runtime'},owners)
        for title in ('<neyvia-continuity>', '<neyvia-memory>private', '<system-reminder>hidden'):
            assert '<' not in visible_title(title, '', '/projects/Atlas')
        # A chat Neyvia started is named by its task, not by the design coach or the notes ahead of it (3 Dec 2026).
        from .connected_sessions.codex_items import thread_title
        coached=('<neyvia-continuity>\nM clock today=2026-12-03\n</neyvia-continuity>\nL design-coach v3 -- rendered facts\n'
                 'M design "Cool, deep backgrounds."\nX design "No maroon."\n\nCards: Paul removed or skipped the last 3 Brief cards on planning.\n'
                 'Neyvia toolbelt for GPT-6.2 Astra: try shell first.\n\nPlan 48, track MOTION: a fast headless edit path\n\nWHERE: nx48/motion')
        assert thread_title({'name':'','preview':coached})=='Plan 48, track MOTION: a fast headless edit path'
        assert thread_title({'name':'','preview':'A plain first line\nmore'})=='A plain first line'
        return {'legacyOwner':owners['legacy-thread'], 'ordinaryTaggedTitleHidden':False, 'coachedTitleIsTask':True}
    def projection():
        db=sqlite3.connect(':memory:')
        db.execute('CREATE TABLE conversation_turns(turn_id TEXT PRIMARY KEY, conversation_id TEXT, created_at TEXT, metadata_json TEXT)')
        db.execute("INSERT INTO conversation_turns VALUES ('old','c','1',?)",(json.dumps({'runtimeResult':{'runtime':'codex','externalRuntimeSessionId':'old-thread'}}),))
        install_runtime_projection(db); install_backing_projection(db)
        assert db.execute('SELECT runtime_id,backing_codex_thread_id FROM conversation_turns').fetchone()==('codex','old-thread')
        db.execute("UPDATE conversation_turns SET metadata_json=?",(json.dumps({'runtime':'claude-code'}),))
        assert db.execute('SELECT runtime_id,backing_codex_thread_id FROM conversation_turns').fetchone()==('claude-code',None)
        db.execute("INSERT INTO conversation_turns(turn_id,conversation_id,created_at,metadata_json) VALUES ('new','c','2',?)",(json.dumps({'runtimeResult':{'runtime':'opencode'}}),))
        assert db.execute("SELECT runtime_id FROM conversation_turns WHERE runtime_id IS NOT NULL ORDER BY created_at DESC,turn_id DESC LIMIT 1").fetchone()[0]=='opencode'
        db.execute("DELETE FROM conversation_turns WHERE turn_id='new'")
        assert db.execute('SELECT runtime_id FROM conversation_turns').fetchone()[0]=='claude-code'
        plan=[row[3] for row in db.execute('EXPLAIN QUERY PLAN SELECT runtime_id FROM conversation_turns WHERE conversation_id=? AND runtime_id IS NOT NULL ORDER BY created_at DESC,turn_id DESC LIMIT 1',('c',))]
        assert any('COVERING INDEX idx_turn_runtime_recent' in row for row in plan)
        # The chat list's latest-reply status reads one receipt per chat through the status index, never every
        # turn's metadata (7 Nov: 15 s cold on the live store, so a chat started after a restart missed its 45 s start).
        import tempfile
        from .neyvia_conversations import NeyviaConversationStore
        with tempfile.TemporaryDirectory(prefix='n6-status-') as folder:
            store = NeyviaConversationStore(folder)
            with store._connection() as connection:
                status = [row[3] for row in connection.execute(
                    "EXPLAIN QUERY PLAN SELECT c.conversation_id, (SELECT CASE WHEN t.role = 'assistant' "
                    "THEN json_extract(t.metadata_json, '$.runtimeResult.status') END FROM conversation_turns t "
                    "WHERE t.conversation_id = c.conversation_id AND t.meaningful = 1 AND t.turn_kind = 'dialogue' "
                    "ORDER BY t.created_at DESC, t.turn_id DESC LIMIT 1) FROM conversations c WHERE c.deleted_at IS NULL")]
        assert any('idx_conversation_turns_status' in row for row in status), status
        return plan + status
    check('real_open_request_and_all_supersession_paths',CONTRACTS[0],requests)
    check('native_stop_and_success_publish_terminal_events',CONTRACTS[1],endings)
    check('legacy_native_receipts_hide_only_owned_backing_threads',CONTRACTS[2],ownership)
    check('migration_insert_edit_delete_and_covering_query',CONTRACTS[3],projection)
    def ordering():
        import subprocess
        repo = Path(__file__).resolve().parents[2]
        process = subprocess.run(['node', str(repo/'scripts/prove_n6_sidebar.mjs')], cwd=repo, capture_output=True, text=True, timeout=30)
        assert process.returncode == 0, process.stderr
        return json.loads(process.stdout)
    check('sidebar_and_overview_share_event_order_and_relevance',CONTRACTS[4],ordering)
    check('incoming_turn_events_advance_activity_and_polls_do_not',CONTRACTS[4],activity_events)
    def inline():
        from .proofs_a_control import _native_question_procedure
        return _native_question_procedure(root/'inline-answers')
    check('exact_inline_request_and_answer_lifecycle',CONTRACTS[5],inline)
    check('movable_question_retains_exact_target_and_existing_window',CONTRACTS[6],ordering)
    def notifications():
        from .notification_questions import question_reply, reply_actions
        request={'kind':'question','requestId':'q','questions':[{'id':'device','question':'Which device?', 'options':[{'label':'Phone'},{'label':'Desktop'}]}]}
        reply=question_reply('chat',request,'run')
        assert reply['requestId']=='q' and reply['questionId']=='device' and reply['choices']==['Phone','Desktop']
        assert [row['title'] for row in reply_actions(reply)]==['Phone','Desktop']
        assert question_reply('chat',{**request,'kind':'approval'}) is None
        assert question_reply('chat',{**request,'questions':[{**request['questions'][0],'isSecret':True}]}) is None
        import subprocess
        repo=Path(__file__).resolve().parents[2]
        process=subprocess.run(['node',str(repo/'scripts/prove_n6_notifications.mjs')],cwd=repo,capture_output=True,text=True,timeout=30)
        assert process.returncode==0,process.stderr
        return json.loads(process.stdout)
    check('notification_choice_uses_same_question_without_opening_app',CONTRACTS[7],notifications)
    return {'ok':all(c['ok'] for c in cases),'contracts':list(CONTRACTS),'cases':cases}


def benchmark(root):
    """Same full roster query, before and after, on large realistic receipt JSON."""
    from .neyvia_conversations import NeyviaConversationStore
    root=Path(root); store=NeyviaConversationStore(root)
    chats=[store.create_conversation(title=f'Project {n}')['conversationId'] for n in range(400)]
    metadata=json.dumps({'runtimeResult':{'runtime':'codex','status':'completed','raw':{'transcript':'saved tool output ' * 12000}}})
    with store._connection() as db:
        db.executemany('INSERT INTO conversation_turns(turn_id,conversation_id,role,content,created_at,metadata_json) VALUES (?,?,?,?,?,?)',
                       [(f'bench-{i}',cid,'assistant','Result saved','2026-11-06T10:00:00Z',metadata[:-1] + ',"source":' + json.dumps(cid) + '}') for i,cid in enumerate(chats)])
        db.commit()
    suffix=' ORDER BY t.created_at DESC,t.turn_id DESC LIMIT 1) AS last_runtime FROM conversations ORDER BY last_meaningful_activity_at DESC,conversation_id LIMIT 500'
    before="SELECT conversations.*, (SELECT COALESCE(NULLIF(json_extract(t.metadata_json, '$.runtimeResult.runtime'), ''), NULLIF(json_extract(t.metadata_json, '$.runtime'), '')) FROM conversation_turns t WHERE t.conversation_id=conversations.conversation_id AND COALESCE(NULLIF(json_extract(t.metadata_json, '$.runtimeResult.runtime'), ''),NULLIF(json_extract(t.metadata_json, '$.runtime'), '')) IS NOT NULL"+suffix
    after='SELECT conversations.*, (SELECT runtime_id FROM conversation_turns t WHERE t.conversation_id=conversations.conversation_id AND runtime_id IS NOT NULL'+suffix
    result={}
    with store._connection() as db:
        for name,query in [('before',before),('after',after)]:
            timings=[]
            for _ in range(5):
                start=time.perf_counter(); rows=db.execute(query).fetchall(); timings.append(round((time.perf_counter()-start)*1000,3))
            assert len(rows)==400 and all(row['last_runtime']=='codex' for row in rows)
            result[name]={'medianMs':statistics.median(timings),'samplesMs':timings,'queryPlan':[row[3] for row in db.execute('EXPLAIN QUERY PLAN '+query)]}
    return {'chats':len(chats),'receiptBytes':len(metadata),'boundary':'Same SQLite store and full roster query, seeded receipts; not a measurement of Paul’s database',**result}
