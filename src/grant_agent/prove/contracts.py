"""The proof of neyvia.prove: small projects with a known truth, run for real in throwaway folders.

``run()`` is the quick set the manual's check uses. ``run(full=True)`` is the whole seeded set (Python, JavaScript,
TypeScript, Perl, folders with and without git), with the time of each case.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

from ..agent_cleanup import remove_tree
from ..subprocess_utils import git_executable, hidden_windows_subprocess_kwargs
from .bite import bite
from .copies import AREA, _area_root
from .difference import difference
from .narrow import narrow
from .race import as_patch, race, take
from .session import session

PY = "python check.py"


@dataclass
class Case:
    name: str
    do: str
    before: dict[str, str | bytes]
    after: dict[str, str | bytes | None]   # what changed; None: deleted
    check: str
    truth: set[str] | str                   # bits of code in the pieces that are the answer, or a verdict
    git: bool = True
    crlf: bool = False
    needs: str = "python"
    quick: bool = False
    also: list[str] = field(default_factory=list)  # words the answer must contain


SHOP = {"shop.py": """def total(items):
    out = 0
    for price, count in items:
        out += price * count
    return out


def label(value):
    return str(value)


def ship(weight):
    return 5
""", "check.py": """import shop
assert shop.total([(2, 3), (1, 1)]) == 7, "total"
assert shop.ship(1) == 5, "ship"
print("fine")
"""}
SHOP_NEW = """def total(items):
    out = 0
    for price, count in items:
        out += count * price * 1
    return round(out, 2)


def label(value):
    return f"{value} EUR"


def ship(weight):
    return 5 if weight < 10 else 9
