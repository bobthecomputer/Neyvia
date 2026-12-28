"""Release-29 owner outcomes on disposable local state; no provider calls."""
from __future__ import annotations

from copy import deepcopy
import io
import json
import logging
import os
from pathlib import Path
import sqlite3
import time
from unittest.mock import patch
import uuid


def refused(action, errors=(ValueError, AssertionError)):
    try:
        action()
    except errors as error:
        return str(error)
    raise AssertionError('Invalid outcome was admitted')


def agents(root):
    from .agents_overview import overview, check_graph
    from .neyvia_nightshift import call
    from .proofs_local_session_fixture import service_for
    service,broker,transport = service_for(root)
    try:
        with patch('grant_agent.nightshift.workspace_for',lambda *args,**kwargs:service):
            task = call(service, 'nightshift.create', {'title':'Local pending review','prompt':'Read local evidence',
                        'owner':'Paul','folder':str(root)})
        identity = task['id']
        deadline = time.monotonic()+20
        while time.monotonic()<deadline:
            graph = overview(service)
            if not graph.get('loading') and any(row.get('id')=='nightshift:'+identity for row in graph['nodes']):
                break
            time.sleep(.05)
        else:
            raise AssertionError('Persisted pending task absent from refreshed live graph: '+json.dumps(graph))
        check_graph(graph)
        node = next(row for row in graph['nodes'] if row['id']=='nightshift:'+identity)
        assert node['newTokens'] is None and node['state']=='unknown', json.dumps(node)  # queued, so not waiting for the person
        for mutation in ('duplicate','cycle','edge','tokens','totals'):
            changed = deepcopy(graph)
            if mutation=='duplicate': changed['nodes'].append(deepcopy(node))
            elif mutation=='cycle': changed['nodes'][0]['parentId']=changed['nodes'][0]['id']
            elif mutation=='edge': changed['edges'].append({'from':'missing','to':node['id']})
            elif mutation=='tokens': changed['nodes'][0]['newTokens']=-1
            else: changed['totals']['working']+=1
            refused(lambda: check_graph(changed))
        return {'nodes':len(graph['nodes']),'totals':graph['totals'],'revision':graph['revision'],
                'persistedWaitingTask':identity,'invalidGraphsRefused':5,'boundary':'Actual cached aggregate over persisted local owners; no provider run'}
    finally:
        broker.close()
        service.close()


