# Spoken math to LaTeX

`grant_agent.spoken_math` turns what you say (or what the recogniser heard) into LaTeX that KaTeX renders.
Pure Python, standard library only. Import takes about 0.1 s; one sentence takes about 2 ms (p95 about 5 ms).

```python
from grant_agent.spoken_math import convert
convert("the integral from zero to one of x squared over two d x")["latex"]
# \int_{0}^{1}\frac{x^{2}}{2}\,dx
convert("so the energy is one half m v squared which is positive", mode="auto")["latex"]
# so the energy is $\frac{1}{2}mv^{2}$ which is positive
```

From a terminal:

```
python -m grant_agent.spoken_math "one over the square root of two pi"
python -m grant_agent.spoken_math --auto "the derivative of x squared is two x"
python -m grant_agent.spoken_math --json "a sub n plus one"        # the whole result
echo "x squared plus y squared" | python -m grant_agent.spoken_math  # one sentence per line
```

## What you get back

| key | meaning |
| --- | --- |
| `ok` | something was converted |
| `latex` | math mode: the formula. Auto mode: the sentence with math wrapped in `$...$` |
| `text` | the words as received |
| `segments` | the sentence in order, each `{"kind": "text" or "math", "words", "latex"}`. Every word is in exactly one segment |
| `confidence` | 1.0 means one reading only. Each guess costs 0.06, and so does each word that was not understood |
| `unparsed` | words kept as words because the grammar did not understand them. Nothing is dropped silently |
| `notes` | what was decided. For example "guessed where the denominator ends", "opening words kept as prose", "letter case from notation conventions" |
| `hold` | `True` means "do not write this silently": show it with a check-this marker, or keep the raw words. Set when a decision may be wrong (see "Write or hold" below) |
| `hold_reason` | why it is held, in plain words, several reasons joined by "; ". Empty when `hold` is `False` |
| `nothing` | `True` when there is nothing to write: the whole utterance was an aside ("side note to myself ...", "by the way ...") |
| `edit` | `"replace_previous"` when the speaker said "replace the previous formula with ..."; `latex` is the replacement |
| `prose_math_words` | auto mode: operator words ("equals", "plus", "dimension of") that were left as prose although they name math |
| `ambiguities` | readings the words alone cannot settle, for example "sigma of x y" (two arguments, or a factor after?). An entry starting `case_uncertain:` names letters whose case the subject does not settle ("a could be a matrix (capital) or a number"). An entry starting `aside dropped:` records a talk clause that was taken out of the sentence |
| `asides_dropped` | the talk dropped from the sentence ("can you hear me at the back", "side note to myself ..."). `dictation.math` returns it as `asidesDropped` and holds the answer |

`convert(text, mode, previous="")`: `previous` is the text written just before (the last formula or sentence). A
letter written as a capital there stays a capital here ("a is invertible" then "a inverse a equals i").

`mode="math"` treats the whole input as one formula. Opening scene-setting words ("for an exponential alpha
variable, ...") go to a text segment and stay out of `latex`. `mode="auto"` finds the math inside a sentence.

## The stages (one file each)

0. **discourse.py** cleans natural speech before any math is read:
   - fillers ("uh", "um", "er") are dropped and stutters of small words ("the the", "plus plus") are collapsed
     ("x x" and "minus minus" can be meant, so they stay);
   - self-repairs: after a cue ("no", "sorry", "I mean", "no wait", "or rather", "oops"), the words after the cue
     replace the stretch before it that they line up with (same first word, or the same kind of word: a letter
     for a letter, a number for a number, an operator for an operator). "x squared plus three x, no sorry, plus
     four x" becomes "x squared plus four x". A whole restatement ("f of x equals x squared, I mean, f of x
     equals x cubed") replaces everything before the cue. Each cue has a certainty ("no I mean" is surer than a
     bare "no"); when the cue's certainty times the quality of the line-up is low, the repair is still made but
     the result is held. "there is no solution" and other ordinary uses of "no" are not repairs;
   - asides: an utterance that starts with "side note to myself", "as an aside", "by the way", "note to self"
     gives `nothing`; an aside after the math is dropped from the formula and kept in the notes;
   - commands: "write ..." keeps only what follows (in auto mode only before a formula: "write a mail to Anna" stays); "replace the previous formula with ..." sets `edit`.
1. **casing.py** runs only on recogniser output, which `case_is_noise` detects from capitalised sentences and
   glued letters. It splits glued letters ("DX" becomes "d x") and repairs slips that only make sense in math
   ("for all X and E" becomes "in E"). It then decides letter case by notation convention, because case is not
   heard. A small perceptron does this: it lowercases a and m in "F equals M A", keeps F, and puts d in lower case
   in differentials. Typed text is never recased.
