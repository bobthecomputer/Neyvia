// Production UI and HTTP backend, isolated from the installed app and its bus.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import { spawn } from 'node:child_process';
import { createHash } from 'node:crypto';
import { build } from 'vite';
import { chromium } from 'playwright';

delete process.env.NEYVIA_UI_STATE_ROOT;
delete process.env.NEYVIA_UI_BACKEND_URL;
const repo = path.resolve(import.meta.dirname, '..');
const baseline = process.argv.includes('--baseline');
const retryFailures = process.argv.includes('--retry-failures');
const port = Number(process.env.PANE_PROOF_PORT || 48779);
assert.ok(port > 1024 && ![47880, 47881].includes(port));
await new Promise((resolve, reject) => {
  const probe = net.createServer(); probe.once('error', reject);
  probe.listen(port, '127.0.0.1', () => probe.close(resolve));
});
const base = `http://127.0.0.1:${port}`;
const local = path.join(repo, '.agent_control/proofs'); fs.mkdirSync(local, { recursive: true });
const root = fs.mkdtempSync(path.join(local, 'pane-attach-'));
const staticRoot = process.env.PANE_PROOF_STATIC_ROOT || path.join(root, 'built-ui');
const proof = retryFailures ? path.join(repo, 'docs/proof/pane-retry-bounds/browser')
  : path.join(repo, 'docs/proof/pane-attachment', baseline ? 'baseline' : 'fixed');
