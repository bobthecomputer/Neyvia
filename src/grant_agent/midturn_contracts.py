"""Contracts: a question sent mid-turn is answered at the next step, and Codex reasoning shows as Codex wrote it.

On 17 Nov a question sent in the middle of a DeepSeek turn became one more item on its task list, so the answer came
only when the whole turn was over; Opus and GPT answered at once. Codex's reasoning blocks also read worse in Neyvia
than DeepSeek's or Claude Code's.

Run through neyvia.turn-loop.contracts (manuals/cl/turn-loop.cl). The mid-turn checks drive the real Agents SDK loop
with a scripted model, the real steer inbox and acknowledgement files and the real checklist bus; the reasoning checks
feed recorded Codex app-server event shapes through the live projection, the stream record and the saved receipt.
Everything runs in disposable folders. No model calls, no live state.
"""
from __future__ import annotations

import json
import os
import shutil
import tempfile
import time
from pathlib import Path

QUESTION = "Quick question: which city is the capital of France?"
STEP = "Write the summary file"
ENCRYPTED = "Codex kept this step's reasoning encrypted and shared no summary."


def _event(kind, message="", **data):
    return {"kind": kind, "message": message, "data": data, "at": time.time()}


def _steered_run(base: Path, name: str, answers, *, open_plan: bool) -> dict:
    """run_neyvia_agent on the real SDK loop; the person's question lands in the steer inbox during model call 1."""
    import asyncio
    from agents import Model, ModelProvider, ModelResponse, Usage
    from openai.types.responses import ResponseFunctionToolCall, ResponseOutputMessage, ResponseOutputText
    from . import neyvia_agent
    from .neyvia_agent import NeyviaAgentConfig, run_neyvia_agent
    from .ui_command_bus import bus_for
    root = base / name
    root.mkdir()
    (root / "notes.txt").write_text("hello\n", encoding="utf-8")
    inbox, ack = root / "steer" / "turn.jsonl", root / "steer" / "turn.ack.jsonl"
    session_id = "midturn-" + name
    if open_plan:
        bus_for(root).put("plan:" + session_id, {"items": [{"id": "1", "text": "Read the notes", "status": "completed"},
                                                         {"id": "2", "text": STEP, "status": "in_progress"}]})
    inputs: list[str] = []

    class Scripted(Model):
        async def get_response(self, system_instructions, input, *args, **kwargs):  # noqa: A002 - the SDK's name
            inputs.append(json.dumps(input, default=str))
            n = len(inputs)
            if n == 1:  # the person sends a question while the first tool call runs
                inbox.parent.mkdir(parents=True, exist_ok=True)
                with inbox.open("a", encoding="utf-8") as handle:
                    handle.write(json.dumps({"id": "q1", "text": QUESTION, "images": []}) + "\n")
            text = answers(n)
            if text is None:
                output = [ResponseFunctionToolCall(type="function_call", name="neyvia_native_call", call_id=f"c{n}",
                          arguments=json.dumps({"tool_id": "workspace.read", "arguments_json": json.dumps({"path": "notes.txt"}),
                                                "action_id": f"midturn-{n}"}))]
            else:
                output = [ResponseOutputMessage(type="message", id=f"a{n}", role="assistant", status="completed",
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

    env = {"NEYVIA_STEER_INBOX": str(inbox), "NEYVIA_STEER_ACK": str(ack), "NEYVIA_TURN_LOOP": "0"}
    original = neyvia_agent._product_cl_completion
    saved = {key: os.environ.get(key) for key in env}
    neyvia_agent._product_cl_completion = lambda *a, **k: {"active": False, "status": "completed", "doneStatus": "not_required"}
    os.environ.update(env)
    try:
        instructions = root / "instructions.md"
        instructions.write_text("Do the task.", encoding="utf-8")
        receipt = asyncio.run(run_neyvia_agent(NeyviaAgentConfig(
            root=root, session_id=session_id, model="scripted-midturn", transport="responses", allow_mutations=False,
            permission_mode="read-only", enable_specialists=False, instructions_file=instructions,
            timeout_seconds=60), "Read the notes, then write the summary file.", provider=Provider()))
    finally:
        neyvia_agent._product_cl_completion = original
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    acks = [json.loads(line) for line in ack.read_text(encoding="utf-8").splitlines()] if ack.is_file() else []
    return {"receipt": receipt, "inputs": inputs, "acks": acks, "inbox": inbox, "ack": ack}


def _midturn_checks(base: Path) -> dict:
    from .sdk_steering import MIDTURN_AFTER, MIDTURN_BEFORE, RESUME_AFTER_ANSWER
    from .web_backend_chat import _steered_messages
    out: dict[str, bool] = {}
    resume_marker = RESUME_AFTER_ANSWER.split("{steps}")[0][-60:]

    # Asked mid-turn: the next model step carries the question framed to answer now; the model answers as its last
    # word while a checklist step is open, and one more round carries on with that step.
    run = _steered_run(base, "answers", lambda n: {1: None, 2: "Paris."}.get(n, "Summary written."), open_plan=True)
    step2 = run["inputs"][1] if len(run["inputs"]) > 1 else ""
    out["midturn_question_framed_next_step"] = (
        len(run["inputs"]) >= 2 and QUESTION in step2 and json.dumps(MIDTURN_BEFORE)[1:-1] in step2
        and json.dumps(MIDTURN_AFTER)[1:-1][:80] in step2 and QUESTION not in run["inputs"][0]
        and any(row.get("id") == "q1" and row.get("delivery") == "accepted" for row in run["acks"]))
    out["midturn_answer_then_work_continues"] = (
        len(run["inputs"]) == 3 and resume_marker in run["inputs"][2] and STEP in run["inputs"][2]
        and run["receipt"]["output"].strip().endswith("Summary written."))
    shown = _steered_messages((run["inbox"], run["ack"]))
    out["midturn_chat_shows_the_persons_words"] = (
        [row.get("text") for row in shown] == [QUESTION] and MIDTURN_BEFORE not in json.dumps(shown))

    # Resume is bounded: one per message taken, so an answer to "stop" ends the turn on the next final answer.
    run = _steered_run(base, "bounded", lambda n: None if n == 1 else f"Answer {n}", open_plan=True)
    out["midturn_resume_once_per_message"] = len(run["inputs"]) == 3 and run["receipt"]["output"].strip().endswith("Answer 3")

    # With no open checklist step a final answer ends the turn as before: no extra request.
    run = _steered_run(base, "noplan", lambda n: None if n == 1 else "Paris.", open_plan=False)
    out["midturn_no_open_step_no_extra_round"] = len(run["inputs"]) == 2 and QUESTION in run["inputs"][1]

    # The intent rules every native turn reads no longer hold a mid-turn question behind the checklist.
    from .neyvia_intent_plan import INTENT_INSTRUCTIONS
    out["midturn_intent_rule_answers_first"] = ("while you are working is answered at once" in INTENT_INSTRUCTIONS
                                                and "never waits behind the checklist" in INTENT_INSTRUCTIONS)
    return out


# Two Codex reasoning items in one response (recorded shape, 13 Nov rollout), then a tool call and an encrypted step.
def _codex_reasoning_events():
    delta, part = "item/reasoning/summaryTextDelta", "item/reasoning/summaryPartAdded"
    return [_event("runtime.reasoning_summary_delta", "**Preparing context", eventType=delta, itemId="rs_a"),
            _event("runtime.reasoning_summary_delta", " lookup**", eventType=delta, itemId="rs_a"),
            _event("runtime.reasoning_summary_delta", "**Locating checklist items**", eventType=delta, itemId="rs_b"),
            _event("runtime.reasoning_summary_delta", "\n\n", eventType=part, itemId="rs_b"),
            _event("runtime.reasoning_summary_delta", "**Checking the schema**", eventType=delta, itemId="rs_b"),
            _event("runtime.tool", "terminal.exec", tool="terminal.exec", callId="t1", toolStatus="started"),
            _event("runtime.reasoning_withheld", ENCRYPTED, eventType="item/completed", itemId="rs_c")]


def _reasoning_checks(base: Path) -> dict:
    out: dict[str, bool] = {}
    expected = ["**Preparing context lookup**", "**Locating checklist items**\n\n**Checking the schema**"]

    # Live: one block per Codex reasoning item, never glued ("**A****B**"), each at its own place.
    from .connected_sessions.neyvia_items import LiveTurn
    live = LiveTurn("external:neyvia:midturn", "midturn-live", 0)
    live.apply(_codex_reasoning_events())
    rows = [item for item in live.items.values() if item.kind == "reasoning"]
    texts = [row.data.get("summary") for row in rows if row.data.get("summary")]
    out["codex_reasoning_steps_apart_live"] = texts == expected and not any("****" in text for text in texts)
    withheld = [row for row in rows if row.data.get("exposure") == "withheld"]
    out["codex_encrypted_step_says_so"] = (len(withheld) == 1 and withheld[0].data.get("summary") is None
                                           and withheld[0].data.get("notice") == ENCRYPTED)
    # Other providers' summary deltas carry no item id and still grow one block.
    plain = LiveTurn("external:neyvia:midturn", "midturn-plain", 0)
    plain.apply([_event("runtime.reasoning_summary_delta", "First half, "), _event("runtime.reasoning_summary_delta", "second half.")])
    out["reasoning_without_item_id_still_one_block"] = [item.data.get("summary") for item in plain.items.values()
                                                        if item.kind == "reasoning"] == ["First half, second half."]

    # The turn's own stream record (saved as activitySegments) and the receipt timeline keep the steps apart too.
    from .chat_stream import append_chat_stream, begin_chat_stream, stream_turn_record
    root = base / "stream"
    root.mkdir()
    begin_chat_stream(root, "midturn-turn")
    for event in _codex_reasoning_events()[:6]:
        append_chat_stream(root, "midturn-turn", event)
    record = stream_turn_record(root, "midturn-turn", segments=True)
    segments = [row["text"] for row in record.get("segments") or [] if row.get("kind") == "reasoning_summary"]
    from .web_backend import _chat_runtime_evidence_from_process
    stdout = "\n".join("FLUXIO_EVENT:" + json.dumps(event) for event in _codex_reasoning_events()[:6])
    timeline, _, _ = _chat_runtime_evidence_from_process({}, stdout=stdout, now="2026-11-17T00:00:00Z", elapsed_ms=1)
    saved = [str(row.get("output") or "") for row in timeline if row.get("kind") == "runtime.reasoning_summary"]
    out["codex_reasoning_steps_apart_saved"] = segments == expected and saved == expected

    # Codex app chats: a finished reasoning item with no summary is the encrypted line, not a made-up summary.
    from .connected_sessions.codex_items import map_thread_item
    mapped = map_thread_item({"type": "reasoning", "id": "rs_x", "summary": [], "content": []}, seq=1, at=None)
    data = mapped[0].data if mapped else {}
    out["codex_app_encrypted_step_says_so"] = (data.get("exposure") == "withheld" and data.get("summary") is None
                                               and data.get("notice") == ENCRYPTED)
    return out


def _queued_checks() -> dict:
    """A chat still queued for room on this PC is not silent: the idle watchdog stops a running turn that went quiet,
    never one that has not started (17 Nov: two proof chats queued behind owner chats ended "No output for 30 minutes")."""
    import threading
    from .connected_sessions.broker import ConnectedBroker, _LiveRun

    class Host:
        idle_watchdog_seconds = 1800

        def __init__(self):
            self._lock, self._live = threading.RLock(), {}

        def _agent_status(self, live):
            return None

        def _set_state(self, live, state, error=None):
            live.data.update(state=state, error=error)
            live.terminal = True

        _turn_alive = staticmethod(ConnectedBroker._turn_alive)

        @staticmethod
        def _quiet_interrupt(live):
            return None

    host, now = Host(), time.monotonic()
    queued = _LiveRun({"runId": "queued", "state": "queued", "waiting": {"reason": "resources"}}, None, "turn")
    silent = _LiveRun({"runId": "silent", "state": "running"}, None, "turn")
    for live in (queued, silent):
        live.last_output = now - 4000
        host._live[live.data["runId"]] = live
    ConnectedBroker._watchdog(host, now)
    return {"queued_for_room_not_timed_out_as_silent":
            queued.data["state"] == "queued" and not queued.stop_requested
            and silent.data["state"] == "interrupted" and "No output for 30 minutes" in str(silent.data.get("error"))}


def _clock_message_checks(base: Path) -> dict:
    """A person's message that starts with the turn clock's continuity note reaches the model on the native SDK route;
    only a bare capsule item is dropped as stale (17 Nov: DeepSeek chats lost the whole message and found no request)."""
    import asyncio
    from agents import Model, ModelProvider, ModelResponse, Usage
    from openai.types.responses import ResponseOutputMessage, ResponseOutputText
    from . import neyvia_agent
    from .continuity_capsule import END, START, is_capsule
    from .neyvia_agent import NeyviaAgentConfig, run_neyvia_agent
    root = base / "clock"
    root.mkdir()
    seen = []

    class Recorder(Model):
        async def get_response(self, system_instructions, input, *args, **kwargs):  # noqa: A002 - the SDK's name
            seen.append(json.dumps(input, default=str))
            return ModelResponse(output=[ResponseOutputMessage(type="message", id="a1", role="assistant", status="completed",
                                 content=[ResponseOutputText(type="output_text", text="Done.", annotations=[])])],
                                 usage=Usage(requests=1, input_tokens=10, output_tokens=5, total_tokens=15), response_id="r1")

        async def stream_response(self, **kwargs):
            raise AssertionError("non-streaming contract switched transports")
            yield

    class Provider(ModelProvider):
        def get_model(self, model_name):
            return Recorder()

    message = START + "\nM clock today=2026-11-17 since=first\n" + END + "\nWrite step1.txt about rivers, then read it back."
    saved, original = os.environ.get("NEYVIA_TURN_LOOP"), neyvia_agent._product_cl_completion
    neyvia_agent._product_cl_completion = lambda *a, **k: {"active": False, "status": "completed", "doneStatus": "not_required"}
    os.environ["NEYVIA_TURN_LOOP"] = "0"
    try:
        instructions = root / "instructions.md"
        instructions.write_text("Do the task.", encoding="utf-8")
        asyncio.run(run_neyvia_agent(NeyviaAgentConfig(
            root=root, session_id="midturn-clock", model="scripted-clock", transport="responses", allow_mutations=False,
            permission_mode="read-only", enable_specialists=False, instructions_file=instructions, timeout_seconds=60),
            message, provider=Provider()))
    finally:
        neyvia_agent._product_cl_completion = original
        if saved is None:
            os.environ.pop("NEYVIA_TURN_LOOP", None)
        else:
            os.environ["NEYVIA_TURN_LOOP"] = saved
    capsule = START + "\n{}\n" + END
    return {"clock_prefixed_message_reaches_model":
            bool(seen) and "Write step1.txt about rivers" in seen[0]
            and is_capsule(capsule) and not is_capsule(message)}


def checks() -> dict:
    base = Path(tempfile.mkdtemp(prefix="neyvia-midturn-"))
    try:
        out = _midturn_checks(base)
        out.update(_reasoning_checks(base))
        out.update(_queued_checks())
        out.update(_clock_message_checks(base))
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


if __name__ == "__main__":
    print(json.dumps(checks(), indent=1))
