"""A bounded account of recorded work, not a claim that the brief is complete.

Built only when a Story snapshot changes. Every displayed statement keeps its
source item; tool output and reasoning never become an authored summary.
"""
import re

from .connected_story import opening, _object
from .connected_sessions.plan import latest_plan
from .summary_meaning import needs_you, unfinished
from .memory_recall import visible_chat_text
from .summary_signals import card_words


def excerpt(text, *, attention=False):
    # Headings describe the document, not what happened. Keep real prose and
    # the next action even when a provider separates them with Markdown.
    lines = []
    next_line = False
    rows = card_words(text)[:8192].splitlines()
    for at, raw in enumerate(rows):
        heading = re.match(r"^\s*#{1,6}\s+(.+?)\s*#*\s*$", raw)
        # A line that is only bold leads into what follows it, like a heading; alone it is all there is to say.
        heading = heading or any(row.strip() for row in rows[at + 1:]) and re.match(r"^\s*\*\*([^*]*[^*.!?:])\*\*\s*:?\s*$", raw)
        if heading:
            next_line = bool(re.match(r"next(?: steps?)?$", heading[1], re.I))
            continue
        line = re.sub(r"^\s*(?:[-*+] |\d+[.)] )", "", raw).strip()
        line = re.sub(r"[*`]", "", line)
        if not line:
            continue
        if next_line:
            line = "Next: " + line
            next_line = False
        lines.append(line)
    sentences = [part for line in lines for part in re.split(r"(?<=[.!?])\s+", line) if part]
    if attention:
        return opening(next((part for part in sentences if needs_you(part)), " ".join(sentences)), 280)
    first = " ".join(sentences[:2])
    next_step = next((line for line in lines if re.match(r"next(?: steps?)?\s*:", line, re.I)), "")
    if next_step and next_step not in first:
        return opening(first, 190) + " " + opening(next_step, 90)
    return opening(first, 280)


def turn_final(item):
    data = _object(item.get("data"))
    return data.get("phase") in ("final_answer", "final") or data.get("stop_reason") == "end_turn"


def account(items, rows):
    by_id = {item.get("id"): item for item in items if isinstance(item, dict)}

    def cite(row, *, attention=False):
        item = by_id.get(row.get("itemId")) or {}
        data = _object(item.get("data"))
        text = data.get("text") if item.get("kind") in ("assistant", "user") else row.get("text")
        if item.get("kind") == "user":
            text = visible_chat_text(text)
        return {"id": row["id"], "at": row.get("at"), "text": excerpt(text, attention=attention),
                "title": row.get("title"), "status": row.get("status")}

    requests, pending, results = [], {}, {}
    report, picture = None, None
    reports = []
    for row in rows:
        if row.get("kind") == "user" and row.get("title") == "You" and not row.get("replyTo"):
            requests.append(row)
        pending.pop(row.get("replyTo"), None)
        if row.get("kind") == "question" or row.get("title") == "Needs you":
            if row.get("answer"):
                pending.pop(row["id"], None)
            else:
                pending[row["id"]] = row
        item = by_id.get(row.get("itemId")) or {}
        if item.get("kind") == "assistant":
            report = row
            reports.append(row)
        if row.get("kind") in ("test", "git"):
            # The newest result of the same command supersedes its failed run.
            key = (row["kind"], row.get("text"))
            results.pop(key, None)
            results[key] = row
        if row.get("media"):
            picture = row
    plan = latest_plan(items)
    steps = (plan or {}).get("items") or []
    completed = [step for step in steps if step.get("status") == "completed"]
    remaining = [step for step in steps if step.get("status") != "completed"]
    # Keep current work first within the bounded list, preserving actual status.
    remaining.sort(key=lambda step: step.get("status") != "in_progress")
    step = lambda value: {"text": opening(value.get("text"), 180), "status": value.get("status", "pending")}
    report_item = by_id.get((report or {}).get("itemId")) or {}
    report_text = _object(report_item.get("data")).get("text", "")
    after = bool(report and any((item.get("seq") or 0) > (report_item.get("seq") or 0)
                               and item.get("kind") != "reasoning" for item in items))
    earlier = [row for row in reports[:-1] if turn_final(by_id.get(row.get("itemId")) or {}) and not unfinished(_object((by_id.get(row.get("itemId")) or {}).get("data")).get("text", ""))]
    return {
        "earlierReport": cite(earlier[-1]) if earlier and not completed else None,
        "asked": cite(requests[0]) if requests else None,
        "direction": cite(requests[-1]) if len(requests) > 1 else None,
        "report": cite(report) if report else None,
        "afterReport": after,
        "unfinished": bool(report and unfinished(report_text) and not needs_you(report_text)),
        "needsYou": [cite(row, attention=True) for row in list(pending.values())[:3]], "needsYouCount": len(pending),
        "results": [cite(row) for row in list(results.values())[-2:]],
        "plan": {"completed": [step(value) for value in completed[-3:]],
                 "remaining": [step(value) for value in remaining[:3]],
                 "done": len(completed), "total": len(steps), "remainingCount": len(remaining),
                 "at": (plan or {}).get("updatedAt")},
        "mediaMoment": picture["id"] if picture else None,
        "source": {"id": items[-1].get("id"), "seq": items[-1].get("seq")} if items else None,
    }
