"""Contracts for Roblox Studio support (manuals/cl/roblox.cl, tool neyvia.roblox.contracts).

Each contract drives the real roblox_studio code on real .rbxlx/.rbxmx files in a disposable folder: the place file
round-trips byte-stable, Luau checks catch what breaks games (and ignore strings and comments), the safe modernize fix,
scripts and tuning out to Rojo-named files and back, models out and in with fresh referents, reachability from
Roblox's own jump physics, LAYA repair through scene_core.improve (kept only when findings shrink, rolled back by hash
when nothing helps), a script reading a tuning knob the place lacks, and the Studio playtest through a stand-in bridge
(and the plain steps when no Studio is connected). No Studio, no network, no model.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import tempfile
from pathlib import Path


class _Bridge:
    """Stands in for neyvia_gamedev's service: one connected Studio Edit session that plays and reports back."""

    def __init__(self, connected=True, value=None):
        self.connected, self.calls, self.value = connected, [], value or {}
        self.receipts: dict[str, dict] = {}

    def sessions(self):
        if not self.connected:
            return {"sessions": []}
        return {"sessions": [{"sessionId": "s-edit", "engine": "roblox", "status": "connected", "context": "Edit",
                              "capabilities": ["inspect", "transcribe", "select", "console", "edit", "run", "stop"]}]}

    def action(self, args):
        request = "r-" + str(len(self.calls))
        self.calls.append({**args, "requestId": request})
        if args["action"] == "run":
            self.receipts[request] = {"status": "succeeded", "result": {"mode": "play", "testActive": True}}
        else:
            self.receipts[request] = {"status": "succeeded", "result": {"playLaunchActive": False, "playResult": {"succeeded": True, "value": self.value}}}
        return {"requestId": request, "status": "queued"}

    def wait(self, request_id, timeout_ms=30000):
        return self.receipts[request_id]


