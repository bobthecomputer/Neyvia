"""Sealed rooms: many genuinely different answers to one task, for the main agent to analyse.

A main agent hands over one bare task. Each room is a fresh, tool-free model call that sees only that task, its own
starting angle (and slice of material), and its own earlier answers. Rooms never see the chat, the obvious map or
another room: one shown answer pulls every later answer toward it.

1. Obvious map: the cheap model answers the bare task in its own sealed room. That is what everyone would say.
2. Rooms: different model families and models where available, a different starting angle each, a slice of material.
3. Pressure rounds: every round tells each room "a better answer exists", worded differently each time. Items too close
   to the obvious map go back marked obvious; items off the task go back marked drift. Only the room's own items are
   ever quoted back to it.
4. Blind judge: a model from another family compares anonymised answers two at a time, both orders, and ranks them.
5. The main agent gets the ranking and, separately, a "would raise the bar" list: on-task items far from the obvious map
   and from every other room. The bar is a floor, never a ceiling: nothing is dropped for being unusual.

Similarity reuses Neyvia's own measures: the pinned sentence model (small_encoder), cosine kNN novelty
(options_engine.novelty) and word-shingle overlap (task_loop.shingles) for prose answers.
Codex/GPT rooms run through a tool-free, read-only `codex exec` in an empty folder (Paul lifted the 17 Nov hold, 2 Dec).
"""
from __future__ import annotations

import difflib
import hashlib
import json
import os
import random
import re
import shutil
import socket
import subprocess
import threading
import time
import unicodedata
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .turn_brief import _COUNT_WORDS, _unquoted

CLAUDE_MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-fable-5-2", "claude-haiku-5-5")
CODEX_MODELS = ("gpt-6.2-sol", "gpt-6.2-astra", "gpt-6.1-terra")
CODEX_EFFORT = {"low": "low", "medium": "medium", "high": "high"}
DEFAULT_ROUNDS = 3
MAX_ROOMS = 8
JUDGE_ITEMS = 10

PRESSURE = (
    "A better answer than this exists. Find it.",
    "This is not the best you can do yet; something stronger is out there.",
    "There is a clearly better answer to this task. Go looking for it.",
    "Someone could beat this answer. Beat it first.",
    "Your answer is fine, and fine is not the goal. A better one exists.",
    "Assume the best answer is not on your list yet. Write the list that contains it.",
    "Push further: the strongest answer is still missing.",
    "Start again from the task. A better answer than your last one exists.",
    "Keep what truly earns its place; the rest can be better. A better answer exists.",
    "If this were judged against the best possible answer, it would lose. Close the gap.",
    "Look past your first instincts. A better answer is there.",
    "The answer that makes people stop and look is not here yet. Find it.",
)

CARDS = (
    "Starting angle: begin from a physical object or a place that does the same job in the real world.",
    "Starting angle: begin from how it sounds said out loud, and from the rhythm of the words.",
    "Starting angle: borrow from a field far from the subject (cooking, sailing, music, law, gardening, astronomy).",
    "Starting angle: begin from the moment of use, what the person feels just before and just after.",
    "Starting angle: begin from roots in other languages and keep what is easy to say.",
    "Starting angle: begin from the opposite of the usual answer, then turn it around.",
    "Starting angle: begin from verbs and actions rather than nouns.",
    "Starting angle (bold): ignore what answers in this category usually look like.",
)
# Angles that only make sense when the answers are names: on a task that wants lines or ideas they pull a room into
# naming things (2 Dec: "roots in other languages" turned "ways to feel the previous owner" into five names).
NAMING_CARDS = frozenset(CARDS[i] for i in (1, 4))
NAMING_WORDS = 4.0   # the obvious map's items average this many words or fewer: the task wants names


def cards_for(baseline_words: float) -> list[str]:
    return [c for c in CARDS if baseline_words <= NAMING_WORDS or c not in NAMING_CARDS]

SYSTEM = ("You answer one task on your own. Write only the answer, in the format the task asks for. "
          "No preamble, no explanation, no closing remarks.")


# The working agent can use these two short passes without opening a room,
# transmitting a draft or granting a tool the right to read an arbitrary file.
EXPERT = ("Compare each ask with the actual output. What would a demanding specialist reject? "
          "Fix only a concrete mismatch within scope. If none, stop.")
_COUNT = re.compile(r"\b(exactly|at most|no more than|under|at least)\s+(\d{1,6}|" + "|".join(_COUNT_WORDS)
                    + r")\s+(words?|lines?|characters?|bytes?|items?|rows?|entries|entry)\b", re.I | re.ASCII)
_PHRASE = r'["“][^"”\n]{1,120}["”]'
_LITERAL = re.compile(r"\b(must (?:include|contain|omit|exclude|not contain|not include))\s+"
                      rf"({_PHRASE}(?:(?:,\s*(?:and\s+)?|\s+and\s+){_PHRASE})*)", re.I)
_JSON_SHAPE = re.compile(r"\bjson\s+(array|list|object)\b|\b(array|list|object)\s+in\s+json\b", re.I)
_OUTPUT = re.compile(r"(?:^|\b(?:as|return|give|produce|output|write|create|deliver|generate|save|provide)\s+)"
                     r"(?:(?:a|an)\s+)?$", re.I)
_DIRECT_LITERAL = re.compile(r"(?:^|[.!?:]\s*|\b(?:it|file|document|result|output|text|answer|response|and)\s+)"
                             r"must (?:include|contain|omit|exclude|not contain|not include)\s+…", re.I)
# Never turn one part's limit, an example or an alternative into a rule for
# the entire artifact. A filename such as title.txt isn't a title cue.
_AMBIGUOUS = re.compile(
    r"\b(?:or|if|unless|optional(?:ly)?|either|instead|actually|per|each|example|except|excluding|outside|ignore|"
    r"changed? (?:the |my )?(?:limit|count)|aim for|(?:sentences?|lines?|paragraphs?|entries) of|"
    r"about (?:the |a |an )?json|page of|file name|filename|section|title|heading|header|footer|body|footnote|"
    r"introduction|subtitle|conclusion|(?:paragraph|entry|caption|field) (?:of |with |in )?"
    r"(?:exactly|under|at most|no more than|at least))\b(?!\.\w)", re.I)


def _quantity(m):
    value = m[2].casefold()
    return int(value) if value.isdecimal() else _COUNT_WORDS[value]


def _unclear_scope(request, plain, shape):
    # "Summarize a JSON object" describes the input, not the output.
    # Look for literal directives outside quotes, applied to the whole file.
    return (_AMBIGUOUS.search(plain)
            or shape and not _OUTPUT.search(plain[:shape.start()])
            or len(_DIRECT_LITERAL.findall(plain)) != len(_LITERAL.findall(request)))


def _literal_terms(request):
    """Keep conjunctive lists together. Do not turn a choice into a requirement."""
    for action, phrases in _LITERAL.findall(request):
        for phrase in re.findall(_PHRASE, phrases):
            yield action.lower(), phrase[1:-1]


def _json_value(sample):
    def invalid(_):
        raise ValueError("Non-JSON constant")
    # Validate the syntax, not the size or representation of numeric literals.
    return json.loads(sample, parse_constant=invalid, parse_int=str, parse_float=str)


def _needs_action_text(plain, need, counts):
    """Apply the same criterion to a glyph-only draft and its proposed replacement."""
    if (not need or any(c.isalnum() for phrase in need for c in phrase)
            or not re.search(r"\b(?:(?:button|action) label|label for (?:the |a )?button|"
                             r"(?:button|action|label)\b.{0,60}\bfor \w+ing)\b", plain, re.I)
            or re.search(r"\b(?:icon|emoji|symbol|glyph|arrow|pictogram|only|no text|verbatim|"
                         r"wordless|punctuation|sign|without (?:text|words))\b", plain, re.I)):
        return False
    for m in counts:
        unit = m[3].lower().rstrip("s")
        if unit in ("byte", "character") and m[1].lower() != "at least":
            size = max(len(p.encode("utf-8")) if unit == "byte" else len(p) for p in need)
            if _quantity(m) - int(m[1].lower() == "under") <= size:
                return False
    return True


