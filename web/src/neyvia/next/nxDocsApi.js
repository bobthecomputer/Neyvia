import { backendBase, plainFailure } from "./nxApi.js";
import { addToNewDraft, withNewWords } from "./nxNewDraft.js";

// The Notes and Files apps' user side. Both call the same backend functions as the
// bot side (neyvia.notes.* / neyvia.files.*) through POST /api/ui/notes and
// /api/ui/files, so Paul and a model always see the same folders.

function base() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

const KEEPALIVE_BYTES = 60000; // a browser refuses more than about 64 KB on the way out

/** `leaving`: the page is going away, so the request must outlive it. */
export async function docsCall(app, op, args = {}, { leaving = false } = {}) {
  let response;
  const body = JSON.stringify({ op, args });
  try {
    response = await fetch(`${base()}/api/ui/${app}`, {
      method: "POST", credentials: "include", headers: { "Content-Type": "application/json" }, body,
      ...(leaving && new TextEncoder().encode(body).length < KEEPALIVE_BYTES ? { keepalive: true } : {}),
    });
  } catch {
    throw new Error("The PC service can't be reached.");
  }
  const result = await response.json().catch(() => ({}));
  if (!response.ok || result?.ok === false) {
    throw Object.assign(new Error(result?.error || plainFailure(response.status)), { status: response.status, data: result?.data ?? null });
  }
  return result?.data ?? result;
}

export const notesCall = (op, args, options) => docsCall("notes", op, args, options);
export const filesCall = (op, args) => docsCall("files", op, args);
// Other PCs (cross-pc): the same functions as neyvia.devices.* (POST /api/ui/devices).
export const devicesCall = (op, args) => docsCall("devices", op, args);

/** Quick look bytes (images and PDFs) for a path on a paired PC, fetched through this PC. */
export function deviceRawUrl(device, path) {
  return `${base()}/api/ui/devices/raw?device=${encodeURIComponent(device)}&path=${encodeURIComponent(path)}`;
}

/** Quick look bytes (images and PDFs) for a path inside the Files places. */
export function rawUrl(path, absolute = false) {
  const url = `${base()}/api/ui/files/raw?path=${encodeURIComponent(path)}`;
  return absolute ? new URL(url, globalThis.location?.href).href : url;
}

export function formatSize(bytes) {
  if (bytes == null) return "";
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) { value /= 1024; unit += 1; }
  return `${value >= 10 ? Math.round(value) : value.toFixed(1)} ${units[unit]}`;
}

export const parentOf = path => {
  const trimmed = String(path || "").replace(/[\\/]+$/, "");
  const at = Math.max(trimmed.lastIndexOf("\\"), trimmed.lastIndexOf("/"));
  return at > 0 ? trimmed.slice(0, at + (at === 2 && trimmed[1] === ":" ? 1 : 0)) : trimmed;
};
export const joinPath = (folder, name) => `${String(folder).replace(/[\\/]+$/, "")}${folder.includes("/") && !folder.includes("\\") ? "/" : "\\"}${name}`;
export const nameOf = path => String(path || "").replace(/[\\/]+$/, "").split(/[\\/]/).pop();

let lastRequest = ""; // the last whole request a button wrote into an open chat's box

/** Put text in the open chat's message box, or in a new chat's when none is open. What is already there stays.
 *  `request`: a button wrote a whole request. It makes room for the next words when it was neither sent nor changed, so
 *  one message never asks for two unrelated things. */
export function sendToChat(text, { session, onNewChat, onShowChat, local, request = false }) {
  if (!session?.id) {
    addToNewDraft(local, text, { suggestion: request });
    onNewChat?.();
    return "new";
  }
  const key = `draft.${session.id}`;
  local.set(key, withNewWords(local.get(key, ""), text, lastRequest));
  lastRequest = request ? String(text) : "";
  window.dispatchEvent(new CustomEvent("nx:compose", { detail: { sessionId: session.id } }));
  onShowChat?.();
  return "chat";
}
