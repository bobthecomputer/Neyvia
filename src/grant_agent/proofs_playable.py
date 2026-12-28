"""Play-this-build contracts (playable_build.py): a chat folder's PLAYABLE.json, its live frame, play and switch back.

Everything runs in a scratch folder that stands in for a game mod's folder: a fake build file with its hash, small
Python scripts for on / off / launch, a busy file and frame folders. No game, live chat or model is touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ("chat.play.receipt", "chat.play.run", "chat.play.check-types", "chat.play.behavior", "chat.play.behavior-rejection",
             "chat.play.forge-receipt", "chat.play.live-strip")
CHAT = "external:codex:dev:t-play"
PNG = bytes.fromhex("89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c4890000000d49444154789c6360000002000154a24f5d0000000049454e44ae426082")


def require(value, contract, message):
    if not value:
        raise ValueError(f"{contract}: {message}")


def _folder(base: Path) -> Path:
    folder = base / "mod"
    (folder / "builds" / "b7").mkdir(parents=True, exist_ok=True)
    (folder / "builds" / "b7" / "res.pak").write_bytes(b"PAK" * 1000)
    (folder / "switch.py").write_text(
        "import json, sys\n"
        "if sys.argv[1] == 'fail':\n    print('Copy timed out after 120 s'); sys.exit(1)\n"
        "json.dump({'on': sys.argv[2] if sys.argv[1] == 'on' else None}, open('switched.json', 'w'))\n"
        "print(sys.argv[1].upper())\n", encoding="utf-8")
    (folder / "switch-state.json").write_text(json.dumps({"active": None}), encoding="utf-8")
    for run, name, age in (("run-1", "f-0001.png", 60), ("run-2", "f-0042.png", 5)):
        (folder / "frames" / run).mkdir(parents=True, exist_ok=True)
        frame = folder / "frames" / run / name
        frame.write_bytes(PNG)
        os.utime(frame, (time.time() - age, time.time() - age))
        os.utime(frame.parent, (time.time() - age, time.time() - age))
    return folder


def _receipt(folder: Path, **change) -> dict:
    receipt = {
        "schema": "neyvia.playable/1", "title": "Tower Run", "build": "b7", "builtAt": "2026-10-20T00:10:00Z",
        "notes": ["Title screen is the old shrine", "A parry lands on a timed hit"],
        "checks": [{"name": "Title frame", "ok": True, "note": "frame 42"}, {"name": "B0 combat", "ok": False, "note": "no hit seen yet"}],
        "files": [{"path": "builds/b7/res.pak", "sha256": hashlib.sha256((folder / "builds/b7/res.pak").read_bytes()).hexdigest()}],
        "on": {"argv": [sys.executable, "switch.py", "on", "b7"]},
        "launch": {"argv": [sys.executable, "-c", "open('launched.txt', 'w').write('playing')"]},
        "off": {"argv": [sys.executable, "switch.py", "off"]},
        "busy": {"file": "switch-state.json", "key": "active"},
        "frame": "frames",
    }
    receipt.update(change)
    (folder / "PLAYABLE.json").write_text(json.dumps(receipt), encoding="utf-8")
    return receipt


class _Broker:
    def __init__(self, root: Path, cwd: Path):
        self.root, self.cwd = root, cwd

    def read(self, session_id, limit=1):
        return {"items": [], "session": {"id": session_id, "cwd": str(self.cwd)}}


def _receipt_procedure(root: Path, base: Path) -> dict:
    from . import playable_build as pb
    from .connected_run_view import granted_media
    contract = "chat.play.receipt"
    folder = _folder(base)
    broker = _Broker(root, folder)
    require(pb.command(broker, {"id": CHAT})["exists"] is False, contract, "a chat that never marked a build gets nothing to show")
    _receipt(folder, on={"argv": "python dcmods.py on"})
    require("argv list" in (pb.command(broker, {"id": CHAT}).get("problem") or ""), contract, "a command given as one shell string is refused, not run")
    _receipt(folder, files=[{"path": "../elsewhere/res.pak", "sha256": "0" * 64}])
    require("outside the chat's folder" in (pb.command(broker, {"id": CHAT}).get("problem") or ""), contract, "a file outside the chat's folder is refused")
    _receipt(folder)
    seen = pb.command(broker, {"id": CHAT})
    require(seen["title"] == "Tower Run" and seen["build"] == "b7" and len(seen["notes"]) == 2 and [c["ok"] for c in seen["checks"]] == [None, None]
            and [c["reportedOk"] for c in seen["checks"]] == [True, False]
            and all(c["basis"] == "agent-reported" for c in seen["checks"]),
            contract, f"the card gets the build, what is new and checks explicitly labelled agent-reported: {seen}")
    require(seen["files"] == [{"path": "builds/b7/res.pak", "exists": True, "ok": True}] and seen["inUse"] is None and seen["canLaunch"], contract,
            f"each file is checked against its hash: {seen['files']}")
    require(seen["frame"] and seen["frame"]["name"] == "f-0042.png", contract, f"the frame is the newest image in the newest frame folder: {seen['frame']}")
    shown = granted_media(broker, root, CHAT, seen["frame"]["mediaRef"])
    require(shown and shown[0] == PNG, contract, "the frame reaches the screen through this chat's media route")
    newer = folder / "frames" / "run-2" / "f-0043.png"
    newer.write_bytes(PNG)
    later = pb.command(broker, {"id": CHAT})
    require(later["frame"]["name"] == "f-0043.png" and later["frame"]["mediaRef"] != seen["frame"]["mediaRef"], contract,
            "a new frame gets a new media id, so the card never shows a stale one")
    require(granted_media(broker, root, "external:codex:dev:other", later["frame"]["mediaRef"]) is None, contract, "another chat cannot read this chat's frame")
    (folder / "switch-state.json").write_text(json.dumps({"active": "ui-probe"}), encoding="utf-8")
    require(pb.command(broker, {"id": CHAT})["inUse"] == "ui-probe", contract, "the card knows when the agent itself is using the game")
    (folder / "switch-state.json").write_text(json.dumps({"active": None}), encoding="utf-8")
    return {"frame": later["frame"]["name"], "checks": [c["name"] for c in seen["checks"]], "files": seen["files"]}


def _forge_project(folder: Path, kind: str, actions: dict) -> Path:
    """A Forge project one level down: forge.json, two hashed files, a gate.json and MADE.json naming its sha256."""
    project = folder / "made"
    (project / "out" / "forge").mkdir(parents=True, exist_ok=True)
    (project / "forge.json").write_text(json.dumps({"kind": kind}), encoding="utf-8")
    (project / "main.tscn").write_text("[scene]", encoding="utf-8")
    (project / "out" / "forge" / "gate-sheet.png").write_bytes(PNG)
    gate = project / "out" / "forge" / "gate.json"
    gate.write_text(json.dumps({"green": False, "passed": 12, "total": 14}), encoding="utf-8")
    sha = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()  # noqa: E731
    checks = [{"id": f"c{i:02d}", "name": f"Check {i}", "ok": i not in (3, 13), "note": "measured"} for i in range(14)]
    made = {"schema": "neyvia.made/1", "kind": kind, "title": "Forge build", "build": "made-1a2b", "builtAt": "2026-10-20T01:00:00Z",
            "notes": ["Made by Forge"], "checks": checks, "files": [{"path": "main.tscn", "sha256": sha(project / "main.tscn")}],
            "gate": {"path": "out/forge/gate.json", "sha256": sha(gate), "green": False, "passed": 12, "total": 14, "measuredAt": "2026-10-20T00:59:00Z"},
            "actions": actions, "frame": "out/forge/frames", "sheet": "out/forge/gate-sheet.png", "made": {"tool": "forge"}}
    (project / "MADE.json").write_text(json.dumps(made), encoding="utf-8")
    return project


def _forge_procedure(root: Path, base: Path) -> dict:
    from . import playable_build as pb
    contract = "chat.play.forge-receipt"
    folder = base / "chat"
    folder.mkdir(parents=True, exist_ok=True)
    pb._folders.pop(CHAT, None)  # the chat's folder is cached for a minute; this case moves it
    broker = _Broker(root, folder)
    project = _forge_project(folder, "game", {"primary": "play", "play": {"argv": [sys.executable, "-c", "open('launched.txt', 'w').write('game')"]}})
    seen = pb.command(broker, {"id": CHAT})
    require(seen["source"] == "MADE.json" and seen["kind"] == "game" and seen["build"] == "made-1a2b" and seen["canLaunch"], contract,
            f"a chat folder with a Forge project one level down shows its MADE.json: {seen}")
    require(len(seen["checks"]) == 12 and [c["reportedOk"] for c in seen["checks"][:2]] == [False, False], contract,
            "at most 12 checks reach the card, the gate's red ones first")
    require(all(c["basis"] == "gate-measured" and c["ok"] is None for c in seen["checks"])
            and {c["status"] for c in seen["checks"]} == {"Gate pass", "Gate fail"}, contract,
            "Forge's checks are labelled gate-measured, never Neyvia-observed passes")
    require(seen["gate"] == {"green": False, "passed": 12, "total": 14, "measuredAt": "2026-10-20T00:59:00Z", "fresh": True, "draft": False}, contract,
            f"the card gets the gate's score and knows it is the gate on disk: {seen['gate']}")
    require(seen["frame"] and seen["frame"]["name"] == "gate-sheet.png", contract, "until frames land, the card shows the gate's sheet")
    (project / "out" / "forge" / "gate.json").write_text(json.dumps({"green": True, "passed": 14, "total": 14}), encoding="utf-8")
    stale = pb.command(broker, {"id": CHAT})
    require(stale["gate"]["fresh"] is False and all(c["basis"] == "unavailable" and c["status"] == "Not verified" for c in stale["checks"]), contract,
            "a gate.json rewritten after the receipt makes every check Not verified")
    (project / "main.tscn").write_text("[scene changed]", encoding="utf-8")
    try:
        pb.start(root, folder, "play", wait=True)
        raise ValueError(f"{contract}: a changed Forge build must be refused")
    except Exception as exc:  # noqa: BLE001
        require(getattr(exc, "code", "") == "playable_changed", contract, f"a changed build is refused: {exc}")
    mod_folder = base / "mod-chat"
    mod_folder.mkdir(parents=True, exist_ok=True)
    switch = "import sys; print(sys.argv[1], file=open('switch.log', 'a'))"
    mod = _forge_project(mod_folder, "mod", {"primary": "switch", "switch": {"argv": [sys.executable, "-c", switch, "on"]},
                                             "on": {"argv": [sys.executable, "-c", switch, "on"]}, "off": {"argv": [sys.executable, "-c", switch, "off"]}})
    shown = pb.view(root, mod_folder)
    require(shown["kind"] == "mod" and shown["canLaunch"] is False, contract, "a mod's card switches it on; the owner starts the game")
    pb.start(root, mod_folder, "play", wait=True)
    pb.start(root, mod_folder, "off", wait=True)
    require((mod_folder / "switch.log").read_text(encoding="utf-8").split() == ["on", "off"], contract,
            "Play and Back to normal game run the mod's own on and off words, in the chat's folder")
    (folder / "PLAYABLE.json").write_text(json.dumps({"schema": "neyvia.playable/1", "build": "hand-made", "files": [{"path": "made/main.tscn",
        "sha256": hashlib.sha256((project / "main.tscn").read_bytes()).hexdigest()}], "on": {"argv": ["x"]}, "off": {"argv": ["x"]}}), encoding="utf-8")
    require(pb.command(broker, {"id": CHAT})["source"] == "PLAYABLE.json", contract, "a chat's own PLAYABLE.json wins over a Forge receipt")
    return {"checks": len(seen["checks"]), "gate": seen["gate"], "mod": shown["build"]}


def _run_procedure(root: Path, base: Path) -> dict:
    from . import playable_build as pb
    contract = "chat.play.run"
    folder = _folder(base)
    receipt = _receipt(folder)

    def refused(code):
        try:
            pb.start(root, folder, "play", wait=True)
        except Exception as error:  # noqa: BLE001
            return getattr(error, "code", "") == code
        return False

    pak = folder / "builds/b7/res.pak"
    pak.write_bytes(b"PAK" * 999)
    require(refused("playable_changed") and not (folder / "switched.json").exists(), contract, "a build changed since it was marked is never switched on")
    pak.write_bytes(b"PAK" * 1000)
    (folder / "switch-state.json").write_text(json.dumps({"active": "b0-probe"}), encoding="utf-8")
    require(refused("playable_busy") and not (folder / "switched.json").exists(), contract, "Play waits while the agent's own run uses the game")
    (folder / "switch-state.json").write_text(json.dumps({"active": None}), encoding="utf-8")
    pb._busy[os.path.normcase(str(folder))] = "off"
    require(refused("playable_running"), contract, "one action at a time per folder")
    pb._busy.clear()
    played = pb.start(root, folder, "play", wait=True)
    switched = json.loads((folder / "switched.json").read_text(encoding="utf-8"))
    for _ in range(50):
        if (folder / "launched.txt").exists():
            break
        time.sleep(0.1)
    require(switched == {"on": "b7"} and (folder / "launched.txt").exists(), contract, "Play switches the build on in the chat's folder, then starts the game")
    require(played["last"]["phase"] == "playing" and played["last"]["build"] == "b7" and played["last"]["pid"] and played["running"] is None, contract,
            f"the card hears that the game started: {played['last']}")
    back = pb.start(root, folder, "off", wait=True)
    require(json.loads((folder / "switched.json").read_text(encoding="utf-8")) == {"on": None} and back["last"]["phase"] == "normal", contract,
            f"Back to normal game switches the build off: {back['last']}")
    _receipt(folder, on={"argv": [sys.executable, "switch.py", "fail"]})
    failed = pb.start(root, folder, "play", wait=True)
    require(failed["last"]["phase"] == "failed" and "Copy timed out after 120 s" in failed["last"]["said"], contract,
            f"a failed switch is shown with its own words: {failed['last']}")
    return {"played": played["last"]["phase"], "back": back["last"]["phase"], "failed": failed["last"]["said"][-40:], "receipt": receipt["build"]}




def _types_procedure(root: Path, base: Path) -> dict:
    from . import playable_build as pb
    contract = "chat.play.check-types"
    folder = _folder(base)
    for value in ("false", "true", 0, 1, None, [], {}):
        _receipt(folder, checks=[{"name": "Invented success", "ok": value}])
        require("boolean" in pb.view(root, folder).get("problem", ""), contract,
                f"non-boolean {value!r} must be refused rather than coerced")
    _receipt(folder, checks=[{"name": "Invented success", "ok": True}, {"name": "Unknown"}])

    def honest(view):
        require(all(c["ok"] is None and c.get("basis") == "agent-reported" for c in view["checks"]),
                contract, "agent-written booleans and absent results cannot become observed success/failure")
    honest(pb.view(root, folder))
    # Route the historical bool-coercion projection through the same view and
    # assertion, so the old shadow is demonstrably a failing contract.
    original = pb._checks
    try:
        pb._checks = lambda root, folder, receipt, files: [{"name": c["name"], "ok": bool(c.get("ok"))} for c in receipt["checks"]]
        try:
            honest(pb.view(root, folder))
        except ValueError:
            rejected = True
        else:
            rejected = False
    finally:
        pb._checks = original
    require(rejected, contract, "the old shadow projection must FAIL this contract")
    return {"nonBooleanValuesRejected": 7, "legacyAssertionsUnverified": True, "oldShadowContractFailed": rejected}


def _observed_folder(root: Path, base: Path):
    from . import playable_build as pb
    folder = _folder(base)
    html = folder / "builds/b7/play.html"
    html.write_text('<!doctype html><button id="hit" onclick="document.querySelector(\'#result\').textContent=\'Hit recorded\'">Hit</button><p id="result">Waiting</p>', encoding="utf-8")
    files = [{"path": "builds/b7/play.html", "sha256": hashlib.sha256(html.read_bytes()).hexdigest()}]
    checks = [{"id": "hit", "name": "Agent invents a combat victory", "ok": True}]
    receipt = _receipt(folder, schema=pb.SCHEMA, files=files, checks=checks)
    spec = {"entry": files[0]["path"], "clicks": ["#hit"], "selector": "#result", "text": "Hit recorded"}
    ref = pb.observe_behavior(root, folder, "hit", spec)
    checks[0]["receipt"] = ref
    _receipt(folder, **receipt)
    return folder, receipt, ref, spec


def _behavior_procedure(root: Path, base: Path) -> dict:
    from . import playable_build as pb
    contract = "chat.play.behavior"
    folder, receipt, ref, spec = _observed_folder(root, base)
    seen = pb.view(root, folder)
    check = seen["checks"][0]
    require(check["ok"] is True and check["basis"] == "observed" and check["runId"] and check["observedAt"],
            contract, "a real headless click and exact text observation is a build-bound pass")
    require(check["name"] == "#result shows 'Hit recorded'" and "combat" not in check["name"], contract,
            "observer describes the exact observed fact rather than promoting agent prose")
    # A fully valid receipt of an observed mismatch must remain a failure even
    # when the agent set ok:true on the same check.
    failed_ref = pb.observe_behavior(root, folder, "hit", {**spec, "text": "Invented victory"})
    receipt["checks"][0]["receipt"] = failed_ref
    _receipt(folder, **receipt)
    failed = pb.view(root, folder)
    require(failed["checks"][0]["ok"] is False and failed["checks"][0]["status"] == "Observed fail", contract,
            "real observed mismatch overrides an asserted success")
    # Immutable issuance is additive; an earlier receipt remains readable.
    require(pb._get(root, ref["sha256"]), contract, "later observations do not overwrite an earlier run")
    return {"checker": pb.CHECKER, "buildSha256": seen["buildSha256"], "passRun": check["runId"],
            "observedPass": seen, "observedFail": failed, "receipt": ref}


def _rejection_procedure(root: Path, base: Path) -> dict:
    from . import playable_build as pb
    contract = "chat.play.behavior-rejection"
    folder, receipt, ref, spec = _observed_folder(root, base)
    rejected = []

    def unknown(reason):
        check = pb.view(root, folder)["checks"][0]
        require(check["ok"] is None and check["basis"] == "unavailable", contract, f"{reason} cannot become a pass")
        rejected.append(reason)

    record_path = pb._store(root) / ref["sha256"]
    original = record_path.read_bytes()
    record = json.loads(original)
    receipt["checks"][0]["id"] = "invented"
    _receipt(folder, **receipt)
    unknown("invented check with another check's receipt")
    receipt["checks"][0]["id"] = "hit"
    _receipt(folder, **receipt)
    record_path.write_bytes(original + b" ")
    unknown("changed behavior receipt")
    record_path.write_bytes(original)
    record_path.unlink()
    unknown("missing behavior receipt")
    record_path.write_bytes(original)
    for key in ("outputSha256", "screenshotSha256"):
        evidence_path = pb._store(root) / record[key]
        evidence = evidence_path.read_bytes()
        stat = evidence_path.stat()
        evidence_path.write_bytes(bytes([evidence[0] ^ 1]) + evidence[1:])
        os.utime(evidence_path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        unknown(f"changed {key} with same size/mtime")
        evidence_path.write_bytes(evidence)
        evidence_path.unlink()
        unknown(f"missing {key}")
        evidence_path.write_bytes(evidence)
    receipt["files"][0]["sha256"] = "0" * 64
    _receipt(folder, **receipt)
    unknown("different build hash")
    receipt["files"][0]["sha256"] = hashlib.sha256((folder / spec["entry"]).read_bytes()).hexdigest()
    _receipt(folder, **receipt)
    (folder / spec["entry"]).write_text("changed build", encoding="utf-8")
    unknown("changed build bytes")
    # A digest-looking file outside the authoritative store is not a receipt.
    receipt["checks"][0]["receipt"] = {"sha256": "../PLAYABLE.json"}
    _receipt(folder, **receipt)
    unknown("evidence path escape")
    # /1 receipts cannot gain observed status by adding /2 fields.
    receipt["schema"] = pb.LEGACY_SCHEMA
    receipt["checks"][0]["receipt"] = ref
    _receipt(folder, **receipt)
    require(pb.view(root, folder)["checks"][0]["basis"] == "agent-reported", contract, "/1 is always reported")
    return {"rejected": rejected, "legacyNeverPromoted": True}

def _live_target(live: Path, stats: dict, stop: list) -> None:
    """A stand-in game with a live hook (NEYVIA LIVE PROTOCOL v1): renders at 60 fps and reads back a frame only when
    the previous one has drained, the way a game bridge does (can_frame)."""
    import socket
    import struct
    while not (live / "enabled").exists() and not stop:
        time.sleep(0.005)
    token = (live / "enabled").read_text(encoding="utf-8").strip()
    stats["token"] = token
    if not (32 <= len(token) <= 64 and all(ch in "0123456789abcdef" for ch in token)):
        return  # the hook refuses the marker, as the real one does
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(1)
    temp = live / ".port.tmp"
    temp.write_text(json.dumps({"port": server.getsockname()[1], "token": token, "pid": os.getpid()}), encoding="utf-8")
    os.replace(temp, live / "port.json")
    conn, _ = server.accept()
    hello = b""
    while not hello.endswith(b"\n"):
        hello += conn.recv(1)
    stats["hello"] = hello.decode().strip() == f"NEYVIA-LIVE 1 {token}"
    w, h = 960, 540  # a game bridge's size: a few frames fill the socket buffers, so an unread channel stalls
    conn.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, w * h * 4 + 64)
    conn.setblocking(False)
    pending, seq = b"", 0
    while not stop and (live / "enabled").exists():
        tick = time.perf_counter()
        if not pending:
            seq += 1
            stats["captured"] = stats.get("captured", 0) + 1
            payload = bytes([seq % 256, 90, 200, 255]) * (w * h)
            pending = struct.pack("<4sIHHB3xII", b"NXLF", seq, w, h, 2, seq * 16, len(payload)) + payload
        try:
            pending = pending[conn.send(pending):]
        except BlockingIOError:
            pass
        except OSError:
            break
        time.sleep(max(0.0, 1 / 60 - (time.perf_counter() - tick)))
    conn.close()
    server.close()


def _live_strip_procedure(root: Path, base: Path) -> dict:
    """Take control's live channel and the card's last-run strip, against a stand-in target."""
    import threading
    from . import live_view, play_recent
    from . import playable_build as pb
    contract = "chat.play.live-strip"
    folder = _folder(base)
    _receipt(folder, live={"dir": "runs/r1/live"})
    live = folder / "runs" / "r1" / "live"
    live.mkdir(parents=True)
    stats: dict = {}
    stop: list = []
    threading.Thread(target=_live_target, args=(live, stats, stop), daemon=True).start()
    try:
        view = pb.live_switch(CHAT, folder, True, viewer="v1")  # no root: nothing to launch, the target already runs
        relay = live_view.get(CHAT)
        require(relay is not None and view["available"], contract, "Take control opens the relay")
        relay.record_to = play_recent.recording_dir(root, folder)
        relay.record_build = "b7"
        deadline = time.monotonic() + 5
        while relay.status()["frame"] is None and time.monotonic() < deadline:
            time.sleep(0.01)
        status = relay.status()
        require(stats.get("hello") and status["frame"], contract, f"the hook accepts Neyvia's marker and sends frames ({stats.get('token')!r})")
        require({"port", "connected", "firstFrame"} <= set(status["startup"]), contract, "startup steps are timed")
        time.sleep(live_view.UNWATCHED_PULL_S + 0.8)
        before = stats.get("captured", 0)
        time.sleep(1.0)
        unwatched = stats.get("captured", 0) - before
        require(unwatched <= 2 and not relay.status()["pulling"], contract, f"unwatched, the target stops capturing ({unwatched} in 1 s)")
        relay.watching(+1)
        time.sleep(0.3)
        before = stats.get("captured", 0)
        time.sleep(1.0)
        watched = stats.get("captured", 0) - before
        relay.watching(-1)
        require(watched >= 15 and relay.status()["fps"] >= 10, contract, f"watched, frames flow ({watched}/s, relay {relay.status()['fps']} fps)")
        pb.live_switch(CHAT, folder, False, viewer="v1")
        require(not (live / "enabled").exists() and live_view.get(CHAT) is None, contract, "Return closes the channel and removes the marker")
        deadline = time.monotonic() + 3
        summary = None
        while time.monotonic() < deadline:
            play_recent._cache.clear()
            summary = play_recent.summary(root, folder, pb.load(folder))
            if summary and summary["source"] == "neyvia":
                break
            time.sleep(0.05)
        require(summary and summary["source"] == "neyvia" and summary["count"] >= 5 and summary["sameBuild"] is True, contract,
                f"the run just played becomes the card's last run ({summary})")
        frames: list[bytes] = []
        sent = play_recent.stream(root, folder, pb.load(folder), frames.append)
        heads = [live_view.HEAD.unpack(frame[:24]) for frame in frames]
        require(sent == summary["count"] and heads[0][1] == sent - 1 and all(head[4] == live_view.JPEG for head in heads), contract,
                "the strip streams JPEG frames, newest first")
        return {"startupMs": status["startup"], "capturedUnwatchedPerS": unwatched, "capturedWatchedPerS": watched,
                "strip": {k: summary[k] for k in ("source", "count", "seconds", "sameBuild")}}
    finally:
        stop.append(True)
        live_view.close(CHAT)


def self_check(scratch=None) -> dict:
    from . import playable_build as pb
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-playable-")).resolve() / "playable"
    root = base / "neyvia"
    root.mkdir(parents=True, exist_ok=True)
    cases, skipped = [], []
    for case, ident, procedure, sub in (("play.receipt", "chat.play.receipt", _receipt_procedure, "a"),
                                        ("play.run", "chat.play.run", _run_procedure, "b"),
                                        ("chat.play.check-types", "chat.play.check-types", _types_procedure, "c"),
                                        ("chat.play.behavior", "chat.play.behavior", _behavior_procedure, "d"),
                                        ("chat.play.behavior-rejection", "chat.play.behavior-rejection", _rejection_procedure, "e"),
                                        ("chat.play.forge-receipt", "chat.play.forge-receipt", _forge_procedure, "f"),
                                        ("chat.play.live-strip", "chat.play.live-strip", _live_strip_procedure, "g")):
        if not wants(ident):
            continue
        row = {"id": case, "contracts": [ident], "ok": False}
        try:
            row.update(observed=procedure(root, base / sub), ok=True)
        except pb.ObserverUnavailable as error:  # a missing tool is not a failed check, and not a passed one either
            skipped.append({"contract": ident, "status": "skipped", "reason": str(error)})
            continue
        except Exception as error:  # noqa: BLE001 - every case reports its own failure
            row["error"] = f"{type(error).__name__}: {error}"
        cases.append(row)
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases, "skipped": skipped,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]}),
            "boundary": "scratch fixtures: Python on/off/launch, busy file, frames and real headless HTML DOM clicks; proves receipt integrity and exact DOM text only, plus the live channel and last-run strip against an in-process stand-in target (the protocol, not a real game's fps); no native game/combat, live chat or model"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
