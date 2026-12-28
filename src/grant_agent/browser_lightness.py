"""Paul's own browser, light: one shared engine, freezing and sleeping tabs out of sight, auto-archive, folders.

Ported from Search (https://github.com/driceroland/Search, MIT, Copyright (c) 2026 Office Commun): Sleep.swift (which
tab may sleep, the 10 min / 30 min / 2 h paces), Closing.swift (what never closes itself), Browser.swift's closed-tab
"ghosts" (12 steps). Freezing first is Microsoft Edge's sleeping-tabs idea; auto-archive is Arc's; folders are Search's
tab groups (Vivaldi calls them stacks). Agent tabs (Obscura) are never touched here, and every tab keeps WebView2's normal browser
identity (main's policy since 12 Nov); a tab an agent drives is only exempt from link cleaning.
"""
from __future__ import annotations

import base64
import copy
import re
import shutil
import time

# Search's sleep paces (Sleep.swift SleepPace): Sooner, Normal (default), Later; 0 never.
SLEEP_PACES = (10, 30, 120, 0)
# Arc archives tabs left alone for 12 hours by default; Neyvia offers off, 12 h, 1 day (default) and 1 week.
ARCHIVE_PACES = (0, 12, 24, 168)
DEFAULTS = {"sleepAfterMinutes": 30, "archiveAfterHours": 24, "keepAwake": []}
# A page out of sight this long is frozen first (WebView2 TrySuspend + low memory target), long before it sleeps.
FREEZE_AFTER_SECONDS = 60
SWEEP_EVERY_SECONDS = 15
CLOSED_STEPS = 12
ARCHIVE_LIMIT = 200
PROFILE_NAME = re.compile(r"[A-Za-z0-9_-]{1,64}")


def settings(service):
    stored = service.state.get("settings") or {}
    return {**DEFAULTS, **{key: copy.deepcopy(value) for key, value in stored.items() if key in DEFAULTS}}


def view(service):
    """What the browser view adds for these features (read-only copies)."""
    for profile in service.state["profiles"]:
        shares_engine(service, profile)  # marks each profile shared or own, so the Engine use panel can offer the move
    return {"settings": settings(service), "archived": copy.deepcopy(service.state.get("archived", [])[-ARCHIVE_LIMIT:]),
            "closed": [{key: row.get(key) for key in ("id", "url", "title", "favicon", "spaceId", "closedAt")} for row in service.state.get("closed", [])],
            "groups": copy.deepcopy(service.state.get("groups", [])), "footprint": copy.deepcopy(getattr(service, "footprint", None))}


# ---------------------------------------------------------------- one shared engine

def engine_root(service):
    """The one WebView2 user data folder every profile shares: the Personal profile's existing folder, so its sign-ins
    stay exactly where they are (as the engine's Default profile)."""
    return service.directory / "profiles" / "default"


def shares_engine(service, profile):
    """Whether a profile opens inside the shared engine. Personal always does. Another profile does unless it already
    has its own engine folder with data (cookies are encrypted per engine folder, so moving it would sign Paul out):
    that one stays on its own engine until he moves it (profile.share_engine)."""
    if profile["id"] == "default":
        return True
    if not PROFILE_NAME.fullmatch(str(profile["id"])) or str(profile["id"]).startswith("private-"):
        return False
    if profile.get("engine") not in {"shared", "own"}:
        legacy = service.directory / "profiles" / profile["id"] / "EBWebView"
        profile["engine"] = "own" if legacy.exists() else "shared"
    return profile["engine"] == "shared"


def engine_fields(service, tab):
    """engineRoot/engineProfile for the native open: the WebView2 profile this tab opens in the shared engine."""
    root = str(engine_root(service))
    if tab.get("private"):
        return {"engineRoot": root, "engineProfile": "private-" + str(tab["id"])}
    profile = next(row for row in service.state["profiles"] if row["id"] == tab["profileId"])
    if not shares_engine(service, profile):
        return {}
    return {"engineRoot": root, "engineProfile": "Default" if profile["id"] == "default" else profile["id"]}


