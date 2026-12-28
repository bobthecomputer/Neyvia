"""Private, loopback-only Mac comparison. Never start the installed service."""
import json, os, sys, time, threading, shutil, subprocess
from pathlib import Path
from http.server import ThreadingHTTPServer
from contextlib import contextmanager
from datetime import datetime, timezone

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
OUT = REPO / 'proof/astra-compare'
MODEL = 'gpt-6.3-astra'
ROUTE = 'neyvia-agent|openai-codex|' + MODEL
ROOT = Path(os.environ['WORK']).resolve()
assert ROOT.name.startswith('neyvia-cl-astra-') and ROOT.is_dir()

def utc():
    return datetime.now(timezone.utc).isoformat(timespec='milliseconds')

def clean(root):
    # Only the official app-server uses its existing profile. No sign-in material is copied.
    home, tmp = root/'home', root/'tmp'
    for d in (home,tmp): d.mkdir(parents=True,exist_ok=True)
    env = dict(PATH=os.environ['PATH'], HOME=str(home), TMPDIR=str(tmp), LANG='en_US.UTF-8',
               CODEX_HOME=os.environ.get('CODEX_HOME') or str(Path.home()/'.codex'),
               PYTHONDONTWRITEBYTECODE='1', PYTHONPATH=str(REPO/'src'), NEYVIA_CODEX_DETACHED='0',
               NEYVIA_PROOF_CREDENTIAL_GUARD='1', NEYVIA_CHAT_PREWARM='0', NEYVIA_SUMMARY_FILL='0', NEYVIA_TURN_CHECKER='0', NEYVIA_OPTIONS_PROPOSER='0')
    os.environ.clear()
    os.environ.update(env)
    os.chdir(root)
    sys.path.insert(0,str(REPO/'src'))

@contextmanager
def backend(root):
    from grant_agent import worker_wall
    from grant_agent.web_backend import FluxioWebBackend, make_handler
    from grant_agent.neyvia_ui_api import bind_backend
    from grant_agent.connected_sessions.broker import broker_for
    from grant_agent import neyvia_helpers
    state = root/'state'
    port = worker_wall.free_ports(1)[0]
    env = worker_wall.walled_env(dict(os.environ),state_root=state,port=port)
    assert not worker_wall.leaks(env,state)
    os.environ.clear()
    os.environ.update(env)
    (root/'static').mkdir(exist_ok=True)
    service = FluxioWebBackend(state, root/'static')
    bind_backend(service)
    with ThreadingHTTPServer(('127.0.0.1',port),make_handler(service)) as server:
        thread=threading.Thread(target=server.serve_forever,daemon=True)
        thread.start()
        broker=None
        try:
            worker_wall.own_service(env['NEYVIA_UI_BACKEND_URL'],state)
            broker=broker_for(state,service)
            neyvia_helpers._require_native_codex_account(broker)
            assert neyvia_helpers._check_model(broker,'neyvia','neyvia',ROUTE,'persistent')==ROUTE
            yield broker,dict(port=port,wall=worker_wall.walled_id(state),model=ROUTE,effort='persistent')
        finally:
            if broker: broker.close()
            server.shutdown()
            thread.join(3)

def connection(notify=lambda *_:None):
    from grant_agent.connected_sessions.codex_rpc import AppServerConnection, resolve_command
    def refuse(g,request,*_):
        conn.reject(g,request,'No interactive approvals')
    conn=AppServerConnection(resolve_command,on_notification=notify,on_server_request=refuse,client_name='astra-eval')
    return conn

def weekly(conn):
    limits=conn.request('account/rateLimits/read',{},timeout=15)['rateLimits']
    assert limits.get('ordinaryUsageAllowed') is not False
    week=next(x for x in [limits.get('primary'),limits.get('secondary')] if x and x['windowDurationMins']==10080)
    return dict(at=utc(),used=week['usedPercent'],reset=week['resetsAt'])

if __name__=='__main__':
    clean(ROOT)
    conn=connection()
    try:
        print(weekly(conn),flush=True)
        with backend(ROOT) as (_,info): print(info,flush=True)
    finally: conn.close()
