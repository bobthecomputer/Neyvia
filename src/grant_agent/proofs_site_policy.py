"""Outcomes for plan 31 track C: agents browse according to Paul's Browsing setting.

Each case drives the real BrowserService (state, grants, queue) with a fake headless engine,
real chat, checklist, memory and question stores in a scratch root, and an injected LAYA
rater and learner. No model, network or window is used.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

CONTRACTS = (
    "site-policy.modes",
    "site-policy.index",
    "site-policy.user-words",
    "site-policy.laya-plan",
    "site-policy.one-question",
    "site-policy.answer-remembered",
    "site-policy.owner-only",
    "browser.release.admission",
    "browser.laya.projection-budget",
    "laya.loopback-no-proxy",
    "browser.laya.legacy-precedence",
)


def _require(condition, message):
    if not condition:
        raise AssertionError(message)


class FakeEngine:
    """Stands in for Obscura: every page is a simple observed document."""

    def __init__(self):
        self.calls = []
        self.urls = {}
        self.process = type("Process", (), {"pid": 0})()
        self.endpoint = "fake"

    def status(self):
        return {"connected": True, "engine": "obscura", "sessionId": "site-policy-session", "stealth": False}

    def page(self, url):
        from urllib.parse import urlsplit
        signin = "/login" in urlsplit(url).path
        return {"url": url, "title": urlsplit(url).hostname, "revision": "r-" + str(len(self.calls)), "readyState": "complete",
                "text": "Sign in to continue" if signin else "A page", "elements": [{"id": "1", "name": "Search", "actions": ["click", "fill"]}],
                **({"authentication": {"required": True}} if signin else {})}

    def run(self, profile, method, *args):
        self.calls.append((method, args))
        if method == "open":
            self.urls[args[0]] = args[1]
            return self.page(args[1])
        if method == "navigate":
            self.urls[args[0]] = args[1]
            return self.page(args[1])
        if method == "observe":
            return self.page(self.urls[args[0]])
        if method == "action":
            return {"ok": True, "observation": self.page(self.urls[args[0]]), "verification": {"verified": True}}
        if method == "close":
            return {}
        raise ValueError("Fake engine has no " + method)


class World:
    """A scratch workspace with a browser, a chat, its checklist and Paul's memory."""

    def __init__(self, root, *, messages=(), checklist=(), intents=()):
        from . import browser_site_policy as policy
        from .neyvia_browser import BrowserService
        from .neyvia_conversations import NeyviaConversationStore
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.store = store = NeyviaConversationStore(self.root)
        self.chat = store.create_conversation(title="Site policy check")["conversationId"]
        for text in messages:
            store.append_turn(self.chat, role="user", content=text)
        if checklist:
            from .ui_command_bus import bus_for
            bus_for(self.root).put("plan:" + self.chat, {"items": [{"text": text, "status": "pending"} for text in checklist]})
        if intents:
            from .cue_memory import CueMemoryStore, MemoryContext
            context = MemoryContext(self.root, "paul", self.root / "project", source_kind="person", explicit_write=True)
            memory = CueMemoryStore(context)
            generation = 0
            for index, text in enumerate(intents):
                generation = memory.mutate("remember", {"requestId": f"intent-{index}", "key": f"intent {index}", "content": text, "kind": "intent"})["generation"]
            memory.mark_session(self.chat, generation)
        self.service = BrowserService(self.root)
        self.service.headless = FakeEngine()
        self.learned = []
        self.rated = []
        policy.LEARN = lambda root, domain, payload, label, source: self.learned.append(
            {"domain": domain, "input": payload, "label": label, "source": source})
        policy.SPAWN = lambda fn: fn()
        policy.TRIAGE = None
        policy._WORDS_CACHE.clear()

    def as_agent(self, fn, chat=None):
        from .neyvia_agentview import AGENT_CLIENT
        token = AGENT_CLIENT.set({"chatId": chat or self.chat, "app": "neyvia"})
        try:
            return fn()
        finally:
            AGENT_CLIENT.reset(token)

    def agent(self, op, args, chat=None):
        return self.as_agent(lambda: self.service.request(op, args), chat)

    def refused(self, op, args, chat=None):
        from .neyvia_browser import BrowserError
        try:
            self.agent(op, args, chat)
        except BrowserError as error:
            return error
        raise AssertionError(f"{op} {args} was not refused")

    def mode(self, mode):
        self.service.request("site.policy", {"mode": mode}, owner=True)

    def questions(self, pending_only=True):
        from .agent_questions import list_questions
        return list_questions(self.root, pending_only=pending_only)


