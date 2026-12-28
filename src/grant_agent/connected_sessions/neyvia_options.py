"""What Neyvia offers for a chat: runtimes, models and permission modes.

The rows mirror the classic composer's pickers (``harness_registry.runtime_picker_choices``, the
Codex model catalog, the OpenCode Go and managed-CLI model lists) and the rules in
``send_agent_chat_command``, so the redesigned composer offers exactly what a send can honour.

A model row's ``id`` is ``<runtime>|<provider>|<model>``. ``TurnOptions`` has no runtime field, so
this one string carries the whole route; a bare model id is accepted too and keeps the session's
runtime and provider.
"""
from __future__ import annotations

import os
import re
import shutil
import time
from datetime import datetime
from pathlib import Path
from typing import Any

NATIVE_RUNTIME = "neyvia-agent"
DEFAULT_PERMISSION_MODE = "read-only"

# Order of the runtime picker: Native first, then the harnesses people reach for most.
_RUNTIME_ORDER = ("neyvia-agent", "codex", "claude-code", "hermes", "opencode", "grok-build", "kimi-code",
                  "openclaw", "cursor")
_MODES = (
    ("read-only", "Read only", "Inspect the conversation without local actions."),
    ("workspace", "Workspace", "Use the selected harness's workspace editing mode and supported workspace tools."),
    ("full-access", "Full access", "Allow the selected harness to run commands without local approval prompts. "
     "Commands can access this computer, its files, and network. The workspace is the default working "
     "directory, not a sandbox. Local screen control uses only the agent desktop, subject to the project choice. "
     "Your desktop stays private; external actions keep their approval rules."),
)
# Permission modes each runtime honours; any other mode is downgraded to read-only by the backend.
_WORKSPACE_MODE_RUNTIMES = frozenset({NATIVE_RUNTIME, "codex", "claude-code"})
_FULL_ACCESS_RUNTIMES = _WORKSPACE_MODE_RUNTIMES | {"hermes"}
_WORDS = {"gpt": "GPT", "glm": "GLM", "deepseek": "DeepSeek", "kimi": "Kimi", "longcat": "LongCat", "mimo": "MiMo",
          "minimax": "MiniMax", "qwen": "Qwen", "grok": "Grok"}


def normalize_runtime(value: Any) -> str:
    return str(value or "").strip().lower().replace("_", "-")


def is_native(runtime: Any) -> bool:
    return normalize_runtime(runtime) in {NATIVE_RUNTIME, "neyvia", "own"}


def route_id(runtime: str, provider: str, model: str) -> str:
    return f"{runtime}|{provider}|{model}"


def parse_route_id(value: Any) -> tuple[str, str, str] | None:
    parts = str(value or "").split("|")
    return (parts[0].strip(), parts[1].strip(), parts[2].strip()) if len(parts) == 3 and parts[0].strip() else None


def model_label(model: str, catalog_label: str = "") -> str:
    """A human model name: 'gpt-5.6-sol' -> 'GPT-5.6 Sol', 'deepseek-v4.1-flash' -> 'DeepSeek V4.1 Flash'."""
    if " " in catalog_label.strip():
        return catalog_label.strip()  # the catalog already spells it for people
    tokens = []
    for token in (token for token in re.split(r"-", model.split("/")[-1]) if token):
        if token.isdigit() and len(token) <= 3 and tokens and re.fullmatch(r"\d{1,3}(\.\d{1,3})*", tokens[-1]):
            tokens[-1] += "." + token  # 'claude-opus-5-5' is Opus 5.5, not "5 5"
        else:
            tokens.append(token)
    if not tokens:
        return model
    if tokens[0].lower() == "gpt" and len(tokens) > 1:
        rest = " ".join(word.capitalize() for word in tokens[2:])
        return f"GPT-{tokens[1]}" + (f" {rest}" if rest else "")
    return " ".join(_WORDS.get(token.lower()) or token[:1].upper() + token[1:] for token in tokens)


