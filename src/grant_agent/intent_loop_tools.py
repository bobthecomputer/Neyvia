"""Shared native/MCP tools for the version and pause loop on every agent route."""
from __future__ import annotations

from . import best_so_far as versions
from . import pause_step

RUN = {"type": "string", "minLength": 1}
SCHEMAS = {
    "neyvia.best_so_far.record": {"runId": RUN, "artifactPaths": {"type": "array", "items": {"type": "string"}},
        "findings": {"type": "array", "items": {"type": "object"}}, "note": {"type": "string"},
        "brief": {"type": "object"}, "sessionId": {"type": "string"},
        "roundBudget": {"type": "integer", "minimum": 1}, "timeBudget": {"type": "number", "exclusiveMinimum": 0}},
    "neyvia.best_so_far.compare": {"runId": RUN, "versionId": RUN},
    "neyvia.best_so_far.history": {"runId": RUN},
    "neyvia.best_so_far.deliver": {"runId": RUN},
    "neyvia.pause": {"runId": RUN, "reply": {"type": "string"}},
    "neyvia.best_so_far.replay": {},
}
DESCRIPTIONS = {
    "neyvia.best_so_far.record": "Keep an immutable version before the next round. Supply observed broken/unusual findings and explicit passed=true brief checks. Facts compare before taste; preserve the returned pause keepList in the next round.",
    "neyvia.best_so_far.compare": "Compare observed failures and passed checks. Extra findings alone do not count against a version. Ties keep the newest.",
    "neyvia.best_so_far.history": "Read the saved versions and which one checked best. A chat always keeps the latest files.",
    "neyvia.best_so_far.deliver": "Return the recommended copy, saved paths and stop reason. When an earlier copy wins, also show the latest paths and let the person choose. Leave working files untouched.",
    "neyvia.pause": "Step back on new-version evidence, plateau, half budget or increased broken findings. Returns a fresh factual verdict, keepList and a chat card. Pass a card reply to apply the person's choice.",
    "neyvia.best_so_far.replay": "Measure wasted rounds and regressed deliveries from runtime versions, turn-loop receipts and the trajectory judge ledger; unmeasurable legacy records are reported explicitly.",
}


def call(name, args):
    run_id = args.get("runId")
    if name.endswith(".record"):
        versions.configure(run_id, brief=args.get("brief"), session_id=args.get("sessionId"),
                           round_budget=args.get("roundBudget"), time_budget=args.get("timeBudget"))
        from .version_loop import VersionLoop
        loop = VersionLoop(run_id, brief=versions.run_state(run_id)["brief"],
                           rounds=versions.run_state(run_id)["roundBudget"], seconds=versions.run_state(run_id)["timeBudget"])
        version_id = loop.record({}, paths=args.get("artifactPaths") or [], findings=args.get("findings") or [], note=args.get("note", ""))
        return {"version": version_id, "best": versions.best(run_id), "pause": loop.last_pause,
                "nextInstructions": loop.continuation(), "stop": loop.stopped(), "cards": loop.cards}
    if name.endswith(".compare"):
        return versions.compare(run_id, args["versionId"])
    if name.endswith(".history"):
        return {"runId": run_id, "history": versions.history(run_id), "best": versions.best(run_id), "stop": versions.stop_rule(run_id),
                "contracts": versions.contracts(run_id)}
    if name.endswith(".deliver"):
        result = versions.deliver(run_id)
        if result.get("latestVersion"):
            result["latestArtifacts"] = versions.version(run_id, result["latestVersion"])["artifacts"]
        return {**result, "artifacts": versions.version(run_id, result["version"])["artifacts"] if result["version"] else []}
    if name == "neyvia.pause":
        verdict = pause_step.reply(run_id, args["reply"]) if args.get("reply") else pause_step.pause(run_id)
        if verdict is None:
            saved = versions.run_state(run_id)["pauses"]
            verdict = {k: saved[-1][k] for k in ("answer", "keepList", "improve", "why", "trigger")} if saved else None
        rows = versions.history(run_id)
        return {"verdict": verdict, "nextInstructions": pause_step.instructions(verdict),
                "card": pause_step.pause_card(verdict, rows[-1]["version"]) if verdict and rows else None}
    if name.endswith(".replay"):
        from .intent_replay import replay
        return replay()
    raise ValueError("Unknown intent loop tool")


def attach(registry, spec_type):
    for name, properties in SCHEMAS.items():
        required = [] if name.endswith(".replay") else ["runId"]
        if name.endswith(".compare"):
            required.append("versionId")
        schema = {"type": "object", "additionalProperties": False, "properties": properties, "required": required}
        # Like the trajectory judge, reflection and selection only append
        # internal receipts; read-only agents may use them without editing work.
        mutation = name.endswith(".record")
        registry._specs[name] = spec_type(name=name, description=DESCRIPTIONS[name], category="judge",
            capabilities=(name,), mutability_class="artifact_write" if mutation else "read", input_schema=schema)
        registry._handlers[name] = lambda args, name=name: call(name, args)
