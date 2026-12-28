"""Main-chat contracts: the one chat that never ends and is fed every other chat's runs (main_chat.py).

Everything runs in a scratch folder: a fixture broker for the run-end hook and the start command, the real
fading-memory feed, the real prompt contract and fading replay. No live chat or model is touched.
"""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
import json
import sqlite3
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ("chat.main.feed", "chat.main.packet", "chat.main.start", "chat.main.nap", "chat.main.lesson", "chat.main.laya", "chat.main.mod",
             "chat.main.outside")
MAIN = "external:neyvia:dev:conv-main"
CODEX = "external:codex:dev:t-1"
CLAUDE = "external:claude-code:dev:c-2"


def require(value, contract, message):
    if not value:
        raise ValueError(f"{contract}: {message}")


def _run(session, state, *, minutes=12, error=None, app="codex"):
    return {"runId": f"run-{session}-{state}", "sessionId": session, "app": app, "state": state, "error": error,
            "startedAt": "2026-10-19T10:00:00Z", "updatedAt": f"2026-10-19T10:{minutes:02d}:00Z"}


class _Broker:
    """What ConnectedBroker._feed_main_chat and main_chat.command use: root, _summaries, read, find_summary, _adapter, send."""

    def __init__(self, root: Path, replies: dict[str, str], steps: dict[str, list] | None = None):
        self.root, self.replies, self.steps, self.sent, self.created = root, replies, steps or {}, [], 0
        self._summaries = {session: SimpleNamespace(title=f"Chat {session[-3:]}") for session in replies}
        self._fed_at = {}  # ConnectedBroker keeps when each chat was last fed (broker.py, since 25 Oct)

    def read(self, session_id, limit=40):
        return {"items": [{"kind": "assistant", "data": {"text": "older words"}}, {"kind": "tool", "data": {}}, *self.steps.get(session_id, []),
                          {"kind": "assistant", "data": {"text": self.replies.get(session_id, "")}}, {"kind": "tool", "data": {}}]}

    def find_summary(self, session_id):
        return SimpleNamespace(title="x") if session_id in self.replies or session_id == MAIN else None

    def _adapter(self, app, for_start=False):
        broker = self

        class Adapter:
            def _create(self, cwd):
                broker.created += 1
                broker.created_in = cwd
                return {"conversationId": "conv-main"}

            @staticmethod
            def _sid(conversation_id):
                return f"external:neyvia:dev:{conversation_id}"
        return Adapter()

    def send(self, session_id, message, request_id, options=None, *, memory_owner=None, quiet=False):
        from . import main_chat
        # The first turn must already be the main chat's, so it sees the feed.
        self.sent.append({"sessionId": session_id, "message": message, "isMain": main_chat.is_main(self.root, session_id), "owner": memory_owner})
        return {"runId": "run-first", "sessionId": session_id}


def _may_read(root: Path, models: dict[str, str]) -> None:
    """A company's model is given only chats Neyvia can place, and another company's only while that is on (chat_sharing):
    save a run of each chat with its model, and turn it on."""
    from .ui_command_bus import UICommandBus
    UICommandBus(root).put("settings", {"otherCompanyModels": True})
    with closing(sqlite3.connect(root / ".agent_control" / "connected_chats.sqlite3")) as db, db:
        db.execute("CREATE TABLE connected_session_runs (run_id TEXT, session_key TEXT, state TEXT, data TEXT)")
        db.executemany("INSERT INTO connected_session_runs VALUES (?,?,'completed',?)",
                       [(f"r{n}", chat, json.dumps({"model": model})) for n, (chat, model) in enumerate(models.items())])