def share_engine(service, args):
    """Move one profile that still has its own engine into the shared one. Its site storage is copied across; its
    cookies are encrypted with its old engine folder's key, so Paul signs in again on its sites. The old folder is kept,
    renamed, never deleted."""
    from .neyvia_browser import fail
    profile = next((row for row in service.state["profiles"] if row["id"] == args.get("profileId")), None)
    if profile is None:
        fail("unknown_profile", "Choose an existing browser profile")
    if shares_engine(service, profile):
        return {"ok": True, "profileId": profile["id"], "engine": "shared", "moved": False}
    if any(tab["profileId"] == profile["id"] and tab.get("live") and tab.get("engine", "webview2") == "webview2" for tab in service.state["tabs"]):
        fail("profile_in_use", "Close or let this profile's open tabs sleep first; its engine must be stopped to move it")
    legacy = service.directory / "profiles" / profile["id"]
    source = legacy / "EBWebView" / "Default"
    target = engine_root(service) / "EBWebView" / profile["id"]
    if source.is_dir() and not target.exists():
        shutil.copytree(source, target, symlinks=True, ignore=shutil.ignore_patterns("Cache", "Code Cache", "GPUCache", "Service Worker", "Crashpad"))
    kept = legacy.with_name(profile["id"] + ".before-shared-engine")
    if legacy.exists() and not kept.exists():
        legacy.rename(kept)
    profile["engine"] = "shared"
    service.save()
    return {"ok": True, "profileId": profile["id"], "engine": "shared", "moved": True, "keptOldFolder": kept.name,
            "notice": "Site storage moved to the shared engine. Sign in again on this profile's sites: cookies can't move between engine folders."}


# ---------------------------------------------------------------- freeze, sleep, wake

def shown_ids(service):
    """Tabs on screen: active, split, peek, picture in picture, or placed by the last layout."""
    ui = {}
    try:
        from .ui_command_bus import bus_for
        ui = bus_for(service.root).get("app:browser", {}) or {}
    except Exception:  # noqa: BLE001 - the view report is a hint; the layout below is the record
        ui = {}
    return {service.state.get("activeTabId"), service.state.get("peekTabId"), ui.get("pip"),
            *(service.state.get("split") or {}).values(), *getattr(service, "visible_tabs", set())} - {None}


def note_layout(service, normalized):
    """A layout says which native pages are on screen now: they are seen."""
    now = time.time()
    service.visible_tabs = {row["tabId"] for row in normalized if row["visible"]}
    for tab in service.state["tabs"]:
        if tab["id"] in service.visible_tabs:
            tab["seenAt"] = now
            tab.pop("frozen", None)


def touch(service, tab):
    """An agent (or Paul) just worked in this tab: it is not idle."""
    tab["seenAt"] = time.time()


def idle_seconds(tab, now):
    return now - max(float(tab.get("seenAt") or 0), float(tab.get("openedAt") or 0))


def awake_reason(service, tab, shown, busy_tabs, downloading):
    """Why this tab must stay awake now, in plain words, or None (Sleep.swift awake/busy)."""
    from urllib.parse import urlsplit
    if tab["id"] in shown:
        return "on screen"
    if tab.get("private"):
        return "a private tab (sleeping would delete it)"
    if tab.get("pinned"):
        return "pinned"
    if tab.get("loading"):
        return "still loading"
    if tab.get("audible"):
        return "playing sound"
    if tab["id"] in busy_tabs:
        return "an operation is running in it"
    if tab["id"] in downloading:
        return "downloading"
    if any(row["tabId"] == tab["id"] and row["state"] in {"pending", "answering"} for row in service.permissions.values()):
        return "a question waiting"
    if tab.get("status") in {"returning", "promoting"} or tab.get("fromAgent") or tab.get("handedToUser"):
        return "handed between you and an agent"
    if (tab.get("ownerTask") or {}).get("status") in {"running", "needs_owner"}:
        return "an agent task is using it"
    host = (urlsplit(str(tab.get("url") or "")).hostname or "").lower()
    if host and host in settings(service)["keepAwake"]:
        return "kept awake for this site"
    return None


def _busy(service):
    busy = {row.get("tabId") for row in service.actions.values() if row["status"] in {"queued", "sent"}}
    downloading = {row.get("tabId") for row in service.state["downloads"] if row["status"] in {"started", "progress"}}
    return busy, downloading


