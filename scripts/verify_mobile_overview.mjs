// Phone journeys through the production components, using disposable dev fixtures only.
import { chromium } from 'playwright';
import assert from 'node:assert/strict';
const browser = await chromium.launch({ headless: true });
const base = process.env.OVERVIEW_PROOF_URL || 'http://127.0.0.1:5194';
const at = new Date(Date.now() - 3 * 60000).toISOString();
const nodes = [
  { id: 'chat:s-hybrid', sessionId: 's-hybrid', title: 'Automate project completion checklist', app: 'neyvia', state: 'working', activity: 'The checks passed. The phone rows now retain a readable sentence, the time, and the current state.' },
  { id: 'chat:s-codex-approve', sessionId: 's-codex-approve', title: 'Approval needed', app: 'codex', state: 'waiting' },
  { id: 'finished', title: 'Finished check', app: 'codex', state: 'done' },
  { id: 'raw-shell', title: 'Command only', app: 'codex', state: 'working', activity: 'gh pr view 154 --json headRefOid' },
].map(row => ({ ...row, source: 'sessions', startedAt: at, lastActivityAt: at, actions: {} }));
try {
  const context = await browser.newContext({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  await context.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path === '/api/ui/attention') return route.fulfill({ json: { ok: true, data: { events: [
      { id: 'outside-list', kind: 'mission', state: 'needs_you', title: 'Review the completed work', body: 'Ready for your review.', at, href: '/?chat=not-in-loaded-list' },
      { id: 'bell-chat', kind: 'run', state: 'needs_you', title: 'Approval', body: 'An answer is needed.', at, href: '/control?chat=s-codex-approve' },
    ], cursor: '2', unread: 2 } } });
    if (path === '/api/ui/attention/settings') return route.fulfill({ json: { settings: { kinds: {} } } });
    if (path === '/api/ui/agents/overview') return route.fulfill({ json: { ok: true, data: { at: new Date().toISOString(), nodes, sources: [{ id: 'sessions', available: true }], edges: [], limits: [], totals: { working: 1, needs: 1 } } } });
    return route.abort();
  });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  await page.goto(`${base}/control?ui=next&preview-control=1&fixtures=1&bus=off`);
  await page.locator('.nx-home-overview').waitFor();
  await page.locator('[data-home-agent="s-codex-failed"]').waitFor();
  await page.waitForTimeout(500);
  await page.evaluate(async at => {
    const { callNx } = await import('/src/neyvia/next/nxApi.js');
    const { loadList } = await import('/src/neyvia/next/nxStore.js');
    const { sessions } = await callNx('connected_sessions_list_command', {});
    Object.assign(sessions.find(row => row.id === 's-hybrid'), { status: 'working', updated_at: at });
    // Serve progress through the intercepted aggregate, rather than racing the
    // real sidebar observer by mutating its cache during an in-flight read.
    await loadList({ fresh: true });
  }, at);
  await page.locator('[data-home-agent="s-hybrid"] .nx-home-agent-copy > span').filter({ hasText: 'The checks passed.' }).waitFor();
  await page.evaluate(async () => { const { syncAttention } = await import('/src/neyvia/next/nxNotifications.js'); await syncAttention({ summary: false }); });
  const nav = page.getByRole('navigation', { name: 'Main navigation' });
  assert.equal(await page.locator('.nx-phone-nav').count(), 1, 'Only the current phone navigation is mounted');
  const targets = await nav.getByRole('button').evaluateAll(elements => elements.map(e => ({ width: e.getBoundingClientRect().width, height: e.getBoundingClientRect().height })));
  assert.ok(targets.length === 4 && targets.every(box => box.width >= 44 && box.height >= 44));
  assert.equal(await page.locator('.nx-phone-agent-group').first().getAttribute('aria-label'), 'Needs you');
  const filters = page.getByRole('navigation', { name: 'Show agents', exact: true });
  await filters.getByRole('button', { name: /^Needs you/ }).click();
  assert.equal(await page.locator('[data-home-agent="s-hybrid"]').count(), 0);
  await page.getByRole('button', { name: '1 request in notifications', exact: true }).click();
  await page.getByRole('dialog', { name: 'Notifications', exact: true }).waitFor();
  await page.getByRole('button', { name: 'Close notifications and return', exact: true }).click();
  await filters.getByRole('button', { name: 'All', exact: true }).click();
  await page.locator('.nx-home-overview').evaluate(e => { e.scrollTop = 100; });
  const top = await filters.evaluate(e => e.getBoundingClientRect().top);
  assert.ok(top >= -1, 'Quick filters remain in view');
  await page.locator('[data-home-agent="s-hybrid"]').scrollIntoViewIfNeeded();
  const scroll = await page.locator('.nx-home-overview').evaluate(e => e.scrollTop);
  await page.locator('[data-home-agent="s-hybrid"]').click();
  await page.getByRole('button', { name: 'Back to overview', exact: true }).waitFor();
  await page.getByRole('button', { name: 'Back to overview', exact: true }).click();
  await page.locator('.nx-home-overview').waitFor();
  const returnedScroll = await page.locator('.nx-home-overview').evaluate(e => e.scrollTop);
  assert.ok(Math.abs(returnedScroll - scroll) < 2, `Return keeps home scroll (${scroll} -> ${returnedScroll})`);
  await nav.getByRole('button', { name: 'Chats', exact: true }).click();
  await page.getByRole('searchbox', { name: 'Search chats', exact: true }).fill('Automate');
  await page.locator('[data-session-id="s-hybrid"]').waitFor();
  const chat = page.locator('[data-session-id="s-hybrid"] .nx-row');
  assert.ok((await chat.boundingBox()).height >= 44);
  await chat.click();
  await page.getByRole('button', { name: 'Back to Chats', exact: true }).click();
  assert.equal(await page.getByRole('searchbox', { name: 'Search chats', exact: true }).inputValue(), 'Automate');
  await nav.getByRole('button', { name: 'Home overview', exact: true }).click();
  await page.getByRole('button', { name: /^Notifications,/ }).filter({ visible: true }).click();
  const dialog = page.getByRole('dialog', { name: 'Notifications', exact: true });
  await dialog.waitFor();
  assert.equal(await dialog.getAttribute('aria-modal'), 'true');
  const close = dialog.getByRole('button', { name: 'Close notifications and return', exact: true });
  assert.ok((await close.boundingBox()).height >= 44);
  await close.click();
  assert.ok(await page.getByRole('button', { name: /^Notifications,/ }).filter({ visible: true }).evaluate(e => e === document.activeElement));
  await page.evaluate(() => {
    window.savedCheckVisibility = Element.prototype.checkVisibility;
    Element.prototype.checkVisibility = undefined;
    window.dispatchEvent(new Event('nx:notifications-open'));
  });
  await dialog.waitFor();
  assert.equal(await page.getByRole('dialog', { name: 'Notifications', exact: true }).count(), 1, 'Safari fallback opens only the visible bell');
  await page.evaluate(() => { Element.prototype.checkVisibility = window.savedCheckVisibility; delete window.savedCheckVisibility; });
  await close.click();
  await nav.getByRole('button', { name: 'Every agent', exact: true }).click();
  await page.locator('[data-running-row="chat:s-hybrid"]').waitFor();
  assert.equal(await page.locator('[data-running-row="raw-shell"] .nx-rn-what').innerText(), '', 'Every agent hides raw gh arguments');
  const liveFilters = page.getByRole('navigation', { name: 'Show live agents' });
  await page.locator('.nx-am').evaluate(e => { e.scrollTop = 250; });
  const paneBox = await page.locator('.nx-am').boundingBox();
  const filterBoxes = await liveFilters.getByRole('button').evaluateAll(es => es.map(e => ({ top: e.getBoundingClientRect().top, bottom: e.getBoundingClientRect().bottom, height: e.getBoundingClientRect().height })));
  assert.ok(filterBoxes.every(box => box.top >= paneBox.y && box.bottom <= paneBox.y + paneBox.height && box.height >= 44), 'Every agent filters remain fully visible below the pane header');
  await page.locator('.nx-am').evaluate(e => { e.scrollTop = 0; });
  await liveFilters.getByRole('button', { name: /^Ended/ }).click();
  await page.locator('[data-running-row="finished"]').waitFor();
  await liveFilters.getByRole('button', { name: /^Needs you/ }).click();
  await page.locator('[data-running-row="chat:s-codex-approve"]').waitFor();
  await liveFilters.getByRole('button', { name: /^Working/ }).click();
  await page.locator('[data-running-row="chat:s-hybrid"]').getByRole('button', { name: 'Open chat', exact: true }).click();
  await page.getByRole('button', { name: 'Back to Every agent', exact: true }).waitFor();
  await page.getByRole('button', { name: 'Back to Every agent', exact: true }).click();
  await page.locator('.nx-am').waitFor();
  assert.equal(await liveFilters.getByRole('button', { name: /^Working/ }).getAttribute('aria-pressed'), 'true');
  await page.locator('[data-running-row="chat:s-hybrid"]').getByRole('button', { name: 'Open chat', exact: true }).click();
  await page.getByRole('button', { name: 'Back to Every agent', exact: true }).waitFor();
  await page.goBack();
  await page.locator('.nx-am').waitFor();
  await page.getByRole('button', { name: /^Notifications,/ }).filter({ visible: true }).click();
  await dialog.getByRole('button', { name: /An answer is needed/ }).click();
  await page.getByRole('button', { name: 'Back to Every agent', exact: true }).click();
  await page.locator('.nx-am').waitFor();
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
  assert.deepEqual(errors, []);
  await nav.getByRole('button', { name: 'Home overview', exact: true }).click();
  // A previous Every agent visit must not capture a later bell entry from Home.
  await page.getByRole('button', { name: /^Notifications,/ }).filter({ visible: true }).click();
  await dialog.getByRole('button', { name: /An answer is needed/ }).click();
  await page.getByRole('button', { name: 'Back to overview', exact: true }).waitFor();
  assert.equal(await page.getByRole('button', { name: 'Back to Every agent', exact: true }).count(), 0);
  await page.getByRole('button', { name: 'Back to overview', exact: true }).click();
  await page.locator('.nx-home-overview').waitFor();
  assert.equal(await page.locator('.nx-am:visible').count(), 0, 'Bell chat returns Home rather than the old Every agent pane');
  await nav.getByRole('button', { name: 'Chats', exact: true }).click();
  await page.getByRole('button', { name: /^Notifications,/ }).filter({ visible: true }).click();
  await dialog.getByRole('button', { name: /An answer is needed/ }).click();
  await page.getByRole('button', { name: 'Back to Chats', exact: true }).click();
  assert.equal(await page.getByRole('searchbox', { name: 'Search chats', exact: true }).inputValue(), 'Automate', 'Bell chat returns to the current chat search');
  await nav.getByRole('button', { name: 'Home overview', exact: true }).click();
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.locator('.nx-new.is-overview').waitFor();
  assert.equal(await nav.isVisible(), false);
  console.log('PASS: phone Home, one navigation, needs-first lanes, 44px navigation, fully visible sticky filters, chat and browser return, bell entries from Home/Chats/Every agent, retained scroll/search/filter, Ended, Safari bell fallback, hidden raw gh commands, desktop composer.');

  // A slow quiet transcript cannot hold the phone's active progress behind it.
  // This context intercepts every API call; no cookie or real service is used.
  const isolated = await browser.newContext({ viewport: { width: 390, height: 844 } });
  const samples = ['first', 'second', 'quiet'].map((id, index) => ({ id, title: `Read timing ${id}`, app: 'codex', category: 'connected', status: index < 2 ? 'working' : 'idle', updated_at: at, created_at: at, capabilities: {} }));
  let slowRead = false;
  await isolated.route('**/api/**', async route => {
    const request = route.request();
    if (new URL(request.url()).pathname !== '/api/backend') return route.fulfill({ json: { ok: true, data: { nodes: [], events: [], sources: [], at: new Date().toISOString() } } });
    const { command, payload } = request.postDataJSON();
    let data;
    if (command === 'connected_sessions_list_command') data = { sessions: samples, total: samples.length, sources: [], cursor: 0 };
    else if (command === 'sidebar_state_command') {
      if (payload.ids.includes('quiet')) { slowRead = true; await new Promise(resolve => setTimeout(resolve, 2000)); }
      data = { sessions: samples.filter(row => payload.ids.includes(row.id)).map(row => ({ ...row, sidebar: { progress: { text: 'The active checks passed.', at }, agents: [] } })) };
    } else if (command === 'settings_get_command') data = { revision: 1, settings: { theme: 'forest', density: 'calm' } };
    else if (command === 'connected_main_chat_command') data = { exists: false };
    else return route.abort();
    return route.fulfill({ json: { ok: true, data } }).catch(() => {});
  });
  const slow = await isolated.newPage();
  await slow.goto(`${base}/control?ui=next&preview-control=1&bus=off`);
  await slow.locator('[data-home-agent="first"]').waitFor();
  await slow.locator('[data-home-agent="first"] .nx-home-agent-copy > span').filter({ hasText: 'The active checks passed.' }).waitFor({ timeout: 1000 });
  assert.ok(slowRead, 'The quiet backlog is being read separately');
  await isolated.close();
  console.log('PASS: live phone progress appears while a quiet transcript is still pending.');
} finally { await browser.close(); }
