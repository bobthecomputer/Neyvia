// What the search field of the folder chooser does with what was typed: which folder Enter takes, and what to say when
// nothing was found. Only recent folders and the Projects folder are searched; any other folder is reached by its path.
import { examplePath, systemOfPath } from "./nxMachine.js";

/** "~/Documents", "/Users/you/Documents", "C:\Users\you" or "\\server\share": a place, not a name to look for. */
export const isPath = query => /^(?:~(?:$|[\\/])|\/|[A-Za-z]:[\\/]|\\\\)/.test(String(query || "").trim());

/** What Enter in the search field takes: the folder at the typed path, else the first one listed. An empty field takes
 *  nothing. */
export function firstFolder(query, { direct = null, recent = [], rows = [] } = {}) {
  if (!String(query || "").trim()) return null;
  return direct || (isPath(query) ? null : recent[0] || rows[0]) || null;
}

/** The line under "On this PC" when nothing is listed there: what was not found, and what to do about it. */
export function noFolder(query, { root = "", others = false } = {}) {
  const example = examplePath("Documents/Recipes", systemOfPath(root) || undefined);
  if (isPath(query)) return `No folder at that path on your PC. Check the spelling; a full path looks like ${example}`;
  const found = !String(query || "").trim() ? `No folders in ${root || "Projects"} yet.` : `No ${others ? "other " : ""}folders match.`;
  return `${found} To use any other folder, paste its full path above, such as ${example}`;
}