def runtime_permission_modes(runtime: str) -> list[str]:
    runtime = normalize_runtime(runtime)
    return [mode for mode, _, _ in _MODES
            if mode == "read-only"
            or (mode == "workspace" and runtime in _WORKSPACE_MODE_RUNTIMES)
            or (mode == "full-access" and runtime in _FULL_ACCESS_RUNTIMES)]


def permission_mode_rows() -> list[dict[str, Any]]:
    return [{"id": mode, "label": label, "description": text} for mode, label, text in _MODES]


def runtime_rows() -> list[dict[str, Any]]:
    from ..harness_registry import runtime_picker_choices

    choices = {row["value"]: row for row in runtime_picker_choices() if not row.get("securityOnly")}
    ordered = [name for name in _RUNTIME_ORDER if name in choices] + sorted(set(choices) - set(_RUNTIME_ORDER))
    return [{"id": name, "label": choices[name].get("label") or name,
             "category": "native" if name == NATIVE_RUNTIME else "hybrid",
             "defaultModel": choices[name].get("defaultModel") or None,
             "permissionModes": runtime_permission_modes(name)} for name in ordered]


def refresh_loaded_models(root: Path) -> None:
    """Share the chat adapters' read-only lists. Opening the picker must not launch unconnected agents."""
    from .broker import loaded_broker
    from .registry import parallel

    broker = loaded_broker(root)
    if broker:
        calls = {}
        for app in ("codex", "claude-code"):
            adapter = broker.registry.loaded(app)
            if callable(getattr(adapter, "model_options", None)) and adapter.available()[0]:
                calls[app] = adapter.model_options
        # A slow provider can finish in the background. Its previous complete result stays usable.
        if calls:
            parallel(calls, timeout=3.0, guard=f"picker:{root}")


def _connected_models(root: Path, app: str) -> list[dict[str, Any]] | None:
    from .broker import loaded_broker

    broker = loaded_broker(root)
    adapter = broker.registry.loaded(app) if broker else None
    read = getattr(adapter, "cached_model_options", None)
    return read() if read else None


def _codex_models(root: Path) -> list[dict[str, Any]]:
    from ..model_catalog import build_model_catalog

    live = _connected_models(root, "codex")
    if live is not None:
        return [{"model": item["id"], "label": model_label(item["id"], item["label"]),
                 "efforts": [effort for effort in item["efforts"] if effort != "ultra"],
                 "defaultEffort": item.get("defaultEffort")} for item in live]
    rows = []
    for item in build_model_catalog(root).get("selectableModels") or []:
        efforts = [effort for effort in item.get("reasoningEfforts") or [] if effort != "ultra"]
        rows.append({"model": item["id"], "label": model_label(item["id"], str(item.get("label") or "")),
                     "efforts": efforts, "defaultEffort": item.get("defaultReasoningEffort") or None})
    return rows


def native_default(root: Path, rows: list[dict[str, Any]] | None = None) -> str:
    """Neyvia Native's default model: its configured floor, moved up to the newest of the same tier the Codex list offers."""
    from ..model_catalog import newest_of_tier

    floor = next((row["defaultModel"] for row in runtime_rows() if row["id"] == NATIVE_RUNTIME), "") or ""
    offered = [row["model"] for row in rows if row.get("provider") == "openai-codex"] if rows is not None \
        else [row["model"] for row in _codex_models(root)]
    chosen = newest_of_tier(floor, offered)
    # An account whose list lacks it gets the first model it has, the one the picker shows: never one the person did not see.
    return chosen if chosen in offered or not offered else offered[0]


def _go_models() -> list[dict[str, Any]]:
    from ..opencode_go_models import OPENCODE_GO_MODEL_IDS
    from ..reasoning_capabilities import model_reasoning_capability

    rows = []
    for model in OPENCODE_GO_MODEL_IDS:
        if model.startswith(("minimax-", "qwen")):
            continue  # Neyvia Native cannot drive these; they need the OpenCode or a custom connection
        capability = model_reasoning_capability("opencode-go", model)
        efforts = list(capability["supportedEfforts"]) if capability.get("status") == "documented" else []
        rows.append({"model": model, "label": model_label(model), "efforts": efforts, "defaultEffort": None})
    return rows