def frame_path(service, tab):
    return service.directory / "frames" / (str(tab["id"]) + ".jpg")


def queue_sleep(service, tab):
    tab["sleeping"] = True
    return service.queue("sleep", tab, framePath=str(frame_path(service, tab)))


def sweep(service):
    """Every 15 s while the page view polls: freeze what has been out of sight a minute, sleep what has been out of
    sight the chosen time, archive asleep tabs untouched for the chosen hours. Called with the service lock held."""
    now = time.time()
    if now - getattr(service, "last_sweep", 0) < SWEEP_EVERY_SECONDS:
        return
    service.last_sweep = now
    chosen = settings(service)
    shown = shown_ids(service)
    busy, downloading = _busy(service)
    for tab in list(service.state["tabs"]):
        if tab["id"] not in busy:  # a sleep or freeze the runtime never answered (timed out) is forgotten
            tab.pop("sleeping", None)
            tab.pop("freezeAsked", None)
        if tab.get("engine", "webview2") != "webview2" or tab.get("mirrorOf") or tab.get("sleeping"):
            continue
        idle = idle_seconds(tab, now)
        reason = awake_reason(service, tab, shown, busy, downloading)
        if tab.get("live") and service.connected():
            if reason is None and chosen["sleepAfterMinutes"] and idle >= chosen["sleepAfterMinutes"] * 60:
                queue_sleep(service, tab)
            elif tab["id"] not in shown and not tab.get("frozen") and not tab.get("audible") and not tab.get("freezeAsked") and idle >= FREEZE_AFTER_SECONDS and tab["id"] not in busy:
                tab["freezeAsked"] = True
                service.queue("freeze", tab)
        elif not tab.get("live") and chosen["archiveAfterHours"] and idle >= chosen["archiveAfterHours"] * 3600:
            if reason is None and not tab.get("groupId") and not tab.get("agentOpened"):
                archive(service, tab)


def sleep_now(service, tab):
    from .neyvia_browser import fail
    if tab.get("engine", "webview2") != "webview2" or not tab.get("live") or not service.connected():
        fail("not_awake", "Only an open visible tab can be put to sleep")
    busy, downloading = _busy(service)
    reason = awake_reason(service, tab, shown_ids(service) | ({tab["id"]} if tab["id"] == service.state.get("activeTabId") else set()), busy, downloading)
    if reason:
        fail("keeps_awake", "This tab stays awake: " + reason)
    return queue_sleep(service, tab)


def sleep_idle(service):
    """Eclipse's Clean memory: put every tab out of sight to sleep now, saying why any stays awake."""
    shown = shown_ids(service)
    busy, downloading = _busy(service)
    queued, awake = [], []
    for tab in service.state["tabs"]:
        if tab.get("engine", "webview2") != "webview2" or tab.get("mirrorOf") or not tab.get("live") or tab.get("sleeping"):
            continue
        reason = awake_reason(service, tab, shown, busy, downloading)
        if reason:
            awake.append({"tabId": tab["id"], "title": tab.get("title"), "reason": reason})
        elif service.connected():
            queue_sleep(service, tab)
            queued.append(tab["id"])
    return {"ok": True, "sleeping": queued, "awake": awake}


def finish(service, tab, action, success, result):
    """The native answer to sleep or freeze. Never marks the tab broken: a refused sleep keeps it awake."""
    result = result if isinstance(result, dict) else {}
    if action["op"] == "freeze":
        tab.pop("freezeAsked", None)
        tab["frozen"] = bool(success and result.get("frozen"))
        return
    tab.pop("sleeping", None)
    if not success or not result.get("slept"):
        tab["sleepRefused"] = result.get("reason") or "the page did not answer"
        touch(service, tab)  # try again after another full interval
        return
    scroll = result.get("scroll") if isinstance(result.get("scroll"), dict) else None
    tab.update(live=False, loading=False, status="suspended", agentGranted=False, allowMultipleDownloads=False, frozen=False)
    tab.pop("sleepRefused", None)
    tab["asleep"] = {"at": time.time(), "frame": bool(result.get("frame")),
                     "scroll": {key: scroll.get(key) for key in ("url", "x", "y")} if scroll and scroll.get("url") == tab.get("url") else None}
    service.invalidate_permissions(tab["id"], "Tab went to sleep")
    service.projections.pop(tab["id"], None)
    service.readers.pop(tab["id"], None)


