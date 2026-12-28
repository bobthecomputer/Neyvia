// What Neyvia adds to standard Markdown before and after it is parsed, for a reply on its way and a saved one alike:
// formulas, bold beside Asian punctuation, words in angle brackets, and the direction of each block.

import { connectFormulas } from "./nxTex.js";

// ---------------------------------------------------------------- formulas and bold, on the words themselves

// Markdown takes the backslashes and stars out of a formula, so each one travels through it as a single word: private
// characters around its source in hex. asWritten() gives back any that ended up in code, an address or a title.
const OPEN = "\uE000", CLOSE = "\uE001", JOIN = "\u2060";
const PACKED = /\uE000([di])((?:[0-9a-f]{4})+)\uE001/g;
const pack = (kind, source) => OPEN + kind + Array.from({ length: source.length }, (_, i) => source.charCodeAt(i).toString(16).padStart(4, "0")).join("") + CLOSE;
const unpack = hex => hex.replace(/.{4}/g, code => String.fromCharCode(Number.parseInt(code, 16)));
const asWritten = value => value.includes(OPEN) || value.includes(JOIN) ? value.replace(PACKED, (_, kind, hex) => unpack(hex)).replaceAll(JOIN, "") : value;
const formulaOf = source => source.replace(/^\$`([\s\S]*)`\$$/, "$1").replace(/^(\$\$?|\\[([])([\s\S]*?)(?:\$\$?|\\[)\]])$/, "$2").trim();

