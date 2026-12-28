// Built NxShell, production HTTP broker and adapter; gated fake Codex peer.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import { spawn, execFileSync } from 'node:child_process';
import { build } from 'vite';
import react from '@vitejs/plugin-react';
import { chromium } from 'playwright';

delete process.env.NEYVIA_UI_STATE_ROOT;
delete process.env.NEYVIA_UI_BACKEND_URL;
const repo = path.resolve(import.meta.dirname, '..');
const reserve = net.createServer();
await new Promise(resolve => reserve.listen(0, '127.0.0.1', resolve));
const port = reserve.address().port;
await new Promise(resolve => reserve.close(resolve));
assert.notEqual(port, 47881);
const base = `http://127.0.0.1:${port}`;
const parent = path.join(repo, '.agent_control/proofs'); fs.mkdirSync(parent, { recursive: true });
const root = fs.mkdtempSync(path.join(parent, 'steer-delivery-'));
// Its own Git boundary prevents this disposable project from inheriting the
// enclosing checkout's memory. Temp paths are hidden by the real chat list.
fs.mkdirSync(path.join(repo, '.agent_runs'), { recursive: true });
const workspaceRoot = fs.mkdtempSync(path.join(repo, '.agent_runs/steering-'));
const workspace = path.join(workspaceRoot, 'Neyvia-Dogfood'); fs.mkdirSync(workspace);
execFileSync('git', ['init', '--quiet', workspace]);
const failures = process.argv.includes('--steer-failures');
const buildRoot = path.join(repo, failures ? '.agent_control/steer-failures-build' : '.agent_control/steer-delivery-build'); fs.mkdirSync(buildRoot, { recursive: true });
const boundary = failures || process.argv.includes('--steer-boundary');
const baseline = boundary && process.argv.includes('--baseline');
const baselineRef = 'a6a8bab97'; // Main at the start of the #204 follow-up.
const followups = boundary || process.argv.includes('--phone-followups');
const proof = path.join(repo, failures ? 'docs/proof/steer-failures' : boundary ? 'docs/proof/steer-boundary' + (process.argv.includes('--baseline') ? '/before' : '') : followups ? 'docs/proof/phone-followups/steering' : 'docs/proof/steer-delivery'); fs.mkdirSync(proof, { recursive: true });
const pixel = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=';
fs.writeFileSync(path.join(root, 'reference.png'), Buffer.from(pixel, 'base64'));
fs.writeFileSync(path.join(root, 'world.json'), JSON.stringify({ threads: ['desktop', 'phone'].map(name => ({
  id: 'steer-' + name, name: `Layout check ${name} · Sample chat`, cwd: workspace,
  status: { type: 'idle' }, source: 'vscode', createdAt: 1793275200, updatedAt: 1793275200,
})), config: { model: 'fake-model', model_reasoning_effort: 'medium' }, models: [{
  id: 'fake-model', model: 'fake-model', displayName: 'Codex test peer', hidden: false, isDefault: true, inputModalities: ['text', 'image'],
  supportedReasoningEfforts: [{ reasoningEffort: 'medium', description: 'Medium' }], defaultReasoningEffort: 'medium',
}] }));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(fn, timeout = 45000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) { const value = await fn(); if (value) return value; await pause(100); }
  throw Error('Steering proof deadline exceeded');
}
const receipt = { checks: [], measurements: [], screenshots: [] };
async function watchAcknowledgement(page) {
  await page.evaluate(() => {
    const previous = document.querySelector('.nx-runstrip time')?.dateTime;
    const clock = window.__steerProofClock = { clicked: null, received: null };
    const observer = new MutationObserver(() => {
      const current = document.querySelector('.nx-runstrip time')?.dateTime;
      if (clock.clicked !== null && current && current !== previous) {
        clock.received = performance.now(); observer.disconnect();
      }
    });
    observer.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ['datetime'] });
    document.addEventListener('click', event => {
      if (event.target.closest('button')?.getAttribute('aria-label') === 'Steer') clock.clicked = performance.now();
    }, { capture: true, once: true });
  });
}
let backend, browser, lastPage;
async function stopBackend() {
  const child = backend; backend = null;
  if (child && child.exitCode === null && child.signalCode === null) {
    const exited = new Promise(resolve => child.once('exit', resolve));
    child.kill(); await exited;
  }
}
try {
  fs.writeFileSync(path.join(buildRoot, 'index.html'), '<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Neyvia</title></head><body style="margin:0"><div id="root"></div><script type="module" src="/entry.jsx"></script></body></html>');
  fs.writeFileSync(path.join(buildRoot, 'entry.jsx'), `import React from 'react';import {createRoot} from 'react-dom/client';import {NxShell} from '${path.join(repo, 'web/src/neyvia/next/NxShell.jsx').replaceAll('\\', '/')}';createRoot(document.getElementById('root')).render(<NxShell/>);`);
  const baselineControl = path.join(buildRoot, 'baselineTurnControl.js');
  if (baseline) fs.writeFileSync(baselineControl, execFileSync('git', ['show', `${baselineRef}:web/src/neyvia/next/nxTurnControl.js`], { cwd: repo }));
  if (!process.argv.includes('--reuse-build') || baseline) await build({ configFile: false, logLevel: 'error', root: buildRoot, plugins: [react(), ...(baseline ? [{
    name: 'original-steer-boundary', enforce: 'pre',
    resolveId(source, importer) { if (source === './nxTurnControl.js' && importer?.endsWith('/nxStore.js')) return baselineControl; },
  }] : [])],
    cacheDir: path.join(buildRoot, 'cache'), build: { outDir: path.join(buildRoot, 'dist'), emptyOutDir: true, target: 'esnext' } });
  const env = { ...process.env, PYTHONPATH: path.join(repo, 'src'), PYTHONUTF8: '1', NEYVIA_PROOF_CREDENTIAL_GUARD: '1',
    NEYVIA_TOOL_AUTO_UPDATE: '0', NEYVIA_COORDINATOR_AUTOSTART: '0', FLUXIO_WATCHDOG_AUTOSTART: '0',
    FLUXIO_LOCAL_SESSION_BOOTSTRAP: '1', NEYVIA_PC_SERVICE_PORT: String(port), NEYVIA_CONNECTED_SERVICE_PORT: String(port),
    NEYVIA_WEB_PORT: String(port), NEYVIA_PROOF_ALLOWED_PORTS: JSON.stringify([port]) };
  const log = fs.openSync(path.join(root, 'backend.log'), 'a');
  const python = process.env.NEYVIA_TEST_PYTHON || path.join(process.env.USERPROFILE, 'projects/Neyvia-Dogfood/.venv/Scripts/python.exe');
  backend = spawn(python, ['scripts/steer_delivery_service.py', '--root', root, '--build', path.join(buildRoot, 'dist'), '--port', String(port), ...(followups ? ['--timings'] : []), ...(failures ? ['--faults'] : [])],
    { cwd: repo, env, windowsHide: true, stdio: ['ignore', log, log] }); fs.closeSync(log);
  await until(async () => { if (backend.exitCode !== null) throw Error(fs.readFileSync(path.join(root, 'backend.log'), 'utf8').slice(-1600));
    try { return fs.existsSync(path.join(root, 'fixture.json')) && (await fetch(base + '/api/health', { signal: AbortSignal.timeout(2000) })).ok; } catch { return false; } }, 90000);
  const { sessions } = JSON.parse(fs.readFileSync(path.join(root, 'fixture.json')));
  const requests = () => fs.readFileSync(path.join(root, 'rpc.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
  const wire = method => requests().filter(r => r.method === method);
  browser = await chromium.launch({ headless: true });
  for (const [name, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    fs.rmSync(path.join(root, 'release-tool'), { force: true });
    const context = await browser.newContext({ viewport: { width, height }, isMobile: name === 'phone', hasTouch: name === 'phone', timezoneId: 'UTC', reducedMotion: 'reduce' });
    assert.equal((await context.request.post(base + '/api/auth/local-session', { data: {} })).status(), 200);
    const page = await context.newPage(), errors = [];
    const heldImprovements = [];
    let improvements = 0;
    if (followups) await context.route('**/api/backend', route => {
      const command = route.request().postDataJSON()?.command;
      if (command === 'prompt_amplify_command') {
        improvements++;
        if (improvements === 1 || failures) { heldImprovements.push(route); return; }
      }
      return route.continue();
    });
    lastPage = page;
    page.on('pageerror', error => errors.push(error.message));
    page.on('response', response => {
      const request = response.request();
      if (request.url().endsWith('/api/backend')) {
        const command = request.postDataJSON()?.command;
        if (/connected_session_(send|steer)_command/.test(command || ''))
          console.log(`${name}: ${command} HTTP ${response.status()}`);
      }
    });
    await page.goto(base, { waitUntil: 'domcontentloaded' });
    if (name === 'phone') {
      await page.getByRole('button', { name: 'Chats', exact: true }).click();
      await page.locator('.nx-side-section-head').filter({ hasText: 'Neyvia-Dogfood' }).click({ timeout: 120_000 });
      await page.locator(`[data-session-id="${sessions[name]}"] .nx-row`).click();
    } else {
      await page.getByText('Other chats', { exact: true }).click({ timeout: 120_000 });
      await page.getByRole('button', { name: new RegExp(`Layout check ${name}`) }).filter({ visible: true }).first().click();
    }
    const input = page.getByRole('textbox', { name: 'Message Codex', exact: true });
    const openingMessage = `GATED ${boundary ? 'SUGGEST ' : ''}Check the next tool step.`;
    await input.fill(openingMessage);
    const initialAdmission = failures ? null : page.waitForResponse(response => response.request().postData()?.includes('connected_session_send_command'), { timeout: 90000 });
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    if (followups) {
      await page.getByText('Improving your draft… Nothing sent', { exact: true }).waitFor();
      assert.equal(heldImprovements.length, 1);
      if (!failures) await page.getByRole('button', { name: 'Send as typed', exact: true }).click();
    }
    // Arrange the gated turn independently of the draft card in this focused
    // fault journey. The full journey above still tests Send as typed. Every
    // affected steer and the eventual next-turn Send use the real composer.
    const admitted = failures ? await context.request.post(base + '/api/backend', {
      headers: { Origin: base }, timeout: 120_000,
      data: { command: 'connected_session_send_command', payload: {
        id: sessions[name], message: openingMessage, requestId: `failure-setup-${name}`,
      } },
    }) : await initialAdmission;
    assert.equal(admitted.status(), 200, await admitted.text());
    await page.getByText('You can steer now', { exact: true }).waitFor();
    if (boundary && !failures) {
      const suggestions = page.getByRole('group', { name: 'Steer suggestions', exact: true });
      await suggestions.waitFor();
      await input.fill('A draft correction');
      assert.equal(await suggestions.count(), 0);
      await input.fill('');
      await suggestions.waitFor();
      if (name === 'phone') {
        const targets = await suggestions.locator('button').evaluateAll(buttons => buttons.map(button => ({ width: button.getBoundingClientRect().width, height: button.getBoundingClientRect().height })));
        assert.ok(targets.length > 0 && targets.every(box => box.width >= 44 && box.height >= 44));
      }
      receipt.checks.push(`${name}: suggestions appear only with an empty composer, return when cleared`);
    }
    // The focused failure journey uses one client. The full boundary journey
    // retains its independent second-client propagation check.
    const observer = followups && !failures ? await context.newPage() : null;
    if (observer) {
      await observer.goto(page.url(), { waitUntil: 'domcontentloaded' });
      await observer.getByText('You can steer now', { exact: true }).waitFor();
    }
    // Provider startup includes normal context preparation on a busy PC. This
    // wait precedes, and does not relax, the steer acknowledgement measurement.
    await until(() => wire('item-placeholder').length || wire('turn/start').some(r => r.params.threadId === 'steer-' + name), 120_000);
    await page.screenshot({ path: path.join(proof, `${name}-before.png`) });
    await page.locator('input[type=file]').first().setInputFiles(path.join(root, 'reference.png'));
    await input.fill('Use this reference at the next step.');
    if (followups) assert.equal(await page.getByRole('group', { name: 'Steer suggestions', exact: true }).count(), 0, 'Typed correction needs no disabled suggestions');
    const improvementsBeforeSteer = improvements;
    if (failures) fs.writeFileSync(path.join(root, 'fail-steer-snapshot'), 'fail once');
    const steerResponse = page.waitForResponse(response => response.request().postData()?.includes('connected_session_steer_command'));
    // Measure the person's click and rendered receipt, not Playwright's time
    // locating the button and waiting for its actionability on a busy machine.
    if (boundary && !process.argv.includes('--baseline')) await watchAcknowledgement(page);
    else await page.evaluate(() => {
      const clock = window.__steerProofClock = { clicked: null, received: null };
      const observer = new MutationObserver(() => {
        if (clock.clicked !== null && /Steer delivered at/.test(document.body.innerText)) {
          clock.received = performance.now();
          observer.disconnect();
        }
      });
      observer.observe(document.body, { childList: true, subtree: true, characterData: true });
      document.addEventListener('click', event => {
        const button = event.target.closest('button');
        if (button?.getAttribute('aria-label') === 'Steer') clock.clicked = performance.now();
      }, { capture: true, once: true });
    });
    const started = performance.now();
    await page.getByRole('button', { name: 'Steer', exact: true }).click();
    const response = await steerResponse;
    const responseMs = Math.round(performance.now() - started);
    await page.getByText(/Steer delivered at/).waitFor({ timeout: 10000 });
    const automationElapsed = Math.round(performance.now() - started);
    const renderedClock = await page.evaluate(() => window.__steerProofClock);
    assert.ok(renderedClock.clicked !== null && renderedClock.received !== null, 'Click and rendered acknowledgement must both be observed');
    const elapsed = Math.round(renderedClock.received - renderedClock.clicked);
    const rewriteRequestsDuringSteer = improvements - improvementsBeforeSteer;
    const networkTiming = response.request().timing();
    if (followups) {
      assert.equal(response.status(), 200);
      if (failures) {
        const body = await response.json();
        assert.equal(body.data.lastSteer.delivery, 'accepted');
        assert.equal(body.data.lastSteer.persistence, 'failed');
        await page.getByText(/Steer delivered at.*Receipt could not be saved/).waitFor();
        receipt.checks.push(`${name}: post-delivery write failure returns HTTP 200 and the same save warning in the strip`);
      }
      assert.equal(improvements, improvementsBeforeSteer, 'Steering must never request a rewrite');
      // The fault journey verifies delivery truth under failed local writes,
      // not provider latency. Preserve measured timing without treating a
      // delayed fixture RPC as a failed delivery-consistency assertion.
      if (!baseline && !failures) assert.ok(elapsed < 3000, `Steer acknowledgement took ${elapsed} ms`);
      assert.equal(await page.getByText('Improving your draft… Nothing sent', { exact: true }).count(), 0);
      for (const route of heldImprovements) await route.abort().catch(() => {});
      if (observer) {
        await observer.getByText(/Steer delivered at/).waitFor();
        receipt.checks.push(`${name}: a second open client receives the confirmed delivery event`);
        await observer.close();
      }
    }
    const steers = wire('turn/steer').filter(r => r.params.threadId === 'steer-' + name);
    assert.equal(steers.length, 1);
    assert.equal(steers[0].params.input.at(-1).url, `data:image/png;base64,${pixel}`);
    assert.equal(wire('turn/start').filter(r => r.params.threadId === 'steer-' + name).length, 1);
    assert.ok(!fs.existsSync(path.join(root, 'release-tool')));
    await until(() => page.locator('.nx-msg-user img').evaluateAll(images => images.some(img => img.complete && img.naturalWidth > 0)));
    assert.equal(await page.locator('.nx-msg-user').getByText('Use this reference at the next step.', {exact:true}).count(), 1);
    if (followups) {
      const delivery = await page.getByText(/Steer delivered at/).innerText();
      await page.reload();
      await page.getByText(delivery, { exact: true }).waitFor();
      await page.locator('.nx-msg-user').getByText('Use this reference at the next step.', { exact: true }).waitFor();
      assert.equal(await page.locator('.nx-msg-user').getByText('Use this reference at the next step.', { exact: true }).count(), 1);
      receipt.checks.push(`${name}: confirmed delivery and one correction survive a page reload`);
    }
    await page.screenshot({ path: path.join(proof, `${name}-mid-turn.png`) });
    await page.locator('.nx-thread').evaluate(element => { element.scrollTop = element.scrollHeight; });
    // Keep the phone's existing turn gated for the refused-steer journey.
    // It needs no unrelated new-turn/draft-improvement setup in between.
    if (!failures || name !== 'phone') {
      fs.writeFileSync(path.join(root, 'release-tool'), 'release');
      await page.locator('.nx-msg-assistant').getByText('Correction and image received at the next tool step.', { exact: true }).first().waitFor();
      await until(async () => !await page.getByText('You can steer now', { exact: true }).count() && !await page.getByText(/Steer delivered at/).count());
      await until(() => page.locator('.nx-thread').evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight < 3));
    }
    if (!failures) {
    await page.locator('input[type=file]').first().setInputFiles(path.join(root, 'reference.png'));
    await input.fill('Check this PNG between turns.');
    const startsBeforeSend = wire('turn/start').filter(row => row.params.threadId === 'steer-' + name).length;
    await page.getByRole('button', { name: 'Send', exact: true }).click();
    // Admission precedes provider startup (memory/bridge preparation can be
    // slow on a busy PC). Start the reply wait after the provider sees the turn;
    // this does not enlarge the separate click-to-steer acknowledgement budget.
    await until(() => wire('turn/start').filter(row => row.params.threadId === 'steer-' + name).length > startsBeforeSend, 90000);
    await page.locator('.nx-msg-assistant').getByText('Hello from the fake.', { exact: true }).first().waitFor();
    if (followups) {
      const calls = requests().filter(row => row.params?.threadId === 'steer-' + name);
      const starts = calls.flatMap((row, index) => row.method === 'turn/start' ? [index] : []);
      const unsubscribe = calls.findIndex(row => row.method === 'thread/unsubscribe');
      assert.ok(starts.length === 2 && unsubscribe > starts[0] && unsubscribe < starts[1], 'Old subscription must close before the next turn can start');
      receipt.checks.push(`${name}: immediate next reply starts after the old subscription closes`);
    }
    await until(async () => await page.locator('.nx-runstrip').count() === 0);
    await until(() => page.locator('.nx-thread').evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight < 3));
    if (name === 'phone') {
      // Stress late layout growth independently of message metadata. This
      // temporary spacer is removed before any product screenshot is taken.
      await page.locator('.nx-thread-col').evaluate(element => {
        const spacer = document.createElement('div'); spacer.dataset.scrollProof = 'true'; spacer.style.height = '900px'; element.append(spacer);
      });
      await until(() => page.locator('.nx-thread').evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight < 3));
      for (const input of ['wheel', 'touch', 'keyboard']) {
        const beforeLayout = await page.locator('.nx-thread').evaluate((element, input) => {
          const top = element.scrollTop;
          if (input === 'wheel') element.dispatchEvent(new WheelEvent('wheel', { deltaY: -300, bubbles: true }));
          else if (input === 'keyboard') element.dispatchEvent(new KeyboardEvent('keydown', { key: 'PageUp', bubbles: true }));
          else {
            for (const [type, y] of [['touchstart', 300], ['touchmove', 340]]) {
              const event = new Event(type, { bubbles: true });
              Object.defineProperty(event, 'touches', { value: [{ clientY: y }] });
              element.dispatchEvent(event);
            }
          }
          const spacer = element.querySelector('[data-scroll-proof]');
          spacer.style.height = `${parseFloat(spacer.style.height) + 120}px`;
          return top;
        }, input);
        await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
        assert.ok(Math.abs(await page.locator('.nx-thread').evaluate(element => element.scrollTop) - beforeLayout) < 3, `${input} intent must release the pin before layout`);
        await page.locator('.nx-thread').evaluate(element => {
          element.dispatchEvent(new WheelEvent('wheel', { deltaY: 300, bubbles: true }));
          element.scrollTop = element.scrollHeight;
        });
        await until(() => page.locator('.nx-thread').evaluate(element => element.scrollHeight - element.scrollTop - element.clientHeight < 3));
      }
      const readingTop = await page.locator('.nx-thread').evaluate(element => {
        const target = element.scrollTop - 300;
        element.dispatchEvent(new WheelEvent('wheel', { deltaY: -300, bubbles: true }));
        const spacer = element.querySelector('[data-scroll-proof]');
        spacer.style.height = `${parseFloat(spacer.style.height) + 300}px`;
        element.scrollTop = target;
        return target;
      });
      await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
      assert.ok(Math.abs(await page.locator('.nx-thread').evaluate(element => element.scrollTop) - readingTop) < 3, 'Late layout must not pull a reader down');
      await page.locator('[data-scroll-proof]').evaluate(element => element.remove());
      await page.locator('.nx-thread').evaluate(element => { element.scrollTop = element.scrollHeight; });
      receipt.checks.push('Phone live replies stay pinned; delayed layout growth follows only while at bottom and preserves a reader scrolled up');
    }
    assert.equal(wire('turn/start').filter(r => r.params.threadId === 'steer-' + name).at(-1).params.input.find(part => part.type === 'image').url, `data:image/png;base64,${pixel}`);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    assert.deepEqual(errors, []);
    await page.screenshot({ path: path.join(proof, `${name}-between-turns.png`) });
    receipt.measurements.push({ viewport: `${width}x${height}`, clickToAcknowledgementMs: elapsed, playwrightClickToAcknowledgementMs: automationElapsed, playwrightClickToHttpResponseMs: responseMs, networkTiming, steerBeforeToolRelease: true, ...(followups ? { rewriteRequestsDuringSteer, rewriteRequestsForFollowingTurn: improvements - improvementsBeforeSteer - rewriteRequestsDuringSteer } : {}) });
    receipt.screenshots.push(...['before', 'mid-turn', 'between-turns'].map(suffix => `${name}-${suffix}.png`));
    } else {
      receipt.measurements.push({ viewport: `${width}x${height}`, clickToAcknowledgementMs: elapsed, httpResponseMs: responseMs, delivery: 'accepted', persistence: 'failed' });
      receipt.screenshots.push(`${name}-before.png`, `${name}-mid-turn.png`);
    }
    if (boundary && !failures) {
      fs.rmSync(path.join(root, 'release-tool'), { force: true });
      const priorStarts = wire('turn/start').filter(r => r.params.threadId === 'steer-' + name).length;
      await input.fill('GATED Check the turn boundary.');
      const admission = page.waitForResponse(response => response.request().postData()?.includes('connected_session_send_command'));
      await page.getByRole('button', { name: 'Send', exact: true }).click();
      assert.equal((await admission).status(), 200);
      await until(() => wire('turn/start').filter(r => r.params.threadId === 'steer-' + name).length === priorStarts + 1);
      await page.getByText('You can steer now', { exact: true }).waitFor();
      if (!process.argv.includes('--baseline') && !failures) {
        const trials = [];
        for (let trial = 1; trial <= 2; trial++) {
          await input.fill(`Also check the edge case ${trial}.`);
          await watchAcknowledgement(page);
          const reply = page.waitForResponse(response => response.request().postData()?.includes('connected_session_steer_command'));
          await page.getByRole('button', { name: 'Steer', exact: true }).click();
          assert.equal((await reply).status(), 200);
          await until(() => page.evaluate(() => window.__steerProofClock.received !== null));
          const clock = await page.evaluate(() => window.__steerProofClock);
          trials.push(Math.round(clock.received - clock.clicked));
        }
        console.log(`${name}: actual click-to-render trials ${[elapsed, ...trials].join(', ')} ms`);
        receipt.measurements.push({ viewport: `${width}x${height}`, repeatClickToAcknowledgementMs: trials });
        const budget = name === 'phone' ? 1200 : 3000;
        assert.ok([elapsed, ...trials].every(ms => ms < budget), `${name} acknowledgement budget exceeded: ${[elapsed, ...trials]} ms`);
      }
      if (name === 'desktop') {
        fs.writeFileSync(path.join(root, 'release-tool'), 'release');
        await until(async () => await page.locator('.nx-runstrip').count() === 0);
      }
    }
    if (boundary && name === 'phone') {
      const deep = await context.newPage(); lastPage = deep;
      deep.on('pageerror', error => errors.push(error.message));
      await deep.goto(page.url(), { waitUntil: 'domcontentloaded' });
      await deep.locator('.nx-runstrip').waitFor();
      await deep.locator('input[type=file]').first().setInputFiles(path.join(root, 'reference.png'));
      await deep.getByRole('textbox', { name: 'Message Codex', exact: true }).fill('Keep this correction across the turn boundary.');
      const beforeCount = wire('turn/start').filter(r => r.params.threadId === 'steer-phone').length;
      let refused;
      await deep.route('**/api/backend', async route => {
        if (route.request().postDataJSON()?.command === 'connected_session_steer_command') {
          if (failures) fs.writeFileSync(path.join(root, 'refuse-next-steer'), 'end this turn');
          else {
            fs.writeFileSync(path.join(root, 'release-tool'), 'release');
            await until(() => wire('thread/unsubscribe').filter(r => r.params.threadId === 'steer-phone').length >= beforeCount);
            // Wait for the provider's terminal event as well as unsubscribe.
            await until(async () => await page.locator('.nx-runstrip').count() === 0);
          }
          const result = await route.fetch();
          refused = await result.json();
          await route.fulfill({ response: result });
        } else await route.fallback();
      });
      const rewrites = improvements;
      await deep.getByRole('button', { name: 'Steer', exact: true }).click();
      await until(() => refused);
      if (process.argv.includes('--baseline')) {
        assert.equal(refused.code, 'run_not_active');
        await deep.getByText(/not (?:active|running) any more/).first().waitFor();
        await deep.screenshot({ path: path.join(proof, 'phone-boundary.png') });
        assert.equal(await deep.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
        receipt.boundary = { response: refused, newTurns: wire('turn/start').filter(r => r.params.threadId === 'steer-phone').length - beforeCount };
        assert.equal(receipt.boundary.newTurns, 0);
      } else {
        await until(() => wire('turn/start').filter(r => r.params.threadId === 'steer-phone').length === beforeCount + 1, 120_000);
        await until(async () => await deep.locator('.nx-msg-assistant').getByText('Hello from the fake.', { exact: true }).count() === (failures ? 1 : 2));
        await until(async () => await deep.locator('.nx-runstrip').count() === 0);
        const next = wire('turn/start').filter(r => r.params.threadId === 'steer-phone').at(-1);
        assert.equal(next.params.input.find(part => part.type === 'image').url, `data:image/png;base64,${pixel}`);
        assert.equal(await deep.locator('.nx-msg-user').getByText('Keep this correction across the turn boundary.', { exact: true }).count(), 1);
        assert.equal(improvements, rewrites, 'Boundary handoff must also bypass draft improvement');
        assert.equal(await deep.getByText(/not (?:active|running) any more/).count(), 0);
        assert.equal(await deep.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
        await deep.screenshot({ path: path.join(proof, 'phone-boundary.png') });
        await deep.getByRole('button', { name: /^Back to / }).first().click();
        await deep.getByRole('navigation', { name: 'Main navigation', exact: true }).waitFor();
        receipt.boundary = { refusedRunCode: refused.code, newTurns: 1, pngPreserved: true, correctionBubbles: 1, rewrites: improvements - rewrites };
        if (failures) {
          assert.ok(!fs.existsSync(path.join(root, 'refuse-next-steer')));
          assert.equal(wire('turn/steer').filter(r => r.params.threadId === 'steer-phone').length, 2);
          receipt.checks.push('Codex explicit no-active-turn refusal, while broker was active, hands off once after natural completion');
        }
      }
      receipt.screenshots.push('phone-boundary.png');
      await deep.close(); lastPage = page;
    }
    if (failures) {
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
      assert.deepEqual(errors, []);
    }
    if (boundary && !process.argv.includes('--baseline')) {
      // Keep the old cookie to prove server revocation, not just cookie clearing.
      const cookies = await context.cookies(base);
      assert.equal((await context.request.post(base + '/api/auth/logout', { data: {} })).status(), 200);
      await context.addCookies(cookies);
      const revoked = await context.request.post(base + '/api/backend', { data: { command: 'connected_sessions_list_command', payload: {} } });
      assert.equal(revoked.status(), 401, 'The next request must recheck the now-revoked session');
      receipt.checks.push(`${name}: reusing a revoked cookie fails on the next request`);
    }
    await context.close();
  }
  receipt.checks.push('PNG preserved in turn/steer before tool release, one turn only', 'PNG preserved in following turn/start', 'No page errors or horizontal overflow');
  if (followups) receipt.checks.push('An unresolved draft improvement never holds a steer; no rewrite requested while steering');
  if (followups && !failures) receipt.checks.push('Upward scroll and new content in the same frame preserve the reading position');
  if (boundary && !baseline && !failures) receipt.checks.push('Three phone click-to-render acknowledgements within 1.2 seconds, desktop within 3 seconds; phone suggestions have 44 px targets');
  if (followups) receipt.backendTimings = fs.readFileSync(path.join(root, 'steer-timings.jsonl'), 'utf8').trim().split('\n').map(JSON.parse);
  if (baseline) receipt.baseline = { steerControl: baselineRef, note: 'Original main steer helper, current backend; proves the inactive-turn rejection, not a main backend timing comparison.' };
  if (boundary && !process.argv.includes('--baseline')) {
    await browser.close(); browser = null;
    await stopBackend();
    // Read committed receipts after abrupt process exit, not from broker memory.
    const { DatabaseSync } = await import('node:sqlite');
    const db = new DatabaseSync(path.join(root, '.agent_control/connected_message_authors.sqlite3'), { readOnly: true });
    try {
      assert.equal(db.prepare('PRAGMA integrity_check').get().integrity_check, 'ok');
      const accepted = db.prepare('SELECT author, sender_identity, sender_channel, delivered FROM authors WHERE delivered IS NOT NULL').all();
      assert.equal(accepted.length, failures ? 2 : 6);
      assert.ok(accepted.every(row => row.author === 'person' && row.sender_identity && row.sender_channel === 'session' && row.delivered > 0));
      receipt.checks.push(`${failures ? 'Two' : 'Six'} provider acknowledgements and their authenticated authors survive abrupt backend exit in the receipt database`);
    } finally { db.close(); }
  }
  fs.writeFileSync(path.join(proof, 'receipt.json'), JSON.stringify(receipt, null, 2) + '\n');
  console.log(JSON.stringify(receipt));
} catch (error) {
  if (lastPage && !lastPage.isClosed()) {
    console.log('Thread geometry:', await lastPage.locator('.nx-thread').evaluate(element => ({ top: element.scrollTop, height: element.scrollHeight, viewport: element.clientHeight })).catch(() => null));
    await lastPage.screenshot({ path: path.join(root, 'failure.png') });
    console.log((await lastPage.locator('body').innerText()).slice(-2400));
  }
  throw error;
} finally {
  await browser?.close();
  await stopBackend();
  console.log('Disposable state: ' + root);
}
