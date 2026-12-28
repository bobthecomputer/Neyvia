"""Keep authored instructions intact across SDK tool rounds and session replay."""
from __future__ import annotations

import hashlib
import re
from dataclasses import replace
from .context_window import bounded_history
from .chat_context import normalize_replay_context, whole_text


SEPARATOR = chr(10) * 2


def place_packets(items, sections):
    """Per-call packets at the end of the request: appended to the newest tool output when a tool round is being
    answered, otherwise as one user item just before the trailing user request. Everything in front stays the same
    bytes as the previous request (a cacheable prefix); the durable session is never touched."""
    text = SEPARATOR.join(section.strip() for section in sections if section and section.strip())
    if not text or not isinstance(items, list):
        return items
    items = list(items)
    last = items[-1] if items else None
    if isinstance(last, dict) and last.get("type") == "function_call_output" and isinstance(last.get("output"), str):
        items[-1] = {**last, "output": last["output"] + SEPARATOR + text}
        return items
    at = len(items)
    while at > 0 and isinstance(items[at - 1], dict) and items[at - 1].get("role") == "user":
        at -= 1
    items.insert(at, {"role": "user", "content": text})
    return items


class PromptContractError(RuntimeError):
    """A safe, content-free diagnostic for a blocked model request."""


class StuckOnOneCall(RuntimeError):
    """The model repeated one failing call: the turn ends before the next request and the person decides."""


class SameFailure:
    """One turn's calls that fail again and again in the same way. After three the model is told, with its next request; after
    six the turn ends, because every further try is a paid request that changes nothing. Any step not taken before in this
    turn that works starts the count again: working, checking and working again is no loop."""
    TOLD, ENDED = 3, 6

    def __init__(self):
        self._failed, self._worked, self._asked = {}, set(), False
        self.name, self.count, self.said = "", 0, ""

    def saw(self, name, arguments, error):
        call = (str(name), str(arguments))
        if self._asked:  # the first step after a request; several can run at once, and the one that failed most often counts
            self._asked, self.name, self.count = False, "", 0
        if not error:
            if call not in self._worked:
                self._worked.add(call)
                self._failed.clear()
                self.name, self.count = "", 0
            return
        said = " ".join((str(error.get("message") or error) if isinstance(error, dict) else str(error)).split())
        # The same failure when only numbers and ids differ.
        key = (*call, re.sub(r"\b[a-z]*-?[0-9a-f]*\d[0-9a-f-]*\b", "#", said.lower()))
        self._failed[key] = self._failed.get(key, 0) + 1
        if self._failed[key] >= self.count:
            self.name, self.count, self.said = call[0].removeprefix("neyvia_").replace("_", " ") or "a tool", self._failed[key], said

    def note(self):
        """What the next request says about it; raises when it has gone on long enough."""
        self._asked = True
        if self.count >= self.ENDED:
            from .model_capacity import is_capacity
            said = self.said if len(self.said) <= 80 else self.said[:79].rstrip() + "…"
            # A tool's own "rate limit" or "overloaded" is not quoted: the chat would take it for a busy model and go on by itself.
            answer = "" if is_capacity(said) else f": “{said.rstrip('.')}”"
            raise StuckOnOneCall(f"The same step ({self.name}) failed {self.count} times with the same answer{answer}. "
                                 "Neyvia stopped here. Say how to go on.")
        if self.count >= self.TOLD:
            return (f"[Neyvia] This exact call has failed {self.count} times with the same answer. Do not send it again. Take another way, "
                    "or tell the person in plain words what stands in the way and ask how to go on.")
        return ""


