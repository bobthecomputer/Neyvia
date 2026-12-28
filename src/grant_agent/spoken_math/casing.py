"""Letter case when the input's capitals carry no information.

A speech recogniser writes "X to the two." or "A Z squared plus B Z" with capitals that the speaker
never said: audio cannot tell x from X unless the speaker says "capital".  Typed text, on the
other hand, means what it writes.  So:

  1. `case_is_noise(text)` looks for recogniser fingerprints: a capitalised first word
     ("The integral ...", "Partial squared ..."), or sentence punctuation (a final full stop).
  2. When the case is noise, `recase(text)` decides each single letter's case from the notation
     conventions of the course and physics material: a small linear model over the letter, its
     neighbouring words and the other words of the sentence ("probability", "union", "matrix" ...).
     The weights live in casing_weights.py and are rebuilt with
         python -m grant_agent.spoken_math._train_casing <folder with cases_*.json>
     Every occurrence of the same letter in one sentence gets one case (summed evidence).
  3. A letter the speaker marked ("capital E", "big N", "lower case b") keeps the spoken case.

Typed text without fingerprints is left exactly as written.
"""
from __future__ import annotations

import re

from . import lexicon as L

_WORD_RE = re.compile(r"[A-Za-z]+|[,.]")
_MARKS = ("capital", "upper", "big", "lower", "small", "uppercase", "lowercase")


def case_is_noise(text: str) -> bool:
    t = text.strip()
    if not t:
        return False
    if re.search(r"[.!?]\s*$", t) or re.search(r"[.!?] +[A-Z]", t):
        return True
    first = t.split()[0]
    letters = re.sub(r"[^A-Za-z]", "", first)
    if len(letters) > 1 and first[0].isupper() and not letters.isupper() and letters.lower() not in L.GREEK:
        return True
    # recogniser glue: "DW", "Qt", "Q2", "equals1" (typed text spaces its letters)
    prev = ""
    for w in re.findall(r"[A-Za-z0-9]+", t):
        if re.fullmatch(r"[A-Za-z]+\d+|\d+[A-Za-z]+", w):
            return True
        # "F equals MA", "P equals MV": capital letters glued into a word, not a unit after a number
        if w.isalpha() and 2 <= len(w) <= 3 and w.isupper() and w not in _ALLCAPS_KEEP and \
                w.lower() not in L.GREEK and not (prev.isdigit() or prev in _NUMBER_WORDS):
            return True
        prev = w.lower()
        if len(w) == 2 and w.isalpha() and not w.islower() and w.lower() not in _GLUE_KEEP \
                and w.lower() not in L.GREEK and w.lower() not in L.UNIT_ABBREV:
            return True
    return False


def _is_letter(w: str) -> bool:
    return len(w) == 1 and w.isalpha()


def _nw(w: str) -> str:
    return "<L>" if _is_letter(w) else w.lower()


def features(words: list[str], i: int) -> list[str]:
    """Features of the single letter words[i] (shared by training and use)."""
    w = words
    lw = [x.lower() for x in w]
    l = lw[i]
    p1 = _nw(w[i - 1]) if i > 0 else "^"
    p2 = _nw(w[i - 2]) if i > 1 else "^"
    n1 = _nw(w[i + 1]) if i + 1 < len(w) else "$"
    n2 = _nw(w[i + 2]) if i + 2 < len(w) else "$"
    f = ["b", "l=" + l, "p1=" + p1, "n1=" + n1, "l,p1=" + l + p1, "l,n1=" + l + n1, "l,p2=" + l + p2,
         "l,n2=" + l + n2, "p1n1=" + p1 + "|" + n1, "l,p1n1=" + l + p1 + "|" + n1,
         "p2p1=" + p2 + "|" + p1, "n1n2=" + n1 + "|" + n2, "p2=" + p2, "n2=" + n2]
    for v in set(x for x in lw if len(x) > 2):
        f.append("l,v=" + l + v)
    for j, y in enumerate(w):
        if j != i and _is_letter(y):
            f.append("l,o=" + l + y.lower())
    if i == 0:
        f.append("first,l=" + l)
    return f


_A_NEXT = {"sub", "squared", "cubed", "plus", "minus", "equals", "times", "over", "hat", "prime", "dot", "bar",
           "is", "and", "to", "cross", "union", "intersection", "inverse", "transpose", "complement", "belongs",
           "of", "comma", ",", "n", "x", "y", "z", "b", "c", "d", "t", "squared", "such", "given", "set",
           "does", "maps", "tends", "implies", "if", "divides", "close", "row", "column"}
