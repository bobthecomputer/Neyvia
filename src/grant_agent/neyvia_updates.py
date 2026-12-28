"""Owner-only source releases; durable detached jobs survive the service swap."""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import mimetypes
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time

from .neyvia_version import app_version
from .person_windows import open_link
from .subprocess_utils import hidden_windows_subprocess_kwargs, powershell_quoted as quote

COMMANDS = frozenset({"neyvia_update_status_command", "neyvia_update_build_command", "neyvia_update_preview_command", "neyvia_update_switch_command",
                      "neyvia_update_apply_command", "neyvia_update_rollback_command", "neyvia_update_apply_status_command", "neyvia_update_live_command"})
ACTIVE = {"starting", "freezing", "dependencies", "compiling", "checking", "switching", "waiting_turns", "rolling_back"}
_lock = threading.Lock()
_changes_cache = {}
_changes_pending = set()


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def save(path, data):
    # A status read holding job.json open denied the shared job.tmp rename (WinError 5) and failed a waiting update;
    # the durable writer uses its own temporary name and retries a briefly held target.
    from .durability import atomic_write_text
    atomic_write_text(path, json.dumps(data, indent=2))


_hash_memo = {}


SOURCE_SCOPES = ("src/", "web/src/", "web/public/", "scripts/", "config/", "manuals/", "docs/standard/", "plugins/", "packages/", "apps/", "templates/", "tools/", "modules/", ".claude-plugin/")
SOURCE_ROOTS = {"package.json", "package-lock.json", "vite.config.mjs", "web/index.html"}


def _source_names(source):
    skip = {"__pycache__", "node_modules", ".git", "target", ".agent_control"}
    from .git_look import run
    listing = run(source, "ls-files", "-co", "--exclude-standard", "-z", capture_output=True, check=True).stdout.decode("utf-8")
    return {name for name in listing.split("\0") if name and (name.startswith(SOURCE_SCOPES) or name in SOURCE_ROOTS)
             and not skip.intersection(name.split("/")) and not name.endswith(".pyc")}


def source_hashes(source):
    """Only editable product inputs; never state, credentials, generated builds.

    A file's digest is reused while its size and modification time are unchanged (remembered beside the
    update jobs), so comparing the tree takes about 2 s instead of re-reading 7,000 files (8-67 s, 19 Oct).
    """
    source = Path(source)
    names = _source_names(source)
    skip = {"__pycache__", "node_modules", ".git", "target", ".agent_control"}
    stats = {}
    def walk(folder, prefix):  # one directory listing per folder: Windows returns sizes and times with it
        try:
            entries = os.scandir(folder)
        except OSError:
            return
        with entries:
            for entry in entries:
                name = prefix + entry.name
                if entry.is_dir(follow_symlinks=False):
                    if entry.name not in skip:
                        walk(entry.path, name + "/")
                elif entry.is_file():
                    info = entry.stat()
                    stats[name] = [info.st_size, info.st_mtime_ns]
    for scope in SOURCE_SCOPES:
        walk(source / scope, scope)
    for name in SOURCE_ROOTS:
        if (source / name).is_file():
            info = (source / name).stat()
            stats[name] = [info.st_size, info.st_mtime_ns]
    memo_file = source / ".agent_control" / "neyvia-update" / "hash-memo.json"
    memo = _hash_memo.get(str(memo_file))
    if memo is None:
        memo = read_json(memo_file)
    fresh, result = {}, {}
    for name in sorted(names):
        key = stats.get(name)
        if key is None:
            continue
        known = memo.get(name)
        digest = known[2] if known and known[:2] == key else hashlib.sha256((source / name).read_bytes()).hexdigest()
        fresh[name] = [*key, digest]
        result[name] = digest
    if fresh != memo:
        try:
            memo_file.parent.mkdir(parents=True, exist_ok=True)
            save(memo_file, fresh)
        except OSError:
            pass  # only a speed-up
    _hash_memo[str(memo_file)] = fresh
    return result


def _source(backend):
    from .neyvia_update_source import editable_source
    return editable_source(backend)


def _state(source):
    return source / ".agent_control/neyvia-update/job.json"


