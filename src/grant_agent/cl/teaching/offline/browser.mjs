// Private Playwright context. All assets come from a caller-owned memory map.
// Only a trusted local app may be mounted. This is not a sandbox for unknown code.
import { createHash } from "node:crypto";

export const buttons = Object.freeze({
  R: "ArrowRight",
  D: "ArrowDown",
  L: "ArrowLeft",
  U: "ArrowUp",
  E: "Enter",
  S: "Space",
  A: "1",
  B: "2",
});
export const sha = (data) => createHash("sha256").update(data).digest("hex");

export async function offlineCopy(browser, assets, entry, focus = "canvas") {
  const root = "https://manual.invalid/";
  const context = await browser.newContext({
    serviceWorkers: "block",
    acceptDownloads: false,
    permissions: [],
  });
  try {
    await context.route("**/*", (route) => {
      const url = new URL(route.request().url());
      const file = url.pathname.slice(1);
      if (url.origin + "/" !== root || !assets.has(file)) return route.abort();
      const type = {
        html: "text/html",
        js: "text/javascript",
        wasm: "application/wasm",
        css: "text/css",
      }[file.split(".").pop()];
      if (!type) return route.abort();
      return route.fulfill({
        body: assets.get(file),
        contentType: type,
        headers: {
          "Content-Security-Policy":
            "default-src 'self'; script-src 'self' 'wasm-unsafe-eval' 'unsafe-eval'; style-src 'self' 'unsafe-inline'; frame-src 'none'; form-action 'none'; object-src 'none'; worker-src 'none'; base-uri 'none'",
        },
      });
    });
    await context.routeWebSocket(/.*/, (ws) => ws.close());
    const page = await context.newPage();
    page.setDefaultTimeout(5000);
    const errors = [];
    page.on("pageerror", (err) => errors.push(err.message));
    await page.goto(root + entry, { waitUntil: "domcontentloaded" });
    const target = page.locator(focus);
    await target.waitFor({ state: "visible" });
    await target.focus();
    function check() {
      if (errors.length || context.pages().length !== 1 || !page.url().startsWith(root))
        throw Error("Unexpected page state: " + errors.join("; ").slice(0, 200));
    }
    return {
      async inspect() {
        const tree = await page.locator("body").ariaSnapshot();
        const frame = await target.screenshot({ animations: "disabled", timeout: 5000 });
        const menus = await page
          .locator("form li > div")
          .evaluateAll((nodes) => nodes.map((el) => el.firstChild.textContent.trim()));
        const controls = await page
          .locator("button")
          .evaluateAll((nodes) =>
            nodes.map((el) => ({ role: "Button", automationId: el.id, actions: ["click"] })),
          );
        const help = await page.locator("main ~ p").allTextContents();
        const links = await page
          .locator("main a")
          .evaluateAll((nodes) => nodes.map((el) => [el.innerText, el.hash]));
        check();
        return {
          tree,
          menus,
          controls,
          help: help.slice(0, 5).join(" ").replace(/\s+/g, " ").trim(),
          links,
          frame,
        };
      },
      async exportAfter(keys) {
        if (!/^[RDLUESAB]{0,12}$/.test(keys)) throw Error("Expected at most 12 known keys");
        for (const key of keys) await page.keyboard.press(buttons[key]);
        const save = page.locator("button").filter({ hasText: /download save file/i });
        // Reach a hidden menu via its own hover target, with a virtual pointer.
        const menu = save.locator("xpath=ancestor::div[@tabindex][1]");
        await menu.hover();
        await save.click();
        const url = await page.locator("a[download]").getAttribute("href");
        if (!url?.startsWith("data:application/octet-stream,") || url.length > 65536)
          throw Error("Expected a small local export");
        check();
        return decodeURIComponent(url.slice(url.indexOf(",") + 1));
      },
      close: () => context.close(),
    };
  } catch (e) {
    await context.close();
    throw e;
  }
}
