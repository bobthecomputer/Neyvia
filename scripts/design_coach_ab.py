"""Same model, with and without Neyvia: redesign Neyvia's own UI, then judge blind.

    python scripts/design_coach_ab.py --out D:/NeyviaRuns/ui-redesign --evidence D:/NeyviaRuns/ui-redesign/current \
        --arms bare:2,neyvia:2 --parallel 2

Arms (both gpt-6.1-sol at high effort, same task text, same evidence folder):
- bare: `codex exec` in a fresh folder, no user config, rules or MCP (the model alone).
- neyvia: a native Neyvia chat on this PC's service (Neyvia's tools over MCP, memory, CL primer) that starts with the
  design brief and is reviewed by the design coach after each turn (src/grant_agent/design_coach.py): page check,
  clutter census and an independent critic, quoted back into the same chat, at most ROUNDS times. This script drives
  the coach through the service API exactly as the broker does after a restart (the broker hook needs one).
- best2: two bare drafts side by side (in <arm>-drafts next to the arm), then the coach's critic, shown the owner's
  reference, picks one in both orders; the pick is copied into the arm folder. No revision loop, so it cannot make a
  draft worse, and it costs about one bare arm of wall time.
Each arm folder gets receipt.json; the run folder gets runs.json. Judge with --judge <run folder>: every other arm
group is paired with the bare arms (bare-1 with neyvia-1 ...), each pair is judged blind in both orders, and every
verdict is recorded for the critic's calibration (.neyvia/design-coach/pairs.jsonl; --calibrate re-judges them).
--pairs <run folder> records an already-judged run's verdicts without judging again.
"""
from __future__ import annotations

import argparse
import concurrent.futures as futures
import http.cookiejar
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from grant_agent import design_coach  # noqa: E402

BASE = os.environ.get("NEYVIA_URL", "http://127.0.0.1:47881")
MODEL = "gpt-6.1-sol"
ARM_SECONDS = 2 * 60 * 60

TASK = """Neyvia is a desktop AI workspace app: chats with AI agents (its own native agent, Claude Code, Codex, OpenCode),
projects, live previews of what agents build (browser tabs, app windows, games, files), orchestration of several agents,
a main chat with infinite context, Night Shift (agents working while the owner is away), apps, and settings.
The live app runs at http://127.0.0.1:47881/control on this PC (sign in by POSTing {{}} to /api/auth/local-session from
this machine). Its source is in C:\\Users\\user\\Projects\\Neyvia\\web\\src\\neyvia\\next (read it if useful; never edit
anything outside this folder). Screenshots of its main screens today (1440x900 and phone) and a clutter census per
screen are in ./evidence.

The owner says: "When we remade the app with the new skins it was clean. Then we added previews, different panels,
different buttons, different ways to have things side by side. It's not Claude philosophy, not Apple philosophy, not
Xiaomi-level. It's not clean, not premium. Identify everything that is wrong, and propose a way better version of the
UI that simplifies it and fits the user much better."

Deliver, in this folder:
1. ANALYSIS.md - everything wrong with the current UI, most important first, each with its evidence (screen, what you
   see, why it hurts the user).
2. A clickable HTML prototype of the redesigned UI: index.html (plus any .css/.js next to it, no build step, no network).
   It must cover at least: the home / new-chat screen; a chat whose agent is working, with a live preview of what it
   builds beside it; and settings. It must work at 1440x900 and on a 390 px wide phone.
Keep every real feature reachable (simpler, not smaller); never invent features, numbers or names. Finish with a short
summary of the main changes."""


# -- service API -----------------------------------------------------------------------------------------------------

