import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { ownWindow } from './own_window.mjs';

const base = 'http://127.0.0.1:14936';
const proof = 'docs/proof/catch-up-thread';
const proofName = process.env.NEYVIA_CATCH_UP_PROOF_NAME || 'catch-up-thread';
assert.match(proofName, /^catch-up-thread(?:-[a-z0-9-]+)?$/);
const runtime = `.agent_control/proofs/${proofName}`;
await mkdir(proof, { recursive: true });
const account = await readFile(`${runtime}/.agent_control/neyvia_admin_password.txt`, 'utf8');
const credentials = { username: account.match(/^Username: (.+)$/m)[1].trim(), password: account.match(/^Password: (.+)$/m)[1].trim() };
const fixture = JSON.parse(await readFile(`${runtime}/fixture.json`, 'utf8'));
console.log('Starting isolated browser');
const browser = await chromium.launch({ headless: true, channel: 'chrome', timeout: 30000 });
console.log('Browser ready');
const observations = [];
let activePage;
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  const page = await context.newPage();
  activePage = page;
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  assert.equal((await page.request.post(`${base}/api/auth/login`, { data: credentials })).status(), 200);
  assert.equal((await page.request.post(`${base}/api/backend`, { headers: ownWindow(base), data: { command: 'onboarding_save_command', payload: { dismissed: true } } })).status(), 200);
  console.log('Disposable login ready');
  await page.addInitScript(({ fixture }) => {
    localStorage.setItem(`nx.catchup.seen.${fixture.sessionId}`, JSON.stringify({ at: fixture.seenAt }));
    // A chosen preference; the product default stays Show everything.
    localStorage.setItem('nx.os.transparency', JSON.stringify('summaries'));
  }, { fixture });
  for (const [name, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.goto(`${base}/control`);
    console.log(`${name}: page loaded`);
    const skip = page.getByRole('button', { name: 'Skip setup', exact: true });
    await skip.waitFor({ timeout: 3000 }).then(() => skip.click()).catch(() => {});
    let historyFailures = 0;
    const rejectedHistory = async route => {
      const request = route.request().postDataJSON();
      if (request?.command === 'connected_session_read_command' && request.payload?.beforeSeq != null) {
        historyFailures++;
        return route.fulfill({ status: 503, json: { ok: false, error: 'Sample history is temporarily unavailable.' } });
      }
      return route.continue();
    };
    await page.route('**/api/backend', rejectedHistory);
    const latestStart = performance.now();
    await page.getByRole('button', { name: 'Latest image from Trailer · v3 cut · Sample chat', exact: true }).first().click({ timeout: 30000 });
    const dialog = page.getByRole('dialog');
    await dialog.waitFor({ timeout: 30000 });
    await dialog.locator('img').evaluate(image => image.decode());
    const latestMs = Math.round(performance.now() - latestStart);
    await page.screenshot({ path: `${proof}/${name}-home-latest.png` });
    await page.keyboard.press('Escape');
    await page.getByText('Trailer · v3 cut · Sample chat', { exact: true }).first().click();
    await page.getByRole('button', { name: 'Catch me up', exact: true }).waitFor();
    await page.locator('.nx-message-meta time').first().waitFor({ timeout: 30000 });
    await page.getByRole('button', { name: 'Stop', exact: true }).waitFor();
    assert.equal(await page.getByText('Context 87% full', { exact: true }).count(), 0);
    await page.screenshot({ path: `${proof}/${name}-thread.png` });
    // Returning-reader boundary, clock and separate author are real thread rows.
      assert.ok(await page.locator('.nx-message-meta time').count());
      await page.getByRole('separator').filter({ hasText: 'New since you looked' }).waitFor();
    await page.locator('.nx-new-since').scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${proof}/${name}-return-boundary.png` });
    const filename = page.locator('.nx-msg-assistant').getByRole('link', { name: 'trailer-final.png', exact: true }).last();
    await filename.click();
    await dialog.locator('img').evaluate(image => image.decode());
    // A natural background read must not remount the filename link and close
    // its image while the person is looking at it.
    const refreshed = await page.waitForResponse(response => {
      if (!response.url().endsWith('/api/backend')) return false;
      return response.request().postDataJSON()?.command === 'connected_session_run_view_command';
    });
    await refreshed.finished();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    await dialog.locator('img').evaluate(image => image.decode());
    await page.keyboard.press('Escape');
    assert.equal(await page.locator('.nx-runstrip-stop').count(), 0);
    await page.getByRole('button', { name: 'Stop', exact: true }).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Stop', exact: true }).count(), 1);
    assert.equal(await page.getByText('Context 87% full', { exact: true }).count(), 0);
    const chip = page.locator('.nx-composer-bar .nx-run-chip > summary');
    const clipped = await chip.locator('span').first().evaluate(element => element.scrollWidth > element.clientWidth + 1);
    assert.equal(clipped, false);
    await page.getByRole('button', { name: 'Attach', exact: true }).click();
    const attach = page.getByRole('menu');
    await attach.getByRole('menuitem', { name: 'Add images', exact: false }).waitFor();
    assert.equal(await attach.getByText('Compact now', { exact: true }).count(), 0);
    await page.screenshot({ path: `${proof}/${name}-attach.png` });
    await page.keyboard.press('Escape');
    await page.getByRole('button', { name: 'Chat actions', exact: true }).click();
    await page.getByRole('menuitem', { name: 'Compact now', exact: false }).waitFor();
    assert.equal(await page.getByRole('menu').getByText('Add images', { exact: true }).count(), 0);
    await page.screenshot({ path: `${proof}/${name}-chat-actions.png` });
    await page.keyboard.press('Escape');
    const catchStart = performance.now();
    await page.getByRole('button', { name: 'Catch me up', exact: true }).click();
    const replay = page.getByRole('region', { name: 'History of Trailer · v3 cut · Sample chat', exact: true });
    await replay.waitFor();
    await replay.getByRole('alert').getByText('Earlier history could not be read.', { exact: false }).waitFor();
    assert.ok(historyFailures > 0);
    await page.screenshot({ path: `${proof}/${name}-history-retry.png` });
    await page.unroute('**/api/backend', rejectedHistory);
    await replay.getByRole('button', { name: 'Try again', exact: true }).click();
    await replay.getByText(/Last hour loaded/).waitFor();
    await replay.getByRole('navigation', { name: 'History chapters' }).locator('button').first().waitFor();
    const catchReadyMs = Math.round(performance.now() - catchStart);
    const replayStart = performance.now();
    const duration = await replay.locator('.nx-rp-facts span').innerText();
    const seconds = Number(duration.match(/plays in (\d+)s/)?.[1]);
    assert.ok(seconds > 0 && seconds < 60, duration);
    await replay.getByRole('button', { name: 'Play again', exact: true }).waitFor({ timeout: 55000 });
    const catchCompletedMs = Math.round(performance.now() - catchStart);
    const measuredReplayMs = Math.round(performance.now() - replayStart);
    assert.ok(catchCompletedMs < 60000);
    const chapterButtons = replay.getByRole('navigation', { name: 'History chapters' }).locator('button');
    await chapterButtons.last().click();
    await page.screenshot({ path: `${proof}/${name}-catch-up.png` });
    await page.getByRole('button', { name: name === 'phone' ? 'Chat' : 'Close panel', exact: true }).first().click();
    await page.locator('.nx-msg-user.is-overseer').first().waitFor();
    await page.locator('.nx-new-since').scrollIntoViewIfNeeded();
    await page.screenshot({ path: `${proof}/${name}-return-boundary.png` });
    await page.getByRole('button', { name: 'Outputs', exact: true }).first().click();
    const outputs = page.getByRole('region', { name: 'Outputs', exact: true });
    await outputs.getByRole('heading', { name: 'Made in this chat' }).waitFor();
    await outputs.getByRole('link', { name: 'trailer-final.png', exact: true }).click();
    await dialog.waitFor();
    await dialog.locator('img').evaluate(image => image.decode());
    await page.keyboard.press('Escape');
    await outputs.getByText('Read or found', { exact: false }).click();
    await outputs.getByRole('link', { name: 'reference.png', exact: true }).waitFor();
    await outputs.locator('img').evaluateAll(images => Promise.all(images.map(image => image.decode())));
    await page.screenshot({ path: `${proof}/${name}-outputs.png` });
    // The phone panel exposes all native tabs through its existing view picker.
    if (name === 'phone') await page.getByRole('combobox').first().selectOption('decisions');
    else await page.getByRole('tab', { name: 'Decided for you', exact: true }).click();
    const decisions = page.getByRole('region', { name: 'Decided for you', exact: true });
    await decisions.getByRole('button', { name: 'Overrule', exact: true }).first().waitFor();
    await page.screenshot({ path: `${proof}/${name}-decisions.png` });
    await decisions.getByRole('button', { name: 'Overrule', exact: true }).first().click();
    await page.getByRole('textbox', { name: 'Message Codex', exact: true }).waitFor();
    assert.match(await page.getByRole('textbox', { name: 'Message Codex', exact: true }).inputValue(), /Change this Overseer decision/);
    await page.getByRole('textbox', { name: 'Message Codex', exact: true }).fill('');
    // One tap uses the production steering path, only against the disposable adapter.
    const suggestion = page.getByRole('button', { name: 'Check it first', exact: true });
    const rejectedSteer = async route => {
      const request = route.request().postDataJSON();
      if (request?.command === 'connected_session_steer_command') return route.fulfill({ status: 503, json: { ok: false, code: 'steer_failed', error: 'The sample agent could not take this correction.' } });
      return route.continue();
    };
    await page.route('**/api/backend', rejectedSteer);
    await suggestion.click();
    await page.locator('.nx-composer-error').getByText('The sample agent could not take this correction.', { exact: true }).waitFor();
    assert.match(await page.getByRole('textbox', { name: 'Message Codex', exact: true }).inputValue(), /^Check the affected user journey/);
    await page.screenshot({ path: `${proof}/${name}-steer-failed.png` });
    await page.unroute('**/api/backend', rejectedSteer);
    await page.getByRole('textbox', { name: 'Message Codex', exact: true }).fill('');
    const beforeSteers = await readFile(`${runtime}/steers.json`, 'utf8').then(JSON.parse).catch(() => []);
    await suggestion.click();
    await page.getByText('Check the affected user journey before continuing. Fix any failure you find.', { exact: true }).last().waitFor();
    let steerLog = [];
    for (let attempt = 0; attempt < 40; attempt++) {
      steerLog = await readFile(`${runtime}/steers.json`, 'utf8').then(JSON.parse).catch(() => []);
      if (steerLog.length > beforeSteers.length) break;
      await new Promise(resolve => setTimeout(resolve, 250));
    }
    assert.ok(steerLog.some(row => row.data.text.startsWith('Check the affected user journey')));
    assert.ok(steerLog.length > beforeSteers.length);
    await page.waitForFunction(() => !document.querySelector('.nx-steer-suggestions button')?.disabled && document.querySelector('.nx-composer textarea')?.value === '');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth - innerWidth);
    assert.equal(overflow, 0);
    await page.evaluate(async () => { const { os } = await import('/src/neyvia/next/nxOsStore.js'); os.setTheme('light'); });
    await page.screenshot({ path: `${proof}/${name}-morning.png` });
    await page.evaluate(async () => { const { os } = await import('/src/neyvia/next/nxOsStore.js'); os.setTheme('dark'); });
    observations.push({ viewport: name, width, height, homeToImageTaps: 1, latestMs, catchReadyMs, replaySeconds: seconds, measuredReplayMs, catchCompletedMs, filenameViewerSurvivesRefresh: true, historyRetryRecovered: true, modelClipped: clipped, horizontalOverflow: overflow, authoredDecisions: true, failedSteerKeepsDraft: true, steerSent: true, pageErrors: [...errors] });
    assert.deepEqual(errors, []);
  }
  // The same gallery must also open a chat containing just one image.
  const onlyOne = async route => {
    const request = route.request().postDataJSON();
    if (request?.command !== 'connected_session_run_view_command') return route.continue();
    const response = await route.fetch();
    const payload = await response.json();
    const view = payload.data || payload;
    view.assets = view.assets.filter(asset => asset.made === true);
    return route.fulfill({ response, json: payload });
  };
  await page.route('**/api/backend', onlyOne);
  await page.goto(`${base}/control`);
  await page.getByRole('button', { name: 'Latest image from Trailer · v3 cut · Sample chat', exact: true }).first().click();
  await page.getByRole('dialog').locator('img').evaluate(image => image.decode());
  assert.equal(await page.locator('.nx-media-count').count(), 0);
  await page.keyboard.press('Escape');
  await page.unroute('**/api/backend', onlyOne);
  await page.getByText('Trailer · v3 cut · Sample chat', { exact: true }).first().click();
  await page.evaluate(() => {
    window.__catchUpStopped = [];
    window.addEventListener('nx:stop', event => window.__catchUpStopped.push(event.detail.sessionId));
  });
  await page.getByRole('button', { name: 'Stop', exact: true }).click();
  assert.deepEqual(await page.evaluate(() => window.__catchUpStopped), [fixture.sessionId]);
  await page.waitForFunction(async sessionId => {
    const { getNx } = await import('/src/neyvia/next/nxStore.js');
    return ['cancelled', 'interrupted'].includes(getNx().runs[sessionId]?.state);
  }, fixture.sessionId);
  assert.equal(await page.getByRole('button', { name: 'Stop', exact: true }).count(), 0);
  observations.push({ singleImageViewer: true, stopHeaderWorked: true });
  await writeFile(`${proof}/checks.json`, JSON.stringify(observations, null, 2) + '\n');
  console.log(JSON.stringify(observations, null, 2));
  await context.close();
} catch (error) {
  if (activePage) {
    await activePage.screenshot({ path: '.agent_control/catch-up-failure.png' });
    console.log((await activePage.locator('body').innerText()).slice(-5000));
  }
  throw error;
} finally {
  await browser.close();
}
