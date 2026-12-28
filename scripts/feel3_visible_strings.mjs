// Every string a person can see from a UI module (wave 42, feel3, idea 8): JSX text, the words in title, aria-label,
// placeholder and label attributes, string and template parts inside JSX, and string values of display keys
// (label, word, text, message, title, hint, line, summary, reason) in object literals.
// Usage: node scripts/feel3_visible_strings.mjs <file...> -> JSON [{file, line, text}].
import { readFileSync } from "node:fs";
import { createRequire } from "node:module";
const require = createRequire(import.meta.url);
const { parse } = require("@babel/parser");
const traverse = require("@babel/traverse").default;
const ATTRS = new Set(["title", "aria-label", "placeholder", "label", "alt", "hint", "description", "detail", "message", "word"]);
const KEYS = new Set(["label", "word", "text", "message", "title", "hint", "line", "summary", "reason", "detail", "description", "state", "tooltip", "empty", "notice"]);
const out = [];
const keep = (file, node, text) => {
  const value = String(text ?? "").replace(/\s+/g, " ").trim();
  if (!value || !/[A-Za-z]{2}/.test(value)) return;
  if (/^[a-z0-9-]+(\s[a-z0-9-]+)*$/.test(value) && /-/.test(value)) return; // class names
  out.push({ file, line: node.loc?.start.line ?? 0, text: value });
};
const inJsx = path => Boolean(path.findParent(p => p.isJSXExpressionContainer() || p.isJSXAttribute()));
for (const file of process.argv.slice(2)) {
  let ast;
  try { ast = parse(readFileSync(file, "utf8"), { sourceType: "module", plugins: ["jsx"], errorRecovery: true }); }
  catch { continue; }
  traverse(ast, {
    JSXText(path) { keep(file, path.node, path.node.value); },
    // Words split by values ("{name}: context {percent}% full") read as one line on screen.
    JSXElement(path) {
      const kids = path.node.children;
      if (!kids.some(kid => kid.type === "JSXText" && /[A-Za-z]/.test(kid.value)) || !kids.some(kid => kid.type === "JSXExpressionContainer")) return;
      keep(file, path.node, kids.map(kid => kid.type === "JSXText" ? kid.value : kid.type === "JSXExpressionContainer" ? "{…}" : " ").join(""));
    },
    JSXAttribute(path) {
      const name = path.node.name?.name;
      if (!ATTRS.has(name)) return;
      const value = path.node.value;
      if (value?.type === "StringLiteral") keep(file, value, value.value);
    },
    StringLiteral(path) {
      const parent = path.parentPath;
      if (parent.isJSXAttribute() || parent.isImportDeclaration() || parent.isExportDeclaration()) return;
      if (parent.isObjectProperty() && parent.node.value === path.node) {
        const key = parent.node.key?.name ?? parent.node.key?.value;
        if (KEYS.has(key)) keep(file, path.node, path.node.value);
        return;
      }
      if (parent.isObjectProperty()) return;
      // An argument is an id, a key or a selector, except words pushed onto a line being built for the screen.
      if (parent.isCallExpression() && /^(push|unshift)$/.test(parent.node.callee?.property?.name || "")) { keep(file, path.node, path.node.value); return; }
      if (parent.isCallExpression() || parent.isNewExpression()) return;
      if (parent.isCallExpression() && /^(querySelector|querySelectorAll|getItem|setItem|get|set|addEventListener|removeEventListener|matchMedia|test|includes|startsWith|endsWith|split|replace|join|closest|getAttribute|setAttribute|toggle|add|remove|has|callNx|fetch|createElement|postMessage|startTransition)$/.test(parent.node.callee?.property?.name || parent.node.callee?.name || "")) return;
      if (parent.isBinaryExpression() && ["===", "!==", "==", "!="].includes(parent.node.operator)) return;
      if (parent.isSwitchCase() || parent.isMemberExpression()) return;
      if (inJsx(path)) keep(file, path.node, path.node.value);
    },
    TemplateLiteral(path) {
      if (!inJsx(path)) return;
      keep(file, path.node, path.node.quasis.map(q => q.value.cooked).join("{…}"));
    },
  });
}
process.stdout.write(JSON.stringify(out));
