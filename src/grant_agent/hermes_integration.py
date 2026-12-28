"""Resolve the installed Hermes runtime and read its native plugin inventory."""
from __future__ import annotations

import ast
import base64
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import zipfile

# Tells hermes_prompt_bridge which folder it has to prepare Hermes from, as Hermes' own start file does.
CHECKOUT = "NEYVIA_HERMES_CHECKOUT"

_CACHE: dict = {}
_LOCK = threading.Lock()


def _checkout(argv: list[str]) -> str:
    """The folder with Hermes' own code when its start file prepares that itself, as Hermes' installer writes it since autumn
    2026: a small program after ``python -I -c``, in a .cmd packed as base64, or inside hermes.exe. It is read, never run."""
    code = argv[argv.index("-c") + 1] if "-c" in argv[:-1] else ""
    try:
        if not code and argv and argv[0].lower().endswith(".exe"):
            with zipfile.ZipFile(argv[0]) as inside:
                code = inside.read("__main__.py").decode("utf-8")
        if packed := re.search(r"b64decode\('([A-Za-z0-9+/=]+)'\)", code):
            code = base64.b64decode(packed[1]).decode("utf-8")
        found = re.search(r"""\bsys\.path\.insert\(0, ('(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")\)""", code)
        folder = ast.literal_eval(found[1]) if found else ""
    except (OSError, KeyError, ValueError, SyntaxError, zipfile.BadZipFile):
        return ""
    return folder if os.path.isabs(folder) and os.path.isfile(os.path.join(folder, "hermes_bootstrap.py")) else ""


def hermes_start(command: str, env: dict) -> tuple[Path, list[str], dict[str, str]]:
    """How to start Hermes without its own ``hermes`` command: (its Python, the words that command adds, what it sets).

    Installers put that command there as a link, as a small start script, or as an .exe that names its Python; the script
    is read, never run. What it sets is kept: it can say which of the person's Hermes folders counts."""
    from .tool_discovery import python_of, start_of
    start, known = python_of(command, env), {**os.environ, **env}
    folder = _checkout(start_of(command, env).argv)
    settings = {**start.env, **({CHECKOUT: folder} if folder else {})}
    explicit = known.get("NEYVIA_HERMES_PYTHON")
    if explicit and Path(explicit).is_file():
        return Path(explicit), start.argv[1:], settings
    if start.unsure:
        raise RuntimeError("The hermes command on this computer is a script that sets something up first, and Neyvia cannot tell what. "
                           "Choose another agent for this chat, or let that command start Hermes directly.")
    if start.argv:
        return Path(start.argv[0]), start.argv[1:], settings
    # A command that does not say where Hermes lies: the places its installers use. Not the top of a drive, where on
    # Windows every account can make a folder.
    home, local = Path.home(), known.get("LOCALAPPDATA")
    places = [*Path(command).resolve().parents[:-1], *(Path(folder) for folder in (start.env.get("HERMES_HOME"), known.get("HERMES_HOME")) if folder),
              home / ".hermes", *([Path(local) / "hermes"] if local else [])]
    for place in places:
        for name in ("bin/python", "Scripts/python.exe"):
            if (found := place / "hermes-agent" / "venv" / name).is_file():
                return found, [], start.env
    raise RuntimeError("Neyvia could not find the parts of Hermes it needs. Install Hermes again, then send your message again.")


def plugin_inventory(*, environment: dict | None = None) -> dict:
    from .proofs_e_release import check_hermes_inventory
    snapshot = os.environ.copy() if environment is None else dict(environment)
    command = shutil.which("hermes", path=snapshot.get("PATH", ""))
    if not command:
        return check_hermes_inventory({"available": False, "plugins": [], "error": "Hermes CLI is not installed"})
    key = (command, snapshot.get("HERMES_HOME", ""))
    with _LOCK:
        cached = _CACHE.get(key)
        if cached and time.monotonic() - cached[0] < 60:
            return check_hermes_inventory(cached[1])
        try:
            result = subprocess.run([command, "plugins", "list", "--json"], capture_output=True,
                                    text=True, encoding="utf-8", timeout=25,
                                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), env=snapshot)
            if result.returncode:
                raise RuntimeError("Hermes plugin listing failed")
            rows = json.loads(result.stdout.lstrip("\ufeff"))
            if not isinstance(rows, list):
                raise ValueError("Hermes returned an invalid plugin inventory")
            # Whitelist public metadata, excluding paths, configuration and credentials.
            plugins = [{key: str(row.get(key) or "") for key in
                        ("name", "description", "version", "status", "source")}
                       for row in rows if isinstance(row, dict)]
            value = {"available": True, "plugins": plugins, "error": ""}
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            value = {"available": False, "plugins": [], "error": type(exc).__name__}
        _CACHE[key] = (time.monotonic(), value)
        return check_hermes_inventory(value)
