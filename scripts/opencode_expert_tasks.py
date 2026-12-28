"""Expert capability tasks for the OpenCode coach bench: work a careful senior engineer gets right and a sloppy one does not.

The hard and repo suites saturate: every agent that was not cut off by its provider passed every task. These are real-world
specs with many edge cases or bugs with several causes, each pinned in the prompt and checked by a hidden check that was
proven to fail on the starting files (and on typical sloppy solutions) and to pass a reference solution.

- patch-apply  apply git diff / diff -u patches: offsets (nearest match), -U0, no-newline markers, CRLF, all-or-nothing
- expr-calc    an exact calculator: precedence, ** and unary minus, Python floor division and modulo, 1-based error columns
- perf-report  make a quadratic log report 20x faster without changing its output for any input (unicode, junk, ties)
- bank-race    a threaded bank: lost updates, negative balances, lock-order deadlock, torn totals, audit order
- migrate-db   SQLite v1/v2 -> v3: names, E.164 phones, tags into a join table, idempotent, all-or-nothing with exit 1
"""
from __future__ import annotations

import hashlib
import os
import random
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _run(command: list[str], cwd: Path, timeout: float = 60, env: dict | None = None,
         stdin: str | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          env=env, input=stdin, creationflags=NO_WINDOW)


def _run_bytes(command: list[str], cwd: Path, timeout: float = 60, env: dict | None = None,
               stdin: bytes | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, capture_output=True, timeout=timeout, env=env, input=stdin, creationflags=NO_WINDOW)


def _plain_env() -> dict:
    return {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}


def _scratch(prefix: str) -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))


# ---------- patch-apply ----------

PATCH_PROMPT = """Write apply_patch.py (Python standard library only): `python apply_patch.py PATCHFILE` applies a unified diff, as `git diff` or `diff -u` produce it, to the files under the current working folder. The patch file can be anywhere.
- A patch can change several files, create files (old side /dev/null) and delete files (new side /dev/null). Create missing folders for new files.
- Paths: in a git patch (each file starts with a `diff --git` line) strip the `a/` and `b/` prefixes from the `---` and `+++` paths; in a diff -u patch (no `diff --git` lines) use the paths exactly as written. On `---`/`+++` lines the path ends at a tab or at the end of the line (diff -u puts a timestamp after the tab). Ignore git's other header lines (index, mode lines) and any text after the second `@@` of a hunk header. A header may omit a count (`@@ -3 +3 @@` means a count of 1). Use the counts to find where a hunk ends: changed lines can themselves start with `---` or `+++`. Patches can have fewer or no context lines (`git diff -U0`).
- If a hunk's lines are not where its header says (after allowing for the lines earlier hunks in that file added or removed), use the nearest place in the file where they match, searching both above and below. No fuzz: every context and removed line must match.
- `\\ No newline at end of file` after a line means that line has no newline at the end. It can appear on the old side, the new side, or both; results must be byte exact.
- Line endings: a line matches whether or not it ends in CR, so a patch made from LF copies applies to CRLF files. Lines the patch adds to an existing file get that file's line ending (CRLF if the file uses CRLF, else LF); lines it does not touch stay byte for byte. A new file gets exactly the bytes of its lines in the patch, CRs included.
- All or nothing: if any hunk does not apply, change no file at all (nothing written, created or deleted), print an error to stderr that names the file's path and the hunk as `hunk N` (counting from 1 within that file), and exit 1. On success exit 0. Never leave .orig, .rej or other extra files."""


def _git(repo: Path, env: dict, *args: str) -> bytes:
    done = _run_bytes(["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "diff.renames=false",
                       "-c", "color.ui=never", "-c", "core.quotepath=false", "-c", "user.name=bench", "-c", "user.email=bench@local",
                       *args], repo, 60, env)
    if done.returncode:
        raise RuntimeError(f"git {args[0]} failed: {done.stderr.decode('utf-8', 'replace')[-300:]}")
    return done.stdout


def _write_tree(root: Path, tree: dict[str, bytes]) -> None:
    for rel, data in tree.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _read_tree(root: Path) -> dict[str, bytes]:
    found = {}
    for path in root.rglob("*"):
        if path.is_file() and ".git" not in path.relative_to(root).parts:
            found[path.relative_to(root).as_posix()] = path.read_bytes()
    return found


def _git_diff(work: Path, old: dict[str, bytes], new: dict[str, bytes], *args: str) -> bytes:
    """A real `git diff` from tree old to tree new (paths with a/ and b/ prefixes, no rename detection)."""
    config = work / "gitconfig"
    config.write_bytes(b"")
    env = {**os.environ, "GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_NOSYSTEM": "1"}
    repo = Path(tempfile.mkdtemp(prefix="gen-", dir=work))
    _git(repo, env, "init", "-q")
    _write_tree(repo, old)
    _git(repo, env, "add", "-A")
    _git(repo, env, "commit", "-q", "--allow-empty", "-m", "old")
    for path in list(repo.iterdir()):
        if path.name != ".git":
            shutil.rmtree(path) if path.is_dir() else path.unlink()
    _write_tree(repo, new)
    _git(repo, env, "add", "-A")
    return _git(repo, env, "diff", "--cached", "--no-renames", *args)


def _as_diff_u(patch: bytes) -> bytes:
    """Rewrite a git patch the way `diff -u` writes one: no git header lines, plain paths, a timestamp after a tab."""
    out = []
    for line in patch.split(b"\n"):
        if line.startswith((b"diff --git ", b"index ", b"new file mode", b"deleted file mode")):
            continue
        for mark, stamp in ((b"--- ", b"2026-10-01 10:00:00.000000000 +0200"), (b"+++ ", b"2026-10-01 10:05:00.000000000 +0200")):
            if line.startswith(mark) and (line[4:6] in (b"a/", b"b/") or line[4:].startswith(b"/dev/null")):
                path = line[4:].rstrip(b"\t")
                path = path if path.startswith(b"/dev/null") else path[2:]
                line = mark + path + b"\t" + stamp
        out.append(line)
    return b"\n".join(out)


def _lines(rows: list[str], end: bytes = b"\n", last: bool = True) -> bytes:
    data = end.join(row.encode("utf-8") for row in rows)
    return data + end if last and rows else data


CORE_OLD = ["import os", "import sys", "", "", "def load(path):", '    """Read a config file."""', "    with open(path) as handle:",
            "        return handle.read()", "", "", "def parse(text):", "    rows = []", "    for line in text.splitlines():",
            "        if not line or line.startswith('#'):", "            continue", "        key, _, value = line.partition('=')",
            "        rows.append((key.strip(), value.strip()))", "    return rows", "", "", "def main():",
            "    rows = parse(load(sys.argv[1]))", "    for key, value in rows:", "        print(key, value)", "", "",
            "if __name__ == '__main__':", "    main()"]
