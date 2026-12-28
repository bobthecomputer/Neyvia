import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium } from 'playwright';

const repo = path.resolve(import.meta.dirname, '..');
const runtime = path.resolve(process.env.POLISH_FIXTURE_ROOT || path.join(repo, '.agent_control/proofs/ui-polish'));
const base = process.env.POLISH_UI_URL || 'http://127.0.0.1:47987';
assert.notEqual(new URL(base).port, '47881');
const proof = path.join(repo, 'docs/proof/ui-polish');
await mkdir(proof, { recursive: true });
const note = await readFile(path.join(runtime, '.agent_control/neyvia_admin_password.txt'), 'utf8');
const credentials = { username: note.match(/^Username: (.+)$/m)[1].trim(), password: note.match(/^Password: (.+)$/m)[1].trim() };
const browser = await chromium.launch({ headless: true, channel: 'chrome' });
const results = [];
try {
  for (const [device, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    const context = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce', locale: 'en-US' });
    // The browser can only use this disposable backend, including during reconnects.
    const forbidden = [];
    await context.route('**/*', route => {
      const url = new URL(route.request().url());
      if (url.origin === new URL(base).origin || ['data:', 'blob:'].includes(url.protocol)) return route.continue();
      forbidden.push(url.origin);
      return route.abort();
    });
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    page.on('console', message => { if (message.type() === 'error') errors.push(message.text()); });
    page.on('response', async response => {
      if (response.status() < 400) return;
      try {
        console.log(JSON.stringify({ status: response.status(), path: new URL(response.url()).pathname,
          command: response.request().postDataJSON()?.command, error: (await response.text()).slice(0, 500) }));
      } catch { /* The page may have closed after this response. */ }
    });
    assert.equal((await page.request.post(`${base}/api/auth/login`, { data: credentials })).status(), 200);
    await page.request.post(`${base}/api/backend`, { data: { command: 'onboarding_save_command', payload: { dismissed: true } } });
    await page.goto(`${base}/control`);
    assert.ok((await page.locator('script[type="module"]').evaluateAll(rows => rows.map(row => row.src))).some(src => src.includes('/assets/')));
    async function open(title) {
      const close = page.getByRole('button', { name: "Close Who's on it", exact: true });
      if (await close.isVisible()) await close.click();
      const all = page.getByRole('button', { name: 'All chats', exact: true });
      const search = page.getByRole('searchbox', { name: 'Search chats', exact: true });
      const overview = page.getByRole('button', { name: 'Back to overview', exact: true });
      if (width < 760) {
        await search.or(all).or(overview).first().waitFor();
        if (await overview.isVisible()) await overview.click();
        if (!(await search.isVisible())) { await all.waitFor(); await all.click(); }
      }
      await search.waitFor();
      await search.fill(title);
      try { await page.getByRole('button', { name: new RegExp(title.replace(' · ', '\\s*·\\s*')) }).first().click({ timeout: 10000 }); }
      catch (error) {
        await page.screenshot({ path: path.join(proof, `${device}-debug.png`) });
        throw new Error(`${error.message}\n${await page.locator('body').innerText()}`);
      }
      await page.locator('.nx-composer').waitFor();
    }
    const card = () => page.getByRole('region', { name: 'Story so far', exact: true });
    const toggle = () => card().getByRole('button', { name: /^Story so far/ });
    async function checkPage() {
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), 0);
      assert.deepEqual(errors, []);
      assert.equal(await page.getByText(/Also open in|Reopen it there|see these messages|Continue it there/).count(), 0);
      const unnamed = await card().locator('button').evaluateAll(rows => rows.filter(row => !row.getAttribute('aria-label') && !row.textContent.trim()).map(row => row.outerHTML));
      assert.deepEqual(unnamed, []);
    }
    await open('Claude Code · Sample chat');
    await toggle().waitFor();
    assert.equal(await toggle().getAttribute('aria-expanded'), 'false');
    assert.equal(await card().locator('.nx-story-moment').count(), 0);
    await page.locator('.nx-context').getByText('19%', { exact: true }).waitFor();
    assert.match(await page.locator('.nx-context').getAttribute('aria-label'), /37,000 of 200,000/);
    await card().scrollIntoViewIfNeeded();
    const collapsed = await card().boundingBox();
    assert.ok(collapsed.height <= 48, `${device}: collapsed Story occupies ${collapsed.height}px`);
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-claude-collapsed.png`) });
    await toggle().focus();
    await page.keyboard.press('Enter');
    assert.equal(await toggle().getAttribute('aria-expanded'), 'true');
    assert.equal(await card().locator('.nx-story-moment').count(), 3);
    await card().getByRole('button', { name: 'Show beside', exact: true }).waitFor();
    await card().scrollIntoViewIfNeeded();
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-story-expanded.png`) });
    // A new chat starts collapsed; each choice persists independently across a reload.
    await open('Codex · Sample chat');
    await toggle().waitFor();
    assert.equal(await toggle().getAttribute('aria-expanded'), 'false');
    await page.getByText('The sample check failed. Try again.', { exact: true }).waitFor();
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-codex-failure.png`) });
    await open('Claude Code · Sample chat');
    assert.equal(await toggle().getAttribute('aria-expanded'), 'true');
    await page.reload();
    await toggle().waitFor();
    assert.equal(await toggle().getAttribute('aria-expanded'), 'true');
    await toggle().click();
    await page.reload();
    await toggle().waitFor();
    assert.equal(await toggle().getAttribute('aria-expanded'), 'false');
    await toggle().click();
    await card().getByRole('button', { name: 'Show beside', exact: true }).click();
    const story = page.getByRole('region', { name: 'Story', exact: true });
    await story.waitFor();
    await story.locator('.nx-story-moment').first().waitFor();
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-story-pane.png`) });
    await story.getByRole('button', { name: 'Play', exact: true }).click();
    await story.getByRole('button', { name: 'Pause Story', exact: true }).click();
    await story.getByRole('button', { name: 'Next moment', exact: true }).click();
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-story-play.png`) });
    await story.getByRole('button', { name: 'Close Play mode', exact: true }).click();
    // Return through the product's navigation before checking the other Claude routes.
    await open('Claude Code · Sample plan limits');
    await page.locator('.nx-context').getByText('4%', { exact: true }).waitFor();
    assert.match(await page.locator('.nx-context').getAttribute('aria-label'), /37,000 of 1,000,000/);
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-claude-plan-limits.png`) });
    await page.getByRole('button', { name: width < 760 ? "Show the chat's details" : 'Show beside the chat', exact: true }).click();
    const details = page.getByRole('tab', { name: 'Details', exact: true });
    const picker = page.getByRole('combobox', { name: 'View beside the chat', exact: true });
    if (await picker.isVisible()) await picker.selectOption('details');
    else if (await details.isVisible()) await details.click();
    const contextCard = page.getByRole('region', { name: 'Context', exact: true });
    await contextCard.getByRole('button', { name: /Context/ }).click();
    await contextCard.getByText('37k of 1M', { exact: true }).waitFor();
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-context-tokens.png`) });
    await page.getByRole('button', { name: 'Close panel', exact: true }).click();
    await open('Claude Code · Sample unknown window');
    await page.locator('.nx-context').getByText('37k tokens', { exact: true }).waitFor();
    assert.equal(await page.locator('.nx-context svg').count(), 0);
    assert.match(await page.locator('.nx-context').getAttribute('aria-label'), /not reported yet/);
    await checkPage();
    await open('Claude Code · Sample existing chat');
    await page.locator('.nx-context').getByText('4%', { exact: true }).waitFor();
    assert.match(await page.locator('.nx-context').getAttribute('aria-label'), /37,000 of 1,000,000.*model default/);
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-claude-existing.png`) });
    await open('Claude Code · Sample refused message');
    const draft = 'Continue the reading check.';
    const box = page.locator('.nx-composer textarea');
    await box.fill(draft);
    const responsePromise = page.waitForResponse(response => response.url().endsWith('/api/backend')
      && response.request().method() === 'POST' && response.request().postDataJSON()?.command === 'connected_session_send_command');
    await box.press('Enter');
    const refused = await responsePromise;
    const responseBody = await refused.json();
    assert.ok((responseBody.data || responseBody).runId, 'the request reaches the broker before the owner changes');
    const refusalLine = page.getByText(/Your message was not sent/);
    await refusalLine.waitFor();
    await page.waitForFunction(element => {
      const box = element.getBoundingClientRect(), thread = element.closest('.nx-thread').getBoundingClientRect();
      return box.top >= thread.top && box.bottom <= thread.bottom + 1;
    }, await refusalLine.elementHandle());
    assert.equal(await page.locator('.nx-working').count(), 0, 'the refused turn has ended');
    assert.equal(await page.getByText(/Your message will wait here/).count(), 0);
    await checkPage();
    await page.screenshot({ path: path.join(proof, `${device}-claude-refused.png`) });
    await open('Codex · Sample busy chat');
    await page.getByText('This chat is busy. Your message will wait here until it finishes.', { exact: true }).waitFor();
    await checkPage();
    assert.deepEqual(forbidden, []);
    results.push({ device, width, height, collapsedHeight: collapsed.height, pageErrors: errors, adapterRefusalVisible: true, forbiddenOrigins: forbidden,
      checks: ['no app/reopen notices', 'real failure visible', 'SDK used/total', 'plan-limits used/total', 'unknown stays unknown',
        'Story collapsed by default', 'keyboard expansion', 'per-chat persistence', 'reload persistence', 'Story opens from its button', 'busy message visible', 'known model without a Neyvia turn', 'adapter refusal is truthful and the turn ends', 'no horizontal overflow'] });
    await context.close();
  }
  await writeFile(path.join(proof, 'checks.json'), JSON.stringify(results, null, 2) + '\n');
  console.log(JSON.stringify(results, null, 2));
} finally { await browser.close(); }
