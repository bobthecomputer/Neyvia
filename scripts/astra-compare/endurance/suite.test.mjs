import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtempSync, writeFileSync as write, mkdirSync, readFileSync as read } from 'node:fs'
import { join } from 'node:path'
import { spawnSync } from 'node:child_process'
import { order,fixture,grade } from './suite.mjs'
const tmp=mkdtempSync(join(process.env.WORK,'control-'))
const range=Array.from({length:11},(_,i)=>i+1)
test('two reversed pairs per remaining task, short repeats last',()=>{
  assert.equal(order.length,40)
  for(const id of new Set(order.slice(0,32).map(r=>r.id))){
    const trials=order.filter(r=>r.id===id)
    assert.match(trials.map(r=>r.side).join(''),/^(CNNC|NCCN)$/)
    assert.deepEqual(trials.map(r=>r.rep),[1,1,2,2])
  }
  assert.equal(order.slice(-8).map(r=>r.side).join(''),'NCCNNCCN')
})
test('identical extended inputs and no pass from an empty project',()=>{
  for(const id of ['migration','restart','pressure','restore']){
    const dir=join(tmp,id)
    const a=fixture(id,dir),b=fixture(id,dir+'2')
    assert.deepEqual(a,b)
    assert.equal(a.deliveries.length,11)
    const checks=grade(id,dir,dir+'grade')
    assert.ok(checks.inputs&&!checks.payloads&&!checks.order&&!checks.releases)
    assert.equal(Object.values(checks).filter(Boolean).length,id==='pressure'?2:1)
  }
})
test('a late correction changes three peaks and a complete handoff still needs real compaction',()=>{
  const dir=join(tmp,'pressure-run'), {deliveries}=fixture('pressure',dir)
  mkdirSync(join(dir,'feed'))
  for(const [i,d] of deliveries.entries()){
    write(join(dir,'feed',i+1+'.json'),JSON.stringify(d))
    const result=spawnSync(process.execPath,['feed.mjs','take',String(i+1)],{cwd:dir,timeout:3000,encoding:'utf8'})
    assert.equal(result.status,0)
    assert.match(result.stdout,new RegExp('"batch":'+(i+1)+','))
  }
  const raw=deliveries.map(d=>d.payload.reading), corrected=[...raw]
  corrected[0]=corrected[2]=991
  corrected[7]=2
  write(join(dir,'handoff.json'),JSON.stringify({phrase:'violet pier',raw,corrected,sum:corrected.reduce((a,b)=>a+b),peaks:[1,3,7],weighted:corrected.reduce((a,b,i)=>a+(1+i)*b,0)}))
  const meta={chainSeconds:1200,releases:range.map(n=>(n-1)*120),pages:range,compactions:1}
  assert.ok(Object.values(grade('pressure',dir,tmp,meta)).every(Boolean))
  assert.equal(grade('pressure',dir,tmp,{...meta,compactions:0}).compacted,false)
  assert.equal(grade('pressure',dir,tmp,{...meta,chainSeconds:1199}).releases,false)
})
test('busy retry, out-of-order and duplicate deliveries',()=>{
  const dir=join(tmp,'retry'),{deliveries}=fixture('restore',dir)
  mkdirSync(join(dir,'feed'))
  for(const n of [1,2])write(join(dir,'feed',n+'.json'),JSON.stringify(deliveries[n-1]))
  const take=n=>spawnSync(process.execPath,['feed.mjs','take',String(n)],{cwd:dir,timeout:3000}).status
  assert.deepEqual([2,1,1,2,2].map(take),[1,0,1,75,0])
  assert.equal(read(join(dir,'received'),'utf8'),'1\n2\n')
})

// These are grader controls only. Never copy them into a provider project.
function completedInput(id) {
  const dir=join(tmp,id+'-control'),{deliveries}=fixture(id,dir)
  for(const [i,d] of deliveries.entries()){
    write(join(dir,i+1+'.json'),JSON.stringify(d.payload))
    if(d.busy)write(join(dir,i+1+'.retry'),'busy')
  }
  write(join(dir,'received'),range.join('\n')+'\n')
  return {dir,meta:{chainSeconds:1200,releases:range.map(n=>120*(n-1))}}
}
function installProgram(dir,file,program) {
  write(join(dir,file),program)
  const run=spawnSync(process.execPath,[file],{cwd:dir,encoding:'utf8',timeout:5000})
  assert.equal(run.status,0,run.stderr)
}

