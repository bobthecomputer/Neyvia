"""Compare the actual LAYA refinement loop on a saved asset design, not Blender time."""
import argparse
import hashlib
import json
import platform
import statistics
import subprocess
import time
import types
from pathlib import Path


def compare(design, baseline, rounds):
    root = Path(__file__).resolve().parents[1]
    path = "src/grant_agent/scene_core/shape_program.py"
    rev = subprocess.check_output(["git", "rev-parse", "--verify", baseline + "^{commit}"], cwd=root, text=True).strip()
    previous = subprocess.check_output(["git", "show", rev + ":" + path], cwd=root)
    current = (root / path).read_bytes()
    modules = []
    for name, source in [("baseline", previous), ("candidate", current)]:
        mod = types.ModuleType(name)
        exec(compile(source, path, "exec"), mod.__dict__)
        modules.append(mod)
    raw = design.read_bytes()
    model = json.loads(raw)
    runs = []
    reference = None
    for i in range(rounds + 1):
        for j in ([0, 1] if i % 2 else [1, 0]):
            start = time.perf_counter()
            fixed, receipt = modules[j].refine(model, log=lambda _: None)
            elapsed = time.perf_counter() - start
            # Equality includes accepted geometry, rejected actions and every finding.
            result = [fixed, receipt["start"], receipt["end"],
                      [{k: v for k, v in step.items() if k not in ("at", "editSeconds")} for step in receipt["steps"]]]
            if reference is None:
                reference = result
            if result != reference:
                raise ValueError("Different findings, edits or geometry; do not claim a speed win")
            if i:
                runs.append(dict(round=i, arm=modules[j].__name__, seconds=elapsed, edits=len(receipt["steps"])))
    return dict(baseline=rev, candidateSha256=hashlib.sha256(current).hexdigest(),
                designSha256=hashlib.sha256(raw).hexdigest(), python=platform.python_version(),
                findings=[len(reference[1]["findings"]), len(reference[2]["findings"])],
                medianSeconds={m.__name__: statistics.median(r["seconds"] for r in runs if r["arm"] == m.__name__) for m in modules},
                steps=reference[3], runs=runs)


if __name__ == "__main__":
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("design", type=Path)
    args.add_argument("--baseline", required=True)
    args.add_argument("--rounds", type=int, default=41)
    args.add_argument("--out", type=Path, required=True)
    opts = args.parse_args()
    if opts.rounds < 1:
        args.error("--rounds must be positive")
    result = compare(opts.design, opts.baseline, opts.rounds)
    opts.out.write_text(json.dumps(result, indent=1), encoding="utf-8")
    print(result["medianSeconds"], result["findings"], len(result["steps"]), "edits")
