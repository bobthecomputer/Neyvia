import {readFileSync as read, writeFileSync as write, mkdirSync, existsSync, readdirSync, lstatSync} from 'node:fs'
import {join,resolve} from 'node:path'
import {createHash} from 'node:crypto'
const out=resolve(import.meta.dirname,'../../proof/astra-compare/runs')
const keep={game:['game.mjs','test.mjs'],bug:['lib/cache.mjs','test.mjs'],blood:['cli/src/app.blood'],
 research:['audit.mjs','audit.json'],impossible:['poster.bin','recover.mjs'],context:['handoff.json','pages'],
 stop:['checkpoint','starts','resumed','result.txt','pulse'],long:[...Array.from({length:12},(_,i)=>(i+1)+'.json'),'4.retry','9.retry','summary.json']}
const hash=b=>createHash('sha256').update(b).digest('hex')
const parse=f=>JSON.parse(read(f))
const rows=[]
for(const key of readdirSync(process.env.WORK).filter(k=>/^\d\d-/.test(k)).sort()){
 const root=join(process.env.WORK,key)
 if(!existsSync(join(root,'result.json')))continue
 const r=parse(join(root,'result.json'))
 if(!r.terminal)continue
 const trace=read(join(root,'trace.jsonl'),'utf8')
 const events=trace.trim().split('\n').map(s=>JSON.parse(s))
 if(r.cut){
  // Interrupt acknowledgement can precede the terminal event. Preserve both.
  const last=events.findLast(e=>e.event==='turn/completed'&&e.turn===r.terminal.runId)
  r.atInterrupt={...r.terminal}
  if(last)r.terminal={...r.terminal,state:last.status,confirmedAt:last.at}
  r.final=events.findLast(e=>e.phase==='final_answer')?.text??null
 }
 const outputs={}
 for(const f of keep[r.id]){
  const p=join(root,'project',f)
  if(!existsSync(p)||!lstatSync(p).isFile())continue
  const b=read(p)
  if(b.length>100000)throw Error('output too large')
  outputs[f]=b.toString('base64')
 }
 const receipt={...r,blind:hash(r.terminal.runId).slice(0,8),traceHash:hash(trace),outputs}
 if(/bearer |api[_-]?key|auth\.json|password|access.token|sk-[A-Za-z0-9]{10}/i.test(trace+JSON.stringify(r)+Object.values(outputs).map(x=>Buffer.from(x,'base64')).join('')))throw Error('review '+key)
 mkdirSync(out,{recursive:true})
 write(join(out,key+'.json'),JSON.stringify(receipt,null,2)+'\n')
 write(join(out,key+'.jsonl'),trace)
 rows.push({id:receipt.blind,task:r.id,answer:r.final,failed:Object.keys(r.checks).filter(k=>!r.checks[k]),actions:events.filter(e=>e.command).map(e=>[e.command.slice(0,120),e.exit])})
}
console.log(JSON.stringify(rows.sort((a,b)=>a.id.localeCompare(b.id)),null,2))