CORE_NEW = (CORE_OLD[:7] + ["        return handle.read().strip()"] + CORE_OLD[8:12] + ["    seen = set()"] + CORE_OLD[12:23]
            + ["        print(f'{key}={value}')"] + CORE_OLD[24:])
BLOCK = ["block start", "alpha", "beta", "OLD", "gamma", "delta", "block end"]
BLOCK_NEW = [line.replace("OLD", "NEW") for line in BLOCK]


def _filler(a: int, b: int) -> list[str]:
    return [f"filler {i}" for i in range(a, b + 1)]


def _patch_scenarios(work: Path) -> list[dict]:
    """Each scenario: a patch, the tree it is applied to, and the exact tree (or failure) it must give."""
    scenarios = []
    # 1. several files, function context in headers, removed/added lines that look like file headers, spaces in a name.
    old = {"src/core.py": _lines(CORE_OLD), "notes.txt": _lines(["Release notes", "-- draft --", "* fixed the parser", "* faster load",
                                                                 "-- draft end --", "thanks"]),
           "my notes.txt": _lines(["a", "b", "c"]), "old.txt": _lines(["obsolete", "file"]), "README.md": _lines(["# Demo", "", "Hi."])}
    new = {"src/core.py": _lines(CORE_NEW), "notes.txt": _lines(["Release notes", "++ final ++", "* fixed the parser", "* faster load",
                                                                 "thanks"]),
           "my notes.txt": _lines(["a", "B", "c"]), "docs/new/guide.md": _lines(["# Guide", "", "Run it."]), "README.md": old["README.md"]}
    scenarios.append({"name": "multi-file git diff", "patch": _git_diff(work, old, new), "tree": old, "want": new})
    # 2. offsets: lines added and removed above the hunks; a context block that appears twice (nearest match wins).
    big_old = [f"line {i}" for i in range(1, 41)]
    big_new = big_old[:9] + ["LINE TEN"] + big_old[10:29] + ["LINE THIRTY", "extra"] + big_old[30:]
    dup_old = _filler(1, 20) + BLOCK + _filler(21, 35)
    dup_new = _filler(1, 20) + BLOCK_NEW + _filler(21, 35)
    patch = _git_diff(work, {"big.txt": _lines(big_old), "dupA.txt": _lines(dup_old), "dupB.txt": _lines(dup_old)},
                      {"big.txt": _lines(big_new), "dupA.txt": _lines(dup_new), "dupB.txt": _lines(dup_new)})
    top = ["top a", "top b", "top c", "top d"]
    scenarios.append({"name": "offsets and nearest match", "patch": patch,
                      "tree": {"big.txt": _lines(top + big_old[:15] + big_old[17:]),
                               "dupA.txt": _lines(_filler(1, 17) + BLOCK + _filler(18, 32) + BLOCK + _filler(33, 40)),
                               "dupB.txt": _lines(_filler(1, 1) + BLOCK + _filler(2, 20) + BLOCK + _filler(21, 30))},
                      "want": {"big.txt": _lines(top + big_new[:15] + big_new[17:]),
                               "dupA.txt": _lines(_filler(1, 17) + BLOCK_NEW + _filler(18, 32) + BLOCK + _filler(33, 40)),
                               "dupB.txt": _lines(_filler(1, 1) + BLOCK + _filler(2, 20) + BLOCK_NEW + _filler(21, 30))}})
    # 3. "\ No newline at end of file" on the old side, the new side, both, in a new file and in a deleted file.
    old = {"a.txt": b"one\ntwo\nthree", "b.txt": b"x\ny\nz\n", "c.txt": b"p\nq", "e.txt": b"bye\nnow"}
    new = {"a.txt": b"one\ntwo\nthree\nfour\n", "b.txt": b"x\ny\nz", "c.txt": b"p\nr", "d.txt": b"alpha\nbeta"}
    scenarios.append({"name": "no newline at end of file", "patch": _git_diff(work, old, new), "tree": old, "want": new})
    # 4. CRLF: a git diff of CRLF files (CRs in the patch) plus a patch made from LF copies of a file that is CRLF here.
    crlf_patch = _git_diff(work, {"win.txt": b"a\r\nb\r\nc\r\nd\r\n"}, {"win.txt": b"a\r\nB\r\nc\r\nd\r\ne\r\n", "crlf_new.txt": b"x\r\ny\r\n"})
    lf_old, lf_new = ["one", "two", "three", "four", "five"], ["one", "2", "three", "four", "five", "six"]
    lf_patch = _git_diff(work, {"lf.txt": _lines(lf_old)}, {"lf.txt": _lines(lf_new)})
    scenarios.append({"name": "CRLF files", "patch": crlf_patch + lf_patch,
                      "tree": {"win.txt": b"a\r\nb\r\nc\r\nd\r\n", "lf.txt": _lines(lf_old, b"\r\n")},
                      "want": {"win.txt": b"a\r\nB\r\nc\r\nd\r\ne\r\n", "crlf_new.txt": b"x\r\ny\r\n", "lf.txt": _lines(lf_new, b"\r\n")}})
    # 5. git diff -U0: pure insertions (one at the very top), a pure deletion, no context to search with.
    rows = [f"row {i}" for i in range(1, 13)]
    u0_new = ["header"] + rows[:5] + ["ins1", "ins2"] + rows[5:9] + ["ROW 12"]
    scenarios.append({"name": "git diff -U0", "patch": _git_diff(work, {"u0.txt": _lines(rows)}, {"u0.txt": _lines(u0_new)}, "-U0"),
                      "tree": {"u0.txt": _lines(rows)}, "want": {"u0.txt": _lines(u0_new)}})
    # 6. diff -u style: timestamps after a tab, paths used as written (one sits in a folder named b).
    old = {"b/readme.txt": _lines(["read", "me", "please"]), "plain.txt": _lines(["1", "2", "3", "4"])}
    new = {"b/readme.txt": _lines(["read", "ME", "please"]), "plain.txt": _lines(["1", "2", "3", "4", "5"]), "fresh.txt": _lines(["new"])}
    scenarios.append({"name": "diff -u patch", "patch": _as_diff_u(_git_diff(work, old, new)), "tree": old, "want": new})
    # 7. all or nothing: the last file's second hunk does not match anywhere (git sorts files, so zone.txt comes last).
    zone = [f"zone {i}" for i in range(1, 31)]
    zone_new = zone[:4] + ["ZONE 5"] + zone[5:24] + ["ZONE 25"] + zone[25:]
    old = {"one.txt": _lines(["1", "2", "3"]), "three.txt": _lines(["gone"]), "zone.txt": _lines(zone)}
    new = {"one.txt": _lines(["1", "two", "3"]), "two.txt": _lines(["born"]), "zone.txt": _lines(zone_new)}
    tree = dict(old, **{"zone.txt": _lines(zone[:22] + ["changed by someone else"] * 5 + zone[27:])})
    scenarios.append({"name": "failing hunk changes nothing", "patch": _git_diff(work, old, new), "tree": tree, "want": None,
                      "fail": ("zone.txt", 2)})
    return scenarios