def _plain_models(models: tuple[str, ...]) -> list[dict[str, Any]]:
    return [{"model": model, "label": model_label(model), "efforts": [], "defaultEffort": None} for model in models]


def _claude_models(root: Path) -> list[dict[str, Any]]:
    from ..runtimes.managed_cli import CLAUDE_AGENT_MODEL_ALIASES, normalize_managed_cli_model

    live = _connected_models(root, "claude-code")
    if live is None:
        return _plain_models(tuple(CLAUDE_AGENT_MODEL_ALIASES))
    rows = []
    for item in live:
        try:
            model = normalize_managed_cli_model("claude-code", item["id"])
        except ValueError:
            continue  # Some CLI-only aliases cannot be sent by the managed harness.
        if model == item["id"]:
            rows.append({"model": model, "label": item["label"], "efforts": [], "defaultEffort": None,
                         **({"resolvedModel": item["resolvedModel"]} if item.get("resolvedModel") else {})})
    return rows


def model_rows(root: Path) -> list[dict[str, Any]]:
    """Every (runtime, provider, model) route the composer can pick, in picker order."""
    from ..runtimes.managed_cli import KIMI_CODE_MODEL_IDS

    codex = _codex_models(root)
    from ..gemini_google import model_rows as gemini_models  # only what Google listed for this PC's sign-in or key
    from ..local_models import REMOTE, model_rows as local_models  # what Ollama, LM Studio, llama.cpp or MLX hold on this computer
    served = local_models(root)
    groups = (
        (NATIVE_RUNTIME, "local", [row for row in served if not row.get("remote")]),
        (NATIVE_RUNTIME, "openai-codex", codex),
        (NATIVE_RUNTIME, "gemini", gemini_models(root)),
        (NATIVE_RUNTIME, "opencode-go", _go_models()),
        *((NATIVE_RUNTIME, provider, [row for row in served if row.get("remote") == provider]) for provider in REMOTE),
        ("codex", "openai-codex", codex),
        ("claude-code", "claude-code", _claude_models(root)),
        ("kimi-code", "kimi-code", _plain_models(tuple(KIMI_CODE_MODEL_IDS))),
        ("grok-build", "grok-build", _plain_models(("grok-4.5",))),
        ("antigravity", "antigravity", __import__("grant_agent.antigravity_acp", fromlist=["model_rows"]).model_rows(root)),
    )
    labels = {row["id"]: row["label"] for row in runtime_rows()}
    rows = []
    for runtime, provider, models in groups:
        for item in models:
            rows.append({"id": route_id(runtime, provider, item["model"]), "label": item["label"],
                         "runtime": runtime, "provider": provider, "model": item["model"],
                         "group": labels.get(runtime, runtime) + (" · OpenCode Go" if provider == "opencode-go" else
                                                                  " · Gemini" if provider == "gemini" else
                                                                  " · On this computer" if provider == "local" else
                                                                  f" · {REMOTE[provider]}" if provider in REMOTE else ""),
                         "efforts": item["efforts"], "defaultEffort": item["defaultEffort"], "default": False,
                         **({"resolvedModel": item["resolvedModel"]} if item.get("resolvedModel") else {}),
                         **({"description": item["description"]} if item.get("description") else {})})
    try:  # the measured toolbelt line each model shows where Paul picks it (model_toolbelt.py)
        from ..model_toolbelt import picker_lines, bounded_advice
        models = sorted({row["model"] for row in rows})
        state, lines = bounded_advice(lambda: picker_lines(root, models))
        for row in rows:
            row["recommendation"] = lines.get(row["model"]) if state == "ready" else None
            row["recommendationState"] = state
    except Exception:  # noqa: BLE001 - the picker never waits on the toolbelt
        pass
    return rows


