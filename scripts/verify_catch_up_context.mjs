// Render the bundled product with disposable HTTP fixtures. Only model/context
// readings vary; navigation, run settings, typing and layout use the real UI.
import { chromium } from 'playwright';
import { readFile, writeFile } from 'node:fs/promises';
import assert from 'node:assert/strict';
import { ownWindow } from './own_window.mjs';

const base = 'http://127.0.0.1:47936';
const proof = 'docs/proof/catch-up-thread';
const credentials = await readFile('.agent_control/proofs/catch-up-thread-context-bar/.agent_control/neyvia_admin_password.txt', 'utf8');
const model = 'GPT-6 Astra · Extended context preview';
const browser = await chromium.launch({ headless: true, channel: 'chrome' });
const results = [];
let context;
try {
  context = await browser.newContext({ reducedMotion: 'reduce' });
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  assert.equal((await page.request.post(`${base}/api/auth/login`, { data: {
    username: credentials.match(/^Username: (.+)$/m)[1].trim(),
    password: credentials.match(/^Password: (.+)$/m)[1].trim(),
  } })).status(), 200);
  await page.request.post(`${base}/api/backend`, { headers: ownWindow(base), data: { command: 'onboarding_save_command', payload: { dismissed: true } } });
  let unknown = false;
  await page.route('**/api/backend', async route => {
    const response = await route.fetch();
    if (!response.headers()['content-type']?.includes('application/json')) return route.fulfill({ response });
    const body = await response.json();
    const readings = value => {
      if (!value || typeof value !== 'object') return;
      if (value.context && typeof value.context === 'object') {
        value.context = unknown
          ? { used_tokens: 12000, window_tokens: null, window_source: 'unknown' }
          : { used_tokens: 87000, window_tokens: 100000, window_source: 'reported' };
      }
      if (Array.isArray(value.models)) for (const item of value.models) item.label = model;
      for (const child of Object.values(value)) readings(child);
    };
    readings(body);
    await route.fulfill({ response, json: body });
  });
  for (const width of [360, 390, 1440]) {
    for (unknown of [false, true]) {
      await page.setViewportSize({ width, height: width === 1440 ? 900 : 844 });
      await page.goto(`${base}/control`);
      assert.ok((await page.locator('script[type="module"]').evaluateAll(rows => rows.map(row => row.src))).some(src => src.includes('/assets/')));
      await page.getByText('Trailer · v3 cut · Sample chat', { exact: true }).first().click();
      const bar = page.locator('.nx-composer-bar').last();
      const ring = bar.locator(':scope > .nx-context');
      await ring.getByText(unknown ? '12k tokens' : '87%', { exact: true }).waitFor();
      const settings = bar.locator(':scope > .nx-run-chip > summary');
      await settings.getByText(new RegExp('Extended context preview')).waitFor();
      await settings.click();
      await page.getByRole('group', { name: 'Run settings', exact: true }).waitFor();
      await page.getByRole('button', { name: 'Close run settings', exact: true }).click();
      await page.getByRole('textbox', { name: 'Message Codex', exact: true }).fill('Check the latest frame.');
      const geometry = await bar.evaluate(element => {
        const rect = node => { const r = node.getBoundingClientRect(); return { left: r.left, right: r.right, top: r.top, bottom: r.bottom }; };
        return {
          bar: rect(element), model: rect(element.querySelector('.nx-run-chip')),
          left: rect(element.querySelector('.nx-composer-left')), context: rect(element.querySelector('.nx-context')),
          send: rect(element.querySelector('.nx-send')),
          rows: getComputedStyle(element).gridTemplateRows, columns: getComputedStyle(element).gridTemplateColumns,
          pageOverflow: document.documentElement.scrollWidth - innerWidth,
          barOverflow: element.scrollWidth - element.clientWidth,
          modelOverflow: element.querySelector('summary > span').scrollWidth - element.querySelector('summary > span').clientWidth,
        };
      });
      assert.equal(geometry.pageOverflow, 0);
      assert.equal(geometry.barOverflow, 0);
      assert.equal(geometry.modelOverflow, 0);
      assert.ok(geometry.send.left >= geometry.bar.left && geometry.send.right <= geometry.bar.right);
      assert.ok(geometry.context.right <= geometry.send.left);
      assert.ok(geometry.left.right <= geometry.context.left);
      if (width < 760) {
        assert.equal(geometry.rows.split(' ').length, 2);
        assert.ok(geometry.model.bottom <= geometry.context.top);
        assert.ok(geometry.context.top < geometry.send.bottom && geometry.context.bottom > geometry.send.top);
        assert.ok(Math.abs((geometry.context.top + geometry.context.bottom - geometry.send.top - geometry.send.bottom) / 2) < 1);
      }
      assert.equal(await ring.locator('svg').count(), unknown ? 0 : 1);
      assert.equal(await page.getByRole('button', { name: 'Stop', exact: true }).count(), 1);
      assert.deepEqual(errors, []);
      if (width < 760) await page.screenshot({ path: `${proof}/phone-${width}-context-${unknown ? 'unknown' : 'circle'}.png` });
      results.push({ width, unknownWindow: unknown, longModel: model, ...geometry, pageErrors: [...errors] });
    }
  }
  await writeFile(`${proof}/context-bar-checks.json`, JSON.stringify(results, null, 2) + '\n');
  console.log(JSON.stringify(results));
} finally {
  await context?.unrouteAll({ behavior: 'ignoreErrors' });
  await browser.close();
}
