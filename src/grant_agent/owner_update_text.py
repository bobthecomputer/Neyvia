"""Extractive owner notices. These describe reports, never certify the work."""
from __future__ import annotations

import json
import re
from pathlib import Path

RULES = json.loads(Path(__file__).with_name("notification_rules.json").read_text(encoding="utf-8"))
OUTCOMES = {key: re.compile(value, re.I) for key, value in RULES["outcomes"].items()}
NEGATIVE = re.compile(RULES["futureOrNegative"], re.I)


def clean(value):
    text = re.sub(r"```[\s\S]*?(?:```|$)", "", str(value or ""))
    text = re.sub(r"\[([^]]{1,500}+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"https?://\S+|\b[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\b|\b[0-9a-f]{7,40}\b", "", text, flags=re.I)
    text = re.sub(r"(?:[A-Za-z]:[\\/]|(?<!\w)(?:/|~/|\.\.?/)|\b(?:src|web|scripts|tests|target|node_modules)[\\/])[^\s,;\])]+", "", text)
    # From the first folder of a path only: tried again from every folder, a long line of encoded data took minutes.
    text = re.sub(r"(?<![\w.-])(?<![\w.-][\\/])(?:[\w.-]+[\\/])+[\w.-]+\.[A-Za-z][A-Za-z0-9]{0,9}\b", "", text)
    text = re.sub(r"\b(?:run|session|commit)(?:[ _-]?id)?\s*[:=]\s*[\w:-]+", "", text, flags=re.I)
    text = re.sub(r"\b(?:PR|pull request)\s*#?\d+\b", "The change", text, flags=re.I)
    text = re.sub(r"#\d+\b", "", text)
    text = re.sub(r"(?im)^(?:(?<!^\n)(?<!^[^\S\n]\n)\s+)?(?:[-*#>]+|\d+[.)])\s*", "", text).replace("`", "").replace("**", "")
    text = re.sub(r"(?<!\s)\s+(?:at|in|from|to)\s*(?=[.!?]|$)", "", text)
    return re.sub(r"[ \t]+", " ", text).strip(" \n-*#:")


def sentences(value):
    return [s.strip(" -*#\t") for s in re.split(r"(?<=[.!?])\s+|\n+", clean(value)) if s.strip(" -*#\t")]


def required_action(value):
    return next((line for line in sentences(value) if re.match(
        r"^(?:Needs you:\s*|Please\s+)(?:review|approve|choose|confirm|select|answer|provide|decide|sign in|tell me)\b", line, re.I)), "")


def outcome(value):
    """Only affirmative, concrete reports interrupt. Questions take priority."""
    lines = sentences(value)
    from .summary_meaning import blocked, needs_you
    for line in lines:
        if needs_you(line) or (line.endswith("?") and re.match(r"(?:which|what|when|where|may I|can you|do you|are you|shall I)\b", line, re.I)):
            return "needs_you", line
        if re.search(r"\b(?:build|tests?|deployment|export|render|task)\s+(?:has\s+)?failed\b|^error:", line, re.I) and not re.match(r"^(?:if|when)\b", line, re.I):
            return "failed", line
        if blocked(line):
            return "needs_you", line
    for line in lines:
        for key, pattern in OUTCOMES.items():
            if not NEGATIVE.search(line) and pattern.search(line):
                return key, line
    return "progress", ""


def project_name(title, project=None, cwd=None):
    candidates = [project, title, re.split(r"[/\\]", str(cwd or "").rstrip("/\\"))[-1]]
    for candidate in candidates:
        name = clean(candidate).splitlines()[0] if candidate and clean(candidate) else ""
        if not name or re.search(r"\b(?:you are|your task|you will|act as|lead developer)\b", name, re.I) or len(name) > 55:
            continue
        name = re.sub(r"(?<!\s)\s+(?:progress|updates?)$", "", name, flags=re.I).split(": ")[0].strip(" .")
        if name:
            return name[:45]
    return "Neyvia"


def clip(text, limit):
    if len(text) <= limit:
        return text
    return text[:limit - 1].rsplit(" ", 1)[0].rstrip(" ,;:") + "…"


def tail(text, limit):
    """The end of a long answer. It starts where a line or a sentence starts, never inside a word (17 Dec: the last 4,000
    characters of a report read "ld that United States agencies" on Home)."""
    text = str(text or "")
    if len(text) <= limit:
        return text
    end = text[-limit:]
    start = re.search(r"\n\s*|(?<=[.!?])\s+", end[:limit // 2]) or re.search(r"\s+", end)
    return end[start.end():] if start else end


def notice(title, detail, state, *, project=None, cwd=None, explicit=False, phase=None):
    category, selected = outcome(detail)
    result_sentence = selected
    action = required_action(detail)
    if state == "failed" or (state == "needs_you" and not (action and category in OUTCOMES)):
        category = state
    elif action:
        state = "needs_you"
        if category == "progress":
            category = "needs_you"
    elif category in {"needs_you", "failed"}:
        state = category
    lines = [s for s in sentences(detail) if not re.match(r"(?:you are\b|(?:pushed\s+)?#?\d+\s+(?:is\s+)?pushed\b|pushed\s*\.?$|(?:commit|branch|checks|tests)\s*[:.]?$)", s, re.I)]
    selected = selected or (lines[0] if lines else "")
    if state == "needs_you" or action:
        selected = action or selected
        selected = re.sub(r"^(?:needs you|needs your (?:answer|decision)):\s*", "", selected, flags=re.I)
        body = "Needs you: " + (selected or "Open the chat to answer the agent.")
    else:
        body = selected or ("The agent stopped before finishing." if state == "failed" else "The agent ended its turn. Open the chat for details.")
    # Include the next plain sentence when it fits; never invent a next step.
    following = ""
    if action and result_sentence and action != result_sentence:
        following = result_sentence
    elif selected in lines and lines.index(selected) + 1 < len(lines):
        following = lines[lines.index(selected) + 1]
    if following and len(body) + len(following) + 1 <= 140:
        body = body.rstrip(".!?") + ("? " if body.endswith("?") else ". ") + following
    body = clip(body, 140).rstrip(" .") + ("" if body.endswith(("?", "!", "…")) else ".")
    body = body[:140]
    body = body[:1].upper() + body[1:]  # a result read from mid-sentence still starts like a sentence
    label = RULES["labels"].get(category)
    if category == "result" or (explicit and category == "progress" and selected):
        label = clip(selected.rstrip(".!?"), 70)
        label = label[:1].lower() + label[1:]
    label = "progress digest" if phase == "owner-digest" else label or "update ready"
    return {"title": project_name(title, project, cwd) + ": " + label, "body": body, "state": state,
            "outcome": category, "interrupt": explicit or state != "done" or category != "progress" or phase == "owner-digest"}