def checks() -> dict[str, bool]:
    from . import roblox_studio as rs
    out: dict[str, bool] = {}
    base = Path(tempfile.mkdtemp(prefix="neyvia-roblox-"))
    try:
        # 1. The place file: written, read back and written again without drift; a binary place is refused plainly.
        first = rs.new_place().save(base / "obby" / "place.rbxlx")
        again = rs.Place.load(first).save(base / "obby" / "again.rbxlx")
        out["place_round_trips_stable"] = first.read_text(encoding="utf-8") == again.read_text(encoding="utf-8") and rs.Place.load(first).find("Workspace/Level/Goal") is not None
        (base / "binary.rbxl").write_bytes(b"<roblox!\x89\xff binary")
        try:
            rs.Place.load(base / "binary.rbxl")
            out["binary_place_refused_plainly"] = False
        except ValueError as error:
            out["binary_place_refused_plainly"] = "Save it from Studio as .rbxlx" in str(error)

        # 2. Luau checks: what breaks games, never words inside strings or comments.
        broken = rs.check_luau('local function f()\n  if x then\n    wait(1)\n  end\n', "Broken")
        out["unclosed_block_found"] = any(f["rule"] == "block" and f["line"] == 1 for f in broken["findings"]) and broken["errors"] >= 1
        out["deprecated_found"] = broken["deprecated"] == 1
        client = rs.check_luau('local s = game:GetService("ServerStorage")\n', "Ui", "LocalScript", "StarterPlayer/StarterPlayerScripts/Ui")
        server = rs.check_luau('--!strict\nlocal p = game.Players.LocalPlayer\nremote.OnServerEvent:Connect(function(player, amount)\n  coins.Value += amount\nend)\n', "Shop")
        hang = rs.check_luau('--!strict\nwhile true do\n  x += 1\nend\n', "Spin")
        quiet = rs.check_luau('--!strict\nprint("wait(1) spawn(f) end end end") -- wait(2) while true do\n--[[ function( ]]\n', "Quiet")
        out["client_server_mistakes_found"] = any(f["rule"] == "client-server" for f in client["findings"]) and \
            any(f["rule"] == "client-server" for f in server["findings"]) and any(f["rule"] == "trust" for f in server["findings"])
        out["frozen_loop_found"] = any(f["rule"] == "hang" for f in hang["findings"])
        out["strings_and_comments_ignored"] = quiet["ok"] and quiet["deprecated"] == 0 and not quiet["findings"]
        # 8 Dec: an `else if` chained inside an if-expression read as an unclosed function. luau-compile decides when it
        # is on this PC; the fallback scanner must agree, and when a block really is open it names the inner line.
        chained = '--!strict\nlocal function f(a, b)\n\tlocal x = if a then 1 else if b then 2 else 3\n\treturn x\nend\nreturn f\n'
        open_inner = 'local function f(a, b)\n\tif a then\n\t\tprint(1)\n\telse if b then\n\t\tprint(2)\n\tend\nend\n'
        scanned = rs._check_luau(open_inner, "Open")
        out["if_expression_else_if_reads_clean"] = rs.check_luau(chained, "Chained")["ok"] and rs._check_luau(chained, "Chained")["ok"]
        out["open_block_names_inner_line"] = not scanned["ok"] and any(f.get("suspect") == 4 and "line 4" in f["text"] for f in scanned["findings"])
        if rs.luau_compile():
            parsed = rs.check_luau(open_inner, "Open")
            out["luau_compile_decides_blocks"] = parsed["parser"] == "luau-compile" and any(
                f.get("via") == "luau-compile" and f["line"] == 1 and "line 4" in f["text"] for f in parsed["findings"])
        client_place = rs.new_place()
        runner = rs.new_script(client_place, "Script", "Hud", '--!strict\nlocal player = game:GetService("Players").LocalPlayer\nprint(player)\n')
        client_place.find("ReplicatedStorage").append(runner)  # RunContext=Client runs wherever it sits
        rs.put(runner, "RunContext", 2, "token")
        hud = next(row for row in rs.check_scripts(client_place) if row["path"].endswith("/Hud"))
        out["run_context_client_script_is_client"] = hud["ok"] and hud.get("runContext") == "Client" and hud["class"] == "Script"

        # 3. The safe automatic fix.
        fixed, count = rs.modernize('wait(1)\nspawn(go)\nlocal s = "wait(1)"\nthing:connect(f)\n')
        out["modernize_is_safe"] = count == 3 and fixed.startswith("task.wait(1)\ntask.spawn(go)") and '"wait(1)"' in fixed and ":Connect(f)" in fixed

        # 4. Scripts and tuning out to files and back into the place.
        exported = rs.export(first, base / "obby")
        coins = base / "obby" / "src" / "ServerScriptService" / "Coins.server.luau"
        coins.write_text(coins.read_text().replace("coins.Value = 0", "coins.Value = 5"))
        hud = base / "obby" / "src" / "StarterPlayer" / "StarterPlayerScripts" / "Hud.client.luau"
        hud.parent.mkdir(parents=True, exist_ok=True)
        hud.write_text('--!strict\nprint("hud")\n')
        tuning = json.loads((base / "obby" / "tuning.json").read_text())
        tuning["knobs"]["CoinValue"] = 25
        tuning["knobs"]["DoubleJump"] = True
        (base / "obby" / "tuning.json").write_text(json.dumps(tuning))
        built = rs.build(base / "obby")
        place = rs.Place.load(built["place"])
        new = place.find("StarterPlayer/StarterPlayerScripts/Hud")
        out["export_names_like_rojo"] = exported["scripts"] == 2 and "src/ServerScriptService/Coins.server.luau" in exported["files"]
        out["build_puts_files_back"] = built["changed"] == ["ServerScriptService/Coins"] and built["added"] == ["StarterPlayer/StarterPlayerScripts/Hud"] and \
            new is not None and new.get("class") == "LocalScript" and "coins.Value = 5" in rs.get(place.find("ServerScriptService/Coins"), "Source")
        out["tuning_lands_in_the_place"] = rs.tuning_of(place)["knobs"] == {"CoinValue": 25, "DoubleJump": True}
        before_frame = rs.get(rs.Place.load(first).find("Workspace/Level/Platform2"), "CFrame")
        out["untouched_properties_kept"] = rs.get(place.find("Workspace/Level/Platform2"), "CFrame") == before_frame

        # 5. Models out and back in, with fresh referents.
        model = rs.export_model(first, "Workspace/Level/Platform1", base / "assets" / "platform.rbxmx")
        target = rs.new_place().save(base / "other" / "place.rbxlx")
        rs.import_model(target, model["model"], "Workspace/Imported")
        merged = rs.Place.load(target)
        refs = [item.get("referent") for item in merged.root.iter("Item")]
        out["model_round_trip_fresh_referents"] = merged.find("Workspace/Imported/Platform1") is not None and len(refs) == len(set(refs)) and model["items"] == 1

        # 6. Reachability from Roblox's own physics (7.2 studs jump, 16 studs/s, gravity 196.2).
        easy = rs.reach(rs.Place.load(first))
        hard_path = rs.new_place([6, 14, 9], [1, 5, 0]).save(base / "hard" / "place.rbxlx")
        hard = rs.reach(rs.Place.load(hard_path))
        out["reach_uses_place_physics"] = easy["goalReachable"] and not easy["unreachable"] and abs(easy["jumpLength"] - 8.67) < 0.05 and \
            not hard["goalReachable"] and "Workspace/Level/Platform2" in hard["unreachable"] and len(easy["route"]) == 4
        # A Goal with CanCollide off is a touch trigger: still the goal, reached by touch, and the check says so.
        trigger = rs.new_place()
        rs.put(trigger.find("Workspace/Level/Goal"), "CanCollide", False, "bool")
        trigger_path = trigger.save(base / "trigger" / "place.rbxlx")
        touched, trigger_check = rs.reach(rs.Place.load(trigger_path)), rs.check_place(trigger_path, outside=False)
        out["non_collidable_goal_is_a_trigger"] = touched["goalTrigger"] and touched["goal"] == "Workspace/Level/Goal" and touched["goalReachable"] \
            and not any("No part named Goal" in p for p in trigger_check["problems"]) and any("touch trigger" in n for n in trigger_check["notes"])

        # 7. LAYA repair: kept only when findings shrink and within bounds; nothing helps → place unchanged.
        tuned = rs.tune(base / "hard", hard_path)
        out["tune_repairs_within_bounds"] = tuned["ok"] and tuned["kept"] >= 1 and tuned["after"]["goalReachable"] and \
            tuned["after"]["tuning"]["CharacterWalkSpeed"] <= 32 and tuned["after"]["tuning"]["CharacterJumpHeight"] <= 16 and \
            all(Path(path).is_file() for path in tuned["receipts"])
        wall_path = rs.new_place([60], [0]).save(base / "wall" / "place.rbxlx")
        before = hashlib.sha256(wall_path.read_bytes()).hexdigest()
        wall = rs.tune(base / "wall", wall_path)
        out["impossible_level_left_unchanged"] = not wall["ok"] and wall["kept"] == 0 and wall["reverted"] >= 1 and \
            hashlib.sha256(wall_path.read_bytes()).hexdigest() == before
        old = rs.new_place()
        script = old.find("ServerScriptService/Coins")
        rs.put(script, "Source", rs.get(script, "Source").replace("Players.PlayerAdded", "wait(1)\nPlayers.PlayerAdded"), "ProtectedString")
        old_path = old.save(base / "old" / "place.rbxlx")
        modern = rs.tune(base / "old", old_path)
        out["tune_modernizes_scripts"] = modern["ok"] and any("task.*" in (edit or "") for edit in modern["edits"])

        # 8. A script reading a knob the place lacks.
        missing = rs.new_place()
        coin = missing.find("ServerScriptService/Coins")
        rs.put(coin, "Source", rs.get(coin, "Source").replace('WaitForChild("CoinValue")', 'WaitForChild("GemValue")'), "ProtectedString")
        checked = rs.check_place(missing.save(base / "missing" / "place.rbxlx"), outside=True)
        out["missing_tuning_knob_named"] = not checked["ok"] and any("NeyviaTuning/GemValue" in p for p in checked["problems"])
        out["outside_tools_said_either_way"] = len(checked["outsideTools"]) == 2 and all(row["ran"] or "not on this PC" in row["why"] for row in checked["outsideTools"])
        out["predicates_in_shared_vocabulary"] = {r["id"] for r in rs.vocabulary()} >= {"roblox-platform-unreachable", "roblox-goal-unreachable",
                                                                                       "roblox-no-spawn", "roblox-script-error", "roblox-deprecated-call"}

        # 9. Playtest: no Studio → plain steps; with the bridge → StudioTestService run, route passed, receipt kept.
        alone = rs.playtest(base / "obby", first, gamedev=_Bridge(connected=False))
        out["playtest_without_studio_says_what_to_open"] = alone["status"] == "needs-studio" and len(alone["steps"]) == 3 and not alone["ok"]
        bridge = _Bridge(value={"spawned": True, "reachedGoal": True, "errors": [], "worstFrameMs": 17, "steps": [{"index": 1, "reached": True}],
                                "tuning": {"CoinValue": 10}})
        played = rs.playtest(base / "obby", first, gamedev=bridge, wait_seconds=5)
        run = bridge.calls[0]
        out["playtest_through_studio_bridge"] = played["ok"] and run["action"] == "run" and run["args"]["mode"] == "play" and \
            run["args"]["testArgs"]["neyvia"]["route"] == easy["route"] and Path(played["receipt"]).is_file() and \
            json.loads(Path(played["receipt"]).read_text())["placeSha256"] == hashlib.sha256(first.read_bytes()).hexdigest()
        out["playtest_script_in_place"] = "StudioTestService:EndTest(result)" in rs.get(rs.Place.load(first).find("ServerScriptService/NeyviaPlaytest"), "Source")
    finally:
        shutil.rmtree(base, ignore_errors=True)
    return out


def self_check() -> dict:
    contracts = checks()
    return {"passed": all(contracts.values()), "count": len(contracts), "contracts": contracts,
            "studioCalls": 0, "networkCalls": 0, "modelCalls": 0}


if __name__ == "__main__":
    print(json.dumps(self_check(), indent=1))
