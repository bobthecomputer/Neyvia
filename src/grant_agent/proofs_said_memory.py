"""Contracts for the person's said lines (said_memory.py; PRODUCT-NEEDS N6, N7, N8, N39).

Each case runs in a disposable state folder with a fake same-provider extractor (memory_capture's explicit `call`
seam) and a fake broker that records what it publishes; no provider, network or live state is touched.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import replace
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace

SAID = "My gran only reads French"
TASK = "Plan Sunday lunch for six. My gran only reads French, so the invite has to be in French."
PARAPHRASE = "The user's grandmother can read only French"


@contextmanager
def _scratch():
    keys = ("NEYVIA_UI_STATE_ROOT", "NEYVIA_TASK_MEMORY_ROOT", "NEYVIA_LEARNING", "NEYVIA_MEMORY_CAPTURE")
    saved = {key: os.environ.get(key) for key in keys}
    with tempfile.TemporaryDirectory(prefix="said-contract-", ignore_cleanup_errors=True) as folder:
        os.environ["NEYVIA_UI_STATE_ROOT"] = folder
        os.environ["NEYVIA_TASK_MEMORY_ROOT"] = str(Path(folder) / "task-memory")
        for key in keys[2:]:
            os.environ.pop(key, None)
        try:
            yield Path(folder)
        finally:
            import gc
            gc.collect()  # memory stores close their SQLite handles, so the folder can go
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value


def _context(state, kind="user_turn", explicit=False):
    from .cue_memory import MemoryContext
    project = state / "project"
    project.mkdir(exist_ok=True)
    return MemoryContext(state, "paul", project, "proof", kind, explicit, True, "provider")


class _Broker:
    def __init__(self, root):
        self.root, self.events = root, []

    def _publish(self, event):
        self.events.append(event)
        return event


def _run(context, session, app="antigravity", run_id="run-new"):
    return SimpleNamespace(data={"runId": run_id, "sessionId": session, "app": app}, memory_context=context)


def _capture(state, chat="claude-code:pc:chat-a"):
    """The person says one sentence once in a Claude chat; the finished-turn capture keeps it with its quote."""
    from . import intent_brief, memory_capture
    context = _context(state)
    intent_brief._CHAT_CACHE[chat] = [{"id": "a1", "seq": 7, "kind": "assistant"}]
    run = {"runId": "run-a", "sessionId": chat, "state": "completed", "app": "claude-code", "taskText": TASK,
           "workspaceRoot": str(context.project_path), "startedAt": "2026-12-01T10:00:00Z"}
    def extractor(route, prompt, folder, schema, backend=None):
        assert route == "claude" and TASK in prompt
        return {"items": [{"kind": "fact", "key": "gran-language", "text": PARAPHRASE, "quote": SAID,
                           # Real Haiku runs sometimes put a reason where the message id goes; the verbatim quote
                           # still ties the line to the one message that holds it.
                           "message": "A lasting fact about a family member.", "scope": "project"}]}, {"provider": route, "calls": 1}
    result = memory_capture.capture(context, chat, [run], call=extractor)
    assert result["kept"] == 1, result
    return context


def case_handover(state):
    """N6 + N7: a line said once to Claude reaches a new Gemini chat as the person's words, shown as one row, once."""
    from . import said_memory
    context = _capture(state)
    broker = _Broker(state)
    asked = "Tell Gran we'll bring dessert on Sunday."
    message = said_memory.begin_turn(broker, _run(context, "antigravity:pc:new-1"), asked, asked, context.project_path)
    head = message.split("\n\n")[0]
    from .memory_recall import visible_chat_text  # titles and the shown message keep only the typed words
    assert visible_chat_text(message) == asked, message
    # The intent brief rides after the words; it never shows as the person's message (Antigravity echoed it, 11 Dec).
    from .intent_brief import CONTEXT_START
    assert visible_chat_text(message + CONTEXT_START + 'M Current intent brief {"id":"x"}') == asked
    assert message.endswith(asked) and f'"{SAID}" (said by the person, ' in head and "in a Claude chat" in head, message
    assert PARAPHRASE not in message, "the extractor's summary must never be handed over as the person's words"
    assert len(broker.events) == 1 and broker.events[0]["type"] == "item.added"
    item = broker.events[0]["item"]
    line = item["data"]["memoryHandover"]["lines"][0]
    assert item["kind"] == "notice" and line["words"] == SAID and line["said"] is True and line["via"] == "in a Claude chat"
    assert item["data"]["text"].startswith(f"From your memory: “{SAID}” · said by you, ")
    # The row is kept with the chat's other Neyvia rows, so a reload shows it.
    from .intent_brief import decorate_page
    page = decorate_page(state, "antigravity:pc:new-1", {"items": []})
    assert [row["id"] for row in page["items"]] == [item["id"]]
    # The next turn in the same chat is not handed the same line again, and shows no second row.
    again = said_memory.begin_turn(broker, _run(context, "antigravity:pc:new-1", run_id="run-2"), "Thanks", "Thanks",
                                   context.project_path)
    assert again == "Thanks" and len(broker.events) == 1
    # Another new chat, any harness, gets it too.
    other = said_memory.begin_turn(broker, _run(context, "codex:pc:new-2", app="codex", run_id="run-3"), asked, asked,
                                   context.project_path)
    assert SAID in other and len(broker.events) == 2
    return True


