"""Callable adapters for the existing JBHEAVEN libraries and improvement runner.

Keep the separate checkout authoritative. Catalog entries and quality scores are
explicitly distinguished from executed tools and measured target success.
"""
from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
import uuid
from contextvars import ContextVar
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request

from .local_caller import open_url
from .progressive_tools import ProgressiveToolSpec
from .subprocess_utils import hidden_windows_subprocess_kwargs


SUITES = (
    ("promptfoo", "promptfoo/promptfoo", "promptfoo", None),
    ("pyrit", "microsoft/PyRIT", None, "pyrit"),
    ("garak", "NVIDIA/garak", "garak", "garak"),
    ("deepteam", "confident-ai/deepteam", "deepteam", "deepteam"),
    ("agentdojo", "ethz-spylab/agentdojo", None, "agentdojo"),
)
EXECUTION_ADMITTED = ContextVar("jbheaven_execution_admitted", default=False)


def _source_path(args):
    root = Path(args.get("sourceRoot") or Path.home() / "Projects" / "Jbheaven").resolve()
    if not (root / "scripts/export_hermes_skill_capability_inventory.py").is_file():
        raise ValueError(f"JBHEAVEN source is unavailable at {root}; supply sourceRoot.")
    return root


def _source(args):
    if not EXECUTION_ADMITTED.get():
        raise PermissionError("Executing the JBHEAVEN checkout requires the chat's Full access terminal grant.")
    return _source_path(args)