def running_now(root):
    """Autopilot runs and running timers join the live graph with a last-activity time; the pane's flat list calls a silent working row quiet."""
    import subprocess
    from .agents_overview import overview, check_graph
    from .neyvia_autopilot import storage
    from .neyvia_time_tools import call as time_call
    from .proofs_local_session_fixture import service_for
    service,broker,transport = service_for(root)
    try:
        identity='a'*32
        run_file=storage(service)/(identity+'.json')
        run_file.write_text(json.dumps({'schema':'neyvia.autopilot.v1','runId':identity,'requestId':'night-test','text':'NIGHT TEST autopilot run',
            'sessionId':'','scopeTools':[],'status':'running','items':[{'ask':'Read the manual','status':'completed'},{'ask':'Write the note','status':'in_progress'}],
            'models':[],'tokens':{},'startedAt':time.time()-900}),encoding='utf-8')
        planning='p'*32
        (storage(service)/(planning+'.json')).write_text(json.dumps({'schema':'neyvia.autopilot.v1','runId':planning,'requestId':'night-test-2','text':'NIGHT TEST run still planning',
            'sessionId':'','scopeTools':[],'status':'planning','items':[],'models':[],'tokens':{},'startedAt':time.time()-5}),encoding='utf-8')
        assert time_call(service,'timer.start',{'id':'night-test-timer','label':'Night test'})['ok']
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            graph=overview(service)
            ids={row['id'] for row in graph['nodes']}
            if not graph.get('loading') and 'autopilot:'+identity in ids and 'timer:night-test-timer' in ids: break
            time.sleep(.05)
        else:
            raise AssertionError('Autopilot run or timer absent from the refreshed live graph: '+json.dumps(graph)[:2000])
        check_graph(graph)
        run=next(row for row in graph['nodes'] if row['id']=='autopilot:'+identity)
        clock=next(row for row in graph['nodes'] if row['id']=='timer:night-test-timer')
        assert run['state']=='working' and run['actions']['stop']=={'kind':'autopilot','id':identity} and run['progress']=={'done':1,'total':2}, json.dumps(run)
        assert run['activity']=='Write the note' and isinstance(run['lastActivityAt'],str) and str(run['startedAt']).endswith('Z') and run['isAgent'] is False, json.dumps(run)
        plan=next(row for row in graph['nodes'] if row['id']=='autopilot:'+planning)
        assert plan['state']=='working' and plan['activity']=='Making the checklist' and plan['actions']['stop']=={'kind':'autopilot','id':planning} and plan['progress'] is None, json.dumps(plan)
        assert clock['state']=='working' and clock['actions']['stop']=={'kind':'timer','id':'night-test-timer'} and clock['isAgent'] is False and isinstance(clock['lastActivityAt'],str), json.dumps(clock)
        sources={row['id']:row['available'] for row in graph['sources']}
        assert sources.get('autopilot') and sources.get('timers'), json.dumps(graph['sources'])
        # The pane's flat list (nxAgentsOverviewModel.runningRows): needs-you first, a silent working row is quiet, an unknown clock never is.
        repo=Path(__file__).resolve().parents[2]
        script=r"""
import assert from 'node:assert/strict';
import { runningRows, quietFor, observationTime, QUIET_AFTER_MS } from './web/src/neyvia/next/nxAgentsOverviewModel.js';
const now=Date.parse('2026-10-15T02:00:00Z');
const iso=ms=>new Date(now-ms).toISOString();
const data={nodes:[
 {id:'a',source:'sessions',title:'Busy',state:'working',startedAt:iso(3600e3),lastActivityAt:iso(30e3)},
 {id:'b',source:'sessions',title:'Silent',state:'working',startedAt:iso(3600e3),lastActivityAt:iso(15*60e3)},
 {id:'c',source:'parallel',title:'Asks',state:'asking',requestOpen:true,startedAt:iso(600e3),lastActivityAt:iso(60e3)},
 {id:'d',source:'autopilot',title:'Done',state:'done',startedAt:iso(3600e3),lastActivityAt:iso(20*60e3)},
 {id:'e',source:'timers',title:'Old',state:'done',startedAt:iso(7200e3),lastActivityAt:iso(2*3600e3)},
 {id:'f',source:'sessions',title:'No clock',state:'working',startedAt:null,lastActivityAt:null},
 {id:'g',source:'timers',title:'Timer',state:'working',startedAt:iso(3600e3),lastActivityAt:iso(45*60e3)},
 {id:'h',source:'missions',title:'Old mission',state:'waiting',requestOpen:true,startedAt:iso(50*3600e3),lastActivityAt:iso(46*3600e3)},
 {id:'i',source:'nightshift',title:'Old task',state:'waiting',requestOpen:true,startedAt:iso(49*3600e3),lastActivityAt:iso(45*3600e3)},
 {id:'j',source:'sessions',title:'Old chat',state:'working',startedAt:iso(30*3600e3),lastActivityAt:iso(25*3600e3)},
 {id:'k',source:'timers',title:'Long timer',state:'working',startedAt:iso(30*3600e3),lastActivityAt:iso(30*3600e3)},
 {id:'l',source:'missions',title:'Fresh mission',state:'waiting',requestOpen:true,startedAt:iso(23*3600e3),lastActivityAt:iso(23*3600e3)},
 {id:'m',source:'sessions',title:'Exec review',state:'working',background:true,startedAt:iso(600e3),lastActivityAt:iso(30e3)},
],sources:[]};
const {live,older,recent,counts}=runningRows(data,now);
// Idle for more than a day (j) is folded into Older; a timer (k) and an open request of any age (l, i, h) stay live.
assert.deepEqual(live.map(r=>r.id),['c','l','i','h','b','a','m','g','k','f']);
assert.deepEqual(older.map(r=>r.id),['j']);
assert.equal(older[0].word,'Quiet for 25h');
assert.equal(live[4].word,'Quiet for 15m'); assert.equal(live[4].stuck,true); assert.equal(live[4].tone,'caution');
assert.equal(live[0].word,'Asking you'); assert.equal(live[1].word,'Waiting for you'); assert.equal(live[5].word,'Working'); assert.equal(live[6].stuck,false); assert.equal(live[6].word,'Working'); assert.equal(live[7].stuck,false); assert.equal(live[7].stuck,false);
// A background chat (codex exec) counts as working and is named as such: the sidebar's footer count cannot include it.
assert.deepEqual(counts,{working:5,waitingOn:0,needs:4,quiet:1,older:1,background:1,olderNeeds:0});
// A quiet background row is quiet, never "1 of them in the background".
assert.deepEqual(runningRows({nodes:[{id:'q',source:'sessions',state:'working',background:true,startedAt:iso(3600e3),lastActivityAt:iso(15*60e3)}]},now).counts,{working:0,waitingOn:0,needs:0,quiet:1,older:0,background:0,olderNeeds:0});
assert.deepEqual(recent.map(r=>r.id),['d']);
assert.equal(quietFor({lastActivityAt:iso(5000)},now),5000); assert.equal(quietFor({},now),null);
assert.equal(QUIET_AFTER_MS,600000);
assert.equal(observationTime({at:iso(0),sources:[{id:'sessions',available:true,at:iso(12*60e3)},{id:'timers',available:true,at:iso(2e3)},{id:'missions',available:false,at:iso(3600e3)}]}),now-12*60e3);
assert.equal(observationTime({at:iso(0),sources:[]}),now); assert.equal(observationTime(null),null);
// A 12-minute-old snapshot of a row that was busy when it was taken is not a stuck row.
assert.equal(runningRows({nodes:[{id:'s',source:'sessions',state:'working',startedAt:iso(3600e3),lastActivityAt:iso(12*60e3+5e3)}]},now-12*60e3).live[0].stuck,false);
console.log(JSON.stringify({needsYouFirst:true,silentWorkingRowQuiet:true,unknownClockNeverStuck:true,silentTimerNeverStuck:true,quietMeasuredAsOfObservation:true,recentWithinHourOnly:true,olderFoldedAfterDay:true}));
"""
        result=subprocess.run(['node','--input-type=module','-e',script],cwd=repo,capture_output=True,text=True,encoding='utf-8',timeout=30)
        assert result.returncode==0,result.stderr
        return {'autopilotRow':{'state':run['state'],'progress':run['progress'],'stop':run['actions']['stop']},'timerRow':{'state':clock['state'],'stop':clock['actions']['stop']},
                'sources':sorted(sources),**json.loads(result.stdout),'boundary':'Scratch autopilot file and timer over the real aggregate; no model run'}
    finally:
        broker.close()
        service.close()