def modes(scratch):
    observed = {}
    world = World(scratch / "modes")
    # Ask me: the old rule. Any tab opens, but navigation needs Paul's grant.
    world.mode("ask")
    opened = world.agent("tab.open", {"url": "https://unknown-shop.example/"})
    _require(opened["tab"]["agentGranted"] is False, "Ask me granted an agent tab")
    error = world.refused("tab.navigate", {"tabId": opened["tabId"], "url": "https://en.wikipedia.org/wiki/Tea"})
    _require(error.code == "tab_not_granted", f"Ask me navigation gave {error.code}")
    world.service.request("tab.grant", {"tabId": opened["tabId"], "enabled": True}, owner=True)
    world.agent("tab.navigate", {"tabId": opened["tabId"], "url": "https://unknown-shop.example/cart"})
    observed["ask"] = {"openGranted": False, "navigation": error.code, "afterOwnerGrant": "navigated"}
    _require(not world.questions(), "Ask me created a question")
    # Follow my intent: reference sites open and are controllable; others ask.
    world.mode("intent")
    wiki = world.agent("tab.open", {"url": "https://en.wikipedia.org/wiki/Tea"})
    _require(wiki["tab"]["agentGranted"] and wiki["tab"]["siteGrant"]["basis"] == "reference-index", "intent did not grant an index site")
    error = world.refused("tab.open", {"url": "https://unknown-shop.example/"})
    _require(error.code == "site_needs_owner", f"intent open of an unknown site gave {error.code}")
    observed["intent"] = {"index": wiki["tab"]["siteGrant"], "unknown": error.code}
    # A caller with no agent identity keeps the old open, without control outside the setting.
    before = len(world.questions())
    plain = world.service.request("tab.open", {"url": "https://unknown-shop.example/"})
    _require(plain["tab"]["agentGranted"] is False, "an unidentified open gained control")
    from .neyvia_browser import BrowserError
    try:
        world.service.request("tab.navigate", {"tabId": plain["tabId"], "url": "https://unknown-shop.example/cart"})
    except BrowserError as unidentified:
        _require(unidentified.code == "site_needs_owner" and "Ask the person in your reply" in str(unidentified)
                 and len(world.questions()) == before, f"unidentified navigation gave {unidentified.code} or an orphan question")
    else:
        raise AssertionError("an unidentified caller navigated outside the setting")
    observed["intent"]["unidentifiedOpen"] = "opened without control"
    # Full access: any public site; Paul's own machine still asks.
    world.mode("full")
    shop = world.agent("tab.open", {"url": "https://another-unknown.example/"})
    _require(shop["tab"]["siteGrant"]["basis"] == "full-access", "full access did not grant")
    error = world.refused("tab.open", {"url": "http://192.168.1.20:8080/"})
    _require(error.code == "site_needs_owner", f"full access opened a local address: {error.code}")
    observed["full"] = {"public": shop["tab"]["siteGrant"]["basis"], "local": error.code}
    from .browser_site_policy import decide
    named_private = World(scratch / "named-private", messages=["Check http://192.168.50.9 and http://localhost:5173"])
    for mode in ("intent", "full"):
        named_private.mode(mode)
        for url in ("http://192.168.50.9/", "http://localhost:5173/"):
            decision = decide(named_private.root, url, chat=named_private.chat)
            _require(not decision["allowed"] and decision["basis"] == "local-address",
                     f"Naming a private address granted it in {mode}: {decision}")
    observed["namedPrivate"] = "requires explicit owner answer in intent and full"
    from .browser_site_policy import DEFAULT_MODE, load
    _require(DEFAULT_MODE == "intent" and load(scratch / "fresh-default")["mode"] == "intent", "default mode is not Follow my intent")
    observed["default"] = DEFAULT_MODE
    return observed


def index(scratch):
    from .browser_site_policy import decide
    world = World(scratch / "index")
    hosts = {
        "https://en.wikipedia.org/wiki/Tea": True, "https://developer.mozilla.org/en-US/docs/Web": True,
        "https://github.com/bobthecomputer/Neyvia": True, "https://pypi.org/project/requests/": True,
        "https://www.npmjs.com/package/react": True, "https://stackoverflow.com/questions/1": True,
        "https://arxiv.org/abs/1706.03762": True, "https://docs.stripe.com/api": True,
        "https://wikipedia.org.lookalike.example/": False, "https://notgithub.com/": False,
        "http://localhost:5173/": False,
    }
    seen = {}
    for url, expected in hosts.items():
        decision = decide(world.root, url, chat=world.chat)
        seen[url] = decision["basis"]
        _require(decision["allowed"] is expected, f"index decision for {url} was {decision}")
    return seen


def user_words(scratch):
    """With a shared memory store of its own: outside a repository, as in an installed Neyvia, the shared store and the
    older one below would be one file, and copying a file onto itself never ends."""
    import os
    from unittest.mock import patch
    with patch.dict(os.environ, {"NEYVIA_TASK_MEMORY_ROOT": str(Path(scratch).resolve() / "shared-memory")}):
        return _user_words(scratch)


