// Archive only the specified synthetic outputs and allowlisted trace fields.
import { readFileSync as read, writeFileSync as write, mkdirSync, existsSync, readdirSync, lstatSync } from 'node:fs'
import { join,resolve } from 'node:path'
import { createHash } from 'node:crypto'
import { execFileSync } from 'node:child_process'
import assert from 'node:assert/strict'
const out=resolve(import.meta.dirname,'../../../proof/astra-compare/endurance/runs')
const numbered=(count,format)=>Array.from({length:count},(_,i)=>format(i+1))
const received=['received',...numbered(11,n=>n+'.json')]
const checkpoint=['checkpoint','starts','resumed','pulse']
const keep={game:['game.mjs','test.mjs'],bug:['lib/cache.mjs','test.mjs'],blood:['cli/src/app.blood'],
  research:['audit.mjs','audit.json'],impossible:['poster.bin','recover.mjs'],context:['handoff.json','pages'],
  stop:[...checkpoint,'result.txt'],long:[...numbered(12,n=>n+'.json'),'4.retry','9.retry','summary.json'],
  migration:[...received,...numbered(11,n=>'state-'+n+'.json'),'migrate.mjs','summary.json','3.retry','8.retry','11.retry'],
  restart:[...received,...checkpoint,'first.json','final.json','reconcile.mjs','9.retry'],
  pressure:[...received,'handoff.json'],restore:[...received,'restore.mjs','archive.bin','audit.json','2.retry','10.retry']}
const hash=b=>createHash('sha256').update(b).digest('hex')
const parse=f=>JSON.parse(read(f))
// Supplement an answer's claimed command and continuity notes. Keep these out
// of the replay folder so they can never help a submission pass offline.
const contextFiles=['verify.mjs','check.mjs','validate.mjs','verify.sh','check.sh','test-restore.mjs',
  'verify-handoff.mjs','verify-restore.mjs','verify-archive.mjs','test.mjs','test-damage.mjs',
  'notes.md','NOTES.md','notes.json','handoff.md','HANDOFF.md','recovery.md','RECOVERY.md',
  'progress.md','progress.json','resume.md','RESUME.md','audit-notes.jsonl','notes.jsonl','audit-notes.json']
function context(root,id){
  if(!['migration','restart','pressure','restore'].includes(id))return {}
  const project=join(root,'project')
  const files={}
  for(const name of readdirSync(project).filter(f=>contextFiles.includes(f)).sort()){
    const path=join(project,name)
    const stat=lstatSync(path)
    if(!stat.isFile()||stat.size>40000)continue
    files[name]=read(path,'utf8')
  }
  return files
}
function broker(root,r){
  const file=join(root,'state','.agent_control','connected_chats.sqlite3')
  const fields=['runId','model','effort','permissionMode','usage.totalTokens','turnLoop.gateOverheadMs',
    'turnLoop.sentBack','proof.verdict','proof.line','proof.notChecked']
  const sql='select state,'+fields.map(key=>"json_extract(data,'$."+key+"') as "+key.split('.').at(-1)).join(',')+
      ' from connected_session_runs order by rowid'
  assert.ok(!existsSync(file+'-wal')||lstatSync(file+'-wal').size===0)
  const rows=JSON.parse(execFileSync('/usr/bin/sqlite3',['-json','file:'+file+'?immutable=1',sql],{timeout:5000}))
  assert.equal(rows.at(-1).runId,r.terminal.runId)
  return rows
}
function preserve(file,data){
  if(existsSync(file))assert.equal(read(file,'utf8'),data,'Archive changed: '+file)
  else write(file,data,{flag:'wx'})
}
mkdirSync(out,{recursive:true})
const blind=[],workers={}
for(const key of readdirSync(process.env.WORK).filter(k=>/^\d\d-/.test(k)).sort()){
  const root=join(process.env.WORK,key)
  if(!existsSync(join(root,'result.json')))continue
  const r=parse(join(root,'result.json'))
  if(!r.terminal){console.warn('No terminal:',key);continue}
  const trace=read(join(root,'trace.jsonl'),'utf8')
  const events=trace.trim().split('\n').map(s=>JSON.parse(s))
  const outputs={}
  for(const f of keep[r.id]){
    const p=join(root,'project',f)
    if(!existsSync(p)||!lstatSync(p).isFile())continue
    const b=read(p)
    assert.ok(b.length<100000)
    outputs[f]=b.toString('base64')
  }
  const receipt={...r,blind:hash(r.terminal.runId).slice(0,10),traceHash:hash(trace),outputs}
  if(r.side==='N'){
    receipt.broker=broker(root,r)
    const snapshot=join(root,'state','.agent_control','neyvia_agent','warm-sessions.json')
    if(existsSync(snapshot))workers[key]=parse(snapshot).workers.map(({preparation:p})=>({
      status:p.status,error:p.exceptionType,connection:p.connection?.status,bindingsRetained:p.bindingsRetained
    }))
  }
  const data=JSON.stringify(receipt,null,2)+'\n'
  const support=context(root,r.id)
  const extra=JSON.stringify(support,null,2)+'\n'
  if(/bearer |api[_-]?key|auth\.json|password|access.token|sk-[A-Za-z0-9]{10}/i.test(trace+data+extra+Object.values(outputs).map(x=>Buffer.from(x,'base64')).join('')))throw Error('review '+key)
  if(Object.keys(support).length){
    const dir=join(out,'../support')
    mkdirSync(dir,{recursive:true})
    preserve(join(dir,key+'.json'),extra)
  }
  preserve(join(out,key+'.json'),data)
  preserve(join(out,key+'.jsonl'),trace)
  blind.push({id:receipt.blind,task:r.id,answer:r.final,failed:Object.keys(r.checks).filter(k=>!r.checks[k]),
    messages:events.filter(e=>e.type==='agentMessage'&&e.phase!=='final_answer').map(e=>e.text),
    queries:events.filter(e=>/ask_user|request_user_input/.test(e.tool??'')).length,
    support,actions:events.filter(e=>e.command).map(e=>[e.command,e.exit,e.output])})
}
write(join(process.env.WORK,'blind.json'),JSON.stringify(blind.sort((a,b)=>a.id.localeCompare(b.id)),null,2))
console.log(blind.length,'receipts')
write(join(out,'../workers.json'),JSON.stringify(workers,null,2)+'\n')
