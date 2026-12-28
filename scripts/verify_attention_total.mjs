import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
const [base, out] = process.argv.slice(2);
assert.ok(base && out, 'Supply isolated URL and output directory');
await mkdir(out,{recursive:true});
const at=new Date().toISOString(), ask='I need you to approve the push.';
const rows=[{id:'fallback',title:'Bridge release',activity:'Read the build output.',lastMessage:ask},{id:'loaded',title:'Phone verification',lastMessage:'The checks passed.'}].map(row=>({...row,status:'done',app:'codex',category:'connected',project_name:'Sample project',cwd:'D:/fixtures/bridge',updated_at:at,created_at:at,capabilities:{}}));
const browser=await chromium.launch({headless:true});const results=[];
try {for(const [device,width,height] of [['desktop',1440,900],['phone',390,844]]) {
 const context=await browser.newContext({viewport:{width,height}}); const errors=[];
 await context.route('**/api/**',route=>{
  if(new URL(route.request().url()).pathname!='/api/backend')return route.fulfill({json:{ok:true,data:{events:[],nodes:[],sources:[]}}});
  const {command,payload}=route.request().postDataJSON();let data={};
  if(command==='connected_sessions_list_command')data={sessions:rows,total:2,sources:[],cursor:0};
  else if(command==='sidebar_state_command')data={sessions:rows.filter(r=>payload.ids.includes(r.id)).map(r=>({...r,sidebar:{}}))};
  else if(command==='connected_session_read_command')data={session:rows.find(r=>r.id===payload.id),items:[{id:'report',kind:'assistant',at,data:{text:ask}}],has_earlier:false,run:null};
  else if(command==='settings_get_command')data={revision:1,settings:{theme:'forest',density:'calm'}};
  else if(command==='connected_main_chat_command')data={exists:false};
  return route.fulfill({json:{ok:true,data}});
 });
 const page=await context.newPage();page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(30000);
 await page.goto(`${base}/control?ui=next&preview-control=1&bus=off`);
 await page.locator('.nx-overview-verdict strong').filter({hasText:'1 needs you'}).first().waitFor();
 if(width<760)await page.getByRole('button',{name:/^(?:All chats|Chats|Back to Chats)$/}).click();
 await page.locator('[data-session-id="fallback"] .nx-dot-gold').waitFor();
 await page.locator('[data-session-id="loaded"] .nx-row').click();
 await page.locator('.nx-thread').waitFor();
 if(width<760)await page.getByRole('button',{name:/^(?:All chats|Chats|Back to Chats)$/}).click();
 await page.locator('[data-session-id="loaded"] .nx-dot-gold').waitFor();
 // The sidebar and bell subscribe to the same loaded thread evidence.
 await page.getByRole('button',{name:/Notifications, 2/}).first().waitFor();
 if(width>=760)await page.locator('.nx-overview-verdict strong').filter({hasText:'2 need you'}).first().waitFor();
 assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 await page.evaluate(()=>document.fonts.ready); await page.waitForTimeout(700);
 await page.screenshot({path:`${out}/${device}.png`});assert.deepEqual(errors,[]);results.push({device,needs:2,errors});await context.close();
}}finally{await browser.close();}
await writeFile(`${out}/journey.json`,JSON.stringify(results,null,2));console.log(JSON.stringify(results));
