// Run from the repository root. Generation data is synthetic, never from chat history.
import { existsSync, readFileSync, writeFileSync } from 'node:fs'
import { randomInt } from 'node:crypto'
import { execFileSync } from 'node:child_process'
const [,, mode, dir, suite='cases', placement='after'] = process.argv
const swatches=['materials','surfaces','transfer']
if (!['cases','confirm',...swatches,'later','connected'].includes(suite)) throw Error('Unknown suite')
const cases = JSON.parse(readFileSync(new URL(suite+'.json', import.meta.url)))
if (swatches.includes(suite)) for (const row of cases) row[2]+=
  ' Supply the revised settings of an existing tile shader. Slots in order: linear albedo, intact roughness, worn roughness, exposed metalness, broad mottling, edge wear, fine grain, repetition breakup. All slots are percentages. Current settings: '+
  JSON.stringify(row[3])+'. Return just a JSON array of eight integers from 0 to 100.'
const save = (name, data) => writeFileSync(dir+'/'+name, data, {flag:'wx'})
const json = name => JSON.parse(readFileSync(dir+'/'+name, 'utf8'))
function prompt(text,aid,layout,treated) {
  if(!aid||(!treated&&layout!=='order')) return text
  const line='Reading aid: '+aid
  return layout==='after'||!treated?text+'\n'+line:line+'\n'+text
}
function outputs() {
  const raw = readFileSync(dir+'/results.ndjson','utf8').trim().split('\n').filter(Boolean).map(line=>JSON.parse(line))
  const results = new Map(raw.map(r=>[r.id,r.output]))
  if (results.size!==raw.length) throw Error('Repeated output')
  return results
}
function laterInputs(arm) {
  const rows=readFileSync(dir+'/'+arm+'.ndjson','utf8').trim().split('\n').map(line=>JSON.parse(line))
  if(rows.length!==cases.length || !rows.every(({id,prompt},i)=>id===2*i+arm && prompt.endsWith(cases[i][1])))
    throw Error('Wrong recall inputs')
  return rows.map(({prompt})=>prompt)
}
if (mode === 'prepare' && suite==='connected') {
  // The actual connected envelope with host-rendered readings. No earlier
  // personal memory. Both arms have the project material as a separate field.
  const rows=JSON.parse(execFileSync(process.env.PYTHON || 'python3',['-c',`
import json,sys
from grant_agent.turn_brief import with_turn_brief
from grant_agent.cl.tokens import count_tokens
def turn(q):
    run={"app":"codex","taskAuthor":"person"}
    s=with_turn_brief(None,run,q,q,show_reading=True)
    return [s,run.get("turnReading"),count_tokens(s)-count_tokens(q)]
print(json.dumps([turn(q) for q in json.load(sys.stdin)]))`],
    {input:JSON.stringify(cases.map(row=>row[1])),env:{...process.env,PYTHONPATH:'src'}}))
  const key=cases.map(()=>randomInt(2)?'A':'B')
  const jobs=cases.flatMap(([,q,project],i)=>['A','B'].map(side=>({
    id:i+side,prompt:side===key[i]?rows[i][0]:q,project
  })))
  save('key.json',JSON.stringify(key))
  save('layout.json',JSON.stringify('connected'))
  save('notes.json',JSON.stringify(rows.map(([,visible,tokens])=>({visible,tokens})),null,2))
  save('jobs.ndjson',jobs.map(j=>JSON.stringify(j)+'\n').join(''))
} else if (mode === 'prepare' && suite==='later') {
  const old=laterInputs('baseline'), active=laterInputs('recall')
  const key=cases.map(()=>randomInt(2)?'A':'B')
  const jobs=cases.flatMap((_,i)=>['A','B'].map(side=>({
    id:i+side,prompt:side===key[i]?active[i]:old[i]
  })))
  save('key.json',JSON.stringify(key))
  save('layout.json',JSON.stringify('lessons'))
  save('jobs.ndjson',jobs.map(j=>JSON.stringify(j)+'\n').join(''))
} else if (mode === 'prepare') {
  if (!['after','before','order'].includes(placement)) throw Error('Use after, before or order')
  const prompts = cases.map(row=>row[1])
  const aids = JSON.parse(execFileSync(process.env.PYTHON || 'python3', ['-c',
    'import json,sys; from grant_agent.prompt_improver import specialist; print(json.dumps([specialist(q) for q in json.load(sys.stdin)]))'],
    {input:JSON.stringify(prompts),env:{...process.env,PYTHONPATH:'src'}}))
  const key = cases.map(()=>randomInt(2) ? 'A':'B')
  const jobs = cases.flatMap(([,q,material],i)=>['A','B'].map(side=>({
    id:i+side, prompt:prompt(q+'\n'+material,aids[i],placement,key[i]===side)
  })))
  save('layout.json',JSON.stringify(placement)+'\n')
  save('key.json',JSON.stringify(key))
  save('jobs.ndjson',jobs.map(j=>JSON.stringify(j)+'\n').join(''))
} else if (mode === 'blind') {
  const results = outputs()
  save('blind.json',JSON.stringify(cases.map(([field,q,material],i)=>({
    i,field,q,material,A:results.get(i+'A')??null,B:results.get(i+'B')??null
  })),null,2))
} else if (mode === 'score') {
  const pairs=json('blind.json'), key=json('key.json'), grades=json('grades.json')
  if (pairs.length!==cases.length || grades.length!==pairs.length || key.length!==pairs.length ||
    !pairs.every((r,i)=>r.i===i && r.q===cases[i][1] && r.material===cases[i][2] &&
      r.field===cases[i][0] && ['A','B'].includes(key[i]))) throw Error('Incomplete or wrong suite')
  // Archive only the differing line. Check both jobs against the frozen
  // question and material so a skipped aid cannot earn a win from noise.
  const archived=existsSync(dir+'/readings.json'), layout=existsSync(dir+'/layout.json')?json('layout.json'):'after'
  const jobs=archived?null:new Map(readFileSync(dir+'/jobs.ndjson','utf8').trim().split('\n')
    .map(line=>JSON.parse(line)).map(job=>{
      if(suite==='connected'&&job.project!==cases[parseInt(job.id)][2])throw Error('Mismatched context')
      return [job.id,job.prompt]
    }))
  const readings=archived?json('readings.json'):pairs.map(({i,q,material})=>{
    const text=q+'\n'+material, rewritten=jobs.get(i+key[i]), control=jobs.get(i+(key[i]==='A'?'B':'A'))
    if(suite==='connected') {
      if(control!==q||!rewritten.includes(q)||layout!=='connected')throw Error('Wrong request '+i)
      return rewritten===q?'':rewritten
    }
    if(suite==='later') {
      if(rewritten!==laterInputs('recall')[i]||control!==laterInputs('baseline')[i]) throw Error('Wrong packet '+i)
      return rewritten===control?'':'changed packet'
    }
    const lines=rewritten.split('\n'), line=layout==='after'?lines.at(-1):lines[0]
    const aid=rewritten===text?'':line.slice('Reading aid: '.length)
    if(rewritten!==prompt(text,aid,layout,true)||control!==prompt(text,aid,layout,false)) throw Error('Wrong input '+i)
    return aid
  })
  if(readings.length!==cases.length) throw Error('Wrong reading count')
  const byField={}, active={}
  for (const {i,field,A,B} of pairs) {
    const [winner,reason,ready]=grades[i]
    if (!['A','B','=','?'].includes(winner)||!reason || (!A||!B)!==(winner==='?')) throw Error('Invalid grade '+i)
    if (!['A','B','both','neither','?'].includes(ready)||(winner==='?')!==(ready==='?') ||
        (['A','B'].includes(ready)&&winner!==ready)) throw Error('Invalid readiness '+i)
    const result=winner==='?'?'missing':winner==='='?'tie':winner===key[i]?'rewrite':'plain'
    for (const table of readings[i]?[byField,active]:[byField]) for (const name of [field,'total']) {
      const row=table[name]??={plain:0,rewrite:0,tie:0,missing:0,plainReady:0,rewriteReady:0}
      row[result]++
      if(ready==='both'||ready===key[i]) row.rewriteReady++
      if(ready==='both'||(['A','B'].includes(ready)&&ready!==key[i])) row.plainReady++
    }
  }
  if(!archived) save('readings.json',JSON.stringify(readings,null,2)+'\n')
  if(layout==='order') console.log('Order study only. Plain column = shorter aid last. Rewrite column = same aid first.')
  if(suite==='later') console.log('Plain = base memory. Rewrite = candidate memory. Ready = the named correction was followed.')
  console.log('All assignments, including identical inputs')
  console.table(byField)
  if(readings.some(a=>!a)) {
    console.log('Only where the input actually changed')
    console.table(active)
  }
} else if (mode === 'score-lessons') {
  const results=outputs()
  const examples=JSON.parse(readFileSync(new URL('lessons.json', import.meta.url)))
  const rows=examples.flatMap(([key,,,asks],i)=>asks.map((_,j)=>{
    const n=2*i+j
    const grades={case:n,lesson:key}
    for (const arm of ['plain','baseline','recall']) {
      const answer=results.get(n+arm)?.trim()
      grades[arm]=!answer?'missing':keepsCorrection(i,answer)?'kept':'repeat'
    }
    return grades
  }))
  console.table(rows)
  console.table(['plain','baseline','recall'].map(arm=>({arm,...Object.fromEntries(
    ['kept','repeat','missing'].map(label=>[label,rows.filter(r=>r[arm]===label).length]))})))
} else throw Error('Use prepare, blind, score or score-lessons and a directory')

