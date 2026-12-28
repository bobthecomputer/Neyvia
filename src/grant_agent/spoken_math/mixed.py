"""Mixed prose and math ("auto" mode): find the math spans inside a spoken sentence.

How a span is found:
  * it starts at a word that signals math: a letter (not the article "a"), a Greek letter, a
    function or construct name, a number followed by a unit or an operator, "plus/minus" + number;
  * the expression parser runs from there in a strict mode (no words, "is" is prose, "and"/"if"
    are prose) and the span ends where the parser stops consuming;
  * words that name an operation ("the derivative of", "the commutator of", "the gradient of",
    "the limit as ...") stay prose unless the span is an equation (contains =, <, \\to ...);
  * a lone number word ("is zero", "two forces") stays prose.
Everything that is not a span is copied as the words that were heard.
"""
from __future__ import annotations

from . import nodes as N
from .parser import Ctx, Parser
from .tokenize import Tok

WORDY_PRE = {"deriv", "deriv2", "commutator", "expval", "anticommutator", "lim", "setof",
             "family", "pair", "normal", "indicator", "indicator_that", "dt_of", "pderiv", "pderiv2",
             "matrix", "colvec", "inner", "singleton", "boundary", "powerset", "fraction", "quantity",
             "half"}
INTERVALS = {"interval", "ointerval", "hointerval"}
WORD_SYMS = (r"\text", r"\mathbb", "I")


def _is_start(toks: list[Tok], i: int) -> bool:
    t = toks[i]
    nxt = toks[i + 1] if i + 1 < len(toks) else None
    if t.kind == "SYM":
        if t.val.startswith(r"\text") or t.text in ("the identity", "constant"):
            return False
        if t.val.startswith(r"\mathbb") and " " in t.text:
            return False  # "real numbers" stays prose
        if t.text in ("I", "i") and nxt is not None and nxt.kind == "WORD" and nxt.text.replace("'", "").isalpha() and \
                len(nxt.text) > 2:
            return False  # pronoun ("I forgot", and recogniser text where it came out small: "i think")
        if t.val == r"\cdots":
            return True
        return True
    if t.kind == "NUM":
        return True
    if t.kind in ("FN", "LP", "FRAC1"):
        return t.kind != "FN" or nxt is not None
    if t.kind == "PRE":
        if t.val in ("forall", "exists", "exists1"):
            # "for all x in E ...", "there exists N such that ...": a quantifier with its bound letter is math
            # only where a statement starts: the beginning, after a pause, "if and only if", "such that", "then"
            # ("this holds for all x" keeps its words)
            if t.text.split()[0] not in ("for", "there", "every", "each", "exists", "forall") or \
                    (i > 0 and toks[i - 1].kind not in ("COMMA", "LOGIC", "THEN", "SUCHTHAT", "IFF")):
                return False
            k = i + 1
            while k < len(toks) and toks[k].kind == "FILL" and toks[k].text in ("a", "an", "some", "unique"):
                k += 1
            return k < len(toks) and toks[k].kind == "SYM" and not toks[k].val.startswith(r"\text") and \
                toks[k].text not in ("I",) and (k + 1 >= len(toks) or toks[k + 1].kind in
                                                ("REL", "RELC", "SUCHTHAT", "COMMA", "AND", "PRE", "SYM", "FN", "NUM"))
        return t.val not in ("not", "evalfrom")
    if t.kind == "BIN" and t.val in ("+", "-") and nxt is not None and nxt.kind == "NUM":
        return True
    if t.kind == "POST" and t.val[0] == "acc" and nxt is not None and nxt.kind == "SYM":
        return True
    if t.kind == "FILL" and t.val != "a" and nxt is not None and nxt.kind in ("PRE", "FN") and \
            nxt.val not in ("forall", "exists", "exists1", "not"):
        return True
    return False


