"""Bounded, authenticated chat event polling shared by web and desktop bridges."""

from __future__ import annotations

import json
import re
import threading
import time
from collections import deque
from functools import lru_cache
from pathlib import Path
from typing import Any
from .proofs_e_chat import check_read_snapshot, check_tool_display


_SAFE_TURN_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_MAX_READ_BYTES = 128 * 1024
_MAX_EVENT_LINE_BYTES = 96 * 1024
_MAX_MESSAGE_CHARS_PER_EVENT = 4_000
_MAX_DATA_BYTES = 24 * 1024
_MAX_TOOL_DETAIL_CHARS = 12_000
_stream_changed = threading.Condition()
_INLINE_MEDIA = re.compile(r"data:((?:image|audio|video)/[A-Za-z0-9.+-]+);base64,[A-Za-z0-9+/=\r\n]+", re.IGNORECASE)
_SENSITIVE_TOOL_KEY = re.compile(
    r"password|secret|credential|authorization|cookie|api.?key|access.?token|refresh.?token|private.?key",
    re.IGNORECASE,
)
_SENSITIVE_TEXT = (
    re.compile(
        r"(?i)(\b(?:api[-_ ]?key|authorization|credential|password|private[-_ ]?key|secret|token|cookie)\b\s*[:=]\s*)(?:\"[^\"]*\"|'[^']*'|[^\s,;}]+)"
    ),
    re.compile(r"(?i)(\bBearer\s+)[A-Za-z0-9._~+/=-]+"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
)


def _safe_tool_value(value: Any, depth: int = 0) -> Any:
    """Return bounded JSON-safe tool data with credential fields removed."""
    if depth > 8:
        return "[depth limit]"
    if isinstance(value, dict):
        return {
            str(key)[:160]: ("[REDACTED]" if _SENSITIVE_TOOL_KEY.search(str(key))
                             else _safe_tool_value(item, depth + 1))
            for key, item in value.items()
        }
    if isinstance(value, (list, tuple)):
        return [_safe_tool_value(item, depth + 1) for item in value[:200]]
    if isinstance(value, str):
        # Keep the real media in the model/tool transport; the activity drawer
        # needs a readable receipt, not thousands of encoded image characters.
        safe = _INLINE_MEDIA.sub(lambda match: f"[{match.group(1)} payload omitted from activity]", value)
        for pattern in _SENSITIVE_TEXT:
            if pattern.groups:
                safe = pattern.sub(r"\1[REDACTED]", safe)
            else:
                safe = pattern.sub("[REDACTED PRIVATE KEY]", safe)
        return safe
    if value is None or isinstance(value, (bool, int, float)):
        return value
    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _safe_tool_value(model_dump(exclude_unset=True), depth + 1)
        except Exception:
            return "[unavailable]"
    return str(value)[:_MAX_TOOL_DETAIL_CHARS]


def safe_tool_display(value: Any, limit: int = _MAX_TOOL_DETAIL_CHARS) -> str:
    """Format a tool input/output for the UI without persisting secret fields."""
    original = value
    if value is None:
        return check_tool_display(original, limit, "")
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except (ValueError, TypeError):
            parsed = None
        if isinstance(parsed, (dict, list)):
            value = parsed
    safe = _safe_tool_value(value)
    if isinstance(safe, str):
        rendered = safe
    else:
        rendered = json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
    rendered = rendered[:max(0, limit)]
    was_truncated = len(rendered) < len(safe) if isinstance(safe, str) else len(
        json.dumps(safe, ensure_ascii=False, separators=(",", ":"))
    ) > max(0, limit)
    # Stream frames serialize metadata with ensure_ascii=True. Bound the escaped
    # representation too, so worst-case Unicode cannot consume its 24 KiB budget.
    while rendered and len(json.dumps(rendered, ensure_ascii=True).encode("ascii")) > 9_000:
        rendered = rendered[: max(1, len(rendered) * 3 // 4)]
        was_truncated = True
    if was_truncated:
        rendered = rendered.rstrip() + "… [truncated]"
    return check_tool_display(original, limit, rendered)


def _path(root: Path, turn_id: object) -> Path | None:
    value = str(turn_id or "").strip()
    if not _SAFE_TURN_ID.fullmatch(value):
        return None
    return root / ".agent_control" / "chat_streams" / f"{value}.jsonl"


def chat_steer_paths(root: Path, turn_id: object) -> tuple[Path, Path] | None:
    """(inbox, acknowledgements) for messages added to a running Native turn.

    The service appends ``{"id", "text"}`` lines to the inbox; the runtime forwards each one to the model
    with ``turn/steer`` and answers in the acknowledgement file: ``{"ready"}`` once the turn can take
    messages, ``{"id", "ok", "error"}`` per message, ``{"closed"}`` when the turn ends.
    """
    value = str(turn_id or "").strip()
    if not _SAFE_TURN_ID.fullmatch(value):
        return None
    folder = Path(root) / ".agent_control" / "chat_steer"
    return folder / f"{value}.jsonl", folder / f"{value}.ack.jsonl"


def begin_chat_stream(root: Path, turn_id: object) -> bool:
    path = _path(root, turn_id)
    if path is None:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("", encoding="utf-8")
    return True


def append_chat_stream(root: Path, turn_id: object, event: dict[str, Any]) -> None:
    path = _path(root, turn_id)
    if path is None or not path.parent.exists():
        return
    from .harness_jobs import _exclusive_job_lock
    # Windows append handles can race the EOF seek and overwrite another
    # producer's buffered frames. Keep every event batch and its close/flush
    # under the same crash-safe target lease, including the existence check.
    with _exclusive_job_lock(path, timeout_seconds=120):
        if not path.exists():
            return
        _append_chat_stream_locked(path, event)
    with _stream_changed:
        _stream_changed.notify_all()


def wait_chat_stream(root: Path, turn_id: object, cursor: int, timeout: float = 0.25) -> None:
    """Wake local readers on a flushed frame; retain polling for other processes."""
    path = _path(root, turn_id)
    with _stream_changed:
        if path is not None:
            try:
                if path.stat().st_size != cursor:
                    return
            except FileNotFoundError:
                pass
        _stream_changed.wait(timeout)


def _fits(data: dict[str, Any]) -> bool:
    return len(json.dumps(data, ensure_ascii=True, separators=(",", ":")).encode("utf-8")) <= _MAX_DATA_BYTES


def _shrunk_data(data: dict[str, Any]) -> dict[str, Any]:
    """An oversized frame keeps its identity (callId, tool, status, small fields) and shortened text (12 Nov).

    Replacing the whole payload with {"truncated": true} dropped the callId, so a tool's completion could not match
    its start and the row stayed "running" forever.
    """
    small = {key: value for key, value in data.items()
             if value is None or isinstance(value, (bool, int, float)) or isinstance(value, str) and len(value) <= 240}
    small["truncated"] = True
    for limit in (4_000, 1_500, 400):
        shrunk = dict(small)
        for key, value in data.items():
            if key in small:
                continue
            text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"), default=str)
            shrunk[key] = text[:limit] + ("… [truncated]" if len(text) > limit else "")
        if _fits(shrunk):
            return shrunk
    return small if _fits(small) else {"truncated": True}


def _append_chat_stream_locked(path: Path, event: dict[str, Any]) -> None:
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    data_json = json.dumps(data, ensure_ascii=True, separators=(",", ":"))
    if len(data_json.encode("utf-8")) > _MAX_DATA_BYTES:
        data = _shrunk_data(data)
    message = str(event.get("message") or "")
    kind = str(event.get("kind") or "runtime.progress")[:80]
    status = str(event.get("status") or "")[:40]
    chunks = [message[index:index + _MAX_MESSAGE_CHARS_PER_EVENT]
              for index in range(0, len(message), _MAX_MESSAGE_CHARS_PER_EVENT)] or [""]
    # Wall-clock time lets a turn be attributed afterwards: time to first
    # token, model time per round, and the gaps between tool calls. A merged
    # delta keeps the time its first piece arrived.
    stamp = event.get("at")
    at = round(stamp if isinstance(stamp, (int, float)) and not isinstance(stamp, bool) else time.time(), 3)
    rows = [
        {"kind": kind, "message": chunk, "status": status, "data": data, "at": at}
        for chunk in chunks
    ]
    from .proofs_a_control import check_stream_frames
    check_stream_frames(event, rows)
    with path.open("a", encoding="utf-8", newline="\n") as stream:
        for row in rows:
            encoded = json.dumps(row, ensure_ascii=True, separators=(",", ":"))
            if len(encoded.encode("utf-8")) > _MAX_EVENT_LINE_BYTES:
                raise ValueError("Chat stream event exceeded the bounded frame size.")
            stream.write(encoded + "\n")


_MERGEABLE_KINDS = frozenset({"runtime.answer_delta", "runtime.reasoning_summary_delta", "runtime.thinking_delta"})
# The first text delta is delivered immediately. Later deltas are batched for
# at most 100ms. Providers send one or two words per delta; written one per line, a long
# reasoning summary became ~30k appends (~0.9 ms each on Windows) per turn.
COALESCE_SECONDS = 0.1


class StreamCoalescer:
    """Merge consecutive text deltas of one kind before they reach ``sink``.

    Any other event first flushes the pending text, so order is preserved.
    Callers flush when ``due()`` reaches zero and once more when the run ends.
    """

    def __init__(self, sink, window: float = COALESCE_SECONDS, clock=time.monotonic) -> None:
        self._sink, self._window, self._clock = sink, window, clock
        self._pending: dict[str, Any] | None = None
        self._started = 0.0
        self._source_events = deque()
        self._first_text = set()

    def _emit(self, event):
        from .proofs_a_control import check_stream_emission
        check_stream_emission(self._source_events, event)
        self._sink(event)

    def push(self, event: dict[str, Any]) -> None:
        self._source_events.append(dict(event))
        kind, message = event.get("kind"), event.get("message")
        pending = self._pending
        if (pending is not None and kind == pending["kind"] and isinstance(message, str)
                and event.get("data") == pending.get("data")
                and len(pending["message"]) + len(message) <= _MAX_MESSAGE_CHARS_PER_EVENT
                and self._clock() - self._started < self._window):
            pending["message"] += message
            return
        self.flush()
        if kind in _MERGEABLE_KINDS and isinstance(message, str):
            if message.strip() and kind not in self._first_text:
                self._first_text.add(kind)
                self._emit(event)
                return
            self._pending = {**event, "at": event.get("at", time.time())}
            self._started = self._clock()
        else:
            self._emit(event)

    def due(self) -> float | None:
        """Seconds until the pending text must be written, or None when nothing waits."""
        if self._pending is None:
            return None
        return max(0.0, self._window - (self._clock() - self._started))

    def flush_due(self) -> None:
        if self._pending is not None and self.due() == 0.0:
            self.flush()

    def flush(self) -> None:
        pending, self._pending = self._pending, None
        if pending is not None:
            self._emit(pending)


def last_stream_event(root: Path, turn_id: object, event_type: str, tail_bytes: int = 256 * 1024) -> dict[str, Any] | None:
    """The newest event whose ``data.eventType`` matches, scanning back from the end of the stream.

    Reading from the start would see only a long turn's first rounds.
    """
    path = _path(root, turn_id)
    if path is None or not path.exists():
        return None
    needle = json.dumps(event_type).encode("ascii")
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        carry = b""
        while end > 0:
            start = max(0, end - tail_bytes)
            stream.seek(start)
            block = stream.read(end - start) + carry
            lines = block.split(b"\n")
            # The first piece may be a partial line unless the block starts the file.
            carry, lines = (b"", lines) if start == 0 else (lines[0], lines[1:])
            for raw in reversed(lines):
                if needle not in raw:
                    continue
                try:
                    event = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    continue
                data = event.get("data") if isinstance(event, dict) else None
                if isinstance(data, dict) and data.get("eventType") == event_type:
                    return event
            end = start
    return None


def stream_commands(root: Path, turn_id: object) -> dict[str, str]:
    """Each command call's command line by call id, from the turn's stream.

    Turns saved before 16 Oct kept Codex command lines only here (their receipt has an empty input).
    A finished turn's stream no longer changes, so one read per file version serves every page.
    """
    return {call: facts["command"] for call, facts in stream_command_facts(root, turn_id).items()}


def stream_command_facts(root: Path, turn_id: object) -> dict[str, dict[str, Any]]:
    """Each command call's line, exit code and duration by call id, from the turn's stream.

    Receipts saved before 2 Nov dropped the exit code and duration that the stream had, so every saved command row
    read "Exit not reported · Duration not reported". The duration is Codex's own when the stream carries it, else
    the gap between the call's start and result events (``durationSource`` "transport-observed").
    """
    path = _path(root, turn_id)
    try:
        stat = path.stat() if path is not None else None
    except OSError:
        stat = None
    if stat is None:
        return {}
    return _stream_commands(str(path), stat.st_mtime_ns, stat.st_size)


# One entry per turn stream: a long chat's page names up to ~90 turns, and re-reading their streams (tens of MB) on
# every open of two long chats cost more than the small dicts kept here.
@lru_cache(maxsize=256)
def _stream_commands(path: str, _mtime_ns: int, _size: int) -> dict[str, dict[str, Any]]:
    commands: dict[str, dict[str, Any]] = {}
    started: dict[str, float] = {}
    number = lambda value: isinstance(value, (int, float)) and not isinstance(value, bool)
    try:
        with open(path, "rb") as stream:
            for raw in stream:
                if b'"command"' not in raw:
                    continue
                try:
                    row = json.loads(raw)
                    data = row.get("data")
                except (ValueError, UnicodeDecodeError, AttributeError):
                    continue
                if not (isinstance(data, dict) and isinstance(data.get("command"), str) and data["command"].strip()):
                    continue
                call = str(data.get("callId") or data.get("itemId") or "")
                if not call:
                    continue
                facts = commands.setdefault(call, {"command": data["command"]})
                at = row.get("at")
                status = str(data.get("toolStatus") or data.get("status") or "").lower()
                if status in ("started", "running", "inprogress"):
                    if number(at):
                        started.setdefault(call, float(at))
                    continue
                if number(data.get("exitCode")):
                    facts["exitCode"] = int(data["exitCode"])
                if number(data.get("durationMs")):
                    facts.update(durationMs=int(data["durationMs"]))
                    facts.pop("durationSource", None)
                elif "durationMs" not in facts and number(at) and call in started and at >= started[call]:
                    facts.update(durationMs=round((float(at) - started[call]) * 1000), durationSource="transport-observed")
    except OSError:
        return {}
    return commands


def stream_compactions(root: Path, turn_id: object) -> list[dict[str, Any]]:
    """Each Native compaction this turn completed, in order, with the provider-reported input tokens of the last
    model call before it (``beforeTokens``) and of the first call after it (``afterTokens``, None until reported).

    Read from the turn's own stream (context.compaction.completed / .measured events), cached per file version.
    """
    path = _path(root, turn_id)
    try:
        stat = path.stat() if path is not None else None
    except OSError:
        stat = None
    if stat is None:
        return []
    return [dict(row) for row in _stream_compactions(str(path), stat.st_mtime_ns, stat.st_size)]


@lru_cache(maxsize=64)
def _stream_compactions(path: str, _mtime_ns: int, _size: int) -> tuple[dict[str, Any], ...]:
    count = lambda value: value if type(value) is int and value > 0 else None
    rows: list[dict[str, Any]] = []
    try:
        with open(path, "rb") as stream:
            for raw in stream:
                if b'"context.compaction.' not in raw:
                    continue
                try:
                    data = json.loads(raw).get("data")
                except (ValueError, UnicodeDecodeError, AttributeError):
                    continue
                kind = data.get("eventType") if isinstance(data, dict) else None
                if kind == "context.compaction.completed":
                    rows.append({"beforeTokens": count(data.get("beforeTokens")), "afterTokens": None})
                elif kind == "context.compaction.measured" and rows and rows[-1]["afterTokens"] is None:
                    rows[-1] = {"beforeTokens": count(data.get("beforeTokens")), "afterTokens": count(data.get("afterTokens"))}
    except OSError:
        return ()
    return tuple(rows)


_KEEP_NEEDLES = (b'"runtime.answer_', b'"runtime.tool"', b'"runtime.progress"', b'"runtime.user_steer"',
                 b'"runtime.reasoning_summary_delta"', b'"runtime.done"')
_KEPT_SEGMENTS = 400
_KEPT_TEXT = 4000
_KEPT_TOOL_TEXT = 2000


def stream_turn_record(root: Path, turn_id: object, *, segments: bool = False) -> dict[str, Any]:
    """What a turn's own stream says the model already gave: ``parts`` (its answers, chat_message_events.AnswerParts)
    and, with ``segments``, its activity in receipt form (answers, reasoning and tool rows, bounded) for a turn whose
    worker died before it saved anything. ``done`` is the stream's closing status, or None while it never closed;
    ``replied`` says that the final reply had fully arrived and nothing was worked on after it."""
    from .chat_message_events import AnswerParts, is_continuation, reply_finished
    path = _path(Path(root), turn_id)
    record: dict[str, Any] = {"parts": [], "segments": [], "done": None, "events": 0, "replied": False}
    if path is None or not path.is_file():
        return record
    reader = AnswerParts()
    rows: list[dict[str, Any]] = []
    message: dict[str, Any] | None = None
    reasoning: dict[str, Any] | None = None
    identity = ""
    reasoning_item = ""
    numbers = {"message": 0, "reasoning": 0}

    def clip(value: Any, limit: int) -> Any:
        return value[:limit] if isinstance(value, str) else value

    try:
        with path.open("rb") as stream:
            for raw in stream:
                if not any(needle in raw for needle in _KEEP_NEEDLES):
                    continue
                try:
                    event = json.loads(raw)
                except (ValueError, UnicodeDecodeError):
                    continue
                if not isinstance(event, dict):
                    continue
                kind = str(event.get("kind") or "")
                if kind == "runtime.progress" and not is_continuation(event):
                    continue
                record["events"] += 1
                reader.feed(event)
                record["replied"] = reply_finished(record["replied"], kind, event["data"] if isinstance(event.get("data"), dict) else {})
                if kind == "runtime.done":
                    record["done"] = str(event.get("status") or "finished")
                if not segments:
                    continue
                data = event.get("data") if isinstance(event.get("data"), dict) else {}
                if kind in ("runtime.answer_start", "runtime.answer_delta"):
                    reasoning = None
                    supplied = any(key in data for key in ("responseId", "itemId", "outputIndex"))
                    next_identity = json.dumps([data.get("responseId"), data.get("itemId"), data.get("outputIndex")]) if supplied else identity
                    if next_identity != identity or message is None:
                        identity, message = next_identity, None
                    if kind == "runtime.answer_delta" and event.get("message"):
                        if message is None:
                            numbers["message"] += 1
                            message = {"kind": "assistant_message", "id": f"message-{numbers['message']}", "text": ""}
                            rows.append(message)
                        message["text"] += str(event["message"])
                elif kind == "runtime.reasoning_summary_delta" and event.get("message"):
                    message = None
                    item_id = str(data.get("itemId") or "")
                    if reasoning is not None and item_id and reasoning_item and item_id != reasoning_item:
                        reasoning = None  # the provider's next reasoning item is its own step
                    reasoning_item = item_id or reasoning_item
                    if reasoning is None:
                        numbers["reasoning"] += 1
                        reasoning = {"kind": "reasoning_summary", "id": f"reasoning-{numbers['reasoning']}", "text": ""}
                        rows.append(reasoning)
                    if len(reasoning["text"]) < _KEPT_TEXT:
                        reasoning["text"] += str(event["message"])[:_KEPT_TEXT - len(reasoning["text"])]
                elif kind == "runtime.tool":
                    message = reasoning = None
                    rows.append({"kind": "runtime.tool", "data": {key: clip(value, _KEPT_TOOL_TEXT) for key, value in data.items()
                                                                  if key in ("tool", "callId", "itemId", "toolStatus", "status",
                                                                             "input", "output", "error", "command", "eventType")}})
                elif kind == "runtime.user_steer":
                    message = reasoning = None
    except OSError:
        return record
    record["parts"] = reader.parts()
    if segments:
        record["segments"] = [row for row in rows if row.get("kind") != "assistant_message" or row["text"].strip()][-_KEPT_SEGMENTS:]
    return record


def read_chat_stream(root: Path, turn_id: object, cursor: object = 0) -> dict[str, Any]:
    path = _path(root, turn_id)
    if path is None:
        raise ValueError("Invalid chat turn id.")
    if not path.exists():
        return check_read_snapshot(turn_id, 0, b"", {"events": [], "cursor": 0, "ready": False}, ready=False)
    try:
        offset = max(0, int(cursor or 0))
    except (TypeError, ValueError) as exc:
        raise ValueError("Invalid chat stream cursor.") from exc
    with path.open("rb") as stream:
        stream.seek(0, 2)
        size = stream.tell()
        if offset > size:
            offset = 0
        stream.seek(offset)
        chunk = stream.read(_MAX_READ_BYTES)
    complete = chunk.rfind(b"\n")
    if complete < 0:
        return check_read_snapshot(turn_id, offset, chunk, {"events": [], "cursor": offset, "ready": True})
    rows = []
    for raw in chunk[:complete + 1].splitlines():
        try:
            event = json.loads(raw)
        except (ValueError, UnicodeDecodeError):
            continue
        if isinstance(event, dict):
            rows.append(event)
    return check_read_snapshot(turn_id, offset, chunk, {"events": rows, "cursor": offset + complete + 1, "ready": True})
