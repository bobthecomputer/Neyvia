"""Reviewed store metadata. Reading the catalog never executes or downloads app code.

Catalog changes are reviewed with the host, including the exact upstream commit or
release hash. A newer upstream HEAD is information, never permission to install it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

CATALOG = Path(__file__).resolve().parents[2] / "config/neyvia_marketplace_apps.json"


def reviewed_apps():
    data = json.loads(CATALOG.read_text(encoding="utf-8"))
    rows = []
    seen = set()
    for app in data["apps"]:
        identity = app["id"]
        if not re.fullmatch(r"[a-z][a-z0-9-]*", identity) or identity in seen:
            raise ValueError("The app catalog contains an invalid or repeated identity")
        if not re.fullmatch(r"https://github.com/[\w.-]+/[\w.-]+", app["sourceUrl"]):
            raise ValueError("The app catalog needs a GitHub repository for every app")
        if not (re.fullmatch(r"[0-9a-f]{40}", app.get("sourceCommit", "")) or
                re.fullmatch(r"[0-9a-f]{64}", app.get("assetSha256", ""))):
            raise ValueError("The app catalog needs a reviewed commit or SHA-256 for every app")
        seen.add(identity)
        rows.append(app)
    return rows


def reviewed_app(identity):
    return next((row for row in reviewed_apps() if row["id"] == identity), None)


def available_rows():
    from .source_marketplace import source_access_reason
    rows = []
    for app in reviewed_apps():
        reason = app.get("unavailableReason")
        if not reason and app.get("requiresGitHubAccess"):
            reason = source_access_reason(app["sourceUrl"])
        rows.append({"id": app["id"], "name": app["name"], "kind": "app", "summary": app["summary"],
             "version": app["version"], "source": app["sourceUrl"], "sourceRepository": app["sourceUrl"],
             "sourceKind": "github", "origin": "reviewed", "catalogId": app["id"],
             "ref": app.get("sourceCommit"), "sha256": app.get("sourceSha256"),
             "state": "unavailable" if reason else "available",
             "requiresGitHubAccess": bool(app.get("requiresGitHubAccess")),
             "unavailableReason": reason, "services": app.get("services", []),
             "permissions": app.get("permissions", []), "dependencies": [],
             "compat": {"status": "compatible", "message": "Works with this Neyvia."},
             "featured": app.get("featured", False)})
    return rows