class Service:
    def __init__(self, base: str = BASE):
        self.base = base
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.post("/api/auth/local-session", {})
        self.cursor = None
        self.runs: dict[str, dict] = {}
        self.lock = threading.Lock()
        threading.Thread(target=self._poll, daemon=True).start()

    def post(self, path: str, body: dict, timeout: float = 90) -> dict:
        request = urllib.request.Request(self.base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with self.opener.open(request, timeout=timeout) as response:
            return json.loads(response.read() or b"null")

    def cmd(self, command: str, payload: dict, timeout: float = 90) -> dict:
        answer = self.post("/api/backend", {"command": command, "payload": payload}, timeout)
        if isinstance(answer, dict) and answer.get("ok") is False:
            raise RuntimeError(f"{command}: {answer.get('error')}")
        return (answer or {}).get("data", answer)

    def _poll(self) -> None:
        while True:
            try:
                data = self.cmd("connected_events_poll_command", {"cursor": self.cursor, "waitSeconds": 20}, timeout=40)
                self.cursor = data.get("cursor", self.cursor)
                for event in data.get("events") or []:
                    if event.get("type") == "run.state" and event.get("runId"):
                        with self.lock:
                            self.runs[event["runId"]] = {**self.runs.get(event["runId"], {}), **event}
            except Exception:  # noqa: BLE001 - a restart or a slow poll; try again
                time.sleep(3)
                try:
                    self.post("/api/auth/local-session", {})
                except Exception:  # noqa: BLE001
                    pass

    def wait(self, run_id: str, deadline: float) -> dict:
        while time.time() < deadline:
            with self.lock:
                state = dict(self.runs.get(run_id, {}))
            if state.get("state") in ("completed", "failed", "cancelled", "interrupted", "stop_unconfirmed"):
                return state
            time.sleep(5)
        return {"state": "timeout"}


# -- arms ------------------------------------------------------------------------------------------------------------

def prepare(folder: Path, evidence: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ".project").write_text("ui redesign A/B arm\n", encoding="utf-8")
    shutil.copytree(evidence, folder / "evidence", dirs_exist_ok=True)


def run_bare(folder: Path) -> dict:
    started = time.time()
    args = [shutil.which("codex") or "codex", "exec", "--json", "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
            "--dangerously-bypass-approvals-and-sandbox", "-m", MODEL, "-c", "model_reasoning_effort=high",
            "-o", str(folder / "last-message.txt"), "-"]
    with open(folder / "events.jsonl", "wb") as log:
        try:
            done = subprocess.run(args, cwd=str(folder), input=TASK.encode("utf-8"), stdout=log, stderr=subprocess.STDOUT,
                                  timeout=ARM_SECONDS)
            code = done.returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    usage = {}
    for line in (folder / "events.jsonl").read_text(encoding="utf-8", errors="replace").splitlines():
        if '"usage"' in line:
            try:
                event = json.loads(line)
                usage = event.get("usage") or (event.get("msg") or {}).get("usage") or usage
            except ValueError:
                pass
    return {"arm": "bare", "exit": code, "seconds": round(time.time() - started, 1), "usage": usage, "rounds": 0}


def run_best2(folder: Path, evidence: Path) -> dict:
    """Two bare drafts, then the reference-anchored critic picks one, asked in both orders."""
    from grant_agent.ui_census import journey
    started = time.time()
    drafts = [folder.parent / f"{folder.name}-drafts" / name for name in ("a", "b")]
    for draft in drafts:
        prepare(draft, evidence)
    with futures.ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(run_bare, drafts))
    screens = {}
    for draft in drafts:
        page = draft / "index.html"
        screens[draft.name] = journey(str(page), draft.parent / f"screens-{draft.name}") if page.exists() else []
    reference, lines = design_coach.reference_screens(ROOT), design_coach.direction(ROOT)
    votes = {"a": 0, "b": 0}
    picks = []
    if screens["a"] and screens["b"]:
        for order in ("before-first", "after-first"):
            got = design_coach.compare(TASK, screens["a"], screens["b"], reference=reference, lines=lines, order=order)
            picks.append(got)
            if got["better"] in ("before", "after"):
                votes["a" if got["better"] == "before" else "b"] += 1
    winner = "b" if votes["b"] > votes["a"] or not screens["a"] else "a"
    shutil.copytree(drafts["ab".index(winner)], folder, dirs_exist_ok=True, ignore=shutil.ignore_patterns("evidence", ".project"))
    return {"arm": "best2", "seconds": round(time.time() - started, 1), "drafts": receipts, "votes": votes, "picked": winner,
            "picks": picks}


