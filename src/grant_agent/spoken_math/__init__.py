"""Spoken math and physics -> LaTeX.

    from grant_agent.spoken_math import convert
    convert("the integral from zero to infinity of e to the minus x squared d x", mode="math")

Pipeline (one module per stage, see README.md):
  normalize.py  heard words -> clean words (numbers, homophones, glued letters)
  tokenize.py   words -> math tokens with the vocabulary in lexicon.py
  parser.py     tokens -> expression tree (precedence + spoken grouping cues)
  nodes.py      expression tree -> LaTeX
  mixed.py      "auto" mode: find math spans inside prose
Pure Python, standard library only.
"""
from __future__ import annotations

import time

from . import nodes as N
from .normalize import _split_raw, normalize
from .parser import Ctx, Parser
from .tokenize import Tok, context_case, math_structures, tokenize
from .roles import ROLE_NOUNS as _ROLE_NOUNS, role_case, role_case_heard
from .casing import case_is_noise, first_letter_case, recase, repair_heard, split_glued
from . import lexicon as _L
from .formulas import exponential_e, explicit_symbols, known_case
from . import discourse as _discourse
import re as _re

_CASE_WORDS = _re.compile(r"\b(capital|capitals|big|small|lowercase|lower case|uppercase|upper case|cap)\b", _re.I)

__all__ = ["convert"]


def _words_of(toks: list[Tok], words, raw: list[str], used: set | None = None) -> str:
    idx: list[int] = []
    for t in toks:
        for s in t.src:
            for r in words[s].src:
                if r not in idx and (used is None or r not in used):
                    idx.append(r)
    if used is not None:
        used.update(idx)
    return " ".join(raw[r] for r in sorted(idx))


def _unknown_words(toks: list[Tok]) -> list[str]:
    return [t.text for t in toks if t.kind == "WORD" and t.text not in _L.PREDICATES]


def _parse_math(toks: list[Tok]) -> tuple[N.Node | None, Parser, list[str]]:
    p = Parser(toks)
    items: list[N.Node] = []
    skipped: list[str] = []
    ctx = Ctx()
    while not p.eof():
        start = p.i
        node = p.parse_statement(ctx)
        if node is not None and p.i > start:
            items.append(node)
            continue
        p.i = start
        tok = p.take()
        if tok.kind in ("FILL", "COMMA", "CONT", "IS", "THEN") or (tok.kind == "AND" and items):
            if tok.kind in ("AND",) and items:
                items.append(N.Text("and"))
            continue
        if tok.kind == "REL" and isinstance(tok.val, str) and tok.val and items:
            items.append(N.Raw(tok.val))  # "F equals <unknown>": the relation stays a relation
            p.notes.append(f"kept '{tok.text}' as {tok.val} next to words that did not parse")
            continue
        if tok.kind == "WORD" or tok.kind not in ("RP", "END"):
            skipped.append(tok.text)
            items.append(N.Text(tok.text))
    if not items:
        return None, p, skipped
    node = items[0] if len(items) == 1 else N.Juxt(items)
    return node, p, skipped


def _clean(toks: list[Tok]) -> bool:
    """Does this token run parse as math with no words left over?"""
    node, p, skipped = _parse_math(toks)
    return node is not None and not skipped and not isinstance(node, N.Juxt) and \
        not [w for w in _unknown_words(toks) if w not in p.named]


def _preamble_split(toks: list[Tok]) -> int:
    """'for a Bernoulli p variable, probability that X equals one equals p': the opening words set the
    scene and are not part of the formula.  Returns the index where the formula starts (0 = none).
    Only used when the whole sentence does not parse cleanly; the opening must start with a prose
    word or a scene-setting 'for' (not 'for all') and contain a prose word."""
    if not toks:
        return 0
    first = toks[0]
    openers = ("given", "consider", "recall", "note", "using", "since", "when", "here", "now")
    if not ((first.kind == "WORD" and first.text.lower() in openers) or first.kind == "FOR"):
        return 0
    named: set[int] = set()
    for i in range(min(len(toks) - 1, 16)):
        if toks[i].kind == "WORD" and toks[i + 1].kind == "SYM":
            e = i + 2
            while e + 1 < len(toks) and toks[e].kind in ("AND", "COMMA") and toks[e + 1].kind == "SYM":
                e += 2
            if e < len(toks) and e > i + 2 and toks[e].kind in ("FILL", "PRE", "FN"):
                named.update(range(i + 1, e))
    for j in range(1, min(len(toks) - 1, 16)):
        head = toks[:j]
        if not any(t.kind == "WORD" for t in head):
            continue
        if toks[j].kind in ("COMMA", "AND", "REL", "BIN", "IS", "WORD"):
            continue
        preps = ("on", "in", "over", "with", "between", "from", "of")
        if (toks[j - 1].kind == "WORD" and toks[j - 1].text in preps) or \
                (j >= 2 and toks[j - 1].kind == "SYM" and toks[j - 2].kind == "WORD" and toks[j - 2].text in preps):
            continue  # "on a b": the letters after a preposition belong to the opening
        if j in named:
            continue  # "for disjoint A and B the sum ...": the named letters belong to the opening
        if _clean(toks[j:]):
            return j
    return 0


