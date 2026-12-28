"""Self-check for learning from use (plan 41): contracts learn.* and fix.* in manuals/cl/memory.cl.

Offline and private: every case runs in a temporary state folder (NEYVIA_UI_STATE_ROOT, NEYVIA_TASK_MEMORY_ROOT),
the model reading a chat is replaced by a recorded answer, and nothing is written outside the temporary folder.
"""
from __future__ import annotations

import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

CONTRACTS = ("learn.tool-meaning-switch", "learn.standing-rules", "learn.habit-before-run", "learn.brief-current",
             "learn.wall-fits", "learn.corrections", "learn.after-run", "learn.panel-removal", "learn.mod-search", "learn.cl-lines-rule",
             "learn.tool-description", "learn.rules-instructions", "learn.switch-back",
             "learn.from-use", "learn.provider-parity", "learn.codex-tools-ready")


@contextmanager
def _scratch():
    keys = ("NEYVIA_UI_STATE_ROOT", "NEYVIA_TASK_MEMORY_ROOT", "NEYVIA_LEARNING", "NEYVIA_TOOL_MEANING", "NEYVIA_LEARN_AFTER_RUN")
    saved = {key: os.environ.get(key) for key in keys}
    with tempfile.TemporaryDirectory(prefix="learn-contract-") as folder:
        os.environ["NEYVIA_UI_STATE_ROOT"] = folder
        os.environ["NEYVIA_TASK_MEMORY_ROOT"] = str(Path(folder) / "task-memory")
        for key in keys[2:]:
            os.environ.pop(key, None)
        try:
            yield Path(folder)
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
            # On Windows the bounded reader pool otherwise keeps disposable
            # SQLite files open past the lifetime of this scratch workspace.
            from . import cue_memory
            with cue_memory._READERS_LOCK:
                for key, (db, lock) in list(cue_memory._READERS.items()):
                    if Path(key[0]).is_relative_to(Path(folder).resolve()):
                        with lock:
                            db.close()
                            del cue_memory._READERS[key]


def tool_meaning_switch(state):
    from . import tool_intent
    rows = [{"name": "workspace.read", "description": "Read a file of the workspace", "available": True},
            {"name": "notes.search", "description": "Search the notes folder", "available": True},
            {"name": "files.trash", "description": "Move a file to the Recycle Bin", "available": True}]
    os.environ["NEYVIA_TOOL_MEANING"] = "0"
    off = [row["name"] for row in tool_intent.rank(rows, "read the notes file")]
    lexical = [row["name"] for _, _, row in tool_intent._lexical(rows, tool_intent.terms("read the notes file"))]
    remembered_off = tool_intent.remember_example("read the notes file", "workspace.read")
    os.environ["NEYVIA_TOOL_MEANING"] = "1"
    remembered = tool_intent.remember_example("read the notes file", "workspace.read")
    again = tool_intent.remember_example("read the notes file", "workspace.read")
    kept = tool_intent.learned_examples_path().read_text(encoding="utf-8")
    return (off == lexical[:5] and not remembered_off and remembered and not again
            and str(tool_intent.learned_examples_path()).startswith(str(state)) and kept.count("workspace.read") == 1)


def standing_rules(state):
    from . import learned_rules as rules
    first = rules.add_evidence("tool", "neyvia.x|E", cl="X neyvia.x: one name per call", state_root=state,
                               source={"chat": "a", "at": 1, "quote": "Unknown tool"})
    candidate = first["status"] == "candidate" and not rules.lines(state)
    rules.add_evidence("tool", "neyvia.x|E", cl="X neyvia.x: one name per call", state_root=state,
                       source={"chat": "b", "at": 2, "quote": "Unknown tool"})
    shown = rules.lines(state)
    sourced = len(shown) == 1 and "in 2 chats" in shown[0] and first["id"] in shown[0]
    rules.remove(first["id"], state)
    rules.add_evidence("tool", "neyvia.x|E", cl="X neyvia.x: one name per call", state_root=state,
                       source={"chat": "c", "at": 3, "quote": "Unknown tool"})
    stays_removed = not rules.lines(state)
    os.environ["NEYVIA_LEARNING"] = "0"
    off = rules.add_evidence("tool", "neyvia.y|E", cl="X y", state_root=state, source={"chat": "a"}) is None
    os.environ.pop("NEYVIA_LEARNING")
    # One chat in each of two projects is not two sightings in one scope; identical wording must stay separate.
    project_a, project_b = str(state / "project-a"), str(state / "project-b")
    seen = lambda chat: {"chat": chat, "at": 1, "quote": "local format"}
    a = rules.add_evidence("correction", "shared-phrase", cl="X reports: local format", scope=project_a, source=seen("a1"))
    b = rules.add_evidence("correction", "shared-phrase", cl="X reports: local format", scope=project_b, source=seen("b1"))
    isolated = a["id"] != b["id"] and a["status"] == b["status"] == "candidate"
    a = rules.add_evidence("correction", "shared-phrase", cl="X reports: local format", scope=project_a, source=seen("a2"))
    b = rules.add_evidence("correction", "shared-phrase", cl="X reports: local format", scope=project_b, source=seen("b2"))
    isolated = isolated and a["status"] == b["status"] == "active" and {r["id"] for r in rules.active(scope=project_a)} == {a["id"]}
    # Preserve a pre-upgrade removed project rule's ID and status, even if a new PC-wide rule has the same signature.
    legacy_id = rules.rule_id("correction", "legacy-shared")
    data = rules.load(); data["rules"].append({"id": legacy_id, "kind": "correction", "signature": "legacy-shared",
        "scope": rules._scope_key(project_a), "status": "removed", "cl": "X reports: old local format", "count": 2, "sources": []}); rules.save(data)
    old = rules.add_evidence("correction", "legacy-shared", cl="X reports: old local format", scope=project_a, source=seen("a3"))
    pc = rules.add_evidence("correction", "legacy-shared", cl="X reports: PC format", source=seen("pc1"))
    migrated = old["id"] == legacy_id and old["status"] == "removed" and pc["id"] != legacy_id
    # Grouping/judging must not borrow another project's text, even when it is the same correction.
    from . import corrections
    item = {"wrong": "A recap before the result", "wanted": "The result first", "rule": "X reports: result first", "quote": "result first"}
    first_group = corrections.sight({**item, "chat": "group-a", "at": 1}, scope=project_a, state_root=state)
    second_group = corrections.sight({**item, "chat": "group-b", "at": 1}, scope=project_b, state_root=state)
    groups_scoped = first_group["id"] != second_group["id"] and second_group["status"] == "candidate"
    return candidate and sourced and stays_removed and off and isolated and migrated and groups_scoped


def habit_before_run(state):
    from . import learned_rules as rules
    command = 'python3 -c "print(1)"'
    untouched, _ = rules.before_run(command, cwd=state, root=state, state_root=state, shell="powershell")
    for chat in ("one", "two"):
        rules.learn_repair({"cause": "unix-command-in-powershell", "was": command, "at": 1}, chat=chat, state_root=state)
    ruled, applied = rules.before_run(command, cwd=state, root=state, state_root=state, shell="powershell")
    os.environ["NEYVIA_LEARNING"] = "0"
    off, _ = rules.before_run(command, cwd=state, root=state, state_root=state, shell="powershell")
    os.environ.pop("NEYVIA_LEARNING")
    return untouched == command and ruled.startswith("python ") and applied and off == command


def _answer(items):
    return lambda prompt, folder: ({"items": items}, {"model": "recorded"})


def _needs_sentence_model():
    from . import small_encoder
    if small_encoder.load() is None:
        raise RuntimeError("the pinned sentence model is not installed: " + str(small_encoder.unavailable_reason()))


