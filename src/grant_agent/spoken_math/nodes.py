"""Stage 4: the expression tree (AST) and its LaTeX.

The parser builds these nodes; ``node.tex()`` writes LaTeX.  Parentheses are added here, not by
the parser: a sum that is multiplied, raised to a power or negated gets brackets; a fraction never
needs them.  Spoken grouping ("open parenthesis", "the quantity") becomes a ``Group`` node so the
writer knows the speaker asked for brackets.
"""
from __future__ import annotations


class Node:
    plain = True          # no function application / big operator / prefix construct inside
    delimited = False     # already wrapped in its own delimiters (|x|, {..}, (..), [..])
    kind = "node"

    def tex(self) -> str:
        raise NotImplementedError

    def is_atom(self) -> bool:
        return False


def _braced(s: str) -> str:
    return "{" + s + "}"


def wrap(node: Node, cond: bool) -> str:
    s = node.tex()
    return f"({s})" if cond else s


class Sym(Node):
    """A letter, Greek letter, number or constant."""
    kind = "sym"

    def __init__(self, tex: str, num: bool = False, word: bool = False):
        self.t = tex
        self.num = num
        self.word = word

    def tex(self) -> str:
        return self.t

    def is_atom(self) -> bool:
        return True


class Text(Node):
    """Words kept as words inside math: \\text{ injective }."""
    kind = "text"

    def __init__(self, words: str, lead: bool = True, trail: bool = True):
        self.words = words
        self.lead = lead
        self.trail = trail

    def tex(self) -> str:
        return r"\text{" + (" " if self.lead else "") + self.words + (" " if self.trail else "") + "}"


class Unit(Node):
    kind = "unit"

    def __init__(self, tex: str):
        self.t = tex

    def tex(self) -> str:
        return self.t


class Group(Node):
    """Spoken brackets: open/close parenthesis, the quantity ... end."""
    kind = "group"
    delimited = True

    def __init__(self, child: Node, delim: str = "(", spoken: str = "paren"):
        self.child = child
        self.delim = delim
        self.spoken = spoken  # 'paren' or 'quantity'
        self.plain = child.plain

    def tex(self) -> str:
        close = {"(": ")", "[": "]", r"\{": r"\}"}[self.delim]
        inner = self.child.tex()
        if self.delim == "(" and needs_left_right(inner):
            return rf"\left({inner}\right)"
        return f"{self.delim}{inner}{close}"

    def is_atom(self) -> bool:
        return True


def needs_left_right(s: str) -> bool:
    return r"\frac" in s or r"\sum" in s or r"\int" in s


def ungroup(n: Node) -> Node:
    """Remove a spoken-quantity group (used where the structure already groups, e.g. \\frac)."""
    while isinstance(n, Group) and n.delim == "(":
        n = n.child
    return n


class Tuple(Node):
    kind = "tuple"
    delimited = True

    def __init__(self, items: list, delim: str = "(", sep: str = ","):
        self.items = items
        self.delim = delim
        self.sep = sep
        self.plain = all(i.plain for i in items)

    def tex(self) -> str:
        close = {"(": ")", "[": "]", r"\{": r"\}", r"\langle": r"\rangle", "": ""}[self.delim]
        return join_tex(self.delim, self.sep.join(i.tex() for i in self.items)) + close

    def is_atom(self) -> bool:
        return True


class ListOf(Node):
    """a, b, c  /  v_1, ..., v_p (items are nodes; Sym('\\ldots') for the dots)."""
    kind = "list"

    def __init__(self, items: list):
        self.items = items
        self.plain = all(i.plain for i in items)

    def tex(self) -> str:
        return ",".join(i.tex() for i in self.items)


class Neg(Node):
    kind = "neg"

    def __init__(self, child: Node, sign: str = "-"):
        self.child = child
        self.sign = sign
        self.plain = child.plain

    def tex(self) -> str:
        c = self.child
        inner = c.tex()
        if isinstance(c, Sum):
            inner = f"({inner})"
        return self.sign + inner


