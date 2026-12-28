"""Replay local Stance watches. Each output row retains the original CL batches."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import re
import shutil
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from grant_agent.stance_watch import GAME, GameWatch

POLICIES = {
    "reflex": ["when cue attack -> key Space", "when cue opening -> key w", "when cue wind -> key w"],
    "rhythm": ["when rhythm -> key Space cooldown 1500ms", "when rhythm -> key w cooldown 1100ms"],
}


def fight(index, policy, output, scratch):
    started = datetime.now(timezone.utc).isoformat()
    capture = index == 0 and policy == "reflex"
    watch = GameWatch(("benchmark", policy), scratch, 30, 120, capture)
    watch.start()
    watch.replace(POLICIES[policy])
    cursor, batches = 0, []
    while True:
        reply = watch.read(cursor, 60)
        if reply["lost"]:
            raise RuntimeError("Missed CL batches")
        batches.extend(reply["batches"])
        cursor = reply["cursor"]
        if not reply["active"] and cursor == reply["latest"]:
            break
        time.sleep(0.1)
    lines = [line for row in batches for line in row["lines"]]
    result = next((l.split('"')[1] for l in reversed(lines) if l.startswith('D result "')), "")
    hp = [int(l.split()[2]) for l in lines if l.startswith("D hp ")]
    defense = [float(re.search(r"latencyMs=([\d.]+)", l)[1]) for l in lines if l.startswith("D defense ")]
    seconds = (batches[-1]["tMs"] - batches[0]["tMs"]) / 1000 if len(batches) > 1 else 0
    data = {"pair":index + 1, "policy":policy, "rules":POLICIES[policy], "started":started,
            "gameSha256":hashlib.sha256(GAME.read_bytes()).hexdigest(),
            "watch":watch.id, "result":result, "damage":100-min(hp) if hp else None,
            "defenseLatencyMs":defense, "attacks":sum(l.startswith("D cue attack ") for l in lines),
            "seconds":seconds, "frames":reply["frames"], "batches":cursor, "lines":len(lines),
            "error":reply["error"], "transcript":batches}
    if capture and reply["capture"]:
        dest = output.parent / output.stem / "stance.webm"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(reply["capture"], dest)
        data["capture"] = dest.name
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pairs", type=int, default=10)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as log, tempfile.TemporaryDirectory(dir=args.out.parent) as tmp:
        with ThreadPoolExecutor(max_workers=2) as pool:
            for i in range(args.pairs):
                policies = list(POLICIES) if i % 2 == 0 else list(reversed(POLICIES))
                tasks = [pool.submit(fight, i, policy, args.out, Path(tmp)) for policy in policies]
                for task in tasks:
                    data = task.result()
                    print(json.dumps(data, separators=(",", ":")), file=log, flush=True)
                    print(data["pair"], data["policy"], data["result"], data["damage"], data["error"], flush=True)
                    if data["result"] not in {"win", "loss"}:
                        raise RuntimeError("Incomplete fight")


if __name__ == "__main__":
    main()
