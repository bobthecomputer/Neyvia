"""The eight chat defects seen in the 1-2 Nov screenshots, and the calm-voice sweep, as checks on one source tree
(wave 42, feel3: ideas 7, 8, 9, 54, 55).

Each check takes the root of a tree (this worktree, or an old commit unpacked by scripts/feel3_fix_contracts.py) and
returns what it saw; it raises AssertionError when the defect is there. The helper scripts and node_modules always come
from this worktree, the files they read from the tree under check, so the same check runs on the old code (it must
fail) and on the fixed code (it must pass). Read-only: no service, browser, model or chat.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

HERE = Path(__file__).resolve().parents[2]
NEXT = Path("web/src/neyvia/next")

# Visible strings that only meant something to Neyvia's code (plan 40 #8). Checked over the chat, sidebar, cards and
# settings modules; a match fails the sweep.
INTERNAL_LABEL_PATTERNS = [
    r"\bnot (reported|recorded)\b",                       # "Exit not reported", "Unchecked work not recorded"
    r"^[A-Z][A-Za-z ]* unavailable\b",                     # "Latest step unavailable", "Impact unavailable: ..."
    r"\b[a-z]+_[a-z]+(?:_[a-z]+)*\b",                      # command and state ids: create_pr, waiting_input
    r"\b(transport|broker|payload|adapter|fixture|projection|hydrat\w*|sessionId|runId|threadId|turnId|null|undefined|NaN|Traceback)\b",
    r"\b[A-Z][a-zA-Z]*Error:",                             # "ValueError: ..."
    r"\bplan \d+\b", r"§", r"\bM\d{1,2}\b",               # plan and section references
    r"\bcontext \{…\}% full\b",                            # the status strip's "<chat>: context 86% full"
]
UI_SCOPE = re.compile(r"^(Nx|nx)(Thread|Composer|Sidebar|Chat|Turn|Story|RunProgress|Settings|Checklist|Indicators|AgentPlan|"
                      r"SubAgent|Model(Picker|Routing)|NewChat|MainChat|Voice|AnsweredRequest|LivePreview|GoalInfo|Calm|RowAttention|"
                      r"Overview|AgentsOverview|HomeOverview|Accounts|Connections|TransparencyModel|ThreadActivityModel|RunViewModel|"
                      r"PlanModel|TurnSummary|StoryModel|WithoutAsking)")


def _hidden() -> dict:
    try:
        from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs
        return hidden_windows_subprocess_kwargs()
    except Exception:  # an old tree may not have it; the console is hidden by the caller then
        return {"creationflags": 0x08000000}


def _node(args: list[str], timeout: int = 180) -> str:
    done = subprocess.run(["node", *args], cwd=HERE, capture_output=True, text=True, encoding="utf-8", timeout=timeout, **_hidden())
    assert done.returncode == 0, done.stderr[-600:]
    return done.stdout


def _ui_files(root: Path) -> list[str]:
    folder = root / NEXT
    return sorted(str(path) for path in folder.iterdir()
                  if path.suffix in (".js", ".jsx") and ".test." not in path.name and UI_SCOPE.match(path.name))


def visible_strings(root: Path, files: list[str] | None = None) -> list[dict]:
    return json.loads(_node([str(HERE / "scripts/feel3_visible_strings.mjs"), *(files or _ui_files(root))]))


def dropped_keystroke(root: Path) -> dict:
    """The composer's box is never disabled: a disabled textarea dropped the letter typed while a sent turn started."""
    text = (root / NEXT / "NxComposer.jsx").read_text(encoding="utf-8")
    box = re.search(r"<textarea ref=\{input\}.*?/>", text, re.S)
    assert box, "the composer's textarea was not found"
    assert "disabled=" not in box.group(0), "the composer's textarea is disabled while Send is unavailable (drops a keystroke)"
    return {"textareaAttributes": sorted(set(re.findall(r"\s([a-zA-Z-]+)=", box.group(0))))}


def stale_checklist(root: Path) -> dict:
    """The checklist bar above the composer goes when the run ends, finished or not."""
    script = ("const m = await import(process.argv[1]); const p = {items:[{id:'1',text:'a',status:'completed'},{id:'2',text:'b',status:'pending'}]};"
              "console.log(JSON.stringify({ended: m.showChecklist(p,false), working: m.showChecklist(p,true), empty: m.showChecklist({items:[]},true)}))")
    seen = json.loads(_node(["--input-type=module", "-e", script, (root / NEXT / "nxPlanModel.js").as_uri()]))
    assert seen == {"ended": False, "working": True, "empty": False}, f"checklist bar: {seen}"
    return seen


def context_footer(root: Path) -> dict:
    """No "<chat>: context 86% full" line in the status strip; the composer ring is the one place for it."""
    rows = visible_strings(root, [str(root / NEXT / "NxIndicators.jsx")])
    found = [row["text"] for row in rows if re.search(r"context \{…\}% full|% full", row["text"])]
    assert not found, f"the status strip still shows context fullness: {found}"
    return {"stripStrings": len(rows)}


