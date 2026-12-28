"""Chat UX contracts (plan 33 §1): the person's own archive click, and the chat's side cards (15 Oct).

Archiving puts a chat away and changes nothing in its project, so what the folder is like never stops the
person's own click; a pinned chat, or one that works or waits, stays. Agents and auto-tidy keep every
reason. The HTTP boundary (neyvia_ui_api.person_request) sets PERSON_ACTION for the person's click only.
"""

from __future__ import annotations

from .runs_root import runs_root
import json
import sys
from pathlib import Path

from .proofs_a_sessions import require


def _archive_procedure() -> dict:
    from . import neyvia_sidebar_cleanup as cleanup
    from .neyvia_sidebar_cleanup import FOLDER_REASONS, PERSON_ACTION, archive_decision, guard_archive
    from datetime import datetime, timezone
    contract = "chat.archive.owner-read-only"
    quiet = {"id": "s1", "status": "idle", "has_uncommitted": False, "has_running_jobs": False,
             "cleanup_safety": {"status": "observed"}, "updated_at": "2026-10-01T00:00:00Z"}
    folder = {"dirty_worktree": {**quiet, "has_uncommitted": True},
              "running_jobs": {**quiet, "has_running_jobs": True},
              "safety_unknown": {**quiet, "cleanup_safety": {"status": "session_unavailable"}},
              "recent_failure": {**quiet, "status": "failed", "updated_at": datetime.now(timezone.utc).isoformat()}}
    require(set(folder) == set(FOLDER_REASONS), contract, "a folder reason has no case here")
    for reason, row in folder.items():
        kept = archive_decision(row)
        require(kept == reason, contract, f"an agent's archive lost the {reason} guard: {kept!r}")
        require(archive_decision(row, person=True) == "", contract, f"the person's click was refused for {reason}")
    chat = {"pinned": {**folder["dirty_worktree"], "pinned": True}, "running_or_needs_you": {**folder["dirty_worktree"], "status": "working"}}
    for reason, row in chat.items():
        require(archive_decision(row, person=True) == archive_decision(row) == reason, contract, f"a {reason} chat was archived")
    require(PERSON_ACTION.get() is False, contract, "the person flag leaks outside a served click")

    # The served path: guard_archive reads the person flag and the chat's stored runs through the service.
    class Store:
        def __init__(self, runs): self.runs = runs
        def session_runs(self, identity): return list(self.runs)
    class Broker:
        def __init__(self, runs): self.store = Store(runs)
    class Service:
        def __init__(self, runs): self._broker = Broker(runs)
        def broker(self): return self._broker

    original_row = cleanup.session_row
    cleanup.session_row = lambda service, identity, observer=None: dict(folder["dirty_worktree"])
    try:
        ended, working = Service([{"state": "completed", "permissionMode": "acceptEdits", "outputs": ["src/a.py"]}]), Service([{"state": "running"}])
        token = PERSON_ACTION.set(True)
        try:
            seen = {}
            require(guard_archive(ended, "s1", seen) is None, contract, "a chat that changed files stayed after the person's click")
            require(seen.get("has_uncommitted") is True, contract, "the caller did not learn that the folder has uncommitted changes")
            live = guard_archive(working, "s1")
            require(live and live["reason"] == "running_jobs", contract, "a chat that is working was archived on the person's click")
        finally:
            PERSON_ACTION.reset(token)
        kept = guard_archive(ended, "s1")
        require(kept and kept["reason"] == "dirty_worktree" and kept["status"] == "archive_protected", contract,
                "guard_archive without the person flag (agent, auto-tidy) archived a dirty folder")
    finally:
        cleanup.session_row = original_row
    return {"person": {**dict.fromkeys(folder, "archived"), **{reason: "kept" for reason in chat}, "live run": "kept"},
            "agent": dict.fromkeys([*folder, *chat], "kept"), "servedPath": "guard_archive"}


def _opencode_procedure() -> dict:
    from .connected_sessions.opencode_acp import PREFERRED_FALLBACKS, free_tier, free_tier_message, is_free_tier_refusal, usable_default
    listed = ["opencode/big-pickle", "opencode/cat-jam-free", "opencode-go/cat-jam-free", "opencode-go/deepseek-v4.1-flash",
              "opencode/deepseek-v4.1-flash", "opencode/gpt-5.1", "opencode-go/longcat-2.5-preview-free"]
    require(all(free_tier(row) for row in ("opencode/big-pickle", "opencode/cat-jam-free", "opencode-go/longcat-2.5-preview-free"))
            and not any(free_tier(row) for row in ("opencode-go/deepseek-v4.1-flash", "opencode/gpt-5.1", "opencode/claude-sonnet-5-5")),
            "chat.opencode.free-tier-model", "free-tier models are not told apart from paid ones")
    require(usable_default(listed, "opencode/big-pickle") == "opencode-go/deepseek-v4.1-flash"
            and usable_default(listed, "opencode/gpt-5.1") == "opencode/gpt-5.1"
            and usable_default(["opencode/big-pickle", "opencode/glm-5"], "opencode/big-pickle") == "opencode/glm-5"
            and usable_default(["opencode/big-pickle"], "opencode/big-pickle") is None,
            "chat.opencode.free-tier-model", "the shown default is not OpenCode's own unless free-tier, else a preferred Go model")
    require(PREFERRED_FALLBACKS[0] == "opencode-go/deepseek-v4.1-flash", "chat.opencode.free-tier-model", "the first fallback is not the Go-plan flash model")
    refusal = "Codex session/prompt failed: Internal error: OpenCode's free tier can only be used from within OpenCode. Download it at https://opencode.ai and keep building."
    require(is_free_tier_refusal(refusal) and not is_free_tier_refusal("Authentication failed")
            and "answers only inside OpenCode" in free_tier_message("opencode/big-pickle", "opencode-go/deepseek-v4.1-flash")
            and "opencode-go/deepseek-v4.1-flash" in free_tier_message("opencode/big-pickle", "opencode-go/deepseek-v4.1-flash"),
            "chat.opencode.free-tier-model", "the provider's refusal is not turned into a model-picker hint")
    require(PREFERRED_FALLBACKS[:2] == ("opencode-go/deepseek-v4.1-flash", "opencode-go/glm-5.3-flash"),
            "chat.opencode.free-tier-model", "Go-plan models do not come before Zen models in the fallback order")
    # An explicitly chosen free-tier model is refused before any OpenCode process starts (no CLI needed here).
    from .connected_sessions.opencode_acp import AcpTurn
    from .connected_sessions.model import TurnOptions
    from .connected_sessions.registry import ConnectedError
    turn = AcpTurn("opencode-not-started", str(Path.cwd()), TurnOptions(model="opencode/big-pickle", permission_mode="read-only"),
                   "run-free-tier", lambda event: None)
    try:
        turn.run(None, "NIGHT TEST")
        refused = None
    except ConnectedError as exc:
        refused = exc
    require(refused is not None and refused.code == "model_unavailable" and "opencode-go/deepseek-v4.1-flash" in str(refused),
            "chat.opencode.free-tier-model", "an explicitly chosen free-tier model reached the provider")
    return {"default": usable_default(listed, "opencode/big-pickle"), "refusalMapped": True, "explicitRefused": refused.code}


