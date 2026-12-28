import {chromium} from 'playwright';
import {readFile, writeFile, mkdir} from 'node:fs/promises';
import assert from 'node:assert/strict';
const [base, root, out] = process.argv.slice(2);
if (!base || !root || !out) throw Error('Explicit fixture URL, state root and output directory required');
const resume = process.argv.includes('--resume-resolved');
const url = new URL(base);
if (url.hostname !== '127.0.0.1' || url.port === '47881') throw Error('Use an isolated local fixture service');
const note = await readFile(`${root}/.agent_control/neyvia_admin_password.txt`, 'utf8');
const fixture = JSON.parse(await readFile(`${root}/fixture.json`, 'utf8'));
assert.equal(fixture.complete, true);
await mkdir(out, {recursive:true});
const browser = await chromium.launch({headless:true});
try {
  const context = await browser.newContext();
  const login = await context.request.post(`${base}/api/auth/login`, {data:{username:note.match(/^Username: (.+)$/m)[1].trim(),password:note.match(/^Password: (.+)$/m)[1].trim()}});
  assert.equal(login.status(),200);
  const page = await context.newPage(), errors=[], results=[];
  page.on('pageerror',e=>errors.push(e.message));
  page.setDefaultTimeout(60000);
  const card = page.getByRole('region',{name:'Story so far',exact:true});
  async function open(device) {
    await page.setViewportSize(device === 'desktop' ? {width:1440,height:900} : {width:390,height:844});
    await page.goto(`${base}/control?ui=next`,{waitUntil:'domcontentloaded'});
    const skip = page.getByRole('button',{name:'Skip setup',exact:true});
    await skip.waitFor({timeout:8000}).then(()=>skip.click()).catch(()=>{});
    const all = page.getByRole('button',{name:/^(All chats|Chats)$/,exact:true});
    if(await all.isVisible()) await all.click();
    const search=page.getByRole('searchbox',{name:'Search chats'});
    if(device==='phone' && await search.isVisible()) await search.fill('Phone bridge');
    await page.getByRole('button',{name:/Phone bridge/}).first().waitFor({timeout:120000});
    await page.screenshot({path:`${out}/${device}-navigation.png`});
    await writeFile(`${out}/${device}-navigation.txt`,await page.locator('body').innerText(),'utf8');
    await page.getByRole('button',{name:/Phone bridge/}).first().click();
    await card.waitFor({timeout:60000});
    const toggle=card.getByRole('button',{name:/Story so far/});
    if(await toggle.getAttribute('aria-expanded') !== 'true') await toggle.click();
    await card.getByRole('heading',{name:'You asked',exact:true}).waitFor();
    await card.getByRole('button',{name:/Story so far/}).scrollIntoViewIfNeeded();
  }
  async function shot(device,state) {
    await card.evaluate(el => {
      let parent=el.parentElement;
      while(parent && !(parent.scrollHeight > parent.clientHeight && /auto|scroll/.test(getComputedStyle(parent).overflowY))) parent=parent.parentElement;
      if(parent) parent.scrollTop += el.getBoundingClientRect().top - parent.getBoundingClientRect().top - 12;
    });
    await card.getByRole('button',{name:/Story so far/}).scrollIntoViewIfNeeded();
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
    await page.screenshot({path:`${out}/${device}-${state}.png`});
    // Whole expanded account, including below the viewport on a phone.
    await card.screenshot({path:`${out}/${device}-${state}-account.png`});
    results.push({device,state,overflow:false});
  }
  if (!resume) {
  for(const device of ['desktop','phone']) {
    await open(device);
    for(const text of ['Build a shared bridge for the desktop and phone.', 'Keep the connection local.', 'Build the shared bridge.', 'Check the phone connection.', 'Package the result.', 'Which phone should I connect'])
      assert.ok((await card.innerText()).includes(text),text);
    await card.getByRole('heading',{name:'Needs you',exact:true}).waitFor();
    assert.ok((await card.innerText()).includes('Tests: passed'));
    await shot(device,'pending');
  }
  const start=fixture.lastSeq;
  const updates=[
    {kind:'user',data:{text:'Use the test phone on the local connection.'}},
    {kind:'tool',data:{status:'ok',plan:{source:'codex',op:'replace',items:[
      {id:'1',text:'Build the shared bridge.',status:'completed'},
      {id:'2',text:'Check the phone connection.',status:'completed'},
      {id:'3',text:'Package the result.',status:'completed'}]}}},
    {kind:'assistant',data:{text:'## Summary\n\nThe test phone connected locally. The package is ready to inspect.',phase:'final_answer'}},
  ].map((row,index)=>({...row,id:`account-${start+index+1}`,seq:start+index+1,at:new Date().toISOString()}));
  await writeFile(`${root}/updates.json`,JSON.stringify(updates),'utf8');
  } else { await open('phone'); }
  // No reload or manual refresh: the production active poll must replace the account.
  await card.locator('.nx-story-account').getByText('The test phone connected locally. The package is ready to inspect.',{exact:true}).waitFor({timeout:45000});
  assert.equal(await card.getByRole('heading',{name:'Needs you',exact:true}).count(),0);
  assert.equal(await card.getByRole('heading',{name:/Plan still open/}).count(),0);
  await shot('phone','resolved');
  await open('desktop');
  assert.equal(await card.getByRole('heading',{name:'Needs you',exact:true}).count(),0);
  await shot('desktop','resolved');
  await page.route('**/api/backend',async route=>{
    if(route.request().postDataJSON()?.command==='connected_session_run_view_command') await new Promise(resolve=>setTimeout(resolve,800));
    await route.continue();
  });
  await card.getByText('Updating',{exact:true}).waitFor({timeout:15000});
  assert.equal(await card.locator('.nx-story-card-latest').innerText(),'The test phone connected locally. The package is ready to inspect.');
  await card.getByText('Updating',{exact:true}).waitFor({state:'hidden',timeout:15000});
  await page.unroute('**/api/backend');
  await card.getByRole('button',{name:'Show beside'}).click();
  const story=page.getByRole('region',{name:'Story',exact:true});
  await story.getByText(/The test phone connected locally/).first().waitFor();
  await page.screenshot({path:`${out}/full-story.png`});
  await page.route('**/api/backend',route=>{
    const data=route.request().postDataJSON();
    return data?.command==='connected_session_run_view_command' ? route.abort('failed') : route.continue();
  });
  await card.getByText('Could not update. Showing the last account.',{exact:true}).waitFor({timeout:30000});
  assert.equal(await card.getByText('Could not update. Showing the last account.',{exact:true}).count(),1);
  assert.ok(await card.locator('.nx-story-card-latest').innerText());
  await shot('desktop','read-failed');
  assert.deepEqual(errors,[]);
  const receipt={items:fixture.lastSeq,resumed:resume,liveUpdate:!resume,answeredCleared:true,errors,results};
  await writeFile(`${out}/journey.json`,JSON.stringify(receipt,null,2),'utf8');
  console.log(JSON.stringify(receipt));
} finally { await browser.close(); }
