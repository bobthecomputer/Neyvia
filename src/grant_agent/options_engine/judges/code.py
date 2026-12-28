"""Executable function judge; all measurements are local, never release authority.

artifact: {source: str, entry_point: str} (entrypoint is also accepted).
context keys:
  function: 'grant_agent.module.function' or 'src/grant_agent/module.py:function';
  repo_root, manual_dir: discovery roots (defaults to this checkout);
  contracts: [{args: [], kwargs: {}, expected: JSON | raises: exception-name |
              property: Python expression using result/args/kwargs}];
  samples: [{args, kwargs}]: representative inputs, also used for golden derivation;
  current_source/current_entry_point: explicit incumbent for derivation;
  scratch: receipt root, timeout_s (default 60: cold startup + structured checks
  on a busy scratch drive), repeats (5),
  batch_size (10), seed (7301), compare_sources: rename-copy evidence;
  tool: optional CL observer tool name mapping to this function;
  behaviour_limit: structured differential probe budget (256); allow_behaviour_change:
  explicit True permits differential drift, never an authored contract failure.

Scores runtime_s, peak_kib (tracemalloc Python allocation peak), size (UTF-8
bytes), ast_nodes are minimized; contracts_passed is maximized. Runtime excludes
startup, compilation and checking; memory excludes imports and compilation.
Derived goldens describe observed behavior, not independent correctness.
A model writes the source and nobody approves it, so it may calculate and nothing
else. It sees only the lent names of the modules in _IMPORTS (no private names, no
frames), and the subprocess (-I, DEVNULL stdin, scratch cwd) refuses every audited
action that is not on a short list: it opens no file but Python's own library, and
changes no file, starts no program and reaches no network. This is not an OS sandbox.
Unsupported dependency closures fail closed.
"""
from __future__ import annotations

import ast
import builtins
import copy
from contextlib import contextmanager
import functools
import hashlib
import importlib
import json
import math
import os
from pathlib import Path
import random
import re
import statistics
import sqlite3
import subprocess
import sys
import threading
import time
import tracemalloc
import types
import uuid

if __name__ == "__main__":  # the worker starts with -I, which knows neither PYTHONPATH nor this folder
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from grant_agent.runs_root import runs_root

REPO = Path(__file__).resolve().parents[4]
DEFAULT_SCRATCH = runs_root() / "options-engine/judges"
DIRECTIONS = {"runtime_s": "min", "peak_kib": "min", "size": "min",
              "ast_nodes": "min", "contracts_passed": "max", "behaviour_agreement": "max"}
_IMPORTS = {"math", "cmath", "re", "json", "statistics", "collections", "itertools",
            "functools", "operator", "string", "decimal", "fractions", "heapq",
            "bisect", "typing", "threading", "sympy", "random"}
_FORBIDDEN = {"open", "eval", "exec", "compile", "input", "breakpoint", "globals",
              "locals", "vars", "getattr", "setattr", "delattr", "__import__",
              "help", "license", "credits", "copyright", "exit", "quit"}
# The rest of Python can be reached from a running frame, so its parts have no name here.
_FRAMES = {"gi_frame", "gi_code", "gi_yieldfrom", "cr_frame", "cr_code", "cr_await", "cr_origin", "ag_frame", "ag_code",
           "ag_await", "tb_frame", "tb_next", "f_back", "f_globals", "f_locals", "f_builtins", "f_code"}
_FIELDS = {"_replace", "_asdict", "_fields", "_make"}  # the documented parts of a namedtuple
# Names of the allowed modules that read an attribute by its text, run text as Python, or hand out a running frame.
_KEPT_BACK = {"attrgetter", "methodcaller", "Formatter", "update_wrapper", "singledispatch", "singledispatchmethod",
              "get_type_hints", "get_args", "ForwardRef", "evaluate_forward_ref", "settrace", "setprofile", "gettrace", "getprofile",
              "settrace_all_threads", "setprofile_all_threads"}
# SymPy runs text as Python in many places, so only its plain mathematics is lent.
_SYMPY = set("""Abs Add And E Ei Eq Expr FiniteSet Float Function Ge Gt I Integer Integral Interval Le Lt Matrix Max Min Mod Mul Ne Not
 Or Piecewise Poly Pow Product Rational S Si Ci Sum Symbol Wild acos acosh acot acsc apart asec asin asinh atan atan2 atanh besselj
 bessely beta binomial cancel ceiling collect conjugate cos cosh cot csc cse deg degree det diff div dsolve erf erfc exp expand
 expand_log expand_trig eye factor factorial fibonacci floor gamma gcd hyper im integrate isprime lcm legendre limit linsolve ln log
 logcombine loggamma nan nonlinsolve nsimplify oo ones pi powdenest powsimp prime primerange product radsimp ratsimp re real_roots
 residue resultant roots root sec series sign simplify sin sinc sinh solve solveset sqrt sqrtdenest summation symbols tan tanh together
 trigsimp zeros zeta zoo""".split())


def _failure(error, level="none"):
    return {"scores": {"verified": 0.0}, "passed": False, "evidence": [str(error)], "dataLevel": level}


def _failed_receipt(error, context, label, level="none"):
    result = _failure(error, level)
    try:
        return _save(context.get("scratch", DEFAULT_SCRATCH) if isinstance(context, dict) else DEFAULT_SCRATCH,
                     label, result)
    except Exception as exc:
        result["evidence"].append("Receipt write failed: " + str(exc))
        return result


def _save(root, label, value):
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    path = root / (label + "-" + uuid.uuid4().hex + ".json")
    value["receipt"] = str(path)
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return value


def _own_private_names(tree):
    """The private names the source's own classes define, so that code like node._next stays ordinary code."""
    own = set()
    for owner in ast.walk(tree):
        if not isinstance(owner, ast.ClassDef):
            continue
        for node in ast.walk(owner):
            if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Store) and isinstance(node.value, ast.Name) and node.value.id == "self":
                own.add(node.attr)
        for node in owner.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                own.add(node.name)
            for target in node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, ast.AnnAssign) else []:
                if isinstance(target, ast.Name):
                    own.add(target.id)
    return own


