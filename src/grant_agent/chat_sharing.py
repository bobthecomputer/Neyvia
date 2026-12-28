"""Whose model a chat is with, and whether its words may go to another model for Neyvia's own background work.

A recap, a side check, a decision while the person is away: each asks ``held_back`` before it sends anything. In order:

1. With "Keep everything on this PC" on, nothing is sent.
2. A chat with any turn on a model on this PC is never sent, whatever the settings say. A chat whose model cannot be
   placed counts the same: it may well be running here.
3. A chat with one company's model goes to another company's model only while ``otherCompanyModels`` is on. That is one
   saved setting (neyvia_settings), off on a new installation. An installation that already sent them keeps sending.

The Main chat's feed and an agent that opens another chat ask the same of the model that reads it (``reader``, ``kept_from``).

What is sent goes through ``clean`` first, which takes keys and passwords out.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import tomllib
from contextlib import closing
from contextvars import ContextVar
from ipaddress import ip_address
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urlsplit

from .state_recovery import database_address

LOCAL = "local"
UNKNOWN = ""
NAMES = {"openai": "OpenAI", "anthropic": "Anthropic", "google": "Google", "xai": "xAI", "moonshot": "Moonshot AI",
         "deepseek": "DeepSeek", "opencode": "OpenCode", "cursor": "Cursor", "microsoft": "Microsoft", "amazon": "Amazon",
         "github": "GitHub", "openrouter": "OpenRouter", "minimax": "MiniMax", "mistral": "Mistral", "groq": "Groq",
         "zai": "Z.ai", "alibaba": "Alibaba", "meta": "Meta", "xiaomi": "Xiaomi", "together": "Together AI",
         "fireworks": "Fireworks AI", "cerebras": "Cerebras", "cohere": "Cohere", "perplexity": "Perplexity",
         "huggingface": "Hugging Face", "nvidia": "NVIDIA", "vercel": "Vercel", "cloudflare": "Cloudflare",
         "ollama": "Ollama"}
# Programs that serve a model on this PC, by the provider name Neyvia, OpenCode and Codex record for them.
_LOCAL_PROVIDERS = frozenset({
    "local", "localhost", "ollama", "lmstudio", "lm-studio", "llamacpp", "llama.cpp", "llama-cpp", "llama-server",
    "llamafile", "omlx", "mlx", "mlx-lm", "neyvia-metal", "vllm", "sglang", "oss", "localai", "jan", "koboldcpp",
    "gpt4all", "tabbyapi", "ramalama", "docker-model-runner", "foundry-local"})
# Provider and program names whose model runs at a company. Anything not named here is not guessed at.
_COMPANIES = {
    "openai": "openai", "openai-codex": "openai", "codex": "openai",
    "anthropic": "anthropic", "claude-code": "anthropic", "claude": "anthropic",
    "gemini": "google", "google": "google", "google-vertex": "google", "antigravity": "google",
    "xai": "xai", "grok-build": "xai", "kimi-code": "moonshot", "kimi-for-coding": "moonshot", "moonshotai": "moonshot",
    "moonshotai-cn": "moonshot", "deepseek": "deepseek", "deepseek-harness": "deepseek",
    "opencode": "opencode", "opencode-go": "opencode", "cursor": "cursor", "azure": "microsoft",
    "azure-cognitive-services": "microsoft", "amazon-bedrock": "amazon", "github-copilot": "github",
    "github-models": "github", "openrouter": "openrouter", "minimax": "minimax", "minimax-cn": "minimax",
    "mistral": "mistral", "groq": "groq", "zai": "zai", "zai-coding-plan": "zai", "zhipuai": "zai",
    "zhipuai-coding-plan": "zai", "qwen": "alibaba", "alibaba": "alibaba", "alibaba-cn": "alibaba", "meta": "meta",
    "llama": "meta", "mimo": "xiaomi", "xiaomi": "xiaomi", "together": "together", "togetherai": "together",
    "fireworks": "fireworks", "fireworks-ai": "fireworks", "cerebras": "cerebras", "cohere": "cohere",
    "perplexity": "perplexity", "huggingface": "huggingface", "nvidia": "nvidia", "vercel": "vercel",
    "cloudflare-workers-ai": "cloudflare", "cloudflare-ai-gateway": "cloudflare", "ollama-cloud": "ollama"}
# Names of model families that run on many PCs. OpenCode's own list has none of them as a company, so a person made them.
_FAMILIES = frozenset({"qwen", "llama", "meta"})
_turns: dict[tuple[str, str], tuple[tuple, list[str]]] = {}
_CLAUDE_ALIASES = frozenset({"default", "inherit", "best", "opus", "opusplan", "sonnet", "haiku", "fable"})
_NO_NAME = frozenset({"default", "auto", "provider-selected", "profile-selected"})  # a picker's "whatever is set"
# Codex and Claude Code keep their own name when they are pointed at another model server; the model's name shows it.
_OPENAI_MODEL = re.compile(r"(?:gpt(?!-oss)|chatgpt|codex|o\d)[^/:]*|ft:gpt.*")
_CLAUDE_MODEL = re.compile(r"claude.*|(?:[a-z]+\.)?anthropic\.claude.*")  # the second is Amazon's name for the same models


def runs_at_ollama(model: Any) -> bool:
    """The name Ollama gives its cloud models. The program on this PC lists them beside the ones it holds, and passes every
    message on to Ollama's own servers."""
    return str(model or "").strip().lower().endswith(("-cloud", ":cloud"))


