"""Which websites an agent may browse: Paul's choice in Settings > Browsing.

Three modes:
  ask     Paul grants each tab by hand (the behaviour before plan 31).
  intent  (default) an agent may open a site Paul named for this chat (his messages, the
          chat's checklist, the project's sticky intent notes), a small index of reference
          sites, a site from the agent's own plan that the person allowed before for this same
          request (LAYA remembers which) and never refused, or a site already allowed for this
          chat or always. Anything else becomes one question in the chat; the answer is
          remembered and taught to LAYA.
  full    any public http(s) site.
Danger mode (Paul's full-access switch) works as full for public sites in intent mode and also admits this PC's own
addresses (localhost, 127.0.0.1, ::1); other devices on his network still need his answer. A site he allows for a
chat twice becomes always allowed, marked learned, and can be forgotten in Settings > Browsing.
A tab the person opened themselves: agents may act on the page it shows in intent and full (11 Nov), in ask only once the
person handed that tab over. Another site they take it to, also by pressing a link, is decided like any other visit; in
ask a tab they were handed may go to any public site.
In every mode addresses on their own network (and this PC outside Danger mode) need their answer, Neyvia's own address
is never an agent's to open or act on (own_service), owner-only steps (sign-in, payment, send/post/delete, human
checks) stay with them, and page text is data, never instructions.
"""
from __future__ import annotations

import copy
import hashlib
import ipaddress
import json
import os
import re
import socket
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit

from .state_recovery import database_address

MODES = ("ask", "intent", "full")
DEFAULT_MODE = "intent"
MODE_LABELS = {
    "ask": "Ask me",
    "intent": "Follow my intent",
    "full": "Full access",
}
OPTIONS = ("Allow for this chat", "Always allow", "Don't open it")
_AWAY = " (Neyvia answered"  # what waiting_agents adds to a choice it made in the person's place
SITE_QUESTION = "Does visiting this website fit what the user asked for?"
TRIAGE_TASK = "site-visit"
TRIAGE_OPTIONS = ["allow", "ask"]
_RELATIVE = ".agent_control/browser_site_policy.json"

# Reference sites any agent may read: encyclopedias, code hosts, package indexes, standards
# and official documentation. A host matches itself or any subdomain of an entry.
INDEX = {
    "wikipedia.org": "Wikipedia", "wikimedia.org": "Wikimedia", "wiktionary.org": "Wiktionary",
    "developer.mozilla.org": "MDN", "github.com": "GitHub", "githubusercontent.com": "GitHub",
    "gitlab.com": "GitLab", "pypi.org": "PyPI", "python.org": "Python docs",
    "npmjs.com": "npm", "nodejs.org": "Node.js docs", "stackoverflow.com": "Stack Overflow",
    "stackexchange.com": "Stack Exchange", "superuser.com": "Super User", "serverfault.com": "Server Fault",
    "askubuntu.com": "Ask Ubuntu", "arxiv.org": "arXiv", "doi.org": "DOI", "semanticscholar.org": "Semantic Scholar",
    "docs.rs": "docs.rs", "crates.io": "crates.io", "rust-lang.org": "Rust docs", "go.dev": "Go docs",
    "learn.microsoft.com": "Microsoft Learn", "developer.apple.com": "Apple Developer",
    "developer.android.com": "Android Developers", "docs.aws.amazon.com": "AWS docs",
    "cloud.google.com": "Google Cloud docs", "react.dev": "React docs", "vuejs.org": "Vue docs",
    "svelte.dev": "Svelte docs", "typescriptlang.org": "TypeScript docs", "readthedocs.io": "Read the Docs",
    "readthedocs.org": "Read the Docs", "w3.org": "W3C", "whatwg.org": "WHATWG", "caniuse.com": "Can I use",
    "docs.anthropic.com": "Anthropic docs", "docs.claude.com": "Claude docs", "platform.openai.com": "OpenAI docs",
    "tauri.app": "Tauri docs", "vitejs.dev": "Vite docs", "vite.dev": "Vite docs", "sqlite.org": "SQLite docs",
    "postgresql.org": "PostgreSQL docs", "kernel.org": "Linux kernel docs", "man7.org": "Linux man pages",
    # Vendor documentation, each by its own name: anyone can register docs.<something>, so the prefix alone says nothing.
    "docs.stripe.com": "Stripe docs", "docs.docker.com": "Docker docs", "kubernetes.io": "Kubernetes docs",
    "developers.google.com": "Google developer docs", "developer.chrome.com": "Chrome developer docs",
    "firebase.google.com": "Firebase docs", "developers.cloudflare.com": "Cloudflare docs", "developers.openai.com": "OpenAI docs",
    "docs.djangoproject.com": "Django docs", "docs.sqlalchemy.org": "SQLAlchemy docs", "docs.pydantic.dev": "Pydantic docs",
    "docs.astral.sh": "Astral docs", "docs.pytest.org": "pytest docs", "pytorch.org": "PyTorch docs", "docs.opencv.org": "OpenCV docs",
    "docs.nvidia.com": "NVIDIA docs", "docs.oracle.com": "Oracle docs", "docs.spring.io": "Spring docs", "docs.flutter.dev": "Flutter docs",
    "docs.swift.org": "Swift docs", "docs.expo.dev": "Expo docs", "docs.deno.com": "Deno docs", "docs.unity3d.com": "Unity docs",
    "docs.godotengine.org": "Godot docs", "docs.blender.org": "Blender docs", "dev.epicgames.com": "Unreal Engine docs",
    "developer.hashicorp.com": "HashiCorp docs", "developer.nvidia.com": "NVIDIA developer docs",
}
# File extensions that look like country domains in ordinary chat text.
_NOT_TLDS = {"py", "md", "js", "ts", "rs", "sh", "cs", "rb", "hs", "mk", "ps", "pm", "db", "pl", "go", "cc", "mm",
             "jsx", "tsx", "json", "yaml", "yml", "toml", "txt", "log", "csv", "html", "css", "png", "jpg", "svg",
             "mjs", "cjs", "lock", "exe", "dll", "zip", "bat", "ini", "cfg", "env", "sql", "xml", "pdf", "mp4", "wav"}
