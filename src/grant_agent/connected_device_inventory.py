"""Read the local tailnet roster without treating network presence as control."""

from __future__ import annotations

import json
import os
import re
import shutil
import socket
import subprocess
import sys
from pathlib import Path
from typing import Any

from .subprocess_utils import hidden_windows_subprocess_kwargs


def _tailscale_executable() -> str | None:
    if sys.platform == "darwin":
        # Finder does not inherit the user's interactive PATH. Use the signed app's CLI.
        installed = Path("/Applications/Tailscale.app/Contents/MacOS/Tailscale")
        if installed.is_file() and os.access(installed, os.X_OK):
            return str(installed)
    found = shutil.which("tailscale")
    if found:
        return found
    if os.name == "nt":
        candidate = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Tailscale" / "tailscale.exe"
        if candidate.is_file():
            return str(candidate)
    return None


def _tailscale_process() -> dict[str, Any]:
    """The macOS GUI and CLI use the same binary. A Finder launch has no TTY."""
    if sys.platform == "darwin":
        return {"env": {**os.environ, "TAILSCALE_BE_CLI": "1"}}
    return hidden_windows_subprocess_kwargs()


def _tailscale_json(executable: str, *arguments: str, timeout: float = 4) -> dict[str, Any]:
    completed = subprocess.run(
        [executable, *arguments, "--json"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=False,
        **_tailscale_process(),
    )
    if completed.returncode:
        raise RuntimeError(f"Tailscale {arguments[0]} is unavailable")
    value = json.loads(completed.stdout)
    if not isinstance(value, dict):
        raise ValueError("Tailscale returned an invalid device snapshot")
    return value


def _tailscale_serve(executable: str) -> dict[str, Any]:
    """What Tailscale Serve is set to on this PC. Never set up is {} (some versions print null for it), and anything
    that can't be read raises, so "nothing is served here" is never a guess."""
    completed = subprocess.run([executable, "serve", "status", "--json"], capture_output=True, text=True, encoding="utf-8",
                               errors="replace", timeout=12, check=False, **_tailscale_process())
    if completed.returncode:
        raise RuntimeError("Tailscale serve is unavailable")
    value = json.loads(completed.stdout)
    if value is not None and not isinstance(value, dict):
        raise ValueError("Tailscale returned an invalid Serve status")
    return value or {}


def _device_name(raw: dict[str, Any]) -> str:
    hostname = str(raw.get("HostName") or "").strip()
    dns_name = str(raw.get("DNSName") or "").strip().rstrip(".").split(".")[0]
    if hostname.lower() in {"", "localhost"} and dns_name:
        return dns_name
    return hostname or dns_name or "Unnamed device"


def _device(raw: dict[str, Any], *, local: bool = False) -> dict[str, Any]:
    name = _device_name(raw)
    os_name = str(raw.get("OS") or "").strip()
    lower_name = name.lower()
    kind = (
        "phone" if os_name.lower() in {"ios", "android"}
        else "nas" if os_name.lower() == "linux" and re.search(r"nas|sys?nology|diskstation", lower_name)
        else "computer" if os_name.lower() in {"windows", "macos", "linux"}
        else "device"
    )
    return {
        "id": str(raw.get("ID") or name),
        "name": name,
        "addresses": [str(item) for item in raw.get("TailscaleIPs") or []],
        "kind": kind,
        "os": os_name,
        "local": local,
        "online": bool(raw.get("Online")) and not bool(raw.get("Expired")),
        "expired": bool(raw.get("Expired")),
        "lastSeen": str(raw.get("LastSeen") or ""),
        "controlStatus": "unverified",
    }


def _private_serve_route(serve: dict[str, Any], dns: str, port: int, backend: int) -> str:
    """Only reuse the dedicated private route. An unknown or occupied port is left alone."""
    address = f"{dns}:{port}"
    tcp, web, public = (serve.get(name, {}) for name in ("TCP", "Web", "AllowFunnel"))
    if not dns or not all(isinstance(part, dict) for part in (tcp, web, public)):
        return "unknown"

    def same_port(key):
        return str(key).lower().endswith(f":{port}")

    if any(same_port(key) and enabled for key, enabled in public.items()):
        return "public"
    if any(same_port(key) and key != address for key in web):
        return "occupied"
    if address not in web and str(port) not in tcp:
        return "empty"
    listener = tcp.get(str(port))
    site = web.get(address)
    if not isinstance(listener, dict) or listener.get("HTTPS") is not True or not isinstance(site, dict):
        return "occupied"
    handlers = site.get("Handlers")
    if not isinstance(handlers, dict) or set(handlers) != {"/"} or not isinstance(handlers["/"], dict):
        return "occupied"
    proxy = str(handlers["/"].get("Proxy", "")).rstrip("/")
    if proxy in (f"http://127.0.0.1:{backend}", f"http://localhost:{backend}"):
        return "ours"
    return "occupied"


def connected_device_snapshot(*, backend_port: int | None = None, remote_port: int = 8443) -> dict[str, Any]:
    """Return observed names and the phone URL only when Serve targets this backend."""
    from .connected_device_bridge import continuity_version
    hostname = socket.gethostname()
    fallback = {
        "source": "local-host",
        "host": {"id": hostname, "name": hostname, "kind": "computer", "os": os.name,
                 "local": True, "online": True, "controlStatus": "unverified"},
        "devices": [],
        "phoneUrl": "",
        "remoteStatus": "unavailable",
        "neyvia": continuity_version(),
        "detail": "Tailscale device discovery is unavailable.",
    }
    executable = _tailscale_executable()
    if not executable:
        return fallback
    try:
        status = _tailscale_json(executable, "status")
        self_node = status.get("Self") or {}
        if not isinstance(self_node, dict) or not self_node:
            return fallback
        host = _device(self_node, local=True)
        peers = status.get("Peer") or {}
        devices = [_device(peer) for peer in peers.values() if isinstance(peer, dict)] if isinstance(peers, dict) else []
        devices.sort(key=lambda device: (not device["online"], device["kind"], device["name"].casefold()))
        result = {
            "source": "tailscale",
            "host": host,
            "neyvia": continuity_version(),
            "devices": devices,
            "phoneUrl": "",
            "remoteStatus": "unavailable",
            "detail": "Tailnet presence does not prove Neyvia control or screen access.",
        }
        try:
            serve = _tailscale_json(executable, "serve", "status")
            dns = str(self_node.get("DNSName") or "").strip().rstrip(".")
            if sys.platform == "darwin" and os.environ.get("NEYVIA_PRIVATE_MAC") == "1" and backend_port:
                if _private_serve_route(serve, dns, remote_port, backend_port) != "ours":
                    return result
            route = ((serve.get("Web") or {}).get(f"{dns}:{remote_port}") or {}).get("Handlers") or {}
            proxy = str((route.get("/") or {}).get("Proxy") or "").rstrip("/")
            backend_ports = {backend_port} if backend_port is not None else {47880, 47881}
            expected_proxies = {f"http://{host}:{port}" for host in ("127.0.0.1", "localhost") for port in backend_ports}
            if proxy in expected_proxies and dns:
                result["phoneUrl"] = f"https://{dns}:{remote_port}/control?surface=agent&controller=desktop"
                result["remoteStatus"] = "configured"
        except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
            pass
        return result
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired, json.JSONDecodeError):
        return fallback
