"""Situation lessons: four real mistakes from 24 to 26 December, replayed through the real hooks.

A real broker with a stand-in app (no model, no network) takes the briefs and the approval, the real sound tool runs
with a stand-in synthesiser, and the real turn loop judges a finished turn on a scratch folder. Each replay is run
with lessons off (the mistake happens as it did) and on (the repeat is avoided).
"""
from __future__ import annotations

import os
import tempfile
import threading
import time
import uuid
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

from . import situation_lessons as lessons

CONTRACTS = ("lessons.repeat-brief", "lessons.approval-wait", "lessons.remade-file", "lessons.unseen-done",
             "lessons.drop-unhelpful", "lessons.quiet")
BRIEF = ("Rebuild the level select screen. Keep the four worlds, the saved progress and the keyboard controls. Show which "
         "levels are open, which are done and the best time for each. Check it at phone and desktop width, then report "
         "what changed and what you could not check.")


def require(value, message):
    if not value:
        raise AssertionError("situation lessons: " + message)


def until(predicate, seconds: float = 20.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := predicate():
            return value
        time.sleep(0.02)
    raise AssertionError("situation lessons: timed out waiting on the scratch broker")


class Server:
    """The receiving app: hung until told otherwise, and able to stop on one approval."""

    def __init__(self, folder):
        self.folder, self.hung, self.asks, self.sent = folder, True, False, []
        self.clicked = threading.Event()

    def available(self):
        return True, None

    def options(self, session_id=None):
        return {"models": [{"id": "finite-model", "efforts": ["low"]}]}

    def list_sessions(self, **kwargs):
        return []

    def has_history(self, sid):
        return False

    def live_status(self):
        return {}

    def interrupt(self, run_id):
        pass

    def answer(self, run_id, request_id, response):
        self.clicked.set()
        return {"ok": True}

    def start_turn(self, session_id, message, options, *, cwd, run_id, emit):
        from .connected_sessions.registry import make_session_id
        from .external_chat_inventory import _host
        self.sent.append(message)
        if self.hung:
            raise RuntimeError("The server did not answer.")
        sid = session_id or make_session_id("codex", _host()["deviceId"], "lesson-" + run_id)
        emit({"type": "session.created", "sessionId": sid})
        if self.asks:
            emit({"type": "run.state", "state": "waiting_approval", "pendingRequest": {
                "requestId": "ask-" + run_id, "kind": "approval", "title": "Run the build?", "choices": ["approve", "deny"]}})
            self.clicked.wait(20)
            emit({"type": "run.state", "state": "running"})
        emit({"type": "item.added", "sessionId": sid, "item": {"id": "a-" + run_id, "seq": 2, "kind": "assistant",
                                                              "data": {"text": "Received."}}})
        return sid

    def read(self, sid, **kwargs):
        from .connected_sessions.model import Capabilities, ContextUsage, ItemsPage, SessionSummary
        return ItemsPage(SessionSummary(id=sid, app="codex", title="scratch", cwd=str(self.folder),
                                        capabilities=Capabilities(continue_session=True, stop=True)), [], ContextUsage())


def _broker(folder: Path):
    from .connected_sessions.broker import ConnectedBroker
    folder.mkdir(parents=True)
    server = Server(folder)
    broker = ConnectedBroker(folder, adapters={"codex": server}, autostart=False)
    broker._last_outside = float("inf")
    return broker, server


def _send(broker, message: str, *, by="night-shift", options=None):
    """One new chat carrying the message. Returns its final state, or "held"."""
    from .connected_sessions.authors import automation, person
    from .connected_sessions.registry import ConnectedError
    options = {"model": "finite-model", "effort": "low", "routing": "off", "attempts": 1, **(options or {})}
    try:
        run = broker.new("codex", str(broker.root), message, uuid.uuid4().hex, options,
                         sender=automation(by) if by else person())
    except ConnectedError as error:
        require(error.code == "brief_held", "unexpected refusal: " + str(error))
        return "held", str(error), None
    identity = run["runId"]
    done = until(lambda: (found := broker.get_run(identity))["state"] in {"completed", "failed", "cancelled", "interrupted",
                                                                        "waiting_approval"} and found)
    if done["state"] != "waiting_approval":
        until(lambda: identity not in broker._live)
    return done["state"], "", identity


def _repeat_brief(base: Path) -> dict:
    """The same brief sent seven times into a hung server."""
    seen = {}
    for label, on in (("before", "0"), ("after", "1")):
        with patch.dict(os.environ, {"NEYVIA_SITUATION_LESSONS": on}):
            broker, server = _broker(base / label)
            try:
                states = [_send(broker, BRIEF)[0] for _ in range(7)]
                seen[label] = {"sent": len(server.sent), "held": states.count("held")}
                if on == "0":
                    require(seen[label] == {"sent": 7, "held": 0}, "with lessons off all seven should go out: " + str(seen[label]))
                    continue
                require(seen[label] == {"sent": 2, "held": 5}, "only the first two should go out: " + str(seen[label]))
                # Learned: a later brief into silence is held after one try, and the person is never held.
                other = BRIEF + " This time the pause menu as well."
                require(_send(broker, other)[0] == "failed", "the first try of a new brief goes out")
                state, why, _ = _send(broker, other)
                require(state == "held" and "Check it answers" in why, "the second try was not held: " + why)
                require(_send(broker, other, by=None)[0] == "failed", "the person's own retry was held")
                # Doing what the lesson says: a one-line message is answered, then the brief goes through.
                server.hung = False
                require(_send(broker, "Are you there?")[0] == "completed", "the check message did not go through")
                require(_send(broker, other)[0] == "completed", "the brief stayed held after the server answered")
                row = lessons.lessons(broker.root)["repeat-brief:codex"]
                require(row["helped"] == 1 and row["failed"] == 0, "the lesson was not counted as helping: " + str(row))
            finally:
                broker.close()
    return seen


def _approval_wait(base: Path) -> dict:
    """A night lost waiting for one click."""
    broker, server = _broker(base / "night")
    try:
        server.hung, server.asks = False, True
        ask = {"permissionMode": "read-only"}
        state, _, run_id = _send(broker, "Keep going on the build overnight and report.", by=None, options=ask)
        require(state == "waiting_approval", "the stand-in did not stop on its approval")
        require(not lessons.lessons(broker.root), "a lesson existed before anything went wrong")
        require("Lesson from" not in server.sent[-1], "words were added with no lesson")
        broker._live[run_id].approval_since = time.time() - 7 * 3600
        server.clicked.set()
        until(lambda: broker.get_run(run_id)["state"] == "completed")
        until(lambda: run_id not in broker._live)
        row = until(lambda: lessons.lessons(broker.root).get("approval-wait:"))
        require("7.0 hours" in row["evidence"], "the lost wait was not recorded: " + str(row))
        # The next unattended run is told before the person leaves, and the agent is told to ask up front.
        server.asks = False
        state, _, again = _send(broker, "Work on the docs overnight while I am asleep.", by=None, options=ask)
        note = broker.get_run(again).get("note") or ""
        require(state == "completed" and "first approval" in note, "the person was not warned: " + note)
        require("Ask for every click up front" in server.sent[-1], "the agent was not told to ask up front")
        _send(broker, "Rename this heading.", by=None, options={"permissionMode": "full-access"})
        require("Lesson from" not in server.sent[-1], "a run that never asks was warned")
        row = lessons.lessons(broker.root)["approval-wait:"]
        require(row["helped"] == 1 and row["failed"] == 0, "the warned run was not counted: " + str(row))
    finally:
        server.clicked.set()
        broker.close()
    return {"warnedNextNight": True, "waitRecordedHours": 7.0}


def _remade_file(base: Path) -> dict:
    """Finished sounds made a second time."""
    from . import earshot_sounds
    root = base / "game"
    root.mkdir(parents=True)
    made = []

    def synth(_root, args, *, timeout=600):
        out = Path(args[args.index("-o") + 1])
        out.write_bytes(b"RIFF" + str(len(made)).encode())
        made.append(out.name)
        return {"sound": "stand-in", "summary": "made"}

    heard = lambda path, use: {"listened": True, "ok": True, "summary": "fine", "findings": 0, "cl": "", "card": None}
    seen = {}
    with patch.object(earshot_sounds, "run_earshot", synth), patch.object(earshot_sounds, "_listen", heard):
        with patch.dict(os.environ, {"NEYVIA_SITUATION_LESSONS": "0"}):
            ask = {"want": "coin pickup", "out": "sounds/coin.wav"}
            earshot_sounds.make(root, root, ask)
            earshot_sounds.make(root, root, ask)
            seen["before"] = len(made)
        made.clear()
        first = earshot_sounds.make(root, root, {"want": "door creak"})
        earshot_sounds.make(root, root, {"want": "door creak"})  # the mistake itself: made twice, and now learned
        require(len(made) == 2 and not first.get("reused"), "the incident did not replay")
        jump = earshot_sounds.make(root, root, {"want": "jump"})
        again = earshot_sounds.make(root, root, {"want": "jump"})
        require(again.get("reused") and again["path"] == jump["path"] and len(made) == 3,
                "a finished sound was made again after the lesson: " + str(made))
        require("reuse it" in again["lesson"], "the lesson did not say why")
        fresh = earshot_sounds.make(root, root, {"want": "jump", "again": True})
        require(not fresh.get("reused") and len(made) == 4, "again=true did not make a new take")
        seen["after"] = {"madeForTwoRequests": 1}
    return seen


def _unseen_done(base: Path) -> dict:
    """Work judged finished by tests while the person found it wrong at first sight."""
    from .turn_loop import TurnLoop
    root = base / "app"
    root.mkdir(parents=True)

    def turn(name: str, *, look: bool = False, text: str = "Done. All tests pass."):
        loop = TurnLoop(root, route="neyvia-native", built_by="neyvia", request="Fix the menu screen", state_root=root)
        require(loop.ready(60), "the turn loop never became ready")

        def call(identity, tool, arguments=None, command=None, work=None, **result):
            start = {"callId": identity, "tool": tool, "input": arguments or {}, "status": "started"}
            if command:
                start["command"] = command
            loop.observe(start)
            if work:
                work()
            loop.observe({"callId": identity, "status": "completed", **result})

        call(name + "-e", "edit", {"path": "Menu.jsx"}, work=lambda: (root / "Menu.jsx").write_text(name, encoding="utf-8"))
        call(name + "-t", "shell", command="node --test Menu.jsx", exitCode=0, output="ok")
        if look:
            call(name + "-l", "screenshot", {"path": "menu.png"})
        back, receipt = loop.finish(text)
        return loop, back

    loop, back = turn("one")
    require(not back or "nobody has looked" not in back, "sent back before anything was learned")
    loop.close()
    lessons.person_said(root, root, "This looks completely broken, the buttons are overlapping.")
    require("unseen-done:" + str(root.resolve()) in lessons.lessons(root), "the person's verdict was not learned")
    loop, back = turn("two")
    require(back and "nobody has looked at Menu.jsx" in back, "tests alone were accepted again: " + str(back))
    loop.close()
    loop, back = turn("three", look=True)
    require(not back or "nobody has looked" not in back, "sent back although the result was looked at")
    loop.close()
    lessons.person_said(root, root, "Great, thanks.")
    row = lessons.lessons(root)["unseen-done:" + str(root.resolve())]
    require(row["used"] == 1 and row["helped"] == 1, "the lesson was not counted: " + str(row))
    return {"testsAloneSentBack": True, "lookedAtAccepted": True}


def _drop_unhelpful(base: Path) -> dict:
    root = base / "drop"
    root.mkdir(parents=True)
    lessons.learn(root, "remade-file", "p", "made twice")
    lessons.outcome(root, "remade-file", "p", False)
    lessons.outcome(root, "remade-file", "p", False)
    row = lessons.lessons(root)["remade-file:p"]
    require(row.get("retired") == "it did not help", "a lesson that failed twice was kept: " + str(row))
    require(lessons.learn(root, "remade-file", "p", "made twice") is None, "a dropped lesson came straight back")
    lessons.learn(root, "approval-wait", "", "waited")
    require(lessons.approval_warning(root, "overnight", "read-only", "r1"), "a fresh lesson was not used")
    lessons.person_said(root, root, "Forget that lesson.")
    require(lessons.approval_warning(root, "overnight", "read-only", "r2") is None, "the person could not drop a lesson")
    lessons.learn(root, "unseen-done", str(root.resolve()), "old", now=time.time() - lessons.EXPIRY - 60)
    require(not lessons.turn_lines(root, root, "Fix the menu screen"), "a lesson unused for 90 days was still used")
    return {"droppedAfterTwoMisses": True, "dropOnRequest": True, "expires": True}


def _quiet(base: Path) -> dict:
    """Words are added only where a lesson matches."""
    root = base / "quiet"
    root.mkdir(parents=True)
    require(lessons.turn_lines(root, root, "Fix the menu screen") == [], "words added with no lesson")
    require(not lessons.path_for(root).exists(), "a file was written for a project with nothing to learn")
    for kind, place in (("unseen-done", str(root.resolve())), ("remade-file", str(root.resolve()))):
        lessons.learn(root, kind, place, "seen")
    require(lessons.turn_lines(root, root, "What does this function return?") == [], "an unrelated question was given words")
    both = lessons.turn_lines(root, root, "Make the sounds and fix the menu screen")
    require(len(both) == 2, "the matching lessons were not both given: " + str(both))
    words = [len(line.split()) for line in both]
    require(max(words) <= 40, "a lesson line is too long: " + str(words))
    return {"wordsWhenNothingMatches": 0, "wordsPerMatchedLesson": words}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    from . import resource_admission as ra, native_resource_profiles as profiles, nightshift_resources as memory
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-lessons-")).resolve() / ("lessons-" + uuid.uuid4().hex[:8])
    base.mkdir(parents=True)
    checks = dict(zip(CONTRACTS, (_repeat_brief, _approval_wait, _remade_file, _unseen_done, _drop_unhelpful, _quiet)))
    limits = dict(profiles.scheduling_limits(), cpuSlots=4, memoryMb=32768, heavySlots=3, minFreeRamMb=2048, minFreeCommitMb=4096)
    enough = {"freeRamGb": 64, "commitFreeGb": 64}
    cases = []
    with ExitStack() as scope:
        scope.enter_context(patch.dict(os.environ, {"NEYVIA_RESOURCE_DIR": str(base / "host-resources"),
                                                    "NEYVIA_TURN_CHECKER": "0", "NEYVIA_MEMORY_CAPTURE": "0",
                                                    "NEYVIA_UI_STATE_ROOT": "", "NEYVIA_SITUATION_LESSONS": "1"}))
        scope.enter_context(patch.object(profiles, "scheduling_limits", lambda: limits))
        scope.enter_context(patch.object(memory, "memory_reading", lambda: enough))
        for identity, check in checks.items():
            if wants(identity):
                cases.append({"id": identity, "contracts": [identity], "ok": True, "observed": check(base / identity.split(".")[1])})
    ra._TERMINAL_SEEN.clear()
    return {"ok": bool(cases), "cases": cases, "contracts": sorted(case["id"] for case in cases),
            "boundary": "a real broker, sound tool and turn loop on scratch folders; the app, the synthesiser and the clock of one "
                        "approval are stand-ins; no model, network or live data"}