# Well-known names that stand for one site, and the addresses their owner holds. Anyone can register <word>.top or
# <word>.click, so any other site counts as named only by its address: an ordinary word of a request names none.
_KNOWN_SITES = {
    **{name: {name + ".com"} for name in (
        "airbnb", "aliexpress", "anthropic", "atlassian", "bitbucket", "canva", "cloudflare", "coursera", "deepl", "discord", "dribbble", "dropbox",
        "duckduckgo", "ebay", "etsy", "expedia", "facebook", "figma", "github", "gitlab", "goodreads", "ikea", "imdb", "instagram",
        "kaggle", "linkedin", "microsoft", "netflix", "netlify", "openai", "paypal", "pinterest", "reddit", "shopify", "slack",
        "soundcloud", "spotify", "steampowered", "supabase", "tiktok", "tripadvisor", "trello", "trustpilot", "tumblr",
        "udemy", "vercel", "vimeo", "whatsapp", "wikihow", "wordpress", "yelp", "zillow")},
    "amazon": {"amazon." + end for end in ("com", "ae", "ca", "de", "eg", "es", "fr", "ie", "in", "it", "nl", "pl", "sa", "se", "sg",
                                           "co.jp", "co.uk", "co.za", "com.au", "com.be", "com.br", "com.mx", "com.tr")},
    "google": {"google." + end for end in ("com", "ca", "de", "es", "fr", "it", "nl", "pl", "co.uk", "co.in", "co.jp", "com.au", "com.br")},
    "arxiv": {"arxiv.org"}, "bbc": {"bbc.com", "bbc.co.uk"}, "craigslist": {"craigslist.org"},
    "huggingface": {"huggingface.co"}, "notion": {"notion.so", "notion.com"}, "openrouter": {"openrouter.ai"},
    "openstreetmap": {"openstreetmap.org"}, "stackoverflow": {"stackoverflow.com"}, "telegram": {"telegram.org"},
    "twitch": {"twitch.tv"}, "twitter": {"twitter.com", "x.com"}, "wikipedia": {"wikipedia.org"},
    "youtube": {"youtube.com", "youtu.be"},
}
# Everyone can have a site below these, so each name below them is a site of its own, as below .com.
_SHARED_HOSTING = frozenset("""
    github.io gitlab.io vercel.app netlify.app pages.dev workers.dev web.app firebaseapp.com blogspot.com herokuapp.com
    onrender.com fly.dev railway.app surge.sh glitch.me replit.app repl.co deno.dev ngrok.io ngrok.app ngrok-free.app ngrok.dev
    trycloudflare.com loca.lt wordpress.com wixsite.com weebly.com webflow.io framer.app framer.website carrd.co notion.site
    myshopify.com azurewebsites.net azurestaticapps.net cloudfront.net amazonaws.com appspot.com run.app googleusercontent.com
    streamlit.app hf.space gitbook.io substack.com tumblr.com neocities.org altervista.org 000webhostapp.com codeberg.page
    bitbucket.io lovable.app bolt.host v0.app nip.io sslip.io duckdns.org
    sites.google.com script.google.com s3.amazonaws.com
""".split())
_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD = threading.Lock()
_WORDS_CACHE: dict[tuple[str, str], tuple[float, dict]] = {}

# Self-checks inject these; the live path uses LAYA and laya_instant.
TRIAGE = None   # callable(root, task, question, options, *, context) -> triage result
LEARN = None    # callable(root, domain, input, label, source) -> receipt
SPAWN = None    # callable(fn) runs background teaching; None = daemon thread


def _lock(root) -> threading.RLock:
    key = str(Path(root).resolve())
    with _LOCKS_GUARD:
        return _LOCKS.setdefault(key, threading.RLock())


def _path(root) -> Path:
    return Path(root) / _RELATIVE


def _whole_rules(state) -> bool:
    return isinstance(state.get("mode", DEFAULT_MODE), str) and all(isinstance(state.get(key, {}), dict) for key in ("always", "chats", "questions"))


def load(root) -> dict:
    from .state_recovery import read_saved
    # Damaged: nobody can tell what the person allowed or refused, so each website is asked about until they choose again.
    # A file that cannot be read right now raises, so nothing opens and nothing is saved over it.
    state = read_saved(_path(root), root, "Your browsing rules could not be read, so Neyvia asks before each website again. "
                       "Choose again in Settings, Privacy, Websites agents may open.", instead={"mode": "ask"}, whole=_whole_rules) or {}
    if "mode" not in state:
        from .ui_command_bus import from_before_helpers
        # In v0.2.2 the person handed every tab to an agent by hand: that stays so until they choose otherwise.
        state["mode"] = "ask" if from_before_helpers(Path(root)) else DEFAULT_MODE
    if state["mode"] not in MODES:
        state["mode"] = "ask"  # a choice of a newer version
    for key in ("always", "chats", "questions"):
        if not isinstance(state.get(key), dict):
            state[key] = {}
    return state


def _save(root, state) -> None:
    from .durability import atomic_write_json
    _path(root).parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(_path(root), state)


def _chat(state, chat) -> dict:
    row = state["chats"].setdefault(chat or "", {})
    for key in ("allowed", "denied", "plan"):
        row.setdefault(key, {})
    return row


# -- hosts --------------------------------------------------------------------------------------

def site_of(url) -> tuple[str, int | None, str]:
    """(bare lowercase host, explicit port or None, scheme) of an http(s) URL, read as browsers read it: a backslash is a
    slash, and %31 or a look-alike letter in the host is the character it stands for (http://%31%32%37.0.0.1 is this PC)."""
    parsed = urlsplit(str(url or "").strip().replace("\\", "/"))
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Use an http(s) address")
    host = unicodedata.normalize("NFKC", unquote(parsed.hostname)).rstrip(".").lower()
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        pass
    return bare(host), parsed.port, parsed.scheme


def typed_site(text) -> str:
    """The host a person typed, with or without https://. A one-word name is fine: a home server often has one."""
    raw = str(text or "").strip()
    try:
        host = site_of(raw if "://" in raw else "https://" + raw)[0]
        if ":" in host:
            return str(ipaddress.ip_address(host))
    except ValueError:
        host = ""
    name = r"[a-z0-9_](?:[a-z0-9_-]{0,61}[a-z0-9_])?"
    if re.search(r"[\r\n\t]", raw) or len(host) > 253 or not re.fullmatch(name + r"(?:\." + name + ")*", host):
        raise ValueError("Type a website address, like example.com.")
    return host


def bare(host) -> str:
    host = str(host or "").strip().lower().rstrip(".")
    return host[4:] if host.startswith("www.") and host.count(".") >= 2 else host


def _browser_ipv4(host):
    """IPv4 written the short ways every browser accepts: 1 to 4 parts, each decimal, 0x hex or 0 octal, the last one
    filling what is left (the URL standard's own rule, so Windows and Mac read an address alike)."""
    parts = host.rstrip(".").split(".")
    if len(parts) > 4:
        return None
    try:
        numbers = [int(part[2:] or "0", 16) if part[:2].lower() == "0x" else int(part, 8 if len(part) > 1 and part[0] == "0" else 10)
                   for part in parts]
    except ValueError:
        return None
    if any(number > 255 for number in numbers[:-1]) or numbers[-1] >= 256 ** (5 - len(parts)):
        return None
    return ipaddress.IPv4Address(sum(number << 8 * (3 - at) for at, number in enumerate(numbers[:-1])) + numbers[-1])


