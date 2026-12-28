"""Build the words by which LAYA proposes a manual for a request, from the manuals that ship.

    python tools/laya/build_route_vocab.py            write route_vocab.json and corpora/cl_route.jsonl
    python tools/laya/build_route_vocab.py --check    exit 1 when they no longer match the manuals
    python tools/laya/build_route_vocab.py --lesson-words
                                                      also renew capabilities/manual-router.json (see lesson_words)

A word belongs to a manual when it stands in its description, chapter titles or procedure goals, in at most five
manuals altogether, and is not everyday English. The words of its name always do ("pdf"), unless that many names share
them. All shipped manuals are read: one that is left out could never show up as a rival of the wrong candidate.
``tools`` names the tool layers a manual works through, because a request for "image-studio" ends in an image tool.

The labelled requests are procedure goals and benchmark tasks, each proposed a manual by a vocabulary that has not
read it. They are written by the people who wrote the manuals, not by users.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import hashlib
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]
from grant_agent import laya_curriculum, laya_hooks  # noqa: E402
from grant_agent.neyvia_manuals import records  # noqa: E402
import public_export  # noqa: E402

VOCAB = ROOT / "tools/laya/route_vocab.json"
CORPUS = ROOT / "tools/laya/corpora/cl_route.jsonl"
LESSON_WORDS = ROOT / "tools/laya/capabilities/manual-router.json"
FOLDS = 4
SHARED_BY = 5      # a word in more manuals than this says nothing about any of them
CATALOGUE = 20     # a manual that lists the tools of more layers than this is an inventory, not their owner
EVERYDAY = set("""
    about above add after again against ahead almost along already also always another any anything around ask away back because
    become before being below best better between both bring buy call called came change clear come could day did different does
    done down during each easy else end enough even ever every everything few find first follow following found full gave gets
    getting give given goes going gone good got great had hand happen hard help here high him hour however idea inside instead
    just keep kept kind knew know known last late later least leave left less let like line list little live long look looking
    lot low made make makes making many matter mean means might mine minute month more most move much must name near need needs
    never new next nice nothing now number off often old once one only open order other others our out outside over own part
    people person perhaps place plan point possible present pretty problem put quite rather reach ready real really reason right
    round said same saw say says second see seem seen set she short should show side since small some something soon sort sound
    start still stop strong such sure take taken takes tell than thank thing things think those though thought three through time
    today together told too took toward tried true try trying turn two type under until upon use used useful using very want
    wants way week well went were whether while whole whose why wide will within without word work working world worth would
    write year yes yet your yourself""".split())
# The owner's own manual never ships; neither does the name it carries.
PRIVATE = laya_hooks.tokens(public_export.PERSONAL) - EVERYDAY


def shipped():
    """(name of the candidate, manual id, description, manual) for every manual a new user gets."""
    found = []
    for record in records():
        if public_export.private(record["path"]) is None:
            # The host lists the computer-use tools under "cua"; the other manuals keep their own names.
            name = "cua" if record["id"] == "computer-use" else record["id"]
            found.append((name, record["id"], record["description"],
                          json.loads((ROOT / record["path"]).read_text(encoding="utf-8"))))
    return found


def goals(data):
    return [f"{name.replace('-', ' ')}. {item['goal']}" for chapter in data["chapters"].values()
            for name, item in chapter["procedures"].items()]


def vocabulary(manuals, unread=frozenset()):
    """The words of each manual; ``unread`` texts are left out so that they can be asked afterwards."""
    said, names = {}, {name: laya_hooks.tokens(manual) for name, manual, *_ in manuals}
    for name, _, description, data in manuals:
        texts = [description, *(chapter.get("title") or "" for chapter in data["chapters"].values()), *goals(data)]
        said[name] = set().union(*(laya_hooks.tokens(text) for text in texts if text not in unread))
    spread, named = (Counter(word for words in group.values() for word in words) for group in (said, names))
    return {name: sorted(word for word in words | names[name]
                         if (word in names[name] and named[word] <= SHARED_BY or word in words and len(word) >= 4 and spread[word] <= SHARED_BY)
                         and word not in EVERYDAY and word not in PRIVATE) for name, words in said.items()}


def tool_layers(manuals):
    """The layer that bears a manual's name, and every other layer at least half of whose listed actions are its own."""
    uses = defaultdict(Counter)
    for name, _, _, data in manuals:
        for chapter in data["chapters"].values():
            for action in chapter["actions"].values():
                uses[name][action["tool"].removeprefix("neyvia.").split(".")[0]] += 1
    total = Counter()
    for counts in uses.values():
        if len(counts) <= CATALOGUE:
            total.update(counts)
    return {name: sorted(layer for layer, count in counts.items() if layer == name or layer not in uses
                         and len(counts) <= CATALOGUE and 2 * count >= total[layer]) for name, counts in uses.items()}


