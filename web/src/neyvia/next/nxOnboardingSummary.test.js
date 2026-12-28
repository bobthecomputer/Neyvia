import assert from "node:assert/strict";
import test from "node:test";

import { largeWords, listWords, packWords, setupSummary } from "./nxOnboardingModel.js";

const mod = (id, state, actions = ["install", "update", "remove"]) => ({ id, group: id, title: id, state, actions });
const extra = (id, state) => ({ id, group: "optional", title: id, state, actions: [] });
const pack = (id, name, ready = true, missing = []) => ({ id, name, ready, missing, resourceClass: "medium" });

test("a pack this version can't install says what it waits for, never a count of missing things", () => {
  const words = packWords(pack("pack.ocr-local", "Local OCR", false, ["Provide pinned GLM-OCR model …", "PaddleOCR wheels …"]), { state: "unavailable", missing: ["a", "b"] });
  assert.match(words, /^Not in this version yet\. Neyvia can't download the OCR models/);
  assert.doesNotMatch(words, /missing|Provide|wheel/);
  assert.equal(packWords(pack("pack.unknown", "New", false), { state: "unavailable" }), "Not in this version yet. Neyvia can't download its tools for you yet.");
  assert.equal(packWords(pack("pack.mesh-control-plane", "Mesh", false), { state: "unavailable" }), "Not in this version yet. It runs on a Linux or NAS machine, not on this computer.");
});

test("an installed pack says Installed, without file counts or receipts", () => {
  assert.equal(packWords(pack("pack.p2p-cache", "Cache"), { state: "installed", totalBytes: 2048, files: { total: 3 }, missing: ["Iroh relay …"] }),
    "Installed · 2 KB · more of it comes in later updates");
  assert.equal(packWords(pack("pack.x", "X"), { state: "not-installed" }), "Small download");
});

test("the summary lists what one button installs and names what this version can't install", () => {
  const rows = [mod("claude-mod", "not-installed"), mod("codex-skills", "current"), extra("laya-weights", "not-installed"), extra("dictation", "not-installed"), extra("gamedev-bridges", "check-only")];
  const packs = [pack("pack.nearby-share", "Nearby encrypted send"), pack("pack.b", "Folder sync"), pack("pack.c", "Office, PDF, and translation", false)];
  const statuses = { "pack.nearby-share": { state: "not-installed" }, "pack.b": { state: "installed" }, "pack.c": { state: "unavailable" } };
  const summary = setupSummary({ rows, packs, statuses });
  assert.deepEqual(summary.ready.map(item => item.name), ["Claude Code mod", "Nearby send"]);
  assert.equal(summary.installed, 2);
  assert.deepEqual(summary.unavailable, ["Office"]); // short names, not the catalog's comma lists
  assert.deepEqual(summary.extras, ["the LAYA model", "offline dictation"]);
  assert.equal(setupSummary({ rows: null }).checking, true);
});

test("the size is the real one when known, and large downloads are named before one button installs everything", () => {
  const studio = { ...pack("pack.studio", "Media studio"), resourceClass: "heavy", deliveryScope: "runtime" };
  const ios = { ...pack("pack.ios", "iOS app studio"), resourceClass: "heavy", deliveryScope: "local-components" };
  assert.equal(packWords(studio, { state: "not-installed" }), "Large download");
  assert.equal(packWords(ios, { state: "not-installed" }), "Small download"); // Neyvia's own files, about 100 KB
  assert.equal(packWords(ios, { state: "not-installed", totalBytes: 2048 }), "2 KB");
  const laya = { ...extra("laya-weights", "not-installed"), actions: ["install"] };
  const summary = setupSummary({ rows: [laya], packs: [ios, studio], statuses: { "pack.ios": { state: "not-installed" }, "pack.studio": { state: "not-installed" } } });
  assert.equal(largeWords(summary.ready), "The LAYA model and Media studio are large downloads.");
  assert.equal(largeWords(summary.ready.filter(item => item.id === "pack.ios")), "");
});

test("a mod the PC can't install (its app is missing) is not offered by Install everything", () => {
  const summary = setupSummary({ rows: [mod("claude-mod", "unavailable")], packs: [], statuses: {} });
  assert.deepEqual(summary.ready, []);
});

test("a pack whose install failed stays on Install everything, and one still copying marks the summary busy", () => {
  const packs = [pack("pack.nearby-share", "Nearby encrypted send"), pack("pack.folder-sync", "Peer folder synchronization")];
  const summary = setupSummary({ rows: [], packs, statuses: { "pack.nearby-share": { state: "failed", error: "Disk full" }, "pack.folder-sync": { state: "installing" } } });
  assert.deepEqual(summary.ready.map(item => item.name), ["Nearby send"]);
  assert.equal(summary.working, true);
});

test("lists read as a sentence", () => {
  assert.equal(listWords(["a"]), "a");
  assert.equal(listWords(["a", "b", "c"]), "a, b and c");
});
