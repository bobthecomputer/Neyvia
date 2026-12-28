// Real shipped Hello module, real UI commands, and disposable code/state only.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { cp, mkdir, readFile, writeFile, readdir, rename } from "node:fs/promises";
import { resolve } from "node:path";
import { createServer } from "node:net";
import { chromium } from "playwright";

delete process.env.NEYVIA_UI_STATE_ROOT;
delete process.env.NEYVIA_UI_BACKEND_URL;
const repo = resolve(import.meta.dirname, "..");
const payload = resolve(repo, process.argv[2]);
const label = process.argv[3] || "installed";
const width = Number(process.argv[4] || 1440);
const port = Number(process.argv[5] || 47996);
const state = resolve(payload, `.agent_control/proofs/addon-${label}-${Date.now()}`);
const proof = resolve(repo, `.agent_control/proofs/addon-audit-${label}-${width}`);
await mkdir(state, { recursive: true });
await mkdir(proof, { recursive: true });
const ownerParent = resolve(payload, `apps/.addon-audit-${Date.now()}`);
const ownerSource = resolve(ownerParent, "hello-module");
await cp(resolve(payload, "apps/hello-module"), ownerSource, { recursive: true, filter: p => !p.includes("__pycache__") });
const listener = createServer();
await new Promise((yes, no) => { listener.once("error", no); listener.listen(port, "127.0.0.1", yes); });
await new Promise(yes => listener.close(yes));
const base = `http://127.0.0.1:${port}`;
const service = spawn(resolve(repo, ".venv/Scripts/python.exe"), ["scripts/marketplace_audit_service.py", "--payload", payload, "--state", state, "--port", String(port)], {
  cwd: repo, windowsHide: true, stdio: ["ignore", "pipe", "pipe"],
});
let logs = "", browser, page;
service.stdout.on("data", b => { logs += b; });
service.stderr.on("data", b => { logs += b; });
const sleep = ms => new Promise(yes => setTimeout(yes, ms));
const errors = [], commands = [], findings = [], effects = [];
const result = { label, width, height: width === 390 ? 844 : 900, base, payload, state,
  sourceCommit: execFileSync("git", ["rev-parse", "HEAD"], { cwd: repo, encoding: "utf8", windowsHide: true }).trim(),
  scope: "Real shipped Hello module copied into an owner source. Its greeting is edited locally before update; no mocked responses or synthetic listings.", errors, commands, findings, effects };
