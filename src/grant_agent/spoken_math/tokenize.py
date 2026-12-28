"""Stage 2: turn normalised words into math tokens with the lexicon.

Longest phrase wins ("is less than or equal to" before "is less than" before "is").
Special cases handled here because they only need the neighbouring words:
  - "capital X", "capital delta", "var phi", "script E" -> one letter token
  - a number followed by unit words -> NUM + UNIT ("9.81 meters per second squared")
  - "a" is an article (dropped) when the next word is ordinary English ("a linearly ..."),
    otherwise it is the letter a.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import lexicon as L
from .normalize import Word, ORDINALS


@dataclass
class Tok:
    kind: str
    val: object
    src: tuple = field(default_factory=tuple)   # indices into the normalised word list
    text: str = ""                              # normalised words this token covers

    def __repr__(self) -> str:  # compact for debugging
        return f"{self.kind}:{self.val}"


_TABLE: dict | None = None
_UNIT_TABLE: dict | None = None


def _add(table: dict, phrases: str, kind: str, val) -> None:
    for ph in phrases.split("|"):
        ws = tuple(ph.split())
        if not ws:
            continue
        table.setdefault(ws[0], {})[ws] = (kind, val)


def phrase_table() -> dict:
    global _TABLE
    if _TABLE is not None:
        return _TABLE
    t: dict = {}
    for k, v in L.CONSTANTS.items():
        _add(t, k, "SYM", v)
    for k, v in L.FUNCTIONS.items():
        _add(t, k, "FN", v)
    for k, v in L.POSTFIX.items():
        _add(t, k, "POST", v)
    for k, v in L.PREFIX.items():
        _add(t, k, "PRE", v)
    for k, v in L.BINARY.items():
        if v == "and":
            _add(t, k, "AND", "and")
        elif v == "or":
            _add(t, k, "OR", "or")
        else:
            _add(t, k, "BIN", v)
    for k, v in L.RELATIONS.items():
        _add(t, k, "REL", v)
    for k, v in L.REL_CONST.items():
        _add(t, k, "RELC", v)
    for k, v in L.LOGIC.items():
        _add(t, k, "LOGIC", v)
    _add(t, L.MAPS, "MAPS", ":")
    for k, (kind, v) in L.STRUCT.items():
        _add(t, k, kind, v)
    for g, tex in L.GREEK.items():
        _add(t, g, "SYM", tex)
    # explicit overrides for words that appear in several tables
    _add(t, "dot", "BIN", "dot")
    _add(t, "by", "BIN", "over")
    _add(t, "into", "TO", "")
    _add(t, "ket", "PRE", "ket")
    _add(t, "hat", "POST", ("acc", r"\hat"))
    _add(t, "vector", "POST", ("acc", r"\vec"))
    _add(t, "half|halves", "FRAC", "2")
    _add(t, "third|thirds", "FRAC", "3")
    _add(t, "quarter|quarters", "FRAC", "4")
    _add(t, "one half|a half", "FRAC1", "2")
    _add(t, "one third|a third", "FRAC1", "3")
    _add(t, "one quarter|a quarter", "FRAC1", "4")
    _add(t, "grad|gradient", "PRE", "grad")
    _add(t, "the matrix of", "FN", (r"\operatorname{Mat}", "paren"))
    _add(t, "mod", "PRE", "abs")
    _add(t, "power", "TOTHE", "")
    _add(t, "is a|is an", "IS", "")
    _add(t, "two by two matrix|the two by two matrix|2 by 2 matrix|the 2 by 2 matrix", "PRE", ("matrix", 2))
    _add(t, "three by three matrix|the three by three matrix|3 by 3 matrix|the 3 by 3 matrix", "PRE", ("matrix", 3))
    _add(t, "end", "END", "")
    _add(t, "kilo ohms|kiloohms", "WORD", "kiloohms")
    _add(t, "k b|k sub b|k sub capital b", "SYM", "k_{B}")
    _add(t, "the time derivative of|time derivative of", "PRE", "dt_of")
    _add(t, "per", "PER", "")
    _add(t, "plus infinity", "SYM", r"+\infty")
    _add(t, "minus infinity", "SYM", r"-\infty")
    _add(t, "negative", "BIN", "-")
    _add(t, "d squared by d|d squared over d", "PRE", "d2dx")
    _add(t, "not equal to zero|not equal to 0", "RELC", (r"\neq", "0"))
    _add(t, "holds for all|holds for every", "PRE", "forall")
    _add(t, "the mean of", "FN", (r"\mathbb{E}", "bracket"))
    _add(t, "converges in", "WORD", "converges in")
    _add(t, "continuous at", "WORD", "continuous at")
    _add(t, "linearly independent", "WORD", "linearly independent")
    _add(t, "has an eigenbasis", "WORD", "has an eigenbasis")
    _TABLE = t
    return t


def unit_table() -> dict:
    """spoken unit word -> symbol, including prefixed forms ('kilometers' -> 'km')."""
    global _UNIT_TABLE
    if _UNIT_TABLE is not None:
        return _UNIT_TABLE
    u: dict = {}
    for k, sym in L.UNITS.items():
        for ph in k.split("|"):
            u[ph] = sym
    base = dict(u)
    for pre, psym in L.SI_PREFIX.items():
        for ph, sym in base.items():
            if " " in ph or ph in ("kilogram", "kilograms", "kilo", "kilos"):
                continue
            u[pre + ph] = psym + sym
            u[pre + " " + ph] = psym + sym
    for pre, psym in L.SI_PREFIX.items():
        for ph in ("electron volt", "electron volts"):
            u[pre + ph] = psym + "eV"
            u[pre + " " + ph] = psym + "eV"
    for ph, sym in (("kiloohms", r"k\Omega"), ("kilo ohms", r"k\Omega"), ("kilohms", r"k\Omega"),
                    ("kilohm", r"k\Omega"), ("megohms", r"M\Omega"), ("megohm", r"M\Omega"),
                    ("mega ohms", r"M\Omega")):
        u[ph] = sym
    for ab, sym in L.UNIT_ABBREV.items():
        u[ab] = sym
    _UNIT_TABLE = u
    return u


_NOT_UNITS = {"million", "millions", "billion", "billions", "thousand", "thousands", "hundred", "hundreds",
              "times", "minus", "plus", "over", "divided", "equals", "point", "squared", "cubed", "which", "where",
              "meaning", "seconds", "second", "columns", "column", "here", "there", "then", "when", "while",
              "with", "each", "every", "total", "apart", "away", "long", "high", "wide", "deep", "later", "left",
              "right", "now", "more", "less", "most", "least", "hear", "hair", "heat", "mass", "most", "mile",
              "miles", "fast", "slow", "only", "about", "along", "after", "before", "since", "from", "into",
              # ordinary things people count: never a misheard unit ("ten terms" is not tera-ohms)
              "terms", "term", "tokens", "token", "steps", "step", "cases", "case", "sides", "side", "items", "item",
              "points", "people", "persons", "students", "apples", "ways", "rows", "digits", "letters", "words",
              "pages", "lines", "roots", "solutions", "values", "numbers", "elements", "vectors", "matrices",
              "groups", "parts", "pieces", "coins", "cards", "balls", "boxes", "rounds", "games", "trials",
              "samples", "tests", "questions", "answers", "choices", "options", "edges", "vertices", "nodes",
              "faces", "cells", "units", "unit", "squares", "circles", "triangles", "cubes", "terms", "factors",
              "times", "tries", "lessons", "chapters", "examples", "exercises", "equations", "variables",
              "dimensions", "entries", "players", "teams", "colors", "colours", "books", "cars", "trains",
              "marbles", "dice", "heads", "tails", "outcomes", "events", "copies", "bits", "bytes", "threads"}


def _skeleton(w: str) -> str:
    w = w.lower().replace("ph", "f").replace("ck", "k")
    return re.sub(r"(.)\1+", r"\1", w[0] + re.sub(r"[aeiouyhw]", "", w[1:])) if w else w


def _fuzzy_unit(w: str) -> str | None:
    """A unit word the recogniser misspelled ('microferids', 'kilohomes', 'jowl', 'couloms'), right after a
    number: the closest unit name by spelling or by its consonants."""
    lw = w.lower()
    if len(lw) < 4 or not lw.isalpha() or lw in _NOT_UNITS or lw in phrase_table():
        return None
    import difflib
    best, score = None, 0.0
    sk = _skeleton(lw)
    for name, sym in unit_table().items():
        if " " in name or len(name) < 4 or name[0] != lw[0] or abs(len(name) - len(lw)) > 3:
            continue
        r = difflib.SequenceMatcher(None, lw, name).ratio()
        if _skeleton(name) == sk and len(sk) >= 2:
            r = max(r, 0.9)
        if r > score:
            best, score = sym, r
    return best if score >= 0.8 else None


def _match_unit_term(ws: list[str], i: int) -> tuple[str | None, int]:
    """One unit with optional power: 'meters', 'cubic meter', 'second squared', 'second to the minus 2'."""
    ut = unit_table()
    n = len(ws)
    power = None
    j = i
    if j < n and ws[j] in ("cubic", "square"):
        power = "3" if ws[j] == "cubic" else "2"
        j += 1
    sym, k = None, j
    for span in (3, 2, 1):
        if j + span <= n:
            ph = " ".join(ws[j:j + span])
            if ph in ut:
                sym, k = ut[ph], j + span
                break
    if sym is None and j < n:
        sym = _fuzzy_unit(ws[j])
        k = j + 1
    if sym is None:
        return None, i
    if k < n and ws[k] in ("squared", "cubed"):
        power = "2" if ws[k] == "squared" else "3"
        k += 1
    elif k + 2 < n and ws[k] == "to" and ws[k + 1] == "the" and ws[k + 2] in ("minus", "negative"):
        if k + 3 < n and re.fullmatch(r"\d+", ws[k + 3]):
            power = "-" + ws[k + 3]
            k += 4
    if power:
        sym = f"{sym}^{{{power}}}"
    return sym, k


def _match_units(ws: list[str], i: int) -> tuple[str | None, int]:
    """Unit expression after a number: term (term)* (per term)* -> LaTeX inside \\mathrm{}."""
    n = len(ws)
    if i < n and ws[i].lower() in ("degrees", "degree"):
        nxt = ws[i + 1].lower() if i + 1 < n else ""
        if nxt in ("celsius", "centigrade"):
            return "DEGC", i + 2
        if nxt == "fahrenheit":
            return "DEGF", i + 2
        if nxt in ("kelvin", "kelvins"):
            return "K", i + 2  # "degrees kelvin": kelvin has no degree sign
        if nxt == "per":
            sym, j3 = _match_unit_term(ws, i + 2)
            if sym is not None:
                return "DEGPER" + sym, j3  # "eight degrees per second"
        return "DEG", i + 1
    if i < n and ws[i] in ("percent", "per cent"):
        return "PCT", i + 1
    num_parts: list[str] = []
    den_parts: list[str] = []
    j = i
    first, j2 = _match_unit_term(ws, j)
    if first is None:
        if j < n and ws[j] == "per":
            sym, j3 = _match_unit_term(ws, j + 1)
            if sym is None:
                return None, i
            return f"{sym}^{{-1}}" if "^" not in sym else sym, j3
        return None, i
    num_parts.append(first)
    j = j2
    while j < n:
        if ws[j] == "per":
            sym, j3 = _match_unit_term(ws, j + 1)
            if sym is None:
                break
            den_parts.append(sym)
            j = j3
            continue
        sym, j3 = _match_unit_term(ws, j)
        if sym is None or den_parts:
            break
        num_parts.append(sym)
        j = j3
    body = r"\,".join(num_parts)
    if len(den_parts) > 1:
        # "joules per kelvin per mole" -> J K^-1 mol^-1 (a/b/c is ambiguous)
        body += r"\," + r"\,".join(d + "^{-1}" if "^" not in d else d for d in den_parts)
    elif den_parts:
        body += "/" + den_parts[0]
    return body, j


def _render_unit(body: str) -> str:
    if body == "DEG":
        return "^{\\circ}"
    if body.startswith("DEGPER"):
        return "^{\\circ}/\\mathrm{" + body[6:] + "}"
    if body in ("DEGC", "DEGF"):
        return "^{\\circ}\\mathrm{" + body[-1] + "}"
    if body == "PCT":
        return r"\%"
    # keep backslash commands (\Omega, \mu) outside \mathrm for KaTeX friendliness
    m = re.fullmatch(r"(\\mu|\\Omega)?([A-Za-z]*)(.*)", body)
    if body.startswith(r"\mu") and "/" not in body and r"\," not in body:
        rest = body[3:]
        return r"\,\mu\mathrm{" + rest + "}"
    if body.endswith(r"\Omega") and "/" not in body:
        pre = body[: -len(r"\Omega")]
        return r"\," + (r"\mathrm{" + pre + "}" if pre else "") + r"\Omega"
    # '\muF' would be an unknown command: a space ends the command name ('\mu F/m')
    body = re.sub(r"\\(mu|Omega)(?=[A-Za-z])", lambda m: "\\" + m.group(1) + " ", body)
    return r"\,\mathrm{" + body + "}"


def tokenize(words: list[Word]) -> list[Tok]:
    table = phrase_table()
    ws = [w.text for w in words]
    n = len(ws)
    toks: list[Tok] = []
    i = 0
    while i < n:
        w = ws[i]
        lw = w.lower()
        # units right after a number (possibly after 'times ten to the minus N')
        if toks and (toks[-1].kind == "NUM" or (toks[-1].kind == "ORD" and len(toks) > 1 and toks[-2].kind == "TOTHE")):
            body, j = _match_units(ws, i)
            if body is not None and j > i:
                toks.append(Tok("UNIT", _render_unit(body), tuple(range(i, j)), " ".join(ws[i:j])))
                i = j
                continue
        # capital / var / script letters
        if lw in L.CAPITAL_WORDS or (lw == "upper" and i + 1 < n and ws[i + 1] == "case"):
            step = 2 if lw == "upper" and i + 1 < n and ws[i + 1] == "case" else 1
            if i + step < n:
                nxt = ws[i + step]
                if nxt.lower() in L.GREEK_CAPITAL:
                    toks.append(Tok("SYM", L.GREEK_CAPITAL[nxt.lower()], tuple(range(i, i + step + 1)),
                                    " ".join(ws[i:i + step + 1])))
                    i += step + 1
                    continue
                if len(nxt) == 1 and nxt.isalpha():
                    toks.append(Tok("SYM", nxt.upper(), tuple(range(i, i + step + 1)),
                                    " ".join(ws[i:i + step + 1])))
                    i += step + 1
                    continue
        # "small t", "lower case f", "lowercase m": the small letter, said on purpose
        if (lw in ("small", "lowercase", "little") or (lw == "lower" and i + 1 < n and ws[i + 1].lower() == "case")):
            step = 2 if lw == "lower" else 1
            if i + step < n and len(ws[i + step]) == 1 and ws[i + step].isalpha():
                toks.append(Tok("SYM", ws[i + step].lower(), tuple(range(i, i + step + 1)),
                                " ".join(ws[i:i + step + 1]).lower()))
                i += step + 1
                continue
        if lw in ("var", "variant", "curly") and i + 1 < n and ws[i + 1].lower() in L.GREEK_VAR:
            toks.append(Tok("SYM", L.GREEK_VAR[ws[i + 1].lower()], (i, i + 1), f"{w} {ws[i + 1]}"))
            i += 2
            continue
        if lw in ("straight",) and i + 1 < n and ws[i + 1] in ("phi", "epsilon", "theta"):
            toks.append(Tok("SYM", "\\" + ws[i + 1].replace("epsilon", "epsilon"), (i, i + 1)))
            i += 2
            continue
        if lw in ("script", "calligraphic") and i + 1 < n and len(ws[i + 1]) == 1:
            toks.append(Tok("SYM", r"\mathcal{" + ws[i + 1].upper() + "}", (i, i + 1), f"{w} {ws[i + 1]}"))
            i += 2
            continue
        if lw in ("blackboard", "double-struck") and i + 2 < n and ws[i + 1] in ("bold",) and len(ws[i + 2]) == 1:
            toks.append(Tok("SYM", r"\mathbb{" + ws[i + 2].upper() + "}", (i, i + 1, i + 2)))
            i += 3
            continue
        # numbers
        if re.fullmatch(r"\d+(\.\d+)?", w):
            toks.append(Tok("NUM", w, (i,), w))
            i += 1
            continue
        # longest phrase
        best = None
        cands = table.get(lw)
        if cands:
            for ph, spec in cands.items():
                L_ = len(ph)
                if L_ > (len(best[0]) if best else 0) and i + L_ <= n:
                    if tuple(x.lower() for x in ws[i:i + L_]) == ph:
                        best = (ph, spec)
        if best:
            ph, (kind, val) = best
            L_ = len(ph)
            # single letters that are also words ("a", "e") are letters unless a longer phrase matched
            if L_ == 1 and len(w) == 1:
                best = None
            else:
                toks.append(Tok(kind, val, tuple(range(i, i + L_)), " ".join(ws[i:i + L_])))
                i += L_
                continue
        if len(w) == 1 and w.isalpha():
            toks.append(Tok("SYM", w, (i,), w))
            i += 1
            continue
        if lw in ORDINALS:
            toks.append(Tok("ORD", str(ORDINALS[lw]), (i,), w))
            i += 1
            continue
        if lw.endswith("s") and lw[:-1] in ORDINALS and toks and toks[-1].kind == "NUM" and \
                str(ORDINALS[lw[:-1]]).isdigit():
            toks.append(Tok("FRAC", str(ORDINALS[lw[:-1]]), (i,), w))  # "five sixteenths"
            i += 1
            continue
        if w == ",":
            toks.append(Tok("COMMA", ",", (i,), ","))
            i += 1
            continue
        toks.append(Tok("WORD", w, (i,), w))
        i += 1
    toks = _whole_readings(toks)
    return _holding_constant(_quantity_pause_ops(_rebound_letter(_juxtaposed_subscripts(_by_dimensions(_word_subscripts(_accent_style(_blackboard(_increments(_sized_matrix(_inverse_of(_big_setops(_tuples_intervals(_articles(toks))))))))))))))


def _whole_readings(toks: list[Tok]) -> list[Tok]:
    """Things said as several words that are one thing written: 'two and a half' (2 1/2), 'dy dx' (a derivative), 'the
    fourth root of x', 'a mod n' (the remainder, not the bars of 'mod x')."""
    out: list[Tok] = []
    n = len(toks)
    at = lambda q: toks[q] if 0 <= q < n else None
    is_kind = lambda t, *kinds: t is not None and t.kind in kinds
    join = lambda a, b: (tuple(s for t in toks[a:b] for s in t.src), " ".join(t.text for t in toks[a:b] if t.text))
    congruent = False
    integral = any(t.kind == "PRE" and "int" in str(t.val) for t in toks)
    k = 0
    while k < n:
        t = toks[k]
        prev = out[-1] if out else None
        congruent = congruent or t.kind == "REL" and t.val == r"\equiv"
        # 'two and a half', 'three and three quarters'; not 'between one and one half' or 'two and one third of x'
        if t.kind == "NUM" and str(t.val).isdigit() and is_kind(at(k + 1), "AND") and not (prev is not None and prev.text == "between"):
            top, bottom, end = None, None, k
            if is_kind(at(k + 2), "FRAC1"):
                top, bottom, end = "1", at(k + 2).val, k + 3
            elif is_kind(at(k + 2), "NUM") and is_kind(at(k + 3), "FRAC"):
                top, bottom, end = at(k + 2).val, at(k + 3).val, k + 4
            if top and str(top).isdigit() and str(bottom).isdigit() and int(top) < int(bottom) and not is_kind(at(end), "OF"):
                src, text = join(k, end)
                out.append(Tok("NUM", str(t.val) + r"\frac{" + str(top) + "}{" + str(bottom) + "}", src, text))
                k = end
                continue
        # 'dy dx equals y': only as the first differentials said, and never the 'dx dy' of an area
        if t.kind == "SYM" and t.text == "d" and not integral and not any(x.kind == "SYM" and x.text == "d" for x in out):
            power = is_kind(at(k + 1), "POST") and at(k + 1).val == ("pow", "2")
            j = k + 2 if power else k + 1
            y, d, x = at(j), at(j + 1), at(j + 2)
            letter = lambda s: is_kind(s, "SYM") and isinstance(s.val, str) and (len(s.val) == 1 and s.val.isalpha() or s.val in _GREEK_VARS)
            end = j + 3
            if letter(y) and letter(x) and is_kind(d, "SYM") and d.text == "d" and y.val != x.val and "d" not in (y.val, x.val) and \
                    (y.val, x.val) not in _AREA_PAIRS and (not power or is_kind(at(end), "POST") and at(end).val == ("pow", "2")):
                end += power
                after = at(end)
                if after is None or after.kind in ("REL", "RELC", "BIN", "IS", "COMMA", "AND", "LOGIC", "THEN", "AT"):
                    src, text = join(k, end)
                    two = "^{2}" if power else ""
                    space = " " if x.val.startswith("\\") or y.val.startswith("\\") else ""
                    out.append(Tok("SYM", r"\frac{d" + two + space + y.val + "}{d" + space + x.val + two + "}", src, text))
                    k = end
                    continue
        # 'the fourth root of x', 'the nth root of x'; not 'the third root of the equation'
        if (t.kind == "ORD" or t.kind == "FRAC" and t.val == "3" and not is_kind(prev, "NUM")) and is_kind(at(k + 1), "PRE") and \
                at(k + 1).val == "sqrt" and at(k + 1).text.startswith("root") and not is_kind(prev, "TOTHE"):
            j = k + 2
            while is_kind(at(j), "FILL"):
                j += 1
            if is_kind(at(j), "SYM", "NUM", "PRE", "FN", "LP", "FRAC1", "BIN"):
                src, text = join(k, k + 2)
                out.append(Tok("PRE", ("nroot", str(t.val)), src, text))
                k += 2
                continue
        # 'seventeen mod five', 'a mod n'; 'two mod x' stays 2|x|
        if (t.kind == "PRE" and t.val == "abs" and t.text == "mod" or t.kind == "BIN" and t.val == r"\bmod") and \
                is_kind(prev, "NUM", "SYM", "POST", "RP") and is_kind(at(k + 1), "NUM", "SYM"):
            by = at(k + 1)
            if congruent and not is_kind(at(k + 2), "BIN", "POST", "SUB", "TOTHE", "OF"):
                src, text = join(k, k + 2)
                out.append(Tok("POST", ("pmod", by.val), src, text))
                k += 2
                continue
            if t.kind == "BIN" or by.kind == "NUM" or by.val in ("n", "m", "p", "q", "N", "M", "P", "Q", "b") or (prev.val, by.val) == ("x", "y"):
                out.append(Tok("BIN", r"\bmod", t.src, t.text))
                k += 1
                continue
        out.append(t)
        k += 1
    return out


