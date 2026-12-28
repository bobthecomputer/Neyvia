"""Deliver the native SDK's steer inbox at model boundaries without replaying tools."""
from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

# 17 Nov: Opus and GPT answered a question sent mid-step at once; DeepSeek put it on its task list and answered only
# when its turn was over. A bare user message in the middle of a turn read, to DeepSeek, as one more ask for the checklist the intent
# rules require ("treat questions as asks"), so the answer waited behind every pending step. Claude Code frames a
# message sent mid-turn ("The user sent the following message: ... address this message and continue"); the native
# SDK does the same, so any model on this route answers at the next step and then carries on.
MIDTURN_BEFORE = "The person sent this message while you were working (they are watching the chat):"
MIDTURN_AFTER = (
    "Answer it now, at this step. If it asks a question or wants to know something, reply with "
    "neyvia_mid_report(text) before any other tool call, then go straight back to the work you were doing. "
    "This answer does not wait behind your checklist or the current step; add a checklist item only when the "
    "message asks for new work. If it changes the task or tells you to stop, follow it. Give a final answer only "
    "when the whole task is done.")
RESUME_AFTER_ANSWER = (
    "Your reply above answered the person's message sent while you were working, and they can see it. If that "
    "message told you to stop or to change course, follow it. Otherwise continue the unfinished work now, starting "
    "with: {steps}. Use neyvia_mid_report for notes and give a final answer only when the task is done.")


def midturn_content(parts):
    """The model input for one steered message: the person's own parts, framed as a mid-turn message to answer
    now. The chat shows the person's words alone (the inbox keeps them unframed)."""
    return [{"type": "input_text", "text": MIDTURN_BEFORE}, *parts, {"type": "input_text", "text": MIDTURN_AFTER}]


class SDKSteering:
    def __init__(self, session, emit=None):
        self.session, self.emit = session, emit
        self.inbox = Path(os.environ["NEYVIA_STEER_INBOX"])
        self.ack = Path(os.environ["NEYVIA_STEER_ACK"])
        self.pending = []
        self.injected = []
        self.round_pending = []
        self.seen = set()
        self.offset = 0
        self.reader = None
        self.closed = False
        # Steered messages the model took in this round and in the turn, and how many resume rounds followed a
        # final answer to one (at most one per message taken, so a message that said "stop" can never loop).
        self.taken_this_round = 0
        self.taken_total = 0
        self.resumed = 0

    @classmethod
    def from_environment(cls, session, emit=None):
        if os.environ.get("NEYVIA_STEER_INBOX") and os.environ.get("NEYVIA_STEER_ACK"):
            return cls(session, emit)
        return None

    def acknowledge(self, **row):
        self.ack.parent.mkdir(parents=True, exist_ok=True)
        with self.ack.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({**row, "at": time.time()}) + "\n")

    def poll(self):
        try:
            with self.inbox.open("rb") as handle:
                handle.seek(self.offset)
                while line := handle.readline():
                    if not line.endswith(b"\n"):
                        break  # Another process is still appending this record.
                    self.offset = handle.tell()
                    try:
                        row = json.loads(line)
                    except (ValueError, UnicodeError):
                        continue
                    if not isinstance(row, dict):
                        continue
                    identity = str(row.get("id") or "")
                    if not identity or identity in self.seen:
                        continue
                    self.seen.add(identity)
                    try:
                        from .connected_sessions.codex import _build_input
                        parts = _build_input(str(row.get("text") or ""), row.get("images") or [])
                        if not parts:
                            raise ValueError("Write a message or attach an image.")
                        content = [{"type": "input_text", "text": part["text"]} if part["type"] == "text"
                                   else {"type": "input_image", "image_url": part["url"], "detail": "auto"}
                                   for part in parts]
                        self.pending.append((identity, {"role": "user", "content": midturn_content(content)}))
                        # This acknowledges runtime admission, not provider execution.
                        self.acknowledge(id=identity, ok=True, delivery="queued")
                    except Exception as exc:
                        self.acknowledge(id=identity, ok=False, error=str(exc)[:300])
        except FileNotFoundError:
            pass

    async def watch(self):
        while True:
            self.poll()
            await asyncio.sleep(0.1)

    async def prepare(self, items):
        if self.reader is None and not self.closed:
            # The first SDK input is persisted immediately after this filter.
            # Start admitting steering only after preparing that initial request.
            self.reader = asyncio.create_task(self.watch())
            self.acknowledge(ready=True, delivery="next_model_step")
        else:
            self.poll()
        waiting, self.pending = self.pending, []
        if waiting:
            try:
                await self.session.add_items([item for _, item in waiting])
            except BaseException:
                self.pending = waiting + self.pending
                raise
            for identity, item in waiting:
                self.injected.append((len(items), item))
                self.acknowledge(id=identity, ok=True, delivery="accepted")
            self.taken_this_round += len(waiting)
            self.taken_total += len(waiting)
            if self.emit:
                self.emit({"kind": "runtime.progress", "message": "Applying your steering to the next model step",
                           "data": {"eventType": "turn.steer_applied", "count": len(waiting)}})
        for identity, _ in self.round_pending:
            self.acknowledge(id=identity, ok=True, delivery="accepted")
        self.taken_this_round += len(self.round_pending)
        self.taken_total += len(self.round_pending)
        self.round_pending.clear()
        # The SDK copies model inputs; retain corrections at their original
        # boundary on subsequent calls, before later tool calls and outputs.
        combined = list(items)
        for index, item in reversed(self.injected):
            combined.insert(index, item)
        return combined

    def begin_round(self):
        # Corrections from the previous round are now in the durable SDK session.
        self.injected.clear()
        self.taken_this_round = 0

    def resume_after_answer(self, final_answer, open_steps):
        """The round that took a mid-turn message ended on a final answer (the model answered the question as its
        last word) while checklist steps are still open: one more round carries on with them, as Opus and GPT do.
        Never more than one resume per message taken, so a message that said "stop" cannot loop."""
        if not (final_answer and self.taken_this_round) or self.resumed >= self.taken_total:
            return None
        open_steps = open_steps() if callable(open_steps) else open_steps
        if not open_steps:
            return None
        self.resumed += 1
        if self.emit:
            self.emit({"kind": "runtime.progress", "message": "Answered your message; continuing the work",
                       "data": {"eventType": "turn.steer_resumed", "openSteps": len(open_steps)}})
        return RESUME_AFTER_ANSWER.format(steps="; ".join(str(step) for step in open_steps[:3]))

    def continuation(self):
        self.poll()
        if self.pending:
            self.round_pending, self.pending = self.pending, []
            # A steer during a final generation must get a subsequent model
            # request in this same turn. The SDK persists this round's new input.
            return [item for _, item in self.round_pending]
        return None

    def finish_round(self):
        continuation = self.continuation()
        if continuation:
            return continuation
        self.closed = True
        self.acknowledge(closed=True)
        return None

    async def close(self):
        self.closed = True
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        self.acknowledge(closed=True)
