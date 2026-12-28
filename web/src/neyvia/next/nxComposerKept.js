// What a message box remembers about words that left it and are not in the chat yet, and about a message that waits for
// the turn to end. Per chat; the waiting message per window too: a second window on the chat would send it a second time.
import { splitContext } from "./nxContextBlock.js";
import { ownStorage } from "./nxWindowDrafts.js";

function read(storage, key) { try { return JSON.parse(storage().getItem(key) || "null"); } catch { return null; } }
function write(storage, key, value) {
  try { if (value) storage().setItem(key, JSON.stringify(value)); else storage().removeItem(key); } catch { /* best effort */ }
}

const wordsOf = text => splitContext(text).words.split("\n\nAttached file: ")[0].trim();
export const receivedFromPerson = item => item?.kind === "user" && !item.optimistic && !item.data?.notDelivered
  && (!item.data?.author || item.data.author === "person") && !item.data?.brief;
/** How often the person's own messages in the chat say exactly these words (a message still on its way does not count). */
export const timesSaid = (items, text) =>
  (items || []).filter(item => receivedFromPerson(item) && wordsOf(item.data?.text) === wordsOf(text)).length;

const deviceStorage = () => { try { return globalThis.window?.localStorage || ownStorage(); } catch { return ownStorage(); } };
const pageLocks = () => globalThis.navigator?.locks;
const LOCK = "neyvia-sending-";
const OTHER_PAGE_MS = 60000; // without locks (a phone on a plain http address): another page has its answer, or gave up, by then
const KEEP_MS = 7 * 24 * 3600 * 1000;

/** Words on their way out, kept on this device from when the box empties until the PC took or refused them. A page that
 *  reloads in between finds them with `left`, and so does the next one after a phone closed Neyvia. `said`: how often the
 *  chat already showed them when they went; `run`: its run then; `with`: how many pictures and files went with them (too
 *  large to keep). Each page holds a lock for what it sends, so a second window never takes words that are still going. */
export function sendingKept(storage = deviceStorage, locks = pageLocks, tab = ownStorage) {
  const tabId = () => { let id = read(tab, "nx.sending.tab"); if (!id) write(tab, "nx.sending.tab", id = Math.random().toString(36).slice(2, 10)); return id; };
  const here = new Map(); // still on their way from this page (id -> frees its lock): not left over
  const key = chat => `nx.sending.${chat}`;
  const rows = chat => read(storage, key(chat)) || [];
  const save = (chat, next) => write(storage, key(chat), next.length ? next : null);
  const others = chat => rows(chat).filter(row => !here.has(row.id));
  return {
    keep(chat, text, { said = 0, run = "", with: more = 0, start } = {}) {
      const id = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
      here.set(id, () => {});
      const until = new Promise(free => here.set(id, free));
      void locks()?.request(LOCK + id, () => until).catch(() => {});
      save(chat, [...rows(chat), { id, text, said, run, at: Date.now(), tab: tabId(), ...(more ? { with: more } : {}), ...(start ? { start } : {}) }]);
      return id;
    },
    /** The page stopped waiting, but the PC may have started a chat. Keep its words for review. */
    release(chat, id) {
      here.get(id)?.(); here.delete(id);
      return rows(chat).find(row => row.id === id);
    },
    /** True when it was still there: of two windows only one puts the words back. */
    drop(chat, id) {
      here.get(id)?.(); here.delete(id);
      const all = rows(chat), rest = all.filter(row => row.id !== id);
      if (rest.length !== all.length) save(chat, rest);
      return rest.length !== all.length;
    },
    any: chat => others(chat).length > 0,
    async left(chat, now = Date.now()) {
      let held = null;
      try { held = new Set((await locks().query()).held.map(lock => lock.name)); } catch { /* no locks: by age */ }
      for (const row of others(chat)) if (now - row.at > KEEP_MS) this.drop(chat, row.id);
      return others(chat).filter(row => (held ? !held.has(LOCK + row.id) : row.tab === tabId() || now - row.at > OTHER_PAGE_MS));
    },
  };
}
export const onTheWay = sendingKept();

/** A left-over message after the chat was read again: "said" (the chat holds it), "wait" (a turn that began after it is
 *  working, and the app may write the message down later) or "lost" (back in the box). */
export function leftOver(row, { items, run, active }) {
  if (timesSaid(items, row.text) > row.said) return "said";
  return active && (run?.runId || "") !== row.run ? "wait" : "lost";
}

/** The message in this chat's box that goes when the turn ends: `text` is what it said when that was asked. */
export const queuedFor = (chat, storage = ownStorage) => read(storage, `nx.queued.${chat}`);
export const keepQueued = (chat, text, storage = ownStorage) => write(storage, `nx.queued.${chat}`, text == null ? null : { text });

/** What happens to a waiting message now. `watched`: this box saw the turn that it waits for. */
export function queuedStep({ queued, draft, active, ready, watched }) {
  if (!queued) return "none";
  const changed = String(draft || "").trim() !== queued.text;
  if (active) return changed ? "changed" : "waiting";
  // Half-changed words never go by themselves, and neither do words the person came back to later.
  if (changed) return "ended-changed";
  return !watched ? "ended-away" : ready ? "send" : "waiting";
}
