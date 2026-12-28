// An open chat should see new provider choices without changing the model saved for that chat.
// The adapters cache their model lists for five minutes. Share one refresh per app and chat.
import { modelIdentity } from "../modelNames.js";

// Neyvia's own access modes in plain words. Codex, Claude Code and the others keep the names their makers gave.
const ACCESS_WORDS = {
  "read-only": ["Read only", "Answers without changing files or running commands."],
  workspace: ["Can change files", "Changes files in this chat's folder. Does not run commands."],
  "full-access": ["Full access", "Runs commands and changes files anywhere on this PC, without asking first."],
};
const plainModes = modes => modes.map(mode => (ACCESS_WORDS[mode?.id] ? { ...mode, label: ACCESS_WORDS[mode.id][0], description: ACCESS_WORDS[mode.id][1] } : mode));

function namedOptions(app, given) {
  const modes = Array.isArray(given?.permissionModes) ? given.permissionModes.filter(mode => mode?.id !== "danger-mode") : null;
  const options = modes ? { ...given, permissionModes: app === "neyvia" ? plainModes(modes) : modes } : given;
  if (!Array.isArray(options?.models)) return options;
  const models = options.models.map(row => {
    const provider = row?.provider || app;
    if (!row?.id || (!row.label && !row.resolvedModel) || !["codex", "openai-codex", "claude-code"].includes(provider)) return row;
    const { label, detail, code } = modelIdentity(provider, row);
    return { ...row, label, modelDetail: detail, modelCode: code };
  });
  // Two names that look the same in one group ("default" and "opus" can be one model) keep the code that tells them apart.
  const place = row => `${String(row?.id || "").split("|").slice(0, -1).join("|")} ${row?.label}`;
  const times = new Map();
  for (const row of models) times.set(place(row), (times.get(place(row)) || 0) + 1);
  return { ...options, models: models.map(row => row?.modelCode && !row.modelDetail && times.get(place(row)) > 1 ? { ...row, modelDetail: row.modelCode } : row) };
}

export const MODEL_RECHECK_MS = 5 * 60 * 1000;
const RETRY_MS = [1500, 3000, 6000, 12000];
const entries = new Map();

function entryFor(app, sessionId) {
  const key = `${app}:${sessionId || ""}`;
  if (!entries.has(key)) entries.set(key, { app, value: null, due: 0, request: null, watchers: new Set() });
  return entries.get(key);
}

export function cachedProviderOptions(app, sessionId) {
  return entryFor(app, sessionId).value;
}

export function expireProviderOptions(apps, forget = false) {
  for (const entry of entries.values()) {
    if (!apps.includes(entry.app)) continue;
    entry.due = 0;
    entry.request = null; // a reply started before the sign-in or upgrade cannot replace the next one
    if (forget) entry.value = null;
    for (const wake of entry.watchers) wake();
  }
}

export function loadProviderOptions(app, sessionId, read) {
  const entry = entryFor(app, sessionId);
  if (entry.request) return entry.request;
  if (Date.now() < entry.due) return Promise.resolve(entry.value);
  const request = read(app, sessionId).then(response => {
    if (entry.request !== request) return entry.value;
    const result = namedOptions(app, response);
    const models = result?.models;
    const incomplete = result?.errors?.models || result?.modelsComplete === false ||
      !Array.isArray(models) || models.some(row => !row?.id) ||
      (!models.length && !result.modelsComplete && entry.value?.models?.length);
    // Keep permission modes, sign-in state and other sections independent of catalog failures.
    entry.value = incomplete
      ? { ...result, models: entry.value?.models || (result?.errors?.models && Array.isArray(models) ? models : []), unavailable: true }
      : result;
    entry.due = Date.now() + (result?.integrationsPending ? 3000 : incomplete ? 30000 : MODEL_RECHECK_MS);
    return entry.value;
  }).finally(() => { if (entry.request === request) entry.request = null; });
  entry.request = request;
  return request;
}

export function watchProviderOptions(app, sessionId, read, update) {
  const entry = entryFor(app, sessionId);
  // Both catalogs include models from the current Google sign-in.
  if (app === "antigravity" || app === "neyvia") entry.due = 0;
  let generation = 0;
  let timer;
  const attempt = async (tries = 0) => {
    clearTimeout(timer);
    const turn = ++generation;
    if (document.hidden && entry.value) return;
    try {
      const options = await loadProviderOptions(app, sessionId, read);
      if (turn !== generation) return;
      update(options);
      timer = setTimeout(wake, Math.max(1, entry.due - Date.now()));
    } catch (failure) {
      if (turn !== generation) return;
      if (!entry.value && tries < RETRY_MS.length) {
        timer = setTimeout(() => attempt(tries + 1), RETRY_MS[tries]);
        return;
      }
      if (!entry.value) update({ models: [], permissionModes: [], unavailable: true, error: failure?.message || "" });
      timer = setTimeout(wake, 30000);
    }
  };
  const wake = () => { if (!document.hidden) void attempt(); };
  entry.watchers.add(wake);
  document.addEventListener("visibilitychange", wake);
  window.addEventListener("focus", wake);
  update(entry.value);
  void attempt();
  return () => {
    generation++;
    clearTimeout(timer);
    entry.watchers.delete(wake);
    document.removeEventListener("visibilitychange", wake);
    window.removeEventListener("focus", wake);
  };
}
