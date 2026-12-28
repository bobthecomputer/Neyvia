"""Whose full access a turn has: the chat's own, or only the one Danger mode gives while it is on.

A run keeps this beside its ``permissionMode`` (what the turn was started with):

- ``accessFrom``: "danger" when the full access came from Danger mode, else "chat". Runs from before this was written down
  have none of these fields.
- ``chatAccess``: the access of the chat itself, "" when nothing was chosen. The next message goes back to it.
- ``dangerSince``: when the Danger mode that gave it was switched on. Off and on again is another one.
- ``accessBefore``: what Codex had for the chat before it (Codex keeps what a turn is given for the turns after it).

Danger mode off therefore needs no search through old chats: whatever starts next reads the marks again.
"""
from __future__ import annotations

import time
from typing import Any

FILLED = "danger-mode"  # the row in the list of accesses that means "only because Danger mode is on"
ROW = {"id": FILLED, "label": "Full access while Danger mode is on",
       "description": "Full access for as long as Danger mode is on. Once it is off, the chat has its own access again."}
ROW_STAYS_SECONDS = 14 * 86400  # a window or phone that slept since Danger mode was on still sends what it showed then


def record(root) -> dict[str, Any]:
    """The switch as it is saved; {} when it was never used. One that cannot be read is off."""
    from .owner_trust import owner_record
    try:
        found = owner_record(root, "danger")
    except Exception:  # noqa: BLE001 - as owner_trust.danger_on
        return {"enabled": False}
    return found if isinstance(found, dict) else {}


def on(root) -> bool:
    from . import owner_trust
    return owner_trust.danger_on(root)


def lately(root) -> bool:
    """On now, or on not long ago."""
    changed = record(root).get("changedAt")
    return on(root) or isinstance(changed, (int, float)) and time.time() - changed < ROW_STAYS_SECONDS


def _full(mode: Any) -> bool:
    from .connected_sessions.broker import _access_name
    from .connected_sessions.program_rights import rank
    return bool(mode) and rank(_access_name(mode)) >= 2


def allowed(root, app: str) -> bool:
    """On, and the person did not limit this agent to less."""
    if not on(root):
        return False
    from .neyvia_runtime import RANKS
    from .ui_command_bus import bus_for
    policy = (bus_for(root).get("runtime.policies", {}) or {}).get(app) or {}
    return not policy or RANKS.get(str(policy.get("permissionCeiling")), -1) >= RANKS["full-access"]


def given(run: dict[str, Any] | None) -> bool:
    """Whether this turn has its full access from Danger mode."""
    return (run or {}).get("accessFrom") == "danger"


def chat_mode(run: dict[str, Any] | None) -> str | None:
    """The chat's own access after this turn; None when it never got one. A chat whose plan got a yes has left Plan."""
    from .connected_sessions.runs import mode_kept
    run = run or {}
    return (run.get("chatAccess") if given(run) else mode_kept(run)) or None


def over(root, run: dict[str, Any] | None) -> bool:
    """Whether the Danger mode this turn has its full access from is off by now."""
    return given(run) and (not on(root) or record(root).get("changedAt") != run.get("dangerSince"))


def after(app: Any, run: dict[str, Any] | None) -> str | None:
    """The access that takes the place of an ended full access: the chat's own, else the agent's usual one. Codex is told
    which one that is, because it would go on with full access. None: the agent starts with its own settings."""
    run = run or {}
    if own := chat_mode({**run, "accessFrom": "danger"}):
        return own
    if app == "codex":
        return run.get("accessBefore") or ("ask" if run.get("sessionId") else None)
    return None if app == "claude-code" else "read-only"


def mode_now(root, run: dict[str, Any] | None) -> str | None:
    """What a turn may do now. Its agent may still work with what it was started with; Neyvia's own part goes by this."""
    run = run or {}
    if not over(root, run):
        return run.get("permissionMode")
    return after(run.get("app"), run) or ("default" if run.get("app") == "claude-code" else "read-only")


def marks(options: Any) -> dict[str, Any]:
    """The fields of a run, or of its saved start, for the options of its turn."""
    if options.access_from != "danger":
        return {"accessFrom": "chat"}
    return {"accessFrom": "danger", "chatAccess": options.chat_access or "", "dangerSince": options.danger_since}


def kept_marks(run: dict[str, Any]) -> dict[str, Any]:
    """The same fields copied from another run, for a turn that goes on with its access."""
    return {key: run[key] for key in ("accessFrom", "chatAccess", "dangerSince", "accessBefore") if key in run}


def told(root, options: Any, own: str | None) -> Any:
    """``options`` that say whether their full access is the chat's own (``own``) or Danger mode's. Full access that is sent
    while Danger mode is on counts as the chat's own only when the chat had it already or the person picked it: the
    windows fill it in for every message then."""
    from dataclasses import replace
    if not _full(options.permission_mode) or _full(own) or options.access_from == "person" or not on(root):
        return replace(options, access_from=None, chat_access=None, danger_since=None)
    return replace(options, access_from="danger", chat_access=own or options.chat_access or "", danger_since=record(root).get("changedAt"))


