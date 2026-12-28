"""Engine side and user side: one model for the Browser and Preview (plan 41 lane L4).

Every page or app Neyvia shows has two sides:

* **Engine side**: what an agent drives, headless, with no window anywhere. A website is an Obscura tab; a local web
  app is the agent's own headless page on it; a desktop app, game or mod installer is a window on Neyvia's hidden
  agent desktop.
* **User side**: the real site or app, exactly as Paul would use it outside Neyvia, shown inside a Neyvia pane so he
  watches and acts there. A website is a Search tab (a real WebView2 page, a child of the Neyvia window, hidden until a
  pane lays it out and never given keyboard focus on open); a local web app is its real page through the project
  preview proxy; a desktop app is its live window from the hidden desktop with Paul's input posted back. Nothing is
  ever started on Paul's own desktop, so nothing pops up, takes focus or covers his work.

Switching: an agent hands an engine page to the user side with ``browser.show_user`` (no click needed; the agent
pauses on that page) and asks for it back with ``browser.take_back``. Back carries the site's sign-in from Paul's
page into the agent's engine, so it goes at once only when Paul has let the agent act on that page; otherwise the page
lights "Return to the agent" and the agent waits. The owner-only sign-in round trip of 26eb7c364 (Sign in → Search →
Return to the agent) is unchanged. ``preview.show_user`` is the same hand-over for a local web app or a running app.

``side_of(service, tab)`` is the plain-words line each pane shows and each tool result carries: which side, who is
driving (the agent or you) and what that means.
"""
from __future__ import annotations

import time
from urllib.parse import urlsplit

NAMES = {"codex": "Codex", "claude-code": "Claude Code", "claude": "Claude", "neyvia": "Neyvia", "opencode": "OpenCode",
         "gemini": "Gemini", "cursor": "Cursor"}
TEXT = {"type": "string"}


def agent_name(tab) -> str:
    return NAMES.get(str(tab.get("openedBy") or ""), "The agent")


def side_of(service, tab) -> dict:
    """Which side a browser tab is on, who drives it and one plain sentence saying so (for the pane and for agents)."""
    name = agent_name(tab)
    engine = tab.get("engine", "webview2")
    task = (tab.get("ownerTask") or {}).get("status") == "needs_owner"
    if engine == "obscura":
        if (tab.get("handedToUser") or {}).get("movePending"):
            return {"side": "engine", "driver": "you", "what": f"{name}'s browser (hidden, no window)",
                    "says": f"{name} handed you this page. It opens as a real Search page in the Neyvia desktop app; here you see its picture."}
        if task:
            driver, says = "you", f"{name} paused here and needs you: {(tab.get('ownerTask') or {}).get('prompt') or 'look at this page'}"
        elif tab.get("agentGranted"):
            driver, says = "agent", f"{name} is driving its own hidden browser. This is a picture of its page; Take over moves the real page to you."
        else:
            driver, says = "nobody", f"{name}'s hidden browser, paused. Let it act, or take the page."
        return {"side": "engine", "driver": driver, "what": f"{name}'s browser (hidden, no window)", "says": says}
    desktop = service.connected() if hasattr(service, "connected") else False
    what = "Search, your real browser" if desktop else "Search (opens in the Neyvia desktop app)"
    handed = tab.get("handedToUser") or {}
    if tab.get("agentGranted"):
        driver, says = "agent", f"{name} can act on this real page. Stop takes it back."
    elif tab.get("backRequested") and tab.get("fromAgent"):
        driver, says = "you", f"{name} asks for this page back. Return to the agent gives it the page with this site's sign-in."
    elif tab.get("fromAgent"):
        why = (handed.get("prompt") or ("Sign in, then return it" if handed.get("reason") == "sign_in" else "")).rstrip(" .")
        driver, says = "you", f"{name} handed you this page{': ' + why if why else ''}. {name} waits until you return it."
    else:
        driver, says = "you", "Your page. You're driving."
    if not desktop:
        says += " The real page opens in the Neyvia desktop app; here you see a picture of it."
    return {"side": "user", "driver": driver, "what": what, "says": says}


def _pane(service, tab_id) -> dict:
    from .cl.renderer_effects import show
    from .neyvia_workspace_tools import workspace_for
    try:
        pane = show(workspace_for(service.root), {"kind": "browser", "target": tab_id, "placement": "side", "side": "right"})
        return {"paneId": pane["paneId"], "paneEventId": str(pane["event"]["id"]), "paneStatus": "pending_renderer"}
    except Exception as error:  # noqa: BLE001 - the hand-over still happened; say why the pane did not open
        return {"paneStatus": "not_requested", "paneError": str(error).splitlines()[0][:200]}


def _move_to_search(service, tab) -> str:
    """Queue the engine page as a Search tab at the same address (caller holds service.lock); returns the action id."""
    from .neyvia_browser import web_url
    pending = next((a for a in service.actions.values() if a.get("promotion") and a.get("tabId") == tab["id"]
                    and a["status"] in {"queued", "sent"}), None)
    if pending:
        return pending["id"]
    url = web_url((service.projections.get(tab["id"]) or {}).get("url") or tab["url"])
    # No importState: the agent's cookies and storage stay in its engine; Paul's own sign-ins apply.
    queued = service.queue("open", tab, url=url)
    service.actions[queued["actionId"]]["promotion"] = True
    tab.update(status="promoting", loading=True)
    return queued["actionId"]


