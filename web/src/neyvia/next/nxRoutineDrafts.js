// The routine Neyvia made from a chat's words, before it is run, saved or discarded. Kept per chat beside the page, so
// one that comes back while another chat (or Home) is on screen is there on return, also after a reload.

/** `memory`: { get(key, fallback), set(key, value) }. */
export function routineDrafts(memory) {
  const rows = new Map(), listeners = new Set();
  const key = chat => `workflow.draft.${chat}`;
  const EMPTY = { draft: null, making: "", failure: null };
  const get = chat => {
    if (!chat) return EMPTY;
    if (!rows.has(chat)) rows.set(chat, { ...EMPTY, draft: memory.get(key(chat), null) });
    return rows.get(chat);
  };
  const put = (chat, patch) => { rows.set(chat, { ...get(chat), ...patch }); for (const listener of listeners) listener(); };
  /** A finished draft is kept; null (run or discarded) removes it. One still being read from Saved routines is only shown. */
  const setDraft = (chat, draft) => {
    if (!chat) return;
    if (!draft || draft.workflow) memory.set(key(chat), draft || null);
    put(chat, { draft: draft || null });
  };
  return {
    subscribe: listener => { listeners.add(listener); return () => listeners.delete(listener); },
    get, setDraft,
    /** Make one from `text`. When this settles the routine is stored, or its failure waits for the chat to be opened. */
    async make(chat, text, draw) {
      put(chat, { making: text, failure: null });
      try { setDraft(chat, await draw()); }
      catch (failure) { put(chat, { failure: { code: failure?.code || "", message: failure?.message || "The routine draft didn't come back." } }); throw failure; }
      finally { put(chat, { making: "" }); }
    },
    heard: chat => { if (get(chat).failure) put(chat, { failure: null }); },
  };
}