fs.mkdirSync(proof, { recursive: true });
const receipt = { baseline, origin: base, checks: [], screenshots: [] };
receipt.sources = Object.fromEntries(['web/src/neyvia/next/nxBus.js', 'src/grant_agent/ui_command_bus.py',
  'src/grant_agent/neyvia_ui_api.py', 'src/grant_agent/cl/renderer_effects.py'].map(file =>
  [file, createHash('sha256').update(fs.readFileSync(path.join(repo, file))).digest('hex')]));
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const until = async (fn, ms = 25000) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { const value = await fn(); if (value) return value; await pause(150); }
  throw Error('Pane attachment deadline exceeded');
};
let backend, browser, context, page, cookie = '';
async function json(route, body, allowFailure = false) {
  const response = await fetch(base + route, { method: body ? 'POST' : 'GET',
    headers: { 'Content-Type': 'application/json', Cookie: cookie },
    body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(45000) });
  const data = await response.json();
  assert.ok(allowFailure || response.ok && data.ok !== false, `${route}: ${JSON.stringify(data)}`);
  return data.data ?? data;
}
async function tool(name, args = {}) {
  const data = await json('/api/ui/tools/call', { tool: `neyvia.${name}`, arguments: args, _expectedStateRoot: root });
  return data.result ?? data;
}
const observed = id => tool('pane.observe', { eventId: String(id) });
async function show(kind, target) {
  const before = (await json('/api/ui/events?poll=1&cursor=0')).events.findLast(row => row.action === 'pane.show')?.id;
  // Each call here is a deliberate new intent (including reopening a closed or
  // repaired file). Use the CL action with its host-generated identity, rather
  // than resuming the named procedure's earlier pending attempt for this path.
  // Without a renderer the mounting goal must fail; never fabricate its ACK.
  const command = await json('/api/ui/tools/call', { tool: 'neyvia.cl', arguments: { lines:
    `G: pane.observe().mounted == True and pane.observe().visible == True\npane.show(kind=${JSON.stringify(kind)}, target=${JSON.stringify(target)})\ndone()` }, _expectedStateRoot: root }, true);
  const { events } = await json('/api/ui/events?poll=1&cursor=0');
  const event = events.findLast(row => row.action === 'pane.show');
  assert.notEqual(event?.id, before, `No new pane event: ${JSON.stringify(command)}`);
  assert.equal(event?.payload?.target, target);
  return { event, command };
}
async function ready() {
  await page.goto(base + '/control', { waitUntil: 'domcontentloaded' });
  await page.locator('.nx-root').waitFor({ timeout: 45000 });
  const skip = page.getByRole('button', { name: 'Skip setup', exact: true });
  await skip.waitFor({ state: 'visible', timeout: 10000 }).catch(() => {});
  if (await skip.isVisible()) { await skip.click(); await skip.waitFor({ state: 'hidden' }); }
  await until(async () => (await json('/api/ui/state'))['renderer:shell']?.dom?.mounted);
}
async function shot(name) {
  const file = `${name}.png`;
  const issues = await page.evaluate(() => {
    const visible = node => node.getClientRects().length && getComputedStyle(node).visibility !== 'hidden';
    const name = node => node.getAttribute('aria-label') || node.getAttribute('title') || node.textContent?.trim() ||
      (node.getAttribute('aria-labelledby') || '').split(/\s+/).map(id => document.getElementById(id)?.textContent?.trim()).filter(Boolean).join(' ');
    return [
      ...[...document.querySelectorAll('button')].filter(node => visible(node) && !name(node)).map(() => 'Unnamed visible button'),
      ...[...document.querySelectorAll('img')].filter(node => visible(node) && !node.hasAttribute('alt')).map(() => 'Image missing alt'),
      ...(document.documentElement.scrollWidth > innerWidth ? ['Document overflows viewport'] : []),
    ];
  });
  assert.deepEqual(issues, [], `${name}: page check`);
  (receipt.pageChecks ||= []).push({ screen: name, issues });
  await page.screenshot({ path: path.join(proof, file) }); receipt.screenshots.push(file);
}
try {
  if (!process.env.PANE_PROOF_STATIC_ROOT) await build({ configFile: path.join(repo, 'vite.config.mjs'), logLevel: 'error',
    build: { outDir: staticRoot, emptyOutDir: true } });
  const env = { ...process.env, PYTHONUTF8: '1', PYTHONPATH: path.join(repo, 'src'),
    NEYVIA_PROOF_CREDENTIAL_GUARD: '1', NEYVIA_TOOL_AUTO_UPDATE: '0',
    NEYVIA_COORDINATOR_AUTOSTART: '0', FLUXIO_WATCHDOG_AUTOSTART: '0', NEYVIA_LAYA_AUTOSTART: '0',
    NEYVIA_NO_COMPONENT_SYNC: '1', NEYVIA_NO_NETWORK_JOIN: '1',
    NEYVIA_CONNECTED_SERVICE_PORT: String(port), NEYVIA_WEB_PORT: String(port),
    FLUXIO_LOCAL_SESSION_BOOTSTRAP: '1', NEYVIA_PROOF_ALLOWED_PORTS: JSON.stringify([port]) };
  const log = fs.openSync(path.join(root, 'backend.log'), 'a');
  backend = spawn(path.join(repo, '.venv/Scripts/python.exe'), ['scripts/run_web_backend.py',
    '--root', root, '--host', '127.0.0.1', '--port', String(port), '--static-root', staticRoot,
    '--skip-runtime-auto-update', '--skip-proof-self-check'], { cwd: repo, env, windowsHide: true, stdio: ['ignore', log, log] });
  fs.closeSync(log);
  await until(async () => {
    if (backend.exitCode !== null) throw Error(fs.readFileSync(path.join(root, 'backend.log'), 'utf8').slice(-2000));
    try { return (await fetch(base + '/api/health')).ok; } catch { return false; }
  }, 90000);
  const auth = await fetch(base + '/api/auth/local-session', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  assert.equal(auth.status, 200); cookie = auth.headers.getSetCookie().map(row => row.split(';')[0]).join('; ');
  const target = path.join(root, 'Pane attachment report.md');
  fs.copyFileSync(path.join(repo, 'docs/proof/marketplace-recovery-guards/README.md'), target);
  const queued = await show('file', target);
  const id = queued.event.id;
  assert.equal((await observed(id)).mounted, false);
  receipt.checks.push({ name: 'Request before any renderer attaches is unmounted', passed: true, eventId: id });
  if (!baseline) {
    assert.equal((await json('/api/ui/pending-pane')).event.id, id);
    assert.match((await observed(id)).message, /Waiting for the Neyvia window/);
    const refused = await json('/api/ui/ack', { id, ok: true, clientId: 'negative-contract-test',
      observation: { ...queued.event.payload, paneId: 'wrong-pane', runtimeId: 'not-a-renderer',
        contentHash: '0'.repeat(64), mounted: true, visible: true } }, true);
    assert.equal(refused.ok, false);
    assert.equal((await observed(id)).acknowledged, false);
    assert.equal((await json('/api/ui/pending-pane')).event.id, id);
    receipt.checks.push({ name: 'Invalid renderer report is refused and cannot consume the pending request', passed: true });
  }
  // Cross the production replay cutoff, rather than forging timestamps or ACKs.
  await pause(4200);
  browser = await chromium.launch({ headless: true });
  context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  await context.addCookies(cookie.split('; ').map(pair => ({ name: pair.split('=')[0], value: pair.slice(pair.indexOf('=') + 1), url: base })));
  page = await context.newPage();
  const errors = []; page.on('pageerror', e => errors.push(e.message));
  await ready();
  if (baseline) {
    await pause(6000);
    const state = await observed(id);
    assert.equal(state.mounted, false); assert.equal(state.acknowledged, false);
    receipt.checks.push({ name: 'Old request is lost after real renderer attachment', reproduced: true,
      acknowledged: state.acknowledged, mounted: state.mounted, fresh: state.fresh });
    await shot('attached-but-pane-missing');
  } else {
    assert.match(JSON.stringify(queued.command), /Waiting for the Neyvia window/);
    await until(async () => (await observed(id)).visible);
    const mounted = await observed(id);
    assert.equal(mounted.acknowledged, true); assert.equal(mounted.contentMatches, true);
    receipt.checks.push({ name: 'Previously unserved request mounts and reports real matching content after attachment', passed: true,
      eventId: mounted.eventId, paneId: mounted.paneId, acknowledged: mounted.acknowledged,
      visible: mounted.visible, mounted: mounted.mounted, contentMatches: mounted.contentMatches });
    await shot('desktop-recovered');
    await page.setViewportSize({ width: 390, height: 844 });
    await until(async () => (await observed(id)).visible); await shot('phone-recovered');
    assert.equal((await json('/api/ui/pending-pane')).event, null);
    const close = page.locator('.nx-stage').getByRole('button', { name: /^Close / }).first();
    await close.click();
    await until(async () => !(await observed(id)).mounted);
    assert.equal((await json('/api/ui/pending-pane')).event, null);
    await ready();
    await pause(1500);
    assert.equal(await page.locator(`[data-pane-id="${queued.event.payload.paneId}"]`).count(), 0);
    receipt.checks.push({ name: 'A displayed pane stays closed after a real close and reload', passed: true });

    // Keep the cursor from the preceding attached window, then request two
    // panes while that window is absent. Only the latest request may recover.
    await page.goto('about:blank');
    const older = await show('file', target);
    const nextTarget = path.join(root, 'Renderer delivery.md');
    fs.copyFileSync(path.join(repo, 'docs/proof/codex-server-recovery/README.md'), nextTarget);
    const newer = await show('file', nextTarget);
    assert.equal((await json('/api/ui/pending-pane')).event.id, newer.event.id);
    await pause(4200); await ready();
    await until(async () => (await observed(newer.event.id)).visible);
    assert.equal((await observed(older.event.id)).acknowledged, false);
    assert.equal((await observed(older.event.id)).current, false);
    receipt.checks.push({ name: 'Returning renderer recovers only the newest queued pane with its saved cursor', passed: true });

    // A live request must still work while another page already fills the stage.
    const videoArg = process.argv.indexOf('--video');
    assert.ok(videoArg >= 0 && process.argv[videoArg + 1], 'Pass --video with the real exported video to verify the reported media path');
    const video = path.join(root, 'Neyvia film.mp4');
    fs.copyFileSync(process.argv[videoArg + 1], video);
    receipt.videoSha256 = createHash('sha256').update(fs.readFileSync(video)).digest('hex');
    await page.setViewportSize({ width: 1440, height: 900 });
    const media = await show('file', video);
    await until(async () => (await observed(media.event.id)).visible);
    const movie = page.locator('video').first();
    await until(() => movie.evaluate(node => node.readyState >= 2 && node.videoWidth > 0));
    await movie.evaluate(node => node.play());
    await until(() => movie.evaluate(node => node.currentTime > 0.3));
    await movie.evaluate(node => node.pause());
    await shot('desktop-video');
    await page.setViewportSize({ width: 390, height: 844 });
    await until(async () => (await observed(media.event.id)).visible); await shot('phone-video');
    receipt.checks.push({ name: 'Live File request replaces the previous view and decodes advancing real exported video', passed: true,
      width: await movie.evaluate(node => node.videoWidth), currentTime: await movie.evaluate(node => node.currentTime),
      timeAdvanced: await movie.evaluate(node => node.currentTime > 0.3) });
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
    if (retryFailures) {
      // Controlled failure of the already-presented disposable copy. Reloading
      // its real URL now fails the version/content check; the browser's error
      // event (not a fabricated ACK) supplies the pane's failure report.
      fs.writeFileSync(video, 'The disposable video copy changed.');
      await movie.evaluate(node => node.load());
      await page.getByRole('alert').filter({ hasText: 'This video could not be played' }).waitFor();
      const failed = await until(async () => {
        const state = await observed(media.event.id);
        return state.error ? state : null;
      });
      assert.equal(failed.presented, true);
      assert.equal(failed.message, failed.error);
      assert.doesNotMatch(failed.message, /Waiting for the Neyvia window/);
      assert.equal((await json('/api/ui/pending-pane')).event, null);
      await shot('phone-failed');
      await page.setViewportSize({ width: 1440, height: 900 }); await shot('desktop-failed');
      receipt.checks.push({ name: 'Shown-then-failed media keeps its real browser failure and is not reopened', passed: true,
        message: failed.message, presented: failed.presented, acknowledged: failed.acknowledged });

      await page.goto('about:blank');
      const broken = path.join(root, 'Broken export.mp4'); fs.writeFileSync(broken, 'Not a video.');
      const neverMounted = await show('file', broken);
      for (let attempt = 1; attempt <= 3; attempt++) {
        await ready();
        await page.getByRole('alert').filter({ hasText: 'This video could not be played' }).waitFor();
        await until(async () => (await observed(neverMounted.event.id)).error);
        await page.goto('about:blank');
      }
      assert.equal((await json('/api/ui/pending-pane')).event, null);
      await ready(); await pause(1500);
      assert.equal(await page.locator(`[data-pane-id="${neverMounted.event.payload.paneId}"]`).count(), 0);
      receipt.checks.push({ name: 'Three failed automatic mounts exhaust the shared budget; fourth document stays closed', passed: true });
      // A new explicit intent after repairing the disposable file is allowed.
      fs.copyFileSync(process.argv[videoArg + 1], broken);
      const renewed = await show('file', broken);
      await until(async () => (await observed(renewed.event.id)).visible);
      assert.notEqual(renewed.event.id, neverMounted.event.id);
      assert.equal((await observed(renewed.event.id)).contentMatches, true);
      receipt.checks.push({ name: 'Explicit fresh request after repairing the copy opens normally with a new budget', passed: true });
    }
    assert.deepEqual(errors, []);
  }
  receipt.ok = true;
} catch (error) {
  receipt.ok = false; receipt.error = String(error.stack || error); process.exitCode = 1; console.error(receipt.error);
  if (page && !page.isClosed()) { await shot('failure'); console.error((await page.locator('body').innerText()).slice(-1500)); }
} finally {
  await browser?.close();
  if (backend && backend.exitCode === null) { backend.kill(); await until(() => backend.exitCode !== null || backend.signalCode !== null, 15000); }
  fs.writeFileSync(path.join(proof, 'verification.json'), JSON.stringify(receipt, null, 2) + '\n');
  console.log('Pane proof:', proof, 'ok:', receipt.ok);
}