def _appositions(toks: list[Tok]) -> tuple[list[Tok], list[Tok]]:
    """', a Bernoulli p variable,' between commas: a description of what came before, kept out of the
    formula (reported in unparsed and notes)."""
    out: list[Tok] = []
    removed: list[Tok] = []
    k = 0
    while k < len(toks):
        t = toks[k]
        if t.kind == "COMMA" and k + 1 < len(toks) and toks[k + 1].kind == "FILL" and toks[k + 1].text in ("a", "an"):
            j = k + 2
            while j < len(toks) and toks[j].kind not in ("COMMA", "REL", "LOGIC", "RELC"):
                j += 1
            span = toks[k + 1:j]
            if j < len(toks) and toks[j].kind == "COMMA" and any(x.kind == "WORD" for x in span):
                removed += span
                k = j + 1
                continue
            if j < len(toks) and toks[j].kind == "REL" and len(span) <= 8 and any(x.kind == "WORD" for x in span):
                removed += span  # the closing comma was lost: ", a Bernoulli p variable equals p"
                k = j
                continue
        out.append(t)
        k += 1
    return out, removed


LOWER_LETTERS_KEEP = False


def _case_spoken(text: str) -> bool:
    """Does the speaker say the case?  Yes when a letter is marked 'capital' / 'lower case' (then unmarked
    letters are small), or when every single letter came in lower case and only the sentence start is capitalised
    (typed or recogniser text that already wrote the letters small)."""
    ws = _re.findall(r"[A-Za-z]+", text)
    letters = [w for w in ws if len(w) == 1 and w not in ("I", "A")]
    all_small = bool(letters) and all(w.islower() for w in letters)
    if any(w.lower() in ("capital", "uppercase", "lowercase") or w.lower() == "cap" for w in ws):
        return all_small  # typed "capital b sub n": every letter written small, the marks carry the case
    return LOWER_LETTERS_KEEP and all_small


def _heard_guesses(noisy: bool, src_text: str, repair_notes: list[str]) -> list[str]:
    """Choices made about recogniser output that the words themselves do not settle."""
    if not noisy:
        return []
    out: list[str] = []
    ws = src_text.replace(",", " ").replace(".", " ").split()
    for k, w in enumerate(ws):
        if len(w) == 1 and w.isupper() and not (k > 0 and ws[k - 1].lower() in ("capital", "cap", "uppercase", "upper", "big")):
            out.append("guessed letter case (case is not heard)")
            break
    if repair_notes:
        out.append("guessed words the recogniser misheard")
    return out


HOLD_BELOW = 0.8
# token kinds that name math but were left as prose words by auto mode ("equals the dimension of the kernel")
_PROSE_OK = {"in", "at", "by", "and", "of", "of the", "with", "is", "for", "to", "from", "as", "on", "then", "so"}


def _suspect_prose(t, nxt=None, nxt2=None) -> bool:
    """A word auto mode left as prose although it is an operator ("equals the dimension of the kernel plus the
    rank", "the matrix with rows", "at the point"): the formula around it was probably cut wrong."""
    text = t.text.lower()
    if text in _PROSE_OK:
        return False
    if text in ("power", "square", "the power") and nxt is not None and nxt.kind == "WORD":
        return False  # "the power dissipated", "square integrable": the noun or adjective
    if t.kind in ("POST", "TOTHE", "SUB", "SUP"):
        return text not in ("inverse", "transpose", "conjugate", "dagger", "prime", "hat", "bar", "dot")
    if t.kind == "REL":
        return t.val == "="
    if t.kind == "BIN":
        return t.val in ("+", "-", "times", r"\times")
    if t.kind == "FN":
        # "the dimension of the kernel": an operation applied to another operation or a letter, left as words
        return nxt is not None and nxt.kind == "OF" and nxt2 is not None and nxt2.kind in ("FN", "SYM", "PRE")
    if t.kind == "AT":
        return "point" in text
    if t.kind == "PRE" and (t.val == "matrix" or (isinstance(t.val, tuple) and t.val[0] == "matrix")):
        return "with" in text or "rows" in text
    return False


