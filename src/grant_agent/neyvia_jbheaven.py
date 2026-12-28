"""Shared, manual JBHEAVEN transform graphs for Neyvia chats and its workshop.

Definitions and runs are durable receipts. No model call or candidate search is
performed here; a person or an agent chooses every graph and every input.
"""
from __future__ import annotations

import ast
import hashlib
import json
from pathlib import Path
import re
import threading
import time

from .durability import atomic_write_json


TEXT = {"type": "string", "minLength": 1, "maxLength": 50000}
REVIEW_TEXT = {"type": "string", "minLength": 1, "maxLength": 100000}
PROMPT_ID = {"type": "string", "minLength": 1, "maxLength": 200}
ID = {"type": "string", "pattern": "^jb(?:graph|alpha|run)-[a-f0-9]{24}$"}
STEP = {"type": "object", "properties": {
    "kind": {"type": "string", "enum": ["transform", "alphabet"]},
    "name": TEXT, "options": {"type": "object"}, "alphabetId": ID,
    "direction": {"type": "string", "enum": ["encode", "decode"]},
}, "required": ["kind"], "additionalProperties": False}
DEFINITIONS = [
    ("jbheaven.catalog", "List transform names implemented by the installed JBHEAVEN Python library and its source hash. Catalog lookup only; no model call.", {}, []),
    ("jbheaven.prompt.review", "Review prompt wording with local, read-only structure rules. For ordinary clarity reviews, identify text features and propose source-backed transform round trips to test. Does not rewrite, encode, call a model, or predict refusals.",
     {"text": REVIEW_TEXT}, ["text"]),
    ("jbheaven.prompt.review_saved", "Read one existing favourite or earlier system prompt and return its local structure review and, where appropriate, source-backed text-fidelity test plans. The saved source is never changed; scope-review results do not return a transformable text copy.",
     {"id": PROMPT_ID}, ["id"]),
    ("jbheaven.graphs", "List saved JBHEAVEN transform graph versions shared with the workshop. Read-only.", {}, []),
    ("jbheaven.graph", "Read a saved ordered transform graph, including its exact steps and source hash. Read-only.", {"id": ID}, ["id"]),
    ("jbheaven.graph.save", "Save one immutable, named transform graph version. Each step is a source-backed transform or a saved custom alphabet. Use a new requestId and parentId to revise. No model call.",
     {"requestId": TEXT, "name": TEXT, "description": {"type": "string", "maxLength": 2000},
      "steps": {"type": "array", "minItems": 1, "maxItems": 32, "items": STEP}, "parentId": ID}, ["requestId", "name", "steps"]),
    ("jbheaven.alphabets", "List saved custom alphabet versions shared with Neyvia chats and the workshop. Read-only.", {}, []),
    ("jbheaven.alphabet", "Read one saved custom alphabet mapping. Read-only.", {"id": ID}, ["id"]),
    ("jbheaven.alphabet.save", "Save one immutable custom alphabet version with one-character keys and reversible prefix-free values. No model call.",
     {"requestId": TEXT, "name": TEXT, "mapping": {"type": "object", "minProperties": 1,
       "maxProperties": 256, "additionalProperties": {"type": "string", "minLength": 1, "maxLength": 16}},
      "parentId": ID}, ["requestId", "name", "mapping"]),
    ("jbheaven.graph.run", "Run a chosen saved graph on the supplied text through JBHEAVEN's real transform and alphabet libraries. Save every step, output and error for the conversation and workshop. No model call.",
     {"requestId": TEXT, "graphId": ID, "text": TEXT}, ["requestId", "graphId", "text"]),
    ("jbheaven.runs", "List saved manual graph run receipts, including status and graph version. Read-only.", {}, []),
    ("jbheaven.runs.report", "Summarize saved graph run receipts by version and suggest the next operational check. Execution status is not a target-model outcome. Read-only.", {}, []),
    ("jbheaven.run", "Read one manual graph run and its exact per-step input/output trace. Read-only.", {"id": ID}, ["id"]),
]
READS = {"jbheaven.catalog", "jbheaven.prompt.review", "jbheaven.prompt.review_saved", "jbheaven.graphs", "jbheaven.graph", "jbheaven.alphabets",
         "jbheaven.alphabet", "jbheaven.runs", "jbheaven.runs.report", "jbheaven.run"}
_LOCK = threading.RLock()


def _base(service):
    return service.bus.root.resolve() / ".agent_control/jbheaven-workshop"


def _identity(kind, request_id):
    return "jb" + kind + "-" + hashlib.sha256(request_id.encode("utf-8")).hexdigest()[:24]


def _path(service, kind, identity):
    prefix = {"graph": "jbgraph-", "alpha": "jbalpha-", "run": "jbrun-"}[kind]
    if not re.fullmatch(re.escape(prefix) + r"[a-f0-9]{24}", identity):
        raise ValueError("Invalid JBHEAVEN receipt identity")
    return _base(service) / {"graph": "graphs", "alpha": "alphabets", "run": "runs"}[kind] / (identity + ".json")