def _stored_native_procedure(scratch=None) -> dict:
    """Real SQLite stores, native adapter and broker: the person's click puts a chat away and leaves its project alone."""
    import subprocess
    import tempfile
    import threading
    import time
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from .connected_sessions.broker import ConnectedBroker
    from .connected_sessions.neyvia import NeyviaAdapter
    from .neyvia_conversations import NeyviaConversationStore
    from .neyvia_sidebar_cleanup import PERSON_ACTION, _archive, guard_archive
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    from .ui_command_bus import bus_for

    contract = "chat.archive.stored-native"
    base = Path(scratch) if scratch else runs_root() / "d16/archive"
    base.mkdir(parents=True, exist_ok=True)
    root = Path(tempfile.mkdtemp(prefix="stored-native-", dir=base))
    project = root / "project"
    project.mkdir()
    subprocess.run(["git", "init", str(project)], capture_output=True, check=True, **hidden_windows_subprocess_kwargs())
    (project / "uncommitted.txt").write_text("Uncommitted work must survive every archive attempt.\n", encoding="utf-8")
    store = NeyviaConversationStore(root)
    class StoredBackend:
        @property
        def conversation_store(self): return store
        def dispatch(self, *args): raise AssertionError("Archive must not dispatch a runtime turn")
    backend = StoredBackend()
    backend.root = root
    adapter = NeyviaAdapter(backend)
    broker = ConnectedBroker(root, backend=backend, adapters={"neyvia": adapter}, autostart=False)
    bus = bus_for(root)
    service = SimpleNamespace(bus=bus, lock=threading.RLock(), broker=lambda: broker,
                              result=lambda action, payload: {"ok": True, **payload, "event": bus.emit(action, payload)})
    now = datetime.now(timezone.utc).isoformat()
    result = {"status": "completed", "filesChanged": [], "changeEvidenceAvailable": False,
              "toolTimeline": [{"kind": "runtime.progress", "status": "recorded", "summary": "Model turn completed"}],
              "compartment": {"approvals": [], "filesChanged": []}}

    def seed(name, evidence, **run_patch):
        cid = "conversation_" + name
        store.create_conversation(conversation_id=cid, title="Quick check of the ask tool", metadata={"workspacePath": str(project)})
        store.append_turn(cid, role="user", content="Quick check: reply briefly", now=now)
        store.append_turn(cid, role="assistant", content="Done", metadata={"runtimeResult": evidence})
        identity = adapter._sid(cid)
        run = {"runId": name, "sessionId": identity, "app": "neyvia", "state": "completed", "outputs": [],
               "startedAt": now, "updatedAt": now, **run_patch}  # legacy row deliberately has no permissionMode
        with broker.store.connect() as db:
            db.execute("INSERT INTO connected_session_runs (run_id, session_key, app, fingerprint, state, pid, owner_token, started, updated, data) "
                       "VALUES (?, ?, 'neyvia', 'archive-proof', ?, ?, 'other-process', ?, ?, ?)",
                       (name, identity, run["state"], run.get("pid"), time.time(), time.time(), json.dumps(run)))
        return identity

    child = None
    token = PERSON_ACTION.set(True)
    observed = {}
    try:
        readonly = seed("readonly", result)
        for name, evidence, run_patch in (
                ("wrote", {**result, "filesChanged": ["uncommitted.txt"]}, {}),
                ("broker_wrote", result, {"outputs": ["uncommitted.txt"]}),
                ("failed", {**result, "status": "failed"}, {})):
            identity = seed(name, evidence, **run_patch)
            require(guard_archive(service, identity) is None, contract, name + " was refused for what its project is like")
            _archive(service, identity)
            require(bus.get("sessions", {})[identity]["archived"] is True, contract, name + " did not persist its overlay")
            observed[name] = "archived"
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"], cwd=project, **hidden_windows_subprocess_kwargs())
        live = seed("live", result, state="running", pid=child.pid)
        refused = guard_archive(service, live)
        require(refused and refused["reason"] == "running_jobs" and "running job" in refused["error"], contract, "a real live broker owner was archived")
        observed["liveJob"] = refused["reason"]
        original = broker.store.session_runs
        def broken(identity):
            raise OSError("archive proof: run database unavailable")
        broker.store.session_runs = broken
        try:
            refused = guard_archive(service, readonly)
            require(refused["reason"] == "archive_evidence_unavailable" and refused["evidenceError"]["source"] == "broker_runs", contract, "broker read error was swallowed")
        finally:
            broker.store.session_runs = original
        original_summary = broker.find_summary
        broker.find_summary = broken
        try:
            refused = guard_archive(service, readonly)
            require(refused["reason"] == "archive_evidence_unavailable" and refused["evidenceError"]["source"] == "session_observation", contract, "observation read error was swallowed")
        finally:
            broker.find_summary = original_summary
        require(not bus.get("sessions", {}).get(readonly, {}).get("archived"), contract, "a failed safety read changed the archive overlay")
        PERSON_ACTION.reset(token)
        token = PERSON_ACTION.set(False)
        refused = guard_archive(service, readonly)
        require(refused and refused["reason"] == "dirty_worktree", contract, "an agent archived a chat whose folder has uncommitted changes")
        require((project / "uncommitted.txt").read_text(encoding="utf-8").startswith("Uncommitted work"), contract, "archive altered project files")
    finally:
        PERSON_ACTION.reset(token)
        if child is not None:
            child.terminate()
            child.wait(timeout=10)
        broker.close()
    return {"root": str(root), "person": observed,
            "readErrors": "session_observation and broker_runs reported", "agent": "dirty_worktree", "projectFile": "preserved"}


REPO = Path(__file__).resolve().parents[2]
CARDS_MODEL = REPO / "web/src/neyvia/next/nxChatCardsModel.js"


def _context_facts_procedure(scratch=None) -> dict:
    """The Context card's facts (connected_session_context_command -> chat_context) from fixture records."""
    import tempfile
    from .connected_sessions import api
    from .connected_sessions.chat_context import chat_context, usage_summary
    from .fading_history import SCHEMA, history_root
    contract = "chat.cards.context-facts"
    require("connected_session_context_command" in api.CONNECTED_COMMANDS and "connected_session_context_command" not in api.OWNER_COMMANDS,
            contract, "the Context card's read must be a connected command that needs no owner approval")
    summary = usage_summary([{"totalTokens": 1000, "cachedInputTokens": 800}, {"totalTokens": 500}, {"totalTokens": 90_000, "coverage": "thread_total_only"},
                             {"totalTokens": 300, "cachedInputTokens": 100}])
    require(summary == {"runs": 4, "totalTokens": 1800, "newTokens": 400, "cachedTokens": 900, "unknownRuns": 2,
                        "latest": {"newTokens": 200, "cachedTokens": 100, "totalTokens": 300}},
            contract, f"runs without a cache split must count apart and a whole-thread total must never be summed: {summary}")
    empty = usage_summary([{"totalTokens": None}])
    require(empty["newTokens"] is None and empty["totalTokens"] is None and empty["unknownRuns"] == 1, contract, "unknown usage became zero")
    base = Path(scratch) if scratch else Path(tempfile.mkdtemp(prefix="chat-cards-"))
    root = base / "chat-cards-folder"
    receipts = root / ".agent_control" / "neyvia_agent" / "receipts"
    receipts.mkdir(parents=True, exist_ok=True)
    conv = "conversation_cards1"
    rows = [("a", conv, "2026-10-15T08:00:00Z", {"totalTokens": 4000, "cachedInputTokens": 3000}, None),
            ("b", "conversation_other", "2026-10-15T08:30:00Z", {"totalTokens": 99_999, "cachedInputTokens": 0}, None),
            ("c", conv, "2026-10-15T09:00:00Z", {"totalTokens": 6000, "cachedInputTokens": 5000},
             {"fadingHistory": {"status": "faded", "faded": 3},
              "compaction": {"status": "compacted", "estimatedSourceInputTokens": 50_000, "estimatedReplayInputTokens": 9000,
                             "measuredBeforeInputTokens": 48_211, "measuredAfterInputTokens": 9377, "summaryCalls": 1}})]
    for name, session, at, usage, prompt in rows:
        (receipts / f"{name}.json").write_text(json.dumps({"sessionId": session, "finishedAt": at, "usage": usage, "promptContract": prompt or {}}), encoding="utf-8")
    index = history_root(root, conv) / "index.json"
    index.parent.mkdir(parents=True, exist_ok=True)
    index.write_text(json.dumps({"schema": SCHEMA, "steps": [{"id": i} for i in range(7)]}), encoding="utf-8")
    native = chat_context(f"external:neyvia:scratch:{conv}", cwd=str(root), runs=[])
    require(native["source"] == "receipts" and native["usage"]["runs"] == 2 and native["usage"]["newTokens"] == 2000 and native["usage"]["cachedTokens"] == 8000,
            contract, f"a native chat must sum only its own receipts: {native['usage']}")
    require(native["usage"]["latest"] == {"newTokens": 1000, "cachedTokens": 5000, "totalTokens": 6000}, contract, "the latest run must be the newest receipt")
    require(native["fading"] == {"status": "faded", "faded": 3, "steps": 7}, contract, f"fading history must merge the receipt and the index: {native['fading']}")
    # Neyvia's summary is shown with the provider-measured input before and after, never the receipt's estimates.
    require(native["compactor"] == {"status": "compacted", "beforeTokens": 48_211, "afterTokens": 9377, "summaryCalls": 1}, contract,
            f"the compaction must carry its measured before/after and no estimate: {native['compactor']}")
    from .connected_sessions.chat_context import _compaction_view
    pending = _compaction_view({"status": "reused", "estimatedSourceInputTokens": 50_000, "estimatedReplayInputTokens": 9000,
                                "measuredBeforeInputTokens": 48_211, "measuredAfterInputTokens": None, "summaryCalls": 0})
    legacy = _compaction_view({"status": "compacted", "estimatedSourceInputTokens": 50_000, "estimatedReplayInputTokens": 9000, "summaryCalls": 1})
    require(pending["afterTokens"] is None and pending["beforeTokens"] == 48_211 and legacy["beforeTokens"] is None and legacy["afterTokens"] is None,
            contract, f"an unreported after, or a receipt with estimates only, must stay unknown: {pending} {legacy}")
    connected = chat_context("external:claude-code:scratch:x", cwd=str(root), runs=[{"usage": {"totalTokens": 700, "cachedInputTokens": 600}}])
    require(connected["source"] == "runs" and connected["usage"]["newTokens"] == 100 and connected["fading"] is None, contract, "a connected chat must read its broker runs only")
    nothing = chat_context("external:neyvia:scratch:conversation_none", cwd=str(root), runs=[])
    require(nothing == {"usage": None, "fading": None, "compactor": None, "source": "none"}, contract, f"a chat with no records must say so: {nothing}")
    return {"summary": "sums split runs, counts unknown apart", "native": native["usage"], "fadingSteps": 7, "connected": "runs", "empty": "none"}