def pending_moves(service) -> None:
    """On a page-view poll (caller holds service.lock): move pages handed to Paul before the page view was attached."""
    moved = False
    for tab in service.state.get("tabs", []):
        handed = tab.get("handedToUser") or {}
        if handed.get("movePending") and not service.stays_closed(tab["url"]):  # Local only: it moves once that is off
            handed.pop("movePending", None)
            if tab.get("engine") == "obscura" and not tab.get("mirrorOf"):
                handed["actionId"] = _move_to_search(service, tab)
            moved = True
    if moved:
        service.save()


def show_user(service, args, *, owner=False) -> dict:
    """Hand a page to the user side and open the browser pane on it. The agent pauses on that page.

    An engine (Obscura) page becomes a Search tab at the same address in Paul's own profile, so his own sign-ins apply
    and the agent's cookies never enter his profile. Without the desktop app's page view, the page stays on the engine
    side and the pane shows its picture, which Paul can take over there."""
    from .neyvia_browser import fail
    reason =str(args.get("reason") or "look")
    if reason not in {"look", "act", "sign_in"}:
        fail("invalid_reason", "reason is look (the person watches), act (the person does a step) or sign_in")
    prompt = " ".join(str(args.get("prompt") or "").split())[:400]
    with service.lock:
        tab = service.tab(args)
        if tab.get("mirrorOf"):
            fail("mirror_tab", "This is a picture of the person's own tab; it is already theirs")
        engine = tab.get("engine", "webview2")
        if not owner and not (tab.get("agentGranted") or tab.get("agentOpened")):
            fail("tab_not_granted", "Only a page an agent opened or was allowed to drive can be handed to the person")
        if not owner and service.another_chats(tab):
            fail("tab_not_granted", "Another chat's agent works in this tab. Hand over a tab of your own")
        if engine == "webview2" and not (tab.get("fromAgent") or tab.get("agentGranted") or tab.get("agentOpened")) and not owner:
            fail("already_users", "This is the person's own page; open the pane with pane.show kind browser")
        moved, action_id = False, None
        if engine == "obscura" and service.connected():
            action_id, moved = _move_to_search(service, tab), True
        # The agent's chat goes with the page: Paul's notes on it (view_marks.browser_send) go back to that chat.
        from .browser_site_policy import current_chat
        chat = "" if owner else str(args.get("chatId") or current_chat() or "")
        tab["handedToUser"] = {"by": "you" if owner else "agent", "reason": reason, "prompt": prompt, "at": time.time(),
                               **({"chatId": chat} if chat else {})}
        if engine == "obscura" and not moved:
            # The desktop app attaches its page view when the browser pane mounts, which this hand-over is about to
            # cause: the move then happens on that first poll (pending_moves). On a phone or the web it stays a picture.
            tab["handedToUser"]["movePending"] = True
        tab.pop("backRequested", None)
        service.state["activeTabId"] = tab["id"]
        service.save()
    # Pause the agent on this page (also tells the visible runtime); Paul gives it back with Return or Let it act.
    if tab.get("agentGranted"):
        service.request("tab.grant", {"tabId": tab["id"], "enabled": False, "pause": True}, owner=True)
    pane = _pane(service, tab["id"])
    with service.lock:
        tab = service.tab(args)
        side = side_of(service, tab)
        if moved:  # the Search tab opens on the page view's next poll; say what Paul sees once it has
            why = prompt.rstrip(" .") or ("Sign in, then return it" if reason == "sign_in" else "")
            side = {"side": "user", "what": "Search, your real browser", "driver": "you",
                    "says": f"{agent_name(tab)} handed you this page{': ' + why if why else ''}. {agent_name(tab)} waits until you return it."}
    host = urlsplit(tab.get("url") or "").hostname or "the page"
    if moved:
        sees = f"The browser pane opens on {host} as a real Search page in the person's own browser profile. They drive it; you are paused on it."
    elif engine == "obscura":
        sees = (f"The browser pane opens on your page on {host}. In the Neyvia desktop app it becomes a real Search page as soon as "
                "the pane's page view attaches; on a phone or the web the person sees its picture and can take it over there.")
    else:
        sees = f"The browser pane opens on the real page on {host}. The person drives it; you are paused on it."
    return {"ok": True, "tabId": tab["id"], "moved": moved, **({"actionId": action_id} if action_id else {}), **pane,
            "sideNow": side, "personSees": sees,
            "next": ("Wait for the person. Read browser.state: this tab's side.driver becomes agent when they let you act, or its engine becomes "
                     "obscura when they return it. browser.take_back asks for it back.")}


