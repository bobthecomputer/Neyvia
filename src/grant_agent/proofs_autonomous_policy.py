"""CL contracts for availability policy; real provider journeys are separate receipts."""
from .autonomous_policy import prepare, prompt

CONTRACTS = ("autonomy.mode.availability", "autonomy.mode.legacy", "autonomy.mode.launch", "autonomy.next.move")


def self_check(scratch=None):
    from .contract_gate import wants
    cases = []
    if wants(CONTRACTS[0]):
        day = prepare({"mode": "autonomous"})
        night = prepare({"mode": "night"})
        assert "notBefore" not in day and night["notBefore"]
        day_prompt = prompt({**day, "prompt": "Original task"})
        night_prompt = prompt({**night, "prompt": "Original task"})
        assert "Needs you" in day_prompt and "asleep" not in day_prompt
        assert "owner is asleep" in night_prompt and "morning" in night_prompt
        try:
            prepare({"mode": "maybe"})
        except ValueError:
            pass
        else:
            raise AssertionError("Unknown availability must be refused")
        cases.append({"id": CONTRACTS[0], "contracts": [CONTRACTS[0]], "ok": True,
                      "observed": {"day": day, "night": night, "dayPrompt": day_prompt, "nightPrompt": night_prompt, "invalidModeRefused": True}})
    if wants(CONTRACTS[1]):
        assert prompt({"prompt": "Saved legacy instructions"}) == "Saved legacy instructions"
        cases.append({"id": CONTRACTS[1], "contracts": [CONTRACTS[1]], "ok": True, "observed": {"legacyPromptUnchanged": True}})
    if wants(CONTRACTS[2]):
        cases.append(launch_case(scratch))
    if wants(CONTRACTS[3]):
        cases.append(next_move_case(scratch))
    return {"ok": bool(cases), "cases": cases, "contracts": [c for case in cases for c in case["contracts"]]}


def launch_case(scratch):
    import json
    import tempfile
    from datetime import datetime
    from pathlib import Path
    from unittest.mock import patch
    from . import autonomous_policy as policy
    from .nightshift_resume import resume_run
    from .proofs_nightshift_loop import _service, _run_launches
    class Clock(datetime):
        hour_now = 12
        @classmethod
        def now(cls, tz=None):
            value = datetime.now().astimezone().replace(hour=cls.hour_now, minute=0, second=0, microsecond=0)
            return value.astimezone(tz) if tz else value
    if scratch:
        Path(scratch).mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="mode-launch-", dir=scratch) as directory, patch.object(policy, "datetime", Clock):
        root = Path(directory)
        root.mkdir(exist_ok=True)
        folders = [root / name for name in ("day", "night", "continued", "legacy")]
        for folder in folders: folder.mkdir()
        with _service(root) as (service, broker, launches, _):
            day = service.create({"id": "day", "prompt": "Ask which colour the owner wants.", "folder": str(folders[0]), "harness": "claude-code", "mode": "autonomous"})
            night = service.create({"id": "night", "prompt": "Keep blocked work for morning.", "folder": str(folders[1]), "harness": "codex", "mode": "night"})
            service.start(["day", "night"])
            assert _run_launches(service, launches) == ["day"]
            assert "owner is available" in broker.calls[0]["message"] and "asleep" not in broker.calls[0]["message"]
            assert broker.calls[0]["options"]["toolScope"] == {"name": "read-only", "preserveModel": True}
            from .connected_sessions.tool_scope import permission_mode
            assert permission_mode("claude-code", broker.calls[0]["options"]["toolScope"]) == "dontAsk"
            assert "23:00" in service.get("night")["reason"] and not any(call.get("cwd") == str(folders[1]) for call in broker.calls)
            Clock.hour_now = 23
            service.dispatch(); assert _run_launches(service, launches) == ["night"]
            assert "owner is asleep" in broker.calls[-1]["message"]
            resume_run(service, {**day, "runId": "retry-day", "resume": {"sessionId": "saved-day"}}, {})
            assert broker.calls[-1]["kind"] == "send" and "owner is available" in broker.calls[-1]["message"]
            continued = service.create({"id": "continued", "prompt": "Continue the task.", "folder": str(folders[2]), "mode": "autonomous"})
            legacy = service.create({"id": "legacy", "prompt": "Saved original instructions", "folder": str(folders[3])})
            with service.connect() as db:
                db.execute("UPDATE tasks SET body=? WHERE id='continued'", (json.dumps({**continued, "continueChat": {"sessionId": "original-chat"}}),))
                db.execute("UPDATE tasks SET body=? WHERE id='legacy'", (json.dumps({k:v for k,v in legacy.items() if k != "mode"}),))
            edited = service.edit("legacy", {"title": "A better title"}, legacy["updatedAt"])
            assert "mode" not in edited and prompt(edited) == "Saved original instructions"
            service.start(["continued", "legacy"]); _run_launches(service, launches)
            assert any(c["kind"] == "send" and c["sessionId"] == "original-chat" and "owner is available" in c["message"] for c in broker.calls)
            assert broker.calls[-1]["message"] == "Saved original instructions"
            return {"id": CONTRACTS[2], "contracts": [CONTRACTS[2]], "ok": True,
                    "observed": {"nightHeldAtNoon": True, "nightLaunchedAt23": True, "dayCanAsk": True,
                    "newContinuationAndRetryPolicies": [c["message"] for c in broker.calls], "legacyEditKeepsPrompt": True,
                    "brokerSeam": "established CL stand-in; no real model claimed"}}


