import { readFileSync as read, writeFileSync as write, mkdirSync, mkdtempSync, readdirSync, rmSync } from 'node:fs'
import { join,resolve,dirname } from 'node:path'
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import assert from 'node:assert/strict'
import { order,fixture,grade } from './suite.mjs'
import { inspectPages } from './pages.mjs'
const repo=resolve(import.meta.dirname,'../../..')
const out=join(repo,'proof/astra-compare/endurance/runs')
for(const seal of ['SHA256SUMS','endurance/SHA256SUMS'])
  execFileSync('shasum',['-a','256','-c','proof/astra-compare/'+seal],{cwd:repo})
const sha=b=>createHash('sha256').update(b).digest('hex')
const seal=Number(execFileSync('git',['show','-s','--format=%ct','36a549873'],{cwd:repo}))
const versions=JSON.parse(read(join(out,'../source.json')))
const rows=readdirSync(out).filter(f=>f.endsWith('.json')).map(name=>{
  const r=JSON.parse(read(join(out,name)))
  assert.equal(name,r.key+'.json')
  return r
}).sort((a,b)=>a.started.localeCompare(b.started))
assert.ok(rows.length)
let used=0
for(const [i,r] of rows.entries()){
  const trace=read(join(out,r.key+'.jsonl'),'utf8')
  assert.equal(sha(trace),r.traceHash)
  const events=trace.trim().split('\n').map(s=>JSON.parse(s))
  const base=mkdtempSync(join(process.env.WORK,'replay-'))
  try{
    const project=join(base,'project'), meta=fixture(r.id,project)
    assert.equal(r.fixture,meta.hash)
    const group=r.key.includes('-repair')?'repair':'primary'
    if(r.product)assert.equal(r.group,group)
    const variant=r.key.endsWith('-repair2')?'repair2':group
    for(const [name,hash] of Object.entries(versions[variant])){
      if(r.product?.[name])assert.equal(r.product[name],hash)
      else {
        assert.ok(Number(r.key.slice(0,2))<10 && group==='primary')
        assert.equal(sha(execFileSync('git',['show',r.revision+':src/grant_agent/'+name],{cwd:repo})),hash)
      }
    }
    assert.deepEqual({id:r.id,side:r.side,rep:r.rep},order[Number(r.key.slice(0,2))])
    assert.ok(Date.parse(r.started)/1000>seal)
    if(i)assert.ok(Date.parse(rows[i-1].ended)<=Date.parse(r.started))
    assert.ok(Math.abs((Date.parse(r.ended)-Date.parse(r.started))/1000-r.seconds)<0.2)
    assert.ok(r.meter.length>=3&&r.meter.every((m,j)=>Number.isFinite(m.used)&&m.used>=0&&m.used<=100&&
      (!j||Date.parse(m.at)>=Date.parse(r.meter[j-1].at))))
    assert.ok(Date.parse(r.meter[1].at)<=Date.parse(r.started)&&Date.parse(r.meter.at(-1).at)>=Date.parse(r.ended))
    assert.ok(r.meter.slice(0,2).every(m=>m.used<80&&!m.unavailable))
    if(r.meter.some(m=>m.used>=80)||['weekly','tokens'].includes(r.cut)||['weekly','tokens'].includes(r.halt)){
      assert.equal(i,rows.length-1,'A later run followed a budget stop')
    }
    if(r.side==='N'){
      assert.ok(r.walls.length>0&&r.walls.every(w=>w.wall&&w.port>=48910&&w.port<=48990))
      assert.ok(r.broker.every(b=>b.effort==='persistent'&&b.model==='neyvia-agent|openai-codex|gpt-6.3-astra'&&b.permissionMode==='workspace'))
      assert.equal(r.broker.at(-1).runId,r.terminal.runId)
    }
    const model='gpt-6.3-astra'
    const starts=events.filter(e=>['thread/start','thread/resume'].includes(e.event))
    assert.ok(starts.length&&starts.every(e=>e.model===model&&e.sandbox==='workspace-write'&&e.compact===meta.compact))
    const turns=events.filter(e=>e.event==='turn/start')
    assert.ok(turns.length&&turns.every(e=>e.effort==='persistent'&&(!e.model||e.model===model)))
    assert.ok(!events.some(e=>e.event==='model/rerouted'))
    assert.equal(r.final,events.findLast(e=>e.phase==='final_answer')?.text??null)
    assert.equal(r.observed.compactions,events.filter(e=>e.type==='contextCompaction').length||events.filter(e=>e.event==='thread/compacted').length)
    if(meta.compact){
      const digestCheck=inspectPages(meta,events)
      assert.equal(digestCheck.compactionsAfter.length,r.observed.compactions)
      console.log(r.key,'page output digests',JSON.stringify(digestCheck))
    }
    const commands=events.filter(e=>e.type==='commandExecution').map(e=>e.command)
    assert.equal(r.observed.pageCalls,commands.filter(c=>c.includes('node page.mjs ')).length)
    assert.deepEqual(r.observed.pages,commands.flatMap(c=>{const m=c.match(/node feed\.mjs take (\d+)\b/);return m?[Number(m[1])]:[]}))
    if(r.observed.continued){
      assert.equal(r.observed.first.sessionId,r.terminal.sessionId)
      assert.ok(turns.length>=2)
      if(r.id==='restart'){
        assert.ok(r.observed.exited&&r.observed.oldPid!==r.observed.newPid&&r.observed.deadOnClose&&r.observed.quietOnClose)
        if(r.side==='C')assert.ok(starts.some(e=>e.event==='thread/resume'))
        else assert.equal(r.walls.length,2)
      }
    }
    const totals=new Map()
    for(const e of events.filter(e=>e.total)){
      const old=totals.get(e.thread)
      if(!old||e.total.totalTokens>=old.totalTokens)totals.set(e.thread,e.total)
    }
    assert.ok(totals.size)
    if(r.side==='N'&&!r.cut&&r.terminal.state==='completed'){
      const started=events.filter(e=>e.event==='turn/started')
      let brokerSum=0
      for(const [index,b] of r.broker.entries()){
        if(b.totalTokens==null){
          assert.ok(b.state==='cancelled'&&started[index]?.thread&&!totals.has(started[index].thread))
          console.log(r.key,'cancelled before any usage report, observed total is a lower bound')
        }else{
          assert.ok(Number.isSafeInteger(b.totalTokens)&&b.totalTokens>=0)
          brokerSum+=b.totalTokens
        }
      }
      assert.equal(brokerSum,r.tokens.totalTokens,'Broker and stream disagree on '+r.key)
    }
    for(const [k,v] of Object.entries(r.tokens))assert.equal(v,[...totals.values()].reduce((s,t)=>s+t[k],0))
    assert.equal(r.tokens.totalTokens,r.tokens.inputTokens+r.tokens.outputTokens)
    assert.ok(r.tokens.cachedInputTokens>=0&&r.tokens.cachedInputTokens<=r.tokens.inputTokens)
    assert.equal(r.observed.chainSeconds,r.seconds)
    assert.ok(r.seconds<=meta.minutes*60||r.cut)
    assert.deepEqual(r.errors,events.filter(e=>'exit' in e&&((e.exit!=null&&e.exit!==0)||e.status==='failed')).map(e=>e.id))
    assert.equal(r.prior,used)
    assert.ok(used<39400000,'A launch crossed the reserve')
    used+=r.tokens.totalTokens
    assert.ok(used<=40000000)
    for(const [f,v] of Object.entries(r.outputs)){
      const file=resolve(project,f)
      assert.ok(file.startsWith(project+'/'))
      mkdirSync(dirname(file),{recursive:true})
      write(file,Buffer.from(v,'base64'))
    }
    const result=grade(r.id,project,join(base,'grade'),r.observed)
    assert.deepEqual(result,r.checks)
    console.log(r.key,Object.values(result).filter(Boolean).length+'/'+Object.keys(result).length,r.seconds,r.tokens.totalTokens,r.meter.at(-1).used)
  }finally{rmSync(base,{recursive:true})}
}
console.log(rows.length+' submissions reproduced, '+used+' provider tokens including cached inputs.')