def take_back(service, args, *, owner=False) -> dict:
    """Bring a page from the user side back to the agent's engine with that site's sign-in.

    Goes at once for Paul's own call or when he has let the agent act on that page (his grant already covers it);
    otherwise the page asks him (Return to the agent is lit) and the agent waits."""
    from .neyvia_browser import fail
    with service.lock:
        tab = service.tab(args)
        if tab.get("engine", "webview2") == "obscura":
            return {"ok": True, "tabId": tab["id"], "status": "already_engine", "sideNow": side_of(service, tab),
                    "personSees": "Nothing changes: the page is already in your hidden browser."}
        if not tab.get("fromAgent"):
            fail("not_agent_page", "Only a page that came from an agent goes back to it; the person's own tabs stay theirs")
        granted = tab.get("agentGranted") and not tab.get("siteGrant")
        if not (owner or granted):
            tab["backRequested"] = {"at": time.time(), "prompt": " ".join(str(args.get("prompt") or "").split())[:300]}
            service.save()
            return {"ok": True, "tabId": tab["id"], "status": "waiting_for_owner", "sideNow": side_of(service, tab),
                    "personSees": "Their page shows that you ask for it back, with Return to the agent lit. It comes back with this site's sign-in when they select it.",
                    "next": "Wait for the person or end your turn. browser.state shows this tab's engine as obscura once it is back."}
    result = service.request("return", {"tabId": tab["id"]}, owner=True)
    return {**result, "sideNow": {"side": "engine", "driver": "agent", "what": f"{agent_name(tab)}'s browser (hidden, no window)",
                                  "says": "The page is going back to the agent's hidden browser with this site's sign-in."},
            "personSees": "The page leaves Search and goes back to the agent's hidden browser; the browser pane shows its picture."}


# --------------------------------------------------------------------------------------------- preview.show_user

DEFINITIONS = [
    ("preview.show_user",
     "Show the person the real thing you are building or running, inside Neyvia, without any window on their desktop. target is a "
     "local web app address (http://127.0.0.1:5173/: its real page opens in the chat's Live pane), any other http(s) "
     "page (a real Search page in the browser pane), or app:<computer-use session id> (the app, game or installer on "
     "Neyvia's hidden desktop, live in the Preview pane, where the person can use it too). Returns what they now see.",
     {"target": TEXT, "chatId": TEXT, "title": TEXT}, ["target"]),
]


def _loopback(url: str) -> bool:
    import ipaddress
    host = (urlsplit(url).hostname or "").lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def preview_show_user(workspace, args) -> dict:
    from .cl.renderer_effects import show
    target = str(args.get("target") or "").strip()
    if not target:
        raise ValueError("target is a local address, a page address or app:<session id>")
    if target.startswith("app:"):
        session = target[4:].strip()
        if not session:
            raise ValueError("app: needs the computer-use session id (cua.state lists them)")
        pane = show(workspace, {"kind": "preview", "target": session, "placement": "side", "side": "right"})
        return {"ok": True, "paneId": pane["paneId"], "paneEventId": str(pane["event"]["id"]), "paneStatus": "pending_renderer",
                "sideNow": {"side": "user", "driver": "agent", "what": "The app's window on Neyvia's hidden desktop",
                            "says": "The app runs on Neyvia's hidden desktop, never on your screen. The Preview pane shows it live and you can use it there."},
                "personSees": "The Preview pane opens with the app's live window. Nothing opened on their desktop."}
    from urllib.parse import urlsplit as split
    parts = split(target)
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise ValueError("target is an http(s) address or app:<session id>")
    if _loopback(target):
        from .browser_site_policy import current_chat
        chat = str(args.get("chatId") or current_chat() or "")
        if not chat:
            # A native agent's CL call names no chat: its gateway scope (a run id) resolves to the chat, as the
            # make-project tools do. Without it the Live pane opened on "No chat chosen" (L4 real run 3).
            try:
                from .chat_projects import current_chat as calling_chat
                chat = calling_chat(workspace)
            except Exception:  # noqa: BLE001 - Paul's own call or a chat that has not started: no chat to name
                chat = ""
        # The Live pane's project preview proxies the chat's own dev server: the real page (hot reload included) at
        # desktop and phone width, on the desktop app and on the phone alike. It checks the server runs in the
        # chat's folder before showing anything.
        pane = show(workspace, {"kind": "live", "target": f"{chat}|{target}" if chat else target, "placement": "side", "side": "right"})
        return {"ok": True, "paneId": pane["paneId"], "paneEventId": str(pane["event"]["id"]), "paneStatus": "pending_renderer",
                "sideNow": {"side": "user", "driver": "agent", "what": "Your app's real page",
                            "says": f"The real page of the app at {parts.netloc}, updating as it is rebuilt. You can use it there."},
                "personSees": (f"The Live pane opens on the real page at {parts.netloc} (desktop and phone width). It shows only a dev server running in this chat's folder."
                             if chat else "The Live pane opens but names no chat, so it cannot show the page: pass chatId.")}
    from .neyvia_browser import service_for
    service = service_for(workspace.bus.root)
    opened = service.request("tab.open", {"url": target, "engine": "webview2"})
    shown = show_user(service, {"tabId": opened["tabId"], "reason": "look", "prompt": str(args.get("title") or "")[:200]})
    return {**shown, "opened": {key: opened.get(key) for key in ("tabId", "actionId", "status")}}
