"""Chat feel contracts (plan 41, feel2 lane): what a chat shows of an agent's checklist calls and commands.

Found 1 Nov in a real Native GPT-6 Luna chat (codexshell scratch): the plan tool's result showed as a raw JSON block,
and every finished command row read "Exit not reported · Duration not reported" although the live stream had both.
Offline: fixture calls and a temporary stream file; no chat, model or service is touched.
"""
from __future__ import annotations

import json
import re
import sys
import tempfile
import time
from pathlib import Path

from .proofs_a_sessions import require

REPO = Path(__file__).resolve().parents[2]
ACTIVITY_MODEL = REPO / "web/src/neyvia/next/nxThreadActivityModel.js"

STEPS = [{"step": "List the files in this folder", "status": "completed"}, {"step": "Report the results", "status": "in_progress"}]


def _plan_gateway_procedure() -> dict:
    """neyvia.tools.invoke {tool: neyvia.plan.update} is a checklist call, saved or live; refusals and odd inputs are not."""
    from .connected_sessions.neyvia_items import segments_from, tool_item
    from .connected_sessions.plan import plan_op
    contract = "chat.plan.gateway-call"
    wrapped = {"tool": "neyvia.plan.update", "arguments": {"plan": STEPS}}
    op = plan_op("neyvia.tools.invoke", wrapped)
    require(op and op["op"] == "replace" and [item["text"] for item in op["items"]] == [s["step"] for s in STEPS]
            and op["items"][1]["status"] == "in_progress", contract, "a plan call through tools.invoke must read as the checklist it set")
    as_text = plan_op("neyvia.neyvia.tools.invoke", {"tool": "neyvia.plan.update", "arguments": json.dumps({"plan": STEPS})})
    require(as_text == op, contract, "arguments sent as a JSON string must give the same checklist (Codex MCP naming too)")
    require(plan_op("neyvia.tools.invoke", {"tool": "neyvia.tools.invoke", "arguments": wrapped}) is None, contract,
            "a wrapper inside a wrapper is not a checklist call")
    require(plan_op("neyvia.tools.invoke", {"tool": "neyvia.plan.update", "arguments": "{not json"}) is None, contract,
            "unreadable arguments are not a checklist call")
    require(plan_op("neyvia.tools.invoke", {"tool": "neyvia.terminal.exec", "arguments": {"command": "dir"}}) is None, contract,
            "another tool through the gateway is not a checklist call")
    ok_output = json.dumps({"content": [{"type": "text", "text": json.dumps({"ok": True})}]})
    refused_output = json.dumps({"content": [{"type": "text", "text": json.dumps({"ok": False, "error": "doneWhen must be a valid CL observer expression"})}],
                                 "structuredContent": {"ok": False}})
    # The receipt shape saved before 2 Nov (activitySegments: no exit code, no duration), as the real chat stored it.
    saved = [{"kind": "tool", "callId": "c1", "tool": "neyvia.tools.invoke", "status": "completed", "input": json.dumps(wrapped), "output": ok_output},
             {"kind": "tool", "callId": "c2", "tool": "neyvia.tools.invoke", "status": "failed", "input": json.dumps(wrapped), "output": refused_output}]
    rows = [tool_item(segment, "t#tool-" + segment["id"], index, None, finished=True).data
            for index, segment in enumerate(segments_from(saved))]
    require(rows[0].get("plan") == op and rows[0]["title"] == "neyvia.plan.update", contract,
            "a saved gateway plan call must carry the checklist and name the tool it ran, not the wrapper")
    require("plan" not in rows[1] and rows[1]["status"] == "error", contract, "a refused plan update must not move the checklist")
    return {"op": op["op"], "items": len(op["items"]), "savedTitle": rows[0]["title"], "refusedStatus": rows[1]["status"]}


def _receipt_facts_procedure(scratch: Path) -> dict:
    """A command's exit code and duration survive the saved receipt; old receipts get them back from the turn's stream."""
    from . import web_backend
    from .chat_stream import _stream_commands
    from .connected_sessions.neyvia_items import segments_from, tool_item, with_command
    from .web_backend_receipts import activity_segments_from_timeline
    contract = "chat.command.receipt-facts"
    timeline: list = []
    for status, extra in (("started", {}), ("completed", {"exitCode": 0, "durationMs": 1234, "output": "42"})):
        web_backend._push_tool_timeline_event(timeline, kind="runtime.tool", summary="commandExecution", at="2026-11-02T00:00:00Z",
                                              status=status, command="python -c \"print(6*7)\"",
                                              details={"tool": "commandExecution", "callId": "x1", "toolStatus": status, **extra})
    require(timeline[1].get("exitCode") == 0 and timeline[1].get("durationMs") == 1234, contract,
            "the saved timeline row must keep the exit code and the provider's duration as numbers")
    segments = segments_from(activity_segments_from_timeline(timeline))
    row = tool_item(segments[0], "t#tool-x1", 0, None, finished=True).data
    require(row["exitCode"] == 0 and row["durationMs"] == 1234 and "durationSource" not in row, contract,
            "a saved command row must show the reported exit code and duration, not as observed")
    # A receipt saved before the fix kept neither; the turn's stream (start and result events) still has them.
    stream = scratch / "chat-turn-old.jsonl"
    lines = [{"kind": "runtime.tool", "data": {"tool": "commandExecution", "toolStatus": "started", "callId": "old1", "command": "dir"}, "at": 1000.0},
             {"kind": "runtime.tool", "data": {"tool": "commandExecution", "toolStatus": "completed", "callId": "old1", "command": "dir", "exitCode": 0}, "at": 1003.054},
             {"kind": "runtime.tool", "data": {"tool": "commandExecution", "toolStatus": "completed", "callId": "old2", "command": "ver"}, "at": 1004.0}]
    stream.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    facts = _stream_commands(str(stream), stream.stat().st_mtime_ns, stream.stat().st_size)
    old = [{"kind": "tool", "callId": "old1", "tool": "commandExecution", "status": "completed", "input": "", "output": "a"},
           {"kind": "tool", "callId": "old2", "tool": "commandExecution", "status": "completed", "input": "ver", "output": "b"}]
    restored = [tool_item(with_command(segment, lambda: facts), "t#tool-" + segment["id"], index, None, finished=True).data
                for index, segment in enumerate(segments_from(old))]
    require(restored[0]["exitCode"] == 0 and restored[0]["durationMs"] == 3054 and restored[0]["durationSource"] == "transport-observed"
            and restored[0]["input"] == "dir", contract, "an old saved command must get its exit code and observed duration back from its stream")
    require(restored[1]["exitCode"] is None and restored[1]["durationMs"] is None, contract,
            "a command whose stream has no exit code or start stays honestly unreported, never invented")
    return {"saved": {"exitCode": row["exitCode"], "durationMs": row["durationMs"]},
            "restored": {k: restored[0].get(k) for k in ("exitCode", "durationMs", "durationSource")},
            "absent": {k: restored[1].get(k) for k in ("exitCode", "durationMs")}}


_ROW_SCRIPT = r"""
const m = await import(process.argv[1]);
const vault = { name: "browser.vault.fill", title: "browser.vault.fill", category: "other", status: "ok", input: { tabId: "t1", entryId: "login-534e9", revision: "r3" }, output: JSON.stringify({ ok: true, entryId: "login-534e9", entryLabel: "Grocery (test)" }) };
const plan = { op: "replace", items: [{ id: "1", text: "List the files", status: "completed" }, { id: "2", text: "Report", status: "in_progress" }], source: "neyvia-intent" };
const out = {
  replace: m.activityLabel({ name: "neyvia.tools.invoke", title: "neyvia.plan.update", category: "other", status: "ok", plan }),
  steps: m.planChange({ plan })?.steps?.length,
  running: m.activityLabel({ name: "neyvia.tools.invoke", title: "neyvia.plan.update", category: "other", status: "running" }),
  refused: m.activityLabel({ name: "neyvia.tools.invoke", title: "neyvia.plan.update", category: "other", status: "error" }),
  update: m.activityLabel({ name: "TaskUpdate", title: "TaskUpdate", category: "other", status: "ok", plan: { op: "update", id: "3", status: "completed" } }),
  malformed: m.planChange({ plan: { op: "weird" } }),
  describe: m.activityLabel({ name: "neyvia.tools.describe", title: "neyvia.tools.describe", category: "other", status: "ok" }),
  other: m.activityLabel({ name: "neyvia.rea.hashlink", title: "neyvia.rea.hashlink", category: "other", status: "ok" }),
  read: m.activityLabel({ name: "Read", category: "read", files: ["src/app.js"], status: "ok" }),
  vault: m.activityLabel(m.displayData(vault)),
  vaultInput: m.displayData(vault).input,
  vaultMod: m.activityLabel(m.displayData({ name: "mcp__neyvia__tools_call", title: "mcp__neyvia__tools_call", category: "mcp", status: "ok", input: JSON.stringify({ tool: "browser.vault.fill", arguments: vault.input }), output: vault.output })),
  vaultUnlabelled: m.activityLabel(m.displayData({ ...vault, output: "{}" })),
};
console.log(JSON.stringify(out));
"""


