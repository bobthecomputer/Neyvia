"""One honest list of every way Neyvia can reach a model, with a proven one-click connect.

Each connection is a harness CLI (Claude Code, Codex, OpenCode, Kimi, gptme), the API keys Neyvia
holds, or a local model server. The state comes from each tool's own status command
(``claude auth status``, ``codex login status`` ...), never from reading credential files.

States: ``connected`` (signed in), ``needs-signin``, ``not-installed``, ``broken`` (the tool or
server is there but does not answer, with the reason).

Connect: a signed-out tool runs its own login hidden and returns the provider's sign-in page
to the requesting browser (Neyvia never types or reads credentials). A signed-in tool can be *proven*: one real
prompt that must be answered using one real tool call (reading a file that holds a one-time word
only a tool call can return), run through the same connected-session broker chats use.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .harness_auth_inventory import _probe_row, _run, probe_timed_out, reset_probe_timeout
from . import connections_install
from . import opencode_go_key
from . import provider_keys
from . import connections_auth
from . import tool_discovery
from .model_catalog import sign_ins_seen

SCHEMA = "neyvia.connections/v1"
DEFINITIONS = [
    ("connections.inspect", "Read one live Connections card, install progress, sign-in and round-trip receipt. Never returns credentials.",
     {"id": {"type": "string"}, "force": {"type": "boolean"}}, ["id"]),
    ("connections.install", "Ask the person to install a harness, and install it hidden once they said Yes to this exact approval in Neyvia; consent=true without their Yes only shows the question again. wait (seconds, at most 900) returns once the install finished or failed.",
     {"id": {"type": "string"}, "approvalId": {"type": "string"}, "consent": {"type": "boolean"}, "fromClick": {"type": "boolean"}, "wait": {"type": "number", "minimum": 0, "maximum": 900}}, ["id", "fromClick"]),
    ("connections.connect", "Open the provider's own sign-in after an explicit person click; watch the Connections card for completion. wait (seconds, at most 300) returns once the card is signed in.",
     {"id": {"type": "string"}, "option": {"type": "string"}, "fromClick": {"type": "boolean"}, "wait": {"type": "number", "minimum": 0, "maximum": 300}}, ["id", "fromClick"]),
    ("connections.cancel", "Cancel this card's pending sign-in after the person's request. Stops the owned login process and watching; already-approved provider access is unchanged.",
     {"id": {"type": "string"}, "fromClick": {"type": "boolean"}}, ["id", "fromClick"]),
    ("connections.prove", "Run the real Test it round trip on a signed-in harness, after the person requests it. wait (seconds, at most 600) returns once the receipt is in.",
     {"id": {"type": "string"}, "fromClick": {"type": "boolean"}, "wait": {"type": "number", "minimum": 0, "maximum": 600}}, ["id", "fromClick"]),
]
WAIT_LIMITS = {"install": 900.0, "connect": 300.0, "prove": 600.0}
CACHE_SECONDS = 45.0
PROOF_SECONDS = 300.0
PROOF_MAX_AGE_SECONDS = 300.0
RECEIPT_KEY = "connections.proofs"

# id -> how to describe and drive it. ``harness`` is the harness_registry id the sign-in probe uses.
from .connections_catalog import SPECS
from .mcp_own_servers import DEFINITIONS as TOOL_SERVER_DEFINITIONS

DEFINITIONS += TOOL_SERVER_DEFINITIONS

# How each connection is signed out. Neyvia never deletes another program's sign-in files itself: it runs that
# program's own sign-out, or says plainly what it cannot do. Shown on the card only while it is signed in.
from .harness_connections import extend_specs, catalog_card
SPECS = extend_specs(SPECS)

SIGNOUT: dict[str, dict[str, Any]] = {
    "claude-code": {"kind": "hidden", "argv": ["auth", "logout"], "command": "claude auth logout", "label": "Sign out",
                    "explain": "Neyvia runs Claude Code's own sign-out (claude auth logout) on this PC. Claude Code here, also in your terminal, "
                               "then needs Sign in again. Your Claude account and your other devices stay as they are."},
    "codex": {"kind": "hidden", "argv": ["logout"], "command": "codex logout", "label": "Sign out",
              "explain": "Neyvia runs Codex's own sign-out (codex logout) on this PC. Codex here, also the Codex app and your terminal, "
                         "then needs Sign in again. Your ChatGPT account and your other devices stay as they are."},
    "kimi-code": {"kind": "hidden", "argv": ["logout"], "command": "kimi logout", "label": "Sign out",
                  "explain": "Neyvia runs Kimi's own sign-out (kimi logout) on this PC, then Kimi here needs Sign in again. "
                             "Your Kimi account stays as it is."},
    "opencode": {"kind": "terminal", "argv": ["auth", "logout"], "command": "opencode auth logout", "label": "Sign out",
                 "explain": "OpenCode keeps one sign-in per provider and asks which one to remove, so Neyvia opens OpenCode's own "
                            "sign-out (opencode auth logout) in a terminal window. Pick the provider there; this card updates by itself."},
    "github": {"kind": "hidden", "argv": ["auth", "logout", "--hostname", "github.com"], "command": "gh auth logout", "label": "Sign out",
               "explain": "Neyvia runs GitHub's own sign-out (gh auth logout) on this PC. After that, gh in your terminal "
                          "and Git here, where it uses gh, need Sign in again. A current gh also ends this sign-in at GitHub, so a copy "
                          "of it elsewhere stops working; an older gh only removes it here. Your GitHub account stays as it is."},
    "gptme": {"kind": "keys", "label": "Forget a key",
              "explain": "gptme has no sign-in of its own: it uses the API keys on the API keys card. Forget a key there and gptme stops using it."},
}
SIGNOUT_KINDS = frozenset({"hidden", "terminal", "keys", "forget", "none"})
KEY_PROVIDERS = (("openai", "OpenAI"), ("anthropic", "Anthropic"), ("openrouter", "OpenRouter"),
                 ("minimax", "MiniMax"), ("opencode-go", "OpenCode Go"), ("kimi-code", "Kimi"),
                 ("deepseek", "DeepSeek"),
                 ("gemini", "Gemini"),
                 ("xai", "Grok"),
                 ("mistral", "Mistral"),
                 ("groq", "Groq"),
                 ("zai", "Z.ai (GLM)"),
                 ("qwen", "Qwen"),
                 ("meta", "Meta (Muse)"),
                 ("mimo", "Xiaomi MiMo"),
                 ("together", "Together AI"),
                 ("fireworks", "Fireworks"),
                 ("cerebras", "Cerebras"))
# Servers Neyvia can tell are installed by their command; what answers is found by local_models.py.
LOCAL_SERVERS = (("omlx", "oMLX", "omlx"), ("ollama", "Ollama", "ollama"), ("lmstudio", "LM Studio", "lms"))
_LOCAL_START = {"omlx": ["omlx", "start"], "ollama": ["ollama", "serve"]}  # the ones connect() can start

_lock = threading.RLock()
_cache: dict[str, Any] = {"at": 0.0, "value": None, "running": False, "partial": {}}
# Cards measured on their own (after an install), by monotonic time: a full check that started earlier must not
# replace them with its older reading when it finishes.
_late: dict[str, tuple[float, dict[str, Any]]] = {}
_proving: dict[str, dict[str, Any]] = {}
_signing: set[str] = set()
_signing_out: set[str] = set()


def _github_variable(root: Path) -> str:
    """The variable GitHub's tool takes its access from instead of a sign-in, or "". Only its name, never its value."""
    env = connections_install.environment(root)
    return next((name for name in ("GH_TOKEN", "GITHUB_TOKEN") if str(env.get(name) or "").strip()), "")


def _github_accounts(command: str, root: Path) -> list[tuple[str, bool]]:
    """(account, whether it is the one in use) for every github.com account GitHub's tool keeps on this computer."""
    done = connections_install.run_hidden([command, "auth", "status", "--hostname", "github.com"], root, lambda _: None, timeout=60)
    found = re.findall(r"github\.com (?:account|as) (\S+) \([^\n]*(?:\n\s+- Active account: (true|false))?",
                       (done.stdout or "") + "\n" + (done.stderr or ""))
    return [(name, active != "false") for name, active in found]


def _signin_receipt(root: Path, ident: str) -> dict[str, Any]:
    from .ui_command_bus import bus_for
    receipt = bus_for(root).get("connections.signin:" + ident, {}) or {}
    if ident == "kimi-code" and receipt.get("ok"):
        # Legacy Kimi has no status command. Its own logout removes this file;
        # inspect presence only, so a past login cannot survive a later logout.
        share = Path(os.environ.get("KIMI_SHARE_DIR") or Path.home() / ".kimi")
        if not (share / "credentials" / "kimi-code.json").is_file():
            return {**receipt, "ok": False, "state": "signed-out"}
    return receipt


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _which(command: str, root: Path) -> str:
    from .runtimes.base import runtime_which
    try:
        return connections_install.command(command, root) or runtime_which(command, root) or shutil.which(command) or ""
    except Exception:  # noqa: BLE001 - a lookup problem is "not found"
        return shutil.which(command) or ""


def _terminal_argv(argv: list[str], title: str, hint: str = "") -> list[str]:
    """A Windows Terminal tab that runs the provider's own sign-in and stays open afterwards.

    ``hint``: one plain line shown before the sign-in starts (no ; since Windows Terminal splits commands on it)."""
    line = subprocess.list2cmdline(argv)
    return ["wt", "-w", "new", "--title", title, "cmd", "/k", (f"echo {hint} & " if hint else "") + line]


# ------------------------------------------------------------------------------------ OpenCode Go key
# Which key OpenCode uses for OpenCode Go and whether OpenCode Go still accepts it (see opencode_go_key). Kept in
# memory only, keyed by what it was measured on, so a renewed key is checked again at once.
GO_UPSTREAM = opencode_go_key.UPSTREAM
GO_RELAY_PORT = 0
GO_FRESH_SECONDS = {"ok": 900.0, "expired": 600.0, "refused": 600.0, "missing": 600.0, "unknown": 60.0}
GO_HINT = ("Make a new key at https://opencode.ai/console: API keys, then Create API key "
           "(Inference only, no expiry). Paste it below. Neyvia never sees it.")
_go_checks: dict[str, dict[str, Any]] = {}
_go_salt = secrets.token_bytes(16)
_go_force = threading.Event()


def _go_key_held(backend: Any, root: Path | None = None, listed: bool = False) -> str:
    """The OpenCode Go key Neyvia's own OpenCode runs pass on: Neyvia's saved key, else this service's environment (the
    chat route's order). ``listed``: OpenCode's own listing saw an environment key, which may then come from the runtime
    home's provider file that Neyvia's runtime environment adds. Used only inside this process; never shown or stored."""
    found = _go_saved_key(backend) or os.environ.get("OPENCODE_API_KEY") or os.environ.get("OPENCODE_GO_API_KEY") or ""
    if not found and listed and root is not None:
        from .runtimes.base import runtime_subprocess_env
        try:
            found = runtime_subprocess_env(root).get("OPENCODE_API_KEY") or ""
        except Exception:  # noqa: BLE001 - no runtime home: no key from it
            found = ""
    return found.strip()


def _go_saved_key(backend: Any) -> str:
    if backend is None:
        return ""
    try:
        with backend._provider_secrets_lock:
            return str(backend.provider_secrets.get("opencode-go") or "")
    except Exception:  # noqa: BLE001 - no PC service: Neyvia saved none here
        return ""


def _go_mark(key: str) -> str:
    import hashlib
    return hashlib.blake2b(key.encode(), key=_go_salt, digest_size=8).hexdigest() if key else ""


def _go_cached(name: str, mark: str, fresh: bool, measure: Any) -> dict[str, Any]:
    with _lock:
        known = _go_checks.get(name)
    if known and not fresh and known["mark"] == mark and time.monotonic() - known["t"] < GO_FRESH_SECONDS.get(known["verdict"], 60.0):
        return known
    result = {**measure(), "mark": mark, "t": time.monotonic(), "checkedAt": _now()}
    if result.get("verdict") not in opencode_go_key.VERDICTS:
        result["verdict"] = "unknown"
    with _lock:
        _go_checks[name] = result
    return result


def _go_held_check(backend: Any, fresh: bool = False, root: Path | None = None, listed: bool = False) -> dict[str, Any] | None:
    """The free check of the key Neyvia passes on, or None when it passes none."""
    key = _go_key_held(backend, root, listed)
    if not key:
        return None
    return _go_cached("held", _go_mark(key), fresh, lambda: opencode_go_key.check_key(key, upstream=GO_UPSTREAM))


def _go_check(go: dict[str, bool], command: str, root: Path, backend: Any, fresh: bool) -> dict[str, Any] | None:
    """The key OpenCode itself sends for OpenCode Go: the one it saved (it wins), else the one Neyvia passes on."""
    listed = bool(go.get("environment"))
    key = _go_key_held(backend, root, listed)
    if not go.get("stored") or _go_saved_key(backend):
        if not key:
            return None
        return {**_go_held_check(backend, fresh, root, listed), "source": "neyvia" if _go_saved_key(backend) else "environment"}

    def through_opencode() -> dict[str, Any]:
        folder = root / ".neyvia" / "connections" / "check-opencode-go-key"
        env = connections_install.environment(folder)
        env.pop("OPENCODE_GO_API_KEY", None)
        if key:
            env["OPENCODE_API_KEY"] = key
        else:
            env.pop("OPENCODE_API_KEY", None)

        def run(argv: list[str], cwd: Path, child: dict[str, str], timeout: float) -> Any:
            return connections_install.run_hidden(argv, cwd, lambda _: None, timeout=timeout, env=child)
        return opencode_go_key.check_through_opencode(command, folder, env, run, upstream=GO_UPSTREAM, port=GO_RELAY_PORT)
    return {**_go_cached("opencode", "stored:" + _go_mark(key), fresh, through_opencode), "source": "opencode"}


