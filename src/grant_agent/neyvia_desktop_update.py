"""Stage a local desktop build. Finishing it belongs to the desktop, never the service."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import time
import threading

from .durability import atomic_write_text
from .person_windows import for_the_person
from .subprocess_utils import hidden_windows_subprocess_kwargs, windows_command_line

_hash_cache = {}
_hash_lock = threading.Lock()
BUILD_ENV = ("TAURI_CONFIG", "CARGO_TARGET_DIR", "CARGO_BUILD_JOBS", "CARGO_INCREMENTAL", "NEYVIA_DESKTOP_BUILD_PROFILE",
             "NEYVIA_PROOF_CREDENTIAL_GUARD", "NEYVIA_PROOF_ALLOWED_PORTS")


def save_build_settings(source: Path, port: int) -> None:
    # WMI starts a detached worker with the user's environment, not the
    # service's. Preserve only build settings; never serialize credentials.
    path = state_path(source, port).parent / "build-settings.json"
    atomic_write_text(path, json.dumps({key: os.environ[key] for key in BUILD_ENV if key in os.environ}))


def unchanged_digest(path: Path) -> str:
    stat = path.stat()
    key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
    with _hash_lock:
        if key not in _hash_cache:
            value = digest(path)
            after = path.stat()
            if (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns) != (after.st_size, after.st_mtime_ns, after.st_ctime_ns):
                raise ValueError("The desktop files changed while checking. Try again.")
            if len(_hash_cache) >= 256:
                _hash_cache.clear()
            _hash_cache[key] = value
        return _hash_cache[key]


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def inputs(source: Path) -> dict:
    root = source / "src-tauri"
    files = [root / name for name in ("Cargo.toml", "Cargo.lock", "build.rs", "build_frontend_guard.rs", "tauri.conf.json")]
    for name in ("src", "icons", "capabilities"):
        files.extend(path for path in (root / name).rglob("*") if path.is_file())
    result = {}
    for path in sorted(files):
        if not path.is_file():
            continue
        if path.is_symlink() or not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("The desktop source contains a linked file. Nothing was built.")
        result[path.relative_to(source).as_posix()] = digest(path)
    return result


def state_path(source: Path, port: int) -> Path:
    return source / ".agent_control" / "desktop-updates" / f"port-{port}" / "pending.json"


def read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def note_no_window(source: Path, port: int) -> None:
    """This service was started from the checkout by hand and is used in a browser: until a desktop window says what it is
    made of, there is none that could be out of date."""
    path = state_path(source, port).with_name("no-window")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()


def status(source: Path, port: int, running: dict | None = None) -> dict:
    current = inputs(source)
    staged = read(state_path(source, port))
    baseline = running if isinstance(running, dict) and running else staged.get("sourceHashes", {})
    if not baseline and state_path(source, port).with_name("no-window").is_file():
        baseline = current
    changes = sorted(name for name in current.keys() | baseline.keys() if current.get(name) != baseline.get(name))
    # A manifest alone is not an installable desktop update.
    ready = False
    if staged.get("sourceHashes") == current:
        exe = Path(staged.get("executable", ""))
        try:
            ready = exe.resolve().is_relative_to(state_path(source, port).parent.resolve()) and exe.is_file() and exe.stat().st_size == staged.get("bytes") and unchanged_digest(exe) == staged.get("sha256")
        except OSError:
            ready = False
    return {"changes": changes, "ready": ready, "manifest": str(state_path(source, port)) if ready else None,
            "sourceHashes": current, "builtAt": staged.get("builtAt"), **build_status(source, port)}


def prepare(source: Path, port: int, progress, running: dict | None = None, *, deadline: float | None = None) -> dict:
    deadline = deadline or time.monotonic() + BUILD_LIMIT_SECONDS
    before = inputs(source)
    known = status(source, port, running)
    if not known["changes"] and not known["ready"]:
        return known
    if known["ready"]:
        manifest = read(state_path(source, port))
        if digest(Path(manifest["executable"])) == manifest.get("sha256"):
            return known
    progress("building", "Building the desktop window; your service and chats keep running")
    folder = state_path(source, port).parent / time.strftime("%Y%m%d-%H%M%S")
    folder.mkdir(parents=True, exist_ok=False)
    env = dict(os.environ)
    saved = read(state_path(source, port).parent / "build-settings.json")
    env.update({key: value for key, value in saved.items() if key in BUILD_ENV and isinstance(value, str)})
    env.pop("NEYVIA_UI_STATE_ROOT", None)
    env.pop("NEYVIA_UI_BACKEND_URL", None)
    env["NEYVIA_PC_SERVICE_PORT"] = str(port)
    from .neyvia_apply import build_interface
    build_interface(source, folder / "web", progress, env=env, runner=lambda *args, **kw: run_build(*args, deadline=deadline, **kw))
    env.setdefault("CARGO_BUILD_JOBS", "2")
    env.setdefault("CARGO_TARGET_DIR", str(source / ".agent_control" / "build" / "desktop-shell"))
    # Developers may use the dev profile locally; production Apply defaults to release.
    profile = env.get("NEYVIA_DESKTOP_BUILD_PROFILE", "release")
    if profile not in {"dev", "release"}:
        raise ValueError("Choose the dev or release desktop build profile.")
    overlay = json.loads(env.get("TAURI_CONFIG", "{}"))
    overlay.setdefault("build", {})["frontendDist"] = os.path.relpath(folder / "web", source / "src-tauri").replace("\\", "/")
    overlay.setdefault("bundle", {})["resources"] = []
    env["TAURI_CONFIG"] = json.dumps(overlay)
    cargo = shutil.which("cargo") or str(Path.home() / ".cargo" / "bin" / "cargo.exe")
    args = [cargo, "build", "--locked", "--manifest-path", str(source / "src-tauri" / "Cargo.toml"),
            "--bin", "neyvia-desktop", "--features", "custom-protocol", "--profile", profile]
    if profile == "dev":
        # Keep local verification affordable on a PC running agent sessions.
        # This only omits this crate's debug symbols, not checks or features.
        args.extend(["--config", "profile.dev.package.neyvia-desktop.debug=0"])
    if os.name == "nt" and not shutil.which("cl"):
        candidates = sorted((Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Microsoft Visual Studio").glob("*/*/VC/Auxiliary/Build/vcvars64.bat"))
        if not candidates:
            raise RuntimeError("The desktop build needs the Visual Studio C++ build tools. The running app was not changed.")
        # A batch file avoids CreateProcess/list2cmdline quoting the nested
        # vcvars command as a literal filename (paths contain spaces).
        batch = folder / "build.cmd"
        command = " ".join('"' + argument.replace('"', '""').replace('%', '%%') + '"' for argument in args)
        batch.write_text(f'@echo off\ncall "{candidates[-1]}" >nul\nif errorlevel 1 exit /b %errorlevel%\n{command}\nexit /b %errorlevel%\n', encoding="utf-8")
        args = windows_command_line([str(batch)])  # /c alone takes the quotes off a path with ( ) in it
    with (folder / "build.log").open("w", encoding="utf-8") as log:
        result = run_build(args, cwd=source, env=env, stdout=log, stderr=log, deadline=deadline, **hidden_windows_subprocess_kwargs())
    if result.returncode:
        raise RuntimeError("The desktop window did not build. The running app was not changed. See the local desktop build log.")
    if inputs(source) != before:
        raise RuntimeError("The desktop source changed while building. Apply update again; the running window was not changed.")
    built = Path(env["CARGO_TARGET_DIR"]) / ("debug" if profile == "dev" else profile) / ("neyvia-desktop.exe" if os.name == "nt" else "neyvia-desktop")
    exe = folder / built.name
    shutil.copy2(built, exe)
    manifest = {"executable": str(exe), "sha256": digest(exe), "bytes": exe.stat().st_size,
                "sourceHashes": before, "builtAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    atomic_write_text(state_path(source, port), json.dumps(manifest, indent=2))
    return status(source, port, running)


def finish_legacy(source: Path, port: int) -> dict:
    """Bootstrap shells predating desktop_shell_restart; their existing exit API closes them."""
    if os.name != "nt":
        raise ValueError("Desktop replacement is currently available on Windows.")
    import psutil
    folder = state_path(source, port).parent.resolve()
    staged = read(state_path(source, port))
    artifact = Path(staged.get("executable", "")).resolve()
    if not artifact.is_file() or not artifact.is_relative_to(folder) or digest(artifact) != staged.get("sha256"):
        raise ValueError("The prepared desktop files changed. Apply update again.")
    # Do not accept a caller-supplied PID or executable. Only the normal installed desktop.
    installation = Path(os.environ.get("LOCALAPPDATA", "")) / "Neyvia"
    targets = {(installation / name).resolve() for name in ("Neyvia.exe", "neyvia-desktop.exe")}
    owners = []
    for process in psutil.process_iter(["pid", "exe"]):
        if process.info["exe"] and Path(process.info["exe"]).resolve() in targets:
            owners.append(process)
    if len(owners) != 1:
        raise ValueError("Keep one installed Neyvia desktop open, then try again.")
    owner = owners[0]
    try:
        target = Path(owner.exe())
    except (psutil.NoSuchProcess, psutil.AccessDenied):
        raise ValueError("The desktop window closed before it could restart. Open it and try again.") from None
    nonce = str(time.time_ns())
    config = json.loads(os.environ.get("TAURI_CONFIG", "{}"))
    identifier = config.get("identifier") or json.loads((source / "src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["identifier"]
    # Tauri uses Windows' known folder, which may differ from an inherited
    # APPDATA override in the service. Use the same owner-scoped location.
    import ctypes
    buffer = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 26, None, 0, buffer) != 0:
        raise ValueError("The desktop settings folder is unavailable.")
    settings = Path(buffer.value) / identifier
    settings.mkdir(parents=True, exist_ok=True)
    work = settings / f"shell-swap-{nonce}"
    work.mkdir()
    next_exe = target.with_name(f"neyvia-next-{nonce}.exe")
    shutil.copy2(artifact, next_exe)
    if digest(next_exe) != staged["sha256"]:
        raise ValueError("The desktop copy did not match. The running app was not changed.")
    helper = work / "swap-helper.exe"
    shutil.copy2(artifact, helper)
    if digest(helper) != staged["sha256"]:
        raise ValueError("The desktop helper did not match. The running app was not changed.")
    plan = {"pid": owner.pid, "target": str(target), "next": str(next_exe),
            "previous": str(target.with_name(f"neyvia-previous-{nonce}.exe")),
            "oldSha256": digest(target), "sha256": staged["sha256"], "requireReady": True,
            "receipt": str(settings / "desktop-update.json")}
    plan_path = work / "plan.json"
    atomic_write_text(plan_path, json.dumps(plan))
    process = for_the_person(subprocess.Popen([str(helper), "--neyvia-shell-swap", str(plan_path)],
                                              **hidden_windows_subprocess_kwargs()))  # it opens the new Neyvia window
    return {"readyToExit": True, "helperPid": process.pid}


BUILD_LIMIT_SECONDS = 1200


def settings_dir(source: Path, env=None) -> Path:
    env = os.environ if env is None else env
    config = json.loads(env.get("TAURI_CONFIG", "{}"))
    identifier = config.get("identifier") or json.loads((source / "src-tauri/tauri.conf.json").read_text(encoding="utf-8"))["identifier"]
    if os.name == "nt":
        import ctypes
        buffer = ctypes.create_unicode_buffer(32768)
        if ctypes.windll.shell32.SHGetFolderPathW(None, 26, None, 0, buffer) != 0:
            raise ValueError("The desktop settings folder is unavailable.")
        return Path(buffer.value) / identifier
    return Path(env.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / identifier


def authorize_candidate(source: Path, port: int) -> None:
    manifest = state_path(source, port).resolve(strict=True)
    saved = read(manifest.parent / "build-settings.json")
    settings = settings_dir(source, {**os.environ, **saved})
    settings.mkdir(parents=True, exist_ok=True)
    atomic_write_text(settings / "desktop-candidate.json", json.dumps({"manifest": str(manifest), "port": port}))


def run_build(args, *, deadline, timeout=None, capture_output=False, **kwargs):
    """One deadline for the interface and Cargo; reap only this build's children."""
    import psutil
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError("Desktop build time limit reached")
    if capture_output:
        kwargs.update(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    with subprocess.Popen(args, **kwargs) as process:
        try:
            stdout, stderr = process.communicate(timeout=min(remaining, timeout or remaining))
        except subprocess.TimeoutExpired:
            try:
                children = psutil.Process(process.pid).children(recursive=True)
            except psutil.Error:
                children = []
            for child in reversed(children):
                try: child.kill()
                except psutil.Error: pass
            process.kill()
            process.communicate()
            raise TimeoutError("Desktop build time limit reached") from None
        return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)


