import assert from 'node:assert/strict';
import {spawnSync} from 'node:child_process';
import {mkdirSync,mkdtempSync,readFileSync,rmSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {createHash} from 'node:crypto';
import path from 'node:path';
import {fileURLToPath} from 'node:url';
import {resolveNeyviaPython} from './resolve-neyvia-python.mjs';
const root=path.resolve(path.dirname(fileURLToPath(import.meta.url)),'..');
// Its own registry of two projects: the check needs no computer where somebody already saved some.
const state=mkdtempSync(path.join(tmpdir(),'neyvia-workspace-bootstrap-'));
process.on('exit',()=>rmSync(state,{recursive:true,force:true}));
const registry=path.join(state,'.agent_control/workspaces.json');
const python=resolveNeyviaPython(root).python;
const environment={...process.env,PYTHONPATH:path.join(root,'src')};
for(const name of ['First project','Second project'])mkdirSync(path.join(state,name));
const saved=spawnSync(python,['-c',`import sys
from pathlib import Path
from grant_agent.mission_control import ControlRoomStore
store=ControlRoomStore(Path(sys.argv[1]))
for name in ('First project','Second project'):store.upsert_workspace(name=name,root_path=str(Path(sys.argv[1])/name),default_runtime='neyvia-agent')
`,state],{cwd:root,env:environment,encoding:'utf8',timeout:60000});
assert.equal(saved.status,0,saved.stderr||String(saved.error));
const before=readFileSync(registry);
const expected=JSON.parse(before);
for(const name of ['First project','Second project'])assert(expected.some(w=>w.name===name),name);
const started=Date.now();
const proc=spawnSync(python,['-m','grant_agent.desktop_bridge','--root',state],{
  cwd:root,env:environment,encoding:'utf8',timeout:60000,maxBuffer:8*1024*1024,
  input:JSON.stringify({command:'get_control_room_summary_command',payload:{payload:{root:null,summaryMode:'bootstrap'}}}),
});
assert.equal(proc.status,0,proc.stderr||proc.stdout||String(proc.error));
const result=JSON.parse(proc.stdout);
assert.equal(result.ok,true,result.error);
assert.equal(result.data.summaryMode,'bootstrap');
assert.deepEqual(result.data.workspaces.map(w=>w.workspace_id).sort(),expected.map(w=>w.workspace_id).sort());
assert.deepEqual(readFileSync(registry),before,'Reading startup state must preserve registrations');
const route=readFileSync(path.join(root,'web/src/neyvia/next/nxApi.js'),'utf8');
assert(route.includes('invoke("call_desktop_backend_command", { request: { command, payload } })'),'Desktop must use the backend that honors bootstrap mode');
const receipt={ok:true,transport:'desktop bridge',summaryMode:result.data.summaryMode,elapsedMs:Date.now()-started,
  workspaces:result.data.workspaces.map(({workspace_id,name,root_path})=>({workspace_id,name,root_path})),registryUnchanged:true,
  registrySha256:createHash('sha256').update(before).digest('hex')};
console.log(JSON.stringify(receipt));
