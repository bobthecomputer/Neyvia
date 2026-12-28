// Real GitHub packages, source PC service, normal navigation and Playwright.
// Each run owns fresh state and its service child. Never uses the installed service.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createServer } from "node:net";
import { mkdir, readFile, writeFile, rename, readdir, cp } from "node:fs/promises";
import { resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";

delete process.env.NEYVIA_UI_STATE_ROOT;
delete process.env.NEYVIA_UI_BACKEND_URL;

const repo = resolve(fileURLToPath(new URL("..", import.meta.url)));
const proof = resolve(repo, process.argv[2] || "docs/proof/marketplace/ready");
const baseCatalog = JSON.parse(await readFile(resolve(repo, "config/neyvia_marketplace_apps.json"), "utf8"));
const previous = { commit: "86eca9a6eb4b366840114d95a03c3ce36ca45cdb", hash: "b41cc77bd5d13b10f3b33dab5886d09ab09fe3e0154f96b93a10dc471d689a9a" };
await mkdir(proof, { recursive: true });
const sleep = ms => new Promise(resolve => setTimeout(resolve, ms));

async function freePort(port) {
  const server = createServer();
  await new Promise((resolve, reject) => { server.once("error", reject); server.listen(port, "127.0.0.1", resolve); });
  await new Promise(resolve => server.close(resolve));
}

async function journey(width, height, port, anonymous = false) {
  await freePort(port);
  const label = (anonymous ? "anonymous-" : "") + (width === 390 ? "phone" : "desktop");
  const sourceCommit = execFileSync("git", ["rev-parse", "HEAD"], { cwd: repo, encoding: "utf8", windowsHide: true }).trim();
  const state = resolve(repo, `.agent_control/proofs/marketplace-${label}-${Date.now()}`);
  await mkdir(state, { recursive: true });
  // A real owner-source mod workflow: copy the shipped Hello module, customize
  // its greeting in this disposable source, then apply/roll back through the UI.
  // apps/ is an existing allowed local-source boundary, not a proof-only bypass.
  const modParent = resolve(repo, `apps/.marketplace-proof-${label}-${Date.now()}`);
  const modSource = resolve(modParent, "hello-module");
  await cp(resolve(repo, "apps/hello-module"), modSource, { recursive: true, filter: path => !path.includes("__pycache__") });
  const python = resolve(repo, ".venv/Scripts/python.exe");
  const runPython = (code, ...args) => JSON.parse(execFileSync(python, ["-c", code, ...args], { cwd: repo, encoding: "utf8", windowsHide: true }));
  const modHash = () => runPython('import sys,json,hashlib; from pathlib import Path; from grant_agent.source_marketplace import _tree; print(json.dumps(hashlib.sha256(json.dumps(_tree(Path(sys.argv[1]))).encode()).hexdigest()))', modSource);
  const greet = async () => {
    const response = await context.request.post(`${base}/api/ui/tools/call`, { data: { tool: "neyvia.mod.hello.greet", arguments: { name: "Sam" } } });
    const result = await response.json();
    return result.ok ? { ...result.data.result, receiptId: result.data.receipt_id } : { refused: result.error, receiptId: result.data?.receipt_id };
  };
  const modChecks = [];
  const integrityChecks = [];
  const catalogPath = resolve(state, "catalog.json");
  const older = structuredClone(baseCatalog);
  Object.assign(older.apps.find(app => app.id === "scroll-study"), { sourceCommit: previous.commit, sourceSha256: previous.hash, version: "2026.10.27" });
  await writeFile(catalogPath, JSON.stringify(older));
  const service = spawn(resolve(repo, ".venv/Scripts/python.exe"), ["scripts/marketplace_browser_service.py", "--state", state, "--catalog", catalogPath, "--port", String(port), ...(anonymous ? ["--anonymous-github"] : [])], { cwd: repo, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
  let logs = "";
  service.stdout.on("data", chunk => { logs += chunk; });
  service.stderr.on("data", chunk => { logs += chunk; });
  const base = `http://127.0.0.1:${port}`;
  let browser;
  let context;
  let page;
  const errors = [];
  const consoleErrors = [];
  const allowedNetworkFailures = [];
  const guardedBackground = new Map();
  const expectedRefusals = [];
  const responses = [];
  const commandRequests = [];
  try {
    for (let i = 0; i < 90; i++) {
      if (service.exitCode !== null) throw new Error(`Service exited ${service.exitCode}: ${logs}`);
      try { if ((await fetch(`${base}/api/auth/status`)).ok) break; } catch { /* starting */ }
      if (i === 89) throw new Error("Source service did not start: " + logs);
      await sleep(1000);
    }
    browser = await chromium.launch({ headless: true });
    context = await browser.newContext({ viewport: { width, height }, ...(label === "desktop" ? { recordVideo: { dir: resolve(state, "video"), size: { width, height } } } : {}) });
    assert.equal((await context.request.post(`${base}/api/auth/local-session`, { data: {} })).status(), 200);
    page = await context.newPage();
    page.on("request", request => {
      if (request.url().endsWith("/api/backend")) {
        const command = request.postDataJSON()?.command;
        if (command?.startsWith("source_marketplace_")) commandRequests.push({ command, start: Date.now(), request });
      }
    });
    page.on("requestfinished", request => {
      const entry = commandRequests.find(row => row.request === request);
      if (entry) entry.finished = Date.now();
    });
    page.on("pageerror", error => errors.push(error.message));
    page.on("console", message => { if (message.type() === "error") consoleErrors.push({ text: message.text(), url: message.location().url }); });
    page.on("response", response => {
      if (response.ok()) return;
      responses.push((async () => {
        const url = response.url();
        const data = await response.json().catch(() => ({}));
        const request = response.request().postDataJSON();
        const command = request?.command;
        // Starting speech/provider processes would escape the disposable service.
        // Keep these explicit isolation refusals separate; never forgive a store/app failure.
        if ((url.endsWith("/api/ui/dictation/status?start=1") && data.error === "Isolated proof refuses a speech engine outside its explicit ports") ||
            (command === "connected_provider_options_command" && data.code === "proof_scope_refused")) {
          guardedBackground.set(url, data.error);
          allowedNetworkFailures.push({ url, status: response.status() });
        } else if (command === "source_marketplace_install_command" && request.payload?.sha256 === "0".repeat(64) && /expected sha256/.test(data.error || "")) {
          expectedRefusals.push({ command, error: data.error });
          allowedNetworkFailures.push({ url, status: response.status() });
        } else errors.push(`HTTP ${response.status()} ${url}`);
      })());
    });
    page.setDefaultTimeout(30000);
    const shot = async name => {
      await page.evaluate(() => document.fonts.ready);
      await page.waitForTimeout(350); // let placement/filter layout settle before the trailer frame
      await page.screenshot({ path: resolve(proof, `${label}-${name}.png`), animations: "disabled" });
      assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true, `${name}: horizontal page overflow`);
      const unnamed = await page.locator('[data-neyvia-panel="marketplace"] button').evaluateAll(buttons => buttons.filter(button => !(button.textContent.trim() || button.getAttribute("aria-label") || button.title)).length);
      assert.equal(unnamed, 0, `${name}: unnamed store control`);
      console.log(`${label}: ${name}`);
    };
    const launch = async text => {
      const back = page.getByRole("button", { name: "Back to chat", exact: true });
      if (await back.isVisible()) await back.click();
      await page.keyboard.press("Control+k");
      await page.getByRole("combobox", { name: "Search or type a command" }).fill(text);
      await page.getByRole("option").filter({ hasText: text }).first().click();
    };
    const store = () => page.locator('[data-tool-screen="marketplace"]');
    const detail = () => store().locator("[data-store-detail]");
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
    const appInFront = () => page.waitForFunction(() => {
      const frame = document.querySelector("iframe.nx-store-app-frame");
      if (!frame) return false;
      const box = frame.getBoundingClientRect();
      return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === frame;
    });
    const whole = async () => {
      const expand = page.getByRole("button", { name: "Whole window", exact: true });
      if (await expand.count() && await expand.last().isVisible()) await expand.last().click();
    };
    const finish = async () => {
    await Promise.all(responses);
    // Chromium also reports HTTP failures through the console. Match only the
    // exact status/URL and count of responses already classified above; never
    // ignore all errors from /api/backend just because a refusal used it too.
    const remaining = [...allowedNetworkFailures];
    const unexpectedConsole = consoleErrors.filter(message => {
      const status = message.text.match(/^Failed to load resource: the server responded with a status of (\d+)\b/);
      const match = status ? remaining.findIndex(failure => failure.url === message.url && failure.status === Number(status[1])) : -1;
      if (match < 0) return true;
      remaining.splice(match, 1); return false;
    });
    const unexpected = [...errors, ...unexpectedConsole.map(message => `${message.text} ${message.url}`)];
    assert.equal(expectedRefusals.length, anonymous ? 0 : 1, "The wrong-hash install must be refused once");
    await writeFile(resolve(state, "browser-checks.json"), JSON.stringify({ errors: unexpected, guardedBackground: Object.fromEntries(guardedBackground) }, null, 2));
    assert.deepEqual(unexpected, [], "Browser errors during the real store and app journey");
    await writeFile(resolve(proof, `${label}-checks.json`), JSON.stringify({ viewport: { width, height }, sourceCommit, anonymousGitHub: anonymous, base, errors: unexpected, expectedRefusals, guardedBackground: Object.fromEntries(guardedBackground), modChecks, integrityChecks, modSourceWorkflow: anonymous ? "Catalog observed with GitHub access disabled; no package install or mod action attempted." : "Real Hello module copied into disposable owner source; greeting edited to Welcome before reviewed update. Actions called through the running service's tools API. No network or product responses mocked.", build: JSON.parse(await readFile(resolve(repo, "web/dist/desktop-entry.json"), "utf8")) }, null, 2));
    const video = page.video();
    await context.close(); context = null;
    if (video) await rename(await video.path(), resolve(proof, "marketplace-journey.webm"));
    console.log(`${label}: ${anonymous ? "private source card and detail refuse install without access" : "app and mod install, use, reviewed update, rollback, bad hash refusal, recoverable remove and reload passed"}`);
    };
    await page.goto(`${base}/control`);
    await page.getByRole("button", { name: "Skip setup", exact: true }).click();
    await launch("Theme: Morning");
    await launch("Apps and mods");
    await store().locator('[data-store-status="ready"]').waitFor();
    await whole();
    await shot("catalog");
    if (anonymous) {
      const card = store().locator('[data-store-item="scroll-study"]');
      await card.getByText("This app's source is private or gone.", { exact: false }).waitFor();
      assert.equal(await card.getByRole("button", { name: "Install", exact: true }).count(), 0);
      await card.locator(".nx-page-row-main").click();
      await detail().locator("[data-store-unavailable]").waitFor();
      assert.equal(await detail().getByRole("button", { name: /^(Install|Open app)$/ }).count(), 0);
      await shot("private-source");
      await finish(); return;
    }
    // Arrow keys walk the list, from the search box down.
    await toList();
    await store().getByRole("searchbox", { name: "Search apps and mods" }).focus();
    await page.keyboard.press("ArrowDown");
    assert.equal(await page.evaluate(() => Boolean(document.activeElement?.closest("[data-store-item]"))), true);

    for (const id of ["pdf-studio", "signal-briefs", "solentir"]) {
      await store().locator(`[data-store-item="${id}"] .nx-page-row-main`).click();
      await detail().locator("[data-store-unavailable]").waitFor();
      assert.equal(await detail().getByRole("button", { name: /^(Install|Open app)$/ }).count(), 0);
      await shot(id);
      await toList();
    }
    await toList();
    await store().getByRole("button", { name: "Add your own", exact: true }).click();
    await shot("add-source");
    await toList();
    await store().getByRole("searchbox", { name: "Search apps and mods" }).fill("Scroll Study");
    await toList();
    await store().locator('[data-store-item="scroll-study"] .nx-page-row-main').click();
    await detail().getByRole("button", { name: "Install", exact: true }).click();
    await detail().getByRole("button", { name: "Open app", exact: true }).waitFor({ timeout: 120000 });
    const index = resolve(state, ".agent_control/source-marketplace/catalog.json");
    let saved = JSON.parse(await readFile(index, "utf8")).items["scroll-study"];
    assert.equal(saved.pin.commit, previous.commit);
    await shot("installed");
    await detail().getByRole("switch", { name: "Scroll Study enabled", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "Scroll Study is on." }).waitFor();
    // Alter the installed bytes, then recover only through the visible UI.
    const installedPage = resolve(saved.targetPath, "www/index.html");
    const originalInstalledPage = await readFile(installedPage);
    const tamper = runPython('import sys,json,os; from pathlib import Path; p=Path(sys.argv[1]); before=p.stat(); data=bytearray(p.read_bytes()); data[0]^=1; p.write_bytes(data); os.utime(p, ns=(before.st_atime_ns,before.st_mtime_ns)); after=p.stat(); print(json.dumps({"sameSize":before.st_size==after.st_size,"sameMtime":before.st_mtime_ns==after.st_mtime_ns}))', installedPage);
    assert.deepEqual(tamper, { sameSize: true, sameMtime: true });
    const beforeRefresh = commandRequests.length;
    await fromMenu("Look again");
    await detail().getByText("Files changed, reinstall", { exact: false }).waitFor();
    assert.equal(await detail().getByRole("button", { name: "Open app", exact: true }).count(), 0);
    await detail().getByRole("button", { name: "Turn off", exact: true }).waitFor();
    assert.equal(commandRequests.slice(beforeRefresh).some(row => row.command === "source_marketplace_get_command"), false);
    integrityChecks.push({ scenario: "Active app, edited bytes with original size and mtime", ...tamper, observed: "Refresh/list alone detects changed files; Open absent, Turn off and reinstall present; no get/launch read intervenes" });
    await shot("files-changed");
    await detail().getByRole("button", { name: "Turn off", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "Scroll Study is off." }).waitFor();
    await detail().getByRole("button", { name: "Reinstall from the pinned source", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "restored from its checked source" }).waitFor({ timeout: 120000 });
    saved = JSON.parse(await readFile(index, "utf8")).items["scroll-study"];
    assert.equal(saved.pin.commit, previous.commit);
    assert.deepEqual(await readFile(installedPage), originalInstalledPage);
    await shot("repaired");
    // Fault-inject only the disposable installed catalog's entrypoint. The real
    // installed files and hashes stay intact, exercising a separate unavailable reason.
    const missingScreen = runPython('import sys,json; from pathlib import Path; from grant_agent.durability import atomic_write_json; p=Path(sys.argv[1]); d=json.loads(p.read_text(encoding="utf-8")); previous=d["items"]["scroll-study"]["entrypoint"]; d["items"]["scroll-study"]["entrypoint"]="www/not-present.html"; atomic_write_json(p,d); print(json.dumps(previous))', index);
    await fromMenu("Look again");
    await detail().getByText("Can't run here", { exact: false }).waitFor();
    await detail().getByText("Its screen is missing. Remove it, then install it again.", { exact: true }).waitFor();
    await store().getByRole("button", { name: "More for apps and mods", exact: true }).click(); await page.getByRole("menuitem", { name: "Remove Scroll Study", exact: true }).waitFor(); await page.keyboard.press("Escape");
    assert.equal(await detail().getByText("Switched off. Opening it will switch it on.", { exact: true }).count(), 0);
    assert.equal(await detail().getByRole("button", { name: "Open app", exact: true }).count(), 0);
    await shot("screen-missing");
    runPython('import sys,json; from pathlib import Path; from grant_agent.durability import atomic_write_json; p=Path(sys.argv[1]); d=json.loads(p.read_text(encoding="utf-8")); d["items"]["scroll-study"]["entrypoint"]=sys.argv[2]; atomic_write_json(p,d); print(json.dumps(True))', index, missingScreen);
    await fromMenu("Look again");
    integrityChecks.push({ scenario: "Missing screen", injection: "Only the disposable installed catalog entrypoint changes; actual source files/hashes are unchanged. The original entrypoint is restored afterwards.", observed: "Can't run here plus Its screen is missing; Open absent" });

    await detail().getByRole("button", { name: "Open app", exact: true }).click();
    const frame = page.frameLocator("iframe.nx-store-app-frame");
    await frame.locator(".ss-neyvia-device").waitFor({ timeout: 60000 });
    await frame.getByRole("button", { name: "Scroll the feed", exact: false }).waitFor({ timeout: 60000 });
    await appInFront();
    await shot("app");
    await frame.getByRole("button", { name: "My library", exact: true }).click();
    await frame.getByText("Saved on this phone:", { exact: false }).waitFor();
    await shot("app-library");
    await page.getByRole("button", { name: "Close Scroll Study", exact: true }).click();
    // The review file advances between two actual upstream versions. No stand-in package or fake update.
    await writeFile(catalogPath, JSON.stringify(baseCatalog));
    await launch("Apps and mods");
    await store().locator('[data-store-status="ready"]').waitFor();
    await whole();
    await toList();
    await store().locator('[data-store-item="scroll-study"] .nx-page-row-main').click();
    await fromMenu("Look again");
    await detail().getByRole("button", { name: "Review update", exact: true }).waitFor();
    await detail().getByRole("button", { name: "Review update", exact: true }).click();
    await detail().getByRole("button", { name: "Apply update", exact: true }).waitFor({ timeout: 120000 });
    while (!(await detail().getByRole("button", { name: "Apply update", exact: true }).isEnabled())) await sleep(50);
    await shot("update-review");
    await detail().getByRole("button", { name: "Apply update", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "updated. Your previous version is saved." }).waitFor({ timeout: 120000 });
    saved = JSON.parse(await readFile(index, "utf8")).items["scroll-study"];
    assert.equal(saved.pin.commit, baseCatalog.apps.find(app => app.id === "scroll-study").sourceCommit);
    await shot("updated");
    await detail().getByRole("button", { name: "Open app", exact: true }).click();
    await page.frameLocator("iframe.nx-store-app-frame").locator(".ss-neyvia-device").waitFor();
    await page.frameLocator("iframe.nx-store-app-frame").getByRole("button", { name: "Scroll the feed", exact: false }).waitFor();
    await appInFront();
    const served = await context.request.get(`${base}/api/application/scroll-study/app.js`);
    assert.equal(served.headers()["x-neyvia-application-version"], saved.version);
    assert.equal(served.headers()["cache-control"], "private, no-store");
    assert.ok((await served.text()).includes("if (false &&")); // host owns updates, never a stale PWA cache
    await shot("app-updated");
    await page.getByRole("button", { name: "Close Scroll Study", exact: true }).click();
    await launch("Apps and mods");
    await store().locator('[data-store-status="ready"]').waitFor();
    await whole();
    await toList();
    await store().locator('[data-store-item="scroll-study"] .nx-page-row-main').click();
    await fromMenu("Go back a version");
    await shot("rollback-confirm");
    await detail().getByRole("group", { name: "Go back to the previous version?", exact: true }).getByRole("button", { name: "Go back", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "previous version restored." }).waitFor();
    saved = JSON.parse(await readFile(index, "utf8")).items["scroll-study"];
    assert.equal(saved.pin.commit, previous.commit);
    await shot("rollback");
    await fromMenu("Remove Scroll Study");
    await shot("remove-confirm");
    await detail().getByRole("group", { name: "Remove Scroll Study? Its files will be kept for recovery.", exact: true }).getByRole("button", { name: "Remove", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "removed. Its files are kept" }).waitFor();
    assert.equal(JSON.parse(await readFile(index, "utf8")).items["scroll-study"], undefined);
    const removed = resolve(state, ".agent_control/source-marketplace/removed");
    assert.ok((await readdir(removed)).some(name => name.startsWith("scroll-study-")));
    await toList();
    await store().locator('[data-store-item="scroll-study"] .nx-page-row-main').click();
    await detail().getByRole("button", { name: "Install", exact: true }).waitFor();
    await detail().getByRole("button", { name: "Restore removed copy", exact: true }).waitFor();
    await shot("removed");
    const removedApp = JSON.parse(await readFile(index, "utf8")).removed["scroll-study"];
    const savedDescriptor = resolve(removedApp.recoveryPath, "versions", removedApp.version, "neyvia.app.json");
    await writeFile(savedDescriptor, (await readFile(savedDescriptor, "utf8")) + "\n");
    await fromMenu("Look again");
    await detail().getByText("The saved source copy changed. Add it from source again.", { exact: true }).waitFor();
    assert.equal(await detail().getByRole("button", { name: "Restore removed copy", exact: true }).count(), 0);
    await detail().getByRole("button", { name: "Install", exact: true }).waitFor();
    await shot("removed-copy-changed");
    await detail().getByRole("button", { name: "Install", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "installed. Its files were checked." }).waitFor({ timeout: 120000 });
    const reinstalledApp = JSON.parse(await readFile(index, "utf8")).items["scroll-study"];
    assert.equal(reinstalledApp.pin.commit, baseCatalog.apps.find(app => app.id === "scroll-study").sourceCommit);
    assert.equal(reinstalledApp.enabled, false);
    await shot("fresh-install-after-invalid-restore");
    await fromMenu("Remove Scroll Study");
    await detail().getByRole("group", { name: "Remove Scroll Study? Its files will be kept for recovery.", exact: true }).getByRole("button", { name: "Remove", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "removed. Its files are kept" }).waitFor();

    // Mods expose agent actions, not app windows. Prove the real dispatcher
    // loads the installed bytes and refuses the disabled/removed source.
    await toList();
    await store().getByRole("searchbox", { name: "Search apps and mods" }).fill("Hello module");
    await toList();
    await store().locator('[data-store-item="hello-module"] .nx-page-row-main').click();
    assert.equal(await detail().getByRole("button", { name: /^(Open app|Remove|Check for update|Roll back)$/ }).count(), 0);
    await shot("mod-included");
    await toList();
    await store().getByRole("button", { name: "Add your own", exact: true }).click();
    const add = store().getByRole("form", { name: "Add your own", exact: true });
    await add.getByRole("textbox", { name: "App or mod source", exact: true }).fill(modSource);
    await add.getByText("A certain version, or a hash to check", { exact: true }).click();
    await add.getByRole("textbox", { name: "Expected SHA-256", exact: true }).fill("0".repeat(64));
    await add.getByRole("button", { name: "Install", exact: true }).click();
    await store().getByRole("alert").waitFor();
    assert.equal(JSON.parse(await readFile(index, "utf8")).items["hello-module"], undefined);
    await shot("mod-bad-hash");
    await add.getByRole("textbox", { name: "Expected SHA-256", exact: true }).fill(modHash());
    await add.getByRole("button", { name: "Install", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "Hello module installed." }).waitFor();
    const enabled = () => detail().getByRole("switch", { name: "Hello module enabled", exact: true });
    assert.equal(await enabled().isChecked(), false);
    assert.match((await greet()).refused, /disabled/);
    let mod = JSON.parse(await readFile(index, "utf8")).items["hello-module"];
    const modFirst = mod.version;
    await enabled().click();
    await store().getByRole("status").filter({ hasText: "Hello module is on." }).waitFor();
    modChecks.push(await greet()); assert.equal(modChecks.at(-1).greeting, "Hello, Sam!");
    await shot("mod-installed");
    await detail().getByText("Manual and saved versions", { exact: true }).click();
    await detail().locator("pre").filter({ hasText: "mod.hello.greet" }).waitFor();
    await shot("mod-manual");
    const greeting = resolve(modSource, "greeting.py");
    await writeFile(greeting, (await readFile(greeting, "utf8")).replace('"Hello, "', '"Welcome, "'));
    await fromMenu("Look again");
    await detail().getByRole("button", { name: "Review update", exact: true }).waitFor();
    await detail().getByRole("button", { name: "Review update", exact: true }).click();
    const apply = () => detail().getByRole("button", { name: "Apply update", exact: true });
    await apply().waitFor();
    while (!(await apply().isEnabled())) await sleep(50);
    assert.equal((await greet()).greeting, "Hello, Sam!");
    await shot("mod-update-review");
    await apply().click();
    await store().getByRole("status").filter({ hasText: "Hello module updated." }).waitFor();
    modChecks.push(await greet()); assert.equal(modChecks.at(-1).greeting, "Welcome, Paul!");
    await shot("mod-updated");
    await fromMenu("Go back a version");
    await detail().getByRole("group", { name: "Go back to the previous version?", exact: true }).getByRole("button", { name: "Go back", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "Hello module: previous version restored." }).waitFor();
    assert.equal(JSON.parse(await readFile(index, "utf8")).items["hello-module"].version, modFirst);
    modChecks.push(await greet()); assert.equal(modChecks.at(-1).greeting, "Hello, Sam!");
    await shot("mod-rollback");
    await fromMenu("Remove Hello module");
    await detail().getByRole("group", { name: "Remove Hello module? Its files will be kept for recovery.", exact: true }).getByRole("button", { name: "Remove", exact: true }).click();
    await store().getByRole("status").filter({ hasText: "Hello module removed." }).waitFor();
    assert.equal(JSON.parse(await readFile(index, "utf8")).items["hello-module"], undefined);
    assert.ok((await readdir(removed)).some(name => name.startsWith("hello-module-")));
    modChecks.push(await greet()); assert.match(modChecks.at(-1).refused, /switched off/);
    await toList();
    await store().locator('[data-store-item="hello-module"] .nx-page-row-main').click();
    assert.equal(await enabled().count(), 1);
    await detail().getByRole("button", { name: "Restore removed copy", exact: true }).waitFor();
    assert.equal(await detail().getByRole("button", { name: "Remove", exact: true }).count(), 0);
    await shot("mod-removed");

    await page.reload();
    const skip = page.getByRole("button", { name: "Skip setup", exact: true });
    await skip.click();
    await skip.waitFor({ state: "hidden" });
    await launch("Apps and mods");
    await store().locator('[data-store-item="scroll-study"]').waitFor();
    await whole();
    await shot("reloaded");
    await toList();
    await store().getByRole("searchbox", { name: "Search apps and mods" }).fill("Hello module");
    await toList();
    await store().locator('[data-store-item="hello-module"] .nx-page-row-main').click();
    assert.equal(await enabled().count(), 1);
    await detail().getByRole("button", { name: "Restore removed copy", exact: true }).waitFor();
    assert.match((await greet()).refused, /switched off/);
    await shot("mod-reloaded");
    await toList();
    await store().getByRole("searchbox", { name: "Search apps and mods" }).fill("");
    // The same catalog on the cool Forest background as well as Morning paper.
    await launch("Theme: Forest");
    await shot("forest");
    await finish();
  } catch (error) {
    if (page && !page.isClosed()) await page.screenshot({ path: resolve(state, "failure.png") }).catch(() => {});
    await writeFile(resolve(state, "browser-errors.json"), JSON.stringify(errors, null, 2));
    console.error(`Failure state: ${state}`);
    throw error;
  } finally {
    await context?.close().catch(() => {});
    await browser?.close().catch(() => {});
    service.kill();
    await writeFile(resolve(state, "service.log"), logs);
    await writeFile(resolve(state, "command-timings.json"), JSON.stringify(commandRequests.map(({ request, ...entry }) => entry), null, 2));
    // Preserve the exact customized source for inspection, outside live discovery.
    await rename(modParent, resolve(state, "owner-mod-source"));
  }
}

await journey(1440, 900, 47994, true);
await journey(390, 844, 47995, true);
await journey(1440, 900, 47992);
await journey(390, 844, 47993);
