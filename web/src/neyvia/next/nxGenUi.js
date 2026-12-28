// Intelligent UI blocks: an agent writes one ```neyvia-ui fenced block holding a JSON object, and Neyvia
// draws it from a fixed catalog of its own components. Nothing the model writes is ever run as code: the
// JSON is parsed by a tolerant reader (a half-streamed block still yields what has arrived), and computed
// values use a tiny expression language evaluated over the block's own state (no eval, no Function).
// The format follows A2UI's idea (declarative components from a client-owned catalog, data bindings)
// in a shape small enough to stream inside a chat reply.

export const GENUI_LANG = "neyvia-ui";

/** Every component the renderer draws; anything else is skipped. Kept in step with the harness prompt. */
export const CATALOG = Object.freeze(["text", "stat", "row", "card", "slider", "input", "select", "choice", "chips", "toggle", "button", "table", "chart", "steps", "progress", "image", "images", "audio", "compare", "atlas", "context", "recap", "launch"]);
export const INPUT_TYPES = new Set(["slider", "input", "select", "choice", "chips", "toggle", "images"]);
const REPORTS = new Set(["brief", "first-look", "comparison", "pause", "scoreboard", "recap"]);

// ---------------------------------------------------------------- tolerant JSON

const OPEN = Symbol("neyvia-ui-open");

/** True when this object or array was still open when the text ended (it is mid-stream). */
export const isOpen = value => Boolean(value && typeof value === "object" && value[OPEN]);

class Halt extends Error {}

/**
 * Parse JSON that may be cut off anywhere. Containers still open at the end are closed and marked
 * (isOpen); a key without its value, a half-written number or literal are dropped; a half-written
 * string keeps what arrived. Trailing commas are accepted. A real syntax error is reported, not thrown.
 */
export function parseLoose(source) {
  const text = String(source || "");
  let at = 0;
  const space = () => { while (at < text.length && /\s/.test(text[at])) at += 1; };
  const fail = message => { const error = new Halt(message); error.at = at; throw error; };
  const eof = () => at >= text.length;

  const string = () => {
    at += 1; // opening quote
    let out = "";
    while (at < text.length) {
      const char = text[at];
      if (char === '"') { at += 1; return { value: out, done: true }; }
      if (char === "\\") {
        const next = text[at + 1];
        if (next === undefined) { at = text.length; break; }
        if (next === "u") {
          const hex = text.slice(at + 2, at + 6);
          if (hex.length < 4) { at = text.length; break; }
          out += String.fromCharCode(parseInt(hex, 16) || 0);
          at += 6;
          continue;
        }
        out += { n: "\n", t: "\t", r: "\r", b: "\b", f: "\f" }[next] ?? next;
        at += 2;
        continue;
      }
      out += char;
      at += 1;
    }
    return { value: out, done: false };
  };

  const number = () => {
    const match = /^-?\d*(?:\.\d*)?(?:[eE][+-]?\d*)?/.exec(text.slice(at));
    const raw = match ? match[0] : "";
    at += raw.length;
    const value = Number(raw);
    // "-", "1." or "2e" at the very end are half-written: no value yet.
    if (!raw || !Number.isFinite(value) || (eof() && !/\d$/.test(raw))) return { done: false };
    if (!eof() && !/^[\s,\]}]/.test(text[at])) fail("Unexpected character after a number");
    return { value, done: !eof() };
  };

  const literal = () => {
    for (const [word, value] of [["true", true], ["false", false], ["null", null]]) {
      const piece = text.slice(at, at + word.length);
      if (piece === word) { at += word.length; return { value, done: true }; }
      if (word.startsWith(piece) && at + piece.length >= text.length) { at = text.length; return { done: false }; }
    }
    return fail("Unexpected character");
  };

  const value = () => {
    space();
    if (eof()) return { done: false };
    const char = text[at];
    if (char === "{") return object();
    if (char === "[") return array();
    if (char === '"') return string();
    if (char === "-" || (char >= "0" && char <= "9")) return number();
    return literal();
  };

  const object = () => {
    at += 1;
    const out = {};
    for (;;) {
      space();
      if (eof()) { out[OPEN] = true; return { value: out, done: false }; }
      if (text[at] === "}") { at += 1; return { value: out, done: true }; }
      if (text[at] === ",") { at += 1; continue; }
      if (text[at] !== '"') fail("Expected a quoted key");
      const key = string();
      if (!key.done) { out[OPEN] = true; return { value: out, done: false }; }
      space();
      if (eof()) { out[OPEN] = true; return { value: out, done: false }; }
      if (text[at] !== ":") fail("Expected ':' after a key");
      at += 1;
      const item = value();
      // A half-written value: strings and containers show what arrived; a bare number or word waits.
      if (item.value !== undefined && key.value !== "__proto__") out[key.value] = item.value;
      if (!item.done) { out[OPEN] = true; return { value: out, done: false }; }
      space();
      if (!eof() && text[at] !== "," && text[at] !== "}") fail("Expected ',' or '}'");
    }
  };

  const array = () => {
    at += 1;
    const out = [];
    for (;;) {
      space();
      if (eof()) { out[OPEN] = true; return { value: out, done: false }; }
      if (text[at] === "]") { at += 1; return { value: out, done: true }; }
      if (text[at] === ",") { at += 1; continue; }
      const item = value();
      if (item.value !== undefined) out.push(item.value);
      if (!item.done) { out[OPEN] = true; return { value: out, done: false }; }
      space();
      if (!eof() && text[at] !== "," && text[at] !== "]") fail("Expected ',' or ']'");
    }
  };

  try {
    space();
    if (eof()) return { value: null, complete: false, error: null };
    if (text[at] !== "{") fail("A neyvia-ui block holds one JSON object");
    const root = object();
    space();
    return { value: root.value, complete: root.done, error: null, trailing: !eof() };
  } catch (error) {
    if (error instanceof Halt) return { value: null, complete: false, error: { message: error.message, at: error.at } };
    throw error;
  }
}