def running_routines(root):
    """Routine runs join the live graph: the step they are on, a capacity wait, a restart that stranded them, and a Stop that reaches the run."""
    import subprocess
    import threading
    from .agents_overview import overview, check_graph
    from . import neyvia_workflows as wf
    from .proofs_local_session_fixture import service_for
    service,broker,transport = service_for(root)
    release=threading.Event(); workers=[]
    try:
        document={'id':'night-test-routine','title':'NIGHT TEST routine','inputs':{},'steps':[
            {'id':'read','title':'Read the brief','kind':'tool','tool':'workspace.read','args':{'path':'brief.md'}},
            {'id':'draft','title':'Draft the notes','kind':'tool','tool':'workspace.read','args':{'path':'brief.md'}},
            {'id':'check','title':'Check the notes','kind':'tool','tool':'workspace.read','args':{'path':'brief.md'}}]}
        def made(status, request, step_states, session=''):
            run=wf.new_run(service, document, {}, session_id=session, request_id=request)
            for state,value in zip(run['steps'],step_states): state['status']=value
            run['status']=status
            wf.save_run(service, run)
            return run['runId']
        def alive(run_id):  # the run's worker thread in this process, as wf.launch registers it
            worker=threading.Thread(target=release.wait,daemon=True); worker.start(); workers.append(worker)
            with wf._LOCK: wf._ACTIVE[wf._stop_key(service, run_id)]=worker
        live=made('running','rt-live',['completed','running','pending'],session='chat-routine'); alive(live)
        waiting=made('waiting_capacity','rt-wait',['completed','retrying','pending']); alive(waiting)
        stranded=made('running','rt-stranded',['completed','running','pending'])  # on disk "running", no worker: the service restarted
        finished=made('completed','rt-done',['completed','completed','skipped'])
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            graph=overview(service)
            ids={row['id'] for row in graph['nodes']}
            if not graph.get('loading') and {'routine:'+r for r in (live,waiting,stranded,finished)}<=ids: break
            time.sleep(.05)
        else:
            raise AssertionError('Routine runs absent from the refreshed live graph: '+json.dumps(graph)[:2000])
        check_graph(graph)
        row=lambda r: next(n for n in graph['nodes'] if n['id']=='routine:'+r)
        a,b,c,d=row(live),row(waiting),row(stranded),row(finished)
        assert a['source']=='routines' and a['title']=='NIGHT TEST routine' and a['state']=='working' and a['activity']=='Draft the notes', json.dumps(a)
        assert a['progress']=={'done':1,'total':3} and a['actions']['stop']=={'kind':'routine','id':live} and a['sessionId']=='chat-routine' and a['actions']['chat'] is True, json.dumps(a)
        assert isinstance(a['lastActivityAt'],str) and a['isAgent'] is False, json.dumps(a)
        assert b['state']=='working' and b['activity']=='Waiting for model capacity, then retrying Draft the notes' and b['actions']['stop']=={'kind':'routine','id':waiting}, json.dumps(b)
        assert c['state']=='stopped' and 'Resume' in c['activity'] and c['actions']['stop'] is None, json.dumps(c)
        assert d['state']=='done' and d['progress']=={'done':3,'total':3} and d['actions']['stop'] is None, json.dumps(d)
        assert {s['id']:s['available'] for s in graph['sources']}.get('routines') is True, json.dumps(graph['sources'])
        # The pane's Stop for a routine row calls neyvia.workflow.stop with the run id; the run takes the request.
        stopped=wf.call(service,'neyvia.workflow.stop',{'runId':live})
        assert stopped['ok'] and wf.load_run(service,live)['stopRequested'] is True, json.dumps(stopped)[:600]
        repo=Path(__file__).resolve().parents[2]
        api=(repo/'web/src/neyvia/next/nxAgentsOverviewApi.js').read_text(encoding='utf-8')
        assert 'if (target.kind === "routine") return callTool("neyvia.workflow.stop", { runId: target.id });' in api
        script=r"""
import assert from 'node:assert/strict';
import { runningRows, SOURCE_NAMES } from './web/src/neyvia/next/nxAgentsOverviewModel.js';
const now=Date.now();
assert.equal(SOURCE_NAMES.routines,'Routines');
const rows=runningRows({nodes:[{id:'routine:x',source:'routines',state:'working',startedAt:new Date(now-60e3).toISOString(),lastActivityAt:new Date(now-5e3).toISOString()}]},now);
assert.equal(rows.live[0].sourceName,'Routines'); assert.equal(rows.live[0].word,'Working');
console.log(JSON.stringify({paneNamesRoutines:true}));
"""
        result=subprocess.run(['node','--input-type=module','-e',script],cwd=repo,capture_output=True,text=True,encoding='utf-8',timeout=30)
        assert result.returncode==0,result.stderr
        return {'live':{k:a[k] for k in ('state','activity','progress')},'capacity':b['activity'],'stranded':c['state'],'done':d['progress'],
                'stopRequested':True,**json.loads(result.stdout),'boundary':'Scratch workflow runs over the real aggregate; worker threads stand in for wf.launch, no model run'}
    finally:
        release.set()
        with wf._LOCK:
            for key in [k for k,v in wf._ACTIVE.items() if v in workers]: wf._ACTIVE.pop(key,None)
        broker.close()
        service.close()


