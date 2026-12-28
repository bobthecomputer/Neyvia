import assert from "node:assert/strict";
import test from "node:test";

import { modelIdentity } from "./modelNames.js";
import { loadProviderOptions } from "./next/nxProviderOptions.js";

test("a model's id is a second line only when its name does not say it already", () => {
  const read = (provider, row) => { const { label, detail, code } = modelIdentity(provider, row); return [label, detail, code]; };
  assert.deepEqual(read("codex", { id: "gpt-6.1-sol", label: "GPT-6.1 Sol" }), ["GPT-6.1 Sol", "", "gpt-6.1-sol"]);
  assert.deepEqual(read("claude-code", { id: "opus", label: "Opus" }), ["Claude Opus", "", "opus"]);
  assert.deepEqual(read("claude-code", { id: "opus", label: "Opus", resolvedModel: "claude-opus-5-6-20261001" }), ["Claude Opus 5.6", "", "opus \u2192 claude-opus-5-6-20261001"]);
  assert.deepEqual(read("claude-code", { id: "sonnet", label: "Sonnet", resolvedModel: "gateway/fast-one" }), ["gateway/fast-one", "", "sonnet \u2192 gateway/fast-one"]);
  assert.deepEqual(read("codex", { id: "team-tuned-7", label: "Reviewer" }), ["Reviewer", "team-tuned-7", "team-tuned-7"]);
});

test("two models with one name keep the id that tells them apart", async () => {
  const rows = [{ id: "default", label: "Default", resolvedModel: "claude-opus-5-6" }, { id: "opus", label: "Opus", resolvedModel: "claude-opus-5-6" }, { id: "haiku", label: "Haiku", resolvedModel: "claude-haiku-4-5" }];
  const { models } = await loadProviderOptions("claude-code", "same-name", async () => ({ models: rows }));
  assert.deepEqual(models.map(row => row.modelDetail), ["default \u2192 claude-opus-5-6", "opus \u2192 claude-opus-5-6", ""]);
});
