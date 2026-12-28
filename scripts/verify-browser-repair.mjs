// Real owner HTTP routes, admitted Obscura, and the product's WebView2 runtime.
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { mkdirSync, openSync, closeSync, copyFileSync, readFileSync, writeFileSync } from 'node:fs';
import { createHash, randomUUID } from 'node:crypto';
import { resolve } from 'node:path';

const repo = resolve(import.meta.dirname, '..');
const port = Number(process.env.NEYVIA_BROWSER_REPAIR_PORT || 48668), enginePort = port === 48668 ? 48663 : 48664, base = `http://127.0.0.1:${port}`;
if (![48667,48668].includes(port)) throw Error('Use an explicitly owned browser proof port');
const home = resolve(repo, '.agent_control/browser-repair-20261112');
const auditEdges = process.argv.includes('--audit-edges');
const stateRoot = resolve(repo, `.agent_control/proofs/browser-repair-${port}-${Date.now()}-${randomUUID().slice(0,8)}`);
const staticRoot = resolve(process.env.NEYVIA_VERIFY_WEB || resolve(home, 'web'));
const proof = resolve(repo, 'proof/browser-repair-20261112');
const onlyEngine = process.argv.includes('--headless-only') ? 'obscura' : process.argv.includes('--native-only') ? 'webview2' : null;
mkdirSync(stateRoot, { recursive: true }); mkdirSync(proof, { recursive: true });
const python = process.env.NEYVIA_VERIFY_PYTHON || 'C:/Users/user/AppData/Local/Programs/Python/Python313/python.exe';
const binary = process.env.NEYVIA_BROWSER_PROOF_BINARY || 'D:/NeyviaRuns/rx-browser/build/target/release/browser-proof.exe';
const env = { ...process.env, PYTHONPATH: resolve(repo, 'src'), PYTHONUNBUFFERED: '1',
  NEYVIA_UI_STATE_ROOT: stateRoot, NEYVIA_UI_BACKEND_URL: base,
  NEYVIA_BROWSER_PROOF_SCOPE: 'FIX', NEYVIA_BROWSER_PROOF_PORTS: `${port},${enginePort}`,
  NEYVIA_PROOF_ALLOWED_PORTS: JSON.stringify([port, enginePort]),
  NEYVIA_TOOL_AUTO_UPDATE: '0', NEYVIA_COORDINATOR_AUTOSTART: '0',
  FLUXIO_WATCHDOG_AUTOSTART: '0', FLUXIO_LOCAL_SESSION_BOOTSTRAP: '1',
  NEYVIA_CONNECTED_SERVICE_PORT: String(port), NEYVIA_WEB_PORT: String(port) };
const report = { startedAt: new Date().toISOString(), base, stateRoot,
  scope: 'Disposable owner backend and real engines; no public service or installed app replacement', checks: [] };