def build_status(source: Path, port: int) -> dict:
    saved = read(state_path(source, port).parent / "build.json")
    if saved.get("building"):
        import psutil
        try:
            alive = psutil.Process(saved["pid"]).create_time() == saved.get("processCreated")
        except (psutil.Error, KeyError):
            alive = False
        if not alive:
            return {"building": False, "error": "The desktop build stopped. Apply update again; the running window was not changed."}
    return {key: saved[key] for key in ("building", "error", "message") if key in saved}


def prepare_after_apply(source: Path, port: int) -> dict:
    """A failed or concurrent shell build never changes the outcome of Apply."""
    from .contract_resources import _try_lock, _unlock
    import psutil
    folder = state_path(source, port).parent
    fd = None
    locked = False
    state = {}
    try:
        folder.mkdir(parents=True, exist_ok=True)
        fd = os.open(folder / "build.lock", os.O_RDWR | os.O_CREAT, 0o600)
        locked = _try_lock(fd)
        if not locked:
            return build_status(source, port)
        def progress(_stage, message):
            atomic_write_text(folder / "build.json", json.dumps({"building": True, "error": "", "message": message,
                "pid": os.getpid(), "processCreated": psutil.Process().create_time()}))
        progress("building", "Building the desktop window in the background. Your other updates are complete.")
        result = prepare(source, port, progress, read(folder / "running-inputs.json"),
                         deadline=time.monotonic() + BUILD_LIMIT_SECONDS)
        if result.get("ready"):
            authorize_candidate(source, port)
        state = {"building": False, "error": "", "message": "Desktop restart ready." if result.get("ready") else ""}
    except Exception as exc:
        # The local log retains details; product errors never expose OS paths.
        try:
            import traceback
            atomic_write_text(folder / "build-error.log", traceback.format_exc())
        except OSError:
            pass
        state = {"building": False, "error": "The desktop build took too long. Apply update again; your service and interface updates were kept."
                 if isinstance(exc, (TimeoutError, subprocess.TimeoutExpired)) else
                 "The desktop window could not be built. Check Cargo and the Visual Studio C++ build tools, then apply again. Your service and interface updates were kept.",
                 "message": ""}
    finally:
        if locked:
            try:
                atomic_write_text(folder / "build.json", json.dumps(state))
            except OSError:
                pass
            finally:
                _unlock(fd)
        if fd is not None:
            os.close(fd)
    return state