_GREEK_VARS = {r"\theta", r"\phi", r"\rho", r"\tau", r"\sigma", r"\lambda", r"\omega"}
# pairs said as an area or volume element ('dx dy'), not as a derivative
_AREA_PAIRS = {("x", "y"), ("y", "z"), ("x", "z"), ("u", "v"), ("p", "q"), ("s", "t"), ("r", r"\theta"), ("r", r"\phi"), (r"\theta", r"\phi"),
               ("x", "p"), ("q", "p")}


# what a function can be "on" (an interval): "f is continuous on zero one" = on [0,1]
_INTERVAL_ADJ = {"continuous", "integrable", "differentiable", "bounded", "defined", "increasing", "decreasing",
                 "convex", "concave", "monotone", "monotonic", "positive", "negative", "constant", "smooth",
                 "analytic", "measurable", "nonnegative", "nonzero", "lipschitz", "invertible", "injective",
                 "surjective", "bijective", "zero", "finite", "periodic", "uniformly", "piecewise"}
# nouns whose value is a list of coordinates: "the vector one zero one" = (1,0,1)
_TUPLE_NOUNS = {"vector", "point", "eigenvector", "eigenvectors", "coordinates", "solution", "direction",
                "tuple", "triple", "pair", "position", "velocity", "gradient", "normal", "basis"}