def place(label: Any, app: str = "", provider: str = "") -> str:
    """Where one model runs: "local", a company, or "" when that cannot be told.

    ``label`` is what a chat, a run or a message recorded: ``runtime|provider|model``, OpenCode's ``provider/model`` or
    a bare model name. ``app`` stands for the program when the label names none."""
    model, program, provider = str(label or "").strip().lower(), app, str(provider or "").strip().lower()
    parts = [part.strip() for part in model.split("|")]
    if len(parts) == 3:
        program, model, provider = parts[0] or app, parts[2], parts[1] or provider
    if program == "opencode":  # it runs any provider's model, so its own name, also as the provider, says nothing
        if provider in ("", "opencode"):
            named, slash, rest = model.partition("/")
            provider, model = (named, rest) if slash else ("", model)
        if provider in _FAMILIES:
            return UNKNOWN
        program = ""
    if provider in _LOCAL_PROVIDERS:
        return "ollama" if runs_at_ollama(model) else LOCAL
    company = _COMPANIES.get(provider or program, UNKNOWN)
    if model in _NO_NAME:
        return company
    if company == "openai" and model and not _OPENAI_MODEL.fullmatch(model):
        return UNKNOWN
    if company == "anthropic" and model and not _CLAUDE_MODEL.fullmatch(model) and model.split("[")[0] not in _CLAUDE_ALIASES:
        return UNKNOWN
    return company


def _nearby(url: Any) -> bool:
    """Whether a model address is on this PC or its own network."""
    text = str(url or "").strip()
    try:
        host = (urlsplit(text if "://" in text else "//" + text).hostname or "").lower()
    except ValueError:
        return False
    try:
        address = ip_address(host.split("%")[0])
        return address.is_loopback or address.is_private or address.is_link_local or address.is_unspecified
    except ValueError:
        return bool(host) and ("." not in host or host.endswith((".local", ".localhost", ".lan", ".internal", ".home.arpa")))


def agent_of_model(model: Any) -> str:
    """The agent a model name clearly belongs to: "claude-code", "codex" or "". A full route names its own; a name such as
    provider/model, or one of another company, belongs to neither."""
    name = str(model or "").strip().lower()
    parts = [part.strip() for part in name.split("|")]
    if len(parts) == 3:
        return {"claude-code": "claude-code", "openai-codex": "codex"}.get(parts[1], "")
    if re.search(r"[|/:]", name):
        return ""
    if name.startswith("claude-") or name.split("[")[0] in _CLAUDE_ALIASES - {"default", "inherit", "best"}:
        return "claude-code"
    return "codex" if _OPENAI_MODEL.fullmatch(name) else ""


def cannot_run(app: str, model: Any) -> str:
    """Why this agent cannot run this model, or "". Codex or Claude Code set to another model server may offer any name."""
    owner = agent_of_model(model)
    if app not in ("codex", "claude-code") or owner in ("", app):
        return ""
    if _codex_server() != ("openai", None) if app == "codex" else _claude_server():
        return ""
    names = {"codex": "Codex", "claude-code": "Claude Code"}
    kind = {"codex": "an OpenAI model", "claude-code": "a Claude model"}[owner]
    return (f"{str(model).strip().split('|')[-1]} is {kind}, and {names[app]} cannot run it. "
            f"Choose {names[owner]} for this, or a model of {names[app]}.")


def _codex_setup() -> tuple[str, bool]:
    """The provider Codex gives a chat that names none, and whether OpenAI's own is reached through a server nearby."""
    provider, base = _codex_server()
    return provider, _nearby(base)


def _codex_server() -> tuple[str, Any]:
    """The provider Codex gives a chat that names none, and the server set for OpenAI's own (None: OpenAI itself)."""
    home = Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        config = tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        config = {}

    def table(*names: str) -> dict[str, Any]:
        found = config
        for name in names:
            found = found.get(name) if isinstance(found, dict) else None
        return found if isinstance(found, dict) else {}
    provider = table("profiles", str(config.get("profile"))).get("model_provider") or config.get("model_provider") or "openai"
    base = config.get("openai_base_url") or table("model_providers", "openai").get("base_url") or os.environ.get("OPENAI_BASE_URL")
    return str(provider), base or None