_CARDS_SCRIPT = r"""
const m = await import(process.argv[1]);
const now = Date.parse("2026-10-15T12:00:00Z");
const iso = ms => new Date(now - ms).toISOString();
const H = 3600000;
const out = {
  ctxPercent: m.contextCard({ context: { usedTokens: 170000, windowTokens: 200000, autoCompactTokens: 180000 } }),
  ctxNew: m.contextCard({ usage: { runs: 3, newTokens: 52000, cachedTokens: 900000, unknownRuns: 1, latest: { newTokens: 1200, cachedTokens: 30000, totalTokens: 31200 } },
    compactions: { count: 2, last: { beforeTokens: 160000, afterTokens: 22000 } }, fading: { status: "faded", faded: 4 },
    compactor: { status: "compacted", beforeTokens: 50000, afterTokens: 9000 } }),
  ctxPending: m.contextCard({ compactor: { status: "compacted", beforeTokens: 48211, afterTokens: null } }),
  ctxSameAsItems: m.contextCard({ compactions: { count: 1, last: { beforeTokens: 48211, afterTokens: 9377 } }, compactor: { status: "reused", beforeTokens: 48211, afterTokens: 9377 } }),
  ctxEstimateOnly: m.contextCard({ compactor: { status: "compacted", sourceTokens: 50000, replayTokens: 9000 } }),
  ctxNotNeeded: m.contextCard({ compactor: { status: "not_needed", beforeTokens: 1, afterTokens: 2 } }),
  ctxLegacyFading: m.contextCard({ fading: { status: "faded", faded: 4, savedTokens: 3100 } }),
  ctxWindowUnknown: m.contextCard({ context: { usedTokens: 12000, windowTokens: null, windowSource: "unknown", autoCompactTokens: 27852 } }),
  ctxWindowUnreported: m.contextCard({ context: { usedTokens: 12000 } }),
  ctxTiny: m.contextCard({ context: { usedTokens: 900, windowTokens: 200000 } }),
  ctxZero: m.contextCard({ context: { usedTokens: 0, windowTokens: 200000 } }),
  ring: {
    none: m.contextRing(null), zero: m.contextRing({ used_tokens: 0, window_tokens: 200000 }),
    tiny: m.contextRing({ used_tokens: 900, window_tokens: 200000 }), justUnder: m.contextRing({ used_tokens: 1990, window_tokens: 200000 }),
    one: m.contextRing({ used_tokens: 2000, window_tokens: 200000 }), part: m.contextRing({ used_tokens: 74000, window_tokens: 200000, auto_compact_tokens: 170000 }),
    unknown: m.contextRing({ used_tokens: 12000, window_tokens: null, window_source: "unknown", auto_compact_tokens: 27852 }),
    unreported: m.contextRing({ used_tokens: 12000 }),
    locale12000: (12000).toLocaleString(),
  },
  ctxNone: m.contextCard({}),
  bgNone: m.backgroundCard({}),
  bg: m.backgroundCard({ helpers: [{ id: "h1", status: "running", children: [{ id: "h2", status: "done" }] }], autopilot: [{ runId: "a1", state: "planning" }], workflows: [{ runId: "w1", status: "completed" }] }),
  tidy: [m.tidyBarWorthwhile(20, 3), m.tidyBarWorthwhile(20, 10), m.tidyBarWorthwhile(100, 5), m.tidyBarWorthwhile(100, 4), m.tidyBarWorthwhile(0, 0), m.tidyBarWorthwhile(null, 12)],
  scope: [m.scopeLabel("hybrid"), m.scopeLabel("bogus")],
};
console.log(JSON.stringify(out));
"""


def _cards_model() -> dict:
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["node", "--input-type=module", "-e", _CARDS_SCRIPT, CARDS_MODEL.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, "chat.cards.headlines", "the chat cards model must load under node: " + done.stderr[-400:])
    return json.loads(done.stdout)


def _headlines_procedure(seen: dict) -> dict:
    contract = "chat.cards.headlines"
    percent = seen["ctxPercent"]
    # 85% with compaction at 90%: near the compaction point reads caution (amber); red is kept for a window the next request cannot fit.
    require(percent["headline"] == "85%" and percent["tone"] == "caution" and [row["id"] for row in percent["rows"]] == ["window", "trigger"],
            contract, f"a reported window must read as a percent with its trigger, amber near compaction: {percent}")
    new = seen["ctxNew"]
    require(new["headline"] == "52k new" and new["percent"] is None and [row["id"] for row in new["rows"]] == ["new", "cached", "unsplit", "latest", "compacted", "summary", "fading"],
            contract, f"without a window the card must lead with this chat's new tokens: {new['headline']} {[r['id'] for r in new['rows']]}")
    rows = {row["id"]: row["value"] for row in new["rows"]}
    require(rows["new"] == "52k" and rows["cached"] == "900k" and rows["compacted"] == "2 times · last 160k → 22k" and rows["summary"] == "50k → 9k input"
            and rows["fading"] == "4 older steps as notes" and rows["unsplit"] == "1 run of 3" and "1 without a breakdown" in new["rows"][0]["hint"], contract, f"context rows: {rows}")
    summary_hint = next(row["hint"] for row in new["rows"] if row["id"] == "summary")
    require("provider reported" in summary_hint and "stimat" not in summary_hint, contract, f"the summary row must say its numbers are provider-measured: {summary_hint}")
    value = lambda card, row_id: next((row["value"] for row in card["rows"] if row["id"] == row_id), None)
    require(value(seen["ctxPending"], "summary") == "48k → after: measured on the next reply", contract,
            f"an after not yet reported must say so, never an estimate: {seen['ctxPending']['rows']}")
    require(value(seen["ctxSameAsItems"], "summary") is None and value(seen["ctxSameAsItems"], "compacted") == "1 time · last 48k → 9.4k", contract,
            "the measured pair already on the Compacted row must not repeat as a second row")
    require(value(seen["ctxEstimateOnly"], "summary") == "before not measured → after: measured on the next reply" and value(seen["ctxNotNeeded"], "summary") is None,
            contract, f"estimate-only fields must never show as numbers: {seen['ctxEstimateOnly']['rows']}")
    require(value(seen["ctxLegacyFading"], "fading") == "4 older steps as notes", contract, "fading history must not show an unmeasured token figure")
    unknown = seen["ctxWindowUnknown"]
    require(unknown["percent"] is None and unknown["headline"] == "12k tokens" and value(unknown, "window") == "12k · window not known"
            and value(unknown, "trigger") == "28k" and value(seen["ctxWindowUnreported"], "window") == "12k · window not reported yet",
            contract, f"an assumed window must read as not known, with no percent: {unknown}")
    require(seen["ctxTiny"]["headline"] == "<1%" and seen["ctxTiny"]["percentText"] == "<1%" and seen["ctxZero"]["headline"] == "0%", contract,
            f"a measured 0 reads 0% and a non-zero share under 1% reads <1%: {seen['ctxTiny']['headline']} {seen['ctxZero']['headline']}")
    require(seen["ctxNone"] == {"headline": "—", "percent": None, "percentText": None, "tone": "", "rows": []}, contract, "an unreported context must read —, never zero")
    require(seen["bgNone"]["headline"] == "None" and seen["bg"]["headline"] == "2 running" and seen["bg"]["total"] == 4
            and [row["depth"] for row in seen["bg"]["rows"]] == [0, 1, 0, 0], contract, f"background tasks: {seen['bg']['headline']}")
    require(seen["scope"] == ["Your apps, run by Neyvia", "All chats"], contract, "search scope labels")
    return {"context": [percent["headline"], new["headline"], "—"], "background": seen["bg"]["headline"]}