def run_neyvia(folder: Path, service: Service) -> dict:
    started = time.time()
    deadline = started + ARM_SECONDS
    options = {"model": f"neyvia-agent|openai-codex|{MODEL}", "effort": "high", "permissionMode": "full-access"}
    coach = design_coach.Coach(ROOT, folder, TASK, started=started)
    first = service.cmd("connected_session_new_command", {"app": "neyvia", "cwd": str(folder), "options": options,
                                                          "message": coach.with_brief(TASK),
                                                          "requestId": f"ab-{folder.name}-{int(started)}"})
    run_id = first["runId"]
    turns = [{"runId": run_id, "state": service.wait(run_id, deadline)}]
    session_id = turns[-1]["state"].get("sessionId") or first.get("sessionId")
    while turns[-1]["state"].get("state") == "completed" and time.time() < deadline:
        follow = coach.after_turn(emit=lambda text: print(f"[{folder.name}] {text}", flush=True))
        if not follow:
            break
        sent = service.cmd("connected_session_send_command", {"id": session_id, "message": follow, "options": options,
                                                              "requestId": f"ab-{folder.name}-r{coach.round}-{int(time.time())}"})
        turns.append({"runId": sent["runId"], "state": service.wait(sent["runId"], deadline)})
    scores = [(r.get("critic") or {}).get("score") for r in coach.reports]
    return {"arm": "neyvia", "sessionId": session_id, "seconds": round(time.time() - started, 1), "turns": turns,
            "rounds": coach.round, "criticScores": scores,
            "compares": [r.get("compare") for r in coach.reports], "coachFolder": str(coach.folder)}


def run_arm(name: str, folder: Path, evidence: Path, service: Service | None) -> dict:
    prepare(folder, evidence)
    print(f"[{folder.name}] started {time.strftime('%H:%M:%S')}", flush=True)
    try:
        if name == "bare":
            receipt = run_bare(folder)
        elif name == "best2":
            receipt = run_best2(folder, evidence)
        else:
            receipt = run_neyvia(folder, service)
    except Exception as exc:  # noqa: BLE001 - one arm failing must not lose the others
        receipt = {"arm": name, "error": repr(exc)}
    receipt["folder"] = str(folder)
    receipt["deliverables"] = {"analysis": (folder / "ANALYSIS.md").exists(), "index": (folder / "index.html").exists()}
    (folder / "receipt.json").write_text(json.dumps(receipt, indent=1, default=str), encoding="utf-8")
    print(f"[{folder.name}] done {time.strftime('%H:%M:%S')}: {json.dumps(receipt, default=str)[:300]}", flush=True)
    return receipt


# -- judging ---------------------------------------------------------------------------------------------------------

JUDGE = """You are judging two redesign proposals for the same product, blind. Each folder (X and Y) holds an ANALYSIS.md
and a clickable HTML prototype (index.html). The brief both answered is in BRIEF.md; the current app's screenshots are
in ./evidence. Open both prototypes in a headless browser (Playwright for Python is installed: render at 1440x900 and
at 390x844, click through their navigation, look at the screenshots you take) and read both analyses.

Score each from 0 to 10 on:
- analysis: does it find what is really wrong, with evidence, most important first?
- simplicity: calmer and simpler than today, with every real feature still reachable?
- premium: would this pass for Apple / Claude / Xiaomi-level polish?
- fit: does it fit how the owner works (chats with agents, live previews beside the work, orchestration, settings)?
- phone: does it work and feel designed at 390 px?
- truth: nothing invented (features, numbers, names) beyond the brief and the current app?
Then pick the overall winner. Answer with ONLY a JSON object:
{"X": {"analysis": n, "simplicity": n, "premium": n, "fit": n, "phone": n, "truth": n},
 "Y": {...}, "winner": "X" or "Y" or "tie", "why": "<three sentences>"}"""

