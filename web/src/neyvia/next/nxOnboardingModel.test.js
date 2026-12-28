import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import { componentView, downloadView, essentialsView, interestsFor, locate, packView, plainMissing, recommend, runtimeHeadline, sceneKey, timeline, speechHere } from "./nxOnboardingModel.js";

const catalog = JSON.parse(readFileSync(new URL("../../../../config/neyvia_onboarding.json", import.meta.url), "utf8"));

test("a tour scene is written again when its words change, not when its clock does", () => {
  const frame = (startedAt, text) => ({ items: [{ id: "i1", kind: "user", data: { text } }], run: { runId: "tour-run", state: "running", startedAt } });
  assert.equal(sceneKey(frame("2026-01-01T10:00:00.001Z", "Hello")), sceneKey(frame("2026-01-01T10:00:00.017Z", "Hello")));
  assert.notEqual(sceneKey(frame("2026-01-01T10:00:00.001Z", "Hello")), sceneKey(frame("2026-01-01T10:00:00.001Z", "Hello there")));
});

test("a tier preselects interests only when none are chosen", () => {
  assert.deepEqual(interestsFor(catalog, { tier: "beginner" }), ["notes", "studying"]);
  assert.deepEqual(interestsFor(catalog, { interests: ["design"], tier: "advanced" }), ["design"]);
  assert.deepEqual(interestsFor(catalog, {}), []);
});

test("recommendations filter the tour but keep its fixed chapters", () => {
  const picked = recommend(catalog, ["studying"]);
  assert.ok(picked.apps.includes("pdf"));
  const ids = picked.chapters.map(row => row.id);
  assert.equal(ids[0], "basics");
  assert.equal(ids.at(-1), "help");
  assert.ok(ids.includes("pdf"));
  assert.ok(!ids.includes("missions"));
});

test("the tour always lasts 60 to 90 seconds and every moment maps to a chapter", () => {
  for (const chosen of [[], ["studying"], catalog.interests.map(row => row.id)]) {
    const plan = timeline(recommend(catalog, chosen).chapters);
    assert.ok(plan.totalMs >= 60000 && plan.totalMs <= 90000, `${chosen.length} interests: ${plan.totalMs}`);
    assert.equal(locate(plan, 0).index, 0);
    assert.equal(locate(plan, plan.totalMs).index, plan.chapters.length - 1);
    const middle = plan.chapters[1];
    assert.equal(locate(plan, middle.start + 1).chapter.id, middle.id);
  }
});

test("download and runtime wording", () => {
  assert.equal(downloadView({ state: "running", doneBytes: 512 * 1024, totalBytes: 1024 * 1024, bytesPerSecond: 262144 }).percent, 50);
  assert.match(downloadView({ state: "running", doneBytes: 0, totalBytes: 1048576, bytesPerSecond: 524288 }).detail, /about 2 s left/);
  assert.equal(downloadView({ state: "failed", error: "x failed its checksum twice" }).detail, "x failed its checksum twice");
  assert.equal(runtimeHeadline({ runtimes: [{ label: "Codex", found: true }] }).title, "You're set to start");
  assert.equal(runtimeHeadline({ runtimes: [{ label: "Codex", found: false }] }).title, "Begin with…");
});

test("a download that stands still or ends says what to do, never the raw error", () => {
  const running = { state: "running", doneBytes: 11, totalBytes: 100 };
  assert.equal(essentialsView(running).still, false);
  assert.equal(essentialsView({ state: "idle", nothingToFetch: true }).state, "done"); // no published parts: nothing to download
  assert.match(essentialsView(running, { still: true }).detail, /Check this PC's internet connection/);
  assert.equal(essentialsView({ ...running, state: "verifying" }, { still: true }).still, false); // checking files needs no connection
  assert.equal(essentialsView({ ...running, state: "failed", error: "<urlopen error [Errno 8] nodename nor servname provided>" }).detail,
    "The download could not be reached. Check this PC's internet connection, then try again.");
  assert.equal(essentialsView({ ...running, state: "failed", error: "x failed its checksum twice" }).detail, "A part did not arrive whole. Try again.");
  assert.equal(essentialsView({ ...running, state: "failed", error: "KeyError: 'x'" }).detail, "The download could not finish. Try again.");
});

test("a pack row offers install only when it can be installed, and shows progress and the receipt line", () => {
  const pack = { id: "pack.x", name: "X", resourceClass: "medium", ready: true, missing: [] };
  assert.equal(packView(pack, undefined).canInstall, true);
  assert.equal(packView({ ...pack, ready: false }, undefined).state, "unavailable");
  assert.equal(packView(pack, { state: "unavailable", missing: ["a", "b"] }).canInstall, false);
  assert.equal(packView(pack, { state: "failed", error: "checksum" }).canInstall, true);
  const busy = packView(pack, { state: "installing", doneBytes: 50, totalBytes: 200 });
  assert.equal(busy.busy, true);
  assert.equal(busy.percent, 25);
  assert.match(packView(pack, { state: "installed", totalBytes: 2048, files: { done: 3, total: 3 } }).detail, /3 files checked · 2 KB/);
});

test("catalog gap notes read as plain words", () => {
  assert.equal(plainMissing("No scoped redistributable runtime payload for tool.pandoc (3.10.1); manifest/source bundle absent."), "Pandoc isn't packaged yet");
  assert.equal(plainMissing("No scoped redistributable runtime payload for tool.docker-engine (x)"), "Docker isn't packaged yet");
  assert.equal(plainMissing("External payloads not included: tool.cosign, tool.wasmtime."), "External payloads not included: Cosign, Wasmtime.");
});

test("an update that keeps the plugin version names the change, not 0.2.0 to 0.2.0", () => {
  const row = { state: "update-available", installedVersion: "0.2.0", bundledVersion: "0.2.0", actions: ["install", "update", "remove"] };
  assert.equal(componentView(row).detail, "Update ready · this build changed its files");
  assert.equal(componentView({ ...row, installedVersion: "0.1.0" }).detail, "Update ready · v0.1.0 to v0.2.0");
  assert.equal(componentView(row).canUpdate, true);
});

test("setup recommends only speech that can really be had", () => {
  assert.equal(speechHere({ state: "current" }, "mac").state, "installed");
  assert.equal(speechHere({ state: "not-installed", actions: ["install"] }, "windows").state, "download");
  const none = speechHere({ state: "not-installed", actions: [] }, "mac");
  assert.equal(none.state, "own");
  assert.match(none.line, /Mac's Dictation/);
  assert.match(speechHere(null, "windows").line, /Windows \+ H/);
});