def _has_relation(node: N.Node) -> bool:
    if isinstance(node, N.Rel):
        return any(op not in (r"\mid",) for op in node.chain[1::2])
    if isinstance(node, N.Logic):
        return True
    if isinstance(node, N.Apply) and node.fn == "P":
        # "the probability of X equals k given Y equals one": a probability of an event is a formula
        for a in node.args:
            a = N.ungroup(a)
            if _has_relation(a) or (isinstance(a, N.Rel) and any(_has_relation(N.ungroup(x)) for x in a.chain[0::2])):
                return True
    return False


def _lone_number(node: N.Node, toks: list[Tok]) -> bool:
    if isinstance(node, N.Sym) and node.num:
        return all(t.kind == "NUM" for t in toks) and not any(c.isdigit() for t in toks for c in t.text)
    return False


def _derivative_of_expression(toks: list[Tok], k: int, ctx: Ctx) -> N.Node | None:
    """'the derivative of x squared sine x' said on its own (nothing after it): the operator applied to an
    expression in one variable, d/dx (x^2 sin x).  'The derivative of f' or '... is ...' stay as before."""
    if toks[k].kind != "PRE" or toks[k].val != "deriv" or toks[k].text.split()[-1] != "of":
        return None
    p = Parser(toks, auto=True)
    p.i = k + 1
    body = p.parse_add(ctx)
    if body is None or p.i != len(toks) or isinstance(body, (N.Sym, N.Sub)):
        return None
    tex = body.tex()
    import re as _re
    # the free letters (a letter written before '(' is a function name: g(x))
    letters = set(_re.findall(r"(?<![\\A-Za-z])[a-df-hj-z](?![A-Za-z(])", _re.sub(r"\\[A-Za-z]+", " ", tex)))
    letters -= {"d"}
    if len(letters) != 1:
        return None
    v = letters.pop()
    return N.Raw(r"\frac{d}{d" + v + "}" + "(" + N.ungroup(body).tex() + ")")


_NOT_COUNTED = {"too", "also", "here", "there", "then", "now", "again", "so", "only", "more", "less", "and", "or",
                "but", "at", "in", "on", "for", "if", "when", "which", "that", "is", "are", "was", "were", "be", "as",
                "than", "because", "since", "while", "to", "by", "we", "you", "it", "this", "these", "those", "so",
                "where", "whereas", "hence", "thus", "therefore", "exactly", "precisely", "instead", "already"}


def _counted(node: N.Node, span: list[Tok], toks: list[Tok], j: int) -> bool:
    """'12 tokens', 'we have 2 solutions', 'one quarter of the original amount': a bare number (or a simple
    fraction) that counts the prose word after it stays prose, written as it was said."""
    if not all(t.kind in ("NUM", "FRAC", "FRAC1", "FILL") for t in span) or not any(t.kind != "FILL" for t in span):
        return False
    if not (isinstance(node, N.Sym) and node.num) and not isinstance(node, N.Frac):
        return False
    nxt = toks[j] if j < len(toks) else None
    nxt2 = toks[j + 1] if j + 1 < len(toks) else None
    if nxt is None:
        return False
    if nxt.kind == "WORD" and nxt.text.isalpha() and len(nxt.text) > 1 and not nxt.text.endswith("ly") and \
            nxt.text.lower() not in _NOT_COUNTED:
        return True
    return nxt.kind == "OF" and nxt2 is not None and nxt2.kind in ("FILL", "WORD")


