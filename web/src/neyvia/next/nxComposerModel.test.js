import assert from "node:assert/strict";
import test from "node:test";

import {
  MAX_IMAGES, MAX_IMAGE_CHARS, admitImages, argumentSkeleton, attachToDraft, base64Chars, boxQuestion, createDraftStore, filterTools, imageBlocker, parseArguments, planImageReads, sendIdentity,
  protectAttachmentDrafts, stripDataUrl, toolMutates, toolScope,
} from "./nxComposerModel.js";

const png = (name, size = 10) => ({ mime: "image/png", name, data: "A".repeat(size) });

test("manual and automatic reload protect attachments in every chat until the last one goes", () => {
  const images = createDraftStore(), files = createDraftStore();
  const listeners = new Map();
  const target = {
    addEventListener: (type, fn) => listeners.set(type, fn),
    removeEventListener: (type, fn) => { if (listeners.get(type) === fn) listeners.delete(type); },
  };
  const blocked = type => {
    const event = { preventDefault() { this.blocked = true; } };
    listeners.get(type)?.(event);
    return event.blocked === true;
  };
  const dispose = protectAttachmentDrafts(target, [images, files]);
  assert.equal(listeners.size, 0);
  images.update("first", [png("plan.png")]);
  assert.equal(blocked("beforeunload"), true);
  files.update("second", [{ name: "notes.txt" }]);
  images.update("first", []);
  assert.equal(blocked("neyvia-before-reload"), true);
  assert.equal(blocked("beforeunload"), true);
  files.update("second", []);
  assert.equal(listeners.size, 0);
  dispose();
  images.update("other", [png("more.png")]);
  assert.equal(listeners.size, 0);
});