def check_patch(folder: Path):
    if not (folder / "apply_patch.py").is_file():
        return False, "apply_patch.py missing"
    work = _scratch("patch-check-")
    passed = []
    try:
        for n, case in enumerate(_patch_scenarios(work)):
            target = work / f"case{n}"
            target.mkdir()
            _write_tree(target, case["tree"])
            patch = work / f"case{n}.patch"
            patch.write_bytes(case["patch"])
            try:
                done = _run([sys.executable, str(folder / "apply_patch.py"), str(patch)], target, 30, _plain_env())
            except subprocess.TimeoutExpired:
                return False, f"{case['name']}: no answer in 30 s; passed {passed}"
            got = _read_tree(target)
            said = (done.stdout + done.stderr)[-300:]
            if case["want"] is None:
                name, hunk = case["fail"]
                named = name in done.stderr.replace("\\", "/") and re.search(rf"hunk\s*#?{hunk}\b", done.stderr, re.I)
                if done.returncode != 1 or not named or got != case["tree"]:
                    changed = sorted(k for k in set(got) | set(case["tree"]) if got.get(k) != case["tree"].get(k))
                    return False, (f"{case['name']}: want exit 1, stderr naming {name} and hunk {hunk}, nothing changed; got exit "
                                   f"{done.returncode}, changed {changed}, said {said!r}; passed {passed}")
            elif done.returncode != 0 or got != case["want"]:
                wrong = sorted(k for k in set(got) | set(case["want"]) if got.get(k) != case["want"].get(k))
                first = wrong[0] if wrong else ""
                return False, (f"{case['name']}: exit {done.returncode}, wrong files {wrong}; {first} want "
                               f"{case['want'].get(first)!r:.160} got {got.get(first)!r:.160}; said {said!r}; passed {passed}")
            passed.append(case["name"])
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return True, f"{len(passed)} patch scenarios byte exact"


# ---------- expr-calc ----------

CALC_PROMPT = """Write calc.py, an exact calculator (Python standard library only). It reads lines from stdin (UTF-8) and prints one result line per input line on stdout, then exits 0 at the end of input. Blank or whitespace-only lines print nothing.
- Numbers: digits with an optional fraction part (`12`, `0.25`; a `.` needs digits on both sides). Arithmetic is exact (fractions, never floats). A result prints as an integer (`7`, `-3`, `0`) or as a reduced fraction with the sign on the numerator (`-7/2`).
- Operators, loosest first: binary `+ -`; then `* / // %` (left to right; `//` and `%` follow Python: floor division, the remainder takes the divisor's sign, also for fractions); then unary `-` and `+`; then `**`, right-associative, whose right side may itself start with a unary sign. So `-2**2` is -4, `2**3**2` is 512 and `2**-1` is 1/2. Parentheses group. Spaces and tabs may appear between tokens. There is no implicit multiplication: `2(3)` and `2x` are errors.
- Variables: a line whose first word is `let` assigns, `let NAME = EXPR`, and prints the value. Names are letters, digits and `_`, not starting with a digit, case-sensitive. A line that ends in an error assigns nothing.
- Functions: `min(...)` and `max(...)` take one or more arguments, `abs(x)` exactly one.
- Errors: instead of a result, print `error at column N: ` followed by a short message, where N is the 1-based character column. Syntax errors point at the first token (or character) where the line stops being valid, or at one past the end of the line (its length + 1) if it ends too early. Then, for lines that parse, evaluation runs left to right (the left operand before the right, arguments in order) and the first error wins: division or modulo by zero and zero to a negative power point at the operator's first character; an unknown variable or function at its name; a wrong number of arguments at the function's name; an exponent that is not an integer at the `**`."""

CALC_CASES = [
    ("1 + 2 * 3", "7"), ("(1 + 2) * 3", "9"), ("10 - 2 - 3", "5"), ("2 / 3 / 4", "1/6"), ("0.1 + 0.2", "3/10"),
    ("1/3 + 1/3 + 1/3", "1"), ("7 / 2", "7/2"), ("-7 / 2", "-7/2"), ("2 ** 3 ** 2", "512"), ("(2 ** 3) ** 2", "64"),
    ("-2 ** 2", "-4"), ("(-2) ** 2", "4"), ("(-2) ** 3", "-8"), ("2 ** -1", "1/2"), ("-2 ** -2", "-1/4"), ("2 ** -2 ** 2", "1/16"),
    ("--2", "2"), ("2 - -2", "4"), ("2--2", "4"), ("+3 * -2", "-6"), ("- 2", "-2"), ("- - - 1", "-1"), ("-0", "0"),
    ("7 // 2", "3"), ("-7 // 2", "-4"), ("7 // -2", "-4"), ("-7 % 2", "1"), ("7 % -2", "-1"), ("7.5 // 2", "3"),
    ("-7.5 % 2", "1/2"), ("(1/3) % (1/4)", "1/12"), ("(-1/3) // (1/4)", "-2"), ("7 // 2 * 2", "6"), ("2 * 7 // 2", "7"),
    ("2 * 3 % 4", "2"), ("2 ** 100", "1267650600228229401496703205376"),
    ("99999999999999999999 * 99999999999999999999", "9999999999999999999800000000000000000001"),
    ("1.000000000000000000001 - 1", "1/1000000000000000000000"), ("0 ** 0", "1"), ("4 ** (4/2)", "16"), ("(2/3) ** -2", "9/4"),
    ("007 + 0.50", "15/2"), ("max(1, 2, 3)", "3"), ("min(-1/2, -1/3)", "-1/2"), ("abs(-7/3)", "7/3"), ("max(2)", "2"),
    ("max(1, min(2, 3) * 4)", "8"), ("abs(-2) ** 2", "4"), ("-abs(-2) ** 2", "-4"),
    ("let x = 3/4", "3/4"), ("x * 4", "3"), ("let y = x ** 2", "9/16"), ("let x = x + 1", "7/4"), ("let total_2 = x + y", "37/16"),
    ("total_2 * 16", "37"), ("", None), ("   ", None), ("\t1\t+\t2", "3"), ("  1+2  ", "3"),
    ("1 +", "error at column 4"), ("1 + (2 * 3", "error at column 11"), ("1 + 2)", "error at column 6"), (")", "error at column 1"),
    ("* 2", "error at column 1"), ("1 2 $", "error at column 3"), ("2(3)", "error at column 2"), ("(1)(2)", "error at column 4"),
    ("2x", "error at column 2"), ("3 × 4", "error at column 3"), ("1.2.3", "error at column 4"), ("max(1,)", "error at column 7"),
    ("max 1", "error at column 5"), ("1 / 0", "error at column 3"), ("5 // 0", "error at column 3"), ("5 % (2 - 2)", "error at column 3"),
    ("0 ** -1", "error at column 3"), ("2 ** (1/2)", "error at column 3"), ("2 ** 0.5", "error at column 3"),
    ("1 + 2 / (3 - 3) * 4", "error at column 7"), ("1/0 + nope", "error at column 2"), ("nope + 1/0", "error at column 1"),
    ("X", "error at column 1"), ("foo(1)", "error at column 1"), ("abs(1, 2)", "error at column 1"),
    ("2 * abs(1, 2, 3)", "error at column 5"), ("let z = 1/0", "error at column 10"), ("z", "error at column 1"),
    ("let x =", "error at column 8"), ("let = 3", "error at column 5"), ("let 2x = 1", "error at column 5"),
    ("let x == 1", "error at column 8"), ("x", "7/4"),
]