def _shorter_results(items, target, measure):
    """The same request with its longest tool results cut in the middle until it fits, or None. The chat keeps them whole."""
    rows = list(items)
    for _ in range(4):
        excess = measure(rows) - target
        if excess <= 0:
            return rows
        longest = max((i for i, row in enumerate(rows) if isinstance(row, dict) and row.get("type") == "function_call_output"
                       and isinstance(row.get("output"), str)), key=lambda i: len(rows[i]["output"]), default=None)
        if longest is None:
            return None
        text = rows[longest]["output"]
        keep = len(text) - 3 * excess - 400
        if keep < 600:
            if len(text) < 2_000:
                return None
            keep = 600
        rows[longest] = {**rows[longest], "output": text[:keep * 3 // 4] + "\n[The middle of this result is left out: it does not fit this "
                         "model's window. Ask for a smaller part, for example with offset and max_chars.]\n" + text[-(keep // 4):]}
    return rows if measure(rows) <= target else None


class PromptContract:
    def __init__(self, transform=None):
        self.transform = transform
        self._agents = {}
        self.calls = 0
        self.rejected = 0
        self.omitted_history_records = 0
        self.continuity = None
        self.packet_layout = None
        self.render_input = None
        self.compactor = None
        self.compaction_agent = None
        # Fading history (OptMem-style): constant-size, age-faded replay with zoomable detail, for the whole life
        # of a chat; the compactor only folds what it has already faded.
        self.fading = None
        self.memory_provider = None
        self.memory_generation = None
        self.memory_revocation = None
        self.memory_tokens = 0
        self.briefing_tokens = 0
        self.briefing_episodes = []
        # The main chat (main_chat.py): what every other chat did, as one packet with each model call.
        self.main_feed = None
        self.steering = None
        self.ui_feedback = None
        self.same_failure = SameFailure()

    def register(self, agent):
        if not isinstance(agent.instructions, str) or not agent.instructions.strip():
            raise ValueError("Native prompt contracts require frozen, non-empty instructions")
        self._agents[id(agent)] = (agent, agent.instructions)

    def __call__(self, data):
        if self.steering is not None:
            return self._steered(data)
        return self._filter(data)

    async def _steered(self, data):
        import inspect
        items = await self.steering.prepare(data.model_data.input)
        result = self._filter(replace(data, model_data=replace(data.model_data, input=items)))
        return await result if inspect.isawaitable(result) else result

    def _filter(self, data):
        registered = self._agents.get(id(data.agent))
        expected = registered[1] if registered else None
        model_data = self.transform(data) if self.transform else data.model_data
        if expected is None or model_data.instructions != expected:
            self.rejected += 1
            raise PromptContractError("Native system prompt contract changed before model call; request blocked")
        if any(isinstance(item, dict) and item.get("role") in {"system", "developer"}
               for item in model_data.input):
            self.rejected += 1
            raise PromptContractError("Native session history contains competing system/developer instructions; request blocked")
        self.calls += 1
        whole = whole_text(model_data.input)
        if whole is not model_data.input:
            model_data = replace(model_data, input=whole)
        if self.ui_feedback is not None:
            from .ui_visibility import native_prose_feedback, record_prose_classification
            warning = native_prose_feedback(model_data.input)
            root, session_id = self.ui_feedback
            record_prose_classification(root, session_id, bool(warning))
            if warning:
                # Ephemeral tool feedback; original assistant text/history stays intact.
                items = list(model_data.input)
                for at in range(len(items) - 1, -1, -1):
                    if isinstance(items[at], dict) and items[at].get("type") == "function_call_output":
                        output = items[at].get("output", "")
                        if isinstance(output, str):
                            items[at] = {**items[at], "output": output + "\nNeyvia UI feedback: " + warning}
                            break
                else:
                    items.append({"role": "user", "content": "[Neyvia UI feedback] " + warning})
                model_data = replace(model_data, input=items)
        if self.continuity is not None:
            self.continuity.capture_history(model_data.input)
        # Per-call packets (main feed, memory, continuity) change between calls. They go at the end of the request,
        # never in front of the history, so every request repeats the previous one's bytes and only appends to them:
        # provider prompt caching then reuses the whole history prefix instead of only the instructions.
        sections = [note] if (note := self.same_failure.note()) else []
        if self.memory_provider is not None:
            packet = self.memory_provider()
            self.briefing_tokens = packet.get("briefingTokens", 0)
            self.briefing_episodes = packet.get("briefingEpisodes", [])
            # Only the person's corrections and deletions make what this run holds stale; a newer generation alone is
            # a new memory, such as one the agent saved itself.
            revocation = packet.get('revocation')
            if self.memory_revocation is not None and revocation is not None and revocation != self.memory_revocation:
                self.rejected += 1
                raise PromptContractError('Memory changed during this run; start a fresh chat before another model request')
            if revocation is not None:
                self.memory_revocation = revocation
            self.memory_generation = packet.get('generation')
            self.memory_tokens += packet.get('tokens', 0) + packet.get('indexTokens', 0)
            if packet.get('section'):
                # Ephemeral request input: the SDK durable session is untouched.
                sections.append(packet['section'])
            if packet.get('indexSection'):
                sections.append(packet['indexSection'])
        if self.main_feed is not None:
            section = self.main_feed()
            if section:
                # Ephemeral like the memory packet, and shown before it.
                sections.insert(0, section)
        if self.fading is not None and (self.compaction_agent is None or id(data.agent) == self.compaction_agent):
            # 11 Nov redo: fading is the per-call projection for the whole life of a chat, also once the original
            # history passes the route's trigger (switching to whole-history compaction there took a 40k replay to
            # 190k and re-folded it every call). The compactor only folds what fading has already faded, rarely.
            try:
                plan = self.fading.plan(model_data.input)
            except (OSError, ValueError) as exc:
                # A damaged ledger must never block a request: fall back to the previous behaviour.
                self.fading.stats.update(status="failed", failureType=type(exc).__name__)
                self.fading = None
            else:
                if self.compactor is not None and id(data.agent) == self.compaction_agent:
                    return self._faded_with_fold(model_data, plan, sections)
                return self._faded(model_data, plan, None, sections)
        if self.compactor is not None and id(data.agent) == self.compaction_agent:
            return self._compact(model_data, sections)
        bounded, omitted = bounded_history(model_data.input)
        self.omitted_history_records = max(self.omitted_history_records, omitted)
        return self._history_result(model_data, bounded, sections)

    async def _compact(self, model_data, sections=()):
        compacted = await self.compactor.compact(model_data.input)
        return self._history_result(model_data, compacted, sections)

    def _faded(self, model_data, plan, fold=None, sections=()):
        self._recovery_history = (model_data, plan, fold, tuple(sections))
        faded = self.fading.render(plan, fold)
        # The character bound stays as a safety net under the faded replay, sized to the route so it never drops
        # the wake packet and fold of an ordinary faded replay.
        policy = getattr(self.compactor, "policy", None)
        faded, omitted = bounded_history(faded, character_budget=max(240_000, 3 * policy.trigger) if policy else 240_000)
        self.omitted_history_records = max(self.omitted_history_records, omitted)
        return self._history_result(model_data, faded, sections)

    async def _faded_with_fold(self, model_data, plan, sections=()):
        try:
            fold = await self.compactor.fold(plan["body"], plan["boundary"])
        except Exception:  # noqa: BLE001 - a fold never blocks a request; fading alone still fits
            fold = None
        return self._faded(model_data, plan, fold, sections)

    def recover_input(self, rejected, target):
        """Reproject only a rejected provider request, never replay the SDK/tool loop."""
        from .compaction_policy import estimate_tokens
        from .fading_history import step_starts
        from .session_compaction import legal_cuts
        saved = getattr(self, "_recovery_history", None)
        if saved is not None and self.fading is not None:
            model_data, plan, fold, sections = saved
            measure = self.fading.measure
            body = plan["body"]
            starts, output = step_starts(body), None
            cuts = set(legal_cuts(body)) | {0}
            self.fading.request_budget = min(self.fading.request_budget, target // 8)
            # The latest complete response/tool group and the exact latest request survive.
            for step, boundary in enumerate(starts):
                if boundary < plan["boundary"] or boundary not in cuts:
                    continue
                trial = {**plan, "boundary": boundary, "steps": step}
                output = self._history_result(model_data, self.fading.render(trial, fold), sections).input
                if measure(output) <= target:
                    self.fading.recent_steps = max(1, min(self.fading.recent_steps, len(starts) - step))
                    room = max(1, target - measure([]))  # the budget counts the replayed steps alone
                    self.fading.recent_budget = min(self.fading.recent_budget or room, room)
                    self.fading._save_window(step)
                    self._recovery_history = (model_data, trial, fold, sections)
                    if self.fading.meter is not None:
                        self.fading.meter.sent(output)
                    return output
            # Only the newest step is left and one result in it (a long file) is larger than a small model's whole window.
            shorter = _shorter_results(output, target, measure) if output is not None else None
            if shorter is not None and self.fading.meter is not None:
                self.fading.meter.sent(shorter)
            return shorter
        # Whole-history mode: preserve the latest request and all leading checkpoint packets.
        items = list(rejected)
        latest = next((i for i in range(len(items)-1, -1, -1)
                       if isinstance(items[i], dict) and items[i].get("role") == "user"), -1)
        prefix = []
        for row in items:
            if not isinstance(row, dict) or row.get("role") != "user":
                break
            prefix.append(row)
        meter = getattr(self.compactor, "meter", None)
        measure = meter.measure if meter is not None else lambda rows: estimate_tokens(rows)
        for cut in legal_cuts(items):
            if cut >= len(items):
                break
            anchor = [items[latest]] if 0 <= latest < cut and items[latest] not in prefix else []
            output = prefix + anchor + [row for i, row in enumerate(items[cut:], cut) if i >= len(prefix)]
            if measure(output) <= target:
                if meter is not None:
                    meter.sent(output)
                return output
        return None

    def _history_result(self, model_data, items, sections=()):
        sections = list(sections)
        packet = ""
        if self.continuity is not None:
            items, packet = self.continuity.split(items)
        history = normalize_replay_context(items)
        arranged = self.packet_layout(history, sections, packet) if self.packet_layout is not None and packet else None
        if arranged is None:
            if packet:
                sections.insert(0, packet)
            arranged = place_packets(history, sections)
        if self.render_input is not None:
            arranged = self.render_input(arranged)
        return replace(model_data, input=arranged)

    def receipt(self):
        return {
            "mode": "exact_instructions_each_call",
            "boundary": "sdk_model_input",
            "validatedCalls": self.calls,
            "rejectedCalls": self.rejected,
            "omittedHistoryRecords": self.omitted_history_records,
            "durableHistoryPreserved": True,
            "continuity": dict(self.continuity.stats) if self.continuity else None,
            "compaction": dict(self.compactor.stats) if self.compactor else {"status": "not_configured"},
            "fadingHistory": self.fading.receipt() if self.fading is not None else {"status": "not_configured"},
            "instructionHashes": sorted({hashlib.sha256(text.encode("utf-8")).hexdigest()
                                         for _, text in self._agents.values()}),
            "remoteProviderInstructionsObservable": False,
            "memoryTokens": self.memory_tokens,
            "briefingTokens": self.briefing_tokens,
            "briefingEpisodes": self.briefing_episodes,
        }
