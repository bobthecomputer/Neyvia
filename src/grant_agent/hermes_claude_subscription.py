"""Hermes-owned Anthropic OAuth connection helpers.

This integration delegates the complete Claude sign-in to the installed Hermes
CLI. Neyvia only reads Hermes' non-secret auth status and never receives or
relays Claude credentials.
"""

from __future__ import annotations

import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from .runtimes.base import runtime_subprocess_env, runtime_which
from .subprocess_utils import hidden_windows_subprocess_kwargs


HERMES_CLAUDE_SUBSCRIPTION_WARNING = (
    "Hermes' documented Anthropic OAuth route requires Claude Max with purchased "
    "extra-usage credits. Claude Pro is not supported; Hermes usage draws from "
    "extra usage rather than the included Max allowance."
)
_STATUS_LOCK = threading.Lock()
_STATUS_CACHE: dict[tuple[str, str, str, str], tuple[float, dict[str, Any]]] = {}


def _hermes_command(root: Path) -> str | None:
    return runtime_which("hermes", Path(root))


def _hermes_environment(root: Path) -> dict[str, str]:
    return runtime_subprocess_env(Path(root))


def hermes_anthropic_auth_status(root: Path) -> dict[str, Any]:
    """Return redacted Hermes Anthropic auth status without reading credentials."""
    root = Path(root)
    command = _hermes_command(root)
    result: dict[str, Any] = {
        "provider": "anthropic",
        "authenticationOwner": "Hermes CLI",
        "host": "Neyvia backend host",
        "installed": bool(command),
        "authenticated": False,
        "authState": "not-installed" if not command else "account-action-required",
        "credentialType": "unknown",
        "warning": HERMES_CLAUDE_SUBSCRIPTION_WARNING,
    }
    if not command:
        result["message"] = "Hermes CLI is not available on this Neyvia host."
        return result
    env = _hermes_environment(root)
    cache_key = (
        command,
        str(env.get("HERMES_HOME") or ""),
        str(env.get("HERMES_AUTH_STORE") or ""),
        str(env.get("HOME") or ""),
    )
    with _STATUS_LOCK:
        cached = _STATUS_CACHE.get(cache_key)
        if cached and time.monotonic() - cached[0] < 2.0:
            return dict(cached[1])
    try:
        completed = subprocess.run(
            [command, "auth", "status", "anthropic"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=5,
            check=False,
            env=env,
            **hidden_windows_subprocess_kwargs(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        result["authState"] = "status-unavailable"
        result["message"] = f"Hermes auth status could not be read ({type(exc).__name__})."
        return result

    # `hermes auth status` prints only metadata today. Parse a tiny allowlist and
    # never pass command output through to the UI or logs.
    lines = [" ".join(line.split()).casefold() for line in (completed.stdout or "").splitlines()]
    provider_authenticated = completed.returncode == 0 and any(
        line == "anthropic: logged in" for line in lines
    )
    credential_type = "unknown"
    for line in lines:
        if line.startswith("auth_type:"):
            candidate = line.partition(":")[2].strip().replace("-", "_")
            if candidate in {"oauth", "api_key", "manual", "external_oauth"}:
                credential_type = candidate
            break
    subscription_authenticated = provider_authenticated and credential_type in {
        "oauth",
        "external_oauth",
    }
    result.update(
        {
            "authenticated": subscription_authenticated,
            "providerAuthenticated": provider_authenticated,
            "authState": (
                "authenticated-live"
                if subscription_authenticated
                else "provider-auth-configured"
                if provider_authenticated
                else "account-action-required"
            ),
            "credentialType": credential_type,
            "message": (
                "Hermes reports an Anthropic OAuth login."
                if subscription_authenticated
                else "Hermes has Anthropic credentials, but the reported auth type is not subscription OAuth."
                if provider_authenticated
                else "Hermes does not report an active Anthropic login."
            ),
        }
    )
    with _STATUS_LOCK:
        _STATUS_CACHE[cache_key] = (time.monotonic(), dict(result))
    return result


def start_hermes_anthropic_oauth(root: Path) -> dict[str, Any]:
    """Drive Hermes' own OAuth hidden; retain its plan warning and credential owner."""
    from types import SimpleNamespace
    from . import connections_auth
    from .ui_command_bus import bus_for
    root = Path(root)
    current = hermes_anthropic_auth_status(root)
    if not current["installed"]:
        raise RuntimeError("Hermes CLI is not available on this Neyvia host.")
    if current["authenticated"]:
        return {"status": "authenticated", "authenticated": True,
                "message": "Hermes already reports an Anthropic login.",
                "warning": HERMES_CLAUDE_SUBSCRIPTION_WARNING}
    command = _hermes_command(root)
    service = SimpleNamespace(bus=bus_for(root))
    ident = "hermes-anthropic"

    def probe():
        status = hermes_anthropic_auth_status(root)
        return {"state": "connected" if status["authenticated"] else "needs-signin"}

    connections_auth.start(service, ident, {"hosts": ["claude.com", "claude.ai", "anthropic.com"]},
        probe, lambda card: None,
        argv=[command, "auth", "add", "anthropic", "--type", "oauth", "--label", "neyvia-claude-subscription"],
        env=connections_auth.browser_environment(_hermes_environment(root)))
    deadline = time.monotonic() + 25
    while time.monotonic() < deadline:
        row = connections_auth.snapshot(service, ident)
        if row.get("verificationUrl") or row["state"] not in connections_auth.ACTIVE:
            break
        time.sleep(.1)
    row = connections_auth.snapshot(service, ident)
    return {**row, "status": "error" if row["state"] in {"failed", "expired"} else row["state"],
            "authenticated": row["state"] == "connected", "method": "hermes-native-anthropic-oauth",
            "manualRequired": False, "host": "Neyvia backend host",
            "warning": HERMES_CLAUDE_SUBSCRIPTION_WARNING}
