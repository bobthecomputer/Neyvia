// Screens that open from a click (every pane, the panel beside the chat, Files, PDF, Browser) are split out of the first
// download. Fetched only on that click, each one waited behind the service's slow answers on a busy PC. Once Home has
// painted and the browser is idle, their code is fetched here one file at a time, so a later click draws in its own frame.
// Phones fetch only the Activity tab: their data plan pays for every byte.
import { PRELOAD_PANES } from "./NxPanes.jsx";

const DESKTOP = [
  ...PRELOAD_PANES.map(pane => pane.preload),
  () => import("./NxConnections.jsx"),
  () => import("./NxFilesApp.jsx"),
  () => import("./NxBrowser.jsx"),
  () => import("./NxPdfApp.jsx"),
  () => import("./NxRuntime.jsx"),
  () => import("./NxLook.jsx"),
  () => import("./NxMemoryPanel.jsx"),
  () => import("./NxNotesApp.jsx"),
];
const PHONE = [PRELOAD_PANES[0].preload];

let started = false;

const idle = () => new Promise(resolve => {
  if (typeof globalThis.requestIdleCallback === "function") globalThis.requestIdleCallback(() => resolve(), { timeout: 4000 });
  else setTimeout(resolve, 400);
});

export function preloadScreens({ phone = false, after = 2500, first = [] } = {}) {
  if (started || globalThis.navigator?.connection?.saveData) return;
  started = true;
  setTimeout(async () => {
    for (const load of phone ? PHONE : [...first, ...DESKTOP]) {
      await idle();
      try { await load(); } catch { /* the click will try again and show its own error */ }
    }
  }, after);
}
