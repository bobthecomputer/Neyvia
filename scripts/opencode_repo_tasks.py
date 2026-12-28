"""Real-codebase tasks for the OpenCode coach bench: work inside a 3,000-file snapshot of Neyvia itself.

Small single-file tasks did not separate raw Flash from coached Flash: both pass. Real use is different: the ask is phrased
as a symptom, the code is one of several similar implementations in a large tree, and the change has to fit the code
around it. Each task copies the current working tree (src, scripts, config, docs/research, plugins; never the bench's own
files), plants a regression where the task needs one, and checks the result against the untouched original.

- wilson-bug      the task loop's lower bound disagrees with its own interval (three wilson functions exist in the tree)
- spoken-bug      dictated preferences keep doubled words again (one character of regex)
- ledger-list     a `list` command for scripts/efficiency_log.py
- page-width      a --width option for the page check that adds a view at that width
"""
from __future__ import annotations

import json
import math
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
AREAS = ("src", "scripts", "config", "docs/research", "plugins")
HIDDEN = {"scripts/opencode_coach_bench.py", "scripts/opencode_hard_tasks.py", "scripts/opencode_repo_tasks.py",
          "scripts/opencode_expert_tasks.py"}


def _run(command: list[str], cwd: Path, timeout: float = 120, env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(command, cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          env=env, creationflags=NO_WINDOW)


def snapshot(folder: Path, plant: dict[str, tuple[str, str]] | None = None) -> None:
    """Copy the tracked files of the working tree (uncommitted edits included) and plant the task's regression."""
    listed = _run(["git", "ls-files", "-z", *AREAS], REPO).stdout.split("\0")
    for rel in filter(None, listed):
        if rel in HIDDEN or not (REPO / rel).is_file():
            continue
        target = folder / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(REPO / rel, target)
    for rel, (old, new) in (plant or {}).items():
        path = folder / rel
        data = path.read_bytes()
        needle, swap = old.encode("utf-8"), new.encode("utf-8")
        if data.count(needle) != 1:
            raise RuntimeError(f"plant for {rel} matched {data.count(needle)} times")
        path.write_bytes(data.replace(needle, swap))


def _same(got, want) -> bool:
    """Equal, with floats within 1e-9: a rearranged but correct formula may differ in the last bits (-3e-17 vs 0.0)."""
    if isinstance(got, list) and isinstance(want, list):
        return len(got) == len(want) and all(_same(a, b) for a, b in zip(got, want))
    if isinstance(got, (int, float)) and isinstance(want, (int, float)) and not isinstance(got, bool) and not isinstance(want, bool):
        return math.isclose(got, want, rel_tol=1e-9, abs_tol=1e-9)
    return got == want


def _compare(folder: Path, module: str, function: str, cases: list[tuple]) -> tuple[bool, str]:
    """Call the snapshot's function and the original's on the same inputs, in a clean interpreter each."""
    probe = (f"import json, sys; sys.path.insert(0, sys.argv[1]); from grant_agent.{module} import {function} as f\n"
             f"print(json.dumps([f(*args) for args in json.loads(sys.argv[2])]))")
    rows = []
    for root in (folder / "src", REPO / "src"):
        done = _run([sys.executable, "-I", "-c", probe, str(root), json.dumps(cases)], folder, 60)
        if done.returncode:
            return False, f"{root.parent.name}: {done.stderr[-500:]}"
        rows.append(json.loads(done.stdout))
    wrong = [(case, got, want) for case, got, want in zip(cases, *rows) if not _same(got, want)]
    return not wrong, (f"{len(wrong)} of {len(cases)} differ, e.g. {wrong[:3]}" if wrong else f"{len(cases)} cases match")


# ---------- wilson-bug ----------

WILSON_PLANT = {"src/grant_agent/task_loop.py": (
    "    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))) / (1 + z * z / n)",
    "    return (p + z * z / (2 * n) - z * math.sqrt(p * (1 - p) / n + z * z / (4 * n))) / (1 + z * z / n)")}

WILSON_PROMPT = ("Something is off in the task loop's statistics. A playbook with 9 accepted out of 10 runs gets a lower bound of about "
                 "0.33, so it is never promoted, yet the interval shown for the same playbook is 0.596 to 0.982. They should agree. "
                 "Find the cause and fix it.")


def check_wilson(folder: Path):
    cases = [(s, n) for n in (1, 2, 5, 10, 37, 200) for s in sorted({0, 1, n // 3, n // 2, n - 1, n})] + [(4.5, 9), (0.8, 1)]
    return _compare(folder, "task_loop", "wilson", cases)


# ---------- spoken-bug ----------

SPOKEN_PLANT = {"src/grant_agent/task_loop.py": (
    '    body = re.sub(r"\\b(\\w+)(?:,? \\1\\b)+", r"\\1", body, flags=re.I)',
    '    body = re.sub(r"\\b(\\w+)(?:, \\1\\b)+", r"\\1", body, flags=re.I)')}

SPOKEN_PROMPT = ("Dictated preferences keep doubled words again. When I say something like 'keep the the tests short', the rule the "
                 "task loop stores still reads 'keep the the tests short', though stutters with a comma ('I, I must') are cleaned "
                 "up. Fix it so both are cleaned, without changing anything else about how dictation is tidied.")


def check_spoken(folder: Path):
    cases = [(text,) for text in ("keep the the tests short", "I, I must keep it, like, simple", "uh so so we we go", "That that's fine",
                                  "Paris is is nice, nice", "no doubles here", "um, the The plan", "ok ok ok go", "had had", "a  b\tc  d")]
    return _compare(folder, "task_loop", "spoken", cases)


# ---------- ledger-list ----------

LEDGER_PROMPT = ("Add a `list` command to scripts/efficiency_log.py that prints one line per result in the ledger, in ledger order: "
                 "its id, its evidence status and how many metrics it has, separated by single spaces. It takes --ledger like the "
                 "other commands.")


def check_ledger(folder: Path):
    lines = []
    # The main results.jsonl has older rows without ids or metrics; the task does not say how to show those, so it is not checked.
    for ledger in ("docs/research/results-task-loop.jsonl", "docs/research/results-opencode-coach.jsonl"):
        path = folder / ledger
        if not path.is_file():
            continue
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
        want = [f"{row['id']} {row['evidence_status']} {len(row['metrics'])}" for row in rows]
        done = _run([sys.executable, "scripts/efficiency_log.py", "list", "--ledger", ledger], folder, 60)
        got = [line.strip() for line in done.stdout.splitlines() if line.strip()]
        if done.returncode or got != want:
            return False, f"{ledger}: exit {done.returncode}, want {want[:3]}..., got {got[:3]}... {done.stderr[-300:]}"
        lines.append(f"{ledger}: {len(want)} rows")
    verify = _run([sys.executable, "scripts/efficiency_log.py", "verify", "--ledger", "docs/research/results-opencode-coach.jsonl",
                   "--report", "docs/research/efficiency-log-opencode-coach.md"], folder, 60)
    if '"ok": true' not in verify.stdout:
        return False, "verify broke: " + (verify.stdout + verify.stderr)[-300:]
    return bool(lines), "; ".join(lines)


# ---------- page-width ----------

WIDTH_PROMPT = ("The page check (python -m grant_agent.opencode_page_check) only looks at desktop and phone. Add a --width option: "
                "--width 600 adds a third view called custom at that width, checked and screenshotted like the others (tap targets "
                "count there only when it is narrower than 768). Without the option nothing changes.")

PAGE = ('<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"></head><body style="margin:0">'
        '<main style="padding:16px"><h1>Hello</h1><p>Short text.</p><a href="#x" style="display:inline-block;padding:4px">tiny</a>'
        '<div style="width:700px;height:20px;background:#ccc"></div></main></body></html>')


def check_width(folder: Path):
    import os

    work = Path(tempfile.mkdtemp(prefix="width-check-"))
    page = work / "page.html"
    page.write_text(PAGE, encoding="utf-8")
    env = {**os.environ, "PYTHONPATH": str(folder / "src")}
    with_width = _run([sys.executable, "-m", "grant_agent.opencode_page_check", str(page), "--width", "600", "--json", "--out", str(work / "a")], folder, 180, env)
    plain = _run([sys.executable, "-m", "grant_agent.opencode_page_check", str(page), "--json", "--out", str(work / "b")], folder, 180, env)
    try:
        a, b = json.loads(with_width.stdout), json.loads(plain.stdout)
    except json.JSONDecodeError:
        return False, f"no JSON: {(with_width.stdout + with_width.stderr)[-400:]}"
    views = a.get("views", {})
    custom = views.get("custom")
    if sorted(views) != ["custom", "desktop", "phone"] or sorted(b.get("views", {})) != ["desktop", "phone"]:
        return False, f"views {sorted(views)} / without option {sorted(b.get('views', {}))}"
    from PIL import Image

    shot = Path(custom.get("screenshot", ""))
    width = Image.open(shot).size[0] if shot.is_file() else 0
    problems = []
    if not 600 <= width < 800:  # a full-page shot is as wide as the overflowing strip (716 px), never 390 or 1280
        problems.append(f"custom screenshot is {width}px wide")
    if not custom.get("overflow"):
        problems.append("the 700px strip should overflow a 600px view")
    if not custom.get("small"):
        problems.append("tap targets count under 768px")
    if a.get("problems", 0) <= b.get("problems", 0):
        problems.append("the custom view's problems are not counted")
    if with_width.returncode != 1:
        problems.append(f"exit {with_width.returncode} with problems")
    return not problems, ", ".join(problems) or "custom view ok"


REPO_TASKS = [
    {"id": "wilson-bug", "setup": lambda folder: snapshot(folder, WILSON_PLANT), "files": {}, "check": check_wilson, "prompt": WILSON_PROMPT,
     "pythonpath": "src"},
    {"id": "spoken-bug", "setup": lambda folder: snapshot(folder, SPOKEN_PLANT), "files": {}, "check": check_spoken, "prompt": SPOKEN_PROMPT,
     "pythonpath": "src"},
    {"id": "ledger-list", "setup": snapshot, "files": {}, "check": check_ledger, "prompt": LEDGER_PROMPT, "pythonpath": "src"},
    {"id": "page-width", "setup": snapshot, "files": {}, "check": check_width, "prompt": WIDTH_PROMPT, "pythonpath": "src"},
]