def _auto_tokens(toks: list[Tok]) -> list[Tok]:
    """Prose-mode readings of a few tokens (the words stay words, the notation is still written):
      * 'is positive', 'is negative' stay prose ("suppose that $f'(x)$ is positive");
      * 'the series sum of ...' -> 'the series' + $\\sum ...$; 'the commutator A B equals ...' keeps its name;
      * 'the vectors u and v ...' -> 'the vectors' + $\\vec u$ and $\\vec v$, and u, v stay vectors after.
    """
    out: list[Tok] = []
    vectors: set[str] = set()
    k = 0
    while k < len(toks):
        t = toks[k]
        prev = out[-1] if out else None
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        # "120 kilometers in two hours": 'in' after a quantity with a unit is the preposition, not 'element of'
        if t.kind == "REL" and t.text == "in" and prev is not None and prev.kind == "UNIT":
            out.append(Tok("WORD", "in", t.src, "in"))
            k += 1
            continue
        # "twelve square units", "a square has four sides": 'square' is the noun here, not 'squared'
        if t.kind == "POST" and t.text == "square" and (
                (nxt is not None and nxt.text in ("units", "unit", "meters", "metres", "feet", "inches")) or
                (prev is not None and prev.kind in ("SYM", "FILL") and prev.text in ("a", "the", "each", "every")
                 and (nxt is None or nxt.kind in ("WORD", "IS", "RELC", "FILL", "COMMA", "WITH", "AND")))):
            if prev is not None and prev.kind == "SYM" and prev.text == "a":
                out[-1] = Tok("FILL", "a", prev.src, "a")
            out.append(Tok("WORD", "square", t.src, t.text))
            k += 1
            continue
        # "A has rank three", "the kernel has dimension one", "of rank two": the property word with a number is
        # prose with the number written ($3$), not rank(3)
        if t.kind == "FN" and isinstance(t.val, tuple) and t.val[0] in (r"\operatorname{rank}", r"\dim", r"\deg") and \
                nxt is not None and nxt.kind == "NUM" and t.text in ("rank", "dimension", "degree", "dim"):
            out.append(Tok("WORD", t.text, t.src, t.text))
            out.append(Tok("NUM", nxt.val, nxt.src, nxt.val))
            k += 2
            continue
        # "a vector space of dimension n": after 'of', the property word stays prose before a letter
        if t.kind == "FN" and isinstance(t.val, tuple) and t.val[0] in (r"\operatorname{rank}", r"\dim", r"\deg") and \
                nxt is not None and nxt.kind == "SYM" and prev is not None and prev.kind == "OF" and \
                (k + 2 >= len(toks) or toks[k + 2].kind in ("COMMA", "AND", "WORD", "FILL", "THEN", "IS")):
            out.append(Tok("WORD", t.text, t.src, t.text))
            k += 1
            continue
        # "a three by three matrix" said as a description: $3\times3$ matrix
        if t.kind == "PRE" and isinstance(t.val, tuple) and t.val[0] == "matrix" and " by " in t.text and \
                t.text.endswith("matrix") and (nxt is None or nxt.kind in ("WORD", "COMMA", "FILL", "AND", "IS", "THEN")):
            dims = t.text.split()
            if len(dims) >= 4 and dims[1] == "by":
                out.append(Tok("NUM" if dims[0].isdigit() else "SYM", dims[0], t.src[:1], dims[0]))
                out.append(Tok("BIN", r"\times", (), "by"))
                out.append(Tok("NUM" if dims[2].isdigit() else "SYM", dims[2], t.src[2:3], dims[2]))
                out.append(Tok("WORD", " ".join(dims[3:]), t.src[3:], " ".join(dims[3:])))
                k += 1
                continue
        # "one vector", "two vectors", "a vector space": the noun, not an arrow
        if t.kind == "POST" and t.val == ("acc", r"\vec") and ((prev is not None and prev.kind in ("NUM", "FILL", "WORD")) or
                                                              (nxt is not None and nxt.kind == "WORD")):
            out.append(Tok("WORD", t.text, t.src, t.text))
            k += 1
            continue
        # "spanned by", "generated by", "multiplied by"? 'by' after a verb is the preposition
        if t.kind == "BIN" and t.val == "over" and t.text == "by" and prev is not None and prev.kind == "WORD" and \
                prev.text.endswith("ed"):
            out.append(Tok("WORD", "by", t.src, "by"))
            k += 1
            continue
        # "the sum divided by n": the word sum, divided by n
        if t.kind == "PRE" and t.val == "sum" and t.text in ("the sum", "sum") and nxt is not None and \
                nxt.kind == "BIN" and nxt.text.startswith("divided"):
            out.append(Tok("WORD", t.text, t.src, t.text))
            k += 1
            continue
        if t.kind == "RELC" and t.text.startswith("is "):
            out.append(Tok("WORD", t.text, t.src, t.text))
            k += 1
            continue
        if t.kind == "PRE" and t.val == "sum" and t.text.startswith("the series ") and len(t.src) > 2:
            out.append(Tok("WORD", "the series", t.src[:2], "the series"))
            out.append(Tok("PRE", "sum", t.src[2:], t.text[len("the series "):]))
            k += 1
            continue
        if t.kind == "PRE" and t.val in ("commutator", "anticommutator") and t.text.startswith("the "):
            out.append(Tok("WORD", t.text, t.src, t.text))
            out.append(Tok("PRE", t.val, (), ""))
            k += 1
            continue
        if t.kind == "PRE" and t.val == "vec" and t.text.startswith("the vector") and k + 3 < len(toks) and \
                toks[k + 1].kind == "SYM" and toks[k + 2].kind == "AND" and toks[k + 3].kind == "SYM":
            out.append(Tok("WORD", t.text, t.src, t.text))
            vectors.update({toks[k + 1].val, toks[k + 3].val})
            k += 1
            continue
        if t.kind == "SYM" and t.val in vectors and not (out and out[-1].kind == "PRE" and out[-1].val == "vec"):
            out.append(Tok("PRE", "vec", (), ""))
        out.append(t)
        k += 1
    return out


