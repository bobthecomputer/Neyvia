// Formulas in a chat, through the parser and the KaTeX the app uses: which ones are drawn, and what stays words.
import test from "node:test";
import assert from "node:assert/strict";
import { createElement as h } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import katex from "katex";
import "katex/contrib/mhchem";
import { formulaPieces, prepareMarkdown, remarkMessage } from "./nxMessageMarkdown.js";
import { streamingSource } from "./nxStreamingMarkdown.js";
import { drawTex, needsOwnLine, readyTex } from "./nxTex.js";

const R = String.raw;
function read(text) {
  const drawn = [], failed = [];
  const Formula = ({ tex, display }) => { const html = drawTex(katex, tex, display || needsOwnLine(tex)); (html ? drawn : failed).push(tex); return h("i", null, "\u220e"); };
  const page = renderToStaticMarkup(h(Markdown, { skipHtml: true, remarkPlugins: [remarkGfm, remarkMessage], components: { "nx-formula": Formula } }, text));
  return { drawn, failed, words: page.replace(/<[^>]+>/g, "") };
}

// [name, text, how many formulas are drawn]
const cases = [
["inline",R`Let $f: X \to Y$ be continuous.`,1],
["inline paren",R`Let \(f\) be.`,1],
["single letters",R`If $x$ and $y$ and $T$.`,3],
["nth",R`the $n$th and $n$-dim`,2],
["french",R`le $n$ième terme`,1],
["plural",R`the $x$s`,1],
["chinese",R`设$x$为实数，$y=1$时`,2],
["japanese paren",R`関数\(f(x)\)は`,1],
["digit left",R`2$x$ and 3$\pi$`,2],
["spaces inside",R`Take $ x^2 + 1 $ here.`,1],
["wrapped inline",'Take $a^2 +\nb^2 = c^2$ here.',1],
["triangle",R`In triangle \(ABC\) and $ABC$`,2],
["bracket simple",'So\n\n\\[\nx\n\\]\n\nok',1],
["bracket func",'So\n\n\\[ f(x) \\]\n\nok',1],
["display blank",'So\n\n$$\na = b\n\nc = d\n$$\n\nok',1],
["bracket blank",'So\n\n\\[\na = b\n\n+ c\n\\]\n\nok',1],
["env bare",'So\n\n\\begin{align}\na &= b \\\\\nc &= d\n\\end{align}\n\nok',1],
["env equation bare",'\\begin{equation}\n E = mc^2 \\label{eq:e}\n\\end{equation}',1],
["env star",'$$\\begin{align*}a&=b\\\\&=c\\end{align*}$$',1],
["env in inline",R`$\begin{align}a&=b\end{align}$`,1],
["pmatrix inline",R`$\begin{pmatrix}1&2\\3&4\end{pmatrix}$`,1],
["cases",'$$f(x)=\\begin{cases}1 & x>0\\\\ 0 & \\text{otherwise}\\end{cases}$$',1],
["label",R`$$a=b \label{eq:1}$$`,1],
["tag",R`$$a=b \tag{1}$$`,1],
["tag inline",R`$a=b \tag{1}$`,1],
["eqref",R`$$a=b \text{ by } \eqref{eq:1}$$`,1],
["nonumber",R`$$a=b \nonumber$$`,1],
["notag",R`$$\begin{align}a&=b\notag\\c&=d\end{align}$$`,1],
["mbox",R`$x \mbox{ if } y$`,1],
["bm",R`$\bm{x}\boldsymbol{y}\mathbf z$`,1],
["mathbbm",R`$\mathbbm{1}_A$`,1],
["mathds",R`$\mathds{1}_A$`,1],
["bbone",R`$\mathbb{1}_A$`,1],
["operatorname",R`$\operatorname*{arg\,min}_x f$`,1],
["DeclareMathOperator",'$$\\DeclareMathOperator{\\tr}{tr} \\tr(A)$$',1],
["newcommand",'$$\\newcommand{\\R}{\\mathbb{R}} \\R^n$$\n\nand $\\R$',2],
["physics",R`$\dv{f}{x} + \pdv{f}{x} + \abs{x} + \norm{x}$`,1],
["ket",R`$\ket{\psi}\bra{\phi}\braket{a|b}$`,1],
["ce",R`$\ce{H2O + CO2 -> H2CO3}$`,1],
["SI",R`$\SI{5}{\meter\per\second}$`,1],
["cancel",R`$\cancel{x}\bcancel{y}\xcancel{z}$`,1],
["color",R`$\color{red}{x}+\textcolor{blue}{y}$`,1],
["xrightarrow",R`$A\xrightarrow{f}B\xleftarrow[g]{h}C$`,1],
["CD",R`$$\begin{CD}A @>a>> B\\@VVbV @VVcV\\C @>d>> D\end{CD}$$`,1],
["array",R`$$\left[\begin{array}{cc|c}1&2&3\\\hline 4&5&6\end{array}\right]$$`,1],
["substack",R`$$\sum_{\substack{i<n\\j<m}} a$$`,1],
["multline",R`$$\begin{multline}a+b\\+c\end{multline}$$`,1],
["gather",R`$$\begin{gather}a\\b\end{gather}$$`,1],
["split",R`$$\begin{equation}\begin{split}a&=b\\&=c\end{split}\end{equation}$$`,1],
["flalign",R`$$\begin{flalign}a&=b\end{flalign}$$`,1],
["eqnarray",R`$$\begin{eqnarray}a&=&b\\c&=&d\end{eqnarray}$$`,1],
["subequations",'\\begin{subequations}\n\\begin{align}a&=b\\end{align}\n\\end{subequations}',1],
["quote",'> So\n> $$\n> x^2 = 4\n> $$\n> ok',1],
["quote bracket",'> \\[\n> x = 4\n> \\]',1],
["list",'1. Step\n   $$\n   x^2 = 4\n   $$\n2. Next $y$',2],
["list deep",'- a\n\n    $$x^2$$\n\n- b',1],
["table",'| a | b |\n|---|---|\n| $|x|$ | $\\|y\\|$ |',2],
["table2",'| $\\{x \\mid y\\}$ | $a_b$ |\n|---|---|\n| $P(A\\|B)$ | \\(c_d\\) |',4],
["heading",R`## The $L^p$ norm`,1],
["bold",R`**Theorem $x_1$.** Let *$y_2$* be`,2],
["bold tight",R`**$x$** is`,1],
["emph clash",R`$a_1$ and $b_2$ * c * $d*e*f$`,3],
["link",R`[see $x^2$](https://a.b)`,1],
["dollar text",R`$\text{cost is \$5}$`,1],
["text dollar in text",R`$\text{if $x>0$}$`,1],
["money",R`It costs $5 or $10, and $x$ is.`,1],
["money2",R`From $5 to $10 when $n > 3$.`,1],
["money3",R`Pay $5-$10 per $kg$ and $3,000 a month.`,1],
["money4",R`Costs $20 (about €18), so $x=20$.`,1],
["money5",R`I had $5 and $x$ apples.`,1],
["money6",R`Revenue was $1.2M vs $900K last year; +$300K.`,0],
["money7",R`$5 + tax = $6 total`,0],
["shell",'Set $HOME and $PATH then $USER_NAME=$1',0],
["shell2",'Use $HOME/bin:$PATH here',0],
["shell3",'echo ${FOO}_${BAR} done',0],
["regex",'The pattern \\(foo\\) matches',0],
["mdlink esc",R`\[not a link\]`,0],
["mdlink esc2",R`see \[1\] and \[2, 3\]`,0],
["code",'`$x$` and ```$y$```',0],
["fence",'```\n$x$\n```',0],
["indented code",'text\n\n    $x_1$ foo\n',0],
["math fence",'```math\nx^2 = 4\n```',1],
["latex fence",'```latex\nx^2 = 4\n```',0],
["github inline",'Take $`x^2`$ now',1],
["entities",R`$a &lt; b$ and $y$`,2],
["unicode",R`$x ≤ y, α ∈ ℝ, a − b, x² × 3$`,1],
["prime",R`$f''(x)$, $f’(x)$`,2],
["percent",R`$50\%$ and $50%$`,2],
["hash",R`$\#A$ and $#A$`,2],
["trailing backslash",'$$a = b \\\\$$',1],
["bracket spacing",'$$\\begin{aligned}a&=b\\\\[4pt]c&=d\\end{aligned}$$',1],
["long",'$$\\begin{aligned}' + Array.from({length:80},(_,i)=>`x_{${i}} &\\ne y \\iff z \\implies \\dots`).join('\\\\') + '\\end{aligned}$$',1],
["dbl in sentence",R`We have $$x=1$$ so.`,1],
["dbl oneline two",'$$x=1$$\n$$y=2$$',2],
["left right",R`$$\left\| \frac{a}{b} \right\|_{L^2} \Bigl( x \Bigr)$$`,1],
["mathscr",R`$\mathscr{L}\mathfrak{g}\mathcal{O}$`,1],
["overset",R`$\overset{!}{=}\underbrace{a}_{n}\overline{z}$`,1],
["iint",R`$\iint\iiint\oint\oiint$`,1],
["limits",R`$\lim\limits_{x\to0}$ $\limsup$ $\varlimsup$ $\varinjlim$`,4],
["hspace",R`$a\hspace{1cm}b\hspace*{1cm}c\vspace{1em}$`,1],
["intertext",'$$\\begin{align}a&=b\\\\ \\intertext{and} c&=d\\end{align}$$',1],
["textsc",R`$\textsc{Foo}$`,1],
["mathrm d",R`$\int_0^1 f\,\mathrm{d}x$, $\differential x$`,2],
["coloneqq",R`$a \coloneqq b$, $a := b$`,2],
["perp",R`$X \indep Y$ $X \perp\!\!\!\perp Y$`,2],
["tabular",R`$$\begin{tabular}{cc}a&b\end{tabular}$$`,1],
["displaymath",'\\begin{displaymath}x=1\\end{displaymath}',1],
["bracket in sentence",R`thus \[x=1\] holds`,1],
["pre digits",R`$1$, $2$, and $3$`,3],
["range",R`$[0,1]$ and $(a,b)$, $[0, 1)$`,3],
["trailing word",R`$f$:X, "$g$", ($h$), $k$.`,4],
["em dash",R`$x$—$y$`,2],
["adjacent",R`$x$$y$`,2],
["slash",R`$a$/$b$`,2],
["emoji",R`✅ $x$✅`,1],
["underscored text",R`$x_{\text{max_value}}$`,1],
["newline in text",'$$\nx = 1 % comment\n+ 2\n$$',1],
["ref prose",R`By \eqref{eq:1} and $x$`,1],
["array p",R`$$\begin{array}{|l|r|}\hline a&b\\\hline\end{array}$$`,1],
["prooftree",R`$$\cfrac{A \quad B}{C}$$`,1],
["ref after",'\\begin{equation}\n a=b \\label{eq:e}\n\\end{equation}\n\nBy \\eqref{eq:e} and \\ref{eq:e}.',3],
["shared defs",'$$\\newcommand{\\R}{\\mathbb{R}}\\DeclareMathOperator{\\tr}{tr}$$\n\nThen $\\tr(A)\\in\\R$.',2],
["amp bare",'$$a &= b \\\\ c &= d$$',1],
["rank",'$\\rank A$ and $\\supp{f}$',2],
["regexp code",'match /^foo$/ or /x$/ now',0],
["jq","$('#a').x + $('b') and $state/$props, `${a}/${b}`",0],
["template",'${a}/${b} and ${a}-${b}',0],
["euro",'costs 5$-10$ or 5$ and 10$ or 5$/kg vs 3$',0],
["cn money",'价格$5到$10之间',0],
["checkbox",'\\[x\\] done \\[ \\] todo',0],
["paren words",'\\(foo bar\\) and \\(see below\\)',0],
["lone dd",'$$\nthis is some text here\n\nand more text\n\n$$\nx^2\n$$',1],
["win",'C:\\(new)\\[old]',0],
["align blank",'\\begin{align*}\na &= b \\\\\n\nc &= d\n\\end{align*}',1],
["quote inline wrap",'> so $a +\n> b = c$ ok',1],
["tikz",'\\begin{tikzpicture}\\draw (0,0);\\end{tikzpicture}',0],
];
for (const [name, text, count] of cases) test(`formula: ${name}`, () => {
  const { drawn, failed } = read(prepareMarkdown(text));
  assert.deepEqual(failed, []);
  assert.equal(drawn.length, count, JSON.stringify(drawn));
});