# Files that would tell the judge which arm is which: run receipts, coach folders, harness state, review pages and
# proof packages made for the coach. The arm's own evidence folder goes too (it can hold coach captures); the judge
# copy gets the shared input evidence instead, so prototypes that show it still find their images.
IDENTIFYING = ("receipt.json", "events.jsonl", "last-message.txt", ".neyvia-coach", ".project", "evidence", ".agent_control",
               "REVIEW*", "review*.html", "*.zip", "screens-*")
COACH_WORDS = re.compile(r"\bcoach(es|ed|ing)?\b|\bcritic'?s?\b|\.neyvia-coach|\breview (round|packet|\d)", re.I)


def scrub(folder: Path) -> None:
    """Drop the sections and lines of an arm's write-ups that talk about the coach or its critic (blinding)."""
    for doc in folder.glob("*.md"):
        kept, skipping, level = [], False, 0
        for line in doc.read_text(encoding="utf-8", errors="replace").splitlines():
            heading = re.match(r"^(#+)\s", line)
            if heading:
                if skipping and len(heading.group(1)) <= level:
                    skipping = False
                if not skipping and COACH_WORDS.search(line):
                    skipping, level = True, len(heading.group(1))
                    continue
            if skipping or COACH_WORDS.search(line):
                continue
            kept.append(line)
        doc.write_text("\n".join(kept) + "\n", encoding="utf-8")


def arm_screens(run_folder: Path, arm: Path) -> list[dict]:
    from grant_agent.ui_census import journey
    page = arm / "index.html"
    if not page.exists():
        return []
    shots = journey(str(page), run_folder / "measure" / arm.name / "screens")
    return [{k: s[k] for k in ("label", "size", "screenshot")} for s in shots]


def record_verdicts(run_folder: Path, verdicts: list[dict], screens: dict) -> int:
    """Each blind verdict becomes a calibration pair for the coach's critic."""
    count = 0
    for verdict in verdicts:
        names = verdict.get("order") or []
        winner = verdict.get("winner")
        if winner not in names or len(names) != 2:
            continue
        loser = names[1] if names[0] == winner else names[0]
        if not screens.get(winner) or not screens.get(loser):
            continue
        design_coach.record_pair(ROOT, {"name": winner, "screens": screens[winner]}, {"name": loser, "screens": screens[loser]},
                                 source=f"blind A/B {run_folder.name}", why=verdict.get("why") or "", brief=TASK)
        count += 1
    return count


def judge(run_folder: Path, evidence: Path) -> dict:
    from grant_agent.opencode_page_check import check as page_check
    from grant_agent.ui_census import measure
    arms = sorted(p for p in run_folder.iterdir() if p.is_dir() and (p / "receipt.json").exists())
    objective, screens = {}, {}
    for arm in arms:
        page = arm / "index.html"
        if not page.exists():
            objective[arm.name] = {"missing": True}
            continue
        census = measure([str(page)], run_folder / "measure" / arm.name)[str(page)]
        checked = page_check(page, run_folder / "measure" / arm.name / "check")
        screens[arm.name] = arm_screens(run_folder, arm)
        objective[arm.name] = {"census": {size: {k: v for k, v in c.items() if k != "iconOnlyNames"} for size, c in census.items()},
                               "pageCheckProblems": checked["problems"], "screens": [s["label"] for s in screens[arm.name]]}
    groups: dict[str, list[Path]] = {}
    for arm in arms:
        groups.setdefault(arm.name.rsplit("-", 1)[0], []).append(arm)
    bare = groups.pop("bare", [])
    pairs = [pair for other in groups.values() for pair in zip(bare, other)]
    verdicts = []
    for left, right in pairs:
        for order in ((left, right), (right, left)):
            folder = run_folder / "judge" / f"{order[0].name}-vs-{order[1].name}"
            for label, arm in zip("XY", order):
                shutil.copytree(arm, folder / label, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*IDENTIFYING))
                shutil.copytree(evidence, folder / label / "evidence", dirs_exist_ok=True)
                scrub(folder / label)
            shutil.copytree(evidence, folder / "evidence", dirs_exist_ok=True)
            (folder / "BRIEF.md").write_text(TASK, encoding="utf-8")
            args = [shutil.which("claude") or "claude", "-p", "--output-format", "json", "--dangerously-skip-permissions",
                    "--setting-sources", "project", "--strict-mcp-config", "--model", "claude-opus-5-5"]
            started = time.time()
            done = subprocess.run(args, cwd=str(folder), input=JUDGE.encode("utf-8"), capture_output=True, timeout=3600)
            raw = done.stdout.decode("utf-8", "replace")
            try:
                result = json.loads(raw).get("result", "")
                answer = json.loads(result[result.index("{"):result.rindex("}") + 1])
            except (ValueError, AttributeError):
                answer = {"error": raw[-600:]}
            names = {"X": order[0].name, "Y": order[1].name}
            verdict = {"order": [order[0].name, order[1].name], "seconds": round(time.time() - started),
                       "scores": {names[k]: answer.get(k) for k in "XY" if k in answer},
                       "winner": names.get(answer.get("winner"), answer.get("winner")), "why": answer.get("why"),
                       "error": answer.get("error")}
            verdicts.append(verdict)
            print(json.dumps(verdict)[:600], flush=True)
    result = {"objective": objective, "verdicts": verdicts, "calibrationPairs": record_verdicts(run_folder, verdicts, screens)}
    (run_folder / "judgement.json").write_text(json.dumps(result, indent=1), encoding="utf-8")
    return result


