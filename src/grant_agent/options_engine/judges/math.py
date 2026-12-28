"""Computation-backed math judge; never treats method agreement as a formal proof.

artifact: bare str/number, {expression: str} or {answer: str/number}, optionally {source: str,
entry_point: str} computing a number/expression string with no arguments.
context: kind ('antiderivative', 'root', 'equality', 'numeric'); integrand,
equation (zero-form in variable), expected (answer expression), variable ('x'),
symbols ([names]), ranges ({symbol:[lo,hi]}), points (12), seed (7301),
atol (1e-9), rtol (1e-9), peer_answers ([expression strings]),
numeric_cases ([{point:{symbol:number}, expected:number}]) for sampled references,
scratch and timeout_s as in code.py. Expressions use arithmetic and a documented
whitelist of SymPy functions (see _expression); arbitrary Python is rejected.
judge_many compares independently computed samples; reference-free methods get
peer observations in a second pass, explicitly lower confidence.
Without a symbolic problem/reference: agreement at all seeded points with at
least one other method is required and labelled numeric-only (lower confidence).
Scores checks_passed, numeric_points, symbolic_verified are maximized;
runtime_s, peak_kib (tracemalloc incremental peak), size are minimized.
"""
from __future__ import annotations

import ast
import importlib.util
import json
import math
from pathlib import Path
import random
import time
import tracemalloc


def _expression(value, symbols):
    import sympy as sp
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError("answer must be an expression string or finite number")
    text = str(value)
    if len(text) > 16_000:
        raise ValueError("expression exceeds 16000 characters")
    names = {n: getattr(sp, n) for n in ("sin", "cos", "tan", "asin", "acos", "atan", "sinh", "cosh",
             "exp", "log", "sqrt", "Abs", "Rational", "Integer", "Float", "sign", "erf", "gamma")}
    names.update({"pi": sp.pi, "E": sp.E, **symbols})
    allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
               ast.Pow, ast.Mod, ast.UAdd, ast.USub, ast.Call, ast.Name, ast.Load, ast.Constant)
    for node in ast.walk(ast.parse(text, mode="eval")):
        if not isinstance(node, allowed):
            raise ValueError("unsupported expression syntax: " + type(node).__name__)
        if isinstance(node, ast.Name) and node.id not in names:
            raise ValueError("undeclared expression name: " + node.id)
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.func.id in symbols):
            raise ValueError("expression calls must name an allowed SymPy function")
        if isinstance(node, ast.Constant) and (isinstance(node.value, bool) or not isinstance(node.value, (int, float))):
            raise ValueError("expression constants must be numbers")
    result = sp.sympify(text, locals=names)
    if not isinstance(result, sp.Expr) or result.has(sp.nan, sp.zoo, sp.oo, -sp.oo):
        raise ValueError("expression must be a finite scalar")
    return result


def _number(expression, substitutions, sp):
    value = complex(sp.N(expression.subs(substitutions), 50))
    if not math.isfinite(value.real) or not math.isfinite(value.imag):
        raise ValueError("non-finite numeric result")
    return value


