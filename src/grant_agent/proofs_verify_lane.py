"""Verify-lane contracts (1 Nov night run): a release that can check itself, a self-check read as green or red,
workers that cannot write the live install, chat summaries that appear or say why, old questions that stop
counting as needing a person, finished reports that show what was checked, and the two read-only live readers.

Everything runs on scratch folders and in this process: fake brokers, a stand-in model, canned web answers.
No live service, chat, model or provider is touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parents[2]
CONTRACTS = ("verify.release.carries-self-check", "verify.self-check.plain", "verify.script.own-service", "verify.worker.wall",
             "verify.summary.appears-or-says-why", "verify.needs-you.stale-resolved", "verify.done.shows-proof",
             "verify.live.readers", "verify.temporary-root.own-state")


def require(value, contract, message):
    if not value:
        raise ValueError(f"{contract}: {message}")


# ---------------------------------------------------------------- release

def check_release(base: Path) -> dict:
    contract = "verify.release.carries-self-check"
    sys.path.insert(0, str(REPO / "scripts"))
    try:
        import nx_promote
    finally:
        sys.path.remove(str(REPO / "scripts"))
    source, backend = base / "src-tree", base / "backend"
    (source / "scripts" / "__pycache__").mkdir(parents=True)
    (source / "scripts" / "evidence").mkdir()
    for name in nx_promote.RELEASE_SCRIPTS:
        (source / "scripts" / name).write_text("print('x')\n", encoding="utf-8")
    (source / "scripts" / "__pycache__" / "x.pyc").write_bytes(b"x")
    (source / "scripts" / "evidence" / "big.bin").write_bytes(b"x")
    nx_promote.copy_release_scripts(source, backend)
    copied = sorted(p.name for p in (backend / "scripts").iterdir())
    require(set(nx_promote.RELEASE_SCRIPTS) <= set(copied), contract, f"release scripts missing: {copied}")
    require("evidence" not in copied and "__pycache__" not in copied, contract, "evidence or bytecode was packed")
    (source / "scripts" / "gate.py").unlink()
    shutil.rmtree(backend)
    try:
        nx_promote.copy_release_scripts(source, backend)
    except RuntimeError as error:
        refused = str(error)
    else:
        raise ValueError(f"{contract}: a release without gate.py was accepted")
    # The release's own check: a script that fails makes the packer refuse the release.
    (backend / "scripts").mkdir(parents=True, exist_ok=True)
    (backend / "scripts" / "cl_compile_manuals.py").write_text("import sys; print('drift'); sys.exit(1)\n", encoding="utf-8")
    try:
        nx_promote.release_self_check(backend)
    except RuntimeError as error:
        check_failed = "drift" in str(error)
    else:
        check_failed = False
    require(check_failed, contract, "a release whose own manual check fails was accepted")
    (backend / "scripts" / "cl_compile_manuals.py").write_text("print('fine')\n", encoding="utf-8")
    nx_promote.release_self_check(backend)
    from . import neyvia_apply
    require({"cl_compile_manuals.py", "gate.py", "run_web_backend.py"} <= set(neyvia_apply.RELEASE_SCRIPTS), contract,
            "Apply update does not carry the self-check scripts")
    help_text = subprocess.run([sys.executable, str(REPO / "scripts" / "cl_compile_manuals.py"), "--help"], capture_output=True,
                               text=True, timeout=120).stdout
    require("--manuals-only" in help_text, contract, "the manual compiler cannot check a frozen release")
    from .contract_gate import is_release
    (base / "rel" / "backend").mkdir(parents=True)
    (base / "rel" / "release.json").write_text("{}", encoding="utf-8")
    require(is_release(base / "rel" / "backend") and not is_release(base), contract, "release folder not recognised")
    require(is_release(REPO) == (REPO.name == "backend" and (REPO.parent / "release.json").is_file()), contract, "this folder is misjudged")
    return {"id": contract, "contracts": [contract], "ok": True,
            "observed": {"copied": copied, "refusedWithout": refused[:120], "badSelfCheckRefused": True}}


# ---------------------------------------------------------------- plain self-check

def check_plain(base: Path) -> dict:
    contract = "verify.self-check.plain"
    from . import proof_readiness as ready
    green = ready.plain({"state": "passed", "complete": True})
    red = ready.plain({"state": "failed", "failureCount": 1, "failures": [{"claim": "store", "error": "the list was empty"}]})
    slow = ready.plain({"state": "partial", "waiting": 1, "counts": {"groups": 3, "passed": 2, "notRun": 1}, "failures": [],
                        "notRun": [{"claim": "store", "error": "It did not finish in 300 s."}]})
    missing = ready.plain({"state": "failed", "failureCount": 1, "failures": [
        {"claim": "cl-compile", "error": "python: can't open file 'x/scripts/cl_compile_manuals.py'"}]})
    require(green["verdict"] == "green" and green["fix"] is None, contract, "a passed check was not plain green")
    require(red["verdict"] == "red" and red["failed"][0]["why"] and red["fix"]["label"], contract, "red lacks cause or fix")
    require("store failed: the list was empty" in red["fix"]["label"], contract, "the fix line does not name what failed")
    require(slow["verdict"] == "partial" and not slow["failed"] and slow["notRun"][0]["why"] == "It did not finish in 300 s."
            and slow["fix"]["action"] == "rerun", contract, "an unfinished check was not plain")
    require(missing["fix"]["tool"] == "update_apply", contract, "missing script not pointed at Apply update")
    require(ready.plain({"state": "running"})["verdict"] == "checking" and ready.plain({})["verdict"] == "unknown", contract,
            "running/unknown not plain")
    # The receipt carries the plain verdict next to its own fields, read from a real receipt file.
    (base / "state" / ".agent_control" / "proofs").mkdir(parents=True)
    ready._write(base / "state", {"state": "failed", "failureCount": 1, "failures": [{"claim": "a", "error": "b"}], "pid": os.getpid()})
    shown = ready.status(base / "state")
    require(shown["plain"]["verdict"] == "red" and shown["state"] == "failed", contract, "status lost the plain verdict")
    return {"id": contract, "contracts": [contract], "ok": True, "observed": {"green": green["headline"], "red": red["headline"],
                                                                              "fix": red["fix"]["label"]}}


# ---------------------------------------------------------------- walled workers

def check_own_service(base: Path) -> dict:
    """No script reaches the Neyvia in use by leaving the address out (15 Dec: a run without one started a real helper there)."""
    contract = "verify.script.own-service"
    import runpy
    from . import worker_wall
    own, other = base / "own-service", base / "other-service"
    for root in (own, other):
        worker_wall.mark_walled(root)
    asked: list[str] = []
    said: dict = {}

    class Opener:
        def open(self, url, timeout=0):
            asked.append(url)
            return __import__("contextlib").closing(__import__("io").BytesIO(json.dumps(said).encode()))

    real = worker_wall.urllib.request.build_opener
    worker_wall.urllib.request.build_opener = lambda *handlers: Opener()

    def refused(url, root=None) -> str:
        try:
            worker_wall.own_service(url, root)
        except ValueError as exc:
            return str(exc)
        return ""
    try:
        for url in (None, "", "http://127.0.0.1:47881", "http://localhost:47881/", "http://127.0.0.1", "http://example.com:48300"):
            require(refused(url) and not asked, contract, f"{url!r} was accepted or asked")
        require("not this script's own" in refused("http://127.0.0.1:48300") and asked == ["http://127.0.0.1:48300/health"], contract,
                "a service that does not say it is a test service was accepted, or more than its health was read")
        said["walled"] = worker_wall.walled_id(other)
        require("not this script's own" in refused("http://127.0.0.1:48300", own), contract, "another run's test service was taken for this one")
        said["walled"] = worker_wall.walled_id(own)
        require(worker_wall.own_service("http://127.0.0.1:48300/", own) == "http://127.0.0.1:48300", contract, "the script's own service was refused")
    finally:
        worker_wall.urllib.request.build_opener = real
    require(worker_wall.walled_id(base / "unmarked") == "", contract, "a service in use would say it is a test service")

    repo = Path(__file__).resolve().parents[2]
    kept = {key: os.environ.pop(key, None) for key in ("NEYVIA_UI_BACKEND_URL", "NEYVIA_BACKEND", "NEYVIA_RUN_ID", worker_wall.MARK)}
    try:
        for copy in ("plugins/neyvia-core/mcp", "plugins/neyvia/core/mcp"):
            pack = base / copy.replace("/", ".") / "mcp"
            pack.mkdir(parents=True)
            for source in (repo / copy).glob("*.py"):
                (pack / source.name).write_bytes(source.read_bytes())
            (pack.parent / "parity.json").write_bytes((repo / copy).parent.joinpath("parity.json").read_bytes())
            backend = runpy.run_path(str(pack / "neyvia_mcp.py"))["Backend"]
            os.environ[worker_wall.MARK] = "1"
            require("does not talk to the Neyvia in use" in (backend().refusal or "") and "does not talk to the Neyvia in use" in (backend("http://127.0.0.1:47881").refusal or "")
                    and backend("http://127.0.0.1:48300").refusal is None, contract, f"{copy}: a walled run falls back to the Neyvia in use")
            (pack.parent / "adapter.json").write_text(json.dumps({"backend": "http://127.0.0.1:48300"}), encoding="utf-8")
            require(backend().base == "http://127.0.0.1:48300", contract, f"{copy}: an installed pack forgets the address it was set up for")
            del os.environ[worker_wall.MARK]
    finally:
        os.environ.pop(worker_wall.MARK, None)
        os.environ.update({key: value for key, value in kept.items() if value is not None})

    adapter = r"mcp/(?:pack_server|neyvia_mcp)\.py"
    starts = re.compile(r"""\bBackend['"\]]*\(|(?:Popen|spawn|child|args['"]?:)[^\n]{0,160}""" + adapter)
    loose = []
    for path in sorted([*(repo / "scripts").glob("*.py"), *(repo / "scripts").glob("*.*js"), *(repo / "bench").rglob("*.py")]):
        text = path.read_text(encoding="utf-8", errors="replace").replace("FluxioWebBackend(", "")
        if re.search(adapter, text) and starts.search(text) and not re.search(r"own_?service[\"'\]]*\(|Backend['\"\]]*\([^)]*server_port", text, re.I):
            loose.append(path.name)
    require(not loose, contract, "these scripts start an adapter without showing the service is their own: " + ", ".join(loose))
    return {"id": contract, "contracts": [contract], "ok": True, "observed": {"refusedBeforeSending": 6, "scriptsLoose": 0}}