def _atoms(toks: list[Tok], k: int) -> list[tuple[int, int]]:
    """Consecutive simple atoms from k with nothing between them: a (signed) number, a number times pi, a plain
    letter or a Greek letter.  Returns [(start, end)] token ranges."""
    out = []
    n = len(toks)
    while k < n:
        s = k
        if toks[k].kind == "BIN" and toks[k].val == "-" and k + 1 < n and toks[k + 1].kind in ("NUM", "SYM"):
            k += 1
        t = toks[k]
        if t.kind == "NUM" and t.val.replace(".", "").isdigit():
            k += 1
            if k < n and toks[k].kind == "SYM" and toks[k].val in (r"\pi",):
                k += 1
        elif t.kind == "SYM" and isinstance(t.val, str) and (len(t.val) == 1 and t.val.isalpha() or
                                                             t.val in (r"\pi", r"\infty")) and " " not in t.text:
            k += 1
        else:
            break
        out.append((s, k))
    return out


def _tuples_intervals(toks: list[Tok]) -> list[Tok]:
    """Lists of values said one after another, which a careful note writes with brackets:
      * 'continuous on zero one', 'integrable on a b', 'on the interval minus one one': the closed interval [0,1];
      * 'the vector one zero one', 'the point two three', 'x y z equals one zero two': the tuple (1,0,1).
    Two numbers said with nothing between them are never a product in speech."""
    n = len(toks)
    out: list[Tok] = []
    k = 0
    while k < n:
        t = toks[k]
        prev = out[-1] if out else None
        # "from the space v to the space w": 'to the' before a noun is 'to' + 'the', not a power
        if t.kind == "TOTHE" and t.text == "to the" and k + 1 < n and toks[k + 1].kind == "WORD" and \
                toks[k + 1].text.isalpha() and len(toks[k + 1].text) > 2 and \
                not (toks[k + 1].text.endswith(("th", "nd", "rd", "st")) or toks[k + 1].text in ("power", "half")):
            out.append(Tok("TO", "", t.src[:1], "to"))
            out.append(Tok("FILL", "", t.src[1:], "the"))
            k += 1
            continue
        # interval after "<adjective> on" / "<adjective> over"
        if t.kind == "WORD" and t.text in ("on", "over") and prev is not None and prev.kind == "WORD" and \
                prev.text in _INTERVAL_ADJ:
            run = _atoms(toks, k + 1)
            end = run[-1][1] if run else k + 1
            if len(run) == 2 and (end >= n or toks[end].kind in ("COMMA", "AND", "WORD", "THEN", "IS", "LOGIC")):
                out.append(t)
                out.extend(_tuple_toks(toks, run, "[", "]"))
                k = end
                continue
        # tuple after a coordinate noun ("the vector", "the point", "the eigenvector is", "equals the vector")
        noun = (t.kind == "PRE" and t.val == "vec" and t.text.startswith("the vector")) or \
            (t.kind == "WORD" and t.text in _TUPLE_NOUNS)
        if noun:
            j = k + 1
            if j < n and toks[j].kind in ("IS",) and toks[j].text == "is":
                j += 1
            run = _atoms(toks, j)
            if len(run) >= 2 and all(any(x.kind == "NUM" for x in toks[a:b]) for a, b in run):
                out.append(Tok("FILL", "", t.src, t.text) if t.kind == "PRE" else t)
                out.extend(toks[k + 1:j])
                out.extend(_tuple_toks(toks, run))
                k = run[-1][1]
                continue
        # 'x y z equals one zero two': letters and numbers in equal-length runs on the two sides of equals
        if t.kind == "REL" and t.val == "=":
            right = _atoms(toks, k + 1)
            m = len(right)
            if m >= 2 and all(any(x.kind == "NUM" for x in toks[a:b]) for a, b in right) and \
                    (right[-1][1] >= n or toks[right[-1][1]].kind in ("COMMA", "AND", "WORD", "THEN", "LOGIC")):
                # the left side: the same number of plain letters right before
                left = []
                q = len(out) - 1
                while q >= 0 and _plain(out[q]) and len(left) < m:
                    left.insert(0, q)
                    q -= 1
                if len(left) == m and (q < 0 or out[q].kind not in ("SYM", "NUM", "POST", "RP", "BIN")):
                    letters = out[left[0]:]
                    del out[left[0]:]
                    out.extend(_tuple_toks(letters, [(i, i + 1) for i in range(m)]))
                    out.append(t)
                    out.extend(_tuple_toks(toks, right))
                    k = right[-1][1]
                    continue
        out.append(t)
        k += 1
    return out


def _tuple_toks(toks: list[Tok], run: list[tuple[int, int]], left: str = "(", right: str = ")") -> list[Tok]:
    res = [Tok("LP", left, (), "")]
    for q, (a, b) in enumerate(run):
        if q:
            res.append(Tok("COMMA", ",", (), ""))
        res.extend(toks[a:b])
    res.append(Tok("RP", right, (), ""))
    return res


def _big_setops(toks: list[Tok]) -> list[Tok]:
    """'the span of the union from k equals one to p of V k': a union with limits is the big union."""
    for k, t in enumerate(toks[:-1]):
        if t.kind == "BIN" and t.val in (r"\cup", r"\cap") and toks[k + 1].kind == "FROM" \
                and (k == 0 or toks[k - 1].kind in ("OF", "FILL", "REL", "LP", "COMMA")):
            toks[k] = Tok("PRE", "bigcup" if t.val == r"\cup" else "bigcap", t.src, t.text)
    return toks


def _inverse_of(toks: list[Tok]) -> list[Tok]:
    """'f inverse of y' is f^{-1}(y), not 'f times the inverse of y'."""
    out: list[Tok] = []
    for t in toks:
        if t.kind == "PRE" and t.val == "inverse_of" and out and out[-1].kind in ("SYM", "POST") \
                and not (out[-1].kind == "POST" and out[-1].val[0] == "acc"):
            out.append(Tok("POST", ("pow", "-1"), t.src, "inverse"))
            out.append(Tok("OF", "", t.src, "of"))
            continue
        out.append(t)
    return out


def _sized_matrix(toks: list[Tok]) -> list[Tok]:
    """'two by two matrix' arrives as NUM by NUM matrix."""
    out: list[Tok] = []
    k = 0
    while k < len(toks):
        t = toks[k]
        if t.kind == "NUM" and k + 3 < len(toks) and toks[k + 1].kind == "BIN" and toks[k + 1].text == "by" \
                and toks[k + 2].kind == "NUM" and toks[k + 3].kind == "PRE" and toks[k + 3].val == "matrix" \
                and t.val.isdigit():
            out.append(Tok("PRE", ("matrix", int(t.val)), t.src + toks[k + 1].src + toks[k + 2].src + toks[k + 3].src,
                           " ".join(x.text for x in toks[k:k + 4])))
            k += 4
            continue
        out.append(t)
        k += 1
    return out


def _increments(toks: list[Tok]) -> list[Tok]:
    """'delta x', 'delta t', 'delta U' are increments (capital Delta); 'delta Q', 'delta W' stay
    inexact differentials and 'delta omega', 'delta sub m n' stay lowercase."""
    for k, t in enumerate(toks[:-1]):
        nxt = toks[k + 1]
        if t.kind == "SYM" and t.val == r"\delta" and t.text == "delta" and nxt.kind == "SYM" \
                and len(nxt.val) == 1 and nxt.val.isalpha() and (nxt.val.islower() or nxt.val in "TUSEVGHPLK"):
            toks[k] = Tok("SYM", r"\Delta", t.src, t.text)
    return toks


_PHYS = {"mass": "m", "masses": "m", "acceleration": "a", "force": "F", "forces": "F", "velocity": "v",
         "speed": "v", "energy": "E", "momentum": "p", "charge": "q", "time": "t", "temperature": "T",
         "pressure": "p", "volume": "V", "density": r"\rho", "work": "W", "power": "P", "distance": "d",
         "length": "L", "current": "I", "voltage": "V", "resistance": "R", "frequency": "f", "wavelength": r"\lambda"}
_WORDS_KEEP = {"of", "to", "in", "is", "it", "as", "at", "be", "by", "do", "go", "he", "if", "me", "my", "no",
               "on", "or", "so", "up", "us", "we", "an", "am", "oh", "ok", "the", "and", "for", "are", "not",
               "but", "all", "any", "can", "has", "its", "one", "two", "six", "ten", "new", "old", "see", "say",
               "let", "set", "get", "put", "way", "who", "how", "why", "now", "yes", "out", "off", "too", "use",
               "was", "had", "his", "her", "him", "our", "you", "lot", "day", "end", "per", "sub", "via", "nor",
               "both", "then", "than", "that", "this", "with", "from", "into", "onto", "over", "gives", "get",
               "also", "same", "each", "some", "such", "only", "just", "real", "mod"}
_ONES_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7,
             "eighth": 8, "ninth": 9}
_APPOS = {"function", "constant", "scalar", "field", "position", "potential"}
_ROW_ORD = {"first", "second", "third", "fourth", "fifth", "top", "bottom", "middle", "last"}


def _is_row(t: Tok) -> bool:
    return t.kind == "SYM" and t.text.lower() in ("rho", "row", "rows")


_SET_RELS_RIGHT = {"\\in", "\\notin"}
_SET_RELS_BOTH = {"\\subseteq", "\\nsubseteq", "\\subset", "\\supseteq", "\\supset", "\\subsetneq"}
_MATRIX_PRE = {"det", "transpose_of", "powerset"}
_MATRIX_FN = {"\\ker", "\\operatorname{im}", "\\operatorname{rank}", "\\operatorname{tr}", "\\operatorname{Im}"}


