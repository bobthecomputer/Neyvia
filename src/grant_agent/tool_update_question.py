"""Settings > Updates > "Ask me first": look for newer agent programs, ask one question, install only after a yes.

An hourly round looks as usual (runtime_auto_update.update_tools_when_due). While this setting is on, each installer asks
``must_wait`` right before it would change something: it notes what it found and leaves it alone. At the end the round
puts one question in the bell for everything it found. A yes covers those programs until each was updated once; a no is
kept for those versions, and only a newer one is asked about.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from .runtime_updates import compare_version_tokens

KEY = "tool-update:"
WAITING = {"status": "planned", "reason": "waiting_for_your_yes"}
_QUESTION, _ANSWERS = "tool.update.question", "tool.update.answers"
_NAMES = {"claude-code": "Claude Code", "codex": "Codex", "opencode": "OpenCode", "gemini": "Gemini CLI", "openclaw": "OpenClaw",
          "kimi-code": "Kimi Code", "kimi": "Kimi Code", "pi": "Pi", "deepseek-harness": "DeepSeek", "dsh": "DeepSeek",
          "hermes": "Hermes", "github": "GitHub CLI", "gptme": "gptme"}
_round: ContextVar[dict[str, Any] | None] = ContextVar("neyvia_tool_update_round", default=None)
answered = threading.Event()  # an answer came: the updater need not sleep until its next hour


def looking() -> bool:
    """Whether this round may look for updates although nothing may be installed without a yes."""
    return _round.get() is not None


def _service(root: Path):
    from .neyvia_workspace_tools import workspace_for
    return workspace_for(root)


def _number(version: Any) -> str:
    found = re.search(r"\d+(?:\.\d+)+\S*", str(version or ""))
    return found[0].rstrip(",;)") if found else str(version or "").strip()


def must_wait(name: str, place: Any, before: Any, after: Any) -> bool:
    """Whether this program has to wait for the person. ``place`` tells two copies of one program apart."""
    current = _round.get()
    if current is None:
        return False
    before, after = _number(before), _number(after)
    key = f"{name} in {place}"
    current["found"][key] = {"id": name, "name": _NAMES.get(name, name), "before": before, "after": after}
    yes = (current["answers"].get(key) or {}).get("yes")
    if yes and before != after and compare_version_tokens(before, yes) >= 0:
        current["answers"].pop(key)  # what it was given for is installed, by Neyvia or by the person: this one is new
        yes = None
    if yes is None:
        return True
    current["going"].add(key)
    return False


def _take_answer(service) -> str:
    """Move an answer to the open question over to the programs it was about."""
    asked = service.bus.get(_QUESTION) or {}
    if not asked:
        return ""
    bus = service.owner_bus()
    request = bus.get("approval:" + str(asked.get("approvalId"))) or {}
    decision = request.get("decision")
    if decision not in {"approve", "decline"}:
        return ""
    word = "yes" if decision == "approve" else "no"
    service.bus.put(_ANSWERS, {**(service.bus.get(_ANSWERS) or {}),
                               **{key: {word: tool["after"], "new": True} for key, tool in asked["tools"].items()}})
    for kind in ("grant:", "denied:"):  # it was about these versions, not a standing answer
        bus.put(kind + request["key"], False)
    service.bus.put(_QUESTION, None)
    return word


def _withdraw(service) -> None:
    asked = service.bus.get(_QUESTION) or {}
    if asked:
        request = service.owner_bus().get("approval:" + str(asked.get("approvalId"))) or {}
        if request and not request.get("resolvedAt"):
            service.resolve_approval(asked["approvalId"], request, "replaced")
        service.bus.put(_QUESTION, None)


def withdraw(root: Path) -> None:
    """The setting no longer asks: an open question and earlier answers no longer count."""
    from .ui_command_bus import bus_for
    bus = bus_for(root)
    if bus.get(_QUESTION) or bus.get(_ANSWERS):
        service = _service(root)
        _withdraw(service)
        service.bus.put(_ANSWERS, None)


def new_yes(root: Path) -> bool:
    """Whether a yes came in that no round has acted on yet; that round then need not wait for its hour."""
    service = _service(root)
    _take_answer(service)
    return any("yes" in answer and answer.get("new") for answer in (service.bus.get(_ANSWERS) or {}).values())


@contextmanager
def asking_round(root: Path):
    """One round that looks and asks. The caller puts what each installer said in ``rows``."""
    service = _service(root)
    _take_answer(service)
    current = {"found": {}, "going": set(), "answers": dict(service.bus.get(_ANSWERS) or {}), "rows": []}
    token = _round.set(current)
    try:
        yield current
    finally:
        _round.reset(token)
    _finish(service, current)


def _finish(service, current) -> None:
    found, going, states = current["found"], current["going"], {}
    for row in current["rows"]:
        states.setdefault(row.get("runtimeId"), set()).add(row.get("status"))
    answers = {key: {word: version for word, version in answer.items() if word != "new"} for key, answer in current["answers"].items()}
    for key in going:
        ended = states.get(found[key]["id"], set())
        if "updated" in ended and not ended & {"deferred", "failed"}:
            answers.pop(key)  # done once; the next version is a new question
        elif ended == {"skipped"}:
            answers[key] = {"no": found[key]["after"]}  # its own installer has nothing newer yet: not the same question every hour
    # A place that could not be asked just now says nothing about what it would have found.
    whole = not any(row.get("status") in {"failed", "blocked"} or row.get("reason") == "latest_version_unknown" for row in current["rows"])
    left = {key: answer for key, answer in answers.items() if key in found or not whole}
    if left != (service.bus.get(_ANSWERS) or {}):
        service.bus.put(_ANSWERS, left)
    earlier = (service.bus.get(_QUESTION) or {}).get("tools") or {}
    tools = {} if whole else dict(earlier)
    for key, tool in found.items():
        refused = (left.get(key) or {}).get("no")
        if key in going or refused is not None and (refused == tool["after"] or compare_version_tokens(tool["after"], refused) <= 0):
            tools.pop(key, None)
        else:
            tools[key] = tool
    if tools == earlier and tools:
        return
    if word := _take_answer(service):  # answered while this round was looking: it counts, and the next round acts on it
        if word == "yes":
            answered.set()
        return
    _withdraw(service)
    if tools:
        _ask(service, tools)


def _ask(service, tools: dict[str, dict[str, str]]) -> None:
    changes = list(dict.fromkeys(
        f"{tool['name']} {tool['before']} to a newer version" if not tool["after"] else
        f"{tool['name']} {tool['before']} to {tool['after']}" if tool["before"] != tool["after"] else
        f"{tool['name']} {tool['after']} again, because it does not start" for tool in tools.values()))
    names = list(dict.fromkeys(tool["name"] for tool in tools.values()))
    many = len(names) > 1
    title = f"Update {names[0]}?" if not many else f"Update {', '.join(names[:-1])} and {names[-1]}?" if len(names) < 4 else f"Update {len(names)} agent programs?"
    digest = hashlib.sha256(json.dumps(tools, sort_keys=True).encode()).hexdigest()[:32]
    answer = service.require_approval(
        KEY + digest, f"Approve: Neyvia installs the newest version once nothing is using {'them' if many else 'it'}. "
        f"Decline: {'these versions are' if many else 'this version is'} left alone. {', '.join(changes)}.", {"tools": sorted(names)}, always_ask=True, title=title)
    if answer is None:  # answered on a card that was still on screen
        service.bus.put(_ANSWERS, {**(service.bus.get(_ANSWERS) or {}), **{key: {"yes": tool["after"], "new": True} for key, tool in tools.items()}})
        answered.set()
    elif answer.get("approvalId"):
        service.bus.put(_QUESTION, {"approvalId": answer["approvalId"], "tools": tools})