def _running(backend):
    manifest = read_json(backend.static_root.parent / "release.json")
    entry = read_json(backend.static_root / "desktop-entry.json")
    manifest.setdefault("version", app_version() or read_json(backend.root / "package.json").get("version"))
    manifest.setdefault("builtAt", entry.get("builtAt"))
    manifest.setdefault("stamp", "editable-tree")
    return manifest


def _changes(source, manifest):
    key = (str(source), manifest.get("stamp"))
    cached = _changes_cache.get(key)
    if cached and time.monotonic() - cached[0] < 15:
        return cached[1]
    current = source_hashes(source)
    prior = manifest.get("sourceHashes")
    complete = isinstance(prior, dict)
    if not complete:
        # Old releases did not record frontend input hashes; compare their real backend.
        folder = Path(manifest.get("entry", "")).parent.parent
        prior = {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in current
                 if (folder / name).is_file()}
    changed = sorted(name for name in current.keys() | prior.keys() if current.get(name) != prior.get(name)
                     and (complete or name in prior))
    result = {"files": changed, "complete": complete,
            "note": "Compared all product inputs." if complete else "This older release has no frontend source inventory; listed changes compare its frozen backend only."}
    _changes_cache[key] = (time.monotonic(), result)
    return result


def changes_status(source, manifest):
    key = (str(source), manifest.get("stamp"))
    cached = _changes_cache.get(key)
    if key not in _changes_pending and (not cached or time.monotonic() - cached[0] > 60):
        _changes_pending.add(key)
        def scan():
            try:
                _changes(source, manifest)
            except Exception as exc:
                _changes_cache[key] = (time.monotonic(), {"files": [], "complete": False, "note": f"Change comparison failed: {exc}"})
            finally:
                _changes_pending.discard(key)
        threading.Thread(target=scan, daemon=True, name="neyvia-release-changes").start()
    return cached[1] if cached else {"files": [], "complete": False, "pending": True, "note": "Comparing the current tree with the frozen release…"}


def _candidate(source, stamp):
    if not re.fullmatch(r"\d{8}-\d{6}(?:-[a-z0-9]+)?", str(stamp)):
        raise ValueError("Invalid candidate identity.")
    folder = source / ".agent_control/releases" / stamp
    if not (folder / "release.json").is_file():
        raise ValueError("The selected candidate does not exist.")
    return folder


