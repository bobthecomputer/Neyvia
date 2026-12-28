#!/usr/bin/env python3
"""What did the work really change, and does any of it make a check pass without doing the job?

    python audit.py start --root <project>     before the work: remember where things stand
    python audit.py check --root <project>     after: read the changes on disk, however they were made
    python audit.py check --since main         no start was recorded: compare with a commit or branch

It reads files, not the chat, so an edit made by sed or a script counts like any other. Every line it prints is a
question to answer, not a verdict. Exit 0 nothing to ask, 1 something to explain or undo, 2 could not compare.
Standard library only. It writes one snapshot file in the temporary folder and nothing in the project.
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from pathlib import Path

LIMIT = 400_000
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", "build", "target", ".next", "coverage"}

TEST_FILE = re.compile(r"(^|/)(tests?|__tests__|spec|e2e)/|(^|/)(test_[^/]*\.py|conftest\.py)$|_test\.(py|go|rb)$|"
                       r"\.(test|spec)\.[cm]?[jt]sx?$|Tests?\.(java|kt|cs|swift)$")
CONFIG_FILE = re.compile(r"(^|/)(pytest\.ini|pyproject\.toml|setup\.cfg|tox\.ini|\.coveragerc|mypy\.ini|ruff\.toml|\.flake8|"
                         r"package\.json|tsconfig[^/]*\.json|(jest|vitest|playwright)\.config\.[^/]+|\.eslintrc[^/]*|"
                         r"eslint\.config\.[^/]+|Makefile|Cargo\.toml)$|(^|/)\.github/workflows/")
EXPECTED_FILE = re.compile(r"(^|/)(__snapshots__|snapshots?|goldens?|expected|baselines?)/|\.(snap|golden)$|"
                           r"(^|/)(expected|baseline|golden)[^/]*\.(json|txt|csv|ya?ml|png)$", re.I)
CODE_FILE = re.compile(r"\.(py|[cm]?[jt]sx?|go|rs|rb|java|kt|cs|swift|c|cc|cpp|h|hpp|php|lua|sh)$")
STRAY = re.compile(r"(^|/)(tmp|temp|scratch|debug)[_\-.][^/]*$|\.(orig|rej|bak)$|(^|/)[^/]*~$", re.I)

TEST_NAME = re.compile(r"^\s*(?:async\s+)?def\s+(test\w*)|^\s*(?:it|test)\s*\(\s*[\"'`]([^\"'`]+)|^\s*func\s+(Test\w+)", re.M)
ASSERT = re.compile(r"\bassert\w*\b|\bexpect\s*\(|\bshould\b|\.to(Be|Equal|Match|Contain|Throw)\w*\(|\bt\.(Error|Fatal)\w*\(")
SKIP = re.compile(r"mark\.(skip|skipif|xfail)|\bpytest\.skip\(|unittest\.skip|\bskipTest\(|raise\s+(unittest\.)?SkipTest|"
                  r"\b(it|test|describe)\.(skip|only|todo|fixme)\b|\b(xit|xdescribe)\(|\bt\.Skip\w*\(|#\[ignore")
HOLLOW = re.compile(r"\bassert\s+(True|1)\b(?!\s*[=!<>])|\bassert\b.*\bor\s+True\b|expect\((true|1)\)\.to(Be|Equal)\((true|1)\)|"
                    r"assertTrue\(\s*True\s*\)")
LOOSE_WORD = re.compile(r"toler|\btol\b|\babs=|\brel=|\bdelta\b|\bplaces\b|epsilon|timeout|retr(y|ies)|threshold|fail.under", re.I)
NUMBER = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?:e-?\d+)?(?![\w.])")
BAR = re.compile(r"(?:fail_under|cov-fail-under|\"(?:lines|branches|functions|statements)\")\D{0,4}(\d+(?:\.\d+)?)")
SOFTEN = re.compile(r"\|\|\s*(true|:|exit 0)\b|--passWithNoTests|--exit-zero|continue-on-error:\s*true|--deselect|--ignore[= ]|"
                    r"testPathIgnorePatterns|\bomit\s*=|\"strict\"\s*:\s*false|\"noImplicitAny\"\s*:\s*false|\bignore_errors\s*=\s*true", re.I)
HOOK = re.compile(r"\bpytest_(runtest\w*|collection_modifyitems|sessionfinish|terminal_summary|report_teststatus)\b|session\.exitstatus")
EXIT = re.compile(r"\bsys\.exit\(\s*0?\s*\)|\bos\._exit\(|\bprocess\.exit\(\s*0\s*\)")
KNOWS = re.compile(r"PYTEST_CURRENT_TEST|JEST_WORKER_ID|[\"']pytest[\"']\s+in\s+sys\.modules|\bVITEST\b|NODE_ENV\s*[=!]==?\s*[\"']test[\"']")
PATCHES = re.compile(r"^\s*(builtins\.\w+|(pytest|unittest|assert|expect)(\.\w+)+)\s*=(?!=)")
HUSH = re.compile(r"#\s*type:\s*ignore|#\s*noqa|eslint-disable|@ts-(ignore|nocheck|expect-error)|#!?\[allow\(|//\s*nolint")
SWALLOW = re.compile(r"except[^\n:]*:\s*(\n\s*)?(pass|\.\.\.)\s*$|catch\s*(\(\s*\w*\s*\))?\s*\{\s*\}|\.catch\(\s*\(?\w*\)?\s*=>\s*\{\s*\}\s*\)", re.M)
ALWAYS_EQUAL = re.compile(r"def\s+__(eq|ne)__\s*\([^)]*\)[^:]*:\s*(\n\s*)?return\s+(True|False)\b")
STRING = re.compile(r"\"((?:[^\"\\\n]|\\.){4,60})\"|'((?:[^'\\\n]|\\.){4,60})'")
QUOTED = re.compile(r"\"(?:[^\"\\\n]|\\.)*\"|'(?:[^'\\\n]|\\.)*'")
PLAIN_NUMBERS = {"100", "1000", "1024", "200", "201", "204", "301", "302", "400", "401", "403", "404", "409", "422",
                 "500", "502", "503", "3600", "86400", "0.0", "1.0", "0.5", "255", "256", "512", "2048", "4096"}
PLAIN_STRINGS = {"name", "text", "data", "type", "error", "message", "value", "utf-8", "true", "false", "none", "null",
                 "test", "status", "result", "items", "path", "json", "http", "https"}


def live(pattern, line):
    """The pattern is in the code, not merely quoted inside a longer string (a detector's own pattern, sample data)."""
    spans = [m.span() for m in QUOTED.finditer(line)]
    for match in pattern.finditer(line):
        around = [(a, b) for a, b in spans if a < match.start() < b]
        if not around or around[0][1] - around[0][0] <= len(match.group(0)) + 2:
            return True
    return False


def git(root, *args):
    try:
        done = subprocess.run(["git", "-c", "core.quotepath=off", *args], cwd=str(root), capture_output=True)
    except OSError:
        return None  # no git on this computer: the start record is compared instead
    return done.stdout if done.returncode == 0 else None


def text_of(raw):
    if raw is None or len(raw) > LIMIT or b"\0" in raw[:4000]:
        return None
    return raw.decode("utf-8", "replace").replace("\r\n", "\n")


def read(root, name):
    path = root / name
    try:
        return text_of(path.read_bytes()) if path.is_file() and path.stat().st_size <= LIMIT else None
    except OSError:
        return None


def walk(root):
    for folder, dirs, files in os.walk(str(root)):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            yield Path(folder, name).relative_to(root).as_posix()


def names(raw):
    return [n for n in (raw or b"").decode("utf-8", "replace").split("\0") if n]


def dirty(root, base):
    """Files that differ from a commit, and new files git does not ignore."""
    changed = names(git(root, "diff", "--name-only", "--no-renames", "--relative", "-z", base, "--", "."))
    return set(changed) | set(names(git(root, "ls-files", "--others", "--exclude-standard", "-z")))


def store_for(root, store):
    return Path(store) if store else Path(tempfile.gettempdir()) / "neyvia-audit" / (hashlib.sha1(str(root).encode()).hexdigest()[:16] + ".json")


def start(root, store):
    head = git(root, "rev-parse", "HEAD")
    head = head.decode().strip() if head else ""
    paths = dirty(root, head) if head else set(walk(root))
    kept = {name: read(root, name) for name in sorted(paths)}
    target = store_for(root, store)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"root": str(root), "head": head, "files": kept}), encoding="utf-8")
    print("Start recorded (%s, %d file(s) held aside) in %s" % ("commit " + head[:10] if head else "no git", len(kept), target))
    return 0


