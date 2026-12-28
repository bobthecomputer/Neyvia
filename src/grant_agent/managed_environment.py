"""Build, repair and fill Neyvia's private Python environment, one set-up at a time.

The desktop program (``src-tauri/src/runtime_env.rs``) runs this file by its path with a Python it found on the computer,
before any package exists, so it uses the standard library only. ``runtime/setup.lock`` is held from the first look at the
environment until the packages are in. The set-up goes on when Neyvia is closed meanwhile; a Neyvia opened again then waits
here for it instead of writing into the same folder. The answer is one line of JSON.

    python managed_environment.py --venv <dir> --requirements <file> --lowest 3.12 --highest 3.14 [--needs numpy ...]
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import os
import shutil
import subprocess
import sys
import sysconfig
import time
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MARKER = ".neyvia-requirements.json"  # what the environment was filled from; also read by venv_sync.py and runtime_env.rs
MARKER_SCHEMA = "neyvia.venv_requirements.v1"
UNFINISHED = ".neyvia-setup-unfinished"  # there while pip writes packages, so one that was cut off or failed half-way is noticed
LOCK = "setup.lock"


class SetupError(RuntimeError):
    """The set-up could not finish; the text is for the person."""


class NeedsOtherPython(SetupError):
    """The environment must be built again, which its own Python cannot do."""


def venv_python(venv: Path) -> Path:
    return venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _try_lock(handle: Any) -> bool:
    """Take the lock now, or say that another process has it. A disk without locks does not stop the set-up."""
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as error:
        return error.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK)
    return True


@contextmanager
def setup_lock(venv: Path, wait_seconds: float = 1800) -> Iterator[tuple[int, ...]]:
    """One set-up at a time. Yields the file handles a child process must keep open to hold the lock with us."""
    venv.parent.mkdir(parents=True, exist_ok=True)
    with open(venv.parent / LOCK, "a+b") as handle:
        deadline = time.monotonic() + wait_seconds
        while not _try_lock(handle):
            if time.monotonic() >= deadline:
                raise SetupError("Another Neyvia is still installing its Python packages. Wait until it has finished, "
                                 "then open Neyvia again.")
            time.sleep(0.25)
        if os.name != "nt":
            # The installer inherits the lock, so it stays locked even if this process alone is stopped. Closing gives it back.
            yield (handle.fileno(),)
            return
        try:
            yield ()  # a Windows lock belongs to this process only
        finally:
            import msvcrt
            handle.seek(0)
            with suppress(OSError):
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)


def run(command: list[str], keep: tuple[int, ...] = ()) -> subprocess.CompletedProcess[str]:
    """Run a Python without the settings another program left in the account's environment."""
    env = {key: value for key, value in os.environ.items()
           if key.upper() not in {"PYTHONHOME", "PYTHONPATH", "PYTHONDONTWRITEBYTECODE"}}
    env["PYTHONUTF8"] = "1"  # pip names folders, and a Windows code page may lack the letters of the account's own
    options: dict[str, Any] = {"pass_fds": keep} if keep else {}
    return subprocess.run(command, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, env=env,
                          stdin=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **options)


def has_pip(python: Path, keep: tuple[int, ...] = ()) -> bool:
    try:
        return run([str(python), "-P", "-m", "pip", "--version"], keep).returncode == 0
    except OSError:  # the program itself is damaged
        return False


def give_pip(python: Path, keep: tuple[int, ...] = ()) -> bool:
    """Put pip back from the copy inside Python itself; nothing is downloaded and no package is lost."""
    try:
        run([str(python), "-P", "-m", "ensurepip", "--upgrade", "--default-pip"], keep)
    except OSError:
        return False
    return has_pip(python, keep)


# What packages for a Python must be built for: 64-bit, 32-bit or ARM Windows, elsewhere the processor. As in runtime_env.rs.
BUILD = ("(sysconfig.get_platform() if os.name == 'nt' else os.uname().machine)"
         " + ('-free-threaded' if sysconfig.get_config_var('Py_GIL_DISABLED') else '')")


def _build() -> str:
    return (sysconfig.get_platform() if os.name == "nt" else os.uname().machine) + (
        "-free-threaded" if sysconfig.get_config_var("Py_GIL_DISABLED") else "")


def _usable(python: Path, lowest: tuple[int, int], highest: tuple[int, int], keep: tuple[int, ...]) -> bool:
    """The environment's Python starts, is a version the packages exist for, and is the same build as this one, which was
    chosen because the packages fit it. An environment made with, say, a 32-bit Python can never be filled."""
    if not python.is_file():
        return False
    for attempt in range(2):  # a busy computer can refuse one start; that is no reason to build everything again
        if attempt:
            time.sleep(1)
        try:
            done = run([str(python), "-P", "-c", f"import os, sys, sysconfig; print(*sys.version_info[:2], {BUILD})"], keep)
        except OSError:
            continue
        words = done.stdout.split()
        if done.returncode == 0 and len(words) == 3:
            return lowest <= (int(words[0]), int(words[1])) <= highest and words[2] == _build()
    return False


def _create(venv: Path, keep: tuple[int, ...]) -> None:
    if Path(sys.prefix).resolve() == venv.resolve():
        raise NeedsOtherPython("Neyvia's Python environment must be built again, and no other Python was found to do it.")
    done = run([sys.executable, "-P", "-m", "venv", "--clear", str(venv)], keep)
    if done.returncode != 0:
        raise SetupError(f"Creating Neyvia's Python environment at {venv} failed:\n{(done.stderr or done.stdout).strip()}")
    if not venv_python(venv).is_file():
        raise SetupError(f"Neyvia's Python environment was reported as created, but there is no Python at {venv_python(venv)}.")