report.sources = Object.fromEntries(['src/grant_agent/neyvia_browser.py','src/grant_agent/browser_obscura.py','src/grant_agent/browser_evaluate.py','src/grant_agent/browser_evaluate.js','src/grant_agent/cl/browser_effects.py','src-tauri/src/browser_runtime.rs','src-tauri/src/browser_projection.js','web/src/neyvia/next/NxBrowser.jsx','web/src/neyvia/next/NxBrowserParts.jsx'].map(path => [path,createHash('sha256').update(readFileSync(resolve(repo,path))).digest('hex')]));
if (onlyEngine !== 'obscura') report.nativeBinarySha256 = createHash('sha256').update(readFileSync(binary)).digest('hex');
let host, native, cookie;
const save = () => { const data=JSON.stringify(report,null,2)+'\n';writeFileSync(resolve(proof,auditEdges?`report-audit-${onlyEngine || 'both'}.json`:onlyEngine?`report-${onlyEngine}.json`:'report.json'),data);writeFileSync(resolve(stateRoot,'report.json'),data); };
const wait = ms => new Promise(r => setTimeout(r, ms));
async function hold() { await new Promise(resolve => { process.stdin.resume(); process.stdin.once('data', resolve); process.once('SIGINT', resolve); process.once('SIGTERM', resolve); }); }
function launch(executable, args, extra, name) {
  const log = openSync(resolve(stateRoot, name + '.log'), 'a');
  const child = spawn(executable, args, { cwd: repo, env: { ...env, ...extra }, windowsHide: true, stdio: ['ignore', log, log] });
  closeSync(log); child.on('error', error => { report.processError = error.message; save(); }); return child;
}
async function until(fn, timeout = 30000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) { const result = await fn(); if (result) return result; await wait(120); }
  throw Error('Expected browser transition did not complete');
}
async function request(op, args = {}) {
  const response = await fetch(base + '/api/ui/browser', { method: 'POST',
    headers: { 'Content-Type': 'application/json', Cookie: cookie, Origin: base }, body: JSON.stringify({ op, args }), signal: AbortSignal.timeout(45000) });
  return { status: response.status, body: await response.json() };
}
async function browser(op, args) {
  const response = await request(op, args);
  assert.equal(response.status, 200, JSON.stringify(response));
  assert.equal(response.body.ok, true, JSON.stringify(response.body)); return response.body;
}
async function complete(result) {
  if (!result.actionId || result.status === 'done') return result;
  return until(async () => { const row = await browser('action.get', { actionId: result.actionId });
    if (row.status === 'failed') throw Error(JSON.stringify(row)); return row.status === 'done' ? row : null; });
}
async function observe(tabId) {
  return until(async () => { const result = await complete(await browser('observe', { tabId }));
    const observation = result.result?.observation || result;
    return observation.revision && observation.readyState === 'complete' ? observation : null; });
}
async function evaluate(tabId, script, arg, timeoutMs = 5000) {
  const observation = await observe(tabId);
  const queued = await browser('evaluate', { tabId, revision: observation.revision, script, arg, timeoutMs });
  const result = await complete(queued); return result.result || result;
}
async function check(name, fn) {
  try { const evidence = await fn(); report.checks.push({ name, passed: true, evidence }); console.log('PASS ' + name); save(); return evidence; }
  catch (error) { report.checks.push({ name, passed: false, error: error.message }); save(); throw error; }
}

const bootstrap = String.raw`
import json,sys,uuid
from pathlib import Path
from http.server import ThreadingHTTPServer
from urllib.parse import urlsplit
root,static,port=Path(sys.argv[1]),Path(sys.argv[2]),int(sys.argv[3])
from grant_agent.proof_credential_guard import install,prepare_broker_fixture
install(root);prepare_broker_fixture(root)
from grant_agent.web_backend import FluxioWebBackend,make_handler,_json_response
from grant_agent.neyvia_browser import service_for
backend=FluxioWebBackend(root,static)
from grant_agent.neyvia_gateway import NeyviaToolGateway
from grant_agent.cl.protocol import Protocol
Base=make_handler(backend)
class Handler(Base):
 def do_POST(self):
  if self.path=='/fixture/cl':
   if not backend.authenticated_session(self):
    _json_response(self,401,{'ok':False});return
   body=json.loads(self.rfile.read(int(self.headers.get('Content-Length','0'))))
   # Each invocation proves a separate task. Reusing a completed caller retains
   # its earlier G checks, correctly refusing done after that page is reset.
   proof_protocol=Protocol(NeyviaToolGateway(root,allow_mutations=True,permission_mode='full-access',allowed_mutation_tools={'neyvia.browser.evaluate'},action_scope='browser-repair-proof-'+uuid.uuid4().hex),lazy_manuals=True)
   result=proof_protocol.run(body['lines'],scope_tools=['neyvia.browser.evaluate','neyvia.browser.observe','neyvia.browser.state','neyvia.browser.receipt'])
   _json_response(self,200,{'ok':result.get('ok'),'data':result});return
  super().do_POST()
 def do_GET(self):
  if self.path.startswith('/fixture/'):
   title='Browser repair check' if '/page' in self.path else 'Second browser page'
   ua=json.dumps(self.headers.get('User-Agent','')).replace('<','\\u003c')
   html='''<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1"><title>'''+title+'''</title><style>body{font:18px system-ui;max-width:740px;margin:48px auto;padding:24px;color:#152b23;background:#f4f9f5}input,button{font:inherit;padding:10px;margin:8px 0}pre{white-space:pre-wrap;overflow-wrap:anywhere}a{color:#166a51}</style></head><body><h1>'''+title+'''</h1><p>A real page for checking navigation, scripts, forms and handoff.</p><label>Note <input id="note" aria-label="Note"></label><button id="save" onclick="document.querySelector('#saved').textContent='Saved '+document.querySelector('#note').value">Save note</button><p id="saved">Ready</p><p><a href="/fixture/second">Open the second page</a></p><p>Browser identity:</p><pre id="identity"></pre><script>window.pageCanary=Math.random().toString(36);document.querySelector('#identity').textContent=JSON.stringify({requestUserAgent:UA,userAgent:navigator.userAgent,webdriver:navigator.webdriver});</script></body></html>'''.replace('requestUserAgent:UA','requestUserAgent:'+ua)
   if '/login' in self.path:
    html=html.replace('<label>Note', '<form id="login" method="post"><label>Email <input name="email" type="email" autocomplete="username" aria-label="Email"></label><label>Password <input name="password" type="password" autocomplete="current-password" aria-label="Password"></label><button type="submit">Sign in</button></form><label>Note')
   body=html.encode();self.send_response(200);self.send_header('Content-Type','text/html; charset=utf-8');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body);return
  super().do_GET()
server=ThreadingHTTPServer(('127.0.0.1',port),Handler)
print('READY',flush=True)
try:server.serve_forever(poll_interval=.1)
finally:
 service=service_for(root)
 if service.headless:service.headless.close()
 server.server_close()
`;