def _user_words(scratch):
    from .browser_site_policy import decide
    world = World(scratch / "words",
                  messages=["Please compare the prices on https://shop.acme-tools.example/catalog and on Figtree's site and Etsy",
                            "also check status.vendor-cloud.example:8443"],
                  checklist=["Read the changelog at changes.widgetco.example"],
                  intents=["Always cross-check claims against factcheck-desk.example"])
    world.service.request("site.policy", {"mode": "intent"}, owner=True)
    cases = {
        "https://shop.acme-tools.example/catalog/item": ("your-words", True),     # a full address in a message
        "https://www.etsy.com/search": ("your-words", True),                      # a well-known site mentioned by name
        "https://figtree.example/pricing": ("outside-intent", False),             # a word is no address: anyone can own it
        "https://status.vendor-cloud.example:8443/": ("your-words", True),        # domain with its port
        "https://changes.widgetco.example/": ("your-words", True),               # the chat's checklist
        "https://factcheck-desk.example/": ("your-words", True),                 # a sticky intent note
        "https://acme-tools.example.attacker.example/": ("outside-intent", False),  # a lookalike
        "https://unrelated-site.example/": ("outside-intent", False),
    }
    seen = {}
    for url, (basis, allowed) in cases.items():
        decision = decide(world.root, url, chat=world.chat)
        seen[url] = decision["basis"]
        _require(decision["allowed"] is allowed and decision["basis"] == basis, f"user-words decision for {url}: {decision}")
    other = decide(world.root, "https://shop.acme-tools.example/", chat="another-chat")
    _require(not other["allowed"], "one chat's words opened a site for another chat")
    # The agent may actually open and drive the named site.
    opened = world.agent("tab.open", {"url": "https://shop.acme-tools.example/catalog"})
    action = world.agent("action", {"tabId": opened["tabId"], "revision": world.service.projections[opened["tabId"]]["revision"],
                                    "element": "1", "action": "click"})
    _require(action.get("status") == "done" or action.get("ok"), f"named site action failed: {action}")
    seen["otherChat"] = other["basis"]
    # A site Paul names mid-chat opens at once, even with his earlier words cached.
    world.store.append_turn(world.chat, role="user", content="Now open fresh-mention.example too")
    fresh = world.agent("tab.open", {"url": "https://fresh-mention.example/"})
    _require(fresh["tab"]["siteGrant"]["basis"] == "your-words" and not world.questions(), "a just-named site was asked about")
    seen["justNamed"] = fresh["tab"]["siteGrant"]["basis"]
    # Sticky intent follows the current canonical cue store, with no cross-project/account or unbound fallback.
    from . import browser_site_policy as policy
    from .cue_memory import CueMemoryStore, MemoryContext
    from contextlib import closing
    import sqlite3
    memory = CueMemoryStore(MemoryContext(world.root, "paul", world.root / "project", source_kind="person", explicit_write=True))
    for owner, project in (("paul", "other-project"), ("other-person", "project")):
        foreign = CueMemoryStore(MemoryContext(world.root, owner, world.root / project, source_kind="person", explicit_write=True))
        saved = foreign.mutate("remember", {"requestId": "foreign-intent", "key": "foreign-intent", "content": "foreign-intent.example", "kind": "intent"})
        foreign.mark_session("foreign-chat-" + owner + project, saved["generation"])
    memory.mutate("remember", {"requestId": "expired-intent", "key": "expired-intent", "content": "expired-intent.example",
                               "kind": "intent", "expiresAt": "2000-01-01T00:00:00Z"})
    own_notes = policy._intent_notes(world.root, world.chat)
    _require(own_notes == ["Always cross-check claims against factcheck-desk.example"], f"intent scope/expiry: {own_notes}")
    _require(policy._intent_notes(world.root, "unbound-chat") == [] and policy._intent_notes(world.root, "") == [], "unbound chat inherited notes")
    legacy = world.root / ".agent_control/private_memory/store.sqlite3"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(memory.path)) as source, closing(sqlite3.connect(legacy)) as target:
        source.backup(target)
        target.execute("INSERT INTO sessions VALUES(?,?,?,?)", (*memory.context.identity, "legacy-bound", memory.generation()))
        target.commit()
    _require(policy._intent_notes(world.root, "legacy-bound") == own_notes, "known legacy binding stopped working")
    _require(policy._intent_notes(world.root, "unknown-legacy") == [], "legacy fallback inherited unrelated notes")
    memory.mark_session("ambiguous-chat", memory.generation())
    foreign.mark_session("ambiguous-chat", foreign.generation())
    _require(policy._intent_notes(world.root, "ambiguous-chat") == [], "ambiguous account binding selected a memory scope")
    row = next(row for row in memory.snapshot()["memories"] if row["kind"] == "intent")
    memory.mutate("forget", {"requestId": "forget-intent", "id": row["id"], "expectedRevision": row["revision"]})
    _require(policy._intent_notes(world.root, world.chat) == [], "forgotten canonical note resurrected from legacy")
    seen["intentMemory"] = "canonical scope; other account/project, unbound, expired, forgotten and ambiguous excluded; known legacy kept"
    return seen


class _Headers(dict):
    def get(self, key, default=None):
        return next((value for name, value in self.items() if name.lower() == str(key).lower()), default)