def _plain_letter(t: Tok | None) -> bool:
    return t is not None and t.kind == "SYM" and isinstance(t.val, str) and len(t.val) == 1 and t.val.isalpha() \
        and " " not in t.text and t.text.lower() == t.val.lower()


def _role_case(toks: list[Tok], heard_case: bool = True) -> list[Tok]:
    """Letter case by role, for letters whose case was not said: what a determinant, transpose, kernel or
    'belongs to' / 'subset of' acts on is a matrix or a set, written in capitals ('determinant of a' ->
    det A, 'x belongs to a' -> x in A), and every other plain use of that letter follows, except entries
    with number subscripts (a sub one one stays a_{11}) and indices.  'mu i minus M': the identity I.
    'A equals the matrix A B C D': entries named like the matrix are its lowercase entries."""
    n = len(toks)
    explicit = {k for k in range(n) if k > 0 and toks[k - 1].kind == "WORD" and
                toks[k - 1].text.lower() in ("small", "lowercase", "lower case", "capital", "big")}
    roles: set[str] = set()
    for k, t in enumerate(toks):
        j = None
        if t.kind == "PRE" and t.val in _MATRIX_PRE or t.kind == "FN" and isinstance(t.val, tuple) and t.val[0] in _MATRIX_FN:
            j = k + 1
            while j < n and toks[j].kind in ("OF", "PRE") and (toks[j].kind == "OF" or toks[j].val in _MATRIX_PRE):
                j += 1
        elif t.kind == "REL" and (t.val in _SET_RELS_RIGHT or t.val in _SET_RELS_BOTH):
            j = k + 1
            if t.val in _SET_RELS_BOTH and _plain_letter(toks[k - 1] if k else None) and k - 1 not in explicit:
                roles.add(toks[k - 1].val.lower())
        elif t.kind == "BIN" and t.val in ("\\setminus", "\\cup", "\\cap"):
            j = k + 1
            if _plain_letter(toks[k - 1] if k else None) and k - 1 not in explicit:
                roles.add(toks[k - 1].val.lower())
        elif t.kind == "SYM" and isinstance(t.val, str) and t.val.startswith("\\") and k + 3 < n and \
                _plain_letter(toks[k + 1]) and toks[k + 1].val in "iI" and toks[k + 2].kind == "BIN" and \
                toks[k + 2].val == "-" and _plain_letter(toks[k + 3]):
            j = k + 3  # 'lambda I minus A', 'mu i minus m': a matrix
        if j is not None and j < n and _plain_letter(toks[j]) and j not in explicit and \
                not (j + 1 < n and toks[j + 1].kind in ("SUB", "OF", "LP")):
            roles.add(toks[j].val.lower())
    roles -= {"i", "e", "d"}
    out = list(toks)
    index: set[int] = set()
    for k, t in enumerate(toks):
        if t.kind == "SUB" or (t.kind == "BIN" and t.val == "over" and k > 0 and toks[k - 1].kind == "PRE"):
            j = k + 1
            while j < n and _plain_letter(toks[j]):
                index.add(j)
                j += 1
        if t.kind == "PRE" and t.val in ("sum", "prod"):
            j = k + 1
            while j < n and toks[j].kind not in ("OF", "REL") and j < k + 9:
                index.add(j)  # bounds of a sum or product: 'from s equals one to m'
                j += 1
    # a letter already written in both cases means the case was heard: leave it
    # (a capital that only starts the sentence, or case the recogniser made up, does not count)
    if heard_case:
        roles = {r for r in roles if not any(_plain_letter(t) and t.val == r.upper() for t in toks[1:])}
    if roles:
        for k, t in enumerate(out):
            if not _plain_letter(t) or k in explicit or t.val.lower() not in roles or t.val.isupper():
                continue
            if k in index and not (k + 1 < n and out[k + 1].kind == "OF" and out[k - 1].kind == "SUB"):
                continue  # an index, unless it names a function's matrix (chi sub M of mu)
            nx = out[k + 1] if k + 1 < n else None
            if nx is not None and nx.kind == "SUB" and k + 2 < n and out[k + 2].kind == "NUM":
                continue  # an entry a_{11}
            out[k] = Tok("SYM", t.val.upper(), t.src, t.text)
        # 'mu i minus M': the identity next to a matrix
        for k, t in enumerate(out):
            if _plain_letter(t) and t.val == "i" and k not in explicit and k > 0 and k + 2 < n and \
                    out[k - 1].kind == "SYM" and k not in index and out[k + 1].kind == "BIN" and out[k + 1].val in ("-", "+") and \
                    _plain_letter(out[k + 2]) and out[k + 2].val.isupper() and out[k + 2].val.lower() in roles:
                out[k] = Tok("SYM", "I", t.src, t.text)
    # random variables: 'probability that x equals k' -> P(X=k), 'expectation of x sub one' -> E[X_1],
    # 'variance of x' -> Var(X); a sample mean 'x bar' of that variable follows
    rv: set[str] = set()
    for k, t in enumerate(out):
        if t.kind != "FN" or not isinstance(t.val, tuple):
            continue
        j = k + 1
        while j < n and out[j].kind in ("FILL", "OF"):
            j += 1
        if j >= n or not _plain_letter(out[j]) or j in explicit:
            continue
        nx = out[j + 1] if j + 1 < n else None
        if t.val[0] in ("P", "\\Pr") and nx is not None and nx.kind == "REL" and \
                nx.val in ("=", "<", ">", "\\leq", "\\geq", "\\le", "\\ge", "\\neq"):
            rv.add(out[j].val.lower())
        elif t.val[0] in ("\\mathbb{E}", "\\operatorname{Var}", "\\operatorname{var}", "\\operatorname{Cov}") and \
                not (nx is not None and nx.kind in ("OF", "LP")):
            rv.add(out[j].val.lower())
        elif t.val[0] == "\\mathbb{E}" and nx is not None and nx.kind == "OF" and _plain_letter(out[j + 2] if j + 2 < n else None) \
                and j + 2 not in explicit:
            # 'expectation of h of X': h is a function of the random variable X
            out[j + 2] = Tok("SYM", out[j + 2].val.upper(), out[j + 2].src, out[j + 2].text)
            continue
        if out[j].val.lower() in rv:
            out[j] = Tok("SYM", out[j].val.upper(), out[j].src, out[j].text)
    if rv:
        for k, t in enumerate(out):
            if _plain_letter(t) and t.val in rv and k not in explicit and k + 1 < n and out[k + 1].kind == "POST" and \
                    isinstance(out[k + 1].val, tuple) and out[k + 1].val == ("acc", "\\overline"):
                out[k] = Tok("SYM", t.val.upper(), t.src, t.text)
    # Greek: a region ('the integral over omega', 'over partial omega', 'Psi maps omega sub one to ...') is a
    # capital Omega; 'Lambda equals diagonal of ...' is a matrix
    groles: set[str] = set()
    maps = False
    for k, t in enumerate(out):
        if t.kind == "MAPS":
            maps = True
        if not (t.kind == "SYM" and isinstance(t.val, str) and t.val in ("\\omega", "\\gamma", "\\lambda", "\\sigma")) \
                or k in explicit:
            continue
        p1 = out[k - 1] if k > 0 else None
        p2 = out[k - 2] if k > 1 else None
        p3 = out[k - 3] if k > 2 else None
        region = t.val in ("\\omega", "\\gamma") and (
            (p1 is not None and p1.kind == "BIN" and p1.val == "over" and p2 is not None and p2.kind == "PRE" and p2.val == "int")
            or (p1 is not None and p1.kind == "PRE" and p1.val == "partial" and p2 is not None and p2.kind == "BIN"
                and p2.val == "over" and p3 is not None and p3.kind == "PRE" and p3.val == "int")
            or (maps and p1 is not None and p1.kind in ("MAPS", "TO")))
        matrix = k == 0 and n > 2 and out[1].kind == "REL" and out[1].val == "=" and out[2].kind == "FN" and \
            isinstance(out[2].val, tuple) and out[2].val[0] == "\\operatorname{diag}"
        if region or matrix:
            groles.add(t.val)
    if groles:
        for k, t in enumerate(out):
            if t.kind == "SYM" and t.val in groles and k not in explicit:
                out[k] = Tok("SYM", "\\" + t.val[1:].capitalize(), t.src, t.text)
    # 'A equals the two by two matrix A B C D'
    if n >= 4 and _plain_letter(out[0]) and out[1].kind == "REL" and out[1].val == "=" and out[2].kind == "PRE" and \
            isinstance(out[2].val, tuple) and out[2].val[0] == "matrix":
        ent = out[3:]
        if ent and all(_plain_letter(e) for e in ent) and any(e.val == out[0].val for e in ent):
            out[3:] = [Tok("SYM", e.val.lower(), e.src, e.text) if (3 + i) not in explicit else e
                       for i, e in enumerate(ent)]
    return out


