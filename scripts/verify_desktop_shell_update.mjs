// Compiled hidden desktop, production Apply worker, real frozen disposable backend.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import net from 'node:net';
import { createHash } from 'node:crypto';
import { spawn, spawnSync } from 'node:child_process';
import { chromium } from 'playwright';
delete process.env.NEYVIA_UI_STATE_ROOT; delete process.env.NEYVIA_UI_BACKEND_URL;
const repo = path.resolve(import.meta.dirname, '..'), port = 48790, debug = 48791;
for (const value of [port, debug]) await new Promise((resolve, reject) => {
  const server = net.createServer(); server.once('error', reject); server.listen(value, '127.0.0.1', () => server.close(resolve));
});
const root = fs.mkdtempSync(path.join(repo, '.agent_control/proofs/desktop-shell-update-'));
const out = path.join(repo, 'docs/proof/desktop-shell-update'); fs.mkdirSync(out, { recursive: true });
const privateReceipt = path.join(repo, '.agent_control/build/desktop-shell-verification.json');
const reused = process.argv.includes('--reuse') ? JSON.parse(fs.readFileSync(fs.existsSync(privateReceipt) ? privateReceipt : path.join(out, 'verification.json'))) : null;
const target = path.join(root, 'local/Neyvia/neyvia-desktop.exe'); fs.mkdirSync(path.dirname(target), { recursive: true });
const sha = file => createHash('sha256').update(fs.readFileSync(file)).digest('hex');
const repeating = process.argv.includes('--repeat-shell');
const staged = repeating ? JSON.parse(fs.readFileSync(path.join(repo, '.agent_control/desktop-updates/port-48790/pending.json'))) : null;
if (staged) assert.equal(sha(staged.executable), staged.sha256);
fs.copyFileSync(staged?.executable || path.join(repo, '.agent_control/build/desktop-legacy-198.exe'), target);
const result = { origin: `http://127.0.0.1:${port}`, root, startingShell: repeating ? 'same verified executable' : 'older executable', legacySha256: sha(target), checks: [], screenshots: [] };
const env = { ...process.env, PYTHONUTF8: '1', PYTHONPATH: path.join(repo, 'src'),
  LOCALAPPDATA: path.join(root, 'local'), APPDATA: path.join(root, 'roaming'),
  NEYVIA_PROOF_CREDENTIAL_GUARD: '1', NEYVIA_PROOF_ALLOWED_PORTS: JSON.stringify([port]),
  NEYVIA_TOOL_AUTO_UPDATE: '0', NEYVIA_COORDINATOR_AUTOSTART: '0', FLUXIO_WATCHDOG_AUTOSTART: '0',
  NEYVIA_LAYA_AUTOSTART: '0', NEYVIA_NO_COMPONENT_SYNC: '1', NEYVIA_NO_NETWORK_JOIN: '1',
  FLUXIO_LOCAL_SESSION_BOOTSTRAP: '1', NEYVIA_HIDE_WINDOW: '1', NEYVIA_DESKTOP_AUTOSTART: '0',
  NEYVIA_CONNECTED_SERVICE_PORT: String(port), NEYVIA_WEB_PORT: String(port), NEYVIA_PC_SERVICE_PORT: String(port),
  NEYVIA_RUNTIME_ROOT: path.join(root, 'runtime'), NEYVIA_WORKSPACE_ROOT: root,
  WEBVIEW2_USER_DATA_FOLDER: path.join(root, 'webview-profile'),
  WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS: `--remote-debugging-port=${debug}`,
  CARGO_TARGET_DIR: path.join(repo, '.agent_control/build/desktop-recovery'), CARGO_BUILD_JOBS: '2', CARGO_INCREMENTAL: '0',
  NEYVIA_DESKTOP_BUILD_PROFILE: 'dev',
  TAURI_CONFIG: JSON.stringify({ identifier: 'com.neyvia.recovery-proof', bundle: { resources: [] },
    app: { windows: [{ label: 'main', title: 'Neyvia recovery proof', width: 1440, height: 900, visible: false }] } }) };
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
async function until(fn, ms = 90000, label = 'condition') {
  const end = Date.now() + ms; let last;
  while (Date.now() < end) { try { const value = await fn(); if (value) return value; } catch (error) { if (error.fatal) throw error; last = error; } await pause(100); }
  throw Error(`Deadline: ${label}; ${last || ''}`);
}
const check = (name, detail) => { result.checks.push({ name, detail }); console.log('PASS', name, detail || ''); };
let backend, app, browser, page;
const log = file => fs.openSync(path.join(root, file), 'a');
function start(exe, args, filename) {
  const fd = log(filename); const process = spawn(exe, args, { cwd: repo, windowsHide: true, env, stdio: ['ignore', fd, fd] }); fs.closeSync(fd); return process;
}
async function connect() {
  if (browser) await browser.close().catch(() => {});
  await until(async () => (await (await fetch(`http://127.0.0.1:${debug}/json/list`)).json()).some(target => target.type === 'page' && target.url.includes('tauri.localhost')), 120000, 'owned WebView target');
  browser = await until(() => chromium.connectOverCDP(`http://127.0.0.1:${debug}`), 90000, 'desktop CDP');
  page = await until(() => { const pages = browser.contexts().flatMap(context => context.pages()); result.observedPages = pages.map(p => p.url()); return pages.find(p => p.url().includes('tauri.localhost')); }, 120000, 'owned application page');
  page.setDefaultTimeout(30000);
  page.on('pageerror', error => (result.pageErrors ||= []).push(error.message));
  await metrics(1440, 900);
}
async function metrics(width, height) { const cdp = await page.context().newCDPSession(page); await cdp.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 1, mobile: width < 500 }); }
async function ready() {
  await page.locator('.nx-root').waitFor({ timeout: 90000 });
  const skip = page.getByRole('button', { name: 'Skip setup', exact: true });
  if (await skip.isVisible()) { await until(() => page.getByRole('button', { name: 'Continue', exact: true }).isEnabled()); await skip.click(); }
  await until(() => page.evaluate(() => document.documentElement.dataset.neyviaBooted === 'true'));
  await page.locator('#neyvia-startup').waitFor({ state: 'hidden' });
}
async function shot(name) { await page.screenshot({ path: path.join(out, name + '.png'), scale: 'css' }); result.screenshots.push(name + '.png'); }
async function pageCheck(name) {
  const observation = await page.evaluate(() => ({ width: innerWidth,
    overflow: document.documentElement.scrollWidth > innerWidth,
    unnamedButtons: [...document.querySelectorAll('button')].filter(button => button.getClientRects().length && !(
      button.getAttribute('aria-label') || button.title || button.textContent.trim() ||
      button.getAttribute('aria-labelledby')?.split(/\s+/).some(id => document.getElementById(id)?.textContent.trim())
    )).length,
    brokenImages: [...document.images].filter(image => image.getClientRects().length && image.complete && !image.naturalWidth).length
  }));
  (result.pageChecks ||= []).push({ name, ...observation });
  assert.equal(observation.overflow, false); assert.equal(observation.unnamedButtons, 0); assert.equal(observation.brokenImages, 0);
}
async function api(command, payload = {}) {
  return page.evaluate(async ({ origin, command, payload }) => {
    const response = await fetch(origin + '/api/backend', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ command, payload }) });
    const result = await response.json(); if (!response.ok || result.ok === false) throw Error(result.error || result.message || response.status); return result.data ?? result;
  }, { origin: result.origin, command, payload });
}
async function updates() {
  const settings = page.getByRole('button', { name: 'Settings', exact: true }); await settings.first().click();
  await page.getByRole('button', { name: 'Updates', exact: true }).click();
  await page.locator('.nx-apply').waitFor();
}
const live = () => api('neyvia_update_live_command', { op: 'status' });
const restart = () => page.getByRole('button', { name: 'Restart Neyvia to finish the update', exact: true });
function ownedDesktopPids() {
  const found = spawnSync('pwsh', ['-NoProfile', '-NonInteractive', '-Command',
    `$env:NEYVIA_UI_STATE_ROOT=$null; $env:NEYVIA_UI_BACKEND_URL=$null; Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq '${target.replaceAll("'", "''")}' } | ForEach-Object { $_.ProcessId }`],
    { windowsHide: true, encoding: 'utf8' });
  assert.equal(found.status, 0); return found.stdout.trim().split(/\s+/).map(Number).filter(Boolean);
}
async function finishRestart(manifest) {
  // The UI correctly hides reinstalling an identical running build. Exercise
  // its native command directly only for the same-bytes receipt regression.
  if (repeating) {
    const before = ownedDesktopPids(); assert.equal(before.length, 1);
    await page.evaluate(manifest => window.__TAURI_INTERNALS__.invoke('desktop_shell_restart', { manifest, rollback: false }), manifest).catch(() => {});
    await until(() => { const after = ownedDesktopPids(); return after.length === 1 && after[0] !== before[0]; }, 90000, 'new desktop process for identical executable');
  }
  else await restart().click().catch(() => {});
}
try {
  if (reused) {
    assert.ok(path.resolve(reused.root).startsWith(path.join(repo, '.agent_control/proofs/desktop-shell-update-')));
    const release = JSON.parse(fs.readFileSync(path.join(reused.root, 'proof-release.json')));
    assert.ok(path.resolve(release.dataRoot).startsWith(path.join(repo, '.agent_control/releases/')));
    fs.writeFileSync(path.join(root, 'proof-release.json'), JSON.stringify(release));
    backend = start(path.join(repo, '.venv/Scripts/python.exe'), [release.entry, '--root', release.dataRoot,
      '--host', '127.0.0.1', '--port', String(port), '--static-root', release.staticRoot,
      '--skip-runtime-auto-update', '--skip-proof-self-check'], 'backend.log');
  } else backend = start(path.join(repo, '.venv/Scripts/python.exe'), ['scripts/desktop_update_proof_service.py', '--root', root, '--port', String(port)], 'backend.log');
  await until(async () => {
    if (backend.exitCode !== null) throw Object.assign(Error('Disposable backend exited; see its local log'), { fatal: true });
    return (await fetch(result.origin + '/api/health', { signal: AbortSignal.timeout(1200) })).ok;
  }, 600000, 'frozen backend health');
  env.NEYVIA_WORKSPACE_ROOT = JSON.parse(fs.readFileSync(path.join(root, 'proof-release.json'))).dataRoot;
  app = start(target, [], 'desktop.log'); await connect(); await ready();
  const before = await live(); result.backendPid = before.pid;
  assert.match(before.code, /^\d{8}-\d{6}$/); check('A real frozen service loaded in the compiled desktop', before.code);
  await updates(); if (!repeating) await shot('before-apply');
  await until(async () => !(await api('neyvia_update_apply_status_command')).pending.comparing);
  assert.equal((await api('neyvia_update_apply_status_command')).pending.count, 0, 'Freeze current service/UI before testing a shell-only swap');
  const existing = await api('neyvia_update_apply_status_command');
  if (existing.desktop?.building) {
    assert.equal(existing.job?.stage, 'done');
    result.applyCompletedBeforeDesktop = true;
    check('Apply completed before the desktop build', { building: true, result: existing.job.result });
    await until(async () => {
      const state = await api('neyvia_update_apply_status_command');
      if (state.desktop?.error && !state.desktop?.building) throw Object.assign(Error(state.desktop.error), { fatal: true });
      return state.desktop?.ready;
    }, 1260000, 'existing background desktop build');
  }
  const stagedAlready = (await api('neyvia_update_apply_status_command')).desktop?.ready;
  if (!stagedAlready) {
  await until(() => page.getByRole('button', { name: 'Apply update', exact: true }).isEnabled());
  const previousJob = (await api('neyvia_update_apply_status_command')).job?.pid;
  await page.getByRole('button', { name: 'Apply update', exact: true }).click();
  await until(async () => {
    const state = await api('neyvia_update_apply_status_command');
    if (state.job?.pid === previousJob) return false; // the click's HTTP call may still be starting its worker
    if (state.job?.stage === 'failed') throw Object.assign(Error('Apply failed: ' + state.job.error), { fatal: true });
    if (state.job?.stage === 'done' && !result.applyCompletedBeforeDesktop) {
      result.applyCompletedBeforeDesktop = !state.desktop?.ready;
      check('Apply completed before the desktop build', { building: state.desktop?.building, result: state.job.result });
    }
    if (state.desktop?.error && !state.desktop?.building) throw Object.assign(Error(state.desktop.error), { fatal: true });
    return state.job?.stage === 'done' && state.desktop?.ready;
  }, 1260000, 'real desktop build through Apply update');
  }
  if (!repeating) await until(() => restart().isEnabled());
  const prepared = (await api('neyvia_update_apply_status_command')).desktop;
  const manifest = JSON.parse(fs.readFileSync(prepared.manifest)); result.newSha256 = manifest.sha256;
  assert.equal(sha(manifest.executable), manifest.sha256); assert.equal((await live()).pid, before.pid);
  check(stagedAlready ? 'Apply kept its verified desktop artifact ready without restarting the service' : 'Apply built and checked a desktop executable without restarting the service');
  const descriptor = fs.openSync(manifest.executable, 'r+'); const byte = Buffer.alloc(1); fs.readSync(descriptor, byte, 0, 1, 0);
  fs.writeSync(descriptor, Buffer.from([byte[0] ^ 1]), 0, 1, 0); fs.closeSync(descriptor);
  await assert.rejects(() => api('neyvia_update_apply_command', { finishDesktop: true }), /changed/i);
  assert.equal(sha(target), result.legacySha256); assert.equal((await live()).pid, before.pid);
  const repair = fs.openSync(manifest.executable, 'r+'); fs.writeSync(repair, byte, 0, 1, 0); fs.closeSync(repair);
  assert.equal(sha(manifest.executable), manifest.sha256);
  check('The real finish command refused a same-size tampered executable before closing the old desktop');
  if (!repeating) await until(() => restart().isEnabled());
  if (!repeating) await shot('restart-ready-desktop'); await pageCheck('update desktop'); await metrics(390, 844); if (!repeating) await shot('restart-ready-phone'); await pageCheck('update phone');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true); await metrics(1440, 900);
  await finishRestart(prepared.manifest); await until(() => sha(target) === manifest.sha256, 90000, 'legacy swap');
  await connect(); await ready();
  await until(async () => (await page.evaluate(() => window.__TAURI_INTERNALS__.invoke('desktop_shell_status'))).canRollBack);
  assert.equal((await live()).pid, before.pid); check(repeating ? 'Identical executable bytes were swapped with a new receipt and rollback copy' : 'The old shell exited through its existing API; new helper swapped only its executable');
  await updates();
  const rollbackPid = repeating ? ownedDesktopPids()[0] : null;
  await page.getByRole('button', { name: 'Go back to the previous desktop', exact: true }).click().catch(() => {});
  if (repeating) await until(() => { const ids = ownedDesktopPids(); return ids.length === 1 && ids[0] !== rollbackPid; }, 90000, 'rollback process for identical executable');
  await until(() => sha(target) === result.legacySha256, 90000, 'desktop rollback'); await connect(); await ready();
  assert.equal((await live()).pid, before.pid); check('Owner rollback restored the exact previous executable; service PID unchanged');
  await updates(); if (!repeating) await until(() => restart().isEnabled()); await finishRestart(prepared.manifest);
  await until(() => sha(target) === manifest.sha256, 90000, 'forward swap'); await connect(); await ready();
  const chat = page.getByText('Sample recovery conversation', { exact: true }); await chat.first().click();
  await page.locator('.nx-thread [data-thread-block]').first().waitFor();
  const composer = page.locator('textarea[data-neyvia-draft-key]'); await composer.fill('Keep this unsent draft, including its last character!');
  await page.locator('.nx-thread.nx-scroll').evaluate(element => { element.scrollTop = Math.max(0, element.scrollHeight - element.clientHeight - 900); element.dispatchEvent(new Event('scroll')); });
  await pause(700);
  const position = await page.evaluate(() => ({ chat: new URLSearchParams(location.search).get('chat'), top: document.querySelector('.nx-thread.nx-scroll').scrollTop,
    draft: document.querySelector('textarea[data-neyvia-draft-key]').value }));
  await shot('chat-before-crash');
  result.crashes = [];
  for (let take = 1; take <= 3; take++) {
  // Kill only this hidden window's renderer, like an OS renderer failure.
  const renderers = spawnSync('pwsh', ['-NoProfile', '-NonInteractive', '-Command',
    `$env:NEYVIA_UI_STATE_ROOT=$null; $env:NEYVIA_UI_BACKEND_URL=$null; Get-CimInstance Win32_Process -Filter "Name='msedgewebview2.exe'" | Where-Object { $_.CommandLine -like '*${root.replaceAll("'", "''")}*webview-profile*' -and $_.CommandLine -like '*--type=renderer*' } | ForEach-Object { $_.ProcessId }`],
    { windowsHide: true, encoding: 'utf8' });
  const rendererIds = renderers.stdout.trim().split(/\s+/).map(Number).filter(Boolean); assert.equal(rendererIds.length, 1);
  const started = Date.now(); spawnSync('taskkill', ['/PID', String(rendererIds[0]), '/F'], { windowsHide: true, stdio: 'ignore' });
  // A crashed Playwright Page stays marked crashed. Attach a fresh observer to
  // the window's new renderer, without navigating it from the test.
  await connect();
  const reconnectMs = await until(async () => await page.getByText('Reconnecting to Neyvia', { exact: true }).isVisible() && Date.now() - started, 10000, 'native reconnect paint');
  if (take === 1) await shot('native-reconnecting'); assert.ok(reconnectMs <= 2000, `Reconnect took ${reconnectMs} ms`);
  await ready();
  await until(async () => await page.locator('textarea[data-neyvia-draft-key]').inputValue() === position.draft && await page.locator('.nx-thread.nx-scroll').evaluate((element, top) => Math.abs(element.scrollTop - top) < 3, position.top));
  assert.equal(await page.evaluate(() => new URLSearchParams(location.search).get('chat')), position.chat);
  check('Renderer crash restored the same chat, visible message and exact unsent draft', { reconnectMs, top: position.top });
  result.crashes.push({ take, reconnectMs, chat: position.chat, scrollTop: position.top, exactDraft: true });
  }
  await shot('chat-restored-desktop'); await pageCheck('chat desktop'); await metrics(390, 844); await shot('chat-restored-phone'); await pageCheck('chat phone');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), true);
  assert.equal((await live()).pid, before.pid); check('Backend PID stayed unchanged through both swaps, rollback and renderer death');
  assert.deepEqual(result.pageErrors || [], []);
  result.ok = true;
} catch (error) { result.error = String(error.stack || error); console.error(result.error); process.exitCode = 1;
  if (!page && browser) page = browser.contexts().flatMap(context => context.pages())[0];
  if (page) { result.failureUrl = page.url(); await shot('failure').catch(() => {}); }
} finally {
  fs.writeFileSync(privateReceipt, JSON.stringify(result, null, 2));
  fs.writeFileSync(path.join(out, 'verification.json'), JSON.stringify({ ...result, root: '<disposable-state>',
    ...(result.error ? { error: result.error.replaceAll(repo, '<workspace>') } : {}) }, null, 2));
  if (browser) await browser.close().catch(() => {});
  // Only this disposable installation and backend; never a global process-name kill.
  const script = `$env:NEYVIA_UI_STATE_ROOT=$null; $env:NEYVIA_UI_BACKEND_URL=$null; Get-CimInstance Win32_Process | Where-Object { $_.ExecutablePath -eq '${target.replaceAll("'", "''")}' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }`;
  spawnSync('pwsh', ['-NoProfile', '-NonInteractive', '-Command', script], { windowsHide: true, stdio: 'ignore' });
  const cleanup = `$env:NEYVIA_UI_STATE_ROOT=$null; $env:NEYVIA_UI_BACKEND_URL=$null; $job=Get-Content -LiteralPath '${repo.replaceAll("'", "''")}/.agent_control/neyvia-update/port-${port}/apply.json' -Raw | ConvertFrom-Json; $worker=Get-CimInstance Win32_Process -Filter "ProcessId=$($job.pid)"; if ($worker.CommandLine -like '*${repo.replaceAll("'", "''")}*apply_update.py*worker*--port ${port}*') { taskkill /PID $job.pid /T /F | Out-Null }`;
  spawnSync('pwsh', ['-NoProfile', '-NonInteractive', '-Command', cleanup], { windowsHide: true, stdio: 'ignore' });
  if (backend && backend.exitCode === null) spawnSync('taskkill', ['/PID', String(backend.pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' });
}
