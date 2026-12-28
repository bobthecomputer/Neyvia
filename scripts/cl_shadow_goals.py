"""Run both host guard evaluators against the exact same live observer reads in a proof worker."""
from __future__ import annotations

import atexit
from copy import deepcopy
import json
import os
from pathlib import Path


def identical(left, right):
    """Compare evidence with its types. Python otherwise treats True, 1 and 1.0 as equal."""
    if type(left) is not type(right):
        return False
    if isinstance(left, dict):
        return ({(type(k), k) for k in left} == {(type(k), k) for k in right}
                and all(identical(value, right[k]) for k, value in left.items()))
    if isinstance(left, (list, tuple)):
        return len(left) == len(right) and all(identical(a, b) for a, b in zip(left, right))
    return left == right


def install(directory, area):
    from neyvia_cl import expressions
    from grant_agent.cl import host

    compiled = expressions.evaluate_observer_goal
    make_host = expressions._diagnostic_type()
    receipt = {"area": area, "compared": 0, "mismatches": []}
    target = Path(directory) / f"{area}-{os.getpid()}.json"

    def save():
        target.write_text(json.dumps(receipt), encoding="utf-8")

    def shadow(source, observe, readonly, environment=None, types=None):
        calls = []
        replay_env, replay_types = deepcopy((environment, types))

        def record(kind, fn):
            def call(*args):
                key = deepcopy(args)
                try:
                    value = fn(*args)
                except Exception as exc:
                    calls.append((kind, key, False, exc))
                    raise
                calls.append((kind, key, True, deepcopy(value)))
                return value
            return call

        def outcome(fn):
            try:
                return True, fn()
            except Exception as exc:
                return False, exc

        ok, value = outcome(lambda: make_host(record("observe", observe), record("permission", readonly),
                                              environment, types).run(source))
        index = 0
        def replay(kind):
            def call(*args):
                nonlocal index
                actual, key, success, result = calls[index]
                index += 1
                if not identical((kind, args), (actual, key)):
                    raise AssertionError("different callback or arguments")
                if success:
                    return deepcopy(result)
                raise result
            return call

        other_ok, other = outcome(lambda: compiled(source, replay("observe"), replay("permission"),
                                                   replay_env, replay_types))
        equal = ok == other_ok and (identical(value, other) if ok else
                                    type(value) is type(other) and str(value) == str(other))
        receipt["compared"] += 1
        if not equal or index != len(calls):
            receipt["mismatches"].append({"expression": source, "callbacks": len(calls), "consumed": index})
            save()
        if not ok:
            raise value
        return value

    expressions.evaluate_observer_goal = host.evaluate_observer_goal = shadow
    atexit.register(save)


def replay_areas(tree, files):
    """Classify immutable real observations using the selected checkout's gate and declaration inventory."""
    from concurrent.futures import ThreadPoolExecutor
    import sys
    sys.path.insert(0, str(tree / "src"))
    from grant_agent import contract_gate
    from grant_agent.contract_measurements import outcome_passes
    _, manifests = contract_gate.inventory()

    def classify(path):
        report = json.loads(Path(path).read_bytes())
        name = report["area"]
        requested = [row["id"] for row in manifests.get(name, {}).get("contracts", [])]
        try:
            if hasattr(contract_gate, "evaluate_witnesses"):
                contract_gate.evaluate_witnesses(report, requested)
            else:
                # The original worker kept these calls inline after _run_area.
                if not outcome_passes(report):
                    report.update(ok=False)
                missing = sorted(set(requested) - contract_gate.witnessed_contracts(report))
                if missing:
                    report.update(ok=False, missingWitnesses=missing)
        except Exception as error:
            # Outcome exceptions from older area formats are evidence too.
            return name, {"raised": type(error).__name__, "reason": str(error), "evidence": report}
        return name, {"returned": report}

    with ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(classify, files))


if __name__ == "__main__":
    import argparse
    import sys
    parser = argparse.ArgumentParser(description="Replay gate verdicts on real saved area receipts")
    parser.add_argument("--source-tree", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(replay_areas(args.source_tree.resolve(), json.load(sys.stdin))))
