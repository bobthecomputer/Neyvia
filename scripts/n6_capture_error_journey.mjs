import { chromium } from 'playwright';
import { mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
const proof = resolve('C:/Users/user/Projects/plans/logs/n6/errors/proof');
const phase = process.argv[2] || 'inspect';
const origin = phase === 'before' ? 'http://127.0.0.1:48410' : 'http://127.0.0.1:48411';
mkdirSync(proof, { recursive: true });
const browser = await chromium.launch({ headless: true, executablePath: 'C:/Users/user/AppData/Local/ms-playwright/chromium-1248/chrome-win64/chrome.exe', args: ['--disable-gpu'] });
const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, reducedMotion: 'reduce' });
const page = await context.newPage();
const errors = [];
page.on('pageerror', error => errors.push(error.message));
try {
  try { await page.goto(origin + '/', { waitUntil: 'domcontentloaded', timeout: 120000 }); }
  catch (failure) { errors.push(failure.message); }
  await page.waitForTimeout(10000);
  await page.screenshot({ path: resolve(proof, `${phase}-opening.png`), fullPage: true });
  writeFileSync(resolve(proof, `${phase}-opening.json`), JSON.stringify({ url: page.url(), text: await page.locator('body').innerText(), errors }, null, 2));
  console.log((await page.locator('body').innerText()).slice(0, 6000));
} finally { await browser.close(); }
