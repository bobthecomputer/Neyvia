"""What an agent that uses Neyvia's tools may learn of the other chats, by the rule in ``chat_sharing``.

Many tools speak of other chats: what runs now, who holds which files, missions, published files, questions that wait.
``shown`` takes such an answer and leaves, of every row about a chat the asking model may not read, only the plain facts
that let agents work beside each other: which chat it is, its state, the files it holds. It says once how many and why.
``why_not`` answers for one chat that an agent opens, ``why_not_sent`` for a message an agent sends to another chat.

The person is never asked here, and a chat always reads itself. A helper's work order and its answer are one piece of work
with the chat that started it, so they keep going between the two; what else the helper did follows the rule.
"""
from __future__ import annotations

import os
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

from .chat_sharing import LOCAL, UNKNOWN, _file_models, _kept_kind, _recorded, app_of, asking_chat, asking_reader, kept_from, \
    places, places_now, reader_in, rules
from .state_recovery import database_address

WHY = {"here": "the person keeps everything on this computer", "local": "that chat used a model on this computer",
       "company": "that chat is with another company's model, and sharing chats between companies is off",
       "unplaced": "Neyvia cannot tell where that chat's model runs"}
_COUNTED = {"local": "used a model on this computer", "company": "with another company's model, and sharing chats between companies is off",
            "unplaced": "of which Neyvia cannot tell where the model runs"}
_NOT_SENT = {"here": WHY["here"], "local": "your chat used a model on this computer, so what it says stays here", "company": WHY["company"],
             "unplaced": "Neyvia cannot tell where your chat's model runs"}

# The tools whose answers list or open what other chats do. A helper's rows keep the title its own chat gave it.
_LISTS = frozenset({
    "activity", "state", "work.list", "work.claim", "claude.runs", "claude.sessions", "agents.state", "agents.overview",
    "agents.switched_on", "sidebar.state", "session.cluster", "attention.list", "attention.feed",
    "attention.wait", "reports.morning", "taskloop.runs", "artifact.list", "artifact.get", "artifact.open", "scoreboard.show",
    "agentview.state", "agentview.frames", "cua.state", "cua.log", "feedback.get", "lessons.list", "feelings.board", "watch.list",
    "conversation.list", "conversation.search", "context.retrieve", "orchestration.graph", "waiting.decisions", "reports.brief",
    "schedule.list", "timer.list", "job.list", "devices.network"})
# Work that a chat starts and whose result comes back to it: its own helpers' rows stay whole there.
_WORK = ("nightshift.", "mission.", "autopilot.", "conductor.", "parallel.", "workflow.run")
# A search leaves such chats out altogether: a row without its words would still say that the words searched for are there.
_SEARCHES = frozenset({"conversation.search", "context.retrieve"})
_NOT_SEARCHED = "Chats that your model may not read are never among these results. The person can search them on the screen."
# Texts written from many rows at once: with one of the rows held back they would still tell it.
_WRITTEN = {"nightshift.recap": (("text",), ("review", "risks"))}
_CHAT_KEYS = ("sessionId", "chatId", "conversationId", "chat", "session", "ownerChat")
_FACTS = ("ok", "id", *_CHAT_KEYS, "runId", "app", "harness", "agent", "state", "status", "kind", "model", "at", "since", "startedAt",
          "updatedAt", "createdAt", "observedAt", "lastActivityAt", "endedAt", "stale", "background", "parentId")
_UUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")
_NATIVE = re.compile(r"conversation_[0-9a-f]{32}|mod_[0-9a-f]{32}")


def _rows(root: Any, name: str, query: str, values: tuple) -> list[tuple]:
    from .ui_command_bus import state_root
    path = state_root(Path(root)) / ".agent_control" / name
    if not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
            return db.execute(query, values).fetchall()
    except sqlite3.Error:
        return []


def _chat_of_run(root: Any, run: str) -> str:
    found = _rows(root, "connected_chats.sqlite3", "SELECT session_key FROM connected_session_runs WHERE run_id=?", (run,))
    return str(found[0][0] or "") if found else ""


