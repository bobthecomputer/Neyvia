"""What do instant lessons answer, and is it right? Made-up cases with known answers go through the app's own lesson store.

LAYA is taught 60, 200 and 600 cases of each group. Then it is asked 50 new ones, and 50 it was taught, word for word. Last,
20 taught answers are corrected and asked again. In the first groups the text says nothing about the answer, or similar
texts have the same answer. In the others a new text differs from a taught one by a single thing that turns the answer round.

    python tools/laya/bench/instant_replay.py                    this checkout
    python tools/laya/bench/instant_replay.py --rev 79e6115fc    the rules of an earlier commit

Every number follows from a fixed seed. The exit code is 1 unless no new case is answered, every repeat gets the answer it
was taught, and every correction replaces the old answer.
"""
from __future__ import annotations

import argparse
import importlib
import random
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
TAUGHT, ASKED, CORRECTED = (60, 200, 600), 50, 20
NAMES = "Anna Ben Carla David Emma Farid Gina Hugo".split()
SAID = ["the file was saved", "all pages were sent", "the backup is complete"], ["the disk is full", "access was refused", "the line broke"]


def chance(share):
    def case(rng, number, new):
        return f"run={number} person={rng.choice(NAMES)} {rng.choice(sum(SAID, []))}", rng.random() < share
    return case


def topic(rng, number, new):
    good = rng.random() < .5
    return f"run={number} person={rng.choice(NAMES)} {rng.choice(SAID[not good])}", good


def one_thing(good, bad):
    """Taught are good texts and clear failures; asked are good texts and their opposites, which look like the good ones."""
    def case(rng, number, new):
        right = rng.random() < .5
        first, second = rng.sample(NAMES, 2)
        text = good if right else bad if new else "run={n} {a} stopped with an error, nothing was kept"
        return text.format(n=number, a=first, b=second), right
    return case


GROUPS = [("nothing to learn, 50% yes", chance(.5)), ("nothing to learn, 90% yes", chance(.9)), ("nothing to learn, 98% yes", chance(.98)),
          ("similar texts, same answer", topic),
          ("'not' added", one_thing("run={n} the order of {a} is confirmed", "run={n} the order of {a} is not confirmed")),
          ("two words exchanged", one_thing("run={n} the draft of {a} was deleted and the original kept", "run={n} the original of {a} was deleted and the draft kept")),
          ("another number", one_thing("run={n} {a} spent 90 of 100 euros", "run={n} {a} spent 190 of 100 euros")),
          ("another decimal place", one_thing("run={n} {a} took 0.05 mg", "run={n} {a} took 0.5 mg")),
          ("another date", one_thing("run={n} {a} is free on 12 May", "run={n} {a} is free on 13 May"))]


def rules(rev, folder):
    """The app's lesson store, or that of an earlier commit from a temporary folder."""
    if not rev:
        sys.path.insert(0, str(ROOT / "src"))
        return importlib.import_module("grant_agent.laya_instant")
    package = Path(folder) / "earlier"
    package.mkdir()
    (package / "__init__.py").touch()
    for name in ("laya_instant", "laya_instant_calibration"):
        old = subprocess.run(["git", "-C", str(ROOT), "show", f"{rev}:src/grant_agent/{name}.py"], capture_output=True)
        if old.returncode == 0:
            (package / f"{name}.py").write_bytes(old.stdout)
    sys.path.insert(0, str(folder))
    return importlib.import_module("earlier.laya_instant")


def measure(module, folder, case, rng, taught):
    """(new cases answered, right among them, the nearest lessons agree with the truth, repeats right, corrections right)"""
    store = module.Episodes(tempfile.mkdtemp(dir=folder))

    def ask(text):
        said = store.query("outcomes", text, labels=["yes", "no"])  # this encoder needs no model
        return (said["answer"] if not said["escalate"] and said["confidence"] >= .95 else None), said.get("similar", [])
    lessons = [(text, "yes" if good else "no") for text, good in (case(rng, number, False) for number in range(taught))]
    with store.import_batch():
        for number, (text, answer) in enumerate(lessons):
            store.learn("outcomes", text, answer, f"lesson {number}")
    counts = [0] * 5
    for number in range(taught, taught + ASKED):
        text, good = case(rng, number, True)
        answer, similar = ask(text)
        truth, votes = "yes" if good else "no", [row["label"] for row in similar]
        counts[0] += answer is not None
        counts[1] += answer == truth
        counts[2] += votes.count(truth) * 2 > len(votes)
    chosen = rng.sample(range(taught), ASKED)
    counts[3] = sum(ask(lessons[number][0])[0] == lessons[number][1] for number in chosen)
    for number in chosen[:CORRECTED]:
        text, answer = lessons[number]
        store.learn("outcomes", text, "no" if answer == "yes" else "yes", f"lesson {number}")
    counts[4] = sum(ask(lessons[number][0])[0] == ("no" if lessons[number][1] == "yes" else "yes") for number in chosen[:CORRECTED])
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--rev", help="measure the rules of this commit instead")
    parser.add_argument("--stores", type=int, default=2, help="how many separate stores to teach per group and size (2)")
    args = parser.parse_args()
    kept = True
    print(f"{'cases':30}{'new cases answered':>20}{'right':>8}{'advice right':>14}{'repeats right':>16}{'corrections kept':>18}")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        module = rules(args.rev, folder)
        for index, (name, case) in enumerate(GROUPS):
            total = [0] * 5
            for taught in TAUGHT:
                for number in range(args.stores):
                    counts = measure(module, folder, case, random.Random(f"{index} {taught} {number}"), taught)
                    total = [a + b for a, b in zip(total, counts)]
            stores = args.stores * len(TAUGHT)
            answered, right, advice, repeats, corrected = total
            kept = kept and not answered and repeats == stores * ASKED and corrected == stores * CORRECTED
            print(f"{name:30}{f'{answered} of {stores * ASKED}':>20}{f'{right / answered:.0%}' if answered else '-':>8}{advice / stores / ASKED:>14.0%}"
                  f"{f'{repeats} of {stores * ASKED}':>16}{f'{corrected} of {stores * CORRECTED}':>18}")
    return 0 if kept else 1


if __name__ == "__main__":
    sys.exit(main())
