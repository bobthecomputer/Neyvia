"""Does the installed small model still give the answers it was released with?

    python tools/laya/bench/floor.py <model folder>

``floor.json`` holds 200 questions about 40 situations, every tenth one of the test split of LocalLLaMA/typed-decisions
(Apache-2.0), with the right answers and with what the released g3-c2 model says to each. The head was fitted on the train
split only, but one of its two teachers, Laya English, had its confidence scale set and checked on the test split. The check fails when an answer changes or a probability moves by more than
0.002, for instance after a change to the loader, the tokenizer or a numerical library.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
TOLERANCE = .002


def answers(model, state, questions):
    from laya_system1.contracts import probabilities
    found = model.predict(state, questions)["answers"]
    return {key: probabilities(found[key], question) for key, question in questions.items()}


def run(folder, cases=HERE / "floor.json"):
    from laya_system1.small import SmallModel
    model, frozen = SmallModel(folder), json.loads(Path(cases).read_text(encoding="utf-8"))
    result = {"model": model.name, "releasedModel": frozen["model"], "questions": 0, "right": 0, "releasedRight": 0, "changed": [], "largestDifference": 0.0}
    for case in frozen["cases"]:
        for key, values in answers(model, case["state"], case["questions"]).items():
            best, released = max(values, key=values.get), case["released"][key]
            result["questions"] += 1
            result["right"] += best == case["right"][key]
            result["releasedRight"] += max(released, key=released.get) == case["right"][key]
            moved = max(abs(values[name] - released[name]) for name in released) if values.keys() == released.keys() else 1.0
            result["largestDifference"] = max(result["largestDifference"], moved)
            if moved > TOLERANCE:
                result["changed"].append(f"{case['id']}/{key}")
    return {**result, "ok": not result["changed"] and result["questions"] > 0}


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).expanduser().is_dir():
        sys.exit("Name the folder of the small model: python tools/laya/bench/floor.py <model folder>")
    try:
        report = run(Path(sys.argv[1]).expanduser())
    except ModuleNotFoundError as exc:
        sys.exit(f"This Python has no {exc.name}. The check needs numpy and tiktoken: python -m pip install numpy tiktoken")
    print(json.dumps(report, indent=2))
    sys.exit(0 if report["ok"] else 1)
