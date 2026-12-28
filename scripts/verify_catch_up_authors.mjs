import { chromium } from 'playwright';
import { readFile, writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import { ownWindow } from './own_window.mjs';

const base = 'http://127.0.0.1:14936';
const proofName = process.env.NEYVIA_CATCH_UP_PROOF_NAME || 'catch-up-thread';
assert.match(proofName, /^catch-up-thread(?:-[a-z0-9-]+)?$/);
const runtime = `.agent_control/proofs/${proofName}`;
const fixture = JSON.parse(await readFile(`${runtime}/fixture.json`, 'utf8'));
const account = await readFile(`${runtime}/.agent_control/neyvia_admin_password.txt`, 'utf8');
const browser = await chromium.launch({ headless: true, channel: 'chrome' });
const checks = [];
try {
  const context = await browser.newContext({ reducedMotion: 'reduce' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  assert.equal((await page.request.post(`${base}/api/auth/login`, { data: {
    username: account.match(/^Username: (.+)$/m)[1].trim(), password: account.match(/^Password: (.+)$/m)[1].trim(),
  } })).status(), 200);
  assert.equal((await page.request.post(`${base}/api/backend`, { headers: ownWindow(base), data: { command: 'onboarding_save_command', payload: { dismissed: true } } })).status(), 200);
  await page.addInitScript(() => localStorage.setItem('nx.os.transparency', JSON.stringify('summaries')));
  for (const [name, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    await page.setViewportSize({ width, height });
    await page.goto(`${base}/control`);
    await page.getByText('Trailer · v3 cut · Sample chat', { exact: true }).first().click();
    const card = page.getByRole('region', { name: 'Story so far', exact: true });
    await card.getByRole('button', { name: /^Story so far/ }).click();
    if (name === 'desktop') {
      await card.scrollIntoViewIfNeeded();
      await card.getByText('Overseer', { exact: true }).waitFor();
      await page.screenshot({ path: `docs/proof/catch-up-thread/${name}-story-card-author.png` });
    }
    await card.getByRole('button', { name: 'Show beside', exact: true }).click({ timeout: 30000 });
    const story = page.getByRole('region', { name: 'Story', exact: true });
    const decision = story.locator('.nx-story-moment').filter({ hasText: 'Keep the shorter opening.' });
    await decision.getByText('Overseer', { exact: true }).waitFor();
    await decision.scrollIntoViewIfNeeded();
    await decision.locator('img').waitFor();
    await decision.locator('img').evaluate(image => image.decode());
    await page.screenshot({ path: `docs/proof/catch-up-thread/${name}-story-author.png` });
    const moments = await story.locator('.nx-story-moment').allTextContents();
    const index = moments.findIndex(text => text.includes('Keep the shorter opening.'));
    assert.ok(index >= 0);
    await story.getByRole('button', { name: 'Play', exact: true }).click();
    await story.getByRole('button', { name: 'Pause Story', exact: true }).click();
    const slider = story.getByRole('slider', { name: 'Choose a moment' });
    await slider.focus();
    await slider.press('Home');
    for (let n = 0; n < index; n++) await slider.press('ArrowRight');
    await story.locator('.nx-story-frame').getByText('Overseer', { exact: true }).waitFor();
    await story.locator('.nx-story-frame').getByText('Keep the shorter opening.', { exact: false }).waitFor();
    await page.screenshot({ path: `docs/proof/catch-up-thread/${name}-play-author.png` });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth), 0);
    assert.deepEqual(errors, []);
    checks.push({ viewport: name, storyStoredSpeaker: 'Overseer', playStoredSpeaker: 'Overseer', pageErrors: [...errors] });
  }
  await writeFile('docs/proof/catch-up-thread/author-checks.json', JSON.stringify(checks, null, 2) + '\n');
  console.log(JSON.stringify(checks, null, 2));
} finally {
  await browser.close();
}
