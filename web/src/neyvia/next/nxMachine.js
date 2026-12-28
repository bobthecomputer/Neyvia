// Words that differ between a Mac and Windows. Two different machines matter: the keyboard in front of the person
// (which keys to name) and the PC Neyvia runs on (its paths and its bin). On a phone or another computer they differ.
const SEEN = "nx.pc.system";

const store = () => { try { return globalThis.localStorage || null; } catch { return null; } };

/** "mac", "windows" or "linux" from a full path, or "" when the path does not say. */
export function systemOfPath(path) {
  const text = String(path || "");
  if (/^(?:[A-Za-z]:[\\/]|\\\\)/.test(text)) return "windows";
  if (/^\/(?:Users|Volumes|Applications|private)\//.test(text)) return "mac";
  return /^\/(?:home|root|mnt|srv|opt)\//.test(text) ? "linux" : "";
}

let seen = null;
/** Any full path the PC sent tells which system it runs. Kept, so the next start knows before the first answer. */
export function noteSystem(path) {
  const system = systemOfPath(path);
  if (!system || system === seen) return;
  seen = system;
  try { store()?.setItem(SEEN, system); } catch { /* only a memory between starts */ }
}

/** Is the keyboard in front of the person an Apple one? */
export function appleKeyboard(nav = globalThis.navigator) {
  return /Mac|iPhone|iPad|iPod/.test(`${nav?.platform || ""} ${nav?.userAgent || ""}`);
}

const onThisComputer = () => /^(?:localhost|127\.0\.0\.1|\[::1\])$|\.localhost$/.test(globalThis.location?.hostname || "");

/** The system of the PC Neyvia runs on: "mac", "windows", "linux", or "" when nothing has said so yet. */
export function pcSystem(nav = globalThis.navigator) {
  if (!seen) { try { seen = store()?.getItem(SEEN) || null; } catch { seen = null; } }
  if (seen) return seen;
  if (!onThisComputer()) return "";
  const said = `${nav?.platform || ""} ${nav?.userAgent || ""}`;
  return /Win/.test(said) ? "windows" : /Mac/.test(said) ? "mac" : /Linux/.test(said) ? "linux" : "";
}

const MARKS = { Ctrl: "⌘", Alt: "⌥", Shift: "⇧", Enter: "↩" };
/**
 * A shortcut as this keyboard shows it: "Ctrl K" stays so on Windows and reads "⌘K" on a Mac.
 * control: the shortcut only answers to the Control key itself (Ctrl /, Ctrl Alt Space), so a Mac reads "⌃/".
 */
export function keys(shortcut, { control = false, apple = appleKeyboard() } = {}) {
  const text = String(shortcut || "");
  if (!apple) return text;
  return text.split(/(?:\s*\+\s*|\s+)/).map(key => key === "Ctrl" && control ? "⌃" : MARKS[key] || (key.length > 1 ? ` ${key}` : key)).join("").trim();
}

/** Where deleted files go on the PC. */
export const binName = (system = pcSystem()) => system === "windows" ? "Recycle Bin" : system ? "Trash" : "bin";
export const systemName = (system = pcSystem()) => ({ mac: "macOS", windows: "Windows", linux: "Linux" })[system] || "your PC";

/** The last two folders of a long path, with the separator the path itself uses: "…/projects/harbour-tides". */
export function shortPath(path) {
  const parts = String(path || "").split(/[\\/]/).filter(Boolean), line = String(path || "").includes("\\") ? "\\" : "/";
  return parts.length > 3 ? `…${line}${parts.slice(-2).join(line)}` : path;
}

/** An example path in the PC's own style: examplePath("Projects/harbour-tides"). */
export function examplePath(tail, system = pcSystem()) {
  const parts = String(tail || "").split(/[\\/]/).filter(Boolean);
  if (system === "windows") return ["C:", "Users", "you", ...parts].join("\\");
  return [system === "linux" ? "/home" : "/Users", "you", ...parts].join("/");
}