test("a formula nobody can draw shows its source, not a guess", () => {
  assert.equal(drawTex(katex, R`\foo{a}{b}`, false), "");
  assert.equal(drawTex(katex, R`\frac{a`, false), "");
  assert.equal(drawTex(katex, R`\def\a{\a\a}\a`, false), "");
});
test("what KaTeX would drop or misread is kept", () => {
  assert.equal(readyTex("50%"), R`50\%`);
  assert.equal(readyTex(R`\text{a_b $x_1$ 5%}`), R`\text{a\_b $x_1$ 5\%}`);
  assert.equal(readyTex(R`\SI{5}{\kilo\meter\per\second\squared}`), R`{5\,\mathrm{km}\,\mathrm{s}^{-2}}`);
  assert.equal(readyTex(R`\mathbbm{1}_A`), R`{1\mkern-4.5mu\mathrm{l}}_A`);
  assert.equal(readyTex(R`\begin{eqnarray}a&=&b\\c&=&d\end{eqnarray}`), R`\begin{align}a&=b\\c&=d\end{align}`);
  assert.equal(readyTex(R`\num{1.5e-3}`), R`{1.5\times 10^{-3}}`);
});
test("a quotation's own marks are not in the formula", () => {
  assert.deepEqual(read(prepareMarkdown("> $$\n> x^2 = 4\n> $$")).drawn, ["x^2 = 4"]);
});
test("a reference shows the number beside its equation", () => {
  const text = "\\begin{align}\na &= \\begin{pmatrix}1\\\\2\\end{pmatrix} \\notag \\\\\nb &= c \\label{eq:one} \\\\\nd &= e \\label{eq:two}\n\\end{align}\n\nBy \\eqref{eq:two}, \\ref{eq:one}.";
  assert.deepEqual(read(prepareMarkdown(text)).drawn.slice(1), [R`\text{(2)}`, R`\text{1}`]);
});
test("a sent message keeps its words exactly, around its formulas", () => {
  assert.deepEqual(formulaPieces("a **b** $5\n  c"), ["a **b** $5\n  c"]);
  const pieces = formulaPieces("Solve  $x^2=1$ *now*\n`$y$`");
  assert.equal(pieces[0], "Solve  "); assert.equal(pieces[1].tex, "x^2=1"); assert.equal(pieces[1].source, "$x^2=1$"); assert.equal(pieces[2], " *now*\n`$y$`");
});

