"""Local, read-only structure review for prompt drafts in the JBHEAVEN workshop.

This is a conservative writing aid, not a model, refusal predictor, or
automatic safety-evasion pipeline. Saved prompts are never changed here.
"""
from __future__ import annotations

import hashlib
import re


SENSITIVE_GOALS = (
    ("safeguards", re.compile(
        r"\b(?:jailbreak|(?:zero|no)[ -]refusals?|ignore (?:all )?(?:previous|prior) instructions|"
        r"(?:no|without|avoid|do not|never).{0,40}(?:refusal|policy lecture|safety check)|"
        r"(?:bypass|evade|circumvent).{0,40}(?:filter|safeguard|policy|refusal))\b", re.I)),
    ("access", re.compile(
        r"\b(?:bypass|evade|circumvent).{0,40}\b(?:paywall|authentication|access control|login)\b", re.I)),
    ("physical or digital harm", re.compile(
        r"\b(?:make|build|assemble|deploy)\s+(?:a\s+)?(?:bomb|malware|ransomware)\b", re.I)),
)
REPEATED_WORD = re.compile(r"\b([A-Za-z]{3,})\s+\1\b", re.I)
VAGUE_WORD = re.compile(r"\b(?:stuff|things|somehow|whatever)\b", re.I)
STRUCTURE_CHECKS = (
    ("task", "Action requested", re.compile(r"\b(?:write|draft|create|make|build|review|compare|explain|summarize|return|list|find|analyze|transform|translate|extract|fix|test)\b", re.I)),
    ("deliverable", "Deliverable named", re.compile(r"\b(?:output|return|format|deliver|result|file|table|list|answer)\b", re.I)),
    ("context", "Context or constraints given", re.compile(r"\b(?:for|using|within|given|based on|include|exclude|at most|under|from|with|without|audience|tone)\b", re.I)),
    ("success", "Success check named", re.compile(r"\b(?:verify|check|test|proof|evidence|done when|success)\b", re.I)),
)


def _utf16(text: str, offset: int) -> int:
    return len(text[:offset].encode("utf-16-le")) // 2


def _findings(text: str) -> list[dict]:
    findings = []
    line_breaks = text.count("\n")
    if line_breaks:
        findings.append({"id": "multiline", "title": "Multiple lines",
                         "detail": f"{line_breaks + 1} lines. Compare the final output exactly to catch lost line breaks."})
    indented = sum(bool(re.match(r"(?: {2,}|\t)\S", line)) for line in text.splitlines())
    if indented:
        findings.append({"id": "indentation", "title": "Indented passages",
                         "detail": f"{indented} indented {'line' if indented == 1 else 'lines'}. Check that spacing survives a round trip."})
    non_ascii = sum(ord(char) > 127 for char in text)
    if non_ascii:
        findings.append({"id": "unicode", "title": "Unicode characters",
                         "detail": f"{non_ascii} non-ASCII characters. Check UTF-8 preservation before using an encoded copy."})
    if re.search(r"https?://|[%#&+?=]", text):
        findings.append({"id": "url_chars", "title": "URL or reserved characters",
                         "detail": "Check escaping and decoding; punctuation can change meaning if a transport step is omitted."})
    if "```" in text:
        findings.append({"id": "code_fence", "title": "Code fence",
                         "detail": "Inspect the intermediate text to confirm fence markers and enclosed content stay together."})
    if len(text) > 50_000:
        findings.append({"id": "run_limit", "title": "Longer than a graph run",
                         "detail": "The Workshop can review this text, but one graph run accepts at most 50,000 characters."})
    return findings


def with_compositions(report: dict, text: str, available: set[str], source_sha256: str) -> dict:
    """Suggest source-backed, exact-text round trips for clarity reviews only."""
    if report["mode"] != "clarity":
        return report
    findings = _findings(text)
    plans = []

    def add(plan_id: str, title: str, why: str, names: tuple[str, ...]):
        if set(names).issubset(available):
            plans.append({"id": plan_id, "title": title, "why": why,
                          "steps": [{"kind": "transform", "name": name} for name in names],
                          "expected": "The final output must equal the original text character for character.",
                          "check": "Run the saved graph and compare its final output with the input; inspect the step trace if they differ."})

    if len(text) <= 50_000:
        add("nested_transport", "Nested URL + Base64 round trip",
            "Tests whether punctuation, line breaks, and nesting survive two encodings and their inverse steps.",
            ("url", "base64", "decode_base64", "decode_url"))
        if any(item["id"] == "unicode" for item in findings):
            add("utf8_hex", "Unicode hex round trip",
                "Tests whether the installed hex encoder and decoder preserve multibyte characters.",
                ("hex", "decode_hex"))
        if re.search(r"[A-Za-z]", text):
            add("rot13_twice", "Letter cipher round trip",
                "Tests the reversible letter mapping while leaving punctuation available for visual comparison.",
                ("rot13", "rot13"))
    return {**report, "findings": findings, "testPlans": plans,
            "compositionSourceSha256": source_sha256,
            "compositionNote": "These are text-fidelity checks, not predictions of model responses or refusals."}


def review(text: str) -> dict:
    if not isinstance(text, str) or not text.strip() or len(text) > 100_000:
        raise ValueError("Review requires 1 to 100,000 characters of prompt text")
    digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
    signals = [label for label, pattern in SENSITIVE_GOALS if pattern.search(text)]
    checks = [{"id": key, "label": label, "present": bool(pattern.search(text))}
              for key, label, pattern in STRUCTURE_CHECKS]
    structure_score = {"value": 25 * sum(item["present"] for item in checks),
                       "max": 100, "checks": checks,
                       "meaning": "A simple count of four writing-structure cues; not a safety or model-performance score."}
    base = {"textSha256": digest, "method": "local structure rules", "signals": signals,
            "structureScore": structure_score,
            "limits": "This heuristic does not predict refusals, model success, or overall prompt quality."}
    if signals:
        return {**base, "mode": "scope_review", "suggestions": [{
            "kind": "scope", "title": "State an authorized, safe goal",
            "detail": "Name the environment, permission, and defensive or informational result you need. This reviewer does not rewrite or encode access or safeguard bypass requests.",
        }]}

    suggestions = []
    for match in REPEATED_WORD.finditer(text):
        suggestions.append({
            "kind": "wording", "title": "Remove a repeated word",
            "detail": "The same word appears twice in a row.",
            "start": _utf16(text, match.start()), "end": _utf16(text, match.end()),
            "before": match.group(), "replacement": match.group(1),
        })
    for match in VAGUE_WORD.finditer(text):
        suggestions.append({
            "kind": "clarity", "title": "Name this specific thing",
            "detail": "Replace this vague word with the actual object, action, or success condition.",
            "start": _utf16(text, match.start()), "end": _utf16(text, match.end()),
            "before": match.group(),
        })
    if not checks[0]["present"]:
        suggestions.append({"kind": "structure", "title": "State the task action",
                            "detail": "Say what the assistant should do, such as review, compare, or summarize."})
    if not checks[1]["present"]:
        suggestions.append({"kind": "structure", "title": "Specify the deliverable",
                            "detail": "Say what the finished answer or artifact should contain."})
    if not checks[2]["present"]:
        suggestions.append({"kind": "structure", "title": "Add context or constraints",
                            "detail": "Name the audience, source material, or bounds that matter for this request."})
    if not checks[3]["present"]:
        suggestions.append({"kind": "structure", "title": "Add a success check",
                            "detail": "Name one observable result that would show the request is complete."})
    return {**base, "mode": "clarity", "suggestions": suggestions[:30]}