def _known_as(root: Any, name: str) -> str:
    """The one chat with a turn in Neyvia that its own program calls this, "" for none or more than one."""
    found = _rows(root, "connected_chats.sqlite3", "SELECT DISTINCT session_key FROM connected_session_runs WHERE substr(session_key, -length(?))=?",
                  (":" + name, ":" + name))
    return str(found[0][0]) if len(found) == 1 else ""


def chat_named(root: Any, value: Any, app: str = "", *, sure: bool = False) -> str:
    """The full id of the chat this value names, "" when it names none. ``app`` is the program the row speaks of. ``sure``:
    the value stands where only a chat's id stands, so one that nothing here knows still counts as a chat."""
    from .connected_sessions.registry import APPS, FIRST_TURN_PREFIX, make_session_id, parse_session_id
    from .external_chat_inventory import _host
    from .harness_mod_sessions import shown_id
    if not isinstance(value, str) or not value:
        return ""
    text = value.removeprefix("chat:")
    parsed = parse_session_id(text)
    if parsed:
        if parsed[2].startswith("pending:"):  # a chat that has only begun; its first run knows it by now
            return _chat_of_run(root, parsed[2].removeprefix("pending:")) or text
        return shown_id(text)
    if text.startswith(FIRST_TURN_PREFIX):
        return _chat_of_run(root, text.removeprefix(FIRST_TURN_PREFIX))
    if _NATIVE.fullmatch(text):
        return shown_id(make_session_id("neyvia", _host()["deviceId"], text))
    if not _UUID.fullmatch(text):
        return _known_as(root, text) if sure else ""
    if app in APPS:
        return make_session_id(app, _host()["deviceId"], text)
    if not sure:
        return ""  # a mission or a file has such an id too
    if known := _known_as(root, text):
        return known
    from .chat_sharing import _chat_files
    name = next((name for name in ("claude-code", "codex") if text in _chat_files(name, {text})), "claude-code")
    return make_session_id(name, _host()["deviceId"], text)


def asking(root: Any) -> dict[str, str] | None:
    """The chat whose agent asks now, as ``chat_sharing.asking_chat`` knows it; {} for an agent nothing names, None when it
    is the person, or Neyvia at work for nobody in particular."""
    chat = asking_chat(root)
    if chat:
        return chat
    from .connected_sessions.authors import current_sender
    from .neyvia_agentview import AGENT_CLIENT
    client = AGENT_CLIENT.get() or {}
    if client.get("chatId"):
        if name := chat_named(root, str(client["chatId"]), str(client.get("app") or ""), sure=True):
            return {"session_id": name}
    sender = current_sender()
    if sender.author != "person" and (name := chat_named(root, sender.identity, sure=True)):
        return {"session_id": name}
    return {} if client.get("chatId") or sender.author != "person" and sender.channel in {"mcp", "claude-plugin", "harness-pack"} else None


def _own(root: Any, chat: dict[str, str]) -> set[str]:
    """Every id of the asking chat itself: an outside chat also has the one it reports under, and a Kimi or Grok chat the
    one it has in Neyvia's own store."""
    from .connected_sessions.registry import chat_names
    from .harness_mod_sessions import merged_into, shown_id
    name = chat.get("session_id") or ""
    return {name, shown_id(name), *merged_into(name), *chat_names(name)} if name else set()


def _started(root: Any, child: str, own: set[str]) -> bool:
    """Whether one of the chats in ``own`` started this chat."""
    from .connected_sessions.registry import parse_session_id
    if not own:
        return False
    found = _rows(root, "connected_chats.sqlite3", "SELECT DISTINCT json_extract(data,'$.parentSessionId') FROM connected_session_runs WHERE session_key=?", (child,))
    if app_of(child) not in ("codex", "claude-code"):
        found += _rows(root, "crashproof.sqlite3", "SELECT json_extract(metadata_json,'$.parentSessionId') FROM conversations WHERE conversation_id=?",
                       ((parse_session_id(child) or ("", "", ""))[2],))
    return any(row[0] and ({str(row[0]), chat_named(root, str(row[0]), "neyvia")} & own) for row in found)


