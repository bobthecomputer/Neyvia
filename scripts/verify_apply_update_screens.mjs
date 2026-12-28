import { chromium } from 'playwright';
import path from 'node:path';
import { existsSync } from 'node:fs';
const port = Number(process.argv[2]), out = process.argv[3];
if (!port || [47880, 47881].includes(port)) throw new Error('Disposable service required');
let input = '';
for await (const chunk of process.stdin) input += chunk;
const executablePath = [chromium.executablePath(), 'C:/Program Files/Google/Chrome/Application/chrome.exe',
  'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'].find(existsSync);
const browser = await chromium.launch({ headless: true, executablePath });
const screens = [];
try {
  for (const [name, width, height] of [['desktop', 1440, 900], ['phone', 390, 844]]) {
    const context = await browser.newContext({ viewport: { width, height }, serviceWorkers: 'block' });
    await context.addCookies(JSON.parse(input));
    const page = await context.newPage();
    const errors = [];
    page.on('pageerror', error => errors.push(error.message));
    await page.goto(`http://127.0.0.1:${port}/control`);
    await page.getByRole('button', { name: 'Settings', exact: true }).first().click();
    await page.getByRole('button', { name: 'Updates and help', exact: true }).click();
    await page.locator('#nx-set-sec-updates').waitFor();
    await page.getByText('Applied in', { exact: false }).first().waitFor();
    if (process.argv.includes('--resume-failed')) {
      await page.getByText('not continued', { exact: false }).first().waitFor();
    }
    if (!await page.getByRole('button', { name: 'Go back to the previous version', exact: true }).isEnabled()) {
      throw new Error('A completed update must keep rollback available');
    }
    const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth);
    await page.screenshot({ path: path.join(out, `${name}.png`) });
    if (errors.length || overflow) throw new Error(JSON.stringify({ errors, overflow }));
    screens.push({ name, width, height, errors, overflow });
    await context.close();
  }
} finally { await browser.close(); }
console.log(JSON.stringify(screens));
