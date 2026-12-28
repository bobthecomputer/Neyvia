"""One bounded Codex app-server turn with observable answer deltas."""

from __future__ import annotations

import json
import os
import queue
import time
from uuid import uuid4
from pathlib import Path
from typing import Any, Callable

from .chat_changes import codex_change
from .chat_stream import safe_tool_display
from .codex_capacity_retry import CapacityRetry, turn_failure
from .model_capacity import progress_text


def mcp_startup_seconds() -> int:
    """Cold native catalogs can exceed 30s under load; never start a tool-less turn."""
    value = int(os.environ.get("NEYVIA_MCP_STARTUP_SECONDS", "120"))
    if not 5 <= value <= 600:
        raise ValueError("NEYVIA_MCP_STARTUP_SECONDS must be between 5 and 600 seconds.")
    return value


def command_tool_display(arguments: Any, result: Any) -> dict[str, Any]:
    """The command, output, exit code and serving layer of one neyvia.terminal.exec call (neyvia_mcp_stdio
    command_tool_result), read from Codex's mcpToolCall item."""
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments)
        except ValueError:
            arguments = {}
    shown: dict[str, Any] = {}
    if isinstance(arguments, dict) and isinstance(arguments.get("command"), str):
        shown["command"] = arguments["command"]
    if isinstance(result, str):
        try:
            result = json.loads(result)
        except ValueError:
            result = None
    if not isinstance(result, dict):
        return shown
    facts = result.get("structuredContent") if isinstance(result.get("structuredContent"), dict) else {}
    text = "".join(part.get("text", "") for part in result.get("content") or [] if isinstance(part, dict))
    head, marker, body = text.partition("\nOutput:\n")
    notes = [line for line in head.splitlines() if line.startswith(("Note:", "Error:"))]
    shown["output"] = ("\n".join(notes) + "\n" if notes else "") + body if marker else text
    if isinstance(facts.get("exitCode"), int):
        shown["exitCode"] = facts["exitCode"]
    for key in ("servedBy", "durationMs"):
        if facts.get(key) is not None:
            shown[key] = facts[key]
    return shown


