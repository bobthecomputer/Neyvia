"""Compare full and window startup reads on the same read-only UI database snapshot."""
import argparse
from contextlib import closing, nullcontext
import json
from pathlib import Path
import sqlite3
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from grant_agent.ui_command_bus import UICommandBus
from grant_agent.state_recovery import database_address


def measure(path):
    samples = []
    with closing(sqlite3.connect(database_address(path.resolve()), uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        class SnapshotReader:
            def connect(self):
                return nullcontext(db)

        reader = SnapshotReader()
        for index in range(3):
            values, sample = {}, {}
            for name in (("window", "full") if index % 2 else ("full", "window")):
                start = time.perf_counter()
                values[name] = UICommandBus.snapshot(reader, window_only=name == "window")
                wire = json.dumps(values[name], ensure_ascii=False, separators=(",", ":")).encode()
                sample[name] = {"ms": round((time.perf_counter() - start) * 1000, 3),
                                "encodedBytes": len(wire), "keys": len(values[name])}
            keys = ("sessions", "projects", "image:requested", "cleanupPolicy", "transparency")
            assert values["window"] == {k: values["full"][k] for k in keys if k in values["full"]}
            samples.append(sample)
    return {"host": "local workspace database, SQLite mode=ro", "samples": samples}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-root", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = measure(args.data_root / ".agent_control" / "ui_commands.sqlite3")
    encoded = json.dumps(result, indent=2)
    if args.output:
        args.output.write_text(encoded + chr(10), encoding="utf-8")
    print(encoded)