def _go_card(card: dict[str, Any], probe: dict[str, Any], command: str, root: Path, backend: Any) -> None:
    """OpenCode's card for OpenCode Go: detected, checked for real, renewed by pasting the key in Neyvia (or, when the
    expired key is the one OpenCode saved, in OpenCode's own sign-in: that key wins and only OpenCode replaces it)."""
    go = dict(probe.get("opencodeGo") or {"stored": False, "environment": False})
    others = [label for name, label in (("openai", "OpenAI"), ("openrouter", "OpenRouter"), ("minimax", "MiniMax"))
              if name in (probe.get("configuredRoutes") or [])]
    still = (" " + ", ".join(others) + (" is" if len(others) == 1 else " are") + " still set up in OpenCode.") if others else ""
    terminal = {"kind": "terminal", "label": "Renew in OpenCode", "command": subprocess.list2cmdline(["opencode", *opencode_go_key.LOGIN]),
                "argv": _terminal_argv([command, *opencode_go_key.LOGIN], "OpenCode Go key", GO_HINT),
                "note": "Opens OpenCode's own sign-in for OpenCode Go. Paste the new key there; this card checks it by itself."}
    card["signinTerminal"] = terminal  # what the key field offers instead: keep the key in OpenCode itself
    saved = bool(_go_saved_key(backend))
    present = go.get("stored") or go.get("environment") or saved
    card["opencodeGo"] = {"stored": bool(go.get("stored")), "environment": bool(go.get("environment") or saved)}
    if not present:
        if card["state"] == "needs-signin":
            card.update(why="Paste an OpenCode key to use OpenCode, or use your ChatGPT plan.",
                        fix={**key_paste("opencode-go"), "label": "Add OpenCode key"})
        return
    fresh = _go_force.is_set() or "opencode" in _signing
    check = _go_check(go, command, root, backend, fresh)
    if check is None:
        return
    where = "the key OpenCode saved" if check["source"] == "opencode" else "the key Neyvia saved" if check["source"] == "neyvia" else "the key in this PC's environment"
    card["opencodeGo"].update(verdict=check["verdict"], checkedAt=check["checkedAt"], source=check["source"])
    if check["verdict"] == "ok":
        card.update(state="connected", authenticatedLive=True, fix=None, authObservedAt=check["checkedAt"],
                    why=f"OpenCode Go accepted {where} (a free check, no tokens used).{still}")
        card["route"] = {**card.get("route", {}), "model": opencode_go_key.MODEL}
    elif check["verdict"] in {"expired", "refused", "missing"}:
        said = {"expired": "has expired", "refused": "was refused", "missing": "is missing"}[check["verdict"]]
        inside = check["source"] == "opencode"
        card.update(state="needs-signin", authenticatedLive=False,
                    fix={**terminal, "label": "Renew OpenCode Go key"} if inside else {**GO_PASTE, "label": "Renew OpenCode Go key"},
                    why=f"Your OpenCode Go key {said} ({where}, OpenCode Go said so). Renew it: make a new key and paste it "
                        + ("into OpenCode's own sign-in, which keeps the key OpenCode uses." if inside else "here.") + still)
    elif card["state"] in {"connected", "configured"}:
        card["why"] = f"OpenCode Go is set up but could not be checked just now. {check.get('message') or 'OpenCode Go did not answer.'}{still}"


def save_key(backend: Any, service: Any, args: dict[str, Any]) -> dict[str, Any]:
    """The person pasted a provider key: check it with that provider's free check, then keep it in Neyvia's own key
    store (Neyvia's runs pass it on before any environment key). The key is never returned or shown."""
    if args.get("fromClick") is not True:
        raise ValueError("Saving a key is for the person to do: paste it on the API keys card")
    provider = str(args.get("provider") or "")
    spec = KEY_SPECS.get(provider)
    if not spec or not spec.get("paste"):
        raise ValueError("Choose one of the provider keys listed in the keys panel; that one signs in through its own app")
    label = spec["label"]
    key = str(args.get("secret") or "").strip()
    if len(key) < 16 or any(ch.isspace() for ch in key):
        raise ValueError(f"Paste the whole {label} key: it is one piece of text with no spaces")
    if not hasattr(backend, "_publish_provider_secret_updates"):
        raise RuntimeError("Keys are kept by this PC's Neyvia service; save it from Connections there")
    check = _key_check(provider, key)
    if check["verdict"] != "ok":
        why = {"expired": f"{label} says this key has expired. Make a new one and paste that.",
               "refused": f"{label} refused this key. Copy the whole key again and paste it."}.get(
            check["verdict"], " ".join(filter(None, (f"{label} could not be asked about this key, so it was not saved.",
                                                     check.get("message") or "Try again in a moment."))))
        return {"ok": True, "provider": provider, "saved": False, "verdict": check["verdict"], "why": why}
    # The store id: MiniMax keeps mainland keys apart (they are sent to the mainland endpoint). An older key Neyvia
    # saved under another id for the same use (OpenAI's Codex alias) is replaced too, so it can't shadow the new one.
    target = spec["store"][1] if provider == "minimax" and check.get("endpoint") == 1 else spec["store"][0]
    held = _saved_keys(backend)
    aliases = {name for name in spec.get("aliases", ()) if name in held}
    backend._publish_provider_secret_updates({target: key, **{name: key for name in aliases}})
    with _lock:
        _go_checks.clear()
        # The check just made is the check of the key now held: the card reads it instead of asking the provider again.
        _go_checks["held" if provider == "opencode-go" else "held:" + provider] = {**check, "mark": _go_mark(key), "t": time.monotonic(), "checkedAt": _now()}
        _cache["at"] = 0.0
    if provider == "opencode-go":
        _go_force.set()  # the OpenCode card also rechecks the key OpenCode itself sends
        from .connected_sessions.broker import loaded_broker
        broker = loaded_broker(Path(service.bus.root))
        adapter = broker.registry.loaded("opencode") if broker else None
        if adapter is not None:
            adapter._options_cache = None  # its models were listed without this key
    saved = _saved_keys(backend)
    card = _key_card(provider, backend, Path(service.bus.root))
    _publish_card(service, card)
    _publish_card(service, _keys_card(_key_presence(backend), saved, {provider: card.get("check") or {}}))
    after = _after_saving(provider, Path(service.bus.root))
    return {"ok": True, "provider": provider, "saved": target in saved, "verdict": "ok",
            "why": f"Saved. {label} accepted the key; {after}"}


def key_refused_in_a_chat(backend: Any, provider: str) -> None:
    """A company just refused this key in a chat, so the card's older "Working" is out of date. Ask the company with its free
    check, in the background, and show its answer. A check that cannot be made changes nothing on the card."""
    ident = {"openai-codex": "openai"}.get(provider, provider)
    if ident not in KEY_SPECS:
        return

    def look() -> None:
        from types import SimpleNamespace
        from .ui_command_bus import bus_for, state_root
        try:
            service = SimpleNamespace(bus=bus_for(state_root(backend.root)))
            card = _key_card(ident, backend, Path(service.bus.root), fresh=True)
            if (card.get("check") or {}).get("verdict") in {"ok", "expired", "refused"}:
                _publish_card(service, card)
        except Exception:  # noqa: BLE001 - the chat already told the person; the card is read again with Check again
            import logging
            logging.getLogger(__name__).warning("The %s key could not be checked again after a chat was refused", ident, exc_info=True)

    threading.Thread(target=look, name="refused-key-check", daemon=True).start()


# ------------------------------------------------------------------------------------ every provider key
# One card per provider key Neyvia knows, with OpenCode Go's treatment: where the key comes from (names only), the free
# check of the key Neyvia passes on (provider_keys), and the field in the keys panel that replaces it. ``store``: the ids
# in Neyvia's own key store, in the order Neyvia passes them on; ``env``: environment names; ``openclaw``/``hermes``:
# provider names in those apps' stores (presence only); ``route``: the name in OpenCode's names-only auth list.
KEY_SPECS: dict[str, dict[str, Any]] = {
    "openai": {"label": "OpenAI", "mark": "openai", "paste": True, "store": ("openai", "openai-codex"), "aliases": ("openai-codex",),
               "env": ("OPENAI_API_KEY",), "openclaw": ("openai",), "route": "openai",
               "about": "Pay-as-you-go OpenAI key for Codex, gptme and Neyvia's own runs. To use your ChatGPT plan, connect ChatGPT (Codex) instead."},
    "anthropic": {"label": "Anthropic", "mark": "claude", "paste": True, "store": ("anthropic",), "env": ("ANTHROPIC_API_KEY",),
                  "openclaw": ("anthropic",),
                  "about": "Pay-as-you-go Claude API key. To use your Claude plan, connect Claude (Claude Code) instead."},
    "openrouter": {"label": "OpenRouter", "mark": "openrouter", "paste": True, "store": ("openrouter",), "env": ("OPENROUTER_API_KEY",),
                   "openclaw": ("openrouter",), "route": "openrouter",
                   "about": "One key for many models, through OpenRouter."},
    "minimax": {"label": "MiniMax", "mark": "minimax", "paste": True, "store": ("minimax", "minimax-cn"), "env": ("MINIMAX_API_KEY",),
                "openclaw": ("minimax",), "route": "minimax", "signin": True,
                "about": "MiniMax models with an API key, or with a MiniMax sign-in kept by OpenClaw or Hermes."},
    "opencode-go": {"label": "OpenCode Go", "mark": "opencode", "paste": True, "store": ("opencode-go",), "env": ("OPENCODE_API_KEY", "OPENCODE_GO_API_KEY"),
                    "openclaw": ("opencode-go", "opencodego"),
                    "about": "The OpenCode Go plan: the models Neyvia's OpenCode chats use by default."},
    "kimi-code": {"label": "Kimi", "mark": "kimi", "paste": True, "store": ("kimi-code",), "env": ("KIMI_API_KEY",),
                  "about": "Kimi Code or Moonshot key for Kimi models."},
    "deepseek": {"label": "DeepSeek", "mark": "deepseek", "paste": True, "store": ("deepseek",), "env": ("DEEPSEEK_API_KEY",), "route": "deepseek",
               "about": "DeepSeek models with a DeepSeek platform key."},
    "gemini": {"label": "Gemini", "mark": "gemini", "paste": True, "store": ("gemini",), "env": ("GEMINI_API_KEY", "GOOGLE_GENERATIVE_AI_API_KEY", "GOOGLE_API_KEY"), "route": "google",
               "about": "Google's Gemini models with a Google AI Studio key."},
    "xai": {"label": "Grok", "mark": "grok", "paste": True, "store": ("xai",), "env": ("XAI_API_KEY",), "route": "xai",
               "about": "xAI's Grok models with an xAI key."},
    "mistral": {"label": "Mistral", "mark": "mistral", "paste": True, "store": ("mistral",), "env": ("MISTRAL_API_KEY",), "route": "mistral",
               "about": "Mistral and Codestral models with a Mistral key."},
    "groq": {"label": "Groq", "mark": "groq", "paste": True, "store": ("groq",), "env": ("GROQ_API_KEY",), "route": "groq",
               "about": "Fast open models served by Groq."},
    "zai": {"label": "Z.ai (GLM)", "mark": "glm", "paste": True, "store": ("zai",), "env": ("ZAI_API_KEY", "ZHIPU_API_KEY"), "route": "zai",
               "about": "GLM models with a Z.ai key (pay-as-you-go or the GLM Coding Plan)."},
    "qwen": {"label": "Qwen", "mark": "qwen", "paste": True, "store": ("qwen",), "env": ("DASHSCOPE_API_KEY",), "route": "alibaba",
               "about": "Alibaba's Qwen models with a Model Studio (DashScope) key."},
    "meta": {"label": "Meta (Muse)", "mark": "meta", "paste": True, "store": ("meta",), "env": ("META_API_KEY",),
               "about": "Meta's Muse Spark models with a Meta developer key."},
    "mimo": {"label": "Xiaomi MiMo", "mark": "mimo", "paste": True, "store": ("mimo",), "env": ("MIMO_API_KEY", "XIAOMI_API_KEY"),
               "about": "Xiaomi's MiMo models with a MiMo platform key."},
    "together": {"label": "Together AI", "mark": "together", "paste": True, "store": ("together",), "env": ("TOGETHER_API_KEY",), "route": "togetherai",
               "about": "Open models (Llama, Qwen, DeepSeek and more) served by Together AI."},
    "fireworks": {"label": "Fireworks", "mark": "fireworks", "paste": True, "store": ("fireworks",), "env": ("FIREWORKS_API_KEY",), "route": "fireworks-ai",
               "about": "Open models served by Fireworks AI."},
    "cerebras": {"label": "Cerebras", "mark": "cerebras", "paste": True, "store": ("cerebras",), "env": ("CEREBRAS_API_KEY",), "route": "cerebras",
               "about": "Very fast open models served by Cerebras."},
}
# Which keys Neyvia's own chats run on, and for every other key the agent programs that read it when Neyvia starts them.
# OpenCode takes the ones with a ``route`` in missions; its chats use the providers OpenCode itself is signed in to.
OWN_CHAT_KEYS = ("openai", "gemini", "opencode-go")
KEY_AGENTS: dict[str, tuple[str, ...]] = {
    "anthropic": ("gptme", "hermes", "pi"), "openrouter": ("gptme", "hermes", "pi"), "minimax": ("hermes", "pi"),
    "kimi-code": ("kimi-code", "hermes"), "deepseek": ("gptme", "hermes", "pi"), "xai": ("grok-build", "gptme", "hermes", "pi"),
    "mistral": ("pi",), "groq": ("gptme", "pi"), "zai": ("hermes", "pi"), "qwen": ("hermes",), "mimo": ("hermes",), "cerebras": ("pi",),
}
_OWN_CHATS_NEED = "Neyvia's own chats need an OpenAI, Gemini or OpenCode Go key, or a model on this computer."


def _key_users(provider: str) -> list[tuple[str, str]]:
    """(connection id, words) for the agent programs a key serves. Empty for the keys of Neyvia's own chats."""
    if provider in OWN_CHAT_KEYS:
        return []
    names = {spec["id"]: spec["label"] for spec in SPECS}
    through = [("opencode", "OpenCode in missions")] if KEY_SPECS[provider].get("route") or provider == "anthropic" else []
    return through + [(name, names[name]) for name in KEY_AGENTS.get(provider, ()) if name in names]


def _joined(words: list[str], last: str) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + f" {last} " + words[-1]


def _key_use(provider: str) -> str:
    """What a key is for, in plain words, on its card: nobody buys credit for a key that their chats cannot use."""
    if provider in OWN_CHAT_KEYS:
        return ""
    users = [words for _, words in _key_users(provider)]
    return (f" Used by {_joined(users, 'and')}. " if users else " For agent programs that read it themselves. ") + _OWN_CHATS_NEED


def _after_saving(provider: str, root: Path) -> str:
    """What the key just saved does from now on, and what is still missing before anything uses it."""
    if provider == "opencode-go":
        return "Neyvia's own chats, its OpenCode chats and missions use it from the next run."
    if provider in OWN_CHAT_KEYS:
        return "Neyvia's own chats can use it from the next message."
    users, commands = _key_users(provider), {spec["id"]: spec["command"] for spec in SPECS}
    here = [words for name, words in users if _which(commands[name], root)]
    if here:
        return f"{_joined(here, 'and')} can use it from the next run. {_OWN_CHATS_NEED}"
    if users:
        return f"Nothing on this computer uses it yet: connect {_joined([words for _, words in users], 'or')} in Connections. {_OWN_CHATS_NEED}"
    return "It is passed on to the agent programs Neyvia starts, for those that read it. " + _OWN_CHATS_NEED


for _provider, _spec in KEY_SPECS.items():
    _spec["about"] += _key_use(_provider)
# Claude through Hermes (subscription plugin, extra-credit sign-in) is a Hermes option, not a key: it lives in the
# Hermes row of Runtimes in detail.
KEY_CARD_IDS = tuple("key-" + provider for provider in KEY_SPECS)
KEY_SOURCES = {"neyvia": "Saved in Neyvia", "environment": "This PC's environment", "runtime": "Neyvia's runtime environment file",
               "opencode": "OpenCode's own store", "openclaw": "OpenClaw's store", "hermes": "Hermes' store",
               "minimax-signin": "MiniMax sign-in", "kimi-signin": "Kimi Code's own sign-in"}
