"""What the owner renderer actually shows, joined to tool feedback.

These observations are presentation feedback, never authority or proof that an
effect succeeded. Missing/expired renderers cannot certify a visible outcome.
"""
from __future__ import annotations

import json
import hashlib
import re
import threading
import time
from contextvars import ContextVar
from urllib.parse import urlsplit, urlunsplit

from .ui_command_bus import bus_for

KEY = "renderer:visibility"
MAX_AGE = 15
_LOCK = threading.RLock()
_DEPTH = ContextVar("ui_feedback_depth", default=0)
PROSE_WARNING = "This is a plain-text question; the person gets no buttons for it. Use the question tool."
_QUESTION = re.compile(
    r"(?:^\s*|[.!?]\s*|\n[^\S\n]*)(?:would you|could you|can you|will you|do you|did you|"
    r"are you|have you|should (?:I|we)|shall (?:I|we)|may I|which\b|what\b|"
    r"where\b|when\b|how (?:would|should|do|can)\b)[^?\n]{0,700}\?", re.I)


def prose_question(text):
    """Conservative feedback hint, not an intent/permission classifier."""
    text = re.sub(r"```[\s\S]*?```|`[^`]*`", "", str(text or ""))
    text = re.sub(r"(?m)^[^\S\n]*>.*$", "", text).strip()
    return bool(_QUESTION.search(text) or re.search(r"[^\n]{2,700}\?[\s*_]*$", text))


def record_prose(root, session_id, text):
    """Remember only the classification of an emitted message, never its body."""
    record_prose_classification(root, session_id, prose_question(text))


def record_prose_classification(root, session_id, question):
    if session_id:
        key = "ui:prose:" + hashlib.sha256(str(session_id).encode()).hexdigest()
        bus_for(root).put(key, {"question": bool(question), "observedAt": time.time()})


def _prose(root, session_id):
    if not session_id:
        return False
    key = "ui:prose:" + hashlib.sha256(str(session_id).encode()).hexdigest()
    row = bus_for(root).get(key, {})
    return row.get("question") is True and 0 <= time.time() - row.get("observedAt", 0) <= 300


def _text(value, limit=200):
    return " ".join(str(value or "").split())[:limit]


def _page(value):
    # A page identity suffices; do not retain sign-in tokens, credentials or queries.
    try:
        url = urlsplit(_text(value, 1500))
        if url.scheme not in {"http", "https", "about", "file", "chrome", "edge"}:
            return ""
        host = url.hostname or ""
        port = f":{url.port}" if url.port else ""
        return urlunsplit((url.scheme, host + port, url.path, "", ""))[:500]
    except ValueError:
        return ""


def report_state(root, state, client_id):
    """Only the authenticated owner UI ingress calls this; tool args never do."""
    if not isinstance(state, dict) or len(json.dumps(state)) > 24000:
        raise ValueError("Expected a small visible-state report")
    if not isinstance(state.get("runtimeId"), str) or not state["runtimeId"]:
        raise ValueError("Visible-state runtimeId is required")
    for field in ("visible", "focused", "desktop", "browserVisible", "previewVisible"):
        if not isinstance(state.get(field), bool):
            raise ValueError(field + " must be a boolean")
    revision = state.get("revision")
    if type(revision) is not int or revision < 0:
        raise ValueError("Visible-state revision is required")
    pages = state.get("pages", [])
    questions = state.get("questions", [])
    if not isinstance(pages, list) or not isinstance(questions, list):
        raise ValueError("pages and questions must be lists")
    def count(value):
        if type(value) is not int or not 0 <= value <= 100:
            raise ValueError("Visible control counts must be between 0 and 100")
        return value
    prose = state.get("proseQuestions", [])
    surfaces = state.get("surfaces", [])
    if not isinstance(prose, list) or not isinstance(surfaces, list):
        raise ValueError("proseQuestions and surfaces must be lists")
    row = {key: state[key] for key in ("visible", "focused", "desktop", "browserVisible", "previewVisible")}
    row.update(runtimeId=_text(state["runtimeId"], 100), revision=revision,
               clientId=_text(client_id, 100), observedAt=time.time(),
               pages=[{"tabId": _text(p.get("tabId")), "url": _page(p.get("url")),
                       "interactive": p.get("interactive") is True} for p in pages[:8] if isinstance(p, dict)],
               questions=[{"requestId": _text(q.get("requestId")), "sessionId": _text(q.get("sessionId")),
                           "buttons": count(q.get("buttons", 0))} for q in questions[:12] if isinstance(q, dict)],
               notifications=count(state.get("notifications", 0)),
               theme=_text(state.get("theme"), 40),
               surfaces=[_text(s, 40) for s in surfaces[:12] if isinstance(s, str)],
               proseQuestions=[_text(s) for s in prose[:12] if isinstance(s, str)])
    bus = bus_for(root)
    with _LOCK:
        clients = bus.get(KEY, {})
        key = row["clientId"] + ":" + row["runtimeId"]
        previous = clients.get(key, {})
        if previous.get("revision", -1) >= revision:
            return {"ok": True, "ignored": True}
        clients[key] = row
        clients = dict(sorted(clients.items(), key=lambda pair: pair[1]["observedAt"])[-8:])
        bus.put(KEY, clients)
    return {"ok": True, "revision": revision}


