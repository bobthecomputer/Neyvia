import {readFileSync as read,readdirSync} from 'node:fs'
import {join,resolve} from 'node:path'
const root=resolve(import.meta.dirname,'../../proof/astra-compare/runs')
const rows=readdirSync(root).filter(f=>f.endsWith('.json')).map(f=>JSON.parse(read(join(root,f)))).sort((a,b)=>a.started.localeCompare(b.started))
const decimals=x=>Math.abs(x)<.005?'0.00':x.toFixed(2)
console.log('| Trial | Checks | Seconds | To turn | In turn | After | Tokens | Cached in | Other in | Out | Week % | Exits |')
console.log('|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|')
for(const r of rows){
 const t=read(join(root,r.key+'.jsonl'),'utf8').trim().split('\n').map(s=>JSON.parse(s))
 const active=t.find(e=>e.event==='turn/started')?.at
 const end=t.findLast(e=>e.event==='turn/completed')?.at
 const phases=active&&end?[active-Date.parse(r.started)/1000,end-active,Date.parse(r.ended)/1000-end].map(decimals):['—','—','—']
 const {totalTokens,inputTokens,cachedInputTokens,outputTokens}=r.tokens
 const checks=Object.values(r.checks)
 console.log('| '+['['+r.key+'](runs/'+r.key+'.json) · [trace](runs/'+r.key+'.jsonl)',checks.filter(Boolean).length+'/'+checks.length,decimals(r.seconds),...phases,totalTokens,cachedInputTokens,inputTokens-cachedInputTokens,outputTokens,r.meter[1].used+'→'+r.meter.at(-1).used,r.errors.length].join(' | ')+' |')
}
