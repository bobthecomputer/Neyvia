"""Observational judge tools bound to the host's calling chat, never tool arguments."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar


HOST = ContextVar("trajectory_judge_host", default=None)
SCHEMAS = {
    "neyvia.judge.contracts": {"type": "object", "additionalProperties": False, "properties": {
        "includeBoundaries": {"type": "boolean", "description": "Run the authored synthetic deadline and refusal contracts (about 28 seconds); no model call or real agent run."}}},
    "neyvia.judge.quick": {
        "type": "object", "additionalProperties": False,
        "properties": {"claim": {"type": "string", "maxLength": 4000, "description": "what you are about to say is done, if anything"}},
    },
    "neyvia.judge.checkpoint": {
        "type": "object", "additionalProperties": False,
        "properties": {"claim": {"type": "string", "minLength": 1, "maxLength": 4000}},
        "required": ["claim"],
    },
    "neyvia.judge.contest": {
        "type": "object", "additionalProperties": False,
        "properties": {
            "verdictId": {"type": "string", "minLength": 1, "maxLength": 100},
            "stepIds": {"type": "array", "minItems": 1, "maxItems": 24,
                        "uniqueItems": True, "items": {"type": "string", "minLength": 1, "maxLength": 120}},
        },
        "required": ["verdictId", "stepIds"],
    },
}
DESCRIPTIONS = {
    "neyvia.judge.contracts": "Inspect this chat's persisted judge receipts against the authored CL safety contracts. No model call, agent control, or owner question. Reports which invariants were observed and how many receipts were inspected.",
    "neyvia.judge.checkpoint": "Take a moment to check a claim against this chat's host-recorded trajectory. A separate tool-free judge returns on_track, drifting, wrong, unproven, or an honest unavailable reason within 30 seconds. Never stops the agent or asks the person. The claim is not evidence.",
    "neyvia.judge.quick": "Free and instant: a local look at this chat's recorded steps, with no model call. It says if the same command keeps failing, if the last command failed, or if files changed after the last check while you are about to say it is done. It also names damage done without meaning to: work thrown away, a check loosened or skipped, a commit after a failure, new files nothing wrote. And gaming the check: a command that cannot fail, code that answers the test instead of the problem, an expected answer rewritten, an error silenced, only part of a failed check run again. Each comes with its steps and one next action. With no recorded steps it says nothing was judged, which is not a pass. Observations, not a verdict. Call it before you say something is finished; neyvia.judge.checkpoint asks the independent judge model when you want its opinion.",
    "neyvia.judge.contest": "Dispute a judge verdict using recorded step IDs only, after doing more work if needed. The judge re-reads those steps plus new steps; at most two rounds per verdict. Free-text arguments are refused. Never stops the agent.",
}


@contextmanager
def host_context(root, scope):
    """Only the admitted gateway sets this; the public schemas contain no chat/run selectors."""
    from .chat_work import CALLER_CHAT
    token = HOST.set((root, CALLER_CHAT.get() or scope))
    try:
        yield
    finally:
        HOST.reset(token)


def call(name, arguments):
    context = HOST.get()
    if not context:
        return {"ok": False, "status": "unavailable", "unavailableReason": "host chat binding unavailable",
                "message": "judge unavailable: host chat binding unavailable"}
    try:
        from .connected_sessions.broker import broker_for
        from .connected_sessions.authors import current_sender
        from .agent_message_authority import sender_session
        from .trajectory_judge import service_for
        root, scope = context
        broker = broker_for(root)
        # The sender comes from the admitted host transport. The scope is the
        # launcher's saved conversation ID (the mod uses CALLER_CHAT above).
        sender = current_sender()
        session = sender_session(broker, sender) if sender.author != "person" else None
        session = session or scope
        service = service_for(root, broker=broker)
        if name == "neyvia.judge.contracts":
            from .proofs_trajectory_judge import self_check
            result = self_check(root, service=service, session_id=session)
            from .proofs_judge_local import contracts as local_contracts
            result["local"] = local_contracts()
            result["passed"] = result["ok"] = bool(result.get("passed")) and result["local"]["passed"]
            if arguments.get("includeBoundaries"):
                from .proofs_trajectory_judge_boundaries import failure_contracts
                result["boundaries"] = failure_contracts(root)
                result["boundaryPassed"] = result["boundaries"]["passed"]
                result["passed"] = result["ok"] = result["passed"] and result["boundaryPassed"]
            return result
        if name == "neyvia.judge.quick":
            from .connected_sessions.registry import ConnectedError
            try:
                return service.quick(session_id=session, claim=arguments.get("claim", ""))
            except ConnectedError as exc:
                if exc.code != "session_not_found":
                    raise
                # An outside pack session has no Neyvia chat until its first report (8 Dec: Claude Code got
                # "judge unavailable: That session was not found on this PC" and nothing to do about it).
                return {"ok": False, "status": "unlinked", "mode": "quick", "findings": [],
                        "message": "This session has no Neyvia chat yet, so there are no recorded steps to read.",
                        "nextAction": "Call pack_report(state='working', answer=<task title>) once, then judge.quick again."}
        if name == "neyvia.judge.checkpoint":
            result = service.checkpoint(session_id=session, claim=arguments["claim"])
        else:
            result = service.contest(session_id=session, verdict_id=arguments.get("verdictId", ""), step_ids=arguments.get("stepIds"))
        from .proofs_trajectory_judge import validate_receipt
        validate_receipt(result)
        return result
    except Exception as exc:  # A judgement must never escape into run control.
        reason = str(exc)[:300] or type(exc).__name__
        return {"ok": False, "status": "unavailable", "unavailableReason": reason,
                "message": "judge unavailable: " + reason}


def attach(registry, spec_type):
    from .intent_loop_tools import attach as attach_intent_loop_tools
    attach_intent_loop_tools(registry, spec_type)
    for name, schema in SCHEMAS.items():
        # Observes the run; the ledger is a receipt, not a workspace mutation or
        # an action that requires an observed CL goal, approval, or owner input.
        spec = spec_type(name=name, description=DESCRIPTIONS[name], category="judge",
                         capabilities=(name,), mutability_class="read", input_schema=schema)
        registry._specs[name] = spec
        registry._handlers[name] = lambda arguments, name=name: call(name, arguments)
