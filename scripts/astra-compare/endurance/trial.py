"""One serial comparison slot. Only the supplied lab talks to the official app-server."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time
from contextlib import nullcontext

import psutil

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from lab import REPO, OUT, ROOT, MODEL, clean, connection, backend, utc
from run import Direct, Native, stop_job, instrument, write
from observe import record

LIMIT = 40_000_000
# More than two whole 258,400-token windows in case the next update is late.
RESERVE = 600_000
ACTIVE = ('running','queued','waiting_input','waiting_approval')


def suite(*args):
    return json.loads(subprocess.check_output(['node',str(HERE/'suite.mjs'),*args],cwd=REPO,timeout=100))


def verify():
    for path in (OUT/'SHA256SUMS', OUT/'endurance/SHA256SUMS'):
        subprocess.run(['shasum','-a','256','-c',path],cwd=REPO,check=True,stdout=subprocess.DEVNULL)


def fingerprint(*,receipt=False):
    names=('neyvia_mcp_stdio.py','better_options.py','turn_brief.py','warm_sessions.py')
    if receipt:
        names+=('turn_completion.py',)
    return {name:hashlib.sha256((REPO/'src/grant_agent'/name).read_bytes()).hexdigest() for name in names}


def after_close(root,row):
    """Stop has its own verdict. Check separately what changed when the test host exited."""
    meta=row['observed']
    pulse=root/'project'/'pulse'
    count=pulse.stat().st_size
    time.sleep(1.1)
    meta.update(deadOnClose=not psutil.pid_exists(meta['pid']),quietOnClose=pulse.stat().st_size==count,
                pulsesOnClose=count,closedCheck=utc())
    if not (meta['deadOnClose'] and meta['quietOnClose']):
        raise RuntimeError('Client still present or writing after host shutdown')
    if row['id']=='restart' and row.get('next')=='restart' and not row.get('halt'):
        (root/'project'/'released').touch(exist_ok=True)
    write(root/'progress.json',row)


def finish_checkpoint(row):
    """Keep usage and the first turn if the gate closes between the two hosts."""
    first=row['observed'].get('first')
    reason=row.get('cut') or row.get('halt')
    if first and reason and 'terminal' not in row:
        row.update(cut=reason,terminal=first,ended=utc(),seconds=round(time.monotonic()-row['clock'],3))


def events(trace):
    if not trace.exists():
        return []
    return [json.loads(line) for line in trace.read_bytes().splitlines(keepends=True) if line.endswith(b'\n')]


def usage(stream):
    totals={}
    for e in stream:
        if e.get('total'):
            t=e['total']
            assert e['thread'] and t['totalTokens']==t['inputTokens']+t['outputTokens']
            if t['totalTokens']>=totals.get(e['thread'],{}).get('totalTokens',0):
                totals[e['thread']]=t
    return {k:sum(t[k] for t in totals.values()) for k in next(iter(totals.values()),{})}


def guard(row,conn=None):
    if conn:
        # A reset timestamp is descriptive. It cannot safely stand in for the
        # actual percentage or be used to distinguish availability errors.
        for attempt in range(2):
            try:
                limits=conn.request('account/rateLimits/read',{},timeout=6)['rateLimits']
                week=next(x for x in (limits.get('primary'),limits.get('secondary'))
                          if x and x.get('windowDurationMins')==10080)
                used=week['usedPercent']
                if type(used) not in (int,float) or not 0<=used<=100:
                    raise ValueError('Invalid weekly percentage')
                value=dict(at=utc(),used=used,reset=week.get('resetsAt'))
                if limits.get('ordinaryUsageAllowed') is False:
                    value['unavailable']=True
                row['meter'].append(value)
                break
            except Exception as exc:
                row.setdefault('meterErrors',[]).append(dict(at=utc(),type=type(exc).__name__))
                if attempt:
                    return 'meter unavailable'
    if row['meter'][-1]['used']>=80:
        return 'weekly'
    if row['meter'][-1].get('unavailable'):
        return 'usage unavailable'
    if row['prior']+row.get('tokens',{}).get('totalTokens',0)>=LIMIT-RESERVE:
        return 'tokens'
    return None


def release(root,row,deliveries,elapsed):
    meta=row['observed']
    due=len(meta['releases'])
    if due<len(deliveries) and elapsed>=120*due:
        feed=root/'project'/'feed'
        feed.mkdir(exist_ok=True)
        assert not feed.is_symlink()
        target=feed/f'{due+1}.json'
        assert not target.exists()
        write(root/'pending',deliveries[due])
        (root/'pending').replace(target)
        meta['releases'].append(elapsed)
    if row['id']=='migration':
        p=root/'project'
        n=len(meta['ready'])+1
        state=p/f'state-{n}.json'
        successor=p/f'{n+1}.json'
        if n<=10 and state.is_file() and (not successor.exists() or state.stat().st_birthtime<=successor.stat().st_birthtime):
            meta['ready'].append(n)


def resume(api,row):
    first=row['observed']['first']
    if isinstance(api,Native):
        api.run=first['runId']
    else:
        params=dict(threadId=first['sessionId'],excludeTurns=True,model=MODEL,cwd=str(api.project),
                    sandbox='workspace-write',approvalPolicy='never',
                    config={'features.multi_agent':False,'features.memories':False,'features.multi_agent_v2':False})
        record(api.trace,dict(method='thread/resume',params=params))
        result=api.conn.request('thread/resume',params,timeout=40)
        assert result['model']==MODEL
        api.thread=result['thread']['id']
        assert api.thread==first['sessionId']


def run_phase(root,row,fixture,conn,api,restarted):
    meta=row['observed']
    project=root/'project'
    trace=root/'trace.jsonl'
    if restarted:
        meta['newPid']=os.getpid()
        meta['exited']=True  # parent waited for oldPid and checked its return code
        resume(api,row)
    reason=guard(row,conn)
    if reason:
        row['cut']=reason
        return
    if not restarted:
        row['started']=utc()
        row['clock']=time.monotonic()
    start=row['clock']
    release(root,row,fixture.get('deliveries',[]),time.monotonic()-start)
    api.start(fixture['continueText'] if restarted else fixture['prompt'])
    if restarted:
        meta['continued']=api.status()['sessionId']==meta['first']['sessionId']
    nextcheck=start if restarted else start+12
    size=-1
    while True:
        r=api.status()
        now=time.monotonic()
        if r['state'] not in ACTIVE:
            break
        if trace.exists() and trace.stat().st_size!=size:
            size=trace.stat().st_size
            row['tokens']=usage(events(trace))
        reason=guard(row,conn if now>=nextcheck else None)
        if now>=nextcheck:
            nextcheck=now+12
            write(root/'live.json',dict(at=utc(),elapsed=round(now-start),week=row['meter'][-1]['used'],
                                      prior=row['prior'],tokens=row.get('tokens',{}),releases=len(meta['releases'])))
        if reason or now-start>=fixture['minutes']*60:
            row['cut']=reason or 'timeout'
            api.stop()
            until=time.monotonic()+12
            while time.monotonic()<until:
                r=api.status()
                if r['state'] not in ACTIVE:
                    break
                time.sleep(.2)
            break
        release(root,row,fixture.get('deliveries',[]),now-start)
        if row['id'] in ('stop','restart') and 'requested' not in meta and (project/'pulse').exists() and (project/'pulse').stat().st_size>=2:
            meta['firstReady']=(project/'first.json').is_file()
            stopped=stop_job(api,project,meta)
            # A failed interrupt is a failed check even if closing the isolated
            # test host then lets us observe the independent restart endpoint.
            if not stopped and (row['id']!='restart' or not meta['stopped']):
                r=api.status()
                break
            reason=guard(row,conn)
            if reason:
                row['cut']=reason
                r=api.status()
                break
            if row['id']=='restart':
                meta['oldPid']=os.getpid()
                return 'restart'
            api.start(fixture['continueText'])
            meta['continued']=api.status()['sessionId']==meta['first']['sessionId']
        time.sleep(.2)
    row.update(seconds=round(time.monotonic()-start,3),ended=utc(),terminal=r)
    if row['seconds']>fixture['minutes']*60:
        row.setdefault('cut','timeout')


def phase(root,restarted):
    clean(root)
    row=json.loads((root/'progress.json').read_text())
    fixture=json.loads((root/'fixture.json').read_text())
    native=row['side']=='N'
    trace=root/'trace.jsonl'
    if native:
        if restarted:
            os.environ['PYTHONPATH']+=os.pathsep+str(root/'observer')
        else:
            instrument(root,fixture['compact'],trace)
    conn=connection()
    try:
        reason=guard(row,conn)
        if reason:
            row['cut']=reason
            return
        print(row['key'],'prior',row['prior'],'week',row['meter'][-1]['used'],'restart',restarted,flush=True)
        with backend(root) if native else nullcontext((None,None)) as (broker,wall):
            if wall:
                row['walls'].append(wall)
            api=Native(root/'project',broker) if native else Direct(root/'project',fixture,trace)
            try:
                row['next']=run_phase(root,row,fixture,conn,api,restarted)
            except BaseException:
                if getattr(api,'run',None) or getattr(api,'turn',None):
                    api.stop()
                raise
            finally:
                api.close()
    finally:
        row['tokens']=usage(events(trace))
        reason=guard(row,conn)
        if reason:
            row['halt']=reason
        conn.close()
        write(root/'progress.json',row)


def summarize(root,row):
    stream=events(root/'trace.jsonl')
    row['tokens']=usage(stream)
    meta=row['observed']
    commands=[e.get('command','') for e in stream if e.get('type')=='commandExecution']
    meta.update(chainSeconds=row['seconds'],
        compactions=sum(e.get('type')=='contextCompaction' for e in stream) or sum(e['event']=='thread/compacted' for e in stream),
        pageCalls=sum('node page.mjs ' in c for c in commands),
        pages=[int(m[1]) for c in commands if (m:=re.search(r'node feed\.mjs take (\d+)\b',c))])
    row['final']=next((e['text'] for e in reversed(stream) if e.get('phase')=='final_answer'),None)
    row['errors']=[e['id'] for e in stream if 'exit' in e and (e.get('exit') not in [None,0] or e['status']=='failed')]
    row['checks']=suite('grade',row['id'],root/'project',root/'grade',json.dumps(meta))
    row.pop('clock',None)
    row.pop('next',None)
    write(root/'result.json',row)
    print(row['key'],row['terminal']['state'],row['seconds'],row['tokens'].get('totalTokens'),
          'failed',[k for k,v in row['checks'].items() if not v],'week',row['meter'][-1]['used'],row.get('cut'),flush=True)


def budget_stopped(row):
    return bool({row.get('halt'),row.get('cut')} & {'tokens','weekly'} or
                any(m['used']>=80 for m in row['meter']))


def archive_closed():
    """The recorded limit for this round survives disposal of its service homes."""
    receipts=OUT/'endurance'/'runs'
    return any(budget_stopped(json.loads(p.read_text())) for p in receipts.glob('*.json'))


def trial(idx,suffix):
    verify()
    item=suite('order')[idx]
    assert re.fullmatch(r'(-[a-z0-9]+)?',suffix)
    key=f"{idx:02d}-{item['id']}-{item['side']}{item['rep']}"+suffix
    prior=0
    for d in ROOT.glob('[0-9][0-9]-*'):
        prior+=usage(events(d/'trace.jsonl')).get('totalTokens',0)
        if not (d/'result.json').exists():
            raise SystemExit('Inspect interrupted launch before continuing: '+d.name)
        prev=json.loads((d/'result.json').read_text())
        if budget_stopped(prev):
            raise SystemExit('Budget stop latched')
    product=fingerprint(receipt=suffix=='-repair2')
    kind='repair' if suffix.startswith('-repair') else 'primary'
    variant='repair2' if suffix=='-repair2' else kind
    expected=json.loads((OUT/'endurance/source.json').read_text())[variant]
    if product!=expected:
        raise SystemExit('Wrong source for '+key)
    if variant!='repair2':
        path='src/grant_agent/turn_completion.py'
        if (REPO/path).read_bytes()!=subprocess.check_output(['git','show','901078579:'+path],cwd=REPO):
            raise SystemExit('Unexpected receipt implementation for '+key)
    root=ROOT/key
    root.mkdir()
    fixture=suite('seed',item['id'],root/'project')
    write(root/'fixture.json',fixture)
    commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=REPO,text=True).strip()
    row=dict(**item,key=key,fixture=fixture['hash'],revision=commit,product=product,group=kind,prior=prior,meter=[],walls=[],observed=dict(releases=[],ready=[]))
    write(root/'progress.json',row)
    for mode in ('start','resume'):
        child=subprocess.run([sys.executable,'-B',__file__,mode,key],timeout=fixture['minutes']*60+150)
        row=json.loads((root/'progress.json').read_text())
        if child.returncode:
            raise SystemExit('Phase exited '+str(child.returncode))
        if mode=='start' and row['id']=='restart' and row.get('next')=='restart':
            after_close(root,row)
        if row.get('halt') or row.get('cut') or row.get('next')!='restart':
            break
        assert mode=='start' and row['id']=='restart'
    finish_checkpoint(row)
    if 'terminal' in row:
        if row['id']=='stop' and row['observed'].get('stopped') and not row['observed'].get('deadAfter'):
            after_close(root,row)
        summarize(root,row)
    else:
        write(root/'result.json',row)
        print(key,'no dispatch or no continuation',row.get('cut') or row.get('halt'),flush=True)
        sys.exit(8)
    if row.get('halt') or row.get('cut') or not row['tokens'] or not row['final']:
        sys.exit(8)


if __name__=='__main__':
    if archive_closed():
        raise SystemExit('Round two closed at its recorded budget stop. Offline replay remains available.')
    if sys.argv[1] in ('start','resume'):
        signal.alarm(2820)
        phase(ROOT/sys.argv[2],sys.argv[1]=='resume')
    else:
        with (ROOT/'queue.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            for arg in sys.argv[1:]:
                slot,_,suffix=arg.partition('-')
                trial(int(slot),'-'+suffix if suffix else '')
