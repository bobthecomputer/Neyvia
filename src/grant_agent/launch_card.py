"""The start card: an agent proposes the sessions in its chat, the person adjusts them and starts them with one click.

The agent only writes the card (a ``launch`` node with what it suggests). Nothing starts from that. The click is the
owner's command, and it covers exactly the rows as they are shown then: no second card for folder or level. Full access
is not on this card, and a session on paid credits starts only with the paid box ticked.
"""
from __future__ import annotations

import hashlib
import json
from contextvars import ContextVar
from pathlib import Path

from . import overseer, plan_words

# What the owner said yes to by clicking: (brief, app, folder, mode, paid). Read by neyvia_helpers.start.
OWNER_OK: ContextVar[tuple | None] = ContextVar("neyvia_launch_owner_ok", default=None)
ACCESS = {"read-only": "Only read", "workspace": "Read and edit"}
MAX_SESSIONS = 12


def said_yes(brief: str, app: str, folder, mode: str) -> tuple | None:
    """The owner's click, when it was for exactly this start."""
    ok = OWNER_OK.get()
    return ok if ok and ok[:4] == (brief, app, str(folder or ""), mode) else None


def _rows(body: dict, folder: str) -> list[dict]:
    sessions = body.get("sessions")
    if not isinstance(sessions, list) or not 1 <= len(sessions) <= MAX_SESSIONS:
        raise ValueError(f"A start card holds 1 to {MAX_SESSIONS} sessions")
    rows = []
    for index, item in enumerate(sessions):
        if not isinstance(item, dict) or not str(item.get("brief") or "").strip():
            raise ValueError("Each session on the card needs a brief")
        app = str(item.get("app") or item.get("agent") or "claude-code")
        access = str(item.get("access") or item.get("permissionMode") or "read-only")
        if app not in plan_words.APPS:
            raise ValueError("app is claude-code, codex, opencode or neyvia")
        if access not in ACCESS:
            raise ValueError("A start card offers only reading or editing; full access is asked for on its own")
        brief = str(item["brief"]).strip()[:20000]
        rows.append({"n": index, "brief": brief, "app": app, "access": access,
                     "title": str(item.get("title") or "").strip()[:120] or brief.split("\n")[0][:60],
                     "why": str(item.get("why") or "").strip()[:200],
                     "model": str(item.get("model") or "") or None, "effort": str(item.get("effort") or "") or None,
                     "folder": str(item.get("folder") or "") or folder,
                     "include": item.get("include") is not False})
    return rows


def _key(parent: str, body: dict) -> str:
    """One card is one start: the same proposal in the same chat keeps what became of it."""
    sent = body.get("card") if isinstance(body.get("card"), list) else body.get("sessions")
    return "launch:" + hashlib.sha256(json.dumps([parent, body.get("goal"), sent], sort_keys=True, default=str).encode()).hexdigest()[:24]


def _context(backend, body: dict):
    from .connected_sessions.broker import broker_for
    from .connected_sessions.registry import parse_session_id
    from .neyvia_helpers import parent_folder
    from .ui_command_bus import bus_for, state_root
    parent = str(body.get("parent") or "")
    if not parse_session_id(parent):
        raise ValueError("A start card belongs to a chat")
    bus = bus_for(backend.root)
    broker = broker_for(state_root(Path(backend.root)), backend)
    return parent, broker, bus, parent_folder(broker, parent) or ""


def view(backend, body: dict) -> dict:
    parent, _broker, bus, folder = _context(backend, body)
    rows = _rows(body, folder)
    writers: list[dict] = []
    for row in rows:
        silent = bool(row["folder"]) and not overseer.probe(row["folder"])
        held = overseer.hold_for(bus.root, row["app"], row["folder"])
        row["price"] = plan_words.price_words(row["app"], row["model"])
        row["waits"] = held[1] if held else ""
        row["clash"] = ""
        if row["include"] and row["access"] == "workspace" and row["folder"] and not silent:
            other = next((one for one in writers if overseer._same_place(one["folder"], row["folder"])), None)
            if other:
                row["clash"] = (f"\u201c{other['title']}\u201d already edits this folder. Set one of them to Only read, "
                                "or ask the agent for a separate copy of the folder.")
            else:
                writers.append(row)
    return {"ok": True, "rows": rows, "plans": plan_words.plans(bus.root), "access": ACCESS,
            "started": bus.get(_key(parent, body))}


def start(backend, body: dict) -> dict:
    """Start the rows the owner left ticked. Only the owner's command reaches this (web_backend)."""
    from .chat_work import CALLER_CHAT
    from .neyvia_helpers import start as helper_start
    from .neyvia_workspace_tools import workspace_for
    parent, broker, bus, folder = _context(backend, body)
    key = _key(parent, body)
    if done := bus.get(key):
        return {"ok": True, "started": done, "already": True}
    rows = [row for row in _rows(body, folder) if row["include"]]
    if not rows:
        raise ValueError("Tick at least one session")
    paid = body.get("paidOk") is True
    costly = [row["title"] for row in rows if plan_words.price_words(row["app"], row["model"])["paid"]]
    if costly and not paid:
        return {"ok": False, "needsPaid": True, "error": "Tick the paid box first: " + ", ".join(costly) + " would cost money."}
    bus.put(key, {"rows": [], "starting": True})
    service = workspace_for(backend.root, backend)
    results = []
    token = CALLER_CHAT.set(parent)
    try:
        for row in rows:
            args = {"brief": row["brief"], "agent": row["app"], "title": row["title"], "permissionMode": row["access"],
                    "requestId": f"{key}-{row['n']}", **{name: row[name] for name in ("model", "effort", "folder") if row[name]}}
            place = str(service.safe_path(row["folder"])) if row["folder"] and overseer.probe(row["folder"]) else row["folder"]
            ok = OWNER_OK.set((row["brief"], row["app"], str(place or ""), row["access"], paid))
            try:
                answer = helper_start(service, args)
            except Exception as exc:  # noqa: BLE001 - one row that cannot start must not stop the others
                answer = {"ok": False, "error": str(exc)}
            finally:
                OWNER_OK.reset(ok)
            results.append({"n": row["n"], "title": row["title"], "ok": bool(answer.get("ok")),
                            "status": str(answer.get("status") or ""), "helperId": answer.get("helperId"),
                            "childId": answer.get("childId"),
                            "note": str(answer.get("why") or answer.get("holdReason") or answer.get("error") or answer.get("message") or "")[:400]})
    finally:
        CALLER_CHAT.reset(token)
        started = {"rows": results} if any(row["ok"] for row in results) else None
        bus.put(key, started)  # nothing started: the card can be tried again
    said = "; ".join(f"{row['title']}: {row['status'] or ('started' if row['ok'] else 'not started')}"
                     + (f" ({row['note']})" if row["note"] and not row["ok"] else "") for row in results)
    overseer._send(service, broker, parent,
                   f"[Overseer] The person checked the start card and pressed Start. {said}. "
                   "Do not start these again; use helper.wait or wait for the recap.", key)
    return {"ok": any(row["ok"] for row in results), "started": {"rows": results}}


def command(backend, body: dict) -> dict:
    """neyvia_launch_command: {op: "view"|"start", parent, goal, sessions, card?, paidOk?}."""
    op = str(body.get("op") or "view")
    if op == "view":
        return view(backend, body)
    if op == "start":
        return start(backend, body)
    raise ValueError("op is view or start")
