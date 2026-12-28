"""Stage 0: what the speaker meant to keep (runs on the heard words, before casing and normalising).

Natural speech is not a clean formula.  This stage removes what the speaker did not mean to be written and
says how sure it is, so ``convert()`` can hold a risky decision instead of writing it silently:

  * fillers ("uh", "um", "er", "erm", "hmm") are dropped;
  * stutters of small words ("to to", "plus plus", "the the") are collapsed to one;
  * self-repairs ("X no Y", "X sorry Y", "X wait Y", "X uh I mean Y", "X... no, I mean Y", "X or rather Y")
    keep the repaired version: the repair Y replaces the stretch of X it restates (found by lining Y up with
    the end of X: same first word, or the same words with one thing swapped, or the same kind of word);
  * asides ("side note to myself: ...", "as an aside ...", "by the way ...", "note to self ...") are dropped;
    an utterance that is only an aside or only fillers leaves nothing to write;
  * spoken commands at the start: "write X" writes X; "replace the previous formula with X" (or "change the
    previous formula to X") asks to replace the previous formula with X.

``clean(text)`` returns the kept text and a ``Discourse`` record with what was decided and how sure.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

FILLERS = {"uh", "um", "er", "erm", "uhm", "umm", "uhh", "hmm", "mm", "ah", "eh"}
# small words whose immediate repeat is a stutter, never meaning ("minus minus" can be meant, so it is not here)
STUTTER = {"to", "the", "of", "plus", "times", "over", "from", "and", "is", "equals", "a", "an", "in", "at",
           "on", "for", "with", "by", "that", "so", "then", "we", "i", "it", "this", "sub", "squared", "cubed",
           "divided"}
NUMBER_WORDS = {"zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine", "ten",
                "eleven", "twelve", "twenty", "hundred", "half", "pi", "infinity", "e"}
GREEK = {"alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta", "theta", "iota", "kappa", "lambda", "mu",
         "nu", "xi", "omicron", "pi", "rho", "sigma", "tau", "upsilon", "phi", "chi", "psi", "omega"}
FUNC_WORDS = {"sine", "sin", "cosine", "cos", "tangent", "tan", "log", "ln", "exp", "kernel", "image", "norm",
              "trace", "rank", "span", "determinant", "dimension", "gradient", "variance", "expectation",
              "derivative", "integral", "sum", "product", "limit"}
OPS = {"plus", "minus", "times", "over", "equals", "squared", "cubed", "to", "divided"}

# cue -> (pattern words, base certainty).  Longest first.
CUES = [
    (("no", "i", "mean"), 0.95), (("uh", "i", "mean"), 0.9), (("sorry", "i", "mean"), 0.95),
    (("no", "wait"), 0.9), (("no", "sorry"), 0.9), (("or", "rather"), 0.85), (("i", "mean"), 0.8),
    (("sorry",), 0.85), (("wait",), 0.75), (("no",), 0.7), (("oops",), 0.85),
]
ASIDE_STARTS = [("side", "note"), ("as", "an", "aside"), ("by", "the", "way"), ("note", "to", "self"),
                ("note", "to", "myself"), ("just", "a", "note"), ("off", "the", "record"),
                ("don't", "write", "this"), ("do", "not", "write", "this"), ("ignore", "this")]
ASIDE_TAIL = ("don't add this", "do not add this", "don't write this", "do not write this", "ignore this",
              "not part of the formula", "not for the notes")
EDIT_PREFIXES = [
    "replace the previous formula with", "replace the last formula with", "replace the formula with",
    "replace that with", "replace it with", "replace the previous equation with", "replace the last equation with",
    "change the previous formula to", "change the last formula to", "change that to", "change it to",
    "correct the previous formula to", "make the previous formula", "the previous formula should be",
]
WRITE_PREFIXES = ["write down", "write", "type", "put down", "insert", "add the formula", "add"]


@dataclass
class Discourse:
    text: str
    nothing: bool = False             # only an aside / fillers: nothing to write
    edit: str = ""                    # "replace_previous" when the speaker asked to replace the last formula
    notes: list = field(default_factory=list)
    risks: list = field(default_factory=list)   # decisions that may be wrong (each makes convert() hold)
    dropped: list = field(default_factory=list)  # word spans removed (kept for the record)
    asides: list = field(default_factory=list)   # those of them that were a sentence of their own, not a filler or a repair


def _words(text: str) -> list[str]:
    return text.split()


def _bare(w: str) -> str:
    return re.sub(r"[^\w']", "", w.lower())


def _kind(w: str) -> str:
    b = _bare(w)
    if not b:
        return "punct"
    if b.isdigit() or b in NUMBER_WORDS:
        return "num"
    if len(b) == 1 or b in GREEK:
        return "letter"
    if b in FUNC_WORDS:
        return "fn"
    if b in OPS:
        return "op"
    return "word"


def _strip_pauses(text: str) -> str:
    # "...", "…" and dashes said as pauses become a comma-like pause the stages ignore here
    text = text.replace("…", " ... ")
    text = re.sub(r"\.{2,}", " ... ", text)
    text = re.sub(r"(?<!\s)\s+--?\s+|—|–", " ... ", text)
    return " ".join(text.split())


def _match_at(ws: list[str], i: int, pat: tuple) -> bool:
    if i + len(pat) > len(ws):
        return False
    return all(_bare(ws[i + k]) == pat[k] for k in range(len(pat)))


def _align(pre: list[str], rep: list[str]) -> tuple[int, float]:
    """Where does the repair restart inside the words before the cue?  Returns (index, score 0..1).

    The repair lines up with a stretch at the END of ``pre``: each candidate start k is scored by how many
    words of pre[k:] equal the repair word in the same place (same kind of word counts half; a stretch of
    the same length as the repair, or a full restatement, scores higher)."""
    bp = [_bare(w) for w in pre]
    br = [_bare(w) for w in rep]
    best, best_s = -1, 0.0
    lo = max(0, len(pre) - 24)
    for k in range(len(pre) - 1, lo - 1, -1):
        span = bp[k:]
        if not span or span[0] in ("", "..."):
            continue
        m = min(len(span), len(br))
        if m == 0:
            continue
        hit = 0.0
        for a, b in zip(span[:m], br[:m]):
            if a == b:
                hit += 1.0
            elif _kind(a) == _kind(b) and _kind(a) in ("num", "letter", "fn"):
                hit += 0.5
        first_same = span[0] == br[0]
        first_kind = _kind(span[0]) == _kind(br[0]) and _kind(span[0]) in ("num", "letter", "fn")
        if not (first_same or first_kind):
            continue
        s = hit / max(len(span), 1)
        if first_same:
            s += 0.25
        if len(span) <= len(br):
            s += 0.1
        # the repair restates a phrase: prefer the start of a matching phrase over a later lone match
        if s > best_s + 1e-9:
            best, best_s = k, s
    return best, min(best_s, 1.0)


def _restatement(pre: list[str], rep: list[str]) -> float:
    """How much the repair looks like the whole stretch said again ('for all x in E ... no, I mean there exists
    x in E such that ...'): shared words over the repair's words, when the two have a similar length."""
    bp = [_bare(w) for w in pre if _bare(w)]
    br = [_bare(w) for w in rep if _bare(w)]
    if len(br) < 4 or len(br) < 0.6 * len(bp) or len(br) > 1.6 * len(bp):
        return 0.0
    pool = list(bp)
    hit = 0
    for w in br:
        if w in pool:
            pool.remove(w)
            hit += 1
    share = hit / len(br)
    return round(min(1.0, share), 3) if share >= 0.6 else 0.0


def _prose_no(pre: list[str], post: list[str]) -> bool:
    """'there is no solution', 'no real roots', 'has no limit': 'no' is a determiner, not a repair."""
    prev = _bare(pre[-1]) if pre else ""
    nxt = _bare(post[0]) if post else ""
    if prev in ("is", "are", "has", "have", "there", "with", "of", "for", "and", "or", "by", "in", "at", "had",
                "means", "gives", "get", "got", "yes", "") or not post:
        return True
    if nxt in ("solution", "solutions", "roots", "root", "limit", "longer", "more", "less", "way",
               "matter", "problem", "real", "such", "other", "need", "change", "doubt"):
        return True
    return False


def _remove_asides(ws: list[str], d: Discourse) -> list[str]:
    low = [_bare(w) for w in ws]
    for i in range(len(ws)):
        for pat in ASIDE_STARTS:
            if _match_at(ws, i, pat):
                # an aside runs to the end of the utterance (asides are said after the main sentence)
                if i == 0:
                    d.nothing = True
                    d.dropped.append(" ".join(ws))
                    d.notes.append("only an aside: nothing to write")
                    return []
                kept = ws[:i]
                while kept and kept[-1] in (",", ".", "...", ":", ";", "-"):
                    kept.pop()
                kept = [w.rstrip(",;:") if k == len(kept) - 1 else w for k, w in enumerate(kept)]
                d.dropped.append(" ".join(ws[i:]))
                d.asides.append(" ".join(ws[i:]))
                d.notes.append("aside dropped: " + " ".join(ws[i:]))
                return kept
    joined = " ".join(low)
    for tail in ASIDE_TAIL:
        if joined.endswith(tail.replace("'", "'")):
            d.risks.append("words that sound like an aside were kept")
    return ws


def _writes_a_formula(rest: list[str]) -> bool:
    """In prose: is what follows "write" or "add" a formula ("write x squared plus one"), not a task ("write a mail to Anna",
    "add a to the list")?"""
    low = [_bare(w) for w in rest if _bare(w)]
    if "to" in low[1:6] and low[0] in ("a", "the", "an") or low[1:2] == ["to"]:
        return False
    if low and low[0] in ("the", "a", "an") and len(low) > 1 and _kind(low[1]) != "op":
        low = low[1:]
    if len(low) > 1 and _kind(low[0]) == "num" and low[1].endswith("s") and _kind(low[1]) == "word" and low[1] not in _AFTER_A_NUMBER:
        return False  # "write two tests for the parser"
    if low[:1] == ["function"] and len(low) > 1 and _kind(low[1]) == "letter":
        return True  # "write the function f of x equals", but not "write a function that returns"
    return bool(low) and (_kind(low[0]) in ("letter", "num", "fn") or low[0] in _FORMULA_NOUNS)


_FORMULA_NOUNS = {"matrix", "vector", "formula", "equation", "square", "cube", "root", "fraction", "partial", "minus", "plus", "negative",
                  "open", "capital", "for", "there", "ket", "bra", "set", "double", "triple", "second", "absolute", "quantity"}
_AFTER_A_NUMBER = {"is", "belongs", "divides", "approaches", "halves", "thirds", "quarters", "fifths", "sixths", "eighths", "tenths", "degrees"}


def _commands(ws: list[str], d: Discourse, prose: bool = False) -> list[str]:
    low = " ".join(_bare(w) for w in ws)
    for pre in EDIT_PREFIXES:
        if low.startswith(pre + " "):
            n = len(pre.split())
            d.edit = "replace_previous"
            d.notes.append("command: replace the previous formula")
            d.dropped.append(" ".join(ws[:n]))
            return ws[n:]
    for pre in WRITE_PREFIXES:
        if low.startswith(pre + " "):
            n = len(pre.split())
            rest = ws[n:]
            nxt = _bare(rest[0]) if rest else ""
            # "write x as ..." / "write it out" are prose instructions about writing, keep them
            if nxt in ("it", "this", "that", "out", "them", "me", "your", "my", "down") or len(rest) < 2 and \
                    _kind(nxt) == "word":
                return ws
            if pre in ("add", "insert", "type") and _kind(nxt) not in ("letter", "num", "fn") and \
                    nxt not in ("the", "a", "an"):
                return ws
            if prose and not _writes_a_formula(rest):
                return ws
            d.notes.append("command word dropped: " + " ".join(ws[:n]))
            d.dropped.append(" ".join(ws[:n]))
            return rest
    return ws


def _fillers(ws: list[str], d: Discourse) -> list[str]:
    out: list[str] = []
    dropped: list[str] = []
    for w in ws:
        b = _bare(w)
        if b in FILLERS and (w.strip(",.") == w or True):
            dropped.append(w)
            # keep a pause the filler carried ("uh," -> ",") only if the previous word had none
            continue
        if out and b and b == _bare(out[-1]) and b in STUTTER and not out[-1].endswith((",", ".")):
            dropped.append(w)
            continue
        out.append(w)
    if dropped:
        d.notes.append("fillers and repeats dropped: " + " ".join(dropped))
    return out


def _repairs(ws: list[str], d: Discourse) -> list[str]:
    for _round in range(4):
        found = False
        for i in range(1, len(ws)):
            for pat, cert in CUES:
                if not _match_at(ws, i, pat):
                    continue
                pre = [w for w in ws[:i] if w != "..."]
                post = ws[i + len(pat):]
                while post and post[0] in (",", "...", "."):
                    post = post[1:]
                if post:
                    post = [post[0].lstrip(",")] + post[1:]
                pre = [w.rstrip(",.") if k == len(pre) - 1 else w for k, w in enumerate(pre)]
                pre = [w for w in pre if w]
                if not pre or not post:
                    continue
                if pat == ("no",) and _prose_no(pre, post):
                    continue
                if pat == ("i", "mean") and i > 0 and _bare(ws[i - 1]) in ("what", "do", "you", "will", "would",
                                                                            "the", "arithmetic", "geometric"):
                    continue
                if (pat == ("wait",) and _bare(post[0]) in ("for", "until", "a", "till")) or \
                        (pat == ("sorry",) and _bare(post[0]) in ("for", "about")):
                    continue
                k, score = _align(pre, post)
                restated = _restatement(pre, post)
                if restated > max(score, 0.0) and (k < 0 or restated >= 0.7):
                    k, score = 0, restated  # the repair says the whole thing again with one part changed
                # the repair ends at the next pause or the end; anything said after the repaired stretch stays
                if k < 0:
                    if pat == ("no",):
                        continue  # a bare "no" with nothing it restates is prose
                    d.risks.append(f"self-repair '{' '.join(pat)}' with nothing it clearly restates")
                    k = 0
                    score = 0.0
                conf = cert * (0.5 + 0.5 * score)
                d.notes.append(f"self-repair: '{' '.join(pre[k:])}' replaced by '{' '.join(post)}' "
                               f"(cue '{' '.join(pat)}', sure {conf:.2f})")
                if conf < 0.6:
                    d.risks.append(f"unsure which words the self-repair '{' '.join(pat)}' replaces")
                d.dropped.append(" ".join(pre[k:]) + " " + " ".join(ws[i:i + len(pat)]))
                ws = pre[:k] + post
                found = True
                break
            if found:
                break
        if not found:
            break
    return ws


def clean(text: str, prose: bool = False) -> tuple[str, Discourse]:
    d = Discourse(text=text)
    ws = _words(_strip_pauses(text))
    if not ws:
        return "", d
    ws = _remove_asides(ws, d)
    if d.nothing:
        d.text = ""
        return "", d
    ws = _commands(ws, d, prose)
    ws = _fillers(ws, d)
    ws = _repairs(ws, d)
    ws = [w for w in ws if w != "..."]
    if not ws or all(_bare(w) in FILLERS or not _bare(w) for w in ws):
        d.nothing = True
        d.notes.append("only fillers: nothing to write")
        d.text = ""
        return "", d
    out = " ".join(ws)
    out = re.sub(r"(?<!\s)\s+([,.;:])", r"\1", out)
    out = re.sub(r"^[,.;:]\s*", "", out)
    d.text = out
    return out, d
