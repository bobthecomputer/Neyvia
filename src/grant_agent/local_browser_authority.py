"""Owner-configured local control origins shared by MCP and extension workers."""
from __future__ import annotations
from contextlib import contextmanager
from contextvars import ContextVar
import json
from pathlib import Path
import re
from urllib.parse import unquote, urlparse

_CAPTURE_AUTHORITY = ContextVar("neyvia_browser_capture_authority", default=None)
_APP_PREVIEW = r"/api/app-factory/app-[A-Za-z0-9-]+/(?:~[A-Za-z0-9_-]{32}/)?(?:[A-Za-z0-9._/-]*)?"


def own_screen(value):
    """Whether an address is one of Neyvia's own screens. They sign in whoever opens them on this PC, so what is on them
    is every chat of the person. An App Factory preview on the same address is an app somebody is building."""
    from .browser_site_policy import own_service
    address = str(value or "").strip()
    if not own_service(address):
        return False
    route = unquote(unquote(urlparse(address).path or "/"))
    return ".." in route.split("/") or not re.fullmatch(_APP_PREVIEW, route)


@contextmanager
def capture_authority(root, origin, *, legacy_ports, app_factory=False, preview_port=None):
    """Bind an observational capture to the caller's explicit browser scope."""
    token = _CAPTURE_AUTHORITY.set(lambda page: guard_browser_page(
        root, page, origin, legacy_ports=legacy_ports, app_factory=app_factory, preview_port=preview_port))
    try:
        yield
    finally:
        _CAPTURE_AUTHORITY.reset(token)


def current_capture_authority():
    return _CAPTURE_AUTHORITY.get()


_PAGE_RULE = ContextVar("neyvia_page_rule", default=None)


@contextmanager
def page_rule(refusal):
    """What a page opened inside may ask for: ``refusal(address)`` says why not, or nothing. Yields the addresses that were
    refused, so the answer can name them."""
    refused = []

    def decide(address):
        reason = refusal(address)
        if reason and address not in refused:
            refused.append(address)
        return reason
    token = _PAGE_RULE.set(decide)
    try:
        yield refused
    finally:
        _PAGE_RULE.reset(token)


def current_page_rule():
    return _PAGE_RULE.get()


@contextmanager
def under_page_rule(rule):
    """Another thread's part of the same call: a thread starts without the rule."""
    token = _PAGE_RULE.set(rule)
    try:
        yield
    finally:
        _PAGE_RULE.reset(token)


def answer_request(send, event, refusal):
    """Let one request that Chrome holds go on, or refuse it. Chrome holds each step of a redirect by itself."""
    params = {"requestId": event["requestId"]}
    refused = refusal(str((event.get("request") or {}).get("url") or ""))
    try:
        if refused:
            send("Fetch.failRequest", {**params, "errorReason": "BlockedByClient"})
        else:
            send("Fetch.continueRequest", params)
    except Exception:  # noqa: BLE001 - the page gave this request up, or closed, before the answer came
        pass


def hold_requests(page):
    """Hold a Playwright page to ``page_rule`` until its browser closes, or the session this returns ends. The whole browser is
    asked, not this page alone: a frame from another site, a worker and a new window have their own connection, and
    Playwright's own ``route`` does not see where a redirect leads."""
    refusal = current_page_rule()
    if refusal is None:
        return None
    session = page.context.browser.new_browser_cdp_session()
    session.on("Fetch.requestPaused", lambda event: answer_request(session.send, event, refusal))
    session.send("Fetch.enable", {"patterns": [{"urlPattern": "*"}]})
    return session


@contextmanager
def only_allowed_requests(page):
    """The same for a page in a browser that others use after it. The page is closed at the end."""
    session = hold_requests(page)
    if session is None:
        yield
        return
    try:
        yield
    finally:
        # The page goes first: what is still held when the line ends goes on.
        for end in (lambda: page.context.close(), session.detach):
            try:
                end()
            except Exception:  # noqa: BLE001 - the browser is gone, and its requests with it
                pass


