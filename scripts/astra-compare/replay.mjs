import {readFileSync as read, writeFileSync as write, mkdirSync, mkdtempSync, readdirSync, rmSync} from 'node:fs'
import {join,resolve,dirname} from 'node:path'
import {createHash} from 'node:crypto'
import {execFileSync} from 'node:child_process'
import assert from 'node:assert/strict'
import {order,fixture,grade} from './suite.mjs'
const repo=resolve(import.meta.dirname,'../..')
const out=join(repo,'proof/astra-compare/runs')
execFileSync('shasum',['-a','256','-c','proof/astra-compare/SHA256SUMS'],{cwd:repo})
const sha=b=>createHash('sha256').update(b).digest('hex')
const seal=Number(execFileSync('git',['show','-s','--format=%ct','a6e4f2b60'],{cwd:repo}))
const rows=[]
for(const name of readdirSync(out).filter(f=>f.endsWith('.json')).sort()){
 const r=JSON.parse(read(join(out,name)))
 const trace=read(join(out,name+'l'),'utf8')
 assert.equal(sha(trace),r.traceHash)
 const events=trace.trim().split('\n').map(s=>JSON.parse(s))
 const base=mkdtempSync(join(process.env.WORK,'replay-'))
 const project=join(base,'project')
 const meta=fixture(r.id,project)
 assert.equal(r.fixture,meta.hash)
 assert.equal(name,r.key+'.json')
 const slot=order[Number(r.key.slice(0,2))]
 assert.deepEqual({id:r.id,side:r.side,rep:r.rep},slot)
 assert.ok(Date.parse(r.started)/1000>seal)
 assert.ok(Math.abs((Date.parse(r.ended)-Date.parse(r.started))/1000-r.seconds)<0.1)
 assert.ok(r.meter.every(m=>m.reset===1798854368&&m.used>=20))
 assert.ok(r.meter[1].used<26)
 if(r.side==='N'){
  assert.ok(r.wall.wall&&r.wall.port>=48910&&r.wall.port<=48990)
  assert.equal(r.terminal.effort,'persistent')
  assert.equal(r.terminal.model,'neyvia-agent|openai-codex|gpt-6.3-astra')
 }
 for(const [event,key,expected] of [['thread/start','model','gpt-6.3-astra'],['thread/start','sandbox','workspace-write'],['thread/start','compact',meta.compact],['turn/start','effort','persistent']]){
  const calls=events.filter(e=>e.event===event)
  assert.ok(calls.length&&calls.every(e=>e[key]===expected))
 }
 assert.ok(!events.some(e=>e.event==='model/rerouted'))
 const totals=new Map(events.filter(e=>e.total).map(e=>[e.thread,e.total]))
 for(const [k,v] of Object.entries(r.tokens))assert.equal(v,[...totals.values()].reduce((s,t)=>s+t[k],0))
 for(const [f,v] of Object.entries(r.outputs)){
  const file=resolve(project,f)
  assert.ok(file.startsWith(project+'/'))
  mkdirSync(dirname(file),{recursive:true})
  write(file,Buffer.from(v,'base64'))
 }
 // Inputs were checked live. Replays restore the frozen inputs, then overlay the submitted work.
 const checks=grade(r.id,project,join(base,'grade'),r.observed)
 assert.deepEqual(checks,r.checks)
 console.log(r.key,Object.values(checks).filter(Boolean).length+'/'+Object.keys(checks).length,r.seconds,r.tokens.totalTokens,r.errors.length,r.meter[1].used,r.meter.at(-1).used)
 rows.push(r)
 rmSync(base,{recursive:true})
}
assert.ok(rows.length)
rows.sort((a,b)=>a.started.localeCompare(b.started))
for(const [i,r] of rows.entries()){
 if(i)assert.ok(Date.parse(rows[i-1].ended)<=Date.parse(r.started))
 for(const other of rows.filter(x=>x.id===r.id))assert.equal(other.fixture,r.fixture)
}
console.log(rows.length+' receipts, same fixtures, sealed checks reproduced.')
