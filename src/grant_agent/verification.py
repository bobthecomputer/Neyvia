from __future__ import annotations

import importlib.util
import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path

from .models import VerificationResult
from .safety import risk_level_for_command
from .saved_keys import without
from .subprocess_utils import cmd_folder, hidden_windows_subprocess_kwargs
from .tool_discovery import command_env
from .proofs_e_sv import enforced


class VerificationRunner:
    def __init__(self, default_timeout_seconds: int = 120) -> None:
        self.default_timeout_seconds = default_timeout_seconds

    @enforced("sv.verification.result")
    def run(self, commands: list[str], workdir: Path, *, approved: tuple[str, ...] = ()) -> list[VerificationResult]:
        """``approved``: the high-risk commands, word for word, that the person said yes to for this one time."""
        results: list[VerificationResult] = []
        pytest_python = _resolve_pytest_python(workdir)
        for command in commands:
            normalized_command = _normalize_verification_command(command, pytest_python)
            risk_level = risk_level_for_command(normalized_command)
            if risk_level == "high" and command not in approved:
                results.append(
                    VerificationResult(
                        command=normalized_command,
                        return_code=126,
                        stdout="",
                        stderr="Blocked high-risk command by safety policy.",
                        duration_ms=0,
                        status="blocked",
                        risk_level=risk_level,
                    )
                )
                continue

            start = time.monotonic()
            try:
                completed = subprocess.run(  # noqa: S603
                    normalized_command,
                    shell=True,
                    cwd=cmd_folder(workdir),
                    env=without(command_env()),  # Neyvia's saved keys are not for the project's checks
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="console",
                    timeout=self.default_timeout_seconds,
                    check=False,
                    **hidden_windows_subprocess_kwargs(),
                )
            except subprocess.TimeoutExpired as exc:
                duration_ms = int((time.monotonic() - start) * 1000)
                stdout = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else str(exc.stdout or "")
                stderr = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else str(exc.stderr or "")
                timeout_note = f"Command timed out after {self.default_timeout_seconds} seconds."
                results.append(
                    VerificationResult(
                        command=normalized_command,
                        return_code=124,
                        stdout=stdout.strip(),
                        stderr=(f"{stderr.strip()}\n{timeout_note}".strip()),
                        duration_ms=duration_ms,
                        status="timeout",
                        risk_level=risk_level,
                    )
                )
                continue
            except NotADirectoryError as exc:
                results.append(
                    VerificationResult(
                        command=normalized_command,
                        return_code=126,
                        stdout="",
                        stderr=str(exc),
                        duration_ms=int((time.monotonic() - start) * 1000),
                        status="executed",
                        risk_level=risk_level,
                    )
                )
                continue

            duration_ms = int((time.monotonic() - start) * 1000)
            results.append(
                VerificationResult(
                    command=normalized_command,
                    return_code=completed.returncode,
                    stdout=completed.stdout.strip(),
                    stderr=completed.stderr.strip(),
                    duration_ms=duration_ms,
                    status="executed",
                    risk_level=risk_level,
                )
            )
        return results


def shell_text(path: str) -> str:
    """``path`` to stand between "..." in a shell line. A POSIX shell still reads $(...) and `...` there, and a project
    folder can be called that."""
    return path if os.name == "nt" else re.sub(r'(["$`\\])', r"\\\1", path)


@enforced("sv.verification.normalize")
def _normalize_verification_command(command: str, pytest_python: str) -> str:
    text = str(command or "").strip()
    if not text:
        return text
    pytest_python = shell_text(pytest_python)
    if text == "pytest" or text.startswith("pytest "):
        suffix = text[len("pytest") :].strip()
        return f'"{pytest_python}" -m pytest {suffix}'.strip()
    if text == "python -m pytest" or text.startswith("python -m pytest "):
        suffix = text[len("python -m pytest") :].strip()
        return f'"{pytest_python}" -m pytest {suffix}'.strip()
    return text


def _has_pytest(python: str | Path) -> bool:
    """Whether this Python has pytest, without starting it: asking about a project must not run the project's files."""
    if str(python) == sys.executable:
        try:
            return importlib.util.find_spec("pytest") is not None
        except (ImportError, ValueError):
            return False
    folder = Path(python).parent
    return Path(python).exists() and any((folder / name).exists() for name in ("pytest", "pytest.exe"))


def _resolve_pytest_python(workdir: Path) -> str:
    python = ("Scripts", "python.exe") if sys.platform == "win32" else ("bin", "python")
    candidates = (sys.executable, *(workdir.joinpath(name, *python) for name in (".venv", "venv")))
    return next((str(candidate) for candidate in candidates if _has_pytest(candidate)), sys.executable)


@enforced("sv.verification.discovery")
def detect_default_verification_commands(workdir: Path, *, pytest_python: str | None = None) -> list[str]:
    commands: list[str] = []
    has_pyproject = (workdir / "pyproject.toml").exists()
    has_tests_dir = (workdir / "tests").exists()
    if has_pyproject and (workdir / "src").exists():
        commands.append("python -m compileall -q src")
    if has_pyproject and has_tests_dir:
        if _has_pytest(pytest_python or _resolve_pytest_python(workdir)):
            commands.append("pytest tests -q")
        else:
            commands.append("python -m unittest discover -s tests")
    package_json_path = workdir / "package.json"
    if package_json_path.exists():
        try:
            package_payload = json.loads(package_json_path.read_text(encoding="utf-8"))
        except ValueError:
            package_payload = {}
        scripts = package_payload.get("scripts", {}) if isinstance(package_payload, dict) else {}
        if isinstance(scripts, dict):
            if "frontend:build" in scripts:
                commands.append("npm run frontend:build")
            elif "build" in scripts:
                commands.append("npm run build")
    return commands
