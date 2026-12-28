import assert from "node:assert/strict";
import test from "node:test";

import { isDraftKey, windowDrafts } from "./nxWindowDrafts.js";

const storage = () => { const map = new Map(); return { map, getItem: key => map.get(key) ?? null, setItem: (key, value) => void map.set(key, value), removeItem: key => void map.delete(key) }; };
/** Two windows of one browser: one shared storage, each its own, and the storage event told to the other window. */
function windows() {
  const box = storage(), all = [];
  const add = () => {
    const own = storage();
    const tell = (key, before, now) => { for (const other of all) if (other !== me && before !== now) other.changed(key, before, now); };
    const shared = { getItem: box.getItem,
      setItem: (key, value) => { const before = box.getItem(key); box.setItem(key, value); tell(key, before, value); },
      removeItem: key => { const before = box.getItem(key); box.removeItem(key); tell(key, before, null); } };
    const me = { own, ...windowDrafts({ shared: () => shared, own: () => own }) };
    all.push(me);
    return me;
  };
  return { box, add };
}
const K = "nx.draft.chat", type = (win, words) => { for (let n = 1; n <= words.length; n += 1) win.set(K, words.slice(0, n)); };

test("sending in one window keeps the message being written in the other", () => {
  const { box, add } = windows(), one = add(), two = add();
  assert.equal(one.get(K), null); assert.equal(two.get(K), null);
  type(one, "A long careful message"); type(two, "ok"); two.set(K, null);
  assert.equal(one.get(K), "A long careful message");
  assert.equal(box.getItem(K), "A long careful message", "a new window finds it too");
});

test("the window that was there first also loses nothing when it sends first", () => {
  const { box, add } = windows(), one = add(), two = add();
  one.get(K); two.get(K); type(one, "ok"); type(two, "A long careful message"); one.set(K, null);
  assert.equal(two.get(K), "A long careful message");
  assert.equal(box.getItem(K), "A long careful message");
});

test("another window that goes on with the same words is followed", () => {
  const { add } = windows(), one = add(), two = add();
  type(one, "Plan the open day"); assert.equal(two.get(K), "Plan the open day");
  two.set(K, "Plan the open day with Mara");
  assert.equal(one.get(K), "Plan the open day with Mara");
  two.set(K, null); assert.equal(one.get(K), null, "sent there, so it is not waiting here");
});

test("words replaced in another window stay in the window that wrote them", () => {
  const { add } = windows(), one = add(), two = add();
  type(one, "A long careful message"); two.get(K); two.set(K, "ok"); two.set(K, null);
  assert.equal(one.get(K), "A long careful message");
});

test("one window alone behaves as before", () => {
  const { box, add } = windows(), one = add();
  box.setItem(K, "from last week"); assert.equal(one.get(K), "from last week");
  one.set(K, "from last week, changed"); assert.equal(box.getItem(K), "from last week, changed");
  one.set(K, null); assert.equal(box.getItem(K), null); assert.equal(one.get(K), null);
});

test("only the words of a box are kept per window", () => {
  assert.equal(isDraftKey("nx.draft.new"), true); assert.equal(isDraftKey("nx.draft.external:codex:a:b"), true);
  assert.equal(isDraftKey("nx.draft.new.persistent"), false); assert.equal(isDraftKey("nx.draft.before-handoff.x"), false); assert.equal(isDraftKey("nx.choice.x"), false);
});
