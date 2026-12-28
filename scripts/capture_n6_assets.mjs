// Asset audit captures (proof/n6-cloud/assets): the context ring, its popover and the Context card for every
// seeded app, in Morning (light), Forest (dark) and North Star, at desktop width and at 375 px.
//
//   python scripts/n6_assets_service.py --root /tmp/nx-assets-after --port 48500
//   node scripts/capture_n6_assets.mjs --base http://127.0.0.1:48500 --label after [--scenes context,surfaces]
//
// Serve the untouched checkout with --repo and --port 48501 and pass --label before for the before shots.
import { chromium } from "playwright";
import fs from "node:fs";
import path from "node:path";

const args = Object.fromEntries(process.argv.slice(2).reduce((pairs, value, index, all) => (value.startsWith("--") ? [...pairs, [value.slice(2), all[index + 1]]] : pairs), []));
const base = args.base || "http://127.0.0.1:48500";
const label = args.label || "after";
const scenes = (args.scenes || "context").split(",");
const themes = (args.themes || "light,dark,star").split(",");
const out = path.resolve(args.out || "proof/n6-cloud/assets");
fs.mkdirSync(out, { recursive: true });
const wait = ms => new Promise(resolve => setTimeout(resolve, ms));
const receipt = { base, label, shots: [], errors: [], notes: [] };

const CHATS = [
  { key: "native", title: "Field notes · Comparing the sources", app: "Neyvia" },
  { key: "claude", title: "Checkout · Reviewing the phone layout", app: "Claude Code" },
  { key: "codex", title: "Atlas · Comparing reconnect logs", app: "Codex" },
  { key: "full", title: "Atlas · Very long migration log", app: "Codex" },
  { key: "opencode", title: "Field notes · Draft summary", app: "OpenCode" },
];

const browser = await chromium.launch({ headless: true, executablePath: process.env.CHROMIUM_PATH || "/opt/pw-browsers/chromium", args: ["--no-sandbox"] });

async function open(width) {
  const context = await browser.newContext({ viewport: { width, height: width < 600 ? 812 : 1000 }, deviceScaleFactor: 2, serviceWorkers: "block" });
  await context.request.post(base + "/api/auth/local-session", { data: {} });
  // A fresh scratch root opens on setup; record it as dismissed so every page lands on the app (look_render.mjs does the same).
  await context.request.post(base + "/api/backend", { data: { command: "onboarding_save_command", payload: { dismissed: true } } }).catch(() => {});
  const page = await context.newPage();
  page.setDefaultTimeout(12000);
  page.on("pageerror", error => receipt.errors.push(`${width}: ${error.message}`));
  await page.goto(base + "/control?ui=next&preview-control=1");
  const later = page.getByRole("button", { name: "Set up later", exact: true });
  await Promise.race([later.waitFor().catch(() => {}), page.locator(".nx-root").waitFor()]);
  if (await later.isVisible().catch(() => false)) await later.click();
  await wait(1500);
  return { context, page };
}

async function dismissSetup(page) {
  const later = page.getByRole("button", { name: "Set up later", exact: true });
  if (await later.isVisible().catch(() => false)) { await later.click(); await wait(700); }
}

async function theme(page, id) {
  // The theme is switched in Settings, which a 375 px layout keeps behind its menu: switch at desktop width, then return.
  const size = page.viewportSize();
  if (size.width < 600) {
    await page.setViewportSize({ width: 1440, height: 1000 });
    await page.reload(); await page.locator(".nx-root").waitFor({ timeout: 30000 }); await dismissSetup(page); await wait(800);
    try { await switchTheme(page, id); } finally {
      await page.setViewportSize(size);
      await page.reload(); await page.locator(".nx-root").waitFor({ timeout: 30000 }); await dismissSetup(page); await wait(800);
    }
    await page.locator(`.nx-root[data-nx-theme="${id}"]`).waitFor({ timeout: 20000 });
    return;
  }
  await switchTheme(page, id);
}

async function switchTheme(page, id) {
  const already = await page.locator(`.nx-root[data-nx-theme="${id}"]`).count();
  if (already) return;
  await page.evaluate(async id => {
    const map = { light: "morning", dark: "forest", star: "north-star", sunset: "sunset", night: "night-green" };
    await fetch("/api/backend", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ command: "settings_save_command", payload: { look: { theme: map[id] || id } } }) }).catch(() => {});
  }, id);
  if (!(await page.locator(`.nx-root[data-nx-theme="${id}"]`).count())) {
    const settings = page.getByRole("button", { name: "Settings", exact: true }).first();
    if (await settings.isVisible().catch(() => false)) {
      await settings.click();
      await page.locator(`[data-theme-id="${id}"]`).click();
      await page.getByRole("button", { name: "Close Settings", exact: true }).click();
    }
  }
  if (!(await page.locator(`.nx-root[data-nx-theme="${id}"]`).count())) { await page.reload(); await page.locator(".nx-root").waitFor({ timeout: 30000 }); await dismissSetup(page); }
  await page.locator(`.nx-root[data-nx-theme="${id}"]`).waitFor({ timeout: 20000 });
  await wait(600);
}