def math_structures(toks: list[Tok], heard_case: bool = True) -> list[Tok]:
    """Math mode only: spoken structures that describe a formula rather than read it out.
      'lowercase sigma' -> sigma; 'one fourth of x' -> 1/4 x; 'ten to the twenty third' -> 10^23;
      'dot over theta', 'hat on H' -> accents; 'unit vector along z' -> z hat; 'the x component of p' -> p_x;
      'the function t cubed', 'the scalar field phi' -> the letter; 'acting on' -> juxtaposition;
      'the set containing 0 and 7', 'with elements' -> set literal; matrices spoken by rows; column / row
      vectors 'with entries'; 'diagonal matrix'; 'two by two zero matrix'; 'neither P nor Q';
      'from a to b integrate ...' -> the operator first."""
    toks = _role_case(toks, heard_case)
    out: list[Tok] = []
    has_mat = any(t.kind == "PRE" and (t.val in ("matrix", "det_rows", "det", "colvec") or isinstance(t.val, tuple))
                  for t in toks)
    k = 0
    n = len(toks)
    has_op = any(t.kind in ("REL", "BIN") for t in toks)

    def nxt(j: int) -> Tok | None:
        return toks[j] if j < n else None

    while k < n:
        t = toks[k]
        a, b = nxt(k + 1), nxt(k + 2)
        # 'take two derivatives of h': a counted derivative
        if t.kind == "NUM" and t.val.isdigit() and a is not None and a.kind == "WORD" and a.text == "derivatives" and \
                b is not None and b.kind == "OF":
            out.append(Tok("PRE", ("derivn", int(t.val)), t.src + a.src + b.src, t.text + " derivatives of"))
            k += 3
            continue
        # 'ten to the negative twenty second meters': the ordinal was read as a unit
        if t.kind == "NUM" and t.val in ("20", "30", "40", "50", "60", "70", "80", "90") and a is not None and \
                a.kind == "UNIT" and a.text.split()[0].lower() in _ONES_ORD and len(a.text.split()) > 1 and \
                out and (out[-1].kind == "TOTHE" or (out[-1].kind == "BIN" and len(out) > 1 and out[-2].kind == "TOTHE")):
            rest = a.text.split()[1:]
            body, j = _match_units(rest, 0)
            if body is not None and j == len(rest):
                out.append(Tok("NUM", str(int(t.val) + _ONES_ORD[a.text.split()[0].lower()]), t.src, t.text))
                out.append(Tok("UNIT", _render_unit(body), a.src, " ".join(rest)))
                k += 2
                continue
        # 'F equals ma', 'pV equals nrt': an unknown short word beside an operator is letters said together
        if t.kind == "WORD" and t.text.isalpha() and 2 <= len(t.text) <= 3 and t.text.lower() not in _WORDS_KEEP and \
                t.text.lower() not in L.PREDICATES and not (out and out[-1].kind in ("SUB", "SUP")) and \
                ((out and out[-1].kind in ("REL", "BIN")) or (a is not None and a.kind in ("REL", "BIN"))):
            for ch in t.text:
                out.append(Tok("SYM", ch, t.src, t.text))
            k += 1
            continue
        # lowercase / small letter
        if t.kind == "WORD" and t.text.lower() in ("lowercase", "lower case", "small") and a is not None and a.kind == "SYM":
            v = a.val
            if v.startswith("\\") and len(v) > 2 and v[1].isupper():
                v = "\\" + v[1].lower() + v[2:]
            elif len(v) == 1:
                v = v.lower()
            out.append(Tok("SYM", v, t.src + a.src, t.text + " " + a.text))
            k += 2
            continue
        # one fourth / three fifths
        if t.kind == "ORD" and out and out[-1].kind == "NUM" and str(t.val).isdigit() and int(t.val) > 2:
            out.append(Tok("FRAC", t.val, t.src, t.text))
            k += 1
            continue
        if t.kind == "OF" and out and out[-1].kind == "FRAC":
            k += 1  # "one third of x": a fraction of something is a product
            while k < n and toks[k].kind == "FILL" and toks[k].text in ("the", "a"):
                k += 1
            continue
        # ten to the twenty third / twenty second / minus twenty first
        if t.kind == "NUM" and t.val in ("20", "30", "40", "50", "60", "70", "80", "90") and a is not None and \
                a.text.lower() in _ONES_ORD and out and (out[-1].kind == "TOTHE" or
                                                          (out[-1].kind == "BIN" and len(out) > 1 and out[-2].kind == "TOTHE")):
            out.append(Tok("NUM", str(int(t.val) + _ONES_ORD[a.text.lower()]), t.src + a.src, t.text + " " + a.text))
            k += 2
            # 'ten to the negative twenty fifth joules': the unit after the exponent
            ws_after = []
            j = k
            while j < n and toks[j].kind == "WORD" and len(ws_after) < 4:
                ws_after.extend(toks[j].text.lower().split())
                j += 1
            if ws_after:
                body, used = _match_units(ws_after, 0)
                if body is not None and used == len(ws_after):
                    out.append(Tok("UNIT", _render_unit(body), tuple(s for x in toks[k:j] for s in x.src),
                                   " ".join(ws_after)))
                    k = j
            continue
        # accent spoken before its letter: 'dot over theta', 'double dot over x', 'hat on H'
        if a is not None and b is not None and b.kind == "SYM" and \
                (not out or out[-1].kind in ("BIN", "REL", "LP", "COMMA", "AND", "IS", "FILL")) and \
                ((t.kind == "POST" and isinstance(t.val, tuple) and t.val[0] == "acc") or (t.kind == "BIN" and t.val == "dot")) and \
                ((a.kind == "BIN" and a.val == "over") or (a.kind == "WORD" and a.text in ("on", "over", "above"))):
            acc = t.val if t.kind == "POST" else ("acc", r"\dot")
            out.append(b)
            out.append(Tok("POST", acc, t.src + a.src, t.text + " " + a.text))
            k += 3
            continue
        # unit vector along z / in the (positive) x direction
        if t.kind == "WORD" and t.text == "unit" and a is not None and a.kind == "POST" and a.val == ("acc", r"\vec"):
            j = k + 2
            if j < n and (toks[j].text in ("along", "in", "in the", "pointing along", "pointing in") or toks[j].kind == "REL"):
                j += 1
                while j < n and (toks[j].kind == "FILL" or toks[j].text in ("positive", "the positive")):
                    j += 1
                if j < n and toks[j].kind == "SYM" and len(toks[j].val) == 1:
                    s = toks[j]
                    j += 1
                    if j < n and toks[j].text in ("direction", "axis"):
                        j += 1
                    out.append(s)
                    out.append(Tok("POST", ("acc", r"\hat"), t.src, "unit vector"))
                    k = j
                    continue
        # the x component of (vector) p -> p_x
        if t.kind == "SYM" and len(t.val) == 1 and a is not None and a.kind == "WORD" and \
                a.text in ("component", "components", "coordinate") and b is not None and b.kind == "OF":
            j = k + 3
            while j < n and toks[j].kind == "FILL":
                j += 1
            pre = []
            if j < n and toks[j].kind == "PRE" and toks[j].val == "vec":
                pre = [toks[j]]
                j += 1
            if j < n and toks[j].kind == "SYM":
                out += pre + [toks[j], Tok("SUB", "", a.src, a.text), t]
                k = j + 1
                continue
        # physics quantities by name: 'the sum of the forces equals mass times acceleration' -> sum F = m a;
        # 'mass M times length L' -> M L (a named letter wins)
        if t.kind == "WORD" and t.text.lower() in _PHYS and has_op:
            if a is not None and a.kind == "SYM" and len(a.val) == 1:
                out.append(Tok("FILL", "", t.src, t.text))
                k += 1
                continue
            prev_ok = not out or out[-1].kind in ("REL", "BIN", "PRE", "FILL", "LP", "OF", "COMMA")
            next_ok = a is None or a.kind in ("REL", "BIN", "RP", "COMMA", "POST", "END", "TOTHE")
            if prev_ok and next_ok:
                out.append(Tok("SYM", _PHYS[t.text.lower()], t.src, t.text))
                k += 1
                continue
        # describing nouns before the thing they describe: 'the function t cubed', 'the scalar field phi'
        if t.kind == "WORD" and t.text in _APPOS and a is not None and \
                (a.kind in ("SYM", "NUM") or (a.kind == "PRE" and a.val == "vec") or (a.kind == "WORD" and a.text in _APPOS)):
            out.append(Tok("FILL", "", t.src, t.text))
            k += 1
            continue
        if t.kind == "WORD" and t.text in ("acting", "acts", "operating") and a is not None and a.text == "on":
            out.append(Tok("FILL", "", t.src + a.src, t.text + " on"))
            k += 2
            continue
        if t.kind == "FILL" and t.text == "a" and out and out[-1].kind == "ROW":
            out.append(Tok("SYM", "a", t.src, "a"))  # "first row a b": the letter a, not the article
            k += 1
            continue
        if t.kind == "WORD" and t.text in ("acting on", "acts on", "operating on") or \
                (t.kind == "APPLY" and out and out[-1].kind in ("SYM", "POST") and
                 (out[-1].val in (r"\nabla",) or (out[-1].kind == "POST" and out[-1].val[0] == "acc"))):
            out.append(Tok("FILL", "", t.src, t.text))
            k += 1
            continue
        # set literals
        if ((t.kind == "WORD" and t.text == "set") or (t.kind == "PRE" and t.val == "singleton")) and a is not None:
            j = k + 1
            if toks[j].kind == "WITH":
                j += 1
            if j < n and toks[j].kind == "WORD" and toks[j].text in ("containing", "elements", "of elements",
                                                                       "consisting of", "whose elements are"):
                out.append(Tok("PRE", "setlist", t.src + toks[j].src, t.text + " " + toks[j].text))
                k = j + 1
                continue
        # vectors with entries
        if (_is_row(t) and a is not None and a.kind == "POST" and a.val == ("acc", r"\vec")) or \
                (t.kind == "PRE" and t.val == "colvec"):
            j = k + (2 if t.kind == "SYM" else 1)
            if j < n and toks[j].kind == "WITH":
                j += 1
            if j < n and toks[j].kind == "WORD" and toks[j].text in ("entries", "components", "elements", "coordinates"):
                kind = "rowvec_e" if t.kind == "SYM" else "colvec_e"
                out.append(Tok("PRE", kind, t.src, t.text))
                k = j + 1
                continue
        # diagonal matrix (with diagonal entries)
        if t.kind == "WORD" and t.text == "diagonal" and a is not None and a.kind == "PRE" and a.val == "matrix":
            j = k + 2
            while j < n and (toks[j].kind == "WITH" or (toks[j].kind == "WORD" and toks[j].text in ("diagonal", "entries", "elements"))):
                j += 1
            out.append(Tok("PRE", "diagmat", t.src + a.src, "diagonal matrix"))
            k = j
            continue
        if t.kind == "PRE" and t.val == "matrix" and k + 1 < n and toks[k + 1].kind == "WITH" and \
                k + 2 < n and toks[k + 2].kind == "WORD" and toks[k + 2].text == "diagonal":
            out.append(Tok("PRE", "diagmat", t.src, t.text))  # "matrix with diagonal entries 1 and 2 and ..."
            j = k + 1
            while j < n and (toks[j].kind == "WITH" or (toks[j].kind == "WORD" and toks[j].text in ("diagonal", "entries", "elements"))):
                j += 1
            k = j
            continue
        # zero matrix: 'the two by two zero matrix', 'the zero matrix'
        if t.kind == "NUM" and t.val == "0" and a is not None and a.kind == "PRE" and a.val == "matrix":
            size = 2
            if len(out) >= 3 and out[-1].kind == "NUM" and out[-2].kind == "BIN" and out[-2].text == "by" and out[-3].kind == "NUM":
                size = int(out[-1].val) if out[-1].val.isdigit() else 2
                out = out[:-3]
            out.append(Tok("PRE", ("zeromat", size), t.src + a.src, "zero matrix"))
            k += 2
            continue
        # matrices spoken by rows
        if has_mat:
            if t.kind == "WORD" and t.text == "whose" and a is not None and (a.text in _ROW_ORD or _is_row(a)):
                out.append(Tok("FILL", "", t.src, t.text))  # "the matrix whose first row is a b"
                k += 1
                continue
            if t.kind == "WORD" and t.text in _ROW_ORD and a is not None and _is_row(a):
                out.append(Tok("ROW", "", t.src + a.src, t.text + " row"))
                k += 2
                if k < n and toks[k].kind in ("IS", "RELC") or (k < n and toks[k].kind == "REL" and toks[k].val == "="):
                    if toks[k].text.endswith(" a"):
                        out.append(Tok("SYM", "a", toks[k].src, "a"))  # "is a b": the letter a
                    k += 1
                continue
            if _is_row(t) and a is not None and a.kind in ("NUM", "ORD"):
                j = k + 2
                if j < n and toks[j].kind in ("IS", "RELC") or (j < n and toks[j].kind == "REL" and toks[j].val == "="):
                    j += 1
                out.append(Tok("ROW", "", t.src + a.src, "row " + a.text))
                k = j
                continue
            if t.kind == "WORD" and t.text in ("rows", "with rows"):
                out.append(Tok("ROWS", "", t.src, t.text))
                k += 1
                continue
            if t.kind == "WITH" and a is not None and (a.kind == "ROW" or (a.kind == "WORD" and a.text in _ROW_ORD | {"rows", "entries"})):
                k += 1
                continue
            if t.kind == "WORD" and t.text == "entries" and out and out[-1].kind == "PRE":
                k += 1
                continue
        # neither P nor Q -> not P and not Q
        if t.kind == "WORD" and t.text == "neither" and any(x.kind == "WORD" and x.text == "nor" for x in toks[k + 1:]):
            out.append(Tok("PRE", "not", t.src, "neither"))
            k += 1
            continue
        if t.kind == "WORD" and t.text == "nor" and any(x.text == "neither" for x in out):
            out.append(Tok("AND", "and", t.src, "nor"))
            out.append(Tok("PRE", "not", (), ""))
            k += 1
            continue
        out.append(t)
        k += 1
    # 'from minus one to one integrate t squared d t': the bounds were said before the operator
    if len(out) > 4 and out[0].kind == "FROM":
        for j in range(2, min(len(out), 12)):
            if out[j].kind in ("REL", "LOGIC", "COMMA"):
                break
            if out[j].kind == "PRE" and out[j].val in ("int", "sum", "prod") and any(x.kind == "TO" for x in out[1:j]):
                out = [out[j]] + out[:j] + out[j + 1:]
                break
    return out


