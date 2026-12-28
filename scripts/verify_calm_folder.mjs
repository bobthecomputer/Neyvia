// Real-data folder check. Reuses the existing private browser context; blocks writes.
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { writeFile } from 'node:fs/promises';
const browser = await chromium.launch({headless:true});
try {
  const context = await browser.newContext({storageState:'.agent_control/calm-overview/browser.json',viewport:{width:1440,height:900}});
  const reads = new Set(['connected_sessions_list_command','connected_session_read_command','connected_session_page_command','sidebar_state_command','settings_get_command','connected_network_chats_command']);
  await context.route('**/api/**',route=>{
    const request=route.request();
    if(request.method()==='GET') return route.continue();
    let body;try {body=request.postDataJSON();} catch {}
    if(new URL(request.url()).pathname==='/api/backend' && (reads.has(body?.command) || body?.command==='connected_main_chat_command' && body?.payload?.action==='get')) return route.continue();
    return route.abort('blockedbyclient');
  });
  const page=await context.newPage();page.setDefaultTimeout(20000);
  const results=[];
  for(const [device,width,height] of [['desktop',1440,900],['phone',390,844]]) {
    await page.setViewportSize({width,height});
    await page.goto('http://127.0.0.1:5194/control?ui=next');
    const folder=page.getByRole('group',{name:'trailer-study',exact:true});
    await folder.waitFor();
    const toggle=folder.locator('.nx-side-section-head');
    if(await toggle.getAttribute('aria-expanded')!=='true') await toggle.click();
    await folder.locator('[data-session-id]').first().waitFor();
    const count=await folder.locator('[data-session-id]').count();
    assert.ok(count>0);assert.equal(await folder.locator('.nx-branch-empty').count(),0);
    await folder.scrollIntoViewIfNeeded();await page.waitForTimeout(600);
    assert.doesNotMatch(await page.locator('body').innerText(),/\b100\.\d+\.\d+\.\d+\b|\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/i);
    await page.screenshot({path:`docs/proof/calm-overview/trailer-study-${device}.png`});
    results.push({device,listedChats:count,emptyMessage:false});
  }
  await writeFile('.agent_control/calm-overview/folder-results.json',JSON.stringify(results,null,2));
  console.log(JSON.stringify(results));
} finally {await browser.close();}
