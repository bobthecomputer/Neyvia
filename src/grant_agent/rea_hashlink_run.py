"""SHA-pinned HashLink runs on Neyvia's private desktop, with game-owned evidence.

No desktop capture or OS input is used. Observer files are emitted by the game;
controller files contain requests and receipts only. Live handles are deliberately
not recovered from disk after a host restart: the owned job kills its descendants.
"""
from __future__ import annotations

import atexit
import hashlib
import io
import json
import math
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import threading
import time
import uuid

from .file_links import publish_new

SCHEMA = "neyvia.hashlink.run.v1"
DEFINITIONS = [
    ("gamedev.hashlink_run", "Prepare, start, request input, stop or film a SHA-pinned HashLink observer run on the private agent desktop. An installed Steam game is never launched in place. Lifecycle actions are external actions; preparation is not gameplay proof.",
     {"operation": {"type": "string", "enum": ["prepare", "start", "request", "stop", "film"]},
      "profile": {"type": "object"}, "runId": {"type": "string"},
      "sequence": {"type": "integer", "minimum": 0}, "capture": {"type": "boolean"}, "cleanCapture": {"type": "boolean"}, "output": {"type": "string"}}, ["operation"]),
    ("gamedev.hashlink_observe", "Read bounded, game-emitted PNG/state pairs and controller receipts from one exact HashLink run. Empty, stale or invalid observer output does not pass; pixel/gameplay review remains separate.",
     {"runId": {"type": "string"}, "path": {"type": "string", "description": "Saved run directory inside the workspace; provide exactly one of runId or path"}}, []),
]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_MANAGERS = {}
_LOCK = threading.RLock()