def _feed_procedure(root: Path) -> dict:
    from . import main_chat
    from .connected_sessions.broker import ConnectedBroker
    contract = "chat.main.feed"
    main_chat.set_main(root, MAIN)
    broker = _Broker(root, {CODEX: "**Saved** the pak to `D:/game/res.pak`. Then I checked the slots.", "external:claude-code:dev:c-2": ""})
    ConnectedBroker._feed_main_chat(broker, _run(CODEX, "completed"))
    ConnectedBroker._feed_main_chat(broker, _run("external:claude-code:dev:c-2", "failed", minutes=3, error="Copy timed out after 120 s", app="claude-code"))
    ConnectedBroker._feed_main_chat(broker, _run(MAIN, "completed", app="neyvia"))
    require(main_chat.record_run(root, _run(CODEX, "running")) is None, contract, "a run still going is not in the feed")
    lines = [text for _, _, text in main_chat.feed(root).records(0, 10)]
    require(len(lines) == 2, contract, f"every other chat's ended run is one line; the main chat's own runs are not: {lines}")
    require(lines[0] == f"Codex · Chat t-1 [{CODEX}] finished after 12m: Saved the pak to D:/game/res.pak.", contract,
            f"a finished run names its app, chat, chat id, time taken and first sentence, in plain words: {lines[0]}")
    require(lines[1].startswith("Claude Code · Chat c-2 [external:claude-code:dev:c-2] FAILED after 3m: Copy timed out after 120 s"), contract,
            f"a failed run keeps its error word for word, marked FAILED: {lines[1]}")
    long = main_chat.run_line({**_run(CODEX, "completed"), "sessionId": CODEX}, "T" * 300, "word " * 200)
    require(len(long.encode("utf-8")) <= 280, contract, "a line never exceeds the ledger's 280 bytes")
    return {"lines": lines, "longLineBytes": len(long.encode("utf-8"))}


def _outside_procedure(scratch: Path) -> dict:
    """Turns that ended in other apps reach the feed once each, newest first, a few transcript reads a sweep."""
    from datetime import datetime, timezone
    from . import main_chat
    contract = "chat.main.outside"
    root = scratch / "outside"
    root.mkdir(parents=True, exist_ok=True)
    main_chat.set_main(root, MAIN)
    now = datetime(2026, 10, 20, 21, 0, tzinfo=timezone.utc)
    def row(sid, minute, **extra):
        return {"id": sid, "app": sid.split(":")[1], "title": f"Chat {sid[-3:]}", "status": "idle",
                "updated_at": f"2026-10-20T20:{minute:02d}:00Z", **extra}
    rows = [row(f"external:claude-code:dev:c-{n:02d}", 10 + n) for n in range(8)] + [
        row("external:codex:dev:t-ran", 30), row("external:codex:dev:t-busy", 31, status="working"),
        row("external:claude-code:dev:c-bg", 32, background=True), row("external:neyvia:dev:conv-native", 33),
        row("external:codex:dev:t-old", 0, updated_at="2026-10-18T09:00:00Z"), row(MAIN, 34),
        row("external:codex:dev:t-fail", 35, status="failed", error="Build failed: missing res.pak")]
    reads = []
    def read(sid):
        reads.append(sid)
        return [{"kind": "assistant", "data": {"text": f"Done with {sid[-3:]}. More words."}}]
    fed = {"external:codex:dev:t-ran": "2026-10-20T20:30:00Z"}
    first = main_chat.sweep_outside(root, rows, read, fed, now)
    lines = [text for _, _, text in main_chat.feed(root).records(0, 20)]
    require(first == main_chat.OUTSIDE_PER_SWEEP and len(reads) == main_chat.OUTSIDE_PER_SWEEP, contract,
            f"a sweep reads at most {main_chat.OUTSIDE_PER_SWEEP} transcripts: {reads}")
    require(lines[0].startswith("Codex · Chat ail [external:codex:dev:t-fail] FAILED: Build failed: missing res.pak"), contract,
            f"the newest ended turn comes first, a failure with its error: {lines[0]}")
    require(lines[1] == "Claude Code · Chat -07 [external:claude-code:dev:c-07] finished: Done with -07.", contract,
            f"a finished outside turn names its app, chat, id and first sentence: {lines[1]}")
    second = main_chat.sweep_outside(root, rows, read, fed, now)
    third = main_chat.sweep_outside(root, rows, read, fed, now)
    fed_ids = [text.split("[")[1].split("]")[0] for _, _, text in main_chat.feed(root).records(0, 20)]
    require(second == 3 and third == 0 and len(fed_ids) == len(set(fed_ids)) == 9, contract,
            f"later sweeps catch up and never feed a turn twice: {second}, {third}, {fed_ids}")
    left_out = {"external:codex:dev:t-ran", "external:codex:dev:t-busy", "external:claude-code:dev:c-bg",
                "external:neyvia:dev:conv-native", "external:codex:dev:t-old", MAIN}
    require(not left_out & set(fed_ids), contract,
            "turns Neyvia already fed, chats still working, test runs, native chats, old turns and the main chat stay out")
    rows[0] = {**rows[0], "updated_at": "2026-10-20T20:50:00Z"}
    require(main_chat.sweep_outside(root, rows, read, fed, now) == 1, contract, "a chat's next ended turn is fed again")
    return {"lines": lines[:3], "reads": len(reads), "fed": len(fed_ids) + 1}


