"""Whose phone messages end when a device is signed out.

A browser that connected for messages is written down with the sign-in, the account and the Tailscale device it had then
(delivery_receipt.record_web_push_subscription). When that device is signed out its subscription is marked before its
sign-in ends, so nothing is sent there any more. A sign-in that only ran out ends no messages.

Subscriptions from before this were written down without a sign-in. They go on while a device of the same kind is signed in
as the owner. When one is signed out that such a subscription may belong to, the subscription ends as well, and the notices
say how a phone that is still in use gets its messages back.
"""
from __future__ import annotations

import json
import logging
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Iterable

log = logging.getLogger("neyvia.accounts")

SIGNED_OUT = "signed-out"


def _kind(user_agent: object) -> str:
    from .neyvia_accounts import _describe_device

    return _describe_device(str(user_agent or ""))


def _belongs(row: dict, sign_in: dict) -> str:
    """Whether a subscription is of the device with this sign-in: "yes", "maybe" or "no"."""
    if row.get("sessionId") and row["sessionId"] == sign_in.get("id"):
        return "yes"
    if row.get("node") and sign_in.get("node"):
        return "yes" if row["node"] == sign_in["node"] else "no"
    if not row.get("userAgent"):
        return "no"  # a browser always says what it is; this one was written down by a program
    return "maybe" if _kind(row["userAgent"]) == _kind(sign_in.get("userAgent")) else "no"


def _record(root: Path | str, row: dict, status: str, **changed: str) -> None:
    from .delivery_receipt import record_web_push_subscription

    values = {name: str(row.get(name) or "") for name in ("sessionId", "account", "node")} | changed
    subscription = row.get("subscription") if isinstance(row.get("subscription"), dict) else {}
    record_web_push_subscription(root, subscription={"endpoint": row.get("endpoint"), **subscription}, status=status,
                                 user_agent=str(row.get("userAgent") or ""), phone_pc=str(row.get("phonePc") or ""),
                                 session_id=values["sessionId"], account=values["account"], node=values["node"])


def end_messages(root: Path | str, gone: Iterable[dict], *, staying: Iterable[dict] = (), everything: bool = False) -> int:
    """End the messages of the devices whose sign-ins end now (``gone``). ``everything``: of every device but the ones that
    stay signed in (``staying``), also when its sign-in had run out."""
    from .delivery_receipt import newest_web_push_rows

    gone, staying = list(gone), list(staying)
    ended = unsure = 0
    for row in newest_web_push_rows(root):
        if row.get("status") != "subscribed":
            continue
        stays = {_belongs(row, one) for one in staying}
        goes = {"yes"} if everything else {_belongs(row, one) for one in gone}
        its_own = bool(row.get("sessionId")) and any(row["sessionId"] == one.get("id") for one in gone)
        if not its_own and ("yes" in stays or goes <= {"no"}):
            continue
        if "yes" not in goes and "maybe" in stays:
            # The full name of the browser, with its versions, may still tell two devices of one kind apart.
            same = lambda rows: any(row.get("userAgent") and str(row["userAgent"])[:300] == one.get("userAgent") for one in rows)
            if same(staying) and not same(gone):
                continue
        _record(root, row, SIGNED_OUT)
        ended += 1
        unsure += "maybe" in stays
    if unsure:
        _say_so(root)
    return ended


def _say_so(root: Path | str) -> None:
    from .neyvia_notify import raise_attention

    try:
        raise_attention(root, "job", f"job:phone-messages:{int(time.time())}", "done", "Check your phone messages",
                        "You signed a device out. Neyvia couldn't tell for certain which device one phone message connection "
                        "belonged to, so it ended that connection too. On each phone you still use, open Neyvia once at "
                        "Settings, Notifications to go on getting messages.", phase="reminder")
    except (OSError, ValueError, sqlite3.Error):
        log.warning("The notice about ended phone messages could not be saved")