def one_work(root: Any, other: str) -> bool:
    """Whether the asking chat started this chat, or was started by it."""
    chat = asking(root) or {}
    own = _own(root, chat)
    return bool(own) and (_started(root, other, own) or any(_started(root, name, {other}) for name in own))


def is_helper(root: Any, other: str) -> bool:
    """Whether the asking chat started this chat."""
    return _started(root, other, _own(root, asking(root) or {}))


def kept(root: Any, chats: Iterable[str], chat: dict[str, str] | None = None) -> dict[str, str]:
    """For each of these chats which part of the rule keeps it from ``chat``, or from whoever asks now; "" when nothing does."""
    chats = set(chats)
    chat = asking(root) if chat is None else chat
    if chat is None or not chats:
        return dict.fromkeys(chats, "")
    from .main_chat import is_main
    own = _own(root, chat)
    if any(is_main(root, name) for name in own):
        own |= {name for name in chats if is_main(root, name)}
    to = asking_reader(root, chat)
    unnamed = {LOCAL: "" if to == LOCAL else "local"} if LOCAL in chats else {}  # made_in: a chat here that no id names
    return {**dict.fromkeys(chats & own, ""), **kept_from(root, to, chats - own - {LOCAL}), **unnamed}


def why_not(root: Any, chat: str) -> str:
    """Why the agent that asks now may not read this chat, in one plain sentence; "" when it may."""
    kind = kept(root, [chat])[chat]
    return f"your model may not read it, because {WHY[kind]}. The person can read it on the screen." if kind else ""


def why_not_sent(root: Any, target: str) -> str:
    """Why words of the chat that asks now may not go to this other chat, in one plain sentence; "" when they may. The Main
    chat is where the person directs their other chats, so it also writes to chats of another company."""
    from .main_chat import is_main
    chat = asking(root)
    if chat is None or target in _own(root, chat) or one_work(root, target):
        return ""
    to, name = reader_in(root, target), chat.get("session_id") or ""
    if to == LOCAL:
        return ""
    only_here, shared = rules(root)
    found = ran(root, chat)
    kind = "here" if only_here else "" if not chat and shared else _kept_kind(to, found, shared)
    if not kind or kind == "company" and is_main(root, name):
        return ""
    return f"This message was not sent: {_NOT_SENT[kind]}. The person can pass it on themselves."


def stays_here(root: Any, session: Any) -> bool:
    """Whether what this chat said may only be read on this PC, by everything saved of it."""
    chat = chat_named(root, session, sure=True)
    return bool(chat) and (rules(root)[0] or not ran(root, {"session_id": chat}).isdisjoint({LOCAL, UNKNOWN}))


def told(kinds: Iterable[str]) -> str:
    """How many chats are listed without their words, and why, naming none; "" for none."""
    tally = Counter(kind for kind in kinds if kind)
    n = sum(tally.values())
    if not n:
        return ""
    why = WHY["here"] if tally["here"] else "; ".join(f"{tally[kind]} {words}" for kind, words in _COUNTED.items() if tally[kind])
    return (f"{n} {'chat is' if n == 1 else 'chats are'} listed here without {'its' if n == 1 else 'their'} words because your model may not "
            f"read {'it' if n == 1 else 'them'}: {why}. The person sees {'it' if n == 1 else 'them'} on the screen. When a question needs what "
            "is left out, say that you were not shown it.")


