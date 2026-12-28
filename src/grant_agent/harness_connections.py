"""Connection projections for catalog runners without a dedicated login flow.

Installation, authentication and a real reply are independent observations.
The dedicated connector flows retain ownership of their existing cards.
"""
from __future__ import annotations

from datetime import datetime, timezone

from .connections_catalog import ABOUT
from .harness_registry import HARNESS_SPECS, _probe_harness_command
from .runtimes.base import runtime_which

PROVIDER_SETUP = {
    "hermes": "Choose a provider in Hermes with hermes model, then finish that provider's sign-in.",
    "openclaw": "Finish OpenClaw's own provider setup. If it reports legacy settings, review its migration instructions first.",
    "grok-build": "Sign in through Grok's own login flow, then test the selected model here.",
    "cursor": "Sign in with cursor-agent login, then test the configured model here.",
    "prime-agent": "Choose a provider and sign in inside Prime Agent; its guide shows how.",
    "pi": "Open Pi, choose /login and connect a provider, then select its model.",
    "deepseek-harness": "The headless DeepSeek Harness needs its own provider key or a configured Neyvia provider profile. A DeepSeek model inside Neyvia Native uses a separate route.",
}


def source_observations(root, backend):
    """Reuse Connections' saved observations; a sidebar read starts no probe."""
    from types import SimpleNamespace
    from .neyvia_connections import _known, _observed_card
    from .ui_command_bus import bus_for, state_root
    # Only the saved reading is needed, from the bus the workspace tools use too. Importing those tools cost the first
    # chat list after a restart 1.6 s (numpy, jsonschema, every tool's definitions; 18 Dec).
    service = SimpleNamespace(bus=bus_for(state_root(root)))
    known = {name: _observed_card(service, name, row) for name, row in _known(service).items()}
    rows = {("neyvia" if name == "neyvia-agent" else name): {
                "version": row.get("version") or "", "connectionState": row.get("state") or "unchecked",
                "connectionNote": row.get("why") or "Provider access has not been checked.",
                "lastReply": row.get("lastReply"), "observedAt": row.get("authObservedAt") or row.get("installationObservedAt")}
            for name, row in known.items() if row.get("kind") == "harness"}
    # Antigravity's own files say whether the risk is accepted, the agent installed and Google signed in. A saved
    # Connections reading went stale across those steps (24 Nov: installed but not signed in still showed as
    # startable), so the new-chat list reads them directly; nothing is probed or started here.
    try:
        from .antigravity_acp import status as antigravity_status
        agy = antigravity_status(root, check=False)
        rows["antigravity"] = {**rows.get("antigravity", {}), "version": agy.get("version") or "",
                               "connectionState": agy["state"], "connectionNote": agy["lines"][-1]}
    except (OSError, ValueError, KeyError, IndexError, ImportError):
        pass
    return rows


def extend_specs(existing):
    # Dedicated connectors keep their login/install actions, but their test must
    # exercise the same connected source that the person's new chat uses.
    existing = tuple({**row, **({"app": row["harness"], "nativeProof": False}
                     if row.get("harness") in {"kimi-code", "gptme"} else {})} for row in existing)
    ids = {row["id"] for row in existing}
    return (*existing, *({"id": spec.harness_id, "label": spec.label, "about": ABOUT.get(spec.harness_id, spec.description),
            "harness": spec.harness_id, "command": spec.command_name,
            "app": None if spec.security_only or spec.harness_id in {"neyvia-agent", "fluxio-hybrid"} else spec.harness_id,
            "catalogOnly": True, "internal": spec.harness_id in {"neyvia-agent", "fluxio-hybrid"},
            "securityOnly": spec.security_only, "signin": None, "install": "", "proofModel": "",
            "docs": spec.docs_url} for spec in HARNESS_SPECS if spec.harness_id not in ids))


def catalog_card(spec, root, backend):
    card = {"id": spec["id"], "kind": "harness", "label": spec["label"], "about": spec["about"],
            "docs": spec["docs"], "provable": bool(spec["app"]), "version": "", "fix": None,
            "authenticatedLive": False, "lastReply": None, "state": "configured",
            "installationObservedAt": datetime.now(timezone.utc).isoformat(),
            "setupHint": PROVIDER_SETUP.get(spec["id"], "Follow the provider setup in this agent's official documentation.")}
    if spec.get("internal"):
        from .neyvia_version import NEYVIA_AGENT_VERSION
        card.update(installed=True, version=f"Neyvia {NEYVIA_AGENT_VERSION}",
                    why="Built into Neyvia. Choose its model when you start a chat.")
        return card
    command = runtime_which(spec["command"], root)
    card["installed"] = bool(command)
    if not command:
        card.update(state="not-installed", why=f"{spec['label']} is not installed. Follow its official setup instructions.",
                    fix={"kind": "link", "label": "Official setup", "url": spec["docs"], "command": ""})
        return card
    ok, version, error = _probe_harness_command(command, root, spec["id"])
    card["version"] = version if ok else ""
    card["route"] = {"command": command, "harness": spec["id"], "model": "configured default"}
    if spec.get("securityOnly"):
        card.update(why="Installed. It tests security and does not chat. Set it up with its own guide, and use it only where you may test.",
                    fix=None)
    else:
        card.update(why="Installed. Sign-in has not been verified; Test it runs a real chat using this harness's own configured provider.")
        from .connected_sessions.harness_history import history_note
        card.update(historyScope="Chats started here are saved in Neyvia. " + history_note(spec["id"]),
                    steering="Stop the current turn, then send your correction. Live steering is unavailable on this CLI transport.")
        if error:
            card["why"] = "Installed, but the version check did not finish successfully. " + error
        try:
            from .connected_sessions.harness import HarnessAdapter
            catalog_spec = next(row for row in HARNESS_SPECS if row.harness_id == spec["id"])
            card["lastReply"] = HarnessAdapter(backend, catalog_spec).last_reply()
        except (AttributeError, KeyError, OSError):
            pass  # A fresh installation has no reply observation yet.
    return card
