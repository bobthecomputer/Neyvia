import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
const base = 'http://127.0.0.1:5194';
const url = `${base}/control?ui=next&preview-control=1&fixtures=1&bus=off`;
const proof = 'docs/proof/calm-overview';
await mkdir(proof,{recursive:true});
const browser = await chromium.launch({headless:true});
try {
const context = await browser.newContext({viewport:{width:1440,height:900}});
const page = await context.newPage();
page.setDefaultTimeout(15000);
const errors=[];
let phoneFirstAgentY;
page.on('pageerror',error=>errors.push(error.message));
let overview = {nodes:[],edges:[],sources:[],limits:[],totals:{working:0,needs:0}};
const at=new Date().toISOString();
await context.route('**/api/**',async route=>{
  const path=new URL(route.request().url()).pathname;
  if(path==='/api/ui/attention') return route.fulfill({json:{ok:true,data:{events:[
    {id:'c1',kind:'run',state:'done',ref:'helper1',at,href:'/control?chat=s-claude-live',title:'Helper',body:'{"score":8}'},
    {id:'c2',kind:'run',state:'done',ref:'helper2',at,href:'/control?chat=s-claude-live',title:'Helper',body:'{"score":9}'}],cursor:'2',unread:2}}});
  if(path==='/api/ui/attention/settings') return route.fulfill({json:{settings:{kinds:{}}}});
  if(path==='/api/ui/agents/overview') return route.fulfill({json:{ok:true,data:overview}});
  if(path==='/api/ui/devices' && ['list','network'].includes(route.request().postDataJSON()?.op)) return route.fulfill({json:{ok:true,data:{tailnet:'ok',reachable:true,devices:[],requests:[],transfers:[],members:[],here:{id:'fixture-pc',name:'This PC',online:true}}}});
  // Fixtures own every effect. Nothing from this context can reach the live service.
  return route.abort('blockedbyclient');
});
async function check(name) {
  const result=await page.evaluate(()=>{
    const shown=e=>e.checkVisibility({checkVisibilityCSS:true}) && !e.closest('[inert]');
    const unnamed=[...document.querySelectorAll('button,input,select,textarea')].filter(e=>shown(e) && !e.getAttribute('aria-label') && !e.textContent?.trim() && !e.getAttribute('title') && !e.labels?.length && !e.getAttribute('placeholder') && !e.querySelector('img[alt]')).map(e=>e.outerHTML.slice(0,160));
    return {overflow:document.documentElement.scrollWidth>innerWidth,unnamed};
  });
  assert.equal(result.overflow,false,`${name}: horizontal overflow`);
  assert.deepEqual(result.unnamed,[],`${name}: unnamed controls`);
  assert.deepEqual(errors,[],`${name}: script errors`);
  assert.doesNotMatch(await page.locator('body').innerText(),/Recoverable UI error|Neyvia hit a render failure/,`${name}: recovered render failure`);
  return {name,...result};
}
await page.goto(url,{waitUntil:'domcontentloaded'});
await page.locator('[data-home-agent="s-waiting"]').waitFor();
await page.locator('.nx-side .nx-row-meta').filter({hasText:'Waiting on: the memory guard'}).waitFor();
assert.equal(await page.getByText(/Context \d+% full|\d+% full$/).count(),0,'a full context compacts on its own; no warning');
assert.match(await page.locator('.nx-side .nx-overview-verdict').innerText(),/4 need you/);
await page.getByRole('button',{name:'Notifications, 4 need you'}).click();
assert.equal(await page.locator('.nx-notifications .is-needs_you').count(),4);
assert.equal(await page.locator('.nx-notifications').innerText().then(text=>text.includes('{"score"')),false);
await page.getByRole('button',{name:'Close notifications',exact:true}).click();
assert.ok(await page.getByRole('textbox',{name:'First message',exact:true}).isVisible(),'desktop home composer is hidden');
await page.locator('.nx-side-answer .nx-pending').first().waitFor();
await page.waitForTimeout(600);
const checks=[await check('desktop home')];
await page.screenshot({path:`${proof}/fixture-desktop.png`});
const originalOrder=await page.evaluate(async()=>{const {getNx}=await import('/src/neyvia/next/nxStore.js');return getNx().order;});
await page.getByRole('searchbox',{name:'Search chats',exact:true}).fill('Lantern');
await page.waitForFunction(async()=>{const {getNx}=await import('/src/neyvia/next/nxStore.js');return getNx().list.query==='Lantern';});
assert.equal(await page.locator('.nx-side-list [data-session-id]').count(),1);
assert.deepEqual(await page.evaluate(async()=>{const {getNx}=await import('/src/neyvia/next/nxStore.js');return getNx().order;}),originalOrder,'search rewrote the saved order');
await page.getByRole('searchbox',{name:'Search chats',exact:true}).fill('');
await page.waitForFunction(async()=>{const {getNx}=await import('/src/neyvia/next/nxStore.js');return getNx().list.query==='';});
assert.deepEqual(await page.evaluate(async()=>{const {getNx}=await import('/src/neyvia/next/nxStore.js');return getNx().order;}),originalOrder,'clearing search cached a different order');
await page.getByRole('combobox',{name:'Order chats'}).selectOption('recent');
assert.equal(await page.getByRole('combobox',{name:'Order chats'}).inputValue(),'recent');
await page.getByRole('combobox',{name:'Order chats'}).selectOption('stable');
const arrivals=await page.evaluate(async()=>{
  const {callNx}=await import('/src/neyvia/next/nxApi.js');const {loadList,getNx}=await import('/src/neyvia/next/nxStore.js');
  const data=await callNx('connected_sessions_list_command',{});
  const row=data.sessions.find(row=>row.id==='s-hybrid'), before={...row};
  Object.assign(row,{id:'review-new-chat',title:'Newest chat',status:'working',created_at:new Date().toISOString(),updated_at:new Date().toISOString(),project_known:true});
  await loadList({query:'',fresh:true});const first=getNx().order[0];
  Object.assign(row,before);delete row.created_at;delete row.project_known;
  await loadList({query:'',fresh:true});return first;
});
assert.equal(arrivals,'review-new-chat','new chat did not go to the top');
await page.waitForTimeout(600);
const positions=await page.locator('.nx-side-list [data-session-id]').evaluateAll(els=>els.map(e=>({id:e.dataset.sessionId,y:e.getBoundingClientRect().y})));
const transition=await page.evaluate(async()=>{
  const {callNx}=await import('/src/neyvia/next/nxApi.js');
  const data=await callNx('connected_sessions_list_command',{});
  const row=data.sessions.find(row=>row.id==='s-claude-live');
  row.updated_at=new Date().toISOString(); row.status='waiting_input';
  const {loadList,getNx}=await import('/src/neyvia/next/nxStore.js'); await loadList({fresh:true});
  return getNx().sessions['s-claude-live'].status;
});
assert.equal(transition,'waiting_input','fixture status transition did not reach the store');
await page.getByRole('button',{name:'Notifications, 5 need you'}).waitFor();
await page.waitForTimeout(600);
const after=await page.locator('.nx-side-list [data-session-id]').evaluateAll(els=>els.map(e=>({id:e.dataset.sessionId,y:e.getBoundingClientRect().y})));
assert.deepEqual(after,positions,'a changed status or activity moved a row');
await page.evaluate(async()=>{
  window.__sidebarNode=document.querySelector('.nx-side-list');
  const {os}=await import('/src/neyvia/next/nxOsStore.js'); os.toggleSidebar();
});
await page.locator('[data-region="sidebar-rail"]').waitFor();
await page.getByRole('button',{name:'Show sidebar'}).click();
assert.equal(await page.evaluate(()=>window.__sidebarNode===document.querySelector('.nx-side-list')),true);
await page.evaluate(async()=>{
  const {applyUiAction}=await import('/src/neyvia/next/nxOsStore.js');
  applyUiAction('session.renamed',{id:'s-waiting',title:'You are keeping this name'});
});
assert.equal(await page.locator('[data-home-agent="s-waiting"] strong').innerText(),'You are keeping this name');
await page.getByRole('button',{name:'Notifications, 5 need you'}).click();
await page.getByRole('button',{name:'Close notifications',exact:true}).click();
await page.evaluate(async()=>{const {applyUiAction}=await import('/src/neyvia/next/nxOsStore.js');applyUiAction('session.renamed',{id:'s-waiting',title:'Lantern Run · Build'});});
await page.evaluate(async()=>{const {os}=await import('/src/neyvia/next/nxOsStore.js');os.patchSession('s-codex-approve',{title:'My renamed approval'});});
await page.getByRole('button',{name:'Notifications, 5 need you'}).click();
assert.ok(await page.locator('.nx-notifications').getByText('My renamed approval',{exact:true}).isVisible());
await page.getByRole('button',{name:'Close notifications',exact:true}).click();
await page.evaluate(async()=>{const {os}=await import('/src/neyvia/next/nxOsStore.js');os.patchSession('s-codex-approve',{archived:true});os.patchSession('s-claude-question',{origin:'neyvia-harness'});});
await page.getByRole('button',{name:'Notifications, 3 need you'}).click();
assert.doesNotMatch(await page.locator('.nx-notifications').innerText(),/My renamed approval|Center and constrain the session column/);
await page.getByRole('button',{name:'Close notifications',exact:true}).click();
await page.evaluate(async()=>{const {os}=await import('/src/neyvia/next/nxOsStore.js');os.patchSession('s-codex-approve',{archived:false});os.patchSession('s-claude-question',{origin:null});});

for(const [width,height,name] of [[390,844,'phone']]) {
  await page.setViewportSize({width,height});
  await page.locator('.nx-phone-nav').waitFor({state:'visible'});
  await page.locator('.nx-phone-nav').getByRole('button',{name:'Chats',exact:true}).click();
  assert.equal(await page.locator('.nx-kbd:visible').count(),0);
  // Opening Chats animates the list. Measure the settled layout, not a
  // transition frame, without relaxing the first-row position requirement.
  const firstRow=page.locator('.nx-side-list .nx-row').first();
  let y=await firstRow.evaluate(e=>e.getBoundingClientRect().y);
  let settledReads=0;
  const settleDeadline=Date.now()+3000;
  while(settledReads<2 && Date.now()<settleDeadline) {
    await page.waitForTimeout(50);
    const nextY=await firstRow.evaluate(e=>e.getBoundingClientRect().y);
    settledReads=Math.abs(nextY-y)<0.1 ? settledReads+1 : 0;
    y=nextY;
  }
  assert.equal(settledReads,2,'first phone agent position did not settle');
  phoneFirstAgentY=Math.round(y);
  assert.ok(y<250,`first phone agent is at ${y}`);
  await page.waitForTimeout(1000);
  checks.push(await check('phone home'));
  await page.screenshot({path:`${proof}/fixture-phone.png`});
  await page.getByRole('button',{name:'Notifications, 5 need you'}).click();
  await page.waitForTimeout(600);
  checks.push(await check('phone bell'));
  await page.screenshot({path:`${proof}/fixture-phone-bell.png`});
  await page.getByRole('button',{name:'Close notifications',exact:true}).click();
  await page.locator('[data-session-id="s-waiting"] .nx-row').click();
  await page.getByRole('textbox',{name:'Message',exact:true}).waitFor({timeout:10000}).catch(()=>{});
  await page.locator('.nx-thread').waitFor({state:'visible'});
  const title=await page.title();
  assert.match(title,/Lantern Run · Build.*Neyvia/);
  await page.evaluate(async()=>{const {syncAttention}=await import('/src/neyvia/next/nxNotifications.js');await syncAttention({summary:false});});
  assert.equal(await page.title(),title,'bell refresh overwrote the open chat title');
  assert.equal(await page.getByText('Context 87% full',{exact:true}).count(),0);
  checks.push(await check('phone chat'));
  await page.screenshot({path:`${proof}/fixture-phone-chat.png`});
}
for (const [device,width,height] of [['desktop',1440,900],['phone',390,844]]) {
  for (const [label,selector] of [['New chat','.nx-composer'],['Apps and search','.nx-launcher'],['Every agent','.nx-am'],['Orchestration','.nx-or'],['Night Shift','.nx-ns'],['Settings','.nx-set']]) {
    await page.setViewportSize({width,height});
    await page.goto(url,{waitUntil:'domcontentloaded'});
    await page.locator(device==='phone'?'[data-home-agent]':'.nx-side-list [data-session-id]').first().waitFor();
    const rows=await page.evaluate(async()=>{const {callNx}=await import('/src/neyvia/next/nxApi.js');return (await callNx('connected_sessions_list_command',{})).sessions;});
    overview={at,nodes:rows.map(row=>({id:`chat:${row.id}`,sessionId:row.id,title:row.title,source:'sessions',app:row.app,state:row.status==='working'?'working':row.status==='waiting_input'?'asking':row.status==='waiting_approval'?'waiting':row.status==='failed'?'failed':'done',startedAt:row.updated_at,lastActivityAt:row.updated_at,activity:'Ran command',actions:{}})),edges:[],sources:[{id:'sessions',available:true,at}],limits:[],totals:{working:2,needs:4}};
    const nav=device==='phone'?page.locator('.nx-phone-nav'):page.locator('.nx-side');
    const name=label==='Orchestration'?'Orchestrate':label;
    if(device==='phone' && label==='New chat') {
      await nav.getByRole('button',{name:'Chats',exact:true}).click();
      await page.locator('.nx-side-top').getByRole('button',{name:label,exact:true}).click();
    } else if(device==='phone' && label!=='Every agent') {
      await nav.getByRole('button',{name:'More destinations',exact:true}).click();
      await page.getByRole('navigation',{name:'Tools and settings',exact:true}).getByRole('button',{name,exact:true}).click();
    } else await nav.getByRole('button',{name,exact:typeof name==='string'}).click();
    try { await page.locator(`${selector}:visible`).first().waitFor(); }
    catch(error) { await page.screenshot({path:'.agent_control/calm-overview/navigation-failure.png'}); throw new Error(`${device} ${label}: ${error.message}`); }
    await page.waitForTimeout(600);
    if(label==='Every agent') {
      await page.locator('[data-running-row="chat:s-waiting"] .nx-rn-what').filter({hasText:'Waiting on:'}).waitFor();
      assert.match(await page.locator('[data-running-row="chat:s-waiting"] .nx-rn-state').innerText(),/Waiting on: the memory guard/);
      assert.doesNotMatch(await page.locator('.nx-am').innerText(),/Ran command/);
      assert.equal(await page.locator('[data-running-row="chat:s-waiting"] .nx-dot-waiting').count(),1);
      if(device==='phone') await page.locator('[data-running-row="chat:s-waiting"]').scrollIntoViewIfNeeded();
      await page.screenshot({path:`${proof}/fixture-${device}-agents.png`});
    }
    checks.push(await check(`${device} ${label}`));
    if(label==='Settings') assert.doesNotMatch(await page.locator('.nx-set').innerText(),/is not in the design fixtures/);
    if(label!=='Every agent') await page.screenshot({path:`.agent_control/calm-overview/nav-${device}-${label.replaceAll(' ','-')}.png`});
  }
  for(const label of ['Main chat','Other PCs and phones']) {
    await page.goto(url,{waitUntil:'domcontentloaded'});
    await page.locator(device==='phone'?'[data-home-agent]':'.nx-side-list [data-session-id]').first().waitFor();
    if(device==='phone') {
      await page.locator('.nx-phone-nav').getByRole('button',{name:'More destinations'}).click();
      await page.waitForTimeout(600);
      checks.push(await check('phone More'));
      await page.screenshot({path:`${proof}/fixture-phone-more.png`});
      await page.getByRole('navigation',{name:'Tools and settings',exact:true}).getByRole('button',{name:label,exact:true}).click();
    } else {
      await page.locator('.nx-side').getByRole('button',{name:label==='Main chat'?label:'This PC · Other PCs and phones',exact:true}).click();
    }
    await page.locator(label==='Main chat'?'.nx-thread:visible':'.nx-ac:visible').first().waitFor();
    await page.waitForTimeout(600);
    checks.push(await check(`${device} ${label}`));
    if(label==='Other PCs and phones') assert.equal(await page.getByText('Saved sign-ins for your account.',{exact:false}).count(),0);
    const text=await page.locator('body').innerText();
    assert.doesNotMatch(text,/\b100\.\d+\.\d+\.\d+\b|\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/i);
    await page.screenshot({path:`${proof}/fixture-${device}-${label==='Main chat'?'main-chat':'devices'}.png`});
  }
}
await writeFile('.agent_control/calm-overview/fixture-results.json',JSON.stringify({checks,errors,phoneFirstAgentY,stableRows:true,keptSidebarNode:true,personalRename:true},null,2));
console.log(JSON.stringify({checks,errors,phoneFirstAgentY,stableRows:true,keptSidebarNode:true,personalRename:true},null,2));
} catch(error) {
  for(const context of browser.contexts()) for(const page of context.pages()) {
    console.error('Visible failure state:',(await page.locator('body').innerText()).slice(0,900));
    await page.screenshot({path:'.agent_control/calm-overview/review-failure.png'});
  }
  throw error;
} finally { await browser.close(); }