def brief_current(state):
    from . import project_brief as brief
    project = state / "project"
    old = {"chat": "old", "turns": [{"who": "person", "at": "2026-10-01T10:00:00", "text": "Pin the router to v1.0 for now."}]}
    new = {"chat": "new", "turns": [{"who": "person", "at": "2026-10-20T10:00:00", "text": "Move the router pin to v2.0 from today."}]}
    counts = brief.learn(old, project, call=_answer([
        {"kind": "decision", "text": "The router is pinned to v1.0.", "quote": "Pin the router to v1.0 for now."},
        {"kind": "preference", "text": "Never paste an api key in a report.", "quote": "Pin the router to v1.0 for now."},
        {"kind": "convention", "text": "Invented line.", "quote": "words the person never wrote anywhere"}]))
    brief.learn(new, project, call=_answer([
        {"kind": "decision", "text": "The router is pinned to v2.0.", "quote": "Move the router pin to v2.0 from today."}]))
    text = brief.render(project)
    kept = (counts == {"kept": 2, "dropped": 1, "calls": 1} and "v2.0" in text and "Invented" not in text and "api key" not in text
            and len(text.split()) <= brief.MAX_WORDS)
    if not kept:
        return False
    _needs_sentence_model()  # that the newer pin replaces the older one is told by meaning
    current = ("v1.0" not in text and any(item.get("replaces") == "The router is pinned to v1.0." for item in brief.current(project)))
    # The second look: a shown line its check finds unsupported leaves the brief, with the reason kept.
    brief.learn({"chat": "late", "turns": [{"who": "person", "at": "2026-10-21T10:00:00", "text": "Tabs, not spaces, in this repo."}]},
                project, call=_answer([{"kind": "convention", "text": "Use spaces for indentation.", "quote": "Tabs, not spaces, in this repo."}]))
    shown = brief.render(project)
    wrong = next(brief._item_id(item) for item in brief.current(project) if item["text"] == "Use spaces for indentation.")
    seen = []

    def judge(prompt, folder, schema):
        seen.append(prompt)
        return {"verdicts": [{"id": wrong, "verdict": "not supported", "why": "the chat says tabs"}]}, {}
    counts = brief.review(project, call=judge)
    after = brief.render(project)
    return (current and "Use spaces" in shown and "Use spaces" not in after and counts["dropped"] == 1
            and "tabs, not spaces" in seen[0].lower() and brief.load(project)["verdicts"][wrong]["why"] == "the chat says tabs")


def wall_fits(state):
    import subprocess
    from . import learned_rules as rules, memory_recall, project_brief as brief
    from .cue_memory import CueMemoryStore, MemoryContext
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    project = state / "project"
    project.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q", str(project)], check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    context = MemoryContext(state, "learn-contract-owner", project, "turn-1", "user_turn", False, False, "provider")
    # A person's own long pinned note leaves little room: the learned memories must shrink, never overflow.
    host = MemoryContext(state, "learn-contract-owner", project, "note", "user_action", True, True, "provider")
    CueMemoryStore(host).mutate("remember", {"key": "Team notes", "kind": "map", "exportPolicy": "provider",
                                             "content": ("Keep the release notes short and plain. " * 40)[:1900],
                                             "cues": {"app": ["project"]}, "requestId": "note-1"})
    for chat in ("a", "b"):
        for number in range(12):
            rules.add_evidence("tool", f"neyvia.t{number}|E", cl=f"X neyvia.t{number}: " + "use one exact name per call " * 3,
                               state_root=state, source={"chat": chat, "at": number, "quote": "q"})
    lines = [f"Line {number} about how this project is built and kept tidy every day." for number in range(30)]
    turn = {"chat": "c", "turns": [{"who": "person", "at": "2026-10-01T10:00:00", "text": " ".join(lines)}]}
    brief.learn(turn, project, call=_answer([{"kind": "convention", "text": line, "quote": line} for line in lines[:12]]))
    rules.publish(context)
    brief.publish(context)
    packet = memory_recall.recall(context, {"intent": "tidy the project"}, destination="provider")
    section = packet.get("section") or ""
    within = "Learned rules" in section and "Project brief" in section and "Team notes" in section
    os.environ["NEYVIA_LEARNING"] = "0"
    rules.publish(context)
    brief.publish(context)
    os.environ.pop("NEYVIA_LEARNING")
    after = memory_recall.recall(context, {"intent": "tidy the project"}, destination="provider").get("section") or ""
    return within and "Learned rules" not in after and "Project brief" not in after and "Team notes" in after


