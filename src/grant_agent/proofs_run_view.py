"""Run-view contracts: the chat screen's view of a run (connected_run_view + nxRunViewModel.js).

A fixture broker serves a Codex chat with sub-agent threads (one delegating further, one only mentioned as a
sibling), real PNG files on disk, a local server on a proof port, and LAYA calls next to look-alikes. The real
build(), media route and JS model run against it; nothing live is read.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import os
import socket
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

CONTRACTS = ("chat.run.roster", "chat.run.assets", "chat.run.preview", "chat.run.laya", "chat.run.board", "chat.run.live", "chat.run.frame-version", "chat.run.lifecycle", "chat.run.freshness", "chat.run.laya-truth", "chat.run.now-tip", "chat.run.http-output", "chat.run.attribution", "chat.run.coverage", "chat.run.rendered")
REPO = Path(__file__).resolve().parents[2]
MODEL = REPO / "web" / "src" / "neyvia" / "next" / "nxRunViewModel.js"
PARENT = "external:codex:dev:parent-thread"
CREATED = "2026-10-19T10:00:00Z"


def require(value, contract, message):
    if not value:
        raise ValueError(f"{contract}: {message}")


def _stamp(minute: int) -> str:
    return f"2026-10-19T10:{minute:02d}:00Z"


def _tool(seq, minute, **data):
    return {"id": f"item-{seq}", "seq": seq, "kind": "tool", "at": _stamp(minute), "data": {"status": "ok", **data}}


def _say(seq, minute, text):
    return {"id": f"item-{seq}", "seq": seq, "kind": "assistant", "at": _stamp(minute), "data": {"text": text}}


def _activity(seq, minute, thread, path, activity):
    return _tool(seq, minute, name="sub_agent", category="agent", input=path, agentActivity=activity, agentThreadIds=[thread])


def _png(path: Path, size=(640, 480), color=(40, 160, 90)) -> Path:
    from PIL import Image
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", size, color).save(path)
    return path


def _write_receipt(path):
    return {"path": str(path), "sha256": hashlib.sha256(Path(path).read_bytes()).hexdigest()}


class _Adapter:
    def read_media(self, session_id, media_id):
        raise FileNotFoundError(media_id)


class FixtureBroker:
    """The parts of ConnectedBroker the run view and media route use: read, _host_check, _adapter, root."""

    def __init__(self, root: Path, pages: dict[str, list[dict]], sessions: dict[str, dict], run_state: str = "running"):
        self.root, self.pages, self.sessions, self.run_state = root, pages, sessions, run_state
        self.reads: list[tuple[str, int | None]] = []
        self.published = []

    def _publish(self, event):
        self.published.append(event)
        return event

    def read(self, session_id, cursor=None, before_seq=None, limit=200, *, recent=False):
        self.reads.append((session_id, before_seq))
        items = sorted(self.pages.get(session_id, []), key=lambda row: row["seq"])
        if before_seq is not None:
            items = [row for row in items if row["seq"] < before_seq]
        page = items[-limit:]
        session = self.sessions.get(session_id, {})
        run = {"state": self.run_state} if session_id == PARENT else None
        return {"items": page, "has_earlier": len(items) > len(page), "session": session, "run": run}

    def _host_check(self, session_id):
        return session_id.split(":")[1], "dev"

    def _adapter(self, app, **_):
        return _Adapter()


def fixture(scratch: Path, port: int):
    from .connected_sessions.codex_items import media_token
    import psutil
    execution = {"pid": os.getpid(), "createdAt": psutil.Process().create_time()}
    cwd = scratch / "game"
    art = _png(cwd / "art" / "hero.png")
    palette = _png(cwd / "art" / "palette" / "swatch.png", (64, 64), (200, 40, 40))
    shot = _png(cwd / "frames" / "frame-002.png", (320, 200))
    _png(cwd / "frames" / "frame-001.png", (320, 200))
    old = _png(cwd / "reference" / "old-sheet.png", (128, 128))
    created = calendar.timegm(time.strptime(CREATED, "%Y-%m-%dT%H:%M:%SZ"))
    os.utime(old, (created - 3600, created - 3600))  # there before the chat: shown, but never the live preview
    for index, path in enumerate([art, palette, shot, cwd / "frames" / "frame-001.png"]):
        os.utime(path, (created + 60 * (index + 1), created + 60 * (index + 1)))
    os.utime(shot, (created + 600, created + 600))
    (cwd / "notes.txt").write_text("not an image", encoding="utf-8")
    thread = lambda name: f"external:codex:dev:{name}"
    # The parent: 205 items so the first sub-agent sits on an older page.
    filler = [_tool(seq, 1, name="shell", category="command", command="echo step", output="step") for seq in range(3, 205)]
    parent = [
        _activity(1, 1, "t-old", "/root/early_scout", "started"),
        _activity(2, 1, "t-old", "/root/early_scout", "completed"),
        *filler,
        _activity(205, 2, "t-art", "/root/art_tonight", "started"),
        _activity(206, 2, "t-map", "/root/data_map", "started"),
        _activity(207, 3, "t-art", "/root/art_tonight", "interacted"),
        _activity(208, 4, "t-art", "/root/art_tonight", "completed"),
        _activity(209, 4, "t-art", "/root/art_tonight", "interrupted"),  # closed after it finished: still done
        _activity(210, 5, "t-map", "/root/data_map", "interrupted"),  # stopped mid-way
        _tool(211, 6, name="shell", category="command", command=f"python serve_game.py --out-dir {shot.parent}", status="running", execution=execution,
              output=f"Saved {shot}\nServer at http://127.0.0.1:{port}/play and http://127.0.0.1:47/gone"),
        _tool(212, 6, name="shell", category="command", command="Get-ChildItem reference", output=str(old)),
        _tool(213, 7, name="shell", category="command", command="cat notes.txt", output=str(cwd / "notes.txt")),
        _tool(214, 7, name="shell", category="command", command="git diff -- src/grant_agent/laya_service.py", output="diff"),
        _tool(216, 9, name="write_file", input={"file_path": str(shot)}, output="saved", outputReceipt=_write_receipt(shot)),
        _tool(215, 8, name="mcp__neyvia__call", category="mcp", input={"tool": "neyvia.tools.search", "args": {"query": "laya.glance"}}),
    ]
    art_items = [
        _tool(1, 2, name="write_file", category="file", input={"file_path": str(art)}, output=f"Wrote {art}", outputReceipt=_write_receipt(art)),
        _activity(2, 3, "t-palette", "/root/art_tonight/palette", "started"),
        _activity(3, 3, "t-map", "/root/data_map", "interacted"),  # a sibling's message: not its child
        _tool(4, 3, name="mcp__neyvia__call", category="mcp", input={"tool": "neyvia.laya.glance", "args": {"window": "game"}}, status="running"),
        _tool(5, 3, name="apply_patch", category="file", title="Edited systems/outfits/laya-image-checks.json"),
        _activity(6, 4, "t-palette", "/root/art_tonight/palette", "completed"),
        _say(7, 4, "Hero sprite saved to art/hero.png."),
    ]
    palette_items = [_tool(1, 3, name="write_file", category="file", input={"file_path": "art/palette/swatch.png"}, output="saved", outputReceipt=_write_receipt(palette)), _say(2, 3, "Palette done.")]
    map_items = [_tool(1, 2, name="shell", category="command", command="python map.py", status="running")]
    sessions = {PARENT: {"app": "codex", "cwd": str(cwd), "created_at": CREATED, "status": "working"},
                thread("t-art"): {"status": "idle"}, thread("t-palette"): {"status": "idle"}, thread("t-map"): {"status": "idle"},
                thread("t-old"): {"status": "idle"}}
    pages = {PARENT: parent, thread("t-art"): art_items, thread("t-palette"): palette_items, thread("t-map"): map_items,
             thread("t-old"): [_say(1, 1, "Scouted the boot route.")]}
    return {"cwd": cwd, "art": art, "palette": palette, "shot": shot, "old": old, "media_token": media_token, "pages": pages, "sessions": sessions}


def _listener():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from .proof_ports import proof_port
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200 if self.path == "/play" else 404)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><body>Run output</body></html>")
        def log_message(self, *args):
            pass
    class Server(ThreadingHTTPServer):
        def close(self):
            self.shutdown()
            self.server_close()
    server = Server(("127.0.0.1", proof_port(48509)), Handler)
    Thread(target=server.serve_forever, daemon=True).start()
    return server, server.server_port


def _model() -> dict:
    import subprocess
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["node", "--input-type=module", "-e", _MODEL_SCRIPT, MODEL.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    require(done.returncode == 0, "chat.run.roster", "nxRunViewModel.js must load under node: " + done.stderr[-400:])
    return json.loads(done.stdout)


_MODEL_SCRIPT = r"""
const m = await import(process.argv[1]);
const view = { agents: [
  { id: "thread:a", title: "Art tonight", app: "codex", status: "done", sawStart: true, startedAt: "2026-10-19T10:02:00Z", endedAt: "2026-10-19T10:04:00Z", toolCount: 4, childId: "external:codex:dev:a", readable: true },
  { id: "thread:a>thread:p", title: "Palette", app: "codex", status: "running", parentAgent: "thread:a", sawStart: true, startedAt: "2026-10-19T10:03:00Z" },
  { id: "thread:old", title: "Early scout", app: "codex", status: "done", sawStart: false, startedAt: "2026-10-19T10:01:00Z", toolCount: 0 },
  { id: "thread:same", title: "Same moment", app: "codex", status: "done", sawStart: true, startedAt: "2026-10-19T10:05:00Z", endedAt: "2026-10-19T10:05:00Z" },
  { id: "tool:t1", title: "Explore", app: "claude-code", toolId: "toolu_1", status: "interrupted", sawStart: true, startedAt: "2026-10-19T10:06:00Z", readable: true },
], counts: { total: 5, running: 1, done: 3, interrupted: 1 },
  previews: [{ kind: "image", target: "D:/new.png" }, { kind: "url", target: "http://127.0.0.1:5173/" }],
  laya: { steps: [{ itemId: "x", at: "2026-10-19T10:03:00Z", how: "neyvia" }], count: 1, lastAt: "2026-10-19T10:03:00Z", active: false }, readAt: Date.parse("2026-10-19T10:04:00Z") / 1000, working: true };