async function journey(engine) {
  const opened = await complete(await browser('tab.open', { url: base + '/fixture/page?engine=' + engine, engine }));
  const tabId = opened.tabId;
  await complete(await browser('tab.grant', { tabId, enabled: true }));
  if (engine === 'webview2') await complete(await browser('layout', { tabs: [{ tabId, x: 0, y: 0, width: 1180, height: 760, visible: true }] }));
  await check(engine + ': native browser identity in script and HTTP', async () => {
    const result = await evaluate(tabId, '() => ({ua:navigator.userAgent,webdriver:navigator.webdriver,identity:JSON.parse(document.querySelector("#identity").textContent),canary:window.pageCanary})');
    assert.ok(result.value.ua); assert.doesNotMatch(result.value.ua, /NeyviaAgent|Automation/);
    assert.doesNotMatch(result.value.identity.requestUserAgent, /NeyviaAgent|Automation/);
    return result.value;
  });
  await check(engine + ': awaited script with JSON argument', async () => {
    const result = await evaluate(tabId, 'async arg => {await new Promise(r=>setTimeout(r,5));return {answer:arg.value*2,title:document.title}}', { value: 21 });
    assert.equal(result.value.answer, 42); assert.equal(result.value.title, 'Browser repair check'); return result;
  });
  if (!process.argv.includes('--skip-agent')) await check(engine + ': agent tool exposes the same real script result', async () => {
    const observation = await observe(tabId);
    const script = '() => {document.title="Agent script checked"; return 42;}';
    const lines = `G checked: browser.observe(tabId=${JSON.stringify(tabId)})["title"] == "Agent script checked"\nbrowser.evaluate(tabId=${JSON.stringify(tabId)},script=${JSON.stringify(script)})\ndone("script checked")`;
    const response = await fetch(base + '/api/ui/tools/call', { method: 'POST',
      headers: { 'Content-Type': 'application/json', Cookie: cookie },
      body: JSON.stringify({ tool: 'neyvia.cl', arguments: { lines } }), signal: AbortSignal.timeout(30000) });
    const refusal = await response.json(); assert.equal(response.status, 200);
    assert.match(JSON.stringify(refusal), /Existing caller mutation grant required/);
    const authorized = await fetch(base + '/fixture/cl', { method: 'POST',
      headers: { 'Content-Type': 'application/json', Cookie: cookie }, body: JSON.stringify({ lines }), signal: AbortSignal.timeout(45000) });
    const body = await authorized.json();
    const value = body.data || body.result || body;
    assert.equal(value.ok, true, JSON.stringify(body).slice(-1800));
    assert.equal((await observe(tabId)).title, 'Agent script checked', JSON.stringify(body));
    await evaluate(tabId, '() => {document.title="Browser repair check";return document.title}');
    return { tool: 'neyvia.cl -> browser.evaluate', authorizedGrant: 'exact evaluate tool in disposable full-access caller', defaultCallerRefused: true, observerVerified: true, result: value };
  });
  await check(engine + ': failed script and rejected stale revision', async () => {
    const before = await observe(tabId);
    const queued = await request('evaluate', { tabId, revision: before.revision, script: '() => {throw Error("controlled script failure")}' });
    assert.equal(queued.status, 200);
    const outcome = queued.body.actionId && queued.body.status === 'queued' ? await until(async () => {
      const row = await browser('action.get', { actionId: queued.body.actionId }); return row.status === 'failed' ? row : null;
    }) : queued.body;
    assert.match(JSON.stringify(outcome), /controlled script failure/);
    const stale = await request('evaluate', { tabId, revision: 'stale', script: '() => 1' });
    assert.equal(stale.body.error.code, 'stale_projection'); return { scriptStatus: outcome.status, staleCode: stale.body.error.code };
  });
  await check(engine + ': takeover preserves page and stops scripts', async () => {
    const before = (await evaluate(tabId, '() => ({canary:window.pageCanary,note:document.querySelector("#note").value="unfinished draft"})')).value;
    await complete(await browser('tab.grant', { tabId, enabled: false }));
    const observation = await observe(tabId);
    const blocked = await request('evaluate', { tabId, revision: observation.revision, script: '() => 1' });
    assert.equal(blocked.body.error.code, 'tab_not_granted');
    await complete(await browser('tab.grant', { tabId, enabled: true }));
    const after = (await evaluate(tabId, '() => ({canary:window.pageCanary,note:document.querySelector("#note").value})')).value;
    assert.deepEqual(after, before); return { preservedPage: true, preservedDraft: after.note, refusal: blocked.body.error.code };
  });
  if (engine === 'webview2') await check('webview2: native page input pauses agent control', async () => {
    await evaluate(tabId, '() => {chrome.webview.postMessage(JSON.stringify({neyviaBrowserEvent:{type:"user_input"}}));return true;}');
    await until(async () => (await browser('state')).tabs.find(tab => tab.id === tabId)?.pausedByOwner === true);
    const paused = (await browser('state')).tabs.find(tab => tab.id === tabId);
    assert.equal(paused.agentGranted, false);
    await complete(await browser('tab.grant', { tabId, enabled: true }));
    return { nativeMainFrameEvent: true, pausedByOwner: paused.pausedByOwner, agentGranted: paused.agentGranted };
  });
  await check(engine + ': script timeout remains a failure and page recovers', async () => {
    const observation = await observe(tabId);
    const response = await request('evaluate', { tabId, revision: observation.revision, script: '() => new Promise(() => {})', timeoutMs: 150 });
    const result = response.body.actionId && response.body.status === 'queued' ? await until(async () => {
      const row = await browser('action.get', { actionId: response.body.actionId }); return row.status === 'failed' ? row : null;
    }) : response.body;
    assert.match(JSON.stringify(result), /timed out|timeout|evaluation_failed/i);
    assert.equal((await evaluate(tabId, '() => 6*7')).value, 42);
    return { status: result.status, recovered: true };
  });
  await check(engine + ': real form procedure compiles after verified effect', async () => {
    const response = await request('script.learn', { tabId, name: 'save-note-' + engine,
      steps: [{ target: { role: 'textbox', name: 'Note' }, action: 'fill', value: 'working browser' },
        { target: { role: 'button', name: 'Save note' }, action: 'click' }],
      checks: [{ path: '/text', contains: 'Saved working browser' }] });
    const result = response.body;
    if (!result.ok) {
      report.failedForm = result; save();
      console.log('FORM_FAILURE ' + JSON.stringify({status:result.status,error:result.error,receipts:result.receipts}));
      const live = await evaluate(tabId, '() => ({note:document.querySelector("#note").value,chrome:typeof window.chrome?.webview?.postMessage,tauri:typeof window.__TAURI_INTERNALS__,perform:typeof window.__neyviaBrowser?.perform})');
      console.log('ACTION_DIAGNOSTIC ' + JSON.stringify(live));
      report.actionDiagnostic = live; save();
    }
    assert.equal(result.status, 'compiled'); assert.equal(result.verification.verified, true);
    const replay = await browser('script.run', { tabId, name: 'save-note-' + engine });
    assert.equal(replay.earlyExit, true); return { status: result.status, goalVerified: result.verification.verified, replay: replay.status };
  });
  await check(engine + ': navigation, back, reload and screenshot', async () => {
    await complete(await browser('tab.navigate', { tabId, url: base + '/fixture/second' }));
    assert.equal((await observe(tabId)).title, 'Second browser page');
    await complete(await browser('tab.back', { tabId }));
    assert.equal((await observe(tabId)).title, 'Browser repair check');
    await complete(await browser('tab.reload', { tabId })); await observe(tabId);
    const image = await complete(await browser('capture', { tabId }));
    assert.ok((image.result?.bytes || image.bytes || image.pixelWidth || image.width) > 0, JSON.stringify(image));
    const capture = image.result || image;
    if (capture.path) copyFileSync(capture.path, resolve(proof, `${engine}.png`));
    return { title: (await observe(tabId)).title, capture: image.result || image };
  });
  if (engine === 'webview2') await check('webview2: Reader returns the actual article', async () => {
    const read = await complete(await browser('reader', { tabId }));
    assert.ok(read.result?.reader?.text.includes('A real page for checking navigation'), JSON.stringify(read));
    return { title: read.result.reader.title, text: read.result.reader.text, revision: read.result.reader.revision };
  });
  return tabId;
}