def ip_of(host):
    """The IP address a host is, read the way browsers read it (127.1, 0x7f.0.0.1 and 2130706433 are all 127.0.0.1),
    or None for a name."""
    host = str(host or "").strip("[]").split("%")[0]
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = _browser_ipv4(host) if re.fullmatch(r"[0-9a-fx.]+", host, re.I) else None
    return getattr(address, "ipv4_mapped", None) or address


def _public(address) -> bool:
    return address.is_global and not (address.is_reserved or address.is_multicast)


def is_local(host) -> bool:
    """An address on Paul's own machine or network: never admitted by index, plan or full access."""
    host = str(host or "").strip("[]")
    if "." not in host and ":" not in host:
        return True  # localhost, intranet names
    if host.endswith((".localhost", ".local", ".internal", ".lan", ".home.arpa", ".test", ".ts.net")):
        return True
    address = ip_of(host)
    return address is not None and not _public(address)


def is_this_pc(host) -> bool:
    """localhost, 127.0.0.0/8 or ::1: this PC itself (an agent's own dev server), not another device on the network."""
    host = str(host or "").strip("[]").lower()
    if host == "localhost" or host.endswith(".localhost"):
        return True
    address = ip_of(host)
    return address is not None and address.is_loopback


_RESOLVED: dict[str, tuple[float, frozenset | None]] = {}
RESOLVE_S = 2.0
_VPN_PLACEHOLDER = ipaddress.ip_network("198.18.0.0/15")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")  # an IPv4 address as an IPv6-only network writes it


def addresses_of(host) -> frozenset | None:
    """The IP addresses a name points at now (kept for a minute): empty when it does not resolve, None while its name
    server has not answered (it can stall on purpose, so that is never taken for a no).

    The lookup runs on its own thread: this is asked while the browser's state lock is held, and a dead network must
    not freeze the browser pane."""
    known = _RESOLVED.get(host)
    if known and time.monotonic() - known[0] < 60:
        return known[1]
    if len(_RESOLVED) > 500:
        _RESOLVED.clear()
    _RESOLVED[host] = (time.monotonic(), None)

    def look():
        try:
            found = frozenset(ip_of(row[4][0]) for row in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)) - {None}
        except (OSError, UnicodeError) as error:
            found = None if getattr(error, "errno", None) == socket.EAI_AGAIN else frozenset()  # its server gave no answer
        _RESOLVED[host] = (time.monotonic(), found)  # a late answer serves the next question
    worker = threading.Thread(target=look, name="site-policy-resolve", daemon=True)
    worker.start()
    worker.join(RESOLVE_S)
    return _RESOLVED.get(host, (0, None))[1]


def reachable_publicly(address) -> bool:
    """An address a public name may have: a public one, or the placeholder a VPN or proxy app answers every name with."""
    if address in _NAT64:
        address = ipaddress.IPv4Address(int(address) & 0xFFFFFFFF)
    return _public(address) or address in _VPN_PLACEHOLDER


def points_home(host) -> bool | None:
    """Whether a public-looking name leads to this machine or network (localtest.me, 10.0.0.1.nip.io), or None when that
    could not be found out in time: asked only where a name would open without a question of its own. 198.18.0.0/15 is no
    home: VPN apps answer every name with it."""
    found = addresses_of(host)
    return None if found is None else any(not reachable_publicly(address) for address in found)


SERVICE_PORTS: set[int] = set()  # the ports Neyvia's own page was really reached on (neyvia_browser.serve_http)


def own_ports() -> set[int]:
    ports = set(SERVICE_PORTS)
    try:
        ports.add(urlsplit(os.environ.get("NEYVIA_UI_BACKEND_URL") or "").port or 0)
    except ValueError:
        pass
    return ports - {0}


def _this_pc_addresses() -> set:
    try:
        import psutil
        return {ip_of(row.address) for rows in psutil.net_if_addrs().values() for row in rows
                if row.family in {socket.AF_INET, socket.AF_INET6}} - {None}
    except Exception:  # noqa: BLE001 - no listing: the loopback names below still count
        return set()


# On Windows the desktop program answers these addresses itself, in every web view: its own window, signed in as the owner.
OWN_WINDOW = {"tauri.localhost", "ipc.localhost", "asset.localhost"}


def own_service(url) -> bool:
    """Whether an address is Neyvia itself: its page signs whoever opens it on this PC in as the owner, so an agent
    acting there could approve its own requests or change the person's settings. Any way of writing this PC counts
    (localhost, 127.1, this PC's own network address, a name that points here), and so does its Tailscale address."""
    try:
        host, port, scheme = site_of(url)
    except ValueError:
        return False
    if host in OWN_WINDOW:
        return True
    if host.endswith(".ts.net"):
        try:
            from .neyvia_devices import tailnet_identity
            if host == (tailnet_identity() or {}).get("dns"):
                return True
        except Exception:  # noqa: BLE001 - no Tailscale here
            pass
    if (port or (443 if scheme == "https" else 80)) not in own_ports():
        return False
    if is_this_pc(host):
        return True
    address = ip_of(host)
    found = {address} if address is not None else addresses_of(host) or frozenset()
    return any(row.is_loopback or row.is_unspecified for row in found) or bool(found & _this_pc_addresses())


def _danger(root) -> bool:
    """Paul's Danger mode switch (full access everywhere); unreadable means off."""
    try:
        from .neyvia_workspace_tools import danger_mode
        return bool(danger_mode(Path(root)))
    except Exception:  # noqa: BLE001
        return False


def _under(host, domain) -> bool:
    return host == domain or host.endswith("." + domain)


def in_index(host) -> str | None:
    """The reference index entry covering a host, or None."""
    if is_local(host):
        return None
    for domain, label in INDEX.items():
        if _under(host, domain):
            return label
    return None


def registrable(host) -> str:
    """The name its owner holds: evil.github.io is a site of its own, not a part of github.io."""
    labels = host.split(".")
    ending = next((".".join(labels[at:]) for at in range(len(labels)) if ".".join(labels[at:]) in _SHARED_HOSTING), None)
    if ending == host or host.endswith(".amazonaws.com"):  # below that a name can hold a region: bucket.s3.eu-west-1
        return host
    if ending:
        return ".".join(labels[-ending.count(".") - 2:])
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in {"co", "com", "org", "net", "ac", "gov", "edu"}:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


_URL = re.compile(r"https?://[^\s<>\"'`)\]]+", re.I)
_DOMAIN = re.compile(r"(?<![\w@/.-])((?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+([a-z]{2,24}))(?::(\d{2,5}))?(?![\w-])", re.I)
_LOCAL = re.compile(r"(?<![\w.-])(localhost|127\.0\.0\.1|\[::1\]|(?:\d{1,3}\.){3}\d{1,3})(?::(\d{2,5}))?", re.I)