class Sum(Node):
    """terms: list of (op, node); op is '' for the first term, '+', '-', \\pm, \\cup ..."""
    kind = "sum"

    def __init__(self, terms: list):
        self.terms = terms
        self.plain = all(t.plain for _, t in terms)

    def tex(self) -> str:
        out = ""
        for k, (op, t) in enumerate(self.terms):
            s = t.tex()
            if k > 0 and op in ("-",) and isinstance(t, Sum) and not isinstance(t, Group):
                s = f"({s})"
            if k > 0 and op in ("-", "+") and isinstance(t, Neg):
                s = f"({s})"
            if k > 0 and op in (r"\cup", r"\cap", r"\setminus", r"\oplus", r"\times", r"\otimes") and isinstance(t, Sum):
                s = f"({s})"
            if k == 0:
                out = join_tex(op, s) if op else s
            else:
                out += join_tex(op, s)
        return out


class Prod(Node):
    """factors: list of nodes; ops: '' (juxtaposition), 't' (spoken "times", written as juxtaposition)
    or a LaTeX operator (cdot, times)."""
    kind = "prod"

    def __init__(self, factors: list, ops: list | None = None):
        self.factors = factors
        self.ops = ops or [""] * (len(factors) - 1)
        self.plain = all(f.plain for f in factors)

    def tex(self) -> str:
        out = ""
        for k, f in enumerate(self.factors):
            s = f.tex()
            explicit = (k > 0 and self.ops[k - 1] not in ("", "t")) or \
                (k + 1 < len(self.factors) and self.ops[k] not in ("", "t"))
            if isinstance(f, (Sum, Rel)) or (isinstance(f, Neg) and k > 0) or isinstance(f, Compose):
                s = f"({s})"
            elif explicit and getattr(f, "kind", "") == "op" and isinstance(getattr(f, "arg", None), Node):
                s = f"({s})"
            elif isinstance(f, Apply) and f.style == "trig" and k + 1 < len(self.factors) and len(f.args) == 1 \
                    and not s.endswith(")"):
                s = f.fn_tex() + "(" + ungroup(f.args[0]).tex() + ")"  # "sine of x times y": sin(x) y, not sin xy
            if k > 0:
                op = self.ops[k - 1]
                prev = self.factors[k - 1]
                if op in ("", "t"):
                    op = ""
                    if (s[:1].isdigit() or (isinstance(f, Pow) and isinstance(f.base, Sym) and f.base.num)) \
                            and not isinstance(prev, Text):
                        op = r"\times" if _ends_number(prev) or isinstance(prev, Pow) else ""
                        if op == "" and self.ops[k - 1] == "t" and prev.tex().endswith("}") and "\\mathrm{" in prev.tex():
                            op = r"\times"  # "three kilograms times two meters per second": two quantities
                        if op == "" and not _ends_number(prev):
                            op = r"\cdot" if self.ops[k - 1] == "t" else r"\,"  # "p times one": p times 1
                if op:
                    out += op
                    if s[:1].isalpha():
                        out += " "
                else:
                    out = join_tex(out, "")
                    if _ends_command(out) and s[:1].isalpha():
                        out += " "
            out += s
        return out


def _ends_number(n: Node) -> bool:
    if isinstance(n, Sym) and n.num:
        return True
    if isinstance(n, Pow) and isinstance(n.base, Sym) and n.base.num:
        return True
    if isinstance(n, Neg):
        return _ends_number(n.child)
    return False


def _ends_command(s: str) -> bool:
    i = len(s) - 1
    while i >= 0 and s[i].isalpha():
        i -= 1
    return i >= 0 and s[i] == "\\" and i < len(s) - 1


def join_tex(a: str, b: str) -> str:
    """Concatenate LaTeX, adding a space when a command would run into a letter."""
    if a and b and b[0].isalpha() and (_ends_command(a) or (a.endswith("\\") and not a.endswith("\\\\"))):
        return a + " " + b
    return a + b