def wake_fields(tab):
    """What the native open needs to put a woken tab back where it was."""
    scroll = (tab.get("asleep") or {}).get("scroll")
    if scroll and scroll.get("url") == tab.get("url"):
        return {"restoreScroll": {"url": scroll["url"], "x": float(scroll.get("x") or 0), "y": float(scroll.get("y") or 0)}}
    return {}


def frame(service, tab):
    """The last picture of a sleeping tab (shown while it wakes), as a data URL, or None."""
    path = frame_path(service, tab)
    if tab.get("private") or not path.is_file() or path.stat().st_size > 4_000_000:
        return {"ok": True, "tabId": tab["id"], "frame": None}
    return {"ok": True, "tabId": tab["id"], "frame": "data:image/jpeg;base64," + base64.b64encode(path.read_bytes()).decode("ascii")}


def forget(service, tab):
    """A tab is gone: its picture goes too."""
    try:
        frame_path(service, tab).unlink(missing_ok=True)
    except OSError:
        pass


# ---------------------------------------------------------------- closed tabs, archive, folders

def remember_closed(service, tab):
    """Search's ghosts: the last 12 closed tabs can come back (never private ones, never an agent's own)."""
    if tab.get("private") or tab.get("mirrorOf") or tab.get("agentOpened") or tab.get("engine", "webview2") != "webview2":
        return
    row = {key: copy.deepcopy(tab.get(key)) for key in ("url", "title", "favicon", "spaceId", "profileId", "pinned", "groupId", "stoppedByOwner") if key != "stoppedByOwner" or tab.get(key)}
    from .neyvia_browser import identity
    service.state.setdefault("closed", []).append({"id": identity("closed"), **row, "closedAt": time.time()})
    service.state["closed"] = service.state["closed"][-CLOSED_STEPS:]


def archive(service, tab):
    """Arc's auto-archive: an asleep tab left alone long enough leaves the list into Archived, one click from back."""
    from .neyvia_browser import identity
    row = {key: copy.deepcopy(tab.get(key)) for key in ("url", "title", "favicon", "spaceId", "profileId", "stoppedByOwner") if key != "stoppedByOwner" or tab.get(key)}
    service.state.setdefault("archived", []).append({"id": identity("archived"), **row, "archivedAt": time.time()})
    service.state["archived"] = service.state["archived"][-ARCHIVE_LIMIT:]
    service.remove(tab)


def restore(service, row, *, owner):
    """Open an archived or closed page again in its space, as the active tab."""
    space = next((s for s in service.state["spaces"] if s["id"] == row.get("spaceId")), None) or service.state["spaces"][0]
    opened = service.request("tab.open", {"url": row["url"], "spaceId": space["id"], **({"pinned": True} if row.get("pinned") else {})}, owner=owner)
    tab = next((t for t in service.state["tabs"] if t["id"] == opened.get("tabId")), None)
    if tab is not None:
        if row.get("groupId") and any(g["id"] == row["groupId"] and g["spaceId"] == tab["spaceId"] for g in service.state.get("groups", [])):
            tab["groupId"] = row["groupId"]
        if row.get("favicon"):
            tab["favicon"] = row["favicon"]
        if row.get("stoppedByOwner"):  # agents stopped there stay stopped when the page comes back
            tab.update(stoppedByOwner=True, pausedByOwner=True, agentGranted=False)
        service.save()
    return opened