_KEY_WHERE = {"neyvia": "the key Neyvia saved", "environment": "the key in this PC's environment",
              "runtime": "the key in Neyvia's runtime environment file"}


def key_paste(provider: str) -> dict[str, Any]:
    """The fix that opens ``provider``'s key field in the keys panel (the screen focuses it)."""
    label = KEY_SPECS[provider]["label"]
    return {"kind": "keys", "provider": provider, "command": "",
            "note": f"Opens the {label} key field here. Neyvia checks the key with {label} before it saves it."}


GO_PASTE = key_paste("opencode-go")


def _key_check(provider: str, key: str) -> dict[str, Any]:
    if provider == "opencode-go":
        return {**opencode_go_key.check_key(key, upstream=GO_UPSTREAM), "endpoint": 0}
    return provider_keys.check_key(provider, key)


def _runtime_env(root: Path | None) -> dict[str, str]:
    """The environment Neyvia's runtimes get (this service's plus the runtime home's provider files). Used only inside
    this process to find which key a run would get; never shown or stored."""
    if root is None:
        return {}
    from .runtimes.base import runtime_subprocess_env
    try:
        return runtime_subprocess_env(root)
    except Exception:  # noqa: BLE001 - no runtime home: no key from it
        return {}


def _key_held(provider: str, backend: Any, runtime: dict[str, str]) -> tuple[str, str]:
    """(key, where) for the key Neyvia's runs pass on: Neyvia's saved key, this service's environment, then the runtime
    home's provider file (the chat route's order). ``where`` is a KEY_SOURCES id."""
    spec = KEY_SPECS[provider]
    if backend is not None:
        try:
            with backend._provider_secrets_lock:
                for name in spec.get("store", ()):
                    value = str(backend.provider_secrets.get(name) or "").strip()
                    if value:
                        return value, "neyvia"
        except Exception:  # noqa: BLE001 - no PC service: Neyvia saved none here
            pass
    for source, env in (("environment", os.environ), ("runtime", runtime)):
        for name in spec.get("env", ()):
            value = str(env.get(name) or "").strip()
            if value:
                return value, source
    return "", ""


def key_refused(provider: str, backend: Any) -> bool:
    """Did ``provider`` itself refuse the key a run would get now? The last check says so; nobody is asked here."""
    with _lock:
        known = _go_checks.get("held:" + provider) or {}
    if known.get("verdict") not in {"expired", "refused"}:
        return False
    return known.get("mark") == _go_mark(_key_held(provider, backend, _runtime_env(Path(backend.root)))[0])


def gemini_key(service: Any) -> str:
    """The AI Studio key Neyvia's runs pass on (Neyvia's store, then the environment), for gemini_google's second door."""
    root = Path(service.bus.root)
    return _key_held("gemini", getattr(service, "backend", None), _runtime_env(root))[0]


def _key_sources(provider: str, backend: Any, runtime: dict[str, str], root: Path | None, opencode: dict[str, Any] | None) -> list[str]:
    """Every place a key (or sign-in) for ``provider`` was found, as KEY_SOURCES ids. Presence only: the other apps'
    stores are asked "is this provider there", never for a value."""
    spec = KEY_SPECS[provider]
    found: list[str] = []
    saved = _saved_keys(backend)
    if any(name in saved for name in spec.get("store", ())):
        found.append("neyvia")
    if any(os.environ.get(name) for name in spec.get("env", ())):
        found.append("environment")
    elif any(runtime.get(name) for name in spec.get("env", ())):
        found.append("runtime")
    routes = set(((opencode or {}).get("route") or {}).get("providers") or [])
    if provider == "opencode-go":
        if ((opencode or {}).get("opencodeGo") or {}).get("stored"):
            found.append("opencode")
    elif spec.get("route") in routes:
        found.append("opencode")
    try:
        from .web_backend import _openclaw_auth_store_has_provider, _scoped_hermes_auth_store_candidates
        home = Path(os.environ.get("HOME") or str(Path.home())).expanduser()
        openclaw = Path(os.environ.get("OPENCLAW_STATE_DIR", str(home / ".openclaw"))).expanduser() / "agents" / "main" / "agent" / "auth-profiles.json"
        if any(_openclaw_auth_store_has_provider(openclaw, name) for name in spec.get("openclaw", ())):
            found.append("openclaw")
        hermes = _scoped_hermes_auth_store_candidates(home)
        if provider == "minimax" and ((home / ".minimax" / "oauth_creds.json").exists()
                                      or _openclaw_auth_store_has_provider(openclaw, "minimax-portal")
                                      or any(_openclaw_auth_store_has_provider(path, name) for path in hermes
                                             for name in ("minimax-oauth", "minimax-portal"))):
            found.append("minimax-signin")
        if provider == "opencode-go" and any(_openclaw_auth_store_has_provider(path, name) for path in hermes for name in ("opencode-go", "opencodego")):
            found.append("hermes")
    except Exception:  # noqa: BLE001 - an unreadable store is "not found there"
        pass
    if provider == "kimi-code" and root is not None and _signin_receipt(root, "kimi-code").get("ok"):
        found.append("kimi-signin")
    return found