# Which key also works for an agent that signs in with one account. The others take a key of many providers.
_OWN_KEYS = {"codex": ("openai-codex", "openai"), "claude-code": ("anthropic",), "kimi-code": ("kimi-code",),
             "grok-build": ("xai",), "cursor": (), "antigravity": ()}
_OWN_PROVIDER = {"codex": "openai-codex"}  # every other agent's rows name the agent itself as the provider
_SIGNED_OUT = frozenset({"needs-signin", "signed-out", "missing", "not-accepted"})
_IN_CONNECTIONS = " in Settings, Connections."
NEEDS_CHATGPT = "Needs your ChatGPT plan through Codex, or an OpenAI key. Set one up" + _IN_CONNECTIONS
_NATIVE_CHATGPT = (NATIVE_RUNTIME, "openai-codex")


def _keys_present(backend: Any, names: tuple[str, ...]) -> bool:
    try:
        return bool(names) and any(backend._fresh_provider_auth_presence(list(names)).values())
    except Exception:  # noqa: BLE001 - unreadable keys are unknown, not absent
        return True


def _codex_here() -> bool:
    from ..tool_discovery import which
    if which("codex"):
        return True
    if os.name != "nt" and not os.environ.get("NEYVIA_CODEX_CLI"):
        return False  # _codex_cli_command looks nowhere else then, and loading it takes a second
    from ..neyvia_agent import _codex_cli_command  # also a copy chosen by hand, or the one the ChatGPT app keeps on Windows
    return bool(_codex_cli_command())


def _agent_here(name: str, command: str, root: Path) -> bool:
    """Could a chat start this agent here? The same places web_backend_chat starts it from."""
    from ..runtimes.base import runtime_which
    from ..tool_discovery import which
    if runtime_which(command, root):
        return True
    if name == "codex":
        return _codex_here()
    if name == "cursor":
        return bool(which("cursor"))  # Cursor's own command starts the agent as well
    # On Windows a chat also starts Hermes inside WSL. Asking WSL can take seconds, so there it is not known to be missing.
    return name == "hermes" and os.name == "nt" and bool(which("wsl"))