// ---------------------------------------------------------------- expressions

const FN = {
  round: (x, d = 0) => { const f = 10 ** clampInt(d, 0, 10); return Math.round(num(x) * f) / f; },
  floor: x => Math.floor(num(x)),
  ceil: x => Math.ceil(num(x)),
  abs: x => Math.abs(num(x)),
  sqrt: x => Math.sqrt(num(x)),
  pow: (x, y) => num(x) ** num(y),
  log: x => Math.log(num(x)),
  log10: x => Math.log10(num(x)),
  exp: x => Math.exp(num(x)),
  min: (...xs) => Math.min(...flat(xs).map(num)),
  max: (...xs) => Math.max(...flat(xs).map(num)),
  clamp: (x, lo, hi) => Math.min(num(hi), Math.max(num(lo), num(x))),
  sum: (...xs) => flat(xs).reduce((total, x) => total + num(x), 0),
  avg: (...xs) => { const all = flat(xs); return all.length ? all.reduce((total, x) => total + num(x), 0) / all.length : 0; },
  len: x => (Array.isArray(x) || typeof x === "string" ? x.length : 0),
  range: (a, b, step = 1) => {
    // range(n) is 0..n-1; range(a, b[, step]) runs from a to b inclusive.
    let from = num(a), to = num(b), by = Math.abs(num(step)) || 1;
    if (b === undefined) { to = from - 1; from = 0; }
    const out = [];
    const dir = to >= from ? 1 : -1;
    for (let value = from; dir > 0 ? value <= to + 1e-9 : value >= to - 1e-9; value += by * dir) {
      if (out.length >= MAX_RANGE) break;
      out.push(Math.round(value * 1e9) / 1e9);
    }
    return out;
  },
  if: (cond, a, b) => (cond ? a : b),
  num: x => num(x),
  str: x => display(x),
  fmt: (x, d) => formatNumber(x, d),
  upper: x => display(x).toUpperCase(),
  lower: x => display(x).toLowerCase(),
};
export const FUNCTIONS = Object.freeze(Object.keys(FN));
const MAX_RANGE = 500;
const MAX_STEPS = 50_000;

function clampInt(value, lo, hi) { return Math.max(lo, Math.min(hi, Math.round(num(value)) || 0)); }
function num(value) {
  if (typeof value === "number") return value;
  if (typeof value === "boolean") return value ? 1 : 0;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : NaN;
}
function flat(values) { return values.flatMap(value => (Array.isArray(value) ? value : [value])); }

