import {chromium} from 'playwright';
import {readFile,writeFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
const base=process.argv[2],root=process.argv[3]; if(!base||!root||new URL(base).hostname!=='127.0.0.1'||new URL(base).port==='47881')throw Error('Isolated URL and root required');
const note=await readFile(root+'/.agent_control/neyvia_admin_password.txt','utf8');
const browser=await chromium.launch({headless:true});
try{
const context=await browser.newContext({viewport:{width:1440,height:900}});
const login=await context.request.post(base+'/api/auth/login',{data:{username:note.match(/^Username: (.+)$/m)[1].trim(),password:note.match(/^Password: (.+)$/m)[1].trim()}});
assert.equal(login.status(),200);
const page=await context.newPage(); const errors=[]; page.on('pageerror',e=>errors.push(e.message));
await page.goto(base+'/control?ui=next');await page.waitForTimeout(2500);const skip=page.getByRole('button',{name:'Skip setup',exact:true});await skip.waitFor({timeout:30000}).then(()=>skip.click()).catch(()=>{});await page.waitForTimeout(2000);await writeFile('.agent_control/summary-usefulness/surfaces-start.txt',await page.locator('body').innerText());
await page.getByRole('button',{name:'Every agent',exact:true}).click();await page.waitForTimeout(5000);
await writeFile('.agent_control/summary-usefulness/overview-ui.txt',await page.locator('body').innerText());
await page.waitForTimeout(20000);const graph=await (await context.request.get(base+'/api/ui/agents/overview')).json();assert.equal(graph.data.nodes.find(row=>row.title.startsWith('Release QA'))?.outcomeLabel,'Stopped, not finished');await writeFile('.agent_control/summary-usefulness/overview-ui.txt',await page.locator('body').innerText());const ended=page.locator('summary').filter({hasText:'ended in the last hour'});await ended.click();
await page.getByText('Stopped, not finished',{exact:true}).filter({visible:true}).first().waitFor();
await page.screenshot({path:'.agent_control/summary-usefulness/desktop-candidate-overview.png'});
for(const [device,width,height]of[['desktop',1440,900],['phone',390,844]]){
await page.setViewportSize({width,height});await page.waitForTimeout(700);
if(device==='phone'){const tab=page.getByRole('navigation',{name:'Show live agents'}).getByRole('button',{name:/^Ended \d/});if(await tab.isVisible())await tab.click();await page.screenshot({path:'.agent_control/summary-usefulness/phone-candidate-overview.png'});}
const bell=page.getByRole('button',{name:/^Notifications,/}).filter({visible:true}).first();await bell.click();
const earlier=page.locator('summary').filter({hasText:'Earlier'});if(await earlier.count())await earlier.click();
const dialog=page.getByRole('dialog',{name:'Notifications'});await dialog.getByText(/Stopped, not finished/).waitFor();
assert.ok((await dialog.innerText()).includes('Still compiling'));
await page.screenshot({path:`.agent_control/summary-usefulness/${device}-candidate-bell.png`});
await page.getByRole('button',{name:'Close notifications',exact:true}).click();
assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
}
assert.deepEqual(errors,[]);console.log('Overview and bell checked at both widths; no page errors or horizontal overflow.');
}finally{await browser.close();}
