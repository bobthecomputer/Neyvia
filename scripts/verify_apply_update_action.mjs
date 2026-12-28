import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { mkdir, writeFile } from 'node:fs/promises';
const out = 'docs/proof/apply-retry-release';
await mkdir(out, {recursive:true});
const browser = await chromium.launch({headless:true, executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe'});
const results=[];
try {
 for (const [label, port] of [['before',5158],['after',5159]]) {
  for (const [device,width,height] of [['desktop',1440,900],['phone',390,844]]) {
   const context=await browser.newContext({viewport:{width,height}});
   await context.addInitScript(() => {
    window.__uiCalls=[];
    window.__updateJob={stage:'done',result:'restart_needed',action:'apply',
     message:'Restart needed. Neyvia could not start its service launcher. The running app was left running.',
     readyStamp:'20261029-013000',steps:[{stage:'checking',atMs:0,message:'Checked the sample update.'}],totalSeconds:3};
   });
   await context.route('**/nxDevFixtures.js*', async route => {
    const response=await route.fetch();
    const original=await response.text();
    const hook=`async function devFixtureCall(command, payload) {
     if (command === 'neyvia_update_apply_status_command') return {
      job:window.__updateJob, pending:{count:1,groups:{interface:[],service:['src/grant_agent/web_backend.py'],checks:[]}},
      live:{code:'20261029-010000',web:'20261029-010000'},history:[],canRollBack:false};
     if (command === 'neyvia_update_apply_command') {
      window.__uiCalls.push({command,payload});
      window.__updateJob={stage:'waiting',message:'Waiting until Neyvia can restart the service safely.',waitingFor:[],steps:[]};
      return {ok:true,started:true};
     }
     if(command === 'settings_get_command') return {revision:1,settings:{theme:'morning',density:'calm',initiative:'suggest',localOnly:false}};`;
    assert.ok(original.includes('async function devFixtureCall(command, payload) {'));
    await route.fulfill({response,body:original.replace('async function devFixtureCall(command, payload) {',hook)});
   });
   // All product calls use development fixtures; refuse stray API requests.
   await context.route('**/api/**',route=>route.fulfill({status:200,contentType:'application/json',body:'{"ok":true,"data":{}}'}));
   const page=await context.newPage(), errors=[];
   page.on('pageerror',error=>errors.push(error.message));
   await page.goto(`http://127.0.0.1:${port}/control?fixtures=1&preview-control=1`,{waitUntil:'networkidle'});
   await page.getByRole('button',{name:'Settings',exact:true}).first().click();
   await page.getByRole('button',{name:'Updates',exact:true}).click();
   await page.locator('.nx-apply-job').waitFor();
   await page.locator('.nx-apply-job').scrollIntoViewIfNeeded();
   await page.screenshot({path:`${out}/${label}-${device}.png`});
   const facts=await page.locator('.nx-apply-job').evaluate(el=>({
    classes:el.className,color:getComputedStyle(el).borderLeftColor,
    overflow:document.documentElement.scrollWidth>innerWidth,
    rect:{left:el.getBoundingClientRect().left,right:el.getBoundingClientRect().right}
   }));
   assert.equal(facts.overflow,false);
   {
    assert.ok(facts.classes.includes('is-waiting'));
    assert.ok(!facts.classes.includes('is-done'));
    const retry=page.getByRole('button',{name:'Try service restart',exact:true});
    assert.equal(await retry.count(),1);
    assert.equal(await page.getByRole('button',{name:'Apply update',exact:true}).count(),0);
    await retry.focus();
    await page.keyboard.press('Enter');
    await page.waitForFunction(()=>window.__uiCalls.length===1);
    const calls=await page.evaluate(()=>window.__uiCalls);
    assert.deepEqual(calls,[{command:'neyvia_update_apply_command',payload:label==='after'?{retryRestart:true}:{}}]);
    facts.calls=calls;
    await page.getByText('Waiting until Neyvia can restart the service safely.',{exact:true}).waitFor();
   }
   assert.deepEqual(errors,[]);
   results.push({label,device,...facts,errors});
   await context.close();
  }
 }
} finally {await browser.close();}
await writeFile(`${out}/browser-check.json`,JSON.stringify(results,null,2)+'\n');
console.log(JSON.stringify(results));
