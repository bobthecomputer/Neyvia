"""Resolve per-user deployment paths in the shipped feature configurations."""
import json
import os
from pathlib import Path


def load_config(path):
    if os.name == "nt":
        local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local")
    else:
        local = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")

    def expand(value):
        if isinstance(value, dict):
            return {key: expand(item) for key, item in value.items()}
        if isinstance(value, list):
            return [expand(item) for item in value]
        if isinstance(value, str) and value.startswith("{localAppData}/"):
            return str(local / value.removeprefix("{localAppData}/"))
        return value
    return expand(json.loads(path.read_text(encoding="utf-8-sig")))