def _sha(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _directory_bytes(directory):
    """Count a live observer tree; atomic publication may rename a listed file."""
    size = 0
    for path in directory.rglob("*"):
        try:
            info = path.stat()
        except FileNotFoundError:
            continue  # A vanished temporary is not a failed run or a budget waiver.
        if stat.S_ISREG(info.st_mode):
            size += info.st_size
    return size


def _scoped(root, value):
    path = Path(value)
    if not path.is_absolute():
        path = root / path
    path = path.resolve()
    if not path.is_relative_to(root):
        raise ValueError("Output must stay inside the workspace")
    return path


def _json(path, value, *, replace=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not replace and path.exists():
        raise ValueError("Immutable output already exists: " + str(path))
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temporary.write_text(json.dumps(value, indent=2, allow_nan=False), encoding="utf-8")
        if replace:
            os.replace(temporary, path)
        else:
            # Windows rename refuses an existing destination, unlike os.replace.
            os.rename(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _stable(path, limit):
    path = Path(path)
    before = path.stat()
    if before.st_size > limit:
        raise ValueError("Observer file exceeds configured size limit")
    data = path.read_bytes()
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (after.st_size, after.st_mtime_ns):
        raise ValueError("Observer file is still being written")
    return data


def _pin(value):
    if not isinstance(value, str) or not re.fullmatch("[a-fA-F0-9]{64}", value):
        raise ValueError("Explicit SHA-256 pin required")
    return value.lower()


def _installed_game(path):
    parts = [part.lower() for part in path.parts]
    return ("steamapps", "common") in zip(parts, parts[1:])


class HashLinkRunManager:
    """Owns this host's runs in one workspace.

    A game whose build has to be switched into its install, and back out, needs a
    subclass that overrides _candidate, _before_switch, _switch, _after_switch_on
    and _verify_restored. This base manager switches nothing and never launches an
    installed game.
    """

    def __init__(self, workspace):
        self.root = Path(workspace).resolve()
        self.runs = {}
        self.lock = threading.RLock()
        atexit.register(self.close)

    def _save(self, row):
        _json(row["directory"] / "controller.json", row["receipt"], replace=True)

    def _candidate(self, profile, executable, expected):
        """Return the file whose bytes the launch pin names, or refuse the launch."""
        if profile.get("switch"):
            raise ValueError("This run manager switches no builds; use the run manager that owns this game's switch")
        if _installed_game(executable):
            raise ValueError("An installed Steam game is never launched in place; launch a workspace copy or use the run manager that owns its switch")
        if not executable.is_file() or _sha(executable) != expected:
            raise ValueError("Executable does not match launch pin")
        return executable

    def prepare(self, profile):
        """Validate an immutable launch profile, without switching or launching."""
        from .rea_hashlink import probe_apart
        profile = json.loads(json.dumps(profile, allow_nan=False))
        executable = Path(profile["executable"]).resolve()
        expected = _pin(profile["executableSha256"])
        candidate = self._candidate(profile, executable, expected)
        parsed = probe_apart(candidate)
        if not parsed:
            raise ValueError("Pinned executable has no recognized HashLink bytecode")
        args = profile.get("arguments", [])
        env = profile.get("env", {})
        if not isinstance(args, list) or not all(isinstance(x, str) and "\0" not in x for x in args):
            raise ValueError("arguments must be strings")
        if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) and "\0" not in k + v and "=" not in k for k, v in env.items()):
            raise ValueError("env must contain string values")
        cwd = Path(profile.get("cwd", executable.parent)).resolve()
        if not cwd.is_dir():
            raise ValueError("Working directory does not exist")
        if executable.suffix.lower() != ".exe":
            raise ValueError("This private-desktop route requires a native executable")
        run_id = uuid.uuid4().hex
        directory = _scoped(self.root, profile.get("observerDir", "observer-runs/" + run_id))
        if directory.exists():
            raise ValueError("observerDir must be fresh for every run")
        duration = float(profile.get("maxSeconds", 120))
        budget = int(profile.get("maxBytes", 512 * 1024 * 1024))
        if not 1 <= duration <= 1800 or not 1024 * 1024 <= budget <= 8 * 1024**3:
            raise ValueError("maxSeconds 1-1800; maxBytes 1 MiB-8 GiB")
        declared = profile.get("inputs", [])
        if not isinstance(declared, list) or len(declared) > 256 or len({x.get("sequence") for x in declared}) != len(declared):
            raise ValueError("inputs must declare at most 256 unique sequences")
        for item in declared:
            if not isinstance(item.get("sequence"), int) or item["sequence"] < 1 or not isinstance(item.get("description"), str):
                raise ValueError("Each compiled input needs positive sequence and description")
        token = profile.get("runToken", run_id)
        if not isinstance(token, str) or not re.fullmatch(r"[a-fA-F0-9]{32,64}", token):
            raise ValueError("runToken must be a compile-bound 32-64 hex string")
        if type(profile.get("cleanCapture", False)) is not bool:
            raise ValueError("Compile-bound cleanCapture support must be boolean")
        if "captureBurstLimit" in profile:
            burst_limit = profile["captureBurstLimit"]
            if type(burst_limit) is not int or not 1 <= burst_limit <= 64:
                raise ValueError("Capture burst limit must be an explicit integer from one through sixty-four")
        if profile.get("debug") is not None:
            from .rea_hashlink_debug import validate_debug
            profile["debug"] = validate_debug(profile["debug"])
        directory.mkdir(parents=True)
        (directory / "samples").mkdir()
        (directory / "input").mkdir()
        (directory / "acks").mkdir()
        profile.update(executable=str(executable), cwd=str(cwd), observerDir=str(directory), runToken=token,
                       maxSeconds=duration, maxBytes=budget)
        _json(directory / "profile.json", profile)
        receipt = {"schema": SCHEMA, "runId": run_id, "runToken": token, "status": "prepared",
                   "isolation": "agent-desktop", "profileSha256": _sha(directory / "profile.json"),
                   "hashlink": parsed, "executableSha256": expected, "observerDir": str(directory),
                   "evidenceSource": "game-emitted-files", "launched": False, "samples": []}
        row = {"directory": directory, "profile": profile, "receipt": receipt, "worker": None,
               "process": None, "requested": set(), "seen": {}, "started": None, "stopping": False}
        self.runs[run_id] = row
        self._save(row)
        return dict(receipt)

    def _row(self, run_id):
        if run_id not in self.runs:
            raise ValueError("Run is not owned by this host process; never recover a PID from a receipt")
        return self.runs[run_id]

    def _before_switch(self, row):
        """Check the install and record what must come back, before anything changes."""

    def _switch(self, row, mode):
        """Install ("on") or restore ("off") the run's build."""

    def _after_switch_on(self, row):
        """Check what the switch changed and what it left alone."""

    def start(self, run_id):
        """Switch if declared, then launch only on the real private Win32 desktop."""
        from .cua_desktop import AgentDesktop, DesktopIsolationError
        from .cua_native import NativeWorker
        from .rea_hashlink import probe_apart
        with self.lock:
            row = self._row(run_id)
            if row["receipt"]["status"] != "prepared":
                raise ValueError("Run can only start once")
            p = row["profile"]
            if _sha(row["directory"] / "profile.json") != row["receipt"]["profileSha256"]:
                raise ValueError("Prepared profile changed")
            self._before_switch(row)
            # The existing CUA launcher retains all job and private desktop checks.
            # This narrowly admits one exact HashLink executable/argv, with a hash
            # recheck immediately before CreateProcess, including installed games.
            argv = [p["executable"], *p.get("arguments", [])]
            expected = p["executableSha256"].lower()

            class PinnedHashLinkDesktop(AgentDesktop):
                def _validate_launch(self, values, *, bureau=False):
                    if bureau or tuple(values) != tuple(argv):
                        raise DesktopIsolationError("Only the pinned private HashLink launch is admitted")
                    if _sha(values[0]) != expected or not probe_apart(values[0]):
                        raise DesktopIsolationError("HashLink executable pin changed")
                    return str(values[0])

            switched = False
            try:
                desktop = PinnedHashLinkDesktop(profile_root=row["directory"])
                worker = NativeWorker(desktop=desktop)
                row["worker"] = worker
                worker.isolation()
                if not worker.guard.check()["ok"]:
                    raise RuntimeError("Zero disturbance guard refused launch")
                if p.get("switch"):
                    switched = True
                    row["receipt"]["switchAttempted"] = True
                    self._switch(row, "on")
                    self._after_switch_on(row)
                if _sha(p["executable"]) != expected:
                    raise RuntimeError("Installed executable does not match prepared build")
                env = {**p.get("env", {}), "NEYVIA_OBSERVER_DIR": str(row["directory"]), "NEYVIA_RUN_TOKEN": p["runToken"]}
                if p.get("debug"):
                    from .rea_hashlink_debug import OwnedCrashTrace, DEBUG_ONLY_THIS_PROCESS
                    desktop._owned_debug_creation_flags = DEBUG_ONLY_THIS_PROCESS
                    trace = OwnedCrashTrace(row["directory"], p["debug"])
                    row["debugTrace"] = trace
                    process = trace.launch(lambda: worker.launch(argv, cwd=p["cwd"], environment="agent-desktop", env=env))
                    row["receipt"]["debug"] = trace.snapshot()
                else:
                    process = worker.launch(argv, cwd=p["cwd"], environment="agent-desktop", env=env)
                row["process"] = process
                row["started"] = time.monotonic()
                import psutil
                try:
                    process_birth = psutil.Process(process.pid).create_time()
                except psutil.NoSuchProcess:
                    process_birth = None  # Owned handle remains authoritative after a rapid boot failure.
                row["receipt"].update(status="running", launched=True, pid=process.pid,
                    processBirth=process_birth, desktop=desktop.name,
                    startedUnix=time.time(), guard=worker.guard.check())
                self._save(row)
                watcher = threading.Thread(target=self._watch, args=(run_id,), daemon=True, name="hashlink-run-" + run_id[:8])
                row["watcher"] = watcher
                watcher.start()
                return dict(row["receipt"])
            except BaseException as exc:
                row["receipt"]["failure"] = type(exc).__name__ + ": " + str(exc)
                if row["worker"]:
                    try:
                        self._close_worker(row)
                    except Exception as close_error:
                        row["receipt"]["closeFailure"] = str(close_error)
                if switched:
                    try:
                        self._switch(row, "off")
                        self._verify_restored(row)
                    except Exception as cleanup:
                        row["receipt"]["cleanupFailure"] = str(cleanup)
                row["receipt"]["status"] = "failed"
                self._save(row)
                raise

    def _watch(self, run_id):
        row = self.runs[run_id]
        while not row["stopping"]:
            time.sleep(0.5)
            if row["stopping"]:
                return
            try:
                exit_code = row["process"].poll()
                if exit_code is not None:
                    row["receipt"]["processExitCode"] = exit_code
                    self.stop(run_id, reason="process-exit")
                    return
                if time.monotonic() - row["started"] >= row["profile"]["maxSeconds"]:
                    self.stop(run_id, reason="duration-budget")
                    return
                size = _directory_bytes(row["directory"])
                if size >= row["profile"]["maxBytes"]:
                    self.stop(run_id, reason="byte-budget")
                    return
                if not row["worker"].guard.check()["ok"]:
                    self.stop(run_id, reason="guard-failed")
                    return
            except Exception as error:
                row["receipt"]["watchFailure"] = str(error)
                try:
                    self.stop(run_id, reason="watch-failed")
                finally:
                    return

    def _request_clean_capture(self, row, enabled):
        """Only publish/pause this owned run marker; never claim a clean frame."""
        if row["profile"].get("cleanCapture") is not True:
            raise ValueError("Clean capture was not declared in the compile-bound profile")
        path = row["directory"] / "clean.request"
        token = row["profile"]["runToken"]
        existed = path.exists()
        if existed and (path.is_symlink() or not path.is_file() or path.read_text(encoding="ascii") != token):
            raise ValueError("Clean marker is not owned by this exact run")
        changed = False
        marker = path
        if enabled and not existed:
            temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
            try:
                temporary.write_text(token, encoding="ascii")
                os.rename(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            changed = True
        elif not enabled and existed:
            marker = path.with_name("clean.request.paused-" + uuid.uuid4().hex)
            os.rename(path, marker)
            changed = True
        row["receipt"].setdefault("cleanCaptureControls", []).append({
            "enabled": enabled, "marker": str(marker), "changed": changed, "unixTime": time.time()})
        self._save(row)
        return {"runId": row["receipt"]["runId"], "status": "clean-capture-requested",
                "request": str(marker), "cleanCapture": enabled, "changed": changed,
                "consumed": False, "cleanFrameProven": False}

    def request(self, run_id, *, sequence=None, capture=True, cleanCapture=None):
        """Publish a compile-declared input marker, or request capture. No keys."""
        with self.lock:
            row = self._row(run_id)
            if row["receipt"]["status"] != "running" or row["process"].poll() is not None:
                raise ValueError("Input requires the owned running game")
            if not row["worker"].guard.check()["ok"]:
                self.stop(run_id, reason="guard-failed")
                raise RuntimeError("Guard failed; game stopped")
            if type(capture) is not bool or (sequence is not None and capture is False):
                raise ValueError("Capture control must be boolean and separate from input requests")
            if cleanCapture is not None:
                if type(cleanCapture) is not bool or sequence is not None or capture is not True:
                    raise ValueError("cleanCapture must be boolean and separate from capture pause/input requests")
                return self._request_clean_capture(row, cleanCapture)
            if sequence is None:
                path = row["directory"] / "capture.request"
                if not capture:
                    if not path.is_file() or path.read_text(encoding="ascii") != row["profile"]["runToken"]:
                        raise ValueError("Pause requires this run's exact active capture marker")
                    archive = row["directory"] / ("capture.request.paused-" + uuid.uuid4().hex)
                    os.rename(path, archive)
                    row["receipt"].setdefault("captureControls", []).append({"action": "pause", "marker": str(archive), "unixTime": time.time()})
                    self._save(row)
                    return {"runId": run_id, "status": "capture-paused", "marker": str(archive), "gameplayEffectProven": False}
            else:
                if sequence not in {i["sequence"] for i in row["profile"].get("inputs", [])}:
                    raise ValueError("Input sequence was not declared in the compiled profile")
                if sequence in row["requested"]:
                    raise ValueError("Input already requested; inspect its ack")
                path = row["directory"] / "input" / (str(sequence) + ".request")
            if path.exists():
                raise ValueError("Request marker already exists; do not overwrite it")
            temporary = path.with_suffix(".tmp")
            temporary.write_text(row["profile"]["runToken"], encoding="ascii")
            os.rename(temporary, path)
            if sequence is not None:
                row["requested"].add(sequence)
            return {"runId": run_id, "request": str(path), "sequence": sequence,
                    "status": "requested", "consumed": False}

    def capture_burst(self, run_id):
        """Request one finite compile-bound capture burst; no input or capture proof."""
        with self.lock:
            row = self._row(run_id)
            if row["receipt"]["status"] != "running" or row["process"].poll() is not None:
                raise ValueError("Capture burst requires the owned running game")
            if not row["worker"].guard.check()["ok"]:
                self.stop(run_id, reason="guard-failed")
                raise RuntimeError("Guard failed; game stopped")
            limit = row["profile"].get("captureBurstLimit")
            if type(limit) is not int or not 1 <= limit <= 64:
                raise ValueError("Capture burst was not enabled in the compile-bound profile")
            if "captureBurstRequest" in row["receipt"]:
                raise ValueError("Capture burst already requested for this owned run")
            token = row["profile"]["runToken"]
            active = row["directory"] / "capture.request"
            if active.is_symlink() or not active.is_file() or active.read_text(encoding="ascii") != token:
                raise ValueError("Capture burst requires this run's active capture marker")
            path = row["directory"] / "capture-burst.request"
            if path.is_symlink():
                raise ValueError("Burst marker must be an owned immutable file")
            if path.exists():
                raise ValueError("Capture burst already requested; never rearm or overwrite it")
            temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
            try:
                temporary.write_text(token, encoding="ascii")
                # Atomic exclusive publication; an existing destination is never replaced.
                publish_new(temporary, path)
            finally:
                temporary.unlink(missing_ok=True)
            row["receipt"]["captureBurstRequest"] = {"marker": str(path), "limit": limit,
                                                       "unixTime": time.time()}
            self._save(row)
            return {"runId": run_id, "status": "capture-burst-requested", "request": str(path),
                    "limit": limit, "consumed": False, "captureProven": False}

    def observe(self, run_id):
        """Read immutable PNG/state pairs and independently bind their bytes."""
        from PIL import Image
        with self.lock:
            row = self._row(run_id)
            pairs, pending, failures = [], [], []
            samples = row["directory"] / "samples"
            pending.extend(str(path) for path in samples.glob("*.png") if not path.with_suffix(".json").is_file())
            for state_path in sorted(samples.glob("*.json"))[:10000]:
                if not re.fullmatch(r"\d+", state_path.stem):
                    continue
                png_path = state_path.with_suffix(".png")
                if not png_path.is_file():
                    pending.append(str(state_path))
                    continue
                try:
                    _scoped(row["directory"], state_path)
                    _scoped(row["directory"], png_path)
                    state_bytes = _stable(state_path, 8 * 1024 * 1024)
                    pixels = _stable(png_path, 64 * 1024 * 1024)
                    state = json.loads(state_bytes)
                    sequence = int(state_path.stem)
                    if state.get("runToken") != row["profile"]["runToken"] or state.get("sequence") != sequence:
                        raise ValueError("Sample token/sequence does not match this launch")
                    if not isinstance(state.get("state"), dict):
                        raise ValueError("Sample needs actual state object")
                    with Image.open(io.BytesIO(pixels)) as picture:
                        if picture.format != "PNG" or not 1 <= picture.width <= 8192 or not 1 <= picture.height <= 8192:
                            raise ValueError("Unsupported PNG dimensions/format")
                        picture.load()
                        dimensions = [picture.width, picture.height]
                    hashes = {"png": hashlib.sha256(pixels).hexdigest(), "state": hashlib.sha256(state_bytes).hexdigest()}
                    if sequence in row["seen"] and row["seen"][sequence] != hashes:
                        raise ValueError("Immutable sample changed after verification")
                    row["seen"][sequence] = hashes
                    pairs.append({"sequence": sequence, "png": str(png_path), "statePath": str(state_path),
                        "sha256": hashes, "dimensions": dimensions, "state": state,
                        "coherence": "game-declared" if state.get("coherent") is True else "unproven",
                        "source": "game-emitted-pair", "gameCommit": False})
                except (OSError, ValueError, KeyError) as error:
                    failures.append({"sample": str(state_path), "error": str(error)})
            acknowledgements = []
            for ack in sorted((row["directory"] / "acks").glob("*.json"))[:256]:
                try:
                    _scoped(row["directory"], ack)
                    value = json.loads(_stable(ack, 1024 * 1024))
                    if value.get("runToken") != row["profile"]["runToken"] or value.get("sequence") not in row["requested"]:
                        raise ValueError("Ack not bound to a requested input")
                    acknowledgements.append(value)
                except (OSError, ValueError) as error:
                    failures.append({"ack": str(ack), "error": str(error)})
            observed = {"schema": "neyvia.hashlink.observation.v1", "runId": run_id,
                "status": row["receipt"]["status"], "pairs": pairs, "pending": pending,
                "failures": failures, "acks": acknowledgements, "ok": bool(pairs) and not failures,
                "gameplayProven": False, "limitations": ["Pixel and gameplay inspection remain required; uncommitted pairs do not prove render/state coherence"]}
            row["receipt"]["samples"] = [{k: v for k, v in pair.items() if k != "state"} for pair in pairs]
            _json(row["directory"] / "observation.json", observed, replace=True)
            self._save(row)
            return observed

    def _close_worker(self, row):
        worker = row["worker"]
        # Supplying a desktop means NativeWorker does not own/close it itself.
        try:
            row["receipt"]["desktopClose"] = worker.desktop.close()
        finally:
            if row.get("debugTrace"):
                row["receipt"]["debug"] = row["debugTrace"].close()
        row["receipt"]["guard"] = worker.guard.check() if worker.guard else None
        if worker.guard:
            row["receipt"]["guardClose"] = worker.guard.close()
            worker._owns_guard = False
        worker.close()
        row["worker"] = None
        # Job termination may be asynchronous. Wait on this launch's retained
        # process handle before attempting to restore the installed files.
        process = row.get("process")
        if process is not None:
            import psutil
            expected_birth = row["receipt"].get("processBirth")
            try:
                owned = psutil.Process(process.pid)
                birth = owned.create_time()
                if expected_birth is None:
                    raise RuntimeError("Owned process birth was not established; exit remains unproven")
                if birth != expected_birth:
                    code, basis = None, "original-pid-birth-no-longer-present"
                else:
                    code, basis = owned.wait(timeout=15), "owned-pid-and-birth-exit"
                row["receipt"]["ownedProcessExit"] = {"pid": process.pid, "confirmed": True, "returncode": code, "basis": basis}
            except psutil.NoSuchProcess:
                row["receipt"]["ownedProcessExit"] = {"pid": process.pid, "confirmed": True, "returncode": None, "basis": "owned-pid-no-longer-present"}
            except psutil.TimeoutExpired:
                row["receipt"]["ownedProcessExit"] = {"pid": process.pid, "confirmed": False}
                raise RuntimeError("Owned game process has not exited; restoration remains pending")

    def _verify_restored(self, row):
        """Prove the install is back to what _before_switch recorded."""

    def stop(self, run_id, reason="requested"):
        with self.lock:
            row = self._row(run_id)
            if row["receipt"]["status"] in {"stopped", "failed"}:
                return dict(row["receipt"])
            row["stopping"] = True
            row["receipt"].update(status="stopping", stopReason=reason)
            self._save(row)
            try:
                if row["worker"]:
                    try:
                        self._close_worker(row)
                    except Exception as close_error:
                        row["receipt"]["closeFailure"] = str(close_error)
                if row["receipt"].get("switchAttempted"):
                    self._switch(row, "off")
                    self._verify_restored(row)
                row["receipt"]["status"] = "failed" if row["receipt"].get("closeFailure") else "stopped"
            except Exception as error:
                row["receipt"].update(status="failed", cleanupFailure=str(error))
            self._save(row)
            return dict(row["receipt"])

    def film(self, run_id, output):
        """Encode only verified game frames with their measured game timestamps."""
        with self.lock:
            row = self._row(run_id)
            if row["receipt"]["status"] != "stopped":
                raise ValueError("Stop and preserve the game before encoding")
            seen = self.observe(run_id)
            if not seen["ok"] or len(seen["pairs"]) < 2:
                raise ValueError("Need at least two valid game-emitted frames")
            pairs = sorted(seen["pairs"], key=lambda x: x["sequence"])
            if all("simulationTime" in p["state"] for p in pairs):
                clock_field, timing_source = "simulationTime", "game-simulationTime"
            elif all("engineTimestampSeconds" in p["state"] for p in pairs):
                clock_field, timing_source = "engineTimestampSeconds", "engine-wallclock-seconds"
            else:
                raise ValueError("Film requires one explicit clock field across every frame")
            times = [p["state"].get(clock_field) for p in pairs]
            if any(not isinstance(t, (int, float)) or not math.isfinite(t) for t in times) or any(b <= a for a, b in zip(times, times[1:])):
                raise ValueError("Film requires strictly increasing " + clock_field + " in seconds")
            output = _scoped(self.root, output)
            if output.suffix.lower() != ".mp4" or output.exists():
                raise ValueError("Film output must be a new workspace .mp4")
            encoder = shutil.which("ffmpeg")
            if not encoder:
                raise RuntimeError("ffmpeg unavailable; no package installed")
            output.parent.mkdir(parents=True, exist_ok=True)
            # Copy verified immutable bytes to simple names to avoid concat escaping
            # and prevent game-side path changes after independent verification.
            stage = row["directory"] / ("film-" + uuid.uuid4().hex)
            stage.mkdir()
            lines = ["ffconcat version 1.0"]
            deltas = [b - a for a, b in zip(times, times[1:])]
            for index, pair in enumerate(pairs):
                data = Path(pair["png"]).read_bytes()
                if hashlib.sha256(data).hexdigest() != pair["sha256"]["png"]:
                    raise RuntimeError("Verified game frame changed before encoding")
                (stage / (str(index) + ".png")).write_bytes(data)
                lines.extend(["file '" + str(index) + ".png'", "duration " + str(deltas[index] if index < len(deltas) else deltas[-1])])
            lines.append("file '" + str(len(pairs) - 1) + ".png'")
            playlist = stage / "frames.ffconcat"
            playlist.write_text("\n".join(lines) + "\n", encoding="ascii")
            done = subprocess.run([encoder, "-v", "error", "-nostdin", "-n", "-f", "concat", "-safe", "1",
                "-i", str(playlist), "-fps_mode", "vfr", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2", "-movflags", "+faststart", str(output)],
                cwd=stage, capture_output=True, timeout=180, creationflags=NO_WINDOW)
            if done.returncode or not output.is_file():
                raise RuntimeError("Game film encode failed: " + done.stderr.decode("utf-8", "replace")[-2000:])
            receipt = {"schema": "neyvia.hashlink.film.v1", "runId": run_id, "output": str(output),
                "sha256": _sha(output), "frames": len(pairs), "durationSeconds": times[-1] - times[0],
                "cadenceHz": (len(pairs) - 1) / (times[-1] - times[0]),
                "timingSource": timing_source, "clockField": clock_field, "source": "game-emitted-pairs", "visualReview": "pending",
                "samples": [{"sequence": p["sequence"], "sha256": p["sha256"]} for p in pairs]}
            _json(output.with_suffix(".receipt.json"), receipt)
            return receipt

    def close(self):
        for run_id in list(self.runs):
            row = self.runs[run_id]
            if row["receipt"]["status"] == "running":
                self.stop(run_id, reason="host-close")


def hashlink_run(workspace, args, manager_class=HashLinkRunManager):
    """Native gateway entry. Its registration must classify mutations correctly."""
    if args.get("operation", "observe") == "observe":
        if ("runId" in args) == ("path" in args):
            raise ValueError("Observation requires exactly one of runId or path")
        if "path" in args:
            from .rea_hashlink_observe_files import observe_folder
            return observe_folder(workspace, args["path"])
    root = str(Path(workspace).resolve())
    with _LOCK:
        if (root, manager_class) not in _MANAGERS:
            _MANAGERS[root, manager_class] = manager_class(root)
        manager = _MANAGERS[root, manager_class]
    operation = args.get("operation", "observe")
    if operation == "prepare":
        return manager.prepare(args["profile"])
    run_id = args["runId"]
    if operation == "start":
        return manager.start(run_id)
    if operation == "observe":
        return manager.observe(run_id)
    if operation == "request":
        return manager.request(run_id, sequence=args.get("sequence"), capture=args.get("capture", True), cleanCapture=args.get("cleanCapture"))
    if operation == "stop":
        return manager.stop(run_id)
    if operation == "film":
        return manager.film(run_id, args["output"])
    raise ValueError("operation must be prepare/start/observe/request/stop/film")