def _measured_compaction_procedure(scratch=None) -> dict:
    """Neyvia's compaction before/after are the provider's reported input tokens, end to end on scratch records:
    SessionCompactor (real policy, meter, checkpoint and sidecar) -> its events -> the live and saved compaction
    items -> the Context card's facts. Only the summarizer is local; no provider is called."""
    import asyncio
    import tempfile
    from .chat_stream import append_chat_stream, begin_chat_stream, stream_compactions
    from .compaction_policy import CompactionPolicy, ContextMeter
    from .connected_sessions.chat_context import _compaction_view
    from .connected_sessions.neyvia_items import LiveTurn, turn_items
    from .session_compaction import SessionCompactor
    contract = "chat.context.measured-compaction"
    base = Path(scratch) if scratch else Path(tempfile.mkdtemp(prefix="measured-compaction-"))
    root = base / "measured-compaction"
    root.mkdir(parents=True, exist_ok=True)
    path = root / ".agent_control" / "neyvia_agent" / "compaction" / "route.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    for stale in (path, path.with_name(path.stem + ".measured.json")):
        stale.unlink(missing_ok=True)
    events: list[dict] = []

    async def summarize(_previous, _rows):
        return json.dumps({"goals": ["User request: keep the report going"], "constraints": [], "decisions": [], "completed_actions": [],
                           "pending_work": [], "failures": [], "important_files": [], "next_steps": []})

    policy = CompactionPolicy("scratch/measured", context_tokens=120_000, input_limit=120_000, output_reserve=8000, source="route-override")
    make = lambda: SessionCompactor(path, summarize, emit=events.append, policy=policy, meter=ContextMeter("Scratch instructions.", []))
    items = []
    for index in range(12):
        items += [{"role": "user", "content": f"Request {index}: " + "detail " * 2400},
                  {"role": "assistant", "content": f"Answer {index}: " + "result " * 2400}]
    items.append({"role": "user", "content": "Latest request."})
    compactor = make()
    compactor.observe(91_406)  # the provider's input_tokens for the last call before the compaction
    require(compactor.stats["measuredBeforeInputTokens"] is None, contract, "a call with no compaction yet must not invent a before")
    replay = asyncio.run(compactor.compact(items))
    stats = dict(compactor.stats)
    completed = [e["data"] for e in events if e.get("data", {}).get("eventType") == "context.compaction.completed"]
    require(stats["status"] == "compacted" and len(replay) < len(items) and stats["measuredBeforeInputTokens"] == 91_406
            and stats["measuredAfterInputTokens"] is None and completed and completed[-1]["beforeTokens"] == 91_406,
            contract, f"the compaction must take its before from the last provider report: {stats.get('status')} {completed}")
    require(_compaction_view(stats) == {"status": "compacted", "beforeTokens": 91_406, "afterTokens": None, "summaryCalls": stats["summaryCalls"]},
            contract, "until the first call after compaction reports, the card's after must stay unknown")
    compactor.observe(18_532)  # the first call after it
    compactor.observe(19_004)  # a later call never moves the after
    measured = [e["data"] for e in events if e.get("data", {}).get("eventType") == "context.compaction.measured"]
    require(compactor.stats["measuredAfterInputTokens"] == 18_532 and len(measured) == 1
            and (measured[0]["beforeTokens"], measured[0]["afterTokens"]) == (91_406, 18_532),
            contract, f"the after must be the first post-compaction report only: {measured}")
    next_run = make()  # a later run of the same chat and route reuses the checkpoint and its measured pair
    require((next_run.stats["measuredBeforeInputTokens"], next_run.stats["measuredAfterInputTokens"]) == (91_406, 18_532)
            and next_run.measured["lastInputTokens"] == 19_004, contract, "the measured pair and last report must survive into the next run")
    reused = asyncio.run(next_run.compact(items + [{"role": "assistant", "content": "ok"}, {"role": "user", "content": "And now?"}]))
    require(next_run.stats["status"] == "reused" and reused and _compaction_view(dict(next_run.stats))["afterTokens"] == 18_532,
            contract, f"a reused summary keeps the measured pair: {next_run.stats.get('status')}")
    for bad in (0, -5, True, 3.5, None):
        next_run.observe(bad)
    require(next_run.measured["lastInputTokens"] == 19_004, contract, "an unreported or malformed usage must not replace a measurement")

    # Live: the running turn's compaction row fills from the same events.
    live = LiveTurn("external:neyvia:scratch:conversation_measured", "turn_measured", 1)
    stream = [{"kind": "runtime.progress", "message": "Compacting saved conversation automatically", "at": 1_760_000_000,
               "data": {"eventType": "context.compaction.started", "policy": policy.receipt()}},
              {"kind": "runtime.progress", "message": "Compacting saved conversation", "at": 1_760_000_001,
               "data": {"eventType": "context.compaction.progress", "summaryCalls": 1}},
              *[{**e, "at": 1_760_000_002} for e in events if e.get("data", {}).get("eventType") == "context.compaction.completed"],
              {"kind": "runtime.progress", "message": "", "at": 1_760_000_003, "data": {"eventType": "context.usage", "inputTokens": 18_532,
               "contextTokens": 120_000, "windowSource": "route-override", "triggerTokens": policy.trigger}},
              *[{**e, "at": 1_760_000_003} for e in events if e.get("data", {}).get("eventType") == "context.compaction.measured"]]
    updates = live.apply(stream)
    rows = [u["item"] for u in updates if u.get("type") in {"item.added", "item.updated"} and u["item"]["kind"] == "compaction"]
    require(rows and rows[-1]["data"]["state"] == "completed" and (rows[-1]["data"]["beforeTokens"], rows[-1]["data"]["afterTokens"]) == (91_406, 18_532),
            contract, f"the live compaction row must show before at completion and after once measured: {[r['data'] for r in rows]}")

    # Saved: the turn's stream gives the stored turn the same pair; a summary call is not a second compaction.
    turn_id = "turn_measured_saved"
    require(begin_chat_stream(root, turn_id), contract, "scratch stream could not start")
    for event in stream:
        append_chat_stream(root, turn_id, event)
    receipt = {"toolTimeline": [{"at": "2026-10-19T08:00:00Z", "kind": "runtime.progress", "summary": "Compacting saved conversation automatically", "status": "recorded"},
                                {"at": "2026-10-19T08:00:01Z", "kind": "runtime.progress", "summary": "Compacting saved conversation", "status": "recorded"},
                                {"at": "2026-10-19T08:00:02Z", "kind": "runtime.progress", "summary": "Conversation compacted; continuing", "status": "recorded"}]}
    turn = {"turnId": turn_id, "role": "assistant", "content": "Done.", "createdAt": "2026-10-19T08:00:03Z",
            "metadata": {"runtimeResult": {"runtime": "neyvia-agent", "status": "completed", "compartment": {"turnReceipt": receipt}}}}
    saved, _ = turn_items(turn, 1, None, None, lambda: stream_compactions(root, turn_id))
    stored = [item.data for item in saved if item.kind == "compaction"]
    require(stored == [{"state": "completed", "beforeTokens": 91_406, "afterTokens": 18_532, "text": "Conversation compacted; continuing"}],
            contract, f"the saved turn must show one compaction with its measured pair: {stored}")
    unmeasured, _ = turn_items(turn, 1, None, None, lambda: [])
    require([item.data["beforeTokens"] for item in unmeasured if item.kind == "compaction"] == [None], contract, "a turn without measurements must stay unknown")
    return {"before": 91_406, "after": 18_532, "nextRun": "reused with the same pair", "live": "filled", "saved": "filled", "summaryCallRows": 0}