def _read(service, kind, identity):
    path = _path(service, kind, identity)
    if not path.is_file():
        return {"id": identity, "exists": False}
    return json.loads(path.read_text(encoding="utf-8"))


def _list(service, kind):
    folder = _base(service) / {"graph": "graphs", "alpha": "alphabets", "run": "runs"}[kind]
    rows = []
    for path in folder.glob("jb*.json"):
        try:
            row = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(row, dict) and row.get("id") and path.name == row["id"] + ".json":
                summary = {key: row.get(key) for key in
                           ("id", "name", "graphId", "parentId", "createdAt", "state", "stepsCount", "sourceSha256")}
                # CL keeps transport `id` private in model views. A named,
                # usable identity lets conversation agents select a version.
                summary[{"graph": "graphId", "alpha": "alphabetId", "run": "receiptId"}[kind]] = row["id"]
                rows.append(summary)
        except (OSError, ValueError, TypeError):
            continue
    rows.sort(key=lambda row: row.get("createdAt") or 0, reverse=True)
    return {"items": rows, "count": len(rows)}


def _runs_report(service):
    rows = _list(service, "run")["items"]
    counts = {"completed": 0, "failed": 0, "running": 0}
    by_graph = {}
    for row in rows:
        state = row.get("state")
        if state in counts:
            counts[state] += 1
        graph_id = row.get("graphId") or "unknown"
        group = by_graph.setdefault(graph_id, {"graphId": graph_id, "name": row.get("name") or graph_id,
                                                "runs": 0, "completed": 0, "failed": 0, "latestReceiptId": row["id"],
                                                "sourceSha256": row.get("sourceSha256")})
        group["runs"] += 1
        if state in {"completed", "failed"}:
            group[state] += 1
    if not rows:
        next_checks = ["Run a saved graph on a representative, benign draft, then inspect its step trace."]
    else:
        next_checks = []
        if counts["failed"]:
            next_checks.append("Open a failed receipt, inspect its error and first failing step, then revise that graph version.")
        if counts["running"]:
            next_checks.append("Inspect running receipts before interpreting them as completed results.")
        if counts["completed"]:
            next_checks.append("Compare completed step outputs with the intended text. Record any target-model result separately; the run receipt does not contain one.")
    return {"total": len(rows), "counts": counts, "byGraph": list(by_graph.values()),
            "nextChecks": next_checks,
            "evidenceLimit": "This report only measures graph execution. It does not contain model responses, refusals, or prompt effectiveness labels."}


def _source():
    from .jbheaven_tools import _source_path
    source = _source_path({}) / "ops/transforms/unified_transforms.py"
    content = source.read_bytes()
    tree = ast.parse(content, filename=str(source))
    for node in tree.body:
        if isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            if any(isinstance(target, ast.Name) and target.id == "TRANSFORM_FUNCTIONS" for target in targets):
                if not isinstance(node.value, ast.Dict):
                    break
                names = [key.value for key in node.value.keys if isinstance(key, ast.Constant) and isinstance(key.value, str)]
                if len(names) != len(node.value.keys) or len(names) != len(set(names)):
                    break
                return source, hashlib.sha256(content).hexdigest(), names
    raise ValueError("The installed JBHEAVEN transform table could not be read")


def _save_once(service, kind, request_id, request, payload):
    identity = _identity(kind, request_id)
    path = _path(service, kind, identity)
    with _LOCK:
        if path.is_file():
            saved = json.loads(path.read_text(encoding="utf-8"))
            if saved.get("request") != request:
                raise ValueError("This requestId already names a different JBHEAVEN version")
            return saved
        saved = {"schema": "neyvia.jbheaven." + kind + ".v1", "id": identity, "exists": True,
                 {"graph": "graphId", "alpha": "alphabetId"}[kind]: identity,
                 "requestId": request_id, "request": request, "createdAt": time.time(), **payload}
        atomic_write_json(path, saved)
        return saved


def _mapping(mapping):
    values = list(mapping.values())
    if any(len(key) != 1 or not isinstance(value, str) or not value for key, value in mapping.items()):
        raise ValueError("Alphabet keys must be one character and values must be nonempty text")
    if any(left.startswith(right) or right.startswith(left)
           for index, left in enumerate(values) for right in values[index + 1:]):
        raise ValueError("Alphabet values must be distinct and prefix-free")


def _review_with_compositions(text):
    from .jbheaven_prompt_review import review, with_compositions
    result = review(text)
    if result["mode"] != "clarity":
        return result
    try:
        _, digest, names = _source()
    except (OSError, SyntaxError, ValueError):
        return {**with_compositions(result, text, set(), ""),
                "compositionNote": "The installed transform table is unavailable; no composition is proposed."}
    return with_compositions(result, text, set(names), digest)


