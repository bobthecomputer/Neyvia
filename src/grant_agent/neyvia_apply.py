"""Apply update: the editable tree's changes reach the running Neyvia as fast as is safe.

One path behind the command line (scripts/apply_update.py) and the Settings button:
1. Compare the tree with what is live and sort each change: interface, service, checks only, or tools
   (scripts run from the tree itself, so they are always live).
2. Build a release holding only what changed. The interface is bundled by rolldown-vite in seconds; an
   unchanged part is not rebuilt: the release names the live part's folder instead.
3. Check it before anyone sees it: the new interface boots against the running service, the new service
   code imports and is compiled ahead.
4. Switch the fastest safe way. A new interface is served at once (no restart). Changed service modules
   that are safe to reload are reloaded in the running service. Anything else restarts the service at a
   safe point: no chat turn running, no game switch in progress, no game running. The job says in plain
   words what it waits for.
5. Check the running app (never a blank window) and roll back by itself when that check fails.
Roll back is the same switch aimed at the release that was live before.
"""
from __future__ import annotations

import ast
import hashlib
import http.client
import http.cookiejar
import importlib
import json
import os
from contextlib import contextmanager
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
import urllib.request

from .state_recovery import database_address
from .subprocess_utils import hidden_windows_subprocess_kwargs, powershell_quoted as quote

PORT = 47881
SOURCE_PORT = 47880  # where scripts/launch_neyvia.py starts a source checkout
COMMANDS = frozenset({"neyvia_update_apply_command", "neyvia_update_rollback_command",
                      "neyvia_update_apply_status_command", "neyvia_update_live_command"})
ACTIVE = {"starting", "comparing", "building", "checking", "switching", "reloading", "waiting", "restarting", "resuming", "verifying", "rolling_back"}
# A release folder is a time stamp, sometimes with a short name after it (20261103-180555-unified).
STAMP = re.compile(r"\d{8}-\d{6}(?:-[a-z0-9]+)?")
# The backend half of a release: what the running service reads beside its own code.
BACKEND_PARTS = ("src", "config", "manuals", "docs/manuals", "docs/standard", "plugins", ".claude-plugin",
                 "modules", "packages", "apps", "templates", "tools", "scripts/gamedev")
# Single files the service copies or reads outside those folders; the installer's builder reads the same list. Until
# 16 Dec none of them shipped, so making a new app failed in every release on its missing credits file.
_shipped = json.loads((Path(__file__).resolve().parents[2] / "config/release_files.json").read_text(encoding="utf-8"))
RELEASE_FILES = tuple(_shipped["files"])
# Existing declared proof inputs outside the service parts. Carry exact files, not development caches or all tests.
RELEASE_PROOF_SUPPORT = (*_shipped["proofFiles"], *RELEASE_FILES)
# The scripts the service starts from a release folder: the self-check runs scripts/cl_compile_manuals.py and the
# contract gate runs scripts/gate.py, so a release carries the whole scripts folder. Not copied with it:
# scripts/evidence (the browser engine receipt is written there by package_browser_admission) and scripts/gamedev
# (already a part of its own).
RELEASE_SCRIPTS = ("run_web_backend.py", "build_fixcl_manual_cache.py", "cl_compile_manuals.py", "gate.py")
SCRIPT_PARTS_ELSEWHERE = frozenset({"scripts/evidence", "scripts/gamedev"})
INTERFACE_FILES = frozenset({"web/index.html", "vite.config.mjs", "package.json", "package-lock.json"})
GAME_PROCESSES = frozenset({"deadcells.exe", "deadcells_gl.exe", "hl.exe"})
# Modules that hold the service itself or this switch; they never reload in place.
NEVER_RELOAD = frozenset({"grant_agent", "grant_agent.web_backend", "grant_agent.neyvia_apply"})
SAFE_CALLS = frozenset({"re.compile", "frozenset", "set", "dict", "tuple", "list", "Path", "object", "namedtuple",
                        "collections.namedtuple", "TypeVar", "typing.TypeVar", "NewType", "logging.getLogger",
                        "getLogger", "os.environ.get", "os.getenv", "str", "int", "float", "bool", "len", "sorted",
                        "field", "dataclasses.field", "Literal", "Optional", "Union", "cast", "re.escape", "max", "min",
                        "pathlib.Path", "MappingProxyType", "types.MappingProxyType", "Decimal", "timedelta", "datetime.timedelta"})
# Module-level objects that hold live state (a lock someone may be holding, a context variable, a connection
# pool). A reload keeps the existing object, so the module behaves as if that line never ran again.
KEPT_CALLS = frozenset({"threading.Lock", "threading.RLock", "Lock", "RLock", "threading.Event", "threading.Condition",
                        "threading.Semaphore", "threading.BoundedSemaphore", "threading.local", "ContextVar",
                        "contextvars.ContextVar", "urllib.request.build_opener", "build_opener", "weakref.WeakValueDictionary",
                        "weakref.WeakKeyDictionary", "WeakValueDictionary", "WeakKeyDictionary"})
SAFE_DECORATORS = frozenset({"lru_cache", "functools.lru_cache", "cache", "functools.cache", "contextmanager",
                             "contextlib.contextmanager", "staticmethod", "classmethod", "property", "dataclass",
                             "dataclasses.dataclass", "wraps", "functools.wraps", "overload", "typing.overload",
                             "asynccontextmanager", "contextlib.asynccontextmanager"})
DATA_BASES = frozenset({"Exception", "ValueError", "RuntimeError", "LookupError", "KeyError", "TypeError", "OSError",
                        "NamedTuple", "TypedDict", "Protocol"})


def read_json(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
    except (OSError, ValueError):
        return {}


def save(path: Path, data: dict) -> None:
    from .durability import atomic_write_text
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_text(path, json.dumps(data, indent=1))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


_tools: dict = {}
_pending_cache: dict = {}
# A shipped change (apply_change) never runs scripts from the checkout beside the releases, which can hold half-done
# edits: "update" is the code this job runs from, "page" the release whose page check fits the screens it checks.
_scripts_of: dict = {}


def _promote(source: Path):
    """scripts/nx_promote.py: the supervisor swap with health checks and rollback (serve), port owners, turns."""
    key = str(Path(_scripts_of.get("update") or source) / "scripts" / "nx_promote.py")
    if key not in _tools:
        import importlib.util
        spec = importlib.util.spec_from_file_location("nx_promote_for_apply", key)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        if _scripts_of.get("update"):
            module.LAUNCHER = source / "scripts" / "start-neyvia-controller.ps1"
        _tools[key] = module
    return _tools[key]


def releases_dir(source: Path) -> Path:
    return source / ".agent_control" / "releases"


def state_dir(source: Path, port: int = PORT) -> Path:
    """Job files for the service on this port (another port is a test service with its own supervisor)."""
    folder = source / ".agent_control" / "neyvia-update"
    return folder if port == PORT else folder / f"port-{port}"


def supervisor_dir(port: int = PORT) -> Path:
    """Where that port's supervisor reads release.json, the release it starts."""
    if port == PORT and os.environ.get("LOCALAPPDATA"):  # set by Windows alone, where that port's controller lives
        return Path(os.environ["LOCALAPPDATA"]) / "Neyvia" / "controller-supervisor"
    return Path(os.environ.get("NX_MAIN_TREE") or Path(__file__).resolve().parents[2]) / ".agent_control" / "neyvia-update" / f"port-{port}" / "supervisor"


def _source_of(backend) -> Path:
    """The editable tree; also the home of the releases, even when the service runs a frozen release."""
    from .neyvia_update_source import editable_source
    return editable_source(backend)


# ---------------------------------------------------------------- what changed

def kind_of(name: str) -> str:
    """interface | service | both | checks | tools: which part of the running app a file belongs to."""
    if Path(name).name in {".gitignore", ".gitattributes", ".gitkeep"}:
        return "tools"
    if name in {"scripts/" + script for script in (*RELEASE_SCRIPTS, "apply_proof_inputs.py", "check_live_ui.mjs")} or name.startswith("scripts/gamedev/"):
        return "service"
    if name.startswith("scripts/") or re.search(r"\.test\.(?:js|jsx|mjs|ts|tsx)$", name):
        return "tools"
    if name.startswith(("web/src/", "web/public/")) or name in INTERFACE_FILES:
        return "interface"
    if name.startswith("packages/neyvia-sdk/"):
        return "both"  # bundled into the interface and served to hosted apps by the service
    if name.startswith(("config/proofs/", "config/proofs-")):
        return "checks"
    if name in RELEASE_FILES or any(name.startswith(part + "/") for part in BACKEND_PARTS):
        return "service"
    return "tools"  # historical inventories also contain docs, tests and unshipped Rust sources


def compare(current: dict, interface_hashes: dict, service_hashes: dict) -> dict:
    """Files whose live bytes differ from the tree, sorted by the part of the app they change."""
    groups = {"interface": [], "service": [], "checks": []}
    for name in sorted(current.keys() | interface_hashes.keys() | service_hashes.keys()):
        kind = kind_of(name)
        if kind == "tools":
            continue
        if kind in {"interface", "both"} and current.get(name) != interface_hashes.get(name):
            groups["interface"].append(name)
        if kind in {"service", "both", "checks"} and current.get(name) != service_hashes.get(name):
            groups["checks" if kind == "checks" else "service"].append(name)
    return groups


def interface_hashes_of(source: Path) -> dict:
    from .neyvia_updates import source_hashes
    return {name: digest for name, digest in source_hashes(source).items() if kind_of(name) in {"interface", "both"}}


# ---------------------------------------------------------------- talking to the running service

def answers_as_neyvia(where: int | str, timeout: float = 10) -> bool:
    """Is the program on this port of this PC, or at this address, a Neyvia service?"""
    origin = where.rstrip("/") if isinstance(where, str) else f"http://127.0.0.1:{where}"
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(origin + "/api/health", timeout=timeout) as reply:
            return json.loads(reply.read(65536)).get("backend") == "fluxio-web"
    except (OSError, ValueError, AttributeError, http.client.HTTPException):
        return False


def running_port() -> int | None:
    """The port of this PC's Neyvia, or None. A command that a Neyvia started belongs to that one; otherwise the desktop
    program's port is asked first, then the one a source checkout starts on."""
    from urllib.parse import urlsplit
    try:
        named = urlsplit(os.environ.get("NEYVIA_UI_BACKEND_URL") or "").port
    except ValueError:  # not an address with a port, so it names nothing
        named = None
    return named or next((port for port in (PORT, SOURCE_PORT) if answers_as_neyvia(port)), None)


def not_running(port: int | None, how: str) -> str:
    """What to tell somebody whose command found no service; ``how`` names the option that takes its address."""
    if port:
        return f"No Neyvia answers on port {port}. Start Neyvia, or give the port it shows in its address with {how}."
    return f"Neyvia is not running, so nothing was changed. Start it and run this again, or name its address with {how}."


class Service:
    """The running service on its own port, signed in as the local owner (loopback only)."""

    def __init__(self, port: int = PORT):
        self.origin = f"http://127.0.0.1:{port}"
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPCookieProcessor(self.cookies))
        self.signed_in = False

    def _post(self, path: str, body: dict, timeout: float) -> dict:
        request = urllib.request.Request(self.origin + path, data=json.dumps(body).encode(), method="POST",
                                         headers={"Origin": self.origin, "Content-Type": "application/json"})
        with self.opener.open(request, timeout=timeout) as response:
            return json.loads(response.read())

    def sign_in(self) -> None:
        if not self.signed_in:
            self._post("/api/auth/local-session", {}, 15)
            self.signed_in = True

    def call(self, command: str, payload: dict | None = None, timeout: float = 30) -> dict:
        self.sign_in()
        try:
            body = self._post("/api/backend", {"command": command, "payload": payload or {}}, timeout)
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            try:
                detail = json.loads(detail).get("error") or detail
            except ValueError:
                pass
            raise RuntimeError(f"{command}: HTTP {exc.code}: {detail[:400]}") from exc
        if body.get("ok") is False:
            raise RuntimeError(body.get("error") or f"{command} was refused")
        return body.get("data", body)


def _service_data_root(pid: int | None, state: dict | None = None) -> Path | None:
    """The listener's launch arguments win over a checkout or stale status reply."""
    import psutil
    if pid:
        try:
            args = psutil.Process(pid).cmdline()
        except psutil.Error:
            args = []
        for index, argument in enumerate(args):
            if argument == "--root" and index + 1 < len(args):
                return Path(args[index + 1]).resolve()
            if argument.startswith("--root=") and argument[7:]:
                return Path(argument[7:]).resolve()
    if (state or {}).get("dataRoot"):
        return Path(state["dataRoot"]).resolve()
    if pid:
        raise RuntimeError("Neyvia could not confirm the running service's data folder. Nothing was changed.")
    return None


def live(source: Path, port: int = PORT, service: Service | None = None) -> dict:
    """What the running service is made of: its code release, its interface release, what it can switch live."""
    promote = _promote(source)
    pid = promote._port_owner(port)
    command = promote._command_line(pid) if pid else ""
    found = re.search(rf"releases[\\/]({STAMP.pattern})[\\/]backend", command)
    web = re.search(rf'--static-root\s+"?[^"]*releases[\\/]({STAMP.pattern})[\\/]web-release', command)
    state = {"pid": pid, "code": found.group(1) if found else "editable-tree", "web": web.group(1) if web else None,
             "supports": [], "pointer": read_json(supervisor_dir(port) / "release.json").get("stamp")}
    state["startedFrom"] = state["code"]
    # The folders the process was started from, whatever it now says it runs: after an in-place reload the service
    # reports the new release while its entry and interface still live in the old folders (11 Dec: prune deleted both
    # and the next Apply could not restart the service).
    state["launched"] = [match.group(1) for match in (found, web) if match]
    if pid:
        try:
            reply = (service or Service(port)).call("neyvia_update_live_command", {"op": "status"}, timeout=20)
            state.update({key: reply[key] for key in ("code", "web", "startedFrom", "supports", "reloaded", "playableBusy", "installed", "started", "starting", "startError", "dataRoot") if key in reply})
            # A service that cannot read a named release (20261103-180555-unified) calls itself the editable tree;
            # its own command line knows better.
            if state.get("code") == "editable-tree" and found:
                state["code"] = state["startedFrom"] = found.group(1)
            if not state.get("web") and web:
                state["web"] = web.group(1)
        except Exception as exc:  # noqa: BLE001 - an older service has no live switching; the restart path covers it
            state["liveError"] = str(exc)[:300]
        state["dataRoot"] = str(_service_data_root(pid, state))
    return state


def release_hashes(source: Path, stamp: str | None) -> dict:
    return read_json(releases_dir(source) / str(stamp) / "release.json").get("sourceHashes") or {} if stamp else {}


def _fresh_source_hashes(source: Path, names: list[str] | None = None) -> dict:
    from .neyvia_updates import _source_names
    # Admission must check bytes, even when a file kept its size and mtime. Every file is read and hashed, on many
    # threads: one after another took 196 s for 8,453 files on a busy PC (2 Nov), and Windows file reads overlap well.
    # Off: NEYVIA_APPLY_PARALLEL_CHECKS=0 (one at a time, as before). ``names``: the tree's file list when the
    # caller already has it (one Apply listed the tree three times, 5 s each, 9 Nov).
    listing = names is None
    names = list(_source_names(source) if listing else names)

    def digest(name):
        try:
            with open(os.path.join(source, name), "rb") as stream:
                return _sha(stream.read())
        except FileNotFoundError:
            if listing:
                return None  # git ls-files retains tracked deletions
            raise

    from concurrent.futures import ThreadPoolExecutor
    workers = 1 if os.environ.get("NEYVIA_APPLY_PARALLEL_CHECKS") == "0" else 16
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return {name: value for name, value in zip(names, pool.map(digest, names)) if value is not None}


def _known_payloads(*manifests: dict) -> dict:
    known = {"backend": {}, "interface": {}}
    for manifest in manifests:
        if not STAMP.fullmatch(str(manifest.get("stamp", ""))) or not manifest.get("source"):
            continue
        folder = releases_dir(Path(manifest["source"])) / manifest["stamp"]
        catalog = read_json(folder / "payload-files.json")
        for part in known:
            previous = (manifest.get("payloadHashes") or {}).get(part, {})
            if not isinstance(catalog.get(part), dict):
                continue
            for name, identity in catalog[part].items():
                if name in previous:
                    known[part][name] = (identity, previous[name])
    return known


def _payload_hashes(manifest: dict, known: dict | None = None) -> dict:
    """Check all entries. A retry supplies no catalog and reads every byte."""
    from concurrent.futures import ThreadPoolExecutor
    roots = {"backend": Path(manifest["entry"]).parents[1], "interface": Path(manifest["staticRoot"])}
    result, catalog = {}, {}
    for part, root in roots.items():
        pending = []
        folders = [(root, "")]
        result[part], catalog[part] = {}, {}
        earlier = (known or {}).get(part, {})
        resolved_root = root.resolve()
        while folders:
            folder, prefix = folders.pop()
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name in {".agent_control", ".neyvia", ".git", "node_modules"}:
                        continue
                    if entry.is_symlink() or entry.is_junction():
                        raise ValueError("The prepared update contains a linked file. Apply update again.")
                    name = prefix + entry.name
                    if entry.is_dir(follow_symlinks=False):
                        folders.append((entry.path, name + "/"))
                    elif entry.is_file(follow_symlinks=False):
                        pending.append((name, entry.path))

        def digest(item):
            name, path = item
            if known is None and not Path(path).resolve().is_relative_to(resolved_root):
                raise ValueError("The prepared update contains a linked file. Apply update again.")
            info = os.stat(path, follow_symlinks=False)
            identity = [info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns]
            prior = earlier.get(name)
            if info.st_ino and prior and prior[0] == identity:
                return name, prior[1], identity
            with open(path, "rb") as stream:
                return name, _sha(stream.read()), identity

        with ThreadPoolExecutor(max_workers=16) as pool:
            for name, value, identity in pool.map(digest, pending):
                result[part][name] = value
                catalog[part][name] = identity
    if known is not None and manifest.get("stamp"):
        save(releases_dir(Path(manifest["source"])) / manifest["stamp"] / "payload-files.json", catalog)
    return result


def _retry_live_identity(state: dict) -> dict:
    return {key: state.get(key) for key in ("pid", "code", "web", "startedFrom", "reloaded")}


class RetryRefused(ValueError):
    def __init__(self, message: str, *, invalid_release: bool = False):
        super().__init__(message)
        self.invalid_release = invalid_release


def _retry_target(source: Path, job: dict, state: dict) -> dict:
    """Cheap request admission only. Full byte scans belong to the worker."""
    if _retry_live_identity(state) != job.get("retryLive"):
        raise RetryRefused("The running app changed since this update was built. Refresh Updates and apply again.")
    stamp = job.get("readyStamp")
    target = read_json(releases_dir(source) / str(stamp) / "release.json")
    if target.get("stamp") != stamp or not Path(target.get("entry", "")).is_file() or not Path(target.get("staticRoot", "")).is_dir():
        raise RetryRefused("The prepared update is missing or incomplete. Apply update again.", invalid_release=True)
    if any(not Path(target[key]).resolve().is_relative_to(releases_dir(source).resolve()) for key in ("entry", "staticRoot")):
        raise RetryRefused("The prepared update points outside its release folder. Apply update again.", invalid_release=True)
    if not target.get("payloadHashes") or not (job.get("retryCheckoutHashes") or target.get("by") == "ship") or not job.get("retryLive"):
        raise RetryRefused("This prepared update has no saved file checks. Apply update again to build a checked release.", invalid_release=True)
    recorded = target.get("sourceHashes")
    if not isinstance(recorded, dict) or not recorded:
        raise RetryRefused("The prepared update has no source file checks. Apply update again.", invalid_release=True)
    for name, expected in recorded.items():
        if kind_of(name) in {"service", "checks", "both"} and (target["payloadHashes"].get("backend") or {}).get(name) != expected:
            raise RetryRefused(f"The prepared update does not match its recorded source: {name}. Apply update again.", invalid_release=True)
    return target


