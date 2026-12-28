"""Owner-managed persistent browser profiles and their spaces."""
from __future__ import annotations


def request(service, op, args, *, owner):
    from .neyvia_browser import fail, identity
    if not owner:
        fail("owner_required", "Only the PC owner may manage browser profiles and spaces")
    name = str(args.get("name", "")).strip()
    if not name or len(name) > 80:
        fail("invalid_name", "Supply a name of 1–80 characters")
    collection = "profiles" if op.startswith("profile.") else "spaces"
    if op == "profile.rename":
        row = next((p for p in service.state[collection] if p["id"] == args.get("profileId")), None)
        if row is None:
            fail("unknown_profile", "Choose an existing browser profile")
        row["name"] = name
    else:
        if len(service.state[collection]) >= 50:
            fail("limit", "Limit is 50 profiles/spaces")
        row = {"id": identity(collection[:-1]), "name": name}
        if collection == "spaces":
            pid = args.get("profileId", "default")
            if not any(p["id"] == pid for p in service.state["profiles"]):
                fail("unknown_profile", "Choose an existing profile")
            row["profileId"] = pid
        service.state[collection].append(row)
    service.save()
    return {"ok": True, **row}
