// Names a chat UI module uses but never imports or declares (wave 42, feel3). A missing import such as
// NxThread's commandText only fails when that branch renders ("commandText is not defined" took down the
// whole UI on a command approval, 2 Nov). Usage: node scripts/feel3_undefined_names.mjs <file or folder...> -> JSON.
// A folder is read whole: its .js and .jsx files, without tests and vendor copies.
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join } from "node:path";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { parse } = require("@babel/parser");
const traverse = require("@babel/traverse").default;
const data = name => require(`@babel/helper-globals/data/${name}.json`);
// Browser globals spelled in lower case (window, document, ...) are not in the package's lists; these are the ones
// a browser module may use without importing.
const BROWSER = ["window", "document", "navigator", "location", "history", "localStorage", "sessionStorage", "console",
  "setTimeout", "clearTimeout", "setInterval", "clearInterval", "requestAnimationFrame", "cancelAnimationFrame",
  "requestIdleCallback", "cancelIdleCallback", "queueMicrotask", "fetch", "matchMedia", "getComputedStyle", "performance",
  "crypto", "structuredClone", "alert", "confirm", "prompt", "open", "close", "screen", "innerWidth", "innerHeight",
  "devicePixelRatio", "scrollX", "scrollY", "atob", "btoa", "indexedDB", "caches", "self", "globalThis", "top", "parent",
  "frames", "opener", "origin", "isSecureContext", "visualViewport", "speechSynthesis", "addEventListener",
  "removeEventListener", "dispatchEvent", "postMessage", "reportError", "createImageBitmap", "scrollTo", "scrollBy",
  "getSelection", "process", "import", "arguments", "undefined", "NaN", "Infinity", "__dirname", "require", "module"];
const known = new Set([...data("builtin-lower"), ...data("builtin-upper"), ...data("browser-upper"), ...BROWSER]);
const expand = path => statSync(path).isDirectory()
  ? readdirSync(path).filter(name => name !== "vendor" && !name.startsWith(".")).flatMap(name => expand(join(path, name)))
  : /\.jsx?$/.test(path) && !/\.test\./.test(path) ? [path] : [];
const out = [];
for (const file of process.argv.slice(2).flatMap(expand)) {
  let ast;
  try { ast = parse(readFileSync(file, "utf8"), { sourceType: "module", plugins: ["jsx"], errorRecovery: true }); }
  catch (error) { out.push({ file, parseError: String(error.message || error) }); continue; }
  const missing = new Map();
  traverse(ast, {
    ReferencedIdentifier(path) {
      const name = path.node.name;
      if (path.isJSXIdentifier() && /^[a-z]/.test(name)) return; // <div>, <svg>: intrinsic elements
      if (path.parentPath.isJSXMemberExpression() && path.parentPath.node.object !== path.node) return;
      if (path.scope.hasBinding(name, true) || known.has(name)) return;
      if (!missing.has(name)) missing.set(name, path.node.loc?.start.line ?? 0);
    },
  });
  if (missing.size) out.push({ file, missing: [...missing].map(([name, line]) => ({ name, line })) });
}
process.stdout.write(JSON.stringify(out));
