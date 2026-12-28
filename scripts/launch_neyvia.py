from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 47880
# requires-python in pyproject.toml: uv.lock has ready-made packages for these versions only.
MIN_PYTHON, PYTHON_BELOW = (3, 12), (3, 15)
VENV = ROOT / ".venv"
VENV_PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
# Top-level modules of the pyproject dependencies; finding them all means the backend can import.
BACKEND_MODULES = [
    "blake3", "cryptography", "ddgs", "jsonschema", "agents", "numpy", "PIL", "psutil", "scipy", "tiktoken",
    "websockets", "pypdf", "pypdfium2", "regex",
]
BACKEND_EXTRAS = ["pdf", "cl"]
if os.name == "nt":
    BACKEND_MODULES += ["comtypes", "winpty", "win32api"]
_PROBE = (
    "import importlib.util, sys; "
    "sys.exit(0 if sys.version_info >= (3, 12) and all(importlib.util.find_spec(m) for m in sys.argv[1:]) else 1)"
)
# This PC's own service is never asked through a proxy: urllib would send even 127.0.0.1 to a configured one.
_LOOPBACK = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def _npm() -> str:
    return "npm.cmd" if os.name == "nt" else "npm"


def _has_backend_modules(python: Path | str) -> bool:
    # The paths as written: .venv/bin/python is a link to the Python that made it, and only the link sees .venv.
    if str(python) == sys.executable:
        return sys.version_info >= (3, 12) and all(importlib.util.find_spec(m) for m in BACKEND_MODULES)
    if not Path(python).exists():
        return False
    return subprocess.run([str(python), "-c", _PROBE, *BACKEND_MODULES], cwd=ROOT, check=False).returncode == 0


def _node_problem() -> str | None:
    """What to do when Node.js is missing or too old to build the interface, or None."""
    advice = "Node.js 22.12 or newer is required: install it from https://nodejs.org, then run this again."
    if not shutil.which(_npm()):
        return advice
    try:
        found = subprocess.run(["node", "--version"], capture_output=True, text=True, check=False).stdout or ""
        major, minor = (int(part) for part in found.strip().lstrip("v").split(".")[:2])
    except (OSError, ValueError):
        return None  # npm is there; let it say what is wrong
    if (major, minor) >= (22, 12) or (major == 20 and minor >= 19):
        return None
    return f"{advice} This is Node.js {found.strip().lstrip('v')}."


def _python_problem() -> str | None:
    """What to do when nothing here can hold the backend, said before the long npm install, or None."""
    if (os.environ.get("NEYVIA_BACKEND_PYTHON") or shutil.which("uv") or MIN_PYTHON <= sys.version_info[:2] < PYTHON_BELOW
            or _has_backend_modules(VENV_PYTHON) or _has_backend_modules(sys.executable)):
        return None
    return (f"Neyvia needs Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} to {PYTHON_BELOW[0]}.{PYTHON_BELOW[1] - 1}, and this is Python "
            f"{sys.version_info[0]}.{sys.version_info[1]}. Install uv, which brings its own Python "
            "(https://docs.astral.sh/uv/), then run this again.")


def ensure_web_dependencies() -> int:
    """Install node_modules on first launch or when package-lock.json changed since the last install."""
    marker = ROOT / "node_modules" / ".package-lock.json"
    lock = ROOT / "package-lock.json"
    if marker.exists() and marker.stat().st_mtime >= lock.stat().st_mtime:
        return 0
    problem = _node_problem()
    if problem:
        print(problem, file=sys.stderr)
        return 1
    print("Installing the web workspace dependencies (first launch only, a few minutes)...", flush=True)
    return subprocess.run([_npm(), "ci", "--no-audit", "--no-fund"], cwd=ROOT, check=False).returncode


def ensure_backend_python() -> str | None:
    """Return an interpreter that can run the backend, creating .venv on first launch."""
    if os.environ.get("NEYVIA_BACKEND_PYTHON"):
        return os.environ["NEYVIA_BACKEND_PYTHON"]
    if _has_backend_modules(VENV_PYTHON):
        return str(VENV_PYTHON)
    if _has_backend_modules(sys.executable):
        return sys.executable
    print("Installing the Python backend into .venv (first launch only, a few minutes)...", flush=True)
    uv = shutil.which("uv")
    if uv:
        # uv brings its own Python when the machine has none that fits.
        extras = [flag for extra in BACKEND_EXTRAS for flag in ("--extra", extra)]
        completed = subprocess.run([uv, "sync", "--frozen", *extras], cwd=ROOT, check=False)
    else:
        problem = _python_problem()
        if problem:
            print(problem, file=sys.stderr)
            return None
        completed = subprocess.run([sys.executable, "-m", "venv", str(VENV)], cwd=ROOT, check=False)
        if completed.returncode == 0:
            completed = subprocess.run(
                [str(VENV_PYTHON), "-m", "pip", "install", "--disable-pip-version-check", "-e",
                 f".[{','.join(BACKEND_EXTRAS)}]"],
                cwd=ROOT,
                check=False,
            )
    if completed.returncode or not _has_backend_modules(VENV_PYTHON):
        print("The Python backend could not be installed; see the output above.", file=sys.stderr)
        return None
    return str(VENV_PYTHON)


def _reachable(url: str) -> bool:
    try:
        with _LOOPBACK.open(url, timeout=1.5) as response:
            response.read()  # to the end: hanging up in the middle looks like a fault in the service's log
            return 200 <= response.status < 500
    except (OSError, urllib.error.URLError):
        return False


def _port_in_use(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=2):
            return True
    except OSError:
        return False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _is_neyvia(base_url: str) -> bool:
    try:
        with _LOOPBACK.open(f"{base_url}/api/health", timeout=10) as response:
            return json.loads(response.read(65536)).get("backend") == "fluxio-web"
    except (OSError, ValueError, AttributeError, urllib.error.URLError):
        return False


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except (OSError, OverflowError):
        return False