def _verify_retry(source: Path, job: dict, state: dict) -> dict:
    target = _retry_target(source, job, state)
    recorded = target["sourceHashes"]
    if target.get("by") != "ship":  # a shipped change was never made from the checkout
        current = _fresh_source_hashes(source)
        if current != job["retryCheckoutHashes"]:
            raise RetryRefused("Your checkout changed after this update was built. Apply update again to include those edits.")
        # A rollback intentionally selects older source; a forward retry must still
        # be the current product inputs, not merely an unchanged build-time tree.
        if job.get("action") == "apply" and any(compare(current, recorded, recorded).values()):
            raise RetryRefused("The prepared update no longer matches your checkout. Apply update again.")
    try:
        actual = _payload_hashes(target)
    except ValueError as exc:
        raise RetryRefused(str(exc), invalid_release=True) from exc
    if actual != target["payloadHashes"]:
        raise RetryRefused("The prepared update's files changed after it was built. Apply update again.", invalid_release=True)
    for name, expected in recorded.items():
        if kind_of(name) in {"service", "checks", "both"} and actual["backend"].get(name) != expected:
            raise RetryRefused(f"The prepared update does not match its recorded source: {name}. Apply update again.", invalid_release=True)
    return target


def pending(source: Path, port: int = PORT, current: dict | None = None, state: dict | None = None) -> dict:
    """Which parts of the tree are not live yet."""
    from .neyvia_updates import source_hashes
    state = state or live(source, port)
    current = current if current is not None else source_hashes(source)
    installed_hashes = (state.get("installed") or state.get("started") or {}).get("sourceHashes") or {}
    groups = compare(current, release_hashes(source, state.get("web")) or installed_hashes,
                     release_hashes(source, state.get("code")) or installed_hashes)
    said = {key: value for key, value in state.items() if key not in {"installed", "started"}}  # a megabyte of file checks; screens ask every few seconds
    return {"live": said, "groups": groups, "count": sum(len(files) for files in groups.values()), "at": time.time()}


def pending_cached(source: Path, port: int, state: dict) -> dict:
    """pending() for a screen that polls: answered from a 15 s cache, refreshed off the request thread."""
    import threading
    if state.get("starting"):
        return {"comparing": True}
    if state.get("startError"):
        return {"error": state["startError"]}
    key = (str(source), port, state.get("code"), state.get("web"))
    cached = _pending_cache.get("value")
    if not _pending_cache.get("busy") and not (cached and cached[0] == key and time.monotonic() - cached[1] < 15):
        _pending_cache["busy"] = True
        def scan():
            try:
                _pending_cache["value"] = (key, time.monotonic(), pending(source, port, state=state))
            except Exception as exc:  # noqa: BLE001 - shown in place of the list
                _pending_cache["value"] = (key, time.monotonic(), {"error": str(exc)[:300]})
            finally:
                _pending_cache["busy"] = False
        threading.Thread(target=scan, daemon=True, name="neyvia-apply-pending").start()
    if cached and cached[0] == key:
        return cached[2]
    return {"comparing": True}


# ---------------------------------------------------------------- safe to reload in place?

def _dotted(node) -> str:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else ""
    if isinstance(node, ast.Call):
        return _dotted(node.func)
    return ""


def _inert(node) -> str | None:
    """None when a module-level value is plain data; otherwise what it does."""
    if node is None or isinstance(node, (ast.Constant, ast.Name, ast.Attribute, ast.Lambda, ast.JoinedStr)):
        return None
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return next((reason for item in node.elts if (reason := _inert(item))), None)
    if isinstance(node, ast.Dict):
        return next((reason for item in [*node.keys, *node.values] if (reason := _inert(item))), None)
    if isinstance(node, (ast.BinOp,)):
        return _inert(node.left) or _inert(node.right)
    if isinstance(node, ast.UnaryOp):
        return _inert(node.operand)
    if isinstance(node, (ast.BoolOp,)):
        return next((reason for item in node.values if (reason := _inert(item))), None)
    if isinstance(node, ast.Compare):
        return next((reason for item in [node.left, *node.comparators] if (reason := _inert(item))), None)
    if isinstance(node, ast.IfExp):
        return _inert(node.test) or _inert(node.body) or _inert(node.orelse)
    if isinstance(node, ast.Subscript):
        return _inert(node.value) or _inert(node.slice)
    if isinstance(node, (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)):
        return None
    if isinstance(node, ast.Call):
        name = _dotted(node.func)
        if name in KEPT_CALLS:
            return None
        if name in SAFE_CALLS or name.split(".")[-1] in {"compile", "frozenset", "Path"}:
            return next((reason for item in [*node.args, *(k.value for k in node.keywords)] if (reason := _inert(item))), None)
        return f"runs {name or 'a call'}() when it loads"
    return f"runs {type(node).__name__} code when it loads"


def module_safety(tree: ast.Module) -> str | None:
    """None when reloading the module in place cannot leave live objects pointing at old code."""
    def walk(body) -> str | None:
        for node in body:
            if isinstance(node, (ast.Import, ast.ImportFrom, ast.Pass)):
                continue
            if isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                odd = [name for d in node.decorator_list if (name := _dotted(d)) not in SAFE_DECORATORS]
                if odd:
                    return f"registers {node.name} with {odd[0]}"
                continue
            if isinstance(node, ast.ClassDef):
                decorators = {_dotted(d) for d in node.decorator_list}
                bases = {_dotted(b).split(".")[-1] for b in node.bases}
                if not (decorators & {"dataclass", "dataclasses.dataclass"} or bases & DATA_BASES or
                        any(b.endswith(("Error", "Exception")) for b in bases)):
                    return f"keeps objects of class {node.name} alive between calls"
                continue
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
                if reason := _inert(node.value):
                    return reason
                continue
            if isinstance(node, ast.If):
                if reason := (_inert(node.test) or walk(node.body) or walk(node.orelse)):
                    return reason
                continue
            if isinstance(node, ast.Try):
                if reason := (walk(node.body) or walk(node.orelse) or walk(node.finalbody) or
                              next((r for h in node.handlers if (r := walk(h.body))), None)):
                    return reason
                continue
            return f"runs {type(node).__name__} code when it loads"
        return None
    return walk(tree.body)


def _live_holder(node) -> bool:
    """A lock, context variable or opener (KEPT_CALLS), or an empty container the module fills while it runs
    (a cache, a registry, the jobs in flight). A non-empty literal is a constant and takes the new value."""
    if isinstance(node, ast.Call):
        name = _dotted(node.func)
        return name in KEPT_CALLS or (name.split(".")[-1] in {"dict", "list", "set", "defaultdict", "OrderedDict", "deque", "Counter"}
                                      and not node.keywords and (not node.args or name.endswith(("defaultdict", "deque"))))
    return isinstance(node, (ast.Dict, ast.List, ast.Set)) and not (node.keys if isinstance(node, ast.Dict) else node.elts)


def kept_names(tree: ast.Module) -> list[str]:
    """Module-level names bound to live state (_live_holder); a reload keeps their current objects."""
    names = []
    def walk(body):
        for node in body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and _live_holder(node.value):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names.extend(target.id for target in targets if isinstance(target, ast.Name))
            elif isinstance(node, ast.If):
                walk(node.body); walk(node.orelse)
            elif isinstance(node, ast.Try):
                walk(node.body); walk(node.orelse); walk(node.finalbody)
    walk(tree.body)
    return names


def _module_name(relative: str) -> str | None:
    """src/grant_agent/x/y.py -> grant_agent.x.y"""
    if not relative.startswith("src/") or not relative.endswith(".py"):
        return None
    parts = relative[len("src/"):-3].split("/")
    if parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


def _resolve(importer: str, node: ast.ImportFrom, is_package: bool) -> str:
    if not node.level:
        return node.module or ""
    base = importer.split(".") if is_package else importer.split(".")[:-1]
    base = base[: len(base) - (node.level - 1)] if node.level > 1 else base
    return ".".join([*base, *([node.module] if node.module else [])])


def _top_imports(tree: ast.Module, importer: str, is_package: bool) -> list[tuple[str, list[str]]]:
    """(module, bound names) for every from-import that runs when the module loads."""
    found = []
    def walk(body):
        for node in body:
            if isinstance(node, ast.ImportFrom):
                target = _resolve(importer, node, is_package)
                found.append((target, [alias.name for alias in node.names]))
            elif isinstance(node, ast.If):
                walk(node.body); walk(node.orelse)
            elif isinstance(node, ast.Try):
                walk(node.body); walk(node.orelse); walk(node.finalbody)
                for handler in node.handlers:
                    walk(handler.body)
    walk(tree.body)
    return found


_tree_cache: dict[str, tuple[float, ast.Module]] = {}


def _parse(path: Path) -> ast.Module:
    stamp = path.stat().st_mtime_ns
    cached = _tree_cache.get(str(path))
    if cached and cached[0] == stamp:
        return cached[1]
    tree = ast.parse(path.read_bytes(), filename=str(path))
    _tree_cache[str(path)] = (stamp, tree)
    return tree


def _registry_doc(relative: str) -> bool:
    relative = relative.replace("\\", "/")
    return relative in {"config/neyvia.modules.json", "MODULES.md"} or (relative.startswith("modules/") and relative.endswith("/README.md"))


def reload_plan(src: Path, changed: list[str], loaded: set[str] | None = None) -> dict:
    """Whether the changed service files can be reloaded into the running service, and in which order.

    src is the target release's backend/src. A module is reloadable when loading it again leaves no live
    object pointing at its old code: plain functions and data only. Modules that bound names from it when
    they loaded are reloaded with it (after it), or, if they cannot be, the service restarts instead.
    """
    # The generated module registry and its pages change with every source edit (they record source hashes), so they
    # forced a full restart, and stopped every working chat, on nearly every Apply (4 Dec). The running service reads
    # them fresh from its own release (module browser) or not at all; they need no restart.
    # Off: NEYVIA_APPLY_DOCS_RESTART=1 treats them as before.
    if os.environ.get("NEYVIA_APPLY_DOCS_RESTART") != "1":
        changed = [relative for relative in changed if not _registry_doc(relative)]
    names = {}
    for relative in changed:
        name = _module_name(relative)
        if not name:
            return {"reload": False, "why": f"{relative} is not service code, so only a restart loads it"}
        if name in NEVER_RELOAD or name.startswith("grant_agent.web_backend"):
            return {"reload": False, "why": f"{name} is part of the running service itself"}
        names[name] = relative
    # Who imports what: only files that mention a module of the group by name can bind names from it,
    # so only those are parsed (parsing all ~2000 service modules takes half a minute).
    texts = {}
    for file in (src / "grant_agent").rglob("*.py"):
        if "__pycache__" not in file.parts and (loaded is None or
                _module_name("src/" + file.relative_to(src).as_posix()) in loaded):
            try:
                texts[file] = file.read_bytes()
            except OSError:
                continue
    graph: dict[str, set[str]] = {}
    scanned: set[Path] = set()
    def importers_of(module: str) -> set[str]:
        word = module.rsplit(".", 1)[-1].encode()
        for file, text in texts.items():
            if file in scanned or word not in text:
                continue
            scanned.add(file)
            importer = _module_name("src/" + file.relative_to(src).as_posix())
            try:
                tree = _parse(file)
            except (OSError, SyntaxError):
                continue
            for target, bound in _top_imports(tree, importer, file.name == "__init__.py"):
                for candidate in (target, *(f"{target}.{b}" for b in bound)):
                    graph.setdefault(candidate, set()).add(importer)
        return graph.get(module, set())
    for name in names:  # a changed module that does not parse cannot reload
        file = src / (name.replace(".", "/") + ".py")
        if file.is_file():
            try:
                _parse(file)
            except SyntaxError as exc:
                return {"reload": False, "why": f"{name} does not parse: {exc}"}
    group = set(names)
    queue = list(names)
    while queue:  # whoever bound names from a reloaded module at load time must reload after it
        current = queue.pop()
        for importer in sorted(importers_of(current)):
            if loaded is not None and importer not in loaded:
                continue
            if importer not in group:
                group.add(importer)
                queue.append(importer)
    if loaded is not None:  # a module the service never imported loads fresh, from the new release, on first use
        group = {name for name in group if name in loaded}
    for name in sorted(group):
        if name in NEVER_RELOAD or name.startswith("grant_agent.web_backend"):
            return {"reload": False, "why": f"{name} is part of the running service itself"}
        file = src / (name.replace(".", "/") + ".py")
        if not file.is_file():
            file = src / name.replace(".", "/") / "__init__.py"
        if not file.is_file():
            if name in names:
                continue  # deleted: nothing loads it again
            return {"reload": False, "why": f"{name} has no source in the release"}
        if file.name == "__init__.py":
            return {"reload": False, "why": f"{name} is a package; its children hold references to it"}
        if reason := module_safety(_parse(file)):
            return {"reload": False, "why": f"{name} {reason}"}
    order, seen = [], set()
    def visit(name):  # dependencies first
        if name in seen:
            return
        seen.add(name)
        for dependency in group:
            if dependency != name and name in graph.get(dependency, ()):
                visit(dependency)
        order.append(name)
    for name in sorted(group):
        visit(name)
    return {"reload": True, "order": order, "added": sorted(group - set(names))}


# ---------------------------------------------------------------- inside the running service

def _live_state(backend) -> dict:
    state = getattr(backend, "_neyvia_live", None)
    if state is None:
        package = Path(sys.modules["grant_agent"].__file__).resolve()
        code = re.search(rf"releases[\\/]({STAMP.pattern})[\\/]backend", str(package))
        web = re.search(rf"releases[\\/]({STAMP.pattern})[\\/]web-release", str(backend.static_root))
        stamp = code.group(1) if code else "editable-tree"
        state = {"code": stamp, "startedFrom": stamp, "web": web.group(1) if web else None, "reloaded": []}
        installed_root = package.parents[2]
        bundle = read_json(installed_root / "backend-bundle-manifest.json")
        bundle = bundle if isinstance(bundle, dict) else {}
        built_at = bundle.get("generatedAt", "")
        if not code and isinstance(bundle.get("sourceHashes"), dict) and bundle["sourceHashes"] and isinstance(built_at, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}.*", built_at):
            stamp = re.sub(r"\D", "", built_at)[:8] + "-" + re.sub(r"\D", "", built_at)[8:14]
            state.update(code=stamp, web=stamp, startedFrom=stamp, installed={
                "backendRoot": str(installed_root), "staticRoot": str(backend.static_root),
                "sourceHashes": bundle["sourceHashes"], "builtAt": built_at})
        backend._neyvia_live = state
    return state


# A service started from a checkout runs the checkout's own files, so nothing else holds what it runs once they change.
START_AGAIN = "Nothing was changed. Stop Neyvia and start it again: from this folder it always runs the files as they are now."


def note_start(backend, port: int) -> None:
    """Remember which files a service that runs straight from its checkout started with: an update compares with them,
    and going back needs them. Off the way of the start; until it is done, Updates says that it is comparing."""
    import threading
    state = _live_state(backend)
    if state["code"] != "editable-tree":
        return
    package = Path(sys.modules["grant_agent"].__file__).resolve().parents[2]
    state["starting"] = True

    def note():
        try:
            if _source_of(backend) == package:
                state.update(_started_with(package, Path(backend.static_root), port))
        except ValueError:
            pass  # no copy to update from: Updates says why by itself
        except Exception as exc:  # noqa: BLE001 - shown where the update is asked for; Neyvia itself runs
            state["startError"] = f"Neyvia could not note the files it started with ({str(exc)[:200]}). {START_AGAIN}"
        finally:
            state.pop("starting", None)
    threading.Thread(target=note, name="neyvia-apply-start", daemon=True).start()


