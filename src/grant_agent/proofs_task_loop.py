"""Prove the task loop (task_loop.py): outcomes read from the next message, durable preferences, the recorded cycle in every
harness, the bandit and its control share, evidence-bound distillation, novelty against similar asks, the RSI judge hold
and Image Studio's applied lessons, plus the manual's checks on real tool results.

Everything runs on a scratch store. The Claude Code history it learns from is synthetic transcripts written here in the
real format (turnOrigin, entrypoint, sessionId, usage), so no personal chat is copied into the repository. The model calls
of distillation and judging are replaced by a recorded fake that returns fixed rules; real model quality is measured by
scripts/task_loop_replay.py, not claimed here.
"""
from __future__ import annotations

import json
import random
import shutil
import tempfile
import time
import uuid
from pathlib import Path

from .proofs_image_studio_tools import Witness

CONTRACTS = ("task-loop.followup.outcomes", "task-loop.prefs.durable", "task-loop.cycle.recorded", "task-loop.bandit.control",
             "task-loop.distill.evidence", "task-loop.novelty.near-asks", "task-loop.harness.wired", "task-loop.rsi.judge-hold",
             "task-loop.image.lessons", "task-loop.checks-bound")
REPO = Path(__file__).resolve().parents[2]
MANUAL = "task-loop"


def _followups(witness: Witness) -> None:
    from .task_loop import classify_followup
    asked = "Redesign the settings screen so it feels less generic and more like a real product"
    panel = [
        ("thanks, perfect", "praised"), ("Great, that works now.", "praised"), ("yes go ahead", "continued"), ("ok continue", "continued"),
        ("Now let's make the trailer for the launch", "moved-on"), ("", "quiet"),
        ("No, that's wrong", "corrected"), ("Uh, no, like, build the thing so I can actually see it", "corrected"),
        ("it still looks generic", "corrected"), ("Nice, but it's still not what I asked for", "corrected"),
        ("you forgot the dark mode", "corrected"), ("Why did you remove the sidebar?", "corrected"),
        ("Redesign the settings screen so it feels less generic, more like a real product", "reasked"),
        ("Yeah sure. But make sure to use LAYA as well.", "continued"),
    ]
    wrong = [(text, want, got) for text, want in panel if (got := classify_followup(asked, text)[0]) != want]
    witness.check("task-loop.followup.outcomes", not wrong, "every follow-up in the panel settles to its outcome", wrong=wrong)


def _prefs(witness: Witness, loop) -> None:
    from .task_loop import GLOBAL, preferences_in
    kept = {p["text"]: p for p in preferences_in(
        "I want every task to feel more original. Make sure the buttons are real, never decorative. I don't know if it works. "
        "They always explain things in the story. Is it fast? Edit C:\\Users\\user\\x.py always. Uh, I, I prefer warm colours in the UI.")}
    names = set(kept)
    want = {"I want every task to feel more original.", "Make sure the buttons are real, never decorative.", "I prefer warm colours in the UI."}
    witness.check("task-loop.prefs.durable", names == want, "wants and rules are kept; hedges, narration, questions and paths are not", kept=sorted(names))
    witness.check("task-loop.prefs.durable", kept["I want every task to feel more original."]["general"] and
                  not kept["Make sure the buttons are real, never decorative."]["general"],
                  "'every task' makes a rule for every task; 'never' alone keeps it to its kind")
    loop._learn_preferences("Make sure the buttons are real, never decorative.", "ui_ux", source="said", run=None)
    loop._learn_preferences("Make sure every button is real and never decorative!", "ui_ux", source="correction", run=None)
    rows = [p for p in loop.prefs("ui_ux") if "decorative" in p["text"]]
    witness.check("task-loop.prefs.durable", len(rows) == 1 and rows[0]["count"] == 2.5 and rows[0]["source"] == "correction" and rows[0]["kind"] == "ui_ux",
                  "a near-duplicate merges and a correction counts 1.5", rows=rows)
    witness.check("task-loop.prefs.durable", not [p for p in loop.prefs("ui_ux") if p["kind"] == GLOBAL and "decorative" in p["text"]],
                  "a kind rule never leaks into every task")


