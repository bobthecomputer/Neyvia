import assert from "node:assert/strict";
import test from "node:test";
import { setImmediate } from "node:timers/promises";
import { cachedProviderOptions, expireProviderOptions, loadProviderOptions, MODEL_RECHECK_MS, watchProviderOptions } from "./nxProviderOptions.js";

test("open pickers share a timer refresh, pause while hidden and keep the last complete list", async t => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1000 });
  globalThis.document = new EventTarget();
  globalThis.window = new EventTarget();
  t.after(() => { delete globalThis.document; delete globalThis.window; });
  const replies = [
    { models: [{ id: "original" }] },
    { models: [{ id: "new" }, { id: "original" }] },
    { models: [], errors: { models: "missing next page" }, permissionModes: [{ id: "updated" }] },
    { models: [{ id: "new" }] },
  ];
  let count = 0;
  const read = async () => replies[count++];
  let a, b;
  const one = watchProviderOptions("codex", "fixture", read, value => { a = value; });
  const two = watchProviderOptions("codex", "fixture", read, value => { b = value; });
  await setImmediate();
  assert.equal(count, 1);
  assert.deepEqual(a, replies[0]);
  t.mock.timers.tick(MODEL_RECHECK_MS);
  await setImmediate();
  assert.equal(count, 2);
  assert.deepEqual(a, replies[1]);
  assert.equal(a, b);
  document.hidden = true;
  t.mock.timers.tick(MODEL_RECHECK_MS);
  await setImmediate();
  assert.equal(count, 2);
  document.hidden = false;
  document.dispatchEvent(new Event("visibilitychange"));
  await setImmediate();
  assert.deepEqual(a.models, replies[1].models);
  assert.deepEqual(a.permissionModes, replies[2].permissionModes);
  assert.equal(a.unavailable, true);
  expireProviderOptions(["codex"]);
  await setImmediate();
  assert.deepEqual(a, replies[3]);
  assert.equal(a, b);
  one();
  two();
  t.mock.timers.tick(MODEL_RECHECK_MS);
  window.dispatchEvent(new Event("focus"));
  await setImmediate();
  assert.equal(count, 4);
});

test("an open picker can use models while connectors are still loading", async t => {
  t.mock.timers.enable({ apis: ["Date", "setTimeout"], now: 1000 });
  const models = [{ id: "astra" }];
  const first = { models, integrationsPending: true };
  const full = { models, plugins: [{ id: "ready" }] };
  const get = () => loadProviderOptions("codex", "late-app-directory", async () => full);
  await loadProviderOptions("codex", "late-app-directory", async () => first);
  t.mock.timers.tick(2999);
  assert.deepEqual(await get(), first);
  t.mock.timers.tick(1);
  assert.deepEqual(await get(), full);
});

test("a slow prior account cannot overwrite the new account's choices", async () => {
  const previous = Promise.withResolvers();
  const first = loadProviderOptions("claude-code", null, () => previous.promise);
  expireProviderOptions(["claude-code"], true);
  const fresh = { models: [{ id: "fresh" }] };
  await loadProviderOptions("claude-code", null, async () => fresh);
  previous.resolve({ models: [{ id: "prior-account" }] });
  await first;
  assert.deepEqual(cachedProviderOptions("claude-code", null), fresh);
});