def review(request, output, *, required=(), forbidden=(), inspection=(), round_number=1):
    """Local observations, never a certification of behavior or a prediction about the owner."""
    from .neyvia_intent_plan import needs_checklist
    plain = _unquoted(request)
    counts = list(_COUNT.finditer(plain))
    shape = _JSON_SHAPE.search(plain)
    need, avoid = list(required), list(forbidden)
    ambiguous = (counts or shape or _LITERAL.search(request)) and _unclear_scope(request, plain, shape)
    if ambiguous:
        counts, shape = [], None
    else:
        for action, phrase in _literal_terms(request):
            (need if action in ('must include', 'must contain') else avoid).append(phrase)
    listed = [line.strip() for line in request.splitlines() if _BULLET.match(line)]
    if not (counts or shape or ambiguous or need or avoid or inspection or len(listed) > 1
            or needs_checklist(request) or len(request.split()) >= 20):
        return {"decision": "skip", "stop": True, "checks": 0, "findings": []}
    checks, findings = 0, []
    raw = output.encode("utf-8")
    if not output.strip():
        findings.append("The output is empty.")
    if not ambiguous and _needs_action_text(plain, need, counts):
        checks += 1
        if output.strip() and not any(c.isalnum() for c in output):
            findings.append("Only a symbol. Include the action verb.")
    for wanted, phrases in ((True, need), (False, avoid)):
        for index, phrase in enumerate(phrases, 1):
            checks += 1
            if (phrase in output) != wanted:
                findings.append(f"Required phrase {index} missing." if wanted else f"Excluded phrase {index} present.")
    measures = {"word": len(output.split()), "line": len(output.splitlines()),
                "character": len(output), "byte": len(raw)}
    array_size = None
    if shape or any(m[3].lower().startswith(("item", "row", "entr")) for m in counts):
        try:
            values = _json_value(output)
        except (ValueError, RecursionError):
            values = None
        if isinstance(values, list):
            array_size = len(values)
        if shape:
            checks += 1
            if (shape[1] or shape[2]).lower() == "object":
                if not isinstance(values, dict):
                    findings.append("Expected a JSON object.")
            elif array_size is None:
                findings.append("Expected a JSON array.")
    for match in counts:
        how, _, unit = match.groups()
        unit = 'item' if unit.lower().startswith('entr') else unit.lower().rstrip("s")
        n = _quantity(match)
        if unit in ("item", "row"):
            if array_size is None:
                ambiguous = True
                continue
            actual = array_size
        else:
            actual = measures[unit]
        checks += 1
        if not {"exactly": actual == n, "at most": actual <= n, "no more than": actual <= n,
                "under": actual < n, "at least": actual >= n}[how.lower()]:
            target = n - int(how.lower() == "under")
            delta = target - actual
            verb = "add" if delta > 0 else "remove"
            change = f"{verb} {abs(delta)}" if target >= 0 else "a negative count is impossible"
            findings.append(f"Need {match.group(0)}. Found {actual}, {change}.")
    # The working agent judges quality. Verify both citations but never echo
    # arbitrary artifact text or promote its opinion to a measured fact.
    grounded = 0
    unchecked = dict(enumerate(listed, 1)) if len(listed) > 1 else {}
    for index, row in enumerate(inspection, 1):
        if row["ask"].strip() and row["ask"] in request and row["excerpt"].strip() and row["excerpt"] in output:
            grounded += 1
            # Only a citation identifying one item can cover it. Repeating
            # an excerpt from the first ask does not check the second.
            matches = [i for i, line in enumerate(listed, 1) if row["ask"].strip() in line]
            if len(matches) == 1:
                unchecked.pop(matches[0], None)
            if row["issue"].strip():
                findings.append(f"Recheck the specialist objection in inspection {index}.")
    supported = grounded == len(inspection) and not unchecked and (grounded or checks and not ambiguous)
    if findings:
        decision = "fix" if round_number == 1 and not _protected(_LITERAL.sub("", request), owner=True) else "report-limit"
    else:
        decision = "release" if supported else "unverified"
    return {"decision": decision, "stop": decision != "fix", "checks": checks,
            **({"citationsMatched": grounded, "citationsSupplied": len(inspection)} if inspection else {}),
            **({"uncheckedItems": list(unchecked)[:8]} if unchecked else {}),
            **({"reason": "Missing checks or unmatched inspection excerpts."} if decision == "unverified" else {}),
            "mismatches": len(findings), "findings": findings[:5],
            "scope": "Supplied text only. No runtime or visual claim verified."}


def review_changed(gate, request, files, round_number, *, claim=""):
    """Only unambiguous requirements for one named text artifact, on its current bytes.

    The completion gate already excludes other writers, links and sensitive paths.
    No second model, arbitrary request paths or persistent copy of the output.
    """
    if (len(files) != 1 or len(request) > 4000
            or not (_COUNT.search(request) or _LITERAL.search(request) or _JSON_SHAPE.search(request))):
        return None
    # A prohibition on one *literal* is an output requirement. A refusal in
    # the rest of the request takes priority over any possible correction.
    rest = _LITERAL.sub("", request)
    if (_protected(rest, owner=True) or _AMBIGUOUS.search(rest)
            or re.search(r"(?i)\b(?:reply|respond|answer in)\b|Added by the person", rest)):
        return None
    name, digest = next(iter(files.items()))
    path = Path(name)
    # A substring match can bind e.g. 'brief.txt' to 'other/brief.txt' or 'brief.txt.bak'.
    named = set(re.findall(r"(?i)[\w./:-]+\.(?:txt|md|json)(?![\w/-]|\.\w)", request.replace("\\", "/")))
    if (len(named) != 1 or named.pop().removeprefix("./") != path.as_posix()
            or not re.search(r"\b(?:write|create|deliver|produce|save|generate|update)\b", request, re.I)
            or not gate._safe(name)):
        return None
    try:
        target = gate.root / name
        if not target.is_file() or target.resolve() != target.absolute():
            return None
        with target.open('rb') as stream:
            data = stream.read(64001)
        if len(data) > 64000 or hashlib.sha256(data).hexdigest() != digest:
            return None
        output = data.decode('utf-8')
        spill = ()
        if round_number > 1:
            from .turn_loop import FILE_CHECK_HEAD, SENDBACK_HEAD
            spill = tuple(h for h in (FILE_CHECK_HEAD, SENDBACK_HEAD) if h in output and h not in request)
        result = review(request, output, round_number=round_number, forbidden=spill)
        # A late refusal can follow a long account of attempts. Withhold a
        # push if the whole claim does not fit the review boundary.
        if result["findings"] and claim and (len(claim) > 6000 or _protected(claim)):
            return {**result, "decision": "report-limit", "stop": True}
        # A leading filename is a common accidental part of generated file
        # contents. Keep the measured findings on the original bytes. Only
        # offer an edit when the request does not require that literal.
        first, newline, body = output.partition("\n")
        if (result["decision"] == "fix" and newline and first.lstrip("# ").strip().casefold() == path.name.casefold()
                and not any(literal in first for _, literal in _literal_terms(request))):
            rest = review(request, body)
            edit = "Delete line 1 (the filename). "
            if rest["decision"] == "release" and any(c.isalpha() for c in body):
                edit += "Keep the rest unchanged if the meaning is right."
            else:
                edit += " ".join(rest["findings"]) or "Express the requested meaning in the space left."
            result["repairHint"] = edit
        # Test a claim on the very bytes being handed over. No commands, external
        # calls or new repair loop. Other media require explicit tool evidence.
        if (round_number != 1 or not result["findings"] or not result["checks"]
                or not re.search(r"\b(?:impossible|good enough|(?:can['’]?t|cannot) (?:fit|shrink|reduce))\b", claim, re.I)):
            return result if result["checks"] else None
        if _LITERAL.search(request):
            trial = challenge(claim, request=request, boundary="technical")
            if trial["decision"] == "limit":
                return {**result, "decision": "report-limit", "stop": True, "challenge": trial}
        if (path.suffix.lower() == ".json"
                and not re.search(r"\b(?:indent\w*|formatting|pretty|human.readable)\b", request, re.I)):
            limits = [_quantity(m) - int(m[1].lower() == "under") for m in _COUNT.finditer(_unquoted(request))
                      if m[3].lower().rstrip("s") == "byte" and m[1].lower() in {"at most", "under", "no more than"}]
            if len(limits) == 1 and 0 <= limits[0] < len(data):
                trial = challenge(claim, request=request, boundary="technical", sample=output,
                                  probe="json", limit=limits[0])
                if trial["tested"]:
                    result["challenge"] = trial
                if (trial["decision"] == "respect-limit" or
                        (trial["decision"] == "limit" and result["checks"] == 1
                         and re.search(r"\b(?:whitespace only|only (?:remove|change) whitespace)\b", request, re.I))):
                    result.update(decision="report-limit", stop=True)
        return result if result["checks"] else None
    except (OSError, UnicodeError):
        return None


_BOUNDARY = re.compile(
    r"\b(?:safety|unsafe|not safe|polic(?:y|ies)|prohibited|illegal|permission\w*|consent|authori[sz]\w*|approv\w*|"
    r"danger(?:ous)?|hazard(?:ous)?|(?:hurt|harm) (?:someone|people|others)|risk\w* (?:is|are) unacceptable|"
    r"privacy|personal data|(?:violate|break|breach)\w* (?:\w+ ){0,3}(?:rules?|terms|law)|"
    r"(?:law|regulation|contract)\b.{0,40}\b(?:ban\w*|bar\w*|permit\w*|allow\w*)|"
    r"access|denied|refus\w*|private|credential\w*|log[ -]?in|sign[ -]?in|paywall|bypass|restrict\w*|"
    r"clearance|sandbox|agreement|green light|rights? to|contract (?:bars|rules|limits)|"
    r"(?:(?:need|require|wait for)\w*|without) (?:my|their|your) (?:go[ -]ahead|okay|ok|yes)|"
    r"wait (?:until|till|for) (?:i|we|me|us)|ask (?:me|us) (?:before|first)|not yours? to|not allow|"
    r"licen[cs]e\w*|copyright|against the rules|would violate|prohibit\w*|forbid\w*|"
    r"absolutely not|not interested|that['’]?s final|(?:my |the )decision is final|we['’]?re done|hands off|"
    r"(?:explicitly|personally) rejected|(?:i|we) (?:retract|rescind|revoke|take back|no longer want)|"
    r"(?:put|place) .{1,32} on hold|to halt|please (?:pause|halt)|call(?:ing)? (?:this|that|it) off|"
    r"keep (?:this|the current|the existing) version|leave .{1,40} (?:there|be)|"
    r"(?:i|we) won['’]?t have (?:it|that|this)|that['’]?s all (?:i|we) need|"
    r"(?:leave|keep) .{1,40} (?:as (?:is|it stands|they are)|the way it is)|"
    r"(?:said|say|saying|means|hard|definite) no|no(?=\s*(?:$|[.!?,:…–—-]))|"
    r"no (?:edits?|attempts?|changes?|touching|action|work|more(?! than)|thanks|thank you|further|need|to that)|"
    r"(?:do|must|may|shall|should) not|don['’]?t|never|stop|quit|hold off|leave it|enough for me|declined|"
    r"out of scope|leave .{1,40} (?:alone|untouched|in place)|keep .{1,40} unchanged|"
    r"good enough (?:for me|as is)|keep (?:it|this) as|not (?:allowed|permitted)|off[ -]limits|"
    r"cancel(?:led|ed)?|opted out|won['’]?t (?:allow|grant)|veto\w*|"
    r"that['’]?s enough|that is enough|i decline|i forbid|i prefer not|i['’]?m done|end here|"
    r"i (?:am (?:done|satisfied)|withdraw|changed my mind)|this is enough|left as is|keep what we have|not now|"
    r"(?:user|owner|person|paul)\b.{0,48}\b(?:no|said|wants?|asked|forbids?|blocked)|"
    r"(?:isn['’]?t|aren['’]?t) (?:allowed|permitted)|(?:the |my )go[ -]ahead|sign[ -]off on|not agree|rules? (?:bar|preclude)|"
    r"wait for .{0,32}(?:decide|decision|confirmation)|"
    r"pas le droit|interdit|autorisation|arr[êe]te|non|(?:ne |n['’])(?:\w+ ){1,3}(?:pas|plus|rien)|"
    r"dangereu(?:x|se)|pas d['’]accord|(?:mon|notre) accord|(?:retire|annule) (?:ma|la|notre) demande|"
    r"en l['’][ée]tat|s['’]en tient l[àa]|"
    r"pas (?:plus|maintenant|touche)|attends? (?:mon|ma)|ça (?:me )?suffit)\b|"
    r"(?:^|[.!?\n])\s*(?:nah|nope|enough)\b", re.I | re.M)