@dataclass
class _ModelData:
    instructions: str
    input: list = field(default_factory=list)


def _packet_procedure(root: Path) -> dict:
    from . import main_chat
    from .fading_history import MEMORY_PACKET
    from .prompt_contract import PromptContract
    contract = "chat.main.packet"
    empty = Path(tempfile.mkdtemp(prefix="main-chat-empty-"))
    require("No other chat has finished a run" in main_chat.feed_section(empty), contract, "with no runs yet the packet says so")
    section = main_chat.feed_section(root, reader="local")
    require(section.startswith(MEMORY_PACKET) and section.rstrip().endswith(main_chat.END), contract, "the packet is a memory section, data not instructions")
    for tool in ("neyvia.agents.thread", "neyvia.agents.message", "neyvia.session.new", "memory.ledger.zoom", "memory.ledger.recall",
                 "memory.ledger.nap", "neyvia.memory.remember", main_chat.FEED_SCOPE):
        require(tool in section, contract, f"the packet tells the main chat how to open, steer and start chats and dig in the feed: {tool}")
    require(f"[{CODEX}]" in section and "FAILED" in section, contract, "the packet carries the runs with their chat ids")
    # A transport that keeps the prompt (Codex): the full packet once, then only runs that ended since its last turn.
    first = main_chat.turn_section(root, "conv-main", "local")
    again = main_chat.turn_section(root, "conv-main", "local")
    main_chat.record_run(root, _run("external:opencode:dev:o-3", "completed", app="opencode"), "Third", "Mapped the save format. More.")
    after = main_chat.turn_section(root, "conv-main", "local")
    require(first.count("\n#") == 2 and again == "" and after.count("\n#") == 1 and "Mapped the save format." in after and "Saved the pak" not in after,
            contract, f"each run reaches a Codex-backed main chat once: {first.count(chr(10) + '#')}, {again!r}, {after.count(chr(10) + '#')}")
    # A transport that sends the model input each call: the packet goes at the end (just before the latest request, after the
    # cacheable history), never saved.
    contract_hook = PromptContract()
    agent = SimpleNamespace(instructions="You are Neyvia.")
    contract_hook.register(agent)
    contract_hook.main_feed = lambda: main_chat.feed_section(root, reader="local")
    sent = contract_hook(SimpleNamespace(agent=agent, model_data=_ModelData("You are Neyvia.", [{"role": "user", "content": "What failed today?"}])))
    require(sent.input[0]["content"].startswith(MEMORY_PACKET) and "Third" in sent.input[0]["content"] and sent.input[-1]["content"] == "What failed today?",
            contract, "each model call of the main chat carries the current feed just before the latest request")
    plain = PromptContract()
    plain.register(agent)
    other = plain(SimpleNamespace(agent=agent, model_data=_ModelData("You are Neyvia.", [{"role": "user", "content": "hi"}])))
    require(len(other.input) == 1, contract, "other chats get no feed")
    require(main_chat.is_main(root, "conv-main") and main_chat.is_main(root, MAIN) and not main_chat.is_main(root, "conv-other"), contract,
            "the native agent recognises the main chat by its conversation id")
    return {"wakeLines": section.count("\n#"), "firstTurn": first.count("\n#"), "laterTurn": after.count("\n#")}


