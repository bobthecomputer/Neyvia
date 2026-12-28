import assert from "node:assert/strict";
import test from "node:test";

import { effortLabel, filterOptions, modelChoices, parsePickerDraft, startOption, stepOption } from "./nxSlashPickerModel.js";

const pickers = [{ id: "theme", words: ["theme", "style"] }, { id: "model", words: ["model", "models"] }, { id: "access", words: ["access", "permissions"] }];

test("a picker's word, alone or with words after a space, opens that picker", () => {
  assert.deepEqual(parsePickerDraft("/theme", pickers), { picker: pickers[0], query: "" });
  assert.deepEqual(parsePickerDraft("/Style  Night ", pickers), { picker: pickers[0], query: "night" });
  assert.equal(parsePickerDraft("/models sonnet", pickers).picker.id, "model");
  assert.equal(parsePickerDraft("/permissions", pickers).picker.id, "access");
});

test("anything else opens nothing", () => {
  for (const draft of ["", "/", "/the", "theme", "/theme\nis loss", "/compact", "/model\n", "hello /model"]) {
    assert.equal(parsePickerDraft(draft, pickers), null, JSON.stringify(draft));
  }
});

test("typed words keep the choices they name, in order", () => {
  const options = [
    { id: "claude-sonnet-5-5", label: "Sonnet 5.5", note: "Fast and strong" },
    { id: "claude-opus-5-5", label: "Opus 5.5", note: "Deepest" },
    { id: "bypassPermissions", label: "Bypass", note: "Skips every approval", keys: "full danger" },
  ];
  const ids = query => filterOptions(options, query).map(option => option.id);
  assert.deepEqual(ids(""), options.map(option => option.id));
  assert.deepEqual(ids("opus"), ["claude-opus-5-5"]);
  assert.deepEqual(ids("5"), ["claude-sonnet-5-5", "claude-opus-5-5"]);
  assert.deepEqual(ids("danger"), ["bypassPermissions"]);
  assert.deepEqual(ids("sonnet fast"), ["claude-sonnet-5-5"]);
  assert.deepEqual(ids("zzz"), []);
});

test("the row starts on the current choice and wraps when stepping", () => {
  const list = [{ id: "a" }, { id: "b" }, { id: "c" }];
  assert.equal(startOption(list, "b"), "b");
  assert.equal(startOption(list, "z"), "a");
  assert.equal(startOption([], "a"), null);
  assert.equal(stepOption(list, "c", 1), "a");
  assert.equal(stepOption(list, "a", -1), "c");
  assert.equal(stepOption(list, "missing", 1), "b");
  assert.equal(stepOption([], "a", 1), null);
});

test("effort levels read as words", () => {
  assert.equal(effortLabel("xhigh"), "Extra high");
  assert.equal(effortLabel("medium"), "Medium");
  assert.equal(effortLabel("turbo"), "Turbo");
  assert.equal(effortLabel(""), "");
});

test("the /model row names each model's route and the agents that use their own default", () => {
  const models = [
    { id: "neyvia-agent|openai-codex|gpt-6.1-sol", label: "GPT-6.1 Sol", group: "Neyvia Native", provider: "openai-codex" },
    { id: "neyvia-agent|opencode-go|glm-5.3", label: "GLM 5.3", group: "Neyvia Native · OpenCode Go", provider: "opencode-go" },
    { id: "codex|openai-codex|gpt-6.1-sol", label: "GPT-6.1 Sol", group: "Codex CLI", provider: "openai-codex" },
    { id: "claude-code|claude-code|opus", label: "Opus", group: "Claude Code", provider: "claude-code" },
    { id: "hermes|hermes|provider-selected", label: "Configured default model", group: "Hermes", provider: "hermes" },
    { id: "opencode|opencode|provider-selected", label: "Configured default model", group: "OpenCode", provider: "opencode" },
    { id: "neyvia-agent|openai-codex|gpt-6.1-sol-copy", label: "GPT-6.1 Sol", group: "Neyvia Native", provider: "openai-codex" },
    { id: "codex|openai-codex|gpt-5.5", label: "GPT-5.5", group: "Codex CLI", provider: "openai-codex" },
  ];
  const rows = modelChoices(models);
  assert.deepEqual(rows.map(row => `${row.label} | ${row.note}`), [
    "GPT-6.1 Sol | Neyvia · OpenAI",
    "GLM 5.3 | Neyvia · OpenCode Go",
    "GPT-6.1 Sol | Codex CLI",
    "GPT-5.5 | Codex CLI",
    "Opus | Claude Code",
    "Hermes | Its own default model",
    "OpenCode | Its own default model",
  ]);
  assert.equal(new Set(rows.map(row => `${row.label}|${row.note}`)).size, rows.length);
  assert.deepEqual(filterOptions(rows, "codex").map(row => row.id), ["codex|openai-codex|gpt-6.1-sol", "codex|openai-codex|gpt-5.5"]);
  assert.deepEqual(filterOptions(rows, "sol codex").map(row => row.id), ["codex|openai-codex|gpt-6.1-sol"]);
  assert.deepEqual(filterOptions(rows, "hermes").map(row => row.id), ["hermes|hermes|provider-selected"]);
});

test("a plain model list (one agent) keeps its names and descriptions", () => {
  const rows = modelChoices([{ id: "gpt-5.6", label: "GPT-5.6", description: "Default for Codex" }, { id: "gpt-5.6-mini", label: "GPT-5.6 mini" }]);
  assert.deepEqual(rows, [
    { id: "gpt-5.6", label: "GPT-5.6", note: "Default for Codex", keys: " gpt-5.6", hideId: true },
    { id: "gpt-5.6-mini", label: "GPT-5.6 mini", note: "", keys: " gpt-5.6-mini", hideId: true },
  ]);
});