def _named_in(root: Any, row: dict[str, Any], known: dict[tuple, str]) -> set[str]:
    """Every chat this row is about: the ones it names, and the one its run belongs to."""
    app = str(row.get("app") or row.get("harness") or "")
    found = set()
    for key in (*_CHAT_KEYS, "id", "runId"):
        value = row.get(key)
        if isinstance(value, str) and value:
            place = value, app, key in _CHAT_KEYS, key == "runId", (key, value) == ("ownerChat", LOCAL)
            if place not in known:
                known[place] = LOCAL if place[4] else _chat_of_run(root, value) if place[3] else chat_named(root, value, app, sure=place[2])
            found.add(known[place])
    return found - {""}


def held(root: Any, session: str, rows: Iterable[Any], chat: dict[str, Any] | None = None) -> list[bool]:
    """Which of these rows a Claude Code chat (or ``chat``) gets without their words, when Neyvia tells it by itself what goes on."""
    from .connected_sessions.claude_items import session_identity
    rows, known = [row if isinstance(row, dict) else {} for row in rows], {}
    named = [_named_in(root, row, known) for row in rows]
    kinds = kept(root, set().union(*named), chat or {"session_id": chat_named(root, session) or session_identity(session)})
    return [any(kinds[chat] for chat in chats) for chats in named]


def _facts(row: dict[str, Any], title: bool) -> dict[str, Any]:
    """What is left of a row about a chat that is held back. A text with a space in it is somebody's words."""
    left = {key: row[key] for key in _FACTS if key in row and not isinstance(row[key], (dict, list))
            and (key == "agent" or not isinstance(row[key], str) or not re.search(r"\s", row[key]))}
    if isinstance(row.get("files"), list) and "intent" in row:  # a claim on the work board: others must keep off these files
        left["files"] = row["files"]
    if title and row.get("title"):
        left["title"] = row["title"]
    return left


def shown(root: Any, tool: str, answer: Any) -> Any:
    """What a tool answered, as the agent that asked may read it."""
    tool = tool.removeprefix("neyvia.")
    work = tool.startswith(_WORK)
    if not isinstance(answer, (dict, list)) or not (work or tool in _LISTS or tool.startswith("atlas.")) or asking(root) is None:
        return answer
    known: dict[tuple, str] = {}
    chats: set[str] = set()

    def look(part: Any) -> None:
        if isinstance(part, dict):
            chats.update(_named_in(root, part, known))
            for key, value in part.items():
                if str(key).startswith("external:"):
                    chats.add(chat_named(root, key))
                look(value)
        elif isinstance(part, list):
            for value in part:
                look(value)
    look(answer)
    if tool in _SEARCHES and asking_reader(root, asking(root)) != LOCAL:
        answer = {**answer, "notShown": _NOT_SEARCHED}
    kinds = {chat: kind for chat, kind in kept(root, chats).items() if kind}
    helpers = {chat for chat in kinds if is_helper(root, chat)}
    if work:
        kinds = {chat: kind for chat, kind in kinds.items() if chat not in helpers}
    if not kinds:
        return answer
    left_out: set[str] = set()

    def clean(part: Any, key: Any = "") -> Any:
        if isinstance(part, dict):
            about = _named_in(root, part, known) | ({chat_named(root, key)} if str(key).startswith("external:") else set())
            if held := about & kinds.keys():
                left_out.update(held)
                return _facts(part, held <= helpers)
            rest = {}
            for name, value in part.items():
                chat = chat_named(root, name) if str(name).startswith("external:") and not isinstance(value, dict) else ""
                if chat in kinds:
                    left_out.add(chat)
                else:
                    rest[name] = clean(value, name)
            return rest
        if isinstance(part, list) and tool in _SEARCHES:
            part = [value for value in part if not (isinstance(value, dict) and _named_in(root, value, known) & kinds.keys())]
        return [clean(value) for value in part] if isinstance(part, list) else part
    result = clean(answer)
    if tool == "conversation.search":  # its counts are of what is left
        result["facets"] = {"kinds": sorted({row["kind"] for row in result["results"]}), "count": len(result["results"])}
    elif tool == "context.retrieve":
        result["lease"] = {**result["lease"], "maxItems": len(result["items"])}
    if isinstance(result, dict):
        for *above, last in _WRITTEN.get(tool, ()):
            place = result
            for name in above:
                place = place.get(name) if isinstance(place, dict) else None
            if isinstance(place, dict):
                place.pop(last, None)
        result.setdefault("notShown", told(kinds[chat] for chat in left_out))
    return result