def _start_procedure(root: Path) -> dict:
    from . import main_chat
    from .connected_sessions.broker import ConnectedError
    from .ui_command_bus import bus_for
    contract = "chat.main.start"
    fresh = Path(tempfile.mkdtemp(prefix="main-chat-start-")).resolve()
    broker = _Broker(fresh, {})
    require(main_chat.command(broker, {"action": "get"})["exists"] is False, contract, "before it starts, the screen is told there is no main chat")
    started = main_chat.command(broker, {"action": "start", "message": "Watch my chats.", "requestId": "r1", "_memoryUser": "paul"})
    require(started["sessionId"] == MAIN and started["created"] and broker.created == 1 and broker.created_in == str(fresh), contract,
            f"start creates one Neyvia chat in Neyvia's own folder: {started}")
    require(broker.sent == [{"sessionId": MAIN, "message": "Watch my chats.", "isMain": True, "owner": "paul"}], contract,
            f"the first message goes in as the main chat's first turn, already fed: {broker.sent}")
    overlay = bus_for(fresh).get("sessions", {}).get(MAIN, {})
    require(overlay.get("pinned") is True and overlay.get("title") == main_chat.TITLE, contract, f"it is pinned under its name: {overlay}")
    try:
        main_chat.command(broker, {"action": "start", "message": "again"})
        refused = False
    except ConnectedError as error:
        refused = error.code == "main_chat_exists"
    require(refused and broker.created == 1, contract, "there is only ever one main chat")
    main_chat.record_run(fresh, _run(CODEX, "completed"), "Chat t-1", "Done.")
    main_chat.record_run(fresh, _run("external:codex:dev:t-9", "failed", error="boom"), "Chat t-9", "")
    seen = main_chat.command(broker, {"action": "get"})
    require(seen["exists"] and seen["runs"] == 2 and seen["recent"][0]["text"].startswith("Codex · Chat t-9") and seen["recent"][0]["id"] == 1, contract,
            f"the screen gets the newest runs first: {seen['recent']}")
    try:
        main_chat.command(broker, {"action": "adopt", "id": CODEX})
        adopted = True
    except ConnectedError:
        adopted = False
    require(not adopted and main_chat.main_id(fresh) == MAIN, contract, "only a Neyvia chat can become the main chat")
    return {"sessionId": started["sessionId"], "pinned": overlay.get("pinned"), "recent": [row["text"][:40] for row in seen["recent"]]}


def _nap_procedure() -> dict:
    from . import main_chat
    from .fading_memory import cover
    contract = "chat.main.nap"
    root = Path(tempfile.mkdtemp(prefix="main-chat-nap-")).resolve()
    ledger = main_chat.feed(root)
    errors = []
    for i in range(240):
        session = f"external:codex:dev:t-{i % 6}"
        if i % 29 == 3:
            error = f"Copy of slot {i} timed out after {90 + i} s" if i % 2 else f"Pak header {i} is not a valid archive"
            errors.append(error)
            ledger.note(main_chat.run_line(_run(session, "failed", minutes=3, error=error), f"Chat {i % 6}"), clip_text=True)
        else:
            ledger.note(main_chat.run_line(_run(session, "completed"), f"Chat {i % 6}", f"Did step {i}. Then more."), clip_text=True)
    # A deterministic fold written before the nap (the generic one), and a model nap that must stay as written.
    ledger.wake()
    model_block = next((lo, hi) for lo, hi in ledger.pending() if hi - lo == 2)
    ledger.nap(f"{model_block[0]}-{model_block[1] - 1}", "Two quiet runs, nothing failed.")
    require(main_chat.NAP_AFTER < ledger.count, contract, "the fixture is past the nap threshold")
    napped = main_chat.nap(root)
    require(napped["full"] and napped["replaced"] > 0, contract, f"past {main_chat.NAP_AFTER} runs the generic folds are rewritten: {napped}")
    require(not ledger.pending(), contract, "past the threshold every finished block of the summary tree is napped")
    require(ledger.summary(*model_block) == "Two quiet runs, nothing failed.", contract, "a model-written nap is never replaced")
    packet = main_chat.feed_section(root, reader="local")
    lines = [line for line in packet.splitlines() if line.startswith("#")]
    require(len(lines) <= main_chat.WAKE_LINES, contract, f"the packet stays at most {main_chat.WAKE_LINES} lines: {len(lines)}")
    folds = [line for line in lines if " ~" in line]
    require(folds and all(len(line.split(" ", 1)[1].encode("utf-8")) <= 280 for line in folds), contract, "each fold is one line of at most 280 bytes")
    shown = [error for error in errors if any(error in line for line in lines)]
    require(len(shown) == len(errors), contract, f"every failure's error survives in the packet word for word: {len(shown)}/{len(errors)}")
    tree = [ledger.summary(lo, hi) for lo, hi in cover(ledger.count, 4) if hi - lo > 1]
    require(all(text.startswith("~") and "runs:" in text for text in tree if text), contract, f"coarse blocks fold as '~N runs' counts: {tree}")
    require(main_chat.nap(root) == {"runs": 240, "full": True, "folded": 0, "replaced": 0}, contract, "a second nap has nothing left to do")
    small = Path(tempfile.mkdtemp(prefix="main-chat-nap-small-")).resolve()
    for i in range(60):
        main_chat.record_run(small, _run(f"external:codex:dev:s-{i}", "failed" if i == 2 else "completed", error="Disk D: is full" if i == 2 else None), f"S{i}", "Ok.")
    section = main_chat.feed_section(small, reader="local")
    require("Disk D: is full" in section and main_chat.nap(small)["full"] is False, contract,
            "below the threshold only the folds the packet shows are napped, and they keep their failures")
    return {"runs": ledger.count, "packetLines": len(lines), "folds": len(folds), "failuresKept": f"{len(shown)}/{len(errors)}",
            "oldest": lines[0][:160]}