def run_codex_streamed(
    *, command: str, config_args: list[str], cwd: Path, model: str,
    effort: str | None, base_instructions: str, prompt: str, allow_mutations: bool,
    timeout: int | None, on_event: Callable[[dict[str, Any]], None] | None = None,
    permission_mode: str = "",
    steer_paths: tuple[Path, Path] | None = None,
    options_session_id: str = "",
    completion: Any = None,
    continuation_prompt: str | None = None,
    inventory_recorder: Any = None,
) -> dict[str, Any]:
    """Run app-server over stdio; do not invent deltas or silently retry actions.

    ``steer_paths`` (inbox, acknowledgements) lets the service add messages to the running turn: each inbox
    line goes to the model with ``turn/steer`` and is acknowledged with the app-server's own answer.
    """
    from .ui_visibility import record_prose
    ui_root = Path(os.environ.get("NEYVIA_QUESTION_ROOT") or os.environ.get("NEYVIA_UI_STATE_ROOT") or cwd)
    record_prose(ui_root, options_session_id, "")
    startup_budget = mcp_startup_seconds()
    started = time.monotonic()
    from .warm_sessions import codex_connection, release_codex
    # Ephemeral threads explicitly reject history enumeration in the official
    # app-server. Only host-tracked Native runs need durable provider history;
    # keep standalone/untracked calls ephemeral and separate their pool keys.
    persistent_history = inventory_recorder is not None
    connection = codex_connection(command, config_args, cwd,
        (model, base_instructions, allow_mutations, permission_mode, persistent_history))
    process = connection.process
    from .chat_run_control import chat_cancellation_requested, note_runtime_process, process_started_at

    note_runtime_process(process.pid)
    process_birth = process_started_at(process.pid)
    incoming = connection.incoming
    stderr_tail: list[str] = []

    def send(message: dict[str, Any]) -> None:
        process.stdin.write(json.dumps(message, ensure_ascii=True) + "\n")
        process.stdin.flush()

    def emit(kind: str, message: str, **data: Any) -> None:
        if on_event is not None:
            on_event({"kind": kind, "message": message, "data": data})

    def recorded_value(value: Any) -> str:
        return safe_tool_display(value)

    phases: dict[str, int] = {"processStarted": int((time.monotonic() - started) * 1000)}
    def mark(name: str) -> int:
        elapsed = int((time.monotonic() - started) * 1000)
        phases.setdefault(name, elapsed)
        return elapsed

    def request_stage() -> str:
        # A send can partially write before failing, so request markers precede sends.
        if "turnRequested" in phases:
            return "turn/start"
        if "threadRequested" in phases or "threadReady" in phases:
            return "thread/start"
        return "initialize"

    def ended() -> dict[str, Any]:
        failed = {"code": "executor_failed", "stage": request_stage(), "exitCode": process.poll()}
        if connection.too_long:
            from .connected_sessions.codex_rpc import OutputTooLarge
            failed["message"] = str(OutputTooLarge())
        return failed

    deadline = started + timeout if timeout is not None else None
    thread_id = ""
    turn_id = ""
    accepted_turn_id = ""
    completed_turn_id = ""
    terminal_items_view = None
    answer_by_item: dict[str, str] = {}
    reasoning_shown: set[str] = set()  # reasoning items whose real summary or raw text already reached the chat
    # A running command's output, shown while it runs (Codex streams it; 12 Nov: Neyvia showed it only at the end).
    live_output: dict[str, str] = {}
    live_output_at: dict[str, float] = {}
    live_tools: dict[str, tuple[str, str]] = {}  # item id -> (tool name, call id)
    last_answer_item = ""
    tool_events: list[str] = []
    from .model_usage import CodexUsage, ZERO
    usage_tracker = CodexUsage(connection.total_usage or ZERO)
    request_usage = []
    failure: dict[str, Any] | None = None
    provider_error = ""  # Codex's own words for why the turn failed (usage limit, unknown model, ...)
    finished = False
    options_text = base_instructions + prompt  # the options note rides on the turn message
    options_plan = {} if "Better-option contract" in options_text or "Respect this recorded choice" in options_text else None
    tree_stopped = False
    from .codex_operation_inventory import inventory as make_inventory, operation as inventory_operation
    observed_operations: dict[str, dict[str, Any]] = {}
    operation_inventory: dict[str, Any] | None = None
    invocation_id = inventory_recorder.invocation_id if inventory_recorder is not None else uuid4().hex
    round_ids: list[str] = []
    round_id = ""
    round_closed = False
    pause_request = None
    pause_interrupt_sent = False
    pause_checkpoint = None

    def owner_pause_request():
        if inventory_recorder is None:return None
        from .owner_pause_checkpoint import current_runtime_request
        recorder = inventory_recorder.recorder
        return current_runtime_request(recorder.root, recorder.turn_id)

    def record_inventory(method, *args):
        nonlocal inventory_recorder
        if inventory_recorder is None:
            return None
        from .codex_invocation_store import InventoryCapacityReached
        try:
            return getattr(inventory_recorder, method)(*args)
        except InventoryCapacityReached:
            inventory_recorder.recorder.unavailable('recording_capacity')
            inventory_recorder = None
            emit('runtime.progress', 'Recovery recording capacity reached; this task continues, but recovery needs reconciliation.',
                 eventType='codex.operation_inventory.unavailable')
            return None

    def publish_inventory(value: dict[str, Any]) -> None:
        nonlocal round_closed
        for index, row in enumerate(value["operations"]):
            emit("runtime.operation_inventory", "", eventType="codex.operation_inventory.item",
                 invocationId=invocation_id, roundId=round_id, digest=value["digest"], index=index, operation=row)
        manifest = {key: val for key, val in value.items() if key != "operations"}
        emit("runtime.operation_inventory", "", eventType="codex.operation_inventory.manifest",
             invocationId=invocation_id, roundId=round_id, operationInventory=manifest,
             operationCount=len(value["operations"]))
        record_inventory('finish_round', round_id, value['digest'], value['complete'])
        round_closed = True
    steered: list[dict[str, Any]] = []
    steer_waiting: dict[int, tuple[str, str, list]] = {}  # request id -> (message id, text, attachment receipts)
    steer_seen: set[str] = set()
    steer_size = -1
    steer_next = 100
    # Codex starts MCP servers in the background and does not hold turn/start for them: a turn sent at once
    # runs without Neyvia's tools (its MCP server takes several seconds to start). Hold the turn until Codex
    # reports the server ready or failed, bounded so a broken server never stalls the chat.
    wants_neyvia_tools = any(str(arg).startswith("mcp_servers.neyvia.") for arg in config_args)
    mcp_status: dict[str, str] = dict(connection.mcp_status)
    held_turn: dict[str, Any] | None = None
    held_until = 0.0
    asked_user = False  # the turn ended on neyvia.ask_user: no answer text is expected, the question is the output
    answer_kinds: dict[str, str | None] = {}
    MCP_READY_WAIT = startup_budget + 5.0
    INIT_WAIT = 60.0
    capacity = CapacityRetry()

    def start_turn() -> None:
        nonlocal held_turn, failure, round_id, round_closed, accepted_turn_id, completed_turn_id
        if pause_request is not None:
            failure = {'code':'owner_pause_checkpoint_unavailable', 'stage':'owner_pause',
                       'message':'Owner Pause prevents another provider turn.'}
            held_turn = None
            return
        if wants_neyvia_tools and mcp_status.get("neyvia") != "ready":
            failure = {"code": "native_tools_unavailable", "stage": "tools.startup",
                       "message": "Neyvia tools did not become ready; no model turn was sent. "
                                  "Check the MCP startup error or raise NEYVIA_MCP_STARTUP_SECONDS for a slow cold start.",
                       "mcpStatus": dict(mcp_status)}
            held_turn = None
            return
        params, held_turn = held_turn, None
        capacity.last_params = dict(params)
        round_id = record_inventory('start_round', thread_id) or uuid4().hex
        round_closed = False
        round_ids.append(round_id)
        accepted_turn_id = completed_turn_id = ""
        observed_operations.clear()
        emit("runtime.operation_inventory", "", eventType="codex.operation_inventory.start",
             invocationId=invocation_id, roundId=round_id, roundIndex=len(round_ids)-1, threadId=thread_id)
        mark("turnRequested")
        send({"id": 3, "method": "turn/start", "params": params})
        emit("runtime.progress", "Model session ready", eventType="thread.started", elapsedMs=phases["threadReady"],
             mcpStatus=dict(mcp_status))

    def acknowledge(row: dict[str, Any]) -> None:
        if steer_paths is None:
            return
        try:
            steer_paths[1].parent.mkdir(parents=True, exist_ok=True)
            with steer_paths[1].open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({**row, "at": time.time()}) + "\n")
        except OSError:
            pass  # an unwritable acknowledgement must not skip the app-server's shutdown; the inbox line stays unanswered

    if steer_paths is not None and steer_paths[1].exists():
        # A later model call in the same turn must not resend messages an earlier call already delivered.
        for line in steer_paths[1].read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                steer_seen.add(str(json.loads(line).get("id") or ""))
            except ValueError:
                pass

    def forward_steers() -> None:
        nonlocal steer_size, steer_next
        if steer_paths is None or not thread_id or not turn_id or finished or capacity.due is not None:
            return
        try:
            size = steer_paths[0].stat().st_size
        except OSError:
            return
        if size == steer_size:
            return
        steer_size = size
        for line in steer_paths[0].read_text(encoding="utf-8", errors="replace").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            message_id, text = str(row.get("id") or ""), str(row.get("text") or "").strip()
            images = row.get("images") if isinstance(row.get("images"), list) else []
            if not message_id or message_id in steer_seen or not (text or images):
                continue
            steer_seen.add(message_id)
            from .connected_sessions.codex import _build_input
            from .connected_sessions.codex_rpc import CodexError
            try:
                user_input = _build_input(text, images)
            except CodexError as exc:
                acknowledge({"id": message_id, "ok": False, "error": str(exc)})
                continue
            attachments = [{"name": image.get("name") or "Attached image", "mime": image["mime"]} for image in images]
            steer_next += 1
            steer_waiting[steer_next] = (message_id, text, attachments)
            send({"id": steer_next, "method": "turn/steer", "params": {
                "threadId": thread_id, "expectedTurnId": turn_id, "input": user_input}})

    def wait_for_capacity(failed: dict[str, Any]) -> bool:
        """Schedule the same thread's next attempt; the wait is not charged to the turn's deadline."""
        nonlocal deadline
        waiting = capacity.schedule(failed, now=time.monotonic(), thread_id=thread_id,
                                    turn_id=turn_id, asked_user=asked_user)
        if not waiting:
            return False
        if deadline is not None:
            deadline += waiting["delaySeconds"]
        emit("runtime.progress", progress_text(waiting["delaySeconds"], waiting["attempt"], model=model),
             eventType="turn.capacity_wait", model=model, waitSeconds=waiting["delaySeconds"], **waiting)
        return True

    try:
        if connection.initialized and connection.thread_id and continuation_prompt is not None:
            # Reuse the actual thread; the cold prompt contains saved history.
            mark("initialized")
            mark("warmConnection")
            mark("threadReady")
            thread_id = connection.thread_id
            held_turn = {"threadId": thread_id, "input": [{"type": "text", "text": continuation_prompt}], "summary": "detailed"}
            if effort:
                held_turn["effort"] = effort
            start_turn()
        else:
            send({"id": 1, "method": "initialize", "params": {
                "clientInfo": {"name": "neyvia-native", "version": "1.0"},
            }})
        while not finished and failure is None:
            try:
                pending_pause = owner_pause_request()
            except (OSError, ValueError, KeyError, TypeError):
                pending_pause = None  # Invalid metadata never grants a checkpoint or Resume.
            if chat_cancellation_requested() and pending_pause is None:
                failure = {"code": "user_cancelled", "message": "Stopped by you."}
                break
            if pending_pause is not None:
                pause_request = pending_pause
                if time.time() >= pause_request['deadline']:
                    failure = {'code':'owner_pause_checkpoint_timeout', 'stage':'owner_pause',
                               'message':'Owner Pause checkpoint expired; work remains stopped and unverified.'}
                    break
                from .agent_host_requests import status as host_request_status
                try:
                    host_state = host_request_status(inventory_recorder.recorder.root, pause_request['runId'])
                    returned_boundary = (host_state['handlersDrained'] is True and host_state['uncertainOutcomes'] == 0
                        and all(op.get('status') in {'completed','failed','declined','cancelled','interrupted'}
                                for op in observed_operations.values()))
                except (OSError, ValueError, KeyError, TypeError):
                    returned_boundary = False
                if accepted_turn_id and not pause_interrupt_sent and returned_boundary:
                    # Exact supported RPC on this still-owned connection. No
                    # model message or new provider turn is sent for a Pause.
                    send({'id':'owner-pause-'+uuid4().hex, 'method':'turn/interrupt',
                          'params':{'threadId':thread_id, 'turnId':accepted_turn_id}})
                    pause_interrupt_sent = True
                    mark('ownerPauseInterruptSent')
                elif not accepted_turn_id and 'turnRequested' not in phases:
                    failure = {'code':'owner_pause_checkpoint_unavailable', 'stage':'owner_pause',
                               'message':'Owner Pause arrived before provider admission; original work remains stopped.'}
                    break
            remaining = deadline - time.monotonic() if deadline is not None else 0.25
            if remaining <= 0:
                failure = {"code": "executor_timeout", "stage": request_stage(), "retrySafety": "reconcile_before_retry"}
                break
            if "initialized" not in phases and time.monotonic() - started > INIT_WAIT:
                # A wrapper or broken install that never answers initialize must not consume the whole turn budget.
                failure = {"code": "executor_failed", "stage": "initialize",
                           "message": f"Codex did not answer initialize within {INIT_WAIT:g}s."}
                break
            retry_params = capacity.take(time.monotonic()) if pause_request is None else None
            if retry_params is not None:
                held_turn = retry_params
                provider_error = ""
                turn_id = ""
                emit("runtime.progress", "Retrying the same model", eventType="turn.capacity_retry",
                     attempt=len(capacity.attempts), model=model, threadId=thread_id)
                start_turn()
            forward_steers()
            if held_turn is not None and time.monotonic() >= held_until:
                mark("toolsWaitTimedOut")
                start_turn()
            try:
                source, raw = incoming.get(timeout=min(remaining, 0.25))
            except queue.Empty:
                if process.poll() is not None:
                    failure = ended()
                    break
                continue
            if raw is None:
                if source == "stdout" and not finished:
                    failure = ended()
                    break
                continue
            if source == "stderr":
                stderr_tail.append(raw[-500:])
                stderr_tail = stderr_tail[-8:]
                continue
            try:
                event = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(event, dict):
                continue
            request_id = event.get("id")
            error = event.get("error")
            if request_id in steer_waiting and not event.get("method"):
                message_id, text, attachments = steer_waiting.pop(request_id)
                if error:
                    detail = str(error.get("message") if isinstance(error, dict) else error)[:300]
                    acknowledge({"id": message_id, "ok": False, "error": detail or "The model did not take the message."})
                elif not isinstance(event.get("result"), dict) or event["result"].get("turnId") != turn_id:
                    acknowledge({"id": message_id, "ok": False, "error": "Codex did not confirm delivery to this turn. Check the chat before sending again."})
                else:
                    steered.append({"text": text, "at": time.time(), "attachments": attachments})
                    acknowledge({"id": message_id, "ok": True})
                    emit("runtime.user_steer", text, eventType="turn.steer", messageId=message_id, attachments=attachments)
                continue
            if error and request_id in {1, 2, 3}:
                failure = {"code": "executor_failed", "stage": {1: "initialize", 2: "thread/start", 3: "turn/start"}[request_id],
                           "detail": str(error.get("message") if isinstance(error, dict) else error)[:500]}
                if request_id == 3 and pause_request is None and wait_for_capacity(failure):
                    publish_inventory(make_inventory(thread_id, turn_id, list(observed_operations.values()), reason="capacity_retry"))
                    failure = None
                    continue
                break
            result = event.get("result") if isinstance(event.get("result"), dict) else {}
            if request_id == 1:
                mark("initialized")
                connection.initialized = True
                send({"method": "initialized", "params": {}})
                mark("threadRequested")
                sandbox = ("danger-full-access" if permission_mode == "full-access" else "workspace-write") if allow_mutations else "read-only"
                from .project_programs import codex as project_start
                trust, own_text = project_start(None, cwd, sandbox, options_session_id)
                send({"id": 2, "method": "thread/start", "params": {
                    "cwd": str(cwd), "model": model,
                    "sandbox": sandbox, **({"config": trust} if trust else {}),
                    "approvalPolicy": "never", "ephemeral": not persistent_history,
                    **({"threadSource": "neyvia-native-runtime"} if persistent_history else {}),
                    "baseInstructions": base_instructions,
                    "developerInstructions": own_text,
                }})
                emit("runtime.progress", "Connected to Codex", eventType="thread.starting", elapsedMs=phases["initialized"])
            elif request_id == 2:
                mark("threadReady")
                thread_id = str((result.get("thread") or {}).get("id") or "")
                if not thread_id:
                    failure = {"code": "executor_failed", "stage": "thread/start"}
                    break
                if persistent_history:
                    from .connected_sessions.titles import short_title
                    send({"id": "native-title", "method": "thread/name/set", "params": {
                        "threadId": thread_id, "name": short_title(prompt, str(cwd))}})
                    from .ui_command_bus import bus_for
                    bus = bus_for(inventory_recorder.recorder.root)
                    bus.update("nativeCodexThreads", {
                        thread_id: {"sessionId": options_session_id, "invocationId": invocation_id}})
                params: dict[str, Any] = {
                    "threadId": thread_id, "input": [{"type": "text", "text": prompt}],
                    "summary": "detailed",
                }
                if effort:
                    params["effort"] = effort
                held_turn, held_until = params, time.monotonic() + MCP_READY_WAIT
                if wants_neyvia_tools and mcp_status.get("neyvia") not in {"ready", "failed", "cancelled"}:
                    emit("runtime.progress", "Loading Neyvia tools", eventType="tools.loading")
                else:
                    start_turn()
            elif request_id == 3:
                capacity.turn_accepted = True
                mark("turnStarted")
                turn_id = str((result.get("turn") or {}).get("id") or "")
                accepted_turn_id = turn_id
                if turn_id:
                    record_inventory('bind_turn', round_id, turn_id)
                emit("runtime.progress", "Model is responding", eventType="turn.started", elapsedMs=phases["turnStarted"])
                if turn_id:
                    acknowledge({"ready": True})
            elif request_id is not None and event.get("method"):
                # An unhandled server request must fail explicitly instead of hanging.
                send({"id": request_id, "error": {"code": -32601, "message": "Neyvia cannot grant this interactive request."}})
            method = str(event.get("method") or "")
            params = event.get("params") if isinstance(event.get("params"), dict) else {}
            if method == "mcpServer/startupStatus/updated":
                mcp_status[str(params.get("name") or "")] = str(params.get("status") or "")
                if held_turn is not None and mcp_status.get("neyvia") in {"ready", "failed", "cancelled"}:
                    mark("toolsReady")
                    start_turn()
            if method == "item/agentMessage/delta":
                item_id = str(params.get("itemId") or "answer")
                delta = str(params.get("delta") or "")
                if delta:
                    mark("firstAnswer")
                    answer_by_item[item_id] = answer_by_item.get(item_id, "") + delta
                    last_answer_item = item_id
                    emit("runtime.answer_delta", delta, eventType=method, itemId=item_id,
                         **({"messageKind": answer_kinds[item_id]} if item_id in answer_kinds else {}))
            elif method == "item/reasoning/summaryTextDelta":
                delta = str(params.get("delta") or "")
                if delta:
                    mark("firstReasoningSummary")
                    # 17 Nov: without the item id every reasoning step of a response was glued into one block at the
                    # first step's place ("**Preparing context lookup****Locating relevant checklist items**").
                    reasoning_shown.add(str(params.get("itemId") or ""))
                    emit("runtime.reasoning_summary_delta", delta, eventType=method, itemId=str(params.get("itemId") or ""))
            elif method == "item/reasoning/summaryPartAdded" and int(params.get("summaryIndex") or 0) > 0:
                emit("runtime.reasoning_summary_delta", "\n\n", eventType=method,  # keep the summary's paragraphs apart
                     itemId=str(params.get("itemId") or ""))
            elif method == "item/reasoning/textDelta":
                # Open models served through Codex stream their full reasoning; show it as the model wrote it.
                delta = str(params.get("delta") or "")
                if delta:
                    reasoning_shown.add(str(params.get("itemId") or ""))
                    emit("runtime.thinking_delta", delta, eventType=method, source="provider.reasoning_content",
                         itemId=str(params.get("itemId") or ""), outputIndex=params.get("contentIndex"))
            elif method == "item/commandExecution/outputDelta":
                item_id = str(params.get("itemId") or "")
                delta = str(params.get("delta") or "")
                if item_id and delta and item_id in live_tools:
                    live_output[item_id] = (live_output.get(item_id, "") + delta)[-6000:]
                    now = time.monotonic()
                    if now - live_output_at.get(item_id, 0.0) >= 0.5:
                        live_output_at[item_id] = now
                        name, call = live_tools[item_id]
                        emit("runtime.tool", name, eventType=method, tool=name, toolStatus="running", status="running",
                             callId=call, itemId=item_id, output=recorded_value(live_output[item_id]))
            elif method in {"item/started", "item/completed"}:
                if method == "item/completed":
                    codex_change(params.get("item"))
                if completion is not None:
                    completion.observe_codex(method, params)
                    for note in completion.notes() if method == "item/completed" and turn_id and hasattr(completion, "notes") else []:
                        send({"id": "neyvia-note", "method": "turn/steer", "params": {"threadId": thread_id, "expectedTurnId": turn_id, "input": [{"type": "text", "text": note, "text_elements": []}]}})
                item = params.get("item") if isinstance(params.get("item"), dict) else {}
                observed = inventory_operation(item)
                if observed is not None:
                    # Missing IDs cannot be safely merged or assumed absent.
                    observed_operations[observed.get("itemId") or f"missing:{len(observed_operations)}"] = observed
                item_type = str(item.get("type") or "")
                if item_type == "agentMessage":
                    from .turn_messages import message_kind
                    item_id = str(item.get("id") or "answer")
                    answer_kinds[item_id] = message_kind(item.get("phase"), answer_kinds.get(item_id))
                    emit("runtime.answer_start" if method == "item/started" else "runtime.answer_end", "",
                         itemId=item_id, messageKind=answer_kinds[item_id], eventType=method)
                    if method == "item/completed":
                        actual = str(item.get("text") or "")
                        record_prose(ui_root, options_session_id, actual)
                        if actual:
                            previous = answer_by_item.get(item_id, "")
                            # Some transports deliver the complete item without deltas.
                            if not previous:
                                emit("runtime.answer_delta", actual, itemId=item_id, messageKind=answer_kinds[item_id])
                            answer_by_item[item_id] = actual
                            last_answer_item = item_id
                elif item_type == "reasoning" and method == "item/completed":
                    item_id = str(item.get("id") or "")
                    summary = [str(part).strip() for part in item.get("summary") or [] if str(part).strip()]
                    if summary and item_id not in reasoning_shown:
                        # A transport that sends the finished item without deltas: its real summary, as Codex wrote it.
                        reasoning_shown.add(item_id)
                        emit("runtime.reasoning_summary_delta", "\n\n".join(summary), eventType=method, itemId=item_id)
                    elif not summary and not item.get("content") and item_id not in reasoning_shown:
                        # Encrypted reasoning only: say so in one line; never stand derived words in for a summary.
                        emit("runtime.reasoning_withheld", "Codex kept this step's reasoning encrypted and shared no summary.",
                             eventType=method, itemId=item_id)
                elif item_type and item_type not in {"userMessage", "reasoning", "agentMessage"}:
                    capacity.observe_tool(method, item)
                    if item_type not in tool_events:
                        tool_events.append(item_type)
                    tool_name = str(item.get("tool") or item.get("name") or item_type)
                    if (method == "item/completed" and tool_name == "neyvia.ask_user"
                            and str(item.get("status") or "completed") == "completed" and not item.get("error")):
                        asked_user = True
                    tool_goal = recorded_value(item.get("description") or item.get("goal") or item.get("purpose"))
                    command_text = recorded_value(item.get("command"))
                    input_value = (item.get("arguments") or item.get("input")
                                   or item.get("query") or item.get("changes")
                                   or ({"path": item["path"]} if item.get("path") else None))
                    input_text = recorded_value(input_value)
                    output_text = recorded_value(
                        item.get("aggregatedOutput") or item.get("result") or item.get("output")
                    ) if method == "item/completed" else ""
                    error_value = item.get("error")
                    error_text = recorded_value(error_value.get("message") if isinstance(error_value, dict)
                                                and error_value.get("message") else error_value)
                    status = "started" if method == "item/started" else (
                        "failed" if error_text or str(item.get("status") or "").lower() in {"failed", "error"}
                        else "completed"
                    )
                    item_id = str(item.get("id") or "")
                    call_id = str(item.get("callId") or item.get("call_id") or item_id)
                    # Codex's own exit code and duration for the item (commands, MCP and dynamic tools report both).
                    extra = {key: item[key] for key in ("exitCode", "durationMs")
                             if isinstance(item.get(key), int) and not isinstance(item.get(key), bool)}
                    if tool_name == "neyvia.terminal.exec":
                        # Neyvia's command tool reads in the chat like Codex's own commands: the command as the title,
                        # its output and exit code, plus which layer served it (tool_stats counts that).
                        shown = command_tool_display(input_value, item.get("result") if method == "item/completed" else None)
                        command_text = shown.pop("command", "") or command_text
                        if "output" in shown:
                            output_text = recorded_value(shown.pop("output"))
                        extra.update(shown)
                    if method == "item/started" and item_type == "commandExecution" and item_id:
                        live_tools[item_id] = (tool_name, call_id)
                    elif method == "item/completed":
                        live_tools.pop(item_id, None)
                        live_output.pop(item_id, None)
                    emit("runtime.tool", tool_name, eventType=method, tool=tool_name,
                         toolStatus=status, status=status,
                         callId=call_id, command=command_text, input=input_text,
                         output=output_text,  # a failed command's output is what explains the failure
                         error=error_text, goal=tool_goal, itemId=item_id, **extra)
            elif method == "turn/plan/updated" and options_plan is None:
                from .better_options import plan_contract
                options_plan = plan_contract("Plan: " + "; ".join(str(s.get("step") or "") for s in params.get("plan", [])), root=cwd, session_id=options_session_id)
                if options_plan.get("optionsContract"):
                    send({"id": "options-plan", "method": "turn/steer", "params": {"threadId": thread_id, "expectedTurnId": turn_id, "input": [{"type": "text", "text": options_plan["optionsContract"], "text_elements": []}]}})
            elif method == "thread/tokenUsage/updated":
                token_usage = params.get("tokenUsage") or {}
                if usage_tracker.observe(token_usage.get("total")):
                    from .model_usage import counters
                    last = counters(token_usage.get("last"))
                    if last is not None:
                        request_usage.append({**last, "model": model, "requests": 1})
                    receipt = {**usage_tracker.receipt(), "requestUsage": list(request_usage)}
                    emit("runtime.progress", "", eventType="model.usage", usage=receipt)
            elif method == "error":
                error = params.get("error") if isinstance(params.get("error"), dict) else {}
                if not params.get("willRetry") and error.get("message"):
                    provider_error = str(error["message"])[:1000]
            elif method in {"turn/completed", "turn/failed"}:
                mark("turnFinished")
                turn = params.get("turn") if isinstance(params.get("turn"), dict) else {}
                completed_turn_id = str(turn.get("id") or "")
                terminal_items_view = turn.get("itemsView") if turn.get("itemsView") in {"full", "summary", "notLoaded"} else None
                turn_id = str(turn.get("id") or turn_id)
                failure = turn_failure(method, turn, provider_error)
                if pause_request is not None:
                    failure = {'code':'owner_pause_checkpoint', 'stage':'owner_pause',
                               'status':turn.get('status'), 'message':'Paused by the owner; unfinished work and evidence are preserved.'}
                if failure and pause_request is None and wait_for_capacity(failure):
                    publish_inventory(make_inventory(thread_id, turn_id, list(observed_operations.values()), reason="capacity_retry"))
                    failure = None
                    continue
                finished = True
    except (BrokenPipeError, OSError) as exc:
        # A failed write can have reached the server; retain the attempted phase.
        failure = {"code": "executor_failed", "stage": request_stage(),
                   "message": str(exc)[:500], "retrySafety": "reconcile_before_retry"}
    finally:
        for message_id, _text, _attachments in steer_waiting.values():
            acknowledge({"id": message_id, "ok": False, "error": "The turn ended before the model took the message."})
        if turn_id:
            acknowledge({"closed": True})
        # The owned reader is the only consumer of this connection. A completed
        # notification carries only a summary. Ask for the exact owned final
        # turn's full items while this connection is still ours. The official
        # ephemeral history APIs reject this request, hence tracked runs retain
        # provider history. Never promote a notification summary or live items.
        final_thread, inventory_reason, read_error_code = None, 'turn_not_accepted', None
        inventory_source = "thread/turns/list:itemsView=full" if persistent_history else "thread/read:includeTurns"
        if thread_id and turn_id and accepted_turn_id == turn_id:
            from .codex_operation_inventory import read_final_turn
            final_thread, inventory_reason, inventory_source, read_error_code = read_final_turn(
                send, incoming, thread_id, turn_id, persistent=persistent_history,
                budget=max(0, pause_request['deadline'] - time.time()) if pause_request else 3.0,
                interrupt=not finished)
        operation_inventory = make_inventory(thread_id, turn_id, list(observed_operations.values()),
                                             thread=final_thread, reason=inventory_reason, source=inventory_source)
        emit("runtime.progress", "", eventType="codex.inventory_read_status",
             method=inventory_source, terminalItemsView=terminal_items_view,
             errorCode=read_error_code, complete=operation_inventory["complete"], reason=operation_inventory["reason"])
        # One operation per bounded frame avoids chat_stream's 24 KiB data
        # truncation. A missing frame or manifest must fail closed on replay.
        # The consumer must independently bind all frames to its exact run.
        try:
            if round_id and not round_closed:
                publish_inventory(operation_inventory)
            emit("runtime.operation_inventory", "", eventType="codex.operation_inventory.invocation_end",
                 invocationId=invocation_id, roundIds=round_ids)
            record_inventory("close")
        except Exception:
            # A notification failure must not prevent owned-process retirement.
            pass
        if pause_request is not None and inventory_recorder is not None:
            try:
                from .owner_pause_checkpoint import record_provider_result
                recorder = inventory_recorder.recorder
                pause_checkpoint = record_provider_result(recorder.root, recorder.turn_id, pause_request,
                    thread_id=thread_id, provider_turn_id=turn_id, inventory=operation_inventory)
            except (OSError, ValueError, KeyError, TypeError):
                pause_checkpoint = {'available':False, 'reason':'owner_pause_checkpoint_unavailable'}
        reusable = finished and failure is None and bool(last_answer_item or asked_user) and continuation_prompt is not None
        history_archived = None
        if (persistent_history and not reusable and finished and thread_id and turn_id
                and accepted_turn_id == completed_turn_id == turn_id and not chat_cancellation_requested()):
            # This is the private provider execution created by this owner,
            # never an imported/person-owned chat. Reversible archive retains
            # its read evidence without another finished chat in the sidebar.
            archive_id = "archive-" + uuid4().hex
            pending_archive = []
            history_archived = False
            try:
                send({"id": archive_id, "method": "thread/archive", "params": {"threadId": thread_id}})
                until = time.monotonic() + 2.0
                while time.monotonic() < until:
                    try:
                        source, raw = incoming.get(timeout=min(.1, max(.001, until - time.monotonic())))
                    except queue.Empty:
                        continue
                    try:
                        event = json.loads(raw) if source == "stdout" and raw else None
                    except (ValueError, TypeError):
                        event = None
                    if isinstance(event, dict) and event.get("id") == archive_id and not event.get("method"):
                        history_archived = not event.get("error") and isinstance(event.get("result"), dict)
                        break
                    pending_archive.append((source, raw))
            except (BrokenPipeError, OSError):
                pass
            finally:
                for event in pending_archive:
                    incoming.put(event)
            emit("runtime.progress", "", eventType="codex.provider_history.archive", archived=history_archived)
        if reusable:
            connection.thread_id, connection.last_turn_id = thread_id, turn_id
            connection.mcp_status = dict(mcp_status)
            connection.total_usage = usage_tracker.total
        # Parent exit alone cannot prove that its MCP/tool descendants stopped.
        # Capture the identity while it is still live; a dead parent's poll alone
        # cannot establish that this turn's descendants were stopped.
        live_birth = process_started_at(process.pid) if process.poll() is None else None
        tree_stopped = release_codex(connection, reusable=reusable) is True
        retired_birth = process_started_at(process.pid)
        # Reader threads can enqueue the diagnostic just after stdout EOF.
        # The connection is retired above; drain only already available lines.
        while not reusable:
            try:
                source, raw = incoming.get_nowait()
            except queue.Empty:
                break
            if source == "stderr" and raw:
                stderr_tail.append(raw[-500:])
                stderr_tail = stderr_tail[-8:]

    answer = answer_by_item.get(last_answer_item, "").strip()
    if not failure and not answer and not asked_user:
        failure = {"code": "empty_output"}
    if failure:
        # Codex explains most failures only on stderr (stream errors, rejected requests); keep its words. The
        # websocket 426 line is the local router declining websockets before Codex falls back to HTTP: not a cause.
        import re
        logged = [re.sub(r"\x1b\[[0-9;]*m", "", line).strip() for line in stderr_tail]
        logged = [line for line in logged if line and "426 Upgrade Required" not in line]
        if logged:
            failure["stderr"] = logged[-6:]
            errors = [line for line in logged if " ERROR " in line or " WARN " in line]
            if errors and not failure.get("message"):
                failure["message"] = errors[-1].split(": ", 1)[-1][:1000] if ": " in errors[-1] else errors[-1][:1000]
        failure.update({"processTreeStopped": tree_stopped, "processTreeVerified": tree_stopped,
                        "partialOutput": answer,
                        "observedToolLabels": tool_events,
                        "sideEffects": "uncertain" if allow_mutations else "source_read_only_task_records_possible",
                        "retrySafety": "reconcile_before_retry",
                        "nextAction": "Inspect the saved run receipt and reconcile any action before continuing.",
                        "capacityRetry": {"attempts": capacity.attempts, "waiting": capacity.due is not None}})
    emit("runtime.error" if failure else "runtime.progress",
         (failure.get("message") or failure.get("detail") or "Model turn failed") if failure else "Model turn completed",
         eventType="turn.failed" if failure else "turn.completed",
         **({"code": failure.get("code"), "stage": failure.get("stage")} if failure else {}))
    retirement = None
    if (not failure and finished and turn_id and not reusable and tree_stopped
            and process_birth and live_birth == process_birth
            and (retired_birth is None or (retired_birth and retired_birth != process_birth))):
        retirement = {"processTreeStopped": True, "processTreeVerified": True,
                      "processId": process.pid, "processStartedAt": process_birth,
                      "externalRuntimeSessionId": thread_id, "externalRuntimeTurnId": turn_id,
                      "sourceMethod": "codex_app_server.release_codex.stop_owned_process"}
    from .turn_messages import FINAL_ANSWER
    return {"messageKind": answer_kinds.get(last_answer_item) or (FINAL_ANSWER if answer else None), "output": answer if not failure else (
        ("Codex stopped the turn: " + failure["message"] + "\n\n" if failure.get("message") else "")
        + "The turn did not finish. What it already did is kept; check the last steps before sending again."
    ), "failure": failure, "runtimeRetirement": retirement, "operationInventory": operation_inventory,
            "ownerPauseCheckpoint": pause_checkpoint,
            "providerHistory": {"persisted": persistent_history, "archived": history_archived},
            "externalSessionId": thread_id, "turnId": turn_id,
            "toolEvents": tool_events, "steered": steered,
            "capacityRetry": {"attempts": capacity.attempts, "sameThread": True, "model": model},
            "usage": ({**usage_tracker.receipt(), "requestUsage": request_usage} if usage_tracker.receipt() else None), "durationMs": int((time.monotonic() - started) * 1000),
            "phaseTimingsMs": phases,
            "localSetupMs": phases.get("turnStarted"),
            "providerToFirstOutputMs": (min(phases[name] for name in ("firstAnswer", "firstReasoningSummary") if name in phases) - phases["turnStarted"])
                if "turnStarted" in phases and any(name in phases for name in ("firstAnswer", "firstReasoningSummary")) else None}
