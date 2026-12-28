"""Shared deterministic wording rules, also consumed by the browser.

These classify an agent's report, never certify completion of the brief.
"""
import json
import re
from pathlib import Path

RULES = json.loads(Path(__file__).with_name("summary_rules.json").read_text(encoding="utf-8"))
PATTERNS = {name: [re.compile(pattern, re.I) for pattern in RULES[name]]
            for name in ("unfinished", "needsYou", "blocked", "nonFailures", "eventCode", "claimsDone", "evidence", "notChecked")}
EVENT = re.compile(RULES["eventLine"], re.I)


import functools


def report_text(text):
    # Every rule reads the same message: clean it once per text, not once per pattern (the 2 Nov sidebar profile
    # spent ~33 s in these regexes). Keyed by the 4096 characters a rule reads; bounded; the result is pure.
    return _report_text(str(text or "")[:4096])


@functools.lru_cache(maxsize=1024)
def _report_text(text):
    text = text.replace("’", "'")
    text = re.sub(r'```[\s\S]*?```|`[^`]*`|"[^"\n]*"|“[^”\n]*”', "", text)
    text = re.sub(r"[*_#>]", "", text).strip()
    # Remove only explicit negated failure spans, never the rest of the report.
    for pattern in PATTERNS["nonFailures"]:
        text = pattern.sub("", text)
    return text


def display_text(text):
    """Readable plain text of a report: code keeps its words, links keep their label, fenced blocks go."""
    text = str(text or "")[:4096]
    text = re.sub(r"```[\s\S]*?```", "", text)
    text = re.sub(r"\[([^\]]{1,500}+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"`([^`]*)`", r"\1", text)
    text = re.sub(r"\*\*|^(?:(?<!^\n)(?<!^[^\S\n]\n)\s+)?[#>]+\s*|^(?:(?<!^\n)(?<!^[^\S\n]\n)\s+)?[-*]\s+", "", text, flags=re.M)
    return text.strip()


def unfinished(text):
    return needs_you(text) or blocked(text) or any(pattern.search(report_text(text)) for pattern in PATTERNS["unfinished"])


def needs_you(text):
    return any(pattern.search(report_text(text)) for pattern in PATTERNS["needsYou"])


def blocked(text):
    return any(pattern.search(report_text(text)) for pattern in PATTERNS["blocked"])


def story_label(text):
    if needs_you(text):
        return RULES["labels"]["needsYou"]
    if blocked(text):
        return RULES["labels"]["blocked"]
    return None


def claims_done(text):
    return any(pattern.search(report_text(text)) for pattern in PATTERNS["claimsDone"])


def shows_evidence(text):
    return any(pattern.search(report_text(text)) for pattern in PATTERNS["evidence"])


def says_not_checked(text):
    return any(pattern.search(report_text(text)) for pattern in PATTERNS["notChecked"])


def proof(text):
    """What a finished report says about its own proof, in plain words (37, 45).

    ``unproven``: it says done and shows nothing that was run or looked at. ``partial``: it names what was not
    checked. ``shown``: it says done and shows what was checked. ``none``: it claims nothing either way.
    """
    found = _proof(str(text or ""))
    return {**found, "checked": list(found["checked"]), "notChecked": list(found["notChecked"])}


@functools.lru_cache(maxsize=256)
def _proof(text):
    """Every saved reply is classified again on every read of its chat: half of a long Neyvia chat's read (17 Dec)."""
    # Sentences are shown to the person, so keep code and link words; each sentence is still classified on report_text.
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", display_text(text)) if s.strip()]
    checked = [s[:160] for s in sentences if shows_evidence(s) and not says_not_checked(s)][:3]
    unchecked = [s[:160] for s in sentences if says_not_checked(s)][:3]
    done = claims_done(text)
    if unchecked:
        verdict = "partial"
    elif done and not checked:
        verdict = "unproven"
    else:
        verdict = "shown" if done else "none"
    lines = {"unproven": "It says it is done but does not say what was run or looked at.",
             "partial": "It says what was not checked.",
             "shown": "It says what was checked.", "none": ""}
    return {"verdict": verdict, "claimsDone": done, "checked": checked, "notChecked": unchecked, "line": lines[verdict]}


def ended_label(text):
    if needs_you(text):
        return RULES["labels"]["needsYou"]
    if unfinished(text):
        return RULES["labels"]["unfinished"]
    return RULES["labels"]["unproven" if proof(text)["verdict"] == "unproven" else "ended"]


def discovery_line(line):
    match = EVENT.match(str(line).strip()[:1200])
    if not match or any(pattern.search(match[1]) for pattern in PATTERNS["eventCode"]):
        return ""
    return str(line).strip()[:1200]