_A_PREV = {"from", "to", "plus", "minus", "equals", "times", "over", "of", "and", "at", "sub", "than", "in",
           "matrix", "transpose", "inverse", "determinant", "kernel", "image", "rank", "trace", "probability",
           "given", "complement", "union", "intersection", "belongs", "belong", "subset", "contains", "by"}


def _letter_a(words: list[str], i: int) -> bool:
    """Is this 'a' the letter rather than the article?  ('a sub x', 'from a to b', 'plus a')"""
    nxt = words[i + 1].lower() if i + 1 < len(words) else "$"
    prv = words[i - 1].lower() if i > 0 else "^"
    if nxt in ("$", ",", ".") or _is_letter(nxt):
        return True
    if nxt in _A_NEXT and nxt not in ("of", "is", "and", "to"):
        return True
    return prv in _A_PREV and (len(nxt) <= 2 or nxt in _A_NEXT)


def candidates(words: list[str]) -> list[int]:
    """Indexes of letters whose case the model decides (not the article 'a', not a marked letter)."""
    out = []
    for i, x in enumerate(words):
        if not _is_letter(x):
            continue
        if x in "aA" and not _letter_a(words, i):
            continue
        if i > 0 and words[i - 1].lower() in _MARKS:
            continue
        if x == "H" and i + 1 < len(words) and words[i + 1].lower() in ("hat", "had", "at"):
            continue  # "H hat": the Hamiltonian operator keeps its capital
        out.append(i)
    return out


_W: dict | None = None


def _weights() -> dict:
    global _W
    if _W is None:
        try:
            from .casing_weights import DATA
        except ImportError:  # no trained table: leave case alone
            DATA = ""
        table: dict = {}
        for line in DATA.splitlines():
            k, _, v = line.rpartition("\t")
            if k:
                table[k] = float(v)
        _W = table
    return _W


_GLUE_KEEP = {"of", "to", "in", "is", "it", "as", "at", "be", "by", "do", "go", "he", "if", "me", "my", "no",
              "on", "or", "so", "up", "us", "we", "an", "am", "oh", "ok", "hi", "ah", "eh", "uh", "um", "pi",
              "mu", "nu", "xi", "ln", "re", "im", "tr", "id", "the", "and", "for", "are", "not", "but", "all",
              "any", "can", "has", "its", "one", "two", "six", "ten", "sin", "cos", "tan", "log", "exp", "det",
              "dim", "ker", "max", "min", "sup", "inf", "mod", "var", "cov", "lim", "sub", "end", "per", "rms",
              "mat", "eta", "phi", "psi", "rho", "tau", "chi", "del", "dot", "bar", "hat", "ket", "bra", "new",
              "row", "toe", "see", "say", "let", "set", "get", "put", "way", "who", "how", "why", "now", "yes",
              "out", "off", "too", "use", "was", "had", "his", "her", "him", "our", "you", "lot", "day", "two",
              "gcd", "lcm", "arg", "erf", "dc", "ac", "ok", "mv", "kv", "hz", "ev"}


def split_glued(text: str) -> str:
    """Recogniser glue: 'MC' -> 'M C', 'Qt' -> 'Q t', 'ih' -> 'i h', 'equals1' -> 'equals 1'.
    Used only on recogniser output (case_is_noise), before letter case is decided."""
    numbers = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "point",
               "hundred", "thousand"}
    prev = [""]

    def word(m):
        w = m.group()
        before = prev[0]
        prev[0] = w.lower()
        if "'" in w or "’" in w:
            return w  # "I'll", "can't", "it's": a contraction, never glued letters
        if re.fullmatch(r"[A-Za-z]+\d+", w) or re.fullmatch(r"\d+[A-Za-z]+", w):
            parts = re.findall(r"[A-Za-z]+|\d+", w)
            prev[0] = parts[-1].lower()
            return " ".join(parts)
        lw = w.lower()
        after_number = before.isdigit() or before in numbers
        greekish = (lw in L.GREEK or (lw in L.HOMOPHONES and len(L.HOMOPHONES[lw]) > 1)) and not w.isupper()
        unit = lw in L.UNIT_ABBREV or lw in ("kw", "kj", "nm", "ma", "mv", "kv", "ev", "hz", "km", "cm", "mm")
        caps_glue = w.isupper() and w not in _ALLCAPS_KEEP and w != "TO" and lw not in L.GREEK and not after_number
        nxt_word = re.match(r"\s*([A-Za-z]+)", text[m.end():])
        if lw in ("de", "du", "le", "la", "van", "von", "der") and not w.isupper() and nxt_word and \
                len(nxt_word.group(1)) > 2 and nxt_word.group(1)[0].isupper():
            return w  # "the de Broglie wavelength": part of a name
        if w.isalpha() and 2 <= len(w) <= 3 and (lw not in _GLUE_KEEP or caps_glue) and not greekish \
                and not (unit and after_number):
            if len(w) == 2 or w.isupper():
                return " ".join(w)
        return w
    return re.sub(r"[A-Za-z0-9]+(?:['’][A-Za-z]+)?", word, text)


