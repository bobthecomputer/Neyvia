import { backendBase } from "./nxApi.js";
import { docsCall } from "./nxDocsApi.js";

// The project preview's user side: POST /api/ui/preview {op, args} (src/grant_agent/project_preview.py).
// open/ping/close the dev-server proxy, feel.get/set/reset/restore, locate/ask for point and ask,
// changes (before/after pairs), clips/clip.record/clip.export.

export const previewCall = (op, args) => docsCall("preview", op, args);

function base() {
  return backendBase() || [globalThis.window?.__NEYVIA_UI_SOURCE__, globalThis.window?.__NEYVIA_UI_SERVICE__]
    .find(value => typeof value === "string" && value.startsWith("http")) || "";
}

/** A capture or clip this PC made (GET /api/ui/preview/file). */
export function previewFileUrl(kind, name, project = "", download = false) {
  const query = new URLSearchParams({ kind, name, ...(project ? { project } : {}), ...(download ? { download: "1" } : {}) });
  return `${base()}/api/ui/preview/file?${query}`;
}
