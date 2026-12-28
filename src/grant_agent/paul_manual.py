"""The owner's personal manual as the host applies it at intent time.

Source of truth: manuals/cl/working-with-paul.cl (CL 1.1), compiled to
manuals/working-with-paul.manual.json. Probabilistic rules are guidance lines of
the form ``p=0.93 n=41 c=2 [category] rule``: p is the Laplace estimate
(n+1)/(n+c+2) of how often the reading held in his real messages, n the
supporting messages and c the contradicting ones. Judgement points are the
manual's J entries. No model is called here.

It is one owner's personal manual: it stays on that owner's PC. Public builds leave it out (scripts/public_export.py),
and everything that reads it then has nothing to add.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
MANUAL = REPO / "manuals/working-with-paul.manual.json"
RULE = re.compile(r"^p=(?P<p>[01]\.\d\d) n=(?P<n>\d+) c=(?P<c>\d+) \[(?P<cat>[a-z-]+)\] (?P<rule>.+)$", re.S)
# Order in which the intent-time brief presents categories, and its label for each.
SECTIONS = (("vocab", "Sound-alikes and their words"), ("correction", "Corrections"), ("noise", "Not asks"),
            ("scope", "Scope"), ("done", "What done means"), ("priority", "Priorities"),
            ("ask", "Recurring asks"), ("frustration", "Frustration signals"), ("style", "Style"))
BRIEF_MIN_P = 0.7


def home() -> str:
    """The manual this person's corrections and ways of writing belong to: their personal one where this copy of Neyvia
    has it, otherwise the general one every copy has."""
    return "working-with-paul" if MANUAL.is_file() else "intent"


def laplace(n: int, c: int) -> float:
    return (n + 1) / (n + c + 2)


@lru_cache(maxsize=4)
def _load(path: str, stamp: float) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    rules, judgements = [], []
    for chapter_name, chapter in data["chapters"].items():
        for line in chapter.get("guidance", []):
            match = RULE.match(line)
            if match:
                rules.append({"chapter": chapter_name, "p": float(match["p"]), "n": int(match["n"]),
                              "c": int(match["c"]), "category": match["cat"], "rule": match["rule"].strip()})
        for name, row in chapter.get("judge", {}).items():
            judgements.append({"chapter": chapter_name, "name": name, **row})
    return {"rules": rules, "judgements": judgements}


def profile(path: Path | None = None) -> dict:
    """Parsed probabilistic rules and judgement points; cached per file version."""
    path = Path(path or MANUAL)
    if not path.is_file():
        return {"rules": [], "judgements": []}
    return _load(str(path), path.stat().st_mtime)


def validate(path: Path | None = None) -> list[str]:
    """Every probabilistic rule must carry a p that matches its own evidence counts."""
    problems = []
    for rule in profile(path)["rules"]:
        if abs(rule["p"] - laplace(rule["n"], rule["c"])) > 0.011:
            problems.append(f"p={rule['p']} disagrees with n={rule['n']} c={rule['c']}: {rule['rule'][:60]}")
        if rule["category"] not in {name for name, _ in SECTIONS}:
            problems.append("unknown category " + rule["category"])
    return problems


# Level 1 (every turn note) keeps the strongest few rules per category; level 2 (the intent checklist
# prompt for a long message) carries every rule at or above BRIEF_MIN_P plus the judgement cues.
LEVEL1_CAPS = {"vocab": 6, "correction": 2, "noise": 3, "scope": 3, "done": 1, "priority": 0, "ask": 1,
               "frustration": 2, "style": 0}
HEADER = ("HOW THIS PERSON WRITES, learned from their real messages: [p/n] = how often a reading held / messages it rests on. "
          "Apply p >= .85 silently; below that keep their literal words and say which reading you took. When a judgement "
          "point applies and no cue settles it, keep the ask, take the safer reading and add one question.")


def _sorted(rules, category, min_p):
    return sorted((r for r in rules if r["category"] == category and r["p"] >= min_p), key=lambda r: (-r["n"], -r["p"]))


def brief(level: int = 2, min_p: float = BRIEF_MIN_P, path: Path | None = None) -> str:
    """The model view applied at intent time: rules by category with their odds, then the judgement points."""
    data = profile(path)
    if not data["rules"]:
        return ""
    lines = [HEADER]
    for category, label in SECTIONS:
        chosen = _sorted(data["rules"], category, min_p if level >= 2 else 0.85)
        if level < 2:
            chosen = chosen[:LEVEL1_CAPS.get(category, 0)]
        if chosen:
            lines.append(label + ":")
            lines += [f"- {r['rule']} [{r['p']:.2f}/{r['n']}]" for r in chosen]
    judgements = [j for j in data["judgements"] if j["chapter"] != "overview"]
    if judgements and level >= 2:
        lines.append("Judgement points (genuinely ambiguous; the cues decide):")
        lines += [f"- J {j['name']} {'|'.join(j['options'])}: {j['question']} {j['constraints']}" for j in judgements]
    elif judgements:
        lines.append("Judgement points: " + "; ".join(f"{j['name']} ({'|'.join(j['options'])})" for j in judgements) + ".")
    lines.append("Every rule with its evidence: neyvia.manual.load(id='working-with-paul', chapter='reading' or 'intent').")
    return "\n".join(lines)