def case_only_person_words(state):
    """Agent-written and local-only memories never become said lines; a stated rule is shown as a rule, not as words."""
    from .cue_memory import CueMemoryStore
    from . import learned_rules, said_memory
    context = _context(state)
    agent = replace(context, source_kind="agent", provider_export_authorized=True)
    CueMemoryStore(agent).mutate("remember", {"requestId": "a", "key": "agent-guess", "content": "Paul likes purple",
                                              "kind": "preference", "cues": {"intent": ["colour"]}, "exportPolicy": "provider"})
    person = replace(context, source_kind="user_action", explicit_write=True)
    CueMemoryStore(person).mutate("remember", {"requestId": "b", "key": "private", "content": "My PIN hint is the cat",
                                               "kind": "fact", "cues": {"intent": ["pin"]}, "exportPolicy": "local"})
    CueMemoryStore(person).mutate("remember", {"requestId": "c", "key": "colours", "kind": "preference",
                                               "content": "No purple. Our powers are orange and teal.",
                                               "cues": {"intent": ["colour"]}, "exportPolicy": "provider"})
    learned_rules.state("Answer in British English", source="the person", chat="codex:pc:said", state_root=state)
    learned_rules.state("Fetch the setup page first", source="the person", state_root=state)  # nobody found it in their messages
    lines = said_memory.collect(state, context.project_path, context)
    words = {line["words"]: line for line in lines}
    assert "Paul likes purple" not in words and "My PIN hint is the cat" not in words, words
    assert words["No purple. Our powers are orange and teal."]["via"] == "in Memory"
    rule = words["Answer in British English"]
    assert rule["said"] is False and "a standing rule the person set" in said_memory.block([rule])
    noted = said_memory.block([words["Fetch the setup page first"]])
    assert "noted by an agent" in noted and "Standing words from the person" not in noted, noted
    return True


def case_saved_row(state):
    """N8: the chat the sentence was said in shows 'Saved to your memory: <the words>' once the capture keeps it."""
    from .intent_brief import read_record
    _capture(state)
    rows = read_record("claude-code:pc:chat-a", state).get("reports", [])
    saved = [row for row in rows if row["id"].startswith("memory-saved:")]
    assert len(saved) == 1 and saved[0]["seq"] == 8, rows
    assert saved[0]["data"]["text"].startswith(f"Saved to your memory: “{SAID}” · said by you, ")
    assert saved[0]["data"]["memoryHandover"]["saved"] is True
    return True


def case_edit_forget(state):
    """N39: editing the line in the Memory panel hands over the edited words; forgetting it stops it for new chats."""
    from .cue_memory import CueMemoryStore
    from . import said_memory
    context = _capture(state)
    panel = replace(context, source_kind="user_action", explicit_write=True)
    row = next(row for row in CueMemoryStore(panel).snapshot()["memories"] if row["key"] == "gran-language")
    edited = CueMemoryStore(panel).mutate("correct", {"requestId": "edit", "id": row["id"], "expectedRevision": row["revision"],
                                                     "key": "gran-language", "content": "Gran reads French only, never English",
                                                     "kind": "fact", "cues": {"intent": ["gran"]}, "exportPolicy": "provider"})["memory"]
    lines = said_memory.collect(state, context.project_path, context)
    assert [(line["words"], line["via"]) for line in lines] == [("Gran reads French only, never English", "in Memory")], lines
    CueMemoryStore(panel).mutate("forget", {"requestId": "forget", "id": edited["id"], "expectedRevision": edited["revision"]})
    broker = _Broker(state)
    message = said_memory.begin_turn(broker, _run(context, "antigravity:pc:new-9"), "Hi", "Hi", context.project_path)
    assert message == "Hi" and not broker.events
    return True


