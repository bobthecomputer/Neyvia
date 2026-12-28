// Render the real disclosure controls in the design lab. This is a CL proof runner,
// not a fixture backend: it verifies interaction, state, layout and computed styles.
import assert from "node:assert/strict";
import { mkdir, writeFile } from "node:fs/promises";
import { chromium } from "playwright";

const origin = process.env.N6_UI_ORIGIN || "http://127.0.0.1:1420";
const proof = new URL("../proof/n6-cloud/arrows/", import.meta.url);
await mkdir(proof, { recursive: true });
const browser = await chromium.launch({ headless: true, ...(process.env.CHROMIUM_PATH ? { executablePath: process.env.CHROMIUM_PATH } : {}), args: ["--no-sandbox"] });
const receipts = [], errors = [];
try {
  for (const theme of ["light", "dark", "star"]) {
    const page = await browser.newPage({ viewport: { width: 1280, height: 920 }, reducedMotion: "reduce" });
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(`${origin}/design-lab.html?only=disclosures&theme=${theme}`);
    await page.getByRole("heading", { name: "Expand and collapse" }).waitFor();
    const panel = page.getByRole("button", { name: /Project files/ });
    const thinking = page.getByRole("button", { name: /Thinking/ });
    const pinned = page.getByRole("button", { name: "Pinned 2" });
    const settings = page.getByRole("button", { name: /More appearance options/ });
    const summary = page.locator("summary").filter({ hasText: /^What changed$/ });
    const nested = page.locator("summary").filter({ hasText: /^File details$/ });
    const matrix = control => control.locator(".nx-disclosure-icon > svg").evaluate(node => getComputedStyle(node).transform);
    assert.equal(await panel.getAttribute("aria-expanded"), "false");
    assert.equal(await matrix(panel), "matrix(1, 0, 0, 1, 0, 0)");
    const menu = page.getByRole("button", { name: "Choose a view" });
    assert.equal(await matrix(menu), "matrix(0, 1, -1, 0, 0, 0)");
    await menu.click();
    assert.equal(await menu.getAttribute("aria-expanded"), "true");
    assert.equal(await matrix(menu), "matrix(0, -1, 1, 0, 0, 0)");
    await page.screenshot({ path: new URL(`after-${theme}-menu.png`, proof).pathname, fullPage: true });
    await page.keyboard.press("Escape");
    assert.equal(await menu.getAttribute("aria-expanded"), "false");
    assert.equal(await menu.evaluate(node => node === document.activeElement), true);
    const folders = page.getByRole("button", { name: "Show folders" });
    await folders.focus(); await page.keyboard.press("Enter");
    assert.equal(await folders.getAttribute("aria-expanded"), "true");
    await page.keyboard.press("Space");
    assert.equal(await folders.getAttribute("aria-expanded"), "false");
    await page.screenshot({ path: new URL(`after-${theme}-closed.png`, proof).pathname, fullPage: true });
    // The full row responds to Enter and Space; the decorative glyph has no Tab stop.
    await panel.focus(); await page.keyboard.press("Enter");
    assert.equal(await panel.getAttribute("aria-expanded"), "true");
    assert.equal(await matrix(panel), "matrix(0, 1, -1, 0, 0, 0)");
    await page.keyboard.press("Space");
    assert.equal(await panel.getAttribute("aria-expanded"), "false");
    await page.keyboard.press("Enter");
    await thinking.click(); await pinned.click(); await settings.click();
    await summary.focus(); await page.keyboard.press("Enter");
    assert.equal(await summary.evaluate(node => node.parentElement.open), true);
    assert.equal(await matrix(summary), "matrix(0, 1, -1, 0, 0, 0)");
    assert.equal(await nested.evaluate(node => node.parentElement.open), false);
    assert.equal(await matrix(nested), "matrix(1, 0, 0, 1, 0, 0)");
    await nested.focus(); await page.keyboard.press("Space");
    assert.equal(await nested.evaluate(node => node.parentElement.open), true);
    await nested.press("Space");
    assert.equal(await nested.evaluate(node => node.parentElement.open), false);
    await summary.focus();
    const metrics = await page.evaluate(() => {
      const icons = [...document.querySelectorAll(".nx-disclosure-icon")];
      return {
        count: icons.length,
        fixedSize: icons.every(node => node.getBoundingClientRect().width <= 20.01),
        decorative: icons.every(node => node.getAttribute("aria-hidden") === "true" && !node.hasAttribute("tabindex")),
        reducedMotion: icons.every(node => getComputedStyle(node.firstElementChild).transitionDuration === "0s"),
        focus: getComputedStyle(document.activeElement).outlineStyle,
        horizontalOverflow: document.documentElement.scrollWidth > innerWidth,
      };
    });
    assert.equal(metrics.fixedSize, true); assert.equal(metrics.decorative, true); assert.equal(metrics.reducedMotion, true);
    assert.equal(metrics.focus, "solid"); assert.equal(metrics.horizontalOverflow, false);
    await page.screenshot({ path: new URL(`after-${theme}-open-focus.png`, proof).pathname, fullPage: true });
    await page.setViewportSize({ width: 390, height: 844 });
    assert.equal(await page.evaluate(() => document.documentElement.scrollWidth > innerWidth), false);
    await page.screenshot({ path: new URL(`after-${theme}-phone.png`, proof).pathname, fullPage: true });
    // App-level reduced motion also disables animation when the OS permits it.
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await page.locator(".nx-root").evaluate(node => node.dataset.nxMotion = "reduce");
    assert.equal(await panel.locator(".nx-disclosure-icon > svg").evaluate(node => getComputedStyle(node).transitionDuration), "0s");
    receipts.push({ theme, ...metrics, enterAndSpace: true, nestedStateIndependent: true, phoneFits: true, appReducedMotion: true });
    await page.close();
  }
  assert.deepEqual(errors, []);
  await writeFile(new URL("browser-receipt.json", proof), JSON.stringify({ ok: true, origin, receipts, errors, boundary: "Production ChatCard, reasoning and sidebar controls plus settings and native disclosure anatomy in the design lab; no claim about provider execution." }, null, 2) + "\n");
  console.log(JSON.stringify({ ok: true, themes: receipts.length, screenshots: 12 }));
} finally { await browser.close(); }
