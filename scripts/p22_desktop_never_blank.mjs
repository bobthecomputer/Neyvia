// The desktop window is never blank (contract control.desktop-never-blank). The real startup page (web/index.html,
// its splash) and the real NeyviaApp, NeyviaRootBoundary and neyviaReconnect run in headless Chromium as the desktop
// app's page (http://tauri.localhost, Tauri internals present). Only the workspace shell is a stand-in, so its chunk
// can be held, cut and crashed like a PC service in the middle of a release switch. Prints one JSON receipt.
//   node scripts/p22_desktop_never_blank.mjs <work dir>
import { build } from "esbuild";
import { chromium } from "playwright";
import { mkdirSync, readFileSync, writeFileSync, existsSync } from "node:fs";
import { dirname, join, resolve, extname } from "node:path";
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

const repo = fileURLToPath(new URL("../", import.meta.url));
// The entry below lives outside the checkout, and node_modules can be reached by two paths (a linked worktree, a frozen
// release whose dependencies sit above backend/). Both files must get the same React, or every hook fails.
const fromTest = createRequire(import.meta.url);
const alias = Object.fromEntries(["react", "react-dom"].map(name => [name, dirname(fromTest.resolve(name + "/package.json"))]));
const work = resolve(process.argv[2] || ".agent_control/p22/desktop-never-blank");
const out = join(work, "site");
mkdirSync(out, { recursive: true });
const SERVICE = "http://127.0.0.1:47881";
const seen = [];
const fail = message => { console.log(JSON.stringify({ ok: false, error: message, seen })); process.exit(1); };
const need = (condition, message) => { if (!condition) fail(message); };

// The stand-in shell: renders once its chunk arrives, or throws while rendering when the page asks for a crash.
const stub = join(work, "nxshell-stand-in.jsx");
writeFileSync(stub, `export function NxShell() {
  if (location.search.includes("crash=shell")) throw new Error("stand-in shell crashed while rendering");
  return <div className="nx-root">Workspace shell ready</div>;
}\n`);
const entry = join(work, "entry.jsx");
writeFileSync(entry, `import React from "react";
import { createRoot } from "react-dom/client";
import { NeyviaApp } from ${JSON.stringify(join(repo, "web/src/neyvia/NeyviaApp.tsx"))};
import { NeyviaRootBoundary } from ${JSON.stringify(join(repo, "web/src/neyvia/NeyviaRootBoundary.jsx"))};
function AboveTheShell() { throw new Error("stand-in crash above the workspace boundary"); }
createRoot(document.getElementById("root")).render(
  <NeyviaRootBoundary>{location.search.includes("crash=root") ? <AboveTheShell /> : <NeyviaApp />}</NeyviaRootBoundary>,
);\n`);
await build({
  entryPoints: { entry }, bundle: true, splitting: true, format: "esm", outdir: out, jsx: "automatic",
  loader: { ".css": "empty" }, define: { "process.env.NODE_ENV": '"production"' }, logLevel: "silent", minify: true,
  entryNames: "[name]", chunkNames: "[name]-[hash]", absWorkingDir: repo, alias,
  plugins: [{ name: "stand-in-shell", setup(b) { b.onResolve({ filter: /\/next\/NxShell\.jsx$/ }, () => ({ path: stub })); } }],
});
const page0 = readFileSync(join(repo, "web/index.html"), "utf8").replace(/<script type="module"[^>]*src="[^"]*main\.tsx"[^>]*><\/script>/, "");
need(page0.includes('id="neyvia-startup"'), "web/index.html has no startup splash");
writeFileSync(join(out, "index.html"), page0.replace("</body>", '<script type="module" src="./entry.js"></script>\n</body>'));