def _window_unknown_procedure(seen: dict, scratch=None) -> dict:
    """An assumed window (no models.dev entry and no owner override, or the DeepSeek bootstrap) is reported as not
    known from the policy through the event projection to the ring; real sources keep their size."""
    import os
    import tempfile
    from .compaction_policy import resolve_policy
    from .connected_sessions.neyvia_items import LiveTurn, native_context
    contract = "chat.context.window-unknown"
    base = Path(scratch) if scratch else Path(tempfile.mkdtemp(prefix="window-unknown-"))
    root = base / "window-unknown"
    (root / ".agent_control").mkdir(parents=True, exist_ok=True)
    (root / "config").mkdir(parents=True, exist_ok=True)
    (root / ".agent_control/provider_model_catalog.modelsdev.json").write_text(json.dumps({"fetchedAt": "2026-10-19T00:00:00Z", "catalog": {
        "listed": {"models": {"model-a": {"limit": {"context": 200_000, "output": 32_000}}, "model-nolimit": {"name": "no context size"}}}}}), encoding="utf-8")
    (root / "config/neyvia_context_policy.json").write_text(json.dumps({"routes": {"owned/model-b": {"contextTokens": 64_000}}}), encoding="utf-8")
    saved = os.environ.pop("NEYVIA_CONTEXT_CATALOG_ROOT", None)
    try:
        policies = {name: resolve_policy(root, *route) for name, route in {
            "catalog": ("listed", "model-a"), "override": ("owned", "model-b"), "fallback": ("nowhere", "model-c"),
            "noSize": ("listed", "model-nolimit"), "bootstrap": ("deepseek", "deepseek-v4-pro")}.items()}
    finally:
        if saved is not None:
            os.environ["NEYVIA_CONTEXT_CATALOG_ROOT"] = saved
    known = {name: (p.window_known, p.source, p.context_tokens) for name, p in policies.items()}
    require(known["catalog"] == (True, "models.dev-cache", 200_000) and known["override"] == (True, "route-override", 64_000)
            and known["fallback"][:2] == (False, "unknown-model-conservative-fallback") and known["noSize"][:2] == (False, "unknown-model-conservative-fallback")
            and known["bootstrap"][0] is False and all(p.receipt()["windowKnown"] == p.window_known for p in policies.values()),
            contract, f"only models.dev and owner overrides count as a known window: {known}")
    assumed = native_context({"inputTokens": 12_000, "contextTokens": None, "windowSource": "unknown", "triggerTokens": 27_852})
    real = native_context({"inputTokens": 12_000, "contextTokens": 200_000, "windowSource": "models.dev-cache", "triggerTokens": 170_000})
    legacy = native_context({"inputTokens": 12_000, "contextTokens": 200_000, "triggerTokens": 170_000})
    require((assumed.window_tokens, assumed.window_source, assumed.auto_compact_tokens) == (None, "unknown", 27_852)
            and (real.window_tokens, real.window_source) == (200_000, "models.dev-cache") and (legacy.window_tokens, legacy.window_source) == (200_000, None),
            contract, f"projection: {assumed} {real} {legacy}")
    live = LiveTurn("external:neyvia:scratch:conversation_window", "turn_window", 1)
    out = live.apply([{"kind": "runtime.progress", "message": "Compacting saved conversation automatically", "at": 1_760_000_000,
                       "data": {"eventType": "context.compaction.started", "policy": policies["fallback"].receipt()}},
                      {"kind": "runtime.progress", "message": "", "at": 1_760_000_001,
                       "data": {"eventType": "context.usage", "inputTokens": 12_000, "contextTokens": None, "windowSource": "unknown", "triggerTokens": 27_852}}])
    contexts = [u["context"] for u in out if u.get("type") == "context.updated"]
    require(contexts and all(c["window_tokens"] is None for c in contexts) and contexts[-1]["window_source"] == "unknown" and contexts[-1]["used_tokens"] == 12_000,
            contract, f"a live run on an assumed window must never send its size: {contexts}")
    ring = seen["ring"]
    require(ring["none"] is None and ring["zero"]["label"] == "0%" and ring["tiny"]["label"] == "<1%" and ring["justUnder"]["label"] == "<1%"
            and ring["one"]["label"] == "1%" and ring["part"]["label"] == "37%", contract, f"ring percent must be the real value, <1% under one percent: {ring}")
    unknown = ring["unknown"]
    require(unknown["known"] is False and unknown["label"] == "12k tokens"
            and unknown["title"].startswith(f"{ring['locale12000']} tokens in context · window not known") and "%" not in unknown["label"]
            and ring["unreported"]["title"].endswith("window not reported") and ring["unreported"]["label"] == "12k tokens",
            contract, f"an unknown window reads as tokens in context, never a percent: {unknown} {ring['unreported']}")
    return {"known": {name: value[0] for name, value in known.items()}, "ring": {k: v.get("label") if isinstance(v, dict) else v for k, v in ring.items()}}


def _optional_cards_procedure(seen: dict) -> dict:
    contract = "chat.cards.optional-active"
    # 17 Dec: the panel beside a chat says what is true of that chat; work of the whole PC has its own screens.
    cards = (CARDS_MODEL.parent / "NxChatCards.jsx").read_text(encoding="utf-8")
    other = [name for name in ("state.nightshift", "useLaya", "NxLaya", 'id="nightshift"', 'id="laya"') if name in cards]
    require(not other, contract, f"a chat's Details shows the PC's own work again: {other}")
    tidy = seen["tidy"]
    require(tidy == [False, True, True, False, False, False], "chat.sidebar.tidy-bar", f"stale bar thresholds: {tidy}")
    return {"otherWork": other, "tidyBar": tidy}