test("images keep base64 only, and over-limit images are refused with a reason", () => {
  assert.equal(stripDataUrl("data:image/png;base64,QUJD"), "QUJD");
  const six = Array.from({ length: MAX_IMAGES }, (_, index) => png(`p${index}`));
  const { accepted, refused } = admitImages(six.slice(0, 5), [png("a"), png("b")]);
  assert.equal(accepted.length, 1);
  assert.match(refused[0], /At most 6/);
  assert.match(admitImages([], [{ mime: "application/pdf", name: "x.pdf", data: "A" }]).refused[0], /isn't a PNG/);
  assert.match(admitImages([], [png("big", MAX_IMAGE_CHARS + 1)]).refused[0], /larger than about 9 MB/);
  const half = MAX_IMAGE_CHARS - 1;
  assert.match(admitImages([png("x", half), png("y", half)], [png("z", half)]).refused[0], /together/);
});

test("images are allowed on both Claude routes and refused where the app or model can't take them", () => {
  const transports = [{ id: "print", label: "Agent SDK credit", available: true }, { id: "terminal", label: "Plan limits" }];
  assert.equal(imageBlocker({ app: "claude-code", appName: "Claude Code", capabilities: { images: true }, transport: "terminal", transports }), null);
  assert.equal(imageBlocker({ app: "claude-code", capabilities: { images: true }, transport: "print", transports }), null);
  assert.equal(imageBlocker({ app: "codex", capabilities: { images: true } }), null);
  assert.match(imageBlocker({ app: "opencode", appName: "OpenCode", capabilities: {} }).reason, /OpenCode/);
  assert.match(imageBlocker({ app: "codex", capabilities: { images: true }, model: { id: "m", label: "Text model", images: false } }).reason, /Text model/);
});

test("an exact retry keeps its identity; changed options or images do not", () => {
  const base = { model: "gpt-5.6", effort: "high", permission_mode: null, transport: null };
  const a = sendIdentity("s1", "hi", { ...base, images: [png("a")] });
  assert.equal(a, sendIdentity("s1", "hi", { transport: null, permission_mode: null, effort: "high", model: "gpt-5.6", images: [png("a")] }));
  assert.notEqual(a, sendIdentity("s1", "hi", { ...base, effort: "low", images: [png("a")] }));
  assert.notEqual(a, sendIdentity("s1", "hi", { ...base, images: [{ ...png("a"), data: "B".repeat(10) }] }));
  assert.notEqual(a, sendIdentity("s1", "hi", base));
  assert.ok(sendIdentity("s1", "", { images: [png("a", 1_000_000)] }).length < 400, "image bytes are digested, not kept");
});

test("tool helpers: mutation, skeleton, arguments, filter and honest scope", () => {
  assert.equal(toolMutates({ mutability_class: "read" }), false);
  assert.equal(toolMutates({ mutability_class: "none" }), true);
  assert.equal(argumentSkeleton({ properties: { path: { type: "string" }, n: { type: "integer" } }, required: ["path"] }), '{\n  "path": ""\n}');
  assert.deepEqual(parseArguments("").value, {});
  assert.match(parseArguments("[1]").error, /JSON object/);
  assert.match(parseArguments("{").error, /valid JSON/);
  const rows = [{ name: "b.read", available: false }, { name: "a.read", available: true }, { name: "web.fetch", available: true }];
  assert.deepEqual(filterTools(rows, "read").map(row => row.name), ["a.read", "b.read"]);
  assert.equal(toolScope({ tool: "workspace.read", cwd: "C:\\p" }).root, "C:\\p");
  assert.equal(toolScope({ tool: "neyvia.project.create", cwd: "C:\\p" }).root, null);
  assert.match(toolScope({ tool: "workspace.read", cwd: "C:\\p", desktop: true }).label, /state folder/);
  assert.match(toolScope({ tool: "workspace.read", cwd: "" }).label, /no folder/);
});

test("metadata gate: unsupported, oversized and over-count files are refused before any read", () => {
  const file = (name, size, type = "image/png") => ({ name, size, type });
  const nineMb = 9 * 1024 * 1024;
  assert.equal(base64Chars(3), 4);
  assert.equal(base64Chars(4), 8);
  const { read, refused } = planImageReads([], [file("a.pdf", 10, "application/pdf"), file("huge.png", 500 * 1024 * 1024), file("ok.png", 10)]);
  assert.deepEqual(read.map(entry => entry.name), ["ok.png"]);
  assert.match(refused.join(" "), /a\.pdf isn't a PNG/);
  assert.match(refused.join(" "), /huge\.png is larger/);
  assert.equal(planImageReads(Array.from({ length: MAX_IMAGES }, (_, i) => png(`p${i}`)), [file("x.png", 1)]).read.length, 0);
  const combined = planImageReads([], [file("a.png", nineMb), file("b.png", nineMb), file("c.png", nineMb)]);
  assert.deepEqual(combined.read.map(entry => entry.name), ["a.png", "b.png"]);
  assert.match(combined.refused[0], /together/);
});

test("attachToDraft reads only admitted files and still checks the real bytes", async () => {
  const store = createDraftStore();
  const seen = [];
  const read = async files => { seen.push(...files.map(entry => entry.name)); return files.map(entry => ({ id: entry.name, mime: entry.type, name: entry.name, data: "A".repeat(entry.real ?? 8) })); };
  const notice = await attachToDraft(store, "s1", [{ name: "x.txt", size: 5, type: "text/plain" }, { name: "liar.png", size: 3, real: MAX_IMAGE_CHARS + 1, type: "image/png" }], read);
  assert.deepEqual(seen, ["liar.png"], "the unsupported file was never read");
  assert.equal(store.get("s1").length, 0);
  assert.match(notice, /x\.txt isn't/);
  assert.match(notice, /liar\.png is larger/);
});

test("a slow read lands in the chat it came from, and sending clears only that chat", async () => {
  const store = createDraftStore();
  assert.equal(store.hasDrafts(), false);
  let finish;
  const slow = files => new Promise(resolve => { finish = () => resolve(files.map(entry => ({ id: entry.name, mime: entry.type, name: entry.name, data: "AAAA" }))); });
  const pending = attachToDraft(store, "chat-a", [{ name: "a.png", size: 3, type: "image/png" }], slow);
  store.update("chat-b", [png("b")]);  // the person switched to chat B and attached there
  assert.equal(store.hasDrafts(), true);
  finish();
  assert.equal(await pending, "");
  assert.deepEqual(store.get("chat-a").map(image => image.name), ["a.png"]);
  assert.deepEqual(store.get("chat-b").map(image => image.name), ["b"]);
  const sent = new Set(store.get("chat-a").map(image => image.id));
  store.update("chat-a", current => [...current, { ...png("added-later"), id: "later" }]);
  store.update("chat-a", current => current.filter(image => !sent.has(image.id)));
  assert.deepEqual(store.get("chat-a").map(image => image.name), ["added-later"]);
  assert.deepEqual(store.get("chat-b").map(image => image.name), ["b"]);
  assert.equal(store.get("none"), store.get("other"), "empty drafts share one value for useSyncExternalStore");
});

test("the message box answers one open question, never an approval, a secret or several at once", () => {
  const one = { requestId: "q1", kind: "question", questions: [{ id: "name", question: "Which name?" }] };
  assert.equal(boxQuestion(one).id, "name");
  assert.equal(boxQuestion({ ...one, kind: "approval" }), null);
  assert.equal(boxQuestion({ ...one, questions: [{ id: "key", isSecret: true }] }), null);
  assert.equal(boxQuestion({ ...one, questions: [{ id: "a" }, { id: "b" }] }), null);
  assert.equal(boxQuestion(null), null);
});
