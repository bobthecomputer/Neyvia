// Real read-only service data. Reuse the existing browser sign-in; never mutate it.
import { chromium } from 'playwright';
import { readFile, mkdir, writeFile, copyFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
const [base, phase] = process.argv.slice(2);
assert.ok(base && ['before', 'after'].includes(phase), 'Supply URL and before/after');
const dir = 'docs/proof/recognition-followups';
await mkdir(dir, { recursive: true });
const saved = JSON.parse(await readFile('.agent_control/calm-overview/browser.json', 'utf8'));
const browser = await chromium.launch({ headless: true });
try {
  const context = await browser.newContext({ storageState: { cookies: saved.cookies, origins: [] }, viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
  const check = await context.request.post('http://127.0.0.1:47881/api/backend', { data: { command: 'connected_sessions_list_command', payload: { limit: 1 } } });
  assert.ok(check.ok(), 'Existing saved sign-in is valid');
  const reads = new Set(['connected_session_run_view_command', 'connected_session_tool_output_command', 'connected_sessions_list_command', 'connected_session_read_command', 'connected_session_page_command', 'connected_session_options_command', 'sidebar_state_command', 'settings_get_command', 'connected_network_chats_command', 'get_agents_overview_command', 'agents_overview_command', 'get_usage_command', 'get_host_status_command']);
  const blocked = new Set(), errors = [], captures = [];
  await context.route('**/api/**', route => {
    const request = route.request();
    if (['GET', 'HEAD', 'OPTIONS'].includes(request.method())) return route.continue();
    let body; try { body = request.postDataJSON(); } catch {}
    if (new URL(request.url()).pathname === '/api/backend' && (reads.has(body?.command) || body?.command === 'connected_main_chat_command' && body.payload?.action === 'get')) return route.continue();
    blocked.add(body?.command || new URL(request.url()).pathname);
    return route.abort('blockedbyclient');
  });
  const page = await context.newPage();
  page.setDefaultTimeout(60000);
  page.on('pageerror', error => errors.push(error.message));
  async function capture(name) {
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(400); // Let the sheet's spring settle before pixels are captured.
    const metrics = await page.evaluate(() => {
      const visible = e => e.getClientRects().length && getComputedStyle(e).visibility !== 'hidden';
      const sensitive = /\b100\.\d+\.\d+\.\d+\b|[A-Z]:[\\/]Users[\\/]|\b[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}\b/i;
      for (const e of document.querySelectorAll('span,strong,small,p,button')) if (visible(e) && sensitive.test(e.textContent) && ![...e.children].some(c => sensitive.test(c.textContent))) e.setAttribute('data-proof-private', '');
      return { rows: document.querySelectorAll('[data-home-agent]').length, steps: document.querySelectorAll('[data-home-agent] .nx-home-agent-copy > span').length, unavailable: [...document.querySelectorAll('[data-home-agent]')].filter(e => e.textContent.includes('Latest step unavailable')).length, overflow: document.documentElement.scrollWidth > innerWidth };
    });
    assert.equal(metrics.overflow, false);
    await page.screenshot({ path: `${dir}/${phase}-${name}.png`, mask: [page.locator('[data-proof-private]')], maskColor: '#14251c' });
    captures.push({ name, ...metrics });
  }
  for (const [device, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.goto(`${base}/control?ui=next&preview-control=1&bus=off`, { waitUntil: 'domcontentloaded' });
    await page.locator('[data-home-agent]').first().waitFor();
    // Allow the real aggregate and sidebar's bounded background reads to answer.
    await page.waitForTimeout(18000);
    if (phase === 'after') {
      await page.waitForFunction(() => document.querySelectorAll('[data-home-agent] .nx-home-agent-copy > span').length >= 3);
      await page.locator('[data-home-agent] .nx-home-agent-copy > span').first().waitFor();
      assert.equal(await page.locator('[data-home-agent]').getByText('Latest step unavailable', { exact: true }).count(), 0);
      assert.equal(await page.locator('[data-home-agent] .nx-home-agent-copy > span').filter({ hasText: /^(?:T1\.|neyvia\.cl)$/ }).count(), 0);
    }
    await capture(`${device}-home`);
    if (device === 'desktop') {
      await page.getByText('Your home widgets', { exact: true }).click();
      const widget = page.getByRole('region', { name: 'Running', exact: true });
      await widget.scrollIntoViewIfNeeded();
      await capture('desktop-widget');
      if (phase === 'after') await copyFile(`${dir}/after-desktop-widget.png`, 'docs/proof/row-recognition/after-desktop-widget.png');
    }
    await page.getByRole('button', { name: 'Every agent', exact: true }).filter({ visible: true }).click();
    await page.locator('[data-running-row]').first().waitFor();
    await page.waitForTimeout(3000);
    await capture(`${device}-running`);
    if (device === 'phone') {
      await page.getByRole('button', { name: 'Close Every agent', exact: true }).click();
      await page.getByRole('button', { name: 'All chats', exact: true }).click();
      await page.locator('.nx-side-list [data-session-id]').first().waitFor();
      await capture('phone-sidebar');
    }
  }
  assert.deepEqual(errors, []);
  await writeFile(`${dir}/${phase}.json`, JSON.stringify({ base, at: new Date().toISOString(), mutationsBlocked: true, errors, blocked: [...blocked], captures }, null, 2));
  console.log(JSON.stringify({ phase, captures, errors }));
} finally { await browser.close(); }
