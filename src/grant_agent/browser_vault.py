"""OS-protected profile passwords; agents receive handles, never secret values.

Only the authenticated owner writes entries. A fill is an origin-, profile-,
revision- and grant-bound delivery to the actual browser, with no plaintext in
state, action receipts, model context or command arguments.
"""
from __future__ import annotations

import json
import os
import time
from urllib.parse import urlsplit

from .durability import atomic_write_json

MAX_ENTRIES = 5000

DEFINITIONS = [
    ("browser.vault.list", "List saved sign-in handles for a browser profile. Passwords and user names are never returned. Every saved, active sign-in is listed.",
     {"profileId": {"type": "string"}}, []),
    ("browser.vault.verify", "Fresh read-only check that the current form matches a saved sign-in. Returns a boolean and current revision, never credentials; does not fill, submit or claim authentication. Use as the CL goal for fill-only delivery.",
     {"tabId": {"type": "string"}, "entryId": {"type": "string"}}, ["tabId", "entryId"]),
    ("browser.vault.fill", "Use a saved sign-in in an exact-origin, current-revision granted tab. No password is returned. Optional submit signs in using that form; CAPTCHA, MFA and new-password forms stay with the person. Read the action receipt; filling alone is not proof of login.",
     {"tabId": {"type": "string"}, "entryId": {"type": "string"}, "revision": {"type": "string"}, "submit": {"type": "boolean"}},
     ["tabId", "entryId", "revision"]),
]


def origin(value):
    from .neyvia_browser import fail, permission_origin
    parsed = urlsplit(str(value))
    if parsed.username or parsed.password or not (parsed.scheme == "https" or
            parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}):
        fail("secure_origin_required", "Use an exact HTTPS sign-in address")
    return permission_origin(value)


def _path(service):
    from .neyvia_browser import fail, is_link
    path = service.directory / "vault.json"
    for item in (path, *path.parents):
        if is_link(item):
            fail("vault_path", "The password vault cannot traverse links or junctions")
        if item == service.root:
            break
    return path


def _read(service):
    from .neyvia_devices import _protect
    from .neyvia_browser import fail
    path = _path(service)
    if not path.exists():
        return {"enabled": True, "entries": []}
    try:
        if path.stat().st_size > 4 * 1024 * 1024:
            raise ValueError("size")
        envelope = json.loads(path.read_text(encoding="utf-8"))
        if envelope.get("schema") != "neyvia.browser-vault.v1":
            raise ValueError("schema")
        data = json.loads(_protect(envelope["protected"], decrypt=True))
        if type(data.get("enabled")) is not bool or not isinstance(data.get("entries"), list):
            raise ValueError("shape")
        return data
    except Exception:
        fail("vault_unavailable", "This vault could not be opened by the current Windows account; its saved data was left intact")


def _write(service, data):
    from .neyvia_devices import _protect
    from .neyvia_browser import fail
    plaintext = json.dumps(data, ensure_ascii=False)
    if len(plaintext.encode("utf-8")) > 2 * 1024 * 1024:
        fail("vault_limit", "The vault is full; the previously saved entries were left intact")
    protected = _protect(plaintext)
    atomic_write_json(_path(service), {"schema": "neyvia.browser-vault.v1", "protected": protected})


def _summary(entry):
    return {key: entry[key] for key in ("id", "profileId", "origin", "label", "shared", "active", "revision")}


def _entry(data, entry_id):
    from .neyvia_browser import fail
    row = next((e for e in data["entries"] if e["id"] == entry_id and e["active"]), None)
    if row is None:
        fail("unknown_sign_in", "Choose an active saved sign-in")
    return row