def _autopilot_remove_procedure(scratch=None) -> dict:
    """The owner's Remove on a held Autopilot run (neyvia_autopilot.dismiss) on a scratch workspace and its real bus."""
    import tempfile
    import time
    from types import SimpleNamespace
    from . import neyvia_autopilot as autopilot
    from .ui_command_bus import bus_for
    contract = "chat.autopilot.remove"
    base = Path(scratch) if scratch else Path(tempfile.mkdtemp(prefix="autopilot-remove-"))
    root = base / "autopilot-remove"
    root.mkdir(parents=True, exist_ok=True)
    published = []
    service = SimpleNamespace(bus=bus_for(root), call=lambda name, args: published.append((name, args)))
    session = "external:neyvia:scratch:conversation_ap1"
    asks = ["Fix everything that fails in the autopilot test", "Use the newest image models"]

    def write(identity, status, run_asks, sid=session):
        run = {"schema": "neyvia.autopilot.v1", "runId": identity, "requestId": "r-" + identity[:6], "text": "x", "sessionId": sid,
               "scopeTools": ["workspace.read"], "status": status, "startedAt": time.time() - 60, "maxSeconds": 600,
               "items": [{"ask": ask, "status": "blocked" if status == "blocked" and not index else "pending"} for index, ask in enumerate(run_asks)],
               "models": [], "error": "No safe scoped manual procedure fulfills this ask" if status == "blocked" else ""}
        (autopilot.storage(service) / (identity + ".json")).write_text(json.dumps(run), encoding="utf-8")
        return run

    held, live = "a" * 32, "b" * 32
    write(held, "blocked", asks)
    write(live, "running", ["Something still working"], sid=session + "x")
    service.bus.put("plan:" + session, {"items": [{"id": str(i + 1), "text": ask, "status": "pending"} for i, ask in enumerate(asks)], "source": "neyvia-intent"})
    service.bus.put("cl:task-goals:" + session, ["goal"])
    noop = lambda *args, **kwargs: None
    call = lambda name, args: autopilot.call(service, name, args, registry=object(), dispatcher=noop)
    refused = call("autopilot.dismiss", {"runId": live})
    require(refused["ok"] is False and not autopilot.load(service, live).get("dismissed"), contract, "a working run was removed without Stop")
    done = call("autopilot.dismiss", {"runId": held})
    saved = autopilot.load(service, held)
    require(done["ok"] is True and done["clearedChecklist"] is True and saved["dismissed"] is True and saved.get("dismissedAt"),
            contract, f"Remove must mark the held run removed on the PC: {done}")
    require(saved["status"] == "blocked" and saved["error"].startswith("No safe"), contract, "Remove must keep the run's recorded status and reason")
    require(service.bus.get("plan:" + session, "missing") is None and service.bus.get("cl:task-goals:" + session) == [],
            contract, "the checklist (and so the chat's Mission) the run mirrored must be cleared with it")
    # A late save of an older in-memory copy must not bring the run or its checklist back.
    stale = {**saved}
    stale.pop("dismissed"); stale.pop("dismissedAt", None)
    autopilot.save(service, stale)
    require(autopilot.load(service, held).get("dismissed") is True and not published and service.bus.get("plan:" + session, "missing") is None,
            contract, "a later save resurrected a removed run or its checklist")
    resumed = call("autopilot.resume", {"runId": held})
    require(resumed["ok"] is False and "removed" in resumed["error"] and autopilot.load(service, held)["status"] == "blocked",
            contract, f"a removed run must stay off: {resumed}")
    # A chat checklist that isn't this run's mirror is the agent's own and stays.
    other = "c" * 32
    write(other, "stopped", ["Another ask"], sid=session + "y")
    service.bus.put("plan:" + session + "y", {"items": [{"id": "1", "text": "The agent's own step", "status": "pending"}]})
    kept = call("autopilot.dismiss", {"runId": other})
    require(kept["ok"] is True and kept["clearedChecklist"] is False and service.bus.get("plan:" + session + "y")["items"][0]["text"] == "The agent's own step",
            contract, "Remove cleared a checklist that wasn't the run's mirror")
    again = call("autopilot.resume", {"runId": other})
    require(again["ok"] is False and not published, contract, f"a removed stopped run turned back on: {again}")
    require("autopilot_dismiss_command" in autopilot.COMMANDS, contract, "the desktop allowlist must carry the Remove command")
    return {"workingRefused": True, "held": {"dismissed": True, "status": "blocked"}, "mirrorCleared": True,
            "lateSave": "kept removed", "resume": "refused (held and stopped)", "foreignChecklist": "kept"}


_AUTOPILOT_SCRIPT = r"""
const m = await import(process.argv[1]);
const t = await import(process.argv[2]);
const c = await import(process.argv[3]);
const run = (status, extra = {}) => m.shapeRun({ runId: "r", status, items: [{ ask: "Fix the test", status: status === "blocked" ? "blocked" : status === "completed" ? "completed" : "pending" }, { ask: "Use new models", status: status === "completed" ? "completed" : "pending" }], models: [], ...extra });
const out = {
  mirror: [
    m.mirrorsPlan({ items: [{ ask: "A" }, { ask: "B" }] }, { items: [{ text: "A" }, { text: "B" }] }),
    m.mirrorsPlan({ items: [{ ask: "A" }, { ask: "B" }] }, { items: [{ text: "A" }] }),
    m.mirrorsPlan({ items: [{ ask: "A" }] }, { items: [{ text: "Agent's own" }] }),
    m.mirrorsPlan({ items: [] }, { items: [] }),
    m.mirrorsPlan(null, null),
  ],
  blocked: m.runSentence(run("blocked", { error: "No safe scoped manual procedure fulfills this ask" })),
  stopped: m.runSentence(run("stopped")),
  completed: m.runSentence(run("completed")),
  running: m.runSentence(m.shapeRun({ runId: "r", status: "running", items: [{ ask: "Fix the test", status: "completed" }, { ask: "Use new models", status: "in_progress" }], models: [] })),
  waiting: m.runSentence(run("waiting_approval", { waiting: { reason: "it wants to edit a file outside its scope" } })),
  labels: ["planning", "running", "completed", "blocked", "waiting_approval", "stopped"].map(s => m.statusOf(s).label),
  unknownError: m.plainProblem("Disk full."),
  mission: [t.headline({ state: "running", stages: [{ id: "goal", status: "done" }, { id: "work", status: "active", note: "" }] }),
    t.headline({ state: "attention", stages: [{ id: "issue", status: "attention", note: "a check failed" }] })],
  background: c.backgroundCard({ autopilot: [{ runId: "a", status: "blocked", dismissed: true, text: "Removed" }, { runId: "b", status: "running", text: "Fix the test" }] }),
  // The PC's word on the worker (autopilot.get/stop "active"): a saved "running" with no live worker isn't running.
  worker: [m.workerView(run("running", { workerActive: false })), m.workerView(run("running", { stopping: true, workerActive: true })),
    m.workerView(run("running", { workerActive: true })), m.workerView(run("stopped", { stopping: true, stopRequested: true }))].map(r => ({ live: r.live, label: r.state.label, sentence: m.runSentence(r) })),
  workerCard: c.backgroundCard({ autopilot: [{ runId: "g", status: "running", workerActive: false, text: "Gone" }, { runId: "s", status: "running", stopping: true, text: "Stopping" }] }).rows.map(r => [r.status, r.live]),
  workerHeadline: c.backgroundCard({ autopilot: [{ runId: "g", status: "running", workerActive: false, text: "Gone" }] }).headline,
};
console.log(JSON.stringify(out));
"""