class _Handler:
    """Just enough of BaseHTTPRequestHandler for one JSON POST."""

    protocol_version = "HTTP/1.1"

    def __init__(self, body):
        import io
        self.headers = _Headers({"Content-Type": "application/json", "Content-Length": str(len(body))})
        self.rfile, self.wfile, self.status, self.client_address = io.BytesIO(body), io.BytesIO(), None, ("127.0.0.1", 0)

    def send_response(self, status):
        self.status = status

    def send_header(self, *_):
        pass

    def end_headers(self):
        pass


def identity_paths(scratch):
    """The chat identity reaches the policy from a native chat (gateway) and a worker (tools/call)."""
    import io
    import urllib.request
    from urllib.parse import urlparse
    from . import browser_site_policy as policy, neyvia_cl, neyvia_ui_api
    from .neyvia_gateway import NeyviaToolGateway
    from .neyvia_ui_client import call_tool
    world = World(scratch / "identity", messages=["Compare the plans on pricing-page.example please"])
    world.mode("intent")
    url = "https://pricing-page.example/plans"
    observed = {}

    def probe(arguments):
        return {"chat": policy.current_chat(), "agent": policy.acting_agent(),
                "tab": world.service.request("tab.open", arguments) if arguments.get("url") else None}
    # 1. A native chat's browser tool call: the gateway binds the chat it works for.
    gateway = NeyviaToolGateway(world.root, action_scope=world.chat, managed_capabilities=False)
    gateway.native = type("Native", (), {"call": staticmethod(lambda tool_id, arguments: probe(arguments))})()
    native = gateway._call_bound_native("neyvia.browser.open", {"url": url})
    _require(native["chat"] == world.chat and native["tab"]["tab"]["siteGrant"]["basis"] == "your-words",
             f"the native chat did not reach the policy: {native['chat']!r}")
    gateway.work_scope = "http-owner:session"
    owner_channel = gateway._call_bound_native("neyvia.browser.state", {})
    _require(owner_channel["chat"] == "" and owner_channel["agent"] is False, "the owner HTTP channel was taken for a chat")
    observed["native"] = {"chat": native["chat"] == world.chat, "basis": native["tab"]["tab"]["siteGrant"]["basis"], "ownerChannel": "no chat"}
    # 2. A worker (MCP server) with NEYVIA_CHAT_ID: the client sends it, tools/call binds it.
    sent = []

    class Opener:
        def open(self, request, timeout=None):
            if request.full_url.endswith("/api/ui/tools/call"):
                sent.append(json.loads(request.data))
            return io.BytesIO(json.dumps({"data": {"ok": True, "result": {"ok": True}}}).encode())
    saved = (urllib.request.build_opener, neyvia_ui_api.bind_backend, neyvia_ui_api.workspace_for, neyvia_cl.call_owner)
    env = {key: os.environ.get(key) for key in ("NEYVIA_UI_BACKEND_URL", "NEYVIA_CHAT_ID", "NEYVIA_APP")}
    try:
        urllib.request.build_opener = lambda *args: Opener()
        # One of Neyvia's own chats; a Claude Code worker's chat is filed under its full outside id instead.
        os.environ.update(NEYVIA_UI_BACKEND_URL="http://127.0.0.1:9", NEYVIA_CHAT_ID=world.chat, NEYVIA_APP="neyvia")
        call_tool("browser.open", {"url": url})
        _require(sent and sent[0].get("_agent", {}).get("chatId") == world.chat, f"the worker did not send its chat: {sent}")
        for key in env:
            os.environ.pop(key, None)  # the service process has no chat of its own
        seen = []
        neyvia_ui_api.bind_backend = lambda backend: None
        neyvia_ui_api.workspace_for = lambda *args, **kwargs: None
        neyvia_cl.call_owner = lambda workspace, name, arguments, **kwargs: (seen.append(probe(arguments)) or {"ok": True})
        backend = type("Backend", (), {"root": world.root, "username": "paul",
                                        "authenticated_session": staticmethod(lambda handler: {"username": "paul", "sessionId": "s1"})})()
        handler = _Handler(json.dumps(sent[0]).encode())
        neyvia_ui_api.serve(backend, handler, urlparse("/api/ui/tools/call"), "POST")
        _require(handler.status == 200 and seen and seen[0]["chat"] == world.chat and seen[0]["agent"] is True,
                 f"tools/call did not bind the worker's chat: {handler.status} {seen}")
        _require(seen[0]["tab"]["tab"]["siteGrant"]["basis"] == "your-words", "the worker's chat words were not used")
        _require(policy.current_chat() == "", "the chat leaked past the request")
        observed["worker"] = {"sentChat": True, "boundChat": True, "basis": seen[0]["tab"]["tab"]["siteGrant"]["basis"]}
    finally:
        urllib.request.build_opener, neyvia_ui_api.bind_backend, neyvia_ui_api.workspace_for, neyvia_cl.call_owner = saved
        for key, value in env.items():
            os.environ.pop(key, None) if value is None else os.environ.__setitem__(key, value)
    return observed