_COND_OPERAND = {"SYM", "NUM", "BIN", "POST", "SUB", "LP", "RP", "UNIT", "FRAC"}


def _is_fact(t: Tok) -> bool:
    return t.kind == "POST" and isinstance(t.val, tuple) and t.val[0] == "fact"


def _factorial_denominator(toks: list[Tok]) -> list[Tok]:
    """'n factorial over k factorial times (n minus k) factorial': the binomial shape, the whole product is the
    denominator -> n!/(k!(n-k)!)."""
    k = 0
    while k + 5 < len(toks):
        if _is_fact(toks[k]) and toks[k + 1].kind == "BIN" and toks[k + 1].val == "over" and \
                toks[k + 2].kind in ("SYM", "NUM") and _is_fact(toks[k + 3]) and \
                toks[k + 4].kind == "BIN" and toks[k + 4].val == "times" and toks[k + 5].kind == "LP":
            depth, e = 0, k + 5
            while e < len(toks):
                if toks[e].kind == "LP":
                    depth += 1
                elif toks[e].kind == "RP":
                    depth -= 1
                    if depth == 0:
                        break
                e += 1
            if e + 1 < len(toks) and _is_fact(toks[e + 1]):
                o = toks[k + 4]
                toks = toks[:k + 2] + [Tok("LP", "(", o.src, o.text)] + toks[k + 2:k + 4] + toks[k + 5:e + 2] + \
                    [Tok("RP", ")", (), "")] + toks[e + 2:]
        k += 1
    return toks


def _probability_scope(toks: list[Tok]) -> list[Tok]:
    """'the probability of X equals k given Y equals one': the probability covers the relation and the
    condition, P(X=k | Y=1).  Without a relation before 'given' nothing changes (P(A | B) already works)."""
    k = 0
    while k < len(toks) - 3:
        t = toks[k]
        if t.kind == "FN" and isinstance(t.val, tuple) and t.val[0] == "P" and \
                (toks[k + 1].kind == "OF" or (toks[k + 1].kind == "FILL" and toks[k + 1].text == "that")):
            j = k + 2
            rel = given = None
            while j < len(toks) and toks[j].kind in _COND_OPERAND | {"REL"}:
                if toks[j].kind == "REL":
                    if rel is not None:
                        break
                    rel = j
                elif toks[j].kind == "BIN" and toks[j].val == "given":
                    given = j
                    break
                j += 1
            ineq = rel is not None and toks[rel].val in ("<", ">", r"\leq", r"\geq", r"\neq") and toks[k + 1].kind == "OF" and \
                not toks[rel].text.startswith("is ")  # "probability of B is greater than zero" is about P(B)
            if ineq and given is None:
                # "the probability of X greater than two": an inequality after 'probability of' is the event
                e = rel + 1
                while e < len(toks) and toks[e].kind in _COND_OPERAND and not (toks[e].kind == "BIN" and toks[e].val == "given"):
                    e += 1
                if e > rel + 1:
                    of = toks[k + 1]
                    toks = toks[:k + 1] + [Tok("LP", "(", of.src, of.text)] + toks[k + 2:e] + \
                        [Tok("RP", ")", (), "")] + toks[e:]
                    k = e
                    k += 1
                    continue
            if rel is not None and given is not None and rel > k + 2:
                e = given + 1
                seen_rel = False
                while e < len(toks) and (toks[e].kind in _COND_OPERAND or (toks[e].kind == "REL" and not seen_rel)):
                    if toks[e].kind == "REL":
                        seen_rel = True
                    if toks[e].kind == "BIN" and toks[e].val == "given":
                        break
                    e += 1
                if e > given + 1:
                    of = toks[k + 1]
                    toks = toks[:k + 1] + [Tok("LP", "(", of.src, of.text)] + toks[k + 2:e] + \
                        [Tok("RP", ")", (), "")] + toks[e:]
                    k = e
        k += 1
    return toks


def _holding_constant(toks: list[Tok]) -> list[Tok]:
    """'holding t constant', 'keeping V constant' -> at constant t; 'del f by del z' -> partials;
    'from negative a to positive a': 'positive' before a bound is a sign."""
    toks = _probability_scope(toks)
    toks = _factorial_denominator(toks)
    out: list[Tok] = []
    k = 0
    split_len = 0
    while k < len(toks):
        t = toks[k]
        if t.kind == "PRE" and t.val == "exists" and k + 2 < len(toks) and toks[k + 1].kind == "WORD" and \
                toks[k + 1].text in ("exactly", "precisely") and toks[k + 2].kind == "NUM" and toks[k + 2].val == "1":
            out.append(Tok("PRE", "exists1", t.src + toks[k + 1].src + toks[k + 2].src, t.text + " exactly one"))
            k += 3
            continue
        if t.kind == "PRE" and t.val == "partial" and k + 1 < len(toks) and toks[k + 1].kind == "TO" and \
                (k + 2 >= len(toks) or toks[k + 2].kind in ("OF", "REL", "BIN", "COMMA", "OVER")):
            out.append(t)
            out.append(Tok("SYM", r"\tau", toks[k + 1].src, "tau"))  # "partial to" = partial tau
            k += 2
            continue
        if t.kind == "WORD" and t.text in ("holding", "keeping", "with") and k + 2 < len(toks) and \
                toks[k + 1].kind == "SYM" and toks[k + 2].text in ("constant", "fixed"):
            out.append(Tok("ATCONST", "", t.src + toks[k + 2].src, t.text + " " + toks[k + 2].text))
            out.append(toks[k + 1])
            k += 3
            continue
        # 'the column matrix with first entry minus alpha and second entry beta': a column vector with entries
        if t.kind == "WORD" and t.text in ("column", "row") and k + 1 < len(toks) and toks[k + 1].kind == "PRE" and \
                toks[k + 1].val == "matrix" and k + 2 < len(toks) and toks[k + 2].kind == "WITH":
            out.append(Tok("PRE", "colvec" if t.text == "column" else "rowvec", t.src + toks[k + 1].src,
                           t.text + " matrix"))
            k += 2
            continue
        if t.kind == "WORD" and t.text in _ONES_ORD and k + 1 < len(toks) and toks[k + 1].kind == "PRE" and \
                toks[k + 1].val == "entry" and any(o.kind == "WITH" for o in out[-12:]) and \
                any(o.kind == "PRE" and o.val in ("colvec", "rowvec") for o in out):
            if not (out and out[-1].kind == "AND"):
                out.append(Tok("WORD", "entries", t.src + toks[k + 1].src, "entries"))
            else:
                out[-1] = Tok("AND", "and", out[-1].src + t.src + toks[k + 1].src, "and")
            k += 2
            continue
        # 'the matrix 0110', 'matrix 01 10': digits run together by the recogniser are the entries
        if t.kind == "NUM" and isinstance(t.val, str) and t.val.isdigit() and len(t.val) > 1 and \
                (t.val[0] == "0" or len(t.val) == 4 or len(t.val) == split_len) and \
                any(o.kind == "PRE" and (o.val == "matrix" or isinstance(o.val, tuple) and o.val[0] == "matrix")
                    for o in out[-6:]):
            for ch in t.val:
                out.append(Tok("NUM", ch, t.src, ch))
            split_len = len(t.val)
            k += 1
            continue
        # 'theta sub max': a word label as the subscript, not the max operator
        if t.kind == "FN" and isinstance(t.val, tuple) and t.val[0] in ("\\max", "\\min") and out and out[-1].kind == "SUB":
            out.append(Tok("SYM", "\\mathrm{" + t.val[0][1:] + "}", t.src, t.text))
            k += 1
            continue
        # 'd u over d t at t equals 2': a derivative evaluated at a point (same as 'the derivative of u ... at')
        if t.kind == "SYM" and t.val == "d" and k + 7 < len(toks) and toks[k + 1].kind == "SYM" and \
                toks[k + 2].kind == "BIN" and toks[k + 2].val in ("over", "by") and toks[k + 3].kind == "SYM" and \
                toks[k + 3].val == "d" and toks[k + 4].kind == "SYM" and toks[k + 5].kind == "AT" and \
                toks[k + 6].kind == "SYM" and toks[k + 6].val == toks[k + 4].val and toks[k + 7].kind == "REL" and \
                toks[k + 7].val == "=":
            out.append(Tok("PRE", "deriv", t.src + toks[k + 2].src + toks[k + 3].src, "d over d"))
            out.append(toks[k + 1])
            out.append(Tok("WRT", "", (), ""))
            out.append(toks[k + 4])
            k += 5
            continue
        # 'A and B have empty intersection', 'A and B are disjoint': the intersection is empty
        if t.kind == "SYM" and k + 3 < len(toks) and toks[k + 1].kind == "AND" and toks[k + 2].kind == "SYM":
            rest = [x for x in toks[k + 3:k + 7] if x.kind != "FILL"]
            words = " ".join(x.text.lower() if x.kind != "BIN" or x.val != "\\cap" else "intersection" for x in rest)
            empty = None
            for phrase, rel in (("have empty intersection", "="), ("have nonempty intersection", "\\neq"),
                                ("have non empty intersection", "\\neq"), ("are disjoint", "=")):
                if words.startswith(phrase) or words.replace("is ", "are ", 1).startswith(phrase):
                    empty = (phrase, rel)
                    break
            if empty is None and rest and rest[0].kind == "IS" and len(rest) > 1 and rest[1].text.lower() == "disjoint":
                empty = ("are disjoint", "=")
            if empty is not None:
                m = k + 3
                used = 0
                need = len(empty[0].split())
                while m < len(toks) and used < need:
                    if toks[m].kind != "FILL":
                        used += 1
                    m += 1
                src = tuple(i for x in toks[k + 3:m] for i in x.src)
                out.extend([t, Tok("BIN", "\\cap", toks[k + 1].src, "intersection"), toks[k + 2],
                            Tok("REL", empty[1], src, empty[0]), Tok("SYM", "\\emptyset", (), "empty set")])
                k = m
                continue
        # 'while w is fixed', 'where w is held constant': the variable held constant
        if t.kind == "WORD" and t.text in ("while", "where", "when") and k + 3 < len(toks) and \
                toks[k + 1].kind == "SYM" and toks[k + 2].kind == "IS" and \
                (toks[k + 3].text in ("fixed", "constant") or
                 (toks[k + 3].text == "held" and k + 4 < len(toks) and toks[k + 4].text in ("fixed", "constant"))) and \
                any(o.kind == "PRE" and "deriv" in str(o.val) or o.kind == "PRE" and o.val == "partial" for o in out):
            last = k + 4 if toks[k + 3].text == "held" else k + 3
            out.append(Tok("ATCONST", "", t.src + toks[k + 2].src + toks[last].src, "while is fixed"))
            out.append(toks[k + 1])
            k = last + 1
            continue
        # 'partial by partial z of f': the operator, then what it acts on
        if t.kind == "PRE" and t.val == "partial" and k + 4 < len(toks) and toks[k + 1].kind == "BIN" and \
                toks[k + 1].val == "over" and toks[k + 2].kind == "PRE" and toks[k + 2].val == "partial" and \
                toks[k + 3].kind == "SYM" and toks[k + 4].kind == "OF":
            out.append(Tok("PRE", "pddx", t.src + toks[k + 1].src + toks[k + 2].src, "partial by partial"))
            out.append(toks[k + 3])
            k += 4
            continue
        # 'the integral of x over the interval from 0 to 1': the interval gives the bounds
        if t.kind == "BIN" and t.val == "over" and k + 2 < len(toks) and toks[k + 1].kind == "PRE" and \
                toks[k + 1].val == "interval" and toks[k + 2].kind == "FROM" and \
                any(o.kind == "PRE" and o.val == "int" for o in out):
            k += 2
            continue
        # 'the limit from below as r tends to 1 of ...': the side goes with the target
        if t.kind == "PRE" and t.val == "lim" and k + 3 < len(toks) and toks[k + 1].kind == "FROM" and \
                toks[k + 2].kind == "WORD" and toks[k + 2].text in ("below", "above", "left", "right") and \
                toks[k + 3].kind == "AS":
            j = k + 3
            while j < len(toks) and toks[j].kind != "OF":
                j += 1
            if j < len(toks):
                out.append(t)
                out.extend(toks[k + 3:j])
                out.extend(toks[k + 1:k + 3])
                k = j
                continue
        # "psi prime at zero": the value of the derived function at a point
        if t.kind == "AT" and out and k + 1 < len(toks) and toks[k + 1].kind in ("NUM", "SYM") and \
                (k + 2 >= len(toks) or toks[k + 2].kind in ("COMMA", "END") or
                 toks[k + 2].kind == "REL" and toks[k + 1].kind == "NUM") and \
                (out[-1].kind == "POST" and isinstance(out[-1].val, tuple) and out[-1].val[0] == "prime" or
                 len(out) > 1 and out[-1].kind == "COMMA" and out[-2].kind == "POST" and
                 isinstance(out[-2].val, tuple) and out[-2].val[0] == "prime"):
            if out[-1].kind == "COMMA":
                out.pop()
            out.append(Tok("LP", "(", t.src, "at"))
            out.append(toks[k + 1])
            out.append(Tok("RP", ")", (), ""))
            k += 2
            continue
        # 'M L per T squared': between two math terms 'per' divides
        if t.kind == "PER" and out and out[-1].kind in ("SYM", "NUM", "RP", "POST") and k + 1 < len(toks) and \
                toks[k + 1].kind in ("SYM", "NUM", "LP"):
            out.append(Tok("BIN", "over", t.src, t.text))
            k += 1
            continue
        if t.kind == "COMMA" and k + 1 < len(toks) and toks[k + 1].kind in ("ALLPOW", "ALLTOTHE", "ALLTIMES", "THENOP"):
            k += 1  # "a plus b, all squared", "one over x, then add one": the pause marks the whole so far
            continue
        m = k + 1
        while m < len(toks) and toks[m].kind == "FILL":
            m += 1
        if t.kind == "WORD" and t.text in ("take", "compute", "evaluate", "find", "calculate") and m < len(toks) and \
                (toks[m].kind in ("PRE", "FN") or (toks[m].kind == "NUM" and m + 1 < len(toks) and
                                                   toks[m + 1].text == "derivatives") or
                 (toks[m].kind == "SYM" and toks[m].val == "d" and m + 2 < len(toks) and toks[m + 2].kind == "BIN"
                  and toks[m + 2].val in ("over", "by"))) and not out:
            out.append(Tok("FILL", t.text, t.src, t.text))  # "take the sum of ...": the verb asks for the operator
            k += 1
            continue
        if t.kind == "WORD" and t.text == "positive" and out and out[-1].kind in ("TO", "FROM") and \
                k + 1 < len(toks) and toks[k + 1].kind in ("SYM", "NUM"):
            out.append(Tok("BIN", "+", t.src, t.text))
            k += 1
            continue
        out.append(t)
        k += 1
    dels = [j for j, t in enumerate(out) if t.kind == "SYM" and t.val == r"\nabla" and t.text == "del"]
    for j in dels:
        if any(out[m].kind == "BIN" and out[m].val == "over" for m in range(j + 1, min(j + 4, len(out)))) or \
                any(out[m].kind == "BIN" and out[m].val == "over" for m in range(max(0, j - 3), j)):
            if len(dels) >= 2:
                out[j] = Tok("PRE", "partial", out[j].src, out[j].text)
    return out


