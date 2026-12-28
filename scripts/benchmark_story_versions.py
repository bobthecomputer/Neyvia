"""Compare the complete run-view build at this branch's base with versioned history.

Uses disposable normalized input, no provider, installed app or service port.
The baseline modules are loaded from git into a separate process.
"""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / ".agent_control/proofs/story-version-benchmark"
os.environ["NEYVIA_UI_STATE_ROOT"] = str(ROOT)
sys.path.insert(0, str(REPO / "src"))


def measure(baseline=None):
    if baseline:
        for name in ("connected_story_store", "connected_run_view"):
            source = subprocess.check_output(["git", "show", f"{baseline}:src/grant_agent/{name}.py"], cwd=REPO)
            path = ROOT / f"baseline-{name}.py"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(source)
            spec = importlib.util.spec_from_file_location(f"grant_agent.{name}", path)
            module = importlib.util.module_from_spec(spec)
            sys.modules[spec.name] = module
            spec.loader.exec_module(module)
    from grant_agent import connected_run_view as view
    from grant_agent import connected_story_store as store
    rows = [{"id": f"item-{i}", "seq": i, "kind": "assistant" if i % 100 == 0 else "tool",
             "data": {"text": f"Progress {i}.", "command": "rg Story", "output": "found", "status": "ok"}} for i in range(20000)]
    class Broker:
        def read(self, _, **kwargs):
            # Seed the same complete 20k snapshot once; later reads use a bounded tail.
            return {"items": rows if not getattr(self, "read_once", False) else rows[-200:], "hasEarlier": False}
    broker = Broker()
    def timed(fn):
        start = time.perf_counter()
        result = fn()
        return result, (time.perf_counter() - start) * 1000
    cold_view, cold = timed(lambda: view.build(broker, ROOT, "chat"))
    broker.read_once = True
    warm = [timed(lambda: view.build(broker, ROOT, "chat"))[1] for _ in range(12)]
    items = view._history(broker, "chat", 20000)[0]
    publish = [timed(lambda: store.publish(broker, ROOT, "chat", items, [], True))[1] for _ in range(12)]
    return {"coldBuildMs": round(cold, 3), "warmBuildMedianMs": round(statistics.median(warm), 3),
            "unchangedStoryMedianMs": round(statistics.median(publish), 3),
            "storyBytes": len(json.dumps(cold_view["story"]).encode())}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker", action="store_true")
    parser.add_argument("--baseline")
    args = parser.parse_args()
    if args.worker:
        print(json.dumps(measure(args.baseline)))
    else:
        base = args.baseline or "49b4c73c3cb0e03a2905f6b7fc6aa2842492405b"
        def run(*extra):
            return json.loads(subprocess.check_output([sys.executable, __file__, "--worker", *extra], cwd=REPO))
        result = {"items": 20000, "baselineCommit": base, "baseline": run("--baseline", base), "current": run(),
                  "scope": "Full run-view build with a normalized 20k-item initial page and bounded 200-item rereads; no provider I/O or media files"}
        path = REPO / "docs/proof/chat-story/version-media/cache-checks.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(result))
