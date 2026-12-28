// Real candidate boot gate, reused by Settings and the release worker.
import { chromium } from "playwright";
import { createHash } from "node:crypto";
import { readFile, writeFile, readdir } from "node:fs/promises";
import { existsSync } from "node:fs";
import path from "node:path";

const folder = path.resolve(process.argv[2]);
const origin = `http://127.0.0.1:${Number(process.argv[3])}`;
const manifest = JSON.parse(await readFile(path.join(folder, "release.json"), "utf8"));
const safeError = error => String(error?.message || error).replace(/((?:grand_agent_session=|neyviaSession=|Bearer\s+))[^\s;&"]+/gi, "$1[redacted]");
const result = { ok: false, stamp: manifest.stamp, checkedAt: new Date().toISOString(), errors: [], hashes: {} };
const installed = [chromium.executablePath(), "C:/Program Files/Google/Chrome/Application/chrome.exe", "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe",
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"].find(existsSync);
let browser;
let page;
try {
  browser = await chromium.launch({ headless: true, ...(installed ? { executablePath: installed } : {}) });
  const primer = await readFile(path.join(folder, "backend/docs/standard/1.1/primer.md"), "utf8");
  if (!primer.trim()) throw new Error("Candidate CL primer is empty");
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 }, serviceWorkers: "block" });
  const bootstrap = await context.request.post(`${origin}/api/auth/local-session`, { data: {}, headers: { Origin: origin } });
  if (!bootstrap.ok()) throw new Error(`Local candidate check could not authenticate: HTTP ${bootstrap.status()}`);
  const onboarding = await context.request.post(`${origin}/api/backend`, { data: { command: "onboarding_state_command", payload: {} } });
  const setup = (await onboarding.json()).data?.state;
  page = await context.newPage();
  page.on("pageerror", error => result.errors.push(safeError(error)));
  page.on("response", response => {
    if (response.url().includes(`/preview/${manifest.stamp}/`) && response.status() >= 400) result.errors.push(`${response.status()} ${response.url()}`);
  });
  await page.goto(`${origin}/api/neyvia-update/preview/${manifest.stamp}/control`, { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.waitForFunction(() => document.querySelector(".nx-root") && document.querySelector("#root")?.children.length > 0, null, { timeout: 60000 });
  if (setup?.firstRun && !setup.dismissed) { await page.locator(".nx-onb-scrim").waitFor({ timeout: 30000 }); await page.keyboard.press("Escape"); }
  const pwa = JSON.parse(await readFile(path.join(folder, "web-release/manifest.webmanifest"), "utf8"));
  for (const icon of pwa.icons) {
    await page.evaluate(async src => { const image = new Image(); image.src = src; await image.decode(); }, `${origin}/api/neyvia-update/preview/${manifest.stamp}${icon.src}`);
  }
  // Exercise the lazy Settings chunk too: a first-paint check alone misses hook/import failures.
  await page.getByRole("button", { name: "Settings", exact: true }).first().click();
  await page.getByRole("button", { name: "Updates and help", exact: true }).click();
  await page.locator("#nx-set-sec-updates").waitFor({ state: "visible", timeout: 30000 });
  await page.locator("#nx-set-sec-updates").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(folder, "preview-desktop.png"), fullPage: true });
  // Start as a phone, rather than shrinking a desktop split-pane session.
  // Device-mode state is established at boot; both journeys must be real.
  const phone = await browser.newContext({ viewport: { width: 390, height: 844 }, isMobile: true,
    serviceWorkers: "block", storageState: await context.storageState() });
  page = await phone.newPage();
  page.on("pageerror", error => result.errors.push(safeError(error)));
  await page.goto(`${origin}/api/neyvia-update/preview/${manifest.stamp}/control`, { waitUntil: "domcontentloaded", timeout: 60000 });
  await page.locator(".nx-root").waitFor({ timeout: 60000 });
  await page.getByRole("button", { name: "Settings", exact: true }).first().click();
  await page.getByRole("button", { name: "Updates and help", exact: true }).click();
  await page.locator("#nx-set-sec-updates").waitFor({ timeout: 30000 });
  await page.locator("#nx-set-sec-updates").scrollIntoViewIfNeeded();
  await page.screenshot({ path: path.join(folder, "preview-phone.png"), fullPage: true });
  result.overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
  if (result.overflow) result.errors.push("Candidate overflows the phone viewport");
  async function inventory(dir) {
    for (const entry of await readdir(dir, { withFileTypes: true })) {
      if (entry.name === "__pycache__" || entry.name.endsWith(".pyc")) continue;
      const file = path.join(dir, entry.name);
      if (entry.isDirectory()) await inventory(file);
      else result.hashes[path.relative(folder, file).replaceAll("\\", "/")] = createHash("sha256").update(await readFile(file)).digest("hex");
    }
  }
  await inventory(path.join(folder, "web-release"));
  await inventory(path.join(folder, "backend"));
  result.hashes["release.json"] = createHash("sha256").update(await readFile(path.join(folder, "release.json"))).digest("hex");
  result.ok = result.errors.length === 0;
} catch (error) {
  result.errors.push(safeError(error));
  if (page && !page.isClosed()) await page.screenshot({ path: path.join(folder, "preview-failed.png"), fullPage: true }).catch(() => {});
} finally {
  await browser?.close();
  await writeFile(path.join(folder, "preview-check.json"), JSON.stringify(result, null, 2));
}
console.log(JSON.stringify({ ...result, hashes: `${Object.keys(result.hashes).length} verified files` }, null, 2));
if (!result.ok) process.exitCode = 1;