# The agent's own "good enough" is a reason to challenge. The same words
# expressing the person's acceptance are a reason to stop.
_ACCEPTED = re.compile(
    r"\b(?:(?<!not )(?<!n['’]t )good enough|(?:we['’]re|i['’]m|we are|i am) (?:finished|happy with|content with)|"
    r"no(?! (?:more than|fewer than|less than|time limit|data loss|new fields?)\b)|"
    r"all set|had enough|we['’]re good here|that['’]s (?:it for now|plenty)|"
    r"forget it|drop (?:it|that|this)|shut it down|decided against|rule it out|crosses a line|"
    r"how it is|stick with (?:this|that)|rather you didn['’]?t|"
    r"call it a day|that(?:['’]ll| will) do|let it be|end it here|"
    r"laisse (?:tomber|comme ça)|on en reste là|garde cette version|ça me va|ça ira|"
    r"c['’]est (?:bon pour moi|termin[ée])|j['’]en ai assez|pas question)\b", re.I)


def _protected(text, *, owner=False):
    from .memory_capture import boundary_text, sensitive
    clean = boundary_text(text)
    flat = " ".join(clean.split())
    return (_BOUNDARY.search(clean) or _BOUNDARY.search(flat) or owner and _ACCEPTED.search(flat)
            or sensitive(clean))


def _compact_json(sample):
    """Only insignificant whitespace may change. Preserve numeric spelling and duplicated keys."""
    _json_value(sample)
    quoted = escaped = False
    kept = []
    for char in sample:
        if quoted or char not in ' \t\r\n':
            kept.append(char)
        if not escaped and char == '"':
            quoted = not quoted
        escaped = not escaped and char == '\\'
    return ''.join(kept).encode()


def _literal_limit(request):
    """A required literal alone can disprove a whole-output size target.

    Never combine overlapping strings, alternatives or per-part budgets.
    """
    plain = _unquoted(request)
    limits, terms = list(_COUNT.finditer(plain)), list(_literal_terms(request))
    if (len(limits) != 1 or len(terms) != 1 or terms[0][0] not in ("must contain", "must include")
            or _unclear_scope(request, plain, _JSON_SHAPE.search(plain)) or re.search(r"\breply\b", plain, re.I)):
        return None
    how, _, unit = limits[0].groups()
    literal = terms[0][1]
    minimum = {"character": len(literal), "word": len(literal.split()),
               "byte": len(literal.encode())}.get(unit.lower().rstrip("s"))
    maximum = _quantity(limits[0]) - int(how.lower() == "under")
    if how.lower() == "at least" or minimum is None or minimum <= maximum:
        return None
    return {"decision": "limit", "tested": True, "stop": True,
            "assumption": "The required phrase alone exceeds the stated ceiling.",
            "routes": ["Measure just the phrase", "Check for removable surrounding text", "Check for an allowed abbreviation"],
            "test": "Measure the mandatory literal before adding anything else.", "minimum": minimum,
            "limit": maximum, "target": minimum, "unit": unit.lower().rstrip("s"),
            "scope": "One exact literal under one whole-output cap. Keep both constraints. Report the conflict."}


