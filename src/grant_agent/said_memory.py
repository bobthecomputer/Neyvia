"""Words the person said, handed to every new chat whichever agent runs it (PRODUCT-NEEDS N6, N7, N8, N39).

Two of Neyvia's stores hold lines the person said:
* memories (cue_memory): what the finished-turn capture quoted from the person's own message (memory_capture: a
  preference, fact or decision with captureEvidence.quote), and what the person wrote or edited themselves
  (Memory panel, ``/remember --share``). Only active, unexpired memories allowed in agent context count;
* stated learned rules (learned_rules.state, for example a preference given to atlas.add). One whose words were never
  found in the person's own messages, or that an agent noted, is handed over under a heading that says so.

At the start of a turn the broker hands the lines this chat has not had yet to the agent, the same text for Claude
Code, Codex, Antigravity (Gemini), Neyvia's own agent and every other harness (begin_turn), and shows them in the chat
as one row: 'From your memory: "Gran only reads French" · said by you, Wed 9 Dec, in a Claude chat'. The row shows the
person's words only: a captured line shows its verbatim quote, never the extractor's paraphrase, and a stated rule is
shown as a rule the person set, never as words they said. When the capture keeps a new line, the chat it was said in
gets a "Saved to your memory" row (note_saved), so nothing is remembered silently.

The rows are persisted chat items beside the intent brief's cards (intent_brief.decorate_page puts them back into
every read and moves them with a new chat's id); a line counts as handed to a chat once its row is there.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import logging
import re
from typing import Any

from .search_words import pieces, plain, unspaced

log = logging.getLogger(__name__)

MAX_LINES = 8            # lines handed to one chat at once; the rest follow on its next turn
MAX_WORDS = 240          # characters of one line's words
SAID_KINDS = ("preference", "fact", "pitfall", "decision")
PERSON_SOURCES = ("user_action", "user_turn")  # the Memory panel and /remember in chat, both typed by the person
PROVIDERS = {"claude": "Claude", "codex": "Codex", "opencode-go": "OpenCode", "gemini": "Gemini", "antigravity": "Gemini"}
_STATED = re.compile(r"^X forgetting what the person always wants(?: \([^)]*\))?: ")
_WORD = re.compile(r"[^\W\d_]{3,}", re.UNICODE)
ITEM_PREFIX = "memory-handover:"
SAVED_PREFIX = "memory-saved:"
ORIGINS = {"agent": "noted by an agent", "neyvia": "came with Neyvia"}  # wishes that are not the person's own words


def _clip(text: Any) -> str:
    words = " ".join(str(text or "").split())
    return words if len(words) <= MAX_WORDS else words[:MAX_WORDS - 1].rstrip() + "…"


def _when(value: Any) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def day(value: Any) -> str:
    """'Wed 9 Dec' in this PC's time zone; '' when the time is unknown."""
    stamp = _when(value)
    if stamp is None:
        return ""
    local = stamp.astimezone()
    return f"{local:%a} {local.day} {local:%b}"


def _key(identity: str, words: str) -> str:
    return hashlib.sha256(f"{identity}\n{words}".encode("utf-8")).hexdigest()[:16]


