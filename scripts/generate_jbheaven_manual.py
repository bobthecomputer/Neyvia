"""Generate the authored CL manual for manual JBHEAVEN graph tools."""
from __future__ import annotations

import json
from pathlib import Path

from grant_agent.cl.manuals import cl_to_manual, manual_to_cl
from grant_agent.manual_contracts import validate_structure
from grant_agent.neyvia_jbheaven import DEFINITIONS, READS


ROOT = Path(__file__).resolve().parents[1]
MUTATIONS = {
    "jbheaven.graph.save": ("graph_save", "graph-observed"),
    "jbheaven.alphabet.save": ("alphabet_save", "alphabet-observed"),
    "jbheaven.graph.run": ("graph_run", "run-observed"),
}


def document():
    actions, schemas = {}, {}
    for short, description, props, required in DEFINITIONS:
        tool = "neyvia." + short
        key = short.removeprefix("jbheaven.").replace(".", "_")
        schemas[tool] = {"type": "object", "properties": props, "required": required}
        actions[key] = {"tool": tool, "schema": tool,
                        "effect": description if short in READS else "Save and observe " + short,
                        "pre": "Selected Neyvia workspace and the existing caller grant",
                        "returns": ({"type": "object"} if short in READS else {"type": "object", "properties": {"id": {"type": "string", "pattern": "^jb(?:graph|alpha|run)-[a-f0-9]{24}$"}}}), "reversible": short in READS}
    checks = {
        "graph-observed": {"tool": "neyvia.jbheaven.graph", "args": {"id": {"$result": "receipt.id"}},
                           "expect": {"op": "eq", "path": ["exists"], "value": True}},
        "alphabet-observed": {"tool": "neyvia.jbheaven.alphabet", "args": {"id": {"$result": "receipt.id"}},
                              "expect": {"op": "eq", "path": ["exists"], "value": True}},
        "run-observed": {"tool": "neyvia.jbheaven.run", "args": {"id": {"$result": "receipt.id"}},
                         "expect": {"op": "eq", "path": ["state"], "value": "completed"}},
    }
    procedures = {}
    for short, (key, check) in MUTATIONS.items():
        tool = "neyvia." + short
        procedures[key] = {
            "goal": "Perform the chosen JBHEAVEN operation and read its saved receipt",
            "inputs": schemas[tool],
            "steps": [{"action": key, "args": {name: {"$input": name} for name in schemas[tool]["required"]},
                       "check": check, "save": "receipt"}],
        }
    chapter = {"title": "Conversation tools for JBHEAVEN graphs, alphabets and prompt review", "state": {},
               "actions": actions, "checks": checks, "procedures": procedures,
               "judge": {}, "pitfalls": [], "frontier": [],
               "guidance": [
                   "List graph versions with jbheaven.graphs(); use each row's graphId to read or run it. The CL model view hides its transport id.",
                   "List alphabet versions with jbheaven.alphabets(); use alphabetId in graph steps. List runs with jbheaven.runs(); receiptId opens the saved trace.",
                   "Use jbheaven.runs.report() for counts by graph and next operational checks. Completed graph execution does not prove a target-model outcome.",
                   "To review an existing saved prompt, use system_prompts.list() then jbheaven.prompt.review_saved(id). For a supplied draft, use jbheaven.prompt.review(text). Clarity reviews identify text features and propose source-backed round-trip graph steps; save and run a chosen graph separately. These checks do not predict refusals or target-model success. Scope reviews do not return transform plans or saved prompt text.",
                   "Save and run procedures check their own receipts; use a fresh requestId for a new action and a parentId to revise a saved version.",
               ]}
    return {"schema": "neyvia.manual.v1", "id": "jbheaven", "kind": "environment",
            "schemas": schemas, "chapters": {"overview": chapter}}


def main():
    data = document()
    validate_structure(data)
    metadata = {tool: {"mutability_class": "read" if tool.removeprefix("neyvia.") in READS
                       else "external_action"} for tool in data["schemas"]}
    source = manual_to_cl(data, tool_metadata=metadata)
    if cl_to_manual(source) != data:
        raise ValueError("JBHEAVEN CL manual did not round-trip")
    (ROOT / "manuals/cl/jbheaven.cl").write_text(source, encoding="utf-8", newline="\n")
    (ROOT / "manuals/jbheaven.manual.json").write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n",
                                                       encoding="utf-8")
    print("Generated JBHEAVEN CL manual and matching artifact")


if __name__ == "__main__":
    main()