/** Numbers read as people write them: grouping, at most `digits` decimals (auto when omitted). */
export function formatNumber(value, digits) {
  const n = num(value);
  if (!Number.isFinite(n)) return "—";
  const places = digits === undefined ? (Number.isInteger(n) ? 0 : 2) : clampInt(digits, 0, 10);
  return n.toLocaleString(undefined, { minimumFractionDigits: digits === undefined ? 0 : places, maximumFractionDigits: places });
}

export function display(value) {
  if (value == null) return "";
  if (typeof value === "number") return Number.isFinite(value) ? formatNumber(value) : "—";
  if (typeof value === "boolean") return value ? "Yes" : "No";
  if (Array.isArray(value)) return value.map(display).join(", ");
  if (typeof value === "object") return "";
  return String(value);
}

function tokenize(source) {
  const tokens = [];
  let at = 0;
  while (at < source.length) {
    const char = source[at];
    if (/\s/.test(char)) { at += 1; continue; }
    const rest = source.slice(at);
    let match;
    if ((match = /^(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?/.exec(rest))) { tokens.push({ t: "num", v: Number(match[0]) }); at += match[0].length; continue; }
    if ((match = /^[A-Za-z_][A-Za-z0-9_]*/.exec(rest))) { tokens.push({ t: "id", v: match[0] }); at += match[0].length; continue; }
    if (char === '"' || char === "'") {
      let end = at + 1, out = "";
      while (end < source.length && source[end] !== char) { if (source[end] === "\\" && end + 1 < source.length) end += 1; out += source[end]; end += 1; }
      if (end >= source.length) throw new Error("Unclosed string");
      tokens.push({ t: "str", v: out }); at = end + 1; continue;
    }
    if ((match = /^(?:==|!=|<=|>=|&&|\|\|)/.exec(rest))) { tokens.push({ t: "op", v: match[0] }); at += 2; continue; }
    if ("+-*/%^<>!?:()[],.".includes(char)) { tokens.push({ t: "op", v: char }); at += 1; continue; }
    throw new Error(`Unexpected '${char}'`);
  }
  return tokens;
}

function parseExpression(source) {
  const tokens = tokenize(source);
  let at = 0;
  const peek = value => tokens[at]?.t === "op" && tokens[at].v === value;
  const take = value => { if (!peek(value)) throw new Error(`Expected '${value}'`); at += 1; };
  const binary = (next, ops) => () => {
    let left = next();
    while (tokens[at]?.t === "op" && ops.includes(tokens[at].v)) { const op = tokens[at].v; at += 1; left = { k: "bin", op, a: left, b: next() }; }
    return left;
  };
  const list = close => { const items = []; while (!peek(close)) { items.push(ternary()); if (!peek(close)) take(","); } take(close); return items; };
  const primary = () => {
    const token = tokens[at];
    if (!token) throw new Error("Unexpected end");
    at += 1;
    if (token.t === "num" || token.t === "str") return { k: "lit", v: token.v };
    if (token.t === "id") {
      if (token.v === "true" || token.v === "false") return { k: "lit", v: token.v === "true" };
      if (token.v === "null") return { k: "lit", v: null };
      if (peek("(")) { at += 1; if (!Object.hasOwn(FN, token.v)) throw new Error(`Unknown function ${token.v}`); return { k: "call", f: token.v, args: list(")") }; }
      return { k: "var", n: token.v };
    }
    if (token.v === "(") { const inner = ternary(); take(")"); return inner; }
    if (token.v === "[") return { k: "arr", items: list("]") };
    throw new Error(`Unexpected '${token.v}'`);
  };
  const postfix = () => {
    let node = primary();
    for (;;) {
      if (peek("[")) { at += 1; const index = ternary(); take("]"); node = { k: "get", o: node, i: index }; continue; }
      if (peek(".") && tokens[at + 1]?.t === "id") { node = { k: "get", o: node, i: { k: "lit", v: tokens[at + 1].v } }; at += 2; continue; }
      return node;
    }
  };
  const unary = () => {
    if (peek("-") || peek("+") || peek("!")) { const op = tokens[at].v; at += 1; return { k: "un", op, a: unary() }; }
    return power();
  };
  const power = () => { const base = postfix(); if (peek("^")) { at += 1; return { k: "bin", op: "^", a: base, b: unary() }; } return base; };
  const product = binary(unary, ["*", "/", "%"]);
  const sum = binary(product, ["+", "-"]);
  const compare = binary(sum, ["<", "<=", ">", ">="]);
  const equal = binary(compare, ["==", "!="]);
  const and = binary(equal, ["&&"]);
  const or = binary(and, ["||"]);
  function ternary() {
    const cond = or();
    if (!peek("?")) return cond;
    at += 1;
    const yes = ternary(); take(":");
    return { k: "if", c: cond, a: yes, b: ternary() };
  }
  const tree = ternary();
  if (at < tokens.length) throw new Error("Unexpected text after the expression");
  return tree;
}

const compiled = new Map();
function compile(source) {
  let entry = compiled.get(source);
  if (!entry) {
    try { entry = { tree: parseExpression(source) }; } catch (error) { entry = { error: error.message }; }
    if (compiled.size > 400) compiled.delete(compiled.keys().next().value);
    compiled.set(source, entry);
  }
  return entry;
}

const BLOCKED = new Set(["__proto__", "prototype", "constructor"]);

function run(node, scope, budget) {
  if ((budget.steps += 1) > MAX_STEPS) throw new Error("Too much work");
  switch (node.k) {
    case "lit": return node.v;
    case "var": if (!Object.hasOwn(scope, node.n)) throw new Error(`Unknown name ${node.n}`); return scope[node.n];
    case "arr": return node.items.map(item => run(item, scope, budget));
    case "get": {
      const target = run(node.o, scope, budget), key = run(node.i, scope, budget);
      if (target == null || typeof target !== "object" || BLOCKED.has(String(key)) || !Object.hasOwn(target, key)) return undefined;
      return target[key];
    }
    case "call": return FN[node.f](...node.args.map(arg => run(arg, scope, budget)));
    case "if": return run(node.c, scope, budget) ? run(node.a, scope, budget) : run(node.b, scope, budget);
    case "un": { const value = run(node.a, scope, budget); return node.op === "!" ? !value : node.op === "-" ? -num(value) : num(value); }
    case "bin": {
      if (node.op === "&&") return run(node.a, scope, budget) && run(node.b, scope, budget);
      if (node.op === "||") return run(node.a, scope, budget) || run(node.b, scope, budget);
      const a = run(node.a, scope, budget), b = run(node.b, scope, budget);
      switch (node.op) {
        case "+": return typeof a === "string" || typeof b === "string" ? display(a) + display(b) : num(a) + num(b);
        case "-": return num(a) - num(b);
        case "*": return num(a) * num(b);
        case "/": return num(a) / num(b);
        case "%": return num(a) % num(b);
        case "^": return num(a) ** num(b);
        case "<": return num(a) < num(b);
        case "<=": return num(a) <= num(b);
        case ">": return num(a) > num(b);
        case ">=": return num(a) >= num(b);
        case "==": return a === b || (typeof a !== typeof b && num(a) === num(b));
        case "!=": return !(a === b || (typeof a !== typeof b && num(a) === num(b)));
        default: throw new Error(`Unknown operator ${node.op}`);
      }
    }
    default: throw new Error("Unknown expression");
  }
}

/** Evaluate one expression against `scope`; never throws. */
export function evaluate(source, scope) {
  const entry = compile(String(source));
  if (entry.error) return { error: entry.error };
  try { return { value: run(entry.tree, scope, { steps: 0 }) }; } catch (error) { return { error: error.message }; }
}

/** A prop value: "=expr" is computed, "text {expr}" is interpolated (text props only), anything else is literal. */
export function resolveValue(raw, scope) {
  if (typeof raw !== "string" || !raw.startsWith("=")) return raw;
  const result = evaluate(raw.slice(1), scope);
  return result.error ? undefined : result.value;
}

export function interpolate(raw, scope) {
  if (typeof raw !== "string") return display(raw);
  if (raw.startsWith("=")) return display(resolveValue(raw, scope));
  // Braces that are not an expression of this card are words ("/users/{id}"), so they stay as written.
  return raw.replace(/\{([^{}]+)\}/g, (whole, inner) => {
    const result = evaluate(inner, scope);
    return result.error ? whole : display(result.value);
  });
}

// ---------------------------------------------------------------- block model

const MAX_NODES = 120;
const MAX_ROWS = 200;

/** Read a parsed block into a renderable spec; tolerant of anything missing. */
export function readBlock(parsed) {
  const root = parsed && typeof parsed === "object" && !Array.isArray(parsed) ? parsed : {};
  const initial = {};
  if (root.state && typeof root.state === "object" && !Array.isArray(root.state)) {
    for (const [key, value] of Object.entries(root.state)) {
      if (/^[A-Za-z_][A-Za-z0-9_]*$/.test(key) && !BLOCKED.has(key) && !FN[key]) initial[key] = value;
    }
  }
  let count = 0;
  const nodes = list => (Array.isArray(list) ? list : []).filter(node => {
    if (!node || typeof node !== "object" || Array.isArray(node)) return false;
    count += 1;
    return count <= MAX_NODES;
  });
  return { title: typeof root.title === "string" ? root.title : "", initial,
    // Pause and comparison cards written before 19 Nov put their nodes under "blocks"; read them so saved cards draw.
    ui: nodes(Array.isArray(root.ui) ? root.ui : root.blocks), send: root.send, nodes,
    id: typeof root.id === "string" ? root.id : "", report: REPORTS.has(root.report) ? root.report : null };
}

/** Stable across devices; old blocks have no id, so their message id and position identify them. */
export function cardId(spec, messageKey, at) {
  if (spec.id) return spec.id;
  let hash = 2166136261;
  for (const char of `${messageKey}|${at}|${spec.title}`) hash = Math.imul(hash ^ char.charCodeAt(0), 16777619);
  return `legacy-${(hash >>> 0).toString(16)}`;
}

/** Never expose broken JSON as the only thing a person can read. */
export function fallbackText(source) {
  const labels = [];
  const fields = /"(?:title|text|label|caption)"\s*:\s*("(?:[^"\\]|\\.)*")/g;
  for (const match of String(source || "").matchAll(fields)) {
    try { const value = JSON.parse(match[1]); if (value.trim()) labels.push(value); } catch { /* incomplete string */ }
  }
  return [...new Set(labels)].join(" · ") || "The agent shared a card that could not be displayed. You can reply in the chat.";
}

