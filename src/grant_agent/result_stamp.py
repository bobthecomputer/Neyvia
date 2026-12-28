"""Small, honest provenance at the boundary where observations reach a model."""
from __future__ import annotations

from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
import json
from pathlib import Path
import re


def instant(value=None):
    if value is None:
        return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    try:
        if isinstance(value, (int, float)):
            return datetime.fromtimestamp(value, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
        text = str(value).strip()
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return parsed.isoformat(timespec="seconds") if parsed.tzinfo else text[:10]
    except (ValueError, TypeError, OverflowError, OSError):
        try:
            return parsedate_to_datetime(str(value)).isoformat(timespec="seconds")
        except (ValueError, TypeError, OverflowError):
            return "unknown"


class _Dates(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.dates = {}

    def handle_starttag(self, tag, attrs):
        fields = dict(attrs)
        key = fields.get("property", fields.get("name", fields.get("itemprop", ""))).lower()
        if tag == "meta" and key in {"article:published_time", "article:modified_time", "datepublished", "datemodified", "date", "dc.date", "dcterms.date"}:
            self.dates[key] = fields.get("content")
        if tag == "time" and fields.get("datetime"):
            self.dates.setdefault("time", fields["datetime"])


def page_metadata(data, *, last_modified=None):
    """Page publication/modification, never HTTP Date or an arbitrary event date."""
    parser = _Dates()
    if b"%PDF-" not in data[:1024]:
        try:
            parser.feed(data[:2 * 1024 * 1024].decode("utf-8", errors="replace"))
        except (ValueError, AssertionError):
            pass  # Missing date metadata must not break a document read.
    for key in ("article:modified_time", "datemodified", "article:published_time", "datepublished", "dc.date", "dcterms.date", "date", "time"):
        if parser.dates.get(key) and (at := instant(parser.dates[key])) != "unknown":
            return {"pageDate": at, "pageDateBasis": key}
    # Structured publication dates are bounded and parsed as data, not executed.
    match = re.search(r'"(dateModified|datePublished)"\s*:\s*"([^"\n]{4,80})"', data[:2 * 1024 * 1024].decode("utf-8", errors="replace"))
    if match and (at := instant(match[2])) != "unknown":
        return {"pageDate": at, "pageDateBasis": "jsonld:" + match[1]}
    if last_modified and (at := instant(last_modified)) != "unknown":
        return {"pageDate": at, "pageDateBasis": "http:last-modified"}
    return {"pageDate": None, "pageDateBasis": "unknown"}


def _value(payload):
    for _ in range(8):
        if not isinstance(payload, dict):
            return {}
        child = payload.get("toolResult", payload.get("result"))
        if not isinstance(child, dict):
            return payload
        payload = child
    return payload


def stamp(name, args=None, payload=None, *, root=None, read_at=None):
    args, value = args or {}, _value(payload or {})
    short = str(name).removeprefix("neyvia.")
    source = value.get("finalUrl") or value.get("url") or value.get("link") or value.get("path") or args.get("url") or args.get("path") or short
    if source == short and "search" in short and value.get("provider"):
        source = short + ":" + str(value["provider"])
    when = value.get("pageDate") or value.get("fileTime") or value.get("observedAt") or value.get("capturedAt") or value.get("modified") or value.get("updatedAt")
    if not when and short.startswith("memory."):
        dates = re.findall(r' as of "([^"\n]+)"', str(value.get("section", "")))
        when = min(dates) if dates else None
    remembered = bool(value.get("cacheHit") or value.get("cached") or short.startswith(("memory.", "context.", "semantic.memory.")) or short in {"web.read", "web.cite", "web.passages", "web.body"})
    if not when and short.startswith(("workspace.", "files.", "notes.")) and root and isinstance(source, str):
        try:
            from .caller_paths import on_other_server
            path = Path(root) / source
            # Stat only the named source, and nothing on another computer. Never open a file to manufacture provenance.
            if not on_other_server(path, lambda: (root, Path(root).resolve())):
                path = path.resolve()
                if path.is_relative_to(Path(root).resolve()):
                    when = path.stat().st_mtime
        except (OSError, ValueError):
            pass
    if not when and not remembered and short.startswith(("cua.", "screen.", "perception.", "laya.glance")):
        when = value.get("fetchedAt") or read_at or instant()
    # A cache read keeps the original fetch instant separate from this read.
    fields = {"source": str(source)[:300], "true": instant(when) if when else "unknown",
              "read": instant(read_at), "via": "remembered" if remembered else "now"}
    return "M stamp " + " ".join(key + "=" + json.dumps(val, ensure_ascii=False) for key, val in fields.items())


def payload(root, name, args, value):
    """Called before receipt hashing. Immutable receipts are never rewritten."""
    if not isinstance(value, dict) or value.get("receiptHash"):
        return value
    return {**value, "resultStamp": stamp(name, args, value, root=root)}


def rendered(host, name, args, value, text):
    """Stamp the actual CL projection, including direct observer results."""
    if isinstance(value, dict) and value.get("schema") == "neyvia.web-answer.v1":
        # Generic codecs otherwise repeat fact/evidence/CL/tried as JSON and
        # can archive the whole answer at the host's 4k projection boundary.
        header = next((s for s in text.splitlines() if s.startswith("S ")), "")
        text = (header + "\n" if header else "") + value["cl"]
    if name.removeprefix("neyvia.") == "perception.observe" and isinstance(value, dict) and value.get("coverage") and value.get("layer") in {"audio", "video"}:
        # The generic projection budgets nested JSON. This observer already speaks
        # CL, with quoted, untrusted OCR and time-keyed RFC 6902 deltas.
        from .video_timeline import render
        text = render(value)
    if name.removeprefix("neyvia.") == "perception.observe" and isinstance(value, dict) and value.get("localImage"):
        text = value["cl"]
    if name.removeprefix("neyvia.") == "video.review" and isinstance(value, dict) and "findings" in value:
        from .video_review import render
        text = render(value)
    if name.removeprefix("neyvia.") == "perception.observe" and isinstance(value, dict) and value.get("layer") == "model":
        from .perception_model import render
        text = render(value)
    if name.removeprefix("neyvia.") in {"motion.edit", "motion.preview", "motion.export", "motion.inspect"} and isinstance(value, dict):
        text = "E motion " + json.dumps({k:v for k,v in value.items() if k not in {"resultStamp", "uiVisibility", "whatPersonSees"}}, ensure_ascii=False, separators=(",", ":")) + "\n"
    line = stamp(name, args, value, root=host.root)
    from .use_count import rendered_result
    rendered_result(host.root, name, args, text, stamp_line=line)
    return line + "\n" + text


def memory_packet(host, packet):
    if not packet.get("section"):
        return packet
    line = stamp("memory.recall", payload=packet, root=host.root)
    from .use_count import current, hand
    turn = current(host.root) if host.root else ""
    hand(host.root, turn, "memory", packet["section"])
    hand(host.root, turn, "stamp:memory", line)
    section = packet["section"].replace("</neyvia-memory>", line + "\n</neyvia-memory>")
    return {**packet, "section": section}


def mcp(root, name, args, result, session_id=""):
    if not isinstance(result, dict) or not isinstance(result.get("content"), list):
        return result
    content = [row for row in result["content"] if not (row.get("type") == "text" and str(row.get("text", "")).startswith("M stamp "))]
    value = result.get("structuredContent") or {}
    observed = _value(value)
    if observed.get("schema") == "neyvia.web-answer.v1":
        content = [{"type": "text", "text": observed["cl"]}]
    line = stamp(name, args, value, root=root)
    from .use_count import rendered_result
    rendered_result(root, name, args, "\n".join(row.get("text", "") for row in content if row.get("type") == "text"), session_id=session_id, stamp_line=line)
    return {**result, "content": [{"type": "text", "text": line}, *content]}


def mod_result(root, body, value):
    from .use_count import rendered_result
    name = str(body.get("tool") or "")
    args = body.get("args") or body.get("arguments") or {}
    line = stamp(name, args, value, root=root)
    rendered_result(root, name, args, value, session_id=str(body.get("session") or ""), stamp_line=line)
    return payload(root, name, args, value)


def rpc_error(root, request, response, session_id=""):
    error = response["error"]
    params = request.get("params") or {}
    name, args = str(params.get("name") or "tool"), params.get("arguments") or {}
    line = stamp(name, args, error, root=root)
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    message = str(error.get("message") or "")
    previous = data.get("resultStamp")
    if previous and message.endswith("\n" + previous):
        message = message[:-(len(previous) + 1)]
    from .use_count import rendered_result
    rendered_result(root, name, args, message, session_id=session_id, stamp_line=line)
    return {**response, "error": {**error, "message": message + "\n" + line, "data": {**data, "resultStamp": line}}}