const laya = {
  tool: { name: "laya_glance" }, mcp: { name: "mcp__neyvia__call", category: "mcp", input: { tool: "neyvia.laya.glance" } },
  native: { name: "neyvia", category: "mcp", input: { tool: "laya.native.capabilities" } },
  quoted: { category: "command", command: 'echo "from grant_agent.laya_host import status"' },
  echoed: { category: "command", command: 'Write-Output "python -m grant_agent.laya_cli look"', status: "error" },
  program: { category: "command", command: "pwsh -Command \"python -m grant_agent.laya_cli look\"" },
  search: { name: "mcp__neyvia__call", category: "mcp", input: { tool: "neyvia.tools.search", args: { query: "laya.glance" } } },
  file: { name: "apply_patch", category: "file", title: "Edited systems/outfits/laya-image-checks.json" },
  diff: { category: "command", command: "git diff -- src/grant_agent/laya_service.py" },
  words: { name: "neyvia", category: "mcp", input: { tool: "neyvia.agents.send", args: { text: "check the LAYA proof" } } },
};
const now = Date.parse("2026-10-19T10:04:00Z");
console.log(JSON.stringify({
  cards: view.agents.map(m.cardRow),
  order: m.rosterRows(view).map(row => row.id),
  words: m.rosterWords(view).map(part => part.text),
  follow: m.previewShown(view, null), pinned: m.previewShown(view, "http://127.0.0.1:5173/"), gone: m.previewShown(view, "D:/deleted.png"),
  laya: Object.fromEntries(Object.entries(laya).map(([key, data]) => [key, m.layaUse(data)])),
  stateRecent: m.layaState(view, [], now), stateRunning: m.layaState({ ...view, working: false }, [{ kind: "tool", at: "2026-10-19T09:00:00Z", data: { ...laya.mcp, status: "running" } }], now),
  stateOld: m.layaState(view, [], now + 3600_000), ago: [m.ago("2026-10-19T10:03:30Z", now), m.ago("2026-10-15T10:04:00Z", now)],
  board: board(m, now), truth: truth(m, now),
}));

function truth(m, now) {
  const failed = { id: "failed", kind: "tool", at: new Date(now - 60000).toISOString(), data: { name: "laya_glance", status: "error" } };
  const old = { status: "running", lastAction: "cat old.txt", lastActionAt: new Date(now - 3600000).toISOString(), lastActionRunning: false };
  const state = { status: "error", lastSuccessAt: now - 1000, view: { readAt: now / 1000, working: true, laya: { active: true }, agents: [{ id: "a", status: "running" }], counts: { running: 1 } } };
  const freshness = m.observationState(state, now);
  const stale = m.observedView(state.view, freshness.stale);
  return { failed: m.layaState({ readAt: now / 1000, working: true }, [failed], now),
    recent: m.layaState({ readAt: now / 1000, working: true }, [{ ...failed, data: { ...failed.data, status: "ok" } }], now),
    nonvisual: m.layaState({ readAt: now / 1000 }, [{ ...failed, data: { name: "laya_status", status: "running" } }], now),
    old: m.progressOf(old), unknown: m.progressOf({ ...old, status: "unknown" }),
    missingTime: m.progressOf({ status: "running", lastAction: "cat old.txt", lastActionRunning: true }),
    freshness, expired: m.observationState({ ...state, status: "ready", lastSuccessAt: now - 16000 }, now),
    staleLaya: m.layaState(stale, [failed], now), staleLive: m.liveNow(stale, [{ ...failed, data: { category: "command", status: "running" } }], now),
    source: m.assetSource({ agent: "a", provenance: "discovered", folder: "D:/frames" }, {}),
    terminalUnknown: m.liveNow({ working: false }, [{ id: "u", kind: "tool", data: { category: "command", status: "unknown" } }], now).terminal };
}