export function drawable(ui) {
  return (Array.isArray(ui) ? ui : []).some(node => node && CATALOG.includes(node.type)
    && (!["row", "card"].includes(node.type) || drawable(node.ui)));
}

/** Every bound input in the block, in reading order (for defaults and the message to the agent). */
export function inputsOf(ui) {
  const out = [];
  const walk = list => {
    for (const node of Array.isArray(list) ? list : []) {
      if (!node || typeof node !== "object") continue;
      if (INPUT_TYPES.has(node.type) && typeof node.bind === "string") out.push(node);
      if (node.type === "row" || node.type === "card") walk(node.ui);
    }
  };
  walk(ui);
  return out;
}

export function statsOf(ui) {
  const out = [];
  const walk = list => {
    for (const node of Array.isArray(list) ? list : []) {
      if (!node || typeof node !== "object") continue;
      if (node.type === "stat") out.push(node);
      if (node.type === "row" || node.type === "card") walk(node.ui);
    }
  };
  walk(ui);
  return out;
}

/** Options as [{value, label}], from strings, numbers or {value, label} objects (shared by select, choice, chips). */
export function normalizeOptions(list) {
  return (Array.isArray(list) ? list : []).map(option => (
    option && typeof option === "object" ? { value: option.value ?? option.label, label: display(option.label ?? option.value) } : { value: option, label: display(option) }
  )).filter(option => option.value !== undefined && option.value !== null).slice(0, 40);
}