def case_pack_parity(state):
    """A pack session's pack_context standing lines carry the same said words a Neyvia-started chat gets."""
    from . import said_memory
    context = _capture(state)
    lines = said_memory.pack_lines(SimpleNamespace(root=state), "paul", context.project_path, "harness-pack:proof")
    assert len(lines) == 1 and lines[0].startswith(SAID + " [said by the person (in a Claude chat, "), lines
    return True


def case_no_folder_chats(state):
    """Two "No folder" chats run in two private folders; a line said in one reaches the other (10 Dec: it did not)."""
    from . import intent_brief, memory_capture, said_memory
    from .cue_memory import MemoryContext
    first, second = (state / ".neyvia" / "chats" / ("a" * 24), state / ".neyvia" / "chats" / ("b" * 24))
    for folder in (first, second):
        folder.mkdir(parents=True)
    said_in = MemoryContext(state, "paul", first, "proof", "user_turn", False, True, "provider")
    chat = "claude-code:pc:no-folder-a"
    intent_brief._CHAT_CACHE[chat] = [{"id": "a1", "seq": 7, "kind": "assistant"}]
    run = {"runId": "run-a", "sessionId": chat, "state": "completed", "app": "claude-code", "taskText": TASK,
           "workspaceRoot": str(first), "startedAt": "2026-12-01T10:00:00Z"}
    def extractor(route, prompt, folder, schema, backend=None):
        return {"items": [{"kind": "preference", "key": "gran-language", "text": PARAPHRASE, "quote": SAID,
                           "message": "run-a", "scope": "project"}]}, {"provider": route, "calls": 1}
    assert memory_capture.capture(said_in, chat, [run], call=extractor)["kept"] == 1
    asked_in = MemoryContext(state, "paul", second, "proof", "user_turn", False, True, "provider")
    asked = "Tell Gran we'll bring dessert on Sunday."
    message = said_memory.begin_turn(_Broker(state), _run(asked_in, "antigravity:pc:no-folder-b"), asked, asked, second)
    assert f'"{SAID}"' in message and message.endswith(asked), message
    # A real project folder keeps its own memory: the line does not leak into it.
    project = state / "project"
    project.mkdir(exist_ok=True)
    elsewhere = MemoryContext(state, "paul", project, "proof", "user_turn", False, True, "provider")
    other = said_memory.begin_turn(_Broker(state), _run(elsewhere, "antigravity:pc:project-c", run_id="run-c"), asked, asked, project)
    assert SAID not in other, other
    return True


CASES = {
    "memory.said-handover": case_handover,
    "memory.said-only-person-words": case_only_person_words,
    "memory.said-saved-row": case_saved_row,
    "memory.said-edit-forget": case_edit_forget,
    "memory.said-pack-parity": case_pack_parity,
    "memory.said-no-folder-chats": case_no_folder_chats,
}


def self_check(root=None):
    cases = []
    for identity, case in CASES.items():
        with _scratch() as state:
            # The person lets chats go from one company's model to another; without that a line stays with the company it
            # was said to (tests/test_release_late17.py).
            from .ui_command_bus import UICommandBus
            UICommandBus(state).put("settings", {"otherCompanyModels": True})
            try:
                ok, error = bool(case(state)), None
            except Exception as exc:  # noqa: BLE001 - a raised case is a failed contract with its reason
                ok, error = False, f"{type(exc).__name__}: {str(exc)[:300]}"
        cases.append({"id": identity, "contracts": [identity], "ok": ok, **({"error": error} if error else {})})
    return {"ok": all(case["ok"] for case in cases), "contracts": [case["id"] for case in cases], "cases": cases}


if __name__ == "__main__":
    import json
    print(json.dumps(self_check(), indent=1))