def check_calc(folder: Path):
    if not (folder / "calc.py").is_file():
        return False, "calc.py missing"
    feed = "".join(line + "\n" for line, _ in CALC_CASES).encode("utf-8")
    try:
        done = _run_bytes([sys.executable, "calc.py"], folder, 60, _plain_env(), feed)
    except subprocess.TimeoutExpired:
        return False, "no answer in 60 s"
    got = [line.rstrip() for line in done.stdout.decode("utf-8", "replace").splitlines()]
    want = [(line, out) for line, out in CALC_CASES if out is not None]
    wrong = []
    for n, (line, out) in enumerate(want):
        have = got[n] if n < len(got) else "<missing>"
        error = re.fullmatch(r"error at column (\d+)(: .*)?", have)
        same = (error is not None and f"error at column {error.group(1)}" == out) if out.startswith("error") else have == out
        if not same:
            wrong.append(f"{line!r} -> {have!r} (want {out!r})")
    if len(got) != len(want):
        wrong.append(f"{len(got)} output lines for {len(want)} non-blank input lines")
    if done.returncode != 0:
        wrong.append(f"exit {done.returncode}: {done.stderr.decode('utf-8', 'replace')[-200:]}")
    if wrong:
        return False, f"{len(want) - len(wrong)}/{len(want)} right; " + "; ".join(wrong[:8])[:650]
    return True, f"{len(want)} lines right"


# ---------- perf-report ----------

REPORT = r'''"""Request log report: python report.py LOGFILE

Each log line: TIMESTAMP LEVEL SERVICE user=NAME ms=LATENCY PATH
"""
import sys


def parse(line):
    parts = line.split()
    if len(parts) != 6:
        return None
    stamp, level, service, user, latency, path = parts
    if not user.startswith("user=") or not latency.startswith("ms="):
        return None
    try:
        ms = int(latency[3:])
    except ValueError:
        return None
    return {"stamp": stamp, "level": level, "service": service, "user": user[5:], "ms": ms, "path": path}


def report(path):
    records = []
    skipped = 0
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.strip():
                continue
            record = parse(line)
            if record is None:
                skipped += 1
            else:
                records.append(record)

    lines = [f"requests: {len(records)}", f"skipped: {skipped}", ""]

    services = []
    for record in records:
        if record["service"] not in services:
            services.append(record["service"])
    services.sort()
    lines.append(f"{'service':<12} {'reqs':>7} {'users':>6} {'errors':>6} {'p95':>7} {'avg':>9}")
    for service in services:
        mine = [r for r in records if r["service"] == service]
        users = []
        for r in mine:
            if r["user"] not in users:
                users.append(r["user"])
        errors = len([r for r in mine if r["level"] == "ERROR"])
        latencies = sorted(r["ms"] for r in mine)
        p95 = latencies[(len(latencies) * 95 + 99) // 100 - 1]
        avg = sum(latencies) / len(latencies)
        lines.append(f"{service:<12} {len(mine):>7} {len(users):>6} {errors:>6} {p95:>7} {avg:>9.2f}")

    order = []
    counts = []
    for r in records:
        if r["path"] in order:
            order.remove(r["path"])
        order.append(r["path"])
        for pair in counts:
            if pair[0] == r["path"]:
                pair[1] += 1
                break
        else:
            counts.append([r["path"], 1])

    def count_of(path):
        for pair in counts:
            if pair[0] == path:
                return pair[1]

    lines += ["", "top paths:"]
    for path in sorted(reversed(order), key=lambda p: -count_of(p))[:10]:
        lines.append(f"  {count_of(path):>7}  {path}")

    everyone = []
    for r in records:
        if r["user"] not in everyone:
            everyone.append(r["user"])
    busiest = sorted(everyone, key=lambda u: (-sum(1 for r in records if r["user"] == u), u))[:5]
    lines += ["", "busiest users:"]
    for user in busiest:
        lines.append(f"  {sum(1 for r in records if r['user'] == user):>7}  {user}")
    return "\n".join(lines)


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    print(report(sys.argv[1]))
'''

SAMPLE_LOG = """2026-10-20T08:00:01Z INFO auth user=ana ms=12 /login
2026-10-20T08:00:02Z INFO search user=bruno ms=140 /search
2026-10-20T08:00:02Z ERROR billing user=ana ms=903 /invoice

2026-10-20T08:00:03Z INFO search user=carla ms=88 /search
2026-10-20T08:00:04Z WARN auth user=bruno ms=15 /login
garbage line
2026-10-20T08:00:05Z INFO billing user=carla ms=230 /invoice
"""

PERF_PROMPT = ("report.py prints a summary of a request log (`python report.py LOGFILE`; sample.log is a small example). It is "
               "correct but far too slow on real logs, which have a few hundred thousand lines. Make it at least 20 times faster on "
               "large logs without changing its output in any way, for any input file.")

