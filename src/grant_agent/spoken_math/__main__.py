"""CLI:  python -m grant_agent.spoken_math "spoken words"  [--auto] [--json]"""
from __future__ import annotations

import json
import sys

from . import convert


def main(argv: list[str]) -> int:
    mode = "math"
    as_json = False
    words: list[str] = []
    for a in argv:
        if a == "--auto":
            mode = "auto"
        elif a == "--json":
            as_json = True
        else:
            words.append(a)
    if not words and sys.stdin is not None and not sys.stdin.isatty():
        lines = [ln.strip() for ln in sys.stdin.read().splitlines() if ln.strip()]  # one sentence per line
    elif words:
        lines = [" ".join(words)]
    else:
        print('usage: python -m grant_agent.spoken_math "spoken words" [--auto] [--json]', file=sys.stderr)
        return 2
    for line in lines:
        r = convert(line, mode=mode)
        if as_json:
            print(json.dumps(r, indent=2, ensure_ascii=False))
        else:
            print(r["latex"])
            if r["unparsed"]:
                print("unparsed: " + ", ".join(r["unparsed"]), file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
