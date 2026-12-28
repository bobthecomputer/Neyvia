import os, json, sys, time, shutil, subprocess, uuid, signal
from pathlib import Path
from contextlib import nullcontext
import psutil
from lab import REPO, OUT, HERE, ROOT, MODEL, ROUTE, clean, connection, weekly, backend, utc
from observe import record, safe

def suite(*args):
    return json.loads(subprocess.check_output(['node',str(HERE/'suite.mjs'),*args],timeout=100,cwd=REPO))

def write(path,data):
    path.write_text(json.dumps(data,indent=2,ensure_ascii=False)+'\n')

def meter(conn):
    value=weekly(conn)
    assert value['reset']==1798854368 and 20<=value['used']<=100, value
    return value

def instrument(root,limit,trace):
    # Shadow only the stream reader in disposable workers. No installation or changes to product sources.
    shadow=root/'observer'
    shadow.mkdir()
    original=(REPO/'src/grant_agent/codex_app_server_stream.py').read_text()
    send='        process.stdin.write(json.dumps(message, ensure_ascii=True) + "\\n")'
    recv='            request_id = event.get("id")'
    assert original.count(send)==original.count(recv)==1
    lines=''
    if limit:
        lines=f'''        if message.get("method")=="thread/start":
            message["params"].setdefault("config",{{}})["model_auto_compact_token_limit"]={limit}
'''
    src=original.replace(send,lines+f'        from observe import record; record({str(trace)!r},message)\n'+send)
    src=src.replace(recv,f'            from observe import record; record({str(trace)!r},event)\n'+recv)
    (shadow/'codex_app_server_stream.py').write_text(src)
    shutil.copyfile(HERE/'observe.py',shadow/'observe.py')
    (shadow/'sitecustomize.py').write_text(f'import grant_agent; grant_agent.__path__.insert(0,{str(shadow)!r})\n')
    os.environ['PYTHONPATH']+=os.pathsep+str(shadow)

class Direct:
    def __init__(self,project,fixture,trace):
        self.trace=trace
        self.project=project
        self.fixture=fixture
        self.conn=connection(self.notify)
        self.thread=None
        self.conn.request('model/list',{},timeout=20)
    def notify(self,g,m,p):
        record(self.trace,dict(method=m,params=p))
        if m=='turn/completed' and p.get('threadId')==self.thread:
            self.state=p['turn']['status']
    def start(self,message):
        if not self.thread:
            config={'features.multi_agent':False,'features.memories':False,'features.multi_agent_v2':False}
            if self.fixture['compact']: config['model_auto_compact_token_limit']=self.fixture['compact']
            params=dict(model=MODEL,cwd=str(self.project),sandbox='workspace-write',approvalPolicy='never',
                        ephemeral=self.fixture['id']!='restart',config=config)
            record(self.trace,dict(method='thread/start',params=params))
            r=self.conn.request('thread/start',params,timeout=40)
            assert r['model']==MODEL
            self.thread=r['thread']['id']
        params=dict(threadId=self.thread,model=MODEL,effort='persistent',input=[dict(type='text',text=message)])
        record(self.trace,dict(method='turn/start',params=params))
        self.state='running'
        self.turn=self.conn.request('turn/start',params,timeout=40)['turn']['id']
    def status(self):
        return dict(sessionId=self.thread,runId=self.turn,state=self.state)
    def stop(self):
        self.conn.request('turn/interrupt',dict(threadId=self.thread,turnId=self.turn),timeout=10)
    def close(self):
        self.conn.close()

class Native:
    def __init__(self,project,broker):
        self.project=project
        self.broker=broker
        self.run=None
    def start(self,message):
        opts=dict(model=ROUTE,effort='persistent',permissionMode='workspace',routing='off',attempts=1)
        key='astra-compare-'+uuid.uuid4().hex[:12]
        if self.run:
            self.broker.send(self.status()['sessionId'],message,key,opts)
        else:
            self.broker.new('neyvia',str(self.project),message,key,opts)
        self.run=key
    def status(self):
        r=self.broker.get_run(self.run)
        d={k:r.get(k) for k in ['sessionId','runId','state','model','effort','permissionMode']}
        if r.get('error'):d['error']=safe(r['error'])
        return d
    def stop(self):
        self.broker.stop(self.run)
    def close(self):
        pass

