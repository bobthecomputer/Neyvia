// Apply update's real boot check, before and after switching. No visible window.
import { chromium } from 'playwright';
import { writeFile, mkdir } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';

const readCommands = new Set(['onboarding_state_command', 'settings_get_command',
  'connected_sessions_list_command', 'connected_network_chats_command', 'connected_session_read_command',
  'neyvia_update_apply_status_command', 'neyvia_update_status_command',
  'neyvia_registry_command', 'neyvia_sidebar_command', 'neyvia_activity_command',
  // Reads the shell makes while it opens. Refusing them sent the sidebar into 100-200 failed reads per check and the
  // check ran out of time on a busy PC: both Apply stops of 31 Oct 21:35 and 1 Nov 07:22.
  'sidebar_state_command', 'connected_provider_options_command', 'memory_list_command',
  'nightshift_summary_command', 'nightshift_resources_command']);
const flag = name => { const i = process.argv.indexOf(name); return i < 0 ? null : process.argv[i + 1]; };
const timeout = Number(flag('--timeout') || 30000);

async function blankPage(browser) {
  const context = await browser.newContext({ viewport: { width: 1440, height: 900 }, serviceWorkers: 'block' });
  try {
    return { context, page: await context.newPage() };
  } catch (error) {
    await context.close();
    throw error;
  }
}

async function check(browser, { port, build, cookies }, prepared) {
  if (!Number.isInteger(port) || port < 1024 || port > 65535) throw new Error('Choose a service port.');
  const origin = `http://127.0.0.1:${port}`;
  const started = performance.now();
  const result = { ok: false, blank: true, errors: [], steps: [] };
  // Each step's time, and the one that did not finish, so a time-out names what was slow (1 Nov: two Apply runs stopped
  // on "did not finish opening in time" with no step named).
  let stepName = 'starting', stepAt = performance.now();
  const step = name => { result.steps.push({ step: stepName, ms: Math.round(performance.now() - stepAt) }); stepName = name; stepAt = performance.now(); };
  let context;
  try {
    const blank = await (prepared || blankPage(browser));
    context = blank.context;
    const page = blank.page;
    if (cookies) await context.addCookies(cookies);
    const setupResponse = await context.request.post(`${origin}/api/backend`, { data: { command: 'onboarding_state_command', payload: {} } });
    if (!setupResponse.ok()) throw new Error('The automatic check needs the update’s signed in session.');
    const setup = (await setupResponse.json()).data?.state;
    if (!setup) throw new Error('The app could not report whether setup is complete.');
    if (setup.firstRun && !setup.dismissed) {
      result.firstRun = true;
      throw new Error('Finish setup in Neyvia before checking this update.');
    }
    await context.route(`${origin}/**`, async route => {
      const url = new URL(route.request().url());
      const request = route.request();
      if (!['GET', 'HEAD'].includes(request.method())) {
        let command;
        try { command = request.postDataJSON()?.command; } catch { /* Refuse an unknown write. */ }
        if (url.pathname !== '/api/backend' || !readCommands.has(command)) {
          (result.blockedCommands ||= []).push(command || 'unknown');
          // App startup can request writes (for example creating Main chat).
          // Refuse those while still checking the actual rendered navigation.
          return route.fulfill({ status: 403, contentType: 'application/json', body: JSON.stringify({ ok: false, error: 'The automatic check only reads the app.' }) });
        }
      }
      if (!build || url.pathname.startsWith('/api/') || request.method() !== 'GET') return route.continue();
      const relative = decodeURIComponent(url.pathname).replace(/^\/+/, '');
      const file = path.resolve(build, relative === 'control' || !relative ? 'index.html' : relative);
      if (!file.startsWith(build + path.sep)) return route.abort();
      try { await route.fulfill({ path: file }); }
      catch { await route.fulfill({ status: 404, body: 'File not found' }); }
    });
    step('opening the app');
    page.on('pageerror', error => result.errors.push(error.message));
    step('loading the document');
    await page.goto(`${origin}/control`, { waitUntil: 'commit', timeout });
    step('waiting for the shell');
    await page.waitForFunction(() => document.querySelector('.nx-root')?.innerText.trim().length > 15, null, { timeout });
    result.blank = false;
    step('opening Settings');
    // Older builds show a setup button without the current overlay. Do not
    // click through either screen, even if a service already reported ready.
    if (await page.locator('.nx-onb-scrim:visible').first().isVisible()
        || await page.getByRole('button', { name: 'Skip setup', exact: true }).first().isVisible()) {
      result.firstRun = true;
      throw new Error('Finish setup in Neyvia before checking this update.');
    }
    await page.getByRole('button', { name: 'Settings', exact: true }).first().click({ timeout });
    // Where Neyvia's version shows: since 18 Dec the part "Updates and help" of the page "Privacy, clean-up and updates";
    // on 17 Dec a group "Updates and help"; before that "Updates", at times under "More settings", headed "Neyvia updates".
    const updates = page.getByRole('radio', { name: /^Updates( and help)?$/ }).or(page.getByRole('button', { name: /^Updates( and help)?$/ })).first();
    const upkeep = page.getByRole('button', { name: 'Privacy, clean-up and updates', exact: true }).first();
    const more = page.getByRole('button', { name: 'More settings' }).first();
    const section = page.locator('#nx-set-sec-updates').or(page.getByRole('heading', { name: 'Neyvia updates', exact: true })).first();
    await updates.or(upkeep).or(more).or(section).first().waitFor({ timeout });
    if (!(await section.isVisible()) && !(await updates.isVisible())) {
      const door = (await upkeep.isVisible()) ? upkeep : more;
      step(door === upkeep ? 'opening Privacy, clean-up and updates' : 'opening More settings');
      await door.click();
      await updates.or(section).first().waitFor({ timeout });
    }
    if (!(await section.isVisible()) && await updates.isVisible()) await updates.click();
    await section.waitFor({ timeout });
    await page.waitForLoadState('domcontentloaded', { timeout });
    step('done');
    result.ok = result.errors.length === 0;
  } catch (error) {
    const detail = error.name === 'TimeoutError' ? `The app did not finish opening in time (stuck at: ${stepName}, after ${Math.round((performance.now() - stepAt) / 1000)} s).` : String(error.message || error);
    result.errors.push(detail.replace(/((?:grand_agent_session=|Bearer\s+))[^\s;]+/gi, '$1[redacted]'));
  } finally {
    await context?.close();
    result.ms = Math.round(performance.now() - started);
  }
  return result;
}

