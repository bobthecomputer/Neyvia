"""Letter case by role: speech has no letter case, so the case comes from what each letter stands for.

`role_case(toks, previous)` runs on typed lower-case speech (recogniser output goes through casing.py instead) after
the tokenizer.  It decides, for every plain letter whose case was not said, whether the notation writes it as a
capital, from these signals in order:

  1. what the speaker said: "capital a", "big n", "upper case f" (a capital), "small t", "lower case f" (small);
     a letter said as a capital once is a capital everywhere in the utterance unless it is also said "small";
  2. the previous text (`previous`, what is already written just before): a letter written there only as a
     capital stays a capital, one written only small stays small;
  3. the noun that names the letter: "the force f", "the voltage v", "the moment of inertia i", "the space v",
     "the linear map t", "the transfer function g" give capitals; "the mass m", "the speed v", "the state x" keep
     small letters (ROLE_NOUNS below);
  4. what is said about the letter: "a is diagonalizable / invertible / symmetric / a matrix / a subspace",
     "a has rank ...", "the eigenvalues of a", "the columns of q", "subspaces of e", what a transpose, inverse,
     dagger or determinant acts on, the middle of a quadratic form "x transpose q x", what follows "in" when it is a
     set or a function space ("f is in l squared");
  5. the subject's notation (DOMAINS below), from cue words anywhere in the utterance: state-space control writes
     A B C D K L P Q R as capitals next to small x u y; circuits write V I R C L Q; mechanics and fields write a
     force F; fields write E B J; area and length in "rho l over a" are A and L;
  6. letters multiplied next to a matrix are matrices ("p d p inverse" -> PDP^{-1}), except the usual vector and
     scalar letters (x y z u v w, s t, Greek).
Then every plain use of a capital letter follows (one letter, one case in an utterance), except indices (after
"sub", in sum bounds, the argument of "x of k").

When a subject is recognised but a letter that could be a matrix or a number is decided by nothing above, the letter
keeps its small default and the result reports a `case_uncertain` ambiguity (so convert() holds).
Returns (tokens, notes, ambiguities).
"""
from __future__ import annotations

import re

from .tokenize import Tok

SMALL_WORDS = ("small", "lowercase", "lower case", "little")
CAP_WORDS = ("capital", "big", "upper case", "uppercase", "cap")

# noun (last word, with the word that must come before it when it is ambiguous) -> "C" (capital) or "s" (small)
ROLE_NOUNS = {
    "force": "C", "forces": "C", "work": "C", "voltage": "C", "voltages": "C", "resistance": "C", "capacitance": "C",
    "inductance": "C", "inertia": "C", "period": "C", "tension": "C", "temperature": "C", "length": "C",
    "area": "C", "volume": "C", "power": "C", "impedance": "C", "energy": "C", "matrix": "C", "matrices": "C",
    "map": "C", "maps": "C", "transformation": "C", "operator": "C", "space": "C", "subspace": "C", "spaces": "C",
    "subspaces": "C", "set": "C", "sets": "C", "event": "C", "events": "C", "gain": "C", "field": "C",
    "torque": "s", "mass": "s", "velocity": "s", "speed": "s", "acceleration": "s", "pressure": "s",
    "momentum": "s", "frequency": "s", "radius": "s", "time": "s", "distance": "s", "displacement": "s",
    "position": "s", "state": "s", "input": "s", "output": "s", "vector": "s", "vectors": "s", "eigenvector": "s",
    "scalar": "s", "number": "s", "integer": "s", "index": "s", "angle": "s", "sequence": "s", "height": "s",
}
# a noun that names a capital only after a given word: "the current density j", "the transfer function g"
ROLE_NOUN_PAIRS = {("current", "density"): "C", ("transfer", "function"): "C", ("cost", "function"): "C",
                   ("current",): "C", ("charge",): None, ("angular", "momentum"): "C"}
# words said about a letter ("a is ...", "v and w are ...") that make it a matrix, map or space
PROPERTIES = {"diagonalizable", "diagonalisable", "invertible", "symmetric", "antisymmetric", "skew", "orthogonal",
              "hermitian", "unitary", "singular", "nonsingular", "nilpotent", "idempotent", "similar", "triangular",
              "diagonal", "definite", "projection", "matrix", "matrices", "map", "operator", "transformation",
              "subspace", "subspaces", "space", "basis", "isomorphism", "endomorphism", "normal"}