def handle_command(backend, command, payload):
    from .neyvia_apply import COMMANDS as APPLY_COMMANDS
    if command in APPLY_COMMANDS:  # Apply update: the fast path (neyvia_apply.py)
        from .neyvia_apply import handle_command as apply_command
        return apply_command(backend, command, payload)
    try:
        source = _source(backend)
    except ValueError as exc:
        if command != "neyvia_update_status_command":
            raise
        running = _running(backend)  # nothing to update from here is an answer, not a failure of the service
        return {"ok": True, "running": {key: running.get(key) for key in ("stamp", "version", "builtAt")}, "supported": False,
                "job": {"message": str(exc)}}
    path = _state(source)
    with _lock:
        job = read_json(path)
        if job.get("stage") in ACTIVE and job.get("pid"):
            from .neyvia_apply import worker_alive
            if not worker_alive(path, job):
                job.update(stage="failed", error="The update worker exited before recording a result.", rollback="unknown" if job.get("action") == "switch" else "not_required")
                save(path, job)
        if command == "neyvia_update_status_command":
            running = _running(backend)
            return {"ok": True, "running": {key: running.get(key) for key in ("stamp", "version", "builtAt")},
                    "changes": changes_status(source, running), "job": {**job, "check": {k: v for k, v in job.get("check", {}).items() if k != "hashes"}},
                    "supported": os.name == "nt"}
        if command == "neyvia_update_preview_command":
            if job.get("stage") != "ready" or job.get("candidate", {}).get("stamp") != payload.get("stamp"):
                raise ValueError("The checked candidate is not ready to preview.")
            _candidate(source, payload["stamp"])
            url = f"http://127.0.0.1:{int(payload.get('_backendPort') or 47881)}{job['candidate']['previewUrl']}"
            if not open_link(url):
                raise RuntimeError("The system browser could not open the candidate preview.")
            return {"ok": True, "opened": True}
        if job.get("stage") in ACTIVE:
            raise ValueError("An update is already running. Follow its progress before starting another.")
        if os.name != "nt":
            raise ValueError("This older way to switch only works on Windows. Use Apply update in Settings.")
        action = "build" if command == "neyvia_update_build_command" else "switch"
        if action == "switch":
            stamp = payload.get("stamp")
            folder = _candidate(source, stamp)
            if job.get("stage") != "ready" or job.get("candidate", {}).get("stamp") != stamp or not job.get("check", {}).get("ok"):
                raise ValueError("Build and crash-check this candidate before switching.")
            if not job["check"].get("hashes"):
                raise ValueError("Candidate has no verified file inventory. Rebuild it.")
            if payload.get("confirm") != "Switch to this previewed candidate":
                raise ValueError("Preview the candidate and explicitly confirm the switch.")
            if job.get("candidate", {}).get("digest") != hashlib.sha256((folder / "release.json").read_bytes()).hexdigest():
                raise ValueError("The candidate changed after its check. Rebuild it.")
            for name, digest in job["check"].get("hashes", {}).items():
                file = (folder / name).resolve()
                if not file.is_relative_to(folder.resolve()) or not file.is_file() or hashlib.sha256(file.read_bytes()).hexdigest() != digest:
                    raise ValueError(f"Candidate changed after preview verification: {name}. Rebuild it.")
            job["previousStamp"] = _running(backend)["stamp"]
        job = {**job, "action": action, "stage": "starting", "message": "Starting update worker", "error": "", "rollback": "not_required", "pid": None, "startedAt": time.time()}
        if action == "build":
            job.pop("candidate", None)
            job.pop("check", None)
        save(path, job)
        port = int(payload.get("_backendPort") or 47881)
        args = ["-m", "grant_agent.neyvia_updates", action, "--source", str(source), "--port", str(port)]
        # Launch through a short-lived parent. taskkill /T on the service must not kill the rollback worker.
        env = {**os.environ, "PYTHONPATH": str(source / "src"), "NX_MAIN_TREE": str(source)}
        log = source / f".agent_control/neyvia-update/worker-{action}-{time.time_ns()}.log"
        pid_file = log.with_suffix(".pid")
        launcher_log = log.with_suffix(".launch.log")
        launch = f"$p=Start-Process -FilePath {quote(sys.executable)} -ArgumentList {quote(subprocess.list2cmdline(args))} -WorkingDirectory {quote(source)} -WindowStyle Hidden -RedirectStandardOutput {quote(log)} -RedirectStandardError {quote(log.with_suffix('.error.log'))} -PassThru; $p.Id | Set-Content -LiteralPath {quote(pid_file)} -Encoding ascii"
        try:
            # No capture pipes: Windows console descendants can retain their handles
            # after PowerShell exits, blocking communicate() and all status reads.
            with launcher_log.open("wb") as output:
                result = subprocess.run(["powershell", "-NoProfile", "-Command", launch], env=env, stdout=output, stderr=subprocess.STDOUT, **hidden_windows_subprocess_kwargs())
            if result.returncode:
                raise RuntimeError(launcher_log.read_text(encoding="utf-8", errors="replace").strip() or f"Update launcher exited {result.returncode}")
            # Worker is the only writer after launch (avoid clobbering its newer progress).
            pid = int(pid_file.read_text(encoding="ascii").strip())
        except Exception as exc:
            job.update(stage="failed", error=str(exc), message="Worker could not start")
            save(path, job)
            raise
        return {"ok": True, "started": True, "pid": pid}