const executablePath = [chromium.executablePath(), 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe', // on a Mac both sit in Applications
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge'].find(existsSync);
// Without one of these Playwright still starts its own small headless browser, where only that one was installed.
const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) }).catch(error => {
  throw /Executable doesn't exist/.test(error?.message) ? new Error('The page check needs Chrome or Edge installed on this computer.') : error;
});
try {
  if (process.argv.includes('--worker')) {
    const { createInterface } = await import('node:readline');
    let prepared = blankPage(browser);
    prepared.catch(() => {}); // check reports the error when the request arrives
    for await (const line of createInterface({ input: process.stdin, crlfDelay: Infinity })) {
      console.log(JSON.stringify(await check(browser, JSON.parse(line), prepared)));
      prepared = blankPage(browser);
      prepared.catch(() => {});
    }
  } else {
    let input = '';
    if (process.argv.includes('--session-stdin')) for await (const chunk of process.stdin) input += chunk;
    const result = await check(browser, { port: Number(process.argv[2]),
      build: flag('--build') && path.resolve(flag('--build')), cookies: input && JSON.parse(input) });
    const output = flag('--out');
    if (output) { await mkdir(path.dirname(output), { recursive: true }); await writeFile(output, JSON.stringify(result, null, 2) + '\n'); }
    console.log(JSON.stringify(result));
    if (!result.ok) process.exitCode = 1;
  }
} finally {
  await browser.close();
}
