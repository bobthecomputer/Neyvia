import {chromium} from 'playwright';
import fs from 'node:fs';
import path from 'node:path';
import assert from 'node:assert/strict';
const base='http://127.0.0.1:48500';
const proof=path.resolve('proof/n6-cloud/sidebar');fs.mkdirSync(proof,{recursive:true});
const browser=await chromium.launch({headless:true,executablePath:process.env.CHROMIUM_PATH || '/usr/bin/chromium',args:['--no-sandbox']});
const context=await browser.newContext({viewport:{width:1440,height:1100},serviceWorkers:'block',recordVideo:{dir:path.join(proof,'video'),size:{width:1440,height:1100}}});
await context.tracing.start({screenshots:false,snapshots:false});
const receipt={boundary:'Production HTTP/broker/UI with explicitly seeded cross-provider fixtures. No separate summary model is called. Real Codex attempt and its authentication failure are in real-run-attempt.json.',screenshots:[],errors:[],timeline:[]};
const page=await context.newPage();page.setDefaultTimeout(12000);page.on('pageerror',e=>receipt.errors.push(e.message));
async function request(route,data){const response=await context.request.post(base+route,{data,timeout:60000});const body=await response.json();assert.ok(response.ok()&&body.ok!==false,JSON.stringify(body));return body.data??body;}
async function command(command,payload){return request('/api/backend',{command,payload});}
async function tool(tool,args){return request('/api/ui/tools/call',{tool,arguments:args});}
const wait=ms=>new Promise(resolve=>setTimeout(resolve,ms));
try{
 await request('/api/auth/local-session',{});
 await page.goto(base+'/control?ui=next&preview-control=1');
 const setup=page.getByRole('button',{name:'Set up later',exact:true});
 await Promise.race([setup.waitFor(),page.getByRole('searchbox',{name:'Search chats'}).waitFor()]);
 if(await setup.isVisible())await setup.click();
 await page.getByRole('searchbox',{name:'Search chats'}).waitFor();
 await page.waitForTimeout(2500);
 await page.locator('select[aria-label="Order chats"]').selectOption('recent',{force:true});
 for(const theme of ['light','dark','star']){
   await page.getByRole('button',{name:'Settings',exact:true}).click();
   await page.locator(`[data-theme-id="${theme}"]`).click();
   await page.getByRole('button',{name:'Close Settings',exact:true}).click();
   await page.locator(`.nx-root[data-nx-theme="${theme}"]`).waitFor();await wait(700);
   await page.getByRole('button',{name:'Home',exact:true}).first().click();await wait(700);
   let file=`${theme}-sidebar.png`;await page.screenshot({path:path.join(proof,file)});receipt.screenshots.push(file);
   await page.getByRole('button',{name:'Answer here',exact:true}).click();
   await page.locator('.nx-side-answer [data-request-id="n6-live-question"]').waitFor();
   assert.ok(await page.getByRole('heading',{name:'Home',exact:true}).isVisible(),'Inline answer navigated away');
   file=`${theme}-inline-question.png`;await page.screenshot({path:path.join(proof,file)});receipt.screenshots.push(file);
   await page.getByRole('button',{name:'Close answer',exact:true}).click();
   await page.getByRole('button',{name:'Detach question',exact:true}).click();
   const card=page.locator('.nx-surface[data-window^="pane:question:"]:not(.is-leaving)');
   await card.locator('[data-request-id="n6-live-question"]').waitFor();
   const choice=card.locator('.nx-option').filter({hasText:'Phone'});await choice.click();
   await choice.press('Alt+Shift+ArrowLeft');await wait(400);assert.equal(await card.getAttribute('data-placement'),'side');
   assert.equal(await choice.getAttribute('aria-pressed'),'true','Moving reset the answer');
   file=`${theme}-detached-question.png`;await page.screenshot({path:path.join(proof,file)});receipt.screenshots.push(file);
   await choice.press('Alt+Shift+ArrowDown');
   const bubble=page.locator('[data-bubble-for^="pane:question:"]');await bubble.focus();await bubble.press('ArrowLeft');await bubble.press('ArrowUp');await bubble.press('Enter');
   await choice.waitFor();assert.equal(await choice.getAttribute('aria-pressed'),'true');
   file=`${theme}-floating-question.png`;await page.screenshot({path:path.join(proof,file)});receipt.screenshots.push(file);
   await card.getByRole('button',{name:'Close Question',exact:true}).click();
   await page.getByRole('button',{name:'Activity',exact:true}).first().click();
   await page.locator('.nx-act-list').getByRole('heading',{name:'Needs you',exact:true}).waitFor();
   await wait(2500);
   const text=await page.locator('body').innerText();assert.ok(!text.includes('32 still waiting for you'));assert.ok(!text.includes('<neyvia-continuity>'));
   const oldRows=await command('connected_sessions_list_command',{limit:100});
   assert.equal(oldRows.sessions.filter(s=>s.id.includes('n6-proof-old')&&s.attention?.relevant).length,0);
   assert.equal(oldRows.sessions.filter(s=>s.attention?.relevant).length,1);
   const count=await page.locator('.nx-act-top .nx-seg').innerText();assert.match(count,/Needs you\s*1/);receipt[theme]={overview:count,oldWaiting:0};
   file=`${theme}-agents.png`;await page.screenshot({path:path.join(proof,file)});receipt.screenshots.push(file);
   const atlas=page.locator('.nx-side-section-head').filter({hasText:'Atlas'}).first();
   if(await atlas.count()) { if(await atlas.getAttribute('aria-expanded')==='false')await atlas.click();
     await page.getByRole('navigation',{name:'Chat list'}).evaluate(el=>{el.scrollTop=el.scrollHeight});
     await wait(300);file=`${theme}-quiet-projects.png`;await page.screenshot({path:path.join(proof,file)});receipt.screenshots.push(file);
     await page.getByRole('navigation',{name:'Chat list'}).evaluate(el=>{el.scrollTop=0});
   }
 }
 // Use the same owner card and exact request id as the normal chat, once.
 const sent=[];const opened=[];
 page.on('request',request=>{if(request.url().endsWith('/api/backend')){const data=request.postDataJSON();
   if(data?.command==='connected_session_answer_command')sent.push(data.payload);
   if(['connected_session_send_command','connected_session_new_command'].includes(data?.command))opened.push(data.command);
 }});
 await page.getByRole('button',{name:'Detach question',exact:true}).click();
 await page.locator('.nx-surface[data-window^="pane:question:"] [data-request-id="n6-live-question"]').waitFor();
 await page.getByRole('button',{name:'Answer here',exact:true}).click();
 await page.locator('.nx-side-answer .nx-option').filter({hasText:'Phone'}).click();
 const answerResponse=page.waitForResponse(response=>response.url().endsWith('/api/backend')&&response.request().postDataJSON()?.command==='connected_session_answer_command');
 await page.locator('.nx-side-answer').getByRole('button',{name:'Send answer',exact:true}).click();
 const confirmed=await (await answerResponse).json();assert.notEqual(confirmed.ok,false,JSON.stringify(confirmed));
 await page.getByRole('button',{name:'Answer here',exact:true}).waitFor({state:'detached'});
 assert.ok(await page.locator('.nx-act-list').isVisible(),'Answer opened a different chat');
 assert.equal(sent.length,1);assert.equal(sent[0].requestId,'n6-live-question');assert.equal(sent[0].response.answers.device,'Phone');assert.deepEqual(opened,[]);
 const after=await command('connected_sessions_list_command',{limit:100});assert.equal(after.sessions.filter(s=>s.attention?.relevant).length,0);
 await page.locator('.nx-surface[data-window^="pane:question:"]:not(.is-leaving)').waitFor({state:'detached'});
 receipt.inlineAnswer={detachedClosed:true,ok:true,requestId:sent[0].requestId,answer:'Phone',sends:sent.length,openedChats:opened.length};
 await page.screenshot({path:path.join(proof,'star-answer-confirmed.png')});receipt.screenshots.push('star-answer-confirmed.png');
 if(process.argv.includes('--real-run')){
   const folder='/tmp/nx-sidebar-live';fs.mkdirSync(folder,{recursive:true});
   const response=await command('connected_session_new_command',{app:'codex',cwd:folder,title:'Sidebar live verification',requestId:'n6-live-'+Date.now(),
     message:'This is a finite sidebar status verification. Do not delegate, modify files, or ask a question. Use the shell tool to run python -c "import time; time.sleep(8); print(\'sidebar timeline verified\')" once, then reply exactly: Sidebar timeline verified.',
     options:{permissionMode:'read-only'}});
   receipt.liveStart=response;
   const runId=response.runId || response.run?.runId;let sid=response.sessionId || response.run?.sessionId;
   assert.ok(runId,JSON.stringify(response));
   const end=Date.now()+120000;
   while(Date.now()<end){
     const {run}=await command('connected_session_read_command',{id:sid,runOnly:true});
     sid=run.sessionId||sid;
     const overviewResponse=await context.request.get(base+'/api/ui/agents/overview');const body=await overviewResponse.json();const data=body.data??body;
     const node=(data.nodes||[]).find(n=>n.sessionId===sid);
     const ui=await page.locator('.nx-act-list').innerText();
     receipt.timeline.push({at:new Date().toISOString(),run:run.state,sessionId:sid,node:node?{state:node.state,activity:node.activity}:null,ui,loading:data.loading,refreshing:data.refreshing});
     if(['completed','failed','cancelled','interrupted'].includes(run.state)){receipt.liveResult=run;break;}
     await wait(350);
   }
   assert.ok(receipt.liveResult,'The real run did not finish in the bounded proof window');
   assert.equal(receipt.liveResult.state,'completed',JSON.stringify(receipt.liveResult));
   const active=receipt.timeline.filter(r=>['running','queued'].includes(r.run));assert.ok(active.length>3,'Insufficient live observations');
   assert.ok(active.every(r=>r.node?.state==='working'||r.loading||r.refreshing),'A real active run disappeared from the overview');
   assert.ok(active.every(r=>!r.ui.includes('Nothing is running')),'Incorrect idle flash');
   receipt.liveReading=await command('connected_session_read_command',{id:sid,limit:30,recent:true});
   await page.screenshot({path:path.join(proof,'real-run-ended.png')});receipt.screenshots.push('real-run-ended.png');
 }
 assert.deepEqual(receipt.errors,[]);
 receipt.ok=true;
}catch(error){receipt.ok=false;receipt.failure=String(error);receipt.body=(await page.locator('body').innerText()).slice(0,2500);await page.screenshot({path:'/tmp/n6-capture-failure.png'});console.error(error);}
finally{fs.writeFileSync(path.join(proof,'browser-receipt.json'),JSON.stringify(receipt,null,2)+'\n');await context.tracing.stop({path:path.join(proof,'browser-trace.zip')});await context.close();await browser.close();}
if(!receipt.ok)process.exitCode=1;
console.log(JSON.stringify({ok:receipt.ok,screenshots:receipt.screenshots,timeline:receipt.timeline.length,failure:receipt.failure}));
