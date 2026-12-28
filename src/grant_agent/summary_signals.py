"""Recorded milestones shared by chat summaries. No generated paraphrases."""
import json
import re
from .summary_meaning import discovery_line

DISCOVERY = re.compile(r"\b(?:discovered|discovery|milestone|unlocked)\b", re.I)
_FENCE_OPEN = re.compile(r"(`{3,}|~{3,})[ \t]*([\w.+-]*)[^\n]*\n?")
_CARD_FIELD = re.compile(r'"(title|lead|why|text)"\s*:\s*"((?:[^"\\]|\\.)*)"')


def _card_said(body):
    """A card's own words for one line: its title, then its recap lead, strong line or first text (never its JSON)."""
    try:
        card = json.loads(body)
    except (ValueError, TypeError):
        card = None
    if isinstance(card, dict):
        nodes = [node for node in card.get("ui") or [] if isinstance(node, dict)]
        lines = [node.get("lead") for node in nodes if node.get("type") == "recap"]
        lines += [node.get("text") for node in nodes if node.get("type") == "text" and node.get("tone") == "strong"]
        lines += [(node.get("why") if node.get("type") == "context" else node.get("text")) for node in nodes]
        title = card.get("title")
    else:  # cut off by a length limit: the complete string fields that came before the cut
        fields = {}
        for name, raw in _CARD_FIELD.findall(str(body)):
            try:
                fields.setdefault(name, json.loads('"' + raw + '"'))
            except ValueError:
                continue
        title, lines = fields.get("title"), [fields.get("lead"), fields.get("why"), fields.get("text")]
    title = " ".join(str(title).split())[:120] if isinstance(title, str) else ""
    line = next((" ".join(value.split()) for value in lines if isinstance(value, str) and value.strip()), "")[:200]
    return f"{title}: {line}" if title and line and line != title else title or line


def card_words(text):
    """Text with every ```neyvia-ui card as the card's own words, for any one-line excerpt.

    Agents put cards in their replies, and excerpts cut replies to a length: a card cut mid-JSON lost its closing
    fence, so Home, the sidebar, the bell and the morning brief showed ``neyvia-ui {"title": …``. Every excerpt
    builder runs this first. Other closed code blocks are left for the caller; a code block cut off by a limit is
    dropped, since half a block says nothing. web/src/neyvia/next/nxSummarySignals.js cardWords is the same rule.
    """
    text = str(text or "")
    bare = text.lstrip()
    if bare.startswith("{") and '"ui"' in bare[:4000] and ('"report"' in bare[:400] or '"title"' in bare[:400]):
        # 12 Dec: a reply that is only a card's JSON, without the fence, read as raw JSON in the morning brief.
        return _card_said(bare) or text
    if "```" not in text and "~~~" not in text:
        return text
    out, at = [], 0
    while (opened := _FENCE_OPEN.search(text, at)) is not None:
        out.append(text[at:opened.start()])
        fence, language = opened.group(1), opened.group(2).lower()
        closing = re.compile(re.escape(fence[0]) + "{" + str(len(fence)) + ",}").search(text, opened.end())
        body = text[opened.end():closing.start() if closing else len(text)]
        at = closing.end() if closing else len(text)
        if language == "neyvia-ui":
            words = _card_said(body.strip())
            out.append(f"\n{words}\n" if words else "\n")
        elif closing:
            out.append(text[opened.start():at])
    out.append(text[at:])
    return "".join(out).strip()


def milestone_text(kind, data):
    if not isinstance(data, dict) or kind not in {"notice", "tool"}:
        return ""
    if kind == "notice":
        text = str(data.get("text") or data.get("title") or "")[:1200]
        return discovery_line(text)
    output = data.get("output")
    if isinstance(output, str):
        output = output[:8192]
        if not DISCOVERY.search(output):
            return ""
        try:
            output = json.loads(output)
        except (ValueError, TypeError):
            # A literal event line from a tool is retained as its own report.
            return next((event for line in output.splitlines() if (event := discovery_line(line))), "")
    if isinstance(output, dict):
        rows = output.get("events") if isinstance(output.get("events"), list) else [output]
        for row in rows[:40]:
            if not isinstance(row, dict):
                continue
            text = str(row.get("text") or row.get("message") or row.get("title") or "")[:1200]
            event = str(row.get("event") or row.get("type") or "")
            if text and DISCOVERY.search(text + " " + event):
                return text
    return ""


def latest_summary(items):
    progress, last_step = None, None
    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        kind, data = item.get("kind"), item.get("data")
        if not isinstance(data, dict):
            continue
        if last_step is None and kind in {"assistant", "tool", "notice", "question", "approval", "user"}:
            last_step = {"id": item.get("id"), "at": item.get("at"), "kind": kind}
        # Cards become their words before the cut, so a long card never leaves half its JSON in the excerpt.
        text = card_words(data.get("text"))[:1200] if kind == "assistant" else milestone_text(kind, data)
        if progress is None and text.strip():
            progress = {"text": text, "at": item.get("at"), "itemId": item.get("id"), "kind": kind}
        if progress is not None and last_step is not None:
            break
    return progress, last_step
