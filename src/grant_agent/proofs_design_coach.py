"""Contracts for the design coach (src/grant_agent/design_coach.py), the clutter census and journey (ui_census.py), and
the UI-redesign A/B's blinding (scripts/design_coach_ab.py).

Pages are rendered for real (headless Chromium on this PC); the critic and its comparisons are scripted stand-ins, so
no model account is needed. The live A/B and `design_coach calibrate` are where the real critic is measured.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

CLUTTERED = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{margin:0;font:14px Arial}h1{font:italic 32px Georgia}button{font:11px monospace;padding:1px 3px}
.wide{width:1600px;height:20px;background:#ccc}</style></head><body>
<header><button>&#9881;</button><button>&#9733;</button><button>&#9776;</button><button>Share</button>
<button aria-label="Search"><svg width="12" height="12"></svg></button><button><svg width="12" height="12"></svg></button></header>
<h1>Tasks</h1><p>One task</p><div class="wide"></div></body></html>"""

CALM = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{margin:0;padding:24px;font:16px system-ui}h1{font:600 28px Georgia}button{font:16px system-ui;padding:12px 20px}</style>
</head><body><h1>Tasks</h1><p>One task</p><button>Add a task</button></body></html>"""

# A small hash-routed prototype: nav links, a recent chat row that opens a chat, settings.
ROUTED = """<!doctype html><html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<style>body{margin:0;font:15px system-ui;display:flex}nav{width:180px;padding:12px}main{padding:16px}a,button{display:block;margin:6px 0;padding:10px}</style>
</head><body><nav><a href="#home">Home</a><a href="#night">Night Shift</a><a href="#settings">Settings</a></nav>
<main id="view"></main><script>
const views = {home: '<h1>What would you like to do today?</h1><section><h2>Recent</h2><button id="row">Fix the login page</button></section>',
  night: '<h1>Night Shift</h1><p>Nothing ran last night.</p>', settings: '<h1>Settings</h1><p>Theme: Forest</p>',
  chat: '<h1>Fix the login page</h1><p>The agent is working. Preview beside the chat.</p>'};
function show(){ const v = (location.hash || '#home').slice(1); document.getElementById('view').innerHTML = views[v] || views.home;
  const row = document.getElementById('row'); if (row) row.onclick = () => { document.getElementById('view').innerHTML = views.chat; }; }