def _worker(payload, namespace_factory):
    import sympy as sp
    context, artifact = payload["context"], payload["artifact"]
    kind = context.get("kind") or ("antiderivative" if "integrand" in context else
                                  "root" if "equation" in context else "equality" if "expected" in context else "numeric")
    if kind not in {"antiderivative", "root", "equality", "numeric"}:
        raise ValueError("unknown math kind: " + str(kind))
    variable = context.get("variable", "x")
    names = list(dict.fromkeys([variable, *context.get("symbols", [])]))
    if any(not isinstance(n, str) or not n.isidentifier() or n.startswith("_") for n in names):
        raise ValueError("invalid symbol names")
    symbols = {n: sp.Symbol(n, real=True) for n in names}
    if "source" in artifact:
        namespace = namespace_factory(artifact["source"], {})
        entry = artifact.get("entry_point", artifact.get("entrypoint", "answer"))
        answer = namespace[entry]()
    else:
        answer = artifact.get("expression", artifact.get("answer"))
    expression = _expression(answer, symbols)
    seed = int(context.get("seed", 7301))
    points = max(1, int(context.get("points", 12)))
    atol, rtol = float(context.get("atol", 1e-9)), float(context.get("rtol", 1e-9))
    if not all(math.isfinite(t) and 0 <= t <= .01 for t in (atol, rtol)):
        raise ValueError("tolerances must be finite and in [0, .01]")
    peers = [_expression(p, symbols) for p in context.get("peer_answers", [])]
    numeric_cases = context.get("numeric_cases", [])
    has_reference = kind != "numeric" or bool(numeric_cases)
    evidence = ["SymPy " + sp.__version__ + "; kind=" + kind,
                "Numeric policy: points=" + str(points) + ", seed=" + str(seed) +
                ", atol=" + str(atol) + ", rtol=" + str(rtol) + "; 50-digit evaluation"]
    start = time.perf_counter()
    tracemalloc.start()
    if kind == "antiderivative":
        target = _expression(context["integrand"], symbols)
        observed = sp.diff(expression, symbols[variable])
        residual = sp.simplify(observed - target)
        evidence.append("Differentiate candidate with respect to " + variable + "; simplified residual=" + str(residual))
        comparable = observed
        peers = [sp.diff(p, symbols[variable]) for p in peers]
    elif kind == "root":
        equation = _expression(context["equation"], symbols)
        residual = sp.simplify(equation.subs(symbols[variable], expression))
        target, observed, comparable = sp.Integer(0), residual, expression
        evidence.append("Substitute candidate into equation=0; simplified residual=" + str(residual))
    elif kind == "equality":
        target = _expression(context["expected"], symbols)
        observed, comparable = expression, expression
        residual = sp.simplify(expression - target)
        evidence.append("Simplify candidate minus expected; residual=" + str(residual))
    else:
        observed, comparable, target, residual = expression, expression, None, None
    symbolic = residual == 0 if residual is not None else False
    # A nonzero symbolic residual may be numerically unresolved, but a counterexample always fails.
    rng = random.Random(seed)
    ranges = context.get("ranges", {})
    sampled, attempts, matches, peer_matches, counterexamples = [], 0, 0, [0] * len(peers), []
    while len(sampled) < points and attempts < points * 10:
        attempts += 1
        point = {}
        for name in names:
            lo, hi = ranges.get(name, [.25, 2.0])
            if not all(math.isfinite(float(v)) for v in (lo, hi)) or float(lo) > float(hi):
                raise ValueError("invalid sampling range for " + name)
            point[name] = rng.uniform(float(lo), float(hi))
        substitution = {symbols[n]: v for n, v in point.items()}
        try:
            actual = _number(observed, substitution, sp)
            reference = _number(target, substitution, sp) if target is not None else None
            comparison = _number(comparable, substitution, sp)
        except (ValueError, TypeError, OverflowError, ZeroDivisionError):
            continue
        sample_ok = reference is None or abs(actual - reference) <= atol + rtol * abs(reference)
        matches += int(sample_ok)
        if not sample_ok and len(counterexamples) < 3:
            counterexamples.append({"point": point, "actual": str(actual), "expected": str(reference),
                                    "error": abs(actual - reference)})
        for i, peer_expression in enumerate(peers):
            try:
                peer = _number(peer_expression, substitution, sp)
                peer_matches[i] += int(abs(comparison - peer) <= atol + rtol * abs(peer))
            except (ValueError, TypeError, OverflowError, ZeroDivisionError):
                pass
        sampled.append({"point": point, "value": [comparison.real, comparison.imag]})
    cases_ok = True
    for case in numeric_cases:
        substitutions = {symbols[n]: v for n, v in case.get("point", {}).items()}
        actual, expected = _number(expression, substitutions, sp), complex(case["expected"])
        ok = abs(actual - expected) <= atol + rtol * abs(expected)
        cases_ok = cases_ok and ok
        evidence.append("Numeric reference " + json.dumps(case) + (" passed" if ok else " FAILED: " + str(actual)))
    agreement = [i for i, count in enumerate(peer_matches) if count == points and len(sampled) == points]
    numeric_ok = len(sampled) == points and matches == points and cases_ok
    # Float residuals represent approximations, not exact counterproofs. Exact
    # nonconstant residuals need equals(0), since is_zero is often unknown.
    approximate = expression.has(sp.Float) or (residual is not None and residual.has(sp.Float))
    disproved = bool(residual is not None and not symbolic and not approximate and residual.equals(0) is False)
    passed = numeric_ok and not disproved and (symbolic or has_reference or bool(agreement))
    if not has_reference and not agreement:
        evidence.append("No closed form/reference and no agreeing independent method; unverified")
    evidence.extend(["Symbolic verified=" + str(symbolic),
                     "Symbolically disproved=" + str(disproved),
                     "Numeric reference matches=" + str(matches) + "/" + str(points) +
                     "; finite samples=" + str(len(sampled)) + "; attempted=" + str(attempts),
                     "Cross-method matches per peer=" + str(peer_matches) + "; agreeing peer indexes=" + str(agreement)])
    if counterexamples:
        evidence.append("FAILED numeric counterexamples: " + json.dumps(counterexamples))
    elapsed = time.perf_counter() - start
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    return {"scores": {"checks_passed": float(matches + int(symbolic)), "numeric_points": float(len(sampled)),
                       "symbolic_verified": float(symbolic), "runtime_s": float(elapsed), "peak_kib": float(peak / 1024),
                       "size": float(len(json.dumps(artifact).encode()))},
            "passed": bool(passed), "evidence": evidence,
            "dataLevel": "symbolic+numeric" if symbolic else "numeric-only",
            "answer": str(expression), "samples": sampled, "agreement": agreement,
            "memoryMeasure": "tracemalloc peak Python allocations during verification; SymPy import excluded"}


