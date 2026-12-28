"""Small connected-Codex lifecycle hooks for the shared completion gate."""
from types import SimpleNamespace

from .turn_completion import TurnCompletion


def begin(run, cwd, params, *, scope=None, state_root=None, full_access=False, chat=None):
    if not cwd:
        # No working folder to observe: the turn still runs, without a completion gate (finish() skips it).
        run.completion = None
        return
    from . import turn_loop
    request = "\n".join(str(i.get("text") or "") for i in params.get("input") or [] if isinstance(i, dict))
    run.turn_loop = turn_loop.start(cwd, run_id=run.run_id, route="codex-chat", built_by="codex", request=request,
                                    state_root=state_root or cwd, session_id=scope or run.session_id, full_access=full_access, chat=chat)
    if run.turn_loop is not None:
        # Plan, act, check, repair (turn_loop.py): the baseline scan runs beside the model, not before the turn starts.
        run.completion = None
        run.completion_params = dict(params)
        return
    run.completion = TurnCompletion(cwd, run_id=run.run_id)
    from .turn_completion_journal import start
    start(run.completion)
    run.completion_params = dict(params)
    run.completion_scope = scope or run.session_id


def bind_gateway(config, run_id):
    server = config.get("mcp_servers.neyvia")
    if isinstance(server, dict):
        server.setdefault("env", {})["NEYVIA_CL_TASK_ID"] = run_id
    return config


def finish(adapter, run, state, error):
    loop = getattr(run, "turn_loop", None)
    if loop is not None:
        return _finish_loop(adapter, run, loop, state)
    gate = getattr(run, "completion", None)
    if gate is None:
        return False
    # The same observer implementation as OWN; no model/judge request.
    from .neyvia_agent import _product_cl_completion
    params = run.completion_params
    config = SimpleNamespace(root=gate.root, control_root=gate.root, session_id=getattr(run, "completion_scope", run.session_id),
        allow_mutations=False, native_mutation_tools=(), permission_mode="read-only")
    cl = _product_cl_completion(config, None, run.run_id)
    receipt = gate.assess(gate.answer, reported=state, cl=cl, pending=bool(run.pending), failure=state != "completed")
    repair = gate.repair_prompt(receipt, allowed=state == "completed" and not run.interrupt_requested and not run.pending)
    if repair:
        from .connected_sessions.codex_rpc import CodexError
        try:
            run.turn_id = None
            response = adapter._rpc("turn/start", {**params, "input": [{"type": "text", "text": repair}]}, timeout=60)
            turn = response.get("turn") or {}
            gate.answer = ""
            adapter._set_turn(run, str(turn.get("id") or ""), turn)
            return True
        except CodexError as exc:
            receipt = gate.assess(gate.answer, reported="failed", cl=cl, failure=True)
            receipt["repairError"] = type(exc).__name__
    run.emit({"type": "completion.receipt", "sessionId": run.session_id,
        "doneStatus": receipt["doneStatus"], "turnCompletion": receipt,
        "reportedOutcome": receipt["reportedOutcome"], "verifiedOutcome": receipt["verifiedOutcome"],
        "outputPaths": list(receipt["changedFiles"])})
    if receipt["applicable"] and receipt["verifiedOutcome"] in {"unverified", "failed"} and run.stream:
        run.stream.handle("item/completed", {"item": {"id": "completion:" + run.run_id, "type": "agentMessage",
            "text": "Completion " + receipt["verifiedOutcome"] + ": " + "; ".join(
                i.get("evidence") or i["code"] for i in receipt["issues"])}})
    return False


def _finish_loop(adapter, run, loop, state):
    """Connected Codex chats: check the finished turn; send it back once on the same thread when proof is missing."""
    from . import turn_loop
    answer = loop.gate.answer if loop.ready() and loop.gate is not None else ""
    # An active goal starts its own next turn on this thread; a send-back would race it, so only the card says what is unchecked.
    goal_active = ((getattr(adapter, "_goals", None) or {}).get(getattr(run, "thread_id", "")) or {}).get("status") == "active"
    allowed = state == "completed" and not run.interrupt_requested and not run.pending and not goal_active
    text, receipt = turn_loop.safe_finish(loop, answer, reported=state, failure=run.interrupt_requested or state not in {"completed", "interrupted"},
                                pending=bool(run.pending), allow_repair=allowed)
    if text and not run.interrupt_requested:
        from .connected_sessions.codex_rpc import CodexError
        if run.stream:
            run.stream._notice(turn_loop.caught_line(receipt), "info", "turn-loop:" + run.run_id)
        try:
            run.turn_id = None
            response = adapter._rpc("turn/start", {**run.completion_params, "input": [{"type": "text", "text": text}]}, timeout=60)
            turn = response.get("turn") or {}
            # Keep the file baseline, but only the new turn can supply its
            # final reply. The previous answer is in the saved first round.
            if loop.gate is not None:
                loop.gate.answer = ""
            adapter._set_turn(run, str(turn.get("id") or ""), turn)
            return True
        except CodexError as exc:
            _, receipt = turn_loop.safe_finish(loop, answer, reported="failed", failure=True, allow_repair=False)
            receipt["repairError"] = type(exc).__name__
    if receipt.get("applicable"):
        from .version_loop import publish_codex_delivery
        publish_codex_delivery(run, receipt)
        run.emit({"type": "completion.receipt", "sessionId": run.session_id, "doneStatus": receipt["doneStatus"],
                  "turnCompletion": receipt, "verifiedOutcome": receipt["verifiedOutcome"], "proof": receipt.get("proof"),
                  "turnLoop": receipt.get("turnLoop"), "outputPaths": receipt.get("deliveryPaths", list(receipt.get("changedFiles") or {}))})
    return False