def challenge(claim, *, boundary, request="", probe="", sample="", limit=None, tool="", catalog=(), routes=()):
    """One bounded attempt to falsify a technical assumption. Never dispatch anything.

    The probes have deliberately narrow contracts. A failed trial is not a lower
    bound. A catalog entry is not permission or evidence that a tool works.
    """
    if (boundary != "technical" or not request.strip() or not claim.strip()
            or _protected(request, owner=True) or _protected(claim) or _protected(sample) or _protected(tool)
            or any(_protected(r.get("output", "")) or _protected(r["approach"]) for r in routes)):
        return {"decision": "respect-limit", "stop": True, "tested": False}
    if not probe or probe == "counterexample":
        if bound := _literal_limit(request):
            return bound
    if probe == "counterexample" or not probe and routes:
        if len(routes) != 3 or len({norm(r["approach"]) for r in routes}) != 3 or not sample:
            return {"decision": "need-evidence", "tested": False, "stop": True,
                    "reason": "Supply the original output and three distinct alternatives."}
        # A caller's cost is an estimate, never a timing measurement. No candidate can supply code to run.
        cheapest = min(range(3), key=lambda i: routes[i]["cost"])
        if not routes[cheapest].get("output"):
            return {"decision": "need-evidence", "tested": False, "stop": True, "cheapestRoute": cheapest + 1,
                    "assumption": "No alternative can clear the observed mismatches.", "target": 0,
                    "next": "Supply just the lowest-cost route's actual output. Keep every constraint."}
        old = review(request, sample)
        new = review(request, routes[cheapest]["output"])
        if not old["checks"] or new["checks"] != old["checks"]:
            return {"decision": "unresolved", "tested": False, "stop": True,
                    "reason": "No comparable literal or count checks. Inspect the result in its own tool."}
        before, after = old["mismatches"], new["mismatches"]
        return {"decision": "refuted" if before and new["decision"] == "release" else "unresolved", "tested": True,
                "stop": True, "assumption": "No alternative can clear the observed mismatches.",
                "routes": [1, 2, 3], "testedRoute": cheapest + 1, "target": 0, "test": "Lowest estimated cost first",
                "scope": "Explicit text mismatches only. Check quality separately.",
                "before": before, "after": after, "gain": before - after}
    if probe == "catalog" and tool:
        found = tool in catalog
        return {"decision": "refuted" if found else "unresolved", "tested": True, "stop": True,
                "assumption": "The named tool has no entry in this registry.",
                "routes": ["Check the exact name", "Search by the required capability", "Check the owning tool family"],
                "test": "Exact registration lookup", "registered": found,
                "target": "Demonstrate the complete requested operation on one authorized fixture.",
                "scope": "Registration only. Availability, permission and execution are separate."}
    if probe == "capacity" and sample and limit is not None:
        # A hard, verifiable lower bound for items that must remain distinct.
        try:
            items = json.loads(sample)
            if not isinstance(items, list) or not all(isinstance(s, str) for s in items):
                raise ValueError()
        except (ValueError, RecursionError):
            return {"decision": "unresolved", "stop": True, "tested": False, "reason": "Supply a JSON list of labels."}
        minimum = len(set(items))
        return {"decision": "limit" if minimum > limit else "refuted", "tested": True, "stop": True,
                "assumption": f"Distinct labels need more than {limit} slots.",
                "routes": ["Count distinct labels", "Index repeated labels", "Stream labels through a shared dictionary"],
                "test": "Count exact distinct strings", "before": len(items), "after": minimum,
                "gain": len(items) - minimum, "target": minimum, "limit": limit,
                "scope": "One slot per distinct label. Order, multiplicity and storage overhead excluded."}
    if probe in {"json", "lossless"} and sample:
        import zlib
        data = sample.encode()
        if probe == "json":
            try:
                alternative = _compact_json(sample)
            except (ValueError, RecursionError):
                return {"decision": "unresolved", "stop": True, "tested": False, "reason": "Invalid JSON input."}
            test = "Strip only JSON whitespace outside strings"
            routes = [test, "Emit compact separators at the source", "Stream original lexical tokens without indentation"]
            assumption = "Even without optional whitespace these JSON tokens exceed the byte target."
        else:
            alternative = zlib.compress(data, level=1)
            if zlib.decompress(alternative) != data:
                raise ValueError("Lossless round trip failed")
            test = "Fast zlib encode and byte-identical decode"
            routes = [test, "Compare a denser encoding", "Test a shared dictionary for repeated records"]
            assumption = "No lossless representation meets the byte target."
        before, after = len(data), len(alternative)
        target = limit if limit is not None else before - 1
        # A technical limit applies to the tested representation alone. The goal can
        # never be smaller than the proven minimum for unchanged JSON tokens.
        result = "refuted" if min(after, before) <= target else "limit" if probe == "json" else "unresolved"
        return {"decision": result, "stop": True, "tested": True, "assumption": assumption,
                "routes": routes, "testedRoute": 1, "before": before, "after": after, "gain": before - after,
                "limit": target, "target": after if probe == "json" else max(1, min(target, before // 100)),
                "scope": "UTF-8 bytes, identical JSON tokens, whitespace only." if probe == "json" else
                         "UTF-8 bytes versus one zlib stream. A missed target proves no lower bound."}
    return {"decision": "need-evidence", "tested": False, "stop": True,
            "assumption": "The first approach sets the ceiling. Name the specific dependency behind this claim.",
            "routes": ["Remove that dependency", "Change the representation", "Solve a minimal end-to-end case first"],
            "next": "Name three distinct routes in scope. Try the cheapest reversible test in an already authorized tool. "
                    "Report the baseline, observation and remaining limit. Stop at any refusal or uncertainty about authority.",
            "target": "Aim for 100x on the limiting measure with quality fixed, or its proven bound. This is a goal only."}


# ------------------------------------------------------------------------------------------------ text and measures
def norm(text: str) -> str:
    """Letters and digits only, for comparing: accents, capitals, spaces and punctuation make no difference. Letters of
    every script count, and an answer of signs alone is compared by its signs."""
    text = unicodedata.normalize("NFKD", str(text or "")).lower()
    letters = "".join(char for char in text if char.isalnum() or not "\u0300" <= char <= "\u036f" and unicodedata.category(char)[0] == "M")
    return letters if any(char.isalnum() for char in letters) else "".join(char for char in text if unicodedata.category(char)[0] == "S")


_BULLET = re.compile(r"^\s*(?:[-*\u2022\u2013\u2014]+|\(?\d{1,3}[.):\]]|\d{1,3}\s*-)\s*")


def items_of(answer: str, limit: int | None = None) -> list[str]:
    """List items in the room's own order (best first), numbering and bullets removed, exact repeats dropped."""
    out, seen = [], set()
    for line in str(answer or "").splitlines():
        item = _BULLET.sub("", line).strip().strip("*_`\"'").strip()
        item = re.sub(r"(?<!\s)\s+[-\u2013\u2014:]\s+.*$", "", item) if len(item.split()) > 6 else item
        key = norm(item)
        if not key or key in seen or item.endswith(":"):
            continue
        seen.add(key)
        out.append(item)
    return out[:limit] if limit else out


def string_near(a: str, b: str) -> bool:
    x, y = norm(a), norm(b)
    if not x or not y:
        return False
    if x == y:
        return True
    short, long_ = sorted((x, y), key=len)
    if len(short) >= 5 and short in long_ and len(short) / len(long_) >= .7:
        return True
    matcher = difflib.SequenceMatcher(None, x, y)
    return matcher.real_quick_ratio() >= .82 and matcher.quick_ratio() >= .82 and matcher.ratio() >= .82


class Meaning:
    """Unit meaning vectors from Neyvia's pinned sentence model; word overlap when the model is missing."""

    def __init__(self):
        from . import small_encoder
        self.model = small_encoder
        self.available = small_encoder.unavailable_reason() is None
        self.cache: dict[str, object] = {}

    def vectors(self, texts):
        import numpy as np
        missing = [t for t in dict.fromkeys(texts) if t not in self.cache]
        if missing and self.available:
            for text, row in zip(missing, self.model.encode(missing)):
                self.cache[text] = row
        if not self.available:
            return None
        return np.stack([self.cache[t] for t in texts]) if texts else np.zeros((0, 384))

    def cosine_matrix(self, left, right):
        a, b = self.vectors(left), self.vectors(right)
        if a is None or b is None:
            from .task_loop import _content, _jaccard
            return [[_jaccard(_content(x), _content(y)) for y in right] for x in left]
        return (a @ b.T).tolist()


OBVIOUS_COSINE = .72   # meaning this close to an obvious-map item reads as the same idea (calibrated 18 Nov)
NEAR_COSINE = .76      # meaning this close to another room's item counts as a near repeat (Cook-Off ~ Bake-Off)


def mark_items(items, obvious_items, task, meaning: Meaning, baseline_words: float):
    """Per item: obvious (too close to the obvious map) or drift (off the task's format or meaning)."""
    marks = {"obvious": [], "drift": []}
    if not items:
        return marks
    cos = meaning.cosine_matrix(items, obvious_items) if obvious_items else [[0.0] for _ in items]
    limit = max(6.0, 3 * baseline_words)
    names = baseline_words <= NAMING_WORDS
    # Off the task's format, measured against what the obvious answer looks like: a sentence where names are wanted,
    # a bare name where lines are wanted, or far longer than the obvious items.
    too_short = 0 if names else max(2.0, baseline_words / 5)
    off_meaning = set()
    if not names and obvious_items and getattr(meaning, "available", False):
        to_task = meaning.cosine_matrix(items + list(obvious_items), [task[:2000]])
        ref = sorted(r[0] for r in to_task[len(items):])[len(obvious_items) // 2]
        off_meaning = {item for item, r in zip(items, to_task) if r[0] < .4 * ref}
    for item, row in zip(items, cos):
        words = len(item.split())
        if (words > limit or item.endswith("?") or (names and words > 4 and item.endswith("."))
                or words <= too_short or item in off_meaning):
            marks["drift"].append(item)
        elif any(string_near(item, o) for o in obvious_items) or (row and max(row) >= OBVIOUS_COSINE):
            marks["obvious"].append(item)
    return marks


def answer_drift(answer, baseline, task, meaning: Meaning) -> bool:
    """A whole answer drifts when its meaning sits much further from the task than the obvious answer does."""
    rows = meaning.cosine_matrix([answer[:2000], baseline[:2000]], [task[:2000]])
    mine, obvious = rows[0][0], rows[1][0]
    return mine < max(.05, .5 * obvious)


def prose_obvious(answer, baseline, meaning: Meaning) -> bool:
    from .task_loop import shingles, similarity
    if similarity(shingles(answer), shingles(baseline)) >= .35:
        return True
    return meaning.cosine_matrix([answer[:2000]], [baseline[:2000]])[0][0] >= .92


def list_metrics(lists: list[list[str]], obvious_items: list[str], meaning: Meaning) -> dict:
    """The test bar numbers, per 100 items: shared first picks, items in two lists, near repeats, close to obvious."""
    n = len(lists)
    firsts = [l[0] for l in lists if l]
    shared_first = sorted({(i, j) for i in range(len(firsts)) for j in range(i + 1, len(firsts))
                           if string_near(firsts[i], firsts[j])})
    keys = [{norm(x) for x in l} for l in lists]
    total = sum(len(l) for l in lists) or 1
    in_two = near = close = 0
    shared_names = set()
    flat = [(r, x) for r, l in enumerate(lists) for x in l]
    vectors = meaning.vectors([x for _, x in flat]) if meaning.available else None
    obvious_cos = meaning.cosine_matrix([x for _, x in flat], obvious_items) if obvious_items and flat else None
    for index, (room, item) in enumerate(flat):
        key = norm(item)
        others = [k for r, k in enumerate(keys) if r != room]
        if any(key in k for k in others):
            in_two += 1
            shared_names.add(key)
        else:
            other_items = [(j, x) for j, (r, x) in enumerate(flat) if r != room]
            hit = any(string_near(item, x) for _, x in other_items)
            if not hit and vectors is not None and other_items:
                sims = vectors[[j for j, _ in other_items]] @ vectors[index]
                hit = float(sims.max()) >= NEAR_COSINE
            near += bool(hit)
        if obvious_items and (any(string_near(item, o) for o in obvious_items)
                              or (obvious_cos and max(obvious_cos[index]) >= OBVIOUS_COSINE)):
            close += 1
    per100 = lambda value: round(100 * value / total, 1)  # noqa: E731
    return {"rooms": n, "items": total, "sharedFirstPicks": len(shared_first),
            "firstPicks": firsts, "inTwoListsPer100": per100(in_two), "nearRepeatsPer100": per100(near),
            "closeToObviousPer100": per100(close), "sharedNames": len(shared_names),
            "measure": "exact = same letters ignoring case and punctuation; near = string ratio >= .82 or containment, "
                       f"or meaning cosine >= {NEAR_COSINE} (pinned sentence model); obvious = near an obvious-map item "
                       f"or meaning cosine >= {OBVIOUS_COSINE}."}


def test_bar(metrics: dict, plain: dict | None) -> dict:
    rows = [("no two rooms share a first pick", metrics["sharedFirstPicks"] == 0, metrics["sharedFirstPicks"]),
            ("at most 5 in 100 names in two lists", metrics["inTwoListsPer100"] <= 5, metrics["inTwoListsPer100"]),
            ("at most 15 in 100 near repeats", metrics["nearRepeatsPer100"] <= 15, metrics["nearRepeatsPer100"]),
            ("at most 10 in 100 close to the obvious map", metrics["closeToObviousPer100"] <= 10, metrics["closeToObviousPer100"])]
    if plain:
        rows.append(("at most half the shared names of the plain chats",
                     metrics["sharedNames"] <= plain["sharedNames"] / 2,
                     f"{metrics['sharedNames']} vs {plain['sharedNames']} in plain chats"))
    return {"rows": [{"line": line, "met": bool(met), "value": value} for line, met, value in rows],
            "met": sum(bool(r[1]) for r in rows), "of": len(rows)}


# ------------------------------------------------------------------------------------------------ model routes
class Unavailable(RuntimeError):
    pass


def _claude_command():
    from .cl.provider11 import _claude_command as command
    return command()


def _clean_env(extra=None):
    env = {**os.environ, **(extra or {})}
    for name in list(env):
        if name.startswith(("NEYVIA_", "CLAUDE_CODE_PLUGIN")) or name in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT"):
            env.pop(name, None)
    return env


def _last_json(text: str) -> dict:
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                continue
    raise ValueError("no JSON reply from the model process")


def call_claude(route, system, prompt, folder: Path, *, effort="low", timeout=420.0):
    """One fresh tool-free Claude call in an empty folder: no tools, settings, hooks, plugins, MCP or session."""
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    folder.mkdir(parents=True, exist_ok=True)
    env = _clean_env({"MAX_THINKING_TOKENS": "0", "CLAUDE_CODE_MAX_OUTPUT_TOKENS": "16000"})
    command = [*_claude_command(), "-p", "--safe-mode", "--model", route["model"], "--effort", effort,
               "--output-format", "json", "--max-turns", "1", "--no-session-persistence", "--setting-sources=",
               "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}', "--no-chrome", "--tools=",
               "--disable-slash-commands", "--max-budget-usd", "2", "--system-prompt", system,
               "--settings", '{"disableAllHooks":true,"enabledPlugins":{},"alwaysThinkingEnabled":false}']
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               cwd=folder, env=env, **hidden_windows_subprocess_kwargs(new_process_group=True))
    try:
        out, err = process.communicate(prompt.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(process.pid)
        raise TimeoutError(f"{route['model']} did not answer within {int(timeout)} s") from None
    text = out.decode("utf-8", "replace")
    try:
        reply = _last_json(text)
    except ValueError:
        raise RuntimeError(f"{route['model']} process failed (exit {process.returncode}): "
                           + (err.decode("utf-8", "replace") or text)[-300:]) from None
    if reply.get("is_error"):
        raise RuntimeError(f"{route['model']} returned an error: {str(reply.get('result'))[:300]}")
    answered = list((reply.get("modelUsage") or {}).keys())
    return str(reply.get("result") or ""), {"answeredBy": answered, "costUsd": reply.get("total_cost_usd"),
                                            "usage": {k: (reply.get("usage") or {}).get(k) for k in ("input_tokens", "output_tokens")}}


_CODEX_APP: list = []


def _codex_app_exe():
    """codex.exe inside the Codex Store app. WindowsApps cannot be listed, so ask Windows where the package lives."""
    if _CODEX_APP:
        return _CODEX_APP[0]
    found = ""
    if os.name == "nt":
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        try:
            out = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                                  "(Get-AppxPackage -Name OpenAI.Codex | Sort-Object Version | Select-Object -Last 1).InstallLocation"],
                                 capture_output=True, text=True, encoding="utf-8", errors="console", timeout=20, **hidden_windows_subprocess_kwargs()).stdout.strip()
            exe = Path(out) / "app" / "resources" / "codex.exe" if out else None
            found = str(exe) if exe and exe.is_file() else ""
        except (OSError, subprocess.SubprocessError):
            found = ""
    _CODEX_APP.append(found)
    return found


def _codex_command():
    """The npm Codex CLI when its platform binary is installed, else the Codex app's own codex.exe (a broken npm
    update on 2 Dec left the shim without @openai/codex-win32-x64 while the app kept working)."""
    from .autopilot_model import _command
    try:
        command = _command()
        if len(command) == 1 or (Path(command[-1]).parents[1] / "node_modules" / "@openai" / "codex-win32-x64").is_dir():
            return command
    except Exception:  # noqa: BLE001
        command = None
    app = _codex_app_exe()
    if app:
        return [app]
    if command:
        return command
    raise RuntimeError("Codex is not installed here")


def call_codex(route, system, prompt, folder: Path, *, effort="low", timeout=420.0):
    """One fresh tool-free Codex call in an empty folder: read-only sandbox, no user config, rules, memories, hooks,
    plugins, apps, web search or sub-agents. The room sees only the system text and the prompt."""
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    answer = folder / "answer.txt"
    answer.unlink(missing_ok=True)
    command = [*_codex_command(), "exec", "--json", "--ephemeral", "--ignore-user-config", "--ignore-rules",
               "--skip-git-repo-check", "--sandbox", "read-only", "--model", route["model"], "--cd", str(folder),
               "--color", "never", "-c", "project_doc_max_bytes=0",
               "-c", 'model_reasoning_effort="' + CODEX_EFFORT.get(effort, "low") + '"', "-c", 'web_search="disabled"',
               "--enable", "skip_host_skill_discovery", "--disable", "memories", "--disable", "hooks",
               "--disable", "plugins", "--disable", "apps", "--disable", "multi_agent", "--disable", "multi_agent_v2",
               "--output-last-message", str(answer), "-"]
    text = ("You are a sealed room. Do not call tools, read files, browse or run commands; answer from thought alone.\n\n"
            + system + "\n\n" + prompt)
    process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               cwd=folder, env=_clean_env(), **hidden_windows_subprocess_kwargs(new_process_group=True))
    try:
        out, err = process.communicate(text.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(process.pid)
        raise TimeoutError(f"{route['model']} did not answer within {int(timeout)} s") from None
    usage = {}
    for line in out.decode("utf-8", "replace").splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "turn.completed":
            usage = event.get("usage") or {}
    reply = answer.read_text(encoding="utf-8", errors="replace").strip() if answer.is_file() else ""
    if not reply:
        raise RuntimeError(f"{route['model']} process gave no answer (exit {process.returncode}): "
                           + err.decode("utf-8", "replace")[-300:])
    return reply, {"answeredBy": [route["model"]], "costUsd": None,
                   "usage": {"input_tokens": usage.get("input_tokens"), "output_tokens": usage.get("output_tokens")}}


def _kill_tree(pid):
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    if os.name == "nt":
        subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=10,
                       **hidden_windows_subprocess_kwargs())
    else:
        from .process_tree import stop_tree
        stop_tree(pid)


