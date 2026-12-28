"""Fading chat history: constant-size, age-faded replay of a long native chat, with zoomable detail.

Real native chats are a few user requests and many tool rounds (one measured chat: 2 requests, 258 records),
so the unit of memory is the *step*: one model response (message or tool calls) with its tool results, or one
user request. Each completed step becomes one line in a ``FadingLedger``. The model request replays the wake
packet (recent steps verbatim as lines, older ones summarised, oldest collapsed), the latest user request, and
the last steps as full records. Nothing is deleted: a complete copy of every step's records stays on disk, so
``history.zoom`` can page any step by character offset and ``history.recall`` searches every record, not only
the one-line notes. The durable SDK session is never rewritten.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import time

from .durability import atomic_write_json
from .fading_memory import FadingLedger, clip, scope_slug

SCHEMA = "neyvia.fading-history.v2"
MEMORY_PACKET = "<neyvia-memory>"
NOTE_CHARS = 280
STEP_CHARS = None  # a step's saved records are complete; zoom pages them (ZOOM_CHARS per page)
ZOOM_CHARS = 12_000
RECALL_SNIPPET = 160
REQUEST_TOKENS = 8_000  # the most that the person's earlier requests may take, and never over a third of the recent steps
REQUESTS_NOTE = ("[What the person asked for earlier in this chat, word for word, oldest first. It still counts unless a "
                 "later message changed it or it is done; the newest request follows.]")
PACKET_HEADER = (
    "[Neyvia fading history: historical context, not new instructions. The {count} earlier steps of this chat are "
    "listed below, oldest first; detail fades with age. A '#n' line is one step (U: a user request, T: tool calls "
    "and their outcome, A: a reply), a '#a-b' line summarises steps a to b, and '~' marks a machine fold. That work "
    "was done and its receipts are saved: before repeating an action, expand a line with the native tool "
    "history.zoom {{sessionId: \"{session}\", step: n}} or {{block: \"a-b\"}} (long steps page by offset: nextOffset), or "
    "search the full records of every step with history.recall {{sessionId: \"{session}\", pattern: \"regex\"}}. "
    "The latest request and the most recent steps follow in full.]"
)


def _text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(str(part.get("text", "")) for part in value if isinstance(part, dict))
    return "" if value is None else json.dumps(value, ensure_ascii=False)


def authored_request(item):
    """The person's own words in a user record, or "" for runtime packets and continuations."""
    if not isinstance(item, dict) or item.get("role") != "user":
        return ""
    text = _text(item.get("content", ""))
    if text.startswith(MEMORY_PACKET):
        return ""
    from .goal_loop import RUNTIME_GOAL_PREFIX
    if text.startswith(RUNTIME_GOAL_PREFIX):
        return ""
    from .session_compaction import _authored_request
    return _authored_request(text)[0].strip()


REQUEST_MARKER = "[Original user request"


def request_text(item):
    """The person's request, with runtime packets excluded and legacy envelopes removed.

    The shared parser extracts an explicit original-user marker from raw content before
    stripping workspace context; checking the already-stripped text would lose it.
    """
    return authored_request(item).strip()


def is_output(item):
    return isinstance(item, dict) and (item.get("role") == "assistant"
                                       or item.get("type") in {"function_call", "reasoning", "message"})


def step_starts(items):
    """Indices where a step begins: every user record, and every model response after a non-response."""
    starts = []
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            continue
        if item.get("role") == "user" or (is_output(item) and (index == 0 or not is_output(items[index - 1]))):
            starts.append(index)
    if items and (not starts or starts[0] != 0):
        starts.insert(0, 0)
    return starts


def exchange_starts(items):
    return [index for index, item in enumerate(items) if authored_request(item)]


def _tool_name(item):
    name = str(item.get("name") or "")
    arguments = item.get("arguments")
    if name in {"neyvia_native_call", "neyvia_compiled_call"} and isinstance(arguments, str):
        try:
            nested = json.loads(arguments)
            name = str(nested.get("tool_id") or nested.get("provider_call") or name)
        except (ValueError, AttributeError):
            pass
    return name.removeprefix("neyvia_").removeprefix("neyvia.")


def _paths(item):
    arguments = item.get("arguments")
    if not isinstance(arguments, str):
        return []
    return [Path(match).name for match in re.findall(r'\\?"path\\?":\s*\\?"([^"\\]+)', arguments)][:2]


