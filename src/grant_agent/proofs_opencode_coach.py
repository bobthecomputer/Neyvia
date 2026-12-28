"""Prove the OpenCode coach (opencode_coach.py, opencode_bridge.py --coach, plugins/neyvia-opencode/coach.ts).

The loop runs the real bridge against a fake `opencode` written here: a script that prints events in OpenCode 1.19's
`--format json` shapes (step_start, tool parts with state.metadata.exit, step_finish with reason and tokens), keeps a
session per id and honours `--session`, so every round of the loop is a real process with real stdin and stdout. The
plugin's hooks run in Node exactly as OpenCode calls them. Whether coaching makes DeepSeek V4.1 Flash deliver better
work is measured by scripts/opencode_coach_bench.py on the real model, not claimed here.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

from .proofs_image_studio_tools import Witness

CONTRACTS = ("opencode-coach.assess.evidence", "opencode-coach.loop.resumes", "opencode-coach.loop.stops",
             "opencode-coach.creative.review", "opencode-coach.lessons.standing", "opencode-coach.plugin.hints",
             "opencode-coach.harness.wired")
REPO = Path(__file__).resolve().parents[2]

FAKE = r'''
import json, os, sys
from pathlib import Path
argv = sys.argv[1:]
session = argv[argv.index("--session") + 1] if "--session" in argv else "ses_fake_" + os.urandom(3).hex()
prompt = sys.stdin.read()
store = Path(os.environ["FAKE_STORE"])
log = json.loads(store.read_text()) if store.exists() else []
round_no = sum(1 for row in log if row["session"] == session) + 1
log.append({"session": session, "round": round_no, "prompt": prompt, "argv": argv,
            "configDir": os.environ.get("OPENCODE_CONFIG_DIR", ""), "config": os.environ.get("OPENCODE_CONFIG_CONTENT", "")})
store.write_text(json.dumps(log))
script = json.loads(os.environ["FAKE_SCRIPT"])
# byCall: these keys count every call, so a run that never got a session (a failed start) still moves on
steps = script.get(str(len(log)), []) if script.get("byCall") else script.get(str(round_no), [])
n = 0
def out(kind, part):
    print(json.dumps({"type": kind, "sessionID": session, "part": part}), flush=True)
for step in steps:
    n += 1
    if step.get("raw"):
        print(step["raw"], flush=True)
        sys.exit(1)
    if step.get("error"):
        print(json.dumps({"type": "error", "sessionID": session, "error": {"name": "APIError", "data": {"message": step["error"]}}}), flush=True)
        sys.exit(1)
    out("step_start", {"type": "step-start", "id": f"st{round_no}{n}"})
    for i, call in enumerate(step.get("tools", [])):
        state = {"status": call.get("status", "completed"), "input": call.get("input", {}), "output": call.get("output", ""),
                 "metadata": {"exit": call["exit"]} if "exit" in call else {}}
        if call.get("error"):
            state["error"] = call["error"]
        out("tool_use", {"type": "tool", "id": f"t{round_no}{n}{i}", "callID": f"c{round_no}{n}{i}", "tool": call["tool"], "state": state})
    if step.get("text"):
        out("text", {"type": "text", "text": step["text"]})
    out("step_finish", {"type": "step-finish", "id": f"sf{round_no}{n}", "reason": step.get("reason", "stop"),
                        "tokens": {"input": 100, "output": 10, "reasoning": 5, "cache": {"read": 1000, "write": 20}}, "cost": 0.001})
'''


def _edit(path: str, **extra) -> dict:
    return {"tool": "edit", "input": {"filePath": path, "oldString": "a", "newString": "b"}, **extra}


def _bash(command: str, exit_code: int, output: str) -> dict:
    return {"tool": "bash", "input": {"command": command}, "output": output, "exit": exit_code}


TRACE = 'Traceback (most recent call last):\n  File "calc.py", line 9, in <module>\n    print(median([1, 2, 3, 4]))\n  File "calc.py", line 4, in median\n    return xs[len(xs) / 2]\nTypeError: list indices must be integers or slices, not float'


def _run(case: Path, name: str, script: dict, *, kind: str = "implementation", rounds: int = 3, coach: bool = True,
         prompt: str = "Fix median in calc.py") -> dict:
    from . import opencode_bridge

    folder = case / name
    folder.mkdir()
    fake = folder / "fake_opencode.py"
    fake.write_text(FAKE, encoding="utf-8")
    store = folder / "calls.json"
    saved = {key: os.environ.get(key) for key in ("FAKE_STORE", "FAKE_SCRIPT", "OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT", "NEYVIA_OPENCODE_COACH_CONFIG")}
    os.environ.update(FAKE_STORE=str(store), FAKE_SCRIPT=json.dumps(script), NEYVIA_OPENCODE_COACH_CONFIG=str(case / "coach-config"))
    for key in ("OPENCODE_CONFIG_DIR", "OPENCODE_CONFIG_CONTENT"):
        os.environ.pop(key, None)
    real_args = opencode_bridge._popen_args
    opencode_bridge._popen_args = lambda args: [sys.executable, str(fake), *args[1:]]
    printed = io.StringIO()
    try:
        with contextlib.redirect_stdout(printed):
            code = opencode_bridge.run_opencode(opencode_command="opencode", prompt=prompt, model="opencode-go/deepseek-v4.1-flash",
                                                mode="mission", coach=coach, coach_rounds=rounds, coach_kind=kind, coach_root=str(folder))
    finally:
        opencode_bridge._popen_args = real_args
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    events = [json.loads(line.split(":", 1)[1]) for line in printed.getvalue().splitlines() if line.startswith("FLUXIO_EVENT:")]
    calls = json.loads(store.read_text()) if store.exists() else []
    reply = [e["message"] for e in events if e["kind"] == "runtime.model_message"]
    usage = [e["data"]["usage"] for e in events if e["kind"] == "runtime.usage"]
    return {"code": code, "events": events, "calls": calls, "reply": reply[-1] if reply else "", "usage": usage[-1] if usage else {},
            "coach": [e["data"] for e in events if e["kind"] == "runtime.coach"], "root": folder}


def _assess(witness: Witness) -> None:
    from .opencode_coach import assess, attempt_from_events

    def events(steps: list[dict]) -> list[dict]:
        rows = []
        for n, step in enumerate(steps):
            rows.append({"type": "step_start", "part": {"type": "step-start"}})
            for i, call in enumerate(step.get("tools", [])):
                state = {"status": call.get("status", "completed"), "input": call.get("input", {}), "output": call.get("output", ""),
                         "metadata": {"exit": call["exit"]} if "exit" in call else {}, "error": call.get("error")}
                # the running state first, then the completed one: the ledger keeps the last state of a call
                rows.append({"type": "tool_use", "part": {"type": "tool", "id": f"t{n}{i}", "tool": call["tool"], "state": {"status": "running", "input": state["input"]}}})
                rows.append({"type": "tool_use", "part": {"type": "tool", "id": f"t{n}{i}", "tool": call["tool"], "state": state}})
            if step.get("text"):
                rows.append({"type": "text", "part": {"type": "text", "text": step["text"]}})
            rows.append({"type": "step_finish", "part": {"type": "step-finish", "reason": step.get("reason", "stop")}})
        return rows

    def codes(steps, **kw):
        return [issue["code"] for issue in assess(attempt_from_events(events(steps)), **kw)]

    claimed = assess(attempt_from_events(events([{"tools": [_edit("calc.py")], "reason": "tool-calls"}, {"text": "Fixed, it works now."}])))
    witness.check("opencode-coach.assess.evidence", [i["code"] for i in claimed] == ["unverified"] and claimed[0]["claimed"] and claimed[0]["files"] == ["calc.py"],
                  "an edit that nothing ran is unverified, and a 'works' claim is named", issues=claimed)
    failed = assess(attempt_from_events(events([{"tools": [_edit("calc.py"), _bash("python calc.py", 1, TRACE)], "reason": "tool-calls"}, {"text": "Done."}])))
    witness.check("opencode-coach.assess.evidence", failed[0]["code"] == "failed-run" and failed[0]["command"] == "python calc.py" and "TypeError" in failed[0]["evidence"],
                  "a failing last check is caught by its exit code and quoted with its output tail", issues=failed)
    witness.check("opencode-coach.assess.evidence", codes([{"tools": [_edit("calc.py"), _bash("python calc.py", 0, "error: none found\n2.5")], "reason": "tool-calls"}, {"text": "Done."}]) == [],
                  "a passing run counts as passing even when its output contains the word error (exit code, not text)")
    witness.check("opencode-coach.assess.evidence", codes([{"tools": [_edit("calc.py", status="error", error="Could not find oldString in the file."), _edit("calc.py"),
                                                                       _bash("python calc.py", 0, "2.5")], "reason": "tool-calls"}, {"text": "Done."}]) == [],
                  "a failed edit redone on the same file is resolved")
    witness.check("opencode-coach.assess.evidence", codes([{"tools": [_edit("notes.md")], "reason": "tool-calls"}, {"text": "Updated the notes."}]) == [],
                  "notes and plans need no run")
    witness.check("opencode-coach.assess.evidence", codes([{"tools": [_bash("ls", 0, "a.txt")], "reason": "tool-calls"}]) == ["stopped"],
                  "a turn that ends after a tool call without a final answer is stopped")
    from .opencode_coach import continuation
    cut = assess(attempt_from_events(events([{"tools": [_bash("ls", 0, "")], "reason": "tool-calls"}, {"reason": "length"}])))
    witness.check("opencode-coach.assess.evidence", [i.get("reason") for i in cut] == ["length"] and "in parts" in continuation(cut),
                  "a reply cut at the output limit is resumed with 'write large files in parts', not a bare 'continue'")
    shell = assess(attempt_from_events(events([{"tools": [_bash("Get-ChildItem", 127, "bash: Get-ChildItem: command not found")], "reason": "tool-calls"}, {"text": "No files."}])))
    witness.check("opencode-coach.assess.evidence", [i["code"] for i in shell] == ["shell"] and shell[0]["posix"],
                  "PowerShell sent to a POSIX shell is named with the shell that answered", issues=shell)
    witness.check("opencode-coach.assess.evidence",
                  [i["code"] for i in assess(attempt_from_events([{"type": "error", "error": {"data": {"message": "This API key has expired."}}}]))] == ["provider"],
                  "an expired key or a quota stops the coach at once")


def _loop(witness: Witness, case: Path) -> None:
    fix = {"1": [{"tools": [_edit("calc.py")], "reason": "tool-calls"}, {"text": "Fixed the median, it works."}],
           "2": [{"tools": [_bash("python calc.py", 1, TRACE)], "reason": "tool-calls"}, {"text": "Ran it."}],
           "3": [{"tools": [_edit("calc.py"), _bash("python calc.py", 0, "2.5")], "reason": "tool-calls"}, {"text": "Fixed: median uses integer indices; python calc.py prints 2.5."}]}
    run = _run(case, "resume", fix)
    calls = run["calls"]
    sessions = {row["session"] for row in calls}
    witness.check("opencode-coach.loop.resumes", run["code"] == 0 and len(calls) == 3 and len(sessions) == 1
                  and "--session" not in calls[0]["argv"] and all("--session" in row["argv"] for row in calls[1:]),
                  "three rounds in one session: the first starts it, the next two resume it with --session",
                  rounds=len(calls), sessions=sorted(sessions), code=run["code"])
    here = [row["argv"][row["argv"].index("--dir") + 1] if "--dir" in row["argv"] else "" for row in calls]
    witness.check("opencode-coach.loop.resumes", all(Path(value) == Path.cwd() for value in here),
                  "every round names its folder with --dir, so OpenCode never works in an inherited PWD", dirs=here)
    witness.check("opencode-coach.loop.resumes", "did not run anything" in calls[1]["prompt"] and "You said it works" in calls[1]["prompt"]
                  and "python calc.py" in calls[2]["prompt"] and "TypeError" in calls[2]["prompt"],
                  "each continuation quotes its evidence: the unrun claim, then the failing command and its traceback",
                  prompts=[row["prompt"][:300] for row in calls[1:]])
    witness.check("opencode-coach.loop.resumes", run["reply"].startswith("Fixed: median uses integer indices") and "Neyvia check" not in run["reply"],
                  "the answer is the last round's, with nothing left open", reply=run["reply"])
    witness.check("opencode-coach.loop.resumes", run["usage"].get("inputTokens") == 600 and run["usage"].get("cacheWriteTokens") == 120
                  and abs(run["usage"].get("cost", 0) - 0.006) < 1e-9 and run["usage"].get("steps") == 6,
                  "usage is summed over every round (6 steps), cache writes included", usage=run["usage"])
    rules = calls[0]["config"]
    witness.check("opencode-coach.loop.resumes", "opencode-coach/rules/" in rules and Path(calls[0]["configDir"]) == case / "coach-config"
                  and (Path(calls[0]["configDir"]) / "plugin" / "coach.ts").read_bytes() == (REPO / "plugins" / "neyvia-opencode" / "coach.ts").read_bytes(),
                  "the run gets the coach rules as instructions and the plugin from one shared Neyvia-owned config folder", configDir=calls[0]["configDir"])

    stall = _run(case, "stall", {"1": [{"tools": [_bash("ls", 0, "calc.py")], "reason": "tool-calls"}], "2": [{"reason": "tool-calls"}]})
    witness.check("opencode-coach.loop.stops", len(stall["calls"]) == 2 and stall["code"] != 0 and stall["coach"][-1]["stop"] == "no-progress",
                  "a round with no new edit, run or answer ends the loop instead of spending more tokens", stops=[row["stop"] for row in stall["coach"]])
    key = _run(case, "provider", {"1": [{"error": "This API key has expired."}]})
    witness.check("opencode-coach.loop.stops", len(key["calls"]) == 1 and key["code"] != 0 and key["coach"][-1]["stop"] == "provider",
                  "a provider error (expired key, quota) is never retried by the coach", stops=[row["stop"] for row in key["coach"]])
    upstream = "Upstream request failed: Endpoint is unavailable. statusCode 429, isRetryable: True"
    os.environ["NEYVIA_OPENCODE_RETRY_WAITS"] = "0.01,0.01"
    try:
        drop = _run(case, "transient", {"1": [{"tools": [_edit("calc.py")], "reason": "tool-calls"}, {"error": upstream}],
                                        "2": [{"tools": [_bash("python calc.py", 0, "2.5")], "reason": "tool-calls"}, {"text": "Fixed; python calc.py prints 2.5."}]},
                    rounds=1)
        gone = _run(case, "transient-gone", {str(n): [{"error": upstream}] for n in (1, 2, 3, 4)}, rounds=3)
        busy = _run(case, "busy", {"1": [{"raw": "Error: Unexpected error\\ndatabase is locked"}], "byCall": [1],
                                   "2": [{"tools": [_edit("calc.py"), _bash("python calc.py", 0, "2.5")], "reason": "tool-calls"},
                                         {"text": "Fixed; python calc.py prints 2.5."}]}, rounds=1)
        # The same two failures without the coach: a raw run used to die of them (21 Oct: 8 of 30 raw runs, all infrastructure).
        raw_drop = _run(case, "raw-transient", {"1": [{"tools": [_edit("calc.py")], "reason": "tool-calls"}, {"error": upstream}],
                                                "2": [{"text": "Fixed the median, it works."}]}, coach=False)
        raw_busy = _run(case, "raw-busy", {"1": [{"raw": "Error: Unexpected error\\ndatabase is locked"}], "byCall": [1],
                                           "2": [{"text": "Fixed the median, it works."}]}, coach=False)
        raw_key = _run(case, "raw-key", {"1": [{"error": "401 Unauthorized: invalid api key"}]}, coach=False)
        raw_gone = _run(case, "raw-gone", {str(n): [{"error": upstream}] for n in (1, 2, 3, 4)}, coach=False)
    finally:
        os.environ.pop("NEYVIA_OPENCODE_RETRY_WAITS", None)
    witness.check("opencode-coach.loop.stops", raw_drop["code"] == 0 and len(raw_drop["calls"]) == 2 and "--session" in raw_drop["calls"][1]["argv"]
                  and raw_drop["reply"] == "Fixed the median, it works." and not raw_drop["calls"][0]["configDir"]
                  and raw_busy["code"] == 0 and len(raw_busy["calls"]) == 2 and raw_busy["calls"][1]["prompt"] == "Fix median in calc.py"
                  and len(raw_key["calls"]) == 1 and raw_key["code"] != 0 and len(raw_gone["calls"]) == 3 and raw_gone["code"] != 0,
                  "without the coach a temporary upstream error or a busy database is waited out too (bounded), and a key problem never is",
                  calls={"drop": len(raw_drop["calls"]), "busy": len(raw_busy["calls"]), "key": len(raw_key["calls"]), "gone": len(raw_gone["calls"])})
    witness.check("opencode-coach.loop.stops", drop["code"] == 0 and len(drop["calls"]) == 2 and "--session" in drop["calls"][1]["argv"]
                  and "dropped your last request" in drop["calls"][1]["prompt"] and drop["reply"].startswith("Fixed; python calc.py")
                  and [row.get("retry") for row in drop["coach"]][:1] == [1],
                  "a temporary upstream error (429, isRetryable) is waited out and the same session resumed, without spending a coach round",
                  calls=len(drop["calls"]), coach=[{k: row.get(k) for k in ("retry", "stop")} for row in drop["coach"]])
    witness.check("opencode-coach.loop.stops", busy["code"] == 0 and len(busy["calls"]) == 2 and "--session" not in busy["calls"][1]["argv"]
                  and busy["calls"][1]["prompt"] == "Fix median in calc.py" and busy["coach"][0]["issues"] == [{"code": "busy"}],
                  "OpenCode's own database being busy (parallel runs) starts the round again with the same prompt",
                  calls=len(busy["calls"]), coach=[row.get("issues") for row in busy["coach"]])
    witness.check("opencode-coach.loop.stops", len(gone["calls"]) == 3 and gone["code"] != 0 and gone["coach"][-1]["stop"] == "provider",
                  "the wait-and-resume is bounded: after its retries the run stops as a provider failure", calls=len(gone["calls"]))
    late = _run(case, "late", {"1": [{"tools": [_edit("calc.py")], "reason": "tool-calls"}, {"text": "Done, it works."}],
                               "2": [{"tools": [_bash("python calc.py", 0, "2.5")], "reason": "length"}]}, rounds=2)
    witness.check("opencode-coach.loop.stops", late["code"] == 0 and late["reply"].startswith("Done, it works.") and "stopped before its answer" in late["reply"],
                  "a coach round that runs out of steps never turns an answered task into a failure, and the answer says so", reply=late["reply"])
    raw = _run(case, "raw", fix, coach=False)
    witness.check("opencode-coach.loop.stops", len(raw["calls"]) == 1 and raw["reply"] == "Fixed the median, it works." and not raw["coach"]
                  and not raw["calls"][0]["configDir"] and "instructions" not in raw["calls"][0]["config"],
                  "without --coach the bridge runs exactly once, as before", rounds=len(raw["calls"]))


def _creative(witness: Witness, case: Path) -> None:
    page = {"1": [{"tools": [_edit("index.html"), _bash("python -m http.server --help", 0, "usage")], "reason": "tool-calls"}, {"text": "Built the landing page."}],
            "2": [{"tools": [_edit("index.html"), _bash("python check_page.py", 0, "ok")], "reason": "tool-calls"},
                  {"text": "Replaced the gradient hero and stock font with a tide-chart header in a slab serif."}]}
    run = _run(case, "creative", page, kind="communication",
               prompt="Build a single-file landing page index.html for a small tile studio in Porto with a workshop booking form.")
    rules = Path(json.loads(run["calls"][0]["config"])["instructions"][-1]).read_text(encoding="utf-8")
    witness.check("opencode-coach.creative.review", "three one-line directions" in rules and "Avoid generic defaults" in rules,
                  "design and creative kinds get the diverge rule and the list of generic defaults to avoid")
    witness.check("opencode-coach.creative.review", len(run["calls"]) == 2 and "demanding designer" in run["calls"][1]["prompt"]
                  and [row["issues"][0]["code"] if row["issues"] else "" for row in run["coach"]] == ["creative-review", ""],
                  "one review round replaces the most generic choices, then the loop ends (never a second review)",
                  rounds=[row["issues"] for row in run["coach"]])
    plain = _run(case, "plain", page, kind="writing", prompt="Write report.py that reads sales.csv and prints revenue per month.")
    witness.check("opencode-coach.creative.review", len(plain["calls"]) == 1, "an implementation task that ran its change gets no review round")
    from .opencode_coach import refine_kind
    asks = {("Write report.py that prints revenue per month", "writing"): "implementation",
            ("Build a landing page for a tile studio", "communication"): "ui_ux",
            ("Write launch.md: a name, a tagline and a 150-word announcement", "communication"): "writing",
            ("Fix the crash in the upload script", "diagnosis"): "diagnosis"}
    from .opencode_coach import rules_for
    page_rules = " ".join(rules_for(case, "m", "ui_ux")["rules"])
    copy_rules = " ".join(rules_for(case, "m", "writing")["rules"])
    witness.check("opencode-coach.creative.review", "grant_agent.opencode_page_check" in page_rules and "never facts" in copy_rules
                  and "opencode_page_check" not in copy_rules,
                  "design work is told how to see its page; copy keeps every given fact and invents no rules")
    from .opencode_page_check import check
    bad, good = case / "bad.html", case / "good.html"
    head = '<!doctype html><html><head><meta name="viewport" content="width=device-width, initial-scale=1"><style>body{margin:0;font:16px sans-serif}</style></head><body>'
    bad.write_text(head + '<div style="width:900px">wide strip</div><h1 style="margin:0">Title here</h1>'
                   '<p style="margin-top:-30px">Overlapping paragraph text</p><button style="height:20px">Go</button></body></html>', encoding="utf-8")
    # The clean page fades its booking text in on scroll under smooth scrolling, like Flash's pages; the stuck one never does.
    reveal = ('<style>html{scroll-behavior:smooth}.r{opacity:0;transition:opacity .6s}.r.in{opacity:1}</style>'
              '<main style="padding:16px"><h1>Title</h1><p>Short text.</p><button style="height:48px;padding:0 16px">Book</button>'
              '<div style="height:3000px"></div><p class="r">Booking opens on Saturday.</p></main>')
    observe = ("<script>const io=new IntersectionObserver(es=>es.forEach(e=>e.isIntersecting&&e.target.classList.add('in')),{threshold:.12});"
               "document.querySelectorAll('.r').forEach(el=>io.observe(el))</script></body></html>")
    good.write_text(head + reveal + observe, encoding="utf-8")
    stuck = case / "stuck.html"
    stuck.write_text(head + reveal + "</body></html>", encoding="utf-8")
    seen, clean, hidden = check(bad, case / "pc-bad"), check(good, case / "pc-good"), check(stuck, case / "pc-stuck")
    phone = seen["views"]["phone"]
    witness.check("opencode-coach.creative.review", phone["overflow"] > 400 and phone["overlaps"] and phone["small"] and not clean["problems"],
                  "the page check finds sideways scrolling, overlapping text and a tiny button, and passes a clean page whose text "
                  "fades in on scroll", phone={k: phone[k] for k in ("overflow", "overlaps", "small")}, clean=clean["views"])
    witness.check("opencode-coach.creative.review", any("Booking opens" in row for row in hidden["views"]["phone"]["unseen"]),
                  "text that never becomes visible, even after scrolling through, is listed", unseen=hidden["views"]["phone"]["unseen"])
    wrong = {ask: (want, refine_kind(*ask)) for ask, want in asks.items() if refine_kind(*ask) != want}
    witness.check("opencode-coach.creative.review", not wrong, "the coach refines the shared kind: code asks get verification, "
                  "page and copy asks get the design rules", wrong=[list(k) + list(v) for k, v in wrong.items()])


def _lessons(witness: Witness, case: Path) -> None:
    from .opencode_coach import Lessons, STANDING, rules_for

    root = case / "lessons"
    lessons = Lessons(root)
    model = "opencode-go/deepseek-v4.1-flash"
    for _ in range(4):
        lessons.record(model, [{"issues": ["unverified"], "resolved": []}, {"issues": [], "resolved": ["unverified"]}])
    lessons.record(model, [{"issues": ["shell"], "resolved": []}])
    entry = lessons.read()[model]
    witness.check("opencode-coach.lessons.standing", entry["runs"] == 5 and entry["caught"] == {"unverified": 4, "shell": 1} and entry["resolved"] == {"unverified": 4},
                  "every coached run adds what it caught and what the next round fixed, per model", entry=entry)
    rules = rules_for(root, model, "implementation")["rules"]
    other = rules_for(root, "opencode-go/kimi-k3", "implementation")["rules"]
    witness.check("opencode-coach.lessons.standing", STANDING["unverified"] in rules and STANDING["shell"] not in rules and STANDING["unverified"] not in other,
                  "a failure that keeps recurring for a model becomes a standing rule for that model only; a one-off does not")
    run = _run(case, "provider-lesson", {"1": [{"error": "quota exceeded"}]})
    witness.check("opencode-coach.lessons.standing", not Lessons(run["root"]).read(), "provider failures teach nothing about the model")


def _plugin(witness: Witness, case: Path) -> None:
    node = shutil.which("node")
    witness.check("opencode-coach.plugin.hints", bool(node), "Node is available to run the plugin as OpenCode does")
    driver = case / "plugin_driver.mjs"
    driver.write_text(
        "const { NeyviaCoach } = await import(process.argv[2]);\n"
        "const hooks = await NeyviaCoach({});\n"
        "const after = async (tool, args, output, exit) => { const o = { title: '', output, metadata: exit === undefined ? {} : { exit } };"
        " await hooks['tool.execute.after']({ tool, sessionID: 's1', callID: 'c', args }, o); return o.output };\n"
        "const out = {};\n"
        "out.edit1 = await after('edit', { filePath: 'calc.py' }, 'Edit applied.');\n"
        "out.edit2 = await after('edit', { filePath: 'calc.py' }, 'Edit applied.');\n"
        "out.note = await after('edit', { filePath: 'NOTES.md' }, 'Edit applied.');\n"
        "out.posix = await after('bash', { command: 'Get-ChildItem' }, 'bash: Get-ChildItem: command not found', 127);\n"
        "out.posix2 = await after('bash', { command: 'Get-Content x' }, 'bash: Get-Content: command not found', 127);\n"
        "out.trace = await after('bash', { command: 'python calc.py' }, " + json.dumps(TRACE) + ", 1);\n"
        "out.ok = await after('bash', { command: 'python calc.py' }, '2.5', 0);\n"
        "out.edit3 = await after('edit', { filePath: 'calc.py' }, 'Edit applied.');\n"
        "console.log(JSON.stringify(out));\n", encoding="utf-8")
    plugin = (REPO / "plugins" / "neyvia-opencode" / "coach.ts").as_uri()
    done = subprocess.run([node, str(driver), plugin], capture_output=True, text=True, timeout=60, cwd=case,
                          creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    witness.check("opencode-coach.plugin.hints", done.returncode == 0, "the plugin loads with no dependencies", stderr=done.stderr[-600:])
    out = json.loads(done.stdout.strip().splitlines()[-1])
    witness.check("opencode-coach.plugin.hints", "run the smallest command" in out["edit1"] and out["edit2"] == "Edit applied." and out["note"] == "Edit applied."
                  and "run the smallest command" in out["edit3"],
                  "a code edit is followed once by 'run it' until a command runs; notes get nothing", out=out)
    witness.check("opencode-coach.plugin.hints", "POSIX" in out["posix"] and "POSIX" not in out["posix2"].split("[Neyvia]")[-1].split("Exit")[0],
                  "a shell mismatch names the shell that answered, once")
    witness.check("opencode-coach.plugin.hints", "calc.py:4" in out["trace"] and "Exit code 1" in out["trace"] and out["ok"] == "2.5",
                  "a traceback points at the frame that raised it, a failing exit is named, and a passing run is left alone", trace=out["trace"][-300:])


def _wired(witness: Witness) -> None:
    from .runtimes.opencode import OpenCodeRuntimeAdapter

    command = OpenCodeRuntimeAdapter()._mission_launch_command("Fix the median bug in calc.py", workspace_root=str(REPO),
                                                                route_contract={"model": "deepseek-v4.1-flash", "provider": "opencode-go"})
    witness.check("opencode-coach.harness.wired", "--coach" in command and "--coach-kind" in command and "--coach-root" in command,
                  "missions launch the bridge with the coach", command=command[-240:])
    source = (REPO / "src" / "grant_agent" / "web_backend_chat.py").read_text(encoding="utf-8")
    witness.check("opencode-coach.harness.wired", '"--coach", "--coach-kind"' in source and '"runtime.usage"' in source and "cost_usd=" in source,
                  "OpenCode chat turns run coached and pass usage and cost to the task loop")


def self_check(root=None, selected=None) -> dict:
    from .contract_gate import wants
    started = time.perf_counter()
    if selected is not None and not set(selected).intersection(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}
    if not wants(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}
    case = (Path(root) if root else Path(tempfile.gettempdir()) / "neyvia-opencode-coach") / uuid.uuid4().hex
    case.mkdir(parents=True, exist_ok=False)
    witness = Witness()
    try:
        _assess(witness)
        _loop(witness, case)
        _creative(witness, case)
        _lessons(witness, case)
        _plugin(witness, case)
        _wired(witness)
        return {"ok": not witness.failures, "contracts": list(CONTRACTS), "cases": witness.cases, "failures": witness.failures,
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(case),
                "frontier": "Proves the coach's checks, rounds, stops, lessons and plugin hints against a fake OpenCode in real event shapes; "
                            "whether it makes DeepSeek V4.1 Flash deliver better work is measured by scripts/opencode_coach_bench.py."}
    except ValueError:
        return {"ok": False, "contracts": list(CONTRACTS), "cases": witness.cases, "failures": witness.failures,
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(case)}