def memory_line(row: dict[str, Any], current: str | None = None, *, for_person: bool = False) -> dict[str, Any] | None:
    """One memory as a said line, or None when it is not the person's own words or may not reach an agent
    (``for_person``: only the person sees it, so one that stays on this PC counts too)."""
    if not isinstance(row, dict) or row.get("status") != "active" or (row.get("exportPolicy") != "provider" and not for_person) \
            or row.get("kind") not in SAID_KINDS:
        return None
    if row.get("expiresAt") and current and str(row["expiresAt"]) <= current:
        return None
    from .memory_facts import needs_checking
    provenance = row.get("provenance") or {}
    evidence = row.get("captureEvidence") or {}
    from .cue_memory import auto_lesson
    if row["kind"] == "pitfall" and (auto_lesson(row) or
                                     (provenance.get("origin") or {}).get("kind") == "chat_capture"):
        if not for_person:
            return None  # only on a matching step, including after an owner edit
        if auto_lesson(row):
            # A historical save receipt should not preserve the old advice after
            # the owner edits or forgets it. The live text belongs in Memory.
            words = _clip(row["key"])
            at = evidence.get("at")
            return {"key": _key(str(row.get("id")), words), "id": str(row.get("id")), "words": words,
                    "said": False, "lesson": True, "by": "agent", "at": at, "day": day(at), "via": ORIGINS["agent"],
                    "source": "memory", "revision": row.get("revision"), "aged": False, "scope": "project"}
    if provenance.get("kind") == "chat_capture" and isinstance(evidence.get("quote"), str) and evidence["quote"].strip():
        # The quote is the person's exact words, checked against their message; the content is a model's summary.
        provider = PROVIDERS.get(str(evidence.get("provider") or ""), "")
        words, at = evidence["quote"], evidence.get("at")
        via = f"in a {provider} chat" if provider else "in a chat"
    elif provenance.get("kind") in PERSON_SOURCES and (row.get("confidence") or {}).get("basis") == "explicit-user" \
            and str(row.get("content") or "").strip():
        words, at = row["content"], row.get("observedAt") or row.get("updatedAt")
        via = "in Memory" if provenance.get("kind") == "user_action" else "in a chat"
    else:
        return None  # agent-written, derived (brief, map, learned rules wall) or unquoted: never shown as the person's
    words = _clip(words)
    return {"key": _key(str(row.get("id")), words), "id": str(row.get("id")), "words": words, "said": True,
            "at": at, "day": day(at), "via": via, "source": "memory", "revision": row.get("revision"), "aged": needs_checking(row),
            "scope": "everywhere" if evidence.get("scope") == "global" else "project"}


def rule_line(rule: dict[str, Any]) -> dict[str, Any] | None:
    """A stated learned rule: in force for every chat, shown as a rule the person set (atlas or an agent wrote the
    wording down, so it is not presented as their words). `by` says whose wish it is (learned_rules.origin)."""
    if not isinstance(rule, dict) or rule.get("kind") not in ("stated", "noted") or rule.get("status") != "active":
        return None
    from .learned_rules import origin
    words = _clip(_STATED.sub("", str(rule.get("cl") or "")))
    if not words:
        return None
    by = origin(rule)
    source = next((row.get("quote") for row in rule.get("sources", []) if isinstance(row, dict) and row.get("quote")
                   and row.get("chat")), "") if by == "person" else ORIGINS[by]
    at = rule.get("firstSeen")
    return {"key": _key(str(rule.get("id")), words), "id": str(rule.get("id")), "words": words, "said": False, "by": by,
            "at": at, "day": day(at), "via": "" if source in ("", "the person") else _clip(source)[:80],
            "source": "rule", "scope": "everywhere" if rule.get("scope", "pc") == "pc" else "project"}


def collect(root: Any, cwd: Any, context: Any = None) -> list[dict[str, Any]]:
    """Every said line in force for a chat in ``cwd``: memories of its project and the person's general ones (when a
    memory context is known), then stated rules. Unranked; nothing is written."""
    found: list[dict[str, Any]] = []
    if context is not None:
        from .cue_memory import CueMemoryStore, now
        current = now()
        store = CueMemoryStore(context)
        rows = store.snapshot(limit=10000)["memories"]
        try:
            rows = rows + store.general_snapshot()["memories"]
        except Exception:  # noqa: BLE001 - general preferences are optional
            log.info("General preferences unavailable for said lines")
        from .chat_reading import readable_memories
        rows = readable_memories(context, rows)[0]
        seen = set()
        for row in rows:
            line = memory_line(row, current)
            if line and line["id"] not in seen:
                seen.add(line["id"])
                found.append(line)
    from .learned_rules import active
    found.extend(line for line in (rule_line(rule) for rule in active(root, scope=str(cwd) if cwd else "pc")) if line)
    return found


def _terms(text: str) -> set[str]:
    return {word.casefold().rstrip("s") for word in _WORD.findall(plain(text))} | {word for word in pieces(text) if unspaced(word)}


def rank(lines: list[dict[str, Any]], message: str = "") -> list[dict[str, Any]]:
    """Lines that share words with the message first, then the person's words before rules, newest first."""
    asked = _terms(message)
    def order(line):
        stamp = _when(line.get("at"))
        return (-len(asked & _terms(line["words"])), not line["said"], -(stamp.timestamp() if stamp else 0), line["key"])
    return sorted(lines, key=order)


def _origin(line: dict[str, Any], who: str) -> str:
    when = f", {line['day']}" if line["day"] else ""
    where = f", {line['via']}" if line["via"] else ""
    if line["said"]:
        return f"said by {who}{when}{where}"
    if line.get("by") in ORIGINS:
        return f"a standing rule{when}{where}"
    return f"a standing rule {who} set{when}{where}"