// Sums of money, shell names and brackets somebody escaped are not formulas: those read as words, or have no operator.
const OPERATOR = /[\\^_=<>+{}]/;
const reads = body => !OPERATOR.test(body) && /\p{L}{2,}[^\p{L}]+\p{L}{2,}|^[\d.,]+\s+\p{L}{2,}/u.test(body);
// Two plain words in a row, once the commands and their words are aside: a sentence, whatever signs stand around it.
const prose = body => /\p{L}{3,}[\s,;:.]+\p{L}{2,}/u.test(body.replace(/\\(?:text\w*|mbox|(?:short)?intertext|operatorname\*?|math\w+|label|tag\*?|begin|end|ce)\s*\{[^{}]*\}/g, " 0 ").replace(/\\[A-Za-z]+/g, " 0 "));
const isTex = body => /\\[A-Za-z]|\^\S|_\{/.test(body);
const isName = body => /^\p{L}(?:_\w)?'*$/u.test(body);
const isFormula = {
  "$$": body => Boolean(body.trim()) && !reads(body),
  // A triangle ABC is a formula; (foo) with its brackets escaped is not.
  "\\(": body => Boolean(body.trim()) && !reads(body) && (OPERATOR.test(body) || !/\p{L}{3,}/u.test(body) || /^\s*\p{Lu}{3,4}'*\s*$/u.test(body)),
  // \[1\] and \[a link\] are brackets somebody escaped; \[ x \], with room inside, is a formula.
  "\\[": body => OPERATOR.test(body) || /\d\s*[-*/]\s*\d/.test(body) || /^\s*\p{L}'*\s*\(.*\)\s*$/su.test(body) || /^\s+\S[\s\S]*\s$/.test(body) && !/\p{L}{3,}/u.test(body),
  "$": (body, before, after) => {
    // The spaces of "$ x^2 $" are allowed on both sides, and only around what is certainly LaTeX.
    if (/^\s|\s$/.test(body) && !(/^\s[\s\S]*\s$/.test(body) && isTex(body) && !prose(body)) || reads(body)) return false;
    if (body.includes("\n") && !(/[\\^_=]/.test(body) && !prose(body))) return false;
    if (/[A-Za-z_$\\]/.test(before) || /\d/.test(before) && !(/^[\p{L}\\]/u.test(body) && (isTex(body) || isName(body)))) return false;
    if (/^[\d{]/.test(after)) return false;
    // "$x$s", "$n$ième" and "设$x$为": letters may follow a formula. After $HOME/ they are the next shell name.
    return !/^\p{Script=Latin}/u.test(after) || /^(?:th|st|nd|rd|s)(?![\p{L}])/u.test(after) || isName(body) || isTex(body) && !/[-=+*/<>:,.]$/.test(body);
  },
};
const ENVIRONMENTS = "(?:equation|align|gather|alignat|flalign|multline|eqnarray|displaymath|math|subequations|CD|aligned|gathered|split|cases|array|[pbvBV]?matrix)";
// In the order they are tried at each place: code stays code, GitHub's $`…`$, an escaped backslash is no opener, then the
// four forms. A formula on lines of its own may have empty lines in it. An environment needs no dollars around it.
const PIECES = new RegExp([
  /(?<!`)(?<ticks>`+)(?!`)[\s\S]*?[^`]\k<ticks>(?!`)/, /\$`(?<quoted>[^`\n]+)`\$/, /\\\\/,
  /\$\$(?<dollars>(?:(?!\n\s*\n)[\s\S])+?)\$\$/, /\$\$(?<dollarLines>[ \t]*\n(?:(?!\$\$)[\s\S]){1,6000}?\n[ \t>]*)\$\$(?=[ \t]*(?:\n|$))/,
  /\\\[(?<square>(?:(?!\n\s*\n)[\s\S])+?)\\\]/, /\\\[(?<squareLines>[ \t]*\n(?:(?!\\\[)[\s\S]){1,6000}?\n[ \t>]*)\\\](?=[ \t]*(?:\n|$))/,
  /\\\((?<round>(?:(?!\n\s*\n)[\s\S])+?)\\\)/, new RegExp(`\\\\begin\\{(?<environment>${ENVIRONMENTS}\\*?)\\}[\\s\\S]{1,8000}?\\\\end\\{\\k<environment>\\}`),
  /\\(?:eqref|ref|[cC]ref|autoref)\{(?<reference>[^{}\n]+)\}/, /\\[\s\S]/, /\$(?<dollar>(?:\\.|[^$\\\n]|\n(?![ \t>]*\n))+)(?=\$)/,
].map(piece => piece.source).join("|"), "g");

const CJK = "\\p{Script=Han}\\p{Script=Hiragana}\\p{Script=Katakana}\\p{Script=Hangul}\\u3000-\\u303f\\uff00-\\uffef";
const EMPHASIS = new RegExp(`(\\*{1,3})(?![\\s*])([^*\\n]*[^\\s*])\\1(?!\\*)`, "g");
const beside = new RegExp(`[${CJK}]`, "u"), mark = /[\p{P}\p{S}]/u;
// Markdown only closes bold after a full stop when a space follows, and Japanese and Chinese put none there.
const emphasis = text => !text.includes("*") || !beside.test(text) ? text : text.replace(EMPHASIS, (whole, stars, words, at) => {
  const points = Array.from(words), before = text[at - 1] || "", after = text[at + whole.length] || "";
  const start = mark.test(points[0]) && beside.test(before) ? JOIN : "", end = mark.test(points.at(-1)) && beside.test(after) ? JOIN : "";
  return start || end ? stars + start + words + end + stars : whole;
});

/** What a match is: the formula inside it and whether it stands on its own line, or null for words and code. */
function formulaAt(match, text, from, labels) {
  const { quoted, dollars, dollarLines, square, squareLines, round, environment, reference, dollar } = match.groups;
  if (quoted != null) return { kind: "i" };
  if (environment) return { kind: environment === "math" ? "i" : "d" };
  if (reference != null) return labels.has(reference) ? { kind: "i" } : null;
  if (dollarLines != null || squareLines != null) return prose(dollarLines ?? squareLines) ? null : { kind: "d" };
  const form = dollars != null ? "$$" : square != null ? "\\[" : round != null ? "\\(" : dollar != null ? "$" : "";
  if (!form) return null;
  const end = match.index + match[0].length + (form === "$" ? 1 : 0);
  // Two formulas may touch: the dollar before this one closed the last.
  const before = match.index === from ? "" : text[match.index - 1] || "";
  return isFormula[form](dollars ?? square ?? round ?? dollar, before, text.slice(end, end + 6)) ? { kind: form === "$$" || form === "\\[" ? "d" : "i", end } : null;
}

function words(text, labels) {
  let out = "", from = 0;
  const plain = until => emphasis(text.slice(from, until));
  PIECES.lastIndex = 0;
  for (let match; (match = PIECES.exec(text));) {
    const [whole] = match, at = match.index;
    if (match.groups.ticks) { out += plain(at) + whole; from = PIECES.lastIndex; continue; }
    const formula = formulaAt(match, text, from, labels);
    if (!formula) {
      if (!/^\\[\\\s\S]$/.test(whole)) PIECES.lastIndex = at + (whole[0] === "$" && whole[1] !== "$" ? 1 : 2);
      continue;
    }
    const end = formula.end ?? at + whole.length, line = text.slice(text.lastIndexOf("\n", at - 1) + 1, at);
    // In a quotation every line starts with >, which is not part of the formula.
    const source = text.slice(at, end).replace(/^[ \t]*>/.test(line) ? /\n[ \t]*(?:>[ \t]?)+/g : /$^/, "\n");
    out += plain(at) + pack(formula.kind, source);
    from = PIECES.lastIndex = end;
  }
  return out + plain(text.length);
}

/** The source Markdown is given. Fenced code keeps every character; most replies come back unchanged at once. */
export function prepareMarkdown(text) {
  const value = String(text ?? "");
  if (!/\$|\\(?:[([]|begin\{)/.test(value) && !(value.includes("*") && beside.test(value))) return value;
  const labels = new Set([...value.matchAll(/\\label\s*\{([^{}]*)\}/g)].map(match => match[1]));
  let out = "", part = "", fence = "";
  for (const line of value.split(/(?<=\n)/)) {
    const edge = /^[ \t>]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*(`{3,}|~{3,})(.*)/.exec(line);
    if (fence) {
      out += line;
      if (edge && edge[1][0] === fence[0] && edge[1].length >= fence.length && !edge[2].trim()) fence = "";
    } else if (edge && !(edge[1][0] === "`" && edge[2].includes("`"))) {
      out += words(part, labels) + line; part = ""; fence = edge[1];
    } else part += line;
  }
  return out + words(part, labels);
}

/** The formulas of a text that is shown as it was typed (a sent message): its words, and { tex, display, source }. */
export function formulaPieces(text) {
  const value = String(text ?? "");
  if (!/\$|\\(?:[([]|begin\{)/.test(value)) return [value];
  const out = formulas(prepareMarkdown(value).replaceAll(JOIN, ""));
  connect(out.filter(node => node.type === "formula"));
  return out.map(node => (node.type === "formula" ? { ...node.data.hProperties, source: node.data.hChildren[0].value } : node.value));
}

const blank = value => " ".repeat(value.length);
/** Where a formula still being written starts, or -1: it shows once it can be drawn. `text` is prepared, so a closed pair
 *  still in it was no formula. Only the last paragraph, from `start`, can hold one inside a sentence. */
export function openFormula(text, start = 0) {
  const syntax = text.replace(/(`+)[\s\S]*?\1/g, blank).replace(/\\\\/g, "  ");
  const starts = [], add = at => { if (at >= 0 && text.length - at < 8000 && !prose(text.slice(at + 2))) starts.push(at); };
  for (const [open, close] of [["\\[", "\\]"], ["\\(", "\\)"]]) {
    const at = syntax.lastIndexOf(open);
    if (at >= start && !syntax.includes(close, at)) add(at);
  }
  if (syntax.slice(start).split("$$").length % 2 === 0) add(syntax.lastIndexOf("$$"));
  // On a line of its own it may have empty lines in it, so it can have started paragraphs ago.
  const alone = [...syntax.matchAll(/^[ \t>]*(?:(?:[-*+]|\d{1,9}[.)])[ \t]+)*(\$\$|\\\[)[ \t]*$/gm)].at(-1);
  if (alone) { const at = alone.index + alone[0].lastIndexOf(alone[1]); if (!syntax.includes(alone[1] === "$$" ? "$$" : "\\]", at + 2)) add(at); }
  const environment = [...syntax.matchAll(new RegExp(`\\\\begin\\{(${ENVIRONMENTS}\\*?)\\}`, "g"))].find(match => !syntax.includes(`\\end{${match[1]}}`, match.index));
  if (environment) add(environment.index);
  // "$2x" is a formula on its way; "$20" and "$2M" are money.
  const inline = /(?:^|[^\w$\\])\$(?=[^\s$\d]|\d+(?:[a-jln-z](?![a-z])|[\\^_]))[^$\n]*$/.exec(syntax.slice(start));
  if (!starts.length && inline && syntax.length - start - inline.index < 160) starts.push(syntax.indexOf("$", start + inline.index));
  return starts.length ? Math.min(...starts) : -1;
}

// ---------------------------------------------------------------- the parsed message

const TAGS = new Set(("a abbr address article aside audio b base bdi bdo big blockquote body br button canvas caption center cite code col colgroup "
  + "data datalist dd del details dfn dialog div dl dt em embed fieldset figcaption figure font footer form h1 h2 h3 h4 h5 h6 head header hr html i "
  + "iframe img input ins kbd label legend li link main map mark menu meta meter nav nobr noscript object ol optgroup option output p param picture pre "
  + "progress q rp rt ruby s samp section select small source span strike strong sub summary sup svg table tbody td template textarea tfoot th thead "
  + "time title tr track tt u ul var video wbr think thinking analysis").split(" "));
const VOID = new Set("br hr img input wbr source col meta link base embed param track".split(" "));
const NEW_LINE = /^(?:address|article|aside|blockquote|br|dd|details|div|dl|dt|figure|figcaption|footer|h[1-6]|header|hr|li|ol|p|pre|section|summary|table|tr|ul)$/;
const TAG = /<!--[\s\S]*?-->|<(\/?)([A-Za-z][\w:-]*)([^<>]*)>/g;
const ENTITIES = { amp: "&", lt: "<", gt: ">", quot: "\"", "#39": "'", apos: "'", nbsp: "\u00a0" };
// <Button> and <T> are a component and a type somebody wrote about, not a tag.
const isTag = name => TAGS.has(name) || name.length > 1 && name === name.toUpperCase() && TAGS.has(name.toLowerCase());
const lines = value => value.split("\n").flatMap((part, index) => [...(index ? [{ type: "break" }] : []), ...(part ? [{ type: "text", value: part }] : [])]);

/** The words of a block of HTML: its tags go, their text stays, and a name in brackets that is no tag stays as written. */
function blockWords(value) {
  if (/^\s*<(?:script|style)\b/i.test(value)) return value.trim();
  if (/^\s*<(?:think|thinking|analysis)\b/i.test(value)) return "";   // a local model's own notes were never shown
  return value.replace(/\s*\n\s*/g, " \n").replace(TAG, (whole, close, name, rest, at, all) => {
    if (!name) return "";
    // "<div> is the wrapper": the sentence is about the tag.
    if (!isTag(name) || !close && /^ [^\s<]/.test(all.slice(at + whole.length)) && !all.includes(`</${name}`, at)) return whole;
    return NEW_LINE.test(name.toLowerCase()) ? "\u0000" : "";
  }).replace(/\s+/g, " ").replaceAll("\u0000", "\n")
    .replace(/&(#39|\w+);/g, (whole, name) => ENTITIES[name] || whole).split("\n").map(line => line.trim()).filter(Boolean).join("\n");
}

function inlineHtml(children) {
  const open = [], paired = new Set();
  children.forEach((child, index) => {
    const tag = child.type === "html" && /^<(\/?)([A-Za-z][\w:-]*)/.exec(child.value);
    if (!tag || !isTag(tag[2])) return;
    const name = tag[2].toLowerCase();
    if (VOID.has(name) || /\/>$/.test(child.value)) { paired.add(index); return; }
    if (!tag[1]) { open.push([name, index]); return; }
    const at = open.findLastIndex(row => row[0] === name);
    if (at < 0) return;
    paired.add(open[at][1]).add(index); open.length = at;
  });
  return children.flatMap((child, index) => {
    if (child.type !== "html") return [child];
    if (/^<!--/.test(child.value)) return [];
    if (/^<br\b/i.test(child.value)) return [{ type: "break" }];
    // A pair such as <kbd>K</kbd> formats its words, which stay. A tag on its own is one the sentence talks about.
    return paired.has(index) ? [] : [{ type: "text", value: child.value }];
  });
}

// A web address in Asian text has no space after it: it ends at the first full-width mark, and at a bracket it did not open.
const FULL_WIDTH = /[\u3001\u3002\u3008-\u3011\uff01\uff08\uff09\uff0c\uff1a\uff1b\uff1f]/;
function bareAddress(node) {
  const text = node.children?.length === 1 && node.children[0].type === "text" ? node.children[0].value : "";
  const cut = text ? text.search(FULL_WIDTH) : -1;
  if (cut < 1 || !(node.url === text || node.url === `http://${text}`)) return [node];
  let end = cut;
  while (/[)\].,:;!?'"*_~]/.test(text[end - 1]) && !(text[end - 1] === ")" && text.slice(0, end).split("(").length >= text.slice(0, end).split(")").length)) end -= 1;
  return [{ ...node, url: node.url.slice(0, node.url.length - (text.length - end)), children: [{ type: "text", value: text.slice(0, end) }] }, { type: "text", value: text.slice(end) }];
}

function formulas(value) {
  const out = [];
  let from = 0;
  for (const match of value.matchAll(PACKED)) {
    if (match.index > from) out.push({ type: "text", value: value.slice(from, match.index) });
    const source = unpack(match[2]);
    out.push({ type: "formula", data: { hName: "nx-formula", hProperties: { tex: formulaOf(source), display: match[1] === "d" ? "true" : undefined }, hChildren: [{ type: "text", value: source }] } });
    from = match.index + match[0].length;
  }
  if (from < value.length) out.push({ type: "text", value: value.slice(from) });
  return out;
}

/** Definitions, numbers and references work across one message (nxTex.js). */
function connect(nodes) {
  if (!nodes.some(node => node.data.hProperties.tex.includes("\\"))) return;
  connectFormulas(nodes.map(node => node.data.hProperties.tex)).forEach((tex, index) => { nodes[index].data.hProperties.tex = tex; });
}

const FLOW = new Set(["root", "blockquote", "listItem", "footnoteDefinition"]);
/** Formulas, line breaks and words in angle brackets, once Markdown has read the message. Nothing is ever run as HTML. */
export function remarkMessage() {
  let found = [];
  const walk = node => {
    if (!node.children) return;
    if (FLOW.has(node.type)) node.children = node.children.flatMap(child => {
      if (child.type === "code" && child.lang === "math" && child.value.trim()) return [{ type: "paragraph", children: [{ type: "text", value: pack("d", `$$${child.value}$$`) }] }];
      if (child.type !== "html") return [child];
      const text = blockWords(child.value);
      return text ? [{ type: "paragraph", children: lines(text) }] : [];
    });
    else if (node.children.some(child => child.type === "html")) node.children = inlineHtml(node.children);
    node.children = node.children.flatMap(child => {
      for (const key of ["value", "url", "alt", "title", "lang", "meta"]) {
        if ((key !== "value" || child.type !== "text") && typeof child[key] === "string") child[key] = asWritten(child[key]);
      }
      if (child.type === "text") {
        const value = child.value.replaceAll(JOIN, "");
        if (value.includes(OPEN)) { const row = formulas(value); found.push(...row.filter(part => part.type === "formula")); return row; }
        return value === child.value ? [child] : [{ ...child, value }];
      }
      walk(child);
      return child.type === "link" ? bareAddress(child) : [child];
    });
  };
  return tree => { found = []; walk(tree); connect(found); };
}

// ---------------------------------------------------------------- reading direction

const STRONG = /\p{L}/u, RIGHT_TO_LEFT = /[\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufefc]/;
const BLOCKS = new Set("p h1 h2 h3 h4 h5 h6 ul ol li blockquote table td th".split(" "));
/** The direction of a block's first letter, code aside ("" when it has none), as dir="auto" decides it; a list and its
 *  lines agree this way, which "auto" alone does not give. */
function direction(node) {
  if (node.type === "text") { const letter = STRONG.exec(node.value); return letter ? RIGHT_TO_LEFT.test(letter[0]) ? "rtl" : "ltr" : ""; }
  if (["code", "pre", "nx-formula"].includes(node.tagName)) return "";
  for (const child of node.children || []) { const found = direction(child); if (found) return found; }
  return "";
}
/** Arabic and Hebrew blocks read from the right; an English message is left exactly as it was. */
export function rehypeDirection() {
  const walk = (node, around) => {
    for (const child of node.children || []) {
      if (child.type !== "element") continue;
      let inside = around;
      if (BLOCKS.has(child.tagName)) inside = direction(child) || around;
      else if (["code", "pre", "nx-formula"].includes(child.tagName)) inside = "ltr";
      if (inside !== around) child.properties = { ...child.properties, dir: inside };
      walk(child, inside);
    }
  };
  return tree => walk(tree, "ltr");
}