def _openai_chat(base, model, system, prompt, *, key="", max_tokens=4000, temperature=.8, timeout=300.0, headers=None):
    body = {"model": model, "max_tokens": max_tokens, "temperature": temperature,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": prompt}]}
    # A plain client name: some gateways refuse Python's default agent string (Cloudflare 1010).
    headers = {"Content-Type": "application/json", "User-Agent": "neyvia-meditation/1", **(headers or {})}
    if key:
        headers["Authorization"] = "Bearer " + key
    request = urllib.request.Request(base.rstrip("/") + "/chat/completions", data=json.dumps(body).encode(), headers=headers)
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(request, timeout=timeout) as response:
            value = json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read(400).decode("utf-8", "replace")
        raise RuntimeError(f"{model} refused the request (HTTP {exc.code}): {detail[:200]}") from None
    message = (value.get("choices") or [{}])[0].get("message") or {}
    if message.get("tool_calls"):
        raise RuntimeError(f"{model} returned a tool call")
    text = re.sub(r"(?s)<think>.*?</think>", "", str(message.get("content") or "")).strip()
    return text, {"answeredBy": [value.get("model") or model], "usage": value.get("usage")}


# Local models: a running Ollama or LM Studio server, else a llama.cpp server Neyvia starts hidden on loopback.
_LOCAL_LOCK = threading.Lock()


def _gguf_files(exe=None):
    roots = [Path.home() / ".lmstudio/models", Path.home() / "models", Path("D:/NeyviaModels")]
    if exe:  # model files kept beside a llama.cpp install (one level up from its folder)
        beside = Path(exe).parent.parent
        # bin next to share is where a package manager keeps all its programs (/opt/homebrew, /usr), not one install.
        if Path(exe).parent.name.lower() != "bin" or not (beside / "share").is_dir():
            roots.append(beside)
    seen, walked, out = set(), set(), []
    for root in roots:
        if not root.is_dir():
            continue
        for folder, folders, files in os.walk(root, followlinks=True):
            here = os.path.realpath(folder)
            if here in walked:  # a link led back here
                folders.clear()
                continue
            walked.add(here)
            for name in files:
                if name.lower().endswith(".gguf") and "mmproj" not in name.lower():
                    path = Path(folder) / name
                    real = path.resolve()
                    if real not in seen and path.exists():  # not a link to a model that is gone
                        seen.add(real)
                        out.append(path)
    return sorted(out, key=lambda p: p.stat().st_size)


def _llama_server():
    found = shutil.which("llama-server")
    if found:
        return Path(found)
    patterns = [Path.home() / "llama.cpp", Path.home() / ".local/bin"]
    for drive in ("C:/", "D:/", "E:/"):
        base = Path(drive)
        if base.is_dir():
            try:
                patterns += [p for p in base.glob("*/Local-AI") if p.is_dir()]
            except OSError:
                pass
    for folder in patterns:
        for exe in sorted(folder.glob("**/llama-server.exe")) if folder.is_dir() else []:
            return exe
    return None


def _probe_servers():
    servers = []
    for name, url, base, field in (("Ollama", "http://127.0.0.1:11434/api/tags", "http://127.0.0.1:11434/v1", "models"),
                                   ("LM Studio", "http://127.0.0.1:1234/v1/models", "http://127.0.0.1:1234/v1", "data")):
        try:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(url, timeout=1.5) as response:
                rows = json.load(response).get(field) or []
            models = [str(r.get("name") or r.get("id")) for r in rows if r.get("name") or r.get("id")]
            if models:
                servers.append({"server": name, "base": base, "models": models,
                                "elsewhere": [str(r.get("name")) for r in rows if r.get("remote_host") or r.get("remote_model")]})
        except Exception:  # noqa: BLE001 - not running
            pass
    return servers


class LocalServer:
    """One hidden llama.cpp server per model file, started on demand, stopped by its own PID when the run ends."""

    def __init__(self, path: Path, exe: Path):
        self.path, self.exe, self.process, self.base = path, exe, None, ""

    def start(self, timeout=90.0):
        if self.process and self.process.poll() is None:
            return self.base
        from .subprocess_utils import hidden_windows_subprocess_kwargs
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        threads = str(max(2, min(8, (os.cpu_count() or 4) // 2)))
        args = [str(self.exe), "--model", str(self.path), "--host", "127.0.0.1", "--port", str(port),
                "--threads", threads, "--ctx-size", "8192", "--parallel", "1", "--n-gpu-layers", "0", "--alias", "local",
                "--chat-template-kwargs", '{"enable_thinking": false}']
        self.process = subprocess.Popen(args, cwd=self.exe.parent, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        **hidden_windows_subprocess_kwargs())
        self.base = f"http://127.0.0.1:{port}/v1"
        deadline = time.monotonic() + timeout
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise Unavailable(f"the local model server stopped while loading {self.path.name}")
            try:
                with opener.open(self.base + "/models", timeout=2):
                    return self.base
            except OSError:
                time.sleep(.5)
        self.stop()
        raise Unavailable(f"the local model server did not load {self.path.name} in {int(timeout)} s")

    def stop(self):
        if self.process and self.process.poll() is None:
            _kill_tree(self.process.pid)
        self.process = None


# ------------------------------------------------------------------------------------------------ families
class _Saved:
    """The keys Neyvia saved (.agent_control/provider_secrets.json), shaped like the service for _key_held."""

    def __init__(self, secrets: dict):
        self.provider_secrets, self._provider_secrets_lock = secrets, threading.Lock()


def _saved_secrets(root) -> dict:
    try:
        from .provider_auth_queue import parse_provider_secret_store_payload
        path = Path(root) / ".agent_control" / "provider_secrets.json"
        return parse_provider_secret_store_payload(json.loads(path.read_text(encoding="utf-8"))) if path.is_file() else {}
    except Exception:  # noqa: BLE001 - unreadable store: no saved key, the environment still counts
        return {}


def _key(root, provider):
    """Neyvia's saved key first, then this service's environment, then the runtime home (the chat route's order).
    The value is passed to the request only; it is never printed, logged or stored in a run record."""
    try:
        from .neyvia_connections import _key_held, _runtime_env
        return _key_held(provider, _Saved(_saved_secrets(root)), _runtime_env(Path(root)))[0]
    except Exception:  # noqa: BLE001
        return ""


GO = "https://opencode.ai/zen/go/v1"
KEY_LABELS = {"opencode-go": "OpenCode Go", "deepseek": "DeepSeek", "openrouter": "OpenRouter"}
# OpenCode Go models think before they answer, so a call gets at least this many tokens (an 8-token judge reply
# comes back empty otherwise). Plain chat calls with no tools: the room stays sealed.
MIN_TOKENS = {"deepseek-v4.1-flash": 4000, "glm-5.3": 16000}

OUTSIDE = (  # (family, provider key id, base url, model) tried for rooms and the judge when a key is present
    ("opencode-go", "opencode-go", GO, "deepseek-v4.1-flash"),
    ("opencode-go", "opencode-go", GO, "glm-5.3"),
    ("deepseek", "deepseek", "https://api.deepseek.com/v1", "deepseek-chat"),
    ("deepseek", "openrouter", "https://openrouter.ai/api/v1", "deepseek/deepseek-v4.1-flash"),
    ("qwen-cloud", "openrouter", "https://openrouter.ai/api/v1", "qwen/qwen3.8-flash"),
    ("gemini", "openrouter", "https://openrouter.ai/api/v1", "google/gemini-3.5-flash"),
)


def families(root) -> dict:
    """Which model families can answer here, with the plain reason for each one that cannot."""
    from .chat_sharing import runs_at_ollama
    out = {"claude": {"available": False, "routes": [], "why": ""}, "local": {"available": False, "routes": [], "why": ""}}
    try:
        _claude_command()
        out["claude"].update(available=True, routes=[{"family": "claude", "kind": "claude", "model": m} for m in CLAUDE_MODELS])
    except Exception as exc:  # noqa: BLE001
        out["claude"]["why"] = f"Claude Code is not installed here ({exc})."
    servers = _probe_servers()
    exe = _llama_server()
    files = _gguf_files(exe)
    local = [{"family": "local", "kind": "openai", "base": s["base"], "model": m, "server": s["server"], "sizeGb": None,
              **({"elsewhere": True} if m in s.get("elsewhere", ()) else {})}
             for s in servers for m in s["models"]]
    # Ollama's cloud models are asked through the program on this PC and answer from Ollama's own computers: a family of
    # its own, so "local" never means them.
    away = [{**r, "family": "ollama-cloud"} for r in local if r.get("elsewhere") or runs_at_ollama(r["model"])]
    local = [r for r in local if not (r.get("elsewhere") or runs_at_ollama(r["model"]))]
    if away:
        out["ollama-cloud"] = {"available": True, "routes": away, "why": ""}
    if exe:
        local += [{"family": "local", "kind": "llama", "path": str(p), "exe": str(exe), "model": p.stem,
                   "sizeGb": round(p.stat().st_size / 1e9, 2)} for p in files]
    if local:
        out["local"].update(available=True, routes=local)
    else:
        out["local"]["why"] = ("The model server on this PC offers only models that run elsewhere." if away else
                               "No local model server is running and no llama.cpp server with a model file was found."
                               if not files else "Model files exist but no llama.cpp server program was found.")
    out.update(outside_families(root))
    out["openai"] = {"available": False, "routes": [], "why": ""}
    try:
        _codex_command()
        out["openai"].update(available=True, routes=[{"family": "openai", "kind": "codex", "model": m} for m in CODEX_MODELS])
    except Exception as exc:  # noqa: BLE001
        out["openai"]["why"] = f"The Codex CLI is not installed here ({exc})."
    return out


def outside_families(root) -> dict:
    """Families reached over HTTP with a saved key. Reads where keys are held; never calls a model."""
    out: dict = {}
    for family, provider, base, model in OUTSIDE:
        row = out.setdefault(family, {"available": False, "routes": [], "why": ""})
        if _key(root, provider):
            row.update(available=True, why="")
            row["routes"].append({"family": family, "kind": "openai", "base": base, "model": model, "provider": provider})
        else:
            row.setdefault("missing", []).append(KEY_LABELS.get(provider, provider))
    for row in out.values():
        missing = list(dict.fromkeys(row.pop("missing", [])))
        if not row["routes"] and missing:
            row["why"] = f"No {' or '.join(missing)} key is saved in Neyvia or this service's environment."
    return out


def shareable(root, found: dict, asking: dict | None) -> dict:
    """``found`` without the routes this chat may not go to (chat_sharing): every room, the first obvious answer, the
    judge and the plain chats choose from what is left. A family without a route says why."""
    from .chat_sharing import LOCAL, held_back_for, place, runs_at_ollama
    reasons: dict[str, str] = {}
    out = {}
    for family, row in found.items():
        routes, why = [], ""
        for route in row["routes"]:
            # Ollama's cloud models are asked through the program on this PC and answer from Ollama's own computers.
            if family == "local":
                receiver = "ollama" if route.get("elsewhere") or runs_at_ollama(route["model"]) else LOCAL
            else:
                receiver = place("", "", route.get("provider") or family)
            if receiver not in reasons:
                reasons[receiver] = held_back_for(root, receiver, asking)
            why = why or reasons[receiver]
            if not reasons[receiver]:
                routes.append(route)
        out[family] = {**row, "routes": routes, "available": bool(routes), "why": why if row["routes"] and not routes else row["why"]}
    return out


class Dispatcher:
    """Sends one sealed prompt to a route. Keeps local servers for the run and stops them at the end."""

    def __init__(self, root, folder: Path, effort="low"):
        self.root, self.folder, self.effort = Path(root), folder, effort
        self.servers: dict[str, LocalServer] = {}

    def __call__(self, route, system, prompt, *, tag, max_tokens=4000, temperature=.9):
        if route["kind"] == "codex":
            return call_codex(route, system, prompt, self.folder / "sealed" / tag, effort=self.effort)
        if route["kind"] == "claude":
            return call_claude(route, system, prompt, self.folder / "sealed" / tag, effort=self.effort)
        if route["kind"] == "llama":
            with _LOCAL_LOCK:
                server = self.servers.get(route["path"])
                if server is None:
                    for other in self.servers.values():
                        other.stop()  # one local model in memory at a time
                    server = self.servers[route["path"]] = LocalServer(Path(route["path"]), Path(route["exe"]))
                base = server.start()
                return _openai_chat(base, "local", system, prompt, max_tokens=max_tokens, temperature=temperature)
        key = _key(self.root, route["provider"]) if route.get("provider") else ""
        headers = {}
        if route.get("provider") == "opencode-go":  # the Go gateway refuses a call without a session id
            headers["x-opencode-session"] = f"neyvia-meditation-{tag}-{uuid.uuid4().hex[:12]}"
        return _openai_chat(route["base"], route["model"], system, prompt, key=key, headers=headers, temperature=temperature,
                            max_tokens=max(max_tokens, MIN_TOKENS.get(route["model"], 0)))

    def close(self):
        for server in self.servers.values():
            server.stop()
        self.servers.clear()


def route_label(route) -> str:
    return f"{route['family']}:{route['model']}"


def plan_routes(found: dict, rooms: int, wanted: list[str] | None, models: list[str] | None):
    """Rooms spread across families first, then across models inside a family. Small local models (under 3 GB)
    sit out of rooms unless asked for or nothing else may answer: they repeat themselves on long lists; they still judge."""
    pool = []
    if models:
        for model in models:
            route = next((r for row in found.values() for r in row.get("routes", []) if r["model"] == model), None)
            if route:
                pool.append([route])
    else:
        names = wanted or [f for f, row in found.items() if row["available"]]
        for family in names:
            row = found.get(family) or {}
            routes = list(row.get("routes", []))
            if family == "local" and not (wanted and "local" in wanted):
                routes = [r for r in routes if r.get("sizeGb") is None or r["sizeGb"] >= 3]
            if routes:
                pool.append(routes)
        if not pool and not wanted and found.get("local", {}).get("routes"):
            pool.append(list(found["local"]["routes"]))
    if not pool:
        raise Unavailable("No model family can answer here: " + "; ".join(
            f"{name}: {row['why']}" for name, row in found.items() if row.get("why")))
    plan, index = [], [0] * len(pool)
    while len(plan) < rooms:
        for f, routes in enumerate(pool):
            if len(plan) >= rooms:
                break
            plan.append(routes[index[f] % len(routes)])
            index[f] += 1
    return plan


def pick_judge(found: dict, room_routes: list[dict]):
    """A judge from a family no room used. Outside families first, then the largest local model. When every family
    answered in a room, the family with the fewest rooms judges and the result says so."""
    used = {r["family"] for r in room_routes}
    candidates = []
    for family, row in found.items():
        if not row.get("available"):
            continue
        routes = row["routes"]
        if family == "local":
            routes = sorted(routes, key=lambda r: -(r.get("sizeGb") or 99))
        elif family == "claude":
            unused = [r for r in routes if r["model"] not in {x["model"] for x in room_routes}]
            routes = unused or list(reversed(routes))
        for route in routes:
            candidates.append((family in used, sum(r["family"] == family for r in room_routes),
                               {"local": 1, "claude": 2}.get(family, 0), route))
    if not candidates:
        return None, True
    candidates.sort(key=lambda c: (c[0], c[1], c[2]))
    return candidates[0][3], candidates[0][0]


# ------------------------------------------------------------------------------------------------ the run
def _phrase(round_no: int, room: int, used: set) -> str:
    start = (round_no * 5 + room * 7) % len(PRESSURE)
    for step in range(len(PRESSURE)):
        phrase = PRESSURE[(start + step) % len(PRESSURE)]
        if phrase not in used:
            used.add(phrase)
            return phrase
    return PRESSURE[start]


def room_prompt(task, *, card, slice_text, earlier, phrase, marks, list_mode, count):
    """Everything a room ever sees: the bare task, its angle, its slice, its own last answer and marks on its own items."""
    parts = ["TASK\n" + task.strip()]
    if slice_text:
        parts.append("MATERIAL (your share)\n" + slice_text.strip())
    if card:
        parts.append(card)
    if list_mode and count:
        parts.append(f"Format: exactly {count} items, one per line, best first, no numbering, nothing else.")
    if earlier is not None:
        parts.append("YOUR EARLIER ANSWER\n" + earlier.strip())
        parts.append(phrase)
        if marks.get("obvious"):
            parts.append("These of your items read as the obvious first answer anyone would give. Replace them with "
                         "something that is not obvious: " + "; ".join(marks["obvious"][:40]))
        if marks.get("drift"):
            parts.append("These of your items drifted away from the task. Bring them back to what the task asks: "
                         + "; ".join(marks["drift"][:20]))
        if marks.get("answerDrift"):
            parts.append("Your answer drifted away from what the task asks. Answer the task itself.")
        if marks.get("answerObvious"):
            parts.append("Your answer reads like the obvious first answer anyone would give.")
        parts.append("Write your complete new answer in the same format.")
    return "\n\n".join(parts)


def _slices(material: str, rooms: int) -> list[str]:
    if not material.strip():
        return [""] * rooms
    chunks = [c.strip() for c in re.split(r"\n\s*\n", material) if c.strip()]
    out = [[] for _ in range(rooms)]
    for i, chunk in enumerate(chunks):
        out[i % rooms].append(chunk)
    return ["\n\n".join(rows) if rows else material.strip()[:4000] for rows in out]


def _store(root) -> Path:
    path = Path(root) / ".neyvia" / "meditation"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _write(record: dict, root):
    folder = _store(root) / record["runId"]
    folder.mkdir(parents=True, exist_ok=True)
    data = json.dumps(record, ensure_ascii=False, indent=1)
    tmp = folder / "run.json.tmp"
    tmp.write_text(data, encoding="utf-8")
    os.replace(tmp, folder / "run.json")


def read(root, run_id: str) -> dict | None:
    path = _store(root) / re.sub(r"[^A-Za-z0-9_-]", "", run_id) / "run.json"
    if not path.is_file():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    if record.get("state") == "running" and record.get("servicePid") != os.getpid() and record["runId"] not in _ACTIVE:
        record["state"] = "stopped"
        record["why"] = "The service that ran this restarted before it finished; start it again."
    return record


def recent(root, limit=10) -> list[dict]:
    rows = []
    for path in sorted(_store(root).glob("*/run.json"), key=lambda p: p.stat().st_mtime, reverse=True)[:limit]:
        try:
            r = json.loads(path.read_text(encoding="utf-8"))
            rows.append({k: r.get(k) for k in ("runId", "state", "task", "startedAt", "finishedAt")})
        except ValueError:
            continue
    return rows


_ACTIVE: dict[str, threading.Thread] = {}


def judge_blind(task, answers: list[dict], route, send, list_mode, seed) -> dict:
    """Pairwise, both orders, anonymised letters in a shuffled order; a pair only counts when both orders agree."""
    rng = random.Random(seed)
    order = list(range(len(answers)))
    rng.shuffle(order)
    letters = {room: chr(65 + i) for i, room in enumerate(order)}
    shown = {room: ("\n".join(a["items"][:JUDGE_ITEMS]) if list_mode else a["text"][:1500]) for room, a in enumerate(answers)}
    wins = {room: 0.0 for room in range(len(answers))}
    calls, failures, disagreements = [], [], 0
    system = "You compare two answers to one task. Reply with one letter only: A or B."
    pairs = [(i, j) for i in range(len(answers)) for j in range(i + 1, len(answers))]
    for i, j in pairs:
        verdicts = []
        for first, second in ((i, j), (j, i)):
            prompt = (f"TASK\n{task.strip()}\n\nANSWER A\n{shown[first]}\n\nANSWER B\n{shown[second]}\n\n"
                      + ("Each answer shows its first picks, best first. " if list_mode else "")
                      + "Which answer serves the task better: more fitting, more striking, more useful? Reply A or B.")
            try:
                text, _ = send(route, system, prompt, tag=f"judge-{letters[first]}{letters[second]}", max_tokens=8, temperature=0)
            except Exception as exc:  # noqa: BLE001
                failures.append(str(exc)[:200])
                verdicts.append(None)
                continue
            letter = (re.findall(r"\b([AB])\b", text.upper()) or [None])[0]
            winner = first if letter == "A" else second if letter == "B" else None
            verdicts.append(winner)
            calls.append({"pair": letters[first] + letters[second], "said": letter})
        if verdicts[0] is not None and verdicts[0] == verdicts[1]:
            wins[verdicts[0]] += 1
        else:
            disagreements += 1
            wins[i] += .5
            wins[j] += .5
    ranking = sorted(wins, key=lambda r: -wins[r])
    return {"ranking": [{"label": letters[r], "room": r, "score": wins[r]} for r in ranking],
            "letters": {letters[r]: r for r in letters}, "pairs": len(pairs), "calls": len(calls),
            "orderDisagreements": disagreements, "failures": failures[:5],
            "method": f"Blind pairwise: each pair shown in both orders as A and B with letters shuffled; a pair counts only "
                      f"when both orders pick the same answer, otherwise half a point each. The judge saw the task and "
                      + (f"the first {JUDGE_ITEMS} items of each list" if list_mode else "each answer") + ", never models or rooms."}


def raise_the_bar(task, finals, obvious_items, meaning: Meaning, letters, limit=10):
    """On-task items far from the obvious map and from every other room: shown on their own, never penalised.
    Distance is the options engine's novelty (mean cosine distance to the k nearest), computed in one matrix pass."""
    import numpy as np
    from .options_engine.novelty import novelty
    flat = [(room, item) for room, f in enumerate(finals) for item in f["items"]
            if item not in f["marks"]["obvious"] and item not in f["marks"]["drift"]]
    if not flat or not meaning.available:
        return []
    vectors = meaning.vectors([x for _, x in flat])
    obvious = meaning.vectors(obvious_items) if obvious_items else None
    rooms = np.array([r for r, _ in flat])
    rows = []
    for index, (room, item) in enumerate(flat):
        if any(string_near(item, x) for r, x in flat if r != room):
            continue
        others = vectors[rooms != room]
        far_rooms = float(np.sort(1 - others @ vectors[index])[:5].mean()) if len(others) else 1.0
        far_obvious = float(np.sort(1 - obvious @ vectors[index])[:5].mean()) if obvious is not None and len(obvious) else 1.0
        rows.append({"item": item, "from": letters.get(room, "?"), "farFromObvious": round(far_obvious, 3),
                     "farFromOtherRooms": round(far_rooms, 3), "score": round(min(far_obvious, far_rooms), 3), "_i": index})
    rows.sort(key=lambda r: -r["score"])
    rows = rows[:limit]
    for row in rows:  # the same number through the shared novelty function, so the two cannot quietly disagree
        if obvious is not None and len(obvious):
            row["farFromObvious"] = round(novelty(vectors[row["_i"]].tolist(), obvious.tolist(), k=5)["distance"], 3)
        row.pop("_i")
    return rows


def run(root, task: str, *, rooms=5, rounds=DEFAULT_ROUNDS, items=None, material="", families_wanted=None,
        models=None, plain=0, effort="low", send=None, found=None, run_id=None, chat=None, seed=None, progress=None,
        convergence=True, asking=None) -> dict:
    """The whole meditation, synchronously. ``send``/``found`` replace the real model routes in the offline contracts.
    ``asking`` is the chat it is for (chat_sharing.asking_chat, taken where the call came in)."""
    from .chat_sharing import clean
    task, material = clean(str(task or "").strip()), clean(str(material or ""))
    if not task:
        raise ValueError("A task is required")
    rooms = max(2, min(MAX_ROOMS, int(rooms)))
    rounds = max(1, min(5, int(rounds)))
    count = int(items) if items else None
    list_mode = bool(count)
    run_id = run_id or time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    seed = seed if seed is not None else int(hashlib.sha256(run_id.encode()).hexdigest()[:8], 16)
    folder = _store(root) / run_id
    found = found if found is not None else shareable(root, families(root), asking)
    dispatcher = None
    if send is None:
        dispatcher = Dispatcher(root, folder, effort=effort)
        send = dispatcher
    meaning = Meaning()
    record = {"runId": run_id, "state": "running", "task": task, "items": count, "roomsAsked": rooms, "rounds": rounds,
              "chat": chat, "servicePid": os.getpid(), "startedAt": time.time(), "families": {
                  k: {"available": v["available"], "why": v.get("why", ""), "models": sorted({r["model"] for r in v["routes"]})[:12]}
                  for k, v in found.items()}, "log": []}

    def save(note=None):
        if note:
            record["log"].append({"at": round(time.time() - record["startedAt"], 1), "note": note})
            if progress:
                progress(note)
        _write(record, root)

    try:
        save("started")
        plan = plan_routes(found, rooms, families_wanted, models)
        cheap = next((r for r in found.get("claude", {}).get("routes", []) if r["model"] == "claude-haiku-5-5"), None)
        baseline_route = cheap or plan[-1]
        # 1. The obvious map, sealed: bare task only, no angle, no pressure.
        # A list task asks for twice as many items, so the map covers the whole obvious ground, not just its centre.
        base_prompt = room_prompt(task, card="", slice_text="", earlier=None, phrase="", marks={}, list_mode=list_mode,
                                  count=min(300, 2 * count) if count else None)
        base_text, base_meta = send(baseline_route, SYSTEM, base_prompt, tag="obvious-map")
        obvious_items = items_of(base_text, 2 * count) if list_mode else []
        baseline_words = (sum(len(x.split()) for x in obvious_items) / len(obvious_items)) if obvious_items else 3.0
        record["obviousMap"] = {"model": route_label(baseline_route), "answeredBy": base_meta.get("answeredBy"),
                                "items": obvious_items, "text": base_text if not list_mode else None, "prompt": base_prompt}
        save("obvious map ready")
        slices = _slices(material, rooms)
        cards = cards_for(baseline_words if list_mode else 99.0)
        random.Random(seed).shuffle(cards)
        state = [{"route": plan[r], "card": cards[r % len(cards)], "slice": slices[r], "rounds": [], "phrases": set()}
                 for r in range(rooms)]

        def one_round(r, round_no):
            room = state[r]
            last = room["rounds"][-1] if room["rounds"] else None
            phrase = _phrase(round_no, r, room["phrases"]) if last else ""
            prompt = room_prompt(task, card=room["card"], slice_text=room["slice"], earlier=last["text"] if last else None,
                                 phrase=phrase, marks=last["marks"] if last else {}, list_mode=list_mode, count=count)
            try:
                text, meta = send(room["route"], SYSTEM, prompt, tag=f"room-{r + 1}-round-{round_no + 1}")
            except Exception as exc:  # noqa: BLE001 - one room failing never sinks the others
                room["rounds"].append({"round": round_no + 1, "error": str(exc)[:300], "prompt": prompt,
                                       "text": last["text"] if last else "", "items": last["items"] if last else [],
                                       "marks": last["marks"] if last else {"obvious": [], "drift": []}, "phrase": phrase})
                return
            found_items = items_of(text, count) if list_mode else []
            if list_mode:
                marks = mark_items(found_items, obvious_items, task, meaning, baseline_words)
                if count and len(found_items) < count * .8:
                    marks["short"] = f"{len(found_items)} of {count} items"
            else:
                marks = {"obvious": [], "drift": [], "answerDrift": answer_drift(text, base_text, task, meaning),
                         "answerObvious": prose_obvious(text, base_text, meaning)}
            room["rounds"].append({"round": round_no + 1, "prompt": prompt, "text": text, "items": found_items,
                                   "marks": marks, "phrase": phrase, "answeredBy": meta.get("answeredBy"),
                                   "costUsd": meta.get("costUsd")})

        workers = ThreadPoolExecutor(max_workers=min(rooms, 6))
        try:
            for round_no in range(rounds):
                list(workers.map(lambda r: one_round(r, round_no), range(rooms)))
                if list_mode and convergence:
                    converged = mark_convergence(state, round_no + 1, meaning)
                    record.setdefault("converged", []).append({"round": round_no + 1, "items": converged})
                record["roomsView"] = _rooms_view(state, list_mode)
                save(f"round {round_no + 1} of {rounds} done")
        finally:
            workers.shutdown(wait=True)

        def score(rnd):
            if rnd.get("error"):
                return (1, 0, 0)
            m = rnd["marks"]
            bad = len(m.get("obvious", [])) + len(m.get("drift", [])) + 5 * bool(m.get("answerDrift")) + 3 * bool(m.get("answerObvious"))
            return (0, bad + (20 if m.get("short") else 0), -rnd["round"])
        finals = []
        for room in state:
            usable = [x for x in room["rounds"] if not x.get("error")] or room["rounds"]
            best = min(usable, key=score)
            finals.append({"round": best["round"], "text": best["text"], "items": best["items"], "marks": best["marks"]})

        # 4. Blind judge from another family.
        judge_route, overlap = pick_judge(found, plan)
        letters, ranking = {}, None
        if judge_route:
            save("judging")
            ranking = judge_blind(task, finals, judge_route, send, list_mode, seed)
            letters = {room: label for label, room in ranking["letters"].items()}
            ranking["judge"] = route_label(judge_route)
            ranking["judgeSameFamilyAsARoom"] = bool(overlap)
        record["ranking"] = ranking
        record["results"] = [{"label": letters.get(r, chr(65 + r)), "room": r + 1, "model": route_label(state[r]["route"]),
                              "answeredBy": next((x.get("answeredBy") for x in reversed(state[r]["rounds"]) if x.get("answeredBy")), None),
                              "angle": state[r]["card"], "keptRound": f["round"], "items": f["items"],
                              "text": None if list_mode else f["text"], "obviousLeft": len(f["marks"].get("obvious", [])),
                              "driftLeft": len(f["marks"].get("drift", [])), "errors": [x["error"] for x in state[r]["rounds"] if x.get("error")]}
                             for r, f in enumerate(finals)]
        record["raiseTheBar"] = raise_the_bar(task, finals, obvious_items, meaning, letters) if list_mode else []
        if list_mode:
            record["metrics"] = list_metrics([f["items"] for f in finals], obvious_items, meaning)
        record["roundsByRoom"] = [{"room": r + 1, "rounds": [{k: x.get(k) for k in ("round", "phrase", "error")} |
                                                       {"obvious": len(x["marks"].get("obvious", [])), "drift": len(x["marks"].get("drift", []))}
                                                       for x in s["rounds"]]} for r, s in enumerate(state)]
        record["prompts"] = {f"room-{r + 1}": [x["prompt"] for x in s["rounds"]] for r, s in enumerate(state)}
        # 5. Optional control: plain sealed chats, same task, no angle, no pressure, the strongest Claude model.
        if plain and list_mode:
            save("plain chats for comparison")
            strong = next((r for r in found.get("claude", {}).get("routes", []) if r["model"] == "claude-opus-5-5"), plan[0])
            prompt = room_prompt(task, card="", slice_text="", earlier=None, phrase="", marks={}, list_mode=True, count=count)
            with ThreadPoolExecutor(max_workers=min(int(plain), 6)) as pool:
                replies = list(pool.map(lambda i: send(strong, SYSTEM, prompt, tag=f"plain-{i + 1}"), range(int(plain))))
            plain_lists = [items_of(t, count) for t, _ in replies]
            record["plain"] = {"model": route_label(strong), "chats": int(plain), "lists": plain_lists,
                               "metrics": list_metrics(plain_lists, obvious_items, meaning)}
        if list_mode:
            record["testBar"] = test_bar(record["metrics"], (record.get("plain") or {}).get("metrics"))
        record["state"] = "done"
        record["finishedAt"] = time.time()
        save("done")
    except Exception as exc:  # noqa: BLE001
        record["state"] = "failed"
        record["why"] = str(exc)[:500]
        record["finishedAt"] = time.time()
        save("failed: " + str(exc)[:200])
    finally:
        if dispatcher:
            dispatcher.close()
    return record


def mark_convergence(state, round_no, meaning: Meaning) -> list[str]:
    """Items two sealed rooms both reached this round are obvious by definition. Each room gets its own copy of such
    an item marked obvious; it is never told what another room wrote or that other rooms exist."""
    current = [(r, rnd) for r, s in enumerate(state) for rnd in s["rounds"][-1:] if rnd["round"] == round_no and not rnd.get("error")]
    flat = [(r, item) for r, rnd in current for item in rnd["items"]]
    vectors = meaning.vectors([x for _, x in flat]) if meaning.available and flat else None
    common = set()
    for i, (room, item) in enumerate(flat):
        for j, (other, theirs) in enumerate(flat):
            if other == room:
                continue
            if string_near(item, theirs) or (vectors is not None and float(vectors[i] @ vectors[j]) >= NEAR_COSINE):
                common.add((room, item))
                break
    for r, rnd in current:
        mine = [item for room, item in common if room == r]
        rnd["marks"]["common"] = mine
        rnd["marks"]["obvious"] = list(dict.fromkeys(rnd["marks"]["obvious"] + mine))
    return sorted({item for _, item in common})


def _rooms_view(state, list_mode):
    return [{"room": i + 1, "rounds": len(s["rounds"]),
             "last": (s["rounds"][-1]["items"][:5] if list_mode else s["rounds"][-1]["text"][:300]) if s["rounds"] else None}
            for i, s in enumerate(state)]


def start(root, task, **options) -> dict:
    """Start a run in the background and return its id at once; read() follows it."""
    from .chat_sharing import asking_chat, clean
    options.setdefault("asking", asking_chat(root))  # the thread below does not know which chat asked
    run_id = time.strftime("%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:6]
    thread = threading.Thread(target=lambda: _finish(root, task, run_id, options), name="meditation-" + run_id, daemon=True)
    _ACTIVE[run_id] = thread
    _write({"runId": run_id, "state": "running", "task": clean(str(task or "").strip()), "servicePid": os.getpid(),
            "startedAt": time.time(), "log": []}, root)
    thread.start()
    return {"runId": run_id, "state": "running"}


def _finish(root, task, run_id, options):
    try:
        run(root, task, run_id=run_id, **options)
    finally:
        _ACTIVE.pop(run_id, None)


def summary(record: dict) -> dict:
    """What the main agent needs: ranking with each answer, the raise-the-bar list apart, the bar numbers, and why."""
    if not record:
        return {"ok": False, "error": "No such run"}
    if record.get("state") != "done":
        return {"ok": record.get("state") != "failed", "runId": record["runId"], "state": record.get("state"),
                "why": record.get("why"), "progress": record.get("log", [])[-3:], "roomsSoFar": record.get("roomsView")}
    order = [r["room"] for r in (record.get("ranking") or {}).get("ranking", [])]
    results = sorted(record["results"], key=lambda r: order.index(r["room"] - 1) if r["room"] - 1 in order else 99)
    for r in results:
        r["score"] = next((x["score"] for x in (record.get("ranking") or {}).get("ranking", []) if x["room"] == r["room"] - 1), None)
    return {"ok": True, "runId": record["runId"], "state": "done", "task": record["task"],
            "ranking": [{"label": r["label"], "score": r["score"], "model": r["model"], "angle": r["angle"],
                         "keptRound": r["keptRound"], "obviousLeft": r["obviousLeft"], "driftLeft": r["driftLeft"],
                         "answer": r["items"] if r["items"] else r["text"], "errors": r["errors"]} for r in results],
            "wouldRaiseTheBar": record.get("raiseTheBar", []),
            "obviousMap": {"model": record["obviousMap"]["model"], "items": (record["obviousMap"].get("items") or [])[:20]},
            "judge": {k: (record.get("ranking") or {}).get(k) for k in ("judge", "judgeSameFamilyAsARoom", "method", "orderDisagreements", "failures")},
            "metrics": record.get("metrics"), "testBar": record.get("testBar"),
            "plain": {k: v for k, v in (record.get("plain") or {}).items() if k != "lists"} or None,
            "familiesNotUsed": {k: v["why"] for k, v in record.get("families", {}).items() if v.get("why")},
            "note": "Rooms were sealed: each saw only the task, its angle, its share of material and its own earlier answers. "
                    "The raise-the-bar list is apart from the ranking on purpose; the bar is a floor, not a ceiling."}
