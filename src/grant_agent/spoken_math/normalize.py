"""Stage 1: normalise the heard words.

Input: the raw text from the speech recogniser (any case, punctuation, digits or words).
Output: a list of ``Word`` objects, each remembering which heard word(s) it came from.

What happens here, in order:
  1. split into words; commas and mid-sentence full stops become "," words; symbols such as
     "+", "=", "/" become their spoken names; a final full stop is dropped.
  2. case: multi-letter words are lower-cased; single letters keep their case ("P", "x"), because
     in written math the case is the meaning.
  3. glued letters are split in math context: "ML" -> "M" "L", "dx" -> "d" "x"; and fused
     math words are split: "Niblasi" -> "nabla" "psi".
  4. homophones are repaired in math context: "new" -> "nu", "sigh" -> "psi", "the ta" -> "theta".
  5. number words become numbers: "two point five" -> 2.5, "one hundred and one" -> 101,
     "one point six oh two" -> 1.602.  Separate digits stay separate ("a sub one one" -> 1 1).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from . import lexicon as L


@dataclass
class Word:
    text: str                 # normalised form
    src: tuple = field(default_factory=tuple)   # indices of heard words it came from


UNITS_0_19 = {
    "zero": 0, "oh": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
    "fifteen": 15, "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fourty": 40, "fifty": 50, "sixty": 60,
        "seventy": 70, "eighty": 80, "ninety": 90}
SCALES = {"hundred": 100, "thousand": 1000, "million": 10 ** 6, "billion": 10 ** 9}
ORDINALS = {"fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8, "ninth": 9, "tenth": 10,
            "nth": "n", "third": 3, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14,
            "fifteenth": 15, "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19,
            "twentieth": 20, "thirtieth": 30, "hundredth": 100, "thousandth": 1000}

SYMBOL_WORDS = {"+": "plus", "=": "equals", "/": "over", "*": "times", "^": "to the", "<": "less than",
                ">": "greater than", "×": "times", "−": "minus", "±": "plus or minus", "≤": "less than or equal to",
                "≥": "greater than or equal to", "≠": "not equal to", "→": "tends to", "∞": "infinity",
                "π": "pi", "%": "percent"}

_MATH_WORDS: set | None = None


def math_words() -> set:
    """Every single word that appears in a math phrase of the lexicon (for context checks)."""
    global _MATH_WORDS
    if _MATH_WORDS is None:
        s = set(L.GREEK) | {"capital", "var", "squared", "cubed", "prime", "sub", "over", "plus", "minus",
                            "times", "equals", "integral", "sum", "partial", "nabla", "del", "hat", "dot",
                            "dagger", "ket", "bra", "vector", "naught", "derivative", "sqrt", "root",
                            "sine", "cosine", "tangent", "log", "ln", "bar", "infinity", "factorial",
                            "inverse", "transpose", "limit", "matrix", "determinant", "fraction"}
        for table in (L.FUNCTIONS, L.RELATIONS, L.BINARY, L.POSTFIX, L.PREFIX):
            for k in table:
                for ph in k.split("|"):
                    for w in ph.split():
                        if len(w) > 2:
                            s.add(w)
        s -= {"the", "of", "and", "is", "are", "with", "for", "that", "into", "after", "from",
              "than", "not", "less", "greater", "equal", "set", "value", "product", "line", "time",
              "rows", "columns", "entry", "some", "all", "every", "each", "any", "there", "exists",
              "such", "real", "numbers", "natural", "image", "rank", "mean", "family", "pair", "pairs",
              "ordered", "power", "square", "norm", "length", "magnitude", "cross", "circle", "mod",
              "sign", "curl", "div", "grad", "trace", "span", "normal", "quantity", "bracket",
              "contains", "becomes", "gets", "without", "given", "almost", "surely", "compared",
              "negligible", "much", "proportional", "about", "roughly", "approximately", "member",
              "element", "independent", "perpendicular", "parallel", "orthogonal", "similar",
              "included", "contained", "subset", "maps", "mapped", "sent", "tends", "goes",
              "approaches", "converges", "distribution", "probability", "expectation", "expected",
              "variance", "covariance", "union", "intersection", "direct", "interval", "open",
              "closed", "half", "identity", "indicator", "singleton", "boundary", "inner", "scalar",
              "column", "vector", "bold", "face", "boldface", "derivative", "series", "evaluated",
              "between", "divides", "isomorphic", "defined", "definition", "identical", "identically",
              "congruent", "equivalent", "asymptotic", "asymptotically", "behaves", "like", "varies",
              "first", "second", "time", "laplacian", "gradient", "divergence", "commutator",
              "anticommutator", "summation", "complement", "conjugate", "complex", "adjoint", "star",
              "arrow", "double", "triple", "enclosed", "surface", "contour", "loop", "around", "dash",
              "unioned", "intersected", "intersect", "inter", "cartesian", "tensor", "wedge", "exterior",
              "choose", "modulo", "convolved", "convolution", "conditioned", "multiplied", "divided",
              "composed", "compose", "composition", "unique", "exactly", "only", "cube"}
        _MATH_WORDS = s
    return _MATH_WORDS


def _split_raw(text: str) -> list[str]:
    text = text.replace("’", "'").replace("‘", "'")
    for sym, word in SYMBOL_WORDS.items():
        text = text.replace(sym, f" {word} ")
    # hyphen between words -> space (keep "h-bar" style handled by lexicon after split)
    text = re.sub(r"(?<=[A-Za-z])-(?=[A-Za-z])", " ", text)
    # standalone hyphen -> minus
    text = re.sub(r"(?:(?<=\s)|^)-(?=\s|\d)", " minus ", text)
    out: list[str] = []
    for raw in text.split():
        # peel leading punctuation
        while raw and raw[0] in "([{\"'":
            raw = raw[1:]
        trail: list[str] = []
        while raw and raw[-1] in ",.;:!?)]}\"":
            ch = raw[-1]
            raw = raw[:-1]
            if ch in ",;":
                trail.insert(0, ",")
            elif ch in ".!?":
                trail.insert(0, ".")
            elif ch == ":":
                trail.insert(0, ":")
        if raw.endswith("'s") or raw.endswith("'"):
            pass
        if raw:
            out.append(raw)
        out.extend(trail)
    # full stops: drop final ones, mid-sentence ones become commas
    while out and out[-1] in (".", ","):
        out.pop()
    return ["," if w == "." else w for w in out]


_OP_AFTER = {"plus", "times", "equals", "squared", "cubed", "over", "divided", "prime", "is", "to",
             "dot", "cross", "and", "or", "implies", "factorial", "transpose", "inverse", "hat", "bar"}
_OP_BEFORE = {"plus", "minus", "times", "equals", "over", "of", "the", "to", "by", "is", "and", "sub"}


_SLOT_PREV = {"from", "to", "plus", "minus", "equals", "times", "over", "by", "zero", "naught", "pi", "and"}
_SLOT_NEXT = {"", ",", "plus", "minus", "equals", "times", "over", "squared", "cubed", "sub", "hat", "vector",
              "dot", "cross", "prime", "of", "to"}


def _letter_slot(lw: str, prev: str, nxt: str, k: int) -> str | None:
    """Recogniser words standing where a letter must be: 'it' (a), 'be' (b), 'are' (r), sentence-initial
    'to' before 'vector'/'equals' (tau), 'nibbler'/'number dot' (nabla)."""
    if lw in ("it", "be", "are") and prev in _SLOT_PREV and nxt in _SLOT_NEXT and not (lw == "be" and prev == "to"
                                                                                       and nxt in ("", ",")):
        return {"it": "a", "be": "b", "are": "r"}[lw]
    if lw == "be" and prev == "to" and nxt == "of":
        return "b"  # "from a to be of"
    if lw == "to" and k == 0 and nxt in ("vector", "equals", "hat", "sub"):
        return "tau"
    if lw in ("nibbler", "nibla", "nebula", "nabler") or (lw == "number" and nxt in ("dot", "cross", "squared")
                                                         and prev in ("", "equals", "minus", "the")):
        return "nabla"
    return None


_NOT_LOGIC = {"equal", "equals", "in", "a", "an", "the", "be", "less", "greater", "belong", "belongs", "divide",
              "divides", "all", "only", "both", "every", "true", "false"}


def _naught_not(prev: str, nxt: str, nxt2: str) -> bool:
    """'mu not', 'omega not minus', 'I not cosine': the recogniser's 'not' for naught.
    'x in E not P of x' keeps the logical not (a predicate letter follows)."""
    if nxt == "equals" and prev.lower() in ("epsilon", "mu"):
        return True  # "epsilon not equals 8.85 ...": the constant epsilon naught
    if prev.lower() in ("epsilon", "mu") and nxt not in ("equal", "in", "belong", "belongs", "less", "greater",
                                                        "divide", "divides", "be", "the", "all", "only", "both"):
        return True  # "epsilon not A over d": epsilon naught
    if nxt in _NOT_LOGIC:
        return False
    if len(nxt) == 1 and nxt.isalpha() and nxt2 in ("of", "is", "holds", "and", "or"):
        return False
    return True


def _is_number_word(w: str) -> bool:
    return w in UNITS_0_19 or w in TENS or w in SCALES


def _parse_number(words: list[str], i: int) -> tuple[str | None, int]:
    """Parse a spoken number starting at words[i]; return (digits, next index) or (None, i)."""
    n = len(words)
    w = words[i]
    if re.fullmatch(r"\d+(\.\d+)?", w):
        val, j = w, i + 1
        if j + 1 < n and words[j] == "point" and re.fullmatch(r"\d+", words[j + 1]):
            return val + "." + words[j + 1], j + 2
        return val, j
    if w == "point" and i + 1 < n and (words[i + 1] in UNITS_0_19 and UNITS_0_19[words[i + 1]] < 10) and \
            not (i > 0 and words[i - 1].lower() in ("the", "a", "this", "that", "each", "every", "critical", "fixed")):
        # ('the point two three' is the noun point with coordinates; 'point two three' alone is 0.23)
        digits, j = "", i + 1
        while j < n and words[j] in UNITS_0_19 and UNITS_0_19[words[j]] < 10:
            digits += str(UNITS_0_19[words[j]])
            j += 1
        return "0." + digits, j
    if w == "oh" or not _is_number_word(w):
        return None, i
    if w in SCALES:
        return None, i
    total, current, j = 0, 0, i
    last = None  # kind of last word: 'unit', 'teen', 'tens', 'scale'
    while j < n:
        x = words[j]
        if x in UNITS_0_19 and x != "oh":
            v = UNITS_0_19[x]
            if last in ("unit", "teen"):
                break
            if last == "tens" and v >= 10:
                break
            current += v
            last = "teen" if v >= 10 else "unit"
            j += 1
        elif x in TENS:
            if last in ("unit", "teen", "tens"):
                break
            current += TENS[x]
            last = "tens"
            j += 1
        elif x in SCALES and last in ("unit", "teen", "tens") and j > i:
            scale = SCALES[x]
            if scale == 100:
                current *= 100
            else:
                total += current * scale
                current = 0
            last = "scale"
            j += 1
            if j + 1 < n and words[j] == "and" and (words[j + 1] in UNITS_0_19 or words[j + 1] in TENS):
                j += 1
        else:
            break
    value = str(total + current)
    if j + 1 < n and words[j] == "point" and words[j + 1] in UNITS_0_19 and UNITS_0_19[words[j + 1]] < 10:
        digits, k = "", j + 1
        while k < n and words[k] in UNITS_0_19 and UNITS_0_19[words[k]] < 10:
            digits += str(UNITS_0_19[words[k]])
            k += 1
        return value + "." + digits, k
    return value, j


def _glued_split(w: str) -> list[str] | None:
    """'ML' -> ['M','L'];  'dx' -> ['d','x'].  None when the word should stay whole."""
    if not w.isalpha() or len(w) < 2 or len(w) > 4:
        return None
    lw = w.lower()
    if lw in L.ENGLISH_SHORT or lw in L.GREEK or lw in L.UNIT_ABBREV:
        return None
    if w.isupper() and len(w) <= 3:
        return list(w)
    if len(w) == 2 and w.islower():
        return list(w)
    return None


def _fused_split(lw: str) -> list[str] | None:
    """'niblasi' -> ['nabla', 'psi'] when both halves are known math words (after homophones)."""
    if len(lw) < 5 or not lw.isalpha():
        return None
    known = math_words() | set(L.HOMOPHONES)
    for cut in range(2, len(lw) - 1):
        a, b = lw[:cut], lw[cut:]
        a2, b2 = L.HOMOPHONES.get(a, a), L.HOMOPHONES.get(b, b)
        if (a2 in known or a2 in L.GREEK) and (b2 in L.GREEK or b2 in known) and len(b) >= 2:
            if a2 in L.GREEK or a2 in ("nabla", "del", "partial", "integral", "sqrt") or b2 in L.GREEK:
                return [a2, b2]
    return None


# function names the recogniser breaks into other words, from a closed list
_FN_DAMAGE = [
    (("co", "sign"), "cosine"), (("co", "sine"), "cosine"), (("co", "sin"), "cosine"),
    (("course", "i", "know"), "cosine"), (("coarse", "i", "know"), "cosine"),
    (("tan", "gent"), "tangent"), (("lock",), "log"), (("locks",), "log"), (("cost",), "cosine"),
]
_TRIG = {"sine", "sin", "cosine", "cos", "tangent", "tan"}
_THETA_HEARD = {"set", "seta", "sata", "sita"}
_AFTER_THETA = {"", "equals", "plus", "minus", "times", "over", "d", "squared", "cubed", "and", "is", ".", "sine", "sin", "cosine", "cos", "tangent", "tan", "sign", "to"}
_MATH_BEFORE = {"equals", "plus", "minus", "times", "over", "of", "is", "than", "by", "the"}


def _repair_functions(words: list[Word], mode: str, is_mathy) -> list[Word]:
    """'co sign of x' -> cosine, 'course I know x' -> cosine, 'tan gent of x' -> tangent, 'lock of x' -> log, and
    'sine set' -> sine theta.  Only where a function argument follows ('of', a letter, a Greek letter or a number)
    and, in prose, only right after a math word, so 'of course I know' or 'lock the door' stay words."""
    low = [w.text.lower() for w in words]
    n = len(words)
    out: list[Word] = []
    k = 0
    while k < n:
        hit = None
        for pat, rep in _FN_DAMAGE:
            m = len(pat)
            if tuple(low[k:k + m]) != pat:
                continue
            nxt = low[k + m] if k + m < n else ""
            arg = nxt == "of" or (k + m < n and is_mathy(words[k + m].text) and nxt not in ("and", "is", "a", "i"))
            if not arg:
                continue
            prv = low[k - 1] if k > 0 else ""
            if prv in ("of", "the", "a", "an", "my", "your", "our", "this", "that") and pat[0] != "co":
                continue  # "of course I know x", "the lock of the door"
            if mode != "math" and not (prv in _MATH_BEFORE or (prv and is_mathy(words[k - 1].text))):
                continue
            hit = (m, rep)
            break
        if hit:
            m, rep = hit
            src = tuple(i for w in words[k:k + m] for i in w.src)
            out.append(Word(rep, src))
            k += m
            continue
        # "omega equals two P f", "one over four p epsilon naught": pi heard as the letter p
        if low[k] == "p" and mode == "math" and k > 0 and low[k - 1] in ("two", "2", "four", "4") and \
                (low[k + 1] if k + 1 < n else "") in ("f", "r", "over", "root", "epsilon", "times", "sqrt", "square", "",
                                                      "nu", "c", "g", "k", "i") and \
                not any(w in ("momentum", "probability") for w in low) and \
                not (low[k + 1:k + 2] == ["over"] and (low[k + 2] if k + 2 < n else "") not in ("omega", "lambda", "t", "k")):
            out.append(Word("pi", words[k].src))
            k += 1
            continue
        if low[k] == "pf" and mode == "math" and k > 0 and low[k - 1] in ("two", "2"):
            out.append(Word("pi", words[k].src))  # "two Pf": 2 pi f
            out.append(Word("f", words[k].src))
            k += 1
            continue
        # "sigma subix", "x suben", "g subnu": sub glued to its index
        m = re.fullmatch(r"(sub|super)(i?)([a-z]+)", low[k])
        if m and low[k] not in ("subset", "subsets", "super", "sub", "subject", "subspace", "superset", "subtract",
                                "subtracting", "submit", "subscript", "superscript", "supremum", "suppose"):
            rest = m.group(3)
            idx = rest if (len(rest) == 1 or rest in L.GREEK) else L.HOMOPHONES.get(rest) if rest in ("en", "ex", "em") else None
            if idx is None and m.group(2) and len(rest) == 1:
                idx = rest
            if idx is not None and len(idx) <= 8:
                out.append(Word(m.group(1), words[k].src))
                out.append(Word(idx, words[k].src))
                k += 1
                continue
        # "x equals our cosine theta": r cos theta after an operator ('the derivative of our cosine x' is arccos)
        if low[k] == "our" and k > 0 and low[k - 1] in ("equals", "plus", "minus", "times") and k + 1 < n and \
                low[k + 1] in ("cosine", "sine", "sign", "cos", "sin", "cross", "dot", "squared", "cubed", "hat", "vector"):
            out.append(Word("r", words[k].src))
            k += 1
            continue
        # "And choose k": n choose k
        if low[k] == "and" and k == 0 and n > 1 and low[1] == "choose":
            out.append(Word("n", words[k].src))
            k += 1
            continue
        # "partial square de u by partial t": 'squared' said as 'square de'
        if low[k] == "square" and k > 0 and low[k - 1] == "partial" and k + 1 < n and len(low[k + 1]) == 2 and \
                low[k + 1][0] == "d" and low[k + 1][1].isalpha() and low[k + 1] != "de":
            # "partial square du by partial t": partial squared u (the d is the end of 'squared')
            out.append(Word("squared", words[k].src))
            out.append(Word(words[k + 1].text[1], words[k + 1].src))
            k += 2
            continue
        if low[k] == "square" and k > 0 and low[k - 1] == "partial" and low[k + 1:k + 2] == ["d"] and k + 3 < n and \
                len(low[k + 2]) == 1 and low[k + 3] in ("by", "over"):
            out.append(Word("squared", words[k].src + words[k + 1].src))  # the same, after 'du' was split
            k += 2
            continue
        if low[k] == "square" and k + 1 < n and (low[k + 1] == "de" or low[k + 1:k + 3] == ["d", "e"]):
            m = 2 if low[k + 1] == "de" else 3
            src = tuple(i for w in words[k:k + m] for i in w.src)
            out.append(Word("squared", src))
            if k + m < n and low[k + m] == "vector":
                out.append(Word("E", words[k + m - 1].src))  # "del square de vector": del squared E vector
            k += m
            continue
        # "the square root of x squared plus y squared and root plus one": the recogniser's 'and' for 'end'
        if low[k] == "and" and k + 1 < n and low[k + 1] in ("root", "absolute", "quantity", "fraction", "norm") and \
                low[k + 1] in low[:k] and (k + 2 >= n or low[k + 1] != "absolute" or low[k + 2] == "value"):
            out.append(Word("end", words[k].src))
            k += 1
            continue
        # "X belongs to A O R X belongs to B": the word or, spelled out
        if words[k].text in ("O", "o") and k + 1 < n and words[k + 1].text in ("R", "r") and out and k + 2 < n and \
                len(words[k - 1].text) == 1 and len(words[k + 2].text) == 1:
            out.append(Word("or", words[k].src + words[k + 1].src))
            k += 2
            continue
        # "Rho I becomes alpha times row I": a row operation, the first 'row' heard as rho
        if low[k] == "rho" and k + 1 < n and len(low[k + 1]) == 1 and \
                any(low[j] == "row" and j + 1 < n and len(low[j + 1]) == 1 for j in range(k + 2, n)):
            out.append(Word("row", words[k].src))
            k += 1
            continue
        if mode != "math" and low[k] in ("de", "van", "von", "der", "du", "le", "la") and k + 1 < n and \
                len(words[k + 1].text) > 2 and words[k + 1].text[:1].isupper() and \
                low[k + 1] not in L.GREEK and not is_mathy(words[k + 1].text):
            out.append(Word("_" + low[k], words[k].src))  # "the de Broglie wavelength": part of a name
            k += 1
            continue
        if mode != "math" and low[k] == "hat" and k >= 2 and low[k - 1] == "a" and not is_mathy(words[k - 2].text) and \
                low[k - 2] not in _MATH_BEFORE and \
                low[k - 2] not in ("operator", "operators", "apply", "applying", "applied", "with", "and", "or") and \
                not (k + 1 < n and is_mathy(words[k + 1].text)) and \
                not (k + 2 < n and low[k + 1] == "on" and len(low[k + 2]) == 1):
            out.append(Word("_hat", words[k].src))  # "we chose a hat for the apparatus": the word, not an accent
            k += 1
            continue
        if low[k] == "time" and k >= 1 and k + 1 < n and len(low[k - 1]) == 1 and low[k - 1].isalpha() and \
                len(low[k + 1]) == 1 and low[k + 1].isalpha() and k >= 2 and \
                low[k - 2] in ("plus", "minus", "equals", "times", "over"):
            out.append(Word("times", words[k].src))  # "v naught plus a time t": a times t
            k += 1
            continue
        if low[k] in ("debt", "dett", "dat") and k + 1 < n and len(low[k + 1]) == 1 and low[k + 1].isalpha() and \
                (k + 2 >= n or low[k + 2] in ("is", "equals", "of", "times", "plus", "minus", "not", "does", ",", ".")):
            out.append(Word("det", words[k].src))  # "if and only if debt A is not equal to zero": det A
            k += 1
            continue
        if low[k] in ("g", "c", "q", "kai", "ki", "chi") and k + 4 < n and low[k + 1] == "sub" and \
                len(low[k + 2]) == 1 and low[k + 2].isalpha() and low[k + 3] == "of" and \
                low[k + 4] in ("lambda", "mu", "x", "t") and \
                any(w in ("determinant", "det", "product", "spectrum") for w in low[max(0, k - 14):k + 16]):
            # the characteristic polynomial shape: "G sub A of lambda equals determinant of lambda I minus A"
            out.append(Word("chi", words[k].src))
            out.append(words[k + 1])
            out.append(words[k + 2] if low[k] == "chi" else Word(low[k + 2].upper(), words[k + 2].src))
            k += 3
            continue
        if low[k] == "hour" and k >= 1 and low[k - 1] == "sub":
            out.append(Word("r", words[k].src))  # "m sub hour": m sub r r
            out.append(Word("r", words[k].src))
            k += 1
            continue
        if low[k] in ("five", "5", "fie", "fi", "fee") and k >= 1 and low[k - 1] == "capital":
            out.append(Word("phi", words[k].src))  # "capital five of t comma x": capital phi
            k += 1
            continue
        if low[k] == "by" and k >= 1 and low[k - 1] == "sub" and k + 1 < n and len(low[k + 1]) == 1 and \
                low[k + 1].isalpha() and (k + 2 >= n or low[k + 2] in ("times", "plus", "minus", "equals", "of", "b", ",")):
            out.append(Word("i", words[k].src))  # "A sub by K times B": A sub i k
            k += 1
            continue
        if low[k] == "hash" and k >= 1 and low[k - 1] == "partial":
            out.append(Word("H", words[k].src))  # "partial hash by partial p": the Hamiltonian
            k += 1
            continue
        if low[k] in ("two", "2") and k >= 2 and low[k - 2] == "from" and len(low[k - 1]) == 1 and \
                low[k - 1].isalpha() and k + 1 < n and (len(low[k + 1]) == 1 and low[k + 1].isalpha() or
                                                         low[k + 1] in ("be", "infinity")) and \
                any(w in ("integral", "integrate", "sum", "product") for w in low[max(0, k - 5):k]):
            out.append(Word("to", words[k].src))  # "the integral from a two b": from a to b
            k += 1
            continue
        if low[k] == "r" and k + 2 < n and low[k + 1] == "f" and k >= 1 and \
                low[k - 1] in ("plus", "minus", "equals") and \
                (len(low[k + 2]) == 1 and low[k + 2].isalpha() or low[k + 2] in ("times",)):
            out.append(Word("half", words[k].src))  # "x naught plus RF a t squared": one half
            k += 2
            continue
        if low[k] == "map" and k >= 1 and k + 2 < n and len(low[k - 1]) == 1 and low[k - 1].isalpha() and \
                len(low[k + 1]) == 1 and low[k + 1].isalpha() and low[k + 2] == "to":
            out.append(Word("maps", words[k].src))  # "F map E to F": f maps E to F
            k += 1
            continue
        if mode != "math" and k >= 1 and low[k - 1] in ("word", "words") and \
                k >= 2 and low[k - 2] in ("the", "a") and len(low[k]) > 1 and not low[k].isdigit():
            out.append(Word("_" + low[k], words[k].src))  # "the word partial appears": the word itself
            k += 1
            continue
        if mode != "math" and low[k] == "a" and k + 2 < n and low[k + 1] in ("dot", "bar", "hat", "tilde") and \
                low[k + 2] in ("above", "over", "on", "under", "below", "symbol", "accent") and \
                not (k + 3 < n and len(low[k + 3]) == 1 and low[k + 3] != "a"):
            out.append(Word("_a", words[k].src))  # "mentions a dot above a letter": the words
            out.append(Word("_" + low[k + 1], words[k + 1].src))
            k += 2
            continue
        if low[k] == "are" and len(out) >= 2 and len(out[-1].text) == 1 and out[-1].text.isalpha() and \
                out[-2].text.lower() in ("equals", "times", "plus", "minus", "over") and \
                (low[k + 1] if k + 1 < n else "") not in ("we", "you", "they", "there", "these", "those", "both", "all"):
            out.append(Word("R", words[k].src))  # "V equals I are": the letter r
            k += 1
            continue
        if low[k] in _THETA_HEARD and out and (out[-1].text.lower() in _TRIG or
                                               len(out) > 1 and out[-1].text.lower() in ("squared", "square") and
                                               out[-2].text.lower() in _TRIG) and \
                (low[k + 1] if k + 1 < n else "") in _AFTER_THETA:
            out.append(Word("theta", words[k].src))
            k += 1
            continue
        if low[k] == "e" and k + 2 < n and low[k + 1] in ("h", "hash") and low[k + 2] == "bar" and \
                (k == 0 or low[k - 1] in ("minus", "equals", "plus")) and \
                any(w in ("partial", "derivative", "d", "dt") for w in low[k + 3:k + 8]):
            out.append(Word("i", words[k].src))  # "E H bar partial psi by partial t": i h bar
            k += 1
            continue
        if low[k] == "force" and k >= 2 and low[k - 1] == "the" and low[k - 2] == "to" and \
                (k + 1 >= n or low[k + 1] in (".", ",", "plus", "minus", "equals", "times", "over")):
            out.append(Word("fourth", words[k].src))  # "sigma A T to the force": to the fourth
            k += 1
            continue
        if low[k] == "zeta" and out and out[-1].text.lower() in _TRIG and \
                ("theta" in low or any(w in ("n1", "n2", "refraction") for w in low) or
                 sum(1 for w in low if w == "zeta") > 1 and "n" in low):
            out.append(Word("theta", words[k].src))  # Snell's law: "n sub one sin zeta sub one": theta
            k += 1
            continue
        if low[k] == "l" and k + 2 < n and low[k + 1] == "n" and low[k + 2] in ("capital", "of") and k >= 1 and \
                low[k - 1] in ("b", "kb", "equals", "times", "minus", "plus"):
            out.append(Word("ln", words[k].src))  # "S equals KB L N capital omega": the natural log
            k += 2
            continue
        if low[k] in ("at", "eight", "8") and k >= 1 and low[k - 1] == "sigma" and k + 2 < n and \
                low[k + 1] == "to" and low[k + 2] == "the":
            out.append(Word("A", words[k].src))  # Stefan-Boltzmann: "P equals sigma at to the fourth"
            out.append(Word("T", words[k].src))
            k += 1
            continue
        out.append(words[k])
        k += 1
    return out


def normalize(text: str, mode: str = "math", case_noise: bool = False) -> list[Word]:
    raw = _split_raw(text)
    words: list[Word] = []
    for idx, w in enumerate(raw):
        words.append(Word(w, (idx,)))
    mw = math_words()

    def is_mathy(w: str) -> bool:
        lw = w.lower()
        return (lw in mw or lw in L.GREEK or (len(w) == 1 and w.isalpha() and w not in "aAI")
                or bool(re.fullmatch(r"\d+(\.\d+)?", w)) or lw in UNITS_0_19)

    def context_math(k: int) -> bool:
        if mode == "math":
            return True
        for j in range(max(0, k - 2), min(len(words), k + 3)):
            if j != k and is_mathy(words[j].text):
                return True
        return False

    words = _repair_functions(words, mode, is_mathy)

    # 2. case + 3. glued/fused splitting
    out: list[Word] = []
    for k, wd in enumerate(words):
        w = wd.text
        if case_noise and w == "l" and not (k > 0 and words[k - 1].text.lower() == "d"):
            out.append(Word("ell", wd.src))  # the recogniser writes the spoken "ell" as "l"
            continue
        if len(w) == 1 or not w.isalpha():
            out.append(Word(w if len(w) == 1 else w.lower(), wd.src))
            continue
        if case_noise and len(w) == 2 and w[0] in "dD" and w[1].lower() in "xyztsruvqpwk" and context_math(k):
            out.append(Word("d", wd.src))  # "dt", "DX": a differential heard as one word
            out.append(Word(w[1].lower() if w[1].islower() else w[1], wd.src))
            continue
        lw = w.lower()
        if not case_noise and lw in L.GREEK_CAPITAL and w[0].isupper() and not w.isupper() and \
                k > 0 and words[k - 1].text not in (".", "!", "?", ":") and words[k - 1].text.lower() not in ("capital", "var"):
            # (the first word is left alone even in typed text: recogniser output is not always detected as such,
            # and "Omega equals 2 pi f" from a recogniser means lower-case omega)
            # "the integral over Omega": a capitalised Greek name mid-sentence is the capital letter (the
            # first word is left alone: recognisers capitalise it whatever was said)
            out.append(Word("capital", wd.src))
            out.append(Word(lw, wd.src))
            continue
        if lw in ("row", "ro") and k + 1 < len(words) and len(words[k + 1].text) == 1 and words[k + 1].text.isalpha() and \
                (words[k + 1].text in "ijklmnpqrs" or
                 any(w.text.lower() in ("becomes", "swap", "swapped", "interchange", "exchange") for w in words)):
            # "row i becomes row i plus alpha row j": row operations R_i
            out.append(Word("R", wd.src))
            out.append(Word("sub", wd.src))
            words[k + 1] = Word(words[k + 1].text.lower(), words[k + 1].src)  # a row index is a small letter
            continue
        known = lw in mw or lw in L.GREEK or lw in L.HOMOPHONES or lw in L.UNIT_ABBREV or \
            (k > 0 and (words[k - 1].text.lower(), lw) in L.HOMOPHONE_PAIRS)
        if not known and context_math(k):
            g = _glued_split(w)
            if g and (mode == "math" or w.isupper()):
                for ch in g:
                    out.append(Word(ch, wd.src))
                continue
            f = _fused_split(lw)
            if f:
                for part in f:
                    out.append(Word(part, wd.src))
                continue
        out.append(Word(lw, wd.src))
    words = out

    # 3b. commas the recogniser inserts around operators ("Alpha, plus beta. Equals gamma.")
    #     ... except the pause that closes an open "the quantity" ("the quantity x two minus x one, squared")
    out = []
    open_quantity = False
    for k, wd in enumerate(words):
        lw = wd.text.lower()
        if lw == "quantity" and k > 0 and words[k - 1].text.lower() in ("the", "a"):
            open_quantity = True
        elif lw in ("end", "close") and k + 1 < len(words) and words[k + 1].text.lower() == "quantity":
            open_quantity = False
        if wd.text == ",":
            nxt = words[k + 1].text.lower() if k + 1 < len(words) else ""
            prv = out[-1].text.lower() if out else ""
            if open_quantity and prv not in _OP_BEFORE:
                open_quantity = False
                out.append(wd)
                continue
            if nxt in _OP_AFTER or prv in _OP_BEFORE:
                continue
        out.append(wd)
    words = out

    # 3c. mishearings that only make sense next to a letter: "omega not" / "omega night" = omega naught,
    #     "a at" = a hat
    out = []
    for k, wd in enumerate(words):
        lw = wd.text.lower()
        prev = words[k - 1].text if k > 0 else ""
        nxt = words[k + 1].text.lower() if k + 1 < len(words) else ""
        after_letter = (len(prev) == 1 and prev.isalpha()) or prev.lower() in L.GREEK or prev.lower() == "sub"
        rep = _letter_slot(lw, prev.lower(), nxt, k) if case_noise or mode == "math" else None
        if rep is not None and context_math(k):
            # a letter heard as a word in a letter's place: "from it to be", "epsilon zero are squared"
            out.append(Word(rep, wd.src))
            continue
        if after_letter and context_math(k):
            if lw == "knot" and nxt == "equal" and k + 2 < len(words) and words[k + 2].text.lower() == "to":
                out.append(Word("not", wd.src))  # "with a knot equal to zero": a not equal to zero
                continue
            if lw in ("night", "knot", "note", "nought", "naughty") or \
                    (lw == "not" and _naught_not(prev, nxt, words[k + 2].text.lower() if k + 2 < len(words) else "")):
                out.append(Word("naught", wd.src))
                continue
            if (lw == "at" and nxt in ("", ",", "dagger", "equals", "plus", "minus", "times", "squared", "is",
                                       "sub", "acting", "operator", "and", "ket", "kit", "cat", "psi")) or \
                    (lw == "had" and nxt in ("dagger", "ket", "kit", "cat", "psi", "si")):
                if nxt in ("psi", "si") and out and out[-1].text == "h":
                    out[-1] = Word("H", out[-1].src)  # "h hat psi": the Hamiltonian acting on psi
                out.append(Word("hat", wd.src))
                continue
        out.append(wd)
    words = out

    # 4. homophones (pairs first, then single words), only in math context
    out = []
    k = 0
    while k < len(words):
        w = words[k].text
        if k + 1 < len(words):
            pair = (w.lower(), words[k + 1].text.lower())
            if pair in L.HOMOPHONE_PAIRS and context_math(k):
                rep = L.HOMOPHONE_PAIRS[pair]
                src = words[k].src + words[k + 1].src
                for part in rep.split():
                    out.append(Word(part, src))
                k += 2
                continue
        if w == "new" and k + 1 < len(words) and words[k + 1].text.lower() in ("basis", "coordinates", "variable"):
            out.append(words[k])  # "the new basis E prime"
        elif w.lower() == "vectors" and k > 1 and len(words[k - 1].text) == 1 and \
                words[k - 2].text.lower() in ("dimension", "dim", "with", "of"):
            out.append(words[k])  # "a family with dimension E vectors": a count of vectors, not vector E
        elif mode == "auto" and w in L.HOMOPHONES and w in ("new", "row", "rows", "fee", "pie", "sigh", "toe", "tow", "mew", "car", "su", "cat", "bay", "day", "prim") and k > 0 and \
                words[k - 1].text.lower() in ("the", "a", "an", "my", "our", "this", "that", "each", "every", "last", "final"):
            out.append(words[k])  # prose: "keep the new one", "add a row" (a word after a determiner is a noun)
        elif w in L.HOMOPHONES and context_math(k):
            for part in L.HOMOPHONES[w].split():
                out.append(Word(part, words[k].src))
        elif w == "sign" and mode == "math":
            out.append(Word("sine", words[k].src))
        else:
            out.append(words[k])
        k += 1
    words = out

    # 5. numbers
    texts = [w.text for w in words]
    out = []
    k = 0
    while k < len(words):
        val, j = _parse_number(texts, k)
        if val is not None and j > k:
            src = tuple(s for w in words[k:j] for s in w.src)
            out.append(Word(val, src))
            k = j
            continue
        out.append(words[k])
        k += 1
    return out


def heard_text(text: str) -> str:
    """The words as heard, tidied (single spaces)."""
    return " ".join(text.split())