def _cycle(witness: Witness, root: Path) -> None:
    from .task_loop import TaskLoop, mod_learn
    from .usage_report import _prices, api_equivalent
    c = "task-loop.cycle.recorded"
    opened = mod_learn(root, {"phase": "begin", "session": "cycle", "origin": "user",
                              "text": "<system-reminder>Linked sessions now: none</system-reminder>\nRedesign the settings screen of the app with a calmer layout"})
    witness.check(c, opened["human"] and opened["kind"] == "ui_ux", "a typed prompt opens a ui_ux task", kind=opened["kind"])
    usage = {"input_tokens": 1200, "output_tokens": 800, "cache_read_input_tokens": 50000, "cache_creation_input_tokens": 3000, "model": "claude-opus-5-5"}
    done = mod_learn(root, {"phase": "finish", "session": "cycle", "answer": "I rebuilt the settings screen with grouped sections and a live preview.",
                            "usage": usage, "durationMs": 95000, "reason": "answer"})
    loop = TaskLoop(root)
    with loop.db() as db:
        row = dict(db.execute("SELECT * FROM runs WHERE id=?", (opened["runId"],)).fetchone())
    price = api_equivalent("claude-opus-5-5", 1200 + 50000 + 3000, 50000, 800, 3000, 0, _prices())["total"]
    witness.check(c, row["total_tokens"] == 1200 + 800 + 3000 and row["cache_tokens"] == 50000 and row["seconds"] == 95.0 and row["cost_usd"] == price
                  and "system-reminder" not in row["prompt"], "fresh tokens leave cache reads apart; cost is the Usage price; the reminder is stripped",
                  total=row["total_tokens"], cost=row["cost_usd"], expected=price)
    note = mod_learn(root, {"phase": "begin", "session": "cycle", "origin": "task-notification",
                            "text": "<task-notification><task-id>b1</task-id> finished</task-notification>"})
    more = mod_learn(root, {"phase": "finish", "session": "cycle", "answer": "", "usage": {"input_tokens": 100, "output_tokens": 50, "model": "claude-opus-5-5"},
                            "durationMs": 5000, "reason": "answer", "more": True})
    with loop.db() as db:
        after = dict(db.execute("SELECT * FROM runs WHERE id=?", (opened["runId"],)).fetchone())
    witness.check(c, not note["human"] and note["note"] == "" and more["runId"] == opened["runId"] and after["total_tokens"] == row["total_tokens"] + 150
                  and after["seconds"] == 100.0 and after["outcome"] is None,
                  "a notification opens no task and gets no note; its work adds to the open task without settling it")
    fixed = mod_learn(root, {"phase": "begin", "session": "cycle", "origin": "user", "text": "No, it still looks generic. Use the brand colours."})
    with loop.db() as db:
        settled = dict(db.execute("SELECT outcome, reward FROM runs WHERE id=?", (opened["runId"],)).fetchone())
    witness.check(c, settled["outcome"] == "corrected" and 0 <= settled["reward"] < 0.4 and fixed["kind"] == "ui_ux",
                  "the correction settles the task as corrected with a low reward and stays in its kind", outcome=settled, kind=fixed["kind"])
    # Every turn.complete reason settles the way it ended: answer stays open for Paul's next message, a stop is aborted,
    # a refusal or error failed; a phase the route does not know is refused instead of opening a task.
    ends = {}
    for reason in ("answer", "aborted", "refusal", "error", "stop_unconfirmed", "empty"):
        mod_learn(root, {"phase": "begin", "session": "end-" + reason, "origin": "user", "text": "Write the release notes for the new build"})
        ended = mod_learn(root, {"phase": "finish", "session": "end-" + reason, "answer": "", "usage": {}, "durationMs": 1000, "reason": reason})
        with loop.db() as db:
            ends[reason] = dict(db.execute("SELECT status, outcome FROM runs WHERE id=?", (ended["runId"],)).fetchone())
    try:
        mod_learn(root, {"phase": "nonsense", "session": "end-x", "text": "Write the release notes"})
        refused = False
    except ValueError:
        refused = True
    with loop.db() as db:
        stray = db.execute("SELECT COUNT(*) FROM runs WHERE session='claude-code:end-x'").fetchone()[0]
    witness.check(c, ends["answer"] == {"status": "completed", "outcome": None}
                  and all(ends[r]["outcome"] == "aborted" for r in ("aborted", "stop_unconfirmed"))
                  and all(ends[r]["outcome"] == "failed" for r in ("refusal", "error", "empty")) and refused and stray == 0,
                  "each end reason settles as it ended and an unknown phase opens nothing", ends=ends, refused=refused, stray=stray)


