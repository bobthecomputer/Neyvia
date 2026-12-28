from __future__ import annotations

import sys
from pathlib import Path


def _plain(value: str) -> str:
    # The desktop app can start this script with extended-length paths (\\?\C:\...). Many parts of the service
    # (SQLite URIs, git checks, path comparisons) break on them, so every path argument is made plain first.
    return value[4:] if value.startswith("\\\\?\\") and not value.upper().startswith("\\\\?\\UNC\\") else value


sys.argv = [_plain(arg) for arg in sys.argv]


def _normal_priority() -> None:
    """Run the service at normal CPU and disk priority (11 Nov).

    The logon task starts the supervisor with Task Scheduler's default priority 7: below-normal CPU and low disk
    priority, inherited by this service and every chat it starts. Whenever the disk was busy (scratch services,
    the pagefile, builds), every SQLite read in the service starved: sign-in took 19 s, chat reads hit their 30 s
    limit and the app showed "Reconnecting to Neyvia". Children started from here inherit the normal priority.
    """
    if sys.platform != "win32":
        return
    try:
        import ctypes
        kernel, ntdll = ctypes.windll.kernel32, ctypes.windll.ntdll
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        process = ctypes.c_void_p(kernel.GetCurrentProcess())
        if kernel.GetPriorityClass(process) in (0x40, 0x4000):  # idle, below normal
            kernel.SetPriorityClass(process, 0x20)  # normal
        io_priority = ctypes.c_ulong(2)
        current = ctypes.c_ulong(2)
        ntdll.NtQueryInformationProcess(process, 33, ctypes.byref(current), 4, None)  # ProcessIoPriority
        if current.value < 2:
            ntdll.NtSetInformationProcess(process, 33, ctypes.byref(io_priority), 4)
    except Exception:
        pass


def _room_for_files() -> None:
    """macOS lets a program started by an app hold 256 files open; the service needs more (24 Dec).

    Thirty-two chat histories kept warm are about 190 files by themselves. With many chats and linked devices the rest
    ran out: sign-in could not open its own database, so phones and other PCs were refused at random and pages failed.
    1024 is as far as select() can count, which a few of the service's own checks still use.
    """
    if sys.platform == "win32":
        return
    try:
        import resource
        soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
        want = 1024 if hard == resource.RLIM_INFINITY else min(1024, hard)
        if soft != resource.RLIM_INFINITY and soft < want:
            resource.setrlimit(resource.RLIMIT_NOFILE, (want, hard))
    except (ImportError, OSError, ValueError):
        pass


if __name__ == "__main__":
    _room_for_files()
    _normal_priority()
    # numpy and scipy each bring a maths library that sets aside 32 MB per processor thread the moment it loads: 1 GB
    # on a 32-thread PC for a few small products a day. One thread is also faster for products that small (15 Dec).
    import os
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
ROOT = Path(_plain(str(Path(__file__).resolve()))).parents[1]


def _live_release() -> dict | None:
    """The release the live port should run, when this editable copy was started on it without one.

    10 Nov: after a restart the desktop app found nothing answering yet (the logon supervisor was still starting)
    and started this source folder on 47881. Live then ran unreleased edits and web/dist, and Apply refused with
    "could not keep the running version for rollback". The live port now always runs the release Apply pointed at.
    """
    import json
    import os
    argv = sys.argv[1:]
    port = argv[argv.index("--port") + 1] if "--port" in argv[:-1] else ""
    if port != "47881" or "--static-root" in argv or os.environ.get("NEYVIA_EDITABLE_SERVICE") == "1":
        return None
    pointer = Path(os.environ.get("LOCALAPPDATA", "")) / "Neyvia" / "controller-supervisor" / "release.json"
    try:
        release = json.loads(pointer.read_text(encoding="utf-8"))
        entry, static = Path(release["entry"]), Path(release["staticRoot"])
        same_tree = Path(release.get("source") or "").resolve() == ROOT.resolve()
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not same_tree or not entry.is_file() or not static.is_dir() or entry.resolve() == Path(__file__).resolve():
        return None
    return {"entry": str(entry), "staticRoot": str(static)}


_release = _live_release() if __name__ == "__main__" else None
if _release:
    import subprocess
    raise SystemExit(subprocess.call([sys.executable, _release["entry"], *sys.argv[1:], "--static-root", _release["staticRoot"]]))

SRC = ROOT / "src"
# A service-launched task can inherit both the frozen release and editable
# checkout in PYTHONPATH. Always load this entrypoint's backend first.
if str(SRC) in sys.path:
    sys.path.remove(str(SRC))
sys.path.insert(0, str(SRC))

import argparse
import os
_bootstrap = argparse.ArgumentParser(add_help=False)
_bootstrap.add_argument("--root", default=os.environ.get("FLUXIO_WORKSPACE_ROOT"))
_bootstrap.add_argument("--port")
_bootstrap_args, _ = _bootstrap.parse_known_args()
# Only the Apply child released by the frozen compile barrier gets this exact root.
# Consume it here so a subprocess cannot inherit the exemption.
precompiled = os.environ.pop("NEYVIA_APPLY_PRECOMPILED_PREVIEW", "") == str(ROOT)
preview = (_bootstrap_args.port not in (None, "47881") and _bootstrap_args.root
           and _bootstrap_args.root == os.environ.get("NEYVIA_APPLY_PREVIEW_ROOT"))
if not (preview and precompiled):
    from grant_agent.local_provisioning import ensure_bytecode
    try:
        ensure_bytecode(ROOT)
    except (OSError, RuntimeError) as exc:  # compiled files only save time; a folder nobody may write to has none
        print(f"Neyvia could not store its compiled files, so it starts more slowly: {exc}", file=sys.stderr, flush=True)
else:
    # The worker proves backend/src. Provision the one script outside that tree too.
    import compileall
    entry = ROOT / "scripts/fixcl_verify.py"
    if entry.exists() and not compileall.compile_file(str(entry), quiet=2):
        raise RuntimeError("Local CL entry bytecode provisioning failed")

# Select explicit state before importing the backend; persisted privacy applies
# to import-time helpers too. Embedded callers install again in the constructor.
if _bootstrap_args.root:
    if os.environ.get("NEYVIA_PROOF_CREDENTIAL_GUARD") == "1":
        from grant_agent.proof_credential_guard import install as install_proof_guard
        install_proof_guard(Path(_bootstrap_args.root))
    from grant_agent.local_network_policy import install
    install(Path(_bootstrap_args.root))

if _bootstrap_args.root:
    from grant_agent.runtime_memory import start as start_memory_observer
    start_memory_observer(Path(_bootstrap_args.root))

from grant_agent.process_tree import quicken_psutil
from grant_agent.quick_turns import take_quick_turns
from grant_agent.web_backend import main
from grant_agent.connected_sessions import codex_host

quicken_psutil()
if __name__ == "__main__":
    take_quick_turns()  # a person's press is many small steps; without this each one waits behind background work

# Codex's app-server runs outside this service's process tree, so a restart leaves Codex turns and the commands
# they run going; the next service follows them (connected_sessions/codex_host.py). Not inherited by children.
codex_host.IN_SERVICE = os.environ.get("NEYVIA_PROOF_CREDENTIAL_GUARD") != "1"


if __name__ == "__main__":
    raise SystemExit(main())
