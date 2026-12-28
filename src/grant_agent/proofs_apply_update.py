"""Apply update contracts (neyvia_apply.py): sort the changes, build only what changed, reload in place, wait for
the safe point, switch, check, roll back.

Everything runs on a scratch tree with its own releases: a tiny product (one interface file, two service modules,
a config file, a contract file, a tool script) under git, a first release frozen from it, and a stand-in for the
running service whose interface folder, code stamp and restarts are real Python state. Reloading runs in a child
Python process so the verifier's own modules are never touched. The safe point reads a real broker database, a
real PLAYABLE.json busy file and a real process named hl.exe. The app check drives headless Chromium against a
loopback fixture. No live service, chat, game or model is touched.
"""
from __future__ import annotations

import hashlib
import json
import os
import py_compile
import shutil
import sqlite3
import subprocess
import ast
import sys
import tempfile
import time
import types
from pathlib import Path
from types import SimpleNamespace

CONTRACTS = ("update.apply.sort", "update.apply.reload", "update.apply.safe-point", "update.apply.switch-rollback",
             "update.apply.blank-guard", "update.apply.restart-resume", "update.mod.tools",
             "update.runtime.assets", "update.ship.one-change", "update.ship.refuses", "update.apply.keeps-running-code")
TEST_PORT = 48299  # a key for the scratch job files only; nothing listens on it
FIRST = "20260101-000000"
FILES = {
    "package.json": '{"name": "neyvia-desktop", "version": "0.0.1"}\n',
    "web/index.html": "<div id=\"root\"></div>\n",
    "web/src/App.jsx": "export const greeting = 'hello';\n",
    "src/grant_agent/fx_tools.py": "def answer():\n    return 1\n",
    "src/grant_agent/fx_same.py": "def same():\n    return 'same'\n",
    "config/app.json": '{"a": 1}\n',
    "config/proofs/fx.json": '{"area": "fx"}\n',
    "scripts/tool.py": "print('tool')\n",
    "scripts/run_web_backend.py": "print('service')\n",
    "scripts/nx_promote.py": "# scratch promotion entry\n",
    "packages/neyvia-sdk/index.js": "export const sdk = 1;\n",
}


def require(value, contract, message):
    if not value:
        raise ValueError(f"{contract}: {message}")


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _edit(path: Path, text: str) -> None:
    """A real edit: new bytes and a newer modification time than any copy of the old ones."""
    path.write_text(text, encoding="utf-8")
    later = time.time_ns() + 5_000_000_000
    os.utime(path, ns=(later, later))