def judge(option: dict, context: dict) -> dict:
    spawned = False
    try:
        from .code import DEFAULT_SCRATCH, _failure, _run, _save, _validate
        artifact = option["artifact"]
        if type(artifact) in (str, int, float):
            artifact = {"expression": artifact}
        if not isinstance(artifact, dict):
            raise ValueError("artifact must be an object")
        if "source" in artifact:
            _validate(artifact["source"])
            entry = artifact.get("entry_point", artifact.get("entrypoint", "answer"))
            if not isinstance(entry, str) or not entry.isidentifier():
                raise ValueError("artifact.entry_point must name a function")
        accepted = {key: value for key, value in context.items() if key in {
            "kind", "integrand", "equation", "expected", "variable", "symbols", "ranges", "points", "seed",
            "atol", "rtol", "peer_answers", "numeric_cases"}}
        if importlib.util.find_spec("sympy") is None:
            raise RuntimeError("this answer was not checked: the check needs the Python package SymPy, which is not installed here")
        spawned = True
        measured = _run({"kind": "math", "artifact": artifact, "context": accepted,
                         "seed": accepted.get("seed", 7301)}, context)
        result = _failure(measured["error"]) if measured.get("error") else measured
        result["evidence"].append("Isolated python -I worker; scratch cwd; stdin DEVNULL; files, programs and network refused")
        result["directions"] = {"checks_passed": "max", "numeric_points": "max", "symbolic_verified": "max",
                                "runtime_s": "min", "peak_kib": "min", "size": "min"}
        result["workerSpawned"] = spawned
        return _save(context.get("scratch", DEFAULT_SCRATCH), "math", result)
    except BaseException as exc:
        from .code import _failed_receipt
        result = _failure(type(exc).__name__ + ": " + str(exc))
        result["workerSpawned"] = spawned
        if not spawned:
            result["evidence"].append("Parent validation refused artifact before spawning a worker")
        try:
            return _save(context.get("scratch", DEFAULT_SCRATCH), "math", result)
        except Exception:
            return _failed_receipt(type(exc).__name__ + ": " + str(exc), context, "math")


def judge_many(options, context):
    from .code import DEFAULT_SCRATCH, _save
    results = [{"id": option.get("id", ""), "judgement": judge(option, context)} for option in options]
    # Numeric-only methods need peers to be admitted. These are observations, not trusted answers.
    needs_peers = not any(k in context for k in ("integrand", "equation", "expected", "numeric_cases"))
    for i, (option, row) in enumerate(zip(options, results)) if needs_peers else []:
        peers = [r["judgement"]["answer"] for j, r in enumerate(results) if i != j and "answer" in r["judgement"]]
        if peers:
            row["judgement"] = judge(option, {**context, "peer_answers": peers})
    agreement = []
    for i, left in enumerate(results):
        for right in results[i + 1:]:
            a, b = left["judgement"], right["judgement"]
            if not (a["passed"] and b["passed"]):
                continue
            aa, bb = a.get("samples", []), b.get("samples", [])
            atol, rtol = float(context.get("atol", 1e-9)), float(context.get("rtol", 1e-9))
            agrees = bool(aa) and len(aa) == len(bb) and all(
                x["point"] == y["point"] and abs(complex(*x["value"]) - complex(*y["value"])) <=
                atol + rtol * abs(complex(*y["value"])) for x, y in zip(aa, bb))
            agreement.append({"left": left["id"], "right": right["id"], "agrees": agrees, "points": len(aa)})
    return _save(context.get("scratch", DEFAULT_SCRATCH), "math-methods", {
        "results": results, "agreement": agreement})