# ---- memories, and the record of earlier work ---------------------------------------------------------------------------

_ROUTES = {"claude": "anthropic", "codex": "openai", "opencode-go": "opencode", "local": LOCAL}  # memory_capture.route_for_run
_DRAWN = {"agent", "agent_suggestion", "task_outcome"}  # written from the work of one chat, by its agent or by Neyvia


def ran(root: Any, chat: dict[str, Any]) -> set[str]:
    """Everywhere this chat's models ran."""
    name = str(chat.get("session_id") or "")
    if chat.get("provider") == LOCAL:
        return {LOCAL}
    if chat.get("places"):  # work of several chats at once, looked up already
        return set(chat["places"])
    if chat.get("models"):
        return places(root, name, app=str(chat.get("app") or ""), models=chat["models"])
    if name and (app_of(name) not in ("codex", "claude-code") or _file_models(root, name) or _recorded(root, name, app_of(name))):
        return places_now(root, name)
    return places(root, app=app_of(name) or str(chat.get("app") or ""))  # it has only begun, or only its program is known


def memory_chat(context: Any) -> dict[str, Any]:
    """The chat behind an agent's memory scope; {} when nothing names it."""
    chat = asking(context.root)
    if chat:
        return chat
    app, _, name = str(context.source_id or "").rpartition(":")
    app = {"harness-pack": "neyvia"}.get(app, app)
    found = chat_named(context.root, str(context.source_id or "")) or chat_named(context.root, name, app) or _chat_of_run(context.root, name)
    return {"session_id": found} if found else {}


def written_by(context: Any) -> dict[str, Any]:
    """What a memory keeps of the chat whose agent writes it: which one, and where its models ran until now."""
    chat = memory_chat(context) if context.source_kind in ("agent", "agent_suggestion") else {}
    return {"chat": str(chat.get("session_id") or ""), "places": sorted(ran(context.root, chat))} if chat else {}


def note_source(root: Any, chat: dict[str, Any] | None = None) -> dict[str, Any]:
    """``written_by`` for a line in a project's or a mission's own notes: of ``chat``, or of the chat that asks now."""
    chat = asking(root) if chat is None else chat
    return {"chat": str(chat.get("session_id") or ""), "places": sorted(ran(root, chat))} if chat else {}


def note_keeper(root: Any, chat: dict[str, Any] | None = None) -> Any:
    """Tells of a ``note_source`` which part of the rule keeps its line from ``chat``, or from whoever asks now; "" for none."""
    chat = asking(root) if chat is None else chat
    if chat is None or (to := asking_reader(root, chat)) == LOCAL:
        return lambda source: ""
    own, (only_here, shared) = _own(root, chat), rules(root)
    return lambda source: "" if not source or source.get("chat") in own else "here" if only_here else \
        _kept_kind(to, set(source.get("places") or [UNKNOWN]), shared)


def _written_in(root: Any, row: dict[str, Any]) -> tuple[str, set[str]] | None:
    """The chat a memory was drawn from and where that ran. None for what is nobody's chat: what the person taught or
    changed themselves, what Neyvia knows of the project, and an old note that does not say where it is from."""
    source = row.get("provenance") or {}
    if isinstance(source.get("places"), list):
        return str(source.get("chat") or ""), set(source["places"])
    if source.get("kind") == "chat_capture":
        said = row.get("captureEvidence") or {}
        return str(said.get("chat") or ""), {_ROUTES.get(str(said.get("provider") or ""), UNKNOWN)}
    chat = _chat_of_run(root, str(source.get("sourceId") or "")) if source.get("kind") in _DRAWN else ""
    return (chat, ran(root, {"session_id": chat})) if chat else None