def _claude_nearby() -> bool:
    """Whether Claude Code is set to a model server on this PC or its network."""
    return _nearby(_claude_server())


def _claude_server() -> Any:
    """The model server Claude Code is set to, or None for Anthropic itself."""
    folder = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    try:
        saved = json.loads((folder / "settings.json").read_text(encoding="utf-8-sig")).get("env") or {}
        url = saved.get("ANTHROPIC_BASE_URL")
    except (OSError, ValueError, AttributeError):
        url = None
    return url or os.environ.get("ANTHROPIC_BASE_URL") or None


def _spoken(items: Iterable[Any]) -> tuple[list[str], bool]:
    """The model each answer in these items names, and whether the newest request has no named answer yet."""
    kept = getattr(items, "derived", None)  # Story's published history: an unchanged poll never walks it again
    if isinstance(kept, dict) and "spoken" in kept:
        return kept["spoken"]
    labels, open_request = [], False
    for item in items or ():
        if not isinstance(item, dict):
            continue
        data = item.get("data") if isinstance(item.get("data"), dict) else {}
        if item.get("kind") == "user":
            open_request = True
        if item.get("kind") != "assistant":
            continue
        model = str(data.get("model") or "")
        if model.startswith("<"):  # Claude Code's own "<synthetic>" notes are nobody's model
            continue
        if data.get("runtime") or data.get("provider"):
            labels.append(f"{data.get('runtime') or ''}|{data.get('provider') or ''}|{model}")
            open_request = False
        elif model:
            labels.append(model)
            open_request = False
    labels = list(dict.fromkeys(labels))
    if isinstance(kept, dict):
        kept["spoken"] = labels, open_request
    return labels, open_request


def _ids(session_id: str) -> list[str]:
    """Every id this chat's runs can be saved under: a Kimi or Grok chat is also a chat of Neyvia's own store."""
    from .connected_sessions.registry import chat_names
    return sorted({session_id, *(name for name in chat_names(session_id) if ":" in name)})


def _recorded(root: Any, session_id: str, app: str) -> list[str]:
    """Every model this chat's saved runs used. A chat that changed models keeps no other full list."""
    from .ui_command_bus import state_root
    root = state_root(Path(root))  # a tool of a chat may only know the chat's own folder
    labels: list[str] = []
    path = Path(root) / ".agent_control" / "connected_chats.sqlite3"
    if session_id and path.is_file():
        try:
            with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
                names = _ids(session_id)
                for row in db.execute("SELECT DISTINCT coalesce(json_extract(data,'$.model'), json_extract(data,'$.startOptions.model')) "
                                      f"FROM connected_session_runs WHERE session_key IN ({','.join('?' * len(names))})", names):
                    if row[0]:
                        labels.append(str(row[0]))
        except sqlite3.Error:
            pass
    if app == "neyvia":
        labels += _native_turns(root, session_id)
    if app == "opencode":
        from .connected_sessions.opencode_history import providers_used
        labels += [name + "/" for name in providers_used(session_id)]
    return labels


def _native_turns(root: Any, session_id: str) -> list[str]:
    """The routes a Neyvia chat's saved turns name. Reading them opens each turn's whole receipt, so the answer is kept
    until the chat has another turn."""
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(session_id)
    path = Path(root) / ".agent_control" / "crashproof.sqlite3"
    if not parsed or not path.is_file():
        return []
    try:
        with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
            stamp = tuple(db.execute("SELECT count(*), max(created_at) FROM conversation_turns WHERE conversation_id=?", (parsed[2],)).fetchone())
            kept = _turns.get((str(path), parsed[2]))
            if kept and kept[0] == stamp:
                return kept[1]
            rows = db.execute("SELECT DISTINCT json_extract(metadata_json, '$.runtimeResult.runtime'), "
                              "json_extract(metadata_json, '$.runtimeResult.route.provider'), "
                              "json_extract(metadata_json, '$.runtimeResult.route.model') FROM conversation_turns "
                              "WHERE conversation_id=? AND json_extract(metadata_json, '$.runtimeResult.runtime') IS NOT NULL", (parsed[2],)).fetchall()
    except sqlite3.Error:
        return []
    labels = ["|".join(str(part or "") for part in row) for row in rows]
    if len(_turns) > 500:
        _turns.clear()
    _turns[(str(path), parsed[2])] = (stamp, labels)
    return labels


def _outside_program(root: Any, session_id: str) -> str:
    """The program of a chat that only reports to Neyvia: one the person started themselves, with Neyvia's add-on in it."""
    from .connected_sessions.registry import parse_session_id
    from .ui_command_bus import state_root
    parsed = parse_session_id(session_id)
    path = state_root(Path(root)) / ".agent_control" / "crashproof.sqlite3"
    if not parsed or not parsed[2].startswith("mod_") or not path.is_file():
        return ""
    try:
        with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
            row = db.execute("SELECT json_extract(metadata_json, '$.externalPack.harness') FROM conversations WHERE conversation_id=?", (parsed[2],)).fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0] or "") if row else ""


