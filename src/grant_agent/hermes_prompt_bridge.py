"""File-backed system overlay for the installed Hermes CLI.

Executed with Hermes' own Python, without importing Neyvia dependencies. Hermes
retains its native tools, plugins and permission handling. This is an additive
system overlay, not a claim to replace Hermes' base instructions.
"""
from __future__ import annotations

import hashlib
import importlib
import importlib.util
import inspect
import os
from pathlib import Path
import sys

# Without this the chat's instructions could only be sent as the person's own words, which is never done.
# Hermes cannot take them when it is very old, and not since v0.22.3 (October 2026) either: there a service of Hermes' own, shared
# by all its chats, runs the turn, and the command drops the text without a word.
NOT_TAKEN = "This version of Hermes cannot take the instructions of a Neyvia chat, so your message was not sent. Choose another agent for this chat."


def prepare(folder: str) -> None:
    """What Hermes' own start file does before its first import, when that is a small program (hermes_integration._checkout)."""
    for name in ("PYTHONHOME", "PYTHONPATH", "VIRTUAL_ENV"):
        os.environ.pop(name, None)
    sys.path.insert(0, folder)
    sys._hermes_pin_default_home = True
    importlib.import_module("hermes_bootstrap")  # puts the packages Hermes needs on the path
    if not os.environ.get("HERMES_HOME"):
        os.environ["HERMES_HOME"] = str(importlib.import_module("hermes_constants").get_default_hermes_root())


def takes_instructions() -> bool:
    """Whether the instructions would reach the model: read in Hermes' own files, before anything is sent."""
    said = ""
    for name in ("cli", "hermes_cli.cli_init_mixin", "hermes_cli.cli_agent_setup_mixin"):
        found = importlib.util.find_spec(name)
        if found and found.origin:
            said += Path(found.origin).read_text(encoding="utf-8")
    return "HERMES_EPHEMERAL_SYSTEM_PROMPT" in said and "GatewayAgent" not in said


def main() -> None:
    if len(sys.argv) < 4:
        raise SystemExit("Expected instructions file, SHA-256, and Hermes arguments")
    path, expected = Path(sys.argv[1]), sys.argv[2]
    text = path.read_text(encoding="utf-8")
    if not text.strip() or len(text) > 250000:
        raise SystemExit("Invalid Hermes system instructions")
    if hashlib.sha256(text.encode("utf-8")).hexdigest() != expected:
        raise SystemExit("Hermes system instructions changed before launch")
    # This script lives beside Neyvia's own cli.py. Do not let that directory
    # shadow Hermes' top-level cli module when using its interpreter.
    script_dir = str(Path(__file__).resolve().parent)
    sys.path[:] = [entry for entry in sys.path if str(Path(entry or ".").resolve()) != script_dir]
    try:
        if folder := os.environ.pop("NEYVIA_HERMES_CHECKOUT", ""):
            prepare(folder)
        from hermes_cli.main import main as hermes_main
    except ModuleNotFoundError as missing:
        if (missing.name or "").split(".")[0] != "hermes_cli":
            raise
        raise SystemExit("Neyvia could not find the parts of Hermes it needs. Install Hermes again, then send your message again.") from None
    if not takes_instructions():
        raise SystemExit(NOT_TAKEN)
    # Hermes resolves its session overlay through this function. Bind only this
    # child process, retaining its normal CLI/plugin setup and avoiding Windows'
    # 32767-character environment-variable ceiling. Never edit Hermes' source,
    # shared config, personality, or the user's message.
    try:
        from hermes_cli import personality
        resolver = personality.resolve_ephemeral_system_prompt
    except (ImportError, AttributeError):
        raise SystemExit(NOT_TAKEN) from None
    if list(inspect.signature(resolver).parameters) != ["cfg"]:
        raise SystemExit(NOT_TAKEN)
    os.environ.pop("HERMES_EPHEMERAL_SYSTEM_PROMPT", None)
    personality.resolve_ephemeral_system_prompt = lambda cfg: text
    sys.argv = ["hermes", *sys.argv[3:]]
    hermes_main()


if __name__ == "__main__":
    main()