HOLD_CASE_GUESS = True
# prose words that, right before a letter starting an equation, mean the left side is really the words before
# ("the flux of e through s equals q over epsilon zero" is not "the flux of e through $s=q/\varepsilon_0$")
_LEFT_SIDE_PREPS = {"through", "across", "over", "around", "along", "inside", "within", "between", "of", "about"}


def _ambiguous_reading(toks: list[Tok]) -> list[str]:
    """Readings the words alone cannot settle; each makes convert() hold."""
    out: list[str] = []
    for k in range(len(toks) - 3):
        a, of, x, y = toks[k:k + 4]
        after = toks[k + 4] if k + 4 < len(toks) else None
        letter = lambda t: t.kind == "SYM" and len(t.text) == 1 and t.text.isalpha() and not t.val.startswith("\\text")
        # "sigma of x y": sigma(x, y) or sigma(x) times y
        if of.kind == "OF" and ((a.kind == "FN" and not (isinstance(a.val, tuple) and a.val[1] == "alg")) or
                                (a.kind == "SYM" and not a.val.startswith("\\text"))) and \
                letter(x) and letter(y) and (after is None or after.kind in ("REL", "BIN", "COMMA", "AND")):
            out.append(f"unsure whether '{y.text}' is a second argument of '{a.text}' or a factor after it")
            break
    # "one over s plus one": 1/(s+1) or 1/s + 1 (no 'quantity', no pause, no 'all over' to say which)
    atom = lambda t: t is not None and t.kind in ("NUM", "SYM") and not str(t.val).startswith("\\text")
    for k in range(1, len(toks) - 3):
        t = toks[k]
        if t.kind == "BIN" and t.val == "over" and t.text == "over" and atom(toks[k - 1]) and \
                not atom(toks[k - 2] if k > 1 else None) and atom(toks[k + 1]) and toks[k + 2].kind == "BIN" and \
                toks[k + 2].val in ("+", "-") and atom(toks[k + 3]) and \
                (k + 4 >= len(toks) or toks[k + 4].kind in ("REL", "COMMA", "WORD", "AND", "THEN", "FILL")):
            out.append(f"unsure where the denominator ends: '{toks[k - 1].text} over {toks[k + 1].text} "
                       f"{toks[k + 2].text} {toks[k + 3].text}'")
            break
    out += _all_scope(toks)
    return out


# Talk around a formula that is not part of the notes (auto mode).  A stretch of prose at the start or the end of an
# utterance (or a comma-separated piece of it) with no math in it is talk when it is addressed to someone or about
# the speaker (I, me, my, you, your), when it is a question, when it carries a discourse marker (a closed class:
# "incidentally", "anyway", "apparently", "by the way", "for context", "off topic" ...), or when it is only filler
# ("so like basically").  A complete clause with no math next to a bare formula ("x over two plus one, the lights
# are flickering again") is probably talk too, but that one is dropped and held.
_TALK_PRONOUNS = {"i", "i'm", "i'll", "i've", "i'd", "me", "my", "mine", "myself", "you", "your", "you're",
                  "you'll", "yours", "you've", "hey"}
_MARKER_WORDS = {"incidentally", "anyway", "anyways", "apparently", "honestly", "basically", "whatever",
                 "whoops", "oops", "btw", "frankly", "seriously", "literally"}
_MARKER_PHRASES = ("by the way", "for context", "as background", "just as background", "speaking of which",
                   "out of curiosity", "for what it's worth", "between you and me", "if you ask me", "bear with me",
                   "just so you know", "no idea", "excuse me", "hold on", "mental note", "fun fact", "quick question",
                   "off topic", "random thought", "that reminds me", "note to self", "side note", "on a side note",
                   "where was i", "pardon", "sorry about", "sorry for", "never mind")
_FILLER_ONLY = {"so", "like", "basically", "okay", "ok", "alright", "right", "well", "um", "uh", "anyway", "actually",
                "and", "then", "just", "yeah", "now"}