class Compose(Node):
    kind = "compose"

    def __init__(self, items: list):
        self.items = items
        self.plain = all(i.plain for i in items)

    def tex(self) -> str:
        return r"\circ ".join(wrap(i, isinstance(i, Sum)) for i in self.items).replace(r"\circ  ", r"\circ ")


class Frac(Node):
    kind = "frac"

    def __init__(self, num: Node, den: Node):
        self.num = ungroup(num)
        self.den = ungroup(den)
        self.plain = self.num.plain and self.den.plain

    def tex(self) -> str:
        return r"\frac{" + self.num.tex() + "}{" + self.den.tex() + "}"


class Pow(Node):
    kind = "pow"

    def __init__(self, base: Node, exp: Node | str, paren_order: bool = False):
        self.base = base
        self.exp = exp
        self.paren_order = paren_order
        self.plain = base.plain and (isinstance(exp, str) or exp.plain)

    def tex(self) -> str:
        b = self.base
        bs = b.tex()
        if isinstance(b, (Sum, Prod, Neg, Frac, Rel, Compose, Logic)) or (isinstance(b, Sym) and b.num and bs.startswith("-")):
            if not isinstance(b, Group):
                bs = f"({bs})"
        if isinstance(b, (Apply,)) and getattr(b, "style", "") == "op":
            bs = f"({bs})"
        e = self.exp if isinstance(self.exp, str) else ungroup(self.exp).tex()
        if self.paren_order:
            e = f"({e})"
        if e in ("'", "''", "'''"):
            return bs + e
        if isinstance(b, Pow) and not isinstance(b.exp, str) and False:
            pass
        if isinstance(b, Pow):
            bs = "(" + bs + ")"  # (A^T)^T
        elif _ends_script(bs, "^"):
            bs = "{" + bs + "}"  # a base that already ends in a superscript (a big operator's bound): no double ^
        return bs + "^{" + e + "}"


def _ends_script(t: str, ch: str) -> bool:
    """Does t end with a top-level ch-script ('x^{2}', a big operator with both bounds)? Another one would not render."""
    if len(t) >= 2 and t[-2] == ch:
        return True
    if not t.endswith("}"):
        return False
    depth = 0
    for k in range(len(t) - 1, -1, -1):
        if t[k] == "}":
            depth += 1
        elif t[k] == "{":
            depth -= 1
            if depth == 0:
                return k > 0 and t[k - 1] == ch
    return False


class Sub(Node):
    kind = "sub"

    def __init__(self, base: Node, sub: Node | str):
        self.base = base
        self.sub = sub
        self.plain = base.plain

    def tex(self) -> str:
        b = self.base
        bs = b.tex()
        if isinstance(b, (Sum, Prod, Neg, Frac)):
            bs = f"({bs})"
        if isinstance(b, Sub) or _ends_script(bs, "_"):
            bs = "{" + bs + "}"
        s = self.sub if isinstance(self.sub, str) else self.sub.tex()
        return bs + "_{" + s + "}"


class Prime(Node):
    kind = "prime"

    def __init__(self, base: Node, marks: str):
        self.base = base
        self.marks = marks
        self.plain = base.plain

    def tex(self) -> str:
        b = self.base
        bs = b.tex()
        if isinstance(b, (Sum, Prod, Neg, Frac, Compose)):
            bs = f"({bs})"
        return bs + self.marks


class Accent(Node):
    kind = "accent"

    def __init__(self, base: Node, acc: str):
        self.base = base
        self.acc = acc
        self.plain = base.plain

    def tex(self) -> str:
        if self.acc == r"\overline" and isinstance(self.base, Sym):
            return r"\bar{" + self.base.tex() + "}"  # "z bar": one letter takes \bar, a longer expression \overline
        return self.acc + "{" + self.base.tex() + "}"

    def is_atom(self) -> bool:
        return True


class Fact(Node):
    kind = "fact"

    def __init__(self, base: Node):
        self.base = base
        self.plain = base.plain

    def tex(self) -> str:
        b = self.base
        bs = b.tex()
        if isinstance(b, (Sum, Prod, Neg, Frac)) and not isinstance(b, Group):
            bs = f"({bs})"
        return bs + "!"


