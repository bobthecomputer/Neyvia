import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { createInterface } from 'node:readline';
import { mkdir, writeFile } from 'node:fs/promises';
import path from 'node:path';
import { chromium } from 'playwright';

// Run against an explicitly started, disposable source backend, never production.
const origin = process.argv[2];
const stateRoot = process.argv[3];
assert(origin && stateRoot, 'Usage: node scripts/check_preview_permission.mjs <loopback origin> <disposable state root>');
assert(['127.0.0.1', 'localhost'].includes(new URL(origin).hostname));
const evidence = '.agent_control/project-wall';
await mkdir(evidence, { recursive: true });
const browser = await chromium.launch({ executablePath: 'C:/Program Files/Google/Chrome/Application/chrome.exe' });
const child = spawn('python', ['-m', 'grant_agent.neyvia_mcp_stdio', '--root', stateRoot, '--read-only'], {
  env: { ...process.env, PYTHONPATH: path.resolve('src'), NEYVIA_UI_BACKEND_URL: origin }, windowsHide: true,
});
const pending = new Map();
let nextId = 0;
createInterface({ input: child.stdout }).on('line', line => {
  const response = JSON.parse(line);
  const handler = pending.get(response.id);
  if (handler) { pending.delete(response.id); handler(response); }
});
child.stderr.on('data', () => {});
function cl(lines, scopeTools) {
  const id = ++nextId;
  return new Promise(resolve => {
    pending.set(id, response => {
      assert(!response.error, JSON.stringify(response.error));
      resolve(response.result.structuredContent);
    });
    child.stdin.write(JSON.stringify({ jsonrpc: '2.0', id, method: 'tools/call', params: {
      name: 'neyvia.cl', arguments: { lines, ...(scopeTools ? { scopeTools } : {}) },
    } }) + '\n');
  });
}
try {
  const context = await browser.newContext({ serviceWorkers: 'block' });
  const auth = await context.request.post(origin + '/api/auth/local-session', { data: {}, headers: { Origin: origin } });
  assert(auth.ok(), 'Scoped local authentication failed');
  const page = await context.newPage();
  await page.goto(origin + '/control');
  const skip = page.getByRole('button', { name: 'Skip setup', exact: true });
  await page.waitForTimeout(2500);
  if (await skip.isVisible()) await skip.click();
  await page.screenshot({ path: evidence + '/permission-before.png' });
  const shown = await cl("G: pane.observe().mounted == True and pane.observe().visible == True and pane.observe().kind == 'preview'\nrun neyvia.show-pane(kind='preview', target='')\ndone()");
  assert(!shown.results.some(row => row.status === 'ask'), 'Opening Preview requested a mutation grant');
  await page.waitForTimeout(8000);
  const observed = await cl('pane.observe()');
  await page.screenshot({ path: evidence + '/permission-preview.png' });
  await writeFile(evidence + '/permission-observed.json', JSON.stringify({ shown, observed }, null, 2));
  const row = observed.results.find(row => row.name?.endsWith('pane.observe'));
  const pane = row?.result?.result || row?.result;
  // A missing screen helper must remain a truthful refusal, not a fake live ACK.
  await page.getByText('Preview', { exact: true }).first().waitFor({ state: 'visible' });
  const helperUnavailable = await page.getByRole('button', { name: 'Set up the helper', exact: true }).isVisible();
  assert((pane?.mounted && pane?.visible && pane?.kind === 'preview') || helperUnavailable,
    'Preview has neither a live renderer nor an understandable helper setup state');
  const denied = await cl("G: pane.observe().visible == True\npane.show(kind='terminal', target='echo unauthorized')");
  assert(denied.results.some(row => row.status === 'ask'), 'Terminal pane permission unexpectedly changed');
  const scoped = await cl("G: pane.observe().visible == True\npane.show(kind='preview', target='')", ['neyvia.pane.observe']);
  assert(scoped.ok === false && JSON.stringify(scoped).includes('scope'), 'Adapter scope was bypassed');
  const receipt = { opening: 'no_approval', renderer: pane, helperUnavailable, terminal: 'still_requires_grant', adapterScope: 'enforced',
    body: (await page.locator('body').innerText()).slice(-3000), published: false };
  await writeFile(evidence + '/permission-receipt.json', JSON.stringify(receipt, null, 2));
  console.log(JSON.stringify({ opening: receipt.opening, helperUnavailable, mounted: pane.mounted, visible: pane.visible,
    terminal: receipt.terminal, adapterScope: receipt.adapterScope }));
} finally {
  child.stdin.end();
  child.kill();
  await browser.close();
}