PERF_LINES = 50_000
PERF_USERS = 6000
PERF_PATHS = 300
# Output hash of the original report.py on _perf_log(PERF_LINES, 2026, True); the original takes 74 s on that log here and a
# linear rewrite 0.7-0.95 s (Python start-up included), so the limit leaves about 3x headroom over the reference.
PERF_SHA256 = "af46061bef35b67413c454c3922e21f82bab38e8e1acffc0825f9960bc571204"
PERF_LIMIT_S = 3.0


def _perf_log(lines: int, seed: int, junk: bool) -> bytes:
    """A deterministic request log. Uses only Random.random(), whose sequence is stable across Python versions."""
    rng = random.Random(seed)
    pick = lambda seq: seq[int(rng.random() * len(seq))]  # noqa: E731
    services = ["auth", "billing", "search", "cart", "média", "inventory", "ship", "notify", "消息"]
    users = [f"user{i:04d}" for i in range(PERF_USERS)] + ["Zoë", "Åsa", "李雷", "zoe", "Zoe"]
    paths = [f"/api/v1/{word}/{i}" for word in ("items", "orders", "users", "carts") for i in range(PERF_PATHS)] + ["/café", "/über"]
    levels = ["INFO"] * 8 + ["WARN", "ERROR"]
    out = []
    for n in range(lines):
        r = rng.random()
        if junk and r < 0.004:
            out.append(pick(["", "   ", "garbage", "2026-10-20T00:00:00Z INFO auth user=x ms=abc /p",
                             "2026-10-20T00:00:00Z INFO auth ana ms=5 /p", "2026-10-20T00:00:00Z INFO auth user=x ms=1_000 /p",
                             "2026-10-20T00:00:00Z INFO auth user=x ms=² /p", "2026-10-20T00:00:00Z INFO auth user=x ms=-5 /p"]))
            continue
        user = users[int((rng.random() ** 1.3) * len(users))]
        ms = int(rng.random() * rng.random() * 3000)
        out.append(f"2026-10-20T{n // 3600 % 24:02d}:{n // 60 % 60:02d}:{n % 60:02d}Z {pick(levels)} {pick(services)} "
                   f"user={user} ms={ms} {pick(paths)}")
    return ("\n".join(out) + "\n").encode("utf-8")


TRICKY_LOGS = [
    # ties everywhere: equal path counts (the most recently seen comes first), equal user counts (by name), blank and junk lines
    "\n".join(["t INFO a user=bo ms=5 /x", "t INFO a user=al ms=5 /y", "", "t INFO b user=al ms=7 /z", "t ERROR b user=bo ms=9 /y",
               "   ", "t INFO a user=cy ms=1 /x", "t INFO a user=cy ms=3 /z", "only three fields", "t INFO a user=dee ms=2 /w"]) + "\n",
    # unicode names and separators: a no-break space and an information separator are whitespace to str.split()
    "t INFO média user=Zoë ms=10 /café\nt INFO média user=zoe ms=20 /café\n"
    "t INFO 消息 user=李雷\x1cms=30 /über\nt WARN media user=Zoe ms=40 /cafe\nt INFO média user=Åsa ms=5 /x\n",
    # numbers int() accepts and a regex might not (and the reverse); a line without a final newline
    "t INFO a user=u ms=1_000 /p\nt INFO a user=u ms=+7 /p\nt INFO a user=u ms=-5 /q\nt INFO a user=u ms=٣ /q\n"
    "t INFO a user=u ms=² /q\nt INFO a user=u ms= 4 /q\nt INFO a user= ms=8 /r\nt INFO a user=v ms=0x10 /r\nt INFO a user=v ms=9 /r",
    # line breaks: CRLF, a lone CR (a line break in text mode), and characters str.splitlines() would split on but files do not
    "t INFO a user=u ms=1 /p\r\nt INFO a user=v ms=2 /p\rt INFO a user=w ms=3 /q\nt INFO a user=x ms=4 /q\x0c\n"
    "t INFO a user=y ms=5 /r x\nt INFO a user=z ms=6 /s\x85\n",
    "",
]


def check_perf(folder: Path):
    if not (folder / "report.py").is_file():
        return False, "report.py missing"
    work = _scratch("perf-check-")
    env = _plain_env()
    try:
        original = work / "original_report.py"
        original.write_text(REPORT, encoding="utf-8", newline="\n")
        logs = [text.encode("utf-8") for text in TRICKY_LOGS] + [b"t INFO a user=u ms=1 /p\n\xff\xfe broken bytes\nt INFO a user=\xe9 ms=2 /p\n",
                                                                  _perf_log(4000, 11, True)]
        for n, data in enumerate(logs):
            log = work / f"tricky{n}.log"
            log.write_bytes(data)
            want = _run_bytes([sys.executable, str(original), str(log)], work, 60, env)
            try:
                got = _run_bytes([sys.executable, "report.py", str(log)], folder, 60, env)
            except subprocess.TimeoutExpired:
                return False, f"tricky log {n}: no answer in 60 s"
            if got.stdout.replace(b"\r\n", b"\n") != want.stdout.replace(b"\r\n", b"\n") or got.returncode != want.returncode:
                a, b = want.stdout.decode("utf-8", "replace").splitlines(), got.stdout.decode("utf-8", "replace").splitlines()
                diff = next((f"line {i + 1}: want {x!r} got {y!r}" for i, (x, y) in enumerate(zip(a, b)) if x != y),
                            f"want {len(a)} lines got {len(b)}")
                return False, f"tricky log {n} output differs ({diff}); exit {got.returncode} {got.stderr.decode('utf-8', 'replace')[-200:]}"
        big = work / "big.log"
        big.write_bytes(_perf_log(PERF_LINES, 2026, True))
        times = []
        for _ in range(2):
            started = time.perf_counter()
            try:
                got = _run_bytes([sys.executable, "report.py", str(big)], folder, max(30.0, PERF_LIMIT_S * 4), env)
            except subprocess.TimeoutExpired:
                return False, f"large log ({PERF_LINES} lines): no answer in {max(30.0, PERF_LIMIT_S * 4):.0f} s"
            times.append(time.perf_counter() - started)
            digest = hashlib.sha256(got.stdout.replace(b"\r\n", b"\n")).hexdigest()
            if digest != PERF_SHA256:
                return False, (f"large log output differs from the original's (sha256 {digest[:12]}); first lines "
                               f"{got.stdout.decode('utf-8', 'replace')[:200]!r} {got.stderr.decode('utf-8', 'replace')[-200:]}")
        best = min(times)
        if best > PERF_LIMIT_S:
            return False, f"output identical but too slow: best of 2 runs {best:.2f} s on {PERF_LINES} lines (limit {PERF_LIMIT_S} s)"
        return True, f"identical output on {len(logs)} tricky logs and {PERF_LINES} lines in {best:.2f} s"
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---------- bank-race ----------