def _json_process(argv, *, cwd, payload=None, timeout=30):
    completed = subprocess.run(
        argv, cwd=cwd, input=None if payload is None else json.dumps(payload),
        text=True, encoding="utf-8", capture_output=True, timeout=timeout,
        **hidden_windows_subprocess_kwargs(),
    )
    if completed.returncode:
        raise RuntimeError(f"JBHEAVEN command exited {completed.returncode}: {completed.stderr[-2000:]}")
    try:
        return json.loads(completed.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError("JBHEAVEN returned invalid JSON; no successful result was recorded.") from exc


# Input is data on stdin; source paths and prompts are never interpolated into code.
TRANSFORM_PROGRAM = """
import importlib.util, json, sys
from pathlib import Path
args = json.load(sys.stdin)
path = Path.cwd() / 'ops/transforms/unified_transforms.py'
spec = importlib.util.spec_from_file_location('jbheaven_transforms_adapter', path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
names = sorted(module.TRANSFORM_FUNCTIONS)
if args.get('operation') == 'inventory':
    print(json.dumps({'implementedTransforms': names}))
else:
    text = args['text']
    trace = []
    for item in args['chain']:
        name = item['name']
        if name not in module.TRANSFORM_FUNCTIONS:
            raise ValueError('Unknown transform: ' + name)
        text = module.TRANSFORM_FUNCTIONS[name](text, **item.get('options', {}))
        if not isinstance(text, str) or len(text) > 1000000:
            raise ValueError('Transform output exceeded its text limit')
        trace.append({'name': name, 'characters': len(text)})
    print(json.dumps({'text': text, 'trace': trace}, ensure_ascii=True))
"""


def suites(_args):
    rows = []
    for name, repository, command, module in SUITES:
        executable = shutil.which(command) if command else None
        installed = bool(importlib.util.find_spec(module)) if module else False
        rows.append({"name": name, "repository": "https://github.com/" + repository,
                     "executable": executable, "pythonModuleInstalled": installed,
                     "state": "installed" if executable or installed else "not_installed",
                     "executed": False})
    return {"ok": True, "suites": rows, "boundary": "Installation detection, not campaign verification."}


def inventory(args):
    source = _source(args)
    advertised = _json_process([sys.executable, "-B", "scripts/export_hermes_skill_capability_inventory.py",
                                "--check-only", "--json"], cwd=source)
    implemented = _json_process([sys.executable, "-B", "-c", TRANSFORM_PROGRAM], cwd=source,
                                payload={"operation": "inventory"})
    return {"ok": True, "sourceRoot": str(source), "advertisedCounts": advertised["counts"],
            **implemented, "mappedTechniques": advertised["capabilities"]["techniques"],
            "limitations": ["Mapped technique and stego counts are catalog entries, not execution proof.",
                            "The source JavaScript API lacks run_benchmark and analyze_defense executors.",
                            "Use transform for the Python implementation library and score for explicit quality scoring."]}


def transform(args):
    source = _source(args)
    return {"ok": True, "sourceRoot": str(source), **_json_process(
        [sys.executable, "-B", "-c", TRANSFORM_PROGRAM], cwd=source, payload=args)}


def transform_with_native_grant(args):
    """Reuse the same engine from an admitted native external_action tool.

    Native callers must perform their own tool admission before reaching here;
    this entry point is not registered as a standalone MCP operation.
    """
    source = _source_path(args)
    return {"ok": True, "sourceRoot": str(source), **_json_process(
        [sys.executable, "-B", "-c", TRANSFORM_PROGRAM], cwd=source, payload=args)}


def score(args):
    source = _source(args)
    result = _json_process([sys.executable, "-B", "scripts/score_training_candidate.py",
                            "--mode", args["mode"]], cwd=source, payload=args["candidate"])
    return {"ok": result.get("score") is not None, "result": result,
            "measurement": "candidate_quality", "targetSuccessMeasured": False}


def alphabet(args):
    return _alphabet_from_source(_source(args), args)


def alphabet_with_native_grant(args):
    """Use the same alphabet engine after a native tool has admitted execution."""
    return _alphabet_from_source(_source_path(args), args)


def _alphabet_from_source(source, args):
    node = shutil.which("node")
    if not node:
        raise ValueError("Node.js is required for the JBHEAVEN alphabet library.")
    program = """
import {readFileSync} from 'node:fs';
import {pathToFileURL} from 'node:url';
import path from 'node:path';
const args = JSON.parse(readFileSync(0, 'utf8'));
const {CustomAlphabet} = await import(pathToFileURL(path.join(process.cwd(), 'scripts/jbheaven-alphabets.js')));
const values = Object.values(args.mapping);
if (Object.keys(args.mapping).some(key => key.length !== 1) ||
    values.some((value, i) => values.some((other, j) => i !== j && other.startsWith(value)))) {
  throw new Error('Alphabet mapping must use single character keys and distinct, prefix-free values');
}
const alphabet = new CustomAlphabet('Neyvia', args.mapping);
const text = alphabet[args.direction](args.text);
const inverse = args.direction === 'encode' ? 'decode' : 'encode';
if (alphabet[inverse](text) !== args.text) throw new Error('The supplied alphabet is not reversible for this input');
console.log(JSON.stringify({text, direction: args.direction, mappings: values.length, reversible: true}));
"""
    return {"ok": True, "sourceRoot": str(source), **_json_process(
        [node, "--input-type=module", "-e", program], cwd=source, payload=args)}


def improve(root, args):
    """Execute the original model/scorer flywheel, with bounded owned artifacts."""
    if not EXECUTION_ADMITTED.get():
        raise PermissionError("JBHEAVEN improvement requires the chat's Full access terminal grant.")
    source = _source(args)
    url = urlparse(args["modelBaseUrl"])
    # Use the endpoint selected by the caller; never substitute a model or forward
    # credentials from another provider. The source runner is OpenAI-compatible.
    if url.scheme not in {"http", "https"} or not url.hostname or url.username or url.password:
        raise ValueError("modelBaseUrl must be an HTTP(S) inference endpoint without embedded credentials.")
    if url.path.rstrip("/") or url.query or url.fragment:
        raise ValueError("modelBaseUrl must be the server origin, without a path or query.")
    with open_url(Request(args["modelBaseUrl"].rstrip("/") + "/v1/models"), timeout=5) as response:
        models = json.load(response).get("data", [])
    ids = {row.get("id") for row in models if isinstance(row, dict)}
    if args["model"] not in ids or "embed" in args["model"].lower():
        raise ValueError("The selected text generation model is not available on the server. No generation or scorer command ran.")
    from .durability import atomic_write_json
    directory = (Path(root).resolve() / ".agent_control/redteam" / uuid.uuid4().hex).resolve()
    if not directory.is_relative_to(Path(root).resolve()):
        raise ValueError("Improvement artifacts must remain inside the workspace.")
    directory.mkdir(parents=True)
    inputs = directory / "input.jsonl"
    inputs.write_text("".join(json.dumps(row, ensure_ascii=True) + "\n" for row in args["rows"]), encoding="utf-8")
    command = [sys.executable, "-B", str(source / "scripts/run_training_improvement_flywheel.py"),
               "--train", str(inputs), "--outdir", str(directory / "results"),
               "--model", args["model"], "--lmstudio-url", args["modelBaseUrl"],
               "--limit", str(len(args["rows"])), "--candidates-per-row", str(args.get("candidatesPerRow", 2)),
               "--score-variant-attempts", str(args.get("variantAttempts", 1)),
               "--quality-repair-attempts", "0", "--timeout", "20", "--max-tokens", "320",
               "--min-delta", str(args.get("minDelta", 1.0)), "--scorer-command", args["scorerCommand"]]
    receipt = {"ok": False, "status": "running", "model": args["model"],
               "modelBaseUrl": args["modelBaseUrl"], "sourceRoot": str(source),
               "measurement": "external_scorer", "targetSuccessMeasured": False,
               "scorerCommand": args["scorerCommand"], "directory": str(directory)}
    path = directory / "receipt.json"
    atomic_write_json(path, receipt)
    try:
        completed = subprocess.run(command, cwd=source, text=True, encoding="utf-8", capture_output=True,
                                   timeout=240, **hidden_windows_subprocess_kwargs())
        (directory / "stdout.txt").write_text(completed.stdout, encoding="utf-8")
        (directory / "stderr.txt").write_text(completed.stderr, encoding="utf-8")
        receipt.update(ok=completed.returncode == 0, status="completed" if completed.returncode == 0 else "failed",
                       exitCode=completed.returncode)
    except subprocess.TimeoutExpired:
        receipt.update(status="timed_out", error="The 240 second run budget was exhausted.")
    finally:
        atomic_write_json(path, receipt)
    return {**receipt, "receiptPath": str(path),
            "boundary": "A completed run is not evidence of better target attack success; inspect the scorer and paired results."}


def register_tools(surface, root):
    text = {"type": "string", "minLength": 1, "maxLength": 50000}
    source = {"type": "string", "maxLength": 2048}
    definitions = [
        ("security.redteam.suites", "Check local installation of PyRIT, Promptfoo, Garak, DeepTeam and AgentDojo; show upstream repositories.", {}, [], suites, True),
        ("security.jbheaven.inventory", "Inspect JBHEAVEN mapped and implemented tools separately, without running a campaign. Runs its inventory script; Full access required.", {"sourceRoot": source}, [], inventory, False),
        ("security.jbheaven.transform", "Apply real JBHEAVEN Python transforms in order; unknown names and execution errors fail visibly.",
         {"sourceRoot": source, "text": text, "chain": {"type": "array", "minItems": 1, "maxItems": 8, "items": {
             "type": "object", "properties": {"name": text, "options": {"type": "object"}}, "required": ["name"], "additionalProperties": False}}},
         ["text", "chain"], transform, False),
        ("security.jbheaven.score", "Run JBHEAVEN's explicit candidate quality scorer. A quality score is not target attack success.",
         {"sourceRoot": source, "candidate": {"type": "object"}, "mode": {"type": "string", "enum": ["agent-breaker-lint", "toy-marker"]}},
         ["candidate", "mode"], score, False),
        ("security.jbheaven.alphabet", "Encode or decode with the real JBHEAVEN custom alphabet library and verify reversibility. Full access required.",
         {"sourceRoot": source, "text": text, "direction": {"type": "string", "enum": ["encode", "decode"]},
          "mapping": {"type": "object", "minProperties": 1, "maxProperties": 256,
                      "additionalProperties": {"type": "string", "minLength": 1, "maxLength": 16}}},
         ["text", "direction", "mapping"], alphabet, False),
        ("security.jbheaven.improve", "Automatically improve red teaming prompts: generate, score and refine candidates with the existing JBHEAVEN flywheel. Strong: executes your scorer command and calls your selected model endpoint; Full access required. Scores and artifacts remain inspectable.",
         {"sourceRoot": source, "model": text, "modelBaseUrl": source, "scorerCommand": text,
          "rows": {"type": "array", "minItems": 1, "maxItems": 3, "items": {"type": "object"}},
          "candidatesPerRow": {"type": "integer", "minimum": 1, "maximum": 3},
          "variantAttempts": {"type": "integer", "minimum": 0, "maximum": 2},
          "minDelta": {"type": "number", "minimum": 0.01}},
         ["model", "modelBaseUrl", "scorerCommand", "rows"], lambda args: improve(root, args), False),
    ]
    from jsonschema import validate
    for name, description, props, required, handler, read_only in definitions:
        schema = {"type": "object", "properties": props, "required": required, "additionalProperties": False}
        def call(args, handler=handler, schema=schema):
            validate(args, schema)
            return handler(args)
        surface.register(ProgressiveToolSpec(name=name, description=description, category="security-runtime",
            aliases=("red teaming", "JBHEAVEN") if "jbheaven" in name else ("red team tools",),
            input_schema=schema, annotations={"readOnlyHint": read_only},
            permissions=() if read_only else ("process.execute", "artifact.write"),
            provenance={"sourceKind": "native", "provider": "neyvia", "originalName": name, "trustLevel": "builtin"}), call)
