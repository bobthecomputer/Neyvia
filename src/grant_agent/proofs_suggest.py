"""Suggestion contracts checked where the effect happens (neyvia_suggest.propose and Night Shift's feed)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import types
import uuid
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

CONTRACTS = ("suggest.propose.persisted", "suggest.owner.lifecycle", "suggest.nightshift.taken",
             "suggest.nightshift.auto-continues-only", "suggest.card.harness-shapes",
             "suggest.laya.take-approved", "suggest.laya.hold-unless-approved", "suggest.laya.given-bypass",
             "suggest.laya.learns-owner-decisions", "suggest.nightshift.intent-in-brief", "suggest.card.laya-verdict",
             "suggest.completion.contract-carried", "suggest.completion.laya-presort")
LAYA_CONTRACTS = ["suggest.laya.take-approved", "suggest.laya.hold-unless-approved", "suggest.laya.given-bypass",
                  "suggest.laya.learns-owner-decisions", "suggest.nightshift.intent-in-brief"]
_ID = re.compile(r"sug-[0-9a-f]{12}")


def _require(condition, identity, message):
    if not condition:
        raise ValueError(f"Contract {identity}: {message}")


def check_proposed(args, row):
    """A stored suggestion is exactly what the agent sent (trimmed), open, unedited, and findable by its id."""
    identity = "suggest.propose.persisted"
    _require(bool(_ID.fullmatch(str(row.get("id") or ""))), identity, "suggestion id must be sug-<12 hex>")
    for key in ("title", "brief", "why"):
        _require(row.get(key) == str(args.get(key) or "").strip(), identity, f"stored {key} differs from the call")
    _require(row.get("status") == "open" and row.get("edited") is False, identity, "a new suggestion starts open and unedited")
    _require(row.get("autoEligible") is bool(args.get("autoEligible", False)), identity, "autoEligible differs from the call")
    _require(row.get("original") == {"title": row["title"], "brief": row["brief"]}, identity, "original wording must be kept for matching")
    declared = args.get("completionEvidence") or None
    _require((row.get("completionEvidence") is None) == (declared is None) and (declared is None or row["completionEvidence"]["type"] == declared["type"]),
             "suggest.completion.contract-carried", "the stored suggestion keeps the completion contract the agent declared (validated), and only that")


def check_taken(before, after, task, how):
    """A taken suggestion names the Night Shift task it became; that task holds its brief, folder and title, armed."""
    identity = "suggest.nightshift.taken"
    _require(after.get("status") == "taken" and after.get("takenBy") == how, identity, "suggestion must be marked taken by " + how)
    _require(task is not None and after.get("taskId") == task["id"], identity, "taskId must name the created Night Shift task")
    _require(task["prompt"].startswith(before["brief"].rstrip()), identity, "the task prompt must be the suggestion's brief")
    _require(task["title"] == before["title"], identity, "the task keeps the suggestion's title")
    _require(task["status"] != "waiting" or task["armed"] is True, identity, "a waiting suggestion task must be armed")
    _require(how in {"given", "auto"} and (how == "given" or before.get("autoEligible") is True), identity,
             "only given or auto-eligible suggestions are taken")
    _require(how == "given" or (after.get("laya") or {}).get("decision") == "take", "suggest.laya.take-approved",
             "Night Shift takes a suggestion on its own only with LAYA's take recorded on it")



# ---------------------------------------------------------------- the host's self-check (scratch state root, no provider)

REPO = Path(__file__).resolve().parents[2]
MODEL = REPO / "web/src/neyvia/next/nxSuggestionModel.js"


def _refused(identity, message, fn, *args):
    try:
        fn(*args)
    except ValueError:
        return
    raise ValueError(f"Contract {identity}: {message}")


def _lifecycle(root, project):
    """The tool's store, as the owner and the agent use it: validation, replay, edit, dismiss, restore, give, started."""
    from . import neyvia_suggest as s
    from .cl.protocol import Protocol
    from .native_tools import NativeToolRegistry
    persisted, lifecycle = "suggest.propose.persisted", "suggest.owner.lifecycle"
    _refused(persisted, "a call without a title must be refused", s.propose, root, {"brief": "b", "why": "w"})
    _refused(persisted, "unknown fields must be refused", s.propose, root, {"title": "t", "brief": "b", "why": "w", "extra": 1})
    _refused(persisted, "a relative project must be refused", s.propose, root, {"title": "t", "brief": "b", "why": "w", "project": "rel/x"})
    call = {"title": " Fix the flaky timer ", "brief": "Make timer.read stable.\nDone when it reads twice.", "why": "It flickers.",
            "project": str(project), "sessionId": "proof-chat"}
    first = s.propose(root, call)
    _require(first["ok"] and first["providerCalls"] == 0 and list(first)[1] == "suggestionId", persisted,
             "the result must name the id and make no provider call")
    again = s.propose(root, {**call, "title": "Fix the flaky timer"})
    _require(again.get("replayed") and again["suggestionId"] == first["suggestionId"], persisted, "an identical retry must replay, not duplicate")
    row = s.get(root, first["suggestionId"])
    _require(row and row["brief"] == call["brief"].strip(), persisted, "a fresh read must return the stored suggestion")
    described = NativeToolRegistry(root).describe("neyvia.suggest")
    schema = described.get("input_schema") or described.get("inputSchema") or {}
    _require(described.get("mutability_class") == "none" and set(schema.get("required", [])) == {"title", "brief", "why"},
             persisted, "neyvia.suggest must be registered with mutability none and title, brief and why required")
    _require(Protocol._mutating(Protocol.__new__(Protocol), "neyvia.suggest", {}) is False, persisted,
             "CL must not treat a suggestion as a mutation that needs a goal or an approval")

    edited = s.edit(root, row["id"], {"title": "Fix the flaky timer read"}, row["updatedAt"])
    _require(edited["edited"] and edited["title"] == "Fix the flaky timer read" and edited["original"]["title"] == "Fix the flaky timer",
             lifecycle, "an edit must save, mark edited and keep the original wording")
    _refused(lifecycle, "an edit against a stale copy must be refused", s.edit, root, row["id"], {"why": "x"}, row["updatedAt"])
    _require(s.dismiss(root, row["id"])["status"] == "dismissed" and s.get(root, row["id"])["status"] == "dismissed", lifecycle, "dismiss must persist")
    _require(s.restore(root, row["id"])["status"] == "open", lifecycle, "restore must reopen")
    _require(s.give(root, row["id"], {})["status"] == "given" and s.ungive(root, row["id"])["status"] == "open", lifecycle,
             "give and take back must persist")
    started = s.started(root, row["id"], "proof-new-chat")
    _require(started["status"] == "started" and started["chatId"] == "proof-new-chat", lifecycle, "Start must record the chat it became")
    _refused(lifecycle, "a started suggestion cannot be given", s.give, root, row["id"], {})
    _refused(lifecycle, "an unknown take policy must be refused", s.set_policy, root, {"take": "always"})
    return {"suggestion": row["id"], "replayed": True, "states": ["open", "dismissed", "open", "given", "open", "started"]}