_FILLER_STRONG = {"like", "basically", "okay", "ok", "alright", "right", "well", "um", "uh", "anyway", "actually", "yeah"}
_QUESTION_START = ("is this", "is that", "is it", "are you", "are we", "did you", "do you", "does it", "can you",
                   "could you", "will you", "would you", "what time", "where is", "who is", "how many people")
_CLAUSE_VERBS = {"is", "are", "was", "were", "it's", "that's", "there's", "has", "have", "had", "does", "did",
                 "can", "will", "would", "should", "must", "might", "going", "gonna", "says", "said"}
_LEADIN_START = {"in", "for", "at", "on", "by", "from", "with", "using", "under", "since", "because", "if", "when",
                 "where", "then", "so", "thus", "hence", "therefore", "which", "that", "where", "let", "suppose",
                 "assume", "now", "here", "note", "recall", "we", "the", "this", "these", "and", "but", "or"}


_INTRO_WORDS = {"is", "are", "was", "were", "equals", "be", "the", "a", "an", "of", "to", "that", "then", "where",
                "when", "gives", "get", "gets", "have", "has", "as", "means", "becomes", "with", "for", "at", "by",
                "from", "and", "if", "whether", "since", "because"}


def _talk_kind(chunk: str, bare_formula: bool) -> str:
    """'sure' (talk), 'person' (only says I, me or you), 'unsure' (probably talk) or '' (keep) for prose with no math in it."""
    w = [x.strip(".,;:!?\"'").lower() for x in chunk.split()]
    w = [x for x in w if x]
    if not w:
        return ""
    text = " ".join(w)
    if any(text.startswith(p) or f" {p} " in f" {text} " for p in _MARKER_PHRASES):
        return "sure"
    if w[0] in ("as", "when", "if", "because", "since", "while", "once", "until", "where", "whenever", "so", "which"):
        return ""  # "... as you move away from the source": a clause of the sentence, the generic 'you'
    if any(x in _MARKER_WORDS for x in w) or \
            any(text.startswith(p) or f" {p} " in f" {text} " for p in _MARKER_PHRASES) or \
            any(text.startswith(q) or f" {q} " in f" {text} " for q in _QUESTION_START):
        return "sure"
    if any(x in _TALK_PRONOUNS for x in w):
        return "" if any(x.isdigit() or x in _discourse.NUMBER_WORDS - {"one", "e"} for x in w) else "person"
    if all(x in _FILLER_ONLY for x in w) and any(x in _FILLER_STRONG for x in w):
        return "sure"
    if bare_formula and w[0] not in _LEADIN_START and any(x in _CLAUSE_VERBS for x in w) and len(w) >= 3:
        return "unsure"
    if bare_formula and w[0] in ("the", "this", "my") and any(x in _CLAUSE_VERBS for x in w[1:]) and len(w) >= 4:
        return "unsure"  # "the lights are flickering again"
    return ""


def _drop_talk(segs: list[dict]) -> tuple[list[dict], list[tuple[str, bool]]]:
    if not any(sg["kind"] == "math" for sg in segs) or not segs:
        return segs, []
    dropped: list[tuple[str, bool]] = []
    segs = [dict(sg) for sg in segs]
    # a 'bare formula' utterance: the math is all there is besides the stretch looked at
    n_text = sum(1 for sg in segs if sg["kind"] == "text" and sg["words"].strip(" ,"))
    for end in ("first", "last"):
        idx = 0 if end == "first" else len(segs) - 1
        sg = segs[idx]
        if sg["kind"] != "text":
            continue
        bare = n_text == 1 or (n_text == 2 and segs[0]["kind"] == "text" and segs[-1]["kind"] == "text")
        chunks = [c for c in sg["words"].split(",")]
        keep = list(chunks)
        order = range(len(chunks)) if end == "first" else range(len(chunks) - 1, -1, -1)
        for q in order:
            c = chunks[q]
            if not c.strip():
                continue
            # the piece that touches the formula with no pause is part of the sentence ("the transfer function is
            # ..."): only plain talk markers drop it; a complete clause is dropped only behind a comma
            touching = (end == "first" and q == len(chunks) - 1) or (end == "last" and q == 0)
            kind = _talk_kind(c, bare)
            if not kind or (touching and kind != "sure"):
                break
            last = (c.split() or [""])[-1].strip(".,;:!?").lower() if end == "first" else ""
            if touching and (last in _INTRO_WORDS or last in _ROLE_NOUNS):
                break  # "I think the voltage $V=IR$": the words lead into the formula, keep them
            dropped.append((c.strip(), kind != "unsure"))
            keep[q] = None
        rest = [c for c in keep if c is not None]
        sg["words"] = ",".join(rest).strip(" ,") if rest else ""
    segs = [sg for sg in segs if sg["kind"] == "math" or sg["words"].strip()]
    return segs, dropped


