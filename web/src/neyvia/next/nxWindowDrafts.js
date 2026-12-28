// Unsent words, kept per window and shared between windows. With one chat open in two windows, the last one to type
// used to own the only copy: sending "ok" in one wiped the long message being written in the other.
// `shared` (localStorage) is what a new window or a restart finds. `own` (sessionStorage) is what this window wrote; it
// wins here until another window goes on from those same words.

/** The keys that hold words from a message box ("nx.draft.<chat>", "nx.draft.new"), not what is remembered beside them. */
export const isDraftKey = key => /^nx\.draft\.(?!before-handoff\.|new\.persistent$)/.test(String(key || ""));

/** shared, own: () => Storage. get and set take the stored text of a key; `changed` hears the storage event. */
export function windowDrafts({ shared, own }) {
  const seen = new Map(); // key -> what this window last read or wrote there
  const get = key => {
    const raw = own().getItem(key) ?? shared().getItem(key);
    seen.set(key, raw);
    return raw;
  };
  const set = (key, raw) => {
    const there = shared().getItem(key), mine = own().getItem(key);
    // Words this window never showed belong to another window: they are neither replaced nor removed.
    const theirs = there != null && there !== mine && there !== (seen.get(key) ?? null);
    seen.set(key, raw ?? null);
    if (raw == null) {
      own().removeItem(key);
      if (!theirs) shared().removeItem(key);
    } else if (raw !== (mine ?? there)) {
      try { if (!theirs) shared().setItem(key, raw); }
      finally { own().setItem(key, raw); } // also when the shared storage is full
    }
  };
  /** Another window changed the shared words from `before` to `now`. */
  const changed = (key, before, now) => {
    const mine = own().getItem(key);
    if (mine == null) return;
    if (now == null) {
      // It sent or cleared our words, or its own: then ours are the ones still waiting.
      if (before === mine) own().removeItem(key); else shared().setItem(key, mine);
    } else if (before === mine && now.length * 2 >= mine.length) own().removeItem(key); // it goes on writing our message
  };
  return { get, set, changed };
}

/** sessionStorage, or a stand-in that lasts as long as the page (tests, a browser that refuses it). */
const memory = (() => { const map = new Map(); return { getItem: key => map.get(key) ?? null, setItem: (key, value) => void map.set(key, value), removeItem: key => void map.delete(key) }; })();
export const ownStorage = () => { try { return globalThis.window?.sessionStorage || memory; } catch { return memory; } };

// Keep the same record of what this window has seen during typing, desktop
// recovery and browser updates. A direct localStorage write can replace the
// words in another window that kept writing in the meantime.
export const drafts = windowDrafts({ shared: () => localStorage, own: ownStorage });
export const draftStorage = {
  setItem(key, raw) {
    drafts.set(key, raw);
    // The in-memory fallback cannot survive a reload.
    if (ownStorage() === memory && localStorage.getItem(key) !== raw) throw Error("Draft could not be saved");
  },
  removeItem(key) { drafts.set(key, null); },
};