let sessionIds = null;
async function chatId(page, title) {
  if (!sessionIds) {
    const listed = await page.evaluate(async () => {
      const response = await fetch("/api/backend", { method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ command: "connected_sessions_list_command", payload: { limit: 100 } }) });
      const body = await response.json();
      return (body.data ?? body).sessions.map(session => [session.title, session.id]);
    });
    sessionIds = Object.fromEntries(listed);
  }
  return sessionIds[title];
}

async function openChat(page, title) {
  const id = await chatId(page, title);
  if (!id) throw new Error(`No seeded chat titled ${title}`);
  await page.goto(`${base}/control?ui=next&preview-control=1&chat=${encodeURIComponent(id)}`);
  await page.locator(".nx-root").waitFor({ timeout: 30000 });
  await dismissSetup(page);
  await page.locator(".nx-context summary").first().waitFor({ timeout: 30000 });
  await wait(1200);
}

async function shot(page, file, locator) {
  const target = path.join(out, file);
  if (locator) await locator.screenshot({ path: target });
  else await page.screenshot({ path: target });
  receipt.shots.push(file);
}

async function contextScenes(width) {
  const phone = width < 600;
  const { context, page } = await open(width);
  for (const id of themes) {
    try { await theme(page, id); } catch (error) { receipt.errors.push(`${id} ${width}: theme switch failed: ${error.message.split("\n")[0]}`); continue; }
    for (const chat of CHATS) {
      try {
        await openChat(page, chat.title);
        const summary = page.locator(".nx-context summary").first();
        const composer = page.locator(".nx-composer").first();
        receipt.notes.push({ label, theme: id, width, chat: chat.key, ring: await summary.getAttribute("aria-label") });
        await shot(page, `${label}-${id}${phone ? "-phone" : ""}-ring-${chat.key}.png`, composer);
        await summary.click();
        await page.locator(".nx-context-panel").waitFor();
        await wait(350);
        await shot(page, `${label}-${id}${phone ? "-phone" : ""}-popover-${chat.key}.png`);
        await page.keyboard.press("Escape");
        await wait(200);
      } catch (error) {
        receipt.errors.push(`${id} ${width} ${chat.key}: ${error.message.split("\n")[0]}`);
        await page.screenshot({ path: path.join(out, `failed-${label}-${id}-${width}-${chat.key}.png`) }).catch(() => {});
      }
    }
  }
  await context.close();
}

// Every main surface, reached the way a person reaches it: the sidebar's own buttons (or ?view= on a phone).
const SURFACES = [
  { key: "home", nav: "Home" },
  { key: "agents", nav: "Every agent", view: "agents" },
  { key: "usage", nav: "Every agent", view: "agents", expand: "Plan windows", then: "Usage" },
  { key: "history", nav: "Task history" },
  { key: "main-chat", nav: "Main chat" },
  { key: "orchestrate", nav: "Work on its own" },
  { key: "night-shift", nav: "Work on its own", expand: "A list for while you're away" },
  { key: "apps", nav: "Apps and search" },
  { key: "new-chat", nav: "New chat" },
  { key: "settings", nav: "Settings" },
];

// A phone has no sidebar: its own bottom tabs are the way in (their accessible names, not the short labels).
const PHONE_SURFACES = [{ key: "home", tab: "Home overview" }, { key: "chats", tab: "Chats" }, { key: "agents", tab: "Every agent" }, { key: "more", tab: "More destinations" }];

async function phoneSurfaces(page, id) {
  for (const surface of PHONE_SURFACES) {
    try {
      await page.goto(`${base}/control?ui=next&preview-control=1`);
      await page.locator(".nx-root").waitFor({ timeout: 30000 });
      await dismissSetup(page); await wait(1000);
      if (surface.tab) { await page.getByRole("button", { name: surface.tab, exact: true }).last().click({ timeout: 8000 }); await wait(1300); }
      await shot(page, `${label}-${id}-phone-surface-${surface.key}.png`);
    } catch (error) {
      receipt.errors.push(`${id} 375 phone surface ${surface.key}: ${error.message.split("\n")[0]}`);
      await page.screenshot({ path: path.join(out, `failed-${label}-${id}-375-${surface.key}.png`) }).catch(() => {});
    }
  }
}

