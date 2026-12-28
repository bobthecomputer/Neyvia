import { NxError, backendBase, usesFixtures } from "./nxApi.js";

// Frames for the play card (NxPlaySurface.jsx), both from GET /api/connected/live-stream (live_view.py, play_recent.py):
// the live picture of a build running hidden on the agent desktop (newest frame only, until the stream ends), and the
// "last run" strip (?recent=1: a few seconds of the most recent run, newest frame first, then oldest first).
// Every frame is a 24-byte little-endian NXLF header (magic, u32 seq, u16 w, u16 h, u8 fmt, 3 zero bytes, u32 ms,
// u32 length) then a JPEG; fmt 0 ends the stream and its payload says why.

const HEAD = 24;
const MAGIC = 0x464c584e; // "NXLF" read as a little-endian u32

/** Read NXLF frames from the stream; chunks are queued, never re-copied as a whole, so a 60 fps stream stays cheap. */
async function readFrames(url, { onFrame, signal }) {
  let response;
  try {
    response = await fetch(url, { credentials: "include", signal, cache: "no-store" });
  } catch (error) {
    if (error?.name === "AbortError") return "";
    throw new NxError("The PC service can't be reached.", { code: "network" });
  }
  if (!response.ok || !response.body) {
    const result = await response.json().catch(() => ({}));
    throw new NxError(result?.error || `The picture could not start (HTTP ${response.status}).`, { code: result?.code || "", status: response.status });
  }
  const reader = response.body.getReader();
  const chunks = []; let queued = 0; let head = 0; // head: bytes of chunks[0] already used
  const take = size => { // the next `size` queued bytes as one array (a view when they sit in one chunk)
    const first = chunks[0];
    if (first.length - head >= size) {
      const out = first.subarray(head, head + size);
      head += size; queued -= size;
      if (head === first.length) { chunks.shift(); head = 0; }
      return out;
    }
    const out = new Uint8Array(size); let filled = 0;
    while (filled < size) {
      const chunk = chunks[0]; const count = Math.min(size - filled, chunk.length - head);
      out.set(chunk.subarray(head, head + count), filled);
      filled += count; head += count;
      if (head === chunk.length) { chunks.shift(); head = 0; }
    }
    queued -= size;
    return out;
  };
  let header = null;
  try {
    for (;;) {
      const { value, done } = await reader.read();
      if (done) return "";
      chunks.push(value); queued += value.length;
      for (;;) {
        if (!header) {
          if (queued < HEAD) break;
          const bytes = take(HEAD);
          const view = new DataView(bytes.buffer, bytes.byteOffset, HEAD);
          if (view.getUint32(0, true) !== MAGIC) throw new NxError("The picture was garbled.", { code: "live_garbled" });
          header = { seq: view.getUint32(4, true), w: view.getUint16(8, true), h: view.getUint16(10, true), fmt: view.getUint8(12), t: view.getUint32(16, true), size: view.getUint32(20, true) };
        }
        if (queued < header.size) break;
        const payload = take(header.size);
        const frame = header; header = null;
        if (frame.fmt === 0) return new TextDecoder().decode(payload);
        onFrame({ seq: frame.seq, w: frame.w, h: frame.h, t: frame.t, blob: new Blob([payload], { type: "image/jpeg" }) });
      }
    }
  } catch (error) {
    if (error?.name === "AbortError") return "";
    throw error;
  } finally {
    try { reader.releaseLock(); } catch { /* an aborted read still holds it */ }
  }
}

const streamUrl = (sessionId, recent) => `${backendBase()}/api/connected/live-stream?id=${encodeURIComponent(sessionId)}${recent ? "&recent=1" : ""}`;

/** The live picture: calls onFrame for each frame until the stream ends; resolves with the reason it ended. */
export function watchLive(sessionId, { onFrame, signal }) {
  if (usesFixtures()) return Promise.resolve("");
  return readFrames(streamUrl(sessionId, false), { onFrame, signal });
}

/** The last-run strip: frames by their place in the run (seq), each with its time from the run's start (t, ms). */
export async function loadStrip(sessionId, { onFrame, signal }) {
  if (usesFixtures()) return [];
  const frames = [];
  await readFrames(streamUrl(sessionId, true), { signal, onFrame: frame => { frames[frame.seq] = frame; onFrame?.(frame, frames); } });
  return frames;
}
