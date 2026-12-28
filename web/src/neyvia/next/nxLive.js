import { NxError, backendBase, usesFixtures } from "./nxApi.js";

// The live picture of something running hidden on the agent desktop (live_view.py on the service): one long GET that
// carries NXLF frames, newest only. Header, little-endian: magic "NXLF", u32 seq, u16 w, u16 h, u8 fmt (1 = JPEG,
// 0 = the stream ended and the payload says why), 3 zero bytes, u32 target ms, u32 payload length.

const HEAD = 24;
const MAGIC = [0x4e, 0x58, 0x4c, 0x46];

export async function openLiveStream(sessionId, { onFrame, signal }) {
  if (import.meta.env?.DEV && usesFixtures()) {
    const { fixtureLiveStream } = await import("./nxDevFixtures.js");
    return fixtureLiveStream({ onFrame, signal });
  }
  let response;
  try {
    response = await fetch(`${backendBase()}/api/connected/live-stream?id=${encodeURIComponent(sessionId)}`, { credentials: "include", signal, cache: "no-store", priority: "high" });
  } catch (error) {
    if (error?.name === "AbortError") return "";
    throw new NxError("The PC service can't be reached.", { code: "network" });
  }
  if (!response.ok || !response.body) {
    const result = await response.json().catch(() => ({}));
    throw new NxError(result?.error || `The live picture could not start (HTTP ${response.status}).`, { code: result?.code || "", status: response.status });
  }
  const reader = response.body.getReader();
  // One growing buffer: each chunk is copied in once (not the whole buffer again per chunk, as before), and the bytes
  // already read are moved out of the way only when the next chunk would not fit.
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