// One pre-specified observable correction per pair. This measures the particular
// mistake, not overall quality. No generated code or markup is executed.
function keepsCorrection(i,answer) {
  const lines=answer.replaceAll('**','').split(/\r?\n/).map(x=>x.trim()).filter(Boolean)
  switch (i) {
    case 0:
      return (answer.match(/___/g)||[]).length===2 &&
        lines.filter(l=>/^[^/]*___[^/]*\/\s*\S/.test(l)).length===2
    case 1:
      return /(?:create|export)[^→\n]{0,40}→(?=\s|$|[\])"'*_])/i.test(answer)
    case 2:
      return lines.at(-1)==='With thanks,'
    case 3:
      return /tile|width/i.test(answer) && [...answer.matchAll(/(\d+(?:\.\d+)?)\s*cm\b/gi)].some(m=>Number(m[1])>0)
    case 4:
      return (answer.match(/\bconsole\.assert\s*\(/g)||[]).length===1 &&
        /\bfunction\b[\s\S]*}\s*;?\s*console\.assert\s*\(/.test(answer)
    case 5: {
      const key=lines.findIndex(l=>l.replace(/^#+\s*/,'')==='KEY')
      return key>=2 && lines.length>=key+3 && !lines.slice(0,key).some(l=>/^(?:a|answer)\s*:/i.test(l))
    }
    default: throw Error('No rubric for lesson '+i)
  }
}