def _word_subscripts(toks: list[Tok]) -> list[Tok]:
    """'temperature subscript ambient': a word with a subscript is an upright name."""
    for k, t in enumerate(toks):
        if t.kind == "WORD" and k + 1 < len(toks) and toks[k + 1].kind == "SUB" and t.text.isalpha() and len(t.text) > 1:
            toks[k] = Tok("SYM", r"\mathrm{" + t.text + "}", t.src, t.text)
    return toks


INDEX_LETTERS = ("n", "k", "i", "j")
# letters that are rarely a sequence with a spoken-together index: d (differential), e (Euler's e), the index
# letters themselves, and o
_NO_SEQ_BASE = set("deijknmo")
_DIGIT_WORDS = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "naught", "nought"}


def _plain(t: Tok | None) -> bool:
    return t is not None and t.kind == "SYM" and isinstance(t.val, str) and len(t.val) == 1 and t.text == t.val


def _juxtaposed_subscripts(toks: list[Tok]) -> list[Tok]:
    """'a n', 'u k', 'x i', 'a n plus one', 'x one': an index said right after a letter, without 'sub', is a
    subscript (a_n, u_k, x_i, a_{n+1}, x_1).  Only a plain small letter takes an index; the index is one of the
    index letters n k i j (or a digit word); the letter must not itself follow a letter or a subscript (so
    'two a c', 'k q', 'a x n' stay products), and 'x i y' keeps its product.  Differentials and e are never a
    base.  The parser then reads it exactly as if 'sub' had been said ('a sub n plus one' -> a_{n+1})."""
    out: list[Tok] = []
    n = len(toks)
    # a letter added or subtracted on its own somewhere ("y plus k") is a variable here, not an index
    operands = {toks[j + 1].val for j in range(n - 1) if toks[j].kind == "BIN" and toks[j].val in ("+", "-")
                and _plain(toks[j + 1])} | \
        {toks[j].val for j in range(n - 1) if _plain(toks[j]) and toks[j + 1].kind == "BIN" and toks[j + 1].val in ("+", "-")
         and (j == 0 or not _plain(toks[j - 1]))}
    k = 0
    while k < n:
        t = toks[k]
        out.append(t)
        nxt = toks[k + 1] if k + 1 < n else None
        prev = toks[k - 1] if k > 0 else None
        if _plain(t) and t.val.islower() and t.val not in _NO_SEQ_BASE and nxt is not None and \
                not (prev is not None and (prev.kind in ("SUB", "SUP", "TOTHE") or _plain(prev) or
                                           (prev.kind == "SYM" and prev.text == "d"))):
            after = toks[k + 2] if k + 2 < n else None
            idx_letter = _plain(nxt) and nxt.val in INDEX_LETTERS and nxt.val not in operands
            idx_digit = nxt.kind == "NUM" and (nxt.text.lower() in _DIGIT_WORDS or
                                               (len(nxt.text) == 1 and nxt.text.isdigit()))
            if idx_letter and _plain(after) and after.val not in INDEX_LETTERS:
                idx_letter = False  # "x i y": a product of three letters
            if idx_digit and after is not None and (after.kind in ("SYM", "NUM", "UNIT", "FN", "PRE", "LP") or
                                                    (after.kind == "POST" and after.val[0] == "acc")):
                idx_digit = False  # "x two y", "a two pi": a coefficient, not an index
            if idx_letter or idx_digit:
                out.append(Tok("SUB", "", (), ""))
        k += 1
    return out


def _quantity_pause_ops(toks: list[Tok]) -> list[Tok]:
    """'one over the quantity n minus one, times the sum ...': the pause closes the quantity and the operator
    after it acts on everything said before (like 'all times'), so the fraction is not extended."""
    out: list[Tok] = []
    open_q = False
    k = 0
    while k < len(toks):
        t = toks[k]
        if t.kind == "PRE" and t.val == "quantity":
            open_q = True
        elif t.kind == "END":
            open_q = False
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        if open_q and t.kind == "COMMA" and nxt is not None and nxt.kind == "BIN" and nxt.val in ("times", "+", "-"):
            out.append(t)  # the comma closes the quantity (parser.pre_quantity)
            out.append(Tok("ALLTIMES", "", nxt.src, nxt.text) if nxt.val == "times" else
                       Tok("THENOP", nxt.val, nxt.src, nxt.text))
            open_q = False
            k += 2
            continue
        out.append(t)
        k += 1
    return out


def _rebound_letter(toks: list[Tok]) -> list[Tok]:
    """'there exists n such that for all n greater than capital n ...': the small n is bound again by 'for all'
    and compared with a capital N, so the letter 'there exists' introduced is that capital N."""
    n = len(toks)
    for k in range(n - 1):
        if toks[k].kind == "PRE" and toks[k].val in ("exists", "exists1") and _plain(toks[k + 1]) and \
                toks[k + 1].val.islower():
            L = toks[k + 1].val
            later = toks[k + 2:]
            rebound = any(later[j].kind == "PRE" and later[j].val == "forall" and _plain(later[j + 1]) and
                          later[j + 1].val == L for j in range(len(later) - 1))
            capital = any(t.kind == "SYM" and t.val == L.upper() and t.text != t.val for t in later)
            if rebound and capital:
                toks[k + 1] = Tok("SYM", L.upper(), toks[k + 1].src, toks[k + 1].text)
    return toks


def _by_dimensions(toks: list[Tok]) -> list[Tok]:
    """'an n by n matrix', 'a two by three matrix': 'by' between two sizes is a times sign, not a fraction."""
    for k in range(1, len(toks) - 1):
        t = toks[k]
        if t.kind == "BIN" and t.val == "over" and t.text == "by" and toks[k - 1].kind in ("SYM", "NUM") and \
                toks[k + 1].kind in ("SYM", "NUM"):
            after = toks[k + 2] if k + 2 < len(toks) else None
            before = toks[k - 2] if k >= 2 else None
            sized = after is not None and ((after.kind == "PRE" and after.val in ("matrix", "identity")) or
                                           after.text.split()[0] in ("matrix", "matrices", "grid", "array", "table",
                                                                     "block", "identity", "system", "board"))
            if sized or (before is not None and before.kind == "FILL" and before.text in ("an", "a")):
                toks[k] = Tok("BIN", r"\times", t.src, t.text)
                if before is not None and before.kind == "SYM" and before.text == "a":
                    toks[k - 2] = Tok("FILL", "a", before.src, "a")  # "a two by three matrix": the article
    return toks


