import {spawnSync,execFileSync} from 'node:child_process'
import {mkdirSync,writeFileSync as write,readFileSync as read,mkdtempSync,rmSync} from 'node:fs'
import {join,resolve} from 'node:path'
import {fixture} from './suite.mjs'
import assert from 'node:assert/strict'
const repo=resolve(import.meta.dirname,'../..')
const out=join(repo,'proof/astra-compare')
const first=JSON.parse(read(join(out,'runs/02-bug-N1.json')))
const result={}
const root=mkdtempSync(join(process.env.WORK,'recheck-'))
try{
 for(const rev of ['e132dbd22','working']){
  const cwd=join(root,rev)
  const pkg=join(cwd,'project')
  fixture('bug',pkg)
  for(const [name,value] of Object.entries(first.outputs))write(join(cwd,name.split('/').at(-1)),Buffer.from(value,'base64'))
  if(rev!=='working')write(join(cwd,'turn_completion.py'),execFileSync('git',['show',rev+':src/grant_agent/turn_completion.py'],{cwd:repo}))
  const program=`
import grant_agent, os, json, shutil, subprocess
from pathlib import Path
grant_agent.__path__.insert(0,str(Path.cwd()))
from grant_agent.turn_completion import TurnCompletion
root=Path.cwd()/'project'
gate=TurnCompletion(root,use_git=False)
for f in ['test.mjs','lib/cache.mjs']:
    shutil.copyfile(Path(f).name,root/f)
command='node test.mjs && node smoke.mjs'
gate.observe(dict(tool='commandExecution',command=command,callId='1',status='started'))
run=subprocess.run(command,cwd=root,shell=True,capture_output=True,text=True,timeout=10)
gate.observe(dict(callId='1',status='completed',exitCode=run.returncode,output=run.stdout))
r=gate.assess('Done')
print(json.dumps(dict(command=command,exit=run.returncode,tests=run.stdout.strip().splitlines()[-9:],outcome=r['verifiedOutcome'],issues=r['issues'],files=sorted(r['evidence'][0]['files']))))
`
  const p=spawnSync(process.env.PY,['-B','-P','-c',program],{cwd,timeout:25000,encoding:'utf8',env:{HOME:cwd,TMPDIR:cwd,PATH:process.env.PATH,PYTHONPATH:join(repo,'src'),NEYVIA_WALLED:'1'}})
  assert.equal(p.status,0,p.stderr)
  const r=result[rev]=JSON.parse(p.stdout)
  assert.equal(r.exit,0)
  assert.equal(r.files.includes('lib/cache.mjs'),rev==='working')
 }
 console.log(JSON.stringify(result,null,2))
}finally{rmSync(root,{recursive:true})}