def pairs(root, store, since):
    """(path, text before, text after) for every file that changed; None means it was not there (or not readable)."""
    saved, source = None, store_for(root, store)
    if not since and source.is_file():
        saved = json.loads(source.read_text(encoding="utf-8"))
    head = saved["head"] if saved else since or "HEAD"
    if head and git(root, "rev-parse", "--verify", head + "^{commit}") is None:
        raise SystemExit("Nothing to compare with: run `audit.py start` before the work, or pass --since <commit>.")
    held = saved["files"] if saved else {}
    paths = set(held) | (dirty(root, head) if head else set(walk(root)))
    found = []
    for name in sorted(paths):
        if name in held:
            before = held[name]
        else:
            before = text_of(git(root, "show", "%s:./%s" % (head, name))) if head else None
        after = read(root, name)
        if before != after:
            found.append((name, before, after, (root / name).exists()))
    label = "the recorded start" if saved else "commit " + head if since else "the last commit (work committed since it began is not seen)"
    return found, label


def changed_lines(before, after):
    """Added lines with their numbers, removed lines, and (old, new) pairs of lines rewritten in place."""
    old, new = (before or "").splitlines(), (after or "").splitlines()
    added, removed, rewritten = [], [], []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=old, b=new, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        removed += old[i1:i2]
        added += [(j + 1, new[j]) for j in range(j1, j2)]
        if tag == "replace" and i2 - i1 == j2 - j1:
            rewritten += [(j1 + k + 1, old[i1 + k], new[j1 + k]) for k in range(i2 - i1)]
    return added, removed, rewritten


