import test from "node:test";
import assert from "node:assert/strict";
import { appAddress, pageAddress } from "./nxPageAddress.js";

const SERVICE = "http://127.0.0.1:47926";
function desktop(answer) {
  const asked = [];
  const before = [globalThis.window, globalThis.location];
  globalThis.location = new URL("tauri://localhost/index.html");
  globalThis.window = { __neyviaServiceAuth: true, __NEYVIA_UI_SERVICE__: SERVICE, __NEYVIA_UI_SOURCE__: SERVICE, __TAURI_INTERNALS__: {}, location: globalThis.location,
    fetch: async url => { asked.push(String(url)); const [status, body] = answer(String(url)); return { ok: status < 400, status, json: async () => body }; } };
  return { asked, done: () => { [globalThis.window, globalThis.location] = before; } };
}

test("the desktop window asks for an address of its own for a file, exactly as it will be loaded, and keeps the time in it", async () => {
  const pc = desktop(() => [200, { ok: true, data: { path: "/api/ui/files/raw?path=a%20b.mp4&pageTicket=T", access: "ticket", expiresIn: 120 } }]);
  try {
    assert.equal(await pageAddress(`${SERVICE}/api/ui/files/raw?path=a%20b.mp4#t=12`), `${SERVICE}/api/ui/files/raw?path=a%20b.mp4&pageTicket=T#t=12`);
    assert.deepEqual(pc.asked, [`${SERVICE}/api/app-address?page=${encodeURIComponent("/api/ui/files/raw?path=a%20b.mp4")}`]);
    await pageAddress(`${SERVICE}/api/artifact?file=x.html`, { tab: true });
    assert.match(pc.asked[1], /&tab=1$/);
  } finally { pc.done(); }
});

test("a page with a secret address of its own, a picture in the page and an outside page are not asked for", async () => {
  const pc = desktop(() => { throw new Error("asked"); });
  try {
    for (const url of [`${SERVICE}/api/ui/mobile-preview/k/app/index.html`, "blob:tauri://localhost/1", "data:image/png;base64,AA", "https://example.com/a.mp4", ""]) assert.equal(await pageAddress(url), url);
    assert.deepEqual(pc.asked, []);
  } finally { pc.done(); }
});

test("a refusal comes with the PC's own words and code", async () => {
  const pc = desktop(() => [409, { ok: false, code: "opens_in_browser", error: "Bread list works with your Neyvia sign-in." }]);
  try {
    await assert.rejects(appAddress({ application: "bread list" }), error => error.code === "opens_in_browser" && error.message === "Bread list works with your Neyvia sign-in.");
    await assert.rejects(appAddress({ job: "app-1" }));
    assert.deepEqual(pc.asked, [`${SERVICE}/api/app-address?application=bread%20list`, `${SERVICE}/api/app-address?job=app-1`]);
  } finally { pc.done(); }
});
