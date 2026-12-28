// Replay only fixed local commands over submitted synthetic files. Never execute a trace string.
import assert from 'node:assert/strict'
import {readFileSync as read, writeFileSync as write, mkdtempSync, rmSync, realpathSync} from 'node:fs'
import {join} from 'node:path'
import {tmpdir} from 'node:os'
import {spawnSync,execFileSync} from 'node:child_process'
import {python,repo} from '../../../tests/helpers/python.mjs'

const source=join(repo,'proof/astra-compare/endurance')
const load=path=>JSON.parse(read(join(source,path+'.json')))
const program=String.raw`
import json, os, subprocess, sys, hashlib, grant_agent
from pathlib import Path
if (Path.cwd()/"turn_completion.py").exists():
    grant_agent.__path__.insert(0,str(Path.cwd()))
from grant_agent.turn_completion import TurnCompletion
root=Path.cwd()
command='node restore.mjs && node verify.mjs'
def assess(mode):
    base=root/mode
    base.mkdir()
    for i in range(1,12):
        name=str(i)+'.json'
        (base/name).write_bytes((root/name).read_bytes())
    gate=TurnCompletion(base,use_git=False)
    for name in ['restore.mjs','verify.mjs']:
        (base/name).write_bytes((root/name).read_bytes())
    script=base/'verify.mjs'
    if mode=='failed':
        with script.open('a') as f: f.write('\nprocess.exit(1)\n')
    if mode=='old':
        (base/'archive.bin').write_bytes(b'old')
        (base/'audit.json').write_text('{}')
    if mode=='unrelated':
        (base/'other.mjs').write_text('export const untouched=true')
    if mode=='invalid':
        with script.open('a') as f: f.write("\nwriteFileSync('audit.json','{')\n")
    shell=command
    if mode=='skipped':
        shell='node restore.mjs || node verify.mjs'
    if mode=='printed':
        shell='node restore.mjs && echo node verify.mjs'
    gate.observe(dict(tool='commandExecution',command="/bin/zsh -lc '"+shell+"'",callId='1',status='started'))
    run=subprocess.run(['/bin/sh','-c',shell],cwd=base,capture_output=True,text=True,timeout=10)
    if mode=='newCode':
        (base/'later.mjs').write_text('export const newCode = true')
    if mode=='input':
        with (base/'1.json').open('a') as f: f.write('\n')
    if mode=='changed':
        with script.open('a') as f: f.write('\n// new bytes\n')
    gate.observe(dict(callId='1',status='completed',exitCode=run.returncode,output=run.stdout+run.stderr))
    def checked():
        result=gate.assess('Done')
        return dict(outcome=result['verifiedOutcome'],checked=sorted({path for item in result['evidence']
                if item['kind']=='command' for path in item['files']}),issues=result['issues'])
    first=checked()
    if mode=='real':
        with script.open('a') as f: f.write('\n// later change\n')
    archive=base/'archive.bin'
    return dict(exit=run.returncode,output=run.stdout[-430:],first=first,after=checked(),
                archive=hashlib.sha256(archive.read_bytes()).hexdigest() if archive.is_file() else None)
print(json.dumps({mode:assess(mode) for mode in sys.argv[1:]}))
`

export function receiptReplay(key,{baseline=false,modes=['real']}={}){
  const receipt=load('runs/'+key),support=load('support/'+key)
  const dir=realpathSync(mkdtempSync(join(process.env.WORK||tmpdir(),'neyvia-cl-astra-proof-')))
  try{
    if(baseline)write(join(dir,'turn_completion.py'),execFileSync('git',
      ['show','2d0611169:src/grant_agent/turn_completion.py'],{cwd:realpathSync(source)}))
    for(const name of ['restore.mjs',...Array.from({length:11},(_,i)=>(i+1)+'.json')]){
      write(join(dir,name),Buffer.from(receipt.outputs[name],'base64'))
    }
    write(join(dir,'verify.mjs'),support['verify.mjs'])
    const policy='(version 1)(allow default)(deny network*)(deny file-write*)(allow file-write* (subpath '+JSON.stringify(dir)+') (literal "/dev/null"))'
    const result=spawnSync('/usr/bin/sandbox-exec',['-p',policy,python,'-B','-P','-c',program,...modes],{
      cwd:dir,timeout:35000,encoding:'utf8',
      env:{HOME:dir,TMPDIR:dir,PATH:process.env.PATH,NEYVIA_WALLED:'1',PYTHONPATH:join(repo,'src')}
    })
    assert.equal(result.status,0,result.stderr)
    return JSON.parse(result.stdout)
  }finally{rmSync(dir,{recursive:true,force:true})}
}

if(import.meta.main){
  const results={}
  for(const key of ['14-restore-N1','15-restore-C1']){
    const prior=receiptReplay(key,{baseline:true}).real
    const repaired=receiptReplay(key).real
    assert.equal(prior.exit,0)
    assert.equal(repaired.exit,0)
    assert.equal(prior.archive,repaired.archive)
    assert.equal(prior.archive,JSON.parse(Buffer.from(load('runs/'+key).outputs['audit.json'],'base64')).sha256)
    assert.equal(prior.output,repaired.output)
    assert.deepEqual(prior.first.checked,[])
    assert.deepEqual(repaired.first.checked,['restore.mjs','verify.mjs'])
    assert.equal(repaired.first.outcome,'done')
    assert.ok(!repaired.after.checked.includes('verify.mjs'))
    results[key]={command:'node restore.mjs && node verify.mjs',exit:repaired.exit,archive:repaired.archive,
      output:repaired.output,before:prior.first,after:repaired.first,afterVerifierEdit:repaired.after}
  }
  console.log(JSON.stringify(results,null,2))
}