2. **normalize.py** handles number words, homophones in math context ("new" becomes "nu", "the ta" becomes
   "theta", "sigh" becomes "psi") and glued words. In prose, a word after "the" or "a" stays a word ("keep the
   new one").
3. **tokenize.py** looks phrases up in `lexicon.py`, longest first ("is less than or equal to" before "is less
   than"). Words become tokens such as SYM, NUM, BIN (operators), REL (relations), PRE (constructs like "the
   integral", "the square root of", "the matrix") and POST ("squared", "prime", "hat"). Small passes then fix
   things that need neighbours: units after numbers, named subscripts ("temperature subscript ambient"), and
   "holding t constant". `math_structures` handles things described rather than read out: matrices by rows,
   "the set containing", "dot over theta", "the x component of p", bounds said before "integrate".
   Passes added for natural speech:
   - juxtaposed subscripts: "a n", "x i", "a n plus one", "x one" are read as `a_n`, `x_i`, `a_{n+1}`, `x_1`
     when a plain small letter is followed by an index letter (n, k, i, j) or a digit, and the pair is not a
     product of two operands used elsewhere in the sentence;
   - "n by n matrix" is `n\times n`;
   - a pause closes "the quantity": "the quantity one plus x, squared" and "the quantity a plus b, times c"
     apply the power or the product to the whole group;
   - a letter re-bound with a capital ("there exists N ... for all n greater than capital N") keeps the capital
     in both places;
   - `context_case` (typed text that says nothing about case): letters get the case their role asks for. In
     linear algebra (matrix, determinant, eigenvalue, inverse, transpose) the matrix letters become capitals and
     the identity is `I`; in a linear system "a x plus b u" gives `A`, `B`; next to field words (field, flux,
     curl, divergence, potential) the electric field is `E`, the magnetic field `B`, a potential `V`; in "p of A
     given B" the events are capitals. A letter after "sub", "super" or "vector" is never recased. Each change
     adds the note "letter case from notation conventions".
   - **roles.py** (`role_case`, after `context_case`) decides letter case by the role a letter plays, one case per
     letter in the utterance. In order of strength: what was said ("capital a", "small x", "lower case f"; a
     letter said capital once and plain later is reported `case_uncertain`); the `previous` text; a naming noun
     ("the matrix a", "the linear map t", "the transfer function g", "the angular momentum l" give capitals; "the
     mass m", "the vector v", "the state x" keep small); what is said about it ("a and b are similar", "p is
     invertible", "t has rank three"); operators that only take matrices or maps (transpose, inverse of a
     product, det of a product, a quadratic form x transpose q x); and the subject's notation once the sentence
     names one: linear algebra, state space (A, B, C, D, K, L, P, Q, R; "x dot equals a x plus b u"), circuits
     (V, I, R, C, L, Q), fields (E, B, J) and forces (F, unless f is used as a function). Capitals then spread to
     the letters multiplied, added or set equal to a matrix ("a minus b k" is A - BK), never to a term holding a
     vector letter (x, y, z, u, v, w) or to s, t, n, e. f, g and h stay small unless something strong says
     otherwise. Indices (after "sub", "x of k", sum bounds) are never recased; "det of a equals a sub one one
     ..." keeps the entries small. `role_case_heard` does the same on recogniser text: there the case casing.py
     guessed is kept for any letter no role decides, and when every capital was decided by a role the "guessed
     by convention" hold goes.
4. **parser.py** is a precedence parser with spoken grouping cues. It knows "the quantity ... end quantity",
   "all squared", "over" fraction extents, and bounds before or after the body ("from a to b", "as j goes from
   3 to m"). It also knows derivatives and partials of any order, limits (including one-sided ones), logic,
   quantifiers, sets, matrices and vectors. Wherever the words allow two readings it picks the usual one and
   calls `guess(why)`. The note names the choice and the confidence drops.
5. **nodes.py** turns the expression tree into LaTeX: brackets only where needed, and `\left.\right\rvert`
   evaluation bars, matrices, kets and units in KaTeX-safe forms.
6. **mixed.py** is auto mode. It finds where math starts and ends in a sentence and keeps the prose words exactly
   as heard. Rules for natural sentences:
   - "the probability of A given B", "the gradient of f", "the determinant of A", "the expected value of X" are
     formulas inside prose;
   - a quantifier with its bound letter ("for all x in E ...", "there exists N such that ...") is math only where
     a statement starts (beginning, after a pause, "if and only if", "such that", "then"); "this holds for all x"
     keeps its words;
   - a counted number stays prose: "12 tokens", "we have 2 solutions", "one quarter of the original amount";
   - "in" after a unit is the preposition ("120 kilometres in two hours"); "square units" and "a square has" are
     the noun;
   - "the derivative of x squared sine x" said on its own is `\frac{d}{dx}(x^2\sin x)` when it has one free letter.
7. **`__init__.py`** runs `convert()`. It splits off scene-setting openings and asides, then builds the segments,
   confidence and notes. In auto mode, when operator words were left as prose, it also reads the sentence in math
   mode; if that gives one clean formula (no leftover words, confidence at least 0.9) it wins.
   Talk asides in any wording: the first and last stretches of prose (split at commas) are checked for talk with
   no math in it: addressed to someone ("you", "can you", a name), about the speaker ("I", "my", "let me"), a
   question, or opened by a discourse marker ("anyway", "incidentally", "for what it's worth", "between you and
   me"). A clear one is dropped and recorded (`asides_dropped`, an `aside dropped:` entry that does not hold); an
   unsure one is dropped too but holds. A piece that only says "I" or "you" is kept when it holds a number or runs into the
   formula without a pause ("you should read chapter two, where ..."). A clause of the sentence itself is kept: one opened by "as", "when", "if",
   "because" ("drops as one over r squared as you move away from the source"), or a lead-in noun right before
   the math ("the transfer function is ...").

## Write or hold

Every result says `hold` True or False. A wrong formula written silently is worse than a formula shown with a
check-this marker, so `convert()` holds when any of these is true:

- a self-repair or aside decision in stage 0 was unsure;
- words were left unparsed;
- the confidence is below 0.8 (two or more guesses);
- auto mode left operator words as prose (`prose_math_words`);
- the two sides of a top-level minus or equals are the same text ("E of x squared minus E of x squared": the
  grouping was probably lost);
- letter case was guessed by convention (case is not heard);
- a reading the words cannot settle (`ambiguities`): "sigma of x y", an equation in the middle of a sentence
  whose left side may be the words before it ("the flux of E through s equals ..."), or "all squared" / "all
  over" after a sum whose last term is a function applied to something ("E of x squared minus E of x all
  squared": the whole difference, or only E of x, the variance?). The other reading is written in the reason;
- a letter's case is uncertain in a recognised subject (`case_uncertain`), or a fraction's denominator has no
  grouping cue ("one over s plus one": 1/(s+1) or 1/s + 1?);
- a talk clause was dropped but the decision was unsure;
- numbers said side by side came out as a product ("nine fifteen"), or "ten by twelve" as a fraction.

`HOLD_BELOW` and `HOLD_CASE_GUESS` at the top of `__init__.py` set the threshold and the case rule.
`plans/logs/47/hold_sweep.py` shows written-right against silent-wrong for other settings on the dev sets.

## One example through every stage

Heard from the recogniser: `Integral from zero to one of X squared over two DX.`

| stage | result |
| --- | --- |
| casing | noise detected (capitalised sentence, glued "DX"). It becomes `Integral from zero to one of x squared over two d x`, with x lower case by convention and d lower case as a differential |
| normalize | `the integral from 0 to 1 of x squared over 2 d x` |
| tokenize | `PRE:int FROM NUM:0 TO NUM:1 OF SYM:x POST:pow2 BIN:over NUM:2 SYM:d SYM:x` |
| parse | `BigOp(int, lower 0, upper 1, body Frac(Pow(x,2), 2), d x)` |
| LaTeX | `\int_{0}^{1}\frac{x^{2}}{2}\,dx`, confidence 1.0, note "letter case from notation conventions" |

An ambiguous one: `one over x plus one equals y` gives `\frac{1}{x+1}=y` with confidence 0.94 and the note
"guessed where the denominator ends". Say "one over the quantity x plus one end quantity", or "one over x, then
add one", to remove the guess.

## How to say things so there is no guess

- Grouping: "the quantity a plus b end quantity squared", "a plus b, all squared", "one over x all squared".
- Fractions: "the fraction with numerator p plus one and denominator q minus one", "the ratio of a to b".
- Operations by name: "the square / cube / reciprocal / negative / absolute value of ...", "the sum of A and B",
  "the dot product of u and v", and verbs ("multiply A by B then subtract C").
- Scripts: "x sub i", "x sub n plus one", "v subscript r m s end subscript", "temperature subscript ambient",
  "delta super mu sub lambda".
- Bounds: "the sum from k equals one to n of ...", "... for k running from 2 to n", "with lower limit a and
  upper limit b".
- Capitals: say "capital". Recognisers capitalise by themselves, so their capitals are ignored.

## Limits

- Audio is harder than text. Recognisers mishear letters ("are" for r, "be" for b, "Pf" for pi f), and some of
  that cannot be recovered. Those cases are listed for T3 in `~/.neyvia/math-bench/t3/from-T2-unrecoverable.jsonl`.
- Letter case from a recogniser is a convention guess (m for mass, F for force). It is reported in the notes,
  and the confidence drops when an unspoken capital is kept.
- Spoken scope is ambiguous by nature. "one minus p to the k minus one" is read as `1-p^{k-1}`; if you mean
  `(1-p)^{k-1}`, say "the quantity one minus p end quantity to the k minus one". Such readings come back with
  a guess note and a lower confidence, never silently as certain.
- Very long run-on sentences mixing several formulas in auto mode may split a formula at an unknown word. That
  word is kept as prose, never dropped.
- English only.
- Writing conventions differ between sources and the converter picks one: "there exists x in E such that ..."
  is written `\exists x\in E:...` (course notes; some sets write `,\ `), "the kernel of f" is `\ker(f)` (some
  write `\ker f`), the Laplacian is `\nabla^2` (some write `\Delta`). Vector arrows are written only when
  "vector" is said.

## Measured (3 Dec 2026, bench in nx46-bench)

The figures are in `plans/logs/46/T2.md` under "## Result": text and audio pass rates per set, the attacker
set and timing. Natural speech (plan 47): `plans/logs/47/A.md` under "## Result".