def panel_removal(state):
    """The person uses Neyvia's memory panel: deletes one rule's line, then forgets the whole memory."""
    import subprocess
    from . import learned_rules as rules
    from .cue_memory import CueMemoryStore, MemoryContext
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    project = state / "project"
    project.mkdir(exist_ok=True)
    subprocess.run(["git", "init", "-q", str(project)], check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    chat = MemoryContext(state, "learn-contract-owner", project, "turn", "user_turn", False, False, "provider")
    person = MemoryContext(state, "learn-contract-owner", project, "panel", "user_action", True, True, "provider")
    for chat_id in ("a", "b"):
        for number in (1, 2, 3):
            rules.add_evidence("tool", f"neyvia.t{number}|E", cl=f"X neyvia.t{number}: one name per call", state_root=state,
                               source={"chat": chat_id, "at": number, "quote": "q"})
    first = rules.publish(chat)
    lines = first["content"].splitlines()
    gone = lines[1]
    CueMemoryStore(person).mutate("correct", {"id": first["id"], "expectedRevision": first["revision"], "key": rules.CUE_KEY,
                                              "content": "\n".join(lines[:1] + lines[2:]), "kind": "map",
                                              "exportPolicy": "provider", "cues": {"app": ["project"]}, "requestId": "panel-1"})
    second = rules.publish(chat)
    removed_id = gone.split("rule ")[-1].rstrip("]")
    line_removed = (second["provenance"]["kind"] == "learned_rules" and gone not in second["content"]
                    and len(second["content"].splitlines()) == 2 and removed_id not in {r["id"] for r in rules.active(state)})
    CueMemoryStore(person).mutate("forget", {"id": second["id"], "expectedRevision": second["revision"], "requestId": "panel-2"})
    stays_forgotten = rules.publish(chat) is None and rules.publish(chat) is None
    back = rules.resume(chat, state_root=state) and rules.publish(chat) is not None and _pinned(chat, rules.CUE_KEY)
    # every rule in force has a line of its own in the panel, even when the wall has no room for its full text (on
    # scratch, 4 of 11 rules a chat was told to follow were missing from the panel, so no one could remove them)
    many = [f"X neyvia.t{n}: " + "word " * 40 + f"[seen 2 times in 2 chats; rule lr-too-0000000{n}]"
            + ("\n  C a check -> holds" if n == 6 else "") for n in range(1, 7)]
    packed = rules.fitted(many, lambda text: len(text) <= 700)
    every_rule = (len(packed) <= 700 and len(packed.splitlines()) == 6 and "C a check" not in packed
                  and all(f"rule lr-too-0000000{n}]" in packed for n in range(1, 7)) and "[rule lr-too-00000006]" in packed)
    return line_removed and stays_forgotten and back and every_rule


def from_use(state):
    """Tool mistakes become standing rules from normal use, not only from a replay: a CL batch never drops a line
    silently (a manual 'A name(...)' line is named as not run, with the cure); Claude Code chats' calls feed the
    learner; a known mistake in two chats becomes a rule that runs such lines as the calls they name; an unknown one
    counts once the same chat got the tool to work with another shape; busy or timed-out calls never count; a call that
    raised (no lines argument) is learned too."""
    import inspect
    from . import claude_code_host, learned_rules as rules
    from .cl.host import HostContext
    tools = [{"name": "win.windows", "inputSchema": {"type": "object", "properties": {}}, "annotations": {"readOnlyHint": True}}]
    host = HostContext(tools, lambda name, args, action_id="": {"windows": []})
    mixed = host.execute('win.windows()\nA files.mkdir(path="C:/x/drafts")')
    alone = host.execute('A files.mkdir(path="C:/x/drafts")')
    told = (mixed["ok"] and "X skipped -> " in mixed["text"] and "A manual A line" in mixed["text"]
            and not alone["ok"] and "A manual A line" in alone["text"])
    batch = 'G: files.stat(path="C:/x/drafts")["kind"] == "folder"\nA files.mkdir(path="C:/x/drafts")\nA files.mkdir(path)'
    before = rules.cl_manual_calls(batch, state)
    for chat in ("claude-code:a", "claude-code:b"):
        rules.observe(chat, "neyvia.cl", {"lines": batch}, True, mixed["text"], state_root=state)
    rule = next(row for row in rules.load(state)["rules"] if row["kind"] == "tool")
    applied, ruled = rules.cl_manual_calls(batch, state)
    os.environ["NEYVIA_LEARNING"] = "0"
    off = rules.cl_manual_calls(batch, state)
    nothing = rules.observe("claude-code:c", "neyvia.cl", {"lines": batch}, True, mixed["text"], state_root=state) is None
    os.environ.pop("NEYVIA_LEARNING")
    for chat in ("claude-code:a", "claude-code:b"):
        rules.observe(chat, "neyvia.notes.add", {"title": 1}, False, "title should be a string", state_root=state)
        rules.observe(chat, "neyvia.notes.add", {"title": 1}, False, "the service is busy, timed out", state_root=state)
        learned = rules.observe(chat, "neyvia.notes.add", {"title": "x"}, True, "", state_root=state)
        # a call that raised: neyvia.cl sent {"code": ...} answers the bare KeyError "'lines'" (3 of 4 scratch chats did)
        raised = rules.observe(chat, "neyvia.cl", {"code": "help(\"files\")"}, False, "'lines'\n", state_root=state)
    rules.remove(rule["id"], state_root=state)
    removed = rules.cl_manual_calls(batch, state)
    source = inspect.getsource(claude_code_host._call_tool)
    wired = ("_call_tool(workspace, root, body" in inspect.getsource(claude_code_host.call_tool) and 'return _learned(session, name, args, answer, said, lambda: _chat_folder(workspace, session))' in source and 'return _learned(session, name, args, {"ok": False' in source and source.count('lambda: _chat_folder(workspace, session)') >= 2
             and 'observe("claude-code:" + session' in inspect.getsource(claude_code_host._learned))
    return (told and before == (batch, None) and rule["status"] == "active" and ruled == rule["id"]
            and raised["status"] == "active" and "lines argument as one text" in raised["cl"]
            and applied.splitlines()[1] == 'files.mkdir(path="C:/x/drafts")' and applied.splitlines()[2] == "A files.mkdir(path)"
            and off == (batch, None) and nothing and learned["status"] == "active" and "what worked next: {title: str}" in learned["cl"]
            and "busy" not in json_text(rules.load(state)) and removed == (batch, None) and wired)


def provider_parity(state):
    """Codex and Neyvia (Native) chats learn from their own tool calls the way Claude Code chats do, through the real
    MCP gateway: bound to the chat, service and project the launcher gave (never the model's arguments), a new chat's
    run resolved through the service's saved run (each run of one chat is one chat), counted once per model call,
    nothing for unknown sessions, other folders or other apps, no fallback store, answers unchanged, removal and the
    off switch kept, policy refusals never learned, and a cure learned from what worked next kept to its project."""
    import inspect
    from types import SimpleNamespace
    from unittest import mock
    from . import learned_rules as rules, neyvia_agent
    from .connected_sessions.runs import RunStore
    from .crashproof import CrashProofStore
    from .neyvia_conversations import NeyviaConversationStore
    from .neyvia_gateway import NeyviaToolGateway
    from .neyvia_mcp_stdio import CompactNeyviaMCPServer
    from .proof_credential_guard import prepare_broker_fixture

    def need(condition, why):
        if not condition:
            raise AssertionError(why)

    import shutil
    from .proof_credential_guard import REPO
    # Broker fixtures are served only inside disposable proof state (the repository's .agent_control/proofs).
    (REPO / ".agent_control" / "proofs").mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(prefix="learn-parity-", dir=REPO / ".agent_control" / "proofs"))
    service, here, other = base / "service", base / "project", base / "other"
    for folder in (service, here, other):
        folder.mkdir()
    for folder in (here,other):
        prepare_broker_fixture(folder)
    store = RunStore(service / ".agent_control" / "connected_chats.sqlite3", "learn-parity", lambda _: True)
    one, two = "external:codex:pc:thread-1", "external:codex:pc:thread-2"

    def save(run_id, chat, folder, finished=False):
        data = {"runId": run_id, "sessionId": chat, "app": "codex", "state": "running", "workspaceRoot": str(folder)}
        store.claim(data, run_id, 0, is_free=lambda _: True, register=lambda: None, unregister=lambda: None)
        if finished:
            store.save({**data, "state": "completed"})
    wrong = {"jsonrpc": "2.0", "id": 7, "method": "tools/call",
             "params": {"name": "neyvia.cl", "arguments": {"task": 'help("files")'}}}
    nested = {**wrong, "params": {"name": "neyvia.tools.invoke",
                                  "arguments": {"tool": "neyvia.cl", "arguments": {"task": 'help("files")'}}}}

    def call(session, request=wrong, root=here):
        server = CompactNeyviaMCPServer(root, permission_mode="workspace", session_id=session)
        if request is nested:  # the broad catalog (and its secret broker) only lists neyvia.cl here; the re-entry is real
            server.server = SimpleNamespace(tools=[{"name": "neyvia.cl"}])
        answer = server.handle(request)
        content = (answer.get("result") or {}).get("content") or []
        # The stamp says when the answer was read, so two equal answers differ in it.
        content[:] = [row for row in content if not str(row.get("text") or "").startswith("M stamp ")]
        return answer

    def rule():
        return next((row for row in rules.load(service)["rules"] if row["kind"] == "tool"), None)

    def chats():
        found = rule()
        return sorted({source["chat"] for source in found["sources"]}) if found else []
    try:
        save("run-1", one, here, finished=True)
        save("run-3", one, here, finished=True)  # a later run of the same chat
        save("run-2", two, here)
        save("run-far", "external:codex:pc:thread-far", other)
        save("run-claude", "external:claude-code:pc:chat", here)
        with mock.patch.dict(os.environ):
            for key in ("NEYVIA_BOARD_STATE_ROOT", "NEYVIA_PROOF_ROOT", "NEYVIA_PROOF_CONVERSATION_ID", "NEYVIA_QUESTION_ROOT"):
                os.environ.pop(key, None)  # each step below sets only what its launcher would
            with mock.patch.dict(os.environ, {"NEYVIA_BOARD_STATE_ROOT": str(service)}):
                with mock.patch.dict(os.environ, {"NEYVIA_LEARNING": "0"}):
                    off = call("codex-run:run-1")
                need(rule() is None, "the off switch learned")
                # The detached Codex host starts the gateway and can outlive the service's switch (a real chat learned
                # under NEYVIA_LEARNING=0, 2 Nov): each chat's gateway config carries the service's own setting.
                from .neyvia_missions import chat_gateway_config
                for switch in ("0", "1"):
                    with mock.patch.dict(os.environ, {"NEYVIA_LEARNING": switch}):
                        env = chat_gateway_config(here, "full", "chat", service)["mcp_servers.neyvia"]["env"]
                    need(env.get("NEYVIA_LEARNING") == switch, f"the Codex gateway does not carry NEYVIA_LEARNING={switch}")
                answer = call("codex-run:run-1")
                refused = "error" in answer or (answer.get("result") or {}).get("isError") is True
                need(answer == off and refused, "learning changed the answer: " + json_text(answer)[:300])
                first = rule()
                need(first and first["status"] == "candidate" and chats() == [one]
                     and first["sources"][0].get("project") == rules._scope_key(here.resolve()),
                     "a Codex call was not learned for its chat and project: " + json_text([answer, first])[:600])
                call("codex-run:run-3")
                call(one)
                need(rule()["status"] == "candidate" and chats() == [one], "two runs of one chat counted as two chats")
                count = rule()["count"]
                call("codex-run:run-2", nested)
                need(rule()["count"] == count + 1 and rule()["status"] == "active" and chats() == [one, two],
                     "a nested tools.invoke call was not counted exactly once: " + json_text(rule())[:300])
                count = rule()["count"]
                for session, root in (("codex-run:run-far", here), ("codex-run:missing", here), ("codex-run:run-claude", here),
                                      ("mcp-unknown", here), (two, other), ("claude-forged", here)):
                    call(session, root=root)
                need(rule()["count"] == count, "an unknown session, another folder or another app was learned from")
                with mock.patch.object(rules, "observe", side_effect=RuntimeError("learning broke")):
                    need(call(two) == answer, "a learning failure changed the answer")
            call(two)  # no trusted service state: nothing, and no fallback store
            need(rule()["count"] == count and not rules.store_path().exists() and not rules.store_path(here).exists(),
                 "a call without its service state was learned or fell back to another store")
            conversations = NeyviaConversationStore(service, database_path=CrashProofStore(service).database_path)
            conversation = conversations.create_conversation(title="parity")["conversationId"]
            with mock.patch.dict(os.environ, {"NEYVIA_PROOF_ROOT": str(service), "NEYVIA_PROOF_CONVERSATION_ID": conversation}):
                call("neyvia-ui-runtime-id")  # a Neyvia chat on the Codex transport: its conversation, not the runtime id
            need("neyvia:" + conversation in chats() and "neyvia:neyvia-ui-runtime-id" not in chats(),
                 "a Neyvia chat was not learned for its checked conversation")
            need(rules.bound_native(service, here, "conversation_unknown") is None, "an unknown conversation was trusted")
            missing=state/'missing-native-service'
            need(rules.bound_native(missing,here,'unknown') is None and not missing.exists(),
                 'unknown Native conversation created service state')
            native = inspect.getsource(neyvia_agent.build_neyvia_agent)
            need("_learn_native(tool_id, arguments, False, str(exc))" in native
                 and "_learn_native(tool_id, arguments, *call_text(value))" in native
                 and 'bound_native(os.environ.get("NEYVIA_PROOF_ROOT", ""), selected.root,' in native,
                 "Native's own tool loop does not feed the learner")
            need("learned_rules" not in inspect.getsource(NeyviaToolGateway), "the shared gateway learns, so Claude Code calls would count twice")
            rules.remove(rule()["id"], service)
            with mock.patch.dict(os.environ, {"NEYVIA_BOARD_STATE_ROOT": str(service)}):
                call(two)
            need(rule()["status"] == "removed", "a removed rule came back from more Codex calls")
        # Real native registry receipts can say ok:false without MCP isError. Learn that failure, not its metadata.
        with mock.patch.dict(os.environ,{'NEYVIA_BOARD_STATE_ROOT':str(service)}):
            for session in (one,two):
                server=CompactNeyviaMCPServer(here,permission_mode='workspace',session_id=session)
                gateway=server._gateway()
                gateway.native._handlers['neyvia.agents.work_board']=lambda args: (
                    {'ok':True} if args.get('text') else {'ok':False,'error':'title should be a string'})
                def board_call(args):
                    return server.handle({'jsonrpc':'2.0','id':11,'method':'tools/call','params':{
                        'name':'neyvia.native.call','arguments':{'toolId':'neyvia.agents.work_board','arguments':args}}})
                failed=board_call({'workId':'fixture'})
                need(failed['result']['structuredContent']['ok'] is False and not failed['result']['isError'],
                     'fixture did not produce the real native failure envelope: '+json_text(failed)[:300])
                board_call({'workId':'fixture','text':'fixed shape'})
        receipt_rule=next((row for row in rules.load(service)['rules'] if row['signature'].startswith('neyvia.agents.work_board|')),None)
        need(receipt_rule and receipt_rule['status']=='active' and receipt_rule['scope']==rules._scope_key(here.resolve())
             and {s['chat'] for s in receipt_rule['sources']}=={one,two}, 'structured native failures did not teach their own scoped cure')
        count=rule()['count']
        rules.observe('policy-with-known-words','neyvia.cl',{},False,"approval_required: missing 'lines' in a read-only run",state_root=service,project=here)
        need(rule()['count']==count,'known cure words overrode a policy refusal')
        rules.observe('moved-chat','neyvia.notes.move',{'name':1},False,'name should be a string',state_root=service,project=here)
        need(rules.observe('moved-chat','neyvia.notes.move',{'name':'x'},True,'',state_root=service,project=other) is None,
             'pending failure crossed a changed chat project')
        resumed=rules.observe('moved-chat','neyvia.notes.move',{'name':'x'},True,'',state_root=service,project=here)
        need(resumed and resumed['scope']==rules._scope_key(here.resolve()),'original project lost its own pending failure')
        count=len(rules.load(service)['rules'])
        rules.observe('unknown-folder','neyvia.notes.unknown',{'name':1},False,'name should be a string',state_root=service,project=lambda:None)
        rules.observe('unknown-folder','neyvia.notes.unknown',{'name':'x'},True,'',state_root=service,project=lambda:None)
        need(len(rules.load(service)['rules'])==count,'unknown project cure fell back to PC scope')
        fake_token='sk-'+'x'*24
        rules.observe('redacted-provenance','neyvia.cl',{'code':'help()','password':'fixture-password','env':{'TOKEN':fake_token}},
                      False,"'lines'",state_root=service,project=here)
        latest=rule()['sources'][-1]['quote']
        need('fixture-password' not in latest and fake_token not in latest and 'REDACTED' in latest,
             'tool-learning provenance retained credential-bearing argument values')
        count=len(rules.load(service)['rules'])
        rules.observe('secret-error','neyvia.private.failure',{},False,'rejected credential '+fake_token,state_root=service,project=here)
        need(len(rules.load(service)['rules'])==count,'secret failure text became a standing rule')
        for chat in ("a", "b"):  # policy refusals are not mistakes
            rules.observe(chat, "neyvia.notes.add", {"title": 1}, False, "approval_required: this run is read-only", state_root=service)
            refused = rules.observe(chat, "neyvia.notes.add", {"title": "x"}, True, "", state_root=service)
        need(refused is None, "a policy refusal became a rule")
        # Until 15 Dec a change without a G was refused and chats learned to write one first. The host checks one change
        # by itself now, so what this PC learned from that refusal is kept but told to no chat.
        for chat in ("codex-g", "codex-h"):
            old = rules.add_evidence("tool", "neyvia.cl|Author observer-based G before the first mutation", state_root=service,
                                     cl="X neyvia.cl: start with a G: line", source={"chat": chat, "at": chat, "quote": "files.mkdir without G"})
        need(old["status"] == "active" and old["id"] not in [row["id"] for row in rules.active(service)]
             and "start with a G" not in rules.for_tool("neyvia.cl", service), "an outgrown rule is still told to chats")
        # Real Codex chat cxB-3 (2 Nov) sent describe {"tool": ...}; that is read as the name now. A list of names still
        # teaches: the gateway's own describe/search calls are tools too (only the invoke/native.call wrappers are unwrapped).
        with mock.patch.dict(os.environ, {"NEYVIA_BOARD_STATE_ROOT": str(service)}):
            ask = lambda given: call(one, {"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                           "params": {"name": "neyvia.tools.describe", "arguments": given}})
            same = ask({"tool": "neyvia.files.move"})
            need("error" not in same and same["result"] == ask({"name": "neyvia.files.move"})["result"],
                 "describe did not read tool= as the name: " + json_text(same)[:300])
            described = ask({"names": ["neyvia.files.move", "neyvia.files.mkdir"]})
        describe_rule = next((row for row in rules.load(service)["rules"] if row["cl"].startswith("X neyvia.tools.describe")), None)
        need(describe_rule is not None and [s["chat"] for s in describe_rule["sources"]] == [one],
             "a Codex describe mistake was not learned: " + json_text([described, describe_rule])[:400])
        for chat, folder in (("a", here), ("b", other), ("c", here)):  # a cure learned from what worked next stays in its project
            rules.observe(chat, "neyvia.notes.put", {"name": 1}, False, "name should be a string", state_root=service, project=folder)
            learned = rules.observe(chat, "neyvia.notes.put", {"name": "x"}, True, "", state_root=service, project=folder)
        mine = [row for row in rules.load(service)["rules"] if row["signature"].startswith("neyvia.notes.put|")]
        need(learned["status"] == "active" and learned["scope"] == rules._scope_key(here.resolve()) and len(mine) == 2
             and learned["id"] in {row["id"] for row in rules.active(service, scope=str(here.resolve()))}
             and learned["id"] not in {row["id"] for row in rules.active(service, scope=str(other.resolve()))},
             "a project's learned cure took another project's sightings: " + json_text(mine)[:400])
        return True
    finally:
        store.close()
        shutil.rmtree(base, ignore_errors=True)


def json_text(value):
    import json
    return json.dumps(value)


def _pinned(context, key):
    """The memory is really in the project's store now (a replayed write can return a memory that was forgotten)."""
    from .cue_memory import CueMemoryStore
    rows = CueMemoryStore(context).snapshot(include_pending=True, limit=10000)["memories"]
    return any(row["key"] == key for row in rows)


def switch_back(state):
    """NEYVIA_LEARNING=0 takes both learned memories out at the next chat, and switching it back on brings both back
    (once taken back, a memory written again must not replay its first, forgotten write)."""
    import json
    from . import learned_rules as rules, project_brief as brief
    from dataclasses import replace
    from .cue_memory import CueMemoryStore, MemoryContext
    project = state / "project"
    project.mkdir(exist_ok=True)
    chat = MemoryContext(state, "learn-contract-owner", project, "turn", "user_turn", False, False, "provider")
    for chat_id in ("a", "b"):
        rules.add_evidence("tool", "neyvia.t|E", cl="X neyvia.t: one name per call", state_root=state,
                           source={"chat": chat_id, "at": chat_id, "quote": "q"})
    brief.save({"schema": "neyvia.project-brief.v1", "project": str(project), "removed": [], "chats": {"c1": {
        "size": 1, "at": "2026-10-01", "items": [{"kind": "decision", "text": "Router stays pinned to v0.4.", "quote": "v0.4",
                                                  "chat": "c1", "at": "2026-10-01", "slice": 0}]}}}, project)
    states = []
    store = CueMemoryStore(chat)
    def gave(session):  # a chat that got every memory of the project in its first packet
        store.mark_session(session, store.generation(), store.snapshot()['memories'])
    live_session = None
    withdrawals = []
    for switch in (None, "0", None, "0", None):
        if switch:
            os.environ["NEYVIA_LEARNING"] = switch
        else:
            os.environ.pop("NEYVIA_LEARNING", None)
        rules.publish(chat)
        brief.publish(chat)
        states.append((_pinned(chat, rules.CUE_KEY), _pinned(chat, brief.CUE_KEY)))
        if switch and live_session:
            withdrawals.append(not store.session_valid(live_session))
        elif not switch:
            live_session = f"enabled-{len(states)}"
            gave(live_session)
    before = {row['key']: row['content'] for row in store.snapshot()['memories']}
    gave('derived-refresh')
    for chat_id in ('c', 'd'):
        rules.add_evidence('tool', 'neyvia.y|E', cl='X neyvia.y: keep the supplied project', state_root=state,
                           source={'chat':chat_id, 'at':chat_id, 'quote':'q'})
    brief.save({'schema':'neyvia.project-brief.v1', 'project':str(project), 'removed':[], 'chats':{'c2':{
        'size':2, 'at':'2026-10-02', 'items':[{'kind':'decision','text':'Router stays pinned to v0.5.',
        'quote':'v0.5','chat':'c2','at':'2026-10-02','slice':0}]}}}, project)
    rules.publish(chat)
    brief.publish(chat)
    current = {row['key']:row for row in store.snapshot()['memories']}
    refreshed = all(current[key]['content'] != before[key] for key in (rules.CUE_KEY, brief.CUE_KEY)) \
        and store.session_valid('derived-refresh')
    editor = CueMemoryStore(replace(chat, source_kind='user_edit', explicit_write=True, provider_export_authorized=True))
    row = current[brief.CUE_KEY]
    editor.mutate('correct', {**{key:row[key] for key in ('key','kind','cues','exportPolicy')},
        'content':'The person chose v0.6.', 'id':row['id'], 'expectedRevision':row['revision'], 'requestId':'person-correct'})
    corrected = not store.session_valid('derived-refresh')
    gave('before-forget')
    row = current[rules.CUE_KEY]
    editor.mutate('forget', {'id':row['id'], 'expectedRevision':row['revision'], 'requestId':'person-forget'})
    forgotten = not store.session_valid('before-forget')
    record = json.loads(rules._published_path().read_text(encoding="utf-8"))
    return states == [(True, True), (False, False), (True, True), (False, False), (True, True)] \
        and withdrawals == [True, True] and refreshed and corrected and forgotten \
        and not any(row.get("off") for row in record.values())


def corrections_case(state):
    from . import corrections, learned_rules as rules
    answers = {
        "one": [{"wrong": "The report started with a long recap.", "wanted": "Start the report with what was done.",
                 "quote": "no recap, tell me what you did first", "rejection": True,
                 "rule": "X reports: start with what was done, no recap", "check": "C reply first line -> says what changed"},
                {"wrong": "x", "wanted": "y", "quote": "this sentence is not in the chat at all", "rejection": False,
                 "rule": "X anything: y", "check": ""}],
        "two": [{"wrong": "The report opened with a recap of the work.", "wanted": "Begin the report with what was done.",
                 "quote": "again a recap, say what you did first", "rejection": True,
                 "rule": "X reports: begin with what was done", "check": ""}]}
    for chat, said in (("one", "no recap, tell me what you did first"), ("two", "again a recap, say what you did first")):
        record = {"chat": chat, "turns": [{"who": "person", "at": f"2026-10-0{1 + (chat == 'two')}", "text": said}]}
        result = corrections.learn(record, state_root=state, call=lambda prompt, folder, chat=chat: ({"corrections": answers[chat]}, {}))
        if chat == "one" and (result["found"] != 1 or result["dropped"] != 1):
            return False
        corrections.learn(record, state_root=state, call=lambda prompt, folder, chat=chat: ({"corrections": answers[chat]}, {}))
    _needs_sentence_model()  # two chats word the same correction differently: meaning joins them
    shown = rules.lines(state)
    rule = next((row for row in rules.active(state) if row["kind"] == "correction"), None)
    if not (rule is not None and rule["count"] == 2 and len(shown) == 1 and shown[0].startswith("X reports:")
            and "\n  C reply first line" in shown[0] and {s["chat"] for s in rule["sources"]} == {"one", "two"}):
        return False
    # Close calls go to the same-lesson judge: a "same" verdict joins the group under one line covering both; "none" starts a new one.
    asked, near = [], corrections.NEAR
    verdicts = {"three": (0, "X reports and summaries: lead with the outcome"), "four": None}
    later = {"three": {"wrong": "The summary buried the outcome.", "wanted": "Outcome first.", "quote": "outcome first please",
                       "rejection": False, "rule": "X summaries: outcome first", "check": ""},
             "four": {"wrong": "Made a new git branch.", "wanted": "Stay on the current branch.", "quote": "no new branch",
                      "rejection": False, "rule": "X git: stay on the current branch", "check": ""}}
    corrections.NEAR = -2.0
    try:
        for chat, item in later.items():
            record = {"chat": chat, "turns": [{"who": "person", "at": "2026-10-05", "text": item["quote"]}]}
            corrections.learn(record, state_root=state, call=lambda prompt, folder, item=item: ({"corrections": [item]}, {}),
                              judge=lambda found, candidates, root, chat=chat: asked.append(chat) or verdicts[chat])
    finally:
        corrections.NEAR = near
    groups = [row for row in rules.load(state)["rules"] if row["kind"] == "correction"]
    joined = next(row for row in groups if row["id"] == rule["id"])
    return (asked == ["three", "four"] and len(groups) == 2 and joined["count"] == 3
            and joined["cl"] == "X reports and summaries: lead with the outcome" and _correction_revisions(state))


def _correction_revisions(state):
    """Recorded semantic verdicts exercise real correction/store/prompt paths, not live model judgement."""
    from unittest.mock import patch
    import numpy as np
    from . import corrections, learned_rules as rules, project_brief
    scope = str(state / 'revision-project')
    old_line, new_line = 'X Python: indent with spaces in this project', 'X Python: indent with tabs in this project'
    old = None
    for chat, at in [('old-a', 10), ('old-b', 20)]:
        old = rules.add_evidence('correction', 'indent-preference', cl=old_line, scope=scope, state_root=state,
            check='C Python source -> spaces', source={'chat':chat,'at':at,'quote':'Use spaces for indentation here.'})
    data = rules.load(state)
    next(row for row in data['rules'] if row['id'] == old['id'])['anchor'] = 'Indentation preference'
    rules.save(data, state)
    item = {'wrong':'Spaces were used for indentation.', 'wanted':'Tabs are required now.',
            'quote':'Use tabs for indentation from now on.', 'rule':new_line, 'rejection':False, 'check':''}
    chat = {'chat':'changed-preference', 'turns':[
        {'who':'person','at':30,'text':item['quote']}, {'who':'agent','at':99999,'text':'Later agent activity.'}]}
    asked = []
    def judge(found, candidates, root):
        asked.append(found['at'])
        return next(i for i,row in enumerate(candidates) if row['id'] == old['id']), '', 'replaces'
    def read(record):
        return corrections.learn(record, scope=scope, state_root=state,
            call=lambda *args: ({'corrections':[item]}, {}), judge=judge)
    # Similarity1.0 must still reach the semantic judge, rather than conflating opposite instructions.
    with patch.object(project_brief, '_vectors', lambda texts, root: np.ones((len(texts), 1))):
        result = read(chat)
        updated = next(row for row in rules.load(state)['rules'] if row['id'] == old['id'])
        checks = {'newer':result['rules'] == [old['id']] and updated['cl'] == new_line and updated['status'] == 'active',
                  'source-time':asked == [30] and updated['sources'][0]['at'] == 30 and updated['count'] == 1,
                  'history':updated['revisions'][0]['cl'] == old_line and
                            {s['chat'] for s in updated['revisions'][0]['sources']} == {'old-a','old-b'},
                  'old-check':not updated.get('check'),
                  'prompt':new_line in rules.instructions(state,scope=scope) and old_line not in rules.instructions(state,scope=scope)
                           and 'earlier versions kept' in rules.instructions(state,scope=scope),
                  'scope':new_line not in rules.instructions(state,scope=str(state/'another-project'))}
        before = rules.load(state)
        grown = {**chat, 'turns':chat['turns'] + [{'who':'person','at':100000,'text':'A later unrelated request.'}]}
        checks['repeat'] = read(grown)['found'] == 0 and rules.load(state) == before
        # A late replay of an old correction cannot acquire the later chat-end time.
        stale = {**chat, 'chat':'older-replayed', 'turns':[
            {'who':'person','at':25,'text':item['quote']}, {'who':'agent','at':999999,'text':'A much later reply.'}]}
        read(stale)
        checks['stale'] = rules.load(state) == before and asked[-1] == 25
        for at in (None,30):
            rules.revise_correction(old['id'], cl=old_line, anchor='old', scope=scope, state_root=state,
                source={'chat':'unknown-or-tied','at':at,'quote':'Use spaces for indentation here.'})
        checks['time-required'] = rules.load(state) == before
        rules.revise_correction(old['id'], cl=old_line, anchor='old', scope=str(state/'another-project'), state_root=state,
            source={'chat':'foreign-project','at':40,'quote':'Use spaces for indentation here.'})
        checks['foreign-project'] = rules.load(state) == before
        rules.remove(old['id'],state)
        removed = rules.load(state)
        rules.revise_correction(old['id'], cl=old_line, anchor='old', scope=scope, state_root=state,
            source={'chat':'after-removal','at':50,'quote':'Use spaces for indentation here.'})
        checks['removed'] = rules.load(state) == removed and new_line not in rules.instructions(state,scope=scope)
        with patch.dict(os.environ, {'NEYVIA_LEARNING':'0'}):
            checks['off'] = read({**chat,'chat':'off'}) == {'skipped':'learning is off'} and rules.load(state) == removed
    candidate = rules.add_evidence('correction','unestablished',cl=old_line,scope=scope,state_root=state,
        source={'chat':'first','at':10,'quote':'Use spaces for indentation here.'})
    revised = rules.revise_correction(candidate['id'],cl=new_line,anchor='tabs',scope=scope,state_root=state,
        source={'chat':'opposite','at':20,'quote':'Use tabs for indentation from now on.'})
    checks['candidate'] = revised['status'] == 'candidate' and revised['count'] == 1
    with patch.object(corrections, '_haiku', lambda *args: ({'same':0,'line':'','relation':'replaces'}, {})):
        checks['judge-parser'] = corrections.same_lesson(item,[updated],state) == (0,'','replaces')
    with patch.object(corrections, '_haiku', lambda *args: ({'same':0,'line':old_line}, {})):
        checks['unknown-judge'] = corrections.same_lesson(item,[updated],state) is None
    # A real contradictory gate correction scored0.445, below the old judge-admission
    # threshold. Replaying that score must ask the judge, never accept a topic alone.
    for label, score, verdict in [('topic-only', .445, None), ('replacement', .445, (0, '', 'replaces')),
                                   ('below-bound', .399, (0, '', 'replaces'))]:
        routed = state / ('judge-routing-' + label)
        prior = None
        for chat_id, at in [('one', 10), ('two', 20)]:
            prior = rules.add_evidence('correction', 'gate-policy', cl=old_line, scope=scope, state_root=routed,
                source={'chat':chat_id, 'at':at, 'quote':'Use spaces for indentation here.'})
        stored = rules.load(routed)
        stored['rules'][0]['anchor'] = 'Earlier instruction'
        rules.save(stored, routed)
        routed_calls = []
        def routed_judge(found, candidates, root):
            routed_calls.append([candidate['id'] for candidate in candidates])
            return verdict
        # Two query vectors, then the one anchor and its line, in _vectors order.
        vectors = np.array([[1., 0.], [1., 0.], [score, (1-score**2)**.5], [score, (1-score**2)**.5]])
        with patch.object(project_brief, '_vectors', lambda texts, root: vectors):
            changed = corrections.sight({**item, 'chat':'newer', 'at':30}, scope=scope, state_root=routed, judge=routed_judge)
        previous = next(row for row in rules.load(routed)['rules'] if row['id'] == prior['id'])
        replaces = label == 'replacement'
        checks['judge-routing-' + label] = (bool(routed_calls) == (score >= .4)
            and previous['status'] == 'active' and previous['cl'] == (new_line if replaces else old_line)
            and (changed['id'] == prior['id']) == replaces
            and (bool(previous.get('revisions')) == replaces))
    failed = [name for name, passed in checks.items() if not passed]
    if failed:
        raise ValueError('Correction revision paths failed: ' + ', '.join(failed))
    return True


def after_run_case(state):
    from types import SimpleNamespace
    from . import learn_after_run as after
    from unittest import mock
    from . import memory_capture
    queued = []
    context, runs = SimpleNamespace(project_path=state), [{"taskText": "fix the build", "startedAt": "1"}]
    with mock.patch.object(memory_capture, "schedule", lambda *args, **options: queued.append((args, options)) or "reading"):
        with mock.patch.dict(os.environ, {"NEYVIA_LEARN_AFTER_RUN": "0"}):
            off = after.after_run(context, "chat-1", runs, wait=True)
        kept_off = not queued
        reading = after.after_run(context, "chat-1", runs, "done", wait=True)
    skipped = after.learn(context, {"chat": "chat-1"})  # no original provider runs: nothing to read
    # Wired where finished connected turns really end (the worker's finally), not in a helper nothing calls.
    import inspect, re
    from .connected_sessions.broker import ConnectedBroker
    worker = inspect.getsource(ConnectedBroker._worker_admitted)
    callers = [name for name, member in inspect.getmembers(ConnectedBroker, inspect.isfunction)
               if "after_run(" in inspect.getsource(member)]
    called = all(re.search(r"self\." + name + r"\(", inspect.getsource(ConnectedBroker)) for name in callers if name != "_worker")
    return (off, kept_off, reading) == ("off", True, "reading") and len(queued) == 1 and queued[0][0][1:] == ("chat-1", runs) \
        and "skipped" in skipped and "after_run(run.memory_context" in worker and "_worker_admitted" in callers and called \
        and "self._worker_admitted(" in inspect.getsource(ConnectedBroker._worker)


def cl_lines_rule(state):
    """A standing 'lines is one text' rule is applied before the run: lines sent as a JSON list are joined; without the
    rule, with the rule removed, or with NEYVIA_LEARNING=0 they are left as sent."""
    from . import learned_rules as rules
    sent = '["G: files.stat(path=\\"a\\")[\\"ok\\"]", "files.mkdir(path=\\"a\\")"]'
    joined = 'G: files.stat(path="a")["ok"]\nfiles.mkdir(path="a")'
    if rules.cl_lines_text(sent, state) != (sent, None):
        return False
    line = "X neyvia.cl: lines is one text with one call per line, not a list"
    for chat in ("one", "two"):
        rule = rules.add_evidence("tool", "neyvia.cl|lines-list", cl=line, state_root=state,
                                  source={"chat": chat, "at": f"2026-10-0{1 + (chat == 'two')}", "quote": "lines as a list"})
    applied = rules.cl_lines_text(sent, state)
    plain = rules.cl_lines_text("files.list()", state)
    os.environ["NEYVIA_LEARNING"] = "0"
    off = rules.cl_lines_text(sent, state)
    os.environ.pop("NEYVIA_LEARNING")
    rules.remove(rule["id"], state_root=state)
    removed = rules.cl_lines_text(sent, state)
    return (applied == (joined, rule["id"]) and plain == ("files.list()", None) and off == (sent, None)
            and removed == (sent, None))


def mod_search(state):
    """Claude Code chats search tools with the same ranking as native and Codex chats, not a substring filter."""
    import importlib.util
    import json
    from unittest import mock
    from . import agent_message_authority, claude_code_host as host, tool_map
    os.environ["NEYVIA_TOOL_MEANING"] = "0"  # the word ranking is enough to show the wiring and needs no model files
    repo = Path(__file__).resolve().parents[2]
    catalog = {row["neyviaName"]: row for row in host._pack(repo)["tools"]}
    rows = [{"name": name, "description": row["description"]} for name, row in catalog.items()]
    for query in ("make a new folder", "current time"):
        # Who is calling is another check's subject; this one reads what any admitted chat is answered.
        with mock.patch.object(agent_message_authority, "mod_call_admission", lambda _workspace, body, auth: (None, body, auth)):
            answer = host.call_tool(None, repo, {"session": "mcp-1", "tool": "neyvia.tools.search", "args": {"query": query, "limit": 3}},
                                    auth={}, owner="contract")
        names = [row["name"] for row in answer["result"]["tools"]]
        if not names or names != [row["name"] for row in tool_map.search(rows, query, 3, repo)["tools"]]:
            return False
    # The mod's stdio server asks the host first, keeps only names it offers, and falls back to its name filter offline.
    spec = importlib.util.spec_from_file_location("learn_contract_neyvia_mcp", repo / "plugins" / "neyvia" / "mcp" / "neyvia_mcp.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)

    class Host:
        def __init__(self, reachable):
            self.reachable = reachable

        def request(self, path, body=None, timeout=90):
            if not self.reachable:
                raise OSError("not running")
            if path.endswith("/catalog"):  # asked again when the host names a tool this server has not loaded
                return {"ok": True, "data": {"tools": [
                    {"neyviaName": name, "description": name.split(".")[-1] + " things", "inputSchema": {"type": "object", "properties": {}}}
                    for name in ("neyvia.cl", "neyvia.files.mkdir", "neyvia.folder.create")]}}
            return {"ok": True, "result": {"tools": [{"name": "neyvia.files.mkdir"}, {"name": "neyvia.not.offered"}]}}

    found = []
    for reachable, query in ((True, "make a new folder"), (False, "folder create")):
        server = mod.Server(Host(reachable))
        server.names = {"files_mkdir": "neyvia.files.mkdir"}
        server.catalog = {name: {"name": name, "description": f"{name.split('.')[-1]} things"}
                          for name in ("neyvia.files.mkdir", "neyvia.folder.create")}
        text = server.call("tools_search", {"query": query})["content"][0]["text"]
        found.append([row["name"] for row in json.loads(text)["tools"]])
    return found == [["neyvia.files.mkdir"], ["neyvia.folder.create"]]


def tool_description(state):
    """A tool's standing rules stand after its own description in the catalog Claude Code chats load (where the model
    picks the tool), in today's wording of the cure; the description is whole and first even when the rules do not fit;
    other tools, a removed rule and NEYVIA_LEARNING=0 leave descriptions as they are."""
    from . import claude_code_host as host, learned_rules as rules
    repo = Path(__file__).resolve().parents[2]

    def described():
        rows = {row["neyviaName"]: row["description"] for row in host._tools(repo)}
        return rows["neyvia.cl"], rows["neyvia.cl.describe"]

    plain, plain_describe = described()
    for chat in ("one", "two"):
        rule = rules.add_evidence("tool", "neyvia.cl|neyvia.cl was called without lines", state_root=state,
                                  cl="X neyvia.cl: write lines",
                                  source={"chat": chat, "at": chat, "quote": "task without lines"})
    for chat in ("project-one", "project-two"):
        private = rules.add_evidence("correction", "private-tool-rule", state_root=state, scope=state / "private-project",
                                     cl="X neyvia.cl: preserve this project's private format",
                                     source={"chat": chat, "at": chat, "quote": "private project only"})
    led, describe = described()
    private_here = rules.for_tool("neyvia.cl", state, scope=state / "private-project")
    private_elsewhere = rules.for_tool("neyvia.cl", state, scope=state / "other-project")
    os.environ["NEYVIA_LEARNING"] = "0"
    off, _ = described()
    os.environ.pop("NEYVIA_LEARNING")
    rules.remove(rule["id"], state_root=state)
    removed, _ = described()
    own, many = "Runs a batch. " * 60, " Learned on this PC: " + "x" * 900 + "."
    squeezed = rules.after_description(own, many)
    return (led.startswith(plain + " Learned on this PC: neyvia.cl: the batch goes in the lines argument")
            and squeezed.startswith(own.strip()) and len(squeezed) <= 1000 and rule["id"] in led
            and describe == plain_describe and off == plain and removed == plain
            and private["id"] not in led and private["id"] in private_here and private["id"] not in private_elsewhere
            and rule["id"] in private_here and rule["id"] in private_elsewhere)


def rules_instructions(state):
    """Claude Code, Native Codex and connected Codex prompts get the standing rules (not advisory
    memory), next to the owner's chosen prompt; a project's correction stays in that project; removal and
    NEYVIA_LEARNING=0 take them out."""
    import inspect
    from . import learned_rules as rules
    from .connected_sessions import claude, codex
    from .neyvia_agent import _codex_tools_note
    from types import SimpleNamespace
    adapter = SimpleNamespace(state_root=state)
    connected_prompt = lambda folder: codex.CodexAdapter._chat_prompt(adapter, folder)
    empty = rules.instructions(scope=state / "p")
    empty_codex = _codex_tools_note("scope-check", project_root=state / "p")
    empty_connected = connected_prompt(state / "p")
    for chat in ("one", "two"):
        pc = rules.add_evidence("tool", "neyvia.x|E", cl="X neyvia.x: one name per call",
                                source={"chat": chat, "at": chat, "quote": "names list"})
        mine = rules.add_evidence("correction", "reviews|security", cl="X reviews: stay on UI; no security tangents",
                                  scope=state / "p", source={"chat": chat, "at": chat, "quote": "nothing cyber"})
    here, elsewhere = rules.instructions(scope=state / "p"), rules.instructions(scope=state / "q")
    shared_instructions, shared_note = rules.instructions(), rules.note()
    codex_here = _codex_tools_note("scope-check", project_root=state / "p")
    codex_elsewhere = _codex_tools_note("scope-check", project_root=state / "q")
    codex_unscoped = _codex_tools_note("scope-check")
    connected_here, connected_elsewhere = connected_prompt(state / "p"), connected_prompt(state / "q")
    connected_unscoped = connected_prompt(None)
    os.environ["NEYVIA_LEARNING"] = "0"
    off = rules.instructions(scope=state / "p")
    codex_off = _codex_tools_note("scope-check", project_root=state / "p")
    connected_off = connected_prompt(state / "p")
    os.environ.pop("NEYVIA_LEARNING")
    rules.remove(mine["id"])
    removed = rules.instructions(scope=state / "p")
    codex_removed = _codex_tools_note("scope-check", project_root=state / "p")
    connected_removed = connected_prompt(state / "p")
    wired = "instructions(self.state_root, scope=folder)" in inspect.getsource(claude.ClaudeAdapter.start_turn)
    return (empty == "" and here.startswith("Standing rules from the person's") and pc["id"] in here and mine["id"] in here
            and mine["id"] not in elsewhere and pc["id"] in elsewhere and off == "" and mine["id"] not in removed
            and pc["id"] in removed and wired
            and all(pc["id"] in text and mine["id"] not in text for text in (shared_instructions, shared_note))
            and pc["id"] in codex_here and mine["id"] in codex_here
            and pc["id"] in codex_elsewhere and mine["id"] not in codex_elsewhere
            and pc["id"] not in codex_unscoped and mine["id"] not in codex_unscoped
            and codex_off == empty_codex
            and pc["id"] in codex_removed and mine["id"] not in codex_removed
            and pc["id"] in connected_here and mine["id"] in connected_here
            and pc["id"] in connected_elsewhere and mine["id"] not in connected_elsewhere
            and pc["id"] not in connected_unscoped and mine["id"] not in connected_unscoped
            and connected_off == empty_connected
            and pc["id"] in connected_removed and mine["id"] not in connected_removed)


def codex_tools_ready(state):
    """Real Codex chat on scratch (2 Nov, thread 01a19ac5): Codex logged 'omitting pending optional MCP server
    server_name=neyvia' and the chat answered that Neyvia's tools were not available, because a new connected chat's
    turn was sent while its Neyvia gateway was still starting. The adapter now holds turn/start for that thread's own
    startup status. Drives the adapter's real notification and wait methods, no app-server and no model."""
    import inspect
    import threading
    import time
    from collections import OrderedDict
    from unittest import mock
    from .connected_sessions import codex
    from .connected_sessions.codex_rpc import CodexError

    adapter = object.__new__(codex.CodexAdapter)
    adapter._lock, adapter._cache = threading.RLock(), {}
    adapter._mcp_startup, adapter._mcp_changed = OrderedDict(), threading.Condition()
    adapter._runs, adapter._contexts = {}, {}

    def status(thread, name, value, error=""):
        adapter._on_notification(0, "mcpServer/startupStatus/updated",
                                 {"threadId": thread, "name": name, "status": value, "error": error or None})

    def later(seconds, *args):
        timer = threading.Timer(seconds, status, args)
        timer.start()
        return timer

    def outcome(thread, fresh):
        began = time.monotonic()
        try:
            adapter._await_neyvia_tools(thread, fresh=fresh)
            return "sent", time.monotonic() - began
        except CodexError as exc:
            return exc.code + ": " + str(exc), time.monotonic() - began

    with mock.patch.dict(os.environ, {"NEYVIA_MCP_STARTUP_SECONDS": "5"}):
        status("t-new", "neyvia", "starting")
        status("t-other", "neyvia", "ready")  # another chat's gateway says nothing about this one
        later(1.0, "t-new", "other-server", "ready")
        later(1.5, "t-new", "neyvia", "ready")
        held, held_for = outcome("t-new", True)
        status("t-broken", "neyvia", "starting")
        later(0.5, "t-broken", "neyvia", "failed", "MCP client for `neyvia` failed to start")
        broken, _ = outcome("t-broken", True)
        status("t-slow", "neyvia", "starting")
        slow, slow_for = outcome("t-slow", True)
        quiet, quiet_for = outcome("t-loaded", False)  # missing status on a resumed thread is not evidence of readiness
        silent_new, silent_new_for = outcome("t-unreported-new", True)
        retained, _ = outcome("t-new", False)  # observed ready on this generation may be reused
        from types import SimpleNamespace
        adapter._conn = SimpleNamespace(alive=True, generation=2)
        try:
            adapter._await_neyvia_tools("t-new", fresh=False,
                                       run=SimpleNamespace(generation=2, interrupt_requested=True))
            stopped = False
        except CodexError as exc:
            stopped = exc.code == "turn_stopped"
        try:
            adapter._await_neyvia_tools("t-new", fresh=False,
                                       run=SimpleNamespace(generation=1, interrupt_requested=False))
            stale_connection = False
        except CodexError as exc:
            stale_connection = exc.code == "app_server_stopped"
        adapter._on_lost(0)
        cleared = ("t-new", "neyvia") not in adapter._mcp_startup
    source = inspect.getsource(codex.CodexAdapter.start_turn)
    wired = (source.index("self._await_neyvia_tools(thread_id, fresh=session_id is None, run=run)")
             < source.index('self._rpc("turn/start"') and source.count("tools_wanted = ") == 3)
    return (held == "sent" and 1.3 <= held_for < 4
            and broken.startswith("neyvia_tools_unavailable") and "failed to start" in broken
            and slow.startswith("neyvia_tools_unavailable") and "still starting" in slow and 9 <= slow_for < 14
            and quiet.startswith("neyvia_tools_unavailable") and "did not report readiness" in quiet and 9 <= quiet_for < 14
            and silent_new.startswith("neyvia_tools_unavailable") and 9 <= silent_new_for < 14
            and retained == "sent" and stopped and stale_connection and cleared and wired)


CASES = {"learn.tool-meaning-switch": tool_meaning_switch, "learn.standing-rules": standing_rules,
         "learn.habit-before-run": habit_before_run, "learn.brief-current": brief_current, "learn.wall-fits": wall_fits,
         "learn.corrections": corrections_case, "learn.after-run": after_run_case,
         "learn.panel-removal": panel_removal, "learn.mod-search": mod_search, "learn.cl-lines-rule": cl_lines_rule,
         "learn.tool-description": tool_description, "learn.rules-instructions": rules_instructions,
         "learn.switch-back": switch_back, "learn.from-use": from_use, "learn.provider-parity": provider_parity,
         "learn.codex-tools-ready": codex_tools_ready}


def self_check(root=None):
    from . import fix_checks
    cases = []
    for identity, case in CASES.items():
        with _scratch() as state:
            try:
                ok, error = bool(case(state)), None
            except Exception as exc:  # noqa: BLE001 - a raised case is a failed contract with its reason
                ok, error = False, f"{type(exc).__name__}: {str(exc)[:200]}"
        cases.append({"id": identity, "contracts": [identity], "ok": ok, **({"error": error} if error else {})})
    for name in fix_checks.FIXES:
        with _scratch():
            result = fix_checks.run(name)
        cases.append({"id": result["id"], "contracts": [result["id"]], "ok": result["ok"],
                      **({"error": result["error"]} if result["error"] else {})})
    contracts = [case["id"] for case in cases]
    return {"ok": all(case["ok"] for case in cases), "contracts": contracts, "cases": cases}


if __name__ == "__main__":
    import json
    print(json.dumps(self_check(), indent=1))
