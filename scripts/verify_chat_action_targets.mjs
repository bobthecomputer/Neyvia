// Exercise production row controls with disposable fixtures. No request reaches the service.
import { chromium } from 'playwright';
import assert from 'node:assert/strict';

const base = process.env.OVERVIEW_PROOF_URL || 'http://127.0.0.1:5194';
const browser = await chromium.launch({ headless: true });
try {
  for (const [name, width, height, touch] of [
    ['desktop', 1440, 900, false],
    ['phone', 390, 844, true],
    ['phone with pointer', 390, 844, false],
    ['touch laptop', 1440, 900, true],
  ]) {
    const context = await browser.newContext({ viewport: { width, height }, hasTouch: touch });
    await context.route('**/api/**', route => route.abort());
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(`${base}/control?ui=next&preview-control=1&fixtures=1&bus=off`);
    if (width < 760) await page.getByRole('navigation', { name: 'Main navigation' }).getByRole('button', { name: 'All chats', exact: true }).click();
    const row = page.locator('[data-session-id="s-hybrid"]').first();
    await row.scrollIntoViewIfNeeded();
    const image = row.getByRole('button', { name: /^Latest image from/ });
    const more = row.getByRole('button', { name: /^More for/ });
    // Wait for layout motion, then hit-test centres and all four inset corners.
    await page.waitForFunction(() => !document.getAnimations().some(a => a.playState === 'running' && a.effect?.getTiming().iterations !== Infinity));
    await page.mouse.move(width - 1, height - 1);
    for (const target of [image, more]) {
      const geometry = await target.evaluate(e => {
        const r = e.getBoundingClientRect();
        const points = [[r.width / 2, r.height / 2], [4, 4], [r.width - 4, 4], [4, r.height - 4], [r.width - 4, r.height - 4]];
        return { width: r.width, height: r.height, opacity: getComputedStyle(e).opacity,
          hits: points.map(([x, y]) => e.contains(document.elementFromPoint(r.x + x, r.y + y))) };
      });
      assert.ok(geometry.width >= (touch || width < 760 ? 44 : 28), `${name}: target width`);
      assert.ok(geometry.height >= (touch || width < 760 ? 44 : 28), `${name}: target height`);
      assert.ok(geometry.hits.every(Boolean), `${name}: another control intercepts a target`);
      assert.equal(geometry.opacity, '1');
    }
    const [imageBox, moreBox, chatBox] = await Promise.all([image.boundingBox(), more.boundingBox(), row.locator('.nx-row').boundingBox()]);
    assert.ok(imageBox.y + imageBox.height <= moreBox.y, `${name}: image and More overlap`);
    assert.ok(chatBox.x + chatBox.width <= imageBox.x, `${name}: chat covers its actions`);
    const time = row.locator('time');
    const before = await time.boundingBox();
    await more.hover();
    assert.equal(await time.evaluate(e => getComputedStyle(e).visibility), 'visible', `${name}: hover hides time`);
    assert.deepEqual(await time.boundingBox(), before, `${name}: hover moves time`);
    await more.focus();
    await page.keyboard.press('Enter');
    await page.getByRole('menuitem', { name: 'Pin', exact: true }).waitFor();
    await page.keyboard.press('Escape');
    assert.ok(await more.evaluate(e => e === document.activeElement), `${name}: menu returns focus`);
    await image.click();
    await page.getByRole('button', { name: 'Close image notice', exact: true }).waitFor();
    assert.equal(await page.getByRole('menuitem', { name: 'Pin', exact: true }).count(), 0, `${name}: image opens the menu`);
    await page.getByRole('button', { name: 'Close image notice', exact: true }).click();
    await more.click();
    await page.getByRole('menuitem', { name: 'Pin', exact: true }).waitFor();
    await page.keyboard.press('Escape');
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false, `${name}: overflow`);
    assert.deepEqual(errors, [], `${name}: page errors`);
    await context.close();
    console.log(`PASS: ${name}, distinct targets at centre and corners, visible More, retained time, keyboard and pointer menu, independent image notice, no overflow or page errors.`);
  }
} finally {
  await browser.close();
}