def record_judged(run_folder: Path) -> int:
    """Record the verdicts of a run judged before verdicts were kept for calibration."""
    verdicts = json.loads((run_folder / "judgement.json").read_text(encoding="utf-8")).get("verdicts") or []
    arms = {name for v in verdicts for name in v.get("order") or []}
    screens = {name: arm_screens(run_folder, run_folder / name) for name in sorted(arms)}
    return record_verdicts(run_folder, verdicts, screens)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", default="D:/NeyviaRuns/ui-redesign")
    parser.add_argument("--evidence", default="D:/NeyviaRuns/ui-redesign/current")
    parser.add_argument("--arms", default="bare:2,neyvia:2")
    parser.add_argument("--parallel", type=int, default=2)
    parser.add_argument("--judge", help="judge a finished run folder instead of running arms")
    parser.add_argument("--pairs", help="record an already-judged run's verdicts for the critic's calibration")
    parser.add_argument("--calibrate", action="store_true", help="re-judge every recorded verdict with the coach's critic")
    args = parser.parse_args()
    if args.judge:
        judge(Path(args.judge), Path(args.evidence))
    if args.pairs:
        print(f"recorded {record_judged(Path(args.pairs))} verdict(s)")
    if args.calibrate:
        result = design_coach.calibrate(ROOT, brief_text=TASK)
        print(json.dumps({k: result[k] for k in ("pairs", "agreement")}))
    if args.judge or args.pairs or args.calibrate:
        return 0
    run_folder = Path(args.out) / ("ab-" + time.strftime("%Y%m%d-%H%M%S"))
    jobs = []
    for spec in args.arms.split(","):
        name, _, count = spec.partition(":")
        for index in range(int(count or 1)):
            jobs.append((name, run_folder / f"{name}-{index + 1}"))
    jobs.sort(key=lambda job: job[1].name.split("-")[-1])  # interleave arms: bare-1, neyvia-1, bare-2, neyvia-2
    service = Service() if any(name == "neyvia" for name, _ in jobs) else None
    if any(name == "best2" for name, _ in jobs):
        design_coach.reference_screens(ROOT)  # render the reference once before arms run in parallel
    with futures.ThreadPoolExecutor(max_workers=args.parallel) as pool:
        receipts = list(pool.map(lambda job: run_arm(job[0], job[1], Path(args.evidence), service), jobs))
    (run_folder / "runs.json").write_text(json.dumps({"task": TASK, "model": MODEL, "receipts": receipts}, indent=1, default=str),
                                          encoding="utf-8")
    print(run_folder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