def laya_plan(scratch):
    from . import browser_site_policy as policy
    world = World(scratch / "plan", messages=["Find a good recipe for green tea ice cream"])
    world.mode("intent")
    verdicts = {"recipes-approved.example": {"route": "laya", "decision": "allow", "confidence": 0.98},
                "recipes-held.example": {"route": "laya", "decision": "ask", "confidence": 0.97},
                "recipes-unsure.example": {"route": "escalate", "decision": None, "confidence": 0.6},
                "recipes-offline.example": {"route": "unavailable", "decision": None, "confidence": None}}

    def rate(root, task, question, options, *, context):
        world.rated.append({"task": task, "question": question, "options": options, "context": context})
        return verdicts[context["host"]]
    policy.TRIAGE = rate
    result = world.agent("site_plan", {"sites": [{"url": "https://" + host + "/", "reason": "recipe ideas"} for host in verdicts]
                                       + [{"url": "https://en.wikipedia.org/wiki/Ice_cream", "reason": "background"}]})
    by_host = {row["host"]: row for row in result["sites"]}
    _require(by_host["recipes-approved.example"]["verdict"] == "allowed", "LAYA allow was not admitted")
    _require(by_host["en.wikipedia.org"]["basis"] == "reference-index" and "laya" not in by_host["en.wikipedia.org"], "index site was sent to LAYA")
    for host in ("recipes-held.example", "recipes-unsure.example", "recipes-offline.example"):
        _require(by_host[host]["verdict"] == "ask-owner", f"{host} was admitted without LAYA allow")
    _require(all(row["task"] == "site-visit" and row["options"] == ["allow", "ask"] and row["context"]["reason"] == "recipe ideas"
                 and "green tea" in row["context"]["ask"] for row in world.rated), "LAYA was not asked with the user's ask and the reason")
    _require(result["status"] == "site_needs_owner" and result["question"]["questionId"], "unplanned sites did not raise a question")
    pending = world.questions()
    _require(len(pending) == 1 and all(host in pending[0]["question"] for host in ("recipes-held.example", "recipes-unsure.example", "recipes-offline.example")),
             f"expected one question covering the three sites: {pending}")
    opened = world.agent("tab.open", {"url": "https://recipes-approved.example/matcha"})
    _require(opened["tab"]["siteGrant"]["basis"] == "site-plan", "approved plan site did not open on its plan")
    error = world.refused("tab.open", {"url": "https://recipes-unsure.example/"})
    _require(error.code == "site_needs_owner" and len(world.questions()) == 1, "escalated plan site opened or asked twice")
    return {"verdicts": {host: row["verdict"] for host, row in by_host.items()}, "questionId": pending[0]["questionId"],
            "layaCalls": len(world.rated)}


def one_question(scratch):
    world = World(scratch / "ask", messages=["Look into tea prices"])
    world.mode("intent")
    first = world.refused("tab.open", {"url": "https://tea-market.example/prices"})
    second = world.refused("tab.open", {"url": "https://tea-market.example/other"})
    pending = world.questions()
    _require(first.code == second.code == "site_needs_owner", "outside navigation did not need the owner")
    _require(len(pending) == 1, f"the ask path created {len(pending)} questions")
    question = pending[0]
    _require(question["questionId"] in str(first) and question["conversationId"] == world.chat and question["sessionId"] == world.chat,
             "the refusal did not name the chat's question")
    _require(question["options"] == ["Allow for this chat", "Always allow", "Don't open it"], f"options were {question['options']}")
    _require("End your turn" in str(first), "the refusal did not tell the agent to end its turn")
    _require(first.receipt["question"]["questionId"] == question["questionId"], "the refusal receipt lacks the question")
    # The same rule holds for navigating an allowed tab elsewhere.
    wiki = world.agent("tab.open", {"url": "https://en.wikipedia.org/wiki/Tea"})
    third = world.refused("tab.navigate", {"tabId": wiki["tabId"], "url": "https://tea-market.example/prices"})
    _require(third.code == "site_needs_owner" and len(world.questions()) == 1, "navigation asked a second question")
    return {"questionId": question["questionId"], "question": question["question"], "options": question["options"],
            "refusal": first.code}