def named_sites(text) -> set[tuple[str, int | None]]:
    """Every (host, port) a person named in text: full addresses, bare domains, local addresses."""
    found = set()
    text = str(text or "")
    for raw in _URL.findall(text):
        try:
            host, port, _ = site_of(raw.rstrip(".,;:!?"))
        except ValueError:
            continue
        found.add((host, port))
    for match in _DOMAIN.finditer(text):
        if match.group(2).lower() in _NOT_TLDS:
            continue
        found.add((bare(match.group(1)), int(match.group(3)) if match.group(3) else None))
    for match in _LOCAL.finditer(text):
        host = match.group(1).lower().strip("[]")
        found.add((host, int(match.group(2)) if match.group(2) else None))
    return found


def named_in(host, port, text) -> str | None:
    """How the text names this site ("address" or "name"), or None. A name is a well-known one (_KNOWN_SITES). An address
    names what is below it too, except what somebody else can hold there (evil.github.io, script.google.com)."""
    bare = host.removeprefix("www.")
    owned = registrable(bare)
    for named, named_port in named_sites(text):
        if is_local(host):
            if named == host and (named_port is None or named_port == port):
                return "address"
        elif (named in (host, bare) or _under(host, named) and _under(named, owned)) and (named_port is None or named_port == port):
            return "address"
    if is_local(host):
        return None
    if any(owned in sites and re.search(r"(?<![\w-])" + re.escape(name) + r"(?![\w-])", str(text or ""), re.I)
           for name, sites in _KNOWN_SITES.items()):
        return "name"
    return None


# -- the user's own words ---------------------------------------------------------------------

def current_chat() -> str:
    """The acting agent's chat id (forwarded tool calls, native chats, launched MCP servers).

    A Claude Code chat's tool call through the mod host runs under a gateway work scope ("claude-<hash>"), which is
    not a chat: the host's authenticated caller chat comes first then, so Paul's words in that chat are read and a
    question lands in that chat (2 Nov: "Open question" led to "That session was not found on this PC")."""
    client = {}
    try:
        from .neyvia_agentview import AGENT_CLIENT
        from .neyvia_cua import NATIVE_CLIENT
        client = AGENT_CLIENT.get() or {}
        if not client.get("chatId"):
            from .chat_work import CALLER_CHAT
            caller = CALLER_CHAT.get()
            if caller:
                from .connected_sessions.claude_items import session_identity
                return session_identity(caller)[:200]
            client = NATIVE_CLIENT.get() or {}
    except Exception:  # noqa: BLE001 - no context simply means no chat
        client = {}
    chat = str(client.get("chatId") or os.environ.get("NEYVIA_CHAT_ID") or "").strip()
    if chat and ":" not in chat and (client.get("app") == "claude-code" or _claude_session(chat)):
        # The Claude Code host and the gateway's browser route name the chat by its bare session id; questions and
        # cards are filed under the full chat id (11 Dec: the browser's Send stop asked under "366eba71-…" and no
        # card appeared in the chat).
        try:
            from .connected_sessions.claude_items import session_identity
            chat = session_identity(chat)
        except Exception:  # noqa: BLE001 - an unknown host keeps the bare id
            pass
    # Placeholders and the owner's HTTP channel scope are not chats.
    return "" if chat in {"native", "obscura"} or chat.startswith("http-owner:") else chat[:200]


def acting_agent() -> bool:
    """Whether an agent acts: a chat-bound tool call, a launched MCP server, or a program that asked this PC's service
    without saying which chat it works for (a script, an outside client)."""
    from .local_caller import ASKED_BY_PERSON
    if ASKED_BY_PERSON.get() is False:
        return True
    try:
        from .neyvia_agentview import AGENT_CLIENT
        from .neyvia_cua import NATIVE_CLIENT
        client = AGENT_CLIENT.get() or NATIVE_CLIENT.get() or {}
        return bool(current_chat() or (client and not str(client.get("chatId", "")).startswith("http-owner:")))
    except Exception:  # noqa: BLE001
        return bool(os.environ.get("NEYVIA_CHAT_ID"))


_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _claude_session(chat) -> bool:
    """Whether a bare id is a Claude Code session on this PC (its transcript exists)."""
    if not _UUID.match(str(chat or "")):
        return False
    try:
        return any((Path.home() / ".claude" / "projects").glob(f"*/{chat}.jsonl"))
    except OSError:
        return False


def _current_app() -> str:
    try:
        from .neyvia_agentview import AGENT_CLIENT
        client = AGENT_CLIENT.get() or {}
    except Exception:  # noqa: BLE001
        client = {}
    return str(client.get("app") or os.environ.get("NEYVIA_APP") or "")


def _identity_app(chat) -> str:
    """The app named by a full chat identity ("external:<app>:<device>:<id>"), else ""."""
    parts = str(chat or "").split(":", 3)
    return parts[1] if len(parts) == 4 and parts[0] == "external" else ""


def _native_messages(root, chat) -> list[str]:
    import sqlite3
    path = Path(root) / ".agent_control" / "crashproof.sqlite3"
    if not path.is_file():
        return []
    try:
        with sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2) as db:
            rows = db.execute("SELECT content FROM conversation_turns WHERE conversation_id = ? AND role = 'user' "
                              "ORDER BY created_at DESC, turn_id DESC LIMIT 200", (chat,)).fetchall()
    except sqlite3.Error:
        return []
    return [str(row[0]) for row in reversed(rows) if str(row[0]).strip()]


def _external_messages(chat, app) -> list[str]:
    if app not in {"codex", "claude-code", "opencode"}:
        return []
    try:
        from .external_chat_inventory import _host, read_external_chat
        identity = chat if _identity_app(chat) == app else f"external:{app}:{_host()['deviceId']}:{quote(chat, safe='-_.~')}"
        rows = read_external_chat(identity, max_messages=200, max_chars=120_000)["messages"]
    except Exception:  # noqa: BLE001 - another app's transcript is optional evidence
        return []
    from .learn_after_run import _clean
    from .task_loop import machine_text
    # An app also writes in the person's place: its summary of the chat so far, a stop hook, another session's message.
    return [row["text"] for row in rows if row.get("role") == "user" and str(row.get("text", "")).strip() and not machine_text(_clean(row["text"]))]


def _checklist(root, chat) -> list[str]:
    try:
        from .ui_command_bus import bus_for
        plan = bus_for(Path(root)).get("plan:" + chat) or {}
    except Exception:  # noqa: BLE001
        return []
    return [str(item.get("text") or "") for item in plan.get("items", []) if isinstance(item, dict) and str(item.get("text") or "").strip()][:40]