def _went_on_as(port: int, before: int, since: float) -> int | None:
    """The service that an update started in place of ``before``, or None when no update ended it. On Windows Neyvia's own
    launcher keeps the next one, so there is nothing to go on with here."""
    updates = ROOT / ".agent_control" / "neyvia-update"
    deadline = time.monotonic() + 600
    while os.name != "nt" and time.monotonic() < deadline:
        found = []
        for file in (updates / f"port-{port}" / "supervisor" / "service.json",
                     (updates if port == 47881 else updates / f"port-{port}") / "apply.json"):
            try:
                found.append(json.loads(file.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                found.append({})
        service, job = found
        # A number written down before this window opened can belong to any other program by now.
        if service.get("pid") not in (None, before) and service.get("at", 0) > since and _alive(service["pid"]):
            return service["pid"]
        if job.get("stage") not in {"restarting", "rolling_back"} or not job.get("pid") or not _alive(job["pid"]):
            return None
        time.sleep(0.2)
    return None


def _until_it_ends(process: subprocess.Popen, port: int, since: float) -> int:
    """Wait for the service, also through updates that restart it, so that Ctrl+C here still stops the Neyvia that runs."""
    code, pid = process.wait(), process.pid
    while (pid := _went_on_as(port, pid, since)) is not None:
        print("An update restarted Neyvia. It goes on; Ctrl+C here still stops it.", flush=True)
        try:
            while _alive(pid):
                time.sleep(0.5)
        except KeyboardInterrupt:
            os.kill(pid, signal.SIGTERM)
            raise
        code = 0
    return code


def _asked_to_end(*_signal) -> None:
    """Told to end by another program: the same as Ctrl+C here, or the service would go on without anyone who can stop it."""
    raise KeyboardInterrupt


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and launch the local Neyvia operator shell.")
    parser.add_argument("--host", default=DEFAULT_HOST)
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--no-build", action="store_true")
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--no-install", action="store_true",
                        help="Do not install missing npm or Python dependencies")
    parser.add_argument("--setup-only", action="store_true",
                        help="Install dependencies and build the web UI, then exit without starting Neyvia")
    parser.add_argument("--startup-timeout", type=float, default=600,
                        help="Seconds to wait for a cold local backend (default: 600)")
    args = parser.parse_args()
    if args.startup_timeout <= 0:
        parser.error("--startup-timeout must be positive")
    if not 1 <= args.port <= 65535:
        parser.error("--port must be a number from 1 to 65535")

    # A service that listens on every address is still opened on this PC's own one.
    local_host = "127.0.0.1" if args.host in {"", "0.0.0.0", "::"} else args.host
    base_url = f"http://[{local_host}]:{args.port}" if ":" in local_host else f"http://{local_host}:{args.port}"
    control_url = f"{base_url}/control"
    if not args.setup_only and _port_in_use(local_host, args.port):
        # Said before anything is installed or built: a build would replace the files the running copy serves.
        if _is_neyvia(base_url):
            if not args.no_browser:
                webbrowser.open(control_url)
            print(f"Neyvia is already running at {control_url}", flush=True)
            return 0
        print(f"Another program already uses port {args.port}. Choose a free one, for example: --port {_free_port()}", file=sys.stderr)
        return 98

    python = os.environ.get("NEYVIA_BACKEND_PYTHON") or (str(VENV_PYTHON) if VENV_PYTHON.exists() else sys.executable)
    if not args.no_install:
        problem = _python_problem()
        if problem:
            print(problem, file=sys.stderr)
            return 1
        installed = ensure_web_dependencies()
        if installed:
            return installed
        python = ensure_backend_python()
        if python is None:
            return 1

    if not args.no_build:
        if not shutil.which(_npm()):
            print(_node_problem(), file=sys.stderr)
            return 1
        build = subprocess.run([_npm(), "run", "frontend:build"], cwd=ROOT, check=False)
        if build.returncode:
            return build.returncode
    if args.setup_only:
        start = "npm run neyvia" if shutil.which("uv") else f"{Path(sys.executable).name} scripts/launch_neyvia.py"
        print(f"Neyvia is installed. Start it with: {start}")
        return 0
    if args.no_build and not os.environ.get("FLUXIO_STATIC_ROOT") and not (ROOT / "web" / "dist" / "index.html").is_file():
        print("The interface has not been built yet. Run this again without --no-build.", file=sys.stderr)
        return 1

    env = os.environ.copy()
    env["NEYVIA_WEB_HOST"] = args.host
    env["NEYVIA_WEB_PORT"] = str(args.port)
    since = time.time()
    signal.signal(signal.SIGTERM, _asked_to_end)
    # The data folder is named, so that an update finds the chats at work there before it restarts this service.
    process = subprocess.Popen([python, str(ROOT / "scripts" / "run_web_backend.py"),
                                "--root", os.environ.get("FLUXIO_WORKSPACE_ROOT") or str(ROOT)], cwd=ROOT, env=env)
    try:
        deadline = time.monotonic() + args.startup_timeout
        print("Starting the local service; a first source launch may need a few minutes.", flush=True)
        while time.monotonic() < deadline:
            if process.poll() is not None:
                return int(process.returncode or 1)
            if _reachable(control_url):
                if not args.no_browser:
                    webbrowser.open(control_url)
                print(f"Neyvia is ready at {control_url}\nKeep this window open. Ctrl+C stops Neyvia.", flush=True)
                return _until_it_ends(process, args.port, since)
            time.sleep(0.2)
        print(f"Backend did not become ready at {control_url}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()


if __name__ == "__main__":
    raise SystemExit(main())