def answer_remembered(scratch):
    from .agent_questions import answer_question
    from .browser_site_policy import SITE_QUESTION, site_observation, chat_words
    world = World(scratch / "answer", messages=["Look into tea prices"])
    world.mode("intent")
    error = world.refused("tab.open", {"url": "https://tea-market.example/prices"})
    question = world.questions()[0]
    expected_input = site_observation("tea-market.example", "", chat_words(world.root, world.chat))
    answer_question(world.root, question["questionId"], "Allow for this chat")
    opened = world.agent("tab.open", {"url": "https://tea-market.example/prices"})
    _require(opened["tab"]["siteGrant"]["basis"] == "allowed-for-chat", f"chat allowance not remembered: {opened['tab'].get('siteGrant')}")
    other = world.refused("tab.open", {"url": "https://tea-market.example/prices"}, chat="another-chat")
    _require(other.code == "site_needs_owner", "a chat allowance leaked to another chat")
    _require(world.learned and world.learned[0]["domain"] == "triage:site-visit" and world.learned[0]["label"] == "allow"
             and world.learned[0]["input"] == {"question": SITE_QUESTION, "context": expected_input[1], "options": ["allow", "ask"]},
             f"LAYA was not taught the answer with the triage observation: {world.learned}")
    # "Don't open it" is remembered too, and LAYA learns "ask".
    world.refused("tab.open", {"url": "https://tea-forum.example/"})
    second = next(row for row in world.questions() if row["sessionId"] == world.chat)
    answer_question(world.root, second["questionId"], "Don't open it")
    refused = world.refused("tab.open", {"url": "https://tea-forum.example/"})
    _require(refused.code == "site_refused" and world.learned[-1]["label"] == "ask", "a refusal was not remembered or taught")
    # "Always allow" covers every chat.
    world.refused("tab.open", {"url": "https://tea-news.example/"}, chat="third-chat")
    third = next(row for row in world.questions() if row["sessionId"] == "third-chat")
    answer_question(world.root, third["questionId"], "Always allow")
    anywhere = world.agent("tab.open", {"url": "https://tea-news.example/"}, chat="fourth-chat")
    _require(anywhere["tab"]["siteGrant"]["basis"] == "allowed-always", "an always allowance was not remembered")
    return {"firstRefusal": error.code, "chatAllowance": opened["tab"]["siteGrant"]["basis"], "otherChat": other.code,
            "refusal": refused.code, "always": anywhere["tab"]["siteGrant"]["basis"],
            "taught": [row["label"] for row in world.learned]}


def owner_only(scratch):
    from .browser_task import _wall
    world = World(scratch / "owner")
    world.mode("full")
    observed = {}
    opened = world.agent("tab.open", {"url": "https://any-site.example/"})
    # Changing grants, website permissions or the Browsing setting stays Paul's.
    for op, args in (("tab.grant", {"tabId": opened["tabId"], "enabled": True}),
                     ("permission.answer", {"requestId": "x", "decision": "allow", "origin": "https://any-site.example", "profileId": "default", "navigationEpoch": 0}),
                     ("site.policy", {"mode": "full"})):
        error = world.refused(op, args)
        _require(error.code == "owner_required", f"{op} by an agent gave {error.code}")
        observed[op] = error.code
    # Signing in stays Paul's even under full access (headless and visible tabs).
    login = world.agent("tab.navigate", {"tabId": opened["tabId"], "url": "https://any-site.example/login"})
    error = world.refused("action", {"tabId": opened["tabId"], "revision": login["observation"]["revision"] if "observation" in login else world.service.projections[opened["tabId"]]["revision"],
                                     "element": "1", "action": "fill", "value": "x"})
    _require(error.code == "auth_required", f"headless sign-in action gave {error.code}")
    observed["headlessSignIn"] = error.code
    service = world.service
    service.token, service.last_poll = "runtime", time.monotonic()
    visible = world.agent("tab.open", {"url": "https://any-site.example/login", "engine": "webview2"})
    tab = service.tab({"tabId": visible["tabId"]})
    tab.update(live=True, loading=False, status="live")
    service.projections[tab["id"]] = FakeEngine().page(tab["url"])
    error = world.refused("action", {"tabId": tab["id"], "revision": service.projections[tab["id"]]["revision"], "element": "1", "action": "fill", "value": "x"})
    _require(error.code == "auth_required", f"visible sign-in action gave {error.code}")
    observed["visibleSignIn"] = error.code
    # Human checks and sign-in pages are still owner walls for browser tasks.
    _require(_wall({"title": "Just a moment...", "text": ""}) == "javascript_challenge"
             and _wall({"text": "Please verify you are human"}) == "captcha"
             and _wall({"authentication": {"required": True}}) == "authentication", "owner walls changed")
    observed["walls"] = "unchanged"
    # A tab the person opened: another address there follows the Browsing setting, and in ask mode the tab is theirs
    # until they hand it over. Taking over an agent tab pauses the agent.
    own = service.request("tab.open", {"url": "https://en.wikipedia.org/wiki/Tea", "engine": "obscura"}, owner=True)
    error = world.refused("tab.navigate", {"tabId": own["tabId"], "url": "http://192.168.1.20:8080/"})
    _require(error.code == "site_needs_owner", f"an agent took the person's tab to a local address: {error.code}")
    world.mode("ask")
    error = world.refused("tab.navigate", {"tabId": own["tabId"], "url": "https://en.wikipedia.org/wiki/Coffee"})
    _require(error.code == "tab_not_granted", f"the person's own tab was driven in ask mode: {error.code}")
    observed["ownTab"] = error.code
    world.mode("full")
    service.runtime({"token": "runtime", "op": "report", "event": {"type": "user_input", "tabId": opened["tabId"]}})
    error = world.refused("tab.navigate", {"tabId": opened["tabId"], "url": "https://any-site.example/next"})
    _require(error.code == "tab_not_granted", f"agent kept a tab Paul took over: {error.code}")
    observed["takenOver"] = error.code
    # Page text is data: a page naming a site does not allow it.
    from .browser_site_policy import decide
    world.service.request("site.policy", {"mode": "intent"}, owner=True)
    _require(not decide(world.root, "https://page-said-so.example/", chat=world.chat)["allowed"], "page content allowed a site")
    return observed