def _lesson_procedure() -> dict:
    from . import main_chat
    from .connected_sessions.broker import ConnectedError
    contract = "chat.main.lesson"
    root = Path(tempfile.mkdtemp(prefix="main-chat-lesson-")).resolve()
    main_chat.set_main(root, MAIN)
    broker = _Broker(root, {CODEX: "Done.", CLAUDE: "", "external:codex:dev:t-7": ""})
    _may_read(root, {CODEX: "gpt-6.1-sol", CLAUDE: "sonnet", "external:codex:dev:t-7": "gpt-6.1-sol", MAIN: "claude-code|claude-code|sonnet"})
    main_chat.record_run(root, _run(CODEX, "failed", error="Copy of D:/game/res.pak timed out after 120 s"), "Pak copy", "")
    main_chat.record_run(root, _run("external:codex:dev:t-7", "failed", error="Unknown flag --fast"), "Other", "")
    main_chat.record_run(root, _run(CLAUDE, "failed", app="claude-code", error="Copy of D:/game/res.pak timed out after 120 s"), "Claude copy", "")
    require(main_chat.repeats(root) == [], contract, "one failure, or the same error in another app, is not a repeat yet")
    main_chat.record_run(root, _run(CODEX, "failed", minutes=20, error="Copy of E:/mods/b.pak timed out after 95 s"), "Pak copy", "")
    found = main_chat.repeats(root)
    require(len(found) == 1 and found[0]["count"] == 2 and found[0]["sameChat"] and found[0]["app"] == "Codex"
            and found[0]["error"] == "Copy of E:/mods/b.pak timed out after 95 s", contract,
            f"the same chat failing with a similar error (other path, other number) is one repeat, with its newest error: {found}")
    seen = main_chat.command(broker, {"action": "get"})
    require(seen["repeats"] and seen["repeats"][0]["key"] == found[0]["key"], contract, "the screen gets the repeat with the feed")
    require(broker.sent == [], contract, "nothing is sent or saved on its own: a repeat only shows")
    key = found[0]["key"]
    asked = main_chat.command(broker, {"action": "lesson", "key": key, "op": "ask", "requestId": "l1", "_memoryUser": "paul"})
    message = broker.sent[-1]["message"] if broker.sent else ""
    require(len(broker.sent) == 1 and broker.sent[0]["sessionId"] == MAIN and broker.sent[0]["owner"] == "paul", contract,
            f"the owner's click sends one message to the main chat, as the owner: {broker.sent}")
    for words in ("Same failure twice", "Copy of E:/mods/b.pak timed out after 95 s", f"[{CODEX}]", "neyvia.memory.remember", "neyvia.agents.thread"):
        require(words in message, contract, f"the ask carries the error word for word, the chat and the tool to save the fix: {words!r} in {message!r}")
    require(asked["repeats"][0]["asked"] and asked["repeats"][0]["askedAt"], contract, "the card then says the main chat was asked")
    require("only when the owner asks" in main_chat.feed_section(root, reader="local"), contract, "the packet tells the main chat to save a fix only when the owner asks")
    main_chat.record_run(root, _run("external:codex:dev:t-7", "failed", error="Unknown flag --fast"), "Other", "")
    other = next(row for row in main_chat.repeats(root) if row["key"] != key)
    main_chat.command(broker, {"action": "lesson", "key": other["key"], "op": "dismiss"})
    require(all(row["key"] != other["key"] for row in main_chat.repeats(root)), contract, "dismiss hides a repeat")
    main_chat.record_run(root, _run("external:codex:dev:t-7", "failed", error="Unknown flag --fast"), "Other", "")
    back = next((row for row in main_chat.repeats(root) if row["key"] == other["key"]), None)
    require(back is not None and back["count"] == 3 and not back["asked"], contract, "a dismissed repeat comes back when it fails again")
    try:
        main_chat.command(broker, {"action": "lesson", "key": "nope", "op": "ask"})
        refused = False
    except ConnectedError as error:
        refused = error.code == "lesson_not_found"
    require(refused and len(broker.sent) == 1, contract, "an unknown repeat is refused and sends nothing")
    return {"repeat": {k: found[0][k] for k in ("family", "count", "sameChat", "error")}, "ask": message[:200], "sent": len(broker.sent)}


