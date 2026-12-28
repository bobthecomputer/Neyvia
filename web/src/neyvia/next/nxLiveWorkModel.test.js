import assert from "node:assert/strict";
import test from "node:test";

import { WORK_FRESH_MS, liveWork, pageHidden, pageShown } from "./nxLiveWorkModel.js";

const T = 1_800_000_000_000, SEC = 1000;
const row = { id: "a", status: "working", app: "codex", updated_at: new Date(T - 600 * SEC).toISOString(), workObservedAt: T };
const stale = now => liveWork(row, null, null, { now }).stale;

test("a row nobody could read for longer than the limit is stale", () => {
  assert.equal(stale(T + WORK_FRESH_MS), false);
  assert.equal(stale(T + WORK_FRESH_MS + SEC), true);
});

test("time with the page hidden does not count until the read after coming back has answered", async () => {
  let answer;
  pageHidden(T + 5 * SEC);
  assert.equal(stale(T + 80 * SEC), false);
  const read = pageShown(new Promise(done => { answer = done; }), T + 80 * SEC);
  assert.equal(stale(T + 81 * SEC), false);
  answer(); await read;
  assert.equal(stale(T + 82 * SEC), true); // the read answered and this row was still not seen: now it is news
});

test("a read that fails, or never answers, does not hide the problem", async () => {
  pageHidden(T + 5 * SEC);
  await pageShown(Promise.reject(new Error("offline")), T + 80 * SEC);
  assert.equal(stale(T + 81 * SEC), true);
  pageHidden(T + 5 * SEC);
  void pageShown(new Promise(() => {}), T + 80 * SEC);
  assert.equal(stale(T + 89 * SEC), false);
  assert.equal(stale(T + 91 * SEC), true);
});

test("leaving again before that read has answered keeps the first absence", async () => {
  pageHidden(T + 5 * SEC);
  void pageShown(new Promise(() => {}), T + 80 * SEC);
  pageHidden(T + 81 * SEC);
  assert.equal(stale(T + 85 * SEC), false);
  const read = pageShown(Promise.resolve(), T + 86 * SEC);
  assert.equal(stale(T + 86 * SEC), false);
  await read;
});