def _signed_out_now(name: str, at: Any) -> bool:
    """Does a saved "not signed in" from ``at`` still count? The person may have signed in outside Neyvia since. After a day it
    is only an old reading (Connections takes Codex's again then too), and Codex's sign-in file says when it changed."""
    try:
        read = datetime.fromisoformat(str(at).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return False
    if not 0 <= time.time() - read < 86400:
        return False
    if name == "codex":
        try:
            return (Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex") / "auth.json").stat().st_mtime <= read
        except OSError:
            pass
    return True


def codex_known_missing(backend: Any) -> bool:
    """The running service can tell, and Codex is not on this computer."""
    return callable(getattr(backend, "_fresh_provider_auth_presence", None)) and not _codex_here()


def _codex_missing(backend: Any) -> bool:
    """Neyvia's own ChatGPT route cannot run here: it needs Codex on this computer, or an OpenAI key."""
    return codex_known_missing(backend) and not _keys_present(backend, ("openai",))


def openai_key_alone(root: Path, backend: Any) -> bool:
    """Neyvia's own ChatGPT models run on a saved OpenAI key here, and no Codex plan stands behind them: Codex is not on this
    computer, or not signed in. A key has no plan whose use could be read, so nothing waits for one. Only a key that is seen
    counts: keys that cannot be read now are no reason to stop looking after a plan."""
    try:
        if not backend._fresh_provider_auth_presence(["openai"]).get("openai"):
            return False
    except Exception:  # noqa: BLE001 - unreadable, or outside the running service
        return False
    if not _codex_here():
        return True
    from ..harness_connections import source_observations
    try:
        seen = source_observations(Path(root), backend).get("codex") or {}
        return str(seen.get("connectionState") or "") in _SIGNED_OUT and _signed_out_now("codex", seen.get("observedAt"))
    except Exception:  # noqa: BLE001 - unknown is not signed out
        return False


Setup = tuple[dict[tuple[str, str], str], set[tuple[str, str]]]


def setup_state(root: Path, backend: Any) -> Setup:
    """What is known about the routes' setup: (runtime, provider) -> what the person has to do first, for the routes that
    certainly cannot answer now, and the routes seen to be set up.

    Read from what is already known on this computer: nothing is started and no provider is asked. A route that
    cannot be judged is in neither, so it stays selectable."""
    if not callable(getattr(backend, "_fresh_provider_auth_presence", None)):
        return {}, set()
    try:
        return _setup_state(root, backend)
    except Exception:  # noqa: BLE001 - an unreadable state is no reason to show no models
        return {}, set()


def _setup_state(root: Path, backend: Any) -> Setup:
    from ..connections_install import installable
    from ..harness_connections import source_observations
    from ..harness_registry import HARNESS_SPECS
    from ..neyvia_connections import KEY_PROVIDERS, LABELS, _key_held, _runtime_env
    from ..tool_discovery import adopt
    from .claude_login import seen_auth
    adopt()  # a tool installed a moment ago is found
    seen = source_observations(root, backend)
    offered = {row["id"] for row in runtime_rows()} - {NATIVE_RUNTIME, "fluxio-hybrid"}
    needed: dict[tuple[str, str], str] = {}
    ready = {(NATIVE_RUNTIME, "local"), (NATIVE_RUNTIME, "gemini")}  # these are listed only once they are there
    for spec in HARNESS_SPECS:
        name = spec.harness_id
        if name not in offered:
            continue
        state, at = str((seen.get(name) or {}).get("connectionState") or ""), (seen.get(name) or {}).get("observedAt")
        if name == "claude-code" and (login := seen_auth(Path(root).resolve())):
            # the newest reading, from a chat or a check
            state, at = "signed-out" if login["kind"] == "signed-out" else "connected", login["at"]
        if state in _SIGNED_OUT and name != "antigravity" and not _signed_out_now(name, at):  # Antigravity's is read just now
            state = ""
        route, label = (name, _OWN_PROVIDER.get(name, name)), LABELS.get(name, spec.label)
        # Antigravity's own files say whether it is there; its program is not on the PATH.
        here = state != "not-installed" if name == "antigravity" else _agent_here(name, spec.command_name, root)
        if not here:
            needed[route] = f"{label} is not on this computer. {'Install it' if installable(name) else 'See how to get it'}" + _IN_CONNECTIONS
        elif state in _SIGNED_OUT and not _keys_present(backend, _OWN_KEYS.get(name, tuple(key for key, _ in KEY_PROVIDERS))):
            needed[route] = f"{label} is not {'set up' if state == 'not-accepted' else 'signed in'}. Connect it" + _IN_CONNECTIONS
        elif state in {"connected", "configured"} and name not in {"antigravity", "prime-agent"}:
            # Using Antigravity is a risk the person accepts for each choice, and Prime Agent's sign-in cannot be seen.
            ready.add(route)
    codex = needed.get(("codex", "openai-codex"), "")
    if _codex_missing(backend) or "signed in" in codex:
        needed[_NATIVE_CHATGPT] = NEEDS_CHATGPT
    if not _keys_present(backend, ("opencode-go",)) and not _key_held("opencode-go", backend, _runtime_env(root))[0]:
        needed[NATIVE_RUNTIME, "opencode-go"] = "Needs an OpenCode Go key. Add one" + _IN_CONNECTIONS
    else:
        ready.add((NATIVE_RUNTIME, "opencode-go"))
    if "not on this computer" in codex and (seen.get("codex") or {}).get("connectionState") in {"connected", "configured"}:
        ready.clear()  # it worked here and may only be gone while it updates: new chats do not move to another company for that
    return needed, ready


def route_rows(root: Path) -> list[dict[str, Any]]:
    """Every route the picker shows: ``model_rows``, and one row for each runtime without a model list, on its own default."""
    rows = model_rows(root)
    for runtime in runtime_rows():
        if not any(row["runtime"] == runtime["id"] for row in rows):
            model = runtime.get("defaultModel") or "provider-selected"
            rows.append({"id": route_id(runtime["id"], runtime["id"], model), "label": "Configured default model", "runtime": runtime["id"],
                         "provider": runtime["id"], "model": model, "group": runtime["label"], "efforts": [],
                         "defaultEffort": None, "default": False})
    return rows


def start_route(root: Path, backend: Any, rows: list[dict[str, Any]] | None = None,
                setup: Setup | None = None) -> tuple[str, str, str]:
    """(runtime, provider, model) of a new chat that names no model: Neyvia's own default. Only when that has nothing to
    run on (no OpenAI key, and Codex neither here nor working at the last check) it is the first route seen to be set up."""
    default = (*_NATIVE_CHATGPT, native_default(root, rows))
    if not _codex_missing(backend):
        return default
    _, ready = setup_state(root, backend) if setup is None else setup
    first = next((row for row in (route_rows(root) if rows is None else rows) if (row["runtime"], row["provider"]) in ready), None)
    return (first["runtime"], first["provider"], first["model"]) if first else default


def connected_instead(root: Path, backend: Any, runtime: str, provider: str) -> str:
    """What a chat says after its agent could not answer because it is not set up here: another one that is, to choose in
    this chat. "" when the agent is set up, or when no other is. Nothing is chosen for the person."""
    setup = setup_state(root, backend)
    if (runtime, provider) not in setup[0]:
        return ""
    row = next((row for row in route_rows(root) if row["runtime"] not in (runtime, NATIVE_RUNTIME)
                and (row["runtime"], row["provider"]) in setup[1]), None)
    if row is None:
        return ""
    label = next((item["label"] for item in runtime_rows() if item["id"] == row["runtime"]), row["runtime"])
    return f" {label} is connected: to go on in this chat with it, choose it in this chat's model list."


def _claude_here() -> bool:
    from ..connected_claude_chats import _cli_path
    return bool(_cli_path() or shutil.which("claude"))  # the second: a launcher that Neyvia cannot use, which its chats explain


def task_agent(root: Any, backend: Any = None) -> str:
    """Who does a stored task that names no agent: Claude Code. Where that is not on this computer and Codex is set up, Codex.
    A Claude Code that is only signed out keeps its tasks: whose company reads the project is the person's choice."""
    from ..harness_connections import source_observations
    from ..ui_command_bus import state_root
    from .broker import loaded_broker
    root = state_root(Path(root))
    if backend is None:
        backend = getattr(getattr(loaded_broker(root), "registry", None), "_backend", None)
    if not callable(getattr(backend, "_fresh_provider_auth_presence", None)) or _claude_here() or not _codex_here():
        return "claude-code"
    if (source_observations(root, backend).get("claude-code") or {}).get("connectionState") in {"connected", "configured"}:
        return "claude-code"  # it worked here and may only be gone while it updates
    return "claude-code" if ("codex", "openai-codex") in setup_state(root, backend)[0] else "codex"


def other_route(root: Any, backend: Any = None) -> str:
    """The model id a new Neyvia chat gets here instead of Neyvia's usual ChatGPT ones, or "" where those can run. Work that
    has a ChatGPT model of its own for a job, and was given none, takes this one there. ``backend`` is the running service's."""
    from ..ui_command_bus import state_root
    from .broker import loaded_broker
    root = state_root(Path(root))
    if backend is None:
        broker = loaded_broker(root)
        backend = getattr(getattr(broker, "registry", None), "_backend", None)
    route = start_route(root, backend)
    return "" if route[:2] == _NATIVE_CHATGPT else route_id(*route)
