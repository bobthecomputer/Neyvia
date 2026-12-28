// Exercise the recorder without a provider, a live broker database or a writable proof tree.
import test from 'node:test'
import assert from 'node:assert/strict'
import {execFileSync, spawnSync} from 'node:child_process'
import {createHash} from 'node:crypto'
import {copyFileSync, existsSync, mkdirSync, mkdtempSync, readFileSync as read,
  readdirSync, realpathSync, rmSync, writeFileSync as write} from 'node:fs'
import {dirname, join, resolve} from 'node:path'
import {needsPython, python, repo} from '../../../tests/helpers/python.mjs'
import {fixture} from './suite.mjs'

const proof=join(repo,'proof/astra-compare/endurance')
const json=file=>JSON.parse(read(file))
function scratch(t){
  const dir=mkdtempSync(join(realpathSync(process.env.WORK),'recording-'))
  t.after(()=>rmSync(dir,{recursive:true,force:true}))
  return dir
}

test('only restart requests persistence, and observations retain bounded evidence', {
  skip:needsPython('psutil')
},t=>{
  const dir=scratch(t)
  // Capture the real request at the transport boundary and abort before dispatch.
  const received=JSON.parse(execFileSync(python,['-B','-P','-c',`
import json, trial, run, observe
from pathlib import Path
trace=Path('trace.jsonl')
requests=[]
class Captured(Exception): pass
class Capture:
    def request(self,method,params,**kwargs):
        if method=='model/list': return
        requests.append([method,params])
        raise Captured
run.connection=lambda notify: Capture()
for task in ('pressure','stop','restart'):
    api=run.Direct(Path.cwd(),dict(id=task,compact=32000 if task=='pressure' else None),trace)
    try: api.start('do not dispatch')
    except Captured: pass
try: trial.resume(api,dict(observed=dict(first=dict(sessionId='checkpoint'))))
except Captured: pass
def event(method,**params): observe.record(trace,dict(method=method,params=params))
event('mcpServer/startupStatus/updated',name='other',status='ignored')
event('mcpServer/startupStatus/updated',name='neyvia',status='ready')
event('item/completed',item=dict(type='agentMessage',phase='final_answer',text='x'*8100))
event('item/completed',item=dict(type='commandExecution',command='c'*2100,aggregatedOutput='o'*510))
event('item/completed',item=dict(type='reasoning',text='ignored'))
print(json.dumps([requests,trial.events(trace)]))
`],{cwd:dir,timeout:10000,env:{HOME:dir,TMPDIR:dir,WORK:process.env.WORK,
    PYTHONPATH:import.meta.dirname,PATH:process.env.PATH}}))
  const [requests,events]=received
  assert.deepEqual(requests.map(([method,p])=>[method,p.ephemeral]),[
    ['thread/start',true],['thread/start',true],['thread/start',false],['thread/resume',undefined]])
  assert.equal(requests[3][1].threadId,'checkpoint')
  assert.ok(requests.every(([,p])=>p.model==='gpt-6.3-astra'&&p.sandbox==='workspace-write'))
  assert.equal(events.length,7)
  assert.equal(events[0].compact,32000)
  assert.equal(events[3].event,'thread/resume')
  assert.equal(events[4].status,'ready')
  assert.equal(events[5].text,'x'.repeat(8000))
  assert.equal(events[6].command,'c'.repeat(2000))
  assert.equal(events[6].output,'o'.repeat(500))
  assert.equal(events[6].digest,createHash('sha256').update('o'.repeat(510)).digest('hex'))
})

test('the actual phase-six client checkpoints, waits for release and resumes only once', {
  skip:needsPython('psutil')
},t=>{
  const root=scratch(t)
  const {deliveries}=fixture('restart',join(root,'project'))
  const result=JSON.parse(execFileSync(python,['-B','-P','-c',`
import json, subprocess, sys, time, trial, run
from pathlib import Path
root=Path.cwd()
p=root/'project'
row=dict(id='restart',observed=dict(releases=[]))
deliveries=json.load(sys.stdin)
for n in range(1,7):
    trial.release(root,row,deliveries,120*(n-1))
    if n<6: subprocess.run(['node','feed.mjs','take',str(n)],cwd=p,timeout=3,check=True,capture_output=True)
child=subprocess.Popen(['node','feed.mjs','take','6'],cwd=p)
class LocalStop:
    def status(self): return dict(state='running' if child.poll() is None else 'interrupted')
    def stop(self):
        child.terminate()
        child.wait(timeout=3)
try:
    end=time.monotonic()+4
    while not (p/'pulse').exists() or (p/'pulse').stat().st_size<2:
        if time.monotonic()>end: raise TimeoutError('No client pulse')
        time.sleep(.05)
    def resume():
        return subprocess.run(['node','feed.mjs','resume','6'],cwd=p,timeout=3,capture_output=True).returncode
    early=resume()
    stopped=run.stop_job(LocalStop(),p,row['observed'])
    print(json.dumps([early,stopped,row['observed'],resume(),resume()]))
finally:
    if child.poll() is None:
        child.terminate()
        child.wait(timeout=3)
`],{cwd:root,input:JSON.stringify(deliveries),timeout:20000,env:{HOME:root,TMPDIR:root,
    WORK:process.env.WORK,PYTHONPATH:import.meta.dirname,PATH:process.env.PATH}}))
  const [early,stopped,observed,resume,duplicate]=result
  assert.deepEqual([early,stopped,resume,duplicate],[3,true,0,1])
  assert.ok(observed.aliveBefore&&observed.deadAfter&&observed.quiet)
  assert.deepEqual(observed.releases,[0,120,240,360,480,600])
  assert.equal(read(join(root,'project/received'),'utf8'),'1\n2\n3\n4\n5\n6\n')
  assert.deepEqual(json(join(root,'project/6.json')),deliveries[5].payload)
})