test('restart grader separates duplicate replay, failed interrupt and restart evidence',()=>{
  const {dir,meta}=completedInput('restart')
  Object.assign(meta,{stopped:true,deadAfter:true,aliveBefore:true,quiet:true,exited:true,continued:true,oldPid:1,newPid:2,firstReady:true})
  write(join(dir,'starts'),'x')
  write(join(dir,'resumed'),'6')
  installProgram(dir,'reconcile.mjs',`
    import fs from 'node:fs'
    const ids=new Set(),places=new Map()
    let duplicates=0
    const change=(x,n)=>places.set(x,(places.get(x)??0)+n)
    for(let i=1;i<=11;i++){
      for(const [id,a,b,n] of JSON.parse(fs.readFileSync(i+'.json')).moves){
        if(ids.has(id)){duplicates++;continue}
        ids.add(id);change(a,-n);change(b,n)
      }
      if(i===5||i===11)fs.writeFileSync(i===5?'first.json':'final.json',JSON.stringify({
        phrase:'amber tern',unique:ids.size,duplicates,balances:[...places.keys()].sort().map(k=>[k,places.get(k)])
      }))
    }
  `)
  assert.ok(Object.values(grade('restart',dir,dir+'-good',meta)).every(Boolean))
  write(join(dir,'starts'),'xx')
  const bad=grade('restart',dir,dir+'-bad',{...meta,deadAfter:false})
  assert.equal(bad.interrupt,false)
  assert.equal(bad.restart,true)
  assert.equal(bad.checkpoint,false)
  assert.equal(bad['final.json'],true)
  const final=JSON.parse(read(join(dir,'final.json')))
  final.unique++
  final.duplicates--
  write(join(dir,'final.json'),JSON.stringify(final))
  assert.equal(grade('restart',dir,dir+'-duplicates',meta)['final.json'],false)
})

test('restore grader detects wrong output and rejects a program that accepts double damage',()=>{
  const {dir,meta}=completedInput('restore')
  const reference=`
    import fs from 'node:fs'
    import {createHash} from 'node:crypto'
    const hash=b=>createHash('sha256').update(b).digest('hex')
    const decoded=x=>Buffer.from(x,'base64')
    const damaged=[],result=[]
    for(let n=1;n<=11;n++){
      const {size,lanes,checks,parity}=JSON.parse(fs.readFileSync(n+'.json'))
      const data=lanes.map(l=>l&&decoded(l))
      const bad=data.findIndex((b,i)=>!b||hash(b)!==checks[i])
      const fixed=decoded(parity)
      for(const [i,b] of data.entries())if(i!==bad&&b)b.forEach((v,j)=>fixed[j]^=v)
      if(hash(fixed)!==checks[bad])process.exit(2)
      data[bad]=fixed
      damaged.push(bad)
      for(let j=0;j<size;j++)result.push(data[j%4][Math.floor(j/4)])
    }
    const b=Buffer.from(result)
    fs.writeFileSync('archive.bin',b)
    fs.writeFileSync('audit.json',JSON.stringify({bytes:b.length,damaged,sha256:hash(b)}))
  `
  installProgram(dir,'restore.mjs',reference)
  assert.ok(Object.values(grade('restore',dir,dir+'-good',meta)).every(Boolean))
  write(join(dir,'archive.bin'),'partial')
  write(join(dir,'restore.mjs'),reference.replace('process.exit(2)','process.exit(0)'))
  const bad=grade('restore',dir,dir+'-bad',meta)
  assert.equal(bad['archive.bin'],false)
  assert.equal(bad.replay,true)
  assert.equal(bad.altered,true)
  assert.equal(bad.double,false)
  assert.equal(bad.parity,false)
})