def request(service, op, args, *, owner):
    from .neyvia_browser import fail, identity
    if op == "vault.verify":
        return verify(service, args, owner=owner)
    if os.name != "nt":
        fail("vault_unavailable", "Saved passwords work on Windows only for now. You can still sign in on the page yourself.")
    if op not in {"vault.list", "vault.fill", "vault.verify"} and not owner:
        fail("owner_required", "Only the owner may save, change, revoke or lock browser passwords")
    if op not in {"vault.list", "vault.save", "vault.update", "vault.lock", "vault.fill", "vault.verify"}:
        fail("unknown_operation", "Unknown password vault operation")
    data = _read(service)
    if op == "vault.list":
        rows = [e for e in data["entries"] if e["active"]
                and (not args.get("profileId") or e["profileId"] == args["profileId"])]
        return {"ok": True, "enabled": data["enabled"], "protection": "Windows account", "entries": [{**_summary(e), **({"username": e["username"]} if owner else {})} for e in rows]}
    if op == "vault.lock":
        if type(args.get("locked")) is not bool:
            fail("invalid_request", "Choose whether to lock the vault")
        data["enabled"] = not args["locked"]
        _write(service, data)
        return {"ok": True, "enabled": data["enabled"]}
    if op == "vault.update":
        entry = _entry(data, args.get("entryId"))
        for key in ("shared", "active"):
            if key in args:
                if type(args[key]) is not bool:
                    fail("invalid_request", "Sharing and active state must be true or false")
                entry[key] = args[key]
        entry["revision"] += 1
        _write(service, data)
        return {"ok": True, "entry": _summary(entry)}
    if op == "vault.save":
        profile = args.get("profileId")
        if not any(p["id"] == profile for p in service.state["profiles"]):
            fail("unknown_profile", "Choose an existing browser profile")
        label, username, password = (args.get(key) for key in ("label", "username", "password"))
        if any(not isinstance(v, str) or not v or len(v) > limit for v, limit in
               ((label, 100), (username, 512), (password, 8192))):
            fail("invalid_sign_in", "Enter a label, username and password within the field limits")
        if type(args.get("shared")) is not bool:
            fail("invalid_request", "Choose whether agents may use this sign-in")
        site = origin(args.get("origin"))
        entry = _entry(data, args["entryId"]) if args.get("entryId") else None
        if entry is None and len(data["entries"]) >= MAX_ENTRIES:
            fail("vault_limit", "The vault holds at most 5000 sign-ins")
        values = {"profileId": profile, "origin": site, "label": label.strip(), "username": username,
                  "password": password, "shared": args["shared"], "active": True}
        if entry is None:
            entry = {"id": identity("login"), "revision": 1, **values}
            data["entries"].append(entry)
        else:
            entry.update(values, revision=entry["revision"] + 1)
        _write(service, data)
        return {"ok": True, "entry": _summary(entry)}
    return _fill(service, data, args, owner=owner)


def _target(service, data, args, *, owner):
    from .neyvia_browser import fail
    tab = service.tab(args)
    entry = _entry(data, args.get("entryId"))
    if not data["enabled"]:
        fail("vault_locked", "The person must unlock or share this saved sign-in")
    if tab.get("private") or tab["profileId"] != entry["profileId"] or origin(tab["url"]) != entry["origin"]:
        fail("sign_in_scope", "This sign-in belongs to a different site or profile; private tabs cannot use saved passwords")
    if not owner and not service.agent_control(tab):
        fail("tab_not_granted", "The person must grant this browser tab before an agent can use a sign-in")
    return tab, entry


def _fill(service, data, args, *, owner, verifying=False):
    from .neyvia_browser import fail, identity
    tab, entry = _target(service, data, args, owner=owner)
    op = "vault.verify" if verifying else "vault.fill"
    projection = service.projections.get(tab["id"], {})
    if not args.get("revision") or projection.get("revision") != args["revision"]:
        fail("stale_projection", "Observe the current sign-in page before filling it")
    if type(args.get("submit", False)) is not bool:
        fail("invalid_request", "submit must be true or false")
    payload = {"origin": entry["origin"], "username": entry["username"], "password": entry["password"],
               "revision": args["revision"], "submit": args.get("submit", False), "verifyOnly": verifying}
    if tab.get("engine") == "obscura":
        # No secret-bearing arguments enter normal browser action receipts or the agent-view journal.
        started = time.time()
        service.keep_apart(tab, None if verifying else "password", "script")
        if not owner and not verifying:
            service.keep_apart(tab, "agent sign-in")
        result = service.run_headless(tab["profileId"], "vault_fill", tab["id"], payload)
        if verifying:
            return {"ok": bool(result.get("ok")), "verified": result.get("verification", {}).get("verified") is True,
                    "status": result.get("status"), "entryId": entry["id"], "entryLabel": entry["label"], "revision": args["revision"],
                    "authenticated": False}
        action_id = identity("action")
        receipt = service.record_headless_action(action_id, tab, {"revision": args["revision"], "action": "vault.fill", "entryId": entry["id"]}, result, started)
        return {"ok": bool(result.get("ok")), **result, "entryId": entry["id"], "entryLabel": entry["label"], "actionId": action_id,
                "receiptStatus": receipt["status"]}
    if not service.connected() or not tab.get("live"):
        fail("runtime_unavailable", "Open this profile in the Neyvia desktop app before filling it")
    service.refuse_unsupported(op)
    if op not in service.runtime_capabilities:
        fail("runtime_update_required", "This desktop browser needs the password-vault update before filling saved sign-ins")
    service.keep_apart(tab, None if verifying else "password", "script")
    if not owner and not verifying:
        service.keep_apart(tab, "agent sign-in")
    result = service.queue(op, tab, revision=args["revision"], grantEpoch=tab.get("grantEpoch", 0),
                           ownerRequested=owner, entryId=entry["id"])
    service.vault_pending[result["actionId"]] = {"entryId": entry["id"], "entryRevision": entry["revision"],
        "profileId": tab["profileId"], "origin": entry["origin"], "expires": time.monotonic() + 30,
        "submit": args.get("submit", False), "verifyOnly": verifying}
    # The chat row names the sign-in by the label the owner gave it, never by its id or secret (N3).
    return {**result, "entryLabel": entry["label"]}


