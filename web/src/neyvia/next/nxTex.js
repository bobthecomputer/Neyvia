// LaTeX as people and models write it, made ready for KaTeX: the commands KaTeX does not know, definitions, labels and
// numbers. No React and no KaTeX import here, so the tests and the parser can use it too.

/** Where the {group} that opens at `at` ends (the place after its bracket), or -1. */
function groupEnd(tex, at) {
  let depth = 0;
  for (let i = at; i < tex.length; i += 1) {
    if (tex[i] === "\\") i += 1;
    else if (tex[i] === "{") depth += 1;
    else if (tex[i] === "}" && !(depth -= 1)) return i + 1;
  }
  return -1;
}
/** Every `command{group}`, rewritten. `command` is a global pattern that stops before the bracket. */
function eachGroup(tex, command, rewrite) {
  let out = "", from = 0;
  for (const match of tex.matchAll(command)) {
    if (match.index < from) continue;
    const start = match.index + match[0].length, end = tex[start] === "{" ? groupEnd(tex, start) : -1;
    if (end < 0) continue;
    out += tex.slice(from, match.index) + rewrite(tex.slice(start + 1, end - 1), match);
    from = end;
  }
  return out + tex.slice(from);
}
const TEXT = /\\(?:text(?:rm|bf|it|sf|tt|md|up|normal)?|mbox|hbox|fbox|emph)\s*(?=\{)/g;
/** The formula part and the words inside \text{…}, each through its own rewrite. */
function parts(tex, math, words) {
  const kept = [];
  const rest = eachGroup(tex, TEXT, (body, match) => `\u0001${kept.push(`${match[0].trim()}{${words(body)}}`) - 1}\u0002`);
  return math(rest).replace(/\u0001(\d+)\u0002/g, (_, index) => kept[index]);
}

// ---------------------------------------------------------------- definitions, labels and numbers of one message

const NAMED = /\\(newcommand|renewcommand|providecommand|DeclareMathOperator)(\*?)\s*(?:\{\s*(\\(?:[A-Za-z]+|.))\s*\}|(\\[A-Za-z]+))\s*((?:\[[^\]]*\]\s*)*)(?=\{)/g;
const DEF = /\\g?def\s*(\\[A-Za-z]+)\s*((?:#\d)*)\s*(?=\{)/g;
/** The definitions in a formula, in a form KaTeX takes twice without complaint, and the formula without them. */
export function splitDefinitions(tex) {
  if (!/\\(?:(?:re)?newcommand|providecommand|DeclareMathOperator|g?def)(?![A-Za-z])/.test(tex)) return { definitions: "", rest: tex };
  let definitions = "";
  const rest = eachGroup(eachGroup(tex, NAMED, (body, [, kind, star, braced, plain, args]) => {
    const name = braced || plain, meaning = kind === "DeclareMathOperator" ? `\\operatorname${star}{${body}}` : body;
    definitions += `\\providecommand{${name}}{}\\renewcommand{${name}}${args.trim()}{${meaning}}`;
    return "";
  }), DEF, (body, [, name, args]) => { definitions += `\\def${name}${args}{${body}}`; return ""; });
  return { definitions, rest };
}

/** The rows of an environment's body, split where a \\ is its own and not a nested matrix's. */
function rows(body) {
  const out = [];
  let depth = 0, from = 0;
  for (const match of body.matchAll(/\\\\|\\begin\{|\\end\{[^{}]*\}|\\[\s\S]|[{}]/g)) {
    if (match[0] === "\\begin{") depth += 2;   // its name's own bracket closes one
    else if (match[0].startsWith("\\end{")) depth -= 1;
    else if (match[0] === "{") depth += 1;
    else if (match[0] === "}") depth -= 1;
    else if (match[0] === "\\\\" && !depth) { out.push(body.slice(from, match.index)); from = match.index + 2; }
  }
  return [...out, body.slice(from)];
}
const LABEL = /\\label\s*\{([^{}]*)\}/g, TAG = /\\tag\*?\s*\{([^{}]*)\}/;
const REFERENCE = /\\(eqref|ref|[cC]ref|autoref)\s*\{([^{}]*)\}/g;
/** One message's formulas together: what one defines, a later one may use, and a reference shows its equation's number.
 *  The numbers are those KaTeX counts beside equation, align and gather. */
export function connectFormulas(list) {
  let defined = "", count = 0;
  const numbers = new Map(), before = [];
  for (const tex of list) {
    before.push(defined);
    const { definitions, rest } = splitDefinitions(tex);
    if (definitions && defined.length < 20000) defined += definitions;
    const [, name, body] = /^\s*\\begin\{(equation|align|gather|alignat|flalign|eqnarray)\}([\s\S]*)\\end\{\1\}\s*$/.exec(rest) || [];
    const lines = !name ? [rest] : name === "equation" ? [body] : rows(body);
    if (name && lines.length > 1 && !lines.at(-1).trim()) lines.pop();
    for (const line of lines) {
      const tag = TAG.exec(line)?.[1] || (name && !/\\(?:notag|nonumber)(?![A-Za-z])/.test(line) ? String(count += 1) : "");
      if (tag) for (const [, label] of line.matchAll(LABEL)) numbers.set(label, tag);
    }
  }
  return list.map((tex, index) => before[index] + tex.replace(REFERENCE, (_, kind, label) => {
    const words = (numbers.get(label) || label.replace(/^\w+:/, "")).replace(/[_#&%$^~\\{}]/g, " ").trim();
    return kind === "eqref" ? `\\text{(${words})}` : `\\text{${words}}`;
  }));
}

// ---------------------------------------------------------------- numbers with units

const UNIT = Object.fromEntries(("meter m metre m gram g second s ampere A kelvin K mole mol candela cd hertz Hz newton N pascal Pa joule J watt W coulomb C volt V "
  + "farad F ohm \\Omega siemens S weber Wb tesla T henry H lumen lm lux lx becquerel Bq gray Gy sievert Sv liter L litre L minute min hour h day d tonne t bar bar "
  + "electronvolt eV percent \\% degree ^\\circ degreeCelsius ^\\circ\\mathrm{C} celsius ^\\circ\\mathrm{C} angstrom \\text{Å} decibel dB atm atm "
  + "kg kg km km cm cm mm mm nm nm ms ms").split(" ").reduce((all, word, index, list) => (index % 2 ? all : [...all, [word, list[index + 1]]]), []));
const PREFIX = { pico: "p", nano: "n", micro: "\\mu ", milli: "m", centi: "c", deci: "d", hecto: "h", kilo: "k", mega: "M", giga: "G", tera: "T", femto: "f", peta: "P" };
const number = value => value.trim().replace(/^([+-]?[\d.,]*)[eE]([+-]?\d+)$/, (_, front, power) => `${front}${front ? "\\times " : ""}10^{${power}}`);
function unit(value) {
  if (!value.includes("\\")) return `\\mathrm{${value.replace(/(?<=[A-Za-z\d}])[.~](?=[A-Za-z])/g, "\\cdot ")}}`;
  const out = [];
  let prefix = "", power = 1, sign = 1;
  for (const [, name] of value.matchAll(/\\([A-Za-z]+)/g)) {
    if (name === "per") sign = -1;
    else if (name === "square" || name === "cubic") power = name === "square" ? 2 : 3;
    else if (name === "squared" || name === "cubed") { if (out.length) out.at(-1).power *= name === "squared" ? 2 : 3; }
    else if (PREFIX[name]) prefix = PREFIX[name];
    else { out.push({ words: UNIT[name] || name, prefix, power: sign * power }); prefix = ""; power = 1; sign = 1; }
  }
  return out.map(row => `${row.words.startsWith("^") ? `{}${row.words}` : `\\mathrm{${row.prefix}${row.words}}`}${row.power === 1 ? "" : `^{${row.power}}`}`).join("\\,");
}
const units = tex => !/\\(?:SI|si|qty|unit|num|ang)(?![A-Za-z])/.test(tex) ? tex
  : tex.replace(/\\(?:SI|qty)\s*(?:\[[^\]]*\]\s*)?\{([^{}]*)\}\s*\{((?:[^{}]|\{[^{}]*\})*)\}/g, (_, value, name) => `{${number(value)}${/^\\(?:degree|percent)$/.test(name.trim()) ? "" : "\\,"}${unit(name)}}`)
    .replace(/\\(?:si|unit)\s*\{((?:[^{}]|\{[^{}]*\})*)\}/g, (_, name) => `{${unit(name)}}`)
    .replace(/\\num\s*\{([^{}]*)\}/g, (_, value) => `{${number(value)}}`).replace(/\\ang\s*\{([^{}]*)\}/g, "{$1^\\circ}");

// ---------------------------------------------------------------- one formula

const RENAMED = { flalign: "align", "flalign*": "align*", multline: "gathered", "multline*": "gathered", displaymath: "gathered", math: "gathered", tabularx: "tabular" };
const smallCaps = body => body.replace(/\p{Ll}+/gu, word => `{\\footnotesize ${word.toUpperCase()}}`);
/** A text table's cells are words, where KaTeX only knows tables of formulas. */
const tabular = tex => tex.replace(/\\begin\{tabular\}\s*(?:\[[^\]]*\])?\s*(\{(?:[^{}]|\{[^{}]*\})*\})([\s\S]*?)\\end\{tabular\}/g, (_, columns, body) =>
  `\\begin{array}${columns.replace(/[pmbX](?:\{[^{}]*\})?/g, "l").replace(/@\{[^{}]*\}/g, "")}${rows(body).map(row => row.split(/(?<!\\)&/).map(cell => {
    const [, lines, words] = /^((?:\s|\\hline)*)([\s\S]*?)\s*$/.exec(cell);
    return `${lines}${words ? `\\text{${words}}` : ""}`;
  }).join("&")).join("\\\\")}\\end{array}`);

/** The old three-column eqnarray, as the align it stands for: with its numbers. */
const eqnarray = tex => tex.replace(/\\begin\{eqnarray(\*?)\}([\s\S]*?)\\end\{eqnarray\1\}/g, (_, star, body) => `\\begin{align${star}}${rows(body).map(row => {
  const [left, middle, ...right] = row.split(/(?<!\\)&/);
  return middle == null ? row : `${left}&${middle}${right.join(" ")}`;
}).join("\\\\")}\\end{align${star}}`);

/** The source KaTeX is given. */
export function readyTex(tex) {
  const { definitions, rest } = splitDefinitions(tex.replace(/&(lt|gt|amp|nbsp);/g, (_, name) => ({ lt: "<", gt: ">", amp: "&", nbsp: " " })[name]));
  // A % starts a comment in LaTeX; in an answer it is nearly always a percentage somebody forgot to escape.
  const percent = value => value.replace(/(?<!\\)%/g, (sign, at) => (!value.includes("\n") || /\d\s?$/.test(value.slice(0, at)) ? "\\%" : sign));
  let out = tabular(eqnarray(rest).replace(/\\(?:toprule|midrule|bottomrule)(?![A-Za-z])/g, "\\hline "))
    .replace(/\\(begin|end)\{(?:subequations|center|document)\}/g, "")
    // The double-struck 1 of an indicator is not in KaTeX's fonts, which would print a plain 1.
    .replace(/\\(?:mathbb|mathbbm|mathds|symbb)\s*(?:\{\s*1\s*\}|1)/g, "{1\\mkern-4.5mu\\mathrm{l}}")
    .replace(/\\(begin|end)\{([a-z]+\*?)\}/g, (whole, edge, name) => (RENAMED[name] ? `\\${edge}{${RENAMED[name]}}` : whole))
    .replace(/\\(?:label|vspace\*?|vskip)\s*\{[^{}]*\}|\\(?:noindent|centering|allowdisplaybreaks|displaybreak|qedhere|hfill|smallskip|medskip|bigskip)(?![A-Za-z])/g, " ");
  out = eachGroup(eachGroup(out, /\\(?:short)?intertext\s*(?=\{)/g, body => `\\text{${body}}\\notag\\\\`), /\\textsc\s*(?=\{)/g, body => `\\text{${smallCaps(body)}}`);
  out = parts(out, math => percent(units(math)).replace(/(?<!\\)#/g, "\\#").replace(/[\u2019\u2032]/g, "'").replace(/\u2033/g, "''"),
    words => percent(words).split(/((?<!\\)\$(?:\\.|[^$\\])*\$)/).map((part, index) => (index % 2 ? part : part.replace(/(?<!\\)[_#&]/g, "\\$&").replace(/(?<!\\)\^/g, "\\textasciicircum "))).join(""));
  return definitions + out;
}

/** Written between single dollars, but it can only stand on a line of its own. */
export const needsOwnLine = tex => /\\tag\*?\s*\{|\\begin\{(?:equation|align|gather|alignat|flalign|eqnarray|multline|CD)\*?\}/.test(tex);
export const isChemistry = tex => /\\(?:ce|pu)\s*\{/.test(tex);

const read = context => context.consumeArg().tokens.map(token => (/^\\[A-Za-z]+$/.test(token.text) ? `${token.text} ` : token.text)).reverse().join("");
const next = context => { context.consumeSpaces(); return context.future().text; };
// \dv{f}{x}, \dv[2]{f}{x}, \dv{x} and, for partial ones, \pdv{f}{x}{y}.
const derivative = d => context => {
  let order = "";
  if (next(context) === "[") { context.popToken(); while (context.future().text !== "]" && context.future().text !== "EOF") order += context.popToken().text; context.popToken(); }
  const args = [];
  while (args.length < (d === "\\partial " ? 3 : 2) && next(context) === "{") args.push(read(context));
  const power = order ? `^{${order}}` : "";
  if (args.length < 2) return `\\frac{${d}${power}}{${d}${args[0] || ""}${power}}`;
  return args.length === 3 ? `\\frac{${d}^{2}${args[0]}}{${d}${args[1]}\\,${d}${args[2]}}` : `\\frac{${d}${power}${args[0]}}{${d}${args[1]}${power}}`;
};
// \abs{x} and \abs*{x}: the bars grow with what is between them.
const between = (left, right) => context => { if (context.future().text === "*") context.popToken(); return `\\left${left} ${read(context)}\\right${right} `; };
const MACROS = {
  "\\mbox": "\\text", "\\emph": "\\textit", "\\ensuremath": "{#1}", "\\bold": "\\mathbf", "\\symbf": "\\mathbf", "\\symbb": "\\mathbb",
  "\\mathbbm": "\\mathbb", "\\mathds": "\\mathbb", "\\vect": "\\vec", "\\widebar": "\\overline", "\\mathlarger": "{\\large #1}",
  "\\nicefrac": "{{}^{#1}\\mkern-3mu/\\mkern-2mu{}_{#2}}", "\\sfrac": "{{}^{#1}\\mkern-3mu/\\mkern-2mu{}_{#2}}", "\\textsuperscript": "{}^{\\text{#1}}", "\\textsubscript": "{}_{\\text{#1}}",
  "\\indep": "\\mathrel{\\perp\\mkern-10mu\\perp}", "\\independent": "\\indep", "\\qed": "\\square", "\\celsius": "{}^\\circ\\mathrm{C}", "\\perthousand": "\\text{‰}", "\\euro": "\\text{€}", "\\texteuro": "\\text{€}",
  "\\abs": between("|", "|"), "\\norm": between("\\lVert", "\\rVert"),
  "\\ceil": "\\left\\lceil #1\\right\\rceil", "\\floor": "\\left\\lfloor #1\\right\\rfloor", "\\inner": "\\left\\langle #1, #2\\right\\rangle",
  "\\dd": context => { let order = ""; if (next(context) === "[") { context.popToken(); while (!["]", "EOF"].includes(context.future().text)) order += context.popToken().text; context.popToken(); } return `\\,\\mathrm{d}${order ? `^{${order}}` : ""}`; },
  "\\differential": "\\mathrm{d}", "\\dv": derivative("\\mathrm{d}"), "\\pdv": derivative("\\partial "), "\\qty": "", "\\vb": "\\mathbf{#1}", "\\va": "\\vec{\\mathbf{#1}}", "\\vu": "\\hat{\\mathbf{#1}}",
  "\\grad": "\\nabla", "\\divergence": "\\nabla\\cdot", "\\curl": "\\nabla\\times", "\\laplacian": "\\nabla^2", "\\comm": "\\left[#1, #2\\right]", "\\ev": "\\left\\langle #1\\right\\rangle", "\\expval": "\\left\\langle #1\\right\\rangle",
};

const OPERATORS = /^\\(?:rank|rk|supp|tr|Tr|diag|sgn|sign|Var|Cov|Corr|id|Id|Hom|End|Aut|im|coker|span|dist|diam|vol|conv|cl|lcm|erf|Res|ord|Gal|Spec|softmax|rot|sinc|codim|nullity|ran|dom|graph|epi|prox)$/;
const drawn = new Map();
/** The formula as HTML, or "" when it cannot be drawn: then its source is shown, never a wrong formula. */
export function drawTex(katex, tex, display) {
  const key = `${display ? "d" : "i"}${isChemistry(tex) ? "c" : ""}${tex}`;
  if (drawn.has(key)) return drawn.get(key);
  let source = readyTex(tex), html = "", wrapped = false;
  const names = {};
  for (let tries = 0; tries < 24 && !html; tries += 1) {
    try {
      // KaTeX escapes the source, and trust stays off: no command that links or runs. The two limits stop a formula
      // that defines itself, and one that asks for a page of blank space.
      html = katex.renderToString(source, { displayMode: Boolean(display), throwOnError: true, output: "htmlAndMathml", strict: "ignore", maxExpand: 5000, maxSize: 40, macros: { ...MACROS, ...names } });
    } catch (error) {
      const message = String(error?.message || ""), unknown = /Undefined control sequence: (\\[A-Za-z]+)/.exec(message)?.[1];
      // \rank or \supp that nobody defined is the operator of that name. Any other with arguments has a meaning unknown here.
      if (unknown && !names[unknown] && (OPERATORS.test(unknown) || !new RegExp(`\\${unknown}\\s*[{[]`).test(source))) names[unknown] = `\\operatorname{${unknown.slice(1)}}`;
      // Lines lined up with & and no environment around them.
      else if (!wrapped && display && /got '(?:&|\\\\|\\cr)'/.test(message)) { wrapped = true; const { definitions, rest } = splitDefinitions(source); source = `${definitions}\\begin{aligned}${rest}\\end{aligned}`; }
      else break;
    }
  }
  drawn.set(key, html);
  if (drawn.size > 600) drawn.delete(drawn.keys().next().value);
  return html;
}