"""
MATH_JS = {"math.mjs": "export function add(a, b) {\n  return a + b\n}\n\nexport function half(a) {\n  return a / 2\n}\n",
           "math.test.mjs": "import test from 'node:test'\nimport assert from 'node:assert'\nimport { add, half } from './math.mjs'\n"
                            "test('adds', () => assert.equal(add(2, 3), 5))\ntest('halves', () => assert.equal(half(4), 2))\n"}
PERL = {"Tax.pm": "package Tax;\nuse strict;\n\nsub rate {\n  my ($c) = @_;\n  return 20;\n}\n\nsub name {\n  return 'VAT';\n}\n\n1;\n",
        "check.pl": "use lib '.';\nuse Tax;\ndie \"rate is wrong\\n\" unless Tax::rate('FR') == 20;\ndie \"low rate is wrong\\n\" unless Tax::rate('CH') == 20 || Tax::rate('CH') == 8;\nprint \"ok\\n\";\n"}
FLAKY = """import os, pathlib, tempfile, shop
mark = pathlib.Path(tempfile.gettempdir()) / "runs.txt"
seen = int(mark.read_text()) if mark.exists() else 0
mark.write_text(str(seen + 1))
assert seen != 1, "unlucky"
assert shop.total([(2, 3)]) == 6
"""

CASES = [
    Case("py: one of three is looked at", "bite", SHOP, {"shop.py": SHOP_NEW.replace("* price * 1", "* price"),
         "check.py": SHOP["check.py"].replace('"ship"', '"ship"\nassert shop.ship(20) == 9, "far"')}, PY, {"EUR", "round("}, quick=True),
    Case("py: every change is noticed", "bite", SHOP, {"shop.py": SHOP["shop.py"].replace("return str(value)", "return f'{value} EUR'").replace("return 5", "return 6"),
         "check.py": "import shop\nassert shop.label(3) == '3 EUR'\nassert shop.ship(1) == 6\n"}, PY, set()),
    Case("py: the check proves nothing", "bite", SHOP, {"shop.py": SHOP_NEW}, PY, {"EUR", "round(", "weight < 10"}, also=["without any of your change"]),
    Case("py: a helper and its caller are unproven together", "bite", SHOP,
         {"shop.py": SHOP["shop.py"].replace("return 5", "return 6").replace("def label(value):\n    return str(value)", "def label(value):\n    return tidy(value)\n\n\ndef tidy(value):\n    return f'{value:.2f}'"),
          "check.py": "import shop\nassert shop.ship(1) == 6\nshop.label(2)\n"}, PY, {"tidy"}),
    Case("py: CRLF file, notes and a docstring left alone", "bite", SHOP,
         {"shop.py": SHOP["shop.py"].replace("def ship(weight):\n    return 5", "def ship(weight):\n    \"\"\"What sending costs.\"\"\"\n    # one price for now\n    return 6"),
          "README.md": "Shop\n", "check.py": "import shop\nassert shop.ship(1) == 6\n"}, PY, set(), crlf=True),
    Case("py: a deleted file nobody needs, a moved one that is", "bite", {**SHOP, "old.py": "OLD = 1\nUNUSED = [1, 2, 3]\n", "data/rates.txt": "20\n10\n5\n2\n"},
         {"old.py": None, "data/rates.txt": None, "rates/all.txt": "20\n10\n5\n2\n",
          "check.py": "import pathlib\nassert pathlib.Path('rates/all.txt').read_text().split()[0] == '20'\n"}, PY, {"OLD"}),
    Case("py: a binary file that is read", "bite", {**SHOP, "logo.bin": b"\0\1\2\3" * 20}, {"logo.bin": b"\0\1\2\3\4" * 20, "shop.py": SHOP["shop.py"].replace("return str(value)", "return repr(value)"),
         "check.py": "assert len(open('logo.bin', 'rb').read()) == 100\n"}, PY, {"repr("}),
    Case("py: a check that answers by chance", "bite", {**SHOP, "check.py": FLAKY}, {"shop.py": SHOP["shop.py"].replace("price * count", "count * price").replace("return 5", "return 6")},
         PY, {"count * price", "return 6"}, also=["gave both answers"]),
    Case("py: a check that fails before any question", "bite", SHOP, {"shop.py": SHOP["shop.py"].replace("price * count", "price - count")}, PY, "failing", quick=True),
    Case("js: one of two exports is looked at", "bite", MATH_JS, {"math.mjs": MATH_JS["math.mjs"].replace("return a + b", "return Number(a) + Number(b)").replace("return a / 2", "return a >> 1"),
         "math.test.mjs": MATH_JS["math.test.mjs"].replace("half(4), 2)", "half(5), 2)")}, "node --test math.test.mjs", {"Number(a)"}, needs="node"),
    Case("js: CommonJS, a guard nothing reaches", "bite", {"slug.cjs": "module.exports = text => text.toLowerCase()\n", "check.cjs": "const slug = require('./slug.cjs')\nif (slug('A B') !== 'a-b') throw new Error('slug')\n"},
         {"slug.cjs": "module.exports = text => {\n  if (text == null) {\n    return ''\n  }\n\n  return text.toLowerCase().replace(/ /g, '-')\n}\n"}, "node check.cjs", set(), needs="node"),
    Case("ts: one of two changes is looked at", "bite", {"price.ts": "export function net(gross: number): number {\n  return gross\n}\n\nexport function show(value: number): string {\n  return `${value}`\n}\n",
          "check.ts": "import { net } from './price.ts'\nif (net(120) !== 100) throw new Error('net')\n"},
         {"price.ts": "export function net(gross: number): number {\n  return gross / 1.2\n}\n\nexport function show(value: number): string {\n  return `${value.toFixed(2)} EUR`\n}\n"},
         "node check.ts", {"toFixed"}, needs="node"),
    Case("perl: one of two changes is looked at", "bite", {**PERL, "check.pl": PERL["check.pl"].replace("== 20 || Tax::rate('CH') == 8", "== 8")},
         {"Tax.pm": PERL["Tax.pm"].replace("  return 20;", "  return $c eq 'CH' ? 8 : 20;").replace("'VAT'", "'VAT (EU)'")}, "perl check.pl", {"VAT (EU)"}, needs="perl"),
    Case("no git: compared with an earlier copy", "bite", SHOP, {"shop.py": SHOP["shop.py"].replace("return 5", "return 6").replace("str(value)", "repr(value)"),
         "check.py": SHOP["check.py"].replace("== 5", "== 6")}, PY, {"repr("}, git=False),

    Case("py: one of five edits breaks it", "narrow", {**SHOP, "a.py": "A = 1\n", "b.py": "B = 1\n"},
         {"shop.py": SHOP_NEW.replace("* price * 1", "- price"), "a.py": "A = 2\n", "b.py": "B = 2\n"}, PY, {"- price"}, quick=True),
    Case("py: two edits only break it together", "narrow", {"low.py": "LOW = 1\n", "high.py": "HIGH = 9\n", "name.py": "NAME = 'x'\n", "note.py": "NOTE = ''\n", "check.py": "import low, high, name, note\nassert low.LOW < high.HIGH, 'range'\n"},
         {"low.py": "LOW = 5\n", "high.py": "HIGH = 5\n", "name.py": "NAME = 'y'\n", "note.py": "NOTE = 'n'\n"}, PY, {"LOW", "HIGH"}, also=["only break it together"]),
    Case("py: the failure was there before", "narrow", {**SHOP, "check.py": "import shop\nassert shop.ship(1) == 7, 'ship'\n"}, {"shop.py": SHOP["shop.py"].replace("str(value)", "repr(value)")}, PY, "before"),
    Case("py: two edits each break it", "narrow", {**SHOP, "a.py": "A = 1\n"}, {"shop.py": SHOP["shop.py"].replace("price * count", "price - count").replace("return 5", "return 6"), "a.py": "A = 2\n"},
         PY, {"price - count", "return 6"}, also=["Each breaks it on its own"]),
    Case("js: one of four edits breaks it", "narrow", {**MATH_JS, "log.mjs": "export const level = 1\n"},
         {"math.mjs": MATH_JS["math.mjs"].replace("return a + b", "return b + a").replace("return a / 2", "return a / 3").replace("\n\nexport function half", "\n\nexport const PI = 3\n\nexport function half"), "log.mjs": "export const level = 2\n"},
         "node --test math.test.mjs", {"a / 3"}, needs="node"),
    Case("perl: one of two edits breaks it", "narrow", PERL, {"Tax.pm": PERL["Tax.pm"].replace("return 20", "return 21").replace("'VAT'", "'TVA'")}, "perl check.pl", {"return 21"}, needs="perl"),
    Case("no git: one of two edits breaks it", "narrow", SHOP, {"shop.py": SHOP["shop.py"].replace("return 5", "return 4").replace("str(value)", "repr(value)")}, PY, {"return 4"}, git=False),
]


def _put(root: Path, files: dict, crlf: bool) -> None:
    for name, data in files.items():
        path = root / name
        if data is None:
            path.unlink()
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.replace("\n", "\r\n" if crlf else "\n").encode())


def _git(root: Path, *args) -> None:
    subprocess.run([git_executable(), "-C", str(root), "-c", "user.name=Neyvia", "-c", "user.email=proof@example.invalid", "-c", "core.autocrlf=false", *args],
                   check=True, capture_output=True, **hidden_windows_subprocess_kwargs())


def make(root: Path, before: dict, after: dict, *, git: bool = True, crlf: bool = False) -> tuple[Path, str]:
    """A project in its changed state, and what to compare it with."""
    project = root / "project"
    project.mkdir(parents=True)
    _put(project, before, crlf)
    since = ""
    if git:
        _git(project, "init", "-q")
        _git(project, "add", "-A")
        _git(project, "commit", "-q", "-m", "before")
    else:
        since = str(root / "earlier")
        shutil.copytree(project, since)
    _put(project, after, crlf)
    return project, since


def _picture(root: Path) -> dict[str, tuple[int, int]]:
    return {str(path.relative_to(root)): (path.stat().st_mtime_ns, path.stat().st_size) for path in root.rglob("*") if path.is_file()}


def one(case: Case) -> dict:
    root = Path(tempfile.mkdtemp(prefix="neyvia-prove-seed-"))
    try:
        project, since = make(root, case.before, case.after, git=case.git, crlf=case.crlf)
        was = _picture(root)
        began = time.perf_counter()
        with session(project, case.check, shell="auto", since=since, seconds=240, limit_s=60) as work:
            units = {unit.where: "\n".join(unit.before + unit.after) for unit in work.change.units}
            answer = (bite if case.do == "bite" else narrow)(work)
        seconds = round(time.perf_counter() - began, 1)
        if isinstance(case.truth, str):
            right = answer["verdict"] == case.truth
        else:
            given = {row["where"] for row in answer["unproven" if case.do == "bite" else "edits"]}
            right = given == {where for where, text in units.items() if any(bit in text for bit in case.truth)}
        right = right and all(words in json.dumps(answer) for words in case.also) and _picture(root) == was
        return {"case": case.name, "do": case.do, "right": right, "seconds": seconds, "runs": answer["cost"]["runs"], "checkMs": answer.get("checkMs"),
                **({} if right else {"answer": answer})}
    finally:
        remove_tree(str(root))


def seeded(cases=None, *, say=None) -> dict:
    rows = []
    for case in cases or CASES:
        if not shutil.which(case.needs):
            rows.append({"case": case.name, "do": case.do, "right": None, "why": f"{case.needs} is not installed"})
        else:
            rows.append(one(case))
        if say:
            say(rows[-1])
    tried = [row for row in rows if row["right"] is not None]
    return {"right": sum(row["right"] for row in tried), "of": len(tried), "rows": rows}


PARSE = {"dates.py": "from datetime import date\n\n\ndef parse_date(text, token='secret-abc'):\n    day, month = text.split('/')\n    return date(2026, int(month), int(day))\n\n\ndef due(text):\n    return parse_date(text).isoformat()\n",
         "check.py": "import dates\nfor text in ('3/4', '5/5'):\n    print(dates.due(text))\ntry:\n    dates.parse_date('3-4')\nexcept ValueError as error:\n    print('refused')\nopen('out.txt', 'w').write(dates.due('3/4'))\n"}


def _fixes(old: str, *new: str) -> list[dict]:
    return [{"name": name, "edits": [{"path": "shop.py", "old": old, "new": text}]} for name, text in zip("ABC", new)]


def told_difference() -> bool:
    root = Path(tempfile.mkdtemp(prefix="neyvia-prove-seed-"))
    try:
        # due() is rewritten without a change of its own, so its new answer is put down to parse_date.
        project, _ = make(root, PARSE, {"dates.py": PARSE["dates.py"].replace("day, month", "month, day").replace("parse_date(text).isoformat()", "str(parse_date(text))")})
        with session(project, PY, seconds=120) as work:
            answer = difference(work)
        text = json.dumps(answer)
        return (answer["line"].startswith("parse_date('3/4'") and "returned 2026-04-03" in answer["line"].replace("datetime.date(2026, 4, 3)", "2026-04-03")
                and "secret-abc" not in text and any("out.txt" in row for row in answer["differences"]) and not any("5/5" in row for row in answer["differences"])
                and any(row.startswith("due(") for row in answer.get("callers") or []))
    finally:
        remove_tree(str(root))


def raced() -> bool:
    root = Path(tempfile.mkdtemp(prefix="neyvia-prove-seed-"))
    try:
        project, _ = make(root, {**SHOP, "check.py": "import shop\nassert shop.total([(2, 3)]) == 6\nassert shop.total([]) == 0\nshop.label(1.5)\n"},
                          {"shop.py": SHOP["shop.py"].replace("price * count", "price + count")})
        was = _picture(project)
        answer = race(project, PY, _fixes("price + count", "price * count", "price - count", "count * price\n        out = int(out)"), seconds=120)
        order = [row["name"] for row in answer["fixes"]]
        quiet = _picture(project) == was
        patch = as_patch(answer["race"], "A")
        done = take(answer["race"], "A")
        stale = take(answer["race"], "C")
        if os.name == "nt":
            applied = done["ok"] and "price * count" in (project / "shop.py").read_text()
        else:  # the guarded write exists only on Windows: the caller gets the same change to make itself, and the files stay
            applied = not done["ok"] and done.get("patch") == patch and _picture(project) == was
        return (answer["verdict"] == "won" and order == ["A", "C", "B"] and quiet and applied and not stale["ok"] and "+        out += price * count" in patch)
    finally:
        remove_tree(str(root))


def cleaned() -> bool:
    """A linked node_modules is used and never entered by the clean-up, and nothing of a run is left."""
    root = Path(tempfile.mkdtemp(prefix="neyvia-prove-seed-"))
    try:
        store = root / "store"
        (store / "tiny").mkdir(parents=True)
        (store / "tiny" / "index.js").write_text("module.exports = 3\n")
        project, _ = make(root, {"use.cjs": "module.exports = () => require('tiny')\n", ".gitignore": "node_modules\n"},
                          {"use.cjs": "module.exports = () => require('tiny') + 1\n"})
        from .copies import link_folder
        link_folder(store, project / "node_modules")
        child = "const { spawn } = require('child_process'); spawn(process.execPath, ['-e', 'setTimeout(() => {}, 60000)'], { detached: true, stdio: 'ignore' }).unref(); if (require('./use.cjs')() !== 4) throw new Error('four')"
        (root / "project" / "check.cjs").write_text(child)
        with session(project, "node check.cjs", seconds=60) as work:
            answer = bite(work)
            area = work.runner.copies.area
        left = [process for process in _processes() if str(area).lower() in process.lower()]
        return (answer["verdict"] == "noticed" and not area.exists() and not left and (store / "tiny" / "index.js").read_text() == "module.exports = 3\n"
                and len(list((project / "node_modules").rglob("*"))) == 2)
    finally:
        remove_tree(str(root))


def _processes() -> list[str]:
    import psutil
    out = []
    for process in psutil.process_iter(["cmdline", "cwd"]):
        out.append(" ".join(process.info["cmdline"] or []) + " " + str(process.info["cwd"] or ""))
    return out


def run(arguments: dict | None = None) -> dict:
    full = bool((arguments or {}).get("full"))
    known = seeded(None if full else [case for case in CASES if case.quick])
    checks = {"seeded answers match the truth": known["right"] == known["of"], "difference reports behaviour, not text": told_difference(),
              "race ranks, applies only when asked and never over newer work": raced()}
    if shutil.which("node"):
        checks["nothing is left behind and a linked folder is never entered"] = cleaned()
    from . import outside, promises, turn
    if os.name == "nt":  # nothing runs by itself elsewhere
        checks.update(outside.contracts())
    checks.update(promises.contracts())
    checks.update(turn.contracts())
    mine = [str(path) for path in _area_root().glob(AREA + "*") if not path.name.startswith(AREA + "seed-") and _owner(path) == os.getpid()]
    checks["no copy is left"] = not mine
    return {"ok": all(checks.values()), "checks": checks, "seeded": known}


def _owner(area: Path) -> int:
    try:
        return int(json.loads((area / "owner.json").read_text(encoding="utf-8")).get("pid") or 0)
    except (OSError, ValueError):
        return 0


if __name__ == "__main__":
    wanted = " ".join(arg for arg in sys.argv[1:] if not arg.startswith("-"))
    picked = [case for case in CASES if re.search(wanted, case.name, re.I)] if wanted else None
    result = seeded(picked, say=lambda row: print(json.dumps(row, ensure_ascii=False), flush=True))
    print(result["right"], "of", result["of"])