def serve_preview(backend, handler, parsed, *, local_session=None):
    """Same-origin candidate assets, so a connected phone needs no extra exposed port."""
    try:
        parts = parsed.path.split("/", 5)
        stamp, relative = parts[4], parts[5] if len(parts) > 5 else "control"
        root = (_candidate(_source(backend), stamp) / "web-release").resolve()
        from urllib.parse import unquote
        from .caller_paths import leaves_folder
        if leaves_folder(unquote(relative)):
            raise ValueError("Preview path leaves the candidate.")
        file = (root / unquote(relative)).resolve()
        if not file.is_relative_to(root):
            raise ValueError("Preview path leaves the candidate.")
        if not file.is_file() and (relative in {"", "control"}):
            file = root / "index.html"
        body = file.read_bytes()
        if file.name == "index.html":
            prefix = f"/api/neyvia-update/preview/{stamp}"
            html = body.decode("utf-8")
            html = html.replace('href="/', f'href="{prefix}/').replace('src="/', f'src="{prefix}/')
            # Root-relative module/public URLs (e.g. icon and CSS preloads) belong to this build.
            html = html.replace("<head>", f'<head><base href="{prefix}/">')
            body = html.encode("utf-8")
        handler.send_response(200)
        if local_session:
            backend._set_session_cookie(handler, local_session)
        handler.send_header("Content-Type", mimetypes.guess_type(str(file))[0] or "application/octet-stream")
        handler.send_header("Content-Length", str(len(body)))
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("X-Neyvia-Candidate", stamp)
        handler.end_headers()
        handler.wfile.write(body)
    except (OSError, ValueError, IndexError) as exc:
        from .web_backend import _json_response
        _json_response(handler, 404, {"ok": False, "error": str(exc)})


def worker(source, action, port):
    path = _state(source)
    job = read_json(path)
    job["pid"] = os.getpid()
    def progress(stage, message="", **fields):
        job.update(stage=stage, message=message, **fields)
        save(path, job)
    progress("freezing" if action == "build" else "switching", "Building candidate" if action == "build" else "Switching service; clients will reconnect")
    try:
        spec = importlib.util.spec_from_file_location("nx_promote", source / "scripts/nx_promote.py")
        promote = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(promote)
        if action == "build":
            before = source_hashes(source)
            folder = promote.build_release(source, source / ".agent_control/releases", progress=progress)
            if before != source_hashes(source):
                raise RuntimeError("Source changed during compilation. The running release was left untouched; rebuild a consistent candidate.")
            manifest = read_json(folder / "release.json")
            stamp = manifest["stamp"]
            preview = f"/api/neyvia-update/preview/{stamp}/control"
            progress("checking", "Checking candidate load, React and the CL primer", candidate={"stamp": stamp, "version": manifest["version"], "builtAt": manifest["builtAt"], "previewUrl": preview, "digest": hashlib.sha256((folder / "release.json").read_bytes()).hexdigest()})
            node = shutil.which("node")
            check = subprocess.run([node, str(source / "scripts/check_neyvia_candidate.mjs"), str(folder), str(port)], cwd=source, capture_output=True, text=True, encoding="utf-8", errors="replace", **hidden_windows_subprocess_kwargs())
            receipt = read_json(folder / "preview-check.json")
            if check.returncode or not receipt.get("ok"):
                raise RuntimeError(f"Candidate load check failed: {check.stderr or check.stdout}")
            progress("ready", "Candidate passed the load check. Preview it before switching.", check=receipt)
        else:
            folder = _candidate(source, job["candidate"]["stamp"])
            pointer = read_json(promote.SUPERVISOR_STATE / "release.json")
            if port != 47881 or pointer.get("stamp") != job.get("previousStamp"):
                raise RuntimeError("The running app is not the controller supervisor’s current release. Open Settings in the supervised app before switching.")
            messages = {"switched": "Service switched", "rolling_back": "Restoring previous release",
                        "waiting_turns": "Waiting for active turns to finish; your running app stays unchanged."}
            result = promote.serve(folder, port=port, report=lambda stage, fields: progress(stage, messages.get(stage, "Switch failed"), **fields))
            if result:
                return result
    except Exception as exc:
        progress("failed", "Update failed; inspect the real error below", error=str(exc), rollback=job.get("rollback", "unknown") if action == "switch" else "not_required")
        return 1
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["build", "switch"])
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--port", type=int, required=True)
    args = parser.parse_args()
    raise SystemExit(worker(args.source.resolve(), args.action, args.port))