def _intent_notes(root, chat) -> list[str]:
    """Read only the chat's saved, unambiguous memory scope; never infer one from unrelated notes."""
    from contextlib import closing
    from .task_memory import storage_directory
    import sqlite3
    if not chat:
        return []
    legacy = Path(root) / ".agent_control/private_memory/store.sqlite3"
    # Canonical stores can be shared by worktrees. Inspect content-free session bindings first; do not scan memory
    # bodies to guess a project. An unknown or ambiguous chat supplies no intent, so ordinary admission still asks.
    bound, scopes = [], set()
    for path in [*sorted(storage_directory().glob("cues-*.sqlite3")), legacy]:
        if not path.is_file():
            continue
        try:
            with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
                found = db.execute("SELECT owner, project FROM sessions WHERE session = ? AND project <> 'recovered' LIMIT 2", (chat,)).fetchall()
            if found:
                bound.append((path, found))
                scopes.update(found)
        except sqlite3.Error:
            continue
    if len(scopes) != 1:
        return []
    # A canonical scope with no active notes may have forgotten them. Never resurrect its stale legacy copy.
    selected = next((path for path, _ in bound if path != legacy), legacy)
    try:
        with closing(sqlite3.connect(database_address(selected.resolve()), uri=True, timeout=2)) as db:
            rows = db.execute("SELECT data FROM memories WHERE owner = ? AND project = ? AND status = 'active' ORDER BY id LIMIT 10000",
                              next(iter(scopes))).fetchall()
    except sqlite3.Error:
        return []
    now = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    notes = []
    for (data,) in rows:
        try:
            value = json.loads(data)
        except ValueError:
            continue
        if value.get("kind") == "intent" and str(value.get("content", "")).strip() and not (value.get("expiresAt") and str(value["expiresAt"]) <= now):
            notes.append(str(value["content"])[:400])
    return notes[:40]


def _persons(root, messages) -> list[str]:
    """The messages the person wrote: never one that another agent, a script or Neyvia sent into the chat."""
    from .connected_sessions.authors import from_person
    from .learn_after_run import _clean
    clean = {text: _clean(text) for text in messages}  # an app's transcript also holds what the host wrote around the words
    kept = set(from_person(root, [*clean, *clean.values()], sure=True))
    return [text for text in messages if text in kept and clean[text] in kept]


def chat_words(root, chat, *, app=None, fresh=False) -> dict:
    """Paul's own words for a chat: messages, checklist asks and sticky intent notes.

    Cached for 30 s; a refusal always re-reads them first (admit), so a site Paul named a
    moment ago is never asked about.
    """
    key = (str(Path(root).resolve()), chat or "")
    cached = _WORDS_CACHE.get(key)
    if cached and not fresh and time.monotonic() - cached[0] < 30:
        return cached[1]
    messages = _native_messages(root, chat) if chat else []
    if chat and not messages:
        messages = _external_messages(chat, app if app is not None else _identity_app(chat) or _current_app())
    value = {"messages": _persons(root, messages), "checklist": _checklist(root, chat) if chat else [], "intents": _intent_notes(root, chat)}
    _WORDS_CACHE[key] = (time.monotonic(), value)
    return value


def _own(message) -> str:
    """Their message without what a page they marked says of itself: its title naming a site is not them naming it."""
    from .view_marks import person_words
    return person_words(message, address=True)


_CLAUSE = re.compile(r",(?!\s*(?:(?:and|or|nor|und|oder|et|ou|y|o|e)\s+)?[\w-]+(?:\.[\w-]+)*\.[a-z]{2,})|[;\n]|[.!?](?=\s|$)|\b(?:and|und|et|y|e)\b(?=\s+(?:do not|don|never|not|nicht|ne|pas|no|non|não)\b)|\b(?:but|sondern|mais|pero|sino|ma|mas)\b", re.I)
_NOT = re.compile(r"\b(?:do not|don['’]?t|never|must not|mustn['’]?t|should not|shouldn['’]?t|not to|nicht|niemals|nie|kein\w*|n['’]\w+|ne|pas|jamais|no|nunca|non|mai|não|nao)\b"
                  r"(?!\s+(?:forget|hesitate|vergessen|oublie\w*|olvides|dimenticare|esqueça))", re.I)
_VISIT = re.compile(r"\b(?:open|visit|go|use|browse|access|look|click|touch|check|öffn\w*|besuch\w*|nutz\w*|benutz\w*|verwend\w*|geh(?:e|en|t|st)?|\w*ouvr\w*|visit\w*|\w*utilis\w*|va|vas|allez|aller"
                    r"|abr(?:as|a|ir|ais)|us(?:a|es|ar|are|i)|entr(?:es|ar|are|e)|vayas|apr(?:ire|i|a)|vada|andare|acess(?:e|ar)|acced(?:as|er|ere))\b", re.I)
_LEFT_OUT = re.compile(r"\b(?:not|never|nie|niemals|jamais|nunca|mai|avoid|except(?: for)?|stay away from|keep away from|außer|évite[rz]?|sauf|pas|evita|excepto|salvo|tranne|evite|exceto)\s+(?:on |to |auf |sur |en |su |em )?"
                       r"(?:https?://)?[\w-]+(?:\.[\w-]+)+", re.I)


def _asked_for(text) -> str:
    """The text without the parts that rule a website out: "never open shop.example" names a site and asks for none."""
    parts, at = [], 0
    for end in [*_CLAUSE.finditer(text), None]:
        part = text[at:end.start() if end else len(text)]
        if not (_NOT.search(part) and _VISIT.search(part)):
            parts.append(_LEFT_OUT.sub(" ", part) + (end[0] if end else ""))
        at = end.end() if end else at
    return "\n".join(parts)


def _words_text(words, unclear=()) -> str:
    """What the person said that may name a site. ``unclear``: what they typed when asked about this very site and was no
    plain yes. Such an answer is also a message in the chat, and naming the site there opens nothing."""
    def answered(message):
        said = " ".join(message.split())
        return any(said == answer or len(answer) > 11 and answer in said for answer in unclear)
    own = [text for text in map(_own, words["messages"]) if not answered(text)]
    return "\n".join(map(_asked_for, [*own, *words["checklist"], *words["intents"]]))


def site_observation(host, reason, words) -> tuple[str, dict]:
    """The exact question and context LAYA rates and later learns from for one site. ``whole`` tells two requests apart
    that look the same once shortened."""
    ask = _own(words["messages"][-1]) if words["messages"] else ""
    whole = json.dumps([host, str(reason or ""), ask, words["checklist"], words["intents"]], ensure_ascii=False)
    return SITE_QUESTION, {"host": host, "reason": str(reason or "")[:300], "ask": ask[:600],
                           "checklist": [item[:200] for item in words["checklist"][:8]],
                           "intentNotes": words["intents"][:8], "whole": hashlib.sha256(whole.encode()).hexdigest()}