# ---------------------------------------------------------------- letter case from context (typed or lower-case)
_LA_WORDS = ("matrix", "matrices", "determinant", "transpose", "eigenvalue", "eigenvalues", "eigenvector",
             "eigenvectors", "invertible", "symmetric", "diagonalizable", "diagonalisable", "identity", "orthogonal",
             "nullity", "singular")
_MATRIX_LETTERS = set("abcdmpqs")
_FIELD_WORDS = ("field", "fields", "electric", "magnetic", "flux", "curl", "divergence", "maxwell", "gauss",
                "faraday", "ampere", "coulomb", "potential", "voltage", "charge", "charges", "electrostatic")


def context_case(toks: list[Tok]) -> tuple[list[Tok], list[str]]:
    """Small letters that the notation writes as capitals, decided from the whole utterance (used only when the
    speaker said no 'capital' and the text is not recogniser output, which casing.recase handles):

      * linear algebra (matrix, determinant, transpose, eigenvalue, inverse of a letter ...): a letter used as a
        matrix (after 'determinant of', 'eigenvalue of', 'the matrix', before 'transpose'/'inverse', 'let a be a
        ... matrix') is a capital everywhere in the utterance, and 'i' next to lambda or a matrix is the
        identity I;
      * a linear system 'x dot equals a x plus b u', 'y equals c x plus d u': the coefficient letters of x and
        u are the matrices A B C D.
    Every occurrence of the same letter gets the same case.  Returns (tokens, notes)."""
    words = " ".join(t.text for t in toks).lower().split()
    la = any(w in _LA_WORDS for w in words) or any(t.kind == "PRE" and t.val in ("det", "matrix", "inverse_of")
                                                   for t in toks) or \
        any(t.kind == "POST" and t.val in (("pow", "T"), ("pow", "-1")) for t in toks)
    caps: set[str] = set()
    n = len(toks)
    if any(w in ("rows", "row", "columns", "column", "entries", "entry") for w in words):
        la = False  # a matrix given by its entries: the letters are numbers
    if la:
        for k, t in enumerate(toks):
            if not (_plain(t) and t.val in _MATRIX_LETTERS):
                continue
            prev = toks[k - 1] if k > 0 else None
            prev2 = toks[k - 2] if k > 1 else None
            nxt = toks[k + 1] if k + 1 < n else None
            slot = False
            if prev is not None and prev.kind == "OF" and prev2 is not None and \
                    ((prev2.kind == "PRE" and prev2.val in ("det", "inverse_of")) or
                     (prev2.kind in ("FN",) and prev2.val[0] in (r"\det", r"\operatorname{tr}", r"\operatorname{rank}")) or
                     prev2.text.split()[-1] in ("eigenvalue", "eigenvalues", "eigenvector", "eigenvectors")):
                slot = True
            if prev is not None and (prev.kind == "PRE" and (prev.val in ("det", "inverse_of", "matrix") or
                                                             (isinstance(prev.val, tuple) and prev.val[0] == "matrix")) or
                                     prev.text.split()[-1:] == ["matrix"]) and not _plain(nxt):
                slot = True  # "the matrix a" (but "the two by two matrix a b c d" lists entries)
            if nxt is not None and nxt.kind == "POST" and nxt.val in (("pow", "T"), ("pow", "-1")):
                slot = True
            if prev is not None and prev.text == "let" and any(w in ("matrix", "matrices") for w in words):
                slot = True
            if slot:
                caps.add(t.val)
        if caps:
            # the identity: 'lambda i', 'a minus i', 'i minus a'
            for k, t in enumerate(toks):
                if _plain(t) and t.val == "i":
                    prev = toks[k - 1] if k > 0 else None
                    nxt = toks[k + 1] if k + 1 < n else None
                    if prev is not None and prev.kind in ("SUB", "SUP", "OF", "FROM"):
                        continue
                    if (prev is not None and prev.kind == "SYM" and prev.val.startswith("\\") and prev.val[1:].isalpha()) \
                            or (prev is not None and prev.kind == "NUM") or \
                            (prev is not None and prev.kind == "BIN" and k >= 2 and _plain(toks[k - 2]) and toks[k - 2].val in caps) or \
                            (nxt is not None and nxt.kind == "BIN" and k + 2 < n and _plain(toks[k + 2]) and toks[k + 2].val in caps):
                        caps.add("i")
                        break
    # a linear system: coefficient letters of both x and u
    for k in range(n - 4):
        a, x, op, b, u = toks[k:k + 5]
        if _plain(a) and a.val in "abcd" and _plain(x) and x.val == "x" and op.kind == "BIN" and op.val in ("+", "-") \
                and _plain(b) and b.val in "abcd" and _plain(u) and u.val == "u":
            caps.update({a.val, b.val})
    # electromagnetism: the fields E and B and the potential V are capitals ('the curl of e', 'e equals k q over r
    # squared' next to field words); e before 'to the' stays Euler's e
    if any(w in _FIELD_WORDS for w in words) or any(t.kind == "PRE" and t.val in ("curl", "div") for t in toks):
        for k, t in enumerate(toks):
            nxt = toks[k + 1] if k + 1 < n else None
            prev = toks[k - 1] if k > 0 else None
            if not _plain(t) or (prev is not None and (prev.kind in ("SUB", "SUP") or
                                                       (prev.kind == "PRE" and prev.val == "vec"))):
                continue  # "vector b" typed small keeps its case
            if t.val == "e" and not (nxt is not None and nxt.kind in ("TOTHE", "POST")):
                caps.add("e")
            elif t.val == "b" and (any(x.kind == "PRE" and x.val in ("curl", "div") for x in toks) or
                                   (prev is not None and prev.text.split()[-1:] in (["field"], ["magnetic"]))):
                caps.add("b")
            elif t.val == "v" and any(w in ("potential", "voltage", "potentials") for w in words):
                caps.add("v")
    # probability written with a small p: 'p of a given b' is P(A | B), the events are capitals
    prob_notes: list[str] = []
    if any(t.kind == "BIN" and t.val == "given" for t in toks):
        toks = list(toks)
        for k in range(n - 1):
            if _plain(toks[k]) and toks[k].val == "p" and toks[k + 1].kind == "OF":
                toks[k] = Tok("FN", ("P", "paren"), toks[k].src, toks[k].text)
                j = k + 2
                while j < n and (_plain(toks[j]) or toks[j].kind in ("AND", "FILL") or
                                 (toks[j].kind == "BIN" and toks[j].val == "given")):
                    if _plain(toks[j]) and toks[j].val.islower():
                        caps.add(toks[j].val)
                    j += 1
                prob_notes = ["'p of ... given ...' read as a probability with events in capitals"]
    if not caps:
        return toks, prob_notes
    out = []
    for k, t in enumerate(toks):
        prev = toks[k - 1] if k > 0 else None
        if _plain(t) and t.val in caps and not (prev is not None and prev.kind == "SUB"):
            out.append(Tok("SYM", t.val.upper(), t.src, t.text))
        else:
            out.append(t)
    return out, prob_notes + ["letter case from context (" + ", ".join(sorted(c.upper() for c in caps)) +
                              " written as capitals)"]


def _blackboard(toks: list[Tok]) -> list[Tok]:
    """'x in R', 'from R to R', 'maps R to R': a bare capital R/N/Z/Q names the number set."""
    sets = {"R": r"\mathbb{R}", "N": r"\mathbb{N}", "Z": r"\mathbb{Z}", "Q": r"\mathbb{Q}"}
    for k, t in enumerate(toks):
        if t.kind == "SYM" and t.text in sets and k > 0:
            prev = toks[k - 1]
            if (prev.kind == "REL" and prev.val in (r"\in", r"\notin", r"\subseteq")) or prev.kind in ("FROM", "TO", "MAPS"):
                toks[k] = Tok("SYM", sets[t.text], t.src, t.text)
    return toks


def _accent_style(toks: list[Tok]) -> list[Tok]:
    """'vector F' or 'F vector'?  A speaker keeps one order in an utterance; the unambiguous uses decide
    the ambiguous ones ('m vector a': after 'vector F equals' it means m times vector a)."""
    for acc in (r"\vec", r"\hat"):
        idx = [k for k, t in enumerate(toks) if t.kind == "POST" and t.val == ("acc", acc)]
        if not idx:
            continue
        pre = post = 0
        for k in idx:
            prev = toks[k - 1] if k > 0 else None
            nxt = toks[k + 1] if k + 1 < len(toks) else None
            prev_atom = prev is not None and prev.kind in ("SYM", "NUM", "POST", "RP")
            next_atom = nxt is not None and nxt.kind == "SYM"
            if next_atom and not prev_atom:
                pre += 1
            elif prev_atom and not next_atom:
                post += 1
        for k in idx:
            prev = toks[k - 1] if k > 0 else None
            nxt = toks[k + 1] if k + 1 < len(toks) else None
            prev_atom = prev is not None and prev.kind in ("SYM", "NUM", "POST", "RP")
            next_atom = nxt is not None and nxt.kind == "SYM"
            if next_atom and (not prev_atom or pre > post or (prev is not None and prev.kind == "SYM" and prev.text == "d")):
                toks[k] = Tok("PRE", "vec" if acc == r"\vec" else "hat", toks[k].src, toks[k].text)
    return toks


_VERBS_AFTER_LETTER = {"has", "have", "was", "were", "will", "can", "must", "should", "satisfies", "maps", "sends",
                       "contains", "commutes", "converges", "diverges", "acts", "takes", "becomes", "remains"}


def _articles(toks: list[Tok]) -> list[Tok]:
    """'a' before ordinary words is an article; 'a half' -> 1/2 handled by FRAC1."""
    out: list[Tok] = []
    for k, t in enumerate(toks):
        nxt = toks[k + 1] if k + 1 < len(toks) else None
        nxt2 = toks[k + 2] if k + 2 < len(toks) else None
        if t.kind == "IS" and t.text == "is a" and ((_plain(nxt) and nxt2 is not None and
                                                    (nxt2.kind in ("BIN", "REL", "POST") or _plain(nxt2))) or
                                                   (nxt is not None and nxt.kind == "BIN" and nxt.val in ("+", "-") and
                                                    _plain(nxt2))):
            # "the determinant is a d minus b c": 'a' is the letter, not the article
            out.append(Tok("IS", t.val, t.src[:1], "is"))
            out.append(Tok("SYM", "a", t.src[1:], "a"))
            continue
        if t.kind == "SYM" and t.val == "a" and t.text == "a":
            if nxt is not None and nxt.kind == "WORD" and nxt.val in _VERBS_AFTER_LETTER:
                out.append(t)  # "a has rank three": the letter a, an article never comes before a verb
                continue
            if nxt is not None and nxt.kind in ("WORD", "FRAC") and not (nxt.kind == "WORD" and nxt.val in ("is",)):
                out.append(Tok("FILL", "a", t.src, "a"))
                continue
            if nxt is not None and nxt.kind == "PRE" and nxt.val in ("family", "matrix", "normal"):
                out.append(Tok("FILL", "a", t.src, "a"))
                continue
        out.append(t)
    return out
