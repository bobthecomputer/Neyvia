"""Which of the keys saved in Neyvia a program it starts gets: only the one of the provider it was chosen for.

``FluxioWebBackend._provider_env`` hands out every saved key and writes down which names it added and whose they are, in
NEYVIA_SAVED_KEYS. ``for_program`` takes the others out again before a program starts, and ``without`` takes all of them
out before a command of the project runs. A key the person set in their own environment is not in that list and stays,
also when they saved the same key in Neyvia.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import tomllib
from typing import Iterable, Mapping

from .chat_sharing import _COMPANIES, _LOCAL_PROVIDERS
from .project_privacy import _shared_server

NAMES = "NEYVIA_SAVED_KEYS"  # "openai=OPENAI_API_KEY,google=GEMINI_API_KEY": whose key a name holds, never a key
_GO_KEY = "{env:OPENCODE_API_KEY}"
# Names the programs have for a provider, next to those chat_sharing knows.
_ALSO = {"minimax-oauth": "minimax", "minimax-portal": "minimax", "kimi-coding": "moonshot", "kimi-coding-cn": "moonshot",
         "opencodego": "opencode", "opencon": "openrouter", "opencon-pro": "openrouter", "openconpro": "openrouter",
         "responses-compatible": "openai", "nous": "nous", "copilot": "github", "copilot-acp": "github",
         "kilocode": "kilocode", "arcee": "arcee"}
# Programs with one vendor's models. The others (OpenCode, Hermes, OpenClaw, Pi, gptme, ...) run any provider's.
_VENDOR = {"claude-code": "anthropic", "codex": "openai", "grok-build": "xai", "kimi-code": "moonshot",
           "deepseek-harness": "deepseek", "antigravity": "google", "cursor": "cursor"}


def company(provider: object) -> str | None:
    """Whose key a provider name needs: a company, "" for a model on this PC, None for a name Neyvia does not know."""
    name = str(provider or "").strip().lower()
    if name in _LOCAL_PROVIDERS:
        return ""
    return _ALSO.get(name) or _COMPANIES.get(name)


def _persons_own(name: str, value: str) -> bool:
    """Whether the service was started with this very key. While a view is built the saved keys are in the service's own
    settings too (web_backend._with_provider_env); the note beside them tells those apart. The start scripts of a NAS
    read the saved keys into its settings, so there nothing says whose they are."""
    if _shared_server():
        return False
    noted = {row.partition("=")[2] for row in os.environ.get(NAMES, "").split(",")}
    return os.environ.get(name) == value and name not in noted


def record(env: Mapping[str, str], names: Iterable[tuple[str, str]]) -> dict[str, str]:
    """``env`` with the note of the saved keys in it: pairs of a provider and the variable that holds its key."""
    rows = [row for row in str(env.get(NAMES) or "").split(",") if row]
    rows += [f"{company(provider) or 'own'}={name}" for provider, name in names
             if env.get(name) and not _persons_own(name, env[name])]
    return {**env, NAMES: ",".join(dict.fromkeys(rows))} if rows else dict(env)


def _companies(program: str, provider: str, model: str) -> set[str] | None:
    """The companies whose key this start needs. None: the program chooses by itself, so Neyvia cannot tell."""
    named = company(model.partition("/")[0]) if "/" in model else None  # OpenCode's and OpenClaw's "provider/model"
    if program == "neyvia-agent":  # a profile brings its own key; every provider it does not know goes through OpenAI's
        known = company(provider)
        return {"openai" if known is None else known}
    if program in _VENDOR:
        return {_VENDOR[program], *([named] if named else [])}
    known = None if provider in ("", program) else company(provider)
    known = named if known is None else known
    return None if known is None else {known}


def _codex_key(env: Mapping[str, str]) -> str:
    """The variable Codex reads its key from when its own settings name another provider."""
    home = Path(env.get("CODEX_HOME") or os.environ.get("CODEX_HOME") or Path.home() / ".codex")
    try:
        config = tomllib.loads((home / "config.toml").read_text(encoding="utf-8-sig"))
        profile = (config.get("profiles") or {}).get(str(config.get("profile"))) or {}
        chosen = (config.get("model_providers") or {}).get(profile.get("model_provider") or config.get("model_provider")) or {}
        return str(chosen.get("env_key") or "")
    except (OSError, ValueError, AttributeError):
        return ""


def for_program(env: Mapping[str, str], program: str, provider: object = "", model: object = "") -> dict[str, str]:
    """``env`` for one program: of the saved keys only that of the provider it runs. When only the program knows which
    provider that is (its own default model, a provider the person named), it keeps them all."""
    wanted = _companies(program, str(provider or "").strip().lower(), str(model or "").strip().lower())
    if wanted is None:
        return dict(env)
    return _take(env, wanted, _codex_key(env) if "openai" in wanted and program in ("codex", "neyvia-agent") else "")


def without(env: Mapping[str, str]) -> dict[str, str]:
    """``env`` for a command of the project: none of the saved keys."""
    return _take(env, set())


def _take(env: Mapping[str, str], wanted: set[str], also: str = "") -> dict[str, str]:
    rows = [row.partition("=") for row in str(env.get(NAMES) or "").split(",") if "=" in row]
    kept = [row for row in rows if row[0] in wanted or (also and row[2] == also)]
    names = {row[2] for row in kept}
    left = {key: value for key, value in env.items() if key != NAMES and (key in names or key not in {row[2] for row in rows})}
    if kept:
        left[NAMES] = ",".join("".join(row) for row in kept)
    if any(row[2] == "OPENCODE_API_KEY" for row in rows) and "OPENCODE_API_KEY" not in names:
        _forget_go(left)
    return left


def _forget_go(env: dict[str, str]) -> None:
    """Take out the line that points OpenCode at the OpenCode Go key (opencode_go_key.provider_environment)."""
    try:
        config = json.loads(env.get("OPENCODE_CONFIG_CONTENT") or "")
        if config["provider"]["opencode-go"]["options"].get("apiKey") != _GO_KEY:
            return
    except (ValueError, KeyError, TypeError, AttributeError):
        return
    go = config["provider"]["opencode-go"]
    del go["options"]["apiKey"]
    for holder, name in ((go, "options"), (config["provider"], "opencode-go"), (config, "provider")):
        if not holder[name]:
            del holder[name]
    if config:
        env["OPENCODE_CONFIG_CONTENT"] = json.dumps(config)
    else:
        del env["OPENCODE_CONFIG_CONTENT"]
