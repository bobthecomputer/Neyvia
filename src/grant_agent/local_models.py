"""Models served on this computer (oMLX, Ollama, LM Studio, llama.cpp or mlx_lm.server) for Neyvia's own chats.

oMLX (the Apple Silicon menu bar server) is found on its default port 8000. Neyvia reaches them through their OpenAI-compatible chat completions, with no key and never through a proxy. The picker
lists what the servers say they hold. A chat on one gets the server's real context window, or a plain stop when that
window cannot hold Neyvia's start: Ollama and LM Studio cut the beginning of an oversized prompt without saying so,
which would quietly drop the instructions. Background features that call cloud models are switched off for these
chats (web_backend_chat.py), so a local chat stays on this computer.

A server here can also list models that run elsewhere: Ollama passes its cloud models' messages on to its own servers. Those,
and a server on the internet somebody added, get a provider of their own (REMOTE) and are never called local.

Other servers, for example the Mac mini's Ollama on the home network, go in config/neyvia_local_models.json:
{"servers": [{"label": "Mac mini", "base": "http://mac-mini.local:11434/v1"}], "contextTokens": {"qwen3:32b": 65536}}
A built-in server started with a key gets it the same way: {"servers": [{"base": "http://127.0.0.1:8000/v1",
"keyEnv": "OMLX_API_KEY"}]}. Or list servers in NEYVIA_LOCAL_MODEL_URLS (comma separated, label=url or url).

An agent can write that file, so it cannot pick any secret or any receiver: keyEnv has to be OMLX_API_KEY or start with
NEYVIA_LOCAL_, and a key goes only to this computer, the home network, or a server listed in NEYVIA_LOCAL_MODEL_URLS."""
from __future__ import annotations

from contextlib import ExitStack
import ipaddress
import json
import logging
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

from .chat_sharing import runs_at_ollama
from .local_caller import no_proxy_for

PROVIDER = "local"
OLLAMA_CLOUD, OTHER_SERVER = "ollama-cloud", "remote-server"
REMOTE = {OLLAMA_CLOUD: "Ollama cloud", OTHER_SERVER: "Server on the internet"}  # provider: how the model menu calls it
KEY_ENV = "NEYVIA_LOCAL_API_KEY"
CONTEXT_ENV = "NEYVIA_LOCAL_CONTEXT_TOKENS"
SETTINGS = "config/neyvia_local_models.json"
# Neyvia's start (instructions and tool definitions) is about 14k tokens; with room for one answer a model needs 16k.
MIN_CONTEXT = 16_384
FALLBACK_CONTEXT = 32_768
SUGGESTED_CONTEXT = 65_536
KEEP_ALIVE = "30m"
SERVERS = (("omlx", "oMLX", "http://127.0.0.1:8000/v1"),
           ("ollama", "Ollama", "http://127.0.0.1:11434/v1"),
           ("lmstudio", "LM Studio", "http://127.0.0.1:1234/v1"),
           ("mlx", "MLX", "http://127.0.0.1:8080/v1"))
_FRESH_SECONDS = 20.0
_LIST_TIMEOUT = .7  # the picker's first look, which someone is waiting for
_PATIENT_TIMEOUT = 5.0  # a send, the card and looks in the background: a busy server can take seconds to list its models
_lock = threading.Lock()
_cache: dict[str, Any] = {"at": 0.0, "servers": None, "refreshing": False}
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
_log = logging.getLogger(__name__)


def _ask(url: str, timeout: float, *, body: dict[str, Any] | None = None, key: str = "") -> Any:
    """One JSON request to a model server, never through a proxy; raises what went wrong."""
    headers = {"Content-Type": "application/json", "User-Agent": "neyvia-local/1"}
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(url, data=data, headers=headers)
    if key:  # unredirected: the key stays with this server when it points somewhere else
        request.add_unredirected_header("Authorization", "Bearer " + key)
    with _OPENER.open(request, timeout=timeout) as response:
        return json.loads(response.read(8_000_000) or b"null")


def _get(url: str, timeout: float, *, key: str = "") -> Any:
    """One JSON answer; None when nothing answers, it refuses, or the answer is not JSON."""
    try:
        return _ask(url, timeout, key=key)
    except Exception:  # noqa: BLE001 - not running, not this kind of server, or not JSON
        return None