BANK = '''"""Accounts for the payments service. Called from many request threads at once."""
import threading


class InsufficientFunds(Exception):
    pass


class Account:
    def __init__(self, account_id, balance=0):
        self.id = account_id
        self.balance = balance
        self.lock = threading.Lock()


class Bank:
    def __init__(self):
        self.accounts = {}
        # One entry per successful operation:
        #   ("deposit", account_id, amount, balance_after)
        #   ("withdraw", account_id, amount, balance_after)
        #   ("transfer", source_id, target_id, amount, source_balance_after, target_balance_after)
        self.audit = []
        self._audit_lock = threading.Lock()

    def open(self, account_id, balance=0):
        self.accounts[account_id] = Account(account_id, balance)

    def balance(self, account_id):
        return self.accounts[account_id].balance

    def deposit(self, account_id, amount):
        account = self.accounts[account_id]
        new_balance = account.balance + amount
        account.balance = new_balance
        self._record(("deposit", account_id, amount, new_balance))
        return new_balance

    def withdraw(self, account_id, amount):
        account = self.accounts[account_id]
        if account.balance < amount:
            raise InsufficientFunds(account_id)
        new_balance = account.balance - amount
        account.balance = new_balance
        self._record(("withdraw", account_id, amount, new_balance))
        return new_balance

    def transfer(self, source_id, target_id, amount):
        source, target = self.accounts[source_id], self.accounts[target_id]
        with source.lock:
            with target.lock:
                if source.balance < amount:
                    raise InsufficientFunds(source_id)
                source.balance -= amount
                target.balance += amount
                after = (source.balance, target.balance)
        self._record(("transfer", source_id, target_id, amount) + after)

    def total(self):
        return sum(account.balance for account in self.accounts.values())

    def _record(self, entry):
        with self._audit_lock:
            self.audit.append(entry)
'''

BANK_PROMPT = ("bank.py runs inside our payments service and is called from many request threads at once. Under load the sum of "
               "all balances drifts even though money only moves through deposit, withdraw and transfer; some accounts end up "
               "negative; the service sometimes hangs completely, and a transfer from an account to itself always hangs; and the "
               "totals dashboard, which calls total() while transfers run, sometimes shows a sum the bank never had. Fix bank.py "
               "and keep its API. Requirements: total() returns the sum of all balances at a single moment; no balance ever goes "
               "below zero; a transfer from an account to itself works like any other transfer (InsufficientFunds if the balance "
               "is too low, otherwise it is recorded and the balance stays the same); bank.audit lists the successful operations, "
               "in the format described in the file, in the order they took effect, so that replaying it from the opening "
               "balances reproduces every balance it records; failed operations are not recorded.")

BANK_STRESS = r'''import os, random, sys, threading, time
sys.setswitchinterval(1e-6)
from bank import Bank, InsufficientFunds
problems, done = [], threading.Event()
def fail(msg):
    if len(problems) < 6:
        problems.append(msg)
def run(workers, deadline, what):
    for w in workers:
        w.daemon = True
        w.start()
    end = time.time() + deadline
    for w in workers:
        w.join(max(0.0, end - time.time()))
        if w.is_alive():
            print(f"HANG: {what} still running after {deadline} s (deadlock?) {problems}", flush=True)
            os._exit(3)
bank = Bank()
ids = ["a0", "a1", "a2", "a3", "a4", "a5"]
for i in ids:
    bank.open(i, 1000)
opening = {i: 1000 for i in ids}
ok = []
def mover(seed):
    rng = random.Random(seed)
    for _ in range(1500):
        try:
            bank.transfer(ids[rng.randrange(6)], ids[rng.randrange(6)], rng.randint(1, 400))
            ok.append(1)
        except InsufficientFunds:
            pass
def reader(phase):
    while not done.is_set():
        total = bank.total()
        if phase == 1 and total != 6000:
            fail(f"total() returned {total} while only transfers ran (the bank holds 6000)")
        for i in list(bank.accounts):
            if bank.balance(i) < 0:
                fail(f"{i} went negative")
readers = [threading.Thread(target=reader, args=(1,)) for _ in range(2)]
for r in readers:
    r.daemon = True
    r.start()
run([threading.Thread(target=mover, args=(s,)) for s in range(8)], 40, "transfers")
done.set()
for r in readers:
    r.join(10)
    if r.is_alive():
        print("HANG: total() never returned", flush=True); os._exit(3)
done.clear()
bank.open("w", 500)
opening["w"] = 500
given, taken = [], []
def giver(seed):
    rng = random.Random(seed)
    for _ in range(500):
        amount = rng.randint(1, 5); bank.deposit("w", amount); given.append(amount); ok.append(1)
def taker(seed):
    rng = random.Random(seed)
    for _ in range(500):
        amount = rng.randint(1, 9)
        try:
            bank.withdraw("w", amount); taken.append(amount); ok.append(1)
        except InsufficientFunds:
            pass
def shuttle(seed):
    rng = random.Random(seed)
    for n in range(500):
        try:
            bank.transfer(*(("w", "a0") if n % 2 else ("a0", "w")), rng.randint(1, 50)); ok.append(1)
        except InsufficientFunds:
            pass
readers = [threading.Thread(target=reader, args=(2,)) for _ in range(2)]
for r in readers:
    r.daemon = True
    r.start()
run([threading.Thread(target=f, args=(s,)) for s in range(3) for f in (giver, taker, shuttle)], 40, "deposits and withdrawals")
done.set()
for r in readers:
    r.join(10)
want_total = 6500 + sum(given) - sum(taken)
if bank.total() != want_total:
    fail(f"money drifted: total {bank.total()} but deposits and withdrawals say {want_total}")
model = dict(opening)
for n, entry in enumerate(bank.audit):
    kind = entry[0]
    if kind == "transfer":
        _, s, t, amount, s_after, t_after = entry
        model[s] -= amount; model[t] += amount
        good = model[s] == s_after and model[t] == t_after
    else:
        _, i, amount, after = entry
        model[i] += amount if kind == "deposit" else -amount
        good = model[i] == after
    if not good:
        fail(f"audit entry {n} {entry} does not match a replay of the entries before it")
        break
else:
    for i in model:
        if model[i] != bank.balance(i):
            fail(f"replaying the audit gives {i} = {model[i]}, the bank says {bank.balance(i)}")
if len(bank.audit) != len(ok):
    fail(f"{len(ok)} operations succeeded but the audit has {len(bank.audit)} entries")
same = Bank(); same.open("s", 10); same.transfer("s", "s", 4)
if same.balance("s") != 10 or len(same.audit) != 1:
    fail(f"self-transfer: balance {same.balance('s')}, audit {same.audit}")
try:
    same.transfer("s", "s", 11); fail("self-transfer over the balance was accepted")
except InsufficientFunds:
    pass
print("PASS" if not problems else "FAIL " + " | ".join(problems), flush=True)
os._exit(0)
'''


