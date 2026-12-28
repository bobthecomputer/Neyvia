"""A program that has the person's sign-in, such as an agent's own script, gives no chat more rights than it has.

``ConnectedBroker._start`` asks here for every run a program's request starts, whichever command it came by, so a new
command needs no line of its own. api.py marks the request and asks earlier where a command makes something first. A
chat only reads unless the person said otherwise: the question is the one the tool session.new asks, with the same
standing answer.
"""
from __future__ import annotations

import os
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from .registry import ConnectedError

# The most this request may do without another question; None for the person's own window and for Neyvia's own work.
_MAY: ContextVar[int | None] = ContextVar("connected_program_may", default=None)


def rank(mode: Any) -> int:
    """0 only reads, 1 changes files, 2 does everything. A name nobody knows counts as everything."""
    from ..neyvia_runtime import RANKS
    mode = str(mode or "").strip()
    return RANKS.get(mode, 1 if mode == "default" else 2) if mode else 0


@contextmanager
def asked_by_program(program: bool, may: int = 0):
    """What runs inside was asked by a program, which may start work of rank ``may``, or by the person."""
    token = _MAY.set(may if program else None)
    try:
        yield
    finally:
        _MAY.reset(token)


def own_mode(run: dict[str, Any] | None) -> str | None:
    """The access of the chat itself after this turn: the mode it ran with, or the one from before when that was only Danger
    mode's full access. None when it had none of its own, as a look-only turn."""
    from ..danger_access import chat_mode
    run = run or {}
    return None if run.get("toolScope") else chat_mode(run)


def own_rank(run: dict[str, Any] | None) -> int:
    """What a chat may do by its last turn. Here a name nobody knows counts as nothing, and a yes to a plan as the Plan the
    turn began in: it named no wider access."""
    from ..neyvia_runtime import RANKS
    mode = str(own_mode({**(run or {}), "planApproved": None}) or "")
    return RANKS.get(mode, 1 if mode == "default" else 0)


MODE_NAMES = ("permissionMode", "permission_mode")


def merged(earlier: dict[str, Any] | None, newer: dict[str, Any] | None) -> dict[str, Any]:
    """``newer`` options over the ``earlier`` ones of the same chat, with one spelling of the access. A newer choice wins
    however either side spells it; without one the earlier choice stays, so leaving it out never widens anything."""
    def mode(options: dict[str, Any]) -> str | None:
        named = [value.strip() for name in MODE_NAMES if isinstance(value := options.get(name), str) and value.strip()]
        return min(named, key=rank, default=None)

    earlier, newer = earlier or {}, newer or {}
    rest = {key: value for key, value in {**earlier, **newer}.items() if key not in MODE_NAMES}
    chosen = mode(newer) or mode(earlier)
    if mode(newer) and "accessFrom" not in newer:  # whose access the earlier one was says nothing about the new one
        rest = {key: value for key, value in rest.items() if key not in ("accessFrom", "chatAccess", "dangerSince")}
    return {**rest, "permissionMode": chosen} if chosen else rest


def may_say(access_from: str | None, chat_access: str | None) -> tuple[str | None, str | None]:
    """What a request says about whose access it names. A program does not speak for the person's pick, nor for a wider
    access of the chat than it may start itself."""
    may = _MAY.get()
    if may is None:
        return access_from, chat_access
    return None if access_from == "person" else access_from, None if rank(chat_access) > may else chat_access


@contextmanager
def continuing(run: dict[str, Any] | None):
    """A chat that never got a session starts again: what it was started with is its own."""
    may = _MAY.get()
    with asked_by_program(may is not None, max(may or 0, own_rank(run))):
        yield


def ask(root: Path, backend: Any, mode: str, folder: Any, message: Any, chat: str = "") -> int:
    """The rank ``mode`` has, once the person allowed it for chats in ``folder``; refuses until then."""
    from ..neyvia_workspace_tools import workspace_for
    wanted = rank(mode)
    named = {1: "workspace", 2: "full-access"}[wanted]
    details = {"permissionMode": mode, "prompt": str(message or "")[:2000]}
    if folder:
        from .. import folder_rights
        place = str(folder_rights.spelled(folder))
        asked = folder_rights.ask(workspace_for(root, backend), folder, named, details)
    else:
        place = chat
        asked = workspace_for(root, backend).require_approval(
            "session:" + os.path.normcase(place) + ":" + named, f"Approve {named} chats in {place}", {**details, "folder": place})
    if asked is None:
        return wanted
    if asked["status"] == "denied":
        raise ConnectedError("person_declined", f"The person said no to {named} chats in {place}. Send it without "
                             "permissionMode, or ask them.", 403)
    raise ConnectedError("approval_required", f"The person has to allow {named} chats in {place} first. Neyvia asked them; "
                         "send this again once they said yes, or send it without permissionMode.", 403, approvalId=asked["approvalId"])


def check(broker: Any, session_id: str | None, options: Any, folder: Any, message: Any) -> None:
    """Stop a run that a program starts with more rights than its chat has."""
    from .runs import mode_kept
    may, wanted = _MAY.get(), rank(options.permission_mode)
    if may is None or wanted <= may or options.tool_scope:  # a look-only turn is held to reading by its tools
        return
    if session_id:
        own = broker._own_turn(session_id)
        if wanted <= own_rank(own) or options.permission_mode == mode_kept(own):  # what a message without a choice runs with (_kept_mode)
            return
    elif options.fork_from and (wanted <= own_rank(kept := broker._own_turn(options.fork_from)) or options.permission_mode == mode_kept(kept)):
        # A branch goes on with the rights of its chat, in the folder that chat has them for.
        own = broker.session_cwd(options.fork_from)
        if own and folder and Path(own).resolve() == Path(folder).resolve():
            return
    ask(broker.root, broker.registry._backend, options.permission_mode, folder, message, session_id or "")