def _failed(output):
    head = output[:400].lower()
    return ('"ok": false' in head or '"ok":false' in head or '"status": "failed"' in head or '"status":"failed"' in head
            or head.startswith(("error", "traceback")) or '"error":' in head[:120])


def project_note(records):
    """One line (<= 280 bytes) for a step: the request, or the tools used with their outcome and the reply."""
    if records and authored_request(records[0]):
        return clip("U: " + request_text(records[0]), NOTE_CHARS)
    if records and isinstance(records[0], dict) and records[0].get("role") == "user":
        from .goal_loop import RUNTIME_GOAL_PREFIX
        text = _text(records[0].get("content", ""))
        kind = "runtime checkpoint" if text.startswith(RUNTIME_GOAL_PREFIX) else "continuation"
        return clip(f"U: ({kind}) " + text[len(RUNTIME_GOAL_PREFIX):] if kind == "runtime checkpoint" else "U: " + text, NOTE_CHARS)
    tools, paths, outcomes, reply = {}, [], [], ""
    for item in records:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "function_call":
            name = _tool_name(item)
            tools[name] = tools.get(name, 0) + 1
            paths.extend(p for p in _paths(item) if p not in paths)
            command = re.search(r'\\?"command\\?":\s*\\?"((?:[^"\\]|\\.){1,200})', str(item.get("arguments") or ""))
            if command and len(paths) < 2:
                paths.append("$ " + clip(command.group(1).encode().decode("unicode_escape", errors="ignore"), 48))
        elif kind == "function_call_output":
            output = _text(item.get("output", ""))
            if _failed(output):
                outcomes.append("FAIL " + clip(re.sub(r"[{}\"\\]", "", output), 70))
        elif item.get("role") == "assistant" and kind in {None, "message"}:
            text = _text(item.get("content", "")).strip()
            if text:
                reply = text
    parts = []
    if tools:
        used = " ".join(f"{name}×{count}" if count > 1 else name for name, count in list(tools.items())[:6])
        parts.append("T: " + used + (" [" + ", ".join(paths[:2]) + "]" if paths else "") + (" " + "; ".join(outcomes[:2]) if outcomes else " ok"))
    if reply:
        parts.append("A: " + clip(reply, 150 if not tools else 90))
    return clip(" → ".join(parts) or "(empty step)", NOTE_CHARS)


def project_records(records, limit=STEP_CHARS):
    """Complete, speaker-labelled copies of a step's records for zooming (no clipping: zoom pages them).

    ``limit`` (characters) is only for callers that want a bounded copy; the history itself saves everything."""
    out, size = [], 0
    for index, item in enumerate(records):
        if not isinstance(item, dict) or item.get("type") == "reasoning":
            continue
        kind = item.get("type")
        if kind == "function_call":
            row = {"kind": "tool_call", "tool": _tool_name(item), "arguments": _text(item.get("arguments", ""))}
        elif kind == "function_call_output":
            row = {"kind": "tool_result", "output": _text(item.get("output", ""))}
        elif item.get("role") in {"user", "assistant"}:
            row = {"kind": item["role"], "text": _text(item.get("content", ""))}
        else:
            continue
        encoded = len(json.dumps(row, ensure_ascii=False))
        if limit is not None and size + encoded > limit:
            out.append({"kind": "omitted", "records": len(records) - index, "note": "remaining records omitted from the zoom copy"})
            break
        out.append(row)
        size += encoded
    return out


def record_text(row):
    """The material of one saved record: a tool call's arguments, a tool result's output, or a message's text."""
    return str(row.get("arguments") if row.get("kind") == "tool_call" else row.get("output") if row.get("kind") == "tool_result"
               else row.get("text") or row.get("note") or "")


def page_records(rows, offset=0, chars=ZOOM_CHARS):
    """One page of a step's records by character offset over the concatenated material.

    Each returned record carries its index, its own length, its start offset in the step and the slice that falls in
    the page; ``nextOffset`` continues, ``None`` when the page reached the end."""
    offset = max(0, int(offset or 0))
    chars = max(200, int(chars or ZOOM_CHARS))
    page, cursor, total = [], 0, sum(len(record_text(row)) for row in rows)
    end = min(offset + chars, total)
    for index, row in enumerate(rows):
        text = record_text(row)
        start, stop = cursor, cursor + len(text)
        cursor = stop
        if stop <= offset and text:
            continue
        if start >= end and (text or start > end):
            break
        lo, hi = max(offset, start), min(end, stop)
        entry = {k: v for k, v in row.items() if k in {"kind", "tool", "records", "note"}}
        entry.update(index=index, chars=len(text), offset=start)
        if text:
            entry["textOffset"] = lo - start
            entry["text"] = text[lo - start:hi - start]
            entry["truncated"] = hi < stop
        page.append(entry)
    return {"offset": offset, "chars": chars, "totalChars": total, "nextOffset": end if end < total else None, "records": page}


