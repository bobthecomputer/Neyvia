"""Measure Story's incremental index and warm page reads on disposable input."""
import json
import os
from pathlib import Path
import sys
import time

REPO = Path(__file__).resolve().parents[1]
ROOT = REPO / ".agent_control/proofs/chat-story-cache"
os.environ["NEYVIA_UI_STATE_ROOT"] = str(ROOT)
sys.path.insert(0, str(REPO / "src"))
from grant_agent.connected_story_store import publish, read


class Broker:
    def _host_check(self, _):
        pass


def timed(operation):
    start = time.perf_counter()
    result = operation()
    return result, round((time.perf_counter() - start) * 1000, 3)


broker = Broker()
rows = [{"id": f"item-{i}", "seq": i, "kind": "assistant" if i % 2 == 0 else "tool",
         "data": {"text": f"Progress {i}.", "command": "rg " + "x" * 1197, "output": "y" * 1600, "exitCode": 0}} for i in range(20000)]
summary, cold = timed(lambda: publish(broker, ROOT, "chat", rows, [], True))
read(broker, ROOT, "chat", {"offset": 0})  # Prime Python imports, as the running service already does.
_, unchanged = timed(lambda: publish(broker, ROOT, "chat", rows, [], True))
rows.extend([{"id": "new-progress", "kind": "assistant", "data": {"text": "The next milestone is ready."}},
             {"id": "new-tool", "kind": "tool", "data": {"command": "rg next", "output": "first", "status": "running"}}])
_, append = timed(lambda: publish(broker, ROOT, "chat", rows, [], True))
rows[-1]["data"].update(output="finished", status="ok", exitCode=0)
_, update = timed(lambda: publish(broker, ROOT, "chat", rows, [], True))
times = [timed(lambda: read(broker, ROOT, "chat", {"offset": offset}))[1] for offset in range(0, 10000, 500)]
result = {"items": 20000, "moments": summary["count"], "summaryBytes": len(json.dumps(summary).encode()),
          "initialPublishMs": cold, "unchangedPublishMs": unchanged, "appendTwoItemsMs": append,
          "updateLastToolMs": update, "warmPageMedianMs": sorted(times)[len(times) // 2], "warmPageMaxMs": max(times),
          "scope": "Story index and page reads; excludes the rest of the run-view build"}
target = REPO / "docs/proof/chat-story/followups/cache-checks.json"
target.parent.mkdir(parents=True, exist_ok=True)
target.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
print(json.dumps(result))
