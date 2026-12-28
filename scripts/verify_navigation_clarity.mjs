import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { mkdir } from 'node:fs/promises';

const base = process.env.NAVIGATION_PROOF_URL || 'http://127.0.0.1:5194';
const fixtureUrl = `${base}/control?ui=next&preview-control=1&fixtures=1&bus=off`;
const registry = { suites: [{ id: 'documents', name: 'Documents', apps: [
  { id: 'notes', name: 'Notes', description: 'Read and write notes.', status: 'ready' },
  { id: 'files', name: 'Files', description: 'Browse files.', status: 'ready' },
  { id: 'doc-editor', name: 'Document editor', description: 'Write documents.', status: 'coming' },
] }] };
const browser = await chromium.launch({ headless: true });
await mkdir('.agent_control/navigation-audit', { recursive: true });
try {
  for (const phone of [false, true]) {
    const context = await browser.newContext({ viewport: phone ? { width: 390, height: 844 } : { width: 1440, height: 900 }, hasTouch: phone });
    const opens = [], errors = [];
    let unavailable = false;
    await context.route('**/api/**', async route => {
      const path = new URL(route.request().url()).pathname;
      if (path === '/api/apps') return unavailable ? route.fulfill({ status: 503, json: { error: 'Unavailable' } }) : route.fulfill({ json: registry });
      if (path === '/api/ui/navigation') {
        opens.push(route.request().postDataJSON());
        // Exercise the real offline fallback without delivering any live UI event.
        return route.abort();
      }
      if (path === '/api/ui/notes' && route.request().postDataJSON()?.op === 'list') return route.fulfill({ json: { data: { notes: [], tags: [], folder: 'Fixture notes', exists: true } } });
      return route.abort();
    });
    const page = await context.newPage();
    page.on('pageerror', error => errors.push(error.message));
    const open = async () => {
      if (phone) await page.getByRole('button', { name: 'More destinations', exact: true }).click();
      await page.getByRole('button', { name: 'Apps and search', exact: true }).click();
      await page.getByRole('dialog', { name: 'Apps and search', exact: true }).waitFor();
      // Geometry assertions must observe the final hit area, not the opening scale.
      await page.locator('.nx-launcher').evaluate(async element => {
        await Promise.all(element.getAnimations({ subtree: true }).filter(animation => animation.effect?.getComputedTiming().iterations !== Infinity).map(animation => animation.finished.catch(() => {})));
      });
    };
    await page.goto(fixtureUrl);
    await page.locator('[data-home-agent]').first().waitFor();
    await open();
    assert.equal(await page.locator('.nx-launcher-app').count(), 2);
    assert.equal(await page.getByRole('button', { name: /^Document editor/ }).count(), 0, 'Unavailable app appeared as ready');
    await page.getByRole('button', { name: 'Browse Documents', exact: true }).click();
    assert.equal(await page.getByRole('button', { name: /^Document editor/ }).isDisabled(), true);
    await page.getByRole('button', { name: 'Back to apps', exact: true }).click();
    await page.getByRole('combobox', { name: 'Search or type a command' }).fill('Lantern');
    await page.getByRole('option').filter({ hasText: 'Lantern' }).first().waitFor();
    await page.getByRole('radio', { name: 'Chats', exact: true }).click();
    assert.equal(await page.getByRole('combobox', { name: 'Search or type a command' }).inputValue(), '');
    await page.locator('.nx-launch-chat').first().waitFor();
    if (phone) {
      assert.ok((await page.locator('.nx-launch-chat').first().boundingBox()).height >= 44);
      assert.equal(await page.locator('.nx-launch-chat-title').evaluateAll(elements => elements.some(element => element.scrollWidth > element.clientWidth)), false, 'Phone switcher truncates a chat title');
    }
    await page.locator('.nx-launch-chat').first().click();
    await page.locator('.nx-thread').waitFor({ state: 'visible' });
    assert.equal(await page.locator('.nx-launcher').count(), 0);

    await page.goto(fixtureUrl);
    await page.locator('[data-home-agent]').first().waitFor();
    await open();
    await page.getByRole('button', { name: /^Notes/ }).click();
    await page.locator('.nx-notes').waitFor();
    assert.equal(opens.at(-1).app, 'notes');

    await page.goto(fixtureUrl);
    await page.locator('[data-home-agent]').first().waitFor();
    await open();
    const close = page.getByRole('button', { name: 'Close Apps and search', exact: true });
    const box = await close.boundingBox();
    assert.ok(box.width >= 44 && box.height >= 44, 'Close target below 44px');
    await close.click();
    assert.equal(await page.locator('.nx-launcher').count(), 0);
    if (!phone) assert.equal(await page.getByRole('button', { name: 'Apps and search', exact: true }).evaluate(e => e === document.activeElement), true);

    // The existing two-press shortcut still opens a chat when Ctrl is released.
    await page.keyboard.down('Control');
    await page.keyboard.press('Space');
    await page.keyboard.press('Space');
    await page.locator('.nx-launch-chat:focus').waitFor();
    await page.keyboard.up('Control');
    await page.locator('.nx-thread').waitFor({ state: 'visible' });

    unavailable = true;
    await page.goto(fixtureUrl);
    await page.locator('[data-home-agent]').first().waitFor();
    await open();
    await page.getByRole('status').filter({ hasText: 'The app list could not be read.' }).waitFor();
    assert.equal(await page.locator('.nx-launcher-app').count(), 0, 'Invented a ready app during registry failure');
    await page.getByRole('button', { name: 'Browse Documents', exact: true }).click();
    assert.equal(await page.getByRole('button', { name: /^Notes/ }).isDisabled(), true);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    assert.deepEqual(errors, []);
    await context.close();
    console.log(`PASS: ${phone ? 'phone' : 'desktop'} direct apps, full catalogue, chat search/switching, app-open fallback, named close, keyboard shortcut and unavailable registry.`);
  }
} catch (error) {
  for (const context of browser.contexts()) for (const page of context.pages()) {
    console.error((await page.locator('body').innerText()).slice(-2200));
    await page.screenshot({ path: '.agent_control/navigation-audit/fixture-failure.png' });
  }
  throw error;
} finally { await browser.close(); }