def readable_memories(context: Any, rows: list[dict[str, Any]], destination: str = "provider") -> tuple[list[dict[str, Any]], dict[str, str]]:
    """The memories the asking chat's model may read, and for each other one by its id which part of the rule keeps it."""
    if destination != "provider":
        return rows, {}
    drawn = {id(row): _written_in(context.root, row) for row in rows}
    if not any(drawn.values()) and not any("places" in c for row in rows for c in row.get("conflicts", [])):
        return rows, {}
    chat = memory_chat(context)
    own, to = _own(context.root, chat), asking_reader(context.root, chat)
    only_here, shared = rules(context.root)

    def kind(found: set[str]) -> str:
        return "" if to == LOCAL else "here" if only_here else _kept_kind(to, found, shared)
    out, left = [], {}
    for row in rows:
        said = drawn[id(row)]
        why = kind(said[1]) if said and said[0] not in own else ""
        if why:
            left[row["id"]] = why
            continue
        if any("places" in c for c in row.get("conflicts", [])):
            row = {**row, "conflicts": [c for c in row["conflicts"] if "places" not in c or not kind(set(c["places"]))]}
        out.append(row)
    return out, left


def made_in(root: Any) -> str:
    """The chat that writes to a shared record now, to keep in its ``chats``; "local" for a chat on this computer that no
    id names, "" for the person or an agent nothing names."""
    chat = asking(root) or {}
    return str(chat.get("session_id") or (LOCAL if chat.get("provider") == LOCAL else ""))


def why_not_record(root: Any, record: Any) -> str:
    """Which part of the rule keeps a shared record (an idea atlas) from the asking model, by the chats that wrote it."""
    chats = [str(chat) for chat in (record.get("chats") if isinstance(record, dict) else None) or []]
    if not chats or asking(root) is None:
        return ""
    if LOCAL in chats and asking_reader(root, asking(root)) != LOCAL:
        return "local"
    return next((kind for kind in kept(root, [chat for chat in chats if chat != LOCAL]).values() if kind), "")


def from_readable_chats(rows: list[Any], source: Any, limit: int) -> list[Any]:
    """The first ``limit`` of these records that were not made in a chat the asking model may not read. ``source(row)`` is
    what the record says of its origin: its chat (``sessionId``) or its turn (``turn``)."""
    state = os.environ.get("NEYVIA_UI_STATE_ROOT")
    if not state or not rows or asking(state) is None:
        return rows[:limit]
    out = []
    for row in rows:
        said = source(row) if isinstance(source(row), dict) else {}
        chat = chat_named(state, str(said.get("sessionId") or "")) or _chat_of_run(state, str(said.get("turn") or ""))
        if not chat or not kept(state, [chat])[chat]:
            out.append(row)
            if len(out) == limit:
                break
    return out


def one_company(root: Any, chat: dict[str, Any] | None = None) -> str | None:
    """The one company whose chats' work may be told to the asking model; None when it is not limited to one."""
    chat = asking(root) if chat is None else chat
    if chat is None:
        return None
    only_here, shared = rules(root)
    to = LOCAL if shared and not only_here else asking_reader(root, chat)
    return None if to == LOCAL else "nobody" if only_here else to or "nobody"


def because(kind: str, chat: str) -> str:
    """The reason in WHY, said of ``chat`` ("the chat it came from")."""
    return WHY[kind].replace("that chat's model runs", f"the model of {chat} runs").replace("that chat", chat)


def not_told(kinds: Iterable[str]) -> str:
    """How many saved notes were left out of an answer, and why, in one plain sentence; "" for none."""
    kinds = [kind for kind in kinds if kind]
    if not kinds:
        return ""
    why = "; ".join(dict.fromkeys(because(kind, "the chat it came from") for kind in kinds))
    n = len(kinds)
    return f"{n} saved note{' was' if n == 1 else 's were'} left out because your model may not read {'it' if n == 1 else 'them'}: {why}."
