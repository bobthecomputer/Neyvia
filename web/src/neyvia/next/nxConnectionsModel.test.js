import assert from "node:assert/strict";
import test from "node:test";

import { buttonName, connectionHeadline, connectionTone, groupSignins, keyWord, needsGoogleSetup, orderKeyCards, signoutOffer } from "./nxConnectionsModel.js";
import { versionWords } from "./nxOnboardingModel.js";

const key = (provider, state, extra = {}) => ({ id: `key-${provider}`, kind: "key", provider, state, paste: true, ...extra });

test("Claude and the Google subscription stay visible beside an existing Codex connection", () => {
  const cards = ["opencode", "claude-code", "antigravity", "cursor"].map(id => ({ id }));
  const { visible, others } = groupSignins(cards);
  assert.deepEqual(visible.map(card => card.id), ["claude-code", "antigravity"]);
  assert.deepEqual(others.map(card => card.id), ["opencode", "cursor"]);
});

test("Gemini API sign-in waits for a client, independently of the subscription and other providers", () => {
  const gemini = key("gemini", "not-installed");
  assert.equal(needsGoogleSetup(gemini), true);
  assert.equal(needsGoogleSetup({ ...gemini, google: { setup: { ready: false, found: "" } } }), true);
  assert.equal(needsGoogleSetup({ ...gemini, google: { setup: { found: "desktop.json" } } }), false);
  assert.equal(needsGoogleSetup({ ...gemini, google: { setup: { ready: true } } }), false);
  for (const id of ["antigravity", "key-openrouter", "claude-code"]) assert.equal(needsGoogleSetup({ id }), false);
});

test("provider keys list what works first, then what is there, then what needs a fix, then the rest by popularity", () => {
  const cards = [
    key("cerebras", "not-installed"), key("minimax", "configured", { sources: [{ id: "opencode", label: "OpenCode's own store", used: false }] }),
    key("deepseek", "connected"), key("anthropic", "not-installed"), key("opencode-go", "needs-signin", { check: { verdict: "expired" } }),
    key("openai", "configured", { sources: [{ id: "opencode", label: "OpenCode's own store", used: false }] }), key("openrouter", "connected"),
    key("gemini", "not-installed"), key("someday", "not-installed"),
  ];
  assert.deepEqual(orderKeyCards(cards).map(card => card.provider),
    ["openrouter", "deepseek", "openai", "minimax", "opencode-go", "anthropic", "gemini", "cerebras", "someday"]);
});

test("a key kept by another app names that app instead of saying it was not checked", () => {
  assert.equal(keyWord(key("openai", "configured", { sources: [{ id: "opencode", label: "OpenCode's own store", used: false }] })), "In OpenCode");
  assert.equal(keyWord(key("minimax", "configured", { sources: [{ id: "minimax-signin", label: "MiniMax sign-in", used: false }] })), "In MiniMax");
  assert.equal(keyWord(key("openai", "configured", { check: { verdict: "unknown" } })), "Not checked just now");
});

test("a row's button is called what it connects, and only when its words do not say so already", () => {
  assert.equal(buttonName("Connect", "Claude Code"), "Connect Claude Code");
  assert.equal(buttonName("Add key", "OpenAI"), "Add key for OpenAI");
  assert.equal(buttonName("Check again", "Hermes"), "Check again for Hermes");
  assert.equal(buttonName("Get Hermes", "Hermes"), undefined);
});

test("a key row nobody has looked at points to the button it has", () => {
  const row = extra => ({ id: "key-openai", kind: "pending", state: "unchecked", why: "Press Connect and Neyvia takes it from there.", ...extra });
  assert.equal(connectionHeadline(row(), null, false, false).why, "Press Add key. Neyvia first looks for one on this PC, then you can paste yours.");
  assert.match(connectionHeadline(row({ id: "key-openrouter", fix: { kind: "provider" } }), null, false, false).why, /sign in or paste yours\.$/);
  assert.equal(connectionHeadline(row({ id: "hermes", why: "Its card links to the official page." }), null, false, false).why, "Its card links to the official page.");
});

test("a signed-in agent app says so in plain words and offers the test", () => {
  const card = { id: "claude-code", kind: "harness", state: "connected", provable: true, why: "`claude auth status` confirmed login." };
  const headline = connectionHeadline(card, null, false, false);
  assert.equal(headline.state, "Signed in");
  assert.match(headline.why, /^Signed in on this PC\. Press Test it to send one tiny real message/);
  assert.doesNotMatch(headline.why, /`|identity unknown/);
});

test("a sign-in the person stopped leaves nothing on the row, one that failed does", () => {
  const card = state => ({ id: "github", kind: "harness", state: "needs-signin", why: "Not signed in to GitHub.", signin: { state } });
  assert.deepEqual(connectionHeadline(card("cancelled"), null, false, false), { state: "Not connected", why: "Not signed in to GitHub." });
  assert.equal(connectionTone(card("cancelled"), false, false), connectionTone({ ...card(), signin: null }, false, false));
  assert.equal(connectionHeadline(card("failed"), null, false, false).state, "Sign-in needs another try");
  assert.equal(connectionTone(card("failed"), false, false), "red");
});

test("what signing out does reads as a sentence", () => {
  const explain = "Neyvia runs Kimi's own sign-out (kimi logout) on this PC, then Kimi here needs Sign in again. Your Kimi account stays as it is.";
  assert.match(signoutOffer({ state: "connected", signout: { kind: "hidden", explain } }).explain, /then Kimi here needs a new sign-in\. Your/);
});

test("versions read as versions: hashes are dropped and a list of skills becomes its count", () => {
  assert.equal(versionWords("0.2.0"), "v0.2.0");
  assert.equal(versionWords("659fe98a6c0c"), "");
  assert.equal(versionWords("041427244c98, 71044a93ec44, 80363583d510", "3 skills"), "3 skills");
  assert.equal(versionWords("041427244c98, 71044a93ec44"), "2 parts");
  assert.equal(versionWords("blender 1.0.0, godot 1.0.0"), "blender 1.0.0, godot 1.0.0");
  assert.equal(versionWords(""), "");
});