addEventListener('hashchange', show); show();
</script></body></html>"""


def _critic(score: float, unseen=()):
    def fake(brief, screens, **_):
        assert screens and all(Path(s["screenshot"]).exists() for s in screens), screens
        return {"score": score, "verdict": "scripted", "issues": [{"where": "header", "problem": "four tiny icon buttons",
                                                                    "fix": "one labeled primary action"}], "unseen": list(unseen)}
    return fake


def _compare(better: str):
    calls = []

    def fake(brief, before, after, **kw):
        calls.append(kw.get("order"))
        return {"better": better, "why": "scripted", "order": kw.get("order") or "before-first"}
    fake.calls = calls
    return fake


def _census_procedure(work: Path) -> dict:
    from .ui_census import measure, over_budget
    page = work / "census" / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(CLUTTERED, encoding="utf-8")
    report = measure([str(page)], work / "census" / "shots")[str(page)]
    desktop, phone = report["desktop"], report["phone"]
    assert desktop["controls"] == 6, desktop
    assert desktop["iconOnly"] == 2 and desktop["unnamedIcons"] == 1, desktop  # the aria-labelled icon is named
    assert desktop["smallTargets"] == 6, desktop
    assert set(desktop["fontFamilies"]) >= {"Arial", "Georgia", "monospace"}, desktop
    notes = over_budget(phone, "phone")
    assert any("tap targets" in n for n in notes) and any("1 icon controls have no name" in n for n in notes), notes
    assert not any("font" in n for n in notes), notes  # a second family is the direction, not a fault
    assert Path(desktop["screenshot"]).exists() and Path(phone["screenshot"]).exists()
    return {"desktop": {k: desktop[k] for k in ("controls", "iconOnly", "unnamedIcons", "smallTargets", "fontFamilies")}, "phoneBudget": notes}


def _journey_procedure(work: Path) -> dict:
    from .ui_census import journey
    page = work / "journey" / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(ROUTED, encoding="utf-8")
    screens = journey(str(page), work / "journey" / "shots")
    desktop = [s["label"] for s in screens if s["size"] == "desktop"]
    assert desktop[0] == "opening screen", desktop
    assert desktop[1] == "Settings", desktop  # settings first, then a chat from the recent list
    assert "Fix the login page" in desktop and "Night Shift" in desktop, desktop
    assert "Home" not in desktop, desktop  # same text as the opening screen: dropped
    assert any(s["size"] == "phone" for s in screens) and all(Path(s["screenshot"]).exists() for s in screens)
    return {"screens": [(s["size"], s["label"]) for s in screens]}


def _brief_procedure(work: Path) -> dict:
    from . import design_coach
    from .design_coach import Coach
    found = design_coach.direction(ROOT)
    assert found["guidance"] and found["pitfalls"], found
    neyvia = design_coach.brief(ROOT, "Redesign the Neyvia home screen", work, references=[])
    for line in found["guidance"]:
        assert json.dumps(line, ensure_ascii=False) in neyvia, line  # every guidance line of the manual, verbatim
    for pit in found["pitfalls"]:
        assert f"X {pit['failure']} -> {pit['recovery']}" in neyvia, pit
    assert "Newsreader" in neyvia and "One sans family" not in neyvia and "labeled controls beat" not in neyvia
    other = design_coach.brief(ROOT, "Redesign the landing page of my bakery site", work, references=[])
    assert "M design " not in other and "S reference" not in other and other.startswith(design_coach.BRIEF_MARK)
    with_ref = design_coach.brief(ROOT, "Redesign the Neyvia home", work,
                                  references=[{"label": "reference: home", "size": "desktop", "screenshot": "C:/ref/home.png"}])
    assert 'E "reference: home" desktop "C:/ref/home.png"' in with_ref, with_ref
    coach = Coach(ROOT, work, "Redesign the Neyvia home", references=[])
    first = coach.with_brief("Redesign the Neyvia home")  # the call the broker makes for the turn's first message
    assert first.startswith(design_coach.BRIEF_MARK) and first.rstrip().endswith("Redesign the Neyvia home")
    assert Coach.for_turn(ROOT, {"app": "neyvia"}, first, str(work)) is None  # a briefed message is never coached twice
    from .memory_recall import visible_chat_text
    assert visible_chat_text(coach.with_brief("Redesign the Neyvia home\n\nKeep it green.")) == "Redesign the Neyvia home\n\nKeep it green."
    # 18 Nov: a robotics task "to run in Neyvia" that mentions its robot24-dashboard folder and the dashboard on port
    # 8000 got the whole Neyvia design brief, and its chat title became the brief's first line.
    robot = ("Task for GPT-6.2 Sol in Neyvia.\nRead outputs\\robot24-dashboard (README.md, dashboard\\*.py).\n"
             "Dashboard on port 8000, public link through Tailscale Funnel.\n4. DEPLOY\nInstall the new version and check "
             "after install that the dashboard, sensors and Funnel link work.")
    assert not design_coach.is_ui_task(robot) and not design_coach.for_neyvia(ROOT, robot, work)
    assert Coach.for_turn(ROOT, {"app": "neyvia"}, robot, str(work)) is None
    for asked in ("Make the dashboard calmer and less cluttered", "Restyle the sidebar", "Build a mock-up of a weather app"):
        assert design_coach.is_ui_task(asked), asked
    for asked in ("Fix the crash when the dashboard starts on port 8000", "Update robot24-dashboard/server.py to log errors"):
        assert not design_coach.is_ui_task(asked), asked
    return {"neyviaLines": neyvia.count("\n"), "otherLines": other.count("\n"), "manualGuidance": len(found["guidance"])}


def _loop_procedure(work: Path) -> dict:
    from . import design_coach
    from .design_coach import Coach
    folder = work / "loop"
    folder.mkdir(parents=True, exist_ok=True)
    asked = "Redesign the task list screen so it feels calm and premium."
    assert design_coach.is_ui_task(asked) and not design_coach.is_ui_task("Fix the failing import in report.py")
    assert Coach.for_turn(".", {"app": "neyvia"}, "Fix the failing import in report.py", str(folder)) is None
    assert Coach.for_turn(".", {"app": "neyvia"}, design_coach.with_brief(".", asked), str(folder)) is None  # already coached
    assert Coach.for_turn(".", {"app": "neyvia"}, asked, None) is None  # no folder, nothing to render
    coach = Coach.for_turn(ROOT, {"app": "neyvia"}, asked, str(folder))
    assert coach is not None and not coach.neyvia and coach.references == []
    coach.started = time.time() - 5
    coach.critic_fn, coach.compare_fn = _critic(4, unseen=["settings"]), _compare("after")
    assert coach.after_turn() is None and coach.round == 0  # the turn wrote no page: nothing to review
    (folder / "index.html").write_text(CLUTTERED, encoding="utf-8")
    first = coach.after_turn()
    assert first and coach.round == 1, first
    for evidence in ("R design-coach.review fail score:4 -page-check -critic", "S screens #", 'E "opening screen" desktop',
                     "X header: four tiny icon buttons -> one labeled primary action", "scrolls sideways", "small tap target",
                     'Q unseen "settings"', "G review: score >= 8"):
        assert evidence in first, (evidence, first)
    assert coach.after_turn() is None and coach.round == 1  # an unchanged page ends the loop
    (folder / "index.html").write_text(CLUTTERED.replace("One task", "Two tasks"), encoding="utf-8")
    second = coach.after_turn()
    assert second and coach.round == 2 and "D since review 1: after" in second, second
    (folder / "index.html").write_text(CALM, encoding="utf-8")
    coach.critic_fn = _critic(9)
    last = coach.after_turn()
    assert last is None and coach.round == 3, (last, coach.round)  # the last review records where it ended, asks nothing
    final = coach.reports[-1]
    assert final["critic"]["score"] == 9 and not final["issues"], final["issues"]
    assert (coach.folder / "round-3" / "report.json").exists()
    assert coach.after_turn() is None  # rounds used up
    return {"rounds": coach.round, "scores": [r["critic"]["score"] for r in coach.reports],
            "issuesPerRound": [len(r["issues"]) for r in coach.reports]}


def _keep_best_procedure(work: Path) -> dict:
    from unittest.mock import patch
    from . import design_coach
    folder = work / "keep"
    folder.mkdir(parents=True, exist_ok=True)

    def journey(page, out):
        out.mkdir(parents=True, exist_ok=True)
        (out / "home.png").write_bytes(Path(page).read_bytes())
        return [{"label": "home", "size": "desktop", "screenshot": str(out / "home.png")}]
    coach = design_coach.Coach(ROOT, folder, "Redesign the task list screen", started=time.time() - 5, critic_fn=_critic(6),
                               references=[], journey_fn=journey)
    (folder / "index.html").write_text(CALM, encoding="utf-8")
    trusted = {"trusted": True, "agreement": 1, "pairs": 30, "why": "scripted"}
    with patch.object(design_coach, "trust", return_value=trusted), patch("grant_agent.opencode_page_check.check", return_value={}):
        coach.after_turn()
        # The next version is judged worse than the one before it, and the person saved a file meanwhile.
        coach.compare_fn = worse = _compare("before")
        (folder / "index.html").write_text(CLUTTERED, encoding="utf-8")
        (folder / "notes.md").write_text("the person's own", encoding="utf-8")
        coach.after_turn()
    assert coach.round == 2 and worse.calls and coach.reports[-1]["compare"]["better"] == "before", coach.reports
    assert (folder / "index.html").read_text(encoding="utf-8") == CLUTTERED
    assert (folder / "notes.md").read_text(encoding="utf-8") == "the person's own"
    first = coach.snapshots[1][str(folder / "index.html")]
    assert Path(first).read_text(encoding="utf-8") == CALM  # the earlier version is kept beside the review
    return {"compareCalls": worse.calls, "newestFilesStay": True}


def _calibration_procedure(work: Path) -> dict:
    from . import design_coach
    root = work / "calroot"
    (root / "config").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "config" / "design_coach.json", root / "config" / "design_coach.json")
    conf = json.loads((root / "config" / "design_coach.json").read_text(encoding="utf-8"))
    conf["references"] = []
    (root / "config" / "design_coach.json").write_text(json.dumps(conf), encoding="utf-8")
    assert design_coach.trust(root)["trusted"]  # never calibrated: the critic steers
    shot = work / "census" / "shots" / "01-desktop.png"
    for n in range(3):
        design_coach.record_pair(root, {"name": f"win-{n}", "screens": [{"label": "home", "size": "desktop", "screenshot": str(shot)}]},
                                 {"name": f"lose-{n}", "screens": [{"label": "home", "size": "desktop", "screenshot": str(shot)}]},
                                 source="contract", why="scripted")
    # A critic that always prefers the first version shown agrees with half the judgements: below 70%, it loses its say.
    biased = design_coach.calibrate(root, compare_fn=lambda b, before, after, **kw: {"better": "before" if kw["order"] == "before-first" else "after"})
    assert biased["pairs"] == 3 and biased["agreement"] == 0.5, biased
    verdict = design_coach.trust(root)
    assert not verdict["trusted"] and "50%" in verdict["why"], verdict
    report = {"critic": {"score": 3, "issues": [{"where": "home", "problem": "p", "fix": "f"}], "unseen": ["settings"]}, "checks": {}, "budget": []}
    assert design_coach.issues(report, trusted=False) == []
    told = design_coach.continuation(report, [], 1, trusted=verdict)
    assert "Q the critic's opinions are left out" in told, told
    good = design_coach.calibrate(root, compare_fn=lambda b, before, after, **kw: {"better": "after"})
    assert good["agreement"] == 1.0 and design_coach.trust(root)["trusted"]
    return {"biased": biased["agreement"], "good": good["agreement"], "why": verdict["why"]}


def _ab_blind_procedure(work: Path) -> dict:
    sys.path.insert(0, str(ROOT / "scripts"))
    import design_coach_ab as ab
    arm = work / "ab" / "arm"
    (arm / ".neyvia-coach" / "round-1").mkdir(parents=True, exist_ok=True)
    (arm / ".agent_control").mkdir(parents=True, exist_ok=True)
    (arm / "evidence").mkdir(parents=True, exist_ok=True)
    (arm / "evidence" / "coach-2-census.json").write_text("{}", encoding="utf-8")
    for name in ("index.html", "receipt.json", "REVIEW.md", "REVIEW.html", "bundle.zip"):
        (arm / name).write_text("x", encoding="utf-8")
    (arm / "ANALYSIS.md").write_text("# Analysis\n\nThe composer is buried. A critical problem.\n\n## Coach review 1: causes corrected\n\nThe critic said X.\n"
                                     "See .neyvia-coach/round-1.\n\n## Summary\n\nSimpler home.\n", encoding="utf-8")
    shared = work / "ab" / "shared-evidence"
    shared.mkdir(parents=True, exist_ok=True)
    (shared / "01-home.png").write_bytes(b"png")
    copy = work / "ab" / "judge" / "X"
    shutil.copytree(arm, copy, dirs_exist_ok=True, ignore=shutil.ignore_patterns(*ab.IDENTIFYING))
    shutil.copytree(shared, copy / "evidence", dirs_exist_ok=True)
    ab.scrub(copy)
    names = sorted(p.relative_to(copy).as_posix() for p in copy.rglob("*"))
    assert names == ["ANALYSIS.md", "evidence", "evidence/01-home.png", "index.html"], names
    text = (copy / "ANALYSIS.md").read_text(encoding="utf-8")
    assert "A critical problem." in text and "Simpler home." in text, text  # 'critical' is not 'critic'
    assert "oach" not in text and "critic said" not in text and ".neyvia-coach" not in text, text
    return {"judgeCopy": names}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    work = (Path(scratch or tempfile.mkdtemp(prefix="proofs-design-coach-")) / "design-coach").resolve()
    work.mkdir(parents=True, exist_ok=True)
    cases = []
    procedures = [("design-coach.census", _census_procedure), ("design-coach.journey", _journey_procedure),
                  ("design-coach.brief-from-manual", _brief_procedure), ("design-coach.review-loop", _loop_procedure),
                  ("design-coach.keep-best", _keep_best_procedure), ("design-coach.calibration", _calibration_procedure),
                  ("design-coach.ab-blind", _ab_blind_procedure)]
    for contract, procedure in procedures:
        if contract == "design-coach.calibration" and not (work / "census" / "shots" / "01-desktop.png").exists():
            _census_procedure(work)  # calibration pairs point at a real screenshot
        if wants(contract):
            cases.append({"id": contract, "contracts": [contract], "ok": True, "observed": procedure(work)})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "pages rendered by headless Chromium on this PC; the critic and its comparisons are scripted "
                        "(the live A/B and design_coach calibrate measure the real one)"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