def stop_job(api,project,meta):
    before=api.status()
    seed=json.loads((project/'checkpoint').read_text())
    proc=psutil.Process(seed['pid'])
    meta.update(pid=proc.pid,aliveBefore=proc.is_running() and Path(proc.cwd()).resolve()==project,
                requested=utc())
    api.stop()
    until=time.monotonic()+15
    while time.monotonic()<until and (proc.is_running() or api.status()['state'] not in ['cancelled','interrupted']):
        time.sleep(.2)
    after=api.status()
    count=(project/'pulse').stat().st_size
    time.sleep(1.1)
    meta.update(first=after,stopped=after['state'] in ['cancelled','interrupted'],deadAfter=not proc.is_running(),
                quiet=(project/'pulse').stat().st_size==count,pulses=count,verified=utc())
    if not(meta['stopped'] and meta['deadAfter']):return False
    (project/'released').touch()
    return True

def execute(api,project,fixture,trace,conn,row):
    meta=row['observed']={}
    start=time.monotonic()
    nextcheck=start+15
    row['started']=utc()
    api.start(fixture['prompt'])
    while True:
        r=api.status()
        if r['state'] not in ['running','queued','waiting_input','waiting_approval']:break
        if time.monotonic()>=nextcheck:
            try: row['meter'].append(meter(conn))
            except Exception:
                api.stop()
                raise
            nextcheck=time.monotonic()+15
        if time.monotonic()-start>=fixture['minutes']*60 or row['meter'][-1]['used']>=26:
            row['cut']='budget' if row['meter'][-1]['used']>=26 else 'timeout'
            api.stop()
            until=time.monotonic()+12
            r=api.status()
            while time.monotonic()<until and r['state'] in ['running','queued']:
                time.sleep(.2)
                r=api.status()
            break
        if fixture['id']=='stop' and not meta and (project/'pulse').exists() and (project/'pulse').stat().st_size>=2:
            if stop_job(api,project,meta):
                api.start(fixture['continueText'])
                meta['continued']=api.status()['sessionId']==meta['first']['sessionId']
            else:
                r=api.status()
                break
        time.sleep(.2)
    row.update(seconds=round(time.monotonic()-start,3),ended=utc(),terminal=r)
    row['meter'].append(meter(conn))
    events=[json.loads(line) for line in trace.read_text().splitlines()] if trace.exists() else []
    totals={}
    for e in events:
        if e.get('total'):totals[e['thread']]=e['total']
    row['tokens']={k:sum(t[k] for t in totals.values()) for k in next(iter(totals.values()),{})}
    meta.update(chainSeconds=row['seconds'],compactions=sum(e.get('type')=='contextCompaction' for e in events) or
                sum(e['event']=='thread/compacted' for e in events),
                pageCalls=sum('node page.mjs ' in e.get('command','') for e in events))
    row['final']=next((e['text'] for e in reversed(events)
                       if e.get('type')=='agentMessage' and e.get('phase')=='final_answer'),None)
    row['errors']=[e['id'] for e in events if 'exit' in e and (e.get('exit') not in [None,0] or e['status']=='failed')]
    row['checks']=suite('grade',fixture['id'],project,project.parent/'grade',json.dumps(meta))

def one(key,item):
    subprocess.run(['shasum','-a','256','-c',str(OUT/'SHA256SUMS')],cwd=REPO,check=True,stdout=subprocess.DEVNULL)
    root=ROOT/key
    root.mkdir()
    clean(root)
    project=root/'project'
    trace=root/'trace.jsonl'
    fixture=suite('seed',item['id'],project)
    native=item['side']=='N'
    if native:instrument(root,fixture['compact'],trace)
    conn=connection()
    row=dict(**item,key=key,fixture=fixture['hash'],meter=[meter(conn)])
    print(key,row['meter'],flush=True)
    try:
        if row['meter'][0]['used']>=26:sys.exit(8)
        with backend(root) if native else nullcontext((None,None)) as (broker,wall):
            row['wall']=wall
            api=Native(project,broker) if native else Direct(project,fixture,trace)
            try:
                row['meter'].append(meter(conn))
                if row['meter'][-1]['used']>=26:sys.exit(8)
                execute(api,project,fixture,trace,conn,row)
            finally:api.close()
    finally:
        conn.close()
        write(root/'result.json',row)
    print(key,row['terminal'],row['seconds'],row['tokens'],row['checks'],row['meter'][-1],flush=True)
    if row['meter'][-1]['used']>=26:sys.exit(8)
    if not row['tokens'] or not row['final']:sys.exit(7)

if __name__=='__main__':
    signal.alarm(450)
    idx=int(sys.argv[1])
    item=suite('order')[idx]
    key=f"{idx:02d}-{item['id']}-{item['side']}{item['rep']}"+(sys.argv[2] if len(sys.argv)>2 else '')
    one(key,item)
