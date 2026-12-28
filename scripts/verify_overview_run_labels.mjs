// Disposable browser cases for the unread-running-row fallback. No live API request is allowed.
import assert from 'node:assert/strict';
import { chromium } from 'playwright';

const browser = await chromium.launch({ headless: true });
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  let agentStartedAt;
  await context.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/ui/attention') return route.fulfill({ json: { ok: true, data: { events: [], cursor: '0', unread: 0 } } });
    if (path === '/api/ui/attention/settings') return route.fulfill({ json: { settings: { kinds: {} } } });
    if (path === '/api/ui/agents/overview') {
      agentStartedAt ||= new Date().toISOString();
      return route.fulfill({ json: { ok: true, data: {
      at: new Date().toISOString(), nodes: [{ id: 'chat:s-hybrid', sessionId: 's-hybrid', title: 'Automate project completion checklist', source: 'sessions', app: 'neyvia', state: 'working', startedAt: agentStartedAt, actions: {} }],
      sources: [{ id: 'sessions', available: true }], edges: [], limits: [], totals: { working: 1, needs: 0 },
    } } });
    }
    return route.abort('blockedbyclient');
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`${process.env.OVERVIEW_PROOF_URL || 'http://127.0.0.1:5194'}/control?ui=next&preview-control=1&fixtures=1&bus=off`);
  await page.locator('[data-home-agent="s-codex-failed"]').waitFor();
  const old = new Date(Date.now() - 42 * 60000).toISOString();
  const home = page.locator('[data-home-agent="s-hybrid"]');
  async function setRow({ status = 'working', updated_at = old, progress = null, turnCount = null, waiting_on = null, run = null } = {}) {
    await page.evaluate(async values => {
      const { callNx } = await import('/src/neyvia/next/nxApi.js');
      const { getNx, loadList } = await import('/src/neyvia/next/nxStore.js');
      const { getObserved } = await import('/src/neyvia/next/nxSidebarObserve.js');
      const { sessions } = await callNx('connected_sessions_list_command', {});
      Object.assign(sessions.find(row => row.id === 's-hybrid'), { status: values.status, updated_at: values.updated_at, waiting_on: values.waiting_on });
      getObserved().byId['s-hybrid'] = { sidebar: { progress: values.progress, turnCount: values.turnCount } };
      getNx().runs['s-hybrid'] = values.run;
      await loadList({ fresh: true });
    }, { status, updated_at, progress, turnCount, waiting_on, run });
    // loadList resolves before React commits the updated store snapshot.
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
  }
  await setRow();
  await home.locator('.nx-home-agent-state > span').filter({ hasText: 'Working' }).waitFor();
  assert.match(await home.locator('small').innerText(), /^Updated 42m ago$/);
  assert.equal(await home.locator('.nx-home-agent-copy > span').count(), 0);
  assert.equal(await page.evaluate(async () => { const { getNx } = await import('/src/neyvia/next/nxStore.js'); return Boolean(getNx().threads['s-hybrid']); }), false);

  await setRow({ updated_at: new Date().toISOString(), run: { startedAt: old } });
  assert.equal(await home.locator('.nx-home-agent-state > span').innerText(), 'Working');
  assert.match(await home.locator('small').innerText(), /^Working for 42m$/);
  for (const [status, state] of [['idle', 'Idle'], ['interrupted', 'Stopped'], ['stopped', 'Stopped'], ['failed', 'Stopped with an error'], ['done', 'Done'], ['waiting', 'Waiting']]) {
    for (const progress of [null, { text: 'The tests passed.', at: old }]) {
      await setRow({ status, progress });
      assert.equal(await home.locator('.nx-home-agent-state > span').innerText(), state);
      assert.equal(await home.locator('.nx-home-agent-copy > span').count(), progress ? 1 : 0);
    }
  }
  await setRow({ waiting_on: 'the build', progress: { text: 'The tests passed.', at: old } });
  assert.equal(await home.locator('.nx-home-agent-state > span').innerText(), 'Waiting on: the build');
  assert.equal(await home.locator('.nx-home-agent-copy > span').innerText(), 'The tests passed.');
  await setRow({ updated_at: null });
  assert.equal(await home.locator('.nx-home-agent-state > span').innerText(), 'Working');
  assert.equal(await home.locator('small').count(), 0);

  await page.getByText('Your home widgets', { exact: true }).click();
  await setRow({ updated_at: new Date().toISOString(), turnCount: 1 });
  const card = page.locator('.nx-continue-card').filter({ hasText: 'Automate project completion checklist' });
  await home.locator('.nx-home-agent-state > span').filter({ hasText: 'Starting…' }).waitFor();
  await card.locator('small').filter({ hasText: 'Starting…' }).waitFor();
  await home.locator('.nx-home-agent-state > span').filter({ hasText: /^Working$/ }).waitFor({ timeout: 7000 });
  await card.locator('small').filter({ hasText: /^Working$/ }).waitFor({ timeout: 2000 });
  await page.locator('.nx-side').getByRole('button', { name: 'Every agent', exact: true }).click();
  const agent = page.locator('[data-running-row="chat:s-hybrid"] .nx-rn-what');
  await agent.filter({ hasText: 'Starting…' }).waitFor();
  await agent.filter({ hasText: /^Working$/ }).waitFor({ timeout: 7000 });
  await page.getByRole('button', { name: 'Close Every agent', exact: true }).click();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name: 'All chats', exact: true }).click();
  await setRow();
  await page.getByRole('searchbox', { name: 'Search chats', exact: true }).fill('Automate');
  const sidebar = page.locator('[data-session-id="s-hybrid"]');
  await sidebar.locator('.nx-row-meta').filter({ hasText: 'Working' }).waitFor();
  assert.match(await sidebar.locator('time').innerText(), /^42m$/);
  assert.doesNotMatch(await page.locator('body').innerText(), /not reported/i);
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  assert.deepEqual(errors, []);
  console.log('PASS: unread old/undated runs say Working; fresh Starting expires; run/update clocks render; states stay consistent with progress; Waiting on preserves progress; phone sidebar has its update age.');
} finally {
  await browser.close();
}
