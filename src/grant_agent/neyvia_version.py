"""Neyvia's version, read from one place by everything that shows, sends or compares it.

``package.json`` holds the number; ``scripts/set_version.py`` writes it there and everywhere else it has to stand. An
installed app has no ``package.json``: the installer's ``VERSION`` file is made from it. Standard library only, because
the light and the full entry points both start with this.
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def app_version() -> str:
    """The version of this Neyvia build (env override, then VERSION, then package.json); "" when nothing says it."""
    override = os.environ.get("NEYVIA_APP_VERSION", "").strip()
    if override:
        return override
    root = Path(__file__).resolve().parents[2]
    try:  # an installed backend carries the version the bundle script staged
        staged = (root / "VERSION").read_text(encoding="utf-8").strip()
        if staged:
            return staged
    except OSError:
        pass
    try:
        return str(json.loads((root / "package.json").read_text(encoding="utf-8")).get("version") or "")
    except (OSError, ValueError):
        pass
    from importlib.metadata import PackageNotFoundError, version  # the Python package on its own, without its checkout
    try:
        return version("neyvia-runtime")
    except PackageNotFoundError:
        return ""


NEYVIA_AGENT_VERSION = app_version() or "0.0.0"
