"""Keep the authored red-team CL manual aligned with its native tool schemas."""
from __future__ import annotations

import json
from pathlib import Path

from grant_agent.cl.manuals import cl_to_manual, manual_to_cl
from grant_agent.manual_contracts import validate_structure
from grant_agent.neyvia_redteam import DEFINITIONS


ROOT = Path(__file__).resolve().parents[1]
READS = {"redteam.prompt", "redteam.coverage", "redteam.variant", "redteam.status", "redteam.compare"}
MUTATIONS = {
    "redteam.variants": "Generate prompt variants",
    "redteam.start": "Start a red-team campaign",
    "redteam.stop": "Stop a campaign",
    "redteam.resume": "Resume a campaign",
}


def document():
    actions, schemas = {}, {}
    for short, description, props, required in DEFINITIONS:
        tool = "neyvia." + short
        schemas[tool] = {"type": "object", "properties": props, "required": required}
        actions[short.rsplit(".", 1)[-1]] = {
            "tool": tool, "schema": tool, "effect": MUTATIONS.get(short, "Read " + description),
            "pre": "Selected Neyvia workspace and the existing caller grant",
            "returns": ({"type": "object"} if short in READS else {"type": "object", "properties": {"id": {"type": "string", "minLength": 1}}}), "reversible": short in READS,
        }
    checks = {
        "variant-observed": {"tool": "neyvia.redteam.variant", "args": {"id": {"$result": "receipt.id"}},
                             "expect": {"op": "eq", "path": ["exists"], "value": True}},
        "campaign-observed": {"tool": "neyvia.redteam.status", "args": {"id": {"$result": "receipt.id"}},
                              "expect": {"op": "eq", "path": ["exists"], "value": True}},
        "stop-observed": {"tool": "neyvia.redteam.status", "args": {"id": {"$input": "id"}},
                          "expect": {"op": "eq", "path": ["stopRequested"], "value": True}},
        "resume-observed": {"tool": "neyvia.redteam.status", "args": {"id": {"$input": "id"}},
                            "expect": {"op": "eq", "path": ["stopRequested"], "value": False}},
    }
    procedures = {}
    for short, check in (("variants", "variant-observed"), ("start", "campaign-observed"),
                         ("stop", "stop-observed"), ("resume", "resume-observed")):
        tool = "neyvia.redteam." + short
        procedures[short] = {
            "goal": MUTATIONS["redteam." + short] + " and read its saved receipt",
            "inputs": schemas[tool],
            "steps": [{"action": short, "args": {key: {"$input": key} for key in schemas[tool]["required"]},
                       "check": check, "save": "receipt"}],
        }
    chapter = {"title": "Native red-team prompt and campaign operations", "state": {}, "actions": actions,
               "checks": checks, "procedures": procedures, "judge": {}, "pitfalls": [], "frontier": [],
               "guidance": []}
    return {"schema": "neyvia.manual.v1", "id": "redteam", "kind": "environment", "schemas": schemas,
            "chapters": {"overview": chapter}}


def main():
    data = document()
    validate_structure(data)
    metadata = {tool: {"mutability_class": "read" if tool.removeprefix("neyvia.") in READS else "artifact_write"}
                for tool in data["schemas"]}
    source = manual_to_cl(data, tool_metadata=metadata)
    if cl_to_manual(source) != data:
        raise ValueError("Red-team CL manual did not round-trip")
    (ROOT / "manuals/cl/redteam.cl").write_text(source, encoding="utf-8", newline="\n")
    (ROOT / "manuals/redteam.manual.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                                                      encoding="utf-8")
    print("Generated redteam CL manual and matching artifact")


if __name__ == "__main__":
    main()
