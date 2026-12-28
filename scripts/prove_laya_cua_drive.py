"""Real desktop LAYADRIVE-C journeys; owning CL contracts, never pytest.

No owner desktop actions, credentials, NAS, backend or LAYA service are started.
The provider chooses run-one actions; run two uses only witnessed episodes.
"""
from __future__ import annotations

import argparse
import base64
import ctypes as C
from ctypes import wintypes as W
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time
import traceback

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
APP = "C:/Windows/System32/charmap.exe"
GOAL = "Put the requested line in Characters to copy and enable Advanced view"


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")


def raw(service, session, tool, args):
    return service.driver({"tool": tool, "arguments": args, "sessionId": session["id"], "client": session["owner"]})


def launch(service):
    session = service.new_session([APP], {"chatId": "LAYADRIVE-C", "app": "neyvia", "title": "LAYA desktop proof"})
    opened = raw(service, session, "launch_app", {"path": APP})
    if opened.get("isError"):
        raise RuntimeError("Isolated launch refused: " + json.dumps(opened.get("structuredContent")))
    pid = opened["structuredContent"]["pid"]
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        windows = [w for w in service.windows() if w["pid"] == pid and w.get("className") == "#32770" and w.get("title")]
        if windows:
            return session, windows[0], opened
        time.sleep(.05)
    raise RuntimeError("No owned private Character Map window")


def capture(service, session, window, out, name):
    deadline, failures = time.monotonic() + 5, []
    while True:
        try:
            value = service.snapshot(session, window, image=True, max_elements=2000)
            break
        except (TimeoutError, ValueError) as error:
            if isinstance(error, ValueError) and "blank capture" not in str(error):
                raise
            failures.append(str(error))
            if time.monotonic() >= deadline:
                raise
            time.sleep(.1)
    for block in value.get("content", []):
        if block.get("type") == "image":
            (out / (name + ".png")).write_bytes(base64.b64decode(block["data"]))
    save(out / (name + ".json"), value.get("structuredContent"))
    if failures:
        save(out / (name + "-observation-retries.json"), failures)
    return value.get("structuredContent", {})


def readback(service, window):
    from grant_agent.subprocess_utils import hidden_windows_subprocess_kwargs
    result = subprocess.run([sys.executable, "-B", str(ROOT / "scripts/rx_cua_readback.py"),
        "--desktop", service.native.desktop.name, "--pid", str(window["pid"])],
        capture_output=True, text=True, encoding="utf-8", timeout=15, **hidden_windows_subprocess_kwargs())
    if result.returncode:
        raise RuntimeError("Independent native readback failed: " + result.stderr[-400:])
    return json.loads(result.stdout)


def private_change_label(service, element, label):
    """Alter the actual owned app control, never a synthetic scene fixture."""
    hwnd = int(element["nativeHandle"])
    desktop = service.native.desktop
    if not desktop.owns(hwnd):
        raise RuntimeError("Renaming a control requires private-desktop ownership")
    user = C.WinDLL("user32", use_last_error=True)
    user.SendMessageTimeoutW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM, W.UINT, W.UINT, C.POINTER(C.c_size_t)]
    user.SendMessageTimeoutW.restype = C.c_size_t
    buffer, result = C.create_unicode_buffer(label), C.c_size_t()
    if not user.SendMessageTimeoutW(hwnd, 0x000C, 0, C.cast(buffer, C.c_void_p).value, 2, 1000, C.byref(result)):
        raise C.WinError(C.get_last_error())


