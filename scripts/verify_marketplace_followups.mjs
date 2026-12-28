// Reopen the real capture's install, then exercise a narrower host SDK in isolated state.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createServer } from "node:net";
import { readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";
import { chromium } from "playwright";

delete process.env.NEYVIA_UI_STATE_ROOT;
delete process.env.NEYVIA_UI_BACKEND_URL;
const repo = process.cwd();
const state = resolve(process.argv[2]);
assert.ok(state.startsWith(resolve(repo, ".agent_control/proofs") + "\\"));
const out = resolve(repo, "docs/proof/marketplace/followups");
const trailer = resolve(repo, "docs/proof/marketplace/trailer-install");
const pause = ms => new Promise(ok => setTimeout(ok, ms));
const checks = [];

for (const sdk of [1, 2]) {
  const port = 47994 + sdk, origin = `http://127.0.0.1:${port}`;
  const probe = createServer();
  await new Promise((ok, no) => { probe.once("error", no); probe.listen(port, "127.0.0.1", ok); });
  await new Promise(ok => probe.close(ok));
  const code = `import sys; sys.path[:0]=['src','scripts']; from grant_agent import compat; compat.SDK_ABI=${sdk}; import marketplace_browser_service; marketplace_browser_service.main()`;
  const service = spawn(resolve(repo, ".venv/Scripts/python.exe"), ["-c", code, "--port", String(port), "--state", state, "--catalog", resolve(state, "catalog.json")], { windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  let logs = "", context;
  service.stdout.on("data", c => { logs += c; }); service.stderr.on("data", c => { logs += c; });
  try {
    for (let i = 0; i < 90; i++) {
      assert.equal(service.exitCode, null, logs);
      try { if ((await fetch(origin + "/api/auth/status")).ok) break; } catch { /* starting */ }
      if (i === 89) throw new Error("Source service did not start");
      await pause(1000);
    }
    context = await chromium.launchPersistentContext(resolve(state, "browser-profile"), { headless: true, viewport: { width: 1440, height: 900 } });
    assert.equal((await context.request.post(origin + "/api/auth/local-session", { data: {} })).status(), 200);
    const page = context.pages()[0], errors = [];
    page.on("pageerror", e => errors.push(e.message));
    await page.goto(origin + "/control");
    const setup = page.getByRole("button", { name: "Skip setup", exact: true });
    await setup.click();
    await setup.waitFor({ state: "hidden" });
    await page.keyboard.press("Control+k");
    await page.getByRole("combobox", { name: "Search or type a command" }).fill("Apps and mods");
    await page.getByRole("option").filter({ hasText: "Apps and mods" }).first().click();
    const store = page.locator('[data-tool-screen="marketplace"]');
    await store.locator('[data-store-status="ready"]').waitFor();
    const whole = page.getByRole("button", { name: "Whole window", exact: true }).last();
    if (await whole.isVisible()) await whole.click();
    await store.getByRole("searchbox", { name: "Search apps and mods" }).fill("Scroll Study");
    const card = store.locator('[data-store-item="scroll-study"]');
    if (sdk === 2) await store.getByRole("region", { name: "Can't run here", exact: true }).locator('[data-store-item="scroll-study"]').waitFor();
    await card.locator(".nx-page-row-main").click();
    const detail = store.locator("[data-store-detail]");
    if (sdk === 1) {
      await detail.getByRole("button", { name: "Open app", exact: true }).click();
      await page.frameLocator("iframe.nx-store-app-frame").getByRole("button", { name: "Scroll the feed", exact: false }).waitFor({ timeout: 60000 });
      await pause(15000); // Allow the actual first-import toast to expire before the after-action stills.
    } else {
      await detail.getByRole("button", { name: "Turn off", exact: true }).waitFor();
      assert.equal(await detail.getByRole("button", { name: "Open app", exact: true }).count(), 0);
    }
    for (const [label, width, height] of [["desktop", 1440, 900], ["phone", 390, 844]]) {
      await page.setViewportSize({ width, height }); await pause(600);
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
      await page.screenshot({ path: resolve(sdk === 1 ? trailer : out, sdk === 1 ? `take03-browse-install-open-${label}.png` : `${label}-incompatible.png`) });
    }
    if (sdk === 2) {
      await detail.getByRole("button", { name: "Turn off", exact: true }).click();
      await pause(500);
      const response = await context.request.post(origin + "/api/backend", { data: { command: "source_marketplace_get_command", payload: { id: "scroll-study" } } });
      const result = await response.json();
      assert.equal(result.ok, true, JSON.stringify(result));
      assert.equal(result.data.item.enabled, false);
      assert.equal(result.data.item.state, "incompatible");
    }
    assert.deepEqual(errors, []);
    checks.push({ sdkAbi: sdk, origin, errors, observed: sdk === 1 ? "Opened the actual installed app again and captured after its import toast expired" : "Actual compatibility check against SDK ABI 2: card says Can't run here, Open absent, Turn off works" });
  } finally {
    await context?.close();
    const stopped = new Promise(ok => service.once("exit", ok));
    service.kill(); await stopped;
    await writeFile(resolve(state, `followups-sdk-${sdk}.log`), logs);
  }
}
const sidecar = { sourceCommit: execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim(), state, checks,
  compatibilityScenario: "Only this disposable service process changes compat.SDK_ABI to 2. The installed files and descriptor are unchanged, and production compat.check evaluates them. No responses are mocked. This models a host SDK change, not a shipped SDK 2 build.",
  trailerStills: "The take's real install was reopened through Neyvia after recording; stills wait for its import toast to expire.", build: JSON.parse(await readFile("web/dist/desktop-entry.json", "utf8")) };
await writeFile(resolve(out, "followup-checks.json"), JSON.stringify(sidecar, null, 2) + "\n");
console.log(JSON.stringify(sidecar));
