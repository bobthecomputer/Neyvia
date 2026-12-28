"""Disposable sidebar fixture service; --real-codex enables one explicitly requested live run.

Uses production HTTP/broker/rendering. Fixed rows are fixtures, never provider-run proof.
"""
from pathlib import Path
import argparse
from datetime import datetime, timezone, timedelta
import json
import os
import sys
import time

repo=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(repo/'src'))
parser=argparse.ArgumentParser(); parser.add_argument('--root',default='/tmp/nx-scratch');parser.add_argument('--port',type=int,default=48500);parser.add_argument('--real-codex',action='store_true');args=parser.parse_args()
root=Path(args.root).resolve()
if not str(root).startswith('/tmp/nx-') or args.port==47881: raise ValueError('Use /tmp/nx-* disposable state and a scratch port')
os.environ.update(NEYVIA_UI_STATE_ROOT=str(root),NEYVIA_NO_NETWORK_JOIN='1',NEYVIA_TOOL_AUTO_UPDATE='0',NEYVIA_COORDINATOR_AUTOSTART='0',FLUXIO_WATCHDOG_AUTOSTART='0',NEYVIA_SUMMARY_FILL='0',FLUXIO_LOCAL_SESSION_BOOTSTRAP='1',NEYVIA_CODEX_DETACHED='0')
from grant_agent.web_backend import FluxioWebBackend,_HandshakeSafeThreadingHTTPServer,make_handler
from grant_agent.connected_sessions import broker as bm
from grant_agent.connected_sessions.broker import ConnectedBroker,_LiveRun
from grant_agent.connected_sessions.model import SessionSummary,Capabilities,Item,ItemsPage,ContextUsage
from grant_agent.connected_sessions.registry import make_session_id
from grant_agent.proofs_local_session_fixture import LocalTransport
from grant_agent.external_chat_inventory import _host
from grant_agent.agent_questions import request_question
from grant_agent.ui_command_bus import bus_for

def iso(seconds=0): return (datetime.now(timezone.utc)-timedelta(seconds=seconds)).isoformat()
now=iso();host=_host()['deviceId']; ids={}
project_base=repo.parent/'n6-sidebar-projects'
import subprocess
for name in ['Atlas','Checkout','Field notes']:
    directory=project_base/name;directory.mkdir(parents=True,exist_ok=True)
    subprocess.run(['git','init','--quiet',str(directory)],check=True)
class Rows(LocalTransport):
    def __init__(self,app): super().__init__(root,app);self.items={}
    def add(self,key,title,status,age=0,project='Atlas',text='The saved report is ready.'):
        sid=make_session_id(self.app,host,'n6-proof-'+key);ids[key]=sid;at=iso(age)
        self.sessions[sid]=SessionSummary(id=sid,app=self.app,title=title,status=status,updated_at=at,created_at=iso(age+60),
            cwd=str(project_base/project),project=project,git_branch='proof',model='gpt-6' if self.app!='claude-code' else 'claude-opus-4-6',
            last_user_at=iso(age+60),last_assistant_at=at,status_since=at,
            category='hybrid' if self.app=='neyvia' else 'connected',runtime='codex' if self.app=='neyvia' else None,
            capabilities=Capabilities(questions=True))
        self.items[sid]=[Item(id=key+'-u',seq=1,kind='user',at=iso(age+60),data={'text':'Check the report and keep the result.'}),
                         Item(id=key+'-a',seq=2,kind='assistant',at=at,data={'text':text})]
        return sid
    def read(self,sid,**kwargs): return ItemsPage(self.sessions[sid],self.items[sid],ContextUsage())
    def live_status(self): return {sid:(s.status,'app') for sid,s in self.sessions.items() if s.status=='working'}
    def running_sessions(self): return [s for s in self.sessions.values() if s.status=='working']

claude=Rows('claude-code');native=Rows('neyvia');codex_rows=Rows('codex');open_code=Rows('opencode')
for i in range(5):native.add('old'+str(i),'Older notes · '+['Travel options','Release notes','Layout ideas','Research links','Weekly recap'][i],'waiting_input',age=7*86400)
claude.add('claude','Checkout · Checking the phone layout','working',age=25,project='Checkout',text='Checking the checkout layout on a narrow screen.')
codex_rows.add('codex','Atlas · Comparing reconnect logs','working',age=8,text='Comparing the reconnect logs from both devices.')
native.add('native','Field notes · Preparing the comparison','working',age=15,project='Field notes',text='Preparing a comparison from the recorded sources.')
pending=native.add('question','Checkout · Choose the test device','waiting_input',age=2,project='Checkout',text='Which device should I use for the final check?')
stale=native.add('stale','Atlas · Previous approach','waiting_input',age=3*86400,text='The chat continued with the simpler approach.')
done=native.add('done','Atlas · Reconnect report saved','idle',age=40,text='Both reconnect checks passed. The comparison report is saved.')
pinned=native.add('pinned','Today’s priorities','idle',age=600,project='Field notes')

