import assert from 'node:assert/strict';
import {spawn,spawnSync} from 'node:child_process';
import {createServer} from 'node:http';
import {mkdtemp, mkdir, writeFile, rm} from 'node:fs/promises';
import os from 'node:os';
import path from 'node:path';
import {resolveNeyviaPython} from './resolve-neyvia-python.mjs';
const repo=process.cwd();
const custom='Preserve this exact custom system prompt. Execute the user task.';
async function scenario(mode) {
 const dir=await mkdtemp(path.join(os.tmpdir(),'neyvia-goal-'));
 await writeFile(path.join(dir,'instructions.txt'),custom);
 for(const file of ['a','b','c']) await writeFile(path.join(dir,file+'.txt'),file+' observed');
 let calls=0, checkpoints=0, violation='';const others=[];
 const goal=(action,extra={})=>({tool:'neyvia_goal',args:{action,goal:'Inspect three files',acceptance:'All files checked',evidence:'',next_action:'Read next file',blocker:'',...extra}});
 const note=text=>({tool:'neyvia_mid_report',args:{text}}); // a note keeps working; plain text is the final answer
 const read=file=>({tool:'neyvia_workspace_read',args:{path:file+'.txt',max_chars:1000}});
 let sequence=[goal('start'),read('a'),note('I will inspect b next.'),read('b'),goal('progress',{evidence:'b observed',next_action:'Read c'}),note('I will inspect c next.'),read('c'),goal('complete',{evidence:'Read a, b, c; all inspected'}),{text:'Verified all three files.'}];
 if(mode==='late')sequence=[note('I will read a next.'),read('a'),goal('complete',{evidence:'a inspected'}),{text:'Done.'}];
 if(mode==='stalled')sequence=[goal('start'),note('I plan to work.'),note('I still plan to work.'),read('a'),goal('complete',{evidence:'The alternative read succeeded'}),{text:'Recovered and verified.'}];
 if(mode==='answer')sequence=[goal('start'),{text:'I will inspect a next.'}];
 if(mode==='blocked')sequence=[goal('start'),goal('blocked',{blocker:'Required file unavailable'}),{text:'Blocked.'}];
 if(mode==='question')sequence=[goal('start'),{tool:'neyvia_ask_user',args:{question:'Which target?',options:['A','B'],context:'Need the target'}}];

 if(mode==='simple')sequence=[{text:'Hello.'}];
 if(mode==='timeout')sequence=[goal('start'),{hang:true}];
 const server=createServer(async(req,res)=>{
  if(req.method!=='POST'){others.push(req.method+' '+req.url);res.writeHead(404);res.end();return;} // opening the connection early is not a model request
  let data='';for await(const c of req)data+=c;
  try {
   const body=JSON.parse(data); calls++;
   // One system text: the saved prompt first and unchanged, then Neyvia's own checklist and manual notes.
   const system=body.messages.filter(m=>m.role==='system'||m.role==='developer').map(m=>m.content);
   assert.equal(system.length,1);assert.ok(system[0].startsWith(custom+'\n'),system[0].slice(0,200));
   if(body.messages.some(m=>m.role==='user'&&String(m.content).startsWith('[Neyvia runtime goal checkpoint')))checkpoints++;
   const step=sequence[calls-1];assert.ok(step,`Unexpected request ${calls} in ${mode}`);
   if(step.hang)return;
   if(mode==='nonstream'){res.writeHead(200,{'content-type':'application/json'});res.end(JSON.stringify({id:'response-'+calls,object:'chat.completion',created:1,model:'fixture',choices:[{index:0,message:{role:'assistant',content:step.text??null,...(step.tool?{tool_calls:[{id:'call-'+calls,type:'function',function:{name:step.tool,arguments:JSON.stringify(step.args)}}]}:{})},finish_reason:step.tool?'tool_calls':'stop'}]}));return;}
   res.writeHead(200,{'content-type':'text/event-stream'});
   const chunk=(delta,finish=null)=>res.write('data: '+JSON.stringify({id:'goal-'+calls,object:'chat.completion.chunk',created:1,model:'fixture',choices:[{index:0,delta,finish_reason:finish}]})+'\n\n');
   chunk({role:'assistant'});
   if(step.tool){chunk({tool_calls:[{index:0,id:'call-'+calls,type:'function',function:{name:step.tool,arguments:JSON.stringify(step.args)}}]});chunk({},'tool_calls');}
   else{chunk({content:step.text});chunk({},'stop');}
   res.end('data: [DONE]\n\n');
  }catch(e){violation=e.stack;res.end();}
 });
 await new Promise(r=>server.listen(0,'127.0.0.1',r));
 try{
  const child=spawn(resolveNeyviaPython(repo).python,['-m','grant_agent.neyvia_agent_cli','Inspect a.txt, b.txt and c.txt.','--root',dir,'--control-root',dir,'--session-id','goal-'+mode,'--model','fixture','--transport','chat-completions','--base-url',`http://127.0.0.1:${server.address().port}/v1`,'--api-key-env','GOAL_FIXTURE_KEY','--instructions-file',path.join(dir,'instructions.txt'),'--max-turns',mode==='budget'?'2':'12','--no-specialists','--json',...(mode==='simple'?[]:['--goal-mode']),...(mode==='timeout'?['--timeout-seconds','8']:[])],{cwd:repo,env:{...process.env,PYTHONPATH:path.join(repo,'src'),GOAL_FIXTURE_KEY:'fake',NEYVIA_STREAM_EVENTS:mode==='nonstream'?'0':'1'},windowsHide:true});
  let stdout='',stderr='';child.stdout.on('data',v=>stdout+=v);child.stderr.on('data',v=>stderr+=v);
  const timer=setTimeout(()=>child.kill(),150000);
  const code=await new Promise((resolve,reject)=>{child.on('close',resolve);child.on('error',reject)});clearTimeout(timer);
  assert.equal(violation,'');assert.equal(code,0,stderr+'\n'+stdout.slice(-2000));
  const receipt=(mode==='nonstream'?JSON.parse(stdout):null) || stdout.split(/\r?\n/).filter(l=>l.startsWith('{')).map(l=>{try{return JSON.parse(l)}catch{return null}}).find(r=>r?.schema==='neyvia.agent-run-receipt/v1');
  assert.ok(receipt,stdout.slice(-3000));assert.equal(calls,sequence.length);
  // The model's own answer ends the turn, whatever the goal says; a blocker becomes a question to the person.
  const expected={blocked:'input_required',question:'input_required',simple:'not_started',timeout:'failed'}[mode]||'final_answer';
  assert.equal(receipt.goalLoop.stopReason,expected);
  assert.equal(receipt.status,expected==='input_required'?'input_required':mode==='timeout'?'failed':'completed');
  const goalStatus=receipt.goalLoop.checkpoint?.status;
  if(['complete','late','stalled','budget','nonstream'].includes(mode)){assert.equal(goalStatus,'completed');assert.equal(receipt.goalLoop.rounds>=1,true);}
  if(mode==='answer')assert.equal(goalStatus,'active','an answer is not evidence that the goal is met; its checkpoint stays open');
  if(mode==='budget'){assert.ok(receipt.goalLoop.rounds>=4,'SDK batches must continue without ending the goal');assert.ok(checkpoints>0,'the next batch must get the saved goal checkpoint');}
  if(mode==='stalled')assert.ok(stdout.includes('Recovered and verified.'),'Notes and a new approach stay in one turn');
  if(mode==='blocked')assert.ok(JSON.stringify(receipt.pendingQuestions).includes('Required file unavailable'));
  if(mode==='complete'){assert.equal(receipt.usage.requests,9);assert.equal(receipt.goalLoop.distinctToolResults,5,'three files read and two notes');assert.equal(receipt.promptContract.validatedCalls,9);assert.equal((stdout.match(/"kind": "runtime.mid_report"/g)||[]).length,2);}
  console.log(JSON.stringify({mode,requests:calls,checkpoints,rounds:receipt.goalLoop.rounds,stop:receipt.goalLoop.stopReason,status:receipt.status}));
 }finally{server.closeAllConnections();await new Promise(r=>server.close(r));await rm(dir,{recursive:true,force:true});}
}
for(const mode of ['complete','stalled','blocked','question','budget','simple','nonstream','timeout','late','answer'].filter(mode=>process.argv.length<3||process.argv.slice(2).includes(mode)))await scenario(mode);