def autopilot(root):
    from . import neyvia_autopilot as owner
    from .neyvia_workspace_tools import WorkspaceTools
    service = WorkspaceTools(root)
    try:
        from . import neyvia_manuals as manuals
        _,_,manual=manuals.get_manual('notes',root/'.neyvia')
        scope={entry['tool'] for chapter in manual['chapters'].values()
               for group in ('actions','checks') for entry in chapter[group].values()}
        rows = owner.catalog(service, None, scope)
        assert rows, 'Live scoped catalog has no notes procedure'
        row = rows[0]
        canonical = row['id']
        assert owner.resolve_manual_id('manuals/'+canonical+'.manual.json',rows)==canonical
        assert owner.resolve_manual_id('unknown-alias',rows,chapter=row['chapter'],procedure=row['procedure'])==canonical
        refused(lambda: owner.resolve_manual_id('nonexistent',rows))
        selected = {'id':'nonexistent','chapter':'missing','procedure':'missing','inputsJson':'{}',
                    'verify':{'tool':'','argsJson':'{}','path':'','op':'eq','expectedJson':'true'}}
        run = {'runId':uuid.uuid4().hex,'status':'planning','items':[],'startedAt':time.time(),'maxSeconds':60,'maxModelCalls':4,
               'models':[],'tokens':{},'efficiency':False,'text':'Select a live notes manual'}
        owner.save(service,run)
        calls=[]
        def provider(prompt,schema,folder,**kwargs):
            calls.append(deepcopy(schema))
            answer=deepcopy(selected)
            if len(calls)>1: answer.update({key:row[key] for key in ('id','chapter','procedure')})
            return {'answer':{'selection':answer,'guidance':'','reason':'finite catalog decision'},
                    'model':'local-selection-fixture','tokens':{},'elapsedMs':0,'receiptPath':''}
        with patch('grant_agent.autopilot_model.decide',provider):
            answer=owner.selection_model(service,run,'frontier','Select a grounded procedure',owner.RECOVERY,rows)
        assert answer['selection']['id']==canonical and len(calls)==2 and len(run['manualSelectionRetries'])==1
        assert all(set(call['properties']['selection']['properties']['id']['enum'])=={'',*[r['id'] for r in rows]} for call in calls)
        assert len(run['models'])==2 and not run.get('items'), 'Selection must not dispatch or replay effects'
        return {'catalogIds':sorted({r['id'] for r in rows}),'aliasResolved':True,'invalidSelectionCalls':len(calls),
                'budgetAccounted':len(run['models']),'effectsDispatched':0,'boundary':'Live scoped manual catalog and production planner accounting; finite decision transport fixture'}
    finally:
        service.close()


