// Executable UI contract observer. Uses production attention HTTP handlers and bus
// in disposable state; unrelated shell bootstrap responses are explicitly scoped.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdir, readFile, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { createHash } from 'node:crypto';
const repo = resolve(fileURLToPath(new URL('..', import.meta.url)));
const sourcePaths = ['web/src/neyvia/next/nxNotifications.js', 'web/src/neyvia/next/NxNotifications.jsx', 'web/src/neyvia/next/nxNotifications.css', 'web/src/neyvia/next/nxBus.js', 'web/src/neyvia/next/NxShell.jsx', 'web/src/neyvia/next/NxToasts.jsx', 'web/src/neyvia/next/nxOsStore.js', 'web/src/neyvia/next/NxSettings.jsx', 'web/src/neyvia/next/nxSettingsIndex.js', 'src/grant_agent/neyvia_notify.py', 'src/grant_agent/neyvia_ui_api.py'];
const hashes = () => Promise.all(sourcePaths.map(async path => [path, createHash('sha256').update(await readFile(resolve(repo, path))).digest('hex')])).then(Object.fromEntries);
const sourceBefore = await hashes();
const assignedRoot = process.env.NEYVIA_PROOF_STATE_ROOT;
const root = assignedRoot ? resolve(assignedRoot, 'notify-b') : resolve(process.env.NEYVIA_NOTIFY_PROOF_ROOT || resolve(tmpdir(), 'neyvia-notify-b'));
assert.ok(assignedRoot || root.startsWith(resolve(tmpdir())) || process.env.NEYVIA_NOTIFY_PROOF_ROOT);
const portMap = JSON.parse(process.env.NEYVIA_PROOF_PORT_MAP || 'null');
const allowed = JSON.parse(process.env.NEYVIA_PROOF_ALLOWED_PORTS || '[]');
function listener(role, standalone) {
  if (assignedRoot || portMap) {
    const port = portMap?.[role];
    assert.ok(Number.isInteger(port) && allowed.includes(port)
      && ((port >= 49081 && port <= 49089) || (port >= 48871 && port <= 48889)), 'Missing assigned notification port');
    return port;
  }
  const port = Number(standalone || role);
  assert.ok(Number.isInteger(port) && port >= 48400 && port <= 48499);
  return port;
}
const backendPort = listener(48475, process.env.NEYVIA_NOTIFY_BACKEND_PORT);
const uiPort = listener(48476, process.env.NEYVIA_NOTIFY_UI_PORT);
assert.notEqual(backendPort, uiPort);
await mkdir(root, { recursive: true });
const scratch = resolve(root, `state-${Date.now()}`);
await mkdir(scratch, { recursive: true });
const python = String.raw`
import sys, os, json, time
from pathlib import Path
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs
from types import SimpleNamespace
repo, root, port = Path(sys.argv[1]), Path(sys.argv[2]), int(sys.argv[3])
sys.path.insert(0, str(repo / 'src'))
os.environ['NEYVIA_UI_STATE_ROOT'] = str(root)
from grant_agent.ui_command_bus import bus_for
from grant_agent.neyvia_notify import raise_attention, notifier
from grant_agent.neyvia_ui_api import serve
from grant_agent.neyvia_workspace_tools import workspace_for
from grant_agent.neyvia_settings import get
from grant_agent.delivery_receipt import record_delivery_receipt, web_push_status, ntfy_status
from dataclasses import asdict
bus = bus_for(root)
bus.put('settings', {'notifications': {'webPush': False}})
backend = SimpleNamespace(root=root, username='notify-observer', authenticated_session=lambda h: {'username':'notify-observer'})
receipts = []
stream = {'paused':False}
class Handler(SimpleHTTPRequestHandler):
    protocol_version = 'HTTP/1.1'
    def log_message(self, *args): pass
    def answer(self, value, status=200):
        body = json.dumps({'ok':status < 400, 'data':value}).encode()
        self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
    def body(self): return json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or b'{}')
    def do_GET(self):
        parsed=urlparse(self.path); path=parsed.path
        if path == '/health': return self.answer({'ready':True})
        if path == '/api/ui/events':
            if stream['paused']: return self.answer({'paused':True},503)
            query=parse_qs(parsed.query); cursor=int(query.get('cursor',[0])[0])
            if query.get('poll'): return self.answer({'events':bus.since(cursor)})
            self.send_response(200); self.send_header('Content-Type','text/event-stream'); self.send_header('Cache-Control','no-cache'); self.end_headers()
            try:
                while True:
                    if stream['paused']:
                        self.close_connection=True
                        return
                    rows=bus.since(cursor)
                    for row in rows:
                        cursor=int(row['id']); self.wfile.write(('event: ui\ndata: '+json.dumps(row)+'\n\n').encode())
                    if not rows: self.wfile.write(b': keepalive\n\n')
                    self.wfile.flush(); time.sleep(.1)
            except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError): return
        if path.startswith('/api/ui/attention'): return serve(backend,self,parsed,'GET')
        if path == '/_proof/receipts': return self.answer(receipts)
        if path == '/api/ui/state': return self.answer({'sessions':{}, 'projects':{}})
        if path == '/api/nightshift/tasks': return self.answer({'tasks':[]})
        if path == '/api/auth/status': return self.answer({'authenticated':True,'username':'notify-observer'})
        return self.answer({'error':'Unrelated capability is unavailable on the notification scratch backend'},503)
    def do_POST(self):
        parsed=urlparse(self.path); path=parsed.path
        if path.startswith('/api/ui/attention'): return serve(backend,self,parsed,'POST')
        body=self.body()
        if path == '/_proof/stream':
            stream['paused']=body['paused']
            return self.answer(stream)
        if path == '/_proof/raise':
            event=raise_attention(root,body['kind'],body['ref'],body['state'],body['title'],body.get('body',''),body.get('href','/control?view=new'),request_id=body.get('requestId'))
            # A direct bus delivery of the same event also proves duplicate suppression.
            if event: bus.emit('attention.raised',event)
            return self.answer(event)
        if path == '/_proof/emit': return self.answer(bus.emit(body['action'],body['payload']))
        if path == '/api/ui/ack': return self.answer({'ok':True})
        if path == '/api/backend':
            command=body.get('command'); payload=body.get('payload',{})
            if command == 'settings_get_command': return self.answer(get(workspace_for(root)))
            if command == 'get_web_push_status_command': return self.answer(web_push_status(root))
            if command == 'get_ntfy_status_command': return self.answer(ntfy_status(root))
            if command == 'record_delivery_receipt_command':
                receipts.append(payload)
                return self.answer(asdict(record_delivery_receipt(root,mission_id=payload.get('missionId',''),channel=payload['channel'],destination='scratch-browser',event_kind=payload.get('eventKind',''),event_message=payload.get('eventMessage',''),status=payload['status'],error_message=payload.get('errorMessage',''))))
            if command in {'connected_sessions_list_command', 'list_connected_sessions_command'}: return self.answer({'sessions':[], 'items':[]})
            return self.answer({'error':'Unrelated capability is unavailable on the notification scratch backend'},503)
        return self.answer({})
ThreadingHTTPServer(('127.0.0.1',port),Handler).serve_forever()
`;
const serverPath = resolve(root, 'scratch-backend.py');
await writeFile(serverPath, python);
const service = spawn(process.env.NEYVIA_SYSTEM_PYTHON || 'python', ['-u', serverPath, repo, scratch, String(backendPort)], { cwd: repo, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'] });
let serviceLog = '';
service.stdout.on('data', chunk => { serviceLog += chunk; }); service.stderr.on('data', chunk => { serviceLog += chunk; });
const report = { schema: 'neyvia.notify-b.ui-receipt.v1', startedAt: new Date().toISOString(), scratch, ports: { backendPort, uiPort }, boundary: 'Headless next shell with a controlled browser clock for batching and expiry; production NOTIFY-A attention/settings HTTP handlers, durable SQLite and UICommandBus. Unrelated shell bootstrap data is disposable. Browser Notification and AudioContext are instrumented; Windows notification UI and external phone delivery are not exercised.', checks: [], screenshots: [], errors: [] };
const check = (contract, observed) => { assert.ok(observed.ok, JSON.stringify(observed)); report.checks.push({ contract, ...observed }); };
const base = `http://127.0.0.1:${backendPort}`;
const data = json => json.data ?? json;
const post = async (path, body) => { const response = await fetch(base + path, { method: 'POST', headers: { 'content-type': 'application/json', connection: 'close' }, body: JSON.stringify(body) }); const json = await response.json(); assert.ok(response.ok && json.ok, JSON.stringify(json)); return json.data; };
let vite, browser;
export async function self_check() {
  for (let attempt = 0; ; attempt++) {
    try { if ((await fetch(base + '/health', { headers: { connection: 'close' } })).ok) break; } catch {}
    if (attempt > 200 || service.exitCode !== null) throw new Error('Scratch backend failed: ' + serviceLog);
    await new Promise(done => setTimeout(done, 100));
  }
  process.env.FLUXIO_WEB_BACKEND_URL = base;
  const { createServer } = await import('vite');
  vite = await createServer({ configFile: resolve(repo, 'vite.config.mjs'), logLevel: 'silent', server: { host: '127.0.0.1', port: uiPort, strictPort: true, open: false } });
  await vite.listen();
  browser = await chromium.launch({ channel: 'chrome', headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 960 }, reducedMotion: 'reduce' });
  context.setDefaultTimeout(7500);
  await context.addInitScript(() => {
    window.__notifyCalls = []; window.__permissionRequests = 0; window.__tones = [];
    class NotificationRecorder {
      static permission = 'granted';
      static async requestPermission() { window.__permissionRequests++; return this.permission; }
      constructor(title, options) { window.__notifyCalls.push({ title, ...options }); window.__lastNotification = this; }
      close() {}
    }
    window.Notification = NotificationRecorder;
    class AudioRecorder {
      state = 'running'; currentTime = 1; destination = {};
      async resume() {} async close() {}
      createOscillator() { const tone = { type: '', frequency: {}, connect() {}, disconnect() {}, start() { window.__tones.push(this.frequency.value); }, stop() { this.onended?.(); } }; return tone; }
      createGain() { return { gain: { setValueAtTime() {}, linearRampToValueAtTime() {}, exponentialRampToValueAtTime() {} }, connect() {}, disconnect() {} }; }
    }
    window.AudioContext = AudioRecorder;
  });
  const url = `http://127.0.0.1:${uiPort}/control?preview-control=1&ui=next`;
  let page = await context.newPage();
  page.on('pageerror', error => report.errors.push(error.message));
  await page.goto(url); await page.getByRole('button', { name: /^Notifications,/ }).waitFor({ timeout: 30000 });
  await page.waitForFunction(() => Object.keys(localStorage).some(key => key.startsWith('nx.attention.') && JSON.parse(localStorage[key]).cursor === '0'));
  check('notify.permission', { name: 'No permission prompt on load', ok: await page.evaluate(() => window.__permissionRequests === 0) });
  await page.close();
  const closed = [];
  for (const [kind, title] of [['mission', 'Campaign files are ready'], ['nightshift', 'Night Shift finished'], ['workflow', 'Weekly review prepared']]) closed.push(await post('/_proof/raise', { kind, state: 'done', ref: `closed-${kind}`, title, body: 'The saved result is ready for your review.', href: '/control?view=new' }));
  page = await context.newPage(); page.on('pageerror', error => report.errors.push(error.message));
  await page.goto(url); await page.getByRole('button', { name: 'Notifications, 3 new updates', exact: true }).waitFor({ timeout: 12000 });
  await page.waitForTimeout(600);
  check('notify.catchup', { name: 'One bell summarizes all three missed updates, no individual history toasts', ok: await page.locator('.nx-toast-away, .nx-toast[data-notice-id^="attention-"]').count() === 0 && await page.getByRole('button', { name: 'Notifications, 3 new updates', exact: true }).count() === 1 });
  await page.getByRole('button', { name: 'Notifications, 3 new updates', exact: true }).click();
  const panel = page.getByRole('dialog', { name: 'Notifications', exact: true });
  await panel.waitFor();
  check('notify.centre', { name: 'Newest first, titles and bodies visible', ok: await panel.locator('.nx-notification-row').count() === 3 && (await panel.locator('.nx-notification-title').allTextContents())[0] === closed.at(-1).title });
  await page.screenshot({ path: resolve(root, 'centre-catchup.png') }); report.screenshots.push('centre-catchup.png');
  await panel.locator('.nx-notification-open').filter({ hasText: closed.at(-1).title }).click();
  await page.getByRole('button', { name: 'Notifications, 2 new updates', exact: true }).waitFor();
  const feed = data(await (await fetch(base + '/api/ui/attention?since=0')).json());
  check('notify.centre', { name: 'Opening follows href and marks read on backend', ok: page.url().includes('view=new')
    && feed.events.find(row => row.id === closed.at(-1).id)?.read && feed.events.filter(row => !row.read).length === 2 });
  await page.getByRole('button', { name: 'Notifications, 2 new updates', exact: true }).click();
  await panel.getByRole('button', { name: 'Notification options', exact: true }).click(); await page.getByRole('menuitem', { name: 'Mark all as read', exact: true }).click();
  await page.getByRole('button', { name: 'Notifications, nobody needs you', exact: true }).waitFor();
  await panel.getByRole('button', { name: 'Notification options', exact: true }).click(); await page.getByRole('menuitem', { name: 'Choose what reaches you', exact: true }).click();
  const settings = page.locator('#nx-set-sec-notifications'); await settings.waitFor();
  await settings.scrollIntoViewIfNeeded();
  await settings.getByRole('switch', { name: 'Missions: On this desktop', exact: true }).uncheck();
  await settings.getByRole('switch', { name: 'Missions: On this desktop', exact: true }).check();
  await settings.getByRole('switch', { name: 'Missions: Play a sound', exact: true }).check();
  check('notify.permission', { name: 'Only the Settings switch requests permission', ok: await page.evaluate(() => window.__permissionRequests === 1) });
  await settings.getByRole('switch', { name: 'Jobs: In Neyvia', exact: true }).uncheck();
  await settings.getByRole('switch', { name: 'Missions: On your phone', exact: true }).click();
  await page.waitForFunction(() => document.querySelector('[aria-label="Missions: On your phone"]')?.checked === true);
  const settingsResponse = data(await (await fetch(base + '/api/ui/attention/settings')).json());
  check('notify.settings', { name: 'Phone switch persisted through production settings handler', ok: Boolean(settingsResponse.settings.kinds.mission.phone ?? settingsResponse.settings.kinds.mission.failed) });
  await page.screenshot({ path: resolve(root, 'settings-desktop.png') }); report.screenshots.push('settings-desktop.png');
  await page.clock.install();
  await page.reload(); await page.getByRole('button', { name: /^Notifications,/ }).waitFor();
  await page.getByRole('button', { name: /^Notifications,/ }).click(); await panel.getByRole('button', { name: 'Notification options', exact: true }).click(); await page.getByRole('menuitem', { name: 'Choose what reaches you', exact: true }).click(); await settings.waitFor();
  check('notify.settings', { name: 'Device and phone choices survive reload', ok: await settings.getByRole('switch', { name: 'Missions: On this desktop', exact: true }).isChecked() && !(await settings.getByRole('switch', { name: 'Jobs: In Neyvia', exact: true }).isChecked()) && await settings.getByRole('switch', { name: 'Missions: On your phone', exact: true }).isChecked() });
  await page.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => true }); });
  const failed = await post('/_proof/raise', { kind: 'mission', state: 'failed', ref: 'visible-failure', title: 'Campaign needs a repair', body: 'The image export failed; your saved work is safe.', href: '/control?view=new' });
  await page.waitForFunction(() => window.__notifyCalls.length === 1);
  await page.locator('[data-nx-away-line]').waitFor();
  await page.clock.fastForward(12500);
  const calls = await page.evaluate(() => ({ notifications: window.__notifyCalls, tones: window.__tones }));
  check('notify.hidden', { name: 'Hidden-tab Notification and exactly two tones, duplicates suppressed', ok: calls.notifications.length === 1 && calls.notifications[0].title === failed.title && JSON.stringify(calls.tones) === '[660,880]', observed: calls });
  check('notify.toasts', { name: 'Failure stays beyond normal toast lifetime with Open', ok: await page.locator('[data-nx-away-line]').locator('.nx-toast-away-open').count() === 1 });
  await page.locator('[data-nx-away-line]').getByRole('button', { name: 'Dismiss' }).click();
  await page.evaluate(() => { Object.defineProperty(document, 'hidden', { configurable: true, get: () => false }); });
  const done = await post('/_proof/raise', { kind: 'workflow', state: 'done', ref: 'live-done', title: 'Review exported', body: 'The export is ready.' });
  await page.waitForFunction(id => Object.keys(localStorage).some(key => key.startsWith('nx.attention.') && JSON.parse(localStorage[key]).events.some(row => row.id === id)), done.id);
  await page.clock.fastForward(120500);
  await page.locator('[data-nx-away-line]').waitFor();
  await page.clock.fastForward(10500);
  check('notify.toasts', { name: 'Completion toast auto-dismisses', ok: await page.locator('[data-nx-away-line]').count() === 0 });
  await post('/_proof/emit', { action: 'notify', payload: { source: 'reminder', message: 'Existing bus toast still works', level: 'info' } });
  await page.getByText('Existing bus toast still works', { exact: true }).waitFor();
  check('notify.toasts', { name: 'Existing bus notices still render', ok: true });
  await post('/_proof/stream', { paused: true });
  await page.waitForTimeout(400);
  for (const kind of ['mission', 'workflow']) await post('/_proof/raise', { kind, state: 'done', ref: `reconnect-${kind}`, title: `${kind} returned after reconnect`, body: 'The work finished during a connection interruption.' });
  await post('/_proof/stream', { paused: false });
  await page.waitForFunction(() => Object.keys(localStorage).some(key => key.startsWith('nx.attention.') && JSON.parse(localStorage[key]).events.filter(row => row.ref.startsWith('reconnect-')).length === 2));
  await page.clock.fastForward(120500);
  await page.locator('[data-nx-away-line]').filter({ hasText: '2 updates ready' }).waitFor();
  check('notify.catchup', { name: 'Open-page stream reconnect produces one summary without individual replay toasts', ok: await page.locator('.nx-toast').filter({ hasText: 'returned after reconnect' }).count() === 0 });
  await post('/_proof/raise', { kind: 'nightshift', state: 'needs_you', ref: 'approval-needed', requestId: 'scratch-choice', title: 'Choose the next step', body: 'The next step needs your decision.' });
  await page.locator('[data-notice-id="attention-choices"]').getByRole('button', { name: 'Open question', exact: true }).waitFor();
  check('notify.toasts', { name: 'Needs-you alert stays openable', ok: true });
  await page.getByRole('button', { name: /^Notifications,/ }).click();
  await panel.waitFor(); await page.screenshot({ path: resolve(root, 'centre-states.png') }); report.screenshots.push('centre-states.png');
  await page.setViewportSize({ width: 390, height: 844 }); await page.screenshot({ path: resolve(root, 'centre-phone.png') }); report.screenshots.push('centre-phone.png');
  check('notify.centre', { name: 'Phone panel stays in viewport', ok: await panel.evaluate(el => { const r = el.getBoundingClientRect(); return r.left >= 0 && r.right <= innerWidth && r.bottom <= innerHeight; }) });
  await page.keyboard.press('Escape');
  check('notify.centre', { name: 'Phone window controls do not overlap notification bell', ok: await page.evaluate(() => { const bell = document.querySelector('.nx-notification-bell').getBoundingClientRect(); return [...document.querySelectorAll('.nx-stage-head button')].filter(el => el.getBoundingClientRect().width).every(el => { const r = el.getBoundingClientRect(); return r.right <= bell.left || r.left >= bell.right || r.bottom <= bell.top || r.top >= bell.bottom; }); }) });
  await page.setViewportSize({ width: 1440, height: 960 });
  await settings.getByRole('switch', { name: 'Missions: On this desktop', exact: true }).uncheck();
  await page.evaluate(() => { Notification.permission = 'denied'; });
  await settings.getByRole('switch', { name: 'Missions: On this desktop', exact: true }).click();
  await settings.getByRole('alert').filter({ hasText: 'Desktop notifications are blocked' }).first().waitFor();
  check('notify.permission', { name: 'Permission refusal keeps the switch off and explains recovery', ok: !(await settings.getByRole('switch', { name: 'Missions: On this desktop', exact: true }).isChecked()) });
  const receipts = await (await fetch(base + '/_proof/receipts')).json();
  check('notify.hidden', { name: 'Notification delivery recorded by existing receipt command', ok: receipts.data.some(row => row.channel === 'browser_notification' && row.status === 'delivered') });
  assert.deepEqual(report.errors, []);
  report.ok = true;
}
try { await self_check(); }
catch (error) { report.ok = false; report.failure = [error.stack, error.cause?.message, service.exitCode == null ? '' : 'Scratch service exit ' + service.exitCode].filter(Boolean).join('\n'); if (browser) { const pages = browser.contexts().flatMap(context => context.pages()); if (pages.length) await pages.at(-1).screenshot({ path: resolve(root, 'failure.png') }).catch(() => {}); } process.exitCode = 1; }
finally {
  report.sourceSha256 = await hashes();
  report.sourceStable = JSON.stringify(sourceBefore) === JSON.stringify(report.sourceSha256);
  if (!report.sourceStable) { report.ok = false; report.failure = 'Source changed during the observer; rerun against the current files.'; process.exitCode = 1; }
  report.contracts = ['notify.catchup', 'notify.centre', 'notify.permission', 'notify.settings', 'notify.hidden', 'notify.toasts'].map(id => ({ id, status: report.ok && report.checks.some(check => check.contract === id) ? 'passed' : 'failed' }));
  report.status = report.ok ? 'passed' : 'failed';
  report.finishedAt = new Date().toISOString();
  report.receipt = resolve(root, 'receipt.json');
  await writeFile(report.receipt, JSON.stringify(report, null, 2));
  await writeFile(resolve(root, 'scratch-backend.log'), serviceLog);
  await browser?.close(); await vite?.close(); service.kill();
  if (!process.env.NEYVIA_NOTIFY_QUIET) console.log(JSON.stringify(report, null, 2));
}
export { report as notificationReport };