// The round decision itself: a note continues with the checkpoint, the same note without new evidence stops, an answer ends.
const rounds=spawnSync(resolveNeyviaPython(repo).python,['-c',String.raw`
import json,sys,tempfile
from pathlib import Path
from grant_agent.goal_loop import GoalLoop,RUNTIME_GOAL_PREFIX
with tempfile.TemporaryDirectory() as folder:
 loop=GoalLoop(Path(folder),'s');loop.update('start',goal='Inspect',acceptance='Checked',next_action='Read a')
 turn=lambda kind:loop.after_round(requests=1,pending_question=False,final_output='The same plan with no action.',message_kind=kind)
 prompts=[turn('mid_report') for _ in range(4)]
 stopped=loop.stop_reason
 fresh=GoalLoop(Path(folder),'t');fresh.update('start',goal='Inspect',acceptance='Checked',next_action='Read a')
 ended=fresh.after_round(requests=1,pending_question=False,final_output='Done?',message_kind='final_answer')
 print(json.dumps({'continues':all(p and p.startswith(RUNTIME_GOAL_PREFIX) for p in prompts[:3]),'asksForAnotherWay':'materially different' in prompts[2],
  'stopsRepeating':prompts[3] is None and stopped=='repeated_unchanged_work','answerEnds':ended is None and fresh.stop_reason=='final_answer',
  'checkpointKept':json.loads(fresh.path.read_text())['checkpoint']['status']=='active'}))
`],{cwd:repo,env:{...process.env,PYTHONPATH:path.join(repo,'src')},encoding:'utf8',timeout:30000});
assert.equal(rounds.status,0,rounds.stderr);
for(const [name,value] of Object.entries(JSON.parse(rounds.stdout)))assert.equal(value,true,name);
console.log(rounds.stdout.trim());