// Playwright's own browser is a separate download an update of Playwright leaves behind (15 Dec: the check was red on
// every start for that alone), so a PC without it uses its Chrome or Edge. All of them run headless, with a new profile.
async function headlessBrowser() {
  let missing;
  for (const channel of process.env.NEYVIA_BROWSER_CHANNEL ? [process.env.NEYVIA_BROWSER_CHANNEL] : [undefined, "chrome", "msedge"]) {
    try {
      return await chromium.launch({ headless: true, channel });
    } catch (error) {
      if (!/Executable doesn't exist|is not found at/.test(error.message)) throw error;
      missing ??= error;
    }
  }
  return fail(missing.message.split("\n")[0]);
}
const browser = await headlessBrowser();
const context = await browser.newContext({ serviceWorkers: "block", viewport: { width: 1320, height: 860 } });
await context.addInitScript(service => {
  window.__TAURI_INTERNALS__ = { metadata: { currentWindow: { label: "main" }, currentWebview: { label: "main", windowLabel: "main" } },
    transformCallback: () => 0, unregisterCallback: () => {}, convertFileSrc: p => p, invoke: async () => { throw new Error("no bridge"); } };
  window.__NEYVIA_UI_SOURCE__ = service;
}, SERVICE);
let shell = "hold"; // hold | cut | serve
let held = null;
let serviceAnswers = false;
await context.route("http://tauri.localhost/**", async route => {
  const path = new URL(route.request().url()).pathname;
  const file = join(out, path === "/" ? "index.html" : decodeURIComponent(path));
  if (/nxshell-stand-in/.test(path) && shell !== "serve") {
    if (shell === "cut") return route.abort("connectionreset");
    held = route; return; // the service took the request and has not answered yet
  }
  if (!existsSync(file)) return route.fulfill({ status: 404, body: "" });
  const type = { ".js": "text/javascript", ".html": "text/html", ".css": "text/css" }[extname(file)] || "application/octet-stream";
  return route.fulfill({ status: 200, contentType: type, body: readFileSync(file) });
});
await context.route(SERVICE + "/**", route => (serviceAnswers
  ? route.fulfill({ status: 200, contentType: "application/json", headers: { "Access-Control-Allow-Origin": "*" }, body: "{}" })
  : route.abort("connectionrefused")));

const page = await context.newPage();
const look = () => page.evaluate(() => {
  const shown = el => { if (!el) return false; const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none" && Number(s.opacity) > 0.05; };
  const splash = document.getElementById("neyvia-startup");
  const reconnect = document.getElementById("neyvia-reconnect");
  const text = [...document.body.querySelectorAll("h1,strong,p,span,div,button,code")].filter(shown).map(el => el.innerText || "").join(" ").replace(/\s+/g, " ").trim();
  return { splash: shown(splash), mode: reconnect && shown(reconnect) ? reconnect.dataset.mode : "", title: reconnect?.querySelector("h1")?.textContent || "",
    retry: Boolean(reconnect?.querySelector("button:not([hidden])")), detail: reconnect?.querySelector("code")?.textContent || "",
    shell: document.querySelector(".nx-root")?.textContent || "", alert: document.querySelector(".neyvia-recovery-screen")?.innerText?.replace(/\s+/g, " ") || "",
    visibleText: text.length };
});

// 1. Shell code on its way (a slow, warming service): something readable is on screen the whole time, including
//    after the splash's 6 s reveal.
await page.goto("http://tauri.localhost/", { waitUntil: "domcontentloaded" });
for (let at = 500; at <= 8000; at += 500) {
  await page.waitForTimeout(500);
  const state = await look();
  need(state.visibleText > 0, `the window was blank ${at} ms after opening: ${JSON.stringify(state)}`);
  if (at === 8000) { seen.push({ step: "slow", ...state }); need(!state.splash && state.mode === "opening", `after the splash left, no opening screen: ${JSON.stringify(state)}`); }
}
need(held, "the shell chunk was never requested");

// 2. The service goes away mid-download: "Reconnecting to your PC…", retry with backoff, the error text, Retry now.
shell = "cut";
await held.abort("connectionreset");
await page.waitForFunction(() => document.getElementById("neyvia-reconnect")?.dataset.mode === "reconnecting", null, { timeout: 5000 }).catch(() => {});
const cut = await look();
seen.push({ step: "cut", ...cut });
need(cut.mode === "reconnecting" && cut.title === "Reconnecting to your PC…" && cut.retry && /dynamically imported module/i.test(cut.detail),
  `a cut download did not show reconnecting with its error: ${JSON.stringify(cut)}`);
await page.waitForTimeout(1600); // the first retry (1 s) finds the service still down
const still = await look();
need(still.mode === "reconnecting" && !still.shell, `it gave up or reloaded while the service was down: ${JSON.stringify(still)}`);

// 3. The service answers again: the window reloads by itself into the workspace.
serviceAnswers = true;
shell = "serve";
const reloaded = page.waitForEvent("load", { timeout: 15000 }).then(() => true, () => false);
need(await reloaded, "no automatic reload after the service answered");
await page.waitForSelector(".nx-root", { timeout: 15000 }).catch(() => {});
const back = await look();
seen.push({ step: "back", ...back });
need(back.shell === "Workspace shell ready" && !back.mode, `the workspace did not come back: ${JSON.stringify(back)}`);

// 4. A crash while drawing the workspace, and one above it: a readable error with its text and a way back.
for (const [where, expected] of [["shell", "stand-in shell crashed while rendering"], ["root", "stand-in crash above the workspace boundary"]]) {
  await page.goto(`http://tauri.localhost/?crash=${where}`, { waitUntil: "domcontentloaded" });
  await page.waitForSelector(".neyvia-recovery-screen", { timeout: 10000 }).catch(() => {});
  await page.waitForTimeout(700); // the splash fades out over the error
  const message = await look();
  need(message.alert.length > 0 && !message.splash, `missing recovery message after ${where} crash`);
  // The new error notice keeps the technical message in its disclosure.
  const details = page.locator(".neyvia-recovery-screen .nx-error-notice").getByRole("button", { name: "Details", exact: true });
  await details.click({ timeout: 5000 });
  const crash = await look();
  const retry = await page.getByRole("button", { name: "Open it again", exact: true }).count();
  seen.push({ step: `crash-${where}`, ...crash, retry });
  need(crash.alert.includes(expected) && retry === 1 && !crash.splash, `a ${where} crash did not show a readable error with "Open it again": ${JSON.stringify(crash)}`);
}
await context.unrouteAll({ behavior: "ignoreErrors" });
await browser.close();
console.log(JSON.stringify({ ok: true, seen }));
