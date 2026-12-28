"""Start, stop and prove walled workers: their own state folder, port and a stripped environment.

  python scripts/walled_service.py start <name> --root <folder> --static <built web folder> [--port N]
  python scripts/walled_service.py stop <name> --root <folder>
  python scripts/walled_service.py probe [--root <parent state folder>]

`start` runs the web backend hidden from the folder, on a free port in 48910-48990, with nothing in its
environment that points at the running Neyvia. `stop` ends only the process it recorded. `probe` starts a child
the way test and proof workers are started, shows what the child can see, lets it try to write to the state
folder its environment names, and shows that the parent's state files did not change.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from grant_agent import worker_wall  # noqa: E402

CHILD = r"""
import json, os, pathlib
root = os.environ.get("NEYVIA_UI_STATE_ROOT", "")
names = sorted(k for k in os.environ if k.startswith(("NEYVIA_", "FLUXIO_", "NX_")) or k.endswith(("_API_KEY", "_TOKEN")))
wrote = None
if root:
    target = pathlib.Path(root) / ".neyvia" / "wall-probe.txt"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("written by the probe child", encoding="utf-8")
    wrote = str(target)
print(json.dumps({"stateRoot": root, "backend": os.environ.get("NEYVIA_UI_BACKEND_URL"), "names": names, "wrote": wrote}))
"""


def _digest(folder: Path) -> dict:
    out = {}
    if folder.is_dir():
        for path in sorted(folder.rglob("*")):
            if path.is_file() and path.suffix in {".json", ".sqlite3", ".jsonl", ".txt"} and "walled-probe" not in str(path) and path.name != "wall-log.jsonl":
                try:
                    out[str(path.relative_to(folder))] = hashlib.sha256(path.read_bytes()).hexdigest()[:12]
                except OSError:
                    pass
    return out


def probe(parent_root: Path) -> int:
    parent_state = parent_root / ".neyvia"
    before = _digest(parent_state)
    # The parent as the service sees itself: its own folder and its own address in the environment.
    parent_env = dict(os.environ, NEYVIA_UI_STATE_ROOT=str(parent_root), NEYVIA_UI_BACKEND_URL="http://127.0.0.1:48406",
                      NEYVIA_RUN_ID="parent-run", NEYVIA_PROOF_ROOT=str(parent_root / "proof"))
    child_root = Path(tempfile.mkdtemp(prefix="walled-probe-", dir=str(parent_root / ".neyvia")))
    results = {}
    for label, env in (("inherits everything (before)", parent_env),
                       ("walled (now)", worker_wall.walled_env(parent_env, state_root=child_root, port=worker_wall.free_ports(1)[0], site="probe"))):
        run = subprocess.run([sys.executable, "-c", CHILD], env=env, capture_output=True, text=True, timeout=60)
        results[label] = json.loads(run.stdout.strip().splitlines()[-1]) if run.returncode == 0 else {"error": run.stderr[-300:]}
    # The "before" child just wrote into the parent's folder, which is the leak this prevents; clean up our own probe file.
    marker = parent_state / "wall-probe.txt"
    leaked = marker.is_file()
    marker.unlink(missing_ok=True)
    after = _digest(parent_state)
    changed = sorted(name for name in set(before) | set(after) if before.get(name) != after.get(name))
    print("Parent state folder:", parent_root)
    for label, row in results.items():
        print(f"\nChild that {label}:")
        print("  state folder it was given:", row.get("stateRoot") or "(none)")
        print("  address it was given:", row.get("backend") or "(none)")
        print("  names it could see:", ", ".join(row.get("names", [])) or "(none)")
        print("  file it wrote:", row.get("wrote") or "(none)")
    walled = results["walled (now)"]
    inside = str(walled.get("wrote") or "").lower().startswith(str(child_root).lower())
    print(f"\nWithout the wall the child wrote into the parent's folder: {'yes' if leaked else 'no'}.")
    print(f"The walled child wrote only inside its own folder: {'yes' if inside else 'NO'}.")
    print(f"Parent state files that changed because of the walled child: {changed or 'none'}.")
    print("Names still pointing at the parent in the walled child's environment:",
          worker_wall.leaks(worker_wall.walled_env(parent_env, state_root=child_root), child_root) or "none")
    return 0 if inside and not changed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    start = sub.add_parser("start")
    start.add_argument("name")
    start.add_argument("--root", required=True)
    start.add_argument("--static", required=True)
    start.add_argument("--port", type=int)
    stop = sub.add_parser("stop")
    stop.add_argument("name")
    stop.add_argument("--root", required=True)
    one = sub.add_parser("probe")
    one.add_argument("--root", default=os.environ.get("NEYVIA_UI_STATE_ROOT") or str(Path.cwd()))
    args = parser.parse_args()
    if args.command == "start":
        print(json.dumps(worker_wall.start_service(args.root, name=args.name, static_root=args.static, port=args.port)))
        return 0
    if args.command == "stop":
        print(json.dumps(worker_wall.stop_service(args.root, args.name)))
        return 0
    root = Path(args.root).resolve()
    if root == Path(os.environ.get("NX_MAIN_TREE", r"C:/Users/user/Projects/Neyvia")).resolve():
        # The "before" child writes a file into the folder it is given; never let that be the running Neyvia.
        print("Refused: " + str(root) + " is the running Neyvia. Give the probe a folder of your own with --root.")
        return 2
    return probe(root)


if __name__ == "__main__":
    raise SystemExit(main())
