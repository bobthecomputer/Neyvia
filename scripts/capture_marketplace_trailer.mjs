// Continuous, real product captures. No mocked responses or injected product state.
import assert from "node:assert/strict";
import { spawn, execFileSync } from "node:child_process";
import { createHash } from "node:crypto";
import { createServer } from "node:net";
import { mkdir, readFile, writeFile, rename } from "node:fs/promises";
import { resolve } from "node:path";
import { chromium } from "playwright";

delete process.env.NEYVIA_UI_STATE_ROOT;
delete process.env.NEYVIA_UI_BACKEND_URL;

const repo = process.cwd();
const installDuringTake = process.argv.includes("--install-during-take");
const out = resolve(repo, installDuringTake ? "docs/proof/marketplace/trailer-install" : "docs/proof/marketplace/trailer");
const port = 47995, origin = `http://127.0.0.1:${port}`;
const hostCommit = execFileSync("git", ["rev-parse", "HEAD"], { encoding: "utf8" }).trim();
const entry = JSON.parse(await readFile("web/dist/desktop-entry.json", "utf8"));
const catalogBytes = await readFile("config/neyvia_marketplace_apps.json");
const app = JSON.parse(catalogBytes).apps.find(row => row.id === "scroll-study");
const manifestSha256 = createHash("sha256").update(await readFile("web/dist/.vite/manifest.json")).digest("hex");
const state = resolve(repo, process.argv.slice(2).find(arg => !arg.startsWith("--")) || `.agent_control/proofs/marketplace-trailer-capture-${Date.now()}`);
assert.ok(state.startsWith(resolve(repo, ".agent_control/proofs") + "\\"), "Capture state must stay in this worktree's proof folder");
await mkdir(state, { recursive: true });
if (installDuringTake) await mkdir(out); // A new take never overwrites an earlier capture.
await mkdir(resolve(out, "source"), { recursive: true });
const catalogPath = resolve(state, "catalog.json");
await writeFile(catalogPath, catalogBytes);
const probe = createServer();
await new Promise((ok, no) => { probe.once("error", no); probe.listen(port, "127.0.0.1", ok); });
await new Promise(ok => probe.close(ok));
const service = spawn(resolve(repo, ".venv/Scripts/python.exe"), ["scripts/marketplace_browser_service.py", "--port", String(port), "--state", state, "--catalog", catalogPath], { cwd: repo, windowsHide: true, stdio: ["ignore", "pipe", "pipe"] });
let logs = "", context, page, epoch, video;
service.stdout.on("data", chunk => { logs += chunk; });
service.stderr.on("data", chunk => { logs += chunk; });
const pause = ms => new Promise(ok => setTimeout(ok, ms));
const time = () => (performance.now() - epoch) / 1000;
const takes = [];
const pageErrors = [];
const front = () => page.waitForFunction(() => {
  const frame = document.querySelector("iframe.nx-store-app-frame");
  if (!frame) return false;
  const box = frame.getBoundingClientRect();
  return document.elementFromPoint(box.x + box.width / 2, box.y + box.height / 2) === frame;
});
const store = () => page.locator('[data-tool-screen="marketplace"]');
const detail = () => store().locator("[data-store-detail]");
const frame = () => page.frameLocator("iframe.nx-store-app-frame");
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
async function launch(name) {
  // Keyboard events inside an app's iframe do not reach Neyvia's launcher.
  // Return through Neyvia's visible navigation before using its command palette.
  const back = page.getByRole("button", { name: "Back to chat", exact: true });
  if (await back.isVisible()) await back.click();
  await page.keyboard.press("Control+k");
  await page.getByRole("combobox", { name: "Search or type a command" }).fill(name);
  await page.getByRole("option").filter({ hasText: name }).first().click();
}
async function whole() {
  const button = page.getByRole("button", { name: "Whole window", exact: true }).last();
  if (await button.isVisible()) await button.click();
}
async function idle() {
  await page.waitForFunction(() => !document.querySelector('[data-neyvia-panel="marketplace"] button[aria-busy="true"], [data-neyvia-panel="marketplace"] button .nx-spinner'));
  await pause(500);
}
async function setEnabled(enabled) {
  const control = detail().getByRole("switch", { name: "Scroll Study enabled" });
  if (await control.isChecked() !== enabled) await control.click();
  for (let i = 0; i < 200; i++) {
    if (await control.isChecked() === enabled && !(await control.isDisabled())) return;
    await pause(50);
  }
  throw new Error("The store did not finish changing the enabled state");
}
async function appReady() {
  await frame().getByRole("button", { name: "Scroll the feed", exact: false }).waitFor({ timeout: 60000 });
  await front();
}
async function stills(name) {
  for (const [label, width, height] of [["desktop", 1440, 900], ["phone", 390, 844]]) {
    await page.setViewportSize({ width, height });
    await pause(600);
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1), true);
    await page.screenshot({ path: resolve(out, `${name}-${label}.png`), animations: "disabled" });
  }
  await page.setViewportSize({ width: 1920, height: 1080 });
  await pause(600);
}
async function finishTake(take, minimum, maximum) {
  // Real-time holds only; no speeding up or removal of waiting inside a take.
  await pause(Math.max(2800, (take.start + minimum - time()) * 1000));
  take.end = time();
  take.duration = take.end - take.start;
  assert.ok(take.duration <= maximum, `${take.name} needs ${take.duration.toFixed(2)} s; requested maximum is ${maximum} s`);
  takes.push(take);
  console.log(`${take.name}: ${take.duration.toFixed(2)} seconds`);
}

