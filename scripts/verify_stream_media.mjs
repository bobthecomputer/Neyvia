// Real disk streams, production HTTP backend, full NxShell and Chromium decoding.
// No installed service, live state or mocked renderer acknowledgement.
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { spawn, spawnSync } from 'node:child_process';
import { createHash } from 'node:crypto';
import { build } from 'vite';
import react from '@vitejs/plugin-react';
import { chromium } from 'playwright';

delete process.env.NEYVIA_UI_STATE_ROOT;
delete process.env.NEYVIA_UI_BACKEND_URL;
const repo = path.resolve(import.meta.dirname, '..');
const port = Number(process.env.MEDIA_PROOF_PORT || 48773);
const base = `http://127.0.0.1:${port}`;
const disposable = path.join(repo, '.agent_control/proofs');
fs.mkdirSync(disposable, { recursive: true });
const root = fs.mkdtempSync(path.join(disposable, 'stream-media-'));
const buildRoot = path.join(repo, '.agent_control', 'media-build');
const proof = path.join(repo, 'docs/proof/stream-media');
fs.mkdirSync(buildRoot, { recursive: true });
fs.mkdirSync(proof, { recursive: true });
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));
const digest = bytes => createHash('sha256').update(bytes).digest('hex');
const receipt = { startedAt: new Date().toISOString(), checks: [], screenshots: [], rangeResponses: [] };
let backend, browser, page, cookie = '';
async function until(fn, timeout = 30000) {
  const deadline = Date.now() + timeout;
  while (Date.now() < deadline) { const value = await fn(); if (value) return value; await pause(100); }
  throw Error('Media proof deadline exceeded');
}
async function json(route, body, allowFailure = false) {
  const response = await fetch(base + route, { method: body ? 'POST' : 'GET', headers: { 'Content-Type': 'application/json', Cookie: cookie, Origin: base }, body: body ? JSON.stringify(body) : undefined, signal: AbortSignal.timeout(60000) });
  const data = await response.json();
  if (!allowFailure && (!response.ok || data.ok === false)) {
    fs.writeFileSync(path.join(buildRoot, 'last-failure.json'), JSON.stringify(data, null, 2));
    throw Error(`${route}: ${response.status} ${data.data?.text?.slice(-2000) || data.error || 'Request failed'}`);
  }
  return data.data ?? data;
}
async function tool(name, args) {
  const data = await json('/api/ui/tools/call', { tool: `neyvia.${name}`, arguments: args, _expectedStateRoot: root });
  const result = data.result ?? data;
  assert.notEqual(result.ok, false, JSON.stringify(result));
  return result;
}
async function check(name, fn) {
  const result = await fn(); receipt.checks.push({ name, result }); console.log('PASS', name);
  return result;
}
const ffmpeg = args => {
  const result = spawnSync('ffmpeg', ['-hide_banner', '-loglevel', 'error', '-threads', '1', ...args], { windowsHide: true, encoding: 'utf8' });
  assert.equal(result.status, 0, result.stderr);
};
const showLines = (kind, target) => `G: pane.observe().mounted == True and pane.observe().visible == True and pane.observe().kind == ${JSON.stringify(kind)} and pane.observe().target == ${JSON.stringify(target)}\nrun neyvia.show-pane(kind=${JSON.stringify(kind)}, target=${JSON.stringify(target)})\ndone()`;
try {
  const source = process.argv[2];
  assert.ok(source && fs.existsSync(source), 'Pass a real exported MP4 as the first argument');
  const mp4 = path.join(root, 'Neyvia film.mp4'), webm = path.join(root, 'Neyvia film.webm'), image = path.join(root, 'Neyvia frame.bmp');
  ffmpeg(['-stream_loop', '2', '-i', source, '-map', '0:v:0', '-c', 'copy', '-movflags', '+faststart', mp4]);
  ffmpeg(['-i', source, '-t', '2', '-vf', 'scale=640:-2', '-c:v', 'libvpx-vp9', '-threads', '1', '-b:v', '500k', '-an', webm]);
  ffmpeg(['-i', source, '-frames:v', '1', '-update', '1', image]);
  assert.ok(fs.statSync(mp4).size > 5 * 1024 * 1024);
  assert.ok(fs.statSync(image).size > 2 * 1024 * 1024);
  const largeText = path.join(root, 'large.txt'); fs.writeFileSync(largeText, 'x'.repeat(2 * 1024 * 1024 + 1));
  const broken = path.join(root, 'broken.mp4'); fs.writeFileSync(broken, 'This is not a video.');
  const svg = path.join(root, 'drawing.svg');
  const svgText = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 100 100"><circle cx="50" cy="50" r="40" fill="green"/></svg>\n';
  fs.writeFileSync(svg, svgText);
  receipt.media = [mp4, webm, image].map(file => ({ name: path.basename(file), size: fs.statSync(file).size, sha256: digest(fs.readFileSync(file)) }));
  receipt.sourceSha256 = digest(fs.readFileSync(source));
  fs.writeFileSync(path.join(buildRoot, 'index.html'), '<!doctype html><html><head><meta charset="utf-8"><title>Neyvia</title></head><body style="margin:0"><div id="root"></div><script type="module" src="/entry.jsx"></script></body></html>');
  fs.writeFileSync(path.join(buildRoot, 'entry.jsx'), `import React from 'react';import {createRoot} from 'react-dom/client';import {NxShell} from '${path.join(repo, 'web/src/neyvia/next/NxShell.jsx').replaceAll('\\', '/')}';createRoot(document.getElementById('root')).render(<NxShell/>);`);
  const staticRoot = path.join(buildRoot, 'dist');
  await build({ configFile: false, logLevel: 'error', root: buildRoot, plugins: [react()], cacheDir: path.join(buildRoot, 'cache'), build: { outDir: staticRoot, emptyOutDir: true, target: 'esnext' } });
  const env = { ...process.env, PYTHONPATH: path.join(repo, 'src'), PYTHONUTF8: '1', NEYVIA_PROOF_CREDENTIAL_GUARD: '1', NEYVIA_TOOL_AUTO_UPDATE: '0', NEYVIA_COORDINATOR_AUTOSTART: '0', FLUXIO_WATCHDOG_AUTOSTART: '0', NEYVIA_CONNECTED_SERVICE_PORT: String(port), NEYVIA_WEB_PORT: String(port), FLUXIO_LOCAL_SESSION_BOOTSTRAP: '1', NEYVIA_PROOF_ALLOWED_PORTS: JSON.stringify([port]) };
  const log = fs.openSync(path.join(root, 'backend.log'), 'a');
  backend = spawn('C:/Users/user/projects/Neyvia-Dogfood/.venv/Scripts/python.exe', ['scripts/run_web_backend.py', '--root', root, '--host', '127.0.0.1', '--port', String(port), '--static-root', staticRoot, '--skip-runtime-auto-update', '--skip-proof-self-check'], { cwd: repo, env, windowsHide: true, stdio: ['ignore', log, log] });
  fs.closeSync(log);
  await until(async () => { if (backend.exitCode !== null) throw Error(fs.readFileSync(path.join(root, 'backend.log'), 'utf8').slice(-3000)); try { return (await fetch(base + '/api/health')).ok; } catch { return false; } }, 90000);
  const signIn = await fetch(base + '/api/auth/local-session', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' });
  assert.equal(signIn.status, 200); cookie = signIn.headers.getSetCookie().map(value => value.split(';')[0]).join('; ');
  assert.ok(cookie);
  const descriptor = await check('Large MP4 and image return bounded metadata, never text or media bytes', async () => {
    const results = [];
    for (const file of [mp4, webm, image]) {
      const data = await json('/api/ui/panes', { op: 'file.read', args: { path: file } });
      assert.ok(data.media?.identity); assert.equal(data.text, undefined); assert.ok(JSON.stringify(data).length < 4096); results.push(data);
    }
    return results.map(data => ({ name: data.name, media: data.media, size: data.size }));
  });
  // The receipt never includes local directory names; use metadata only for requests below.
  receipt.checks.at(-1).result = descriptor.map(({ name, size, media }) => ({ name, size, kind: media.kind, identityBytes: media.identity.length }));
  const version = descriptor[0].media.version;
  await check('Disk ranges match bytes and reject stale versions or invalid seeks', async () => {
    const bytes = fs.readFileSync(mp4), url = base + '/api/ui/files/raw?path=' + encodeURIComponent(mp4) + '&version=' + encodeURIComponent(version);
    for (const [range, start, end] of [['bytes=0-1023', 0, 1023], ['bytes=1048576-1049599', 1048576, 1049599], ['bytes=-1024', bytes.length - 1024, bytes.length - 1]]) {
      const response = await fetch(url, { headers: { Cookie: cookie, Range: range } });
      assert.equal(response.status, 206); assert.equal(response.headers.get('content-range'), `bytes ${start}-${end}/${bytes.length}`);
      assert.deepEqual(Buffer.from(await response.arrayBuffer()), bytes.subarray(start, end + 1));
    }
    const invalid = await fetch(url, { headers: { Cookie: cookie, Range: 'bytes=999999999-' } }); assert.equal(invalid.status, 416);
    const malformed = await fetch(url, { headers: { Cookie: cookie, Range: 'bytes=not-a-range' } });
    assert.equal(malformed.status, 200); assert.equal(malformed.headers.get('content-range'), null);
    assert.deepEqual(Buffer.from(await malformed.arrayBuffer()), bytes);
    const stale = await fetch(url.replace(encodeURIComponent(version), 'old'), { headers: { Cookie: cookie } }); assert.equal(stale.status, 409);
    return { exactRanges: 3, invalid: invalid.status, malformed: malformed.status, stale: stale.status };
  });
  browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, reducedMotion: 'reduce' });
  await context.addCookies(cookie.split('; ').map(pair => ({ name: pair.split('=')[0], value: pair.slice(pair.indexOf('=') + 1), url: base })));
  page = await context.newPage();
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('response', response => { if (response.url().includes('/files/raw')) receipt.rangeResponses.push({ status: response.status(), range: response.headers()['content-range'] || null }); });
  const live = page.waitForResponse(response => response.url().includes('/api/ui/events') && response.ok(), { timeout: 45000 });
  await page.goto(base, { waitUntil: 'domcontentloaded' }); await page.locator('.nx-root').waitFor(); await live;
  const skip = page.getByRole('button', { name: 'Skip setup', exact: true });
  if (await skip.isVisible()) { await skip.click(); await skip.waitFor({ state: 'hidden' }); }
  async function acknowledged() {
    return until(async () => { const result = await tool('pane.observe', {}); return result.acknowledged && result.visible && result; });
  }
  async function open(kind, target) { await tool('cl', { lines: showLines(kind, target) }); return acknowledged(); }
  async function play() {
    const video = page.locator('.nx-stage video').last(); await video.waitFor();
    await until(() => video.evaluate(element => element.readyState >= 2 && element.videoWidth > 0));
    await video.evaluate(element => element.play());
    await until(() => video.evaluate(element => element.currentTime > 1.1 && !element.paused));
    return video.evaluate(element => ({ width: element.videoWidth, height: element.videoHeight, seconds: element.currentTime, duration: element.duration, paused: element.paused, frames: element.getVideoPlaybackQuality().totalVideoFrames }));
  }
  async function picture(name) {
    const dismiss = page.locator('.nx-toasts').getByRole('button', { name: 'Dismiss', exact: true });
    while (await dismiss.count()) await dismiss.first().click();
    await page.evaluate(() => new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve))));
    const video = page.locator('.nx-stage video').last();
    if (await video.isVisible()) { await video.hover(); await page.waitForTimeout(150); }
    const target = path.join(proof, name + '.png'); await page.screenshot({ path: target }); receipt.screenshots.push(name + '.png');
  }
  await check('SVG opens as acknowledged editable text and saves on disk', async () => {
    const report = await open('file', svg);
    assert.ok(report.contentMatches);
    const editor = page.getByRole('textbox', { name: 'File text', exact: true });
    assert.equal(await editor.inputValue(), svgText);
    const edited = svgText.replace('green', 'teal');
    await editor.fill(edited);
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await until(() => fs.readFileSync(svg, 'utf8') === edited);
    await page.getByText(/^Saved at /).waitFor();
    assert.equal(await page.getByRole('button', { name: 'Save', exact: true }).isDisabled(), true);
    assert.equal(await page.getByText(/Someone else changed this file/).count(), 0);
    const reloaded = await json('/api/ui/panes', { op: 'file.read', args: { path: svg } });
    assert.equal(reloaded.editable, true); assert.equal(reloaded.text, edited);
    await picture('desktop-svg-editor');
    await page.setViewportSize({ width: 390, height: 844 });
    await picture('phone-svg-editor');
    await page.setViewportSize({ width: 1440, height: 900 });
    await editor.fill(edited.replace('teal', 'blue'));
    const external = edited.replace('teal', 'purple');
    fs.writeFileSync(svg, external);
    await page.getByText(/Someone else changed this file/).waitFor();
    await page.getByRole('button', { name: 'Save', exact: true }).click();
    await page.getByRole('alert').filter({ hasText: 'Your edits are still here' }).waitFor();
    assert.equal(fs.readFileSync(svg, 'utf8'), external);
    await page.getByRole('button', { name: 'Load the new version', exact: true }).click();
    await until(async () => await editor.inputValue() === external);
    return { acknowledged: true, contentMatches: report.contentMatches, editable: reloaded.editable, saved: reloaded.text === edited, externalConflictPreserved: true };
  });
  await check('File pane acknowledges a decoded 5 MiB+ MP4 and plays on desktop', async () => {
    const report = await open('file', mp4); const playback = await play(); assert.ok(report.contentMatches); await picture('desktop-file-video');
    await page.locator('.nx-stage video').last().evaluate(element => { element.currentTime = 12; });
    await until(() => page.locator('.nx-stage video').last().evaluate(element => element.currentTime >= 12 && element.readyState >= 2));
    return { acknowledged: true, contentMatches: report.contentMatches, playback, seekSeconds: 12 };
  });
  const publication = await json('/api/ui/outputs', { op: 'publish', args: { path: mp4, title: 'Neyvia film', requestId: 'media-video' } });
  await check('Published open is visible and acknowledged after decoding', async () => {
    await json('/api/ui/outputs', { op: 'open', args: { id: publication.artifact.id } }); await acknowledged();
    const playback = await play(); await picture('desktop-artifact-video'); return playback;
  });
  await check('Outputs resolves a file path beyond the first list page and stale filters', async () => {
    for (let index = 0; index < 31; index++) { const file = path.join(root, `note-${index}.txt`); fs.writeFileSync(file, `Note ${index}`); await json('/api/ui/outputs', { op: 'publish', args: { path: file } }); }
    await open('outputs', mp4); const playback = await play(); await picture('desktop-outputs-video'); return { publicationsAboveVideo: 31, playback };
  });
  await page.setViewportSize({ width: 390, height: 844 });
  await check('Phone file pane and Outputs show a playing video', async () => {
    await open('file', mp4); const file = await play(); await picture('phone-file-video');
    await open('outputs', publication.artifact.id); const outputs = await play(); await picture('phone-outputs-video');
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth); assert.equal(overflow, false);
    return { file, outputs, overflow };
  });
  await check('WebM plays and a large image decodes in file panes and Outputs', async () => {
    for (const kind of ['file', 'artifact']) { await open(kind, webm); await play(); await open(kind, image); await until(() => page.locator('.nx-stage img').last().evaluate(element => element.naturalWidth > 0)); }
    const published = await json('/api/ui/outputs', { op: 'publish', args: { path: image, title: 'Film frame' } });
    await open('outputs', published.artifact.id); await picture('phone-outputs-image');
    const publishedVideo = await json('/api/ui/outputs', { op: 'publish', args: { path: webm, title: 'WebM film' } });
    await open('outputs', publishedVideo.artifact.id); return { webm: await play(), largeImageBytes: fs.statSync(image).size };
  });
  await check('Unsupported video reports failure instead of acknowledging a loaded frame', async () => {
    const rejected = await json('/api/ui/tools/call', { tool: 'neyvia.cl', arguments: { lines: showLines('file', broken) }, _expectedStateRoot: root }, true);
    assert.equal(rejected.ok, false);
    await page.getByRole('alert').filter({ hasText: 'This video could not be played' }).waitFor();
    const report = await tool('pane.observe', {}); assert.equal(report.acknowledged, false); return { acknowledged: report.acknowledged };
  });
  await check('The 2 MiB bound still rejects text observation', async () => {
    const response = await fetch(base + '/api/ui/tools/call', { method: 'POST', headers: { Cookie: cookie, 'Content-Type': 'application/json' }, body: JSON.stringify({ tool: 'neyvia.cl', arguments: { lines: showLines('file', largeText) }, _expectedStateRoot: root }) });
    const data = await response.json(); assert.match(JSON.stringify(data), /bounded to 2 MiB/); return { rejected: true };
  });
  assert.deepEqual(errors, []);
  receipt.ok = true;
  fs.rmSync(path.join(proof, 'failure.png'), { force: true });
} catch (error) {
  receipt.ok = false; receipt.error = String(error.stack || error); process.exitCode = 1; console.error(receipt.error);
  if (page && !page.isClosed()) { await page.screenshot({ path: path.join(proof, 'failure.png') }); console.error((await page.locator('body').innerText()).slice(-2500)); }
}
finally {
  await browser?.close();
  if (backend && backend.exitCode === null) { backend.kill(); await until(() => backend.exitCode !== null || backend.signalCode !== null, 15000); }
  receipt.finishedAt = new Date().toISOString();
  fs.writeFileSync(path.join(proof, 'verification.json'), JSON.stringify(receipt, null, 2) + '\n');
  console.log('Proof root:', root);
}