def check_wall(base: Path) -> dict:
    contract = "verify.worker.wall"
    from . import proof_credential_guard, worker_wall
    main = Path(os.environ.get("NX_MAIN_TREE") or Path.home() / "Projects/Neyvia")
    inherited = {"PATH": os.environ.get("PATH", ""), "NEYVIA_UI_STATE_ROOT": str(main), "NEYVIA_UI_BACKEND_URL": "http://127.0.0.1:47881",
                 "NEYVIA_RUN_ID": "run-live", "NEYVIA_MOD_TOKEN": "t", "OPENCODE_API_KEY": "k", "HARMLESS": "1"}
    stripped = worker_wall.strip_live(inherited, site="proof", log=False)
    bare = worker_wall.strip_live(inherited, log=False, credentials=True)
    require(not worker_wall.leaks(bare) and bare["HARMLESS"] == "1" and bare[worker_wall.MARK] == "1", contract,
            "a stripped environment still points at the live install or lost an ordinary name")
    require(worker_wall.leaks(stripped) == ["OPENCODE_API_KEY"] and "OPENCODE_API_KEY" not in bare, contract,
            "provider keys are not kept for a real-model proof and dropped for credential-free children")
    own = base / "worker-state"
    # Which ports are free is asked of a stand-in socket here (proofs may only touch the ports assigned to them):
    # the first two ports of the block are "taken", so the next free one must be chosen, never 47881.
    taken = {worker_wall.PORT_BLOCK[0], worker_wall.PORT_BLOCK[0] + 1}

    class Probe:
        def __init__(self, *args, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def settimeout(self, value):
            pass

        def connect_ex(self, address):
            return 0 if address[1] in taken else 1

    real_socket = worker_wall.socket
    worker_wall.socket = SimpleNamespace(socket=Probe)
    try:
        port = worker_wall.free_ports(1)[0]
        pair = worker_wall.free_ports(2)
    finally:
        worker_wall.socket = real_socket
    require(port == worker_wall.PORT_BLOCK[0] + 2 and pair == [port, port + 1], contract, f"free ports chosen {port}, {pair}")
    env = worker_wall.walled_env(inherited, state_root=own, port=port, site="proof")
    require(env["NEYVIA_UI_STATE_ROOT"] == str(own.resolve()) and env["NEYVIA_UI_BACKEND_URL"].endswith(f":{port}"), contract,
            "walled environment does not name the worker's own folder and port")
    require(Path(env["NEYVIA_TASK_MEMORY_ROOT"]).resolve().is_relative_to(own.resolve()), contract,
            "the walled worker's task memory is not inside its own folder")
    require(port != worker_wall.LIVE_PORT and worker_wall.PORT_BLOCK[0] <= port <= worker_wall.PORT_BLOCK[1], contract,
            "walled port is outside the walled block")
    require(not worker_wall.leaks(env, own), contract, "walled environment leaks " + ",".join(worker_wall.leaks(env, own)))
    require(proof_credential_guard.disposable(own), contract, "a walled folder is not treated as its own state")
    for live in (main, main / ".neyvia", main / ".agent_control"):
        try:
            worker_wall.walled_env(inherited, state_root=live)
        except ValueError:
            continue
        raise ValueError(f"{contract}: a walled worker was given the live folder {live}")
    # A program a walled check starts without an address never reaches the Neyvia in use: not from Neyvia's own code, and
    # not from the pack's client, whose usual address is that one (15 Dec: a test left a real helper, memory and claim).
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    tries = "\n".join([
        "import sys, socket, runpy, grant_agent",
        "said = []",
        "for port in (47881, 47880):",
        "    try: socket.create_connection(('127.0.0.1', port), 2).close(); said.append('reached')",
        "    except PermissionError as error: said.append(str(error))",
        "    except OSError as error: said.append('tried: ' + str(error))",
        "said.append(runpy.run_path(sys.argv[1])['Backend']().refusal or 'the pack client would call it')",
        "print(' | '.join(said))"])
    repo = Path(__file__).resolve().parents[2]
    child = subprocess.run([sys.executable, "-c", tries, str(repo / "plugins/neyvia-core/mcp/neyvia_mcp.py")], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=60, cwd=base, **hidden_windows_subprocess_kwargs(),
                           env={**worker_wall.strip_live(log=False, credentials=True), "PYTHONPATH": str(repo / "src")})
    said = child.stdout.strip().split(" | ")
    require(len(said) == 3 and all("does not talk to the Neyvia in use" in line for line in said), contract,
            "a program a check started can reach the Neyvia in use: " + (child.stdout + child.stderr)[-600:])
    # A shell whose state folder is the live tree never gets a log line written into it.
    before = (main / ".neyvia" / "wall-log.jsonl").stat().st_mtime_ns if (main / ".neyvia" / "wall-log.jsonl").exists() else None
    worker_wall.strip_live({**inherited, "NEYVIA_UI_STATE_ROOT": str(main)}, site="proof")
    after = (main / ".neyvia" / "wall-log.jsonl").stat().st_mtime_ns if (main / ".neyvia" / "wall-log.jsonl").exists() else None
    require(before == after, contract, "the wall wrote its log into the main tree")
    return {"id": contract, "contracts": [contract], "ok": True,
            "observed": {"walledPort": port, "stateRoot": env["NEYVIA_UI_STATE_ROOT"], "children": said, "notPassed": sorted(set(inherited) - set(stripped))}}


# ---------------------------------------------------------------- summaries

def check_summaries(base: Path) -> dict:
    contract = "verify.summary.appears-or-says-why"
    from . import autopilot_model, connected_story, connected_story_account, connected_story_summary as css, story_summary_fill as fill
    ids = {"m1", "m2"}
    kept = css.validate({"sentences": [{"text": "Paul asked for X.", "sources": ["m1", "nope"]},
                                       {"text": "Made up.", "sources": ["nope"]}, {"text": "  ", "sources": ["m1"]},
                                       {"text": "Long. " * 200 + "end", "sources": ["m2"]}]}, ids)
    require(len(kept) == 2 and kept[0]["sources"] == ["m1"], contract, "a slightly flawed answer was thrown away whole")
    try:
        css.validate({"sentences": [{"text": "Nothing real.", "sources": ["zz"]}]}, ids)
    except css.SummaryRejected as error:
        why = error.reason
    else:
        raise ValueError(f"{contract}: an answer with no real source was shown")
    require("pointed back" in why, contract, "rejection reason is not plain")
    # Moment ids written into the prose (seen on a real chat, 2 Nov: "... the third. [1d7f188b-...]") are presented
    # through the sentence's own sources: known ids leave the prose, unknown id-shaped ones leave it but stay listed as
    # unknownSources (never sources), and ordinary brackets/parentheses stay exactly as written.
    uid, msg = "1d7f188b-8716-4aeb-b98d-6ce8f49c2c02", "msg_011CgdFd2nXLaZRy42yPrLLK:1"
    inline = css.validate({"sentences": [{"text": f"Work was split between three workers. [{uid}]", "sources": [uid]},
                                         {"text": f"The plan waits on approval [{uid}, {msg}].", "sources": [uid]},
                                         {"text": f"[{msg}]", "sources": [uid]},
                                         {"text": "Uses [GPT-6 Luna] on [draft] f(x) in commit (9c6665722).", "sources": [uid]}]}, {uid})
    require([row["text"] for row in inline] == ["Work was split between three workers.", "The plan waits on approval.",
                                                "Uses [GPT-6 Luna] on [draft] f(x) in commit (9c6665722)."]
            and inline[1]["unknownSources"] == [msg] and all(row["sources"] == [uid] for row in inline), contract,
            f"inline moment ids were not presented through the sources: {inline}")
    bound = css.validate({"sentences": [{"text": f"Read the [HTTP_STATUS200] field and [GPU_ENABLED123] switch. [{msg}]", "sources": [uid]}]}, {uid, msg})
    require(bound[0]["text"] == "Read the [HTTP_STATUS200] field and [GPU_ENABLED123] switch."
            and bound[0]["sources"] == [uid, msg] and not bound[0].get("unknownSources"), contract,
            "ordinary bracketed code changed or a validated inline moment lost its source link")
    reasons = [css.explain(RuntimeError(text)) for text in ("HTTP 429 rate limit", "timed out", "Codex CLI is unavailable", "401 api key")]
    require(all(r.endswith(".") and len(r) > 25 for r in reasons) and len(set(reasons)) == 4, contract, "failure reasons are not plain and distinct")
    # A real summary() call with a stand-in model: appears when the model answers, says why when it does not.
    items = [{"id": "i1", "kind": "user", "seq": 1, "at": "2026-11-01T00:00:00Z", "data": {"text": "Please fix X"}},
             {"id": "i2", "kind": "assistant", "seq": 2, "at": "2026-11-01T00:01:00Z", "data": {"text": "Fixed X."}}]
    rows = [{"id": "m1", "itemId": "i1", "seq": 1, "kind": "user", "text": "Please fix X", "status": None, "replyTo": None},
            {"id": "m2", "itemId": "i2", "seq": 2, "kind": "report", "text": "Fixed X.", "status": None, "replyTo": None}]
    original = autopilot_model.decide
    outcome = {}
    try:
        for label, behaviour in (("ready", lambda *a, **k: {"answer": {"sentences": [{"text": "X was fixed.", "sources": ["m2"]}]}, "receiptPath": "r"}),
                                 ("unavailable", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("HTTP 429 rate limit")))):
            autopilot_model.decide = behaviour
            root = base / ("summary-" + label)
            root.mkdir(parents=True)
            session = "external:codex:proof:" + label
            css.summary(root, session, items, rows, {}, True)
            for _ in range(100):
                outcome[label] = css.summary(root, session, items, rows, {}, True)
                if outcome[label]["state"] in ("ready", "unavailable"):
                    break
                time.sleep(0.1)
    finally:
        autopilot_model.decide = original
    require(outcome["ready"]["state"] == "ready" and outcome["ready"]["sentences"], contract, "a model answer did not become a summary")
    require(outcome["unavailable"]["state"] == "unavailable" and "busy" in outcome["unavailable"]["reason"], contract,
            "a failed summary does not say why")
    # A summary saved before the presentation existed shows no raw ids either, and its Sources still open real moments.
    root = base / "summary-saved"
    session = "external:claude-code:proof:saved"
    saved_path = root / ".neyvia" / "story-summaries" / (hashlib.sha256(session.encode()).hexdigest() + ".json")
    saved_path.parent.mkdir(parents=True)
    saved_path.write_text(json.dumps({"digest": "older", "sentences": [{"text": "Paul asked for X. [m1]", "sources": ["m1"]},
                                                                       {"text": "X was fixed (m2, msg_0000000000OLDONE:1).", "sources": ["m2"]}],
                                      "complete": True, "throughSeq": 2}), encoding="utf-8")
    autopilot_model.decide = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("HTTP 429 rate limit"))
    try:
        shown = css.summary(root, session, items, rows, {}, True)["sentences"]
        # summary() schedules the refresh. Drain its earlier queued work while the
        # confined model is still installed, before restoring the real provider.
        css._pool.submit(lambda: None).result(timeout=5)
    finally:
        autopilot_model.decide = original
    require([row["text"] for row in shown] == ["Paul asked for X.", "X was fixed."] and shown[1]["sources"] == ["m2"]
            and shown[1]["unknownSources"] == ["msg_0000000000OLDONE:1"], contract, f"saved prose kept raw ids: {shown}")
    # 11 Dec: a summary written mid-turn ("not yet provided") stayed after the reply landed inside the 60 s window.
    # The latest state asked about is written once the window opens, so a finished chat never keeps the mid-turn line.
    seen = []
    autopilot_model.decide = lambda payload, *a, **k: (seen.append(len(json.loads(payload)["records"])) or
                                                       {"answer": {"sentences": [{"text": "Asked for X.", "sources": ["m1"]}]}, "receiptPath": "r"})
    root = base / "summary-midturn"
    root.mkdir(parents=True)
    session = "external:codex:proof:midturn"
    try:
        css.summary(root, session, items[:1], rows[:1], {}, False)
        css._pool.submit(lambda: None).result(timeout=5)
        entry = css._entries[(str(root.resolve()), session)]
        late = css.summary(root, session, items, rows, {}, True)
        require(late["state"] != "ready" and entry.get("timer") and entry.get("next"), contract,
                "the reply inside the 60 s window was not kept for a later summary")
        entry["timer"].cancel()
        entry["attempted"] -= 61
        entry["timer"].function()
        css._pool.submit(lambda: None).result(timeout=5)
        final = css.summary(root, session, items, rows, {}, True)
    finally:
        autopilot_model.decide = original
    require(seen == [1, 2] and final["state"] == "ready", contract, f"the finished chat kept the mid-turn summary: writes {seen}, {final['state']}")
    # The background pass: working chats first, recent before old, a budget, harness chats left alone, reasons kept.
    now = time.time()
    stamp = lambda days: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now - days * 86400))
    sessions = [{"id": "old", "status": "idle", "updated_at": stamp(60)}, {"id": "recent", "status": "idle", "updated_at": stamp(2)},
                {"id": "busy", "status": "working", "updated_at": stamp(40)}, {"id": "gone", "status": "idle", "updated_at": stamp(1)}]

    class Broker:
        def list_sessions(self, **kwargs):
            require(kwargs.get("include_harness") is False and kwargs.get("include_archived") is False, contract, "pass listed harness chats")
            return {"sessions": sessions}

        def read(self, session_id, limit=0):
            if session_id == "gone":
                raise RuntimeError("That session was not found on this PC.")
            return {"items": [{"id": "i"}]}

        def _publish(self, event):
            pass

    order = [row["id"] for row in fill.candidates(Broker(), now=now)]
    require(order == ["busy", "gone", "recent"], contract, f"background pass picked {order}")
    asked, states = [], {"busy": "updating", "recent": "ready"}
    saved = (css.summary, connected_story.moments, connected_story_account.account)
    command, autopilot_model._command = autopilot_model._command, lambda: ["codex"]  # a stand-in: this PC may have no Codex
    css.summary = lambda root, sid, items, rows, facts, complete, **kw: (asked.append(sid) or {"state": states[sid]})
    connected_story.moments = lambda items, extra: [{"id": "m"}]
    connected_story_account.account = lambda items, rows: {}
    try:
        root = base / "fill-root"
        root.mkdir()
        from .ui_command_bus import UICommandBus
        UICommandBus(root).put("settings", {"storyRecaps": True})  # off on a new installation
        done = fill.one_pass(SimpleNamespace(broker=lambda: Broker(), bus=SimpleNamespace(root=root)), now=now)
        status = json.loads((root / ".neyvia" / "story-summaries" / "fill-status.json").read_text(encoding="utf-8"))
        again = fill.one_pass(SimpleNamespace(broker=lambda: Broker(), bus=SimpleNamespace(root=root)), now=now, per_pass=1)
    finally:
        css.summary, connected_story.moments, connected_story_account.account = saved
        autopilot_model._command = command
    require(done["asked"] == 1 and done["ready"] == 1 and done["unavailable"] and "not found" in done["unavailable"][0]["reason"], contract,
            f"pass result {done}")
    require(again["asked"] == 1, contract, "per-pass limit not applied")
    require(status["candidates"] == 3 and status["unavailable"][0]["id"] == "gone", contract, "last pass not kept readable")
    fill._spent(root, add=fill.DAILY_LIMIT)
    # No broker: with the day's summaries used up, the pass must not list or read a chat.
    require(fill.one_pass(SimpleNamespace(broker=lambda: None, bus=SimpleNamespace(root=root)), now=now)["skippedForBudget"], contract,
            "daily budget not applied")
    return {"id": contract, "contracts": [contract], "ok": True, "observed": {"keptSentences": len(kept), "reasons": reasons, "pass": done}}