def observe(root):
    now = time.time()
    rows = [row for row in bus_for(root).get(KEY, {}).values()
            if 0 <= now - row.get("observedAt", 0) <= MAX_AGE]
    # A hidden phone/background document must not hide the owner's desktop.
    rows.sort(key=lambda row: (row["visible"], row["desktop"], row["focused"], row["observedAt"]), reverse=True)
    return {"fresh": bool(rows), **(rows[0] if rows else {})}


def _session(value=""):
    if value:
        return str(value)
    from .browser_site_policy import current_chat
    from .native_spawn_contracts import SPAWN_PARENT
    return current_chat() or str(SPAWN_PARENT.get() or "")


def _same_session(left, right):
    if left == right:
        return True
    from .connected_sessions.registry import parse_session_id
    a, b = parse_session_id(left), parse_session_id(right)
    # Native workers use the conversation id; its rendered chat has the
    # connected-session id. Other harnesses retain their complete identity.
    return bool(a and a[0] == "neyvia" and a[2] == right or b and b[0] == "neyvia" and b[2] == left)


def feedback(root, name="", args=None, *, session_id="", value=None, question_tool=True):
    state = observe(root)
    session_id = _session(session_id)
    warnings = []
    if not state["fresh"]:
        line = "The person's UI state is unknown; no fresh visible-state report has arrived."
    elif not state["visible"]:
        line = "The person's Neyvia window is hidden; no question card, browser pane or preview is visible there."
    else:
        questions = [q for q in state["questions"] if not session_id or _same_session(q["sessionId"], session_id)]
        parts = ([f"A question card with {q['buttons']} buttons is showing" for q in questions]
                 or ["No question card is showing"])
        pages = state["pages"]
        browser = "The browser pane is open" if state["browserVisible"] else "The browser pane is hidden"
        if pages:
            browser += ": " + ", ".join((p["url"] or "page address unavailable") +
                                       (" (read-only)" if not p["interactive"] else "") for p in pages)
        parts += [browser, "Preview is visible" if state["previewVisible"] else "Preview is not visible",
                  f"{state['notifications']} notifications are visible"]
        if state.get("surfaces"):
            parts.append("Visible panes: " + ", ".join(state["surfaces"]))
        if state.get("theme"):
            parts.append("Theme: " + state["theme"])
        line = "; ".join(parts) + "."
    short = name.removeprefix("neyvia.")
    args = args if isinstance(args, dict) else {}
    # Discovery/native envelopes name the real call; presentation feedback must
    # not disappear merely because a model used a deferred tool.
    if short in {"native.call", "tools.invoke", "tools.call"}:
        inner = args.get("toolId") or args.get("name") or args.get("tool") or args.get("toolName")
        if isinstance(inner, str) and inner != name:
            return feedback(root, inner, args.get("arguments") or {}, session_id=session_id, value=value, question_tool=question_tool)
    if short == "cl" and re.search(r"\bbrowser\.(?:open|navigate|show_user|task\.pause)\b", str(args.get("lines") or "")):
        short = "browser.open"
    if short in {"browser.open", "browser.navigate", "browser.show_user", "browser.task.pause", "browser.promote"}:
        if state.get("fresh") and (not state.get("visible") or not state.get("browserVisible")):
            warnings.append("The person can't see this yet; show the browser pane.")
        elif not state.get("fresh"):
            warnings.append("Whether the person can use this page is unverified; show the browser pane and read its UI report.")
        else:
            # An open pane on a different tab still does not show this tool's page.
            args = args or {}
            target = str(args.get("tabId") or "")
            url = _page(args.get("url"))
            pages = state.get("pages", [])
            matching = [p for p in pages if (target and p["tabId"] == target) or (url and p["url"] == url)]
            if not matching:
                warnings.append("The requested page is not confirmed visible; show it in the browser pane.")
            elif not any(p["interactive"] for p in matching):
                warnings.append("The person sees this page read-only; open it in their own browser before asking them to act.")
    prose = ((args or {}).get("message") or (args or {}).get("msg")) if short == "notify" else ""
    has_card = state.get("fresh") and state.get("visible") and any(_same_session(q["sessionId"], session_id) for q in state.get("questions", []))
    if question_tool and short != "ask_user" and (prose_question(prose) or not has_card and (
            _prose(root, session_id) or session_id and any(_same_session(session_id, sid) for sid in state.get("proseQuestions", [])))):
        warnings.append(PROSE_WARNING)
    if isinstance(value, dict) and value.get("status") == "pending" and value.get("questionId"):
        if not any(q["requestId"] == value["questionId"] for q in state.get("questions", [])):
            warnings.append("The question is saved, but its buttons are not confirmed visible yet.")
    if warnings:
        line += " " + " ".join(warnings)
    result = {"whatPersonSees": line, "uiVisibility": {
        "fresh": state["fresh"], "observedAt": state.get("observedAt"),
        "clientId": state.get("clientId"), "runtimeId": state.get("runtimeId"),
        "revision": state.get("revision"), "warnings": warnings}}
    check_feedback(result, state)
    return result