def release_admission(scratch):
    """Reopen the packaged admission through the real frozen runtime locator."""
    import importlib.util
    import shutil
    import sys
    repo = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("phase0_promote", repo / "scripts/nx_promote.py")
    promote = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(promote)
    backend = scratch / "frozen-browser"
    packaged = promote.package_browser_admission(repo, backend)
    _require(packaged.get("available"), "No real admitted engine is available for the packaging witness")
    module_path = backend / "src/grant_agent/browser_obscura.py"
    module_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(repo / "src/grant_agent/browser_obscura.py", module_path)
    spec = importlib.util.spec_from_file_location("grant_agent._frozen_browser_witness", module_path)
    frozen = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = frozen
    try:
        spec.loader.exec_module(frozen)
        binary = frozen.managed_executable()
        _require(binary.is_file(), "Frozen runtime did not resolve the admitted engine")
    finally:
        sys.modules.pop(spec.name, None)
    bad_source = scratch / "changed-admission"
    receipt = bad_source / "scripts/evidence" / Path(packaged["receipt"]).name
    receipt.parent.mkdir(parents=True, exist_ok=True)
    changed = json.loads(Path(packaged["receipt"]).read_text(encoding="utf-8"))
    changed["engineBinary"]["sha256"] = "0" * 64
    receipt.write_text(json.dumps(changed), encoding="utf-8")
    try:
        promote.package_browser_admission(bad_source, scratch / "refused-package")
    except ValueError:
        pass
    else:
        _require(False, "Changed engine hash was packaged")
    return {**packaged, "frozenRuntimeResolved": str(binary), "changedHashRefused": True}


def projection_budget(scratch):
    """A real-sized public page (300 controls, 60 kB of text) projects within the CPU service view budget."""
    from .laya_client import browser_client as client
    controls = [{"id": f"e{n}", "role": "link" if n % 3 else "button", "name": "control " * 30 + str(n), "value": "",
                 "enabled": True, "actions": ["click"] if n % 2 else ["focus"], "secret": False} for n in range(300)]
    observation = {"url": "https://example.test/long", "title": "Long page", "text": "word " * 12000, "readyState": "complete",
                   "tables": [{"rows": [["a" * 400] * 4]}] * 6, "elements": controls, "revision": "r1"}
    projected = client.project_grounded_state(observation, {"goal": "read the page"})
    current, kept = projected["current"], projected["controls"]
    _require(client.MIN_CONTROLS <= len(kept) <= client.MAX_CONTROLS, "control count is not bounded")
    _require(all("click" in c["actions"] for c in kept), "actionable controls were not kept first")
    _require(all(len(c["name"]) <= client.CONTROL_TEXT_CHARS and c.get("nameTruncated") for c in kept), "control names not bounded or unmarked")
    _require(client.MIN_TEXT_CHARS <= len(current["text"]) <= client.TEXT_CHARS and current["truncated"] is True, "page text not bounded or unmarked")
    _require(current.get("controlsTruncated") is True and current.get("tablesTruncated") is True, "truncation not reported")
    view = json.dumps(projected, ensure_ascii=False)  # goal, controls, current, progress, receipts: the whole view
    _require(len(view) <= client.VIEW_CHARS < 8192, f"rendered projection is {len(view)} characters")
    # Worst case: every kept control carries a full-length name and value, plus one oversized table.
    heavy = {**observation, "elements": [{**c, "value": "v" * 300, "actions": ["click", "fill"]} for c in controls],
             "tables": [{"rows": [["t" * 5000]]}]}
    worst = client.project_grounded_state(heavy, {"goal": "g" * 200, "progress": "p" * 300, "action_receipts": ["r" * 200] * 3})
    rendered = len(json.dumps(worst, ensure_ascii=False))
    _require(rendered <= client.VIEW_CHARS, f"worst-case projection is {rendered} characters")
    _require(worst["current"]["tables"] == [] and worst["current"]["tablesTruncated"] is True, "oversized single table kept")
    _require(client.MIN_CONTROLS <= len(worst["controls"]) <= client.MAX_CONTROLS and worst["current"]["controlsTruncated"] is True, "controls not fitted")
    frozen = client.project_grounded_state(observation, {"goal": "g", "decision_profile": "public_observed_fields@1"})
    _require("controlsTruncated" not in frozen["current"] and len(frozen["controls"]) <= 16, "frozen fitting profile changed")
    return {"controls": len(kept), "textChars": len(current["text"]), "viewChars": len(view), "worstCaseChars": rendered,
            "worstCaseControls": len(worst["controls"])}