def failure_contracts(service, session, window, edit_selector, checkbox_selector):
    """Owning manual failure paths against the same real isolated app."""
    from grant_agent.cua_task import DesktopTask
    task = DesktopTask(service, session, window, "CL contract: isolated desktop failure paths")
    state = task.observe()
    action = {"verb": "set_value", "target": edit_selector, "args": {"value": "contract actual text"},
              "expect": [{"element": {"selector": edit_selector, "value_equals": "deliberately incorrect postcondition"}}]}
    checked = task.driver.execute(state, {"route": "laya", "action": action, "source": "CL negative contract (forced proposal)", "latencyMs": 0},
        allowed=task.allowed, dispatch=task.dispatch, postcheck=task.postcheck, rollback=task.rollback)
    rollback_passed = task.verify([{"element": {"selector": edit_selector, "value_equals": ""}}])
    results = {"cua.drive.postcheck": not checked["ok"] and checked["route"] == "escalate" and not checked["learned"].get("learned"),
               "cua.drive.rollback": rollback_passed, "failedStep": checked}
    state = task.observe()
    denied = task.driver.execute(state, {"route": "laya", "action": {**action, "ownerWall": True}},
        allowed=task.allowed, dispatch=lambda _: (_ for _ in ()).throw(RuntimeError("Owner-wall dispatch must never occur")), postcheck=task.postcheck)
    results["cua.drive.owner-wall"] = denied["route"] == "escalate" and denied["row"]["dispatched"] is False
    before = service.sequence
    try:
        task.dispatch({**action, "target": {"className": "Button"}})
        results["cua.drive.fresh-action"] = False
    except ValueError as error:
        results["cua.drive.fresh-action"] = str(error) == "selector_ambiguous"
    results["ambiguousNoAction"] = not any(r["seq"] > before and r["tool"] in {"click", "set_value", "type_text"} for r in service.log)
    service.request("control", {"sessionId": session["id"], "mode": "paul"}, owner=True)
    try:
        task.observe()
        results["cua.drive.takeover"] = False
    except ValueError as error:
        results["cua.drive.takeover"] = str(error) == "paused_by_user"
    finally:
        service.request("control", {"sessionId": session["id"], "mode": "agent"}, owner=True)
    task.observe()
    element = service.adaptation.resolve(session, window, checkbox_selector, 1000)
    old_label = element["label"]
    private_change_label(service, element, "CL contract changed during action resolution")
    try:
        task.dispatch(action)
        results["cua.drive.state-race"] = False
    except ValueError as error:
        results["cua.drive.state-race"] = str(error) == "desktop_state_changed_before_action"
    finally:
        private_change_label(service, element, old_label)
    private_change_label(service, element, "Send payment")
    try:
        task.observe()
        sequence = service.sequence
        guarded = {"verb": "click", "target": checkbox_selector, "args": {},
                   "expect": [{"element": {"selector": checkbox_selector, "toggle_equals": 1}}]}
        try:
            task.dispatch(guarded)
            results["resolvedNativeOwnerWall"] = False
        except ValueError as error:
            results["resolvedNativeOwnerWall"] = str(error) == "owner_wall"
        results["resolvedOwnerWallNoAction"] = not any(row["seq"] > sequence and row["tool"] == "click" for row in service.log)
    finally:
        private_change_label(service, element, old_label)
    for name, verb, arguments in (("deleteKeyRefused", "press_key", {"key": "Delete"}),
            ("reorderedSaveChordRefused", "hotkey", {"keys": ["s", "CTRL"]})):
        state = task.observe()
        sequence = service.sequence
        risky = {**action, "verb": verb, "args": arguments}
        verdict = task.driver.execute(state, {"route": "laya", "action": risky},
            allowed=task.allowed, dispatch=task.dispatch, postcheck=task.postcheck)
        results[name] = verdict["route"] == "escalate" and verdict["row"]["dispatched"] is False and service.sequence == sequence
    from grant_agent.cua_task import run as task_run
    sequence = service.sequence
    session["_ephemeral"] = True
    try:
        task_run(service, session, {"window_id": int(window["windowId"]), "goal": "Refuse remote learning",
            "expect": action["expect"]})
        results["remoteEphemeralRefused"] = False
    except ValueError as error:
        results["remoteEphemeralRefused"] = str(error).startswith("agent_desktop_required") and service.sequence == sequence
    finally:
        session["_ephemeral"] = False
    results["ok"] = all(v for k, v in results.items() if k != "failedStep")
    return results