def _started_with(source: Path, static_root: Path, port: int) -> dict:
    from .agent_cleanup import remove_tree
    from .git_look import run
    from .neyvia_updates import source_hashes
    import psutil
    hashes = source_hashes(source)
    began = psutil.Process().create_time()
    head = run(source, "rev-parse", "--verify", "HEAD", capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    commit = head.stdout.strip() if head.returncode == 0 else ""
    if late := [name for name in hashes if (source / name).stat().st_mtime > began]:
        # Changed while Neyvia was starting: it began with what Git has.
        from .apply_change import _Blobs, _blobs_at
        blobs = _blobs_at(source, commit, late) if commit else {}
        had = _Blobs(source, [(blob, name) for name, blob in blobs.items()]).written
        for name in late:
            del hashes[name]
            if (blobs.get(name), name) in had:
                hashes[name] = _sha(had[blobs[name], name])
    listed = run(source, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all", capture_output=True, check=True, timeout=120).stdout
    differ = {row[3:] for row in listed.decode("utf-8", "surrogateescape").split("\0") if row}
    built = (static_root / "index.html").stat().st_mtime
    came_built = _built_in_git(source, static_root, commit, differ)
    for name in hashes:
        if kind_of(name) == "interface" and name not in late and (source / name).stat().st_mtime > built and not (came_built and name not in differ):
            hashes[name] = ""  # changed after the screens were built, so they do not have it
    at = time.time()
    while (releases_dir(source) / (stamp := time.strftime("%Y%m%d-%H%M%S", time.localtime(at)))).exists():
        at += 1
    from .neyvia_desktop_update import note_no_window
    note_no_window(source, port)
    # Git has every file as the commit has it. The ones that are different now are kept here.
    kept = state_dir(source, port) / "started-files"
    remove_tree(str(kept))
    for name in differ:
        if hashes.get(name) and _sha((source / name).read_bytes()) == hashes[name]:
            (kept / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source / name, kept / name)
    return {"code": stamp, "web": stamp, "startedFrom": stamp, "started": {
        "sourceHashes": hashes, "commit": commit, "kept": str(kept), "staticRoot": str(static_root),
        "builtAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))}}


def _built_in_git(source: Path, static_root: Path, commit: str, differ: set[str]) -> bool:
    """Whether these screens came with the commit, as in a fresh clone: then the times of the files say nothing about which
    is older, because Git wrote them all just now."""
    from .apply_change import _blobs_at
    try:
        name = (static_root / "index.html").resolve().relative_to(source.resolve()).as_posix()
    except ValueError:
        return False  # built somewhere else
    return bool(commit) and name not in differ and bool(_blobs_at(source, commit, [name]))


def _target(backend, stamp: str) -> tuple[Path, dict]:
    if not STAMP.fullmatch(str(stamp or "")):
        raise ValueError("Give a release stamp like 20261019-235959.")
    folder = (_source_of(backend) / ".agent_control" / "releases" / stamp).resolve()
    manifest = read_json(folder / "release.json")
    if not manifest:
        raise ValueError(f"Release {stamp} does not exist.")
    return folder, manifest


def _inside_releases(backend, path: Path) -> Path:
    path = path.resolve()
    if not path.is_relative_to((_source_of(backend) / ".agent_control" / "releases").resolve()):
        raise ValueError("A live switch can only use a release folder.")
    return path


def live_command(backend, payload: dict) -> dict:
    """Switches made inside the running service: a new interface, or changed modules reloaded in place."""
    op = payload.get("op")
    state = _live_state(backend)
    if op == "status":
        busy = {}
        if "grant_agent.playable_build" in sys.modules:
            busy = dict(getattr(sys.modules["grant_agent.playable_build"], "_busy", {}) or {})
        return {**state, "supports": ["web", "reload"], "pid": os.getpid(), "playableBusy": busy,
                "staticRoot": str(backend.static_root), "dataRoot": str(Path(backend.root).resolve())}
    folder, manifest = _target(backend, payload.get("stamp"))
    if op == "web":
        web = _inside_releases(backend, Path(manifest.get("staticRoot") or folder / "web-release"))
        if not (web / "index.html").is_file():
            raise ValueError(f"Release {folder.name} has no interface build.")
        previous = backend.static_root
        backend.static_root = web
        state["web"] = folder.name  # its release.json records the interface files this build came from
        return {**state, "previousStaticRoot": str(previous)}
    if op == "reload":
        entry = _inside_releases(backend, Path(manifest["entry"]))
        src = entry.parent.parent / "src"
        changed = [str(name) for name in payload.get("files") or []]
        plan = reload_plan(src, changed, loaded=set(sys.modules))
        if not plan["reload"]:
            return {**state, "reloaded": False, "why": plan["why"]}
        packages = {name: module for name, module in sys.modules.items()
                    if (name == "grant_agent" or name.startswith("grant_agent.")) and hasattr(module, "__path__")}
        old_paths = {name: list(module.__path__) for name, module in packages.items()}
        done, kept, current = [], {}, None
        try:
            for name, module in packages.items():  # modules not loaded yet now load from the new release
                module.__path__[:] = [str(src / name.replace(".", "/"))]
            importlib.invalidate_caches()
            for current in plan["order"]:
                if current in sys.modules:
                    module = sys.modules[current]
                    file = src / (current.replace(".", "/") + ".py")
                    kept[current] = {key: module.__dict__[key] for key in (kept_names(_parse(file)) if file.is_file() else []) if key in module.__dict__}
                    importlib.reload(module)
                    module.__dict__.update(kept[current])
                    done.append(current)
        except Exception as exc:
            for name, module in packages.items():
                module.__path__[:] = old_paths[name]
            importlib.invalidate_caches()
            # Back to the old code, the module that failed half-way included, each with its live state.
            for name in reversed([*done, *([current] if current and current not in done else [])]):
                try:
                    importlib.reload(sys.modules[name])
                    sys.modules[name].__dict__.update(kept.get(name) or {})
                except Exception:  # noqa: BLE001 - best effort; the caller restarts the service next
                    pass
            raise RuntimeError(f"Reloading {current} failed, the old code is back: {exc}") from exc
        state.update(code=folder.name, reloaded=sorted(set(state.get("reloaded") or []) | set(done)))
        return {**state, "reloaded": done, "order": plan["order"]}
    raise ValueError("Unknown live switch.")


# ---------------------------------------------------------------- the safe point

def _chat_titles(service: Service, cache: dict) -> dict:
    if time.monotonic() - cache.get("at", -1e9) > 60:
        try:
            listing = service.call("connected_sessions_list_command", {}, timeout=40)
            cache.update(at=time.monotonic(), sessions={s["id"]: s for s in listing.get("sessions") or [] if s.get("id")})
        except Exception:  # noqa: BLE001 - titles are a nicety; the wait itself does not depend on them
            cache.update(at=time.monotonic(), sessions=cache.get("sessions") or {})
    return cache.get("sessions") or {}


def _name_chats(sessions: dict, chats: list[dict]) -> list[dict]:
    """Give every chat a name a person recognises: its title, else how its request starts, else its app and id."""
    for chat in chats:
        title = str((sessions.get(chat["sessionId"]) or {}).get("title") or "") or str(chat.get("taskText") or "").strip()
        title = re.sub(r"^#+\s*", "", title.strip().partition("\n")[0]).strip()
        chat["title"] = title[:80] or f"{chat.get('app') or ''} chat {chat['sessionId'].rsplit(':', 1)[-1][:8]}".strip()
    return chats


def _since(started: float | None) -> str:
    if not started:
        return ""
    minutes = int(max(0, time.time() - started) // 60)
    return f" (for {minutes // 60} h {minutes % 60} min)" if minutes >= 60 else f" (for {minutes} min)"


def blockers(source: Path, port: int, service: Service, cache: dict, live_state: dict | None = None, parts: bool = False):
    """Plain words for everything a service restart would break right now. Empty means: safe to restart.
    With parts=True: (hard, resumable). Resumable reasons are chats Neyvia can stop and resume after the restart, and an
    older queued update this one replaces; hard ones (a game running, an unnamed CLI turn) are always waited for."""
    import psutil
    promote = _promote(source)
    owner = promote._port_owner(port)
    reasons, soft = [], []
    turns = promote._active_turn_children(owner)
    cache.pop("blockingTurnPid", None)
    sessions = _chat_titles(service, cache)
    database = (_service_data_root(owner, live_state) or source) / ".agent_control" / "connected_chats.sqlite3"
    rows = []
    if turns and database.is_file():
        import sqlite3
        with sqlite3.connect(database_address(database.resolve()), uri=True, timeout=3) as db:
            data_column = "data" if any(c[1] == "data" for c in db.execute("PRAGMA table_info(connected_session_runs)")) else "NULL"
            rows = [(pid, session, started) for pid, session, started, state, data in db.execute(
                f"SELECT pid, session_key, started, state, {data_column} FROM connected_session_runs WHERE state IN "
                "('queued','running','waiting_approval','waiting_input')").fetchall() if not survives_restart(state, data)]
    named = set()
    for pid, session, started in rows:
        if pid in turns:
            title = _name_chats(sessions, [{"sessionId": session}])[0]["title"]
            reasons.append(f"the chat “{title[:70]}” is working{_since(float(started or 0))}")
            soft.append(reasons[-1])
            named.add(pid)
    for pid in turns:
        if pid != owner and pid not in named:
            try:
                process = psutil.Process(pid)
                # A Mac can call Claude Code "2.1.140" or "node"; say which program it is (an older checkout cannot).
                known = getattr(promote, "_agent_program", None)
                name = known and known(process.name(), process.cmdline()) or process.name()
            except psutil.Error:
                continue
            cache["blockingTurnPid"] = pid
            reasons.append(f"a {name.removesuffix('.exe')} turn started by Neyvia is running (process {pid})")
    for folder, action in ((live_state or {}).get("playableBusy") or {}).items():
        reasons.append(f"Neyvia is {'starting' if action == 'play' else 'switching back'} the game in {Path(folder).name}")
    seen = set()
    for session in sessions.values():  # a chat whose agent switched its game build in (PLAYABLE.json busy file)
        folder = Path(str(session.get("cwd") or ""))
        if not session.get("cwd") or folder in seen or not (folder / "PLAYABLE.json").is_file():
            continue
        seen.add(folder)
        receipt = read_json(folder / "PLAYABLE.json")
        busy = receipt.get("busy") if isinstance(receipt.get("busy"), dict) else {}
        if busy.get("file"):
            value = read_json(folder / str(busy["file"])).get(str(busy.get("key") or "active"))
            if value:
                reasons.append(f"the agent in {folder.name} has the game switched to {value}")
    running = {p.info["name"].lower() for p in psutil.process_iter(["name"]) if p.info.get("name")}
    for name in sorted(GAME_PROCESSES & running):
        reasons.append(f"{name.removesuffix('.exe')} is running")
    switch = state_dir(source) / "job.json"
    job = read_json(switch) if port == PORT else {}
    if job.get("stage") in {"switching", "waiting_turns", "rolling_back"} and worker_alive(switch, job):
        reasons.append(f"an older update (release {job.get('candidate', {}).get('stamp')}) is queued to switch the service")
        soft.append(reasons[-1])
    if parts:
        return [reason for reason in reasons if reason not in soft], soft
    return reasons


# ---------------------------------------------------------------- restart now, resume the working chats after

RESUME_AFTER_S = 30  # (120 until 4 Dec: long turns never finish in the wait, it only delayed the update) chats still working after this long are stopped, and resumed by themselves after the restart
# A turn process with no chat row, or a chat that refuses to be checkpointed right now, used to hold the restart with no
# limit: 3 Dec one Apply waited 9900 s on a math chat's long step. After this long they yield like a working chat (the
# chat is stopped and told to continue; a bare turn process ends with the old service). Games and a game switched in
# still never yield. Off: NEYVIA_APPLY_HARD_WAIT_S=0 waits for them as before.
HARD_WAIT_S = float(os.environ.get("NEYVIA_APPLY_HARD_WAIT_S", "30"))


def _yields_after_wait(reason: str) -> bool:
    return " turn started by Neyvia is running" in reason or "is at a step it cannot be paused at yet" in reason
RESUME_TEXT = ("Neyvia restarted its service at {at} to apply an update (release {stamp}). That ended your turn mid-step; "
               "the update changed Neyvia itself, nothing in your workspace. Continue exactly where you left off: first check "
               "the state of what you were doing (files, processes you had started, the result of your last command), then "
               "carry on with the same task and instructions. If you were waiting for an answer or an approval, ask again.")
ACTIVE_RUNS = ("queued", "running", "waiting_approval", "waiting_input")


def resume_message(text: str, task: str | None, limit: int = 6000) -> str:
    """The resume text plus the interrupted request, quoted.

    A bare "continue where you left off" let an agent re-report finished work and end its turn without the new piece
    it had just been given (7 Dec: a dictation lane after the 23:40 restart). The request it was working on goes with it."""
    if not task or not task.strip():
        return text
    quoted = task.strip()
    if len(quoted) > limit:
        quoted = quoted[:limit] + " [...]"
    return (text + "\n\nThe request your interrupted turn was working on, quoted so none of it is lost:\n<<<\n" + quoted
            + "\n>>>\nDo not only summarise what is already done: finish every part of that request that is not done yet.")


def restart_plan(hard: list[str], soft: list[str], resume: bool, waited: float, limit: float = RESUME_AFTER_S) -> str:
    """'restart' when nothing holds it; 'resume' when only working chats (or an older queued update) hold it and it is
    time (asked, or waited `limit` seconds): they are stopped and continue after; otherwise 'wait'. A game never yields."""
    if not hard and not soft:
        return "restart"
    if not hard and (resume or waited >= limit):
        return "resume"
    return "wait"


def survives_restart(state: str, data: str | None) -> bool:
    """A running turn on Codex's detached app-server (connected_sessions/codex_host): it and the commands it runs
    keep going through a service restart and the new service follows it, so it is neither waited for nor stopped.
    A turn waiting on an approval or a question is not: the request was asked of the service being replaced."""
    try:
        return state == "running" and bool(json.loads(data or "{}").get("detachedHost"))
    except ValueError:
        return False


def begins_after_restart(info: dict, state: str, updated: float) -> bool:
    """A turn that still waits, whose agent got nothing: the next service begins it with its own message (broker.begin_waiting),
    and Night Shift, a plan or a routine begins its own. Stopped for the restart, it would be lost: there is nothing to go on
    with."""
    from .connected_sessions.runs import begins_again, never_sent
    return begins_again(info, state, updated) or (
        never_sent(info, state) and info.get("senderChannel") in {"nightshift", "chat-work", "workflow", "conductor"})


def follow_survivors(source: Path, port: int, chats: list[dict], stamp: str, wait: float = 90) -> list[dict]:
    """After the restart: each chat whose turn kept running is followed again by the new service (its run gets a new
    owner) or has ended on its own. One the new service could not follow (interrupted) is sent the continue message,
    like a stopped chat."""
    database = source / ".agent_control" / "connected_chats.sqlite3"
    import sqlite3
    pending = {chat["runId"]: dict(chat) for chat in chats}
    done, lost = [], []
    deadline = time.monotonic() + wait
    while pending and time.monotonic() < deadline:
        with sqlite3.connect(database_address(database.resolve()), uri=True, timeout=3) as db:
            rows = {run_id: (state, pid) for run_id, state, pid in db.execute(
                "SELECT run_id, state, pid FROM connected_session_runs WHERE run_id IN (" + ",".join("?" * len(pending)) + ")",
                list(pending))}
        for run_id, (state, pid) in rows.items():
            chat = pending[run_id]
            if state in ACTIVE_RUNS and pid and pid != chat.get("pid"):
                done.append({**pending.pop(run_id), "followed": True, "state": state})
            elif state in ("completed", "cancelled", "failed"):
                done.append({**pending.pop(run_id), "followed": True, "state": state})
            elif state == "interrupted":
                lost.append(pending.pop(run_id))
        if pending:
            time.sleep(1)
    done += [{**chat, "followed": False, "error": "the new service has not picked this turn up yet"} for chat in pending.values()]
    return done + [{**chat, "followed": False, **resumed} for chat, resumed in
                   zip(lost, resume_chats(port, lost, stamp, data_root=source) if lost else [])]


def working_chats(source: Path) -> list[dict]:
    """Chats with a turn Neyvia owns right now, one per chat (its newest run), with the options to resume it with:
    the running run's own, else each one from the chat's newest earlier run that recorded it (a run started without
    options still ran with the chat's model, effort and access)."""
    database = source / ".agent_control" / "connected_chats.sqlite3"
    if not database.is_file():
        return []
    import sqlite3
    from .connected_sessions.runs import GOES_ON_WHEN_ASKED
    from .danger_access import chat_mode, given
    keys = ("model", "effort", "permissionMode")
    with sqlite3.connect(database_address(database.resolve()), uri=True, timeout=3) as db:
        rows = db.execute("SELECT run_id, session_key, app, state, started, data, updated FROM connected_session_runs WHERE state IN "
                          "(?,?,?,?) ORDER BY started", ACTIVE_RUNS).fetchall()
        chats = {}
        pids = dict(db.execute("SELECT run_id, pid FROM connected_session_runs WHERE state IN (?,?,?,?)", ACTIVE_RUNS).fetchall())
        for run_id, session, app, state, started, data, updated in rows:
            chats[session] = {"sessionId": session, "runId": run_id, "app": app, "state": state, "started": started, "options": {},
                              "survives": survives_restart(state, data), "pid": pids.get(run_id)}
            info = json.loads(data or "{}")
            chats[session]["beginsAgain"] = begins_after_restart(info, state, updated)
            if info.get("senderChannel") in GOES_ON_WHEN_ASKED:
                chats[session]["work"] = info["senderChannel"]
            if isinstance(info.get("taskText"), str) and info["taskText"].strip():
                chats[session]["taskText"] = info["taskText"]
            if state == "queued" and (info.get("waiting") or {}).get("reason") == "elsewhere":
                # This turn has not reached its provider. A generic "continue" would lose the person's message.
                chats[session]["pendingMessage"] = info.get("taskText")
        for chat in chats.values():
            for (data,) in db.execute("SELECT data FROM connected_session_runs WHERE session_key=? ORDER BY rowid DESC LIMIT 20",
                                      (chat["sessionId"],)):
                try:
                    info = json.loads(data or "{}")
                except ValueError:
                    continue
                for key in keys:
                    value = chat_mode(info) if key == "permissionMode" else info.get(key)
                    if key == "permissionMode" and given(info) and not value:
                        value = "own"  # full access only by Danger mode: the message names none, and the chat has its own again
                    if value and key not in chat["options"]:
                        chat["options"][key] = value
                if len(chat["options"]) == len(keys):
                    break
            if chat["options"].get("permissionMode") == "own":
                del chat["options"]["permissionMode"]
    return list(chats.values())


def chats_to_stop(source: Path) -> list[dict]:
    """The working chats that a restart would cut off: not one that runs on without the service, begins by itself after it, or
    is a helper of a shared goal, whose own program works on beside the service."""
    return [chat for chat in working_chats(source) if not chat.get("survives") and not chat.get("beginsAgain") and chat.get("work") != "conductor"]


def supersede_old_switch(source: Path, port: int, stamp: str) -> str | None:
    """An older update still queued to switch the service would switch it back to its older release after this one;
    this newer update replaces it. Stops exactly that worker (verified by its command line) and records why."""
    import psutil
    path = state_dir(source) / "job.json"
    job = read_json(path)
    try:
        pid = int(job.get("pid") or 0)
    except (TypeError, ValueError):
        return None
    if port != PORT or job.get("stage") not in {"switching", "waiting_turns"} or not pid or not psutil.pid_exists(pid):
        return None
    try:
        process = psutil.Process(pid)
        command = " ".join(process.cmdline())
        if "grant_agent.neyvia_updates" not in command or " switch" not in command:
            return None
        process.terminate()
        try:
            process.wait(10)
        except psutil.TimeoutExpired:
            process.kill()
    except psutil.Error:
        return None
    older = (job.get("candidate") or {}).get("stamp")
    job.update(stage="failed", waitingFor=[], error=f"Replaced by the newer Apply update (release {stamp}) before it switched.",
               message=f"Replaced by the newer update {stamp}")
    save(path, job)
    return str(older or "an older release")


def _pause_refusals(service: Service, chats: list[dict], sessions: dict | None = None) -> list[str]:
    """Ask, without changing anything (the checkpoint preflight), whether each chat can be paused for the restart now.
    Returns one plain line per chat that cannot yet, with its name."""
    refused = []
    for chat in _name_chats(sessions or {}, chats):
        try:
            service.call("connected_session_checkpoint_command", {"runId": chat["runId"], "action": "preflight"}, timeout=30)
        except Exception as exc:  # noqa: BLE001 - the refusal is the answer
            why = re.sub(r"^.*?HTTP \d+:\s*", "", str(exc)).strip()
            refused.append(f"the chat “{chat['title'][:60]}” is at a step it cannot be paused at yet ({why[:160] or 'no reason given'})")
    return refused


def stop_for_restart(service: Service, chats: list[dict], source: Path, wait: float = 120) -> list[dict]:
    """Stop each working chat cleanly (its thread is kept), then wait until no run of theirs is still active
    (a Codex turn finishing its current step took 55 s live)."""
    from .owner_pause_checkpoint import checkpoint_update_chats
    # A chat that refuses a checkpoint right now is stopped plainly and sent the continue message after the restart,
    # instead of failing the whole update (4 Dec: the 409 "cannot yet be checkpointed" ended an Apply at the stop).
    ready, refused = [], []
    for chat in chats:
        try:
            service.call("connected_session_checkpoint_command", {"runId": chat["runId"], "action": "preflight"}, timeout=30)
            ready.append(chat)
        except Exception:  # noqa: BLE001 - the refusal only changes how this chat is stopped
            refused.append(chat)
    chats = checkpoint_update_chats(service, ready) + refused
    stopped = []
    for chat in chats:
        if (chat.get('continuityCheckpoint') or {}).get('managed'):
            stopped.append({**chat, 'stopped': True})
            continue
        try:
            service.call("connected_session_stop_command", {"runId": chat["runId"]}, timeout=30)  # stop is by run, send is by chat
            stopped.append({**chat, "stopped": True})
        except Exception as exc:  # noqa: BLE001 - the restart ends the turn anyway; the resume still follows
            stopped.append({**chat, "stopped": False, "stopError": str(exc)[:300]})
    ids = {chat["sessionId"] for chat in chats}
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline and ids & {chat["sessionId"] for chat in working_chats(source)}:
        time.sleep(1)
    return stopped


def _owner_stopped(chats: list[dict], root: Path | None) -> set[str]:
    """Run ids of these chats that an owner Stop reached after the restart had stopped them (runs.mark_owner_stop)."""
    import sqlite3
    found: set[str] = set()
    if root is None:
        return found
    database = Path(root) / ".agent_control" / "connected_chats.sqlite3"
    try:
        with sqlite3.connect(database_address(database.resolve()), uri=True, timeout=3) as db:
            for chat in chats:
                row = db.execute("SELECT data FROM connected_session_runs WHERE run_id=?", (str(chat.get("runId") or ""),)).fetchone()
                if row and json.loads(row[0]).get("ownerStoppedAt"):
                    found.add(chat["runId"])
    except (OSError, sqlite3.Error, ValueError):
        pass  # an unreadable store resumes as before
    return found


def resume_id(run_id):
    """One id per stopped run, so a repeated call cannot start a second turn. A chat that works through many updates is
    stopped as apply-resume-apply-resume-...; past 160 characters the service refuses the id and the chat stays stopped."""
    wanted = "apply-resume-" + run_id
    return wanted if len(wanted) <= 160 else "apply-resume-" + hashlib.sha256(run_id.encode()).hexdigest()[:40]


def resume_chats(port: int, chats: list[dict], stamp: str, tries: int = 4, pause: float = 10,
                 data_root: Path | None = None) -> list[dict]:
    """After the restart: send each stopped chat one message that continues its work, with its own options."""
    service = Service(port)  # a fresh sign-in: the old cookie belonged to the service that was replaced
    text = RESUME_TEXT.format(at=time.strftime("%H:%M"), stamp=stamp)
    from .owner_pause_checkpoint import update_resume_results
    results = update_resume_results(service, chats)
    stopped_by_owner = _owner_stopped(chats, data_root)
    for chat in chats:
        if (chat.get('continuityCheckpoint') or {}).get('managed'):
            continue
        if chat["runId"] in stopped_by_owner:
            # Someone pressed Stop on this chat after the restart stopped it: their Stop wins over the resume.
            results.append({**chat, "resumed": False, "skipped": "stopped by its owner during the update", "error": ""})
            continue
        if chat.get("work"):  # its card says that it stopped: a chat that goes on beside it would be a second agent on the same work
            results.append({**chat, "resumed": False, "skipped": "press Go on in the routine or goal it belongs to", "error": ""})
            continue
        if chat["sessionId"].startswith("new:"):
            # A first turn may bind its provider session between the checkpoint and the restart.
            # Only the durable row for this exact run can supply a replacement destination.
            import sqlite3
            resolved = None
            if data_root:
                database = Path(data_root) / ".agent_control" / "connected_chats.sqlite3"
                if database.is_file():
                    try:
                        with sqlite3.connect(database_address(database.resolve()), uri=True, timeout=3) as db:
                            resolved = db.execute("SELECT session_key FROM connected_session_runs WHERE run_id=?",
                                                  (chat["runId"],)).fetchone()
                    except sqlite3.Error as exc:
                        results.append({**chat, "title": chat.get("title") or chat["runId"], "resumed": False,
                                        "error": f"Could not read the recorded provider session: {exc}"})
                        continue
            if not resolved or not str(resolved[0]).startswith("external:"):
                results.append({**chat, "title": chat.get("title") or chat["runId"], "resumed": False,
                                "skipped": "No provider session was created for this run", "error": ""})
                continue
            chat = {**chat, "sessionId": resolved[0]}
        error = ""
        for attempt in range(tries):
            try:
                reply = service.call("connected_session_send_command", {"id": chat["sessionId"], "message": chat.get("pendingMessage") or resume_message(text, chat.get("taskText")),
                                     "requestId": resume_id(chat["runId"]), "options": chat.get("options") or {}}, timeout=120)
                run = (reply or {}).get("runId") or (reply or {}).get("run", {}).get("runId")
                if not run:
                    raise RuntimeError("Neyvia did not confirm a resumed turn.")
                if (reply.get("delivery") or {}).get("status") in {"not_sent", "unconfirmed"}:
                    # The admitted request is durable. A repeated HTTP call is safe, but cannot turn an
                    # ambiguous native-app delivery into a new send, nor should it be labelled resumed.
                    results.append({**chat, "resumed": False, "run": run, "error": reply.get("error") or "Delivery unconfirmed"})
                    break
                results.append({**chat, "resumed": True, "run": run})
                break
            except Exception as exc:  # noqa: BLE001 - the new service may still be starting its harnesses
                error = str(exc)[:400]
                service = Service(port)
                time.sleep(pause * (attempt + 1))
        else:
            results.append({**chat, "resumed": False, "error": error})
    return results


# ---------------------------------------------------------------- building a release from the tree

def _freeze_part(source: Path, part: str, backend: Path, previous: Path | None, hashes: dict, counts: dict) -> None:
    """Freeze the compared bytes. Share files and bytecode only with a matching sealed payload."""
    from concurrent.futures import ThreadPoolExecutor
    tag = sys.implementation.cache_tag
    levels: list[list[Path]] = []
    def scan(relative: Path, depth: int):
        if len(levels) <= depth:
            levels.append([])
        levels[depth].append(relative)
        try:
            folders = [entry.name for entry in os.scandir(source / relative) if entry.is_dir(follow_symlinks=False)]
        except OSError:
            return
        for name in folders:
            # .agent_control is runtime state, never service code: a chat whose folder is scripts/ keeps its live
            # history archive (an open SQLite file) there, and copying it refused the whole update (13 Nov).
            if name not in {"__pycache__", "node_modules", ".git", ".agent_control"} and (relative / name).as_posix() not in SCRIPT_PARTS_ELSEWHERE:
                scan(relative / name, depth + 1)
    scan(Path(part), 0)

    def prepare(relative: Path) -> list[tuple]:
        """Create one folder and list its files with what the live release holds for each."""
        target_folder, prior_folder = backend / relative, previous / relative if previous else None
        target_folder.mkdir(exist_ok=True)
        try:
            entries = [entry for entry in os.scandir(source / relative) if entry.is_file() and not entry.name.endswith(".pyc")]
        except OSError:
            return []
        try:
            compiled = {item.name for item in os.scandir(prior_folder / "__pycache__")} if prior_folder else set()
        except OSError:
            compiled = set()
        if entries and compiled:
            (target_folder / "__pycache__").mkdir(exist_ok=True)
        try:
            prior_entries = {item.name: item for item in os.scandir(prior_folder) if item.is_file()} if prior_folder else {}
        except FileNotFoundError:
            prior_entries = {}
        return [(relative, entry, prior_folder, prior_entries, compiled) for entry in entries]

    def put(job) -> tuple[int, str, str]:
        """One file: linked when unchanged, otherwise copied and hashed."""
        relative, entry, prior_folder, prior_entries, compiled = job
        target = backend / relative / entry.name
        info = entry.stat()
        prior = prior_entries.get(entry.name)
        known = prior.stat() if prior else None
        name = (relative / entry.name).as_posix()
        data = None
        digest = counts.get("checkout", {}).get(name)
        if digest is None:
            data = Path(entry.path).read_bytes()
            digest = _sha(data)
        share = known and hashes.get(name) == digest and known.st_size == info.st_size
        if share:
            # Frozen files may have been modified outside Apply, including with their old mtime.
            share = _sha(Path(prior.path).read_bytes()) == digest
        if share:
            try:
                os.link(prior.path, target)
            except OSError:
                pass  # Another volume: copy this source.
            else:
                pyc = f"{entry.name[:-3]}.{tag}.pyc"
                if entry.name.endswith(".py") and pyc in compiled:
                    try:
                        os.link(prior_folder / "__pycache__" / pyc, backend / relative / "__pycache__" / pyc)
                    except OSError:
                        pass  # The compiler recreates it. Never write through the source hard link.
                return 1, name, digest
        if data is None:
            data = Path(entry.path).read_bytes()
            if _sha(data) != digest:
                raise RuntimeError(f"{name} changed during Apply. Apply again.")
        target.write_bytes(data)
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        return 0, name, digest

    # Windows file system calls are slow here (~2 ms each) but overlap well on many threads.
    (backend / part).parent.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(max_workers=16) as pool:
        jobs = []
        for level in levels:  # parents exist before their children
            for found in pool.map(prepare, level):
                jobs.extend(found)
        for linked, name, digest in pool.map(put, jobs, chunksize=16):
            hashes[name] = digest
            counts["linked" if linked else "copied"] += 1
            if "files" in counts:
                counts["files"][name] = digest


# The child that proves a frozen service: it compiles the code ahead, imports the web backend (a syntax or import
# error stops the update) and checks the frozen CL manuals: one whose compiled artifact lags its source (20 Oct:
# forge) must not ship, nor a manual cache the release would not admit (every manual load then re-projects all of
# them, ~30 s); the update stops with exit 4 and names what to run.
def _compile_frozen(src: Path, previous: Path | None, frozen_files=None) -> None:
    """Reuse a compile proof only for the exact source, bytecode and interpreter that passed."""
    from concurrent.futures import ThreadPoolExecutor
    from importlib.util import MAGIC_NUMBER, cache_from_source
    import py_compile

    fingerprint = [sys.hexversion, MAGIC_NUMBER.hex(), sys.flags.optimize, 'timestamp-v1']
    prior = read_json(previous.parent / "compile-proof.json") if previous else {}
    receipts = prior.get("files") if isinstance(prior, dict) and prior.get("python") == fingerprint else None
    if not isinstance(receipts, dict):
        receipts = {}

    def check(file):
        name = file.relative_to(src).as_posix()
        source_digest = (frozen_files or {}).get("src/" + name) or _sha(file.read_bytes())
        cached = Path(cache_from_source(str(file)))
        record = receipts.get(name)
        if (isinstance(record, list) and len(record) == 2 and record[0] == source_digest
                and cached.is_file() and _sha(cached.read_bytes()) == record[1]):
            return name, record, True
        # The parallel manual checks import this release while it compiles; on Windows a reader holding a shared
        # (hard-linked) .pyc makes the atomic replace fail with WinError 5 for a moment (7 Dec Apply), so retry briefly.
        for attempt in range(20):
            try:
                py_compile.compile(str(file), doraise=True, invalidation_mode=py_compile.PycInvalidationMode.TIMESTAMP)
                break
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.25)
        return name, [source_digest, _sha(cached.read_bytes())], False

    # Timestamp bytecode keeps imports cheap. The proof above independently checks both byte streams.
    files = sorted(src.rglob("*.py"))
    with ThreadPoolExecutor(max_workers=8) as pool:
        rows = list(pool.map(check, files))
    save(src.parent.parent / "compile-proof.json", {
        "python": fingerprint, "files": {name: record for name, record, _ in rows},
        "compiled": sum(not reused for _, _, reused in rows),
    })


SERVICE_CHECK = ("import compileall, sys; sys.path.insert(0, sys.argv[1]); "
                 "ok = sys.argv[2:] == ['precompiled'] or compileall.compile_dir(sys.argv[1], quiet=1, workers=4); "
                 "import grant_agent.web_backend; from grant_agent.neyvia_manuals import stale_manuals, _compiled_manifest; "
                 "stale = stale_manuals(); cached = bool(_compiled_manifest().get('manuals')); "
                 "stale and print('Stale compiled manuals: ' + ', '.join(stale) + '. Run python scripts/cl_compile_manuals.py "
                 "in the source tree, then apply again.', file=sys.stderr); "
                 "stale or cached or print('The CL manual cache is out of date, so every manual load would take about 30 s. '"
                 "'Run python scripts/build_fixcl_manual_cache.py in the source tree, then apply again.', file=sys.stderr); "
                 "sys.exit(4 if stale or not cached else 0 if ok else 3)")


def check_frozen_routes(backend: Path, trace=False) -> dict:
    """Mandatory pre-switch parity check, using the candidate's own registry and route files."""
    code = ("import json, sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
            "from grant_agent.proofs_mod_parity import check_routes; "
            "result = check_routes(Path(sys.argv[2]), sys.argv[3]) if len(sys.argv) > 3 else check_routes(Path(sys.argv[2])); print(json.dumps(result)); "
            "sys.exit(0 if result['ok'] else 1)")
    from .worker_wall import strip_live
    env = strip_live(log=False, credentials=True)
    recorder = [str(backend / "scripts/apply_proof_inputs.py"), str(backend.parent / "routes-inputs.json"), str(backend)] if trace else []
    nested = [str(backend.parent / "registry-inputs.json")] if trace else []
    result = subprocess.run([sys.executable, "-B", *recorder, "-c", code, str(backend / "src"), str(backend), *nested],
                            cwd=backend, env=env, capture_output=True, text=True, encoding="utf-8",
                            errors="replace", timeout=180, **hidden_windows_subprocess_kwargs())
    if result.returncode:
        raise RuntimeError("The new service has missing tool routes. Run scripts/build_harness_mods.py and "
                           "scripts/build_claude_plugin_skills.py in the source, then apply again:\n" +
                           (result.stdout + result.stderr)[-6000:])
    return json.loads(result.stdout)


def _freeze_proof_support(source: Path, backend: Path, hashes: dict, counts: dict) -> None:
    """Freeze the exact extra source inputs the release's own proof bindings require, or refuse the candidate."""
    source = source.resolve()
    for name in RELEASE_PROOF_SUPPORT:
        path = source / name
        if not path.is_file() or not path.resolve().is_relative_to(source):
            raise RuntimeError(f"The source is missing its required in-project proof input: {name}")
    for name in RELEASE_PROOF_SUPPORT:
        path, target = source / name, backend / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        hashes[name] = _sha(target.read_bytes())
        counts['copied'] += 1


def _write_tracked_list(source: Path, backend: Path) -> None:
    from .git_look import run
    listed = run(source, "ls-files", "-z", "--cached", capture_output=True)
    if listed.returncode == 0 and listed.stdout:
        (backend / ".git-tracked-files").write_bytes(listed.stdout)


def build_service(source: Path, folder: Path, progress, previous: Path | None = None, known: dict | None = None,
                  engine: dict | None = None, preview=None, checkout=None) -> dict:
    """Freeze the service half from the tree, compile what changed ahead and prove it imports. Returns its hashes."""
    backend = folder / "backend"
    hashes: dict = dict(known or {})
    counts = {"linked": 0, "copied": 0, "files": {}}
    counts["checkout"] = checkout or {}
    progress("building", "Freezing the service code (unchanged files are shared with the running release)")
    for part in BACKEND_PARTS:
        if (source / part).is_dir():
            _freeze_part(source, part, backend, previous, hashes, counts)
    (backend / "scripts").mkdir(parents=True, exist_ok=True)
    # The manual cache's builder is one of the files its admission hashes: without it a release never admits its
    # compiled manuals and every manual load re-projects all of them from CL source (21 Oct: ~29 s a chat start).
    # The self-check needs cl_compile_manuals.py and gate.py: from 26 Oct releases lacked them and the self-check
    # read "failed" on every release. The whole scripts folder goes in, shared with the live release where unchanged.
    _freeze_part(source, "scripts", backend, previous, hashes, counts)
    # The self-check's web journeys (p22_*_journey.mjs) bundle the interface from web/src with esbuild; without it a
    # release's self-check failed on its first journey and read red (1 Nov). It is not part of the release's hashes:
    # the interface itself ships as web-release. Off: NEYVIA_RELEASE_WEB_SOURCE=0.
    if os.environ.get("NEYVIA_RELEASE_WEB_SOURCE", "1") != "0" and (source / "web" / "src").is_dir():
        _freeze_part(source, "web/src", backend, previous, hashes, counts)
    hashes = counts["files"]
    _freeze_proof_support(source, backend, hashes, counts)
    # Untracked scratch files ship too (an update can carry uncommitted work), but the module map counts only
    # committed files. A release has no git, so it carries the tracked list: 7 Nov ten stray scripts/_probe_*.py
    # turned the live self-check red as "module map drifted".
    _write_tracked_list(source, backend)
    if (backend / ".git-tracked-files").is_file():
        hashes[".git-tracked-files"] = _sha((backend / ".git-tracked-files").read_bytes())
    for name in RELEASE_SCRIPTS:
        if not (source / "scripts" / name).is_file():
            raise RuntimeError(f"The tree has no scripts/{name}, which the release's self-check runs.")
        if not (backend / "scripts" / name).is_file():
            raise RuntimeError(f"The release is missing scripts/{name}, which its self-check runs.")
    packaged = _promote(source).package_browser_admission(source, backend)
    if packaged.get("receipt"):
        receipt = Path(packaged["receipt"])
        hashes[receipt.relative_to(backend).as_posix()] = _sha(receipt.read_bytes())
    if engine is not None:
        engine.update({key: packaged[key] for key in ("available", "reason", "missing") if key in packaged})
    if packaged.get("missing"):
        # An optional engine whose files are gone: the update goes on without it and keeps one line about it.
        progress("building", packaged["reason"], notices=[packaged["reason"]])
    primer = backend / "docs" / "standard" / "1.1" / "primer.md"
    if not primer.is_file() or not primer.read_text(encoding="utf-8").strip():
        raise RuntimeError(f"The service is missing its CL primer: {primer}")
    progress("building", f"Compiling the changed service code ahead ({counts['copied']} files changed, {counts['linked']} shared)")
    prove_frozen(backend, incremental=True, previous=previous, preview=preview, files=hashes)
    return hashes


def prove_frozen(backend: Path, *, incremental=False, previous: Path | None = None, preview=None, files=None, run=subprocess.run, start=subprocess.Popen) -> None:
    """Prove a frozen service before it can be switched to: it compiles and imports, its manuals are not stale, and
    its own manual check passes from inside the release. Raises RuntimeError with the reason."""
    # Compiling while the old service still serves takes this work out of the downtime (SERVICE_CHECK).
    # The first step of the release's own self-check, run from inside the release: one that cannot pass it would read
    # "failed" on every start, so it is refused here with the reason instead. It reads only the frozen files, so it
    # runs beside SERVICE_CHECK, not after it (2 Nov: 51 s after a 50 s compile). Both must pass, as before; their
    # failures are reported in the same order. Off: NEYVIA_APPLY_PARALLEL_CHECKS=0 (one after the other).
    manual_check = [sys.executable, "-B", str(backend / "scripts" / "cl_compile_manuals.py"), "--check", "--manuals-only"]
    # The whole CL manual cache too, not only its compiler hashes (SERVICE_CHECK): the 15:30 release (2 Nov) shipped a
    # cache with stale manual entries and its self-check went red on start. Off: NEYVIA_APPLY_CACHE_CHECK=0.
    cache_check = [sys.executable, "-B", str(backend / "scripts" / "build_fixcl_manual_cache.py"), "--check"]
    with_cache = os.environ.get("NEYVIA_APPLY_CACHE_CHECK", "1") != "0" and (backend / "scripts" / "build_fixcl_manual_cache.py").is_file()
    parallel = os.environ.get("NEYVIA_APPLY_PARALLEL_CHECKS", "1") != "0"
    # Bind the observed reads to candidate bytes. Include membership to catch a new
    # module or manual shadowing an existing input, even when it was absent before.
    records = {}
    prior = read_json(previous.parent / "frozen-proofs.json") if previous else {}
    namespace = _sha(json.dumps(sorted(files or {})).encode())
    environment = _sha(json.dumps(sorted(os.environ.items())).encode())
    recording = files is not None

    from concurrent.futures import ThreadPoolExecutor
    external_digests = {}

    def hash_external(path):
        try:
            return _sha(Path(path).read_bytes())
        except OSError:
            return None

    def key(name, record):
        if not record.get("read") or not record.get("external"):
            return None
        external = record["external"]
        missing = external.keys() - external_digests.keys()
        if missing:
            with ThreadPoolExecutor(max_workers=12) as pool:
                external_digests.update(zip(missing, pool.map(hash_external, missing)))
        if any(external_digests[path] != digest for path, digest in external.items()):
            return None
        inputs = {path: files.get(path) for path in record["read"]}
        data = [name, namespace, environment, sys.version, inputs, external,
                files.get("scripts/apply_proof_inputs.py"), files.get("src/grant_agent/neyvia_apply.py")]
        return _sha(json.dumps(data, sort_keys=True).encode())

    def reuse(name):
        record = prior.get(name, {})
        if recording and record.get("key") and record["key"] == key(name, record):
            records[name] = dict(record, reused=True)
            return True
        return False

    def traced(name, args):
        if not recording:
            return args
        return [*args[:2], str(backend / "scripts/apply_proof_inputs.py"),
                str(backend.parent / (name + "-inputs.json")), str(backend), *args[2:]]

    skip_manual = reuse("manual")
    skip_cache = with_cache and reuse("cache")
    manual_check = traced("manual", manual_check)
    cache_check = traced("cache", cache_check)
    beside = cache = None
    try:
        if parallel:
            child_args = dict(cwd=str(backend), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                              encoding="utf-8", errors="replace", **hidden_windows_subprocess_kwargs())
            if not skip_manual:
                beside = start(manual_check, **child_args)
            if with_cache and not skip_cache:
                cache = start(cache_check, **child_args)
        compile_args = []
        if incremental:
            _compile_frozen(backend / "src", previous, files)
            compile_args.append("precompiled")
        if preview is not None:
            preview()
        if not reuse("routes"):
            if recording:
                check_frozen_routes(backend, trace=True)
            else:
                check_frozen_routes(backend)
        if not (incremental and reuse("service")):
            command = [sys.executable, "-B", "-c", SERVICE_CHECK, str(backend / "src"), *compile_args]
            result = run(traced("service", command), cwd=str(backend),
                         capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=600,
                         env={key: value for key, value in os.environ.items() if key != "PYTHONDONTWRITEBYTECODE"},
                         **hidden_windows_subprocess_kwargs())
            if result.returncode == 4:
                raise RuntimeError(result.stderr.strip().splitlines()[-1])
            if result.returncode:
                raise RuntimeError(f"The new service code does not load:\n{(result.stderr or result.stdout)[-3000:]}")
        code = 0
        if beside is not None:
            out, err = beside.communicate(timeout=600)
            code = beside.returncode
        elif not skip_manual:
            compiled = run(manual_check, cwd=str(backend), capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600, **hidden_windows_subprocess_kwargs())
            out, err, code = compiled.stdout, compiled.stderr, compiled.returncode
        if code:
            raise RuntimeError(f"The new service fails its own manual check from inside the release:\n{(out + err)[-3000:]}")
        if cache is not None:
            out, err = cache.communicate(timeout=600)
            code = cache.returncode
        elif with_cache and not skip_cache:
            cached = run(cache_check, cwd=str(backend), capture_output=True, text=True, encoding="utf-8",
                         errors="replace", timeout=600, **hidden_windows_subprocess_kwargs())
            out, err, code = cached.stdout, cached.stderr, cached.returncode
        if code:
            raise RuntimeError("The new service's CL manual cache does not match its manuals (run "
                               f"scripts/build_fixcl_manual_cache.py on the source and commit it):\n{(out + err)[-1500:]}")
        if recording:
            for name in ["routes", "manual", "service"] + (["cache"] if with_cache else []):
                if name in records:
                    continue
                record = read_json(backend.parent / (name + "-inputs.json"))
                if name == "routes":
                    nested = read_json(backend.parent / "registry-inputs.json")
                    record["read"] = sorted(set(record["read"]) | set(nested["read"]))
                    record["external"].update(nested["external"])
                # Uncatalogued frozen inputs are read separately or the proof stays uncached.
                if any(path not in files and (backend / path).is_file() for path in record["read"]):
                    record["key"] = None
                else:
                    record["key"] = key(name, record)
                records[name] = dict(record, reused=False)
            save(backend.parent / "frozen-proofs.json", records)
    finally:
        for child in (beside, cache):
            if child is not None and child.poll() is None:
                child.kill()  # this worker's own child only, never by name
                child.communicate()


def build_interface(source: Path, out: Path, progress, *, env: dict | None = None, runner=None) -> dict:
    """Bundle the interface; rebuild when the tree changed under the build. Returns the hashes it was built from."""
    node = shutil.which("node") or "node"
    for attempt in range(3):
        before = interface_hashes_of(source)
        progress("building", "Building the interface" + (" again: it changed while building" if attempt else ""))
        result = (runner or subprocess.run)([node, str(source / "scripts" / "build_interface.mjs"), str(out)], cwd=str(source),
                                env=env,
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
                                **hidden_windows_subprocess_kwargs())
        if result.returncode:
            raise RuntimeError(f"The interface does not build:\n{(result.stderr or result.stdout)[-3000:]}")
        if interface_hashes_of(source) == before:
            return before
    raise RuntimeError("The interface kept changing while it was building. Try again when the edits settle.")


def _new_release_folder(releases: Path) -> Path:
    """A fresh release folder named by the time; two builds of one Apply (interface and service) never share one."""
    releases.mkdir(parents=True, exist_ok=True)
    while True:
        folder = releases / time.strftime("%Y%m%d-%H%M%S")
        try:
            folder.mkdir()
            return folder
        except FileExistsError:
            time.sleep(1)


def build_release(source: Path, state: dict, groups: dict, progress, inputs: dict | None = None) -> Path:
    """A release holding only the changed parts; unchanged parts point at the live release's folders.

    ``inputs`` shares one Apply's reads of the tree between its builds: "tracked" (the tree's file list) and
    "checkout" (the byte hashes of the tree, a dict or a Future of one, hashed beside the build)."""
    releases = releases_dir(source)
    code = read_json(releases / str(state["code"]) / "release.json")
    web = read_json(releases / str(state.get("web")) / "release.json")
    if not code or not web:
        raise RuntimeError("The running service is not a release Neyvia knows (started from the source tree?). "
                           "Start it through the controller supervisor first.")
    folder = _new_release_folder(releases)
    stamp = folder.name
    from .neyvia_updates import source_hashes
    inputs = inputs if inputs is not None else {}
    tracked = set(inputs.get("tracked") or source_hashes(source))  # the release records the same files the tree comparison sees
    checkout_hashes = inputs.get("checkout")
    hashes = {name: digest for name, digest in (code.get("sourceHashes") or {}).items() if kind_of(name) not in {"interface"}}
    parts = {"service": (code.get("parts") or {}).get("service") or code["stamp"],
             "interface": (web.get("parts") or {}).get("interface") or web["stamp"]}
    entry, static_root = code["entry"], web["staticRoot"]
    engine: dict = {}
    try:
        if groups["service"] or groups["checks"]:
            # A shared (hard-linked) file is byte-identical to the live release's copy, whose hash that release
            # recorded; a copied file is hashed from the bytes copied. Untracked files are not compared at all.
            prior = (code.get("payloadHashes") or {}).get("backend") or code.get("sourceHashes") or {}
            previous = Path(code["entry"]).parents[1]
            if "preview_port" in inputs:
                from concurrent.futures import Future, ThreadPoolExecutor
                ready = Future()
                candidate = {"entry": str(folder / "backend/scripts/run_web_backend.py"), "staticRoot": static_root}
                (folder / "backend").mkdir()
                files = sorted(set(groups["service"] + groups["checks"]))
                with ThreadPoolExecutor(max_workers=1, thread_name_prefix="apply-preview") as pool:
                    preview = pool.submit(preview_check, source, folder, candidate, inputs["preview_port"], files,
                                          progress, inputs.get("page_checker"), ready)
                    try:
                        frozen = build_service(source, folder, progress, previous, prior, engine,
                                               preview=lambda: ready.set_result(True), checkout=checkout_hashes)
                    finally:
                        if not ready.done():
                            ready.set_result(False)
                    inputs["preview_result"] = preview.result()
            else:
                frozen = build_service(source, folder, progress, previous if previous.is_dir() else None, prior, engine)
            hashes = {name: digest for name, digest in hashes.items() if kind_of(name) not in {"service", "checks", "both"}}
            hashes.update({name: digest for name, digest in frozen.items() if name in tracked and kind_of(name) in {"service", "checks", "both"}})
            entry, parts["service"] = str(folder / "backend" / "scripts" / "run_web_backend.py"), stamp
        built = None
        if groups["interface"]:
            built = build_interface(source, folder / "web-release", progress)
            from .apply_change import keep_screens
            keep_screens(source, folder, built)
            static_root, parts["interface"] = str(folder / "web-release"), stamp
        for name, digest in (web.get("sourceHashes") or {}).items():
            if kind_of(name) in {"interface", "both"}:
                hashes[name] = digest
        if built is not None:
            hashes = {name: digest for name, digest in hashes.items() if kind_of(name) != "interface"}
            hashes.update(built)
        if checkout_hashes is None:
            checkout_hashes = _fresh_source_hashes(source, sorted(tracked))
        elif not isinstance(checkout_hashes, dict):
            checkout_hashes = checkout_hashes.result()
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    manifest = {"stamp": stamp, "entry": entry, "staticRoot": static_root, "source": str(source),
                "version": json.loads((source / "package.json").read_text(encoding="utf-8"))["version"],
                "builtAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "by": "apply", "parts": parts,
                "sourceHashes": dict(sorted(hashes.items())), "checkoutHashes": checkout_hashes}
    if engine:
        manifest["browserEngine"] = engine
    manifest["payloadHashes"] = _payload_hashes(manifest, _known_payloads(code, web))
    save(folder / "release.json", manifest)
    return folder


def rebase_interface(folder: Path, interface_release: Path) -> Path:
    """Point a service-only release at the interface another release of the same Apply built, so the service and the
    new interface are one release (they were built side by side). Returns ``folder``."""
    manifest, other = read_json(folder / "release.json"), read_json(interface_release / "release.json")
    hashes = {name: digest for name, digest in (manifest.get("sourceHashes") or {}).items() if kind_of(name) not in {"interface", "both"}}
    hashes.update({name: digest for name, digest in (other.get("sourceHashes") or {}).items() if kind_of(name) in {"interface", "both"}})
    manifest.update(staticRoot=other["staticRoot"], sourceHashes=dict(sorted(hashes.items())),
                    parts={**(manifest.get("parts") or {}), "interface": (other.get("parts") or {}).get("interface") or other["stamp"]})
    manifest["payloadHashes"] = {**(manifest.get("payloadHashes") or {}), "interface": (other.get("payloadHashes") or {}).get("interface") or {}}
    save(folder / "release.json", manifest)
    return folder


# ---------------------------------------------------------------- the apply job

def snapshot_installation(source: Path, state: dict) -> None:
    """Keep the installed bytes for the first rollback, without writing to the installation.

    Called only by an Apply worker. Status reads use the bundle's input inventory.
    The frozen copy also keeps rollback inside the normal release boundary.
    """
    installed = state.get("installed")
    if not installed:
        return
    stamp = state.get("startedFrom")
    if not STAMP.fullmatch(str(stamp or "")):
        raise ValueError("The installed copy has no valid build date. Install a current Neyvia build first.")
    folder = releases_dir(source) / stamp
    if (folder / "release.json").is_file():
        return
    root = Path(installed["backendRoot"])
    web = Path(installed["staticRoot"])
    if not (root / "src/grant_agent/__init__.py").is_file() or not (web / "index.html").is_file():
        raise ValueError("The installed copy is incomplete. Apply update left it unchanged.")
    temporary = folder.with_name(f"installed-{stamp}-{time.time_ns()}")
    temporary = temporary.resolve()
    if temporary.parent != releases_dir(source).resolve():
        raise ValueError("The installed copy must be kept inside the release folder.")
    # Claim this exact directory exclusively before entering the cleanup path.
    # A collision belongs to someone else and must never be removed.
    temporary.mkdir(parents=True, exist_ok=False)
    backend = temporary / "backend"
    try:
        for part in BACKEND_PARTS:
            if (root / part).is_dir():
                shutil.copytree(root / part, backend / part, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
        for name in ("scripts/run_web_backend.py", "scripts/build_fixcl_manual_cache.py", "scripts/cl_compile_manuals.py", "scripts/gate.py", "VERSION", *RELEASE_PROOF_SUPPORT):
            if (root / name).is_file():
                (backend / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(root / name, backend / name)
        shutil.copytree(web, temporary / "web-release")
        payload_hashes = _payload_hashes({"entry": str(backend / "scripts/run_web_backend.py"), "staticRoot": str(temporary / "web-release")})
        save(temporary / "release.json", {"stamp": stamp, "source": str(source), "by": "installed", "payloadHashes": payload_hashes,
             "entry": str(folder / "backend/scripts/run_web_backend.py"),
             "staticRoot": str(folder / "web-release"), "builtAt": installed["builtAt"],
             "sourceHashes": installed["sourceHashes"], "parts": {"service": stamp, "interface": stamp}})
        temporary.rename(folder)
    except Exception:
        if temporary.resolve().parent == releases_dir(source).resolve() and not temporary.is_symlink():
            shutil.rmtree(temporary)
        raise


def _bytes_at_start(source: Path, started: dict, names: list[str]) -> dict[str, bytes]:
    """These files as the running service started with them, or a refusal that names the ones nobody has any more."""
    from .apply_change import Refused, _Blobs, _blobs_at
    wanted, found = started["sourceHashes"], {}

    def take(name: str, data: bytes | None) -> None:
        if name not in found and data is not None and _sha(data) == wanted[name]:
            found[name] = data
    for name in names:
        try:
            take(name, (Path(started["kept"]) / name).read_bytes())
        except OSError:
            pass
    try:
        blobs = _blobs_at(source, started["commit"], [name for name in names if name not in found]) if started["commit"] else {}
        stored = _Blobs(source, [(blob, name) for name, blob in blobs.items()])
        for name, blob in blobs.items():
            take(name, stored.written.get((blob, name)))
            take(name, stored.stored.get((blob, name)))
    except Refused:
        pass  # the files it could have named are missing below
    if missing := [name for name in names if name not in found]:
        more = f" and {len(missing) - 3} more" if len(missing) > 3 else ""
        raise RuntimeError("Neyvia could not keep the version that runs now, so there would be no way back. These files changed since it "
                           f"started and their earlier content is gone: {', '.join(missing[:3])}{more}. {START_AGAIN}")
    return found


def snapshot_started(source: Path, state: dict) -> None:
    """Keep the version that runs straight from the checkout as the first release: its files as they were at its start."""
    started = state.get("started")
    if not started:
        return
    from .agent_cleanup import remove_tree
    from .neyvia_updates import _source_names
    stamp = state["startedFrom"]
    folder = releases_dir(source) / stamp
    if (folder / "release.json").is_file():
        return
    earlier = started["sourceHashes"]
    temporary = folder.with_name(f"started-{stamp}-{time.time_ns()}")
    temporary.mkdir(parents=True, exist_ok=False)
    backend = temporary / "backend"
    try:
        counts: dict = {"linked": 0, "copied": 0, "files": {}}
        for part in (*BACKEND_PARTS, "scripts"):
            if (source / part).is_dir():
                _freeze_part(source, part, backend, None, {}, counts)
        for name in RELEASE_PROOF_SUPPORT:
            if name not in counts["files"] and (source / name).is_file():
                (backend / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source / name, backend / name)
                counts["files"][name] = _sha((backend / name).read_bytes())
        frozen, listed = counts["files"], _source_names(source)
        for name in frozen.keys() & listed - earlier.keys():
            (backend / name).unlink()  # made after the start
        carried = [name for name in earlier if not name.startswith("scripts/evidence/") and kind_of(name) != "interface"
                   and (name in RELEASE_PROOF_SUPPORT or name.startswith(tuple(part + "/" for part in (*BACKEND_PARTS, "scripts"))))]
        for name, data in _bytes_at_start(source, started, [name for name in carried if frozen.get(name) != earlier[name]]).items():
            (backend / name).parent.mkdir(parents=True, exist_ok=True)
            (backend / name).write_bytes(data)
        _write_tracked_list(source, backend)
        shutil.copytree(started["staticRoot"], temporary / "web-release")
        payload_hashes = _payload_hashes({"entry": str(backend / "scripts/run_web_backend.py"), "staticRoot": str(temporary / "web-release")})
        save(temporary / "release.json", {"stamp": stamp, "source": str(source), "by": "started", "payloadHashes": payload_hashes,
             "entry": str(folder / "backend/scripts/run_web_backend.py"), "staticRoot": str(folder / "web-release"),
             "builtAt": started["builtAt"], "sourceHashes": earlier, "parts": {"service": stamp, "interface": stamp}})
        temporary.rename(folder)
    except BaseException:
        remove_tree(str(temporary))
        raise


class _PageChecker:
    """One headless Chromium for this Apply. Each request gets fresh cookies, storage and page."""
    def __init__(self, source):
        from concurrent.futures import ThreadPoolExecutor
        source = Path(_scripts_of.get("page") or source)
        self.process = subprocess.Popen([shutil.which("node") or "node", str(source / "scripts/check_live_ui.mjs"), "--worker"],
                                        cwd=source, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                        text=True, encoding="utf-8", **hidden_windows_subprocess_kwargs())
        self.reader = ThreadPoolExecutor(max_workers=1)

    def check(self, port, build, cookies):
        self.process.stdin.write(json.dumps({"port": port, "build": str(build) if build else None, "cookies": cookies}) + "\n")
        self.process.stdin.flush()
        return json.loads(self.reader.submit(self.process.stdout.readline).result(timeout=240))

    def close(self):
        try:
            self.process.stdin.close()
            self.process.wait(timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            self.process.kill()
            self.process.wait()
        finally:
            self.reader.shutdown(wait=True)
            self.process.stdout.close()


def _check_ui(source: Path, port: int, receipt: Path, build: Path | None = None, tries: int = 1, service: Service | None = None) -> dict:
    """check_live_ui.mjs: the shell renders real content and Settings opens, headless (never a window)."""
    node = shutil.which("node") or "node"
    source = Path(_scripts_of.get("page") or source)
    args = [node, str(source / "scripts" / "check_live_ui.mjs"), str(port), "--out", str(receipt), "--session-stdin"]
    # Reuse the worker's authenticated session without creating another sign-in
    # row. Cookies travel over stdin, never argv, a file, or a receipt.
    cookies = [{"name": cookie.name, "value": cookie.value, "url": service.origin,
                "httpOnly": True, "sameSite": "Strict"} for cookie in service.cookies] if service else []
    if build:
        args += ["--build", str(build)]
    result, earlier = {}, []
    for attempt in range(tries):
        if attempt:
            time.sleep(3)  # a service that just started answers its adapters a little later
        receipt.unlink(missing_ok=True)
        checker = getattr(service, "page_checker", None)
        if checker:
            try:
                result = checker.check(port, build, cookies)
                save(receipt, result)
            except (TimeoutError, OSError, ValueError):
                # If the browser worker exits, run the same real journey in a fresh process.
                checker.close()
                service.page_checker = None
                checker = None
        if not checker:
            done = subprocess.run(args, input=json.dumps(cookies), cwd=str(source), capture_output=True, text=True, encoding="utf-8", errors="replace",
                                  timeout=240, **hidden_windows_subprocess_kwargs())
            said = re.search(r"(?m)^Error: (.{1,300})", done.stderr or "")  # why it could not start, such as no browser
            result = read_json(receipt) or {"ok": False, "errors": [said[1] if said else "The app check wrote no result."]}
        if result.get("ok"):
            break
        earlier.append(result.get("errors") or [])
    if earlier:
        result["earlierAttempts"] = earlier
        save(receipt, result)
    return result


def _free_preview_port(port: int) -> int:
    """The first free port for trying an update; another chat's preview can hold the usual one."""
    import socket
    for number in range(47893, 47920):
        with socket.socket() as probe:
            if number not in {port, PORT} and probe.connect_ex(("127.0.0.1", number)):
                return number
    return 47893


def tidy_previews(folder: Path, keep: int = 3) -> int:
    """Remove the empty app copies earlier updates were tried on, except the newest few; their reports stay. Nothing did
    until 16 Dec: 185 of them, on a disk with 2 GB free. Codex downloads its plugin list in each, 23 MB in a read-only
    file that rmtree skips, so the clean-up's own delete is used."""
    from .agent_cleanup import remove_tree
    old = sorted((row for row in folder.glob("*") if re.fullmatch(r"\d{8}-\d{6}", row.name) and row.is_dir() and not row.is_symlink()),
                 key=lambda row: row.name)[:-keep or None] if folder.is_dir() else []
    for row in old:
        remove_tree(str(row))
    return len(old)


def preview_check(source: Path, folder: Path, manifest: dict, port: int, files: list[str], progress, page_checker=None, frozen_ready=None) -> dict:
    """Try before apply: start the candidate release on a preview port with its own empty state, check it there the
    way the switch will be checked (the page opens and Settings works, then health, voice, bell and chats), and stop it.
    Only a passing preview lets the switch go ahead; the running app is not touched by any of this.

    Off switch: NEYVIA_APPLY_PREVIEW=0. Port: NEYVIA_APPLY_PREVIEW_PORT (default 47893), never the live port."""
    if os.environ.get("NEYVIA_APPLY_PREVIEW", "1") == "0":
        return {"state": "off", "stamp": folder.name}
    started = time.perf_counter()
    preview = int(os.environ.get("NEYVIA_APPLY_PREVIEW_PORT", "47893"))
    if preview in {port, PORT}:
        raise RuntimeError(f"The preview port {preview} is the port being updated; set NEYVIA_APPLY_PREVIEW_PORT to a free port.")
    promote = _promote(source)
    if promote._port_owner(preview):
        raise RuntimeError(f"The preview port {preview} is already in use, so the update could not be tried first. "
                           "The running app was not changed. Free that port or set NEYVIA_APPLY_PREVIEW_PORT.")
    entry, static = manifest.get("entry"), manifest.get("staticRoot")
    if not entry or not static:
        return {"state": "skipped", "why": "this release has no complete service and interface to try on its own"}
    data = state_dir(source, port) / "preview" / folder.name
    from .agent_cleanup import remove_tree
    remove_tree(str(data))
    tidy_previews(data.parent)
    data.mkdir(parents=True)
    from .neyvia_onboarding import save_state
    save_state(data, {"dismissed": True})
    # The page check would otherwise start a dictation engine for this empty state: on the CPU, about 3 GB and
    # three minutes of full load, which made the preview's own chat list time out (6 Nov). The live engine is
    # not this preview's to start.
    (data / ".neyvia").mkdir(exist_ok=True)
    save(data / ".neyvia" / "dictation.json", {"enabled": False})
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1", "NEYVIA_PC_SERVICE_PORT": str(preview), "NEYVIA_TOOL_AUTO_UPDATE": "0", "FLUXIO_RUNTIME_AUTO_UPDATE": "0",
           "NEYVIA_COORDINATOR_AUTOSTART": "0", "FLUXIO_WATCHDOG_AUTOSTART": "0", "NEYVIA_LAYA_AUTOSTART": "0",
           "NEYVIA_NO_COMPONENT_SYNC": "1", "NEYVIA_NO_NETWORK_JOIN": "1", "FLUXIO_LOCAL_SESSION_BOOTSTRAP": "1",
           "NEYVIA_MANAGED_RUNTIME_ROOT": str(data / "runtime"), "NEYVIA_ADDONS_ROOT": str(data / "addons"),
           "NEYVIA_UI_STATE_ROOT": str(data / "ui-state"), "NEYVIA_AFTER_SWITCH_WAIT": "0",
           "NEYVIA_APPLY_PREVIEW_ROOT": str(data.resolve()), "NEYVIA_CODEX_DETACHED": "0",
           "NEYVIA_CHAT_PREWARM": "0", "NEYVIA_PLAN_LIMITS": "0"}
    # Keep the real provider adapters, but give this empty workspace its own stores.
    # Otherwise a sidebar read can enumerate the owner's chats from the host profile.
    for variable, provider in (("CODEX_HOME", "codex"), ("CLAUDE_CONFIG_DIR", "claude"), ("OPENCODE_DATA_DIR", "opencode")):
        store = data / "providers" / provider
        store.mkdir(parents=True, exist_ok=True)
        env[variable] = str(store)
    progress("checking", f"Trying the update on a preview copy first (port {preview}, its own empty state)")
    report = {"port": preview, "stamp": folder.name}
    args = [sys.executable, entry, "--root", str(data), "--host", "127.0.0.1", "--port", str(preview),
            "--static-root", static, "--skip-proof-self-check", "--skip-runtime-auto-update"]
    if frozen_ready is not None:
        if not {"scripts/run_web_backend.py", "src/grant_agent/local_provisioning.py"}.intersection(files):
            env["NEYVIA_APPLY_PRECOMPILED_PREVIEW"] = str(Path(entry).resolve().parents[1])
        # Start Python alongside freeze. No candidate module may load from a partial tree.
        bootstrap = ("import os,runpy,sys; "
                     "sys.stdin.buffer.read(1) == b'1' or sys.exit(1); "
                     "sys.argv = sys.argv[1:]; sys.path[0] = os.path.dirname(sys.argv[0]); "
                     "runpy.run_path(sys.argv[0], run_name='__main__')")
        args[1:1] = ["-c", bootstrap]
    with (data / "preview.log").open("wb") as log:
        process = subprocess.Popen(args, cwd=str(Path(entry).parents[1]), env=env,
                                   stdin=subprocess.PIPE if frozen_ready is not None else subprocess.DEVNULL,
                                   stdout=log, stderr=log, **hidden_windows_subprocess_kwargs())
    try:
        if frozen_ready is not None:
            if not frozen_ready.result(timeout=600):
                raise RuntimeError("The candidate freeze failed.")
            process.stdin.write(b"1")
            process.stdin.close()
        launch = time.perf_counter()
        report["beforeHealthSeconds"] = round(launch - started, 3)
        deadline = time.monotonic() + 240
        while not promote._healthy(preview):
            if process.poll() is not None or time.monotonic() > deadline:
                tail = (data / "preview.log").read_text(encoding="utf-8", errors="replace")[-600:]
                raise RuntimeError("The update did not start on its preview copy, so nothing was switched. "
                                   "The running app was not changed. " + " ".join(tail.split())[-400:])
            time.sleep(1)
        report["startSeconds"] = round(time.perf_counter() - launch, 1)
        # Sign in first: a new Service has no cookie until its first call, and the page check reuses its session.
        signed = Service(preview)
        signed.page_checker = page_checker
        sign_in = time.perf_counter()
        signed.sign_in()
        report["signInSeconds"] = round(time.perf_counter() - sign_in, 3)
        from .after_switch import check as after_switch_check
        from concurrent.futures import ThreadPoolExecutor
        # The page check and the service checks read the same preview and change nothing: side by side.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="neyvia-preview-checks") as beside:
            token = next(c.value for c in signed.cookies if c.name == "grand_agent_session")
            later = beside.submit(after_switch_check, preview, data, wait_for_self_check=0, session_token=token)
            page = _check_ui(source, preview, data / "interface-check.json", tries=2, service=signed)
            after = later.result()
        report["page"] = {"ok": bool(page.get("ok")), "errors": page.get("errors") or [],
                          "ms": page.get("ms"), "steps": page.get("steps", [])}
        report["serviceCheckSeconds"] = after.get("seconds")
        # The preview has no proofs of its own (skipped on purpose), so its self-check line is not counted.
        failed = [row for row in after.get("rows") or [] if row["verdict"] == "FAIL" and row["check"] != "self-check"]
        if after.get("verdict") == "unreachable":
            failed.append({"check": "service reads", "reason": after["line"]})
        report["checks"] = after.get("rows") or []
        from .change_checks import _syntax, enabled as change_checks_on
        if files and change_checks_on("NEYVIA_CHANGE_CHECKS"):
            # Only the check that can stop the switch runs here. The module map and the contract areas took 10 min
            # inside one Apply (2 Nov, 622 s) and decide nothing; change_check.py runs them before a change lands.
            parse = _syntax(files)
            report["changeCheck"] = {"line": f"{len(files)} changed files parse" if parse.get("ok") else "A changed file does not parse",
                                     "results": [{k: parse.get(k) for k in ("check", "ok", "problems", "seconds")}]}
            if parse.get("ok") is False:
                failed.append({"check": "files parse", "reason": "; ".join(parse.get("problems") or [])[:300]})
        if not page.get("ok") or failed:
            why = "; ".join((page.get("errors") or [])[:3] + [f"{row['check']}: {row['reason']}" for row in failed][:3])
            report.update(state="failed", why=why)
            raise RuntimeError("The update failed on its preview copy, so nothing was switched. The running app was not changed. " + why[:1200])
        report["state"] = "passed"
    finally:
        if process.stdin and not process.stdin.closed:
            process.stdin.close()
        stop_at = time.perf_counter()
        if process.poll() is None:
            promote._stop(process.pid, check=True)
        report["stopSeconds"] = round(time.perf_counter() - stop_at, 3)
        report["seconds"] = round(time.perf_counter() - started, 1)
        save(data.parent / f"{folder.name}.json", report)
        if report.get("state") == "passed":
            from .agent_cleanup import remove_tree
            remove_tree(str(data))  # its report stays; a failed one stays whole, to be read
    progress("checking", f"The preview copy passed in {report['seconds']:g} s: the page opened, "
             f"{sum(row['verdict'] == 'PASS' for row in report['checks'])} checks passed"
             + (f". {report['changeCheck']['line']}" if report.get("changeCheck") else ""))
    return report


def _point_supervisor(manifest: dict, port: int = PORT) -> None:
    """The release the supervisor starts if the service ever stops: the one now live."""
    save(supervisor_dir(port) / "release.json", manifest)


def changed_parts(source: Path, target: dict, state: dict) -> dict:
    """What switching to ``target`` changes, from the files both releases really hold. A release laid over another one
    can record source hashes that are not the bytes it serves (15 Dec: 215 files), so those only fill in for an old
    release without file checks."""
    releases = releases_dir(source)
    code, web = (read_json(releases / str(state.get(key)) / "release.json") for key in ("code", "web"))
    groups = compare(target.get("sourceHashes") or {}, web.get("sourceHashes") or {}, code.get("sourceHashes") or {})
    new, old = (manifest.get("payloadHashes") or {} for manifest in (target, code))
    if new.get("backend") and old.get("backend"):
        differ = sorted(name for name in new["backend"].keys() | old["backend"].keys()
                        if not name.endswith(".pyc") and new["backend"].get(name) != old["backend"].get(name))
        groups["checks"] = [name for name in differ if kind_of(name) == "checks"]
        groups["service"] = [name for name in differ if kind_of(name) in {"service", "both"}]
    if Path(target["staticRoot"]) == Path(web.get("staticRoot") or "."):
        groups["interface"] = []
    elif new.get("interface") != (web.get("payloadHashes") or {}).get("interface"):
        groups["interface"] = groups["interface"] or ["web/index.html"]
    return groups


def rollback_release(source: Path, state: dict) -> str:
    """Name the actual running code and interface, even without a release pointer."""
    code = read_json(releases_dir(source) / str(state["code"]) / "release.json")
    web = read_json(releases_dir(source) / str(state.get("web")) / "release.json")
    if state["code"] == "editable-tree" and not code:
        raise RuntimeError(state.get("startError") or "Neyvia runs straight from a folder with its source, and it did not note which files it "
                           f"started with, so there would be no way back. {START_AGAIN}")
    if not code.get("entry") or not web.get("staticRoot"):
        raise RuntimeError("Neyvia could not keep the running version for rollback. The service was left running.")
    if code.get("staticRoot") == web["staticRoot"]:
        return state["code"]
    pointed = read_json(releases_dir(source) / str(state.get("pointer")) / "release.json")
    if pointed.get("entry") == code["entry"] and pointed.get("staticRoot") == web["staticRoot"]:
        return state["pointer"]
    # Live interface switches can precede the first service restart. Neither
    # release alone describes that composition, and the pointer can be absent.
    stamp = time.strftime("%Y%m%d-%H%M%S")
    while (releases_dir(source) / stamp).exists():
        time.sleep(1)
        stamp = time.strftime("%Y%m%d-%H%M%S")
    hashes = {name: digest for name, digest in (code.get("sourceHashes") or {}).items()
              if kind_of(name) not in {"interface"}}
    hashes.update({name: digest for name, digest in (web.get("sourceHashes") or {}).items()
                   if kind_of(name) in {"interface", "both"}})
    manifest = {
        **code, "stamp": stamp, "staticRoot": web["staticRoot"], "sourceHashes": hashes,
        "by": "rollback", "parts": {"service": (code.get("parts") or {}).get("service") or state["code"],
                                    "interface": (web.get("parts") or {}).get("interface") or state["web"]}}
    # Preserve the original inventories when composing two frozen releases.
    # Rehashing here would bless a payload that changed since its build.
    manifest.pop("payloadHashes", None)
    if code.get("payloadHashes") and web.get("payloadHashes"):
        manifest["payloadHashes"] = {"backend": code["payloadHashes"]["backend"],
                                     "interface": web["payloadHashes"]["interface"]}
    save(releases_dir(source) / stamp / "release.json", manifest)
    return stamp


def worker_alive(path: Path, job: dict) -> bool:
    """Whether the worker that wrote this job record still runs. After a restart of the PC its number can belong to any
    other program, so a program that started after the record was last written is not it."""
    import psutil
    from .chat_run_control import process_replaced
    if not job.get("pid") or not psutil.pid_exists(job["pid"]):
        return False
    try:
        return process_replaced(job["pid"], 0, path.stat().st_mtime) is not True  # not told apart: it counts as running
    except OSError:
        return True


def can_roll_back(source: Path, port: int, job: dict) -> bool:
    """Whether "go back" has somewhere to go, by the same rule run() uses: the last update went live, or it changed
    nothing and the one before it is still what runs."""
    if job.get("stage") in ACTIVE:
        return False
    if job.get("stage") == "done" and job.get("result") == "applied":
        return bool((job.get("before") or {}).get("pointer"))
    undo = job.get("undo") or {}
    return bool(undo.get("to") and undo.get("from") == read_json(supervisor_dir(port) / "release.json").get("stamp")
                and (releases_dir(source) / str(undo["to"]) / "release.json").is_file())


def _starts_from_the_pointer() -> bool:
    """Whether release.json decides what starts next. Only the Windows launcher reads it: elsewhere a new start is always
    the installed program or the checkout."""
    return os.name == "nt"


def _launcher_runs(port: int) -> bool:
    """Whether the Windows launcher for this port is there to start the service by itself."""
    import psutil
    record = read_json(supervisor_dir(port) / "supervisor-ready.json")
    try:
        return abs(psutil.Process(int(record["pid"])).create_time() - float(record["startedAt"])) < 2
    except (psutil.Error, KeyError, TypeError, ValueError):
        return False


def _version_to_go_back_to(source: Path, port: int, job: dict, now: str | None) -> str | None:
    """The release from before the last update, or None. Going back is never undone here: that would bring back the
    update the person already left."""
    before, target, undo = (job.get("before") or {}).get("pointer"), job.get("target"), job.get("undo") or {}
    last = (read_json(state_dir(source, port) / "apply-history.json").get("entries") or [{}])[-1]
    if last.get("action") == "rollback" and last.get("stamp") == now:
        return None
    if job.get("action") == "rollback":
        if job.get("result") == "applied":
            return None
        return target or (undo.get("to") if undo.get("from") == now else None)  # it failed or ended halfway: finish it
    if before and now == target:
        return before  # also when the update failed, or its worker ended, and left the launcher pointed at it
    if job.get("stage") not in ACTIVE and can_roll_back(source, port, job):
        return before if job.get("result") == "applied" else undo["to"]
    return None


def roll_back_offline(port: int, tree: Path) -> tuple[bool, str]:
    """Go back while no service answers: (done, what to tell the person). ``tree`` is the checkout asked from.

    Nothing is started or stopped here. The launcher is only pointed at the release that was live before the update."""
    os.environ.setdefault("NX_MAIN_TREE", str(tree))
    pointer = supervisor_dir(port) / "release.json"
    current = read_json(pointer)
    source = Path(current.get("source") or tree)
    path = state_dir(source, port) / "apply.json"
    job = read_json(path)
    if job.get("stage") in ACTIVE and worker_alive(path, job):
        return False, "An update is still running and can bring Neyvia back by itself. Wait until it ends, then run this again if Neyvia stays away."
    held = _promote(source)._port_owner(port) is not None
    stuck = (f" The program that has port {port} does not answer. It was left running: restart the computer if Neyvia does not come back."
             if held else "")
    if not _starts_from_the_pointer():
        if not job:
            return False, ""
        return False, ("There is nothing to undo: on this computer Neyvia never starts an update again by itself. Open Neyvia and it starts "
                       "the version that is installed. Started from a source folder, it runs the files in that folder." + stuck)
    now = current.get("stamp")
    back = _version_to_go_back_to(source, port, job, now)
    if not back or back == now:
        gone = job.get("action") == "rollback" and job.get("target") == now
        return False, (f"Neyvia already went back: the next start is {now}. " if gone else "") + "There is no finished update to roll back."
    release = read_json(releases_dir(source) / str(back) / "release.json")
    if not Path(release.get("entry") or tree / "missing").is_file() or not Path(release.get("staticRoot") or tree / "missing").is_dir():
        return False, f"The version from before the update ({back}) is no longer complete on this computer, so nothing was changed. Install Neyvia again; your chats and settings stay."
    _point_supervisor(release, port)
    said = f"The next start is the version from before the update ({back})."
    save(path, {"action": "rollback", "stage": "done", "result": "applied", "message": said, "target": back, "startedAt": time.time(),
                "steps": [], "waitingFor": [], "error": "", "how": ["set for the next start while Neyvia was not running"], "undo": {}})
    history = state_dir(source, port) / "apply-history.json"
    save(history, {"entries": [*(read_json(history).get("entries") or [])[-30:], {
        "stamp": back, "at": time.time(), "how": ["set for the next start while Neyvia was not running"], "action": "rollback",
        "parts": release.get("parts") or {}}]})
    if stuck:
        return True, said + stuck
    return True, said + (" Neyvia starts by itself within a minute; if it does not, open it." if _launcher_runs(port) else
                         " Open Neyvia now. If its window starts the installed version instead, that one is without the update too.")


def protected_releases(source: Path, keep: set[str], limit: int = 4, port: int = PORT) -> set[str] | None:
    """Shared by Apply and disk guard. None means release cleanup must wait."""
    releases = releases_dir(source)
    history = read_json(state_dir(source, port) / "apply-history.json").get("entries") or []
    keep = set(keep) | {entry["stamp"] for entry in history[-limit:]}
    for other in {PORT, port}:
        keep.add(str(read_json(supervisor_dir(other) / "release.json").get("stamp")))
        # What a running service actually serves: an interface switched in place is in no pointer or history
        # (22 Oct: an apply on a scratch port pruned live's interface and live served 404). Unknown keeps everything.
        try:
            running = live(source, other)
        except Exception:  # noqa: BLE001 - a service that cannot say what it runs keeps every release
            return None
        if running.get("liveError"):
            return None
        keep |= {str(running.get(key)) for key in ("code", "web", "startedFrom") if running.get(key)}
        keep |= set(running.get("launched") or [])
        keep |= {entry["stamp"] for entry in (read_json(state_dir(source, other) / "apply-history.json").get("entries") or [])[-limit:]}
    # every test port's supervisor pointer too (22 Oct: a live apply pruned scratch 48297's interface while it was stopped,
    # so it came back from the source tree and refused the next "test on 48297 first" apply)
    keep |= {str(read_json(pointer).get("stamp")) for pointer in state_dir(source).glob("port-*/supervisor/release.json")}
    job = read_json(state_dir(source) / "job.json")
    keep |= {str(job.get("previousStamp")), str((job.get("candidate") or {}).get("stamp"))}
    for stamp in list(keep):  # a kept release keeps the parts it borrows, by name and by the paths it starts from
        manifest = read_json(releases / stamp / "release.json")
        keep |= set((manifest.get("parts") or {}).values())
        for path in (manifest.get("entry"), manifest.get("staticRoot")):
            named = re.search(rf"releases[\\/]({STAMP.pattern})[\\/]", str(path or ""))
            keep |= {named.group(1)} if named else set()
    return keep


def prune(source: Path, keep: set[str], limit: int = 4, port: int = PORT) -> list[str]:
    """Remove releases this tool built that nothing live, pointed at or recently applied still uses."""
    keep = protected_releases(source, keep, limit, port)
    if keep is None:
        return []
    releases = releases_dir(source)
    removed = []
    folders = [folder for folder in releases.iterdir() if folder.is_dir() and STAMP.fullmatch(folder.name)]
    mine = sorted(folder for folder in folders if read_json(folder / "release.json").get("by") in {"apply", "ship", "build", "started"})
    for folder in mine[:-limit]:
        if folder.name not in keep:
            shutil.rmtree(folder, ignore_errors=True)
            removed.append(folder.name)
    # A build that stopped before it was sealed leaves a stamped folder with no release.json (11 Dec: two failed
    # Applies left 015525 and 015710, about 300 MB each on a full disk). Nothing can start from one; an hour old
    # means no build is still writing it.
    for folder in folders:
        if (folder.name not in keep and folder.name not in removed and not (folder / "release.json").exists()
                and time.time() - folder.stat().st_mtime > 3600):
            shutil.rmtree(folder, ignore_errors=True)
            removed.append(folder.name)
    return removed


def run(source: Path, action: str = "apply", port: int = PORT, resume_now: bool = False, wait_only: bool = False, candidate: str | None = None,
        change: dict | None = None) -> int:
    """The worker: one apply or roll back, recorded step by step in apply.json.
    ``change`` (apply_change.freeze) ships exactly those files over the running release instead of the whole checkout.
    A restart never waits forever on chats: after RESUME_AFTER_S (or at once with resume_now, or when asked while waiting)
    the working chats are stopped, the service restarts, and each chat gets a message that continues its work."""
    if candidate and (action not in {"apply", "rollback"} or not STAMP.fullmatch(candidate)):
        raise ValueError("A candidate must be a release stamp used with apply or rollback")
    if wait_only and resume_now:
        raise ValueError("Wait-only cannot resume or interrupt chats")
    _scripts_of.clear()
    if change:
        _scripts_of["update"] = Path(__file__).resolve().parents[2]
        if os.environ.get("NEYVIA_APPLY_PREVIEW", "1") != "0" and not os.environ.get("NEYVIA_APPLY_PREVIEW_PORT"):  # a chosen port stays
            os.environ["NEYVIA_APPLY_PREVIEW_PORT"] = str(_free_preview_port(port))
    path = state_dir(source, port) / "apply.json"
    history_path = state_dir(source, port) / "apply-history.json"
    previous_job = read_json(path)
    job = {"action": action, "stage": "starting", "message": "Starting", "pid": os.getpid(), "startedAt": time.time(),
           "steps": [], "waitingFor": [], "error": "", "result": ""}
    # An update that changed nothing (nothing to do, refused, rolled back) leaves the last one that did to go back from.
    applied = previous_job.get("result") == "applied"
    job["undo"] = ({"from": previous_job.get("target"), "to": (previous_job.get("before") or {}).get("pointer")} if applied
                   else previous_job.get("undo") or {})
    if change:
        job["ship"] = {key: change.get(key) for key in ("id", "title", "tree", "base", "tip")}
    if candidate:
        job.update({key: previous_job[key] for key in ("readyStamp", "retryCheckoutHashes", "retryLive") if key in previous_job})
    clock = time.perf_counter()
    import threading
    progress_lock = threading.Lock()  # the interface and the service build side by side and both report

    def progress(stage, message, **fields):
        with progress_lock:
            job["steps"].append({"stage": stage, "message": message, "atMs": round((time.perf_counter() - clock) * 1000)})
            job.update(stage=stage, message=message, **fields)
            save(path, job)
        if stage in {"done", "failed"}:  # every finished job, with its timings: the record the speed numbers come from
            try:
                with open(state_dir(source, port) / "apply-runs.jsonl", "a", encoding="utf-8") as runs:
                    runs.write(json.dumps({key: value for key, value in job.items() if key != "changes"} | {
                        "counts": (job.get("changes") or {}).get("counts")}, ensure_ascii=False) + "\n")
            except OSError:
                pass

    save(path, job)
    service = Service(port)
    cache: dict = {}
    data_root = source
    promote = _promote(source)
    switched_web = False
    how_first: list[str] = []

    def switch_interface(built: Path, manifest: dict) -> None:
        nonlocal switched_web
        which = "previous" if action == "rollback" else "new"
        progress("checking", f"Checking the {which} interface against the running service")
        # Two tries: a busy PC can take longer than one try allows; a real failure fails both (1 Nov stops).
        check = _check_ui(source, port, built / "interface-check.json", Path(manifest["staticRoot"]), tries=2, service=service)
        if not check.get("ok"):
            raise RuntimeError("The new interface did not start, so nothing was switched: " + "; ".join(check.get("errors") or [])[:1500])
        progress("switching", f"Switching to the {which} interface")
        service.call("neyvia_update_live_command", {"op": "web", "stamp": built.name})
        switched_web = True

    stopped: list[dict] = []
    survivors: list[dict] = []
    retry_selected = False
    retry_checked = False

    def follow_kept(stamp: str) -> None:
        """Check, once, that the service now serving follows every chat whose turn ran on through the restart."""
        if not survivors or job.get("kept"):
            return
        progress("resuming", f"Checking that {len(survivors)} chat(s) kept running through the restart")
        followed = follow_survivors(data_root, port, survivors, stamp)
        job["kept"] = followed
        ok = [chat["title"] for chat in followed if chat.get("followed")]
        sent = [chat["title"] for chat in followed if not chat.get("followed") and chat.get("resumed")]
        other = [f"“{chat['title'][:50]}” ({str(chat.get('error', ''))[:120]})" for chat in followed
                 if not chat.get("followed") and not chat.get("resumed")]
        if ok:
            how.append(f"{len(ok)} chat(s) kept running through the restart: " + ", ".join(f"“{title[:50]}”" for title in ok))
        if sent:
            how.append("lost their turn in the restart and were told to continue: " + ", ".join(f"“{title[:50]}”" for title in sent))
        if other:
            how.append("check these chats: " + "; ".join(other))

    def resume_stopped(stamp: str) -> None:
        """Send every chat stopped for the restart its continue message, once, on whichever release now serves."""
        if not stopped or (job.get("resume") or {}).get("state") in {"resumed", "failed"}:
            return
        progress("resuming", f"Resuming {len(stopped)} chat(s) where they left off")
        resumed = resume_chats(port, stopped, stamp, data_root=source)
        job["resume"] = {"target": stamp, "chats": resumed,
                         "state": "resumed" if all(chat.get("resumed") or chat.get("skipped") for chat in resumed) else
                                  "resuming" if any(chat.get("continuityPending") for chat in resumed) else "failed"}
        save(state_dir(source, port) / "resume.json", job["resume"] | {"at": time.time()})
        ok = [chat["title"] for chat in resumed if chat.get("resumed")]
        failed = [f"“{chat['title'][:50]}” ({chat.get('error', '')[:120]})" for chat in resumed if not chat.get("resumed") and not chat.get("continuityPending") and not chat.get("skipped")]
        for chat in resumed:
            if chat.get("skipped"):
                how.append(f"Skipped {chat['title']} ({chat['skipped']})")
        if ok:
            how.append(f"resumed {len(ok)} chat(s): " + ", ".join(f"“{title[:50]}”" for title in ok))
        later = [f"“{chat['title'][:50]}”" for chat in resumed if chat.get("continuityPending")]
        if later:
            how.append("still picking up where they stopped: " + ", ".join(later))
        if failed:
            how.append("did not continue by themselves, so open each one and tell it to continue: " + "; ".join(failed))

    try:
        progress("comparing", "Comparing your files with the running app")
        state = live(source, port, service)
        data_root = Path(state.get("dataRoot") or source)
        checkout_at_start = _fresh_source_hashes(source) if action == "rollback" and not candidate else None
        if candidate:
            allowed_results = {"restart_needed", "ready"} if wait_only else {"restart_needed"}
            if (previous_job.get("readyStamp") != candidate or previous_job.get("result") not in allowed_results
                    or previous_job.get("stage") != "done" or previous_job.get("action") != action):
                raise ValueError("There is no prepared service update to retry. Refresh Updates.")
            retry_selected = True
            progress("checking", "Checking the prepared update before restarting")
            _verify_retry(source, previous_job, state)
            # The payload scan can take a while. Reobserve the service before
            # admitting any switch, without repeating that scan.
            _retry_target(source, previous_job, live(source, port, service))
            retry_checked = True
        if state.get("installed"):
            progress("comparing", "Keeping the installed version so it can be restored")
            snapshot_installation(source, state)
        patience = time.monotonic() + 180
        while state.get("starting") and time.monotonic() < patience:
            progress("comparing", "Neyvia has just started and is still noting the files it started with")
            time.sleep(2)
            state = live(source, port, service)
        if state.get("started"):
            progress("comparing", "Keeping the version that runs now so it can be restored")
            snapshot_started(source, state)
        job["before"] = {"code": state["code"], "web": state.get("web"), "pointer": rollback_release(source, state)}
        if action == "rollback" and not candidate:
            target_stamp = job["undo"].get("to") if applied or job["undo"].get("from") == state.get("pointer") else None
            if not target_stamp:
                raise RuntimeError("There is no earlier update to go back to.")
            folder = releases_dir(source) / target_stamp
            target = read_json(folder / "release.json")
            if not target:
                raise RuntimeError(f"The earlier release {target_stamp} is no longer on this PC.")
            groups = changed_parts(source, target, state)
        elif candidate:
            folder = releases_dir(source) / candidate
            target = read_json(folder / "release.json")
            groups = changed_parts(source, target, state)
            progress("checking", f"Using prepared candidate {candidate}")
        elif change:
            from . import apply_change
            shipped = apply_change.prepare(source, change, state, port, job, progress, lambda: live(source, port, service))
            if shipped is None:
                progress("done", "Nothing to do: the running app already has all of it.", result="nothing", totalSeconds=round(time.perf_counter() - clock, 1))
                return 0
            folder, state = shipped
            target = read_json(folder / "release.json")
            job["before"] = {"code": state["code"], "web": state.get("web"), "pointer": rollback_release(source, state)}
            groups = changed_parts(source, target, state)
            job["changes"] = {kind: files[:200] for kind, files in groups.items()} | {"counts": {k: len(v) for k, v in groups.items()}}
        else:
            tree = _fresh_source_hashes(source)
            groups = pending(source, port, tree, state)["groups"]
            from .apply_change import stop_if_running_only
            stop_if_running_only(source, state, groups)
            job["changes"] = {kind: files[:200] for kind, files in groups.items()} | {"counts": {k: len(v) for k, v in groups.items()}}
            if not (groups["interface"] or groups["service"] or groups["checks"]):
                progress("done", "Everything you changed is already live.", result="nothing", totalSeconds=round(time.perf_counter() - clock, 1))
                return 0
            # The tree is listed once and its bytes hashed once, beside the builds, for every release this Apply makes
            # (9 Nov: three listings and two full hashings, about 45 s of each Apply).
            from concurrent.futures import ThreadPoolExecutor
            inputs = {"tracked": set(tree), "checkout": tree}
            if (source / "scripts/check_live_ui.mjs").is_file() and not wait_only:
                service.page_checker = _PageChecker(source)
                inputs["page_checker"] = service.page_checker
            if groups["interface"] and (groups["service"] or groups["checks"]) and "web" in set(state.get("supports") or []):
                # The interface goes live first: it needs no restart, so it should not wait for the service. Both are
                # built side by side (9 Nov: one after the other took a minute more). The new interface is checked
                # against the running service before it is served (switch_interface); the preview copy of the whole
                # update below tries both together, so the interface alone gets no preview copy of its own.
                with ThreadPoolExecutor(max_workers=1, thread_name_prefix="neyvia-apply-service") as beside:
                    service_build = beside.submit(build_release, source, state, {**groups, "interface": []}, progress, inputs)
                    try:
                        first = build_release(source, state, {**groups, "service": [], "checks": []}, progress, inputs)
                        try:
                            switch_interface(first, read_json(first / "release.json"))
                        except RuntimeError as exc:
                            # It may need the service change it ships with (6 Nov: the chat list was too slow on the old
                            # code). Both are tried together on the preview copy; only that one can stop the update.
                            job["interfaceFirst"] = str(exc)[:400]
                            progress("checking", "The new interface did not pass on the running service code, so it is tried together with the service change")
                        else:
                            how_first.append("new interface served")
                            state = {**state, "web": first.name}
                    finally:
                        folder = service_build.result()  # waits for it either way; its failure stops the update
                folder = rebase_interface(folder, first)
                if switched_web:
                    groups = {**groups, "interface": []}
            else:
                if (not wait_only and not groups["interface"] and groups["service"]
                        and os.environ.get("NEYVIA_APPLY_PREVIEW") != "0"
                        and os.environ.get("NEYVIA_APPLY_PARALLEL_CHECKS") != "0"):
                    inputs["preview_port"] = port
                folder = build_release(source, state, groups, progress, inputs)
                if "preview_result" in inputs:
                    job["preview"] = inputs["preview_result"]
            target = read_json(folder / "release.json")
        job["target"] = folder.name
        if action == "apply" and not wait_only and (job.get("preview") or {}).get("stamp") != folder.name:
            job["preview"] = preview_check(source, folder, target, port, sorted({name for part in groups.values() for name in part}), progress)
        live_web = read_json(releases_dir(source) / str(state.get("web")) / "release.json").get("staticRoot", "")
        web_changes = bool(groups["interface"]) and Path(target["staticRoot"]).resolve() != Path(live_web or ".").resolve()
        supports = set(state.get("supports") or [])
        how, restart_reason = list(how_first), ""
        if wait_only and groups["service"]:
            restart_reason = "service changes are waiting for working chats; interface changes need no restart"
        if web_changes:  # even --wait-only can switch a checked interface without interrupting a chat
            if "web" in supports:
                try:
                    switch_interface(folder, target)
                    how.append("previous interface served" if action == "rollback" else "new interface served")
                except RuntimeError:
                    if switched_web or not (change and groups["service"]):
                        raise
                    # Both halves passed together on the preview copy; these screens need the service change.
                    restart_reason = "the new screens need the new service code"
            else:
                restart_reason = "the running service is older than live interface switches"
        # A shipped release with only scripts or check files new asks for a reload of nothing: the service then names it
        # as the release it runs, so the next change starts from it.
        new_service = groups["service"] or change and Path(target["entry"]).is_relative_to(folder)
        if new_service and not restart_reason:
            if "reload" in supports:
                progress("reloading", f"Reloading {len(groups['service'])} changed service file(s) in place, if they can be")
                try:
                    reply = service.call("neyvia_update_live_command", {"op": "reload", "stamp": folder.name, "files": groups["service"]}, timeout=120)
                except (TimeoutError, OSError):
                    # 13 Nov: a service stuck in a long call never answered the reload and the update gave up;
                    # a service that cannot answer is the one that most needs the restart.
                    reply = {"reloaded": False, "why": "the running service did not answer the reload in time"}
                if reply.get("reloaded") is False:
                    restart_reason = reply.get("why") or "a change cannot be reloaded in place"
                else:
                    done = [name.removeprefix("grant_agent.") for name in reply.get("reloaded") or []]
                    how.append("reloaded " + ", ".join(done) + " in place" if done else
                               "new service code ready (none of it was in use yet, so it loads when first needed)")
            else:
                restart_reason = "the running service is older than live reloads"
        if restart_reason:
            # A pointer is not a launcher. Confirm this before stopping chats,
            # waiting for a restart or changing the supervisor's rollback target.
            try:
                promote.prepare_restart(port, supervisor_dir(port))
            except promote.RestartNeeded as exc:
                progress("done", str(exc), result="restart_needed", readyStamp=folder.name,
                         retryCheckoutHashes=(previous_job.get("retryCheckoutHashes") if candidate else
                                              target.get("checkoutHashes") if action == "apply" else checkout_at_start),
                         retryLive=_retry_live_identity(state),
                         restartReason=restart_reason)
                return 2
            cancel = state_dir(source, port) / "apply-cancel"
            resume_flag = state_dir(source, port) / "apply-resume-now"
            cancel.unlink(missing_ok=True)
            waited_from, resume = time.monotonic(), resume_now
            while True:
                if resume_flag.is_file() and not wait_only:
                    resume_flag.unlink(missing_ok=True)
                    resume = True
                if cancel.is_file():
                    cancel.unlink(missing_ok=True)
                    raise RuntimeError("Stopped waiting, as asked. The service changes go live with the next Apply update.")
                hard, soft = blockers(source, port, service, cache, live(source, port, service), parts=True)
                if wait_only and port == PORT:
                    soft += ["active chat " + chat["sessionId"] for chat in working_chats(data_root)]
                elapsed_wait = time.monotonic() - waited_from
                if wait_only and (hard or soft) and elapsed_wait >= 7200:
                    progress("done", "Candidate ready; active chats were left running. Apply update when they finish.",
                             result="ready", readyStamp=folder.name, waitingFor=hard + soft,
                             retryCheckoutHashes=(previous_job.get("retryCheckoutHashes") if candidate else
                                                  target.get("checkoutHashes") if action == "apply" else checkout_at_start),
                             retryLive=_retry_live_identity(state))
                    return 0
                overdue = HARD_WAIT_S > 0 and elapsed_wait >= HARD_WAIT_S and not wait_only
                if overdue:
                    soft += [reason for reason in hard if _yields_after_wait(reason)]
                    hard = [reason for reason in hard if not _yields_after_wait(reason)]
                plan = ("wait" if hard or soft else "restart") if wait_only else restart_plan(hard, soft, resume, elapsed_wait)
                if plan != "wait" and not wait_only and not overdue:
                    # A chat that cannot be paused safely right now (mid tool call, waiting on approval) is waited for,
                    # not a reason to stop the update: 9 Nov the checkpoint refusal failed the whole Apply.
                    refused = _pause_refusals(service, chats_to_stop(data_root), _chat_titles(service, cache))
                    if refused:
                        hard, plan = hard + refused, "wait"
                if plan != "wait":
                    resume = plan == "resume"
                    break
                left = max(0, round(RESUME_AFTER_S - (time.monotonic() - waited_from)))
                job["waitingFor"] = hard + soft
                progress("waiting", "Waiting to restart the service: " + "; ".join(hard + soft) + ". "
                         + ("The new interface is already live. " if switched_web else "")
                         + (f"Working chats are stopped and resumed by themselves after the restart in {left} s. " if soft and not hard and not wait_only else "")
                         + "Everything keeps working meanwhile.", restartReason=restart_reason, resumeIn=left if soft and not hard and not wait_only else None)
                if turn_pid := cache.get("blockingTurnPid"):
                    import psutil
                    try:
                        psutil.Process(turn_pid).wait(timeout=1)
                    except (psutil.NoSuchProcess, psutil.TimeoutExpired):
                        pass
                else:
                    for _ in range(10):
                        if cancel.is_file() or (resume_flag.is_file() and not wait_only):
                            break
                        time.sleep(1)
            job["waitingFor"] = []
            if resume:
                older = supersede_old_switch(source, port, folder.name)
                if older:
                    progress("restarting", f"Replaced the older queued update (release {older}); this one switches instead")
            if not wait_only:
                # Re-read immediately before stopping: a chat can begin while the release is built.
                chats = chats_to_stop(data_root)
                if chats:
                    _name_chats(_chat_titles(service, {}), chats)
                    names = ", ".join(f"“{chat['title'][:60]}”" for chat in chats)
                    progress("restarting", f"Stopping {len(chats)} working chat(s) for the restart: {names}. They continue by themselves after it.")
                    stopped = stop_for_restart(service, chats, data_root)
                    job["resume"] = {"target": folder.name, "chats": stopped, "state": "stopped"}
                    save(state_dir(source, port) / "resume.json", job["resume"] | {"at": time.time()})
            survivors[:] = [chat for chat in working_chats(data_root) if chat.get("survives")]
            if survivors:
                _name_chats(_chat_titles(service, {}), survivors)
                progress("restarting", f"{len(survivors)} working chat(s) keep running through the restart, with the commands they "
                         "started: " + ", ".join(f"“{chat['title'][:60]}”" for chat in survivors))
            progress("restarting", f"Restarting the service because {restart_reason}; open windows reconnect by themselves")
            labels = {"switched": "Service restarted", "waiting_turns": "A chat started a turn; waiting for it",
                      "rolling_back": "The service switch failed; restoring the previous service",
                      "failed": "The service switch failed"}
            result = promote.serve(folder, port=port, state_dir=supervisor_dir(port), report=lambda stage, fields: progress(
                "rolling_back" if stage == "rolling_back" else "restarting", labels.get(stage, "Restart failed"),
                **{k: v for k, v in fields.items() if k in {"error", "rollback"}}),
                previous_manifest=read_json(releases_dir(source) / job["before"]["pointer"] / "release.json"))
            if result:
                prior = job["before"]["pointer"]
                if result == 4:
                    resume_stopped(prior)
                    progress("done", "Restart needed. The service launcher was not ready. The running app was left running.",
                             result="restart_needed", readyStamp=folder.name,
                             retryCheckoutHashes=(previous_job.get("retryCheckoutHashes") if candidate else
                                                  target.get("checkoutHashes") if action == "apply" else checkout_at_start),
                             retryLive=_retry_live_identity(state))
                    return 2
                restored = job.get("rollback") == "restored"
                if restored:
                    resume_stopped(prior)
                    follow_kept(prior)
                outcome = "The previous service was restored." if restored else "The previous service could not be restored. Reopen Neyvia to start it."
                raise RuntimeError(f"The service switch failed. {outcome} {job.get('error', '')}")
            how.append("service restarted")
            job["serviceChanged"] = True
        else:
            _point_supervisor(target, port)
        progress("verifying", "Checking the running app")
        check = _check_ui(source, port, folder / "live-check.json", tries=5 if restart_reason else 1, service=service)
        if not check.get("ok"):
            progress("rolling_back", "The running app failed its check; going back")
            back = releases_dir(source) / str(job["before"]["pointer"])
            if restart_reason:
                rollback_result = promote.serve(back, port=port, state_dir=supervisor_dir(port))
                if rollback_result:
                    job["rollback"] = "unhealthy"
                    raise RuntimeError("The app failed its check and the previous service could not be restored. Reopen Neyvia to start it.")
                job["rollback"] = "restored"
                resume_stopped(str(job["before"]["pointer"]))
                follow_kept(str(job["before"]["pointer"]))
            else:
                if switched_web:
                    service.call("neyvia_update_live_command", {"op": "web", "stamp": str(job["before"]["web"])})
                if groups["service"]:
                    service.call("neyvia_update_live_command", {"op": "reload", "stamp": str(job["before"]["code"]), "files": groups["service"]}, timeout=120)
                _point_supervisor(read_json(back / "release.json"), port)
            raise RuntimeError("After the switch the app failed its check (" + "; ".join(check.get("errors") or [])[:1500] + "); it was switched back.")
        resume_stopped(folder.name)
        follow_kept(folder.name)
        entries = (read_json(history_path).get("entries") or [])[-30:]
        entries.append({"stamp": folder.name, "at": time.time(), "how": how, "action": action, "parts": target.get("parts") or {},
                        "seconds": round(time.perf_counter() - clock, 1)})
        save(history_path, {"entries": entries})
        seconds = round(time.perf_counter() - clock, 1)
        # The check after every switch (voice, bell, chats, self-check) runs once the update reports done (in the
        # finally below): it reports, it does not switch back, since the page check above already proved the app
        # opens. Waiting for it kept the update "running" for up to 280 s and the Apply button busy (9 Nov).
        from .after_switch import enabled as after_switch_enabled
        late = {"afterSwitch": {"verdict": "running", "line": "", "rows": []}} if not wait_only and after_switch_enabled() else {}
        progress("done", ("Rolled back" if action == "rollback" else "Applied") + f" in {seconds:g} s: " + "; ".join(how) + ".",
                 result="applied", how=how, totalSeconds=seconds, **late)
        # Old releases are removed after the job reports done: deleting thousands of files is nobody's wait.
        try:
            job["pruned"] = [] if wait_only else prune(source, {folder.name, str(job["before"]["code"]), str(job["before"]["web"]), str(job["before"]["pointer"]),
                                           str(state.get("startedFrom"))}, port=port)
            save(path, job)
        except OSError:
            pass
        # The service switch succeeded even when its separate chat continuation
        # failed. Keep its history and rollback eligibility, but fail the CLI.
        return 1 if (job.get("resume") or {}).get("state") == "failed" else 0
    except Exception as exc:  # noqa: BLE001 - the job records the real error for the person
        job["waitingFor"] = []
        if retry_selected and not retry_checked and job.get("readyStamp") and not (isinstance(exc, RetryRefused) and exc.invalid_release):
            progress("done", "The prepared update was kept. " + str(exc), result=previous_job["result"],
                     readyStamp=candidate, retryCheckoutHashes=previous_job.get("retryCheckoutHashes"),
                     retryLive=previous_job.get("retryLive"), error=str(exc),
                     totalSeconds=round(time.perf_counter() - clock, 1))
            return 1
        if isinstance(exc, RetryRefused) and exc.invalid_release:
            for key in ("readyStamp", "retryCheckoutHashes", "retryLive"):
                job.pop(key, None)
        try:  # a chat stopped for the restart is never left stopped: it continues on whatever serves now
            resume_stopped(str((job.get("before") or {}).get("pointer") or "the running release"))
        except Exception:  # noqa: BLE001 - the original failure is what the person needs to read
            pass
        note = ("" if job.get("rollback") in {"restored", "unhealthy"} else
                " The service updated; check the chat resume result." if job.get("serviceChanged") else
                " The new interface stays live." if switched_web else " The running app was not changed.")
        progress("failed", "The update stopped." + ("" if "switched back" in str(exc) or "went back" in str(exc) else note),
                 error=str(exc)[:4000], totalSeconds=round(time.perf_counter() - clock, 1))
        return 1
    finally:
        if getattr(service, "page_checker", None):
            service.page_checker.close()
        # Apply is complete and visible to the UI/CLI before a cold native build.
        # This detached worker can keep building without blocking other updates.
        # Off switch NEYVIA_APPLY_DESKTOP_BUILD=0: a scratch or test service has no desktop window to restart, and the
        # cold release build is tens of minutes of every core (2 Nov, scratch 48418).
        if action == "apply" and not candidate and not change and job.get("stage") == "done" and job.get("result") in {"applied", "nothing"} \
                and os.environ.get("NEYVIA_APPLY_DESKTOP_BUILD", "1") != "0":
            try:
                from . import neyvia_desktop_update as desktop
                job["desktop"] = desktop.prepare_after_apply(source, port)
            except Exception:  # the completed service/interface update must stay completed
                job["desktop"] = {"building": False, "error": "The desktop build could not start. Your other updates were kept. Apply update again."}
            try:
                latest = read_json(path)
                if latest.get("startedAt") == job["startedAt"]:
                    save(path, latest | {"desktop": job["desktop"]})
            except OSError:
                pass
        if (job.get("afterSwitch") or {}).get("verdict") == "running":
            # The check after the switch, in plain words; a red line says what to do. It lands on this job's record
            # only while that is still the newest job (another Apply may have started meanwhile).
            # A self-check still running is not waited for: the line says so and a hidden helper adds its verdict to
            # this job when it ends (after_switch.follow, up to 30 min; 13 Nov: a busy PC's self-check ran its full
            # 600 s). Off: NEYVIA_AFTER_SWITCH_FOLLOW=0 waits up to NEYVIA_AFTER_SWITCH_WAIT as before.
            from .after_switch import (check as after_switch_check, follow_wanted, self_check_running, start_follow,
                                       STILL_RUNNING)
            following = follow_wanted()
            try:
                after = after_switch_check(port, data_root, wait_for_self_check=0 if following else None)
                if following and self_check_running(after):
                    after = {**after, "line": after["line"] + STILL_RUNNING, "following": True}
            except Exception as exc:  # noqa: BLE001 - a broken check must not undo a finished switch
                after = {"verdict": "error", "line": f"The check after the switch could not run: {exc}", "rows": []}
            try:
                latest = read_json(path)
                if latest.get("startedAt") == job["startedAt"]:
                    save(path, latest | {"afterSwitch": after, "message": str(latest.get("message") or "")
                                         + (" " + after["line"] if after.get("line") else "")})
                    if after.get("following"):
                        try:
                            pid = start_follow(port, data_root, path, job["startedAt"])
                            latest = read_json(path)
                            if latest.get("startedAt") == job["startedAt"] and isinstance(latest.get("afterSwitch"), dict):
                                latest["afterSwitch"]["followPid"] = pid
                                save(path, latest)
                        except Exception:  # noqa: BLE001 - the switch stays finished; the line already says it is running
                            pass
            except OSError:
                pass


# ---------------------------------------------------------------- starting the job (button and command line)

@contextmanager
def one_at_a_time(source: Path, port: int):
    """Held by the worker for its whole run: two updates of one app never overlap, whoever started them. The system
    lets go of it when the worker ends, however it ends."""
    from .harness_jobs import _exclusive_job_lock
    path = state_dir(source, port) / "apply.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    with _exclusive_job_lock(path.with_name("apply-worker"), timeout_seconds=6 * 3600, long_lived=True):
        while True:  # a worker older than this lock holds only its job record
            job = read_json(path)
            if job.get("stage") not in ACTIVE or job.get("pid") == os.getpid() or not worker_alive(path, job):
                break
            time.sleep(2)
        yield


def start_detached(source: Path, action: str, port: int = PORT, resume_chats: bool = False, wait_only: bool = False, candidate: str | None = None,
                   change: dict | None = None) -> int:
    """Start the worker outside every process tree (it must outlive a service restart), with no window.

    It runs the checkout's own update code, except for a shipped change and for a checkout whose code is older than the
    check that keeps it from taking shipped code out of the app: then this process's own code does the work."""
    python = Path(sys.executable)
    windowless = python.with_name("pythonw.exe")
    worker = windowless if windowless.is_file() else python
    log = state_dir(source, port) / f"apply-{action}.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    code = source if not change and (source / "src/grant_agent/apply_change.py").is_file() else Path(__file__).resolve().parents[2]
    named = ["--source", str(source)] if code != source else []
    if change:
        spec = state_dir(source, port) / f"ship-{change['id']}.json"
        save(spec, change)
        named += ["--change", str(spec)]
    script = code / "scripts" / "apply_update.py"
    arguments = [str(worker), str(script), "worker", action, "--port", str(port), "--log", str(log), *named,
                 *(["--resume-chats"] if resume_chats else []), *(["--wait-only"] if wait_only else []), *(["--candidate", candidate] if candidate else [])]
    if os.name != "nt":
        # The first process ends at once, so the worker belongs to the system, not to the service it may restart.
        # Windows gives this worker the person's own environment. Here it would inherit the service's, which names the
        # folder and address of the live chats: the update's checks and its preview copy must never find those.
        from .worker_wall import points_at_live
        env = {name: value for name, value in os.environ.items() if name == "NX_MAIN_TREE" or not points_at_live(name)}
        relay = ("import subprocess, sys\nwith open(sys.argv[1], 'ab') as log:\n    print(subprocess.Popen(sys.argv[2:], "
                 "stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True).pid)")
        result = subprocess.run([str(python), "-I", "-c", relay, str(log), *arguments], cwd=str(source), env=env, capture_output=True,
                                text=True, encoding="utf-8", errors="replace", timeout=60)
        if result.returncode or not result.stdout.strip().isdigit():
            raise RuntimeError(f"The update could not start: {(result.stderr or result.stdout).strip()[-600:]}")
        return int(result.stdout.strip())
    command = subprocess.list2cmdline(arguments)
    launch = ("$s = New-CimInstance -ClassName Win32_ProcessStartup -ClientOnly -Property @{ShowWindow=[uint16]0}; "
              f"$r = Invoke-CimMethod -ClassName Win32_Process -MethodName Create -Arguments @{{CommandLine={quote(command)}; "
              f"CurrentDirectory={quote(source)}; ProcessStartupInformation=$s}}; "
              "if ($r.ReturnValue -ne 0) { throw \"Win32_Process.Create returned $($r.ReturnValue)\" }; $r.ProcessId")
    result = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", launch], capture_output=True, text=True, encoding="utf-8", errors="console",
                            timeout=60, **hidden_windows_subprocess_kwargs())
    if result.returncode or not result.stdout.strip().isdigit():
        raise RuntimeError(f"The update could not start: {(result.stderr or result.stdout).strip()[:600]}")
    return int(result.stdout.strip())


def handle_command(backend, command: str, payload: dict) -> dict:
    if payload.get("waitOnly") and payload.get("resumeNow"):
        raise ValueError("Wait-only cannot resume or interrupt chats.")
    if command == "neyvia_update_live_command":
        return live_command(backend, payload)
    try:
        source = _source_of(backend)
    except ValueError as exc:
        if command != "neyvia_update_apply_status_command":
            raise
        return {"job": {}, "history": [], "pending": {"error": str(exc)},
                "canRollBack": False, "live": live_command(backend, {"op": "status"})}
    port = int(payload.get("_backendPort") or PORT)
    path = state_dir(source, port) / "apply.json"
    job = read_json(path)
    running = job.get("stage") in ACTIVE and worker_alive(path, job)
    if job.get("stage") in ACTIVE and not running:
        job.update(stage="failed", error=job.get("error") or "The update worker stopped before it finished.", waitingFor=[])
        save(path, job)
    if command == "neyvia_update_apply_status_command":
        history = (read_json(state_dir(source, port) / "apply-history.json").get("entries") or [])[-5:]
        live_now = live_command(backend, {"op": "status"})
        waiting = pending_cached(source, port, live_now)
        from . import neyvia_desktop_update as desktop
        shell = desktop.status(source, port, payload.get("desktopInputs"))
        job["desktop"] = shell
        return {"job": job, "history": history, "pending": waiting, "desktop": shell, "canRollBack": can_roll_back(source, port, job),
                "live": {key: live_now.get(key) for key in ("code", "web", "startedFrom", "reloaded")}}
    if payload.get("cancel"):
        if not running or job.get("stage") != "waiting":
            raise ValueError("Only an update that is waiting for its restart can stop waiting.")
        (state_dir(source, port) / "apply-cancel").write_text(str(job.get("pid")), encoding="utf-8")
        return {"ok": True, "cancelling": True}
    if payload.get("finishDesktop"):
        if command != "neyvia_update_apply_command":
            raise ValueError("Only Apply update can finish a desktop update.")
        from .neyvia_desktop_update import finish_legacy
        return finish_legacy(source, port)
    if payload.get("resumeNow") and running:  # the waiting update restarts now; working chats continue after it
        if job.get("stage") != "waiting":
            raise ValueError("Only an update that is waiting for its restart can restart now.")
        (state_dir(source, port) / "apply-resume-now").write_text(str(job.get("pid")), encoding="utf-8")
        return {"ok": True, "restartingNow": True}
    if running:
        raise ValueError("An update is already running. Follow its progress here.")
    if command == "neyvia_update_rollback_command" and not can_roll_back(source, port, job):
        raise ValueError("There is no finished update to roll back.")
    action = "rollback" if command == "neyvia_update_rollback_command" else "apply"
    retry = {}
    if payload.get("retryRestart"):
        # Select only the release this job already built, never a client-supplied path or stamp.
        stamp = job.get("readyStamp")
        if (command != "neyvia_update_apply_command" or job.get("action") not in {"apply", "rollback"}
                or job.get("stage") != "done" or job.get("result") != "restart_needed"
                or not isinstance(stamp, str) or not STAMP.fullmatch(stamp)):
            raise ValueError("There is no prepared service update to retry. Refresh Updates to see its current status.")
        retry["candidate"] = stamp
        action = job["action"]
        _retry_target(source, job, live_command(backend, {"op": "status"}))
    if isinstance(payload.get("desktopInputs"), dict):
        from . import neyvia_desktop_update as desktop
        save(desktop.state_path(source, port).parent / "running-inputs.json", payload["desktopInputs"])
    if payload.get("change"):
        retry["change"] = payload["change"]
    elif action == "apply":
        from . import neyvia_desktop_update as desktop
        desktop.save_build_settings(source, port)
    pid = start_detached(source, action, port,
                         resume_chats=bool(payload.get("resumeNow")),
                         **({"wait_only": True} if payload.get("waitOnly") else {}), **retry)
    return {"ok": True, "started": True, "pid": pid}


# ---------------------------------------------------------------- the same job as tools (Claude Code mod, Neyvia agents)

DEFINITIONS = [
    ("update.status", "What of this PC's changes is not live in the running Neyvia yet (interface, service, contract files), "
     "which releases run now, and the last Apply update job: its stage, what it waits for, its steps and error.",
     {"files": {"type": "boolean", "description": "List every file not live yet (otherwise the first 12 per part)"}}, []),
    ("update.apply", "Apply update: build only what changed and switch the running Neyvia to it. A new interface goes live at once "
     "with no restart; safe service changes reload in place; anything else restarts the service when no chat is working "
     "(your own turn included, so end your turn after starting it), and a failed check switches back by itself. "
     "Returns at once; follow it with update.status. restartNow on a waiting job restarts now and resumes the working "
     "chats after; stopWaiting cancels a waiting restart (what already switched stays live). "
     "When several chats work in one checkout, ship only your own change: give branch, commits or files. They are laid over "
     "the running release with a three-way merge, and a collision is refused with both sides named. Start with dryRun.",
     {"restartNow": {"type": "boolean"}, "stopWaiting": {"type": "boolean"},
      "branch": {"type": "string", "description": "Ship only this branch"},
      "commits": {"type": "string", "description": "Ship only these commits: from..to, or one commit"},
      "files": {"type": "array", "items": {"type": "string"}, "description": "Ship only these files, as they are in folder"},
      "folder": {"type": "string", "description": "The checkout or worktree the change is in (default: the app's own checkout)"},
      "dryRun": {"type": "boolean", "description": "Answer with the plan in plain words and change nothing"}}, []),
    ("update.rollback", "Go back to the release that was live before the last finished Apply update (the same switch, aimed back). "
     "Returns at once; follow it with update.status.", {}, []),
]
UPDATE_TOOLS = frozenset(row[0] for row in DEFINITIONS)
MUTABILITY = {"update.status": "read", "update.apply": "external_action", "update.rollback": "external_action"}


def _own_port() -> int:
    """The port this service listens on (run_web_backend.py --port N); the live port otherwise."""
    argv = sys.argv
    for index, value in enumerate(argv):
        if value == "--port" and index + 1 < len(argv) and argv[index + 1].isdigit():
            return int(argv[index + 1])
        if value.startswith("--port=") and value[7:].isdigit():
            return int(value[7:])
    return PORT


def tool_call(tools, name: str, args: dict) -> dict:
    """update.* for WorkspaceTools: the same commands the Settings button sends, answered in a compact shape."""
    backend = getattr(tools, "backend", None)
    if backend is None:
        raise RuntimeError("Apply update runs in the Neyvia service; call it through the service.")
    args = args or {}
    payload = {"_backendPort": _own_port()}
    if name == "update.status":
        reply = handle_command(backend, "neyvia_update_apply_status_command", payload)
        pending_now = reply.get("pending") or {}
        limit = None if args.get("files") else 12
        groups = {kind: {"count": len(files), "files": files[:limit]} for kind, files in (pending_now.get("groups") or {}).items()}
        job = reply.get("job") or {}
        return {"running": reply.get("live"), "notLiveYet": groups or ({"comparing": True} if pending_now.get("comparing") else pending_now),
                "job": {key: job.get(key) for key in ("action", "stage", "message", "waitingFor", "restartReason", "error", "how", "totalSeconds", "target", "pid", "startedAt", "notices")}
                       | {"steps": [f"{step['atMs'] / 1000:.1f} s {step['message']}" for step in (job.get("steps") or [])][-12:]}
                       | _requests(backend, payload, job),
                "canRollBack": reply.get("canRollBack"), "recent": reply.get("history"),
                "desktop": {key: (reply.get("desktop") or {}).get(key) for key in ("ready", "changes", "builtAt")},
                "next": "update.apply" if any(group["count"] for group in groups.values()) or (reply.get("desktop") or {}).get("changes") else None,
                **_claude_mod_warning()}
    if name == "update.apply":
        if args.get("stopWaiting") and args.get("restartNow"):
            raise ValueError("Choose restartNow or stopWaiting, not both.")
        if args.get("stopWaiting"):
            payload["cancel"] = True
        if args.get("restartNow"):
            payload["resumeNow"] = True
        chosen = {key: args[key] for key in ("branch", "commits", "files") if args.get(key)}
        if chosen:
            from . import apply_change
            source = _source_of(backend)
            change = apply_change.freeze(Path(args.get("folder") or source), **chosen, home=source)
            if args.get("dryRun"):
                plan = apply_change.plan(source, change, live_command(backend, {"op": "status"}))
                return {"ok": not plan["blocked"], "dryRun": True, "plan": apply_change.words(plan)}
            payload["change"] = change
        elif args.get("dryRun"):
            raise ValueError("dryRun needs branch, commits or files. update.status lists what a whole Apply would change.")
        return _started(backend, payload, "neyvia_update_apply_command")
    if name == "update.rollback":
        return _started(backend, payload, "neyvia_update_rollback_command")
    raise ValueError(f"Unknown update tool {name}")


def _claude_mod_warning() -> dict:
    """{"claudeMod": warning} when the plugin folder Claude Code reads is not the running build's plugin.
    Applied plugin changes restart the service, whose start refreshes it; this shows when that did not happen."""
    try:
        from . import claude_mod
        warning = claude_mod.drift_summary(claude_mod.drift())
    except Exception:  # noqa: BLE001 - a status read never fails on this extra line
        return {}
    return {"claudeMod": warning} if warning else {}


def _requests(backend, payload: dict, job: dict) -> dict:
    """While a job waits for its restart: whether stopWaiting or restartNow was asked and the worker has not taken it yet
    (it checks between its waiting rounds, so the stage changes a few seconds later)."""
    if job.get("stage") != "waiting":
        return {"stopRequested": False, "restartNowRequested": False}
    folder = state_dir(_source_of(backend), int(payload["_backendPort"]))
    return {"stopRequested": (folder / "apply-cancel").is_file(), "restartNowRequested": (folder / "apply-resume-now").is_file()}


def _started(backend, payload: dict, command: str) -> dict:
    """Start the job, then wait (up to 20 s) until its worker has written its job record, so the answer names the job
    update.status now shows (the worker is a separate process; its first write takes a moment)."""
    path = state_dir(_source_of(backend), int(payload["_backendPort"])) / "apply.json"
    since = time.time()
    reply = handle_command(backend, command, payload) | {"follow": "update.status"}
    if not reply.get("started"):
        return reply
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = read_json(path)
        if float(job.get("startedAt") or 0) >= since - 1:
            return reply | {"job": {"action": job.get("action"), "stage": job.get("stage"), "pid": job.get("pid"),
                                    "startedAt": job.get("startedAt")}}
        time.sleep(0.25)
    return reply | {"job": None, "note": "The update started but has not written its progress yet; follow it with update.status."}