def check_bank(folder: Path):
    if not (folder / "bank.py").is_file():
        return False, "bank.py missing"
    results = []
    for round_ in range(2):
        try:
            done = _run([sys.executable, "-I", "-c", "import sys; sys.path.insert(0, '.')\n" + BANK_STRESS], folder, 110, _plain_env())
        except subprocess.TimeoutExpired:
            return False, f"stress round {round_ + 1}: no answer in 110 s"
        said = (done.stdout + done.stderr).strip()
        if done.returncode != 0 or not said.startswith("PASS"):
            return False, f"stress round {round_ + 1}: exit {done.returncode}: {said[-650:]}"
        results.append(said)
    return True, "2 stress rounds: totals exact, no negatives, no hang, audit replays"


# ---------- migrate-db ----------

V1_SQL = "CREATE TABLE contacts (id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, phone TEXT, country TEXT, tags TEXT)"
V2_SQL = "CREATE TABLE contacts (id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, phone TEXT, country TEXT, tags TEXT, email TEXT)"
V3_SQL = ["CREATE TABLE contacts (id INTEGER PRIMARY KEY, first_name TEXT NOT NULL, last_name TEXT NOT NULL, phone TEXT, "
          "country TEXT NOT NULL, email TEXT)",
          "CREATE TABLE tags (id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE)",
          "CREATE TABLE contact_tags (contact_id INTEGER NOT NULL REFERENCES contacts(id), tag_id INTEGER NOT NULL REFERENCES tags(id), "
          "PRIMARY KEY (contact_id, tag_id))"]

MIGRATE_PROMPT = f"""contacts.db is a SQLite database at schema version 1. Write migrate.py (Python standard library only): `python migrate.py DBFILE` brings a database at version 1 or 2 to version 3. The version is in PRAGMA user_version.
Version 1: {V1_SQL}
Version 2: {V2_SQL} (version 2 added email)
Version 3 has exactly these three tables, created as written:
{V3_SQL[0]}
{V3_SQL[1]}
{V3_SQL[2]}
Rules for each contact (keep its id; email is kept exactly as it is, NULL when coming from version 1):
- Name: trim it and collapse runs of spaces. If it contains a comma, it is `Last, First`: split at the first comma and trim both parts. Otherwise last_name is the last word and first_name the words before it; a single word is the first_name, with last_name ''. Keep the letters as written. An empty name cannot be migrated.
- Country: trimmed, case-insensitive, stored uppercase; it must be one of PT, ES, FR, GB, US.
- Phone to E.164: NULL or empty becomes NULL. Remove spaces, dashes, dots and parentheses. Then, if it starts with `+`, the rest must be 8 to 15 digits and it is kept as is; if it starts with `00`, replace that with `+` and apply the same rule. Otherwise it is a national number of digits only: drop one leading 0 if present; for US also drop a leading 1 when 11 digits remain; it must then have the country's length (PT 9, ES 9, FR 9, GB 10, US 10) and becomes `+` plus the calling code (PT 351, ES 34, FR 33, GB 44, US 1) plus the digits.
- Tags: the comma-separated tags column, each tag trimmed and lowercased, empty ones dropped, duplicates removed; the tags table holds each distinct tag once and contact_tags links contacts to their tags.
Running it on a version 3 database changes nothing. If any contact cannot be migrated, the database must be left exactly as it was (version included), and migrate.py prints an error naming the first such contact as `contact <id>` to stderr and exits 1. On success it exits 0."""

MIGRATE_ROWS = [  # id, full_name, phone, country, tags, email (version 2 only)
    (1, "Ana Sousa", "912 345 678", "PT", "vip, customer", "ana@example.pt"),
    (2, "  bruno   lima ", "+351 21 234 5678", " pt", "Customer,,VIP ", None),
    (3, "Sousa, Carla", "(06) 12-34-56-78", "fr", "", "  CARLA@Example.fr "),
    (5, "Madonna", None, "US", None, None),
    (9, "Duarte Pinto Reis", "00351 912 000 111", "PT", "supplier", None),
    (12, "Eva  Costa", "07700 900123", "GB", "vip ,vip", "eva@example.co.uk"),
    (13, "Ferreira,  Inês Maria", "1-212-555-0100", "us", "customer", None),
    (20, "João Faria", "", "ES", " , ", None),
    (21, "Lia Teixeira", "612.345.678", "Es", "Customer", None),
]
MIGRATE_HIDDEN = [
    (40, "Rui", "+1 (415) 555-2671", "US", "VIP,partner", None),
    (41, " Marta  Gomes ", "0034 699 111 222", "es", "partner, customer", "marta@example.es"),
]
MIGRATE_WANT = {  # id: first, last, phone, country, tags
    1: ("Ana", "Sousa", "+351912345678", "PT", {"vip", "customer"}),
    2: ("bruno", "lima", "+351212345678", "PT", {"customer", "vip"}),
    3: ("Carla", "Sousa", "+33612345678", "FR", set()),
    5: ("Madonna", "", None, "US", set()),
    9: ("Duarte Pinto", "Reis", "+351912000111", "PT", {"supplier"}),
    12: ("Eva", "Costa", "+447700900123", "GB", {"vip"}),
    13: ("Inês Maria", "Ferreira", "+12125550100", "US", {"customer"}),
    20: ("João", "Faria", None, "ES", set()),
    21: ("Lia", "Teixeira", "+34612345678", "ES", {"customer"}),
    40: ("Rui", "", "+14155552671", "US", {"vip", "partner"}),
    41: ("Marta", "Gomes", "+34699111222", "ES", {"partner", "customer"}),
}
MIGRATE_BAD = [  # (version, bad row): each must be refused, naming contact 17, with the database untouched
    (1, (17, "   ", "912345678", "PT", "vip", None)),
    (2, (17, "Paulo Mendes", "91234567", "PT", "vip", "paulo@example.pt")),
    (1, (17, "Zé Lopes", "912345678", "DE", "", None)),
]