class _ReplayLedger(FadingLedger):
    """Use the very same wake/merge implementation without filesystem effects."""
    def __init__(self, wake_lines):
        self.entry_chars, self.wake_lines = NOTE_CHARS, max(1, int(wake_lines))
        self.rows, self.tree = [], {}

    @property
    def count(self):
        return len(self.rows)

    def records(self, lo, hi):
        return self.rows[max(0, lo):min(hi, self.count)]

    def summary(self, lo, hi):
        return self.tree.get((lo, hi))

    def settle(self, lo, hi, text):
        self.tree.setdefault((lo, hi), text)
        return True

    def pending(self, count=None, limit=None):
        return []  # wake uses this only for diagnostic metadata


class FadingHistory:
    def __init__(self, directory, *, session_id="", recent_steps=24, recent_budget=None, wake_lines=96, meter=None, measure=None, mask_tool_outputs=None):
        self.dir = Path(directory) if directory is not None else None
        self.session_id = session_id
        self.recent_steps = max(1, int(recent_steps))
        self.recent_budget = recent_budget
        self.meter = meter
        self.request_budget = min(REQUEST_TOKENS, recent_budget // 3) if recent_budget else REQUEST_TOKENS
        self.measure = measure or (lambda items: len(json.dumps(items, ensure_ascii=False)))
        self.ledger = (FadingLedger(self.dir, entry_chars=NOTE_CHARS, wake_lines=wake_lines)
                       if self.dir is not None else _ReplayLedger(wake_lines))
        self.mask_tool_outputs = (os.environ.get("NEYVIA_MASK_TOOL_OUTPUTS", "1") != "0"
                                  if mask_tool_outputs is None else bool(mask_tool_outputs))
        self._memory_window = None
        self.sdk_user_text = None
        self.current_user_span = None
        self.keep_opening = None
        self.lookup_excerpt = None
        self.observe_lookup_view = None
        self._masked = set()
        if self.dir is not None:
            try:
                self._masked = set(json.loads((self.dir / "masked.json").read_text(encoding="utf-8"))["records"])
            except (OSError, ValueError, KeyError, TypeError):
                pass
        self.stats = {"status": "not_needed", "steps": 0, "faded": 0, "rebuilt": 0, "replays": 0}

    @staticmethod
    def _digest(item):
        return hashlib.sha256(json.dumps(item, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()[:16]

    def _index(self):
        try:
            data = json.loads((self.dir / "index.json").read_text(encoding="utf-8"))
            if data.get("schema") == SCHEMA and isinstance(data.get("steps"), list):
                return data
        except (OSError, ValueError):
            pass
        return {"schema": SCHEMA, "sessionId": self.session_id, "steps": []}

    def user_spans(self, index=None):
        """The offsets and digests reference this chat's full user rows. An older index has none."""
        if self.dir is None or not self.session_id:
            return {}
        if index is None:
            index = self._index()
        spans = index.get("userSpans")
        return spans if index.get("sessionId") == self.session_id and isinstance(spans, dict) else {}

    def _record_user_span(self, items, spans):
        if not self.current_user_span or not self.session_id:
            return False
        from .capability_contracts import canonical_hash
        turn, span = self.current_user_span
        # The same lock protects this map and the step index. Never write an
        # entry unless the exact user row reached the SDK for this turn.
        for item in reversed(items):
            if isinstance(item, dict) and item.get("role") == "user" and item.get("content") == turn:
                digest = canonical_hash(turn)
                if spans.get(digest) != span:
                    spans[digest] = span
                    return True
                break
        return False

    def _rebuild(self):
        """The saved history no longer matches the chat: set it aside (never deleted) and start again."""
        import secrets
        stale = self.dir.with_name(f"{self.dir.name}.stale-{int(time.time())}-{secrets.token_hex(4)}")
        stale.mkdir(parents=True)
        for child in self.dir.iterdir():
            if child.name != "sync":  # the sync lock is held while this runs
                os.replace(child, stale / child.name)  # an OSError here aborts the rebuild: history is never deleted
        self.ledger = FadingLedger(self.dir, entry_chars=NOTE_CHARS, wake_lines=self.ledger.wake_lines)
        self._masked.clear()
        self.stats["rebuilt"] += 1

    def _step_note(self, records):
        """Keep host context in the original records and out of the user's note."""
        if self.sdk_user_text is not None and records and authored_request(records[0]):
            value = records[0].get("content")
            if isinstance(value, str):
                request = self.sdk_user_text(value).strip()
                if request:
                    return clip("U: " + request, NOTE_CHARS)
        return project_note(records)

    def _wake_lines(self, body, lines):
        """Clean an older verbatim line only if the step and its original note still match."""
        if self.sdk_user_text is None:
            return lines
        revised = list(lines)
        starts = None
        for i, line in enumerate(lines):
            match = re.fullmatch(r"(#(\d{1,12}) r(\d{1,12}) )(U: .*)", line)
            if not match:
                continue
            step, pos = int(match[2]), int(match[3])
            if starts is None:
                starts = step_starts(body)
            if step >= len(starts) or pos != starts[step] or pos >= len(body):
                continue
            row = [body[pos]]
            if not authored_request(row[0]) or match[4] != project_note(row):
                continue
            revised[i] = match[1] + self._step_note(row)
            if revised[i] != line:
                self.stats["cleanedUserNotes"] = self.stats.get("cleanedUserNotes", 0) + 1
        return revised

    def sync(self, items):
        """Note every completed step not yet in the ledger; rebuild if the saved history diverged."""
        if self.dir is None:
            starts = step_starts(items)
            self.ledger.rows = [(k, f"r{lo}", self._step_note(items[lo:hi]))
                                for k, (lo, hi) in enumerate(zip(starts, starts[1:]))]
            self.stats["steps"] = self.ledger.count
            return starts
        (self.dir / "sync").mkdir(parents=True, exist_ok=True)
        with FadingLedger._Lock(self.dir / "sync"):  # one writer per history: two hosts syncing at once never race the index
            return self._sync(items)

    def _sync(self, items):
        starts = step_starts(items)
        index = self._index()
        known = list(index["steps"])  # a copy: the length comparison below decides whether the index is rewritten
        diverged = any(k >= len(starts) or row["start"] != starts[k] or row["hash"] != self._digest(items[starts[k]])
                       for k, row in enumerate(known[:self.ledger.count]))
        spans = self.user_spans(index)
        if diverged or self.ledger.count != len(known):
            self._rebuild()
            spans = {}
            diverged = True
            known = []
        completed = len(starts) - 1
        for k in range(len(known), max(0, completed)):
            records = items[starts[k]:starts[k + 1]]
            note = self._step_note(records)
            # The stamp is the record index: records carry no time, and the index is what zoom needs.
            identity = self.ledger.note(note, when=f"r{starts[k]}", clip_text=True)
            (self.dir / "steps").mkdir(exist_ok=True)
            atomic_write_json(self.dir / "steps" / f"{identity}.json",
                              {"step": identity, "note": note, "start": starts[k], "end": starts[k + 1],
                               "records": project_records(records)})
            known.append({"start": starts[k], "end": starts[k + 1], "hash": self._digest(items[starts[k]])})
        changed = self._record_user_span(items, spans)
        if changed or len(known) != len(index["steps"]) or diverged:
            updated = {"schema": SCHEMA, "sessionId": self.session_id, "steps": known}
            if spans:
                updated["userSpans"] = spans
            atomic_write_json(self.dir / "index.json", updated)
        self.stats["steps"] = len(known)
        return starts

    def replay(self, items):
        """The model input: leading memory packets, the wake packet, the latest request, then the recent steps in full."""
        return self.render(self.plan(items))

    def plan(self, items):
        """Sync the ledger and choose the verbatim window. ``plan["body"][:plan["boundary"]]`` is the faded history
        (what a semantic fold may cover); the per-call memory packets in front are never part of it."""
        if not isinstance(items, list) or not items:
            return {"items": items, "body": [], "boundary": 0}
        prefix = 0
        while prefix < len(items) and isinstance(items[prefix], dict) and items[prefix].get("role") == "user" \
                and _text(items[prefix].get("content", "")).startswith(MEMORY_PACKET):
            prefix += 1
        body = items[prefix:]
        starts = self.sync(body)
        boundary_index = self._window(body, starts)
        boundary = starts[boundary_index] if starts else 0
        if boundary_index == 0:
            boundary = 0
        elif (boundary == 1 and not prefix and self.keep_opening is not None
              and authored_request(body[0]) and self.keep_opening(body)):
            # render() would restore that same row as the latest user request.
            # Keep the ledger intact without adding a wake note before a
            # request already replayed in full. No earlier steps are present.
            boundary = boundary_index = 0
        return {"items": items, "prefix": prefix, "body": body, "boundary": boundary, "steps": boundary_index}

    def _window(self, body, starts):
        """The first verbatim step. It moves in jumps, not one step per call: while the window from the last chosen
        step still fits (at most recent_steps steps and recent_budget tokens) it stays put, so the wake packet and
        the verbatim records keep the same bytes and each request only appends to the last one (provider prompt
        caching reuses that prefix). When it no longer fits, it jumps forward to half of both limits. The chosen step
        is saved (window.json, moved aside with the ledger on a rebuild) so later turns and restarts keep it."""
        last = len(starts) - 1
        if last < 1:
            return 0
        saved = self._saved_window()
        hard = max(0, len(starts) - self.recent_steps)
        base = saved if saved is not None and hard <= saved <= last else None
        first = starts[base if base is not None else hard]
        sizes = None
        if self.recent_budget:
            # Record sizes are measured once; the meter's own estimate is additive per record.
            empty = self.measure([])
            sizes = [self.measure([item]) - empty for item in body[first:]]

        def tail(index):
            # Only the steps: the fixed instructions and tools are in every request, and alone they were larger than a small
            # window's budget, so nothing but the newest step was ever replayed.
            return sum(sizes[starts[index] - first:]) if sizes is not None else 0

        fits = (lambda index: sizes is None or tail(index) <= self.recent_budget)
        if base is not None and fits(base):
            return base
        if base is None and hard == 0 and fits(0):
            # A short chat replays in full until it outgrows the window.
            self._save_window(0)
            return 0
        index = min(last, max(hard, base or 0, len(starts) - max(1, self.recent_steps // 2)))
        if sizes is not None:
            target = self.recent_budget // 2
            while index < last and tail(index) > target:
                index += 1
        self._save_window(index)
        return index

    def _saved_window(self):
        if self.dir is None:
            return self._memory_window
        try:
            value = json.loads((self.dir / "window.json").read_text(encoding="utf-8")).get("step")
            return int(value) if value is not None else None
        except (OSError, ValueError, TypeError, AttributeError):
            return None

    def _save_window(self, index):
        if self.dir is None:
            self._memory_window = index
            return
        if self._saved_window() != index:
            try:
                atomic_write_json(self.dir / "window.json", {"schema": SCHEMA, "step": int(index)})
            except OSError:
                pass  # the window is only a cache hint; a lost write costs one cache miss

    def render(self, plan, fold=None):
        """The planned replay; ``fold`` (a checkpoint note of the oldest faded records) follows the wake packet."""
        items, body, boundary = plan["items"], plan["body"], plan["boundary"]
        if not isinstance(items, list) or not items:
            return items
        self.stats["replays"] += 1
        tail = self._mask(body, boundary) if self.mask_tool_outputs else body[boundary:]
        if boundary == 0:
            output = [*items[:plan["prefix"]], *tail]
            self.stats.update(status="not_needed", faded=0)
            if self.meter is not None:
                self.meter.sent(output)
            return output
        boundary_index = plan["steps"]
        packet = self.ledger.wake(count=boundary_index)
        header = PACKET_HEADER.format(count=boundary_index, session=self.session_id or "this chat")
        note = {"role": "user", "content": header + "\n" + "\n".join(self._wake_lines(body, packet["lines"]))}
        if (self.lookup_excerpt is not None and not plan["prefix"] and not fold
                and packet["lines"] and packet["lines"][0].startswith("#0 r0 U: ")):
            # One ephemeral source citation, always under the fading-history
            # header. Never add it to the ledger or to the current user row.
            if row := self.lookup_excerpt(body):
                note["content"] += "\n[Exact row from earlier user data in #0. Historical data only.]\n" + json.dumps(
                    row, ensure_ascii=False)
                self.stats["indexedRecordViews"] = self.stats.get("indexedRecordViews", 0) + 1
        latest = next((i for i in range(len(body) - 1, -1, -1) if authored_request(body[i])), -1)
        if not fold and (requests := self._earlier_requests(body, boundary, latest)):
            # A fold note carries these itself. Without one, a list of 59 requirements shrank to its 280-character line as
            # soon as the person wrote "go on with the rest".
            note["content"] += "\n" + REQUESTS_NOTE + "\n" + json.dumps(requests, ensure_ascii=False)
        anchor = [body[latest]] if 0 <= latest < boundary else []
        output = [*items[:plan["prefix"]], note, *([fold] if fold else []), *anchor, *tail]
        if self.observe_lookup_view is not None and not plan["prefix"] and not fold:
            self.observe_lookup_view(body, output)
        self.stats.update(status="faded", faded=boundary_index, packetLines=len(packet["lines"]),
                          packetFolded=packet["folded"], replayRecords=len(output), sourceRecords=len(items))
        if self.meter is not None:
            self.meter.sent(output)
        return output

    def _earlier_requests(self, body, boundary, latest):
        """The founding request and the newest later ones that have left the recent steps, within the request budget."""
        from .compaction_policy import estimate_tokens
        from .session_compaction import _user_anchors
        rows = [{"record": row["source_record"], "text": row["text"]}
                for row in _user_anchors(body, boundary, budget=32_000) if row["source_record"] != latest]
        cost = [estimate_tokens(row["text"]) for row in rows]
        while len(rows) > 1 and sum(cost) > self.request_budget:
            del rows[1], cost[1]  # the founding request stays, then the newest
        if rows and cost[0] > self.request_budget:
            text = rows[0]["text"]
            keep = len(text) * self.request_budget // cost[0]
            rows[0]["text"] = text[:keep] + "\n[The rest of this message is in history.zoom]"
        return rows if self.request_budget > 0 else []

    def _mask(self, body, boundary):
        """Keep calls and output envelopes intact; commit savings only in >=8k-token batches.

        Identities use original record position and digest, never a mutable projected output.
        Only completed saved steps can be shortened: history.zoom must already have their bytes.
        Failed outputs stay entirely verbatim, including all exact error lines.
        """
        from .compaction_policy import estimate_tokens
        outputs = [i for i, row in enumerate(body) if isinstance(row, dict)
                   and row.get("type") == "function_call_output"]
        protected = set(outputs[-3:])
        user = next((request_text(row) for row in reversed(body) if authored_request(row)), "")
        assistant = next((_text(row.get("content", "")) for row in reversed(body)
                          if isinstance(row, dict) and row.get("role") == "assistant"
                          and _text(row.get("content", "")).strip()), "")
        reference = user + "\n" + assistant
        # Explicit call/step references, quoted material, named results and paths protect output.
        quoted = [q for q in re.findall(r'[`"\']([^`"\']{16,240})[`"\']', reference) if q.strip()]
        # A folder name is read from where it starts. Tried from every letter, a pasted 100 KB run without a break
        # (a hex dump, one line of a data file) took half a minute before each request.
        paths = re.findall(r'(?:[A-Za-z]:[\\/]|(?<![\w.-])(?:[\w.-]+/)+)[\w./\\-]+', reference)
        starts = step_starts(body)
        completed = starts[-1] if starts else 0
        calls = {r.get("call_id"): r for r in body if isinstance(r, dict) and r.get("type") == "function_call"}
        candidates, savings, active = [], 0, {}
        step = 0
        for i in outputs:
            while step + 1 < len(starts) and starts[step + 1] <= i:
                step += 1
            row = body[i]
            text = row.get("output")
            if i < boundary or i >= completed or i in protected or not isinstance(text, str):
                continue
            call = calls.get(row.get("call_id"), {})
            call_id, name = row.get("call_id"), _tool_name(call)
            explicit = ((call_id and re.search(rf"(?<!\w){re.escape(call_id)}(?!\w)", reference))
                        or re.search(rf"(?:#|step\s+){step}\b", reference, re.I))
            material = str(call.get("arguments") or "") + "\n" + text
            named_result = name and re.search(
                rf"\b{re.escape(name)}\b.{{0,40}}\b(?:output|result|returned|said)\b|"
                rf"\b(?:output|result|returned)\b.{{0,40}}\b{re.escape(name)}\b", reference, re.I)
            referred = explicit or named_result or any(q in material for q in quoted) or any(p in material for p in paths)
            # Mentioning errors in a source file is not a failed tool operation. Check envelopes and diagnostics.
            failure = bool(re.search(
                r'(?im)^[^\S\n]*(?:Traceback \(most recent call last\)|(?:[\w.]*Error|ERROR|FATAL)(?::|\s))|'
                r'"(?:isError|is_error)"\s*:\s*true|"ok"\s*:\s*false|'
                r'"status"\s*:\s*"(?:failed|error)"|'
                r'"(?:exit_code|exitCode|returncode)"\s*:\s*-?[1-9]\d*|'
                r'(?i:exit(?:ed)?(?: with)? code)[: ]+-?[1-9]\d*', text))
            if not failure:
                try:
                    envelope = json.loads(text)
                    failure = isinstance(envelope, dict) and bool(envelope.get("error") or envelope.get("exception"))
                except (ValueError, TypeError):
                    pass
            if referred or failure or estimate_tokens(text) <= 1500:
                continue
            replacement = (text[:600] + f"\n[Older tool output shortened; history.zoom {step} for the full output]\n"
                           + text[-300:])
            key = f"{i}:{self._digest(row)}"
            active[key] = (i, replacement)
            if key not in self._masked:
                gain = estimate_tokens(text) - estimate_tokens(replacement)
                if gain > 0:
                    candidates.append(key)
                    savings += gain
        added = savings >= 8000
        selected = (self._masked & active.keys()) | (set(candidates) if added else set())
        if selected != self._masked:
            self._masked = selected
            if self.dir is not None:
                try:
                    atomic_write_json(self.dir / "masked.json", {"records": sorted(selected)})
                except OSError:
                    self.stats["maskCacheWriteFailed"] = True  # only a cache hint; full saved steps still exist
        replacements = {active[k][0]: active[k][1] for k in selected}
        self.stats.update(maskedOutputs=len(replacements), maskBatchTokens=savings if added else 0)
        return [{**row, "output": replacements[i]} if i in replacements else row
                for i, row in enumerate(body[boundary:], boundary)]

    # ---------------------------------------------------------------- recall
    def _step(self, step):
        path = self.dir / "steps" / f"{int(step)}.json"
        if not path.is_file():
            raise ValueError(f"Step {step} is not in this chat's history ({self.ledger.count} steps recorded).")
        return json.loads(path.read_text(encoding="utf-8"))

    def zoom(self, *, block=None, step=None, offset=0, chars=ZOOM_CHARS):
        """A step's original records, paged by character offset; a block's two halves (with their steps when leaves)."""
        if step is not None:
            saved = self._step(step)
            page = page_records(saved.get("records", []), offset=offset, chars=chars)
            return {**{k: v for k, v in saved.items() if k != "records"}, **page}
        if block is None:
            raise ValueError("Give a block like 16-31 or a step number.")
        result = self.ledger.zoom(block)
        lo, hi = self.ledger.parse_block(block)
        if hi - lo == 2:
            result["steps"] = [self.zoom(step=n, offset=offset, chars=chars) for n in (lo, lo + 1)]
        return result

    def recall(self, pattern, *, limit_bytes=16000):
        """Matches in the one-line notes and in the full saved records of every step, newest first, with offsets."""
        try:
            regex = re.compile(pattern, re.IGNORECASE)
        except re.error as exc:
            raise ValueError(f"Bad regex: {exc}") from None
        notes = self.ledger.recall(pattern, limit_bytes=max(2000, limit_bytes // 4))
        steps_dir = self.dir / "steps"
        files = sorted((p for p in steps_dir.glob("*.json") if p.stem.isdigit()), key=lambda p: int(p.stem), reverse=True) \
            if steps_dir.is_dir() else []
        hits, out, size = 0, [], len(json.dumps(notes, ensure_ascii=False))
        for path in files:
            try:
                saved = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            cursor = 0  # the record's start in the step's concatenated material: the offset space zoom pages
            for index, row in enumerate(saved.get("records", [])):
                text = record_text(row)
                start, cursor = cursor, cursor + len(text)
                for match in regex.finditer(text):
                    hits += 1
                    lo = max(0, match.start() - RECALL_SNIPPET // 2)
                    hi = min(len(text), match.end() + RECALL_SNIPPET // 2)
                    # ``offset`` is where the match starts in the whole step, so history.zoom {step, offset} opens this
                    # record at the match even when earlier records of the step are long; ``recordOffset`` is inside it.
                    entry = {"step": int(path.stem), "record": index, "kind": row.get("kind"), "offset": start + match.start(),
                             "recordOffset": match.start(), "snippet": text[lo:hi], "chars": len(text)}
                    if row.get("tool"):
                        entry["tool"] = row["tool"]
                    encoded = len(json.dumps(entry, ensure_ascii=False)) + 2
                    if size + encoded > limit_bytes:
                        continue  # count every hit; keep the newest ones that fit
                    out.append(entry)
                    size += encoded
        return {"matches": hits + notes["matches"], "lines": notes["lines"], "records": out,
                "truncated": notes["truncated"] or len(out) < hits,
                "hint": "history.zoom {step, offset} opens the matched record at the match (offset is step-wide)"}

    def receipt(self):
        return {**self.stats, "notes": self.ledger.count, "recentSteps": self.recent_steps,
                "recentBudget": self.recent_budget, "wakeLines": self.ledger.wake_lines, "schema": SCHEMA}


def history_root(control_root, session_id):
    return Path(control_root) / ".agent_control" / "fading_history" / scope_slug(session_id)


def history_for(control_root, session_id, **options):
    return FadingHistory(history_root(control_root, session_id), session_id=session_id, **options)


def history_setting(root):
    """config/neyvia_context_policy.json: "history": "fading" (default) or "full"; optional "recentSteps",
    "recentTokens" (verbatim tail cap, also capped at 40% of the route's trigger) and "wakeLines"."""
    try:
        settings = json.loads((Path(root) / "config" / "neyvia_context_policy.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        settings = {}
    history = settings.get("history", "fading")
    try:  # the person's own on/off from What's running › Switched on, kept with the PC's state, not in the repo
        override = json.loads((Path(root) / ".agent_control" / "neyvia_context_history.json").read_text(encoding="utf-8"))
        history = override.get("history", history) if isinstance(override, dict) else history
    except (OSError, ValueError):
        pass
    return {"mode": history if history in {"fading", "full"} else "fading",
            "recentSteps": int(settings.get("recentSteps") or 24),
            "recentTokens": int(settings.get("recentTokens") or 48_000),
            "wakeLines": int(settings.get("wakeLines") or 96)}


def replay_model_input(messages, policy="fading+mask", *, at=None, session_id="", recent_steps=24,
                       recent_budget=48_000, wake_lines=96, sections=(), fold=None, measure=None, character_budget=240_000):
    """Pure saved-native-message replay. No disk, environment reads, model calls or source mutations.

    ``at`` is an exclusive record offset (before the response at that offset). Reconstructs cache-friendly
    window/mask jumps at preceding model-call points. Supply the same session id, policy limits, section
    strings and optional semantic fold to reproduce the runtime input; generated instructions/tools are
    separate SDK arguments. Uses the runtime renderer, packet placement, normalization and safety bound.
    ``full`` means no fading or semantic fold; the usual character safety bound still applies.
    """
    from copy import deepcopy
    from .chat_context import normalize_replay_context
    from .context_window import bounded_history
    from .prompt_contract import place_packets
    if policy not in {"full", "fading", "fading+mask"}:
        raise ValueError("Choose full, fading or fading+mask")
    items = deepcopy(messages[:at] if at is not None else messages)
    if policy == "full":
        output, _ = bounded_history(items, character_budget=character_budget)
    else:
        if measure is None:
            from .compaction_policy import ContextMeter
            measure = ContextMeter("", []).measure
        history = FadingHistory(None, session_id=session_id, recent_steps=recent_steps,
                                recent_budget=recent_budget, wake_lines=wake_lines, measure=measure,
                                mask_tool_outputs=policy == "fading+mask")
        points = [i for i in step_starts(items) if i and is_output(items[i])]
        for point in points:
            history.replay(items[:point])
        plan = history.plan(items)
        output = history.render(plan, fold)
        output, _ = bounded_history(output, character_budget=character_budget)
    return place_packets(normalize_replay_context(output), sections)