async function auditJourney(engine) {
  const opened = await complete(await browser('tab.open', { url: base + '/fixture/login', engine }));
  const tabId = opened.tabId;
  const tab = (await browser('state')).tabs.find(row => row.id === tabId);
  const password = 'DISPOSABLE_SIGN_IN_CANARY';
  const saved = await browser('vault.save', { profileId: tab.profileId, origin: base, label: 'Disposable audit sign-in', username: 'audit@example.invalid', password, shared: false });
  const entryId = saved.entry.id;
  await check(engine + ': saved sign-in fills and privately verifies the real form', async () => {
    const listed = await browser('vault.list', { profileId: tab.profileId });
    assert.ok(!JSON.stringify(listed).includes(password));
    const observation = await observe(tabId);
    assert.ok(observation.elements.some(row => row.type === 'password'));
    const filled = await complete(await browser('vault.fill', { tabId, entryId, revision: observation.revision }));
    const effect = filled.result || filled;
    assert.equal(effect.filled || effect.verification?.verified, true);
    const verified = await browser('vault.verify', { tabId, entryId });
    assert.equal(verified.verified, true);
    return { tabId, entryId, verified: true, credentialsReturned: false };
  });
  await check(engine + ': script results mask secret keys, values and errors', async () => {
    // Login pages deliberately refuse arbitrary scripts. Exercise result
    // redaction on a protected payment field on an ordinary fixture instead.
    const opened = await complete(await browser('tab.open', { url: base + '/fixture/page?redaction=1', engine }));
    const redactionTab = opened.tabId;
    await evaluate(redactionTab, 'value => { const e=document.createElement("input");e.id="audit-secret";e.setAttribute("autocomplete","cc-number");e.value=value;document.body.append(e);return true; }', password);
    const output = await evaluate(redactionTab, '() => { const secret=document.querySelector("#audit-secret").value; return {value:secret,nested:{[secret]:"key-check"}}; }');
    assert.equal(output.value.value, '[redacted]');
    assert.deepEqual(Object.keys(output.value.nested), ['[redacted]']);
    assert.ok(!JSON.stringify(output).includes(password));
    const before = await observe(redactionTab);
    const response = await request('evaluate', { tabId: redactionTab, revision: before.revision, script: '() => { throw new Error(document.querySelector("#audit-secret").value); }' });
    const error = response.body.actionId && response.body.status === 'queued' ? await until(async () => {
      const row = await browser('action.get', { actionId: response.body.actionId }); return row.status === 'failed' ? row : null;
    }) : response.body;
    assert.ok(error.ok === false || error.status === 'failed'); assert.ok(!JSON.stringify(error).includes(password));
    await evaluate(redactionTab, '() => { document.querySelector("#audit-secret").remove();return true; }');
    await browser('tab.close', { tabId: redactionTab });
    return { keysMasked: true, valuesMasked: true, errorsMasked: true };
  });
  await check(engine + ': locked vault and other origins refuse credential delivery', async () => {
    const observation = await observe(tabId);
    await browser('vault.lock', { locked: true });
    const locked = await request('vault.fill', { tabId, entryId, revision: observation.revision });
    assert.equal(locked.body.ok, false); assert.equal(locked.body.error.code, 'vault_locked');
    await browser('vault.lock', { locked: false });
    const other = await browser('vault.save', { profileId: tab.profileId, origin: 'https://other.invalid', label: 'Other site', username: 'audit@example.invalid', password, shared: false });
    const mismatched = await request('vault.fill', { tabId, entryId: other.entry.id, revision: observation.revision });
    assert.equal(mismatched.body.ok, false); assert.equal(mismatched.body.error.code, 'sign_in_scope');
    return { lockedRefused: true, otherOriginRefused: true };
  });
  if (engine === 'webview2') {
    await check('webview2: promote and return to the real agent engine', async () => {
      await browser('headless.start', { port: enginePort, allowLocalFixtures: true, assignedPorts: [port, enginePort] });
      const opened = await browser('tab.open', { url: base + '/fixture/page?return=1', engine: 'obscura' });
      await observe(opened.tabId);
      await complete(await browser('promote', { tabId: opened.tabId }));
      await observe(opened.tabId);
      await complete(await browser('return', { tabId: opened.tabId }));
      const returned = await until(async () => { const current = (await browser('state')).tabs.find(row => row.id === opened.tabId);
        if (current.handBackError) throw Error(current.handBackError); return current.engine === 'obscura' ? current : null; });
      assert.equal(returned.live, true); return { engine: returned.engine, live: returned.live };
    });
  }
  await browser('tab.activate', { tabId });
  return tabId;
}