def _validate(source, proof_modules=()):
    if not isinstance(source, str) or not source or len(source.encode()) > 256_000:
        raise ValueError("source must be nonempty and at most 256000 bytes")
    tree = ast.parse(source)
    own = _own_private_names(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and (node.id in _FORBIDDEN or node.id.startswith("__")):
            raise ValueError("unsupported unsafe name: " + node.id)
        if isinstance(node, ast.Attribute) and node.attr.startswith("__"):
            raise ValueError("dunder access is unsupported")
        if isinstance(node, ast.Attribute) and (node.attr in _FRAMES or node.attr.startswith("_") and node.attr not in _FIELDS | own
                and not (isinstance(node.value, ast.Name) and node.value.id in {"self", "cls", "other"})):
            raise ValueError("private name is unsupported: " + node.attr)
        if isinstance(node, ast.MatchClass) and (node.patterns or node.kwd_patterns):
            raise ValueError("reading attributes with a class pattern is unsupported")
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names = [n.name for n in node.names] if isinstance(node, ast.Import) else [node.module or ""]
            if isinstance(node, ast.ImportFrom) and node.level:
                raise ValueError("relative imports are unsupported in isolated artifacts")
            if any(n.split(".")[0] not in _IMPORTS and n not in proof_modules for n in names):
                raise ValueError("unsupported import: " + ", ".join(names))
            private = [n.name for n in node.names if any(part.startswith("_") for part in n.name.split("."))
                       or (n.asname or "").startswith("__")]
            if private:
                raise ValueError("private name is unsupported: " + ", ".join(private))
    return tree


def fingerprint(source):
    """Normalize local bindings, retaining external API/attribute and literal names."""
    tree = ast.parse(source)
    bindings = {}
    for node in ast.walk(tree):
        name = (node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                else node.arg if isinstance(node, ast.arg)
                else node.id if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) else None)
        if name and name not in bindings:
            bindings[name] = "v" + str(len(bindings))
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            node.id = bindings.get(node.id, node.id)
        elif isinstance(node, ast.arg):
            node.arg = bindings.get(node.arg, node.arg)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            node.name = bindings[node.name]
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
                node.body.pop(0)
    return hashlib.sha256(ast.dump(tree, include_attributes=False).encode()).hexdigest()


def _function(repo, reference):
    if ":" in reference:
        filename, name = reference.rsplit(":", 1)
        path = (repo / filename).resolve()
    else:
        module, _, name = reference.rpartition(".")
        if not module.startswith("grant_agent."):
            module = "grant_agent." + module
        path = repo / "src" / Path(*module.split(".")).with_suffix(".py")
    path.resolve().relative_to(repo.resolve())
    text = path.read_text(encoding="utf-8-sig")
    tree = ast.parse(text)
    node = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == name)
    return path, node, ast.get_source_segment(text, node)


def _checker_source(repo, reference):
    path, node, _ = _function(repo, reference)
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    functions = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    selected, pending = {}, [node.name]
    while pending:
        name = pending.pop()
        if name in selected:
            continue
        selected[name] = functions[name]
        pending.extend(n.id for n in ast.walk(functions[name])
                       if isinstance(n, ast.Name) and n.id in functions and n.id not in selected)
    source = "\n\n".join(ast.unparse(n) for n in selected.values())
    _validate(source)
    return {"name": node.name, "source": source, "reference": reference}


def _static(node, env=None):
    """Read literals/loop bindings without eval or execution of repository code."""
    env = env or {}
    if isinstance(node, ast.Name) and node.id in env:
        return copy.deepcopy(env[node.id])
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.List, ast.Tuple)):
        return [_static(n, env) for n in node.elts]
    if isinstance(node, ast.Dict):
        return {_static(k, env): _static(v, env) for k, v in zip(node.keys, node.values)}
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        return (-1 if isinstance(node.op, ast.USub) else 1) * _static(node.operand, env)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.Add, ast.Sub)):
        left, right = _static(node.left, env), _static(node.right, env)
        return left + right if isinstance(node.op, ast.Add) else left - right
    if isinstance(node, ast.Attribute) and ast.unparse(node) == "threading.TIMEOUT_MAX":
        return threading.TIMEOUT_MAX
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "int" and len(node.args) == 1:
        return int(_static(node.args[0], env))
    raise ValueError("Nonliteral expression: " + ast.unparse(node))


def _unique(cases):
    rows = {}
    for case in cases:
        key = json.dumps({k: v for k, v in case.items() if k != "provenance"}, sort_keys=True, allow_nan=False)
        rows.setdefault(key, case)
    return list(rows.values())


def _call_case(call, env):
    if any(k.arg is None for k in call.keywords):
        raise ValueError("Unresolved keyword expansion")
    return {"args": [_static(a, env) for a in call.args],
            "kwargs": {k.arg: _static(k.value, env) for k in call.keywords}}


def _calls_function(node, name):
    return isinstance(node, ast.Call) and ((isinstance(node.func, ast.Name) and node.func.id == name)
            or (isinstance(node.func, ast.Attribute) and node.func.attr == name))