try {
  for (let i = 0; i < 90; i++) {
    if (service.exitCode !== null) throw new Error(`Service exited: ${logs.slice(-1500)}`);
    try { if ((await fetch(`${base}/api/auth/status`)).ok) break; } catch { /* startup */ }
    if (i === 89) throw new Error("Startup timed out");
    await sleep(500);
  }
  browser = await chromium.launch({ headless: true });
  const context = await browser.newContext({ viewport: { width, height: result.height } });
  assert.equal((await context.request.post(`${base}/api/auth/local-session`, { data: {} })).status(), 200);
  page = await context.newPage(); page.setDefaultTimeout(25000);
  page.on("pageerror", error => errors.push(error.message));
  page.on("response", async response => {
    if (!response.url().endsWith("/api/backend")) return;
    const data = response.request().postDataJSON();
    if (!data?.command?.startsWith("source_marketplace_")) return;
    const body = await response.json().catch(() => ({}));
    commands.push({ command: data.command, status: response.status(), ok: body.ok, error: body.error });
  });
  const store = () => page.locator('[data-tool-screen="marketplace"]');
  const detail = () => store().locator('[data-store-detail="hello-module"]');
  const toggle = () => detail().getByRole("switch", { name: "Hello module enabled", exact: true });
  const status = text => store().getByRole("status").filter({ hasText: text }).waitFor();
  // Rarer actions are in the "More for apps and mods" menu, which opens over the page, outside the store.
  const fromMenu = async name => {
    await store().getByRole("button", { name: "More for apps and mods", exact: true }).click();
    await page.getByRole("menuitem", { name, exact: true }).click();
  };
  // On a narrow screen the list and the open item take turns; this is the way back to the list.
  const toList = async () => {
    const back = store().getByRole("button", { name: "All apps and mods", exact: true });
    if (await back.isVisible()) await back.click();
  };
  const shot = async name => {
    await page.evaluate(() => document.fonts.ready);
    await page.waitForTimeout(300);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), `${name}: page overflow`);
    assert.equal(await store().getByRole("button").evaluateAll(bs => bs.filter(b => !(b.textContent.trim() || b.getAttribute("aria-label") || b.title)).length), 0);
    await page.screenshot({ path: resolve(proof, `${name}.png`), animations: "disabled" });
    console.log(`${label}/${width}: ${name}`);
  };
  const greet = async expected => {
    const response = await context.request.post(`${base}/api/ui/tools/call`, { data: { tool: "neyvia.mod.hello.greet", arguments: { name: "Sam" } } });
    const body = await response.json();
    const value = body.data?.result?.greeting;
    if (expected === null) {
      assert.equal(body.ok, false);
      assert.match(body.error, /disabled|switched off/i);
      effects.push({ refused: body.error });
      return;
    }
    assert.equal(value, expected, JSON.stringify(body));
    effects.push({ greeting: value, receiptId: body.data.receipt_id });
  };
  const catalog = async () => JSON.parse(await readFile(resolve(state, ".agent_control/source-marketplace/catalog.json"), "utf8"));
  await page.goto(`${base}/control`);
  await page.getByRole("button", { name: "Skip setup", exact: true }).click();
  await page.keyboard.press("Control+k");
  await page.getByRole("combobox", { name: "Search or type a command" }).fill("Apps and mods");
  await page.getByRole("option").filter({ hasText: "Apps and mods" }).first().click();
  await store().locator('[data-store-status="ready"]').waitFor();
  const expand = page.getByRole("button", { name: "Whole window", exact: true });
  if (await expand.last().isVisible().catch(() => false)) await expand.last().click();
  await shot("browse");
  await toList();
  await store().getByRole("searchbox", { name: "Search apps and mods" }).fill("Hello module");
  await toList();
  await store().locator('[data-store-item="hello-module"] .nx-page-row-main').click();
  await detail().getByText("Manual and saved versions", { exact: true }).click();
  await detail().locator("pre").filter({ hasText: "mod.hello.greet" }).waitFor();
  await shot("read");
  if (await toggle().isChecked()) { await toggle().click(); await status("Hello module is off."); }
  await toList();
  await store().getByRole("button", { name: "Add your own", exact: true }).click();
  const add = store().getByRole("form", { name: "Add your own", exact: true });
  await add.getByRole("textbox", { name: "App or mod source", exact: true }).fill(ownerSource);
  await add.getByRole("button", { name: "Install", exact: true }).click();
  await status("Hello module installed.");
  const first = (await catalog()).items["hello-module"].version;
  await toggle().click(); await status("Hello module is on.");
  await greet("Hello, Sam!"); await shot("installed");
  const greeting = resolve(ownerSource, "greeting.py");
  await writeFile(greeting, (await readFile(greeting, "utf8")).replace('"Hello, "', '"Welcome, "'));
  await fromMenu("Look again");
  await detail().getByRole("button", { name: "Review update", exact: true }).click();
  const apply = detail().getByRole("button", { name: "Apply update", exact: true });
  await apply.waitFor(); await greet("Hello, Sam!"); await shot("review-update");
  await apply.click(); await status("Hello module updated.");
  assert.notEqual((await catalog()).items["hello-module"].version, first);
  await greet("Welcome, Sam!"); await shot("updated");
  await fromMenu("Go back a version");
  await detail().getByRole("group", { name: "Go back to the previous version?", exact: true }).getByRole("button", { name: "Go back", exact: true }).click();
  await status("Hello module: previous version restored.");
  assert.equal((await catalog()).items["hello-module"].version, first);
  await greet("Hello, Sam!"); await shot("rolled-back");
  await toggle().click(); await status("Hello module is off.");
  await fromMenu("Remove Hello module");
  await detail().getByRole("group", { name: "Remove Hello module? Its files will be kept for recovery.", exact: true }).getByRole("button", { name: "Remove", exact: true }).click();
  await status("Hello module removed.");
  assert.equal((await catalog()).items["hello-module"], undefined);
  const removed = await readdir(resolve(state, ".agent_control/source-marketplace/removed"));
  result.removedSnapshots = removed;
  await toList();
  await store().locator('[data-store-item="hello-module"] .nx-page-row-main').click();
  assert.equal(await toggle().count(), 1);
  assert.equal(await toggle().isChecked(), false);
  await toggle().click(); await status("Hello module is on.");
  await greet("Hello, Sam!");
  await toggle().click(); await status("Hello module is off.");
  await shot("removed");
  result.rollbackAfterRemoveVisible = await detail().getByRole("button", { name: "Roll back", exact: true }).count() > 0;
  const restore = () => detail().getByRole("button", { name: "Restore removed copy", exact: true });
  result.restoreVisible = await restore().count() > 0;
  if (!result.restoreVisible) findings.push("Remove promises recovery and saves snapshots, but the UI offers no restore or rollback after removal.");
  if (result.restoreVisible) {
    const metadata = (await catalog()).removed["hello-module"];
    const savedGreeting = resolve(metadata.recoveryPath, "versions", metadata.version, "greeting.py");
    const original = await readFile(savedGreeting);
    await writeFile(savedGreeting, Buffer.concat([original, Buffer.from("\n# edited after removal\n")]));
    await restore().click();
    await store().getByRole("alert").filter({ hasText: "saved removed files changed" }).waitFor();
    assert.equal((await catalog()).items["hello-module"], undefined);
    await fromMenu("Look again");
    await detail().getByText("The saved source copy changed. Add it from source again.", { exact: true }).waitFor();
    assert.equal(await restore().count(), 0);
    assert.equal(await toggle().count(), 1);
    await toggle().click(); await status("Hello module is on.");
    await greet("Hello, Sam!");
    await toggle().click(); await status("Hello module is off.");
    await shot("restore-refused-tamper");
    await writeFile(savedGreeting, original);
    // Recovery remains available after an actual page reload.
    await page.reload();
    await page.getByRole("button", { name: "Skip setup", exact: true }).click();
    await page.keyboard.press("Control+k");
    await page.getByRole("combobox", { name: "Search or type a command" }).fill("Apps and mods");
    await page.getByRole("option").filter({ hasText: "Apps and mods" }).first().click();
    await store().locator('[data-store-status="ready"]').waitFor();
    await toList();
    await store().getByRole("searchbox", { name: "Search apps and mods" }).fill("Hello module");
    await toList();
    await store().locator('[data-store-item="hello-module"] .nx-page-row-main').click();
    await restore().click(); await status("Hello module restored. It is switched off.");
    assert.equal(await toggle().isChecked(), false);
    assert.equal((await catalog()).items["hello-module"].version, first);
    await greet(null);
    await shot("restored");
    await toggle().click(); await status("Hello module is on.");
    await greet("Hello, Sam!");
    await fromMenu("Go back a version");
    await detail().getByRole("group", { name: "Go back to the previous version?", exact: true }).getByRole("button", { name: "Go back", exact: true }).click();
    await status("Hello module: previous version restored.");
    await greet("Welcome, Sam!"); await shot("rollback-after-restore");
    result.recoveryPassed = true;
  }
  result.passedThroughRemove = true;
  assert.deepEqual(errors, []);
} catch (error) {
  result.failure = error.message;
  if (page) {
    await page.screenshot({ path: resolve(proof, "failure.png") }).catch(() => {});
    await writeFile(resolve(proof, "failure-text.txt"), await page.locator("body").innerText().catch(() => ""));
  }
  process.exitCode = 1;
} finally {
  await writeFile(resolve(proof, "checks.json"), JSON.stringify(result, null, 2));
  await browser?.close(); service.kill();
  await writeFile(resolve(proof, "service.log"), logs);
  await rename(ownerParent, resolve(state, "owner-source"));
}