def _autopilot_item_procedure() -> dict:
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.autopilot.one-item"
    model = REPO / "web/src/neyvia/next/nxAutopilotModel.js"
    timeline = REPO / "web/src/neyvia/next/nxMissionTimelineModel.js"
    done = subprocess.run(["node", "--input-type=module", "-e", _AUTOPILOT_SCRIPT, model.as_uri(), timeline.as_uri(), CARDS_MODEL.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the Autopilot model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    require(seen["mirror"] == [True, False, False, False, False], contract, f"only the run's own checklist counts as its mirror: {seen['mirror']}")
    require(seen["blocked"] == "Stuck at step 1 of 2: it found no safe way to do this within what it may touch, so it changed nothing. Nothing is running.",
            contract, f"a held run must say why in plain words: {seen['blocked']}")
    require(seen["stopped"] == "Turned off. Nothing is running." and seen["completed"] == "Finished all 2 steps."
            and seen["running"] == "Working on step 2 of 2: Use new models" and seen["waiting"] == "Waiting for you: it wants to edit a file outside its scope.",
            contract, f"run sentences: {seen}")
    require(seen["labels"] == ["Making the checklist", "Working", "Done", "Stuck", "Waiting for you", "Turned off"] and not any("Held" in label for label in seen["labels"]),
            contract, f"status words: {seen['labels']}")
    require(seen["unknownError"] == "Disk full", contract, "an unknown recorded error must be shown as recorded")
    require(seen["mission"] == ["Work under way", "Needs attention: a check failed"], contract, f"Goal card lines must be plain: {seen['mission']}")
    worker = seen["worker"]
    require([(row["live"], row["label"]) for row in worker] == [(False, "Not running"), (True, "Stopping…"), (True, "Working"), (False, "Turned off")]
            and worker[0]["sentence"].startswith("Nothing on the PC is working on it now") and worker[1]["sentence"].startswith("Ending the action under way"),
            contract, f"a run whose worker the PC reports gone must not show as running, and Stop reads Stopping… until it returns: {worker}")
    require(seen["workerCard"] == [["not_running", False], ["stopping", True]] and seen["workerHeadline"] == "1 not running",
            contract, f"the Background tasks card follows the worker too: {seen['workerCard']}, {seen['workerHeadline']}")
    background = seen["background"]
    require([row["title"] for row in background["rows"]] == ["Fix the test"] and background["headline"] == "1 running",
            contract, f"a removed run must leave the Background tasks card too: {background}")
    return {"mirror": seen["mirror"], "blocked": seen["blocked"], "labels": seen["labels"], "goalCard": seen["mission"], "backgroundAfterRemove": background["headline"]}


def _routines_manage_procedure(scratch=None) -> dict:
    """Saved routines: the owner's Delete (neyvia_workflows.delete_workflow over /api/ui/workflows) and the library's
    scheduled runs, on a scratch workspace through the real workspace tools and scheduler."""
    import os
    import tempfile
    from . import neyvia_workflows as wf
    from .neyvia_workspace_tools import workspace_for
    contract = "chat.routines.manage"
    base = Path(scratch) if scratch else Path(tempfile.mkdtemp(prefix="routines-manage-"))
    root = base / "routines-manage"
    root.mkdir(parents=True, exist_ok=True)
    previous_root = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    try:
        service = workspace_for(root)
        listed = {row["id"]: row for row in wf.call(service, "workflow.list", {})["workflows"]}
        starter = "photo-layered-edit"
        require(starter in listed, contract, f"the starter {starter} must be seeded: {sorted(listed)}")
        mine = {**wf.load_workflow(service, starter), "id": "my-routine", "title": "My routine"}
        for key in ("source", "starterSha256", "version", "createdAt", "updatedAt"):
            mine.pop(key, None)
        wf.call(service, "workflow.save", {"workflow": mine})
        wf.call(service, "workflow.save", {"workflow": {**mine, "description": "second version"}})
        scheduled = wf.call(service, "workflow.schedule", {"id": "my-routine", "requestId": "routines-manage-1", "afterSeconds": 3600})
        schedule_id = str((scheduled.get("schedule") or {}).get("id") or "")
        row = {r["id"]: r for r in wf.call(service, "workflow.list", {})["workflows"]}["my-routine"]
        require(row["version"] == 2 and [entry["id"] for entry in row["scheduled"]] == [schedule_id] and schedule_id,
                contract, f"the library must list the routine's upcoming scheduled run: {row.get('scheduled')}")
        try:
            wf.call(service, "workflow.delete", {"id": "my-routine"})
            agent_refused = False
        except PermissionError:
            agent_refused = True
        require(agent_refused, contract, "an agent's workflow.delete must be refused; Delete is the owner's alone")
        done = wf.call(service, "workflow.delete", {"id": "my-routine"}, owner=True)
        library = wf.storage(service) / "library"
        require(done["ok"] and done["cancelledSchedules"] == [schedule_id] and not list(library.glob("my-routine*.json")),
                contract, f"Delete must take every version out of the library and cancel its scheduled runs: {done}")
        trash = Path(wf.deleted_workflows(service)["my-routine"]["trash"])
        require(sorted(path.name for path in trash.glob("*.json")) == ["my-routine.json", "my-routine.v1.json"],
                contract, "Delete keeps the files recoverable in the routine trash")
        from .follow_ups import find
        schedule_row = find(service.bus, schedule_id) or {}
        require(schedule_row.get("status") != "waiting", contract, f"the cancelled scheduled run must not still be waiting: {schedule_row}")
        wf.call(service, "workflow.delete", {"id": starter}, owner=True)
        after = {r["id"] for r in wf.call(service, "workflow.list", {})["workflows"]}
        require(starter not in after and "my-routine" not in after, contract, "a deleted starter must not be seeded back")
        wf.call(service, "workflow.save", {"workflow": mine})
        back = {r["id"] for r in wf.call(service, "workflow.list", {})["workflows"]}
        require("my-routine" in back and "my-routine" not in wf.deleted_workflows(service), contract, "saving the routine again brings it back")
    finally:
        if previous_root is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous_root
    return {"scheduledListed": True, "agentDelete": "refused", "ownerDelete": "versions trashed, schedule cancelled",
            "starterDeleted": "not re-seeded", "savedAgain": "back"}


_ROUTINE_LINE_SCRIPT = r"""
const m = await import(process.argv[1]);
console.log(JSON.stringify([
  m.libraryLine({ source: "starter", steps: 2, version: 1, runs: 0 }),
  m.libraryLine({ source: "saved", steps: 1, version: 3, runs: 1, lastRun: { status: "failed" } }),
  m.libraryLine({ source: "saved", steps: 4, version: 1, runs: 5, lastRun: { status: "completed" } }),
  m.whenText({}),
  m.whenText({ due: 1760598000 }).length > 0,
  // B23: the run's authority in plain words, the observer's verdict per step, the composer's mode as an access level.
  m.authorityLine({ access: "workspace", reason: "the access this chat runs with" }),
  m.authorityLine({ access: "full-access" }),
  m.authorityLine({}),
  m.effectOf({ observer: { passed: true, expectation: "the note reads back with the text written" } }),
  m.effectOf({ effect: { passed: false, expectation: "the file exists", reason: "not found" } }),
  m.effectOf({}),
  ["workspace-write", "bypassPermissions", "plan", "something-new", ""].map(m.accessOf),
  (r => [r.refused, r.authority?.access, r.steps[0].refused])(m.shapeRun({ runId: "r", status: "failed", authority: { access: "read-only" },
    steps: [{ id: "a", status: "failed", attempts: [{ kind: "refused" }] }], workflow: { steps: [{ id: "a", kind: "tool", tool: "workspace.write" }] } })),
]));
"""


def _routine_line_procedure() -> dict:
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.routines.manage"
    model = REPO / "web/src/neyvia/next/nxWorkflowModel.js"
    done = subprocess.run(["node", "--input-type=module", "-e", _ROUTINE_LINE_SCRIPT, model.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the routine model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    require(seen[:3] == ["Starter you can copy · 2 steps · never run", "Saved by you · 1 step · version 3 · ran 1 time, last run: a step failed",
                         "Saved by you · 4 steps · ran 5 times, last run: finished"] and seen[3] == "" and seen[4] is True,
            contract, f"Saved routines lines must be plain: {seen}")
    require(seen[5:8] == ["Runs with Workspace access: the access this chat runs with", "Runs with Full access", ""],
            contract, f"a run says the access it has in plain words: {seen[5:8]}")
    require(seen[8] == {"passed": True, "text": "Effect seen: the note reads back with the text written"}
            and seen[9] == {"passed": False, "text": "Effect not seen: the file exists (not found)"} and seen[10] is None,
            contract, f"each step shows the observer's verdict: {seen[8:11]}")
    require(seen[11] == ["workspace", "full-access", "read-only", "", ""] and seen[12] == [True, "read-only", True],
            contract, f"the composer's mode maps to an access level and a refused run is marked: {seen[11:13]}")
    return {"lines": seen[:3]}


def _reply_once_procedure() -> dict:
    """A turn whose only streamed message is its saved reply shows it once, however the runtime labelled it."""
    from .connected_sessions.neyvia_items import turn_items
    contract = "chat.reply.shown-once"
    reply = "Coucou Mamie,\n\nOn apporte le dessert dimanche."
    seen = {}
    for label in ("mid_report", "final_answer", None):
        segment = {"id": "message-1", "kind": "assistant_message", "text": reply, **({"messageKind": label} if label else {})}
        turn = {"turnId": f"turn-{label}", "role": "assistant", "content": reply, "source": "chat",
                "createdAt": "2026-12-11T00:40:00Z",
                "metadata": {"runtimeResult": {"status": "completed", "compartment": {"turnReceipt": {
                    "status": "completed", "activitySegments": [segment]}}}}}
        items, _ = turn_items(turn, 1)
        texts = [item.data.get("text") for item in items if item.kind == "assistant"]
        seen[str(label)] = len(texts)
        require(texts == [reply], contract, f"the reply must show once (streamed as {label}): {texts}")
    # A real progress update before a different final reply stays visible.
    early = {"id": "message-1", "kind": "assistant_message", "messageKind": "mid_report", "text": "Looking at the menu first."}
    turn = {"turnId": "turn-two", "role": "assistant", "content": reply, "source": "chat", "createdAt": "2026-12-11T00:40:00Z",
            "metadata": {"runtimeResult": {"status": "completed", "compartment": {"turnReceipt": {
                "status": "completed", "activitySegments": [early, {**early, "id": "message-2", "text": reply}]}}}}}
    items, _ = turn_items(turn, 1)
    texts = [item.data.get("text") for item in items if item.kind == "assistant"]
    require(texts == [early["text"], reply], contract, f"a progress update before the reply stays: {texts}")
    return {"rows": seen}


_MEMORY_IDS_SCRIPT = r"""
const { hideMemoryIds } = await import(process.argv[1]);
const { progressSentence } = await import(process.argv[1].replace("nxMemoryCitations.js", "nxOverviewPresentation.js"));
const id = "mem_00ebbb672ad64917b7f50e097eca9323";
console.log(JSON.stringify([
  hideMemoryIds("Here it is in French (since Gran only reads French \u2014 `" + id + "`, r1):\n\n> Coucou Mamie, dimanche ! \u00c0 dimanche !"),
  hideMemoryIds("Gran reads French (memory `" + id + "`, r1)."),
  hideMemoryIds("Call foo() with mem_short."),
  hideMemoryIds("A message for Gran in French (per `" + id + "` r1: Gran only reads French):"),
  progressSentence("Here it is in French (since Gran only reads French \u2014 `" + id + "`, r1):\n\n> Coucou Mamie,\n>\n> On apporte le dessert !"),
]));
"""


_SENT_TEXT_SCRIPT = r"""
const { visibleUserText } = await import(process.argv[1]);
const asked = "Plan Sunday lunch for six.";
console.log(JSON.stringify([
  visibleUserText("<neyvia-said>\n- \"Gran only reads French.\"\n</neyvia-said>\n\n" + asked + "\n\nM Neyvia intent context (not a new request):\nM Current intent brief {\"id\":\"x\"}"),
  visibleUserText(asked),
]));
"""


def _sent_text_procedure() -> dict:
    """A sent message shows only the typed words: no said lines and no intent brief, even when a harness echoes them."""
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.sent.only-typed-words"
    model = REPO / "web/src/neyvia/next/nxChatPresentation.js"
    done = subprocess.run(["node", "--input-type=module", "-e", _SENT_TEXT_SCRIPT, model.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the presentation model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    require(seen == ["Plan Sunday lunch for six.", "Plan Sunday lunch for six."], contract, f"only the typed words show: {seen}")
    from .memory_recall import visible_chat_text
    from .intent_brief import CONTEXT_START
    require(visible_chat_text("Plan Sunday lunch for six." + CONTEXT_START + "M Current intent brief {}") == "Plan Sunday lunch for six.",
            contract, "titles and stored views drop the intent brief too")
    return {"shown": seen[0]}


def _memory_ids_procedure() -> dict:
    """The reply drawn in the thread leaves out raw memory citations; the stored reply keeps them (use evidence)."""
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.reply.memory-ids-hidden"
    model = REPO / "web/src/neyvia/next/nxMemoryCitations.js"
    done = subprocess.run(["node", "--input-type=module", "-e", _MEMORY_IDS_SCRIPT, model.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the citation model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    require(seen == ["Here it is in French (since Gran only reads French):\n\n> Coucou Mamie, dimanche ! \u00c0 dimanche !",
                     "Gran reads French.", "Call foo() with mem_short.",
                     "A message for Gran in French (Gran only reads French):",
                     "Here it is in French (since Gran only reads French): Coucou Mamie, On apporte le dessert !"],
            contract, f"raw memory ids must not be drawn, in the thread or in Home and sidebar previews: {seen}")
    body = (REPO / "web/src/neyvia/NeyviaMessageBody.jsx").read_text(encoding="utf-8")
    require("hideMemoryIds(text)" in body, contract, "every drawn message goes through hideMemoryIds")
    return {"drawn": seen[0].split("\n")[0]}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    cases = []
    if wants("chat.archive.owner-read-only"):
        cases.append({"id": "chat.archive", "contracts": ["chat.archive.owner-read-only"], "ok": True, "observed": _archive_procedure()})
    if wants("chat.archive.stored-native"):
        cases.append({"id": "chat.archive-stored-native", "contracts": ["chat.archive.stored-native"], "ok": True, "observed": _stored_native_procedure(scratch)})
    if wants("chat.opencode.free-tier-model"):
        cases.append({"id": "chat.opencode", "contracts": ["chat.opencode.free-tier-model"], "ok": True, "observed": _opencode_procedure()})
    if wants("chat.cards.context-facts"):
        cases.append({"id": "chat.cards-context", "contracts": ["chat.cards.context-facts"], "ok": True, "observed": _context_facts_procedure(scratch)})
    if wants("chat.context.measured-compaction"):
        cases.append({"id": "chat.context-measured-compaction", "contracts": ["chat.context.measured-compaction"], "ok": True,
                      "observed": _measured_compaction_procedure(scratch)})
    if wants("chat.cards.headlines") or wants("chat.cards.optional-active") or wants("chat.sidebar.tidy-bar") or wants("chat.context.window-unknown"):
        seen = _cards_model()
        if wants("chat.cards.headlines"):
            cases.append({"id": "chat.cards-headlines", "contracts": ["chat.cards.headlines"], "ok": True, "observed": _headlines_procedure(seen)})
        if wants("chat.context.window-unknown"):
            cases.append({"id": "chat.context-window-unknown", "contracts": ["chat.context.window-unknown"], "ok": True,
                          "observed": _window_unknown_procedure(seen, scratch)})
        if wants("chat.cards.optional-active") or wants("chat.sidebar.tidy-bar"):
            cases.append({"id": "chat.cards-optional", "contracts": ["chat.cards.optional-active", "chat.sidebar.tidy-bar"], "ok": True,
                          "observed": _optional_cards_procedure(seen)})
    if wants("chat.autopilot.remove"):
        cases.append({"id": "chat.autopilot-remove", "contracts": ["chat.autopilot.remove"], "ok": True, "observed": _autopilot_remove_procedure(scratch)})
    if wants("chat.autopilot.one-item"):
        cases.append({"id": "chat.autopilot-item", "contracts": ["chat.autopilot.one-item"], "ok": True, "observed": _autopilot_item_procedure()})
    if wants("chat.routines.manage"):
        cases.append({"id": "chat.routines-manage", "contracts": ["chat.routines.manage"], "ok": True,
                      "observed": {**_routines_manage_procedure(scratch), **_routine_line_procedure()}})
    if wants("chat.reply.shown-once"):
        cases.append({"id": "chat.reply-once", "contracts": ["chat.reply.shown-once"], "ok": True, "observed": _reply_once_procedure()})
    if wants("chat.reply.memory-ids-hidden"):
        cases.append({"id": "chat.reply-memory-ids", "contracts": ["chat.reply.memory-ids-hidden"], "ok": True, "observed": _memory_ids_procedure()})
    if wants("chat.sent.only-typed-words"):
        cases.append({"id": "chat.sent-typed-words", "contracts": ["chat.sent.only-typed-words"], "ok": True, "observed": _sent_text_procedure()})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "pure archive decision, chat-card facts, Autopilot Remove and Saved routines Delete on fixture rows, receipts and a scratch workspace; no live chats or routines touched"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