class Apply(Node):
    """f(x), \\sin x, \\ker\\varphi, \\mathbb{E}[X], P(A|B)."""
    kind = "apply"
    plain = False

    def __init__(self, fn: Node | str, args: list, style: str = "paren"):
        self.fn = fn
        self.args = args
        self.style = style   # paren | bracket | trig | alg | op-none

    def fn_tex(self) -> str:
        return self.fn if isinstance(self.fn, str) else self.fn.tex()

    def tex(self) -> str:
        f = self.fn_tex()
        if isinstance(self.fn, (Sum, Prod, Neg)):
            f = f"({f})"
        args = self.args
        if self.style == "bracket":
            return f + "[" + ",".join(a.tex() for a in args) + "]"
        if self.style in ("trig", "alg"):
            if len(args) == 1:
                a = args[0]
                if isinstance(a, Group) and a.delim == "(":
                    return f + a.tex()
                compound = _compound(a, self.style)
                if not compound and getattr(self, "said_of", False) and \
                        (isinstance(a, (Sym, Sub)) or (isinstance(a, Prod) and all(isinstance(x, Sym) for x in a.factors))) \
                        and f in (r"\ker", r"\dim", r"\det"):
                    # "the kernel of T", "the dimension of V": the spoken 'of' is written as brackets, \ker(T)
                    return f + "(" + a.tex() + ")"
                if not compound:
                    return join_tex(f, a.tex())
                return f + "(" + ungroup(a).tex() + ")"
        inner = ",".join(ungroup(a).tex() if len(args) == 1 else a.tex() for a in args)
        if len(args) == 1 and isinstance(args[0], Tuple) and args[0].delim == "(":
            return f + args[0].tex()
        if len(args) == 1 and isinstance(args[0], Group) and args[0].delim == "(":
            return f + args[0].tex()
        if len(args) == 1 and isinstance(ungroup(args[0]), Frac) and self.style == "paren":
            return f + r"\left(" + inner + r"\right)"
        return f + "(" + inner + ")"


def _compound(a: Node, style: str) -> bool:
    if a.delimited or isinstance(a, (Sym, Accent)):
        return False
    if isinstance(a, (Sub, Pow, Prime)) and _simple(a):
        return False
    if style == "alg":
        if isinstance(a, Prod):
            return any(isinstance(f, (Sum,)) for f in a.factors) or (isinstance(a.factors[0], Sym) and a.factors[0].t == r"\lambda" and False)
        if isinstance(a, (Apply,)) and a.style in ("alg", "trig", "paren"):
            return isinstance(a.fn, str) or a.style == "trig"
        if isinstance(a, Frac):
            return False
        return isinstance(a, (Sum, Neg, Rel, Compose))
    # trig: anything but a single simple factor
    if isinstance(a, Frac):
        return True
    return True


def _simple(n: Node) -> bool:
    if isinstance(n, (Sym, Accent)):
        return True
    if isinstance(n, (Sub, Pow, Prime)):
        return _simple(n.base)
    return False


class Delim(Node):
    """|x|, \\|x\\|, \\langle a,b \\rangle, \\{x\\}."""
    kind = "delim"
    delimited = True
    plain = False

    def __init__(self, child: Node, left: str, right: str):
        self.child = child
        self.left = left
        self.right = right

    def tex(self) -> str:
        inner = ungroup(self.child).tex()
        if self.left == "|" and inner.startswith("|"):
            return r"\bigl|" + inner + r"\bigr|"
        if self.left == "|" and (r"\int" in inner or r"\sum" in inner):
            return r"\left|" + inner + r"\right|"
        return join_tex(self.left, inner) + self.right

    def is_atom(self) -> bool:
        return True


class Sqrt(Node):
    kind = "sqrt"
    delimited = True
    plain = False

    def __init__(self, child: Node, index: str | None = None):
        self.child = ungroup(child)
        self.index = index

    def tex(self) -> str:
        idx = f"[{self.index}]" if self.index else ""
        return r"\sqrt" + idx + "{" + self.child.tex() + "}"