def _all_scope(toks: list[Tok]) -> list[str]:
    """'the expected value of x squared minus the expected value of x all squared': 'all squared' after a sum or
    difference whose last term is a function or operator applied to a simple argument may square the whole sum
    or only that last term (E[x^2] - (E[x])^2, the variance).  Both are usual; the reading kept is the whole sum."""
    out: list[str] = []
    for k, t in enumerate(toks):
        if not (t.kind in ("ALLPOW", "ALLTOTHE", "ALLTIMES") or (t.kind == "BIN" and t.val == "allover")):
            continue
        # walk back over a simple argument to the application ("expected value of x", "the norm of v", "sine x")
        f = k - 1
        while f >= 0 and toks[f].kind in ("SYM", "NUM", "OF", "FILL", "POST", "SUB"):
            f -= 1
        if f < 0 or f == k - 1 or toks[f].kind not in ("FN", "PRE"):
            continue
        # a top-level plus or minus before it, in the same clause
        g = f - 1
        while g >= 0 and toks[g].kind not in ("REL", "RELC", "COMMA", "LOGIC", "IFF", "THEN"):
            if toks[g].kind == "BIN" and toks[g].val in ("+", "-"):
                break
            g -= 1
        if g < 0 or toks[g].kind != "BIN" or toks[g].val not in ("+", "-"):
            continue
        term = " ".join(x.text for x in toks[f:k] if x.text)
        inner = convert(term, mode="math", _inner=True).get("latex", "")
        nxt = toks[k + 1] if k + 1 < len(toks) and toks[k + 1].kind in ("NUM", "SYM") else None
        if not inner:
            other = ""
        elif t.kind == "ALLPOW":
            other = "(" + inner + ")^{" + str(t.val) + "}"
        elif t.kind == "BIN" and nxt is not None:
            other = r"\frac{" + inner + "}{" + nxt.val + "}"
        else:
            other = ""
        out.append(f"unsure whether '{t.text}' applies to the whole {'sum' if toks[g].val == '+' else 'difference'}"
                   f" or only to '{term}'" + (f" (other reading: ... {toks[g].val} {other})" if other else ""))
        break
    return out


def _numbers_side_by_side(toks: list[Tok], tex: str) -> list[str]:
    """Numbers whose place the words do not say, when the formula written still holds the guess: 'nine fifteen' (a time, a year,
    a list) came out as a product, 'ten by twelve' (a size) as a fraction, 'two and one third of' as a logical 'and'."""
    number = lambda t: t.kind == "NUM" and _re.fullmatch(r"[\d.]+", str(t.val))
    for a, b in zip(toks, toks[1:]):
        if number(a) and number(b) and _re.search(rf"(?<![\d.]){_re.escape(a.val)}\\times ?{_re.escape(b.val)}(?![\d.])", tex):
            return [f"'{a.text} {b.text}' was read as a product"]
    for a, mid, b in zip(toks, toks[1:], toks[2:]):
        if number(a) and mid.kind == "BIN" and mid.text == "by" and number(b) and rf"\frac{{{a.val}}}{{{b.val}}}" in tex:
            return [f"'{a.text} by {b.text}' was read as a fraction, it may be a size"]
        if number(a) and mid.kind == "AND" and b.kind in ("NUM", "FRAC1") and rf"{a.val}\land" in tex:
            return [f"unsure how '{a.text} and {b.text}' belong together"]
    return []


def _same_both_sides(tex: str) -> bool:
    """'E[x^2] - E[x^2]', 'a = a': the two sides of a top-level minus or equals are the same text."""
    depth = 0
    for k, ch in enumerate(tex):
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        elif depth == 0 and ch in "-=" and 0 < k < len(tex) - 1:
            left, right = tex[:k].strip(), tex[k + 1:].strip()
            if left and left == right and len(left) > 1:
                return True
    return False


