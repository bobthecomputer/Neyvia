"""Contracts: a reply the model already gave is never lost (plans/41/keep-replies.md).

Run through neyvia.turn-loop.contracts (manuals/cl/turn-loop.cl). Everything runs in disposable folders with a scripted
model on the real Agents SDK loop, the real stream files, the real conversation store and the real saved-turn view.
No model calls, no live state.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

A1 = "The cut is fixed: trailers 1 and 2 now end on the logo."
A2 = "Checked again: both trailers end on the logo."


def _event(kind, message="", **data):
    return {"kind": kind, "message": message, "data": data, "at": time.time()}


def _round_events():
    """Round 1 answers, a CL send-back continues the turn, round 2 says more."""
    return [_event("runtime.answer_start", responseId="r0", itemId="c", outputIndex=0),
            _event("runtime.answer_delta", "Let me look at the cut.", responseId="r0", itemId="c", outputIndex=0),
            _event("runtime.tool", "terminal.exec", tool="terminal.exec", callId="t1", toolStatus="started"),
            _event("runtime.tool", "terminal.exec", tool="terminal.exec", callId="t1", toolStatus="completed"),
            _event("runtime.answer_start", responseId="r1", itemId="m", outputIndex=0),
            _event("runtime.answer_delta", A1[:20], responseId="r1", itemId="m", outputIndex=0),
            _event("runtime.answer_delta", A1[20:], responseId="r1", itemId="m", outputIndex=0),
            _event("runtime.progress", "Continuing the active task: Verify CL G and call done", eventType="turn.continue",
                   goalLoop={"rounds": 1}),
            _event("runtime.reasoning_summary_delta", "Rechecking."),
            _event("runtime.answer_start", responseId="r2", itemId="m", outputIndex=0),
            _event("runtime.answer_delta", A2, responseId="r2", itemId="m", outputIndex=0)]


def _scripted_run(base: Path, name: str, answers, env: dict, phase: str = "commentary") -> tuple[dict, int]:
    """run_neyvia_agent on the real SDK loop with a scripted model and a CL task that never completes. The model stops
    on progress notes; phase="final_answer" ends the turn itself, which nothing may reopen (turn_messages.py)."""
    import asyncio
    from agents import Model, ModelProvider, ModelResponse, Usage
    from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
    from . import neyvia_agent
    from .neyvia_agent import NeyviaAgentConfig, run_neyvia_agent
    root = base / name
    root.mkdir()
    (root / "notes.txt").write_text("hello\n", encoding="utf-8")
    calls = []

    class Scripted(Model):
        async def get_response(self, system_instructions, input, *args, **kwargs):  # noqa: A002 - native_context_recovery binds by name
            calls.append(1)
            n = len(calls)
            text = answers(n)
            if text is None:  # a tool call that changes nothing
                output = [ResponseFunctionToolCall(type="function_call", name="neyvia_native_call", call_id=f"c{n}",
                          arguments=json.dumps({"tool_id": "workspace.read", "arguments_json": json.dumps({"path": "notes.txt"}),
                                                "action_id": f"keep-{n}"}))]
            else:
                output = [ResponseOutputMessage(type="message", id=f"a{n}", role="assistant", status="completed", phase=phase,
                          content=[ResponseOutputText(type="output_text", text=text, annotations=[])])]
            return ModelResponse(output=output, usage=Usage(requests=1, input_tokens=10, output_tokens=5, total_tokens=15),
                                 response_id=f"r{n}")

        async def stream_response(self, **kwargs):
            raise AssertionError("non-streaming contract switched transports")
            yield

    model = Scripted()

    class Provider(ModelProvider):
        def get_model(self, model_name):
            return model

    original = neyvia_agent._product_cl_completion
    saved = {key: os.environ.get(key) for key in env}
    # A CL task that stays "active, not completed" whatever the model does: the 10 Nov loop.
    neyvia_agent._product_cl_completion = lambda *a, **k: {"active": True, "status": "incomplete", "doneStatus": "unverified",
                                                           "reason": "Explicit successful done required in this run"}
    os.environ.update(env)
    try:
        instructions = root / "instructions.md"
        instructions.write_text("Answer the request.", encoding="utf-8")
        receipt = asyncio.run(run_neyvia_agent(NeyviaAgentConfig(
            root=root, session_id="keep-" + name, model="scripted-keep", transport="responses", allow_mutations=False,
            permission_mode="read-only", enable_specialists=False, instructions_file=instructions,
            timeout_seconds=60), "Fix the trailer cut.", provider=Provider()))
    finally:
        neyvia_agent._product_cl_completion = original
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    return receipt, len(calls)


def checks() -> dict:
    from .chat_message_events import MID_REPORT_SEPARATOR, STOPPED_PREFIX, answer_parts, stopped_reply, with_mid_reports
    out: dict[str, bool] = {}

    # 1. Earlier answers stay: round 1's answer is a mid-report, commentary before a tool call is not an answer.
    parts = answer_parts(_round_events())
    composed = with_mid_reports(parts, A2 + "\n\nCL task remains unfinished: x")
    out["keep_earlier_round_answer"] = (parts == [A1, A2] and composed.startswith(A1 + MID_REPORT_SEPARATOR + A2)
                                        and with_mid_reports([A2], A2) == A2)

    # 2. Failures keep the text: everything streamed, then one plain line.
    kept, line = stopped_reply(answer_parts(_round_events()[:7]), "Neyvia closed while this response was running")
    out["failed_turn_keeps_streamed_text"] = (kept == A1 and line == STOPPED_PREFIX + "Neyvia closed while this response was running."
                                              and stopped_reply([], "x")[0] == "")

    # Live: past the row budget the reply slot keeps round 1's answer when round 2 writes.
    from .connected_sessions.neyvia_items import LiveTurn, turn_items
    live = LiveTurn("external:neyvia:keep", "keep-live", 0)
    live.apply([_event("runtime.tool", "read_file", tool="read_file", callId=f"t{n}", toolStatus="started") for n in range(120)])
    live.apply(_round_events())
    slot = live.items.get("keep-live")
    out["live_reply_slot_keeps_earlier_round"] = (slot is not None and slot.data["text"] == A1 + MID_REPORT_SEPARATOR + A2)

    # Saved: a stopped turn shows its kept answer with the stop line under it; mid-reports are not repeated as rows.
    stopped_turn = {"turnId": "keep-a", "role": "assistant", "createdAt": "2026-11-10T11:00:00Z", "source": "backend-runtime-reply",
                    "content": kept + "\n\n" + line,
                    "metadata": {"runtimeResult": {"status": "interrupted", "keptAnswer": kept, "stopLine": line, "answerParts": [A1],
                                                   "compartment": {"turnReceipt": {"schema": "x", "activitySegments": [
                                                       {"kind": "assistant_message", "id": "message-1", "text": A1},
                                                       {"kind": "runtime.tool", "data": {"tool": "terminal.exec", "callId": "t1",
                                                                                         "toolStatus": "completed"}}]}}}}}
    items, _ = turn_items(stopped_turn, 1)
    main = items[-1]
    out["saved_stopped_turn_shows_answer_and_line"] = (main.kind == "assistant" and main.data["text"] == A1
                                                       and main.data["stopped"]["text"] == line
                                                       and main.data["stopped"]["level"] == "warning"
                                                       and not any(item.kind == "assistant" for item in items[:-1]))
    done_turn = {"turnId": "keep-b", "role": "assistant", "createdAt": "2026-11-10T11:00:00Z", "source": "backend-runtime-reply",
                 "content": composed, "metadata": {"runtimeResult": {"status": "completed", "answerParts": [A1, A2],
                     "compartment": {"turnReceipt": {"schema": "x", "activitySegments": [
                         {"kind": "assistant_message", "id": "message-1", "text": A1},
                         {"kind": "assistant_message", "id": "message-2", "text": A2}]}}}}}
    items, _ = turn_items(done_turn, 2)
    out["saved_mid_reports_shown_once"] = items[-1].data["text"] == composed and len(items) == 1

    base = Path(tempfile.mkdtemp(prefix="neyvia-keep-"))
    try:
        # The save step reads the turn's own stream, for any runtime that writes one (Native, the Codex-backed route).
        from .chat_stream import append_chat_stream, begin_chat_stream
        from .web_backend_chat import WebBackendChatMixin as _Chat
        stream_root = base / "save"
        stream_root.mkdir()
        begin_chat_stream(stream_root, "turn-save")
        for event in _round_events():
            append_chat_stream(stream_root, "turn-save", event)
        holder = type("Holder", (), {"root": stream_root})()
        fields = _Chat._kept_answer_fields
        failed = fields(holder, "turn-save", {"status": "failed", "error": "Native run exceeded 900s"}, "")
        finished = fields(holder, "turn-save", {"status": "completed"}, A2)
        out["save_keeps_text_and_mid_reports"] = (
            failed.get("keptAnswer") == A1 + MID_REPORT_SEPARATOR + A2
            and failed["content"].endswith(STOPPED_PREFIX + "Native run exceeded 900s.")
            and finished.get("content") == A1 + MID_REPORT_SEPARATOR + A2 and "keptAnswer" not in finished)

        # Restart: the worker died before saving; the chat's next read saves the streamed answer with the stop line.
        out["restart_rebuilds_reply_from_stream"] = _restart_check(base / "restart")

        # The CL send-back is bounded on the real SDK loop: one send-back, then the answer and a plain note.
        quiet = {"NEYVIA_TURN_LOOP": "0", "NEYVIA_CL_SENDBACK_LIMIT": "1", "NEYVIA_CL_VERIFY_REQUESTS": "16"}
        receipt, requests = _scripted_run(base, "bounded", lambda n: f"Answer {n}", quiet)
        out["cl_sendback_bounded"] = (requests == 2 and receipt["output"].startswith("Answer 2")
                                      and "Verification did not complete (one check round did not finish it)" in receipt["output"]
                                      and receipt["status"] == "incomplete")
        # A final answer is not sent back at all: the turn ends with it and a plain note.
        receipt, requests = _scripted_run(base, "final", lambda n: f"Answer {n}", quiet, phase="final_answer")
        out["cl_sendback_bounded"] &= (requests == 1 and receipt["output"].startswith("Answer 1")
                                       and "CL task remains unfinished" in receipt["output"])
        # A verification round that only works and never answers ends on its step budget with round 1's answer.
        receipt, requests = _scripted_run(base, "budget", lambda n: "Answer 1" if n == 1 else None,
                                          {**quiet, "NEYVIA_CL_VERIFY_REQUESTS": "2"})
        out["cl_verification_budget_keeps_answer"] = (requests == 3 and receipt["output"].startswith("Answer 1")
                                                      and "its step budget ran out" in receipt["output"])
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def _restart_check(root: Path) -> bool:
    from .chat_run_control import _run_path, _write_state
    from .chat_stream import append_chat_stream, begin_chat_stream
    from .connected_sessions.foreign_live import bind
    from .connected_sessions.neyvia import NeyviaAdapter
    from .neyvia_conversations import NeyviaConversationStore
    root.mkdir()
    store = NeyviaConversationStore(root)

    class Backend:
        conversation_store = store

        def __init__(self):
            self.root = root

    cid = store.create_conversation(kind="chat")["conversationId"]
    user = store.append_turn(cid, role="user", content="Fix the trailer cut.", turn_id="chat-turn-1-u", metadata={"runtime": "neyvia-agent"})
    bind(root, cid, user["turnId"], "chat-turn-1-a")
    begin_chat_stream(root, "chat-turn-1-a")
    for event in _round_events()[:8]:  # answered, then sent back; the PC shut down while it verified
        append_chat_stream(root, "chat-turn-1-a", event)
    path = _run_path(root, "chat-turn-1-a")
    path.parent.mkdir(parents=True, exist_ok=True)
    # Registered as running by a process that no longer exists (a pid that cannot be alive).
    _write_state(path, {"turnId": "chat-turn-1-a", "token": "0" * 32, "state": "running", "processId": 2 ** 31 - 3,
                        "processStartedAt": 1.0, "startedAt": 1.0})
    adapter = NeyviaAdapter(Backend())
    kept = adapter._keep_interrupted_reply(cid, [user["turnId"]])
    again = adapter._keep_interrupted_reply(cid, adapter._turn_ids(cid))
    # The transcript reads the paginated projection, which keeps only listed runtimeResult keys.
    turn = next(row for row in store.get_conversation_page(cid)["turns"] if row["turnId"] == "chat-turn-1-a")
    result = turn["metadata"]["runtimeResult"]
    from .connected_sessions.neyvia_items import turn_items
    items, _ = turn_items(turn, 1)
    from .chat_run_control import _read_json
    return (kept is True and again is False and result.get("recoveredFromStream") is True and result.get("keptAnswer") == A1
            and turn["content"].startswith(A1) and "Neyvia closed while this response was running." in turn["content"]
            and items[-1].kind == "assistant" and items[-1].data["stopped"]["level"] == "warning"
            and any(item.kind == "tool" for item in items)
            and (_read_json(path) or {}).get("state") == "interrupted")


if __name__ == "__main__":
    print(json.dumps(checks(), indent=1))