# "<word> of <letter>": the letter is a matrix, map or space
# (not 'kernel / image / rank of': a linear map is written small in this notation, \ker f, so those stay open)
SLOT_OF = {"eigenvalue", "eigenvalues", "eigenvector", "eigenvectors", "eigenspace", "subspace", "subspaces",
           "trace", "columns", "column", "rows", "space", "determinant", "inverse", "transpose"}

LA_CUES = {"matrix", "matrices", "determinant", "transpose", "eigenvalue", "eigenvalues", "eigenvector",
           "eigenvectors", "invertible", "symmetric", "diagonalizable", "diagonalisable", "identity", "orthogonal",
           "nullity", "singular", "hermitian", "unitary", "dagger", "subspace", "subspaces", "kernel", "rank",
           "trace", "orthonormal", "triangular", "similar", "diagonal", "linear", "inverse", "projection", "basis",
           "spanned", "span", "columns", "eigenspace", "nilpotent", "idempotent"}
CONTROL_CUES = {"feedback", "controllable", "controllability", "observable", "observability", "observer",
                "riccati", "lqr", "closed", "transfer", "weight", "poles", "state"}
CONTROL_STRONG = {"feedback", "controllable", "controllability", "observable", "observability", "observer",
                  "riccati", "lqr"}
CONTROL_PHRASES = ("closed loop", "transfer function", "state space", "state equation", "output equation",
                   "weight matrices", "x dot", "cost function", "open loop")
CIRCUIT_CUES = {"voltage", "current", "resistor", "resistors", "resistance", "capacitor", "capacitors",
                "capacitance", "inductor", "inductance", "circuit", "ohm", "ohm's", "ohms", "dissipated", "battery",
                "emf"}
FIELD_CUES = {"field", "fields", "electric", "magnetic", "flux", "curl", "divergence", "maxwell", "gauss",
              "faraday", "ampere", "coulomb", "electrostatic"}
FORCE_CUES = {"force", "forces", "work", "pressure", "newton", "newton's", "torque", "friction", "tension"}
AREA_CUES = {"pressure", "stress", "resistivity", "area"}

VECTOR_LETTERS = set("xyzuvw")
# nouns that are also verbs: they name a letter only after an article or an adjective ('the set e', not 'we set p')
_NOUN_OR_VERB = {"set", "sets", "map", "maps", "work", "power", "gain", "space", "field", "state", "input",
                 "output", "time", "index", "number", "area"}
_PRONOUNS = {"we", "you", "i", "they", "he", "she", "it", "let's", "lets", "to", "and", "or"}
SCALAR_LETTERS = set("stnkjlmrih")


def _plain(t: Tok | None) -> bool:
    return t is not None and t.kind == "SYM" and isinstance(t.val, str) and len(t.val) == 1 and t.val.isalpha() \
        and t.text == t.val


def _letter(t: Tok | None) -> bool:
    """a letter whose case was not said (typed, or already recased from context)"""
    return t is not None and t.kind == "SYM" and isinstance(t.val, str) and len(t.val) == 1 and t.val.isalpha() \
        and t.text.lower() == t.val.lower()


def _said(t: Tok, words) -> bool:
    return t.kind == "SYM" and isinstance(t.val, str) and len(t.val) == 1 and t.val.isalpha() and \
        any(t.text.lower().startswith(w + " ") for w in words)


def _pronoun_i(toks: list[Tok]) -> list[Tok]:
    """'I think', 'I can't see', 'i forgot' (recogniser text): the pronoun is a word, not the letter i."""
    out = list(toks)
    for k, t in enumerate(toks):
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        if t.kind == "SYM" and t.val in ("i", "I") and t.text in ("i", "I") and nxt is not None and \
                nxt.kind == "WORD" and nxt.text.replace("'", "").isalpha() and len(nxt.text) > 2 and \
                not (nxt.text.endswith("s") and nxt.text not in ("was", "guess", "miss", "pass", "discuss")):
            out[k] = Tok("WORD", "I", t.src, "I")  # ('i runs from 1 to p', 'v i generates E': the letter)
    return out