async function main() {
  writeFileSync(resolve(stateRoot, 'host.py'), bootstrap);
  host = launch(python, [resolve(stateRoot, 'host.py'), stateRoot, staticRoot, String(port)], {}, 'backend');
  await until(async () => { if (host.exitCode !== null) throw Error('Backend exited; see ' + stateRoot);
    try { return (await fetch(base + '/api/health', { signal: AbortSignal.timeout(1000) })).ok; } catch { return false; } }, 90000);
  const login = await fetch(base + '/api/auth/local-session', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  assert.equal(login.status, 200); cookie = login.headers.get('set-cookie').split(';')[0];
  if (onlyEngine !== 'obscura') {
    const connected = await browser('runtime.connect');
    native = launch(binary, [], { NEYVIA_BROWSER_BASE: base, NEYVIA_BROWSER_TOKEN: connected.token }, 'native');
    await until(async () => { if (native.exitCode !== null) throw Error('Native runtime exited; see ' + stateRoot); return (await browser('state')).runtime.connected; });
    report.nativeTabId = await journey('webview2');
    if (auditEdges) report.loginTabId = await auditJourney('webview2');
  }
  if (onlyEngine !== 'webview2') {
    await browser('headless.start', { port: enginePort, allowLocalFixtures: true, assignedPorts: [port, enginePort] });
    report.agentTabId = await journey('obscura');
    if (auditEdges) report.loginTabId = await auditJourney('obscura');
  }
  report.passed = true; report.finishedAt = new Date().toISOString(); save();
  if (process.argv.includes('--keep-open')) {
    console.log('READY_FOR_UI ' + base + '/control');
    await hold();
  }
}
try { await main(); } catch (error) { report.passed = false; report.error = error.stack; save(); console.error(error.stack); process.exitCode = 1; if (process.argv.includes('--keep-open')) {console.log('READY_FOR_INSPECTION ' + base); await hold();} }
finally {
  if (cookie && host?.exitCode === null) await request('headless.stop').catch(() => {});
  for (const child of [native, host]) if (child && child.exitCode === null) child.kill();
  process.stdin.pause();
  save();
}
