// Headless read-only journey against the local PC service. Auth is reused locally.
import { chromium } from 'playwright';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import assert from 'node:assert/strict';
const phase = process.argv[2] || 'before';
const origin = 'http://127.0.0.1:5194/control?ui=next';
const privateDir = '.agent_control/calm-overview';
const proof = 'docs/proof/calm-overview';
await mkdir(privateDir, { recursive: true });
await mkdir(proof, { recursive: true });
const auth = `${privateDir}/browser.json`;
const browser = await chromium.launch({ headless: true });
try {
const context = await browser.newContext({ ...(existsSync(auth) ? { storageState: auth } : {}), viewport: { width: 1440, height: 900 } });
if (!existsSync(auth)) {
  const response = await context.request.post('http://127.0.0.1:47881/api/auth/local-session');
  if (!response.ok()) throw new Error(`Local sign-in failed: ${response.status()}`);
  await context.storageState({ path: auth });
}
const allowed = new Set(['connected_sessions_list_command', 'connected_session_read_command', 'connected_session_page_command', 'connected_session_options_command', 'sidebar_state_command', 'settings_get_command', 'get_agents_overview_command', 'agents_overview_command', 'connected_network_chats_command', 'get_usage_command', 'get_host_status_command']);
const blocked = new Set();
await context.route('**/api/**', async route => {
  const req = route.request();
  if (req.method() === 'GET') return route.continue();
  let command = ''; try { command = req.postDataJSON()?.command || ''; } catch {}
  if (new URL(req.url()).pathname === '/api/backend' && (allowed.has(command) || command === 'connected_main_chat_command' && req.postDataJSON()?.payload?.action === 'get')) {
    if (phase === 'after-delayed' && command === 'connected_sessions_list_command') await new Promise(resolve=>setTimeout(resolve,4000));
    return route.continue();
  }
  blocked.add(command || new URL(req.url()).pathname);
  return route.abort('blockedbyclient');
});
const page = await context.newPage();
const errors = [];
page.on('pageerror', e => errors.push(e.message));
page.on('response', async response => {
  if (!response.url().endsWith('/api/backend')) return;
  try {
    const command = response.request().postDataJSON()?.command;
    if (['connected_sessions_list_command', 'sidebar_state_command'].includes(command)) {
      await writeFile(`${privateDir}/${command}.json`, JSON.stringify(await response.json()));
    }
  } catch {}
});
const results = [];
await page.addInitScript(() => {
    window.__calmFrames = [];
    let last = '';
    const observe = () => {
      const root = document.querySelector('.nx-root');
      const side = document.querySelector('[data-region="sidebar"], [data-region="sidebar-rail"]');
      const rows = [...document.querySelectorAll('.nx-side-list .nx-leaf')].map(e => e.dataset.sessionId);
      const active = [...document.querySelectorAll('.nx-side-section[aria-label="Agents"] [data-session-id]')].map(e=>({id:e.dataset.sessionId,y:Math.round(e.getBoundingClientRect().y)}));
      const value = JSON.stringify({ font: root?.getAttribute('data-nx-font'), theme: root?.getAttribute('data-nx-theme'), region: side?.dataset.region, ids: rows, active, verdict:document.querySelector('.nx-side .nx-overview-verdict')?.textContent, falseEmpty:Boolean(root && /No chats yet/.test(root.textContent)) });
      if (value !== last) { window.__calmFrames.push({ at: Math.round(performance.now()), value: JSON.parse(value) }); last = value; }
      if (performance.now() < 22000) requestAnimationFrame(observe);
    }; requestAnimationFrame(observe);
});
for (const [device, width, height] of [['desktop',1440,900],['phone',390,844]]) {
  await page.setViewportSize({ width, height });
  await page.goto(origin, { waitUntil: 'domcontentloaded' });
  await page.waitForTimeout(21000);
  // No account/settings surface is opened; reject captures with sensitive strings.
  const text = await page.locator('body').innerText();
  if (/\b100\.\d{1,3}\.\d{1,3}\.\d{1,3}\b|\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/i.test(text)) throw new Error('Sensitive text on proof surface');
  await page.screenshot({ path: `${proof}/${phase}-${device}.png` });
  const frames=await page.evaluate(() => window.__calmFrames);
  const visible=frames.filter(frame=>frame.value.font);
  const firstRows=frames.find(frame=>frame.value.ids.length)?.at;
  if(phase.startsWith('after')) {
    assert.ok(firstRows<10000,`${device}: overview took ${firstRows}ms`);
    assert.equal(new Set(visible.map(frame=>frame.value.font)).size,1,`${device}: font changed after first render`);
    assert.ok(visible.every(frame=>frame.value.region==='sidebar'),`${device}: sidebar collapsed on its own`);
    assert.ok(visible.every(frame=>!frame.value.falseEmpty),`${device}: false empty state`);
    const positions=new Map();
    for(const frame of visible) for(const row of frame.value.active || []) {
      if(positions.has(row.id)) assert.equal(row.y,positions.get(row.id),`${device}: an agent moved during an update`);
      positions.set(row.id,row.y);
    }
    if(phase==='after-delayed') {
      assert.ok(firstRows<4000,`${device}: cache waited for the service`);
      assert.ok(visible.some(frame=>frame.value.verdict?.includes('As of')),`${device}: cached verdict was not marked`);
    }
  }
  results.push({ device, frames, firstRows, text });
}
await context.storageState({ path: auth });
await writeFile(`${privateDir}/${phase}-results.json`, JSON.stringify({ results, blocked: [...blocked], errors }, null, 2));
assert.deepEqual(errors,[],'browser script errors');
console.log(JSON.stringify({ phase, results: results.map(r=>({device:r.device,firstRows:r.firstRows,firstFrame:r.frames.find(frame=>frame.value.font)?.at,fontChanges:new Set(r.frames.filter(frame=>frame.value.font).map(frame=>frame.value.font)).size,sidebarChanges:new Set(r.frames.filter(frame=>frame.value.region).map(frame=>frame.value.region)).size})), blocked: [...blocked], errors }, null, 2));
} finally { await browser.close(); }
