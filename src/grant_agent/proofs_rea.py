"""Contracts for the rea toolset (reverse engineering with Evidence) and the game-mod workflow, checked where the effect happens."""
from __future__ import annotations

from .runs_root import runs_root
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import zipfile
from pathlib import Path
from unittest import mock

CONTRACTS = ("rea.evidence.recorded", "rea.sensitive.refused", "rea.managed.il-trace", "rea.javascript.graph", "rea.security.offline-readonly",
             "rea.upstream.allowlist", "rea.unknowns.ledger", "gamedev.mod.create-verify-sandbox", "gamedev.mod.run-headless",
             "rea.hashlink.hooks", "rea.hashlink.patch-build", "rea.hashlink.build-observer", "rea.hashlink.instrumentation", "rea.hashlink.runtime-preflight")
LUANTI_ENV = "NEYVIA_REA_LUANTI"
LUANTI_DEFAULT = runs_root() / "night-15oct/downloads/luanti/luanti-5.17.0-win64"
HASHLINK_ENV = "NEYVIA_REA_HASHLINK"
HASHLINK_DEFAULT = Path(r"C:\Program Files (x86)\Steam\steamapps\common\Dead Cells\deadcells.exe")


class ProofFailure(AssertionError):
    """Raised by _require; deliberately not a ValueError so refusal checks (`except ValueError`) can never swallow a failed assertion."""


def _require(condition, identity, message):
    if not condition:
        raise ProofFailure(f"Contract {identity}: {message}")


def _tree_hash(folder: Path) -> str:
    digest = hashlib.sha256()
    for directory, folders, files in os.walk(folder):
        folders.sort()
        for name in sorted(files):
            file = Path(directory) / name
            digest.update(file.relative_to(folder).as_posix().encode())
            digest.update(file.read_bytes())
    return digest.hexdigest()


# ---------------------------------------------------------------- rea evidence and refusals

