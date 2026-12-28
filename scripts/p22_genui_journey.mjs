// Rendered outcomes for Intelligent UI blocks (```neyvia-ui) in the production NeyviaMessageBody:
// a half-streamed block draws progressively without errors, interaction stays local (no request),
// "Send to agent" hands the chat's composer a readable message plus the exact state, only catalog
// components ever mount, and the harness note teaches exactly the catalog the renderer draws.
import { mkdir, readFile, stat, writeFile } from 'node:fs/promises';
import { dirname, isAbsolute, relative, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { createHash, randomBytes } from 'node:crypto';
import { spawn, spawnSync } from 'node:child_process';
import { setTimeout as delay } from 'node:timers/promises';
import { once } from 'node:events';
import { createServer } from 'node:http';
import { build } from 'esbuild';
import { chromium } from 'playwright';
import { tmpdir } from 'node:os';

const repo = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const args = process.argv.slice(2);
const standardChromium = args.includes('--chromium');
const option = name => args.includes(name) ? args[args.indexOf(name) + 1] : undefined;
const root = resolve(option('--root') || '.agent_control/p22/genui-journey');
if (args.includes('--root') && !option('--root')) throw new Error('--root requires a scratch directory');
const under = (child, parent) => {
  const rel = relative(resolve(parent), resolve(child));
  return rel === '' || (!rel.startsWith('..' + sep) && rel !== '..' && !isAbsolute(rel));
};
if (!under(root, resolve(repo, '.agent_control/p22')) && !under(root, resolve(process.env.NEYVIA_RUNS_ROOT || 'D:/NeyviaRuns', 'P22')) && !under(root, tmpdir())) {
  throw new Error('Receipt root must stay under the assigned P22 folder or the OS temporary folder');
}
const output = resolve(root, 'genui-journey-receipt.json');
const ids = ['p22.genui.partial-stream', 'p22.genui.local-interaction', 'p22.genui.send-to-agent', 'p22.genui.fixed-catalog', 'p22.genui.harness-catalog', 'p22.genui.media', 'p22.genui.card-state'];
const selected = process.env.NEYVIA_GATE_CONTRACTS ? new Set(JSON.parse(process.env.NEYVIA_GATE_CONTRACTS)) : null;
const active = id => !selected || selected.has(id);
if (selected && (!selected.size || [...selected].some(id => !ids.includes(id)))) {
  throw new Error('NEYVIA_GATE_CONTRACTS must select one or more known Intelligent UI contracts');
}

// The repo's admission record names the admitted binaries; it follows every rebuild.
const admissionPath = fileURLToPath(new URL('./evidence/C2h-engine-admission.json', import.meta.url));
const admission = standardChromium ? null : JSON.parse(await readFile(admissionPath, 'utf8'));
if (admission && (admission.stealth !== false || admission.systemInstall !== false)) throw new Error('The Obscura admission must remain non-stealth and user-local');
const admissionHashes = {};
for (const key of admission ? ['engineBinary', 'workerBinary'] : []) {
  const row = admission[key];
  const bytes = await readFile(row.path), info = await stat(row.path);
  const digest = createHash('sha256').update(bytes).digest('hex');
  if (info.size !== row.bytes || digest !== row.sha256) throw new Error(`Admitted Obscura ${key} differs from its admission record`);
  admissionHashes[key] = digest;
}
const portMap = JSON.parse(process.env.NEYVIA_PROOF_PORT_MAP || 'null');
const assignedPorts = JSON.parse(process.env.NEYVIA_PROOF_ALLOWED_PORTS || '[]');
const admittedBlock = assignedPorts.length > 0 && (assignedPorts.every(port => port >= 49081 && port <= 49089)
  || assignedPorts.every(port => port >= 48871 && port <= 48889));
function proofPort(original) {
  if (![48461, 48462].includes(original)) throw new Error('This runner only owns proofPort(48461) and proofPort(48462)');
  const assigned = portMap?.[String(original)];
  if (!admittedBlock || !Number.isInteger(assigned) || !assignedPorts.includes(assigned)) {
    throw new Error('Proof port must resolve through NEYVIA_PROOF_PORT_MAP to the caller assigned worker block');
  }
  return assigned;
}
let servePort = standardChromium ? 0 : proofPort(48461);
const enginePort = standardChromium ? null : proofPort(48462);
if (!standardChromium && servePort === enginePort) throw new Error('The owned page server and Obscura engine require distinct assigned ports');

const file = path => resolve(repo, path).replaceAll('\\', '/');
const entry = `
  import React from 'react';
  import { createRoot } from 'react-dom/client';
  import '${file('web/src/neyvia/next/nxTokens.css')}';
  import '${file('web/src/neyvia/next/nxThemes.css')}';
  import '${file('web/src/neyvia/next/nxShell.css')}';
  import NeyviaMessageBody from '${file('web/src/neyvia/NeyviaMessageBody.jsx')}';
  import { CATALOG } from '${file('web/src/neyvia/next/nxGenUi.js')}';
  const roots = new Map();
  window.p22GenUiCatalog = [...CATALOG];
  window.p22Mount = (host, props) => {
    if (!roots.has(host)) roots.set(host, createRoot(document.querySelector(host)));
    roots.get(host).render(React.createElement(NeyviaMessageBody, props));
  };
`;
const built = await build({
  stdin: { contents: entry, resolveDir: repo, loader: 'js' }, outdir: resolve(root, 'bundle'), bundle: true, write: false,
  format: 'iife', platform: 'browser', target: 'chrome120', sourcemap: 'inline', sourcesContent: true, jsx: 'automatic',
  loader: { '.woff2': 'empty', '.woff': 'empty', '.png': 'empty', '.svg': 'empty' },
  define: { 'process.env.NODE_ENV': '"production"', 'import.meta.env': '{"DEV":false,"PROD":true,"MODE":"production"}' }, logLevel: 'silent',
});
const js = built.outputFiles.find(out => out.path.endsWith('.js'))?.text;
const css = built.outputFiles.find(out => out.path.endsWith('.css'))?.text || '';
if (!js) throw new Error('Production component bundle did not emit JavaScript');
const bundlePath = resolve(root, 'bundle', 'p22-genui.js');
await mkdir(dirname(bundlePath), { recursive: true });
await writeFile(bundlePath, js, 'utf8');

// One realistic reply: prose, a loan panel (sliders, choice, toggle, computed stats, chart, steps), prose.
const loan = `{"title":"Loan calculator","state":{"amount":20000,"rate":5,"years":10,"extra":false,"plan":"fixed","goals":["Lower payment"]},
"ui":[
 {"type":"slider","bind":"amount","label":"Amount","min":1000,"max":100000,"step":1000,"unit":"EUR"},
 {"type":"row","ui":[{"type":"slider","bind":"rate","label":"Rate","min":0,"max":15,"step":0.1,"unit":"%"},{"type":"slider","bind":"years","label":"Years","min":1,"max":30,"step":1}]},
 {"type":"choice","bind":"plan","label":"Rate type","options":[{"value":"fixed","label":"Fixed"},{"value":"variable","label":"Variable"}]},
 {"type":"toggle","bind":"extra","label":"Pay 100 extra each month"},
 {"type":"chips","bind":"goals","label":"Goals","multi":true,"options":["Lower payment","Pay off sooner","Flexibility"]},
 {"type":"stat","label":"Monthly payment","value":"=round(amount*(rate/1200)/(1-(1+rate/1200)^(-years*12))+(extra?100:0),2)","unit":"EUR"},
 {"type":"text","text":"Variable rates move; this assumes {rate} %.","tone":"muted","when":"=plan=='variable'"},
 {"type":"chart","kind":"bar","label":"Balance owed","series":["Balance"],"each":"=range(0,years)","row":"=['Y'+x, round(amount*((1+rate/1200)^(12*years)-(1+rate/1200)^(12*x))/((1+rate/1200)^(12*years)-1))]"},
 {"type":"steps","items":["Compare offers","Pick a rate","Apply"],"current":1}
],
"send":"Use these numbers"}`;
const reply = 'Try the numbers here.\n\n```neyvia-ui\n' + loan + '\n```\n\nSend it back and I will draft the plan.';
const hostile = 'Hostile block:\n\n```neyvia-ui\n{"title":"<img src=x onerror=window.p22Injected=1>","state":{"x":"<script>window.p22Injected=1</script>"},"ui":['
  + '{"type":"text","text":"{x}"},{"type":"html","html":"<script>window.p22Injected=1</script>"},{"type":"iframe","src":"http://127.0.0.1:1/"},'
  + '{"type":"stat","label":"Proto","value":"=x.constructor"},{"type":"stat","label":"Call","value":"=alert(1)"},{"type":"stat","label":"Loop","value":"=sum(range(0,1e9))"}'
  + ']}\n```\n\nBroken block:\n\n```neyvia-ui\n{"title": "Broken" oops}\n```';

const started = performance.now();
const report = { area: 'genui-journey', schema: 'neyvia.p22.genui-journey.v1', engine: 'admitted Obscura (headless, CDP)', checks: [], failures: [], ok: false,
  limitations: ['Mounted production NeyviaMessageBody/NxGenUi in an owned page; the composer is represented by an nx:compose listener, so no agent turn starts.'] };
report.engine = standardChromium ? 'Playwright Chromium (container)' : report.engine;
report.engineAdmission = admission ? { admission: admissionPath, version: admission.engineVersion, engineSha256: admissionHashes.engineBinary,
  workerSha256: admissionHashes.workerBinary, stealth: admission.stealth, systemInstall: admission.systemInstall } : null;
await mkdir(root, { recursive: true });
const token = randomBytes(32).toString('base64url');
const profileRoot = resolve(root, 'obscura-profile');
await mkdir(profileRoot, { recursive: true });
const incomingRequests = [];
const html = `<!doctype html><html><head><meta charset="utf-8"><style>${css}</style><style>html,body{overflow:auto!important;height:auto!important}body{margin:0;padding:20px;background:var(--nx-bg);color:var(--nx-text)}</style></head>
<body class="nx" data-nx-theme="dark" style="position:static;inset:auto;display:block"><main><section id="stream"></section><section id="loan"></section><section id="hostile"></section><section id="media"></section><section id="removable"></section><section id="helpers"></section></main></body></html>`;
// Fresh Python processes call the production persistence handler and Files raw
// route. Only chat discovery is scripted; this never opens a real account/chat.
const pythonExe = process.env.NEYVIA_PYTHON || 'python';
const backendCode = `
import base64,io,json,sys
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse
root=Path(sys.argv[1])
request=json.load(sys.stdin)
if request.get('path'):
 from grant_agent.neyvia_files_tools import serve_raw
 class Handler:
  def __init__(self): self.headers=request.get('headers',{}); self.wfile=io.BytesIO(); self.status=200; self.result={}
  def send_response(self,status): self.status=status
  def send_header(self,key,value): self.result[key]=value
  def end_headers(self): pass
 handler=Handler()
 serve_raw(root,handler,urlparse(request['path']))
 print(json.dumps({'status':handler.status,'headers':handler.result,'data':base64.b64encode(handler.wfile.getvalue()).decode()}))
else:
 from grant_agent.connected_sessions import broker
 def require(sid):
  if sid!='p22-chat': raise ValueError('Not this scripted chat')
 broker.broker_for=lambda *a,**k: SimpleNamespace(require_summary=require)
 from grant_agent.report_cards import handle_command
 print(json.dumps(handle_command(SimpleNamespace(root=root),request.get('payload',{}))))
`;
const fixtureCode = `
import struct,sys,wave,zlib
from pathlib import Path
root=Path(sys.argv[1]);root.mkdir(parents=True,exist_ok=True)
def chunk(kind,data): return struct.pack('>I',len(data))+kind+data+struct.pack('>I',zlib.crc32(kind+data)&0xffffffff)
for name,color in [('before',(60,90,130)),('after',(80,140,90))]:
 data=b'\\x89PNG\\r\\n\\x1a\\n'+chunk(b'IHDR',struct.pack('>IIBBBBB',64,48,8,2,0,0,0))+chunk(b'IDAT',zlib.compress((b'\\0'+bytes(color)*64)*48))+chunk(b'IEND',b'')
 (root/(name+'.png')).write_bytes(data)
with wave.open(str(root/'sound.wav'),'wb') as out:
 out.setnchannels(1);out.setsampwidth(2);out.setframerate(8000);out.writeframes(b'\\0\\0'*16000)
`;
const py = (code, input) => {
  const result = spawnSync(pythonExe, ['-B', '-c', code, root], { cwd: repo, encoding: 'utf8', windowsHide: true,
    env: { ...process.env, PYTHONPATH: resolve(repo, 'src') }, input: JSON.stringify(input || {}), timeout: 30000 });
  if (result.status !== 0) throw new Error((result.stderr || result.error?.message || 'Python backend failed').slice(-1200));
  return result.stdout.trim() ? JSON.parse(result.stdout.trim().split(/\r?\n/).at(-1)) : null;
};
py(fixtureCode);
const web = createServer(async (request, response) => {
  const url = new URL(request.url || '/', `http://127.0.0.1:${servePort}`);
  if (url.pathname === '/p22-genui.js') { response.writeHead(200, { 'content-type': 'text/javascript; charset=utf-8', 'cache-control': 'no-store' }); response.end(js); return; }
  if (url.pathname === '/') { response.writeHead(200, { 'content-type': 'text/html; charset=utf-8', 'cache-control': 'no-store' }); response.end(html); return; }
  if (url.pathname === '/favicon.ico') { response.writeHead(204); response.end(); return; }
  if (url.pathname === '/api/backend' || url.pathname === '/api/ui/files/raw') {
    try {
      let body = '';
      for await (const part of request) body += part;
      const payload = body ? JSON.parse(body) : {};
      const result = py(backendCode, url.pathname.endsWith('/raw') ? { path: request.url, headers: { Range: request.headers.range || '' } } : payload);
      if (url.pathname.endsWith('/raw')) { response.writeHead(result.status, result.headers); response.end(Buffer.from(result.data, 'base64')); }
      else { response.writeHead(200, { 'content-type': 'application/json' }); response.end(JSON.stringify({ ok: true, data: result })); }
    } catch (error) { response.writeHead(400, { 'content-type': 'application/json' }); response.end(JSON.stringify({ ok: false, error: String(error) })); }
    return;
  }
  incomingRequests.push({ method: request.method, path: url.pathname });
  response.writeHead(404, { 'content-type': 'text/plain; charset=utf-8', 'cache-control': 'no-store' });
  response.end('Owned Intelligent UI observer: no asset here');
});
await new Promise((resolveListening, reject) => { web.once('error', reject); web.listen(servePort, '127.0.0.1', resolveListening); });
servePort = web.address().port;
const engineEnv = { ...process.env };
for (const key of Object.keys(engineEnv)) if (/API.?KEY|TOKEN|SECRET|PASSWORD|CREDENTIAL|AUTH.*FILE|BASE.?URL|BROKER/i.test(key)) delete engineEnv[key];
Object.assign(engineEnv, { HOME: profileRoot, USERPROFILE: profileRoot, APPDATA: resolve(profileRoot, 'roaming'), LOCALAPPDATA: resolve(profileRoot, 'local'),
  OBSCURA_CDP_TOKEN: token, OBSCURA_ROTATE_PROFILE: '0' });
const engine = standardChromium ? null : spawn(admission.engineBinary.path, ['serve', '--host', '127.0.0.1', '--port', String(enginePort), '--max-connections', '4', '--allow-private-network'], {
  windowsHide: true, stdio: ['ignore', 'ignore', 'pipe'], env: engineEnv,
});
let browser;
const check = (contract, name, ok, observed) => report.checks.push({ contract, name, kind: 'broken', ok: Boolean(ok), observed });
try {
  if (standardChromium) browser = await chromium.launch({ headless: true, args: ['--no-sandbox'] });
  else {
  const deadline = Date.now() + 20000;
  let ready = false;
  while (Date.now() < deadline) {
    if (engine.exitCode !== null) throw new Error(`Admitted Obscura exited before readiness (${engine.exitCode})`);
    try {
      const response = await fetch(`http://127.0.0.1:${enginePort}/json/version`, { headers: { Authorization: `Bearer ${token}` }, signal: AbortSignal.timeout(1500) });
      if (response.ok) { ready = true; break; }
    } catch {}
    await delay(150);
  }
  if (!ready) throw new Error(`Admitted Obscura did not become ready on assigned port ${enginePort}`);
  browser = await chromium.connectOverCDP(`http://127.0.0.1:${enginePort}`, { headers: { Authorization: `Bearer ${token}` }, timeout: 10000 });
  }
  const page = await browser.newPage({ reducedMotion: 'reduce' });
  const pageErrors = [], dialogs = [], requestsAfterLoad = [];
  page.on('pageerror', error => pageErrors.push(String(error)));
  page.on('console', message => { if (message.type() === 'error') pageErrors.push(message.text()); });
  page.on('dialog', dialog => { dialogs.push(dialog.message()); dialog.dismiss().catch(() => {}); });
  const cdp = await page.context().newCDPSession(page);
  const parsedScripts = new Map();
  cdp.on('Debugger.scriptParsed', event => parsedScripts.set(String(event.scriptId), { scriptId: String(event.scriptId), url: event.url || '' }));
  let coverageStarted = false;
  try {
    await cdp.send('Debugger.enable'); await cdp.send('Profiler.enable');
    await cdp.send('Profiler.startPreciseCoverage', { callCount: true, detailed: true });
    coverageStarted = true;
  } catch (error) { report.executionCoverage = { available: false, reason: String(error).slice(0, 400) }; }
  await cdp.send('Network.enable');
  let watching = false;
  cdp.on('Network.requestWillBeSent', event => { if (watching) requestsAfterLoad.push(event.request.url); });
  await page.goto(`http://127.0.0.1:${servePort}/`, { waitUntil: 'load', timeout: 10000 });
  await page.addScriptTag({ url: `http://127.0.0.1:${servePort}/p22-genui.js` });
  await page.evaluate(() => {
    window.p22Sent = [];
    // Stands in for NxComposer's nx:compose handler for chat "p22-chat" (it would send through sendMessage/steerRun).
    window.addEventListener('nx:compose', event => {
      if (event.detail?.sessionId !== 'p22-chat') return;
      event.detail.handled = 'sent';
      window.p22Sent.push({ ...event.detail });
    });
  });
  watching = true;

  if (active('p22.genui.partial-stream')) {
    // Cut the reply inside a key, inside a string, inside a number, between nodes and inside the chart's expression.
    const cuts = [reply.indexOf('```neyvia-ui') + 15, reply.indexOf('"Loan calc') + 6, reply.indexOf('"amount":2') + 11, reply.indexOf('"choice"') - 2,
      reply.indexOf('"each"') + 14, reply.indexOf('"send"') + 9];
    const frames = [];
    for (const cut of cuts) {
      await page.evaluate(text => window.p22Mount('#stream', { text, streaming: true, revealKey: 'p22-stream', sessionId: 'p22-chat' }), reply.slice(0, cut));
      await page.waitForTimeout(60);
      frames.push(await page.locator('#stream').evaluate(node => ({
        panel: Boolean(node.querySelector('.nx-genui')), busy: node.querySelector('.nx-genui')?.getAttribute('aria-busy') === 'true',
        complete: node.querySelector('.nx-genui')?.dataset.genuiComplete, skeletons: node.querySelectorAll('.nx-genui-skel').length,
        fallback: Boolean(node.querySelector('.nx-genui-fallback')), rawJson: /"type"\s*:/.test(node.innerText),
        sliders: node.querySelectorAll('input[type=range]').length,
        sendDisabled: node.querySelector('.nx-genui-foot button')?.disabled ?? null,
      })));
    }
    await page.evaluate(text => window.p22Mount('#stream', { text, streaming: false, revealKey: 'p22-stream', sessionId: 'p22-chat' }), reply);
    await page.waitForTimeout(80);
    const done = await page.locator('#stream').evaluate(node => ({
      complete: node.querySelector('.nx-genui')?.dataset.genuiComplete, sliders: node.querySelectorAll('input[type=range]').length,
      bars: node.querySelectorAll('.nx-genui-bar').length, steps: node.querySelectorAll('.nx-genui-steps li').length,
      sendLabel: node.querySelector('.nx-genui-foot button')?.innerText.trim(), sendDisabled: node.querySelector('.nx-genui-foot button')?.disabled,
      prose: node.innerText.includes('Send it back and I will draft the plan.'),
    }));
    const progressive = frames.every(frame => frame.panel && frame.busy && frame.complete === 'false' && !frame.fallback && !frame.rawJson && frame.sendDisabled !== false)
      && frames[0].skeletons > 0 && frames[3].sliders === 3 && frames.at(-1).sliders === 3;
    check('p22.genui.partial-stream', 'half-streamed-block-draws-progressively', progressive && pageErrors.length === 0, { frames, pageErrors: [...pageErrors] });
    check('p22.genui.partial-stream', 'finished-block-draws-every-piece', done.complete === 'true' && done.sliders === 3 && done.bars === 11
      && done.steps === 3 && done.sendLabel === 'Use these numbers' && done.sendDisabled === false && done.prose, done);
  }

  const mountLoan = async () => {
    await page.evaluate(text => window.p22Mount('#loan', { text, streaming: false, revealKey: 'p22-loan', sessionId: 'p22-chat' }), reply);
    await page.locator('#loan .nx-genui[data-genui-complete="true"]').waitFor({ state: 'visible' });
  };
  if (active('p22.genui.local-interaction') || active('p22.genui.send-to-agent')) await mountLoan();
  const statText = () => page.locator('#loan .nx-genui-stat-value').first().innerText();
  const before = await statText().catch(() => '');
  if (active('p22.genui.local-interaction') || active('p22.genui.send-to-agent')) {
    const requestsBefore = requestsAfterLoad.length;
    // Range inputs take the value through the native setter, as a drag or arrow key would.
    await page.locator('#loan input[type=range]').first().evaluate(node => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set.call(node, '30000');
      node.dispatchEvent(new Event('input', { bubbles: true }));
      node.dispatchEvent(new Event('change', { bubbles: true }));
    });
    // Obscura does not scroll long owned pages for pointer clicks; a DOM click reaches the same React handlers.
    await page.locator('#loan [role=radio]').filter({ hasText: 'Variable' }).evaluate(node => node.click());
    await page.locator('#loan input[role=switch]').evaluate(node => node.click());
    await page.locator('#loan .nx-genui-chip').filter({ hasText: 'Pay off sooner' }).evaluate(node => node.click());
    await page.waitForTimeout(60);
    const after = await statText();
    const expected = await page.evaluate(() => (Math.round((30000 * (5 / 1200) / (1 - (1 + 5 / 1200) ** (-120)) + 100) * 100) / 100)
      .toLocaleString(undefined, { minimumFractionDigits: 0, maximumFractionDigits: 2 }));
    const observed = await page.locator('#loan').evaluate(node => ({
      amountShown: node.querySelector('output')?.innerText, variableNote: node.innerText.includes('Variable rates move; this assumes 5 %.'),
      tallestBar: Math.max(...[...node.querySelectorAll('.nx-genui-bar')].map(bar => Number(bar.getAttribute('height')))),
      switchOn: node.querySelector('input[role=switch]')?.checked, radio: node.querySelector('[role=radio][aria-checked=true]')?.innerText.trim(),
      chipsOn: [...node.querySelectorAll('.nx-genui-chip[aria-pressed=true]')].map(chip => chip.innerText.trim()),
    }));
    if (active('p22.genui.local-interaction')) {
      check('p22.genui.local-interaction', 'controls-recompute-locally-without-a-request',
        before !== after && after.startsWith(expected) && observed.variableNote && observed.switchOn && observed.radio === 'Variable'
          && JSON.stringify(observed.chipsOn) === JSON.stringify(['Lower payment', 'Pay off sooner'])
          && requestsAfterLoad.length === requestsBefore && pageErrors.length === 0,
        { before, after, expected, observed, requestsDuringInteraction: requestsAfterLoad.slice(requestsBefore) });
    }
  }

  if (active('p22.genui.send-to-agent')) {
    await page.locator('#loan .nx-genui-foot button').evaluate(node => node.click());
    await page.locator('#loan .nx-genui-status').filter({ hasText: 'Sent to the agent' }).waitFor();
    const sent = await page.evaluate(() => window.p22Sent.at(-1) || null);
    const status = await page.locator('#loan .nx-genui-status').innerText();
    const fenced = /```json\n([\s\S]+?)\n```/.exec(sent?.text || '');
    let state = null;
    try { state = JSON.parse(fenced?.[1] || 'null'); } catch {}
    const expectedState = { amount: 30000, rate: 5, years: 10, extra: true, plan: 'variable', goals: ['Lower payment', 'Pay off sooner'] };
    const stateOk = state?.neyviaUi === 'Loan calculator' && Object.keys(expectedState).every(key => JSON.stringify(state.state?.[key]) === JSON.stringify(expectedState[key]));
    const readable = typeof sent?.text === 'string' && sent.text.startsWith('My choices in "Loan calculator":')
      && /- Amount: .*30.?000 EUR/.test(sent.text) && sent.text.includes('- Rate type: Variable') && sent.text.includes('- Pay 100 extra each month: Yes') && sent.text.includes('- Goals: Lower payment, Pay off sooner')
      && sent.text.includes('Shown: Monthly payment');
    check('p22.genui.send-to-agent', 'send-hands-the-composer-readable-text-and-exact-state',
      sent?.sessionId === 'p22-chat' && sent?.send === true && readable && stateOk && /Sent to the agent/.test(status),
      { sent, status, state });
    // Without a chat (notes preview, artifact prose) the same block offers no Send.
    await page.evaluate(text => window.p22Mount('#hostile', { text, streaming: false, revealKey: 'p22-nochat' }), reply);
    const noChat = await page.locator('#hostile').evaluate(node => ({ panel: Boolean(node.querySelector('.nx-genui')), send: node.querySelectorAll('.nx-genui-foot').length }));
    check('p22.genui.send-to-agent', 'no-chat-no-send', noChat.panel && noChat.send === 0, noChat);
  }

  if (active('p22.genui.fixed-catalog')) {
    await page.evaluate(text => window.p22Mount('#hostile', { text, streaming: false, revealKey: 'p22-hostile', sessionId: 'p22-chat' }), hostile);
    await page.waitForTimeout(120);
    const observed = await page.locator('#hostile').evaluate(node => ({
      panels: node.querySelectorAll('.nx-genui').length, scripts: node.querySelectorAll('script').length, images: node.querySelectorAll('img').length,
      iframes: node.querySelectorAll('iframe').length, text: node.querySelector('.nx-genui-text')?.innerText,
      stats: [...node.querySelectorAll('.nx-genui-stat-value')].map(stat => stat.innerText.trim()),
      fallback: node.querySelector('.nx-genui-fallback')?.innerText || '', title: node.querySelector('.nx-genui-head h3')?.innerText,
    }));
    const injected = await page.evaluate(() => window.p22Injected === 1);
    check('p22.genui.fixed-catalog', 'only-catalog-components-mount-and-nothing-runs',
      observed.panels === 2 && observed.scripts === 0 && observed.images === 0 && observed.iframes === 0 && !injected && dialogs.length === 0
        && observed.text === '<script>window.p22Injected=1</script>' && observed.title === '<img src=x onerror=window.p22Injected=1>'
        // A prototype walk and an unknown function read as a dash; a huge range is capped (500 items), not hung.
        && observed.stats.length === 3 && observed.stats[0] === '—' && observed.stats[1] === '—' && /^\d[\d\s,.]*$/.test(observed.stats[2])
        && observed.fallback.includes('Broken') && !observed.fallback.includes('{') && observed.fallback.includes('couldn’t be displayed') && pageErrors.length === 0,
      { ...observed, injected, dialogs: [...dialogs], pageErrors: [...pageErrors] });
  }

  if (active('p22.genui.harness-catalog')) {
    const catalog = await page.evaluate(() => window.p22GenUiCatalog);
    const python = spawnSync(pythonExe, ['-B', '-c', [
      'import json',
      'from grant_agent.neyvia_awareness import GENUI_PROMPT, GENUI_TYPES',
      'from grant_agent.cl.protocol import primer_context',
      'from grant_agent.neyvia_intent_plan import claude_turn_args, codex_thread_params',
      'from grant_agent.claude_code_host import _static_section',
      'print(json.dumps({"types": list(GENUI_TYPES), "prompt": GENUI_PROMPT, "native": GENUI_PROMPT in primer_context(),',
      '  "claude": GENUI_PROMPT in claude_turn_args("Fix the icon")[3], "codex": GENUI_PROMPT in codex_thread_params()["developerInstructions"],',
      '  "mod": GENUI_PROMPT in _static_section()}))',
    ].join('\n')], { cwd: repo, encoding: 'utf8', windowsHide: true, env: { ...process.env, PYTHONPATH: resolve(repo, 'src') }, timeout: 60000 });
    let taught = null;
    try { taught = JSON.parse(python.stdout.trim().split(/\r?\n/).at(-1)); } catch {}
    const typesMatch = Boolean(taught) && JSON.stringify(taught.types) === JSON.stringify(catalog);
    check('p22.genui.harness-catalog', 'every-harness-is-taught-the-rendered-catalog',
      typesMatch && taught.native && taught.claude && taught.codex && taught.mod && taught.prompt.includes('```neyvia-ui'),
      { catalog, taught: taught && { ...taught, prompt: `${taught.prompt.length} chars` }, stderr: (python.stderr || '').slice(-600) });
  }

  const mediaCard = {
    title: 'First look', report: 'first-look', id: 'p22-media', dismissible: true, state: {}, send: false,
    ui: [
      { type: 'text', text: 'Two rough directions. Tap a picture to choose it.' },
      { type: 'image', src: resolve(root, 'before.png'), label: 'A', caption: 'Local picture' },
      { type: 'images', items: [{ src: resolve(root, 'before.png'), label: 'A' }, { src: resolve(root, 'after.png'), label: 'B' }], bind: 'pick' },
      { type: 'audio', src: resolve(root, 'sound.wav'), label: 'Listen', marks: [{ at: 1.2, label: 'clipped' }] },
      { type: 'compare', before: { src: resolve(root, 'before.png'), label: 'best so far' }, after: { src: resolve(root, 'after.png'), label: 'new' }, changes: ['A different colour'] },
    ],
  };
  const asReply = card => '```neyvia-ui\n' + JSON.stringify(card) + '\n```';
  const mountMedia = async () => {
    await page.evaluate(text => window.p22Mount('#media', { text, sessionId: 'p22-chat', revealKey: 'p22-media' }), asReply(mediaCard));
    await page.waitForFunction(() => [...document.querySelectorAll('#media img')].length === 4
      && [...document.querySelectorAll('#media img')].every(img => img.complete && img.naturalWidth > 0)
      && document.querySelector('#media audio')?.readyState >= 1);
  };
  if (active('p22.genui.media') || active('p22.genui.card-state')) await mountMedia();
  if (active('p22.genui.media')) {
    await page.locator('#media .nx-genui-marks button').click();
    const marked = await page.locator('#media audio').evaluate(node => node.currentTime);
    await page.locator('#media .nx-genui-compare [role=radio]').filter({ hasText: 'new' }).click();
    const compared = await page.locator('#media .nx-genui-compare img').getAttribute('src');
    await page.setViewportSize({ width: 390, height: 844 });
    const phone = await page.locator('#media .nx-genui').evaluate(node => ({ width: node.getBoundingClientRect().width, scroll: node.scrollWidth, client: node.clientWidth }));
    check('p22.genui.media', 'spec-media-renders-through-existing-files-route-with-seek-and-compare',
      marked >= 1.2 && compared.includes(encodeURIComponent(resolve(root, 'after.png'))) && phone.scroll <= phone.client + 1 && pageErrors.length === 0,
      { marked, compared, phone, pageErrors: [...pageErrors] });
    await page.locator('#media').screenshot({ path: resolve(root, 'genui-phone.png') });
    const helpers = py(`import json,sys; from grant_agent.report_cards import BUILDERS; data=json.load(sys.stdin); print(json.dumps({kind:fn(data) for kind,fn in BUILDERS.items()}))`, {
      outcome: 'Make a clear landing page', done: [{ text: 'The main action is visible on a phone' }], keep: ['The existing name'],
      items: mediaCard.ui[2].items, before: mediaCard.ui[4].before, after: mediaCard.ui[4].after, changes: ['Clearer heading'],
      why: 'The draft is ready to compare', rows: [{ question: 'Answered in one click', value: '8 of 10', direction: '', date: 'scripted' }],
    });
    const helperWidths = [];
    for (const [kind, card] of Object.entries(helpers)) {
      await page.evaluate(({ text, kind }) => window.p22Mount('#helpers', { text, revealKey: kind }), { text: asReply(card), kind });
      await page.waitForTimeout(30);
      helperWidths.push(await page.locator('#helpers .nx-genui').evaluate(node => ({ title: node.querySelector('h3').innerText, scroll: node.scrollWidth, client: node.clientWidth })));
      if (kind === 'first-look') await page.locator('#helpers').screenshot({ path: resolve(root, 'first-look-phone.png') });
    }
    check('p22.genui.media', 'five-standard-reports-fit-a-phone', helperWidths.length === 5 && helperWidths.every(row => row.title && row.scroll <= row.client + 1), helperWidths);
    await page.setViewportSize({ width: 1280, height: 900 });
  }
  if (active('p22.genui.card-state')) {
    const pause = py('import json,sys; from grant_agent.report_cards import pause; print(json.dumps(pause(json.load(sys.stdin))))', { id: 'p22-pause', why: 'The draft is ready' });
    await page.evaluate(text => window.p22Mount('#helpers', { text, sessionId: 'p22-chat', revealKey: 'p22-pause' }), asReply(pause));
    await page.locator('#helpers button').filter({ hasText: 'Stop' }).click();
    await page.locator('#helpers .nx-genui-status').filter({ hasText: 'Chosen: stop' }).waitFor();
    const pauseText = await page.evaluate(() => window.p22Sent.at(-1).text);
    const pauseReply = py('import json,sys; from grant_agent.report_cards import parse_reply; print(json.dumps(parse_reply(json.load(sys.stdin)["text"])))', { text: pauseText });
    check('p22.genui.card-state', 'report-button-applies-and-sends-its-state-in-one-click', pauseReply?.pick?.choice === 'stop' && pauseReply?.state?.pick === 'stop', pauseReply);
    await page.locator('#media button[aria-label="Choose B"]').click();
    await page.locator('#media .nx-genui-status').filter({ hasText: 'Chosen: B' }).waitFor();
    const sent = await page.evaluate(() => window.p22Sent.at(-1));
    const parsed = py('import json,sys; from grant_agent.report_cards import parse_reply; print(json.dumps(parse_reply(json.load(sys.stdin)["text"])))', { text: sent.text });
    const locked = await page.locator('#media button[aria-label="Choose B"]').isDisabled();
    const removeCard = { title: 'The brief', report: 'brief', id: 'p22-remove', dismissible: true, ui: [{ type: 'text', text: 'Remove me once' }] };
    const mountRemoved = async () => {
      await page.evaluate(text => window.p22Mount('#removable', { text, sessionId: 'p22-chat', revealKey: 'p22-remove' }), asReply(removeCard));
    };
    await mountRemoved();
    await page.locator('#removable button[aria-label="Remove card"]').click();
    await page.locator('#removable .nx-genui').waitFor({ state: 'detached' });
    await page.reload({ waitUntil: 'load' });
    await page.addScriptTag({ url: `http://127.0.0.1:${servePort}/p22-genui.js` });
    await mountRemoved();
    // Wait for the backend read to settle, not for an initially empty mount.
    await page.waitForTimeout(1000);
    const remainsRemoved = await page.locator('#removable .nx-genui').count() === 0;
    const savedRemoval = py(backendCode, { payload: { id: 'p22-chat', cardId: 'p22-remove' } });
    await mountMedia();
    await page.locator('#media .nx-genui-status').filter({ hasText: 'Chosen: B' }).waitFor();
    check('p22.genui.card-state', 'pick-is-structured-and-answered-card-stays-locked-after-reload',
      parsed?.report === 'first-look' && parsed?.id === 'p22-media' && parsed?.pick?.choice === 'B' && parsed?.state?.pick === 'B'
        && locked && await page.locator('#media button[aria-label="Choose B"]').isDisabled(), { parsed, locked });
    check('p22.genui.card-state', 'removal-survives-browser-reload-and-a-fresh-backend-process', remainsRemoved && savedRemoval.dismissed,
      { remainsRemoved, savedRemoval, backend: 'production report_cards handler, fresh Python per request, scripted chat discovery' });
  }

  await page.screenshot({ path: resolve(root, 'genui-journey.png'), fullPage: true }).catch(() => {});
  const failed = report.checks.filter(row => !row.ok);
  report.failures = failed.map(row => ({ id: row.contract, error: row.name }));
  report.contracts = ids.filter(active).map(id => ({ id, status: failed.some(row => row.contract === id) || !report.checks.some(row => row.contract === id) ? 'failed' : 'passed' }));
  report.contracts.push(...ids.filter(id => !active(id)).map(id => ({ id, status: 'unobserved' })));
  report.ok = report.contracts.some(row => row.status === 'passed') && report.contracts.every(row => row.status === 'passed' || row.status === 'unobserved');
  if (coverageStarted && report.ok) {
    const captured = await cdp.send('Profiler.takePreciseCoverage');
    await cdp.send('Profiler.stopPreciseCoverage');
    const coverageEntries = captured?.result;
    const scriptRows = [];
    for (const item of coverageEntries || []) {
      const metadata = parsedScripts.get(String(item.scriptId));
      if (!metadata) continue;
      try { scriptRows.push({ ...metadata, source: (await cdp.send('Debugger.getScriptSource', { scriptId: item.scriptId })).scriptSource }); } catch {}
    }
    const rawPath = resolve(root, 'v8-coverage-raw.json'), mappedPath = resolve(root, 'v8-coverage-source.json');
    const passingContracts = report.contracts.filter(row => row.status === 'passed').map(row => row.id);
    await writeFile(rawPath, JSON.stringify({ result: coverageEntries, scripts: scriptRows, contracts: passingContracts,
      measurementUnit: { kind: 'grouped-outcome-journey', contracts: passingContracts, perContractAttribution: false } }) + '\n', 'utf8');
    if (!Array.isArray(coverageEntries)) {
      report.executionCoverage = { available: false, reason: 'Obscura Profiler.takePreciseCoverage returned no V8 result array' };
      report.measurementUnavailable = report.executionCoverage.reason;
    } else {
      const mapper = spawn('node', [resolve(repo, 'scripts/p22_v8_coverage.mjs'), '--raw', rawPath, '--build', resolve(root, 'bundle'), '--repo', repo, '--out', mappedPath], {
        cwd: repo, windowsHide: true, stdio: ['ignore', 'pipe', 'pipe'], env: { ...process.env },
      });
      let mapperOut = '', mapperErr = '';
      mapper.stdout.setEncoding('utf8'); mapper.stderr.setEncoding('utf8');
      mapper.stdout.on('data', chunk => { mapperOut = (mapperOut + chunk).slice(-4000); });
      mapper.stderr.on('data', chunk => { mapperErr = (mapperErr + chunk).slice(-4000); });
      const [mapperCode] = await once(mapper, 'exit');
      report.executionCoverage = mapperCode === 0
        ? { available: true, raw: relative(root, rawPath), sourceMapped: relative(root, mappedPath), contracts: JSON.parse(mapperOut.split(/\r?\n/).filter(Boolean).at(-1)).contracts }
        : { available: false, reason: `source-map mapper exited ${mapperCode}: ${mapperErr || mapperOut}` };
      if (mapperCode !== 0) report.measurementUnavailable = report.executionCoverage.reason;
    }
  } else if (coverageStarted) {
    await cdp.send('Profiler.stopPreciseCoverage').catch(() => {});
    report.executionCoverage = { available: false, reason: 'coverage attached only to passing outcome contracts', contracts: [] };
  }
  report.unexpectedRequests = incomingRequests;
  await page.close();
} catch (error) {
  report.error = String(error?.stack || error).slice(-2500);
  report.ok = false;
  report.failures.push({ error: report.error });
  report.contracts = report.contracts || ids.filter(active).map(id => ({ id, status: 'failed' }));
} finally {
  if (browser) await browser.close().catch(() => {});
  engine?.kill();
  let engineStopped = !engine || engine.exitCode !== null || engine.signalCode !== null;
  if (!engineStopped) {
    engineStopped = await Promise.race([once(engine, 'exit').then(() => true), delay(5000).then(() => false)]);
    if (!engineStopped) { engine.kill(); engineStopped = await Promise.race([once(engine, 'exit').then(() => true), delay(1000).then(() => false)]); }
  }
  const pageServerStopped = await new Promise(resolveClose => web.close(error => resolveClose(!error)));
  report.ownedProcessesStopped = engineStopped && pageServerStopped;
  if (!report.ownedProcessesStopped) { report.ok = false; report.failures.push({ error: 'An owned headless process or local server did not stop cleanly' }); }
}
report.status = report.ok ? 'passed' : 'failed';
report.scratchRoot = root;
report.observerPorts = { page: servePort, engine: enginePort };
report.contractCount = report.contracts?.filter(row => row.status !== 'unobserved').length || 0;
report.durationMs = Math.round(performance.now() - started);
await mkdir(dirname(output), { recursive: true });
await writeFile(output, JSON.stringify(report, null, 2) + '\n', 'utf8');
process.stdout.write(JSON.stringify(report, null, args.includes('--json') ? 0 : 2) + '\n');
if (!report.ok) process.exitCode = 1;