# ---------------------------------------------------------------- stale needs-you

def check_stale(base: Path) -> dict:
    contract = "verify.needs-you.stale-resolved"
    from . import agent_questions, neyvia_notify, worker_wall
    root = base / "stale-root"
    worker_wall.mark_walled(root)
    owner = neyvia_notify.notifier(root)
    require(Path(owner.bus.root).resolve() == root.resolve(), contract, "the notifier is not on the scratch root")
    owner.expired_at = time.time()  # reading the feed must not end them before the check below does it on purpose
    old = agent_questions.request_question(root, "native-old", "Old question?")
    fresh = agent_questions.request_question(root, "native-new", "Fresh question?")
    neyvia_notify.request_attention(root, "external:neyvia:x:conversation_gone", {"requestId": "req-1", "title": "Approve?"}, run_id="run-gone")
    for ref in ("result:forgotten", "result:fresh"):  # results put up for review: nobody waits on an answer
        neyvia_notify.raise_attention(root, "run", ref, "needs_you", "Result to look at", ref, phase="evidence_ready_for_review")
    long_ago = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 21 * 86400))
    with owner.connect() as db:
        for row in db.execute("SELECT cursor, payload FROM feed").fetchall():
            event = json.loads(row["payload"])
            if event.get("requestId") == old["questionId"] or event["ref"] == "result:forgotten":
                event["at"] = long_ago
                db.execute("UPDATE feed SET payload=? WHERE cursor=?", (json.dumps(event), row["cursor"]))
    runs = root / ".agent_control" / "connected_chats.sqlite3"
    with sqlite3.connect(runs) as db:
        db.execute("CREATE TABLE connected_session_runs (run_id TEXT PRIMARY KEY, state TEXT)")
        db.execute("INSERT INTO connected_session_runs VALUES ('run-gone', 'completed')")
    require(len(owner.feed()["pending"]) == 5, contract, "the seeded questions, approval and results are not waiting")
    ended = owner.expire_stale(every=0)
    reasons = {row["ref"]: row["reason"] for row in ended}
    require(set(reasons) == {"result:forgotten"}, contract, f"ended {len(ended)} items: {ended}")
    require("days ago" in reasons["result:forgotten"], contract, "the reason does not say why")
    pending = {row["ref"] for row in owner.feed()["pending"]}
    require(pending == {"question:" + old["questionId"], "question:" + fresh["questionId"], "request:run-gone:req-1", "result:fresh"}, contract,
            f"a question or an approval must wait for its answer, however old it is: {sorted(pending)}")
    with owner.connect() as db:
        history = [json.loads(r["payload"]) for r in db.execute("SELECT payload FROM feed").fetchall()]
    kept = [e for e in history if e.get("resolvedReason")]
    require([e["ref"] for e in kept] == ["result:forgotten"], contract, "the ended item is not kept in history with its reason")
    stored = {row["questionId"]: row for row in agent_questions.list_questions(root, pending_only=False)}
    require(stored[old["questionId"]]["status"] == stored[fresh["questionId"]]["status"] == "pending", contract,
            "a question was ended by its age alone")
    return {"id": contract, "contracts": [contract], "ok": True, "observed": {"ended": ended, "pendingAfter": sorted(pending)}}