def next_move_case(scratch):
    import tempfile
    from pathlib import Path
    from .local_caller import decides_for_person
    from .what_next import command, step
    with tempfile.TemporaryDirectory(prefix="next-move-", dir=scratch) as directory:
        root = Path(directory)

        def move(plan=None, person="here", findings=(), **args):
            return step(root, {"asked": "Add a dark mode", **args}, known={"findings": list(findings), "mark": "m1"},
                        plan=plan, person=person)

        order = [move(unproven=["the dark settings page"], open=["a switch"])["move"], move(open=["a switch"], better=["x"])["move"],
                 move(missed="follow the system setting.", better=["x"])["move"], move(doubt="do charts change too")["move"],
                 move(findings=[{"kind": "changed-after-check", "message": "changed after the check"}])["move"]]
        assert order == ["prove", "finish", "redo", "settle", "prove"], order
        assert "Delete nothing" in " ".join(move(missed="another thing")["recycle"])
        assert "assumed" in " ".join(move(doubt="y", person="asleep")["how"]) and "card" in " ".join(move(doubt="y")["how"])
        first = [move()["move"], move()["move"]]
        assert first == ["look", "stop"], first
        better = move(better=["keep the theme after a restart"])
        again = move(better=["Keep the theme after a restart", "softer grey text"])
        assert better["move"] == "improve" and again["say"] == "softer grey text", (better, again)
        assert move(better=["a third"])["move"] == "stop", "polish stops after two improvements"
        from .neyvia_helpers import _bus
        _bus(root).put("settings", {"initiative": "act-and-tell"})
        assert move(better=["buy a paid theme"])["move"] == "wait"
        assert move(more=["a theme editor"])["move"] == "add", "they let agents do work nobody asked for"
        assert move(more=["a colour picker"], plan=(85, "85% used, 15% left"))["move"] == "stop", "the reserve is left alone"
        assert move(open=["a switch"], plan=(96, "96% used, 4% left"))["move"] == "handover"
        command(root, {"action": "set", "level": "finish"})
        assert move(better=["another"])["move"] == "stop"
        command(root, {"action": "set", "level": "polish"})
        _bus(root).put("settings", {"initiative": "suggest"})
        offered = step(root, {"more": ["a theme editor"]}, known={"mark": "m2"}, plan=None, person="here")
        assert offered["move"] == "stop" and "suggested tasks" in offered["say"], offered
        for bad in ({"action": "set", "level": "forever"}, {"action": "set", "reserve": 95}, {"action": "wipe"}):
            try:
                command(root, bad)
            except ValueError:
                continue
            raise AssertionError(f"accepted {bad}")
        assert decides_for_person("neyvia_after_task_command", {"action": "set"})
        assert not decides_for_person("neyvia_after_task_command", {})
    return {"id": CONTRACTS[3], "contracts": [CONTRACTS[3]], "ok": True,
            "observed": {"order": order, "twoImprovementsThenStop": True, "limitsKept": True, "onlyTheOwnerSets": True}}
