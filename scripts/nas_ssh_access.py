"""The NAS the maintenance scripts sign in to. It is named in a private file on this computer, never in the code."""
from __future__ import annotations

import json
import re
from pathlib import Path, PurePosixPath
from typing import Any

FILE_NAME = "nas_ssh.json"
# Files written before that name carried the login and the address in their own name.
_EARLIER = re.compile(r"nas_([a-z0-9-]+)_(\d{1,3})_(\d{1,3})_(\d{1,3})_(\d{1,3})\.json", re.I)


def access_file(control: Path) -> Path:
    """The private file with the sign-in: nas_ssh.json, or one saved earlier under its old name."""
    if not (control / FILE_NAME).is_file():
        for path in sorted(control.glob("nas_*.json")):
            if _EARLIER.fullmatch(path.name):
                return path
    return control / FILE_NAME


def read_access(path: Path) -> dict[str, Any]:
    """host, port, username, password and remoteRoot from the private file; what is missing is asked for by name."""
    saved = json.loads(path.read_text(encoding="utf-8"))
    earlier = _EARLIER.fullmatch(path.name)
    access = {
        "host": saved.get("host") or (".".join(earlier.groups()[1:]) if earlier else ""),
        "port": int(saved.get("port") or 22),
        "username": saved.get("username") or saved.get("user") or (earlier.group(1) if earlier else ""),
        "password": saved.get("password") or saved.get("secret") or "",
        "remoteRoot": str(saved.get("remoteRoot") or "").rstrip("/"),
    }
    missing = [name for name in ("host", "username") if not access[name]]
    if missing:
        raise ValueError(f"Write the {' and '.join(missing)} of your NAS in {path}.")
    return access


def shared_folder(access: dict[str, Any], path: Path) -> str:
    """The NAS folder that holds projects/ and runtime/, for example /volume1/files."""
    if not access["remoteRoot"].startswith("/"):
        raise ValueError(f'Write your projects folder on the NAS in {path}, for example "remoteRoot": "/volume1/files/projects".')
    if re.search(r"['\x00-\x1f]", access["remoteRoot"]):  # the scripts put it between '...' in the commands the NAS runs
        raise ValueError(f"The remoteRoot in {path} holds an apostrophe or a line break, which these scripts cannot use. Choose another folder.")
    return str(PurePosixPath(access["remoteRoot"]).parent)