def previous_letters(previous: str) -> tuple[set, set]:
    """Letters written in the previous text: (capitals only, small only).  Only the math of the previous text counts
    when it has $...$ (the prose 'Let' is not a capital L)."""
    if not previous:
        return set(), set()
    parts = re.findall(r"\$([^$]+)\$", previous) or ([previous] if "\\" in previous or "=" in previous else [])
    caps, small = set(), set()
    for p in parts:
        p = re.sub(r"\\[A-Za-z]+", " ", p)
        for m in re.finditer(r"(?<![A-Za-z])([A-Za-z])(?![A-Za-z])", p):
            (caps if m.group(1).isupper() else small).add(m.group(1).lower())
    return caps - small, small - caps


def _sum_propagation(toks: list[Tok], caps: set, keep: set, index: set, juxt: set) -> bool:
    """Things added, subtracted or set equal to a matrix are matrices: 'a minus b k' (A - BK), 'a minus l c',
    'k equals r inverse b transpose p', '... plus q equals zero'.  A term that holds a vector letter (A x) is a
    vector and passes nothing on.  'i' in such a term is the identity ('s i minus a')."""
    n = len(toks)
    groups: list[list[list[int]]] = []   # expressions (joined by =) -> terms -> token indices
    terms: list[list[int]] = []
    cur: list[int] = []
    for k, t in enumerate(toks):
        if t.kind in ("SYM", "NUM", "POST", "LP", "RP") or (t.kind == "BIN" and t.val == "times") or \
                (t.kind == "SUB" and k in juxt):
            cur.append(k)
            continue
        if t.kind == "BIN" and t.val in ("+", "-"):
            if cur:
                terms.append(cur)
            cur = []
            continue
        if t.kind == "REL" and t.val == "=":
            if cur:
                terms.append(cur)
            cur = []
            continue
        if cur:
            terms.append(cur)
        cur = []
        if terms:
            groups.append(terms)
        terms = []
    if cur:
        terms.append(cur)
    if terms:
        groups.append(terms)
    changed = False

    def scalar_op(q):
        # 'det of M', 'trace of M' are numbers: that term is no matrix to pass on
        p = q - 1
        if p >= 0 and toks[p].kind == "OF":
            p -= 1
        if p < 0:
            return False
        t = toks[p]
        return (t.kind == "PRE" and t.val in ("det", "tr", "trace")) or \
            (t.kind == "FN" and isinstance(t.val, tuple) and t.val[0] in (r"\det", r"\operatorname{tr}", r"\mathrm{tr}"))
    for terms in groups:
        terms = [tm for tm in terms if not scalar_op(tm[0])]

        def letters(term):
            return [toks[q] for q in term if _letter(toks[q]) and q not in index]
        has_matrix = any(letters(tm) and not any(x.val.lower() in VECTOR_LETTERS and x.val.lower() not in caps
                                                for x in letters(tm)) and
                         any(x.val.lower() in caps for x in letters(tm) if x.val.lower() != "i") for tm in terms)
        if not has_matrix or len(terms) < 2:
            continue
        for tm in terms:
            ls = letters(tm)
            if not ls or any(x.val.lower() in VECTOR_LETTERS and x.val.lower() not in caps for x in ls):
                continue
            for x in ls:
                v = x.val.lower()
                if v in caps or v in keep or not x.val.islower():
                    continue
                if v in "stn" or v == "e":
                    continue  # scalars: s I - A
                caps.add(v)
                changed = True
    return changed