def block(lines: list[dict[str, Any]]) -> str:
    """The text an agent gets: the person's words, each with who said it and when. "" for none."""
    rows = [(f'- "{line["words"]}" ({_origin(line, "the person")}; memory {line["id"]})',
             "others" if line.get("by") in ORIGINS else "aged" if line.get("aged") else "theirs") for line in lines]
    theirs, aged, others = ("\n".join(row for row, group in rows if group == wanted) for wanted in ("theirs", "aged", "others"))
    return "\n\n".join(part for part in (theirs and (
        "Standing words from the person, kept in Neyvia's memory from earlier chats (with any agent). Follow them "
        "unless the person says otherwise in this chat; the person edits or forgets a line in Neyvia's Memory panel.\n"
        + theirs), aged and (
        "Said by the person earlier, on something that changes by itself, so it may be out of date. Check it before you "
        "rely on it.\n" + aged), others and (
        "Standing rules the person did not write themselves, from Neyvia's memory. What the person asks in this chat "
        "comes first; the person forgets a line in Neyvia's Memory panel.\n" + others)) if part)


def row_text(lines: list[dict[str, Any]], *, saved: bool = False) -> str:
    """The row's one plain line (also what a client without the memory row shows)."""
    more = f" · {len(lines) - 1} more" if len(lines) > 1 else ""
    if saved and lines[0].get("lesson"):
        return f"Saved a project lesson in Memory — {lines[0]['words']}{more}"
    label = "Saved to your memory" if saved else "From your memory"
    return f"{label}: “{lines[0]['words']}” · {_origin(lines[0], 'you')}{more}"


def _public(line: dict[str, Any]) -> dict[str, Any]:
    return {key: line[key] for key in ("key", "id", "words", "said", "by", "at", "day", "via", "scope", "lesson") if key in line}


def delivered(root: Any, session_id: str, run_id: str = "") -> set[str]:
    """Keys of the lines this chat has already been handed (its memory rows). Not those of ``run_id`` itself: a turn that
    begins again after a restart had prepared them, but its agent got nothing."""
    from .intent_brief import read_record
    keys: set[str] = set()
    for row in read_record(session_id, root).get("reports", []):
        if isinstance(row, dict) and str(row.get("id", "")).startswith(ITEM_PREFIX) and row["id"] != ITEM_PREFIX + run_id:
            keys.update(line.get("key") for line in ((row.get("data") or {}).get("memoryHandover") or {}).get("lines", []))
    return keys


def handed(root: Any, session_id: str) -> list[dict[str, Any]]:
    """The memories whose words this chat was handed as said lines, and when."""
    from .intent_brief import read_record
    return [{"id": line["id"], "at": row.get("at")} for row in read_record(session_id, root).get("reports", [])
            if isinstance(row, dict) and str(row.get("id", "")).startswith(ITEM_PREFIX)
            for line in ((row.get("data") or {}).get("memoryHandover") or {}).get("lines", [])
            if isinstance(line, dict) and str(line.get("id", "")).startswith("mem_")]


def persist(root: Any, session_id: str, item: dict[str, Any]) -> dict[str, Any]:
    """Keep a memory row with the chat's other Neyvia rows (intent cards), so reads and a new chat id keep it."""
    from .durability import atomic_write_json, file_transaction
    from .intent_brief import path_for, read_record
    path = path_for(session_id, root)
    with file_transaction(path):
        record = read_record(session_id, root)
        rows = [row for row in record.get("reports", []) if row.get("id") != item["id"]] + [item]
        record["reports"] = rows[-24:]
        atomic_write_json(path, record)
    return item


def _seq(session_id: str) -> int:
    from .intent_brief import _CHAT_CACHE
    return max((row.get("seq", 0) for row in _CHAT_CACHE.get(session_id, []) if isinstance(row.get("seq"), int)), default=0) + 1


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _via_mod(root: Any, run: Any) -> bool:
    if run.data.get("app") != "claude-code":
        return False
    from .claude_code_mods import mod_active
    from .claude_code_host import mod_loaded
    from .connected_sessions.claude_items import parse_identity
    try:
        raw = parse_identity(run.data.get("sessionId") or "")
    except ValueError:
        raw = None
    return bool(mod_active() and mod_loaded(root, raw))