def check_feedback(result, state):
    """Executable manual invariant on every presentation receipt."""
    from .proofs_e_host import require
    line = result["whatPersonSees"]
    require(isinstance(line, str) and bool(line) and "\n" not in line and "\r" not in line,
            "ui.visibility.line", "Presentation feedback must be one plain line")
    require(result["uiVisibility"]["fresh"] == state["fresh"] and
            (state["fresh"] or "unknown" in line),
            "ui.visibility.freshness", "Missing renderer state cannot certify visibility")


def join(root, name, args, value, *, session_id=""):
    if not isinstance(value, dict):
        return value
    # A native protocol receipt is returned byte-for-byte as persisted. Its
    # presentation snapshot was joined before hashing; gateway action replays
    # use a separate, unhashed projection and are refreshed normally.
    if value.get("schema") == "fluxio.native_tool_receipt.v1" and value.get("receiptHash"):
        return value
    from .result_stamp import payload as stamped_payload
    return stamped_payload(root, name, args, {**value, **feedback(root, name, args, session_id=session_id, value=value)})


def invoke(root, name, args, action, *, session_id=""):
    """Refresh outside durable action receipts, including at-most-once replays."""
    depth = _DEPTH.get()
    token = _DEPTH.set(depth + 1)
    started = time.time()
    try:
        value = action()
    finally:
        _DEPTH.reset(token)
    if depth:
        return value
    # Let a changed renderer commit arrive, without inventing an acknowledgement
    # or waiting at all when no Neyvia window is open to draw it.
    if isinstance(value, dict) and not value.get("receiptHash") and (value.get("event") or value.get("events") or name.endswith("ask_user")) and observe(root)["fresh"]:
        deadline = time.monotonic() + .8
        while time.monotonic() < deadline:
            if observe(root).get("observedAt", 0) >= started:
                break
            time.sleep(.04)
    return join(root, name, args, value, session_id=session_id)


def join_mcp(root, name, args, result, *, session_id="", question_tool=True):
    """MCP gets a standalone plain line as well as structured feedback."""
    if not isinstance(result, dict) or "content" not in result:
        return result
    payload = result.get("structuredContent") or {}
    if not isinstance(payload, dict):
        payload = {}
    info = feedback(root, name, args, session_id=session_id, value=payload, question_tool=question_tool)
    previous = {payload.get("whatPersonSees"), result.get("whatPersonSees")}
    content = [row for row in result["content"] if not (row.get("type") == "text" and row.get("text") in previous)]
    immutable = payload.get("schema") == "fluxio.native_tool_receipt.v1" and payload.get("receiptHash")
    from .result_stamp import mcp as stamp_mcp
    return stamp_mcp(root, name, args, {**result, "content": [*content, {"type": "text", "text": info["whatPersonSees"]}],
            **info, "structuredContent": payload if immutable else {**payload, **info}}, session_id)


def join_rpc_error(root, request, response, *, session_id=""):
    if request.get("method") != "tools/call" or not isinstance(response, dict) or not isinstance(response.get("error"), dict):
        return response
    params = request.get("params") or {}
    info = feedback(root, str(params.get("name") or ""), params.get("arguments") or {}, session_id=session_id)
    error = response["error"]
    data = error.get("data") if isinstance(error.get("data"), dict) else {}
    message = str(error.get("message") or "")
    # A refusal passed on from an inner tool server already ends with that line and, after it, its stamp.
    for previous in (data.get("resultStamp"), data.get("whatPersonSees")):
        if previous and message.endswith("\n" + previous):
            message = message[:-(len(previous) + 1)]
    from .result_stamp import rpc_error as stamp_rpc_error
    return stamp_rpc_error(root, request, {**response, "error": {**error, "message": message + "\n" + info["whatPersonSees"],
                                  "data": {**data, **info}}}, session_id)


def native_prose_feedback(items):
    """An actual assistant message in SDK history, never the model's plan."""
    for item in reversed(items):
        if not isinstance(item, dict):
            continue
        if item.get("role") == "user":
            return ""
        if item.get("role") == "assistant":
            content = item.get("content") or ""
            text = content if isinstance(content, str) else "\n".join(p.get("text", "") for p in content if isinstance(p, dict))
            return PROSE_WARNING if prose_question(text) else ""
    return ""
