// Production rows with disposable frontend fixtures. Every service request is intercepted.
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
const base = process.env.OVERVIEW_PROOF_URL || 'http://127.0.0.1:5197';
const at = new Date(Date.now() - 60000).toISOString();
const cases = [
  { id: 's-claude-live', status: 'working', state: 'working', label: 'Working' },
  { id: 's-codex-approve', status: 'waiting_approval', state: 'waiting', label: 'Needs you · Approval' },
  { id: 's-hybrid', status: 'working', state: 'working', waiting_on: 'the render', label: 'Blocked · Waiting on: the render' },
  { id: 's-ended', status: 'done', state: 'done', label: 'Turn ended' },
  { id: 's-codex-failed', status: 'done', state: 'done', label: 'Blocked', text: 'Three tests failed and the build is still red.' },
  { id: 's-ended-request', status: 'done', state: 'done', label: 'Needs you', text: 'I need you to approve the push.' },
  { id: 's-midturn-request', status: 'working', state: 'working', label: 'Working', text: 'I need you to approve the push.' },
];
const stepText = row => row.text || 'The preview is ready for review.';
const samples = cases.map(row => ({ ...row, title: `Recognition ${row.id}`, app: row.id === 's-claude-live' ? 'claude-code' : 'codex', category: 'connected', project_name: 'Neyvia', project_root: 'D:/fixtures/Neyvia', cwd: 'D:/fixtures/Neyvia', updated_at: at, created_at: at, capabilities: {} }));
const browser = await chromium.launch({ headless: true });
try {
  for (const viewport of [{ width: 1440, height: 900 }, { width: 390, height: 844 }]) {
    const context = await browser.newContext({ viewport });
    await context.route('**/api/**', route => {
      if (new URL(route.request().url()).pathname === '/api/ui/agents/overview') return route.fulfill({ json: { ok: true, data: { at, nodes: [...cases.map(row => ({ ...row, id: `chat:${row.id}`, sessionId: row.id, app: 'codex', title: row.id, source: 'sessions', activity: stepText(row), startedAt: at, lastActivityAt: at, actions: {} })), ...['I need you to approve the push.', 'Three tests failed and the build is still red.'].map((activity, i) => ({ id: `goal:${i}`, title: `Goal ${i}`, app: 'neyvia', source: 'missions', state: 'done', activity, lastActivityAt: at, actions: {} }))], sources: [], edges: [], limits: [] } } });
      if (new URL(route.request().url()).pathname !== '/api/backend') return route.fulfill({ json: { ok: true, data: { events: [], sources: [] } } });
      const { command, payload } = route.request().postDataJSON();
      let data;
      if (command === 'connected_sessions_list_command') data = { sessions: samples, total: samples.length, sources: [], cursor: 0 };
      else if (command === 'sidebar_state_command') data = { sessions: samples.filter(row => payload.ids.includes(row.id)).map(row => ({ ...row, sidebar: { progress: { text: row.id === 's-claude-live' ? 'T1.' : row.id === 's-midturn-request' ? 'neyvia.cl' : stepText(row), at }, waitingOn: row.waiting_on } })) };
      else if (command === 'settings_get_command') data = { revision: 1, settings: { theme: 'forest', density: 'calm' } };
      else if (command === 'connected_main_chat_command') data = { exists: false };
      else if (command === 'connected_session_read_command') data = { session: samples.find(row => row.id === payload.id), items: [{ id: 'step', kind: 'assistant', at, data: { text: stepText(samples.find(row => row.id === payload.id)) } }], has_earlier: false, run: null };
      else return route.abort();
      return route.fulfill({ json: { ok: true, data } });
    });
    const page = await context.newPage();
    page.setDefaultTimeout(30000);
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(`${base}/control?ui=next&preview-control=1&bus=off`, { waitUntil: 'domcontentloaded' });
    await page.locator('.nx-home-overview').waitFor();
    // Home and its widget must use the aggregate before a transcript is opened.
    await page.locator('[data-home-agent="s-claude-live"] .nx-home-agent-copy > span').filter({ hasText: stepText(cases[0]) }).waitFor();
    assert.equal(await page.locator('.nx-home-overview').getByText('Latest step unavailable', { exact: true }).count(), 0);
    if (viewport.width >= 760) {
      await page.getByText('Your home widgets', { exact: true }).click();
      await page.locator('.nx-wline-recognition .nx-wline-copy > span').filter({ hasText: stepText(cases[0]) }).first().waitFor();
    } else {
      await page.locator('[data-home-agent="s-ended-request"] .nx-dot-gold').waitFor();
    }
    if (viewport.width < 760) await page.getByRole('button', { name: 'All chats', exact: true }).click();
    const search = page.getByRole('searchbox', { name: 'Search chats', exact: true });
    await search.fill('Recognition');
    for (const row of cases) {
      const leaf = page.locator(`[data-session-id="${row.id}"]`);
      await leaf.waitFor();
      assert.match(await leaf.locator('.nx-row-identity').innerText(), /(?:Codex|Claude Code) · Neyvia/);
      assert.equal(await leaf.locator('.nx-row-meta').innerText(), row.label);
      await leaf.locator('.nx-row-step').filter({ hasText: ['s-claude-live', 's-midturn-request'].includes(row.id) ? 'Latest step unavailable' : stepText(row) }).waitFor();
      if (row.id === 's-ended-request') await leaf.locator('.nx-dot-gold').waitFor();
      assert.ok((await leaf.locator('.nx-row').boundingBox()).height >= 44);
    }
    await page.locator('[data-session-id="s-claude-live"] .nx-row').click();
    await page.locator('.nx-thread').waitFor();
    if (viewport.width < 760) await page.getByRole('button', { name: 'All chats', exact: true }).click();
    await page.getByRole('button', { name: 'Every agent', exact: true }).filter({ visible: true }).click();
    await page.locator('[data-running-row="chat:s-claude-live"]').waitFor();
    for (const row of cases.filter(row => row.state !== 'done')) {
      const live = page.locator(`[data-running-row="chat:${row.id}"]`);
      assert.match(await live.locator('.nx-row-identity').innerText(), /Neyvia/);
      assert.equal(await live.locator('.nx-rn-what').innerText(), stepText(row));
      assert.match(await live.locator('.nx-rn-state').innerText(), new RegExp(row.label.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')));
    }
    if (viewport.width < 760) await page.getByRole('navigation', { name: 'Show live agents', exact: true }).getByRole('button', { name: /^Ended/ }).click();
    else await page.locator('.nx-rn-recent > summary').first().click();
    for (const row of cases.filter(row => row.state === 'done')) {
      assert.equal(await page.locator(`[data-running-row="chat:${row.id}"] .nx-rn-state`).innerText(), row.label);
      assert.equal(await page.locator(`[data-running-row="chat:${row.id}"] .nx-rn-what`).innerText(), stepText(row));
      assert.equal(await page.locator(`[data-running-row="chat:${row.id}"] .nx-dot-green`).count(), 0);
    }
    for (const [id, word, tone] of [['goal:0', 'Needs you', 'gold'], ['goal:1', 'Blocked', 'red']]) {
      assert.equal(await page.locator(`[data-running-row="${id}"] .nx-rn-state`).innerText(), word);
      await page.locator(`[data-running-row="${id}"] .nx-dot-${tone}`).waitFor();
    }
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    assert.deepEqual(errors, []);
    await context.close();
  }
  const touch = await browser.newContext({ viewport: { width: 1440, height: 900 }, hasTouch: true });
  await touch.route('**/api/**', route => route.abort());
  const menuPage = await touch.newPage();
  await menuPage.goto(`${base}/control?ui=next&fixtures=1&preview-control=1&bus=off`);
  await menuPage.getByRole('button', { name: 'More: settings, help, setup and the tours', exact: true }).click();
  const sizes = await menuPage.getByRole('dialog', { name: 'More', exact: true }).getByRole('menuitem').evaluateAll(es => es.map(e => ({ height: e.getBoundingClientRect().height, after: parseFloat(getComputedStyle(e, '::after').height) })));
  assert.ok(await menuPage.evaluate(() => matchMedia('(pointer: coarse)').matches));
  assert.equal(sizes.length, 12);
  assert.ok(sizes.every(r => r.height >= 44), 'Desktop touch menu rows have real 44px boxes');
  await touch.close();
  console.log('PASS: desktop/phone identity, working/approval/dependency/ended/failed/request states with last step, no false Finished or green done, 44px chat entry, chat navigation, no overflow/page errors.');
} finally { await browser.close(); }
