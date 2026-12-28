"""Compare CL projections, proof declarations and guard evidence without dispatching effects."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))
from grant_agent.cl.integration import _goal, procedure_goal
from grant_agent.cl.manuals import cl_to_manual
from grant_agent.cl.contract_sources import inventory
from neyvia_cl.expressions import _diagnostic_type, evaluate_observer_goal
from neyvia_cl.goal_compiler import compile_goal
from cl_compile_manuals import check_skill, is_skill
from cl_shadow_goals import identical


def reference_inventory():
    contracts, areas = {}, {}
    for path in sorted((REPO / "manuals/cl").glob("*.cl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("-- @proof "):
                row = json.loads(line[10:])
                if row["id"] in contracts:
                    raise ValueError("Duplicate authored proof: " + row["id"])
                contracts[row["id"]] = dict(row, source=path.relative_to(REPO).as_posix())
    for path in sorted((REPO / "config/proofs").glob("*.json")):
        if path.name == "test-inventory.json":
            continue
        data = json.loads(path.read_bytes())
        if data.get("area"):
            areas[data["area"]] = dict(data, _source=path.relative_to(REPO).as_posix())
            for row in data.get("contracts", []):
                if row["id"] in contracts:
                    contracts[row["id"]].setdefault("areas", []).append(data["area"])
    return contracts, areas


def result(call):
    try:
        return ("returned", call())
    except Exception as exc:
        return ("raised", type(exc).__name__, str(exc))


def compare_goal(source, value, *, env=None, readonly=True):
    def execute(compiled):
        calls = []
        def read(name, args, kwargs):
            calls.append((name, args, kwargs))
            if isinstance(value, Exception):
                raise value
            return value
        def permitted(name):
            calls.append(("readonly", name))
            return readonly
        def run():
            if compiled:
                return evaluate_observer_goal(source, read, permitted, env)
            return _diagnostic_type()(read, permitted, env, None).run(source)
        return result(run), calls
    return identical(execute(False), execute(True))


def skill_report(tree, manual, fixture):
    """Run the standalone CL-Skill evaluator from a specified checkout on identical local bytes."""
    import subprocess
    from grant_agent.worker_wall import strip_live
    env = strip_live(credentials=True, log=False)
    env.update(PYTHONPATH=str(tree / "src"), PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    command = [sys.executable, "-c", "from grant_agent.cl_skill import main; raise SystemExit(main())",
               "check", "--skill", str(manual), "--files", str(fixture), "--json"]
    result = subprocess.run(command, cwd=tree, env=env, capture_output=True, timeout=60,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if result.returncode not in (0, 1) or not result.stdout:
        raise RuntimeError(f"CL-Skill runner failed for {manual.name}: {result.stderr[-512:]!r}")
    return result.returncode, json.loads(result.stdout)


def replay_gate(tree, files):
    import subprocess
    from grant_agent.worker_wall import strip_live
    env = strip_live(credentials=True, log=False)
    env.update(PYTHONDONTWRITEBYTECODE="1", PYTHONIOENCODING="utf-8")
    call = subprocess.run([sys.executable, str(REPO / "scripts/cl_shadow_goals.py"), "--source-tree", str(tree)],
                          input=json.dumps([str(path) for path in files]), cwd=tree, env=env, encoding="utf-8",
                          capture_output=True, timeout=180, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if call.returncode:
        raise RuntimeError(f"Gate replay failed: {call.stderr[-1000:]}")
    return json.loads(call.stdout)


def live_summary(root, expected, report, failure, original=None):
    """Recover individual receipts even when the supervisor cannot finish its final manual pass."""
    proof_dir = root / ".agent_control/proofs"
    runs = [*proof_dir.glob("x-*"), *proof_dir.glob("scratch/*")]
    if len(runs) != 1:
        raise ValueError(f"Expected one isolated proof run, found {len(runs)}")
    verdicts = {}
    files = sorted(runs[0].glob("*/contract-receipt.json"))
    for path in files:
        row = json.loads(path.read_bytes())
        verdicts[row["area"]] = row.get("status", "passed" if row.get("ok") else "failed")
    traces = [json.loads(p.read_bytes()) for p in (root / ".agent_control/cl-differential").glob("*.json")]
    traced = {row["area"] for row in traces}
    missing = sorted(expected - verdicts.keys())
    issues = []
    if missing:
        issues.append("Missing area receipts: " + ", ".join(missing))
    missing_traces = sorted(expected - traced)
    if missing_traces:
        issues.append("Missing worker comparisons: " + ", ".join(missing_traces))
    if failure:
        issues.append(failure)
    if not report:
        issues.append("No completed manual self-check report")
    elif not report.get("sourceStable"):
        issues.append("Proof inputs changed during this run")
    differences = [dict(area=r["area"], **m) for r in traces for m in r["mismatches"]]
    compared = 0
    outcome_errors = {}
    if original:
        old, new = replay_gate(original.resolve(), files), replay_gate(REPO, files)
        for area in sorted(old.keys() | new.keys()):
            if identical(old.get(area), new.get(area)):
                compared += 1
                if "raised" in new[area]:
                    outcome_errors[area] = {"type": new[area]["raised"], "reason": new[area]["reason"]}
            else:
                differences.append(dict(area=area, mismatch="gate verdict, reason or evidence"))
    return dict(areas=verdicts, replayedAreaOutcomes=compared, matchingOutcomeErrors=outcome_errors, manualRows=len(report.get("manualSelfChecks", [])) if report else None,
                guardComparisons=sum(r["compared"] for r in traces), incomplete=issues,
                mismatches=differences)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--receipt", type=Path)
    parser.add_argument("--reference-tree", "--skill-reference-tree", dest="reference_tree", type=Path,
                        help="Original checkout for native CL-Skill checks and gate verdicts on collected area receipts")
    parser.add_argument("--skill-fixture", type=Path, default=REPO / "web/src/neyvia/next/nxThemes.css",
                        help="Same local artifact for both standalone skill evaluators")
    parser.add_argument("--proof-reports", type=Path, nargs=2, metavar=("REFERENCE", "COMPILED"),
                        help="Also compare every area's raw result, including case evidence and failure reasons")
    parser.add_argument("--live-root", type=Path, help="Run all proof adapters and manuals with lockstep goal evaluation in a new scratch folder")
    parser.add_argument("--collect-root", type=Path, help="Inspect receipts from one interrupted live run")
    parser.add_argument("--fixture-ports", type=int, nargs=6, default=list(range(48871, 48877)),
                        metavar="PORT", help="Six assigned fixture ports from one reviewed gate block")
    parser.add_argument("--timeout", type=int, default=7200, help="Total live proof wall budget")
    parser.add_argument("--area", action="append", help="Limit live execution to named areas")
    args = parser.parse_args()
    errors = []
    contracts, areas = reference_inventory()
    compiled, manifests = inventory(REPO)
    if not identical(list(contracts.items()), list(compiled.items())):
        errors.append("authored contract inventory")
    for area in areas.keys() | manifests.keys():
        if not identical(areas.get(area), manifests.get(area)):
            errors.append("area " + area)
    from grant_agent.neyvia_manuals import records, document, verified_local_seal, install_guard_images
    from neyvia_cl.goal_compiler import source_key
    install_guard_images()
    sealed = verified_local_seal().get("guardPrograms", {})
    linked = set()
    index = {row["id"]: row for row in records()}
    total = skills = skill_cases = goals = procedures = executions = 0
    for path in sorted((REPO / "manuals/cl").glob("*.cl")):
        if is_skill(path):
            check_skill(path)
            if args.reference_tree:
                fixture = args.skill_fixture.resolve()
                old = skill_report(args.reference_tree.resolve(), path, fixture)
                new = skill_report(REPO, path, fixture)
                if not identical(old, new):
                    errors.append("CL-Skill verdict or evidence: " + path.name)
                skill_cases += len(old[1]["results"])
            skills += 1
            continue
        manual = cl_to_manual(path.read_text(encoding="utf-8"))
        total += 1
        if not identical(manual, document(index[manual["id"]])[1]):
            errors.append(str(path))
        for chapter in manual["chapters"].values():
            for name, check in chapter["checks"].items():
                source = _goal(check)
                goals += 1
                if source_key(source) in sealed:
                    linked.add(source_key(source))
                for value, readonly in (({}, True), (None, True), (check["expect"].get("value"), True),
                                        (RuntimeError("observer unavailable"), True), ({}, False)):
                    if not compare_goal(source, value, readonly=readonly):
                        errors.append(f"{path.name} {name}: {source}")
                    executions += 1
            for name, procedure in chapter["procedures"].items():
                source = procedure_goal(chapter, procedure)
                if source:
                    procedures += 1
                    if source_key(source) in sealed:
                        linked.add(source_key(source))
                    for value in (None, {}, RuntimeError("observer unavailable")):
                        if not compare_goal(source, value):
                            errors.append(f"{path.name} procedure {name}: {source}")
                        executions += 1
    for source in ("obs().absent == 3", "obs().absent == None", "matches(obs(), s)",
                   "obs()[key]['v'] == 3", "obs().value < 4 < 7", "False and write()",
                   "[x for x in obs() if x] == [1, 2]", "obs( **x )", "a[", "v.__private",
                   "obs() and (k or False)", "not obs()"):
        for value in (None, {}, {"value": 2}, [1, 2]):
            if not compare_goal(source, value, env={"s": {"type": "object"}, "key": "value", "k": True}):
                errors.append(source)
            executions += 1
    outcome_areas = 0
    if args.proof_reports:
        left, right = (json.loads(p.read_bytes()) for p in args.proof_reports)
        old, new = ({row["area"]: row for row in report["areas"]} for report in (left, right))
        for area in sorted(areas.keys() | old.keys() | new.keys()):
            if area not in old or area not in new:
                errors.append("missing proof run: " + area)
            elif not identical(old[area], new[area]):
                errors.append("proof verdict or evidence: " + area)
            else:
                outcome_areas += 1
        if not identical(left["manualSelfChecks"], right["manualSelfChecks"]):
            errors.append("manual runtime verdicts or evidence")
    live = None
    if args.live_root:
        import os
        from grant_agent.proof_verifier import ADAPTERS, RUNNERS, run_verification
        from grant_agent.proof_ports import configure_ports
        # The existing proof supervisor creates separate homes and brokers for each worker.
        root = args.live_root.resolve()
        root.mkdir(parents=True, exist_ok=False)
        traces = root / ".agent_control/cl-differential"
        traces.mkdir(parents=True)
        os.environ["NEYVIA_CL_DIFFERENTIAL"] = "1"
        ports = set(args.fixture_ports)
        if len(ports) != 6 or not (ports <= set(range(48871, 48890)) or ports <= set(range(49081, 49090))):
            parser.error("--fixture-ports needs six distinct ports in one reviewed gate block")
        configure_ports(args.fixture_ports)
        failure = None
        try:
            finished = run_verification(root, areas=args.area, timeout_seconds=args.timeout)
        except RuntimeError as exc:
            failure, finished = str(exc), None
        live = live_summary(root, set(args.area or (set(ADAPTERS) | set(RUNNERS))), finished, failure, args.reference_tree)
    elif args.collect_root:
        from grant_agent.proof_verifier import ADAPTERS, RUNNERS
        root = args.collect_root.resolve()
        latest = root / ".agent_control/proofs/latest.json"
        finished = json.loads(latest.read_bytes()) if latest.is_file() else None
        live = live_summary(root, set(args.area or (set(ADAPTERS) | set(RUNNERS))), finished, None, args.reference_tree)
    if live:
        errors.extend(live["mismatches"])
        if not args.area:
            live["unregisteredManifestAreas"] = sorted(set(areas) - set(ADAPTERS) - set(RUNNERS))
            if live["unregisteredManifestAreas"]:
                live["incomplete"].append("Manifest areas outside the proof verifier registry")
    report = dict(manuals=total, skills=skills, skillChecksCompared=skill_cases, guards=goals, procedureGoals=procedures, guardComparisons=executions,
                  persistedGuardsCompared=len(linked), live=live, contracts=len(contracts), manifestAreas=len(areas), outcomeAreasCompared=outcome_areas,
                  mismatches=errors, cache=str(compile_goal.cache_info()))
    if args.receipt:
        args.receipt.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report))
    return bool(errors or live and live["incomplete"])


if __name__ == "__main__":
    raise SystemExit(main())
