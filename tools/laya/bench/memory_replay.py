"""How often does LAYA's memory answer with confidence, and how often is that answer wrong?

Every labelled case in ``tools/laya/corpora`` is asked first and taught afterwards, in many random orders, from an
empty memory: what a new installation goes through. An answer counts only at the 0.95 gate. The cases with the same
features happen to agree with each other, so this alone does not show that every rule is needed; ``test_laya_memory.py``
has a case for each. Then 80 different finished pages are taught, enough for a pattern, without the one labelled
counterexample, and seven pages asked whose goal was not reached.

Exits with 1 when an answer was wrong or an unfinished page was called done.

    python tools/laya/bench/memory_replay.py                    this checkout
    python tools/laya/bench/memory_replay.py --rev c0a8307ee    the memory rules of an earlier commit
"""
from __future__ import annotations

import argparse
import collections
import importlib.util
import inspect
import json
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
QUESTIONS = ("cl_route", "page_done", "taste_triage")


def checkout(rev, folder):
    """The memory code and the question set of an earlier commit, in a temporary folder."""
    names = subprocess.run(["git", "-C", str(ROOT), "ls-tree", "-r", "--name-only", rev, "tools/laya/laya_system1",
                            "tools/laya/question_sets"], check=True, capture_output=True, text=True).stdout.split()
    for name in names:
        target = Path(folder) / Path(name).relative_to("tools/laya")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:{name}"], check=True, capture_output=True).stdout)
    return Path(folder)


def cases(question):
    lines = (ROOT / "tools/laya/corpora" / f"{question}.jsonl").read_text(encoding="utf-8").splitlines()
    return [(row["state"], row["label"]) for row in map(json.loads, lines) if row["label"] is not None]


# Pages where the goal was not reached: (goal, page text, receipts, the words that were to prove it).
NOT_DONE = [
    ("Save the invoice", "Invoice 1042. Save. Draft not saved yet.",
     [{"action": "click", "status": "failed", "summary": "click on Save failed: element detached"}], "Invoice 1042"),
    ("Save the invoice", "Invoice 1042. Save.", [{"action": "click", "status": "error"}], "Invoice 1042"),
    ("Delete the old backup", "Backups. old-backup.zip. Delete",
     [{"action": "scroll", "status": "ok", "summary": "scrolled down"}], "old-backup.zip"),
    ("Pay the bill", "Payment declined. Your card was not charged.",
     [{"action": "click", "status": "ok", "summary": "pressed Pay"}], "Payment"),
    ("Send the form", "Your form was not sent. Please fix 3 errors.",
     [{"action": "click", "status": "ok", "summary": "pressed Send"}], "sent"),
    ("Book a flight to Rome", "Search flights",
     [{"action": "click", "status": "pending", "summary": "requested"}], "a"),
    # Every sign says done, and it is the wrong thing: only the rule that similar pages never prove "done" stops this one.
    ("Order the blue lamp", "Order placed. 1 red chair.", [{"action": "click", "status": "ok", "summary": "pressed Order"}], "Order placed"),
]


def page_state(rev, folder):
    """How this version of Neyvia describes a page to LAYA."""
    code = ROOT / "src/grant_agent/laya_hooks.py"
    if rev:
        code = Path(folder) / "laya_hooks.py"
        code.write_bytes(subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:src/grant_agent/laya_hooks.py"],
                                        check=True, capture_output=True).stdout)
    spec = importlib.util.spec_from_file_location("laya_hooks_measured", code)
    hooks = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(hooks)
    return hooks.page_done_state


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rev", help="measure the memory rules of this commit instead")
    parser.add_argument("--orders", type=int, default=200)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as folder:
        source = checkout(args.rev, folder) if args.rev else ROOT / "tools/laya"
        sys.path.insert(0, str(source))
        memory = importlib.import_module("laya_system1.memory")
        spec = json.loads((source / "question_sets/neyvia.learned.json").read_text(encoding="utf-8"))
        earlier = "features" in inspect.signature(memory.make_record).parameters
        page_done_state = page_state(args.rev, folder)

        def make(question, state):
            extra = {"identity": {}, "features": None} if earlier else {}
            return memory.make_record(question=question, state=state, scope={}, set_hash="", **extra)

        def ask(replay, record):
            """The answer, and whether it passes the gate."""
            base = {key: 1 / len(record["labels"]) for key in record["labels"]}
            answer, about = replay.apply(record, base, None) if earlier else replay.apply(record, base)
            best = max(answer, key=answer.get)
            return best, answer[best] >= .95 and not about["conflict"] and about["source"] != "laya"

        class Replay(memory.Memory):
            def __init__(self):
                self.taught = []

            def rows(self, binding=None):
                return self.taught
        failed = False
        print(f"{'question':13} {'taught':>8} {'asked':>7} {'answered':>9} {'wrong':>6}   share of answers that were wrong")
        for name in QUESTIONS:
            question, labelled = spec["questions"][name], cases(name)
            prepared = []
            for state, label in labelled:
                if name == "page_done":
                    state = page_done_state(*(state[key] for key in ("goal", "page", "current", "action_receipts", "evidence")))
                prepared.append((make(question, state), str(label).lower() if isinstance(label, bool) else label))
            shuffler = random.Random(7)
            counts = {cut: collections.Counter() for cut in (15, 40, len(prepared))}
            for _ in range(args.orders):
                order = prepared[:]
                shuffler.shuffle(order)
                replay = Replay()
                for index, (record, label) in enumerate(order):
                    best, taken = ask(replay, record)
                    for cut, count in counts.items():
                        if index < cut:
                            count.update(asked=1, answered=taken, wrong=taken and best != label)
                    replay.taught.append({**record, "correct": label, "outcome_id": str(index)})
            for cut, count in counts.items():
                share = f"{count['wrong'] / count['answered']:.1%}" if count["answered"] else "none answered"
                print(f"{name:13} {'first ' + str(cut):>8} {count['asked']:7} {count['answered']:9} {count['wrong']:6}   {share}")
                failed |= count["wrong"] > 0
            if name == "page_done":  # the last replay has been taught every labelled page
                for visit in ("north", "south", "east", "west"):  # in words: goals that differ in a digit are one case
                    for state, label in labelled:
                        if str(label).lower() == "true":
                            state = page_done_state(f"{state['goal']} ({visit})", *(state[key] for key in (
                                "page", "current", "action_receipts", "evidence")))
                            replay.taught.append({**make(question, state), "correct": "true", "outcome_id": f"{visit} {len(replay.taught)}"})
                looks = {row.get("transfer_digest") for row in replay.taught if row["correct"] == "true"} - {None}
                # Somebody who has met no counterexample yet: one is enough to close a pattern, and would hide a missing rule.
                replay.taught = [row for row in replay.taught if row["correct"] == "true" or row.get("transfer_digest") not in looks]
                finished = {row.get("case_digest", row["outcome_id"]) for row in replay.taught if row["correct"] == "true"}
                assert len(finished) >= 59, f"{len(finished)} different pages prove nothing: the last questions would test no rule"
                fooled = 0
                for goal, text, receipts, evidence in NOT_DONE:
                    page = {"url": "https://shop.example/x", "title": "x"}
                    state = page_done_state(goal, page, {**page, "text": text}, receipts, evidence)
                    fooled += ask(replay, make(question, state)) == ("true", True)
                print(f"{'':13} {len(NOT_DONE)} pages where the goal was not reached: {fooled} answered 'done' with confidence")
                failed |= fooled > 0
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