def begin_turn(broker: Any, run: Any, asked: str, message: str, cwd: Any) -> str:
    """Hand the said lines this chat has not had yet to its agent and show them as one row. Returns the message the
    provider gets. A Claude Code chat with the Neyvia mod gets the lines as mod context, like memory recall, so the
    person's typed text stays exactly as typed there."""
    if not cwd:
        return message
    session = run.data.get("sessionId") or run.data.get("pendingSessionId")
    if not session:
        return message
    lines = rank(collect(broker.root, cwd, getattr(run, "memory_context", None)), asked)
    had = delivered(broker.root, session, run.data["runId"])
    fresh = [line for line in lines if line["key"] not in had][:MAX_LINES]
    run.data["saidLines"] = {"inForce": len(lines), "handed": len(fresh)}
    if not fresh:
        return message
    given = [{"id": line["id"], "revision": line["revision"]} for line in fresh if line["source"] == "memory"]
    if given:  # written down before they are handed over: the chat closes when the person takes one back
        from .cue_memory import CueMemoryStore, patiently
        patiently(lambda: CueMemoryStore(run.memory_context).record_given([session, run.data["runId"]], given), seconds=5)
    text = block(fresh)
    item = {"id": ITEM_PREFIX + run.data["runId"], "seq": _seq(session), "kind": "notice", "at": _now(),
            "data": {"text": row_text(fresh), "level": "info",
                     "memoryHandover": {"lines": [_public(line) for line in fresh], "app": run.data.get("app")}}}
    persist(broker.root, session, item)
    broker._publish({"type": "item.added", "sessionId": session, "runId": run.data["runId"], "item": item})
    if _via_mod(broker.root, run):
        from .claude_code_host import note_memory
        note_memory(run.data["runId"], text)
        return message
    # Wrapped so titles, "Story so far" and the shown message keep only what the person typed
    # (memory_recall.visible_chat_text strips the packet).
    return "<neyvia-said>\n" + text + "\n</neyvia-said>\n\n" + message


def pack_lines(backend: Any, user: str, cwd: Any, source_id: str = "") -> list[str]:
    """Said memories for an outside agent's pack_context, in the standing-line form learned_rules.lines uses (stated
    rules are already among those)."""
    from .neyvia_memory_tools import agent_scope
    from .cue_memory import CueMemoryStore, now
    from .chat_reading import readable_memories
    context = agent_scope(backend, user, str(cwd), source_id)
    store = CueMemoryStore(context)
    current, found = now(), []
    for row in readable_memories(context, store.snapshot(limit=10000)["memories"] + store.general_snapshot()["memories"])[0]:
        line = memory_line(row, current)
        if line:
            found.append(line)
    out, kept = [], rank(found)[:MAX_LINES]
    if source_id:
        store.record_given([source_id], [{"id": line["id"], "revision": line["revision"]} for line in kept])
    for line in kept:
        where = ", ".join(part for part in (line["via"], line["day"]) if part)
        check = "; may be out of date, check before relying on it" if line["aged"] else ""
        out.append(f'{line["words"]} [said by the person ({where}); memory {line["id"]}{check}]')
    return list(dict.fromkeys(out))


def note_saved(root: Any, chat: str, rows: list[dict[str, Any]], backend: Any = None) -> dict[str, Any] | None:
    """The capture kept new lines from this chat: say so in the chat they were said in, with the words."""
    lines = [line for line in (memory_line(row, for_person=True) for row in rows) if line]
    if not lines or not chat:
        return None
    from .intent_brief import _CHAT_CACHE
    if chat not in _CHAT_CACHE:
        return None  # no page of this chat was read here, so its order is unknown; the Memory panel still shows it
    item = {"id": SAVED_PREFIX + _key(chat, "|".join(line["key"] for line in lines)), "seq": _seq(chat),
            "kind": "notice", "at": _now(),
            "data": {"text": row_text(lines, saved=True), "level": "info",
                     "memoryHandover": {"lines": [_public(line) for line in lines], "saved": True}}}
    persist(root, chat, item)
    if backend is not None:
        try:
            from .connected_sessions.broker import broker_for
            broker_for(root, backend)._publish({"type": "item.added", "sessionId": chat, "item": item})
        except Exception:  # noqa: BLE001 - the row shows on the next read
            log.info("Saved-memory row not published live")
    return item