def find_spans(toks: list[Tok]) -> list[tuple]:
    """Return a list of ('text', i, j) / ('math', i, j, node) over token indices."""
    out: list[tuple] = []
    i = 0
    n = len(toks)
    ctx = Ctx(auto=True)
    while i < n:
        if _is_start(toks, i):
            p = Parser(toks, auto=True)
            p.i = i
            node = p.parse_implies(ctx)
            j = p.i
            first = toks[i] if toks[i].kind != "FILL" else (toks[i + 1] if i + 1 < n else toks[i])
            if node is not None and j > i and toks[i].kind == "FILL":
                # leading filler words ("says that ...", "the ...") stay in the prose
                k = i
                while k < j and toks[k].kind == "FILL" and not (k + 1 < j and toks[k + 1].kind in ("PRE", "FN")
                                                                and toks[k].text == "the"):
                    k += 1
                if k > i:
                    out.append(("text", i, k))
                    i = k
                    continue
            if node is not None and j > i:
                span = toks[i:j]
                wordy = first.kind == "PRE" and (first.val in WORDY_PRE or first.val in INTERVALS)
                if wordy and not _has_relation(node) and first.val == "deriv" and j == n:
                    d = _derivative_of_expression(toks, i + (1 if toks[i].kind == "FILL" else 0), ctx)
                    if d is not None:
                        out.append(("math", i, j, d, 0))
                        i = j
                        continue
                if wordy and not _has_relation(node):
                    if first.kind == "PRE" and first.val in INTERVALS:
                        # keep the words, write the interval: "the closed interval $[a,b]$"
                        k = i + (1 if toks[i].kind == "FILL" else 0)
                        out.append(("text", i, k + 1))
                        out.append(("math", k + 1, j, node))
                        i = j
                        continue
                    k = i + (1 if toks[i].kind == "FILL" else 0)
                    out.append(("text", i, k + 1))
                    i = k + 1
                    continue
                if _lone_number(node, span) or _counted(node, span, toks, j):
                    out.append(("text", i, j))
                    i = j
                    continue
                out.append(("math", i, j, node, p.guesses))
                i = j
                continue
        out.append(("text", i, i + 1))
        i += 1
    return out