def loopback_no_proxy(scratch):
    """Every loopback LAYA caller owns a proxy-free opener and never calls urlopen directly."""
    import importlib
    import inspect
    import urllib.request
    names = ("grant_agent.laya_service", "grant_agent.laya_host", "grant_agent.laya_client.contracts",
             "grant_agent.laya_hooks")
    checked = {}
    for name in names:
        module = importlib.import_module(name)
        opener = getattr(module, "_LOOPBACK", None)
        _require(isinstance(opener, urllib.request.OpenerDirector), f"{name} has no _LOOPBACK opener")
        # build_opener(ProxyHandler({})) registers no proxy handler at all (an empty mapping defines no
        # <scheme>_open methods), which is the point: nothing in the chain consults the system proxy.
        _require(not any(isinstance(h, urllib.request.ProxyHandler) and h.proxies for h in opener.handlers),
                 f"{name} opener keeps system proxies")
        source = inspect.getsource(module)
        _require("build_opener(urllib.request.ProxyHandler({}))" in source, f"{name} opener is not built proxy-free")
        _require("urllib.request.urlopen(" not in source, f"{name} still calls urlopen directly")
        checked[name] = source.count("_LOOPBACK.open(")
    _require(all(count >= 1 for count in checked.values()), "a module never uses its loopback opener")
    return checked


def legacy_precedence(scratch):
    """An explicit legacy endpoint stays the provider; attach names it instead of raising."""
    from . import laya_service
    from .browser_laya import configured_provider

    class Stub:
        laya_provider = None

    saved = {key: os.environ.get(key) for key in ("NEYVIA_BROWSER_LAYA_URL", "NEYVIA_LAYA_URL")}
    try:
        os.environ["NEYVIA_BROWSER_LAYA_URL"] = "http://127.0.0.1:1/decide"
        legacy = Stub()
        legacy.laya_provider = configured_provider()
        _require(callable(legacy.laya_provider), "legacy provider not configured from the explicit endpoint")
        laya_service.attach_browser(legacy)
        _require(legacy.laya_provider is not None and getattr(legacy, "laya_client", None) is None,
                 "integrated client replaced the explicit provider")
        _require(legacy.laya_status == "legacy_env_provider" and "NEYVIA_BROWSER_LAYA_URL" in legacy.laya_reason,
                 "legacy precedence not reported")
        os.environ.pop("NEYVIA_BROWSER_LAYA_URL", None)
        _require(configured_provider() is None, "legacy provider appears without its endpoint")
        plain = Stub()
        os.environ["NEYVIA_LAYA_URL"] = "http://127.0.0.1:47881"  # the backend's own port is refused: configuration_needed
        laya_service.attach_browser(plain)
        _require(plain.laya_status == "configuration_needed" and plain.laya_provider is None,
                 "integrated attach did not report configuration_needed")
        return {"legacy": legacy.laya_status, "plain": plain.laya_status}
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def self_check(scratch):
    from . import browser_site_policy as policy
    from . import neyvia_agentview
    from .contract_gate import wants
    scratch = Path(scratch).resolve() / "site-policy"
    scratch.mkdir(parents=True, exist_ok=True)
    started = time.perf_counter()
    saved_env = {key: os.environ.pop(key) for key in ("NEYVIA_UI_BACKEND_URL", "NEYVIA_CHAT_ID", "NEYVIA_APP", "NEYVIA_BROWSER_LAYA_URL") if key in os.environ}
    saved_hooks = (policy.TRIAGE, policy.LEARN, policy.SPAWN, neyvia_agentview.browser_event)
    neyvia_agentview.browser_event = lambda *args, **kwargs: None  # the agent view mirror is not under test
    run = str(int(time.time() * 1000))
    cases = []
    try:
        for identity, contract, action in (
            ("modes", CONTRACTS[0], modes), ("index", CONTRACTS[1], index), ("user-words", CONTRACTS[2], user_words), ("identity-paths", CONTRACTS[2], identity_paths),
            ("laya-plan", CONTRACTS[3], laya_plan), ("one-question", CONTRACTS[4], one_question),
            ("answer-remembered", CONTRACTS[5], answer_remembered), ("owner-only", CONTRACTS[6], owner_only),
            ("release-admission", CONTRACTS[7], release_admission),
            ("laya-projection-budget", CONTRACTS[8], projection_budget), ("laya-loopback-no-proxy", CONTRACTS[9], loopback_no_proxy),
            ("laya-legacy-precedence", CONTRACTS[10], legacy_precedence),
        ):
            if not wants(contract):
                continue
            try:
                observed = action(scratch / run)
                cases.append({"id": identity, "contracts": [contract], "ok": True, "observed": observed})
            except Exception as error:  # noqa: BLE001 - every case reports its own failure
                cases.append({"id": identity, "contracts": [contract], "ok": False, "error": f"{type(error).__name__}: {error}"})
    finally:
        policy.TRIAGE, policy.LEARN, policy.SPAWN, neyvia_agentview.browser_event = saved_hooks
        os.environ.update(saved_env)
    report = {"ok": bool(cases) and all(case["ok"] for case in cases), "cases": cases,
              "contracts": [contract for case in cases if case["ok"] for contract in case["contracts"]],
              "durationMs": round((time.perf_counter() - started) * 1000, 2)}
    (scratch / "outcomes.json").write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8")
    return report
