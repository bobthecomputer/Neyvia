// The recording of a dictation in progress, kept on this device while Paul talks (24 Dec). It used to live only in the
// page's memory: a reload, a closed tab or a box whose buttons were out of reach lost minutes of speech.
// Audio is written about once a second and deleted as soon as its words are in the box, or when Paul cancels.
// Everything here is best effort: where storage is refused (private browsing), dictation works as before.

const DB = "neyvia-dictation";
const RATE = 16000;
const WRITE_SAMPLES = RATE;            // about one second per saved piece
const STALE_MS = 8000;                 // a take written more recently than this is still being recorded in another tab
const KEEP_MS = 7 * 24 * 3600 * 1000;  // a recording nobody came back for (the offer says until when: keptUntil)
const MIN_SAMPLES = RATE;              // ignore stray taps under one second unless the engine already heard words
const here = new Set();                // takes this page is recording or writing right now
const left = new Set();                // takes this page is done with: offered at once, without the wait above
// A window holds a lock for each take it records or writes, so another window never offers or writes the same one, and a
// closed or reloaded window's take is free at once. Without locks, the wait above decides.
const locks = () => globalThis.navigator?.locks;
const lockName = id => `neyvia-dictation-${id}`;
const freeing = new Map();
/** Take the lock; false when another window has it. */
export function claimTake(id) {
  here.add(id); left.delete(id);
  if (!locks()) return Promise.resolve(true);
  return new Promise(resolve => {
    const until = new Promise(free => freeing.set(id, free));
    locks().request(lockName(id), { ifAvailable: true }, lock => {
      resolve(Boolean(lock));
      if (lock) return until;
      here.delete(id); freeing.delete(id);
      return undefined;
    }).catch(() => resolve(true));
  });
}
const free = id => { here.delete(id); freeing.get(id)?.(); freeing.delete(id); };

let opening = null;
function open() {
  opening ||= new Promise((resolve, reject) => {
    const request = indexedDB.open(DB, 1);
    request.onupgradeneeded = () => {
      request.result.createObjectStore("takes", { keyPath: "id" });
      request.result.createObjectStore("pieces", { keyPath: ["id", "n"] });
    };
    request.onsuccess = () => {
      request.result.onclose = () => { opening = null; };
      request.result.onversionchange = () => { request.result.close(); opening = null; };
      resolve(request.result);
    };
    request.onerror = () => reject(request.error);
  }).catch(error => { opening = null; throw error; });
  return opening;
}

async function run(mode, work) {
  const db = await open();
  return new Promise((resolve, reject) => {
    const tx = db.transaction(["takes", "pieces"], mode);
    let answer;
    tx.oncomplete = () => resolve(answer?.result);
    tx.onerror = tx.onabort = () => reject(tx.error);
    answer = work(tx.objectStore("takes"), tx.objectStore("pieces"));
  });
}
const piecesOf = id => IDBKeyRange.bound([id, 0], [id, Infinity]);

// The boxes that offer a kept recording look again when one is kept or deleted, instead of waiting for their timer.
const CHANGED = "nx:dictation-takes";
const tell = () => { globalThis.window?.dispatchEvent(new Event(CHANGED)); };
export function onTakesChanged(look) {
  window.addEventListener(CHANGED, look);
  return () => window.removeEventListener(CHANGED, look);
}

export async function deleteTake(id) {
  left.delete(id);
  try { await run("readwrite", (takes, pieces) => { takes.delete(id); pieces.delete(piecesOf(id)); }); } catch { /* nothing was kept */ }
  free(id);
  tell();
}

/** This page is done with a recording that stays: it can be offered from now on. */
export function leaveTake(id) { free(id); left.add(id); tell(); }

/** One recording being kept. add() takes each 16 kHz piece as it is heard; drop() forgets it; leave() keeps it for later. */
export function keepTake() {
  const id = globalThis.crypto?.randomUUID?.() || `${Date.now()}-${Math.random()}`;
  const startedAt = Date.now();
  let waiting = [], waitingLength = 0, samples = 0, n = 0, over = false, heard = false;
  let writes = Promise.resolve();
  const write = () => {
    if (!waitingLength || over) return;
    writes = writes.then(async () => {
      if (!waitingLength) return;
      const batch = waiting, length = waitingLength;
      waiting = []; waitingLength = 0;
      const pcm = new Int16Array(length);
      let at = 0;
      for (const piece of batch) { pcm.set(piece, at); at += piece.length; }
      try {
        await run("readwrite", (takes, pieces) => { pieces.put({ id, n, pcm: pcm.buffer }); takes.put({ id, startedAt, touchedAt: Date.now(), samples: samples + length, heard }); });
        n += 1; samples += length;
      } catch {  // storage is full or busy: this piece goes with the next one, and is not counted until it is really there
        waiting = [...batch, ...waiting]; waitingLength += length;
      }
    });
  };
  // iOS can drop a page in the background without another word: save the last second on the way out.
  const away = () => { if (document.visibilityState === "hidden") write(); };
  const listen = on => {
    globalThis.document?.[on ? "addEventListener" : "removeEventListener"]("visibilitychange", away);
    globalThis.window?.[on ? "addEventListener" : "removeEventListener"]("pagehide", write);
  };
  void claimTake(id);
  listen(true);
  return {
    id,
    // Keep even the first short preview across a reload. Only the fact
    // that words were heard goes in the index, never the draft text.
    heard() { heard = true; write(); },
    add(pcm) {
      if (over) return;
      waiting.push(pcm); waitingLength += pcm.length;
      if (waitingLength >= WRITE_SAMPLES) write();
    },
    flush: write,
    async drop() { over = true; listen(false); await writes; await deleteTake(id); },
    async leave() { write(); over = true; listen(false); await writes; leaveTake(id); },
  };
}

/** The newest recording that was never written out, or null. Old and accidental ones are deleted on the way. */
export async function unfinishedTake(now = Date.now()) {
  try {
    const all = await run("readonly", takes => takes.getAll()) || [];
    const held = all.length && locks()?.query ? new Set((await locks().query()).held.map(lock => lock.name)) : null;
    const idle = all.filter(take => !here.has(take.id) && (held ? !held.has(lockName(take.id)) : left.has(take.id) || now - take.touchedAt > STALE_MS));
    const gone = idle.filter(take => now - take.touchedAt > KEEP_MS || (!take.heard && take.samples < MIN_SAMPLES));
    await Promise.all(gone.map(take => deleteTake(take.id)));
    return idle.filter(take => !gone.includes(take)).sort((a, b) => b.startedAt - a.startedAt)[0] || null;
  } catch { return null; }
}

/** The whole recording as one 16 kHz Int16Array. */
export async function readTake(id) {
  const rows = await run("readonly", (_takes, pieces) => pieces.getAll(piecesOf(id))) || [];
  const parts = rows.map(row => new Int16Array(row.pcm));
  const pcm = new Int16Array(parts.reduce((sum, part) => sum + part.length, 0));
  let at = 0;
  for (const part of parts) { pcm.set(part, at); at += part.length; }
  return pcm;
}

/** The day a kept recording goes, for the offer: "1 January". */
export const keptUntil = take => new Date(take.touchedAt + KEEP_MS).toLocaleDateString("en-GB", { day: "numeric", month: "long" });

export const takeLength = take => {
  if (take.samples < RATE) return "less than 1 s";
  const seconds = Math.max(1, Math.round(take.samples / RATE));
  return seconds < 60 ? `${seconds} s` : `${Math.floor(seconds / 60)} min${seconds % 60 ? ` ${seconds % 60} s` : ""}`;
};