class _Broker:
    def __init__(self, root):
        self.root = root

    def add_event_listener(self, listener):
        pass

    def remove_event_listener(self, listener):
        pass

    def get_run(self, run_id):
        raise RuntimeError("the proof broker has no runs")


class _Limits:
    def __init__(self):
        self.listeners = []

    def snapshot(self):
        return {"limits": [], "providers": []}

    def close(self):
        pass


class _Laya:
    """LAYA without a model: the instant episode store records lessons and finds none, System 1 answers what the case set."""

    def __init__(self, default="take"):
        self.default, self.answers, self.calls, self.queried, self.learned = default, [], 0, [], []

    def system1(self, prompt, schema, *, scope, preconditions, timeout_s=2):
        self.calls += 1
        answer = self.answers.pop(0) if self.answers else self.default
        if answer == "unavailable":
            return {"available": False, "reason": "proof: LAYA is off"}
        if answer == "unsure":
            return {"available": True, "answer": "take", "confidence": .5, "escalate": True}
        return {"available": True, "answer": answer, "confidence": .99, "escalate": False}

    def query(self, domain, input, **kwargs):  # laya_instant.Episodes.query
        self.queried.append({"domain": domain, "input": input})
        return {"answer": None, "confidence": 0, "escalate": True, "reason": "no-episodes", "source": "laya-instant"}

    def learn(self, domain, input, label, source, **kwargs):  # laya_instant.Episodes.learn
        self.learned.append({"domain": domain, "input": input, "label": label, "source": source})
        return {"learned": True, "domain": domain}


@contextmanager
def _service(root, laya, backend=None):
    """A real NightShift on the scratch root; its broker, plan-limit reader, thread launches and LAYA are stubbed out."""
    from . import laya_instant, laya_service
    from . import neyvia_suggest as s
    from . import nightshift as n
    from . import neyvia_workspace_tools as w
    launched = []
    limits = _Limits()
    with mock.patch.object(w.WorkspaceTools, "broker", lambda self: _Broker(root)), \
            mock.patch("grant_agent.connected_sessions.live_limits.service_for", lambda _root: limits), \
            mock.patch.object(n.NightShift, "spawn", lambda self, target, args=(), name="nightshift": launched.append(name)), \
            mock.patch.object(laya_service, "system1", laya.system1), \
            mock.patch.object(laya_instant, "store", lambda _root: laya):
        service = n.NightShift(root, None)
        service.bus.put("nightshift.resources", {"holdAtPlanPercent": None, "minFreeGb": None})
        if backend is not None:
            service.backend = backend  # the PC owner whose intent notes count
        try:
            yield service, launched
        finally:
            s.settle(15)
            service.close()
            w.workspace_for(root).close()


