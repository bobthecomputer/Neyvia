import { connectDrafts, draftDelivery, heldDraft } from "./nxFileDrafts.js";
import { os } from "./nxOsStore.js";
import { panesCall } from "./nxPanesApi.js";

// What the person hears about words typed in the file editor and not saved: that the PC keeps them, that it could not, and
// after a restart that they are still there. The words themselves travel in nxFileDrafts.js.

export const waitsId = path => `file-unsaved:${path}`;
const open = path => ({ label: "Open", run: () => os.showPane("file", path) });
/** The editor closed on words that are not saved: where they are, and the way back. */
export const saysKept = file => os.notify({ id: waitsId(file.path), level: "warning", message: `Your changes to ${file.name} are kept, but not saved yet.`, action: open(file.path) });

const told = new Set(); // the PC keeps no copy of this file's words: said once
connectDrafts({
  call: panesCall,
  refused: (path, message) => {
    if (told.has(path)) return;
    told.add(path);
    os.notify({ id: `file-not-kept:${path}`, level: "warning", message });
  },
});

/** What the PC keeps for one file, with its words; null when it keeps nothing. A PC that does not know the question keeps nothing. */
export async function keptFor(path) {
  try { return (await panesCall("file.held", { path }))?.draft || null; }
  catch (error) { if (error?.status >= 400 && error.status < 500) return null; throw error; }
}
export const letGo = path => panesCall("file.drop", draftDelivery(path)).catch(() => {});

/** The files with words that are not saved, newest first. */
export async function keptFiles() {
  try { return (await panesCall("file.held", {}))?.drafts || []; } catch { return []; }
}
export const namesOf = (drafts, most = 3) => {
  const names = drafts.slice(0, most).map(draft => draft.name);
  if (drafts.length > most) names.push(`${drafts.length - most} more`);
  return names.length > 1 ? `${names.slice(0, -1).join(", ")} and ${names.at(-1)}` : names[0] || "";
};
/** What was typed in a file that can hold keys, or was too long to keep: it is gone after a restart. */
export const lostWords = draft => draft.reason === "too_big"
  ? `What you typed in ${draft.name} was not saved. It was more text than Neyvia can keep.`
  : `What you typed in ${draft.name} was not saved. Neyvia keeps no copy of files that can hold keys or passwords.`;

const SHOWN = 3;
/** Neyvia started: say once which files still have words that are not saved. */
export async function tellKeptWords() {
  const drafts = (await keptFiles()).filter(draft => !heldDraft(draft.path)); // a plain reload brought those back by itself
  for (const draft of drafts.filter(row => !row.held)) {
    os.notify({ id: `file-not-kept:${draft.path}`, level: "warning", sticky: true, message: lostWords(draft) });
    void letGo(draft.path);
  }
  const kept = drafts.filter(row => row.held);
  for (const { path, name } of kept.slice(0, SHOWN)) os.notify({ id: waitsId(path), level: "warning", sticky: true, message: `Your changes to ${name} are kept, but not saved yet.`, action: open(path) });
  const more = kept.slice(SHOWN);
  if (more.length) os.notify({ id: waitsId(""), level: "warning", sticky: true, message: `Also kept, but not saved yet: ${namesOf(more, 5)}. Open them from Files to save them.` });
}
