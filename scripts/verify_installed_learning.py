"""Exercise a real RSI cycle and retained-recipe retest in a disposable workspace."""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "src"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
    os.environ.pop("NEYVIA_UI_BACKEND_URL", None)
    from grant_agent import evolver_cycle
    from grant_agent.neyvia_evolver import state

    with tempfile.TemporaryDirectory(prefix="neyvia-installed-rsi-") as directory:
        root = Path(directory)
        backend = root / "bundled-code"
        # Execute the real bundler seam. Load its copied engine module so judge
        # source lookup and subprocess execution use the installed layout.
        staged = subprocess.run(["node", "--input-type=module", "-e",
            "import {stageEvolverCore} from './scripts/stage_evolver_core.mjs'; console.log(JSON.stringify(stageEvolverCore(process.cwd(), process.argv[1])))",
            str(backend)], cwd=REPO, capture_output=True, text=True, check=True,
            **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        # The cycle below runs from this checkout, whose engine is the development build.
        subprocess.run(["cargo", "build", "--locked", "--manifest-path", "rust/evolver-core/Cargo.toml"], cwd=REPO,
            capture_output=True, text=True, check=True, **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}))
        engine_file = backend / "src/grant_agent/evolver_core.py"
        engine_file.parent.mkdir(parents=True)
        shutil.copyfile(REPO / "src/grant_agent/evolver_core.py", engine_file)
        spec = importlib.util.spec_from_file_location("grant_agent.staged_evolver_core", engine_file)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        engine = module.EvolverEngine(root / "bundled-layout/evolver.sqlite3")
        panels = [{"id": str(p), "items": [{"id": f"{p}-{i}"} for i in range(4)]} for p in range(4)]
        engine.establish_domain("installed-layout", judges=[engine_file], panels=panels,
                                objectives={"score": {"direction": "max"}}, promotion={"min_pairs": 4}, hard_gates=["authority"])
        genome = engine.register_genome("installed-layout", {"kind": "text", "text": "real bundled binary"})
        assert genome["id"]
        request_id = "installed-worker-fixed-code-verification"
        started = evolver_cycle.begin(root, {"domain": "manual_json_local_v1", "requestId": request_id, "maxTrials": 1})
        deadline = time.monotonic() + 180
        while True:
            result = evolver_cycle.inspect(root, request_id)
            if result["cycle"]["state"] in {"completed", "blocked"}:
                break
            if time.monotonic() > deadline:
                raise TimeoutError("Disposable RSI cycle did not finish")
            time.sleep(.5)
        assert result["cycle"]["state"] == "completed", result
        assert result["cycle"]["decision"] == "retain_candidate", result
        source = root / "notes.manual.json"
        shutil.copyfile(REPO / "manuals/notes.manual.json", source)
        retest = evolver_cycle.apply(root, request_id, "notes.manual.json", "fresh-manual-retest")
        assert retest["exactSemantics"] and retest["compiledRoundtrip"], retest
        assert retest["tokensAfter"] < retest["tokensBefore"], retest
        current = state(root, "manual_json_local_v1")
        value = {"schema": "neyvia.installed-learning-verification.v1",
                 "boundary": "Fixed code in a disposable workspace; not the installed app or filmed evidence",
                 "bundledCore": json.loads(staged.stdout), "bundledEngineGenome": genome,
                 "started": started, "result": result, "state": current, "retest": retest}
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"state": result["cycle"]["state"], "decision": result["cycle"]["decision"],
                          "tokensBefore": retest["tokensBefore"], "tokensAfter": retest["tokensAfter"],
                          "output": str(args.output)}))


if __name__ == "__main__":
    main()