_NUMBER_WORDS = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten", "point",
                 "hundred", "thousand", "million", "twenty", "thirty", "forty", "fifty", "sixty", "seventy",
                 "eighty", "ninety", "eleven", "twelve", "fifteen"}
_QUANT_END = {"all", "every", "each", "exists", "exist", "unique", "some"}
_SET_FOLLOW = {"in", "belong", "belongs", "are", "is", "greater", "less", "positive", "negative", "and",
               "equal", "equals", "between", "both", "tend", "tends"}
# recognisers write spelled-out letters in capitals ("M A", "AT", "NRT"); only these capital words are words
_ALLCAPS_KEEP = {"OK", "RMS", "IID", "SIN", "COS", "TAN", "LOG", "EXP", "DET", "MAX", "MIN", "LIM", "SUP", "INF",
                 "DIM", "KER", "GCD", "LCM"}
_NUMBERISH = {"point", "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten"}


def repair_heard(text: str, mode: str = "math") -> tuple[str, list[str]]:
    """Recogniser slips that only make sense in math, fixed before letter case is decided (so the case
    model sees a letter, not a word).  Only used on recogniser output.  Returns (text, notes).

      'for all X and E such that ...'  -> 'for all X in E ...' (quantified variable then a set letter that is
                                          never used again as a variable)
      'four t in [0,1]'                -> 'for t in ...'
      'such that it belongs to C'      -> 'such that a belongs to C'
      'subj', 'subjf'                  -> 'sub j', 'sub j f'
      'ABCD', 'AM' (all capitals)      -> 'A B C D', 'A M'
      'my equals', 'am minus'          -> 'm y equals', 'a m minus' (two letters glued next to an operator)
      'over are squared'               -> 'over R squared' (the letter r heard as 'are' in a letter's place)
    """
    spans = [(m.start(), m.end()) for m in re.finditer(r"[A-Za-z0-9']+|[,.]", text)]
    toks = [text[a:b] for a, b in spans]
    low = [t.lower() for t in toks]
    notes: list[str] = []
    ops = {"equals", "plus", "minus", "times", "over", "squared", "cubed", "sub", "of", "is"}
    out: list[str] = []
    n = len(toks)
    for i, t in enumerate(toks):
        lw = low[i]
        prv = low[i - 1] if i > 0 else ""
        nxt = low[i + 1] if i + 1 < n else ""
        nxt2 = low[i + 2] if i + 2 < n else ""
        if lw == "and" and i >= 2 and _is_letter(toks[i - 1]) and prv != "a" and low[i - 2] in _QUANT_END \
                and i + 1 < n and _is_letter(toks[i + 1]) and nxt2 not in _SET_FOLLOW \
                and not (nxt2 == "not" and i + 3 < n and low[i + 3] in _SET_FOLLOW):
            letter = nxt
            # the set letter is never used as a variable (other uses only in the same 'X and E' slot)
            others = [j for j in range(n) if low[j] == letter and j != i + 1
                      and not (j >= 3 and low[j - 1] == "and" and low[j - 3] in _QUANT_END)]
            # or it is used only as a name: a set ('supremum of E', 'identity on F') or a function ('f of x')
            named = all((j > 0 and low[j - 1] in ("of", "on", "in", "to", "into", "onto")) or
                        (j + 1 < n and low[j + 1] == "of") for j in others)
            if not others or (named and nxt2 in ("there", "such", "we", "then", ",") or
                              named and _is_letter(toks[i + 2] if i + 2 < n else "") and low[i + 2] == low[i - 1]):
                out.append("in")
                if not notes:
                    notes.append("'and' after a quantified variable read as 'in'")
                continue
        if lw == "four" and i + 1 < n and _is_letter(toks[i + 1]) and nxt2 in ("in", "belongs", "between", "greater",
                                                                               "less", "not", "equal", "positive"):
            out.append("for")
            continue
        if lw == "it" and nxt in ("belongs", "belong", "tends") and prv in ("that", "where", "and", "if", "when", ","):
            out.append("a")
            continue
        m = re.fullmatch(r"sub([a-z])([a-z]?)", lw)
        if m and lw not in ("subs",):
            out.append("sub " + " ".join(x for x in m.groups() if x))
            continue
        if t == "TO":
            out.append("tau")  # the recogniser's capital "TO" is the spoken tau
            continue
        after_number = prv.isdigit() or prv in _NUMBERISH
        if t.isalpha() and t.isupper() and 2 <= len(t) <= 4 and t not in _ALLCAPS_KEEP and \
                lw not in L.GREEK and not (lw in L.UNIT_ABBREV and after_number):
            out.append(" ".join(t[:-2]) + " ln" if t.endswith("LN") and len(t) > 2 else " ".join(t))  # KBLN = k B ln
            continue
        if mode == "math" and lw in ("my", "am") and (nxt in ops or prv in ("equals", "plus", "minus", "times")):
            out.append(" ".join(lw))
            continue
        if lw == "are" and prv in ("over", "in", "of") and (nxt in ("squared", "cubed", "to", "sub", "", ".", ",")
                                                            or nxt in ("of",) and prv == "over"):
            out.append("R")
            continue
        out.append(t)
    res = list(text)
    for (a, b), t, new in reversed(list(zip(spans, toks, out))):
        if new != t:
            res[a:b] = list(new)
    return "".join(res), notes


