"""Run the real store startup contracts with disposable, explicitly isolated state."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]


def main():
    os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
    os.environ.pop("NEYVIA_UI_BACKEND_URL", None)
    parser = argparse.ArgumentParser()
    parser.add_argument("--baseline", help="Run the actual source from this Git ref for comparison")
    parser.add_argument("--store-only", action="store_true", help="Compare store contracts without the SDK generator's local JavaScript toolchain")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    output.relative_to((REPO / ".agent_control/proofs").resolve())
    with tempfile.TemporaryDirectory(prefix="neyvia-marketplace-startup-") as temporary:
        temporary = Path(temporary)
        code = REPO
        if args.baseline:
            if args.baseline.startswith("-"):
                parser.error("The baseline must be a Git ref")
            archive = temporary / "main.zip"
            subprocess.run(["git", "archive", "--format=zip", "--output", str(archive), args.baseline,
                            "src/grant_agent", "config", "apps", "manuals", "packages/neyvia-sdk", "web/src"],
                           cwd=REPO, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            code = temporary / "baseline"
            with zipfile.ZipFile(archive) as package:
                package.extractall(code)
        sys.path.insert(0, str(code / "src"))
        from grant_agent.ui_command_bus import state_root
        from grant_agent import proofs_store
        scratch = temporary / "cases"
        assert state_root(scratch / "bundled") == (scratch / "bundled").resolve(), "UI state escaped the scratch root"
        if args.store_only:
            cases = []
            for identity, contract, function, folder in (
                ("store.bundled", "store.bundled-mod.switch", proofs_store.check_bundled, "bundled"),
                ("store.rollback", "store.rollback.saved-copy", proofs_store.check_rollback, "rollback"),
                ("store.broken", "store.broken-mod.isolated", proofs_store.check_broken, "broken"),
                ("store.module-map", "store.module-map.own-words", proofs_store.check_module_map, None),
            ):
                call_args = []
                if folder:
                    root = scratch / folder
                    root.mkdir(parents=True, exist_ok=True)
                    call_args.append(root)
                proofs_store.checked(cases, identity, contract, function, *call_args)
            result = {"ok": all(case["ok"] for case in cases), "cases": cases, "scope": "Four store contracts only; excludes SDK generation"}
        else:
            result = proofs_store.self_check(scratch)
        result["sourceRef"] = args.baseline or "working tree"
        result["sourceCommit"] = subprocess.check_output(
            ["git", "rev-parse", args.baseline or "HEAD"], cwd=REPO, text=True).strip()
        result["stateBoundary"] = "Temporary directory; inherited UI state root and backend URL removed"
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result))
        return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
