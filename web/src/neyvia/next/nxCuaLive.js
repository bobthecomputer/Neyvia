import { NxError, backendBase } from "./nxApi.js";

// The live picture of an app window an agent drives (computer-use preview). One long GET to the PC service,
// /api/ui/cua/live?sessionId=&windowId=, carries NXLF frames (cua_live_frames.py -> live_view.stream), newest only, from
// the one capture the service keeps per watched window, however many views are open. Header, little-endian: magic
// "NXLF", u32 seq, u16 w, u16 h, u8 fmt (1 = JPEG, 0 = the stream ended and the payload says why), 3 zero bytes,
// u32 ms, u32 payload length. `seq` names the frame for input: the click lands on what that frame showed.
//
// `connectCuaLive(key, { onFrame, signal })` has LiveSurface's `connect` shape; `key` is cuaLiveKey(sessionId, windowId).

const HEAD = 24;
const MAGIC = [0x4e, 0x58, 0x4c, 0x46];

// The same service address nxCuaApi.js uses for the rest of computer use.
function cuaBase() {
  const source = globalThis.window?.__NEYVIA_UI_SOURCE__;
  const service = globalThis.window?.__NEYVIA_UI_SERVICE__;
  return backendBase() || [source, service].find(value => typeof value === "string" && value.startsWith("http")) || "";
}

export const cuaLiveKey = (sessionId, windowId) => (sessionId && windowId != null ? `${sessionId}|${windowId}` : "");

export async function connectCuaLive(key, { onFrame, signal }) {
  const [sessionId, windowId] = String(key || "").split("|");
  let response;
  try {
    response = await fetch(`${cuaBase()}/api/ui/cua/live?sessionId=${encodeURIComponent(sessionId)}&windowId=${encodeURIComponent(windowId)}`,
      { credentials: "include", signal, cache: "no-store" });
  } catch (error) {
    if (error?.name === "AbortError") return "";
    throw new NxError("The PC service can't be reached.", { code: "network" });
  }
  if (!response.ok || !response.body) {
    const result = await response.json().catch(() => ({}));
    // A service from before the live stream answers "Unknown CUA route": the pane then shows the older picture path.
    const unsupported = response.status === 404 || /unknown cua route/i.test(String(result?.error || ""));
    throw new NxError(result?.error || `The live picture could not start (HTTP ${response.status}).`,
      { code: unsupported ? "live_unsupported" : result?.code || "", status: response.status });
  }
  const reader = response.body.getReader();
  // One growing buffer: each chunk is copied in once, and bytes already read move only when the next chunk won't fit.
  let buffer = new Uint8Array(1 << 18);
  let start = 0; let end = 0;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return "";
      if (end + value.length > buffer.length) {
        const kept = end - start;
        if (kept + value.length > buffer.length) {
          const next = new Uint8Array(Math.max(buffer.length * 2, kept + value.length));
          next.set(buffer.subarray(start, end));
          buffer = next;
        } else buffer.copyWithin(0, start, end);
        start = 0; end = kept;
      }
      buffer.set(value, end); end += value.length;
      while (end - start >= HEAD) {
        const view = new DataView(buffer.buffer, buffer.byteOffset + start, HEAD);
        if (MAGIC.some((byte, index) => view.getUint8(index) !== byte)) throw new NxError("The live picture was garbled.", { code: "live_garbled" });
        const size = view.getUint32(20, true);
        if (end - start < HEAD + size) break;
        const payload = buffer.subarray(start + HEAD, start + HEAD + size);
        const fmt = view.getUint8(12);
        const header = { seq: view.getUint32(4, true), w: view.getUint16(8, true), h: view.getUint16(10, true), t: view.getUint32(16, true) };
        start += HEAD + size;
        if (fmt === 0) return new TextDecoder().decode(payload);
        onFrame({ ...header, blob: new Blob([payload], { type: "image/jpeg" }) }); // the Blob takes its own copy
      }
      if (start === end) { start = 0; end = 0; }
    }
  } catch (error) {
    if (error?.name === "AbortError") return "";
    throw error;
  } finally {
    try { reader.releaseLock(); } catch { /* an aborted read still holds it; the stream is gone either way */ }
  }
}