def fold(text):
    return int(hashlib.sha256(text.encode()).hexdigest(), 16) % FOLDS


def requests(manuals):
    """{request: the manuals that serve it}, without the ones that name the owner. Some manuals share a goal."""
    found = {}
    for name, _, _, data in manuals:
        for goal in goals(data):
            found.setdefault(goal, set()).add(name)
    tasks = json.loads((ROOT / "config/cl_benchmark_1.1_tasks.json").read_text(encoding="utf-8"))
    names = {name for name, *_ in manuals}
    for row in tasks["tasks"] + tasks["dev"]:
        if row["layer"] in names:
            found.setdefault(row["text"], set()).add(row["layer"])
    return {text: serve for text, serve in sorted(found.items()) if not laya_hooks.tokens(text) & PRIVATE}


def labelled(manuals):
    """The rows of the corpus, and how the proposals turned out."""
    asked, rows, count = requests(manuals), [], Counter()
    words = [vocabulary(manuals, frozenset(text for text in asked if fold(text) == number)) for number in range(FOLDS)]
    for text, serve in asked.items():
        unread = words[fold(text)]
        candidate = laya_hooks.candidate_layer(text, unread)
        count["none" if candidate is None else "right" if candidate in serve else "wrong"] += 1
        if candidate:
            rows.append({"id": "request-" + hashlib.sha256(text.encode()).hexdigest()[:12], "serve": sorted(serve),
                         "split": "test" if fold(text) == 0 else "train", "label": "true" if candidate in serve else "false",
                         "state": laya_hooks.route_state(text, candidate, unread)})
    return rows, count


def lesson_words(manuals):
    """The word weights by which saved routing lessons are compared. Every lesson is stored under these exact weights
    and is not comparable under others, so they stay as they are when manuals change."""
    rows = laya_curriculum.manual_rows((manual, description, data) for _, manual, description, data in manuals)
    weights = laya_curriculum.fit(rows)["idf"]
    return {"schema": "neyvia.laya.lesson-words.v1", "source": "words of the shipped manuals; fixed, because saved lessons depend on them",
            "idf": {word: weight for word, weight in sorted(weights.items()) if word not in PRIVATE}}


def vocab_text(manuals):
    parts = {"layers": vocabulary(manuals), "tools": tool_layers(manuals)}
    body = ",\n".join(f'"{part}": {{\n' + ",\n".join(f"{json.dumps(name)}: {json.dumps(words)}" for name, words in sorted(rows.items()) if words)
                      + "\n}" for part, rows in parts.items())
    return '{\n"schema": "neyvia.laya.route-vocab.v2",\n"built": "by tools/laya/build_route_vocab.py from the shipped manuals",\n' + body + "\n}\n"


def corpus_text(rows):
    return "".join(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n" for row in rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="only compare the files with the manuals")
    parser.add_argument("--lesson-words", action="store_true", help="renew the word weights too; saved routing lessons no longer match")
    args = parser.parse_args()
    manuals = shipped()
    rows, count = labelled(manuals)
    files = {VOCAB: vocab_text(manuals)}
    if CORPUS.parent.is_dir():  # the labelled cases are not part of the public copy
        files[CORPUS] = corpus_text(rows)
        readme, labels = CORPUS.parent / "README.md", [row["label"] for row in rows]
        most = max(set(labels), key=labels.count)
        files[readme] = re.sub(r"(?m)^(\| `cl_route\.jsonl` \|) \d+(:.*\|) \d+ \(\w+\) \|$",
                               rf"\1 {len(labels)}\2 {labels.count(most)} ({'yes' if most == 'true' else 'no'}) |", readme.read_text(encoding="utf-8"))
    if args.check:
        old = [path.relative_to(ROOT).as_posix() for path, text in files.items() if not path.is_file() or path.read_text(encoding="utf-8") != text]
        print("Out of date: " + ", ".join(old) + ". Run python tools/laya/build_route_vocab.py" if old else "The routing words match the manuals.")
        return bool(old)
    if args.lesson_words:
        files[LESSON_WORDS] = json.dumps(lesson_words(manuals), ensure_ascii=False, indent=0) + "\n"
    for path, text in files.items():
        path.write_text(text, encoding="utf-8", newline="\n")
    print(f"{len(manuals)} manuals. {sum(count.values())} requests not read before: {count['right']} got their manual, "
          f"{count['wrong']} another one, {count['none']} none.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