def forget_unfinished_packages(venv: Path) -> None:
    """pip writes a package's RECORD last. Without a whole one the package was cut off: pip would call it installed, and could
    not replace it either. Its entry goes, so that pip writes the package anew. Finished packages are not touched."""
    for entry in [*venv.glob("lib/python*/site-packages/*.dist-info"), *venv.glob("Lib/site-packages/*.dist-info")]:
        try:
            record = (entry / "RECORD").read_bytes()
        except (FileNotFoundError, NotADirectoryError):
            record = b""
        except OSError:  # held by another program for a moment; that says nothing about the package
            continue
        if not record or b"\0" in record:  # zero bytes are what a power cut leaves of a file just written
            shutil.rmtree(entry, ignore_errors=True)


def wrote_nothing(pip_output: str) -> bool:
    """A failed pip stopped before its first package, most often because there was no connection. After that line the package
    it was writing can be there in part (full disk, a file held by a virus scanner), and pip would call it installed."""
    return "Installing collected packages" not in pip_output


def _install(python: Path, requirements: Path, keep: tuple[int, ...], *, again: bool) -> None:
    forget_unfinished_packages(python.parent.parent)
    command = [str(python), "-P", "-m", "pip", "install", "--disable-pip-version-check", "--require-hashes",
               "--only-binary=:all:", *(["--force-reinstall"] if again else []), "-r", str(requirements)]
    done = run(command, keep)
    if done.returncode != 0:
        if not again and wrote_nothing(done.stdout):
            (python.parent.parent / UNFINISHED).unlink(missing_ok=True)
        raise SetupError(f"Installing Neyvia's Python packages failed:\n{(done.stderr or done.stdout).strip()}\n\n"
                         f"Open Neyvia again to retry, or install them yourself with:\n"
                         f"  \"{python}\" -m pip install -r \"{requirements}\"")


def _missing(python: Path, names: list[str], keep: tuple[int, ...]) -> list[str]:
    code = "import importlib.util as u, sys; print(*(n for n in sys.argv[1:] if u.find_spec(n) is None))"
    done = run([str(python), "-P", "-c", code, *names], keep)
    return done.stdout.split() if done.returncode == 0 else list(names)


def prepare(venv: Path, requirements: Path, *, lowest: tuple[int, int], highest: tuple[int, int], needs: list[str],
            app_version: str = "", wait_seconds: float = 1800) -> list[dict[str, str]]:
    """Leave a working environment with the pinned packages behind, whatever state it was in. Returns the steps done."""
    steps: list[dict[str, str]] = []
    with setup_lock(venv, wait_seconds) as keep:
        python = venv_python(venv)
        state, detail = "already_present", f"Reused {venv}"
        usable = _usable(python, lowest, highest, keep)
        if usable and not has_pip(python, keep):
            usable = give_pip(python, keep)
            state, detail = "repaired", f"Put pip back into {venv}"
        if not usable:
            state, detail = "completed", f"{'Built again' if venv.exists() else 'Created'} {venv}"
            _create(venv, keep)
        steps.append({"step": "create_environment", "state": state, "detail": detail})

        # Packages that a cut-off or failed install left half written look installed to pip, so all are written again.
        unfinished = venv / UNFINISHED
        again = unfinished.exists()
        unfinished.write_bytes(b"")
        _install(python, requirements, keep, again=again)
        missing = _missing(python, needs, keep)
        if missing and not again:  # files deleted since, for example by a virus scanner
            _install(python, requirements, keep, again=True)
            missing = _missing(python, needs, keep)
        unfinished.unlink(missing_ok=True)
        if missing:
            raise SetupError(f"Neyvia installed its Python packages, but these cannot be found afterwards: {', '.join(missing)}. "
                             "A security program may have removed them.")
        steps.append({"step": "install_dependencies", "state": "completed", "detail": f"Installed from {requirements}"})

        text = requirements.read_bytes().replace(b"\r\n", b"\n")
        marker = {"schema": MARKER_SCHEMA, "sha256": hashlib.sha256(text).hexdigest(), "appVersion": app_version,
                  "installedAt": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")}
        draft = venv / f"{MARKER}.tmp"
        draft.write_text(json.dumps(marker, indent=2), encoding="utf-8")
        os.replace(draft, venv / MARKER)
    return steps


def _version(text: str) -> tuple[int, int]:
    major, minor = text.split(".")
    return int(major), int(minor)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Neyvia's private Python environment")
    parser.add_argument("--venv", type=Path, required=True)
    parser.add_argument("--requirements", type=Path, required=True)
    parser.add_argument("--lowest", type=_version, required=True)
    parser.add_argument("--highest", type=_version, required=True)
    parser.add_argument("--needs", nargs="*", default=[])
    parser.add_argument("--app-version", default="")
    args = parser.parse_args(argv)
    try:
        answer: dict[str, Any] = {"ok": True, "steps": prepare(
            args.venv, args.requirements, lowest=args.lowest, highest=args.highest, needs=args.needs, app_version=args.app_version)}
    except (SetupError, OSError) as error:
        answer = {"ok": False, "error": str(error), "needsOtherPython": isinstance(error, NeedsOtherPython)}
    print(json.dumps(answer))
    return 0 if answer["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