def keep_off_own_screens(page):
    """An agent's lasting page never arrives at one of Neyvia's screens, also not by a link, a form or a redirect: there it
    could answer for the person."""
    if getattr(page, "_neyvia_own_screens", None):
        return
    session = page.context.new_cdp_session(page)
    session.on("Fetch.requestPaused", lambda event: answer_request(session.send, event, own_screen))
    session.send("Fetch.enable", {"patterns": [{"urlPattern": "*", "resourceType": "Document"}]})
    page._neyvia_own_screens = session


def approved_browser_url(root, value, *, legacy_ports, app_factory=False, preview_port=None):
    """The address, when the browser may go there. ``preview_port`` is the port of the service that asks: it opens that
    service's App Factory previews and nothing else on it, so its live screens stay closed."""
    ports = set(legacy_ports)
    path = Path(root) / "config" / "neyvia_browser_authority.json"
    if path.is_file():
        configuration = json.loads(path.read_text(encoding="utf-8"))
        proof_ports = configuration.get("proofPorts", [])
        if configuration.get("schema") != "neyvia.browser-authority.v1" or not isinstance(proof_ports,list):
            raise ValueError("Browser authority config requires explicitly assigned local proof ports")
        # The owner declares the range; browser_ports applies the shared safety
        # limits (unprivileged, bounded, never the live Neyvia ports).
        from .browser_ports import parse_ports
        ports.update(parse_ports(proof_ports))
    parsed = urlparse(str(value or "").strip())
    if parsed.scheme not in {"http","https"} or parsed.username or parsed.password:
        raise ValueError("Browser interaction requires a credential-free http(s) URL")
    if parsed.hostname not in {"127.0.0.1","localhost"} or parsed.port not in ports | ({preview_port} if app_factory and preview_port else set()):
        raise ValueError("Browser interaction URL is outside the approved local fixture origins")
    route = unquote(unquote(parsed.path or "/"))
    if any(part in {".",".."} for part in route.split("/")) or "\\" in route:
        raise ValueError("Browser interaction URL contains a route traversal")
    preview = app_factory and re.fullmatch(_APP_PREVIEW,route)
    if not (preview or parsed.port in ports and (route == "/control" or route.startswith("/control/"))):
        raise ValueError("Browser interaction is limited to approved local control routes")
    return str(value).strip()


def guard_browser_page(root, page, origin, *, legacy_ports, app_factory=False, preview_port=None):
    """Block escaped navigation before Chrome fetches it, including redirects."""
    if not callable(getattr(page,"route",None)):
        raise ValueError("Browser transport cannot enforce navigation authority")
    transport = getattr(page,"context",None)
    if not callable(getattr(transport,"route",None)):
        transport = page
    previous = getattr(page,"_neyvia_navigation_guard",None)
    if previous:
        previous[0].unroute("**/*",previous[1])
    netloc = urlparse(origin).netloc
    def guarded_route(route):
        request = route.request
        try:
            if request.is_navigation_request():
                approved_browser_url(root,request.url,legacy_ports=legacy_ports,app_factory=app_factory,preview_port=preview_port)
            elif urlparse(request.url).netloc != netloc:
                raise ValueError("Browser resource escaped the approved origin")
        except ValueError:
            route.abort()
            return
        if (redirected := getattr(request, "redirected", None)) is not None:
            # installed_browser holds each step of a redirect by itself, and none is followed here either.
            route.abort() if redirected else route.continue_()
        else:
            # Redirected resources also bypass a second route callback. Read
            # one approved response for every request and refuse its Location.
            response = route.fetch(max_redirects=0)
            if 300 <= response.status < 400 and response.headers.get("location"):
                response.dispose()
                route.abort()
            else:
                route.fulfill(response=response)
                response.dispose()
    transport.route("**/*",guarded_route)
    page._neyvia_navigation_guard = (transport,guarded_route)