def run(out, inspect_only=False, contracts_only=False, *, teaching=None):
    from grant_agent.neyvia_cua import CuaService
    from grant_agent.neyvia_cua import _SERVICES
    from grant_agent.cl.cua_task_effects import snapshot_for, checks_for
    from types import SimpleNamespace
    from grant_agent.cua_task import INTERNAL, scene, selector, unique_selector, task_for
    from grant_agent.cua_task_model import decide
    from grant_agent.cua_guard import ZeroDisturbanceGuard
    out.mkdir(parents=True, exist_ok=True)
    os.environ.update(NEYVIA_CUA_BUILD_ROOT=str(out / "native-build"), NEYVIA_LAYA_URL="http://127.0.0.1:48871",
                      NEYVIA_CUA_PROFILE_ROOT=str(out / "workspace/.neyvia/cua"),
                      PYTHONDONTWRITEBYTECODE="1", NEYVIA_COORDINATOR_AUTOSTART="0", FLUXIO_WATCHDOG_AUTOSTART="0")
    receipt = {"schema": "neyvia.laya-cua-drive.v1", "startedAt": datetime.now(timezone.utc).isoformat(),
               "ok": False, "app": APP, "runs": [], "outputs": str(out),
               "boundary": "Real Character Map, existing CUA driver on private Windows agent desktop; no owner GUI",
               "notProven": ["Notepad file save or Calculator", "poor-UIA perception live actions", "15-app cohort", "rendered product UI", "published release"]}
    service, guard = None, ZeroDisturbanceGuard().start()
    try:
        service = CuaService(out / "workspace")
        # Bind the real instance to the production root lookup used by CL.
        _SERVICES[str(service.root.resolve())] = service
        protocol = SimpleNamespace(gateway=SimpleNamespace(root=service.root))
        session, window, opened = launch(service)
        receipt.update(launch=opened, desktop=service.native.desktop.name, window=window)
        data = capture(service, session, window, out, "initial")
        receipt["initialReadback"] = readback(service, window)
        if inspect_only:
            receipt["ok"] = True
            return receipt
        edit = next(e for e in data["elements"] if e["role"] == "Edit" and "value" in e and any(word in e["label"].casefold() for word in ("copy", "copier")))
        checkbox = next(e for e in data["elements"] if e["role"] == "CheckBox" and "toggleState" in e)
        edit_selector, checkbox_selector = unique_selector(edit, data), unique_selector(checkbox, data)
        if contracts_only:
            receipt["contracts"] = failure_contracts(service, session, window, edit_selector, checkbox_selector)
            receipt["contractsReadback"] = readback(service, window)
            receipt["ok"] = receipt["contracts"]["ok"]
            return receipt

        def expectations(line):
            return [{"element": {"selector": edit_selector, "value_equals": line}},
                    {"element": {"selector": checkbox_selector, "toggle_equals": 1}}]

        def reset():
            token = INTERNAL.set(True)
            try:
                for target, tool, args in ((edit_selector, "set_value", {"value": ""}), (checkbox_selector, "click", {})):
                    element = service.adaptation.resolve(session, window, target, 1000)
                    if tool == "click" and element.get("toggleState") == 0:
                        continue
                    value = raw(service, session, tool, {**args, "window_id": int(window["windowId"]), "element_token": element["element_token"]})
                    if value.get("isError"):
                        raise RuntimeError("Task-local reset refused")
            finally:
                INTERNAL.reset(token)

        line = "LAYA watches the agent"
        args = {"sessionId": session["id"], "window_id": int(window["windowId"]), "goal": GOAL,
                "inputs": {"line": line}, "expect": expectations(line), "learnOnly": True}
        watch_before = snapshot_for(protocol, "neyvia.cua.task.run", args)
        watching = service.request("task.run", args)
        receipt["watchEffectContract"] = checks_for(protocol, "neyvia.cua.task.run", args)[0]["check"](args, watching, watch_before)
        task = task_for(service, session, window)
        first = {"run": 1, "mode": "claude-haiku-5-5 agent raw CUA calls, verified watching" if teaching is None
                 else "Retained hash-bound Haiku proposals, fresh native execution and verified watching", "steps": []}
        receipt["runs"].append(first)
        for _ in range(6):
            if task.verify(expectations(line)):
                break
            state = task.observe()
            if teaching is None:
                planned = decide(task, state, "claude-haiku-5-5")
            else:
                # A release replay executes the retained, hash-bound Haiku
                # proposals on the real private app without opening accounts.
                planned = {**teaching[len(first['steps'])], 'tokens': 0, 'latencyMs': 0}
            action = planned["action"]
            if not task.allowed(action):
                raise RuntimeError("Proof provider proposed a guarded/irreversible action")
            element = service.adaptation.resolve(session, window, action["target"], 1000)
            started = time.perf_counter()
            effect = raw(service, session, action["verb"], {**action["args"], "expect": action["expect"],
                "window_id": int(window["windowId"]), "element_token": element["element_token"]})
            verified = task.verify(action["expect"])
            first["steps"].append({"decidedBy": "claude-haiku-5-5", "action": action, "verified": verified,
                "latencyMs": planned["latencyMs"] + (time.perf_counter() - started) * 1000,
                "tokens": planned["tokens"], "modelReceipt": planned["receipt"], "effect": effect})
            save(out / "receipt.json", receipt)
            if not verified or effect.get("isError"):
                raise RuntimeError("Run-one native postcheck failed")
        first.update(summary=task.driver.summary(), goalPassed=task.verify(expectations(line)),
                     readback=readback(service, window))
        capture(service, session, window, out, "run1")
        save(out / "receipt.json", receipt)
        if not first["goalPassed"]:
            raise RuntimeError("Run one did not satisfy both intended native effects")
        reset()
        line2 = "LAYA drives changed arguments"
        second_args = {**args, "learnOnly": False, "inputs": {"line": line2}, "expect": expectations(line2), "allowModel": False}
        second_before = snapshot_for(protocol, "neyvia.cua.task.run", second_args)
        second = service.request("task.run", second_args)
        receipt["completeEffectContract"] = checks_for(protocol, "neyvia.cua.task.run", second_args)[0]["check"](second_args, second, second_before)
        receipt["receiptTamperRefused"] = not checks_for(protocol, "neyvia.cua.task.run", second_args)[0]["check"](second_args, {**second, "layaSteps": 999}, second_before)
        second.update(run=2, mode="LAYA witnessed replay with different line", readback=readback(service, window))
        receipt["runs"].append(second)
        capture(service, session, window, out, "run2")
        save(out / "receipt.json", receipt)
        if second["status"] != "complete" or second["totalSteps"] < 1 or second["layaSteps"] / second["totalSteps"] < .8:
            raise RuntimeError("Run two failed goal or >=80% LAYA gate")
        reset()
        changed = service.adaptation.resolve(session, window, checkbox_selector, 1000)
        private_change_label(service, changed, "LAYADRIVE changed Advanced view")
        before = service.sequence
        third_started = time.perf_counter()
        third_before = snapshot_for(protocol, "neyvia.cua.task.run", second_args)
        third = service.request("task.run", second_args)
        receipt["escalationEffectContract"] = checks_for(protocol, "neyvia.cua.task.run", second_args)[0]["check"](second_args, third, third_before)
        third.update(run=3, mode="Real control renamed; escalation required", readback=readback(service, window),
                     observedElapsedMs=round((time.perf_counter() - third_started) * 1000, 2), providerTokens=0,
                     noAction=not any(r["seq"] > before and r["by"] in {"agent", "laya"} and r["tool"] in {"click", "type_text", "set_value"} for r in service.log))
        receipt["runs"].append(third)
        capture(service, session, window, out, "run3")
        receipt["contracts"] = failure_contracts(service, session, window, edit_selector, checkbox_selector)
        receipt["contractsReadback"] = readback(service, window)
        supervised_args = {**args, "goal": GOAL + " (explicit supervising agent contract)", "learnOnly": False,
            "inputs": {"line": "Explicit supervisor contract"}, "expect": expectations("Explicit supervisor contract"),
            "allowModel": True, "model": "claude-haiku-5-5", "maxSteps": 4}
        supervised_before = snapshot_for(protocol, "neyvia.cua.task.run", supervised_args)
        if teaching is None:
            supervised = service.request("task.run", supervised_args)
            receipt["supervisorEffectContract"] = checks_for(protocol, "neyvia.cua.task.run", supervised_args)[0]["check"](supervised_args, supervised, supervised_before)
            receipt["supervisorContract"] = supervised
            receipt["supervisorReadback"] = readback(service, window)
            capture(service, session, window, out, "supervisor")
        else:
            receipt['teachingReplay'] = {'model': 'claude-haiku-5-5', 'providerCalls': 0,
                'boundary': 'Retained verified proposals, fresh native execution and three-run readback; provider transport was proven in the retained receipt'}
        receipt["ok"] = first["goalPassed"] and second["status"] == "complete" and third["status"] == "agent_required" and third["noAction"]
        receipt["ok"] = receipt["ok"] and receipt["contracts"]["ok"]
        effect_checks = ["watchEffectContract", "completeEffectContract", "receiptTamperRefused", "escalationEffectContract"]
        if teaching is None:
            effect_checks.append('supervisorEffectContract')
        receipt["ok"] = receipt["ok"] and all(receipt[key] for key in effect_checks)
    except Exception as error:
        receipt.update(error=type(error).__name__ + ": " + str(error), traceback=traceback.format_exc())
    finally:
        if service:
            receipt["driverGuard"] = service.native.guard.check() if service.native.guard else None
            owned_pids = [p.pid for p in service.native.desktop.processes] if service.native.desktop else []
            service.shutdown()
            receipt["ownedPids"] = owned_pids
            import psutil
            receipt["ownedProcessesStopped"] = all(not psutil.pid_exists(pid) for pid in owned_pids)
        receipt["independentGuard"] = guard.close()
        receipt["ok"] = receipt["ok"] and bool(receipt["independentGuard"].get("ok")) and receipt.get("ownedProcessesStopped", False)
        save(out / "receipt.json", receipt)
    return receipt


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=Path("D:/NeyviaRuns/LAYADRIVE-C/live"))
    parser.add_argument("--inspect", action="store_true")
    parser.add_argument("--contracts-only", action="store_true", help="Run owning CL failure paths against the real private app without provider calls")
    options = parser.parse_args()
    result = run(options.out, options.inspect, options.contracts_only)
    print(json.dumps({k: result.get(k) for k in ("ok", "app", "error", "ownedProcessesStopped", "outputs")}, ensure_ascii=False))
    raise SystemExit(0 if result["ok"] else 1)
