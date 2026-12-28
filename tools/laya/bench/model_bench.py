"""Accuracy, calibration, abstention, speed and memory of LAYA's small model on two public benchmarks.

    python tools/laya/bench/model_bench.py <model folder> --typed <typed-decisions test file> --jevbench <JevBench folder>

``--typed`` takes the test split of LocalLLaMA/typed-decisions (.parquet needs pyarrow; .jsonl does not). The model was
trained on the train split of the same data, so this is a fair test for those four workflows only. ``--jevbench`` takes
a JevBench checkout; two settings of the model were chosen on its public questions, so treat that score as a
description, not as a held-out result. Neither set is downloaded by this script.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections import Counter
from pathlib import Path

import numpy as np

TOOLS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(TOOLS))
GATES = (.8, .9, .95)


def typed(path):
    path = Path(path)
    if path.suffix == ".parquet":
        import pyarrow.parquet
        rows = pyarrow.parquet.read_table(path).to_pylist()
    else:
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        state, questions, gold = (json.loads(row[key]) if isinstance(row[key], str) else row[key] for key in ("state", "questions", "gold"))
        yield state, questions, {key: str(gold[key]["label"]) for key in questions}


def jevbench(folder):
    sys.path.insert(0, str(folder))
    from jevbench.adapters.base import build_question
    from jevbench.tasks import load_jsonl
    for split in ("easy", "original", "hard"):
        for task in load_jsonl(str(Path(folder) / f"datasets/public/{split}.jsonl")):
            question, expected = build_question(task), str(task.expected)
            yield task.state, {"q": question}, {"q": {"yes": "true", "no": "false"}.get(expected, expected) if question["type"] == "noul" else expected}


def interval(right, count, z=1.96):
    """Wilson 95% interval."""
    share, spread = right / count, z * z / count
    middle, half = share + spread / 2, z * math.sqrt(share * (1 - share) / count + spread / (4 * count))
    return (middle - half) / (1 + spread), (middle + half) / (1 + spread)


def measure(model, cases):
    from laya_system1.contracts import probabilities
    sure, right, loss, chance, taken, kinds, same = [], [], [], [], [], {}, {}
    for state, questions, expected in cases:
        started = time.perf_counter()
        answers = model.predict(state, questions)["answers"]
        taken.append((time.perf_counter() - started) * 1000 / len(questions))
        for key, question in questions.items():
            values = probabilities(answers[key], question)
            best = max(values, key=values.get)
            sure.append(values[best])
            right.append(best == expected[key])
            loss.append(-math.log(max(values.get(expected[key], 0), 1e-9)))
            chance.append(1 / len(values))
            kinds.setdefault(question["type"], []).append(right[-1])
            same.setdefault(json.dumps(question, sort_keys=True), Counter())[expected[key]] += 1
    sure, right = np.asarray(sure), np.asarray(right)
    bins = np.minimum((sure * 15).astype(int), 14)
    low, high = interval(int(right.sum()), len(right))
    print(f"  questions {len(right)}   accuracy {right.mean():.3f} (95% interval {low:.3f} to {high:.3f})   guessing {np.mean(chance):.3f}")
    if len(right) >= 10 * len(same):  # questions that come back: a constant answer to each is the simplest rival
        constant = sum(max(answers.values()) for answers in same.values()) / len(right)
        print(f"  always giving each question's most frequent answer {constant:.3f} ({len(same)} different questions)")
    print(f"  calibration error {sum(abs(sure[bins == b].mean() - right[bins == b].mean()) * (bins == b).mean() for b in set(bins)):.3f}"
          f"   log loss {np.mean(loss):.3f}   by kind " + ", ".join(f"{kind} {np.mean(values):.3f} of {len(values)}" for kind, values in sorted(kinds.items())))
    print("  raw model at or above " + ", ".join(f"{gate}: {int((sure >= gate).sum())} answers, {int((~right[sure >= gate]).sum())} wrong" for gate in GATES))
    print(f"  milliseconds for each question: half under {np.percentile(taken, 50):.2f}, 95% under {np.percentile(taken, 95):.2f}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("model")
    parser.add_argument("--typed")
    parser.add_argument("--jevbench")
    args = parser.parse_args()
    from laya_system1.small import SmallModel
    started = time.perf_counter()
    model = SmallModel(Path(args.model).expanduser())
    print(f"{model.name} loaded in {time.perf_counter() - started:.2f} s")
    for title, cases in (("typed-decisions, test split", typed(args.typed) if args.typed else ()),
                         ("JevBench, public questions", jevbench(args.jevbench) if args.jevbench else ())):
        cases = list(cases)
        if cases:
            print(title)
            measure(model, cases)
    try:
        import resource
        peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1e6 if sys.platform == "darwin" else 1e3)
        print(f"most memory used by this process: {peak:.0f} MB (the benchmark data included)")
    except ImportError:  # Windows
        pass


if __name__ == "__main__":
    main()