def app_of(session_id: Any) -> str:
    from .connected_sessions.registry import parse_session_id
    parsed = parse_session_id(str(session_id or ""))
    return parsed[0] if parsed else ""


def places(root: Any, session_id: str = "", *, app: str = "", models: Iterable[Any] = (), provider: str = "",
           items: Iterable[Any] = ()) -> set[str]:
    """Every place this chat's turns ran: "local", companies, and "" for a turn that cannot be placed."""
    app = app or app_of(session_id)
    current = [str(model) for model in models if model]
    spoken, open_request = _spoken(items)
    spoken = [*spoken, *_recorded(root, session_id, app)]
    unnamed = False
    if app == "codex":
        usual, nearby = _codex_setup() if not provider or not (current or spoken) else (provider, False)
        provider = provider or usual  # a chat that has only begun does not say yet
        unnamed = nearby and not (current or spoken)
    elif app == "claude-code" and not any("claude" in label.lower() for label in [*current, *spoken]):
        unnamed = _claude_nearby()  # "sonnet" is whatever the server there calls by that name
    found = {place(label, app, provider) for label in current}
    found |= {place(label, app) for label in spoken}
    if unnamed:
        found.add(UNKNOWN)
    if app not in _COMPANIES and open_request and not current:
        found.add(UNKNOWN)  # the newest request may be with any model, also one on this PC
    if provider or not found:
        found.add(place("", app, provider))
    return found


def _settings(root: Any, what: str = "sharing") -> tuple[dict[str, Any], bool]:
    """The saved settings and whether this installation already ran with ``what`` before the choice existed (read only)."""
    from .ui_command_bus import earlier_installation_in, state_root
    path = state_root(Path(root)) / ".agent_control" / "ui_commands.sqlite3"
    if not path.exists():
        return {}, False
    try:
        with closing(sqlite3.connect(database_address(path), uri=True, timeout=5)) as db:
            earlier = earlier_installation_in(db, what)
            row = db.execute("SELECT value FROM state WHERE key='settings'").fetchone()
        saved = json.loads(row[0]) if row else {}
        return (saved, earlier) if isinstance(saved, dict) else ({}, False)
    except (sqlite3.Error, ValueError):
        return {}, False


def stays_here(root: Any, session_id: str = "", **chat: Any) -> bool:
    """Whether what was said in this chat may only be read by a model on this PC: the person keeps everything here, or
    any turn of the chat ran on this PC or cannot be placed. ``chat`` is what ``places`` takes."""
    return rules(root)[0] or not places(root, session_id, **chat).isdisjoint({LOCAL, UNKNOWN})


def other_companies(root: Any) -> bool:
    """Whether a chat with one company's model may go to another company's model (the setting ``otherCompanyModels``;
    never while everything is kept on this PC)."""
    saved, earlier = _settings(root)
    return _shared(saved, earlier)


def rules(root: Any) -> tuple[bool, bool]:
    """What the person chose: everything stays on this PC, and chats may go to another company. A chat that was kept is
    looked at again when either changes."""
    saved, earlier = _settings(root)
    return saved.get("localOnly") is True, _shared(saved, earlier)


def recaps_by_themselves(root: Any) -> bool:
    """Whether recaps are written for chats nobody opened (the setting ``storyRecaps``)."""
    saved, earlier = _settings(root, "recaps")
    value = saved.get("storyRecaps")
    return value if isinstance(value, bool) else earlier


def _shared(saved: dict[str, Any], earlier: bool) -> bool:
    value = saved.get("otherCompanyModels")
    return saved.get("localOnly") is not True and (value if isinstance(value, bool) else earlier)


def held_back(root: Any, receiver: str, session_id: str = "", *, app: str = "", models: Iterable[Any] = (),
              provider: str = "", items: Iterable[Any] = ()) -> str:
    """Why this chat may not be sent to ``receiver`` ("openai", "anthropic", ...), in one plain sentence; "" when it may."""
    if receiver == LOCAL:
        return ""  # a model on this PC may read every chat
    to = NAMES.get(receiver, receiver or "another company")
    saved, earlier = _settings(root)
    if saved.get("localOnly") is True:
        return f"Everything is kept on this PC, so this chat was not sent to {to}."
    found = places(root, session_id, app=app, models=models, provider=provider, items=items)
    if session_id and not items and _file_models(root, session_id):
        found |= places_now(root, session_id)  # only its id is known here: its own file says more than the turns run by Neyvia
    kind = _kept_kind(receiver, found, _shared(saved, earlier))
    if kind == "local":
        return f"This chat uses a model on this PC, so it was not sent to {to}."
    if kind == "unplaced":
        return f"Neyvia cannot tell where this chat's model runs, so it was not sent to {to}."
    if not kind:
        return ""
    others = sorted(found - {receiver})
    return f"This chat is with {' and '.join(NAMES.get(name, name) for name in others)}, and sending chats to another company is off, so it was not sent to {to}."