try {
  for (let i = 0; i < 90; i++) {
    if (service.exitCode !== null) throw new Error("Source service exited: " + logs);
    try { if ((await fetch(origin + "/api/auth/status")).ok) break; } catch { /* starting */ }
    if (i === 89) throw new Error("Source service did not start");
    await pause(1000);
  }
  context = await chromium.launchPersistentContext(resolve(state, "browser-profile"), { headless: true, viewport: { width: 1920, height: 1080 }, recordVideo: { dir: resolve(state, "media"), size: { width: 1920, height: 1080 } } });
  assert.equal((await context.request.post(origin + "/api/auth/local-session", { data: {} })).status(), 200);
  page = context.pages()[0]; epoch = performance.now(); video = page.video();
  page.on("pageerror", error => pageErrors.push(error.message));
  await page.goto(origin + "/control");
  const skipSetup = page.getByRole("button", { name: "Skip setup", exact: true });
  await skipSetup.click();
  await skipSetup.waitFor({ state: "hidden" });
  await launch("Theme: Morning"); await launch("Apps and mods");
  if (installDuringTake) {
    await store().locator('[data-store-status="ready"]').waitFor(); await whole(); await idle();
    const index = resolve(state, ".agent_control/source-marketplace/catalog.json");
    let saved;
    try { saved = JSON.parse(await readFile(index, "utf8")).items["scroll-study"]; }
    catch (error) { if (error.code !== "ENOENT") throw error; }
    assert.equal(saved, undefined, "The take must begin with the app absent from disposable state");
    await page.mouse.move(1800, 1000);
    const first = { name: "take03-browse-install-open", start: time(), action: "Browse the real catalog, open Scroll Study details, install the reviewed pin, then open the installed app", initialState: "Not installed. Fresh disposable source service and browser. The source archive is downloaded during the take; no preinstalled files or download stand-in." };
    await pause(2500); first.firstAction = time();
    await toList();
    await store().locator('[data-store-item="scroll-study"] .nx-page-row-main').click();
    await pause(700);
    await detail().getByRole("button", { name: "Install", exact: true }).click();
    await detail().getByRole("button", { name: "Open app", exact: true }).waitFor({ timeout: 120000 });
    await idle();
    saved = JSON.parse(await readFile(index, "utf8")).items["scroll-study"];
    assert.equal(saved.pin.commit, app.sourceCommit);
    first.installed = time();
    await detail().getByRole("button", { name: "Open app", exact: true }).click();
    await appReady(); first.actionComplete = time();
    await finishTake(first, 18, 180); // Preserve an honest longer take if network/startup exceeds the trailer target.
    first.requestedDuration = "15–25 seconds";
    first.meetsRequestedDuration = first.duration <= 25;
    await stills(first.name);
  } else {
    console.log("Store ready; preparing the installed app through its controls");
    await store().locator('[data-store-status="ready"]').waitFor(); await whole();
    await toList();
    await store().getByRole("searchbox", { name: "Search apps and mods" }).fill("Scroll Study");
    await toList();
    await store().locator('[data-store-item="scroll-study"] .nx-page-row-main').click();
    const install = detail().getByRole("button", { name: "Install", exact: true });
    if (await install.count()) await install.click();
    await detail().getByRole("button", { name: "Open app", exact: true }).waitFor({ timeout: 120000 });
    await idle();
    await detail().getByRole("button", { name: "Open app", exact: true }).click();
    await appReady(); await pause(10000); // real first-run course import/notification finishes before filming
    await page.getByRole("button", { name: "Close Scroll Study", exact: true }).click();
    await launch("Apps and mods"); await whole();
    await toList();
    await store().locator('[data-store-item="scroll-study"] .nx-page-row-main').click();
    await setEnabled(false); await idle();
    const index = resolve(state, ".agent_control/source-marketplace/catalog.json");
    let saved = JSON.parse(await readFile(index, "utf8")).items["scroll-study"];
    assert.equal(saved.enabled, false); assert.equal(saved.pin.commit, app.sourceCommit);
    await toList();
    await store().getByRole("searchbox", { name: "Search apps and mods" }).fill("");
    await fromMenu("Look again"); await idle();
    await page.mouse.move(1800, 1000);

    const first = { name: "take01-browse-enable-open", start: time(), action: "Browse the real catalog, open Scroll Study details, enable the installed app, then open it", initialState: "Installed from the reviewed GitHub pin through the store UI before filming; switched off. Browser/course cache is warm." };
    await pause(2800); first.firstAction = time();
    await toList();
    await store().locator('[data-store-item="scroll-study"] .nx-page-row-main').click();
    await pause(900);
    await setEnabled(true); await idle();
    saved = JSON.parse(await readFile(index, "utf8")).items["scroll-study"]; assert.equal(saved.enabled, true);
    await detail().getByRole("button", { name: "Open app", exact: true }).click();
    await appReady(); first.actionComplete = time();
    await finishTake(first, 18, 25); await stills(first.name);
    // Prepare the real course feed through its own control, without grading an answer.
    await frame().getByRole("button", { name: "Scroll the feed", exact: false }).click();
    await frame().getByRole("button", { name: "Next card", exact: true }).waitFor();
    const currentCard = () => frame().locator('.ss-page[aria-hidden="false"]');
    const firstCardText = await currentCard().innerText();
    await pause(1000);
    console.log("Real course feed loaded; preparing warm navigation take");
    // Neyvia keeps running apps in its own app tabs beside the chat.
    const appWindow = page.locator('[data-window="app:scroll-study"]');
    await launch("Apps and mods");
    const appTab = page.getByRole("tab", { name: "Scroll Study", exact: true });
    await appTab.waitFor(); await pause(600); await page.mouse.move(1800, 1000);
    const second = { name: "take02-open-next-study-card", start: time(), action: "Open Scroll Study from Neyvia's own app tabs, expand it, then advance to the next real Linear Algebra study card", initialState: "Installed, enabled and running behind Neyvia's app tabs, with the real course feed loaded before filming. This is a warm navigation take, not a cold process or course launch. No answer is graded or marked as known." };
    await pause(2800); second.firstAction = time();
    await appTab.click();
    second.tabOpened = time();
    await appWindow.getByRole("button", { name: "Whole window", exact: true }).click();
    second.expanded = time();
    await frame().getByRole("button", { name: "Next card", exact: true }).waitFor(); await front();
    await frame().getByRole("button", { name: "Next card", exact: true }).click(); await pause(500);
    assert.notEqual(await currentCard().innerText(), firstCardText, "The real course card must advance");
    console.log("Short take action timings:", JSON.stringify({ fromStart: time() - second.start, tabOpened: second.tabOpened - second.start, expanded: second.expanded - second.start }));
    second.actionComplete = time(); await finishTake(second, 10.5, 12); await stills(second.name);
  }
  assert.deepEqual(pageErrors, []);
  await context.close(); context = null;
  const raw = resolve(out, "source/session.webm"); await rename(await video.path(), raw);
  for (const take of takes) {
    const path = resolve(out, take.name + ".mp4");
    execFileSync("ffmpeg", ["-hide_banner", "-loglevel", "error", "-i", raw, "-ss", take.start.toFixed(3), "-t", take.duration.toFixed(3), "-an", "-c:v", "libx264", "-crf", "18", "-preset", "fast", "-pix_fmt", "yuv420p", "-movflags", "+faststart", path]);
    const encoded = JSON.parse(execFileSync("ffprobe", ["-v", "error", "-show_streams", "-show_format", "-of", "json", path], { encoding: "utf8" }));
    const stream = encoded.streams.find(s => s.codec_type === "video");
    assert.equal(stream.width, 1920); assert.equal(stream.height, 1080); assert.equal(stream.codec_name, "h264");
    const sidecar = { ...take, item: { id: app.id, name: app.name, repository: app.sourceUrl, commit: app.sourceCommit, treeSha256: app.sourceSha256 }, localServiceOrigin: origin, workspace: repo, hostCommit, build: { entry, manifestSha256 }, theme: "Morning", category: "Product workflow; not gameplay or an asset preview", capture: { recorder: "Playwright Chromium, headless isolated browser", nativeFrameRate: stream.avg_frame_rate, requested60fps: "Unavailable with this recorder. No frame duplication or interpolation was used.", videoCodec: stream.codec_name, width: stream.width, height: stream.height, audio: "No audio captured by the browser recorder; no microphone/system recording, replacement audio or music was added.", continuousTake: true, speed: "Original real-time speed; only the start/end of the source session were trimmed", source: raw, file: path, wallClockFirstActionPaddingSeconds: take.firstAction - take.start, wallClockLastActionPaddingSeconds: take.end - take.actionComplete, paddingNeedsFrameReview: true, timingNote: "The encoded video may begin before the script epoch. Check recorded frames and adjust only the cut points before delivery." }, capturedAt: new Date().toISOString(), browserState: state };
    await writeFile(resolve(out, take.name + ".json"), JSON.stringify(sidecar, null, 2) + "\n");
  }
  await writeFile(resolve(state, "capture-result.json"), JSON.stringify({ out, hostCommit, origin, takes }, null, 2));
  console.log(JSON.stringify({ out, hostCommit, origin, takes }));
} catch (error) {
  if (page && !page.isClosed()) await page.screenshot({ path: resolve(state, "failure.png") }).catch(() => {});
  console.error("Capture state:", state); throw error;
} finally {
  await context?.close().catch(() => {}); service.kill(); await writeFile(resolve(state, "service.log"), logs);
}
