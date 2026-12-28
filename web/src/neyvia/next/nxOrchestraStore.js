import { useSyncExternalStore } from "react";

import { local } from "./nxPrimitives.jsx";

// Where the orchestration document is asked for, from anywhere (launcher,
// sidebar More, Builder, a bus pane.show of "mission", the Autopilot panel):
// the shell opens it beside the chat on screen. A target is "" (this chat's
// document), "new", "new:<folder>", "mission:<id>", "autopilot:<runId>" or
// "conductor:<jobId>". Documents are kept per chat in this browser until they
// are saved as a mission on the PC, which then carries the whole document.

let state = { request: null };
const listeners = new Set();
let seq = 0;

export function openOrchestra(target = "") {
  state = { request: { target: String(target || ""), seq: ++seq } };
  for (const listener of listeners) listener();
}

export function useOrchestraRequest() {
  return useSyncExternalStore(
    listener => { listeners.add(listener); return () => listeners.delete(listener); },
    () => state.request,
    () => null,
  );
}

const docKey = scope => `orch.doc.${scope || "workspace"}`;
export const loadDoc = scope => local.get(docKey(scope), null);
export const storeDoc = (scope, doc) => local.set(docKey(scope), doc);
export const isOpenFor = scope => Boolean(local.get(`orch.open.${scope || "workspace"}`, false));
export const rememberOpen = (scope, open) => local.set(`orch.open.${scope || "workspace"}`, open || null);