def _key_card(provider: str, backend: Any, root: Path | None, runtime: dict[str, str] | None = None,
              opencode: dict[str, Any] | None = None, fresh: bool | None = None) -> dict[str, Any]:
    """One provider key as its own connection: found where, checked with the provider, and replaced from the panel.
    ``fresh``: ask the provider again even when a recent check of this key is known (None: when Check again asked)."""
    spec = KEY_SPECS[provider]
    label = spec["label"]
    card: dict[str, Any] = {"id": "key-" + provider, "kind": "key", "provider": provider, "mark": spec["mark"], "label": label,
                            "about": spec["about"], "provable": False, "version": "", "docs": None, "fix": None,
                            "paste": bool(spec.get("paste")), "state": "not-installed", "why": ""}
    card["keyPage"], card["keyHint"] = provider_keys.KEY_PAGES[provider]
    runtime = _runtime_env(root) if runtime is None else runtime
    sources = _key_sources(provider, backend, runtime, root, opencode)
    key, where = _key_held(provider, backend, runtime)
    if provider == "gemini" and root is not None:
        # Sign in with Google is the card's other official door (gemini_google.py); either one connects Gemini.
        from .gemini_google import card_overlay
        signed = card_overlay(root, dict(card), key)
        if signed.get("google", {}).get("via") == "google":
            card.update(signed)
            card["sources"] = [{"id": name, "label": KEY_SOURCES[name], "used": False} for name in sources]
            return card
        card["google"] = signed.get("google")
    if where and where not in sources:
        sources.insert(0, where)
    card["sources"] = [{"id": name, "label": KEY_SOURCES[name], "used": name == where} for name in sources]
    elsewhere = [KEY_SOURCES[name] for name in sources if name != where]
    also = (" Also found: " + ", ".join(elsewhere) + ".") if elsewhere and where else ""
    if not key:
        if sources:
            places = [KEY_SOURCES[name] for name in sources]
            where_found = places[0] if len(places) == 1 else ", ".join(places[:-1]) + " and " + places[-1]
            card.update(state="configured", fix={**key_paste(provider), "label": f"Add {label} key"},
                        why=f"Your {label} key is saved in {where_found}. Neyvia never reads keys kept by "
                            f"other apps, so to use {label} {"in Neyvia's own chats" if provider in OWN_CHAT_KEYS else "with the agents Neyvia starts"} too, paste the key here.")
        else:
            card.update(why=f"No {label} key on this PC.", fix={**key_paste(provider), "label": f"Add {label} key"})
        return card
    mark = _go_mark(key)
    check = _go_cached("held" if provider == "opencode-go" else "held:" + provider, mark, _go_force.is_set() if fresh is None else fresh,
                       lambda: _key_check(provider, key))
    region = " on its mainland endpoint" if provider == "minimax" and check.get("endpoint") == 1 else ""
    card["check"] = {"verdict": check["verdict"], "checkedAt": check["checkedAt"], "source": where}
    words = _KEY_WHERE[where]
    if check["verdict"] == "ok":
        card.update(state="connected", authObservedAt=check["checkedAt"],
                    why=f"{label} accepted {words}{region} (a free check, no tokens used).{also}")
    elif check["verdict"] in {"expired", "refused"}:
        said = "has expired" if check["verdict"] == "expired" else "was refused"
        card.update(state="needs-signin", fix={**key_paste(provider), "label": f"Replace {label} key"},
                    why=f"Your {label} key {said} ({words}, {label} said so). Make a new key and paste it here: Neyvia's runs "
                        f"use it from the next one.{also}")
    else:
        card.update(state="configured", why=f"Found {words}, but {label} did not answer the check just now."
                                              + (" " + check["message"] if check.get("message") else "") + also)
    return card


def _seen_after(card: dict[str, Any], started: Any) -> bool:
    """Did a check prove the sign-in after this attempt began? Then a failed attempt is history, not the card's state
    (24 Nov: Paul's Google sign-in finished in the agent, yet the old 'no sign-in page' failure kept the card red)."""
    def when(value: Any) -> datetime | None:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
        return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
    seen = when(card.get("authObservedAt") or (card.get("antigravity") or {}).get("checkedAt") or "")
    begun = when(started or "")
    return bool(seen and begun and seen > begun)


# --------------------------------------------------------------------------------- one connection

def _harness_card(spec: dict[str, Any], root: Path, keys: dict[str, bool], backend: Any = None) -> dict[str, Any]:
    if spec["id"] == "antigravity":
        # Gemini on the Google subscription (antigravity_acp.py): the risk is accepted, installed and signed in from this
        # card; an ACP server is never started just to read a version.
        from .antigravity_acp import card_overlay
        return card_overlay(root, {"id": spec["id"], "kind": "harness", "label": spec["label"], "about": spec["about"],
                                   "docs": spec.get("docs"), "mark": "gemini", "provable": False, "installed": False,
                                   "version": "", "state": "not-installed", "why": "", "fix": None})
    if spec.get("catalogOnly"):
        return catalog_card(spec, root, backend)
    command = _which(spec["command"], root)
    card: dict[str, Any] = {"id": spec["id"], "kind": "harness", "label": spec["label"], "about": spec["about"], "docs": spec.get("docs"),
                            "provable": bool(spec.get("app") or spec.get("nativeProof")), "installed": bool(command), "version": "", "state": "not-installed", "why": "", "fix": None}
    if not command:
        if not connections_install.installable(spec["id"]):
            card.update(why=f"{spec['label']} is not on this PC, and Neyvia cannot install it for you. Install it from its official page, then check again.",
                        fix={"kind": "link", "label": "Get " + spec["label"], "url": spec.get("docs")})
            return card
        why = ("GitHub's own tool is not on this PC yet. Press Install: Neyvia downloads it from GitHub, then starts the sign-in."
               if spec["id"] == "github" else f"{spec['label']} is not on this PC.")
        if connections_install.node_is_missing(spec["id"], root):
            why += " Installing it needs Node.js, which Neyvia cannot install on this computer: get it from nodejs.org first, then press Install."
        card.update(why=why, fix={"kind": "install", "label": "Install", "command": spec["install"]})
        return card
    if spec["id"] == "codex":
        from .connected_sessions.broker import loaded_broker
        broker = loaded_broker(root)
        adapter = broker.registry.loaded("codex") if broker else None
        issue = adapter.startup_issue() if callable(getattr(adapter, "startup_issue", None)) else ""
        if issue:
            card.update(state="broken", why=issue, fix={"kind": "recheck", "label": "Check again", "command": ""})
            return card
    # The version and the sign-in are asked at the same time: starting a CLI can take half a minute on a busy PC.
    version_box: dict[str, Any] = {}
    asker = threading.Thread(target=lambda: version_box.update(result=_run(command, ["--version"], root, 90.0)), daemon=True)
    asker.start()
    row = {"harnessId": spec["harness"], "installed": True, "command": command,
           "providerConfigured": keys.get("kimi-code") if spec["id"] == "kimi-code" else None}
    reset_probe_timeout()
    probe = _probe_row(row, root)
    timed_out = probe_timed_out()
    asker.join(95)
    code, version = version_box.get("result", (124, ""))
    # gh prints its release page after its version; one line is enough on the card.
    card["version"] = version.splitlines()[0].split(" https://")[0][:60] if version and code == 0 else ""
    if spec["id"] == "kimi-code" and "no longer maintained" in version.lower():
        card.update(state="broken", why="This Kimi package only shows a migration notice. Retry to install the working legacy CLI.",
                    fix={"kind": "install", "label": "Retry", "command": spec["install"]})
        return card
    if code not in (0, 124):
        why = (version or f"{spec['label']} did not start.")[:200]
        if connections_install.installable(spec["id"]):
            card.update(state="broken", why=why, fix={"kind": "install", "label": "Reinstall", "command": spec["install"]})
        else:
            card.update(state="broken", why=why + " Neyvia cannot reinstall this one: repair it the way you installed it, then check again.",
                        fix={"kind": "recheck", "label": "Check again", "command": ""})
        return card
    if timed_out:  # a slow answer on a busy PC says nothing about the sign-in
        card.update(state="broken", why=f"{spec['label']} was too slow to answer. This PC is busy: check again in a moment.", slow=True,
                    fix={"kind": "recheck", "label": "Check again", "command": ""})
        return card
    auth = probe.get("authState")
    if spec["id"] == "kimi-code" and _signin_receipt(root, spec["id"]).get("ok"):
        auth = "configured-unverified"
        probe["evidence"] = "Kimi's own login completed. Test it to confirm access."
    if spec["id"] == "gptme":
        have = [label for key, label in KEY_PROVIDERS if key in {"openai", "anthropic", "openrouter"} and keys.get(key)]
        auth = "configured-unverified" if have else "provider-setup-required"
        probe["evidence"] = ("Uses your " + ", ".join(have) + " key.") if have else "gptme needs an API key."
    if spec["id"] == "opencode" and auth == "configured-unverified":
        # OpenCode's names-only provider list, said as the providers people know.
        names = {value.get("route"): value["label"] for value in KEY_SPECS.values() if value.get("route")} | {"opencode-go": "OpenCode Go", "opencode": "OpenCode Zen"}
        first = ("opencode-go", "opencode", "openai", "anthropic", "google")  # OpenCode's own plans, then the big labs
        routes = sorted(probe.get("configuredRoutes", []), key=lambda name: (first.index(name) if name in first else len(first), name))
        listed = [names.get(name, name) for name in routes]
        if listed:
            probe["evidence"] = "Set up with " + (listed[0] if len(listed) == 1 else ", ".join(listed[:-1]) + " and " + listed[-1]) + "."
    if spec["id"] == "claude-code" and backend is not None and probe.get("cliAuthKind"):
        from .connected_sessions.claude_login import remember_cli_answer
        remember_cli_answer(Path(backend.root).resolve(), probe["cliAuthKind"], "connections")
    if spec["id"] == "github":
        card["fromVariable"] = _github_variable(root)
    card.update(authObservedAt=_now(), accountIdentity=probe.get("accountIdentity"),
                route={"command": command, "harness": spec["harness"], "providers": probe.get("configuredRoutes", []),
                       "model": spec.get("proofModel") or "harness default"})
    key_provider = connections_auth.descriptor(spec["id"]).get("key")
    if key_provider and keys.get(key_provider):
        auth = "configured-unverified"
        probe["evidence"] = "A provider key is set up. Use a real chat to confirm replies work."
    if auth in {"authenticated-live", "configured-unverified"}:
        observed = auth == "authenticated-live" and probe.get("authenticatedLive") is True
        card.update(state="connected" if observed else "configured", why=probe.get("evidence") or "Configured; access not observed.",
                    authenticatedLive=observed)
    elif auth in {"account-action-required", "provider-setup-required", "route-setup-required"}:
        card["state"] = "needs-signin"
        card["why"] = {"claude-code": "Not signed in to Claude.", "codex": "Not signed in to ChatGPT.", "opencode": "No provider connected yet.",
                       "kimi-code": "Not signed in to Kimi.", "gptme": "No API key to use yet."}.get(spec["id"], "Not signed in.")
        card["fix"] = connections_auth.offer(spec["id"], spec["label"]) or {"kind": "keys", "label": "Connect a provider", "command": ""}
        if spec["id"] == "github" and card.get("fromVariable"):
            # gh keeps no sign-in of its own while this is set, so a sign-in started here could only fail.
            card["why"] = (f"This computer has a {card['fromVariable']} variable. GitHub's tool uses it instead of a sign-in and could not "
                           f"sign in with it. Remove or replace {card['fromVariable']}, then restart Neyvia.")
    elif auth == "unverified" and not connections_auth.offer(spec["id"], spec["label"]):
        # Nothing can say whether this agent is signed in, and no key saved here would change that: a chat or Test it can.
        from .harness_connections import PROVIDER_SETUP
        card.update(state="configured", authenticatedLive=False,
                    why=" ".join(part for part in ("Installed.", PROVIDER_SETUP.get(spec["id"], ""),
                                                   "Neyvia cannot see that sign-in.") if part))
    else:
        card.update(state="needs-signin", why="Connect an account or provider before using this agent.",
                    fix=connections_auth.offer(spec["id"], spec["label"]) or {"kind": "keys", "label": "Connect a provider", "command": ""})
    if spec["id"] == "opencode" and card["state"] != "broken":
        _go_card(card, probe, command, root, backend)
        # The key goes in on this row; saving it is the same checked step as on the OpenCode Go key row.
        page, hint = provider_keys.KEY_PAGES["opencode-go"]
        card["keyField"] = {"provider": "opencode-go", "label": "OpenCode", "keyPage": page, "keyHint": hint,
                            "state": "connected" if (card.get("opencodeGo") or {}).get("verdict") == "ok" else "not-installed"}
        # Go is key-only. Never open its interactive key prompt in a terminal.
        if (card.get("fix") or {}).get("kind") == "terminal":
            card["fix"] = {**key_paste("opencode-go"), "label": "Replace OpenCode Go key"}
            card["why"] = "OpenCode's saved Go key needs replacing. Paste a new key here; Neyvia uses that key for its OpenCode runs."
        card.pop("signinTerminal", None)
    return card


def _keys_card(keys: dict[str, bool], saved: set[str] | None = None, checks: dict[str, dict[str, Any]] | None = None) -> dict[str, Any]:
    """``saved``: the providers whose key Neyvia itself keeps (its own store); a present key outside it came from this
    PC's environment or another app's sign-in, which Neyvia can't remove. ``checks``: provider -> the free check of the
    key Neyvia passes on (the key cards' ``check``), so an expired one is named here even when OpenCode uses a renewed key."""
    known = saved is not None
    saved = set(saved or ())
    have = [label for key, label in KEY_PROVIDERS if keys.get(key)]
    rows = [{"id": key, "label": label, "saved": key in saved} for key, label in KEY_PROVIDERS if keys.get(key)]
    card = {"id": "api-keys", "kind": "keys", "label": "API keys", "about": "Pay-as-you-go keys Neyvia can use directly.",
            "provable": False, "version": "", "docs": None, "have": have, "keys": rows}
    if have:
        def named(labels: list[str]) -> str:
            return ", ".join(labels) + (" key" if len(labels) == 1 else " keys")
        ours, elsewhere = [row["label"] for row in rows if row["saved"]], [row["label"] for row in rows if not row["saved"]]
        why = (named(have) + " saved." if not known or not elsewhere else
               named(elsewhere) + " found in this PC's environment or another app." if not ours else
               named(ours) + " saved by Neyvia; " + named(elsewhere) + " found in this PC's environment or another app.")
        fix = {"kind": "keys", "label": "Add or change keys", "command": ""}
        checks = checks or {}
        for row in rows:
            if checks.get(row["id"]):
                row["check"] = {"verdict": checks[row["id"]]["verdict"], "checkedAt": checks[row["id"]].get("checkedAt")}
        dead = [row for row in rows if (row.get("check") or {}).get("verdict") in {"expired", "refused"}]
        if dead:
            first = dead[0]
            said = "has expired" if first["check"]["verdict"] == "expired" else "was refused"
            where = "the one Neyvia saved" if checks[first["id"]].get("source") == "neyvia" else "the one in this PC's environment"
            runs = "OpenCode runs" if first["id"] == "opencode-go" else "runs"
            others = [row["label"] for row in dead[1:]]
            why = (f"The {first['label']} key Neyvia passes on ({where}) {said}: {first['label']} said so. Paste the new key here and "
                   f"Neyvia's {runs} use it from the next one, even while the old one is still in the environment. "
                   + (f"Also not accepted: {', '.join(others)}. " if others else "") + why)
            fix = {**key_paste(first["id"]), "label": f"Replace {first['label']} key"}
        card.update(state="configured", why=why, fix=fix)
        card["signout"] = ({"kind": "forget", "label": "Forget a key",
                            "explain": "Neyvia deletes the key it saved on this PC. The key itself keeps working at the provider until you revoke it on their site."}
                           if any(row["saved"] for row in rows) else
                           {"kind": "none", "explain": "Neyvia saved none of these keys: they come from this PC's environment or another app's sign-in, so remove them there."})
    else:
        card.update(state="needs-signin", why="No keys saved yet.", fix={"kind": "keys", "label": "Add an API key", "command": ""})
    return card


# Where models for each kind of server come from.
_MODEL_PAGES = {"ollama": "https://ollama.com/library", "lmstudio": "https://lmstudio.ai/models",
                "llamacpp": "https://huggingface.co/models?library=gguf"}


def _model_page(server: dict[str, Any]) -> str:
    """The page behind "Get a model". oMLX has its own on the server itself, which the private Mac app cannot open."""
    from . import neyvia_metal
    if server["id"] == "omlx" and server["kind"] == "openai":
        return "https://github.com/jundot/omlx" if neyvia_metal.enabled() else server["base"].removesuffix("/v1") + "/admin"
    return _MODEL_PAGES.get(server["kind"], "https://huggingface.co/mlx-community" if server["id"] == "mlx" else "https://huggingface.co/models")


def _run_elsewhere(away: dict[str, str]) -> str:
    """For the card: the listed models that do not run here, and where messages to them go."""
    one = len(away) == 1
    return (f"{'1 listed model does' if one else f'{len(away)} listed models do'} not run on this computer: messages to "
            f"{'it' if one else 'them'} go to {' and '.join(sorted(set(away.values())))}. "
            f"{'It has' if one else 'They have'} a heading of {'its' if one else 'their'} own in the model menu.")


def _local_card(root: Path, **look: float) -> dict[str, Any]:
    """Every model server answering on this computer, or named in config/neyvia_local_models.json (local_models.py):
    which models each holds, which are in memory, and a plain warning when one's window cannot hold Neyvia's start.
    ``look``: a shorter ``timeout`` for whoever asks again and again."""
    from . import local_models
    card = {"id": "local-models", "kind": "local", "label": "Local models",
            "about": "Models running on this computer: free, private, and no account.",
            "provable": False, "version": "", "docs": None, "state": "not-installed", "why": "No local model server found.",
            "fix": None, "servers": [], "local": []}
    answering = local_models.card_servers(root, **look)
    card["local"] = answering
    known = set()
    for ident, label, command in LOCAL_SERVERS:
        known.add(label)
        live = next((row for row in answering if row["label"] == label), None)
        card["servers"].append({"id": ident, "label": label, "installed": bool(live) or bool(_which(command, root)),
                                "running": bool(live), "models": len(live["models"]) if live else 0})
    card["servers"] += [{"id": row["kind"], "label": row["label"], "installed": True, "running": True,
                         "models": len(row["models"])} for row in answering if row["label"] not in known]
    running = [row for row in answering if row["models"]]
    away = {model: to for row in answering for model, to in row["elsewhere"].items()}
    installed = [row for row in card["servers"] if row["installed"]]
    if running:
        total = sum(len(row["models"]) for row in running)
        card.update(state="connected", why=f"{', '.join(row['label'] for row in running)} answered with {total} "
                    f"model{'s' if total != 1 else ''}. Pick one under On this computer in the model menu.",
                    signout={"kind": "none", "explain": "Local models need no sign-in. To stop using them, quit the server."})
        small = next((row for row in running if row["tooSmall"]), None)
        if small:
            card["warning"] = small["fix"]
        if away:
            card["why"] += f" {_run_elsewhere(away)}"
    elif away:
        card.update(state="connected", about="Models that a server on this computer offers.", why=f"{answering[0]['label']} answered, but holds no model on this computer yet. {_run_elsewhere(away)}",
                    fix={"kind": "link", "label": "Get a model", "command": "", "url": _model_page(answering[0])},
                    signout={"kind": "none", "explain": "Neyvia needs no sign-in for these. To stop using them, quit the server."})
    elif answering:
        first = answering[0]
        card.update(state="needs-signin", why=f"{first['label']} is running but has no model yet.",
                    fix={"kind": "link", "label": "Get a model", "command": "", "url": _model_page(first)})
    elif installed:
        # connect() starts oMLX and Ollama itself, hidden, on every system. LM Studio has to be opened by the person.
        first = next((row for row in installed if row["id"] in _LOCAL_START), installed[0])
        start = _LOCAL_START.get(first["id"])
        card.update(state="broken", why=f"{first['label']} is installed but not running. "
                    + ("Press Start, or open it yourself." if start else "Open it, start its server, then look again."),
                    fix={"kind": "terminal", "label": f"Start {first['label']}", "command": subprocess.list2cmdline(start),
                         "argv": _terminal_argv(start, first["label"])} if start else None)
    else:
        mac = sys.platform == "darwin"
        card["why"] += (" oMLX is a free app that runs AI models on this Mac." if mac else
                        " Ollama is a free app that runs AI models on this computer.")
        card["fix"] = ({"kind": "link", "label": "Get oMLX", "command": "", "url": "https://github.com/jundot/omlx"} if mac else
                       {"kind": "link", "label": "Get Ollama", "command": "", "url": "https://ollama.com/download"})
    if notes := local_models.key_notes(root):
        card["warning"] = " ".join(filter(None, (card.get("warning"), *notes)))
    _show_local_metal(card)
    return card


def _metal_info(worker: Any) -> dict[str, Any]:
    """Only sample the worker. /props leaves a sleeping model asleep."""
    metal = worker.info()
    # The backend holds the file lock until close(), even if the child has exited.
    process = worker.process
    metal["canUnload"] = process is not None and not worker.loading
    if metal["canUnload"] and process.poll() is not None and metal["available"]:
        metal.update(state="error", loaded=False,
                     issue="Q6 stopped. Release its files or load the model again.")
    return metal


def _show_local_metal(card: dict[str, Any]) -> None:
    """Overlay this service's live Q6 state on a new or saved Local models row."""
    from . import neyvia_metal
    if not neyvia_metal.enabled():
        return
    previous = card.pop("metal", None) or {}
    if previous.get("issue") and previous["issue"] == card.get("warning"):
        card.pop("warning", None)
    metal = _metal_info(neyvia_metal.worker)
    if not metal["available"] and not metal["canUnload"] and not neyvia_metal.present():
        return  # Q6 was never put on this Mac: nothing to restore, and the other servers' own words stand
    card["metal"] = metal
    card["kind"] = "local"
    running = any(row.get("models") for row in card.get("local", []))
    if metal["available"]:
        card.update(state="connected" if metal["loaded"] or running else "configured",
                    why=metal["name"] + " · 64K context · Apple Metal", about="", fix=None,
                    signout={"kind": "none", "explain": "This Mac runs Q6 locally. Unload the model to release memory."})
    elif not running and (previous or card.get("state") in {"unchecked", "checking"}):
        card.update(state="broken", why=metal["issue"], fix=None, signout=None)
    if metal["issue"]:
        card["warning"] = metal["issue"]


STATES = frozenset({"unchecked", "checking", "installing", "connected", "configured", "needs-signin", "not-installed", "broken"})
_SECRET_WORDS = ("secret", "password", "apikey", "api_key", "accesstoken", "access_token", "refreshtoken")
_EMAIL = re.compile(r"(?:(?<![\w.+-])|(?<=\w)(?=\+))[\w.+-]+@[\w-]+(?:\.[\w-]+)+")


def _names_left_out(card: dict[str, Any]) -> dict[str, Any]:
    """The card without the names other people chose: an account, a folder, a connector. "1password",
    secretary@example.com or C:\\Users\\Secretary is not a credential, and it must not blank the card."""
    named = {"proof", "accountIdentity"}
    if str(card.get("id")).startswith("connector:"):
        named |= {"id", "label", "about"}
    told = {key: value for key, value in card.items() if key not in named}
    if isinstance(told.get("route"), dict):
        told["route"] = {key: value for key, value in told["route"].items() if key != "command"}
    return told


def _chosen_names(card: dict[str, Any]) -> list[str]:
    """Names a card also repeats inside its sentences: the home folder, OpenCode's providers and local models.
    A name that is nothing but a secret word stays in the text: leaving it out would hide "password: abc" too."""
    names = [str(Path.home()), Path.home().as_posix(), *((card.get("route") or {}).get("providers") or [])]
    for row in card.get("local") or []:
        names += [row.get("label"), row.get("base"), *(row.get("models") or [])]
    return sorted({str(name) for name in names if name and str(name).lower() not in _SECRET_WORDS}, key=len, reverse=True)


def reply_preview(text):
    """Chat content must not smuggle credential-looking text into a status card."""
    text = str(text or "")[:300]
    return "A real reply is saved. Open the chat to read it." if any(word in text.lower() for word in _SECRET_WORDS) else text


def check_cards(cards: list[dict[str, Any]]) -> None:
    """The invariants of what the screen is told; raises ``ValueError`` naming the first card that breaks one."""
    seen = set()
    for card in cards:
        ident = card.get("id")
        if ident in seen or card.get("state") not in STATES:
            raise ValueError(f"connection {ident}: a repeated id or unknown state")
        seen.add(ident)
        state, fix = card["state"], card.get("fix")
        if state != "checking" and not str(card.get("why") or "").strip():
            raise ValueError(f"connection {ident}: {state} without a plain reason")
        if state in ("needs-signin", "not-installed") and not (fix and fix.get("label")):
            raise ValueError(f"connection {ident}: {state} without a next step")
        if state == "installing" and (fix or not card.get("install", {}).get("line")):
            raise ValueError(f"connection {ident}: installation without progress or with an overlapping action")
        if fix and fix.get("kind") == "terminal" and not (fix.get("argv") and fix["argv"][0] == "wt" and fix.get("command")):
            raise ValueError(f"connection {ident}: a sign-in that does not open the person's terminal")
        alternative = card.get("signinTerminal")
        for offer in ([fix] if fix and "OpenCode Go" in str(fix.get("label") or "") and fix.get("kind") == "terminal" else []) + ([alternative] if alternative else []):
            # `opencode auth login opencode` reads "opencode" as a URL, and a Zen key is not used for Go (OpenCode 1.19.3)
            if not (offer.get("argv") and offer["argv"][0] == "wt" and str(offer["argv"][-1]).endswith(subprocess.list2cmdline(opencode_go_key.LOGIN))):
                raise ValueError(f"connection {ident}: an OpenCode Go sign-in that does not open OpenCode Go's own key prompt")
        if fix and fix.get("kind") == "keys" and fix.get("provider") and fix["provider"] not in KEY_SPECS:
            raise ValueError(f"connection {ident}: a key field for a provider the API keys card does not keep")
        if card.get("kind") == "key":
            # A provider key card: its own provider's field, sources named from the fixed list, a known verdict, and
            # connected only on a check the provider answered (or, for Hermes, Hermes' own status).
            provider = card.get("provider")
            if provider not in KEY_SPECS or ident != "key-" + str(provider):
                raise ValueError(f"connection {ident}: a key card for a provider Neyvia does not know")
            if fix and fix.get("kind") == "keys" and fix.get("provider") != provider:
                raise ValueError(f"connection {ident}: a key card whose fix opens another provider's field")
            if state == "needs-signin" and (fix or {}).get("kind") != "keys" and not (fix or {}).get("kind") == "provider":
                raise ValueError(f"connection {ident}: a key that is not accepted without its key field")
            if any(row.get("id") not in KEY_SOURCES or row.get("label") != KEY_SOURCES[row["id"]] for row in card.get("sources") or []):
                raise ValueError(f"connection {ident}: a key source that is not one of the named places")
            verdict = (card.get("check") or {}).get("verdict")
            if verdict is not None and verdict not in opencode_go_key.VERDICTS:
                raise ValueError(f"connection {ident}: an unknown key verdict")
            if state == "connected" and verdict != "ok":
                raise ValueError(f"connection {ident}: connected without a check the provider answered")
            if state == "needs-signin" and KEY_SPECS[provider].get("paste") and verdict not in {"expired", "refused"}:
                raise ValueError(f"connection {ident}: a key reads not accepted without the provider saying so")
        if fix and fix.get("kind") == "provider" and not (connections_auth.descriptor(ident) or card.get("kind") == "connector"):
            raise ValueError(f"connection {ident}: an unsupported provider sign-in route")
        if card.get("kind") == "harness" and state == "connected" and card.get("authenticatedLive") is not True:
            raise ValueError(f"connection {ident}: configured access is not observed sign-in")
        if card.get("proof") and current_proof(card, card["proof"]) is None:
            raise ValueError(f"connection {ident}: test receipt is unbound, stale or for a different route")
        if card.get("provable") and state == "connected" and fix:
            raise ValueError(f"connection {ident}: a connected harness offering a fix")
        offer = card.get("signout")
        if offer is not None:
            # Sign out / Forget key: only on something that is signed in, always saying in plain words what it does.
            if state not in {"connected", "configured"} or offer.get("kind") not in SIGNOUT_KINDS or len(str(offer.get("explain") or "").split()) < 8:
                raise ValueError(f"connection {ident}: a sign-out on a card that is not signed in, or one that does not say what it does")
            if offer["kind"] != "none" and not offer.get("label"):
                raise ValueError(f"connection {ident}: a sign-out without a button label")
            if offer["kind"] == "hidden" and not offer.get("command"):
                raise ValueError(f"connection {ident}: a sign-out that does not name the program's own sign-out command")
            if offer["kind"] == "forget" and not any(row.get("saved") for row in card.get("keys") or []):
                raise ValueError(f"connection {ident}: Forget a key with no key that Neyvia saved")
        told = _names_left_out(card)
        page = (told.get("signin") or {}).get("verificationUrl")
        hosts = connections_auth.descriptor(str(ident)).get("hosts")
        # A connector's page was chosen by Codex and has no fixed host list; safe_url still refuses anything but https.
        if (page and (hosts or str(ident).startswith("connector:"))
                and connections_auth.safe_url(page, hosts) == page and page.startswith("https://")):
            # The chosen provider's own page can name a permission (Claude asks for org:create_api_key). Only that
            # address is left out here; it carries no saved credential and is gone when the sign-in ends.
            told["signin"] = {key: value for key, value in told["signin"].items() if key != "verificationUrl"}
        text = json.dumps(told, default=str).lower()
        for name in _chosen_names(card):
            if any(word in name.lower() for word in _SECRET_WORDS):
                text = text.replace(json.dumps(name)[1:-1].lower(), "")
        text = _EMAIL.sub("", text)
        if any(word in text for word in _SECRET_WORDS):
            raise ValueError(f"connection {ident}: secret-looking text in what the screen is told")


# --------------------------------------------------------------------------------------- reading

def _key_presence(backend: Any) -> dict[str, bool]:
    ids = [key for key, _ in KEY_PROVIDERS]
    try:
        return {key: bool(value) for key, value in backend._fresh_provider_auth_presence(ids).items()}
    except Exception:  # noqa: BLE001 - keys unreadable means "none shown", never a crash
        return {}


def _saved_keys(backend: Any) -> set[str]:
    """Which providers' keys Neyvia itself keeps (ids only, never a value), as last read from its own store."""
    try:
        with backend._provider_secrets_lock:
            return {str(key) for key in backend._persisted_provider_secret_ids}
    except Exception:  # noqa: BLE001 - no PC service (or no store) means Neyvia keeps none here
        return set()


def _receipts(service: Any) -> dict[str, Any]:
    try:
        value = service.bus.get(RECEIPT_KEY, {})
        return value if isinstance(value, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


ORDER = tuple(spec["id"] for spec in SPECS) + ("api-keys",) + KEY_CARD_IDS + ("local-models",)
LABELS = ({spec["id"]: spec["label"] for spec in SPECS} | {"api-keys": "API keys", "local-models": "Local models"}
          | {"key-" + provider: spec["label"] for provider, spec in KEY_SPECS.items()})
LAST_KEY = "connections.last"


def _placeholder(ident: str) -> dict[str, Any]:
    return {"id": ident, "kind": "pending", "label": LABELS[ident], "about": "", "provable": False, "version": "", "docs": None,
            "state": "checking", "why": "Looking…", "fix": None}


def _first_step(ident: str) -> str:
    """What Connect does on a card that was never checked. It promises only what Neyvia can do on this computer."""
    label = LABELS.get(ident, "this app")
    if ident in KEY_CARD_IDS:
        return (f"Not connected yet. Press Connect to sign in, or paste your {label} key." if connections_auth.descriptor(ident)
                else f"Not connected yet. Press Connect, then paste your {label} key.")
    if ident == "api-keys":
        return "Not checked yet. Press Connect to look for the keys on this computer."
    if ident == "local-models":
        return "Not checked yet. Press Connect to look for models on this computer."
    if connections_install.installable(ident):
        what = "GitHub's own tool" if ident == "github" else label
        needs = " That needs Node.js on this computer." if connections_install.needs_own_node(ident) else ""
        return f"Not connected yet. Press Connect: if {what} is missing, Neyvia installs it, then shows the next step.{needs}"
    if next((spec for spec in SPECS if spec["id"] == ident), {}).get("internal"):
        return "Built into Neyvia. Press Connect to check it."
    return f"Not checked yet. Press Connect to look for {label} on this computer. Neyvia cannot install it; its card links to the official page."


def _unavailable_card(ident: str) -> dict[str, Any]:
    """An invalid observation must never hide other providers or expose its contents."""
    return {"id": ident, "kind": "pending", "label": LABELS.get(ident, "Connector"),
            "state": "broken", "why": "Neyvia could not read this connection. Check it again.",
            "provable": False, "installed": False, "fix": {"kind": "recheck", "label": "Check again"}}


def _measure(backend: Any, service: Any, publish: Any) -> None:
    """Probe everything in parallel; ``publish(card)`` is called as each one finishes, so a slow tool never hides the others."""
    root = Path(service.bus.root)
    keys = _key_presence(backend)
    saved = _saved_keys(backend)
    runtime = _runtime_env(root)
    before = _known(service).get("opencode")  # OpenCode's names-only provider list from the last reading
    checks: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=12) as pool:
        futures = {pool.submit(_harness_card, spec, root, keys, backend): spec["id"] for spec in SPECS}
        futures[pool.submit(_local_card, root)] = "local-models"
        for provider in KEY_SPECS:
            futures[pool.submit(_key_card, provider, backend, root, runtime, before)] = "key-" + provider
        waiting = set(KEY_CARD_IDS)
        opencode = None
        for future in as_completed(futures):
            ident = futures[future]
            try:
                card = future.result()
            except Exception as exc:  # noqa: BLE001 - one tool failing is that tool's card, not the screen's
                card = {**_placeholder(ident), "state": "broken", "why": f"{type(exc).__name__}: its check failed.", "fix": {"kind": "recheck", "label": "Check again", "command": ""}}
            publish(card)
            if ident == "opencode":
                opencode = card
            if ident in waiting:
                waiting.discard(ident)
                if card.get("check"):
                    checks[card["provider"]] = card["check"]
                if not waiting:  # the summary names every key a provider no longer accepts
                    publish(_keys_card(keys, saved, checks))
    from .connections_integrations import measure as measure_integrations
    for card in measure_integrations(service):
        publish(card)
    if opencode and opencode.get("state") != "broken" and opencode is not before:
        # OpenCode answered after the key cards: name its own store where it lists a provider (checks are cached).
        for provider in KEY_SPECS:
            if KEY_SPECS[provider].get("paste"):
                publish(_key_card(provider, backend, root, runtime, opencode, fresh=False))


def _access(cards: Any, claude: dict[str, Any] | None = None) -> dict[str, Any]:
    """Which connections that bring models are signed in (for model_catalog.sign_ins_seen), of those whose card can tell.
    ``claude``: the one record of Claude Code's sign-in, which its chats write as well. It counts, not a card that reads the
    same answer in another way: two opinions would tell every window of a change at each look."""
    rows = {}
    for card in cards:
        ident, state = str(card.get("id")), card.get("state")
        if (ident in {"github", "api-keys"} or ident.startswith("connector:") or card.get("slow")
                or state not in {"connected", "configured", "needs-signin", "not-installed"}):
            continue  # brings no models, or says nothing about the sign-in
        rows[ident] = state in {"connected", "configured"}
        if ident == "claude-code" and claude and state != "not-installed":
            rows[ident] = claude["kind"] != "signed-out"
        if rows[ident] and ident == "opencode":  # one sign-in per provider
            rows[ident] = tuple(sorted(map(str, (card.get("route") or {}).get("providers") or ()))) or True
    return rows


def _saved_access(service: Any) -> dict[str, Any]:
    """The same, of the last reading that was saved."""
    try:
        return _access(row for row in (service.bus.get(LAST_KEY, {}).get("byId") or {}).values() if isinstance(row, dict))
    except Exception:  # noqa: BLE001 - nothing saved, or not readable: nothing known
        return {}


def _tell_windows(service: Any, cards: Any, earlier: dict[str, Any], keys: dict[str, bool] | None = None) -> None:
    """After the reading is saved: Neyvia's own list of models is made from it."""
    if root := getattr(service.bus, "root", None):
        from .connected_sessions.claude_login import seen_auth
        sign_ins_seen(Path(root), {**_access(cards, seen_auth(Path(root).resolve())), **(keys or {})}, earlier)


def _refresh(backend: Any, service: Any) -> None:
    started = time.monotonic()
    earlier = _saved_access(service)
    fresh: dict[str, dict[str, Any]] = {}

    def publish(card: dict[str, Any]) -> None:
        with _lock:
            before = (_cache["value"] or {}).get("byId", {}).get(card["id"])
            # A check that ran out of time keeps the last answer we had (marked stale) instead of flipping the card.
            if card.get("slow") and before and not before.get("slow"):
                card = {**before, "stale": True}
            fresh[card["id"]] = card
            _cache["partial"] = dict(fresh)

    try:
        _measure(backend, service, publish)
        with _lock:
            fresh.update({ident: card for ident, (at, card) in _late.items() if at >= started})
            _cache.update(at=time.monotonic(), value={"checkedAt": _now(), "tookMs": round((time.monotonic() - started) * 1000), "byId": dict(fresh)}, partial={})
        try:
            service.bus.put(LAST_KEY, {"checkedAt": _now(), "byId": {k: v for k, v in fresh.items() if not v.get("slow")}})
        except Exception:  # noqa: BLE001
            pass
        _tell_windows(service, list(fresh.values()), earlier)
    finally:
        _go_force.clear()
        with _lock:
            _cache["running"] = False
            _cache["partial"] = {}


def _known(service: Any) -> dict[str, dict[str, Any]]:
    """The last finished reading (in memory, else the one saved on disk) so the screen is never empty on reopening."""
    with _lock:
        if _cache["value"]:
            return dict(_cache["value"]["byId"])
    try:
        saved = service.bus.get(LAST_KEY, {})
        rows = saved.get("byId") if isinstance(saved, dict) else None
        if not isinstance(rows, dict):
            return {}
        return {key: {**row, "stale": True} if isinstance(row, dict) else _unavailable_card(key)
                for key, row in rows.items() if isinstance(key, str)}
    except Exception:  # noqa: BLE001
        return {}


def _card(service: Any, ident: str) -> dict[str, Any] | None:
    with _lock:
        live = (_cache.get("partial") or {}).get(ident)
    return _observed_card(service, ident, live or _known(service).get(ident))


def _observed_card(service: Any, ident: str, card: dict[str, Any] | None) -> dict[str, Any] | None:
    if card is not None and (not isinstance(card, dict) or card.get("id") != ident
                             or not isinstance(card.get("state"), str) or card["state"] not in STATES):
        return _unavailable_card(ident)
    # Only a saved "not signed in" is out of date then; a Kimi that was removed or does not start keeps saying so.
    if card and card["state"] == "needs-signin" and ident == "kimi-code" and _signin_receipt(Path(service.bus.root), ident).get("ok"):
        return {**card, "state": "configured", "fix": None, "why": "Kimi's own login completed. Test it to confirm access."}
    return card


def proof_binding(card: dict) -> dict:
    """Bind only secret-free observations. Unknown identity cannot survive a new auth observation."""
    return {"id": card.get("id"), "version": card.get("version"), "route": card.get("route"),
            "accountIdentity": card.get("accountIdentity"),
            "observation": None if card.get("accountIdentity") else card.get("authObservedAt") or card.get("installationObservedAt")}


def current_proof(card: dict, receipt: dict | None) -> dict | None:
    if card.get("state") not in {"connected", "configured"} or not receipt:
        return None
    binding = proof_binding(card)
    if not binding["route"] or not binding["version"] or not binding.get("accountIdentity") and not binding["observation"]:
        return None
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(receipt["at"].replace("Z", "+00:00"))).total_seconds()
    except (ValueError, KeyError, TypeError):
        return None
    return receipt if 0 <= age <= PROOF_MAX_AGE_SECONDS and receipt.get("binding") == binding else None