export function optionsOf(node) {
  return normalizeOptions(node?.type === "images" ? node.items : node?.options);
}

/** What a chosen value reads as: option labels (several for multi-select chips), else the value itself. */
export function choiceLabel(options, value) {
  if (Array.isArray(value)) return value.map(item => options.find(option => option.value === item)?.label ?? display(item)).join(", ");
  return options.find(option => option.value === value)?.label ?? display(value);
}

export function defaultFor(node) {
  if (node.type === "slider") return num(node.min) || 0;
  if (node.type === "toggle") return false;
  if (node.type === "chips") return node.multi ? [] : "";
  if (node.type === "select" || node.type === "choice") return optionsOf(node)[0]?.value ?? "";
  if (node.type === "input" && node.kind === "number") return 0;
  return "";
}

/** The block's live state: what the agent set, defaults for unbound inputs, then the person's changes. */
export function scopeFor(spec, changes) {
  const scope = Object.create(null);
  for (const node of inputsOf(spec.ui)) if (/^[A-Za-z_]\w*$/.test(node.bind) && !BLOCKED.has(node.bind)) scope[node.bind] = defaultFor(node);
  Object.assign(scope, spec.initial, changes);
  return scope;
}

/** Rows for a table or chart: literal rows, or `each` + `row` computed per item (x, i). */
export function rowsOf(node, scope) {
  if (typeof node.each === "string" && typeof node.row === "string") {
    const items = resolveValue(node.each, scope);
    if (!Array.isArray(items)) return [];
    return items.slice(0, MAX_ROWS).map((x, i) => {
      const row = resolveValue(node.row, Object.assign(Object.create(null), scope, { x, i }));
      return Array.isArray(row) ? row : [row];
    });
  }
  const rows = resolveValue(node.rows, scope);
  return (Array.isArray(rows) ? rows : []).slice(0, MAX_ROWS).map(row => (Array.isArray(row) ? row.map(cell => resolveValue(cell, scope)) : [resolveValue(row, scope)]));
}