# ---------------------------------------------------------------- done needs proof

def check_proof(base: Path) -> dict:
    contract = "verify.done.shows-proof"
    from .summary_meaning import ended_label, proof
    cases = {"Done.": "unproven", "All done. I ran the build and it passed 12 checks.": "shown",
             "Fixed it. I did not test the mobile layout.": "partial", "Here is how it works in general.": "none",
             "It now works. Nothing run.": "partial", "The tests are still running.": "none"}
    seen = {text: proof(text)["verdict"] for text in cases}
    require(seen == cases, contract, f"verdicts {seen}")
    require(ended_label("Done.") == "Says done, no checks shown" and ended_label("Done. I ran 3 tests and all passed.") == "Turn ended", contract,
            "an unproven 'done' is not marked, or a proven one is")
    require(ended_label("The tests are still running.") == "Stopped, not finished", contract, "unfinished work was labelled done")
    require("did not test" in proof("Fixed it. I did not test the mobile layout.")["notChecked"][0], contract, "what was not checked is not named")
    from .agents_overview import node
    row = node("a", "sessions", "t", {"state": "done", "lastReport": "Done."})
    require(row["outcomeLabel"] == "Says done, no checks shown" and row["proof"]["verdict"] == "unproven", contract,
            "the overview does not carry the marking")
    # The browser reads the same rules: its label agrees with the backend's for every sample.
    script = base / "twin.mjs"
    script.write_text("import { endedLabel } from " + json.dumps((REPO / "web/src/neyvia/next/nxSummaryMeaning.js").as_uri()) + ";\n"
                      "console.log(JSON.stringify(" + json.dumps(list(cases)) + ".map(endedLabel)));\n", encoding="utf-8")
    # A frozen release ships the built interface, not web/src: the browser twin is compared where the source exists.
    node_path = shutil.which("node") if (REPO / "web/src/neyvia/next/nxSummaryMeaning.js").is_file() else None
    twin = None
    if node_path:
        result = subprocess.run([node_path, str(script)], capture_output=True, text=True, timeout=60, cwd=str(base))
        require(result.returncode == 0, contract, "the browser rules did not load: " + result.stderr[-200:])
        twin = json.loads(result.stdout)
        require(twin == [ended_label(text) for text in cases], contract, f"browser and backend labels differ: {twin}")
    return {"id": contract, "contracts": [contract], "ok": True, "observed": {"verdicts": seen, "browserTwin": twin}}


