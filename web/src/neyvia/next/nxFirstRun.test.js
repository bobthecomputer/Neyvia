import assert from "node:assert/strict";
import test from "node:test";

const kept = new Map();
globalThis.localStorage = { getItem: key => kept.get(key) ?? null, setItem: (key, value) => { kept.set(key, value); } };
const { opensSetup, setupComesFirst } = await import("./nxFirstRun.js");
const says = state => async () => ({ state });

test("setup comes first on a new PC only", async () => {
  assert.equal(opensSetup({ state: { firstRun: true } }), true);
  assert.equal(opensSetup({ state: { firstRun: true, dismissed: true } }), false);
  assert.equal(opensSetup(null), false);
  assert.equal(await setupComesFirst(50, says({ firstRun: true })), true);
});

test("a PC that is slow or refuses does not hold the opening screen, and is asked again next time", async () => {
  const at = Date.now();
  assert.equal(await setupComesFirst(30, () => new Promise(() => {})), false);
  assert.ok(Date.now() - at < 1000);
  assert.equal(await setupComesFirst(30, async () => { throw new Error("refused"); }), false);
  assert.equal(kept.size, 0);
});

test("once this browser has had its answer, no start waits", async () => {
  assert.equal(await setupComesFirst(30, says({ firstRun: false })), false);
  assert.equal(await setupComesFirst(30, () => { throw new Error("asked again"); }), false);
});
