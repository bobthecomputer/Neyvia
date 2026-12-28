"""Finished-turn entry for quote-backed, same-provider capture, away from replies.

One user correction is enough; capture receipts deduplicate messages durably.
Legacy briefs/rules remain readable, but this hook no longer sends every chat
to Haiku or refreshes aggregate maps from agent prose.
Off: NEYVIA_MEMORY_CAPTURE=0, NEYVIA_LEARNING=0, NEYVIA_LEARN_AFTER_RUN=0.
"""

from __future__ import annotations

import os
import re
from typing import Any

from . import learned_rules

SWITCH = "NEYVIA_LEARN_AFTER_RUN"
def enabled() -> bool:
    return learned_rules.enabled() and os.environ.get(SWITCH, "1") != "0"


def _clean(text: str) -> str:
    from .memory_recall import visible_chat_text
    text = visible_chat_text(str(text or ""))
    text = re.sub(r"<neyvia-(turn|said)>.*?</neyvia-\1>", "", text, flags=re.S)  # the host's reading of the turn is not the person's words
    from .view_marks import person_words
    return person_words(re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S)).strip()  # a page they marked is quoted there too


def chat_from_runs(chat: str, runs: list[dict[str, Any]], answer: str = "") -> dict[str, Any]:
    """The chat as person turns from its run records, with the last answer of the agent when there is one."""
    turns = []
    for run in runs:
        text = _clean(run.get("taskText"))
        if text:
            turns.append({"who": "person", "at": str(run.get("startedAt") or ""), "text": text[:6000]})
    if answer and turns:
        turns.append({"who": "agent", "at": turns[-1]["at"], "text": str(answer)[:2000]})
    return {"chat": chat, "turns": turns}


def after_run(context, chat: str, runs: list[dict[str, Any]], answer: str = "", *, wait: bool = False, backend=None) -> str:
    """Queue user-only, original-provider capture. One-message corrections are eligible."""
    if not enabled():
        return "off"
    from .memory_capture import schedule
    return schedule(context, chat, runs, backend=backend, wait=wait)


def learn(context, record: dict[str, Any]) -> dict[str, Any]:
    """Compatibility entry refuses chats lacking original provider/run evidence."""
    from .memory_capture import capture
    if not record.get('runs'):
        return {'skipped': 'original provider metadata required'}
    return capture(context, str(record.get('chat') or ''), record['runs'])
