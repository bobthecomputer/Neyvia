// What Files decides about names, folders and rows, without the screen.
import { formatSize, joinPath } from "./nxDocsApi.js";

const same = (a, b) => String(a || "").toLowerCase() === String(b || "").toLowerCase();
export const nameTaken = name => `There is already something called “${name}” here.`;

/** What is wrong with a new name in this folder, or "". `own`: the name it has now (a change of capitals is fine). */
export function nameProblem(name, entries = [], own = "") {
  if (/[\\/:*?"<>|]/.test(name)) return "A name can't contain \\ / : * ? \" < > |";
  return entries.some(entry => same(entry.name, name) && !same(entry.name, own)) ? nameTaken(name) : "";
}

/** The service's "Leases already exists" as a sentence, or "" for any other answer. */
export function takenAnswer(error) {
  const name = /^(.+?) already exists(?: there)?\.?$/.exec(String(error?.message || error || "").trim())?.[1];
  return name ? nameTaken(name) : "";
}

const isFull = text => /^(?:[A-Za-z]:[\\/]|\\\\|\/|~)/.test(text);
/** The folder a person typed: a plain name is a folder in the one on screen, never one somewhere else. */
export function typedFolder(text, cwd, entries = []) {
  const typed = String(text || "").trim().replace(/^["“](.*)["”]$/, "$1").trim();
  if (!typed) return null;
  if (isFull(typed)) return { path: typed, missing: "There is no folder at that path." };
  const there = entries.find(entry => entry.kind === "folder" && same(entry.name, typed));
  return { path: there?.path || joinPath(cwd, typed), missing: `There is no folder called “${typed}” here.` };
}

/** A row in words: "Desktop, folder, 8 min ago". */
export const rowWords = (entry, ago) => [entry.name, entry.kind === "folder" ? "folder" : formatSize(entry.size), ago].filter(Boolean).join(", ");