def _night_shift(root, project):
    from . import neyvia_suggest as s
    from .nightshift_ledger import period
    with _service(root, _Laya("take")) as (service, launched):
        taken = "suggest.nightshift.taken"
        service.bus.put("nightshift.resources", {"minFreeGb": None, "unknownLimit": "hold"})  # an unread plan limit holds work back
        given = s.propose(root, {"title": "Add a missing manual check", "brief": "Bind an observer check to neyvia.timer.read.",
                                 "why": "Uncovered.", "project": str(project)})["suggestion"]
        s.give(root, given["id"], {"harness": "claude-code", "permissionMode": "workspace-write", "mode": "night"})
        service.dispatch()
        task = service.get(s.task_id(given["id"]))
        after = s.get(root, given["id"])
        _require(task is not None and after["taskId"] == task["id"] and Path(task["folder"]) == project.resolve()
                 and task["harness"] == "claude-code", taken, "a given suggestion must become a task in its folder with the chosen harness")
        _require(task["status"] == "waiting" and any(said in str(task.get("reason")) for said in ("Holding", "cannot see how much of your"))
                 and not any(name.startswith("nightshift-suggest") for name in launched), taken,
                 "admission (here: unavailable plan limits) must still decide when it runs")
        service.dispatch()
        _require(sum(1 for row in service.tasks() if row["id"] == task["id"]) == 1, taken, "taking must be idempotent")
        folderless = s.propose(root, {"title": "Folderless", "brief": "Do x.", "why": "y"})["suggestion"]
        s.give(root, folderless["id"], {})
        service.dispatch()
        waiting = s.get(root, folderless["id"])
        _require(waiting["status"] == "given" and waiting.get("nightShiftError"), taken, "a folderless suggestion must wait with a reason")

        auto_rule = "suggest.nightshift.auto-continues-only"
        auto = s.propose(root, {"title": "Tidy imports", "brief": "Remove unused imports.", "why": "Noise.",
                                "project": str(project), "autoEligible": True})["suggestion"]
        plain = s.propose(root, {"title": "Needs Paul", "brief": "Decide x.", "why": "A decision.", "project": str(project)})["suggestion"]
        s.dismiss(root, folderless["id"])
        for row in service.tasks():
            if row["status"] == "waiting":
                service.block(row["id"], "proof: cleared")
        service.dispatch()
        _require(s.get(root, auto["id"])["status"] == "open", auto_rule, "an auto-eligible suggestion must never start a night")
        with service.connect() as db:
            db.execute("INSERT INTO attempts(run_id,task,night_id,harness,started,finished,elapsed) VALUES(?,?,?,?,?,?,0)",
                       ("proof-run", task["id"], period(service)["nightId"], "codex", "2026-10-13T20:00:00Z", "2026-10-13T20:10:00Z"))
        service.dispatch()
        _require(s.get(root, auto["id"])["status"] == "open", auto_rule, "it must not be taken while admission would hold it")
        service.bus.put("nightshift.resources", {"holdAtPlanPercent": None, "minFreeGb": None})
        service.dispatch()
        auto_after = s.get(root, auto["id"])
        _require(auto_after["status"] == "taken" and auto_after["takenBy"] == "auto", auto_rule, "a live night with room must take it")
        _require(s.get(root, plain["id"])["status"] == "open", auto_rule, "a suggestion not marked safe is never taken on its own")
        _require(any(name.startswith("nightshift-suggest-") for name in launched), auto_rule, "the dispatcher must admit the taken task")
        s.set_policy(root, {"take": "given"})
        later = s.propose(root, {"title": "Second", "brief": "x", "why": "y", "project": str(project), "autoEligible": True})["suggestion"]
        with service.connect() as db:
            db.execute("UPDATE tasks SET status='blocked',armed=0 WHERE status IN ('waiting','running')")
        service.dispatch()
        _require(s.get(root, later["id"])["status"] == "open", auto_rule, "take=given must leave auto-eligible suggestions alone")
        queue = service.request("suggestions", {"op": "queue"}, "POST")
        _require(any(row["id"] == given["id"] and row["task"]["status"] for row in queue["taken"]), taken,
                 "the queue must list taken suggestions with their task state")
        return {"given": task["id"], "auto": auto_after["taskId"], "launched": [name for name in launched if "suggest" in name]}