function board(m, now) {
  const rows = [
    { id: "a", status: "running" }, { id: "b", status: "done" }, { id: "c", status: "error" }, { id: "d", status: "running" },
    { id: "e", status: "interrupted" }, { id: "f", status: "unknown" }, { id: "g", status: "done" },
  ];
  const lanes = options => m.boardLanes(rows, options).map(lane => [lane.key, lane.rows.map(row => row.id)]);
  const moved = m.moveCard(rows, [], "d", "a");
  const wrapped = "pwsh.exe -Command 'Get-Content D:\\game\\notes.md'";
  const reports = { status: "running", lastAction: wrapped, lastActiveAt: "2026-10-19T10:03:50Z", lastActionAt: "2026-10-19T10:03:50Z", lastActionRunning: true,
    progress: { kind: "reports", points: [{ text: "Found the slots.", at: "2026-10-19T10:01:00Z" }, { text: "Mapped the save.", at: "2026-10-19T10:02:00Z" }] } };
  const plan = { status: "running", progress: { kind: "plan", points: [{ text: "Read", status: "completed" }, { text: "Patch", status: "in_progress", active: "Patching the loader" }, { text: "Prove", status: "pending" }] } };
  const finished = { ...reports, status: "done" };
  const items = [
    { id: "c1", kind: "tool", at: "2026-10-19T10:00:00Z", data: { category: "command", command: "python build.py", status: "ok", output: "built", exitCode: 0 } },
    { id: "c2", kind: "tool", at: "2026-10-19T10:03:00Z", data: { category: "command", command: "bash -lc 'python -u serve_game.py'", status: "running", output: "frame 1\nframe 2" } },
    { id: "s1", kind: "tool", at: "2026-10-19T10:03:00Z", data: { category: "agent", agentActivity: "started", status: "ok" } },
  ];
  const liveView = { working: true,
    agents: [{ id: "x", title: "Art tonight", nickname: "Hooke", app: "codex", status: "running", lastActionRunning: true, lastAction: "Edited D:/game/hero.lua", lastActiveAt: "2026-10-19T10:03:00Z" },
      { id: "y", title: "Done one", app: "codex", status: "done" }],
    previews: [{ kind: "image", target: "D:/fresh.png", modified: now / 1000 - 60 }, { kind: "image", target: "D:/stale.png", modified: now / 1000 - 3600 },
      { kind: "url", target: "http://127.0.0.1:5173/", confirmed: true }] };
  const live = m.liveNow(liveView, items, now);
  const idle = m.liveNow({ working: false, agents: [], previews: [{ kind: "image", target: "D:/stale.png", modified: now / 1000 - 3600 }] }, [items[0]], now);
  const range = m.mapRange([reports], now);
  return {
    lanes: lanes(), saved: lanes({ order: ["g", "b"] }), hidden: lanes({ hidden: ["b", "a"] }), moved,
    nudged: m.nudgeCard(rows, moved, "d", 1), removable: rows.map(row => [row.id, m.removable(row)]),
    words: [wrapped, "bash -lc 'rg -n \"slot\" src'", "Edited D:/game/systems/hero.lua", "python tools/shot.py --frames 2;"].map(m.actionWords),
    headline: m.headline("**Saved** the hero to `art/hero.png`. Next the palette."), intent: [m.intentWords("I'll map the slots first."), m.intentWords("Mapped the slots.")],
    reports: m.progressOf(reports), plan: m.progressOf(plan), finished: m.progressOf(finished),
    range, place: m.mapPlace(Date.parse("2026-10-19T10:02:30Z"), range),
    live: { pick: live.pick, terminal: live.terminal, servers: live.servers.map(row => row.target), fresh: live.fresh.map(row => row.target), crew: live.crew, working: live.working },
    idle: { pick: idle.pick, live: idle.terminal?.live, fresh: idle.fresh.length, working: idle.working },
  };
}
"""

LAYA_CASES = {
    "tool": ({"name": "laya_glance"}, "tool"),
    "mcp": ({"name": "mcp__neyvia__call", "category": "mcp", "input": {"tool": "neyvia.laya.glance"}}, "neyvia"),
    "native": ({"name": "neyvia", "category": "mcp", "input": {"tool": "laya.native.capabilities"}}, "neyvia"),
    "program": ({"category": "command", "command": "pwsh -Command \"python -m grant_agent.laya_cli look\""}, None),
    "quoted": ({"category": "command", "command": 'echo "from grant_agent.laya_host import status"'}, None),
    "echoed": ({"category": "command", "command": 'Write-Output "python -m grant_agent.laya_cli look"', "status": "error"}, None),
    "search": ({"name": "mcp__neyvia__call", "category": "mcp", "input": {"tool": "neyvia.tools.search", "args": {"query": "laya.glance"}}}, None),
    "file": ({"name": "apply_patch", "category": "file", "title": "Edited systems/outfits/laya-image-checks.json"}, None),
    "diff": ({"category": "command", "command": "git diff -- src/grant_agent/laya_service.py"}, None),
    "words": ({"name": "neyvia", "category": "mcp", "input": {"tool": "neyvia.agents.send", "args": {"text": "check the LAYA proof"}}}, None),
}


def _roster_procedure(view: dict, seen: dict) -> dict:
    from .connected_run_view import roster
    contract = "chat.run.roster"
    rows = {row["title"]: row for row in view["agents"]}
    require(set(rows) == {"Early scout", "Art tonight", "Data map", "Palette"}, contract, f"every sub-agent once, the first one from an older page too: {sorted(rows)}")
    require(rows["Art tonight"]["status"] == "done" and rows["Data map"]["status"] == "interrupted" and rows["Early scout"]["status"] == "done",
            contract, "closing a finished agent keeps it done; stopping one mid-way reads stopped")
    require(rows["Palette"]["parentAgent"] == "thread:t-art" and not rows["Data map"].get("parentAgent"), contract,
            "an agent's own sub-agent nests under it; a sibling it messaged does not")
    require(rows["Art tonight"]["lastOutput"].startswith("Hero sprite saved") and rows["Art tonight"]["toolCount"] == 3
            and rows["Art tonight"]["childId"] == "external:codex:dev:t-art" and rows["Art tonight"]["readable"], contract,
            f"last output, tool count and its own transcript come from the agent's thread: {rows['Art tonight']}")
    require(view["counts"] == {"running": 0, "done": 3, "interrupted": 1, "error": 0, "unknown": 0, "idle": 0, "blocked": 0, "total": 4}, contract, f"counts: {view['counts']}")
    # Other harnesses: a Claude Code Agent call (its sidechain) and a Neyvia / OpenCode spawn tool.
    claude = roster([{"id": "toolu_9", "kind": "tool", "at": _stamp(1), "data": {"name": "Agent", "category": "agent", "status": "ok",
                      "agent": {"description": "Explore the save format", "status": "ok", "toolCount": 7, "subagentType": "Explore"},
                      "output": "Found the slot layout.\nagentId: a1b2c3d4"}}], parent_id="external:claude-code:dev:cc", app="claude-code")
    require(len(claude) == 1 and claude[0]["title"] == "Explore the save format" and claude[0]["status"] == "done" and claude[0]["toolCount"] == 7
            and claude[0]["readable"] and claude[0]["agentId"] == "a1b2c3d4" and claude[0]["harness"] == "Claude Code", contract, f"Claude Code agent row: {claude}")
    neyvia = roster([{"id": "n1", "kind": "tool", "at": _stamp(1), "data": {"name": "neyvia.agents.spawn_agent", "category": "agent", "status": "running",
                      "input": {"name": "Pixel judge", "prompt": "Judge the frames"}}},
                     {"id": "n2", "kind": "tool", "at": _stamp(1), "data": {"name": "task", "category": "agent", "status": "ok", "input": {"description": "Write notes", "prompt": "x"}}},
                     {"id": "n3", "kind": "tool", "at": _stamp(1), "data": {"name": "ask_user", "category": "agent", "status": "ok"}}],
                    parent_id="external:opencode:dev:oc", app="opencode")
    require([row["title"] for row in neyvia] == ["Pixel judge", "Write notes"] and neyvia[0]["status"] == "running" and neyvia[0]["harness"] == "OpenCode",
            contract, f"spawn tools of any harness are agents, a question to the person is not: {[row['title'] for row in neyvia]}")
    cards = {card["title"]: card for card in seen["cards"]}
    require(cards["Explore"]["id"] == "toolu_1" and cards["Art tonight"]["id"] == "thread:a" and cards["Art tonight"]["status"] == "ok", contract,
            "a Claude Code sidechain card reads by its Agent call; done shows as finished")
    require(cards["Early scout"]["startedAt"] is None and cards["Same moment"]["startedAt"] is None and cards["Art tonight"]["startedAt"],
            contract, "no clock without a start on record or when start and end are one moment")
    require(cards["Early scout"]["toolCount"] is None and cards["Art tonight"]["toolCount"] == 4, contract, "zero tool calls read as unknown, not 0")
    require(seen["order"] == ["thread:a", "thread:a>thread:p", "thread:old", "thread:same", "tool:t1"] and cards["Palette"]["depth"] == 1,
            contract, f"nested rows sit under their parent: {seen['order']}")
    require(seen["words"] == ["5 observed agents", "1 working", "3 done", "1 stopped"], contract, f"summary words: {seen['words']}")
    return {"agents": {title: row["status"] for title, row in rows.items()}, "counts": view["counts"], "otherHarnesses": ["claude-code", "opencode"]}


def _assets_procedure(view: dict, broker: FixtureBroker, fx: dict, root: Path) -> dict:
    from . import connected_run_view as rv
    from .connected_sessions.broker import ConnectedBroker, ConnectedError
    contract = "chat.run.assets"
    by_name = {asset["name"]: asset for asset in view["assets"]}
    require({"hero.png", "swatch.png", "frame-002.png", "frame-001.png", "old-sheet.png"} <= set(by_name) and "notes.txt" not in by_name,
            contract, f"images named by the chat, by sub-agents (relative paths too) and the newest in a named folder; never other files: {sorted(by_name)}")
    require(by_name["hero.png"]["agent"] == "thread:t-art" and by_name["swatch.png"]["agent"] == "thread:t-art>thread:t-palette", contract,
            f"each image says which agent made it, a nested agent's too: {by_name['hero.png']['agent']} {by_name['swatch.png']['agent']}")
    require(by_name["frame-002.png"]["agent"] is None and by_name["frame-002.png"]["itemId"] == "item-216", contract, "the chat's own image keeps the step that named it")
    hero = by_name["hero.png"]
    require(hero["mediaRef"] != fx["media_token"](str(fx["art"])) and hero["thumbRef"], contract, "images are granted with a thumbnail")
    full = ConnectedBroker.media(broker, PARENT, hero["mediaRef"])
    require(full[1] == "image/png" and full[0] == fx["art"].read_bytes(), contract, "the chat media route serves the full image")
    thumb = ConnectedBroker.media(broker, PARENT, hero["thumbRef"])
    from io import BytesIO
    from PIL import Image
    with Image.open(BytesIO(thumb[0])) as image:
        edge = max(image.size)
    require(thumb[1] == "image/webp" and edge <= rv.THUMB_EDGE, contract, f"thumbnails are small WebP: {thumb[1]} {edge}")
    for session, ref in [(PARENT, "0" * 64), ("external:codex:dev:other-chat", hero["mediaRef"])]:
        try:
            ConnectedBroker.media(broker, session, ref)
            refused = False
        except ConnectedError as error:
            refused = error.status == 404
        require(refused, contract, f"a token the chat never showed, or another chat's, is refused: {session}")
    # A service restart: no grants and no cached view in memory.
    with rv._granted_lock:
        rv._granted.pop(PARENT, None)
    with rv._cache_lock:
        for key in [key for key in rv._cache if PARENT in key]:
            rv._cache.pop(key, None)
    again = ConnectedBroker.media(broker, PARENT, hero["mediaRef"])
    require(again[0] == full[0], contract, "after a service restart the route rebuilds the chat's grants once and serves the image")
    return {"images": len(view["assets"]), "subAgentImages": sorted(name for name, row in by_name.items() if row["agent"]), "thumbBytes": len(thumb[0])}


def _preview_procedure(view: dict, seen: dict, port: int) -> dict:
    contract = "chat.run.preview"
    previews = view["previews"]
    targets = [row["target"] for row in previews]
    require(view["preview"] and view["preview"]["target"].endswith("frame-002.png"), contract, f"the newest output the run made leads: {view['preview']}")
    require(not any(target.endswith("old-sheet.png") for target in targets), contract, "an image older than the chat is never the live preview")
    require(any(row["target"] == f"http://127.0.0.1:{port}/play" and row.get("confirmed") for row in previews) and not any(row["target"] == "http://127.0.0.1:47/gone" and row.get("confirmed") for row in previews), contract,
            f"a local server shows only while it answers: {targets}")
    require(seen["follow"]["following"] and seen["follow"]["row"]["target"] == "D:/new.png", contract, "unpinned, the pane follows the newest")
    require(not seen["pinned"]["following"] and seen["pinned"]["row"]["target"] == "http://127.0.0.1:5173/", contract, "a pinned output stays")
    require(seen["gone"]["following"] and seen["gone"]["row"]["target"] == "D:/new.png", contract, "a pinned output that is gone falls back to following")
    return {"previews": [row["kind"] for row in previews], "lead": Path(view["preview"]["target"]).name}


def _laya_procedure(view: dict, seen: dict) -> dict:
    from .connected_run_view import laya_steps
    contract = "chat.run.laya"
    python = {key: (laya_steps([{"kind": "tool", "id": key, "data": data}]) or [{"how": None}])[0]["how"] for key, (data, _) in LAYA_CASES.items()}
    expected = {key: want for key, (_, want) in LAYA_CASES.items()}
    require(python == expected, contract, f"Python: real LAYA calls count, look-alikes do not: {python}")
    require(seen["laya"] == expected, contract, f"the screen's own check agrees with the PC's: {seen['laya']}")
    steps = view["laya"]["steps"]
    require(view["laya"]["count"] == 1 and steps[0]["agent"] == "thread:t-art" and steps[0]["what"] == "LAYA · glance" and not steps[0]["running"],
            contract, f"a sub-agent's LAYA call shows in the chat's LAYA list, in plain words: {view['laya']}")
    require(not view["laya"]["active"], contract, "a terminal child cannot keep an old running LAYA operation active")
    require(not seen["stateRecent"]["active"] and seen["stateRunning"]["active"] and not seen["stateOld"]["active"], contract,
            "LAYA reads as active while a step runs or was just used in a working chat, and calms down after")
    require(seen["ago"] == ["30s ago", "4 days ago"], contract, f"step times read in plain words: {seen['ago']}")
    return {"cases": python, "listed": [step["what"] for step in steps]}


def _rollout(home: Path, thread_id: str) -> Path:
    """A Codex sub-agent rollout: its meta line, the lead's history it was forked with, then its own first words."""
    path = home / "sessions" / "2026" / "10" / "19" / f"rollout-2026-10-19T10-02-00-{thread_id}.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    say = lambda text: {"type": "response_item", "payload": {"type": "message", "role": "assistant", "content": [{"type": "output_text", "text": text}]}}
    lines = [{"type": "session_meta", "payload": {"id": thread_id, "agent_nickname": "Hooke", "agent_role": "worker", "agent_path": "/root/art_tonight"}},
             say("Lead history the agent was forked with; never its own words."),
             {"type": "event_msg", "payload": {"type": "agent_message", "recipient": "/root/data_map"}},
             {"type": "event_msg", "payload": {"type": "thread_settings_applied"}},
             say("I'll paint the hero sprite first, then hand the palette on.\n\nMore detail.")]
    path.write_text("\n".join(json.dumps(line) for line in lines) + "\n", encoding="utf-8")
    return path


