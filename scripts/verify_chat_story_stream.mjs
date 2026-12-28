import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';

const ui = 'http://127.0.0.1:14931';
const service = 'http://127.0.0.1:47932';
const runtime = process.env.STORY_FIXTURE_ROOT || '.agent_control/proofs/chat-story';
const note = await readFile(`${runtime}/.agent_control/neyvia_admin_password.txt`, 'utf8');
const credentials = { username: note.match(/^Username: (.+)$/m)[1].trim(), password: note.match(/^Password: (.+)$/m)[1].trim() };
const fixture = JSON.parse(await readFile(`${runtime}/fixture.json`, 'utf8'));
const browser = await chromium.launch({ headless: true });
try {
  const context = await browser.newContext();
  await context.grantPermissions(['local-network-access'], { origin: 'http://tauri.localhost' });
  assert.equal((await context.request.post(`${service}/api/auth/login`, { data: credentials })).status(), 200);
  for (const field of ['momentId', 'anchorId']) {
    for (const value of [[], {}, ['id'], { id: 'value' }]) {
      const response = await context.request.post(`${service}/api/backend`, { data: { command: 'connected_session_story_command', payload: { id: fixture.otherSessionId, [field]: value } } });
      assert.equal(response.status(), 400);
    }
  }
  const response = await context.request.post(`${service}/api/backend`, { data: { command: 'connected_session_story_command', payload: { id: fixture.otherSessionId, latest: true } } });
  const payload = await response.json();
  const clip = (payload.data || payload).moments.flatMap(moment => moment.media).find(asset => asset.kind === 'video');
  assert.ok(clip);
  const asset = { ...clip, url: `${service}/api/connected/media?session=${encodeURIComponent(fixture.otherSessionId)}&media=${clip.mediaRef}&slowStory=1` };
  const componentCode = await (await context.request.get(`${ui}/src/neyvia/next/NxStoryVideo.jsx`)).text();
  const reactPath = componentCode.match(/from "([^"]+\/react\.js[^"]*)"/)[1];
  const reactDomPath = reactPath.replace('/react.js', '/react-dom_client.js').split('?')[0];
  // Only the document is supplied by the harness. The production React video,
  // auth bootstrap and byte-range requests run directly from the desktop origin.
  await context.clearCookies();
  const page = await context.newPage();
  // Serve development modules to the desktop-origin harness. Media and auth go
  // straight to the isolated PC service, without interception or buffering.
  await page.route(`${ui}/**`, async route => {
    const response = await route.fetch();
    await route.fulfill({ response, headers: { ...response.headers(), 'access-control-allow-origin': 'http://tauri.localhost' } });
  });
  const errors = [], ranges = [], failed = [], consoleErrors = [];
  let largestResponse = 0, largestFinished = 0;
  page.on('pageerror', error => errors.push(error.message));
  page.on('console', message => { if (message.type() === 'error') consoleErrors.push(message.text().replace(/(?:neyviaSession|mediaToken|token)=[^&\s'"]+/g, 'token=redacted')); });
  page.on('requestfailed', request => failed.push({ path: new URL(request.url()).pathname, error: request.failure()?.errorText }));
  page.on('request', request => { if (request.url().includes('slowStory=1')) ranges.push(request.headers().range || ''); });
  page.on('response', response => { if (response.url().includes('slowStory=1')) largestResponse = Math.max(largestResponse, Number(response.headers()['content-length'] || 0)); });
  page.on('requestfinished', async request => {
    if (request.url().includes('slowStory=1')) largestFinished = Math.max(largestFinished, Number((await request.response())?.headers()['content-length'] || 0));
  });
  await page.route('http://tauri.localhost/story-stream-check', route => route.fulfill({ contentType: 'text/html', body: `<!doctype html><html><body><div id="root"></div><script type="module">
    import RefreshRuntime from '${ui}/@react-refresh';
    RefreshRuntime.injectIntoGlobalHook(window);
    window.$RefreshReg$ = () => {};
    window.$RefreshSig$ = () => type => type;
    window.__vite_plugin_react_preamble_installed__ = true;
    window.__TAURI_INTERNALS__ = {};
    window.__NEYVIA_UI_SOURCE__ = '${service}';
    const { default: React } = await import('${ui}${reactPath}');
    const { default: { createRoot } } = await import('${ui}${reactDomPath}');
    const { installServiceAuth } = await import('${ui}/src/neyvia/next/nxServiceAuth.js');
    installServiceAuth();
    const { StoryVideo } = await import('${ui}/src/neyvia/next/NxStoryVideo.jsx');
    createRoot(document.getElementById('root')).render(React.createElement(StoryVideo, ${JSON.stringify({ asset, sessionId: fixture.otherSessionId })}));
    </script></body></html>` }));
  const started = Date.now();
  await page.goto('http://tauri.localhost/story-stream-check');
  await page.locator('video').waitFor({ timeout: 12000 }).catch(async error => {
    console.log(JSON.stringify({ errors, failed, consoleErrors: consoleErrors.slice(0, 4), body: await page.locator('body').innerText() }));
    throw error;
  });
  await page.waitForFunction(() => document.querySelector('video')?.readyState >= 1, null, { timeout: 15000 });
  await page.locator('video').evaluate(video => video.play());
  await page.waitForFunction(() => document.querySelector('video')?.currentTime > 0.15);
  const firstPlayMs = Date.now() - started;
  assert.ok(largestResponse >= 32 * 1024 * 1024);
  assert.ok(largestFinished < 32 * 1024 * 1024, 'Playback waited for the entire clip');
  assert.ok(firstPlayMs < 15000, 'The deliberately slow transfer should still be playing early');
  assert.ok(ranges.some(range => range.startsWith('bytes=')));
  assert.equal(await page.locator('video').evaluate(video => video.src.startsWith('http:') && video.crossOrigin === 'anonymous'), true);
  assert.equal(await page.locator('video').evaluate(video => {
    const source = new URL(video.src);
    return source.searchParams.has('mediaToken') && !source.searchParams.has('neyviaSession');
  }), true);
  await page.locator('video').evaluate(video => { video.currentTime = 2; });
  await page.waitForFunction(() => document.querySelector('video')?.currentTime >= 2 && !document.querySelector('video').seeking);
  // Fixture service runs with STORY_TICKET_TTL=5. Expire the real capability,
  // then force a new native range request using that old URL. The component
  // must mint a new one and retain the paused position without user action.
  await page.locator('video').evaluate(video => {
    video.pause();
    window.storyBeforeRenewal = { src: video.src, time: video.currentTime };
  });
  await page.waitForTimeout(5300);
  const expired = await page.evaluate(async () => {
    const response = await fetch(window.storyBeforeRenewal.src, { headers: { Range: 'bytes=0-1' } });
    return response.status;
  });
  assert.equal(expired, 401);
  await page.locator('video').evaluate(video => video.load());
  await page.waitForFunction(() => {
    const video = document.querySelector('video');
    return video?.src !== window.storyBeforeRenewal.src && video?.readyState >= 2 &&
      Math.abs(video.currentTime - window.storyBeforeRenewal.time) < 0.25;
  });
  assert.equal(await page.locator('video').evaluate(video => video.paused), true);
  await page.locator('video').evaluate(video => video.play());
  await page.waitForFunction(() => document.querySelector('video').currentTime > window.storyBeforeRenewal.time + 0.1);
  const untrusted = await context.request.get(`${service}/api/connected/media?session=chat&media=clip`, { headers: { Origin: 'https://attacker.example' } });
  assert.equal(untrusted.status(), 401);
  assert.equal(untrusted.headers()['access-control-allow-origin'], undefined);
  // A second native failure within ten seconds must not request another ticket.
  // The first renewal above used a real expired credential; corrupt only the
  // current media URL here to exercise the bounded terminal failure path.
  let extraTickets = 0;
  page.on('request', request => { if (new URL(request.url()).pathname === '/api/connected/media-ticket') extraTickets++; });
  await page.locator('video').evaluate(video => {
    video.pause();
    const invalid = new URL(video.src);
    invalid.searchParams.set('mediaToken', 'invalid-test-ticket');
    video.src = invalid.toString();
  });
  await page.locator('.nx-story-unavailable').waitFor();
  assert.equal(extraTickets, 0);
  const logout = await page.evaluate(async ({ ui, service, source }) => {
    const { serviceStreamSrc } = await import(`${ui}/src/neyvia/next/nxServiceAuth.js`);
    const url = await serviceStreamSrc(source);
    const before = await fetch(url, { headers: { Range: 'bytes=0-1' } });
    const response = await fetch(`${service}/api/auth/logout`, { method: 'POST' });
    return { url, before: before.status, status: response.status };
  }, { ui, service, source: asset.url });
  assert.equal(logout.before, 206);
  assert.equal(logout.status, 200);
  const revoked = await context.request.get(logout.url, { headers: { Origin: 'http://tauri.localhost', Range: 'bytes=0-1' } });
  assert.equal(revoked.status(), 401);
  assert.deepEqual(errors, []);
  const result = { origin: 'http://tauri.localhost', malformedIdsStatus: 400, nativeHttpSource: true,
    firstPlayMs, largestResponseBytes: largestResponse, largestCompletedResponseAtPlayback: largestFinished,
    playsBeforeFullTransfer: true, byteRanges: true, seeking: true, scopedMediaToken: true,
    expiredStatus: expired, automaticRenewal: true, resumedPosition: true, retriesPerTenSeconds: 1,
    repeatedFailureStops: true, logoutRevokesTicket: true, untrustedCorsDenied: true, pageErrors: errors };
  await mkdir('docs/proof/chat-story/version-media', { recursive: true });
  await writeFile('docs/proof/chat-story/version-media/stream-checks.json', JSON.stringify(result, null, 2) + '\n');
  console.log(JSON.stringify(result));
} finally { await browser.close(); }