def _readable_row_procedure() -> dict:
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.plan.readable-row"
    done = subprocess.run(["node", "--input-type=module", "-e", _ROW_SCRIPT, ACTIVITY_MODEL.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the thread activity model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    require(seen["replace"] == "Updated the checklist · 1 of 2 done" and seen["steps"] == 2, contract,
            "a checklist call reads as its progress, with its steps for the row body")
    require(seen["running"] == "Updating the checklist" and seen["refused"] == "Checklist update refused" and seen["update"] == "Step 3 · done",
            contract, "running, refused and single-step checklist calls read in plain words")
    require(seen["malformed"] is None, contract, "an unreadable plan operation falls back to the recorded call, never a guessed checklist")
    require("." not in seen["describe"] and "." not in seen["other"] and seen["read"] == "Read app.js", contract,
            "Neyvia tool ids read as words, other titles are unchanged")
    require(seen["vault"] == seen["vaultMod"] == "Filled the saved sign-in \u201cGrocery (test)\u201d" and seen["vaultInput"].get("signIn") == "Grocery (test)"
            and "entryId" not in seen["vaultInput"] and seen["vaultUnlabelled"] == "Filled the saved sign-in", contract,
            "a saved sign-in reads by its label, never its raw entry id, and claims no label it was not given")
    return seen


_STOP_GATE_SCRIPT = r"""
const m = await import(process.argv[1]);
const gates = JSON.parse(process.argv[2]);
console.log(JSON.stringify(gates.map(gate => m.stopGateLine(gate))));
"""


def _stop_gate_row_procedure(scratch: Path) -> dict:
    """The stop gate's decision becomes a persisted chat row (N4): two send-backs, then the give-up at the limit."""
    import subprocess
    import uuid
    from . import claude_code_host as host
    from .intent_brief import decorate_page
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.stop-gate.sent-back-row"
    root = scratch / "stop-gate"
    root.mkdir(parents=True, exist_ok=True)
    session = "proof-stop-gate-" + uuid.uuid4().hex[:12]
    host.remember_checklist(session, [{"text": "Write the menu", "status": "completed"},
                                      {"text": "Ship the fix", "status": "in_progress"}, {"text": "Check the colours", "status": "pending"}])
    published: list = []
    try:
        decisions = [host._stop(root, {"session": session}) for _ in range(host.MAX_BLOCKS + 1)]
        rows = [host.note_send_back(root, session, d["sentBack"], publish=published.append) for d in decisions]
        host.remember_checklist(session, [{"text": "Ship the fix", "status": "completed"}])
        passed = host._stop(root, {"session": session})
    finally:
        with host._lock:
            for store in (host._blocks, host._mirror):
                store.pop(session, None)
    sent = [d["sentBack"] for d in decisions]
    require([s["attempt"] for s in sent] == [1, 2, 2] and all(s["max"] == host.MAX_BLOCKS and s["n"] == 2 for s in sent)
            and sent[0]["names"] == ["Ship the fix", "Check the colours"] and [s["unproven"] for s in sent] == [False, False, True],
            contract, "each send-back carries how many items are open, which, its attempt and the limit; the give-up is marked unproven")
    require(decisions[0]["block"] and decisions[1]["block"] and not decisions[2]["block"] and "sentBack" not in passed, contract,
            "the model is still sent back exactly as before, and a turn whose list is done adds no row")
    texts = [row["data"]["text"] for row in rows]
    require(texts[0] == texts[1] == "Sent back: 2 items on its list still open (Ship the fix; Check the colours)"
            and texts[2] == "Ended as unproven: the list still had Ship the fix; Check the colours", contract,
            "the row says it in plain words: what was sent back, or that the turn ended unproven")
    require(len({row["id"] for row in rows}) == 3 and all(row["kind"] == "notice" for row in rows)
            and rows[2]["data"]["level"] == "warning" and rows[0]["data"]["level"] == "info", contract,
            "every decision is its own quiet notice row; the give-up is a caution, not an error")
    chat = published[0]["sessionId"] if published else ""
    require([event["item"]["id"] for event in published] == [row["id"] for row in rows] and chat.startswith("external:claude-code:"),
            contract, "each row is published live to the Neyvia chat of that Claude Code session")
    reread = [item["id"] for item in decorate_page(root, chat, {"items": []})["items"]]
    require(all(row["id"] in reread for row in rows), contract, "the rows are persisted, so a reload of the chat still shows them")
    done = subprocess.run(["node", "--input-type=module", "-e", _STOP_GATE_SCRIPT, ACTIVITY_MODEL.as_uri(),
                           json.dumps([row["data"]["stopGate"] for row in rows] + [None, {"n": 1, "names": ["Report"]}])],
                          cwd=REPO, capture_output=True, text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the thread activity model must load under node: " + done.stderr[-400:])
    drawn = json.loads(done.stdout)
    require(drawn[:3] == texts and drawn[3] == "" and drawn[4] == "Sent back: 1 item on its list still open (Report)", contract,
            "the chat draws the same words from the row's counts and names; a row without a gate reading draws nothing")
    return {"attempts": [s["attempt"] for s in sent], "rows": texts, "published": len(published), "persisted": len(reread)}


CUA_MODEL = REPO / "web/src/neyvia/next/nxCuaModel.js"
_GUARD_SCRIPT = r"""
const m = await import(process.argv[1]);
const row = d => ({ by: "agent", preservation: { policy: "agent-attribution", preservationObservable: true,
  attributedDeltas: { foreground_changes: 0, new_visible_windows: 0, injected_mouse_events: 0, injected_keyboard_events: 0, ...d } } });
console.log(JSON.stringify({
  zero: m.guardLine([row({}), row({}), { by: "paul", text: "Clicked" }]),
  some: m.guardLine([row({ injected_mouse_events: 2, new_visible_windows: 1 }), row({ injected_keyboard_events: 1 })]),
  unmeasured: m.guardLine([{ by: "agent", text: "Clicked" }, { by: "agent", preservation: { preservationObservable: true, foregroundPreserved: true } }]),
  unobservable: m.guardLine([{ by: "agent", preservation: { policy: "agent-attribution", preservationObservable: false,
    attributedDeltas: { new_visible_windows: 0, injected_mouse_events: 0, injected_keyboard_events: 0 } } }]),
}));
"""


def _guard_line_procedure() -> dict:
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.cua.guard-counts"
    done = subprocess.run(["node", "--input-type=module", "-e", _GUARD_SCRIPT, CUA_MODEL.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the computer-use model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    require(seen["zero"] == "Your mouse and keyboard: untouched (0 inputs) \u00b7 2 actions measured", contract,
            "measured actions with no counted input read as untouched, with how many actions were measured")
    require(seen["some"].startswith("Your mouse and keyboard: 3 inputs from the agent (2 mouse, 1 keyboard)")
            and "1 window appeared on your screen" in seen["some"], contract, "counted inputs and new windows are said, not hidden")
    require(seen["unmeasured"] == "" and seen["unobservable"] == "", contract,
            "with no measured guard reading the line is absent, never a zero nobody read")
    return seen


ACCESS_MODEL = REPO / "web/src/neyvia/next/nxAccessModel.js"
# Seen 2 Nov on the scratch PC: Send on a prose request opened "This needs to save files. Allow edits for this chat?"
# (and words typed next dismissed it, so the message was never sent). Asked of the composer's own model under node.
ACCESS_CASES = {
    "Write about 120 words on a quiet river at dawn, in plain prose. No tools are needed for this reply.": False,
    "Write me a short poem about autumn": False,
    "Write a 3 line haiku about rain": False,
    "Write two paragraphs explaining the bug": False,
    "Use your checklist tool to set two steps: 1) run a command, 2) report.": False,
    "Write a short story into story.md": True,
    "Write a poem and save it as poem.txt": True,
    "Write a script that renames the photos": True,
    "Write the README for this project": True,
    "Fix the login bug": True,
}
_ACCESS_SCRIPT = """
const m = await import(process.argv[1]);
const cases = JSON.parse(process.argv[2]);
console.log(JSON.stringify(Object.fromEntries(Object.keys(cases).map(text => [text, m.needsWrites(text)]))));
"""


def _access_ask_procedure() -> dict:
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.access.ask-only-for-files"
    done = subprocess.run(["node", "--input-type=module", "-e", _ACCESS_SCRIPT, ACCESS_MODEL.as_uri(), json.dumps(ACCESS_CASES)], cwd=REPO,
                          capture_output=True, text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the composer's access model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    wrong = {text: seen.get(text) for text, want in ACCESS_CASES.items() if seen.get(text) is not want}
    require(not wrong, contract, f"Send asks to allow edits only for a request that saves or changes files: {wrong}")
    return {"cases": len(ACCESS_CASES), "asks": sorted(text[:32] for text, asked in seen.items() if asked)}


SIDEBAR_MODEL = REPO / "web/src/neyvia/next/nxSidebarModel.js"
OVERVIEW_MODEL = REPO / "web/src/neyvia/next/nxOverviewPresentation.js"
SIDEBAR_ROWS = REPO / "web/src/neyvia/next/nxSidebarRows.js"
# Seen 2 Nov (AFTER5 profile): the first words of a reply froze the window for 45.9 s in one sidebar render of 819 chats
# (every row rebuilt on each streamed change; folder keys re-made for every chat x every known folder).
_SIDEBAR_RENDER_SCRIPT = r"""
const sm = await import(process.argv[1]);
const ov = await import(process.argv[2]);
const known = { a: { name: "repo", path: String.raw`C:\x\repo` }, b: { name: "src", path: "C:/x/repo/src" }, s: { name: "S", path: "C:/x/repo/src/deep", subject: true } };
const deep = { id: "1", cwd: String.raw`C:\x\repo\src\deep\more` };
const row = { id: "r", status: "done", sidebar: { progress: { text: "Built the app and ran the checks.", at: "2026-11-02T03:00:00Z" } } };
const thread = { items: [{ kind: "assistant", at: "2026-11-02T04:00:00Z", data: { text: "Newer progress here." } }] };
const fresh = { id: "f", status: "working", updated_at: new Date().toISOString(), workObservedAt: Date.now() };
const first = ov.overviewActivity(row);
console.log(JSON.stringify({
  fromObject: sm.knownProjectFor(deep, known)?.project_name, fromRoots: sm.knownProjectFor(deep, sm.knownRoots(known))?.project_name,
  elsewhere: sm.knownProjectFor({ id: "2", cwd: "D:/elsewhere" }, sm.knownRoots(known)),
  sameAnswer: first === ov.overviewActivity(row), withThread: ov.overviewActivity(row, thread).text, back: ov.overviewActivity(row).text,
  starting: ov.overviewActivity(fresh).state, later: ov.overviewActivity(fresh, undefined, { now: Date.now() + 60000 }).state,
}));
"""


def _sidebar_render_procedure() -> dict:
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.sidebar.render-scales"
    done = subprocess.run(["node", "--input-type=module", "-e", _SIDEBAR_RENDER_SCRIPT, SIDEBAR_MODEL.as_uri(), OVERVIEW_MODEL.as_uri()], cwd=REPO,
                          capture_output=True, text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the sidebar models must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    require(seen["fromObject"] == seen["fromRoots"] == "src" and seen["elsewhere"] is None, contract,
            "a chat's folder finds the same deepest known project (never a sidebar group) from the prepared folder list")
    require(seen["sameAnswer"] and seen["withThread"] == "Newer progress here." and seen["back"] == "Built the app and ran the checks.", contract,
            "a row's state is worked out once per row and thread, and a newer thread is never answered from the old one")
    require(seen["starting"] == "Working" and seen["later"] == "Updates delayed", contract,
            "a running chat with no news for 45 s turns from Working to Updates delayed with the clock (never kept)")
    rows = SIDEBAR_ROWS.read_text(encoding="utf-8")
    require("knownRoots(roots)" in rows and "kept.inputs.every((value, index) => value === inputs[index])" in rows
            and "threads[session.id], overviewIndex, place, projects, folders]" in rows, contract,
            "the sidebar keeps a chat's row while nothing it is made from changed, its thread included")
    # AFTER6 phone profile: 16.6 s at first words still went to needs-you, task attention and the label rules per chat.
    model = SIDEBAR_MODEL.read_text(encoding="utf-8")
    attention = (REPO / "web/src/neyvia/next/nxTaskAttention.js").read_text(encoding="utf-8")
    meaning = (REPO / "web/src/neyvia/next/nxSummaryMeaning.js").read_text(encoding="utf-8")
    require("needsYouKept.get(session)" in model and "if (session.status !== 'working') needsYouKept.set" in model
            and "attentionKept.set(row, value)" in attention and "export const storyLabel = byText(" in meaning
            and "export const endedLabel = byText(" in meaning, contract,
            "needs-you (never for a working chat), a row's task attention and the story and ended labels are worked out once per row or text")
    return seen


# Words a person saw in reachable chat rows that only meant something to Neyvia's code (plan 40 #8, 1-2 Nov).
INTERNAL_LABELS = {"Latest step unavailable": ("NxSidebarParts.jsx", "NxAgentsOverview.jsx"),
                   "by the transport": ("NxThread.jsx", "NxThreadReasoning.jsx"),
                   "transport didn": ("NxThread.jsx",),
                   "nx-runstrip-context": ("NxRunStrip.jsx",)}


def _calm_voice_procedure() -> dict:
    contract = "chat.voice.no-internal-labels"
    found = {}
    for label, files in INTERNAL_LABELS.items():
        for name in files:
            text = (REPO / "web/src/neyvia/next" / name).read_text(encoding="utf-8")
            if label in text:
                found.setdefault(label, []).append(name)
    require(not found, contract, f"internal labels are back in chat rows: {found}")
    sidebar = (REPO / "web/src/neyvia/next/NxSidebarParts.jsx").read_text(encoding="utf-8")
    # Since the one-live-line rows (42ba1084f) a row with nothing to say renders no step line at all.
    require(sidebar.count('className="nx-row-step"') == 1 and '{line ? <span className="nx-row-step">{line}</span> : null}' in sidebar and "Latest step unavailable" not in sidebar, contract,
            "a sidebar row with no known step shows no step line and never announces an unavailable step")
    # A turn that failed in the warm worker reads as its reason, never as a Python class name (seen 2 Nov: "ValueError: ...").
    from .warm_sessions import failure_line
    traceback_tail = "Traceback (most recent call last):\n  File \"x.py\", line 1, in <module>\nValueError: Goal mode only works with ..."
    require(failure_line(traceback_tail) == "Goal mode only works with ..." and failure_line("") == "Native invocation failed."
            and failure_line("plain words: kept") == "plain words: kept"
            and failure_line("grant_agent.proof_contracts.ContractViolation: x") == "x", contract,
            "a failed turn shows its reason without the Python exception name, and plain lines stay as they are")
    agent = (REPO / "src/grant_agent/neyvia_agent.py").read_text(encoding="utf-8")
    require("owns its execution loop" not in agent and "pick a Neyvia model, then send again" in agent, contract,
            "Goal mode on a Codex route says what to do next, in plain words")
    strip = (REPO / "web/src/neyvia/next/NxIndicators.jsx").read_text(encoding="utf-8")
    # Seen 2 Nov: a bare "Context 95% full" in the strip beside the open chat's own 25% ring read as a contradiction; named
    # ("<chat>: context 86% full") it was still noise on every screen (wave 42). The composer ring is the one place.
    require("% full" not in strip, contract, "the status strip shows no context fullness line; the composer ring does")
    # Wave 42: every visible string in the chat, sidebar, cards and settings is checked against known internal labels.
    from . import feel3_checks
    sweep = feel3_checks.calm_voice(REPO)
    return {"checked": sorted(INTERNAL_LABELS), "found": found, "failureLine": failure_line(traceback_tail), "sweep": sweep}


def _defects_procedure() -> dict:
    """The eight defects seen in the 1-2 Nov screenshots stay fixed (each check also fails on the code that had it:
    scripts/feel3_fix_contracts.py, receipt plans/logs/nx42/feel3/fix-contracts.json)."""
    from . import feel3_checks
    seen = {}
    for name in feel3_checks.DEFECTS:
        if name == "calm-voice":
            continue  # run by chat.voice.no-internal-labels
        result = feel3_checks.run(name, REPO)
        require(result["ok"], "chat.fix." + name, result.get("error", ""))
        seen[name] = result["observed"]
    return seen


class _Process:
    def poll(self):
        return None


class _Worker:
    def __init__(self, cwd, busy):
        self.cwd, self.busy, self.used, self.process = str(Path(cwd).resolve()), busy, 0.0, _Process()
        self.retiring = False


def _typing_prepare_procedure(scratch: Path) -> dict:
    """Typing reads only tracked, non-private files the draft names, writes nothing, drops stale drafts, keeps the
    project's idle warm session (never a busy one), and does nothing when switched off."""
    import os
    import subprocess
    from . import typing_prepare, warm_sessions
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.typing.prepare-safe"
    project = scratch / "typing-project"
    (project / "docs").mkdir(parents=True, exist_ok=True)
    files = {"app.py": "print('hi')\n", "docs/guide.md": "# Guide\n", ".env": "TOKEN=x\n", "keys/secret.json": "{}\n", "notes.txt": "untracked\n"}
    for name, body in files.items():
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text(body, encoding="utf-8")
    git = lambda *args: subprocess.run(["git", "-C", str(project), *args], capture_output=True, timeout=30, **hidden_windows_subprocess_kwargs())
    git("init", "-q")
    git("add", "app.py", "docs/guide.md", ".env", "keys/secret.json")
    before = {p.relative_to(project).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size) for p in project.rglob("*") if p.is_file() and ".git" not in p.parts}
    draft = "Fix the crash in app.py, see docs/guide.md and .env and keys/secret.json and notes.txt and missing.py"
    saved = {key: os.environ.get(key) for key in ("NEYVIA_TYPING_PREPARE", "NEYVIA_WARM_PROJECTS")}
    workers, primed = list(warm_sessions._workers), dict(warm_sessions._primed)
    try:
        os.environ["NEYVIA_TYPING_PREPARE"] = "0"
        off = typing_prepare.prepare("chat-a", str(project), draft, 5, native=True, wait=True)
        require(off == {"ok": True, "prepared": False, "reason": "off"}, contract, "switched off, a typing pause does nothing at all")
        os.environ["NEYVIA_TYPING_PREPARE"] = "1"
        os.environ["NEYVIA_WARM_PROJECTS"] = "0"  # no interpreter may start inside a proof
        done = typing_prepare.prepare("chat-a", str(project), draft, 5, native=False, wait=True)
        require(done["named"] == ["app.py", "docs/guide.md"], contract,
                f"only tracked, non-private files the draft names are read, got {done['named']}")
        require([f["path"] for f in done["files"]] == ["app.py", "docs/guide.md"] and done["session"] == "runs in its own app", contract,
                "the named files are read once; a Claude or Codex app chat does not start a Neyvia interpreter")
        require("TOKEN" not in json.dumps(done) and "print" not in json.dumps(done), contract, "the answer names files, never their contents")
        after = {p.relative_to(project).as_posix(): (p.stat().st_mtime_ns, p.stat().st_size) for p in project.rglob("*") if p.is_file() and ".git" not in p.parts}
        require(after == before, contract, "preparing writes nothing in the project")
        stale = typing_prepare.prepare("chat-a", str(project), draft, 4, native=False)
        require(stale.get("reason") == "an older draft", contract, "a draft older than the latest one is not prepared")
        out = {"files": []}
        typing_prepare._read(project.resolve(), ["app.py"], "chat-a", 3, out)
        require(out.get("stopped") and not out["files"], contract, "work still running for an older draft stops before its next file")
        typing_prepare.stop("chat-a")
        require("chat-a" not in typing_prepare._generations, contract, "leaving the chat forgets its draft")
        # The warm interpreter: an idle one is kept, a busy one is left alone, an idled-out one may start again once.
        idle, busy = _Worker(project, False), _Worker(scratch, True)
        warm_sessions._workers[:] = [idle, busy]
        require(warm_sessions.keep_warm(project) == "kept" and idle.used > 0, contract, "typing keeps the project's idle warm session")
        require(warm_sessions.keep_warm(scratch) == "busy" and busy.used == 0.0, contract, "a working session is never touched")
        warm_sessions._workers[:] = []
        warm_sessions._primed[str(project.resolve()).casefold()] = True
        require(warm_sessions.keep_warm(project) == "not started" and str(project.resolve()).casefold() not in warm_sessions._primed, contract,
                "after the session idled out, typing may start it again (here none: no warm projects allowed)")
    finally:
        warm_sessions._workers[:] = workers
        warm_sessions._primed.clear()
        warm_sessions._primed.update(primed)
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    api = (REPO / "src/grant_agent/connected_sessions/api.py").read_text(encoding="utf-8")
    from .connected_sessions.api import OWNER_COMMANDS
    require("connected_session_prepare_command" in OWNER_COMMANDS and "folder = broker.session_cwd(session_id)" in api
            and "folder = str(backend.root)" in api and "prepare(session_id, folder, draft" in api and 'body.get("folder")' not in api,
            contract, "only the PC owner can ask, and the chat names its own project folder (a Native chat with none: the "
            "service root its turns run in); a folder from the client is never read")
    hook = (REPO / "web/src/neyvia/next/useTypingPrepare.js").read_text(encoding="utf-8")
    calls = sorted(set(re.findall(r'callNx\("([a-z_]+)"', hook)))
    require(calls == ["connected_session_prepare_command"] and "abort()" in hook, contract,
            f"the composer only asks this PC to get ready (never a model command) and aborts stale asks, got {calls}")
    composer = (REPO / "web/src/neyvia/next/NxComposer.jsx").read_text(encoding="utf-8")
    require("useTypingPrepare({ sessionId, draft, enabled: prepareOn &&" in composer and "Stop getting ready while I type" in composer, contract,
            "the composer's + menu turns it off")
    return {"named": done["named"], "read": done["files"], "stale": stale["reason"], "off": off["reason"]}


def _two_chats_procedure() -> dict:
    """A warm interpreter keeps the Codex connection of the last two chats; each is reused only by its own chat."""
    import os
    from . import warm_sessions
    contract = "chat.warm.two-chats"
    stopped = []

    class Connection:
        def __init__(self, command, config_args, cwd, policy):
            self.key, self.process, self.name = (command, tuple(config_args), str(cwd), policy), _Process(), config_args[0]
        def stop(self):
            stopped.append(self.name)

    saved = (warm_sessions.CodexConnection, warm_sessions._codex_key, warm_sessions._is_worker, list(warm_sessions._codex_idle),
             os.environ.get("NEYVIA_WARM_CHATS"))
    warm_sessions.CodexConnection, warm_sessions._codex_key = Connection, lambda *args: (args[0], tuple(args[1]), str(args[2]), args[3])
    warm_sessions._is_worker = True
    warm_sessions._codex_idle[:] = []
    os.environ.pop("NEYVIA_WARM_CHATS", None)
    get = lambda chat: warm_sessions.codex_connection("codex", [chat], "C:/p", "policy")
    try:
        a = get("chat-a"); warm_sessions.release_codex(a, reusable=True)
        b = get("chat-b"); warm_sessions.release_codex(b, reusable=True)
        require(get("chat-a") is a and not stopped, contract, "going back to the first chat after another one finds its warm connection")
        warm_sessions.release_codex(a, reusable=True)
        c = get("chat-c")
        require(stopped == ["chat-b"] and c is not b, contract, "a third chat stops the least recently used connection first")
        warm_sessions.release_codex(c, reusable=False)
        require(stopped == ["chat-b", "chat-c"], contract, "a turn that ended uncertain never keeps its connection")
        dead = get("chat-a")
        require(dead is a, contract, "the kept connection is still the chat's own")
        a.process = type("Gone", (), {"poll": lambda self: 1})()
        warm_sessions.release_codex(a, reusable=True)
        require(stopped[-1] == "chat-a" and get("chat-a") is not a, contract, "a connection whose process ended is never reused")
        os.environ["NEYVIA_WARM_CHATS"] = "1"
        warm_sessions._codex_idle[:] = []
        x = get("chat-x"); warm_sessions.release_codex(x, reusable=True)
        y = get("chat-y"); warm_sessions.release_codex(y, reusable=True)
        require(warm_sessions._codex_idle == [y] and "chat-x" in stopped, contract, "NEYVIA_WARM_CHATS=1 keeps one chat, as before")
    finally:
        warm_sessions.CodexConnection, warm_sessions._codex_key, warm_sessions._is_worker = saved[:3]
        warm_sessions._codex_idle[:] = saved[3]
        if saved[4] is None:
            os.environ.pop("NEYVIA_WARM_CHATS", None)
        else:
            os.environ["NEYVIA_WARM_CHATS"] = saved[4]
    return {"stopped": stopped}


def _sidebar_classify_procedure(scratch: Path) -> dict:
    """A listing classifies every chat from one read of the state: same decisions as one by one, constant reads."""
    import time
    from . import chat_checks
    from .connected_sessions.runs import RunStore
    contract = "chat.sidebar.classify-once"
    root = scratch / "sidebar-classify"
    (root / ".agent_control").mkdir(parents=True, exist_ok=True)
    (root / ".agent_control" / "main_chat.json").write_text(json.dumps({"sessionId": "main"}), encoding="utf-8")
    store = RunStore(root / "runs.sqlite3", "token", lambda run: False)
    since = "2026-11-01T00:00:00+00:00"
    runs = {"proof-new": ("run-proof-1", "2026-11-02T00:00:00+00:00"), "proof-old": ("run-proof-2", "2026-10-01T00:00:00+00:00"),
            "plain": ("run-1", "2026-11-02T00:00:00+00:00"), "main": ("run-proof-3", "2026-11-02T00:00:00+00:00")}
    with store.connect() as db:
        for order, (key, (run_id, started)) in enumerate(runs.items()):
            for offset, rid in ((0, run_id), (1, run_id + "-later")):
                db.execute("INSERT INTO connected_session_runs VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                           (rid, key, "neyvia", "f", "completed", 0, "", 0, order + offset, time.time(),
                            json.dumps({"runId": rid, "startedAt": started if not offset else "2026-11-03T00:00:00+00:00"})))
    reads = []

    class Bus:
        def __init__(self): self.state = {"checks:since": since, "sessions": {"saved": {"checkRequestId": "proof-x"}}}
        def get(self, key, default=None): reads.append(key); return json.loads(json.dumps(self.state.get(key, default)))
        def put(self, key, value): self.state[key] = value
        def update(self, key, patch): self.state[key] = {**self.state.get(key, {}), **patch}; return self.state[key]

    bus, broker = Bus(), type("Broker", (), {})()
    broker.root, broker.store = root, store
    rows = [{"id": "proof-new"}, {"id": "proof-old"}, {"id": "plain"}, {"id": "main"}, {"id": "saved"},
            {"id": "game", "cwd": "D:/NeyviaRuns/game-lane"}, {"id": "none"}, {"id": "harness", "origin": "neyvia-harness"}]
    saved_bus = chat_checks.bus_for
    chat_checks.bus_for = lambda _root: bus
    try:
        expected = {"proof-new", "saved", "harness"}
        require({k: store.first(k) for k in runs} == store.first_many(list(runs) + ["none"]), contract,
                "first_many finds each chat's first run, in the same order as first()")
        one_by_one = [chat_checks.classify(broker, dict(row)) for row in rows]
        per_row_reads = len(reads)
        bus.state["sessions"].pop("proof-new", None)
        reads.clear()
        facts = chat_checks.classify_facts(broker, rows)
        batch = [chat_checks.classify(broker, dict(row), facts) for row in rows]
        batch_reads = len(reads)
        require([r.get("origin") for r in batch] == [r.get("origin") for r in one_by_one], contract,
                "classifying a listing at once decides exactly as classifying each chat alone")
        require({r["id"] for r in batch if r.get("origin") == "neyvia-harness"} == expected, contract,
                "a new proof run is a check; an old one, a plain run, the main chat and a game lane are not")
        require(bus.state["sessions"].get("proof-new", {}).get("checkRequestId") == "run-proof-1", contract,
                "a newly found check is remembered by its first run, as before")
        reads.clear()
        many = [{"id": f"chat-{n}"} for n in range(200)]
        chat_checks.classify_facts(broker, many)
        # The listing reads twice; remembering a newly found check reads once more on its way to the write.
        require(len(reads) == 2 and batch_reads == 3 and per_row_reads >= 2 * len(rows), contract,
                "a listing reads the state a fixed number of times, however many chats it has")
    finally:
        chat_checks.bus_for = saved_bus
        store.close()
    from .neyvia_sidebar_projection import pinned_first
    import inspect
    from . import neyvia_sidebar_projection as projection
    listing = [{"id": f"new-{n}"} for n in range(30)] + [{"id": "old-pinned", "pinned": True}, {"id": "older-pinned", "pinned": True}]
    first_page = pinned_first(listing)[:20]
    require([r["id"] for r in first_page[:2]] == ["old-pinned", "older-pinned"] and [r["id"] for r in first_page[2:4]] == ["new-0", "new-1"],
            contract, "the sidebar's first page carries every pinned chat, however old, and keeps the order of the rest")
    require("selected = pinned_first(selected)" in inspect.getsource(projection.observe), contract,
            "the sidebar listing orders pinned chats first before it pages")
    return {"stateReadsOneByOne": per_row_reads, "stateReadsPerListing": batch_reads, "checks": sorted(expected),
            "firstPageLeads": [r["id"] for r in first_page[:3]]}


_REFUSAL_SCRIPT = r"""
globalThis.localStorage = { getItem: () => null, setItem() {}, removeItem() {} };
globalThis.window = globalThis;
globalThis.location = { search: "", origin: "http://127.0.0.1:1", href: "http://127.0.0.1:1/", protocol: "http:", host: "127.0.0.1:1", hostname: "127.0.0.1" };
let refuse = false;
const sent = [];
globalThis.fetch = async (url, init = {}) => {
  const body = init.body ? JSON.parse(init.body) : {};
  if (body.command === "connected_session_send_command") sent.push(body.payload.message);
  // A send first asks who controls the chat (device continuity, protocol 1); this PC owns it.
  const answer = body.command === "connected_network_chats_command" ? { status: 200, json: { ok: true, data: { continuityProtocol: 1, ownership: { epoch: 1 } } } }
    : body.command !== "connected_session_send_command" ? { status: 200, json: { ok: true, data: {} } }
    : refuse ? { status: 409, json: { ok: false, code: "memory_context_revoked", error: "Memory changed since this chat received it. Start a new chat to use fresh memory." } }
    : { status: 200, json: { ok: true, data: { runId: "run-1", sessionId: "chat-1", state: "completed" } } };
  return new Response(JSON.stringify(answer.json), { status: answer.status, headers: { "Content-Type": "application/json" } });
};
const store = await import(process.argv[1]);
await store.sendMessage("chat-1", "First message");
const before = store.getNx().runs["chat-1"];
refuse = true;
let error = null;
try { await store.sendMessage("chat-1", "Make the heading green"); } catch (failure) { error = { code: failure.code, message: failure.message, status: failure.status }; }
const after = store.getNx().runs["chat-1"];
const items = store.getNx().threads["chat-1"]?.items || [];
console.log(JSON.stringify({ error, before, after, sameRun: after === before, optimistic: items.filter(item => item.optimistic).length, sent }));
"""


def _memory_refusal_procedure() -> dict:
    """A chat whose memory was withdrawn refuses a message (409 memory_context_revoked): the refusal is shown with the
    words kept, the chat's run goes back to what it was (never a made-up 'Queued' that stays), nothing is sent again on
    its own, and a new chat with fresh memory starts only from an explicit button."""
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.send.memory-refusal-shown"
    store = REPO / "web/src/neyvia/next/nxStore.js"
    done = subprocess.run(["node", "--input-type=module", "-e", _REFUSAL_SCRIPT, store.as_uri()], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the chat store must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    require(seen["error"] and seen["error"]["code"] == "memory_context_revoked" and seen["error"]["status"] == 409
            and "new chat" in seen["error"]["message"], contract, "Send hears the refusal with its reason")
    # The restored run is the previous one; only its observation stamp (workObservedAt, nxLiveWorkModel) is renewed.
    same = {k: v for k, v in (seen["after"] or {}).items() if k != "workObservedAt"} == {k: v for k, v in (seen["before"] or {}).items() if k != "workObservedAt"}
    require(same and seen["after"]["state"] == "completed" and seen["optimistic"] == 0, contract,
            "after the refusal the chat shows its previous run again and no unsent message bubble, never a waiting 'Queued'")
    require(seen["sent"] == ["First message", "Make the heading green"], contract, "a refused message is never sent again on its own")
    composer = (REPO / "web/src/neyvia/next/NxComposer.jsx").read_text(encoding="utf-8")
    thread = (REPO / "web/src/neyvia/next/NxThread.jsx").read_text(encoding="utf-8")
    genui = (REPO / "web/src/neyvia/next/nxGenUi.js").read_text(encoding="utf-8")
    require('error.code === "memory_context_revoked"' in composer and composer.count("fresh: true") == 1
            and 'onClick={() => { setError(null); void submit({ raw: true, fresh: true }); }}>Send in a new chat</button>' in composer
            and "fresh ? options : { ...options, forkFrom: origin }" in composer, contract,
            "the refusal offers 'Send in a new chat' (this chat's folder, today's memory, not a branch of this history), only on a click")
    require("const back = draftAfterFailure(shown.current.draft, message);" in composer and "if (back !== shown.current.draft) setDraft(back);" in composer and 'result.code = failure?.code || "send_failed"' in composer,
            contract, "the refused words go back in the box and the refusal reaches whoever asked the composer to send")
    require('if (via && failure?.code !== "memory_context_revoked") throw failure;' in composer and "if (via) amplifier.reset();" in composer, contract,
            "a rewritten prompt the chat refuses for withdrawn memory shows the refusal and its fresh-chat button in the box, not in a card that already closed")
    require("event.detail.outcome = pending.current.offer(text);" in composer and "export function sendToChatAndWait(" in genui, contract,
            "a panel that sends through the chat's box can wait for how it ended instead of assuming it went")
    require('run?.state === "cancelled" && run.error' in thread, contract,
            "a turn stopped because memory changed while it ran says so in the chat")
    return {"refusal": seen["error"]["code"], "runAfter": seen["after"]["state"], "sentTimes": len(seen["sent"])}


_LIFECYCLE_SCRIPT = r"""
const { draftAfterFailure, draftAfterSuccess, pendingPanelSend } = await import(process.argv[1]);
const out = {};
const settled = async promise => Promise.race([promise, new Promise(resolve => setTimeout(() => resolve("never"), 200))]);
let p = pendingPanelSend(), outcome = p.offer("Make it green");
const taken = p.take("Make it green");
taken.report({ ok: true, code: "", message: "" });
out.sent = await settled(outcome);
p = pendingPanelSend(); outcome = p.offer("Make it green");
out.editedTake = p.take("Make it green please");
out.edited = await settled(outcome);
out.afterEdit = p.take("Make it green");
p = pendingPanelSend(); outcome = p.offer("Make it green");
p.cancel();
out.switched = await settled(outcome);
p = pendingPanelSend(); const first = p.offer("First"); const second = p.offer("Second");
out.replaced = await settled(first);
p.cancel(); out.secondOnClose = await settled(second);
p = pendingPanelSend(); p.hold("Suggested steer"); out.suggestion = p.take("Suggested steer");
// The composer's draft rules on a chat-scoped local store: A's message fails after the person switched to B.
const local = new Map([["draft.B", "hello B"]]);
const message = "Unsent words of A";
local.set("draft.A", null);  // the box emptied as A's message left
local.set("draft.A", draftAfterFailure(local.get("draft.A") || "", message) || null);
out.originAfterFailure = local.get("draft.A"); out.otherChat = local.get("draft.B");
local.set("draft.A", "typed in A after Send");
local.set("draft.A", draftAfterFailure(local.get("draft.A"), message) || null);
out.originMerged = local.get("draft.A");
out.failureTwice = draftAfterFailure(message, message);
out.successKeepsTyped = draftAfterSuccess("next ", message);
out.successClears = [draftAfterSuccess("", message), draftAfterSuccess(message + " ", message)];
console.log(JSON.stringify(out));
"""


def _send_lifecycle_procedure() -> dict:
    """A panel's message through the chat's box always settles (sent, changed first, chat switched or closed, replaced),
    and a failed message goes back to the chat it was written in, in front of what was typed there since, never into
    the chat on screen; a finished one keeps only what was typed after it."""
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.send.lifecycle-settles"
    rules = REPO / "web/src/neyvia/next/nxComposerDrafts.js"
    done = subprocess.run(["node", "--input-type=module", "-e", _LIFECYCLE_SCRIPT, rules.as_uri()], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the composer's draft rules must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout.strip().splitlines()[-1])
    require(seen["sent"] == {"ok": True, "code": "", "message": ""}, contract, "a panel's message that went is reported as sent")
    require(seen["editedTake"] is None and seen["edited"]["code"] == "edited" and seen["afterEdit"] is None, contract,
            "changed in the box before it went: not sent, the panel hears so, and the changed words are never sent for it")
    require(seen["switched"]["code"] == "cancelled" and seen["replaced"]["code"] == "replaced" and seen["secondOnClose"]["code"] == "cancelled",
            contract, "a chat switch, a closed composer or a newer panel message settles the waiting one; no panel waits forever")
    require(seen["suggestion"] == {"report": None}, contract, "a steer suggestion still sends what it put in the box")
    require(seen["originAfterFailure"] == "Unsent words of A" and seen["otherChat"] == "hello B", contract,
            "a message that fails after the person switched chats goes back into its own chat's box, never into the one on screen")
    require(seen["originMerged"] == "Unsent words of A\n\ntyped in A after Send" and seen["failureTwice"] == "Unsent words of A", contract,
            "the failed message goes in front of words typed there since, once")
    require(seen["successKeepsTyped"] == "next " and seen["successClears"] == [None, None], contract,
            "after a message went, its chat keeps only what was typed after it")
    composer = (REPO / "web/src/neyvia/next/NxComposer.jsx").read_text(encoding="utf-8")
    require("useEffect(() => () => pending.current.cancel(), [sessionId]);" in composer and "const taken = pending.current.take(draft);" in composer
            and "event.detail.outcome = pending.current.offer(text);" in composer and "pendingReport" not in composer, contract,
            "the composer settles a panel's message on a chat switch or close and on an edit before it went")
    require("local.set(`draft.${origin}`, draftAfterFailure(local.get(`draft.${origin}`, \"\"), message) || null);\r\n        return;" in composer
            or "local.set(`draft.${origin}`, draftAfterFailure(local.get(`draft.${origin}`, \"\"), message) || null);\n        return;" in composer,
            contract, "with another chat on screen a failure writes only the origin chat's saved box")
    return {"orderings": ["sent", "edited", "switched", "replaced", "closed", "suggestion"], "origin": seen["originAfterFailure"]}


def _history_fill_procedure() -> dict:
    """The sidebar's fill of a chat's earlier history never makes its row or the chat's own read wait for the fill,
    rebuilds moments a few times instead of once per 400 items, and ends with exactly the moments of one full read."""
    import math
    import threading
    import time
    from . import connected_story_store as store
    from .connected_run_view import _history
    contract = "chat.sidebar.history-fill-yields"
    total, sid = 5000, "neyvia:fill-proof"
    items = [{"seq": n, "id": f"i{n}", "kind": "user" if n % 2 else "assistant", "at": f"2026-11-01T{n // 3600:02d}:{n // 60 % 60:02d}:{n % 60:02d}Z",
              "data": {"text": f"Step {n} of the fixture chat"}} for n in range(1, total + 1)]
    held, entered, fill_reads = threading.Event(), threading.Event(), []

    class Broker:
        root = REPO
        def _host_check(self, session_id): return ("neyvia", session_id)
        def latest_run(self, session_id): return None
        def read(self, session_id, cursor=None, before_seq=None, limit=200, recent=False):
            rows = items if before_seq is None else [item for item in items if item["seq"] < before_seq]
            rows = rows[-limit:]
            if before_seq is not None and threading.current_thread().name.startswith("sidebar-history"):
                fill_reads.append(time.monotonic())
                if len(fill_reads) == 3:
                    entered.set()
                    held.wait(10)
            return {"items": [json.loads(json.dumps(row)) for row in rows], "has_earlier": bool(rows) and rows[0]["seq"] > 1,
                    "session": {"id": session_id}}

    broker, refreshed, rebuilt = Broker(), [], []
    saved_moments = store.moments
    store.moments = lambda part, *args, **kwargs: (rebuilt.append(len(part)), saved_moments(part, *args, **kwargs))[1]
    key = store._key(broker, REPO, sid)
    try:
        first = store.navigation_preview(broker, REPO, sid)
        require(len(first["items"]) == 200 and first["taskHistory"].get("recent") and not first["taskHistory"].get("incomplete")
                and first["taskHistory"]["lastAt"] == items[-1]["at"],
                contract, "a chat never read is read at once: its newest page, judged from its recent turns, not 'checking'")
        store.backfill_navigation(broker, REPO, sid, lambda: refreshed.append(time.monotonic()), fill=False)
        time.sleep(0.2)
        require(not fill_reads and key not in store._backfilling, contract,
                "the sidebar listing a chat registers its refresh without reading its earlier history")
        store.backfill_navigation(broker, REPO, sid, lambda: refreshed.append(time.monotonic()))
        require(entered.wait(10), contract, "the fill reads earlier history in the background")
        published = store._navigation[key]["page"]
        started = time.monotonic()
        during = store.navigation_preview(broker, REPO, sid)
        waited = time.monotonic() - started
        require(waited < 0.5 and during["storyRevision"] == published["storyRevision"] and during["items"] == published["items"]
                and during["taskHistory"].get("incomplete"), contract,
                "while a fill step holds the chat, its sidebar row answers at once with the real page already read, still incomplete")
        own, own_done = {}, threading.Event()
        def chat_read():
            own["items"] = len(_history(broker, sid, 1200)[0])
            own_done.set()
        threading.Thread(target=chat_read, daemon=True).start()
        time.sleep(0.05)
        reads_before = len(fill_reads)
        held.set()
        require(own_done.wait(10), contract, "the chat's own read finishes")
        behind = len(fill_reads) - reads_before
        require(behind <= 2, contract,
                "the chat's own read waits for at most the fill read already running, never for the rest of the step")
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline and (key in store._backfilling or not refreshed):
            time.sleep(0.02)
        final = store.navigation_page(broker, REPO, sid)
        whole = saved_moments(items, [])
        kept = store._navigation[key]["rows"]
        require(key not in store._backfilling and not final["taskHistory"].get("incomplete") and store._navigation[key]["count"] == total, contract,
                "the fill ends with the whole history held and the row no longer incomplete")
        require([(r["id"], r["text"]) for r in kept] == [(r["id"], r["text"]) for r in whole]
                and final["taskHistory"]["firstAt"] == whole[0].get("at"), contract,
                "the filled moments are exactly those of one full read: nothing lost, nothing made up")
        require(len(refreshed) >= 2, contract, "the row served during the step and the finished fill both refresh the sidebar")
        old_rebuilds = math.ceil((total - 200) / 400)
        fill_rebuilds = len(rebuilt) - 1
        require(fill_rebuilds <= math.ceil(math.log2(total / 200)) + 1 < old_rebuilds, contract,
                "earlier history is rebuilt a few times, doubling what is held each step, not once per 400 items")
    finally:
        held.set()
        store.moments = saved_moments
        with store._lock:
            for table in (store._navigation, store._task_histories, store._navigation_locks, getattr(store, "_refreshers", {})):
                table.pop(key, None)
    require(store._backfill_pool._max_workers == 1, contract, "one history worker: a filling history never crowds the open chat's read")

    class Denied(Broker):
        def read(self, session_id, cursor=None, before_seq=None, limit=200, recent=False):
            if before_seq is not None:
                raise PermissionError("fixture: earlier history is denied")
            return super().read(session_id, cursor, before_seq, limit, recent)

    denied, notes = Denied(), []
    bad = store._key(denied, REPO, sid)
    try:
        newest = store.navigation_preview(denied, REPO, sid)
        store.backfill_navigation(denied, REPO, sid, lambda: notes.append(1))
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and (bad in store._backfilling or not notes):
            time.sleep(0.02)
        after = store.navigation_preview(denied, REPO, sid)
        with store._lock:
            waiting = bad in store._retry_timers
        require(after["readPending"] and not after["readError"] and after["taskHistory"].get("incomplete")
                and after["taskHistory"]["lastAt"] == newest["taskHistory"]["lastAt"] and waiting and bad not in store._backfilling, contract,
                "a failed earlier-history read keeps the facts already read, says the history is still being checked and waits for its timed retry")
    finally:
        with store._lock:
            for table in (store._navigation, store._task_histories, store._navigation_locks, getattr(store, "_refreshers", {}),
                          store._read_failures, store._retry_timers):
                table.pop(bad, None)
            store._arm_retries_locked()
    class Marked(Broker):
        mark, reads = (time.time_ns(), 10), 0  # written to just now, so no copy of its row is kept on disk
        def _host_check(self, session_id): return ("claude-code", session_id)
        def _adapter(self, app):
            return type("Adapter", (), {"change_marker": staticmethod(lambda session_id: self.mark)})()
        def latest_run(self, session_id): return {"state": "waiting", "reads": self.reads}
        def read(self, *args, **kwargs):
            self.reads += 1
            return super().read(*args, **kwargs)

    marked, listed = Marked(), "external:claude-code:proof:unchanged"
    held_key = store._key(marked, REPO, listed)
    try:
        store.navigation_preview(marked, REPO, listed)
        store._navigation[held_key]["checked"] -= 60
        quiet = store.navigation_preview(marked, REPO, listed)
        require(marked.reads == 1 and quiet["run"] == {"state": "waiting", "reads": 1}, contract,
                "a listed chat whose files have not changed is not read again, and its row still follows the run")
        marked.mark = (time.time_ns(), 20)
        store.navigation_preview(marked, REPO, listed)
        require(marked.reads == 2, contract, "a chat that was written to is read again")
        store._navigation[held_key]["checked"] -= store.UNCHANGED_S
        from . import connected_run_view as view
        view._histories.pop(f"{id(marked)}:{listed}", None)
        store.navigation_preview(marked, REPO, listed)
        require(marked.reads == 3, contract, "an unchanged chat is still read again after a while")
    finally:
        with store._lock:
            for table in (store._navigation, store._task_histories, store._navigation_locks):
                table.pop(held_key, None)
    return {"items": total, "rowWaitS": round(waited, 3), "rebuilds": fill_rebuilds, "rebuildsAt400": old_rebuilds,
            "refreshes": len(refreshed), "chatReadWaitedForFillReads": behind}


def _motion_review_procedure(root: Path) -> dict:
    """Motion review (54) is a Neyvia tool for the app and the Claude Code plugin, records only this PC's pages, and its
    numbers come from the pictures and the page's frame clock: a planted 120 ms stall and a planted 40 ms input-to-picture
    delay come back exactly."""
    from PIL import Image
    from . import motion_review
    from .neyvia_workspace_tools import DEFINITIONS
    contract = "chat.motion.review-tool"
    names = {row[0] for row in DEFINITIONS}
    parity = json.loads((REPO / "plugins/neyvia/parity.json").read_text(encoding="utf-8"))["tools"]
    tools = ("motion.record", "motion.import", "motion.compare", "motion.receipt")
    require(all(name in names and "neyvia." + name in parity for name in tools), contract,
            "the four motion tools are in Neyvia's tool list and the Claude Code plugin's")
    try:
        motion_review.call(root, "motion.record", {"url": "https://example.com/"})
        refused = False
    except ValueError:
        refused = True
    require(refused, contract, "a page outside this PC is refused before any browser starts")
    folder = root / "motion-fixture"
    folder.mkdir(parents=True, exist_ok=True)
    shots = []
    for index, at in enumerate([0, 16, 32, 72, 88, 104]):   # the picture changes 40 ms after the input at 32 ms
        image = Image.new("RGB", (320, 200), (16, 20, 18))
        if index >= 3:
            image.paste((60, 200, 130), (20 + index * 10, 40, 80 + index * 10, 100))
        path = folder / f"{index}.png"
        image.save(path)
        shots.append({"t": 1000.0 + at, "file": str(path)})
    changes = motion_review.visible_changes(shots)
    clock = [1000.0 + 16.7 * n for n in range(6)] + [1100.0 + 120 + 16.7 * n for n in range(6)]
    summary = motion_review.window_summary(1000.0, 1400.0, clock, changes, [{"at": 1150.0, "ms": 120.0}], [],
                                           [{"type": "pointerdown", "at": 1032.0}])
    require([round(row["t"] - 1000) for row in changes] == [0, 72, 88, 104], contract,
            "unchanged pictures are not counted as visible changes")
    require(summary["fromInputMs"] == 40.0 and summary["input"] == "pointerdown", contract,
            "input to first changed picture is timed from the input's own timestamp")
    require(summary["frameClock"]["worstMs"] >= 120 and summary["frameClock"]["over50"] == 1 and summary["longTasks"][0]["ms"] == 120.0,
            contract, "a 120 ms stall shows as one frame over 50 ms and one long task")
    return {"tools": list(tools), "fromInputMs": summary["fromInputMs"], "worstFrameMs": summary["frameClock"]["worstMs"],
            "visibleChanges": len(changes)}


DEFECT_NAMES = ("dropped-keystroke", "stale-checklist", "context-footer", "raw-json-blob", "exit-not-reported",
                "latest-step-unavailable", "commandtext-not-defined", "feel-timing")


def _continuation_procedure() -> dict:
    """Execute the production projection over recovery, real user content and failure rows."""
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    script = r"""
import assert from 'node:assert/strict';
const {continuationItems, visibleUserText} = await import(process.argv[1]);
const row=(id,kind,text,extra={})=>({id,kind,data:{text,...extra}});
const original=[row('n1','notice','Continuing this chat.'),row('n2','notice',''),
 row('c1','user','Continue the existing task from the progress already saved in this conversation.'),
 row('c2','notice','Continued after temporary model capacity.'),
 row('u','user','Continue with chapter two.'),row('c3','notice','Continued after temporary model capacity.'),
 row('e','notice','Continuing this chat.',{level:'error'}),row('w','notice','',{level:'warning'}),
 row('t','tool','Reading the next file'),row('a','user','',{attachments:[{name:'notes.txt'}]}),
 row('h1','notice','',{helper:'Other chats',report:'One task finished'}),
 row('h2','notice','',{helper:'Other chats',report:'One task finished'}),
 row('h3','notice','',{helper:'Other chats',report:'Another task finished'}),
 row('s','user','This session is being continued from a previous conversation that ran out of context. Summary'),
 row('r','notice','Continued after a temporary connection problem.')];
const frozen=JSON.stringify(original), result=continuationItems(original);
assert.deepEqual(result.map(r=>r.id),['c1','u','c3','e','w','t','a','h1','h3','s','r']);
assert.equal(result[0].kind,'notice'); assert.match(result[0].data.text,/model was busy/);
assert.equal(result[1],original[4]); assert.match(result.at(-2).data.text,/summary/);
assert.match(result.at(-1).data.text,/connection dropped/);
assert.equal(JSON.stringify(original),frozen);
const update='<side-sessions-event>Release notes finished</side-sessions-event>';
const updates=continuationItems([row('x1','user',update),row('x2','user',update)]);
assert.equal(updates.length,1); assert.equal(updates[0].data.report,'Release notes finished');
assert.equal(continuationItems([row('attachment','notice','',{attachments:[{name:'notes.txt'}]})]).length,1);
assert.equal(continuationItems([row('user-file','user',update,{attachments:[{name:'notes.txt'}]})])[0].kind,'user');
assert.equal(continuationItems([row('h','notice','',{helper:'Other chats',report:'Same'}),row('e','notice','',{helper:'Other chats',report:'Same',level:'error'})]).length,2);
assert.equal(visibleUserText('<neyvia-continuity>internal context</neyvia-continuity>\nMy actual request'),'My actual request');
assert.equal(visibleUserText('<neyvia-said>\nStanding words from the person\n</neyvia-said>\n\nPlan Sunday lunch'),'Plan Sunday lunch');
console.log(JSON.stringify({rows:original.length,shown:result.length,repeatedRecovery:1,failurePreserved:true}));
"""
    done = subprocess.run(["node", "--input-type=module", "-e", script,
                           (REPO / "web/src/neyvia/next/nxChatPresentation.js").as_uri()], cwd=REPO,
                          capture_output=True, text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, "chat.continuation.quiet-reasons", done.stderr[-800:])
    return json.loads(done.stdout)


def _worker_starts_procedure(root: Path) -> dict:
    """A warm worker started from the service's own environment imports itself and takes a turn (6 Nov: it did not)."""
    import os
    from . import warm_sessions
    contract = "chat.warm.worker-starts"
    # The service puts its source on sys.path, never in PYTHONPATH: start the worker the way prewarm does.
    env = {key: value for key, value in os.environ.items() if key != "PYTHONPATH" and not key.startswith("NEYVIA_")}
    project = root / "warm-worker-project"
    project.mkdir(parents=True, exist_ok=True)
    worker = warm_sessions.Worker(project, env)
    try:
        worker.process.stdin.write(json.dumps({"args": ["--version"], "env": {}}) + "\n")
        worker.process.stdin.flush()
        rows, deadline = [], time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                source, line = worker.messages.get(timeout=.5)
            except Exception:
                require(worker.process.poll() is None, contract, "the warm worker exited before it took a turn")
                continue
            if source == "stdout" and line:
                rows.append(json.loads(line))
                if rows[-1].get("type") == "done":
                    break
            elif source == "stderr" and line:
                rows.append({"type": "stderr", "text": line})
        done = rows[-1] if rows else {}
        require(done.get("type") == "done" and done.get("code") == 0, contract,
                f"a worker started without PYTHONPATH ran its first job, got {rows[-3:]}")
    finally:
        require(worker.stop(), contract, "the proof's worker stopped")
    return {"jobs": 1, "exitCode": done.get("code"), "workerPythonPathHadSource": True}


EXCERPT_MODEL = REPO / "web/src/neyvia/next/nxSummarySignals.js"
# Seen 8 Dec on Home: "Earlier update: neyvia-ui {"title": "Brief", "report": …". The sidebar's progress sentence cut
# a reply at 1200 characters, mid-card, so the card's closing fence was gone and its JSON became the excerpt.
_CARD = {"title": "Brief", "report": "brief", "id": "b1", "dismissible": True,
         "ui": [{"type": "context", "why": "Pick the palette before the trailer is filmed."},
                {"type": "text", "text": "The trailer cut is ready to review.", "tone": "strong"}]}
_CUT = '```neyvia-ui\n{"title": "Brief", "report": "brief", "ui": [{"type": "recap", "lead": "Shipped both fixes"}, {"type": "te'
EXCERPT_CASES = {
    "closed": "Done the cut.\n\n```neyvia-ui\n" + json.dumps(_CARD) + "\n```\nNext I film.",
    "cut": _CUT,
    "cut_in_title": '```neyvia-ui\n{"title": "Bri',
    "code_closed": "Ran it:\n```py\nprint(1)\n```\nok",
    "code_cut": "Ran it:\n```py\nprint(1)",
    "plain": "Nothing fenced here.",
}
_EXCERPT_SCRIPT = r"""
const [signals, overview, activity, cases] = [await import(process.argv[1]), await import(process.argv[2]), await import(process.argv[3]), JSON.parse(process.argv[4])];
const out = { words: {}, sentence: {}, tools: {} };
for (const [name, text] of Object.entries(cases)) { out.words[name] = signals.cardWords(text); out.sentence[name] = overview.progressSentence(text); }
out.tools.mod = activity.activityLabel({ category: "mcp", name: "mcp__neyvia__tools_call", title: "mcp__neyvia__tools_call", input: { tool: "neyvia.memory.search", arguments: {} }, status: "ok" });
out.tools.native = activity.activityLabel({ category: "other", name: "neyvia.tools.invoke", title: "neyvia.tools.invoke", input: JSON.stringify({ tool: "neyvia.image.model3d" }), status: "ok" });
out.tools.unnamed = activity.activityLabel({ category: "mcp", name: "neyvia.tools.invoke", title: "neyvia.tools.invoke", status: "ok" });
console.log(JSON.stringify(out));
"""


def _excerpt_card_words_procedure() -> dict:
    """Every excerpt reads a card as its words (Python and JS twins agree), and a wrapper tool row names its tool."""
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    from .summary_signals import card_words, latest_summary
    from .neyvia_notify import plain
    from .connected_story_account import excerpt
    contract = "chat.excerpt.card-words"
    python = {name: card_words(text) for name, text in EXCERPT_CASES.items()}
    require(python["closed"].split("\n")[0] == "Done the cut." and "Brief: The trailer cut is ready to review." in python["closed"]
            and python["closed"].endswith("Next I film.") and "{" not in python["closed"], contract,
            "a closed card reads as its title and strong line, with the words around it kept")
    require(python["cut"] == "Brief: Shipped both fixes" and python["cut_in_title"] == "", contract,
            "a card cut mid-JSON reads as the complete fields before the cut, or as nothing; never as JSON")
    require(python["code_closed"] == EXCERPT_CASES["code_closed"] and python["code_cut"] == "Ran it:"
            and python["plain"] == EXCERPT_CASES["plain"], contract,
            "other closed code blocks stay for the caller, a code block cut off by a limit is dropped, plain text is unchanged")
    long_reply = "x" * 1100 + "\n\n" + EXCERPT_CASES["closed"]  # the card straddles the 1200-character cut
    progress, _ = latest_summary([{"kind": "assistant", "id": "a1", "at": "2026-12-08T10:00:00Z", "data": {"text": long_reply}}])
    for name, shown in {"sidebar progress": progress["text"], "bell and morning brief": plain(EXCERPT_CASES["cut"]),
                        "story bar": excerpt(EXCERPT_CASES["cut"])}.items():
        require("neyvia-ui" not in shown and '{"' not in shown, contract, f"the {name} excerpt shows a card's raw markup: {shown[:120]!r}")
    done = subprocess.run(["node", "--input-type=module", "-e", _EXCERPT_SCRIPT, EXCERPT_MODEL.as_uri(), OVERVIEW_MODEL.as_uri(),
                           ACTIVITY_MODEL.as_uri(), json.dumps(EXCERPT_CASES)], cwd=REPO, capture_output=True, text=True,
                          encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, contract, "the excerpt models must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    require(seen["words"] == python, contract, "web cardWords and Python card_words must read every case the same way")
    require(seen["sentence"]["cut"] == "Brief: Shipped both fixes" and seen["sentence"]["cut_in_title"] == "", contract,
            "Home and sidebar sentences never show neyvia-ui or card JSON")
    require(seen["tools"]["mod"] == "Searched its memory" and seen["tools"]["native"] == "Used image model3d"
            and seen["tools"]["unnamed"] == "Used a tool", contract,
            "a tools.invoke / tools_call row names the tool it ran, and says Used a tool only when none was recorded")
    return {"python": python, "node": seen}


def self_check(scratch=None) -> dict:
    cases = [{"id": "chat.continuation", "contracts": ["chat.continuation.quiet-reasons"], "ok": True, "observed": _continuation_procedure()}]
    with tempfile.TemporaryDirectory(prefix="chat-feel-") as folder:
        root = Path(scratch or folder)
        root.mkdir(parents=True, exist_ok=True)
        cases.append({"id": "chat.plan-gateway", "contracts": ["chat.plan.gateway-call"], "ok": True, "observed": _plan_gateway_procedure()})
        cases.append({"id": "chat.command-facts", "contracts": ["chat.command.receipt-facts"], "ok": True, "observed": _receipt_facts_procedure(root)})
        cases.append({"id": "chat.plan-row", "contracts": ["chat.plan.readable-row"], "ok": True, "observed": _readable_row_procedure()})
        cases.append({"id": "chat.stop-gate-row", "contracts": ["chat.stop-gate.sent-back-row"], "ok": True, "observed": _stop_gate_row_procedure(root)})
        cases.append({"id": "chat.cua-guard", "contracts": ["chat.cua.guard-counts"], "ok": True, "observed": _guard_line_procedure()})
        cases.append({"id": "chat.calm-voice", "contracts": ["chat.voice.no-internal-labels"], "ok": True, "observed": _calm_voice_procedure()})
        cases.append({"id": "chat.typing-prepare", "contracts": ["chat.typing.prepare-safe"], "ok": True, "observed": _typing_prepare_procedure(root)})
        cases.append({"id": "chat.warm-two-chats", "contracts": ["chat.warm.two-chats"], "ok": True, "observed": _two_chats_procedure()})
        cases.append({"id": "chat.warm-worker-starts", "contracts": ["chat.warm.worker-starts"], "ok": True, "observed": _worker_starts_procedure(root)})
        cases.append({"id": "chat.sidebar-classify", "contracts": ["chat.sidebar.classify-once"], "ok": True, "observed": _sidebar_classify_procedure(root)})
        cases.append({"id": "chat.access-ask", "contracts": ["chat.access.ask-only-for-files"], "ok": True, "observed": _access_ask_procedure()})
        cases.append({"id": "chat.sidebar-render", "contracts": ["chat.sidebar.render-scales"], "ok": True, "observed": _sidebar_render_procedure()})
        cases.append({"id": "chat.history-fill", "contracts": ["chat.sidebar.history-fill-yields"], "ok": True, "observed": _history_fill_procedure()})
        cases.append({"id": "chat.memory-refusal", "contracts": ["chat.send.memory-refusal-shown"], "ok": True, "observed": _memory_refusal_procedure()})
        cases.append({"id": "chat.send-lifecycle", "contracts": ["chat.send.lifecycle-settles"], "ok": True, "observed": _send_lifecycle_procedure()})
        cases.append({"id": "chat.motion-review", "contracts": ["chat.motion.review-tool"], "ok": True, "observed": _motion_review_procedure(root)})
        cases.append({"id": "chat.excerpt-card-words", "contracts": ["chat.excerpt.card-words"], "ok": True, "observed": _excerpt_card_words_procedure()})
        cases.append({"id": "chat.defects", "contracts": ["chat.fix." + name for name in DEFECT_NAMES], "ok": True, "observed": _defects_procedure()})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "fixture tool calls, a temporary turn stream, a temporary git project, a temporary run store and the thread activity model under node; no chat, model or service; one real warm interpreter, started hidden and stopped, that runs only --version"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
