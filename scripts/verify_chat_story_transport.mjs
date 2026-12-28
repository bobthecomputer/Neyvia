import { chromium } from 'playwright';
import assert from 'node:assert/strict';
import { mkdir, readFile, writeFile } from 'node:fs/promises';

const base = process.env.STORY_UI_URL || 'http://127.0.0.1:14931';
const proof = process.env.STORY_PROOF_DIR || 'docs/proof/chat-story/followups';
const runtime = '.agent_control/proofs/chat-story';
const note = await readFile(`${runtime}/.agent_control/neyvia_admin_password.txt`, 'utf8');
const credentials = { username: note.match(/^Username: (.+)$/m)[1].trim(), password: note.match(/^Password: (.+)$/m)[1].trim() };
const fixture = JSON.parse(await readFile(`${runtime}/fixture.json`, 'utf8'));
const browser = await chromium.launch({ headless: true });
let page;
try {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 } });
  page = await context.newPage();
  const errors = [], calls = [], mediaResponses = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('request', request => { if (request.url().endsWith('/api/backend')) calls.push(request.postDataJSON()); });
  page.on('response', response => { if (response.url().includes('/api/connected/media') || response.url().includes('/api/auth/local-session')) mediaResponses.push({ status: response.status(), path: new URL(response.url()).pathname }); });
  assert.equal((await page.request.post(`${base}/api/auth/login`, { data: credentials })).status(), 200);
  const updates = JSON.parse(await readFile(`${runtime}/updates.json`, 'utf8'));
  for (let i = 0; i < 35; i++) updates.push({ id: `page-check-${i}`, seq: 2500 + i, kind: 'assistant', at: new Date().toISOString(), data: { text: `Page check moment ${i}. The sample work continues.` } });
  await writeFile(`${runtime}/updates.json`, JSON.stringify(updates));
  await page.goto(`${base}/control`);
  await page.getByRole('button', { name: 'Skip setup', exact: true }).waitFor({ timeout: 3000 }).then(() => page.getByRole('button', { name: 'Skip setup', exact: true }).click()).catch(() => {});
  await page.getByText('Follow a design as it grows · Sample chat', { exact: true }).first().click();
  const card = page.getByRole('region', { name: 'Story so far', exact: true });
  await card.getByRole('button', { name: /^Story so far/ }).click();
  await card.waitFor({ timeout: 30000 });
  await card.getByText('Page check moment 34.', { exact: false }).waitFor({ timeout: 30000 });
  assert.equal(calls.filter(call => call?.command === 'connected_session_story_command').length, 0, 'Card must not read the timeline');
  await card.getByRole('button', { name: 'Show beside' }).click();
  const story = page.getByRole('region', { name: 'Story', exact: true });
  await story.locator('.nx-story-timeline article').first().waitFor();
  assert.equal(await story.locator('article').count(), 20);
  await page.waitForFunction(() => document.querySelector('.nx-story-timeline article')?.dataset.storyId === 'page-check-15');
  await mkdir(proof, { recursive: true });
  await page.screenshot({ path: `${proof}/desktop-latest.png` });
  await page.setViewportSize({ width: 390, height: 844 });
  await page.getByRole('button', { name: "Close Who's on it", exact: true }).click();
  await card.getByRole('button', { name: 'Show beside' }).click();
  await page.waitForFunction(() => {
    const timeline = document.querySelector('.nx-story-timeline');
    return timeline && timeline.querySelectorAll('article').length === 20 && timeline.scrollHeight - timeline.clientHeight - timeline.scrollTop < 3;
  });
  await page.screenshot({ path: `${proof}/phone-latest.png` });
  await page.setViewportSize({ width: 1440, height: 900 });
  for (let i = 0; i < 2; i++) {
    const first = await story.locator('article').first().getAttribute('data-story-id');
    await story.getByRole('button', { name: 'Earlier moments', exact: true }).click();
    await page.waitForFunction(id => document.querySelector('.nx-story-timeline article')?.dataset.storyId !== id, first);
  }
  assert.equal(calls.filter(call => call?.payload?.momentId).length, 0, 'Collapsed timeline must not read full details');
  const steps = story.locator('.nx-story-details').filter({ has: page.locator('summary', { hasText: '239 steps' }) }).first();
  await steps.locator(':scope > summary').click();
  await steps.locator('details').first().waitFor();
  assert.equal(await steps.locator('details').count(), 40);
  await steps.getByRole('button', { name: 'More steps' }).click();
  await page.waitForFunction(() => document.querySelectorAll('.nx-story-details[open] > details').length === 80);
  await story.getByRole('button', { name: 'Next moments', exact: true }).click();
  await story.getByRole('button', { name: 'Earlier moments', exact: true }).waitFor();
  await page.waitForFunction(() => document.querySelector('.nx-story-timeline article')?.dataset.storyId === 'page-check-7');
  assert.equal(await story.locator('article').count(), 20);
  await story.getByRole('button', { name: 'Play', exact: true }).click();
  await story.getByRole('button', { name: 'Pause Story' }).click();
  await page.waitForFunction(() => document.querySelector('.nx-story-frame article')?.dataset.storyId === 'story-1');
  const slider = story.getByRole('slider', { name: 'Choose a moment' });
  await slider.press('End');
  await story.getByText('Page check moment 34.', { exact: false }).waitFor();
  await slider.press('Home');
  for (let i = 0; i < 19; i++) await slider.press('ArrowRight');
  await story.getByText('Page check moment 6.', { exact: false }).waitFor();
  await story.getByRole('button', { name: 'Next moment', exact: true }).click();
  await story.getByText('Page check moment 7.', { exact: false }).waitFor();
  // Exercise the desktop branch against real binary HTTP, without Tauri IPC or a base64 clip.
  // The real bootstrap releases a bearer token only to the desktop shell origin.
  await page.route(`${base}/api/**`, async route => {
    const response = await route.fetch({ headers: { ...route.request().headers(), origin: 'http://tauri.localhost' } });
    await route.fulfill({ response });
  });
  await page.evaluate(async base => {
    window.__TAURI_INTERNALS__ = {};
    window.__NEYVIA_UI_SOURCE__ = base;
    const { installServiceAuth } = await import('/src/neyvia/next/nxServiceAuth.js');
    installServiceAuth();
  }, base);
  await slider.press('Home');
  for (let i = 0; i < 10; i++) await slider.press('ArrowRight');
  const video = story.locator('video');
  await page.waitForFunction(() => document.querySelector('.nx-story video')?.src.includes('mediaToken=')).catch(async error => {
    console.log(JSON.stringify({ story: await story.innerText(), mediaResponses, errors }));
    throw error;
  });
  await video.evaluate(element => element.play());
  await page.waitForTimeout(400);
  assert.ok(await video.evaluate(element => element.currentTime > 0 && !element.error));
  const clipResponse = await page.request.post(`${base}/api/backend`, { data: { command: 'connected_session_story_command', payload: { id: fixture.sessionId, offset: 0 } } });
  const clipPayload = await clipResponse.json();
  const clipRef = (clipPayload.data || clipPayload).moments.flatMap(moment => moment.media).find(asset => asset.kind === 'video').mediaRef;
  assert.equal(calls.some(call => call?.command === 'connected_session_media_command' && call?.payload?.mediaRef === clipRef), false);
  await page.getByRole('searchbox', { name: 'Search chats', exact: true }).fill('Another Story');
  await page.getByText('Another Story · Sample chat', { exact: true }).first().click();
  const otherCard = page.getByRole('region', { name: 'Story so far', exact: true });
  await otherCard.getByRole('button', { name: /^Story so far/ }).click();
  await otherCard.getByText('This chat has its own Story.').waitFor();
  await otherCard.getByRole('button', { name: 'Show beside' }).click();
  await story.getByText('A separate conversation.').waitFor();
  assert.equal(await story.getByRole('button', { name: 'Close Play mode' }).count(), 0);
  assert.equal(await story.locator('article').count(), 2);
  assert.deepEqual(errors, []);
  const result = { cardHasNoPageReads: true, pageSize: 20, detailPageSize: 40, detailAppend: 80,
    opensLatest: true, replayCrossesPage: true, seekAcrossPages: true, desktopNativePlayback: true, chatSwitchResetsStory: true, pageErrors: errors };
  await writeFile(`${proof}/transport-checks.json`, JSON.stringify(result, null, 2) + '\n');
  console.log(JSON.stringify(result));
} catch (error) {
  await mkdir(proof, { recursive: true });
  await page?.screenshot({ path: `${proof}/journey-failure.png` });
  console.error((await page?.locator('body').innerText())?.slice(-6000));
  throw error;
} finally {
  await page?.unrouteAll({ behavior: 'ignoreErrors' });
  await browser.close();
}