def raw_json_blob(root: Path) -> dict:
    """A checklist call made through the tool gateway is shown as a checklist, not as its raw JSON result."""
    from grant_agent.connected_sessions.neyvia_items import segments_from, tool_item
    steps = [{"step": "List the files", "status": "completed"}, {"step": "Report", "status": "in_progress"}]
    wrapped = {"tool": "neyvia.plan.update", "arguments": {"plan": steps}}
    output = json.dumps({"content": [{"type": "text", "text": json.dumps({"ok": True})}]})
    saved = [{"kind": "tool", "callId": "c1", "tool": "neyvia.tools.invoke", "status": "completed", "input": json.dumps(wrapped), "output": output}]
    row = tool_item(segments_from(saved)[0], "t#tool-c1", 0, None, finished=True).data
    assert row.get("plan"), "a saved checklist call through neyvia.tools.invoke has no checklist (its raw JSON result is what shows)"
    return {"title": row.get("title"), "steps": len(row["plan"].get("items", []))}


def exit_not_reported(root: Path) -> dict:
    """A finished command whose exit code and duration were not given shows nothing, not "Exit not reported"."""
    script = ("const m = await import(process.argv[1]); console.log(JSON.stringify({unknown: m.toolMetadata({category:'command',status:'completed'}),"
              " known: m.toolMetadata({category:'command',status:'completed',exitCode:0,durationMs:1200})}))")
    seen = json.loads(_node(["--input-type=module", "-e", script, (root / NEXT / "nxTransparencyModel.js").as_uri()]))
    assert seen["unknown"] == "" and seen["known"] == "Exit 0 · 1.20 s", f"command row facts: {seen}"
    return seen


def latest_step_unavailable(root: Path) -> dict:
    """A sidebar or overview row with no known step never says "Latest step unavailable"."""
    rows = visible_strings(root, [str(root / NEXT / name) for name in ("NxSidebarParts.jsx", "NxAgentsOverview.jsx")])
    found = [row["text"] for row in rows if "Latest step unavailable" in row["text"]]
    assert not found, f"rows say {found}"
    return {"rowStrings": len(rows)}


def names_defined(root: Path) -> dict:
    """Every name a chat UI module uses is imported or declared (NxThread's missing commandText import crashed the UI)."""
    folder = root / "web/src/neyvia"
    missing = json.loads(_node([str(HERE / "scripts/feel3_undefined_names.mjs"), str(folder)], timeout=600))
    assert not missing, f"undefined names: {missing[:5]}"
    return {"folder": "web/src/neyvia", "files": sum(1 for path in folder.rglob("*.js*") if path.suffix in (".js", ".jsx") and ".test." not in path.name and "vendor" not in path.parts)}


def feel_timing_from_input(root: Path) -> dict:
    """Feel tuning is timed from the click's own input event in the page to the first painted frame showing the choice
    in each preview frame; never from when the driver's click() call returned."""
    driver = root / "scripts/feel3_feel_timing.py"
    assert driver.exists(), "no in-page feel timing: the only timing starts after the driver's click() returned"
    text = driver.read_text(encoding="utf-8")
    assert "pointerdown" in text and "event.timeStamp" in text and "requestAnimationFrame" in text and "timeOrigin" in text, \
        "the feel timing must start at the pointerdown event's own time and end at a painted frame in each preview"
    return {"driver": str(driver.relative_to(root))}


def calm_voice(root: Path) -> dict:
    """No visible string in the chat, sidebar, cards and settings matches a known internal-label pattern."""
    rows = visible_strings(root)
    bad = [f"{Path(row['file']).name}:{row['line']}: {row['text'][:120]}" for row in rows
           if any(re.search(pattern, row["text"]) for pattern in INTERNAL_LABEL_PATTERNS)]
    assert not bad, f"{len(bad)} internal labels on screen: {bad[:8]}"
    return {"files": len(_ui_files(root)), "strings": len(rows)}


# name -> (commit that fixed it, claim, check). The runner checks <commit>^ (must fail) and this tree (must pass).
DEFECTS = {
    "dropped-keystroke": ("29cd61045", "A letter typed right after Send always lands: the composer's box is never disabled.", dropped_keystroke),
    "stale-checklist": ("29cd61045", "The checklist bar above the composer shows only while the agent works.", stale_checklist),
    "context-footer": ("29cd61045", "The status strip has no 'context N% full' line.", context_footer),
    "raw-json-blob": ("1a81435f9", "A checklist call through the tool gateway shows as a checklist, not raw JSON.", raw_json_blob),
    "exit-not-reported": ("29cd61045", "A command row never says 'Exit not reported' or 'Duration not reported'.", exit_not_reported),
    "latest-step-unavailable": ("14b38518c", "A sidebar row never says 'Latest step unavailable'.", latest_step_unavailable),
    "commandtext-not-defined": ("e53632dea", "Every name the chat UI uses is imported or declared (no 'commandText is not defined').", names_defined),
    "feel-timing": ("29cd61045", "Feel tuning is timed from the click's input event to the painted frame in each preview.", feel_timing_from_input),
    "calm-voice": ("29cd61045", "No visible chat, sidebar, card or settings string matches a known internal-label pattern.", calm_voice),
}
# For fixes made in this lane the "before" tree is the lane's base (29cd61045 itself, not its parent).
OWN_BASE = "29cd61045"


def run(name: str, root: Path | None = None) -> dict:
    commit, claim, check = DEFECTS[name]
    try:
        return {"id": name, "ok": True, "observed": check(Path(root or HERE))}
    except AssertionError as error:
        return {"id": name, "ok": False, "error": str(error)[:600]}