def _kept_kind(receiver: str, found: set[str], shared: bool) -> str:
    """Which part of the rule keeps a chat with turns in ``found`` from this company's model; "" when it may read it."""
    if LOCAL in found:
        return "local"
    if UNKNOWN in found:
        return "unplaced"
    return "company" if found - {receiver} and not shared else ""


# ---- what one model may read of the other chats: the chats as they are saved now, however their turns were started ------

_files: dict[tuple[str, str], dict[str, Any]] = {}  # (state folder, chat) -> what its own file said, and how far it was read
_listed: dict[str, tuple[dict[str, Path], dict[str, float]]] = {}  # a folder of chat files -> them by chat, and when a chat had none
_NAMED = re.compile(rb'"model"\s*:\s*"([^"]*)"')


def _chat_files(app: str, wanted: set[str]) -> dict[str, Path]:
    """The files Codex or Claude Code itself keeps of its chats, by chat. The folders are listed once for all chats asked
    for the first time, and again for one that had no file ten seconds ago."""
    from .external_chat_inventory import _paths
    base = _paths(None).get(app)
    if base is None:
        return {}
    files, missing = _listed.get(str(base), ({}, {}))
    now = time.monotonic()
    if any(now - missing.get(chat, float("-inf")) > 10 for chat in wanted - files.keys()):
        files = {}
        if app == "claude-code":
            for path in base.glob("*/*.jsonl"):
                files[path.stem] = path
        else:
            for folder in ("archived_sessions", "sessions-archive", "sessions"):
                for path in (base.parent / folder).rglob("rollout-*.jsonl"):
                    files[path.stem[-36:]] = path
        _listed[str(base)] = files, {chat: now for chat in {*wanted, *missing} - files.keys()}
    return files


def _said_in(app: str, path: Path, row: dict[str, Any]) -> None:
    """Add to ``row`` every model the file names from where it was read last. Only answers count, not a tool's input."""
    said, known = row["said"], {name.encode() for _provider, name in row["said"]}
    with path.open("rb") as stream:
        stream.seek(row["offset"])
        for line in stream:
            if line.endswith(b"\n"):  # else it is still being written: read again next time
                row["offset"] += len(line)
            if app == "codex":
                if b'"turn_context"' not in line and b'"session_meta"' not in line:
                    continue
            elif known.issuperset(_NAMED.findall(line)):
                continue
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if not isinstance(data, dict):
                continue
            part = data.get("payload" if app == "codex" else "message")
            part = part if isinstance(part, dict) else {}
            if app == "codex":
                row["provider"] = str(part.get("model_provider") or row["provider"])
                model = str(part.get("model") or "") if data.get("type") == "turn_context" else ""
            else:
                model = str(part.get("model") or "") if data.get("type") == "assistant" else ""
            if model and not model.startswith("<") and [row["provider"], model] not in said:
                said.append([row["provider"], model])
                known.add(model.encode())