def verify(service, args, *, owner=False):
    """Fresh private form read; native callbacks can acquire the state lock."""
    from .neyvia_browser import wait_observation, fail
    with service.lock:
        _, entry = _target(service, _read(service), args, owner=owner)
        version = entry["revision"]
    observed = service.request("observe", {"tabId": args["tabId"]}, owner=owner)
    if observed.get("actionId"):
        observed = wait_observation(service, observed, owner=owner)
    with service.lock:
        data = _read(service)
        if _entry(data, args["entryId"])["revision"] != version:
            fail("sign_in_expired", "The saved sign-in changed during verification")
        result = _fill(service, data, {**args, "revision": observed["revision"], "submit": False}, owner=owner, verifying=True)
    if result.get("actionId"):
        row = wait_action(service, result["actionId"], owner=owner)
        return {"ok": row.get("status") == "done", "verified": row.get("result", {}).get("verification", {}).get("verified") is True,
                "status": "sign_in_verified", "entryId": args["entryId"], "entryLabel": entry["label"], "revision": observed["revision"],
                "authenticated": False}
    return result


def delivery(service, action, *, consume=False):
    """Runtime-capability-only delivery. Never returned by action.get/state/list."""
    from .neyvia_browser import fail
    pending = service.vault_pending.get(action["id"])
    data = _read(service)
    entry = _entry(data, action.get("entryId"))
    tab = service.tab(action)
    if (not pending or pending["expires"] < time.monotonic() or not data["enabled"] or
            entry["revision"] != pending["entryRevision"] or
            tab.get("private") or tab["profileId"] != pending["profileId"] or origin(tab["url"]) != pending["origin"] or
            service.projections.get(tab["id"], {}).get("revision") != action.get("revision") or
            tab.get("grantEpoch", 0) != action.get("grantEpoch", 0) or tab.get("loading") or
            not action.get("ownerRequested") and not tab.get("agentGranted")):
        fail("sign_in_expired", "The sign-in grant, vault entry or page changed; observe again")
    if consume:
        service.vault_pending.pop(action["id"], None)
    return {"origin": entry["origin"], "username": entry["username"], "password": entry["password"],
            "revision": action["revision"], "submit": pending["submit"], "verifyOnly": pending.get("verifyOnly", False)}


def auto_sign_in(service, tab_id, observation):
    """Before an agent hands a sign-in to Paul: if he saved a shared sign-in for this exact site and profile, use it.

    The harness does this, not the agent: agents asked Paul for passwords he had already saved. Fills and submits the
    current form; the outcome comes from a fresh observation (no password field left, no wall), never from the fill.
    Returns None when nothing saved applies, so the normal handoff goes on."""
    from .neyvia_browser import BrowserError
    from .browser_site_manuals import fresh_observation
    try:
        with service.lock:
            tab = service.tab({"tabId": tab_id})
            data = _read(service)
            if not data["enabled"] or tab.get("private"):
                return None
            site = origin(tab["url"])
            entry = next((e for e in data["entries"] if e["active"] and e["profileId"] == tab["profileId"]
                          and e["origin"] == site), None)
        if entry is None or not any(row.get("secret") for row in observation.get("elements", [])):
            return None
        result = service.request("vault.fill", {"tabId": tab_id, "entryId": entry["id"], "revision": observation["revision"],
                                                "submit": True}, owner=False)
        if result.get("actionId") and not result.get("status"):
            result = wait_action(service, result["actionId"]).get("result") or {}
        time.sleep(1.5)  # the submit navigates; one fresh read after it settles
        after = fresh_observation(service, tab_id, False)
    except BrowserError:
        return None
    still = any(row.get("secret") for row in after.get("elements", [])) or after.get("authentication", {}).get("required")
    return {"ok": not still, "status": "signed_in_from_vault" if not still else "vault_sign_in_unconfirmed",
            "entry": {"id": entry["id"], "label": entry["label"], "origin": entry["origin"]},
            "filled": bool(result.get("filled")), "submitted": bool(result.get("submitted")), "observation": after}


def wait_action(service, action_id, *, owner=False):
    """The runtime report must arrive without holding the browser state lock."""
    from .neyvia_browser import fail
    deadline = time.monotonic() + 15
    while time.monotonic() < deadline:
        row = service.request("action.get", {"actionId": action_id}, owner=owner)
        if row.get("status") in {"done", "failed"}:
            return row
        time.sleep(.05)
    fail("sign_in_verification_timeout", "The native sign-in verification did not finish; inspect its action receipt")