rank = judge_many


def self_check(scratch):
    """CL proof: integrate x*sin(x) by parts, a symbolic solver, and a wrong sign."""
    from .code import _save
    options = [
        {"id": "by-parts", "domain": "math", "lens": "integration by parts",
         "artifact": {"expression": "sin(x)-x*cos(x)"}},
        {"id": "symbolic-integrator", "domain": "math", "lens": "symbolic integration",
         "artifact": {"source": 'import sympy as sp\ndef answer():\n    x=sp.Symbol("x", real=True)\n    return str(sp.integrate(x*sp.sin(x), x))',
                      "entry_point": "answer"}},
        {"id": "wrong-sign", "domain": "math", "lens": "deliberately incorrect",
         "artifact": {"expression": "sin(x)+x*cos(x)"}},
    ]
    context = {"kind": "antiderivative", "integrand": "x*sin(x)", "ranges": {"x": [-3, 3]},
               "points": 12, "seed": 7301, "atol": 1e-9, "rtol": 1e-9, "scratch": str(scratch), "timeout_s": 120}
    result = judge_many(options, context)
    rows = {row["id"]: row["judgement"] for row in result["results"]}
    assert rows["by-parts"]["passed"] and rows["symbolic-integrator"]["passed"], result
    assert not rows["wrong-sign"]["passed"], result
    assert any("counterexamples" in e for e in rows["wrong-sign"]["evidence"]), result
    assert result["agreement"] and all(row["agrees"] for row in result["agreement"]), result
    # No closed-form root: independently computed candidates must satisfy the
    # actual equation, then agree; agreement alone cannot validate a wrong root.
    numeric = judge_many([
        {"id": "numeric-answer", "artifact": "0.7390851332151607"},
        {"id": "newton", "artifact": {"source": 'import math\ndef answer():\n    x=1.0\n    for _ in range(8):\n        x-=(x-math.cos(x))/(1+math.sin(x))\n    return x', "entry_point": "answer"}},
        {"id": "wrong-root", "artifact": 0.7},
    ], {"scratch": str(scratch), "kind": "root", "equation": "x-cos(x)", "points": 12, "seed": 7301, "timeout_s": 120})
    numeric_rows = {r["id"]: r["judgement"] for r in numeric["results"]}
    assert all(numeric_rows[k]["passed"] and numeric_rows[k]["dataLevel"] == "numeric-only"
               for k in ("numeric-answer", "newton")), numeric
    assert not numeric_rows["wrong-root"]["passed"] and all(a["agrees"] for a in numeric["agreement"]), numeric
    root_context = {"kind": "root", "equation": "x**2-2", "scratch": str(scratch)}
    float_root = judge({"artifact": "1.4142135623730951"}, root_context)
    assert float_root["passed"] and float_root["dataLevel"] == "numeric-only", float_root
    assert "Symbolically disproved=False" in float_root["evidence"], float_root
    wrong_float = judge({"artifact": 1.4142}, root_context)
    assert not wrong_float["passed"], wrong_float
    wrong_exact = judge({"artifact": "x*cos(x)"}, context)
    assert not wrong_exact["passed"] and "Symbolically disproved=True" in wrong_exact["evidence"], wrong_exact
    before = set(Path(scratch).glob("worker-*"))
    start = time.perf_counter()
    refused = judge({"artifact": {"source": "import os\ndef answer(): return 1"}}, root_context)
    refused_seconds = time.perf_counter() - start
    assert not refused["passed"] and refused["workerSpawned"] is False, refused
    assert set(Path(scratch).glob("worker-*")) == before
    unverified = judge({"artifact": {"expression": "42"}}, {"kind": "numeric", "scratch": str(scratch)})
    assert not unverified["passed"], unverified
    return _save(scratch, "math-self-check", {"ok": True, "methods": result, "numericOnly": numeric,
                                             "floatRoot": float_root, "wrongFloat": wrong_float, "wrongExact": wrong_exact,
                                             "parentRefusal": refused, "parentRefusalSeconds": refused_seconds,
                                             "unverified": unverified})
