import assert from "node:assert/strict";
import test, { beforeEach, mock } from "node:test";

import { connectionSnapshot, serviceFetch, subscribeConnection, tryConnectionNow } from "./nxServiceFetch.js";

// A PC that can be up, gone (requests refused) or frozen (requests hang), on a clock the test moves.
let pc = "up", calls = [];
const settle = async () => { for (let i = 0; i < 30; i += 1) await Promise.resolve(); };
const pass = async ms => { for (let left = ms; left > 0; left -= 200) { mock.timers.tick(Math.min(200, left)); await settle(); } };
const frozen = [];
globalThis.location = { href: "http://pc.test/control" };
globalThis.fetch = (url, { signal } = {}) => {
  calls.push(String(url));
  if (pc === "up") return Promise.resolve({ status: 200 });
  if (pc === "gone") return Promise.reject(new TypeError("Load failed"));
  return new Promise((resolve, reject) => {
    frozen.push(() => resolve({ status: 200 }));
    signal?.addEventListener("abort", () => reject(new DOMException("Aborted", "AbortError")));
  });
};
mock.timers.enable({ apis: ["setTimeout", "setInterval", "Date"] });
beforeEach(async () => { pc = "up"; await serviceFetch("http://pc.test/api/x"); calls = []; frozen.length = 0; });

test("a refused read says so, waits, and goes on by itself when the PC is back", async () => {
  const seen = [], stop = subscribeConnection(() => seen.push(connectionSnapshot()));
  pc = "gone";
  const read = serviceFetch("/api/list");
  await settle();
  assert.equal(connectionSnapshot(), "lost");
  await pass(500);
  pc = "up";
  await pass(500); // the check finds it at 0.8 s; the read is woken at once
  assert.equal((await read).status, 200);
  assert.deepEqual(seen, ["lost", ""]);
  stop();
});

test("a refused write is never sent again", async () => {
  pc = "gone";
  await assert.rejects(serviceFetch("/api/send", { method: "POST" }));
  await pass(5000);
  assert.equal(calls.filter(url => url.endsWith("/api/send")).length, 1);
});

test("Try now asks at once, also when the next try is seconds away", async () => {
  pc = "gone";
  await assert.rejects(serviceFetch("/api/send", { method: "POST" }));
  await pass(20000);
  pc = "up";
  const before = calls.length;
  assert.equal(await tryConnectionNow(), true);
  assert.equal(calls.length, before + 1);
  assert.equal(connectionSnapshot(), "");
});

test("a PC that takes requests and answers none is noticed after two checks, and the request is left alone", async () => {
  pc = "frozen";
  const sent = serviceFetch("/api/send", { method: "POST" });
  await pass(14500);
  assert.equal(connectionSnapshot(), "", "one failed check is not enough");
  await pass(6000);
  assert.equal(connectionSnapshot(), "silent");
  assert.equal(calls.filter(url => url.endsWith("/api/send")).length, 1);
  pc = "up";
  await pass(16000);
  assert.equal(connectionSnapshot(), "");
  frozen[0]();
  assert.equal((await sent).status, 200);
});

test("one slow request on a PC that answers says nothing", async () => {
  pc = "frozen";
  const slow = serviceFetch("/api/picture");
  await settle();
  pc = "up";
  await pass(60000);
  assert.equal(connectionSnapshot(), "");
  assert.ok(calls.filter(url => url.endsWith("/health")).length <= 6);
  frozen[0]();
  await slow;
});