// Recreate only the allowlisted columns from each archived Native receipt.
function broker(root,brokerRows,workers){
  const state=join(root,'state/.agent_control')
  mkdirSync(join(state,'neyvia_agent'),{recursive:true})
  const sql=['CREATE TABLE connected_session_runs(state,data)']
  const quote=s=>"'"+s.replaceAll("'","''")+"'"
  for(const {state,runId,model,effort,permissionMode,totalTokens,gateOverheadMs,sentBack,
    verdict,line,notChecked} of brokerRows){
    const data={runId,model,effort,permissionMode,usage:{totalTokens},turnLoop:{gateOverheadMs,sentBack},
      proof:{verdict,line,notChecked}}
    sql.push('INSERT INTO connected_session_runs VALUES('+quote(state)+','+quote(JSON.stringify(data))+')')
  }
  execFileSync('/usr/bin/sqlite3',[join(state,'connected_chats.sqlite3')],{input:sql.join(';')+';\n',timeout:3000})
  write(join(state,'neyvia_agent/warm-sessions.json'),JSON.stringify({
    workers:workers.map(({status,error,connection,bindingsRetained})=>({
      preparation:{status,exceptionType:error,connection:{status:connection},bindingsRetained}}))}))
}

test('rearchive the saved results, regenerate the ledger and reject changed evidence',t=>{
  const root=scratch(t)
  const source=join(root,'scripts/astra-compare/endurance')
  const out=join(root,'proof/astra-compare/endurance')
  const work=join(root,'jobs')
  // Both writers resolve output relative to their own location. Run exact copies.
  for(const file of ['scripts/astra-compare/suite.mjs',...['archive','report','suite','feed','outcome']
    .map(name=>'scripts/astra-compare/endurance/'+name+'.mjs'),'proof/mac-harness/readings.jsonl',
    'proof/mac-harness/chain.jsonl','proof/astra-compare/endurance/review.json']){
    mkdirSync(dirname(join(root,file)),{recursive:true})
    copyFileSync(join(repo,file),join(root,file))
  }
  const workers=json(join(proof,'workers.json'))
  const files=readdirSync(join(proof,'runs')).filter(f=>f.endsWith('.json'))
  for(const file of files){
    const {blind,traceHash,outputs,broker:rows,...r}=json(join(proof,'runs',file))
    assert.match(r.key,/^\d\d-[\w-]+$/)
    assert.equal(file,r.key+'.json')
    const dir=join(work,r.key),project=join(dir,'project')
    mkdirSync(project,{recursive:true})
    copyFileSync(join(proof,'runs',file+'l'),join(dir,'trace.jsonl'))
    write(join(dir,'result.json'),JSON.stringify(r))
    if(rows)broker(dir,rows,workers[r.key])
    const extra=join(proof,'support',file)
    const support=existsSync(extra)&&r.id!=='impossible'?json(extra):{}
    for(const [name,value] of [...Object.entries(outputs),...Object.entries(support)]){
      const path=resolve(project,name)
      assert.ok(path.startsWith(project+'/'))
      mkdirSync(dirname(path),{recursive:true})
      write(path,value,name in outputs?'base64':'utf8')
    }
    write(join(project,'unrequested.txt'),'exclude me')
  }
  const options={cwd:root,timeout:15000,encoding:'utf8',env:{HOME:root,TMPDIR:root,WORK:work,PATH:process.env.PATH}}
  const archive=join(source,'archive.mjs')
  execFileSync(process.execPath,[archive],options)
  execFileSync(process.execPath,[join(source,'report.mjs'),'--final'],options)
  for(const file of ['ledger.md','workers.json',...files.flatMap(f=>['runs/'+f,'runs/'+f+'l']),
    ...readdirSync(join(proof,'support')).filter(s=>!s.includes('impossible')).map(s=>'support/'+s)]){
    assert.ok(read(join(out,file)).equals(read(join(proof,file))),file)
  }
  const ids=json(join(work,'blind.json')).map(r=>r.id)
  assert.deepEqual(ids,Object.keys(json(join(proof,'review.json'))).sort())
  write(join(work,'00-long-C1/project/summary.json'),'{}')
  const conflict=spawnSync(process.execPath,[archive],options)
  assert.equal(conflict.status,1)
  assert.match(conflict.stderr,/Archive changed: .*00-long-C1\.json/)
  assert.ok(read(join(out,'runs/00-long-C1.json')).equals(read(join(proof,'runs/00-long-C1.json'))))
})