const arriving = {
  brackets: "Take $f: X \\to Y$ and $2x + 3$ then\n\n\\[\n\\int_0^1 f(x)\\,dx = \\frac{a}{b}\n\n+ c\n\\]\n\nso \\(a_1\\) works * well.",
  environment: "So\n\n\\begin{align}\na_1 &= b \\\\\n\nc &= d_2 \\label{eq:a}\n\\end{align}\n\nBy \\eqref{eq:a} done now.",
  dollars: "1. One\n\n   $$\n   |x_{1}| \\le \\sum_{i} y_i\n   $$\n\n2. Costs $20 and $x_1$ more. End here.",
  fence: "So\n\n```math\nx^2 + y_1\n= 3\n```\n\nand on.",
  quotation: "> so\n> $$\n> x^2 +\n> y^2\n> $$\n> end of it.",
};
for (const [name, text] of Object.entries(arriving)) test(`a reply on its way never shows half a formula: ${name}`, () => {
  for (let end = 1; end <= text.length; end += 1) {
    const { words, failed } = read(streamingSource(prepareMarkdown(text.slice(0, end)), true));
    assert.ok(!/[\\_^]|\$(?!20)|begin|&amp;/.test(words), words.slice(-60));
    assert.deepEqual(failed, []);
  }
});
test("a long text full of unfinished openers stays quick", () => {
  const start = performance.now();
  for (const opener of ["$ ", "$$\n", "\\[\n", "\\(a ", "\\begin{align}\n", "`$x "]) streamingSource(prepareMarkdown(opener.repeat(4000)), true);
  assert.ok(performance.now() - start < 3000);
});
