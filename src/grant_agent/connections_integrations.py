"""Expose installed Codex apps and MCP sign-ins through the common card flow."""
from __future__ import annotations

from typing import Any

from . import connections_auth as auth


def adapter(service: Any):
    return service.broker()._adapter("codex")


def cards(service: Any, *, fresh: bool = False) -> list[dict[str, Any]]:
    native = adapter(service)
    if fresh:
        native._drop_cache("plugins")
    plugins, _, _ = native._integrations()
    result = []
    for entry in plugins:
        state = {"connected": "connected", "needs_sign_in": "needs-signin", "error": "broken",
                 "disabled": "configured", "starting": "checking"}.get(entry["state"], "unchecked")
        ident = "connector:" + entry["id"]
        result.append({"id": ident, "kind": "connector", "label": entry["label"], "provable": False,
            "about": entry.get("description") or "An app or tool connected through Codex.",
            "state": state, "why": {"connected": "Codex reports this connection ready.",
                "needs-signin": "Sign in on the app's own page. Neyvia watches for completion.",
                "broken": "The app did not start. Check its setup, then try again.",
                "configured": "Disabled in Codex. Enable it there before connecting.",
                "checking": "Codex is starting this connection."}.get(state, "Press Connect to check this app."),
            "fix": {"kind": "provider", "label": "Connect", "command": ""} if state in {"needs-signin", "broken", "unchecked"} else None})
    return result


def measure(service: Any) -> list[dict[str, Any]]:
    try:
        return cards(service, fresh=True)
    except Exception:
        # Discovery is an honest actionable card, never an empty successful list.
        return [{"id": "connector:discovery", "kind": "connector", "label": "Apps and MCP connections",
            "state": "broken", "provable": False, "about": "Google, GitHub and other apps installed in Codex.",
            "why": "Codex could not list its apps. Connect Codex, then refresh to load your installed connections.",
            "fix": {"kind": "recheck", "label": "Check again", "command": ""}}]


def connect(service: Any, ident: str, args: dict[str, Any]) -> dict[str, Any]:
    from .neyvia_connections import _publish_card
    native = adapter(service)
    plugin_id = ident.removeprefix("connector:")
    # Validate against the real provider catalog before starting any OAuth call.
    if ident not in {row["id"] for row in cards(service)}:
        raise ValueError("This app is no longer listed by Codex. Refresh Connections.")
    if args.get("dryRun"):
        return {"ok": True, "id": ident, "launched": False, "method": "provider"}

    class Provider:
        def dispatch(self, command, payload):
            return native.plugin_login(plugin_id)

    def probe():
        return next((row for row in cards(service, fresh=True) if row["id"] == ident), {"state": "unchecked"})

    return auth.start(service, ident, {"start": "plugin-login"}, probe,
                      lambda card: _publish_card(service, card), backend=Provider())
