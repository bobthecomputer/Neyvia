import {chromium} from 'playwright';
import assert from 'node:assert/strict';
import {mkdir,writeFile} from 'node:fs/promises';
const [base,out]=process.argv.slice(2);assert.ok(base&&out,'Supply isolated URL and output directory');await mkdir(out,{recursive:true});
const browser=await chromium.launch({headless:true}), results=[];
try {for(const [device,width,height] of [['desktop',1440,900],['phone',390,844]]){
 const at=new Date().toISOString(), before='You are taking over Tower Game, a platformer mod.';
 const row={id:'mod-chat',title:before,brief:before+' Fix the sword bridge.',suggested_title:'Tower Game mod',status:'done',app:'codex',category:'connected',project_name:'Sample project',cwd:'D:/fixtures/mod',updated_at:at,created_at:at,capabilities:{}};
 const calls=[],errors=[]; const context=await browser.newContext({viewport:{width,height}});
 await context.route('**/api/**',route=>{
  const path=new URL(route.request().url()).pathname;
  if(path==='/api/ui/tools/call'){
   const body=route.request().postDataJSON();if(body.tool!=='neyvia.session.rename')return route.fulfill({json:{ok:true,items:[]}});calls.push(body);assert.equal(body.tool,'neyvia.session.rename');assert.equal(body.arguments.id,row.id);if(calls.length===1)return route.fulfill({status:503,json:{ok:false,error:'Temporary test refusal'}});row.title=body.arguments.title;row.suggested_title=null;
   return route.fulfill({json:{ok:true}});
  }
  if(path!='/api/backend')return route.fulfill({json:{ok:true,data:{events:[],nodes:[],sources:[]}}});
  const {command,payload}=route.request().postDataJSON();let data={};
  if(command==='connected_sessions_list_command')data={sessions:!payload.query||[row.title,row.brief].some(s=>s.toLowerCase().includes(payload.query.toLowerCase()))?[row]:[],total:1,sources:[],cursor:0};
  else if(command==='sidebar_state_command')data={sessions:[{...row,sidebar:{}}]};
  else if(command==='settings_get_command')data={revision:1,settings:{theme:'forest',density:'calm'}};
  else if(command==='connected_main_chat_command')data={exists:false};
  return route.fulfill({json:{ok:true,data}});
 });
 const page=await context.newPage();page.setDefaultTimeout(30000);page.on('pageerror',e=>errors.push(e.message));
 await page.goto(`${base}/control?ui=next&preview-control=1`);
 if(width<760)await page.getByRole('button',{name:'Chats',exact:true}).click();
 const search=page.getByRole('searchbox',{name:'Search chats',exact:true});await search.fill('cursed sword');
 await page.locator('[data-session-id="mod-chat"]').waitFor();
 await page.getByRole('button',{name:'Give these chats short names',exact:true}).click();
 const dialog=page.getByRole('dialog',{name:'Short chat names'});await dialog.getByText('Tower Game mod',{exact:true}).waitFor();
 assert.equal(calls.length,0);await dialog.getByRole('button',{name:'Cancel',exact:true}).click();assert.equal(calls.length,0);
 await page.getByRole('button',{name:'Give these chats short names',exact:true}).click();
 await page.evaluate(()=>document.fonts.ready);await page.waitForTimeout(500);await page.screenshot({path:`${out}/${device}-review.png`});
 await dialog.getByRole('button',{name:'Use these names',exact:true}).click();
 await dialog.getByRole('alert').filter({hasText:'Some names could not be saved'}).waitFor();assert.equal(row.title,before);
 await dialog.getByRole('button',{name:'Use these names',exact:true}).click();await dialog.waitFor({state:'hidden'});
 assert.equal(calls.length,2);assert.equal(calls[0].arguments.title,'Tower Game mod');
 await search.fill('Tower');await page.locator('[data-session-id="mod-chat"] .nx-row-title').filter({hasText:'Tower Game mod'}).waitFor();
 assert.equal(await page.getByRole('button',{name:'Give these chats short names',exact:true}).count(),0);
 await page.waitForTimeout(500);await page.screenshot({path:`${out}/${device}-renamed.png`});
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);assert.deepEqual(errors,[]);
 results.push({device,briefSearch:true,cancelWrites:0,failedWrites:1,confirmedWrites:1,errors});await context.close();
}}finally{await browser.close();}
await writeFile(`${out}/journey.json`,JSON.stringify(results,null,2));console.log(JSON.stringify(results));
