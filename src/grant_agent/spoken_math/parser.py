"""Stage 3: a precedence parser for spoken math (tokens -> AST).

Levels, loosest first (each level calls the next one):

  statement   iff      "P if and only if Q"
              and      "A and B"                    (\\land; a comma inside "if ... then")
              implies  "A implies B", "if A then B"
              list     "A, B", "A with B", "A for z != 0"
              or       "A or B"
              not / quantifiers   "not P", "for all x in E ...", "there exists x such that ..."
              relation chain      a = b < c,  x \\in E,  f : E \\to F,  "f is injective"
  expression  sum      a + b - c, A \\cup B          and fractions: "a plus b over c"
              times    a times b, a dot b, a cross b
              compose  f composed with g
              product  juxtaposition: "two pi r"
              factor   primary + postfix: squared, prime, sub, to the, of (application), hat ...
              primary  number, letter, (group), function, construct (sqrt, |x|, sum, integral ...)

Spoken-grouping rules (the part that makes speech unambiguous enough):
  * "all over" divides everything said so far in the group; "the quantity ... end", "open/close
    parenthesis" group explicitly; "end" closes the innermost construct.
  * a fraction's numerator reaches back across plus/minus only over terms of the same kind (all plain,
    or all function values) and never across a sum/integral; a single decorated term (x^2, T_C) is the
    whole numerator.  The denominator is a product; it continues over "+ y^2" only for single terms.
  * the argument after "of" (and the body of sqrt, |..|, sums) continues over plus/minus only with
    plain terms ("f of x plus h minus f of x" = f(x+h) - f(x)).
  * "times" followed by a plain sum multiplies the whole sum ("p times one minus p" = p(1-p)).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from . import nodes as N
from .tokenize import Tok

PROSE_FILL = {"so", "that", "then we have", "we have", "holds", "then"}
BIGOPS = {"sum", "prod", "int", "iint", "iiint", "oint", "bigcup", "bigcap", "lim"}
ADDOPS = {"+", "-", r"\pm", r"\mp", r"\cup", r"\cap", r"\setminus", r"\oplus", r"\otimes", r"\wedge", r"\bmod"}
TIMESOPS = {"times", "dot", r"\times", "*"}
FUNC_LETTERS = {"f", "g", "h", "F", "G", "u", "y", "x", "P", "Q", "H", "V", "U", "W", "T", "L", "A", "B",
                "S", "Z", "J", "E", "R", "I", "N", "C", "D", "X", "Y", "K", "M"}
BLACKBOARD = {"R": r"\mathbb{R}", "N": r"\mathbb{N}", "Z": r"\mathbb{Z}", "Q": r"\mathbb{Q}"}
LOGIC_PRE = {"forall", "exists", "exists1", "not"}


@dataclass(frozen=True)
class Ctx:
    stops: frozenset = frozenset()     # token markers that end the current construct
    restricted: bool = False            # plain-only continuation over +/- and times
    no_times: bool = False
    no_fn: bool = False                 # named functions end an implicit product (exponents, trig args)
    in_integral: bool = False           # "d x" ends products
    in_exponent: bool = False
    in_if: bool = False
    setctx: bool = False                # R/N/Z/Q mean the number sets
    setcond: bool = False               # set-builder condition: chain stops at '=' after \in
    auto: bool = False                  # mixed prose mode: no words, no 'is', no logic joins
    in_quantity: bool = False
    in_fnarg: bool = False              # inside f(...): psi after the argument is a factor outside
    in_den: bool = False                # denominator: a new differential "d ..." ends it
    in_args: bool = False               # inside an argument list: "through" lists belong to it

    def stop(self, *more: str, **kw) -> "Ctx":
        return replace(self, stops=self.stops | frozenset(more), **kw)


@dataclass
class Result:
    node: N.Node | None
    unparsed: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    guesses: int = 0
    consumed: int = 0


class Parser:
    def __init__(self, toks: list[Tok], auto: bool = False):
        self.t = toks
        self.i = 0
        self.auto = auto
        self.notes: list[str] = []
        self.guesses = 0
        self.unparsed: list[str] = []
        self.dropped: list[str] = []
        self.named: set[str] = set()   # words used as names inside the math (subscript words)
        self.bound_var: str | None = None  # integral variable named in its bounds ("from t equals 0")

    # ------------------------------------------------------------------ token helpers
    def peek(self, k: int = 0) -> Tok | None:
        j = self.i + k
        return self.t[j] if 0 <= j < len(self.t) else None

    def eof(self) -> bool:
        return self.i >= len(self.t)

    def take(self) -> Tok:
        tok = self.t[self.i]
        self.i += 1
        return tok

    def at(self, kind: str, val=None, k: int = 0) -> bool:
        tok = self.peek(k)
        if tok is None or tok.kind != kind:
            return False
        return val is None or tok.val == val

    def skip_fill(self) -> None:
        while self.at("FILL") and self.peek().val != "a":
            if self.auto and self.peek().text in PROSE_FILL:
                return  # in prose, "so", "that", "then" are words of the sentence, not filler
            self.dropped.append(self.take().text)

    def marker(self, tok: Tok | None) -> str | None:
        """Map a token to a stop marker name."""
        if tok is None:
            return None
        k = tok.kind
        if k == "BIN":
            if tok.val in TIMESOPS:
                return "TIMES"
            if tok.val == "over":
                return "OVER"
            if tok.val == "allover":
                return "ALLOVER"
            if tok.val == r"\circ":
                return "CIRC"
            if tok.val in ADDOPS:
                return "ADD"
            return "BIN"
        if k == "REL" and tok.val == "=":
            return "EQ"
        return k

    def stopped(self, ctx: Ctx, k: int = 0) -> bool:
        tok = self.peek(k)
        if tok is None:
            return True
        m = self.marker(tok)
        if m in ctx.stops:
            return True
        if tok.kind == "REL" and "REL" in ctx.stops:
            return True
        return False

    def is_diff(self, k: int = 0) -> bool:
        tok = self.peek(k)
        nxt = self.peek(k + 1)
        if tok is None or nxt is None or tok.kind != "SYM" or tok.text != "d":
            return False
        if nxt.kind == "SYM" and (len(nxt.text) == 1 or nxt.val.startswith("\\")) and not nxt.val.startswith(r"\mathbb"):
            return True
        if nxt.kind == "PRE" and nxt.val in ("vec", "bold"):
            return True
        return False

    def starts_factor(self, ctx: Ctx, k: int = 0) -> bool:
        tok = self.peek(k)
        if tok is None or self.stopped(ctx, k):
            return False
        kind = tok.kind
        if kind in ("NUM", "LP", "FRAC", "FRAC1"):
            return True
        if kind == "UNIT":
            return not ctx.in_exponent
        if kind == "SYM":
            if ctx.in_integral and self.is_diff(k):
                return False
            if ctx.in_fnarg and tok.val in (r"\psi",) and k == 0:
                return False  # "V of x psi" = V(x) psi
            if ctx.in_fnarg and k == 0 and self.at("OF", None, 1):
                return False  # "h of x rho of x" = h(x) rho(x)
            if ctx.in_exponent and tok.text == "d" and self.is_diff(k) and \
                    (self.peek(k + 2) is None or self.peek(k + 2).kind in ("COMMA", "AND", "FILL", "WORD")):
                return False  # "e to the x d x": the differential closes the exponent
            if ctx.in_den and tok.text == "d" and (self.is_diff(k) or self.at("POST", None, k + 1)):
                return False  # "over two m  d squared psi by d x squared"
            if tok.val.startswith(r"\text"):
                return not ctx.auto
            return True
        if kind == "FN":
            return not ctx.no_fn
        if kind == "PRE":
            if tok.val in LOGIC_PRE or tok.val == "evalfrom":
                return False
            if (ctx.auto or self.auto) and k == 0 and tok.text.startswith("the ") and \
                    tok.val in ("expval", "commutator", "anticommutator", "deriv", "grad", "lim", "inner"):
                return False  # "ket zero the expectation value of sigma z": a named operation starts new words
            if ctx.no_fn and tok.val in ("sum", "int", "lim", "prod"):
                return False
            return True
        if kind == "POST" and tok.val[0] == "acc" and tok.val[1] in (r"\hat", r"\vec"):
            nxt = self.peek(k + 1)
            return nxt is not None and nxt.kind == "SYM"
        if kind == "FILL" and tok.val != "a":
            if (ctx.auto or self.auto) and tok.text in PROSE_FILL:
                return False
            nxt = self.peek(k + 1)
            if nxt is not None and nxt.kind in ("PRE", "FN", "SYM", "NUM", "LP"):
                return self.starts_factor(ctx, k + 1)
        return False

    def ahead(self, kinds: set, until: set, max_depth0: bool = True) -> bool:
        """Is a token of `kinds` (markers) ahead before any `until` marker, at bracket depth 0?"""
        depth = 0
        for j in range(self.i, len(self.t)):
            tok = self.t[j]
            m = self.marker(tok)
            if tok.kind == "LP":
                depth += 1
            elif tok.kind == "RP":
                if depth == 0:
                    return False
                depth -= 1
            if depth == 0:
                if m in kinds:
                    return True
                if m in until:
                    return False
        return False

    def of_ahead(self) -> bool:
        """'sum over j in E of ...': is the 'of' that closes a domain coming (before '=' or a comma)?"""
        for j in range(self.i, len(self.t)):
            tok = self.t[j]
            if tok.kind == "OF":
                return True
            if tok.kind in ("COMMA", "LOGIC", "PRE") or (tok.kind == "REL" and tok.val == "="):
                return False
        return False

    # ------------------------------------------------------------------ statements
    def parse_statement(self, ctx: Ctx) -> N.Node | None:
        return self.parse_iff(ctx)

    def parse_iff(self, ctx: Ctx) -> N.Node | None:
        first = self.parse_and(ctx)
        if first is None:
            return None
        items = [first]
        while self.at("LOGIC", r"\Longleftrightarrow") and not self.stopped(ctx) and not ctx.auto:
            save = self.i
            self.take()
            self.skip_comma()
            nxt = self.parse_and(ctx)
            if nxt is None:
                self.i = save
                break
            items.append(nxt)
        return items[0] if len(items) == 1 else N.Logic("iff", items)

    def skip_comma(self) -> None:
        while self.at("COMMA"):
            self.take()

    def parse_and(self, ctx: Ctx) -> N.Node | None:
        first = self.parse_implies(ctx)
        if first is None:
            return None
        items = [first]
        while (self.at("AND") or (self.at("CONT") and not self.at("REL", None, 1) and not self.at("RELC", None, 1))) \
                and "AND" not in ctx.stops and not ctx.auto:
            if self.at("CONT"):
                # "phi maps I to J and is a C one bijection": a predicate about the same subject
                pred = self.cont_predicate(ctx, items[-1])
                if pred is None:
                    break
                items.append(pred)
                continue
            save = self.i
            self.take()
            self.skip_fill()
            subj = self._subject(items[-1])
            if subj is not None and (self.at("REL") or self.at("RELC") or self.at("MAPS") or
                                     (self.at("IS") and (self.at("WORD", None, 1) or self.at("FILL", None, 1)))):
                # "X sub n are iid and belong to L one": the second statement reuses the subject
                nxt = self.parse_rel(ctx, first=subj)
                if nxt is not None:
                    items.append(nxt)
                    continue
                self.i = save + 1
                self.skip_fill()
            nxt = self.parse_implies(ctx)
            if nxt is None:
                self.i = save
                break
            items.append(nxt)
        if len(items) == 1:
            return first
        return N.Logic("and", items, style="comma" if ctx.in_if else "land")

    def cont_predicate(self, ctx: Ctx, prev: N.Node) -> N.Node | None:
        subj = self._subject(prev)
        if subj is None:
            return None
        save = self.i
        self.take()
        art = ""
        if (self.at("SYM") and self.peek().text in ("a", "an")) or (self.at("FILL") and self.peek().text in ("a", "an")):
            art = " " + self.take().text
        parts: list = [subj, N.Text("is" + art)]
        term = None
        if self.starts_factor(ctx):
            term = self.parse_relterm(ctx.stop("AND"))
            if term is not None:
                parts.append(term)
        words = []
        while self.at("WORD"):
            words.append(self.take().text)
        if words:
            parts.append(N.Text(" ".join(words), trail=False))
        if term is None and not words:
            self.i = save
            return None
        return N.Juxt(parts)

    def _subject(self, n: N.Node) -> N.Node | None:
        """The subject of a finished statement: 'X_n are iid' -> X_n, 'phi : I -> J' -> phi."""
        if isinstance(n, N.Rel) and n.chain and not isinstance(n.chain[0], N.Text):
            if len(n.chain) > 2 and n.chain[1] == ":":
                return n.chain[0]  # phi : I -> J
            return n.chain[0]
        if isinstance(n, N.Juxt) and n.items and not isinstance(n.items[0], N.Text) and \
                any(isinstance(it, N.Text) for it in n.items[1:]):
            return n.items[0] if not isinstance(n.items[0], N.Rel) else self._subject(n.items[0])
        return None

    def parse_implies(self, ctx: Ctx) -> N.Node | None:
        first = self.parse_list(ctx)
        if first is None:
            return None
        items = [first]
        while True:
            save = self.i
            if self.at("COMMA") and (self.at("LOGIC", r"\Rightarrow", 1) or self.at("THEN", None, 1)):
                self.take()
            tok = self.peek()
            if tok is None or self.stopped(ctx):
                self.i = save
                break
            if (tok.kind == "LOGIC" and tok.val == r"\Rightarrow") or (tok.kind == "THEN" and "THEN" not in ctx.stops):
                if ctx.auto and tok.kind == "THEN":
                    break
                self.take()
                self.skip_comma()
                self.skip_fill()
                nxt = self.parse_list(ctx) if not ctx.auto else self.parse_rel(ctx)
                if nxt is None:
                    self.i = save
                    break
                items.append(nxt)
                continue
            if tok.kind == "LOGIC" and tok.val == r"\Leftarrow":
                self.take()
                nxt = self.parse_list(ctx)
                if nxt is None:
                    self.i = save
                    break
                return N.Raw(items[0].tex() + r"\Leftarrow " + nxt.tex())
            break
        return items[0] if len(items) == 1 else N.Logic("implies", items)

    def parse_list(self, ctx: Ctx) -> N.Node | None:
        first = self.parse_or(ctx)
        if first is None or ctx.auto:
            return first
        items, seps = [first], []
        while not self.eof() and not self.stopped(ctx):
            save = self.i
            tok = self.peek()
            if tok.kind in ("COMMA", "WITH") and "COMMA" not in ctx.stops:
                self.take()
                self.skip_comma()
                if self.at("WITH"):
                    self.take()
                self.skip_fill()
                if self.at("LOGIC") or self.at("THEN") or self.at("AND") or self.eof():
                    self.i = save if not (self.at("LOGIC") or self.at("THEN")) else self.i
                    if self.i == save:
                        break
                    break
                nxt = self.parse_or(ctx)
                if nxt is None:
                    self.i = save
                    break
                items.append(nxt)
                seps.append("comma")
                continue
            if tok.kind == "FOR" and "FOR" not in ctx.stops:
                self.take()
                self.skip_fill()
                nxt = self.parse_or(ctx)
                if nxt is None:
                    self.i = save
                    break
                items.append(nxt)
                seps.append("comma")
                continue
            if tok.kind == "PRE" and tok.val == "forall" and len(items) >= 1 and "FOR" not in ctx.stops:
                q = self.parse_quant(ctx)
                if q is None:
                    self.i = save
                    break
                items.append(q)
                seps.append("quad")
                continue
            if tok.kind == "AS" and self.peek(1) is not None and self.peek(1).kind == "SYM":
                self.take()
                nxt = self.parse_rel(ctx)
                if nxt is None:
                    self.i = save
                    break
                items.append(nxt)
                seps.append("paren")
                continue
            break
        if len(items) == 1:
            return first
        return N.Seq(items, seps)

    def parse_or(self, ctx: Ctx) -> N.Node | None:
        first = self.parse_not(ctx)
        if first is None:
            return None
        items = [first]
        while self.at("OR") and not self.stopped(ctx) and (not ctx.auto or (
                isinstance(first, N.Sym) and first.t in ("p", "q", "r", "P", "Q", "R") and self.at("SYM", None, 1) and
                self.peek(1).val in ("p", "q", "r", "P", "Q", "R"))):
            save = self.i
            self.take()
            nxt = self.parse_not(ctx)
            if nxt is None:
                self.i = save
                break
            items.append(nxt)
        return items[0] if len(items) == 1 else N.Logic("or", items)

    def parse_not(self, ctx: Ctx) -> N.Node | None:
        self.skip_fill()
        tok = self.peek()
        if tok is None or self.stopped(ctx):
            return None
        if ctx.auto and tok.kind == "PRE" and tok.val in ("forall", "exists", "exists1"):
            # prose with a quantifier, its bound letter and a statement ("for all x in E, x squared is positive")
            # is a formula (mixed._is_start); "for all epsilon we can find N" keeps its prose
            save = self.i
            q = self.parse_quant(ctx)
            if q is None or q.body is None:
                self.i = save
                return None
            return q
        if not ctx.auto:
            if tok.kind == "PRE" and tok.val == "not":
                save = self.i
                self.take()
                inner = self.parse_not(ctx)
                if inner is None:
                    self.i = save
                    return None
                return N.Not(inner)
            if tok.kind == "PRE" and tok.val in ("forall", "exists", "exists1"):
                return self.parse_quant(ctx)
            if tok.kind == "IF":
                return self.parse_if(ctx)
        return self.parse_rel(ctx)

    def parse_if(self, ctx: Ctx) -> N.Node | None:
        save = self.i
        self.take()
        cond = self.parse_iff(ctx.stop("THEN", "COMMA", in_if=True))
        if cond is None:
            self.i = save
            return None
        if self.at("COMMA"):
            self.take()
        if self.at("THEN"):
            self.take()
        self.skip_fill()
        cons = self.parse_iff(ctx)
        if cons is None:
            return cond
        return N.Logic("implies", [cond, cons])

    def parse_quant(self, ctx: Ctx) -> N.Node | None:
        save = self.i
        tok = self.take()
        q = {"forall": r"\forall", "exists": r"\exists", "exists1": r"\exists!"}[tok.val]
        self.skip_fill()
        binder = self.parse_binder(ctx)
        if binder is None:
            self.i = save
            return None
        if self.at("COMMA"):
            self.take()
        colon = False
        if self.at("SUCHTHAT"):
            self.take()
            colon = True
        self.skip_fill()
        body = None
        if not self.eof() and not self.stopped(ctx) and not self.at("AND") and not self.at("LOGIC") \
                and not self.at("COMMA") and not self.at("RP"):
            bsave = self.i
            body = self.parse_implies(ctx.stop("AND"))
            if body is None:
                self.i = bsave
        return N.Quant(q, binder, body, colon=colon or (q.startswith(r"\exists") and body is not None))

    def parse_binder(self, ctx: Ctx) -> N.Node | None:
        """x / x in E / epsilon > 0 / x and u / P in GL_m and D diagonal."""
        items = []
        bctx = ctx.stop("SUCHTHAT", "COMMA", "AND", setctx=True)
        while True:
            v = self.parse_factor(bctx.stop(setctx=False))  # "there exists Q in GL": the variable is a letter
            if v is None:
                break
            vars_ = [v]
            while self.at("AND") or self.at("COMMA"):
                nxt = self.peek(1)
                if nxt is not None and nxt.kind == "SYM" and (self.peek(2) is None or self.peek(2).kind in ("REL", "SUCHTHAT", "COMMA", "AND", "PRE", "SYM", "IS", "WORD", "FN")):
                    if self.peek(2) is not None and self.peek(2).kind in ("SYM", "FN") and nxt.kind == "SYM" and self.at("AND"):
                        # "for all x and u"   vs   "... and D diagonal"
                        pass
                    self.take()
                    vars_.append(self.parse_factor(bctx))
                else:
                    break
            node = vars_[0] if len(vars_) == 1 else N.ListOf(vars_)
            if self.at("REL") or self.at("RELC"):
                rel = self.take()
                if rel.kind == "RELC":
                    node = N.Rel([node, rel.val[0], N.Sym(rel.val[1], num=True)])
                else:
                    val = self.parse_binder_value(bctx)
                    if val is None:
                        break
                    node = N.Rel([node, rel.val, val])
            elif self.at("WORD"):
                words = []
                while self.at("WORD"):
                    words.append(self.take().text)
                node = N.Juxt([node, N.Text(" ".join(words), trail=False)])
            items.append(node)
            if self.at("AND") and self.peek(1) is not None and self.peek(1).kind == "SYM" and \
                    self.peek(2) is not None and self.peek(2).kind in ("REL", "WORD", "RELC"):
                self.take()
                continue
            break
        if not items:
            return None
        if len(items) == 1:
            return items[0]
        return N.Raw(r",\ ".join(i.tex() for i in items))

    def parse_binder_value(self, ctx: Ctx) -> N.Node | None:
        self.skip_fill()
        tok = self.peek()
        if tok is None:
            return None
        sign = ""
        if tok.kind == "BIN" and tok.val in ("-", "+"):
            sign = self.take().val
        f = self.parse_factor(ctx)
        if f is None:
            return None
        return N.Neg(f, sign) if sign else f

    # ------------------------------------------------------------------ relations
    def parse_rel(self, ctx: Ctx, first: N.Node | None = None) -> N.Node | None:
        self.skip_fill()
        if first is None:
            first = self.parse_relterm(ctx)
        if first is None:
            return None
        # "x and y belong to V", "p and q greater than or equal to N"
        if (self.at("AND") or self.at("COMMA")) and isinstance(first, (N.Sym, N.Sub, N.Accent)) and not ctx.auto:
            save = self.i
            vars_ = [first]
            ok = False
            while self.at("AND") or self.at("COMMA"):
                self.take()
                v = self.parse_factor(ctx.stop("AND", "COMMA"))
                if v is None or not isinstance(v, (N.Sym, N.Sub, N.Accent)):
                    break
                vars_.append(v)
                if self.at("REL") and self.peek().val != "=" or self.at("RELC"):
                    ok = True
                    break
            if ok:
                first = N.ListOf(vars_)
            else:
                self.i = save
        chain: list = [first]
        juxt: list = []
        while not self.eof() and not self.stopped(ctx):
            tok = self.peek()
            if tok.kind == "REL":
                if ctx.setcond and tok.val == "=" and any(c in (r"\in", r"\notin") for c in chain[1::2]):
                    break
                save = self.i
                self.take()
                self.skip_fill()
                rhs = self.parse_relterm(ctx.stop(setctx=tok.val in (r"\in", r"\notin", r"\subseteq", r"\subset")))
                if rhs is None:
                    self.i = save
                    break
                chain += [tok.val, rhs]
                continue
            if tok.kind == "RELC":
                self.take()
                chain += [tok.val[0], N.Sym(tok.val[1], num=True)]
                continue
            if tok.kind == "MAPS" and not ctx.auto:
                save = self.i
                self.take()
                dom = self.parse_relterm(ctx.stop("TO", setctx=True))
                if dom is None or not self.at("TO"):
                    self.i = save
                    break
                self.take()
                cod = self.parse_relterm(ctx.stop(setctx=True))
                if cod is None:
                    self.i = save
                    break
                chain += [":", N.Rel([dom, r"\to", cod])]
                continue
            if tok.kind == "CONT" and (self.at("REL", None, 1) or self.at("RELC", None, 1)) and not ctx.auto:
                self.take()
                continue
            if tok.kind == "AND" and self.at("REL", None, 1) and not ctx.auto and len(chain) > 1 and \
                    (self.peek(1).val in (r"\to", r"\Rightarrow") or self.peek(1).val.startswith(r"\xrightarrow")):
                self.take()  # "... equals the mean and tends almost surely to E X": one chain
                continue
            if tok.kind == "AND" and self.at("IS", None, 1) and (self.at("REL", None, 2) or self.at("RELC", None, 2)) and not ctx.auto:
                self.take()
                self.take()
                continue
            if not ctx.auto and not ctx.restricted and tok.kind in ("IS", "WORD", "CONT") and self.text_ahead():
                node = N.Rel(chain) if len(chain) > 1 else chain[0]
                words = self.take_text()
                juxt = [node, N.Text(words, trail=False)]
                # more math after the words: "converges in R", "generates E"
                last = words.split()[-1] if words.split() else ""
                adjective = last.endswith(("ive", "ar", "ble", "ous", "ent", "ic", "al", "ed")) or \
                    last in ("convex", "finite", "square", "positive", "negative", "bounded", "symmetric")
                if ctx.in_if and adjective and self.starts_factor(ctx) and \
                        self.ahead({"REL", "RELC", "EQ"}, {"THEN", "COMMA", "LOGIC"}):
                    # "if A is triangular chi sub A ... equals ...": the predicate ends the condition
                    return N.Juxt(juxt)
                if self.starts_factor(ctx):
                    juxt[-1] = N.Text(words, trail=True)
                    more = self.parse_rel(ctx)
                    if more is not None:
                        juxt.append(more)
                return N.Juxt(juxt)
            if tok.kind == "IS" and not ctx.auto and not ctx.restricted:
                # "the polar Jacobian is r"  ->  =
                save = self.i
                self.take()
                self.skip_fill()
                rhs = self.parse_relterm(ctx)
                if rhs is None:
                    self.i = save
                    break
                chain += ["=", rhs]
                continue
            break
        return chain[0] if len(chain) == 1 else N.Rel(chain)

    def text_ahead(self) -> bool:
        """After 'is' / a predicate word: words that should stay as \\text{...}."""
        j = self.i
        saw_word = False
        while j < len(self.t):
            tok = self.t[j]
            if tok.kind == "WORD":
                return True
            if tok.kind in ("IS", "CONT") or (tok.kind == "FILL" and tok.val in ("a", "")):
                j += 1
                continue
            if tok.kind == "SYM" and tok.val.startswith(r"\text"):
                return True
            return saw_word
        return False

    def take_text(self) -> str:
        words = []
        while not self.eof():
            tok = self.peek()
            if tok.kind in ("WORD", "IS", "CONT") or (tok.kind == "FILL" and tok.val in ("a", "")) or \
                    (tok.kind == "SYM" and tok.val.startswith(r"\text")):
                if tok.kind == "SYM":
                    words.append(tok.val[6:-1])
                else:
                    words.append(tok.text)
                if tok.kind == "WORD":
                    self.unparsed_text(tok)
                self.take()
                continue
            if tok.kind == "AND" and self.at("WORD", None, 1):
                words.append("and")
                self.take()
                continue
            break
        return " ".join(words)

    def unparsed_text(self, tok: Tok) -> None:
        self.notes.append(f"kept as words: {tok.text}")

    def parse_relterm(self, ctx: Ctx) -> N.Node | None:
        return self.parse_add(ctx)

    # ------------------------------------------------------------------ sums and fractions
    def parse_add(self, ctx: Ctx) -> N.Node | None:
        self.skip_fill()
        tok = self.peek()
        if tok is None or self.stopped(ctx):
            return None
        # explicit numerator cue / all-over lookahead
        first_sign = ""
        if tok.kind == "BIN" and tok.val in ("-", "+", r"\pm") and "ADD" not in ctx.stops:
            first_sign = tok.val
            self.take()
        term = self.parse_times(ctx, first=True, sign=first_sign)
        if term is None:
            if first_sign:
                self.i -= 1
            return None
        if first_sign == "-" and self._neg_number_base(term):
            first_sign = ""  # "minus one to the power s" is (-1)^s, the sign is inside
        if not ctx.restricted and not ctx.in_quantity:
            node = self._add_loop(ctx, first_sign, term)
            return self.whole_ops(node, ctx) if node is not None else None
        return self._add_loop(ctx, first_sign, term)

    def whole_ops(self, node: N.Node, ctx: Ctx) -> N.Node:
        """'all squared', 'all to the n', 'all times m', 'then subtract C': act on everything said so far."""
        while not self.eof() and not self.stopped(ctx):
            tok = self.peek()
            if tok.kind == "ALLPOW":
                self.take()
                node = N.Pow(self._wrap(node), tok.val)
                continue
            if tok.kind == "ALLTOTHE":
                save = self.i
                self.take()
                exp = self.parse_exponent(ctx)
                if exp is None:
                    self.i = save
                    break
                node = N.Pow(self._wrap(node), exp)
                continue
            if tok.kind == "ALLTIMES" or (tok.kind == "THENOP" and tok.val in ("times", "over", "+", "-")):
                save = self.i
                self.take()
                rhs = self.parse_times(ctx)
                if rhs is None:
                    self.i = save
                    break
                op = "times" if tok.kind == "ALLTIMES" else tok.val
                if op == "times":
                    node = N.Prod([node if isinstance(node, N.Frac) else self._wrap(node), rhs])
                elif op == "over":
                    node = N.Frac(node, rhs)
                else:
                    node = N.Sum([("", node), (op, rhs)]) if not isinstance(node, N.Sum) else \
                        N.Sum(list(node.terms) + [(op, rhs)])
                continue
            if tok.kind == "THENOP" and tok.val == "sq":
                self.take()
                node = N.Pow(self._wrap(node), "2")
                continue
            break
        return node

    def _wrap(self, n: N.Node) -> N.Node:
        if isinstance(n, (N.Sym, N.Group, N.Apply, N.Sub)) or (isinstance(n, N.Raw) and n.atom):
            return n
        return N.Group(n, "(", "quantity")

    def _add_loop(self, ctx: Ctx, first_sign: str, term: N.Node) -> N.Node | None:
        terms: list = [[first_sign, term]]
        while not self.eof() and not self.stopped(ctx):
            tok = self.peek()
            if tok.kind == "BIN" and tok.val in ADDOPS:
                save = self.i
                self.take()
                self.skip_fill()
                neg = self.at("BIN", "-") and self.starts_factor(ctx, 1)
                if neg:
                    self.take()  # "x minus negative y": a sign on the next term
                t = self.parse_times(ctx)
                if t is not None and neg:
                    t = N.Neg(t)
                if t is None:
                    self.i = save
                    break
                if ctx.restricted and not self.continues(terms[0][1], t, ctx):
                    self.i = save
                    break
                if ctx.in_fnarg and self.at("SYM") and self.at("OF", None, 1):
                    # "phi of u plus beta phi of v" = phi(u) + beta phi(v)
                    self.i = save
                    break
                terms.append([tok.val, t])
                continue
            if tok.kind == "BIN" and tok.val == "over":
                save = self.i
                if not self.fraction(terms, ctx):
                    self.i = save
                    break
                continue
            if tok.kind == "AT" and "AT" not in ctx.stops and not ctx.auto and isinstance(terms[-1][1], N.Frac) \
                    and self._has_differential(terms[-1][1]):
                save = self.i
                self.take()
                self.skip_fill()
                arg = self.parse_add(ctx.stop("TIMES", "CIRC", "COMMA", restricted=True))
                if arg is None:
                    self.i = save
                    break
                terms[-1][1] = N.Apply(terms[-1][1], [arg], "paren")
                continue
            if tok.kind == "BIN" and tok.val == "allover" and "ALLOVER" not in ctx.stops:
                save = self.i
                self.take()
                den = self.parse_den(ctx)
                if den is None:
                    self.i = save
                    break
                num = self.terms_node(terms)
                terms = [["", N.Frac(num, den)]]
                continue
            if tok.kind == "ATCONST":
                save = self.i
                self.take()
                v = self.parse_factor(ctx)
                if v is None:
                    self.i = save
                    break
                op, last = terms[-1]
                terms[-1] = [op, N.Raw(r"\left(" + last.tex() + r"\right)_{" + v.tex() + "}")]
                continue
            break
        return self.terms_node(terms)

    def _neg_number_base(self, n: N.Node) -> bool:
        while isinstance(n, (N.Prod, N.Pow)):
            n = n.factors[0] if isinstance(n, N.Prod) else n.base
        return isinstance(n, N.Sym) and n.num and n.t.startswith("-")

    def continues(self, first: N.Node, t: N.Node, ctx: Ctx | None = None) -> bool:
        """May a restricted body (argument after 'of', sqrt, |..|) continue with term t?"""
        if self.at("BIN", "times") and self.at("PRE", None, 1) and self.peek(1).val in BIGOPS:
            return False  # "of x sub j plus beta times the sum ...": beta belongs to the next term
        if ctx is not None and ctx.in_exponent and not self._single(first) and not isinstance(first, N.Group):
            return False  # "e to the i pi plus one" = e^{i pi} + 1, but "x to the n plus one" = x^{n+1}
        if isinstance(t, N.Sym) and t.t == "C" and self.eof():
            return False  # "+ C" closing an antiderivative stays outside
        if ctx is not None and ctx.in_fnarg and isinstance(t, N.Sym) and t.t in (r"\ell", "L"):
            return False  # "f of x minus ell": a limit value is subtracted from f(x), never an increment
        if ctx is not None and ctx.in_exponent and isinstance(t, (N.Apply, N.Pow)):
            return False  # "h to the k plus f superscript n of theta": the exponent ends at k
        if t.plain and not isinstance(t, N.Text):
            return True
        if not first.plain and isinstance(first, N.Delim) and isinstance(t, N.Delim):
            return True
        if not first.plain and isinstance(first, N.Delim) and isinstance(t, N.Prod) and isinstance(t.factors[0], N.Delim):
            return True
        return False

    def terms_node(self, terms: list) -> N.Node:
        if len(terms) == 1:
            op, t = terms[0]
            if op in ("-", "+", r"\pm"):
                return N.Neg(t, op)
            return t
        return N.Sum([(op, t) for op, t in terms])

    def fraction(self, terms: list, ctx: Ctx) -> bool:
        """Handle 'over' after `terms`; mutate terms in place.  False = not a fraction here.

        Numerator choice (spoken convention):
          * differential fraction ("d p by d t", "partial L by partial q"): numerator starts at the
            last d / partial ("mu naught partial E by partial t" = mu_0 * dE/dt);
          * after an explicit "times", only the factor after the last "times";
          * otherwise the last term, reaching back across plus/minus over terms of the same kind
            (all plain or all function values), never across a sum/integral/fraction; a single
            decorated term (v^2, T_C) is the numerator on its own.
        """
        self.take()  # over / by / divided by
        self.skip_fill()
        op, last = terms[-1]
        num_has_diff = self._has_differential(last)
        den_diff = num_has_diff and (self.is_diff() or self.at("PRE", "partial") or self.at("PRE", "partial2")
                                     or (self.at("SYM") and self.peek().text == "d"))
        if ctx.in_exponent and not self._has_group(last):
            return False
        prefix_factors: list = []
        prefix_ops: list = []
        start = len(terms) - 1
        if den_diff and isinstance(last, N.Prod):
            k = len(last.factors) - 1
            while k > 0 and not self._is_differential(last.factors[k]):
                k -= 1
            prefix_factors, prefix_ops = last.factors[:k], last.ops[:k]
            rest = last.factors[k:]
            num = rest[0] if len(rest) == 1 else N.Prod(rest, last.ops[k:])
            multi = False
        elif den_diff:
            num, multi = last, False
        elif isinstance(last, N.Prod) and any(o != "" for o in last.ops):
            k = max(j for j, o in enumerate(last.ops) if o != "") + 1
            prefix_factors, prefix_ops = last.factors[:k], last.ops[:k - 1] + [last.ops[k - 1]]
            rest = last.factors[k:]
            num = rest[0] if len(rest) == 1 else N.Prod(rest, last.ops[k:])
            multi = False
        else:
            if not self._decorated(last):
                kind = last.plain
                while start > 0:
                    prev = terms[start - 1][1]
                    if isinstance(prev, (N.BigOp, N.Frac)) or terms[start][0] not in ("+", "-", r"\pm", r"\mp") \
                            or prev.plain != kind or self._ends_with_frac(prev):
                        break
                    start -= 1
            multi = start < len(terms) - 1
            if multi:
                inner = [list(x) for x in terms[start:]]
                if start > 0:
                    inner[0][0] = ""
                num = N.Sum([(o, t) for o, t in inner])
            else:
                num = last
        # "three over two k T": a number over a number is a coefficient
        if isinstance(num, N.Sym) and num.num and num.t not in ("1",) and self.at("NUM") and \
                not (self.peek(1) is not None and self.peek(1).kind in ("BIN",) and self.peek(1).val in ("+", "-")):
            den = N.Sym(self.take().val, num=True)
        else:
            den = self.parse_den(ctx, diff=den_diff,
                                 allow_sum=multi or isinstance(num, (N.Sum, N.Group)) or self._has_group(num))
        if den is None:
            return False
        if not den_diff and isinstance(den, (N.Sum, N.Prod)) and not self._has_group(den):
            self.guess("where the denominator ends")
        if multi and not den_diff:
            self.guess("where the numerator starts")
        frac: N.Node = N.Frac(num, den)
        if self.at("AT") and "AT" not in ctx.stops and not ctx.auto:
            save = self.i
            self.take()
            arg = self.parse_add(ctx.stop("TIMES", restricted=True))
            if arg is not None:
                frac = N.Apply(frac, [arg], "paren")
            else:
                self.i = save
        if self.at("END"):
            self.take()
        extra: list = []
        if den_diff:
            # factors after a differential fraction: "partial f by partial x  x hat"
            while self.starts_factor(ctx.stop("OVER")) and not self.at("FILL"):
                f = self.parse_factor(ctx)
                if f is None:
                    break
                extra.append(f)
        node: N.Node = frac
        if prefix_factors or extra:
            node = N.Prod(prefix_factors + [frac] + extra, prefix_ops + [""] * len(extra))
        before_rest = node
        node = self.times_rest(node, ctx)
        if node is not before_rest and not den_diff and not (isinstance(num, N.Sym) and num.num and isinstance(den, N.Sym) and den.num):
            self.guess("that the factors after a fraction multiply it (not part of the denominator)")
        if multi:
            outer = terms[start][0] if start > 0 else ""
        else:
            outer = op
        del terms[start:]
        terms.append([outer, node])
        return True

    def _ends_with_frac(self, n: N.Node) -> bool:
        if isinstance(n, N.Frac):
            return True
        if isinstance(n, N.Prod):
            return any(isinstance(f, N.Frac) for f in n.factors)
        return False

    def _has_differential(self, n: N.Node) -> bool:
        if self._is_differential(n):
            return True
        if isinstance(n, N.Prod):
            return any(self._is_differential(f) for f in n.factors)
        if isinstance(n, N.Neg):
            return self._has_differential(n.child)
        return False

    def _has_group(self, n: N.Node) -> bool:
        if isinstance(n, (N.Group, N.Tuple)):
            return True
        if isinstance(n, (N.Pow, N.Sub, N.Prime, N.Fact)):
            return self._has_group(n.base)
        if isinstance(n, N.Prod):
            return any(self._has_group(f) for f in n.factors)
        if isinstance(n, N.Neg):
            return self._has_group(n.child)
        return False

    def _decorated(self, n: N.Node) -> bool:
        if isinstance(n, (N.Sub, N.Pow)):
            return True
        if isinstance(n, N.Neg):
            return self._decorated(n.child)
        return False

    def _is_differential(self, n: N.Node) -> bool:
        if isinstance(n, N.Sym) and n.t == "d":
            return True
        if isinstance(n, N.Pow) and isinstance(n.base, N.Sym) and n.base.t in ("d", r"\partial"):
            return True
        if isinstance(n, Partial):
            return True
        return False

    def parse_den(self, ctx: Ctx, diff: bool = False, allow_sum: bool = True) -> N.Node | None:
        dctx = ctx.stop("TIMES", "OVER", "ALLOVER", in_den=True)
        if diff:
            dctx = dctx.stop("AT")  # "partial f over partial x sub j at x" = (df/dx_j)(x)
        self.skip_fill()
        if diff:
            parts = []
            while self.is_diff() or self.at("PRE", "partial"):
                if self.at("PRE"):
                    self.take()
                    v = self.parse_factor(dctx.stop("ADD"))
                    if v is None:
                        break
                    parts.append(Partial(v))
                else:
                    self.take()
                    v = self.parse_factor(dctx.stop("ADD"))
                    if v is None:
                        break
                    parts.append(N.Prod([N.Sym("d"), v]))
            if parts:
                return parts[0] if len(parts) == 1 else N.Prod(parts)
        first = self.parse_compose(dctx)
        if first is None:
            return None
        if self.at("BIN") and self.peek().val in ("+", "-") and self._single(first) and not self.stopped(dctx)                 and not allow_sum and not (isinstance(first, N.Sym) and first.t == "1"):
            # "a over b plus c": the denominator is the next term only (the numerator is not a sum)
            self.guess(f"that the denominator ends before '{'plus' if self.peek().val == '+' else 'minus'}'")
            return first
        if self.at("BIN") and self.peek().val in ("+", "-") and self._single(first) and not self.stopped(dctx):
            terms = [["", first]]
            sctx = ctx.stop("OVER", "ALLOVER", in_den=True)
            while self.at("BIN") and self.peek().val in ("+", "-"):
                save = self.i
                op = self.take().val
                # "x plus one over x minus one times z": a 'times' stays inside a denominator that took a sum
                t = self.parse_times(sctx)
                if t is None or not (self._single(t) or isinstance(t, N.Prod) and all(self._single(f) for f in t.factors)) or self.at("OVER") or (self.at("BIN") and self.peek().val == "over") \
                        or (isinstance(t, N.Sym) and t.t == r"\cdots"):
                    self.i = save
                    break
                terms.append([op, t])
            if len(terms) > 1:
                return N.Sum([(o, t) for o, t in terms])
        return first

    def _single(self, n: N.Node) -> bool:
        return isinstance(n, (N.Sym, N.Sub, N.Pow, N.Accent, N.Prime, N.Group)) and n.plain

    # ------------------------------------------------------------------ products
    def parse_times(self, ctx: Ctx, first: bool = False, sign: str = "") -> N.Node | None:
        if sign == "-" and self.at("NUM") and self.at("TOTHE", None, 1):
            # "minus one to the power s" -> (-1)^s
            num = self.take()
            base = N.Sym("-" + num.val, num=True)
            node = self.postfix(base, ctx)
            self._neg_base = True
            left = self.implicit_rest(node, ctx)
            return self.times_rest(N.Raw(left.tex(), plain=True) if False else left, ctx, signed_num=True)
        left = self.parse_compose(ctx)
        if left is None:
            return None
        return self.times_rest(left, ctx)

    def times_rest(self, left: N.Node, ctx: Ctx, signed_num: bool = False) -> N.Node:
        factors, ops = [left], []
        if isinstance(left, N.Prod) and all(o == "" for o in left.ops) and False:
            factors, ops = list(left.factors), list(left.ops)
        while not self.eof() and not self.stopped(ctx) and "TIMES" not in ctx.stops and not ctx.no_times:
            tok = self.peek()
            if not (tok.kind == "BIN" and tok.val in TIMESOPS):
                break
            if tok.val == "dot" and not self.starts_factor(ctx, 1) and not self.is_diff(1):
                break
            save = self.i
            self.take()
            self.skip_fill()
            octx = ctx.stop(in_integral=ctx.in_integral)
            if self.is_diff():
                d = self.take()
                v = self.parse_factor(octx)
                operand = N.Prod([N.Sym("d"), v]) if v is not None else None
            elif self.at("BIN", "-") and self.starts_factor(octx, 1):
                self.take()  # "a times negative b"
                operand = self.parse_compose(octx)
                operand = N.Neg(operand) if operand is not None else None
            else:
                operand = self.parse_compose(octx)
            if operand is None:
                self.i = save
                break
            # 'times' follows normal precedence: "a times b plus c" = ab + c.  The one idiom kept, as a guess:
            # "p times one minus p" at the end of a product -> p(1-p) (a single letter after "one minus/plus")
            if isinstance(operand, N.Sym) and operand.t == "1" and self.at("BIN") and self.peek().val in ("+", "-") \
                    and not ctx.in_exponent and not ctx.restricted and "ADD" not in ctx.stops:
                s2 = self.i
                op = self.take().val
                t = self.parse_factor(octx) if self.at("SYM") else None
                atom = isinstance(t, N.Sym) and not t.num and not isinstance(t, N.Text)
                ends = self.eof() or self.stopped(ctx) or any(self.at(k) for k in ("REL", "COMMA", "END", "LOGIC", "RP"))
                if atom and ends:
                    operand = N.Sum([("", operand), (op, t)])
                    self.guesses += 1
                    note = f"read 'times one {'minus' if op == '-' else 'plus'} {t.tex()}' as a factor (1{op}{t.tex()})"
                    if note not in self.notes:
                        self.notes.append(note)
                else:
                    self.i = s2
            if ctx.restricted and not operand.plain and not ctx.in_integral:
                self.i = save
                break
            factors.append(operand)
            op_tex = {"times": "t", "dot": r"\cdot", r"\times": r"\times", "*": "*"}[tok.val]
            if op_tex == "" and isinstance(operand, (Op,)) :
                pass
            ops.append(op_tex)
        if len(factors) == 1:
            return left
        return N.Prod(factors, ops)

    def parse_compose(self, ctx: Ctx) -> N.Node | None:
        first = self.parse_implicit(ctx)
        if first is None:
            return None
        items = [first]
        while self.at("BIN", r"\circ") and not self.stopped(ctx):
            save = self.i
            self.take()
            nxt = self.parse_implicit(ctx)
            if nxt is None:
                self.i = save
                break
            items.append(nxt)
        return items[0] if len(items) == 1 else N.Compose(items)

    def parse_implicit(self, ctx: Ctx) -> N.Node | None:
        self.skip_fill_before_factor(ctx)
        first = self.parse_factor(ctx)
        if first is None:
            return None
        return self.implicit_rest(first, ctx)

    def skip_fill_before_factor(self, ctx: Ctx) -> None:
        while self.at("FILL") and self.peek().val != "a" and self.starts_factor(ctx, 1):
            self.dropped.append(self.take().text)

    def implicit_rest(self, first: N.Node, ctx: Ctx) -> N.Node:
        factors = [first]
        while not self.eof() and self.starts_factor(ctx):
            if self.at("FILL"):
                self.skip_fill_before_factor(ctx)
            tok = self.peek()
            if ctx.in_integral and self.is_diff():
                break
            if ctx.in_fnarg and ctx.no_times and len(factors) == 1 and isinstance(first, N.Sym) and len(first.t) == 1 \
                    and first.t.isalpha() and tok.kind == "SYM" and len(tok.val) == 1 and tok.val.isalpha() \
                    and not self.at("OF", None, 1) and self.i >= 2 and self.t[self.i - 2].kind == "OF":
                break  # "H f of x u" = H_f(x) u: a letter argument is one letter ("f of x plus t v" keeps tv)
            if ctx.in_den and tok.kind == "SYM" and self.at("POST", None, 1) and \
                    self.peek(1).val == ("acc", "\\vec"):
                break  # "one over mu naught E vector cross B vector": a vector is not divided by
            if ctx.restricted and tok.kind == "PRE" and tok.val in ("ket", "bra"):
                break  # "root n ket n minus one": the ket follows the root
            f = self.parse_factor(ctx)
            if f is None:
                break
            factors.append(f)
        # evaluated from a to b
        if self.at("PRE", "evalfrom") and not self.stopped(ctx) and not ctx.in_args:
            save = self.i
            self.take()
            a = self.parse_add(ctx.stop("TO"))
            if a is not None and self.at("TO"):
                self.take()
                b = self.parse_factor(ctx)
                if b is not None:
                    inner = factors[0] if len(factors) == 1 else N.Prod(factors)
                    return N.Raw("[" + inner.tex() + "]_{" + a.tex() + "}^{" + b.tex() + "}")
            self.i = save
        factors = self.merge_brakets(factors)
        factors = self.merge_partials(factors)
        factors = self.merge_hessian(factors)
        if len(factors) == 1:
            return factors[0]
        return N.Prod(factors)

    def merge_hessian(self, fs: list) -> list:
        """'H f' is the Hessian of f, written H_f ('H f of x' -> H_f(x), 'H f transpose' -> H_f^T)."""
        out: list = []
        k = 0
        while k < len(fs):
            f = fs[k]
            if isinstance(f, N.Sym) and f.t == "H" and k + 1 < len(fs):
                g = fs[k + 1]
                if isinstance(g, N.Sym) and g.t in ("f", "g"):
                    out.append(N.Sub(f, g.t))
                    k += 2
                    continue
                if isinstance(g, N.Apply) and isinstance(g.fn, N.Sym) and g.fn.t in ("f", "g"):
                    out.append(N.Apply(N.Sub(f, g.fn.t), g.args, g.style))
                    k += 2
                    continue
                if isinstance(g, N.Pow) and isinstance(g.base, N.Sym) and g.base.t in ("f", "g"):
                    out.append(N.Pow(N.Sub(f, g.base.t), g.exp))
                    k += 2
                    continue
            out.append(f)
            k += 1
        return out

    def merge_brakets(self, fs: list) -> list:
        out: list = []
        k = 0
        while k < len(fs):
            f = fs[k]
            if isinstance(f, N.Bra):
                if k + 1 < len(fs) and isinstance(fs[k + 1], N.Ket):
                    out.append(N.BraKet(f.child, None, fs[k + 1].child))
                    k += 2
                    continue
                if k + 2 < len(fs) and isinstance(fs[k + 2], N.Ket):
                    out.append(N.BraKet(f.child, fs[k + 1], fs[k + 2].child))
                    k += 3
                    continue
            out.append(f)
            k += 1
        return out

    def merge_partials(self, fs: list) -> list:
        """'partial f partial x' -> \\frac{\\partial f}{\\partial x}."""
        out: list = []
        k = 0
        while k < len(fs):
            f = fs[k]
            if isinstance(f, Partial) and f.arg is not None and f.sub is None and k + 1 < len(fs) \
                    and isinstance(fs[k + 1], Partial) and fs[k + 1].arg is not None and fs[k + 1].sub is None:
                den = [fs[k + 1]]
                j = k + 2
                while j < len(fs) and isinstance(fs[j], Partial) and fs[j].sub is None and f.power:
                    den.append(fs[j])
                    j += 1
                out.append(N.Frac(f, den[0] if len(den) == 1 else N.Prod(den)))
                k = j
                continue
            out.append(f)
            k += 1
        return out

    # ------------------------------------------------------------------ factors
    def parse_factor(self, ctx: Ctx) -> N.Node | None:
        prim = self.parse_primary(ctx)
        if prim is None:
            return None
        return self.postfix(prim, ctx)

    def postfix(self, base: N.Node, ctx: Ctx) -> N.Node:
        while not self.eof():
            tok = self.peek()
            k = tok.kind
            if k == "POST":
                kind, val = tok.val
                if kind == "pow" and ctx.in_fnarg and val in ("T", r"\top"):
                    break  # "J f of x transpose" = (Jf(x))^T
                if kind == "pow":
                    self.take()
                    base = N.Pow(base, val)
                    continue
                if kind == "pmod":
                    self.take()
                    base = N.Raw(base.tex() + r"\pmod{" + str(val) + "}")
                    continue
                if kind == "prime":
                    self.take()
                    base = N.Prime(base, val)
                    continue
                if kind == "fact":
                    self.take()
                    base = N.Fact(base)
                    continue
                if kind == "acc":
                    if val in (r"\hat", r"\vec") and self.at("SYM", None, 1) and len(self.peek(1).text) == 1 \
                            and isinstance(base, N.Sym) is False:
                        pass
                    self.take()
                    if isinstance(base, N.Sub) and val in (r"\hat", r"\vec", r"\tilde"):
                        base = N.Sub(N.Accent(base.base, val), base.sub)
                    elif isinstance(base, N.Pow) and val == r"\vec":
                        base = N.Pow(N.Accent(base.base, val), base.exp)
                    else:
                        base = N.Accent(base, val)
                    continue
                if kind == "sub":
                    self.take()
                    base = N.Sub(base, val)
                    continue
                if kind == "subtext":
                    self.take()
                    base = N.Sub(base, r"\mathrm{" + val + "}")
                    continue
                break
            if k == "PRE" and tok.val == "ket" and not self.starts_factor(ctx, 1):
                self.take()
                base = N.Ket(base)
                continue
            if k == "BIN" and tok.val == "dot" and not self.starts_factor(ctx, 1) and not self.is_diff(1):
                self.take()
                base = N.Accent(base, r"\dot")
                continue
            if k == "SUB":
                save = self.i
                self.take()
                content = self.parse_sub_content(ctx)
                if content is None:
                    self.i = save
                    break
                base = N.Sub(base, content)
                continue
            if k == "SUP":
                save = self.i
                self.take()
                content = self.parse_sub_content(ctx, sup=True)
                if content is None:
                    self.i = save
                    break
                paren = isinstance(base, N.Sym) and len(base.t) == 1 and base.t.islower() and self.at("OF")
                base = N.Pow(base, content, paren_order=paren)
                continue
            if k == "TOTHE" and "TOTHE" not in ctx.stops:
                save = self.i
                self.take()
                exp = self.parse_exponent(ctx, base=base)
                if exp is None:
                    self.i = save
                    break
                paren = isinstance(base, N.Sym) and base.t in ("f", "g", "h", "y") and self.at("OF")
                base = N.Pow(base, exp, paren_order=paren)
                continue
            if k == "OF" and "OF" not in ctx.stops and self.applicable(base):
                save = self.i
                self.take()
                self.skip_fill()
                # "d of g composed with f at x" = d(g o f)(x): the point belongs to the differential
                args = self.parse_args(ctx.stop("AT") if isinstance(base, N.Sym) and base.t == "d" else ctx,
                                       letter=True)
                if not args:
                    self.i = save
                    break
                base = N.Apply(base, args, "paren")
                continue
            if k == "OF" and ctx.in_exponent and isinstance(base, N.Sym) and len(base.t) == 1 and base.t.isupper() \
                    and self.peek(1) is not None and self.peek(1).kind in ("SYM", "NUM"):
                # "e to the minus capital A of t" -> e^{-A(t)}
                save = self.i
                self.take()
                arg = self.parse_primary(ctx.stop("OF"))
                if arg is None:
                    self.i = save
                    break
                base = N.Apply(base, [arg], "paren")
                continue
            if k == "BIN" and tok.val == "choose" and self.starts_factor(ctx, 1):
                # "n choose k" -> binomial coefficient
                self.take()
                low = self.parse_primary(ctx)
                if low is None:
                    break
                base = N.Raw(r"\binom{" + base.tex() + "}{" + low.tex() + "}", plain=True, delimited=True, atom=True)
                continue
            if k == "APPLY" and isinstance(base, N.Apply):
                # "d f of x applied to h" -> df(x)(h)
                save = self.i
                self.take()
                self.skip_fill()
                arg = self.parse_factor(ctx.stop("OF"))
                if arg is None:
                    self.i = save
                    break
                base = N.Apply(base, [arg], "paren")
                continue
            if k == "AT" and "AT" not in ctx.stops and not ctx.auto:
                save = self.i
                self.take()
                self.skip_fill()
                arg = self.parse_add(ctx.stop("TIMES", "CIRC", "COMMA", restricted=True))
                if arg is None:
                    self.i = save
                    break
                base = N.Apply(base, [arg], "paren")
                continue
            if k == "NUM" and isinstance(base, N.Sym) and base.t == "d" and tok.val in ("2", "3") \
                    and self.at("SYM", None, 1):
                # "d two x by d t squared" -> d^2 x
                self.take()
                base = N.Pow(base, tok.val)
                continue
            if k == "NUM" and isinstance(base, N.Sym) and base.t in ("C", "L") and self.i >= 2 and \
                    "." not in tok.val and (self.t[self.i - 2].text in ("a", "class", "of class") or
                                            (self.t[self.i - 2].kind == "REL" and self.t[self.i - 2].val in
                                             (r"\in", r"\notin", r"\subseteq"))):
                # "a C one bijection", "belong to L two": function classes C^1, L^2 (C one alone is C_1)
                self.take()
                base = N.Pow(base, tok.val)
                continue
            if k == "NUM" and self.letter_base(base) and "." not in tok.val and len(tok.val) <= 2 \
                    and not self.at("FRAC", None, 1) and not self.at("UNIT", None, 1) and not ctx.in_exponent:
                # "m one" -> m_1 , "omega zero" -> omega_0
                self.take()
                base = N.Sub(base, tok.val)
                continue
            if k == "SYM" and isinstance(base, N.Accent) and base.acc == r"\vec" and tok.text in ("i", "j", "k", "n") \
                    and (self.peek(1) is None or self.peek(1).kind in ("REL", "BIN", "COMMA", "RP")):
                # "vector F i" -> \vec F_i
                self.take()
                base = N.Sub(base, tok.val)
                continue
            if k == "SYM" and self.letter_sub_pair(base, tok):
                self.take()
                base = N.Sub(base, tok.val)
                continue
            break
        return base

    def letter_base(self, n: N.Node) -> bool:
        if isinstance(n, N.Sym) and not n.num and not n.word:
            t = n.t
            return (len(t) == 1 and t.isalpha() and t not in "e") or (t.startswith("\\") and t[1:].isalpha() and t not in (r"\infty", r"\hbar", r"\nabla", r"\cdots", r"\emptyset", r"\partial"))
        if isinstance(n, N.Accent):
            return self.letter_base(n.base)
        return False

    def letter_sub_pair(self, base: N.Node, tok: Tok) -> bool:
        """sigma x -> sigma_x, S y -> S_y, T C -> T_C, d o -> d_o, E n -> E_n (physics habits)."""
        b = base.base if isinstance(base, N.Accent) else base
        if not isinstance(b, N.Sym) or tok.text != tok.val:
            return False
        v = tok.val
        if b.t in (r"\sigma", "S", "L", "J") and v in ("x", "y", "z"):
            nxt = self.peek(1)
            return nxt is None or nxt.kind != "OF"
        if b.t == "T" and v in ("C", "H"):
            return True
        if v == "o" and len(b.t) == 1:
            return True
        if b.t == "d" and v == "i" and (self.peek(1) is None or self.peek(1).kind in ("REL", "RP", "COMMA") or
                                        (self.peek(1).kind == "BIN" and self.peek(1).val in ("+", "-"))):
            return True  # lens distances d_o, d_i ("d i over d t" stays a derivative)
        if b.t == "E" and v in ("n", "i") and (self.peek(1) is None or self.peek(1).kind in ("REL", "BIN", "RP", "COMMA")):
            return True
        return False

    def applicable(self, n: N.Node) -> bool:
        if isinstance(n, N.Sym):
            return not n.num and n.t not in (r"\infty", r"\cdots", r"\emptyset") and not n.word
        if isinstance(n, (N.Sub, N.Prime, N.Accent)):
            return self.applicable(n.base) if not isinstance(n, N.Prime) else True
        if isinstance(n, N.Pow):
            return n.paren_order or (isinstance(n.exp, str) and n.exp in ("-1", "T", r"\dagger", "*")) or \
                (not isinstance(n.exp, str) and isinstance(n.base, N.Sym) and n.base.t in ("f", "g"))
        if isinstance(n, N.Apply):
            return n.style == "paren" and not isinstance(n.fn, str)
        if isinstance(n, N.Raw):
            return n.t.startswith(r"\operatorname") or n.atom
        return False

    def parse_args(self, ctx: Ctx, letter: bool = False, and_sep: bool = False) -> list:
        actx = ctx.stop("COMMA", "THROUGH", "AND", "ALLOVER", restricted=True, no_times=letter, setctx=False,
                        in_args=True)
        if letter:
            actx = actx.stop("OVER", in_fnarg=True)
        args: list = []
        a = self.parse_arg_item(actx)
        if a is None:
            return []
        args.append(a)
        while True:
            if self.at("THROUGH") and not (letter and ctx.in_args):
                save = self.i
                self.take()
                self.skip_fill()
                b = self.parse_arg_item(actx)
                if b is None:
                    self.i = save
                    break
                args += [N.Sym(r"\ldots"), b]
                continue
            if self.at("COMMA") or (and_sep and self.at("AND")):
                save = self.i
                self.take()
                self.skip_fill()
                if self.at("PRE") and self.peek().val in LOGIC_PRE:
                    self.i = save
                    break
                b = self.parse_arg_item(actx)
                if b is None:
                    self.i = save
                    break
                args.append(b)
                continue
            break
        return args

    def parse_arg_item(self, ctx: Ctx) -> N.Node | None:
        a = self.parse_add(ctx)
        if a is None:
            return None
        if self.at("BIN", "given"):
            save = self.i
            self.take()
            b = self.parse_add(ctx)
            if b is None:
                self.i = save
                return a
            return N.Rel([a, r"\mid", b])
        return a

    def parse_exponent(self, ctx: Ctx, base: N.Node | None = None) -> N.Node | None:
        if self.at("FILL"):
            self.skip_fill()
        if self.at("ORD"):
            tok = self.take()
            if self.at("TOTHE") and self.peek().text == "power":
                self.take()
            return N.Sym(tok.val, num=tok.val.isdigit())
        if self.at("WORD") and self.peek().text == "second" or (self.at("UNIT") and self.peek().text in ("second", "seconds")):
            self.take()
            if self.at("TOTHE") and self.peek().text == "power":
                self.take()
            return N.Sym("2", num=True)
        ectx = Ctx(stops=ctx.stops | frozenset({"TIMES", "COMMA", "AND", "OR", "REL", "LOGIC", "AS", "FOR",
                                                "WITH", "OF", "ALLOVER"} if not self.ahead({"END"}, {"REL", "LOGIC", "COMMA"}) else {"END"}),
                   restricted=True, no_times=True, no_fn=True, in_integral=ctx.in_integral, in_exponent=True,
                   auto=ctx.auto)
        if self.ahead({"END"}, {"REL", "LOGIC", "COMMA"}) and False:
            pass
        bounded = self.ahead({"END"}, {"REL", "LOGIC", "COMMA"})
        e = self.parse_add(ectx)
        if e is None:
            return None
        if isinstance(e, N.Sym) and e.t in ("f", "g", "h", "u", "v", "s") and self.at("OF") and \
                self.peek(1) is not None and self.peek(1).kind in ("SYM", "NUM"):
            # "e to the g of x": a function value in the exponent, e^{g(x)}
            save_of = self.i
            self.take()
            arg = self.parse_factor(ectx.stop(in_exponent=True))
            if arg is not None:
                e = N.Apply(e.t, [arg], "paren")
            else:
                self.i = save_of
        if self.at("END"):
            self.take()
        explicit = self.at("TOTHE") and self.peek().text == "power"
        if explicit:
            self.take()
        if not bounded and not explicit and isinstance(base, N.Sym) and base.t == "e" and self.at("BIN", "over") and self.peek(1) is not None and self.peek(1).kind == "NUM":
            # "e to the minus x squared over two": the Gaussian e^{-x^2/2} is by far the usual meaning
            s3 = self.i
            self.take()
            den = self.parse_factor(ectx)
            if den is None:
                self.i = s3
            else:
                e = N.Neg(N.Frac(e.child, den), e.sign) if isinstance(e, N.Neg) else N.Frac(e, den)
                self.guess("that 'over' after the exponent of e stays in the exponent (e^{-x^2/2})")
                return e
        if not bounded and not explicit and isinstance(base, N.Sym) and base.t == "e" and self.at("BIN", "over"):
            self.guess("that 'over' after the exponent of e divides the whole power (e^{a}/b)")
        if isinstance(e, N.Sum) and not bounded and not explicit:
            self.guess("where the exponent ends ('to the k minus one')")
        return e

    def _next_kind(self, kind: str) -> int:
        for j in range(self.i, len(self.t)):
            if self.t[j].kind == kind:
                return j
        return len(self.t)

    def parse_sub_content(self, ctx: Ctx, sup: bool = False, single: bool = False) -> N.Node | str | None:
        self.skip_fill()
        tok = self.peek()
        if tok is None:
            return None
        parts: list[str] = []
        # "v subscript r m s end subscript": everything up to the closing words is the subscript
        if not single and self.ahead({"ENDSUB"}, {"REL", "LOGIC", "COMMA", "SUB", "SUP"} if tok.kind != "SYM" else
                                     {"REL", "LOGIC", "COMMA"}):
            save = self.i
            if all(t.kind == "SYM" and len(t.val) == 1 for t in self.t[self.i:self._next_kind("ENDSUB")]):
                letters = [self.take().val for _ in range(self._next_kind("ENDSUB") - self.i)]
                self.take()
                return r"\mathrm{" + "".join(letters) + "}" if len(letters) > 2 else "".join(letters)
            body = self.parse_add(ctx.stop("ENDSUB", restricted=False))
            if body is not None and self.at("ENDSUB"):
                self.take()
                return body.tex()
            self.i = save
        if tok.kind == "POST" and tok.val[0] == "sub":
            self.take()  # "u subscript naught"
            return tok.val[1]
        if tok.kind == "LP" and tok.val == "(":
            save = self.i
            g = self.parse_primary(ctx)  # "z subscript open paren n plus one close paren"
            if g is not None:
                return N.ungroup(g).tex() if hasattr(N, "ungroup") else g.tex()
            self.i = save
        wordy = tok.kind == "WORD" or (tok.kind == "REL" and tok.text in ("in", "out")) or \
            (tok.kind == "SYM" and tok.val.startswith(r"\text"))
        if wordy or (tok.kind == "POST" and tok.val[0] == "subtext"):
            self.take()
            if tok.kind == "POST":
                return r"\mathrm{" + tok.val[1] + "}"
            words = [tok.text]
            self.named.add(tok.text)
            # "V subscript peak to peak": a run of words, joined by 'to' / 'and'
            while (self.at("WORD") or (self.at("TO") and self.at("WORD", None, 1))) and not self.stopped(ctx):
                words.append(self.take().text)
                self.named.add(words[-1])
            if self.at("ENDSUB"):
                self.take()  # "E subscript kinetic end subscript"
            return r"\mathrm{" + r"\;".join(words) + "}"
        if tok.kind == "NUM":
            while self.at("NUM") and (not parts or len(self.peek().val) == 1):
                parts.append(self.take().val)
                if len(parts[0]) > 1:
                    break
            kind = "num"
        elif tok.kind == "SYM":
            kind = "letter"
            first = self.take()
            node: N.Node = N.Sym(first.val)
            if sup and self.at("SUB") and first.val.startswith("\\"):
                # "delta super mu sub lambda": Greek indices are tensor indices, the subscript belongs to the
                # base (delta^mu_lambda), not to mu
                self.guess("that a subscript after a Greek superscript index belongs to the base")
            while self.at("SUB") and not (sup and first.val.startswith("\\")):
                save = self.i
                self.take()
                inner = self.parse_sub_content(ctx)
                if inner is None:
                    self.i = save
                    break
                node = N.Sub(node, inner)
            if self.at("POST") and self.peek().val[0] == "acc" and False:
                pass
            parts.append(node.tex())
            while self.at("SYM") and not self.stopped(ctx) and not single:
                nxt = self.peek(1)
                if sup and first.val.startswith("\\") and nxt is not None and nxt.kind == "SUB" and \
                        self.peek().val.startswith("\\"):
                    parts.append(self.take().val)  # "T super mu nu sub alpha": the last index, then the base's subscript
                    break
                if nxt is not None and nxt.kind in ("SUB", "OF", "TOTHE", "SUP") or (nxt is not None and nxt.kind == "POST" and nxt.val[0] in ("pow", "acc", "prime", "sub")):
                    break
                if self.is_diff() and ctx.in_integral:
                    break
                cand = self.peek()
                if cand.val.startswith(r"\mathbb") or cand.val.startswith(r"\text"):
                    break
                parts.append(self.take().val)
        else:
            return None
        content = " ".join(parts) if kind == "letter" else "".join(parts)
        content = content.replace(" ", "") if all(len(p) == 1 for p in parts) else content
        # "y sub k plus one" -> y_{k+1}
        after = self.peek(2)
        if self.at("BIN") and self.peek().val in ("+", "-") and self.at("NUM", None, 1) and \
                self.peek(1).val in ("1", "2") and kind == "letter" and \
                (after is None or after.kind in ("REL", "RELC", "OF", "COMMA", "RP", "END", "LOGIC")):
            op = self.take().val
            content += op + self.take().val
        return content

    # ------------------------------------------------------------------ primaries
    def parse_primary(self, ctx: Ctx) -> N.Node | None:
        self.skip_fill_before_factor(ctx)
        tok = self.peek()
        if tok is None or self.stopped(ctx):
            return None
        k = tok.kind
        if k == "NUM":
            self.take()
            if self.at("FRAC"):
                d = self.take().val
                return N.Frac(N.Sym(tok.val, num=True), N.Sym(d, num=True))
            return N.Sym(tok.val, num=True)
        if k == "FRAC1" or k == "FRAC":
            self.take()
            return N.Frac(N.Sym("1", num=True), N.Sym(tok.val, num=True))
        if k == "UNIT":
            self.take()
            return N.Unit(tok.val)
        if k == "SYM":
            if ctx.in_integral and self.is_diff() and False:
                return None
            self.take()
            val = tok.val
            if ctx.setctx and tok.text in BLACKBOARD:
                val = BLACKBOARD[tok.text]
            if val.startswith(r"\text"):
                return N.Sym(val, word=True)
            if val == "k_{B}":
                return N.Sub(N.Sym("k"), "B")
            if val == r"+\infty":
                return N.Neg(N.Sym(r"\infty"), "+")
            if val == r"-\infty":
                return N.Neg(N.Sym(r"\infty"), "-")
            return N.Sym(val)
        if k == "LP":
            return self.parse_group(ctx)
        if k == "FN":
            return self.parse_fn(ctx)
        if k == "PRE":
            return self.parse_pre(ctx)
        if k == "POST" and tok.val[0] == "acc" and self.at("SYM", None, 1):
            self.take()
            inner = self.parse_primary(ctx)
            if inner is None:
                return None
            return N.Accent(inner, tok.val[1])
        if k == "FILL" and tok.val == "a" and self.at("FRAC", None, 1):
            self.take()
            d = self.take().val
            return N.Frac(N.Sym("1", num=True), N.Sym(d, num=True))
        if k == "ORD":
            self.take()
            return N.Sym(tok.val, num=True)
        return None

    def parse_group(self, ctx: Ctx) -> N.Node | None:
        save = self.i
        open_tok = self.take()
        gctx = Ctx(stops=frozenset({"RP", "COMMA", "THROUGH"}), setctx=ctx.setctx, auto=False,
                   in_integral=ctx.in_integral)
        items = []
        first = self.parse_statement(gctx)
        if first is None:
            self.i = save
            return None
        if self.at("BIN", "given"):
            s2 = self.i
            self.take()
            cond = self.parse_statement(gctx)
            if cond is not None:
                first = N.Rel([first, r"\mid", cond])  # "(X equals k given Y equals one)"
            else:
                self.i = s2
        items.append(first)
        while self.at("COMMA") or self.at("THROUGH"):
            through = self.at("THROUGH")
            self.take()
            nxt = self.parse_statement(gctx)
            if nxt is None:
                break
            if through:
                items.append(N.Sym(r"\ldots"))
            items.append(nxt)
        delim = open_tok.val
        if self.at("RP"):
            close = self.take()
            if delim == "(" and close.val == "]":
                delim = "["
        if len(items) > 1:
            # "open bracket x hat comma p hat close bracket" at the start of a statement: a commutator
            if len(items) == 2 and "bracket" in open_tok.text and save == 0:
                delim = "["
            return N.Tuple(items, delim)
        return N.Group(first, delim)

    # ------------------------------------------------------------------ named functions
    def parse_fn(self, ctx: Ctx) -> N.Node | None:
        save = self.i
        tok = self.take()
        tex, style = tok.val
        if style in ("card", "mag"):
            body = self.mag_body(ctx)
            if body is None:
                self.i = save
                return None
            return self.lift_power(N.Delim(body, "|", "|"))
        fn_tex = tex
        if tex == r"\operatorname{Mat}":
            m = self.mat_basis(ctx)
            if m is not None:
                return m
        # power on the function name: "sine squared x", "cos squared theta"
        if self.at("POST") and self.peek().val[0] == "pow" and self.peek().val[1] in ("2", "3"):
            fn_tex = tex + "^{" + self.take().val[1] + "}"
        if tex in (r"\max", r"\min", r"\sup", r"\inf") and self.at("BIN", "over"):
            self.take()
            dom = self.parse_add(ctx.stop("OF", setctx=True))
            if dom is not None and self.at("REL") and not self.at("OF"):
                # "the supremum over x in E of ...", "the maximum over t greater than zero of ...": a condition
                save = self.i
                rel = self.parse_rel(ctx.stop("OF", setctx=True), first=dom)
                if rel is not None and self.at("OF"):
                    dom = rel
                else:
                    self.i = save
            if self.at("OF"):
                self.take()
            body = self.restricted_body(ctx)
            return N.BigOp(tex, lower=dom, body=body)
        if style == "paren" and self.at("BIN", "over") and self.at("SYM", None, 1) and self.at("OF", None, 2):
            # "the spectrum over F of A" -> Sp_F(A)
            self.take()
            fn_tex = fn_tex + "_{" + self.take().val + "}"
        if self.at("OF") and "OF" not in ctx.stops or (self.at("OF") and style in ("paren", "bracket")):
            self.take()
            self.skip_fill()
            if style in ("paren", "bracket"):
                a_start = self.i
                args = self.parse_args(ctx.stop("OVER"), and_sep=True)
                if fn_tex == "P" and len(args) == 2 and any(t.kind == "AND" for t in self.t[a_start:self.i]) and \
                        all(isinstance(N.ungroup(x), (N.Sym, N.Sub)) for x in args):
                    # "the probability of A and B": both events happen, P(A \cap B)
                    args = [N.Raw(args[0].tex() + r"\cap " + args[1].tex())]
            else:
                # "sine of x plus y": the argument is one term, the sum continues outside (\sin x + y);
                # a sum inside has to be said ("sine of the quantity x plus y")
                if style == "alg":
                    # det, ker, im, rank, dim take a matrix, map or space: "kernel of lambda I minus A" =
                    # ker(lambda I - A), since a space minus a matrix means nothing
                    a = self.parse_add(ctx.stop("COMMA", "THROUGH", "AND", restricted=True, setctx=False))
                else:
                    # "cosine of alpha plus beta" = cos(alpha + beta) (a guess): the argument runs over plus and
                    # minus, but stops before a term that is itself a function value ("sine of x plus cosine of
                    # x"), at the constant of integration, at a relation and at 'times'
                    actx = ctx.stop("COMMA", "THROUGH", "AND", "ADD", "TIMES", restricted=True, setctx=False)
                    if self._own_argument():
                        actx = actx.stop("OVER")  # "sine of x over cosine of x" = sin(x)/cos(x), "sine of x over two" = sin(x/2)
                    explicit_group = self.at("LP")
                    a = self.parse_factor(actx) if explicit_group else self.parse_add(actx)
                    # "cosine of open parenthesis b close parenthesis minus c": the said brackets are the argument
                    terms = [("", a)] if a is not None and not explicit_group else []
                    while terms and self.at("BIN") and self.peek().val in ("+", "-") and not self.stopped(ctx) \
                            and not self.integration_constant():
                        n1 = self.peek(1)
                        if n1 is None:
                            break
                        j, fn_term = self.i + 1, False
                        while j < len(self.t) and not (self.t[j].kind in ("REL", "COMMA", "END", "LOGIC", "AND") or
                                                       self.t[j].kind == "BIN" and self.t[j].val in ("+", "-")):
                            if self.t[j].kind in ("FN", "PRE", "OF"):
                                fn_term = True  # "plus two cosine of x": the next term is a function value
                                break
                            j += 1
                        if fn_term:
                            break
                        s2 = self.i
                        op = self.take().val
                        t = self.parse_add(actx)
                        if t is None or isinstance(t, N.Text):
                            self.i = s2
                            break
                        terms.append((op, t))
                    if len(terms) > 1:
                        a = N.Sum(terms)
                        self.guess(f"that the argument of {tex} runs over the sum ({tex}(...))")
                args = [a] if a is not None else []
            if not args:
                self.i = save
                return None
            node = N.Apply(fn_tex, args, style)
            node.said_of = style == "alg"  # "the kernel of T" -> \ker(T) (nodes.Apply)
            if isinstance(args[0], N.Apply) and getattr(args[0], "said_of", False):
                args[0].said_of = False  # "the dimension of the kernel of f": \dim(\ker f), one pair of brackets
            return node
        if style == "paren" and tok.text.endswith(" of"):
            # "matrix of d f of x": the phrase carries its own 'of'
            args = self.parse_args(ctx.stop("OVER"), and_sep=True)
            if args:
                return N.Apply(fn_tex, args, style)
            self.i = save + 1
        if style in ("paren", "bracket"):
            if self.at("FILL") and self.peek().text == "that":
                self.take()
                rctx = ctx.stop("COMMA", "AND", "REL", restricted=True)
                lhs = self.parse_add(rctx)
                if lhs is not None and self.at("REL"):
                    op = self.take().val
                    rhs = self.parse_add(rctx)
                    a = N.Rel([lhs, op, rhs]) if rhs is not None else None
                else:
                    a = lhs
                if a is not None:
                    return N.Apply(fn_tex, [a], style)
            # "trace A", "P A"
            a = self.parse_factor(ctx.stop("COMMA"))
            if a is None:
                self.i = save
                return None
            return N.Apply(fn_tex, [a], style)
        if tex == r"\det" and self.ahead({"COMMA"}, {"REL", "LOGIC", "END"}):
            m = self.parse_matrix_body(ctx, env="vmatrix")
            if m is not None:
                return m
        # argument without 'of': a short product of plain factors ("sine theta", "cosine omega t")
        actx = ctx.stop("COMMA", restricted=True, no_fn=True, no_times=True)
        factors = []
        while self.starts_factor(actx) and not self.at("UNIT"):
            if self.at("PRE") and self.peek().val not in ("abs", "sqrt", "vec", "bold", "quantity"):
                break
            f = self.parse_factor(actx)
            if f is None:
                break
            factors.append(f)
            if isinstance(f, N.Delim):
                break
        if not factors:
            self.i = save
            return None
        arg = factors[0] if len(factors) == 1 else N.Prod(factors)
        return N.Apply(fn_tex, [arg], style)

    def _own_argument(self) -> bool:
        """At the argument in 'sine of x over cosine of x' or 'log of x over x': the fraction is of the function, since a
        second function value or the same letter on its own follows 'over' ("log of I over I naught" stays log(I/I_0))."""
        j = self.i
        while j < len(self.t) and (self.t[j].kind in ("SYM", "NUM") or self.t[j].kind == "POST" and self.t[j].val[0] == "pow"):
            j += 1
        if j == self.i or j + 1 >= len(self.t) or self.t[j].kind != "BIN" or self.t[j].val != "over":
            return False
        below = self.t[j + 1]
        if below.kind == "FN":
            return True
        # the same letter below, also as "x squared", "two x" or "the square root of x"
        k = j + 1
        while k < len(self.t) - 1 and (self.t[k].kind in ("NUM", "FILL", "OF") or self.t[k].kind == "PRE" and self.t[k].val == "sqrt"):
            k += 1
        below = self.t[k]
        k += 1
        if k < len(self.t) and self.t[k].kind == "POST" and self.t[k].val[0] == "pow":
            k += 1
        after = self.t[k] if k < len(self.t) else None
        return j == self.i + 1 and below.kind == "SYM" and below.val == self.t[self.i].val and below.val != r"\pi" and \
            (after is None or after.kind in ("REL", "RELC", "BIN", "COMMA", "AND", "IS", "WORD", "LOGIC", "THEN", "END", "FILL"))

    def integration_constant(self) -> bool:
        """At '+ c' / '+ a constant' closing a statement that has an integral: the constant of integration."""
        if not (self.at("BIN", "+") and any(t.kind == "PRE" and t.val in ("int", "intdef") or
                                             (t.kind == "PRE" and isinstance(t.val, str) and t.val.startswith("int"))
                                             for t in self.t[:self.i])):
            return False
        nxt = self.peek(1)
        if nxt is None:
            return False
        if not (nxt.kind == "SYM" and nxt.val in ("c", "C") or nxt.text in ("constant", "a constant")):
            return False
        after = self.peek(2)
        return after is None or after.kind in ("END", "COMMA", "REL", "LOGIC")

    def restricted_body(self, ctx: Ctx, extra_stops: tuple = ()) -> N.Node | None:
        """Body of sqrt / |..| / sums: plain continuation unless an 'end' is coming."""
        self.skip_fill()
        if self.ahead({"END"}, {"REL", "LOGIC", "COMMA", "THEN"}):
            body = self.parse_add(ctx.stop("END", *extra_stops, restricted=False))
            if self.at("END"):
                self.take()
            return body
        return self.parse_add(ctx.stop(*extra_stops, restricted=True))

    def lift_power(self, d: N.Node) -> N.Node:
        """|z squared| said as 'the absolute value of z squared' means |z|^2."""
        if isinstance(d, N.Delim):
            c = d.child
            if isinstance(c, N.Pow) and isinstance(c.base, N.Sym) and c.base.t in ("f", "g", "q") and \
                    not c.paren_order and not (isinstance(c.exp, str) and c.exp in ("2", "3", "-1", "T", "*", r"\dagger")):
                # "the absolute value of f superscript n plus one": a derivative order, |f^{(n+1)}|
                return N.Delim(N.Pow(c.base, c.exp, paren_order=True), d.left, d.right)
            if isinstance(c, N.Prod) and len(c.factors) > 1 and isinstance(c.factors[0], N.Pow) and \
                    isinstance(c.factors[0].exp, str) and N._simple(c.factors[0].base):
                # "norm of h squared epsilon of h" = ||h||^2 epsilon(h)
                p0 = c.factors[0]
                rest = c.factors[1:]
                return N.Prod([N.Pow(N.Delim(p0.base, d.left, d.right), p0.exp)] + rest)
            if isinstance(c, N.Pow) and isinstance(c.exp, str) and N._simple(c.base):
                return N.Pow(N.Delim(c.base, d.left, d.right), c.exp)
            if isinstance(c, N.Pow) and not isinstance(c.exp, str) and N._simple(c.base):
                return N.Pow(N.Delim(c.base, d.left, d.right), c.exp)
            if isinstance(c, N.Apply) and len(c.args) == 1 and isinstance(c.args[0], N.Pow) and N._simple(c.args[0].base):
                inner = N.Apply(c.fn, [c.args[0].base], c.style)
                return N.Pow(N.Delim(inner, d.left, d.right), c.args[0].exp)
        return d

    # ------------------------------------------------------------------ constructs
    def parse_pre(self, ctx: Ctx) -> N.Node | None:
        save = self.i
        tok = self.take()
        v = tok.val
        if isinstance(v, tuple) and v[0] != "matrix":
            handler = getattr(self, "pre_" + v[0], None)
            node = handler(ctx, tok) if handler is not None else None
            if node is None:
                self.i = save
            return node
        if isinstance(v, tuple):  # ("matrix", n)
            m = self.parse_matrix_body(ctx, size=v[1])
            if m is None:
                self.i = save
            return m
        handler = getattr(self, "pre_" + v, None)
        if handler is None:
            self.i = save
            return None
        node = handler(ctx, tok)
        if node is None:
            self.i = save
        return node

    def pre_sqrt(self, ctx, tok):
        bounded = self.ahead({"END"}, {"REL", "LOGIC", "COMMA", "THEN"}) or self.at("PRE", "quantity") or self.at("LP")
        if ctx.in_quantity:
            body = self.restricted_body(ctx, ("OVER", "ALLOVER"))
        else:
            body = self.restricted_body(ctx, ("ALLOVER",))
        if body is not None and not bounded and isinstance(body, (N.Sum, N.Prod, N.Frac, N.Juxt)):
            self.guess("where the square root ends")
        return N.Sqrt(body) if body is not None else None

    def pre_nroot(self, ctx, tok):
        body = self.restricted_body(ctx, ("OVER", "ALLOVER") if ctx.in_quantity else ("ALLOVER",))
        if isinstance(body, (N.Sum, N.Prod, N.Frac, N.Juxt)) and not self.at("END"):
            self.guess("where the root ends")
        return N.Sqrt(body, tok.val[1]) if body is not None else None

    def pre_cbrt(self, ctx, tok):
        body = self.restricted_body(ctx, ("ALLOVER",))
        return N.Sqrt(body, "3") if body is not None else None

    def mag_body(self, ctx: Ctx, extra: tuple = ()) -> N.Node | None:
        """|..| and ||..||: the bars close at the relation ("the absolute value of S sub N minus the
        integral of f is at most ..."), unless the first atom carries a power (|h|^{n+1})."""
        save = self.i
        body = self.restricted_body(ctx, extra)
        if body is None:
            return None
        lifted = self.lift_power(N.Delim(body, "|", "|"))
        if not isinstance(lifted, N.Delim):
            return body
        if self.at("BIN") and self.peek().val in ("+", "-") and not self.stopped(ctx) and self.starts_factor(ctx, 1):
            nxt = self.peek(1)
            if nxt.kind == "SYM" and nxt.val == "C" and self.peek(2) is None:
                return body  # "+ C" closing an antiderivative
            if (nxt.kind == "PRE" and nxt.val in ("abs", "norm")) or (nxt.kind == "FN" and nxt.val[1] in ("card", "mag")):
                return body  # "|x| + |y|": the next bars start a new term
            end = self.i
            self.i = save
            self.skip_fill()
            whole = self.parse_add(ctx.stop(*extra, restricted=False))
            if whole is not None and self.i > end:
                return whole
            self.i = end
        return body

    def pre_abs(self, ctx, tok):
        body = self.mag_body(ctx.stop(in_quantity=False), ("ALLOVER",))
        if body is None:
            return None
        return self.lift_power(N.Delim(body, "|", "|"))

    def pre_norm(self, ctx, tok):
        body = self.mag_body(ctx, ("ALLOVER",))
        if body is None:
            return None
        return self.lift_power(N.Delim(body, r"\|", r"\|"))

    def pre_normprime(self, ctx, tok):
        body = self.restricted_body(ctx)
        return N.Prime(N.Delim(body, r"\|", r"\|"), "'") if body is not None else None

    def guess(self, why: str) -> None:
        """The words allow more than one reading and the grammar picked one: lowers the confidence and
        says which choice was made."""
        self.guesses += 1
        note = "guessed " + why
        if note not in self.notes:
            self.notes.append(note)

    def eat_word(self) -> Tok:
        """Take a word the grammar understood ('twice', 'running', 'from above'): never reported unparsed."""
        t = self.take()
        self.named.add(t.text)
        return t

    def _order_words(self) -> int | None:
        """'twice', 'three times' after a derivative."""
        if self.at("WORD") and self.peek().text in ("twice", "two times"):
            self.eat_word()
            return 2
        if self.at("WORD") and self.peek().text in ("thrice", "three times"):
            self.eat_word()
            return 3
        if self.at("NUM") and self.peek().val in ("2", "3", "4") and self.at("WORD", None, 1) and \
                self.peek(1).text == "times":
            n = int(self.take().val)
            self.eat_word()
            return n
        return None

    def _wrt_var(self, ctx: Ctx) -> N.Node | None:
        self.take()  # with respect to
        self.skip_fill()
        if self.at("WORD") and self.peek().text == "time":
            self.eat_word()
            if not self.at("SYM"):
                return N.Sym("t")  # "with respect to time"
        return self.parse_factor(ctx.stop("AND", "ATCONST", "AT"))

    def _finish_deriv(self, frac: str, ctx: Ctx) -> N.Node:
        """'... evaluated at r equals one' -> |_{r=1}; 'at constant t' / 'holding t constant' -> (...)_t."""
        if self.at("AT") and self.at("SYM", None, 1) and self.at("REL", "=", 2):
            save = self.i
            self.take()
            v = self.take()
            self.take()
            val = self.parse_add(ctx.stop(restricted=True))
            if val is not None:
                return N.Raw(r"\left." + frac + r"\right\rvert_{" + v.val + "=" + val.tex() + "}", delimited=True)
            self.i = save
        if self.at("ATCONST"):
            save = self.i
            self.take()
            c = self.parse_factor(ctx)
            if c is not None:
                # holding another variable constant makes it a partial derivative
                frac = frac.replace(r"\frac{d^{", r"\frac{\partial^{").replace(r"\frac{d", r"\frac{\partial ") \
                    .replace("}{d", r"}{\partial ")
                return N.Raw(r"\left(" + frac + r"\right)_{" + c.tex() + "}", delimited=True)
            self.i = save
        return N.Raw(frac, delimited=True)

    def pre_deriv(self, ctx, tok, order: int = 1):
        body = self.restricted_body(ctx.stop("AT", "WRT"))
        if body is None:
            return None
        order = self._order_words() or order
        if self.at("WRT"):
            var = self._wrt_var(ctx)
            if var is None:
                return None
            order = self._order_words() or order
            p = "" if order == 1 else "^{" + str(order) + "}"
            frac = r"\frac{d" + p + _sp(body.tex()) + "}{d" + _sp(var.tex()) + p + "}"
            return self._finish_deriv(frac, ctx)
        if order > 1:
            return N.Prime(body if isinstance(body, N.Sym) else N.Group(body), "'" * order if order < 4 else "(" + str(order) + ")")
        if isinstance(body, N.Sym):
            return N.Prime(body, "'")
        return N.Prime(N.Group(body), "'")

    def pre_deriv2(self, ctx, tok):
        return self.pre_deriv(ctx, tok, order=2)

    def pre_deriv3(self, ctx, tok):
        return self.pre_deriv(ctx, tok, order=3)

    def pre_deriv4(self, ctx, tok):
        return self.pre_deriv(ctx, tok, order=4)

    def pre_pderiv3(self, ctx, tok):
        return self.pre_pderiv(ctx, tok, order=3)

    def pre_pderiv4(self, ctx, tok):
        return self.pre_pderiv(ctx, tok, order=4)

    def pre_pddx(self, ctx, tok):
        """'partial with respect to s of u cubed' -> d/ds u^3 (partial)"""
        var = self.parse_factor(ctx.stop("OF"))
        if var is None:
            return None
        frac = N.Raw(r"\frac{\partial}{\partial " + var.tex() + "}", delimited=True)
        if self.at("OF"):
            self.take()
            body = self.restricted_body(ctx)
            if body is not None:
                return N.Prod([frac, body])
        return frac

    def pre_dt_of(self, ctx, tok):
        body = self.restricted_body(ctx)
        if body is None:
            return None
        if isinstance(body, (N.Sym, N.Accent, N.Sub)):
            return N.Raw(r"\frac{d" + _sp(body.tex()) + "}{dt}", delimited=True)  # "the time derivative of vector r"
        return N.Prod([N.Raw(r"\frac{d}{dt}", delimited=True), body])

    def pre_pderiv(self, ctx, tok, order: int = 1):
        body = self.restricted_body(ctx.stop("AT", "WRT", "OVER"))
        if body is not None and self.at("BIN", "over") and self.at("PRE", "partial", 1):
            # "second partial derivative of f over partial x sub i partial x sub j"
            self.take()
            den = self.parse_den(ctx, diff=True)
            if den is None:
                return None
            num = r"\partial^{2}" if order == 2 else r"\partial "
            return N.Frac(N.Raw(N.join_tex(num.rstrip(), _sp(body.tex()))), den)
        if body is None:
            return None
        order = self._order_words() or order
        if not self.at("WRT"):
            return None
        v1 = self._wrt_var(ctx)
        if v1 is None:
            return None
        order = self._order_words() or order
        if order > 2:
            p = "^{" + str(order) + "}"
            return self._finish_deriv(r"\frac{\partial" + p + _sp(body.tex()) + r"}{\partial " + v1.tex() + p + "}", ctx)
        b = _sp(body.tex())
        if order == 2 and self.at("AND"):
            self.take()
            v2 = self.parse_factor(ctx)
            if v2 is None:
                return None
            frac = r"\frac{\partial^{2}" + b + r"}{\partial " + v1.tex() + r"\partial " + v2.tex() + "}"
        elif order == 2:
            frac = r"\frac{\partial^{2}" + b + r"}{\partial " + v1.tex() + "^{2}}"
        else:
            frac = r"\frac{\partial " + body.tex() + r"}{\partial " + v1.tex() + "}"
        return self._finish_deriv(frac, ctx)

    def pre_pderiv2(self, ctx, tok):
        return self.pre_pderiv(ctx, tok, order=2)

    def pre_partial(self, ctx, tok, power: str | None = None):
        sub = None
        if self.at("SUB"):
            self.take()
            sub = self.parse_sub_content(ctx, single=True)  # "partial sub i partial sub j f"
            return Partial(None, power, sub)
        if self.at("BIN", "over") or self.at("WRT"):
            return Partial(None, power, None)
        arg = self.parse_factor(ctx.stop("OVER"))
        if arg is None:
            return Partial(None, power, None)
        return Partial(arg, power, None)

    def pre_partial2(self, ctx, tok):
        return self.pre_partial(ctx, tok, power="2")

    def pre_ddx(self, ctx, tok):
        var = self.parse_factor(ctx.stop("OF"))
        if var is None:
            return None
        frac = N.Raw(r"\frac{d}{d" + _sp(var.tex()) + "}", delimited=True)
        if self.at("OF"):
            self.take()
            body = self.restricted_body(ctx)
            if body is not None:
                return N.Prod([frac, body])
        return frac

    def pre_d2dx(self, ctx, tok):
        var = self.parse_factor(ctx.stop("OF"))
        if var is None:
            return None
        frac = N.Raw(r"\frac{d^{2}}{d" + _sp(var.tex()) + "^{2}}", delimited=True)
        if self.at("OF"):
            self.take()
            body = self.restricted_body(ctx)
            if body is not None:
                return N.Prod([frac, body])
        return frac

    def pre_setof(self, ctx, tok):
        sctx = Ctx(stops=ctx.stops | frozenset({"SUCHTHAT"}), setctx=True)
        elem = self.parse_rel(sctx.stop("COMMA"))
        if elem is None:
            return None
        if self.at("SUCHTHAT"):
            self.take()
            self.skip_fill()
            cond = self.parse_or(Ctx(stops=ctx.stops, setcond=True, setctx=True))
            if cond is None:
                return None
            # "x belongs to A and x belongs to B" inside the set
            items = [cond]
            while self.at("AND") and not self.stopped(ctx):
                s2 = self.i
                self.take()
                nxt = self.parse_or(Ctx(stops=ctx.stops, setcond=True, setctx=True))
                if nxt is None:
                    self.i = s2
                    break
                items.append(nxt)
            if len(items) > 1:
                cond = N.Logic("and", items)
            return N.SetBuilder(elem, cond)
        return N.Tuple([elem], r"\{")

    def pre_complement_of(self, ctx, tok):
        body = self.restricted_body(ctx)
        return N.Pow(_paren_if(body), "c") if body is not None else None

    def pre_transpose_of(self, ctx, tok):
        body = self.restricted_body(ctx)
        return N.Pow(_paren_if(body), "T") if body is not None else None

    def pre_inverse_of(self, ctx, tok):
        body = self.restricted_body(ctx)
        return N.Pow(_paren_if(body), "-1") if body is not None else None

    def pre_square_of(self, ctx, tok):
        body = self._of_body(ctx)
        if body is None:
            return None
        node = N.Pow(body, "2")
        node.prefix = True  # "the square of beta": the power belongs to beta, never to an enclosing quantity
        return node

    def pre_powerset(self, ctx, tok):
        body = self.parse_factor(ctx)
        return N.Apply(r"\mathcal{P}", [body], "paren") if body is not None else None

    def pre_boundary(self, ctx, tok):
        body = self.parse_factor(ctx.stop("OF"))
        return Partial(body, None, None) if body is not None else None

    def pre_inner(self, ctx, tok):
        a = self.parse_add(ctx.stop("WITH", "AND", "COMMA", restricted=True))
        if a is None or not (self.at("WITH") or self.at("AND") or self.at("COMMA")):
            return None
        self.take()
        b = self.parse_add(ctx.stop("COMMA", restricted=True))
        if b is None:
            return None
        return N.Tuple([a, b], r"\langle")

    def pre_singleton(self, ctx, tok):
        body = self.parse_factor(ctx)
        return N.Tuple([body], r"\{") if body is not None else None

    def _two_ends(self, ctx):
        if self.at("FROM"):
            self.take()
        a = self.parse_binder_value(ctx.stop("TO", "AND", "COMMA"))
        if a is None:
            return None, None
        if self.at("TO") or self.at("AND") or self.at("COMMA"):
            self.take()
        b = self.parse_binder_value(ctx)
        return a, b

    def pre_interval(self, ctx, tok):
        a, b = self._two_ends(ctx)
        if a is None or b is None:
            return None
        return N.Raw("[" + a.tex() + "," + b.tex() + "]", delimited=True, atom=True)

    def pre_ointerval(self, ctx, tok):
        a, b = self._two_ends(ctx)
        if a is None or b is None:
            return None
        return N.Raw("(" + a.tex() + "," + b.tex() + ")", delimited=True, atom=True)

    def pre_hointerval(self, ctx, tok):
        a, b = self._two_ends(ctx)
        if a is None or b is None:
            return None
        return N.Raw("[" + a.tex() + "," + b.tex() + ")", delimited=True, atom=True)

    def pre_matrix(self, ctx, tok):
        if self.at("REL", r"\in") and self.at("SYM", None, 1) and self.at("OF", None, 2):
            # "matrix in F of f of e sub one" -> Mat_F(f(e_1))
            self.take()
            b = self.take().val
            self.take()
            arg = self.parse_arg_item(ctx.stop("COMMA", "THROUGH", "AND", restricted=True, setctx=False))
            if arg is not None:
                return N.Apply(r"\operatorname{Mat}_{\mathcal{" + b.upper() + "}}", [arg], "paren")
            return None
        return self.parse_matrix_body(ctx)

    def basis_ref(self) -> str | None:
        """'basis E', 'the new basis E prime', 'the old basis E' -> mathcal E' (None = not here)."""
        save = self.i
        while self.at("FILL") or (self.at("SYM") and self.peek().text in ("new", "old")) or \
                (self.at("WORD") and self.peek().text in ("new", "old", "canonical")):
            self.take()
        if self.at("WORD", "basis") and self.at("SYM", None, 1) and len(self.peek(1).val) == 1:
            self.take()
            out = r"\mathcal{" + self.take().val.upper() + "}"
            if self.at("POST") and self.peek().val[0] == "prime":
                out += self.take().val[1]
            return out
        self.i = save
        return None

    def mat_basis(self, ctx: Ctx) -> N.Node | None:
        """'matrix of x in basis E' -> Mat_E(x); 'matrix of f from basis E to basis F' -> Mat_{F,E}(f);
        'matrix of the new basis E prime in the old basis E' -> Mat_E(E')."""
        save = self.i
        b = self.basis_ref()
        if b is not None:
            arg = N.Raw(b, atom=True)
        else:
            args = self.parse_args(ctx.stop("OVER", "FROM"))
            if len(args) != 1:
                self.i = save
                return None
            arg = args[0]
        sub = None
        if self.at("REL", r"\in"):
            s2 = self.i
            self.take()
            sub = self.basis_ref()
            if sub is None:
                self.i = s2
        elif self.at("FROM"):
            s2 = self.i
            self.take()
            src = self.basis_ref()
            if src is not None and self.at("TO"):
                self.take()
                dst = self.basis_ref()
                if dst is not None:
                    sub = dst + "," + src
            if sub is None:
                self.i = s2
        if sub is None:
            self.i = save
            return None
        return N.Apply(r"\operatorname{Mat}_{" + sub + "}", [arg], "paren")

    def pre_det_rows(self, ctx, tok):
        return self.parse_matrix_body(ctx, env="vmatrix")

    def pre_det(self, ctx, tok):
        if self.at("OF"):
            # "the determinant of A", "determinant of lambda I minus A", "the determinant of the matrix ..."
            self.take()
            self.skip_fill()
            if self.at("PRE") and (self.peek().val == "matrix" or isinstance(self.peek().val, tuple)):
                m = self.parse_pre(ctx)
                if m is not None:
                    return N.Raw(r"\det" + m.tex(), delimited=True)
                return None
            a = self.parse_add(ctx.stop("COMMA", "THROUGH", "AND", restricted=True, setctx=False))
            if a is None:
                return None
            node = N.Apply(r"\det", [a], "alg")
            node.said_of = True  # "the determinant of Z" -> \det(Z)
            return node
        return self.parse_matrix_body(ctx, env="vmatrix")

    def _signed_entry(self, ectx: Ctx) -> N.Node | None:
        sign = ""
        save = self.i
        if self.at("BIN") and self.peek().val in ("-", "+"):
            sign = self.take().val
        if not self.starts_factor(ectx):
            self.i = save
            return None
        f = self.parse_factor(ectx)
        if f is None:
            self.i = save
            return None
        return N.Neg(f, sign) if sign else f

    def rows_matrix(self, ctx: Ctx, env: str) -> N.Node | None:
        """'first row a b second row c d', 'row one is 0 comma 1 row two is 1 comma 0',
        'rows a comma 0 and 0 comma b'."""
        ectx = ctx.stop("COMMA", "AND", "REL", "LOGIC", "END", restricted=True)
        save = self.i
        rows: list[list] = []
        if self.at("ROWS"):
            self.take()
            row: list = []
            while True:
                e = self._signed_entry(ectx)
                if e is None:
                    break
                row.append(e)
                if self.at("COMMA"):
                    self.take()
                    continue
                if self.at("AND"):
                    self.take()
                    rows.append(row)
                    row = []
                    continue
                if self.starts_factor(ectx) or self.at("BIN"):
                    continue
                break
            if row:
                rows.append(row)
        else:
            while self.at("ROW"):
                self.take()
                row = []
                while True:
                    e = self._signed_entry(ectx)
                    if e is None:
                        break
                    row.append(e)
                    if self.at("COMMA") and not self.at("ROW", None, 1):
                        self.take()
                if not row:
                    break
                rows.append(row)
                if (self.at("AND") or self.at("COMMA")) and self.at("FILL", None, 1) and self.at("ROW", None, 2):
                    self.take()
                    self.dropped.append(self.take().text)  # "and whose second row"
                elif (self.at("AND") or self.at("COMMA")) and self.at("ROW", None, 1):
                    self.take()
        if not rows or len({len(r) for r in rows}) != 1:
            self.i = save
            return None
        return N.Matrix(rows, env)

    def pre_colvec_e(self, ctx, tok):
        args = self.parse_args(ctx, and_sep=True)
        return N.Matrix([[a] for a in args], "pmatrix") if args else None

    def pre_rowvec_e(self, ctx, tok):
        args = self.parse_args(ctx, and_sep=True)
        return N.Matrix([args], "pmatrix") if args else None

    def pre_setlist(self, ctx, tok):
        args = self.parse_args(ctx, and_sep=True)
        return N.Tuple(args, r"\{") if args else None

    def pre_diagmat(self, ctx, tok):
        args = self.parse_args(ctx, and_sep=True)
        # "with diagonal entries 1 and 2 and both off diagonal entries zero"
        while self.at("AND") and self.at("WORD", None, 1) and self.peek(1).text in ("both", "all", "off"):
            self.take()
            while self.at("WORD") or self.at("FILL"):
                self.eat_word()
            self._signed_entry(ctx.stop("AND", restricted=True))
        if not args:
            return None
        zero = N.Sym("0", num=True)
        return N.Matrix([[a if c == r else zero for c in range(len(args))] for r, a in enumerate(args)], "pmatrix")

    def pre_zeromat(self, ctx, tok):
        size = tok.val[1] if isinstance(tok.val, tuple) else 2
        zero = N.Sym("0", num=True)
        return N.Matrix([[zero] * size for _ in range(size)], "pmatrix")

    def parse_matrix_body(self, ctx: Ctx, size: int | None = None, env: str = "pmatrix") -> N.Node | None:
        while self.at("WITH") or (self.at("WORD") and self.peek().text in ("with", "entries")) or                 (self.at("FILL") and self.at("ROW", None, 1)):
            if self.at("FILL"):
                self.dropped.append(self.take().text)
            else:
                self.eat_word()
        if self.at("ROW") or self.at("ROWS"):
            m = self.rows_matrix(ctx, env)
            if m is not None:
                return m
        ectx = ctx.stop("COMMA", "AND", "REL", "LOGIC", "END", restricted=True)
        groups: list[list] = []
        has_sep = False
        while True:
            entries: list = []
            while self.starts_factor(ectx) or (self.at("BIN") and self.peek().val in ("-", "+") and self.starts_factor(ectx, 1)):
                sign = ""
                if self.at("BIN"):
                    sign = self.take().val
                f = self.parse_factor(ectx)
                if f is None:
                    break
                entries.append(N.Neg(f, sign) if sign else f)
            # an entry spoken as an expression: "lambda minus a"
            if len(entries) >= 2 and has_sep is False and self.at("COMMA"):
                pass
            if not entries:
                break
            groups.append(entries)
            if self.at("COMMA") or (self.at("AND") and self.peek(1) is not None and self.peek(1).kind != "IS"):
                save = self.i
                self.take()
                if not (self.starts_factor(ectx) or self.at("BIN")):
                    self.i = save
                    break
                has_sep = True
                continue
            if self.at("END"):
                self.take()
            break
        if not groups:
            return None
        # each comma group is either a row (several entries) or one entry ("lambda minus a")
        if has_sep:
            if all(len(g) == 1 for g in groups) or self._entry_groups(groups):
                flat = [self._group_entry(g) for g in groups]
                rows = self._square(flat)
            else:
                rows = groups
        else:
            rows = self._square(groups[0], size)
        if rows is None:
            return None
        return N.Matrix(rows, env)

    def _entry_groups(self, groups: list) -> bool:
        """'lambda minus a, minus b, ...': groups whose second entry is negative are expressions."""
        n = len(groups)
        if int(round(n ** 0.5)) ** 2 != n or n < 4:
            return False
        return any(len(g) == 2 and isinstance(g[1], N.Neg) for g in groups) or \
            any(isinstance(x, N.Apply) for g in groups for x in g)

    def _group_entry(self, g: list) -> N.Node:
        if len(g) == 1:
            return g[0]
        terms = [("", g[0])]
        for x in g[1:]:
            if isinstance(x, N.Neg):
                terms.append((x.sign, x.child))
            else:
                terms.append(("", x))
        if all(op in ("+", "-") for op, _ in terms[1:]):
            return N.Sum(terms)
        return N.Prod(g)

    def _square(self, entries: list, size: int | None = None) -> list | None:
        n = len(entries)
        if size:
            if n != size * size:
                return [entries] if n else None
            return [entries[r * size:(r + 1) * size] for r in range(size)]
        r = int(round(n ** 0.5))
        if r * r == n and r > 1:
            return [entries[k * r:(k + 1) * r] for k in range(r)]
        return [entries]

    def pre_matrix_cols(self, ctx, tok):
        args = self.parse_args(ctx)
        if not args:
            return None
        parts = [r"\cdots" if (isinstance(a, N.Sym) and a.t == r"\ldots") else a.tex() for a in args]
        return N.Raw("[" + r"\;".join(parts) + "]", delimited=True)

    def pre_matrix_entry(self, ctx, tok):
        # "the matrix with entry i j <expr>"
        for _ in range(2):
            if self.at("SYM"):
                self.take()
        body = self.parse_add(ctx)
        if body is None:
            return None
        return N.Raw(r"\left[" + body.tex() + r"\right]", delimited=True)

    def pre_colvec(self, ctx, tok):
        args = self.parse_args(ctx)
        if not args:
            return None
        return N.Pow(N.Tuple(args), "T")

    def pre_family(self, ctx, tok):
        body = self.parse_factor(ctx)
        return N.Tuple([body]) if body is not None else None

    def pre_pair(self, ctx, tok):
        a = self.parse_factor(ctx.stop("COMMA"))
        if a is None or not (self.at("COMMA") or self.at("AND")):
            return None
        self.take()
        b = self.parse_factor(ctx)
        return N.Tuple([a, b]) if b is not None else None

    def pre_indicator(self, ctx, tok):
        if self.at("OF"):
            self.take()
        a = self.parse_factor(ctx.stop("AT"))
        if a is None:
            return None
        sub = a.tex()
        if self.starts_factor(ctx.stop("AT")):
            b = self.parse_factor(ctx.stop("AT"))
            sub = "[" + a.tex() + "," + b.tex() + "]"
        node: N.Node = N.Raw(r"\mathbf{1}_{" + sub + "}", atom=True)
        if self.at("AT"):
            self.take()
            x = self.parse_factor(ctx)
            if x is not None:
                node = N.Raw(node.tex() + "(" + x.tex() + ")")
        return node

    def pre_indicator_that(self, ctx, tok):
        cond = self.parse_rel(ctx.stop(restricted=True))
        if cond is None:
            return None
        return N.Raw(r"\mathbf{1}_{" + cond.tex() + "}", atom=True)

    def pre_normal(self, ctx, tok):
        a = self.parse_factor(ctx)
        b = self.parse_factor(ctx) if a is not None else None
        if a is None or b is None:
            return None
        return N.Raw(r"\mathcal{N}(" + a.tex() + "," + b.tex() + ")", atom=True)

    def pre_quantity(self, ctx, tok):
        if self.ahead({"END"}, {"REL", "LOGIC", "COMMA"}) or \
                (self.ahead({"END"}, {"COMMA"}) and self.ahead({"LOGIC"}, {"END", "COMMA"})):
            # "the quantity two times m end quantity": the closing words bound it, whatever the context was
            inner = Ctx(stops=frozenset({"END"}), auto=ctx.auto, in_integral=ctx.in_integral)
            if self.ahead({"AND", "OR", "LOGIC"}, {"END"}):
                # "P implies the quantity Q and R end quantity": a statement inside the brackets
                save = self.i
                body = self.parse_iff(inner)
                if body is None or not self.at("END"):
                    self.i = save
                    body = self.parse_add(inner)
            else:
                body = self.parse_add(inner)
            if body is None:
                return None
            if self.at("END"):
                self.take()
            return N.Group(body, "(", "quantity")
        if self.ahead({"COMMA"}, {"END", "REL", "LOGIC"}):
            # "the quantity x two minus x one, squared", "one over the quantity n minus one, times ...": the pause
            # closes the quantity
            save = self.i
            body = self.parse_add(Ctx(stops=frozenset(ctx.stops) | frozenset({"COMMA", "OVER", "ALLOVER"}),
                                      in_quantity=True, in_integral=ctx.in_integral, auto=ctx.auto))
            if body is not None and self.at("COMMA"):
                g = N.Group(body, "(", "quantity")
                nxt = self.peek(1)
                if nxt is not None and nxt.kind == "POST" and nxt.val[0] == "pow":
                    self.take()
                    return self.postfix(g, ctx)
                return g
            self.i = save
        clause = frozenset(ctx.stops) - {"TIMES", "ADD", "CIRC"}  # a quantity runs past factors to the clause end
        body = self.parse_add(Ctx(stops=clause | frozenset({"OVER", "ALLOVER"}), in_quantity=True,
                                  in_integral=ctx.in_integral, auto=ctx.auto))
        if body is None:
            return None
        # "the quantity a plus b squared" -> (a+b)^2
        if isinstance(body, N.Sum):
            op, last = body.terms[-1]
            others_powered = any(isinstance(t, N.Pow) for _, t in body.terms[:-1])
            if isinstance(last, N.Pow) and isinstance(last.exp, str) and last.exp in ("2", "3") and \
                    not getattr(last, "prefix", False) and not others_powered:
                # "the quantity a plus b squared" -> (a+b)^2; "the quantity a cubed minus b squared" keeps b^2
                self.guess("that the power after 'the quantity ...' applies to the whole quantity")
                terms = body.terms[:-1] + [(op, last.base)]
                return N.Pow(N.Group(N.Sum(terms), "(", "quantity"), last.exp)
        return N.Group(body, "(", "quantity")

    def pre_fracnd(self, ctx, tok):
        """'the fraction with numerator p plus one and denominator q minus one'"""
        num = self.parse_add(ctx.stop("DENOM", "AND", restricted=False))
        if num is None or not self.at("DENOM"):
            return None
        self.take()
        self.skip_fill()
        den = self.parse_add(ctx.stop(restricted=False))
        if den is None:
            return None
        return N.Frac(num, den)

    def _of_body(self, ctx: Ctx) -> N.Node | None:
        """The operand after 'the reciprocal of', 'the negative of', 'the cube of': a quantity, a
        construct ('the square of w') or one factor with its powers."""
        self.skip_fill()
        if self.at("BIN") and self.peek().val in ("-", "+"):
            save = self.i
            sign = self.take().val
            body = self._of_body(ctx)
            if body is None:
                self.i = save
                return None
            return N.Neg(body, sign)  # "the square of negative w" = (-w)^2
        if self.at("PRE") or self.at("LP") or self.at("FN"):
            return self.parse_factor(ctx)
        return self.parse_times(ctx.stop("ADD", restricted=True))

    def pre_reciprocal(self, ctx, tok):
        body = self._of_body(ctx)
        return N.Frac(N.Sym("1", num=True), body) if body is not None else None

    def pre_negative_of(self, ctx, tok):
        body = self._of_body(ctx)
        return N.Neg(body, "-") if body is not None else None

    def pre_cube_of(self, ctx, tok):
        body = self._of_body(ctx)
        if body is None:
            return None
        node = N.Pow(body, "3")
        node.prefix = True
        return node

    def pre_abs2(self, ctx, tok):
        body = self._of_body(ctx)
        return N.Pow(N.Delim(body, "|", "|"), "2") if body is not None else None

    def _two_operands(self, ctx: Ctx, seps: tuple) -> tuple:
        save = self.i
        a = self.parse_add(ctx.stop("AND", "TO", "TOTHE", "WITH", "COMMA", restricted=False))
        if a is None:
            self.i = save
            return None, None
        if self.at("TOTHE") and "TO" in seps and self.peek().text == "to the":
            pass  # "the ratio of A to the quantity B"
        elif not (any(self.at(k) for k in seps) or (self.at("BIN", "over") and "BY" in seps)):
            self.i = save
            return None, None
        self.take()
        self.skip_fill()
        b = self.parse_add(ctx.stop("AND", restricted=False))
        if b is None:
            self.i = save
            return None, None
        return a, b

    def pre_ratio(self, ctx, tok):
        a, b = self._two_operands(ctx, ("TO", "AND", "BY"))
        return N.Frac(a, b) if a is not None else None

    def _operand_tex(self, n: N.Node) -> str:
        return ("(" + n.tex() + ")") if isinstance(n, N.Sum) or getattr(n, "binprod", False) else n.tex()

    def pre_dotprod(self, ctx, tok):
        a, b = self._two_operands(ctx, ("AND", "WITH", "COMMA"))
        if a is None:
            return None
        r = N.Raw(N.join_tex(self._operand_tex(a), r"\cdot " + self._operand_tex(b)))
        r.binprod = True
        return r

    def pre_crossprod(self, ctx, tok):
        a, b = self._two_operands(ctx, ("AND", "WITH", "COMMA"))
        if a is None:
            return None
        r = N.Raw(N.join_tex(self._operand_tex(a), r"\times " + self._operand_tex(b)))
        r.binprod = True
        return r

    def pre_derivn(self, ctx, tok):
        return self.pre_deriv(ctx, tok, order=tok.val[1])

    def pre_diffbetween(self, ctx, tok):
        a, b = self._two_operands(ctx, ("AND", "COMMA"))
        return N.Sum([("", a), ("-", b)]) if a is not None else None

    def pre_vecsum(self, ctx, tok):
        a, b = self._two_operands(ctx, ("AND", "WITH", "COMMA"))
        return N.Sum([("", a), ("+", b)]) if a is not None else None

    def pre_v_multiply(self, ctx, tok):
        a = self.parse_factor(ctx.stop("OVER", "TIMES"))
        if a is None or not (self.at("BIN", "over") or self.at("BIN", "times")):
            return None
        self.take()
        b = self.parse_factor(ctx)
        return N.Prod([a, b]) if b is not None else None

    def pre_v_divide(self, ctx, tok):
        a = self.parse_add(ctx.stop("OVER", restricted=True))
        if a is None or not self.at("BIN", "over"):
            return None
        self.take()
        b = self.parse_times(ctx.stop("ADD", restricted=True))
        return N.Frac(a, b) if b is not None else None

    def pre_v_subtract(self, ctx, tok):
        a = self.parse_times(ctx.stop("FROM", restricted=True))
        if a is None or not self.at("FROM"):
            return None
        self.take()
        b = self.parse_times(ctx.stop(restricted=True))
        return N.Sum([("", b), ("-", a)]) if b is not None else None

    def pre_v_add(self, ctx, tok):
        a = self.parse_times(ctx.stop("TO", restricted=True))
        if a is None or not self.at("TO"):
            return None
        self.take()
        b = self.parse_times(ctx.stop(restricted=True))
        return N.Sum([("", a), ("+", b)]) if b is not None else None

    def pre_fraction(self, ctx, tok):
        num = self.parse_add(ctx.stop("OVER", restricted=False))
        if num is None or not self.at("BIN", "over"):
            return None
        self.take()
        den = self.parse_add(ctx.stop("TIMES", restricted=True))
        if den is None:
            return None
        if self.at("END"):
            self.take()
        return N.Frac(num, den)

    def _op_arg(self, ctx):
        if self.at("OF"):
            self.take()
        self.skip_fill()
        return self.parse_factor(ctx)

    def pre_grad(self, ctx, tok):
        a = self._op_arg(ctx)
        return Op(r"\nabla", a) if a is not None else None

    def pre_div(self, ctx, tok):
        a = self._op_arg(ctx)
        return Op(r"\nabla\cdot", a) if a is not None else None

    def pre_curl(self, ctx, tok):
        a = self._op_arg(ctx)
        return Op(r"\nabla\times", a) if a is not None else None

    def pre_laplacian(self, ctx, tok):
        a = self._op_arg(ctx)
        return Op(r"\nabla^{2}", a) if a is not None else None

    def pre_ket(self, ctx, tok):
        body = self.parse_factor(ctx.stop("COMMA"))
        if body is None:
            return None
        # "ket n plus one" -> |n+1>
        if self.at("BIN") and self.peek().val in ("+", "-") and self.at("NUM", None, 1):
            op = self.take().val
            body = N.Sum([("", body), (op, N.Sym(self.take().val, num=True))])
        return N.Ket(body)

    def pre_bra(self, ctx, tok):
        body = self.parse_factor(ctx)
        return N.Bra(body) if body is not None else None

    def pre_braket_of(self, ctx, tok):
        a = self.parse_factor(ctx.stop("AND", "COMMA"))
        if a is None or not (self.at("AND") or self.at("COMMA")):
            return None
        self.take()
        b = self.parse_factor(ctx)
        return N.BraKet(a, None, b) if b is not None else None

    def _two_args(self, ctx):
        if self.at("OF"):
            self.take()
        actx = ctx.stop("AND", "COMMA", restricted=True)
        a = self.parse_factor(actx)
        if a is None:
            return None, None
        if self.at("AND") or self.at("COMMA"):
            self.take()
        b = self.parse_factor(actx)
        return a, b

    def pre_commutator(self, ctx, tok):
        a, b = self._two_args(ctx)
        if a is None or b is None:
            return None
        return N.Tuple([a, b], "[")

    def pre_anticommutator(self, ctx, tok):
        a, b = self._two_args(ctx)
        if a is None or b is None:
            return None
        return N.Tuple([a, b], r"\{")

    def pre_expval(self, ctx, tok):
        body = self.parse_factor(ctx)
        return N.Tuple([body], r"\langle") if body is not None else None

    def pre_vec(self, ctx, tok):
        body = self.parse_primary(ctx)
        return N.Accent(body, r"\vec") if body is not None else None

    def pre_bold(self, ctx, tok):
        body = self.parse_primary(ctx)
        return N.Accent(body, r"\mathbf") if body is not None else None

    def pre_hat(self, ctx, tok):
        body = self.parse_primary(ctx)
        return N.Accent(body, r"\hat") if body is not None else None

    def pre_half(self, ctx, tok):
        return N.Frac(N.Sym("1", num=True), N.Sym("2", num=True))

    def pre_threehalves(self, ctx, tok):
        return N.Frac(N.Sym("3", num=True), N.Sym("2", num=True))

    def pre_third(self, ctx, tok):
        return N.Frac(N.Sym("1", num=True), N.Sym("3", num=True))

    def pre_quarter(self, ctx, tok):
        return N.Frac(N.Sym("1", num=True), N.Sym("4", num=True))

    def pre_id_on(self, ctx, tok):
        s = self.parse_factor(ctx)
        return N.Raw(r"\operatorname{Id}_{" + s.tex() + "}", atom=True) if s is not None else None

    def pre_gl_sub(self, ctx, tok):
        s = self.parse_sub_content(ctx)
        if s is None:
            return None
        return N.Raw(r"\operatorname{GL}_{" + (s if isinstance(s, str) else s.tex()) + "}", atom=True)

    def pre_mat(self, ctx, tok):
        a = self.parse_primary(ctx)
        b = self.parse_primary(ctx) if a is not None else None
        if a is None or b is None:
            return N.Raw(r"\operatorname{Mat}", atom=True) if a is None else None
        return N.Raw(r"\operatorname{Mat}_{" + a.tex() + "," + b.tex() + "}", atom=True)

    def pre_logbase(self, ctx, tok):
        b = self.parse_primary(ctx)
        if b is None:
            return None
        fn = r"\log_{" + b.tex() + "}"
        if self.at("OF"):
            self.take()
        actx = ctx.stop("COMMA", restricted=True)
        a = self.parse_add(actx.stop("OVER") if self._own_argument() else actx)
        if a is None:
            return None
        return N.Apply(fn, [a], "trig")

    # big operators -----------------------------------------------------
    def pre_sum(self, ctx, tok):
        return self.bigop(r"\sum", ctx)

    def pre_prod(self, ctx, tok):
        return self.bigop(r"\prod", ctx)

    def pre_swap(self, ctx, tok):
        """'swap row i and row j' -> R_i <-> R_j"""
        a = self.parse_factor(ctx.stop("AND"))
        if a is None or not self.at("AND"):
            return None
        self.take()
        b = self.parse_factor(ctx)
        if b is None:
            return None
        return N.Rel([a, r"\leftrightarrow", b])

    def pre_entry(self, ctx, tok):
        """'entry i j of A B' -> (AB)_{ij}"""
        parts = []
        while self.at("SYM") or self.at("NUM"):
            parts.append(self.take().val)
        idx = "".join(parts) if all(len(p) == 1 for p in parts) else " ".join(parts)
        if not parts or not self.at("OF"):
            return None
        self.take()
        self.skip_fill()
        m = self.implicit_rest(self.parse_factor(ctx) or N.Text(""), ctx.stop("REL")) if self.starts_factor(ctx) else None
        if m is None:
            return None
        return N.Sub(N.Group(m) if isinstance(m, N.Prod) else m, idx)

    def pre_bigcup(self, ctx, tok):
        return self.bigop(r"\bigcup", ctx)

    def pre_bigcap(self, ctx, tok):
        return self.bigop(r"\bigcap", ctx)

    def pre_bigoplus(self, ctx, tok):
        return self.bigop(r"\bigoplus", ctx)

    def pre_int(self, ctx, tok):
        return self.bigop(r"\int", ctx, integral=True)

    def pre_iint(self, ctx, tok):
        return self.bigop(r"\iint", ctx, integral=True)

    def pre_iiint(self, ctx, tok):
        return self.bigop(r"\iiint", ctx, integral=True)

    def pre_oint(self, ctx, tok):
        return self.bigop(r"\oint", ctx, integral=True)

    def pre_oiint(self, ctx, tok):
        return self.bigop(r"\oiint", ctx, integral=True)

    def bigop(self, op: str, ctx: Ctx, integral: bool = False) -> N.Node | None:
        lower = upper = None
        lctx = Ctx(stops=ctx.stops | frozenset({"TO", "OF", "THROUGH"}), setctx=True, auto=ctx.auto)
        if self.at("FROM"):
            save = self.i
            self.take()
            lower = self.parse_rel(lctx)
            if lower is not None and self.at("WORD") and self.peek().text in ("up", "down"):
                self.eat_word()
            if lower is not None and (self.at("TO") or self.at("THROUGH")):
                self.take()
                at_upper = self.i
                upper = self.parse_add(Ctx(stops=ctx.stops | frozenset({"OF"}), auto=ctx.auto))
                if upper is not None and not self.at("OF") and not self.of_ahead():
                    # "integrate from 0 to 1 t squared d t": no 'of', so the upper bound is one signed factor
                    # and the rest is the body (a guess about where the bound ends)
                    end_greedy = self.i
                    self.i = at_upper
                    one = self._signed_entry(Ctx(stops=ctx.stops | frozenset({"OF"}), auto=ctx.auto,
                                                 restricted=True, no_times=True))
                    if one is not None and self.starts_factor(ctx) and \
                            (self.eof() or self.i < end_greedy):
                        upper = one
                        self.guesses += 1
                    else:
                        self.i = end_greedy
            if lower is None or upper is None:
                self.i = save
                lower = upper = None
        elif self.at("BIN", "over"):
            save = self.i
            self.take()
            if self.at("WORD") and self.peek().text == "all" and self.at("SYM", None, 1):
                self.eat_word()  # "sum over all k"
            if self.of_ahead():
                lower = self.parse_rel(Ctx(stops=ctx.stops | frozenset({"OF"}), setctx=True, auto=ctx.auto,
                                           in_integral=integral))
            else:
                # "sum over i e to the minus beta E i": without "of" the domain is one factor
                lower = self.parse_factor(Ctx(stops=ctx.stops | frozenset({"OF"}), setctx=True, auto=ctx.auto))
            if lower is None:
                self.i = save
        had_bounds_word = lower is not None
        if lower is None and self.at("LOWERLIM"):
            # "integral with lower limit minus pi and upper limit pi of"
            save = self.i
            self.take()
            lo = self.parse_add(Ctx(stops=ctx.stops | frozenset({"UPPERLIM", "AND"}), auto=ctx.auto, restricted=True))
            if self.at("AND"):
                self.take()
            if lo is not None and self.at("UPPERLIM"):
                self.take()
                hi = self.parse_add(Ctx(stops=ctx.stops | frozenset({"OF"}), auto=ctx.auto, restricted=True))
                if hi is not None:
                    lower, upper = lo, hi
            if lower is None:
                self.i = save
        if lower is not None and upper is None and self.at("FROM"):
            # "sum over all k from zero to p", "product over j from one up to four"
            lo, hi = self.trailing_bounds(ctx)
            if lo is not None:
                lower, upper = N.Rel([lower, "=", lo]), hi
        had_of = False
        if self.at("OF"):
            self.take()
            had_of = True
        self.skip_fill()
        if integral:
            has_diff = any(self.is_diff(j - self.i) for j in range(self.i, len(self.t)))
            bctx = ctx.stop(in_integral=True, restricted=not has_diff)
            body = self.parse_add(bctx)
            diffs = []
            while self.is_diff():
                self.take()
                v = self.parse_factor(Ctx(stops=ctx.stops | frozenset({"OF"}), no_fn=True))
                if v is None:
                    break
                diffs.append("d" + _sp(v.tex()))
            if body is None and not diffs:
                return None
            if lower is None and upper is None:
                lower, upper = self.trailing_bounds(ctx, integral=True)
            if not diffs and self.at("WRT"):
                v = self._wrt_var(ctx)  # "integral of cosine of t from zero to pi with respect to t"
                if v is not None:
                    diffs.append("d" + _sp(v.tex()))
            if lower is None and upper is None:
                lower, upper = self.trailing_bounds(ctx, integral=True)
            if not diffs and lower is not None and self.bound_var:
                diffs.append("d" + _sp(self.bound_var))
            return N.BigOp(op, lower, upper, body, diffs)
        if self.ahead({"ALLOVER"}, {"REL", "LOGIC", "COMMA", "THEN"}):
            body = self.parse_add(ctx.stop(restricted=False))
        else:
            body = self.parse_add(ctx.stop(restricted=True))
        if body is None and lower is None:
            return None
        if lower is None and upper is None and body is not None and self.at("AND") and \
                op in (r"\sum", r"\prod", r"\bigcup", r"\bigcap") and not had_bounds_word:
            # "the product of A and B", "the union of A and C": two operands, not a big operator
            save = self.i
            self.take()
            b = self.parse_times(ctx.stop("AND", restricted=True))
            if b is not None:
                if op == r"\sum":
                    return N.Sum([("", body), ("+", b)])
                if op == r"\prod":
                    return N.Group(N.Prod([body, b]), "(", "quantity") if self.at("POST") else N.Prod([body, b])
                return N.Sum([("", body), (r"\cup" if op == r"\bigcup" else r"\cap", b)])
            self.i = save
        if lower is None and upper is None and body is not None:
            lower, upper = self.trailing_bounds(ctx)
        if op in (r"\sum", r"\prod") and upper is None and lower is not None and body is not None and \
                self._set_expr(lower):
            # "the sum over A union B of x sub j": the index is the body's subscript letter, j in A u B
            idx = self._index_letter(body)
            if idx is not None:
                lower = N.Rel([N.Sym(idx), r"\in", lower])
        if isinstance(body, N.Sum) and op in (r"\sum", r"\prod"):
            self.guess("where the body of the sum ends")
        return N.BigOp(op, lower, upper, body)

    def trailing_bounds(self, ctx: Ctx, integral: bool = False) -> tuple:
        """Bounds said after the body: 'from a to b', 'from b down to zero', 'between a and b',
        'for k (running) from 2 to n', 'as j goes from 3 to m'."""
        save = self.i
        var = None
        if self.at("FOR") or self.at("AS"):
            self.take()
            if not self.at("SYM"):
                self.i = save
                return None, None
            var = self.take()
            while self.at("WORD") and self.peek().text in ("running", "ranging", "going", "goes", "runs", "ranges",
                                                           "varying", "varies"):
                self.eat_word()
            if self.at("MAPS") and "from" in self.peek().text:
                # "as j goes from 3 to m": the map word is the start of the range
                self.t[self.i] = Tok("FROM", "", self.peek().src, self.peek().text)
            if self.at("REL", "="):
                # "for k equals 1 to n"
                self.take()
                lo = self.parse_add(Ctx(stops=ctx.stops | frozenset({"TO", "THROUGH"}), auto=ctx.auto, restricted=True))
                if lo is not None and (self.at("TO") or self.at("THROUGH")):
                    self.take()
                    hi = self.parse_add(Ctx(stops=ctx.stops, auto=ctx.auto, restricted=True))
                    if hi is not None:
                        return N.Rel([N.Sym(var.val), "=", lo]), hi
                self.i = save
                return None, None
        self.bound_var = None
        if self.at("BETWEEN") and var is None:
            self.take()
            lo = self.parse_add(Ctx(stops=ctx.stops | frozenset({"AND"}), auto=ctx.auto, restricted=True))
            lo, bv = self._var_value(lo, ctx, frozenset({"AND"}))
            if lo is not None and self.at("AND"):
                self.take()
                hi = self.parse_add(Ctx(stops=ctx.stops | frozenset({"WRT"}), auto=ctx.auto, restricted=True))
                hi, bv2 = self._var_value(hi, ctx, frozenset({"WRT"}))
                if hi is not None and (bv2 is None or bv2 == bv):
                    if bv is not None and integral:
                        self.bound_var = bv  # "between z equals one and z equals three": the variable is z
                    elif bv is not None:
                        lo = N.Rel([N.Sym(bv), "=", lo])
                    return lo, hi
            self.i = save
            return None, None
        if not self.at("FROM"):
            self.i = save
            return None, None
        self.take()
        lo = self.parse_add(Ctx(stops=ctx.stops | frozenset({"TO", "THROUGH"}), auto=ctx.auto, restricted=True))
        bv = None
        if var is None:
            # "the sum of one over j squared from j equals one to n squared", "from t equals 0 to t equals b"
            lo, bv = self._var_value(lo, ctx, frozenset({"TO", "THROUGH"}))
        if self.at("WORD") and self.peek().text in ("down", "up", "all"):
            self.eat_word()
        if lo is None or not (self.at("TO") or self.at("THROUGH")):
            self.i = save
            return None, None
        self.take()
        hi = self.parse_add(Ctx(stops=ctx.stops | frozenset({"WRT", "OF"}), auto=ctx.auto, restricted=True))
        if bv is not None or var is not None:
            hi, bv2 = self._var_value(hi, ctx, frozenset({"WRT", "OF"}),
                                      want=bv if bv is not None else var.val)
        if hi is None:
            self.i = save
            return None, None
        if var is not None:
            lo = N.Rel([N.Sym(var.val), "=", lo])
        elif bv is not None:
            if integral:
                self.bound_var = bv
            else:
                lo = N.Rel([N.Sym(bv), "=", lo])
        return lo, hi

    def _var_value(self, node, ctx: Ctx, stops: frozenset, want: str | None = None):
        """A bound said as 'k equals 2': (value, variable); otherwise (node, None)."""
        if isinstance(node, N.Sym) and len(node.t) <= 8 and self.at("REL", "=") and (want is None or node.t == want):
            save = self.i
            self.take()
            val = self.parse_add(Ctx(stops=ctx.stops | stops, auto=ctx.auto, restricted=True))
            if val is not None:
                return val, node.t
            self.i = save
        return node, None

    def _set_expr(self, n: N.Node) -> bool:
        if isinstance(n, N.Sym):
            return len(n.t) == 1 and n.t.isupper()
        t = n.tex()
        return bool(re.fullmatch(r"[A-Z](\\(cup|cap|setminus)[A-Z])+", t.replace(" ", "")))

    def _index_letter(self, n: N.Node) -> str | None:
        subs = set(re.findall(r"_\{([a-z])\}", n.tex()))
        return subs.pop() if len(subs) == 1 else None

    def _side(self) -> str | None:
        """'from above', 'from the right', 'from below', 'from the negative side' -> '+' / '-'."""
        if not self.at("FROM"):
            return None
        words = []
        for j in range(self.i + 1, min(self.i + 4, len(self.t))):
            words.append(self.t[j].text.lower())
        joined = " ".join(words)
        for phrase, side in (("the right", "+"), ("the left", "-"), ("above", "+"), ("below", "-"),
                             ("the positive side", "+"), ("the negative side", "-"), ("positive values", "+"),
                             ("negative values", "-"), ("the positive", "+"), ("the negative", "-"),
                             ("right", "+"), ("left", "-")):
            if joined.startswith(phrase):
                self.take()
                for _ in phrase.split():
                    self.eat_word()
                if self.at("WORD") and self.peek().text in ("side", "values"):
                    self.eat_word()
                return side
        return None

    def _lim_target(self, ctx: Ctx) -> N.Node | None:
        target = self.parse_add(ctx.stop("OF", "FROM", restricted=True))
        if target is None:
            return None
        side = self._side()
        return N.Pow(target, side) if side else target

    def pre_lim(self, ctx, tok):
        var = target = None
        if self.at("AS"):
            self.take()
        if self.at("OF") or tok.text.endswith(" of"):
            # "the limit of f of x as x goes to a (from the right)"
            save = self.i
            if self.at("OF"):
                self.take()
            body = self.parse_add(ctx.stop("AS", restricted=True))
            if body is None or not self.at("AS"):
                self.i = save
                return None
            self.take()
            var = self.parse_factor(ctx.stop("REL"))
            if var is None or not self.at("REL"):
                self.i = save
                return None
            self.take()
            target = self._lim_target(ctx)
            if target is None:
                self.i = save
                return None
            return N.BigOp(r"\lim", N.Rel([var, r"\to", target]), None, body)
        var = self.parse_factor(ctx.stop("REL"))
        if var is None or not self.at("REL"):
            return None
        self.take()
        target = self._lim_target(ctx)
        if target is None:
            return None
        if self.at("OF"):
            self.take()
        self.skip_fill()
        if self.ahead({"ALLOVER"}, {"REL", "LOGIC", "COMMA"}):
            body = self.parse_add(ctx.stop(restricted=False))
        else:
            body = self.parse_add(ctx.stop(restricted=True))
        return N.BigOp(r"\lim", N.Rel([var, r"\to", target]), None, body)

    def pre_evalfrom(self, ctx, tok):
        return None

    def pre_not(self, ctx, tok):
        return None

    def pre_forall(self, ctx, tok):
        return None

    def pre_exists(self, ctx, tok):
        return None

    def pre_exists1(self, ctx, tok):
        return None


def _sp(s: str) -> str:
    """Separate a command from what follows: 'd' + '\\vec{p}' is fine, 'd' + 'x' is 'dx'."""
    return s


def _paren_if(n: N.Node) -> N.Node:
    if isinstance(n, (N.Sum, N.Prod, N.Compose, N.Neg)):
        return N.Group(n)
    return n


class Partial(N.Node):
    """\\partial, \\partial_i, \\partial f, \\partial^2 f."""
    kind = "partial"
    plain = False

    def __init__(self, arg: N.Node | None, power: str | None = None, sub=None):
        self.arg = arg
        self.power = power
        self.sub = sub

    def tex(self) -> str:
        s = r"\partial"
        if self.sub is not None:
            s += "_{" + (self.sub if isinstance(self.sub, str) else self.sub.tex()) + "}"
        if self.power:
            s += "^{" + self.power + "}"
        if self.arg is not None:
            s = N.join_tex(s, self.arg.tex())
        return s


class Op(N.Node):
    """Vector-calculus prefix operator: \\nabla f, \\nabla\\cdot F, \\nabla\\times F, \\nabla^2 f."""
    kind = "op"
    plain = False

    def __init__(self, op: str, arg: N.Node):
        self.op = op
        self.arg = arg

    def tex(self) -> str:
        a = self.arg
        s = a.tex()
        if (isinstance(a, (N.Sum, N.Prod, Op, N.Neg)) or getattr(a, "binprod", False)) and not isinstance(a, N.Group):
            s = "(" + s + ")"
        return N.join_tex(self.op, s)
