import test from 'node:test'
import assert from 'node:assert/strict'
import {execFileSync} from 'node:child_process'
import {python,needsPython} from '../../../tests/helpers/python.mjs'
test('round budget counts cached inputs once, new threads and prior launches, and stops at 80%', {skip:needsPython('psutil')},()=>{
  const results=JSON.parse(execFileSync(python,['-B','-c',`
import trial, json
def event(thread,n):
    return dict(thread=thread,total=dict(totalTokens=n,inputTokens=n-10,outputTokens=10,cachedInputTokens=n-20))
tokens=trial.usage([event('a',100),event('a',150),event('b',200),event('a',150)])
def check(week,prior):
    return trial.guard(dict(prior=prior,meter=[dict(used=week)],tokens=tokens))
print(json.dumps([tokens,check(79,0),check(80,0),check(81,0),check(30,trial.LIMIT-trial.RESERVE-350),
                  trial.guard(dict(meter=[]),object())]))
`],{cwd:import.meta.dirname,encoding:'utf8'}))
  assert.deepEqual(results,[{totalTokens:350,inputTokens:330,outputTokens:20,cachedInputTokens:310},null,'weekly','weekly','tokens','meter unavailable'])
})
test('restart records host cleanup without granting a failed Stop or releasing a live process', {skip:needsPython('psutil')},()=>{
  const results=JSON.parse(execFileSync(python,['-B','-c',`
import trial, json, os, tempfile, subprocess, sys
from pathlib import Path
with tempfile.TemporaryDirectory(dir=trial.ROOT) as folder:
    root=Path(folder)
    project=root/'project'
    project.mkdir()
    (project/'pulse').write_text('....')
    meta=dict(pid=os.getpid(),stopped=True,deadAfter=False,quiet=False)
    row=dict(id='restart',next='restart',observed=meta)
    try:
        trial.after_close(root,row)
    except RuntimeError:
        pass
    refused=not (project/'released').exists()
    child=subprocess.Popen([sys.executable,'-c','pass'])
    child.wait(timeout=5)
    meta['pid']=child.pid
    trial.after_close(root,row)
    print(json.dumps([refused,(project/'released').exists(),meta['deadAfter'],meta['quiet'],meta['deadOnClose'],meta['quietOnClose']]))
`],{cwd:import.meta.dirname,encoding:'utf8',timeout:15000}))
  assert.deepEqual(results,[true,true,false,false,true,true])
})
test('a changing reset timestamp never masks a valid 80% reading', {skip:needsPython('psutil')},()=>{
  const results=JSON.parse(execFileSync(python,['-B','-c',`
import trial,json
class Meter:
    def __init__(self, week, allowed=True):
        self.week,self.allowed=week,allowed
    def request(self,*a,**kw):
        return {'rateLimits':{'ordinaryUsageAllowed': self.allowed,
          'primary':dict(windowDurationMins=300,usedPercent=92,resetsAt=1),
          'secondary':dict(windowDurationMins=10080,usedPercent=self.week,resetsAt=1798854369)}}
def sample(value,allowed=True):
    return trial.guard(dict(prior=0,meter=[]),Meter(value,allowed))
print(json.dumps([sample(34),sample(80),sample(80,False),sample(30,False),sample(-1)]))
`],{cwd:import.meta.dirname,encoding:'utf8',timeout:15000}))
  assert.deepEqual(results,[null,'weekly','weekly','usage unavailable','meter unavailable'])
})
test('a budget stop between hosts retains the interrupted turn without inventing a Continue', {skip:needsPython('psutil')},()=>{
  const results=JSON.parse(execFileSync(python,['-B','-c',`
import trial,time,json
for key in ('halt','cut'):
    record=dict(id='restart',clock=time.monotonic()-21,observed=dict(first=dict(state='interrupted',runId='one')),
                tokens=dict(totalTokens=3100),**{key:'weekly'})
    trial.finish_checkpoint(record)
    assert record['cut']=='weekly' and record['tokens']['totalTokens']==3100
    assert record['terminal']['runId']=='one' and record['seconds']>=21 and record['ended']
    assert not record['observed'].get('continued')
pending=dict(observed={},cut='weekly')
complete=dict(observed=dict(first=dict(state='interrupted')),halt='weekly',terminal=dict(state='completed'))
trial.finish_checkpoint(pending)
trial.finish_checkpoint(complete)
print(json.dumps(['terminal' in pending,complete['terminal']['state'],'cut' in complete]))
`],{cwd:import.meta.dirname,encoding:'utf8',timeout:15000}))
  assert.deepEqual(results,[false,'completed',false])
})
test('the archived 80 percent stop remains effective after scratch cleanup', {skip:needsPython('psutil')},()=>{
  const results=JSON.parse(execFileSync(python,['-B','-c',`
import trial,json
samples=[dict(meter=[dict(used=79)]),dict(meter=[dict(used=80),dict(used=79)]),
         dict(meter=[],cut='tokens'),dict(meter=[],halt='weekly'),dict(meter=[],cut='meter unavailable')]
print(json.dumps([[trial.budget_stopped(sample) for sample in samples],trial.archive_closed()]))
`],{cwd:import.meta.dirname,encoding:'utf8',timeout:15000}))
  assert.deepEqual(results,[[false,true,true,true,false],true])
})
