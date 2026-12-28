"""Grant Agent Harness package.

Public service classes stay available from :mod:`grant_agent`, but they are
loaded only when requested.  Entry points such as the web backend and workers
can therefore expose health/readiness without importing the full autonomous
engine and capability stack first.
"""

from __future__ import annotations

import os
import sys
from importlib import import_module
from typing import Any

if os.environ.get("NEYVIA_WALLED") == "1":
    # A check or a build (worker_wall.strip_live) never reaches the Neyvia in use, also when code in it forgot to name
    # its own service and fell back to the usual address.
    def _never_live(event: str, args: tuple) -> None:
        if event == "socket.connect" and isinstance(args[1], tuple) and args[1][1] in (47880, 47881):
            raise PermissionError("A check or a build does not talk to the Neyvia in use (port %d)." % args[1][1])
    sys.addaudithook(_never_live)


def _speak_utf8() -> None:
    """Neyvia's own programs read and write UTF-8 when they talk through a pipe or into a file.

    Python uses the code page of the Windows installation there: an accented prompt arrived as wrong letters, one with
    a curly quote or an emoji stopped the turn, and printing a folder named 李伟 or Łukasz ended the program. Every part
    of Neyvia that runs as a program of its own passes through here, whoever starts it. It is not done with an
    environment variable: that would reach the person's own programs too. A terminal keeps its own encoding.
    """
    for name in ("stdin", "stdout", "stderr"):
        stream = getattr(sys, name)
        if stream is None or stream is not getattr(sys, f"__{name}__"):
            continue  # a program without a window has none; a test or a tool put its own there
        try:
            if stream.isatty() or stream.encoding.lower().replace("-", "") == "utf8":
                continue
            stream.reconfigure(encoding="utf-8", errors="strict" if name == "stdin" else "backslashreplace")
        except (AttributeError, OSError, ValueError):  # closed, or something was already read from it
            continue


_speak_utf8()


_PUBLIC_EXPORTS = {
    "AutonomousEngine": (".engine", "AutonomousEngine"),
    "AgentConstitution": (".constitution", "AgentConstitution"),
    "PreflightPolicy": (".constitution", "PreflightPolicy"),
    "CapabilityService": (".capability_service", "CapabilityService"),
    "ComputerUseTwinService": (".computer_use_twin", "ComputerUseTwinService"),
    "ComputerUseVerifierService": (
        ".computer_use_verifier",
        "ComputerUseVerifierService",
    ),
    "DurableContextEngine": (".context_engine", "DurableContextEngine"),
    "ContextWindowManager": (".context_manager", "ContextWindowManager"),
    "ModelVisibleContext": (".context_microkernel", "ModelVisibleContext"),
    "MemoryStore": (".memory", "MemoryStore"),
    "ModelToolIntelligence": (
        ".model_tool_intelligence",
        "ModelToolIntelligence",
    ),
    "SessionStore": (".session_store", "SessionStore"),
}

__all__ = list(_PUBLIC_EXPORTS)


def __getattr__(name: str) -> Any:
    target = _PUBLIC_EXPORTS.get(name)
    if target is None:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    module_name, attribute_name = target
    value = getattr(import_module(module_name, __name__), attribute_name)
    from .proofs_d_runtime import check_package_export
    check_package_export(name, attribute_name, value)
    globals()[name] = value
    return value


def __dir__() -> list[str]:
    return sorted(set(globals()) | set(__all__))
