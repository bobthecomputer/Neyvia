// Private words stay in this window. Saved memories can share one project
// across a repo's worktrees, but a draft belongs to the folder being edited.
export function memoryProject(scope, host = "") {
  return scope?.user && scope?.projectId
    ? JSON.stringify([host, scope.user, scope.projectId, scope.project || ""]) : null;
}

export function createMemoryDrafts() {
  const projects = new Map(), requests = new WeakMap(), listeners = new Set();
  const changed = () => listeners.forEach(fn => fn());
  return {
    hasDrafts: () => projects.size > 0,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    get(key, id) { return projects.get(key)?.get(id || "") || null; },
    latest(key) {
      const entries = projects.get(key);
      return entries ? Array.from(entries.values()).at(-1) : null;
    },
    keep(key, draft) {
      if (!key || !draft) return;
      const entries = projects.get(key) || new Map();
      const id = draft.id || "";
      entries.delete(id);
      entries.set(id, draft);
      projects.set(key, entries);
      changed();
    },
    clear(key, draft) {
      const entries = projects.get(key);
      const id = draft?.id || "";
      // Another editor may have written since this save began.
      if (!draft || entries?.get(id) !== draft) return;
      entries.delete(id);
      if (!entries.size) projects.delete(key);
      changed();
    },
    request(draft) {
      if (!requests.has(draft)) requests.set(draft, crypto.randomUUID());
      return requests.get(draft);
    },
  };
}

export const memoryDrafts = createMemoryDrafts();