def record_for(backend: Any, handler: Any, payload: dict) -> dict[str, Any]:
    """A signed-in page connects this browser for messages, or ends that: written down with the sign-in the service saw,
    never with what the page says of it."""
    from .signed_out_devices import caller
    from .web_backend import CommandArguments, _as_payload

    payload = _as_payload(payload)
    session = backend.authenticated_session(handler) or {}
    device = caller(backend.root, handler)
    arguments = CommandArguments(payload)
    arguments.sign_in = {"session_id": str(session.get("sessionId") or ""), "account": str(session.get("username") or ""),
                         "node": device.node if device else ""}
    result = backend.dispatch("record_web_push_subscription_command", arguments)
    ids = {row["id"] for row in backend.web_auth_sessions.sessions()}
    if str(payload.get("status") or "subscribed") == "subscribed" and session.get("sessionId") not in ids:
        end_messages(backend.root, [{"id": session.get("sessionId")}])  # signed out while this was written down
    return result


def resume_messages(root: Path | str, node: str, session_id: str, account: str) -> None:
    """The owner's password was typed on this device again: what was ended there when it was signed out goes on."""
    from .delivery_receipt import newest_web_push_rows

    if node:
        for row in newest_web_push_rows(root):
            if row.get("status") == SIGNED_OUT and row.get("node") == node:
                _record(root, row, "subscribed", sessionId=session_id, account=account)


def move_messages(root: Path | str, earlier: str, session_id: str) -> None:
    """The same browser goes on with a new sign-in, after it changed the password."""
    from .delivery_receipt import newest_web_push_rows

    for row in newest_web_push_rows(root):
        if earlier and row.get("status") == "subscribed" and row.get("sessionId") == earlier:
            _record(root, row, "subscribed", sessionId=session_id)


def _sign_ins(root: Path) -> SimpleNamespace | None:
    """The owner's name, their live sign-ins and the ids of those from before a new password; None where nobody ever signed in."""
    from .web_backend import (ADMIN_CONFIG_RELATIVE_PATH, LEGACY_ADMIN_CONFIG_RELATIVE_PATH, FluxioWebBackend,
                              ensure_admin_config)

    if not (root / ".neyvia" / "web-auth-sessions.sqlite3").is_file() or not any(
            (root / path).is_file() for path in (ADMIN_CONFIG_RELATIVE_PATH, LEGACY_ADMIN_CONFIG_RELATIVE_PATH)):
        return None
    accounts = SimpleNamespace(root=root, admin_config=ensure_admin_config(root)[0])
    accounts.admin_users = FluxioWebBackend.admin_users.fget(accounts)
    store = FluxioWebBackend.web_auth_sessions.fget(accounts)
    owner = FluxioWebBackend.username.fget(accounts).casefold()
    return SimpleNamespace(owner=owner, outdated=store.outdated_ids(),
                           live=[row for row in store.sessions() if str(row["username"]).casefold() == owner])


def still_signed_in(root: Path | str, rows: list[dict]) -> list[dict]:
    """The subscriptions that may still get the owner's messages. Signing out marks a subscription itself (``end_messages``);
    this leaves out what ended another way, and the ones without a sign-in whose device isn't signed in."""
    if not rows:
        return rows
    try:
        now = _sign_ins(Path(root))
    except (OSError, ValueError, sqlite3.Error, json.JSONDecodeError):
        # The list of sign-ins can't be read just now. A subscription with a sign-in would carry the mark of a sign-out.
        return [row for row in rows if row.get("sessionId")]
    if now is None:
        return rows
    kinds = {_kind(row["userAgent"]) for row in now.live}

    def goes_on(row: dict) -> bool:
        if row.get("account") and str(row["account"]).casefold() != now.owner:
            return False
        if row.get("sessionId"):  # a sign-in that only ran out ends nothing, whether its row is still saved or not
            return row["sessionId"] not in now.outdated
        return not row.get("userAgent") or _kind(row["userAgent"]) in kinds

    return [row for row in rows if goes_on(row)]