class Rel(Node):
    """chain: [node, op, node, op, node ...]"""
    kind = "rel"

    def __init__(self, chain: list):
        self.chain = chain
        self.plain = all(c.plain for c in chain[::2])

    def tex(self) -> str:
        out = ""
        for k, c in enumerate(self.chain):
            if k % 2:
                out += c if c != ":" else ":"
            else:
                out = join_tex(out, c.tex())
        return out


class Logic(Node):
    """iff / implies / and / or chains.  style for 'and': 'land' or 'comma'."""
    kind = "logic"
    plain = False

    def __init__(self, op: str, items: list, style: str = ""):
        self.op = op
        self.items = items
        self.style = style

    def tex(self) -> str:
        if self.op == "and" and self.style != "comma" and len(self.items) == 2 and isinstance(self.items[1], Quant) \
                and not isinstance(self.items[0], (Quant, Logic)):
            # "P of zero and for all n, P of n implies P of n plus one": two statements side by side
            return self.items[0].tex() + r",\quad " + self.items[1].tex()
        parts = []
        for k, it in enumerate(self.items):
            s = it.tex()
            if self.op in ("and", "or") and self.style != "comma":
                if isinstance(it, (Not,)) and not isinstance(it.child, (Group,)) and False:
                    s = f"({s})"
                if isinstance(it, Quant) or (isinstance(it, Logic) and it.op in ("implies", "iff")):
                    s = f"({s})"
                if isinstance(it, Not) and self.op in ("or", "and") and not it.child.delimited and \
                        not isinstance(it.child, Sym):
                    s = f"({s})"  # "not P and not Q" = \neg P \land \neg Q; compound negations keep parens
            if self.op == "implies" and k > 0 and isinstance(it, Logic) and it.op == "iff":
                s = r"\left(" + s + r"\right)" if r"\sum" in s else f"({s})"
            if self.op == "iff" and k > 0 and isinstance(it, Logic) and it.op == "implies":
                s = f"({s})"
            parts.append(s)
        sep = {"iff": r"\Longleftrightarrow ", "implies": r"\Rightarrow ", "or": r"\lor ", "and": r"\land "}[self.op]
        if self.op == "and" and self.style == "comma":
            sep = r",\ "
        out = parts[0]
        for p in parts[1:]:
            out = join_tex(out + sep.rstrip(), p) if sep.endswith(" ") else out + sep + p
        return out


class Not(Node):
    kind = "not"
    plain = False

    def __init__(self, child: Node):
        self.child = child

    def tex(self) -> str:
        return join_tex(r"\neg", self.child.tex())


class Quant(Node):
    """\\forall binder, body / \\exists binder: body."""
    kind = "quant"
    plain = False

    def __init__(self, q: str, binder: Node, body: Node | None, colon: bool = False):
        self.q = q
        self.binder = binder
        self.body = body
        self.colon = colon

    def tex(self) -> str:
        s = join_tex(self.q, self.binder.tex())
        if self.body is None:
            return s
        sep = ":" if self.colon else r",\ "
        if isinstance(self.body, Quant):
            sep = ","  # "there exists N such that for all n ...": quantifiers in a row are separated by commas
        return s + sep + self.body.tex()


class BigOp(Node):
    """\\sum, \\prod, \\int, \\lim, \\max ... with limits and a body."""
    kind = "bigop"
    plain = False

    def __init__(self, op: str, lower: Node | None = None, upper: Node | None = None,
                 body: Node | None = None, diffs: list | None = None):
        self.op = op
        self.lower = lower
        self.upper = upper
        self.body = body
        self.diffs = diffs or []

    def tex(self) -> str:
        s = self.op
        if self.lower is not None:
            s += "_{" + self.lower.tex() + "}"
        if self.upper is not None:
            s += "^{" + self.upper.tex() + "}"
        if self.body is not None:
            b = self.body
            bt = b.tex()
            if isinstance(b, Sum) and self.op not in (r"\lim",) and not self.op.startswith(r"\lim"):
                bt = f"({bt})" if not needs_left_right(bt) else r"\left(" + bt + r"\right)"
            elif isinstance(b, Sum):
                bt = f"({bt})" if not needs_left_right(bt) else bt
            if isinstance(b, Group) and b.spoken == "paren" and needs_left_right(bt):
                bt = r"\left(" + b.child.tex() + r"\right)"
            s = join_tex(s, bt)
        for d in self.diffs:
            s += r"\," + d
        return s