FIRST_LOWER_MARGIN = 1.0
VECTOR_LOWER = True
# vectors conventionally written in capitals (force, fields, angular momentum, current density, Poynting, ...)
_CAP_VECTORS = set("FEBLJSDHMAPN")


def first_letter_case(text: str) -> tuple[str, list[str]]:
    """A sentence that starts with a capital single letter ('F maps E to F', 'Z equals minus B ...'): the
    capital may only be the start of the sentence.  The convention model decides from that position alone;
    the letter is lowered only when the model is clearly for lower case.  Other words keep their case."""
    w = _weights()
    m = re.match(r"\s*([A-Z])(?=\s)", text)
    if not w or not m or m.group(1) in ("A", "I"):
        return text, []
    words = [s.group() for s in _WORD_RE.finditer(text)]
    if not words or words[0] != m.group(1):
        return text, []
    others = [x for x in words[1:] if _is_letter(x)]
    if len(words) > 1 and words[1].lower() == "equals" and others and all(x.isupper() for x in others):
        return text, []  # "G equals H minus T S": a formula written in capitals throughout keeps them
    s = sum(w.get(f, 0.0) for f in features(words, 0))
    if s < -FIRST_LOWER_MARGIN:
        k = m.start(1)
        return text[:k] + text[k].lower() + text[k + 1:], ["first letter lowered: a capital that only starts the sentence"]
    return text, []


def recase(text: str) -> tuple[str, list[str]]:
    """Rewrite single letters' case by convention.  Returns (text, notes)."""
    w = _weights()
    if not w:
        return text, []
    spans = [(m.start(), m.end(), m.group()) for m in _WORD_RE.finditer(text)]
    words = [s[2] for s in spans]
    idx = candidates(words)
    if not idx:
        return text, []
    # differentials "d x", "d t": d stays lower case; the letter after it takes the case its other uses
    # get, or lower case for the usual integration variables
    diff_d, diff_v = set(), set()
    for i in idx:
        if words[i].lower() == "d" and i + 1 < len(words) and _is_letter(words[i + 1]) and \
                (i == 0 or words[i - 1].lower() not in ("sub", "capital", "big", "of", "matrix")) and \
                (i + 2 >= len(words) or words[i + 2].lower() in (",", ".", "equals", "plus", "minus", "over", "d",
                                                                  "and", "from", "is", "close", "end")):
            diff_d.add(i)
            diff_v.add(i + 1)
    score: dict[str, float] = {}
    for i in idx:
        if i in diff_d or i in diff_v:
            continue
        s = sum(w.get(f, 0.0) for f in features(words, i))
        score[words[i].lower()] = score.get(words[i].lower(), 0.0) + s
    for i in diff_v:
        l = words[i].lower()
        if l not in score:
            score[l] = -1.0 if l in "xytr" else sum(w.get(f, 0.0) for f in features(words, i))
    out = list(text)
    changed = []
    for i in idx:
        l = words[i].lower()
        new = l if i in diff_d else (l.upper() if score.get(l, -1.0) > 0 else l)
        if VECTOR_LOWER and i > 0 and words[i - 1].lower() in ("vector", "vectors") and l.upper() not in _CAP_VECTORS:
            new = l  # "vector b": a recogniser capital after 'vector' is not a spoken 'capital'
        if new != words[i]:
            changed.append(f"{words[i]}->{new}")
            out[spans[i][0]] = new
    notes = ["letter case from notation conventions (recogniser capitals ignored)"] if changed else []
    return "".join(out), notes
