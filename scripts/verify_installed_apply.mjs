// Drive the real product and worker on the disposable installed-layout service.
import { readFile, writeFile, mkdir } from 'node:fs/promises';
import { createRequire } from 'node:module';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
import assert from 'node:assert/strict';
const fixture = JSON.parse(await readFile('.agent_control/installed-apply-fixture.json', 'utf8'));
const baselineOnly = process.argv.includes('--baseline-only');
if (baselineOnly) fixture.port += 1;
assert.notEqual(fixture.port, 47881);
const require = createRequire(path.join(fixture.tree, 'package.json'));
const playwright = await import(pathToFileURL(require.resolve('playwright')).href);
const chromium = playwright.chromium || playwright.default.chromium;
const proof = 'docs/proof/installed-apply-update';
await mkdir(proof, { recursive: true });
const origin = `http://127.0.0.1:${fixture.port}`;
const browser = await chromium.launch({ headless: true, channel: 'chrome' });
const buttonOnly = process.argv.includes('--button-only');
const receipt = buttonOnly || baselineOnly ? JSON.parse(await readFile(`${proof}/journey.json`, 'utf8'))
  : { port: fixture.port, screenshots: [], operations: [] };
let context;
let page;
try {
  context = await browser.newContext({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block', reducedMotion: 'reduce' });
  page = await context.newPage();
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  assert.ok((await context.request.post(`${origin}/api/auth/local-session`, { data: {}, headers: { Origin: origin } })).ok());
  const call = async (command, payload = {}) => {
    const response = await context.request.post(`${origin}/api/backend`, { data: { command, payload } });
    const body = await response.json();
    assert.ok(response.ok() && body.ok !== false, body.error || command);
    return body.data ?? body;
  };
  const shot = async name => {
    for (const [device, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
      await page.setViewportSize({ width, height });
      await page.goto(`${origin}/control`);
      await page.locator('.nx-root').waitFor();
      if (await page.locator('.nx-onb-scrim').isVisible()) await page.keyboard.press('Escape');
      await page.getByRole('button', { name: 'Settings', exact: true }).first().click();
      await page.getByRole('button', { name: 'Updates and help', exact: true }).click();
      await page.locator('#nx-set-sec-updates').waitFor();
      await page.locator('#nx-set-sec-updates').scrollIntoViewIfNeeded();
      await page.waitForFunction(() => {
        const pending = document.querySelector('.nx-apply-pending');
        return pending && !pending.textContent.startsWith('Comparing');
      }, null, { timeout: 45000 });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      await page.screenshot({ path: `${proof}/${device}-${name}.png` });
      if (!receipt.screenshots.includes(`${device}-${name}.png`)) receipt.screenshots.push(`${device}-${name}.png`);
    }
  };
  const waitJob = async previousStartedAt => {
    const deadline = Date.now() + 300000;
    while (Date.now() < deadline) {
      const status = await call('neyvia_update_apply_status_command');
      if (status.job?.startedAt > previousStartedAt && ['done', 'failed'].includes(status.job?.stage)) return status.job;
      await page.waitForTimeout(750);
    }
    throw new Error('The disposable update did not finish within five minutes.');
  };
  if (baselineOnly) {
    let status;
    const deadline = Date.now() + 45000;
    do {
      status = await call('neyvia_update_apply_status_command');
      if (!status.pending?.comparing) break;
      await page.waitForTimeout(500);
    } while (Date.now() < deadline);
    assert.match(status.pending.error, /git ls-files|exit status 128/);
    await call('onboarding_save_command', { dismissed: true });
    await shot('installed-before');
    receipt.installedBaseline = { port: fixture.port, error: status.pending.error, writes: 'Disposable state only. Installed code and interface are read only.' };
    await writeFile(`${proof}/journey.json`, JSON.stringify(receipt, null, 2) + '\n');
    console.log(JSON.stringify(receipt.installedBaseline));
  } else {
    const initial = await call('proof_update_value');
    if (buttonOnly) {
      assert.equal(initial.pid, receipt.initialPid);
      await shot('rolled-back');
      await writeFile(path.join(fixture.tree, 'src/grant_agent/update_fixture_value.py'), "def value():\n    return 'after'\n");
      const component = path.join(fixture.tree, 'web/src/neyvia/next/NxApplyUpdate.jsx');
      const current = await readFile(component, 'utf8');
      await writeFile(component, current.replace('The interface update is live.', 'This update came from the Settings button.'));
      await page.setViewportSize({ width: 1440, height: 900 });
      // Refresh the real Settings view and wait for its file comparison to catch
      // up. The button is the product's own command path, without DOM changes.
      await page.reload();
      await page.getByRole('button', { name: 'Settings', exact: true }).first().click();
      await page.getByRole('button', { name: 'Updates', exact: true }).click();
      const previous = (await call('neyvia_update_apply_status_command')).job.startedAt;
      await page.getByRole('button', { name: 'Apply update', exact: true }).click({ timeout: 45000 });
      const job = await waitJob(previous);
      assert.equal(job.stage, 'done', job.error);
      assert.deepEqual(await call('proof_update_value'), { value: 'after', pid: initial.pid });
      assert.ok(job.how.includes('new interface served'));
      await shot('button-applied');
      await page.getByText('This update came from the Settings button.', { exact: false }).waitFor({ state: 'attached' });
      receipt.operations.push({ kind: 'settings-button', stage: job.stage, seconds: job.totalSeconds, how: job.how, samePid: true });
      assert.deepEqual(errors, []);
      await writeFile(`${proof}/journey.json`, JSON.stringify(receipt, null, 2) + '\n');
      console.log(JSON.stringify(receipt));
    } else {
      receipt.initialPid = initial.pid;
      const firstStatus = await call('neyvia_update_apply_status_command');
      assert.ok(!firstStatus.pending?.error);
      await call('onboarding_save_command', { dismissed: true });
      await shot('before');
      receipt.sourceAfterSettings = await call('proof_update_source');
      console.log(JSON.stringify({ sourceAfterSettings: receipt.sourceAfterSettings }));
      // Change real product input in the scratch checkout, not rendered DOM.
      const component = path.join(fixture.tree, 'web/src/neyvia/next/NxApplyUpdate.jsx');
      const before = await readFile(component, 'utf8');
      await writeFile(component, before.replace('Apply update takes what you and your agents changed here.', 'Apply update takes what you and your agents changed here. The interface update is live.'));
      const webBefore = (await call('neyvia_update_apply_status_command')).job?.startedAt || 0;
      await call('neyvia_update_apply_command');
      const web = await waitJob(webBefore);
      assert.equal(web.stage, 'done', web.error);
      assert.ok(web.how.includes('new interface served'));
      assert.equal((await call('proof_update_value')).pid, initial.pid);
      await shot('interface-live');
      await page.getByText(/The interface update is live\./).waitFor({ state: 'attached' });
      receipt.operations.push({ kind: 'interface', stage: web.stage, how: web.how, seconds: web.totalSeconds, samePid: true });
      // This loaded module has no state or registration. The production reload
      // planner and importlib path must replace it inside the same process.
      const module = path.join(fixture.tree, 'src/grant_agent/update_fixture_value.py');
      await writeFile(module, "def value():\n    return 'after'\n");
      const serviceBefore = (await call('neyvia_update_apply_status_command')).job?.startedAt || 0;
      await call('neyvia_update_apply_command');
      const service = await waitJob(serviceBefore);
      assert.equal(service.stage, 'done', service.error);
      assert.deepEqual(await call('proof_update_value'), { value: 'after', pid: initial.pid });
      assert.ok(service.how.some(line => line.includes('reloaded') && line.includes('in place')));
      await shot('service-live');
      receipt.operations.push({ kind: 'service', stage: service.stage, how: service.how, seconds: service.totalSeconds, samePid: true });
      // The fixture's HTTP /control handler actually becomes blank on this value.
      // No checker is stubbed: the real browser check fails and reload rolls back.
      await writeFile(module, "def value():\n    return 'blank'\n");
      const failedBefore = (await call('neyvia_update_apply_status_command')).job?.startedAt || 0;
      await call('neyvia_update_apply_command');
      const failed = await waitJob(failedBefore);
      assert.equal(failed.stage, 'failed');
      assert.match(failed.error, /switched back/);
      assert.ok(failed.steps.some(step => step.stage === 'rolling_back'));
      assert.deepEqual(await call('proof_update_value'), { value: 'after', pid: initial.pid });
      await shot('rolled-back');
      receipt.operations.push({ kind: 'failed-check', stage: failed.stage, error: failed.error, seconds: failed.totalSeconds,
        samePid: true, restoredValue: 'after', rollbackObserved: true });
      assert.deepEqual(errors, []);
      receipt.pageErrors = errors;
      await writeFile(`${proof}/journey.json`, JSON.stringify(receipt, null, 2) + '\n');
      console.log(JSON.stringify(receipt));
    }
  }
} catch (error) {
  await page?.screenshot({ path: `${proof}/failed.png` }).catch(() => {});
  await writeFile(`${proof}/failed.txt`, (await page?.locator('body').innerText()) || '').catch(() => {});
  throw error;
} finally {
  await browser.close();
}
