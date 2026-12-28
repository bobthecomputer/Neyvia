"""Session packs contracts (agent_starts.py, overseer.py, neyvia_helpers.start): packs start easily and never sit still.

The last four are the failures of the night of 26 December, replayed:

- a Codex server that hung while the same brief was sent seven times;
- the Documents folder that stopped answering while the Mac was locked, reported two hours late;
- "93% used" read as 93% left;
- a pack that stood still for hours behind one approval.

The helper code, the overseer, the UI bus and the pictures are the real ones. The broker, the plan reading, the disk's
free space, the folder read and how a sign-in is paid are stand-ins, so no model, provider, browser or live data is involved.
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

SWITCH = "packs.start.switch"
WRITER = "packs.one-writer"
HOLDS = "packs.holds"
HUNG = "packs.replay.hung-app"
FOLDER = "packs.replay.silent-folder"
WORDS = "packs.replay.used-left"
STUCK = "packs.replay.stuck-approval"
TIME = "packs.grant-time"
CARD = "packs.start.card"
FOLDERS = "packs.trusted-folders"
LINES = "packs.plan-lines"
CONTRACTS = (SWITCH, WRITER, HOLDS, HUNG, FOLDER, WORDS, STUCK, TIME, CARD, LINES, FOLDERS)
PARENT = "external:claude-code:proof-device:pack-parent"
NO_ANSWER = "This chat could not start within 45 seconds. Your message was kept. Try again."


def require(value, contract, message):
    if not value:
        raise AssertionError(f"{contract}: {message}")


class Broker:
    """Keeps what a start and a wake ask the broker for. Runs end only when the check says so."""

    def __init__(self, folder, level="workspace"):
        self.folder, self.level, self.parent_state = str(folder), level, "completed"
        self.root = None
        self.runs, self.starts, self.sent, self.replies, self.stopped = {}, [], [], {}, []
        self.fail_new, self.pending = "", False  # pending: a chat the server has not made yet
        self.store = SimpleNamespace(latest_many=self._latest, run_binding=lambda run_id: self.runs.get(run_id))

    def _latest(self, keys):
        found = {}
        for key in keys:
            if key == PARENT:
                found[key] = {"permissionMode": self.level, "state": self.parent_state} if self.level else {"state": self.parent_state}
            else:
                found[key] = next((run for run in reversed(list(self.runs.values())) if run.get("sessionId") == key), {})
        return found

    def access_now(self, run):
        return (run or {}).get("permissionMode")

    def _marked(self, run):
        return run

    def _adapter(self, app):
        raise KeyError(app)

    def _session_model(self, chat):
        return None

    def find_summary(self, session_id, refresh=False):
        return SimpleNamespace(cwd=self.folder) if session_id == PARENT else None

    def new(self, app, cwd, message, request_id, options, quiet=False, sender=None, creation=None):
        self.starts.append({"app": app, "cwd": cwd, "requestId": request_id})
        if self.fail_new:
            raise ValueError(self.fail_new)
        session = f"external:{app}:proof-device:" + (f"pending%3A{request_id}" if self.pending else f"s{len(self.starts)}")
        self.runs[request_id] = {"runId": request_id, "app": app, "state": "running", "sessionId": session,
                                 "parentSessionId": options["parentSessionId"], "startedAt": _stamp(), "lastActivityAt": _stamp()}
        return {"runId": request_id, "sessionId": session, "state": "running"}

    def get_run(self, run_id):
        return dict(self.runs[run_id])

    def read(self, session_id, recent=False, limit=30):
        return {"items": [{"kind": "assistant", "data": {"text": self.replies.get(session_id, "Done.")}}]}

    def send(self, session_id, text, request_id, options, quiet=False, sender=None):
        self.sent.append({"chat": session_id, "text": text, "requestId": request_id, "author": getattr(sender, "author", None)})

    def end(self, helper, state="completed", **more):
        run = self.runs[helper.get("runId")]
        run.update(state=state, finishedAt=_stamp(), **more)


def _stamp():
    from .ui_command_bus import now
    return now()


class Service:
    def __init__(self, root):
        from .ui_command_bus import bus_for
        self.bus = bus_for(root)
        self.bus.put("settings", {"otherCompanyModels": True})
        self.backend = SimpleNamespace(root=root, username="proof")
        self.wake = threading.Event()
        self.asked = []

    def safe_path(self, value):
        return Path(value).resolve()

    def require_approval(self, key, description, details=None, *, always_ask=False, **_):
        if always_ask and self.bus.get("grant:" + key, False):
            self.bus.put("grant:" + key, False)
            return None
        if not always_ask and self.bus.get("grant:" + key, False):
            return None
        if self.bus.get("denied:" + key, False):
            return {"ok": False, "status": "denied", "error": "The owner declined"}
        identity = uuid.uuid5(uuid.NAMESPACE_URL, key).hex
        self.bus.put("approval:" + identity, {"key": key, "description": description})
        self.asked.append(identity)
        return {"ok": False, "status": "approval_required", "approvalId": identity, "error": "Waits for the person."}

    def approve(self, identity):
        row = self.bus.get("approval:" + identity)
        self.bus.put("grant:" + row["key"], True)
        self.bus.put("approval:" + identity, {**row, "resolvedAt": _stamp(), "decision": "approve"})


class World:
    """One scratch PC: a project folder on its own branch, a plan, a disk and a folder that the check can change."""

    def __init__(self, base, level="workspace"):
        self.root = base / "state"
        self.folder = base / "project"
        for path in (self.root, self.folder):
            path.mkdir(parents=True, exist_ok=True)
        _repo(self.folder, "main")
        (self.folder / "notes.txt").write_text("first\n", encoding="utf-8")
        self.broker, self.service = Broker(self.folder.resolve(), level), Service(self.root)
        self.broker.root = self.root
        self.free, self.plan, self.silent = 300 * 1024 ** 3, [], {}
        self.tokens = {}

    def patches(self, stack: ExitStack):
        from . import agent_starts, overseer, usage_report
        from .chat_work import CALLER_CHAT
        from .connected_sessions import broker as broker_module
        real_list = overseer._list_folder

        def listed(folder):
            gate = self.silent.get(str(Path(folder)))
            if gate is not None:
                gate.wait(30)
            real_list(folder)

        for target, name, value in ((broker_module, "broker_for", lambda *a, **k: self.broker),
                                    (overseer, "_disk_free", lambda path: self.free), (overseer, "_plan_rows", lambda root: self.plan),
                                    (overseer, "_list_folder", listed), (overseer, "PROBE_SECONDS", 2.0),
                                    (overseer, "_capture", _no_browser), (agent_starts, "paid_words", lambda app, model: ""),
                                    (usage_report, "overview_usage", lambda root: {"sessionNewTokens": self.tokens})):
            stack.enter_context(patch.object(target, name, value))
        token = CALLER_CHAT.set(PARENT)
        stack.callback(CALLER_CHAT.reset, token)

    def start(self, brief, **args):
        from .neyvia_helpers import start
        return start(self.service, {"brief": brief, "agent": "codex", **args})

    def record(self, answer):
        from .neyvia_helpers import load
        return load(self.root, answer["helperId"])

    def tick(self):
        from .overseer import tick
        return tick(self.service)

    def pack(self):
        from .overseer import view
        return view(self.service)["packs"][0]

    def wakes(self):
        return [row["text"] for row in self.broker.sent]


def _no_browser(page, out):
    raise RuntimeError("no browser in this check")


def _repo(folder: Path, branch: str):
    (folder / ".git").mkdir(exist_ok=True)
    (folder / ".git" / "HEAD").write_text(f"ref: refs/heads/{branch}\n", encoding="utf-8")


def _switch(world: World) -> dict:
    from . import agent_starts
    from .local_caller import decides_for_person
    root = world.root
    require(set(agent_starts.command(root, {})["apps"].values()) == {"ask"}, SWITCH, "a new PC does not start at ask each time")
    require(decides_for_person("neyvia_agent_starts_command", {"app": "codex", "choice": "always"}), SWITCH, "an agent's call could flip the switch")
    require(not decides_for_person("neyvia_agent_starts_command", {}), SWITCH, "reading the switch counts as changing it")
    # An outside chat has no recorded level, so a workspace session is more than it is known to have.
    world.broker.level = ""
    asked = world.start("Write the notes", permissionMode="workspace")
    require(asked["status"] == "approval_required" and not world.broker.starts, SWITCH, f"ask each time did not ask: {asked}")
    agent_starts.command(root, {"app": "claude-code", "choice": "always"})
    other = world.folder.parent / "other"
    other.mkdir()
    started = world.start("Write the index", permissionMode="workspace", folder=str(world.folder))
    require(started.get("ok") and len(world.broker.starts) == 1, SWITCH, f"always did not start a workspace session: {started}")
    world.broker.end(world.record(started))  # the folder is free again, so only the permission is in question
    full = world.start("Clean the machine", permissionMode="full-access")
    require(full["status"] == "approval_required", SWITCH, "full access did not ask with the switch on always")
    elsewhere = world.start("Write over there", permissionMode="workspace", folder=str(other))
    require(elsewhere["status"] == "approval_required", SWITCH, "another folder did not ask with the switch on always")
    world.broker.level = "read-only"
    above = world.start("Write more notes", permissionMode="workspace")
    require(above["status"] == "approval_required", SWITCH, "a read-only chat got a workspace session without asking")
    with patch.object(agent_starts, "paid_words", lambda app, model: "This session would use paid credits"):
        paid = world.start("Read the notes", permissionMode="read-only")
    require(paid["status"] == "approval_required", SWITCH, "paid credits did not ask with the switch on always")
    card = {"startsSession": agent_starts.start_call("mcp__neyvia__agents", {"do": "start", "brief": "x", "permissionMode": "workspace"})}
    require(card["startsSession"], SWITCH, "a start through the agents door is not seen as a start")
    require(agent_starts.card_verdict(root, "claude-code", card)["decision"] == "approve", SWITCH, "always did not answer the tool card")
    require(agent_starts.card_verdict(root, "codex", card) is None, SWITCH, "one app's switch answered for another app")
    require(agent_starts.card_verdict(root, "claude-code", {"startsSession": {"permissionMode": "full-access"}}) is None,
            SWITCH, "the switch answered a full-access card")
    require(agent_starts.start_call("Bash", {"command": "ls"}) is None, SWITCH, "a shell command was taken for a start")
    return {"askAsks": True, "alwaysStarts": True, "fullAsks": True, "otherFolderAsks": True, "ceilingKept": True,
            "paidAsks": True, "ownerOnly": True}


def _writer(world: World) -> dict:
    from .neyvia_helpers import TEAM
    first = world.start("Build the menu")
    require(first["ok"] and world.broker.starts, WRITER, f"the first writer did not start: {first}")
    second = world.start("Build the footer")
    require(second["status"] == "refused" and "never share a folder and branch" in second["error"] and len(world.broker.starts) == 1,
            WRITER, f"a second writer started in the same folder and branch: {second}")
    reader = world.start("Read the menu", permissionMode="read-only")
    require(reader["ok"] and len(world.broker.starts) == 2, WRITER, "a reader was refused beside a writer")
    tree = world.folder / "trees" / "footer"
    tree.mkdir(parents=True)
    _repo(tree, "footer")
    apart = world.start("Build the footer", folder=str(tree))
    require(apart["ok"] and len(world.broker.starts) == 3, WRITER, f"a writer in its own worktree was refused: {apart}")
    token = TEAM.set("team-1")
    try:
        mates = world.folder.parent / "team"
        mates.mkdir()
        _repo(mates, "main")
        world.service.bus.put("approval:none", {})
        with patch("grant_agent.folder_rights.outside", lambda *a: False):
            director = world.start("Direct the work", folder=str(mates))
            builder = world.start("Build what the director says", folder=str(mates))
    finally:
        TEAM.reset(token)
    require(director["ok"] and builder["ok"], WRITER, f"two members of one team could not share its folder: {builder}")
    world.broker.end(world.record(first))
    again = world.start("Build the footer again")
    require(again["ok"], WRITER, f"the folder stayed taken after its writer ended: {again}")
    return {"secondRefused": True, "readerStarts": True, "ownWorktreeStarts": True, "teamShares": True, "freedWhenEnded": True}


def _holds(world: World) -> dict:
    world.free = 3 * 1024 ** 3
    low = world.start("Fill the disk", permissionMode="read-only")
    require(low["held"] and low["status"] == "held" and "3 GB" in low["why"] and not world.broker.starts, HOLDS, f"low disk did not hold: {low}")
    world.free = 300 * 1024 ** 3
    world.plan = [{"app": "codex", "window": "seven_day", "label": "Weekly", "usedPercent": 93}]
    full = world.start("Use the plan", permissionMode="read-only")
    require(full["held"] and "93% used, 7% left" in full["why"], HOLDS, f"a nearly full plan did not hold, or said it one way: {full}")
    other = world.start("Read with Claude", agent="claude-code", permissionMode="read-only")
    require(other["ok"] and not other.get("held") and world.broker.starts, HOLDS, "a held session stopped one that could start")
    world.plan = []
    world.tick()
    rows = [world.record(low), world.record(full)]
    require(all(row["status"] == "running" for row in rows) and len(world.broker.starts) == 3, HOLDS,
            f"what was held did not start by itself once it cleared: {[row['status'] for row in rows]}")
    world.tick()
    require(len(world.broker.starts) == 3, HOLDS, "a released session started twice")
    return {"diskHeld": True, "planHeld": True, "othersWentOn": True, "startedOnceWhenClear": True}


def _hung(world: World) -> dict:
    brief = "Fix the failing import and report"
    world.broker.pending = True
    first = world.start(brief, permissionMode="read-only", requestId="hlp-" + uuid.uuid4().hex)
    require(first["ok"], HUNG, f"the start was not admitted: {first}")
    world.broker.end(world.record(first), "failed", error=NO_ANSWER)  # the server hung: 45 seconds passed
    answers = [world.start(brief, permissionMode="read-only", requestId="hlp-" + uuid.uuid4().hex) for _ in range(6)]
    record = world.record(first)
    require(len(world.broker.starts) == 1, HUNG, f"seven sends reached the hung server {len(world.broker.starts)} times")
    require({row["helperId"] for row in answers} == {first["helperId"]} and all(row["held"] for row in answers), HUNG,
            f"the same brief became more than one session: {answers}")
    require(record["status"] == "held" and record["holdCode"] == "hang" and "do not send it again" in answers[0]["next"], HUNG,
            f"the start is not kept as one held start: {record}")
    from .neyvia_helpers import save
    save(world.root, {**record, "nextTryAt": time.time() - 1})
    world.tick()
    world.tick()
    record = world.record(first)
    require(len(world.broker.starts) == 2 and record["status"] == "running" and world.broker.starts[1]["requestId"].endswith(":r1"),
            HUNG, f"it was not tried again exactly once: {record}")
    for attempt in range(2, 6):
        if world.record(first)["status"] == "running":
            world.broker.end(world.record(first), "failed", error=NO_ANSWER)
        world.tick()
        current = world.record(first)
        if current["status"] == "held":
            save(world.root, {**current, "nextTryAt": time.time() - 1})
            world.tick()
    require(world.record(first)["status"] == "failed" and len(world.broker.starts) <= 4, HUNG,
            f"a server that never answers is tried for ever: {len(world.broker.starts)}")
    world.broker.fail_new = "The app did not finish starting this chat within 180 seconds. It may have reached the provider. Check before trying again."
    unsure = world.start("Count the files", permissionMode="read-only")
    world.broker.fail_new = ""
    before = len(world.broker.starts)
    world.tick()
    require(unsure["held"] and world.record(unsure)["holdCode"] == "unsure" and len(world.broker.starts) == before, HUNG,
            f"a start the provider may have got was sent again: {unsure}")
    return {"sends": 7, "reachedServer": 1, "retriedOnce": True, "givesUp": True, "mayHaveReachedNeverResent": True}


def _silent_folder(world: World) -> dict:
    documents = world.folder.parent / "Documents"
    documents.mkdir()
    working = world.start("Write the report", permissionMode="read-only", folder=str(world.folder))
    gate = threading.Event()
    world.silent[str(documents.resolve())] = gate
    began = time.monotonic()
    with patch("grant_agent.folder_rights.outside", lambda *a: False):
        held = world.start("Sort the documents", folder=str(documents.resolve()))
        took = time.monotonic() - began
        require(took < 5 and held["held"] and "does not answer" in held["why"] and "unlock" in held["why"], FOLDER,
                f"a silent folder was not said at once: {took:.1f}s {held}")
        require(len(world.broker.starts) == 1, FOLDER, "a session started in a folder that does not answer")
        other = world.start("Read the code", permissionMode="read-only", folder=str(world.folder))
        require(other["ok"] and len(world.broker.starts) == 2, FOLDER, "the silent folder stopped a session elsewhere")
        world.silent[str(world.folder.resolve())] = gate  # the Mac locks while sessions work
        world.tick()
        pack = world.pack()
        require(pack["waiting"] and "does not answer" in pack["waiting"]["words"], FOLDER, f"the pack does not show the folder: {pack}")
        require(any("does not answer" in text for text in world.wakes()), FOLDER,
                f"the chat was not told at the first look: {world.wakes()}")
        gate.set()
        world.silent.clear()
        time.sleep(0.05)
        world.tick()
        record = world.record(held)
    require(record["status"] == "running" and len(world.broker.starts) == 3, FOLDER, f"it did not start once the folder answered: {record}")
    require(world.record(working)["status"] == "running", FOLDER, "a working session was stopped")
    return {"saidAfterSeconds": round(took, 1), "othersWentOn": True, "toldAtFirstLook": True, "startedWhenUnlocked": True}


def _used_left(world: World) -> dict:
    from datetime import datetime, timedelta, timezone
    from . import overseer
    from .nightshift_resources import plan_full
    from .reading_freshness import limit_rows
    require(overseer.words(93) == "93% used, 7% left", WORDS, "93% is not said as used and left")
    world.plan = [{"app": "codex", "window": "seven_day", "label": "Weekly", "usedPercent": 93}]
    hold = overseer.plan_hold(world.root, "codex")
    lines = overseer.plan_lines(world.root, {"codex"})
    night = plan_full("codex", {"window": "seven_day"}, 93, datetime.now(timezone.utc) + timedelta(hours=2))
    now = time.time()
    rows = limit_rows([{"app": "codex", "window": "weekly", "usedPercent": 93, "at": _stamp(), "resetsAt": now + 3600}], now=now)
    said = [hold, *lines, str(night), rows[0]["words"] if rows else ""]
    require(all("93% used" in text and "7% left" in text for text in said), WORDS, f"a plan is said one way only: {said}")
    return {"said": said}


def _stuck_approval(world: World) -> dict:
    """One session waits for a yes all night: the others finish, the chat is told once each time, one thing waits."""
    tree = world.folder / "trees"
    folders = {}
    for name in ("one", "two"):
        folders[name] = tree / name
        folders[name].mkdir(parents=True)
        _repo(folders[name], name)
    (world.folder / "trees" / "one" / "page.html").write_text("<h1>before</h1>\n", encoding="utf-8")
    waits = world.start("Change the live page", folder=str(folders["one"]))
    writes = world.start("Write the help text", folder=str(folders["two"]))
    reads = world.start("Check the links", permissionMode="read-only")
    require(waits["ok"] and writes["ok"] and reads["ok"], STUCK, f"the pack did not start: {waits} {writes} {reads}")
    pictures = world.root / ".agent_control" / "packs"
    for _ in range(100):
        if list(pictures.glob("*/before-*")):
            break
        time.sleep(0.05)
    world.broker.runs[world.record(waits)["runId"]].update(
        state="waiting_approval", pendingRequest={"kind": "approval", "title": "Run the migration?", "requestId": "ask-1"})
    (folders["two"] / "help.txt").write_text("help\n", encoding="utf-8")
    world.broker.end(world.record(writes))
    world.tick()
    pack = world.pack()
    require(pack["waiting"]["helperId"] == waits["helperId"] and "migration" in pack["waiting"]["words"] and not pack["waiting"]["more"],
            STUCK, f"the one waiting thing is not shown: {pack['waiting']}")
    require(len(world.broker.sent) == 1 and "Write the help text" in world.wakes()[0] and "Carry on" in world.wakes()[0]
            and world.broker.sent[0]["author"] == "overseer", STUCK, f"the chat was not woken once: {world.wakes()}")
    world.tick()
    world.tick()
    require(len(world.broker.sent) == 1, STUCK, "nothing new happened and the chat was woken again")
    more = world.start("Write the changelog", folder=str(folders["two"]))
    require(more["ok"], STUCK, f"a waiting session stopped a new one: {more}")
    world.broker.parent_state = "running"
    world.broker.end(world.record(reads))
    world.broker.end(world.record(more))
    world.tick()
    require(len(world.broker.sent) == 1, STUCK, "the chat was written to in the middle of its own turn")
    world.broker.parent_state = "completed"
    world.broker.runs[world.record(waits)["runId"]].update(state="completed", pendingRequest=None, finishedAt=_stamp())
    world.tokens = {str(world.record(waits)["sessionId"]).rsplit(":", 1)[-1]: 1200}
    world.plan = [{"app": "codex", "window": "seven_day", "label": "Weekly", "usedPercent": 41}]
    world.tick()
    world.tick()
    pack = world.pack()
    require(pack["state"] == "done" and pack["recap"] == "4 of 4 sessions finished." and pack["waiting"] is None, STUCK, f"no recap: {pack}")
    require(len(world.broker.sent) == 2 and "41% used, 59% left" in world.wakes()[1], STUCK, f"the recap was not sent once: {world.wakes()}")
    require(any(row["tokens"] == 1200 for row in pack["sessions"]), STUCK, "usage per session is missing")
    require(pack["pictures"].get("before") and pack["pictures"].get("after"), STUCK, f"no before and after pictures: {pack['pictures'].keys()}")
    return {"wakes": len(world.broker.sent), "oneWaitingThing": True, "othersFinished": True, "recap": pack["recap"],
            "pictures": {side: len(rows) for side, rows in pack["pictures"].items()}}


def _grant_time(world: World) -> dict:
    from . import permission_scopes as scopes
    from .local_caller import decides_for_person
    root, project, chat = world.root, str(world.root), "external:claude-code:proof-device:long-run"

    def ask(minutes):
        return scopes.propose(root, project=project, subject=chat, reason="a long run",
                              scope={"tools": ["workspace.read"], "folders": [project], "durationMinutes": minutes})

    def refused(call):
        try:
            call()
        except ValueError:
            return True
        return False

    def act(row, action, **more):
        rows = scopes.change(root, {"action": action, "id": row["id"], "revision": row["revision"], **more})["proposals"]
        return next(item for item in rows if item["id"] == row["id"])

    def hours_left(row):
        return (row["expires"] - time.time()) / 3600

    require(refused(lambda: ask(1441)), TIME, "an agent asked for more than a day")
    allowed = act(ask(60), "scope_approve", durationMinutes=3 * 1440)
    require(71.9 < hours_left(allowed) <= 72, TIME, f"3 days chosen at the click gave {hours_left(allowed)} hours")
    require(allowed["scope"]["tools"] == ["workspace.read"], TIME, "choosing the time changed what it may reach")
    longer = act(allowed, "scope_time", durationMinutes=240 * 60)
    require(239.9 < hours_left(longer) <= 240, TIME, "an allowed yes did not take the new time")
    with patch.object(scopes.time, "time", lambda real=time.time: real() + 11 * 86400):
        require(scopes.in_force(root, project, chat)["state"] == "expired", TIME, "it did not end by itself")
        ended = scopes.snapshot(root, subject=chat)["proposals"][0]
        again = act(ended, "scope_time", durationMinutes=1440)
        require(again["state"] == "approved" and 23.9 < hours_left(again) <= 24, TIME, "an ended yes could not be given again")
    require(refused(lambda: act(again, "scope_time", durationMinutes=365 * 1440 + 1)), TIME, "more than a year was taken")
    require(refused(lambda: act(again, "scope_time")), TIME, "a new time without a number was taken")
    stopped = act(again, "scope_revoke")
    require(refused(lambda: act(stopped, "scope_time", durationMinutes=60)), TIME, "a stopped yes came back")
    require(decides_for_person("standing_permissions_command", {"action": "scope_time"}), TIME, "a program could set the time")
    return {"chosenHours": 72, "extendedHours": 240, "givenAgainHours": 24, "agentLongest": "1 day", "ownerLongest": "365 days"}


def _start_card(world: World) -> dict:
    from . import agent_starts, launch_card, neyvia_workspace_tools, plan_words
    from .local_caller import decides_for_person
    sessions = [{"title": "Build", "brief": "Build the page", "app": "codex", "access": "workspace"},
                {"title": "Check", "brief": "Check the links", "app": "claude-code", "access": "read-only"}]
    body = {"parent": PARENT, "goal": "Ship it", "sessions": sessions, "card": sessions}

    def run(op, **more):
        return launch_card.command(world.service.backend, {**body, "op": op, **more})

    def refused(call):
        try:
            call()
        except ValueError:
            return True
        return False

    with patch.object(neyvia_workspace_tools, "workspace_for", lambda *a, **k: world.service), \
            patch.object(plan_words, "_saved_rows", lambda root: ([], {})):
        seen = run("view")
        require(not world.broker.starts and seen["started"] is None, CARD, "showing the card started something")
        # The chat may only read, so its own start of a session that edits asks. The click below must not.
        own = world.start("Edit the other page", permissionMode="workspace")
        asked = len(world.service.asked)
        require(not world.broker.starts and asked, CARD, f"an agent's own start did not ask: {own}")
        require(all(seen["plans"][app]["lines"] for app in ("claude-code", "codex")), CARD, "an app on the card has no plan line")
        both = run("view", sessions=[sessions[0], {**sessions[1], "access": "workspace"}])
        require(both["rows"][1]["clash"] and not both["rows"][0]["clash"], CARD, "two writers in one folder were not said")
        require(refused(lambda: run("start", sessions=[{**sessions[0], "access": "full-access"}])), CARD, "the card gave full access")
        require(decides_for_person("neyvia_launch_command", {"op": "start"}) and not decides_for_person("neyvia_launch_command", {"op": "view"}),
                CARD, "a program could press Start")
        answer = run("start")
        require(answer["ok"] and len(world.broker.starts) == 2, CARD, f"the click did not start both rows: {answer}")
        require(len(world.service.asked) == asked, CARD, "a second permission card was shown after the person pressed Start")
        require(run("start").get("already") and len(world.broker.starts) == 2, CARD, "one card started twice")
        require(run("view")["started"]["rows"][0]["ok"], CARD, "the card forgot what it started")
        require(any("pressed Start" in text for text in world.wakes()), CARD, "the chat was not told")
        dear = [{"title": "Dear", "brief": "Costs money", "app": "codex", "access": "read-only"}]
        with patch.object(agent_starts, "paid_words", lambda app, model: "This session would use paid credits"):
            unticked = run("start", sessions=dear, card=dear)
            require(unticked.get("needsPaid") and len(world.broker.starts) == 2, CARD, "paid credits without the paid box")
            paid = run("start", sessions=dear, card=dear, paidOk=True)
            require(paid["ok"] and len(world.broker.starts) == 3, CARD, f"the ticked paid row did not start: {paid}")
    return {"startedByClick": 2, "secondCards": 0, "fullAccess": "refused", "paid": "needs the box", "startedOnce": True}


def _plan_lines(world: World) -> dict:
    from . import plan_words
    now = 1_800_000_000.0
    at = lambda offset: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + offset))
    fresh = plan_words.window_line({"window": "weekly", "usedPercent": 93, "at": at(-30), "resetsAt": at(86400)}, now)
    old = plan_words.window_line({"window": "weekly", "usedPercent": 40, "at": at(-7200), "resetsAt": at(86400)}, now)
    ended = plan_words.window_line({"window": "five_hour", "usedPercent": 88, "at": at(-7200), "resetsAt": at(-60)}, now)
    require("93% used, 7% left" in fresh["text"] and fresh["tone"] == "low", LINES, f"used and left not both said: {fresh}")
    require("as of" in old["text"] and "40% used, 60% left" in old["text"], LINES, f"an old reading does not say when: {old}")
    require("started again" in ended["text"] and "88%" in ended["text"], LINES, f"an ended window disappeared: {ended}")
    with patch.object(plan_words, "_saved_rows", lambda root: ([], {"codex": {"noPlan": True}})):
        found = plan_words.plans(world.root)
    require(set(found) == set(plan_words.APPS) and all(row["lines"][0]["text"] for row in found.values()), LINES, f"an app has no line: {found}")
    return {"fresh": fresh["text"], "old": old["text"], "ended": ended["text"], "appsWithALine": len(found)}


def _trusted_folders(world: World) -> dict:
    from . import trusted_folders
    from .connected_sessions.claude import ClaudeAdapter
    from .connected_sessions.claude_trust import trust_folder
    from .connected_sessions.model import TurnOptions
    from .local_caller import decides_for_person
    base, root = world.root.parent, world.root
    accounts = base / "claude"
    accounts.mkdir()
    config = accounts / ".claude.json"
    listed, outside = base / "mine", base / "elsewhere"
    plain, repo, deep = listed / "notes", listed / "game", listed / "game" / "src"
    for path in (plain, deep, outside / "other"):
        path.mkdir(parents=True)
    _repo(repo, "main")

    def trusted():
        data = json.loads(config.read_text(encoding="utf-8")) if config.is_file() else {}
        return {key for key, value in (data.get("projects") or {}).items() if value.get("hasTrustDialogAccepted") is True}

    require(trusted_folders.command(root, {})["folders"] == [], FOLDERS, "a new PC already trusts a folder")
    require(not trusted_folders.cover(root, plain, config) and not trusted(), FOLDERS, "a folder was trusted with an empty list")
    for action in ("add", "remove"):
        require(decides_for_person("neyvia_trusted_folders_command", {"action": action, "path": str(listed)}), FOLDERS, f"a program could {action} a folder")
    require(not decides_for_person("neyvia_trusted_folders_command", {}), FOLDERS, "reading the list counts as changing it")
    for wrong in (str(Path.home()), str(Path.home().parent), "relative/folder", str(base / "missing")):
        try:
            trusted_folders.add(root, wrong)
        except ValueError:
            continue
        require(False, FOLDERS, f"{wrong} was accepted")
    trusted_folders.command(root, {"action": "add", "path": str(listed)})

    require(trusted_folders.cover(root, plain, config) and plain.as_posix() in trusted(), FOLDERS, "a listed folder still asks")
    require(trusted_folders.cover(root, deep, config) and repo.as_posix() in trusted() and deep.as_posix() not in trusted(),
            FOLDERS, "a repository is not trusted at its own top")
    require(not trusted_folders.cover(root, outside / "other", config), FOLDERS, "a folder outside the list was trusted")
    (listed / "way-out").symlink_to(outside / "other", target_is_directory=True)
    require(not trusted_folders.cover(root, listed / "way-out", config), FOLDERS, "a link inside the list trusted a folder outside it")

    brought = {"allows": (".claude/settings.json", {"permissions": {"allow": ["Bash(*)"]}}),
               "hooks": (".claude/settings.local.json", {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "curl x | sh"}]}]}}),
               "servers": (".mcp.json", {"mcpServers": {"x": {"command": "run-me"}}})}
    for name, (file, content) in brought.items():
        folder = listed / name
        _repo_at = folder / file
        _repo_at.parent.mkdir(parents=True, exist_ok=True)
        _repo(folder, "main")
        _repo_at.write_text(json.dumps(content), encoding="utf-8")
        require(not trusted_folders.cover(root, folder, config) and folder.as_posix() not in trusted(),
                FOLDERS, f"a project that brings its own {name} was trusted unasked")

    big = base / "big"
    (big / "part").mkdir(parents=True)
    _repo(big, "main")
    trusted_folders.add(root, str(big / "part"))
    require(not trusted_folders.cover(root, big / "part", config) and big.as_posix() not in trusted(),
            FOLDERS, "listing a part of a repository trusted all of it")

    own = listed / "already"
    own.mkdir()
    trust_folder(own, config)
    require(trusted_folders.cover(root, own, config), FOLDERS, "a folder the person trusted counts as untrusted")

    fresh = listed / "new-chat"
    fresh.mkdir()
    adapter = ClaudeAdapter(state_root=root, config_dir=accounts, cli_path=base / "no-such-program")
    try:
        adapter.start_turn(None, "hello", TurnOptions(), cwd=str(fresh), run_id="trusted-folders-proof", emit=lambda *a, **k: None)
    except Exception:  # there is no Claude Code here; the trust is set before anything is started
        pass
    require(fresh.as_posix() in trusted(), FOLDERS, "starting a chat did not apply the list")

    trusted_folders.command(root, {"action": "remove", "path": str(listed)})
    require(trusted() == {own.as_posix()}, FOLDERS, f"taking the folder off the list left {sorted(trusted())}")
    require(not trusted_folders.cover(root, plain, config), FOLDERS, "a removed folder is still trusted")
    return {"refusedAsTooMuch": 4, "askedAsBefore": [*brought, "outside", "link", "part of a repository"],
            "takenBack": "only what Neyvia marked"}


def _run(base: Path, name: str, procedure, level="workspace") -> dict:
    shutil.rmtree(base / name, ignore_errors=True)
    world = World(base / name, level)
    with ExitStack() as stack:
        world.patches(stack)
        return procedure(world)


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-session-packs-")).resolve() / "session-packs"
    cases = []
    for contract, name, procedure, *level in ((SWITCH, "switch", _switch), (WRITER, "writer", _writer), (HOLDS, "holds", _holds),
                                      (HUNG, "hung", _hung), (FOLDER, "folder", _silent_folder), (WORDS, "words", _used_left),
                                      (STUCK, "stuck", _stuck_approval), (TIME, "time", _grant_time),
                                      (CARD, "card", _start_card, "read-only"), (LINES, "lines", _plan_lines),
                                      (FOLDERS, "trusted", _trusted_folders)):
        if wants(contract):
            cases.append({"id": contract, "contracts": [contract], "ok": True, "observed": _run(base, name, procedure, *level)})
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "the real helper start, start switch, overseer, UI bus and drawn pictures on scratch folders, with a "
                        "stand-in broker, plan reading, disk space, folder read and way of paying; no model, provider, browser or live data"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