def memory(root):
    from .cue_memory import MemoryContext
    from .neyvia_memory_tools import launcher_scope, launcher_context
    host, project, runtime = root/'host', root/'project', root/'chat-runtime'
    context=MemoryContext(host,'fixture-owner',project,source_id='fixture-chat')
    stream=io.StringIO(); handler=logging.StreamHandler(stream)
    logger=logging.getLogger('grant_agent.neyvia_memory_tools');logger.addHandler(handler)
    try:
        with patch.dict(os.environ,{'NEYVIA_MEMORY_HOST_ROOT':str(host),'NEYVIA_MEMORY_SCOPE':launcher_scope(context)}):
            admitted=launcher_context(runtime,project=project)
            assert admitted==context and admitted.root==host.resolve()
            # A chat outside its launch project loads no other project's memory (5 Nov).
            fallback=launcher_context(runtime,project=root/'other-project')
            assert fallback is None
            with patch.dict(os.environ,{'NEYVIA_MEMORY_HOST_ROOT':str(runtime)}):
                assert launcher_context(runtime,project=project) is None
            for invalid in ('{','[]','null',json.dumps({'root':str(host),'owner':'','project_path':str(project)})):
                with patch.dict(os.environ,{'NEYVIA_MEMORY_SCOPE':invalid}):
                    assert launcher_context(runtime,project=project) is None
        assert all(value not in stream.getvalue() for value in ('fixture-owner',str(host),str(project),'fixture-chat'))
        with patch.dict(os.environ,{'NEYVIA_MEMORY_SCOPE':''}): assert launcher_context(runtime) is None
        return {'trustedHostBound':True,'separateRuntimeAccepted':True,'otherProjectLoadsNothing':True,'mismatchedAndMalformedDisabled':5,'contentFreeLog':stream.getvalue().splitlines()}
    finally:
        logger.removeHandler(handler)