def _authored_cases(path, name):
    """Mine equality assertions and declared exception helpers, including for tables."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    helpers, cases = {}, []
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef):
            for arg, default in zip(fn.args.args[-len(fn.args.defaults):], fn.args.defaults):
                if isinstance(default, ast.Name) and default.id.endswith("Error") and any(
                    isinstance(n, ast.ExceptHandler) and isinstance(n.type, ast.Name) and n.type.id == arg.arg
                    for n in ast.walk(fn)):
                    helpers[fn.name] = (arg.arg, default.id)

    def bind(target, value, env):
        if isinstance(target, ast.Name):
            env[target.id] = value
        elif isinstance(target, (ast.Tuple, ast.List)) and len(target.elts) == len(value):
            for item, part in zip(target.elts, value):
                bind(item, part, env)
        else:
            raise ValueError("Unsupported table binding")

    def visit(node, env):
        if isinstance(node, ast.For):
            try:
                values = _static(node.iter, env)
                if not isinstance(values, list) or len(values) > 256:
                    raise ValueError("Not a bounded literal table")
                for value in values:
                    local = dict(env)
                    bind(node.target, value, local)
                    for statement in node.body:
                        visit(statement, local)
                return
            except (ValueError, TypeError):
                pass
        case = None
        try:
            if isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], ast.Eq):
                left, right = node.left, node.comparators[0]
                if _calls_function(right, name):
                    left, right = right, left
                if _calls_function(left, name):
                    case = {**_call_case(left, env), "expected": _static(right, env)}
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in helpers:
                if node.args and isinstance(node.args[0], ast.Lambda) and _calls_function(node.args[0].body, name):
                    key, exception = helpers[node.func.id]
                    explicit = next((k.value for k in node.keywords if k.arg == key), None)
                    if isinstance(explicit, ast.Name):
                        exception = explicit.id
                    case = {**_call_case(node.args[0].body, env), "raises": exception}
            if case:
                cases.append({**case, "provenance": str(path) + ":" + str(node.lineno)})
        except (ValueError, TypeError, KeyError):
            pass
        for child in ast.iter_child_nodes(node):
            visit(child, env)
    visit(tree, {})
    return _unique(cases)


def _literal_cases(repo, name, function_node):
    """Derive typed representatives from partly literal calls, then annotations/edges."""
    cases, sites = [], []
    parameters = function_node.args.posonlyargs + function_node.args.args
    required = len(parameters) - len(function_node.args.defaults)
    string_args = [a.annotation is not None and ast.unparse(a.annotation) == "str" for a in parameters]
    representatives = {"runtime": "codex", "provider": "openai-codex", "model": "gpt-6-sol"}
    def representative(index):
        arg = parameters[index]
        return representatives.get(arg.arg, "sample") if string_args[index] else None
    for path in sorted((repo / "src/grant_agent").rglob("*.py")):
        if path.parent == Path(__file__).parent:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
            if name not in text:
                continue
            tree = ast.parse(text)
        except (OSError, SyntaxError, UnicodeError):
            continue
        for node in ast.walk(tree):
            if not _calls_function(node, name) or len(node.args) > len(parameters):
                continue
            try:
                values = []
                for index, arg in enumerate(node.args):
                    try:
                        values.append(_static(arg))
                    except ValueError:
                        if not string_args[index]:
                            raise
                        values.append(representative(index))
                case = {"args": values, "kwargs": {k.arg: _static(k.value) for k in node.keywords if k.arg}}
                if any(k.arg is None for k in node.keywords):
                    continue
                json.dumps(case, allow_nan=False)
                cases.append(case)
                sites.append(str(path.relative_to(repo)) + ":" + str(node.lineno))
            except (ValueError, TypeError):
                pass
    # A docstring example is accepted only when its arguments are literals.
    doc = ast.get_docstring(function_node) or ""
    for match in re.finditer(r"(?:>>>\s*)?" + re.escape(name) + r"\(([^\n]*)\)", doc):
        try:
            call = ast.parse(name + "(" + match[1] + ")", mode="eval").body
            cases.append({"args": [ast.literal_eval(a) for a in call.args],
                          "kwargs": {k.arg: ast.literal_eval(k.value) for k in call.keywords}})
            sites.append("docstring literal example")
        except (ValueError, SyntaxError):
            pass
    if parameters and all(string_args):
        cases.append({"args": [representative(i) for i in range(required)], "kwargs": {}})
        for value in ("", " a | b ", chr(233) + "_" + chr(937)):
            cases.append({"args": [value] * required, "kwargs": {}})
        sites.append("string representatives from call-site types/annotations, then string edges")
    elif not cases:
        probes = [None, False, 0, 1, -1, "", "12", [], {}]
        for value in probes:
            cases.append({"args": [value] * required, "kwargs": {}})
        sites.append("signature edge candidates; domain filtered by incumbent")
    return _unique(cases), sites


def _behaviour_inputs(source, entry, samples, checkers, limit):
    """Bounded path/edge/pair probes inferred from the function and its authored proof."""
    tree = ast.parse(source)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == entry)
    parameters = fn.args.posonlyargs + fn.args.args
    required = len(parameters) - len(fn.args.defaults)
    if not parameters:
        return _unique([*samples, {"args": [], "kwargs": {}}])[:limit]
    paths, values = set(), [None, "", 0, -1, True, False, 1, 7, "7", " 12 ", "1.5", "bad", [], {}]
    for text in [source, *(c["source"] for c in checkers)]:
        parsed = ast.parse(text)
        functions = [n for n in parsed.body if isinstance(n, ast.FunctionDef)]
        for function in functions:
            if not function.args.args:
                continue
            aliases = {function.args.args[0].arg: ()}
            def path_of(node):
                if isinstance(node, ast.Name):
                    return aliases.get(node.id)
                if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "get" and node.args:
                    base, key = path_of(node.func.value), node.args[0]
                elif isinstance(node, ast.Subscript):
                    base, key = path_of(node.value), node.slice
                else:
                    return None
                return base + (key.value,) if base is not None and isinstance(key, ast.Constant) and isinstance(key.value, str) else None
            for _ in range(3):
                for n in ast.walk(function):
                    if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                        value_path = path_of(n.value)
                        if value_path is not None:
                            aliases[n.targets[0].id] = value_path
            for n in ast.walk(function):
                path = path_of(n)
                if path:
                    paths.add(path)
                if isinstance(n, ast.Constant) and type(n.value) in (str, int, float, bool) and len(str(n.value)) <= 32:
                    values.append(n.value)
    def collect(value, prefix=()):
        if isinstance(value, dict):
            for key, child in value.items():
                paths.add(prefix + (key,))
                collect(child, prefix + (key,))
        elif isinstance(value, (str, int, float, bool)) or value is None:
            values.append(value)
    for sample in samples:
        if sample.get("args"):
            collect(sample["args"][0])
    if not paths or required != 1:
        return _unique(samples)[:limit]
    containers = {p[:i] for p in paths for i in range(1, len(p))}
    leaves = {p[-1] for p in paths if p not in containers}
    # Cross-place recognized leaf keys in inspected dictionaries: an unrelated
    # nested snake-case key must not gain the top-level alias's semantics.
    paths.update(container + (key,) for container in containers for key in leaves)
    paths = sorted(paths)
    values = list({json.dumps(v, sort_keys=True): v for v in values}.values())
    cases = list(samples)
    def put(value, path, item):
        cursor = value
        for key in path[:-1]:
            if not isinstance(cursor.get(key), dict):
                cursor[key] = {}
            cursor = cursor[key]
        cursor[path[-1]] = copy.deepcopy(item)
    cases.append({"args": [{}], "kwargs": {}})
    # Prioritize every key and pair before spending the remainder on edges.
    for path in paths:
        value = {}
        put(value, path, 7)
        cases.append({"args": [value], "kwargs": {}})
    for index, left in enumerate(paths):
        for right in paths[index + 1:]:
            for a, b in ((7, 11), (None, 11), (7, None), ("", 11)):
                value = {}
                put(value, left, a)
                put(value, right, b)
                cases.append({"args": [value], "kwargs": {}})
    for item in values:
        for path in paths:
            value = {}
            put(value, path, item)
            cases.append({"args": [value], "kwargs": {}})
    cases.extend({"args": [value], "kwargs": {}} for value in (None, False, 0, [], "junk"))
    return _unique(cases)[:limit]


def discover_contracts(context):
    """Bind authored CL observers/proof checkers, otherwise derive recorded goldens."""
    repo = Path(context.get("repo_root", REPO)).resolve()
    reference = context.get("function", "")
    cases = copy.deepcopy(context.get("contracts", []))
    checks, bindings, evidence, proof_paths = [], {}, [], set()
    source, entry = context.get("current_source"), context.get("current_entry_point")
    fn_node = None
    if reference:
        path, fn_node, real_source = _function(repo, reference)
        source, entry = source or real_source, entry or fn_node.name
        evidence.append("Function source: " + str(path) + ":" + str(fn_node.lineno))
        for manual in sorted(Path(context.get("manual_dir", repo / "manuals/cl")).glob("*.cl")):
            for line in manual.read_text(encoding="utf-8-sig").splitlines():
                if line.startswith("-- @proof "):
                    row = json.loads(line[len("-- @proof "):])
                    refs = row.get("checkedAt", [])
                    # Match a complete function token, not substrings of another function.
                    tokens = [path.stem + "." + entry, path.name + ":" + entry]
                    if not any(re.search(r"(?<![\w])" + re.escape(token) + r"(?![\w])", ref)
                               for token in tokens for ref in refs):
                        continue
                    evidence.append("Authored proof " + row["id"] + " in " + str(manual))
                    for ref in refs:
                        for module in re.findall(r"\b(proofs_\w+)\b", ref):
                            proof_paths.add(repo / "src/grant_agent" / (module + ".py"))
                        for match in re.finditer(r"(?:grant_agent\.)?(proofs_\w+)\.(check_\w+)", ref):
                            try:
                                check = _checker_source(repo, "grant_agent." + match[1] + "." + match[2])
                                checks.append(check)
                                bindings["grant_agent." + match[1]] = check
                            except (ValueError, OSError, StopIteration, SyntaxError) as exc:
                                evidence.append("Untranslated proof checker: " + str(exc))
                elif line.startswith("-- @record "):
                    row = json.loads(line[len("-- @record "):])
                    data = row.get("data", {})
                    if row.get("section") != "checks" or data.get("tool") not in {reference, context.get("tool")}:
                        continue
                    args = data.get("args", {})
                    if "$input" in json.dumps(args) or "$result" in json.dumps(args) or "$path" in json.dumps(args):
                        evidence.append("Parameterized C observer requires caller samples: " + row["key"])
                        continue
                    cases.append({"args": [], "kwargs": args, "rule": data["expect"]})
                    evidence.append("Authored C observer: " + str(manual) + ":" + row["key"])
    mined = []
    for proof_path in sorted(proof_paths):
        if proof_path.is_file():
            rows = _authored_cases(proof_path, entry)
            mined.extend(rows)
            evidence.append("Authored literal calls/loop tables: " + str(proof_path) + "; cases=" + str(len(rows)))
    cases.extend(mined)
    if checks:
        cases.extend({**copy.deepcopy(sample), "checkers": checks} for sample in context.get("samples", []))
    samples = copy.deepcopy(context.get("samples", []))
    if not samples and mined:
        samples = [{"args": c.get("args", []), "kwargs": c.get("kwargs", {})} for c in mined]
    if not samples and fn_node is not None:
        samples, sites = _literal_cases(repo, entry, fn_node)
        evidence.extend("Sample provenance: " + s for s in sites)
    # An authored expected-exception row must not be passed to a result checker.
    for case in cases:
        if checks and "raises" not in case:
            case["checkers"] = checks
    level = "authored" if cases else "none"
    behaviour, dropped = [], 0
    if source:
        inputs = _behaviour_inputs(source, entry, samples, checks, max(1, int(context.get("behaviour_limit", 256))))
        probe = _run({"kind": "code", "source": source, "entry": entry, "cases": inputs,
                      "mode": "golden", "proof_modules": bindings, "repeats": 1, "batch_size": 1}, context)
        if probe.get("error"):
            raise ValueError("Incumbent differential/golden run failed: " + probe["error"])
        else:
            contract_errors = {c["raises"] for c in cases if "raises" in c}
            contract_errors.update(n.exc.func.id for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Raise)
                                   and isinstance(n.exc, ast.Call) and isinstance(n.exc.func, ast.Name))
            for sample, observed in zip(inputs, probe["goldens"]):
                if observed.get("raises") in {"AttributeError", "TypeError"} - contract_errors:
                    dropped += 1
                else:
                    behaviour.append({**sample, **observed})
            if not cases:
                if checks:
                    cases = [{**s, "checkers": checks} for s in behaviour if "raises" not in s]
                    level = "authored" if cases else "none"
                elif not proof_paths:
                    cases = copy.deepcopy(behaviour)
                    level = "derived" if cases else "none"
                    evidence.append("Derived lower-confidence golden outputs from typed call sites/current behavior; not independent correctness")
            evidence.append("Incumbent domain filtering: kept=" + str(len(behaviour)) + "; dropped=" + str(dropped)
                            + " (non-contract AttributeError/TypeError); baseline receipt=" + str(probe["workerReceipt"]))
    if not cases:
        evidence.append("No executable contracts or usable current-behavior samples; fail closed")
    return {"cases": _unique(cases), "dataLevel": level, "evidence": evidence,
            "behaviour_cases": behaviour, "behaviour_dropped": dropped,
            "proof_modules": bindings, "current_source": source, "entry": entry}


def _run(payload, context):
    root = Path(context.get("scratch", DEFAULT_SCRATCH)).resolve()
    run = root / ("worker-" + uuid.uuid4().hex)
    run.mkdir(parents=True, exist_ok=False)
    payload_path, output = run / "input.json", run / "output.json"
    payload_path.write_text(json.dumps(payload, allow_nan=False), encoding="utf-8")
    try:
        completed = subprocess.run([sys.executable, "-I", str(Path(__file__).resolve()), "--worker", str(payload_path)],
                                   cwd=run, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, timeout=max(.05, float(context.get("timeout_s", 60))),
                                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                                   env={k: v for k, v in os.environ.items() if k.upper() in
                                        {"SYSTEMROOT", "WINDIR", "PATH", "TEMP", "TMP"}})
        if completed.returncode or not output.is_file():
            result = {"error": "Isolated worker failed (exit " + str(completed.returncode) + ")"}
        elif output.stat().st_size > 2_000_000:
            result = {"error": "Worker result exceeds 2 MB"}
        else:
            result = json.loads(output.read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired:
        result = {"error": "Isolated worker timeout; owned child killed and reaped"}
    result["workerReceipt"] = str(output)
    if not output.exists():
        output.write_text(json.dumps(result), encoding="utf-8")
    return result


_LENT = {}


def _lent(name):
    """The public functions, classes and constants of an allowed module, without the modules it uses itself."""
    if name in _LENT:
        return _LENT[name]
    if name == "sympy":
        _guard_sympy_text()
    module, package = importlib.import_module(name), name.split(".")[0]
    # Its own name differs: "from json import scanner" would otherwise find the real json.scanner by the name.
    held = types.ModuleType("lent " + name)
    for key in getattr(module, "__all__", None) or dir(module):
        value = getattr(module, key, None)
        if (key.startswith("_") or key in _KEPT_BACK or isinstance(value, types.ModuleType)
                or package == "sympy" and (key not in _SYMPY or value is not getattr(sys.modules[package], key, None))):
            continue
        setattr(held, key, value)
    if name == "functools":
        held.wraps = lambda wrapped: functools.wraps(wrapped)  # which attributes are copied is not the caller's choice
    _LENT[name] = held
    parent, _, last = name.rpartition(".")
    if parent:
        setattr(_lent(parent), last, held)
    return held


def _guard_sympy_text():
    """SymPy evaluates text as Python. Let through only what is arithmetic, names and calls of its lent functions."""
    from sympy.parsing import sympy_parser
    if getattr(sympy_parser.parse_expr, "arithmetic_only", False):
        return
    original = sympy_parser.parse_expr
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.operator, ast.unaryop, ast.Call, ast.Name, ast.Load, ast.Constant,
               ast.Compare, ast.cmpop, ast.Tuple, ast.List)
    def parse_expr(text, *args, **kwargs):
        for node in ast.walk(ast.parse(str(text).strip(), mode="eval")):
            if (not isinstance(node, allowed) or isinstance(node, ast.Constant) and not isinstance(node.value, (int, float, complex))
                    or isinstance(node, ast.Call) and (node.keywords or not isinstance(node.func, ast.Name) or node.func.id not in _SYMPY)
                    or isinstance(node, ast.Name) and (node.id.startswith("_") or hasattr(builtins, node.id))):
                raise ValueError("unsupported expression text")
        return original(text, *args, **kwargs)
    parse_expr.arithmetic_only = True
    sympy_parser.parse_expr = parse_expr


def _namespace(source, proof_modules):
    _validate(source, proof_modules)
    modules = {}
    def permitted_import(name, globals=None, locals=None, fromlist=(), level=0):
        if name in modules:
            return modules[name]
        if name == "__future__":
            return importlib.import_module(name)
        if level or name.split(".")[0] not in _IMPORTS or any(part.startswith("_") for part in name.split(".")):
            raise ImportError("Isolated import denied: " + name)
        held = _lent(name)
        for part in fromlist or ():
            if not part.startswith("_") and not hasattr(held, part) and name + "." + part in sys.modules:
                _lent(name + "." + part)
        return held if fromlist else _lent(name.split(".")[0])
    safe = {k: v for k, v in vars(builtins).items()
            if k not in _FORBIDDEN and (not k.startswith("__") or k in {"__build_class__", "__name__", "__debug__"})}
    safe["__import__"] = permitted_import
    def fresh():
        return {"__builtins__": dict(safe), **{name: _lent(name) for name in ("threading", "math", "re")}}
    for name, check in proof_modules.items():
        module = types.ModuleType(name)
        # Helpers need the same global namespace as their checker.
        module.__dict__.update(fresh())
        exec("from __future__ import annotations\n" + check["source"], module.__dict__)
        modules[name] = module
    namespace = fresh()
    exec("from __future__ import annotations\n" + source, namespace)
    return namespace


def _rule(result, rule):
    path = rule.get("path", "")
    keys = path.split(".") if isinstance(path, str) and path else path or []
    try:
        for key in keys:
            result = result[int(key)] if isinstance(result, (list, tuple)) else result[key]
    except (KeyError, IndexError, TypeError, ValueError):
        return False
    op = rule["op"]
    if op == "exists":
        return True
    if op == "eq":
        return type(result) is type(rule["value"]) and result == rule["value"]
    if op == "contains":
        return rule["value"] in result
    raise ValueError("Unsupported CL observer rule: " + op)


def _code_worker(payload):
    source, entry = payload["source"], payload["entry"]
    namespace = _namespace(source, payload.get("proof_modules", {}))
    function = namespace[entry]
    checkers = {}
    passed, evidence, goldens = 0, [], []
    for index, case in enumerate(payload["cases"]):
        args, kwargs = copy.deepcopy(case.get("args", [])), copy.deepcopy(case.get("kwargs", {}))
        raised, result = None, None
        try:
            result = function(*args, **kwargs)
        except Exception as exc:
            raised = type(exc).__name__
            detail = str(exc)[:500]
        if payload.get("mode") == "golden":
            goldens.append({"raises": raised} if raised else {"expected": result})
            continue
        try:
            if "raises" in case:
                ok = raised == case["raises"]
            elif raised:
                ok = False
            elif "expected" in case:
                # JSON roundtrip matches goldens and rejects bool-as-int equality.
                ok = json.dumps(result, sort_keys=True, allow_nan=False) == json.dumps(case["expected"], sort_keys=True, allow_nan=False)
            elif "rule" in case:
                ok = _rule(result, case["rule"])
            elif "property" in case:
                expression = case["property"]
                _validate(expression)
                ok = eval(expression, {"__builtins__": namespace["__builtins__"]},
                          {"result": result, "args": case.get("args", []), "kwargs": case.get("kwargs", {})}) is True
            else:
                ok = bool(case.get("checkers"))
            for check in case.get("checkers", []):
                if raised:
                    ok = False
                    break
                if check["reference"] not in checkers:
                    checkers[check["reference"]] = _namespace(check["source"], {})[check["name"]]
                # Proof checkers convention: original positional input(s), then observed result.
                if case.get("kwargs"):
                    import inspect
                    bound = inspect.signature(function).bind(*case.get("args", []), **case.get("kwargs", {}))
                    bound.apply_defaults()
                    original_args = list(bound.arguments.values())
                else:
                    original_args = copy.deepcopy(case.get("args", []))
                checkers[check["reference"]](*original_args, result)
            passed += int(ok)
            evidence.append("case " + str(index) + (" passed" if ok else " FAILED") +
                            ("; raised " + raised + ": " + detail if raised else "; result=" + repr(result)[:300]))
        except Exception as exc:
            evidence.append("case " + str(index) + " FAILED checker: " + type(exc).__name__ + ": " + str(exc)[:500])
    if payload.get("mode") == "golden":
        return {"goldens": goldens}
    agreements, disagreements = 0, []
    behaviour = payload.get("behaviour_cases", [])
    for case in behaviour:
        try:
            observed = {"expected": function(*copy.deepcopy(case.get("args", [])), **copy.deepcopy(case.get("kwargs", {})))}
        except Exception as exc:
            observed = {"raises": type(exc).__name__}
        expected = {k: case[k] for k in ("expected", "raises") if k in case}
        agrees = json.dumps(observed, sort_keys=True, allow_nan=False) == json.dumps(expected, sort_keys=True, allow_nan=False)
        agreements += int(agrees)
        if not agrees and len(disagreements) < 3:
            disagreements.append({"args": case.get("args", []), "kwargs": case.get("kwargs", {}),
                                  "incumbent": expected, "candidate": observed})
    evidence.append("Differential behaviour: agreement=" + str(agreements) + "/" + str(len(behaviour))
                    + "; kept=" + str(len(behaviour)) + "; dropped=" + str(payload.get("behaviour_dropped", 0)))
    if disagreements:
        evidence.append("Behaviour disagreements: " + json.dumps(disagreements, ensure_ascii=False))
    allowed_change = payload.get("allow_behaviour_change") is True
    if allowed_change:
        evidence.append("Caller explicitly allowed behaviour change; authored contracts remain mandatory")
    all_passed = passed == len(payload["cases"]) and (agreements == len(behaviour) or allowed_change)
    repeats, batch = payload["repeats"], payload["batch_size"]
    valid = [c for c in payload["cases"] if "raises" not in c]
    durations = []
    peak = 0
    # Fresh inputs on every call: a mutating option cannot poison the next sample.
    if all_passed and valid:
        for _ in range(repeats):
            inputs = [(copy.deepcopy(c.get("args", [])), copy.deepcopy(c.get("kwargs", {})))
                      for _ in range(batch) for c in valid]
            start = time.perf_counter()
            for args, kwargs in inputs:
                function(*args, **kwargs)
            durations.append((time.perf_counter() - start) / len(inputs))
        tracemalloc.start()
        for case in valid:
            args, kwargs = copy.deepcopy(case.get("args", [])), copy.deepcopy(case.get("kwargs", {}))
            tracemalloc.reset_peak()
            before = tracemalloc.get_traced_memory()[0]
            function(*args, **kwargs)
            peak = max(peak, tracemalloc.get_traced_memory()[1] - before)
        tracemalloc.stop()
    return {"passed": all_passed, "scores": {
        "runtime_s": float(statistics.median(durations)) if durations else 0.0,
        "peak_kib": float(peak / 1024), "size": float(len(source.encode("utf-8"))),
        "ast_nodes": float(sum(1 for _ in ast.walk(ast.parse(source)))), "contracts_passed": float(passed),
        "behaviour_agreement": float(agreements / len(behaviour)) if behaviour else 1.0},
        "behaviour": {"kept": len(behaviour), "dropped": payload.get("behaviour_dropped", 0),
                      "matched": agreements, "disagreements": disagreements, "changeAllowed": allowed_change},
        "evidence": evidence + ([] if durations else ["Runtime/memory not measured: no successful non-exception workload"]),
        "measurementsAvailable": bool(durations), "timingRepeats": repeats, "callsPerRepeat": batch * len(valid),
        "memoryMeasure": "tracemalloc peak incremental Python bytes; imports/compilation excluded"}


def judge(option: dict, context: dict) -> dict:
    level = "none"
    try:
        artifact = option["artifact"]
        source = artifact["source"]
        entry = artifact.get("entry_point", artifact.get("entrypoint"))
        if not isinstance(entry, str) or not entry.isidentifier():
            raise ValueError("artifact.entry_point must name a function")
        # Refuse unsafe imports before contract discovery can start any worker.
        _validate(source, re.findall(r"(?:from|import)\s+(grant_agent\.proofs_\w+)", source))
        contract = context.get("_resolved_contracts") or discover_contracts(context)
        level = contract["dataLevel"]
        if not contract["cases"]:
            return _save(context.get("scratch", DEFAULT_SCRATCH), "code", {
                **_failure("No executable contracts", level), "evidence": contract["evidence"]})
        _validate(source, contract["proof_modules"])
        repeats = max(1, int(context.get("repeats", 5)))
        batch = max(1, int(context.get("batch_size", 10)))
        measured = _run({"kind": "code", "source": source, "entry": entry, "cases": contract["cases"],
                         "proof_modules": contract["proof_modules"], "repeats": repeats, "batch_size": batch,
                         "behaviour_cases": contract.get("behaviour_cases", []),
                         "behaviour_dropped": contract.get("behaviour_dropped", 0),
                         "allow_behaviour_change": context.get("allow_behaviour_change") is True}, context)
        result = _failure(measured["error"], level) if measured.get("error") else measured
        fp = fingerprint(source)
        copies = [str(i) for i, s in enumerate(context.get("compare_sources", [])) if fingerprint(s) == fp]
        result.update(dataLevel=level, contracts=contract["cases"], fingerprint=fp, directions=DIRECTIONS,
                      sourceSha256=hashlib.sha256(source.encode()).hexdigest(),
                      evidence=contract["evidence"] + result["evidence"] +
                      ["Isolation: python -I; scratch cwd; stdin DEVNULL; files, programs and network refused",
                       "Scores: minimize runtime_s/peak_kib/size/ast_nodes; maximize contracts_passed/behaviour_agreement",
                       "Rename-only structural copies: " + (", ".join(copies) if copies else "none in supplied comparison set")])
        return _save(context.get("scratch", DEFAULT_SCRATCH), "code", result)
    except BaseException as exc:
        return _failed_receipt(type(exc).__name__ + ": " + str(exc), context, "code", level)


def pareto(results, context):
    """Reuse EvolverEngine._update_front itself for every same-panel comparison.

    A small option set has no independent held-out/reconfirmation panels. This
    adapter does not claim statistical promotion. It writes measured pairs into
    a fresh scratch Evolver store, keeps promoted=False, and reads status fronts.
    A candidate omitted by the engine is dominated by that pair's incumbent.
    """
    from grant_agent.evolver_core import EvolverEngine, _hash, _json, canonical_genome
    objectives = {n: {"direction": "min"} for n in ("runtime_s", "peak_kib", "size")}
    eligible = [r for r in results if r["judgement"]["passed"] and r["judgement"].get("measurementsAvailable")]
    store = Path(context.get("scratch", DEFAULT_SCRATCH)) / ("pareto-" + uuid.uuid4().hex + ".sqlite3")
    class BufferedEvolver(EvolverEngine):
        # Reuse the engine's schema, front updates and status unchanged. Buffer
        # SQLite in memory, then export once: repeated WAL fsyncs on the scratch
        # drive were taking minutes even for this three-option comparison.
        def __init__(self, destination):
            self.connection = sqlite3.connect(":memory:")
            self.connection.row_factory = sqlite3.Row
            super().__init__(destination)

        @contextmanager
        def _db(self):
            with self.connection:
                yield self.connection

    engine = BufferedEvolver(store)
    dominated, comparisons = set(), []
    for i, baseline in enumerate(eligible):
        for j, candidate in enumerate(eligible):
            if i == j:
                continue
            domain = "options-pair-" + str(i) + "-" + str(j)
            base_id = _hash(canonical_genome({"kind": "text", "text": baseline["source"]}))
            candidate_id = _hash(canonical_genome({"kind": "text", "text": candidate["source"]}))
            if candidate_id == base_id:
                continue
            spec = {"objectives": objectives,
                    "judges": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in
                               (Path(__file__).resolve(), Path(sys.modules[EvolverEngine.__module__].__file__).resolve())},
                    "promotion": {}, "panels": [],
                    "adapter": "same-panel measured dominance; no held-out promotion",
                    "casesSha256": _hash(context.get("_resolved_contracts", {}).get("cases", []))}
            receipt = {"id": uuid.uuid4().hex, "promoted": False, "stages": [{
                "panel": "same-cases", "hard_gates_passed": True,
                "statistics": {n: {"incumbent_mean": baseline["judgement"]["scores"][n],
                                   "candidate_mean": candidate["judgement"]["scores"][n]} for n in objectives}}]}
            with engine._db() as db:
                for identity, row in ((base_id, baseline), (candidate_id, candidate)):
                    db.execute("INSERT OR IGNORE INTO genomes VALUES(?,?)",
                               (identity, _json(canonical_genome({"kind": "text", "text": row["source"]}))))
                db.execute("INSERT INTO domains(id,spec,spec_hash,incumbent,created) VALUES(?,?,?,?,?)",
                           (domain, _json(spec), _hash(spec), base_id, time.time()))
                engine._update_front(db, domain, candidate_id, base_id, receipt, spec)
            front = engine.status(domain)["domains"][0]["pareto_front"]
            loses = not any(row["genome"] == candidate_id for row in front)
            if loses:
                dominated.add(candidate["id"])
            comparisons.append({"incumbent": baseline["id"], "candidate": candidate["id"],
                                "incumbentDominates": loses, "engineFront": front})
    destination = sqlite3.connect(store)
    try:
        engine.connection.backup(destination)
    finally:
        destination.close()
        engine.connection.close()
    return {"pareto_front": [r["id"] for r in eligible if r["id"] not in dominated],
            "dominated": sorted(dominated), "comparisons": comparisons, "store": str(store),
            "reuse": "EvolverEngine._update_front and status, same measured panel, runtime/memory/size min",
            "evidence": ["No statistical promotion: independent held-out panels are unavailable for this option set",
                         "Engine pair rows carry its built-in L4 label; this adapter proves measured dominance only",
                         "SQLite buffered in memory and exported once to the scratch store; engine algorithms unchanged",
                         "promoted=False; unconfirmed dominated incumbents may remain in individual engine pair archives"]}


def judge_many(options, context):
    results = []
    context = {**context, "_resolved_contracts": discover_contracts(context)}
    sources = [o.get("artifact", {}).get("source", "") for o in options]
    for option in options:
        result = judge(option, {**context, "compare_sources": [s for s in sources if s != option.get("artifact", {}).get("source")]})
        results.append({"id": option.get("id", ""), "source": option.get("artifact", {}).get("source", ""), "judgement": result})
    ranking = pareto(results, context)
    return _save(context.get("scratch", DEFAULT_SCRATCH), "code-ranking", {"results": results, **ranking})


rank = judge_many


def self_check(scratch):
    """CL proof adapter: real authored function, derivation and failure boundaries."""
    root = Path(scratch).resolve()
    root.mkdir(parents=True, exist_ok=True)
    for key in ("authored", "math", "derived"):
        (root / ("options-judges-" + key + ".txt")).write_text("in-progress\n", encoding="utf-8")
    reference = "grant_agent.harness_job_worker._hard_runtime_budget_seconds"
    _, node, incumbent = _function(REPO, reference)
    # Keep the existing parser/validation; vary the resolution algorithm itself.
    tail = incumbent[incumbent.index('    if raw_value is None or raw_value == "":'):]
    tail = tail[:tail.index("    from grant_agent.proofs_b_harness")] + "    return seconds\n"
    header = "def _hard_runtime_budget_seconds(request):\n"
    drifting_overlay = header + '''    values = {key: value for key, value in request.items() if value is not None}
    nested = request.get("budget")
    if isinstance(nested, dict):
        values.update({key: value for key, value in nested.items() if value is not None})
    raw_value = values.get("maxRuntimeSeconds", values.get("max_runtime_seconds"))
''' + tail
    overlay = drifting_overlay.replace("if value is not None})", 'if key == "maxRuntimeSeconds" and value is not None})')
    # An ordered stream scans first-present rules without constructing a merged map.
    stream = header + '''    nested = request.get("budget")
    sources = ((nested, "maxRuntimeSeconds"), (request, "maxRuntimeSeconds"),
               (request, "max_runtime_seconds"))
    raw_value = next((mapping[key] for mapping, key in sources
                      if isinstance(mapping, dict) and mapping.get(key) is not None), None)
''' + tail
    options = [{"id": identity, "domain": "code", "lens": lens, "text": lens,
                "artifact": {"source": source, "entry_point": node.name}}
               for identity, lens, source in [("incumbent", "priority branches", incumbent),
                                             ("overlay", "filtered map overlay", overlay),
                                             ("stream", "lazy ordered rules", stream),
                                             ("drifting-overlay", "old incorrect nested merge", drifting_overlay)]]
    context = {"function": reference, "scratch": str(root), "repeats": 7, "batch_size": 200, "timeout_s": 120}
    ranked = judge_many(options, context)
    assert all(r["judgement"]["passed"] and r["judgement"]["dataLevel"] == "authored"
               for r in ranked["results"] if r["id"] != "drifting-overlay"), ranked
    drifting = next(r["judgement"] for r in ranked["results"] if r["id"] == "drifting-overlay")
    assert not drifting["passed"] and drifting["behaviour"]["disagreements"], drifting
    assert any(d["args"] == [{"budget": {"max_runtime_seconds": 7}}] for d in drifting["behaviour"]["disagreements"]), drifting
    assert len({r["judgement"]["fingerprint"] for r in ranked["results"]}) == 4
    assert ranked["pareto_front"] and ranked["comparisons"]
    assert "drifting-overlay" not in ranked["pareto_front"]
    standalone = judge(options[0], {"function": reference, "scratch": str(root)})
    assert standalone["passed"] and standalone["dataLevel"] == "authored", standalone
    # No authored @proof or C observer binds route_id. Discover its literal calls
    # or signature probes automatically, then run the extracted implementation.
    derived_ref = "grant_agent.connected_sessions.neyvia_options.route_id"
    _, derived_node, derived_source = _function(REPO, derived_ref)
    derived = judge({"artifact": {"source": derived_source, "entry_point": derived_node.name}},
                    {"function": derived_ref, "scratch": str(root)})
    assert derived["passed"] and derived["dataLevel"] == "derived", derived
    assert all(all(isinstance(a, str) for a in c["args"]) for c in derived["contracts"]), derived
    assert any(chr(233) + "_" + chr(937) in c["args"] for c in derived["contracts"]), derived
    mutant = judge({"artifact": {"source": header + "    return 0\n", "entry_point": node.name}}, context)
    assert not mutant["passed"], mutant
    timeout = judge({"artifact": {"source": "def f():\n    while True: pass", "entry_point": "f"}},
                    {"contracts": [{"expected": 1}], "scratch": str(root), "timeout_s": .3})
    assert not timeout["passed"] and any("timeout" in e for e in timeout["evidence"]), timeout
    denied = judge({"artifact": {"source": "import socket\ndef f(): return 1", "entry_point": "f"}},
                   {"contracts": [{"expected": 1}], "scratch": str(root)})
    assert not denied["passed"] and "unsupported import" in str(denied["evidence"]), denied
    assert not judge(None, None)["passed"]
    assert fingerprint("def a(x):\n return x+1") == fingerprint("def b(y):\n return y+1")
    # judges/__init__.py imports stdlib math; import the plugin by full name.
    math_judge = importlib.import_module("grant_agent.options_engine.judges.math")
    math_proof = math_judge.self_check(root)
    from grant_agent.manual_check_proof import require
    manual_checks = []
    for key in ("authored", "math", "derived"):
        marker = "options-judges-" + key + ".txt"
        (root / marker).write_text(key + "=verified\n", encoding="utf-8", newline="\n")
        content = (root / marker).read_text(encoding="utf-8")
        manual_checks.append(require("options-judges", "verification", key, {"content": content},
                                     misses=({"content": "in-progress\n"}, {"content": ""}, {"content": key + "=failed\n"}),
                                     root=root, tool="workspace.read", args={"path": marker}))
    cases = ["authored-three-algorithms", "evolver-measured-front", "automatic-derived-goldens",
             "authored-loop-table-mining", "incumbent-no-caller-cases", "drifting-overlay-rejected",
             "incorrect-code-rejected", "timeout-child-reaped", "network-import-denied",
             "bad-input-fails-closed", "rename-copy-detected", "math-three-methods"]
    return _save(root, "self-check", {"ok": True, "cases": cases, "count": len(cases),
                 "authored": ranked, "standalone": standalone, "derived": derived, "math": math_proof, "manualChecks": manual_checks,
                 "failures": {"mutant": mutant, "timeout": timeout, "denied": denied}})


# What a calculation, its measurement and a late import of the library do. Any other audited action is refused.
_AUDIT_ALLOWED = {"compile", "exec", "import", "marshal.loads", "object.__getattr__", "object.__setattr__", "object.__delattr__",
                  "sys._getframe", "sys._getframemodulename", "builtins.id", "time.sleep", "_thread.start_new_thread",
                  "_thread.start_joinable_thread", "sys.unraisablehook", "sys.excepthook",
                  "cpython.PyInterpreterState_Clear", "cpython._PySys_ClearAuditHooks"}
# Parts of Python that open files, start programs or run a second Python without telling this one.
_NATIVE = {"ctypes", "_ctypes", "_posixsubprocess", "_winapi", "_overlapped", "_interpreters", "_interpchannels", "_interpqueues",
           "_xxsubinterpreters", "_xxinterpchannels", "_dbm", "_gdbm", "dbm", "readline", "_socket", "_ssl", "_sqlite3", "_posixshmem",
           "_multiprocessing", "fcntl", "mmap", "msvcrt", "_msi", "_wmi", "winreg", "_scproxy", "_curses", "_tkinter", "pty", "syslog", "nis"}
# These raise no audit event of their own on every system.
_NO_EVENT = ("kill", "killpg", "mkfifo", "mknod", "fork", "forkpty", "posix_spawn", "posix_spawnp", "popen", "abort", "chroot",
             "setuid", "setgid", "write", "writev", "pwrite", "pwritev", "sendfile", "copy_file_range", "dup2", "ptrace")


def _close_the_worker(output):
    """From here on this process calculates; the one file it may write is its answer."""
    def refuse(*args, **kwargs):
        raise PermissionError("Isolated worker denied this action")
    for name in ("posix", "nt", "os"):
        module = sys.modules.get(name)
        for key in _NO_EVENT if module else ():
            if hasattr(module, key):
                setattr(module, key, refuse)
    for name, key in (("_posixsubprocess", "fork_exec"), ("subprocess", "_fork_exec")):
        if name in sys.modules:
            setattr(sys.modules[name], key, refuse)
    sys.dont_write_bytecode = True
    real, normal, separator = os.path.realpath, os.path.normcase, os.sep
    answer = normal(real(output))
    library = tuple(normal(real(folder)) for folder in dict.fromkeys([os.path.dirname(os.__file__), *filter(None, sys.path)]))
    # Another package of this computer may bring native code of its own; what is loaded by now stays usable.
    known = (set(sys.stdlib_module_names) | {name.split(".")[0] for name in sys.modules}) - _NATIVE
    writing = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND
    def audit(event, args):
        if event == "open":
            filename, mode, flags = args
            if isinstance(filename, (str, bytes)):
                path = normal(real(os.fsdecode(filename)))
                writes = (any(c in mode for c in "wax+") if isinstance(mode, str) else False) or bool((flags or 0) & writing)
                if path == answer or not writes and any(path.startswith(folder + separator) or path == folder for folder in library):
                    return
        elif event in {"os.listdir", "os.scandir"}:
            path = normal(real(os.fsdecode(args[0]))) if isinstance(args[0], (str, bytes)) else ""
            if any(path.startswith(folder + separator) or path == folder for folder in library):
                return
        elif event == "import":
            if str(args[0]).split(".")[0] in known:
                return
        elif event in _AUDIT_ALLOWED:
            return
        raise PermissionError("Isolated worker denied " + event)
    sys.addaudithook(audit)


def _worker_main(payload_path):
    path = Path(payload_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    # Load SymPy before enabling the policy; candidate execution remains audited.
    math_module = None
    if payload["kind"] == "math":
        import importlib.util
        spec = importlib.util.spec_from_file_location("options_math_worker", Path(__file__).with_name("math.py"))
        math_module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(math_module)
        import sympy
    if math_module or "sympy" in str(payload.get("source")):  # it loads too much to be loaded behind the closed door
        try:
            _lent("sympy")
        except ImportError:
            pass  # not installed: the source's own import says so
    _close_the_worker(path.parent / "output.json")
    try:
        random.seed(payload.get("seed", 7301))
        result = math_module._worker(payload, _namespace) if math_module else _code_worker(payload)
        encoded = json.dumps(result, allow_nan=False)
        if len(encoded) > 2_000_000:
            raise ValueError("Worker result exceeds 2 MB")
    except BaseException as exc:
        encoded = json.dumps({"error": type(exc).__name__ + ": " + str(exc)[:1000]})
    (path.parent / "output.json").write_text(encoded, encoding="utf-8")


if __name__ == "__main__" and len(sys.argv) == 3 and sys.argv[1] == "--worker":
    _worker_main(sys.argv[2])