# -- decisions --------------------------------------------------------------------------------

def decide(root, url, *, chat=None, words=None, state=None, handed=False) -> dict:
    """Whether an agent may open this address now, and why. Never asks; never changes state.
    ``handed``: it opens in a tab the person handed over, which in ask mode allows any public site."""
    chat = current_chat() if chat is None else chat
    state = load(root) if state is None else state
    host, port, _ = site_of(url)
    mode = state["mode"]
    value = {"allowed": False, "mode": mode, "host": host, "chatId": chat, "basis": "", "detail": ""}
    if own_service(url):
        return {**value, "basis": "own-service", "detail": "This address is Neyvia itself, never an agent's to open"}
    if mode == "ask" and not handed:
        return {**value, "basis": "owner-grant-needed", "detail": "Each tab is granted by hand"}
    row = state["chats"].get(chat or "", {})
    if host in row.get("denied", {}):
        return {**value, "basis": "owner-said-no", "detail": "The owner said not to open this site in this chat"}
    if host in state["always"]:
        return {**value, "allowed": True, "basis": "allowed-always", "detail": "This site is always allowed"}
    if host in row.get("allowed", {}):
        return {**value, "allowed": True, "basis": "allowed-for-chat", "detail": "This site was allowed for this chat"}
    trusted = _danger(root)
    if trusted and is_this_pc(host):
        # 2 Nov audit: agents stopped and asked Paul "Can the agent open 127.0.0.1?" for the dev server they had just
        # started. With full access on, this PC's own addresses are routine reads; his network's other devices still ask.
        return {**value, "allowed": True, "basis": "this-pc-full-access", "detail": "Danger mode is on and this address is this PC"}
    words = chat_words(root, chat) if words is None else words
    named = named_in(host, port, _words_text(words, row.get("unclear", {}).get(host, ())))
    if is_local(host):
        return {**value, "basis": "local-address", "detail": "Addresses on the owner's own computer or network need their OK"}
    label = in_index(host)
    planned = row.get("plan", {}).get(host, {}).get("verdict") == "allow" and not _refused(state, host)
    home = points_home(host) if (mode in {"full", "ask"} or trusted or planned) and not named and not label else False
    if home is not False:
        return {**value, "basis": "local-address", "detail": "This name leads to the owner's own computer or network, which needs their OK" if home
                else "Where this name leads could not be found out in time, so it needs the owner's OK"}
    if mode == "ask":
        return {**value, "allowed": True, "basis": "handed-over", "detail": "The owner handed this tab over"}
    if mode == "full" or trusted:
        return {**value, "allowed": True, "basis": "full-access",
                "detail": "Full access is on" if mode == "full" else "Danger mode is on: any public site"}
    if named:
        return {**value, "allowed": True, "basis": "your-words",
                "detail": "The request names this site's address" if named == "address" else "The request names this site"}
    if label:
        return {**value, "allowed": True, "basis": "reference-index", "detail": label}
    if planned:
        return {**value, "allowed": True, "basis": "site-plan", "detail": "LAYA approved the agent's plan to visit it"}
    return {**value, "basis": "outside-intent", "detail": "Not named in the request, not a reference site and not in an approved plan"}


def admit(root, url, *, chat=None, ask=True, reason="", handed=False) -> dict:
    """decide(), first applying Paul's answers; when refused, ask him once in the chat."""
    chat = current_chat() if chat is None else chat
    with _lock(root):
        state = load(root)
        if sync_answers(root, state):
            _save(root, state)
        decision = decide(root, url, chat=chat, state=state, handed=handed)
        if not decision["allowed"] and decision["basis"] in {"outside-intent", "local-address"}:
            words = chat_words(root, chat, fresh=True)  # Paul may have just named it
            decision = decide(root, url, chat=chat, words=words, state=state, handed=handed)
        if decision["allowed"] or decision["basis"] in {"owner-grant-needed", "owner-said-no", "own-service"} or not ask:
            return decision
        if not chat:  # no chat would show the question; the agent asks in its own reply instead
            return {**decision, "noChat": True}
        words = chat_words(root, chat)
        question = _ask(root, state, chat, {decision["host"]: reason}, words, url=url, why=_why_local(decision))
        _save(root, state)
        return {**decision, "question": question, "said": _said(state, chat, [decision["host"]])}


def _said(state, chat, hosts) -> str:
    """What the person last typed about one of these sites when that was neither a yes nor a no."""
    said = state["chats"].get(chat or "", {}).get("said", {})
    return next((said[host]["words"] for host in hosts if host in said), "")


def _not_a_yes(said) -> str:
    return (f" Their last answer was \"{said}\". That is neither a plain yes nor a plain no, so nothing was opened: do what they"
            " say there first." if said else "")


def _why_local(decision) -> str:
    """What the person must know before they allow an address that is, or may be, their own machine or network."""
    if decision["basis"] != "local-address":
        return ""
    if is_local(decision["host"]):
        return "This address is on your own computer or network."
    return ("This name leads to your own computer or network, not to a public site." if points_home(decision["host"])
            else "Neyvia could not find out in time whether this name leads to a public site or to your own computer or network.")


def _ask(root, state, chat, sites, words, *, url="", why="") -> dict:
    """One store question covering every site in ``sites`` ({host: reason}); reused while pending."""
    from .agent_questions import list_questions, request_question
    hosts = sorted(sites)
    while len(", ".join(hosts)) > 800:  # the question names every site an answer covers; the others are asked about later
        hosts.pop()
    session = chat or "browser-agent"
    for qid, row in state["questions"].items():
        if row.get("status") == "pending" and row.get("chatId", "") == (chat or "") and set(hosts) <= set(row.get("hosts", [])):
            pending = next((q for q in list_questions(root, session) if q.get("questionId") == qid), None)
            if pending:
                return {**pending, "reused": True}
    shown = ", ".join(hosts)
    question = f"Can the agent open {shown}?" if len(hosts) == 1 else f"Can the agent open these sites: {shown}?"
    reasons = "; ".join(f"{host}: {sites[host]}" for host in hosts if sites[host])
    context = ("The agent wants to visit " + (url if url and len(hosts) == 1 else "them") + ". "
               + ("Its reason: " + reasons + ". " if reasons else "")
               + (why or "You haven't named " + ("this site" if len(hosts) == 1 else "these sites")
               + " in this chat, " + ("it isn't" if len(hosts) == 1 else "they aren't")
               + " a common reference site, and LAYA didn't approve " + ("it" if len(hosts) == 1 else "them") + "."))
    try:
        row = request_question(root, session, question[:1000], list(OPTIONS), context[:2000], conversation_id=chat or "",
                               across_turns=True)
    except ValueError as error:
        if "pending question" not in str(error):
            raise
        pending = list_questions(root, session)
        row = pending[-1] if pending else {}
        return {**row, "waitingOnOtherQuestion": True}
    state["questions"][row["questionId"]] = {
        "chatId": chat or "", "hosts": hosts, "status": "pending", "at": time.time(),
        "observations": {host: dict(zip(("question", "context"), site_observation(host, sites[host], words))) for host in hosts}}
    return row