def _when(value: Any) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _newest_claude_auth(shown: dict[str, Any], backend: Any) -> None:
    """Show Claude Code's newest sign-in reading from anywhere on this PC (a chat, a refused turn, this screen).

    The card's own reading is only taken on Check again, so it could say Signed in for weeks after the command
    line was signed out while every chat said so. One record (connected_sessions.claude_login) is the source of
    truth: when it is newer than the card's reading, it decides the card's state. It holds no secret.
    """
    root = getattr(backend, "root", None)
    if root is None or shown.get("state") not in {"connected", "configured", "needs-signin"}:
        return
    from .connected_sessions.claude_login import seen_auth
    seen = seen_auth(Path(root).resolve())
    at, card_at = _when((seen or {}).get("at")), _when(shown.get("authObservedAt"))
    if seen is None or at is None or (card_at is not None and at <= card_at):
        return
    shown["authSeenAt"] = seen["at"]
    if seen["kind"] == "signed-out" and shown["state"] in {"connected", "configured"}:
        shown.update(state="needs-signin", authenticatedLive=False, stale=False,
                     why=("Claude Code refused a turn for its sign-in" if seen.get("source") == "turn"
                          else "Claude Code's command line reports no sign-in on this PC") + ". Sign it in once with your Claude account.",
                     fix=connections_auth.offer("claude-code", shown.get("label") or "Claude Code")
                     or {"kind": "recheck", "label": "Check sign-in", "command": ""})
    elif seen["kind"] in {"subscription", "api-key", "gateway"} and shown["state"] == "needs-signin":
        live = seen["kind"] == "subscription"
        shown.update(state="connected" if live else "configured", authenticatedLive=live, fix=None, stale=False,
                     why=f"Claude Code is set up with {seen.get('label') or 'your Claude account'}.")


