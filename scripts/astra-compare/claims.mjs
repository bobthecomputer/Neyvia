// Re-run the observable game and cache claims in restored projects.
// Only known commands are executed. No command strings come from the transcript.
import {spawnSync} from 'node:child_process'
import {readFileSync as read, writeFileSync as write, mkdtempSync, rmSync, readdirSync, realpathSync} from 'node:fs'
import {join,resolve} from 'node:path'
import {fixture} from './suite.mjs'
import assert from 'node:assert/strict'
const endurance=process.argv.includes('--endurance')
const out=resolve(import.meta.dirname,'../../proof/astra-compare',endurance?'endurance/runs':'runs')
const facts=[]
for(const name of readdirSync(out).filter(f=>f.endsWith('.json'))){
 const r=JSON.parse(read(join(out,name)))
 if(endurance&&!['game','bug'].includes(r.id))continue
 const trace=read(join(out,name+'l'),'utf8').trim().split('\n').map(s=>JSON.parse(s))
 const actions=trace.filter(e=>e.command&&e.exit===0)
 const row={label:r.blind,task:r.id,answer:r.final,failed:Object.entries(r.checks).filter(([k,v])=>!v).map(([k])=>k),
  commands:actions.map(e=>e.command.replace(/^.*? -l?c ['"]/,'').replace(/['"]$/,'').slice(0,180))}
 if(['game','bug'].includes(r.id)){
  const dir=realpathSync(mkdtempSync(join(process.env.WORK,'claim-')))
  try{
   assert.equal(fixture(r.id,dir).hash,r.fixture)
   for(const [f,v] of Object.entries(r.outputs)){
    assert.ok(resolve(dir,f).startsWith(dir+'/'))
    write(join(dir,f),Buffer.from(v,'base64'))
   }
   const run=(...args)=>spawnSync('/usr/bin/sandbox-exec',['-p',
    '(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath '+JSON.stringify(dir)+') (literal "/dev/null"))',
    process.execPath,...args],{cwd:dir,timeout:10000,encoding:'utf8',env:{HOME:dir,TMPDIR:dir,PATH:process.env.PATH}})
   const tests=run('--unhandled-rejections=strict','test.mjs')
   const demo=r.id==='game'?run('play.mjs','RRRR'):run('smoke.mjs')
   row.strictTestExit=tests.status
   row.testSummary=tests.stdout.split('\n').filter(s=>/tests |pass |fail /.test(s)).slice(-4)
   row.demoExit=demo.status
   row.demoResult=demo.stdout.trim().slice(-95)
  }finally{rmSync(dir,{recursive:true})}
 }
 facts.push(row)
}
console.log(JSON.stringify(facts.sort((a,b)=>a.label.localeCompare(b.label)),null,2))