// ---------------------------------------------------------------- send to the agent

function labelOf(node) { return display(node.label || node.bind); }
function unitOf(node) { return typeof node.unit === "string" && node.unit ? ` ${node.unit}` : ""; }

/** The message a "Send to agent" starts: readable lines first, then the exact state as JSON. */
export function sendMessageFor(spec, scope, pick) {
  const title = spec.title || "the panel";
  const state = {};
  for (const key of Object.keys(scope)) if (spec.report && spec.id || Object.hasOwn(spec.initial, key) || inputsOf(spec.ui).some(node => node.bind === key)) state[key] = scope[key];
  const intro = spec.send && typeof spec.send === "object" && typeof spec.send.text === "string"
    ? interpolate(spec.send.text, scope) : `My choices in "${title}":`;
  const lines = [intro];
  for (const node of inputsOf(spec.ui)) {
    const value = scope[node.bind];
    const shown = ["select", "choice", "chips", "images"].includes(node.type) ? choiceLabel(optionsOf(node), value) || "(none)" : display(value);
    lines.push(`- ${labelOf(node)}: ${shown}${typeof value === "number" ? unitOf(node) : ""}`);
  }
  const results = statsOf(spec.ui).filter(node => !node.when || resolveValue(node.when, scope))
    .map(node => `${display(node.label)} ${interpolate(node.value, scope)}${unitOf(node)}`.trim()).filter(Boolean);
  if (results.length) lines.push(`Shown: ${results.join("; ")}`);
  const reply = { neyviaUi: spec.title || null, ...(spec.report && spec.id ? { report: spec.report, id: spec.id } : {}), state };
  if (spec.report && spec.id) reply.pick = { choice: pick === undefined ? (scope.pick ?? state) : pick };
  if (pick !== undefined) lines.push(`Chosen: ${display(pick)}`);
  const json = JSON.stringify(reply);
  return { text: `${lines.join("\n")}\n\n\`\`\`json\n${json}\n\`\`\``, state, reply };
}

export function sendLabel(spec) {
  if (spec.send === false) return null;
  if (typeof spec.send === "string" && spec.send.trim()) return spec.send.trim().slice(0, 40);
  if (spec.send && typeof spec.send === "object" && typeof spec.send.label === "string" && spec.send.label.trim()) return spec.send.label.trim().slice(0, 40);
  return inputsOf(spec.ui).length || spec.send ? "Send to agent" : null;
}

/**
 * Ask the chat's composer to send `text` as the next message (it applies the chat's model, mode and steering).
 * Returns "sent", "drafted" (the box held unsent words or the chat is busy: the text joined the box), or false
 * (no composer for this chat on screen).
 */
export function sendToChat(sessionId, text) {
  if (!sessionId || typeof window === "undefined") return false;
  const detail = { sessionId, text, send: true, handled: false };
  window.dispatchEvent(new CustomEvent("nx:compose", { detail }));
  return detail.handled || false;
}

/**
 * sendToChat, and how it ended: `outcome` resolves to { ok: true } once the chat took the message, or
 * { ok: false, code, message } when it did not (refused, still in the box); null when no composer is on screen.
 */
export function sendToChatAndWait(sessionId, text) {
  if (!sessionId || typeof window === "undefined") return { how: false, outcome: null };
  const detail = { sessionId, text, send: true, handled: false, outcome: null };
  window.dispatchEvent(new CustomEvent("nx:compose", { detail }));
  return { how: detail.handled || false, outcome: detail.outcome };
}
