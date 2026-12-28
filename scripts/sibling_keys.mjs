// Duplicate React sibling keys: two elements under one parent with the same key expression. React then keeps
// stale copies of one of them (16 Nov: a column of "Find earlier sent message" buttons in NxThread.jsx, both
// SentHistory and NxTimers keyed by the bare chat id). Used by the proofs-e-chat contract chat.sibling-keys.
import { readFile, readdir } from "node:fs/promises";
import { resolve, relative } from "node:path";
import { parse } from "@babel/parser";
import traverseModule from "@babel/traverse";
const traverse = traverseModule.default || traverseModule;

function keySource(element, source) {
  const attribute = element.openingElement.attributes.find(a => a.type === "JSXAttribute" && a.name?.name === "key");
  if (!attribute?.value) return null;
  const value = attribute.value.type === "JSXExpressionContainer" ? attribute.value.expression : attribute.value;
  return source.slice(value.start, value.end).replace(/\s+/g, " ");
}

/** Sibling elements sharing one key expression, in one file's source: [{ key, line, otherLine }]. */
export function duplicateSiblingKeys(source, file = "source.jsx") {
  const ast = parse(source, { sourceType: "module", plugins: ["jsx"], errorRecovery: true, sourceFilename: file });
  const found = [];
  traverse(ast, {
    "JSXElement|JSXFragment"(path) {
      const seen = new Map();
      for (const child of path.node.children) {
        if (child.type !== "JSXElement") continue;
        const key = keySource(child, source);
        if (key === null) continue;
        if (seen.has(key)) found.push({ key, line: child.loc.start.line, otherLine: seen.get(key) });
        else seen.set(key, child.loc.start.line);
      }
    },
  });
  return found;
}

async function* jsxFiles(folder) {
  for (const entry of await readdir(folder, { withFileTypes: true })) {
    const path = resolve(folder, entry.name);
    if (entry.isDirectory()) { if (entry.name !== "node_modules" && entry.name !== "dist") yield* jsxFiles(path); }
    else if (entry.name.endsWith(".jsx")) yield path;
  }
}

/** Every duplicate sibling key under `folder` (default web/src): [{ file, key, line, otherLine }]. */
export async function scanSiblingKeys(repository, folder = resolve(repository, "web/src")) {
  const found = [];
  for await (const file of jsxFiles(folder)) {
    const name = relative(repository, file).replaceAll("\\", "/");
    for (const row of duplicateSiblingKeys(await readFile(file, "utf8"), name)) found.push({ file: name, ...row });
  }
  return found;
}