def _tree(base: Path) -> Path:
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    tree = base / "tree"
    for name, text in FILES.items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text(text, encoding="utf-8")
    # With its first commit, like every real folder: Apply compares running files with the folder's history.
    for step in (["init", "-q"], ["add", "-A"], ["-c", "user.name=Neyvia", "-c", "user.email=neyvia@example.invalid", "commit", "-q", "-m", "First"]):
        subprocess.run(["git", *step], cwd=tree, check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    return tree


def _web(folder: Path, marker: str) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(f"<div id=\"root\">{marker}</div>\n", encoding="utf-8")
    (folder / "desktop-entry.json").write_text(json.dumps({"js": "assets/a.js", "builtAt": marker}), encoding="utf-8")


def _first_release(tree: Path) -> Path:
    """What a full promotion leaves: a frozen backend with compiled modules, an interface build, release.json."""
    from . import neyvia_apply as na
    from .neyvia_updates import source_hashes
    folder = na.releases_dir(tree) / FIRST
    for part in ("src", "config", "packages"):
        shutil.copytree(tree / part, folder / "backend" / part)
    (folder / "backend" / "scripts").mkdir(parents=True)
    shutil.copy2(tree / "scripts" / "run_web_backend.py", folder / "backend" / "scripts" / "run_web_backend.py")
    for module in (folder / "backend" / "src" / "grant_agent").glob("*.py"):
        py_compile.compile(str(module), cfile=str(module.parent / "__pycache__" / f"{module.stem}.{sys.implementation.cache_tag}.pyc"),
                           invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
    _web(folder / "web-release", FIRST)
    na.save(folder / "release.json", {"stamp": FIRST, "entry": str(folder / "backend" / "scripts" / "run_web_backend.py"),
                                      "staticRoot": str(folder / "web-release"), "source": str(tree), "version": "0.0.1",
                                      "sourceHashes": source_hashes(tree)})
    return folder


class _Patched:
    """Swap module attributes for the length of one procedure, and put them back whatever happens."""

    def __init__(self, module, **values):
        self.module, self.values, self.saved = module, values, {}

    def __enter__(self):
        for name, value in self.values.items():
            self.saved[name] = getattr(self.module, name)
            setattr(self.module, name, value)
        return self

    def __exit__(self, *exc):
        for name, value in self.saved.items():
            setattr(self.module, name, value)


class _Env:
    def __init__(self, **values):
        # These fixtures fake the service and every port owner, so Apply's preview copy and its after-switch check (real
        # processes and real HTTP) cannot run here; both have their own contracts (apply.preview-first,
        # switch.after-check-*, area change-checks) and are proven on scratch services.
        self.values, self.saved = {"NEYVIA_APPLY_PREVIEW": "0", "NEYVIA_AFTER_SWITCH_CHECK": "0", **values}, {}

    def __enter__(self):
        for key, value in self.values.items():
            self.saved[key] = os.environ.get(key)
            os.environ[key] = value

    def __exit__(self, *exc):
        for key, value in self.saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _stub_interface(source: Path, out: Path, progress) -> dict:
    from . import neyvia_apply as na
    progress("building", "Building the interface")
    _web(out, (source / "web" / "src" / "App.jsx").read_text(encoding="utf-8").strip())
    return na.interface_hashes_of(source)


def _stub_service(source: Path, folder: Path, progress, previous=None, known=None, engine=None) -> dict:
    """build_service without the compile-and-import step (the fixture has no web backend to import)."""
    from . import neyvia_apply as na
    hashes, counts = dict(known or {}), {"linked": 0, "copied": 0}
    for part in na.BACKEND_PARTS:
        if (source / part).is_dir():
            na._freeze_part(source, part, folder / "backend", previous, hashes, counts)
    (folder / "backend" / "scripts").mkdir(parents=True, exist_ok=True)
    shutil.copy2(source / "scripts" / "run_web_backend.py", folder / "backend" / "scripts" / "run_web_backend.py")
    hashes["scripts/run_web_backend.py"] = _sha(source / "scripts" / "run_web_backend.py")
    _stub_service.counts = counts
    return hashes


# ---------------------------------------------------------------- update.apply.sort

def runtime_assets_procedure(base: Path) -> dict:
    """Freeze real runtime resource bytes without a service, browser or source-control operation."""
    from . import neyvia_apply as na
    base = Path(base)
    source, frozen = base / "source", base / "release" / "backend"
    relative = "scripts/gamedev/browser.html"
    require("scripts/gamedev" in na.BACKEND_PARTS and na.kind_of(relative) == "service",
            "update.apply.sort", "Game Dev assets must be a service part")
    payload = b"<!doctype html><title>Owned runtime asset</title>"
    asset = source / relative
    asset.parent.mkdir(parents=True, exist_ok=True)
    asset.write_bytes(payload)
    hashes, counts = {}, {"linked": 0, "copied": 0}
    na._freeze_part(source, "scripts/gamedev", frozen, None, hashes, counts)
    require((frozen / relative).read_bytes() == payload and hashes[relative] == hashlib.sha256(payload).hexdigest(),
            "update.apply.sort", "The frozen runtime asset must have its exact source bytes and hash")
    asset.write_bytes(payload + b"changed")
    require((frozen / relative).read_bytes() == payload, "update.apply.sort", "Editing source must not alter a sealed runtime asset")
    return {"ok": True, "contracts": ["update.apply.sort"], "checks": 3, "boundary": "Owned asset bytes, real release freezer; no service or git operation"}


def _sort_procedure(base: Path) -> dict:
    from . import neyvia_apply as na
    from .neyvia_updates import source_hashes
    contract = "update.apply.sort"
    for name, kind in (("web/src/App.jsx", "interface"), ("package.json", "interface"), ("src/grant_agent/x.py", "service"),
                       ("scripts/run_web_backend.py", "service"), ("scripts/tool.py", "tools"), ("web/src/a.test.mjs", "tools"),
                       ("packages/neyvia-sdk/index.js", "both"), ("config/proofs/fx.json", "checks"), ("config/app.json", "service")):
        require(na.kind_of(name) == kind, contract, f"{name} belongs to the {kind} part")
    tree = _tree(base)
    first = _first_release(tree)
    code = na.read_json(first / "release.json")
    require(na.compare(source_hashes(tree), code["sourceHashes"], code["sourceHashes"]) == {"interface": [], "service": [], "checks": []},
            contract, "an unchanged tree has nothing pending")
    for name, text in (("web/src/App.jsx", "export const greeting = 'hi';\n"), ("src/grant_agent/fx_tools.py", "def answer():\n    return 2\n"),
                       ("config/proofs/fx.json", '{"area": "fx", "v": 2}\n'), ("scripts/tool.py", "print('tool 2')\n"),
                       ("packages/neyvia-sdk/index.js", "export const sdk = 2;\n")):
        _edit(tree / name, text)
    # Same size and timestamp, different Python bytes. Apply must compare and freeze the edit.
    original_stat = (first / "backend/src/grant_agent/fx_tools.py").stat()
    os.utime(tree / "src/grant_agent/fx_tools.py", ns=(original_stat.st_atime_ns, original_stat.st_mtime_ns))
    groups = na.compare(na._fresh_source_hashes(tree), code["sourceHashes"], code["sourceHashes"])
    require(groups == {"interface": ["packages/neyvia-sdk/index.js", "web/src/App.jsx"],
                       "service": ["packages/neyvia-sdk/index.js", "src/grant_agent/fx_tools.py"], "checks": ["config/proofs/fx.json"]},
            contract, f"each change is sorted to the part it changes and tool scripts are never pending: {groups}")
    state = {"code": FIRST, "web": FIRST}
    with _Patched(na, build_interface=_stub_interface, build_service=_stub_service):
        only_web = na.build_release(tree, state, {"interface": ["web/src/App.jsx"], "service": [], "checks": []}, lambda *a, **k: None)
        manifest = na.read_json(only_web / "release.json")
        require(manifest["entry"] == code["entry"] and manifest["parts"] == {"service": FIRST, "interface": only_web.name}
                and not (only_web / "backend").exists() and manifest["by"] == "apply", contract,
                "an interface-only change builds only the interface; the release names the running service's folder")
        time.sleep(1.05)  # release stamps are per second
        only_service = na.build_release(tree, state, {"interface": [], "service": ["src/grant_agent/fx_tools.py"], "checks": []}, lambda *a, **k: None)
    manifest = na.read_json(only_service / "release.json")
    new, old = only_service / "backend", first / "backend"
    tag = sys.implementation.cache_tag
    require(manifest["staticRoot"] == code["staticRoot"] and manifest["parts"]["interface"] == FIRST and not (only_service / "web-release").exists(),
            contract, "a service-only change does not rebuild the interface")
    require(os.path.samefile(new / "config" / "app.json", old / "config" / "app.json")
            and os.path.samefile(new / "src" / "grant_agent" / "fx_same.py", old / "src" / "grant_agent" / "fx_same.py")
            and os.path.samefile(new / "src" / "grant_agent" / "__pycache__" / f"fx_same.{tag}.pyc",
                                 old / "src" / "grant_agent" / "__pycache__" / f"fx_same.{tag}.pyc"),
            contract, "unchanged files and their compiled bytecode are shared with the running release, not copied")
    changed = new / "src" / "grant_agent" / "fx_tools.py"
    require(not os.path.samefile(changed, old / "src" / "grant_agent" / "fx_tools.py") and "return 2" in changed.read_text(encoding="utf-8")
            and not (new / "src" / "grant_agent" / "__pycache__" / f"fx_tools.{tag}.pyc").exists()
            and manifest["sourceHashes"]["src/grant_agent/fx_tools.py"] == _sha(tree / "src" / "grant_agent" / "fx_tools.py"), contract,
            "a changed file is copied with its new bytes and hash, and its stale bytecode is not carried over")
    require("return 1" in (old / "src" / "grant_agent" / "fx_tools.py").read_text(encoding="utf-8"),
            contract, "the running release's own files are never written")
    return {"groups": groups, "interfaceOnly": {"entry": "running release", "parts": na.read_json(only_web / "release.json")["parts"]},
            "serviceOnly": {"parts": manifest["parts"], "linked": _stub_service.counts["linked"], "copied": _stub_service.counts["copied"]}}


# ---------------------------------------------------------------- update.apply.reload

A1 = "import threading\nLOCK = threading.Lock()\n_jobs = {}\nLIMIT = 1\n\n\ndef version():\n    return 'v1'\n"
A2 = A1.replace("LIMIT = 1", "LIMIT = 2").replace("'v1'", "'v2'")
A3 = A1.replace("LIMIT = 1", "LIMIT = 3").replace("'v1'", "'v3'") + "\nfrom .zz_fx_missing import nothing\n"
B = "from .zz_fx_a import version\n\n\ndef report():\n    return 'b sees ' + version()\n"
C1 = "class Registry:\n    def __init__(self):\n        self.items = []\n\n\nINSTANCE = Registry()\n"
C2 = C1.replace("self.items = []", "self.items = [1]")

CHILD = r'''
import json, sys, threading
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0, sys.argv[1])
import grant_agent
grant_agent.__path__.append(sys.argv[2])
from grant_agent import neyvia_apply as na
from grant_agent import zz_fx_a, zz_fx_b, zz_fx_c
out = {}
lock = zz_fx_a.LOCK
zz_fx_a._jobs["in-flight"] = 1
backend = SimpleNamespace(root=sys.argv[3], static_root=Path(sys.argv[3]))
reply = na.live_command(backend, {"op": "reload", "stamp": sys.argv[4], "files": ["src/grant_agent/zz_fx_a.py"]})
out["good"] = {"reloaded": reply["reloaded"], "order": reply["order"], "code": reply["code"], "a": zz_fx_a.version(),
               "limit": zz_fx_a.LIMIT, "b": zz_fx_b.report(), "sameLock": zz_fx_a.LOCK is lock, "jobs": zz_fx_a._jobs,
               "path": list(grant_agent.__path__)}
registry = zz_fx_c.INSTANCE
reply = na.live_command(backend, {"op": "reload", "stamp": sys.argv[5], "files": ["src/grant_agent/zz_fx_c.py"]})
out["refused"] = {"reloaded": reply["reloaded"], "why": reply.get("why"), "same": zz_fx_c.INSTANCE is registry, "code": reply["code"]}
try:
    na.live_command(backend, {"op": "reload", "stamp": sys.argv[6], "files": ["src/grant_agent/zz_fx_a.py"]})
    out["broken"] = {"raised": False}
except RuntimeError as exc:
    out["broken"] = {"raised": True, "error": str(exc), "a": zz_fx_a.version(), "limit": zz_fx_a.LIMIT, "b": zz_fx_b.report(),
                     "sameLock": zz_fx_a.LOCK is lock, "jobs": zz_fx_a._jobs, "path": list(grant_agent.__path__),
                     "code": na._live_state(backend)["code"]}
print(json.dumps(out))
'''


def _code_release(tree: Path, stamp: str, files: dict) -> Path:
    from . import neyvia_apply as na
    folder = na.releases_dir(tree) / stamp
    package = folder / "backend" / "src" / "grant_agent"
    package.mkdir(parents=True)
    for name, text in files.items():
        (package / name).write_text(text, encoding="utf-8")
    (folder / "backend" / "scripts").mkdir()
    (folder / "backend" / "scripts" / "run_web_backend.py").write_text("print('service')\n", encoding="utf-8")
    na.save(folder / "release.json", {"stamp": stamp, "entry": str(folder / "backend" / "scripts" / "run_web_backend.py"),
                                      "staticRoot": str(folder / "web-release"), "by": "apply"})
    return folder


def _reload_procedure(base: Path) -> dict:
    from . import neyvia_apply as na
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "update.apply.reload"
    src = base / "src"
    for text, verdict in ((A1, None), (B, None), ("import re\nWORD = re.compile('x')\nTABLE = {'a': 1}\n", None)):
        tree = ast.parse(text)
        require(na.module_safety(tree) == verdict, contract, f"plain functions and data reload in place: {text[:40]!r}")
    for text, word in ((C1, "keeps objects of class Registry"), ("import argparse\nPARSER = argparse.ArgumentParser()\n", "runs argparse.ArgumentParser()"),
                       ("from functools import wraps\n@register\ndef f():\n    pass\n", "registers f with register"),
                       ("import threading\nthreading.Thread(target=print).start()\n", "runs Expr code")):
        require(word in (na.module_safety(ast.parse(text)) or ""), contract, f"code that leaves live objects behind is refused: {word}")
    require(na.kept_names(ast.parse(A1)) == ["LOCK", "_jobs"], contract, "a lock and an empty registry keep their live objects; constants take new values")
    tree = base / "tree"
    (tree / "scripts").mkdir(parents=True)
    (tree / "scripts" / "nx_promote.py").write_text("", encoding="utf-8")
    (tree / "package.json").write_text(FILES["package.json"], encoding="utf-8")
    subprocess.run(["git", "init", "-q", str(tree)], check=True, capture_output=True, **hidden_windows_subprocess_kwargs())
    v1 = base / "v1" / "grant_agent"
    v1.mkdir(parents=True)
    for name, text in (("zz_fx_a.py", A1), ("zz_fx_b.py", B), ("zz_fx_c.py", C1)):
        (v1 / name).write_text(text, encoding="utf-8")
    good = _code_release(tree, "20260101-000101", {"zz_fx_a.py": A2, "zz_fx_b.py": B, "zz_fx_c.py": C1})
    refused = _code_release(tree, "20260101-000102", {"zz_fx_a.py": A2, "zz_fx_b.py": B, "zz_fx_c.py": C2})
    broken = _code_release(tree, "20260101-000103", {"zz_fx_a.py": A3, "zz_fx_b.py": B, "zz_fx_c.py": C1})
    plan = na.reload_plan(good / "backend" / "src", ["src/grant_agent/zz_fx_a.py"])
    require(plan == {"reload": True, "order": ["grant_agent.zz_fx_a", "grant_agent.zz_fx_b"], "added": ["grant_agent.zz_fx_b"]},
            contract, f"a module that bound names from the changed one reloads with it, after it: {plan}")
    require(na.reload_plan(good / "backend" / "src", ["src/grant_agent/neyvia_apply.py"])["reload"] is False
            and na.reload_plan(good / "backend" / "src", ["config/app.json"])["reload"] is False, contract,
            "the service's own core and non-code files are never reloaded in place")
    docs = na.reload_plan(good / "backend" / "src", ["src/grant_agent/zz_fx_a.py", "config/neyvia.modules.json", "MODULES.md",
                                                     "modules/backend.zz_fx_a/README.md"])
    require(docs["reload"] is True and docs["order"] == plan["order"], contract,
            f"the generated module registry and its pages alone never force a restart: {docs}")
    result = subprocess.run([sys.executable, "-c", CHILD, str(Path(na.__file__).resolve().parents[1]), str(v1), str(tree),
                             good.name, refused.name, broken.name], capture_output=True, text=True, encoding="utf-8", errors="replace",
                            timeout=120, env={**os.environ, "NX_MAIN_TREE": str(tree), "PYTHONDONTWRITEBYTECODE": "1"},
                            **hidden_windows_subprocess_kwargs())
    require(result.returncode == 0, contract, f"the reloading process ran: {result.stderr[-1500:]}")
    out = json.loads(result.stdout.strip().splitlines()[-1])
    g = out["good"]
    require(g["order"] == ["grant_agent.zz_fx_a", "grant_agent.zz_fx_b"] and g["a"] == "v2" and g["b"] == "b sees v2" and g["limit"] == 2,
            contract, f"the running process now runs the new code, binders included: {g}")
    require(g["sameLock"] and g["jobs"] == {"in-flight": 1}, contract, "the lock and the in-flight registry are the same live objects after the reload")
    require(g["code"] == good.name and g["path"] == [str(good / "backend" / "src" / "grant_agent")], contract,
            "modules not loaded yet load from the new release from now on")
    r = out["refused"]
    require(r["reloaded"] is False and "keeps objects of class Registry" in (r["why"] or "") and r["same"] and r["code"] == good.name,
            contract, f"a module holding live objects is refused untouched, so the job restarts the service instead: {r}")
    k = out["broken"]
    require(k["raised"] and "the old code is back" in k["error"] and k["a"] == "v2" and k["limit"] == 2 and k["b"] == "b sees v2"
            and k["sameLock"] and k["jobs"] == {"in-flight": 1} and k["path"] == g["path"] and k["code"] == good.name, contract,
            f"a reload that fails half-way puts the previous code, paths and live state back: {k}")
    return out


# ---------------------------------------------------------------- update.apply.safe-point

class _Owner:
    def __init__(self, turns):
        self.turns = turns

    def _port_owner(self, port):
        return 4242

    def _active_turn_children(self, owner):
        return set(self.turns)


class _Listing:
    def __init__(self, sessions):
        self.sessions = sessions

    def call(self, command, payload=None, timeout=30):
        require(command == "connected_sessions_list_command", "update.apply.safe-point", "titles come from the chat list")
        return {"sessions": self.sessions}


def _game_stand_in(base: Path):
    """A real process named hl.exe (a copy of Windows ping, waiting on loopback; elsewhere of the system's sleep)."""
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    if os.name != "nt":
        exe = base / "hl.exe"
        shutil.copy(shutil.which("sleep"), exe)
        return subprocess.Popen([str(exe), "120"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    ping = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "PING.EXE"
    exe = base / "hl.exe"
    shutil.copy2(ping, exe)
    return subprocess.Popen([str(exe), "-n", "120", "127.0.0.1"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            **hidden_windows_subprocess_kwargs())


def _safe_point_procedure(base: Path) -> dict:
    import psutil
    from . import neyvia_apply as na
    contract = "update.apply.safe-point"
    tree = base / "tree"
    (tree / ".agent_control").mkdir(parents=True)
    mod = base / "TowerGame"
    mod.mkdir()
    (mod / "PLAYABLE.json").write_text(json.dumps({"busy": {"file": "switch-state.json", "key": "active"}}), encoding="utf-8")
    (mod / "switch-state.json").write_text(json.dumps({"active": "b7"}), encoding="utf-8")
    database = tree / ".agent_control" / "connected_chats.sqlite3"
    with sqlite3.connect(database) as db:
        db.execute("CREATE TABLE connected_session_runs (pid INTEGER, session_key TEXT, started REAL, state TEXT)")
        db.execute("INSERT INTO connected_session_runs VALUES (?, ?, ?, ?)", (31337, "s1", time.time() - 185, "running"))
        db.execute("INSERT INTO connected_session_runs VALUES (?, ?, ?, ?)", (31338, "s2", time.time() - 600, "completed"))
    na.save(na.state_dir(tree) / "job.json", {"stage": "waiting_turns", "pid": os.getpid(), "candidate": {"stamp": "20261019-200611"}})
    sessions = [{"id": "s1", "title": "## Tower Game", "cwd": str(mod)}]
    elsewhere = sorted(f"{name.removesuffix('.exe')} is running" for name in
                       na.GAME_PROCESSES & {p.info["name"].lower() for p in psutil.process_iter(["name"]) if p.info.get("name")})
    game = _game_stand_in(base)
    try:
        owner = _Owner({31337, os.getpid()})
        with _Patched(na, _promote=lambda source: owner):
            reasons = na.blockers(tree, na.PORT, _Listing(sessions), {}, {"dataRoot": str(tree), "playableBusy": {str(mod): "play"}})
            on_test_port = na.blockers(tree, TEST_PORT, _Listing(sessions), {}, {"dataRoot": str(tree)})
            expected = [
                "the chat “Tower Game” is working (for 3 min)",
                f"a {psutil.Process().name().removesuffix('.exe')} turn started by Neyvia is running (process {os.getpid()})",
                "Neyvia is starting the game in TowerGame",
                "the agent in TowerGame has the game switched to b7",
                "hl is running",
                "an older update (release 20261019-200611) is queued to switch the service",
            ]
            for reason in expected:
                require(reason in reasons, contract, f"the wait names, in plain words: {reason!r} (got {reasons})")
            require(not any("older update" in reason for reason in on_test_port), contract,
                    "a test service on another port does not wait for the live service's updater")
            owner.turns = set()
            (mod / "switch-state.json").write_text(json.dumps({"active": None}), encoding="utf-8")
            na.save(na.state_dir(tree) / "job.json", {"stage": "switched", "pid": os.getpid()})
            game.kill()
            game.wait(10)
            clear = na.blockers(tree, na.PORT, _Listing(sessions), {}, {"dataRoot": str(tree), "playableBusy": {}})
    finally:
        if game.poll() is None:
            game.kill()
    require(sorted(clear) == elsewhere, contract, f"once the turns end, the game is switched back and closed, nothing holds the restart: {clear}")
    return {"waitingFor": reasons, "afterwards": clear}


# ---------------------------------------------------------------- update.apply.switch-rollback

class _Process:
    """The running service: its code release, its live interface folder, and restarts (serve)."""

    def __init__(self, tree: Path, first: Path, port: int):
        from . import neyvia_apply as na
        self.na, self.tree, self.port = na, tree, port
        self.backend = SimpleNamespace(root=str(tree), static_root=first / "web-release",
                                       _neyvia_live={"code": first.name, "startedFrom": first.name, "web": first.name, "reloaded": []})
        self.served, self.serve_result, self.reload_reply, self.calls = [], 0, {"reloaded": []}, []

    # the nx_promote half
    RestartNeeded = RuntimeError

    def prepare_restart(self, port, state_dir):
        if getattr(self, "prepare_error", None):
            raise self.RestartNeeded(self.prepare_error)
        return {"confirmed": True}

    def _port_owner(self, port):
        return 4242

    def _command_line(self, pid):
        live = self.backend._neyvia_live
        releases = self.na.releases_dir(self.tree)
        return f'python "{releases / live["startedFrom"] / "backend" / "scripts" / "run_web_backend.py"}" --static-root "{self.backend.static_root}"'

    def serve(self, folder, port, state_dir, report=None, **_):
        self.served.append(Path(folder).name)
        if self.serve_result:
            if report:
                report("failed", {"rollback": getattr(self, "serve_rollback", "restored"), "error": "Candidate failed."})
            return self.serve_result
        manifest = self.na.read_json(Path(folder) / "release.json")
        web = Path(manifest["staticRoot"])
        self.backend.static_root = web
        self.backend._neyvia_live = {"code": Path(folder).name, "startedFrom": Path(folder).name, "web": web.parent.name, "reloaded": []}
        self.na.save(Path(state_dir) / "release.json", manifest)
        if report:
            report("switched", {})
        return 0

    # the HTTP half
    def call(self, command, payload=None, timeout=30):
        payload = payload or {}
        self.calls.append((command, payload.get("op")))
        if command == "neyvia_update_live_command" and payload.get("op") == "reload":
            if self.reload_reply.get("reloaded") is not False:
                self.backend._neyvia_live["code"] = payload["stamp"]
            return {**self.backend._neyvia_live, **self.reload_reply}
        return self.na.live_command(self.backend, payload)


class _FastTime(types.ModuleType):
    """time, with sleeps cut short (the job's waits are about real seconds; the fixture's are not)."""

    def __init__(self):
        super().__init__("time")
        self.__dict__.update({name: getattr(time, name) for name in dir(time) if not name.startswith("__")})
        self.sleep = lambda seconds: time.sleep(min(seconds, 0.05))


def _switch_procedure(base: Path) -> dict:
    from . import neyvia_apply as na
    contract = "update.apply.switch-rollback"
    tree = _tree(base)
    first = _first_release(tree)
    port = TEST_PORT
    process = _Process(tree, first, port)
    checks, waits = [], {"left": 0, "cancel": False}

    def check_ui(source, port_, receipt, build=None, tries=1, service=None):
        checks.append("candidate" if build else "live")
        result = {"ok": True, "errors": []}
        if not build and waits.get("blank"):
            result = {"ok": False, "errors": ["The window rendered no readable text."]}
        na.save(receipt, result)
        return result

    def blockers(source, port_, service, cache, live_state=None, parts=False):
        reasons = []
        if waits["cancel"]:
            (na.state_dir(source, port_) / "apply-cancel").write_text("stop", encoding="utf-8")
            reasons = ["the chat “Tower Game” is working (for 3 min)"]
        elif waits["left"]:
            waits["left"] -= 1
            reasons = ["the chat “Tower Game” is working (for 3 min)"]
        return ([], reasons) if parts else reasons  # a working chat is resumable; within two minutes it is still waited for

    def job():
        return na.read_json(na.state_dir(tree, port) / "apply.json")

    def pointer():
        return na.read_json(na.supervisor_dir(port) / "release.json").get("stamp")

    observed = {}
    with _Env(NX_MAIN_TREE=str(tree)), _Patched(na, Service=lambda port_=None: process, _promote=lambda source: process, _check_ui=check_ui,
                                                 build_interface=_stub_interface, build_service=_stub_service, blockers=blockers, time=_FastTime()):
        require(str(na.supervisor_dir(port)).startswith(str(tree)), contract, "the scratch service's supervisor files stay in the scratch tree")
        na.save(na.supervisor_dir(port) / "release.json", na.read_json(first / "release.json"))
        # 1. An interface-only change: checked against the running service, then served at once. No restart.
        _edit(tree / "web/src/App.jsx", "export const greeting = 'interface one';\n")
        require(na.run(tree, "apply", port, wait_only=True) == 0, contract, f"the interface update applies: {job().get('error')}")
        applied = job()
        new = applied["target"]
        require(Path(process.backend.static_root) == na.releases_dir(tree) / new / "web-release" and process.served == []
                and applied["how"] == ["new interface served"] and checks == ["candidate", "live"] and pointer() == new, contract,
                f"a new interface is checked first, then served by the running service with no restart: {applied['steps']}")
        observed["interface"] = {"seconds": applied["totalSeconds"], "how": applied["how"]}
        # 2. Roll back: the same switch aimed at what was live before.
        require(na.run(tree, "rollback", port) == 0, contract, f"roll back works: {job().get('error')}")
        require(Path(process.backend.static_root) == first / "web-release" and pointer() == FIRST and process.served == []
                and job()["how"] == ["previous interface served"], contract,
                f"roll back serves the previous interface again and points the supervisor back: {job()['how']}")
        observed["rollback"] = job()["how"]
        _edit(tree / "web/src/App.jsx", FILES["web/src/App.jsx"])
        # 3. A service change that cannot reload in place: wait for the safe point, in plain words, then restart.
        _edit(tree / "src/grant_agent/fx_tools.py", "def answer():\n    return 3\n")
        process.reload_reply = {"reloaded": False, "why": "grant_agent.fx_tools keeps objects of class Pool alive between calls"}
        waits["left"] = 2
        require(na.run(tree, "apply", port) == 0, contract, f"the service update applies after the wait: {job().get('error')}")
        restarted = job()
        waiting = [step["message"] for step in restarted["steps"] if step["stage"] == "waiting"]
        require(waiting and "Waiting to restart the service: the chat “Tower Game” is working (for 3 min)" in waiting[0]
                and "Everything keeps working meanwhile." in waiting[0] and restarted.get("restartReason", "").startswith("grant_agent.fx_tools keeps"),
                contract, f"the job says what it waits for and why it restarts: {waiting}")
        require(process.served == [restarted["target"]] and process.backend._neyvia_live["code"] == restarted["target"]
                and restarted["how"] == ["service restarted"] and pointer() == restarted["target"], contract,
                "after the wait the service restarts on the new release")
        observed["restart"] = {"waitingFor": waiting[0], "how": restarted["how"]}
        # 4. A reloadable service change: no restart at all.
        process.reload_reply = {"reloaded": ["grant_agent.fx_tools"]}
        _edit(tree / "src/grant_agent/fx_tools.py", "def answer():\n    return 4\n")
        served = len(process.served)
        require(na.run(tree, "apply", port) == 0 and len(process.served) == served, contract, "a reloadable change applies without a restart")
        require(job()["how"] == ["reloaded fx_tools in place"], contract, f"it says what it reloaded: {job()['how']}")
        # 5. The running app fails its check after a switch: it goes back by itself.
        waits["blank"] = True
        before_web, before_pointer = Path(process.backend.static_root), pointer()
        _edit(tree / "web/src/App.jsx", "export const greeting = 'blank';\n")
        require(na.run(tree, "apply", port) == 1, contract, "a switch whose app check fails is reported as failed")
        failed = job()
        require("switched back" in failed["error"] and Path(process.backend.static_root) == before_web and pointer() == before_pointer,
                contract, f"after a failed check the previous interface is served again: {failed['error']}")
        waits["blank"] = False
        _edit(tree / "web/src/App.jsx", FILES["web/src/App.jsx"])
        # 6. Stop waiting: the person cancels while the job waits for the safe point. Nothing restarts.
        process.reload_reply = {"reloaded": False, "why": "grant_agent.fx_tools keeps objects of class Pool alive between calls"}
        _edit(tree / "src/grant_agent/fx_tools.py", "def answer():\n    return 6\n")
        waits["cancel"] = True
        served = len(process.served)
        require(na.run(tree, "apply", port) == 1 and len(process.served) == served and "Stopped waiting" in job()["error"], contract,
                "Stop waiting ends the job without restarting anything")
        waits["cancel"] = False
        # 7. A restart that does not come up: serve has already gone back; the job says so.
        process.serve_result = 1
        require(na.run(tree, "apply", port) == 1 and "previous service was restored" in job()["error"], contract,
                "a new service that does not start reports the confirmed rollback")
        process.serve_rollback = "unhealthy"
        require(na.run(tree, "apply", port) == 1 and "could not be restored" in job()["error"]
                and "not changed" not in job()["message"], contract, "failed recovery never claims that the old app is running")
        process.serve_result = 0
        served = len(process.served)
        process.prepare_error = "Restart needed. The service launcher could not start."
        require(na.run(tree, "apply", port) == 2 and job().get("result") == "restart_needed"
                and len(process.served) == served, contract, "an unavailable launcher stops Apply before any service swap")
        process.prepare_error = None
        # 8. A failed update leaves the way back that was there before it, to the release that ran before the last switch.
        backend = SimpleNamespace(root=str(tree), static_root=first / "web-release")
        after_failure, path = job(), na.state_dir(tree, port) / "apply.json"
        require(after_failure["undo"]["from"] == pointer() and na.can_roll_back(tree, port, after_failure), contract,
                f"after a failed update the last one that went live can still be undone: {after_failure['undo']}")
        na.save(path, {**after_failure, "undo": {}})
        # Refusals: nothing to roll back when no update went live, cancel only while waiting, live switches only to real releases.
        for payload, command, word in (({}, "neyvia_update_rollback_command", "no finished update"),
                                       ({"cancel": True}, "neyvia_update_apply_command", "Only an update that is waiting")):
            try:
                na.handle_command(backend, command, {**payload, "_backendPort": port})
                raise AssertionError("accepted")
            except ValueError as exc:
                require(word in str(exc), contract, f"{command} {payload} is refused: {exc}")
        empty = na.releases_dir(tree) / "20260101-000999"
        na.save(empty / "release.json", {"stamp": empty.name, "entry": "x", "staticRoot": str(empty / "web-release")})
        outside = na.releases_dir(tree) / "20260101-000998"
        na.save(outside / "release.json", {"stamp": outside.name, "entry": "x", "staticRoot": str(base)})
        for stamp, word in (("../../x", "release stamp"), ("20260101-000997", "does not exist"), (empty.name, "no interface build"),
                            (outside.name, "only use a release folder")):
            try:
                na.live_command(backend, {"op": "web", "stamp": stamp})
                raise AssertionError("accepted")
            except ValueError as exc:
                require(word in str(exc), contract, f"a live switch to {stamp} is refused: {exc}")
    observed["waitOnly"] = _wait_only_procedure(base / "wait-only")
    return observed


def _prune_procedure(base: Path) -> dict:
    """Prune keeps an interface folder a kept release starts from by path, and clears unsealed leftovers (11 Dec)."""
    from . import neyvia_apply as na
    contract = "update.apply.switch-rollback"
    tree = base / "tree"
    releases = na.releases_dir(tree)
    stamps = [f"20260101-00000{n}" for n in range(1, 9)]
    for stamp in stamps[:6]:
        (releases / stamp).mkdir(parents=True)
        own = releases / stamp / "web-release"
        # 000006 starts from 000001's interface by path only, with no parts (a hand-restored or older manifest)
        static = releases / stamps[0] / "web-release" if stamp == stamps[5] else own
        na.save(releases / stamp / "release.json", {"stamp": stamp, "by": "apply", "staticRoot": str(static),
                                                    "entry": str(releases / stamp / "backend/scripts/run_web_backend.py")})
    for stamp in stamps[6:]:
        (releases / stamp / "backend").mkdir(parents=True)  # a build that stopped before release.json was written
    os.utime(releases / stamps[6], (1, 1))  # an old one; 000008 is fresh, so a build may still be writing it
    na.save(na.state_dir(tree, TEST_PORT) / "apply-history.json", {"entries": [{"stamp": stamps[4]}, {"stamp": stamps[5]}]})
    with _Env(NX_MAIN_TREE=str(tree)), _Patched(na, live=lambda source, port=None, service=None: {"code": stamps[5], "web": None}):
        removed = na.prune(tree, set(), limit=4, port=TEST_PORT)
    left = sorted(folder.name for folder in releases.iterdir())
    require(stamps[0] in left, contract, "prune removed an interface folder a kept release starts from by path")
    require(stamps[1] in removed and stamps[1] not in left, contract, "prune kept an old release nothing uses")
    require(stamps[6] in removed, contract, "prune kept an old unsealed leftover with no release.json")
    require(stamps[7] in left, contract, "prune removed a fresh unsealed folder a build may still be writing")
    return {"removed": sorted(removed), "left": left}


def _wait_only_procedure(base: Path) -> dict:
    """The two-hour deadline keeps a candidate without stopping a working chat."""
    from . import neyvia_apply as na
    contract = "update.apply.switch-rollback"
    base.mkdir(parents=True, exist_ok=True)
    tree = _tree(base)
    first = _first_release(tree)
    process = _Process(tree, first, TEST_PORT)
    fake_time = _FastTime()
    ticks = iter(range(0, 100000, 3601))
    fake_time.monotonic = lambda: next(ticks)
    def refused(*args, **kwargs):
        raise AssertionError("wait-only attempted to stop chats or prune releases")
    with _Env(NX_MAIN_TREE=str(tree)), _Patched(na, Service=lambda port=None: process,
            _promote=lambda source: process, build_interface=_stub_interface, build_service=_stub_service,
            blockers=lambda *a, **k: ([], ["active protected chat"]), time=fake_time,
            stop_for_restart=refused, prune=refused):
        pointer = na.supervisor_dir(TEST_PORT) / "release.json"
        na.save(pointer, na.read_json(first / "release.json"))
        _edit(tree / "src/grant_agent/fx_tools.py", "def answer():\n    return 42\n")
        code = na.run(tree, "apply", TEST_PORT, wait_only=True)
        job = na.read_json(na.state_dir(tree, TEST_PORT) / "apply.json")
        require(code == 0 and job.get("result") == "ready" and job.get("readyStamp"), contract,
                "two-hour wait produces a ready candidate")
        require(not process.served and na.read_json(pointer)["stamp"] == FIRST, contract,
                "protected chats leave service and pointer untouched")
        require((na.releases_dir(tree) / job["readyStamp"] / "release.json").is_file(), contract,
                "ready candidate remains recoverable")
        ready = job["readyStamp"]
        with _Patched(na, build_release=refused):
            require(na.run(tree, "apply", TEST_PORT, wait_only=True, candidate=ready) == 0,
                    contract, "prepared candidate is reused without a build")
        resumed = na.read_json(na.state_dir(tree, TEST_PORT) / "apply.json")
        require(resumed.get("readyStamp") == ready and not process.served, contract,
                "selected candidate still waits without interrupting chats")
        return {"readyStamp": ready, "stops": 0, "switches": 0, "selectedWithoutRebuild": True}


# ---------------------------------------------------------------- update.apply.restart-resume

RUN_COLUMNS = ("run_id TEXT, session_key TEXT, app TEXT, fingerprint TEXT, state TEXT, pid INTEGER, owner_token TEXT, "
               "owner_started REAL, started REAL, updated REAL, data TEXT")


def _runs(database: Path, rows) -> None:
    database.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(database) as db:
        db.execute(f"CREATE TABLE IF NOT EXISTS connected_session_runs ({RUN_COLUMNS})")
        for run_id, session, state, pid, started, data in rows:
            db.execute("INSERT INTO connected_session_runs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       (run_id, session, "codex", "fp", state, pid, "tok", started, started, started, json.dumps(data)))


def _set_state(database: Path, session: str, state: str) -> None:
    with sqlite3.connect(database) as db:
        db.execute("UPDATE connected_session_runs SET state=? WHERE session_key=? AND state IN "
                   "('queued','running','waiting_approval','waiting_input')", (state, session))


def _sleeper(*words: str):
    """A real Python process whose command line carries `words` (what supersede_old_switch reads)."""
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    return subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)", *words], stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, **hidden_windows_subprocess_kwargs())


class _Chats:
    """The chat half of the service: stop and send, against the real broker database rows."""

    def __init__(self, database: Path, fail: dict | None = None):
        self.database, self.fail, self.sent, self.stopped = database, dict(fail or {}), [], []

    def call(self, command, payload=None, timeout=30):
        payload = payload or {}
        if command == "connected_sessions_list_command":
            return {"sessions": [{"id": "s1", "title": "## Tower Game"}, {"id": "s2", "title": "Fix the store"}]}
        if command == "connected_session_stop_command":  # like the real API: a stop names the run, not the chat
            with sqlite3.connect(self.database) as db:
                row = db.execute("SELECT session_key FROM connected_session_runs WHERE run_id=?", (payload.get("runId"),)).fetchone()
            if not row:
                raise RuntimeError("connected_session_stop_command: HTTP 404: That run was not found.")
            self.stopped.append(row[0])
            _set_state(self.database, row[0], "stopped")
            return {"stopped": True}
        if command == "connected_session_send_command":
            left = self.fail.get(payload["id"], 0)
            if left:
                self.fail[payload["id"]] = left - 1
                raise RuntimeError("the service is still starting its harnesses")
            self.sent.append(payload)
            return {"runId": f"new-{payload['id']}"}
        raise AssertionError(command)


def _resume_procedure(base: Path) -> dict:
    import psutil
    from . import neyvia_apply as na
    contract = "update.apply.restart-resume"
    observed = {}
    # 1. When to restart: only working chats (and an older queued update) can be stopped and resumed; a game never yields.
    plan = na.restart_plan
    cases = {"nothing": plan([], [], False, 0), "chat, 10 s": plan([], ["chat"], False, 10), "chat, 121 s": plan([], ["chat"], False, 121),
             "chat, asked": plan([], ["chat"], True, 0), "game and chat, asked": plan(["hl is running"], ["chat"], True, 999)}
    require(cases == {"nothing": "restart", "chat, 10 s": "wait", "chat, 121 s": "resume", "chat, asked": "resume",
                      "game and chat, asked": "wait"}, contract, f"restart, wait or resume: {cases}")
    observed["plan"] = cases
    # 2. blockers(parts=True): the chat and the older update are resumable; a switched-in game build is not.
    tree = base / "tree"
    database = tree / ".agent_control" / "connected_chats.sqlite3"
    now = time.time()
    _runs(database, [("r0", "s1", "completed", 31330, now - 900, {}),
                     ("r1", "s1", "running", 31337, now - 185, {"model": "gpt-6.1-sol", "effort": "high", "permissionMode": "full"}),
                     ("r2", "s2", "waiting_input", 31338, now - 60, {}), ("r3", "s3", "completed", 31339, now - 30, {}),
                     ("r4", "s4", "completed", 31340, now - 7200, {"model": "gpt-6.1-sol", "effort": "high", "permissionMode": "full-access"}),
                     ("r5", "s4", "running", 31341, now - 20, {})])
    mod = base / "TowerGame"
    mod.mkdir()
    (mod / "PLAYABLE.json").write_text(json.dumps({"busy": {"file": "switch-state.json", "key": "active"}}), encoding="utf-8")
    (mod / "switch-state.json").write_text(json.dumps({"active": None}), encoding="utf-8")
    sessions = [{"id": "s1", "title": "## Tower Game", "cwd": str(mod)}]
    games = sorted(f"{name.removesuffix('.exe')} is running" for name in
                   na.GAME_PROCESSES & {p.info["name"].lower() for p in psutil.process_iter(["name"]) if p.info.get("name")})
    na.save(na.state_dir(tree) / "job.json", {"stage": "waiting_turns", "pid": os.getpid(), "candidate": {"stamp": "20261019-200611"}})
    with _Patched(na, _promote=lambda source: _Owner({31337})):
        hard, soft = na.blockers(tree, na.PORT, _Listing(sessions), {}, {"dataRoot": str(tree)}, parts=True)
        (mod / "switch-state.json").write_text(json.dumps({"active": "b7"}), encoding="utf-8")
        hard_game, _ = na.blockers(tree, na.PORT, _Listing(sessions), {}, {"dataRoot": str(tree)}, parts=True)
        flat = na.blockers(tree, na.PORT, _Listing(sessions), {}, {"dataRoot": str(tree)})
    require(soft == ["the chat “Tower Game” is working (for 3 min)",
                     "an older update (release 20261019-200611) is queued to switch the service"] and sorted(hard) == games, contract,
            f"a working chat and the older queued update are the resumable part: hard {hard}, resumable {soft}")
    require("the agent in TowerGame has the game switched to b7" in hard_game and len(flat) == len(hard_game) + len(soft), contract,
            f"a game build switched in is always waited for, and the plain list still names everything: {hard_game}")
    observed["resumable"], observed["waitedFor"] = soft, hard_game
    # 3. working_chats: one per chat, its newest active run, with the options it ran with.
    chats = na.working_chats(tree)
    require([(c["sessionId"], c["runId"], c["state"], c["options"]) for c in chats] ==
            [("s1", "r1", "running", {"model": "gpt-6.1-sol", "effort": "high", "permissionMode": "full"}), ("s2", "r2", "waiting_input", {}),
             ("s4", "r5", "running", {"model": "gpt-6.1-sol", "effort": "high", "permissionMode": "full-access"})],
            contract, f"the working chats, with their options (a run started without any takes the chat's earlier ones): {chats}")
    _set_state(database, "s4", "completed")  # the stop and resume below use the first two chats
    chats = chats[:2]
    # 4. supersede_old_switch stops exactly the older updater's switch worker, and only on the live port.
    other, older = _sleeper("unrelated", "switch"), _sleeper("-m", "grant_agent.neyvia_updates", "switch", "--port", "47881")
    try:
        na.save(na.state_dir(tree) / "job.json", {"stage": "waiting_turns", "pid": other.pid, "candidate": {"stamp": "20261019-200611"}})
        require(na.supersede_old_switch(tree, na.PORT, "20261020-090000") is None and other.poll() is None, contract,
                "a process that is not the older updater's switch is left alone")
        na.save(na.state_dir(tree) / "job.json", {"stage": "waiting_turns", "pid": older.pid, "candidate": {"stamp": "20261019-200611"}})
        require(na.supersede_old_switch(tree, TEST_PORT, "20261020-090000") is None and older.poll() is None, contract,
                "a test service never touches the live updater")
        replaced = na.supersede_old_switch(tree, na.PORT, "20261020-090000")
        older.wait(15)
        marked = na.read_json(na.state_dir(tree) / "job.json")
        require(replaced == "20261019-200611" and older.poll() is not None and marked["stage"] == "failed"
                and "Replaced by the newer Apply update (release 20261020-090000)" in marked["error"], contract,
                f"the older queued switch is stopped and its job says why: {marked}")
    finally:
        for process in (other, older):
            if process.poll() is None:
                process.kill()
    # 5. Stop, then resume after the restart: each chat gets one continue message with its own options; a chat the new
    #    service cannot reach is reported, not lost.
    service = _Chats(database, fail={"s1": 1, "s2": 9})
    stopped = na.stop_for_restart(service, chats, tree, wait=5)
    require(service.stopped == ["s1", "s2"] and all(c["stopped"] for c in stopped) and not na.working_chats(tree), contract,
            "every working chat is stopped and its run leaves the active states before the restart")
    with _Patched(na, Service=lambda port_=None: service):
        resumed = na.resume_chats(TEST_PORT, stopped, "20261020-090000", tries=3, pause=0)
    first = service.sent[0] if service.sent else {}
    require([c["resumed"] for c in resumed] == [True, False] and len(service.sent) == 1 and first["id"] == "s1"
            and first["options"] == {"model": "gpt-6.1-sol", "effort": "high", "permissionMode": "full"}
            and first["requestId"] == "apply-resume-r1" and "release 20261020-090000" in first["message"]
            and "Continue exactly where you left off" in first["message"] and "still starting" in resumed[1]["error"], contract,
            f"the stopped chat continues after a retry, with its options; the unreachable one is reported: {resumed}")
    ids, run = [], "design48"
    for _ in range(30):  # thirty updates while the same chat works
        run = na.resume_id(run)
        ids.append(run)
    require(len(set(ids)) == 30 and all(len(i) <= 160 and i.startswith("apply-resume-") for i in ids) and na.resume_id(ids[-2]) == ids[-1], contract,
            "a chat stopped by many updates in a row still gets an id the service accepts, its own for every stop")
    observed["message"] = first.get("message")
    # 6. The whole job: a service change needing a restart while a chat works; asked to restart now, the chat is stopped,
    #    the service restarts, the chat gets its continue message, and the job says so.
    observed["job"] = _resume_job(base / "job")
    return observed


def _resume_job(base: Path, *, resume_fails: bool = False) -> dict:
    from . import neyvia_apply as na
    contract = "update.apply.restart-resume"
    tree = _tree(base)
    first = _first_release(tree)
    database = tree / ".agent_control" / "connected_chats.sqlite3"
    _runs(database, [("r1", "s1", "running", 31337, time.time() - 400, {"model": "gpt-6.1-sol"})])
    process = _Process(tree, first, TEST_PORT)
    chats = _Chats(database, fail={"s1": 100} if resume_fails else None)
    order = []

    class _Both:
        """One service for the job: the release half from _Process, the chat half from _Chats; records the order."""

        def __getattr__(self, name):
            return getattr(process, name)

        def call(self, command, payload=None, timeout=30):
            if command.startswith("connected_session"):
                order.append(command.removesuffix("_command").rsplit("_", 1)[-1])
                return chats.call(command, payload, timeout)
            return process.call(command, payload, timeout)

    both = _Both()
    serve = process.serve

    def serve_recorded(*args, **kwargs):
        order.append("restart")
        return serve(*args, **kwargs)

    process.serve = serve_recorded

    def blockers(source, port_, service, cache, live_state=None, parts=False):
        reasons = ["the chat “Tower Game” is working (for 6 min)"] if na.working_chats(source) else []
        return ([], reasons) if parts else reasons

    def check_ui(source, port_, receipt, build=None, tries=1, service=None):
        na.save(receipt, {"ok": True, "errors": []})
        return {"ok": True, "errors": []}

    with _Env(NX_MAIN_TREE=str(tree)), _Patched(na, Service=lambda port_=None: both, _promote=lambda source: process, _check_ui=check_ui,
                                                 build_interface=_stub_interface, build_service=_stub_service, blockers=blockers, time=_FastTime()):
        na.save(na.supervisor_dir(TEST_PORT) / "release.json", na.read_json(first / "release.json"))
        _edit(tree / "src/grant_agent/fx_tools.py", "def answer():\n    return 9\n")
        process.reload_reply = {"reloaded": False, "why": "grant_agent.fx_tools keeps objects of class Pool alive between calls"}
        code = na.run(tree, "apply", TEST_PORT, resume_now=True)
        job = na.read_json(na.state_dir(tree, TEST_PORT) / "apply.json")
        saved = na.read_json(na.state_dir(tree, TEST_PORT) / "resume.json")
    # "checkpoint" is the read-only preflight probe; a refused probe no longer holds the restart forever (4 Dec).
    steps = [step for step in order if step not in {"list", "checkpoint"}]
    if resume_fails:
        require(code == 1 and job["stage"] == "done" and job["result"] == "applied"
                and job["resume"]["state"] == "failed" and not chats.sent, contract,
                "the service switch succeeds while the separate chat-resume failure stays visible")
        require(steps[:2] == ["stop", "restart"] and all(step == "send" for step in steps[2:]), contract,
                "the chat stops before the restart and only continuation attempts follow")
        history = na.read_json(na.state_dir(tree, TEST_PORT) / "apply-history.json")
        require(history["entries"][-1]["stamp"] == job["target"], contract,
                "a successful switch remains in history even if the provider cannot resume")
        return {"order": steps, "how": job["how"]}
    require(code == 0, contract, f"the update applies: {job.get('error')}")
    require(steps == ["stop", "restart", "send"], contract, f"stop the chat, restart, then resume it, in that order: {order}")
    require(job["how"][:1] == ["service restarted"] and any(line.startswith("resumed 1 chat(s): “Tower Game”") for line in job["how"])
            and job["resume"]["state"] == "resumed" and (saved.get("chats") or [{}])[0].get("resumed") is True
            and any("Stopping 1 working chat(s) for the restart: “Tower Game”" in step["message"] for step in job["steps"]), contract,
            f"the job names the stopped chat and says it continued: {job['how']}")
    require(chats.sent and chats.sent[0]["options"] == {"model": "gpt-6.1-sol"} and job["target"] in chats.sent[0]["message"], contract,
            "the continue message names the release the service restarted on and keeps the chat's model")
    return {"order": steps, "how": job["how"]}


# ---------------------------------------------------------------- update.apply.blank-guard

GOOD = ("<div id=\"root\"><div class=\"nx-root\"><nav><button>Settings</button></nav><main>Chats and agents</main></div></div>"
        "<script>document.querySelector('button').onclick = () => { document.querySelector('main').innerHTML = "
        "'<h2>Neyvia updates</h2><p>Put this PC changes into the running app.</p>'; };</script>")
THROWS = GOOD + "<script>throw new Error('the chat list failed to load');</script>"
EMPTY = "<div id=\"root\"><div class=\"nx-root\"><div></div></div></div>"


def _fixture_service():
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import threading
    from .proof_ports import proof_port  # the gate admits only its assigned fixture ports

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            body = b"{}" if self.path == "/api/auth/local-session" else json.dumps({"ok": True, "data": {"state": {"firstRun": False}}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    server = ThreadingHTTPServer(("127.0.0.1", proof_port(48469)), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _browser_env() -> dict:
    """The gate gives its worker a home of its own. The page check starts an installed browser, and that browser refuses to
    start (it asks for a profile folder) when its user folders point at an empty home, so it gets the real user folders back.
    It still writes its profile under the redirected temp folder."""
    env = dict(os.environ)
    home = env.get("NEYVIA_GATE_RESOURCE_HOME")
    if home and Path(home, "AppData", "Local").is_dir():
        env.update(USERPROFILE=home, HOME=home, APPDATA=str(Path(home, "AppData", "Roaming")), LOCALAPPDATA=str(Path(home, "AppData", "Local")))
    return env


def _blank_procedure(base: Path) -> dict:
    from . import neyvia_apply as na
    contract = "update.apply.blank-guard"
    source = Path(na.__file__).resolve().parents[2]
    require((source / "scripts" / "check_live_ui.mjs").is_file(), contract, "the app check ships with the tree")
    server = _fixture_service()
    port = server.server_address[1]
    results = {}
    try:
        for name, page in (("good", GOOD), ("throws", THROWS), ("empty", EMPTY)):
            build = base / name
            build.mkdir(parents=True)
            (build / "index.html").write_text(page, encoding="utf-8")
            receipt = base / f"{name}.json"
            from .subprocess_utils import hidden_windows_subprocess_kwargs
            done = subprocess.run([shutil.which("node") or "node", str(source / "scripts" / "check_live_ui.mjs"), str(port), "--build", str(build),
                                   "--out", str(receipt), "--timeout", "8000"], cwd=str(source), capture_output=True, text=True, env=_browser_env(),
                                  encoding="utf-8", errors="replace", timeout=120, **hidden_windows_subprocess_kwargs())
            results[name] = na.read_json(receipt)
            require(results[name], contract, f"the page check answers: {(done.stderr or done.stdout)[-400:]}")
    finally:
        server.shutdown()
        server.server_close()
    require(results["good"].get("ok") is True and results["good"].get("blank") is False, contract,
            f"a page that renders its shell and opens Settings passes: {results['good']}")
    require(results["throws"].get("ok") is False and any("the chat list failed to load" in e for e in results["throws"].get("errors") or []),
            contract, f"a page that throws while it starts fails the check: {results['throws']}")
    require(results["empty"].get("ok") is False and results["empty"].get("blank") is True, contract,
            f"a window without readable text fails the check: {results['empty']}")
    return {name: {"ok": value.get("ok"), "errors": value.get("errors"), "ms": value.get("ms")} for name, value in results.items()}


# ---------------------------------------------------------------- update.mod.tools

WORKER = ("import json, os, sys, time\n"
          "path, action = sys.argv[1], sys.argv[2]\n"
          "time.sleep(0.8)\n"  # a real separate process whose first write comes a moment after the start returned
          "job = {'action': action, 'stage': 'done', 'result': 'applied', 'pid': os.getpid(), 'startedAt': time.time(),\n"
          "       'message': 'Applied', 'steps': [{'stage': 'done', 'message': 'Applied', 'atMs': 800}],\n"
          "       'before': {'pointer': '20260101-000000'}}\n"
          "open(path + '.tmp', 'w', encoding='utf-8').write(json.dumps(job))\n"
          "os.replace(path + '.tmp', path)\n")


def _mod_tools_procedure(base: Path) -> dict:
    """The same job as tools for Claude Code chats and Neyvia agents: registered with their mutability in the shared
    registry and both Claude plugin allow-lists; update.status answers what is not live yet and the job; apply and
    rollback answer with the job the worker wrote; CL admits them only through neyvia.cl with an observer G line,
    and the CL effect owner passes a start only when the job file shows the new job of the asked action."""
    from . import neyvia_apply as na
    from .cl import frontier_effects, update_effects
    from .neyvia_cl import mutation_recovery
    from .neyvia_workspace_tools import tool_specs
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    contract = "update.mod.tools"
    repo = Path(__file__).resolve().parents[2]
    specs = {row["name"]: row["mutability_class"] for row in tool_specs(lambda **row: row) if row["name"].startswith("neyvia.update.")}
    require(specs == {"neyvia.update.status": "read", "neyvia.update.apply": "external_action", "neyvia.update.rollback": "external_action"},
            contract, f"the shared registry holds the three update tools with their mutability: {specs}")
    allowed = set(json.loads((repo / "plugins/neyvia/parity.json").read_text(encoding="utf-8")).get("tools") or [])
    mcp = (repo / "plugins/neyvia/mcp/neyvia_mcp.py").read_text(encoding="utf-8")
    ported = mcp[mcp.index("# BEGIN GENERATED PORTED"):mcp.index("# END GENERATED PORTED")]
    require(set(specs) <= allowed and all(f'"{name[7:]}"' in ported for name in specs), contract,
            "the Claude Code plugin's policy and its MCP route list both carry the update tools")
    tree = _tree(base)
    first = _first_release(tree)
    process = _Process(tree, first, TEST_PORT)
    tools = SimpleNamespace(backend=process.backend)
    started = []

    def start(source, action, port=na.PORT, resume_chats=False):
        child = subprocess.Popen([sys.executable, "-c", WORKER, str(na.state_dir(source, port) / "apply.json"), action],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **hidden_windows_subprocess_kwargs())
        started.append(child)
        return child.pid

    protocol = SimpleNamespace(gateway=SimpleNamespace(root=str(tree)), scope=None)
    observed = {}
    with _Env(NX_MAIN_TREE=str(tree)), _Patched(na, start_detached=start, _own_port=lambda: TEST_PORT), \
            _Patched(update_effects, SETTLE_SECONDS=3.0):
        na.state_dir(tree, TEST_PORT).mkdir(parents=True, exist_ok=True)
        _edit(tree / "web/src/App.jsx", "export const greeting = 'from a chat';\n")
        deadline = time.monotonic() + 60
        status = na.tool_call(tools, "update.status", {})
        while status["notLiveYet"].get("comparing") and time.monotonic() < deadline:
            time.sleep(0.25)
            status = na.tool_call(tools, "update.status", {})
        interface = status["notLiveYet"].get("interface") or {}
        require(interface.get("files") == ["web/src/App.jsx"] and status["next"] == "update.apply" and status["running"]["code"] == FIRST,
                contract, f"update.status names the changed interface file, the running release and the next step: {status}")
        observed["status"] = {"notLiveYet": status["notLiveYet"], "next": status["next"]}
        require(frontier_effects.supported("neyvia.update.apply") and frontier_effects.supported("neyvia.update.rollback")
                and frontier_effects.readonly("neyvia.update.status", {}) is True, contract, "CL owns the update writers and reads status freely")
        refused = mutation_recovery("neyvia.update.apply", {}, None)
        require(refused["status"] == "cl_goal_required" and refused["recovery"]["arguments"]["lines"]
                == 'G: update.status().job.action == "apply"\ndo update.apply()\ndone()', contract,
                f"a direct apply is refused with the exact neyvia.cl call to make: {refused}")
        for name, action in (("update.apply", "apply"), ("update.rollback", "rollback")):
            before = update_effects.snapshot_for(protocol, "neyvia." + name, {})
            reply = na.tool_call(tools, name, {})
            job = na.tool_call(tools, "update.status", {})["job"]
            require(reply["started"] and reply["job"]["action"] == action and reply["job"]["startedAt"] == job["startedAt"]
                    and reply["follow"] == "update.status", contract, f"{name} answers with the job update.status now shows: {reply} / {job}")
            check = update_effects.checks_for(protocol, "neyvia." + name, {})[0]
            require(check["observerTool"] == "neyvia.update.status" and check["check"]({}, reply, before), contract,
                    f"the CL effect check passes {name} on the job file it started")
            require(not check["check"]({}, reply, update_effects.snapshot_for(protocol, "neyvia." + name, {})), contract,
                    f"the CL effect check refuses {name} when the job file shows no new job")
            observed[action] = {"job": reply["job"]["action"], "stage": job["stage"]}
        try:
            na.tool_call(tools, "update.apply", {"restartNow": True, "stopWaiting": True})
            both = None
        except ValueError as exc:
            both = str(exc)
        require(both == "Choose restartNow or stopWaiting, not both.", contract, "restartNow and stopWaiting together are refused")
        try:
            na.tool_call(tools, "update.apply", {"stopWaiting": True})
            idle = None
        except ValueError as exc:
            idle = str(exc)
        require(idle and "waiting" in idle, contract, f"stopWaiting with no waiting update is refused in plain words: {idle}")
        # A job waiting for its restart (this process stands in for its worker): stopWaiting is recorded at once and
        # update.status says so until the worker takes it between its waiting rounds.
        job_path = na.state_dir(tree, TEST_PORT) / "apply.json"
        na.save(job_path, na.read_json(job_path) | {"action": "apply", "stage": "waiting", "pid": os.getpid(), "waitingFor": ["hl is running"]})
        before = update_effects.snapshot_for(protocol, "neyvia.update.apply", {"stopWaiting": True})
        reply = na.tool_call(tools, "update.apply", {"stopWaiting": True})
        job = na.tool_call(tools, "update.status", {})["job"]
        check = update_effects.checks_for(protocol, "neyvia.update.apply", {"stopWaiting": True})[0]
        require(reply.get("cancelling") and job["stopRequested"] is True and job["restartNowRequested"] is False
                and check["check"]({"stopWaiting": True}, reply, before), contract,
                f"stopWaiting on a waiting job is recorded, shown by update.status and passes its CL effect check: {reply} / {job}")
        stop_lines = mutation_recovery("neyvia.update.apply", {"stopWaiting": True}, None)["recovery"]["arguments"]["lines"]
        require(stop_lines.startswith('G: update.status().job.stage != "waiting" or update.status().job.stopRequested == true'),
                contract, f"the stopWaiting G line accepts the recorded request: {stop_lines}")
        na.save(job_path, na.read_json(job_path) | {"stage": "failed"})
        (na.state_dir(tree, TEST_PORT) / "apply-cancel").unlink(missing_ok=True)
        observed["stopWaiting"] = {"cancelling": reply.get("cancelling"), "stopRequested": job["stopRequested"]}
    for child in started:
        child.wait(timeout=30)
    return observed


# ---------------------------------------------------------------- update.ship.*

LONG = "".join(f"def step_{n}():\n    return {n}\n\n\n" for n in range(1, 13))
SHIP_FILES = {
    "src/grant_agent/fx_long.py": LONG,
    "src/grant_agent/fx_old.py": "def old():\n    return 'old'\n",
    # A module that stands for another one: what it offers shows only when it runs.
    "src/grant_agent/fx_alias.py": "import sys\n\nfrom . import fx_long\n\nsys.modules[__name__] = fx_long\n",
    "plugins/neyvia/skills/neyvia-old/SKILL.md": "a page a script made\n",
    "vite.config.mjs": "export default {};\n",
    "scripts/release-contracts.mjs": "export const contracts = 1;\n",
    # The bundler of this tiny product: the page is the greeting, so a build without the change shows.
    "scripts/build_interface.mjs": "import fs from 'node:fs';\nconst out = process.argv[2];\nfs.mkdirSync(out, {recursive: true});\n"
                                   "const app = fs.readFileSync('web/src/App.jsx', 'utf8').trim();\n"
                                   "fs.writeFileSync(out + '/index.html', '<div id=\"root\">' + app + '</div>\\n');\n"
                                   "fs.writeFileSync(out + '/desktop-entry.json', JSON.stringify({js: 'assets/a.js', builtAt: app}));\n",
}


def _ship_fixture(base: Path) -> tuple[Path, Path]:
    """(the checkout, its first release). The running release has another chat's line in fx_long.py that the checkout lacks,
    and the checkout has unfinished work that nobody asked to ship."""
    from . import neyvia_apply as na
    tree = _tree(base)
    for name, text in SHIP_FILES.items():
        (tree / name).parent.mkdir(parents=True, exist_ok=True)
        (tree / name).write_text(text, encoding="utf-8", newline="\n")
    for setting in (("user.email", "proof@localhost"), ("user.name", "proof"), ("core.autocrlf", "false"), ("commit.gpgsign", "false")):
        _git(tree, "config", *setting)
    (tree / ".gitignore").write_text(".agent_control/\n", encoding="utf-8")
    _git(tree, "add", "-A")
    _git(tree, "commit", "-qm", "First")
    first = _first_release(tree)
    backend = first / "backend"
    for name in ("vite.config.mjs", "package.json", "scripts/release-contracts.mjs", "scripts/build_interface.mjs", "plugins/neyvia/skills/neyvia-old/SKILL.md"):
        (backend / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(tree / name, backend / name)
    live = backend / "src/grant_agent/fx_long.py"
    live.write_bytes(live.read_bytes().replace(b"return 2\n", b"return 'shipped by another chat'\n").replace(b"\n", b"\r\n"))
    manifest = na.read_json(first / "release.json") | {"by": "ship", "parts": {"service": FIRST, "interface": FIRST}}
    manifest["payloadHashes"] = na._payload_hashes(manifest)
    manifest["sourceHashes"]["src/grant_agent/fx_long.py"] = _sha(live)
    manifest["carried"] = {"src/grant_agent/fx_long.py": {"sha": _sha(live), "blob": None, "title": "another chat's branch", "tree": "elsewhere"}}
    na.save(first / "release.json", manifest)
    _edit(tree / "src/grant_agent/fx_tools.py", "def answer():\n    return 'half done'\n")
    return tree, first


def _git(tree: Path, *args: str) -> str:
    from .subprocess_utils import hidden_windows_subprocess_kwargs
    done = subprocess.run(["git", "-C", str(tree), *args], capture_output=True, text=True, encoding="utf-8", **hidden_windows_subprocess_kwargs())
    if done.returncode:
        raise RuntimeError(f"git {args[0]}: {done.stderr.strip()}")
    return done.stdout.strip()


def _branch(tree: Path, name: str, changes: dict) -> None:
    """A commit on its own branch in a second worktree, so the checkout and its unfinished edits stay as they are."""
    there = tree.parent / name
    _git(tree, "worktree", "add", "-q", "-b", name, str(there), "HEAD")
    for path, text in changes.items():
        if text is None:
            (there / path).unlink()
        else:
            (there / path).parent.mkdir(parents=True, exist_ok=True)
            (there / path).write_bytes(text.encode("utf-8"))
    _git(there, "add", "-A")
    _git(there, "commit", "-qm", f"Change {name}")


def _shipping(na, process, check_ui=None):
    """Everything real except the processes: compile-and-import proof, generators, contract runs and the app check."""
    from . import apply_change
    return (_Patched(na, Service=lambda port_=None: process, _promote=lambda source: process, blockers=lambda *a, parts=False, **k: ([], []) if parts else [],
                     _check_ui=check_ui or (lambda *a, **k: {"ok": True, "errors": []}), prove_frozen=lambda *a, **k: None, time=_FastTime()),
            _Patched(apply_change, _make_generated=lambda *a: None, check=lambda *a: {"areas": [], "line": "No service contracts to run."}))


def _ship_procedure(base: Path) -> dict:
    """One branch goes live over the running release, and nothing else does."""
    from . import apply_change, neyvia_apply as na
    contract = "update.ship.one-change"
    tree, first = _ship_fixture(base)
    _branch(tree, "mine", {
        "src/grant_agent/fx_long.py": LONG.replace("return 11\n", "return 'mine'\n"),
        "src/grant_agent/fx_new.py": "from .fx_alias import step_1\r\n\r\n\r\ndef new():\r\n    return step_1()\r\n",
        "src/grant_agent/fx_old.py": None,
        "plugins/neyvia/skills/neyvia-old/SKILL.md": None,
        "plugins/neyvia/skills/neyvia-new/SKILL.md": "the page that replaces it\n",
        "web/src/App.jsx": "export const greeting = 'shipped';\n",
        "docs/note.txt": "for people\n"})
    process = _Process(tree, first, TEST_PORT)
    process.reload_reply = {"reloaded": False, "why": "a file went away"}
    looks = []

    def check_ui(source, port_, receipt, build=None, tries=1, service=None):
        looks.append("candidate" if build else "live")
        return {"ok": not (process.served and len(process.served) == fail_after[0]), "errors": ["The window rendered no readable text."]}

    fail_after = [None]
    job = lambda: na.read_json(na.state_dir(tree, TEST_PORT) / "apply.json")  # noqa: E731
    a, b = _shipping(na, process, check_ui)
    before = {path.relative_to(first).as_posix(): _sha(path) for path in first.rglob("*") if path.is_file()}
    with _Env(NX_MAIN_TREE=str(tree), NEYVIA_APPLY_PREVIEW_PORT="48298"), a, b:
        na.save(na.supervisor_dir(TEST_PORT) / "release.json", na.read_json(first / "release.json"))
        change = apply_change.freeze(tree, branch="mine", home=tree)
        _edit(tree.parent / "mine/src/grant_agent/fx_new.py", "def new():\n    return 'typed after the update started'\n")
        require(na.run(tree, "apply", TEST_PORT, change=change) == 0, contract, f"the change ships: {job().get('error')}")
        stamp = job()["target"]
        new = na.releases_dir(tree) / stamp
        backend, manifest = new / "backend", na.read_json(new / "release.json")
        read = lambda name: (backend / name).read_bytes()  # noqa: E731
        merged = read("src/grant_agent/fx_long.py")
        require(b"'shipped by another chat'" in merged and b"'mine'" in merged and b"\n" not in merged.replace(b"\r\n", b""), contract,
                "both changes to one file are in it, with the running copy's line endings")
        require(read("src/grant_agent/fx_new.py") == b"from .fx_alias import step_1\r\n\r\n\r\ndef new():\r\n    return step_1()\r\n", contract,
                "a new file goes in byte for byte, as it was when the update started")
        require([path.parent.name for path in sorted((backend / "plugins/neyvia/skills").glob("*/SKILL.md"))] == ["neyvia-new"], contract,
                "a made page the change dropped is gone and the one it has instead is there")
        require(not (backend / "src/grant_agent/fx_old.py").exists() and not list((backend / "src/grant_agent/__pycache__").glob("fx_old.*")),
                contract, "a deleted file and its compiled copy are gone")
        require(read("src/grant_agent/fx_tools.py") == FILES["src/grant_agent/fx_tools.py"].encode().replace(b"\n", os.linesep.encode()), contract,
                "another chat's unfinished edit in the checkout is not shipped")
        require("shipped" in (new / "web-release/index.html").read_text(encoding="utf-8") and (new / "screen-source/web/src/App.jsx").is_file(), contract,
                "the screens are bundled with the change and the release keeps their sources")
        now = na._payload_hashes(manifest)
        require(now == manifest["payloadHashes"] and all(manifest["payloadHashes"]["backend"].get(name, digest) == digest
                for name, digest in manifest["sourceHashes"].items() if name.startswith("src/")), contract, "the recorded hashes are those of the files in the release")
        require(set(manifest["carried"]) == {"src/grant_agent/fx_long.py", "src/grant_agent/fx_new.py", "src/grant_agent/fx_old.py", "web/src/App.jsx"},
                contract, f"the release lists what the checkout does not have: {sorted(manifest['carried'])}")
        require(before == {path.relative_to(first).as_posix(): _sha(path) for path in first.rglob("*") if path.is_file()}, contract, "the release it was laid over is untouched")
        require(process.served == [stamp] and Path(process.backend.static_root) == new / "web-release", contract, f"it runs: {process.served}")
        plan_words = job()["plan"]
        # The same branch a second time, after another commit in it: what already runs is not a collision with itself.
        there = tree.parent / "mine"
        (there / "src/grant_agent/fx_long.py").write_bytes(LONG.replace("return 11\n", "return 'mine again'\n").encode())
        _git(there, "rm", "-qf", "src/grant_agent/fx_new.py")
        _git(there, "checkout", "-q", "mine~1", "--", "web/src/App.jsx")
        _git(there, "commit", "-qam", "Again")
        # The new service starts but its window stays blank: back to what ran before, by itself.
        fail_after[0] = 2
        require(na.run(tree, "apply", TEST_PORT, change=apply_change.freeze(tree, branch="mine", home=tree)) == 1, contract, "a blank window fails the update")
        failed = job()
        require(process.served[-1] == stamp and len(process.served) == 3 and Path(process.backend.static_root) == new / "web-release", contract,
                f"the app went back to the release that ran before: {process.served}, {failed['error']}")
        fail_after[0] = None
        require(na.run(tree, "apply", TEST_PORT, change=apply_change.freeze(tree, branch="mine", home=tree)) == 0, contract, f"the second ship applies: {job().get('error')}")
        second = na.releases_dir(tree) / job()["target"] / "backend/src/grant_agent/fx_long.py"
        require(b"'mine again'" in second.read_bytes() and b"'shipped by another chat'" in second.read_bytes(), contract, "the second version replaced the first and kept the rest")
        require(not second.with_name("fx_new.py").exists() and "shipped" not in (Path(process.backend.static_root) / "index.html").read_text(encoding="utf-8"),
                contract, "a file the branch dropped again, and one it put back, are back as they were")
        require(na.run(tree, "apply", TEST_PORT, change=apply_change.freeze(tree, branch="mine", home=tree)) == 0 and job()["result"] == "nothing", contract,
                "shipping what already runs does nothing")
        _branch(tree, "took", {"src/grant_agent/fx_long.py": merged.decode("utf-8")})  # git keeps this one with Windows line endings
        require(na.run(tree, "apply", TEST_PORT, change=apply_change.freeze(tree, branch="took", home=tree)) == 0 and job()["result"] == "nothing", contract,
                f"a branch that took the first release's version over leaves the newer one running: {job().get('error')}")
    return {"plan": plan_words, "served": process.served, "wentBack": failed["error"][:200], "appChecks": looks}


def _ship_checks(contract: str, base: Path) -> dict:
    """What the contracts of the changed files may decide: only a check that answers on both sides, and no one check for all the time."""
    from types import SimpleNamespace
    from . import apply_change
    late, wrong, fine = {"ok": False, "error": "ran out of time after 60 s"}, {"ok": False, "error": "wrong count"}, {"ok": True}
    answers = {("new", "fine"): fine, ("new", "slow"): late, ("new", "known"): wrong, ("old", "known"): wrong, ("new", "unsure"): wrong, ("old", "unsure"): late,
               ("new", "broken"): wrong, ("old", "broken"): fine}
    asked, areas = [], ["slow", "known", "unsure", "fine"]

    def ask(backend, worker, *args, data="", timeout=0):
        if worker is apply_change.CHECK_WORKER:
            return list(areas)
        asked.append((backend.name, args[0], float(args[1])))
        return answers[(backend.name, args[0])]

    plan = {"rows": [{"name": "src/a.py", "how": "yours", "data": b""}], "running": SimpleNamespace(backend=base / "old"), "stamp": "running"}
    with _Patched(apply_change, _ask=ask):
        run = lambda: apply_change.check(plan, base / "new", lambda *a: None, 10, base / "areas.json")  # noqa: E731
        result = run()
        require(result["passed"] == ["fine"] and result["alreadyFailing"] == ["known"] and result["notRun"] == ["slow", "unsure"], contract,
                f"no answer is neither a pass nor a failure of the running app: {result}")
        require(max(limit for side, _, limit in asked if side == "new") <= 151, contract, f"no area may use more than its share of the ten minutes: {asked}")
        asked.clear()
        run()
        require(asked[-1][1] == "known" and ("old", "known") not in {row[:2] for row in asked}, contract, f"a known failure runs last and is not asked again of the running app: {asked}")
        areas[:] = ["broken"]
        try:
            run()
        except RuntimeError as exc:
            said = str(exc)
        else:
            said = ""
        require("breaks broken, which passes on the running app: wrong count" in said, contract, f"a check the change breaks stops it: {said}")
    return {"line": result["line"], "stops": said}


def _ship_refuses_procedure(base: Path) -> dict:
    """What cannot be laid over the running app stops before anything is built, with both sides named."""
    from . import apply_change, neyvia_apply as na
    contract = "update.ship.refuses"
    tree, first = _ship_fixture(base)
    _branch(tree, "collides", {"src/grant_agent/fx_long.py": LONG.replace("return 2\n", "return 'mine too'\n")})
    _branch(tree, "half", {"web/src/App.jsx": "import { aside } from './Aside.jsx';\nexport const greeting = aside;\n",
                           "src/grant_agent/fx_same.py": "from .fx_tools import question\n\n\ndef same():\n    return question()\n"})
    _branch(tree, "broken", {"src/grant_agent/fx_same.py": "def same(:\n"})
    # The running screens were built in another chat's folder that is gone since: the release has only their hashes.
    other = {"web/src/App.jsx": "import { aside } from './Theirs.jsx';\nexport const greeting = aside;\n", "web/src/Theirs.jsx": "export const aside = 'theirs';\n"}
    _branch(tree, "theirs", other)
    _git(tree, "worktree", "remove", "--force", str(tree.parent / "theirs"))
    _branch(tree, "screens", {"web/src/Mine.jsx": "export const mine = 1;\n"})
    process = _Process(tree, first, TEST_PORT)
    said = {}
    a, b = _shipping(na, process)
    with _Env(NX_MAIN_TREE=str(tree)), a, b:
        na.save(na.supervisor_dir(TEST_PORT) / "release.json", na.read_json(first / "release.json"))
        for name in ("collides", "half", "broken"):
            require(na.run(tree, "apply", TEST_PORT, change=apply_change.freeze(tree, branch=name, home=tree)) == 1, contract, f"{name} is refused")
            said[name] = na.read_json(na.state_dir(tree, TEST_PORT) / "apply.json")["error"]
        manifest = na.read_json(first / "release.json")
        manifest["sourceHashes"] |= {name: na._sha(text.encode("utf-8")) for name, text in other.items()}
        na.save(first / "release.json", manifest)
        state = {"code": FIRST, "web": FIRST}
        screens = apply_change.freeze(tree, branch="screens", home=tree)
        plan = apply_change.plan(tree, screens, state)
        have = plan["running"].screens()
        require(not plan["blocked"] and {name: have[name].read_bytes().decode("utf-8") for name in other} == other, contract,
                f"the running screens' own sources are found in the commits: {plan['blocked']}")
        manifest["sourceHashes"]["web/src/Theirs.jsx"] = na._sha(b"never committed")
        na.save(first / "release.json", manifest)
        said["lost"] = "\n".join(apply_change.plan(tree, screens, state)["blocked"])
    for name, words in {"lost": ("web/src/Theirs.jsx", "nowhere on this PC"), "collides": ("src/grant_agent/fx_long.py", "another chat's branch", "line 6: return 'shipped by another chat'", "Change collides", "line 6: return 'mine too'"),
                        "half": ("web/src/Aside.jsx: web/src/App.jsx imports it", "fx_same.py uses question from src/grant_agent/fx_tools.py"),
                        "broken": ("fx_same.py does not parse",)}.items():
        require(all(word in said[name] for word in words), contract, f"{name} says {words}: {said[name]}")
    require([folder.name for folder in na.releases_dir(tree).iterdir()] == [FIRST] and not process.served, contract, "no release was made and nothing switched")
    return said | {"checks": _ship_checks(contract, base)}


def _keeps_running_code_procedure(base: Path) -> dict:
    """A normal Apply does not take shipped code out of the app."""
    from . import neyvia_apply as na
    contract = "update.apply.keeps-running-code"
    tree, first = _ship_fixture(base)
    process = _Process(tree, first, TEST_PORT)
    job = lambda: na.read_json(na.state_dir(tree, TEST_PORT) / "apply.json")  # noqa: E731
    a, b = _shipping(na, process)
    with _Env(NX_MAIN_TREE=str(tree)), a, b, _Patched(na, build_interface=_stub_interface, build_service=_stub_service):
        na.save(na.supervisor_dir(TEST_PORT) / "release.json", na.read_json(first / "release.json"))
        require(na.run(tree, "apply", TEST_PORT) == 1, contract, "the folder lacks running code, so a normal Apply stops")
        stopped = job()["error"]
        require("src/grant_agent/fx_long.py" in stopped and "return 'shipped by another chat'" in stopped and "another chat's branch" in stopped
                and "fx_tools" not in stopped and "--branch" in stopped, contract, f"it names the file, the line, where it came from and what to do: {stopped}")
        require([folder.name for folder in na.releases_dir(tree).iterdir()] == [FIRST] and not process.calls.count(("neyvia_update_live_command", "reload")), contract, "nothing was built or switched")
        # Once the checkout has that change, with more work around it, Apply goes on.
        _edit(tree / "src/grant_agent/fx_long.py", LONG.replace("return 2\n", "return 'shipped by another chat'\n").replace("return 11\n", "return 'newer'\n"))
        process.reload_reply = {"reloaded": ["grant_agent.fx_long"]}
        require(na.run(tree, "apply", TEST_PORT) == 0, contract, f"with the running change in the folder Apply works: {job().get('error')}")
    return {"stopped": stopped, "afterMerge": job()["how"]}


def self_check(scratch=None) -> dict:
    from .contract_gate import wants
    base = Path(scratch or tempfile.mkdtemp(prefix="proofs-apply-update-")).resolve() / "apply-update"
    base.mkdir(parents=True, exist_ok=True)
    cases = []
    for ident, procedure, sub in (("update.apply.sort", _sort_procedure, "a"), ("update.apply.reload", _reload_procedure, "b"),
                                   ("update.apply.safe-point", _safe_point_procedure, "c"),
                                   ("update.apply.switch-rollback", _switch_procedure, "d"),
                                   ("update.apply.blank-guard", _blank_procedure, "e"),
                                   ("update.apply.restart-resume", _resume_procedure, "f"),
                                   ("update.mod.tools", _mod_tools_procedure, "g"),
                                   ("update.runtime.assets", runtime_assets_procedure, "h"),
                                   ("update.apply.switch-rollback", _prune_procedure, "i"),
                                   ("update.ship.one-change", _ship_procedure, "j"),
                                   ("update.ship.refuses", _ship_refuses_procedure, "k"),
                                   ("update.apply.keeps-running-code", _keeps_running_code_procedure, "l")):
        if wants(ident):
            folder = base / sub
            shutil.rmtree(folder, ignore_errors=True)
            folder.mkdir(parents=True)
            try:
                cases.append({"id": ident, "contracts": [ident], "ok": True, "observed": procedure(folder)})
            except Exception as error:  # noqa: BLE001 - a program that is not here holds up its own check only
                from .self_check import could_not_run
                if not could_not_run(str(error)):
                    raise
                cases.append({"id": ident, "contracts": [ident], "ok": False, "error": str(error)[:600]})
    return {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
            "contracts": sorted({c for case in cases if case["ok"] for c in case["contracts"]}),
            "boundary": "scratch tree, releases and a stand-in service process (chat stop and send against a real broker database); real git listing, hard links, bytecode, child-process "
                        "module reloads, broker database, busy file, a real hl.exe process and headless Chromium against a loopback "
                        "fixture; no live service restart, chat, game or model"}


if __name__ == "__main__":
    print(json.dumps(self_check(sys.argv[1] if len(sys.argv) > 1 else None), indent=1, default=str))
