import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdir } from 'node:fs/promises';
import { chromium } from 'playwright';

const base = process.env.OVERVIEW_PROOF_URL || 'http://127.0.0.1:5194';
const proof = 'docs/proof/overview-state-followups';
const baseline = '67c4cc938';
const before = execFileSync('git', ['show', `${baseline}:web/src/neyvia/next/nxOverviewPresentation.js`], { encoding: 'utf8' });
await mkdir(proof, { recursive: true });
const browser = await chromium.launch({ headless: true });
const results = [];
try {
  for (const version of ['before', 'after']) {
    const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
    const page = await context.newPage();
    const errors = [];
    async function shot(name) {
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(700);
      await page.screenshot({ path: `${proof}/${name}.png`, animations: 'disabled' });
    }
    page.on('pageerror', error => errors.push(error.message));
    let overview = { nodes: [], edges: [], sources: [], limits: [], totals: { working: 0, needs: 0 } };
    // Everything is disposable fixture data. No request can reach the live service.
    await context.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path === '/api/ui/attention') return route.fulfill({ json: { ok: true, data: { events: [], cursor: '0', unread: 0 } } });
      if (path === '/api/ui/attention/settings') return route.fulfill({ json: { settings: { kinds: {} } } });
      if (path === '/api/ui/agents/overview') return route.fulfill({ json: { ok: true, data: overview } });
      return route.abort('blockedbyclient');
    });
    if (version === 'before') {
      // Replay the actual merged helper for the comparison, without changing the checkout.
      await context.route('**/src/neyvia/next/nxOverviewPresentation.js*', route => route.fulfill({ contentType: 'text/javascript', body: before }));
    }
    const opened = performance.now();
    await page.goto(`${base}/control?ui=next&preview-control=1&fixtures=1&bus=off`);
    await page.locator('[data-home-agent="s-codex-failed"]').waitFor();
    const firstViewMs = Math.round(performance.now() - opened);
    await page.evaluate(async () => {
      const { callNx } = await import('/src/neyvia/next/nxApi.js');
      const { loadList } = await import('/src/neyvia/next/nxStore.js');
      const { sessions } = await callNx('connected_sessions_list_command', {});
      const now = Date.now();
      for (const [id, status, delta] of [['s-hybrid', 'idle', -1000], ['s-codex-failed', 'failed', -2000], ['s-nf-quick', 'done', -3000]]) {
        Object.assign(sessions.find(row => row.id === id), { status, updated_at: new Date(now + delta).toISOString() });
      }
      await loadList({ fresh: true });
    });
    const failed = page.locator('[data-home-agent="s-codex-failed"] .nx-home-agent-copy > span');
    await failed.filter({ hasText: version === 'before' ? 'Starting…' : 'Stopped with an error' }).waitFor();
    await page.getByText('Other chats', { exact: true }).click();
    const states = { 's-hybrid': 'Idle', 's-nf-quick': 'Done', 's-codex-failed': 'Stopped with an error' };
    for (const [id, state] of Object.entries(states)) {
      assert.equal(await page.locator(`[data-home-agent="${id}"] .nx-home-agent-copy > span`).innerText(), version === 'before' ? 'Starting…' : state);
    }
    async function check(name) {
      const issues = await page.evaluate(() => ({
        overflow: document.documentElement.scrollWidth > innerWidth,
        unnamed: [...document.querySelectorAll('button,input,select,textarea')].filter(e => e.checkVisibility({ checkVisibilityCSS: true }) && !e.closest('[inert]') && !e.getAttribute('aria-label') && !e.textContent?.trim() && !e.getAttribute('title') && !e.labels?.length && !e.getAttribute('placeholder')).map(e => e.outerHTML.slice(0, 160)),
      }));
      assert.deepEqual(issues, { overflow: false, unnamed: [] }, name);
      assert.deepEqual(errors, [], name);
      assert.doesNotMatch(await page.locator('body').innerText(), /Recoverable UI error|Neyvia hit a render failure/);
      results.push({ version, name, firstViewMs, ...issues });
    }
    await page.getByText('Your home widgets', { exact: true }).click();
    const cards = page.locator('.nx-continue-card small');
    assert.deepEqual(await cards.allTextContents(), version === 'before' ? ['Starting…', 'Starting…', 'Starting…'] : ['Idle', 'Stopped with an error', 'Done']);
    await check('desktop home and Continue cards');
    await page.getByText('Your home widgets', { exact: true }).click();
    await page.locator('.nx-home-overview').evaluate(e => { e.scrollTop = 0; });
    await shot(`${version}-desktop`);

    if (version === 'after') {
      const clear = page.getByRole('button', { name: 'Clear', exact: true });
      assert.equal(await clear.getAttribute('title'), 'Move these chats back to No folder');
      await clear.click();
      await page.getByRole('group', { name: 'Done today', exact: true }).waitFor({ state: 'detached' });
      assert.ok(await page.locator('[data-session-id="s-nf-quick"]').count(), 'Clear hid the chat instead of returning it to No folder');
      // A source observation is still useful when there is no assistant sentence.
      overview = { at: new Date().toISOString(), nodes: [{ id: 'chat:s-hybrid', sessionId: 's-hybrid', title: 'Automate project completion checklist', source: 'sessions', app: 'neyvia', state: 'working', lastActivityAt: new Date(Date.now() - 180000).toISOString(), activity: 'Checking the build process.', actions: {} }], edges: [], sources: [{ id: 'sessions', available: true, at: new Date().toISOString() }], limits: [], totals: { working: 1, needs: 0 } };
      await page.locator('.nx-side').getByRole('button', { name: 'Every agent', exact: true }).click();
      const row = page.locator('[data-running-row="chat:s-hybrid"]');
      await row.locator('.nx-rn-what').filter({ hasText: 'Checking the build process.' }).waitFor();
      assert.match(await row.locator('.nx-rn-meta').innerText(), /Last activity/);
      assert.doesNotMatch(await row.locator('.nx-rn-meta').innerText(), /Progress/);
      await check('desktop Every agent');
      await shot('after-desktop-agents');
      await page.getByRole('button', { name: 'Close Every agent', exact: true }).click();
    }
    await page.setViewportSize({ width: 390, height: 844 });
    await page.locator('.nx-phone-nav').waitFor({ state: 'visible' });
    if (version === 'after') {
      await page.locator('.nx-phone-nav').getByRole('button', { name: 'Every agent', exact: true }).click();
      await check('phone Every agent');
      await shot('after-phone-agents');
    }
    // The phone's first view is the agent list. Find the idle chat through search.
    if (version === 'after') await page.getByRole('button', { name: 'Close Every agent', exact: true }).click();
    await page.getByRole('searchbox', { name: 'Search chats', exact: true }).fill('Automate');
    const idle = page.locator('[data-session-id="s-hybrid"] .nx-row-meta');
    await idle.filter({ hasText: version === 'before' ? 'Starting…' : 'Idle' }).waitFor();
    await check('phone chat search');
    await shot(`${version}-phone`);
    await context.close();
  }
  console.log(JSON.stringify({ checks: results.length, errors: 0, proof, results }));
} finally {
  await browser.close();
}