def _ms(stamp: str) -> int:
    return calendar.timegm(time.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ")) * 1000


def _board_procedure(view: dict, seen: dict) -> dict:
    from .connected_run_view import codex_profile, progress_points
    contract = "chat.run.board"
    board = seen["board"]
    require(board["lanes"] == [["running", ["a", "d"]], ["attention", ["c", "e"]], ["unknown", ["f"]], ["done", ["b", "g"]]], contract,
            f"cards sit in three lanes (working or not heard from yet / needs a look / finished) in start order: {board['lanes']}")
    require(board["saved"][3] == ["done", ["g", "b"]], contract, f"a saved order wins inside a lane: {board['saved']}")
    require(board["hidden"][3] == ["done", ["g"]] and "a" in board["hidden"][0][1], contract, "a removed card leaves; a working one cannot be removed")
    require(board["moved"][:2] == ["d", "a"] and board["nudged"].index("d") > board["nudged"].index("a"), contract,
            f"a dropped card lands where it was dropped; the keyboard nudges it within its lane: {board['moved']} {board['nudged']}")
    require(dict(board["removable"]) == {"a": False, "b": True, "c": True, "d": False, "e": True, "f": True, "g": True}, contract,
            "only cards that are not working are removable")
    require(board["words"] == ["Reading notes.md", "Searching for \u201cslot\u201d", "Edited hero.lua", "Running shot.py"], contract,
            f"steps read in plain words, through a shell wrapper: {board['words']}")
    require(board["headline"] == {"head": "Saved the hero to art/hero.png.", "rest": "Next the palette."}, contract, f"headline in plain words: {board['headline']}")
    require(board["intent"] == ["I'll map the slots first.", ""], contract, f"'Set out to' shows only words that state an intent: {board['intent']}")
    reports, plan, finished = board["reports"], board["plan"], board["finished"]
    require(reports["kind"] == "reports" and reports["done"] == 2 and [p["state"] for p in reports["points"]] == ["done", "done"]
            and reports["tip"]["state"] == "current" and reports["tip"]["text"] == "Reading notes.md", contract,
            f"a working agent's points are its real reports, its live step the tip: {reports}")
    require(finished["tip"] is None and finished["done"] == 2, contract, "a finished agent has no live tip")
    require(plan["kind"] == "plan" and [p["state"] for p in plan["points"]] == ["done", "current", "next"] and plan["points"][1]["text"] == "Patching the loader"
            and plan["done"] == 1, contract, f"an agent with a plan shows its steps, the active one in its own words: {plan}")
    require(abs(board["place"] - 0.5) < 0.01, contract, f"the map's time axis runs from the first real point to now: {board['range']} {board['place']}")
    items = [{"kind": "assistant", "at": _stamp(minute), "data": {"text": f"**Step {minute}** done. More words."}} for minute in range(12)]
    points = progress_points(items, None)
    require(points["kind"] == "reports" and len(points["points"]) == 8 and points["points"][-1] == {"text": "Step 11 done.", "at": _stamp(11), "status": "completed"},
            contract, f"the PC sends the last 8 reports' first sentences with their times: {points['points'][-1]}")
    planned = progress_points(items, {"items": [{"text": "Read", "status": "completed"}, {"text": " ", "status": "pending"},
                                                {"text": "Patch", "status": "in_progress", "active": "Patching"}]})
    require(planned["kind"] == "plan" and [p["text"] for p in planned["points"]] == ["Read", "Patch"], contract, "an agent's own plan wins over its reports")
    profile = codex_profile("t-art")
    require(profile.get("nickname") == "Hooke" and str(profile.get("opening") or "").startswith("I'll paint the hero sprite")
            and "Lead history" not in str(profile.get("opening")), contract,
            f"a Codex agent's nickname and first own words come from its rollout, never the history it was forked with: {profile}")
    art = {row["title"]: row for row in view["agents"]}["Art tonight"]
    require(art.get("nickname") == "Hooke" and str(art.get("opening") or "").startswith("I'll paint") and (art.get("progress") or {}).get("kind") == "reports"
            and art.get("lastActiveAt") == _stamp(4), contract,
            f"the run view row carries nickname, opening, progress and the agent's own last activity: {[art.get(k) for k in ('nickname', 'lastActiveAt', 'progress')]}")
    return {"lanes": board["lanes"], "words": board["words"], "reports": reports["done"], "plan": [p["state"] for p in plan["points"]], "nickname": art.get("nickname")}


def _live_procedure(seen: dict) -> dict:
    contract = "chat.run.live"
    live, idle = seen["board"]["live"], seen["board"]["idle"]
    terminal = live["terminal"] or {}
    require(terminal.get("id") == "c2" and terminal.get("live") and terminal.get("output") == "frame 1\nframe 2" and terminal.get("words") == "Running serve_game.py",
            contract, f"live output follows the command running now, its streamed output and plain words: {terminal}")
    require(live["servers"] == ["http://127.0.0.1:5173/"] and live["pick"] == "server", contract, f"a local server that answers shows first: {live['pick']}")
    require(live["fresh"] == ["D:/fresh.png"], contract, f"only frames written in the last few minutes count; an hour-old PNG is not live output: {live['fresh']}")
    require(live["crew"] == [{"id": "x", "name": "Hooke", "title": "Art tonight", "step": "Edited hero.lua", "at": _ms("2026-10-19T10:03:00Z")}] and live["working"],
            contract, f"each working agent's current step shows; finished ones do not: {live['crew']}")
    require(idle["pick"] == "terminal" and idle["live"] is False and idle["fresh"] == 0 and not idle["working"], contract,
            f"with nothing running, the last command's output stays, marked finished, and no stale image leads: {idle}")
    return {"pick": live["pick"], "terminal": terminal.get("words"), "fresh": live["fresh"], "crew": [agent["name"] for agent in live["crew"]]}


def _truth_procedures(root, fx, port, seen):
    from . import connected_run_view as rv
    from .connected_sessions.broker import ConnectedBroker
    observed = {}
    def check(contract, value, message):
        require(value, contract, message)
        observed.setdefault(contract, []).append(message)
    c = "chat.run.frame-version"
    path = _png(fx["cwd"] / "frames" / "same.png", color=(255, 0, 0))
    first = rv._grant(PARENT, str(path), root)
    old = ConnectedBroker.media(FixtureBroker(root, {}, {}), PARENT, first)[0]
    stat = path.stat()
    _png(path, color=(0, 0, 255))
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))  # even same mtime: content defines the version
    second = rv._grant(PARENT, str(path), root)
    new = ConnectedBroker.media(FixtureBroker(root, {}, {}), PARENT, second)[0]
    check(c, first != second and old != new and new == path.read_bytes(), "same-path replacement changes token and retrieved bytes, even at identical mtime")
    check(c, rv.granted_media(None, root, PARENT, first)[0] == old, "old grant remains bound to old bytes; cannot serve the replacement")
    observed[c].append({"oldRef": first, "newRef": second})
    c = "chat.run.lifecycle"
    sid = lambda x: f"external:codex:dev:{x}"
    rows = [_activity(1, 1, "idle", "/root/idle", "started"), _activity(2, 1, "unseen", "/root/unseen", "unknown"),
            _activity(3, 1, "failed", "/root/failed", "failed"), _activity(4, 1, "stopped", "/root/stopped", "interrupted")]
    broker = FixtureBroker(root, {PARENT: rows, sid("idle"): [_say(1, 2, "Still investigating.")], sid("unseen"): [_say(1, 2, "Progress only.")]},
                           {PARENT: {"app": "codex"}, sid("idle"): {"status": "idle"}}, run_state="completed")
    value = rv.build(broker, root, PARENT)
    states = {row["threadId"]: row["status"] for row in value["agents"]}
    check(c, states == {"idle": "idle", "unseen": "unknown", "failed": "error", "stopped": "interrupted"} and value["counts"]["done"] == 0,
          "idle child and progress text under inactive parent never imply finished; failed and stopped survive")
    check(c, all(row.get("observation", {}).get("source") for row in value["agents"]), "last lifecycle/session observation carries its source")
    c = "chat.run.freshness"
    truth = seen["truth"]
    check(c, truth["freshness"]["stale"] and truth["expired"]["stale"], "failure after success and elapsed observation both mark cached view stale")
    check(c, not truth["staleLaya"]["active"] and not truth["staleLive"]["working"] and not truth["staleLive"]["terminal"]["live"],
          "cached working/LAYA/terminal claims lose live activity after failure")
    c = "chat.run.laya-truth"
    negatives = [{"category": "command", "command": 'echo "from grant_agent.laya_host import status"'},
                 {"category": "command", "command": 'Write-Output "python -m grant_agent.laya_cli look"', "status": "error"},
                 {"name": "mcp__neyvia__call", "category": "mcp", "input": {"tool": "neyvia.tools.search", "args": {"query": "neyvia.laya.look"}}}]
    check(c, not rv.laya_steps([{"kind": "tool", "data": data} for data in negatives]), "quoted imports/programs and search arguments are not LAYA dispatch receipts")
    steps = rv.laya_steps([_tool(1, 1, name="laya_glance", status="error"), _tool(2, 2, name="laya_status", status="running"), _tool(3, 3, name="laya_glance", status="ok")])
    check(c, [step["outcome"] for step in steps] == ["failed", "attempted", "succeeded"] and not steps[1]["visual"], "failed, attempted, succeeded and nonvisual operations stay distinct")
    check(c, not truth["failed"]["active"] and not truth["recent"]["active"] and not truth["nonvisual"]["active"] and truth["failed"]["failed"] == 1,
          "failed/recent/nonvisual dispatch cannot say looking, even with a working parent")
    c = "chat.run.now-tip"
    check(c, truth["old"]["tip"] is None and truth["unknown"]["tip"] is None and truth["missingTime"]["tip"] is None,
          "completed old command, unknown child and missing timestamp never acquire a now tip")
    check(c, truth["old"]["points"][0]["at"] == _ms("2026-10-19T09:04:00Z") and truth["old"]["points"][0]["state"] == "observed",
          "last completed action remains plotted at its actual timestamp")
    c = "chat.run.http-output"
    url = f"http://127.0.0.1:{port}/play"
    from .proof_ports import proof_port
    raw = socket.socket()
    if os.name != "nt":  # the group before this one may just have used it
        raw.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    raw.bind(("127.0.0.1", proof_port(48499))); raw.listen(1)
    try:
        urls = [{"url": url, "at": _stamp(1)}, {"url": url + "/missing", "launch": {"itemId": "launch"}},
                {"url": f"http://127.0.0.1:{raw.getsockname()[1]}/play", "launch": {"itemId": "launch"}}]
        negative = rv._previews([], urls)
    finally:
        raw.close()
    check(c, len(negative) == 3 and not any(row["confirmed"] for row in negative), "unrelated mentioned HTTP page, wrong path and TCP-only listener stay unconfirmed links")
    check(c, rv._previews([], [{"url": url, "launch": {"itemId": "launch", "command": "python serve_game.py", "status": "running", "pid": os.getpid(), "createdAt": __import__("psutil").Process().create_time()}}])[0]["confirmed"],
          "exact-path HTTP page plus run launch process owning the port establishes a preview")
    check(c, not rv._previews([], [{"url": url, "launch": {"itemId": "launch", "pid": os.getpid(), "createdAt": 0}}])[0]["confirmed"], "stale process identity cannot bind an unrelated listener")
    c = "chat.run.attribution"
    folder = fx["cwd"] / "foreign"
    foreign = _png(folder / "pauls.png")
    os.utime(foreign, None)
    assets, _ = rv.collect_assets([_tool(1, 1, name="shell", category="command", command=f"Get-ChildItem {folder}", output=str(foreign))], root=root, cwd=str(fx["cwd"]), agent="a", since=0)
    check(c, assets and not any(row["made"] for row in assets), "recent folder discovery and touched file never establish authorship")
    assets, _ = rv.collect_assets([_tool(1, 1, name="write_file", input={"file_path": str(foreign)}, outputReceipt=_write_receipt(foreign))], root=root, cwd=str(fx["cwd"]), agent="a", since=0)
    check(c, assets[0]["made"] and assets[0]["provenance"] == "written", "successful typed write with matching output path establishes written provenance")
    old_receipt = _write_receipt(foreign)
    _png(foreign, color=(1, 2, 3))
    assets, _ = rv.collect_assets([_tool(1, 1, name="write_file", input={"file_path": str(foreign)}, outputReceipt=old_receipt)], root=root, cwd=str(fx["cwd"]), agent="a", since=0)
    check(c, not assets[0]["made"], "a later file replacement cannot inherit an earlier writer's receipt")
    assets, _ = rv.collect_assets([_tool(1, 1, name="write_file", input={"file_path": str(foreign)})], root=root, cwd=str(fx["cwd"]), agent="a", since=0)
    check(c, not assets[0]["made"], "a write-path assertion without a matching byte receipt leaves creator unknown")
    check(c, truth["source"].startswith("Found in"), "folder discovery label names the folder, not a creator")
    c = "chat.run.coverage"
    parent = [_activity(1, 1, "long-child", "/root/long_child", "started")] + [_say(n, 2, "history") for n in range(2, 1502)]
    child = [_activity(1, 1, "deep1", "/root/long_child/deep1", "started")] + [_say(n, 2, "child history") for n in range(2, 402)]
    pages = {PARENT: parent, sid("long-child"): child, sid("deep1"): [_activity(1, 1, "deep2", "/root/long_child/deep1/deep2", "started")],
             sid("deep2"): [_activity(1, 1, "deep3", "/root/long_child/deep1/deep2/deep3", "started")], sid("deep3"): [_say(1, 1, "Deep observation") ]}
    broker = FixtureBroker(root, pages, {PARENT: {"app": "codex"}})
    first_view = rv.build(broker, root, PARENT)
    check(c, not first_view["coverage"]["complete"] and first_view["coverage"]["parent"]["beforeSeq"] is not None,
          "more than 1200 parent items returns partial coverage and an earlier cursor")
    views = [first_view]
    for _ in range(5): views.append(rv.build(broker, root, PARENT))
    last = views[-1]
    check(c, last["coverage"]["complete"] and len(last["agents"]) == 4 and last["coverage"]["parent"]["observedItems"] == 1501,
          "paged accumulation recovers old spawn and three nested levels without dropping roster membership")
    check(c, any(any(row.get("coverage", {}).get("beforeSeq") for row in view["agents"]) for view in views) and last["agents"][0]["coverage"]["observedItems"] == 401,
          "more than 120 child items exposes a cursor and accumulates the full child history")
    images = [_png(fx["cwd"] / "many" / f"img-{n}.png", (8, 8)) for n in range(82)]
    page = [_tool(n + 1, 1, name="write_file", input={"file_path": str(path)}, outputReceipt=_write_receipt(path)) for n, path in enumerate(images)]
    capped = rv.build(FixtureBroker(root, {PARENT: page}, {PARENT: {"app": "codex", "cwd": str(fx["cwd"])}}), root, PARENT)
    check(c, capped["coverage"]["assets"]["truncated"] and capped["coverage"]["assets"]["observed"] == 82 and len(capped["assets"]) == 80,
          "image cap exposes shown versus observed coverage")
    return [{"id": key.removeprefix("chat."), "contracts": [key], "ok": True, "observed": value} for key, value in observed.items()]