def same_settings(broker, run: dict[str, Any]) -> dict[str, Any]:
    """ConnectedBroker.same_settings, for a caller whose broker may be a plain stand-in."""
    known = getattr(broker, "same_settings", None)
    if callable(known):
        return known(run)
    settings = {**(run or {}), "permissionMode": chat_mode(run)}
    return {key: settings[key] for key in ("model", "effort", "permissionMode") if settings.get(key)}


def lent(root, run: dict[str, Any] | None) -> dict[str, Any] | None:
    """What work that is set for later keeps beside a full access it takes from this turn, when that is Danger mode's:
    {"since": which Danger mode, "own": the chat's own level}. None when the access is the chat's own."""
    if not on(root) or not given(run):
        return None
    from .connected_binding import normalize_mode
    return {"since": run.get("dangerSince"), "own": normalize_mode(chat_mode(run)) or "read-only"}


def still(root, mode: Any, marker: dict[str, Any] | None) -> Any:
    """``mode`` as it was kept with ``lent``, or the chat's own level once that Danger mode is over."""
    if not marker or not _full(mode) or on(root) and record(root).get("changedAt") == marker.get("since"):
        return mode
    return marker.get("own") or "read-only"


def unsure_since(root) -> float | None:
    """Until when a full access without a mark may have come from Danger mode; None when it never can have. Only the last
    switch was saved then, so while it is on (or was, when this version took over) that is every one of them."""
    saved = record(root)
    earlier = saved.get("unmarked", saved)
    if not isinstance(earlier, dict) or "enabled" not in earlier:
        return None
    changed = earlier.get("changedAt")
    return float("inf") if earlier["enabled"] is True or not isinstance(changed, (int, float)) else float(changed)


def next_record(before: dict[str, Any], enabled: bool) -> dict[str, Any]:
    """What is saved when the switch is set. The state this version found first stays readable (``unsure_since``), and
    switching on what is on already is no new Danger mode."""
    changed = before.get("changedAt") if before.get("enabled") is True and enabled else None
    return {"enabled": enabled, "changedAt": changed or time.time(),
            "unmarked": before["unmarked"] if "unmarked" in before else {key: before[key] for key in ("enabled", "changedAt") if key in before}}


def settled(root, run: dict[str, Any] | None, earlier) -> dict[str, Any] | None:
    """``run`` with the marks it would have today. Only a full access from before the marks is looked at: when Danger mode
    may have given it, the chat's own access is the last other one it had. ``earlier()``: the chat's runs, newest last."""
    if not run or "accessFrom" in run or run.get("toolScope") or not _full(run.get("permissionMode")):
        return run
    until = unsure_since(root)
    if until is None:
        return run
    from .connected_sessions.broker import _epoch
    began, own = run, ""
    rows = [row for row in earlier() if row.get("kind") != "compact" and not row.get("toolScope")]
    ids = [row.get("runId") for row in rows]
    if run.get("runId") in ids and "accessFrom" in (kept := rows[ids.index(run["runId"])]):
        return {**run, **kept_marks(kept)}  # ``run`` is the public form, which leaves out that an access is the chat's own
    for row in reversed(rows[:ids.index(run.get("runId"))] if run.get("runId") in ids else rows):
        if given(row) or not _full(row.get("permissionMode")):
            own = chat_mode(row) or ""
            break
        began = row
    if (_epoch(began.get("startedAt")) or 0) > until:
        return run  # full access that began after Danger mode was off is the person's own
    changed = record(root).get("changedAt")
    same = on(root) and isinstance(changed, (int, float)) and (_epoch(run.get("startedAt")) or 0) >= changed
    return {**run, "accessFrom": "danger", "chatAccess": own, "dangerSince": changed if same else None, "unmarked": True}


def label(app: str, mode: str | None) -> str:
    """An access in the words of the picker."""
    from .connected_sessions.program_rights import rank
    from .connected_sessions.registry import APP_LABELS
    if not mode:
        return f"what is set in {APP_LABELS.get(app, app)}"
    if app == "codex":
        from .connected_sessions.codex_items import PERMISSION_ALIASES, PERMISSION_MODES
        named = PERMISSION_MODES.get(PERMISSION_ALIASES.get(mode, mode), {}).get("label")
    elif app == "claude-code":
        from .connected_sessions.claude import _MODE_LABELS
        named = _MODE_LABELS.get({"default": "manual"}.get(mode, mode), ("",))[0]
    else:
        named = None
    if not named:
        from .connected_sessions.neyvia_options import permission_mode_rows
        named = permission_mode_rows()[min(rank(mode), 2)]["label"]
    return f"\u201c{named}\u201d"
