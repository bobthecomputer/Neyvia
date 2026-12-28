"""Keep user-owned git/gh configuration reachable from an isolated agent home.

Only paths are passed through. Authentication files are never read or copied.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import tempfile


def preserve_user_cli_config(env: dict[str, str], reference_root: Path | None = None) -> None:
    # USERPROFILE remains the operator's profile when Windows agents inherit a
    # managed HOME. Respect redirected profiles in disposable workers as well.
    profile = env.get("USERPROFILE") if os.name == "nt" else env.get("HOME")
    if not profile:
        return
    home = Path(profile).expanduser()
    managed = env.get("NEYVIA_RUNTIME_HOME") or env.get("FLUXIO_RUNTIME_HOME")
    if reference_root is None:
        if managed:
            reference_root = Path(managed) / "cli-config"
        elif env.get("HOME") and Path(env["HOME"]) != home:
            reference_root = Path(env["HOME"]) / ".neyvia" / "cli-config"

    config = Path(env["XDG_CONFIG_HOME"]) if env.get("XDG_CONFIG_HOME") else home / ".config"
    if reference_root and (config == reference_root.parent or config.is_relative_to(reference_root.parent)):
        config = home / ".config"

    if "GIT_CONFIG_GLOBAL" not in env:
        # Git reads XDG first, then ~/.gitconfig. A path-only include file keeps
        # both layers and relative includes intact, below repository config.
        files = [p for p in (config / "git" / "config", home / ".gitconfig") if p.is_file()]
        if len(files) == 1:
            env["GIT_CONFIG_GLOBAL"] = str(files[0])
        elif len(files) > 1 and reference_root is not None:
            text = "".join(f"[include]\n\tpath = {json.dumps(p.as_posix(), ensure_ascii=False)}\n" for p in files)
            reference_root.mkdir(parents=True, exist_ok=True)
            target = reference_root / ("git-global-" + hashlib.sha256(text.encode()).hexdigest()[:16] + ".config")
            if not target.is_file() or target.read_text(encoding="utf-8") != text:
                # Concurrent launches never observe a partially written config.
                with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=reference_root, delete=False) as stream:
                    stream.write(text)
                    temporary = Path(stream.name)
                try:
                    os.replace(temporary, target)
                finally:
                    temporary.unlink(missing_ok=True)
            env["GIT_CONFIG_GLOBAL"] = str(target)

    if "GH_CONFIG_DIR" not in env:
        # An XDG directory added for Neyvia must not hide the Windows login.
        # Keep an existing user XDG gh store, otherwise use gh's Windows default.
        github = config / "gh"
        if os.name == "nt" and env.get("APPDATA") and not (github / "hosts.yml").is_file():
            github = Path(env["APPDATA"]) / "GitHub CLI"
        env["GH_CONFIG_DIR"] = str(github)
