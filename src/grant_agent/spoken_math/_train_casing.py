"""Rebuild casing_weights.py from spoken sentences whose letters are written in their true case.

    python -m grant_agent.spoken_math._train_casing <folder with cases_*.json> [more folders]

Each case's "spoken" text is a sentence typed with the intended case ("X sub n", "f of x").
An averaged perceptron learns which case each letter takes in which context; small weights
are dropped so the table stays readable and fast.  Standard library only.
"""
from __future__ import annotations

import collections
import json
import random
import re
import sys
from pathlib import Path

from .casing import _WORD_RE, candidates, features


def sentences(folders: list[str]) -> list[str]:
    out = []
    for folder in folders:
        for p in sorted(Path(folder).glob("cases_*.json")):
            data = json.loads(p.read_text(encoding="utf-8"))
            for c in data["cases"] if isinstance(data, dict) else data:
                out.append(c["spoken"])
    return out


def examples(text: str) -> list:
    words = [m.group() for m in _WORD_RE.finditer(text)]
    words = ["l" if x == "ell" else x for x in words]  # "ell" is heard as "l": the letter, lower case
    return [(features(words, i), words[i].isupper()) for i in candidates(words)]


def train(data: list, epochs: int = 10) -> dict:
    wt: dict = collections.defaultdict(float)
    tot: dict = collections.defaultdict(float)
    c = 1
    for ep in range(epochs):
        random.Random(ep).shuffle(data)
        for f, y in data:
            if (sum(wt[k] for k in f) > 0) != y:
                d = 1.0 if y else -1.0
                for k in f:
                    wt[k] += d
                    tot[k] += d * c
            c += 1
    return {k: round(wt[k] - tot[k] / c, 2) for k in wt}


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    data = [e for t in sentences(argv) for e in examples(t)]
    w = {k: v for k, v in train(data).items() if abs(v) >= 0.3}
    out = Path(__file__).with_name("casing_weights.py")
    lines = ['"""Letter-case conventions learned by _train_casing.py (do not edit by hand)."""',
             f"# {len(data)} letters from {len(argv)} folder(s); {len(w)} weights",
             "# one 'feature<TAB>weight' per line: a single string compiles and loads in a few ms",
             'DATA = """\\']
    for k in sorted(w):
        lines.append(f"{k}\t{w[k]}")
    lines.append('"""')
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {out} ({len(w)} weights from {len(data)} letters)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
