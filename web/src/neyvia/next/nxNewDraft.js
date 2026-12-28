// Words put into the New chat box for the person (a first job, a question asked from Ctrl K, a brief from an app). They
// go after what is being written there, never over it. A suggestion of Neyvia's that nobody changed makes room for the
// next one, so pressing two first jobs in turn does not pile them up.

import { isRetry } from "./nxDeviceContinuity.js";

const BOX = "draft.new", GIVEN = "new.given"; // the words in the box; the last suggestion put there

// Keep the folder preview stable on reload. The device ledger still checks
// the whole request, including the model, access, files and actual destination.
export function matchStart(rows, { text, app, path, mode, branch }, now = Date.now()) {
  return rows.findLast(row => isRetry(row.at, now) && row.text === text && row.start?.app === app
    && row.start.path === path && row.start.mode === mode && row.start.branch === branch);
}

/** `current` with `text` added. `given`: the last suggestion, which goes when it still ends the box unchanged. */
export function withNewWords(current, text, given = "") {
  const before = String(current || "").trimEnd(), old = String(given || "").trim();
  const kept = old && (before === old || before.endsWith(`\n\n${old}`)) ? before.slice(0, -old.length).trimEnd() : before;
  return kept ? `${kept}\n\n${text}` : String(text);
}

/** Adds `text` to the New chat box and returns its new words. `suggestion`: Neyvia's words, not the person's own. */
export function addToNewDraft(local, text, { suggestion = false, current = local.get(BOX, "") } = {}) {
  const next = withNewWords(current, text, local.get(GIVEN, ""));
  local.set(BOX, next);
  local.set(GIVEN, suggestion ? String(text) : null);
  return next;
}
