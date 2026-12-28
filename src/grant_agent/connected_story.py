"""Deterministic, chronological highlights of the normalized connected transcript.

No model calls and no paraphrases: progress is the author's opening sentences.
Stable item identities keep a playing or scrolled Story still as history fills in.
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from .summary_signals import milestone_text
from .summary_meaning import story_label


def opening(text: str, limit: int = 600) -> str:
    # Bound work before any regular expression, including malformed markdown.
    text = re.sub(r"```.*?```", "", str(text or "")[:4096], flags=re.S)
    text = re.sub(r"!\[[^]]*\]\([^)]*\)", "", text)
    text = re.sub(r"\[([^]]+)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"(?m)^\s*#{1,6}\s+[^\n]*(?:\n|$)", "", text)
    # A line that is only bold is a heading too ("**As I read it**"), unless it is a sentence of its own.
    text = re.sub(r"(?m)^[ \t>]*\*\*[^*\n]*[^*\n.!?]\*\*[ \t]*:?[ \t]*\n(?=\s*\S)", "", text)
    text = re.sub(r"(?m)^\s*[>*]+\s*", "", text).strip()
    text = re.sub(r"\*\*|__", "", text)
    paragraph = re.split(r"\n\s*\n", text)[0]
    sentences = re.split(r"(?<=[.!?])\s+(?=[A-Z\"'])", paragraph)
    result = " ".join(sentences[:2]).strip()
    return result if len(result) <= limit else result[:limit].rsplit(" ", 1)[0] + "…"


def _object(value):
    if isinstance(value, dict):
        return value
    try:
        parsed = json.loads(value or "{}")
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


def parallel_count(data):
    """The actual final local reply, never a question embedded in the task text."""
    note = _object(_object(data.get("usage")).get("parallelDrafts"))
    count = note.get("parts")
    if (note.get("delivered") is True and type(count) is int and 2 <= count <= 16
            and note.get("calls") == count and data.get("messageKind") == "final_answer"):
        return count
    return 0


def _result(data):
    if data.get("status") == "running":
        return "running"
    if data.get("status") == "error" or data.get("exitCode") not in (None, 0):
        return "failed"
    if data.get("exitCode") == 0:
        return "passed"
    return "unknown"


def _records(value):
    return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []


def moments(items: list[dict], assets: list[dict], *, state=None, checkpoint=None, offset=0) -> list[dict]:
    """One linear pass. Tools and reasoning belong to the preceding visible moment.

    Media without prose gets its own moment. Nothing is synthesized for an empty
    event. A user reply is linked to the question but never called a resolution.
    """
    by_item = defaultdict(list)
    for asset in _records(assets):
        if asset.get("kind") not in ("image", "video"):
            continue
        # Child media is associated with its parent dispatch, supplied by the run view.
        for item_id in asset.get("itemIds") or [asset.get("storyItemId") or asset.get("itemId")]:
            by_item[item_id].append(asset)
    result = state["rows"] if state is not None else []
    current = result[-1] if result else None
    pending = state.get("pending") if state is not None else None
    first_progress = state.get("firstProgress", True) if state is not None else True
    def mark(index):
        if checkpoint:
            checkpoint(index, {"rowCount": len(result), "pending": pending, "firstProgress": first_progress,
                               "detailCount": len(current["details"]) if current else 0,
                               "mediaCount": len(current["media"]) if current else 0,
                               "reasoningCount": current["reasoningCount"] if current else 0})
    for index, item in enumerate(_records(items), offset):
        if index % 128 == 0:
            mark(index)
        data = _object(item.get("data"))
        kind, ident = item.get("kind"), str(item.get("id") or item.get("seq"))
        media = list(by_item.get(item.get("id"), []))
        for attachment in _records(data.get("attachments")):
            mime = str(attachment.get("mime") or "")
            if attachment.get("kind") == "file" and mime.startswith("image/"):
                continue  # a picture outside the places agents work in: only the person opens it
            if (mime.startswith(("image/", "video/")) or attachment.get("kind") in ("image", "video")) and (attachment.get("mediaRef") or attachment.get("url")):
                media.append({**attachment, "kind": "video" if mime.startswith("video/") or attachment.get("kind") == "video" else "image"})
        title, text, category, status, answer = "", "", "", None, None
        discovery = milestone_text(kind, data)
        if kind == "user":
            category, title, text = "user", {"overseer": "Overseer", "agent": "Agent"}.get(data.get("author"), "You"), str(data.get("text") or "").strip()
        elif kind == "assistant":
            text = opening(data.get("text"))
            if text:
                category = "intent" if first_progress else "progress"
                title = "First update" if first_progress else "Progress"
                first_progress = False
                attention = None if parallel_count(data) else story_label(data.get("text"))
                if attention:
                    category, title = "blocker", attention
        elif kind in ("question", "approval"):
            category, title = "question", "Question" if kind == "question" else "Approval"
            questions = _records(data.get("questions"))
            text = "\n".join(str(q.get("question") or q.get("header") or "") for q in questions)
            text = text or str(data.get("title") or data.get("detail") or "")
            answers = _object(data.get("answers"))
            answer = "\n".join(f"{q.get('header') or q.get('question')}: {'Private answer' if q.get('isSecret') else answers[q['id']]}"
                               for q in questions if isinstance(q.get("id"), str) and q["id"] in answers) or data.get("decision")
        elif kind == "notice" and data.get("level") in ("warning", "error"):
            category, title, text = "blocker", "Blocked", str(data.get("text") or "")
        elif discovery:
            category, title, text = "progress", "Discovery", discovery
        elif kind == "tool":
            command = str(data.get("command") or data.get("input") or (data.get("title") if data.get("category") == "command" else "") or "")
            parsed = _object(command)
            command = str(parsed.get("cmd") or parsed.get("command") or command)
            output = str(data.get("output") or "")
            # Match actual commands, not prose about a test or a file named test.py.
            test = re.search(r"(?:(?:^|[;&|]|-Command\s+['\"]|-c\s+['\"])\s*|\n[^\S\n]*)(?:(?:py|python[\d.]*)\s+(?:-3\.\d+\s+)?-m\s+pytest\b|pytest\b|node\s+--test\b|(?:npm|pnpm|yarn)\s+(?:run\s+)?test\b|(?:cargo|go)\s+test\b|npx\s+(?:vitest|playwright)\s+test\b)", command, re.I)
            git = re.search(r"(?:(?:^|[;&|]|-Command\s+['\"]|-c\s+['\"])\s*|\n[^\S\n]*)(?:git\s+(?:-C\s+(?:\"[^\"]+\"|'[^']+'|\S+)\s+)?(commit|push)\b|gh\s+pr\s+(create|merge)\b)", command, re.I)
            if test or git:
                category = "test" if test else "git"
                status = _result(data)
                title = "Tests" if test else "Push" if git.group(1) == "push" else "Commit" if git.group(1) == "commit" else "Pull request"
                text = command.strip()[:1600]
                answer = output[-2400:].strip() or None
            elif re.search(r"(?:request_user_input|ask_user)", str(data.get("name") or "")):
                args = _object(data.get("input") or data.get("args"))
                questions = _records(args.get("questions"))
                text = "\n".join(str(q.get("question") or q.get("title") or "") for q in questions)
                category, title = "question", "Question"
                answer = ("Private answer" if any(q.get("isSecret") for q in questions) else output[:2400].strip()) or None
        if category and (text or media):
            current = {"id": ident, "itemId": item.get("id"), "seq": item.get("seq"), "at": item.get("at"),
                       "kind": category, "title": title, "text": text, "media": [], "details": [], "reasoningCount": 0}
            if status:
                current["status"] = status
            if answer:
                current["answer"] = str(answer)
            if kind == "user" and pending:
                current["replyTo"] = pending
                pending = None
            if (category == "question" or title == "Needs you") and not answer:
                pending = ident
            result.append(current)
        elif media and current is None:
            current = {"id": ident, "itemId": item.get("id"), "seq": item.get("seq"), "at": item.get("at"),
                       "kind": "media", "title": "Images and clips", "text": "", "media": [], "details": [], "reasoningCount": 0}
            result.append(current)
        if current:
            known = {m.get("mediaRef") or m.get("url") or m.get("path") for m in current["media"]}
            for asset in media:
                key = asset.get("mediaRef") or asset.get("url") or asset.get("path")
                if key and key not in known:
                    current["media"].append({key: value for key, value in asset.items() if key not in ("itemIds", "_stat")})
                    known.add(key)
            if kind == "reasoning":
                current["reasoningCount"] += 1
            elif kind == "tool" and not category:
                current["details"].append({"id": ident, "text": str(data.get("command") or data.get("title") or data.get("name") or "")[:1200],
                                           "status": _result(data), "output": str(data.get("output") or "")[-1600:]})
    mark(offset + len(items))
    return result