def _laya_procedure() -> dict:
    from . import main_chat
    from .connected_sessions.broker import ConnectedBroker
    contract = "chat.main.laya"
    root = Path(tempfile.mkdtemp(prefix="main-chat-laya-")).resolve()
    main_chat.set_main(root, MAIN)
    failed = {"id": "i-9", "kind": "tool", "at": "2026-10-19T10:05:00Z",
              "data": {"name": "mcp__plugin_neyvia_neyvia__laya_glance", "status": "error", "output": "Looking at the screen\nLAYA service unavailable: port 47912 refused"}}
    older = {"id": "i-1", "kind": "tool", "at": "2026-10-19T09:00:00Z", "data": {"name": "neyvia.laya.drive", "status": "error", "error": "old run"}}
    fine = {"id": "i-5", "kind": "tool", "at": "2026-10-19T10:04:00Z", "data": {"name": "mcp__plugin_neyvia_neyvia__laya_glance", "status": "ok", "output": "ok"}}
    lookup = {"id": "i-6", "kind": "tool", "at": "2026-10-19T10:04:30Z", "data": {"name": "neyvia.tools.search", "status": "error", "input": "laya.glance"}}
    broker = _Broker(root, {CODEX: "Opened the game.", CLAUDE: "Checked it."}, {CODEX: [older, fine, lookup, failed], CLAUDE: [older, fine]})
    ConnectedBroker._feed_main_chat(broker, _run(CODEX, "completed"))
    ConnectedBroker._feed_main_chat(broker, _run(CLAUDE, "completed", app="claude-code"))
    lines = [text for _, _, text in main_chat.feed(root).records(0, 10)]
    require(len(lines) == 3, contract, f"one more line only for the run whose LAYA step failed: {lines}")
    require(lines[1] == f"Codex · Chat t-1 [{CODEX}] LAYA FAILED: glance: LAYA service unavailable: port 47912 refused", contract,
            f"the LAYA line names the chat, its id, the step and its error word for word: {lines[1]}")
    require(main_chat.parse_line(lines[1])["ended"] == "LAYA FAILED", contract, "the screen and the folds read it as a LAYA failure")
    ConnectedBroker._feed_main_chat(broker, {**_run(CLAUDE, "failed", app="claude-code", error="x"), "startedAt": "2026-10-19T08:00:00Z"})
    again = [text for _, _, text in main_chat.feed(root).records(3, 10)]
    require(len(again) == 2 and "LAYA FAILED: drive: old run" in again[1], contract, f"a failed run's LAYA steps count too: {again}")
    return {"line": lines[1], "lines": len(lines) + len(again)}


