import assert from "node:assert/strict";
import test from "node:test";

function storage() {
  const rows = new Map();
  return { get length() { return rows.size; }, key: at => [...rows.keys()][at] ?? null, getItem: key => rows.get(key) ?? null, setItem: (key, value) => rows.set(key, String(value)), removeItem: key => rows.delete(key) };
}
globalThis.localStorage = storage();
globalThis.sessionStorage = storage();
const { dropPage, dropWords, fileKey, heldFiles, heldPages, heldWords, holdWords, tickTask } = await import("./nxNotesModel.js");
const NOTE = { path: "Boat.md", file: "C:\\Notes\\Boat.md", modified: "17" };

test("words stay until the PC has exactly those words", () => {
  holdWords(NOTE, "new oars", null, 1000);
  assert.deepEqual([heldWords(NOTE, 1000).body, heldWords(NOTE, 1000).modified], ["new oars", "17"]);
  assert.ok(heldFiles().has(fileKey("C:/Notes/Boat.md")));
  dropWords(NOTE, "older words");
  assert.equal(heldWords(NOTE, 1000).body, "new oars");
  dropWords(NOTE, "new oars");
  assert.equal(heldWords(NOTE, 1000), null);
});

test("words on their way are remembered, so a save that landed is not somebody else's change", () => {
  holdWords(NOTE, "new oars and rope", "new oars");
  assert.equal(heldWords(NOTE).sent, "new oars");
  holdWords(NOTE, "new oars", "new oars");
  assert.equal(heldWords(NOTE).sent, undefined);
  dropWords(NOTE);
});

test("a note being typed in another window is left to that window, and is offered once it was left behind", () => {
  localStorage.setItem(`nx.notes.unsaved.${fileKey(NOTE.file)}`, JSON.stringify({ body: "theirs", modified: "17", at: 10_000, by: "other" }));
  assert.equal(heldWords(NOTE, 11_000), null);
  dropWords(NOTE);
  assert.equal(heldWords(NOTE, 60_000).body, "theirs");
  localStorage.removeItem(`nx.notes.unsaved.${fileKey(NOTE.file)}`);
});

test("a new page that never became a file is found again, an empty or forgotten one is not", () => {
  const day = 24 * 3600 * 1000;
  holdWords({ id: "a" }, "Ask Imke about the heaters", null, 40 * day);
  holdWords({ id: "b" }, "  ", null, 40 * day);
  holdWords({ id: "c" }, "old", null, 1 * day);
  assert.deepEqual(heldPages(41 * day).map(page => page.id), ["a"]);
  assert.equal(heldPages(41 * day).length, 1);
  dropPage("a");
  assert.equal(heldPages(41 * day).length, 0);
});

test("storage that refuses never throws", () => {
  const kept = globalThis.localStorage;
  globalThis.localStorage = { get length() { throw new Error("no"); }, getItem() { throw new Error("no"); }, setItem() { throw new Error("no"); }, removeItem() { throw new Error("no"); } };
  holdWords(NOTE, "x"); dropWords(NOTE);
  assert.deepEqual([heldWords(NOTE), heldPages(), heldFiles().size], [null, [], 0]);
  globalThis.localStorage = kept;
});

test("a box ticks the task that is drawn as that box", () => {
  assert.equal(tickTask("- [ ] \n- [ ] Call Wren", 0), "- [ ] \n- [x] Call Wren");
  assert.equal(tickTask("- [x] Call Wren\r\n1. [ ] Buy rope\r\n", 0), "- [ ] Call Wren\r\n1. [ ] Buy rope\r\n");
  assert.equal(tickTask("```\n- [ ] sample\n```\n> - [ ] Quoted\n- [ ] Real", 1), "```\n- [ ] sample\n```\n> - [ ] Quoted\n- [x] Real");
});