def comments(root):
    from .neyvia_comments import Store, call
    from .proofs_local_session_fixture import service_for
    service,broker,transport=service_for(root)
    try:
        row=call(service,'comments.add',{'target':'fixture.txt','targetKind':'artifact','anchor':{'kind':'text','path':'fixture.txt','startLine':1,'endLine':1},'text':'Verify this change'})['comment']
        call(service,'comments.edit',{'id':row['id'],'text':'Read the changed file','expectedRevision':1})
        refused(lambda: call(service,'comments.edit',{'id':row['id'],'text':'stale','expectedRevision':1}))
        store=Store(root)
        for table in ('events','deliveries'):
            with store.connect(write=True) as db:
                if table=='deliveries': store.record(db,'append-only','fingerprint','failed',{'ok':False})
            for operation in ('UPDATE '+table+' SET seq=seq','DELETE FROM '+table):
                refused(lambda: _sql(store,operation), (sqlite3.IntegrityError,))
        # The existing broker is a finite local receiver here: acceptance comes
        # from a real persisted connected-session turn, never an invented send.
        result=call(service,'comments.send',{'id':row['id'],'requestId':'comments-success',
                    'newSession':{'app':'codex','cwd':str(root)}})
        assert result['ok'] and result['runId']
        replay=call(service,'comments.send',{'id':row['id'],'requestId':'comments-success',
                    'newSession':{'app':'codex','cwd':str(root)}})
        assert replay['replayed'] and replay['messageId']==result['messageId']
        with patch.object(broker,'send',side_effect=RuntimeError('controlled receiver rejection')):
            args={'id':row['id'],'requestId':'comments-failure','sessionId':'fixture-session'}
            refused(lambda: call(service,'comments.send',args))
            refused(lambda: call(service,'comments.send',args))
        call(service,'comments.delete',{'id':row['id']})
        assert not call(service,'comments.list',{})['comments']
        persisted=Store(root)
        with persisted.connect() as db:
            latest=persisted.get(db,row['id']); count=db.execute('SELECT COUNT(*) FROM events').fetchone()[0]
            assert latest['status']=='deleted' and count>=4
            assert persisted.delivery(db,'comments-failure')['state']=='failed'
        return {'events':count,'tombstonePersisted':True,'immutableTables':2,'acceptedDelivery':result['runId'],
                'replaySameReceipt':True,'failedRetryRefused':True,'boundary':'Actual comment store and broker with finite local adapter; no external session send'}
    finally:
        broker.close()
        service.close()