def _bandit(witness: Witness, root: Path) -> None:
    from .task_loop import EXPLORE, TaskLoop, uplift
    c = "task-loop.bandit.control"
    loop = TaskLoop(root)
    with loop.db() as db:
        for kind in ("writing", "study"):
            db.execute("INSERT INTO playbooks(version,kind,at,parent,material,text,status) VALUES(?,?,?,?,?,?,?)", (f"{kind}-v1", kind, 1.0, None, "a", "Neyvia task loop: a", "incumbent"))
            db.execute("INSERT INTO playbooks(version,kind,at,parent,material,text,status) VALUES(?,?,?,?,?,?,?)", (f"{kind}-v2", kind, 2.0, f"{kind}-v1", "b", "Neyvia task loop: b", "candidate"))
    rng = random.Random(7)
    picks = [loop._choose("writing", {"version": "writing-v1"}, rng)[0] for _ in range(2000)]
    share = picks.count("control") / len(picks)
    witness.check(c, abs(share - EXPLORE) < 0.03 and {"writing-v1", "writing-v2"} <= set(picks), "about 10% of tasks run without a playbook", controlShare=share)

    def rewarded(kind, variant, reward, n):
        with loop.db() as db:
            for i in range(n):
                db.execute("INSERT INTO runs(id,at,source,session,human,kind,variant,status,outcome,accepted,weight,reward) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                           (f"{kind}-{variant}-{i}-{uuid.uuid4().hex[:6]}", 10.0 + i, "proof", "s", 1, kind, variant, "completed", "praised", 1.0, 1.0, reward))
    rewarded("writing", "writing-v2", 0.9, 5)
    rewarded("writing", "writing-v1", 0.2, 8)
    witness.check(c, loop.decide("writing") is None, "five candidate runs are not enough to decide")
    rewarded("writing", "writing-v2", 0.9, 3)
    won = loop.decide("writing")
    statuses = {r["version"]: r["status"] for r in loop.history("writing")}
    witness.check(c, won and won["promoted"] == "writing-v2" and statuses == {"writing-v1": "retired", "writing-v2": "incumbent"},
                  "a candidate clearly better on real tasks replaces the incumbent", verdict=won)
    rewarded("study", "study-v2", 0.1, 8)
    rewarded("study", "study-v1", 0.85, 8)
    lost = loop.decide("study")
    witness.check(c, lost and lost["retired"] == "study-v2" and {r["version"]: r["status"] for r in loop.history("study")}["study-v1"] == "incumbent",
                  "a candidate clearly worse is retired and the incumbent stays", verdict=lost)
    treated = [{"accepted": 1.0, "reward": 0.8}] * 16 + [{"accepted": 0.0, "reward": 0.1}] * 4
    control = [{"accepted": 1.0, "reward": 0.6}] * 5 + [{"accepted": 0.0, "reward": 0.1}] * 5
    lift = uplift(treated, control)
    witness.check(c, lift["difference"] == 0.3 and lift["interval95"][0] < 0.3 < lift["interval95"][1] and lift["controlRuns"] == 10,
                  "the uplift is playbook arms minus the control share, with its interval", uplift=lift)


def _distill(witness: Witness, root: Path) -> None:
    from .task_loop import GLOBAL, NOTE_MAX, TaskLoop
    c = "task-loop.distill.evidence"
    loop = TaskLoop(root)
    loop._learn_preferences("I want every task to feel more original and surprising.", "creative", source="said", run=None)
    loop._learn_preferences("Make the poster bolder and less symmetric please.", "creative", source="correction", run=None)
    loop._learn_preferences("Make the poster bolder, less symmetric.", "creative", source="said", run=None)
    calls = []

    def fake(prompt, schema, root_, model=None, timeout=None):
        calls.append(prompt)
        ids = [line.split(" ", 1)[0] for line in prompt.splitlines() if line.startswith("pref-")]
        return {"answer": {"rules": [{"rule": "Make each result feel original and surprising.", "evidence": ids[:1]},
                                     {"rule": "A rule nobody said.", "evidence": ["pref-invented"]},
                                     {"rule": "No evidence at all.", "evidence": []}]}, "model": "fake", "tokens": {"total": 0}}
    for scope in (GLOBAL, "creative"):
        loop.distill(scope, decide_fn=fake)
    stored = loop.distilled("creative") + loop.distilled(GLOBAL)
    witness.check(c, len(calls) == 2 and [r["rule"] for r in stored] == ["Make each result feel original and surprising."] * 2
                  and all(r["evidence"] and not r["evidence"][0].endswith("invented") for r in stored),
                  "rules keep only real evidence ids; a rule with none is dropped", rules=stored)
    again = loop.distill("creative", decide_fn=fake)
    witness.check(c, len(calls) == 2 and again.get("skipped") == "evidence unchanged", "unchanged evidence makes no second model call")
    material = loop.material("creative")
    witness.check(c, [w["scope"] for w in material["wants"]] == ["creative", "every task"], "this kind's rules come before the rules for every task",
                  wants=material["wants"])
    long = {**material, "wants": [{"text": "x" * 300}] * 8, "stale": ["a phrase"] * 5, "missed": 9}
    text = loop.render("creative", "Creative", long, "creative-v9")
    witness.check(c, text.startswith("Neyvia task loop: ") and len(text) <= NOTE_MAX, "the note is bounded", length=len(text))


def _novelty(witness: Witness, root: Path) -> None:
    from .task_loop import TaskLoop
    c = "task-loop.novelty.near-asks"
    loop = TaskLoop(root)
    body = ("The hero section opens on a hand drawn map of the valley with the river as the scroll line, the pricing cards hang like "
            "wooden signs and the call to action is a lantern that lights as you reach it.")
    first = loop.begin(source="proof", session="nov-1", text="Design the landing page for the trail running app", rng=random.Random(1))
    witness.check(c, loop.finish(first["runId"], answer=body)["novelty"] is None, "with no similar ask there is no novelty score")
    loop.begin(source="proof", session="nov-x", text="Fix the database migration error in the importer", rng=random.Random(1))
    second = loop.begin(source="proof", session="nov-2", text="Design the landing page for the trail running app again", rng=random.Random(1))
    repeat = loop.finish(second["runId"], answer=body)["novelty"]
    third = loop.begin(source="proof", session="nov-3", text="Design a landing page for the trail running app", rng=random.Random(1))
    fresh = loop.finish(third["runId"], answer="A full screen video of runners at dawn, a live elevation chart that follows the cursor, "
                                               "and pricing told as three race distances with their finisher medals.")["novelty"]
    witness.check(c, repeat is not None and repeat < 0.1 and fresh is not None and fresh > 0.9, "a repeat scores near 0 and a fresh answer near 1",
                  repeat=repeat, fresh=fresh)
    for n in range(6):
        run = loop.begin(source="proof", session=f"stale-{n}", text=f"Write the release notes for version {n} of the desktop app", rng=random.Random(1))
        loop.finish(run["runId"], answer=f"Release {n}: seamless experience, robust and scalable, with a seamless experience for every user. Item {n * 7}.")
    stale = loop._stale_phrases(run["kind"])
    witness.check(c, "seamless experience" in stale, "a phrase most recent answers repeat becomes the be-fresh line", stale=stale)


def _wired(witness: Witness, root: Path) -> None:
    c = "task-loop.harness.wired"
    read = lambda rel: (REPO / rel).read_text(encoding="utf-8")
    chat, backend, host = read("src/grant_agent/web_backend_chat.py"), read("src/grant_agent/web_backend.py"), read("src/grant_agent/claude_code_host.py")
    register, learn = read("plugins/neyvia/hooks/register.ts"), read("plugins/neyvia/hooks/learn.ts")
    witness.check(c, 'chat_payload["_taskLoop"] = True' in backend and "TaskLoop(self.root).begin(" in chat and "TaskLoop(self.root).finish(" in chat
                  and 'loop_run["note"]' in chat, "the chat endpoint marks typed turns; the runner begins, adds the note and finishes")
    witness.check(c, 'step == "learn" and method == "POST"' in host and "mod_learn(root" in host, "the mod route answers learn")
    witness.check(c, "learnBegin(io" in register and "learnFinish(io" in register and "notes.push(playbook)" in register
                  and "${MOD_PATH}/learn" in learn and "phase: 'begin'" in learn and "phase: 'finish'" in learn,
                  "prompt.submit adds the playbook note as context; turn.complete closes the run")
    from .native_tools import NativeToolRegistry
    registry = NativeToolRegistry(root)
    classes = {name: registry.describe("neyvia." + name)["mutability_class"] for name in
               ("taskloop.trends", "taskloop.playbook", "taskloop.runs", "taskloop.prefs", "taskloop.forget", "taskloop.signal", "taskloop.backfill",
                "taskloop.learn", "taskloop.judge")}
    want = {"taskloop.trends": "read", "taskloop.playbook": "read", "taskloop.runs": "read", "taskloop.prefs": "read", "taskloop.forget": "artifact_write",
            "taskloop.signal": "artifact_write", "taskloop.backfill": "artifact_write", "taskloop.learn": "external_action", "taskloop.judge": "external_action"}
    witness.check(c, classes == want, "the nine tools are registered with their mutability", classes=classes)
    from .native_access import WORKSPACE_MUTATION_TOOLS
    witness.check(c, {"neyvia.taskloop.forget", "neyvia.taskloop.signal", "neyvia.taskloop.backfill"} <= set(WORKSPACE_MUTATION_TOOLS)
                  and "neyvia.taskloop.learn" not in WORKSPACE_MUTATION_TOOLS, "store writes are workspace grants; model calls stay Full access")


def _rsi(witness: Witness, root: Path) -> None:
    from types import SimpleNamespace
    from . import rsi_loop
    c = "task-loop.rsi.judge-hold"
    asked = []
    candidate = {"id": "rsi-proof-" + uuid.uuid4().hex[:8], "state": "built", "contracts": ["a.contract"],
                 "proof": {"results": {"a.contract": {"ok": True}}}, "files": ["src/grant_agent/foo.py", "config/proofs/foo.json"], "area": "foo"}
    held = rsi_loop.decide(SimpleNamespace(root=root), candidate, laya_fn=lambda observation: asked.append(1) or {"route": "laya", "decision": "keep"})
    witness.check(c, held["state"] == "held" and held["decision"]["why"] == "judge" and held["decision"]["files"] == ["config/proofs/foo.json"] and not asked,
                  "a patch touching its own contracts is held for the owner and LAYA is not asked", decision=held["decision"])
    for path in ("src/grant_agent/proofs_usage.py", "manuals/cl/usage.cl", "src/grant_agent/task_loop.py", "scripts/gate_x.py"):
        witness.check(c, bool(rsi_loop.JUDGE_PATHS.search(path)), "a judge path is recognised: " + path)
    plain = {**candidate, "id": candidate["id"] + "-plain", "files": ["src/grant_agent/foo.py"]}
    kept = rsi_loop.decide(SimpleNamespace(root=root), plain, laya_fn=lambda observation: {"route": "laya", "decision": "keep", "confidence": 0.9})
    witness.check(c, kept["state"] == "kept", "a patch that leaves its judges alone still reaches LAYA's keep")


def _image(witness: Witness, case: Path) -> None:
    from . import neyvia_image_studio as studio
    from .neyvia_image_tools import call
    from .proofs_image_gameart import FIXTURES, _sky_provider
    from .proofs_image_studio_tools import _service
    import os
    c = "task-loop.image.lessons"
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(case)  # the fixture bus owns this folder (self_check restores the variable)
    service = _service(case)
    project = case / "mod"
    project.mkdir()
    shutil.copyfile(FIXTURES / "ART-LEDGER.jsonl", project / "ART-LEDGER.jsonl")
    prompts = []
    sky = _sky_provider(FIXTURES / "sky-provider.png")
    saved = studio.PROVIDER_OVERRIDE
    studio.PROVIDER_OVERRIDE = lambda prompt, size, out_path, input_image: prompts.append(prompt) or sky(prompt, size, out_path, input_image)
    try:
        job = call(service, "image.assets", {"kind": "single", "name": "temple-sky", "subject": "dawn sky over a temple", "project": str(project),
                                             "background": "keep", "wait": True})
    finally:
        studio.PROVIDER_OVERRIDE = saved
    manifest = json.loads((Path(job["result"]["folder"]) / "manifest.json").read_text(encoding="utf-8"))
    applied = manifest.get("lessonsApplied") or []
    witness.check(c, job.get("status") == "done" and applied and "backdrops: never key" in " ".join(applied)
                  and all(text.rstrip(". ")[:160] in prompts[0] for text in applied),
                  "the provider prompt carries the fixes earlier single sets recorded, and the manifest lists them", applied=applied)


def _transcripts(folder: Path) -> Path:
    """Synthetic Claude Code history in the real transcript format: two sessions, typed prompts, a notification, usage."""
    projects = folder / "projects" / "C--demo"
    projects.mkdir(parents=True)
    from datetime import datetime, timedelta, timezone
    # A week ago, whatever today is: the trend the check reads looks back a limited number of weeks.
    first, second = ((datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT") for days in (8, 7))

    def user(session, at, text, origin="human", entry="claude-desktop"):
        return {"type": "user", "sessionId": session, "uuid": uuid.uuid4().hex, "timestamp": at, "entrypoint": entry, "turnOrigin": origin,
                "isSidechain": False, "message": {"role": "user", "content": text}}

    def assistant(session, at, text, tokens, tools=()):
        content = [{"type": "tool_use", "name": name, "id": uuid.uuid4().hex, "input": {}} for name in tools] + [{"type": "text", "text": text}]
        return {"type": "assistant", "sessionId": session, "uuid": uuid.uuid4().hex, "timestamp": at, "isSidechain": False,
                "message": {"id": "msg_" + uuid.uuid4().hex[:10], "model": "claude-opus-5-5", "content": content,
                            "usage": {"input_tokens": tokens, "output_tokens": tokens // 2, "cache_read_input_tokens": tokens * 10,
                                      "cache_creation_input_tokens": tokens // 4}}}
    a = [user("s-a", first + "09:00:00Z", "Redesign the settings screen of the app so it feels handmade. Make sure the buttons are real."),
         assistant("s-a", first + "09:04:00Z", "I rebuilt the settings screen with grouped sections.", 4000, ("Edit", "Bash")),
         user("s-a", first + "09:05:00Z", "<task-notification>build finished</task-notification>", origin="task_notification"),
         assistant("s-a", first + "09:06:00Z", "The build passed.", 1000),
         user("s-a", first + "09:10:00Z", "No, it still looks generic. I want the UI to feel warm, never like a template."),
         assistant("s-a", first + "09:20:00Z", "Reworked the palette and the type scale to feel warm.", 6000, ("Edit",)),
         user("s-a", first + "09:25:00Z", "thanks, perfect")]
    b = [user("s-b", second + "10:00:00Z", "Redesign the onboarding screen so the first step is obvious"),
         assistant("s-b", second + "10:03:00Z", "The first step is now a single large card.", 3000, ("Edit",)),
         user("s-b", second + "10:04:00Z", "Reply with the single word ok", origin="human", entry="cli"),
         user("s-b", second + "10:05:00Z", "Great, now redesign the profile screen layout too"),
         assistant("s-b", second + "10:09:00Z", "The profile screen now groups identity and settings.", 3500, ("Edit",))]
    for name, rows in (("s-a.jsonl", a), ("s-b.jsonl", b)):
        (projects / name).write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    return folder / "projects"


def _checks(witness: Witness, root: Path) -> list[dict]:
    import copy
    from .manual_check_proof import require
    from .task_loop import TaskLoop, call
    c = "task-loop.checks-bound"
    proved = []
    projects = _transcripts(root / "history")
    imported = call(root, "taskloop.backfill", {"projects": str(projects)})
    witness.check(c, imported["imported"] == 5 and imported["prompts"] == 5, "five typed prompts are imported; the scripted cli prompt and the notification are not",
                  imported={k: imported[k] for k in ("prompts", "imported", "skipped")})
    loop = TaskLoop(root)
    with loop.db() as db:
        rows = {r["prompt"][:20]: dict(r) for r in db.execute("SELECT * FROM runs")}
    first = rows["Redesign the setting"]
    witness.check(c, first["outcome"] == "corrected" and first["tools"] == 2 and first["edits"] == 1 and first["total_tokens"] == 5000 + 2500 + 1250,
                  "history runs carry the outcome from the next prompt and the work up to it", run={k: first[k] for k in ("outcome", "tools", "edits", "total_tokens")})
    baseline = call(root, "taskloop.trends", {})
    hollow = copy.deepcopy(baseline)
    for kind in hollow["kinds"].values():
        kind["overall"]["medianTokens"] = None
    proved.append(require(MANUAL, "overview", "history-imported", baseline, misses=[hollow, {**baseline, "kinds": {}}], tool="neyvia.taskloop.trends", args={}))
    trend = call(root, "taskloop.trends", {"kind": "ui_ux"})
    proved.append(require(MANUAL, "overview", "trend-measured", trend, inputs={"kind": "ui_ux"}, misses=[{**trend, "kinds": {}}, {**trend, "ok": False}],
                          tool="neyvia.taskloop.trends", args={"kind": "ui_ux"}))

    def fake(prompt, schema, root_, model=None, timeout=None):
        ids = [line.split(" ", 1)[0] for line in prompt.splitlines() if line.startswith("pref-")]
        return {"answer": {"rules": [{"rule": "Make the interface feel warm and handmade, never like a template.", "evidence": ids[:2]}] if ids else []},
                "model": "fake", "tokens": {"total": 0}}
    learned = loop.learn(decide_fn=fake)
    witness.check(c, learned["playbooks"].get("ui_ux"), "learning builds a ui_ux playbook", playbooks=learned["playbooks"])
    book = call(root, "taskloop.playbook", {"kind": "ui_ux"})
    witness.check(c, "warm and handmade" in book["playbook"]["text"], "the playbook carries the distilled rule", text=book["playbook"]["text"][:300])
    long = copy.deepcopy(book)
    long["playbook"]["text"] = "Neyvia task loop: " + "x" * 2000
    proved.append(require(MANUAL, "overview", "playbook-bound", book, inputs={"kind": "ui_ux"}, misses=[long, {**book, "playbook": None},
                          {**book, "arms": [a for a in book["arms"] if a["status"] != "control"]}], tool="neyvia.taskloop.playbook"))
    pref = next(p for p in call(root, "taskloop.prefs", {"kind": "ui_ux"})["prefs"] if p["status"] == "active")
    before = call(root, "taskloop.prefs", {"kind": "ui_ux"})
    call(root, "taskloop.forget", {"id": pref["id"]})
    after = call(root, "taskloop.prefs", {"kind": "ui_ux"})
    proved.append(require(MANUAL, "overview", "pref-forgotten", after, inputs={"kind": "ui_ux", "id": pref["id"]}, misses=[before], tool="neyvia.taskloop.prefs"))
    run = rows["Redesign the onboard"]["id"]
    earlier = call(root, "taskloop.runs", {"limit": 200})
    call(root, "taskloop.signal", {"runId": run, "outcome": "rejected", "evidence": "contract ui.onboarding failed"})
    later = call(root, "taskloop.runs", {"limit": 200})
    proved.append(require(MANUAL, "overview", "signal-settled", later, inputs={"runId": run, "outcome": "rejected", "evidence": "x"}, misses=[earlier],
                          tool="neyvia.taskloop.runs", args={"limit": 200}))
    from .cl import task_loop_effects as effects
    from types import SimpleNamespace
    protocol = SimpleNamespace(gateway=SimpleNamespace(root=root))
    args = {"runId": run, "outcome": "praised", "evidence": "Paul said thanks"}
    previous = effects.snapshot_for(protocol, "neyvia.taskloop.signal", args)
    value = call(root, "taskloop.signal", args)
    check = effects.checks_for(protocol, "neyvia.taskloop.signal", args)[0]["check"]
    witness.check(c, check(args, value, previous) is True and check({**args, "outcome": "rejected"}, value, previous) is False
                  and check(args, value, effects.snapshot_for(protocol, "neyvia.taskloop.signal", args)) is False,
                  "the CL effect accepts its own new signal and refuses other arguments or an old snapshot")
    witness.check(c, len(proved) == 5, "every task-loop check passed on its goal and failed on its misses", checks=len(proved))
    return proved


def self_check(root=None, selected=None) -> dict:
    import os
    from .contract_gate import wants
    started = time.perf_counter()
    if selected is not None and not set(selected).intersection(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}
    if not wants(CONTRACTS):
        return {"ok": True, "contracts": [], "cases": [], "durationMs": 0}
    case = (Path(root) if root else Path(tempfile.gettempdir()) / "neyvia-task-loop") / uuid.uuid4().hex
    case.mkdir(parents=True, exist_ok=False)
    witness = Witness()
    previous_state = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(case)
    try:
        from .task_loop import TaskLoop
        _followups(witness)
        for name in ("prefs", "cycle", "bandit", "distill", "novelty", "wired", "rsi", "image", "checks"):
            (case / name).mkdir()
        _prefs(witness, TaskLoop(case / "prefs"))
        _cycle(witness, case / "cycle")
        _bandit(witness, case / "bandit")
        _distill(witness, case / "distill")
        _novelty(witness, case / "novelty")
        _wired(witness, case / "wired")
        _rsi(witness, case / "rsi")
        _image(witness, case / "image")
        proved = _checks(witness, case / "checks")
        return {"ok": not witness.failures, "contracts": list(CONTRACTS), "cases": witness.cases, "failures": witness.failures, "manualChecks": proved,
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(case),
                "frontier": "Proves the loop's mechanics on a scratch store with synthetic transcripts and a fake model for distillation; whether "
                            "playbooks make real answers better is measured by scripts/task_loop_replay.py and the live uplift, not claimed here."}
    except Exception as error:  # noqa: BLE001 - report, never hide
        if not witness.failures:
            witness.failures.append(f"{type(error).__name__}: {error}")
            witness.cases.append({"id": "task-loop", "contracts": list(CONTRACTS), "ok": False, "error": f"{type(error).__name__}: {error}"})
        return {"ok": False, "contracts": list(CONTRACTS), "cases": witness.cases, "failures": witness.failures,
                "durationMs": round((time.perf_counter() - started) * 1000, 3), "stateRoot": str(case)}
    finally:
        if previous_state is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous_state