def request(service, op, args, *, owner):
    """Owner-only operations of these features. Called with the service lock held."""
    from .neyvia_browser import fail, identity
    if not owner:
        fail("owner_required", "Only the PC owner manages sleeping, archived and grouped tabs")
    if op == "settings.update":
        stored = service.state.setdefault("settings", {})
        if "sleepAfterMinutes" in args:
            if args["sleepAfterMinutes"] not in SLEEP_PACES:
                fail("invalid_setting", "Sleep after 10, 30 or 120 minutes, or 0 for never")
            stored["sleepAfterMinutes"] = args["sleepAfterMinutes"]
        if "archiveAfterHours" in args:
            if args["archiveAfterHours"] not in ARCHIVE_PACES:
                fail("invalid_setting", "Archive after 12, 24 or 168 hours, or 0 for never")
            stored["archiveAfterHours"] = args["archiveAfterHours"]
        if "keepAwake" in args:
            item = args["keepAwake"]
            host = str((item or {}).get("host") or "").lower()
            if not re.fullmatch(r"[a-z0-9.-]{1,253}", host) or type((item or {}).get("enabled")) is not bool:
                fail("invalid_setting", "Keep awake takes {host, enabled}")
            hosts = set(settings(service)["keepAwake"])
            hosts.add(host) if item["enabled"] else hosts.discard(host)
            stored["keepAwake"] = sorted(hosts)[:200]
        service.save()
        return {"ok": True, "settings": settings(service)}
    if op == "tabs.sleep":
        result = sleep_idle(service)
        service.save()
        return result
    if op == "footprint":
        if not service.connected():
            fail("runtime_unavailable", "Open the browser in the desktop app to measure its engine")
        return service.queue("footprint")
    if op == "profile.share_engine":
        return share_engine(service, args)
    if op == "tab.reopen":
        closed = service.state.get("closed", [])
        row = next((r for r in reversed(closed) if r["id"] == args.get("closedId")), None) if args.get("closedId") else (closed[-1] if closed else None)
        if row is None:
            fail("nothing_closed", "No closed tab to bring back")
        closed.remove(row)
        return restore(service, row, owner=owner)
    if op in {"archive.restore", "archive.remove"}:
        archived = service.state.get("archived", [])
        row = next((r for r in archived if r["id"] == args.get("archivedId")), None)
        if row is None:
            fail("unknown_archived", "This archived page is no longer there")
        archived.remove(row)
        if op == "archive.remove":
            service.save()
            return {"ok": True, "archivedId": row["id"]}
        return restore(service, row, owner=owner)
    if op == "group.create":
        name = str(args.get("name") or "").strip()[:80] or "Folder"
        space = next((s for s in service.state["spaces"] if s["id"] == args.get("spaceId")), None)
        if space is None:
            fail("unknown_space", "Choose an existing space")
        groups = service.state.setdefault("groups", [])
        if len(groups) >= 100:
            fail("limit", "Limit is 100 folders")
        group = {"id": identity("group"), "name": name, "spaceId": space["id"], "collapsed": False}
        groups.append(group)
        for tab_id in args.get("tabIds") or []:
            tab = next((t for t in service.state["tabs"] if t["id"] == tab_id), None)
            if tab and tab.get("spaceId", "default") == space["id"] and not tab.get("private") and tab.get("engine", "webview2") == "webview2":
                tab["groupId"] = group["id"]
        service.save()
        return {"ok": True, "group": copy.deepcopy(group)}
    if op in {"group.update", "group.delete"}:
        groups = service.state.get("groups", [])
        group = next((g for g in groups if g["id"] == args.get("groupId")), None)
        if group is None:
            fail("unknown_group", "This folder is no longer there")
        if op == "group.delete":
            groups.remove(group)
            for tab in service.state["tabs"]:
                if tab.get("groupId") == group["id"]:
                    tab.pop("groupId", None)
        else:
            if "name" in args:
                group["name"] = str(args["name"] or "").strip()[:80] or group["name"]
            if "collapsed" in args:
                group["collapsed"] = bool(args["collapsed"])
        service.save()
        return {"ok": True, "groupId": group["id"]}
    tab = service.tab(args)
    if op == "tab.sleep":
        result = sleep_now(service, tab)
        service.save()
        return result
    if op == "tab.frame":
        return frame(service, tab)
    if op == "tab.mute":
        if type(args.get("muted")) is not bool:
            fail("invalid_mute", "muted must be true or false")
        if not tab.get("live") or not service.connected() or tab.get("engine", "webview2") != "webview2":
            fail("runtime_unavailable", "Only an open visible tab can be muted")
        service.refuse_unsupported("mute")
        tab["muted"] = args["muted"]
        result = service.queue("mute", tab, enabled=args["muted"])
        service.save()
        return result
    fail("unknown_operation", "Unknown browser operation")
