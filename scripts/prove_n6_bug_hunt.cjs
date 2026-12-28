/* Built-UI release receipts on an explicitly supplied scratch service.
 * Usage: node scripts/prove_n6_bug_hunt.cjs http://127.0.0.1:48500
 * Microphone timing is a finite fixture, not real speech recognition.
 */
const { chromium } = require('playwright');
const fs = require('node:fs');
const path = require('node:path');
const assert = require('node:assert/strict');
const base = process.argv[2] || 'http://127.0.0.1:48500';
const out = path.resolve(__dirname, '../proof/n6-cloud/bug-hunt');
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const report = { base, build: 'web/dist', checks: [], diagnostics: [], screenshots: [] };
fs.mkdirSync(out, { recursive: true });
async function screenshot(page, name) {
  const file = path.join(out, name + '.png');
  await page.screenshot({ path: file, fullPage: true });
  report.screenshots.push(path.relative(out, file));
}
async function theme(page, name, expected) {
  await page.getByRole('button', { name: 'Settings', exact: true }).click();
  await page.getByRole('radio', { name: new RegExp('^' + name + ':') }).click();
  await page.waitForFunction(value => document.querySelector('.nx')?.dataset.nxTheme === value, expected === 'north-star' ? 'star' : expected);
  await page.getByRole('button', { name: 'Close Settings', exact: true }).click();
  await page.getByRole('button', { name: 'Close Settings', exact: true }).waitFor({state:'hidden'});
  await pause(400);
}
function diagnose(page) {
  page.on('pageerror', e => report.diagnostics.push({ type: 'pageerror', message: e.message }));
  page.on('console', e => { if (['error', 'warning'].includes(e.type())) report.diagnostics.push({ type: e.type(), message: e.text() }); });
  page.on('response', async response => {
    if (response.status() >= 400) report.diagnostics.push({ type: 'http', status: response.status(), url: response.url(), body: (await response.text().catch(() => '')).slice(0, 600) });
  });
}
async function files(context) {
  const page = await context.newPage(); diagnose(page);
  await page.goto(base + '/control');
  await page.getByRole('button', { name: 'Home', exact: true }).click();
  const input = page.locator('input[type=file]').first();
  const file = n => ({ name: `file-${n}.txt`, mimeType: 'text/plain', buffer: Buffer.from(`document ${n}`) });
  await input.setInputFiles(Array.from({ length: 8 }, (_, i) => file(i)));
  await page.waitForFunction(() => document.querySelectorAll('.nx-filechip').length === 8);
  await page.evaluate(() => {
    const read = FileReader.prototype.readAsDataURL;
    FileReader.prototype.readAsDataURL = function(file) { setTimeout(() => read.call(this, file), 300); };
  });
  await input.setInputFiles([file(8), file(9)]);
  await input.setInputFiles([file(10), file(11)]);
  await pause(1100);
  assert.equal(await page.locator('.nx-filechip').count(), 10);
  assert.ok((await page.locator('body').innerText()).includes('Attach at most 10 files.'));
  // Every ID is independent: removing one similarly timed attachment removes exactly one.
  await page.getByRole('button', { name: 'Remove file-8.txt', exact: true }).click();
  assert.equal(await page.locator('.nx-filechip').count(), 9);
  report.checks.push({ id: 'files-overlap', ok: true, admitted: 10, afterRemovingOne: 9 });
  for (const [name, value] of [['Morning', 'light'], ['Forest', 'dark'], ['North Star', 'north-star']]) {
    await theme(page, name, value);
    await screenshot(page, `after-files-overlap-${value}`);
  }
  await page.reload();
  await page.locator('input[type=file]').first().setInputFiles([
    { name: 'export-25mb.csv', mimeType: 'text/csv', buffer: Buffer.alloc(25 * 1024 * 1024, 65) },
    { name: 'logs-16mb.txt', mimeType: 'text/plain', buffer: Buffer.alloc(16 * 1024 * 1024, 66) },
  ]);
  await pause(1100);
  assert.equal(await page.locator('.nx-filechip').count(), 1);
  assert.ok((await page.locator('body').innerText()).includes('Attached files can be at most 40 MB together.'));
  for (const [name, value] of [['Morning', 'light'], ['Forest', 'dark'], ['North Star', 'north-star']]) {
    await theme(page, name, value);
    await screenshot(page, `after-files-total-${value}`);
  }
  report.checks.push({ id: 'files-total', ok: true, admittedMB: 25, refusedMB: 16, limitMB: 40 });
  await page.setViewportSize({ width: 375, height: 812 });
  await page.getByRole('button', {name:'Chats',exact:true}).click();
  await page.getByRole('button', {name:'New chat',exact:true}).click();
  await page.locator('.nx-filechip').first().waitFor({state:'visible'});
  await pause(400);
  await screenshot(page, 'after-files-phone-375');
  const overflow = await page.evaluate(() => ({ width: innerWidth, document: document.documentElement.scrollWidth }));
  assert.equal(overflow.document, overflow.width);
  report.checks.push({ id: 'phone-no-horizontal-overflow', ok: true, ...overflow });
  await page.close();
}
async function microphone(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
  await context.request.post(base + '/api/auth/local-session');
  await context.addInitScript(() => {
    window.__micLog = [];
    class AC {
      state = 'running'; audioWorklet = { addModule: async () => {} };
      createMediaStreamSource() { return { connect() {}, disconnect() {} }; }
      resume() { return Promise.resolve(); } suspend() { return Promise.resolve(); } close() { return Promise.resolve(); }
    }
    window.AudioContext = AC;
    window.AudioWorkletNode = class { port = { onmessage: null, postMessage() {} }; };
    Object.defineProperty(navigator.mediaDevices, 'getUserMedia', { value: () => new Promise(resolve => {
      window.__resolveMic = () => { window.__micLog.push('permission-resolved'); resolve({ active: true, getTracks: () => [{ stop: () => window.__micLog.push('track-stopped') }] }); };
    }) });
  });
  const page = await context.newPage(); diagnose(page);
  const errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.route('**/api/ui/dictation/status*', route => route.fulfill({ json: { ok: true, data: { state: 'ready', languages: ['en'] } } }));
  await page.goto(base + '/control');
  await page.getByRole('button', { name: 'Home', exact: true }).click();
  const mic = page.locator('.nx-mic').first();
  await mic.click(); await page.waitForFunction(() => window.__resolveMic);
  await mic.click(); await page.keyboard.press('Escape');
  await page.evaluate(() => window.__resolveMic()); await pause(400);
  assert.deepEqual(errors, []);
  assert.ok((await mic.getAttribute('aria-label')).includes('Dictate'));
  await screenshot(page, 'after-mic-cancel');
  report.checks.push({ id: 'microphone-late-permission-cancel', ok: true, errors, log: await page.evaluate(() => window.__micLog), boundary: 'Controlled audio permission; production built UI and capture' });
  await context.close();
}
(async () => {
  const browser = await chromium.launch({ headless: true, executablePath: process.env.NEYVIA_PROOF_CHROMIUM || '/usr/bin/chromium', args: ['--no-sandbox'] });
  try {
    const context = await browser.newContext({ viewport: { width: 1440, height: 1000 } });
    const auth = await context.request.post(base + '/api/auth/local-session'); assert.equal(auth.status(), 200);
    await files(context); await microphone(browser);
    const response = await context.request.get(base + '/api/ui/claude-code/mod/catalog');
    assert.equal(response.status(), 200);
    const catalog = await response.json();
    const routes = new Set(catalog.data.tools.map(row => row.neyviaName));
    for (const name of ['neyvia.design.review', 'neyvia.permissions.status', 'neyvia.program.journey', 'neyvia.devices.handoff']) assert.ok(routes.has(name), name);
    report.checks.push({ id: 'authenticated-mod-catalog', ok: true, status: response.status(), tools: routes.size });
    const bootstrap = await context.request.get(base + '/api/ui/claude-code/mod/bootstrap?session=n6-owned-proof&run=n6-proof');
    assert.equal(bootstrap.status(), 200);
    report.checks.push({ id: 'authenticated-mod-bootstrap', ok: true, status: bootstrap.status() });
    await context.close(); report.ok = true;
  } finally {
    await browser.close(); fs.writeFileSync(path.join(out, 'after-browser.json'), JSON.stringify(report, null, 2) + '\n');
  }
  console.log(JSON.stringify({ ok: report.ok, checks: report.checks, diagnostics: report.diagnostics.length, screenshots: report.screenshots.length }, null, 2));
})().catch(error => { console.error(error); process.exitCode = 1; });