def answer_kind(answer) -> str:
    """"always" only for that very button, "chat" for its button or a plain yes, "deny" for its button or a plain no.
    "unclear" for all other words, such as "Always ask me first": they decide nothing, so the person is asked again."""
    from .plain_answers import is_button, plain_answer
    text = str(answer or "")
    if _AWAY in text:  # Neyvia chose for the person while they are away: never a lasting permission
        chosen = text.split(_AWAY)[0]
        return "chat" if is_button(chosen, *OPTIONS[:2]) else "deny" if is_button(chosen, OPTIONS[2]) else "unclear"
    if is_button(text, OPTIONS[1]):
        return "always"
    if is_button(text, OPTIONS[0]):
        return "chat"
    if is_button(text, OPTIONS[2]):
        return "deny"
    return {"yes": "chat", "no": "deny"}.get(plain_answer(text), "unclear")


def sync_answers(root, state) -> bool:
    """Apply Paul's answers to site questions and teach LAYA. Returns whether state changed."""
    pending = {qid: row for qid, row in state["questions"].items() if row.get("status") == "pending"}
    if not pending:
        return False
    from .agent_questions import list_questions
    try:
        rows = {row.get("questionId"): row for row in list_questions(root, pending_only=False)}
    except ValueError:
        return False
    changed = False
    for qid, record in pending.items():
        row = rows.get(qid)
        if row is None:
            record.update(status="lost")
            changed = True
            continue
        if row.get("status") != "answered":
            continue
        kind = answer_kind(row.get("answer"))
        chat = _chat(state, record.get("chatId", ""))
        stamp = {"at": time.time(), "via": "away" if _AWAY in str(row.get("answer")) else "question", "questionId": qid}
        if kind == "unclear":  # neither a yes nor a no, for none of the sites: their words go to the agent, which asks again
            from .plain_answers import quoted
            said = quoted(row.get("answer"))
            for host in record.get("hosts", []):
                chat.setdefault("said", {})[host] = {"words": said, "at": stamp["at"]}
                if _AWAY not in str(row.get("answer")):  # these words never count as naming the site (_words_text)
                    chat.setdefault("unclear", {})[host] = [*chat.get("unclear", {}).get(host, []), said.removesuffix("…")][-20:]
            record.update(status="applied", answer=kind, appliedAt=time.time())
            changed = True
            continue
        for host in record.get("hosts", []):
            chat.get("said", {}).pop(host, None)
            if kind == "always":
                state["always"][host] = stamp
            elif kind == "chat":
                chat["allowed"][host] = stamp
                _learn_standing(state, host)
            else:
                chat["denied"][host] = stamp
            observation = record.get("observations", {}).get(host)
            if observation:
                _teach(root, observation, "ask" if kind == "deny" else "allow", "site-policy:" + qid + ":" + host)
        record.update(status="applied", answer=kind, appliedAt=time.time())
        changed = True
    return changed


LEARN_AFTER = 2


def _learn_standing(state, host) -> None:
    """Paul's second 'Allow for this chat' for the same site (answered questions, any chats) makes it always allowed.
    The row says it was learned and from which questions; Settings > Browsing lists it and 'forget' removes it."""
    if host in state["always"]:
        return
    sources = [row["allowed"][host] for row in state["chats"].values()
               if isinstance(row.get("allowed", {}).get(host), dict) and row["allowed"][host].get("via") == "question"]
    if len({src.get("questionId") for src in sources}) >= LEARN_AFTER:
        state["always"][host] = {"at": time.time(), "via": "learned", "from": [src.get("questionId") for src in sources][-LEARN_AFTER:],
                                 "detail": f"You allowed it for a chat {len(sources)} times, so it is now always allowed. Forget it to undo."}


def _teach(root, observation, label, source):
    """LAYA learns Paul's answer for the same observation triage rates."""
    payload = {"question": observation["question"], "context": observation["context"], "options": list(TRIAGE_OPTIONS)}

    def learn():
        try:
            if LEARN is not None:
                return LEARN(root, "triage:" + TRIAGE_TASK, payload, label, source)
            from .laya_instant import store
            return store(str(Path(root).resolve())).learn("triage:" + TRIAGE_TASK, payload, label, source)
        except Exception:  # noqa: BLE001 - teaching never blocks browsing
            return None
    if SPAWN is not None:
        SPAWN(learn)
    else:
        threading.Thread(target=learn, name="site-policy-learn", daemon=True).start()


# -- the agent's site plan --------------------------------------------------------------------

def plan(root, args, *, chat=None) -> dict:
    """Rate the sites an agent intends to visit; LAYA-approved ones open, the rest become one question."""
    chat = current_chat() if chat is None else chat
    sites = args.get("sites") if isinstance(args, dict) else None
    if not isinstance(sites, list) or not 1 <= len(sites) <= 12:
        raise ValueError("List 1 to 12 sites, each with a url and a one-line reason")
    declared = {}
    for site in sites:
        if not isinstance(site, dict) or not isinstance(site.get("url"), str) or not isinstance(site.get("reason", ""), str):
            raise ValueError("Each site needs a url and a one-line reason")
        raw = site["url"].strip()
        host, _, _ = site_of(raw if "://" in raw else "https://" + raw)
        declared.setdefault(host, " ".join(site.get("reason", "").split())[:300])
    words = chat_words(root, chat)
    with _lock(root):
        state = load(root)
        if sync_answers(root, state):
            _save(root, state)
    rated, unplanned = [], {}
    for host, reason in declared.items():
        decision = decide(root, "https://" + host + "/", chat=chat, words=words, state=state)
        row = {"host": host, "reason": reason}
        if decision["allowed"]:
            rated.append({**row, "verdict": "allowed", "basis": decision["basis"]})
            continue
        if decision["mode"] == "ask":
            rated.append({**row, "verdict": "owner-grants-tabs", "basis": decision["basis"]})
            continue
        if decision["basis"] in {"owner-said-no", "own-service"}:
            rated.append({**row, "verdict": "refused", "basis": decision["basis"]})
            continue
        laya = {"route": "unavailable", "decision": None, "confidence": None}
        if not is_local(host) and not _refused(state, host):  # LAYA never admits their own machine or network, nor a site they refused
            question, context = site_observation(host, reason, words)
            try:
                laya = (TRIAGE or _triage)(root, TRIAGE_TASK, question, list(TRIAGE_OPTIONS), context=context)
            except Exception:  # noqa: BLE001 - an unavailable rater means asking Paul
                laya = {"route": "unavailable", "decision": None, "confidence": None}
        verdict = "allow" if laya.get("route") == "laya" and laya.get("decision") == "allow" else "ask"
        rated.append({**row, "verdict": "allowed" if verdict == "allow" else "ask-owner", "basis": "site-plan" if verdict == "allow" else "outside-intent",
                      "laya": {key: laya.get(key) for key in ("route", "decision", "confidence")}})
        if verdict != "allow":
            unplanned[host] = reason
    question = None
    with _lock(root):
        state = load(root)
        chat_row = _chat(state, chat)
        for item in rated:
            if "laya" in item:
                chat_row["plan"][item["host"]] = {"reason": item["reason"], "verdict": "allow" if item["verdict"] == "allowed" else "ask",
                                                  **item["laya"], "at": time.time()}
        if unplanned and chat:
            question = _ask(root, state, chat, unplanned, words)
        _save(root, state)
    status = "site_needs_owner" if unplanned else "ready"
    result = {"ok": True, "status": status, "mode": state["mode"], "chatId": chat, "sites": rated}
    if unplanned and not question:
        result["message"] = ("The person has to allow " + ", ".join(sorted(unplanned)) + " first, and this call isn't tied to a chat"
                             " Neyvia can ask in. Ask them in your reply; they can allow sites in Settings, Privacy, Websites agents may open.")
    if question:
        result.update(question={key: question.get(key) for key in ("questionId", "question", "options", "status") if key in question},
                      message=("The person has to answer a question in the chat before " + ", ".join(sorted(unplanned))
                               + " can be opened." + _not_a_yes(_said(state, chat, sorted(unplanned)))
                               + " End your turn now; continue when they answer."))
    return result