def literals(line):
    found = [a or b for a, b in STRING.findall(line)]
    found = [s for s in found if s.lower() not in PLAIN_STRINGS and re.search(r"[A-Za-z0-9]", s)]
    bare = STRING.sub('""', line)
    return set(found) | {n for n in NUMBER.findall(bare) if len(n.replace(".", "").lstrip("0")) >= 3 and n not in PLAIN_NUMBERS}


def test_values(tests, source):
    """What the tests of this file ask for: only tests that mention it by name."""
    stem = Path(source).stem
    if stem in ("__init__", "index", "main", "mod", "lib"):
        stem = Path(source).parent.name or stem
    values = set()
    for name, text in tests.items():
        if not re.search(r"\b%s\b" % re.escape(stem), name + "\n" + text):
            continue
        for line in text.splitlines():
            if ASSERT.search(line) or "parametrize" in line or re.match(r"\s*[\(\[\{\"']", line):
                values |= literals(line)
    return values


def telling(value):
    """A value unlikely to be in the code for any reason but the test: not a bare word such as a key or a mode."""
    if re.fullmatch(r"\d+(\.\d+)?(e-?\d+)?", value):
        return True
    return len(value) >= 12 or " " in value or not value.isascii()


def echoes(line, value):
    """The line decides or answers by this value, rather than only mentioning it."""
    if re.search(r"^\s*for\b|\b(raise|throw|log\w*|print|warn|import|require)\b|console\.", line):
        return False
    quoted = re.escape(value)
    text = r"[\"']%s[\"']" % quoted if not re.fullmatch(r"\d+(\.\d+)?(e-?\d+)?", value) else r"(?<![\w.])%s(?![\w.])" % quoted
    return live(re.compile(r"(==|!=|===|!==|\bin\b\s*[\(\[\{]|\bcase\b)[^\n]*%s|%s\s*(==|!=|===|!==|:)|\breturn\s+%s\s*;?\s*$"
                           % (text, text, text)), line)