def settings(root: str | Path) -> dict[str, Any]:
    try:
        value = json.loads((Path(root) / SETTINGS).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        value = {}
    return value if isinstance(value, dict) else {}


def _base(item: Any) -> str:
    base = str(item.get("base") or "").strip().rstrip("/") if isinstance(item, dict) else ""
    return base + "/v1" if base.startswith(("http://", "https://")) and not base.endswith("/v1") else base


_HOME = [ipaddress.ip_network(net) for net in (
    "127.0.0.0/8", "0.0.0.0/32", "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10",  # the last: Tailscale
    "::1/128", "::/128", "fc00::/7", "fe80::/10")]


def _at_home(base: str) -> bool:
    """This computer or the home network, by its address alone: nothing is looked up."""
    try:
        host = (urllib.parse.urlsplit(base).hostname or "").lower().rstrip(".")
    except ValueError:
        return False
    if re.search(r"[@\\\s]", base):  # programs disagree about which server such an address means
        return False
    try:
        address = ipaddress.ip_address(host)
        address = getattr(address, "ipv4_mapped", None) or address
        return any(address in net for net in _HOME)
    except ValueError:
        return bool(re.fullmatch(r"[a-z][a-z0-9_-]*|[a-z0-9.-]+\.(local|localhost|lan|home\.arpa)", host))


def _key_refused(name: str, base: str, named: set[str]) -> str:
    if name.upper() != "OMLX_API_KEY" and not name.upper().startswith("NEYVIA_LOCAL_"):
        return "a key for a local server has to be in a variable called OMLX_API_KEY or one that starts with NEYVIA_LOCAL_"
    if base not in named and not _at_home(base):
        return "it is not on this computer or your home network. To allow it, list its address in NEYVIA_LOCAL_MODEL_URLS yourself"
    return ""


def key_notes(root: str | Path) -> list[str]:
    """One plain line for each server whose key was held back."""
    return [row["keyNote"] for row in _servers(root) if row.get("keyNote")]


def _servers(root: str | Path) -> list[dict[str, str]]:
    rows = [{"id": ident, "label": label, "base": base, "keyEnv": ""} for ident, label, base in SERVERS]
    extra = settings(root).get("servers")
    extra = list(extra) if isinstance(extra, list) else []
    listed = len(extra)
    for part in filter(None, (item.strip() for item in os.environ.get("NEYVIA_LOCAL_MODEL_URLS", "").split(","))):
        label, _, url = part.rpartition("=")
        extra.append({"label": label or urllib.parse.urlsplit(url).hostname or url, "base": url})
    named = {_base(item) for item in extra[listed:]}
    for item in extra:
        base = _base(item)
        same = next((row for row in rows if row["base"] == base), None)
        if same:  # a built-in server given a key (oMLX started with --api-key) or another name
            same["keyEnv"] = str(item.get("keyEnv") or same["keyEnv"])
            same["label"] = str(item.get("label") or same["label"])[:40]
        elif base.startswith(("http://", "https://")):
            rows.append({"id": "custom-" + str(len(rows)), "label": str(item.get("label") or base)[:40], "base": base,
                         "keyEnv": str(item.get("keyEnv") or "")})
    for row in rows:
        if row["keyEnv"] and (why := _key_refused(row["keyEnv"], row["base"], named)):
            row.update(keyEnv="", keyNote=f"No key was sent to {row['label']}: {why}.")
    return rows


def _origin(base: str) -> str:
    return base[:-3] if base.endswith("/v1") else base


def _is_chat_model(name: str, family: str = "", kind: str = "") -> bool:
    return kind != "embeddings" and "embed" not in name.lower() and family not in {"bert", "nomic-bert"}


def _gb(size: Any) -> str:
    return f"{size / 1e9:.0f} GB" if isinstance(size, (int, float)) and size >= 1e9 else ""


def _key(server: dict[str, Any]) -> str:
    return os.environ.get(server["keyEnv"], "") if server.get("keyEnv") else ""


def probe_server(server: dict[str, str], timeout: float = _LIST_TIMEOUT) -> dict[str, Any] | None:
    """What one server holds: kind, chat models, which are in memory, and each one's context window when it says."""
    key, more = _key(server), max(.8, timeout)
    listed = _get(server["base"] + "/models", timeout, key=key)
    if not isinstance(listed, dict):
        return None
    # Older Ollama versions answer {"object": "list", "data": null} while nothing is downloaded yet: a running server
    # without models. Many other programs say "data": null for anything they do not know, but without "object": "list".
    rows = [] if listed.get("object") == "list" and "data" in listed and listed["data"] is None else listed.get("data")
    if not isinstance(rows, list):
        return None
    origin = _origin(server["base"])
    ids = [str(row.get("id")) for row in rows if isinstance(row, dict) and row.get("id")]
    kind, about, loaded = "openai", {}, {}
    tags = _get(origin + "/api/tags", more, key=key)
    if isinstance(tags, dict) and isinstance(tags.get("models"), list):
        kind = "ollama"
        for row in tags["models"]:
            details = row.get("details") or {}
            about[row.get("name")] = {"family": details.get("family") or "", "size": _gb(row.get("size")),
                                      "parameters": str(details.get("parameter_size") or "")[:40],
                                      "cloud": bool(row.get("remote_host") or row.get("remote_model"))}
        for row in (_get(origin + "/api/ps", more, key=key) or {}).get("models") or []:
            loaded[row.get("name")] = row.get("context_length")
    else:
        v1 = _get(origin + "/api/v1/models", more, key=key)
        v0 = None if isinstance(v1, dict) and isinstance(v1.get("models"), list) else _get(origin + "/api/v0/models", more, key=key)
        if isinstance(v1, dict) and isinstance(v1.get("models"), list):
            kind = "lmstudio"
            for row in v1["models"]:
                ident = row.get("key") or row.get("id")
                about[ident] = {"kind": "embeddings" if "embed" in str(row.get("type", "")) else "",
                                "maxContext": row.get("max_context_length")}
                instances = row.get("loaded_instances") or []
                if instances:
                    loaded[ident] = ((instances[0] or {}).get("config") or {}).get("context_length")
        elif isinstance(v0, dict) and isinstance(v0.get("data"), list):
            kind = "lmstudio"
            for row in v0["data"]:
                about[row.get("id")] = {"kind": "embeddings" if row.get("type") == "embeddings" else "",
                                        "maxContext": row.get("max_context_length")}
                if row.get("state") == "loaded":
                    loaded[row.get("id")] = row.get("loaded_context_length")
        else:
            props = _get(origin + "/props", more, key=key)
            if isinstance(props, dict) and ("default_generation_settings" in props or "n_ctx" in props):
                kind = "llamacpp"
                window = (props.get("default_generation_settings") or {}).get("n_ctx") or props.get("n_ctx")
                loaded = {ident: window for ident in ids}  # llama-server holds its model for as long as it runs
    models = []
    for ident in ids:
        info = about.get(ident) or {}
        if not _is_chat_model(ident, info.get("family", ""), info.get("kind", "")):
            continue
        window = loaded.get(ident)
        models.append({"model": ident, "loaded": ident in loaded if kind != "openai" else None,
                       "contextTokens": int(window) if isinstance(window, (int, float)) and window > 0 else None,
                       "maxContextTokens": info.get("maxContext"), "size": info.get("size", ""),
                       "parameters": info.get("parameters", ""),
                       "remote": "" if _at_home(server["base"]) and not info.get("cloud") and not (kind == "ollama" and runs_at_ollama(ident))
                       else OLLAMA_CLOUD if _at_home(server["base"]) else OTHER_SERVER})
    named = {"ollama": "Ollama", "lmstudio": "LM Studio", "llamacpp": "llama.cpp"}
    label = server["label"] if server["id"].startswith("custom-") or kind == "openai" else named[kind]
    return {**server, "label": label, "kind": kind, "models": models}


def _look(server: dict[str, str], timeout: float = _LIST_TIMEOUT) -> dict[str, Any] | None:
    """probe_server for any program that may sit on these ports: one that answers in a shape Neyvia does not know is
    left out, so it can never take the other servers or the cloud models in the picker with it."""
    try:
        return probe_server(server, timeout)
    except Exception as error:  # noqa: BLE001 - whatever an unknown program answers, the others still count
        _log.warning("Left out local model server %s: it answered in a shape Neyvia does not know (%r)", server["id"], error)
        return None


def probe(root: str | Path, *, fresh: bool = False, timeout: float = _LIST_TIMEOUT) -> list[dict[str, Any]]:
    """Every answering server, looked at in parallel; reuses a look from the last 20 seconds unless fresh."""
    with _lock:
        if not fresh and _cache["servers"] is not None and time.monotonic() - _cache["at"] < _FRESH_SECONDS:
            return _cache["servers"]
    servers = _servers(root)
    with ThreadPoolExecutor(max_workers=len(servers), thread_name_prefix="local-models") as pool:
        found = [row for row in pool.map(lambda server: _look(server, timeout), servers) if row]
    with _lock:
        _cache.update(at=time.monotonic(), servers=found, refreshing=False)
    return found


def _refresh(root: str | Path) -> None:
    try:
        probe(root, fresh=True, timeout=_PATIENT_TIMEOUT)
    finally:
        with _lock:
            _cache["refreshing"] = False


def model_rows(root: str | Path) -> list[dict[str, Any]]:
    """Picker rows. The picker never waits on a slow server: a stale look is shown while a new one runs."""
    with _lock:
        servers, age = _cache["servers"], time.monotonic() - _cache["at"]
        start = servers is not None and age >= _FRESH_SECONDS and not _cache["refreshing"]
        if start:
            _cache["refreshing"] = True
    if servers is None:
        servers = probe(root)
    elif start:
        threading.Thread(target=_refresh, args=(root,), name="local-models-refresh", daemon=True).start()
    from . import neyvia_metal
    rows = neyvia_metal.model_rows()
    seen = {row["model"] for row in rows}
    for server in servers:
        for row in server["models"]:
            if row["model"] in seen:
                continue
            seen.add(row["model"])
            bits = [server["label"], row["parameters"] or row["size"], goes_to(server, row) and f"your messages go to {goes_to(server, row)}"
                    or ("in memory" if row["loaded"] else "loads when you send" if row["loaded"] is False else "")]
            rows.append({"model": row["model"], "label": row["model"].rsplit("/", 1)[-1], "efforts": [],
                         "defaultEffort": None, "description": " · ".join(bit for bit in bits if bit), "remote": row["remote"]})
    return rows


def goes_to(server: dict[str, Any], row: dict[str, Any]) -> str:
    """Whose servers a model's messages go to; "" for one that runs on this computer or the home network."""
    if row.get("remote") == OTHER_SERVER:
        return urllib.parse.urlsplit(server["base"]).hostname or "a server on the internet"
    return "Ollama's own servers" if row.get("remote") else ""


def true_route(root: str | Path, route: str, *, look: bool = True) -> str:
    """The same ``runtime|provider|model`` with the provider that says where the model runs. An agent, or a chat from
    before, can name a model under "local" that the server here only passes on. ``look=False`` asks no server."""
    runtime, provider, model = route.split("|", 2) if route.count("|") >= 2 else ("", "", "")
    if provider != PROVIDER:
        return route
    with _lock:
        servers = _cache["servers"]
    held = _holding(servers if servers is not None else probe(root) if look else [], model)
    if not held and runs_at_ollama(model):
        return f"{runtime}|{OLLAMA_CLOUD}|{model}"
    return f"{runtime}|{held[1]['remote']}|{model}" if held and held[1].get("remote") else route


def _holding(servers: list[dict[str, Any]], model: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    return next(((server, row) for server in servers for row in server["models"] if row["model"] == model), None)


def _find(root: str | Path, model: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """The server that last listed this model is asked first, so one that is switched off or slow holds up no send to
    another. Everything is looked at only when that server does not have the model now."""
    with _lock:
        last = _holding(_cache["servers"] or [], model)
    known = next((row for row in _servers(root) if row["base"] == last[0]["base"]), None) if last else None
    now = _look(known, _PATIENT_TIMEOUT) if known else None
    return _holding([now] if now else [], model) or _holding(probe(root, fresh=True, timeout=_PATIENT_TIMEOUT), model)


def ask_in_memory(root: str | Path, models: list[str], prompt: str, schema: dict[str, Any], *,
                  timeout: float = 180.0) -> tuple[dict[str, Any], str] | None:
    """One JSON answer from a model that is in memory on this very computer: (answer, model), or None when there is none.
    ``models`` are tried first, in order. Nothing is loaded for it, and a server on the home network is not asked."""
    from . import neyvia_metal
    from .local_caller import on_this_pc
    if neyvia_metal.enabled() and neyvia_metal.MODEL in models:
        said = neyvia_metal.idle_recap({"request": prompt}, schema, "Do what the request says. Return only the JSON it asks for.", Path(root))
        return (said["answer"], neyvia_metal.MODEL) if said else None
    servers = [server for server in probe(root, fresh=True, timeout=_PATIENT_TIMEOUT) if on_this_pc(server["base"])]
    # Ollama lists its cloud models beside the ones here; those would take the words off this computer.
    held = [(server, row) for server in servers for row in server["models"] if not row.get("remote") and not runs_at_ollama(row["model"])]
    # A server that does not say what is in memory is only asked for a model the chat itself just used.
    found = next((pair for model in models for pair in held if pair[1]["model"] == model and pair[1]["loaded"] is not False), None) \
        or next((pair for pair in held if pair[1]["loaded"]), None)
    if not found:
        return None
    server, row = found
    if row["contextTokens"] and len(prompt) // 3 + 2_500 > row["contextTokens"]:
        return None
    said = _ask(server["base"] + "/chat/completions", timeout, key=_key(server), body={
        "model": row["model"], "messages": [{"role": "user", "content": prompt}], "stream": False, "temperature": 0,
        "max_tokens": 2_000, "response_format": {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}})
    text = str(said["choices"][0]["message"].get("content") or "").rsplit("</think>", 1)[-1]
    answer = json.loads(text[text.index("{"):text.rindex("}") + 1])
    if not isinstance(answer, dict):
        raise ValueError("The model on this computer did not answer with the JSON it was asked for.")
    return answer, row["model"]


def _refusal(error: urllib.error.HTTPError) -> str:
    """The server's own sentence from a failed request ({"error": "..."} or {"error": {"message": "..."}}), on one line."""
    try:
        said = json.loads(error.read(100_000))
        said = said.get("error") if isinstance(said, dict) else ""
        said = said.get("message") if isinstance(said, dict) else said
    except Exception:  # noqa: BLE001 - an error page that cannot be read is an error without a reason
        said = ""
    return " ".join(str(said or "").split())[:300].rstrip(" .") or "it gave no reason"


def _load(server: dict[str, Any], model: str, path: str, body: dict[str, Any]) -> None:
    """One small request that makes the server load the model now. A load that failed (HTTP 500) stops the send with the
    server's reason; after anything else, such as a timeout, the chat's own request shows whether the model works."""
    try:
        _ask(_origin(server["base"]) + path, 900, body={"model": model, **body}, key=_key(server))
    except urllib.error.HTTPError as error:
        if error.code == 500:
            raise RuntimeError(f"{server['label']} could not load {model}: {_refusal(error)}. "
                               f"Pick a smaller model or restart {server['label']}, then send again.") from error
    except Exception:  # noqa: BLE001 - see above
        pass


def _load_window(server: dict[str, Any], model: str, keep_alive: str) -> int | None:
    """Load the model and return the window it was loaded with, when the server says. Ollama keeps it in memory after an
    empty generate; LM Studio loads a model, with its own saved window, when the first message for it arrives."""
    if server["kind"] == "ollama":
        _load(server, model, "/api/generate", {"keep_alive": keep_alive})
        for row in (_get(_origin(server["base"]) + "/api/ps", 2, key=_key(server)) or {}).get("models") or []:
            if row.get("name") == model and isinstance(row.get("context_length"), int):
                return row["context_length"]
        return None
    _load(server, model, "/v1/chat/completions", {"messages": [{"role": "user", "content": "Hi"}], "max_tokens": 1})
    now = _look(server, _PATIENT_TIMEOUT)
    held = _holding([now] if now else [], model)
    return held[1]["contextTokens"] if held else None


def _too_small(server: dict[str, Any], model: str, window: int) -> str:
    fix = {"ollama": f"In Ollama's settings set Context length to {SUGGESTED_CONTEXT // 1024}k, or start it with "
                     f"OLLAMA_CONTEXT_LENGTH={SUGGESTED_CONTEXT} ollama serve",
           "lmstudio": f"In LM Studio, load {model} with a context length of {SUGGESTED_CONTEXT // 1024}k or more",
           "llamacpp": f"Start llama-server with -c {SUGGESTED_CONTEXT} --jinja"}.get(server["kind"],
           f"Give the server a context window of {SUGGESTED_CONTEXT // 1024}k or more")
    return (f"{server['label']} runs {model} with room for {window:,} tokens. Neyvia's tools and instructions alone take "
            f"about 14,000, so the model would lose its instructions. {fix}, then send again.")


def native_route(root: str | Path, model: str, *, progress: Callable[[str], None] | None = None,
                 lifetime: ExitStack | None = None) -> dict[str, Any]:
    """Arguments and environment for a native Neyvia chat on a model served on this computer."""
    from . import neyvia_metal
    if neyvia_metal.enabled() and model == neyvia_metal.MODEL:
        return neyvia_metal.route(progress, lifetime=lifetime)
    found = _find(root, model)
    if not found:
        raise RuntimeError(f"No model server on this computer offers {model} right now. Start oMLX, Ollama, "
                           f"LM Studio, llama.cpp or mlx_lm.server with it, then send again.")
    server, row = found
    chosen = settings(root)
    window, known = row["contextTokens"], row["contextTokens"] is not None
    if away := goes_to(server, row):
        if progress:
            progress(f"{model} does not run on this computer: this message goes to {away}.")
    elif server["kind"] in {"ollama", "lmstudio"} and not row["loaded"]:
        if progress:
            progress(f"Loading {model} into memory. The first answer waits for this; the next ones will not.")
        window = _load_window(server, model, str(chosen.get("keepAlive") or KEEP_ALIVE)) or window
        known = window is not None
    stated = chosen.get("contextTokens")
    stated = stated.get(model) if isinstance(stated, dict) else None
    if isinstance(stated, int) and stated > 0:
        window, known = min(stated, window) if known and window else stated, True
    if known and window < MIN_CONTEXT:
        raise RuntimeError(_too_small(server, model, window))
    env = {KEY_ENV: _key(server) or "local", CONTEXT_ENV: str(window or FALLBACK_CONTEXT),
           **no_proxy_for("127.0.0.1", "localhost", "::1", urllib.parse.urlsplit(server["base"]).hostname or ""),
           # Local means local: the turn checker, the design coach and the options planner would send this chat to Claude or Codex.
           # A model that runs elsewhere gets no such help either, but its chat does not count as one on this computer.
           "NEYVIA_TURN_CHECKER": "0", "NEYVIA_DESIGN_COACH": "0", "NEYVIA_OPTIONS_PROPOSER": "0",
           **({} if away else {"NEYVIA_LOCAL_SERVER": server["kind"]})}
    return {"args": ["--base-url", server["base"], "--api-key-env", KEY_ENV, "--transport", "chat-completions"],
            "env": env, "server": server["label"], "provider": row.get("remote") or PROVIDER, "contextTokens": window or FALLBACK_CONTEXT, "contextKnown": known}


def card_servers(root: str | Path, timeout: float = _PATIENT_TIMEOUT) -> list[dict[str, Any]]:
    """For the Local models card: each answering server with its models and any window too small for Neyvia."""
    out = []
    for server in probe(root, fresh=True, timeout=timeout):
        here = [row for row in server["models"] if not row.get("remote")]
        small = [row["model"] for row in here if row["contextTokens"] and row["contextTokens"] < MIN_CONTEXT]
        out.append({"id": server["id"], "label": server["label"], "base": server["base"], "kind": server["kind"],
                    "models": [row["model"] for row in here],
                    "elsewhere": {row["model"]: goes_to(server, row) for row in server["models"] if row.get("remote")},
                    "inMemory": [row["model"] for row in here if row["loaded"]],
                    "tooSmall": small, "fix": _too_small(server, small[0], next(
                        row["contextTokens"] for row in here if row["model"] == small[0])) if small else ""})
    return out