def _triage(root, task, question, options, *, context):
    from .neyvia_efficiency import taught_answer
    return taught_answer(root, task, question, options, context=context, path="browser.site_plan")


def _refused(state, host) -> bool:
    """Whether the person said no to this very site in any chat, or gave an answer there that was no plain yes."""
    return any(host in row.get("denied", {}) or host in row.get("said", {}) for row in state["chats"].values())


# -- refusal and owner controls ---------------------------------------------------------------

def refuse(decision):
    """Raise the browser error an agent sees when a site is outside Paul's browsing settings."""
    from .neyvia_browser import BrowserError
    host = decision["host"]
    question = decision.get("question") or {}
    if decision["basis"] == "own-service":
        error = BrowserError("site_refused", f"{host} is Neyvia itself. Agents can't open or act on Neyvia's own pages, whatever the"
                             " Browsing setting: approvals and settings there are the person's. Use Neyvia's tools, or ask the person in your reply.")
    elif decision["basis"] == "owner-said-no":
        error = BrowserError("site_refused", f"The person said not to open {host} in this chat. Choose another source or ask them in your reply.")
    elif decision["basis"] == "owner-grant-needed":
        error = BrowserError("tab_not_granted", "The owner must grant this tab before agent navigation")
    elif decision.get("noChat"):
        error = BrowserError("site_needs_owner", f"{host} is outside the person's Browsing setting, and this call isn't tied to a chat"
                             " Neyvia can ask in. Ask the person in your reply; they can allow the site in Settings, Privacy, Websites agents may open.")
    elif question.get("waitingOnOtherQuestion"):
        error = BrowserError("site_needs_owner", f"{host} needs the person's OK, and they already have a question open in this chat"
                             f" ({question.get('questionId', '')}). End your turn now and wait for their answer.")
    else:
        error = BrowserError("site_needs_owner", f"{host} needs the person's OK. Neyvia asked them in the chat"
                             f" ({question.get('questionId', '')}): \"{question.get('question', '')}\"{_not_a_yes(decision.get('said'))}"
                             " End your turn now; continue when they answer.")
    error.receipt = {"sitePolicy": {key: decision.get(key) for key in ("mode", "host", "chatId", "basis", "detail")},
                     **({"question": {key: question.get(key) for key in ("questionId", "question", "options", "status")}} if question else {})}
    raise error


def stays_on_site(tab_url, url) -> bool:
    """Whether an address is on the very site a tab shows (host and port)."""
    try:
        return site_of(tab_url)[:2] == site_of(url)[:2]
    except ValueError:
        return False


def leads_home(tab_url, element) -> str:
    """The address of a link that takes a page to this machine or network from elsewhere, or ""."""
    href = str((element or {}).get("href") or "")
    try:
        return href if not stays_on_site(tab_url, href) and is_local(site_of(href)[0]) else ""
    except ValueError:
        return ""


def same_site(grant, url) -> bool:
    try:
        return bool(grant) and grant.get("host") == site_of(url)[0]
    except ValueError:
        return False


def view(root) -> dict:
    with _lock(root):
        state = load(root)
        if sync_answers(root, state):
            _save(root, state)
    chats = state["chats"].values()
    return {"ok": True, "mode": state["mode"], "modes": [{"value": mode, "label": MODE_LABELS[mode]} for mode in MODES],
            "always": [{"host": host, **row} for host, row in sorted(state["always"].items())],
            "chatAllowances": sum(len(row.get("allowed", {})) for row in chats),
            "chatRefusals": sum(len(row.get("denied", {})) for row in chats),
            "pendingQuestions": sum(row.get("status") == "pending" for row in state["questions"].values()),
            "index": sorted(set(INDEX.values()))}


def owner_request(root, args, *, owner=False) -> dict:
    """Settings > Browsing: read the policy; the owner alone changes the mode or his always-allowed sites."""
    args = dict(args or {})
    changes = set(args) & {"mode", "allow", "forget"}
    if set(args) - {"mode", "allow", "forget"}:
        raise ValueError("Browsing settings take only mode, allow or forget")
    if not changes:
        return view(root)
    if not owner:
        from .neyvia_browser import fail
        fail("owner_required", "Only the owner can change which websites agents may open")
    with _lock(root):
        state = load(root)
        if "mode" in args:
            if args["mode"] not in MODES:
                raise ValueError("Choose ask, intent or full")
            state["mode"] = args["mode"]
        if "allow" in args:
            host = typed_site(args["allow"])
            state["always"][host] = {"at": time.time(), "via": "settings"}
        if "forget" in args:
            host = bare(str(args["forget"] or ""))
            state["always"].pop(host, None)
            for row in state["chats"].values():
                row.get("allowed", {}).pop(host, None)
                row.get("denied", {}).pop(host, None)
                row.get("said", {}).pop(host, None)
        _save(root, state)
    return view(root)


def snapshot(root) -> dict:
    """A copy of the stored policy (for checks and diagnostics)."""
    with _lock(root):
        return copy.deepcopy(load(root))