def _mod_procedure() -> dict:
    from . import main_chat
    from . import claude_code_host as host
    contract = "chat.main.mod"
    root = Path(tempfile.mkdtemp(prefix="main-chat-mod-")).resolve()
    own = "c-own"
    _may_read(root, {CODEX: "gpt-6.1-sol", "external:opencode:dev:o-3": "openai/gpt-6"})
    main_chat.record_run(root, _run(CODEX, "completed"), "Pak copy", "Copied the pak.")
    main_chat.record_run(root, _run(f"external:claude-code:dev:{own}", "completed", app="claude-code"), "Me", "My own words.")
    main_chat.record_run(root, _run("external:opencode:dev:o-3", "failed", app="opencode", error="Model quota hit"), "Save format", "")
    main_chat.record_run(root, _run("external:opencode:dev:o-3", "failed", app="opencode", error="Model quota hit"), "Save format", "")
    host._links[own] = {"run": "run-own", "adhoc": False, "at": "now"}
    host._links["c-adhoc"] = {"run": host.ADHOC, "adhoc": True, "at": "now"}
    require("others" not in host._parts(root, own, quiet=True), contract,
            "an unbound project chat never receives the PC-wide feed")
    main_chat.set_main(root, f"external:neyvia:dev:{own}")
    parts = host._parts(root, own, quiet=True)
    others = parts.get("others") or ""
    require(others.startswith("Other chats (Neyvia's main-chat feed, 4 runs") and main_chat.FEED_SCOPE in others and "memory.ledger.recall" in others, contract,
            f"the explicitly bound owner main chat gets the whole feed and how to search it: {others}")
    require("Save format" in others and "Model quota hit" in others and "My own words" not in others, contract,
            "it gets the newest runs of the other chats, never its own")
    require("Same failure twice: OpenCode ×2: Model quota hit" in others, contract, "and the newest repeated failure")
    require(len(others) <= 600, contract, "the part stays small")
    require("others" not in host._parts(root, "c-adhoc", quiet=True), contract, "a Claude Code chat not started from Neyvia gets no feed")
    main_chat.set_main(root, MAIN)
    require("others" not in host._parts(root, own, quiet=True), contract,
            "removing the main binding immediately removes the whole-PC feed, without a stale cached grant")
    host._links.pop(own, None)
    host._links.pop("c-adhoc", None)
    return {"part": others}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    root = Path(scratch or tempfile.mkdtemp(prefix="proofs-main-chat-")).resolve() / "main-chat"
    root.mkdir(parents=True, exist_ok=True)
    cases = []
    feed = _feed_procedure(root)
    if wants("chat.main.feed"):
        cases.append({"id": "main.feed", "contracts": ["chat.main.feed"], "ok": True, "observed": feed})
    if wants("chat.main.packet"):
        cases.append({"id": "main.packet", "contracts": ["chat.main.packet"], "ok": True, "observed": _packet_procedure(root)})
    if wants("chat.main.start"):
        cases.append({"id": "main.start", "contracts": ["chat.main.start"], "ok": True, "observed": _start_procedure(root)})
    if wants("chat.main.outside"):
        cases.append({"id": "main.outside", "contracts": ["chat.main.outside"], "ok": True, "observed": _outside_procedure(root)})
    for contract, procedure in (("chat.main.nap", _nap_procedure), ("chat.main.lesson", _lesson_procedure),
                                ("chat.main.laya", _laya_procedure), ("chat.main.mod", _mod_procedure)):
        if wants(contract):
            cases.append({"id": contract.replace("chat.", ""), "contracts": [contract], "ok": True, "observed": procedure()})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "scratch folder, fixture broker and adapter, real feed ledger, nap, prompt contract, command bus and Claude Code mod "
                        "host state; no live chats or models"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