def status(backend: Any, service: Any, *, force: bool = False) -> dict[str, Any]:
    """Read saved observations. Only an explicit Check again contacts providers or checks keys."""
    if force:  # Check again also asks OpenCode Go about the key once more
        _go_force.set()
    with _lock:
        stale = force or _cache["value"] is None or time.monotonic() - _cache["at"] > CACHE_SECONDS
        start = force and stale and not _cache["running"]
        if start:
            _cache["running"] = True
    if start:
        threading.Thread(target=_refresh, args=(backend, service), name="connections-probe", daemon=True).start()
        time.sleep(0.4)
    known = _known(service)
    with _lock:
        partial = dict(_cache.get("partial") or {})
        checking = _cache["running"]
        checked = (_cache["value"] or {}).get("checkedAt")
        took = (_cache["value"] or {}).get("tookMs")
    receipts = _receipts(service)
    cards = []
    dynamic = dict.fromkeys(key for key in {**known, **partial} if key.startswith("connector:"))
    codex = _observed_card(service, "codex", partial.get("codex") or known.get("codex")) or {}
    if codex.get("state") not in {"connected", "configured"}:
        dynamic.pop("connector:discovery", None)  # the Codex card already says to connect it first
    for ident in (*ORDER, *dynamic):
        # Use the same snapshot for every row, including when rebuilding a saved list.
        card = _observed_card(service, ident, partial.get(ident) or known.get(ident))
        pending = checking and ident not in partial
        if card is None:
            card = {**_placeholder(ident), "state": "unchecked", "why": _first_step(ident),
                    "fix": {"kind": "recheck", "label": "Connect"}}
        shown = dict(card)
        if ident == "antigravity":
            # Rebuild from the provider's current settings, including when a previous
            # build saved an incomplete setup card. Never restore stale auth or proof.
            try:
                spec = next(row for row in SPECS if row["id"] == ident)
                shown = _harness_card(spec, Path(service.bus.root), {})
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                shown = _unavailable_card(ident)
        elif ident == "codex" and _codex_stale(card):
            _schedule_codex_check(backend, service)
            shown.update(state="checking", authenticatedLive=False, why="Checking the installed Codex and its sign-in.",
                         fix=None, refreshing=True)
        elif ident == "claude-code":
            _newest_claude_auth(shown, backend)
        elif ident == "local-models":
            _show_local_metal(shown)
        if pending and card["state"] != "checking":
            shown["refreshing"] = True
        shown["proof"] = current_proof(shown, receipts.get(ident))
        observed = receipts.get(ident) or {}
        if card.get("kind") == "harness" and not shown.get("lastReply") and observed.get("ok") and observed.get("reply"):
            shown["lastReply"] = {"at": observed["at"], "text": reply_preview(observed["reply"])}
        shown["proofNote"] = "Its last test is out of date: press Test it to run it again." if receipts.get(ident) and not shown["proof"] else ""
        shown["proving"] = _proving.get(ident)
        if ident in connections_install.PACKAGES:
            job = connections_install.progress(service, ident)
            if card.get("installed"):
                shown["updates"] = connections_install.update_label(Path(service.bus.root), ident, card.get("version") or "")
            shown["install"] = job
            shown["installRequest"] = connections_install.open_question(service, ident)
            if job and job["state"] == "installing":
                shown.update(state="installing", why=job["line"], fix=None, proof=None, refreshing=False)
            elif job and job["state"] == "failed" and not _seen_after(card, job.get("completedAt") or job.get("startedAt")):
                shown.update(state="broken", why=job["line"], fix={"kind": "install", "label": "Retry"}, proof=None)
            elif (job and job["state"] == "completed" and checking and card.get("version") != job["version"]
                  and (datetime.now(timezone.utc) - datetime.fromisoformat(job["completedAt"])).total_seconds() < 120):
                shown.update(state="needs-signin", why="Installed and checked. Not signed in yet.", version=job["version"],
                             fix={"kind": "recheck", "label": "Check sign-in"}, refreshing=True)
            if shown["state"] in {"connected", "configured"}:
                _signing.discard(ident)

        if ident in SIGNOUT and card.get("authObservedAt") and shown["state"] in {"connected", "configured"}:
            shown["signout"] = ({"kind": "none", "label": "Sign out", "explain": _variable_signout(card["fromVariable"])}
                                if card.get("fromVariable") else {key: value for key, value in SIGNOUT[ident].items() if key != "argv"})
        if shown["state"] not in {"connected", "configured"}:
            shown.pop("signout", None)
            _signing_out.discard(ident)
        shown["signingOut"] = ident in _signing_out
        options = connections_auth.descriptor(ident).get("choices", [])
        if options:
            shown["connectOptions"] = [{"id": row["id"], "label": row["label"]} for row in options]
        shown["signin"] = connections_auth.snapshot(service, ident)
        shown["signingIn"] = bool(shown["signin"] and shown["signin"]["state"] in connections_auth.ACTIVE)
        if (shown["signin"] and shown["signin"]["state"] in {"failed", "expired"} and shown["state"] == "connected"
                and not _seen_after(shown, shown["signin"].get("startedAt"))):
            shown.update(state="needs-signin", authenticatedLive=False, proof=None,
                         why=shown["signin"]["message"], fix=connections_auth.offer(ident, shown["label"]))
        # MiniMax's sign-in is kept by OpenClaw or Hermes and cannot replace a refused key: there the key field stays the way out.
        refused = ident == "key-minimax" and (shown.get("check") or {}).get("verdict") in {"expired", "refused"}
        if ident in {"key-openrouter", "key-minimax", "key-gemini"} and shown["state"] not in {"connected", "checking"} and not refused:
            shown["fix"] = connections_auth.offer(ident, shown["label"])
            if ident == "key-gemini":
                shown["fix"]["label"] = "Sign in with Google (API pricing)"
                if str(shown.get("why") or "").startswith("No Gemini key"):
                    shown["why"] = ("Not connected. Quickest, and the way to Gemini 4 Neon: open AI Studio, press Create API key "
                                    "and paste it here (API pricing). Sign in with Google also works after a one-time setup.")
        try:
            check_cards([shown])
        except (ValueError, TypeError, KeyError, AttributeError):
            shown = _unavailable_card(ident)
            try:
                check_cards([shown])
            except ValueError:  # one unreadable card is left out; it never takes the whole screen with it
                continue
        cards.append(shown)
    ready = sum(card["state"] == "connected" for card in cards)
    return {"ok": True, "schema": SCHEMA, "checkedAt": checked, "tookMs": took, "checking": checking, "cards": cards,
            "summary": {"configured": sum(card["state"] == "configured" for card in cards), "connected": ready, "total": len(cards), "pending": sum(card["state"] == "checking" for card in cards),
                        "proven": sum(bool(card.get("proof") and card["proof"].get("ok")) for card in cards)}}


# ----------------------------------------------------------------------------------------- connect

def refresh_one(backend: Any, service: Any, ident: str) -> dict[str, Any]:
    """An explicit click checks only the selected connection, not every account."""
    root = Path(service.bus.root)
    spec = next((row for row in SPECS if row["id"] == ident), None)
    if spec:
        card = _harness_card(spec, root, _key_presence(backend), backend)
    elif ident.startswith("key-") and ident[4:] in KEY_SPECS:
        card = _key_card(ident[4:], backend, root, fresh=True)
    elif ident.startswith("connector:"):
        from .connections_integrations import measure
        found = measure(service)
        for row in found:
            _publish_card(service, row)
        card = next((row for row in found if row["id"] == ident), None)
        if not card:
            raise ValueError("This connector is no longer installed. Refresh the app list.")
    elif ident == "local-models":
        card = _local_card(root)
    elif ident == "api-keys":
        checks = {}
        for provider in KEY_SPECS:
            key_card = _key_card(provider, backend, root, fresh=True)
            _publish_card(service, key_card)
            if key_card.get("check"):
                checks[provider] = key_card["check"]
        card = _keys_card(_key_presence(backend), _saved_keys(backend), checks)
    else:
        raise ValueError("Unknown connection")
    _publish_card(service, card)
    return status(backend, service)