if args.real_codex:
    from grant_agent.connected_sessions.codex import CodexAdapter
    class Mixed:
        app='codex'
        def __init__(self):self.real=CodexAdapter(state_root=root,detached=False);self.owned=set()
        def __getattr__(self,name):return getattr(self.real,name)
        def list_sessions(self,**kwargs):
            real=[s for s in self.real.list_sessions(**kwargs) if s.id in self.owned]
            return list(codex_rows.sessions.values())+real
        def read(self,sid,**kwargs):return codex_rows.read(sid,**kwargs) if sid in codex_rows.sessions else self.real.read(sid,**kwargs)
        def live_status(self):return {**codex_rows.live_status(),**{sid:v for sid,v in self.real.live_status().items() if sid in self.owned}}
        def running_sessions(self):return codex_rows.running_sessions()+[s for s in self.real.running_sessions() if s.id in self.owned]
        def start_turn(self,*pos,**kwargs):
            original=kwargs['emit']
            def emit(event):
                sid=event.get('sessionId') or (event.get('session') or {}).get('id')
                if sid:self.owned.add(sid)
                original(event)
            kwargs['emit']=emit
            sid=self.real.start_turn(*pos,**kwargs);self.owned.add(sid);return sid
    codex=Mixed()
else:codex=codex_rows
# Fixed rows do not request a separate summary model; live work is proved from its own events.
from grant_agent import connected_story_summary
connected_story_summary.summary=lambda *args, **kwargs: {'sentences':[], 'state':'ready','complete':False}
backend=FluxioWebBackend(root,repo/'web/dist')
broker=ConnectedBroker(root,backend=backend,adapters={'codex':codex,'claude-code':claude,'neyvia':native,'opencode':open_code},load_defaults=False,autostart=False,list_ttl=.5)
bm._BROKERS[os.path.normcase(str(root))]=broker
bus=bus_for(root);bus.update('projects',{str(project_base/p):{'name':p,'path':str(project_base/p)} for p in ['Atlas','Checkout','Field notes']});bus.update('sessions',{pinned:{'pinned':True}})
def record(sid,state,age=0,pending_request=None):
    rid='n6-'+sid.rsplit(':',1)[-1]+'-'+str(os.getpid())
    data={'runId':rid,'sessionId':sid,'app':sid.split(':')[1],'state':state,'startedAt':iso(age+60),'updatedAt':iso(age),'pendingRequest':pending_request,'canStop':False,'canSteer':False,'taskText':'Check the report','model':'gpt-6'}
    live=_LiveRun(data,{'neyvia':native,'codex':codex,'claude-code':claude}[data['app']],'send')
    broker.store.claim(data,rid,None,is_free=lambda _:True,register=lambda:broker._live.__setitem__(rid,live),unregister=lambda:None)
    broker.store.save(data)
    if state not in {'running','waiting_input'}:broker._live.pop(rid,None)
    return data
for key in ['claude','codex','native']:
    record(ids[key],'running')
    adapter={'claude':claude,'codex':codex_rows,'native':native}[key]
    adapter.items[ids[key]].append(Item(id=key+'-tool',seq=3,kind='tool',at=iso(5),data={
        'title':{'claude':'Checking the phone layout','codex':'Comparing reconnect logs','native':'Reading the recorded sources'}[key],
        'category':'read','status':'running'}))
request={'requestId':'n6-live-question','kind':'question','title':'Which device should I use for the final check?','questions':[{'id':'device','question':'Which device should I use for the final check?','options':[{'label':'Phone'},{'label':'Desktop'}]}]}
record(pending,'waiting_input',pending_request=request)
record(stale,'completed',age=3*86400);record(done,'completed',age=40)
# These are intentionally obsolete durable questions to prove automatic cleanup.
for sid in [stale]+[ids['old'+str(i)] for i in range(5)]:
    try: request_question(root,sid,'Choose an approach' if sid==stale else 'Keep these old notes?',['Keep','Skip'])
    except ValueError:pass
(root/'n6-fixture.json').write_text(json.dumps({'sessions':ids,'boundary':'Fixed cross-provider rows plus optional real Codex runs. Fixture work is not real provider evidence.'},indent=2))
server=_HandshakeSafeThreadingHTTPServer(('127.0.0.1',args.port),make_handler(backend))
print('Scratch sidebar service ready',flush=True)
try:server.serve_forever()
finally:broker.close();server.server_close()
