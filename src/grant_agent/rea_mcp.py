"""REA (https://github.com/morluto/rea, MIT) reverse-engineering server on the outbound MCP broker.

REA is the official ``rea-agents`` npm package pinned in ``third_party/rea``; its ``--mcp`` stdio
server is mounted as the ``rea`` server of the existing :class:`McpOutboundBroker` (newline
framing). Native engines (Hopper, Ghidra, IDA) are never installed here; their tools report a
missing backend through the broker receipt.
"""
from __future__ import annotations

import os
import shutil
from pathlib import Path
from typing import Any

REA_VERSION = "6.5.0"
REA_SERVER = "rea"
ENV_HOME = "NEYVIA_REA_HOME"
_ENTRY = Path("node_modules") / "rea-agents" / "scripts" / "rea.mjs"


def rea_home(root: str | Path) -> Path:
    override = str(os.environ.get(ENV_HOME) or "").strip()
    return Path(override).expanduser() if override else Path(root) / "third_party" / "rea"


def rea_server_config(root: str | Path) -> dict[str, Any] | None:
    """Broker stdio entry for the pinned REA install, or None when it is not installed."""
    home = rea_home(root)
    entry = home / _ENTRY
    node = shutil.which("node")
    if not entry.is_file() or not node:
        return None
    return {
        "transport": "stdio",
        "command": [node, str(entry), "--mcp"],
        "cwd": str(home),
        "framing": "newline",
        "protocolVersion": "2025-06-18",
        "startupTimeoutS": 60,
        "requestTimeoutS": 300,
        "authState": "authenticated",
        "requiresApprovalDefault": False,  # it reads the app it is given and runs none of it
        "notes": [f"rea-agents@{REA_VERSION}", "native_engines_not_installed_by_neyvia"],
    }


def with_rea_server(payload: dict[str, Any], root: str | Path) -> dict[str, Any]:
    """Return the broker config with ``rea`` added when installed and not already configured."""
    entry = rea_server_config(root)
    servers = payload.get("servers")
    if entry is None or not isinstance(servers, dict) or REA_SERVER in servers:
        return payload
    return {**payload, "servers": {**servers, REA_SERVER: entry}}


def analyze_javascript(broker: Any, path: str | Path, *, approved: bool = False,
                       source_paths: list[str] | None = None, mission_id: str = "") -> dict[str, Any]:
    """Statically reconstruct a local JavaScript/Electron app (ASAR or directory); never executes it."""
    arguments: dict[str, Any] = {"input_path": str(Path(path).resolve())}
    if source_paths:
        arguments["source_paths"] = list(source_paths)
    return broker.call(REA_SERVER, "analyze_javascript_application", arguments,
                       approved=approved, mission_id=mission_id)
