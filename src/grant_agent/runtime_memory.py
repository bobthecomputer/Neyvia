"""Opt-in, local-only allocation samples. Receipts contain locations and sizes, never object values."""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path
import threading
import time
import tracemalloc


def start(root: Path) -> None:
    request = root / ".agent_control" / "runtime-memory.json"
    if not request.is_file():
        return
    try:
        config = json.loads(request.read_text(encoding="utf-8"))
        destination = Path(config["directory"]).resolve()
        interval = max(30, int(config.get("intervalSeconds", 60)))
        duration = min(4 * 3600, max(60, int(config.get("durationSeconds", 3600))))
        destination.mkdir(parents=True, exist_ok=True)
    except (OSError, ValueError, KeyError, TypeError):
        return
    owned_trace = not tracemalloc.is_tracing()
    if owned_trace:
        tracemalloc.start(4)

    def sample():
        import psutil
        process = psutil.Process()
        end = time.monotonic() + duration
        sequence = 0
        try:
            while time.monotonic() < end:
                memory = process.memory_info()
                started = time.monotonic()
                snapshot = tracemalloc.take_snapshot()
                # Expensive grouping belongs to an offline reader, never to the serving process.
                target = destination / f"allocations-{os.getpid()}-{sequence % 2}.snapshot"
                temporary = target.with_suffix(".tmp")
                snapshot.dump(str(temporary))
                temporary.replace(target)
                sequence += 1
                current, peak = tracemalloc.get_traced_memory()
                retained = {}
                instant = sys.modules.get("grant_agent.laya_instant")
                if instant is not None:
                    local = instant.store(str(root))
                    retained = {"layaEffectiveEpisodes": len(local.rows), "layaArchiveVersion": local.version}
                row = {"at": time.time(), "retained": retained, "pid": os.getpid(), "rss": memory.rss,
                       "private": getattr(memory, "private", memory.vms), "traced": current, "tracedPeak": peak,
                       "snapshot": str(target),
                       "sampleSeconds": round(time.monotonic() - started, 3)}
                # No snapshot objects survive between samples; one bounded receipt per sample.
                del snapshot
                with (destination / ("allocations-" + str(os.getpid()) + ".jsonl")).open("a", encoding="utf-8") as output:
                    output.write(json.dumps(row) + "\n")
                if sequence >= 3:
                    break
                time.sleep(max(interval, 120))
        except (OSError, RuntimeError):
            pass
        finally:
            if owned_trace:
                tracemalloc.stop()

    threading.Thread(target=sample, name="runtime-memory-observer", daemon=True).start()