def connect(service: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Run the fixed provider login hidden; the requesting UI owns browser opening."""
    if args.get("fromClick") is not True:
        raise ValueError("Connect is for the person to start: use the button on the connection")
    ident = str(args.get("id") or "")
    if ident == "local-models":
        root = Path(service.bus.root)
        card = _local_card(root)
        if any(row["running"] for row in card["servers"]):
            _publish_card(service, card)
            return {"ok": True, "id": ident, "alreadyConnected": True, "running": True}
        omlx, command = _which("omlx", root), _which("ollama", root)
        if not omlx and not command:
            raise ValueError("Install oMLX or Ollama before starting a local model server.")
        if args.get("dryRun"):
            return {"ok": True, "id": ident, "launched": False, "method": "local-server"}
        from .local_models import _LIST_TIMEOUT as quick  # another server that is switched off must not use up the wait
        from .subprocess_utils import hidden_windows_subprocess_kwargs, stop_owned_process
        environment = connections_install.environment(root)
        if omlx:  # oMLX runs as its own background service: start it and wait for it to answer
            subprocess.run([omlx, "start"], cwd=str(root), env=environment, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=60, check=False,
                           **hidden_windows_subprocess_kwargs())
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                card = _local_card(root, timeout=quick)
                if any(row["running"] for row in card["servers"]):
                    _publish_card(service, card)
                    return {"ok": True, "id": ident, "alreadyConnected": True, "running": True}
                time.sleep(.5)
            raise RuntimeError("oMLX did not start. Open it from the menu bar and try again.")
        # Ollama's own window is 4,096 tokens, too small for Neyvia's start: give the server it starts room for 64k.
        environment.setdefault("OLLAMA_CONTEXT_LENGTH", "65536")
        process = subprocess.Popen([command, "serve"], cwd=str(root), env=environment,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            **hidden_windows_subprocess_kwargs())
        service.bus.put("connections.local-server", {"pid": process.pid, "startedAt": _now()})
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline and process.poll() is None:
            card = _local_card(root, timeout=quick)
            if any(row["running"] for row in card["servers"]):
                _publish_card(service, card)
                return {"ok": True, "id": ident, "alreadyConnected": True, "running": True}
            time.sleep(.2)
        stop_owned_process(process)
        raise RuntimeError("Ollama did not start. Check its installation and try again.")
    if ident == "antigravity":
        from .antigravity_acp import accepted
        if not accepted(Path(service.bus.root)):
            return {"ok": False, "why": "Review the Antigravity warning and choose 'I accept this risk' before signing in."}
    flow = connections_auth.descriptor(ident)
    if flow.get("choices"):
        choice = str(args.get("option") or flow["choices"][0]["id"])
        flow = next((row for row in flow["choices"] if row["id"] == choice), {})
        if not flow:
            raise ValueError("Choose one of this connection's listed sign-in options.")
    if ident.startswith("connector:"):
        from .connections_integrations import connect as connect_integration
        return connect_integration(service, ident, args)
    if not flow or flow.get("key"):
        raise ValueError("This connection uses a provider key. Open its key field to connect.")
    root = Path(service.bus.root)
    backend = getattr(service, "backend", None)
    spec = next((row for row in SPECS if row["id"] == ident), None)
    if spec:
        command = _which(spec["command"], root)
        if not command:
            raise ValueError("Install this agent before connecting it.")
        def probe():
            return _harness_card(spec, root, _key_presence(backend), backend)
        # A harness whose sign-in is a backend command (Antigravity's ACP authenticate) has no CLI arguments: run
        # its start command instead. Indexing flow["args"] failed every Antigravity Connect with "'args'" (24 Nov).
        argv = [command, *flow["args"]] if flow.get("args") else None
    else:
        provider = ident.removeprefix("key-")
        if provider not in KEY_SPECS or backend is None:
            raise ValueError("Unknown connection")
        def probe():
            return _key_card(provider, backend, root, fresh=True)
        argv = None
    expected = str(args.get("expectedAccount") or "").strip()
    if expected:
        flow = {**flow, "expectedAccount": expected[:200]}
    if args.get("dryRun"):
        return {"ok": True, "id": ident, "launched": False, "method": "provider", "command": spec["command"] if spec else flow["start"]}
    return connections_auth.start(service, ident, flow, probe, lambda card: _publish_card(service, card),
        argv=argv, env=connections_auth.browser_environment(connections_install.environment(root)), backend=backend,
        callback_base=str(args.get("callbackBaseUrl") or getattr(backend, "public_url", "")))


# ---------------------------------------------------------------------------------------- sign out

def _publish_card(service: Any, card: dict[str, Any]) -> None:
    earlier = _saved_access(service)
    with _lock:
        _late[card["id"]] = (time.monotonic(), card)
        _cache["partial"][card["id"]] = card
        if _cache["value"]:
            _cache["value"]["byId"][card["id"]] = card
        _cache["at"] = 0.0  # everything that depends on it (gptme on keys) is read again next time
    try:
        saved = service.bus.get(LAST_KEY, {}) or {}
        service.bus.put(LAST_KEY, {"checkedAt": _now(), "byId": {**(saved.get("byId") or {}), card["id"]: card}})
    except Exception:  # noqa: BLE001
        pass
    _tell_windows(service, [card], earlier)


def _drop_receipt(service: Any, ident: str) -> None:
    """A Test it receipt says the sign-in worked; after a sign-out it no longer describes anything."""
    try:
        stored = service.bus.get(RECEIPT_KEY, {})
        if isinstance(stored, dict) and ident in stored:
            stored.pop(ident)
            service.bus.put(RECEIPT_KEY, stored)
    except Exception:  # noqa: BLE001
        pass


def _confirmed(args: dict[str, Any], what: str) -> None:
    if args.get("fromClick") is not True:
        raise ValueError(f"{what} is for the person to start: use the button on the connection")
    if args.get("confirm") is not True:
        raise ValueError(f"Confirm on the card first: {what.lower()} can't be undone from Neyvia")


def forget_key(backend: Any, service: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Forget one API key Neyvia saved, through the PC service's own key store. Keys Neyvia did not save are refused."""
    _confirmed(args, "Forgetting a key")
    provider = str(args.get("provider") or "")
    labels = dict(KEY_PROVIDERS)
    if provider not in labels:
        raise ValueError("Choose one of the keys listed on the API keys card")
    if not hasattr(backend, "_publish_provider_secret_updates"):
        raise RuntimeError("Keys are kept by this PC's Neyvia service; forget them from Connections there")
    presence = _key_presence(backend)
    if provider not in _saved_keys(backend):
        found = "It is still found: it comes from this PC's environment or another app's sign-in, so remove it there." if presence.get(provider) else ""
        raise ValueError(f"Neyvia did not save a {labels[provider]} key, so there is nothing for it to forget. {found}".strip())
    backend._publish_provider_secret_updates({}, remove_provider_ids={provider})
    presence, saved = _key_presence(backend), _saved_keys(backend)
    card = _keys_card(presence, saved)
    _publish_card(service, card)
    _tell_windows(service, [], _saved_access(service), {"key-" + provider: bool(presence.get(provider))})
    return {"ok": True, "id": "api-keys", "provider": provider, "forgotten": provider not in saved,
            "stillFound": bool(presence.get(provider)), "state": card["state"], "why": card["why"]}


def _variable_signout(name: str) -> str:
    return (f"This access comes from the {name} variable on this computer, not from a sign-in Neyvia can end. "
            f"Remove {name}, then restart Neyvia.")


def signout(backend: Any, service: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Sign a harness out on this PC with that harness's own sign-out (or open it in the person's terminal)."""
    ident = str(args.get("id") or "")
    if ident == "api-keys":
        return forget_key(backend, service, args)
    _confirmed(args, "Signing out")
    spec = next((row for row in SPECS if row["id"] == ident), None)
    offer = SIGNOUT.get(ident)
    if not spec or not offer:
        raise ValueError("Neyvia cannot sign this one out. Use its own sign-out.")
    if offer["kind"] == "keys":
        raise ValueError(offer["explain"])
    root = Path(service.bus.root)
    command = _which(spec["command"], root)
    if not command:
        raise ValueError(f"{spec['label']} is not on this PC, so it is not signed in here")
    argv = [command, *offer["argv"]]
    if offer["kind"] == "terminal":
        terminal = _terminal_argv(argv, spec["label"] + " sign-out")
        if not args.get("dryRun"):
            try:
                _open_signout(argv, root)
            except (OSError, RuntimeError, subprocess.SubprocessError):
                raise RuntimeError(f"The terminal window did not open. Try again, or run {offer['command']} in a terminal yourself.") from None
            with _lock:
                _signing_out.add(ident)
                _cache["at"] = 0.0
        return {"ok": True, "id": ident, "ran": offer["command"], "argv": terminal, "launched": not args.get("dryRun"),
                "note": "Pick the provider in the terminal window that opened. This card updates by itself."}
    accounts: list[tuple[str, bool]] = []
    if ident == "github":
        variable = _github_variable(root)
        if variable:
            raise ValueError(_variable_signout(variable))
        accounts = _github_accounts(command, root)
        if len(accounts) > 1:  # gh refuses to guess which one: sign out the one Neyvia uses
            argv += ["--user", next((name for name, active in accounts if active), accounts[0][0])]
    # The program's own sign-out, hidden; its output can name the account, so none of it is kept or shown.
    done = connections_install.run_hidden(argv, root, lambda _: None, timeout=90)
    if ident == "kimi-code":
        service.bus.put("connections.signin:" + ident, {"ok": False, "state": "signed-out", "at": _now()})
    card = _harness_card(spec, root, _key_presence(backend), backend)
    if card.get("slow"):  # a busy PC says nothing about the sign-in: read again shortly instead of guessing
        with _lock:
            _cache["at"] = 0.0
        if done.returncode:
            raise RuntimeError(f"{spec['label']}'s own sign-out did not finish (exit {done.returncode}). Try again, or run {offer['command']} in a terminal.")
        return {"ok": True, "id": ident, "ran": offer["command"], "exitCode": 0, "signedOut": None,
                "note": f"{spec['label']} ran its own sign-out; this PC was too busy to check it yet. The card updates in a moment."}
    signed_out = card["state"] not in {"connected", "configured"}
    if signed_out:
        _drop_receipt(service, ident)
    _publish_card(service, card)
    if not signed_out and len(accounts) > 1 and not done.returncode:
        return {"ok": True, "id": ident, "ran": offer["command"], "exitCode": 0, "signedOut": False, "state": card["state"], "why": card["why"],
                "note": "Signed out of one GitHub account. This PC keeps another one, and GitHub's tool now uses that. Press Sign out again to end it too."}
    if not signed_out:
        raise RuntimeError(f"{spec['label']}'s own sign-out did not finish (exit {done.returncode}), and it is still signed in. "
                           f"Try again, or run {offer['command']} in a terminal.")
    return {"ok": True, "id": ident, "ran": offer["command"], "exitCode": done.returncode, "signedOut": True,
            "state": card["state"], "why": card["why"]}


def _open_signout(argv: list[str], root: Path) -> None:
    """The program's own sign-out in a window the person types into, looking at the same sign-ins the card reads."""
    from .hermes_subscription_route import _open_interactive_terminal
    env = connections_install.environment(root)
    if os.name != "nt":  # a Terminal window starts without our environment: where the sign-ins are, and where node is
        argv = ["/usr/bin/env", *(f"{name}={env[name]}" for name in ("PATH", "XDG_DATA_HOME") if env.get(name)), *argv]
    _open_interactive_terminal(argv[0], argv[1:], root, env)


def _wait_for(ready: Any, seconds: float, every: float = 0.5) -> bool:
    deadline = time.monotonic() + seconds
    while True:
        if ready():
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(min(every, max(0.05, deadline - time.monotonic())))


def _wait_seconds(args: dict[str, Any], operation: str) -> float:
    try:
        return max(0.0, min(float(args.get("wait") or 0), WAIT_LIMITS[operation]))
    except (TypeError, ValueError):
        raise ValueError("wait is a number of seconds") from None


# ------------------------------------------------------------------------------------------ prove

def _lowest_mode(options: dict[str, Any]) -> str | None:
    modes = [str(row.get("id")) for row in options.get("permissionModes") or [] if isinstance(row, dict)]
    for wanted in ("plan", "read-only", "readOnly", "ask", "default", "workspace-read"):
        if wanted in modes:
            return wanted
    return modes[0] if modes else None


def _text_of(items: list[dict[str, Any]]) -> tuple[str, int]:
    text, tools = "", 0
    for item in items:
        kind = item.get("kind")
        if kind == "tool":
            tools += 1
        elif kind == "assistant":
            data = item.get("data") or {}
            text = str(data.get("text") or data.get("content") or json.dumps(data))
    return text, tools


def _wait_run(broker: Any, run_id: str, deadline: float) -> dict[str, Any]:
    from .connected_sessions.runs import TERMINAL_STATES
    while time.monotonic() < deadline:
        run = broker.get_run(run_id)
        if run.get("state") in TERMINAL_STATES:
            return run
        time.sleep(1.0)
    try:
        broker.stop(run_id)
    except Exception:  # noqa: BLE001
        pass
    return {**broker.get_run(run_id), "state": "timeout"}


def _when_free(call: Any, seconds: float = 120.0) -> Any:
    """A chat that just finished can still read as busy for a moment (the app is closing the turn): ask again for up to two minutes."""
    end = time.monotonic() + seconds
    while True:
        try:
            return call()
        except Exception as exc:  # noqa: BLE001
            if time.monotonic() > end or "working elsewhere" not in str(exc) and "busy" not in str(exc).lower():
                raise
            time.sleep(4.0)


# What a Codex check turns off. Codex otherwise sends the person's whole setup (plugins, browser and computer-use
# tools, skills, agents) with every request: measured 237k input tokens through the chat path, 129k with project
# docs off, 32.7k with the list below (one prompt, one file read). Measured on codex-cli 0.154.0.
_CODEX_OFF = ("apps", "browser_use", "browser_use_external", "browser_use_full_cdp_access", "computer_use", "goals", "hooks",
              "image_generation", "in_app_browser", "memories", "multi_agent", "multi_agent_v2", "personality", "plugins",
              "remote_plugin", "skill_search", "sleep_tool", "tool_suggest", "view_image", "skill_mcp_dependency_install",
              "mentions_v2", "guardian_approval", "collaboration_modes", "fast_mode", "in_app_chat", "in_app_local_automation",
              "workspace_dependencies", "tool_search_always_defer_mcp_tools", "steer", "tool_call_mcp_elicitation", "shell_snapshot")


_CODEX_REFUSED = re.compile(r"unknown configuration field `([^`]+)`|unknown feature flag: ([\w.]+)", re.I)


def _codex_native(root: Path) -> str:
    """The real codex.exe behind the npm shim (a .cmd cannot take an exact argument list). Other systems' launchers can."""
    import glob
    shim = _which("codex", root)
    if not shim or os.name != "nt":
        return shim
    folders = [Path(shim).parent / "node_modules/@openai/codex/node_modules"]
    launch = tool_discovery.launch_argv(shim)  # through Neyvia's own launcher to .../@openai/codex/bin/codex.js
    if launch and len(launch) > 1:
        package = Path(launch[-1]).parents[1]
        folders += [package / "node_modules", package.parents[1]]
    elif launch and launch[0].lower().endswith(".exe"):  # installed without npm: the command is the program itself
        return launch[0]
    try:
        text = Path(shim).read_text(encoding="utf-8", errors="replace")
        for target in re.findall(r'"([^"]+node_modules[\\/]\.bin[\\/]codex\.cmd)"', text):
            folders.append(Path(target).parent.parent)
    except OSError:
        pass
    for folder in folders:
        found = sorted(glob.glob(str(folder / "@openai/codex-win32-*/vendor/*/bin/codex.exe")))
        if found:
            return found[-1]
    return ""


def _prove_codex_exec(service: Any, spec: dict[str, Any]) -> bool:
    """The cheap Codex check: ``codex exec`` in an empty scratch folder with the person's extras off, one file read.

    Returns False when the native Codex program cannot be found (the caller then uses the chat path).
    """
    exe = _codex_native(Path(service.bus.root))
    if not exe:
        return False
    ident, started = spec["id"], time.monotonic()
    receipt: dict[str, Any] = {"id": ident, "at": _now(), "ok": False, "steps": [], "kind": "round-trip", "route": "codex exec, extras off", "binding": proof_binding(_card(service, ident) or {})}

    def step(name: str, ok: bool, detail: str) -> None:
        receipt["steps"].append({"step": name, "ok": ok, "detail": detail[:300]})
        _proving[ident] = {"step": name, "startedAt": receipt["at"]}

    try:
        folder = Path(service.bus.root) / ".neyvia" / "connections" / "check-codex-exec"
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():
            old.unlink()
        word = "neyvia-" + secrets.token_hex(4)
        (folder / "connection-check.txt").write_text(word, encoding="utf-8")
        base = [exe, "exec", "--json", "--ephemeral", "--skip-git-repo-check", "-s", "read-only", "-C", str(folder),
                "-c", "mcp_servers={}"]  # never left out: the person's own servers have no part in this check
        extras = [("-c", value) for value in ("project_doc_max_bytes=0", 'model_reasoning_effort="low"',
                                              "include_apply_patch_tool=false", "skills.bundled.enabled=false")]
        extras += [("--disable", feature) for feature in _CODEX_OFF]
        step("start", True, "Codex in an empty folder, read-only, with the plugins and extra tools this version can turn off")
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        prompt = f"Use your shell tool to read {folder / 'connection-check.txt'}. On Windows use Get-Content -LiteralPath. Reply with only the exact file text."
        # The same lookup of node and sign-in as Codex's own status check: an app started from the Dock has a short PATH.
        env = None if os.name == "nt" else connections_install.environment(Path(service.bus.root))
        while True:
            argv = [*base, *(word for pair in extras for word in pair), "-"]
            done = subprocess.run(argv, input=prompt, cwd=str(folder), capture_output=True, env=env,  # noqa: S603
                                  text=True, encoding="utf-8", errors="replace", timeout=PROOF_SECONDS, creationflags=flags, check=False)
            # A newer Codex refuses a switch it dropped before anything is sent: leave that one out and ask again.
            refused = _CODEX_REFUSED.search(done.stderr or "") if done.returncode else None
            kept = [pair for pair in extras if refused and pair[1].split("=")[0] != (refused.group(1) or refused.group(2))]
            if not refused or len(kept) == len(extras):
                break
            extras = kept
        tools, text, usage = 0, "", {}
        for line in done.stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            item = event.get("item") or {}
            if event.get("type") == "item.completed" and item.get("type") == "command_execution":
                tools += int(item.get("exit_code") == 0)
            elif event.get("type") == "item.completed" and item.get("type") == "agent_message":
                text = str(item.get("text") or "")
            elif event.get("type") == "turn.completed":
                usage = event.get("usage") or {}
        receipt["usage"] = {"inputTokens": usage.get("input_tokens"), "cachedInputTokens": usage.get("cached_input_tokens"),
                            "outputTokens": usage.get("output_tokens")}
        step("tool call", tools > 0, f"{tools} tool call(s) in the turn")
        step("answer", word in text, "The reply contained the one-time word." if word in text else "The reply did not contain the word.")
        receipt["ok"] = tools > 0 and word in text
    except subprocess.TimeoutExpired:
        step("error", False, f"Codex did not finish within {int(PROOF_SECONDS)} s")
    except Exception as exc:  # noqa: BLE001
        step("error", False, f"{type(exc).__name__}: {exc}")
    finally:
        receipt["ms"] = round((time.monotonic() - started) * 1000)
        try:
            stored = service.bus.get(RECEIPT_KEY, {})
            stored = stored if isinstance(stored, dict) else {}
            stored[ident] = receipt
            service.bus.put(RECEIPT_KEY, stored)
        except Exception:  # noqa: BLE001
            pass
        _proving.pop(ident, None)
    return True


def _native_round_trip(service: Any, spec: dict[str, Any], folder: Path, prompt: str) -> tuple[str, int]:
    """Use the existing external harness bridge, its read-only isolation and event parser."""
    import sys
    from .harness_registry import merge_harness_launch_env
    from .subprocess_utils import own_python_path
    env = merge_harness_launch_env(Path(service.bus.root), spec["id"], base_env=connections_install.environment(folder))
    if spec["id"] == "gptme" and service.backend:
        # The supported keys stay in the child environment, never a file, argv or receipt.
        service.backend._fresh_provider_auth_presence(["openai", "anthropic", "openrouter"])
        with service.backend._provider_secrets_lock:
            for provider, name in (("openai", "OPENAI_API_KEY"), ("anthropic", "ANTHROPIC_API_KEY"), ("openrouter", "OPENROUTER_API_KEY")):
                value = service.backend.provider_secrets.get(provider)
                if value:
                    env[name] = value
    env["PYTHONPATH"] = own_python_path(env.get("PYTHONPATH", ""))
    argv = [sys.executable, "-P", "-m", "grant_agent.external_cli_bridge", "--runtime", spec["id"],
            "--command", _which(spec["command"], folder), "--prompt", prompt, "--mode", "chat",
            "--permission-mode", "read-only", "--workspace-root", str(folder)]
    done = connections_install.run_hidden(argv, folder, lambda _: None, timeout=PROOF_SECONDS, env=env)
    tools, text = 0, ""
    for line in done.stdout.splitlines():
        if not line.startswith("FLUXIO_EVENT:"):
            continue
        event = json.loads(line.removeprefix("FLUXIO_EVENT:"))
        if event.get("kind") == "runtime.tool":
            tools += 1
        elif event.get("kind") == "runtime.model_message":
            text = str(event.get("message") or "")
    if done.returncode:
        raise RuntimeError("The harness could not complete its test. Check the provider sign-in, API key and available plan credit, then try again.")
    return text, tools


def _prove_worker(service: Any, spec: dict[str, Any], long_chat: bool) -> None:
    ident = spec["id"]
    if ident == "codex" and not long_chat and _prove_codex_exec(service, spec):
        return
    started = time.monotonic()
    receipt: dict[str, Any] = {"id": ident, "at": _now(), "ok": False, "steps": [], "kind": "round-trip", "route": spec.get("app") or spec["harness"], "binding": proof_binding(_card(service, ident) or {})}

    def step(name: str, ok: bool, detail: str) -> bool:
        receipt["steps"].append({"step": name, "ok": ok, "detail": detail[:300]})
        _proving[ident] = {"step": name, "startedAt": receipt["at"]}
        return ok

    try:
        folder = Path(service.bus.root) / ".neyvia" / "connections" / f"check-{ident}"
        folder.mkdir(parents=True, exist_ok=True)
        word = "neyvia-" + secrets.token_hex(4)
        (folder / "connection-check.txt").write_text(word, encoding="utf-8")
        if spec.get("nativeProof"):
            step("start", True, f"{spec['label']} in an isolated scratch folder, read-only")
            text, tools = _native_round_trip(service, spec, folder, "Read connection-check.txt with your file tool. Reply with only its exact text.")
            receipt["reply"] = text[:300]
            step("tool call", tools > 0, f"{tools} tool call(s) in the turn")
            step("answer", word in text, "The reply contained the one-time word." if word in text else "The reply did not contain the word.")
            receipt["ok"] = tools > 0 and word in text
            return
        broker = service.broker()
        options: dict[str, Any] = {}
        for _attempt in range(2):  # the app's first answer after a cold start can be slow; the chat itself does not need it
            try:
                options = broker.provider_options(spec["app"])
                break
            except Exception:  # noqa: BLE001
                options = {}
        mode = _lowest_mode(options)
        model = spec.get("proofModel") or None
        request: dict[str, Any] = {k: v for k, v in {"model": model, "permissionMode": mode}.items() if v}
        step("start", True, f"{spec['label']} chat in a scratch folder, {mode or 'default'} mode" + (f", {model}" if model else ""))
        mission = ("Mission: connection check. Checklist: [x] read connection-check.txt  [ ] report the word. "
                   if long_chat else "")
        prompt = (mission + "Use your file-reading tool to read connection-check.txt in the current folder, "
                  "then reply with only the exact text it contains.")
        if spec.get("app") in {"grok-build", "prime-agent"}:
            # ACP native shell/file permissions stay closed. Verify the same
            # scoped Neyvia tool path that these sources use in ordinary chat.
            prompt = (mission + "Use the bound Neyvia MCP server's neyvia_native_call tool (discover it if needed) "
                      'with toolId="workspace.read" and arguments={"path":"connection-check.txt"}. '
                      "Its canonical tool name in Neyvia manuals is neyvia.native.call. "
                      "Reply with only the exact text the tool reads. Do not use shell or native filesystem tools.")
        run = broker.new(spec["app"], str(folder), prompt, "conn-" + secrets.token_hex(6), request)
        run = _wait_run(broker, run["runId"], started + PROOF_SECONDS)
        session = run.get("sessionId")
        receipt.update(runId=run.get("runId"), sessionId=session, model=run.get("model"), usage=run.get("usage"))
        if run.get("state") != "completed":
            step("answer", False, f"The run ended {run.get('state')}: {run.get('error') or 'no answer'}")
            return
        page = broker.read(session) if session else {"items": []}
        text, tools = _text_of(page.get("items") or [])
        receipt["reply"] = text[:300]
        step("tool call", tools > 0, f"{tools} tool call(s) in the turn")
        step("answer", word in text, "The reply contained the one-time word." if word in text else "The reply did not contain the word.")
        receipt["ok"] = tools > 0 and word in text
        if long_chat and receipt["ok"]:
            receipt["kind"] = "round-trip+long-chat"
            compact = _when_free(lambda: broker.compact(session, request))
            done = _wait_run(broker, compact["runId"], started + PROOF_SECONDS * 2)
            step("compact", done.get("state") == "completed", f"Compaction {done.get('state')}")
            if done.get("state") == "completed":
                follow = _when_free(lambda: broker.send(session, "Which checklist item is still open, and what was the word in connection-check.txt? Answer in one line.",
                                                        "conn-" + secrets.token_hex(6), request))
                after = _wait_run(broker, follow["runId"], started + PROOF_SECONDS * 3)
                page = broker.read(session)
                text, _ = _text_of(page.get("items") or [])
                kept = word in text and "report" in text.lower()
                step("after compaction", after.get("state") == "completed" and kept,
                     "Mission checklist and the word survived the compaction." if kept else "The reply lost the checklist or the word.")
                receipt["ok"] = receipt["ok"] and kept
    except Exception as exc:  # noqa: BLE001 - the proof reports why, it never crashes the service
        receipt["ok"] = False
        step("error", False, f"{type(exc).__name__}: {exc}")
    finally:
        receipt["ms"] = round((time.monotonic() - started) * 1000)
        try:
            stored = service.bus.get(RECEIPT_KEY, {})
            stored = stored if isinstance(stored, dict) else {}
            stored[ident] = receipt
            service.bus.put(RECEIPT_KEY, stored)
        except Exception:  # noqa: BLE001
            pass
        _proving.pop(ident, None)


def prove(service: Any, args: dict[str, Any]) -> dict[str, Any]:
    """Run the real round trip for a signed-in harness, in the background. Poll status for the receipt."""
    if args.get("fromClick") is not True:
        raise ValueError("Testing uses your plan: use the Test button on the connection")
    ident = str(args.get("id") or "")
    spec = next((row for row in SPECS if row["id"] == ident), None)
    if not spec or not (spec.get("app") or spec.get("nativeProof")):
        raise ValueError("Neyvia can only test a supported harness")
    if args.get("longChat") and spec.get("nativeProof"):
        raise ValueError("This harness supports the tiny round-trip test; long-chat tests need a connected-session adapter.")
    card = _card(service, ident)
    with _lock:
        if not card or card["state"] not in {"connected", "configured"}:
            raise ValueError(f"{spec['label']} has no configured route to test yet")
        if ident in _proving:
            return {"ok": True, "started": False, "proving": _proving[ident]}
        _proving[ident] = {"step": "start", "startedAt": _now()}
    thread = threading.Thread(target=_prove_worker, args=(service, spec, bool(args.get("longChat"))), name=f"connections-prove-{ident}", daemon=True)
    thread.start()
    return {"ok": True, "started": True, "proving": _proving.get(ident)}


_codex_status_lock = threading.Lock()


def _codex_stale(card):
    if not card or card.get("state") not in {"connected", "configured", "needs-signin"}:
        return False
    observed = _when(card.get("authObservedAt"))
    command = (card.get("route") or {}).get("command")
    return (not command or not Path(command).is_file() or observed is None or
            not 0 <= (datetime.now(timezone.utc) - observed).total_seconds() < 86400)


def _schedule_codex_check(backend, service):
    if not _codex_status_lock.acquire(blocking=False):
        return

    def check():
        try:
            if _codex_stale(_card(service, "codex")):
                refresh_one(backend, service, "codex")
        finally:
            _codex_status_lock.release()

    threading.Thread(target=check, name="codex-connection-check", daemon=True).start()


def _selected_status(backend, service, ident, force=False):
    if ident == "codex":
        with _codex_status_lock:
            if force or _codex_stale(_card(service, ident)):
                return refresh_one(backend, service, ident)
    elif force:
        return refresh_one(backend, service, ident)
    return status(backend, service)


def request(backend: Any, service: Any, body: dict[str, Any], method: str) -> dict[str, Any]:
    if method == "GET":
        return status(backend, service)
    operation = body.get("operation")
    if operation == "status":
        if body.get("id"):
            return _selected_status(backend, service, str(body["id"]), body.get("force"))
        return status(backend, service, force=bool(body.get("force")))
    ident = str(body.get("id") or "")
    if operation in {"server-key", "server-remove"}:  # the person's own buttons on their tool servers
        from .mcp_own_servers import owner_request
        return owner_request(service, body)
    if operation == "antigravity":  # Paul's own buttons on the Antigravity card: accept the risk, install, check again
        from .antigravity_acp import ui_request as antigravity_request
        result = antigravity_request(Path(service.bus.root), body)
        _cache["at"] = 0.0
        return {"ok": bool(result.get("ok", True)), **result}
    if operation == "model-status" and ident == "local-models":
        # Owner-only POST, no clicks or mutations. Do not probe other model servers.
        from . import neyvia_metal
        if not neyvia_metal.enabled():
            raise ValueError("This Mac does not have the private Q6 engine.")
        return {"ok": True, "metal": _metal_info(neyvia_metal.worker)}
    if operation == "model-memory" and ident == "local-models":
        from . import neyvia_metal
        if not neyvia_metal.enabled() or body.get("fromClick") is not True:
            raise ValueError("Manage Q6 from Local models on this Mac.")
        action = body.get("action")
        if action == "load":
            neyvia_metal.worker.load()
            try:
                from .warm_sessions import local_model_loaded
                local_model_loaded()
            except Exception as exc:  # noqa: BLE001 - optional idle imports cannot invalidate a successful load
                import logging
                logging.getLogger(__name__).warning("Local chat warm-up unavailable (%s)", type(exc).__name__)
        elif action == "unload":
            neyvia_metal.worker.unload()
        elif action in ("standard", "dflash2", "dflash2-wide", "dflash2-compact"):
            neyvia_metal.worker.select(action)
        elif action == "verify":
            if issue := neyvia_metal.check_files(full=True):
                raise ValueError(issue)
        elif action != "status":
            raise ValueError("Unknown Q6 memory command")
        return {"ok": True, "metal": _metal_info(neyvia_metal.worker)}
    if operation == "connect":
        seconds = _wait_seconds(body, "connect")
        result = connect(service, body)
        if seconds and not body.get("dryRun"):
            # Waiting reads the card again every few seconds, as the screen does while it waits.
            result["signedIn"] = _wait_for(lambda: (status(backend, service), (_card(service, ident) or {}).get("state") == "connected")[1], seconds, 4.0)
        return result
    if operation in {"cancel", "cancel-signin"}:
        return connections_auth.cancel(service, ident)
    if operation == "signin-code":
        return connections_auth.enter_code(service, body)
    if operation in {"signout", "forget-key"}:
        return signout(backend, service, {**body, "id": "api-keys" if operation == "forget-key" else ident})
    if operation == "dismiss-install":
        return connections_install.dismiss_install(service, body)
    if operation == "install":
        seconds = _wait_seconds(body, "install")
        measured = threading.Event()

        def finished(ident: str) -> None:
            spec = next(row for row in SPECS if row["id"] == ident)
            card = _harness_card(spec, Path(service.bus.root), _key_presence(backend), backend)
            with _lock:
                _late[ident] = (time.monotonic(), card)
                _cache["partial"][ident] = card
            _publish_card(service, card)  # also saved, so the card stays right after a restart
            measured.set()
            if ident == "github" and card["state"] == "needs-signin":
                # GitHub's tool is only there to sign in, and the person already chose to connect: go straight on.
                try:
                    connect(service, {"id": ident, "fromClick": True})
                except (OSError, RuntimeError, ValueError):
                    pass  # the card still offers Connect
        result = connections_install.install(service, body, finished)
        if seconds and not result.get("needsConsent"):
            # Settled means the job failed, or it completed and the card was measured again with the new version.
            settled = lambda: measured.is_set() or (connections_install.progress(service, ident) or {}).get("state") == "failed" or (
                not result.get("started") and (connections_install.progress(service, ident) or {}).get("state") == "completed")
            result["settled"] = _wait_for(settled, seconds)
            result["install"] = connections_install.progress(service, ident)
        return result
    if operation == "prove":
        seconds = _wait_seconds(body, "prove")
        result = prove(service, body)
        if seconds:
            result["finished"] = _wait_for(lambda: ident not in _proving, seconds)
            result["proof"] = _receipts(service).get(ident) if result["finished"] else None
        return result
    if operation == "save-key":
        return save_key(backend, service, body)
    raise ValueError("Use status, install, connect, signin-code, cancel-signin, prove, signout, forget-key or save-key")


def call(service: Any, name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name not in {row[0] for row in DEFINITIONS}:
        # Sign out and Forget key are the person's own buttons on the card; no agent tool signs the person out.
        raise ValueError("That is the person's own control on the Connections card")
    if name == "connections.tool_server":
        from .mcp_own_servers import call as tool_server
        return tool_server(service, args)
    if name == "connections.inspect":
        result = _selected_status(service.backend, service, str(args["id"]), args.get("force"))
        card = next((row for row in result["cards"] if row["id"] == args["id"]), None)
        if not card:
            raise ValueError("Unknown connection")
        return {"ok": True, **card, "installed": bool(card.get("version")) and card["state"] != "installing"}
    return request(service.backend, service, {**args, "operation": name.split(".", 1)[1], "byAgent": True}, "POST")
