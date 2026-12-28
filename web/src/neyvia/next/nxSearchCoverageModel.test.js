import test from "node:test";
import assert from "node:assert/strict";
import { searchCoverageView, searchSpoken } from "./nxSearchCoverageModel.js";

const read = { ready: 3, pending: 0, limited: 0, failed: 0, unavailable: 0 };
const none = { ...read, ready: 0 };
const sources = [{ app: "neyvia", available: true }, { app: "hermes", available: false, state: "missing" }, { app: "codex", available: false, state: "error" }];

test("an agent that is not on this PC never makes a search incomplete", () => {
  const view = searchCoverageView({ complete: false, mode: "message-words-prefix", pending: 0, providers: { neyvia: read, hermes: none }, unavailableSources: ["hermes"] }, sources);
  assert.deepEqual(view, { state: "done", head: "Search tips", rows: [] });
});

test("an agent that did not answer is named, in plain words", () => {
  const view = searchCoverageView({ mode: "message-words-prefix", pending: 0, providers: { neyvia: { ...read, failed: 1 }, codex: none }, unavailableSources: ["codex", "hermes"] }, sources);
  assert.equal(view.state, "partial");
  assert.deepEqual(view.rows, [{ app: "neyvia", name: "Neyvia", text: "1 chat not searched" }, { app: "codex", name: "Codex", text: "did not answer" }]);
});

test("a search still reading says so, and long chats read in part are not called a failure", () => {
  assert.equal(searchCoverageView(null).state, "pending");
  assert.equal(searchCoverageView({ pending: 2, providers: { neyvia: { ...read, pending: 2 } } }).rows[0].text, "2 chats still to search");
  assert.equal(searchCoverageView({ pending: 0, limited: 1, providers: { neyvia: { ...read, limited: 1 } } }).state, "cut");
});

test("a screen reader hears the count once the search has settled", () => {
  assert.equal(searchSpoken(7, "done"), "7 chats found.");
  assert.equal(searchSpoken(1, "pending"), "1 chat found so far.");
  assert.equal(searchSpoken(0, "done"), "No chats match.");
  assert.equal(searchSpoken(0, "partial"), "No chats match. Some messages were not searched.");
  assert.equal(searchSpoken(0, "done", true), "No matches in loaded chats.");
});