async function surfaceScenes(width) {
  const phone = width < 600;
  if (phone) {
    const { context, page } = await open(width);
    for (const id of themes) {
      try { await theme(page, id); } catch (error) { receipt.errors.push(`${id} ${width}: theme switch failed: ${error.message.split("\n")[0]}`); continue; }
      await phoneSurfaces(page, id);
    }
    await context.close();
    return;
  }
  const { context, page } = await open(width);
  for (const id of themes) {
    try { await theme(page, id); } catch (error) { receipt.errors.push(`${id} ${width}: theme switch failed: ${error.message.split("\n")[0]}`); continue; }
    for (const surface of SURFACES) {
      try {
        await page.goto(`${base}/control?ui=next&preview-control=1${phone && surface.view ? `&view=${surface.view}` : ""}`);
        await page.locator(".nx-root").waitFor({ timeout: 30000 });
        await wait(1200);
        const later = page.getByRole("button", { name: "Set up later", exact: true });
        if (await later.isVisible().catch(() => false)) {
          if (surface.key === "home") await shot(page, `${label}-${id}${phone ? "-phone" : ""}-surface-onboarding.png`);
          await later.click(); await wait(800);
        }
        if (!(phone && surface.view)) {
          const button = page.getByRole("button", { name: surface.nav, exact: true }).first();
          if (!(await button.isVisible().catch(() => false))) {
            const menu = page.getByRole("button", { name: /^(Open menu|Menu|Chats|Open sidebar|Show sidebar)$/ }).first();
            if (await menu.isVisible().catch(() => false)) { await menu.click(); await wait(400); }
          }
          await button.click({ timeout: 8000 });
        }
        await wait(1500);
        if (surface.expand) {
          await page.getByText(surface.expand, { exact: true }).first().click({ timeout: 8000 }); await wait(900);
          await shot(page, `${label}-${id}${phone ? "-phone" : ""}-surface-plan-limits.png`);
        }
        if (surface.then) { await page.getByRole("button", { name: surface.then, exact: true }).first().click({ timeout: 8000 }); await wait(1800); }
        await shot(page, `${label}-${id}${phone ? "-phone" : ""}-surface-${surface.key}.png`);
        await page.keyboard.press("Escape").catch(() => {});
      } catch (error) {
        receipt.errors.push(`${id} ${width} surface ${surface.key}: ${error.message.split("\n")[0]}`);
        await page.screenshot({ path: path.join(out, `failed-${label}-${id}-${width}-${surface.key}.png`) }).catch(() => {});
      }
    }
  }
  await context.close();
}

// The chat's side panel (Show beside the chat): the Context card with its parts bar, opened like a person would.
async function cardScenes(width) {
  const { context, page } = await open(width);
  for (const id of themes) {
    try { await theme(page, id); } catch (error) { receipt.errors.push(`${id} ${width}: theme switch failed: ${error.message.split("\n")[0]}`); continue; }
    for (const chat of CHATS.filter(chat => ["native", "claude", "opencode"].includes(chat.key))) {
      try {
        await openChat(page, chat.title);
        const close = page.getByRole("button", { name: "Close the panel beside the chat", exact: true });
        if (!(await close.isVisible().catch(() => false))) await page.getByRole("button", { name: "Show beside the chat", exact: true }).click({ timeout: 8000 });
        const card = page.getByRole("region", { name: "Context", exact: true });
        await card.waitFor({ timeout: 12000 });
        const head = card.locator(".nx-ccard-head");
        if ((await head.getAttribute("aria-expanded")) !== "true") await head.click();
        await wait(700);
        await shot(page, `${label}-${id}-card-context-${chat.key}.png`);
      } catch (error) {
        receipt.errors.push(`${id} ${width} card ${chat.key}: ${error.message.split("\n")[0]}`);
        await page.screenshot({ path: path.join(out, `failed-${label}-${id}-${width}-card-${chat.key}.png`) }).catch(() => {});
      }
    }
  }
  await context.close();
}

try {
  const widths = (args.widths || "1440,375").split(",").map(Number);
  if (scenes.includes("context")) for (const width of widths) await contextScenes(width);
  if (scenes.includes("surfaces")) for (const width of widths) await surfaceScenes(width);
  if (scenes.includes("cards")) await cardScenes(1440);
} finally {
  fs.writeFileSync(path.join(out, `${label}-receipt-${scenes.join("+")}-${(args.widths || "1440,375").replace(/,/g, "+")}.json`), JSON.stringify(receipt, null, 1));
  await browser.close();
}
console.log(JSON.stringify({ shots: receipt.shots.length, errors: receipt.errors }, null, 1));
