import assert from "node:assert/strict";
import test from "node:test";

const box = new Map();
globalThis.sessionStorage = { getItem: key => box.get(key) ?? null, setItem: (key, value) => box.set(key, value), removeItem: key => box.delete(key) };
const { anyDrafts, connectDrafts, dropDraft, flushDrafts, heldDraft, holdDraft, packDrafts, settleDraft, startFrom, takeKept, unpackDrafts } = await import("./nxFileDrafts.js");
const file = { path: "/pages/menu.html", text: "soup", hash: "one" };

test("a file nobody changed opens as it is on disk", () => {
  assert.deepEqual(startFrom(file), { text: "soup", base: "soup", hash: "one", changedSince: false });
});
test("kept words come back on the version they were written on", () => {
  holdDraft(file.path, { text: "soup and bread", base: "soup", hash: "one" });
  assert.deepEqual(startFrom(file), { text: "soup and bread", base: "soup", hash: "one", changedSince: false });
  assert.deepEqual(startFrom({ ...file, text: "stew", hash: "two" }), { text: "soup and bread", base: "soup", hash: "one", changedSince: true });
  assert.equal(anyDrafts(), true);
});
test("words that reached the disk another way are not kept twice", () => {
  assert.equal(startFrom({ ...file, text: "soup and bread", hash: "three" }).hash, "three");
  assert.equal(heldDraft(file.path), null);
});
test("a reload hands the words on once, and leaves nothing behind", () => {
  holdDraft(file.path, { text: "salt", base: "soup", hash: "one" });
  packDrafts(); dropDraft(file.path); unpackDrafts();
  assert.equal(heldDraft(file.path).text, "salt");
  assert.equal(box.size, 0);
});
test("a very large text is not copied, and saved text leaves no copy", () => {
  holdDraft(file.path, { text: "x".repeat(1_100_000), base: "", hash: "one" });
  packDrafts();
  assert.equal(box.size, 0);
  holdDraft(file.path, { text: "salt", base: "", hash: "one" }); packDrafts(); assert.equal(box.size, 1);
  dropDraft(file.path); packDrafts();
  assert.equal(box.size, 0);
});

// The PC keeps the words too: a closed window, a crash or an update must not take them.
const nap = ms => new Promise(resolve => setTimeout(resolve, ms));
function fakePc() {
  const calls = [], refused = []; let answer = async () => ({ held: true });
  connectDrafts({ call: (op, args, options) => { calls.push({ op, ...args, leaving: options?.leaving }); return answer(op, args); }, refused: (path, message) => refused.push([path, message]) });
  return { calls, refused, answers: next => { answer = next; } };
}
const at = path => ({ path, text: "soup", hash: "one" });

test("words typed in a file reach the PC a moment later, once, and the newest ones", async () => {
  const pc = fakePc();
  holdDraft("/a.txt", { text: "s", base: "", hash: "one", eol: "crlf", bom: true });
  holdDraft("/a.txt", { text: "so", base: "", hash: "one", eol: "crlf", bom: true });
  assert.equal(pc.calls.length, 0);
  await nap(700);
  const { editor, order } = pc.calls[0];
  assert.ok(editor && Number.isSafeInteger(order) && order > 0);
  assert.deepEqual(pc.calls, [{ op: "file.hold", path: "/a.txt", text: "so", hash: "one", eol: "crlf", bom: true, leaving: false, editor, order }]);
  dropDraft("/a.txt"); await nap(10);
  assert.equal(pc.calls.at(-1).op, "file.drop");
  assert.equal(pc.calls.at(-1).editor, editor);
  assert.ok(pc.calls.at(-1).order > order);
});
test("a window that goes away sends the words at once", async () => {
  const pc = fakePc();
  holdDraft("/b.txt", { text: "words", base: "", hash: "one" });
  flushDrafts("", true);
  assert.deepEqual(pc.calls.map(call => [call.op, call.text, call.leaving]), [["file.hold", "words", true]]);
  dropDraft("/b.txt"); await nap(5);
});
test("one request at a time: the words typed meanwhile follow, and a save waits for both", async () => {
  const pc = fakePc(); let done;
  pc.answers(() => new Promise(resolve => { done = () => resolve({ held: true }); }));
  holdDraft("/c.txt", { text: "one", base: "", hash: "h" }); flushDrafts("/c.txt");
  holdDraft("/c.txt", { text: "two", base: "", hash: "h" }); flushDrafts("/c.txt");
  assert.deepEqual(pc.calls.map(call => call.text), ["one"]);
  done(); await nap(5);
  assert.deepEqual(pc.calls.map(call => call.text), ["one", "two"]);
  let settled = false; const waits = settleDraft("/c.txt").then(() => { settled = true; });
  await nap(5); assert.equal(settled, false);
  done(); await waits;
  pc.answers(async () => ({})); dropDraft("/c.txt"); await nap(5);
});
test("a PC that cannot keep the words says why", async () => {
  const pc = fakePc(); pc.answers(async () => ({ held: false, reason: "secret", message: "No copy of .env" }));
  holdDraft("/.env", { text: "k", base: "", hash: "one" }); flushDrafts(); await nap(5);
  assert.deepEqual(pc.refused, [["/.env", "No copy of .env"]]);
  dropDraft("/.env"); await nap(5);
});
test("after a restart the kept words open with the file, on the version they were typed on", () => {
  fakePc();
  takeKept("/d.txt", { text: "soup and salt", hash: "one" });
  assert.deepEqual(startFrom(at("/d.txt")), { text: "soup and salt", base: "soup", hash: "one", changedSince: false });
  assert.deepEqual(startFrom({ ...at("/d.txt"), text: "stew", hash: "two" }), { text: "soup and salt", base: "stew", hash: "one", changedSince: true });
  takeKept("/d.txt", { text: "older", hash: "one" });
  assert.equal(heldDraft("/d.txt").text, "soup and salt");
  dropDraft("/d.txt");
});
