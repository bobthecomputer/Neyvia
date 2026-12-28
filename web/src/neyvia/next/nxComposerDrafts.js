// The composer's unsent words and a panel's message on their way out, kept as plain rules so every ordering
// (an edit before the send, a chat switch, a closed composer, a failed send) can be checked without a browser.

/** A review action never sends. Only an entire matching paragraph counts as already kept. */
export function appendDraft(kept, text) {
  const typed = String(kept || "");
  const words = String(text || "").trim();
  if (!words || ("\n\n" + typed.trim() + "\n\n").includes("\n\n" + words + "\n\n")) return typed;
  return typed.trim() ? typed + "\n\n" + words : words;
}

/** Give a mounted box first chance. Talk can finish after the person changed chats. */
export function putInComposer(storage, sessionId, text) {
  if (!sessionId || !text?.trim()) return false;
  const detail = { sessionId, text, send: false };
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent("nx:compose", { detail }));
  if (detail.handled === "drafted") return true;
  const key = "draft." + sessionId;
  return storage.set(key, appendDraft(storage.get(key, ""), text));
}

/** The text a chat's box keeps after its message failed: the failed message first, then words typed there since. */
export function draftAfterFailure(kept, message) {
  const typed = String(kept || "");
  if (!message) return typed;
  if (!typed.trim()) return message;
  return typed.includes(message) ? typed : `${message}\n\n${typed}`;
}

/** The text a chat's box keeps after its message went: words typed there since, or nothing. */
export function draftAfterSuccess(kept, message) {
  const typed = String(kept || "");
  return typed.trim() && typed.trim() !== message ? typed : null;
}

/**
 * One panel message at a time (sendToChatAndWait): `offer` hands back the promise of how it ends; `take` gives the
 * report to the send when the box still holds exactly that text; anything else settles it, so a panel never waits
 * forever: a newer offer, an edit before it went, a chat switch or a closed composer.
 */
export function pendingPanelSend() {
  let text = null;
  let report = null;
  const settle = result => {
    const done = report;
    text = null;
    report = null;
    done?.(result);
  };
  return {
    get text() { return text; },
    offer(next) {
      settle({ ok: false, code: "replaced", message: "Another message took its place in the box; this one was not sent." });
      text = next;
      return new Promise(resolve => { report = resolve; });
    },
    // A suggestion button sends what it put in the box; nobody waits on it.
    hold(next) { settle({ ok: false, code: "replaced", message: "Another message took its place in the box; this one was not sent." }); text = next; },
    take(draft) {
      if (text === null) return null;
      if (String(draft || "").trim() !== text) {
        settle({ ok: false, code: "edited", message: "It was changed in the box before it went; it is there for you to send." });
        return null;
      }
      const done = report;
      text = null;
      report = null;
      return { report: done };
    },
    cancel() { settle({ ok: false, code: "cancelled", message: "The chat was closed before it was sent; the words are kept in its box." }); },
  };
}