def _rendered_procedure(root, port):
    """Mounted production components, real backend projections/media, intercepted HTTP and IPC only."""
    import base64
    import subprocess
    from . import connected_run_view as rv
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "chat.run.rendered"
    shots = Path(tempfile.gettempdir()) / "neyvia-proof-shots/run-view"
    shots.mkdir(parents=True, exist_ok=True)
    cwd = root / "rendered"
    frame = _png(cwd / "frame.png", (640, 400), (240, 20, 20))
    now = time.time()
    stamp = lambda seconds: __import__("datetime").datetime.fromtimestamp(now + seconds, __import__("datetime").timezone.utc).isoformat()
    parent = [
        {**_activity(1, 1, "thinking", "/root/thinking", "started"), "at": stamp(-3600)},
        {**_activity(2, 1, "idle-ui", "/root/idle_ui", "started"), "at": stamp(-120)},
        {**_activity(3, 1, "bad-ui", "/root/bad_ui", "failed"), "at": stamp(-60)},
        {**_activity(4, 1, "unknown-ui", "/root/unknown_ui", "unknown"), "at": stamp(-60)},
        {**_tool(5, 1, name="write_file", input={"file_path": str(frame)}, outputReceipt=_write_receipt(frame)), "at": stamp(-10)},
        {**_tool(6, 1, name="laya_glance", status="running"), "at": stamp(-2)},
        {**_say(7, 1, f"A mentioned address http://127.0.0.1:{port}/play"), "at": stamp(-1)},
    ]
    child = lambda name: f"external:codex:dev:{name}"
    pages = {PARENT: parent, child("thinking"): [{**_tool(1, 1, name="shell", category="command", command="cat old.txt"), "at": stamp(-3600)}],
             child("idle-ui"): [_say(1, 1, "Still investigating; no completion reported.")], child("unknown-ui"): [_say(1, 1, "A progress message only.")]}
    sessions = {PARENT: {"id": PARENT, "app": "codex", "category": "connected", "title": "Run-view truth contract", "cwd": str(cwd), "status": "working"},
                child("thinking"): {"status": "working"}, child("idle-ui"): {"status": "idle"}}
    broker = FixtureBroker(root, pages, sessions)
    os.utime(frame, (now - 10, now - 10))
    first = rv.build(broker, root, PARENT)
    _png(frame, (640, 400), (20, 20, 240))
    os.utime(frame, (now - 5, now - 5))
    parent[4]["data"]["outputReceipt"] = _write_receipt(frame)
    second = rv.build(broker, root, PARENT)
    with rv._granted_lock:
        media = {ref: {"data": base64.b64encode(Path(path).read_bytes()).decode(), "mime": rv.MEDIA_TYPES[Path(path).suffix]} for ref, path in rv._granted[PARENT].items()}
    payload = {"first": first, "second": second, "media": media, "session": sessions[PARENT], "items": parent, "shots": str(shots)}
    env = {**os.environ, "FLUXIO_WEB_BACKEND_URL": "http://127.0.0.1:9"}  # nothing answers there: the page gets its data here
    flags = hidden_windows_subprocess_kwargs()
    log = (shots / "vite.log").open("w", encoding="utf-8")
    vite = subprocess.Popen(["node", str(REPO / "node_modules/vite/bin/vite.js"), "--configLoader", "runner", "--host", "127.0.0.1", "--port", "1451", "--strictPort"],
                            cwd=REPO / "web", env=env, stdout=log, stderr=subprocess.STDOUT, **flags)
    try:
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            if vite.poll() is not None:
                raise ValueError("owned Vite failed: " + (shots / "vite.log").read_text(encoding="utf-8")[-2000:])
            try:
                import urllib.request
                with urllib.request.urlopen("http://127.0.0.1:1451/@vite/client", timeout=1): break
            except Exception:
                time.sleep(0.25)
        result = subprocess.run(["node", "--input-type=module", "-e", _BROWSER_SCRIPT], input=json.dumps(payload), cwd=REPO, env=env,
                                capture_output=True, text=True, encoding="utf-8", timeout=180, **flags)
        (shots / "browser-stdout.json").write_text(result.stdout, encoding="utf-8")
        (shots / "browser-stderr.log").write_text(result.stderr, encoding="utf-8")
        require(result.returncode == 0, contract, result.stderr[-3000:])
        return json.loads(result.stdout)
    finally:
        # Only this exact child PID is ours. No service or port-based termination.
        vite.terminate()
        vite.wait(timeout=15)
        log.close()


