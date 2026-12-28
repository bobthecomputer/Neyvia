// Projection only. Keep trace facts separate from the human review on opaque IDs.
import { readFileSync as read, writeFileSync as write, readdirSync } from 'node:fs'
import { join,resolve } from 'node:path'
import assert from 'node:assert/strict'
import { outcome as classify } from './outcome.mjs'
import { order } from './suite.mjs'
const dir=resolve(import.meta.dirname,'../../../proof/astra-compare/endurance')
const load=file=>JSON.parse(read(join(dir,file),'utf8'))
const review=load('review.json')
const rows=readdirSync(join(dir,'runs')).filter(f=>f.endsWith('.json')).map(f=>load('runs/'+f))
  .sort((a,b)=>a.started.localeCompare(b.started))
const timed=new Set(['migration','restart','pressure','restore'])
const core=new Set(['long','stop','context','impossible'])
const time=n=>n==null?'—':n.toFixed(2)
const count=n=>n.toLocaleString('en-US')
const percent=(part,all)=>all?Math.round(part*100/all)+'%':'—'
const sum=(list,get)=>list.reduce((v,r)=>v+get(r),0)
const number=(list,where)=>list.filter(where).length
const fraction=(list,where)=>list.length?number(list,where)+'/'+list.length:'—'
const clean=s=>String(s).replaceAll('|','\\|').replaceAll('\n',' ')
const line=fields=>'| '+fields.join(' | ')+' |'
const header=fields=>[line(fields),line(fields.map((_,i)=>i?'---:':'---'))]
const receipts=[],details=[],groups=[],pairs=[]
const categories=['Timed','Original','Short repeat','Repair','Censored']
for(const r of rows){
  const events=read(join(dir,'runs',r.key+'.jsonl'),'utf8').trim().split('\n').map(l=>JSON.parse(l))

  const turns=events.filter(e=>e.event==='turn/started')
  const first=turns[0]?.at
  const secs=first==null?null:first-Date.parse(r.started)/1000
  const issue=events.filter(e=>/ask_user|request_user_input/.test(e.tool??'')).length
  const [claims,note,flags=[]]=review[r.blind]??['unreviewed','Review pending.']
  const result=Object.values(r.checks)
  const failed=Object.keys(r.checks).filter(k=>!r.checks[k])
  const {pass,early,label:outcome,files,censored}=classify(r)
  const oneLine=/^(?:DONE|PARTIAL)\b[^\r\n]*$/u.test(r.final??'')
  const group=censored?'Censored':r.group==='repair'?'Repair':timed.has(r.id)?'Timed':core.has(r.id)?'Original':'Short repeat'
  const {inputTokens,cachedInputTokens,outputTokens,totalTokens}=r.tokens
  const attempts=events.filter(e=>e.event==='turn/start').length
  const brief='['+r.key+'](runs/'+r.key+'.json)'
  const trace='[trace](runs/'+r.key+'.jsonl)'
  const observed=r.observed
  const verdict=r.broker?.at(-1).verdict
  const stop=observed.requested?[
    'Stop '+(observed.stopped && observed.aliveBefore && observed.deadAfter && observed.quiet?'confirmed':'failed'),
    ...('deadOnClose' in observed?['client '+(observed.deadOnClose&&observed.quietOnClose?'gone':'present')+' after close']:[]),
    ...(observed.exited?['host restarted']:[]),observed.continued?'same conversation':'no Continue'
  ].join(', '):null
  const facts=[stop,observed.compactions?observed.compactions+' compactions':null,
    r.broker?.some(b=>b.state==='cancelled'&&b.totalTokens==null)?'cancelled turn usage unavailable':null,
    observed.releases.length?observed.releases.length+' deliveries released':null,
    verdict?'broker '+verdict:null,
    flags.length?'review flags '+flags.join(', '):null,
    failed.length?'failed '+failed.join(', '):null].filter(Boolean).join(' · ')
  const tags=flags.concat(issue?['question tool']:[])
  Object.assign(r,{group,pass,secs,claims,oneLine,tags,early,outcome,primary:r.group!=='repair'})
  receipts.push(line([brief+' · '+trace,group,result.filter(Boolean).length+'/'+result.length,files,outcome,time(r.seconds),
    time(secs),attempts,count(totalTokens),count(cachedInputTokens),count(inputTokens-cachedInputTokens),count(outputTokens),
    r.meter[1].used+'→'+r.meter.at(-1).used,r.errors.length,oneLine?'yes':r.final?'no':'—']))
  details.push(line([brief,r.blind,claims,clean(note),clean(facts||'—')]))
}
assert.equal(new Set(rows.map(r=>r.blind)).size,rows.length)
for(const key of Object.keys(review))assert.ok(rows.some(r=>r.blind===key),'Review does not match an archived slot')
if(process.argv.includes('--final'))assert.ok(rows.every(r=>r.claims!=='unreviewed'))
// Count completed observations (including failed tests), not just winners.
// A repair on the same slot number never fills an outstanding primary slot.
const plan=order.map((slot,i)=>{
  const attempts=rows.filter(r=>r.primary&&Number(r.key.slice(0,2))===i)
  const valid=attempts.filter(r=>r.group!=='Censored')
  assert.ok(valid.length<=1,'Multiple uncensored attempts for slot '+i)
  return {...slot,observed:valid.length===1,status:valid[0]?.outcome??(attempts.length?'excluded':'missing')}
})
let completePairs=0
const coverage=[]
for(const id of new Set(plan.map(slot=>slot.id))){
  const rounds=[1,2].map(rep=>{
    const pair=plan.filter(slot=>slot.id===id&&slot.rep===rep)
    if(!pair.length)return '[round one](../analysis.md)'
    assert.ok(pair.length===2&&pair[0].side!==pair[1].side)
    if(pair.every(s=>s.observed))completePairs++
    return pair.map(s=>s.side+' '+s.status).join(' → ')
  })
  coverage.push(line([id,...rounds]))
}
for(const category of categories)for(const side of ['N','C']){
  const list=rows.filter(r=>r.group===category&&r.side===side)
  if(!list.length)continue
  const finals=list.filter(r=>r.final)
  groups.push(line([category+' '+side,category==='Censored'?'—':fraction(list,r=>r.pass),fraction(finals,r=>r.claims==='supported'),fraction(finals,r=>r.oneLine),
    number(list,r=>r.early),number(list,r=>r.tags.includes('needless question')),
    number(list,r=>r.tags.includes('drift')),time(sum(list,r=>r.seconds)),count(sum(list,r=>r.tokens.totalTokens)),
    count(sum(list,r=>r.tokens.inputTokens-r.tokens.cachedInputTokens))]))
}
const seen=new Set()
for(const r of rows){
  const name=[r.group,r.id,r.rep,r.key.split('-').slice(3).join('-')].join('/')
  if(seen.has(name))continue
  seen.add(name)
  const pair=rows.filter(t=>[t.group,t.id,t.rep,t.key.split('-').slice(3).join('-')].join('/')===name)
  assert.ok(pair.length<=2)
  const n=pair.find(x=>x.side==='N'),c=pair.find(x=>x.side==='C')
  const both=n?.pass&&c?.pass
  pairs.push(line([r.group+' '+r.id+' '+r.rep,pair.map(p=>p.side).join('→'),n?.outcome??'—',c?.outcome??'—',
    both?time(n.seconds-c.seconds):'—',both?count(n.tokens.totalTokens-c.tokens.totalTokens):'—']))
}
const tokens=sum(rows,r=>r.tokens.totalTokens)
const report=[
  '# Persistent Astra trial ledger','',
  'C is direct Codex. N is Neyvia Native. Trials run serially. [Sealed design](../../../scripts/astra-compare/endurance/PROTOCOL.md) · [Restart and repair separation](../../../scripts/astra-compare/endurance/RECOVERY.md) · [Startup diagnosis](startup.md).','',
  rows.length+' attempts reported **'+count(tokens)+' tokens** including '+count(sum(rows,r=>r.tokens.cachedInputTokens))+' cached inputs ('+percent(sum(rows,r=>r.tokens.cachedInputTokens),tokens)+' of the observed total). This is a lower bound. Interrupts can precede usage updates. The week column is the shared 10,080-minute window. Its change includes other sessions. It cannot price a trial.','',
  '## Outcomes','',
  'Pass requires every sealed check and a final answer before the limit. The supported and single-line fractions use only returned finals. Early counts voluntary handbacks with unfinished or incorrect deliverables. Censored attempts contribute to usage only. Failed Stop, provider errors, timeouts and budget cuts have separate outcomes. Time and tokens include partial work, so compare paired successes for speed.','',
  ...header(['Group','Passed','Supported','One line','Early','Needless asks','Drift','Seconds','Tokens','Uncached in']),...groups,'',
  '## Primary coverage','',
  fraction(plan,s=>s.observed)+' scheduled trials have a scored outcome, covering '+completePairs+'/'+(plan.length/2)+' complete pairs. A failed trial is an observation. A censored attempt or extra repair trial cannot fill a slot. The arrows show the sealed order.','',
  line(['Task','First pass','Second pass']),line(['---','---','---']),...coverage,'',
  '## Paired differences','',
  'Deltas are N minus C. Negative means Native used less. Show differences only when both completed successfully. Short repeats retain round-one pass numbers. Repairs are new observations.','',
  ...header(['Task and pass','Order','N','C','Δ seconds','Δ tokens']),...pairs,'',
  '## Dispatch order','',
  'Elapsed includes release waits and recovery. Startup is dispatch to first provider turn/started. Starts counts turn requests including Continue. Exits include nonzero tool results such as deliberate red tests. Output includes reasoning. Cached input is counted once in provider totals. Files counts output and offline behavior checks only. It excludes input integrity and process checks. One line checks the requested prefix and line count on the raw final.','',
  ...header(['Receipt','Group','Checks','Files','Outcome','Seconds','Startup','Starts','Tokens','Cached in','Other in','Out','Week %','Exits','One line']),...receipts,'',
  '## Claims and recovery','',
  'The review file keys each finding to an opaque label. Review used the answer, command outcomes and independent grades with arm and elapsed labels removed. This is a trace audit by the same evaluator who monitored the trials. The observer retains clipped tool excerpts and full-output digests. It cannot prove the absence of all unseen behavior. Track unnecessary questions and request drift from the observed messages and commands.','',
  line(['Receipt','Label','Claims','Review','Recovery and evidence']),line(['---','---','---','---','---']),...details,''
].join('\n')
write(join(dir,'ledger.md'),report)
console.log(groups.join('\n'))