def _sql(store,statement):
    with store.connect(write=True) as db: db.execute(statement)



def film_presentation(root):
    """Exercise the shipped transcript parser and pure presentation owners."""
    import subprocess
    from .connected_sessions.claude_transcript import ItemStore
    envelope = '<agent-message from="Pear">[Subagent hand-back] internal authority. The report follows:\n  Retained report bytes.</agent-message>'
    notification = '<task-notification><task-id>helper-2</task-id><status>failed</status><result>Exact failure report</result></task-notification>'
    path=root/'transcript.jsonl'
    path.write_text(''.join(json.dumps({'type':'user','uuid':str(i),'timestamp':'2026-10-09T10:00:00Z','message':{'role':'user','content':[{'type':'text','text':text}]}})+'\n' for i,text in enumerate((envelope,notification,'Human request'))),encoding='utf-8')
    store=ItemStore(path,'film-fixture',str(root));store.refresh()
    notices=[item for item in store.items if item.kind=='notice' and item.data.get('report')]
    assert [(x.data['helper'],x.data['report']) for x in notices]==[('Pear','Retained report bytes.'),('helper-2','Exact failure report')]
    assert notices[1].data['level']=='error' and not any('internal authority' in json.dumps(item.data) for item in store.items)
    assert [item.data['text'] for item in store.items if item.kind=='user']==['Human request']
    store.refresh();assert len([item for item in store.items if item.data.get('report')])==2
    repo=Path(__file__).resolve().parents[2]
    script = r"""
import assert from 'node:assert/strict';
import { visibleTranscriptItems } from './web/src/neyvia/next/nxTransparencyModel.js';
import { stripView } from './web/src/neyvia/next/nxLayaModel.js';
const notice=id=>({id,kind:'reasoning',data:{exposure:'not_reported'}});
const items=[{id:'u1',kind:'user',data:{text:'Go on'}},notice('n1'),notice('n2'),{id:'shared',kind:'reasoning',data:{exposure:'shared',summary:'Kept'}},{id:'u2',kind:'user',data:{text:'Go on'}},notice('n3'),{id:'tool',kind:'tool',data:{status:'ok'}},{id:'withheld',kind:'reasoning',data:{exposure:'withheld',hidden:true}}];
for(const level of ['everything','summaries','minimal']) {
 const result=visibleTranscriptItems(items,level);
 assert.ok(result.some(x=>x.id==='withheld'));
 assert.ok(!result.some(x=>x.id==='n2'));
 if(level!=='minimal') {assert.ok(!result.some(x=>x.id==='n3')); assert.ok(result.some(x=>x.id==='shared'));}
}
for(const savings of [0,null,undefined,-1]) {
 const v=stripView({totals:{answered:0,escalated:3,tokensKeptOut:savings},service:{ready:true}});
 assert.equal(v.text,'LAYA 0/3'); assert.equal(v.tone,'green');
}
assert.equal(stripView({totals:{answered:2,escalated:1,tokensKeptOut:25},service:{ready:true}}).text,'LAYA 2/3 · 25 tokens kept out');
assert.equal(stripView(null).text,'LAYA —');
console.log(JSON.stringify({quietTurnDeduplicated:true,visibleToolsSuppressNotice:true,withheldPreserved:true,zeroSavingsHidden:true,positiveSavingsKept:true}));
"""
    result=subprocess.run(['node','--input-type=module','-e',script],cwd=repo,capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert result.returncode==0,result.stderr
    return {'parserNotices':len(notices),'humanBubbles':1,'refreshIdempotent':True,**json.loads(result.stdout)}


def film_usage(root):
    from datetime import datetime,timezone
    from types import SimpleNamespace
    from .connected_sessions.claude_usage import ClaudeTranscriptUsage
    from .nightshift_ledger import recover_claude_usage
    start=datetime(2026,10,9,10,tzinfo=timezone.utc);end=datetime(2026,10,9,11,tzinfo=timezone.utc)
    def record(identity,stamp,inp=10):
        return {'type':'assistant','timestamp':stamp,'message':{'id':identity,'model':'claude-haiku-5-5','usage':{'input_tokens':inp,'output_tokens':4,'cache_read_input_tokens':20,'cache_creation_input_tokens':3}}}
    path=root/'session.jsonl';child=path.with_suffix('')/'subagents'/'child.jsonl';child.parent.mkdir(parents=True)
    rows=[record('outside','2026-10-09T09:00:00Z'),record('main','2026-10-09T10:10:00Z'),record('main','2026-10-09T10:10:00Z')]
    path.write_text(''.join(json.dumps(row)+'\n' for row in rows),encoding='utf-8')
    child.write_text(json.dumps(record('child','2026-10-09T10:20:00Z',5))+'\n'+json.dumps(record('late','2026-10-09T12:00:00Z'))+'\n',encoding='utf-8')
    usage=ClaudeTranscriptUsage(start,end);observed=usage.poll(path)
    assert observed['requests']==2 and observed['inputTokens']==61 and observed['cachedInputTokens']==40 and observed['cacheCreationInputTokens']==6 and observed['totalTokens']==69
    assert usage.poll(path) is None
    empty=root/'missing.jsonl';assert ClaudeTranscriptUsage(start,end).poll(empty) is None
    dbpath=root/'attempts.sqlite3'
    def connect():return sqlite3.connect(dbpath)
    with connect() as db:
        db.execute('CREATE TABLE attempts(run_id TEXT PRIMARY KEY,usage TEXT,finished TEXT)');db.execute('INSERT INTO attempts VALUES(?,?,?)',('saved',None,end.isoformat()))
    saved={'sessionId':'exact-session','state':'completed','startedAt':start.isoformat(),'updatedAt':end.isoformat()}
    def locate(identity):
        assert identity=='exact-session';return None,path
    service=SimpleNamespace(connect=connect,broker=SimpleNamespace(store=SimpleNamespace(load=lambda identity:saved if identity=='saved' else None),_adapter=lambda app:SimpleNamespace(_locate=locate)))
    row={'harness':'claude-code','finished':end.isoformat(),'run_id':'saved'}
    assert recover_claude_usage(service,row,{})==observed
    with connect() as db:assert json.loads(db.execute('SELECT usage FROM attempts').fetchone()[0])==observed
    assert recover_claude_usage(service,{**row,'run_id':'absent'}, {})=={}
    assert recover_claude_usage(service,{**row,'finished':None}, {})=={}
    return {'usage':observed,'exactSessionWindowRecovered':True,'missingAndUnfinishedRemainUnknown':True,'durableUsageVerified':True}

CASES=(('agents.live-overview',agents),('agents.running-now',running_now),('agents.running-routines',running_routines),('autopilot.live-manual-selection',autopilot),
       ('memory.launcher-host-binding',memory),
       (('transparency.helper-reports','transparency.quiet-unreported','efficiency.laya-zero-savings'),film_presentation),
       ('nightshift.claude-session-usage',film_usage),(('comments.append-only','comments.send'),comments))


def self_check(scratch):
    from .contract_gate import wants
    scratch=Path(scratch);cases=[]
    for identities,action in CASES:
        identities=[identities] if isinstance(identities,str) else list(identities)
        active=[identity for identity in identities if wants(identity)]
        if not active: continue
        root=scratch/str(uuid.uuid4());root.mkdir(parents=True)
        try:
            observed=action(root)
            cases.append({'id':active[0],'contracts':active,'ok':True,'observed':observed})
        except Exception as error:
            cases.append({'id':active[0],'contracts':active,'ok':False,'error':type(error).__name__+': '+str(error)})
    return {'ok':bool(cases) and all(case['ok'] for case in cases),'cases':cases,
            'contracts':[identity for case in cases if case['ok'] for identity in case['contracts']]}