def role_case(toks: list[Tok], previous: str = "", heard: list | None = None,
              info: dict | None = None) -> tuple[list[Tok], list[str], list[str]]:
    if heard is None:
        toks = _pronoun_i(toks)
    n = len(toks)
    words = " ".join(t.text for t in toks).lower()
    wset = set(words.split())
    letters = {t.val.lower() for t in toks if _plain(t)}
    if not letters:
        return toks, [], []
    said_case = any(_said(t, CAP_WORDS + SMALL_WORDS) for t in toks)
    typed_case = any(_plain(t) and t.val.isupper() for t in toks[1:])
    said_cap = {t.val.lower() for t in toks if _said(t, CAP_WORDS)}
    said_small = {t.val.lower() for t in toks if _said(t, SMALL_WORDS)}
    prev_cap, prev_small = previous_letters(previous)

    caps: set[str] = set()
    keep: set[str] = set(said_small) | prev_small
    why: list[str] = []
    amb: list[str] = []
    strong: set[str] = set()   # decided by a naming noun or the previous text (may recase f, g, h)
    # a speaker who says "capital" says it for every capital ("capital F of x equals capital C plus
    # the integral of f of t"), so a plain letter stays small even when the same letter was said as a capital
    # elsewhere; that pair is reported, because "capital a is symmetric so a transpose equals a" may mean A
    if prev_cap & letters:
        caps |= (prev_cap & letters) - said_small
        strong |= prev_cap & letters
        why.append("previous text")

    # the argument of 'x of k', indices after 'sub', bounds of sums: never recased
    index: set[int] = set()
    juxt: set[int] = set()
    for k, t in enumerate(toks):
        if t.kind in ("SUB", "SUP") and k + 1 < n:
            if t.kind == "SUB" and t.val == "" and t.text == "":
                juxt.add(k)  # a subscript read from juxtaposition ('b k'): undone below if the letter is a matrix
            else:
                index.add(k + 1)
                # 'T sub t t', 'a sub i j': a run of index letters right after the subscript
                q = k + 2
                while q < n and _plain(toks[q]) and _plain(toks[q - 1]) and toks[q].val.lower() in "ijklmnrst" \
                        and q - k <= 3:
                    index.add(q)
                    q += 1
        if t.kind == "OF" and k > 0 and _plain(toks[k - 1]) and toks[k - 1].val.lower() in "xyuvwfgh" and \
                k + 1 < n and _plain(toks[k + 1]) and toks[k + 1].val.lower() in "kntij":
            index.add(k + 1)
        if t.kind == "PRE" and t.val in ("sum", "prod") and k + 1 < n and \
                (toks[k + 1].kind in ("FROM", "SUB", "OF", "FOR") or (toks[k + 1].kind == "BIN" and toks[k + 1].text == "over")):
            for j in range(k + 1, min(n, k + 9)):
                if toks[j].kind in ("OF", "REL"):
                    break
                index.add(j)

    for c in sorted(said_cap - said_small):
        first = min(k for k, t in enumerate(toks) if _said(t, CAP_WORDS) and t.val.lower() == c)
        before = any(_plain(t) and t.val == c and k not in index for k, t in enumerate(toks[:first]))
        after = any(_plain(t) and t.val == c and k not in index for k, t in enumerate(toks) if k > first)
        if after and not before:
            amb.append(f"case_uncertain: '{c}' was said as a capital and later plain (kept small there)")
    # letters context_case already wrote as capitals everywhere count as decided (a letter re-bound as a capital,
    # 'there exists N ... for all n', keeps its small uses)
    for c in {t.val.lower() for t in toks if _letter(t) and t.val.isupper() and t.text != t.val}:
        if not any(_plain(t) and t.val == c and k not in index for k, t in enumerate(toks)):
            caps.add(c)
    la = control = circuit = field = force = area = False
    if not said_case and not typed_case:
        la = bool(wset & LA_CUES) or any(t.kind == "POST" and t.val in (("pow", "T"), ("pow", "-1"), ("pow", r"\dagger"))
                                          for t in toks) or any(t.kind == "PRE" and t.val in ("det", "inverse_of",
                                                                "transpose_of", "matrix") for t in toks) or \
            any(t.kind == "FN" and isinstance(t.val, tuple) and t.val[0] in (r"\det", r"\operatorname{tr}",
                                                                            r"\operatorname{rank}") for t in toks)
        if (wset & {"rows", "entries", "entry"}) and any(t.kind == "NUM" for t in toks):
            la = False  # a matrix given by its entries: the letters are numbers
        control = bool(wset & CONTROL_STRONG) or any(p in words for p in CONTROL_PHRASES)
        circuit = bool(wset & CIRCUIT_CUES) or "time constant" in words
        field = bool(wset & FIELD_CUES) or "current density" in words
        force = bool(wset & FORCE_CUES) or field
        # f, g, h name functions in this notation ('g equals f inverse', 'f is bijective'): only a naming noun
        # ('the force f', 'the transfer function g'), the previous text or a field/force formula recases them
        protect_fn = set("fgh")
        area = bool(wset & AREA_CUES) or ("resistance" in wset and r"\rho" in [t.val for t in toks])

        for k, t in enumerate(toks):
            if not _plain(t) or k in index or not t.val.islower():
                continue
            v = t.val
            prev = toks[k - 1] if k > 0 else None
            prev2 = toks[k - 2] if k > 1 else None
            nxt = toks[k + 1] if k + 1 < n else None
            # 3. the naming noun right before the letter
            if prev is not None and prev.kind in ("WORD", "PRE", "FN") and prev.text:
                last = prev.text.lower().split()[-1]
                before = prev2.text.lower().split()[-1] if prev2 is not None and prev2.text else ""
                role = ROLE_NOUN_PAIRS.get((before, last), ROLE_NOUNS.get(last))
                if (last,) in ROLE_NOUN_PAIRS and (before, last) not in ROLE_NOUN_PAIRS:
                    role = ROLE_NOUN_PAIRS[(last,)]
                if last == "function" and (before, last) not in ROLE_NOUN_PAIRS:
                    role = None
                if prev.kind == "PRE" and prev.val == "matrix":
                    role = "C"
                if last in ("matrix", "matrices") and _plain(nxt):
                    role = None  # 'the matrix a b c d' lists its entries
                if last in _NOUN_OR_VERB and (prev2 is None or prev2.kind not in ("FILL", "WORD") or
                                              prev2.text.lower() in _PRONOUNS):
                    role = None  # 'we set p equals zero': a verb
                if role == "s" and last in ("vector", "vectors") and heard is not None and heard[k]:
                    role = None  # recogniser text: casing.py already chose 'vector F' / 'vector p' by convention
                if role in ("C", "s"):
                    # the noun names a list: 'the vectors u and v', 'the matrices a and b'
                    members = [k]
                    q = k + 1
                    while q + 1 < n and toks[q].kind in ("AND", "COMMA") and _plain(toks[q + 1]):
                        members.append(q + 1)
                        q += 2
                    for m in members:
                        (caps if role == "C" else keep).add(toks[m].val)
                        if role == "C":
                            strong.add(toks[m].val)
                    why.append(f"'{last} {v}'")
                    continue
            # 4. what is said about it
            j = k + 1
            while j + 1 < n and toks[j].kind == "AND" and _plain(toks[j + 1]):
                j += 2
            if j < n and (toks[j].kind == "IS" or (toks[j].kind == "WORD" and toks[j].text in ("are", "is", "be"))):
                for q in range(j, min(n, j + 7)):
                    tq = toks[q]
                    if q > j and (tq.kind in ("COMMA", "THEN", "REL", "LOGIC") or (tq.kind == "FILL" and tq.text == "so")
                                  or _plain(tq)):
                        break
                    tw = tq.text.lower().split()
                    if tw and (tw[-1] in PROPERTIES or (tq.kind == "PRE" and tq.val == "matrix") or
                               (isinstance(tq.val, tuple) and tq.val and tq.val[0] == "matrix")):
                        group = [k] + [x for x in range(k + 2, j, 2)]
                        for g in group:
                            if _plain(toks[g]):
                                caps.add(toks[g].val.lower())
                                if any(x.kind == "PRE" and (x.val == "matrix" or isinstance(x.val, tuple)) or
                                       x.text.lower().split()[-1:] in (["matrix"], ["matrices"])
                                       for x in toks[j:min(n, j + 7)] if x.text):
                                    strong.add(toks[g].val.lower())  # 'h is a hermitian matrix'
                        # the whole expression before 'is': 'a minus two i is singular'
                        g0 = k - 1
                        while g0 >= 0 and (toks[g0].kind in ("SYM", "NUM", "POST") or
                                           (toks[g0].kind == "BIN" and toks[g0].val in ("+", "-", "times"))):
                            if _plain(toks[g0]) and toks[g0].val not in VECTOR_LETTERS and toks[g0].val != "i":
                                caps.add(toks[g0].val.lower())
                            g0 -= 1
                        why.append(f"'{v} ... {tw[-1]}'")
                        break
            if nxt is not None and nxt.kind == "WORD" and nxt.text == "has" and k + 2 < n and \
                    toks[k + 2].text.lower() in ("rank", "full", "determinant", "eigenvalues", "trace", "kernel", "nullity"):
                caps.add(v)
            if prev is not None and prev.kind == "OF" and prev2 is not None and prev2.text and \
                    prev2.kind in ("WORD", "PRE", "FN") and \
                    prev2.text.lower().split()[-1] in SLOT_OF and (la or prev2.text.lower().split()[-1] in
                                                                  ("subspace", "subspaces", "eigenvalues", "eigenvalue")):
                caps.add(v)
            if la and nxt is not None and nxt.kind == "POST" and nxt.val in (("pow", "T"), ("pow", "-1"), ("pow", r"\dagger")) \
                    and v not in VECTOR_LETTERS:
                caps.add(v)
            if la and prev is not None and prev.kind == "PRE" and prev.val in ("inverse_of", "transpose_of"):
                q = k
                while q < n and _plain(toks[q]):
                    caps.add(toks[q].val.lower())
                    q += 1
            if la and nxt is not None and nxt.kind == "REL" and nxt.val == r"\sim" or \
                    la and prev is not None and prev.kind == "REL" and prev.val == r"\sim":
                caps.add(v)  # 'B is similar to A'
            # the middle of a quadratic form: x transpose q x
            if prev is not None and prev.kind == "POST" and prev.val == ("pow", "T") and prev2 is not None and \
                    _plain(prev2) and nxt is not None and _plain(nxt) and nxt.val == prev2.val and v != prev2.val:
                caps.add(v)
            # a set or a function space after 'in' ('f is in l squared', 'x in e')
            if prev is not None and prev.kind == "REL" and prev.val in (r"\in", r"\notin", r"\subset", r"\subseteq") \
                    and (nxt is None or nxt.kind in ("POST", "OF", "COMMA", "AND", "SUCHTHAT", "WORD", "FILL", "THEN",
                                                     "LOGIC", "IFF")) and \
                    not (nxt is not None and nxt.kind == "POST" and nxt.val[0] == "pow" and v not in "lh"):
                caps.add(v)
        # what a determinant acts on: 'det of a b', 'det of lambda i minus a' (the identity is decided below)
        for k, t in enumerate(toks):
            if (t.kind == "PRE" and t.val == "det") or (t.kind == "FN" and isinstance(t.val, tuple) and t.val[0] == r"\det"):
                q = k + 1
                while q < n and toks[q].kind in ("OF", "FILL"):
                    q += 1
                span = []
                while q < n and (toks[q].kind in ("SYM", "NUM", "POST") or
                                 (toks[q].kind == "BIN" and toks[q].val in ("+", "-"))):
                    span.append(q)
                    q += 1
                if any(toks[q].kind == "POST" and toks[q].val[0] == "acc" for q in span):
                    continue  # 'the determinant i hat j hat k hat ...': a cross product, the letters are components
                for q in span:
                    tq = toks[q]
                    if _plain(tq) and q not in index and tq.val not in VECTOR_LETTERS and tq.val != "i":
                        caps.add(tq.val)
        # a linear system: the letters multiplying the state x and the input u are matrices ('a x plus b u',
        # 'a x of k plus b u of k'), or the output map with a state-space word ('the output is y equals c x')
        pairs = {"x": set(), "u": set()}
        for k, t in enumerate(toks):
            nxt = toks[k + 1] if k + 1 < n else None
            prv = toks[k - 1] if k > 0 else None
            if _plain(t) and t.val in "abcdklgh" and k not in index and _plain(nxt) and nxt.val in "xu" and \
                    (prv is None or prv.kind in ("REL", "BIN", "COMMA", "LP", "FILL", "IS")):
                pairs[nxt.val].add(k)
        sys_letters = set()
        if pairs["x"] and pairs["u"] and {toks[k].val for k in pairs["x"]} != {toks[k].val for k in pairs["u"]}:
            sys_letters = pairs["x"] | pairs["u"]
        elif pairs["x"] and wset & {"output", "state", "observer", "controller", "feedback"} and \
                any(k > 0 and toks[k - 1].kind == "REL" for k in pairs["x"]):
            sys_letters = pairs["x"]
        for k in sys_letters:
            caps.add(toks[k].val)
            control = True
        # 5. the subject's notation
        defaults: set[str] = set()
        if control:
            defaults |= set("abcdklpqr")
            if "transfer function" in words:
                defaults.add("g")
            if "cost" in wset:
                defaults.add("j")
        if circuit:
            defaults |= set("virclq")
        if field:
            defaults |= {"e", "j", "b"}
        if force:
            defaults.add("f")
        if area:
            defaults |= {"a", "l"}
        for k, t in enumerate(toks):
            if not _plain(t) or k in index or not t.val.islower() or t.val in keep:
                continue
            v = t.val
            nxt = toks[k + 1] if k + 1 < n else None
            prv = toks[k - 1] if k > 0 else None
            if v not in defaults:
                continue
            if v == "f" and (nxt is not None and nxt.kind in ("OF", "LP", "POST") or
                             prv is not None and prv.kind in ("OF", "PRE", "FN")):
                continue  # f(x), f prime, the gradient of f: a function
            if circuit and v in "virclq" and nxt is not None and nxt.kind == "SUB" and nxt.text:
                continue  # v_out, i_C: signals keep small letters
            if v == "f":
                strong.add("f")
            if v == "e" and nxt is not None and nxt.kind in ("TOTHE",) or v == "e" and nxt is not None and \
                    nxt.kind == "POST" and nxt.val[0] == "pow" and not field:
                continue  # Euler's e
            if v == "i" and any(x.kind == "SYM" and x.val in (r"\omega", r"\theta", r"\pi") for x in toks[max(0, k - 2):k + 3]):
                continue  # the imaginary unit next to omega, theta, pi
            caps.add(v)
        # 6. letters multiplied next to a matrix
        if la or control:
            changed = True
            while changed:
                changed = False
                for k, t in enumerate(toks):
                    if not _plain(t) or k in index or t.val.lower() in caps or t.val in keep or \
                            t.val in VECTOR_LETTERS or t.val in "stne":
                        continue
                    left = toks[k - 1] if k > 0 else None
                    right = toks[k + 1] if k + 1 < n else None
                    if right is not None and right.kind == "POST" and right.val[0] == "pow" and right.val[1] in ("-1", "T", r"\dagger", "2"):
                        right = toks[k + 2] if k + 2 < n else None
                    if left is not None and left.kind == "POST" and left.val[0] == "pow" and left.val[1] in ("-1", "T", r"\dagger", "2"):
                        left = toks[k - 2] if k > 1 else None
                    if left is not None and left.kind == "SUB" and k - 1 in juxt:
                        left = toks[k - 2] if k > 1 else None
                    if right is not None and right.kind == "SUB" and k + 1 in juxt:
                        right = toks[k + 2] if k + 2 < n else None
                    if (_letter(left) and left.val.lower() in caps) or (_letter(right) and right.val.lower() in caps):
                        caps.add(t.val)
                        changed = True
                if _sum_propagation(toks, caps, keep, index, juxt):
                    changed = True
        if caps and la:
            # the identity next to a matrix: 'lambda i minus a', 'a minus two i'
            for k, t in enumerate(toks):
                if _plain(t) and t.val == "i" and k not in index:
                    prev = toks[k - 1] if k > 0 else None
                    nxt = toks[k + 1] if k + 1 < n else None
                    nb = [x for x in (toks[k - 2] if k > 1 else None, toks[k + 2] if k + 2 < n else None) if x is not None]
                    if (prev is not None and (prev.kind == "NUM" or (prev.kind == "SYM" and prev.val.startswith("\\")))) or \
                            any(_letter(x) and x.val.lower() in caps for x in nb):
                        caps.add("i")
                        break

    caps -= keep
    caps -= {c for c in "fgh" if c not in strong and c not in said_cap}
    out = []
    changed_letters = set()
    guessed: set[str] = set()   # capitals kept only because the recogniser path (casing.py) guessed them
    domain = la or control or circuit or field or area
    # recogniser text: casing.py decides case per letter, so one letter heard both ways was split on purpose
    # ('determinant of A equals a sub one one ...'): its small uses stay small
    both: set[str] = set()
    if heard is not None:
        both = {t.val for k, t in enumerate(toks) if _plain(t) and heard[k]} & \
            {t.val for k, t in enumerate(toks) if _plain(t) and not heard[k]}
    juxt_index = set()
    for k, t in enumerate(toks):
        if k in juxt and k + 1 < n and _plain(toks[k + 1]) and toks[k + 1].val in caps:
            continue  # 'b k' in a closed loop: B times K, not b sub k
        if k in juxt and k + 1 < n and _plain(toks[k + 1]):
            index.add(k + 1)
            juxt_index.add(k + 1)
        sub_after = k + 2 < n and toks[k + 1].kind == "SUB" and k + 1 not in juxt and toks[k + 2].kind == "NUM"
        if _plain(t) and t.val.islower() and t.val in caps and k in index and t.val not in "ijkn" and \
                k > 1 and toks[k - 1].kind == "SUB" and toks[k - 2].kind == "SYM" and toks[k - 2].val.startswith("\\") \
                and any(_plain(x) and x.val == t.val for q, x in enumerate(toks) if q not in index):
            # 'chi sub m of mu = det(mu I - m)': the index of a Greek name is the matrix itself
            out.append(Tok("SYM", t.val.upper(), t.src, t.text))
            changed_letters.add(t.val.upper())
        elif _plain(t) and t.val.islower() and t.val in caps and k not in index and sub_after and \
                t.val not in said_cap and \
                any(_plain(x) and x.val == t.val and not (q + 1 < n and toks[q + 1].kind == "SUB")
                    for q, x in enumerate(toks) if q not in index):
            # 'det of a equals a sub one one a sub two two ...': the matrix A and its entries a_ij
            out.append(t)
        elif _plain(t) and t.val.islower() and t.val in caps and k not in index and \
                not (t.val in both and not heard[k] and t.val not in said_cap):
            out.append(Tok("SYM", t.val.upper(), t.src, t.text))
            changed_letters.add(t.val.upper())
        elif heard is not None and _plain(t) and heard[k] and t.val not in keep and k not in juxt_index:
            # recogniser text: an undecided letter keeps the case casing.py gave it (its convention guess beats a
            # small default, also inside a recognised subject: 'J g of y', 'vector F', 'P equals the matrix ...')
            out.append(Tok("SYM", t.val.upper(), t.src, t.text.upper()))
            guessed.add(t.val)
        else:
            out.append(t)
    notes = []
    if changed_letters:
        notes.append("letter case from role (" + ", ".join(sorted(changed_letters)) + " written as capitals)")
    if la and not said_case and not typed_case and changed_letters:
        undecided = sorted({t.val for k, t in enumerate(toks) if _plain(t) and t.val.islower() and t.val in "abcdmpq"
                            and t.val not in keep and t.val not in caps and k not in index})
        if undecided:
            amb.append("case_uncertain: " + ", ".join(undecided) + " could be a matrix (capital) or a number")
    if info is not None:
        info.update(caps=set(caps), keep=set(keep), guessed=guessed, domain=domain)
    return out, notes, amb


def role_case_heard(toks: list[Tok], previous: str = "") -> tuple[list[Tok], list[str], list[str], bool]:
    """Recogniser text: its capitals are noise, so the roles are decided on the small letters; a letter no role decides
    keeps the case casing.py guessed, except inside a recognised subject (matrices, state space, circuits, fields),
    where the roles decide.  The last value says whether no capital is left that only casing.py guessed."""
    toks = _pronoun_i(toks)
    heard = [_plain(t) and t.val.isupper() for t in toks]
    # (the sentence-initial capital is not cleared here: casing.recase already re-decided every letter by convention,
    # so a capital left at the start is its guess, not the recogniser's sentence case; clearing it cost 8 points on
    # the cached audio, 'W equals ...' -> w)
    low = [Tok("SYM", t.val.lower(), t.src, t.text.lower()) if _plain(t) else t for t in toks]
    info: dict = {}
    out, notes, amb = role_case(low, previous, heard=heard, info=info)
    return out, notes, amb, not info.get("guessed")