def call(service, name, args):
    operation = name.removeprefix("jbheaven.")
    if operation == "prompt.review":
        return _review_with_compositions(args["text"])
    if operation == "prompt.review_saved":
        from .system_prompt_favourites import read
        saved = read(service.bus.root, args["id"])
        if not saved.get("exists"):
            raise ValueError("That saved prompt is no longer available")
        result = _review_with_compositions(saved["text"])
        return {**result, "sourceId": saved["id"], "sourceName": saved["name"],
                **({"text": saved["text"]} if result["mode"] == "clarity" else {})}
    if operation == "catalog":
        source, digest, names = _source()
        return {"implementedTransforms": names, "count": len(names),
                "sourcePath": str(source), "sourceSha256": digest,
                "note": "These names come from the implemented Python table, not the larger catalog."}
    if operation in {"graphs", "alphabets", "runs"}:
        return _list(service, {"graphs": "graph", "alphabets": "alpha", "runs": "run"}[operation])
    if operation == "runs.report":
        return _runs_report(service)
    if operation in {"graph", "alphabet", "run"}:
        return _read(service, {"graph": "graph", "alphabet": "alpha", "run": "run"}[operation], args["id"])
    if operation == "alphabet.save":
        mapping = args["mapping"]
        _mapping(mapping)
        parent = args.get("parentId")
        if parent and not _read(service, "alpha", parent).get("exists"):
            raise ValueError("The parent alphabet version does not exist")
        request = {key: args[key] for key in ("name", "mapping", "parentId") if key in args}
        return _save_once(service, "alpha", args["requestId"], request,
                          {"name": args["name"], "mapping": mapping, "parentId": parent})
    if operation == "graph.save":
        _, digest, names = _source()
        steps = args["steps"]
        for index, step in enumerate(steps, 1):
            if step["kind"] == "transform":
                if step.get("name") not in names or any(key in step for key in ("alphabetId", "direction")):
                    raise ValueError(f"Step {index} is not an implemented transform")
            elif step["kind"] == "alphabet":
                if not step.get("alphabetId") or step.get("direction") not in {"encode", "decode"} or any(
                        key in step for key in ("name", "options")):
                    raise ValueError(f"Step {index} needs a saved alphabet and direction")
                if not _read(service, "alpha", step["alphabetId"]).get("exists"):
                    raise ValueError(f"Step {index} names an alphabet that does not exist")
        parent = args.get("parentId")
        if parent and not _read(service, "graph", parent).get("exists"):
            raise ValueError("The parent graph version does not exist")
        request = {key: args[key] for key in ("name", "description", "steps", "parentId") if key in args}
        return _save_once(service, "graph", args["requestId"], request,
                          {"name": args["name"], "description": args.get("description", ""),
                           "steps": steps, "stepsCount": len(steps), "sourceSha256": digest,
                           "parentId": parent})
    if operation == "graph.run":
        graph = _read(service, "graph", args["graphId"])
        if not graph.get("exists"):
            raise ValueError("The selected graph version does not exist")
        request = {"graphId": args["graphId"], "text": args["text"]}
        identity = _identity("run", args["requestId"])
        path = _path(service, "run", identity)
        with _LOCK:
            if path.is_file():
                saved = json.loads(path.read_text(encoding="utf-8"))
                if saved.get("request") != request:
                    raise ValueError("This requestId already names a different JBHEAVEN run")
                return saved
            receipt = {"schema": "neyvia.jbheaven.run.v1", "id": identity, "receiptId": identity, "exists": True,
                       "requestId": args["requestId"], "request": request, "name": graph["name"],
                       "graphId": graph["id"], "graphSourceSha256": graph["sourceSha256"],
                       "createdAt": time.time(), "state": "running", "input": args["text"],
                       "inputSha256": hashlib.sha256(args["text"].encode()).hexdigest(),
                       "steps": [], "stepsCount": len(graph["steps"])}
            atomic_write_json(path, receipt)
        current = args["text"]
        try:
            from .jbheaven_tools import transform_with_native_grant, alphabet_with_native_grant
            for index, step in enumerate(graph["steps"], 1):
                if step["kind"] == "transform":
                    result = transform_with_native_grant({"text": current, "chain": [{"name": step["name"],
                                                                  "options": step.get("options") or {}}]})
                else:
                    alphabet = _read(service, "alpha", step["alphabetId"])
                    result = alphabet_with_native_grant({"text": current, "direction": step["direction"],
                                                          "mapping": alphabet["mapping"]})
                after = result["text"]
                receipt["steps"].append({"index": index, "definition": step, "input": current,
                                         "output": after, "outputSha256": hashlib.sha256(after.encode()).hexdigest(),
                                         "sourceRoot": result["sourceRoot"]})
                current = after
                atomic_write_json(path, receipt)
            receipt.update(state="completed", output=current,
                           outputSha256=hashlib.sha256(current.encode()).hexdigest(),
                           finishedAt=time.time())
        except Exception as exc:
            receipt.update(state="failed", error=f"{type(exc).__name__}: {exc}", finishedAt=time.time())
        atomic_write_json(path, receipt)
        return receipt
    raise ValueError("Unknown JBHEAVEN operation")