def _laya(base, project):
    """LAYA between Night Shift and the agents' suggestions: take on take, hold otherwise, owner decisions bypass and teach,
    and the owner's intent rides in the armed brief. Its own state root, so earlier cases' suggestions stay out."""
    from . import neyvia_suggest as s
    from .cue_memory import CueMemoryStore, MemoryContext
    from .neyvia_intent_plan import publish_plan
    from .nightshift_ledger import period
    take, hold, bypass = "suggest.laya.take-approved", "suggest.laya.hold-unless-approved", "suggest.laya.given-bypass"
    learns, intent_rule = "suggest.laya.learns-owner-decisions", "suggest.nightshift.intent-in-brief"
    root = (base / ("laya-" + uuid.uuid4().hex[:8])).resolve()
    root.mkdir(parents=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    laya = _Laya("hold")
    try:
        for owner, key, content in (("paul", "chat-speed", "The chat screen must stay fast; never trade speed for features."),
                                    ("guest", "guest-rewrite", "Rewrite everything in Rust.")):
            CueMemoryStore(MemoryContext(root, owner, project, source_kind="user_action", explicit_write=True)).mutate(
                "remember", {"requestId": "proof-" + key, "key": key, "content": content, "kind": "intent"})
        publish_plan(root, {"sessionId": "proof-origin", "plan": [{"step": "Make Night Shift keep to my intent", "status": "in_progress"},
                                                                  {"step": "Check the ask-question card", "status": "pending"}]})
        with _service(root, laya, types.SimpleNamespace(root=root, username="Paul")) as (service, _launched):
            def propose(title, **extra):
                return s.propose(root, {"title": title, "brief": title + ". Change src/grant_agent/neyvia_suggest.py. Done when it works.",
                                        "why": "Proof.", "project": str(project), "sessionId": "proof-origin", **extra})["suggestion"]

            def clear():
                with service.connect() as db:
                    db.execute("UPDATE tasks SET status='blocked',armed=0 WHERE status IN ('waiting','running')")
                    db.execute("DELETE FROM locks")

            # Given by the owner: taken without asking LAYA, even while LAYA would hold everything.
            given = propose("Given by the owner")
            s.give(root, given["id"], {"mode": "night"})
            service.dispatch()
            given_after, given_task = s.get(root, given["id"]), service.get(s.task_id(given["id"]))
            _require(given_after["status"] == "taken" and given_after["takenBy"] == "given" and laya.calls == 0
                     and not laya.queried and not given_after.get("laya"), bypass, "a given suggestion must be taken without a LAYA decision")
            prompt = given_task["prompt"]
            _require(prompt.startswith(given["brief"]) and s.INTENT_HEADING in prompt and "never trade speed for features" in prompt
                     and "Rust" not in prompt and s.ASKS_HEADING in prompt and "- Make Night Shift keep to my intent" in prompt
                     and "- Check the ask-question card" in prompt, intent_rule,
                     "the armed brief must carry the owner's intent notes (not another account's) and the originating chat's asks")
            clear()

            # A live night with room: four auto-eligible suggestions, LAYA holds, is unsure, is off, then approves.
            with service.connect() as db:
                db.execute("INSERT INTO attempts(run_id,task,night_id,harness,started,finished,elapsed) VALUES(?,?,?,?,?,?,0)",
                           ("proof-laya-run", given_task["id"], period(service)["nightId"], "codex", "2026-10-14T20:00:00Z", "2026-10-14T20:10:00Z"))
            service.bus.put("nightshift.resources", {"holdAtPlanPercent": None, "minFreeGb": None})
            autos = [propose(name, autoEligible=True) for name in ("Held one", "Unsure one", "Unavailable one", "Approved one")]
            laya.answers = ["hold", "unsure", "unavailable"]
            service.dispatch()
            rows = [s.get(root, row["id"]) for row in autos]
            _require([(row.get("layaHold") or {}).get("why") for row in rows[:3]] == ["held", "unsure", "unavailable"]
                     and [row["layaHold"]["label"] for row in rows[:3]] == ["held by LAYA", "LAYA unsure", "LAYA unavailable"]
                     and all(row["status"] == "open" and service.get(s.task_id(row["id"])) is None for row in rows), hold,
                     "LAYA hold, escalate and unavailable must each leave the suggestion open, untaken, with the reason")
            _require(laya.calls == 3 and not rows[3].get("layaHold"), hold, "one pass asks LAYA at most three times and never stops the loop")
            observed = laya.queried[0]
            _require(observed["domain"] == s.LAYA_DOMAIN and observed["input"] == s.laya_observation(service, autos[0], s.policy(root))
                     and "never trade speed for features" in json.dumps(observed["input"]) and "Rust" not in json.dumps(observed["input"])
                     and "src/grant_agent/neyvia_suggest.py" in observed["input"]["context"]["suggestion"]["areas"], intent_rule,
                     "LAYA must see the suggestion, the files it names, the owner's intent notes and the chat's asks")
            laya.default = "take"
            service.dispatch()
            approved = s.get(root, autos[3]["id"])
            _require(approved["status"] == "taken" and approved["takenBy"] == "auto" and approved["laya"]["decision"] == "take"
                     and approved["laya"]["route"] == "laya" and laya.calls == 4, take,
                     "a confident LAYA take must let Night Shift take it, with the verdict recorded")
            _require(s.INTENT_HEADING in service.get(approved["taskId"])["prompt"], intent_rule, "an auto-taken task carries the intent too")
            _require(all(s.get(root, row["id"])["status"] == "open" for row in autos[:3]), hold,
                     "a held suggestion waits for the owner; unsure and unavailable ones are not asked again at once")
            clear()
            edited = s.edit(root, autos[0]["id"], {"why": "Proof, reworded."})
            laya.answers = ["hold"]
            service.dispatch()
            _require(edited.get("layaHold") is None and laya.calls == 5 and s.get(root, autos[0]["id"])["layaHold"]["why"] == "held", hold,
                     "an edit clears LAYA's hold so the reworded suggestion is asked again")

            # The owner's Start, Give and Dismiss teach LAYA take, take and hold, on the observation triage asks with.
            s.settle(15)
            lessons_from = len(laya.learned)
            started, gave, dismissed = (propose(name) for name in ("Started by the owner", "Given later", "Dismissed by the owner"))
            service.request("suggestions", {"op": "started", "id": started["id"], "chatId": "proof-new-chat"}, "POST")
            service.request("suggestions", {"op": "give", "id": gave["id"]}, "POST")
            service.request("suggestions", {"op": "dismiss", "id": dismissed["id"]}, "POST")
            _require(s.settle(15), learns, "learning must finish in the background")
            lessons = {row["source"]: row for row in laya.learned[lessons_from:]}
            expected = {"suggestion-owner:" + started["id"]: "take", "suggestion-owner:" + gave["id"]: "take",
                        "suggestion-owner:" + dismissed["id"]: "hold"}
            _require({key: (lessons.get(key) or {}).get("label") for key in expected} == expected, learns,
                     "Start and Give must teach take, Dismiss hold")
            _require(all(lessons[key]["domain"] == s.LAYA_DOMAIN and set(lessons[key]["input"]) == {"question", "context", "options"}
                         and lessons[key]["input"]["options"] == ["take", "hold"] for key in expected), learns,
                     "a lesson must use triage's domain and observation shape so it answers the same question")
            _require(s.backfill(service).get("skipped") is True, learns, "the history backfill runs once (the first feed already ran it)")
            with s._connect(root) as db:
                db.execute("DELETE FROM meta WHERE key='laya-backfill'")
            labels = {row["id"]: row["label"] for row in s.backfill(service)["taught"]}
            _require(labels.get(given["id"]) == "take" and labels.get(started["id"]) == "take" and labels.get(gave["id"]) == "take"
                     and labels.get(dismissed["id"]) == "hold" and approved["id"] not in labels and autos[0]["id"] not in labels, learns,
                     "the backfill must teach the owner's past decisions only (given, started, dismissed), never Night Shift's own takes")
            _require(s.backfill(service).get("skipped") is True, learns, "a finished backfill is not repeated")
            return {"systemOneCalls": laya.calls, "holds": [row["layaHold"]["why"] for row in rows[:3]], "approved": approved["taskId"],
                    "lessons": sorted(expected.values()), "backfilled": len(labels)}
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous


_CARD_SCRIPT = r"""
const { suggestionCall, suggestionCalls } = await import(process.argv[1]);
const at = "2026-10-13T20:00:00Z";
const args = { title: "Bind a check", brief: "Goal: x.\nDone when y.", why: "Uncovered." };
const tool = (name, input, output, extra = {}) => ({ id: name, kind: "tool", at, data: { name, input: JSON.stringify(input), status: "ok", output, ...extra } });
const items = [
  tool("mcp__neyvia__suggest", args, JSON.stringify({ ok: true, suggestionId: "sug-aaaaaaaaaaa1" })),
  tool("neyvia.suggest", args, '{"ok": true, "suggestionId": "sug-bbbbbbbbbbb2", "suggestion": {"title": "Bi', { server: "neyvia", tool: "suggest" }),
  tool("neyvia_native_call", { tool_id: "neyvia.suggest", arguments_json: JSON.stringify(args) }, '{"ok":true,"result":{"suggestionId":"sug-ccccccccccc3"}}'),
  { id: "cut", kind: "tool", at, data: { name: "neyvia_native_call", status: "ok", output: "",
    input: JSON.stringify({ tool_id: "neyvia.suggest", arguments_json: JSON.stringify(args) }).slice(0, 80) } },
  { ...tool("neyvia.suggest", args, "boom"), id: "failed", data: { ...tool("neyvia.suggest", args, "boom").data, status: "error" } },
  tool("neyvia_native_call", { tool_id: "neyvia.timer.read", arguments_json: "{}" }, "{}"),
  tool("shell", { command: "echo suggest" }, "suggest"),
];
const calls = items.map(suggestionCall);
const block = suggestionCalls({ type: "tools", items });
console.log(JSON.stringify({ calls, block: block.map(entry => entry.item.id) }));
"""


def _card_shapes():
    identity = "suggest.card.harness-shapes"
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["node", "--input-type=module", "-e", _CARD_SCRIPT, MODEL.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    _require(done.returncode == 0, identity, "the card model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    calls = seen["calls"]
    _require([call and call["id"] for call in calls[:3]] == ["sug-aaaaaaaaaaa1", "sug-bbbbbbbbbbb2", "sug-ccccccccccc3"], identity,
             "Claude Code, Codex MCP and Neyvia Native calls must each find their saved suggestion by id")
    _require(all(call["title"] == "Bind a check" and call["why"] == "Uncovered." and call["brief"].startswith("Goal") for call in calls[:3]),
             identity, "each harness shape must read the call's own title, why and brief")
    _require(calls[3] is not None and calls[3]["title"] == "Bind a check" and calls[3]["id"] == "", identity,
             "a shortened Native call must still show its leading fields")
    _require(calls[4:] == [None, None, None], identity, "failed calls, other Native tools and unrelated tools must not become cards")
    _require(seen["block"] == ["mcp__neyvia__suggest", "neyvia.suggest", "neyvia_native_call", "cut"], identity,
             "a block of tool calls must yield one card per suggest call, in order")
    return {"shapes": 3, "shortened": True, "ignored": 3}


_VERDICT_SCRIPT = r"""
const { layaText } = await import(process.argv[1]);
const rows = [
  { status: "taken", takenBy: "auto", laya: { decision: "take" } },
  { status: "open", autoEligible: true, layaHold: { why: "held" } },
  { status: "open", autoEligible: true, layaHold: { why: "unsure" } },
  { status: "open", autoEligible: true, layaHold: { why: "unavailable" } },
  { status: "taken", takenBy: "given" },
  { status: "open", autoEligible: true },
  { status: "given", layaHold: { why: "held" } },
  { status: "open", autoEligible: false, layaHold: { why: "unavailable" } },
  { status: "open", layaHold: { why: "unknown" } },
  { status: "open", layaHold: "unreadable" },
];
console.log(JSON.stringify(rows.map(layaText)));
"""


def _manual_check(base):
    """The suggest manual's check observes the stored suggestion by replaying the same call: no second row, the id the
    procedure saved, open and unedited with the agent's own title and brief."""
    from . import neyvia_suggest as s
    from .manual_check_proof import evaluate, require
    root = base / "manual-check"
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)  # the store follows the state root: its own, not the suite's
    try:
        return _manual_check_in(root)
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous


def _manual_check_in(root):
    from . import neyvia_suggest as s
    from .manual_check_proof import evaluate, require
    inputs = {"title": "Tidy the cache", "brief": "Remove stale rows; done when none is older than 7 days.", "why": "It grows.", "autoEligible": False}
    made = s.propose(root, {key: inputs[key] for key in ("title", "brief", "why")})
    replay = s.propose(root, {key: inputs[key] for key in ("title", "brief", "why")})
    assert replay["suggestionId"] == made["suggestionId"] and len(s.suggestions(root, limit=10)) == 1, "the observer's replay must not add a row"
    proof = require("suggest", "overview", "suggested", replay, inputs=inputs, results={"suggestion": made}, tool="neyvia.suggest",
                    args={key: inputs[key] for key in ("title", "brief", "why")},
                    misses=[made, {**replay, "suggestionId": "sug-000000000000"}, {**replay, "providerCalls": 1}])
    s.dismiss(root, made["suggestionId"])
    dismissed = s.propose(root, {key: inputs[key] for key in ("title", "brief", "why")})
    assert not evaluate("suggest", "overview", "suggested", dismissed, inputs=inputs, results={"suggestion": made})["passed"], "a dismissed suggestion is not the goal"
    return {**proof, "dismissedFails": True}


def _card_verdict():
    identity = "suggest.card.laya-verdict"
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["node", "--input-type=module", "-e", _VERDICT_SCRIPT, MODEL.as_uri()], cwd=REPO, capture_output=True,
                          text=True, encoding="utf-8", timeout=60, **hidden_windows_subprocess_kwargs())
    _require(done.returncode == 0, identity, "the card model must load under node: " + done.stderr[-400:])
    seen = json.loads(done.stdout)
    _require(seen[0] and seen[0]["label"] == "LAYA approved for tonight", identity, "an auto take shows LAYA approved for tonight")
    notes = [entry and entry["note"] for entry in seen[1:4]]
    _require(all(note and note.startswith("LAYA held this for you: ") for note in notes) and len(set(notes)) == 3, identity,
             "held, unsure and unavailable each say LAYA held it for you, with their own reason")
    _require(seen[4:7] == [None, None, None], identity, "given, undecided and no-longer-open suggestions show no LAYA verdict")
    _require(seen[7] == seen[3], identity, "a held owner-only suggestion shows the same saved reason as an auto-eligible one")
    _require(all(entry and "saved reason can't be read" in entry["note"] for entry in seen[8:]), identity,
             "unreadable saved holds stay visible without inventing a reason")
    return {"approved": seen[0]["label"], "held": notes}


COMPLETION_CONTRACTS = ["suggest.completion.contract-carried", "suggest.completion.laya-presort"]


def _completion(base):
    """B4: a proposing agent declares how done is verified; the Night Shift task carries it and verifies (or refuses) on its
    own. Without one, LAYA pre-sorts the worker's report against the brief, both ways. A real NightShift on a scratch root,
    its broker, thread launches and LAYA stubbed (proofs_nightshift_loop's seams); nothing calls a model."""
    from . import neyvia_suggest as s
    from . import nightshift_recap as rc
    from .proofs_nightshift_loop import _Laya, _run_launches, _service as night_service
    carried, presort = COMPLETION_CONTRACTS
    root = (base / ("completion-" + uuid.uuid4().hex[:6])).resolve()
    project = root / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(root)
    laya = _Laya("verified")
    try:
        with night_service(root, laya) as (service, broker, launched, _laya):
            def propose(title, evidence=None):
                args = {"title": title, "brief": title + ". Write the result and report what changed.", "why": "Proof.", "project": str(project)}
                return s.propose(root, {**args, **({"completionEvidence": evidence} if evidence is not None else {})})["suggestion"]

            def run(suggestion, *, write=None, report=None):
                """Give it to Night Shift, let the worker run, optionally write a file and leave a report, then finish."""
                s.give(root, suggestion["id"], {"harness": "codex", "permissionMode": "workspace-write"})
                service.dispatch()
                identity = s.task_id(suggestion["id"])
                _require(_run_launches(service, launched) == [identity], carried, "the given suggestion's task launches: " + identity)
                task = service.get(identity)
                if write:
                    (project / write[0]).parent.mkdir(parents=True, exist_ok=True)
                    (project / write[0]).write_text(write[1], encoding="utf-8")
                if report is not None:
                    broker.items[broker.runs[task["runId"]]["sessionId"]] = [
                        {"kind": "tool", "at": "2026-10-15T01:05:00Z", "data": {"name": "Edit", "input": json.dumps({"file_path": "src/app.py"}), "status": "ok"}},
                        {"kind": "assistant", "at": "2026-10-15T01:06:00Z", "data": {"text": report}}]
                service.finish_run(broker.finish(task["runId"], "completed"))
                return service.get(identity)

            # 1. the declared contract is validated when the agent proposes it
            for bad, why in (({"type": "file", "path": "../outside.md"}, "a path that leaves the project"),
                             ({"type": "file", "path": "C:/elsewhere.md"}, "an absolute path"),
                             ({"type": "contracts", "area": "suggest", "contracts": ["suggest.no-such-contract"]}, "an unknown contract id"),
                             ({"type": "screenshot", "path": "x.png"}, "an unknown kind"),
                             ({"type": "file", "path": "a.md", "verifier": "me"}, "an unknown field"),
                             ({"type": "result", "condition": "neyvia.nightshift.task(id="}, "a condition that is not a CL goal"),
                             ({"type": "result", "condition": "neyvia.nightshift.create(prompt='x')['id'] == 'x'"}, "a condition that writes")):
                _refused(carried, "propose must refuse " + why, s.propose, root,
                         {"title": "Bad " + why, "brief": "x", "why": "y", "project": str(project), "completionEvidence": bad})
            readable = propose("Readable result", {"type": "result", "condition": "neyvia.nightshift.task(id='x')['status'] == 'done'"})
            _require(readable["completionEvidence"]["type"] == "result", carried, "a condition over read-only tools is accepted")
            contracts = propose("Contract bound", {"type": "contracts", "area": "suggest", "contracts": ["suggest.card.laya-verdict", "suggest.card.laya-verdict"]})
            _require(contracts["completionEvidence"] == {"type": "contracts", "area": "suggest", "contracts": ["suggest.card.laya-verdict"]}, carried,
                     "a contracts completion is stored normalised (the area's manifest knows the id)")
            args = s.task_args(contracts, s.policy(root))
            _require(args["completionEvidence"] == contracts["completionEvidence"] and s.DONE_HEADING in args["prompt"]
                     and "--area-worker suggest" in args["prompt"], carried, "the task it becomes carries the contract and states it to the worker")
            _refused(carried, "an edit with a bad contract is refused", s.edit, root, contracts["id"], {"completionEvidence": {"type": "commit", "paths": []}})
            cleared = s.edit(root, readable["id"], {"completionEvidence": None})
            _require(cleared["completionEvidence"] is None, carried, "the owner can remove the contract from the card")
            s.dismiss(root, readable["id"])
            s.dismiss(root, contracts["id"])

            # 2. a tick that verifies: the worker writes the declared file with the declared content
            good = propose("Write the report", {"type": "file", "path": "out/report.md", "contains": "DONE"})
            # the manual's propose-verifiable-follow-up check observes the stored contract by replaying the call
            from copy import deepcopy
            from .manual_check_proof import require
            inputs = {"title": good["title"], "brief": good["brief"], "why": good["why"], "completionEvidence": good["completionEvidence"]}
            replay = s.propose(root, {key: inputs[key] for key in ("title", "brief", "why")})
            plain_replay, other_replay = deepcopy(replay), deepcopy(replay)
            plain_replay["suggestion"]["completionEvidence"] = None
            other_replay["suggestion"]["completionEvidence"] = {"type": "file", "path": "out/other.md"}
            checked = require("suggest", "overview", "suggested-verifiable", replay, inputs=inputs, results={"suggestion": {"suggestionId": good["id"]}},
                              tool="neyvia.suggest", args={key: inputs[key] for key in ("title", "brief", "why")},
                              misses=[plain_replay, other_replay, {**replay, "suggestionId": "sug-000000000000"}])
            done = run(good, write=("out/report.md", "# Report\nDONE\n"), report="Wrote out/report.md.")
            _require(done["status"] == "done" and done["completionEvidence"] == {"type": "file", "path": "out/report.md", "contains": "DONE"}
                     and done["evidence"]["type"] == "file" and done["evidence"]["verified"] is True
                     and done["evidence"]["path"] == str((project / "out/report.md").resolve()), carried,
                     "the declared file, changed by this attempt with the declared content, completes the task as verified evidence")
            _require(s.get(root, good["id"])["taskId"] == done["id"] and laya.calls == 0, carried,
                     "a declared contract decides alone: LAYA is not asked")

            # 3. a tick that refuses: the worker reports success but never writes the declared file
            bad = propose("Write the missing file", {"type": "file", "path": "out/missing.md", "contains": "DONE"})
            refused = run(bad, report="All done, everything works.")
            _require(refused["status"] == "needs_review" and refused["evidence"] is None
                     and refused["reason"].startswith("Completion evidence rejected: Evidence file does not exist"), carried,
                     "a worker's claim without the declared output needs review naming why: " + str(refused.get("reason"))[:160])
            _refused(carried, "an agent cannot tick it with another kind of evidence", service.tick, refused["id"], {"type": "commit", "hash": "abc1234"})
            _refused(carried, "nobody can submit LAYA's pre-sort as evidence", service.tick, refused["id"],
                     {"type": "run", "runId": refused["runId"], "evidence": {"type": "laya", "decision": "verified"}})

            # 4. no completion contract: LAYA pre-sorts the worker's report against the brief, both ways
            plain = propose("Tidy the loader")
            _require(s.NO_CONTRACT_NOTE in s.task_args(plain, s.policy(root))["prompt"], presort, "without a contract the worker is asked for a plain report")
            accepted = run(plain, report="Tidied the loader in src/app.py: removed the dead branch; nothing left undone.")
            evidence = accepted.get("evidence") or {}
            _require(accepted["status"] == "needs_review" and not evidence and accepted["laya"]["decision"] == "verified"
                     and accepted["laya"]["advisory"] == "owner" and laya.calls == 1, presort,
                     "NEGATIVE: a confident report classification never verifies the outcome or completes a task")
            laya.answers = ["needs_owner"]
            doubted = run(propose("Rework the cache"), report="Started on the cache; ran out of time, the eviction is still missing.")
            verdict = doubted.get("laya") or {}
            _require(doubted["status"] == "needs_review" and verdict.get("decision") == "needs_owner" and verdict.get("why") == "needs_owner"
                     and verdict.get("route") == "laya" and "does not show that everything you asked for is done" in verdict["reason"]
                     and laya.calls == 2, presort, "LAYA needs_owner leaves it needing review with LAYA's verdict and reason on the task")
            laya.answers = ["unavailable"]
            dark = run(propose("Rename the flag"), report="Renamed it.")
            _require(dark["status"] == "needs_review" and dark["laya"]["why"] == "unavailable" and "could not read its report" in dark["laya"]["reason"], presort,
                     "an unavailable LAYA never completes a task: it needs review and says so")
            silent = run(propose("Say nothing"), report=None)
            _require(silent["status"] == "needs_review" and silent["laya"]["why"] == "no-report" and laya.calls == 3, presort,
                     "a run that left no report is not sent to LAYA and needs the owner")
            recap = rc.build(service, {"since": "2000-01-01T00:00:00Z"})
            _require(recap["counts"]["layaAccepted"] == 0 and recap["counts"]["verified"] == 1 and recap["counts"]["needsReview"] == 5
                     and "Nobody checked" in recap["text"], presort,
                     "report classifications stay in review; only observed outcome checks count as verified")
            review = {row["id"]: row for row in recap["needsYou"] if row["kind"] == "review"}
            _require(review[doubted["id"]]["laya"]["decision"] == "needs_owner", presort, "the recap's needs-you row carries LAYA's verdict")
            return {"verified": done["id"], "refused": refused["reason"][:90], "layaAccepted": accepted["id"], "manualCheck": checked,
                    "layaHeld": [doubted["laya"]["why"], dark["laya"]["why"], silent["laya"]["why"]], "layaCalls": laya.calls}
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-suggest-")) / "suggest").resolve()
    project = base / "project"
    (project / ".git").mkdir(parents=True, exist_ok=True)
    previous = os.environ.get("NEYVIA_UI_STATE_ROOT")
    os.environ["NEYVIA_UI_STATE_ROOT"] = str(base)
    cases = []
    try:
        if wants(["suggest.propose.persisted", "suggest.owner.lifecycle"]):
            cases.append({"id": "suggest.store", "contracts": ["suggest.propose.persisted", "suggest.owner.lifecycle"], "ok": True,
                          "observed": _lifecycle(base, project)})
        if wants(["suggest.nightshift.taken", "suggest.nightshift.auto-continues-only"]):
            cases.append({"id": "suggest.nightshift", "contracts": ["suggest.nightshift.taken", "suggest.nightshift.auto-continues-only"],
                          "ok": True, "observed": _night_shift(base, project)})
        if wants("suggest.card.harness-shapes"):
            cases.append({"id": "suggest.card", "contracts": ["suggest.card.harness-shapes"], "ok": True, "observed": _card_shapes()})
        if wants(LAYA_CONTRACTS):
            cases.append({"id": "suggest.laya", "contracts": list(LAYA_CONTRACTS), "ok": True, "observed": _laya(base, project)})
        if wants("suggest.manual.check-observes-stored"):
            cases.append({"id": "suggest.manual", "contracts": ["suggest.manual.check-observes-stored"], "ok": True, "observed": _manual_check(base)})
        if wants("suggest.card.laya-verdict"):
            cases.append({"id": "suggest.card.laya", "contracts": ["suggest.card.laya-verdict"], "ok": True, "observed": _card_verdict()})
        if wants(COMPLETION_CONTRACTS):
            cases.append({"id": "suggest.completion", "contracts": list(COMPLETION_CONTRACTS), "ok": True, "observed": _completion(base)})
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_UI_STATE_ROOT", None)
        else:
            os.environ["NEYVIA_UI_STATE_ROOT"] = previous
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]})}
