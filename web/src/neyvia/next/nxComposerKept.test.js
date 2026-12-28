import assert from "node:assert/strict";
import test from "node:test";

import { keepQueued, leftOver, queuedFor, queuedStep, sendingKept, timesSaid } from "./nxComposerKept.js";

const storage = () => { const map = new Map(); return { getItem: key => map.get(key) ?? null, setItem: (key, value) => void map.set(key, value), removeItem: key => void map.delete(key) }; };
const mine = (text, extra) => ({ kind: "user", data: { text }, ...extra });

/** Web Locks of one browser; `close` is a page that went away. */
function browser() {
  const held = new Map();
  return { page() {
    const mine = new Set();
    return { close: () => mine.forEach(name => held.delete(name)), locks: () => ({ query: async () => ({ held: [...held.keys()].map(name => ({ name })) }),
      request: async (name, work) => { held.set(name, true); mine.add(name); try { await work(); } finally { held.delete(name); } } }) };
  } };
}
const words = async (kept, chat, now) => (await kept.left(chat, now)).map(row => row.text);

test("words on their way are kept on the device: a phone that closed Neyvia finds them again", async () => {
  const device = storage(), windows = browser(), first = windows.page();
  const before = sendingKept(() => device, first.locks);
  const id = before.keep("a", "Order the lemons", { with: 2 });
  assert.deepEqual(await words(before, "a"), [], "this page is still sending them");
  const next = sendingKept(() => device, windows.page().locks);
  assert.deepEqual(await words(next, "a"), [], "another window is still sending them");
  first.close();
  assert.deepEqual((await next.left("a")).map(row => [row.text, row.with]), [["Order the lemons", 2]]);
  assert.deepEqual(await words(next, "b"), []);
  assert.equal(next.drop("a", id), true); assert.equal(before.drop("a", id), false, "only one window puts them back");
});

test("without locks, words count as left over once no page can still be sending them; after a week they go", async () => {
  const device = storage(), none = () => undefined, tab = storage(), other = storage();
  sendingKept(() => device, none, () => tab).keep("a", "one");
  assert.deepEqual(await words(sendingKept(() => device, none, () => tab), "a"), ["one"], "the same tab, loaded again");
  const next = sendingKept(() => device, none, () => other);
  assert.deepEqual(await words(next, "a"), []);
  assert.deepEqual(await words(next, "a", Date.now() + 3 * 60000), ["one"]);
  assert.deepEqual(await words(next, "a", Date.now() + 8 * 86400000), []);
  assert.equal(next.any("a"), false);
});

test("two messages on their way are kept apart", async () => {
  const device = storage(), windows = browser(), first = windows.page(), page = sendingKept(() => device, first.locks);
  const one = page.keep("a", "one"); page.keep("a", "two"); page.drop("a", one); first.close();
  assert.deepEqual(await words(sendingKept(() => device, windows.page().locks), "a"), ["two"]);
});

test("a message counts as said once the chat holds it, not while it is on its way", () => {
  assert.equal(timesSaid([mine("ok"), mine("ok", { optimistic: true }), { kind: "assistant", data: { text: "ok" } }], "ok"), 1);
  assert.equal(timesSaid([mine("Look at this\n\nAttached file: plan.pdf")], "Look at this"), 1);
  assert.equal(timesSaid([mine("ok then")], "ok"), 0);
});

test("a waiting message is remembered per chat", () => {
  const box = storage();
  keepQueued("a", "Then the photo", () => box);
  assert.deepEqual(queuedFor("a", () => box), { text: "Then the photo" }); assert.equal(queuedFor("b", () => box), null);
  keepQueued("a", null, () => box); assert.equal(queuedFor("a", () => box), null);
});

test("a waiting message goes by itself only unchanged, in the chat that watched the turn end", () => {
  const queued = { text: "Then the photo" }, at = extra => queuedStep({ queued, draft: "Then the photo", active: false, ready: true, watched: true, ...extra });
  assert.equal(at({ active: true }), "waiting"); assert.equal(at({}), "send"); assert.equal(at({ ready: false }), "waiting");
  assert.equal(at({ draft: "Then the photo, no wa" }), "ended-changed"); assert.equal(at({ draft: "Then", active: true }), "changed");
  assert.equal(at({ watched: false }), "ended-away"); assert.equal(at({ queued: null }), "none");
});

test("a left-over message goes back only when the chat and its turn say it never arrived", () => {
  const row = { text: "Order the lemons", said: 1, run: "r1" };
  assert.equal(leftOver(row, { items: [mine("Order the lemons")], run: { runId: "r1" }, active: false }), "lost", "said before, not now");
  assert.equal(leftOver(row, { items: [mine("Order the lemons"), mine("Order the lemons")], run: null, active: false }), "said");
  assert.equal(leftOver(row, { items: [], run: { runId: "r2" }, active: true }), "wait");
  assert.equal(leftOver(row, { items: [], run: { runId: "r2" }, active: false }), "lost");
  assert.equal(leftOver(row, { items: [], run: { runId: "r1" }, active: true }), "lost", "meant for a turn that is still the same");
});