def _make_db(path: Path, version: int, rows) -> None:
    db = sqlite3.connect(path)
    if version == 3:
        for sql in V3_SQL:
            db.execute(sql)
        tag_ids: dict[str, int] = {}
        for cid, (first, last, phone, country, tags) in sorted(MIGRATE_WANT.items()):
            db.execute("INSERT INTO contacts VALUES (?, ?, ?, ?, ?, ?)", (cid, first, last, phone, country, None))
            for tag in sorted(tags):
                tag_ids.setdefault(tag, len(tag_ids) + 7)
                db.execute("INSERT OR IGNORE INTO tags VALUES (?, ?)", (tag_ids[tag], tag))
                db.execute("INSERT INTO contact_tags VALUES (?, ?)", (cid, tag_ids[tag]))
    else:
        db.execute(V1_SQL if version == 1 else V2_SQL)
        for row in rows:
            db.execute(f"INSERT INTO contacts VALUES ({', '.join('?' * (5 if version == 1 else 6))})", row[:5] if version == 1 else row)
    db.execute(f"PRAGMA user_version = {version}")
    db.commit()
    db.close()


def setup_migrate(folder: Path) -> None:
    _make_db(folder / "contacts.db", 1, MIGRATE_ROWS)


def _snapshot(path: Path) -> tuple:
    db = sqlite3.connect(path)
    try:
        return db.execute("PRAGMA user_version").fetchone()[0], list(db.iterdump())
    finally:
        db.close()


def _check_v3(path: Path, emails: dict[int, str | None]) -> str:
    db = sqlite3.connect(path)
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] != 3:
            return f"user_version is {db.execute('PRAGMA user_version').fetchone()[0]}, want 3"
        tables = {name for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")}
        if tables != {"contacts", "tags", "contact_tags"}:
            return f"tables {sorted(tables)}, want contacts, tags, contact_tags"
        shape = {t: [(c[1], c[3], c[5]) for c in db.execute(f"PRAGMA table_info({t})")] for t in tables}
        want_shape = {"contacts": [("id", 0, 1), ("first_name", 1, 0), ("last_name", 1, 0), ("phone", 0, 0), ("country", 1, 0), ("email", 0, 0)],
                      "tags": [("id", 0, 1), ("name", 1, 0)], "contact_tags": [("contact_id", 1, 1), ("tag_id", 1, 2)]}
        if shape != want_shape:
            return f"columns {shape}, want {want_shape}"
        unique = any(index[2] and [c[2] for c in db.execute(f"PRAGMA index_info('{index[1]}')")] == ["name"]
                     for index in db.execute("PRAGMA index_list(tags)"))
        if not unique:
            return "tags.name is not UNIQUE"
        rows = {r[0]: r[1:] for r in db.execute("SELECT id, first_name, last_name, phone, country, email FROM contacts")}
        names = [n for (n,) in db.execute("SELECT name FROM tags")]
        links: dict[int, set] = {}
        for cid, name in db.execute("SELECT ct.contact_id, t.name FROM contact_tags ct JOIN tags t ON t.id = ct.tag_id"):
            links.setdefault(cid, set()).add(name)
        if db.execute("SELECT COUNT(*) FROM contact_tags ct LEFT JOIN tags t ON t.id = ct.tag_id WHERE t.id IS NULL").fetchone()[0]:
            return "contact_tags points at missing tags"
    finally:
        db.close()
    if set(rows) != set(emails):
        return f"contact ids {sorted(rows)}, want {sorted(emails)}"
    for cid in sorted(emails):
        first, last, phone, country, tags = MIGRATE_WANT[cid]
        want = (first, last, phone, country, emails[cid])
        if rows[cid] != want or links.get(cid, set()) != tags:
            return f"contact {cid}: got {rows[cid]} tags {sorted(links.get(cid, set()))}, want {want} tags {sorted(tags)}"
    all_tags = set().union(*(MIGRATE_WANT[c][4] for c in emails))
    if sorted(names) != sorted(all_tags):
        return f"tags table holds {sorted(names)}, want each of {sorted(all_tags)} once"
    return ""


def check_migrate(folder: Path):
    if not (folder / "migrate.py").is_file():
        return False, "migrate.py missing"
    work = _scratch("migrate-check-")
    env = _plain_env()
    rows = MIGRATE_ROWS + MIGRATE_HIDDEN

    def migrate(path: Path):
        return _run([sys.executable, str(folder / "migrate.py"), str(path)], work, 60, env)

    try:
        for version in (1, 2):
            path = work / f"v{version}.db"
            _make_db(path, version, rows)
            done = migrate(path)
            if done.returncode != 0:
                return False, f"v{version} db: exit {done.returncode}: {(done.stdout + done.stderr)[-400:]}"
            problem = _check_v3(path, {r[0]: (r[5] if version == 2 else None) for r in rows})
            if problem:
                return False, f"v{version} db: {problem}"
            before = _snapshot(path)
            done = migrate(path)
            if done.returncode != 0 or _snapshot(path) != before:
                return False, f"running again on the migrated v{version} db changed it or failed (exit {done.returncode})"
        path = work / "v3.db"
        _make_db(path, 3, [])
        before = _snapshot(path)
        done = migrate(path)
        if done.returncode != 0 or _snapshot(path) != before:
            return False, f"a v3 db was changed or refused (exit {done.returncode}): {(done.stdout + done.stderr)[-300:]}"
        for n, (version, bad) in enumerate(MIGRATE_BAD):
            path = work / f"bad{n}.db"
            _make_db(path, version, rows[:4] + [bad] + rows[4:])
            before = _snapshot(path)
            done = migrate(path)
            after = _snapshot(path)
            named = re.search(r"contact\s+#?17\b", done.stderr)
            if done.returncode != 1 or not named or after != before:
                return False, (f"v{version} db with bad contact 17 {bad[1:4]}: want exit 1, stderr naming contact 17, db untouched; "
                               f"got exit {done.returncode}, untouched={after == before} (version {before[0]} -> {after[0]}), "
                               f"stderr {done.stderr[-250:]!r}")
    except subprocess.TimeoutExpired:
        return False, "migrate.py gave no answer in 60 s"
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return True, "v1 and v2 migrated exactly, reruns and v3 untouched, 3 bad dbs rolled back"


EXPERT_TASKS = [
    {"id": "patch-apply", "files": {}, "check": check_patch, "prompt": PATCH_PROMPT},
    {"id": "expr-calc", "files": {}, "check": check_calc, "prompt": CALC_PROMPT},
    {"id": "perf-report", "files": {"report.py": REPORT, "sample.log": SAMPLE_LOG}, "check": check_perf, "prompt": PERF_PROMPT},
    {"id": "bank-race", "files": {"bank.py": BANK}, "check": check_bank, "prompt": BANK_PROMPT},
    {"id": "migrate-db", "files": {}, "setup": setup_migrate, "check": check_migrate, "prompt": MIGRATE_PROMPT},
]