class SetBuilder(Node):
    kind = "set"
    delimited = True
    plain = False

    def __init__(self, elem: Node, cond: Node):
        self.elem = elem
        self.cond = cond

    def tex(self) -> str:
        cond = self.cond
        if isinstance(cond, Logic) and cond.op == "and" and not cond.style and \
                not any(isinstance(it, (Quant, Logic, Not)) for it in cond.items) and \
                len({it.tex().split(r"\in")[0] for it in cond.items}) == len(cond.items):
            cond = Logic("and", cond.items, "comma")  # {(a,b) : a in A, b in B}; {x : x in A and x in B} keeps and
        inner = self.elem.tex() + ":" + cond.tex()
        if r"\sum" in inner:
            return r"\left\{" + inner + r"\right\}"
        return r"\{" + inner + r"\}"


class Matrix(Node):
    kind = "matrix"
    delimited = True
    plain = False

    def __init__(self, rows: list, env: str = "pmatrix"):
        self.rows = rows
        self.env = env

    def tex(self) -> str:
        body = r"\\".join("&".join(c.tex() for c in r) for r in self.rows)
        return r"\begin{" + self.env + "}" + body + r"\end{" + self.env + "}"


class Ket(Node):
    kind = "ket"
    delimited = True
    plain = False

    def __init__(self, child: Node):
        self.child = child

    def tex(self) -> str:
        return "|" + self.child.tex() + r"\rangle"


class Bra(Node):
    kind = "bra"
    delimited = True
    plain = False

    def __init__(self, child: Node):
        self.child = child

    def tex(self) -> str:
        return r"\langle " + self.child.tex() + "|"


class BraKet(Node):
    kind = "braket"
    delimited = True
    plain = False

    def __init__(self, bra: Node, mid: Node | None, ket: Node):
        self.bra = bra
        self.mid = mid
        self.ket = ket

    def tex(self) -> str:
        if self.mid is None:
            return r"\langle " + self.bra.tex() + "|" + self.ket.tex() + r"\rangle"
        return r"\langle " + self.bra.tex() + "|" + self.mid.tex() + "|" + self.ket.tex() + r"\rangle"


class Raw(Node):
    """Pre-rendered LaTeX with known shape (used for small fixed constructs)."""
    kind = "raw"

    def __init__(self, tex: str, plain: bool = False, delimited: bool = False, atom: bool = False):
        self.t = tex
        self.plain = plain
        self.delimited = delimited
        self.atom = atom

    def tex(self) -> str:
        return self.t

    def is_atom(self) -> bool:
        return self.atom


class Seq(Node):
    """Top-level list of statements: 'x = 1, with a != 0'."""
    kind = "seq"
    plain = False

    def __init__(self, items: list, seps: list):
        self.items = items
        self.seps = seps

    def tex(self) -> str:
        out = self.items[0].tex()
        for sep, it in zip(self.seps, self.items[1:]):
            s = it.tex()
            if sep == "paren":
                out += r"\quad(" + s + ")"
            elif sep == "quad":
                out += r"\quad " + s
            else:
                out += r",\quad " + s
        return out


class Juxt(Node):
    """Math next to words: f \\text{ injective}."""
    kind = "juxt"
    plain = False

    def __init__(self, items: list):
        self.items = items

    def tex(self) -> str:
        out = ""
        for it in self.items:
            out = join_tex(out, it.tex())
        return out
