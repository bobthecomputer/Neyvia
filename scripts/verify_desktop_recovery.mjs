// Actual compiled Tauri/WebView2 window, hidden on the shared PC.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { chromium } from 'playwright';

delete process.env.NEYVIA_UI_STATE_ROOT; delete process.env.NEYVIA_UI_BACKEND_URL;
const baseline = process.argv.includes('--baseline');
const emptyOnly = process.argv.includes('--empty-only');
const repo = path.resolve(import.meta.dirname, '..'), port = 48790, debug = 48791;
for (const value of [port, debug]) await new Promise((resolve, reject) => {
  const s = net.createServer(); s.once('error', reject); s.listen(value, '127.0.0.1', () => s.close(resolve));
});
const root = fs.mkdtempSync(path.join(repo, '.agent_control/proofs/desktop-recovery-'));
const proof = path.join(repo, 'docs/proof/desktop-recovery'); fs.mkdirSync(proof, { recursive: true });
const staticRoot = path.join(root, 'web'); fs.cpSync(path.join(repo, 'web/dist'), staticRoot, { recursive: true });
const exe = path.join(repo, `.agent_control/build/${baseline ? 'desktop-baseline' : 'desktop-recovery'}/debug/neyvia-desktop.exe`);
const hash = file => createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const result = { executableSha256: hash(exe), origin: `http://127.0.0.1:${port}`, checks: [], screenshots: [] };
const pause = ms => new Promise(r => setTimeout(r, ms));
async function until(fn, ms = 60000) { const end = Date.now() + ms; while (Date.now() < end) {
  try { const value = await fn(); if (value) return value; } catch {} await pause(250);
} throw Error('Desktop proof deadline exceeded'); }
let backend, app, browser, page, setupHandled = false;
const connections = [];
function stopBackend() {
  if (!backend || backend.exitCode !== null) return;
  // A Windows venv launcher owns a second interpreter process. Stop only this
  // disposable process tree, rather than leaving its listener behind.
  if (process.platform === 'win32') spawnSync('taskkill', ['/PID', String(backend.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
  else backend.kill();
}
function startBackend() {
  const log = fs.openSync(path.join(root, 'backend.log'), 'a');
  backend = spawn(path.join(repo, '.venv/Scripts/python.exe'), ['scripts/run_web_backend.py', '--root', root,
    '--host', '127.0.0.1', '--port', String(port), '--static-root', staticRoot,
    '--skip-runtime-auto-update', '--skip-proof-self-check'], { cwd: repo, windowsHide: true,
    stdio: ['ignore', log, log], env: { ...process.env, PYTHONUTF8: '1',
      NEYVIA_PROOF_CREDENTIAL_GUARD: '1', NEYVIA_PROOF_ALLOWED_PORTS: JSON.stringify([port]),
      NEYVIA_TOOL_AUTO_UPDATE: '0', NEYVIA_COORDINATOR_AUTOSTART: '0', FLUXIO_WATCHDOG_AUTOSTART: '0',
      NEYVIA_LAYA_AUTOSTART: '0', NEYVIA_NO_COMPONENT_SYNC: '1', NEYVIA_NO_NETWORK_JOIN: '1',
      NEYVIA_CONNECTED_SERVICE_PORT: String(port), NEYVIA_WEB_PORT: String(port), FLUXIO_LOCAL_SESSION_BOOTSTRAP: '1' } });
  fs.closeSync(log);
  return until(async () => (await fetch(result.origin + '/api/health', { signal: AbortSignal.timeout(1500) })).ok, 240000);
}
async function connect() {
  browser = await chromium.connectOverCDP(`http://127.0.0.1:${debug}`); connections.push(browser);
  page = await until(() => browser.contexts().flatMap(c => c.pages()).find(p => p.url().includes('tauri.localhost')));
  const session = await page.context().newCDPSession(page);
  await session.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
}
async function ready() {
  await page.locator('.nx-root').waitFor({ timeout: 60000 });
  // The workspace paints before the first-run dialog finishes loading. Wait
  // for its data before Skip setup, so dismissal is actually saved; hidden
  // workspace text alone does not establish that the workspace is usable.
  if (!setupHandled) {
    await page.getByRole('button', { name: 'Skip setup', exact: true }).waitFor();
    await until(() => page.getByRole('button', { name: 'Continue', exact: true }).isEnabled());
    await page.getByRole('button', { name: 'Skip setup', exact: true }).click();
    await page.locator('.nx-onb-scrim').waitFor({ state: 'hidden' });
    setupHandled = true;
  }
  await until(async () => {
    const skip = page.getByRole('button', { name: 'Skip setup', exact: true });
    if (await skip.isVisible()) { await skip.click(); return false; }
    return !await page.locator('.nx-onb-scrim').isVisible() && await page.getByText('No agents are working right now.', { exact: true }).isVisible();
  });
  await until(() => page.evaluate(() => document.documentElement.dataset.neyviaBooted === 'true'));
}
async function shot(name) {
  if (baseline) name = 'baseline-' + name;
  await page.screenshot({ path: path.join(proof, name + '.png'), scale: 'css' }); result.screenshots.push(name + '.png');
  console.log('Captured', name);
}
try {
  await startBackend();
  assert.equal(JSON.parse(fs.readFileSync(path.join(staticRoot, 'desktop-entry.json'))).js.length > 0, true);
  const log = fs.openSync(path.join(root, 'desktop.log'), 'a');
  app = spawn(exe, [], { cwd: repo, windowsHide: true, stdio: ['ignore', log, log], env: { ...process.env,
    NEYVIA_HIDE_WINDOW: '1', NEYVIA_DESKTOP_AUTOSTART: '0', NEYVIA_PC_SERVICE_PORT: String(port),
    NEYVIA_RUNTIME_ROOT: path.join(root, 'runtime'), NEYVIA_WORKSPACE_ROOT: root,
    WEBVIEW2_USER_DATA_FOLDER: path.join(root, 'webview-profile'),
    WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${debug}` } });
  fs.closeSync(log);
  await until(async () => (await fetch(`http://127.0.0.1:${debug}/json/version`)).ok);
  await connect(); await ready(); await shot('opened');
  if (baseline) {
    const first = await page.evaluate(() => window.__NEYVIA_UI_BUILD__);
    stopBackend(); await until(() => backend.exitCode !== null || backend.signalCode !== null);
    await pause(7000);
    assert.equal(await page.getByText('Reconnecting to Neyvia', { exact: true }).count(), 0);
    result.checks.push('Baseline has no window reconnect state while backend is stopped');
    await shot('backend-stopped'); await startBackend();
    const entryPath = path.join(staticRoot, 'desktop-entry.json');
    const next = { ...JSON.parse(fs.readFileSync(entryPath)), builtAt: new Date().toISOString() };
    fs.writeFileSync(entryPath, JSON.stringify(next));
    await pause(7000);
    assert.equal(await page.evaluate(() => window.__NEYVIA_UI_BUILD__.builtAt), first.builtAt);
    result.checks.push('Baseline stays on the old loaded build after replacement');
    const cdp = await page.context().newCDPSession(page);
    void cdp.send('Page.crash').catch(() => {}); await pause(26000);
    let crashed = false;
    try {
      await Promise.race([page.evaluate(() => document.body.innerText), pause(5000).then(() => { throw Error('Renderer did not answer'); })]);
    } catch (e) { crashed = /crash|closed|did not answer/i.test(String(e)); }
    assert.equal(crashed, true); assert.equal(app.exitCode, null);
    result.checks.push('Baseline renderer remains crashed after 26 seconds while the desktop process remains alive');
  } else {
  if (!emptyOnly) {
  await page.evaluate(() => window.__TAURI_INTERNALS__.invoke('desktop_window_alive'));
  result.checks.push('Built hidden Tauri window loaded the production workspace');
  const first = await page.evaluate(() => window.__NEYVIA_UI_BUILD__);
  // A reload toward B can miss its two-second entry deadline and successfully
  // boot bundled A. B must remain eligible on the next cooldown, not be banned.
  await page.getByRole('button', { name: 'New chat', exact: true }).first().click();
  const draft = 'Keep this unsent draft through recovery.\nLast character!';
  await page.getByRole('textbox', { name: 'First message', exact: true }).fill(draft);
  assert.equal(await page.evaluate(() => JSON.parse(localStorage.getItem('nx.draft.new'))), draft);
  const transientPath = path.join(staticRoot, 'desktop-entry.json');
  const transientBuild = { ...JSON.parse(fs.readFileSync(transientPath)), builtAt: new Date().toISOString() };
  let entries = 0;
  await page.route('**/desktop-entry.json', async route => {
    const response = await route.fetch();
    const entry = await response.json();
    if (entry.builtAt === transientBuild.builtAt && ++entries === 2) await pause(3000); // loader timeout, not a module error
    await route.fulfill({ response }).catch(() => {});
  });
  fs.writeFileSync(transientPath, JSON.stringify(transientBuild));
  await until(() => page.evaluate(() => window.__NEYVIA_UI_SOURCE__ === 'bundled'));
  assert.equal(await page.evaluate(() => Boolean(window.__NEYVIA_UI_FAILED_BUILD__)), false);
  const transientNav = await page.evaluate(() => performance.timeOrigin);
  await pause(8000);
  assert.equal(await page.evaluate(() => performance.timeOrigin), transientNav, 'Bundled fallback must respect its cooldown');
  await until(() => page.evaluate(build => window.__NEYVIA_UI_BUILD__?.builtAt === build && window.__NEYVIA_UI_SOURCE__ !== 'bundled', transientBuild.builtAt), 90000);
  await page.unroute('**/desktop-entry.json');
  await page.getByRole('button', { name: 'New chat', exact: true }).first().click();
  await until(async () => await page.getByRole('textbox', { name: 'First message', exact: true }).inputValue() === draft);
  await shot('transient-fallback-draft-restored');
  const draftViewport = await page.context().newCDPSession(page);
  await draftViewport.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await shot('transient-fallback-draft-phone');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  await draftViewport.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  result.checks.push('A real entry timeout landed on bundled A, then retried the same healthy B after cooldown; unsent text restored');
  await page.locator('input[type=file]').first().setInputFiles({ name: 'recovery-note.txt', mimeType: 'text/plain', buffer: Buffer.from('Unsent attachment for the recovery check.') });
  await page.getByRole('button', { name: 'Remove recovery-note.txt', exact: true }).waitFor();
  const attachmentNav = await page.evaluate(() => performance.timeOrigin);
  const afterAttachment = { ...transientBuild, builtAt: new Date().toISOString() };
  fs.writeFileSync(transientPath, JSON.stringify(afterAttachment));
  await pause(8000);
  assert.equal(await page.evaluate(() => performance.timeOrigin), attachmentNav, 'A memory-only attachment must defer automatic navigation');
  await page.getByRole('button', { name: 'Remove recovery-note.txt', exact: true }).click();
  await until(() => page.evaluate(build => window.__NEYVIA_UI_BUILD__?.builtAt === build, afterAttachment.builtAt));
  await page.getByRole('button', { name: 'New chat', exact: true }).first().click();
  assert.equal(await page.getByRole('textbox', { name: 'First message', exact: true }).inputValue(), draft);
  result.checks.push('An actual picked text-file attachment deferred the build switch until removed; text still restored after the switch');
  await page.getByRole('button', { name: 'Home', exact: true }).first().click();
  await ready();
  // The service can return an entry whose module no longer exists. Exercise
  // the actual loader's bundled fallback, not an injected recovery-script mock.
  const entryPath = path.join(staticRoot, 'desktop-entry.json');
  const original = JSON.parse(fs.readFileSync(entryPath));
  fs.writeFileSync(entryPath, JSON.stringify({ ...original, js: 'assets/missing-review-regression.js', builtAt: new Date().toISOString() }));
  await until(() => page.evaluate(() => window.__NEYVIA_UI_SOURCE__ === 'bundled' && Boolean(window.__NEYVIA_UI_FAILED_BUILD__)));
  await ready();
  const fallbackNavigation = await page.evaluate(() => performance.timeOrigin);
  await pause(32000);
  assert.equal(await page.evaluate(() => performance.timeOrigin), fallbackNavigation, 'A failed service script must not loop through the splash');
  await shot('failed-module-fallback');
  result.checks.push('Missing service module loaded the bundled workspace and stayed on one navigation for 32 seconds');
  fs.writeFileSync(entryPath, JSON.stringify({ ...original, builtAt: new Date().toISOString() }));
  await until(() => page.evaluate(() => window.__NEYVIA_UI_SOURCE__ !== 'bundled'));
  await ready();
  const slowNavigation = await page.evaluate(() => performance.timeOrigin);
  let slowProbes = 0;
  await page.route('**/desktop-entry.json', async route => {
    if (++slowProbes <= 2) await pause(3000);
    await route.continue();
  });
  await until(() => slowProbes >= 3); await pause(3000);
  await page.unroute('**/desktop-entry.json');
  assert.equal(await page.evaluate(() => performance.timeOrigin), slowNavigation);
  result.checks.push('Two real metadata probes delayed by 3 seconds caused no reload');
  stopBackend(); await until(() => backend.exitCode !== null || backend.signalCode !== null);
  await page.getByText('Reconnecting to Neyvia', { exact: true }).waitFor({ timeout: 25000 });
  await shot('reconnecting');
  await startBackend();
  await until(() => page.evaluate(() => !document.getElementById('neyvia-desktop-reconnect')));
  await ready(); await shot('restarted');
  result.checks.push('Stopped and restarted the disposable backend under the same running window; automatic recovery');
  // Simulated installer replacement: replace the real served entry bytes and
  // URL, and remove the old served asset. The bundled copy is untouched.
  const old = path.join(staticRoot, first.js), bytes = Buffer.concat([fs.readFileSync(old), Buffer.from('\n// controlled replacement build\n')]);
  const next = { ...JSON.parse(fs.readFileSync(path.join(staticRoot, 'desktop-entry.json'))), js: `assets/recovery-${createHash('sha256').update(bytes).digest('hex').slice(0, 12)}.js`, builtAt: new Date().toISOString() };
  const held = path.join(root, 'previous-served-entry.js'); fs.renameSync(old, held);
  fs.writeFileSync(path.join(staticRoot, next.js), bytes);
  fs.writeFileSync(path.join(staticRoot, 'desktop-entry.json'), JSON.stringify(next));
  await until(() => page.evaluate(js => window.__NEYVIA_UI_BUILD__?.js === js, next.js));
  await ready(); await shot('new-build');
  result.checks.push('Replaced backend asset URL and removed old asset; window reloaded the new entry');
  const cdp = await page.context().newCDPSession(page);
  await cdp.send('Page.setWebLifecycleState', { state: 'frozen' }); await pause(5000);
  await cdp.send('Page.setWebLifecycleState', { state: 'active' }); await ready();
  result.checks.push('WebView freeze/resume retained a working workspace (PC sleep was not invoked)');
  const beforeSuspend = await page.evaluate(() => performance.timeOrigin);
  const suspend = `Add-Type -TypeDefinition @'
using System;
using System.Runtime.InteropServices;
public static class RecoverySuspend {
 [DllImport("kernel32.dll")] public static extern IntPtr OpenProcess(uint access, bool inherit, uint pid);
 [DllImport("kernel32.dll")] public static extern bool CloseHandle(IntPtr handle);
 [DllImport("ntdll.dll")] public static extern int NtSuspendProcess(IntPtr handle);
 [DllImport("ntdll.dll")] public static extern int NtResumeProcess(IntPtr handle);
}
'@;
$recoveryHandle = [RecoverySuspend]::OpenProcess(0x0800, $false, ${app.pid});
if ($recoveryHandle -eq [IntPtr]::Zero) { throw 'Cannot suspend own proof process' };
try { if ([RecoverySuspend]::NtSuspendProcess($recoveryHandle) -ne 0) { throw 'Suspend failed' }; Start-Sleep -Seconds 26 }
finally { [RecoverySuspend]::NtResumeProcess($recoveryHandle) | Out-Null; [RecoverySuspend]::CloseHandle($recoveryHandle) | Out-Null }`;
  const suspended = spawnSync('powershell', ['-NoProfile', '-NonInteractive', '-Command', suspend], { windowsHide: true, encoding: 'utf8' });
  assert.equal(suspended.status, 0, suspended.stderr);
  await pause(7000); await ready();
  assert.equal(await page.evaluate(() => performance.timeOrigin), beforeSuspend, 'A suspended native scheduler must not mistake wakeup for a crashed renderer');
  result.checks.push('Suspended only the owned native shell for 26 seconds; resume did not reload (the PC stayed awake)');
  void cdp.send('Page.crash').catch(() => {});
  await pause(26000); await connect(); await ready(); await shot('renderer-recovered');
  result.checks.push('Killed the actual renderer using CDP Page.crash; native watchdog recovered the same desktop process');
  assert.equal(app.exitCode, null);
  const stable = await page.evaluate(() => performance.timeOrigin);
  await pause(23000);
  assert.equal(await page.evaluate(() => performance.timeOrigin), stable, 'A responsive window must not reload on the native watchdog');
  await shot('stable');
  const phone = await page.context().newCDPSession(page);
  await phone.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await shot('phone');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  result.checks.push('Responsive heartbeat prevented spurious reloads; inspected desktop and phone layouts');
  }
  const phone = await page.context().newCDPSession(page);
  await phone.send('Emulation.setDeviceMetricsOverride', { width: 1440, height: 900, deviceScaleFactor: 1, mobile: false });
  // Keep the real React root empty after each mount, including each navigation.
  // This is deliberately a page failure, not a backend outage or renderer crash.
  const emptyScript = `(() => { const detach = () => { const root = document.getElementById('root'); if (document.documentElement?.dataset.neyviaBooted === 'true' && root?.childElementCount) root.replaceWith(root.cloneNode(false)); }; new MutationObserver(detach).observe(document, { childList: true, subtree: true, attributes: true, attributeFilter: ['data-neyvia-booted'] }); detach(); })()`;
  await phone.send('Page.enable');
  const injected = await phone.send('Page.addScriptToEvaluateOnNewDocument', { source: emptyScript });
  await page.evaluate(emptyScript);
  await until(() => page.evaluate(() => document.getElementById('root')?.childElementCount === 0));
  let emptyNavigations = 0;
  const countEmpty = frame => { if (frame === page.mainFrame()) emptyNavigations++; };
  page.on('framenavigated', countEmpty);
  try {
    await page.locator('#neyvia-desktop-reconnect').filter({ hasText: "Neyvia couldn't open this screen." }).waitFor({ timeout: 110000 });
  } catch (error) {
    result.emptyFailure = await page.evaluate(() => ({ root: document.getElementById('root')?.childElementCount,
      booted: document.documentElement.dataset.neyviaBooted, setup: Boolean(document.querySelector('.nbp')),
      saved: sessionStorage.getItem('neyvia.desktop.recovery:' + window.__NEYVIA_RECOVERY_SERVICE__) }));
    result.emptyNavigations = emptyNavigations;
    throw error;
  }
  assert.equal(emptyNavigations, 2);
  const stoppedAt = await page.evaluate(() => performance.timeOrigin);
  await pause(12000);
  assert.equal(await page.evaluate(() => performance.timeOrigin), stoppedAt);
  await shot('empty-screen-stopped');
  await phone.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true });
  await shot('empty-screen-phone');
  await phone.send('Page.removeScriptToEvaluateOnNewDocument', injected);
  page.off('framenavigated', countEmpty);
  await page.getByRole('button', { name: 'Try again', exact: true }).click();
  await ready(); await shot('manual-retry-recovered');
  result.checks.push('Permanently empty root retried exactly twice with backoff, stopped with a clear message, and recovered through Try again');
  }
  result.ok = true;
} catch (e) { result.ok = false; result.error = String(e.stack || e); process.exitCode = 1; console.error(result.error); }
finally {
  if (app && app.exitCode === null) app.kill();
  stopBackend();
  for (const b of connections) await b.close().catch(() => {});
  fs.writeFileSync(path.join(proof, baseline ? 'baseline-verification.json' : emptyOnly ? 'empty-verification.json' : 'verification.json'), JSON.stringify(result, null, 2) + '\n');
  console.log('Desktop proof:', root, result.ok);
}