# ---------------------------------------------------------------- live readers

def _canned(bell):
    """What a healthy Neyvia answers to the post-switch check's read-only requests (no socket is opened)."""
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())

    def get(self, path, timeout=20):
        route = path.split("?")[0]
        if route == "/api/health":
            return 200, {"ok": True, "selfCheck": "passed"}
        if route == "/api/ui/dictation/status":
            return 200, {"ok": True, "data": {"state": "ready", "provider": "local"}}
        if route == "/api/ui/attention":
            return 200, {"ok": True, "data": {"unread": bell, "pending": [{"title": "Pick a colour", "at": now}]}}
        if route == "/api/ui/sidebar":
            return 200, {"ok": True, "data": {"sessions": [{"id": "c", "title": "A chat", "updated_at": now}]}}
        return 404, None
    return get


def check_readers(base: Path) -> dict:
    contract = "verify.live.readers"
    scripts = REPO / "scripts"
    state = base / "live-like"
    (state / ".neyvia").mkdir(parents=True)
    (state / ".neyvia" / "dictation.json").write_text('{"provider": "local"}\n', encoding="utf-8")
    snapshot = base / "snap.json"
    first = subprocess.run([sys.executable, str(scripts / "live_leftovers.py"), "snapshot", "--root", str(state), "--out", str(snapshot)],
                           capture_output=True, text=True, timeout=120)
    require(first.returncode == 0 and snapshot.is_file(), contract, "snapshot failed: " + first.stderr[-200:])
    quiet = subprocess.run([sys.executable, str(scripts / "live_leftovers.py"), "report", "--since", str(snapshot), "--root", str(state)],
                           capture_output=True, text=True, timeout=120)
    require(quiet.returncode == 0 and "No watched item changed" in quiet.stdout, contract, "an unchanged install was reported: " + quiet.stdout[-200:])
    before = (state / ".neyvia" / "dictation.json").read_bytes()
    (state / ".neyvia" / "dictation.json").write_text('{"provider": "local", "phrase": "acceptance note fixture"}\n', encoding="utf-8")
    leaked = subprocess.run([sys.executable, str(scripts / "live_leftovers.py"), "report", "--since", str(snapshot), "--root", str(state)],
                            capture_output=True, text=True, timeout=120)
    require(leaked.returncode == 1 and "voice settings" in leaked.stdout, contract, "planted test data not reported: " + leaked.stdout[-300:])
    require(before != (state / ".neyvia" / "dictation.json").read_bytes(), contract, "fixture was not planted")
    # live_check reads a service only through Api.get; here that read is answered from memory, so no port is used.
    import contextlib
    import importlib.util
    import io
    spec = importlib.util.spec_from_file_location("live_check_under_proof", scripts / "live_check.py")
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
    outputs = []
    for bell in (1, 4):
        reader.Api.get = _canned(bell)
        captured = io.StringIO()
        with contextlib.redirect_stdout(captured):
            code = reader.main(["48999", "--root", str(state), "--token", "t"])
        outputs.append((code, captured.getvalue()))
    (good_code, good_text), (bad_code, bad_text) = outputs
    require(good_code == 0 and "Everything checked is fine" in good_text, contract, "healthy service reported wrong: " + good_text[-400:])
    require(bad_code == 1 and "the bell says 4 but the Needs-you list has 1" in bad_text, contract,
            "a wrong bell count was not reported: " + bad_text[-400:])
    return {"id": contract, "contracts": [contract], "ok": True,
            "observed": {"leftoversExit": [quiet.returncode, leaked.returncode], "liveCheckExit": [good_code, bad_code]}}