def _file_models(root: Any, session_id: str) -> list[list[str]]:
    """[provider, model] of every answer the chat's own Codex or Claude Code file names. The file only grows, so just what
    was added since the last look is read, by whichever program of Neyvia looks (``chat_models.sqlite3``)."""
    from .connected_sessions.registry import parse_session_id
    from .ui_command_bus import state_root
    parsed = parse_session_id(session_id)
    if not parsed or parsed[0] not in ("codex", "claude-code"):
        return []
    folder = state_root(Path(root)) / ".agent_control"
    kept, key = folder / "chat_models.sqlite3", (str(folder), session_id)
    from .state_recovery import look_again, shows_damage, sound
    try:
        sound(kept, folder)  # only what the files say: they are read again
    except (sqlite3.Error, OSError):
        pass
    row = _files.get(key)
    try:
        if row is None and (str(folder), "") not in _files and kept.is_file():
            _files[str(folder), ""] = {}  # what was kept is loaded once: every other chat was not looked at yet
            with closing(sqlite3.connect(database_address(kept.resolve()), uri=True, timeout=2)) as db:
                for name, saved in db.execute("SELECT chat, data FROM models"):
                    _files.setdefault((str(folder), name), json.loads(saved))
            row = _files.get(key)
    except (sqlite3.Error, ValueError):
        pass
    row = dict(row or {"path": "", "size": -1, "mtime": 0, "offset": 0, "provider": "", "said": []})
    try:
        path = Path(row["path"])
        if not row["path"] or not path.is_file():
            path = _chat_files(parsed[0], {parsed[2]}).get(parsed[2])
            if path is not None and not path.is_file():  # moved since the folders were listed: archived, or taken back
                _listed.clear()
                path = _chat_files(parsed[0], {parsed[2]}).get(parsed[2])
            if path is None or not path.is_file():
                return row["said"]  # deleted since: what it said before still counts
        now = path.stat()
        if (str(path), now.st_size, now.st_mtime_ns) == (row["path"], row["size"], row["mtime"]):
            return row["said"]
        row["said"] = list(row["said"])
        if str(path) != row["path"] or now.st_size < row["offset"]:
            row["offset"] = 0  # another file, or written anew: what the chat used before still counts
        _said_in(parsed[0], path, row)
        row.update(path=str(path), size=now.st_size, mtime=now.st_mtime_ns)
    except OSError:
        return [*row["said"], ["", "?"]]  # there, but it cannot be read: nobody knows what it holds
    if not row["said"] and row["provider"]:
        row["said"] = [[row["provider"], ""]]
    if len(_files) > 5000:
        _files.clear()
    _files[key] = row
    try:
        if folder.is_dir():
            with closing(sqlite3.connect(kept, timeout=2)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS models (chat TEXT PRIMARY KEY, data TEXT NOT NULL)")
                db.execute("INSERT OR REPLACE INTO models VALUES (?, ?)", (session_id, json.dumps(row)))
    except (sqlite3.Error, OSError) as error:
        if shows_damage(error):
            look_again(kept)
        # the next look reads the file again
    return row["said"]


def places_now(root: Any, session_id: str) -> set[str]:
    """``places`` of a chat that somebody else asks about, from everything saved of it. A chat of which nothing says where
    it ran cannot be placed."""
    app = app_of(session_id)
    if app not in ("codex", "claude-code"):
        outside = _outside_program(root, session_id)
        return places(root, app=outside) if outside else places(root, session_id)
    said = _file_models(root, session_id)
    if not said and not _recorded(root, session_id, app):
        return {UNKNOWN}
    return places(root, session_id, provider=said[-1][0] if said else "", items=[
        {"kind": "assistant", "data": {"provider": provider, "model": model}} for provider, model in said])


def kept_from(root: Any, receiver: str, chats: Iterable[str]) -> dict[str, str]:
    """For each of these chats which part of the rule keeps it from the model that reads: "here" (everything stays on this
    PC), "local", "unplaced" or "company"; "" when the model may read it."""
    if receiver == LOCAL:
        return dict.fromkeys(chats, "")
    from .connected_sessions.registry import parse_session_id
    only_here, shared = rules(root)
    chats = set(chats)
    for app in () if only_here else ("codex", "claude-code"):
        if wanted := {parsed[2] for parsed in map(parse_session_id, chats) if parsed and parsed[0] == app}:
            _chat_files(app, wanted)
    return {chat: "here" if only_here else _kept_kind(receiver, places_now(root, chat), shared) for chat in chats}


def _own_connection(root: Any, app: str, provider: str) -> dict[str, Any]:
    """The connection the person saved for this program (Connection settings): its own address and model, if any."""
    if app in ("", "codex", "opencode"):
        return {}  # these are never started with one
    from .harness_registry import resolve_harness_profile
    from .ui_command_bus import state_root
    saved = resolve_harness_profile(state_root(Path(root)), app) or {}
    if app == "neyvia-agent" and str(saved.get("providerId") or "").lower() != provider.lower():
        return {}  # Neyvia's own agent uses it only for the provider it names
    return saved


def reader(root: Any, label: Any, app: str = "") -> str:
    """Where the model runs that is given a text now: "local", a company, or "" when that cannot be told, which reads as
    little as a company nobody named. ``label`` and ``app`` are what ``place`` takes."""
    label = str(label or "")
    parts = label.split("|")
    if len(parts) == 3:
        app = parts[0] or app
        if app == "claude-code":
            label = parts[2]  # its own name would hide that it is set to a server nearby
        elif parts[1] == "local":
            from .local_models import true_route
            label = true_route(root, label)
    set_up = _own_connection(root, app, parts[1] if len(parts) == 3 else "")
    if _nearby(set_up.get("baseUrl")):
        return UNKNOWN  # a server here passes it on, and nobody says to whom
    if set_up.get("model") and label.rsplit("|", 1)[-1].strip().lower() in {"", *_NO_NAME}:
        label = "|".join([*label.split("|")[:-1], str(set_up["model"])])
    found = places(root, app=app, models=[label])
    return found.pop() if len(found) == 1 else UNKNOWN


def reader_in(root: Any, session_id: str) -> str:
    """``reader`` for the agent that answers in this chat now."""
    from .harness_mod_sessions import shown_id
    from .ui_command_bus import state_root
    session_id = shown_id(session_id)  # an outside chat also has the id it reports under
    app = app_of(session_id)
    if app in ("codex", "claude-code"):
        said = _file_models(root, session_id)
        if said:
            found = places_now(root, session_id)
            return found.pop() if len(found) == 1 else UNKNOWN
    path = state_root(Path(root)) / ".agent_control" / "connected_chats.sqlite3"
    label = ""
    if session_id and path.is_file():
        try:
            with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
                names = _ids(session_id)
                row = db.execute("SELECT coalesce(json_extract(data,'$.model'), json_extract(data,'$.startOptions.model')) "
                                 f"FROM connected_session_runs WHERE session_key IN ({','.join('?' * len(names))}) "
                                 "ORDER BY state IN ('running','waiting_approval','waiting_input') DESC, rowid DESC LIMIT 1",
                                 names).fetchone()
            label = str(row[0] or "") if row else ""
        except sqlite3.Error:
            pass
    if not label and app == "neyvia":
        app = _outside_program(root, session_id)
    if not label and app in ("", "neyvia", "opencode"):
        return UNKNOWN
    return reader(root, label, app)


def asking_reader(root: Any, chat: dict[str, str] | None = None) -> str:
    """``reader`` for the agent that is calling a tool right now (``chat``, or the one ``asking_chat`` finds). A caller
    nothing names reads as little as a company nobody named."""
    chat = asking_chat(root) if chat is None else chat
    if chat.get("provider") == LOCAL:
        return LOCAL
    if chat.get("session_id"):
        return reader_in(root, chat["session_id"])
    if chat.get("models"):  # a chat that begins now: its first turn says its model
        return reader(root, chat["models"][-1], chat.get("app") or "")
    return reader(root, "", chat["app"]) if chat.get("app") else UNKNOWN


_ASKED: ContextVar[dict[str, str]] = ContextVar("chat_sharing_asked", default={})  # the chat a background thread works for
_KEPT = "NEYVIA_KEPT_HERE"  # set for a program of Neyvia's own whose work may not reach a company's model: why


def asking_chat(root: Any) -> dict[str, str]:
    """What this PC itself knows of the chat whose agent is calling a tool right now, for ``held_back``; {} when nothing
    names it. Never read from the tool's arguments."""
    from .chat_work import CALLER_CHAT
    from .connected_sessions.registry import make_session_id, parse_session_id
    from .native_spawn_contracts import SPAWN_PARENT
    if os.environ.get("NEYVIA_LOCAL_SERVER"):  # set for a turn that Neyvia runs on a model on this PC
        return {"provider": "local"}
    if _ASKED.get():  # work begun for one chat stays that chat's, whoever goes on with it
        return _ASKED.get()
    caller = str(CALLER_CHAT.get() or "")
    if caller:
        from .connected_sessions.claude_items import session_identity
        return {"session_id": caller if parse_session_id(caller) else session_identity(caller)}
    scope = str(SPAWN_PARENT.get() or os.environ.get("NEYVIA_PROOF_CONVERSATION_ID") or "")
    if not scope or parse_session_id(scope):
        return {"session_id": scope} if scope else {}
    if scope.startswith("codex-run:"):
        return _first_turn(root, scope.removeprefix("codex-run:"))
    if scope.startswith("claude-"):
        return {"app": "claude-code"}
    if ":" in scope:
        return {}  # the person's own page, or a program: no chat
    from .external_chat_inventory import _host
    return {"session_id": make_session_id("neyvia", _host()["deviceId"], scope)}


def _first_turn(root: Any, run: str) -> dict[str, Any]:
    """A new Codex chat has no id yet when its tools start. Its run knows the chat it became, and until then its model."""
    from .connected_sessions.registry import parse_session_id
    from .ui_command_bus import state_root
    path = state_root(Path(root)) / ".agent_control" / "connected_chats.sqlite3"
    row = None
    if path.is_file():
        try:
            with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
                row = db.execute("SELECT session_key, coalesce(json_extract(data,'$.model'), json_extract(data,'$.startOptions.model')) "
                                 "FROM connected_session_runs WHERE run_id=?", (run,)).fetchone()
        except sqlite3.Error:
            pass
    name, model = row or ("", "")
    parsed = parse_session_id(name)
    if parsed and not parsed[2].startswith("pending:"):
        return {"session_id": str(name)}
    return {"app": "codex", **({"models": [str(model)]} if model else {})}


def chat_of(root: Any, session_id: Any = "") -> dict[str, str]:
    """``asking_chat`` to keep with a plan or a workflow, so that it still knows its chat after a restart. Where nothing
    names the caller (the person's own page), it is the chat the work belongs to."""
    from .connected_sessions.registry import parse_session_id
    return asking_chat(root) or ({"session_id": str(session_id)} if parse_session_id(str(session_id or "")) else {})


def for_this_chat(root: Any, work: Callable[..., Any], chat: dict[str, str] | None = None) -> Callable[..., Any]:
    """``work`` to run in a thread of its own, which would not know which chat asked. It learns only that, and only for
    the questions here: no permission of the chat goes along. ``chat`` is what ``chat_of`` said when the work began."""
    chat = chat or asking_chat(root)

    def run(*args: Any, **kwargs: Any) -> Any:
        token = _ASKED.set(chat)
        try:
            return work(*args, **kwargs)
        finally:
            _ASKED.reset(token)
    return run


def turn_begins(run: dict[str, Any], model: Any) -> Callable[[], None]:
    """From here until the returned call, this thread puts together what the turn's model gets (saved notes, earlier work),
    so the questions here are about the chat of that turn."""
    chat = {"session_id": str(run["sessionId"])} if run.get("sessionId") else \
        {"app": str(run.get("app") or ""), **({"models": [str(model)]} if model else {})}
    token = _ASKED.set(chat)
    return lambda: _ASKED.reset(token)


def held_back_for(root: Any, receiver: str, chat: dict[str, Any] | None = None) -> str:
    """``held_back`` for a question an agent asks (``chat``, or the one ``asking_chat`` finds). An agent nothing names,
    such as one in the person's own terminal, goes on only where sharing is on."""
    chat = asking_chat(root) if chat is None else chat
    return held_back(root, receiver, **chat) if chat or not other_companies(root) else ""


def last_look(root: Any, receiver: str) -> str:
    """``held_back`` where a company's model is started for whoever calls. An agent's own question follows its chat. Work
    in the background has asked for its chat before; here only "Keep everything on this PC" still stops it."""
    chat = asking_chat(root)
    if chat or rules(root)[0]:
        return held_back(root, receiver, **chat)
    return ""


def _now_with(root: Any, chat: dict[str, Any], app: str) -> str:
    """The model this chat is with now, which has read all of it; "" when nothing recorded one. An earlier model of the
    chat has not read what came later."""
    from .native_spawn_contracts import native_chat_model
    from .ui_command_bus import state_root
    now = next((str(model) for model in chat.get("models") or () if model), "")
    path = state_root(Path(root)) / ".agent_control" / "connected_chats.sqlite3"
    if not now and chat.get("session_id") and path.is_file():
        try:
            with closing(sqlite3.connect(database_address(path.resolve()), uri=True, timeout=2)) as db:
                row = db.execute("SELECT coalesce(json_extract(data,'$.model'), json_extract(data,'$.startOptions.model')) AS model "
                                 "FROM connected_session_runs WHERE session_key=? AND model IS NOT NULL ORDER BY rowid DESC LIMIT 1",
                                 (chat["session_id"],)).fetchone()
            now = str(row[0]) if row else ""
        except sqlite3.Error:
            pass
    return str(native_chat_model(now) if app == "neyvia" and now else now).strip().casefold()


def held_back_from(root: Any, chat: dict[str, Any], app: str, model: Any = "") -> str:
    """``held_back`` for handing work of this chat to another agent: the program and the model it would run with."""
    if app == "neyvia":
        from .connected_sessions.neyvia_options import other_route
        from .native_spawn_contracts import native_chat_model
        from .local_models import true_route
        model = true_route(root, native_chat_model(model or other_route(root)))  # without a model: where a new Neyvia chat goes on this computer
    goes_to = places(root, app=app, models=[model] if model else [])
    same = app == (chat.get("app") or app_of(chat.get("session_id"))) and not rules(root)[0]
    if same and UNKNOWN in goes_to and (not model or app == "claude-code" or _now_with(root, chat, app) == str(model).strip().casefold()):
        here = places(root, **chat)
        if UNKNOWN in here and LOCAL not in here:
            # The same program with its usual model or the one this chat is with now, or Claude Code on the server it is
            # set to: where this chat already is.
            goes_to = set() if app == "claude-code" else goes_to - {UNKNOWN}
    return next((why for company in sorted(goes_to) if (why := held_back(root, company, **chat))), "")


def kept_here_env(held: str) -> dict[str, str]:
    """The environment that tells a program of Neyvia's own why its work may not be sent; ``held`` is ``last_look``'s.
    A program that was told so itself passes it on."""
    return {**os.environ, **({_KEPT: held} if held else {})}


def kept_here() -> str:
    """In such a program: why nothing may be sent, or ""."""
    return os.environ.get(_KEPT, "")


def clean(value: Any) -> Any:
    """The same value with passwords, keys and tokens taken out of every text in it."""
    from .task_memory import _SECRET_KEY, strip_secrets
    if isinstance(value, str):
        return strip_secrets(value)
    if isinstance(value, dict):
        return {key: "[REDACTED]" if isinstance(item, str) and item and _SECRET_KEY.search(str(key)) else clean(item)
                for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(item) for item in value]
    return value
