// Shown at once, then made to last. `show()` changes the screen now and returns how to put it back; `send()` is the call
// that makes the change last. The answer is null when it lasted, or the reason it did not, once the screen is back as it
// was. `after` is a change still on its way that this one follows, so an Undo pressed while a delete is under way waits
// for the delete and then takes it back.
import { plainSentence } from "./nxErrorModel.js";
import { binName } from "./nxMachine.js";

/** The notice for something the PC did not take into its bin: it takes the place of the "is in the Recycle Bin"
 *  notice (same `id`), says so in words, and keeps the PC's own text under Details. */
export function keptNotice(name, error, id) {
  const raw = String(error?.message || error || "");
  return { id, level: "error", title: `“${name}” was kept`, message: plainSentence(raw) || `It did not reach the ${binName()}, so it was kept.`, detail: raw };
}

export function atOnce({ show, send, after }) {
  const putBack = show();
  return Promise.resolve(after).catch(() => null).then(send).then(() => null, error => {
    try { putBack?.(); } catch { /* the screen reloads its list anyway */ }
    return error instanceof Error ? error : new Error(String(error || "It was not done."));
  });
}
