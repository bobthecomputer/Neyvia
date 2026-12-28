// Real live-UI footage only; no fixtures, route interception or owner-screen windows.
import { chromium } from 'playwright';
import { mkdir, writeFile, readFile } from 'node:fs/promises';
import { join } from 'node:path';
import { createHash } from 'node:crypto';

const origin = 'http://127.0.0.1:47881';
const root = 'C:/Users/user/Videos/Neyvia-trailers/ui';
const input = process.argv[2] ? JSON.parse(await readFile(process.argv[2], 'utf8')) : { name: 'observe', steps: [] };
if (!/^[a-z0-9-]+$/.test(input.name)) throw new Error('Use a plain take name');
const take = join(root, `${new Date().toISOString().replace(/[:.]/g, '-')}-${input.name}`);
await mkdir(take, { recursive: true });
const viewport=input.viewport||{width:1920,height:1080};
if(!Number.isInteger(viewport.width)||!Number.isInteger(viewport.height)||viewport.width<800||viewport.width>3840||viewport.height<600||viewport.height>2160)throw new Error('Capture viewport must be 800-3840 by 600-2160');
const receipt = { schema: 'neyvia.trailer.ui-take.v1', origin, take, startedAt: new Date().toISOString(), viewport, deviceScaleFactor: 2, mocked: false, observations: [], actions: [], errors: [], networkFailures: [] };
const browser = await chromium.launch({ headless: true });
const context = await browser.newContext({ viewport: receipt.viewport, deviceScaleFactor: 2, recordVideo: { dir: take, size: input.videoSize || receipt.viewport }, reducedMotion: 'no-preference' });
const page = await context.newPage();
page.on('pageerror', error => receipt.errors.push({ kind: 'pageerror', message: error.message }));
page.on('requestfailed', request => receipt.networkFailures.push({ path: new URL(request.url()).pathname, error: request.failure()?.errorText }));
page.on('response', response => { if (response.status() >= 400) receipt.networkFailures.push({ path: new URL(response.url()).pathname, status: response.status() }); });
let pointer = { x: 1800, y: 1000 };
async function observe(label) {
  const path = join(take, `${String(receipt.observations.length).padStart(2, '0')}-${label}.png`);
  const bytes = await page.screenshot({ path, fullPage: false });
  const state = await page.locator('body').innerText();
  const controls = await page.locator('button,textarea,input,[role="button"],[role="textbox"],[role="tab"],a').evaluateAll(elements => elements.filter(e => e.getClientRects().length).map(e => ({ tag: e.tagName, role: e.getAttribute('role'), label: e.getAttribute('aria-label'), title: e.getAttribute('title'), text: e.innerText?.slice(0, 180), placeholder: e.getAttribute('placeholder') })));
  const observation = { label, path, sha256: createHash('sha256').update(bytes).digest('hex'), url: page.url(), text: state, controls, at: new Date().toISOString() };
  receipt.observations.push(observation);
  await writeFile(join(take, `${label}.json`), JSON.stringify(observation, null, 2));
  await writeFile(join(take, 'receipt.json'), JSON.stringify(receipt, null, 2));
  console.log(JSON.stringify({ phase: 'observed', label, path }));
}
try {
  const auth = await context.request.post(`${origin}/api/auth/local-session`, { data: {} });
  if (!auth.ok()) throw new Error(`Local-session authentication: HTTP ${auth.status()}`);
  await page.goto(`${origin}/control`, { waitUntil: 'domcontentloaded', timeout: 45000 });
  await page.locator('button').first().waitFor({ timeout: 45000 });
  await page.waitForTimeout(3500);
  await observe('initial');
  for (const [i, step] of input.steps.entries()) {
    if (step.kind === 'media') {
      const matches=[];
      for(const frame of page.frames()) {
        const video=frame.getByLabel(step.name,{exact:true});
        if(await video.count()===1) matches.push(video);
      }
      if(matches.length!==1) throw new Error(`Step ${i}: media target is not unique`);
      const video=matches[0];
      await video.scrollIntoViewIfNeeded();
      const startedAt=await video.evaluate(async (element, at) => {
        element.muted=true;
        if(element.readyState<1) await new Promise((ok,fail)=>{element.addEventListener('loadedmetadata',ok,{once:true});element.addEventListener('error',()=>fail(new Error('Video metadata failed')),{once:true});});
        if(Math.abs(element.currentTime-at)>0.1) await new Promise((ok,fail)=>{
          const timer=setTimeout(()=>fail(new Error('Video seek timed out')),30000);
          element.addEventListener('seeked',()=>{clearTimeout(timer);ok();},{once:true});
          element.currentTime=at;
        });
        await element.play();
        return element.currentTime;
      },step.at||0);
      await page.waitForTimeout(step.ms||1800);
      const playback=await video.evaluate(element=>({currentTime:element.currentTime,duration:element.duration,paused:element.paused,readyState:element.readyState,width:element.videoWidth,height:element.videoHeight,muted:element.muted,error:element.error?.message||null}));
      if(Math.abs(startedAt-(step.at||0))>0.25||playback.error||playback.paused||playback.currentTime<=startedAt+0.5||playback.width!==1920||playback.height!==1080) throw new Error('Playback/seek check failed: '+JSON.stringify({startedAt,requestedAt:step.at||0,...playback}));
      receipt.actions.push({index:i,kind:'playback-proof',name:step.name,requestedAt:step.at||0,startedAt,...playback});
      await video.evaluate(element=>element.pause());
    } else if (step.kind === 'wait') {
      if (step.text) await page.getByText(step.text, { exact: false }).first().waitFor({ timeout: step.timeoutMs || 60000 });
      await page.waitForTimeout(step.ms || 2000);
    } else {
      let target = step.role ? page.getByRole(step.role, { name: step.name, exact: step.exact !== false }) : step.title ? page.getByTitle(step.title, { exact: true }) : step.placeholder ? page.getByPlaceholder(step.placeholder, { exact: true }) : page.getByText(step.text, { exact: step.exact !== false });
      const count=await target.count();
      if(step.matchCount!==undefined && Number.isInteger(step.index)) {
        if(count!==step.matchCount || step.index<0 || step.index>=count) throw new Error(`Step ${i}: observed duplicate count changed`);
        target=target.nth(step.index);
      } else if(count!==1) throw new Error(`Step ${i}: target is not unique`);
      await target.waitFor({ state: 'visible', timeout: 15000 });
      const box = await target.boundingBox();
      if (!box) throw new Error(`Step ${i}: target has no visible bounds`);
      const dest = { x: box.x + box.width / 2, y: box.y + box.height / 2 };
      for (let frame = 1; frame <= 45; frame++) {
        const t = frame / 45, ease = t * t * (3 - 2 * t);
        await page.mouse.move(pointer.x + (dest.x - pointer.x) * ease, pointer.y + (dest.y - pointer.y) * ease);
        await page.waitForTimeout(20);
      }
      pointer = dest;
      if (step.kind === 'fill') await target.fill(step.value);
      else if (step.kind === 'press') await target.press(step.key);
      else if (step.kind === 'click') await target.click();
      else throw new Error(`Unsupported step kind: ${step.kind}`);
      await page.waitForTimeout(step.holdMs || 2000);
    }
    receipt.actions.push({ index: i, ...step, at: new Date().toISOString() });
    await observe(`step-${i}`);
  }
  receipt.ok = true;
} catch (error) {
  receipt.ok = false;
  receipt.errors.push({ kind: 'journey', message: error.message });
  await observe('failure').catch(() => {});
} finally {
  const video = page.video();
  receipt.phase = 'finalizing-video';
  await writeFile(join(take, 'receipt.json'), JSON.stringify(receipt, null, 2));
  await context.close();
  receipt.video = await video.path();
  await browser.close();
  receipt.finishedAt = new Date().toISOString();
  receipt.phase = receipt.ok ? 'completed' : 'failed';
  await writeFile(join(take, 'receipt.json'), JSON.stringify(receipt, null, 2));
}
console.log(JSON.stringify({ ok: receipt.ok, take, video: receipt.video, stills: receipt.observations.map(x => x.path), errors: receipt.errors }));
if (!receipt.ok) process.exitCode = 1;
