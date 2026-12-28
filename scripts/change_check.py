"""Check a change by itself: fast checks first, slow ones only where it touched, one plain line at the end.

    python scripts/change_check.py HEAD~1..HEAD                  # fast checks of the last commit
    python scripts/change_check.py HEAD~1..HEAD --port 48412     # plus the touched journeys and the visual check
    python scripts/change_check.py --plan HEAD~3..HEAD           # what would run and what would be skipped

Never point --port at 47881. Off switches: NEYVIA_CHANGE_CHECKS=0, NEYVIA_JOURNEY_CHECK=0, NEYVIA_VISUAL_CHECK=0.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from grant_agent import change_checks  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("change", nargs="?", default="HEAD~1..HEAD", help="a commit range, or one commit (compared with the working tree)")
    parser.add_argument("--port", type=int, help="a scratch service for the slow checks (never 47881)")
    parser.add_argument("--chat", default="", help="the chat the visual check opens on the chat screen")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--plan", action="store_true", help="only say what would run")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--keep-going", action="store_true", help="run the slow checks even when a fast one failed")
    args = parser.parse_args()
    if args.port == 47881:
        parser.error("change checks never run against the live service on 47881")
    since, _, until = args.change.partition("..")
    files = change_checks.changed_files(since, until or None)
    if args.plan:
        chosen = change_checks.plan(files)
        chosen.pop("jobs", None)
        print(json.dumps(chosen, indent=1))
        return 0
    report = change_checks.run(files, port=args.port, before=since if until else None, after=until or None,
                               chat=args.chat, out=args.out, stop_on_fast_failure=not args.keep_going)
    if args.json:
        print(json.dumps(report, indent=1, default=str))
    else:
        for row in report.get("results", []):
            print(("PASS " if row.get("ok") else "FAIL ") + row["check"] + f" ({row.get('seconds')} s)"
                  + ("".join("\n     " + str(p) for p in row.get("problems") or [])) + (("\n     Fix: " + row["fix"]) if row.get("fix") else ""))
        print(report["line"])
    return 0 if report.get("verdict") in {"passed", "off"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