def check_temporary_root(base: Path) -> dict:
    """11 Dec: an agent tried the notice store on a temporary folder from its chat's shell, and wrote into Paul's bell."""
    contract = "verify.temporary-root.own-state"
    from unittest.mock import patch
    from .ui_command_bus import state_root
    live = Path(os.environ.get("NX_MAIN_TREE") or Path.home() / "Projects/Neyvia")  # only named: state_root writes nothing
    with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"NEYVIA_UI_STATE_ROOT": str(live)}):
        temporary, project = state_root(Path(folder)), state_root(live.parent / "some-project")
        own = Path(folder).resolve()
        with patch.dict(os.environ, {"NEYVIA_UI_STATE_ROOT": str(own / "state")}):
            named = state_root(own / "project")
    require(temporary == own, contract, f"a temporary folder's state is kept in {temporary}")
    require(project == live.resolve(), contract, "a project folder no longer uses the state folder its chat names")
    require(named == own / "state", contract, "a test that names its own state folder lost it")
    return {"id": contract, "contracts": [contract], "ok": True, "observed": {"temporary": "own", "project": "live"}}


CHECKS = (check_release, check_plain, check_own_service, check_wall, check_summaries, check_stale, check_proof, check_readers, check_temporary_root)


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    from . import worker_wall
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-verify-lane-")).resolve()
    shutil.rmtree(base, ignore_errors=True)
    base.mkdir(parents=True)
    worker_wall.mark_walled(base)
    cases = []
    for contract, check in zip(CONTRACTS, CHECKS, strict=True):
        if wants(contract):
            folder = base / contract
            folder.mkdir()
            cases.append(check(folder))
    return {"ok": bool(cases), "cases": cases, "contracts": sorted({c for case in cases for c in case["contracts"]}),
            "boundary": "scratch folders, fake brokers, a stand-in model, a stand-in socket and canned web answers; no port is opened; "
                        "no live service, chat, model or provider; the live folders are only compared, never written"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