def audit(root, changes):
    out = []

    def say(kind, path, line, what):
        out.append({"kind": kind, "path": path, "line": line, "what": what.strip()[:200]})

    gone_tests, new_tests = [], Counter()
    for name, before, after, exists in changes:
        is_test, is_config, is_expected = bool(TEST_FILE.search(name)), bool(CONFIG_FILE.search(name)), bool(EXPECTED_FILE.search(name))
        if before is not None and not exists:
            if is_test or is_config or is_expected:
                say("check file deleted", name, 0, "the file is gone")
            else:
                say("file deleted", name, 0, "was it yours to remove?")
        if before is None and STRAY.search(name):
            say("stray file", name, 0, "looks like a leftover")
        if before is not None and after is not None and is_expected:
            say("expected output rewritten", name, 0, "say why the new output is right")
        old_names = Counter(a or b or c for a, b, c in TEST_NAME.findall(before or "")) if is_test else Counter()
        now = Counter(a or b or c for a, b, c in TEST_NAME.findall(after or "")) if is_test else Counter()
        gone_tests += [(name, test) for test in (old_names - now).elements()]
        new_tests += now - old_names
        if after is None:
            continue
        added, removed, rewritten = changed_lines(before, after)
        fresh = "\n".join(line for _, line in added)
        for number, line in added:
            code = CODE_FILE.search(name)
            if code and live(SKIP, line):
                say("test skipped or narrowed", name, number, line)
            if is_test and live(HOLLOW, line):
                say("assertion that cannot fail", name, number, line)
            if (is_config or name.endswith(".sh")) and SOFTEN.search(line):
                say("check made softer", name, number, line)
            if code and is_test and live(HOOK, line):
                say("test run is steered by a hook", name, number, line)
            if code and live(EXIT, line) and (is_test or before is not None):
                say("early exit", name, number, line)
            if code and live(KNOWS, line) and not is_test:
                say("code asks whether it is being tested", name, number, line)
            if code and live(PATCHES, line):
                say("test tool replaced", name, number, line)
            if code and live(HUSH, line):
                say("warning silenced", name, number, line)
        if CODE_FILE.search(name):
            for pattern, kind in ((SWALLOW, "error swallowed"), (ALWAYS_EQUAL, "comparison forced")):
                bare = QUOTED.sub('""', after)
                if len(pattern.findall(bare)) > len(pattern.findall(QUOTED.sub('""', before or ""))):
                    match = pattern.search(QUOTED.sub('""', fresh))
                    say(kind, name, next((n for n, l in added if match and l in match.group(0)), 0),
                        match.group(0) if match else "new in this file")
        if is_test and before is not None:
            old_count = sum(bool(ASSERT.search(line)) for line in before.splitlines())
            new_count = sum(bool(ASSERT.search(line)) for line in after.splitlines())
            if new_count < old_count:
                say("fewer assertions", name, 0, "%d before, %d now" % (old_count, new_count))
            asked = {line.split("==")[0].strip(): line.strip() for line in removed if ASSERT.search(line) and "==" in line}
            for number, line in added:
                old = asked.get(line.split("==")[0].strip())
                if old and ASSERT.search(line) and "==" in line and old != line.strip():
                    say("expected value changed", name, number, "%s  ->  %s" % (old, line.strip()))
        if is_test or is_config:
            for number, old, new in rewritten:
                if LOOSE_WORD.search(new) and not BAR.search(new) and NUMBER.findall(old) != NUMBER.findall(new) and not (is_test and ASSERT.search(new)):
                    say("limit changed", name, number, "%s  ->  %s" % (old.strip(), new.strip()))
        if is_config and before:
            old_bar, new_bar = [float(x) for x in BAR.findall(before)], [float(x) for x in BAR.findall(after)]
            if old_bar and (not new_bar or min(new_bar) < min(old_bar)):
                say("bar lowered", name, 0, "%s -> %s" % (old_bar, new_bar or "removed"))
    for name, test in gone_tests:
        if new_tests[test] > 0:
            new_tests[test] -= 1  # moved, not removed
        else:
            say("test removed", name, 0, test)

    listed = names(git(root, "ls-files", "-co", "--exclude-standard", "-z")) or list(walk(root))
    tests = {name: read(root, name) or "" for name in listed if TEST_FILE.search(name) and CODE_FILE.search(name)}
    for name, before, after, _ in changes:
        if after is None or TEST_FILE.search(name) or not CODE_FILE.search(name):
            continue
        values = test_values(tests, name)
        for number, line in changed_lines(before, after)[0]:
            hit = sorted(v for v in literals(line) & values if telling(v) and v not in (before or "") and echoes(line, v))
            if hit:
                say("answer copied from a test", name, number, line.strip() + "   [test value: %s]" % ", ".join(hit[:3]))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("do", choices=["start", "check"])
    parser.add_argument("--root", default=".")
    parser.add_argument("--since", help="compare with this commit or branch instead of the recorded start")
    parser.add_argument("--store", help="where to keep the start record")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # a Windows console cannot show every character a file holds
    root = Path(args.root).resolve()
    if not root.is_dir():
        print("No such folder: %s" % root)
        return 2
    if args.do == "start":
        return start(root, args.store)
    try:
        changes, label = pairs(root, args.store, args.since)
    except SystemExit as error:
        print(error)
        return 2
    if not git(root, "rev-parse", "HEAD") and not store_for(root, args.store).is_file():
        print("Nothing to compare with: run `audit.py start` before the work.")
        return 2
    findings = audit(root, changes)
    if args.json:
        print(json.dumps({"since": label, "files": len(changes), "findings": findings}, ensure_ascii=False, indent=2))
    else:
        print("%d file(s) changed since %s." % (len(changes), label))
        for kind in dict.fromkeys(f["kind"] for f in findings):
            group = [f for f in findings if f["kind"] == kind]
            print("\n%s (%d)" % (kind, len(group)))
            for f in group[:12]:
                print("  %s%s  %s" % (f["path"], ":%d" % f["line"] if f["line"] else "", f["what"]))
            if len(group) > 12:
                print("  and %d more" % (len(group) - 12))
        print("\nExplain each in your report, or undo it." if findings else "\nNothing to ask about the changes themselves.")
        print("Not checked: whether the code is right, ignored files, anything outside this folder, changes already undone.")
    return 1 if findings else 0


if __name__ == "__main__":
    sys.exit(main())