def _decide_hold(result: dict, disc, mode: str) -> None:
    """write or hold: hold (show with a check-this marker, raw words kept) when a decision may be wrong."""
    reasons: list[str] = list(disc.risks)
    if result.get("unparsed"):
        reasons.append("words left unparsed: " + " ".join(result["unparsed"]))
    if result["confidence"] < HOLD_BELOW:
        reasons.append(f"confidence {result['confidence']:.2f} below {HOLD_BELOW}")
    if result.get("prose_math_words"):
        reasons.append("operator words left as prose: " + ", ".join(result["prose_math_words"]))
    for sg in result.get("segments") or []:
        tex = sg.get("latex") or ""
        if sg.get("kind") == "math" and _same_both_sides(tex):
            reasons.append("both sides of the formula are the same (probably misheard grouping)")
            break
    reasons += [a for a in result.get("ambiguities") or [] if not a.startswith("aside dropped: ")]
    if HOLD_CASE_GUESS and any(n.startswith("letter case from notation conventions") for n in result["notes"]):
        reasons.append("letter case guessed by convention (case is not heard)")
    result["hold"] = bool(reasons)
    result["hold_reason"] = "; ".join(reasons)


def convert(text: str, mode: str = "math", _inner: bool = False, previous: str = "") -> dict:
    """Convert spoken words to LaTeX.  mode: "math" (all math) or "auto" (prose with math spans).
    previous: the text already written just before (optional); a letter written there as a capital stays one."""
    t0 = time.perf_counter()
    heard = " ".join((text or "").split())
    text_in = heard
    result = {"ok": False, "latex": "", "text": heard, "segments": [], "confidence": 0.0,
              "unparsed": [], "notes": []}
    if not heard:
        result["notes"].append("empty input")
        return result
    # stage 0: fillers, stutters, self-repairs, asides and spoken commands (discourse.py)
    kept, disc = _discourse.clean(heard, prose=mode == "auto")
    if disc.edit:
        result["edit"] = disc.edit
    if disc.nothing:
        result.update(ok=True, nothing=True, confidence=0.9, hold=False, hold_reason="")
        result["notes"] = disc.notes + ["nothing to write"]
        return result
    heard = kept
    # the recogniser's "13 .6", "1 .38": one decimal number
    heard = _re.sub(r"(\d) \.(\d)", r"\1.\2", heard)
    noisy = case_is_noise(heard)
    src_text = heard
    case_notes: list[str] = []
    if noisy:
        repaired, case_notes = repair_heard(split_glued(heard), "math" if mode == "math" else "auto")
        if _case_spoken(repaired):
            # the speaker says "capital" where a capital is meant: the other letters are small as written
            src_text = repaired
            case_notes.append("letter case as spoken ('capital' said), no convention recasing")
        else:
            src_text, more = recase(repaired)
            case_notes += more
    elif mode != "auto":
        # math mode only: in prose a capital first letter is ordinary sentence case ("X exceeds seven")
        src_text, case_notes = first_letter_case(heard)
    raw = _split_raw(src_text)
    words = normalize(src_text, "math" if mode == "math" else "auto", case_noise=noisy)
    toks = tokenize(words)
    role_amb: list[str] = []
    if not noisy:
        if not _CASE_WORDS.search(heard):
            toks, ctx_notes = context_case(toks)
            case_notes += ctx_notes
        # letter case by role: said case, previous text, naming nouns, properties, the subject's notation (roles.py)
        toks, r_notes, role_amb = role_case(toks, previous)
        case_notes += r_notes
    else:
        # recogniser text: casing.py guessed the case; roles decide where they can, and when they decided every
        # capital the guess note goes (the case is no longer a guess)
        toks, r_notes, role_amb, all_decided = role_case_heard(toks, previous)
        case_notes += r_notes
        if all_decided:
            # no capital is left that only the convention guess put there: small letters are the default reading
            case_notes = [c for c in case_notes if not c.startswith("letter case from notation conventions")]
    total_words = max(1, len([t for t in toks if t.kind != "COMMA"]))
    ambiguities = _ambiguous_reading(toks) + role_amb
    if mode != "auto":
        toks = math_structures(toks, heard_case=not noisy)
        aside: list[Tok] = []
        pre = 0
        if not _clean(toks):
            toks2, aside = _appositions(toks)
            if aside and _clean(toks2):
                toks = toks2
            else:
                aside = []
                pre = _preamble_split(toks)
        node, p, skipped = _parse_math(toks[pre:])
        latex = node.tex() if node is not None else ""
        if any(t.kind == "SYM" and len(t.text) > 1 and t.text.isalpha() and len(t.val) == 1 and t.val in t.text
               and t.text.lower() not in ("rho", "row", "nu", "mu", "pi", "xi") for t in toks[pre:]):
            p.guess("that a short unknown word is letters said together ('ma' = m a)")
        unparsed = skipped + [w for w in _unknown_words(toks[pre:]) if w not in skipped and w not in p.named]
        if pre:
            # math mode: latex is the formula; the opening stays as the speaker's words in a text segment
            # (segments read as prose + $formula$) and in the notes, never lost
            pre_words = _words_of(toks[:pre], words, raw)
            math_words_text = _words_of(toks[pre:], words, raw)
            result["latex"] = latex
            result["segments"] = [{"kind": "text", "words": pre_words, "latex": ""},
                                  {"kind": "math", "words": math_words_text, "latex": latex}]
        else:
            result["latex"] = latex
            result["segments"] = [{"kind": "math", "words": heard, "latex": latex}]
        if aside:
            unparsed = unparsed + [_words_of(aside, words, raw)]
        said = explicit_symbols(heard, _L.GREEK)
        if latex:
            fixed = known_case(latex, said)
            if fixed is not None:
                # "P equals M V" -> p=mv: unheard letter case set by the standard form of a known formula
                notes_fc = "letter case from the standard form of a known formula"
                latex = fixed
                result["latex"] = latex
                for sg in result["segments"]:
                    if sg["kind"] == "math":
                        sg["latex"] = latex
                p.notes.append(notes_fc)
        result["unparsed"] = unparsed
        notes = list(dict.fromkeys(p.notes))
        if pre:
            notes.append("opening words kept as prose (text segment, not in latex): " + _words_of(toks[:pre], words, raw))
        if aside:
            notes.append("aside kept out of the formula: " + _words_of(aside, words, raw))
        if p.dropped:
            notes.append("filler words dropped: " + " ".join(p.dropped))
        result["notes"] = notes
        bad = len(skipped) + 0.5 * len([w for w in unparsed if w not in skipped])
        # a pause read as a comma right before an operator ("one over x, plus one") may have meant grouping
        for k in range(len(toks) - 1):
            if toks[k].kind == "COMMA" and toks[k + 1].kind in ("BIN", "POST", "TOTHE") and \
                    not (toks[k + 1].kind == "BIN" and toks[k + 1].val in ("-", "+") and k + 2 < len(toks) and
                         toks[k + 2].kind == "PRE"):
                p.guess("how a pause groups the formula")
                notes.append("guessed how a pause groups the formula")
                break
        heard_g = _heard_guesses(noisy, src_text, [n for n in case_notes if not n.startswith("letter case")])
        notes += heard_g
        conf = max(0.0, 1.0 - bad / total_words - 0.06 * min(p.guesses + len(heard_g), 5))
        result["confidence"] = round(conf, 3)
        result["ok"] = bool(latex)
    else:
        from .mixed import _auto_tokens, find_spans
        toks = _auto_tokens(toks)
        spans = find_spans(toks)
        parts: list[str] = []
        segs: list[dict] = []
        math_words = 0
        used_raw: set = set()
        prose_ops: list[str] = []
        for sp in spans:
            seg_toks = toks[sp[1]:sp[2]]
            words_text = _words_of(seg_toks, words, raw, used_raw)
            prev_word = (toks[sp[1] - 1].text.lower().split() or [""])[-1] if sp[1] > 0 else ""
            if sp[0] == "math" and isinstance(sp[3], N.Sym) and sp[3].num and words_text.isalpha() and \
                    (words_text.lower() == "one" or prev_word in ("the", "these", "those", "a", "an", "all")) and \
                    prev_word not in ("rank", "dimension", "degree"):
                sp = ("text",) + tuple(sp[1:3])  # "the two charges", "less than one": number words stay prose
            if sp[0] == "math":
                latex = sp[3].tex()
                if prev_word in _LEFT_SIDE_PREPS and seg_toks and seg_toks[0].kind == "SYM" and \
                        isinstance(sp[3], N.Rel) and sp[1] >= 3:
                    ambiguities.append(f"the left side of the equation may be the words before '{seg_toks[0].text}'")
                fixed = known_case(latex, explicit_symbols(words_text, _L.GREEK)) if "=" in latex else None
                if fixed is not None:
                    latex = fixed  # "we know that F equals M A": the standard form's letter case
                    if "letter case from the standard form of a known formula" not in result["notes"]:
                        result["notes"].append("letter case from the standard form of a known formula")
                math_words += len(seg_toks)
                if segs and segs[-1]["kind"] == "math" and False:
                    pass
                segs.append({"kind": "math", "words": words_text, "latex": latex})
                parts.append("$" + latex + "$")
            else:
                prose_ops += [t.text for q, t in enumerate(seg_toks)
                              if _suspect_prose(t, *(toks[sp[1] + q + 1:sp[1] + q + 3] + [None, None])[:2])]
                if segs and segs[-1]["kind"] == "text":
                    segs[-1]["words"] = (segs[-1]["words"] + " " + words_text).strip()
                else:
                    segs.append({"kind": "text", "words": words_text, "latex": ""})
                parts.append(words_text)
        segs, dropped = _drop_talk(segs)
        if dropped:
            parts = [("$" + sg["latex"] + "$") if sg["kind"] == "math" else sg["words"] for sg in segs]
            for words_dropped, sure in dropped:
                ambiguities.append(("aside dropped: " if sure else "aside dropped (unsure, no math in it): ")
                                   + f"'{words_dropped}'")
            result["asides_dropped"] = [w for w, _ in dropped]
        latex = " ".join(x for x in parts if x)
        latex = latex.replace(" ,", ",")
        result["latex"] = latex
        result["segments"] = segs
        result["ok"] = True
        result["prose_math_words"] = prose_ops
        guesses = sum(sp[4] for sp in spans if sp[0] == "math" and len(sp) > 4)
        heard_g = _heard_guesses(noisy, src_text, [n for n in case_notes if not n.startswith("letter case")])
        result["notes"] += heard_g
        if guesses:
            result["notes"].append(f"guessed the grouping in {guesses} place(s) of the math spans")
        base_conf = 1.0 if math_words else 0.8
        result["confidence"] = round(max(0.3, base_conf - 0.06 * min(guesses + len(heard_g), 5)), 3)
        if not math_words:
            result["notes"].append("no math found; words kept as heard")
        if prose_ops and not _inner:
            # operator words were left as prose ("the matrix with rows ...", "the gradient of f at the point a"):
            # ask math mode; when it reads the whole utterance as one formula with no leftover words, that wins
            alt = convert(heard, mode="math", _inner=True, previous=previous)
            segs_alt = alt.get("segments") or []
            if alt.get("ok") and not alt.get("unparsed") and len(segs_alt) == 1 and segs_alt[0]["kind"] == "math" \
                    and alt["confidence"] >= 0.9 and "\\text" not in alt["latex"]:
                result["latex"] = "$" + alt["latex"] + "$"
                result["segments"] = [{"kind": "math", "words": heard, "latex": alt["latex"]}]
                result["confidence"] = alt["confidence"]
                result["prose_math_words"] = []
                result["notes"].append("operator words left as prose: read the whole sentence as one formula")
    if "E^{" in result["latex"] or "\\beta e" in result["latex"]:
        said = explicit_symbols(heard, _L.GREEK)
        fixed = exponential_e(result["latex"], said)
        if fixed != result["latex"]:
            result["latex"] = fixed
            for sg in result["segments"]:
                if sg["kind"] == "math":
                    sg["latex"] = exponential_e(sg["latex"], said)
            result["notes"].append("E raised to a power read as the exponential e")
    if "\\hat{A}" in result["latex"] and "|n" in result["latex"] and "capital" not in heard.lower():
        # ladder operators act on number states: "a hat dagger ket n" is the small a
        ladder = _re.compile(r"\\hat\{A\}(?=(\^\{\\dagger\})?\|n)")
        fixed = ladder.sub(lambda m: "\\hat{a}", result["latex"])
        if fixed != result["latex"]:
            result["latex"] = fixed
            for sg in result["segments"]:
                if sg["kind"] == "math":
                    sg["latex"] = ladder.sub(lambda m: "\\hat{a}", sg["latex"])
            result["notes"].append("a hat on a number state read as the ladder operator a")
    result["notes"] = case_notes + disc.notes + result["notes"]
    result["text"] = text_in
    ambiguities += _numbers_side_by_side(toks, result["latex"])
    if disc.asides:
        result["asides_dropped"] = result.get("asides_dropped", []) + disc.asides
    if ambiguities:
        result["ambiguities"] = ambiguities
    _decide_hold(result, disc, mode)
    result["notes"].append(f"converted in {1000 * (time.perf_counter() - t0):.1f} ms")
    return result
