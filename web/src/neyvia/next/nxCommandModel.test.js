import assert from "node:assert/strict";
import test from "node:test";

import { understandCommand } from "./nxCommandModel.js";

const first = words => { const { intents } = understandCommand(words, {}); return intents[0]?.payload; };

test("an agent, GitHub or a key provider named in the switcher opens its own connection", () => {
  assert.equal(first("connect github").card, "github");
  assert.equal(first("connect hermes").card, "hermes");
  assert.deepEqual([first("connect openrouter").card, first("connect openrouter").keys], ["key-openrouter", "openrouter"]);
  assert.deepEqual([first("add openai key").card, first("add openai key").keys], ["key-openai", "openai"]);
  assert.deepEqual([first("sign out of mistral").card, first("sign out of mistral").keys], ["key-mistral", null]);
  assert.equal(first("add claude key").card, "key-anthropic");
  assert.equal(first("connect claude").card, "claude-code");
  assert.equal(first("connect openai plan").card, "codex");
  assert.deepEqual([first("connect opencode go").card, first("connect opencode go").keys], ["opencode", "opencode-go"]);
  assert.deepEqual([first("add api key").card, first("add api key").keys], ["api-keys", true]);
});

test("a name two connections share offers both, and dictation runs neither by itself", () => {
  const { intents, confident } = understandCommand("connect gemini", {});
  assert.deepEqual(intents.slice(0, 2).map(row => row.payload.card), ["antigravity", "key-gemini"]);
  assert.equal(confident, false);
});