_BROWSER_SCRIPT = r"""
import { chromium } from 'playwright';
import fs from 'node:fs/promises';
import path from 'node:path';
let raw=''; for await (const chunk of process.stdin) raw+=chunk;
const fx=JSON.parse(raw), sid=fx.session.id;
const browser=await chromium.launch({ headless:true, executablePath:process.env.NEYVIA_RUNVIEW_BROWSER || undefined });
const errors=[], checks=[], screenshots=[];
const check=(value,message)=>{ if(!value) throw new Error(message); checks.push(message); };
let stage=0, failure=false;
const entry=await (await fetch('http://127.0.0.1:1451/src/neyvia/next/lab/main.jsx')).text();
const reactURL=entry.match(/["']([^"']*deps\/react\.js[^"']*)["']/)?.[1];
const domURL=entry.match(/["']([^"']*deps\/react-dom_client\.js[^"']*)["']/)?.[1];
if(!reactURL || !domURL) throw new Error('Cannot resolve Vite React imports: '+entry.slice(0,1500));
const html=`<!doctype html><html><head><meta charset="utf-8"><style>
html,body,#root{margin:0;height:100%;}*{box-sizing:border-box}body{background:#102019;color:#eef3ef;font-family:Segoe UI,sans-serif}button{font:inherit;color:inherit;background:none;border:0;cursor:pointer}p{margin:8px 16px}.proof-layout{width:100vw;height:100vh;display:grid;grid-template-columns:minmax(0,1fr) 460px;gap:18px}.proof-layout>div{min-height:0;min-width:0}
</style></head><body><div id="root" class="nx nx-root" data-nx-theme="dark"></div><script type="module">
import RefreshRuntime from '/@react-refresh';RefreshRuntime.injectIntoGlobalHook(window);window.$RefreshReg$=()=>{};window.$RefreshSig$=()=>type=>type;window.__vite_plugin_react_preamble_installed__=true;
const React=(await import('${reactURL}')).default;
const domModule=await import('${domURL}');const createRoot=domModule.createRoot || domModule.default.createRoot;
import '/src/neyvia/next/nxTokens.css';import '/src/neyvia/next/nxThemes.css';import '/src/neyvia/next/nxShell.css';import '/src/neyvia/next/nxBubbles.css';
const {NxRunDeck}=await import('/src/neyvia/next/NxRunDeck.jsx');const {NxLivePreview}=await import('/src/neyvia/next/NxLivePreview.jsx');
import {openThread} from '/src/neyvia/next/nxStore.js';import {refreshRunView} from '/src/neyvia/next/nxRunViewApi.js';
await openThread(${JSON.stringify(sid)});window.refreshProof=()=>refreshRunView(${JSON.stringify(sid)});
createRoot(document.getElementById('root')).render(React.createElement('main',{className:'proof-layout'},React.createElement('div',null,React.createElement(NxRunDeck,{sessionId:${JSON.stringify(sid)}})),React.createElement('div',null,React.createElement(NxLivePreview,{sessionId:${JSON.stringify(sid)}}))));window.proofReady=true;
</script></body></html>`;
try {
 const page=await browser.newPage({viewport:{width:1900,height:1100}});
 page.on('pageerror',e=>errors.push(String(e)));
 await page.clock.setFixedTime(new Date(fx.first.readAt*1000+1000));
 page.on('requestfailed',r=>errors.push(r.url()+': '+r.failure()?.errorText));
 await page.route('**/runview-proof',r=>r.fulfill({contentType:'text/html',body:html}));
 await page.route('**/api/**',async route=>{
   const request=route.request();
   if(request.url().includes('/api/connected/media')){
     const ref=new URL(request.url()).searchParams.get('media'), image=fx.media[ref];
     return route.fulfill(image?{contentType:image.mime,body:Buffer.from(image.data,'base64')}:{status:404,body:'unknown'});
   }
   const {command}=request.postDataJSON()||{};
   if(command==='connected_session_run_view_command')return route.fulfill({status:failure?503:200,contentType:'application/json',body:JSON.stringify(failure?{ok:false,error:'Contract refresh failure'}: {data:stage?fx.second:fx.first})});
   if(command==='connected_agents_dashboard_command')return route.fulfill({contentType:'application/json',body:JSON.stringify({data:{sessions:[{...fx.session,subagents:fx.first.agents.map(row=>({...row,now:row.lastAction}))}],total:1}})});
   if(command==='connected_session_read_command')return route.fulfill({contentType:'application/json',body:JSON.stringify({data:{session:fx.session,items:fx.items,run:{state:'running'}}})});
   return route.fulfill({contentType:'application/json',body:JSON.stringify({data:{}})});
 });
 const shot=async name=>{const file=path.join(fx.shots,name+'.png');await page.screenshot({path:file,fullPage:true});screenshots.push(file)};
 await page.goto('http://127.0.0.1:1451/runview-proof');
 await page.waitForFunction(()=>window.proofReady===true).catch(e=>{throw new Error(e.message+' '+errors.join(';'))});
 await page.getByRole('heading',{name:/^Not heard from lately/}).waitFor();
 check(await page.getByText('LAYA is looking',{exact:true}).count()===1,'running visual dispatch alone gets looking');
 check(await page.locator('[data-nx-board-card="thread:idle-ui"]').getByText(/^Idle\b/).count()===1,'idle helper is not finished');
 check(await page.locator('[data-nx-board-card="thread:bad-ui"]').getByText(/^Failed\b/).count()===1,'failed helper is not done');
 check(await page.locator('[title="Now: Reading old.txt"]').count()===0,'old completed command has no now tip');
 check(await page.getByText(/Mentioned local address/).count()>0,'unbound HTTP page remains a qualified link');
 await shot('01-board-live');
 const frame=page.locator('.nx-lo-frame img');await frame.waitFor();await frame.evaluate(img=>img.decode());
 const pixel=loc=>loc.evaluate(img=>{const c=document.createElement('canvas');c.width=1;c.height=1;c.getContext('2d').drawImage(img,0,0,1,1);return [...c.getContext('2d').getImageData(0,0,1,1).data]});
 const first=await pixel(frame);check(first[0]>200 && first[2]<50,'first full-size frame displays backend red bytes');
 stage=1;await page.evaluate(()=>window.refreshProof());await page.waitForTimeout(400);
 await page.waitForFunction(()=>document.querySelector('.nx-lo-frame img')?.complete);
 const second=await pixel(frame);check(second[2]>200 && second[0]<50,'same path refresh displays backend blue bytes');
 await shot('02-frame-replaced');
 await page.getByRole('radio',{name:/Pictures/}).click().catch(async()=>page.getByRole('tab',{name:/Pictures/}).click());
 await page.locator('.nx-rv-thumb').first().click();await page.getByRole('dialog').waitFor();
 const full=await pixel(page.getByRole('dialog').locator('img'));check(full[2]>200 && full[0]<50,'gallery full-size matches replacement frame');
 await shot('03-gallery-full-size');await page.getByRole('dialog').getByRole('button',{name:'Close',exact:true}).click();
 await page.getByRole('radio',{name:/Who/}).click();
 failure=true;await page.evaluate(()=>window.refreshProof());
 await page.getByText(/Last read .*reading it again failed/).first().waitFor();
 check(await page.locator('.nx-rundeck.is-live,.nx-rundeck.is-laya,.nx-lo.is-live,.nx-lo-pulse').count()===0,'failure after success stops live/LAYA animation');
 await page.waitForTimeout(1000);
 await shot('04-stale-after-success');
 check(errors.length===0,'mounted components have no runtime errors: '+errors.join(';'));


 // Exercise the production desktop IPC/cache branch with the same backend-produced grants.
 const desktop=await browser.newPage({viewport:{width:1900,height:1100}});
 desktop.on('pageerror',e=>errors.push(String(e)));
 await desktop.clock.setFixedTime(new Date(fx.first.readAt*1000+1000));
 await desktop.addInitScript(data=>{
   window.desktopStage=0;window.mediaCalls=[];window.revoked=[];
   const revoke=URL.revokeObjectURL.bind(URL);URL.revokeObjectURL=url=>{window.revoked.push(url);revoke(url)};
   window.__TAURI_INTERNALS__={invoke:async(command,args)=>{
     const request=args.request;
     if(request.command==='connected_session_read_command')return {session:data.session,items:data.items,run:{state:'running'}};
     if(request.command==='connected_session_run_view_command')return window.desktopStage?data.second:data.first;
     if(request.command==='connected_session_media_command'){
       window.mediaCalls.push([request.payload.id,request.payload.mediaRef]);
       if(request.payload.id!==data.session.id)return {ok:false,message:'Other session is not granted this version'};
       return data.media[request.payload.mediaRef];
     }
     return {};
   }};
 },fx);
 await desktop.route('**/runview-proof',r=>r.fulfill({contentType:'text/html',body:html}));
 await desktop.route('**/api/**',r=>r.fulfill({status:500,body:'No live backend access in proof'}));
 await desktop.goto('http://127.0.0.1:1451/runview-proof');await desktop.waitForFunction(()=>window.proofReady===true);
 const desktopFrame=desktop.locator('.nx-lo-frame img');await desktopFrame.waitFor();await desktopFrame.evaluate(img=>img.decode());
 const oldDesktopSource=await desktopFrame.getAttribute('src');
 const ipcFirst=await pixel(desktopFrame);check(ipcFirst[0]>200,'desktop full frame begins with backend red bytes');
 const ref=fx.first.assets.find(asset=>asset.name==='frame.png').mediaRef;
 await desktop.evaluate(async({ref,reactURL,domURL})=>{
   const React=(await import(reactURL)).default;const dom=await import(domURL);const createRoot=dom.createRoot||dom.default.createRoot;
   const {useSource}=await import('/src/neyvia/next/NxMedia.jsx');
   function OtherSession(){const source=useSource('external:codex:dev:other-chat',{mediaRef:ref});return React.createElement('span',{id:'other-result'},source===false?'refused':source?'leaked':'loading')}
   const target=document.createElement('div');document.body.appendChild(target);window.otherRoot=createRoot(target);window.otherRoot.render(React.createElement(OtherSession));
 },{ref,reactURL,domURL});
 await desktop.waitForFunction(()=>document.getElementById('other-result')?.textContent==='refused');
 check(await desktop.evaluate(()=>window.mediaCalls.some(([session])=>session==='external:codex:dev:other-chat')),'same media ref in another session makes a separate authorization read');
 await desktop.evaluate(()=>{window.otherRoot.unmount();window.desktopStage=1;window.refreshProof()});
 const newRef=fx.second.assets.find(asset=>asset.name==='frame.png').mediaRef;
 check(ref!==newRef,'desktop replacement uses a distinct backend version');
 await desktop.waitForFunction(ref=>window.mediaCalls.some(([,media])=>media===ref),newRef,{timeout:10000}).catch(async e=>{throw new Error(e.message+' refs='+JSON.stringify({ref,newRef,calls:await desktop.evaluate(()=>window.mediaCalls)}))});
 await desktop.waitForFunction(old=>{const img=document.querySelector('.nx-lo-frame img');return img && img.src!==old && img.complete && img.naturalWidth>0},oldDesktopSource);
 await desktopFrame.evaluate(img=>img.decode());
 const ipcSecond=await pixel(desktopFrame);check(ipcSecond[2]>200 && ipcSecond[0]<50,'desktop same-path replacement displays blue, never cached red bytes: '+JSON.stringify(ipcSecond));
 check(await desktop.evaluate(()=>window.revoked.length>0),'obsolete desktop object URLs are revoked');
 const desktopShot=path.join(fx.shots,'05-desktop-replaced.png');await desktop.screenshot({path:desktopShot,fullPage:true});screenshots.push(desktopShot);
 await desktop.close();
 check(errors.length===0,'desktop branch has no runtime errors: '+errors.join(';'));
 await fs.writeFile(path.join(fx.shots,'browser-observations.json'),JSON.stringify({checks,screenshots,errors,firstPixel:first,secondPixel:second,fullPixel:full},null,2));
 console.log(JSON.stringify({checks,screenshots,errors,firstPixel:first,secondPixel:second,fullPixel:full}));
} finally { await browser.close(); }
"""


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    from . import connected_run_view as rv
    root = Path(scratch or tempfile.mkdtemp(prefix="runview-truth-")).resolve() / "run-view"
    root.mkdir(parents=True, exist_ok=True)
    server, port = _listener()
    cases = []
    home_before = os.environ.get("CODEX_HOME")
    os.environ["CODEX_HOME"] = str(root / "codex-home")
    _rollout(root / "codex-home", "t-art")
    rv._profiles.clear()
    rv._histories.clear()
    rv._details.clear()
    try:
        fx = fixture(root, port)
        broker = FixtureBroker(root, fx["pages"], fx["sessions"])
        view = rv.build(broker, root, PARENT)
        require(any(before is not None for sid, before in broker.reads if sid == PARENT), "chat.run.roster", "a long chat's older pages are read")
        seen = _model()
        cases.extend(case for case in _truth_procedures(root, fx, port, seen) if wants(case["contracts"][0]))
        if wants("chat.run.roster"):
            cases.append({"id": "run.roster", "contracts": ["chat.run.roster"], "ok": True, "observed": _roster_procedure(view, seen)})
        if wants("chat.run.preview"):
            cases.append({"id": "run.preview", "contracts": ["chat.run.preview"], "ok": True, "observed": _preview_procedure(view, seen, port)})
        if wants("chat.run.laya"):
            cases.append({"id": "run.laya", "contracts": ["chat.run.laya"], "ok": True, "observed": _laya_procedure(view, seen)})
        if wants("chat.run.assets"):
            cases.append({"id": "run.assets", "contracts": ["chat.run.assets"], "ok": True, "observed": _assets_procedure(view, broker, fx, root)})
        if wants("chat.run.board"):
            cases.append({"id": "run.board", "contracts": ["chat.run.board"], "ok": True, "observed": _board_procedure(view, seen)})
        if wants("chat.run.rendered"):
            cases.append({"id": "run.rendered", "contracts": ["chat.run.rendered"], "ok": True, "observed": _rendered_procedure(root, port)})
        if wants("chat.run.live"):
            cases.append({"id": "run.live", "contracts": ["chat.run.live"], "ok": True, "observed": _live_procedure(seen)})
    finally:
        if home_before is None:
            os.environ.pop("CODEX_HOME", None)
        else:
            os.environ["CODEX_HOME"] = home_before
        rv._profiles.clear()
        with closing(server):
            pass
        with rv._granted_lock:
            rv._granted.pop(PARENT, None)
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "fixture Codex/Claude Code/OpenCode items, real PNG files and a proof-port listener in a scratch folder; no live chats read"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
