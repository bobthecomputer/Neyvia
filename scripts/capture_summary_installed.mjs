// Installed app only. One saved authentication state, strict read-only browser routing.
import { chromium } from 'playwright';
import { mkdir, readFile, writeFile, copyFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
const base = process.argv[2];
if (!base || base.startsWith('--')) throw new Error('Usage: node scripts/capture_summary_installed.mjs <URL> [--catch-up]');
if (!['http:', 'https:'].includes(new URL(base).protocol)) throw new Error('Supply an HTTP or HTTPS URL.');
const dir = '.agent_control/summary-installed';
await mkdir(dir, { recursive: true });
const auth = `${dir}/browser.json`;
const reuse = process.env.SUMMARY_STORAGE_STATE;
if (!existsSync(auth) && reuse) await copyFile(reuse, auth);
const browser = await chromium.launch({ headless: true });
const results = [];
try {
  const context = await browser.newContext({ ...(existsSync(auth) ? { storageState: auth } : {}), serviceWorkers: 'block', viewport: { width: 1440, height: 900 } });
  const check = await context.request.post(`${base}/api/backend`, { data: { command: 'connected_sessions_list_command', payload: { limit: 100 } } });
  if (check.status() === 401 || !existsSync(auth)) {
    const login = await context.request.post(`${base}/api/auth/local-session`);
    if (!login.ok()) throw new Error(`Sign-in failed: ${login.status()}`);
  } else if (!check.ok()) throw new Error(`Session check failed: ${check.status()}`);
  await context.storageState({ path: auth });
  const allowed = new Set(['connected_sessions_list_command', 'connected_session_read_command', 'connected_session_page_command',
    'connected_session_options_command', 'connected_session_run_view_command', 'connected_session_story_command', 'connected_events_poll_command',
    'sidebar_state_command', 'settings_get_command', 'settings_background_get_command', 'connected_provider_options_command', 'onboarding_state_command',
    'get_agents_overview_command', 'agents_overview_command', 'connected_network_chats_command', 'get_usage_command', 'get_host_status_command']);
  const blocked = new Set();
  await context.route('**/api/**', async route => {
    const req = route.request(), path = new URL(req.url()).pathname;
    if (['GET', 'HEAD', 'OPTIONS'].includes(req.method())) return route.continue();
    let body = {}; try { body = req.postDataJSON() || {}; } catch {}
    if (path === '/api/backend' && (allowed.has(body.command) || body.command === 'connected_main_chat_command' && body.payload?.action === 'get')) return route.continue();
    blocked.add(body.command || path);
    return route.abort('blockedbyclient');
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  for (const [device, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.goto(`${base}/control?ui=next`, { waitUntil: 'domcontentloaded' });
    await page.getByRole('navigation', { name: 'Chat list', exact: true }).waitFor({ timeout: 30000 }).catch(async error => {
      await page.screenshot({ path: `${dir}/blocked.png` });
      console.log(JSON.stringify({ url: page.url(), text: (await page.locator('body').innerText()).slice(0, 4500), blocked: [...blocked], errors }));
      throw error;
    });
    await page.waitForTimeout(18000);
    if (!process.argv.includes('--catch-up')) await page.screenshot({ path: `${dir}/${device}-overview.png` });
    const text = await page.locator('body').innerText();
    await writeFile(`${dir}/${device}-overview.txt`, text);
    results.push({ device, width, height, at: new Date().toISOString(), horizontalOverflow: await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), buttons: await page.getByRole('button').allTextContents() });
    await page.getByRole('navigation', { name: 'Chat list', exact: true }).getByRole('button', { name: /^Neyvia-Dogfood · chat-story / }).first().click();
    if (process.argv.includes('--catch-up')) {
      await page.getByRole('button', { name: 'Catch me up', exact: true }).click();
      const history = page.locator('.nx-rp');
      await history.waitFor({ timeout: 60000 });
      await history.getByText('Reading the last hour…', { exact: true }).waitFor({ state: 'hidden', timeout: 90000 });
      await history.getByText('Reading recorded pictures…', { exact: true }).waitFor({ state: 'hidden', timeout: 60000 });
      await history.getByRole('navigation', { name: 'History chapters' }).getByRole('button', { name: /The first captures show/ }).last().click({ timeout: 60000 });
      await history.locator('.nx-rp-feed').evaluate(element => { element.scrollTop = element.scrollHeight; });
      await page.screenshot({ path: `${dir}/${device}-catch-up.png` });
      await writeFile(`${dir}/${device}-catch-up.txt`, await page.locator('body').innerText());
      results.push({ device, catchUp: true, at: new Date().toISOString() });
      continue;
    }
    const card = page.getByRole('region', { name: 'Story so far', exact: true });
    await card.waitFor({ timeout: 90000 });
    await card.scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${dir}/${device}-card.png` });
    await writeFile(`${dir}/${device}-card.txt`, await page.locator('body').innerText());
    await card.getByRole('button', { name: 'Show beside', exact: true }).click();
    const story = page.getByRole('region', { name: 'Story', exact: true });
    await story.waitFor({ timeout: 60000 });
    await story.locator('.nx-story-moment').last().waitFor({ timeout: 60000 });
    const safeMoment = story.locator('.nx-story-moment').filter({ hasText: 'The saved sign-in is valid' }).last();
    await safeMoment.scrollIntoViewIfNeeded();
    await safeMoment.evaluate(element => { const scroller = element.closest('.nx-story-timeline'); scroller.scrollTop = element.offsetTop - scroller.offsetTop; });
    await story.locator('img').evaluateAll(async images => { await Promise.all(images.map(image => image.decode().catch(() => {}))); });
    await page.screenshot({ path: `${dir}/${device}-pane.png` });
    await writeFile(`${dir}/${device}-pane.txt`, await page.locator('body').innerText());
    await story.getByRole('button', { name: 'Play', exact: true }).click();
    await story.getByRole('button', { name: 'Pause Story', exact: true }).click();
    await story.locator('.nx-story-frame .nx-story-moment').waitFor({ timeout: 60000 });
    const firstId = await story.locator('.nx-story-frame .nx-story-moment').getAttribute('data-story-id');
    await story.getByRole('button', { name: 'Next moment', exact: true }).click();
    await page.waitForFunction(first => { const row = document.querySelector('.nx-story-frame .nx-story-moment'); return row && row.dataset.storyId !== first; }, firstId, { timeout: 60000 });
    await page.screenshot({ path: `${dir}/${device}-play.png` });
    await writeFile(`${dir}/${device}-play.txt`, await page.locator('body').innerText());
    results.push({ device, story: true, at: new Date().toISOString(), horizontalOverflow: await page.evaluate(() => document.documentElement.scrollWidth > innerWidth) });
  }
  await writeFile(`${dir}/${process.argv.includes('--catch-up') ? 'catch-up' : 'capture'}.json`, JSON.stringify({ results, blocked: [...blocked], errors }, null, 2));
  console.log(JSON.stringify({ results, blocked: [...blocked], errors }));
} finally { await browser.close(); }