def check_evidence(root: Path, scratch: Path) -> dict:
    from .neyvia_rea import Evidence, handle
    identity = "rea.evidence.recorded"
    archive = scratch / "fixture.zip"
    with zipfile.ZipFile(archive, "w") as zipped:
        zipped.writestr("a/readme.txt", "hello")
        zipped.writestr("b/data.bin", b"\x00" * 64)
    first = handle(root, "rea.archive", {"path": str(archive)})
    second = handle(root, "rea.archive", {"path": str(archive)})
    envelope = first["evidence"]
    _require(re.fullmatch(r"[0-9a-f]{64}", envelope["evidenceId"] or ""), identity, "evidenceId must be a sha256")
    _require(envelope["evidenceId"] == second["evidence"]["evidenceId"], identity, "the same inputs must replay the same Evidence id")
    _require(first["subject"]["sha256"] == hashlib.sha256(archive.read_bytes()).hexdigest(), identity, "subject hash must be the file's sha256")
    _require(first["untrustedContent"] is True and isinstance(first["limitations"], list), identity, "results carry untrustedContent and limitations")
    ledger = Evidence(root)
    record = ledger.get(envelope["evidenceId"])
    canonical = json.dumps({k: record[k] for k in record if k not in {"recordedAt", "evidenceId", "summary", "result"}}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    _require(hashlib.sha256(canonical.encode("utf-8")).hexdigest() == envelope["evidenceId"], identity, "evidenceId must be the sha256 of the canonical record")
    payload = json.dumps(record["result"], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    _require(hashlib.sha256(payload.encode("utf-8")).hexdigest() == record["resultSha256"], identity, "stored result must match resultSha256")
    _require(record["provider"] and record["operation"] == "rea.archive" and record["confidence"] in {"observed", "derived", "inferred"}
             and record["authority"] in {"shipped-artifact", "controlled-replay", "external-service", "analyst-inference"}, identity, "record must carry provider, operation, confidence and authority")
    listed = handle(root, "rea.evidence", {"subject": "fixture.zip"})
    _require(any(r["evidenceId"] == envelope["evidenceId"] for r in listed["records"]), identity, "the index must list the record by subject")
    fetched = handle(root, "rea.evidence", {"evidenceId": envelope["evidenceId"]})
    _require(fetched["record"]["evidenceId"] == envelope["evidenceId"], identity, "evidence must be fetchable by id")
    binary = handle(root, "rea.binary", {"path": os.path.realpath(sys.executable), "view": "summary"})
    headline = binary["headline"]  # a Mac program is summed up by its processor slices, the others by their sections
    parsed = bool(headline["slices"]) and headline["fileType"] == "execute" if binary["format"] == "macho" else headline["sections"] > 0
    _require(binary["format"] in {"pe", "elf", "macho"} and parsed, identity, "the interpreter binary must parse with its parts")
    database = scratch / "fixture.sqlite3"
    with sqlite3.connect(database) as connection:
        connection.execute("create table notes(id integer primary key, body text)")
        connection.execute("insert into notes(body) values ('night')")
    rows = handle(root, "rea.sqlite", {"path": str(database), "table": "notes", "limit": 5})
    _require(any(t.get("name") == "notes" for t in rows["tables"]) and rows["evidence"]["evidenceId"], identity, "sqlite schema must be read read-only with Evidence")
    export = handle(root, "rea.evidence_export", {"path": "bundle.json", "evidenceIds": [envelope["evidenceId"]]})
    exported = json.loads(Path(export["path"]).read_text(encoding="utf-8"))
    _require(export["records"] == 1 and exported["records"][0]["evidenceId"] == envelope["evidenceId"], identity, "export must hold exactly the selected record")
    try:
        handle(root, "rea.evidence_export", {"path": "bundle.json"})
        _require(False, identity, "export must refuse to overwrite an existing bundle")
    except ValueError as error:
        _require("new .json" in str(error), identity, "overwrite refusal names the rule")
    # Caller-supplied regexes are bounded: Python has no regex timeout, so catastrophic shapes are refused before any scan.
    for bad_pattern in ["(a+)+$", "([a-z]+)*x", "p" * 300, "(unclosed"]:
        try:
            handle(root, "rea.strings", {"path": sys.executable, "pattern": bad_pattern, "limit": 1})
            _require(False, identity, f"pattern {bad_pattern[:20]!r} must be refused")
        except ValueError:
            pass
    matched = handle(root, "rea.archive", {"path": str(archive), "pattern": r"readme\.txt$", "hash": True})
    _require(matched["matched"] == 1 and matched["entries"][0]["sha256"] == hashlib.sha256(b"hello").hexdigest(), identity, "a safe pattern filters entries and hashes stay bounded")
    return {"evidenceId": envelope["evidenceId"], "binary": binary["format"], "export": export["path"]}


def check_sensitive(root: Path, scratch: Path) -> dict:
    from .native_tools import NativeToolRegistry
    from .neyvia_rea import DEFINITIONS, handle
    identity = "rea.sensitive.refused"
    refused = []
    for name in (".codex/auth.json", ".ssh/id_rsa", "project/.env", "project/.env.production", "keys/server.pem", "docs/NAS-runbook.md", "cfg/credentials.json", "aws/.aws/config"):
        target = scratch / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("x", encoding="utf-8")
        before = target.stat().st_atime_ns
        try:
            handle(root, "rea.inspect", {"path": str(target)})
            _require(False, identity, f"{name} must be refused")
        except ValueError as error:
            _require("Refused" in str(error), identity, f"{name} refusal must say Refused")
            refused.append(name)
    ordinary = scratch / "plain" / "notes.txt"
    ordinary.parent.mkdir(parents=True, exist_ok=True)
    ordinary.write_text("plain text file", encoding="utf-8")
    result = handle(root, "rea.inspect", {"path": str(ordinary)})
    _require(result["format"] in {"text", "unknown", "javascript"} or result["format"], identity, "ordinary files are still inspected")
    registry = NativeToolRegistry(root)
    classes = {}
    for name, *_ in DEFINITIONS:
        classes[name] = registry.describe("neyvia." + name)["mutability_class"]
    writers = {"rea.evidence_export", "rea.unknown_record", "rea.unknown_update", "rea.hashlink_build"}
    _require(all(classes[n] == "artifact_write" for n in writers), identity, "ledger writers are artifact_write")
    _require(all(classes[n] == "read" for n in classes if n not in writers), identity, "every inspection is registered read-only")
    _require(registry.describe("neyvia.gamedev.mod_run")["mutability_class"] == "external_action", identity, "mod_run starts a process and is external_action")
    return {"refused": refused, "classes": sorted(set(classes.values()))}


def check_managed(root: Path, scratch: Path) -> dict | None:
    from .neyvia_rea import handle
    identity = "rea.managed.il-trace"
    fixture = next((p for p in sorted(Path(r"C:\Program Files\dotnet\shared\Microsoft.NETCore.App").glob("*/System.Console.dll"), reverse=True)), None) if os.name == "nt" else None
    if fixture is None:
        return None
    identity_view = handle(root, "rea.managed", {"path": str(fixture), "view": "identity"})
    _require(identity_view["assembly"]["name"] == "System.Console" and identity_view["typeCount"] > 10, identity, "identity must name the assembly and count types")
    types = handle(root, "rea.managed", {"path": str(fixture), "view": "types", "query": "Console", "limit": 50})
    _require(any(t["fullName"] == "System.Console" for t in types["types"]), identity, "types view must find System.Console")
    members = handle(root, "rea.managed", {"path": str(fixture), "view": "members", "type": "System.Console", "limit": 400})
    _require(any(m["name"] == "WriteLine" for m in members["methods"]), identity, "members view must list Console.WriteLine")
    calls = handle(root, "rea.managed_calls", {"path": str(fixture), "target": "System.Console::get_Out", "limit": 10})
    _require(calls["matches"] and all(any("get_Out" in h["target"] for h in m["hits"]) for m in calls["matches"]), identity, "Type::Member targets must find callers of Console.get_Out")
    literal = handle(root, "rea.managed_calls", {"path": str(fixture), "literal": "^\\r?\\n$|Console", "limit": 5})
    _require(literal["evidence"]["confidence"] == "derived", identity, "IL traces are derived evidence")
    pinvokes = handle(root, "rea.managed", {"path": str(fixture), "view": "pinvokes"})
    _require(isinstance(pinvokes["pinvokes"], list), identity, "pinvokes view returns a list")
    return {"fixture": str(fixture), "types": identity_view["typeCount"], "callers": len(calls["matches"])}


def check_javascript(root: Path, scratch: Path) -> dict:
    from .neyvia_rea import handle
    identity = "rea.javascript.graph"
    app = scratch / "electron-app"
    (app / "src").mkdir(parents=True, exist_ok=True)
    (app / "package.json").write_text(json.dumps({"name": "night-fixture", "version": "1.0.0", "main": "src/main.js", "dependencies": {"electron": "30.0.0"}}), encoding="utf-8")
    (app / "src" / "main.js").write_text("""const { app, BrowserWindow, ipcMain, shell } = require('electron');
const path = require('path');
const util = require('./util');
function create() {
  const win = new BrowserWindow({ width: 800, webPreferences: { preload: path.join(__dirname, 'preload.js'), nodeIntegration: true, contextIsolation: false } });
  win.loadFile('index.html');
}
ipcMain.handle('notes:list', async () => util.list());
ipcMain.on('shell:open', (event, url) => shell.openExternal(url));
app.whenReady().then(create);
""", encoding="utf-8")
    (app / "src" / "preload.js").write_text("""const { contextBridge, ipcRenderer } = require('electron');
contextBridge.exposeInMainWorld('night', { list: () => ipcRenderer.invoke('notes:list'), open: (u) => ipcRenderer.send('shell:open', u) });
""", encoding="utf-8")
    (app / "src" / "util.js").write_text("const fs = require('fs');\nmodule.exports = { list: () => fs.readdirSync('.') };\n", encoding="utf-8")
    (app / "index.html").write_text("<script src='src/renderer.js'></script>", encoding="utf-8")
    (app / "src" / "renderer.js").write_text("window.night.list().then(console.log);\n", encoding="utf-8")
    analysis = handle(root, "rea.javascript", {"path": str(app)})
    roles = {m["path"]: m.get("role") for m in analysis["modules"]}
    _require(roles.get("src/main.js") in {"entry", "electron-main"}, identity, f"main.js must be the entry/main module, got {roles}")
    _require(roles.get("src/preload.js") == "electron-preload", identity, "preload.js must be recognised as preload")
    electron = analysis["electron"]
    _require(electron["isElectron"] is True, identity, "the fixture is an Electron app")
    channels = {p.get("channel") for p in electron["ipc"]["pairs"]} | set(electron["ipc"].get("mainOnly") or []) | set(electron["ipc"].get("rendererOnly") or [])
    _require("notes:list" in channels and "shell:open" in channels, identity, f"IPC channels must be found, got {channels}")
    _require(any(e["from"] == "src/main.js" and e["to"] == "src/util.js" for e in analysis["edges"]), identity, "the require edge main -> util must be in the graph")
    kinds = {f["kind"] for f in analysis["findings"]}
    _require({"node-integration-enabled", "context-isolation-disabled", "shell-open"} <= kinds, identity, f"risk findings must name the insecure webPreferences and shell.openExternal, got {kinds}")
    trace = handle(root, "rea.javascript", {"path": str(app), "trace": {"seed": "notes:list", "direction": "both"}})
    _require(trace["trace"] and trace["evidence"]["confidence"] == "derived", identity, "a feature trace from an IPC channel must be returned as derived evidence")
    return {"modules": len(analysis["modules"]), "channels": sorted(channels), "findings": sorted(kinds)}


def check_security(root: Path, scratch: Path) -> dict:
    from . import rea_security
    from .neyvia_rea import handle
    identity = "rea.security.offline-readonly"
    project = scratch / "deps"
    project.mkdir(parents=True, exist_ok=True)
    (project / "package-lock.json").write_text(json.dumps({"name": "fixture", "lockfileVersion": 3, "packages": {"": {"name": "fixture"}, "node_modules/lodash": {"version": "4.17.15"}, "node_modules/left-pad": {"version": "1.3.0"}}}), encoding="utf-8")
    (project / "requirements.txt").write_text("requests==2.25.1\nflask>=2.0\n", encoding="utf-8")
    (project / "Cargo.lock").write_text('[[package]]\nname = "regex"\nversion = "1.5.4"\n\n[[package]]\nname = "fixture"\nversion = "0.1.0"\n', encoding="utf-8")
    before = _tree_hash(project)
    calls = []

    def no_network(*args, **kwargs):
        calls.append(args[0] if args else kwargs.get("url"))
        raise AssertionError("offline scan must not open the network")
    with mock.patch.object(rea_security, "_http", no_network):
        scan = handle(root, "rea.security_scan", {"path": str(project), "offline": True})
        lookup = handle(root, "rea.vuln_lookup", {"package": "lodash", "version": "4.17.15", "ecosystem": "npm", "offline": True})
    _require(not calls, identity, "offline mode must make no HTTP request")
    _require(_tree_hash(project) == before, identity, "the scanned tree must be byte-identical afterwards")
    packages = rea_security.inventory_dependencies(project)["packages"]
    inventory = {(p["ecosystem"], p["name"], p["version"]) for p in packages}
    expected = {("npm", "lodash", "4.17.15"), ("npm", "left-pad", "1.3.0"), ("PyPI", "requests", "2.25.1"), ("crates.io", "regex", "1.5.4")}
    _require(expected <= inventory, identity, f"lockfiles must be inventoried exactly, missing {expected - inventory}")
    _require(scan["summary"]["packages"] == len(packages) and {Path(s["file"]).name for s in scan["inventorySources"]} >= {"package-lock.json", "requirements.txt", "Cargo.lock"}, identity, "the scan names every lockfile it read")
    _require(scan["readOnly"] is True and scan["summary"]["offline"] is True, identity, "the scan reports readOnly and offline")
    _require(scan["evidence"]["authority"] == "controlled-replay", identity, "offline scans are controlled replays")
    _require(lookup["query"]["offline"] is True and lookup["evidence"]["authority"] == "external-service", identity, "lookups are external-service evidence even when replayed")
    _require(any(u.get("package") == "flask" and "no exact version" in u.get("reason", "") for u in scan["unknown"]), identity, "an unpinned requirement is reported as unknown, never guessed")
    _require(any(u.get("package", "").startswith("npm/lodash@") and "not queried" in u.get("reason", "") for u in scan["unknown"]), identity, "offline without cache reports packages as not queried rather than clean")
    return {"packages": len(packages), "httpCalls": len(calls), "unknown": len(scan["unknown"])}


def check_upstream(root: Path, scratch: Path) -> dict:
    from . import neyvia_rea
    from .neyvia_rea import UPSTREAM_READ_ONLY, handle
    identity = "rea.upstream.allowlist"
    spawned = []
    _require(not any(c.startswith(("capture", "observe", "debug", "instrument", "install", "push", "pull", "execute", "cutter", "open-jeb", "annotate", "recover", "export", "extract", "import", "evidence-import"))
                     for c in UPSTREAM_READ_ONLY), identity, "the allow-list must contain no capture/observe/debug/device/write commands")

    def fake_run(argv, **kwargs):
        spawned.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=b'{"ok": true, "doctor": "fixture"}', stderr=b"")
    with mock.patch.object(neyvia_rea.subprocess, "run", fake_run):
        for command in ("capture-process", "instrument-with-frida", "push-adb-file", "debug-with-gdb", "../rea.mjs", "doctor; rm -rf x"):
            try:
                handle(root, "rea.upstream", {"command": command})
                _require(False, identity, f"{command} must be refused")
            except ValueError as error:
                _require("allow-listed" in str(error), identity, "refusal names the allow-list")
        _require(not spawned, identity, "refused commands must never spawn a process")
        try:
            handle(root, "rea.upstream", {"command": "doctor", "args": ["--mcp"]})
            _require(False, identity, "--mcp must be refused")
        except ValueError:
            pass
        try:
            handle(root, "rea.upstream", {"command": "doctor", "args": ["-rf"]})
            _require(False, identity, "non --flags must be refused")
        except ValueError:
            pass
        _require(not spawned, identity, "refused flags must never spawn a process")
        home = neyvia_rea.upstream_home(root)
        entry = home / "node_modules" / "rea-agents" / "scripts" / "rea.mjs"
        if entry.is_file() and shutil.which("node"):
            result = handle(root, "rea.upstream", {"command": "doctor", "args": ["--full-output"]})
            _require(len(spawned) == 1 and spawned[0][2] == "doctor" and spawned[0][-2:] == ["--format", "json"] and "--full-output" in spawned[0], identity, "an allowed command runs rea.mjs <command> with --format json")
            _require(result["evidence"]["provider"].startswith("rea-agents@") and result["result"] == {"ok": True, "doctor": "fixture"}, identity, "upstream output is recorded under the rea-agents provider")
            _require(result["evidence"]["confidence"] == "observed", identity, "an exit-0 upstream run is observed evidence")
    return {"refused": 6, "spawned": len(spawned), "allowListed": len(UPSTREAM_READ_ONLY)}


def check_unknowns(root: Path, scratch: Path) -> dict:
    from .neyvia_rea import handle
    identity = "rea.unknowns.ledger"
    first = handle(root, "rea.unknown_record", {"subject": "fixture.zip", "question": "What produced it?", "why": "No producer metadata in the archive", "nextProbe": "rea.strings on the producer binary"})
    again = handle(root, "rea.unknown_record", {"subject": "fixture.zip", "question": "What produced it?", "why": "different wording"})
    _require(first["replayed"] is False and again["replayed"] is True and again["unknown"]["unknownId"] == first["unknown"]["unknownId"], identity, "the same subject+question replays the stored unknown")
    _require(first["unknown"]["status"] == "open" and first["unknown"]["nextProbe"].startswith("rea.strings"), identity, "a new unknown is open with its next probe")
    open_rows = handle(root, "rea.unknowns", {"status": "open"})
    _require(any(r["unknownId"] == first["unknown"]["unknownId"] for r in open_rows["unknowns"]), identity, "open unknowns list the new row")
    try:
        handle(root, "rea.unknown_update", {"unknownId": first["unknown"]["unknownId"], "status": "resolved"})
        _require(False, identity, "resolving without evidence or resolution must be refused")
    except ValueError:
        pass
    try:
        handle(root, "rea.unknown_update", {"unknownId": first["unknown"]["unknownId"], "status": "resolved", "evidenceIds": ["0" * 64]})
        _require(False, identity, "an unknown evidence id must be refused")
    except ValueError:
        pass
    archive = scratch / "fixture.zip"
    evidence = handle(root, "rea.archive", {"path": str(archive)})["evidence"]["evidenceId"]
    updated = handle(root, "rea.unknown_update", {"unknownId": first["unknown"]["unknownId"], "status": "resolved", "resolution": "Producer named in the zip comment", "evidenceIds": [evidence]})
    _require(updated["unknown"]["status"] == "resolved" and evidence in updated["unknown"]["evidenceIds"] and updated["unknown"]["updatedAt"], identity, "resolution cites the evidence and is timestamped")
    _require(not any(r["unknownId"] == first["unknown"]["unknownId"] for r in handle(root, "rea.unknowns", {"status": "open"})["unknowns"]), identity, "a resolved unknown leaves the open list")
    try:
        handle(root, "rea.unknown_update", {"unknownId": "unk-missing", "status": "blocked"})
        _require(False, identity, "unknown ids must be refused")
    except ValueError:
        pass
    return {"unknownId": first["unknown"]["unknownId"], "resolvedWith": evidence}


# ---------------------------------------------------------------- game mod workflow

def _fake_luanti(folder: Path) -> Path:
    (folder / "builtin").mkdir(parents=True, exist_ok=True)
    (folder / "builtin" / "init.lua").write_text("-- engine builtin\n", encoding="utf-8")
    (folder / "bin").mkdir(exist_ok=True)
    (folder / "bin" / "README.txt").write_text("engine binaries live here\n", encoding="utf-8")
    (folder / "games" / "minetest_game").mkdir(parents=True, exist_ok=True)
    (folder / "games" / "minetest_game" / "game.conf").write_text("name = Minetest Game\n", encoding="utf-8")
    (folder / "mods").mkdir(exist_ok=True)
    (folder / "client").mkdir(exist_ok=True)
    (folder / "client" / "shaders.txt").write_text("x\n", encoding="utf-8")
    return folder


def check_mod_workflow(root: Path, scratch: Path) -> dict:
    from .neyvia_gamedev import handle_command
    identity = "gamedev.mod.create-verify-sandbox"
    game = _fake_luanti(scratch / "game")
    texture = scratch / "t2-asset.png"
    from .rea_game import tiny_png
    texture.write_bytes(tiny_png(8, 8, seed="fixture"))
    before = _tree_hash(game)
    previous = os.environ.get("NEYVIA_GAMEDEV_WORKSPACE")
    os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = str(scratch)
    try:
        target = handle_command(root, "gamedev_mod_target_command", {"gamePath": str(game)})
        _require(target["engine"] == "luanti" and target["modding"]["modsFolder"] == str(game / "mods"), identity, "a Luanti tree is detected with its mods folder")
        created = handle_command(root, "gamedev_mod_create_command", {"projectPath": "night_fixture", "gamePath": str(game), "id": "night_fixture", "name": "Night Fixture", "description": "NIGHT TEST",
                                                                       "assets": [{"source": str(texture), "target": "textures/night_fixture_block.png"}]})
        paths = {row["path"] for row in created["files"]}
        _require({"mod.conf", "init.lua", "textures/night_fixture_block.png", "INSTALL.md", "neyvia-mod-project.json"} <= paths, identity, f"the Luanti skeleton must be written, got {paths}")
        _require(created["manifest"]["installed"] is False and "Loading" not in (created["manifest"]["install"]["headless"]["success"]), identity, "the project manifest is not installed and names the real success marker")
        _require(created["manifest"]["install"]["headless"]["success"] == 'Mod "night_fixture" loaded', identity, "success marker is the engine's Mod loaded line")
        try:
            handle_command(root, "gamedev_mod_create_command", {"projectPath": "night_fixture", "gamePath": str(game), "id": "night_fixture"})
            _require(False, identity, "an existing project must never be overwritten")
        except ValueError:
            pass
        try:
            handle_command(root, "gamedev_mod_create_command", {"projectPath": "bad_id", "gamePath": str(game), "id": "Bad Id!"})
            _require(False, identity, "an invalid mod id must be refused")
        except ValueError:
            pass
        inventory = handle_command(root, "gamedev_mod_inspect_command", {"projectPath": "night_fixture"})
        files = [row["path"] for row in inventory["files"]]
        packed = handle_command(root, "gamedev_mod_pack_command", {"projectPath": "night_fixture", "files": files, "path": "night_fixture.zip", "game": "Luanti fixture"})
        verified = handle_command(root, "gamedev_mod_verify_command", {"packagePath": "night_fixture.zip", "gamePath": str(game)})
        _require(verified["verdict"] == "ok" and verified["modId"] == "night_fixture" and verified["installed"] is False and verified["dryRun"] is True, identity, "a clean package verifies as a dry run")
        copies = [row for row in verified["installPlan"] if row["kind"] == "copy"]
        _require(all(row["destination"].startswith(str(game / "mods" / "night_fixture")) for row in copies), identity, "every copy destination is under <game>/mods/<id>")
        _require(any(row["kind"] == "append" and row["line"] == "load_mod_night_fixture = true" for row in verified["installPlan"]), identity, "the plan names the world.mt enable line")
        _require(_tree_hash(game) == before, identity, "verify must not touch the game")
        # The important failure path: an executable inside a data mod is refused.
        (scratch / "night_fixture" / "helper.exe").write_bytes(b"MZ" + b"\0" * 64)
        files_bad = files + ["helper.exe"]
        handle_command(root, "gamedev_mod_pack_command", {"projectPath": "night_fixture", "files": files_bad, "path": "night_bad.zip", "game": "Luanti fixture"})
        bad = handle_command(root, "gamedev_mod_verify_command", {"packagePath": "night_bad.zip", "gamePath": str(game)})
        _require(bad["verdict"] == "refused" and any("executable" in p["problem"] for p in bad["problems"]), identity, "a data mod carrying an .exe is refused")
        try:
            handle_command(root, "gamedev_mod_sandbox_command", {"packagePath": "night_bad.zip", "gamePath": str(game), "sandboxPath": "sandbox-bad"})
            _require(False, identity, "a refused package must never reach a sandbox")
        except ValueError as error:
            _require("refused" in str(error).lower(), identity, "sandbox refusal quotes the verification")
        sandbox = handle_command(root, "gamedev_mod_sandbox_command", {"packagePath": "night_fixture.zip", "gamePath": str(game), "sandboxPath": "sandbox"})
        _require(sandbox["realGameTouched"] is False and _tree_hash(game) == before, identity, "the real game is byte-identical after sandboxing")
        applied = {Path(row["sandboxPath"]).relative_to(scratch / "sandbox").as_posix() for row in sandbox["applied"]}
        _require("mods/night_fixture/init.lua" in applied and "mods/night_fixture/textures/night_fixture_block.png" in applied, identity, "the mod lands in the sandbox mods folder")
        world = Path(sandbox["world"]) / "world.mt"
        _require(world.is_file() and "load_mod_night_fixture = true" in world.read_text(encoding="utf-8"), identity, "the sandbox world enables the mod")
        _require((scratch / "sandbox" / "builtin" / "init.lua").is_file() and (scratch / "sandbox" / "neyvia-sandbox.json").is_file(), identity, "the sandbox carries the engine files and a receipt")
        try:
            handle_command(root, "gamedev_mod_run_command", {"sandboxPath": "sandbox", "timeoutSeconds": 5})
            _require(False, identity, "a sandbox without an engine binary cannot run")
        except ValueError as error:
            _require("luanti.exe" in str(error), identity, "run refusal names the missing binary")
        try:
            handle_command(root, "gamedev_mod_sandbox_command", {"packagePath": "night_fixture.zip", "gamePath": str(game), "sandboxPath": "game/inner"})
            _require(False, identity, "a sandbox inside the game folder must be refused")
        except ValueError:
            pass
        # Write escapes found by review: an asset target must never leave the project, and a package-controlled id must never shape destinations.
        escapes = [str(scratch / "escaped.png"), "../escaped.png", "textures/../../escaped.png", "C:/escaped.png", "D:\\escaped.png"]
        for escape in escapes:
            try:
                handle_command(root, "gamedev_mod_create_command", {"projectPath": f"esc_{abs(hash(escape)) % 10**6}", "gamePath": str(game), "id": "night_escape",
                                                                     "assets": [{"source": str(texture), "target": escape}]})
                _require(False, identity, f"asset target {escape!r} must be refused")
            except ValueError:
                pass
        _require(not (scratch / "escaped.png").exists() and not (scratch.parent / "escaped.png").exists(), identity, "no asset escaped the project folder")
        evil = scratch / "night_evil.zip"
        with zipfile.ZipFile(evil, "w") as archive:
            archive.writestr("neyvia-mod.json", json.dumps({"schema": "neyvia.game-mod.v1", "files": []}))
            archive.writestr("neyvia-mod-project.json", json.dumps({"schema": "neyvia.game-mod-project.v1", "id": "../../escape", "engine": "luanti"}))
            archive.writestr("init.lua", "-- NIGHT TEST\n")
        evil_verdict = handle_command(root, "gamedev_mod_verify_command", {"packagePath": "night_evil.zip", "gamePath": str(game)})
        _require(evil_verdict["verdict"] == "refused" and any("not a valid id" in p["problem"] for p in evil_verdict["problems"]), identity, "a package id with '..' is refused before any plan is used")
        _require(all(not row["destination"].startswith(str(game.parent)) or row["destination"].startswith(str(game)) for row in evil_verdict["installPlan"] if row["kind"] == "copy"), identity, "no plan row points outside the game")
        with zipfile.ZipFile(scratch / "night_conf.zip", "w") as archive:
            archive.writestr("neyvia-mod.json", json.dumps({"schema": "neyvia.game-mod.v1", "files": []}))
            archive.writestr("mod.conf", "name = Bad_Mod\n")
            archive.writestr("init.lua", "-- NIGHT TEST\n")
        conf_verdict = handle_command(root, "gamedev_mod_verify_command", {"packagePath": "night_conf.zip", "gamePath": str(game)})
        _require(conf_verdict["verdict"] == "refused" and any("mod.conf" in p["file"] for p in conf_verdict["problems"]), identity, "a mod.conf name outside the id grammar is refused")
        try:
            handle_command(root, "gamedev_mod_sandbox_command", {"packagePath": "night_evil.zip", "gamePath": str(game), "sandboxPath": "sandbox-evil"})
            _require(False, identity, "the escaping package must never reach a sandbox")
        except ValueError:
            pass
        _require(not (scratch / "escape").exists() and not (scratch.parent / "escape").exists() and _tree_hash(game) == before, identity, "nothing was written outside the sandbox and the game is untouched")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_GAMEDEV_WORKSPACE", None)
        else:
            os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = previous
    return {"package": packed["sha256"], "applied": sorted(applied), "refusedPackage": bad["problems"][0]["problem"]}


def luanti_install() -> Path | None:
    configured = os.environ.get(LUANTI_ENV)
    candidate = Path(configured) if configured else LUANTI_DEFAULT
    return candidate if (candidate / "bin" / "luanti.exe").is_file() and (candidate / "games").is_dir() else None


def check_mod_run(root: Path, scratch: Path, engine: Path) -> dict:
    from .neyvia_gamedev import handle_command
    identity = "gamedev.mod.run-headless"
    before = _tree_hash(engine / "mods") if (engine / "mods").is_dir() else None
    previous = os.environ.get("NEYVIA_GAMEDEV_WORKSPACE")
    os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = str(scratch)
    try:
        handle_command(root, "gamedev_mod_create_command", {"projectPath": "night_live", "gamePath": str(engine), "id": "night_live", "name": "Night Live", "description": "NIGHT TEST"})
        files = [row["path"] for row in handle_command(root, "gamedev_mod_inspect_command", {"projectPath": "night_live"})["files"]]
        handle_command(root, "gamedev_mod_pack_command", {"projectPath": "night_live", "files": files, "path": "night_live.zip", "game": "Luanti"})
        sandbox = handle_command(root, "gamedev_mod_sandbox_command", {"packagePath": "night_live.zip", "gamePath": str(engine), "sandboxPath": "live-sandbox"})
        run = handle_command(root, "gamedev_mod_run_command", {"sandboxPath": "live-sandbox", "timeoutSeconds": 120, "port": 30998})
        _require(run["window"] is False and run["realGameTouched"] is False, identity, "the run is windowless and leaves the real game alone")
        _require(run["modLoaded"] is True and run["ok"] is True and not run["failures"], identity, f"the engine must report the mod loaded: {run['excerpt'][:5]}")
        _require(any('Mod "night_live" loaded' in line for line in run["excerpt"]), identity, "the excerpt quotes the engine's Mod loaded line")
        _require(run["stoppedBy"] == "ready-marker", identity, "the server is stopped once it listens")
        receipt = json.loads(Path(run["receiptPath"]).read_text(encoding="utf-8"))
        _require(receipt["modLoaded"] is True and Path(run["logPath"]).is_file() and (Path(sandbox["sandbox"]) / "neyvia-run.stdout.log").is_file(), identity, "run receipt and both logs are kept")
        _require(before is None or _tree_hash(engine / "mods") == before, identity, "the real engine's mods folder is untouched")
        (Path(sandbox["sandbox"]) / "mods" / "night_live" / "init.lua").write_text("this is not lua (\n", encoding="utf-8")
        broken = handle_command(root, "gamedev_mod_run_command", {"sandboxPath": "live-sandbox", "timeoutSeconds": 120, "port": 30998})
        _require(broken["ok"] is False and broken["failures"], identity, f"a broken mod is reported as failed with the engine's error: {broken['excerpt'][:3]}")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_GAMEDEV_WORKSPACE", None)
        else:
            os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = previous
    return {"engine": str(engine), "durationMs": run["durationMs"], "excerpt": run["excerpt"][:4], "brokenFailures": broken["failures"]}


def check_mod_film(root: Path, scratch: Path, engine: Path) -> dict:
    """A mod with a magenta block is filmed in the real Luanti client on a virtual display: the engine's own lines say the
    mod loaded and the showcase was built, the video moves, the block's colour fills part of the frame, and a broken mod
    is refused with the engine's error instead of an empty film."""
    import colorsys
    from PIL import Image
    from .neyvia_gamedev import handle_command
    identity = "gamedev.mod.film-client"
    previous = os.environ.get("NEYVIA_GAMEDEV_WORKSPACE")
    os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = str(scratch)
    try:
        tile = Image.new("RGB", (16, 16), (214, 40, 150))
        for i in range(16):
            tile.putpixel((i, 0), (150, 20, 100)); tile.putpixel((0, i), (150, 20, 100))
        tile.save(scratch / "film_tile.png")
        handle_command(root, "gamedev_mod_create_command", {"projectPath": "film_proof", "gamePath": str(engine), "id": "film_proof", "name": "Film Proof",
                                                             "assets": [{"source": str(scratch / "film_tile.png"), "target": "textures/film_proof_block.png"}]})
        film = handle_command(root, "gamedev_mod_film_command", {"modPath": "film_proof", "out": "films/film_proof.mp4", "seconds": 6, "width": 640, "height": 360})
        _require(film["window"] is False and film["realGameTouched"] is False and film["backend"].startswith("wsl:"), identity, "the client renders on a virtual display, not the person's screen")
        _require(film["nodes"] == ["film_proof:block"] and film["placed"] > 50, identity, f"the director built a showcase from the mod's own node: {film['nodes']} {film['placed']}")
        _require(any("[film_proof] loaded" in line for line in film["engineLines"]) and any("[neyvia_director] showcase of film_proof" in line for line in film["engineLines"]),
                 identity, f"the engine's log quotes the mod and the showcase: {film['engineLines'][:3]}")
        _require(5.5 <= film["duration"] <= 8 and film["frames"] >= 150 and film["size"] == [640, 360], identity, f"a 6 s take at 30 fps: {film['duration']} s, {film['frames']} frames")
        first, middle, last = (Image.open(p).convert("RGB").resize((160, 90)) for p in film["stills"])
        moved = sum(abs(a - b) for pa, pb in zip(first.getdata(), last.getdata()) for a, b in zip(pa, pb)) / (160 * 90 * 3)
        _require(moved > 4, identity, f"the camera moves between the first and last still (mean difference {moved:.1f})")
        hue = colorsys.rgb_to_hsv(214 / 255, 40 / 255, 150 / 255)[0]
        share = sum(1 for p in middle.getdata() if (lambda h, s, v: s > 0.35 and v > 0.2 and min(abs(h - hue), 1 - abs(h - hue)) < 0.04)(*colorsys.rgb_to_hsv(*(c / 255 for c in p)))) / (160 * 90)
        _require(share > 0.08, identity, f"the mod's block covers part of the frame ({share:.1%} of pixels carry its hue)")
        receipt = json.loads(Path(film["video"]).with_suffix(".json").read_text(encoding="utf-8"))
        _require(receipt["schema"] == "neyvia.game-mod-film.v1" and receipt["video"] == film["video"], identity, "the film receipt is kept next to the video")
        (scratch / "film_proof" / "init.lua").write_text("this is not lua (\n", encoding="utf-8")
        try:
            handle_command(root, "gamedev_mod_film_command", {"modPath": "film_proof", "out": "films/film_broken.mp4", "seconds": 3, "width": 640, "height": 360})
            refused = None
        except ValueError as error:
            refused = str(error)
        _require(refused and "failed" in refused and not (scratch / "films" / "film_broken.mp4").exists(), identity, f"a broken mod is refused, not filmed empty: {refused}")
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_GAMEDEV_WORKSPACE", None)
        else:
            os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = previous
    return {"video": film["video"], "duration": film["duration"], "frames": film["frames"], "hueShare": round(share, 3), "moved": round(moved, 1),
            "engineLines": film["engineLines"][:2], "brokenRefusal": refused[:200]}


def hashlink_fixture() -> Path | None:
    path = Path(os.environ.get(HASHLINK_ENV) or HASHLINK_DEFAULT)
    return path if path.is_file() else None


def check_hashlink(root: Path, scratch: Path, game: Path) -> dict:
    """A shipped HashLink game is read without running it: inspect finds the embedded bytecode, the class, function,
    caller and literal views agree with each other, and the manual's hook-located check passes only on a real hook."""
    from .neyvia_rea import handle
    from .manual_check_proof import require
    identity = "rea.hashlink.hooks"
    before = hashlib.sha256(game.read_bytes()).hexdigest()
    inspected = handle(root, "rea.inspect", {"path": str(game), "hash": False})
    found = inspected["facts"].get("hashlink") or {}
    _require(found.get("offset", -1) >= 0 and 1 <= found.get("version", 0) <= 5, identity, "rea.inspect must report the embedded bytecode")
    _require(any("neyvia.rea.hashlink" in probe for probe in inspected["nextProbes"]), identity, "rea.inspect must point to rea.hashlink")
    summary = handle(root, "rea.hashlink", {"path": str(game)})
    _require(summary["counts"]["functions"] > 100 and summary["classes"] > 10, identity, "the summary counts functions and classes")
    # A class with methods -> one method with a source line -> its callers really call it.
    classes = handle(root, "rea.hashlink", {"path": str(game), "view": "classes", "limit": 2000})["classes"]
    hook = None
    for row in sorted(classes, key=lambda c: -c["methods"])[:20]:
        described = handle(root, "rea.hashlink", {"path": str(game), "view": "class", "query": row["name"]})
        for method in described["methods"]:
            fn = handle(root, "rea.hashlink", {"path": str(game), "view": "function", "query": str(method["findex"])})
            if fn["callers"] and fn["at"] and fn["literals"]:
                hook = fn
                break
        if hook:
            break
    _require(hook is not None, identity, "some method has a source line, callers and a string literal")
    caller = handle(root, "rea.hashlink", {"path": str(game), "view": "function", "query": str(hook["callers"][0]["findex"])})
    _require(any(c["findex"] == hook["findex"] for c in caller["calls"]), identity, "a caller's own calls include the hooked function")
    users = handle(root, "rea.hashlink", {"path": str(game), "view": "literal", "query": hook["literals"][0], "limit": 2000})["users"]
    _require(any(u["findex"] == hook["findex"] for u in users), identity, "the literal view finds the function that uses the string")
    require("rea", "evidence", "hook-located", hook, inputs={"path": str(game), "function": str(hook["findex"])},
            misses=[{**hook, "at": None}, {k: v for k, v in hook.items() if k != "evidence"}], tool="neyvia.rea.hashlink")
    try:
        handle(root, "rea.hashlink", {"path": str(game), "view": "function", "query": "no.such.Function"})
        _require(False, identity, "an unknown function is refused")
    except ValueError:
        pass
    plain = scratch / "not-hashlink.bin"
    plain.write_bytes(b"MZ" + b"\0" * 4096)
    try:
        handle(root, "rea.hashlink", {"path": str(plain)})
        _require(False, identity, "a file without bytecode is refused")
    except ValueError:
        pass
    _require(hashlib.sha256(game.read_bytes()).hexdigest() == before, identity, "the game file is never changed")
    return {"game": str(game), "version": summary["version"], "functions": summary["counts"]["functions"], "hook": hook["name"], "at": hook["at"],
            "callers": len(hook["callers"])}


def check_hashlink_function_budget() -> dict:
    """Exercise budget refusals without parsing a model, creating files or launching."""
    from . import rea_hashlink_build as builder
    identity = "rea.hashlink.patch-build"
    _require(builder.FUNCTION_BUDGET_DEFAULT == 512 and builder.FUNCTION_BUDGET_MAXIMUM == 2048,
             identity, "the default stays 512 and the explicit ceiling stays 2048")
    _require(builder._add_functions.__defaults__ == (512,), identity, "internal callers retain the original default")
    refusals = []
    for value in (None, True, False, 511, 2049, 768.0, "768"):
        manifest = {"schema": builder.SCHEMA, "operations": [], "functionBudget": value}
        try:
            builder.patch_hlb_bytes(b"HLB", manifest)
        except ValueError as error:
            _require("functionBudget" in str(error), identity, "invalid budgets refuse before bytecode parsing")
            refusals.append({"case": "budget-" + repr(value), "reason": str(error)})
        else:
            _require(False, identity, "invalid explicit budget accepted")
    for budget, count in ((None, 513), (768, 769), (2048, 2049)):
        try:
            if budget is None:
                builder._add_functions(None, [None] * count, None, None, None, None)
            else:
                builder._add_functions(None, [None] * count, None, None, None, None, budget)
        except ValueError as error:
            limit = 512 if budget is None else budget
            _require(str(error) == f"addFunctions must be a bounded list (maximum {limit})", identity,
                     "count bounds refuse before reading functions or code")
            refusals.append({"case": f"count-{count}", "reason": str(error)})
        else:
            _require(False, identity, "count above its budget accepted")
    return {"default": 512, "maximum": 2048, "refusals": refusals,
            "modelParsed": False, "filesWritten": False, "nativeAboveDefaultVerified": False}


def check_hashlink_build(root: Path, scratch: Path, game: Path) -> dict:
    """Emit the shipped x86 image through the real toolchain, then independently re-read its operations.

    This gate never executes either image. Reparse proves structure, not runtime loading or gameplay.
    """
    import copy
    import tempfile
    from . import rea_hashlink
    from .rea_formats import Mapped, parse_pe
    from .rea_hashlink_pe import build_embedded_patch
    identity = "rea.hashlink.patch-build"
    function_budget = check_hashlink_function_budget()
    workspace = Path(tempfile.mkdtemp(prefix="hashlink-build-", dir=scratch)).resolve()
    original = game.read_bytes()
    digest = hashlib.sha256(original).hexdigest()
    with Mapped(game) as mapped:
        source_pe = parse_pe(mapped)
    _require(source_pe["header"]["machine"] == 332, identity, "this fixture must exercise the shipped x86 PE, machine 332")
    model = rea_hashlink.read(game)
    empty = {"schema": "neyvia.hashlink.patch.v1", "operations": []}

    def emit(target, manifest=empty, expected=digest):
        return build_embedded_patch(game, expected_sha256=expected, workspace=workspace,
                                    output_path=target, manifest=manifest)

    # A changed Bool literal is deliberately diagnostic only: it is never installed or launched.
    selected = next(((fn, i, args) for fn in model["functions"] for i, (op, args) in enumerate(fn["ops"])
                     if op == "Bool" and args[1] in (0, 1) and model["names"].get(fn["findex"])), None)
    _require(selected is not None, identity, "the real bytecode must supply a named Bool instruction")
    fn, op_index, operands = selected
    expected_op = {"op": "Bool", "args": list(operands)}
    replacement = {"op": "Bool", "args": [operands[0], 1 - operands[1]]}
    operation = {"kind": "replace_ops", "function": {"name": model["names"][fn["findex"]], "findex": fn["findex"]},
                 "start": op_index, "expected": [expected_op], "replacement": [replacement]}
    manifest = {"schema": empty["schema"], "operations": [operation]}
    # Do not retain 3.7 million decoded operations while the serializer owns its graph.
    def fingerprint(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    expected_function = copy.deepcopy(fn)
    expected_function["ops"][op_index] = ("Bool", replacement["args"])
    expected_functions = {f["findex"]: fingerprint(expected_function if f["findex"] == fn["findex"] else f)
                          for f in model["functions"]}
    expected_fields = {key: fingerprint(value) for key, value in model.items() if key not in {"functions", "sha256"}}
    start, end = model["offset"], model["end"]
    selected_nops, selected_nregs = fn["nops"], len(fn["regs"])
    del model, selected, fn, expected_function
    import gc
    gc.collect()
    no_op = workspace / "no-op.exe"
    no_op_receipt = emit(no_op)
    _require(no_op.read_bytes() == original, identity, "an empty manifest must produce an exact byte-for-byte copy")
    patched = workspace / "one-op.exe"
    patch_receipt = emit(patched, manifest)
    changed = patched.read_bytes()
    _require(changed != original, identity, "a nonempty diagnostic patch must change the emitted bytes")
    reread = rea_hashlink.read(patched)
    actual_functions = {f["findex"]: fingerprint(f) for f in reread["functions"]}
    actual_fields = {key: fingerprint(value) for key, value in reread.items() if key not in {"functions", "sha256"}}
    _require(actual_functions == expected_functions and actual_fields == expected_fields, identity,
             "independent REA parsing must show exactly the requested operation and preserve every other parsed field")
    _require("sha256" not in reread or reread["sha256"] == hashlib.sha256(changed).hexdigest(), identity,
             "independent REA source hash must match the emitted bytes")
    del reread
    gc.collect()
    _require(len(changed) == len(original), identity, "the one-byte Bool replacement must retain image size")
    _require(changed[:start] == original[:start] and changed[end:] == original[end:], identity, "same-size patching must preserve every byte outside the embedded HLB")
    with Mapped(patched) as mapped:
        rebuilt_pe = parse_pe(mapped)
    _require(rebuilt_pe["header"]["machine"] == 332, identity, "the emitted image must remain x86")
    refusals = {}

    def refused(label, target, candidate=manifest, expected=digest, preserved=None):
        try:
            emit(target, candidate, expected)
        except ValueError as error:
            refusals[label] = str(error)
        else:
            _require(False, identity, f"{label} must be refused")
        _require(game.read_bytes() == original, identity, f"{label} must leave source bytes unchanged")
        if preserved is None:
            _require(not Path(target).exists(), identity, f"{label} must publish no output")
        else:
            _require(Path(target).read_bytes() == preserved, identity, f"{label} must preserve the existing destination")

    refused("sha-mismatch", workspace / "wrong-sha.exe", expected="0" * 64)
    refused("outside-workspace", workspace.parent / (workspace.name + "-outside.exe"))
    refused("existing-destination", no_op, preserved=original)
    refused("source-destination", game, preserved=original)
    for label, update in (("expected-opcode", {"expected": [{"op": "Nop", "args": []}]}),
                          ("unknown-opcode", {"replacement": [{"op": "NoSuchOpcode", "args": []}]}),
                          ("jump-target", {"replacement": [{"op": "JAlways", "args": [selected_nops + 1]}]}),
                          ("register-range", {"replacement": [{"op": "Bool", "args": [selected_nregs, 1]}]})):
        candidate = copy.deepcopy(manifest)
        candidate["operations"][0].update(update)
        refused(label, workspace / (label + ".exe"), candidate)
    _require(game.read_bytes() == original, identity, "all builds and refusals must preserve exact source bytes")
    return {"game": str(game), "machine": 332, "sourceSha256": digest, "workspace": str(workspace),
            "noOpSha256": hashlib.sha256(no_op.read_bytes()).hexdigest(), "patchSha256": hashlib.sha256(changed).hexdigest(),
            "function": operation["function"], "operation": op_index, "before": expected_op, "after": replacement,
            "refusals": refusals, "noOpReceipt": no_op_receipt, "patchReceipt": patch_receipt,
            "functionBudgetPolicy": function_budget,
            "sourceUnchanged": True, "runtimeVerified": False}


def check_hashlink_build_observer(root: Path, scratch: Path, game: Path, built: Path) -> dict:
    """Replay only the CL observer against a disposable copy of an already emitted real candidate."""
    import tempfile
    from types import SimpleNamespace
    from .neyvia_rea import handle
    from .cl import hashlink_effects
    identity = "rea.hashlink.build-observer"
    folder = Path(tempfile.mkdtemp(prefix="hashlink-observer-", dir=scratch))
    candidate = folder / "candidate.exe"
    source_copy = folder / "source-copy.exe"
    source_copy.write_bytes(game.read_bytes())
    source_sha = hashlib.sha256(game.read_bytes()).hexdigest()
    original_candidate = built.read_bytes()
    output_sha = hashlib.sha256(original_candidate).hexdigest()
    arguments = {"path": str(game), "expectedSha256": source_sha, "outputPath": str(candidate),
                 "manifest": {"schema": "neyvia.hashlink.patch.v1", "operations": []}}
    def call_native(name, args):
        return handle(root, name.removeprefix("neyvia."), args)
    protocol = SimpleNamespace(gateway=SimpleNamespace(root=root, call_native=call_native), scope=None)
    previous = hashlink_effects.snapshot_for(protocol, "neyvia.rea.hashlink_build", arguments)
    _require(previous["outputExisted"] is False, identity, "the observer snapshot precedes the replay copy")
    candidate.write_bytes(original_candidate)
    status_args = {"path": str(candidate), "expectedSha256": output_sha, "sourcePath": str(game), "sourceSha256": source_sha}
    status = handle(root, "rea.hashlink_build_status", status_args)
    _require(status["verified"] is True, identity, "fresh status must read the real source and emitted candidate hashes")
    check = hashlink_effects.checks_for(protocol, "neyvia.rea.hashlink_build", arguments)[0]["check"]
    _require(check(arguments, status, previous) is True, identity, "the CL observer must accept matching real artifact hashes")
    probes = []
    for label, changed in (("changed-source-argument", {"path": str(source_copy)}),
                           ("changed-output-argument", {"outputPath": str(folder / "other.exe")}),
                           ("changed-required-hash", {"expectedSha256": "0" * 64}),
                           ("malformed-required-hash", {"expectedSha256": "bad"})):
        _require(check({**arguments, **changed}, status, previous) is False, identity, f"CL observer must reject {label}")
        probes.append(label)
    missing = {key: value for key, value in arguments.items() if key != "expectedSha256"}
    _require(check(missing, status, previous) is False, identity, "CL observer must reject missing required source hash")
    probes.append("missing-required-hash")
    tampered = bytearray(original_candidate)
    tampered[-1] ^= 1
    candidate.write_bytes(tampered)
    _require(check(arguments, status, previous) is False, identity, "CL observer must freshly reject changed output bytes")
    probes.append("changed-output-bytes")
    candidate.write_bytes(original_candidate)
    for key in ("expectedSha256", "sourceSha256"):
        for absent in (True, False):
            wrong = dict(status_args)
            if absent:
                wrong.pop(key)
            else:
                wrong[key] = "not-sha256"
            try:
                handle(root, "rea.hashlink_build_status", wrong)
                _require(False, identity, f"status must refuse {'missing' if absent else 'malformed'} {key}")
            except ValueError:
                pass
        wrong = {**status_args, key: "0" * 64}
        _require(handle(root, "rea.hashlink_build_status", wrong)["verified"] is False, identity, f"status must reject changed {key}")
    _require(hashlib.sha256(game.read_bytes()).hexdigest() == source_sha, identity, "observer replay must preserve the real source")
    return {"source": str(game), "existingBuild": str(built), "replayCopy": str(candidate), "sourceSha256": source_sha,
            "outputSha256": output_sha, "rejected": probes, "sourceUnchanged": True,
            "boundary": "CL fresh-hash observer replay only; the copied candidate was not rebuilt, installed or executed"}


def check_hashlink_branch_policy(model) -> dict:
    """Bounded relocation contract on an actual decoded incoming branch; no build/launch."""
    import copy
    from types import SimpleNamespace
    from . import rea_hashlink_build as builder
    identity = "rea.hashlink.instrumentation"
    core, schemas = builder._toolchain()
    anchor = next((fn, pc, pc + 1 + args[-1])
                  for fn in sorted(model["functions"], key=lambda fn: fn["nops"])
                  for pc, (op, args) in enumerate(fn["ops"])
                  if op in {"JTrue", "JFalse", "JAlways"} and 0 < pc + 1 + args[-1] < fn["nops"])
    function, branch_pc, boundary = anchor
    before = copy.deepcopy(function)
    def relocated(policy):
        copied = SimpleNamespace(ops=[builder._opcode({"op": op, "args": args}, core, schemas)
                                      for op, args in function["ops"]])
        options = {} if policy is None else {"intercept_branch_targets": policy}
        builder._relocate(copied, boundary, 1, schemas, **options)
        branch = copied.ops[branch_pc]
        offset = next(branch.df[key].value for key, kind in schemas[branch.op].items() if kind == "JumpOffset")
        return branch_pc + (branch_pc >= boundary) + 1 + offset
    targets = {"default": relocated(None), "false": relocated(False), "true": relocated(True)}
    _require(targets == {"default": boundary + 1, "false": boundary + 1, "true": boundary}, identity,
             "explicit interception must target inserted code; omitted/false must retain original target")
    refusals = []
    for invalid in (1, "true", None, {}):
        try:
            builder.patch_hlb_bytes(b"HLB", {"schema": builder.SCHEMA, "operations": [
                {"kind": "insert_ops", "interceptBranchTargets": invalid}]})
            _require(False, identity, "non-bool interception flag must be refused before decoding")
        except ValueError as error:
            _require(str(error) == "interceptBranchTargets must be an explicit boolean", identity,
                     "flag refusal must precede bytecode decoding")
            refusals.append(str(error))
    _require(function == before, identity, "branch contract must preserve every original instruction")
    return {"findex": function["findex"], "branchPc": branch_pc, "boundary": boundary,
            "targets": targets, "invalidFlagsRefused": len(refusals), "originalInstructionsUnchanged": True,
            "runtimeVerified": False}


def check_hashlink_live_native_abi() -> dict:
    """Known live transport ABI/refusals; no native DLL execution or game."""
    from . import rea_hashlink_native_imports as imports
    identity = "rea.hashlink.instrumentation"
    digest = "ab" * 32
    path = "D:/contracts/neyvia_live_" + digest[:16] + ".hdll"
    base = {"library": path[:-5], "name": "poll", "type": 0, "findex": 1,
            "dll": {"path": path, "sha256": digest}}
    mapped = []
    for name in sorted(imports._LIVE_EXPORTS):
        row = {**base, "name": name}
        imports.validate_records([row])
        _require(imports._primitive_abi(row) == ((8, 8, 3), 3), identity, "live native signature differs")
        mapped.append(name)
    bad = [{**base, "name": "arbitrary"}, {**base, "library": "std"},
           {**base, "library": base["library"] + "_other"}, {**base, "type": True},
           {**base, "dll": {"path": path, "sha256": "ef" * 32}},
           {**base, "dll": {"path": "relative.hdll", "sha256": digest}}]
    refused = 0
    for row in bad:
        try:
            imports.validate_records([row])
        except ValueError:
            refused += 1
        else:
            _require(False, identity, "unmapped live primitive accepted")
    return {"mapped": mapped, "refused": refused, "nativeDllLoaded": False, "runtimeVerified": False}


def check_hashlink_native_imports(root: Path, scratch: Path, game: Path, runtime: Path) -> dict:
    """Real import-only codec roundtrip and bounded refusal contracts; no VM launch."""
    import copy
    import gc
    from . import rea_hashlink as hl, rea_hashlink_build as builder
    from . import rea_hashlink_native_imports as imports
    from .rea_hashlink_observer import _Recipe
    from .rea_hashlink_pe import embedded_hashlink
    identity = "rea.hashlink.instrumentation"
    original = game.read_bytes()
    runtime_sha = hashlib.sha256(runtime.read_bytes()).hexdigest()
    model = hl.read(game)
    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    def semantics(model):
        return digest({"types": model["types"], "globals": model["globals"],
                       "functions": [{k: v for k, v in fn.items() if k != "op_spans"} for fn in model["functions"]]})
    original_semantics, original_natives = semantics(model), copy.deepcopy(model["natives"])
    recipe = _Recipe(model, {})
    signature = recipe.signature([recipe.type("bytes")], recipe.type("array"))
    fi = imports.reserve_import(recipe, "std", "sys_stat", signature, {"path": str(runtime.resolve()), "sha256": runtime_sha})
    native_manifest = copy.deepcopy(recipe.manifest)
    wrapper = imports.add_mtime_helper(recipe, fi, "Boot.update")
    _require(wrapper == fi + 1 and recipe.generated["mtimeHelper"][1] == recipe.signature([recipe.type("String")], recipe.type("f64")),
             identity, "native reservation must precede a correctly typed mtime helper")
    raw = embedded_hashlink(game)["bytecode"]
    core, schemas = builder._toolchain()
    code = builder._decode(core, raw)
    builder._append_pools(code, recipe.manifest["appendPools"], core)
    refusals = []
    def refuse(label, callback):
        try:
            callback()
        except (ValueError, FileNotFoundError) as error:
            refusals.append({"case": label, "reason": str(error)})
        else:
            _require(False, identity, "native import must refuse " + label)
    record = native_manifest["appendNatives"][0]
    refuse("oversize", lambda: imports.validate_records([record] * 9))
    refuse("unmapped-library", lambda: imports.validate_records([{**record, "library": "unknown"}]))
    refuse("bool-type", lambda: imports.validate_records([{**record, "type": True}]))
    refuse("malformed-pin", lambda: imports.validate_records([{**record, "dll": {"path": str(runtime.resolve()), "sha256": "x"}}]))
    refuse("changed-dll-hash", lambda: imports._check_dll({**record, "dll": {"path": str(runtime.resolve()), "sha256": "0" * 64}}))
    refuse("wrong-field-type", lambda: imports.append_natives(code, [{**record, "type": recipe.type("f64")}], core))
    refuse("index-gap", lambda: imports.append_natives(code, [{**record, "findex": fi + 1}], core))
    refuse("reservation-after-helper", lambda: imports.reserve_import(recipe, "std", "sys_stat", signature, record["dll"]))
    imports.append_natives(code, recipe.manifest["appendNatives"], core)
    functions = {f.findex.value: f for f in code.functions}
    builder._add_functions(code, recipe.manifest["addFunctions"], builder._names(code, core), functions, core, schemas)
    helper = functions[wrapper]
    for name, args in (("ArraySize", [0, 0]), ("GetArray", [0, 0, 0])):
        refuse(name + "-wrong-types", lambda name=name, args=args: builder._typed(builder._opcode({"op": name, "args": args}, core, schemas), helper, code, core))
    del code, functions, helper, recipe, model
    gc.collect()
    emitted, build = builder.patch_hlb_bytes(raw, native_manifest)
    output = scratch / "native-import-only.hlb"
    with output.open("xb") as stream:
        stream.write(emitted)
    reread = hl.read(output)
    _require(semantics(reread) == original_semantics, identity, "import-only roundtrip must preserve all original types, globals and function semantics")
    _require(reread["natives"][:-1] == original_natives and reread["natives"][-1] ==
             {"lib": "std", "name": "sys_stat", "type": signature, "findex": fi}, identity,
             "exactly one mapped native import must append without changing existing imports")
    _require(game.read_bytes() == original and hashlib.sha256(runtime.read_bytes()).hexdigest() == runtime_sha, identity,
             "native import gate must preserve original EXE and runtime DLL")
    return {"sourceSha256": hashlib.sha256(original).hexdigest(), "runtimeSha256": runtime_sha,
            "output": str(output), "outputSha256": hashlib.sha256(emitted).hexdigest(), "manifest": native_manifest,
            "receipt": build, "wrapperFindex": wrapper, "wrapperTyped": True, "originalUnchanged": True,
            "runtimeUnchanged": True, "refusals": refusals, "runtimeVerified": False}


def check_hashlink_exception_closure_types(game: Path) -> dict:
    """Validate real shipped opcodes and refuse changed type/target operands."""
    import copy
    from . import rea_hashlink_build as builder
    from .rea_hashlink_pe import embedded_hashlink
    identity = "rea.hashlink.instrumentation"
    original = game.read_bytes()
    core, schemas = builder._toolchain()
    code = builder._decode(core, embedded_hashlink(game)["bytecode"])
    observations, refusals = [], []
    for name in ("StaticClosure", "InstanceClosure", "Rethrow"):
        function, pc, op = next((f, pc, op) for f in code.functions
                               for pc, op in enumerate(f.ops) if op.op == name)
        builder._typed(op, function, code, core)
        observations.append({"opcode": name, "findex": function.findex.value, "pc": pc})
        bad_function = copy.copy(function)
        bad_function.regs = copy.deepcopy(function.regs)
        key = "exc" if name == "Rethrow" else "dst"
        bad_function.regs[op.df[key].value].value = next(i for i, t in enumerate(code.types) if t.kind.value == 3)
        try:
            builder._typed(op, bad_function, code, core)
        except ValueError as error:
            refusals.append({"case": name + "-wrong-register-type", "reason": str(error)})
        else:
            _require(False, identity, name + " must refuse wrong register type")
        if name in {"StaticClosure", "InstanceClosure"}:
            invalid = copy.deepcopy(op)
            invalid.df["fun"].value = max(f.findex.value for f in [*code.functions, *code.natives]) + 1
            try:
                builder._typed(invalid, function, code, core)
            except ValueError as error:
                refusals.append({"case": "missing-closure-target", "reason": str(error)})
            else:
                _require(False, identity, "closure target must exist")
    # These shipped HVirtual accesses are also used by per-level biome and
    # atlas selection. Their declared field table has no HObj inheritance.
    for findex, pc in ((2333, 339), (2333, 351), (2333, 355), (2333, 357)):
        function = next(f for f in code.functions if f.findex.value == findex)
        op = function.ops[pc]
        _require(op.op == "Field", identity, "virtual field anchor must match shipped opcode")
        obj_type = function.regs[op.df["obj"].value].value
        virtual = code.types[obj_type].definition
        _require(isinstance(virtual, core.Virtual), identity, "anchor must access actual HVirtual")
        builder._typed(op, function, code, core)
        observations.append({"opcode": "Field", "findex": findex, "pc": pc, "objectType": obj_type})
        invalid = copy.deepcopy(op)
        invalid.df["field"].value = len(virtual.fields)
        try:
            builder._typed(invalid, function, code, core)
        except ValueError as error:
            refusals.append({"case": "virtual-field-out-of-range", "reason": str(error)})
        else:
            _require(False, identity, "virtual field bounds must be enforced")
        bad_function = copy.copy(function)
        bad_function.regs = copy.deepcopy(function.regs)
        bad_function.regs[op.df["dst"].value].value = next(i for i, t in enumerate(code.types) if t.kind.value == 3)
        try:
            builder._typed(op, bad_function, code, core)
        except ValueError as error:
            refusals.append({"case": "virtual-field-wrong-destination", "reason": str(error)})
        else:
            _require(False, identity, "virtual field destination type must be enforced")
    abi_anchors = [(2333, 349, "ToVirtual"), (2952, 58, "GetArray"),
                   (2952, 59, "UnsafeCast"), (3004, 2, "ToDyn"),
                   (6007, 14, "Mov"), (6007, 24, "Mov"), (34908, 11, "Mov")]
    bool_box = next((f.findex.value, pc, "ToDyn") for f in code.functions
                    for pc, op in enumerate(f.ops) if op.op == "ToDyn"
                    and code.types[f.regs[op.df["src"].value].value].kind.value == 7
                    and code.types[f.regs[op.df["dst"].value].value].kind.value == 19)
    for findex, pc, expected_name in [*abi_anchors, bool_box]:
        function = next(f for f in code.functions if f.findex.value == findex)
        op = function.ops[pc]
        _require(op.op == expected_name, identity, "mapped ABI anchor must match shipped opcode")
        builder._typed(op, function, code, core)
        observations.append({"opcode": expected_name, "findex": findex, "pc": pc,
                             "source": "shipped stage/scene/nullable ABI"})
        # Every positive anchor has a type-corrupted counterpart. In particular
        # nullable boxing is not permission to box an arbitrary pointer.
        bad_function = copy.copy(function)
        bad_function.regs = copy.deepcopy(function.regs)
        key = "src" if expected_name == "ToDyn" else "dst"
        bad_kind = 3 if expected_name in {"ToDyn", "ToVirtual", "UnsafeCast"} else 7
        bad_function.regs[op.df[key].value].value = next(i for i, t in enumerate(code.types) if t.kind.value == bad_kind)
        try:
            builder._typed(op, bad_function, code, core)
        except ValueError as error:
            refusals.append({"case": expected_name + "-mapped-ABI-wrong-type", "reason": str(error)})
        else:
            _require(False, identity, expected_name + " ABI type corruption must refuse")
    _require(game.read_bytes() == original, identity, "type gate must preserve original")
    return {"actualOpcodes": observations, "refusals": refusals,
            "sourceSha256": hashlib.sha256(original).hexdigest(), "originalUnchanged": True,
            "runtimeVerified": False}


def check_hashlink_instrumentation(root: Path, scratch: Path, game: Path, existing_output=None, native_runtime=None) -> dict:
    """Exercise one real PE growth build with inserted code, appended pools/global/function; never launch it."""
    import copy
    import gc
    import tempfile
    from . import rea_hashlink
    from .rea_hashlink_pe import build_embedded_patch, embedded_hashlink
    identity = "rea.hashlink.instrumentation"
    live_native_abi = check_hashlink_live_native_abi()
    native_import = check_hashlink_native_imports(root, scratch, game, Path(native_runtime)) if native_runtime else None
    folder = Path(tempfile.mkdtemp(prefix="hashlink-growth-", dir=scratch))
    output = Path(existing_output).resolve() if existing_output else folder / "instrumented.exe"
    original = game.read_bytes()
    source_sha = hashlib.sha256(original).hexdigest()
    model = rea_hashlink.read(game)
    branch_policy = check_hashlink_branch_policy(model)
    typed_edges = check_hashlink_exception_closure_types(game)
    void = next(i for i, typ in enumerate(model["types"]) if typ["kind"] == "void")
    boolean = next(i for i, typ in enumerate(model["types"]) if typ["kind"] == "bool")
    signature = next(i for i, typ in enumerate(model["types"]) if typ["kind"] == "fun" and not typ["args"] and typ["ret"] == void)
    anchor = next(fn for fn in model["functions"] if 2 < fn["nops"] < 100 and model["names"].get(fn["findex"])
                  and any(op in {"JTrue", "JFalse", "JAlways"} for op, args in fn["ops"]))
    function_identity = {"name": model["names"][anchor["findex"]], "findex": anchor["findex"]}
    first_op, first_args = anchor["ops"][0]
    new_findex = max([fn["findex"] for fn in model["functions"]] + [fn["findex"] for fn in model["natives"]]) + 1
    manifest = {"schema": "neyvia.hashlink.patch.v1", "appendPools": {"strings": ["neyvia-contract-growth"],
                "ints": [-2147483648, 2147483647], "floats": [1.5]}, "appendGlobals": [boolean],
                "addFunctions": [{"findex": new_findex, "type": signature, "registers": [void],
                                  "ops": [{"op": "Ret", "args": [0]}],
                                  "debugFrom": {"function": function_identity, "op": 0}}],
                "operations": [{"kind": "insert_ops", "function": function_identity, "start": 0,
                                "expected": [{"op": first_op, "args": first_args}],
                                "replacement": [{"op": "Nop", "args": []}]}]}
    def semantic(function):
        return {key: value for key, value in function.items() if key != "op_spans"}
    def fingerprint(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    expected_anchor = copy.deepcopy(anchor)
    expected_anchor["ops"].insert(0, ("Nop", []))
    expected_anchor["nops"] += 1
    if "debug_lines" in expected_anchor:
        expected_anchor["debug_lines"].insert(0, expected_anchor["debug_lines"][0])
    original_ids = {fn["findex"] for fn in model["functions"]}
    expected_functions = {fn["findex"]: fingerprint(semantic(expected_anchor if fn["findex"] == anchor["findex"] else fn))
                          for fn in model["functions"]}
    expected_pools = {key: model[key] + manifest["appendPools"][key] for key in ("strings", "ints", "floats")}
    expected_globals = model["globals"] + [boolean]
    before_counts = dict(model["counts"])
    original_hlb_size = model["end"] - model["offset"]
    expected_new_debug = anchor.get("debug_lines", [None])[0]
    del model, anchor, expected_anchor
    gc.collect()
    if existing_output:
        _require(output.is_file() and output.is_relative_to(scratch.resolve()), identity, "replay requires an existing workspace candidate")
        receipt = {"replayReadback": True, "output": str(output),
                   "boundary": "Independent reread of the candidate emitted by the prior build; no serializer invocation repeated"}
    else:
        receipt = build_embedded_patch(game, expected_sha256=source_sha, workspace=folder, output_path=output, manifest=manifest)
        _require(receipt["resourceWrite"] == "appended-resource-payload-section", identity, "appended pools/code must exercise the section-preserving PE resource writer")
    reread = rea_hashlink.read(output)
    actual_functions = {fn["findex"]: fingerprint(semantic(fn)) for fn in reread["functions"] if fn["findex"] in original_ids}
    _require(actual_functions == expected_functions, identity, "all original functions must retain semantics; the anchored function gains only prefix Nop/debug entry")
    for key, values in expected_pools.items():
        _require(reread[key] == values, identity, f"appended {key} must preserve every original pool entry")
    _require(reread["globals"] == expected_globals, identity, "the bool global must append without changing existing globals")
    new_function = next(fn for fn in reread["functions"] if fn["findex"] == new_findex)
    _require(new_function["type"] == signature and new_function["regs"] == [void] and new_function["ops"] == [("Ret", [0])], identity,
             "the new zero-argument void function must have the exact signature/registers/return")
    _require(expected_new_debug is None or new_function["debug_lines"] == [expected_new_debug], identity, "new function debug anchor must survive reopening")
    expected_counts = {**before_counts, "strings": before_counts["strings"] + 1, "ints": before_counts["ints"] + 2,
                       "floats": before_counts["floats"] + 1, "globals": before_counts["globals"] + 1,
                       "functions": before_counts["functions"] + 1}
    _require(reread["counts"] == expected_counts, identity, "all appended counts must agree with independent parsing")
    del reread
    gc.collect()
    inventory = embedded_hashlink(output)
    from .rea_hashlink_pe import _verify_container
    _verify_container(embedded_hashlink(game), inventory, inventory["bytecode"])
    _require(inventory["machine"] == 332 and inventory["resource"]["size"] > original_hlb_size, identity,
             "the grown HashLink resource must remain in the exact game's x86 container; whole PE size may retain alignment padding")
    _require(game.read_bytes() == original, identity, "instrumentation build must preserve the original file bytes")
    return {"source": str(game), "sourceSha256": source_sha, "output": str(output), "outputSha256": hashlib.sha256(output.read_bytes()).hexdigest(),
            "manifest": manifest, "receipt": receipt, "branchPolicy": branch_policy, "nativeImport": native_import, "liveNativeAbi": live_native_abi, "exceptionClosureTypes": typed_edges,
            "independentSemanticReparse": True, "runtimeVerified": False,
            "limitations": ["No VM boot or gameplay; new instructions/function are a structural diagnostic only"]}


def check_hashlink_runtime_preflight(root: Path, scratch: Path, game: Path, built: Path) -> dict:
    """Prepare the actual workspace binary and prove refusal paths without launching or switching anything."""
    import tempfile
    from . import rea_hashlink_run
    identity = "rea.hashlink.runtime-preflight"
    source_file = Path(rea_hashlink_run.__file__)
    source_before = hashlib.sha256(source_file.read_bytes()).hexdigest()
    folder = Path(tempfile.mkdtemp(prefix="hashlink-runtime-", dir=scratch))
    manager = rea_hashlink_run.HashLinkRunManager(folder)
    game_before, build_before = game.read_bytes(), built.read_bytes()
    profile = {"executable": str(built), "executableSha256": hashlib.sha256(build_before).hexdigest(),
               "observerDir": "observer", "maxSeconds": 10, "maxBytes": 1048576, "arguments": [], "env": {}}
    refusals = {}
    installed = folder / "steamapps" / "common" / "Installed" / game.name
    installed.parent.mkdir(parents=True)
    installed.write_bytes(game_before)
    try:
        run = manager.prepare(profile)
        _require(run["status"] == "prepared" and run["launched"] is False and run["samples"] == [], identity,
                 "preflight may prepare the real HashLink image but must never label it launched")
        persisted = json.loads((Path(run["observerDir"]) / "profile.json").read_text(encoding="utf-8"))
        _require(persisted["executable"] == str(built.resolve()) and persisted["executableSha256"] == profile["executableSha256"], identity,
                 "prepared profile must persist the actual emitted image path and SHA")
        observed = manager.observe(run["runId"])
        _require(observed["ok"] is False and observed["gameplayProven"] is False and observed["pairs"] == [], identity,
                 "an empty unlaunched observer must never report gameplay or successful capture")
        movie = folder / "unstarted.mp4"
        try:
            manager.film(run["runId"], movie)
            _require(False, identity, "an unstarted run must not produce a film")
        except ValueError as error:
            refusals["unstarted-film"] = str(error)
        _require(not movie.exists(), identity, "refused film must publish no movie")
        for label, changed in (("wrong-sha", {"executableSha256": "0" * 64, "observerDir": "bad-pin"}),
                               ("installed-game", {"executable": str(installed), "executableSha256": hashlib.sha256(game_before).hexdigest(),
                                                   "observerDir": "installed"}),
                               ("unowned-switch", {"switch": {"build": "any"}, "observerDir": "switch"})):
            try:
                manager.prepare({**profile, **changed})
                _require(False, identity, f"preflight must refuse {label}")
            except ValueError as error:
                refusals[label] = str(error)
        try:
            manager.prepare(profile)
            _require(False, identity, "an existing observer directory must not be reused")
        except ValueError as error:
            refusals["reused-observer-directory"] = str(error)
        _require(len(manager.runs) == 1 and all(row["process"] is None and row["worker"] is None for row in manager.runs.values()), identity,
                 "preflight and all refusal cases must own no process or desktop worker")
        _require(game.read_bytes() == game_before and built.read_bytes() == build_before, identity,
                 "preflight must preserve exact installed source and workspace build bytes")
    finally:
        manager.close()
    source_after = hashlib.sha256(source_file.read_bytes()).hexdigest()
    _require(source_after == source_before, identity, "runtime source must not change during this preflight")
    return {"runtimeSource": str(source_file), "runtimeSourceSha256": source_before, "sourceStable": True,
            "prepared": run, "observation": observed, "refusals": refusals,
            "noGameLaunch": True, "noSwitch": True, "runtimeVerified": False,
            "boundary": "Prepare/observe/refusal source gate only; private-desktop launch, game observer and film remain unproven"}


def self_check(scratch=None) -> dict:
    import tempfile
    from .contract_gate import wants
    base = (Path(scratch or tempfile.mkdtemp(prefix="proofs-rea-")) / "rea").resolve()
    base.mkdir(parents=True, exist_ok=True)
    root = base / "state"
    root.mkdir(exist_ok=True)
    cases, skipped = [], []
    previous = os.environ.get("NEYVIA_GAMEDEV_WORKSPACE")
    os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = str(base)
    try:
        if wants("rea.evidence.recorded"):
            cases.append({"id": "rea.evidence", "contracts": ["rea.evidence.recorded"], "ok": True, "observed": check_evidence(root, base)})
        if wants("rea.sensitive.refused"):
            cases.append({"id": "rea.sensitive", "contracts": ["rea.sensitive.refused"], "ok": True, "observed": check_sensitive(root, base)})
        if wants("rea.managed.il-trace"):
            observed = check_managed(root, base)
            if observed is None:
                skipped.append({"contract": "rea.managed.il-trace", "reason": "no .NET shared runtime assembly on this PC to read"})
            else:
                cases.append({"id": "rea.managed", "contracts": ["rea.managed.il-trace"], "ok": True, "observed": observed})
        if wants("rea.javascript.graph"):
            cases.append({"id": "rea.javascript", "contracts": ["rea.javascript.graph"], "ok": True, "observed": check_javascript(root, base)})
        if wants("rea.security.offline-readonly"):
            cases.append({"id": "rea.security", "contracts": ["rea.security.offline-readonly"], "ok": True, "observed": check_security(root, base)})
        if wants("rea.upstream.allowlist"):
            cases.append({"id": "rea.upstream", "contracts": ["rea.upstream.allowlist"], "ok": True, "observed": check_upstream(root, base)})
        if wants("rea.unknowns.ledger"):
            if not (base / "fixture.zip").exists():
                check_evidence(root, base)
            cases.append({"id": "rea.unknowns", "contracts": ["rea.unknowns.ledger"], "ok": True, "observed": check_unknowns(root, base)})
        if wants("rea.hashlink.hooks"):
            game = hashlink_fixture()
            if game is None:
                skipped.append({"contract": "rea.hashlink.hooks", "reason": f"no HashLink game at {HASHLINK_ENV} or {HASHLINK_DEFAULT}"})
            else:
                cases.append({"id": "rea.hashlink", "contracts": ["rea.hashlink.hooks"], "ok": True, "observed": check_hashlink(root, base, game)})
        if wants("rea.hashlink.patch-build"):
            game = hashlink_fixture()
            if game is None:
                skipped.append({"contract": "rea.hashlink.patch-build", "reason": f"no shipped x86 HashLink game at {HASHLINK_ENV} or {HASHLINK_DEFAULT}"})
            else:
                cases.append({"id": "rea.hashlink-build", "contracts": ["rea.hashlink.patch-build"], "ok": True,
                              "observed": check_hashlink_build(root, base, game)})
        if wants("rea.hashlink.build-observer"):
            game = hashlink_fixture()
            built = Path(os.environ.get("NEYVIA_REA_HASHLINK_OUTPUT", ""))
            if game is None or not built.is_file():
                skipped.append({"contract": "rea.hashlink.build-observer", "reason": "requires source and an existing emitted candidate via NEYVIA_REA_HASHLINK_OUTPUT"})
            else:
                cases.append({"id": "rea.hashlink-build-observer", "contracts": ["rea.hashlink.build-observer"], "ok": True,
                              "observed": check_hashlink_build_observer(root, base, game, built)})
        if wants("rea.hashlink.instrumentation"):
            game = hashlink_fixture()
            if game is None:
                skipped.append({"contract": "rea.hashlink.instrumentation", "reason": "requires the shipped x86 HashLink fixture"})
            else:
                cases.append({"id": "rea.hashlink-instrumentation", "contracts": ["rea.hashlink.instrumentation"], "ok": True,
                              "observed": check_hashlink_instrumentation(root, base, game,
                                                                       os.environ.get("NEYVIA_REA_HASHLINK_INSTRUMENTATION_OUTPUT"))})
        if wants("rea.hashlink.runtime-preflight"):
            game = hashlink_fixture()
            built = Path(os.environ.get("NEYVIA_REA_HASHLINK_OUTPUT", ""))
            if game is None or not built.is_file():
                skipped.append({"contract": "rea.hashlink.runtime-preflight", "reason": "requires the shipped game and existing workspace image via NEYVIA_REA_HASHLINK_OUTPUT"})
            else:
                cases.append({"id": "rea.hashlink-runtime-preflight", "contracts": ["rea.hashlink.runtime-preflight"], "ok": True,
                              "observed": check_hashlink_runtime_preflight(root, base, game, built)})
        if wants("gamedev.mod.create-verify-sandbox"):
            cases.append({"id": "gamedev.mod.workflow", "contracts": ["gamedev.mod.create-verify-sandbox"], "ok": True, "observed": check_mod_workflow(root, base / "modwf")})
        if wants("gamedev.mod.run-headless"):
            engine = luanti_install()
            if engine is None:
                skipped.append({"contract": "gamedev.mod.run-headless", "reason": f"no Luanti install at {LUANTI_ENV} or {LUANTI_DEFAULT}; the headless proof needs the real engine"})
            else:
                live = base / "modrun"
                live.mkdir(exist_ok=True)
                cases.append({"id": "gamedev.mod.run", "contracts": ["gamedev.mod.run-headless"], "ok": True, "observed": check_mod_run(root, live, engine)})
        if wants("gamedev.mod.film-client"):
            from .rea_game_film import backend_status
            engine, backend = luanti_install(), backend_status()
            if engine is None or not backend["ok"]:
                skipped.append({"contract": "gamedev.mod.film-client", "reason": "no Luanti install to create the mod against" if engine is None
                                else f"the hidden film backend is missing {backend['missing']}: {backend['install']}"})
            else:
                filmed = base / "modfilm"
                filmed.mkdir(exist_ok=True)
                cases.append({"id": "gamedev.mod.film", "contracts": ["gamedev.mod.film-client"], "ok": True, "observed": check_mod_film(root, filmed, engine)})
    finally:
        if previous is None:
            os.environ.pop("NEYVIA_GAMEDEV_WORKSPACE", None)
        else:
            os.environ["NEYVIA_GAMEDEV_WORKSPACE"] = previous
    return {"ok": bool(cases), "cases": cases, "skipped": skipped, "contracts": sorted({c for case in cases for c in case["contracts"]})}
